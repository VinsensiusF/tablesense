from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from .. import printing
from ..config import settings
from ..db import get_session
from ..deps import MANAGERS, STAFF, active_branch, require_roles
from ..models import (
    Branch,
    Category,
    DiningTable,
    KitchenStatus,
    MenuItem,
    Modifier,
    Order,
    OrderStatus,
    OrderType,
    Payment,
    PaymentMethod,
    User,
)
from ..money import MoneyError, to_minor
from ..services import orders as svc
from ..services.errors import POSError
from ..services.shifts import current_shift
from ..web import flash, templates

router = APIRouter(prefix="/pos")
staff = require_roles(*STAFF)
managers = require_roles(*MANAGERS)


def _order_or_404(session: Session, order_id: int, branch: Branch) -> Order:
    order = session.get(Order, order_id)
    if not order or order.branch_id != branch.id:
        raise HTTPException(status_code=404, detail="Order not found")
    return order


def _ticket(request: Request, session: Session, order: Order, error: str | None = None):
    return templates.TemplateResponse(
        request,
        "partials/ticket.html",
        {"order": order, "lines": svc.lines(session, order), "paid": svc.paid_amount(session, order),
         "balance": svc.balance(session, order), "error": error},
    )


@router.get("")
def floor(
    request: Request, user: User = Depends(staff), branch: Branch = Depends(active_branch),
    session: Session = Depends(get_session),
):
    tables = session.exec(select(DiningTable).where(DiningTable.branch_id == branch.id).order_by(DiningTable.id)).all()
    open_orders = session.exec(
        select(Order).where(Order.branch_id == branch.id, Order.status == OrderStatus.open).order_by(Order.id)
    ).all()
    by_table = {o.table_id: o for o in open_orders if o.table_id}
    other = [o for o in open_orders if not o.table_id]
    guest_waiting = [o for o in open_orders if o.source == "qr" and any(
        line.kitchen_status == KitchenStatus.new for line in svc.lines(session, o))]
    table_names = {t.id: t.name for t in tables}
    branches = session.exec(select(Branch).where(Branch.active)).all()
    return templates.TemplateResponse(
        request,
        "pos/floor.html",
        {"user": user, "branch": branch, "branches": branches, "tables": tables, "by_table": by_table,
         "other_orders": other, "shift": current_shift(session, branch.id), "guest_waiting": guest_waiting,
         "waiting_ids": {o.id for o in guest_waiting}, "table_names": table_names},
    )


@router.post("/orders")
def new_order(
    request: Request,
    order_type: OrderType = Form(OrderType.dine_in),
    table_id: int | None = Form(None),
    guests: int = Form(1),
    user: User = Depends(staff),
    branch: Branch = Depends(active_branch),
    session: Session = Depends(get_session),
):
    if table_id is not None:
        table = session.get(DiningTable, table_id)
        if not table or table.branch_id != branch.id:
            raise HTTPException(status_code=404, detail="Table not found")
    try:
        order = svc.create_order(session, user, branch.id, order_type, table_id, guests)
    except POSError as exc:
        flash(request, str(exc), "error")
        return RedirectResponse("/pos", status_code=303)
    return RedirectResponse(f"/pos/orders/{order.id}", status_code=303)


@router.get("/orders/{order_id}")
def order_screen(
    request: Request, order_id: int, user: User = Depends(staff), branch: Branch = Depends(active_branch),
    session: Session = Depends(get_session),
):
    order = _order_or_404(session, order_id, branch)
    categories = session.exec(select(Category).order_by(Category.sort_order, Category.name)).all()
    items = session.exec(select(MenuItem).where(MenuItem.active).order_by(MenuItem.name)).all()
    mods: dict[int, list[Modifier]] = {}
    for m in session.exec(select(Modifier).order_by(Modifier.id)):
        mods.setdefault(m.menu_item_id, []).append(m)
    table = session.get(DiningTable, order.table_id) if order.table_id else None
    return templates.TemplateResponse(
        request,
        "pos/order.html",
        {"user": user, "branch": branch, "order": order, "table": table, "categories": categories,
         "items": items, "mods": mods, "lines": svc.lines(session, order),
         "paid": svc.paid_amount(session, order), "balance": svc.balance(session, order), "error": None},
    )


@router.post("/orders/{order_id}/items")
async def add_item(
    request: Request, order_id: int, user: User = Depends(staff), branch: Branch = Depends(active_branch),
    session: Session = Depends(get_session),
):
    order = _order_or_404(session, order_id, branch)
    form = await request.form()
    error = None
    try:
        item = session.get(MenuItem, int(form["menu_item_id"]))
        if not item:
            raise POSError("Menu item not found")
        modifier_ids = [int(v) for v in form.getlist("modifier_id")]
        svc.add_item(session, order, item, modifier_ids, int(form.get("qty", 1)), str(form.get("note", "")))
    except (POSError, ValueError, KeyError) as exc:
        error = str(exc)
    session.refresh(order)
    return _ticket(request, session, order, error)


@router.post("/orders/{order_id}/lines/{line_id}")
def change_line(
    request: Request, order_id: int, line_id: int, delta: int = Form(...), user: User = Depends(staff),
    branch: Branch = Depends(active_branch), session: Session = Depends(get_session),
):
    order = _order_or_404(session, order_id, branch)
    error = None
    try:
        svc.change_qty(session, order, line_id, max(-1, min(1, delta)), user)
    except POSError as exc:
        error = str(exc)
    session.refresh(order)
    return _ticket(request, session, order, error)


