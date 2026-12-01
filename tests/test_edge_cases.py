"""Regression tests for edge cases found in a hardening pass."""
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlmodel import select

from app.models import (
    Branch,
    Campaign,
    DiningTable,
    KitchenStatus,
    MenuItem,
    MovementReason,
    Order,
    OrderItem,
    OrderStatus,
    OrderType,
    RewardKind,
    Role,
    StockMovement,
    TimeEntry,
    User,
)
from app.money import MoneyError, to_minor
from app.security import hash_pin
from app.services import orders as svc
from app.services.errors import POSError
from app.services.shifts import open_shift
from tests.conftest import login


def _item(session, name="Nasi Goreng Spesial"):
    return session.exec(select(MenuItem).where(MenuItem.name == name)).one()


def _user(session, prefix):
    return session.exec(select(User).where(User.name.startswith(prefix))).one()


def _branch(session):
    return session.exec(select(Branch).order_by(Branch.id)).first()


def _order(session, user=None):
    branch = _branch(session)
    user = user or _user(session, "Budi")
    order = svc.create_order(session, user, branch.id, OrderType.takeaway)
    return branch, user, order


# ------------------------------------------------------------------ money and payments


def test_fully_comped_bill_can_be_closed(session):
    branch, user, order = _order(session)
    svc.add_item(session, order, _item(session))
    svc.set_discount(session, order, 45_000)
    assert order.total == 0
    shift = open_shift(session, branch.id, user, 0)
    svc.take_payment(session, order, shift, user, svc.PaymentMethod.cash, 0)
    assert order.status == OrderStatus.paid
    with pytest.raises(POSError):  # zero only closes a zero balance
        _, _, other = _order(session)
        svc.add_item(session, other, _item(session))
        svc.take_payment(session, other, shift, user, svc.PaymentMethod.cash, 0)


def test_comped_bill_closes_through_the_pay_screen(client, session):
    login(client, session, "Rina", "2222")
    client.post("/shifts/open", data={"opening_float": "0"})
    r = client.post("/pos/orders", data={"order_type": "takeaway"}, follow_redirects=False)
    oid = int(r.headers["location"].rsplit("/", 1)[1])
    client.post(f"/pos/orders/{oid}/items", data={"menu_item_id": _item(session).id})
    client.post(f"/pos/orders/{oid}/discount", data={"amount": "45.000"})
    r = client.post(f"/pos/orders/{oid}/payments", data={"method": "cash", "amount": "0"}, follow_redirects=False)
    assert r.headers["location"].endswith("/receipt")


@pytest.mark.parametrize("text", ["NaN", "Infinity", "-inf", "1e100", "99999999999"])
def test_absurd_amounts_are_rejected_not_crashing(text):
    with pytest.raises(MoneyError):
        to_minor(text)


def test_absurd_amount_on_pay_screen_is_a_message(client, session):
    login(client, session, "Budi", "1111")
    client.post("/shifts/open", data={"opening_float": "0"})
    r = client.post("/pos/orders", data={"order_type": "takeaway"}, follow_redirects=False)
    oid = int(r.headers["location"].rsplit("/", 1)[1])
    client.post(f"/pos/orders/{oid}/items", data={"menu_item_id": _item(session).id})
    r = client.post(f"/pos/orders/{oid}/payments", data={"method": "cash", "amount": "NaN"})
    assert r.status_code == 200 and "Invalid amount" in r.text


def test_quantity_is_capped(session):
    _, _, order = _order(session)
    with pytest.raises(POSError):
        svc.add_item(session, order, _item(session), qty=100_000)
    line = svc.add_item(session, order, _item(session), qty=999)
    with pytest.raises(POSError):
        svc.change_qty(session, order, line.id, 1)


