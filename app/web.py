from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

from .config import settings
from .money import format_money

BASE_DIR = Path(__file__).resolve().parent

templates = Jinja2Templates(directory=BASE_DIR / "templates")


def format_qty(value) -> str:
    """0.150 -> '0.15', 2.000 -> '2'."""
    from decimal import Decimal

    d = Decimal(str(value or 0)).normalize()
    return f"{d:f}"


from .timeutil import fmt, hm  # noqa: E402

templates.env.globals.update(money=format_money, qty=format_qty, settings=settings, fmt=fmt, hm=hm)


def back_to(request: Request, default: str) -> str:
    """Where to send the user after a form post: the page they came from. Only the path of
    the Referer is kept, so a link from another site can't turn this into an open redirect."""
    from urllib.parse import urlsplit

    ref = urlsplit(request.headers.get("referer") or "")
    path = (ref.path or "") + (f"?{ref.query}" if ref.query else "")
    return path if path.startswith("/") and not path.startswith("//") and "\\" not in path else default


def flash(request: Request, message: str, kind: str = "info") -> None:
    request.session.setdefault("flash", []).append({"msg": message, "kind": kind})


def pop_flashes(request: Request) -> list[dict]:
    return request.session.pop("flash", [])


templates.env.globals["pop_flashes"] = pop_flashes


def _promos(order) -> list[dict]:
    from .services.campaigns import detail

    return detail(order)


templates.env.globals["promos"] = _promos

from .i18n import LANGUAGES, current_lang, t  # noqa: E402

templates.env.globals.update(t=t, current_lang=current_lang, LANGUAGES=LANGUAGES)


def sync_banner() -> dict | None:
    """Node mode only: a one-line connection status shown on every page."""
    if settings.mode != "node":
        return None
    from sqlmodel import Session

    from . import sync
    from .db import engine

    with Session(engine) as s:
        st = sync.status(s)
    if not st["configured"]:
        return {"kind": "warn", "text": "Branch server isn't connected to HQ yet (see Sync)."}
    if st["online"] and not st["pending"]:
        return None
    if st["online"]:
        return {"kind": "info", "text": f"Sending {st['pending']} change(s) to HQ…"}
    since = st["oldest_pending"]
    return {"kind": "warn", "text": f"Offline from HQ. Everything keeps working here; {st['pending']} change(s) "
                                    f"will sync automatically" + (f" (waiting since {fmt(since, '%H:%M')})." if since else ".")}


templates.env.globals["sync_banner"] = sync_banner