@router.post("/orders/{order_id}/send")
def send(
    request: Request, order_id: int, user: User = Depends(staff), branch: Branch = Depends(active_branch),
    session: Session = Depends(get_session),
):
    order = _order_or_404(session, order_id, branch)
    error = None
    new_lines = [line for line in svc.lines(session, order) if line.kitchen_status == KitchenStatus.new]
    try:
        svc.send_to_kitchen(session, order)
    except POSError as exc:
        error = str(exc)
    else:
        if settings.kitchen_printer and new_lines:
            table = session.get(DiningTable, order.table_id) if order.table_id else None
            try:
                printing.send(settings.kitchen_printer, printing.kitchen_ticket(order, new_lines, table, user.name))
            except printing.PrinterError as exc:
                error = f"Sent to the kitchen screen, but the kitchen printer failed: {exc}"
    return _ticket(request, session, order, error)


@router.post("/orders/{order_id}/discount")
def discount(
    request: Request, order_id: int, amount: str = Form(...), user: User = Depends(managers),
    branch: Branch = Depends(active_branch), session: Session = Depends(get_session),
):
    order = _order_or_404(session, order_id, branch)
    error = None
    try:
        svc.set_discount(session, order, to_minor(amount), user)
    except (POSError, MoneyError) as exc:
        error = str(exc)
    session.refresh(order)
    return _ticket(request, session, order, error)


@router.get("/orders/{order_id}/pay")
def pay_screen(
    request: Request, order_id: int, user: User = Depends(staff), branch: Branch = Depends(active_branch),
    session: Session = Depends(get_session),
):
    order = _order_or_404(session, order_id, branch)
    payments = session.exec(select(Payment).where(Payment.order_id == order.id).order_by(Payment.id)).all()
    return templates.TemplateResponse(
        request,
        "pos/pay.html",
        {"user": user, "branch": branch, "order": order, "lines": svc.lines(session, order), "payments": payments,
         "paid": svc.paid_amount(session, order), "balance": svc.balance(session, order),
         "methods": list(PaymentMethod), "shift": current_shift(session, branch.id)},
    )


@router.post("/orders/{order_id}/payments")
def pay(
    request: Request,
    order_id: int,
    method: PaymentMethod = Form(...),
    amount: str = Form(...),
    tendered: str = Form(""),
    tip: str = Form(""),
    user: User = Depends(staff),
    branch: Branch = Depends(active_branch),
    session: Session = Depends(get_session),
):
    order = _order_or_404(session, order_id, branch)
    try:
        payment = svc.take_payment(
            session, order, current_shift(session, branch.id), user, method,
            to_minor(amount), to_minor(tendered) if tendered.strip() else None,
            to_minor(tip) if tip.strip() else 0,
        )
    except (POSError, MoneyError) as exc:
        flash(request, str(exc), "error")
        return RedirectResponse(f"/pos/orders/{order.id}/pay", status_code=303)
    if payment.change:
        from ..money import format_money

        flash(request, f"Give change: {format_money(payment.change)}", "success")
    if order.status == OrderStatus.paid:
        return RedirectResponse(f"/pos/orders/{order.id}/receipt", status_code=303)
    return RedirectResponse(f"/pos/orders/{order.id}/pay", status_code=303)


@router.get("/orders/{order_id}/receipt")
def receipt(
    request: Request, order_id: int, user: User = Depends(staff), branch: Branch = Depends(active_branch),
    session: Session = Depends(get_session),
):
    order = _order_or_404(session, order_id, branch)
    payments = session.exec(select(Payment).where(Payment.order_id == order.id).order_by(Payment.id)).all()
    table = session.get(DiningTable, order.table_id) if order.table_id else None
    return templates.TemplateResponse(
        request,
        "pos/receipt.html",
        {"user": user, "branch": branch, "order": order, "table": table, "lines": svc.lines(session, order),
         "payments": payments, "change": sum(p.change for p in payments)},
    )


@router.post("/orders/{order_id}/print")
def print_receipt(
    request: Request, order_id: int, user: User = Depends(staff), branch: Branch = Depends(active_branch),
    session: Session = Depends(get_session),
):
    order = _order_or_404(session, order_id, branch)
    payments = session.exec(select(Payment).where(Payment.order_id == order.id).order_by(Payment.id)).all()
    table = session.get(DiningTable, order.table_id) if order.table_id else None
    try:
        printing.send(settings.receipt_printer,
                      printing.receipt(order, branch, svc.lines(session, order), payments, table, user.name))
        flash(request, "Receipt printed", "success")
    except printing.PrinterError as exc:
        flash(request, str(exc), "error")
    return RedirectResponse(f"/pos/orders/{order.id}/receipt", status_code=303)


@router.post("/orders/{order_id}/void")
def void(
    request: Request, order_id: int, reason: str = Form(""), user: User = Depends(managers),
    branch: Branch = Depends(active_branch), session: Session = Depends(get_session),
):
    order = _order_or_404(session, order_id, branch)
    try:
        svc.void_order(session, order, reason, user)
        flash(request, f"Order #{order.id} voided", "success")
        return RedirectResponse("/pos", status_code=303)
    except POSError as exc:
        flash(request, str(exc), "error")
        return RedirectResponse(f"/pos/orders/{order.id}", status_code=303)
