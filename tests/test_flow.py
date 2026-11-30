from sqlmodel import select

from app.models import DiningTable, MenuItem, Order, OrderStatus, Shift
from tests.conftest import login


def _item(session, name):
    return session.exec(select(MenuItem).where(MenuItem.name == name)).one()


def test_login_required(client):
    r = client.get("/pos", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"


def test_wrong_pin_rejected(client, session):
    from app.models import User

    user = session.exec(select(User)).first()
    r = client.post("/login", data={"user_id": user.id, "pin": "0000"}, follow_redirects=False)
    assert r.headers["location"] == "/login"


def test_full_dine_in_flow_with_split_cash_and_card(client, session):
    login(client, session, "Budi", "1111")
    assert client.post("/shifts/open", data={"opening_float": "200.000"}).status_code == 200

    table = session.exec(select(DiningTable)).first()
    r = client.post("/pos/orders", data={"order_type": "dine_in", "table_id": table.id}, follow_redirects=False)
    order_id = int(r.headers["location"].rsplit("/", 1)[1])

    # same table again returns the same open bill
    r2 = client.post("/pos/orders", data={"order_type": "dine_in", "table_id": table.id}, follow_redirects=False)
    assert r2.headers["location"] == r.headers["location"]

    nasi = _item(session, "Nasi Goreng Spesial")  # 45.000
    teh = _item(session, "Es Teh Manis")  # 10.000
    client.post(f"/pos/orders/{order_id}/items", data={"menu_item_id": nasi.id})
    client.post(f"/pos/orders/{order_id}/items", data={"menu_item_id": nasi.id})  # merges into qty 2
    r = client.post(f"/pos/orders/{order_id}/items", data={"menu_item_id": teh.id})
    assert "Rp 110.000" in r.text  # (90.000 + 10.000) + 10% PB1

    order = session.get(Order, order_id)
    session.refresh(order)
    assert (order.subtotal, order.tax, order.total) == (100_000, 10_000, 110_000)

    # cashier can't discount
    assert client.post(f"/pos/orders/{order_id}/discount", data={"amount": "5000"}).status_code == 403

    # split: 60.000 card, 50.000 cash from a 100.000 note
    client.post(f"/pos/orders/{order_id}/payments", data={"method": "card", "amount": "60.000"})
    r = client.post(f"/pos/orders/{order_id}/payments",
                    data={"method": "cash", "amount": "50.000", "tendered": "100.000"}, follow_redirects=False)
    assert r.headers["location"].endswith("/receipt")
    session.refresh(order)
    assert order.status == OrderStatus.paid

    receipt = client.get(f"/pos/orders/{order_id}/receipt")
    assert "Rp 110.000" in receipt.text and "50.000" in receipt.text

    # close drawer: 200.000 float + 50.000 cash = 250.000 expected
    client.post("/shifts/close", data={"counted_cash": "250.000"})
    shift = session.exec(select(Shift)).one()
    session.refresh(shift)
    assert shift.expected_cash == 250_000 and shift.counted_cash == 250_000


def test_payment_needs_open_shift_and_cannot_exceed_balance(client, session):
    login(client, session, "Budi", "1111")
    r = client.post("/pos/orders", data={"order_type": "takeaway"}, follow_redirects=False)
    order_id = int(r.headers["location"].rsplit("/", 1)[1])
    client.post(f"/pos/orders/{order_id}/items", data={"menu_item_id": _item(session, "Es Jeruk").id})

    r = client.post(f"/pos/orders/{order_id}/payments", data={"method": "cash", "amount": "16.500"})
    assert "Open a cash shift" in r.text

    client.post("/shifts/open", data={"opening_float": "0"})
    r = client.post(f"/pos/orders/{order_id}/payments", data={"method": "card", "amount": "999.000"})
    assert "more than the remaining balance" in r.text


def test_kitchen_flow(client, session):
    login(client, session, "Budi", "1111")
    r = client.post("/pos/orders", data={"order_type": "takeaway"}, follow_redirects=False)
    order_id = int(r.headers["location"].rsplit("/", 1)[1])
    client.post(f"/pos/orders/{order_id}/items", data={"menu_item_id": _item(session, "Kopi Susu").id})
    client.post(f"/pos/orders/{order_id}/send")

    client.post("/logout")
    login(client, session, "Kitchen", "3333")
    board = client.get("/kitchen")
    assert "Kopi Susu" in board.text
    assert client.get("/pos").status_code == 403  # kitchen staff can't use the till


def test_manager_discount_and_void(client, session):
    login(client, session, "Rina", "2222")
    r = client.post("/pos/orders", data={"order_type": "takeaway"}, follow_redirects=False)
    order_id = int(r.headers["location"].rsplit("/", 1)[1])
    client.post(f"/pos/orders/{order_id}/items", data={"menu_item_id": _item(session, "Lumpia Sayur").id})
    client.post(f"/pos/orders/{order_id}/discount", data={"amount": "5.000"})
    order = session.get(Order, order_id)
    session.refresh(order)
    assert order.total == 22_000  # (25.000 - 5.000) * 1.1

    client.post(f"/pos/orders/{order_id}/void", data={"reason": "Customer left"})
    session.refresh(order)
    assert order.status == OrderStatus.void
