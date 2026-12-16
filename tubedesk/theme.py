"""Semantic palettes and in-place CustomTkinter color updates."""
from __future__ import annotations

import logging
import time
import weakref
from contextlib import contextmanager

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
_CUSTOMTK_COLOR_OPTIONS: dict[type, tuple[str, ...]] = {}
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


def _widget_color_options(widget, cget, *, stats=None, class_stats=None):
    customtk_class = next(
        (cls for cls in type(widget).__mro__ if cls.__module__.startswith("customtkinter.")),
        None,
    )
    if customtk_class is None:
        return _COLOR_OPTIONS
    # CustomTkinter's supported options are class-fixed; avoid probing rejected
    # Tk options on every widget during each theme change.
    cached = _CUSTOMTK_COLOR_OPTIONS.get(customtk_class)
    if cached is not None:
        return cached

    supported = []
    for option in _COLOR_OPTIONS:
        started = time.perf_counter() if stats is not None else 0.0
        if stats is not None:
            stats["color_cget_calls"] += 1
            class_stats["color_cget_calls"] += 1
        try:
            cget(option)
        except (AttributeError, KeyError, _TK_WIDGET_ERROR, ValueError):
            if stats is not None:
                stats["unsupported_color_options"] += 1
        else:
            supported.append(option)
        finally:
            if stats is not None:
                elapsed = time.perf_counter() - started
                stats["cget_seconds"] += elapsed
                class_stats["cget_seconds"] += elapsed

    result = tuple(supported)
    _CUSTOMTK_COLOR_OPTIONS[customtk_class] = result
    return result


@contextmanager
def batch_appearance_redraws(
    appearance_tracker,
    *,
    defer_redraw=None,
    deferred_draws: dict | None = None,
    tk_misc=None,
):
    """Coalesce CustomTkinter's per-widget draws into one in-place redraw pass.

    CustomTkinter's appearance callbacks update each widget and immediately draw
    it, flushing Tk idle tasks after every callback. TubeDesk also recolors each
    widget in place immediately after those callbacks. During that synchronous
    main-thread sequence, keep the callbacks' state/image side effects but defer
    ``_draw`` and ``update_idletasks``. Then draw visible widgets once and return
    hidden-view redraws for delivery when that existing view is shown again.
    """
    callbacks = tuple(getattr(appearance_tracker, "callback_list", ()) or ())
    deferred_draws = deferred_draws if deferred_draws is not None else {}
    stats = {
        "appearance_callbacks": len(callbacks),
        "widgets_with_deferred_draw": 0,
        "draws_flushed": 0,
        "draw_failures": 0,
        "idle_updates_deferred": 0,
        "hidden_draws_deferred": 0,
    }
    saved_draws = []
    seen_widgets = set()
    missing = object()

    def skip_draw(*_args, **_kwargs):
        return None

    def skip_idle_update(_widget):
        stats["idle_updates_deferred"] += 1
        return None

    misc = tk_misc if tk_misc is not None else (
        getattr(tk, "Misc", None) if tk is not None else None
    )
    original_update_idletasks = getattr(misc, "update_idletasks", None)
    idle_method_patched = False
    if callable(original_update_idletasks):
        try:
            misc.update_idletasks = skip_idle_update
            idle_method_patched = True
        except (AttributeError, TypeError):
            logger.debug("Could not defer CustomTkinter idle updates", exc_info=True)

    for callback in callbacks:
        original_callback = getattr(callback, "_theme_original_callback", callback)
        owner = getattr(original_callback, "__self__", None)
        if owner is None or id(owner) in seen_widgets:
            continue
        draw = getattr(owner, "_draw", None)
        if not callable(draw):
            continue
        instance_draw = getattr(owner, "__dict__", {}).get("_draw", missing)
        try:
            owner._draw = skip_draw
        except (AttributeError, TypeError):
            continue
        seen_widgets.add(id(owner))
        saved_draws.append((owner, draw, instance_draw))

    stats["widgets_with_deferred_draw"] = len(saved_draws)
    try:
        yield stats
    finally:
        if idle_method_patched:
            try:
                misc.update_idletasks = original_update_idletasks
            except (AttributeError, TypeError):
                logger.debug("Could not restore Tk idle updates", exc_info=True)

        # Restore every bound method before flushing any draw, so nested widget
        # drawing uses CustomTkinter's original implementation as well.
        for owner, _draw, instance_draw in saved_draws:
            try:
                if instance_draw is missing:
                    delattr(owner, "_draw")
                else:
                    owner._draw = instance_draw
            except (AttributeError, TypeError):
                logger.debug("Could not restore a CustomTkinter draw method", exc_info=True)

        for owner, draw, _instance_draw in saved_draws:
            page = None
            if callable(defer_redraw):
                try:
                    page = defer_redraw(owner)
                except Exception:  # noqa: BLE001 - a bad visibility probe must not block theme updates.
                    logger.debug("Could not identify a hidden theme widget", exc_info=True)
            if page:
                page_draws = deferred_draws.setdefault(page, {})
                try:
                    pending_draw = (weakref.ref(owner), weakref.WeakMethod(draw))
                except TypeError:
                    pending_draw = (lambda owner=owner: owner, lambda draw=draw: draw)
                page_draws[id(owner)] = pending_draw
                stats["hidden_draws_deferred"] += 1
                continue
            try:
                draw()
                stats["draws_flushed"] += 1
            except Exception:  # noqa: BLE001 - a widget may be closing while the theme is applied.
                stats["draw_failures"] += 1
                logger.debug("Could not flush a CustomTkinter theme redraw", exc_info=True)


