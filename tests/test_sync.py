"""Branch server (node) <-> HQ sync. HQ is the app's normal database; the node is a second
in-memory database in the same process, talking to HQ through the real HTTP API."""
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, func, select

from app import sync
from app.db import make_engine
from app.main import app
from app.models import (
    Branch,
    Ingredient,
    MenuItem,
    Order,
    OrderItem,
    OrderStatus,
    OrderType,
    Payment,
    PaymentMethod,
    POStatus,
    PurchaseOrder,
    StockMovement,
    Supplier,
    SyncOutbox,
    TimeEntry,
    User,
)
from app.services import attendance, orders, shifts
from app.services import inventory as inv
from app.services.errors import POSError


class Outage:
    """Stands in for the HTTP client while the internet is down."""

    def post(self, *a, **k):
        raise httpx.ConnectError("Network is unreachable")

    get = post


class LostAck:
    """HQ receives and stores the push, but the reply never reaches the branch."""

    def __init__(self, real):
        self.real = real

    def post(self, *a, **k):
        self.real.post(*a, **k)
        raise httpx.ReadTimeout("timed out")

    def get(self, *a, **k):
        return self.real.get(*a, **k)


@pytest.fixture()
def hq_branch(session):
    return session.exec(select(Branch).order_by(Branch.id)).first()


@pytest.fixture()
def hq_http(session, hq_branch):
    token = sync.new_node_token(session, hq_branch)
    return TestClient(app, headers={"Authorization": f"Bearer {token}"})


@pytest.fixture()
def node(session, hq_http):
    engine = make_engine("sqlite:///:memory:")
    sync.set_role(engine, "node")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        result = sync.sync_once(s, hq_http)
        assert result["error"] == "" and result["pulled"]
        yield s
    sync._roles.pop(engine, None)


def _count(s, model, *where):
    return s.exec(select(func.count()).select_from(model).where(*where)).one()


def _sell(s, dish="Nasi Goreng Spesial", qty=1):
    cashier = s.exec(select(User).where(User.name.startswith("Budi"))).one()
    branch_id = sync.node_branch_id(s)
    shift = shifts.current_shift(s, branch_id) or shifts.open_shift(s, branch_id, cashier, 0)
    order = orders.create_order(s, cashier, branch_id, OrderType.takeaway)
    orders.add_item(s, order, s.exec(select(MenuItem).where(MenuItem.name == dish)).one(), qty=qty)
    orders.take_payment(s, order, shift, cashier, PaymentMethod.cash, orders.balance(s, order),
                        tendered=orders.balance(s, order))
    return order


def test_pull_copies_master_data_and_pins_the_branch(node, session, hq_branch):
    assert _count(node, MenuItem) == _count(session, MenuItem)
    assert _count(node, User) == _count(session, User)
    assert sync.node_branch_id(node) == node.exec(select(Branch.id).where(Branch.uuid == hq_branch.uuid)).one()
    # the HQ-side token hash never leaves HQ
    assert all(b.node_token_hash is None for b in node.exec(select(Branch)))


def test_sales_during_outage_sync_once_connection_returns(node, session, hq_http):
    # Internet goes down; the branch keeps selling.
    for _ in range(3):
        _sell(node)
    cook = node.exec(select(User).where(User.name == "Kitchen")).one()
    attendance.clock_in(node, cook, sync.node_branch_id(node))
    result = sync.sync_once(node, Outage())
    assert "ConnectError" in result["error"]
    assert _count(node, SyncOutbox) > 0
    assert _count(node, Order, Order.status == OrderStatus.paid) == 3
    hq_orders_before = _count(session, Order)

    # Back online.
    result = sync.sync_once(node, hq_http)
    assert result["error"] == "" and result["pushed"] > 0
    assert _count(node, SyncOutbox) == 0
    session.expire_all()
    assert _count(session, Order) == hq_orders_before + 3
    node_ids = {o.uuid for o in node.exec(select(Order))}
    hq_orders = session.exec(select(Order).where(Order.uuid.in_(node_ids))).all()
    assert all(o.status == OrderStatus.paid and o.total > 0 for o in hq_orders)
    assert _count(session, Payment, Payment.order_id.in_([o.id for o in hq_orders])) == 3
    # COGS snapshot and stock movements came along
    lines = session.exec(select(OrderItem).where(OrderItem.order_id.in_([o.id for o in hq_orders]))).all()
    assert all(line.unit_cost for line in lines)
    assert _count(session, StockMovement, StockMovement.order_id.in_([o.id for o in hq_orders])) > 0
    assert session.exec(select(TimeEntry).where(TimeEntry.uuid == node.exec(select(TimeEntry)).one().uuid)).one()


