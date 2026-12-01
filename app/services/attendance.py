from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone

from sqlmodel import Session, select

from ..config import settings
from ..models import BreakEntry, Role, ScheduledShift, TimeEntry, User
from ..timeutil import as_utc, day_bounds_utc, local, local_to_utc, minutes, today
from .errors import POSError

MISSING_CLOCK_OUT_HOURS = 16


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ------------------------------------------------------------------ clocking

def open_entry(session: Session, user_id: int) -> TimeEntry | None:
    return session.exec(select(TimeEntry).where(TimeEntry.user_id == user_id, TimeEntry.clock_out.is_(None))
                        .order_by(TimeEntry.id.desc())).first()


def open_break(session: Session, entry: TimeEntry) -> BreakEntry | None:
    return session.exec(select(BreakEntry).where(BreakEntry.time_entry_id == entry.id, BreakEntry.end.is_(None))).first()


def status(session: Session, user: User) -> str:
    entry = open_entry(session, user.id)
    if not entry:
        return "out"
    return "break" if open_break(session, entry) else "in"


def clock_in(session: Session, user: User, branch_id: int, at: datetime | None = None) -> TimeEntry:
    if open_entry(session, user.id):
        raise POSError(f"{user.name} is already clocked in")
    entry = TimeEntry(user_id=user.id, branch_id=branch_id, clock_in=at or utcnow())
    session.add(entry)
    session.commit()
    session.refresh(entry)
    return entry


def clock_out(session: Session, user: User, at: datetime | None = None) -> TimeEntry:
    entry = open_entry(session, user.id)
    if not entry:
        raise POSError(f"{user.name} is not clocked in")
    at = at or utcnow()
    brk = open_break(session, entry)
    if brk:
        brk.end = at
        session.add(brk)
    entry.clock_out = at
    session.add(entry)
    session.commit()
    return entry


def start_break(session: Session, user: User, at: datetime | None = None) -> None:
    entry = open_entry(session, user.id)
    if not entry:
        raise POSError(f"{user.name} is not clocked in")
    if open_break(session, entry):
        raise POSError(f"{user.name} is already on a break")
    session.add(BreakEntry(time_entry_id=entry.id, start=at or utcnow()))
    session.commit()


def end_break(session: Session, user: User, at: datetime | None = None) -> None:
    entry = open_entry(session, user.id)
    brk = open_break(session, entry) if entry else None
    if not brk:
        raise POSError(f"{user.name} is not on a break")
    brk.end = at or utcnow()
    session.add(brk)
    session.commit()


# ----------------------------------------------------------------- durations

def break_minutes(session: Session, entry: TimeEntry, until: datetime | None = None) -> int:
    total = 0
    for b in session.exec(select(BreakEntry).where(BreakEntry.time_entry_id == entry.id)):
        end = b.end or until or entry.clock_out or utcnow()
        total += max(minutes(as_utc(end) - as_utc(b.start)), 0)
    return total


def worked_minutes(session: Session, entry: TimeEntry, until: datetime | None = None) -> int:
    end = entry.clock_out or until or utcnow()
    gross = minutes(as_utc(end) - as_utc(entry.clock_in))
    return max(gross - break_minutes(session, entry, end), 0)


def missing_clock_out(entry: TimeEntry) -> bool:
    return entry.clock_out is None and utcnow() - as_utc(entry.clock_in) > timedelta(hours=MISSING_CLOCK_OUT_HOURS)


def correct_entry(session: Session, entry: TimeEntry, clock_in: datetime, clock_out: datetime | None,
                  editor: User, reason: str) -> None:
    """Manager fix for a forgotten or wrong punch. Keeps who and why."""
    if not reason.strip():
        raise POSError("A reason is required to edit attendance")
    if editor.role != Role.owner and entry.user_id == editor.id:
        # Hours drive pay and tip shares: nobody but the owner signs off their own.
        raise POSError("You can't correct your own hours. Ask the owner or another manager.")
    clock_in, clock_out = as_utc(clock_in), as_utc(clock_out) if clock_out else None
    if clock_out and clock_out <= clock_in:
        raise POSError("Clock-out must be after clock-in")
    now = utcnow()
    if clock_in > now + timedelta(minutes=5) or (clock_out and clock_out > now + timedelta(minutes=5)):
        raise POSError("Attendance can't be recorded in the future")
    if clock_out is None and open_entry(session, entry.user_id) not in (None, entry):
        raise POSError("This person already has an open clock-in")
    end = clock_out or now
    for other in session.exec(select(TimeEntry).where(TimeEntry.user_id == entry.user_id, TimeEntry.id != entry.id)):
        o_end = as_utc(other.clock_out) if other.clock_out else now
        if as_utc(other.clock_in) < end and clock_in < o_end:
            raise POSError(f"Overlaps another shift ({local(other.clock_in):%d %b %H:%M} – "
                           f"{local(other.clock_out).strftime('%H:%M') if other.clock_out else 'now'}); "
                           "hours would be counted twice")
    entry.clock_in, entry.clock_out = clock_in, clock_out
    entry.edited_by, entry.edit_reason = editor.id, reason.strip()
    session.add(entry)
    session.commit()


