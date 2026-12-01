"""Financial summary and KPIs.

Net sales = bill subtotals after discounts, excluding tax and service charge.
COGS = recipe cost of what was sold (from 'sale' stock movements at average cost).
Prime cost = COGS + labor, the restaurant industry's main cost-control number.
"""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from sqlmodel import Session, select

from ..models import (
    Branch,
    Expense,
    MovementReason,
    Order,
    OrderItem,
    OrderStatus,
    OrderType,
    Payment,
    RecipeLine,
    StockMovement,
)
from ..money import round_half_up
from ..timeutil import as_utc, day_bounds_utc, local, today
from . import attendance


@dataclass
class Summary:
    start: date
    end: date
    branch_ids: list[int]
    orders: int = 0
    covers: int = 0
    gross_takings: int = 0  # what customers paid: net + service + tax
    net_sales: int = 0
    discounts: int = 0
    service_charge: int = 0
    tax: int = 0
    voids: int = 0
    void_value: int = 0
    refunds: int = 0  # bills refunded in the period (they also drop out of net sales)
    refund_value: int = 0
    cogs: int = 0
    waste_cost: int = 0
    labor_cost: int = 0
    labor_minutes: int = 0
    expenses: int = 0
    recipe_coverage: float | None = None  # % of item revenue that has a recipe (COGS reliability)
    by_method: dict = field(default_factory=dict)
    by_type: dict = field(default_factory=dict)
    by_day: dict = field(default_factory=dict)
    by_hour: dict = field(default_factory=dict)
    top_items: list = field(default_factory=list)
    expenses_by_category: dict = field(default_factory=dict)

    # ---- KPIs (None when the denominator is zero)
    @staticmethod
    def _pct(a, b):
        return a / b * 100 if b else None

    @property
    def avg_ticket(self):
        return self.net_sales / self.orders if self.orders else None

    @property
    def food_cost_pct(self):
        return self._pct(self.cogs, self.net_sales)

    @property
    def labor_cost_pct(self):
        return self._pct(self.labor_cost, self.net_sales)

    @property
    def prime_cost(self):
        return self.cogs + self.labor_cost

    @property
    def prime_cost_pct(self):
        return self._pct(self.prime_cost, self.net_sales)

    @property
    def sales_per_labor_hour(self):
        return self.net_sales / (self.labor_minutes / 60) if self.labor_minutes else None

    @property
    def gross_profit(self):
        return self.net_sales - self.cogs

    @property
    def operating_profit(self):
        return self.net_sales - self.cogs - self.waste_cost - self.labor_cost - self.expenses

    @property
    def operating_margin(self):
        return self._pct(self.operating_profit, self.net_sales)

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1


