import hashlib
import json

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from app import payments
from app.main import app
from app.models import (
    Branch,
    DiningTable,
    KitchenStatus,
    MenuItem,
    Modifier,
    Order,
    OrderItem,
    OrderStatus,
    Payment,
    PaymentIntent,
    PaymentMethod,
    User,
)
from app.services import guest, shifts
from tests.conftest import login


@pytest.fixture()
def table(session):
    return session.exec(select(DiningTable).order_by(DiningTable.id)).first()


@pytest.fixture()
def phone(client):
    """A guest's phone: its own cookies, no staff login."""
    return TestClient(app)


@pytest.fixture()
def open_shift(session):
    budi = session.exec(select(User).where(User.name.startswith("Budi"))).one()
    return shifts.open_shift(session, session.exec(select(Branch)).first().id, budi, 0)


@pytest.fixture(autouse=True)
def _no_provider():
    payments.set_provider(None)
    yield
    payments.set_provider(None)


def _dish(session, name):
    return session.exec(select(MenuItem).where(MenuItem.name == name)).one()


def test_guest_orders_from_table_qr_and_staff_confirms(client, phone, session, table):
    nasi = _dish(session, "Nasi Goreng Spesial")
    telur = session.exec(select(Modifier).where(Modifier.name == "Extra telur")).one()
    page = phone.get(f"/t/{table.qr_token}")
    assert page.status_code == 200 and "Nasi Goreng Spesial" in page.text and table.name in page.text
    phone.post(f"/t/{table.qr_token}/cart", data={"item": nasi.id, "qty": 2, "mods": [telur.id], "note": "pedas"})
    phone.post(f"/t/{table.qr_token}/cart", data={"item": _dish(session, "Es Teh Manis").id})
    r = phone.post(f"/t/{table.qr_token}/order")
    assert "Your order is in" in r.text and "waiting for staff" in r.text

    order = session.exec(select(Order).where(Order.table_id == table.id)).one()
    assert order.source == "qr" and order.user_id is None and order.status == OrderStatus.open
    lines = session.exec(select(OrderItem).where(OrderItem.order_id == order.id)).all()
    assert sorted((x.name, x.qty, x.kitchen_status) for x in lines) == [
        ("Es Teh Manis", 1, KitchenStatus.new), ("Nasi Goreng Spesial", 2, KitchenStatus.new)]
    assert any("Extra telur" in x.modifiers and x.note == "pedas" for x in lines)

    login(client, session, "Budi", "1111")
    floor = client.get("/pos").text
    assert "Guest QR order" in floor and "📱 new" in floor
    client.post(f"/pos/orders/{order.id}/send")
    assert "Guest QR order" not in client.get("/pos").text
    assert "cooking" in phone.get(f"/t/{table.qr_token}").text


def test_bad_token_and_flooding_are_refused(phone, session, table):
    assert phone.get("/t/not-a-real-token").status_code == 404
    kopi = _dish(session, "Kopi Susu")
    phone.post(f"/t/{table.qr_token}/cart", data={"item": kopi.id, "qty": 20})
    phone.post(f"/t/{table.qr_token}/cart", data={"item": kopi.id, "qty": 20})
    assert "at most" in phone.post(f"/t/{table.qr_token}/order").text
    for _ in range(4):
        phone.post(f"/t/{table.qr_token}/cart/0/remove")
    for _ in range(4):
        phone.post(f"/t/{table.qr_token}/cart", data={"item": kopi.id})
        r = phone.post(f"/t/{table.qr_token}/order")
    assert "wait a moment" in r.text


def test_guest_pays_with_mock_qris_and_payment_is_recorded_once(phone, session, table, open_shift):
    payments.set_provider(payments.MockProvider())
    phone.post(f"/t/{table.qr_token}/cart", data={"item": _dish(session, "Ayam Bakar Madu").id})
    phone.post(f"/t/{table.qr_token}/order")
    order = session.exec(select(Order).where(Order.table_id == table.id)).one()
    assert "with QRIS" in phone.get(f"/t/{table.qr_token}").text
    r = phone.post(f"/t/{table.qr_token}/pay")
    assert "<svg" in r.text and "Test mode" in r.text
    intent = session.exec(select(PaymentIntent)).one()
    assert intent.amount == order.total
    assert phone.post(f"/t/{table.qr_token}/pay").text.count("<svg") == 1  # same QR reused
    assert len(session.exec(select(PaymentIntent)).all()) == 1

    r = phone.post(f"/t/{table.qr_token}/pay/{intent.reference}/simulate")
    assert "Paid. Thank you" in r.text
    phone.post(f"/t/{table.qr_token}/pay/{intent.reference}/simulate")  # repeated notice: no double payment
    session.expire_all()
    pays = session.exec(select(Payment).where(Payment.order_id == order.id)).all()
    assert len(pays) == 1 and pays[0].method == PaymentMethod.qr and pays[0].user_id is None
    assert session.get(Order, order.id).status == OrderStatus.paid


