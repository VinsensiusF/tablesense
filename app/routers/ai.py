"""AI & insights: assistant, daily briefing (Claude), forecast, reorder and menu engineering (local)."""
from collections import defaultdict
from datetime import date, timedelta

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from ..config import settings
from ..db import get_session
from ..deps import MANAGERS, active_branch, require_roles
from ..models import Branch, MenuItem, User
from ..money import format_money
from ..services import ai, forecast
from ..services import inventory as inv
from ..services import reports as rep
from ..timeutil import today
from ..web import flash, templates

router = APIRouter(prefix="/ai")
managers = require_roles(*MANAGERS)


def _base(user, session, tab):
    return {"user": user, "tab": tab, "ai_enabled": ai.enabled(), "usage": ai.month_usage(session),
            "model": settings.ai_model}


@router.get("")
def assistant(request: Request, user: User = Depends(managers), session: Session = Depends(get_session)):
    ctx = _base(user, session, "assistant")
    ctx["messages"] = ai.history(session, user)
    ctx["examples"] = ["How did we do last week compared with the week before?",
                       "Which dishes should I promote or remove?",
                       "What are our busiest hours on weekends?",
                       "Who was late most often this month?",
                       "Is my food cost healthy? What's driving it?"]
    return templates.TemplateResponse(request, "ai/assistant.html", ctx)


@router.post("/ask")
def ask(request: Request, question: str = Form(...), user: User = Depends(managers),
        session: Session = Depends(get_session)):
    try:
        ai.ask(session, user, question)
    except ai.AIUnavailable as exc:
        flash(request, str(exc), "error")
    except ValueError as exc:
        flash(request, str(exc), "error")
    except Exception as exc:  # network / API errors: keep the page usable
        import anthropic

        if isinstance(exc, anthropic.APIError):
            flash(request, "The AI service is unavailable right now. Please try again in a minute.", "error")
        else:
            raise
    if request.headers.get("HX-Request"):
        return templates.TemplateResponse(request, "ai/_chat.html", {"messages": ai.history(session, user)})
    return RedirectResponse("/ai", status_code=303)


@router.post("/clear")
def clear(request: Request, user: User = Depends(managers), session: Session = Depends(get_session)):
    ai.clear_history(session, user)
    return RedirectResponse("/ai", status_code=303)


def _scope(session: Session, user: User, branch: str | None) -> tuple[list[Branch], str]:
    allowed = [b for b in session.exec(select(Branch).where(Branch.active).order_by(Branch.id))
               if not user.branch_id or b.id == user.branch_id]
    if not allowed:
        raise HTTPException(status_code=404)
    if user.branch_id:
        return allowed, str(allowed[0].id)
    if branch and branch != "all":
        chosen = [b for b in allowed if str(b.id) == branch]
        if chosen:
            return chosen, branch
    return allowed, "all"


@router.get("/briefing")
def briefing_page(request: Request, branch: str | None = None, day: str | None = None,
                  user: User = Depends(managers), session: Session = Depends(get_session)):
    scope, key = _scope(session, user, branch)
    ctx = _base(user, session, "briefing")
    try:
        d = date.fromisoformat(day) if day else today() - timedelta(days=1)
    except ValueError:
        d = today() - timedelta(days=1)
    ctx.update({"scope": scope, "branch_key": key, "day": d, "briefing": None, "error": None,
                "branches_all": _scope(session, user, "all")[0]})
    if ai.enabled():
        try:
            ctx["briefing"] = ai.briefing(session, user, [b.id for b in scope], key, d)
        except ai.AIUnavailable as exc:
            ctx["error"] = str(exc)
        except Exception as exc:
            import anthropic

            if not isinstance(exc, anthropic.APIError):
                raise
            ctx["error"] = "The AI service is unavailable right now. Please try again in a minute."
    return templates.TemplateResponse(request, "ai/briefing.html", ctx)


