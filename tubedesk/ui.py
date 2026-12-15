"""Small shared UI building blocks for TubeDesk."""
from __future__ import annotations

import customtkinter as ctk

from .theme import C, font


def HLine(master, **kw):
    f = ctk.CTkFrame(master, height=1, fg_color=C.STROKE, corner_radius=0)
    return f


def button(master, text, command=None, kind="ghost", height=32, width=None, font_size=13, **kw):
    """kind: primary | ghost | subtle | danger | success"""
    if kind == "primary":
        fg, hov, txt = C.ACCENT, C.ACCENT_HOVER, "#ffffff"
    elif kind == "danger":
        fg, hov, txt = C.DANGER, C.DANGER_HOVER, "#ffffff"
    elif kind == "subtle":
        fg, hov, txt = "transparent", C.CARD_HOVER, C.TEXT_DIM
    else:  # ghost
        fg, hov, txt = C.CARD, C.CARD_HOVER, C.TEXT
    args = dict(
        text=text, command=command, height=height,
        fg_color=fg, hover_color=hov, text_color=txt,
        corner_radius=8, border_width=0,
        font=font(font_size, bold=(kind in ("primary", "danger"))),
    )
    if width is not None:
        args["width"] = width
    else:
        args["width"] = 1
    args.update(kw)
    return ctk.CTkButton(master, **args)


def pill(master, text, fg=None, txt=None, size=11):
    lbl = ctk.CTkLabel(
        master, text=text, font=font(size, bold=True),
        fg_color=fg or C.CARD, text_color=txt or C.TEXT_DIM,
        corner_radius=10, padx=8, height=22,
    )
    return lbl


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
    lbl = ctk.CTkLabel(master, text=text, font=font(15, bold=True), text_color=C.TEXT, anchor="w")
    return lbl


def muted(master, text, size=12, **kw):
    return ctk.CTkLabel(master, text=text, font=font(size), text_color=C.TEXT_DIM, anchor="w", **kw)


class Toast:
    """Floating, auto-hiding notification in the bottom-right corner of the app."""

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
                try:
                    self._label.destroy()
                except Exception:
                    pass
            # float over the content area (just above the player bar)
            host = getattr(self.app, "content", None) or self.app
            self._label = ctk.CTkLabel(
                host, text=text, fg_color=bg, text_color=fg,
                corner_radius=10, font=font(13, bold=True), padx=16, height=40,
            )
            self._label.place(relx=0.985, rely=0.975, anchor="se")
            self._label.lift()
            if self._after_id:
                try:
                    self.app.after_cancel(self._after_id)
                except Exception:
                    pass
            self._after_id = self.app.after(ms, self._hide)
        except Exception:
            pass

    def _hide(self):
        try:
            if self._label is not None:
                self._label.destroy()
                self._label = None
        except Exception:
            pass


def confirm_dialog(app, title, message, on_yes, yes_text="Yes", danger=True, on_cancel=None):
    """Simple modal confirmation dialog."""
    win = ctk.CTkToplevel(app)
    win.title(title)
    win.configure(fg_color=C.BG)
    win.resizable(False, False)
    win.transient(app)
    try:
        win.grab_set()
    except Exception:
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
        except Exception:
            pass
        if on_cancel:
            try:
                on_cancel()
            except Exception:
                pass

    def _yes():
        try:
            win.destroy()
        except Exception:
            pass
        try:
            on_yes()
        except Exception:
            pass

    win.protocol("WM_DELETE_WINDOW", _no)
    button(row, "Cancel", _no, kind="ghost", width=100).pack(side="left", padx=(0, 8))
    button(row, yes_text, _yes, kind="danger" if danger else "primary", width=120).pack(side="left")

    win.update_idletasks()
    w, h = max(440, win.winfo_reqwidth()), max(190, win.winfo_reqheight())
    x = app.winfo_rootx() + (app.winfo_width() - w) // 2
    y = app.winfo_rooty() + (app.winfo_height() - h) // 3
    win.geometry(f"{w}x{h}+{max(0, x)}+{max(0, y)}")
    try:
        win.wait_visibility()
        win.lift()
    except Exception:
        pass
    return win
