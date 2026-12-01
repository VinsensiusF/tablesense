"""Claude-powered features: the "ask your data" assistant and the daily owner briefing.

Design choices:
- The model never sees the database. It calls a small set of read-only, pre-aggregated
  tools (sales summary, stock, attendance...), so it can't run arbitrary queries and
  every number it quotes comes from the same code as the dashboards.
- Default model is Claude Haiku 5.5 (TS_AI_MODEL) because these are short analytical
  questions over small JSON; switch to claude-opus-5-5 for deeper analysis.
- Briefings are cached per day, and every call's token usage is recorded so the owner
  can see what AI costs.
"""
import json
from datetime import date, datetime, timedelta, timezone

from sqlmodel import Session, func, select

from ..config import settings
from ..models import AIBriefing, AIMessage, AIUsage, Branch, User
from ..money import format_money
from ..timeutil import today
from . import attendance, costing, forecast, inventory, loss, reports, variance

MAX_TOOL_ROUNDS = 8
HISTORY_TURNS = 6  # previous Q&A pairs sent for follow-up questions

# USD per 1M tokens (input, output), for the cost estimate shown in the app.
PRICES = {"claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-5": (2.0, 10.0), "claude-opus-5-5": (4.0, 20.0)}


class AIUnavailable(Exception):
    pass


_client = None


def get_client():
    """Anthropic client, created lazily. Tests replace it with set_client()."""
    global _client
    if _client is None:
        if not settings.ai_key:
            raise AIUnavailable("Set TS_ANTHROPIC_API_KEY to enable the AI assistant and briefings.")
        import anthropic

        _client = anthropic.Anthropic(api_key=settings.ai_key, max_retries=2, timeout=120.0)
    return _client


def set_client(client) -> None:
    global _client
    _client = client


def enabled() -> bool:
    return _client is not None or bool(settings.ai_key)


def _record_usage(session: Session, feature: str, response) -> None:
    usage = getattr(response, "usage", None)
    session.add(AIUsage(feature=feature, model=settings.ai_model,
                        input_tokens=getattr(usage, "input_tokens", 0) or 0,
                        output_tokens=getattr(usage, "output_tokens", 0) or 0))