def test_other_tables_cannot_see_a_payment(phone, session, table, open_shift):
    payments.set_provider(payments.MockProvider())
    phone.post(f"/t/{table.qr_token}/cart", data={"item": _dish(session, "Kopi Susu").id})
    phone.post(f"/t/{table.qr_token}/order")
    phone.post(f"/t/{table.qr_token}/pay")
    intent = session.exec(select(PaymentIntent)).one()
    other = session.exec(select(DiningTable).where(DiningTable.id != table.id)).first()
    assert phone.get(f"/t/{other.qr_token}/pay/{intent.reference}").status_code == 404


def test_online_payment_needs_open_shift(phone, session, table):
    payments.set_provider(payments.MockProvider())
    phone.post(f"/t/{table.qr_token}/cart", data={"item": _dish(session, "Kopi Susu").id})
    phone.post(f"/t/{table.qr_token}/order")
    assert "with QRIS" not in phone.get(f"/t/{table.qr_token}").text
    assert "cashier isn" in phone.post(f"/t/{table.qr_token}/pay").text


class FakeHTTP:
    def __init__(self, responses):
        self.responses, self.calls = responses, []

    def post(self, url, json=None):
        self.calls.append(("POST", url, json))
        return self.responses.pop(0)

    def get(self, url):
        self.calls.append(("GET", url, None))
        return self.responses.pop(0)


class Resp:
    def __init__(self, data, status=200):
        self._data, self.status_code, self.text = data, status, json.dumps(data)

    def json(self):
        return self._data


def test_midtrans_charge_and_signed_webhook(client, session, table, open_shift):
    http = FakeHTTP([Resp({"status_code": "201", "transaction_id": "mt-1", "qr_string": "000201QRIS"})])
    mt = payments.MidtransProvider("SB-Mid-server-xyz", production=False, http=http)
    payments.set_provider(mt)
    order = guest.place(session, table, [{"item": _dish(session, "Kopi Susu").id, "qty": 1}])
    intent = guest.start_payment(session, order)
    method, url, body = http.calls[0]
    assert url == "https://api.sandbox.midtrans.com/v2/charge" and body["payment_type"] == "qris"
    assert body["transaction_details"] == {"order_id": intent.reference, "gross_amount": order.total}

    payload = {"order_id": intent.reference, "status_code": "200", "gross_amount": f"{order.total}.00",
               "transaction_status": "settlement"}
    bad = client.post("/api/payments/midtrans/webhook", json={**payload, "signature_key": "forged"})
    assert bad.status_code == 400
    sig = hashlib.sha512((intent.reference + "200" + f"{order.total}.00" + "SB-Mid-server-xyz").encode()).hexdigest()
    ok = client.post("/api/payments/midtrans/webhook", json={**payload, "signature_key": sig})
    assert ok.json() == {"status": "paid"}
    client.post("/api/payments/midtrans/webhook", json={**payload, "signature_key": sig})  # retried webhook
    session.expire_all()
    assert len(session.exec(select(Payment).where(Payment.order_id == order.id)).all()) == 1


def test_xendit_polling_marks_paid_without_webhook(session, table, open_shift):
    http = FakeHTTP([Resp({"id": "qr_123", "qr_string": "000201XENDIT"}),
                     Resp({"data": []}),
                     Resp({"data": [{"status": "SUCCEEDED"}]})])
    payments.set_provider(payments.XenditProvider("xnd_development_abc", "cb-token", http=http))
    order = guest.place(session, table, [{"item": _dish(session, "Kopi Susu").id, "qty": 1}])
    intent = guest.start_payment(session, order)
    assert http.calls[0][2]["type"] == "DYNAMIC" and http.calls[0][2]["reference_id"] == intent.reference
    assert guest.refresh(session, intent).status == "pending"
    assert guest.refresh(session, intent).status == "paid"
    assert http.calls[-1][1] == "https://api.xendit.co/qr_codes/qr_123/payments"
    session.refresh(order)
    assert order.status == OrderStatus.paid


def test_table_qr_print_page(client, session, table):
    login(client, session, "Rina", "2222")
    page = client.get("/admin/tables/qr").text
    assert f"/t/{table.qr_token}" in page and "<svg" in page
    old = table.qr_token
    client.post(f"/admin/tables/{table.id}/new-qr")
    session.refresh(table)
    assert table.qr_token != old