def summarize(session: Session, branch_ids: list[int], start: date, end: date, top_n: int = 10) -> Summary:
    s = Summary(start=start, end=end, branch_ids=branch_ids)
    lo, hi = day_bounds_utc(start, end)

    orders = list(session.exec(select(Order).where(
        Order.branch_id.in_(branch_ids), Order.status == OrderStatus.paid, Order.closed_at >= lo, Order.closed_at < hi,
    )))
    order_ids = [o.id for o in orders]
    by_day = {start + timedelta(days=i): 0 for i in range(s.days)}
    by_hour = {h: 0 for h in range(24)}
    by_type = {t.value: {"orders": 0, "net": 0} for t in OrderType}
    for o in orders:
        s.orders += 1
        s.net_sales += o.subtotal
        s.discounts += o.discount + o.promo_discount
        s.service_charge += o.service_charge
        s.tax += o.tax
        s.gross_takings += o.total
        if o.order_type == OrderType.dine_in:
            s.covers += o.guests
        closed = local(o.closed_at)
        by_day[closed.date()] = by_day.get(closed.date(), 0) + o.subtotal
        by_hour[closed.hour] += o.subtotal
        by_type[o.order_type.value]["orders"] += 1
        by_type[o.order_type.value]["net"] += o.subtotal
    s.by_day, s.by_hour, s.by_type = by_day, by_hour, by_type

    voided = session.exec(select(Order).where(
        Order.branch_id.in_(branch_ids), Order.status == OrderStatus.void, Order.closed_at >= lo, Order.closed_at < hi,
    )).all()
    s.voids = len(voided)
    s.void_value = sum(o.subtotal + o.discount + o.promo_discount for o in voided)

    refunded = session.exec(select(Order).where(
        Order.branch_id.in_(branch_ids), Order.status == OrderStatus.refunded, Order.refunded_at >= lo,
        Order.refunded_at < hi,
    )).all()
    s.refunds, s.refund_value = len(refunded), sum(o.total for o in refunded)

    if order_ids:
        s.by_method = defaultdict(int)
        for p in session.exec(select(Payment).where(Payment.order_id.in_(order_ids))):
            s.by_method[p.method.value] += p.amount
        s.by_method = dict(sorted(s.by_method.items(), key=lambda kv: -kv[1]))

        items: dict[str, dict] = {}
        with_recipe = {r.menu_item_id for r in session.exec(select(RecipeLine).where(RecipeLine.menu_item_id.is_not(None)))}
        covered = total_line_revenue = 0
        for line in session.exec(select(OrderItem).where(OrderItem.order_id.in_(order_ids))):
            revenue = line.unit_price * line.qty
            row = items.setdefault(line.name, {"name": line.name, "qty": 0, "revenue": 0})
            row["qty"] += line.qty
            row["revenue"] += revenue
            total_line_revenue += revenue
            if line.menu_item_id in with_recipe:
                covered += revenue
        s.top_items = sorted(items.values(), key=lambda r: -r["revenue"])[:top_n]
        s.recipe_coverage = covered / total_line_revenue * 100 if total_line_revenue else None

    # Sum exact costs and round once: rounding every movement drifts by up to half a unit each.
    cogs = waste = Decimal(0)
    for m in session.exec(select(StockMovement).where(
        StockMovement.branch_id.in_(branch_ids), StockMovement.created_at >= lo, StockMovement.created_at < hi,
        StockMovement.reason.in_([MovementReason.sale, MovementReason.waste]),
    )):
        cost = -Decimal(m.change) * Decimal(m.unit_cost)
        if m.reason == MovementReason.sale:
            cogs += cost
        else:
            waste += cost
    s.cogs, s.waste_cost = round_half_up(cogs), round_half_up(waste)

    for bid in branch_ids:
        for row in attendance.report(session, bid, start, end):
            s.labor_cost += row.labor_cost
            s.labor_minutes += row.worked_minutes

    by_cat: dict[str, int] = defaultdict(int)
    for e in session.exec(select(Expense).where(Expense.branch_id.in_(branch_ids), Expense.day >= start,
                                                Expense.day <= end)):
        by_cat[e.category.value] += e.amount
        s.expenses += e.amount
    s.expenses_by_category = dict(sorted(by_cat.items(), key=lambda kv: -kv[1]))
    return s


def previous_period(start: date, end: date) -> tuple[date, date]:
    length = (end - start).days + 1
    return start - timedelta(days=length), start - timedelta(days=1)


def change_pct(now: float | int | None, before: float | int | None) -> float | None:
    if now is None or not before:
        return None
    return (now - before) / abs(before) * 100


PERIODS = {
    "today": "Today",
    "yesterday": "Yesterday",
    "7d": "Last 7 days",
    "30d": "Last 30 days",
    "month": "This month",
    "last_month": "Last month",
}


def resolve_period(period: str, start: str | None = None, end: str | None = None) -> tuple[date, date, str]:
    d = today()
    if period == "custom" and start and end:
        try:
            a, b = date.fromisoformat(start), date.fromisoformat(end)
            return (min(a, b), max(a, b), "custom")
        except ValueError:
            pass
    if period == "today":
        return d, d, period
    if period == "yesterday":
        return d - timedelta(days=1), d - timedelta(days=1), period
    if period == "30d":
        return d - timedelta(days=29), d, period
    if period == "month":
        return d.replace(day=1), d, period
    if period == "last_month":
        last = d.replace(day=1) - timedelta(days=1)
        return last.replace(day=1), last, period
    return d - timedelta(days=6), d, "7d"


def branch_rows(session: Session, branches: list[Branch], start: date, end: date) -> list[dict]:
    prev = previous_period(start, end)
    rows = []
    for b in branches:
        now = summarize(session, [b.id], start, end, top_n=0)
        before = summarize(session, [b.id], *prev, top_n=0)
        rows.append({"branch": b, "s": now, "sales_change": change_pct(now.net_sales, before.net_sales)})
    return sorted(rows, key=lambda r: -r["s"].net_sales)


def as_of_note(s: Summary) -> str:
    return f"{s.start:%d %b %Y} – {s.end:%d %b %Y}" if s.start != s.end else f"{s.start:%d %b %Y}"


__all__ = ["Summary", "summarize", "previous_period", "change_pct", "resolve_period", "branch_rows", "PERIODS",
           "as_utc"]
