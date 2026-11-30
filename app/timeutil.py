"""Timezone helpers. The DB stores UTC; people think in restaurant local time."""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from .config import settings


def tz() -> ZoneInfo:
    return ZoneInfo(settings.timezone)


def as_utc(dt: datetime) -> datetime:
    # SQLite hands back naive datetimes; everything we store is UTC.
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def local(dt: datetime | None) -> datetime | None:
    return as_utc(dt).astimezone(tz()) if dt else None


def fmt(dt: datetime | None, pattern: str = "%Y-%m-%d %H:%M") -> str:
    return local(dt).strftime(pattern) if dt else ""


def now_local() -> datetime:
    return datetime.now(tz())


def today() -> date:
    return now_local().date()


def local_to_utc(day: date, at: time) -> datetime:
    return datetime.combine(day, at, tzinfo=tz()).astimezone(timezone.utc)


def day_bounds_utc(start: date, end: date) -> tuple[datetime, datetime]:
    """UTC range covering local days start..end inclusive."""
    return local_to_utc(start, time(0)), local_to_utc(end + timedelta(days=1), time(0))


def week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def minutes(delta: timedelta) -> int:
    return int(delta.total_seconds() // 60)


def hm(total_minutes: int) -> str:
    sign = "-" if total_minutes < 0 else ""
    h, m = divmod(abs(int(total_minutes)), 60)
    return f"{sign}{h}h {m:02d}m"