def month_usage(session: Session) -> dict:
    start = datetime.now(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    rows = session.exec(select(AIUsage.model, func.count(AIUsage.id), func.sum(AIUsage.input_tokens),
                               func.sum(AIUsage.output_tokens))
                        .where(AIUsage.created_at >= start).group_by(AIUsage.model)).all()
    calls = cost = 0.0
    for model, n, tin, tout in rows:
        pin, pout = PRICES.get(model, PRICES["claude-opus-5-5"])
        calls += n
        cost += (tin or 0) / 1e6 * pin + (tout or 0) / 1e6 * pout
    return {"calls": int(calls), "usd": cost}


# ----------------------------------------------------------------- tools

def _allowed_branches(session: Session, user: User) -> list[Branch]:
    branches = list(session.exec(select(Branch).where(Branch.active).order_by(Branch.id)))
    return [b for b in branches if b.id == user.branch_id] if user.branch_id else branches


def _resolve_branches(session: Session, user: User, name: str) -> list[Branch]:
    allowed = _allowed_branches(session, user)
    if not name or name.lower() == "all":
        return allowed
    match = [b for b in allowed if b.name.lower() == name.lower()]
    if not match:
        raise ValueError(f"Unknown branch {name!r}. Available: {', '.join(b.name for b in allowed)} or 'all'.")
    return match


def _dates(start: str, end: str) -> tuple[date, date]:
    a, b = date.fromisoformat(start), date.fromisoformat(end)
    if (b - a).days > 400:
        raise ValueError("Please ask for at most about a year at a time.")
    return min(a, b), max(a, b)


def _m(v) -> str:
    return format_money(round(v) if v is not None else 0)


def _pct(v) -> str | None:
    return None if v is None else f"{v:.1f}%"


DATE_RANGE = {
    "start_date": {"type": "string", "description": "First day, YYYY-MM-DD (restaurant local date)"},
    "end_date": {"type": "string", "description": "Last day inclusive, YYYY-MM-DD"},
    "branch": {"type": "string", "description": "Branch name, or 'all' for every branch"},
}


def _tool(name: str, description: str, props: dict) -> dict:
    return {"name": name, "description": description, "strict": True,
            "input_schema": {"type": "object", "properties": props, "required": list(props),
                             "additionalProperties": False}}


TOOLS = [
    _tool("get_sales_summary",
          "Financial summary for a date range: net sales, orders, covers, average ticket, discounts, tax, "
          "COGS, food/labor/prime cost %, sales per labor hour, expenses, operating profit, payment mix, "
          "dine-in vs takeaway, and top dishes. Use this for most questions about revenue or profit.",
          DATE_RANGE),
    _tool("get_daily_sales", "Net sales and order count for each day in a range, for trends and day-of-week "
          "comparisons.", DATE_RANGE),
    _tool("get_hourly_sales", "Net sales by hour of day over a range, to find busy and quiet hours.", DATE_RANGE),
    _tool("get_menu_engineering",
          "Per-dish units sold, food cost per plate, profit per plate and menu-engineering class "
          "(star, plowhorse, puzzle, dog) over a range.", DATE_RANGE),
    _tool("get_stock",
          "Current stock on hand per ingredient for one branch, with reorder level, average cost and a low flag.",
          {"branch": DATE_RANGE["branch"]}),
    _tool("get_attendance",
          "Per-employee hours worked, late arrivals, absences and labor cost over a range.", DATE_RANGE),
    _tool("get_demand_forecast",
          "Forecast portions per dish for a given day (same-weekday average of recent weeks).",
          {"day": {"type": "string", "description": "YYYY-MM-DD"}, "branch": DATE_RANGE["branch"]}),
]


def run_tool(session: Session, user: User, name: str, args: dict) -> dict | list:
    branches = _resolve_branches(session, user, args.get("branch", "all"))
    ids = [b.id for b in branches]
    names = [b.name for b in branches]
    if name in {"get_stock"}:
        if len(branches) != 1:
            return {"error": "Stock is per branch; ask for one branch.",
                    "branches": [b.name for b in _allowed_branches(session, user)]}
        return {"branch": names[0], "ingredients": [
            {"name": r["ingredient"].name, "unit": r["ingredient"].unit, "on_hand": float(r["on_hand"]),
             "reorder_level": float(r["ingredient"].reorder_level), "low": r["low"],
             "avg_cost_per_unit": _m(r["ingredient"].unit_cost)} for r in inventory.stock_report(session, ids[0])]}
    if name == "get_demand_forecast":
        day = date.fromisoformat(args["day"])
        return {"day": str(day), "weekday": day.strftime("%A"), "branches": names, "dishes": [
            {"dish": r["item"].name, "forecast_portions": r["forecast"], "same_weekday_history": r["history"]}
            for r in forecast.demand_forecast(session, ids, day)]}

    start, end = _dates(args["start_date"], args["end_date"])
    if name == "get_sales_summary":
        s = reports.summarize(session, ids, start, end)
        return {
            "branches": names, "period": f"{start} to {end}", "net_sales": _m(s.net_sales), "orders": s.orders,
            "covers": s.covers, "average_ticket": _m(s.avg_ticket), "discounts": _m(s.discounts),
            "tax_collected": _m(s.tax), "service_charge": _m(s.service_charge), "voided_orders": s.voids,
            "cogs": _m(s.cogs), "food_cost_pct": _pct(s.food_cost_pct), "waste_cost": _m(s.waste_cost),
            "labor_cost": _m(s.labor_cost), "labor_hours": round(s.labor_minutes / 60, 1),
            "labor_cost_pct": _pct(s.labor_cost_pct), "prime_cost_pct": _pct(s.prime_cost_pct),
            "sales_per_labor_hour": _m(s.sales_per_labor_hour), "expenses": {k: _m(v) for k, v in
                                                                             s.expenses_by_category.items()},
            "operating_profit": _m(s.operating_profit), "operating_margin": _pct(s.operating_margin),
            "payment_mix": {k: _m(v) for k, v in s.by_method.items()},
            "by_order_type": {k: {"orders": v["orders"], "net_sales": _m(v["net"])} for k, v in s.by_type.items()},
            "top_dishes": [{"dish": i["name"], "qty": i["qty"], "revenue": _m(i["revenue"])} for i in s.top_items],
            "recipe_coverage_pct": _pct(s.recipe_coverage),
        }
    if name == "get_daily_sales":
        s = reports.summarize(session, ids, start, end, top_n=0)
        return {"branches": names, "days": [{"date": str(d), "weekday": d.strftime("%a"), "net_sales": _m(v)}
                                            for d, v in s.by_day.items()]}
    if name == "get_hourly_sales":
        s = reports.summarize(session, ids, start, end, top_n=0)
        return {"branches": names, "hours": {f"{h:02d}:00": _m(v) for h, v in s.by_hour.items() if v}}
    if name == "get_menu_engineering":
        me = forecast.menu_engineering(session, ids, start, end)
        return {"branches": names, "dishes": [
            {"dish": r["item"].name, "sold": r["sold"], "menu_price": _m(r["item"].price),
             "food_cost_per_plate": _m(r["cost"]) if r["has_recipe"] else "no recipe",
             "profit_per_plate": _m(r["margin"]) if r["has_recipe"] else None, "class": r.get("class")}
            for r in me["rows"]]}
    if name == "get_attendance":
        rows = []
        for b in branches:
            for r in attendance.report(session, b.id, start, end):
                rows.append({"branch": b.name, "name": r.user.name, "role": r.user.role.value,
                             "hours_worked": round(r.worked_minutes / 60, 1), "shifts_scheduled": r.shifts,
                             "late_arrivals": r.late_count, "late_minutes": r.late_minutes,
                             "absences": r.absences, "labor_cost": _m(r.labor_cost)})
        return {"period": f"{start} to {end}", "staff": rows}
    raise ValueError(f"Unknown tool {name}")


# ------------------------------------------------------------- assistant

def _system_prompt(session: Session, user: User) -> str:
    branches = ", ".join(b.name for b in _allowed_branches(session, user))
    return (
        f"You are the business analyst inside TableSense, the point-of-sale system of {settings.business_name}, "
        f"a restaurant. You answer the owner's and managers' questions about their own sales, costs, stock and "
        f"staff.\n\n"
        f"Branches you can see: {branches}. Currency: {settings.currency} (amounts are already formatted).\n"
        f"Net sales exclude tax ({settings.tax_label}) and service charge. Food cost % is recipe cost over net "
        f"sales; prime cost % is food plus labor. Typical healthy ranges: food 28-35%, labor 25-35%, prime "
        f"under 60-65%.\n\n"
        f"Always get numbers from the tools; never estimate or invent figures. If a tool returns nothing for the "
        f"period, say there is no data. Compare with a previous period when it helps the answer. Resolve "
        f"relative dates ('last week', 'yesterday') yourself from today's date.\n\n"
        f"Write for a busy restaurant owner reading on a phone: lead with the answer in one or two sentences, "
        f"then at most a few short bullet points with the key numbers, then one practical suggestion if useful. "
        f"Plain text only: no markdown headings, tables or bold. Reply in {settings.ai_language}."
    )


def _text(response) -> str:
    return "\n".join(b.text for b in response.content if getattr(b, "type", "") == "text").strip()


def history(session: Session, user: User, limit: int = 40) -> list[AIMessage]:
    rows = session.exec(select(AIMessage).where(AIMessage.user_id == user.id)
                        .order_by(AIMessage.id.desc()).limit(limit)).all()
    return list(reversed(rows))


def clear_history(session: Session, user: User) -> None:
    for m in session.exec(select(AIMessage).where(AIMessage.user_id == user.id)):
        session.delete(m)
    session.commit()


def ask(session: Session, user: User, question: str) -> dict:
    """Answer a question with Claude, letting it call the read-only tools. Returns answer + tools used."""
    question = question.strip()[:2000]
    if not question:
        raise ValueError("Ask a question first")
    client = get_client()

    prior = history(session, user, limit=HISTORY_TURNS * 2)
    messages: list[dict] = [{"role": m.role, "content": m.content} for m in prior]
    while messages and messages[0]["role"] != "user":
        messages.pop(0)
    d = today()
    messages.append({"role": "user", "content": f"(Today is {d:%A %d %B %Y}, {settings.timezone}.)\n\n{question}"})

    used: list[str] = []
    answer = ""
    for _ in range(MAX_TOOL_ROUNDS):
        response = client.messages.create(
            model=settings.ai_model, max_tokens=4000, system=_system_prompt(session, user),
            tools=TOOLS, messages=messages,
        )
        _record_usage(session, "assistant", response)
        if response.stop_reason == "refusal":
            answer = "Sorry, I can't help with that request."
            break
        if response.stop_reason != "tool_use":
            answer = _text(response) or "I couldn't find an answer to that."
            if response.stop_reason == "max_tokens":
                answer += "\n\n(Answer cut short. Try a narrower question.)"
            break
        messages.append({"role": "assistant", "content": response.content})
        results = []
        for block in response.content:
            if getattr(block, "type", "") != "tool_use":
                continue
            used.append(block.name)
            try:
                payload = run_tool(session, user, block.name, dict(block.input))
                results.append({"type": "tool_result", "tool_use_id": block.id,
                                "content": json.dumps(payload, default=str)})
            except (ValueError, KeyError) as exc:
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": f"Error: {exc}",
                                "is_error": True})
        messages.append({"role": "user", "content": results})
    else:
        answer = "That needed too many steps. Please ask a more specific question."

    session.add(AIMessage(user_id=user.id, role="user", content=question))
    session.add(AIMessage(user_id=user.id, role="assistant", content=answer))
    session.commit()
    return {"answer": answer, "tools": used}


