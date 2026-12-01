from datetime import datetime, time, timedelta, timezone
from urllib.parse import unquote

import pytest
from sqlmodel import select

from app.models import Branch, DiningTable, Order, OrderStatus, Reservation, ReservationStatus, User
from app.services import reservations as res
from app.services.errors import POSError
from app.timeutil import local_to_utc, today, tz
from tests.conftest import login


@pytest.fixture()
def ctx(session):
    branch = session.exec(select(Branch)).first()
    budi = session.exec(select(User).where(User.name.startswith("Budi"))).one()
    tables = session.exec(select(DiningTable).order_by(DiningTable.id)).all()
    return branch, budi, tables


def test_whatsapp_numbers_and_links():
    assert res.wa_number("0812-3456 7890") == "6281234567890"
    assert res.wa_number("+65 9123 4567") == "6591234567"
    assert res.wa_number("0062 812 1111 2222") == "6281211112222"
    assert res.wa_link("", "hi") is None
    link = res.wa_link("0812 3456 7890", "Halo Andi, meja siap")
    assert link.startswith("https://wa.me/6281234567890?text=") and unquote(link.split("=", 1)[1]) == "Halo Andi, meja siap"


def test_bookings_cant_double_book_a_table(session, ctx):
    branch, budi, tables = ctx
    tomorrow = today() + timedelta(days=1)
    res.add_booking(session, branch.id, budi, "Andi", "0812", 4, local_to_utc(tomorrow, time(19)), tables[0].id)
    with pytest.raises(POSError, match="already booked"):
        res.add_booking(session, branch.id, budi, "Maria", "", 2, local_to_utc(tomorrow, time(20)), tables[0].id)
    res.add_booking(session, branch.id, budi, "Maria", "", 2, local_to_utc(tomorrow, time(21)), tables[0].id)
    with pytest.raises(POSError, match="name"):
        res.add_booking(session, branch.id, budi, " ", "", 2, local_to_utc(tomorrow, time(12)))
    assert [r.name for r in res.bookings_on(session, branch.id, tomorrow)] == ["Andi", "Maria"]


def test_seating_opens_the_tables_bill_and_tracks_the_wait(session, ctx):
    branch, budi, tables = ctx
    w = res.add_walkin(session, branch.id, budi, "Dina", "0811", 3, 15)
    w.at = datetime.now(timezone.utc) - timedelta(minutes=20)
    session.add(w)
    session.commit()
    assert [r.name for r in res.waitlist(session, branch.id)] == ["Dina"]
    res.notify(session, w)
    assert w.status == ReservationStatus.notified
    order_id = res.seat(session, w, tables[1].id, budi)
    order = session.get(Order, order_id)
    assert order.table_id == tables[1].id and order.guests == 3 and order.status == OrderStatus.open
    assert w.status == ReservationStatus.seated and res.waitlist(session, branch.id) == []
    assert res.average_wait(session, branch.id) == 20
    other = res.add_walkin(session, branch.id, budi, "Hendra", "", 2)
    with pytest.raises(POSError, match="open bill"):
        res.seat(session, other, tables[1].id, budi)
    res.close(session, other, ReservationStatus.cancelled)
    with pytest.raises(POSError):
        res.seat(session, other, tables[2].id, budi)


def test_reservation_pages_floor_badge_and_whatsapp_redirect(client, session, ctx):
    branch, budi, tables = ctx
    login(client, session, "Budi", "1111")
    soon = (datetime.now(timezone.utc) + timedelta(minutes=45)).astimezone(tz())
    r = client.post("/pos/reservations", data={
        "name": "Andi", "phone": "0812 3456 7890", "party": "4", "day": str(soon.date()),
        "at": soon.strftime("%H:%M"), "table_id": str(tables[0].id), "note": "Birthday"}, follow_redirects=True)
    assert r.status_code == 200 and "Andi" in r.text and "Confirm on WhatsApp" in r.text
    booking = session.exec(select(Reservation)).one()
    assert "Reserved" in client.get("/pos").text
    wa = client.post(f"/pos/reservations/{booking.id}/notify", data={"kind": "confirm"}, follow_redirects=False)
    assert wa.status_code == 303 and wa.headers["location"].startswith("https://wa.me/6281234567890?text=")
    assert "Andi" in unquote(wa.headers["location"])
    client.post("/pos/waitlist", data={"name": "Dina", "party": "2", "quoted": "15", "phone": ""})
    page = client.get("/pos/reservations").text
    assert "Dina" in page and "Waitlist" in page
    seat = client.post(f"/pos/reservations/{booking.id}/seat", data={"table_id": str(tables[0].id)},
                       follow_redirects=False)
    assert seat.status_code == 303 and seat.headers["location"].startswith("/pos/orders/")


def test_language_toggle_switches_staff_and_guest_pages(client, session, ctx):
    branch, budi, tables = ctx
    login(client, session, "Budi", "1111")
    assert "Send to kitchen" not in client.get("/pos").text  # sanity: floor has no ticket
    assert ">Floor<" in client.get("/pos").text
    r = client.get("/lang/id", headers={"referer": "http://testserver/pos/reservations"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/pos/reservations"
    client.cookies.set("ts_lang", "id")
    page = client.get("/pos").text
    assert ">Denah<" in page and 'lang="id"' in page and "Bawa pulang" in page
    wa = client.post("/pos/waitlist", data={"name": "Dina", "party": "2", "phone": "0811 2222 3333"})
    assert "Daftar tunggu" in wa.text
    dina = session.exec(select(Reservation).where(Reservation.name == "Dina")).one()
    link = client.post(f"/pos/reservations/{dina.id}/notify", follow_redirects=False).headers["location"]
    assert "meja Anda" in unquote(link)
    # an external referer never becomes the redirect target
    r = client.get("/lang/en", headers={"referer": "https://evil.example//x"}, follow_redirects=False)
    assert r.headers["location"] == "/"
    guest = client.get(f"/t/{tables[0].qr_token}")
    assert guest.status_code == 200
