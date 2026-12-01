"""Refunds of paid bills, and the one-open-bill-per-table guard."""
from decimal import Decimal

import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.models import (
    AuditEvent,
    AuditKind,
    Branch,
    DiningTable,
    MenuItem,
    MovementReason,
    Order,
    OrderStatus,
    OrderType,
    Payment,
    PaymentMethod,
    StockMovement,
    User,
)
from app.services import orders as svc
from app.services import shifts
from app.services.errors import POSError
from app.services.inventory import on_hand
from app.services.loss import staff_risk
from app.services.reports import summarize
from app.timeutil import today
from tests.conftest import login


def _setup(session):
    branch = session.exec(select(Branch).order_by(Branch.id)).first()
    budi = session.exec(select(User).where(User.name.startswith("Budi"))).one()
    rina = session.exec(select(User).where(User.name.startswith("Rina"))).one()
    nasi = session.exec(select(MenuItem).where(MenuItem.name == "Nasi Goreng Spesial")).one()
    shift = shifts.open_shift(session, branch.id, budi, 100_000)
    return branch, budi, rina, nasi, shift


def _paid_order(session, branch, budi, nasi, shift, tip=0):
    order = svc.create_order(session, budi, branch.id, OrderType.takeaway)
    svc.add_item(session, order, nasi, qty=2)  # 90.000 + 10% = 99.000
    svc.take_payment(session, order, shift, budi, PaymentMethod.card, 40_000)
    svc.take_payment(session, order, shift, budi, PaymentMethod.cash, 59_000, tendered=100_000, tip=tip)
    return order


def _rice(session):
    from app.models import Ingredient

    return session.exec(select(Ingredient).where(Ingredient.name == "Rice")).one()


def test_refund_reverses_money_stock_and_reports(session):
    branch, budi, rina, nasi, shift = _setup(session)
    rice = _rice(session)
    start_rice = on_hand(session, branch.id, rice.id)[rice.id]
    order = _paid_order(session, branch, budi, nasi, shift, tip=5_000)
    assert on_hand(session, branch.id, rice.id)[rice.id] == start_rice - Decimal("0.4")
    before = summarize(session, [branch.id], today(), today())
    assert before.net_sales == 90_000 and before.cogs > 0

    svc.refund_order(session, order, shift, rina, "Cold food", food_wasted=True)
    session.refresh(order)
    assert order.status == OrderStatus.refunded and order.refund_reason == "Cold food"
    assert order.refunded_by == rina.id

    # Each payment reversed with its own method, tip included; the drawer expects less cash.
    refunds = session.exec(select(Payment).where(Payment.order_id == order.id, Payment.amount < 0)).all()
    assert sorted((p.method.value, p.amount, p.tip) for p in refunds) == [("card", -40_000, 0),
                                                                          ("cash", -59_000, -5_000)]
    assert shifts.expected_cash(session, shift) == 100_000
    assert shifts.totals_by_method(session, shift)["card"] == 0

    # Food was made and binned: stock stays used, but the cost is waste, not COGS.
    assert on_hand(session, branch.id, rice.id)[rice.id] == start_rice - Decimal("0.4")
    after = summarize(session, [branch.id], today(), today())
    assert after.net_sales == 0 and after.cogs == 0 and after.waste_cost == before.cogs
    assert (after.refunds, after.refund_value) == (1, 99_000)

    event = session.exec(select(AuditEvent).where(AuditEvent.kind == AuditKind.refund)).one()
    assert (event.user_id, event.staff_id, event.amount) == (rina.id, budi.id, 99_000)
    risk = staff_risk(session, [branch.id], today(), today())
    row = next(r for r in risk["staff"] if r.user.id == budi.id)
    assert (row.orders, row.refunds, row.refund_value) == (1, 1, 99_000)


