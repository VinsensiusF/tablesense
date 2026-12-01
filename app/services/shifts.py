from datetime import datetime, timezone

from sqlmodel import Session, func, select

from ..models import AuditEvent, AuditKind, Order, OrderStatus, Payment, PaymentMethod, Shift, User
from .errors import POSError


def current_shift(session: Session, branch_id: int) -> Shift | None:
    return session.exec(
        select(Shift).where(Shift.branch_id == branch_id, Shift.closed_at.is_(None))
    ).first()


def open_shift(session: Session, branch_id: int, user: User, opening_float: int) -> Shift:
    if current_shift(session, branch_id):
        raise POSError("A shift is already open for this branch")
    if opening_float < 0:
        raise POSError("Opening float can't be negative")
    shift = Shift(branch_id=branch_id, opened_by=user.id, opening_float=opening_float)
    session.add(shift)
    session.commit()
    session.refresh(shift)
    return shift


def totals_by_method(session: Session, shift: Shift) -> dict[str, int]:
    rows = session.exec(
        select(Payment.method, func.sum(Payment.amount)).where(Payment.shift_id == shift.id).group_by(Payment.method)
    ).all()
    result = {m.value: 0 for m in PaymentMethod}
    for method, total in rows:
        result[PaymentMethod(method).value] = total or 0
    return result


def cash_tips(session: Session, shift: Shift) -> int:
    return session.exec(select(func.coalesce(func.sum(Payment.tip), 0)).where(
        Payment.shift_id == shift.id, Payment.method == PaymentMethod.cash)).one()


def tips(session: Session, shift: Shift) -> int:
    return session.exec(select(func.coalesce(func.sum(Payment.tip), 0)).where(Payment.shift_id == shift.id)).one()


def expected_cash(session: Session, shift: Shift) -> int:
    """Float + cash sales + cash tips (tips stay in the drawer until they're paid out)."""
    return shift.opening_float + totals_by_method(session, shift)["cash"] + cash_tips(session, shift)


def summary(session: Session, shift: Shift) -> dict:
    by_method = totals_by_method(session, shift)
    paid_orders = session.exec(
        select(func.count(func.distinct(Payment.order_id))).where(Payment.shift_id == shift.id)
    ).one()
    open_orders = session.exec(
        select(func.count(Order.id)).where(Order.branch_id == shift.branch_id, Order.status == OrderStatus.open)
    ).one()
    return {
        "by_method": by_method,
        "takings": sum(by_method.values()),
        "orders": paid_orders or 0,
        "open_orders": open_orders or 0,
        "tips": tips(session, shift),
        "expected_cash": expected_cash(session, shift),
    }


def close_shift(session: Session, shift: Shift, user: User, counted_cash: int) -> int:
    """Close the drawer and return the variance (counted - expected). Negative = cash short."""
    if shift.closed_at is not None:
        raise POSError("Shift is already closed")
    if counted_cash < 0:
        raise POSError("Counted cash can't be negative")
    shift.expected_cash = expected_cash(session, shift)
    shift.counted_cash = counted_cash
    shift.closed_by = user.id
    shift.closed_at = datetime.now(timezone.utc)
    session.add(shift)
    variance = counted_cash - shift.expected_cash
    if variance:
        session.add(AuditEvent(branch_id=shift.branch_id, kind=AuditKind.cash_variance, user_id=user.id,
                               staff_id=shift.opened_by, shift_id=shift.id, amount=variance,
                               note="over" if variance > 0 else "short"))
    session.commit()
    return variance
