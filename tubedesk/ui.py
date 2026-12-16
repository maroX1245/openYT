"""Small shared UI building blocks for TubeDesk."""
from __future__ import annotations

import logging
import tkinter as tk

import customtkinter as ctk

from .notifications import show_native_update_toast
from .theme import C, font

logger = logging.getLogger(__name__)


def _register_theme_window(app, window):
    try:
        windows = getattr(app, "_theme_windows", None)
        if windows is None:
            windows = []
            app._theme_windows = windows
        if window not in windows:
            windows.append(window)

            def forget_window(event, target=window, owner=app):
                if event.widget is not target:
                    return
                try:
                    owner._theme_windows.remove(target)
                except (AttributeError, ValueError):
                    pass

            window.bind("<Destroy>", forget_window, add="+")
    except Exception:
        logger.debug("Could not register an auxiliary theme window", exc_info=True)


def HLine(master, **kw):
    args = {"height": 1, "fg_color": C.STROKE, "corner_radius": 0}
    args.update(kw)
    return ctk.CTkFrame(master, **args)


def button(master, text, command=None, kind="ghost", height=32, width=None, font_size=13, **kw):
    """kind: primary | ghost | subtle | danger | success"""
    if kind == "primary":
        fg, hov, txt = C.ACCENT, C.ACCENT_HOVER, C.ACCENT_TEXT
    elif kind == "danger":
        fg, hov, txt = C.DANGER, C.DANGER_HOVER, "#ffffff"
    elif kind == "success":
        fg, hov, txt = C.OK, C.OK, "#ffffff"
    elif kind == "subtle":
        fg, hov, txt = "transparent", C.CARD_HOVER, C.TEXT_DIM
    else:
        fg, hov, txt = C.CARD, C.CARD_HOVER, C.TEXT
    args = dict(
        text=text, command=command, height=height,
        fg_color=fg, hover_color=hov, text_color=txt,
        corner_radius=8, border_width=0,
        font=font(font_size, bold=(kind in ("primary", "danger", "success"))),
    )
    args["width"] = width if width is not None else 1
    args.update(kw)
    return ctk.CTkButton(master, **args)


def pill(master, text, fg=None, txt=None, size=11):
    return ctk.CTkLabel(
        master, text=text, font=font(size, bold=True),
        fg_color=fg or C.CARD, text_color=txt or C.TEXT_DIM,
        corner_radius=10, padx=8, height=22,
    )


def card(master, **kw):
    args = dict(fg_color=C.CARD, corner_radius=12, border_width=1, border_color=C.STROKE)
    args.update(kw)
    return ctk.CTkFrame(master, **args)


def entry(master, placeholder="", **kw):
    args = dict(
        placeholder_text=placeholder, fg_color=C.ENTRY, border_color=C.STROKE,
        border_width=1, text_color=C.TEXT, placeholder_text_color=C.TEXT_DIM,
        corner_radius=8, height=36, font=font(13),
    )
    args.update(kw)
    return ctk.CTkEntry(master, **args)


def section_title(master, text):
    return ctk.CTkLabel(master, text=text, font=font(15, bold=True), text_color=C.TEXT, anchor="w")


def muted(master, text, size=12, **kw):
    return ctk.CTkLabel(master, text=text, font=font(size), text_color=C.TEXT_DIM, anchor="w", **kw)


def bind_scroll_changed(scroll_frame, callback):
    """Chain CTkScrollableFrame's y-scroll callback without another bind_all.

    CustomTkinter 6.0 does not remove its global wheel bindings on destroy. Views
    therefore keep their scroll frame alive and observe canvas movement through
    its existing scrollbar callback instead of installing more global bindings.
    """
    canvas = getattr(scroll_frame, "_parent_canvas", None)
    scrollbar = getattr(scroll_frame, "_scrollbar", None)
    if canvas is None or scrollbar is None:
        return None

    def dispatch(first, last):
        try:
            scrollbar.set(first, last)
        except Exception:
            logger.debug("Scrollable frame scrollbar update failed", exc_info=True)
        try:
            callback(first, last)
        except Exception:
            logger.exception("Scrollable frame callback failed")

    scroll_frame._tubedesk_scroll_dispatch = dispatch
    canvas.configure(yscrollcommand=dispatch)
    return dispatch


