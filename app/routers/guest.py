"""Guest pages opened from a table's QR code (no login), and payment webhooks."""
import time

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from sqlmodel import Session, select

from .. import payments
from ..db import get_session
from ..models import Category, DiningTable, MenuItem, Modifier, Order, OrderType, PaymentIntent
from ..services import campaigns, guest
from ..services import orders as svc
from ..services.errors import POSError
from ..web import flash, templates

router = APIRouter()

SUBMITS_PER_MINUTE = 3


def _table(token: str, session: Session) -> DiningTable:
    table = guest.table_for_token(session, token)
    if not table:
        raise HTTPException(status_code=404, detail="This QR code is no longer valid. Please ask our staff.")
    return table


def _cart(request: Request, token: str) -> list[dict]:
    return request.session.setdefault("carts", {}).setdefault(token, [])


def _save_cart(request: Request, token: str, cart: list[dict]) -> None:
    carts = request.session.get("carts", {})
    carts[token] = cart
    request.session["carts"] = carts


def _back(token: str, anchor: str = "") -> RedirectResponse:
    return RedirectResponse(f"/t/{token}{anchor}", status_code=303)


@router.get("/t/{token}")
def menu(request: Request, token: str, session: Session = Depends(get_session)):
    table = _table(token, session)
    categories = session.exec(select(Category).order_by(Category.sort_order, Category.id)).all()
    items = session.exec(select(MenuItem).where(MenuItem.active).order_by(MenuItem.name)).all()
    mods = session.exec(select(Modifier)).all()
    by_id = {i.id: i for i in items}
    mod_by_id = {m.id: m for m in mods}
    cart = [c for c in _cart(request, token) if c["item"] in by_id]
    cart_rows = [{"item": by_id[c["item"]], "mods": [mod_by_id[m] for m in c["mods"] if m in mod_by_id],
                  "qty": c["qty"], "note": c.get("note", "")} for c in cart]
    cart_total = sum((r["item"].price + sum(m.price_delta for m in r["mods"])) * r["qty"] for r in cart_rows)
    order = guest.open_order(session, table)
    live = campaigns.live_now(session, table.branch_id, OrderType.dine_in)
    return templates.TemplateResponse(request, "guest/menu.html", {
        "live": live, "badges": campaigns.item_badges(live, items),
        "table": table, "categories": categories, "items": items, "mods": mods, "token": token,
        "cart": cart_rows, "cart_total": cart_total, "order": order,
        "lines": svc.lines(session, order) if order else [],
        "balance": svc.balance(session, order) if order else 0,
        "can_pay": bool(order) and guest.can_pay_online(session, table),
    })


@router.post("/t/{token}/cart")
def add_to_cart(request: Request, token: str, item: int = Form(...), qty: int = Form(1), note: str = Form(""),
                mods: list[int] = Form([]), session: Session = Depends(get_session)):
    _table(token, session)
    if not session.get(MenuItem, item):
        raise HTTPException(status_code=404)
    cart = _cart(request, token)
    if len(cart) < 40:
        cart.append({"item": item, "mods": mods[:10], "qty": max(1, min(qty, 20)), "note": note.strip()[:120]})
    _save_cart(request, token, cart)
    return _back(token, "#cart")


@router.post("/t/{token}/cart/{idx}/remove")
def remove_from_cart(request: Request, token: str, idx: int):
    cart = _cart(request, token)
    if 0 <= idx < len(cart):
        cart.pop(idx)
    _save_cart(request, token, cart)
    return _back(token, "#cart")


@router.post("/t/{token}/order")
def place_order(request: Request, token: str, session: Session = Depends(get_session)):
    table = _table(token, session)
    now = time.time()
    recent = [t for t in request.session.get("qr_submits", []) if now - t < 60]
    if len(recent) >= SUBMITS_PER_MINUTE:
        flash(request, "Please wait a moment before ordering again.", "error")
        return _back(token)
    try:
        guest.place(session, table, _cart(request, token))
    except POSError as exc:
        session.rollback()
        flash(request, str(exc), "error")
        return _back(token, "#cart")
    request.session["qr_submits"] = recent + [now]
    _save_cart(request, token, [])
    flash(request, "Thank you! Your order is in." + (" The kitchen has it." if guest.settings.qr_auto_send else
                                                      " Our staff will confirm it in a moment."), "success")
    return _back(token, "#bill")


def _intent(session: Session, table: DiningTable, ref: str) -> PaymentIntent:
    intent = session.exec(select(PaymentIntent).where(PaymentIntent.reference == ref)).first()
    order = session.get(Order, intent.order_id) if intent else None
    if not order or order.table_id != table.id:
        raise HTTPException(status_code=404)
    return intent


@router.post("/t/{token}/pay")
def pay(request: Request, token: str, session: Session = Depends(get_session)):
    table = _table(token, session)
    order = guest.open_order(session, table)
    if not order:
        flash(request, "There's no open bill for this table.", "error")
        return _back(token)
    try:
        intent = guest.start_payment(session, order)
    except POSError as exc:
        flash(request, str(exc), "error")
        return _back(token, "#bill")
    return RedirectResponse(f"/t/{token}/pay/{intent.reference}", status_code=303)


@router.get("/t/{token}/pay/{ref}")
def pay_page(request: Request, token: str, ref: str, session: Session = Depends(get_session)):
    import segno

    table = _table(token, session)
    intent = guest.refresh(session, _intent(session, table, ref))
    qr_svg = segno.make(intent.qr_string, error="m").svg_inline(scale=6, border=2) if intent.qr_string else ""
    provider = payments.provider()
    return templates.TemplateResponse(request, "guest/pay.html", {
        "table": table, "token": token, "intent": intent, "qr_svg": qr_svg,
        "test_mode": bool(provider and provider.name == "mock")})


@router.get("/t/{token}/pay/{ref}/status")
def pay_status(request: Request, token: str, ref: str, session: Session = Depends(get_session)):
    table = _table(token, session)
    intent = guest.refresh(session, _intent(session, table, ref))
    return templates.TemplateResponse(request, "guest/_pay_status.html", {"intent": intent, "token": token})


@router.post("/t/{token}/pay/{ref}/simulate")
def simulate(request: Request, token: str, ref: str, session: Session = Depends(get_session)):
    provider = payments.provider()
    if not provider or provider.name != "mock":
        raise HTTPException(status_code=404)
    table = _table(token, session)
    guest.mark_paid(session, _intent(session, table, ref))
    return RedirectResponse(f"/t/{token}/pay/{ref}", status_code=303)


@router.post("/api/payments/{provider_name}/webhook")
async def webhook(request: Request, provider_name: str, session: Session = Depends(get_session)):
    body = await request.body()
    headers = {k.lower(): v for k, v in request.headers.items()}
    try:
        status = guest.handle_webhook(session, provider_name, headers, body)
    except POSError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return {"status": status}
