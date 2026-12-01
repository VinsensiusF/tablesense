from collections import defaultdict
from decimal import Decimal, InvalidOperation

from sqlmodel import Session, func, select

from ..models import (
    Ingredient,
    IngredientCostChange,
    MenuItem,
    MovementReason,
    Order,
    OrderItem,
    POStatus,
    PurchaseOrder,
    PurchaseOrderLine,
    RecipeLine,
    StockMovement,
    User,
)
from .errors import POSError

ZERO = Decimal(0)


def parse_qty(text: str | Decimal | int | float, allow_negative: bool = False) -> Decimal:
    try:
        value = Decimal(str(text).strip().replace(",", "."))
    except InvalidOperation as exc:
        raise POSError(f"Invalid quantity: {text!r}") from exc
    if not value.is_finite() or (value < 0 and not allow_negative):
        raise POSError("Quantity can't be negative")
    return value


# --------------------------------------------------------------- stock levels

def on_hand(session: Session, branch_id: int, ingredient_id: int | None = None) -> dict[int, Decimal]:
    """Current stock per ingredient for a branch (sum of the ledger)."""
    q = select(StockMovement.ingredient_id, func.sum(StockMovement.change)).where(StockMovement.branch_id == branch_id)
    if ingredient_id is not None:
        q = q.where(StockMovement.ingredient_id == ingredient_id)
    rows = session.exec(q.group_by(StockMovement.ingredient_id)).all()
    return {iid: Decimal(str(total or 0)) for iid, total in rows}


def stock_report(session: Session, branch_id: int) -> list[dict]:
    levels = on_hand(session, branch_id)
    rows = []
    for ing in session.exec(select(Ingredient).where(Ingredient.active).order_by(Ingredient.name)):
        qty = levels.get(ing.id, ZERO)
        rows.append({
            "ingredient": ing, "on_hand": qty, "value": qty * Decimal(ing.unit_cost),
            "low": qty <= Decimal(ing.reorder_level) and Decimal(ing.reorder_level) > 0,
        })
    return rows


def low_stock(session: Session, branch_id: int) -> list[dict]:
    return [r for r in stock_report(session, branch_id) if r["low"]]


def _move(session: Session, branch_id: int, ingredient: Ingredient, change: Decimal, reason: MovementReason,
          user: User | None, **extra) -> StockMovement:
    m = StockMovement(branch_id=branch_id, ingredient_id=ingredient.id, change=change, reason=reason,
                      unit_cost=ingredient.unit_cost, user_id=user.id if user else None, **extra)
    session.add(m)
    return m


# ------------------------------------------------------------------- recipes

def recipe(session: Session, menu_item_id: int | None = None, modifier_id: int | None = None) -> list[RecipeLine]:
    q = select(RecipeLine)
    q = q.where(RecipeLine.menu_item_id == menu_item_id) if menu_item_id else q.where(RecipeLine.modifier_id == modifier_id)
    return list(session.exec(q.order_by(RecipeLine.id)))


def recipe_lines_for(session: Session, ingredient_ids: set[int]) -> list[RecipeLine]:
    if not ingredient_ids:
        return []
    return list(session.exec(select(RecipeLine).where(RecipeLine.ingredient_id.in_(ingredient_ids))))


def portion_cost(session: Session, menu_item_id: int | None = None, modifier_id: int | None = None) -> Decimal:
    """Ingredient cost of one portion, in minor units."""
    total = ZERO
    for line in recipe(session, menu_item_id, modifier_id):
        ing = session.get(Ingredient, line.ingredient_id)
        total += Decimal(line.quantity) * Decimal(ing.unit_cost)
    return total


def food_cost_pct(session: Session, item: MenuItem) -> Decimal | None:
    if not item.price:
        return None
    return portion_cost(session, item.id) / Decimal(item.price) * 100