def test_lost_acknowledgement_never_duplicates(node, session, hq_http):
    _sell(node, qty=2)
    hq_before = _count(session, Order)
    sync.sync_once(node, LostAck(hq_http))  # HQ stored it, branch didn't hear back
    assert _count(node, SyncOutbox) > 0  # so the branch will send it again
    sync.sync_once(node, hq_http)
    sync.sync_once(node, hq_http)
    session.expire_all()
    assert _count(session, Order) == hq_before + 1
    hq_order = session.exec(select(Order).where(Order.uuid == node.exec(select(Order)).one().uuid)).one()
    assert _count(session, OrderItem, OrderItem.order_id == hq_order.id) == 1
    assert _count(session, Payment, Payment.order_id == hq_order.id) == 1


def test_updates_after_first_push_replace_not_duplicate(node, session, hq_http):
    cashier = node.exec(select(User).where(User.name.startswith("Budi"))).one()
    bid = sync.node_branch_id(node)
    order = orders.create_order(node, cashier, bid, OrderType.takeaway)
    item = node.exec(select(MenuItem).where(MenuItem.name == "Es Teh Manis")).one()
    line = orders.add_item(node, order, item)
    sync.sync_once(node, hq_http)
    orders.change_qty(node, order, line.id, +2)
    orders.add_item(node, order, node.exec(select(MenuItem).where(MenuItem.name == "Kopi Susu")).one())
    sync.sync_once(node, hq_http)
    session.expire_all()
    hq_order = session.exec(select(Order).where(Order.uuid == order.uuid)).one()
    hq_lines = session.exec(select(OrderItem).where(OrderItem.order_id == hq_order.id)).all()
    assert sorted((x.name, x.qty) for x in hq_lines) == [("Es Teh Manis", 3), ("Kopi Susu", 1)]
    assert hq_order.total == order.total

    # a line removed at the branch is removed at HQ
    orders.change_qty(node, order, line.id, -3)
    sync.sync_once(node, hq_http)
    session.expire_all()
    assert [x.name for x in session.exec(select(OrderItem).where(OrderItem.order_id == hq_order.id))] == ["Kopi Susu"]


def test_menu_changes_at_hq_reach_the_branch_and_branch_cannot_edit_them(node, session, hq_http):
    dish = session.exec(select(MenuItem).where(MenuItem.name == "Kopi Susu")).one()
    dish.price = 25000
    session.add(dish)
    session.commit()
    sync.sync_once(node, hq_http)
    local = node.exec(select(MenuItem).where(MenuItem.uuid == dish.uuid)).one()
    node.refresh(local)
    assert local.price == 25000

    local.price = 1
    node.add(local)
    with pytest.raises(sync.SyncReadOnly, match="managed on the HQ server"):
        node.commit()
    node.rollback()


def test_hq_cannot_edit_a_paired_branchs_transactions(node, session, hq_branch):
    owner = session.exec(select(User).where(User.name == "Owner")).one()
    with pytest.raises(sync.SyncReadOnly, match="own on-site server"):
        orders.create_order(session, owner, hq_branch.id, OrderType.takeaway)
    session.rollback()


def test_rejected_row_is_parked_and_does_not_block_the_queue(node, session, hq_http):
    _sell(node)
    # Corrupt one queued row: point it at a branch this node doesn't own.
    other = session.exec(select(Branch).where(Branch.id != sync.node_branch_id(node))).first()
    if other is None:
        other = Branch(name="Elsewhere")
        session.add(other)
        session.commit()
    sync.sync_once(node, Outage())
    bad = {"ids": [999999], "table": "order", "uuid": "f" * 32, "deleted": False,
           "row": {**sync.serialize(node, node.exec(select(Order)).first()), "uuid": "f" * 32, "branch_id": other.uuid}}
    r = hq_http.post("/api/sync/push", json={"changes": [bad]})
    assert r.status_code == 200 and "999999" in r.json()["rejected"]
    result = sync.sync_once(node, hq_http)  # the good rows still go through
    assert result["error"] == "" and _count(node, SyncOutbox) == 0


def test_bad_token_is_refused(client):
    r = TestClient(app, headers={"Authorization": "Bearer nope"}).get("/api/sync/pull")
    assert r.status_code == 401