def test_refund_of_unmade_food_returns_stock(session):
    branch, budi, rina, nasi, shift = _setup(session)
    rice = _rice(session)
    start_rice = on_hand(session, branch.id, rice.id)[rice.id]
    order = _paid_order(session, branch, budi, nasi, shift)
    svc.refund_order(session, order, shift, rina, "Charged the wrong table", food_wasted=False)
    assert on_hand(session, branch.id, rice.id)[rice.id] == start_rice
    assert not session.exec(select(StockMovement).where(StockMovement.reason == MovementReason.waste)).all()
    assert summarize(session, [branch.id], today(), today()).waste_cost == 0


def test_refund_rules(session):
    branch, budi, rina, nasi, shift = _setup(session)
    order = svc.create_order(session, budi, branch.id, OrderType.takeaway)
    svc.add_item(session, order, nasi)
    with pytest.raises(POSError, match="Only paid"):
        svc.refund_order(session, order, shift, rina, "x")
    svc.take_payment(session, order, shift, budi, PaymentMethod.cash, order.total)
    with pytest.raises(POSError, match="reason"):
        svc.refund_order(session, order, shift, rina, "  ")
    shifts.close_shift(session, shift, budi, 149_500)
    with pytest.raises(POSError, match="shift"):
        svc.refund_order(session, order, shift, rina, "x")
    shift2 = shifts.open_shift(session, branch.id, budi, 0)
    svc.refund_order(session, order, shift2, rina, "x")
    with pytest.raises(POSError, match="Only paid"):  # never twice
        svc.refund_order(session, order, shift2, rina, "x")


def test_refund_route_is_for_managers(client, session):
    branch, budi, rina, nasi, shift = _setup(session)
    order = _paid_order(session, branch, budi, nasi, shift)
    login(client, session, "Budi", "1111")
    assert "Refund this bill" not in client.get(f"/pos/orders/{order.id}/receipt").text
    assert client.post(f"/pos/orders/{order.id}/refund", data={"reason": "x"}, follow_redirects=False).status_code == 403
    client.post("/logout")
    login(client, session, "Rina", "2222")
    assert "Refund this bill" in client.get(f"/pos/orders/{order.id}/receipt").text
    r = client.post(f"/pos/orders/{order.id}/refund", data={"reason": "Wrong dish", "food_wasted": "on"})
    assert "REFUNDED" in r.text and "Wrong dish" in r.text
    session.refresh(order)
    assert order.status == OrderStatus.refunded
    assert client.get("/reports/loss").status_code == 200
    assert "Refund" in client.get("/reports/loss").text
    assert client.get("/reports").status_code == 200


def test_database_allows_one_open_bill_per_table(session):
    branch = session.exec(select(Branch).order_by(Branch.id)).first()
    table = session.exec(select(DiningTable)).first()
    session.add(Order(branch_id=branch.id, table_id=table.id))
    session.commit()
    session.add(Order(branch_id=branch.id, table_id=table.id))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()
    # closed bills don't count
    first = session.exec(select(Order).where(Order.table_id == table.id)).one()
    first.status = OrderStatus.void
    session.add(first)
    session.add(Order(branch_id=branch.id, table_id=table.id))
    session.commit()


def test_simultaneous_open_joins_the_bill_that_won(session):
    """Two tills tap the same table at once: both see no open bill, one insert wins, the other joins it."""
    from app.db import engine

    branch = session.exec(select(Branch).order_by(Branch.id)).first()
    table = session.exec(select(DiningTable)).first()
    budi = session.exec(select(User).where(User.name.startswith("Budi"))).one()
    real = svc.open_table_order
    calls = []

    def racing(s, table_id):
        calls.append(1)
        if len(calls) == 1:  # first check: the other till's insert lands right after it
            with Session(engine) as other:
                other.add(Order(branch_id=branch.id, table_id=table_id))
                other.commit()
            return None
        return real(s, table_id)

    svc.open_table_order = racing
    try:
        order = svc.create_order(session, budi, branch.id, OrderType.dine_in, table.id)
    finally:
        svc.open_table_order = real
    open_bills = session.exec(select(Order).where(Order.table_id == table.id, Order.status == OrderStatus.open)).all()
    assert [o.id for o in open_bills] == [order.id]
