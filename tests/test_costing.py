from decimal import Decimal

from sqlmodel import select

from app.config import settings
from app.models import Ingredient, IngredientCostChange, MenuItem, OrderItem, PurchaseOrder, StockMovement, Supplier
from app.services import costing
from app.services import inventory as inv
from tests.conftest import login
from tests.test_inventory import _ing, _item, _paid_order


def _receive(client, session, ingredient, qty, line_cost):
    supplier = session.exec(select(Supplier)).first()
    client.post("/inventory/purchases", data={"supplier_id": supplier.id})
    po = session.exec(select(PurchaseOrder).order_by(PurchaseOrder.id.desc())).first()
    client.post(f"/inventory/purchases/{po.id}/lines",
                data={"ingredient_id": ingredient.id, "quantity": qty, "line_cost": line_cost})
    r = client.post(f"/inventory/purchases/{po.id}/status", data={"status": "received"})
    session.expire_all()
    return r


def test_cogs_is_snapshotted_per_sale_and_never_rewritten(client, session):
    login(client, session, "Rina", "2222")
    client.post("/shifts/open", data={"opening_float": "0"})
    ayam = _item(session, "Ayam Bakar Madu")
    cost_then = inv.portion_cost(session, ayam.id)
    first = _paid_order(client, session, [{"menu_item_id": ayam.id}])
    line = session.exec(select(OrderItem).where(OrderItem.order_id == first)).one()
    assert line.unit_cost == int(cost_then.quantize(Decimal(1)))
    moves_then = [(m.id, m.unit_cost) for m in session.exec(select(StockMovement).where(StockMovement.order_id == first))]

    # Chicken price doubles.
    _receive(client, session, _ing(session, "Chicken"), "4", "304.000")  # 4 kg @ 76.000

    session.refresh(line)
    assert line.unit_cost == int(cost_then.quantize(Decimal(1)))  # old sale untouched
    assert [(m.id, m.unit_cost) for m in session.exec(
        select(StockMovement).where(StockMovement.order_id == first))] == moves_then

    second = _paid_order(client, session, [{"menu_item_id": ayam.id}])
    new_line = session.exec(select(OrderItem).where(OrderItem.order_id == second)).one()
    assert new_line.unit_cost > line.unit_cost  # new sale at the new average cost


def test_price_rise_flags_dish_with_suggested_price_and_apply(client, session):
    login(client, session, "Rina", "2222")
    ayam = _item(session, "Ayam Bakar Madu")
    assert not any(r["item"].id == ayam.id for r in costing.margin_alerts(session))

    # 1 kg at 120.000: average barely moves (lots of old stock), latest price jumps.
    r = _receive(client, session, _ing(session, "Chicken"), "1", "120.000")
    assert "Chicken +216%" in r.text and "Ayam Bakar Madu" in r.text  # flash after receiving
    chicken = _ing(session, "Chicken")
    assert chicken.last_cost == Decimal("120000")
    assert chicken.unit_cost < Decimal("50000")
    assert session.exec(select(IngredientCostChange)).one().purchase_price == Decimal("120000")

    row = next(r for r in costing.margin_alerts(session) if r["item"].id == ayam.id)
    assert row["latest_cost"] > row["avg_cost"]
    assert row["cost"] == row["latest_cost"]  # judged on the higher cost
    expected = row["latest_cost"] / Decimal("0.33")
    assert row["suggested_price"] >= expected and row["suggested_price"] - expected < 500
    assert row["suggested_price"] % 500 == 0

    page = client.get("/inventory/recipes").text
    assert "over their food-cost target" in page and "Set " in page
    assert "Ayam Bakar Madu" in client.get("/reports").text  # dashboard banner

    client.post(f"/inventory/recipes/{ayam.id}/apply-price")
    session.refresh(ayam)
    assert ayam.price == row["suggested_price"]
    assert not any(r["item"].id == ayam.id for r in costing.margin_alerts(session))


def test_per_dish_target_overrides_default(client, session):
    login(client, session, "Rina", "2222")
    nasi = _item(session, "Nasi Goreng Spesial")
    row = next(r for r in costing.dish_margins(session) if r["item"].id == nasi.id)
    assert not row["over_target"]
    client.post(f"/inventory/recipes/{nasi.id}/target", data={"target": str(round(row["pct"] - 1, 1))})
    session.refresh(nasi)
    assert any(r["item"].id == nasi.id for r in costing.margin_alerts(session))
    client.post(f"/inventory/recipes/{nasi.id}/target", data={"target": ""})  # back to default
    session.refresh(nasi)
    assert nasi.target_food_cost_pct is None


def test_suggested_price_includes_tax_when_prices_are_tax_inclusive(monkeypatch):
    monkeypatch.setattr(settings, "tax_inclusive", True)
    monkeypatch.setattr(settings, "price_rounding", 10)  # e.g. EUR 0.10 in cents
    # cost 3.00 at 30% target = 10.00 net, +10% VAT = 11.00
    assert costing.suggested_price(Decimal(300), 30) == 1100
    assert costing.net_price(1100) == Decimal(1000)
