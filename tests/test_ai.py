from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace as NS

import pytest
from sqlmodel import select

from app.models import AIBriefing, AIUsage, Branch, Ingredient, MenuItem, PurchaseOrder, Shift, User
from app.services import ai, forecast
from app.services import orders as svc
from app.timeutil import today
from tests.conftest import login


class FakeClient:
    """Scripted stand-in for anthropic.Anthropic: returns queued responses, records requests."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []
        self.messages = self

    def create(self, **kwargs):
        self.requests.append(kwargs)
        return self.responses.pop(0)


def _resp(stop, *blocks):
    return NS(stop_reason=stop, content=list(blocks), usage=NS(input_tokens=1000, output_tokens=200))


def text(t):
    return NS(type="text", text=t)


def tool_use(name, args, id_="tu_1"):
    return NS(type="tool_use", name=name, input=args, id=id_)


@pytest.fixture(autouse=True)
def reset_client():
    yield
    ai.set_client(None)


def _sell(session, names, branch=None):
    branch = branch or session.exec(select(Branch)).first()
    owner = session.exec(select(User).where(User.name == "Owner")).one()
    shift = session.exec(select(Shift).where(Shift.closed_at.is_(None), Shift.branch_id == branch.id)).first()
    if not shift:
        shift = Shift(branch_id=branch.id, opened_by=owner.id)
        session.add(shift)
        session.commit()
    order = svc.create_order(session, owner, branch.id, svc.OrderType.takeaway)
    for n in names:
        svc.add_item(session, order, session.exec(select(MenuItem).where(MenuItem.name == n)).one())
    svc.take_payment(session, order, shift, owner, svc.PaymentMethod.card, order.total)
    return order


def test_assistant_runs_tools_and_answers_from_real_numbers(client, session):
    _sell(session, ["Kopi Susu", "Kopi Susu"])
    d = str(today())
    fake = FakeClient([
        _resp("tool_use", text("Let me check."), tool_use("get_sales_summary",
                                                          {"start_date": d, "end_date": d, "branch": "all"})),
        _resp("end_turn", text("Today you sold Rp 44.000 net from 1 order.")),
    ])
    ai.set_client(fake)
    login(client, session, "Owner", "1234")
    r = client.post("/ai/ask", data={"question": "How are sales today?"}, headers={"HX-Request": "true"})
    assert "Rp 44.000 net" in r.text and "How are sales today?" in r.text

    # the tool result sent back to the model carries the real summary
    tool_result = fake.requests[1]["messages"][-1]["content"][0]
    assert tool_result["type"] == "tool_result" and '"net_sales": "Rp 44.000"' in tool_result["content"]
    assert fake.requests[0]["model"] == "claude-haiku-5-5"
    assert all(t["strict"] and not t["input_schema"]["additionalProperties"] for t in fake.requests[0]["tools"])
    assert session.exec(select(AIUsage)).all()[0].input_tokens == 1000


def test_tool_errors_are_returned_to_the_model_not_raised(session):
    owner = session.exec(select(User).where(User.name == "Owner")).one()
    fake = FakeClient([
        _resp("tool_use", tool_use("get_stock", {"branch": "Atlantis"})),
        _resp("end_turn", text("There is no branch called Atlantis.")),
    ])
    ai.set_client(fake)
    out = ai.ask(session, owner, "Stock in Atlantis?")
    err = fake.requests[1]["messages"][-1]["content"][0]
    assert err["is_error"] and "Unknown branch" in err["content"]
    assert out["tools"] == ["get_stock"] and "Atlantis" in out["answer"]


def test_manager_tools_are_scoped_to_their_branch(client, session):
    login(client, session, "Owner", "1234")
    client.post("/admin/branches", data={"name": "Kemang"})
    rina = session.exec(select(User).where(User.name.startswith("Rina"))).one()
    with pytest.raises(ValueError):
        ai.run_tool(session, rina, "get_stock", {"branch": "Kemang"})
    assert ai.run_tool(session, rina, "get_stock", {"branch": "all"})["branch"] == "Main Branch"


def test_follow_up_questions_send_history_and_refusal_is_handled(session):
    owner = session.exec(select(User).where(User.name == "Owner")).one()
    fake = FakeClient([_resp("end_turn", text("First answer.")), _resp("refusal")])
    ai.set_client(fake)
    ai.ask(session, owner, "First question")
    out = ai.ask(session, owner, "Second question")
    roles = [m["role"] for m in fake.requests[1]["messages"]]
    assert roles == ["user", "assistant", "user"]
    assert out["answer"].startswith("Sorry")


def test_briefing_is_generated_once_per_day_and_cached(client, session):
    _sell(session, ["Nasi Goreng Spesial"])
    fake = FakeClient([_resp("end_turn", text("Solid day: Rp 45.000 net."))])
    ai.set_client(fake)
    login(client, session, "Owner", "1234")
    d = str(today())
    assert "Solid day" in client.get(f"/ai/briefing?day={d}").text
    assert "Solid day" in client.get(f"/ai/briefing?day={d}").text  # cached: no second API call
    assert len(fake.requests) == 1 and len(session.exec(select(AIBriefing)).all()) == 1
    facts = fake.requests[0]["messages"][0]["content"]
    assert "Nasi Goreng Spesial x1" in facts and "low_stock" in facts


def test_pages_explain_setup_without_api_key(client, session, monkeypatch):
    monkeypatch.setattr(ai.settings, "anthropic_api_key", "")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    login(client, session, "Owner", "1234")
    assert "TS_ANTHROPIC_API_KEY" in client.get("/ai").text
    assert "TS_ANTHROPIC_API_KEY" in client.get("/ai/briefing").text
    for path in ["/ai/forecast", "/ai/forecast?days=7", "/ai/menu"]:  # local features work without a key
        assert client.get(path).status_code == 200, path
    login(client, session, "Budi", "1111")
    assert client.get("/ai").status_code == 403


def test_forecast_uses_same_weekday_history(session):
    from app.models import Order
    branch = session.exec(select(Branch)).first()
    target = today() + timedelta(days=1)
    for weeks_back, n in ((1, 4), (2, 2)):  # 4 and 2 portions on the same weekday -> forecast 3
        o = _sell(session, ["Es Jeruk"] * n)
        when = target - timedelta(weeks=weeks_back)
        from app.timeutil import local_to_utc
        from datetime import time
        o.closed_at = local_to_utc(when, time(12))
        session.add(o)
    session.commit()
    rows = {r["item"].name: r for r in forecast.demand_forecast(session, [branch.id], target)}
    assert rows["Es Jeruk"]["forecast"] == 3.0
    assert rows["Es Jeruk"]["weeks_of_data"] == 2


def test_ingredient_needs_and_create_purchase_orders(client, session):
    branch = session.exec(select(Branch)).first()
    from app.timeutil import local_to_utc
    from datetime import time
    # Heavy Ayam Bakar history on the coming weekdays so chicken runs short (8 kg on hand, 0.25 kg each)
    for offset in range(3):
        o = _sell(session, ["Ayam Bakar Madu"] * 20)
        o.closed_at = local_to_utc(today() + timedelta(days=offset) - timedelta(weeks=1), time(19))
        session.add(o)
    session.commit()
    needs = {n["ingredient"].name: n for n in forecast.ingredient_needs(session, branch.id, today(), 3)}
    chicken = needs["Chicken"]
    assert chicken["needed"] == Decimal("15.00")  # 60 portions x 0.25 kg
    assert chicken["suggested"] >= chicken["needed"] + Decimal(3) - chicken["on_hand"]

    login(client, session, "Rina", "2222")
    client.post("/ai/forecast/purchase-orders", data={"days": 3})
    pos = session.exec(select(PurchaseOrder)).all()
    assert len(pos) == 1 and pos[0].note.startswith("Suggested")


def test_menu_engineering_classes(session):
    branch = session.exec(select(Branch)).first()
    # Popular + cheap to make (Es Teh, ~94% margin) vs. rarely sold
    _sell(session, ["Es Teh Manis"] * 30 + ["Ayam Bakar Madu"] * 25 + ["Kopi Susu"])
    me = forecast.menu_engineering(session, [branch.id], today(), today())
    cls = {r["item"].name: r["class"] for r in me["rows"]}
    assert cls["Ayam Bakar Madu"] == "star"  # popular and high profit per plate
    assert cls["Es Teh Manis"] == "plowhorse"  # popular, low profit per plate in absolute terms
    assert cls["Kopi Susu"] in {"puzzle", "dog"}
    assert cls["Air Mineral"] is None  # no recipe -> not classified