# --------------------------------------------------------------- briefing

def _briefing_facts(session: Session, user: User, branch_ids: list[int], day: date) -> dict:
    """Everything the owner should hear about `day` (normally yesterday), computed locally."""
    week_ago = day - timedelta(days=7)
    y = reports.summarize(session, branch_ids, day, day, top_n=5)
    ly = reports.summarize(session, branch_ids, week_ago, week_ago, top_n=0)
    last7 = reports.summarize(session, branch_ids, day - timedelta(days=6), day, top_n=5)
    prev7 = reports.summarize(session, branch_ids, day - timedelta(days=13), day - timedelta(days=7), top_n=0)
    low = []
    for bid in branch_ids:
        bname = session.get(Branch, bid).name
        low += [f"{r['ingredient'].name} ({bname}: {float(r['on_hand']):g} {r['ingredient'].unit}, "
                f"reorder at {float(r['ingredient'].reorder_level):g})" for r in inventory.low_stock(session, bid)]
    staff = []
    for bid in branch_ids:
        for r in attendance.report(session, bid, day, day):
            if r.late_count or r.absences or r.open_issues:
                staff.append({"name": r.user.name, "late_minutes": r.late_minutes, "absent": bool(r.absences),
                              "missing_clock_out": bool(r.open_issues)})
    tomorrow = day + timedelta(days=1)
    fc = forecast.demand_forecast(session, branch_ids, tomorrow)[:5]
    return {
        "day": f"{day:%A %d %B %Y}",
        "yesterday": {"net_sales": _m(y.net_sales), "orders": y.orders, "average_ticket": _m(y.avg_ticket),
                      "covers": y.covers, "food_cost_pct": _pct(y.food_cost_pct),
                      "labor_cost_pct": _pct(y.labor_cost_pct), "voids": y.voids, "discounts": _m(y.discounts),
                      "top_dishes": [f"{i['name']} x{i['qty']}" for i in y.top_items]},
        "same_day_last_week": {"net_sales": _m(ly.net_sales), "orders": ly.orders,
                               "change_pct": _pct(reports.change_pct(y.net_sales, ly.net_sales))},
        "last_7_days": {"net_sales": _m(last7.net_sales), "vs_previous_7_days":
                        _pct(reports.change_pct(last7.net_sales, prev7.net_sales)),
                        "prime_cost_pct": _pct(last7.prime_cost_pct),
                        "operating_profit": _m(last7.operating_profit)},
        "low_stock": low,
        "staff_to_review_last_7_days": [f"{r.user.name}: {'; '.join(r.flags)}" for r in
                                        loss.staff_risk(session, branch_ids, day - timedelta(days=6), day)["flagged"]],
        "stock_variance_alerts_last_30_days": [
            f"{r['ingredient'].name}: {r['pct']:.1f}% unexplained ({_m(r['missing_value'])})"
            for r in variance.report(session, branch_ids, day - timedelta(days=29), day)["rows"] if r["alert"]][:5],
        "menu_actions_last_30_days": [f"{r['item'].name} ({r['class']}): {r['action_text']}" for r in
                                      forecast.menu_engineering(session, branch_ids, day - timedelta(days=29),
                                                                day)["actions"][:3]],
        "dishes_over_food_cost_target": [
            f"{r['item'].name}: {r['pct']:.1f}% vs target {r['target']:.0f}%, suggested price {_m(r['suggested_price'])}"
            for r in costing.margin_alerts(session)[:5]],
        "staff_issues": staff,
        "busiest_hours_last_7_days": sorted(((f"{h:02d}:00", v) for h, v in last7.by_hour.items() if v),
                                            key=lambda kv: -kv[1])[:3],
        "forecast_tomorrow": {"weekday": tomorrow.strftime("%A"),
                              "top_dishes": [f"{r['item'].name} ~{r['forecast']:g}" for r in fc]},
    }


