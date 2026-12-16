"""Semantic palettes and in-place CustomTkinter color updates."""
from __future__ import annotations

import logging
import time

try:
    import tkinter as tk
except ImportError:
    tk = None

logger = logging.getLogger(__name__)
_TK_WIDGET_ERROR = tk.TclError if tk is not None else Exception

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

_COLOR_OPTIONS = (
    "fg_color", "text_color", "hover_color", "border_color",
    "placeholder_text_color", "button_color", "button_hover_color",
    "progress_color", "scrollbar_fg_color", "scrollbar_button_color",
    "scrollbar_button_hover_color", "unselected_color", "unselected_hover_color",
    "selected_color", "selected_hover_color", "dropdown_fg_color",
    "dropdown_text_color", "dropdown_hover_color", "checkmark_color",
)
_BACKGROUND_OPTIONS = {
    "fg_color", "hover_color", "border_color", "button_color", "button_hover_color",
    "progress_color", "scrollbar_fg_color", "scrollbar_button_color",
    "scrollbar_button_hover_color", "unselected_color", "unselected_hover_color",
    "selected_color", "selected_hover_color", "dropdown_fg_color", "dropdown_hover_color",
}


class _Palette:
    pass


C = _Palette()
C.MODE = "dark"


def hex_shift(color: str, factor: float) -> str:
    c = color.lstrip("#")
    r, g, b = (int(c[i:i + 2], 16) for i in (0, 2, 4))
    r, g, b = (max(0, min(255, int(round(x * factor)))) for x in (r, g, b))
    return f"#{r:02x}{g:02x}{b:02x}"


def snapshot() -> dict[str, str]:
    """Capture the current semantic tokens before changing the global palette."""
    fields = set(DARK) | {
        "ACCENT", "ACCENT_HOVER", "ACCENT_SOFT", "ACCENT_TEXT", "ACCENT_NAME",
    }
    return {name: getattr(C, name) for name in fields if hasattr(C, name)}


def apply(mode: str = "dark", accent: str = "Red") -> None:
    mode = "light" if str(mode).lower() == "light" else "dark"
    palette = LIGHT if mode == "light" else DARK
    for key, value in palette.items():
        setattr(C, key, value)
    accent_name = accent if accent in ACCENTS else "Red"
    accent_color = ACCENTS[accent_name]
    C.MODE = mode
    C.ACCENT_NAME = accent_name
    C.ACCENT = accent_color
    C.ACCENT_HOVER = hex_shift(accent_color, 0.8 if mode == "dark" else 0.86)
    C.ACCENT_SOFT = hex_shift(accent_color, 0.32) if mode == "dark" else hex_shift(accent_color, 2.4)
    C.ACCENT_TEXT = "#ffffff"


def _color_for(value, option: str, old: dict[str, str], new: dict[str, str]):
    if isinstance(value, tuple) and len(value) == 2:
        mapped = tuple(_color_for(item, option, old, new) for item in value)
        return mapped if mapped != value else value
    if not isinstance(value, str) or value in ("", "transparent", "system"):
        return value

    matches = [name for name, color in old.items() if color.lower() == value.lower()]
    if not matches:
        return value
    # White is both the Light palette's card/sidebar/panel and the fixed
    # foreground used on accent buttons. Preserve semantic foreground tokens;
    # reset the two shell containers explicitly in TubeDeskApp.apply_theme().
    if option in {"text_color", "placeholder_text_color", "dropdown_text_color", "checkmark_color"}:
        for preferred in (
            "TEXT", "TEXT_DIM", "ACCENT_TEXT", "ACCENT", "ACCENT_HOVER",
            "DANGER", "DANGER_HOVER", "OK", "WARN",
        ):
            if preferred in matches:
                return new.get(preferred, value)
        return value
    if len(matches) == 1:
        return new.get(matches[0], value)
    if option in _BACKGROUND_OPTIONS:
        for preferred in ("CARD", "ENTRY", "BG", "SIDEBAR", "PANEL", "TRACK", "THUMB_BG"):
            if preferred in matches:
                return new.get(preferred, value)
    # Ambiguous non-background colors are safer unchanged than guessed.
    return value


def _recolor_widget_tree_fast(root, old: dict[str, str], new: dict[str, str]) -> int:
    """Production traversal without profiling counters or timing overhead."""
    changed = 0
    stack = [root]
    while stack:
        widget = stack.pop()
        configure = getattr(widget, "configure", None)
        cget = getattr(widget, "cget", None)
        if callable(configure) and callable(cget):
            updates = {}
            for option in _COLOR_OPTIONS:
                try:
                    current = cget(option)
                    target = _color_for(current, option, old, new)
                    if target != current:
                        updates[option] = target
                except (AttributeError, KeyError, _TK_WIDGET_ERROR, ValueError):
                    # CTk widgets reject color options that are not supported by
                    # their particular widget class.
                    continue
            if updates:
                try:
                    configure(**updates)
                    changed += len(updates)
                except (_TK_WIDGET_ERROR, ValueError):
                    # A widget may be closing or reject a stale option; continue
                    # recoloring its siblings without masking unrelated errors.
                    logger.debug("Could not recolor one widget", exc_info=True)
        try:
            children = widget.winfo_children()
        except (AttributeError, _TK_WIDGET_ERROR):
            children = ()
        stack.extend(children)
    return changed