def test_delivery_at_branch_updates_hq_ingredient_cost(node, session, hq_http):
    manager = node.exec(select(User).where(User.name.startswith("Rina"))).one()
    supplier = node.exec(select(Supplier)).first()
    chicken = node.exec(select(Ingredient).where(Ingredient.name == "Chicken")).one()
    po = inv.create_po(node, sync.node_branch_id(node), supplier.id, manager)
    inv.add_po_line(node, po, chicken.id, Decimal(2), 200000)
    inv.set_po_status(node, po, POStatus.received, manager)
    sync.sync_once(node, hq_http)
    session.expire_all()
    hq_chicken = session.exec(select(Ingredient).where(Ingredient.uuid == chicken.uuid)).one()
    assert hq_chicken.last_cost == Decimal("100000")
    assert hq_chicken.unit_cost == chicken.unit_cost
    assert session.exec(select(PurchaseOrder).where(PurchaseOrder.uuid == po.uuid)).one().status == POStatus.received


def test_sync_pages_render(client, session, node):
    from tests.conftest import login

    login(client, session, "Owner", "1234")
    page = client.get("/sync").text
    assert "Paired" in page and "New token" in page
    assert client.get("/offline").status_code == 200
    assert "serviceWorker" not in client.get("/sw.js").text and client.get("/sw.js").status_code == 200


def test_branch_server_refuses_other_branches(node, session, hq_http):
    session.add(Branch(name="Kemang"))
    session.commit()
    sync.sync_once(node, hq_http)
    cashier = node.exec(select(User).where(User.name.startswith("Budi"))).one()
    other = node.exec(select(Branch).where(Branch.name == "Kemang")).one()
    with pytest.raises(POSError, match="own branch"):
        orders.create_order(node, cashier, other.id, OrderType.takeaway)


def test_campaigns_reach_the_branch_with_their_menu_scope_translated(node, session, hq_http):
    from app.models import Campaign, Category, RewardKind

    # Make HQ and branch ids differ: the branch database holds a row HQ doesn't have.
    node.info["sync"] = True
    node.add(Category(name="Local only"))
    node.commit()
    node.info.pop("sync")
    snacks = Category(name="Snacks")
    session.add(snacks)
    session.commit()
    chips = MenuItem(name="Keripik", category_id=snacks.id, price=12000)
    session.add(chips)
    session.commit()
    session.add(Campaign(name="Snack 50%", reward=RewardKind.percent_off, value=50, category_ids=str(snacks.id)))
    session.commit()
    assert sync.sync_once(node, hq_http)["error"] == ""

    node_snacks = node.exec(select(Category).where(Category.uuid == snacks.uuid)).one()
    node_campaign = node.exec(select(Campaign)).one()
    assert node_snacks.id != snacks.id and node_campaign.category_ids == str(node_snacks.id)
    order = _sell(node, dish="Keripik")
    assert order.promo_discount == 6000
    assert sync.sync_once(node, hq_http)["error"] == ""
    session.expire_all()
    assert session.exec(select(Order).where(Order.uuid == order.uuid)).one().promo_discount == 6000


def test_branch_server_queues_online_refund_offline_and_hq_sees_it(node, session, hq_http):
    from app import payments
    from app.models import PaymentIntent, ProviderRefund
    from app.services import guest, refunds

    class Gateway:
        name, test_mode, calls = "mock", True, []

        def refund(self, intent, key, amount, reason):
            self.calls.append(key)
            if len(self.calls) == 1:
                raise httpx.ConnectError("Network is unreachable")
            return payments.Refunded("succeeded", "rf-1")

    gateway = Gateway()
    payments.set_provider(gateway)
    try:
        cashier = node.exec(select(User).where(User.name.startswith("Budi"))).one()
        manager = node.exec(select(User).where(User.name.startswith("Rina"))).one()
        branch_id = sync.node_branch_id(node)
        shift = shifts.open_shift(node, branch_id, cashier, 0)
        order = orders.create_order(node, cashier, branch_id, OrderType.takeaway)
        orders.add_item(node, order, node.exec(select(MenuItem).where(MenuItem.name == "Kopi Susu")).one())
        intent = PaymentIntent(order_id=order.id, provider="mock", reference=f"TS-{order.id}-n1",
                               amount=orders.balance(node, order))
        node.add(intent)
        node.commit()
        guest.mark_paid(node, intent)
        orders.refund_order(node, order, shift, manager, "Spilled")
        [r] = refunds.send_for_order(node, order)  # internet is down
        assert r.status == "queued"
        assert refunds.send_queued(node) == 1  # back online
        assert r.status == "succeeded" and gateway.calls[0] == gateway.calls[1]
        assert sync.sync_once(node, hq_http)["error"] == ""
        session.expire_all()
        at_hq = session.exec(select(ProviderRefund).where(ProviderRefund.uuid == r.uuid)).one()
        assert at_hq.status == "succeeded" and at_hq.amount == intent.amount
        assert refunds.send_queued(session) == 0  # HQ never sends a branch server's refunds
    finally:
        payments.set_provider(None)
