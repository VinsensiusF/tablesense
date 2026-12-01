"""Inventory back-office: stock, recipes, suppliers, purchase orders, transfers."""
from decimal import Decimal

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from ..db import get_session
from ..deps import MANAGERS, active_branch, require_roles
from ..models import (
    Branch,
    Ingredient,
    IngredientCostChange,
    MenuItem,
    Modifier,
    POStatus,
    PurchaseOrder,
    StockMovement,
    Supplier,
    User,
)
from ..money import MoneyError, to_minor
from ..services import costing, variance
from ..services import inventory as inv
from ..services.errors import POSError
from ..web import flash, templates

router = APIRouter(prefix="/inventory")
managers = require_roles(*MANAGERS)


def back(path: str) -> RedirectResponse:
    return RedirectResponse(path, status_code=303)


def _ingredient(session: Session, ingredient_id: int) -> Ingredient:
    ing = session.get(Ingredient, ingredient_id)
    if not ing:
        raise HTTPException(status_code=404, detail="Ingredient not found")
    return ing


def _po(session: Session, po_id: int, branch: Branch) -> PurchaseOrder:
    po = session.get(PurchaseOrder, po_id)
    if not po or po.branch_id != branch.id:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    return po


# --------------------------------------------------------------------- stock

@router.get("")
def stock(request: Request, user: User = Depends(managers), branch: Branch = Depends(active_branch),
          session: Session = Depends(get_session)):
    rows = inv.stock_report(session, branch.id)
    return templates.TemplateResponse(request, "inventory/stock.html", {
        "user": user, "branch": branch, "rows": rows, "total_value": sum((r["value"] for r in rows), Decimal(0)),
        "suppliers": session.exec(select(Supplier).where(Supplier.active).order_by(Supplier.name)).all(),
        "branches": session.exec(select(Branch).where(Branch.active).order_by(Branch.id)).all(),
    })


@router.post("/ingredients")
def add_ingredient(request: Request, name: str = Form(...), unit: str = Form("kg"), unit_cost: str = Form("0"),
                   reorder_level: str = Form("0"), par_level: str = Form("0"), opening_stock: str = Form("0"),
                   supplier_id: int | None = Form(None), user: User = Depends(managers),
                   branch: Branch = Depends(active_branch), session: Session = Depends(get_session)):
    try:
        ing = Ingredient(name=name.strip(), unit=unit.strip() or "kg", unit_cost=Decimal(to_minor(unit_cost or "0")),
                         reorder_level=inv.parse_qty(reorder_level or 0), par_level=inv.parse_qty(par_level or 0),
                         supplier_id=supplier_id)
        opening = inv.parse_qty(opening_stock or 0)
        session.add(ing)
        session.flush()
        if opening:
            from ..models import MovementReason
            session.add(StockMovement(branch_id=branch.id, ingredient_id=ing.id, change=opening,
                                      reason=MovementReason.opening, unit_cost=ing.unit_cost, user_id=user.id))
        session.commit()
        flash(request, f"{ing.name} added", "success")
    except (POSError, MoneyError) as exc:
        session.rollback()
        flash(request, str(exc), "error")
    return back("/inventory")


@router.post("/ingredients/{ingredient_id}")
def update_ingredient(request: Request, ingredient_id: int, reorder_level: str = Form(...), par_level: str = Form(...),
                      supplier_id: int | None = Form(None), user: User = Depends(managers),
                      session: Session = Depends(get_session)):
    ing = _ingredient(session, ingredient_id)
    try:
        ing.reorder_level = inv.parse_qty(reorder_level)
        ing.par_level = inv.parse_qty(par_level)
        ing.supplier_id = supplier_id
        session.add(ing)
        session.commit()
    except POSError as exc:
        flash(request, str(exc), "error")
    return back("/inventory")