def _recolor_widget_tree_fast(
    root, old: dict[str, str], new: dict[str, str], skip_subtrees: set[int] | None,
) -> int:
    """Production traversal without profiling counters or timing overhead."""
    changed = 0
    stack = [root]
    while stack:
        widget = stack.pop()
        if skip_subtrees and id(widget) in skip_subtrees:
            continue
        configure = getattr(widget, "configure", None)
        cget = getattr(widget, "cget", None)
        if callable(configure) and callable(cget):
            updates = {}
            for option in _widget_color_options(widget, cget):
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
    skip_subtrees: set[int] | None = None,
) -> int:
    """Reconfigure known semantic color options without destroying any widgets.

    CustomTkinter widgets accept creation-time color strings, so changing the
    global palette alone does not recolor them. This bounded tree walk updates
    those options in place. It intentionally leaves literal media/brand colors
    (for example the black video surface and thumbnail duration badge) alone.

    When ``stats`` is supplied, fill it with traversal and Tcl option-call counts
    and timings for the packaged GUI smoke test. The production path uses the
    original uninstrumented traversal. ``skip_subtrees`` defers hidden views
    until they become visible.
    """
    if stats is None:
        return _recolor_widget_tree_fast(root, old, new, skip_subtrees)

    changed = 0
    widgets_visited = 0
    color_cget_calls = 0
    unsupported_color_options = 0
    configure_calls = 0
    configure_failures = 0
    widgets_reconfigured = 0
    winfo_children_calls = 0
    cget_seconds = 0.0
    stats["color_cget_calls"] = 0
    stats["unsupported_color_options"] = 0
    stats["cget_seconds"] = 0.0
    color_mapping_seconds = 0.0
    configure_seconds = 0.0
    child_lookup_seconds = 0.0
    widget_classes = {}
    stack = [root]
    while stack:
        widget = stack.pop()
        if skip_subtrees and id(widget) in skip_subtrees:
            continue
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
            options = _widget_color_options(
                widget, cget, stats=stats, class_stats=class_stats,
            )
            for option in options:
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
        "color_cget_calls": color_cget_calls + stats["color_cget_calls"],
        "unsupported_color_options": unsupported_color_options + stats["unsupported_color_options"],
        "configure_calls": configure_calls,
        "configure_failures": configure_failures,
        "widgets_reconfigured": widgets_reconfigured,
        "properties_reconfigured": changed,
        "winfo_children_calls": winfo_children_calls,
        "cget_seconds": cget_seconds + stats["cget_seconds"],
        "color_mapping_seconds": color_mapping_seconds,
        "configure_seconds": configure_seconds,
        "child_lookup_seconds": child_lookup_seconds,
        "widget_classes": widget_classes,
    })
    return changed


def font(size: int = 13, bold: bool = False):
    return ("Segoe UI", size, "bold" if bold else "normal")


apply()
