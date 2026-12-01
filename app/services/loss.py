"""Loss prevention: who voids, discounts, removes sent items or runs short on cash
more than the rest of the team.

Rules are deliberately simple and explainable, because a flag is a reason to look at
the details, not proof. A person is flagged when, over the period, they have at least
MIN_EVENTS of something AND their rate is at least RATE_MULTIPLE times the team's.
"""
from dataclasses import dataclass, field
from datetime import date

from sqlmodel import Session, select

from ..config import settings
from ..models import AuditEvent, AuditKind, Order, OrderStatus, Shift, User
from ..timeutil import day_bounds_utc
from .campaigns import code_discount

MIN_EVENTS = 3
RATE_MULTIPLE = 2.0


@dataclass
class StaffRisk:
    user: User
    orders: int = 0
    sales: int = 0  # net sales on bills they rang
    voids: int = 0
    void_value: int = 0
    discounts: int = 0
    discount_value: int = 0
    removals: int = 0
    removal_value: int = 0
    refunds: int = 0  # on bills they rang
    refund_value: int = 0
    shifts: int = 0
    short_shifts: int = 0
    cash_variance: int = 0  # sum of counted - expected (negative = short)
    flags: list[str] = field(default_factory=list)

    @property
    def base(self) -> int:
        """Everything they rang up, before voids and discounts: the denominator for rates."""
        return self.sales + self.void_value + self.discount_value

    def rate(self, value: int) -> float:
        return value / self.base * 100 if self.base else 0.0

    @property
    def void_rate(self):
        return self.rate(self.void_value)

    @property
    def discount_rate(self):
        return self.rate(self.discount_value)

    @property
    def removal_rate(self):
        return self.rate(self.removal_value)

    @property
    def refund_rate(self):
        return self.rate(self.refund_value)


def staff_risk(session: Session, branch_ids: list[int], start: date, end: date) -> dict:
    lo, hi = day_bounds_utc(start, end)
    rows: dict[int, StaffRisk] = {}

    def row(uid: int | None) -> StaffRisk | None:
        if uid is None:
            return None
        if uid not in rows:
            user = session.get(User, uid)
            if not user:
                return None
            rows[uid] = StaffRisk(user=user)
        return rows[uid]

    orders = session.exec(select(Order).where(Order.branch_id.in_(branch_ids), Order.closed_at >= lo,
                                              Order.closed_at < hi, Order.status != OrderStatus.open)).all()
    for o in orders:
        r = row(o.user_id)
        if r is None:
            continue
        if o.status in (OrderStatus.paid, OrderStatus.refunded):  # rung up and paid, whatever happened after
            r.orders += 1
            r.sales += o.subtotal
            # Manual discounts and promo codes a staff member typed in; automatic campaigns
            # (happy hour etc.) aren't anyone's decision, so they don't count here.
            typed = o.discount + code_discount(o)
            if typed:
                r.discounts += 1
                r.discount_value += typed
        else:
            r.voids += 1
            r.void_value += o.subtotal

    for e in session.exec(select(AuditEvent).where(AuditEvent.branch_id.in_(branch_ids),
                                                   AuditEvent.kind.in_([AuditKind.removed_after_send, AuditKind.refund]),
                                                   AuditEvent.created_at >= lo, AuditEvent.created_at < hi)):
        r = row(e.staff_id)
        if r and e.kind == AuditKind.refund:
            r.refunds += 1
            r.refund_value += e.amount
        elif r:
            r.removals += 1
            r.removal_value += e.amount

    tolerance = settings.cash_variance_tolerance
    for s in session.exec(select(Shift).where(Shift.branch_id.in_(branch_ids), Shift.closed_at >= lo,
                                              Shift.closed_at < hi)):
        r = row(s.opened_by)
        if r is None or s.counted_cash is None or s.expected_cash is None:
            continue
        diff = s.counted_cash - s.expected_cash
        r.shifts += 1
        r.cash_variance += diff
        if diff < -tolerance:
            r.short_shifts += 1

    staff = [r for r in rows.values() if r.orders or r.voids or r.shifts or r.removals or r.refunds]
    team_base = sum(r.base for r in staff)
    team = {
        "void_rate": sum(r.void_value for r in staff) / team_base * 100 if team_base else 0.0,
        "discount_rate": sum(r.discount_value for r in staff) / team_base * 100 if team_base else 0.0,
        "removal_rate": sum(r.removal_value for r in staff) / team_base * 100 if team_base else 0.0,
        "refund_rate": sum(r.refund_value for r in staff) / team_base * 100 if team_base else 0.0,
    }
    for r in staff:
        for label, count, rate, key in (("Voids", r.voids, r.void_rate, "void_rate"),
                                        ("Discounts", r.discounts, r.discount_rate, "discount_rate"),
                                        ("Items removed after sending", r.removals, r.removal_rate, "removal_rate"),
                                        ("Refunds", r.refunds, r.refund_rate, "refund_rate")):
            if count >= MIN_EVENTS and rate >= RATE_MULTIPLE * team[key] and rate > 0:
                multiple = rate / team[key] if team[key] else None
                r.flags.append(f"{label}: {rate:.1f}% of sales" + (f", {multiple:.1f}× the team" if multiple else ""))
        if r.short_shifts >= 2:
            r.flags.append(f"Cash short beyond tolerance on {r.short_shifts} of {r.shifts} shifts")
    staff.sort(key=lambda r: (-len(r.flags), -(r.void_value + r.removal_value + r.discount_value + r.refund_value)))

    events = session.exec(select(AuditEvent).where(AuditEvent.branch_id.in_(branch_ids),
                                                   AuditEvent.created_at >= lo, AuditEvent.created_at < hi)
                          .order_by(AuditEvent.created_at.desc()).limit(100)).all()
    names = {r.user.id: r.user.name for r in staff}
    for uid in {e.user_id for e in events} | {e.staff_id for e in events}:
        if uid and uid not in names:
            u = session.get(User, uid)
            names[uid] = u.name if u else "?"
    return {"staff": staff, "team": team, "events": events, "names": names,
            "flagged": [r for r in staff if r.flags]}
