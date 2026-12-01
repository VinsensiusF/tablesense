"""Dynamic dish margins.

Two costs per dish, because ingredient prices move:
- average cost: weighted-average cost of the stock on the shelf (what the books use);
- latest cost: what the same portion costs at the most recent delivery price (what the
  next restock will cost). When prices rise, latest leads average by days or weeks.

A dish is judged on the higher of the two, so a price rise raises the alert on the day
the delivery is received, not weeks later once the old cheap stock is used up.
"""
import math
from decimal import Decimal

from sqlmodel import Session, select

from ..config import settings
from ..models import Ingredient, IngredientCostChange, MenuItem, Modifier, PurchaseOrder
from . import inventory as inv
from .errors import POSError

ZERO = Decimal(0)


def latest_unit_cost(ing: Ingredient) -> Decimal:
    return Decimal(ing.last_cost) if ing.last_cost and ing.last_cost > 0 else Decimal(ing.unit_cost)


def tax_factor() -> Decimal:
    return 1 + Decimal(str(settings.tax_rate)) if settings.tax_inclusive else Decimal(1)


def net_price(price: int) -> Decimal:
    """Menu price without tax (tax isn't the restaurant's money)."""
    return Decimal(price) / tax_factor()


def target_pct(item: MenuItem) -> float:
    return item.target_food_cost_pct if item.target_food_cost_pct else settings.target_food_cost_pct


def suggested_price(cost: Decimal, target: float) -> int:
    """Lowest menu price that brings cost back to the target %, rounded up to a tidy step."""
    raw = cost / (Decimal(str(target)) / 100) * tax_factor()
    step = max(1, settings.price_rounding)
    return int(math.ceil(raw / step) * step)


def _costs(session: Session, item: MenuItem, ingredients: dict[int, Ingredient]) -> tuple[Decimal, Decimal, bool]:
    avg = latest = ZERO
    lines = inv.recipe(session, menu_item_id=item.id)
    for line in lines:
        ing = ingredients[line.ingredient_id]
        qty = Decimal(line.quantity)
        avg += qty * Decimal(ing.unit_cost)
        latest += qty * latest_unit_cost(ing)
    return avg, latest, bool(lines)


def dish_margins(session: Session, only_active: bool = True) -> list[dict]:
    ingredients = {i.id: i for i in session.exec(select(Ingredient))}
    q = select(MenuItem).order_by(MenuItem.name)
    if only_active:
        q = q.where(MenuItem.active)
    rows = []
    for item in session.exec(q):
        avg, latest, has_recipe = _costs(session, item, ingredients)
        net = net_price(item.price)
        cost = max(avg, latest)
        target = target_pct(item)
        pct = float(cost / net * 100) if net else None
        over = has_recipe and pct is not None and pct > target
        rows.append({
            "item": item, "has_recipe": has_recipe, "net_price": net,
            "avg_cost": avg, "latest_cost": latest, "cost": cost,
            "trend": "up" if latest > avg * Decimal("1.01") else "down" if latest < avg * Decimal("0.99") else "",
            "avg_pct": float(avg / net * 100) if net else None, "pct": pct,
            "margin": net - cost, "target": target, "over_target": over,
            "suggested_price": suggested_price(cost, target) if over else None,
        })
    return rows


def margin_alerts(session: Session) -> list[dict]:
    return sorted((r for r in dish_margins(session) if r["over_target"]), key=lambda r: -(r["pct"] - r["target"]))


def apply_suggested_price(session: Session, item: MenuItem) -> int:
    row = next((r for r in dish_margins(session, only_active=False) if r["item"].id == item.id), None)
    if not row or not row["suggested_price"]:
        raise POSError(f"{item.name} is already within its food-cost target")
    item.price = row["suggested_price"]
    session.add(item)
    session.commit()
    return item.price


def set_target(session: Session, item: MenuItem, pct: float | None) -> None:
    if pct is not None and not 0 < pct < 100:
        raise POSError("Target food cost must be between 0 and 100%")
    item.target_food_cost_pct = pct
    session.add(item)
    session.commit()


# ---------------------------------------------------------- price movements

def price_changes(session: Session, po: PurchaseOrder) -> list[dict]:
    """How much each ingredient on a received PO moved versus its previous price."""
    out = []
    for ch in session.exec(select(IngredientCostChange).where(IngredientCostChange.purchase_order_id == po.id)):
        ing = session.get(Ingredient, ch.ingredient_id)
        prev = session.exec(
            select(IngredientCostChange).where(IngredientCostChange.ingredient_id == ch.ingredient_id,
                                               IngredientCostChange.id < ch.id)
            .order_by(IngredientCostChange.id.desc())).first()
        before = Decimal(prev.purchase_price) if prev else Decimal(ch.old_avg)
        change = float((Decimal(ch.purchase_price) - before) / before * 100) if before else None
        out.append({"ingredient": ing, "before": before, "now": Decimal(ch.purchase_price), "change_pct": change})
    return out


def dishes_using(session: Session, ingredient_ids: set[int]) -> set[int]:
    ids = set()
    for line in inv.recipe_lines_for(session, ingredient_ids):
        if line.menu_item_id:
            ids.add(line.menu_item_id)
        elif line.modifier_id:
            mod = session.get(Modifier, line.modifier_id)
            if mod:
                ids.add(mod.menu_item_id)
    return ids


def receive_impact(session: Session, po: PurchaseOrder, alerts_before: set[int]) -> str | None:
    """One-line summary after a delivery, e.g. 'Chicken +12% · 2 dishes now over target: ...'."""
    moved = [c for c in price_changes(session, po) if c["change_pct"] is not None and abs(c["change_pct"]) >= 1]
    affected = dishes_using(session, {c["ingredient"].id for c in moved})
    new_alerts = [r for r in margin_alerts(session) if r["item"].id in affected and r["item"].id not in alerts_before]
    if not moved:
        return None
    text = ", ".join(f"{c['ingredient'].name} {c['change_pct']:+.0f}%" for c in moved[:4])
    if new_alerts:
        names = ", ".join(r["item"].name for r in new_alerts[:4])
        return f"Price moves: {text}. {len(new_alerts)} dish(es) now over food-cost target: {names}. See Margins."
    return f"Price moves: {text}. All affected dishes still within target."
