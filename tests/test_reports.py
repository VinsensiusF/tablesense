from datetime import date, time, timedelta
from decimal import Decimal

from sqlmodel import select

from app.models import Branch, Expense, ExpenseCategory, MenuItem, Shift, User
from app.services import attendance as att
from app.services import orders as svc
from app.services import reports as rep
from app.services.charts import column_chart
from app.timeutil import local_to_utc, today
from tests.conftest import login
from tests.test_attendance import _fresh


def _sell(session, branch, user, names, guests=2):
    shift = session.exec(select(Shift).where(Shift.branch_id == branch.id, Shift.closed_at.is_(None))).first()
    if not shift:
        shift = Shift(branch_id=branch.id, opened_by=user.id)
        session.add(shift)
        session.commit()
    from app.models import OrderType
    order = svc.create_order(session, user, branch.id, OrderType.takeaway, guests=guests)
    for n in names:
        svc.add_item(session, order, session.exec(select(MenuItem).where(MenuItem.name == n)).one())
    svc.take_payment(session, order, shift, user, svc.PaymentMethod.cash, order.total)
    return order


def test_summary_sales_cogs_labor_expenses_and_profit(session):
    _fresh(session)
    branch = session.exec(select(Branch)).first()
    owner = session.exec(select(User).where(User.name == "Owner")).one()
    budi = session.exec(select(User).where(User.name.startswith("Budi"))).one()
    budi.hourly_rate = 20000
    d = today()

    _sell(session, branch, owner, ["Es Teh Manis", "Es Teh Manis"])  # 20.000 net, recipe cost 2 x 620
    _sell(session, branch, owner, ["Air Mineral"])  # 8.000 net, no recipe
    att.clock_in(session, budi, branch.id, at=local_to_utc(d, time(0, 1)))
    att.clock_out(session, budi, at=local_to_utc(d, time(0, 1)) + timedelta(hours=2))  # 2h x 20.000
    session.add(Expense(branch_id=branch.id, day=d, category=ExpenseCategory.utilities, amount=5000))
    session.commit()

    s = rep.summarize(session, [branch.id], d, d)
    assert (s.orders, s.net_sales, s.tax, s.gross_takings) == (2, 28_000, 2_800, 30_800)
    assert s.cogs == 1_240
    assert s.labor_cost == 40_000 and s.labor_minutes == 120
    assert s.expenses == 5_000
    assert s.operating_profit == 28_000 - 1_240 - 40_000 - 5_000
    assert round(s.food_cost_pct, 2) == round(1_240 / 28_000 * 100, 2)
    assert round(s.prime_cost_pct, 2) == round(41_240 / 28_000 * 100, 2)
    assert s.avg_ticket == 14_000
    assert s.sales_per_labor_hour == 14_000
    assert round(s.recipe_coverage) == round(20_000 / 28_000 * 100)
    assert s.top_items[0] == {"name": "Es Teh Manis", "qty": 2, "revenue": 20_000}
    assert s.by_method == {"cash": 30_800}


def test_previous_period_and_change():
    assert rep.previous_period(date(2026, 11, 8), date(2026, 11, 14)) == (date(2026, 11, 1), date(2026, 11, 7))
    assert rep.change_pct(110, 100) == 10
    assert rep.change_pct(5, 0) is None


def test_resolve_period_month_boundaries():
    s, e, p = rep.resolve_period("last_month")
    assert s.day == 1 and (e + timedelta(days=1)).day == 1 and p == "last_month"
    s, e, p = rep.resolve_period("custom", "2026-11-10", "2026-11-01")
    assert (s, e) == (date(2026, 11, 1), date(2026, 11, 10))
    assert rep.resolve_period("bogus")[2] == "7d"


def test_manager_only_sees_own_branch_owner_sees_all(client, session):
    login(client, session, "Owner", "1234")
    client.post("/admin/branches", data={"name": "Kemang"})
    kemang = session.exec(select(Branch).where(Branch.name == "Kemang")).one()
    owner = session.exec(select(User).where(User.name == "Owner")).one()
    _sell(session, kemang, owner, ["Kopi Susu"])

    r = client.get("/reports/branches?period=today")
    assert "Kemang" in r.text and "Main Branch" in r.text
    assert "Kopi Susu" in client.get(f"/reports?period=today&branch={kemang.id}").text

    client.post("/logout")
    login(client, session, "Rina", "2222")  # manager of Main Branch
    r = client.get(f"/reports?period=today&branch={kemang.id}")
    assert "Kopi Susu" not in r.text  # scope forced to own branch
    assert "Kemang" not in client.get("/reports/branches").text
    client.post("/logout")
    login(client, session, "Budi", "1111")
    assert client.get("/reports").status_code == 403


def test_expenses_crud_and_csv(client, session):
    login(client, session, "Owner", "1234")
    branch = session.exec(select(Branch)).first()
    client.post("/reports/expenses", data={"branch_id": branch.id, "day": str(today()), "category": "rent",
                                           "amount": "15.000.000", "note": "Dec rent"})
    e = session.exec(select(Expense)).one()
    assert e.amount == 15_000_000
    csv_text = client.get("/reports/pnl.csv?period=month").text
    assert "Expense: rent,15.000.000" in csv_text and "Operating profit" in csv_text
    client.post(f"/reports/expenses/{e.id}/delete")
    assert session.exec(select(Expense)).first() is None
    r = client.post("/reports/expenses", data={"branch_id": branch.id, "day": str(today()), "category": "rent",
                                               "amount": "-5"})
    assert "greater than zero" in r.text


def test_report_pages_render_including_empty_periods(client, session):
    login(client, session, "Owner", "1234")
    for path in ["/reports", "/reports?period=today", "/reports?period=last_month", "/reports/branches",
                 "/reports/expenses", "/reports?period=custom&start=2020-01-01&end=2020-01-07"]:
        assert client.get(path).status_code == 200, path


def test_column_chart_geometry():
    c = column_chart([("a", 100, "A"), ("b", 300, "B"), ("c", 0, "C")], money_values=False)
    heights = [b.h for b in c["bars"]]
    assert heights[1] > heights[0] > heights[2] == 0
    assert all(b.w <= 24 for b in c["bars"])
    assert column_chart([("a", 0, "A")])["empty"]