class Toast:
    """Floating, auto-hiding in-app notification."""

    def __init__(self, app):
        self.app = app
        self._label = None
        self._after_id = None

    def show(self, text, kind="info", ms=2600):
        try:
            colors = {
                "info": (C.CARD, C.TEXT),
                "ok": (C.OK, "#ffffff"),
                "error": (C.DANGER, "#ffffff"),
                "warn": (C.WARN, "#111111"),
            }
            bg, fg = colors.get(kind, colors["info"])
            if self._label is not None:
                self._label.destroy()
            host = getattr(self.app, "content", None) or self.app
            self._label = ctk.CTkLabel(
                host, text=text, fg_color=bg, text_color=fg,
                corner_radius=10, font=font(13, bold=True), padx=16, height=40,
            )
            self._label.place(relx=0.985, rely=0.975, anchor="se")
            self._label.lift()
            if self._after_id:
                self.app.after_cancel(self._after_id)
            self._after_id = self.app.after(ms, self._hide)
        except tk.TclError:
            logger.debug("Toast could not be displayed because the window is closing", exc_info=True)
        except Exception:
            logger.exception("Could not display toast")

    def _hide(self):
        try:
            if self._label is not None:
                self._label.destroy()
                self._label = None
        except tk.TclError:
            self._label = None


class UpdateNotification:
    """Native Windows toast with a theme-aware, non-modal in-app fallback."""

    def __init__(self, app, current_version: str, release, on_download, on_later,
                 action_text: str = "Download Update", *, prefer_native: bool = True):
        self.app = app
        self.release = release
        self.current_version = current_version
        self.on_download = on_download
        self.on_later = on_later
        self.action_text = action_text
        self.window = None
        self.native_handle = None
        self._closed = False

        native_host = getattr(app, "_native_toast_host", None)
        try:
            is_installed_build = app._update_install_type() == "installer"
        except Exception:
            is_installed_build = False
        if prefer_native and (not is_installed_build or native_host is not None):
            self.native_handle = show_native_update_toast(
                str(release.version),
                "TubeDesk update available",
                f"Version {release.version} is ready. Select this notification to review the update.",
                self._native_activated,
                self._native_failed,
                toaster=getattr(native_host, "toaster", None),
            )
        if self.native_handle is None:
            self._create_window(current_version)

    def _create_window(self, current_version: str):
        if self._closed or self.window is not None:
            return
        self.window = ctk.CTkToplevel(self.app)
        _register_theme_window(self.app, self.window)
        self.window.title("TubeDesk update available")
        self.window.configure(fg_color=C.BG)
        self.window.resizable(False, False)
        self.window.transient(self.app)
        self.window.protocol("WM_DELETE_WINDOW", self._later)

        body = ctk.CTkFrame(self.window, fg_color=C.CARD, corner_radius=14, border_width=1, border_color=C.STROKE)
        body.pack(fill="both", expand=True, padx=14, pady=14)
        ctk.CTkLabel(body, text="TubeDesk update available", font=font(19, bold=True),
                     text_color=C.TEXT, anchor="w").pack(anchor="w", padx=18, pady=(16, 4))
        ctk.CTkLabel(body, text=f"Installed {current_version}  ·  Latest {self.release.version}",
                     font=font(13), text_color=C.TEXT_DIM, anchor="w").pack(anchor="w", padx=18)
        highlights = _release_highlights(self.release.body)
        if highlights:
            ctk.CTkLabel(body, text="What's new", font=font(13, bold=True), text_color=C.TEXT,
                         anchor="w").pack(anchor="w", padx=18, pady=(12, 2))
            ctk.CTkLabel(body, text="\n".join(f"• {line}" for line in highlights),
                         font=font(12), text_color=C.TEXT_DIM, anchor="w", justify="left",
                         wraplength=440).pack(anchor="w", padx=18, pady=(0, 12))
        actions = ctk.CTkFrame(body, fg_color="transparent")
        actions.pack(anchor="e", padx=18, pady=(0, 16))
        button(actions, "Later", self._later, kind="ghost", width=92).pack(side="left", padx=(0, 8))
        button(actions, self.action_text, self._download, kind="primary", width=150).pack(side="left")
        try:
            self.window.geometry("500x330")
            self.window.geometry(f"+{max(0, self.app.winfo_rootx() + (self.app.winfo_width() - 500) // 2)}"
                                 f"+{max(0, self.app.winfo_rooty() + (self.app.winfo_height() - 330) // 3)}")
            self.window.lift()
        except tk.TclError:
            logger.debug("Could not position the update fallback window", exc_info=True)

    def _native_activated(self, _event=None):
        if self._closed:
            return
        self.app.post(self._activate_from_native, _coalesce=f"update-toast-activation:{self.release.version}")

    def _activate_from_native(self):
        if self._closed:
            return
        try:
            self.app.deiconify()
            self.app.lift()
            self.app.focus_force()
        except tk.TclError:
            logger.debug("Could not raise TubeDesk after notification activation", exc_info=True)
        self._download()

    def _native_failed(self, event=None):
        code = getattr(event, "error_code", "unknown")
        logger.warning("Windows rejected the update notification (error=%s); showing in-app fallback", code)
        if not self._closed:
            self.app.post(self._show_fallback, _coalesce=f"update-toast-fallback:{self.release.version}")

    def _show_fallback(self):
        if self._closed or self.window is not None:
            return
        try:
            self._create_window(self.current_version)
        except Exception:
            logger.exception("Could not display the in-app update notification fallback")
            self.app.toast.show(f"TubeDesk {self.release.version} update available", kind="info", ms=5000)

    def close(self):
        if self._closed:
            return
        self._closed = True
        window, self.window = self.window, None
        if window is not None:
            try:
                window.destroy()
            except tk.TclError:
                logger.debug("Update notification window was already destroyed", exc_info=True)

    def _download(self):
        self.close()
        self.on_download()

    def _later(self):
        self.close()
        self.on_later()