def test_plus_on_a_sent_line_reaches_the_kitchen(session):
    _, _, order = _order(session)
    item = _item(session)
    mod = next(m for m in session.exec(select(svc.Modifier).where(svc.Modifier.menu_item_id == item.id))
               if m.name == "Extra telur")
    line = svc.add_item(session, order, item, [mod.id], note="no onion")
    svc.send_to_kitchen(session, order)
    svc.change_qty(session, order, line.id, 1)
    lines = svc.lines(session, order)
    assert len(lines) == 2
    session.refresh(line)
    assert line.qty == 1 and line.kitchen_status == KitchenStatus.sent
    extra = lines[1]
    assert (extra.qty, extra.kitchen_status, extra.modifier_ids, extra.note) == (1, KitchenStatus.new, str(mod.id),
                                                                                  "no onion")
    assert order.subtotal == 2 * (45_000 + 5_000)


# ------------------------------------------------------------------ guest QR ordering


def test_guest_order_with_a_sold_out_dish_places_nothing(session):
    from app.services import guest

    table = session.exec(select(DiningTable)).first()
    nasi, teh = _item(session), _item(session, "Es Teh Manis")
    teh.active = False
    session.add(teh)
    session.commit()
    with pytest.raises(POSError, match="Es Teh Manis"):
        guest.place(session, table, [{"item": nasi.id, "qty": 2}, {"item": teh.id, "qty": 1}])
    session.rollback()
    assert session.exec(select(Order).where(Order.table_id == table.id)).first() is None
    assert session.exec(select(OrderItem)).first() is None


def test_qr_payment_reported_twice_is_recorded_once(session):
    from app import payments
    from app.models import PaymentIntent
    from app.services import guest

    table = session.exec(select(DiningTable)).first()
    branch = _branch(session)
    open_shift(session, branch.id, _user(session, "Budi"), 0)
    order = guest.place(session, table, [{"item": _item(session).id, "qty": 1}])
    payments.set_provider(payments.MockProvider())
    try:
        intent = guest.start_payment(session, order)
        guest.mark_paid(session, intent)
        again = session.exec(select(PaymentIntent).where(PaymentIntent.id == intent.id)).one()
        guest.mark_paid(session, again)
    finally:
        payments.set_provider(None)
    session.refresh(order)
    assert order.status == OrderStatus.paid and svc.paid_amount(session, order) == order.total
    assert intent.note == ""


# ------------------------------------------------------------------ permissions across branches


@pytest.fixture()
def second_branch(session):
    other = Branch(name="Kemang")
    session.add(other)
    session.commit()
    waiter = User(name="Sari (Cashier)", role=Role.cashier, pin_hash=hash_pin("5555"), branch_id=other.id)
    table = DiningTable(branch_id=other.id, name="K1")
    session.add_all([waiter, table])
    session.commit()
    return other, waiter, table


def test_branch_manager_cannot_touch_other_branches_staff(client, session, second_branch):
    other, waiter, _ = second_branch
    rina = login(client, session, "Rina", "2222")
    assert client.post(f"/admin/staff/{waiter.id}/toggle", follow_redirects=False).status_code == 403
    assert client.post(f"/admin/staff/{waiter.id}/rate", data={"hourly_rate": "99.000"},
                       follow_redirects=False).status_code == 403
    # nor raise their own rate
    assert client.post(f"/admin/staff/{rina.id}/rate", data={"hourly_rate": "999.000"},
                       follow_redirects=False).status_code == 403
    # a new hire lands in the manager's own branch, even if the form says otherwise or nothing
    client.post("/admin/staff", data={"name": "Sneaky", "role": "manager", "pin": "9999", "branch_id": other.id})
    client.post("/admin/staff", data={"name": "Roamer", "role": "manager", "pin": "9998"})
    session.expire_all()
    assert {u.name: u.branch_id for u in session.exec(select(User).where(User.name.in_(["Sneaky", "Roamer"])))} == \
        {"Sneaky": rina.branch_id, "Roamer": rina.branch_id}
    session.refresh(waiter)
    assert waiter.active


def test_owner_still_manages_everyone(client, session, second_branch):
    _, waiter, _ = second_branch
    login(client, session, "Owner", "1234")
    assert client.post(f"/admin/staff/{waiter.id}/toggle", follow_redirects=False).status_code == 303
    session.refresh(waiter)
    assert not waiter.active


