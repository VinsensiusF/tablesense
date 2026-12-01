from datetime import date, time

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from .. import printing
from ..config import settings
from ..db import get_session
from ..deps import MANAGERS, STAFF, active_branch, require_roles
from ..i18n import lang_of, translate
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
    ProviderRefund,
    Reservation,
    ReservationStatus,
    User,
)
from ..money import MoneyError, format_money, to_minor
from ..services import campaigns, refunds
from ..services import orders as svc
from ..services import reservations as res
from ..services.errors import POSError
from ..services.shifts import current_shift
from ..timeutil import fmt, local_to_utc, today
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
         "waiting_ids": {o.id for o in guest_waiting}, "table_names": table_names,
         "reserved": {tid: r for tid, r in res.upcoming_by_table(session, branch.id).items() if tid not in by_table},
         "waiting_count": len(res.waitlist(session, branch.id)), "live": campaigns.live_now(session, branch.id)},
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
    live = campaigns.live_now(session, branch.id, order.order_type)
    return templates.TemplateResponse(
        request,
        "pos/order.html",
        {"user": user, "branch": branch, "order": order, "table": table, "categories": categories,
         "items": items, "mods": mods, "live": [(c, campaigns.describe(session, c)) for c in live],
         "badges": campaigns.item_badges(live, items), "lines": svc.lines(session, order),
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


@router.post("/orders/{order_id}/code")
def apply_code(
    request: Request, order_id: int, code: str = Form(""), user: User = Depends(staff),
    branch: Branch = Depends(active_branch), session: Session = Depends(get_session),
):
    order = _order_or_404(session, order_id, branch)
    error = None
    try:
        campaigns.apply_code(session, order, code, user)
    except POSError as exc:
        session.rollback()
        error = str(exc)
    session.refresh(order)
    return _ticket(request, session, order, error)


@router.post("/orders/{order_id}/code/remove")
def remove_code(
    request: Request, order_id: int, code: str = Form(""), user: User = Depends(staff),
    branch: Branch = Depends(active_branch), session: Session = Depends(get_session),
):
    order = _order_or_404(session, order_id, branch)
    error = None
    try:
        campaigns.remove_code(session, order, code)
    except POSError as exc:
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
         "payments": payments, "change": sum(p.change for p in payments),
         "provider_refunds": refunds.for_order(session, order),
         "manual_refunds": refunds.manual(session, order) if order.status.value == "refunded" else {}},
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


@router.post("/orders/{order_id}/refund")
def refund(
    request: Request, order_id: int, reason: str = Form(""), food_wasted: str = Form(""),
    user: User = Depends(managers), branch: Branch = Depends(active_branch), session: Session = Depends(get_session),
):
    order = _order_or_404(session, order_id, branch)
    try:
        svc.refund_order(session, order, current_shift(session, branch.id), user, reason, food_wasted == "on")
    except POSError as exc:
        session.rollback()
        flash(request, str(exc), "error")
        return RedirectResponse(f"/pos/orders/{order.id}/receipt", status_code=303)
    refunds.send_for_order(session, order)  # online QRIS goes back now, or is queued until it can
    flash(request, translate("Order #{id} refunded. Below: what went back automatically and what to return by hand.",
                             lang_of(request), id=order.id), "success")
    return RedirectResponse(f"/pos/orders/{order.id}/receipt", status_code=303)


def _provider_refund_or_404(session: Session, refund_id: int, order: Order) -> ProviderRefund:
    r = session.get(ProviderRefund, refund_id)
    if not r or r.order_id != order.id:
        raise HTTPException(status_code=404, detail="Refund not found")
    return r


@router.post("/orders/{order_id}/refunds/{refund_id}/retry")
def retry_provider_refund(
    order_id: int, refund_id: int, user: User = Depends(managers), branch: Branch = Depends(active_branch),
    session: Session = Depends(get_session),
):
    order = _order_or_404(session, order_id, branch)
    refunds.retry(session, _provider_refund_or_404(session, refund_id, order))
    return RedirectResponse(f"/pos/orders/{order.id}/receipt", status_code=303)


@router.post("/orders/{order_id}/refunds/{refund_id}/done")
def provider_refund_done_by_hand(
    order_id: int, refund_id: int, user: User = Depends(managers), branch: Branch = Depends(active_branch),
    session: Session = Depends(get_session),
):
    order = _order_or_404(session, order_id, branch)
    refunds.mark_done(session, _provider_refund_or_404(session, refund_id, order), user)
    return RedirectResponse(f"/pos/orders/{order.id}/receipt", status_code=303)


# ------------------------------------------------------------------ reservations and waitlist


def _res_or_404(session: Session, res_id: int, branch: Branch) -> Reservation:
    r = session.get(Reservation, res_id)
    if not r or r.branch_id != branch.id:
        raise HTTPException(status_code=404, detail="Reservation not found")
    return r


def _back_to_reservations(r: Reservation | None = None) -> RedirectResponse:
    day = f"?day={fmt(r.at, '%Y-%m-%d')}" if r is not None and r.kind.value == "booking" else ""
    return RedirectResponse(f"/pos/reservations{day}", status_code=303)


@router.get("/reservations")
def reservations(
    request: Request, day: str = "", user: User = Depends(staff), branch: Branch = Depends(active_branch),
    session: Session = Depends(get_session),
):
    try:
        the_day = date.fromisoformat(day) if day else today()
    except ValueError:
        the_day = today()
    tables = session.exec(select(DiningTable).where(DiningTable.branch_id == branch.id).order_by(DiningTable.id)).all()
    busy = {o.table_id for o in session.exec(select(Order).where(Order.branch_id == branch.id,
                                                                 Order.status == OrderStatus.open)) if o.table_id}
    lang = lang_of(request)

    def links(r: Reservation) -> dict:
        when = fmt(r.at, "%d %b %Y %H:%M")
        confirm = res.wa_link(r.phone, translate("wa_confirm", lang, name=r.name, place=branch.name, party=r.party_size,
                                                 when=when))
        ready = res.wa_link(r.phone, translate("wa_ready", lang, name=r.name, place=branch.name))
        return {"confirm": confirm, "ready": ready}

    bookings = res.bookings_on(session, branch.id, the_day)
    waiting = res.waitlist(session, branch.id)
    return templates.TemplateResponse(request, "pos/reservations.html", {
        "user": user, "branch": branch, "day": the_day, "prev": the_day.fromordinal(the_day.toordinal() - 1),
        "next": the_day.fromordinal(the_day.toordinal() + 1), "is_today": the_day == today(),
        "bookings": bookings, "waiting": waiting, "links": {r.id: links(r) for r in bookings + waiting},
        "tables": tables, "busy": busy, "table_names": {tb.id: tb.name for tb in tables},
        "waited": {r.id: res.waited(r) for r in waiting}, "avg_wait": res.average_wait(session, branch.id),
        "suggested_quote": max(10, (res.average_wait(session, branch.id) or 15) * max(len(waiting), 1)),
    })


@router.post("/reservations")
def add_booking(
    request: Request, name: str = Form(...), phone: str = Form(""), party: int = Form(2), day: str = Form(...),
    at: str = Form(...), table_id: str = Form(""), note: str = Form(""), user: User = Depends(staff),
    branch: Branch = Depends(active_branch), session: Session = Depends(get_session),
):
    try:
        when = local_to_utc(date.fromisoformat(day), time.fromisoformat(at))
        r = res.add_booking(session, branch.id, user, name, phone, party, when,
                            int(table_id) if table_id.strip() else None, note)
    except (POSError, ValueError) as exc:
        flash(request, str(exc), "error")
        return RedirectResponse(f"/pos/reservations?day={day}", status_code=303)
    flash(request, f"Booked {r.name}, {r.party_size} at {fmt(r.at, '%H:%M')}.", "success")
    return _back_to_reservations(r)


@router.post("/waitlist")
def add_walkin(
    request: Request, name: str = Form(...), phone: str = Form(""), party: int = Form(2), quoted: int = Form(0),
    note: str = Form(""), user: User = Depends(staff), branch: Branch = Depends(active_branch),
    session: Session = Depends(get_session),
):
    try:
        res.add_walkin(session, branch.id, user, name, phone, party, quoted, note)
    except POSError as exc:
        flash(request, str(exc), "error")
    return RedirectResponse("/pos/reservations", status_code=303)


@router.post("/reservations/{res_id}/notify")
def notify(
    request: Request, res_id: int, kind: str = Form("ready"), user: User = Depends(staff),
    branch: Branch = Depends(active_branch), session: Session = Depends(get_session),
):
    """Marks the guest as messaged and opens WhatsApp with the text ready to send."""
    r = _res_or_404(session, res_id, branch)
    lang = lang_of(request)
    if kind == "confirm":
        text = translate("wa_confirm", lang, name=r.name, place=branch.name, party=r.party_size,
                         when=fmt(r.at, "%d %b %Y %H:%M"))
    else:
        text = translate("wa_ready", lang, name=r.name, place=branch.name)
    link = res.wa_link(r.phone, text)
    try:
        res.notify(session, r)
    except POSError as exc:
        flash(request, str(exc), "error")
        return _back_to_reservations(r)
    if not link:
        flash(request, f"No valid phone number for {r.name}.", "error")
        return _back_to_reservations(r)
    return RedirectResponse(link, status_code=303)


@router.post("/reservations/{res_id}/seat")
def seat(
    request: Request, res_id: int, table_id: str = Form(""), user: User = Depends(staff),
    branch: Branch = Depends(active_branch), session: Session = Depends(get_session),
):
    r = _res_or_404(session, res_id, branch)
    try:
        order_id = res.seat(session, r, int(table_id) if table_id.strip() else None, user)
    except (POSError, ValueError) as exc:
        session.rollback()
        flash(request, str(exc), "error")
        return _back_to_reservations(r)
    return RedirectResponse(f"/pos/orders/{order_id}", status_code=303)


@router.post("/reservations/{res_id}/status")
def set_status(
    request: Request, res_id: int, status: ReservationStatus = Form(...), user: User = Depends(staff),
    branch: Branch = Depends(active_branch), session: Session = Depends(get_session),
):
    r = _res_or_404(session, res_id, branch)
    try:
        res.close(session, r, status)
    except POSError as exc:
        flash(request, str(exc), "error")
    return _back_to_reservations(r)