@router.post("/ingredients/{ingredient_id}/count")
def count(request: Request, ingredient_id: int, counted: str = Form(...), user: User = Depends(managers),
          branch: Branch = Depends(active_branch), session: Session = Depends(get_session)):
    ing = _ingredient(session, ingredient_id)
    try:
        diff = inv.record_count(session, branch.id, ing, inv.parse_qty(counted), user)
        flash(request, f"{ing.name}: corrected by {diff:+} {ing.unit}" if diff else f"{ing.name}: count matches",
              "success")
    except POSError as exc:
        flash(request, str(exc), "error")
    return back("/inventory")


@router.post("/ingredients/{ingredient_id}/waste")
def waste(request: Request, ingredient_id: int, quantity: str = Form(...), note: str = Form(""),
          user: User = Depends(managers), branch: Branch = Depends(active_branch),
          session: Session = Depends(get_session)):
    ing = _ingredient(session, ingredient_id)
    try:
        inv.record_waste(session, branch.id, ing, inv.parse_qty(quantity), user, note)
        flash(request, f"Waste recorded for {ing.name}", "success")
    except POSError as exc:
        flash(request, str(exc), "error")
    return back("/inventory")


@router.post("/transfer")
def do_transfer(request: Request, ingredient_id: int = Form(...), to_branch_id: int = Form(...),
                quantity: str = Form(...), user: User = Depends(managers), branch: Branch = Depends(active_branch),
                session: Session = Depends(get_session)):
    ing = _ingredient(session, ingredient_id)
    target = session.get(Branch, to_branch_id)
    try:
        if not target or not target.active:
            raise POSError("Branch not found")
        inv.transfer(session, branch.id, target.id, ing, inv.parse_qty(quantity), user)
        flash(request, f"Sent {quantity} {ing.unit} {ing.name} to {target.name}", "success")
    except POSError as exc:
        flash(request, str(exc), "error")
    return back("/inventory")


@router.get("/movements")
def movements(request: Request, user: User = Depends(managers), branch: Branch = Depends(active_branch),
              session: Session = Depends(get_session)):
    rows = session.exec(select(StockMovement).where(StockMovement.branch_id == branch.id)
                        .order_by(StockMovement.id.desc()).limit(300)).all()
    names = {i.id: i for i in session.exec(select(Ingredient))}
    return templates.TemplateResponse(request, "inventory/movements.html",
                                      {"user": user, "branch": branch, "rows": rows, "ingredients": names})


@router.get("/variance")
def variance_report(request: Request, period: str | None = None, start: str | None = None, end: str | None = None,
                    user: User = Depends(managers), branch: Branch = Depends(active_branch),
                    session: Session = Depends(get_session)):
    from ..services import reports as rep

    d_start, d_end, period = rep.resolve_period(period or "30d", start, end)
    data = variance.report(session, [branch.id], d_start, d_end)
    return templates.TemplateResponse(request, "inventory/variance.html", {
        "user": user, "branch": branch, "period": period, "periods": rep.PERIODS, "start": d_start, "end": d_end,
        **data})


# ------------------------------------------------------------------- recipes

@router.get("/recipes")
def recipes(request: Request, user: User = Depends(managers), session: Session = Depends(get_session)):
    rows = costing.dish_margins(session)
    rows.sort(key=lambda r: (not r["over_target"], not r["has_recipe"], r["item"].name))
    changes = session.exec(select(IngredientCostChange).order_by(IngredientCostChange.id.desc()).limit(12)).all()
    names = {i.id: i for i in session.exec(select(Ingredient))}
    return templates.TemplateResponse(request, "inventory/recipes.html", {
        "user": user, "rows": rows, "changes": changes, "ingredients": names,
        "default_target": costing.settings.target_food_cost_pct, "tax_inclusive": costing.settings.tax_inclusive})


@router.post("/recipes/{item_id}/apply-price")
def apply_price(request: Request, item_id: int, user: User = Depends(managers),
                session: Session = Depends(get_session)):
    item = session.get(MenuItem, item_id)
    if not item:
        raise HTTPException(status_code=404)
    old = item.price
    try:
        new = costing.apply_suggested_price(session, item)
        from ..money import format_money
        flash(request, f"{item.name}: price {format_money(old)} → {format_money(new)}", "success")
    except POSError as exc:
        flash(request, str(exc), "error")
    return back("/inventory/recipes")