def briefing(session: Session, user: User, branch_ids: list[int], scope: str, day: date | None = None,
             refresh: bool = False) -> AIBriefing:
    day = day or today() - timedelta(days=1)
    cached = session.exec(select(AIBriefing).where(AIBriefing.day == day, AIBriefing.scope == scope)).first()
    if cached and not refresh:
        return cached
    client = get_client()
    facts = _briefing_facts(session, user, branch_ids, day)
    response = client.messages.create(
        model=settings.ai_model, max_tokens=2000,
        system=(f"You write the morning briefing for the owner of {settings.business_name}, a restaurant, "
                f"from the facts provided. Be specific with numbers, never invent any. Structure: one-line "
                f"headline on how yesterday went; then 3-6 short bullets ('- ') covering sales vs last week, "
                f"costs, stock to reorder, staff issues, and what to prepare for tomorrow; end with one "
                f"concrete action for today. Skip sections with nothing notable. Plain text, no markdown "
                f"headings or bold. Under 160 words. Write in {settings.ai_language}."),
        messages=[{"role": "user", "content": "Facts (JSON):\n" + json.dumps(facts, default=str)}],
    )
    _record_usage(session, "briefing", response)
    text = _text(response) if response.stop_reason != "refusal" else "Briefing unavailable."
    if cached:
        cached.content, cached.model, cached.created_at = text, settings.ai_model, datetime.now(timezone.utc)
        row = cached
    else:
        row = AIBriefing(day=day, scope=scope, content=text, model=settings.ai_model)
    session.add(row)
    session.commit()
    session.refresh(row)
    return row
