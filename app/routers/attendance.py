"""Staff attendance: PIN clock station, roster, reports and corrections."""
import csv
import io
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, StreamingResponse
from sqlmodel import Session, select

from ..db import get_session
from ..deps import MANAGERS, active_branch, require_roles
from ..models import Branch, ScheduledShift, TimeEntry, User
from ..money import format_money
from ..security import pin_error
from ..services import attendance as att
from ..services import gratuity
from ..services.errors import POSError
from ..timeutil import as_utc, fmt, hm, local, local_to_utc, today, week_start
from ..web import flash, templates

router = APIRouter()
managers = require_roles(*MANAGERS)


def back(path: str) -> RedirectResponse:
    return RedirectResponse(path, status_code=303)


def _parse_day(text: str | None, default: date) -> date:
    try:
        return date.fromisoformat(text) if text else default
    except ValueError:
        return default


def _parse_local(text: str) -> datetime:
    """'2026-12-01T09:05' from <input type=datetime-local>, in restaurant time -> UTC."""
    dt = datetime.fromisoformat(text)
    return local_to_utc(dt.date(), dt.time())


# ------------------------------------------------------------- clock station

def _kiosk_branch(request: Request, session: Session) -> Branch:
    bid = request.session.get("branch_id")
    branch = session.get(Branch, bid) if bid else None
    if not branch:
        branch = session.exec(select(Branch).where(Branch.active).order_by(Branch.id)).first()
    if not branch:
        raise HTTPException(status_code=500, detail="No branch configured")
    return branch


@router.get("/clock")
def clock_page(request: Request, session: Session = Depends(get_session)):
    """Shared tablet by the staff door: no login, each action needs the person's PIN."""
    branch = _kiosk_branch(request, session)
    staff = session.exec(select(User).where(User.active).order_by(User.name)).all()
    staff = [u for u in staff if u.branch_id in (None, branch.id)]
    states = {u.id: att.status(session, u) for u in staff}
    return templates.TemplateResponse(request, "attendance/clock.html",
                                      {"branch": branch, "staff": staff, "states": states, "user": None})


@router.post("/clock")
def clock_action(request: Request, user_id: int = Form(...), pin: str = Form(...), action: str = Form(...),
                 session: Session = Depends(get_session)):
    branch = _kiosk_branch(request, session)
    user = session.get(User, user_id)
    if error := pin_error(user, pin):
        flash(request, error, "error")
        return back("/clock")
    now_txt = fmt(datetime.now().astimezone(), "%H:%M")
    try:
        if action == "in":
            att.clock_in(session, user, user.branch_id or branch.id)
            flash(request, f"Welcome, {user.name}. Clocked in at {now_txt}.", "success")
        elif action == "out":
            entry = att.clock_out(session, user)
            flash(request, f"Bye, {user.name}. Worked {hm(att.worked_minutes(session, entry))} today.", "success")
        elif action == "break_start":
            att.start_break(session, user)
            flash(request, f"Enjoy your break, {user.name}.", "success")
        elif action == "break_end":
            att.end_break(session, user)
            flash(request, f"Welcome back, {user.name}.", "success")
        else:
            raise POSError("Unknown action")
    except POSError as exc:
        flash(request, str(exc), "error")
    return back("/clock")


# ----------------------------------------------------------- manager screens

@router.get("/attendance")
def overview(request: Request, user: User = Depends(managers), branch: Branch = Depends(active_branch),
             session: Session = Depends(get_session)):
    open_entries = session.exec(select(TimeEntry).where(TimeEntry.branch_id == branch.id,
                                                        TimeEntry.clock_out.is_(None))).all()
    users = {u.id: u for u in session.exec(select(User))}
    on_duty = [{"entry": e, "user": users[e.user_id], "status": att.status(session, users[e.user_id]),
                "worked": att.worked_minutes(session, e), "missing_out": att.missing_clock_out(e)}
               for e in open_entries]
    d = today()
    shifts_today = att.roster(session, branch.id, d, d)
    on_duty_ids = {x["user"].id for x in on_duty}
    return templates.TemplateResponse(request, "attendance/index.html", {
        "user": user, "branch": branch, "on_duty": on_duty, "users": users,
        "shifts_today": shifts_today, "on_duty_ids": on_duty_ids,
    })


