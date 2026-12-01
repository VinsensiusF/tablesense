"""Money helpers.

All amounts are stored as integers in the currency's minor unit (cents for EUR,
whole rupiah for IDR with TS_CURRENCY_DECIMALS=0). Floats can't represent 0.10
exactly, so 0.1 + 0.2 != 0.3; integers never drift.
"""
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from .config import settings


class MoneyError(ValueError):
    pass


# Money columns are 32-bit integers on PostgreSQL. Anything bigger is a typo (an extra
# "000", or "1e12") and would otherwise crash the request with a database error.
MAX_MINOR = 2_147_483_647


def round_half_up(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def to_minor(text: str | int | float, decimals: int | None = None) -> int:
    """Parse user input like 'Rp 25.000' (IDR) or '12,50' into minor units,
    using the configured thousands/decimal separators."""
    decimals = settings.currency_decimals if decimals is None else decimals
    raw = str(text).strip().replace(" ", "").replace(settings.currency_symbol, "")
    if not raw:
        raise MoneyError("Amount is required")
    if isinstance(text, str):
        raw = raw.replace(settings.thousands_separator, "").replace(settings.decimal_separator, ".")
    try:
        value = Decimal(raw)
    except InvalidOperation as exc:
        raise MoneyError(f"Invalid amount: {text!r}") from exc
    if not value.is_finite():
        raise MoneyError(f"Invalid amount: {text!r}")
    scaled = value.scaleb(decimals)
    if abs(scaled) > MAX_MINOR:
        raise MoneyError("Amount is too large")
    return round_half_up(scaled)


def format_money(minor: int | None, with_currency: bool = True) -> str:
    minor = minor or 0
    decimals = settings.currency_decimals
    value = Decimal(minor).scaleb(-decimals)
    text = f"{value:,.{decimals}f}"  # e.g. 1,234.50
    text = text.replace(",", "\x00").replace(".", settings.decimal_separator).replace("\x00", settings.thousands_separator)
    return f"{settings.currency_symbol} {text}" if with_currency else text


def compute_totals(
    line_total: int, discount: int, tax_rate: float, inclusive: bool, service_rate: float = 0.0
) -> tuple[int, int, int, int]:
    """Return (subtotal, service_charge, tax, total) in minor units.

    inclusive=False (e.g. Indonesia): menu prices are net.
        service = net * service_rate; tax = (net + service) * tax_rate; total = net + service + tax
    inclusive=True (e.g. EU): menu prices already contain tax, so tax is carved out of the gross;
        any service charge is computed on the net and added on top, untaxed.
    """
    gross = max(line_total - max(discount, 0), 0)
    rate = Decimal(str(tax_rate))
    srate = Decimal(str(service_rate))
    if inclusive:
        tax = round_half_up(Decimal(gross) * rate / (1 + rate))
        net = gross - tax
        service = round_half_up(Decimal(net) * srate)
        return net, service, tax, gross + service
    service = round_half_up(Decimal(gross) * srate)
    tax = round_half_up(Decimal(gross + service) * rate)
    return gross, service, tax, gross + service + tax
