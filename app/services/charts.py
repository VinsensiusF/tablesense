"""Tiny server-side SVG column charts: no JS library, works offline.

Single series, so one hue and no legend (the card title names the series).
Columns <= 24px wide, 4px rounded top, square at the baseline, hairline gridlines.
"""
from dataclasses import dataclass

from ..money import format_money

WIDTH, HEIGHT = 640, 200
PAD_L, PAD_R, PAD_T, PAD_B = 56, 8, 12, 24


@dataclass
class Bar:
    x: float
    y: float
    w: float
    h: float
    label: str
    tooltip: str
    show_label: bool
    path: str


def _nice_max(v: float) -> float:
    if v <= 0:
        return 1
    import math

    exp = 10 ** math.floor(math.log10(v))
    for m in (1, 2, 2.5, 5, 10):
        if v <= m * exp:
            return m * exp
    return 10 * exp


def _compact(v: float) -> str:
    for div, suf in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(v) >= div:
            n = v / div
            return f"{n:.0f}{suf}" if n == int(n) else f"{n:.1f}{suf}"
    return f"{v:.0f}"


def _rounded_top(x: float, y: float, w: float, h: float, r: float = 4) -> str:
    r = min(r, w / 2, h)
    if h <= 0:
        return ""
    return (f"M{x:.1f},{y + h:.1f} V{y + r:.1f} Q{x:.1f},{y:.1f} {x + r:.1f},{y:.1f} "
            f"H{x + w - r:.1f} Q{x + w:.1f},{y:.1f} {x + w:.1f},{y + r:.1f} V{y + h:.1f} Z")


def column_chart(points: list[tuple[str, int, str]], label_every: int = 1, money_values: bool = True) -> dict:
    """points: (axis label, value in minor units, tooltip heading)."""
    from ..config import settings

    scale = 10 ** settings.currency_decimals if money_values else 1
    values = [v / scale for _, v, _ in points]
    top = _nice_max(max(values, default=0))
    plot_w, plot_h = WIDTH - PAD_L - PAD_R, HEIGHT - PAD_T - PAD_B
    slot = plot_w / max(len(points), 1)
    bar_w = min(24, slot - 2)  # 2px surface gap minimum between neighbours
    bars = []
    for i, ((label, raw, heading), v) in enumerate(zip(points, values, strict=True)):
        h = v / top * plot_h if top else 0
        x = PAD_L + i * slot + (slot - bar_w) / 2
        y = PAD_T + plot_h - h
        tip = f"{heading}: {format_money(raw) if money_values else raw}"
        bars.append(Bar(x, y, bar_w, h, label, tip, i % label_every == 0, _rounded_top(x, y, bar_w, h)))
    ticks = [{"y": PAD_T + plot_h - plot_h * f, "label": _compact(top * f)} for f in (0, 0.5, 1)]
    return {"w": WIDTH, "h": HEIGHT, "bars": bars, "ticks": ticks, "base_y": PAD_T + plot_h,
            "x0": PAD_L, "x1": WIDTH - PAD_R, "slot": slot, "label_y": HEIGHT - 6,
            "empty": not any(values)}