@router.post("/recipes/{item_id}/target")
def set_target(request: Request, item_id: int, target: str = Form(""), user: User = Depends(managers),
               session: Session = Depends(get_session)):
    item = session.get(MenuItem, item_id)
    if not item:
        raise HTTPException(status_code=404)
    try:
        value = float(target.replace(",", ".")) if target.strip() else None
        costing.set_target(session, item, value)
    except ValueError:
        flash(request, "Target must be a number", "error")
    except POSError as exc:
        flash(request, str(exc), "error")
    return back(f"/inventory/recipes/{item.id}")


@router.get("/recipes/{item_id}")
def recipe_detail(request: Request, item_id: int, user: User = Depends(managers),
                  session: Session = Depends(get_session)):
    item = session.get(MenuItem, item_id)
    if not item:
        raise HTTPException(status_code=404)
    ingredients = session.exec(select(Ingredient).where(Ingredient.active).order_by(Ingredient.name)).all()
    by_id = {i.id: i for i in ingredients}
    modifiers = session.exec(select(Modifier).where(Modifier.menu_item_id == item.id)).all()
    return templates.TemplateResponse(request, "inventory/recipe.html", {
        "user": user, "item": item, "ingredients": ingredients, "by_id": by_id,
        "lines": inv.recipe(session, item.id), "cost": inv.portion_cost(session, item.id),
        "pct": inv.food_cost_pct(session, item),
        "m": next(r for r in costing.dish_margins(session, only_active=False) if r["item"].id == item.id),
        "default_target": costing.settings.target_food_cost_pct,
        "modifiers": [{"mod": m, "lines": inv.recipe(session, modifier_id=m.id),
                       "cost": inv.portion_cost(session, modifier_id=m.id)} for m in modifiers],
    })


@router.post("/recipes/{item_id}")
def set_recipe(request: Request, item_id: int, ingredient_id: int = Form(...), quantity: str = Form(...),
               modifier_id: int | None = Form(None), user: User = Depends(managers),
               session: Session = Depends(get_session)):
    item = session.get(MenuItem, item_id)
    if not item:
        raise HTTPException(status_code=404)
    try:
        if modifier_id is not None:
            mod = session.get(Modifier, modifier_id)
            if not mod or mod.menu_item_id != item.id:
                raise POSError("Modifier not found")
            inv.set_recipe_line(session, ingredient_id, inv.parse_qty(quantity), modifier_id=modifier_id)
        else:
            inv.set_recipe_line(session, ingredient_id, inv.parse_qty(quantity), menu_item_id=item.id)
    except POSError as exc:
        flash(request, str(exc), "error")
    return back(f"/inventory/recipes/{item.id}")


# ----------------------------------------------------------------- suppliers

@router.get("/suppliers")
def suppliers(request: Request, user: User = Depends(managers), session: Session = Depends(get_session)):
    rows = session.exec(select(Supplier).order_by(Supplier.name)).all()
    return templates.TemplateResponse(request, "inventory/suppliers.html", {"user": user, "suppliers": rows})


@router.post("/suppliers")
def add_supplier(request: Request, name: str = Form(...), phone: str = Form(""), email: str = Form(""),
                 note: str = Form(""), user: User = Depends(managers), session: Session = Depends(get_session)):
    if name.strip():
        session.add(Supplier(name=name.strip(), phone=phone.strip(), email=email.strip(), note=note.strip()))
        session.commit()
    return back("/inventory/suppliers")


# ----------------------------------------------------------- purchase orders