def recolor_widget_tree(
    root,
    old: dict[str, str],
    new: dict[str, str],
    *,
    stats: dict[str, object] | None = None,
) -> int:
    """Reconfigure known semantic color options without destroying any widgets.

    CustomTkinter widgets accept creation-time color strings, so changing the
    global palette alone does not recolor them. This bounded tree walk updates
    those options in place. It intentionally leaves literal media/brand colors
    (for example the black video surface and thumbnail duration badge) alone.

    When ``stats`` is supplied, fill it with traversal and Tcl option-call counts
    and timings for the packaged GUI smoke test. The production path uses the
    original uninstrumented traversal.
    """
    if stats is None:
        return _recolor_widget_tree_fast(root, old, new)

    changed = 0
    widgets_visited = 0
    color_cget_calls = 0
    unsupported_color_options = 0
    configure_calls = 0
    configure_failures = 0
    widgets_reconfigured = 0
    winfo_children_calls = 0
    cget_seconds = 0.0
    color_mapping_seconds = 0.0
    configure_seconds = 0.0
    child_lookup_seconds = 0.0
    widget_classes = {}
    stack = [root]
    while stack:
        widget = stack.pop()
        widgets_visited += 1
        widget_class = type(widget).__name__
        class_stats = widget_classes.setdefault(widget_class, {
            "widgets_visited": 0, "color_cget_calls": 0, "cget_seconds": 0.0,
            "configure_calls": 0, "configure_seconds": 0.0,
            "winfo_children_calls": 0, "child_lookup_seconds": 0.0,
        })
        class_stats["widgets_visited"] += 1
        configure = getattr(widget, "configure", None)
        cget = getattr(widget, "cget", None)
        if callable(configure) and callable(cget):
            updates = {}
            for option in _COLOR_OPTIONS:
                try:
                    color_cget_calls += 1
                    class_stats["color_cget_calls"] += 1
                    cget_started = time.perf_counter()
                    try:
                        current = cget(option)
                    finally:
                        cget_elapsed = time.perf_counter() - cget_started
                        cget_seconds += cget_elapsed
                        class_stats["cget_seconds"] += cget_elapsed
                    mapping_started = time.perf_counter()
                    target = _color_for(current, option, old, new)
                    color_mapping_seconds += time.perf_counter() - mapping_started
                    if target != current:
                        updates[option] = target
                except (AttributeError, KeyError, _TK_WIDGET_ERROR, ValueError):
                    unsupported_color_options += 1
                    # CTk widgets reject color options that are not supported by
                    # their particular widget class.
                    continue
            if updates:
                configure_calls += 1
                widgets_reconfigured += 1
                configure_started = time.perf_counter()
                try:
                    configure(**updates)
                    changed += len(updates)
                except (_TK_WIDGET_ERROR, ValueError):
                    configure_failures += 1
                    # A widget may be closing or reject a stale option; continue
                    # recoloring its siblings without masking unrelated errors.
                    logger.debug("Could not recolor one widget", exc_info=True)
                finally:
                    configure_elapsed = time.perf_counter() - configure_started
                    configure_seconds += configure_elapsed
                    class_stats["configure_calls"] += 1
                    class_stats["configure_seconds"] += configure_elapsed
        winfo_children_calls += 1
        class_stats["winfo_children_calls"] += 1
        children_started = time.perf_counter()
        try:
            children = widget.winfo_children()
        except (AttributeError, _TK_WIDGET_ERROR):
            children = ()
        finally:
            children_elapsed = time.perf_counter() - children_started
            child_lookup_seconds += children_elapsed
            class_stats["child_lookup_seconds"] += children_elapsed
        stack.extend(children)
    stats.update({
        "widgets_visited": widgets_visited,
        "color_cget_calls": color_cget_calls,
        "unsupported_color_options": unsupported_color_options,
        "configure_calls": configure_calls,
        "configure_failures": configure_failures,
        "widgets_reconfigured": widgets_reconfigured,
        "properties_reconfigured": changed,
        "winfo_children_calls": winfo_children_calls,
        "cget_seconds": cget_seconds,
        "color_mapping_seconds": color_mapping_seconds,
        "configure_seconds": configure_seconds,
        "child_lookup_seconds": child_lookup_seconds,
        "widget_classes": widget_classes,
    })
    return changed


def font(size: int = 13, bold: bool = False):
    return ("Segoe UI", size, "bold" if bold else "normal")


apply()