# -------------------------------------------------------------------- roster

def shift_bounds_utc(s: ScheduledShift) -> tuple[datetime, datetime]:
    start = local_to_utc(s.day, s.start)
    end_day = s.day + timedelta(days=1) if s.end <= s.start else s.day
    return start, local_to_utc(end_day, s.end)


def shift_minutes(s: ScheduledShift) -> int:
    start, end = shift_bounds_utc(s)
    return minutes(end - start)


def add_shift(session: Session, user_id: int, branch_id: int, day: date, start: time, end: time,
              note: str = "") -> ScheduledShift:
    if start == end:
        raise POSError("Shift start and end can't be the same")
    shift = ScheduledShift(user_id=user_id, branch_id=branch_id, day=day, start=start, end=end, note=note.strip())
    session.add(shift)
    session.commit()
    session.refresh(shift)
    return shift


def roster(session: Session, branch_id: int, start: date, end: date) -> list[ScheduledShift]:
    return list(session.exec(select(ScheduledShift).where(
        ScheduledShift.branch_id == branch_id, ScheduledShift.day >= start, ScheduledShift.day <= end,
    ).order_by(ScheduledShift.day, ScheduledShift.start)))


def copy_week(session: Session, branch_id: int, from_monday: date, to_monday: date) -> int:
    existing = {(s.user_id, s.day, s.start) for s in roster(session, branch_id, to_monday, to_monday + timedelta(6))}
    count = 0
    for s in roster(session, branch_id, from_monday, from_monday + timedelta(6)):
        day = to_monday + (s.day - from_monday)
        if (s.user_id, day, s.start) not in existing:
            session.add(ScheduledShift(user_id=s.user_id, branch_id=branch_id, day=day, start=s.start, end=s.end,
                                       note=s.note))
            count += 1
    session.commit()
    return count


# -------------------------------------------------------------------- report

@dataclass
class StaffAttendance:
    user: User
    days_worked: int = 0
    worked_minutes: int = 0
    break_minutes: int = 0
    scheduled_minutes: int = 0
    shifts: int = 0
    late_count: int = 0
    late_minutes: int = 0
    absences: int = 0
    open_issues: int = 0  # missing clock-outs
    entries: list = field(default_factory=list)

    @property
    def labor_cost(self) -> int:
        return round(self.worked_minutes * self.user.hourly_rate / 60)

    @property
    def attendance_rate(self) -> float | None:
        return (self.shifts - self.absences) / self.shifts * 100 if self.shifts else None


def report(session: Session, branch_id: int, start: date, end: date) -> list[StaffAttendance]:
    lo, hi = day_bounds_utc(start, end)
    entries = list(session.exec(select(TimeEntry).where(
        TimeEntry.branch_id == branch_id, TimeEntry.clock_in >= lo, TimeEntry.clock_in < hi,
    ).order_by(TimeEntry.clock_in)))
    shifts = roster(session, branch_id, start, end)

    user_ids = {e.user_id for e in entries} | {s.user_id for s in shifts}
    users = {u.id: u for u in session.exec(select(User).where(User.id.in_(user_ids)))} if user_ids else {}
    rows = {uid: StaffAttendance(user=u) for uid, u in users.items()}

    now = utcnow()
    for e in entries:
        r = rows[e.user_id]
        w, b = worked_minutes(session, e, now), break_minutes(session, e, now)
        r.worked_minutes += w
        r.break_minutes += b
        r.open_issues += int(missing_clock_out(e))
        r.entries.append({"entry": e, "worked": w, "breaks": b, "missing_out": missing_clock_out(e)})
    for r in rows.values():
        r.days_worked = len({local(x["entry"].clock_in).date() for x in r.entries})

    grace = timedelta(minutes=settings.late_grace_minutes)
    used: set[int] = set()
    for s in shifts:
        r = rows[s.user_id]
        r.shifts += 1
        r.scheduled_minutes += shift_minutes(s)
        s_start, s_end = shift_bounds_utc(s)
        # The punch for this shift: first unused clock-in from 4h before start until the shift ends.
        match = next((x["entry"] for x in r.entries if x["entry"].id not in used
                      and s_start - timedelta(hours=4) <= as_utc(x["entry"].clock_in) < s_end), None)
        if match:
            used.add(match.id)
            late = as_utc(match.clock_in) - s_start
            if late > grace:
                r.late_count += 1
                r.late_minutes += minutes(late)
        elif s_start < now:
            r.absences += 1
    return sorted(rows.values(), key=lambda r: r.user.name)


def default_period() -> tuple[date, date]:
    end = today()
    return end - timedelta(days=6), end
