"""Bookings and the walk-in waitlist.

Guests are messaged through WhatsApp click-to-chat links (https://wa.me/<number>?text=...):
the host taps the button, WhatsApp opens with the message ready, and they press send.
No WhatsApp Business API account, fees or template approval needed.
"""
import re
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

from sqlmodel import Session, select

from ..config import settings
from ..models import DiningTable, OrderType, Reservation, ReservationKind, ReservationStatus, User
from ..timeutil import as_utc, day_bounds_utc, fmt, minutes
from . import orders as svc
from .errors import POSError

TABLE_MINUTES = 90  # how long a booking holds its table
OPEN = (ReservationStatus.booked, ReservationStatus.waiting, ReservationStatus.notified)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def wa_number(phone: str) -> str:
    """'0812-3456 789' -> '628123456789' (international, digits only), as wa.me wants."""
    digits = re.sub(r"\D", "", phone or "")
    if phone.strip().startswith("+"):
        return digits
    if digits.startswith("00"):
        return digits[2:]
    if digits.startswith("0"):
        return settings.phone_country_code + digits[1:]
    return digits


def wa_link(phone: str, text: str) -> str | None:
    number = wa_number(phone)
    return f"https://wa.me/{number}?text={quote(text)}" if len(number) >= 8 else None


def _clean(name: str, party: int) -> tuple[str, int]:
    name = name.strip()
    if not name:
        raise POSError("A name is required")
    if not 1 <= party <= 100:
        raise POSError("Party size must be between 1 and 100")
    return name, party


def _check_table(session: Session, branch_id: int, table_id: int | None, at: datetime, skip_id: int | None = None
                 ) -> None:
    if table_id is None:
        return
    table = session.get(DiningTable, table_id)
    if not table or table.branch_id != branch_id:
        raise POSError("Table not found")
    window = timedelta(minutes=TABLE_MINUTES)
    for r in session.exec(select(Reservation).where(Reservation.table_id == table_id,
                                                    Reservation.status == ReservationStatus.booked)):
        if r.id != skip_id and abs(as_utc(r.at) - at) < window:
            raise POSError(f"Table {table.name} is already booked for {r.name} at {fmt(r.at, '%H:%M')}")


def add_booking(session: Session, branch_id: int, user: User | None, name: str, phone: str, party: int,
                at: datetime, table_id: int | None = None, note: str = "") -> Reservation:
    name, party = _clean(name, party)
    at = as_utc(at)
    if at < _now() - timedelta(hours=1):
        raise POSError("That time has already passed")
    _check_table(session, branch_id, table_id, at)
    r = Reservation(branch_id=branch_id, kind=ReservationKind.booking, status=ReservationStatus.booked, name=name,
                    phone=phone.strip(), party_size=party, at=at, table_id=table_id, note=note.strip(),
                    user_id=user.id if user else None)
    session.add(r)
    session.commit()
    session.refresh(r)
    return r


def add_walkin(session: Session, branch_id: int, user: User | None, name: str, phone: str, party: int,
               quoted_minutes: int = 0, note: str = "") -> Reservation:
    name, party = _clean(name, party)
    r = Reservation(branch_id=branch_id, kind=ReservationKind.waitlist, status=ReservationStatus.waiting, name=name,
                    phone=phone.strip(), party_size=party, at=_now(), quoted_minutes=max(quoted_minutes, 0),
                    note=note.strip(), user_id=user.id if user else None)
    session.add(r)
    session.commit()
    session.refresh(r)
    return r


def notify(session: Session, r: Reservation) -> None:
    if r.status not in OPEN:
        raise POSError("This guest is no longer waiting")
    if r.kind == ReservationKind.waitlist:
        r.status = ReservationStatus.notified
    r.notified_at = _now()
    session.add(r)
    session.commit()


def seat(session: Session, r: Reservation, table_id: int | None, user: User) -> int:
    """Seat the party: opens (or joins) the table's bill. Returns the order id."""
    if r.status not in OPEN:
        raise POSError("This guest was already seated or removed")
    table_id = table_id or r.table_id
    if not table_id:
        raise POSError("Pick a table")
    table = session.get(DiningTable, table_id)
    if not table or table.branch_id != r.branch_id:
        raise POSError("Table not found")
    if svc.open_table_order(session, table_id):
        raise POSError(f"Table {table.name} still has an open bill")
    order = svc.create_order(session, user, r.branch_id, OrderType.dine_in, table_id, r.party_size)
    if r.note:
        order.note = r.note
        session.add(order)
    r.status, r.table_id, r.order_id, r.seated_at = ReservationStatus.seated, table_id, order.id, _now()
    session.add(r)
    session.commit()
    return order.id


def close(session: Session, r: Reservation, status: ReservationStatus) -> None:
    if status not in (ReservationStatus.no_show, ReservationStatus.cancelled):
        raise POSError("Unknown status")
    if r.status not in OPEN:
        raise POSError("This guest was already seated or removed")
    r.status = status
    session.add(r)
    session.commit()


def bookings_on(session: Session, branch_id: int, day: date) -> list[Reservation]:
    lo, hi = day_bounds_utc(day, day)
    return list(session.exec(select(Reservation).where(
        Reservation.branch_id == branch_id, Reservation.kind == ReservationKind.booking,
        Reservation.at >= lo, Reservation.at < hi).order_by(Reservation.at)))


def waitlist(session: Session, branch_id: int) -> list[Reservation]:
    since = _now() - timedelta(hours=12)
    return list(session.exec(select(Reservation).where(
        Reservation.branch_id == branch_id, Reservation.kind == ReservationKind.waitlist,
        Reservation.status.in_([ReservationStatus.waiting, ReservationStatus.notified]),
        Reservation.at >= since).order_by(Reservation.at)))


def upcoming_by_table(session: Session, branch_id: int, within_minutes: int = 120) -> dict[int, Reservation]:
    """Tables with a booking starting soon (or a guest running a little late), for the floor plan."""
    now = _now()
    rows = session.exec(select(Reservation).where(
        Reservation.branch_id == branch_id, Reservation.status == ReservationStatus.booked,
        Reservation.table_id.is_not(None), Reservation.at >= now - timedelta(minutes=30),
        Reservation.at <= now + timedelta(minutes=within_minutes)).order_by(Reservation.at))
    out: dict[int, Reservation] = {}
    for r in rows:
        out.setdefault(r.table_id, r)
    return out


def average_wait(session: Session, branch_id: int) -> int | None:
    """Actual minutes from joining the waitlist to being seated, today: helps quote honestly."""
    since = _now() - timedelta(hours=12)
    waits = [minutes(as_utc(r.seated_at) - as_utc(r.at)) for r in session.exec(select(Reservation).where(
        Reservation.branch_id == branch_id, Reservation.kind == ReservationKind.waitlist,
        Reservation.status == ReservationStatus.seated, Reservation.at >= since)) if r.seated_at]
    return round(sum(waits) / len(waits)) if waits else None


def waited(r: Reservation) -> int:
    return minutes(_now() - as_utc(r.at))
