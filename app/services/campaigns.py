"""Campaign engine: happy hours, promo codes, buy-X-get-Y, combo prices and so on.

A campaign is a row of plain rules (when, where, which items, what reward, conditions).
evaluate() runs every active campaign against an open bill and returns what applies;
recalc() in orders.py stores the result on the bill. Once a bill is paid it is never
re-evaluated, so editing or ending a campaign never rewrites past sales.

Timing is per line: a dish counts for a happy hour if it was ordered during it, even if
the bill is paid after the happy hour has ended.

Stacking: every eligible stackable campaign applies; among non-stackable ones only the
one that saves the guest the most applies.
"""
import json
from dataclasses import dataclass
from datetime import date, datetime, time

from sqlmodel import Session, func, select

from ..models import (
    AuditKind,
    Campaign,
    Category,
    MenuItem,
    Order,
    OrderItem,
    OrderStatus,
    OrderType,
    RewardKind,
    User,
)
from ..money import format_money
from ..timeutil import as_utc, day_bounds_utc, now_local, tz
from .errors import POSError

DAY_LETTERS = "MTWTFSS"

# Presets prefill the "new campaign" form; owners can change any field.
PRESETS = {
    "happy_hour": {"name": "Happy hour", "reward": "percent_off", "value": 20, "days": "01234",
                   "start_time": "15:00", "end_time": "18:00", "stackable": False},
    "promo_code": {"name": "Promo code", "reward": "percent_off", "value": 10, "code": "WELCOME10",
                   "min_spend": 100000, "max_uses": 100, "max_discount": 50000},
    "bogo": {"name": "Buy 1 get 1", "reward": "buy_x_get_y", "buy_qty": 1, "get_qty": 1, "value": 100},
    "bundle": {"name": "Combo deal", "reward": "bundle", "buy_qty": 2, "value": 50000},
    "set_price": {"name": "Lunch special", "reward": "fixed_price", "value": 35000, "days": "01234",
                  "start_time": "11:00", "end_time": "14:00"},
    "takeaway": {"name": "Takeaway discount", "reward": "amount_off", "value": 10000, "order_types": "takeaway"},
}


def ids(text: str) -> set[int]:
    return {int(x) for x in text.split(",") if x.strip().isdigit()}


def names(text: str) -> set[str]:
    return {x.strip() for x in text.split(",") if x.strip()}


def normalize_code(code: str) -> str:
    return "".join(code.split()).upper()


# ------------------------------------------------------------------ eligibility


def runs_on(c: Campaign, day: date) -> bool:
    return (not c.starts_on or day >= c.starts_on) and (not c.ends_on or day <= c.ends_on)


def in_window(c: Campaign, at: datetime) -> bool:
    """at is local time. Handles windows that run past midnight (22:00-02:00)."""
    wd = at.weekday()
    if c.start_time is None or c.end_time is None:
        return str(wd) in c.days and runs_on(c, at.date())
    t = at.time().replace(tzinfo=None)
    if c.start_time <= c.end_time:
        return str(wd) in c.days and c.start_time <= t < c.end_time and runs_on(c, at.date())
    if t >= c.start_time:
        return str(wd) in c.days and runs_on(c, at.date())
    # the after-midnight part belongs to the previous day's campaign
    from datetime import timedelta

    prev = at - timedelta(days=1)
    return t < c.end_time and str(prev.weekday()) in c.days and runs_on(c, prev.date())


def item_in_scope(c: Campaign, item_id: int, category_id: int | None) -> bool:
    cats, items = ids(c.category_ids), ids(c.item_ids)
    if not cats and not items:
        return True
    return item_id in items or (category_id is not None and category_id in cats)


def bill_matches(c: Campaign, order: Order) -> bool:
    if not c.active:
        return False
    if c.branch_ids and order.branch_id not in ids(c.branch_ids):
        return False
    if c.order_types and order.order_type.value not in names(c.order_types):
        return False
    return True


def uses(session: Session, c: Campaign, exclude_order_id: int | None = None) -> int:
    """Bills (not voided) that got this campaign. A branch server only sees its own bills,
    so a global limit is exact at HQ and per branch while offline."""
    q = select(func.count()).select_from(Order).where(Order.promo_ids.contains(f",{c.uuid},"),
                                                      Order.status != OrderStatus.void)
    if exclude_order_id:
        q = q.where(Order.id != exclude_order_id)
    return session.exec(q).one()


