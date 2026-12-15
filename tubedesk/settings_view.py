"""Settings view."""
from __future__ import annotations

import sys
from pathlib import Path

import customtkinter as ctk

from . import config as config_mod
from . import utils
from .downloader import BROWSERS, QUALITIES
from .player import mpv_available, mpv_status
from .theme import ACCENTS, C, font
from . import ui as H


class SettingsView(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, fg_color=C.BG, corner_radius=0)
        self.app = app

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=24, pady=(20, 4))
        ctk.CTkLabel(head, text="Settings", font=font(24, bold=True), text_color=C.TEXT).pack(anchor="w")

        self.scroll = ctk.CTkScrollableFrame(self, fg_color="transparent", corner_radius=0)
        self.scroll.grid(row=1, column=0, sticky="nsew", padx=12, pady=(4, 10))
        self.scroll.grid_columnconfigure(0, weight=1)

        self._build_general()
        self._build_downloads()
        self._build_player()
        self._build_appearance()
        self._build_advanced()
        self._build_about()

    # ------------------------------------------------------------------ helpers
    def _card(self, title: str, row: int) -> ctk.CTkFrame:
        card = ctk.CTkFrame(self.scroll, fg_color=C.CARD, corner_radius=12, border_width=1, border_color=C.STROKE)
        card.grid(row=row, column=0, sticky="ew", padx=12, pady=6)
        card.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(card, text=title, font=font(15, bold=True), text_color=C.TEXT).grid(
            row=0, column=0, columnspan=3, sticky="w", padx=16, pady=(14, 6))
        return card

    def _row_label(self, card, text, sub=None, row=1):
        ctk.CTkLabel(card, text=text, font=font(13), text_color=C.TEXT, anchor="w").grid(
            row=row, column=0, sticky="w", padx=(16, 10), pady=(8, 8))
        if sub:
            ctk.CTkLabel(card, text=sub, font=font(11), text_color=C.TEXT_DIM, anchor="w").grid(
                row=row, column=2, sticky="e", padx=(0, 16))

    def _save(self, **kw):
        self.app.cfg.update(kw)
        config_mod.save_config(self.app.cfg)
        self.app.manager.set_config(self.app.cfg)

    # ------------------------------------------------------------------ sections
    def _build_general(self):
        card = self._card("General", 0)
        self._row_label(card, "Download folder", row=1)
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.grid(row=1, column=1, sticky="ew", padx=(0, 16), pady=(8, 12))
        row.grid_columnconfigure(0, weight=1)
        self.dir_entry = H.entry(row, placeholder="Folder path…", height=34)
        self.dir_entry.insert(0, self.app.cfg.get("download_dir", ""))
        self.dir_entry.grid(row=0, column=0, sticky="ew")
        H.button(row, "Save", self._apply_dir, kind="primary", width=64, height=34, font_size=12).grid(row=0, column=1, padx=(8, 0))
        H.button(row, "Browse…", self._browse_dir, kind="ghost", width=84, height=34, font_size=12).grid(row=0, column=2, padx=(6, 0))
        H.button(row, "Open", lambda: utils.open_in_explorer(self.app.cfg.get("download_dir", "")), kind="ghost",
                 width=60, height=34, font_size=12).grid(row=0, column=3, padx=(6, 0))

    def _browse_dir(self):
        from tkinter import filedialog
        d = filedialog.askdirectory(initialdir=self.app.cfg.get("download_dir") or str(__import__("pathlib").Path.home()))
        if d:
            self.dir_entry.delete(0, "end")
            self.dir_entry.insert(0, d)
            self._apply_dir()

    def _apply_dir(self):
        raw = (self.dir_entry.get() or "").strip()
        if not raw:
            return
        try:
            d = utils.ensure_dir(Path(raw).expanduser())
        except Exception:
            self.app.toast.show("Couldn't create that folder", kind="error")
            return
        self.dir_entry.delete(0, "end")
        self.dir_entry.insert(0, d)
        self._save(download_dir=d)
        self.app.toast.show("Download folder updated", kind="ok")

    def _build_downloads(self):
        card = self._card("Downloads", 1)
        self._row_label(card, "Default video quality", row=1)
        self.quality_menu = ctk.CTkOptionMenu(
            card, values=QUALITIES, width=120, height=32, command=lambda v: self._save(default_quality=v),
            fg_color=C.ENTRY, button_color=C.CARD_HOVER, button_hover_color=C.CARD_HOVER,
            text_color=C.TEXT, dropdown_fg_color=C.CARD, dropdown_text_color=C.TEXT,
            dropdown_hover_color=C.CARD_HOVER, font=font(12))
        self.quality_menu.set(self.app.cfg.get("default_quality", "1080p"))
        self.quality_menu.grid(row=1, column=1, sticky="w", padx=(0, 16), pady=(8, 8))

        self._row_label(card, "Simultaneous downloads", row=2)
        self.conc_menu = ctk.CTkOptionMenu(
            card, values=["1", "2", "3", "4"], width=90, height=32, command=self._set_concurrency,
            fg_color=C.ENTRY, button_color=C.CARD_HOVER, button_hover_color=C.CARD_HOVER,
            text_color=C.TEXT, dropdown_fg_color=C.CARD, dropdown_text_color=C.TEXT,
            dropdown_hover_color=C.CARD_HOVER, font=font(12))
        self.conc_menu.set(str(self.app.cfg.get("max_concurrent", 2)))
        self.conc_menu.grid(row=2, column=1, sticky="w", padx=(0, 16), pady=(0, 12))

        self._row_label(card, "Subtitle language (for MP4)", row=3)
        self.sub_entry = H.entry(card, placeholder="en · ar · all", width=120, height=32)
        self.sub_entry.insert(0, self.app.cfg.get("subtitle_lang", "en"))
        self.sub_entry.grid(row=3, column=1, sticky="w", padx=(0, 16), pady=(0, 12))
        self.sub_entry.bind("<FocusOut>", lambda e: self._save(subtitle_lang=(self.sub_entry.get() or "en").strip()))
        self.sub_entry.bind("<Return>", lambda e: self._save(subtitle_lang=(self.sub_entry.get() or "en").strip()))

        self._row_label(card, "Include subtitles with MP4 downloads", row=4)
        self.subtitles_switch = ctk.CTkSwitch(
            card, text="", progress_color=C.ACCENT,
            command=lambda: self._save(download_subtitles=bool(self.subtitles_switch.get())))
        if self.app.cfg.get("download_subtitles", False):
            self.subtitles_switch.select()
        self.subtitles_switch.grid(row=4, column=1, sticky="w", padx=(0, 16), pady=(0, 12))

    def _set_concurrency(self, v):
        try:
            n = int(v)
        except Exception:
            n = 2
        self._save(max_concurrent=n)
        self.app.manager.set_max_workers(n)
        self.app.toast.show(f"Concurrency set to {n}", kind="info")

    def _build_player(self):
        card = self._card("Player", 2)
        self._row_label(card, "Autoplay next in queue", row=1)
        self.autoplay_switch = ctk.CTkSwitch(
            card, text="", progress_color=C.ACCENT, button_color="#ffffff",
            command=lambda: self._save(autoplay_next=bool(self.autoplay_switch.get())))
        if self.app.cfg.get("autoplay_next", True):
            self.autoplay_switch.select()
        self.autoplay_switch.grid(row=1, column=1, sticky="w", padx=(0, 16), pady=(8, 8))

        self._row_label(card, "Player engine", row=2)
        status = mpv_status()
        ok = mpv_available()
        ctk.CTkLabel(card, text=("✔ " if ok else "⚠ ") + status, font=font(12),
                     text_color=C.OK if ok else C.WARN, anchor="w").grid(
            row=2, column=1, sticky="w", padx=(0, 16), pady=(0, 12))
        if not ok:
            ctk.CTkLabel(card, text="The Windows release bundles libmpv and its runtime DLLs automatically. "
                                    "From source: run scripts/fetch_deps.py packaging or install libmpv.",
                         font=font(11), text_color=C.TEXT_DIM, anchor="w", justify="left",
                         wraplength=620).grid(row=3, column=0, columnspan=3, sticky="w", padx=16, pady=(0, 12))

    def _build_appearance(self):
        card = self._card("Appearance", 3)
        self._row_label(card, "Theme", row=1)
        self.theme_seg = ctk.CTkSegmentedButton(
            card, values=["Dark", "Light"], command=self._set_theme,
            selected_color=C.ACCENT, selected_hover_color=C.ACCENT_HOVER,
            unselected_color=C.ENTRY, unselected_hover_color=C.CARD_HOVER,
            text_color=C.TEXT, font=font(12), height=32)
        self.theme_seg.set("Dark" if self.app.cfg.get("theme", "dark") == "dark" else "Light")
        self.theme_seg.grid(row=1, column=1, sticky="w", padx=(0, 16), pady=(8, 8))

        self._row_label(card, "Accent color", row=2)
        acc_row = ctk.CTkFrame(card, fg_color="transparent")
        acc_row.grid(row=2, column=1, sticky="w", padx=(0, 16), pady=(0, 12))
        self._accent_btns = {}
        for name, hexv in ACCENTS.items():
            b = ctk.CTkButton(acc_row, text="", width=28, height=28, corner_radius=14, fg_color=hexv,
                              hover_color=hexv, border_width=2, border_color=C.BG,
                              command=lambda n=name: self._set_accent(n))
            b.pack(side="left", padx=(0, 6))
            self._accent_btns[name] = b
        self._mark_accent()

    def _mark_accent(self):
        cur = self.app.cfg.get("accent", "Red")
        for name, b in self._accent_btns.items():
            try:
                b.configure(border_color=C.ACCENT if name == cur else C.BG,
                            border_width=3 if name == cur else 1)
            except Exception:
                pass

    def _set_theme(self, v):
        self._save(theme="dark" if v.lower() == "dark" else "light")
        self.app.apply_theme()

    def _set_accent(self, name):
        self._save(accent=name)
        self.app.apply_theme()
        self._mark_accent()

    def _build_advanced(self):
        card = self._card("Advanced — YouTube access", 4)
        ctk.CTkLabel(card, text="If YouTube asks for sign-in or blocks requests, pick a browser to read cookies from "
                                "(close the browser first, or use a cookies.txt file).",
                     font=font(11), text_color=C.TEXT_DIM, anchor="w", justify="left",
                     wraplength=680).grid(row=1, column=0, columnspan=3, sticky="w", padx=16, pady=(0, 6))

        ctk.CTkLabel(card, text="Cookies from browser", font=font(13), text_color=C.TEXT).grid(
            row=2, column=0, sticky="w", padx=(16, 10), pady=(6, 6))
        self.browser_menu = ctk.CTkOptionMenu(
            card, values=[b or "none" for b in BROWSERS], width=140, height=32, command=self._set_browser,
            fg_color=C.ENTRY, button_color=C.CARD_HOVER, button_hover_color=C.CARD_HOVER,
            text_color=C.TEXT, dropdown_fg_color=C.CARD, dropdown_text_color=C.TEXT,
            dropdown_hover_color=C.CARD_HOVER, font=font(12))
        self.browser_menu.set(self.app.cfg.get("cookies_browser") or "none")
        self.browser_menu.grid(row=2, column=1, sticky="w", padx=(0, 16), pady=(6, 6))

        ctk.CTkLabel(card, text="cookies.txt file (optional)", font=font(13), text_color=C.TEXT).grid(
            row=3, column=0, sticky="w", padx=(16, 10), pady=(0, 12))
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.grid(row=3, column=1, sticky="w", padx=(0, 16), pady=(0, 12))
        self.cookie_entry = H.entry(row, placeholder="Path to cookies.txt…", width=300, height=32)
        self.cookie_entry.insert(0, self.app.cfg.get("cookies_file") or "")
        self.cookie_entry.grid(row=0, column=0)
        H.button(row, "Save", self._save_cookie_file, kind="ghost", width=60, height=32, font_size=12).grid(row=0, column=1, padx=(6, 0))

        ctk.CTkLabel(card, text="yt-dlp player client (blank = auto)", font=font(13), text_color=C.TEXT).grid(
            row=4, column=0, sticky="w", padx=(16, 10), pady=(0, 14))
        self.client_entry = H.entry(card, placeholder="e.g. tv, web, android → leave blank", width=220, height=32)
        self.client_entry.insert(0, self.app.cfg.get("player_client") or "")
        self.client_entry.grid(row=4, column=1, sticky="w", padx=(0, 16), pady=(0, 14))
        self.client_entry.bind("<FocusOut>", lambda e: self._save(player_client=(self.client_entry.get() or "").strip()))
        self.client_entry.bind("<Return>", lambda e: self._save(player_client=(self.client_entry.get() or "").strip()))

    def _set_browser(self, v):
        val = "" if v == "none" else v
        self._save(cookies_browser=val)
        self.app.toast.show("Cookie source saved" if val else "Cookie source cleared", kind="ok")

    def _save_cookie_file(self):
        self._save(cookies_file=(self.cookie_entry.get() or "").strip())
        self.app.toast.show("cookies.txt saved", kind="ok")

    def _build_about(self):
        card = self._card("About", 5)
        ctk.CTkLabel(card, text=f"TubeDesk v{utils.APP_VERSION}", font=font(13, bold=True),
                     text_color=C.TEXT, anchor="w").grid(row=1, column=0, sticky="w", padx=16, pady=(0, 4))
        ctk.CTkLabel(card, text="A personal YouTube desktop app: search, play, download. Built with Python, "
                                "CustomTkinter, yt-dlp, mpv and FFmpeg.",
                     font=font(12), text_color=C.TEXT_DIM, anchor="w", justify="left",
                     wraplength=680).grid(row=2, column=0, columnspan=3, sticky="w", padx=16, pady=(0, 8))
        data_dir = str(utils.app_data_dir())
        ctk.CTkLabel(card, text=f"Data folder: {data_dir}", font=font(11), text_color=C.TEXT_DIM,
                     anchor="w").grid(row=3, column=0, columnspan=3, sticky="w", padx=16, pady=(0, 4))
        btns = ctk.CTkFrame(card, fg_color="transparent")
        btns.grid(row=4, column=0, columnspan=3, sticky="w", padx=16, pady=(2, 14))
        H.button(btns, "📂 Open data folder", lambda: utils.open_in_explorer(data_dir), kind="ghost",
                 width=140, height=32, font_size=12).pack(side="left", padx=(0, 8))
        H.button(btns, "🔄 Check updates (yt-dlp)", self._update_ytdlp, kind="ghost",
                 width=170, height=32, font_size=12).pack(side="left")

    def _update_ytdlp(self):
        import subprocess
        self.app.toast.show("Updating yt-dlp in background… (works when running from source)", kind="info")
        try:
            if getattr(sys, "frozen", False):
                self.app.toast.show("Bundled builds: download a new release to update yt-dlp", kind="warn", ms=3500)
                return
            subprocess.Popen([sys.executable, "-m", "pip", "install", "-U", "-q", "yt-dlp"])
        except Exception:
            pass

    # ------------------------------------------------------------------
    def on_show(self):
        pass

    def apply_theme(self):
        self.configure(fg_color=C.BG)
        self.scroll.configure(fg_color="transparent")
        # rebuild everything so colors update
        for w in self.scroll.winfo_children():
            try:
                w.destroy()
            except Exception:
                pass
        self._build_general()
        self._build_downloads()
        self._build_player()
        self._build_appearance()
        self._build_advanced()
        self._build_about()
