"""TubeDesk main window."""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import time
from pathlib import Path

import customtkinter as ctk
from PIL import Image

from . import config as config_mod
from . import service, theme, utils
from .downloads_view import DownloadsView
from .downloader import (STATE_DONE, STATE_ERROR, STATE_PAUSED, STATE_QUEUED, STATE_RUNNING,
                         DownloadManager, DownloadTask)
from .library_view import LibraryView
from .player import PlayerBackend, mpv_available
from .search_view import SearchView
from .settings_view import SettingsView
from .store import Store
from .theme import C, font
from .ui import Toast, button
from . import ui as ui_helpers
from .workers import DaemonThreadPool

APP_TITLE = "TubeDesk"

NAV = [
    ("search", "🔍  Search"),
    ("library", "📚  Library"),
    ("downloads", "⬇  Downloads"),
    ("settings", "⚙  Settings"),
]


class TubeDeskApp(ctk.CTk):
    def __init__(self):
        utils.configure_windows_app()
        super().__init__()
        self.cfg = config_mod.load_config()
        theme.apply(self.cfg.get("theme", "dark"), self.cfg.get("accent", "Red"))
        ctk.set_appearance_mode("dark" if C.MODE == "dark" else "light")

        self.store = Store()
        self.manager = DownloadManager(self.cfg.get("max_concurrent", 2))
        self.manager.set_config(self.cfg)
        self.player = PlayerBackend()
        self.toast = Toast(self)
        self._background_pool = DaemonThreadPool(max_workers=4, max_queue=128, name="td-ui-work")

        self._ui_queue: queue.Queue = queue.Queue()
        self._closing = False
        self._close_requested = False
        self._close_prompt_open = False

        # now-playing state
        self._current_entry: dict | None = None
        self._context: list[dict] = []
        self._context_index: int = -1
        self._seeking = False
        self._duration = 0.0
        self._theater = None
        self._suppress_time_update = False

        self.title(APP_TITLE)
        self._set_icon()
        self._build_window()
        self._build_sidebar()
        self._build_content()
        self._build_playerbar()
        self._bind_shortcuts()

        self._views = {}
        self._build_views()
        self.show_view("search")

        # Manager callbacks persist changes from worker threads and marshal all Tk
        # updates onto the UI thread. Saved in-flight tasks resume after a restart.
        self.manager.set_callbacks(
            on_change=self._handle_queue_change,
            on_progress=lambda task: self.post(self._refresh_download_row, task.id),
            on_finished=lambda task: self.post(self._on_task_finished, task),
        )
        self._restore_queue()

        # player backend init (embedded in the mini canvas)
        self._init_player()

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(60, self._pump)
        self.after(400, self._first_run_checks)

    # ------------------------------------------------------------------ window
    def _set_icon(self):
        try:
            ico = utils.resource_path("assets/icon.ico")
            if sys.platform == "win32" and os.path.isfile(ico):
                self.iconbitmap(ico)
            else:
                png = utils.resource_path("assets/icon_64.png")
                if os.path.isfile(png):
                    self._icon_img = ctk.CTkImage(Image.open(png), size=(64, 64))
                    self.iconphoto(True, self._icon_img._light_image)
        except Exception:
            pass

    def _build_window(self):
        saved = self.cfg.get("window", {})
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w = max(640, min(int(saved.get("w", 1280)), max(640, sw - 40)))
        h = max(480, min(int(saved.get("h", 820)), max(480, sh - 80)))
        saved_x, saved_y = saved.get("x"), saved.get("y")
        if isinstance(saved_x, int) and isinstance(saved_y, int) \
                and saved_x >= 0 and saved_y >= 0 and saved_x + 160 <= sw and saved_y + 120 <= sh:
            x = min(saved_x, max(0, sw - w))
            y = min(saved_y, max(0, sh - h))
        else:
            x, y = max(0, (sw - w) // 2), max(0, (sh - h) // 2 - 10)
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.minsize(min(1060, max(640, sw - 40)), min(680, max(480, sh - 80)))
        self.configure(fg_color=C.BG)
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(1, weight=1)

    # ------------------------------------------------------------------ sidebar
    def _build_sidebar(self):
        self.sidebar = ctk.CTkFrame(self, fg_color=C.SIDEBAR, corner_radius=0, width=210)
        self.sidebar.grid(row=0, column=0, rowspan=2, sticky="nsw")
        self.sidebar.grid_propagate(False)
        self.sidebar.grid_rowconfigure(10, weight=1)
        self._rebuild_sidebar()

    def _rebuild_sidebar(self):
        self.sidebar.configure(fg_color=C.SIDEBAR)
        # brand
        brand = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        brand.grid(row=0, column=0, padx=16, pady=(18, 14), sticky="ew")
        try:
            logo_path = utils.resource_path("assets/logo.png")
            if os.path.isfile(logo_path):
                self._logo_img = ctk.CTkImage(Image.open(logo_path), size=(38, 38))
                ctk.CTkLabel(brand, text="", image=self._logo_img).pack(side="left")
        except Exception:
            pass
        name_box = ctk.CTkFrame(brand, fg_color="transparent")
        name_box.pack(side="left", padx=(10, 0))
        ctk.CTkLabel(name_box, text="TubeDesk", font=font(18, bold=True), text_color=C.TEXT).pack(anchor="w")
        ctk.CTkLabel(name_box, text=f"v{utils.APP_VERSION}", font=font(11), text_color=C.TEXT_DIM).pack(anchor="w")

        # nav
        self._nav_buttons = {}
        for i, (key, label) in enumerate(NAV, start=1):
            btn = ctk.CTkButton(
                self.sidebar, text=label, anchor="w", height=42, corner_radius=9,
                fg_color="transparent", hover_color=C.CARD_HOVER, text_color=C.TEXT_DIM,
                font=font(14), border_width=0,
                command=lambda k=key: self.show_view(k),
            )
            btn.grid(row=i, column=0, padx=10, pady=3, sticky="ew")
            self._nav_buttons[key] = btn

        # bottom box: theme toggle + status
        bottom = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        bottom.grid(row=11, column=0, padx=10, pady=12, sticky="ew")
        self.theme_btn = ctk.CTkButton(
            bottom, text="", height=36, corner_radius=9, fg_color=C.CARD, hover_color=C.CARD_HOVER,
            text_color=C.TEXT, font=font(13), command=self.toggle_theme,
        )
        self.theme_btn.pack(fill="x", pady=(0, 8))
        self._update_theme_btn()

        self.status_lbl = ctk.CTkLabel(bottom, text="", font=font(11), text_color=C.TEXT_DIM, anchor="w", justify="left")
        self.status_lbl.pack(fill="x", padx=4)
        if hasattr(self, "_current_view"):
            self._mark_nav(self._current_view)
        self._refresh_status()

    def _update_theme_btn(self):
        self.theme_btn.configure(text="☀  Light mode" if C.MODE == "dark" else "🌙  Dark mode")

    def toggle_theme(self):
        self.cfg["theme"] = "light" if C.MODE == "dark" else "dark"
        config_mod.save_config(self.cfg)
        self.apply_theme()

    def apply_theme(self):
        """Apply theme/accent. Tk widgets keep creation-time colors, so the shell is rebuilt."""
        if self._theater is not None:
            self._close_theater()
        theme.apply(self.cfg.get("theme", "dark"), self.cfg.get("accent", "Red"))
        ctk.set_appearance_mode("dark" if C.MODE == "dark" else "light")
        self.configure(fg_color=C.BG)

        # --- rebuild sidebar
        for w in self.sidebar.winfo_children():
            try:
                w.destroy()
            except Exception:
                pass
        self._rebuild_sidebar()

        # --- rebuild player bar (keep player state, re-bind the render window)
        for w in self.playerbar.winfo_children():
            try:
                w.destroy()
            except Exception:
                pass
        self._rebuild_playerbar()
        if self._player_ok():
            try:
                self.video_canvas.update_idletasks()
                self.player._player.wid = self.video_canvas.winfo_id()
                self.player.set_volume(float(self.volume_slider.get()))
            except Exception:
                pass
        if self._current_entry:
            self._update_now_playing(self._current_entry)
            try:
                if self._player_ok() and self._duration:
                    self.seek_slider.configure(to=max(self._duration, 1))
                    self.seek_slider.set(self.player.get_time())
                    self.time_now.configure(text=utils.human_duration(self.player.get_time()))
            except Exception:
                pass

        # --- rebuild views while keeping the user's current search/library state
        current = getattr(self, "_current_view", "search")
        old_search = self._views.get("search")
        old_library = self._views.get("library")
        search_state = None
        if old_search is not None:
            try:
                search_state = {
                    "query": old_search.entry.get(),
                    "results": [dict(item) for item in old_search._results],
                    "parsed": dict(getattr(old_search, "_last_parsed", {"type": "search"})),
                    "render_limit": getattr(old_search, "_render_limit", 24),
                    "loading": bool(old_search._loading),
                }
            except Exception:
                search_state = None
        library_state = None
        if old_library is not None:
            try:
                library_state = {"filter": old_library._filter, "query": old_library.search_entry.get()}
            except Exception:
                library_state = None
        for view in list(self._views.values()):
            try:
                if hasattr(view, "shutdown"):
                    view.shutdown()
                view.destroy()
            except Exception:
                pass
        self._views = {}
        self._build_views()
        if search_state:
            search = self._views["search"]
            query = search_state["query"]
            if query:
                search.entry.insert(0, query)
            search._render_limit = search_state["render_limit"]
            if search_state["results"]:
                search._on_results(
                    search._search_generation, search_state["results"], search_state["parsed"], None,
                    preserve_limit=True,
                )
            elif query and search_state["loading"]:
                search.do_search()
        if library_state:
            library = self._views["library"]
            library._filter = library_state["filter"]
            library._query = library_state["query"].strip().lower()
            if library_state["query"]:
                library.search_entry.insert(0, library_state["query"])
            library.refresh(keep_scroll=True)
        self.show_view(current)
        self._refresh_status()

    # ------------------------------------------------------------------ content
    def _build_content(self):
        self.content = ctk.CTkFrame(self, fg_color=C.BG, corner_radius=0)
        self.content.grid(row=0, column=1, sticky="nsew")
        self.content.grid_rowconfigure(0, weight=1)
        self.content.grid_columnconfigure(0, weight=1)

    def _build_views(self):
        self._views["search"] = SearchView(self.content, self)
        self._views["library"] = LibraryView(self.content, self)
        self._views["downloads"] = DownloadsView(self.content, self)
        self._views["settings"] = SettingsView(self.content, self)
        for v in self._views.values():
            v.grid(row=0, column=0, sticky="nsew")
            v.grid_remove()

    def _mark_nav(self, key):
        for k, btn in self._nav_buttons.items():
            if k == key:
                btn.configure(fg_color=C.CARD, text_color=C.ACCENT, font=font(14, bold=True))
            else:
                btn.configure(fg_color="transparent", text_color=C.TEXT_DIM, font=font(14))

    def show_view(self, key):
        if key not in self._views:
            return
        self._current_view = key
        for k, v in self._views.items():
            if k == key:
                v.grid()
            else:
                v.grid_remove()
        self._mark_nav(key)
        try:
            self._views[key].on_show()
        except Exception:
            pass

    # ------------------------------------------------------------------ player bar
    def _build_playerbar(self):
        self.playerbar = ctk.CTkFrame(self, fg_color=C.SIDEBAR, corner_radius=0, height=150)
        self.playerbar.grid(row=1, column=1, sticky="ew")
        self.playerbar.grid_propagate(False)
        self._rebuild_playerbar()

    def _rebuild_playerbar(self):
        self.playerbar.configure(fg_color=C.SIDEBAR)
        self.playerbar.grid_columnconfigure(1, weight=1)

        # video canvas (mpv renders here)
        holder = ctk.CTkFrame(self.playerbar, fg_color="#000000", corner_radius=10, width=232, height=128)
        holder.grid(row=0, column=0, padx=(14, 12), pady=10)
        holder.grid_propagate(False)
        import tkinter as tk
        self.video_canvas = tk.Canvas(holder, width=232, height=128, bg="#000000", highlightthickness=0, bd=0)
        self.video_canvas.pack(fill="both", expand=True)
        self._canvas_text_id = self.video_canvas.create_text(
            116, 64, text="♪", fill="#4a4a4a", font=("Segoe UI", 30),
        )
        holder.bind("<Double-Button-1>", lambda e: self.toggle_theater())
        self.video_canvas.bind("<Double-Button-1>", lambda e: self.toggle_theater())

        # title + meta
        info = ctk.CTkFrame(self.playerbar, fg_color="transparent")
        info.grid(row=0, column=1, sticky="nsew", pady=(14, 6))
        self.np_title = ctk.CTkLabel(info, text="Nothing playing", font=font(14, bold=True),
                                    text_color=C.TEXT, anchor="w")
        self.np_title.pack(anchor="w", fill="x")
        self.np_meta = ctk.CTkLabel(info, text="Pick something from Search or your Library",
                                    font=font(12), text_color=C.TEXT_DIM, anchor="w")
        self.np_meta.pack(anchor="w", fill="x", pady=(2, 8))

        controls = ctk.CTkFrame(info, fg_color="transparent")
        controls.pack(anchor="w", fill="x")
        self.btn_prev = button(controls, "⏮", lambda: self.play_relative(-1), kind="subtle", width=36, height=30)
        self.btn_prev.pack(side="left")
        self.btn_play = button(controls, "▶", self.toggle_play, kind="primary", width=42, height=30, font_size=14)
        self.btn_play.pack(side="left", padx=4)
        self.btn_next = button(controls, "⏭", lambda: self.play_relative(1), kind="subtle", width=36, height=30)
        self.btn_next.pack(side="left")

        self.time_now = ctk.CTkLabel(controls, text="0:00", font=font(12), text_color=C.TEXT_DIM, width=42)
        self.time_now.pack(side="left", padx=(10, 4))
        self.seek_slider = ctk.CTkSlider(controls, from_=0, to=100, height=14,
                                         fg_color=C.TRACK, progress_color=C.ACCENT, button_color=C.ACCENT,
                                         button_hover_color=C.ACCENT_HOVER, command=self._on_seek_drag)
        self.seek_slider.set(0)
        self.seek_slider.pack(side="left", fill="x", expand=True, padx=4)
        self.seek_slider.bind("<ButtonPress-1>", self._seek_press)
        self.seek_slider.bind("<ButtonRelease-1>", self._seek_release)
        self.time_total = ctk.CTkLabel(controls, text="0:00", font=font(12), text_color=C.TEXT_DIM, width=46)
        self.time_total.pack(side="left", padx=(4, 8))

        self.vol_btn = button(controls, "🔊", self.toggle_mute, kind="subtle", width=34, height=30)
        self.vol_btn.pack(side="left")
        self.volume_slider = ctk.CTkSlider(controls, from_=0, to=100, width=90, height=14,
                                           fg_color=C.TRACK, progress_color=C.ACCENT, button_color=C.ACCENT,
                                           button_hover_color=C.ACCENT_HOVER, command=self._on_volume)
        self.volume_slider.set(float(self.cfg.get("volume", 80)))
        self.volume_slider.pack(side="left", padx=(2, 8))

        self.speed_menu = ctk.CTkOptionMenu(
            controls, values=["0.5x", "0.75x", "1x", "1.25x", "1.5x", "1.75x", "2x"],
            width=72, height=30, fg_color=C.CARD, button_color=C.CARD, button_hover_color=C.CARD_HOVER,
            text_color=C.TEXT, font=font(12), dropdown_fg_color=C.CARD, dropdown_text_color=C.TEXT,
            dropdown_hover_color=C.CARD_HOVER, corner_radius=8, command=self._on_speed,
        )
        self.speed_menu.set("1x")
        self.speed_menu.pack(side="left", padx=(0, 6))
        self.btn_theater = button(controls, "⛶", self.toggle_theater, kind="subtle", width=36, height=30)
        self.btn_theater.pack(side="left")

        self._muted = False

    # ------------------------------------------------------------------ player logic
    def _init_player(self):
        if mpv_available():
            try:
                self.video_canvas.update_idletasks()
                wid = self.video_canvas.winfo_id()
                ok = self.player.init(wid)
                if ok:
                    self.player.set_volume(float(self.cfg.get("volume", 80)))
                    self.player.on("eof", lambda reason=None: self.post(self._on_eof))
                    self.player.on("time", lambda t: self.post(self._on_time, t))
                    self.player.on("duration", lambda d: self.post(self._on_duration, d))
                    self.player.on("pause", lambda p: self.post(self._on_pause_state, p))
                    self.player.on("loaded", lambda: self.post(self._on_loaded))
                    return
            except Exception:
                pass
        # fallback: external playback

    def _player_ok(self) -> bool:
        return self.player.available()

    def play_entry(self, entry: dict, context: list[dict] | None = None, start: float = 0.0):
        """Play a library-style entry: {id,title,video_id,filepath,kind,uploader,duration,...}."""
        if not entry:
            return
        if context is not None:
            self._context = [e for e in context]
            self._context_index = next(
                (i for i, e in enumerate(self._context) if e.get("id") == entry.get("id")), 0
            )
        else:
            matching_index = next(
                (i for i, e in enumerate(self._context) if e.get("id") == entry.get("id")), None
            )
            if matching_index is None:
                self._context = [entry]
                self._context_index = 0
            else:
                # Previous/next and autoplay pass an item already in this list;
                # keep its new position so repeated navigation advances normally.
                self._context_index = matching_index

        self._current_entry = entry
        self._duration = float(entry.get("duration") or 0)
        self._update_now_playing(entry)

        path = entry.get("filepath") or ""
        url = entry.get("url") or ""
        vid = entry.get("video_id") or ""

        if path and os.path.isfile(path):
            self._play_file(path, start or float(entry.get("watched_seconds") or 0))
            return

        try:
            parsed_url = service.parse_input(url or (f"https://www.youtube.com/watch?v={vid}" if vid else ""))
            if parsed_url.get("type") != "video":
                raise service.ServiceError("Paste a YouTube video link to play this item.")
            url = parsed_url["url"]
        except service.ServiceError as exc:
            self.toast.show(str(exc), kind="warn", ms=3500)
            self.np_meta.configure(text="This item has no playable YouTube link")
            return

        if self._player_ok():
            # need the file: fetch it into the playback cache
            self.np_meta.configure(text="Fetching for playback…")
            task = DownloadTask({
                "url": url or f"https://www.youtube.com/watch?v={vid}",
                "video_id": vid, "title": entry.get("title"), "uploader": entry.get("uploader"),
                "thumbnail": entry.get("thumbnail"), "kind": "library",
            })
            task.on_progress = None
            task._is_playback = True
            task._playback_start = start or float(entry.get("watched_seconds") or 0)
            self._playback_watch = task          # register BEFORE the task can finish
            self.manager.add(task)
            self.toast.show("Fetching stream…", kind="info")
            return

        # No mpv at all → open externally
        self._play_external(entry)

    def _play_external(self, entry: dict):
        path = entry.get("filepath") or ""
        url = entry.get("url") or ""
        if path and os.path.isfile(path):
            utils.open_in_explorer(path)
            self.toast.show("Opened in your system player", kind="info")
        elif url:
            import webbrowser
            webbrowser.open(url)
            self.toast.show("Opened in your browser (libmpv not installed)", kind="warn", ms=3200)

    def _play_file(self, path: str, start: float = 0.0):
        ext = os.path.splitext(path)[1].lower()
        is_audio = ext in (".mp3", ".m4a", ".opus", ".flac", ".wav", ".ogg", ".aac")
        try:
            if is_audio:
                self.video_canvas.itemconfigure(self._canvas_text_id, text="♪")
            else:
                self.video_canvas.itemconfigure(self._canvas_text_id, text="")
        except Exception:
            pass
        if self._player_ok():
            self.player.play(path, start=start)
            self.player.set_pause(False)
            self.player.set_rate(self._current_rate())
        else:
            self._play_external(self._current_entry or {"filepath": path})

    def toggle_play(self):
        if not self._current_entry:
            return
        if self._player_ok():
            self.player.toggle_pause()

    def play_relative(self, delta: int):
        if not self._context:
            return
        idx = self._context_index + delta
        if 0 <= idx < len(self._context):
            self.play_entry(self._context[idx])
        elif delta > 0 and self._context:
            self.toast.show("End of queue", kind="info")

    def _on_eof(self, reason="eof"):
        if reason not in (None, "eof"):
            self.toast.show("The player could not decode this media file", kind="error", ms=3500)
            return
        # Save progress, then autoplay the next item only on a genuine end-of-file.
        if self._current_entry:
            try:
                self.store.update_entry(self._current_entry.get("id"), watched=True,
                                        watched_seconds=int(self._duration or 0))
            except Exception:
                pass
        if self.cfg.get("autoplay_next", True) and self._context and self._context_index + 1 < len(self._context):
            self.play_entry(self._context[self._context_index + 1])

    def _on_time(self, t):
        if self._seeking or self._suppress_time_update:
            return
        try:
            t = float(t or 0)
        except Exception:
            return
        self.time_now.configure(text=utils.human_duration(t))
        if self._duration and self._duration > 0:
            self.seek_slider.set(min(t, self._duration))
        # periodic save of watch position
        if self._current_entry and int(time.time()) % 6 == 0:
            pass  # handled in _save_progress_tick

    def _on_duration(self, d):
        try:
            self._duration = float(d or 0)
            self.seek_slider.configure(to=max(self._duration, 1))
            self.time_total.configure(text=utils.human_duration(self._duration))
        except Exception:
            pass

    def _on_pause_state(self, paused: bool):
        self.btn_play.configure(text="▶" if paused else "⏸")
        if self._theater is not None:
            try:
                self._theater_btn.configure(text="▶" if paused else "⏸")
            except Exception:
                pass

    def _on_loaded(self):
        pass

    def _on_seek_drag(self, value):
        self.time_now.configure(text=utils.human_duration(value))

    def _seek_press(self, _e=None):
        self._seeking = True

    def _seek_release(self, _e=None):
        self._seeking = False
        try:
            target = float(self.seek_slider.get())
            if self._player_ok():
                self.player.seek(target, absolute=True)
        except Exception:
            pass

    def _on_volume(self, value):
        try:
            if self._player_ok():
                self.player.set_volume(float(value))
            self.cfg["volume"] = int(float(value))
            self._muted = False
            self.vol_btn.configure(text="🔊" if value > 0 else "🔇")
        except Exception:
            pass

    def toggle_mute(self):
        self._muted = not self._muted
        if self._player_ok():
            self.player.set_mute(self._muted)
        self.vol_btn.configure(text="🔇" if self._muted else "🔊")

    def _current_rate(self) -> float:
        try:
            return float(self.speed_menu.get().replace("x", ""))
        except Exception:
            return 1.0

    def _on_speed(self, value):
        if self._player_ok():
            self.player.set_rate(self._current_rate())

    def _update_now_playing(self, entry: dict):
        title = utils.truncate(entry.get("title") or "Untitled", 90)
        self.np_title.configure(text=title)
        meta = entry.get("uploader") or ""
        dur = entry.get("duration")
        if dur:
            meta = f"{meta} · {utils.human_duration(dur)}" if meta else utils.human_duration(dur)
        self.np_meta.configure(text=meta or "Playing")
        self.time_now.configure(text="0:00")
        self.time_total.configure(text=utils.human_duration(dur or 0))
        self.btn_play.configure(text="⏸")
        try:
            self.seek_slider.configure(to=max(float(dur or 0), 1))
            self.seek_slider.set(0)
        except Exception:
            pass

    def _on_task_finished(self, task: DownloadTask):
        """Called on UI thread when a download task completes."""
        watch = getattr(self, "_playback_watch", None)
        is_playback = getattr(task, "_is_playback", False)

        if is_playback and watch is not None and watch.id == task.id:
            self._playback_watch = None
            if task.state == STATE_DONE and task.filepath:
                ent = self._current_entry
                if ent and ent.get("id"):
                    try:
                        self.store.update_entry(ent.get("id"), filepath=task.filepath)
                    except Exception:
                        pass
                self._play_file(task.filepath, start=getattr(task, "_playback_start", 0.0))
            elif task.state == STATE_ERROR:
                self.toast.show(f"⚠ {utils.truncate(task.message, 60)}", kind="error", ms=3500)
                self.np_meta.configure(text="Couldn't fetch this video")
            self._refresh_status()
            return

        if task.state == STATE_DONE:
            # Keep separate audio/video library records for the same source so a
            # second format never overwrites the first file's path or type.
            library_kind = "audio" if task.kind == "audio" else "video"
            matching = [e for e in self.store.entries()
                        if ((task.video_id and e.get("video_id") == task.video_id)
                            or (task.url and e.get("url") == task.url))]
            existing = next((e for e in matching if e.get("kind", "video") == library_kind), None)
            if existing:
                fields = {
                    "filepath": task.filepath or existing.get("filepath"),
                    "quality": task.quality,
                    "kind": library_kind,
                    "audio_format": task.audio_format if library_kind == "audio" else existing.get("audio_format", ""),
                }
                if task.duration is not None:
                    fields["duration"] = task.duration
                self.store.update_entry(existing.get("id"), **fields)
            else:
                self.store.add_entry({
                    "video_id": task.video_id, "url": task.url, "title": task.title,
                    "uploader": task.uploader, "thumbnail": task.thumbnail,
                    "duration": task.duration, "kind": library_kind, "filepath": task.filepath,
                    "quality": task.quality,
                    "audio_format": task.audio_format if library_kind == "audio" else "",
                })
            try:
                self._views["library"].refresh()
            except Exception:
                pass
            self.toast.show(f"✓ Downloaded: {utils.truncate(task.title, 40)}", kind="ok")
        elif task.state == STATE_ERROR:
            self.toast.show(f"⚠ {utils.truncate(task.message, 60)}", kind="error", ms=3500)
        self._refresh_status()

    def _refresh_download_row(self, task_id):
        try:
            self._views["downloads"].update_row(task_id)
        except Exception:
            pass

    def _on_queue_change(self):
        try:
            self._views["downloads"].rebuild()
        except Exception:
            pass
        self._refresh_status()

    def _refresh_status(self):
        try:
            tasks = self.manager.queue()
            active = sum(1 for task in tasks if task.state == STATE_RUNNING)
            queued = sum(1 for task in tasks if task.state == STATE_QUEUED)
            paused = sum(1 for task in tasks if task.state == STATE_PAUSED)
            stopping = sum(1 for task in tasks if task.state == "canceling")
            parts = []
            if active:
                parts.append(f"● {active} downloading")
            if queued:
                parts.append(f"{queued} queued")
            if paused:
                parts.append(f"{paused} paused")
            if stopping:
                parts.append(f"{stopping} stopping")
            if not parts:
                parts.append("Idle")
            if not mpv_available():
                parts.append("player: external mode")
            self.status_lbl.configure(text="\n".join(parts))
            count = active + queued + paused + stopping
            label = "⬇  Downloads" + (f"  ({count})" if count else "")
            self._nav_buttons["downloads"].configure(text=label)
        except Exception:
            pass

    # ------------------------------------------------------------------ theater
    def toggle_theater(self):
        if self._theater is not None:
            self._close_theater()
            return
        if not self._player_ok():
            self.toast.show("Theater needs libmpv (bundled in the Windows build)", kind="warn")
            return
        import tkinter as tk
        win = ctk.CTkToplevel(self)
        self._theater = win
        win.title("TubeDesk — Theater")
        win.configure(fg_color="#000000")
        win.geometry("1100x720")
        win.minsize(720, 480)
        win.protocol("WM_DELETE_WINDOW", self._close_theater)
        try:
            win.iconbitmap(utils.resource_path("assets/icon.ico"))
        except Exception:
            pass

        win.grid_rowconfigure(0, weight=1)
        win.grid_columnconfigure(0, weight=1)
        canvas = tk.Canvas(win, bg="#000000", highlightthickness=0, bd=0)
        canvas.grid(row=0, column=0, sticky="nsew")

        bar = ctk.CTkFrame(win, fg_color="#111111", corner_radius=0, height=56)
        bar.grid(row=1, column=0, sticky="ew")
        bar.grid_propagate(False)
        bar.grid_columnconfigure(3, weight=1)

        t_title = ctk.CTkLabel(bar, text="", font=font(13, bold=True), text_color="#f1f1f1")
        t_title.grid(row=0, column=0, padx=(14, 10), pady=14, sticky="w")
        if self._current_entry:
            t_title.configure(text=utils.truncate(self._current_entry.get("title") or "", 46))

        self._theater_btn = ctk.CTkButton(bar, text="⏸" if not self.player.is_paused() else "▶",
                                          width=40, height=32, corner_radius=8,
                                          fg_color=C.ACCENT, hover_color=C.ACCENT_HOVER,
                                          text_color="#ffffff", font=font(14, bold=True),
                                          command=self.toggle_play)
        self._theater_btn.grid(row=0, column=1, padx=4)

        self._theater_time = ctk.CTkLabel(bar, text="0:00", font=font(12), text_color="#bbbbbb", width=48)
        self._theater_time.grid(row=0, column=2, padx=(10, 4))
        self._theater_slider = ctk.CTkSlider(bar, from_=0, to=max(self._duration, 1), height=14,
                                             fg_color="#333333", progress_color=C.ACCENT,
                                             button_color=C.ACCENT, command=self._on_seek_drag)
        self._theater_slider.grid(row=0, column=3, sticky="ew", padx=4)
        self._theater_slider.set(self.player.get_time() if self._player_ok() else 0)
        self._theater_slider.bind("<ButtonPress-1>", self._seek_press)
        self._theater_slider.bind("<ButtonRelease-1>", self._seek_release)

        t_total = ctk.CTkLabel(bar, text=utils.human_duration(self._duration), font=font(12),
                               text_color="#bbbbbb", width=48)
        t_total.grid(row=0, column=4, padx=4)
        close_btn = ctk.CTkButton(bar, text="Exit theater", width=96, height=32, corner_radius=8,
                                  fg_color="#2a2a2a", hover_color="#3a3a3a", text_color="#ffffff",
                                  font=font(12), command=self._close_theater)
        close_btn.grid(row=0, column=5, padx=(8, 12))
        self._theater_slider_ref = self._theater_slider
        self._theater_time_ref = self._theater_time

        try:
            win.update_idletasks()
            self.player._player.wid = canvas.winfo_id()
            win.focus_force()
        except Exception:
            pass
        win.bind("<Escape>", lambda e: self._close_theater())
        win.bind("<space>", lambda e: self.toggle_play())

    def _close_theater(self):
        win = self._theater
        self._theater = None
        if win is not None:
            try:
                win.destroy()
            except Exception:
                pass
        if self._player_ok():
            try:
                self.player._player.wid = self.video_canvas.winfo_id()
            except Exception:
                pass

    # ------------------------------------------------------------------ helpers used by views
    def submit_background(self, fn, *args):
        """Submit bounded non-network UI work without creating an unbounded thread per card."""
        if self._close_requested or self._closing:
            return None
        try:
            return self._background_pool.submit(fn, *args)
        except RuntimeError:
            return None

    def _handle_queue_change(self):
        if self._close_requested or self._closing:
            return
        try:
            self.store.save_queue(self.manager.persisted_queue())
        except Exception:
            pass
        self.post(self._on_queue_change)

    def _restore_queue(self):
        for item in self.store.load_queue():
            if not item.get("url"):
                continue
            # A process cannot restore an active worker; let yt-dlp resume its
            # .part file from the last persisted transfer checkpoint.
            if item.get("state") in (STATE_RUNNING, STATE_PAUSED, "canceling"):
                item["state"] = STATE_QUEUED
            try:
                self.manager.add(DownloadTask(item))
            except Exception:
                continue

    def enqueue(self, items: list[dict], toast=True):
        """Validate and enqueue individual YouTube videos without mutating view data."""
        added = duplicates = skipped = 0
        for raw in items or []:
            if not isinstance(raw, dict):
                skipped += 1
                continue
            item = dict(raw)
            if not item.get("url") and item.get("video_id"):
                item["url"] = f"https://www.youtube.com/watch?v={item['video_id']}"
            try:
                parsed = service.parse_input(str(item.get("url") or ""))
                if parsed.get("type") != "video":
                    raise service.ServiceError("Only individual YouTube videos can be queued.")
                item["url"] = parsed["url"]
            except service.ServiceError:
                skipped += 1
                continue
            task = DownloadTask(item)
            try:
                queued = self.manager.add(task)
            except RuntimeError:
                skipped += 1
                continue
            if queued is task:
                added += 1
            else:
                duplicates += 1
        if toast and (added or duplicates or skipped):
            if skipped:
                message = f"Added {added}; {duplicates} already queued; {skipped} unsupported"
            elif duplicates and not added:
                message = "Already in the download queue"
            elif duplicates:
                message = f"Added {added}; skipped {duplicates} already queued"
            else:
                message = f"Added {added} to downloads"
            self.toast.show(message, kind="info" if not skipped else "warn")
        self._refresh_status()
        return added

    def goto_downloads(self):
        self.show_view("downloads")

    # ------------------------------------------------------------------ shortcuts & loop
    def _bind_shortcuts(self):
        def _typing():
            try:
                w = self.focus_get()
                return w is not None and w.winfo_class() in ("Entry", "TEntry", "Text")
            except Exception:
                return False

        def on_space(_e):
            if not _typing():
                self.toggle_play()
                return "break"

        def on_left(_e):
            if not _typing() and self._player_ok():
                self.player.seek(-5, absolute=False)

        def on_right(_e):
            if not _typing() and self._player_ok():
                self.player.seek(5, absolute=False)

        def on_up(_e):
            if not _typing():
                v = min(100, float(self.volume_slider.get()) + 5)
                self.volume_slider.set(v)
                self._on_volume(v)

        def on_down(_e):
            if not _typing():
                v = max(0, float(self.volume_slider.get()) - 5)
                self.volume_slider.set(v)
                self._on_volume(v)

        self.bind_all("<space>", on_space, add="+")
        self.bind_all("<Left>", on_left, add="+")
        self.bind_all("<Right>", on_right, add="+")
        self.bind_all("<Up>", on_up, add="+")
        self.bind_all("<Down>", on_down, add="+")

    def post(self, fn, *args):
        """Thread-safe: queue fn(*args) to run on the Tk thread."""
        if self._closing or self._close_requested:
            return
        self._ui_queue.put((fn, args))

    def _pump(self):
        if self._closing or self._close_requested:
            return
        try:
            for _ in range(200):
                try:
                    fn, args = self._ui_queue.get_nowait()
                except queue.Empty:
                    break
                try:
                    fn(*args)
                except Exception:
                    pass
        finally:
            # periodic watch-position save (every ~15s)
            now = time.time()
            if self._current_entry and now - getattr(self, "_last_save", 0) > 15 and self._player_ok():
                self._last_save = now
                t = self.player.get_time()
                if t and t > 3:
                    try:
                        self.store.update_entry(self._current_entry.get("id"),
                                                watched_seconds=int(t))
                    except Exception:
                        pass
            # sync theater slider
            if self._theater is not None and self._player_ok() and not self._seeking:
                try:
                    t = self.player.get_time()
                    self._theater_slider.set(min(t, max(self._duration, 1)))
                    self._theater_time_ref.configure(text=utils.human_duration(t))
                except Exception:
                    pass
            self.after(80, self._pump)

    # ------------------------------------------------------------------ startup & close
    def _first_run_checks(self):
        # sanity: download dir exists
        try:
            utils.ensure_dir(self.cfg.get("download_dir") or utils.default_download_dir())
        except Exception:
            pass
        if not mpv_available() and sys.platform == "win32":
            # On Windows the release bundles mpv-2.dll; if missing, tell the user once.
            self.toast.show("Player engine (mpv-2.dll) not found — using external player", kind="warn", ms=4200)

    def _on_close(self):
        if self._closing or self._close_requested or self._close_prompt_open:
            return
        if self.manager.active_count() > 0:
            self._close_prompt_open = True
            ui_helpers.confirm_dialog(
                self,
                "Downloads are still active",
                "Cancel active transfers and exit? Your queue will be saved and can resume when TubeDesk opens again.",
                self._begin_shutdown,
                yes_text="Cancel and exit",
                danger=True,
                on_cancel=lambda: setattr(self, "_close_prompt_open", False),
            )
            return
        self._begin_shutdown()

    def _begin_shutdown(self):
        if self._closing or self._close_requested:
            return
        # Snapshot before cancellation changes running tasks to a terminal state.
        try:
            self.store.save_queue(self.manager.persisted_queue())
        except Exception:
            pass
        try:
            self.cfg["window"] = {
                "w": max(640, self.winfo_width()), "h": max(480, self.winfo_height()),
                "x": max(0, self.winfo_rootx()), "y": max(0, self.winfo_rooty()),
            }
            self.cfg["volume"] = int(float(self.volume_slider.get()))
            self.cfg["first_run"] = False
            config_mod.save_config(self.cfg)
        except Exception:
            pass

        self._close_requested = True
        try:
            self.title("TubeDesk — Stopping downloads…")
            self.status_lbl.configure(text="Stopping downloads safely…")
        except Exception:
            pass
        for view in list(getattr(self, "_views", {}).values()):
            try:
                if hasattr(view, "shutdown"):
                    view.shutdown()
            except Exception:
                pass
        try:
            self._background_pool.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
        try:
            self.manager.shutdown()
        except Exception:
            pass
        if self.manager.active_count() > 0:
            self.after(100, self._finish_close_when_idle)
        else:
            self._finalize_close()

    def _finish_close_when_idle(self):
        if self._closing:
            return
        if self.manager.active_count() > 0:
            try:
                self.after(100, self._finish_close_when_idle)
            except Exception:
                pass
            return
        self._finalize_close()

    def _finalize_close(self):
        if self._closing:
            return
        self._closing = True
        try:
            self.player.terminate()
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass


def _run_ci_smoke_test() -> int:
    """Exercise the packaged Windows runtime with an isolated user-data directory."""
    report = {}
    report_name = os.environ.get("TUBEDESK_SMOKE_REPORT")
    app = None
    result = 1
    try:
        if sys.platform != "win32":
            raise RuntimeError("The packaged runtime smoke test requires Windows.")
        if not report_name:
            raise RuntimeError("TUBEDESK_SMOKE_REPORT must point to the JSON report file.")
        data_dir = os.environ.get("TUBEDESK_DATA_DIR")
        if not data_dir:
            raise RuntimeError("TUBEDESK_DATA_DIR must point to an isolated smoke-test directory.")

        app = TubeDeskApp()
        app.update_idletasks()
        app.update()
        report["startup"] = True

        from . import player as player_module

        dll_path = player_module.libmpv_path()
        if not dll_path:
            raise RuntimeError("Bundled libmpv DLL was not found by the application.")
        import ctypes

        ctypes.WinDLL(dll_path)
        report["libmpv_dll_loaded"] = True
        report["libmpv_dll_path"] = dll_path
        if not app._player_ok():
            raise RuntimeError(f"Embedded PlayerBackend failed to initialize: {player_module.mpv_status()}")
        report["embedded_player_initialized"] = True

        for mode in ("dark", "light"):
            app.cfg["theme"] = mode
            app.cfg["accent"] = "Blue" if mode == "light" else "Red"
            if not config_mod.save_config(app.cfg):
                raise RuntimeError(f"Could not persist the {mode} theme configuration.")
            app.apply_theme()
            app.update_idletasks()
            app.update()
            if C.MODE != mode:
                raise RuntimeError(f"Theme switch to {mode} did not apply.")
            report[f"theme_{mode}"] = True

        parsed_video = service.parse_input("https://www.youtube.com/watch?v=abcdefghijk")
        if parsed_video.get("type") != "video":
            raise RuntimeError("TubeDesk did not parse a standard YouTube video URL.")
        report["url_parsing"] = True
        try:
            service.parse_input("file:///etc/passwd")
        except service.ServiceError:
            report["invalid_input_rejected"] = True
        else:
            raise RuntimeError("TubeDesk did not reject a non-YouTube file URL.")

        fixture = app.store.add_entry({
            "video_id": "abcdefghijk",
            "url": parsed_video["url"],
            "title": "Windows smoke fixture",
            "kind": "video",
        })
        if not app.store.update_entry(fixture["id"], favorite=True):
            raise RuntimeError("Could not favorite the Windows smoke library fixture.")
        reopened_store = Store()
        saved_fixture = reopened_store.get_entry(fixture["id"])
        if not saved_fixture or not saved_fixture.get("favorite"):
            raise RuntimeError("Library favorite did not persist across a store reload.")
        report["library_favorites_persisted"] = True

        queue_fixture = {
            "id": "ci-smoke-queue-item", "url": parsed_video["url"], "state": "queued",
        }
        app.store.save_queue([queue_fixture])
        if Store().load_queue() != [queue_fixture]:
            raise RuntimeError("Queued task data did not persist across a store reload.")
        report["queue_persistence"] = True

        runtime_versions = {}
        for name in ("ffmpeg.exe", "ffprobe.exe"):
            executable = utils.bundled_file(name)
            if not executable:
                raise RuntimeError(f"Bundled {name} was not found by the application.")
            completed = subprocess.run(
                [executable, "-version"], check=True, capture_output=True, text=True, timeout=30,
            )
            version = (completed.stdout or completed.stderr).splitlines()
            if not version:
                raise RuntimeError(f"Bundled {name} returned no version output.")
            runtime_versions[name] = version[0]
        report["ffmpeg_versions"] = runtime_versions

        app.cfg["theme"] = "light"
        app.cfg["accent"] = "Blue"
        app.cfg["volume"] = 42
        app.cfg["download_dir"] = str(Path(data_dir) / "downloads")
        if not config_mod.save_config(app.cfg):
            raise RuntimeError("Could not save smoke-test settings.")
        app.apply_theme()
        app.update_idletasks()
        persisted = config_mod.load_config()
        if (persisted["theme"] != "light" or persisted["accent"] != "Blue"
                or persisted["volume"] != 42 or persisted["download_dir"] != app.cfg["download_dir"]):
            raise RuntimeError("Settings did not survive a config save/load round trip.")
        report["settings_persisted"] = True
        report["config_path"] = str(config_mod.config_path())

        app.after(250, app._on_close)
        app.mainloop()
        if not app._closing:
            raise RuntimeError("TubeDesk did not close cleanly after the smoke test.")
        if app.player.available():
            raise RuntimeError("The embedded player was not terminated during shutdown.")
        persisted_after_close = config_mod.load_config()
        if persisted_after_close["theme"] != "light" or persisted_after_close["volume"] != 42:
            raise RuntimeError("Final application settings were not saved during shutdown.")
        report["clean_shutdown"] = True
        report["settings_saved_on_shutdown"] = True
        result = 0
    except Exception as exc:  # noqa: BLE001
        report["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        if app is not None and not getattr(app, "_closing", False):
            try:
                app._begin_shutdown()
                app.update_idletasks()
            except Exception as exc:  # noqa: BLE001
                report.setdefault("cleanup_error", f"{type(exc).__name__}: {exc}")
        if report_name:
            try:
                target = Path(report_name)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(json.dumps(report, indent=2), encoding="utf-8")
            except Exception:
                result = 1
    return result


def main():
    if "--ci-smoke-test" in sys.argv[1:]:
        raise SystemExit(_run_ci_smoke_test())
    app = TubeDeskApp()
    app.mainloop()


if __name__ == "__main__":
    main()