def set_recipe_line(session: Session, ingredient_id: int, quantity: Decimal,
                    menu_item_id: int | None = None, modifier_id: int | None = None) -> None:
    if (menu_item_id is None) == (modifier_id is None):
        raise POSError("A recipe line belongs to exactly one dish or modifier")
    if not session.get(Ingredient, ingredient_id):
        raise POSError("Ingredient not found")
    existing = session.exec(select(RecipeLine).where(
        RecipeLine.menu_item_id == menu_item_id, RecipeLine.modifier_id == modifier_id,
        RecipeLine.ingredient_id == ingredient_id)).first()
    if quantity == 0:
        if existing:
            session.delete(existing)
    elif existing:
        existing.quantity = quantity
        session.add(existing)
    else:
        session.add(RecipeLine(menu_item_id=menu_item_id, modifier_id=modifier_id,
                               ingredient_id=ingredient_id, quantity=quantity))
    session.commit()


def consume_order(session: Session, order: Order, user: User | None) -> None:
    """Deduct recipe ingredients for every line of a paid order. Does not commit.

    Stock may go negative: a kitchen can't refuse a sale because the last count was off,
    and the negative number itself tells the manager a recount is due.
    """
    usage: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for line in session.exec(select(OrderItem).where(OrderItem.order_id == order.id)):
        lines = recipe(session, menu_item_id=line.menu_item_id)
        for mid in filter(None, line.modifier_ids.split(",")):
            lines += recipe(session, modifier_id=int(mid))
        unit_cost = ZERO
        for r in lines:
            usage[r.ingredient_id] += Decimal(r.quantity) * line.qty
            unit_cost += Decimal(r.quantity) * Decimal(session.get(Ingredient, r.ingredient_id).unit_cost)
        # COGS snapshot at today's cost (same cost the stock movements record).
        line.unit_cost = int(unit_cost.quantize(Decimal(1), rounding="ROUND_HALF_UP"))
        session.add(line)
    for ingredient_id, qty in usage.items():
        ing = session.get(Ingredient, ingredient_id)
        _move(session, order.branch_id, ing, -qty, MovementReason.sale, user, order_id=order.id)


# ----------------------------------------------------- manual stock changes

def record_waste(session: Session, branch_id: int, ingredient: Ingredient, qty: Decimal, user: User, note: str) -> None:
    if qty <= 0:
        raise POSError("Waste quantity must be greater than zero")
    _move(session, branch_id, ingredient, -qty, MovementReason.waste, user, note=note.strip())
    session.commit()


def record_count(session: Session, branch_id: int, ingredient: Ingredient, counted: Decimal, user: User) -> Decimal:
    """Set stock to a physically counted amount; returns the correction applied."""
    if counted < 0:
        raise POSError("Counted quantity can't be negative")
    diff = counted - on_hand(session, branch_id, ingredient.id).get(ingredient.id, ZERO)
    if diff:
        _move(session, branch_id, ingredient, diff, MovementReason.count, user)
        session.commit()
    return diff


def transfer(session: Session, from_branch: int, to_branch: int, ingredient: Ingredient, qty: Decimal,
             user: User) -> None:
    if from_branch == to_branch:
        raise POSError("Pick a different branch to transfer to")
    if qty <= 0:
        raise POSError("Transfer quantity must be greater than zero")
    _move(session, from_branch, ingredient, -qty, MovementReason.transfer_out, user, note=f"to branch {to_branch}")
    _move(session, to_branch, ingredient, qty, MovementReason.transfer_in, user, note=f"from branch {from_branch}")
    session.commit()


# ---------------------------------------------------------- purchase orders

def po_lines(session: Session, po: PurchaseOrder) -> list[PurchaseOrderLine]:
    return list(session.exec(select(PurchaseOrderLine).where(PurchaseOrderLine.purchase_order_id == po.id)
                             .order_by(PurchaseOrderLine.id)))