@router.get("/attendance/roster")
def roster_page(request: Request, week: str | None = None, user: User = Depends(managers),
                branch: Branch = Depends(active_branch), session: Session = Depends(get_session)):
    monday = week_start(_parse_day(week, today()))
    days = [monday + timedelta(days=i) for i in range(7)]
    shifts = att.roster(session, branch.id, monday, days[-1])
    staff = [u for u in session.exec(select(User).where(User.active).order_by(User.name))
             if u.branch_id in (None, branch.id)]
    grid = {(s.user_id, s.day): [] for s in shifts}
    for s in shifts:
        grid[(s.user_id, s.day)].append(s)
    planned = {u.id: sum(att.shift_minutes(s) for s in shifts if s.user_id == u.id) for u in staff}
    return templates.TemplateResponse(request, "attendance/roster.html", {
        "user": user, "branch": branch, "days": days, "staff": staff, "grid": grid, "planned": planned,
        "prev_week": monday - timedelta(days=7), "next_week": monday + timedelta(days=7), "monday": monday,
    })


@router.post("/attendance/roster")
def add_shift(request: Request, user_id: int = Form(...), day: str = Form(...), start: str = Form(...),
              end: str = Form(...), note: str = Form(""), user: User = Depends(managers),
              branch: Branch = Depends(active_branch), session: Session = Depends(get_session)):
    d = _parse_day(day, today())
    try:
        if not session.get(User, user_id):
            raise POSError("Staff member not found")
        att.add_shift(session, user_id, branch.id, d, time.fromisoformat(start), time.fromisoformat(end), note)
    except (POSError, ValueError) as exc:
        flash(request, str(exc), "error")
    return back(f"/attendance/roster?week={week_start(d).isoformat()}")


@router.post("/attendance/roster/{shift_id}/delete")
def delete_shift(request: Request, shift_id: int, user: User = Depends(managers),
                 branch: Branch = Depends(active_branch), session: Session = Depends(get_session)):
    shift = session.get(ScheduledShift, shift_id)
    if not shift or shift.branch_id != branch.id:
        raise HTTPException(status_code=404)
    week = week_start(shift.day).isoformat()
    session.delete(shift)
    session.commit()
    return back(f"/attendance/roster?week={week}")


@router.post("/attendance/roster/copy")
def copy_week(request: Request, week: str = Form(...), user: User = Depends(managers),
              branch: Branch = Depends(active_branch), session: Session = Depends(get_session)):
    monday = week_start(_parse_day(week, today()))
    n = att.copy_week(session, branch.id, monday - timedelta(days=7), monday)
    flash(request, f"Copied {n} shift(s) from last week", "success")
    return back(f"/attendance/roster?week={monday.isoformat()}")


def _period(start: str | None, end: str | None) -> tuple[date, date]:
    d_start, d_end = att.default_period()
    s, e = _parse_day(start, d_start), _parse_day(end, d_end)
    return (s, e) if s <= e else (e, s)


@router.get("/attendance/report")
def report_page(request: Request, start: str | None = None, end: str | None = None, user: User = Depends(managers),
                branch: Branch = Depends(active_branch), session: Session = Depends(get_session)):
    s, e = _period(start, end)
    rows = att.report(session, branch.id, s, e)
    staff = [u for u in session.exec(select(User).where(User.active).order_by(User.name))
             if u.branch_id in (None, branch.id)]
    return templates.TemplateResponse(request, "attendance/report.html", {
        "user": user, "branch": branch, "rows": rows, "start": s, "end": e, "staff": staff,
        "totals": {"worked": sum(r.worked_minutes for r in rows), "cost": sum(r.labor_cost for r in rows),
                   "late": sum(r.late_count for r in rows), "absent": sum(r.absences for r in rows)},
    })


@router.get("/attendance/tips")
def tips_page(request: Request, start: str | None = None, end: str | None = None, user: User = Depends(managers),
              branch: Branch = Depends(active_branch), session: Session = Depends(get_session)):
    s, e = _period(start, end)
    return templates.TemplateResponse(request, "attendance/tips.html", {
        "user": user, "branch": branch, "start": s, "end": e, **gratuity.distribute(session, branch.id, s, e)})


