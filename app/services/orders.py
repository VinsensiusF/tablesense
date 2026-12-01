from datetime import datetime, timezone

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, func, select

from ..config import settings
from ..models import (
    AuditEvent,
    AuditKind,
    KitchenStatus,
    MenuItem,
    Modifier,
    MovementReason,
    Order,
    OrderItem,
    OrderStatus,
    OrderType,
    Payment,
    PaymentMethod,
    Shift,
    StockMovement,
    User,
)
from ..money import compute_totals
from . import campaigns, refunds
from .errors import POSError
from .inventory import consume_order


def lines(session: Session, order: Order) -> list[OrderItem]:
    return list(session.exec(select(OrderItem).where(OrderItem.order_id == order.id).order_by(OrderItem.id)))


def paid_amount(session: Session, order: Order) -> int:
    total = session.exec(select(func.sum(Payment.amount)).where(Payment.order_id == order.id)).one()
    return total or 0


def balance(session: Session, order: Order) -> int:
    return order.total - paid_amount(session, order)


MAX_QTY = 999  # per line; a typo like 10000 portions would wreck stock and reports


def lock(session: Session, order: Order) -> Order:
    """Re-read the order and hold its row until commit (SELECT ... FOR UPDATE on PostgreSQL),
    so two tills, a double-tapped Pay button or a QRIS webhook racing its own status poll
    can't both take the last balance. SQLite serialises writers on its own."""
    session.refresh(order, with_for_update=True)
    return order


def _ensure_open(order: Order) -> None:
    if order.status != OrderStatus.open:
        raise POSError(f"Order #{order.id} is {order.status.value} and can't be changed")


def recalc(session: Session, order: Order) -> None:
    items = lines(session, order)
    line_total = sum(i.unit_price * i.qty for i in items)
    if order.status == OrderStatus.open:  # closed bills keep the campaigns they got
        campaigns.store(order, campaigns.evaluate(session, order, items))
    order.discount = min(order.discount, max(line_total - order.promo_discount, 0))
    order.subtotal, order.service_charge, order.tax, order.total = compute_totals(
        line_total, order.discount + order.promo_discount, settings.tax_rate, settings.tax_inclusive,
        settings.service_charge_rate,
    )
    session.add(order)


def open_table_order(session: Session, table_id: int) -> Order | None:
    return session.exec(
        select(Order).where(Order.table_id == table_id, Order.status == OrderStatus.open)
    ).first()


def create_order(
    session: Session, user: User | None, branch_id: int, order_type: OrderType, table_id: int | None = None,
    guests: int = 1, source: str = "pos",
) -> Order:
    if order_type == OrderType.dine_in:
        if table_id is None:
            raise POSError("Dine-in orders need a table")
        existing = open_table_order(session, table_id)
        if existing:
            return existing  # a table holds one open bill at a time
    order = Order(
        branch_id=branch_id,
        table_id=table_id if order_type == OrderType.dine_in else None,
        user_id=user.id if user else None,
        order_type=order_type,
        guests=max(guests, 1),
        source=source,
    )
    session.add(order)
    try:
        session.commit()
    except IntegrityError:
        # Another till (or a guest's QR order) opened this table a moment ago: join that bill.
        session.rollback()
        existing = open_table_order(session, table_id) if table_id is not None else None
        if existing is None:
            raise
        return existing
    session.refresh(order)
    return order


