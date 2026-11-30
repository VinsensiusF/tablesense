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


def flash(request: Request, message: str, kind: str = "info") -> None:
    request.session.setdefault("flash", []).append({"msg": message, "kind": kind})


def pop_flashes(request: Request) -> list[dict]:
    return request.session.pop("flash", [])


templates.env.globals["pop_flashes"] = pop_flashes