def test_branch_manager_cannot_reset_other_branch_qr(client, session, second_branch):
    _, _, table = second_branch
    old = table.qr_token
    login(client, session, "Rina", "2222")
    assert client.post(f"/admin/tables/{table.id}/new-qr", follow_redirects=False).status_code == 404
    session.refresh(table)
    assert table.qr_token == old


def test_negative_menu_price_rejected(client, session):
    login(client, session, "Rina", "2222")
    item = _item(session)
    client.post(f"/admin/items/{item.id}", data={"price": "-45.000", "active": "true"})
    session.refresh(item)
    assert item.price == 45_000


# ------------------------------------------------------------------ attendance corrections


def _entry(session, user, hours_ago, length):
    from app.services.attendance import utcnow

    start = utcnow() - timedelta(hours=hours_ago)
    e = TimeEntry(user_id=user.id, branch_id=_branch(session).id, clock_in=start, clock_out=start + timedelta(hours=length))
    session.add(e)
    session.commit()
    return e


def test_manager_cannot_correct_own_hours(session):
    from app.services import attendance as att

    rina = _user(session, "Rina")
    e = _entry(session, rina, 30, 8)
    with pytest.raises(POSError, match="own hours"):
        att.correct_entry(session, e, e.clock_in, e.clock_out + timedelta(hours=4), rina, "forgot")
    att.correct_entry(session, e, e.clock_in, e.clock_out + timedelta(hours=1), _user(session, "Owner"), "ok")


def test_corrections_cannot_overlap_or_be_in_the_future(session):
    from app.services import attendance as att

    rina, budi = _user(session, "Rina"), _user(session, "Budi")
    first = _entry(session, budi, 30, 8)
    second = _entry(session, budi, 10, 4)
    with pytest.raises(POSError, match="Overlaps"):
        att.correct_entry(session, second, first.clock_in + timedelta(hours=1), second.clock_out, rina, "fix")
    with pytest.raises(POSError, match="future"):
        att.correct_entry(session, second, second.clock_in, att.utcnow() + timedelta(hours=3), rina, "fix")


# ------------------------------------------------------------------ reports, campaigns, misc


def test_cogs_rounds_the_total_not_each_movement(session):
    from app.services.reports import summarize
    from app.timeutil import today

    branch = _branch(session)
    for _ in range(10):  # each costs 0.4 of a rupiah; rounding each would report 0
        session.add(StockMovement(branch_id=branch.id, ingredient_id=1, change=Decimal("-0.001"),
                                  reason=MovementReason.sale, unit_cost=Decimal("400")))
    session.commit()
    assert summarize(session, [branch.id], today(), today()).cogs == 4


def test_campaign_rejects_empty_window_and_odd_codes():
    from datetime import time

    from app.services.campaigns import validate

    with pytest.raises(POSError, match="same"):
        validate(Campaign(name="x", reward=RewardKind.percent_off, value=10, start_time=time(15), end_time=time(15)))
    with pytest.raises(POSError, match="letters"):
        validate(Campaign(name="x", reward=RewardKind.percent_off, value=10, code='A"B'))
    validate(Campaign(name="x", reward=RewardKind.percent_off, value=10, code="HEMAT-10"))


def test_back_redirect_never_leaves_the_site(client, session):
    login(client, session, "Owner", "1234")
    b = _branch(session)
    r = client.post("/branch", data={"branch_id": b.id}, headers={"referer": "https://evil.example/phish"},
                    follow_redirects=False)
    assert r.headers["location"] == "/phish"
    r = client.post("/branch", data={"branch_id": b.id}, headers={"referer": "//evil.example"},
                    follow_redirects=False)
    assert r.headers["location"] == "/pos"


def test_order_statuses_are_translated():
    from app.i18n import translate

    assert translate("paid", "id") == "lunas" and translate("void", "id") == "dibatalkan"
