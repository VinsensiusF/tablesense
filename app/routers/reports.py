"""Owner dashboard: financial summary, P&L, branch KPIs and expenses."""
import csv
import io
from datetime import date

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, StreamingResponse
from sqlmodel import Session, select

from ..db import get_session
from ..deps import MANAGERS, require_roles
from ..models import Branch, Expense, ExpenseCategory, User
from ..money import MoneyError, format_money, to_minor
from ..services import campaigns, costing, loss
from ..services import reports as rep
from ..services.charts import column_chart
from ..timeutil import today
from ..web import back_to, flash, templates

router = APIRouter(prefix="/reports")
managers = require_roles(*MANAGERS)


def _branches(session: Session, user: User) -> list[Branch]:
    q = select(Branch).where(Branch.active).order_by(Branch.id)
    branches = list(session.exec(q))
    return [b for b in branches if b.id == user.branch_id] if user.branch_id else branches


def _scope(session: Session, user: User, branch: str | None) -> tuple[list[Branch], str]:
    """Owner (no home branch) may view 'all' or any branch; others only their own."""
    allowed = _branches(session, user)
    if not allowed:
        raise HTTPException(status_code=404, detail="No branch")
    if user.branch_id:
        return allowed, str(allowed[0].id)
    if branch and branch != "all":
        chosen = [b for b in allowed if str(b.id) == branch]
        if chosen:
            return chosen, branch
    return allowed, "all"


def _ctx(request, session, user, period, start, end, branch):
    d_start, d_end, period = rep.resolve_period(period or "7d", start, end)
    scope, branch_key = _scope(session, user, branch)
    ids = [b.id for b in scope]
    s = rep.summarize(session, ids, d_start, d_end)
    prev = rep.summarize(session, ids, *rep.previous_period(d_start, d_end), top_n=0)
    return {"user": user, "s": s, "prev": prev, "period": period, "periods": rep.PERIODS, "branch_key": branch_key,
            "branches_all": _branches(session, user), "scope": scope, "change": rep.change_pct,
            "range_text": rep.as_of_note(s)}


