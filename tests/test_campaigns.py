from datetime import date, datetime, time, timedelta, timezone

import pytest
from sqlmodel import select

from app.models import (
    AuditEvent,
    AuditKind,
    Branch,
    Campaign,
    Category,
    DiningTable,
    MenuItem,
    OrderType,
    PaymentMethod,
    RewardKind,
    User,
)
from app.services import campaigns, loss, orders, shifts
from app.services.errors import POSError
from app.timeutil import today, tz
from tests.conftest import login

ALL_DAY = dict(days="0123456")  # no time window: always on


def _get(session, model, **kw):
    q = select(model)
    for k, v in kw.items():
        q = q.where(getattr(model, k) == v)
    return session.exec(q).one()


@pytest.fixture()
def ctx(session):
    branch = session.exec(select(Branch)).first()
    budi = session.exec(select(User).where(User.name.startswith("Budi"))).one()
    item = lambda name: _get(session, MenuItem, name=name)  # noqa: E731

    def bill(*names, kind=OrderType.takeaway):
        o = orders.create_order(session, budi, branch.id, kind)
        for n in names:
            orders.add_item(session, o, item(n))
        session.refresh(o)
        return o

    def add(**kw):
        c = Campaign(**{**ALL_DAY, **kw})
        session.add(c)
        session.commit()
        return c

    return branch, budi, item, bill, add


# ------------------------------------------------------------------ reward maths (pure)


def test_reward_maths():
    pct = Campaign(name="x", reward=RewardKind.percent_off, value=20)
    assert campaigns.reward(pct, [10000, 20000], bill_wide=True) == 6000
    capped = Campaign(name="x", reward=RewardKind.percent_off, value=50, max_discount=5000)
    assert campaigns.reward(capped, [40000], bill_wide=True) == 5000
    off = Campaign(name="x", reward=RewardKind.amount_off, value=3000)
    assert campaigns.reward(off, [10000, 10000], bill_wide=False) == 6000  # per item when scoped
    assert campaigns.reward(off, [10000, 10000], bill_wide=True) == 3000  # once on a whole-menu bill
    fixed = Campaign(name="x", reward=RewardKind.fixed_price, value=8000)
    assert campaigns.reward(fixed, [10000, 15000, 5000], bill_wide=False) == 2000 + 7000  # never raises a price
    bogo = Campaign(name="x", reward=RewardKind.buy_x_get_y, buy_qty=1, get_qty=1, value=100)
    assert campaigns.reward(bogo, [10000, 22000, 15000], bill_wide=False) == 15000  # 22k+15k pair: cheaper free
    b2g1_half = Campaign(name="x", reward=RewardKind.buy_x_get_y, buy_qty=2, get_qty=1, value=50)
    assert campaigns.reward(b2g1_half, [30000, 20000, 10000, 5000], bill_wide=False) == 5000
    bundle = Campaign(name="x", reward=RewardKind.bundle, buy_qty=2, value=55000)
    assert campaigns.reward(bundle, [45000, 22000, 10000], bill_wide=False) == 12000  # 45k+22k for 55k
    assert campaigns.reward(bundle, [20000, 20000], bill_wide=False) == 0  # bundle dearer than à la carte


def test_time_windows_including_past_midnight():
    zone = tz()
    mon = datetime(2026, 11, 30, tzinfo=zone)  # a Monday
    hh = Campaign(name="x", days="01234", start_time=time(15), end_time=time(18))
    assert campaigns.in_window(hh, mon.replace(hour=16))
    assert not campaigns.in_window(hh, mon.replace(hour=18))
    assert not campaigns.in_window(hh, (mon + timedelta(days=5)).replace(hour=16))  # Saturday
    late = Campaign(name="x", days="4", start_time=time(22), end_time=time(2))  # Friday night
    fri = mon + timedelta(days=4)
    assert campaigns.in_window(late, fri.replace(hour=23))
    assert campaigns.in_window(late, (fri + timedelta(days=1)).replace(hour=1))  # Saturday 01:00 still counts
    assert not campaigns.in_window(late, mon.replace(hour=1))
    dated = Campaign(name="x", days="0123456", starts_on=date(2026, 12, 1), ends_on=date(2026, 12, 31))
    assert not campaigns.in_window(dated, mon.replace(hour=12))
    assert campaigns.in_window(dated, (mon + timedelta(days=1)).replace(hour=12))


