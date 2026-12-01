from datetime import timedelta
from decimal import Decimal

from sqlmodel import select

from app.models import AuditEvent, AuditKind, Branch, Ingredient, MenuItem, OrderType, PaymentMethod, User
from app.services import inventory as inv
from app.services import loss, orders, shifts, variance
from app.timeutil import today
from tests.conftest import login


def _users(session):
    get = lambda p: session.exec(select(User).where(User.name.startswith(p))).one()  # noqa: E731
    return get("Budi"), get("Rina")


def _bill(session, cashier, branch, shift, items=("Nasi Goreng Spesial",), remove_after_send=False,
          discount=0, approver=None):
    order = orders.create_order(session, cashier, branch.id, OrderType.takeaway)
    for name in items:
        line = orders.add_item(session, order, session.exec(select(MenuItem).where(MenuItem.name == name)).one())
    if remove_after_send:
        extra = orders.add_item(session, order, session.exec(select(MenuItem).where(MenuItem.name == "Kopi Susu")).one())
        orders.send_to_kitchen(session, order)
        orders.change_qty(session, order, extra.id, -1, cashier)
    if discount:
        orders.set_discount(session, order, discount, approver)
    orders.take_payment(session, order, shift, cashier, PaymentMethod.card, order.total)
    return order, line


def test_removing_a_sent_item_is_logged_but_unsent_is_not(session):
    budi, _ = _users(session)
    branch = session.exec(select(Branch)).first()
    order = orders.create_order(session, budi, branch.id, OrderType.takeaway)
    kopi = session.exec(select(MenuItem).where(MenuItem.name == "Kopi Susu")).one()
    line = orders.add_item(session, order, kopi, qty=2)
    orders.change_qty(session, order, line.id, -1, budi)  # not sent yet: normal correction
    assert not session.exec(select(AuditEvent)).all()
    orders.send_to_kitchen(session, order)
    orders.change_qty(session, order, line.id, -1, budi)
    e = session.exec(select(AuditEvent)).one()
    assert e.kind == AuditKind.removed_after_send and e.amount == kopi.price and e.staff_id == budi.id


def test_staff_with_unusual_removals_discounts_and_short_cash_is_flagged(session):
    budi, rina = _users(session)
    branch = session.exec(select(Branch)).first()
    shift = shifts.open_shift(session, branch.id, budi, 200000)
    for _ in range(20):
        _bill(session, rina, branch, shift)  # Rina: clean
    for i in range(10):
        _bill(session, budi, branch, shift, remove_after_send=i < 4, discount=10000 if i < 4 else 0, approver=rina)
    shifts.close_shift(session, shift, rina, shifts.expected_cash(session, shift) - 100000)
    for _ in range(2):
        s = shifts.open_shift(session, branch.id, budi, 100000)
        shifts.close_shift(session, s, rina, 50000)  # 50.000 short

    data = loss.staff_risk(session, [branch.id], today(), today())
    flagged = {r.user.name: r for r in data["flagged"]}
    assert list(flagged) == [budi.name]
    flags = " ".join(flagged[budi.name].flags)
    assert "Items removed after sending" in flags and "Discounts" in flags and "Cash short" in flags
    assert any(e.kind == AuditKind.cash_variance and e.amount == -100000 for e in data["events"])


def test_variance_shows_unexplained_loss_beyond_recipes_and_waste(session):
    budi, rina = _users(session)
    branch = session.exec(select(Branch)).first()
    shift = shifts.open_shift(session, branch.id, budi, 0)
    for _ in range(10):
        _bill(session, budi, branch, shift, items=("Ayam Bakar Madu",))  # 10 x 0.25 kg chicken
    chicken = session.exec(select(Ingredient).where(Ingredient.name == "Chicken")).one()
    inv.record_waste(session, branch.id, chicken, Decimal("0.1"), rina, "dropped")
    book = inv.on_hand(session, branch.id, chicken.id)[chicken.id]
    inv.record_count(session, branch.id, chicken, book - Decimal("0.25"), rina)  # 0.25 kg missing

    r = next(x for x in variance.report(session, [branch.id], today() - timedelta(days=1), today())["rows"]
             if x["ingredient"].id == chicken.id)
    assert r["sold"] == Decimal("2.5") and r["waste"] == Decimal("0.1") and r["missing"] == Decimal("0.25")
    assert round(r["pct"], 1) == 10.0 and r["alert"]
    assert r["missing_value"] == Decimal("0.25") * chicken.unit_cost


def test_pages_render(client, session):
    login(client, session, "Owner", "1234")
    assert "Loss prevention" in client.get("/reports/loss").text
    assert "Stock variance" in client.get("/inventory/variance").text
