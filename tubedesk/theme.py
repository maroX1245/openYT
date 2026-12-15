"""Theme & palette for TubeDesk (dark / light, live-switchable)."""
from __future__ import annotations

DARK = dict(
    BG="#0f0f0f",
    SIDEBAR="#0a0a0a",
    PANEL="#161616",
    CARD="#1d1d1d",
    CARD_HOVER="#282828",
    STROKE="#2f2f2f",
    TEXT="#f1f1f1",
    TEXT_DIM="#9d9d9d",
    ENTRY="#1a1a1a",
    DANGER="#ff5252",
    DANGER_HOVER="#d63c3c",
    OK="#3ecf72",
    WARN="#f5a623",
    THUMB_BG="#242424",
    TRACK="#333333",
    VIDEO_BG="#000000",
)

LIGHT = dict(
    BG="#f4f4f4",
    SIDEBAR="#ffffff",
    PANEL="#ffffff",
    CARD="#ffffff",
    CARD_HOVER="#ececec",
    STROKE="#dcdcdc",
    TEXT="#101010",
    TEXT_DIM="#5f5f5f",
    ENTRY="#efefef",
    DANGER="#d92b2b",
    DANGER_HOVER="#b71f1f",
    OK="#189a52",
    WARN="#c07a00",
    THUMB_BG="#e3e3e3",
    TRACK="#d6d6d6",
    VIDEO_BG="#000000",
)

ACCENTS = {
    "Red": "#ff0033",
    "Crimson": "#e0245e",
    "Orange": "#ff6a00",
    "Amber": "#f59e0b",
    "Green": "#10b981",
    "Blue": "#3b82f6",
    "Violet": "#8b5cf6",
}


def hex_shift(color: str, factor: float) -> str:
    c = color.lstrip("#")
    r, g, b = (int(c[i:i + 2], 16) for i in (0, 2, 4))
    r, g, b = (max(0, min(255, int(round(x * factor)))) for x in (r, g, b))
    return f"#{r:02x}{g:02x}{b:02x}"


class _Palette:
    pass


C = _Palette()
C.MODE = "dark"


def apply(mode: str = "dark", accent: str = "Red"):
    mode = "light" if str(mode).lower() == "light" else "dark"
    pal = LIGHT if mode == "light" else DARK
    for k, v in pal.items():
        setattr(C, k, v)
    acc = ACCENTS.get(accent, ACCENTS["Red"])
    C.MODE = mode
    C.ACCENT_NAME = accent if accent in ACCENTS else "Red"
    C.ACCENT = acc
    C.ACCENT_HOVER = hex_shift(acc, 0.8 if mode == "dark" else 0.86)
    C.ACCENT_SOFT = hex_shift(acc, 0.32) if mode == "dark" else hex_shift(acc, 2.4)
    C.ACCENT_TEXT = "#ffffff"


def font(size: int = 13, bold: bool = False):
    return ("Segoe UI", size, "bold" if bold else "normal")


apply()
