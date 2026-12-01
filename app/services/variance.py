"""Stock variance: what the recipes say you used vs what the shelf says you used.

Theoretical usage = recipe quantities x dishes sold (the 'sale' movements).
A physical count posts a correction for the gap between the books and the shelf, so the
sum of count corrections over a period *is* the unexplained loss: over-portioning,
unrecorded waste, theft, or wrong recipes. Recorded waste is shown separately because
it is explained.
"""
from collections import defaultdict
from datetime import date
from decimal import Decimal

from sqlmodel import Session, func, select

from ..models import Ingredient, MovementReason, StockMovement
from ..timeutil import day_bounds_utc

ZERO = Decimal(0)
ALERT_PCT = 5.0  # unexplained loss above this share of theoretical usage gets flagged


def report(session: Session, branch_ids: list[int], start: date, end: date) -> dict:
    lo, hi = day_bounds_utc(start, end)
    agg = defaultdict(lambda: {"sold": ZERO, "waste": ZERO, "waste_value": ZERO, "adjust": ZERO,
                               "adjust_value": ZERO, "counts": 0})
    q = select(StockMovement).where(StockMovement.branch_id.in_(branch_ids), StockMovement.created_at >= lo,
                                    StockMovement.created_at < hi,
                                    StockMovement.reason.in_([MovementReason.sale, MovementReason.waste,
                                                              MovementReason.count]))
    for m in session.exec(q):
        a = agg[m.ingredient_id]
        change = Decimal(m.change)
        value = change * Decimal(m.unit_cost)
        if m.reason == MovementReason.sale:
            a["sold"] -= change
        elif m.reason == MovementReason.waste:
            a["waste"] -= change
            a["waste_value"] -= value
        else:
            a["adjust"] += change
            a["adjust_value"] += value
            a["counts"] += 1
    last_counts = dict(session.exec(
        select(StockMovement.ingredient_id, func.max(StockMovement.created_at))
        .where(StockMovement.branch_id.in_(branch_ids), StockMovement.reason == MovementReason.count)
        .group_by(StockMovement.ingredient_id)).all())

    rows = []
    for ing in session.exec(select(Ingredient).order_by(Ingredient.name)):
        a = agg.get(ing.id)
        if not a and not ing.active:
            continue
        a = a or agg[ing.id]
        missing = -a["adjust"]  # positive = less on the shelf than the books said
        pct = float(missing / a["sold"] * 100) if a["sold"] else None
        rows.append({
            "ingredient": ing, "sold": a["sold"], "waste": a["waste"], "waste_value": a["waste_value"],
            "missing": missing, "missing_value": -a["adjust_value"], "pct": pct, "counted": a["counts"] > 0,
            "last_count": last_counts.get(ing.id),
            "alert": a["counts"] > 0 and pct is not None and pct > ALERT_PCT,
        })
    rows.sort(key=lambda r: (not r["alert"], -(r["missing_value"])))
    counted = [r for r in rows if r["counted"]]
    return {
        "rows": rows, "alert_pct": ALERT_PCT,
        "missing_value": sum((r["missing_value"] for r in counted), ZERO),
        "waste_value": sum((r["waste_value"] for r in rows), ZERO),
        "not_counted": [r for r in rows if not r["counted"] and r["sold"] > 0],
    }