def _release_highlights(body: str) -> list[str]:
    """Display short plain-text release bullets; never interpret markup or links."""
    highlights = []
    for raw_line in str(body or "").splitlines():
        line = raw_line.strip()
        if line.startswith(("- ", "* ", "• ")):
            line = line[2:].strip()
        if line and not line.startswith("#"):
            highlights.append(line[:160])
        if len(highlights) == 4:
            break
    return highlights


def confirm_dialog(app, title, message, on_yes, yes_text="Yes", danger=True, on_cancel=None):
    """Simple modal confirmation dialog."""
    win = ctk.CTkToplevel(app)
    _register_theme_window(app, win)
    win.title(title)
    win.configure(fg_color=C.BG)
    win.resizable(False, False)
    win.transient(app)
    try:
        win.grab_set()
    except tk.TclError:
        pass

    body = ctk.CTkFrame(win, fg_color=C.BG)
    body.pack(fill="both", expand=True, padx=22, pady=20)
    ctk.CTkLabel(body, text=title, font=font(16, bold=True), text_color=C.TEXT, anchor="w").pack(anchor="w")
    ctk.CTkLabel(body, text=message, font=font(13), text_color=C.TEXT_DIM, anchor="w",
                 justify="left", wraplength=380).pack(anchor="w", pady=(8, 18))
    row = ctk.CTkFrame(body, fg_color="transparent")
    row.pack(anchor="e")

    def _no():
        try:
            win.destroy()
        except tk.TclError:
            pass
        if on_cancel:
            try:
                on_cancel()
            except Exception:
                logger.exception("Confirmation cancel callback failed")

    def _yes():
        try:
            win.destroy()
        except tk.TclError:
            pass
        try:
            on_yes()
        except Exception:
            logger.exception("Confirmation callback failed")

    win.protocol("WM_DELETE_WINDOW", _no)
    button(row, "Cancel", _no, kind="ghost", width=100).pack(side="left", padx=(0, 8))
    button(row, yes_text, _yes, kind="danger" if danger else "primary", width=120).pack(side="left")

    win.update_idletasks()
    width, height = max(440, win.winfo_reqwidth()), max(190, win.winfo_reqheight())
    x = app.winfo_rootx() + (app.winfo_width() - width) // 2
    y = app.winfo_rooty() + (app.winfo_height() - height) // 3
    win.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")
    try:
        win.wait_visibility()
        win.lift()
    except tk.TclError:
        pass
    return win
