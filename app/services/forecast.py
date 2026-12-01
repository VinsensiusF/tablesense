"""Local, free analytics: demand forecast, reorder suggestions, menu engineering.

No AI API needed. These are classic restaurant techniques that run on your own data:
- Forecast: average quantity sold on the same weekday over the last few weeks
  (a Saturday looks like past Saturdays, not like a Tuesday).
- Reorder: forecast dishes x recipes = ingredients needed, minus stock on hand.
- Menu engineering (Kasavana & Smith): classify each dish by popularity and profit
  per plate into Stars, Plowhorses, Puzzles and Dogs.
"""
import math
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from sqlmodel import Session, select

from ..config import settings
from ..models import Ingredient, MenuItem, Order, OrderItem, OrderStatus, Supplier
from ..timeutil import day_bounds_utc, local
from . import inventory as inv


def _daily_item_sales(session: Session, branch_ids: list[int], start: date, end: date) -> dict[date, dict[int, int]]:
    lo, hi = day_bounds_utc(start, end)
    rows = session.exec(
        select(OrderItem.menu_item_id, OrderItem.qty, Order.closed_at)
        .join(Order, Order.id == OrderItem.order_id)
        .where(Order.branch_id.in_(branch_ids), Order.status == OrderStatus.paid,
               Order.closed_at >= lo, Order.closed_at < hi)
    ).all()
    out: dict[date, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    for item_id, qty, closed in rows:
        out[local(closed).date()][item_id] += qty
    return out


def demand_forecast(session: Session, branch_ids: list[int], day: date, weeks: int = 4) -> list[dict]:
    """Expected portions per dish on `day`, from the same weekday in the previous `weeks` weeks."""
    history_days = [day - timedelta(weeks=w) for w in range(1, weeks + 1)]
    sales = _daily_item_sales(session, branch_ids, min(history_days), max(history_days))
    days_with_data = [d for d in history_days if d in sales]
    items = session.exec(select(MenuItem).where(MenuItem.active).order_by(MenuItem.name)).all()
    out = []
    for item in items:
        series = [sales[d].get(item.id, 0) for d in history_days]
        n = len(days_with_data) or 1
        avg = sum(sales[d].get(item.id, 0) for d in days_with_data) / n
        if avg > 0:
            out.append({"item": item, "forecast": round(avg, 1), "history": series[::-1],
                        "weeks_of_data": len(days_with_data)})
    return sorted(out, key=lambda r: -r["forecast"])


def ingredient_needs(session: Session, branch_id: int, start: date, days: int = 3) -> list[dict]:
    """Ingredients needed for the next `days` days of forecast demand vs. stock on hand."""
    need: dict[int, Decimal] = defaultdict(Decimal)
    for offset in range(days):
        for row in demand_forecast(session, [branch_id], start + timedelta(days=offset)):
            for line in inv.recipe(session, menu_item_id=row["item"].id):
                need[line.ingredient_id] += Decimal(line.quantity) * Decimal(str(row["forecast"]))
    stock = inv.on_hand(session, branch_id)
    suppliers = {s.id: s for s in session.exec(select(Supplier))}
    out = []
    for ing in session.exec(select(Ingredient).where(Ingredient.active).order_by(Ingredient.name)):
        needed = need.get(ing.id, Decimal(0))
        have = stock.get(ing.id, Decimal(0))
        buffer = Decimal(ing.reorder_level)  # keep the safety level after the forecast period
        order = needed + buffer - have
        if order > 0 and (needed > 0 or have <= buffer):
            step = Decimal("1") if ing.unit == "pcs" else Decimal("0.5")
            order = (order / step).to_integral_value(rounding="ROUND_CEILING") * step
            out.append({"ingredient": ing, "needed": needed.quantize(Decimal("0.01")), "on_hand": have,
                        "suggested": order, "supplier": suppliers.get(ing.supplier_id),
                        "est_cost": int((order * Decimal(ing.unit_cost)).to_integral_value())})
    return out


# ------------------------------------------------------------ menu engineering

CLASS_ADVICE = {
    "star": "Popular and profitable. Keep quality consistent, give it the best spot on the menu.",
    "plowhorse": "Popular but low profit per plate. Try a small price rise or a cheaper recipe/portion.",
    "puzzle": "Profitable but rarely ordered. Promote it: better position, photo, staff recommendation.",
    "dog": "Unpopular and low profit. Consider replacing or reworking it.",
}


def _net_price(price: int) -> Decimal:
    if settings.tax_inclusive:
        return Decimal(price) / (1 + Decimal(str(settings.tax_rate)))
    return Decimal(price)


def menu_engineering(session: Session, branch_ids: list[int], start: date, end: date) -> dict:
    lo, hi = day_bounds_utc(start, end)
    sold: dict[int, int] = defaultdict(int)
    for item_id, qty in session.exec(
        select(OrderItem.menu_item_id, OrderItem.qty).join(Order, Order.id == OrderItem.order_id)
        .where(Order.branch_id.in_(branch_ids), Order.status == OrderStatus.paid,
               Order.closed_at >= lo, Order.closed_at < hi)
    ).all():
        sold[item_id] += qty

    items = [i for i in session.exec(select(MenuItem).order_by(MenuItem.name)) if i.active or sold.get(i.id)]
    rows = []
    for i in items:
        has_recipe = bool(inv.recipe(session, menu_item_id=i.id))
        cost = inv.portion_cost(session, i.id)
        cm = _net_price(i.price) - cost
        rows.append({"item": i, "sold": sold.get(i.id, 0), "cost": cost, "margin": cm, "has_recipe": has_recipe,
                     "total_margin": cm * sold.get(i.id, 0)})
    total_sold = sum(r["sold"] for r in rows)
    costed = [r for r in rows if r["has_recipe"] and r["sold"]]
    if not rows or not total_sold:
        return {"rows": rows, "total_sold": 0, "popularity_threshold": None, "margin_threshold": None}

    # Kasavana-Smith: "popular" = at least 70% of an equal share of sales.
    pop_threshold = 0.7 * total_sold / len(rows)
    sold_costed = sum(r["sold"] for r in costed)
    margin_threshold = (sum(r["total_margin"] for r in costed) / sold_costed) if sold_costed else None
    for r in rows:
        r["mix_pct"] = r["sold"] / total_sold * 100
        if not r["has_recipe"] or margin_threshold is None:
            r["class"] = None
            continue
        popular = r["sold"] >= pop_threshold
        profitable = r["margin"] >= margin_threshold
        r["class"] = ("star" if profitable else "plowhorse") if popular else ("puzzle" if profitable else "dog")
    rows.sort(key=lambda r: -r["total_margin"])
    return {"rows": rows, "total_sold": total_sold, "popularity_threshold": math.ceil(pop_threshold),
            "margin_threshold": margin_threshold}