@router.get("")
def dashboard(request: Request, period: str | None = None, start: str | None = None, end: str | None = None,
              branch: str | None = None, user: User = Depends(managers), session: Session = Depends(get_session)):
    ctx = _ctx(request, session, user, period, start, end, branch)
    s = ctx["s"]
    daily = [(d.strftime("%d") if s.days > 14 else d.strftime("%a %d"), v, d.strftime("%a %d %b"))
             for d, v in s.by_day.items()]
    ctx["daily_chart"] = column_chart(daily, label_every=max(1, s.days // 10))
    open_hours = [h for h, v in s.by_hour.items() if v] or list(range(10, 22))
    hours = range(min(open_hours), max(open_hours) + 1)
    ctx["hourly_chart"] = column_chart([(f"{h:02d}", s.by_hour[h], f"{h:02d}:00–{h:02d}:59") for h in hours],
                                       label_every=2 if len(hours) > 12 else 1)
    ctx["margin_alerts"] = costing.margin_alerts(session)
    return templates.TemplateResponse(request, "reports/dashboard.html", ctx)


@router.get("/branches")
def branches(request: Request, period: str | None = None, start: str | None = None, end: str | None = None,
             user: User = Depends(managers), session: Session = Depends(get_session)):
    d_start, d_end, period = rep.resolve_period(period or "30d", start, end)
    scope = _branches(session, user)
    rows = rep.branch_rows(session, scope, d_start, d_end)
    total = rep.summarize(session, [b.id for b in scope], d_start, d_end, top_n=0)
    return templates.TemplateResponse(request, "reports/branches.html", {
        "user": user, "rows": rows, "total": total, "period": period, "periods": rep.PERIODS,
        "range_text": rep.as_of_note(total), "start": d_start, "end": d_end,
    })


@router.get("/pnl.csv")
def pnl_csv(period: str | None = None, start: str | None = None, end: str | None = None, branch: str | None = None,
            user: User = Depends(managers), session: Session = Depends(get_session)):
    d_start, d_end, _ = rep.resolve_period(period or "7d", start, end)
    scope, key = _scope(session, user, branch)
    s = rep.summarize(session, [b.id for b in scope], d_start, d_end)
    m = lambda v: format_money(v, False)  # noqa: E731
    pct = lambda v: "" if v is None else f"{v:.1f}"  # noqa: E731
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["TableSense P&L", ", ".join(b.name for b in scope), str(d_start), str(d_end)])
    w.writerow([])
    for label, value in [
        ("Net sales", m(s.net_sales)), ("Cost of goods sold (recipes)", m(s.cogs)), ("Gross profit", m(s.gross_profit)),
        ("Waste", m(s.waste_cost)), ("Labor", m(s.labor_cost)),
        *[(f"Expense: {k}", m(v)) for k, v in s.expenses_by_category.items()],
        ("Operating profit", m(s.operating_profit)), ("", ""),
        ("Orders", s.orders), ("Covers", s.covers), ("Average ticket", m(round(s.avg_ticket or 0))),
        ("Food cost %", pct(s.food_cost_pct)), ("Labor cost %", pct(s.labor_cost_pct)),
        ("Prime cost %", pct(s.prime_cost_pct)), ("Operating margin %", pct(s.operating_margin)),
        ("Discounts", m(s.discounts)), ("Service charge collected", m(s.service_charge)), ("Tax collected", m(s.tax)),
        ("Voided orders", s.voids), ("Refunded bills", s.refunds), ("Refunded value", m(s.refund_value)),
        ("", ""), ("Date", "Net sales"),
        *[(str(d), m(v)) for d, v in s.by_day.items()],
    ]:
        w.writerow([label, value])
    name = f"pnl_{key}_{d_start}_{d_end}.csv"
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ------------------------------------------------------------------ expenses

@router.get("/expenses")
def expenses(request: Request, period: str | None = None, start: str | None = None, end: str | None = None,
             branch: str | None = None, user: User = Depends(managers), session: Session = Depends(get_session)):
    d_start, d_end, period = rep.resolve_period(period or "month", start, end)
    scope, key = _scope(session, user, branch)
    rows = session.exec(select(Expense).where(Expense.branch_id.in_([b.id for b in scope]), Expense.day >= d_start,
                                              Expense.day <= d_end).order_by(Expense.day.desc(), Expense.id.desc())).all()
    return templates.TemplateResponse(request, "reports/expenses.html", {
        "user": user, "rows": rows, "categories": list(ExpenseCategory), "period": period, "periods": rep.PERIODS,
        "branch_key": key, "branches_all": _branches(session, user), "scope": scope, "today": today(),
        "names": {b.id: b.name for b in scope}, "total": sum(e.amount for e in rows),
        "range_text": f"{d_start:%d %b} – {d_end:%d %b %Y}",
    })


@router.post("/expenses")
def add_expense(request: Request, branch_id: int = Form(...), day: str = Form(...), category: ExpenseCategory = Form(...),
                amount: str = Form(...), note: str = Form(""), user: User = Depends(managers),
                session: Session = Depends(get_session)):
    if branch_id not in {b.id for b in _branches(session, user)}:
        raise HTTPException(status_code=403)
    try:
        value = to_minor(amount)
        if value <= 0:
            raise MoneyError("Amount must be greater than zero")
        session.add(Expense(branch_id=branch_id, day=date.fromisoformat(day), category=category, amount=value,
                            note=note.strip(), user_id=user.id))
        session.commit()
        flash(request, "Expense recorded", "success")
    except (MoneyError, ValueError) as exc:
        flash(request, str(exc), "error")
    return RedirectResponse(back_to(request, "/reports/expenses"), status_code=303)


@router.post("/expenses/{expense_id}/delete")
def delete_expense(request: Request, expense_id: int, user: User = Depends(managers),
                   session: Session = Depends(get_session)):
    e = session.get(Expense, expense_id)
    if not e or e.branch_id not in {b.id for b in _branches(session, user)}:
        raise HTTPException(status_code=404)
    session.delete(e)
    session.commit()
    return RedirectResponse(back_to(request, "/reports/expenses"), status_code=303)


@router.get("/loss")
def loss_report(request: Request, period: str | None = None, start: str | None = None, end: str | None = None,
                branch: str | None = None, user: User = Depends(managers), session: Session = Depends(get_session)):
    d_start, d_end, period = rep.resolve_period(period or "30d", start, end)
    scope, branch_key = _scope(session, user, branch)
    data = loss.staff_risk(session, [b.id for b in scope], d_start, d_end)
    return templates.TemplateResponse(request, "reports/loss.html", {
        "user": user, "period": period, "periods": rep.PERIODS, "branch_key": branch_key,
        "branches_all": _branches(session, user), "scope": scope, "start": d_start, "end": d_end,
        "min_events": loss.MIN_EVENTS, "multiple": loss.RATE_MULTIPLE,
        "campaign_rows": campaigns.report(session, [b.id for b in scope], d_start, d_end), **data})
