from datetime import date, datetime, time, timedelta, timezone

from sqlmodel import select

from app.models import Branch, ScheduledShift, TimeEntry, User
from app.services import attendance as att
from app.timeutil import local, local_to_utc, today
from tests.conftest import login


def _user(session, prefix):
    return session.exec(select(User).where(User.name.startswith(prefix))).one()


def _branch(session):
    return session.exec(select(Branch)).first()


def _fresh(session):
    """Drop the demo roster/punches so each test controls its own data."""
    for model in (ScheduledShift,):
        for row in session.exec(select(model)):
            session.delete(row)
    from app.models import BreakEntry
    for row in session.exec(select(BreakEntry)):
        session.delete(row)
    for row in session.exec(select(TimeEntry)):
        session.delete(row)
    session.commit()


def test_kiosk_clock_in_break_and_out(client, session):
    _fresh(session)
    budi = _user(session, "Budi")
    assert client.post("/clock", data={"user_id": budi.id, "pin": "0000", "action": "in"}).text.count("Wrong PIN")
    r = client.post("/clock", data={"user_id": budi.id, "pin": "1111", "action": "in"})
    assert "Clocked in" in r.text
    assert att.status(session, budi) == "in"
    client.post("/clock", data={"user_id": budi.id, "pin": "1111", "action": "break_start"})
    assert att.status(session, budi) == "break"
    r = client.post("/clock", data={"user_id": budi.id, "pin": "1111", "action": "in"})
    assert "already clocked in" in r.text
    client.post("/clock", data={"user_id": budi.id, "pin": "1111", "action": "break_end"})
    client.post("/clock", data={"user_id": budi.id, "pin": "1111", "action": "out"})
    assert att.status(session, budi) == "out"
    assert len(session.exec(select(TimeEntry)).all()) == 1


def test_worked_minutes_exclude_breaks(session):
    _fresh(session)
    budi, branch = _user(session, "Budi"), _branch(session)
    t0 = datetime(2026, 11, 2, 2, 0, tzinfo=timezone.utc)
    att.clock_in(session, budi, branch.id, at=t0)
    att.start_break(session, budi, at=t0 + timedelta(hours=4))
    att.end_break(session, budi, at=t0 + timedelta(hours=4, minutes=45))
    entry = att.clock_out(session, budi, at=t0 + timedelta(hours=8))
    assert att.break_minutes(session, entry) == 45
    assert att.worked_minutes(session, entry) == 8 * 60 - 45


def test_report_late_absent_and_labor_cost(session):
    _fresh(session)
    budi, branch = _user(session, "Budi"), _branch(session)
    budi.hourly_rate = 20000
    d1, d2 = date(2026, 11, 2), date(2026, 11, 3)
    for d in (d1, d2):
        att.add_shift(session, budi.id, branch.id, d, time(10), time(18))
    # day 1: 12 minutes late (grace is 5), works until 18:00; day 2: no show
    att.clock_in(session, budi, branch.id, at=local_to_utc(d1, time(10, 12)))
    att.clock_out(session, budi, at=local_to_utc(d1, time(18)))
    [row] = att.report(session, branch.id, d1, d2)
    assert row.shifts == 2 and row.absences == 1
    assert row.late_count == 1 and row.late_minutes == 12
    assert row.worked_minutes == 7 * 60 + 48
    assert row.labor_cost == round((7 * 60 + 48) * 20000 / 60)
    assert row.attendance_rate == 50


def test_within_grace_is_not_late_and_overnight_shift(session):
    _fresh(session)
    budi, branch = _user(session, "Budi"), _branch(session)
    d = date(2026, 11, 6)
    shift = att.add_shift(session, budi.id, branch.id, d, time(18), time(2))  # ends after midnight
    assert att.shift_minutes(shift) == 8 * 60
    att.clock_in(session, budi, branch.id, at=local_to_utc(d, time(18, 4)))
    att.clock_out(session, budi, at=local_to_utc(d + timedelta(days=1), time(2)))
    [row] = att.report(session, branch.id, d, d)
    assert row.late_count == 0 and row.absences == 0
    assert row.days_worked == 1 and row.worked_minutes == 7 * 60 + 56


def test_times_are_stored_utc_and_shown_in_jakarta(session):
    _fresh(session)
    budi, branch = _user(session, "Budi"), _branch(session)
    entry = att.clock_in(session, budi, branch.id, at=local_to_utc(date(2026, 11, 2), time(9)))
    assert entry.clock_in.replace(tzinfo=timezone.utc).hour == 2  # WIB is UTC+7
    assert local(entry.clock_in).hour == 9


def test_manager_correction_needs_reason_and_is_audited(client, session):
    _fresh(session)
    budi, branch = _user(session, "Budi"), _branch(session)
    entry = att.clock_in(session, budi, branch.id, at=local_to_utc(date(2026, 11, 2), time(10)))
    rina = login(client, session, "Rina", "2222")
    r = client.post(f"/attendance/entries/{entry.id}", data={"clock_in": "2026-11-02T10:00",
                                                             "clock_out": "2026-11-02T22:00", "reason": ""})
    assert "reason is required" in r.text
    client.post(f"/attendance/entries/{entry.id}", data={"clock_in": "2026-11-02T10:00",
                                                         "clock_out": "2026-11-02T22:00", "reason": "forgot"})
    session.refresh(entry)
    assert entry.clock_out is not None and entry.edited_by == rina.id and entry.edit_reason == "forgot"


def test_roster_copy_last_week(client, session):
    _fresh(session)
    budi, branch = _user(session, "Budi"), _branch(session)
    login(client, session, "Rina", "2222")
    monday = today() - timedelta(days=today().weekday())
    client.post("/attendance/roster", data={"user_id": budi.id, "day": str(monday - timedelta(days=7)),
                                            "start": "10:00", "end": "18:00"})
    client.post("/attendance/roster/copy", data={"week": str(monday)})
    client.post("/attendance/roster/copy", data={"week": str(monday)})  # idempotent
    assert [s.day for s in att.roster(session, branch.id, monday, monday + timedelta(days=6))] == [monday]


def test_csv_export_and_permissions(client, session):
    login(client, session, "Budi", "1111")
    assert client.get("/attendance/report").status_code == 403
    client.post("/logout")
    login(client, session, "Owner", "1234")
    start, end = today() - timedelta(days=7), today()
    r = client.get(f"/attendance/report.csv?start={start}&end={end}")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    lines = r.text.strip().splitlines()
    assert lines[0].startswith("staff,role,days_worked") and len(lines) == 4  # demo: 3 staff
    for path in ["/attendance", "/attendance/roster", "/attendance/report", "/clock"]:
        assert client.get(path).status_code == 200, path