@router.post("/briefing/refresh")
def briefing_refresh(request: Request, branch: str = Form("all"), day: str = Form(...),
                     user: User = Depends(managers), session: Session = Depends(get_session)):
    scope, key = _scope(session, user, branch)
    try:
        ai.briefing(session, user, [b.id for b in scope], key, date.fromisoformat(day), refresh=True)
    except ai.AIUnavailable as exc:
        flash(request, str(exc), "error")
    return RedirectResponse(f"/ai/briefing?branch={key}&day={day}", status_code=303)


@router.get("/forecast")
def forecast_page(request: Request, days: int = 3, user: User = Depends(managers),
                  branch: Branch = Depends(active_branch), session: Session = Depends(get_session)):
    days = max(1, min(days, 7))
    d = today()
    ctx = _base(user, session, "forecast")
    ctx.update({"branch": branch, "days": days, "start": d,
                "daily": [(d + timedelta(days=i), forecast.demand_forecast(session, [branch.id], d + timedelta(days=i)))
                          for i in range(days)],
                "needs": forecast.ingredient_needs(session, branch.id, d, days)})
    ctx["needs_total"] = sum(n["est_cost"] for n in ctx["needs"])
    return templates.TemplateResponse(request, "ai/forecast.html", ctx)


@router.post("/forecast/purchase-orders")
def create_pos(request: Request, days: int = Form(3), user: User = Depends(managers),
               branch: Branch = Depends(active_branch), session: Session = Depends(get_session)):
    needs = forecast.ingredient_needs(session, branch.id, today(), max(1, min(days, 7)))
    by_supplier = defaultdict(list)
    skipped = 0
    for n in needs:
        if n["supplier"]:
            by_supplier[n["supplier"].id].append(n)
        else:
            skipped += 1
    for supplier_id, lines in by_supplier.items():
        po = inv.create_po(session, branch.id, supplier_id, user, note=f"Suggested from {days}-day forecast")
        for n in lines:
            inv.add_po_line(session, po, n["ingredient"].id, n["suggested"], n["est_cost"])
    msg = f"Created {len(by_supplier)} draft purchase order(s)."
    if skipped:
        msg += f" {skipped} ingredient(s) have no supplier set and were skipped."
    flash(request, msg, "success")
    return RedirectResponse("/inventory/purchases", status_code=303)


@router.get("/menu")
def menu_page(request: Request, period: str | None = None, start: str | None = None, end: str | None = None,
              branch: str | None = None, user: User = Depends(managers), session: Session = Depends(get_session)):
    d_start, d_end, period = rep.resolve_period(period or "30d", start, end)
    scope, key = _scope(session, user, branch)
    ctx = _base(user, session, "menu")
    ctx.update({"me": forecast.menu_engineering(session, [b.id for b in scope], d_start, d_end),
                "advice": forecast.CLASS_ADVICE, "period": period, "periods": rep.PERIODS, "branch_key": key,
                "branches_all": _scope(session, user, "all")[0], "range_text": f"{d_start:%d %b} – {d_end:%d %b %Y}"})
    return templates.TemplateResponse(request, "ai/menu.html", ctx)


@router.post("/menu/{item_id}/price")
def menu_set_price(request: Request, item_id: int, price: int = Form(...), user: User = Depends(managers),
                   session: Session = Depends(get_session)):
    item = session.get(MenuItem, item_id)
    if not item or price <= 0:
        raise HTTPException(status_code=404)
    old = item.price
    item.price = price
    session.add(item)
    session.commit()
    flash(request, f"{item.name}: {format_money(old)} → {format_money(price)}. Check the effect here in 2–4 weeks.",
          "success")
    return RedirectResponse(request.headers.get("referer") or "/ai/menu", status_code=303)


@router.post("/menu/{item_id}/hide")
def menu_hide(request: Request, item_id: int, user: User = Depends(managers), session: Session = Depends(get_session)):
    item = session.get(MenuItem, item_id)
    if not item:
        raise HTTPException(status_code=404)
    item.active = False
    session.add(item)
    session.commit()
    flash(request, f"{item.name} is off the menu (turn it back on under Menu)", "success")
    return RedirectResponse(request.headers.get("referer") or "/ai/menu", status_code=303)