# ------------------------------------------------------------------ on real bills


def test_scoped_campaign_applies_to_matching_items_and_order_type(session, ctx):
    branch, budi, item, bill, add = ctx
    drinks = _get(session, Category, name="Drinks")
    add(name="Drinks 20%", reward=RewardKind.percent_off, value=20, category_ids=str(drinks.id),
        order_types="dine_in")
    o = bill("Kopi Susu", "Nasi Goreng Spesial")  # takeaway: not eligible
    assert o.promo_discount == 0
    t = session.exec(select(DiningTable)).first()
    dine = orders.create_order(session, budi, branch.id, OrderType.dine_in, t.id)
    orders.add_item(session, dine, item("Kopi Susu"))
    orders.add_item(session, dine, item("Nasi Goreng Spesial"))
    assert dine.promo_discount == 22000 * 20 // 100
    assert campaigns.detail(dine)[0]["name"] == "Drinks 20%"
    assert dine.subtotal == 22000 + 45000 - 4400


def test_happy_hour_follows_when_the_dish_was_ordered(session, ctx):
    branch, budi, item, bill, add = ctx
    now = datetime.now(tz())
    start = (now - timedelta(hours=1)).time().replace(second=0, microsecond=0)
    end = (now + timedelta(hours=1)).time().replace(second=0, microsecond=0)
    add(name="HH", reward=RewardKind.percent_off, value=50, start_time=start, end_time=end)
    o = bill("Es Teh Manis")
    assert o.promo_discount == 5000
    # A dish rung up before the happy hour started doesn't get it, even on the same bill.
    line = orders.add_item(session, o, item("Es Jeruk"))
    line.added_at = datetime.now(timezone.utc) - timedelta(hours=3)
    session.add(line)
    orders.recalc(session, o)
    session.commit()
    assert o.promo_discount == 5000


def test_non_stackable_campaigns_give_the_best_one_and_stackables_add(session, ctx):
    *_, bill, add = ctx
    add(name="10%", reward=RewardKind.percent_off, value=10)
    add(name="Rp 8.000 off", reward=RewardKind.amount_off, value=8000)
    o = bill("Nasi Goreng Spesial", "Kopi Susu")  # 67k: 10% = 6.7k < 8k
    assert [d["name"] for d in campaigns.detail(o)] == ["Rp 8.000 off"]
    add(name="Kopi set price", reward=RewardKind.fixed_price, value=15000,
        item_ids=str(_get(session, MenuItem, name="Kopi Susu").id), stackable=True)
    orders.recalc(session, o)
    session.commit()
    assert o.promo_discount == 8000 + 7000


def test_paid_bills_keep_their_promotion(session, ctx):
    branch, budi, item, bill, add = ctx
    c = add(name="10%", reward=RewardKind.percent_off, value=10)
    shift = shifts.open_shift(session, branch.id, budi, 0)
    o = bill("Nasi Goreng Spesial")
    orders.take_payment(session, o, shift, budi, PaymentMethod.card, o.total)
    c.active = False
    session.add(c)
    orders.recalc(session, o)
    session.commit()
    assert o.promo_discount == 4500 and campaigns.uses(session, c) == 1


