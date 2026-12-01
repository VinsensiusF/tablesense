"""Guest self-ordering from a table QR code, and paying the bill online with QRIS."""
import secrets
from datetime import datetime, timezone

from sqlmodel import Session, select

from .. import payments
from ..config import settings
from ..models import DiningTable, MenuItem, Modifier, Order, OrderStatus, OrderType, PaymentIntent, PaymentMethod
from . import orders as svc
from .errors import POSError
from .shifts import current_shift

MAX_ITEMS = 30  # per submission; stops a prank from flooding the kitchen


def table_for_token(session: Session, token: str) -> DiningTable | None:
    if not token or len(token) < 8:
        return None
    return session.exec(select(DiningTable).where(DiningTable.qr_token == token)).first()


def place(session: Session, table: DiningTable, cart: list[dict]) -> Order:
    """cart: [{"item": id, "mods": [ids], "qty": n, "note": str}]"""
    if not settings.qr_ordering:
        raise POSError("Ordering from the table is switched off. Please ask our staff.")
    if not cart:
        raise POSError("Your order is empty")
    if sum(int(c.get("qty", 1)) for c in cart) > MAX_ITEMS:
        raise POSError(f"Please order at most {MAX_ITEMS} items at a time, or ask our staff")
    # Check the whole cart before touching the bill, so a dish sold out mid-order can't
    # leave half the order in the kitchen (and a retry would then send that half twice).
    wanted = []
    for c in cart:
        item = session.get(MenuItem, int(c["item"]))
        if not item or not item.active:
            raise POSError(f"{item.name if item else 'Something in your order'} is no longer available. "
                           "Please remove it from your order.")
        mods = [int(m) for m in c.get("mods", [])
                if (mod := session.get(Modifier, int(m))) and mod.menu_item_id == item.id]
        wanted.append((item, mods, max(1, min(int(c.get("qty", 1)), 20)), str(c.get("note", ""))[:120]))
    order = svc.create_order(session, None, table.branch_id, OrderType.dine_in, table.id, source="qr")
    for item, mods, qty, note in wanted:
        svc.add_item(session, order, item, mods, qty=qty, note=note)
    order.source = "qr"
    session.add(order)
    session.commit()
    if settings.qr_auto_send:
        svc.send_to_kitchen(session, order)
    return order


def open_order(session: Session, table: DiningTable) -> Order | None:
    return svc.open_table_order(session, table.id)


def can_pay_online(session: Session, table: DiningTable) -> bool:
    return payments.provider() is not None and current_shift(session, table.branch_id) is not None


def start_payment(session: Session, order: Order) -> PaymentIntent:
    provider = payments.provider()
    if provider is None:
        raise POSError("Online payment isn't available. Please pay at the cashier.")
    if current_shift(session, order.branch_id) is None:
        raise POSError("The cashier isn't open yet. Please pay at the counter.")
    due = svc.balance(session, order)
    if order.status != OrderStatus.open or due <= 0:
        raise POSError("This bill has nothing left to pay")
    pending = session.exec(select(PaymentIntent).where(PaymentIntent.order_id == order.id,
                                                       PaymentIntent.status == "pending",
                                                       PaymentIntent.amount == due)).first()
    if pending:
        return pending  # same amount still open: reuse the QR instead of creating another
    reference = f"TS-{order.id}-{secrets.token_hex(4)}"
    try:
        created = provider.create(reference, due)
    except payments.PaymentError as exc:
        raise POSError(f"Payment provider error: {exc}") from exc
    except Exception as exc:  # network down etc.
        raise POSError("Couldn't reach the payment provider. Please pay at the cashier.") from exc
    intent = PaymentIntent(order_id=order.id, provider=provider.name, reference=reference,
                           provider_ref=created.provider_ref, amount=due, qr_string=created.qr_string)
    session.add(intent)
    session.commit()
    session.refresh(intent)
    return intent


def mark_paid(session: Session, intent: PaymentIntent) -> PaymentIntent:
    """Record the payment once, however many times the webhook or the poll reports it."""
    session.refresh(intent, with_for_update=True)  # webhook and poll can arrive together
    if intent.status == "paid":
        return intent
    intent.status = "paid"
    intent.paid_at = datetime.now(timezone.utc)
    order = session.get(Order, intent.order_id)
    due = svc.balance(session, order) if order.status == OrderStatus.open else 0
    shift = current_shift(session, order.branch_id)
    amount = min(intent.amount, due)
    if amount > 0 and shift is not None:
        svc.take_payment(session, order, shift, None, PaymentMethod.qr, amount)
        if intent.amount > amount:
            intent.note = f"Guest paid {intent.amount - amount} more than the bill: refund it"
    elif amount > 0:
        intent.note = "Paid online while no cash shift was open: record it on the bill manually"
    else:
        intent.note = "Bill was already settled: refund this online payment"
    session.add(intent)
    session.commit()
    return intent


def refresh(session: Session, intent: PaymentIntent) -> PaymentIntent:
    """Ask the provider for news (used when its webhook can't reach this server)."""
    if intent.status != "pending":
        return intent
    provider = payments.provider()
    if provider is None or provider.name != intent.provider:
        return intent
    try:
        status = provider.status(intent)
    except Exception:
        return intent  # try again on the next poll
    if status == "paid":
        return mark_paid(session, intent)
    if status in ("expired", "failed"):
        intent.status = status
        session.add(intent)
        session.commit()
    return intent


def handle_webhook(session: Session, provider_name: str, headers: dict, body: bytes) -> str:
    provider = payments.provider()
    if provider is None or provider.name != provider_name:
        raise POSError("Unknown payment provider")
    try:
        reference, status = provider.parse_webhook(headers, body)
    except (payments.PaymentError, KeyError, ValueError) as exc:
        raise POSError(str(exc)) from exc
    intent = session.exec(select(PaymentIntent).where(PaymentIntent.reference == reference)).first()
    if intent is None:
        return "unknown"
    if status == "paid":
        mark_paid(session, intent)
    elif status in ("expired", "failed") and intent.status == "pending":
        intent.status = status
        session.add(intent)
        session.commit()
    return intent.status