def po_total(session: Session, po: PurchaseOrder) -> int:
    return sum(line.line_cost for line in po_lines(session, po))


def create_po(session: Session, branch_id: int, supplier_id: int, user: User, note: str = "") -> PurchaseOrder:
    po = PurchaseOrder(branch_id=branch_id, supplier_id=supplier_id, created_by=user.id, note=note.strip())
    session.add(po)
    session.commit()
    session.refresh(po)
    return po


def add_po_line(session: Session, po: PurchaseOrder, ingredient_id: int, qty: Decimal, line_cost: int) -> None:
    if po.status not in (POStatus.draft, POStatus.ordered):
        raise POSError(f"Purchase order is {po.status.value}")
    if qty <= 0:
        raise POSError("Quantity must be greater than zero")
    if line_cost < 0:
        raise POSError("Cost can't be negative")
    if not session.get(Ingredient, ingredient_id):
        raise POSError("Ingredient not found")
    session.add(PurchaseOrderLine(purchase_order_id=po.id, ingredient_id=ingredient_id, quantity=qty,
                                  line_cost=line_cost))
    session.commit()


def remove_po_line(session: Session, po: PurchaseOrder, line_id: int) -> None:
    line = session.get(PurchaseOrderLine, line_id)
    if po.status not in (POStatus.draft, POStatus.ordered) or not line or line.purchase_order_id != po.id:
        raise POSError("Line can't be removed")
    session.delete(line)
    session.commit()


def suggest_po_lines(session: Session, branch_id: int, supplier_id: int) -> list[tuple[Ingredient, Decimal]]:
    """Low-stock ingredients from this supplier, topped up to their par level."""
    out = []
    for row in low_stock(session, branch_id):
        ing = row["ingredient"]
        if ing.supplier_id == supplier_id:
            target = max(Decimal(ing.par_level), Decimal(ing.reorder_level))
            qty = target - row["on_hand"]
            if qty > 0:
                out.append((ing, qty))
    return out


def set_po_status(session: Session, po: PurchaseOrder, status: POStatus, user: User) -> None:
    allowed = {
        POStatus.draft: {POStatus.ordered, POStatus.cancelled, POStatus.received},
        POStatus.ordered: {POStatus.received, POStatus.cancelled},
    }
    if status not in allowed.get(po.status, set()):
        raise POSError(f"Can't change a {po.status.value} order to {status.value}")
    if status == POStatus.received:
        _receive(session, po, user)
    po.status = status
    session.add(po)
    session.commit()


def _receive(session: Session, po: PurchaseOrder, user: User) -> None:
    from datetime import datetime, timezone

    lines = po_lines(session, po)
    if not lines:
        raise POSError("Add at least one line before receiving")
    for line in lines:
        ing = session.get(Ingredient, line.ingredient_id)
        qty = Decimal(line.quantity)
        new_cost = Decimal(line.line_cost) / qty
        # Weighted average cost: blend old stock value with the new delivery,
        # so food-cost % follows real purchase prices.
        current = on_hand(session, po.branch_id, ing.id).get(ing.id, ZERO)
        old_avg = Decimal(ing.unit_cost)
        if current > 0:
            ing.unit_cost = (current * Decimal(ing.unit_cost) + qty * new_cost) / (current + qty)
        else:
            ing.unit_cost = new_cost
        ing.unit_cost = Decimal(ing.unit_cost).quantize(Decimal("0.0001"))
        ing.last_cost = new_cost.quantize(Decimal("0.0001"))
        session.add(ing)
        session.add(IngredientCostChange(ingredient_id=ing.id, branch_id=po.branch_id, purchase_order_id=po.id,
                                         purchase_price=ing.last_cost, old_avg=old_avg, new_avg=ing.unit_cost))
        _move(session, po.branch_id, ing, qty, MovementReason.purchase, user, purchase_order_id=po.id)
    po.received_at = datetime.now(timezone.utc)