@router.get("/purchases")
def purchases(request: Request, user: User = Depends(managers), branch: Branch = Depends(active_branch),
              session: Session = Depends(get_session)):
    pos = session.exec(select(PurchaseOrder).where(PurchaseOrder.branch_id == branch.id)
                       .order_by(PurchaseOrder.id.desc()).limit(100)).all()
    suppliers_ = session.exec(select(Supplier).where(Supplier.active).order_by(Supplier.name)).all()
    return templates.TemplateResponse(request, "inventory/purchases.html", {
        "user": user, "branch": branch, "pos": pos, "suppliers": suppliers_,
        "supplier_names": {s.id: s.name for s in session.exec(select(Supplier))},
        "totals": {po.id: inv.po_total(session, po) for po in pos},
        "low": inv.low_stock(session, branch.id),
    })


@router.post("/purchases")
def new_po(request: Request, supplier_id: int = Form(...), from_low_stock: bool = Form(False),
           user: User = Depends(managers), branch: Branch = Depends(active_branch),
           session: Session = Depends(get_session)):
    if not session.get(Supplier, supplier_id):
        raise HTTPException(status_code=404)
    po = inv.create_po(session, branch.id, supplier_id, user)
    if from_low_stock:
        suggestions = inv.suggest_po_lines(session, branch.id, supplier_id)
        for ing, qty in suggestions:
            # Pre-fill with the current average cost; edit it when the invoice arrives.
            inv.add_po_line(session, po, ing.id, qty, int((qty * Decimal(ing.unit_cost)).to_integral_value()))
        flash(request, f"Added {len(suggestions)} low-stock item(s)" if suggestions
              else "Nothing from this supplier is low", "success")
    return back(f"/inventory/purchases/{po.id}")


@router.get("/purchases/{po_id}")
def po_detail(request: Request, po_id: int, user: User = Depends(managers), branch: Branch = Depends(active_branch),
              session: Session = Depends(get_session)):
    po = _po(session, po_id, branch)
    ingredients = session.exec(select(Ingredient).where(Ingredient.active).order_by(Ingredient.name)).all()
    return templates.TemplateResponse(request, "inventory/purchase.html", {
        "user": user, "branch": branch, "po": po, "supplier": session.get(Supplier, po.supplier_id),
        "lines": inv.po_lines(session, po), "total": inv.po_total(session, po), "ingredients": ingredients,
        "by_id": {i.id: i for i in session.exec(select(Ingredient))},
    })


@router.post("/purchases/{po_id}/lines")
def po_add_line(request: Request, po_id: int, ingredient_id: int = Form(...), quantity: str = Form(...),
                line_cost: str = Form(...), user: User = Depends(managers), branch: Branch = Depends(active_branch),
                session: Session = Depends(get_session)):
    po = _po(session, po_id, branch)
    try:
        inv.add_po_line(session, po, ingredient_id, inv.parse_qty(quantity), to_minor(line_cost))
    except (POSError, MoneyError) as exc:
        flash(request, str(exc), "error")
    return back(f"/inventory/purchases/{po.id}")


@router.post("/purchases/{po_id}/lines/{line_id}/delete")
def po_remove_line(request: Request, po_id: int, line_id: int, user: User = Depends(managers),
                   branch: Branch = Depends(active_branch), session: Session = Depends(get_session)):
    po = _po(session, po_id, branch)
    try:
        inv.remove_po_line(session, po, line_id)
    except POSError as exc:
        flash(request, str(exc), "error")
    return back(f"/inventory/purchases/{po.id}")


@router.post("/purchases/{po_id}/status")
def po_status(request: Request, po_id: int, status: POStatus = Form(...), user: User = Depends(managers),
              branch: Branch = Depends(active_branch), session: Session = Depends(get_session)):
    po = _po(session, po_id, branch)
    try:
        before = {r["item"].id for r in costing.margin_alerts(session)} if status == POStatus.received else set()
        inv.set_po_status(session, po, status, user)
        flash(request, f"Purchase order #{po.id} {status.value}", "success")
        if status == POStatus.received and (impact := costing.receive_impact(session, po, before)):
            flash(request, impact, "error" if "over food-cost" in impact else "info")
    except POSError as exc:
        session.rollback()
        flash(request, str(exc), "error")
    return back(f"/inventory/purchases/{po.id}")
