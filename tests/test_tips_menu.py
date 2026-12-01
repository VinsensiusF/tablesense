from datetime import time, timedelta
from decimal import Decimal

from sqlmodel import select

from app.config import settings
from app.models import Branch, MenuItem, OrderType, PaymentMethod, Role, TimeEntry, User
from app.services import forecast, gratuity, orders, shifts
from app.timeutil import local_to_utc, today
from tests.conftest import login


def _user(session, prefix):
    return session.exec(select(User).where(User.name.startswith(prefix))).one()


def test_cash_tip_changes_change_and_expected_drawer(session):
    budi = _user(session, "Budi")
    branch = session.exec(select(Branch)).first()
    shift = shifts.open_shift(session, branch.id, budi, 100000)
    order = orders.create_order(session, budi, branch.id, OrderType.takeaway)
    orders.add_item(session, order, session.exec(select(MenuItem).where(MenuItem.name == "Kopi Susu")).one())
    p = orders.take_payment(session, order, shift, budi, PaymentMethod.cash, order.total, tendered=50000, tip=10000)
    assert p.change == 50000 - order.total - 10000
    assert shifts.expected_cash(session, shift) == 100000 + order.total + 10000


def test_service_and_tips_split_by_hours_and_role_and_add_up(session, monkeypatch):
    monkeypatch.setattr(settings, "service_charge_rate", 0.05)
    monkeypatch.setattr(settings, "service_charge_staff_share", 0.9)
    branch = session.exec(select(Branch)).first()
    budi, rina, kitchen = _user(session, "Budi"), _user(session, "Rina"), _user(session, "Kitchen")
    shift = shifts.open_shift(session, branch.id, budi, 0)
    for _ in range(3):
        order = orders.create_order(session, budi, branch.id, OrderType.takeaway)
        orders.add_item(session, order, session.exec(select(MenuItem).where(MenuItem.name == "Ayam Bakar Madu")).one())
        orders.take_payment(session, order, shift, budi, PaymentMethod.card, order.total, tip=7001)
    day = today()
    for u, hours in ((budi, 8), (rina, 4), (kitchen, 8)):
        session.add(TimeEntry(user_id=u.id, branch_id=branch.id, clock_in=local_to_utc(day, time(8)),
                              clock_out=local_to_utc(day, time(8)) + timedelta(hours=hours)))
    session.commit()
    data = gratuity.distribute(session, branch.id, day, day)
    p = data["pool"]
    assert p["tips"] == 21003 and p["service_to_staff"] == int(p["service_charge"] * Decimal("0.9"))
    by = {s.user.name: s for s in data["shares"]}
    assert set(by) >= {budi.name, rina.name, kitchen.name}
    assert all(s.user.role != Role.owner for s in data["shares"])
    assert sum(s.amount for s in data["shares"]) + p["unallocated"] == p["total"]
    # Rina: 4 h x 1.5 = 6 points vs Budi 8 h x 1 = 8 points
    assert abs(by[rina.name].amount / by[budi.name].amount - 6 / 8) < 0.01


def test_menu_engineering_gives_priced_actions_and_apply_works(client, session):
    login(client, session, "Rina", "2222")
    rina = _user(session, "Rina")
    branch = session.exec(select(Branch)).first()
    shift = shifts.open_shift(session, branch.id, rina, 0)
    sold = {"Nasi Goreng Spesial": 30, "Es Teh Manis": 30, "Ayam Bakar Madu": 4, "Kopi Susu": 25,
            "Mie Goreng Jawa": 2, "Sate Ayam (10)": 3}
    for name, n in sold.items():
        order = orders.create_order(session, rina, branch.id, OrderType.takeaway)
        orders.add_item(session, order, session.exec(select(MenuItem).where(MenuItem.name == name)).one(), qty=n)
        orders.take_payment(session, order, shift, rina, PaymentMethod.card, order.total)
    me = forecast.menu_engineering(session, [branch.id], today(), today())
    rows = {r["item"].name: r for r in me["rows"]}
    assert all(r["action_text"] for r in me["rows"] if r["class"])
    reprice = [r for r in me["rows"] if r["action"] == "reprice"]
    assert reprice, {n: (r["class"], r["action"]) for n, r in rows.items()}
    r = reprice[0]
    assert r["new_price"] <= r["item"].price * 1.10 + settings.price_rounding and r["impact"] > 0
    client.post(f"/ai/menu/{r['item'].id}/price", data={"price": r["new_price"]})
    session.refresh(r["item"])
    assert r["item"].price == r["new_price"]
    assert "Do these first" in client.get("/ai/menu").text
    assert "To share with staff" in client.get("/attendance/tips").text
