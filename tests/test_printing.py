import socket
import threading

import pytest
from sqlmodel import select

from app import printing
from app.config import settings
from app.models import MenuItem
from tests.conftest import login


@pytest.fixture()
def printer():
    """A fake network printer on localhost that records what it receives."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen()
    jobs: list[bytes] = []

    def serve():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            with conn:
                data = b""
                while chunk := conn.recv(65536):
                    data += chunk
                jobs.append(data)

    threading.Thread(target=serve, daemon=True).start()
    yield f"127.0.0.1:{srv.getsockname()[1]}", jobs
    srv.close()


def _wait(jobs, n=1):
    import time

    for _ in range(100):
        if len(jobs) >= n:
            return
        time.sleep(0.02)


def test_ticket_layout_fits_paper_width():
    t = printing.Ticket(width=32)
    t.pair("2x Nasi Goreng Spesial dengan telur mata sapi", "90.000")
    lines = bytes(t.buf[2:]).decode().splitlines()
    assert all(len(line) <= 32 for line in lines)
    assert lines[-1].endswith("90.000")
    assert printing._ascii("Café × 2 − 1") == "Cafe x 2 - 1"


def test_kitchen_ticket_and_receipt_print_over_network(client, session, printer, monkeypatch):
    address, jobs = printer
    monkeypatch.setattr(settings, "kitchen_printer", address)
    monkeypatch.setattr(settings, "receipt_printer", address)
    login(client, session, "Budi", "1111")
    client.post("/shifts/open", data={"opening_float": "0"})
    r = client.post("/pos/orders", data={"order_type": "takeaway"}, follow_redirects=False)
    oid = int(r.headers["location"].rsplit("/", 1)[1])
    nasi = session.exec(select(MenuItem).where(MenuItem.name == "Nasi Goreng Spesial")).one()
    client.post(f"/pos/orders/{oid}/items", data={"menu_item_id": nasi.id, "qty": 2, "note": "no shrimp"})
    client.post(f"/pos/orders/{oid}/send")
    _wait(jobs)
    kitchen = jobs[0]
    assert kitchen.startswith(b"\x1b@") and b"\x1dV" in kitchen
    assert b"2 Nasi Goreng Spesial" in kitchen and b"TAKEAWAY" in kitchen

    client.post(f"/pos/orders/{oid}/send")  # nothing new: no second kitchen ticket
    page = client.get(f"/pos/orders/{oid}/pay").text
    balance = page.split('name="amount" value="')[1].split('"')[0]
    client.post(f"/pos/orders/{oid}/payments", data={"method": "card", "amount": balance})
    r = client.post(f"/pos/orders/{oid}/print")
    _wait(jobs, 2)
    assert len(jobs) == 2 and b"TOTAL" in jobs[1] and b"CARD" in jobs[1]
    assert "Receipt printed" in r.text


def test_printer_offline_is_reported_not_fatal(client, session, monkeypatch):
    monkeypatch.setattr(settings, "kitchen_printer", "127.0.0.1:1")  # nothing listens there
    login(client, session, "Budi", "1111")
    r = client.post("/pos/orders", data={"order_type": "takeaway"}, follow_redirects=False)
    oid = int(r.headers["location"].rsplit("/", 1)[1])
    nasi = session.exec(select(MenuItem).where(MenuItem.name == "Nasi Goreng Spesial")).one()
    client.post(f"/pos/orders/{oid}/items", data={"menu_item_id": nasi.id})
    r = client.post(f"/pos/orders/{oid}/send")
    assert r.status_code == 200 and "kitchen printer failed" in r.text
    assert "Nasi Goreng" in client.get("/kitchen").text  # the kitchen screen still has it
