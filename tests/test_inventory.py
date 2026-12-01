from decimal import Decimal

from sqlmodel import select

from app.models import (
    Branch,
    Ingredient,
    MenuItem,
    Modifier,
    MovementReason,
    POStatus,
    PurchaseOrder,
    StockMovement,
    Supplier,
)
from app.services import inventory as inv
from tests.conftest import login


def _ing(session, name):
    return session.exec(select(Ingredient).where(Ingredient.name == name)).one()


def _item(session, name):
    return session.exec(select(MenuItem).where(MenuItem.name == name)).one()


def _stock(session, name):
    branch = session.exec(select(Branch)).first()
    ing = _ing(session, name)
    return inv.on_hand(session, branch.id, ing.id).get(ing.id, Decimal(0))


def _paid_order(client, session, lines):
    r = client.post("/pos/orders", data={"order_type": "takeaway"}, follow_redirects=False)
    oid = int(r.headers["location"].rsplit("/", 1)[1])
    for data in lines:
        client.post(f"/pos/orders/{oid}/items", data=data)
    client.post(f"/pos/orders/{oid}/payments", data={"method": "card", "amount": "999.999.999"})  # too much: rejected
    page = client.get(f"/pos/orders/{oid}/pay").text
    balance = page.split('name="amount" value="')[1].split('"')[0]
    client.post(f"/pos/orders/{oid}/payments", data={"method": "card", "amount": balance})
    return oid


def test_paying_an_order_deducts_recipe_and_modifier_ingredients(client, session):
    login(client, session, "Budi", "1111")
    client.post("/shifts/open", data={"opening_float": "0"})
    coffee_before, milk_before = _stock(session, "Coffee beans"), _stock(session, "Milk")

    kopi = _item(session, "Kopi Susu")
    extra = session.exec(select(Modifier).where(Modifier.name == "Extra shot")).one()
    _paid_order(client, session, [
        {"menu_item_id": kopi.id, "qty": 2},  # 2 plain
        {"menu_item_id": kopi.id, "modifier_id": extra.id},  # 1 with extra shot
    ])
    # 3 x 0.018 + 1 x 0.009 coffee, 3 x 0.15 milk
    assert coffee_before - _stock(session, "Coffee beans") == Decimal("0.063")
    assert milk_before - _stock(session, "Milk") == Decimal("0.45")


def test_unpaid_and_voided_orders_do_not_touch_stock(client, session):
    login(client, session, "Rina", "2222")
    rice_before = _stock(session, "Rice")
    r = client.post("/pos/orders", data={"order_type": "takeaway"}, follow_redirects=False)
    oid = int(r.headers["location"].rsplit("/", 1)[1])
    client.post(f"/pos/orders/{oid}/items", data={"menu_item_id": _item(session, "Nasi Goreng Spesial").id})
    client.post(f"/pos/orders/{oid}/void", data={"reason": "test"})
    assert _stock(session, "Rice") == rice_before
    assert not session.exec(select(StockMovement).where(StockMovement.reason == MovementReason.sale)).first()


def test_food_cost_percentage(session):
    # Es Teh: 0.005 kg tea @60.000 + 0.02 kg sugar @16.000 = 300 + 320 = 620 on a 10.000 price
    teh = _item(session, "Es Teh Manis")
    assert inv.portion_cost(session, teh.id) == Decimal("620")
    assert inv.food_cost_pct(session, teh) == Decimal("6.2")


def test_receiving_po_adds_stock_and_updates_weighted_average_cost(client, session):
    login(client, session, "Rina", "2222")
    chicken = _ing(session, "Chicken")  # 8 kg @ 38.000
    supplier = session.exec(select(Supplier)).first()
    client.post("/inventory/purchases", data={"supplier_id": supplier.id})
    po = session.exec(select(PurchaseOrder)).one()
    client.post(f"/inventory/purchases/{po.id}/lines",
                data={"ingredient_id": chicken.id, "quantity": "2", "line_cost": "84.000"})  # 2 kg @ 42.000
    client.post(f"/inventory/purchases/{po.id}/status", data={"status": "received"})
    session.refresh(po)
    session.refresh(chicken)
    assert po.status == POStatus.received
    assert _stock(session, "Chicken") == Decimal("10")
    # (8 * 38.000 + 2 * 42.000) / 10 = 38.800
    assert chicken.unit_cost == Decimal("38800")

    # received POs are locked
    r = client.post(f"/inventory/purchases/{po.id}/status", data={"status": "cancelled"})
    assert "Can&#39;t change a received order" in r.text or "received order" in r.text


def test_low_stock_suggestion_tops_up_to_par(client, session):
    login(client, session, "Rina", "2222")
    supplier = session.exec(select(Supplier)).first()
    client.post("/inventory/purchases", data={"supplier_id": supplier.id, "from_low_stock": "true"})
    po = session.exec(select(PurchaseOrder)).one()
    lines = {session.get(Ingredient, x.ingredient_id).name: x.quantity for x in inv.po_lines(session, po)}
    # Noodles: 2 on hand, reorder at 3, par 10 -> order 8
    assert lines == {"Noodles": Decimal("8")}


def test_count_and_waste_and_transfer(client, session):
    login(client, session, "Owner", "1234")
    main = session.exec(select(Branch)).first()
    client.post("/admin/branches", data={"name": "Second"})
    second = session.exec(select(Branch).where(Branch.name == "Second")).one()
    sugar = _ing(session, "Sugar")  # 5 kg

    client.post(f"/inventory/ingredients/{sugar.id}/count", data={"counted": "4.5"})
    assert _stock(session, "Sugar") == Decimal("4.5")
    client.post(f"/inventory/ingredients/{sugar.id}/waste", data={"quantity": "0.5", "note": "wet"})
    assert _stock(session, "Sugar") == Decimal("4")
    client.post("/inventory/transfer", data={"ingredient_id": sugar.id, "to_branch_id": second.id, "quantity": "1"})
    assert inv.on_hand(session, main.id, sugar.id)[sugar.id] == Decimal("3")
    assert inv.on_hand(session, second.id, sugar.id)[sugar.id] == Decimal("1")


def test_cashier_cannot_open_inventory(client, session):
    login(client, session, "Budi", "1111")
    assert client.get("/inventory").status_code == 403


def test_inventory_pages_render(client, session):
    login(client, session, "Owner", "1234")
    supplier = session.exec(select(Supplier)).first()
    client.post("/inventory/purchases", data={"supplier_id": supplier.id, "from_low_stock": "true"})
    po = session.exec(select(PurchaseOrder)).one()
    item = _item(session, "Kopi Susu")
    for path in ["/inventory", "/inventory/movements", "/inventory/recipes", f"/inventory/recipes/{item.id}",
                 "/inventory/suppliers", "/inventory/purchases", f"/inventory/purchases/{po.id}"]:
        assert client.get(path).status_code == 200, path