def add_item(
    session: Session, order: Order, item: MenuItem, modifier_ids: list[int] | None = None, qty: int = 1, note: str = ""
) -> OrderItem:
    _ensure_open(order)
    if not item.active:
        raise POSError(f"{item.name} is not available")
    if qty < 1:
        raise POSError("Quantity must be at least 1")
    if qty > MAX_QTY:
        raise POSError(f"Quantity can't be more than {MAX_QTY}")
    mods: list[Modifier] = []
    if modifier_ids:
        mods = list(
            session.exec(
                select(Modifier).where(Modifier.id.in_(modifier_ids), Modifier.menu_item_id == item.id).order_by(Modifier.id)
            )
        )
    unit_price = item.price + sum(m.price_delta for m in mods)
    mod_text = ", ".join(m.name for m in mods)
    mod_ids = ",".join(str(m.id) for m in mods)
    note = note.strip()

    # Same dish, same options, not yet sent to the kitchen: bump the quantity instead of a new line.
    line = session.exec(
        select(OrderItem).where(
            OrderItem.order_id == order.id,
            OrderItem.menu_item_id == item.id,
            OrderItem.modifiers == mod_text,
            OrderItem.note == note,
            OrderItem.kitchen_status == KitchenStatus.new,
        )
    ).first()
    if line and not campaigns.same_window(session, line.added_at):
        line = None  # e.g. ordered before happy hour started: keep it a separate line at its own price
    if line and line.qty + qty > MAX_QTY:
        raise POSError(f"Quantity can't be more than {MAX_QTY}")
    if line:
        line.qty += qty
    else:
        line = OrderItem(
            order_id=order.id, menu_item_id=item.id, name=item.name, modifiers=mod_text,
            modifier_ids=mod_ids, unit_price=unit_price, qty=qty, note=note,
        )
    session.add(line)
    session.flush()
    recalc(session, order)
    session.commit()
    session.refresh(line)
    return line


def _audit(session: Session, order: Order, kind: AuditKind, user: User | None, amount: int, note: str = "") -> None:
    session.add(AuditEvent(branch_id=order.branch_id, kind=kind, user_id=user.id if user else None,
                           staff_id=order.user_id, order_id=order.id, amount=amount, note=note))


def change_qty(session: Session, order: Order, line_id: int, delta: int, user: User | None = None) -> None:
    _ensure_open(order)
    line = session.get(OrderItem, line_id)
    if not line or line.order_id != order.id:
        raise POSError("Line not found")
    if paid_amount(session, order) and delta < 0:
        raise POSError("This bill already has payments; items can't be removed")
    if delta > 0 and line.kitchen_status != KitchenStatus.new:
        # The kitchen already has this line: bumping its qty would never reach them.
        # Add the extra portions as a new, unsent line instead.
        item = session.get(MenuItem, line.menu_item_id)
        mods = [int(x) for x in line.modifier_ids.split(",") if x.strip().isdigit()]
        add_item(session, order, item, mods, delta, line.note)
        return
    if delta > 0 and line.qty + delta > MAX_QTY:
        raise POSError(f"Quantity can't be more than {MAX_QTY}")
    if delta < 0 and line.kitchen_status != KitchenStatus.new:
        # The kitchen already made (or is making) it: the classic way food leaves unpaid.
        _audit(session, order, AuditKind.removed_after_send, user, line.unit_price * min(-delta, line.qty), line.name)
    line.qty += delta
    if line.qty <= 0:
        session.delete(line)
    else:
        session.add(line)
    session.flush()
    recalc(session, order)
    session.commit()


def set_discount(session: Session, order: Order, amount: int, user: User | None = None) -> None:
    _ensure_open(order)
    if amount < 0:
        raise POSError("Discount can't be negative")
    if paid_amount(session, order):
        raise POSError("This bill already has payments; discount can't change")
    if amount and amount != order.discount:
        _audit(session, order, AuditKind.discount, user, amount)
    order.discount = amount
    recalc(session, order)
    session.commit()


def send_to_kitchen(session: Session, order: Order) -> int:
    _ensure_open(order)
    count = 0
    for line in lines(session, order):
        if line.kitchen_status == KitchenStatus.new:
            line.kitchen_status = KitchenStatus.sent
            session.add(line)
            count += 1
    session.commit()
    return count