def same_window(session: Session, earlier: datetime) -> bool:
    """True if every campaign that is running now was also running at `earlier`, and vice versa."""
    zone = tz()
    then, now = as_utc(earlier).astimezone(zone), now_local()
    return all(in_window(c, then) == in_window(c, now) for c in session.exec(select(Campaign).where(Campaign.active)))


# ------------------------------------------------------------------ rewards


def reward(c: Campaign, units: list[int], bill_wide: bool) -> int:
    """Discount for the eligible unit prices (one entry per portion)."""
    if not units:
        return 0
    total = sum(units)
    if c.reward == RewardKind.percent_off:
        amount = total * max(0, min(c.value, 100)) // 100
    elif c.reward == RewardKind.amount_off:
        amount = c.value if bill_wide else c.value * len(units)
    elif c.reward == RewardKind.fixed_price:
        amount = sum(max(0, p - c.value) for p in units)
    elif c.reward == RewardKind.buy_x_get_y:
        group = max(c.buy_qty, 1) + max(c.get_qty, 1)
        ranked = sorted(units, reverse=True)  # the cheapest in each group is the free one
        pct = max(0, min(c.value or 100, 100))
        amount = 0
        for g in range(len(ranked) // group):
            chunk = ranked[g * group:(g + 1) * group]
            amount += sum(chunk[-max(c.get_qty, 1):]) * pct // 100
    elif c.reward == RewardKind.bundle:
        size = max(c.buy_qty, 1)
        ranked = sorted(units, reverse=True)  # bundle the dearest items first: best for the guest
        amount = sum(max(0, sum(ranked[g * size:(g + 1) * size]) - c.value) for g in range(len(ranked) // size))
    else:
        amount = 0
    if c.max_discount:
        amount = min(amount, c.max_discount)
    return max(0, min(amount, total))


@dataclass
class Applied:
    campaign: Campaign
    amount: int

    def as_dict(self) -> dict:
        return {"uuid": self.campaign.uuid, "name": self.campaign.name, "amount": self.amount,
                "code": self.campaign.code}


def evaluate(session: Session, order: Order, lines: list[OrderItem], campaigns: list[Campaign] | None = None,
             codes: set[str] | None = None) -> list[Applied]:
    if campaigns is None:
        campaigns = list(session.exec(select(Campaign).where(Campaign.active)))
    codes = names(order.promo_codes) if codes is None else codes
    line_total = sum(line.unit_price * line.qty for line in lines)
    cats = {m.id: m.category_id for m in session.exec(
        select(MenuItem).where(MenuItem.id.in_({line.menu_item_id for line in lines})))} if lines else {}
    zone = tz()
    candidates: list[Applied] = []
    for c in campaigns:
        if not bill_matches(c, order) or line_total < c.min_spend:
            continue
        if c.code and c.code not in codes:
            continue
        if c.max_uses and uses(session, c, exclude_order_id=order.id) >= c.max_uses:
            continue
        units = []
        for line in lines:
            if item_in_scope(c, line.menu_item_id, cats.get(line.menu_item_id)) and \
                    in_window(c, as_utc(line.added_at).astimezone(zone)):
                units += [line.unit_price] * line.qty
        bill_wide = not c.category_ids and not c.item_ids
        amount = reward(c, units, bill_wide)
        if amount > 0:
            candidates.append(Applied(c, amount))
    stack = [a for a in candidates if a.campaign.stackable]
    best = max((a for a in candidates if not a.campaign.stackable), key=lambda a: a.amount, default=None)
    applied = ([best] if best else []) + stack
    # never discount past zero
    room, out = line_total, []
    for a in applied:
        a.amount = min(a.amount, room)
        room -= a.amount
        if a.amount:
            out.append(a)
    return out


def store(order: Order, applied: list[Applied]) -> None:
    order.promo_discount = sum(a.amount for a in applied)
    order.promo_ids = ("," + ",".join(a.campaign.uuid for a in applied) + ",") if applied else ""
    order.promo_detail = json.dumps([a.as_dict() for a in applied]) if applied else ""


def detail(order: Order) -> list[dict]:
    try:
        return json.loads(order.promo_detail) if order.promo_detail else []
    except ValueError:
        return []


def code_discount(order: Order) -> int:
    """The part of a bill's promo discount that came from codes a staff member typed in."""
    return sum(d.get("amount", 0) for d in detail(order) if d.get("code"))


# ------------------------------------------------------------------ codes on a bill


def apply_code(session: Session, order: Order, raw: str, user: User | None = None) -> Campaign:
    from . import orders as svc

    svc._ensure_open(order)
    if svc.paid_amount(session, order):
        raise POSError("This bill already has payments; discounts can't change")
    code = normalize_code(raw)
    c = session.exec(select(Campaign).where(Campaign.code == code)).first() if code else None
    lines = svc.lines(session, order)
    line_total = sum(line.unit_price * line.qty for line in lines)
    today = now_local().date()
    if c is None or not c.active:
        raise POSError("That code doesn't exist")
    if c.starts_on and today < c.starts_on:
        raise POSError(f"Code {code} starts on {c.starts_on:%d %b %Y}")
    if c.ends_on and today > c.ends_on:
        raise POSError(f"Code {code} expired on {c.ends_on:%d %b %Y}")
    if not bill_matches(c, order):
        raise POSError(f"Code {code} isn't valid for this branch or order type")
    if c.max_uses and uses(session, c, exclude_order_id=order.id) >= c.max_uses:
        raise POSError(f"Code {code} has been used up ({c.max_uses} uses)")
    if line_total < c.min_spend:
        raise POSError(f"Code {code} needs a minimum spend of {format_money(c.min_spend)}")
    codes = names(order.promo_codes) | {code}
    if not any(a.campaign.id == c.id for a in evaluate(session, order, lines, codes=codes)):
        raise POSError(f"Code {code} doesn't apply to anything on this bill right now")
    order.promo_codes = ",".join(sorted(codes))
    svc.recalc(session, order)
    got = next((d["amount"] for d in detail(order) if d["uuid"] == c.uuid), 0)
    svc._audit(session, order, AuditKind.discount, user, got, f"Code {code}")
    session.commit()
    return c


def remove_code(session: Session, order: Order, raw: str) -> None:
    from . import orders as svc

    svc._ensure_open(order)
    if svc.paid_amount(session, order):
        raise POSError("This bill already has payments; discounts can't change")
    order.promo_codes = ",".join(sorted(names(order.promo_codes) - {normalize_code(raw)}))
    svc.recalc(session, order)
    session.commit()


# ------------------------------------------------------------------ display


def live_now(session: Session, branch_id: int, order_type: OrderType | None = None) -> list[Campaign]:
    """Automatic campaigns running at this moment (for banners on the POS and guest menu)."""
    at = now_local()
    out = []
    for c in session.exec(select(Campaign).where(Campaign.active, Campaign.code == "")):
        if c.branch_ids and branch_id not in ids(c.branch_ids):
            continue
        if order_type and c.order_types and order_type.value not in names(c.order_types):
            continue
        if in_window(c, at):
            out.append(c)
    return out


def item_badges(campaigns: list[Campaign], items: list[MenuItem]) -> dict[int, str]:
    """{menu_item_id: short label} for items a live campaign covers."""
    out: dict[int, str] = {}
    for c in campaigns:
        label = short_reward(c)
        for i in items:
            if (c.category_ids or c.item_ids) and item_in_scope(c, i.id, i.category_id) and i.id not in out:
                out[i.id] = label
    return out


def short_reward(c: Campaign) -> str:
    r = c.reward
    if r == RewardKind.percent_off:
        return f"-{c.value}%"
    if r == RewardKind.amount_off:
        return f"-{format_money(c.value, False)}"
    if r == RewardKind.fixed_price:
        return f"now {format_money(c.value, False)}"
    if r == RewardKind.buy_x_get_y:
        free = "free" if (c.value or 100) >= 100 else f"{c.value}% off"
        return f"buy {c.buy_qty} get {c.get_qty} {free}"
    if r == RewardKind.bundle:
        return f"any {c.buy_qty} for {format_money(c.value, False)}"
    return ""


def describe(session: Session, c: Campaign) -> str:
    parts = [short_reward(c)]
    cats, items = ids(c.category_ids), ids(c.item_ids)
    if cats or items:
        scope = [x.name for x in session.exec(select(Category).where(Category.id.in_(cats)))] if cats else []
        scope += [x.name for x in session.exec(select(MenuItem).where(MenuItem.id.in_(items)))] if items else []
        parts.append("on " + ", ".join(scope))
    else:
        parts.append("on the whole bill" if c.reward == RewardKind.amount_off else "on the whole menu")
    if sorted(c.days) != list("0123456"):
        parts.append("".join(DAY_LETTERS[d] if str(d) in c.days else "·" for d in range(7)))
    if c.start_time and c.end_time:
        parts.append(f"{c.start_time:%H:%M}–{c.end_time:%H:%M}")
    if c.starts_on or c.ends_on:
        parts.append(f"{c.starts_on or '…'} → {c.ends_on or '…'}")
    if c.order_types:
        parts.append(c.order_types.replace("_", "-").replace(",", "/") + " only")
    if c.min_spend:
        parts.append(f"min spend {format_money(c.min_spend, False)}")
    if c.max_discount:
        parts.append(f"max {format_money(c.max_discount, False)} off")
    if c.code:
        parts.append(f"code {c.code}")
    if c.max_uses:
        parts.append(f"limit {c.max_uses} bills")
    if c.stackable:
        parts.append("stacks")
    return " · ".join(parts)


def report(session: Session, branch_ids: list[int], start: date, end: date) -> list[dict]:
    """Per campaign: paid bills, discount given, net sales on those bills, and how
    concentrated code use is on one staff member (a code typed on every bill by one
    cashier is a classic way to pocket the difference)."""
    lo, hi = day_bounds_utc(start, end)
    rows: dict[str, dict] = {}
    q = select(Order).where(Order.branch_id.in_(branch_ids), Order.promo_ids != "", Order.status == OrderStatus.paid,
                            Order.closed_at >= lo, Order.closed_at < hi)
    for o in session.exec(q):
        for d in detail(o):
            r = rows.setdefault(d["uuid"], {"name": d["name"], "code": d.get("code", ""), "bills": 0, "discount": 0,
                                            "sales": 0, "by_staff": {}})
            r["bills"] += 1
            r["discount"] += d["amount"]
            r["sales"] += o.subtotal
            if o.user_id:
                r["by_staff"][o.user_id] = r["by_staff"].get(o.user_id, 0) + 1
    for r in rows.values():
        uid, n = max(r["by_staff"].items(), key=lambda kv: kv[1], default=(None, 0))
        r["top_staff_id"], r["top_staff_share"] = uid, (n / r["bills"] if r["bills"] else 0.0)
    return sorted(rows.values(), key=lambda r: -r["discount"])


# ------------------------------------------------------------------ form parsing


def parse_time(value: str) -> time | None:
    value = (value or "").strip()
    if not value:
        return None
    try:
        return time.fromisoformat(value)
    except ValueError as exc:
        raise POSError(f"'{value}' isn't a time like 16:00") from exc


def parse_date(value: str) -> date | None:
    value = (value or "").strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise POSError(f"'{value}' isn't a date") from exc


def validate(c: Campaign) -> None:
    if not c.name.strip():
        raise POSError("Give the campaign a name")
    if (c.start_time is None) != (c.end_time is None):
        raise POSError("Set both a start and an end time, or neither for all day")
    if c.start_time is not None and c.start_time == c.end_time:
        raise POSError("Start and end time are the same; leave both empty for all day")
    if c.code and not all(ch.isalnum() or ch in "-_" for ch in c.code):
        raise POSError("Codes can only use letters, digits, - and _")
    if c.min_spend < 0 or c.max_discount < 0 or c.max_uses < 0:
        raise POSError("Minimum spend, cap and use limit can't be negative")
    if not c.days:
        raise POSError("Pick at least one day")
    if c.reward == RewardKind.percent_off and not 0 < c.value <= 100:
        raise POSError("Percent off must be between 1 and 100")
    if c.reward in (RewardKind.amount_off, RewardKind.fixed_price, RewardKind.bundle) and c.value <= 0:
        raise POSError("Set an amount")
    if c.reward == RewardKind.buy_x_get_y and (c.buy_qty < 1 or c.get_qty < 1):
        raise POSError("Buy X get Y needs both quantities")
    if c.reward == RewardKind.bundle and c.buy_qty < 2:
        raise POSError("A bundle needs at least 2 items")
    if c.starts_on and c.ends_on and c.ends_on < c.starts_on:
        raise POSError("The end date is before the start date")