@router.get("/attendance/tips.csv")
def tips_csv(start: str | None = None, end: str | None = None, user: User = Depends(managers),
             branch: Branch = Depends(active_branch), session: Session = Depends(get_session)):
    s, e = _period(start, end)
    data = gratuity.distribute(session, branch.id, s, e)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["staff", "role", "hours_worked", "weight", "points", "amount"])
    for r in data["shares"]:
        w.writerow([r.user.name, r.user.role.value, round(r.hours, 2), r.weight, round(r.points, 2),
                    format_money(r.amount, False)])
    name = f"tips_{branch.name.replace(' ', '_')}_{s}_{e}.csv"
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/attendance/report.csv")
def report_csv(start: str | None = None, end: str | None = None, user: User = Depends(managers),
               branch: Branch = Depends(active_branch), session: Session = Depends(get_session)):
    s, e = _period(start, end)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["staff", "role", "days_worked", "hours_worked", "break_minutes", "scheduled_hours", "shifts",
                "late_count", "late_minutes", "absences", "hourly_rate", "labor_cost"])
    for r in att.report(session, branch.id, s, e):
        w.writerow([r.user.name, r.user.role.value, r.days_worked, round(r.worked_minutes / 60, 2), r.break_minutes,
                    round(r.scheduled_minutes / 60, 2), r.shifts, r.late_count, r.late_minutes, r.absences,
                    format_money(r.user.hourly_rate, False), format_money(r.labor_cost, False)])
    name = f"attendance_{branch.name.replace(' ', '_')}_{s}_{e}.csv"
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/attendance/entries")
def add_entry(request: Request, user_id: int = Form(...), clock_in: str = Form(...), clock_out: str = Form(...),
              reason: str = Form(...), user: User = Depends(managers), branch: Branch = Depends(active_branch),
              session: Session = Depends(get_session)):
    """Record a shift someone forgot to clock entirely."""
    try:
        if not session.get(User, user_id):
            raise POSError("Staff member not found")
        entry = TimeEntry(user_id=user_id, branch_id=branch.id, clock_in=_parse_local(clock_in))
        session.add(entry)
        session.flush()
        att.correct_entry(session, entry, entry.clock_in, _parse_local(clock_out), user, reason)
        flash(request, "Entry added", "success")
    except (POSError, ValueError) as exc:
        session.rollback()
        flash(request, str(exc), "error")
    return back(request.headers.get("referer") or "/attendance/report")


@router.get("/attendance/entries/{entry_id}")
def edit_entry_page(request: Request, entry_id: int, user: User = Depends(managers),
                    branch: Branch = Depends(active_branch), session: Session = Depends(get_session)):
    entry = session.get(TimeEntry, entry_id)
    if not entry or entry.branch_id != branch.id:
        raise HTTPException(status_code=404)
    return templates.TemplateResponse(request, "attendance/edit.html", {
        "user": user, "branch": branch, "entry": entry, "staff": session.get(User, entry.user_id),
        "editor": session.get(User, entry.edited_by) if entry.edited_by else None,
        "in_value": local(entry.clock_in).strftime("%Y-%m-%dT%H:%M"),
        "out_value": local(entry.clock_out).strftime("%Y-%m-%dT%H:%M") if entry.clock_out else "",
    })


@router.post("/attendance/entries/{entry_id}")
def edit_entry(request: Request, entry_id: int, clock_in: str = Form(...), clock_out: str = Form(""),
               reason: str = Form(""), user: User = Depends(managers), branch: Branch = Depends(active_branch),
               session: Session = Depends(get_session)):
    entry = session.get(TimeEntry, entry_id)
    if not entry or entry.branch_id != branch.id:
        raise HTTPException(status_code=404)
    try:
        att.correct_entry(session, entry, _parse_local(clock_in), _parse_local(clock_out) if clock_out else None,
                          user, reason)
        flash(request, "Attendance corrected", "success")
        return back("/attendance/report?start={0}&end={0}".format(local(entry.clock_in).date()))
    except (POSError, ValueError) as exc:
        flash(request, str(exc), "error")
        return back(f"/attendance/entries/{entry.id}")