def test_promo_codes_validation_limits_and_audit(session, ctx):
    branch, budi, item, bill, add = ctx
    code = add(name="Welcome", code="WELCOME10", reward=RewardKind.percent_off, value=10, min_spend=50000,
               max_uses=1)
    add(name="Old", code="OLD", reward=RewardKind.percent_off, value=10, ends_on=today() - timedelta(days=1))
    small = bill("Kopi Susu")
    with pytest.raises(POSError, match="minimum spend"):
        campaigns.apply_code(session, small, "welcome10")
    with pytest.raises(POSError, match="expired"):
        campaigns.apply_code(session, small, "old")
    with pytest.raises(POSError, match="doesn't exist"):
        campaigns.apply_code(session, small, "nope")
    assert small.promo_discount == 0  # a code isn't applied automatically without being typed

    o = bill("Nasi Goreng Spesial", "Kopi Susu")
    campaigns.apply_code(session, o, " welcome10 ", budi)
    assert o.promo_codes == "WELCOME10" and o.promo_discount == 6700
    e = session.exec(select(AuditEvent)).one()
    assert e.kind == AuditKind.discount and e.note == "Code WELCOME10" and e.amount == 6700

    other = bill("Nasi Goreng Spesial", "Kopi Susu")
    with pytest.raises(POSError, match="used up"):
        campaigns.apply_code(session, other, "WELCOME10")
    campaigns.remove_code(session, o, "WELCOME10")
    assert o.promo_discount == 0 and campaigns.uses(session, code) == 0
    campaigns.apply_code(session, other, "WELCOME10")  # freed up again
    # The bill dropping under the minimum spend drops the discount, too.
    kopi = next(line for line in orders.lines(session, other) if line.name == "Kopi Susu")
    nasi = next(line for line in orders.lines(session, other) if line.name != "Kopi Susu")
    orders.change_qty(session, other, nasi.id, -1)
    assert other.promo_discount == 0 and kopi


def test_typed_codes_count_in_loss_prevention_but_automatic_campaigns_dont(session, ctx):
    branch, budi, item, bill, add = ctx
    add(name="Auto 10%", reward=RewardKind.percent_off, value=10, stackable=True)
    add(name="Code", code="STAFF", reward=RewardKind.amount_off, value=5000, stackable=True)
    shift = shifts.open_shift(session, branch.id, budi, 0)
    o = bill("Nasi Goreng Spesial")
    campaigns.apply_code(session, o, "STAFF", budi)
    orders.take_payment(session, o, shift, budi, PaymentMethod.card, o.total)
    assert o.promo_discount == 4500 + 5000
    r = next(r for r in loss.staff_risk(session, [branch.id], today(), today())["staff"] if r.user.id == budi.id)
    assert r.discounts == 1 and r.discount_value == 5000
    rows = campaigns.report(session, [branch.id], today(), today())
    assert {x["name"]: x["discount"] for x in rows} == {"Auto 10%": 4500, "Code": 5000}


# ------------------------------------------------------------------ pages


def test_campaign_admin_and_code_entry_pages(client, session, ctx):
    branch, budi, item, bill, add = ctx
    login(client, session, "Owner", "1234")
    for preset in campaigns.PRESETS:
        assert client.get(f"/admin/campaigns?preset={preset}").status_code == 200
    r = client.post("/admin/campaigns", data={
        "name": "Weekend dessert", "reward": "buy_x_get_y", "value": "100", "buy_qty": "1", "get_qty": "1",
        "days": ["5", "6"], "category_ids": [str(_get(session, Category, name="Desserts").id)], "active": "on",
        "code": "",
    }, follow_redirects=False)
    assert r.status_code == 303
    c = _get(session, Campaign, name="Weekend dessert")
    assert c.days == "56" and c.reward == RewardKind.buy_x_get_y and c.active
    page = client.get("/admin/campaigns").text
    assert "Weekend dessert" in page and "buy 1 get 1 free" in page
    bad = client.post("/admin/campaigns", data={"name": "Bad", "reward": "percent_off", "value": "150",
                                                "days": ["0"]}, follow_redirects=True)
    assert "between 1 and 100" in bad.text

    add(name="Lunch code", code="LUNCH", reward=RewardKind.amount_off, value=10000)
    o = bill("Nasi Goreng Spesial")
    assert "Promo code" in client.get(f"/pos/orders/{o.id}").text
    t = client.post(f"/pos/orders/{o.id}/code", data={"code": "lunch"}).text
    assert "Lunch code" in t and "10.000" in t
    assert "That code doesn" in client.post(f"/pos/orders/{o.id}/code", data={"code": "zzz"}).text
