"""Sharing the service charge and tips with staff, by hours actually worked.

Pool = service charge collected x staff share + tips. Each person earns points =
hours worked (from the time clock, breaks excluded) x their role's weight, and gets
pool x their points / all points. Amounts are whole currency units and add up exactly
to the pool (largest-remainder rounding), so nobody argues over a missing rupiah.
"""
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_FLOOR, Decimal

from sqlmodel import Session, func, select

from ..config import settings
from ..models import Order, OrderStatus, Payment, Role
from ..timeutil import day_bounds_utc
from . import attendance


def weights() -> dict[str, Decimal]:
    out = {}
    for part in settings.tip_weights.split(","):
        if "=" in part:
            role, w = part.split("=", 1)
            out[role.strip()] = Decimal(w.strip() or 0)
    out.pop(Role.owner.value, None)
    return out


@dataclass
class Share:
    user: object
    minutes: int
    weight: Decimal
    points: Decimal
    amount: int = 0

    @property
    def hours(self) -> float:
        return self.minutes / 60


def pool(session: Session, branch_id: int, start: date, end: date) -> dict:
    lo, hi = day_bounds_utc(start, end)
    service = session.exec(select(func.coalesce(func.sum(Order.service_charge), 0)).where(
        Order.branch_id == branch_id, Order.status == OrderStatus.paid, Order.closed_at >= lo,
        Order.closed_at < hi)).one()
    tips = session.exec(select(func.coalesce(func.sum(Payment.tip), 0)).join(Order, Order.id == Payment.order_id)
                        .where(Order.branch_id == branch_id, Payment.created_at >= lo, Payment.created_at < hi)).one()
    staff_service = int(Decimal(service) * Decimal(str(settings.service_charge_staff_share)))
    return {"service_charge": service, "service_to_staff": staff_service, "house_keeps": service - staff_service,
            "tips": tips, "total": staff_service + tips}


def distribute(session: Session, branch_id: int, start: date, end: date) -> dict:
    p = pool(session, branch_id, start, end)
    w = weights()
    shares = []
    for r in attendance.report(session, branch_id, start, end):
        weight = w.get(r.user.role.value, Decimal(0))
        if r.user.role == Role.owner or weight <= 0 or r.worked_minutes <= 0:
            continue
        shares.append(Share(user=r.user, minutes=r.worked_minutes, weight=weight,
                            points=Decimal(r.worked_minutes) / 60 * weight))
    total_points = sum((s.points for s in shares), Decimal(0))
    unit = 10 ** settings.currency_decimals  # pay whole rupiah / euro, not fractions
    if total_points and p["total"]:
        units = p["total"] // unit
        exact = [Decimal(units) * s.points / total_points for s in shares]
        floors = [int(x.to_integral_value(rounding=ROUND_FLOOR)) for x in exact]
        left = units - sum(floors)
        for i in sorted(range(len(shares)), key=lambda i: exact[i] - floors[i], reverse=True)[:left]:
            floors[i] += 1
        for s, f in zip(shares, floors, strict=True):
            s.amount = f * unit
        p["unallocated"] = p["total"] - units * unit
    else:
        p["unallocated"] = p["total"]
    shares.sort(key=lambda s: -s.amount)
    return {"pool": p, "shares": shares, "total_points": total_points, "weights": w}