def take_payment(
    session: Session,
    order: Order,
    shift: Shift | None,
    user: User,
    method: PaymentMethod,
    amount: int,
    tendered: int | None = None,
    tip: int = 0,
) -> Payment:
    """Apply a (possibly partial) payment. Several payments = split bill.

    A bill that discounts down to zero (comped, 100% promo) is closed with a zero payment."""
    lock(session, order)
    _ensure_open(order)
    if shift is None or shift.closed_at is not None or shift.branch_id != order.branch_id:
        raise POSError("Open a cash shift before taking payments")
    if not lines(session, order):
        raise POSError("The bill is empty")
    due = balance(session, order)
    if amount < 0 or (amount == 0 and due > 0):
        raise POSError("Amount must be greater than zero")
    if amount > due:
        raise POSError("Amount is more than the remaining balance")

    if tip < 0:
        raise POSError("Tip can't be negative")
    change = 0
    if method == PaymentMethod.cash:
        tendered = amount + tip if tendered is None else tendered
        if tendered < amount + tip:
            raise POSError("Cash tendered is less than the amount" + (" plus tip" if tip else ""))
        change = tendered - amount - tip
    else:
        tendered = amount + tip

    payment = Payment(
        order_id=order.id, shift_id=shift.id, user_id=user.id if user else None, method=method,
        amount=amount, tendered=tendered, change=change, tip=tip,
    )
    session.add(payment)
    if amount == due:
        order.status = OrderStatus.paid
        order.closed_at = datetime.now(timezone.utc)
        session.add(order)
        # Same transaction: a sale and its stock deduction are saved together or not at all.
        consume_order(session, order, user)
    session.commit()
    session.refresh(payment)
    return payment


def void_order(session: Session, order: Order, reason: str, user: User | None = None) -> None:
    lock(session, order)
    _ensure_open(order)
    if paid_amount(session, order):
        raise POSError("Orders with payments can't be voided")
    if not reason.strip():
        raise POSError("A reason is required to void an order")
    sent = sum(line.unit_price * line.qty for line in lines(session, order) if line.kitchen_status != KitchenStatus.new)
    _audit(session, order, AuditKind.void, user, order.subtotal,
           reason.strip() + (" (kitchen had already started)" if sent else ""))
    order.status = OrderStatus.void
    order.void_reason = reason.strip()
    order.closed_at = datetime.now(timezone.utc)
    session.add(order)
    session.commit()


def refund_order(session: Session, order: Order, shift: Shift | None, user: User, reason: str,
                 food_wasted: bool = True) -> None:
    """Give a paid bill's money back (manager decision, reason required).

    Every payment is reversed with a negative payment of the same method in the current
    shift, so the drawer and card/QRIS totals of today stay honest. The stock the sale took
    is reversed at the cost it was taken at; if the food was made and can't be resold, the
    same quantities are booked as waste, so the cost moves from COGS to waste instead of
    vanishing. QRIS paid online is queued for an automatic refund through the payment
    provider (services/refunds.py); card money goes back through the bank's EDC terminal.
    """
    lock(session, order)
    if order.status != OrderStatus.paid:
        raise POSError(f"Only paid bills can be refunded (order #{order.id} is {order.status.value})")
    reason = reason.strip()
    if not reason:
        raise POSError("A reason is required to refund a bill")
    if shift is None or shift.closed_at is not None or shift.branch_id != order.branch_id:
        raise POSError("Open a cash shift before refunding: the money leaves today's drawer")
    for p in session.exec(select(Payment).where(Payment.order_id == order.id, Payment.amount >= 0)).all():
        if p.amount or p.tip:
            session.add(Payment(order_id=order.id, shift_id=shift.id, user_id=user.id, method=p.method,
                                amount=-p.amount, tip=-p.tip, tendered=0, change=0))
    note = f"refund of order #{order.id}"
    for m in session.exec(select(StockMovement).where(StockMovement.order_id == order.id,
                                                      StockMovement.reason == MovementReason.sale)).all():
        session.add(StockMovement(branch_id=m.branch_id, ingredient_id=m.ingredient_id, change=-m.change,
                                  reason=MovementReason.sale, unit_cost=m.unit_cost, order_id=order.id,
                                  user_id=user.id, note=note))
        if food_wasted:
            session.add(StockMovement(branch_id=m.branch_id, ingredient_id=m.ingredient_id, change=m.change,
                                      reason=MovementReason.waste, unit_cost=m.unit_cost, order_id=order.id,
                                      user_id=user.id, note=note + " (food made, not resold)"))
    order.status = OrderStatus.refunded
    order.refunded_at = datetime.now(timezone.utc)
    order.refunded_by = user.id
    order.refund_reason = reason
    session.add(order)
    _audit(session, order, AuditKind.refund, user, order.total, reason)
    refunds.plan(session, order, user, reason)  # same transaction: an outage can't lose it
    session.commit()
