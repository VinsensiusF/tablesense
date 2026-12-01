"""Direct printing to network thermal printers (ESC/POS over TCP port 9100).

Almost every receipt and kitchen printer sold for restaurants (Epson TM series, Xprinter,
Rongta, ...) speaks ESC/POS and accepts raw bytes on port 9100 once it has a LAN address.
Printing straight from the server means no print dialog, no driver on each tablet, and it
keeps working on a branch server during an internet outage.
"""
import socket
import unicodedata
from datetime import datetime

from .config import settings
from .money import format_money
from .timeutil import fmt

ESC, GS = b"\x1b", b"\x1d"


class PrinterError(Exception):
    pass


def _ascii(text: str) -> str:
    """Thermal printers ship with limited code pages; fold accents and symbols to ASCII."""
    text = text.replace("×", "x").replace("−", "-").replace("–", "-").replace("€", "EUR").replace("·", "-")
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()


class Ticket:
    """A tiny ESC/POS document builder."""

    def __init__(self, width: int | None = None):
        self.width = width or settings.printer_width
        self.buf = bytearray(ESC + b"@")  # initialise

    def raw(self, data: bytes) -> "Ticket":
        self.buf += data
        return self

    def align(self, how: str) -> "Ticket":
        return self.raw(ESC + b"a" + bytes([{"left": 0, "center": 1, "right": 2}[how]]))

    def bold(self, on: bool = True) -> "Ticket":
        return self.raw(ESC + b"E" + bytes([1 if on else 0]))

    def big(self, on: bool = True) -> "Ticket":
        return self.raw(GS + b"!" + bytes([0x11 if on else 0]))  # double width and height

    def text(self, line: str = "") -> "Ticket":
        return self.raw(_ascii(line).encode("ascii") + b"\n")

    def pair(self, left: str, right: str, width: int | None = None) -> "Ticket":
        width = width or self.width
        left, right = _ascii(left), _ascii(right)
        room = width - len(right) - 1
        if len(left) > room:  # wrap long names, amount on the last line
            while len(left) > room:
                self.text(left[:width])
                left = left[width:]
        return self.text(left + " " * (width - len(left) - len(right)) + right)

    def rule(self, char: str = "-") -> "Ticket":
        return self.text(char * self.width)

    def cut(self) -> bytes:
        self.raw(b"\n\n\n" + GS + b"V\x41\x03")  # feed and partial cut
        return bytes(self.buf)


def receipt(order, branch, lines, payments, table=None, cashier: str = "") -> bytes:
    t = Ticket()
    t.align("center").bold().big().text(settings.business_name).big(False).bold(False)
    t.text(branch.name)
    if branch.address:
        t.text(branch.address)
    t.align("left").rule()
    t.text(f"Order #{order.id}" + (f"  Table {table.name}" if table else "  Takeaway"))
    t.text(fmt(order.closed_at or order.created_at, "%Y-%m-%d %H:%M") + (f"  {cashier}" if cashier else ""))
    t.rule()
    for line in lines:
        t.pair(f"{line.qty}x {line.name}", format_money(line.unit_price * line.qty, False))
        if line.modifiers:
            t.text(f"   {line.modifiers}")
    t.rule()
    from .services.campaigns import detail

    for promo in detail(order):
        t.pair(promo["name"], "-" + format_money(promo["amount"], False))
    if order.discount:
        t.pair("Discount", "-" + format_money(order.discount, False))
    t.pair("Subtotal", format_money(order.subtotal, False))
    if order.service_charge:
        t.pair("Service", format_money(order.service_charge, False))
    t.pair(settings.tax_label + (" (incl.)" if settings.tax_inclusive else ""), format_money(order.tax, False))
    t.bold().pair("TOTAL", format_money(order.total)).bold(False)
    change = 0
    for p in payments:
        shown = p.tendered if p.method.value == "cash" and p.tendered and p.amount > 0 else p.amount
        t.pair(p.method.value.upper() + (" REFUND" if p.amount < 0 else ""), format_money(shown, False))
        if p.tip > 0:
            t.pair("Tip, thank you!", format_money(p.tip, False))
        change += p.change
    if change:
        t.pair("Change", format_money(change, False))
    t.rule().align("center")
    if order.status.value == "void":
        t.text("*** VOID ***")
    elif order.status.value == "refunded":
        t.text("*** REFUNDED ***")
        t.text(fmt(order.refunded_at, "%Y-%m-%d %H:%M") + (f"  {order.refund_reason}" if order.refund_reason else ""))
    else:
        t.text(settings.receipt_footer)
    return t.cut()


def kitchen_ticket(order, lines, table=None, waiter: str = "") -> bytes:
    t = Ticket()
    t.big().bold().text(f"Table {table.name}" if table else f"TAKEAWAY #{order.id}").bold(False).big(False)
    t.text(f"#{order.id}  {datetime.now().astimezone():%H:%M}" + (f"  {waiter}" if waiter else ""))
    t.rule("=")
    for line in lines:
        t.big().text(f"{line.qty} {line.name}").big(False)
        if line.modifiers:
            t.text(f"  > {line.modifiers}")
        if line.note:
            t.bold().text(f"  ! {line.note}").bold(False)
    t.rule("=")
    return t.cut()


def send(address: str, data: bytes, timeout: float = 3.0) -> None:
    """Send raw bytes to 'host:port' (port defaults to 9100)."""
    host, _, port = address.strip().rpartition(":") if ":" in address else (address.strip(), "", "9100")
    try:
        with socket.create_connection((host, int(port or 9100)), timeout=timeout) as s:
            s.sendall(data)
    except OSError as exc:
        raise PrinterError(f"Printer {address} not reachable ({exc.strerror or exc})") from exc
