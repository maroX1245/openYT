"""TubeDesk main window."""
from __future__ import annotations

import gc
import json
import logging
import os
import queue
import subprocess
import sys
import threading
import time
from functools import partial
from pathlib import Path

import customtkinter as ctk
from PIL import Image

from . import config as config_mod
from . import service, theme, utils
from . import ui as ui_helpers
from .downloader import (
    STATE_DONE,
    STATE_ERROR,
    STATE_PAUSED,
    STATE_QUEUED,
    STATE_RUNNING,
    DownloadManager,
    DownloadTask,
)
from .downloads_view import DownloadsView
from .library_view import LibraryView
from .logging_setup import configure_logging, export_diagnostic_report
from .notifications import (
    create_native_toast_activation_host,
    is_update_toast_activation,
    unregister_native_toast_identity,
    update_toast_tag,
)
from .player import PlayerBackend, mpv_available
from .search_view import SearchView
from .settings_view import SettingsView
from .store import Store
from .theme import C, font
from .ui import Toast, button
from .updater import (
    ReleaseAsset,
    UpdateCanceled,
    UpdateError,
    UpdateManager,
    download_asset,
    installation_type,
    stage_portable_update,
    verify_download,
)
from .workers import DaemonThreadPool

logger = logging.getLogger(__name__)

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
        configure_logging()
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
        self.updater = UpdateManager(utils.APP_VERSION)
        self._update_check_future = None
        self._update_download_future = None
        self._update_cancel_event: threading.Event | None = None
        self._update_release = None
        self._update_notification = None
        self._native_toast_activation_pending = False
        self._native_toast_host = None
        self._staged_portable_path: Path | None = None

        self._ui_queue: queue.Queue = queue.Queue()
        self._ui_lock = threading.Lock()
        self._ui_coalesced: dict[object, tuple] = {}
        self._theme_windows = []
        self._theme_deferred_draws = {}
        self._theme_deferred_recolors = {}
        self._closing = False
        self._close_requested = False
        self._close_prompt_open = False
        self._init_native_toast_activation()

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
            on_progress=lambda task: self.post(
                self._refresh_download_row, task.id, _coalesce=f"download-progress:{task.id}"
            ),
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
        """Recolor existing widgets in place, preserving views, playback, and dialogs."""
        started = time.perf_counter()
        profile_enabled = bool(os.environ.get("TUBEDESK_SMOKE_REPORT"))
        profile = {}

        palette_started = time.perf_counter()
        previous = theme.snapshot()
        theme.apply(self.cfg.get("theme", "dark"), self.cfg.get("accent", "Red"))
        current = theme.snapshot()
        if profile_enabled:
            profile["palette_prepare_seconds"] = time.perf_counter() - palette_started

        tracker = getattr(ctk, "AppearanceModeTracker", None)
        appearance_callback_count = 0
        appearance_image_callback_count = 0
        if profile_enabled:
            callbacks = tuple(getattr(tracker, "callback_list", ()) or ())
            appearance_callback_count = len(callbacks)
            appearance_image_callback_count = sum(
                getattr(callback, "_theme_image_callback", None)
                if hasattr(callback, "_theme_image_callback")
                else isinstance(getattr(getattr(callback, "__self__", None), "_image", None), ctk.CTkImage)
                for callback in callbacks
            )

        view_ids = {id(view): name for name, view in self._views.items()}
        hidden_view_ids = {
            id(view) for name, view in self._views.items() if name != self._current_view
        }

        def hidden_view_for_widget(widget):
            current_widget = widget
            while current_widget is not None:
                page = view_ids.get(id(current_widget))
                if page is not None:
                    return page if page != self._current_view else None
                current_widget = getattr(current_widget, "master", None)
            return None

        deferred_draws = {}
        with theme.batch_appearance_redraws(
            tracker, defer_redraw=hidden_view_for_widget, deferred_draws=deferred_draws,
        ) as redraw_profile:
            appearance_started = time.perf_counter()
            ctk.set_appearance_mode("dark" if C.MODE == "dark" else "light")
            if profile_enabled:
                profile["customtk_appearance_seconds"] = time.perf_counter() - appearance_started
                profile["appearance_callback_count"] = appearance_callback_count
                profile["appearance_image_callback_count"] = appearance_image_callback_count

            tree_stats = {} if profile_enabled else None
            recolor_started = time.perf_counter()
            changed = theme.recolor_widget_tree(
                self, previous, current, stats=tree_stats,
                skip_subtrees=hidden_view_ids,
            )
            if profile_enabled:
                profile["widget_tree_recolor_seconds"] = time.perf_counter() - recolor_started
                profile["widget_tree"] = tree_stats

            # These shell containers are ambiguous in the light palette (white
            # is shared by cards, the sidebar, and panels); retain their roles.
            shell_widget_times = {}
            shell_started = time.perf_counter()
            self.configure(fg_color=C.BG)
            shell_widget_times["root"] = time.perf_counter() - shell_started
            shell_started = time.perf_counter()
            self.sidebar.configure(fg_color=C.SIDEBAR)
            shell_widget_times["sidebar"] = time.perf_counter() - shell_started
            shell_started = time.perf_counter()
            self.content.configure(fg_color=C.BG)
            shell_widget_times["content"] = time.perf_counter() - shell_started
            shell_started = time.perf_counter()
            self.playerbar.configure(fg_color=C.SIDEBAR)
            shell_widget_times["playerbar"] = time.perf_counter() - shell_started
            if profile_enabled:
                profile["shell_configuration_seconds"] = sum(shell_widget_times.values())
                profile["shell_widget_seconds"] = shell_widget_times

            view_timings = {}
            for name, view in self._views.items():
                if name != self._current_view:
                    self._theme_deferred_recolors.setdefault(name, previous)
                    continue
                view_started = time.perf_counter()
                try:
                    apply_view_theme = getattr(view, "apply_theme", None)
                    if callable(apply_view_theme):
                        apply_view_theme()
                    else:
                        view.configure(fg_color=C.BG)
                except Exception:
                    logger.debug("Could not recolor a view container", exc_info=True)
                finally:
                    if profile_enabled:
                        view_timings[name] = time.perf_counter() - view_started
            if profile_enabled:
                profile["view_apply_seconds"] = view_timings

            # Theater is a separate toplevel; keep it open and preserve mpv's canvas.
            theater_started = time.perf_counter()
            theater_tree_stats = {} if profile_enabled else None
            if self._theater is not None:
                try:
                    changed += theme.recolor_widget_tree(
                        self._theater, previous, current, stats=theater_tree_stats,
                    )
                    self._theater.configure(fg_color=C.BG)
                    if getattr(self, "_theater_bar", None) is not None:
                        self._theater_bar.configure(fg_color=C.SIDEBAR)
                except Exception:
                    logger.debug("Could not recolor the theater window", exc_info=True)
            if profile_enabled:
                profile["theater_recolor_seconds"] = time.perf_counter() - theater_started
                profile["theater_widget_tree"] = theater_tree_stats

            auxiliary_started = time.perf_counter()
            active_windows = []
            auxiliary_tree_stats = []
            for window in self._theme_windows:
                try:
                    if window.winfo_exists():
                        window_stats = {} if profile_enabled else None
                        changed += theme.recolor_widget_tree(
                            window, previous, current, stats=window_stats,
                        )
                        if profile_enabled:
                            auxiliary_tree_stats.append(window_stats)
                        window.configure(fg_color=C.BG)
                        active_windows.append(window)
                except Exception:
                    logger.debug("Could not recolor an auxiliary window", exc_info=True)
            self._theme_windows = active_windows
            if profile_enabled:
                profile["auxiliary_window_recolor_seconds"] = time.perf_counter() - auxiliary_started
                profile["auxiliary_widget_trees"] = auxiliary_tree_stats

            status_started = time.perf_counter()
            self._update_theme_btn()
            theme_button_seconds = time.perf_counter() - status_started
            status_started = time.perf_counter()
            self._mark_nav(getattr(self, "_current_view", "search"))
            navigation_seconds = time.perf_counter() - status_started
            status_started = time.perf_counter()
            self._refresh_status()
            status_seconds = time.perf_counter() - status_started

        for page, draws in deferred_draws.items():
            self._theme_deferred_draws.setdefault(page, {}).update(draws)
        if profile_enabled:
            profile["deferred_redraw_count"] = redraw_profile["hidden_draws_deferred"]
            profile["visible_redraw_count"] = redraw_profile["draws_flushed"]
            profile["deferred_idle_update_count"] = redraw_profile["idle_updates_deferred"]
            profile["view_apply_seconds"] = view_timings
            profile["appearance_redraw_failures"] = redraw_profile["draw_failures"]

        elapsed = time.perf_counter() - started
        if profile_enabled:
            profile["theme_button_seconds"] = theme_button_seconds
            profile["navigation_seconds"] = navigation_seconds
            profile["status_refresh_seconds"] = status_seconds
            profile["navigation_status_seconds"] = theme_button_seconds + navigation_seconds + status_seconds
            profile["total_seconds"] = elapsed
            profile["recolored_properties_including_auxiliary"] = changed
        self._last_theme_profile = profile
        logger.info("Theme switch: mode=%s recolored_properties=%d elapsed=%.3fs",
                    C.MODE, changed, elapsed)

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
        previous = self._theme_deferred_recolors.get(key)
        if previous is not None:
            view = self._views[key]
            try:
                theme.recolor_widget_tree(view, previous, theme.snapshot())
                apply_view_theme = getattr(view, "apply_theme", None)
                if callable(apply_view_theme):
                    apply_view_theme()
            except Exception:
                logger.exception("Could not apply deferred theme colors to %s", key)
            else:
                self._theme_deferred_recolors.pop(key, None)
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
        self._flush_deferred_theme_draws(key)

    def _flush_deferred_theme_draws(self, key):
        """Redraw a page's existing widgets once when a themed view is revealed."""
        pending = getattr(self, "_theme_deferred_draws", {}).pop(key, {})
        flushed = 0
        failures = 0
        for widget_ref, draw_ref in pending.values():
            try:
                widget = widget_ref()
                draw = draw_ref()
                if widget is not None and draw is not None and widget.winfo_exists():
                    draw()
                    flushed += 1
            except Exception:
                failures += 1
                logger.debug("Could not flush a deferred theme redraw", exc_info=True)
        result = {"page": key, "pending": len(pending), "flushed": flushed, "failures": failures}
        self._theme_last_deferred_flush = result
        return result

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
                    self.player.on("time", lambda t: self.post(self._on_time, t, _coalesce="player-time"))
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

        bar = ctk.CTkFrame(win, fg_color=C.SIDEBAR, corner_radius=0, height=56)
        self._theater_bar = bar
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
        self._theater_bar = None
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

    def post(self, fn, *args, _coalesce=None, **kwargs):
        """Thread-safe UI-thread handoff; optional keys replace stale pending work."""
        if self._closing or self._close_requested or not callable(fn):
            return
        try:
            if _coalesce is None:
                self._ui_queue.put(("call", fn, args, kwargs))
                return
            with self._ui_lock:
                already_queued = _coalesce in self._ui_coalesced
                self._ui_coalesced[_coalesce] = (fn, args, kwargs)
                if not already_queued:
                    self._ui_queue.put(("coalesced", _coalesce))
        except Exception:
            logger.exception("Could not enqueue a UI callback")

    def _pump(self):
        if self._closing or self._close_requested:
            return
        try:
            for _ in range(200):
                if self._closing or self._close_requested:
                    break
                try:
                    item = self._ui_queue.get_nowait()
                except queue.Empty:
                    break
                if item[0] == "coalesced":
                    with self._ui_lock:
                        callback = self._ui_coalesced.pop(item[1], None)
                    if callback is None:
                        continue
                    fn, args, kwargs = callback
                else:
                    _kind, fn, args, kwargs = item
                try:
                    fn(*args, **kwargs)
                except Exception:
                    logger.exception("UI callback failed: %s", getattr(fn, "__qualname__", repr(fn)))
        finally:
            # A callback can initiate shutdown and destroy the root while this
            # pump is on the stack. Never touch widgets or schedule another Tk
            # callback after that transition.
            if not self._closing and not self._close_requested:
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
                try:
                    self.after(80, self._pump)
                except Exception:
                    logger.debug("Could not schedule another UI event pump", exc_info=True)

    # ------------------------------------------------------------------ startup & close
    def _first_run_checks(self):
        # sanity: download dir exists
        try:
            utils.ensure_dir(self.cfg.get("download_dir") or utils.default_download_dir())
        except Exception:
            logger.exception("Could not create the configured download directory")
        if not mpv_available() and sys.platform == "win32":
            # On Windows the release bundles mpv-2.dll; if missing, tell the user once.
            self.toast.show("Player engine (mpv-2.dll) not found — using external player", kind="warn", ms=4200)
        if (self.cfg.get("auto_check_updates", True)
                and os.environ.get("TUBEDESK_DISABLE_AUTO_UPDATE_CHECK") != "1"):
            self.check_for_updates(force=False, automatic=True)

    def _set_update_ui(self, text: str, *, check_busy=False, download_busy=False,
                       action_text: str | None = None, action=None, action_enabled=False):
        try:
            view = self._views.get("settings")
            if view is not None:
                view.set_update_state(
                    text, check_busy=check_busy, download_busy=download_busy,
                    action_text=action_text, action=action, action_enabled=action_enabled,
                )
        except Exception:
            logger.debug("Could not update the Settings updater controls", exc_info=True)

    def _update_install_type(self) -> str:
        if sys.platform != "win32":
            return "source"
        return installation_type()

    def _init_native_toast_activation(self):
        if sys.platform != "win32" or self._update_install_type() != "installer":
            return
        icon_path = Path(utils.resource_path("assets/icon.ico"))
        self._native_toast_host = create_native_toast_activation_host(
            self._on_native_toast_activated,
            executable=sys.executable,
            icon_path=icon_path,
        )
        if self._native_toast_host is None:
            logger.info("Installed Windows toast activation is unavailable; update notices will use the in-app UI")

    def _on_native_toast_activated(self, event):
        # The activation event can arrive while host initialization is finishing,
        # before create_native_toast_activation_host() returns and stores its handle.
        if not is_update_toast_activation(event):
            return
        self.post(self._handle_native_toast_activation, _coalesce="native-update-activation")

    def _handle_native_toast_activation(self):
        if self._close_requested or self._closing:
            return
        self._native_toast_activation_pending = True
        try:
            self.deiconify()
            self.lift()
            self.focus_force()
        except Exception:
            logger.debug("Could not foreground TubeDesk after a notification activation", exc_info=True)
        self.show_view("settings")
        check = self._update_check_future
        if check is None or check.done():
            self.check_for_updates(force=True, automatic=True)

    def check_for_updates(self, *, force=True, automatic=False):
        """Start a non-blocking GitHub Releases check and report only validated metadata."""
        if self._close_requested or self._closing:
            return
        existing = self._update_check_future
        if existing is not None and not existing.done():
            if not automatic:
                self.toast.show("Update check is already running", kind="info")
            return
        self._set_update_ui("Checking GitHub Releases…", check_busy=True)

        def work():
            try:
                release = self.updater.check_for_updates(force=force)
                self.post(self._on_update_check, release, automatic, None,
                          _coalesce="update-check-result")
            except Exception as exc:
                logger.exception("GitHub Releases update check failed")
                self.post(self._on_update_check, None, automatic, exc,
                          _coalesce="update-check-result")

        future = self.submit_background(work)
        self._update_check_future = future
        if future is None:
            activated = self._native_toast_activation_pending
            self._native_toast_activation_pending = False
            self._set_update_ui("Background workers are busy; try again shortly.")
            if not automatic or activated:
                self.toast.show("Couldn't start the update check", kind="warn")

    def _on_update_check(self, release, automatic: bool, error):
        self._update_check_future = None
        activated = self._native_toast_activation_pending
        self._native_toast_activation_pending = False
        if error is not None:
            message = utils.clean_error(error)
            logger.info("Update check failed: %s", type(error).__name__)
            self._set_update_ui(f"Update check failed · {message}")
            if not automatic or activated:
                self.toast.show(f"Update check failed: {message}", kind="warn", ms=4200)
            return
        if release is None:
            state = self.updater.state
            status = str(state.get("last_status") or "No new release information.")
            self._set_update_ui(status)
            if activated:
                self.toast.show("This TubeDesk update is no longer available.", kind="info", ms=4200)
            return

        self._update_release = release
        if self.updater.update_available(release):
            install_kind = self._update_install_type()
            can_download = install_kind in ("installer", "portable")
            status = f"Update available · TubeDesk {release.version}"
            pending = self.updater.pending_update() if can_download else None
            pending_for_release = bool(
                pending and pending.get("version") == release.version
                and pending.get("kind") == install_kind
            )
            if not can_download:
                status += " · use the official release page to update this build"
                action_text = "View release"
                action = partial(self._open_release_page, release)
            elif pending_for_release:
                action_text = "Install update" if install_kind == "installer" else "Stage portable update"
                action = self.confirm_update_install if install_kind == "installer" else self.confirm_stage_portable_update
            else:
                action_text = "Download update"
                action = partial(self.confirm_update_download, release)
            self._set_update_ui(status, action_text=action_text, action=action, action_enabled=True)
            if activated:
                if pending_for_release:
                    action()
                elif can_download:
                    self.confirm_update_download(release)
                else:
                    self._open_release_page(release)
                return
            show_notice = not automatic or not self.updater.was_notified(release.version)
            if show_notice:
                self.updater.remember_notification(release.version)
                self._show_update_notification(release, can_download=can_download)
        else:
            self._set_update_ui(f"TubeDesk is up to date · v{utils.APP_VERSION}")
            if not automatic or activated:
                message = "This TubeDesk update is no longer available." if activated else "TubeDesk is up to date"
                self.toast.show(message, kind="info" if activated else "ok")

    def _show_update_notification(self, release, *, can_download: bool):
        old = self._update_notification
        if old is not None:
            try:
                old.close()
            except Exception:
                logger.debug("Could not close an earlier update notification", exc_info=True)
        if can_download:
            action = partial(self.confirm_update_download, release)
            action_text = "Download Update"
        else:
            action = partial(self._open_release_page, release)
            action_text = "View Release"
        try:
            self._update_notification = ui_helpers.UpdateNotification(
                self, utils.APP_VERSION, release, action,
                on_later=lambda version=release.version: self.updater.remember_notification(version, dismissed=True),
                action_text=action_text,
            )
        except Exception:
            self._update_notification = None
            logger.exception("Could not display native or in-app update notification")
            self.toast.show(f"TubeDesk {release.version} update available", kind="info", ms=5000)

    def _open_release_page(self, release=None):
        import webbrowser

        url = str(getattr(release, "html_url", "") or utils.REPO_URL + "/releases")
        release_root = utils.REPO_URL + "/releases"
        if url == release_root or url.startswith(release_root + "/"):
            webbrowser.open(url)
        else:
            webbrowser.open(release_root)

    def confirm_update_download(self, release=None):
        release = release or self._update_release or self.updater.release
        if release is None:
            self.toast.show("Check for updates before downloading", kind="warn")
            return
        install_kind = self._update_install_type()
        if install_kind not in ("installer", "portable"):
            self._open_release_page(release)
            return
        try:
            asset = release.asset_for(install_kind)
        except UpdateError as exc:
            self.toast.show(str(exc), kind="error", ms=4200)
            return
        message = (
            f"Download TubeDesk {release.version} ({utils.human_size(asset.size)}) from the official GitHub release?\n\n"
            f"Published SHA-256: {asset.sha256}\n\n"
            "The download will use HTTPS and will not be run or replace files automatically. "
            "TubeDesk will verify this digest before making the update available."
        )
        ui_helpers.confirm_dialog(
            self, "Download verified update?", message,
            lambda: self._start_update_download(release, asset, install_kind),
            yes_text="Download", danger=False,
        )

    def _start_update_download(self, release, asset: ReleaseAsset, install_kind: str):
        if self._update_download_future is not None and not self._update_download_future.done():
            self.toast.show("An update download is already running", kind="info")
            return
        cancel_event = threading.Event()
        self._update_cancel_event = cancel_event
        self._set_update_ui(f"Downloading {asset.name} · 0%", download_busy=True)

        def progress(downloaded, total):
            percent = int(downloaded * 100 / total) if total else 0
            self.post(self._update_download_progress, downloaded, total, percent,
                      _coalesce="update-download-progress")

        def work():
            try:
                path = download_asset(
                    asset, tag_name=release.tag_name, install_type=install_kind,
                    cancel_event=cancel_event, progress_callback=progress,
                )
                self.updater.record_download(release, asset, install_kind, path)
                self.post(self._on_update_downloaded, release, asset, install_kind, path,
                          _coalesce="update-download-result")
            except UpdateCanceled as exc:
                self.post(self._on_update_download_error, exc, _coalesce="update-download-result")
            except Exception as exc:
                logger.exception("Verified update download failed")
                self.post(self._on_update_download_error, exc, _coalesce="update-download-result")

        future = self.submit_background(work)
        self._update_download_future = future
        if future is None:
            self._update_cancel_event = None
            self._set_update_ui("Background workers are busy; try again shortly.")
            self.toast.show("Couldn't start the update download", kind="warn")

    def _update_download_progress(self, downloaded: int, total: int, percent: int):
        self._set_update_ui(
            f"Downloading update · {percent}% ({utils.human_size(downloaded)} / {utils.human_size(total)})",
            download_busy=True,
        )

    def _on_update_downloaded(self, release, asset, install_kind, path: Path):
        self._update_download_future = None
        self._update_cancel_event = None
        if install_kind == "installer":
            status = f"Verified TubeDesk {release.version} installer is ready. It will run only after confirmation."
            action_text, action = "Install update", self.confirm_update_install
        else:
            status = f"Verified TubeDesk {release.version} portable ZIP is ready. Stage it for manual replacement."
            action_text, action = "Stage portable update", self.confirm_stage_portable_update
        self._set_update_ui(status, action_text=action_text, action=action, action_enabled=True)
        self.toast.show("Update downloaded and SHA-256 verified", kind="ok", ms=4000)
        logger.info("Verified update downloaded: version=%s kind=%s size=%d", release.version, install_kind, path.stat().st_size)

    def _on_update_download_error(self, error):
        self._update_download_future = None
        self._update_cancel_event = None
        if isinstance(error, UpdateCanceled):
            message = "Update download canceled"
            kind = "info"
        else:
            message = utils.clean_error(error)
            kind = "error"
        self._set_update_ui(message)
        self.toast.show(message, kind=kind, ms=4200)

    def cancel_update_download(self):
        event = self._update_cancel_event
        if event is not None:
            event.set()
            self._set_update_ui("Canceling update download…", download_busy=True)

    def _fresh_asset_for_pending(self, pending: dict) -> ReleaseAsset:
        release = self.updater.check_latest_uncached()
        if release.version != pending.get("version") or not self.updater.update_available(release):
            raise UpdateError("The saved update is no longer the latest version. Check for updates and download it again.")
        kind = str(pending.get("kind") or "")
        asset = release.asset_for(kind)
        if (asset.name != pending.get("asset_name") or asset.size != int(pending.get("size") or 0)
                or asset.sha256 != pending.get("sha256")):
            raise UpdateError("The saved update does not match the latest official release metadata.")
        return asset

    def confirm_update_install(self):
        pending = self.updater.pending_update()
        if not pending or pending.get("kind") != "installer":
            self.toast.show("No verified installer update is ready", kind="warn")
            return
        if sys.platform != "win32" or self._update_install_type() != "installer":
            self.toast.show("This verified installer can only be run from its Windows installation", kind="warn")
            return
        message = (
            f"Launch the verified TubeDesk {pending['version']} installer and close TubeDesk?\n\n"
            "The installer will ask Windows for any permissions it needs. The current application will not "
            "silently install updates, and your user data is kept outside the install directory."
        )
        ui_helpers.confirm_dialog(
            self, "Install TubeDesk update?", message,
            lambda data=dict(pending): self._verify_installer_before_launch(data),
            yes_text="Close and launch installer", danger=True,
        )

    def _verify_installer_before_launch(self, pending: dict):
        path = Path(pending["path"])
        self._set_update_ui("Rechecking official release and installer integrity…", check_busy=True)

        def work():
            try:
                asset = self._fresh_asset_for_pending(pending)
                valid = verify_download(path, asset)
                self.post(self._on_installer_verified, path, valid, _coalesce="update-installer-verify")
            except Exception as exc:
                logger.exception("Installer re-verification failed")
                self.post(self._on_update_download_error, exc, _coalesce="update-installer-verify")

        if self.submit_background(work) is None:
            self._set_update_ui("Background workers are busy; try again shortly.")

    def _on_installer_verified(self, path: Path, valid: bool):
        if not valid:
            self._set_update_ui("Installer file changed or failed SHA-256 verification; it was not run.")
            self.toast.show("Installer integrity check failed; update was not run", kind="error", ms=4500)
            return
        try:
            subprocess.Popen([str(path)], shell=False, close_fds=True)
        except Exception as exc:
            logger.exception("Could not launch the confirmed installer")
            self._set_update_ui(f"Could not launch installer · {utils.clean_error(exc)}")
            self.toast.show("Could not launch the installer", kind="error")
            return
        self._set_update_ui("Installer launched. TubeDesk is closing…")
        self._begin_shutdown()

    def confirm_stage_portable_update(self):
        pending = self.updater.pending_update()
        if not pending or pending.get("kind") != "portable":
            self.toast.show("No verified portable update is ready", kind="warn")
            return
        message = (
            f"Stage the verified TubeDesk {pending['version']} portable ZIP into a new folder under your user data?\n\n"
            "TubeDesk will not overwrite the running installation. After staging, close TubeDesk, back up or rename "
            "your current portable folder, then copy the staged files manually."
        )
        ui_helpers.confirm_dialog(
            self, "Stage portable update?", message,
            lambda data=dict(pending): self._stage_portable_update(data),
            yes_text="Stage update", danger=False,
        )

    def _stage_portable_update(self, pending: dict):
        path = Path(pending["path"])
        self._set_update_ui("Rechecking official release and ZIP integrity…", check_busy=True)

        def work():
            try:
                asset = self._fresh_asset_for_pending(pending)
                if not verify_download(path, asset):
                    raise UpdateError("Portable update failed its SHA-256 recheck; it was not staged.")
                folder = stage_portable_update(path, version=pending["version"])
                self.post(self._on_portable_staged, folder, _coalesce="update-portable-stage")
            except Exception as exc:
                logger.exception("Portable update staging failed")
                self.post(self._on_update_download_error, exc, _coalesce="update-portable-stage")

        if self.submit_background(work) is None:
            self._set_update_ui("Background workers are busy; try again shortly.")

    def _on_portable_staged(self, folder: Path):
        self._staged_portable_path = folder
        self._set_update_ui(
            f"Portable update staged at {folder}. Close TubeDesk and manually replace your current folder.",
            action_text="Open staged folder", action=self.open_staged_portable_update, action_enabled=True,
        )
        self.toast.show("Portable update staged; no installation files were replaced", kind="ok", ms=4500)

    def open_staged_portable_update(self):
        folder = self._staged_portable_path
        if folder is None or not folder.is_dir():
            self.toast.show("Stage the portable update first", kind="warn")
            return
        utils.open_in_explorer(str(folder))

    def export_diagnostics(self, destination):
        def work():
            try:
                path = export_diagnostic_report(destination, utils.APP_VERSION)
                self.post(self.toast.show, f"Diagnostic report saved: {path.name}", kind="ok")
            except Exception as exc:
                logger.exception("Diagnostic export failed")
                self.post(self.toast.show, f"Diagnostic export failed: {utils.clean_error(exc)}", kind="error")

        if self.submit_background(work) is None:
            self.toast.show("Background workers are busy; try again shortly", kind="warn")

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
        if self._update_cancel_event is not None:
            self._update_cancel_event.set()
        for future in (self._update_check_future, self._update_download_future):
            if future is not None:
                future.cancel()
        notification = self._update_notification
        if notification is not None:
            try:
                notification.close()
            except Exception:
                logger.debug("Could not close the update notification during shutdown", exc_info=True)
            self._update_notification = None
        activation_host = self._native_toast_host
        if activation_host is not None:
            try:
                activation_host.close()
            except Exception:
                logger.debug("Could not stop the toast activation listener during shutdown", exc_info=True)
            self._native_toast_host = None
        try:
            self.title("TubeDesk — Stopping background work…")
            self.status_lbl.configure(text="Stopping background work and downloads safely…")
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
        if self.manager.active_count() > 0 or self._background_pool.pending_count > 0:
            self.after(100, self._finish_close_when_idle)
        else:
            self._finalize_close()

    def _finish_close_when_idle(self):
        if self._closing:
            return
        if self.manager.active_count() > 0 or self._background_pool.pending_count > 0:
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
            logger.debug("Could not terminate the player during shutdown", exc_info=True)
        try:
            self.updater.close()
        except Exception:
            logger.debug("Could not close the updater HTTP session", exc_info=True)
        try:
            self.destroy()
        except Exception:
            pass


def _windows_working_set_bytes() -> int | None:
    """Read this process's working set without adding a runtime dependency."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class ProcessMemoryCountersEx(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
                ("PrivateUsage", ctypes.c_size_t),
            ]

        counters = ProcessMemoryCountersEx()
        counters.cb = ctypes.sizeof(counters)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        psapi.GetProcessMemoryInfo.argtypes = (
            wintypes.HANDLE, ctypes.POINTER(ProcessMemoryCountersEx), wintypes.DWORD,
        )
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        if not psapi.GetProcessMemoryInfo(ctypes.windll.kernel32.GetCurrentProcess(),
                                          ctypes.byref(counters), counters.cb):
            return None
        return int(counters.WorkingSetSize)
    except Exception:
        logger.debug("Could not read process working-set memory", exc_info=True)
        return None


def _smoke_widget_state(root) -> dict:
    """Snapshot live Tk widget and CTkImage identities without changing them."""
    widget_ids = set()
    images = {}
    stack = [root]
    while stack:
        widget = stack.pop()
        widget_id = id(widget)
        if widget_id in widget_ids:
            continue
        widget_ids.add(widget_id)
        image = getattr(widget, "_image", None)
        if isinstance(image, ctk.CTkImage):
            images[id(image)] = image
        try:
            stack.extend(widget.winfo_children())
        except Exception:  # noqa: BLE001, S110 - widgets may close while the smoke snapshot runs.
            pass
    return {
        "widget_ids": widget_ids,
        "image_ids": set(images),
        "image_cache_entries": sum(
            len(getattr(image, "_scaled_light_photo_images", {}))
            + len(getattr(image, "_scaled_dark_photo_images", {}))
            for image in images.values()
        ),
        "appearance_callbacks": len(
            getattr(getattr(ctk, "AppearanceModeTracker", None), "callback_list", ()) or ()
        ),
        "appearance_callback_ids": frozenset(
            id(callback) for callback in (
                getattr(getattr(ctk, "AppearanceModeTracker", None), "callback_list", ()) or ()
            )
        ),
    }


def _smoke_pending_after_count(root) -> int | None:
    """Count scheduled Tk timer callbacks without running or rescheduling them."""
    try:
        return len(root.tk.splitlist(root.tk.call("after", "info")))
    except Exception:  # noqa: BLE001 - Tk can reject the query during shutdown.
        return None


def _run_ci_smoke_test() -> int:
    """Exercise the packaged Windows runtime with an isolated user-data directory."""
    report = {}
    previous_auto_check = os.environ.get("TUBEDESK_DISABLE_AUTO_UPDATE_CHECK")
    os.environ["TUBEDESK_DISABLE_AUTO_UPDATE_CHECK"] = "1"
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

        startup_started = time.perf_counter()
        app = TubeDeskApp()
        app.update_idletasks()
        app.update()
        report["startup"] = True
        report["startup_seconds"] = time.perf_counter() - startup_started
        report["installation_type"] = app._update_install_type()
        expected_install_type = os.environ.get("TUBEDESK_EXPECT_INSTALL_TYPE")
        if expected_install_type and report["installation_type"] != expected_install_type:
            raise RuntimeError(
                f"Expected {expected_install_type} installation, detected {report['installation_type']}."
            )

        if not app._player_ok():
            raise RuntimeError("The embedded PlayerBackend failed before the playback fixture.")
        ffmpeg = utils.bundled_file("ffmpeg.exe")
        if not ffmpeg:
            raise RuntimeError("Bundled FFmpeg was not found for the local playback fixture.")
        player_fixture = Path(data_dir) / "player-smoke.mp4"
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
             "color=c=black:s=160x90:r=10:d=30", "-an", "-c:v", "mpeg4", "-pix_fmt",
             "yuv420p", "-y", str(player_fixture)],
            check=True, capture_output=True, text=True, timeout=30,
        )
        app.play_entry({"filepath": str(player_fixture), "title": "Local Player smoke fixture", "kind": "video"})
        player_deadline = time.monotonic() + 15
        while time.monotonic() < player_deadline and app.player.get_duration() < 1:
            app.update()
            time.sleep(0.03)
        player_duration = app.player.get_duration()
        if player_duration < 20 or app.player._loaded_path != str(player_fixture):
            raise RuntimeError(f"Local Player fixture did not load (duration={player_duration:.3f}s).")
        report["player_playback_started"] = True
        report["player_fixture_duration_seconds"] = player_duration

        # Theme-switch stress fixture: retain populated Search, live Player media,
        # and open auxiliary windows while exercising every page repeatedly.
        from types import SimpleNamespace

        from . import ui as ui_helpers
        search = app._views["search"]
        fixture_results = [{
            "id": "", "url": "", "title": f"Theme smoke result {index}",
            "uploader": "Fixture", "duration": 30, "thumbnail": "",
        } for index in range(48)]
        search.entry.insert(0, "theme smoke fixture")
        search_render_started = time.perf_counter()
        search._on_results(search._search_generation, fixture_results,
                           {"type": "search", "query": "theme smoke fixture"}, None, network_seconds=0)
        app.update_idletasks()
        report["search_render_seconds"] = time.perf_counter() - search_render_started
        report["search_fixture_results"] = len(search._results)
        if not 0 < len(search._rows) <= 12:
            raise RuntimeError("Search results did not render any rows within the 12-row bound.")

        # Verify a deliberately delayed service call runs off the Tk thread. The
        # fixture is mocked; this measures UI responsiveness, not YouTube latency.
        responsive_event = threading.Event()
        responsive_at = []
        original_fetch = service.fetch

        def delayed_fetch(_parsed, _cfg):
            time.sleep(0.2)
            return fixture_results[:8]

        try:
            service.fetch = delayed_fetch
            search.entry.delete(0, "end")
            search.entry.insert(0, "background responsiveness fixture")
            responsiveness_started = time.perf_counter()
            app.after(10, lambda: (responsive_at.append(time.perf_counter() - responsiveness_started),
                                   responsive_event.set()))
            search.do_search()
            responsiveness_deadline = time.monotonic() + 3
            while (time.monotonic() < responsiveness_deadline
                   and (not responsive_event.is_set() or search._loading)):
                app.update()
                time.sleep(0.005)
            if not responsive_event.is_set() or search._loading:
                raise RuntimeError("The delayed Search fixture blocked or failed to return to the UI thread.")
            report["search_responsiveness_seconds"] = responsive_at[0]
            report["search_background_responsive"] = True
        finally:
            service.fetch = original_fetch
        search._on_results(search._search_generation, fixture_results,
                           {"type": "search", "query": "theme smoke fixture"}, None, network_seconds=0)
        app.update_idletasks()

        library = app._views["library"]
        library_entries = [{
            "video_id": "", "url": "", "title": f"Library smoke item {index}",
            "uploader": "Fixture", "kind": "video", "filepath": "",
        } for index in range(1000)]
        fixture_insert_started = time.perf_counter()
        app.store.add_entries(library_entries[:500])
        report["library_500_fixture_insert_seconds"] = time.perf_counter() - fixture_insert_started
        library_start = time.perf_counter()
        library.refresh()
        app.update_idletasks()
        library_500_render_seconds = time.perf_counter() - library_start
        if len(library._shown_entries) != 500 or not 0 < len(library._cards) <= 20:
            raise RuntimeError("The library did not render 500 items within its virtual render bound.")
        report["library_500_initial_cards"] = len(library._cards)
        report["library_500_render_seconds"] = library_500_render_seconds

        fixture_insert_started = time.perf_counter()
        app.store.add_entries(library_entries[500:])
        report["library_1000_fixture_insert_seconds"] = time.perf_counter() - fixture_insert_started
        library_start = time.perf_counter()
        library.refresh()
        app.update_idletasks()
        library_1000_render_seconds = time.perf_counter() - library_start
        if len(library._shown_entries) != 1000 or not 0 < len(library._cards) <= 20:
            raise RuntimeError("The library did not render 1,000 items within its virtual render bound.")
        report["library_fixture_count"] = len(library._shown_entries)
        report["library_initial_cards"] = len(library._cards)
        report["library_1000_initial_cards"] = len(library._cards)
        report["library_1000_render_seconds"] = library_1000_render_seconds
        report["library_render_seconds"] = library_1000_render_seconds
        report["library_virtualized"] = (
            len(library._shown_entries) == 1000 and 0 < len(library._cards) <= 20
        )
        player_bar = app.playerbar
        video_canvas = app.video_canvas
        downloads = app._views["downloads"]
        manager_queue = app.manager.queue
        download_fixture = DownloadTask({
            "id": "ci-smoke-download-row", "url": "https://www.youtube.com/watch?v=abcdefghijk",
            "title": "Offline Downloads UI fixture", "state": STATE_QUEUED,
        })
        app.manager.queue = lambda: [download_fixture]
        downloads.rebuild()
        if len(downloads._rows) != 1 or "1 total" not in downloads.summary.cget("text"):
            raise RuntimeError("The Downloads view did not render its queued task fixture.")
        report["downloads_queued_row_rendered"] = True
        search_identity = id(search)
        library_identity = id(library)
        downloads_identity = id(downloads)
        settings_identity = id(app._views["settings"])
        search_result_ids = tuple(id(item) for item in search._results)
        search_row_ids = tuple(id(row) for row in search._rows)
        library_card_ids = tuple(id(card) for card in library._cards)
        library_entry_ids = tuple(id(entry) for entry in library._shown_entries)
        library_data_key = library._data_key
        download_row_ids = {key: id(row) for key, row in downloads._rows.items()}
        player_backend = app.player
        player_mpv_instance = getattr(app.player, "_player", None)
        # Keep the deterministic smoke fixtures image-stable: every card/row
        # already owns its placeholder CTkImage, and no fixture has a video id.
        # This prevents unrelated delayed thumbnail callbacks from racing the
        # theme measurement while still measuring all existing image callbacks.
        for row in search._rows:
            row._thumb_requested = True
        for card in library._cards:
            card._thumb_requested = True
        player_bar = app.playerbar
        video_canvas = app.video_canvas
        if C.MODE != "dark":
            raise RuntimeError(f"Theme smoke expected an initial Dark mode, got {C.MODE!r}.")

        from . import library_view as library_module
        from . import search_view as search_module

        theme_timings = []
        theme_switch_details = []
        image_profile = {"calls": 0, "seconds": 0.0, "cache_hits": 0, "cache_misses": 0}
        network_profile = {"fetch": 0, "video_info": 0}
        thumbnail_profile = {"search": 0, "library": 0}
        library_refresh_profile = {"calls": 0, "seconds": 0.0}
        downloads_rebuild_profile = {"calls": 0, "seconds": 0.0}
        appearance_callback_profile = {
            "calls": 0, "seconds": 0.0, "failures": 0,
            "image_calls": 0, "image_seconds": 0.0, "by_widget_class": {},
        }
        appearance_callback_current = {
            "calls": 0, "seconds": 0.0, "failures": 0,
            "image_calls": 0, "image_seconds": 0.0, "by_widget_class": {},
        }
        appearance_tracker = ctk.AppearanceModeTracker
        original_appearance_callbacks = tuple(appearance_tracker.callback_list)
        original_create_scaled = ctk.CTkImage.create_scaled_photo_image
        original_fetch = service.fetch
        original_fetch_video_info = service.fetch_video_info
        original_search_ensure = search_module.ensure_thumb
        original_library_ensure = library_module.ensure_thumb
        original_library_refresh = library.refresh
        original_downloads_rebuild = downloads.rebuild

        def empty_appearance_profile():
            return {
                "calls": 0, "seconds": 0.0, "failures": 0,
                "image_calls": 0, "image_seconds": 0.0, "by_widget_class": {},
            }

        def make_measured_appearance_callback(callback):
            owner = getattr(callback, "__self__", None)
            widget_class = type(owner).__name__ if owner is not None else "<unbound>"
            image_callback = isinstance(getattr(owner, "_image", None), ctk.CTkImage)

            def measured_appearance_callback(mode):
                started = time.perf_counter()
                failed = False
                try:
                    return callback(mode)
                except Exception:  # noqa: BLE001 - match CustomTkinter callback error isolation.
                    failed = True
                    return None
                finally:
                    elapsed = time.perf_counter() - started
                    for target in (appearance_callback_profile, appearance_callback_current):
                        target["calls"] += 1
                        target["seconds"] += elapsed
                        target["failures"] += int(failed)
                        if image_callback:
                            target["image_calls"] += 1
                            target["image_seconds"] += elapsed
                        class_stats = target["by_widget_class"].setdefault(
                            widget_class, {"calls": 0, "seconds": 0.0, "image_calls": 0,
                             "image_seconds": 0.0, "failures": 0},
                        )
                        class_stats["calls"] += 1
                        class_stats["seconds"] += elapsed
                        class_stats["failures"] += int(failed)
                        if image_callback:
                            class_stats["image_calls"] += 1
                            class_stats["image_seconds"] += elapsed

            measured_appearance_callback._theme_image_callback = image_callback
            measured_appearance_callback._theme_widget_class = widget_class
            measured_appearance_callback._theme_original_callback = callback
            return measured_appearance_callback

        def measured_create_scaled(image, widget_scaling, appearance_mode):
            scaled_size = image._get_scaled_size(widget_scaling)
            if appearance_mode == "light":
                cache = image._scaled_light_photo_images if image._light_image is not None else image._scaled_dark_photo_images
            else:
                cache = image._scaled_dark_photo_images if image._dark_image is not None else image._scaled_light_photo_images
            cache_hit = scaled_size in cache
            image_started = time.perf_counter()
            try:
                return original_create_scaled(image, widget_scaling, appearance_mode)
            finally:
                image_profile["calls"] += 1
                image_profile["seconds"] += time.perf_counter() - image_started
                image_profile["cache_hits"] += int(cache_hit)
                image_profile["cache_misses"] += int(not cache_hit)

        def counted_fetch(*args, **kwargs):
            network_profile["fetch"] += 1
            return original_fetch(*args, **kwargs)

        def counted_fetch_video_info(*args, **kwargs):
            network_profile["video_info"] += 1
            return original_fetch_video_info(*args, **kwargs)

        def counted_search_ensure(*args, **kwargs):
            thumbnail_profile["search"] += 1
            return original_search_ensure(*args, **kwargs)

        def counted_library_ensure(*args, **kwargs):
            thumbnail_profile["library"] += 1
            return original_library_ensure(*args, **kwargs)

        def counted_library_refresh(*args, **kwargs):
            refresh_started = time.perf_counter()
            try:
                return original_library_refresh(*args, **kwargs)
            finally:
                library_refresh_profile["calls"] += 1
                library_refresh_profile["seconds"] += time.perf_counter() - refresh_started

        def counted_downloads_rebuild(*args, **kwargs):
            rebuild_started = time.perf_counter()
            try:
                return original_downloads_rebuild(*args, **kwargs)
            finally:
                downloads_rebuild_profile["calls"] += 1
                downloads_rebuild_profile["seconds"] += time.perf_counter() - rebuild_started

        theme_pages = ("search", "library", "downloads", "settings", "embedded_player")
        theme_cases = [("search", "light"), ("search", "dark")]
        theme_cases.extend(("search", "light" if index % 2 == 0 else "dark") for index in range(18))
        for page in theme_pages[1:]:
            theme_cases.extend((page, "light" if index % 2 == 0 else "dark") for index in range(20))
        page_switch_counts = {page: 0 for page in theme_pages}
        page_timings = {page: [] for page in theme_pages}
        appearance_tracker.callback_list[:] = [
            make_measured_appearance_callback(callback)
            for callback in original_appearance_callbacks
        ]
        ctk.CTkImage.create_scaled_photo_image = measured_create_scaled
        library.refresh = counted_library_refresh
        downloads.rebuild = counted_downloads_rebuild
        service.fetch = counted_fetch
        service.fetch_video_info = counted_fetch_video_info
        search_module.ensure_thumb = counted_search_ensure
        library_module.ensure_thumb = counted_library_ensure
        try:
            tk_thread_id = threading.get_ident()
            for index, (page, mode) in enumerate(theme_cases):
                visible_page = "search" if page == "embedded_player" else page
                if getattr(app, "_current_view", None) != visible_page:
                    app.show_view(visible_page)
                    app.update_idletasks()
                    app.update()
                if app._theme_deferred_draws.get(visible_page):
                    raise RuntimeError(f"Deferred theme redraws were not flushed before showing {visible_page}.")

                accent = "Blue" if mode == "light" else "Red"
                from_mode = C.MODE
                app.cfg["theme"] = mode
                app.cfg["accent"] = accent
                before = _smoke_widget_state(app)
                image_calls_before = image_profile["calls"]
                image_seconds_before = image_profile["seconds"]
                image_hits_before = image_profile["cache_hits"]
                image_misses_before = image_profile["cache_misses"]
                fetches_before = dict(network_profile)
                thumbnails_before = dict(thumbnail_profile)
                library_refresh_calls_before = library_refresh_profile["calls"]
                library_refresh_seconds_before = library_refresh_profile["seconds"]
                downloads_rebuild_calls_before = downloads_rebuild_profile["calls"]
                downloads_rebuild_seconds_before = downloads_rebuild_profile["seconds"]
                appearance_callback_current = empty_appearance_profile()
                pending_after_before = _smoke_pending_after_count(app)

                switch_started = time.perf_counter()
                app.apply_theme()
                apply_seconds = time.perf_counter() - switch_started
                idle_started = time.perf_counter()
                app.update_idletasks()
                idle_seconds = time.perf_counter() - idle_started
                final_idle_started = time.perf_counter()
                app.update_idletasks()
                final_idle_seconds = time.perf_counter() - final_idle_started
                visible_switch_seconds = time.perf_counter() - switch_started
                # Keep the theme acceptance time scoped to the redraw itself;
                # draining unrelated queued app callbacks is recorded separately.
                event_started = time.perf_counter()
                app.update()
                event_seconds = time.perf_counter() - event_started
                pending_after_after = _smoke_pending_after_count(app)
                after = _smoke_widget_state(app)
                app_profile = dict(getattr(app, "_last_theme_profile", {}))
                page_switch_counts[page] += 1
                page_timings[page].append(visible_switch_seconds)
                observed_theme_colors = {
                    "root": app.cget("fg_color"),
                    "sidebar": app.sidebar.cget("fg_color"),
                    "content": app.content.cget("fg_color"),
                    "playerbar": app.playerbar.cget("fg_color"),
                }
                expected_theme_colors = {
                    "root": C.BG, "sidebar": C.SIDEBAR,
                    "content": C.BG, "playerbar": C.SIDEBAR,
                }
                detail = {
                    "index": index + 1,
                    "page": page,
                    "visible_page": visible_page,
                    "from_mode": from_mode,
                    "to_mode": mode,
                    "apply_theme_seconds": apply_seconds,
                    "idle_layout_render_seconds": idle_seconds,
                    "pending_event_pump_seconds": event_seconds,
                    "final_layout_flush_seconds": final_idle_seconds,
                    "visible_switch_seconds": visible_switch_seconds,
                    "pending_after_callbacks_before": pending_after_before,
                    "pending_after_callbacks_after": pending_after_after,
                    "tk_main_thread": threading.get_ident() == tk_thread_id,
                    "ctk_appearance_mode": ctk.get_appearance_mode(),
                    "visible_theme_colors": observed_theme_colors,
                    "expected_theme_colors": expected_theme_colors,
                    "widget_count_before": len(before["widget_ids"]),
                    "widget_count_after": len(after["widget_ids"]),
                    "widgets_created": len(after["widget_ids"] - before["widget_ids"]),
                    "widgets_destroyed": len(before["widget_ids"] - after["widget_ids"]),
                    "ctk_images_before": len(before["image_ids"]),
                    "ctk_images_after": len(after["image_ids"]),
                    "ctk_image_cache_entries_before": before["image_cache_entries"],
                    "ctk_image_cache_entries_after": after["image_cache_entries"],
                    "appearance_callbacks_before": before["appearance_callbacks"],
                    "appearance_callbacks_after": after["appearance_callbacks"],
                    "appearance_callback_ids_stable": (
                        before["appearance_callback_ids"] == after["appearance_callback_ids"]
                    ),
                    "appearance_callback_calls": appearance_callback_current["calls"],
                    "appearance_callback_seconds": appearance_callback_current["seconds"],
                    "appearance_callback_failures": appearance_callback_current["failures"],
                    "appearance_image_callback_calls": appearance_callback_current["image_calls"],
                    "appearance_image_callback_seconds": appearance_callback_current["image_seconds"],
                    "appearance_callback_by_widget_class": appearance_callback_current["by_widget_class"],
                    "ctk_image_create_calls": image_profile["calls"] - image_calls_before,
                    "ctk_image_create_seconds": image_profile["seconds"] - image_seconds_before,
                    "ctk_image_cache_hits": image_profile["cache_hits"] - image_hits_before,
                    "ctk_image_cache_misses": image_profile["cache_misses"] - image_misses_before,
                    "search_rows": len(search._rows),
                    "library_entries": len(library._shown_entries),
                    "library_cards": len(library._cards),
                    "library_refresh_calls": library_refresh_profile["calls"] - library_refresh_calls_before,
                    "library_refresh_seconds": library_refresh_profile["seconds"] - library_refresh_seconds_before,
                    "downloads_rows": len(downloads._rows),
                    "downloads_rebuild_calls": downloads_rebuild_profile["calls"] - downloads_rebuild_calls_before,
                    "downloads_rebuild_seconds": downloads_rebuild_profile["seconds"] - downloads_rebuild_seconds_before,
                    "player_media_active": app.player._loaded_path == str(player_fixture),
                    "player_canvas_mapped": bool(video_canvas.winfo_ismapped()),
                    "service_fetch_calls": network_profile["fetch"] - fetches_before["fetch"],
                    "metadata_fetch_calls": network_profile["video_info"] - fetches_before["video_info"],
                    "search_thumbnail_fetch_calls": thumbnail_profile["search"] - thumbnails_before["search"],
                    "library_thumbnail_fetch_calls": thumbnail_profile["library"] - thumbnails_before["library"],
                    "theme_profile": app_profile,
                }
                theme_timings.append(visible_switch_seconds)
                theme_switch_details.append(detail)
                search_switch_timings = [
                    item["visible_switch_seconds"] for item in theme_switch_details
                    if item["page"] == "search"
                ]
                report["theme_switch_seconds"] = list(theme_timings)
                report["theme_search_switch_seconds"] = search_switch_timings
                report["theme_switch_details"] = list(theme_switch_details)
                report["theme_first_dark_to_light_seconds"] = theme_switch_details[0]["visible_switch_seconds"]
                if len(theme_switch_details) > 1:
                    report["theme_first_light_to_dark_seconds"] = theme_switch_details[1]["visible_switch_seconds"]
                report["theme_consecutive_search_switches"] = len(search_switch_timings)
                report["theme_page_switch_counts"] = dict(page_switch_counts)
                report["theme_page_max_seconds"] = {
                    key: max(values, default=0.0) for key, values in page_timings.items()
                }
                report["theme_total_switches"] = len(theme_timings)
                report["theme_max_seconds"] = max(theme_timings)

                if C.MODE != mode:
                    raise RuntimeError(f"Theme switch on {page} did not apply {mode} mode.")
                if ctk.get_appearance_mode() != mode.capitalize():
                    raise RuntimeError(f"CustomTkinter did not apply the visible {mode} appearance mode on {page}.")
                if observed_theme_colors != expected_theme_colors:
                    raise RuntimeError(f"The shell did not visibly adopt the {mode} palette on {page}: {observed_theme_colors}.")
                if not detail["tk_main_thread"]:
                    raise RuntimeError("Theme switching did not run on the Tk main thread.")
                if before["widget_ids"] != after["widget_ids"]:
                    raise RuntimeError(
                        f"Theme switch on {page} created {detail['widgets_created']} and destroyed "
                        f"{detail['widgets_destroyed']} widgets."
                    )
                if before["image_ids"] != after["image_ids"]:
                    raise RuntimeError(f"Theme switch on {page} replaced CTkImage instances.")
                if after["image_cache_entries"] < before["image_cache_entries"]:
                    raise RuntimeError(f"Theme switch on {page} discarded cached CTkImage variants.")
                if before["appearance_callbacks"] != after["appearance_callbacks"]:
                    raise RuntimeError(f"Theme switch on {page} changed the appearance callback count.")
                if not detail["appearance_callback_ids_stable"]:
                    raise RuntimeError(f"Theme switch on {page} replaced or duplicated appearance callbacks.")
                if appearance_callback_current["failures"]:
                    raise RuntimeError(
                        f"CustomTkinter appearance callbacks failed on {page}: "
                        f"{appearance_callback_current['failures']} callbacks."
                    )
                if any((detail["service_fetch_calls"], detail["metadata_fetch_calls"],
                        detail["search_thumbnail_fetch_calls"], detail["library_thumbnail_fetch_calls"])):
                    raise RuntimeError(f"Theme switch on {page} initiated a network or thumbnail fetch: {detail}.")
                if app._views["search"] is not search or id(search) != search_identity:
                    raise RuntimeError("Theme switching replaced the Search view.")
                if app._views["library"] is not library or id(library) != library_identity:
                    raise RuntimeError("Theme switching replaced the Library view.")
                if app._views["downloads"] is not downloads or id(downloads) != downloads_identity:
                    raise RuntimeError("Theme switching replaced the Downloads view.")
                if id(app._views["settings"]) != settings_identity:
                    raise RuntimeError("Theme switching replaced the Settings view.")
                if (app.playerbar is not player_bar or app.video_canvas is not video_canvas
                        or app.player is not player_backend
                        or getattr(app.player, "_player", None) is not player_mpv_instance):
                    raise RuntimeError("Theme switching replaced or reinitialized the embedded Player.")
                if not detail["player_media_active"]:
                    raise RuntimeError("Theme switching changed the active Player media.")
                if page == "embedded_player" and not detail["player_canvas_mapped"]:
                    raise RuntimeError("The embedded Player canvas was not visible during its theme scenario.")
                if (len(search._results) != 48 or len(search._rows) > 12
                        or tuple(id(item) for item in search._results) != search_result_ids
                        or tuple(id(row) for row in search._rows) != search_row_ids):
                    raise RuntimeError("Theme switching changed populated Search state or row identities.")
                if (len(library._shown_entries) != 1000
                        or tuple(id(entry) for entry in library._shown_entries) != library_entry_ids
                        or library._data_key != library_data_key
                        or tuple(id(card) for card in library._cards) != library_card_ids):
                    raise RuntimeError("Theme switching changed the virtualized Library data/cards/state.")
                if detail["library_refresh_calls"]:
                    raise RuntimeError("Theme switching unnecessarily refreshed/reloaded the Library.")
                if {key: id(row) for key, row in downloads._rows.items()} != download_row_ids:
                    raise RuntimeError("Theme switching destroyed/recreated Downloads rows.")
                if len(downloads._rows) != 1 or downloads._rows[download_fixture.id].task is not download_fixture:
                    raise RuntimeError("Theme switching lost the queued Downloads row.")

                if app_profile.get("total_seconds", apply_seconds) > apply_seconds + 0.02:
                    raise RuntimeError("Theme profile time exceeded its enclosing apply_theme measurement.")

            ctk.CTkImage.create_scaled_photo_image = original_create_scaled
            service.fetch = original_fetch
            service.fetch_video_info = original_fetch_video_info
            search_module.ensure_thumb = original_search_ensure
            library_module.ensure_thumb = original_library_ensure
            library.refresh = original_library_refresh
            downloads.rebuild = original_downloads_rebuild
        finally:
            ctk.CTkImage.create_scaled_photo_image = original_create_scaled
            service.fetch = original_fetch
            service.fetch_video_info = original_fetch_video_info
            search_module.ensure_thumb = original_search_ensure
            library_module.ensure_thumb = original_library_ensure
            library.refresh = original_library_refresh
            downloads.rebuild = original_downloads_rebuild
            appearance_tracker.callback_list[:] = original_appearance_callbacks

        deferred_flush_results = [
            app._flush_deferred_theme_draws(page) for page in app._views
        ]
        deferred_flush_failures = sum(item["failures"] for item in deferred_flush_results)
        if deferred_flush_failures:
            raise RuntimeError(
                f"Could not flush {deferred_flush_failures} hidden-view theme redraws after the benchmark."
            )
        report["theme_deferred_redraws_flushed"] = not bool(app._theme_deferred_draws)
        report["theme_deferred_recolors_pending"] = sorted(app._theme_deferred_recolors)
        report["theme_deferred_recolors_consistent"] = all(
            page != app._current_view for page in app._theme_deferred_recolors
        )
        report["theme_deferred_redraw_failures"] = deferred_flush_failures

        theme_max_seconds = max(theme_timings, default=0)
        report["theme_repeated_switches"] = all(
            page_switch_counts[page] == 20 for page in theme_pages
        ) and len(theme_timings) == 100
        report["theme_target_under_500ms"] = bool(theme_timings) and theme_max_seconds < 0.5
        report["theme_pending_event_pump_max_seconds"] = max(
            (item["pending_event_pump_seconds"] for item in theme_switch_details), default=0.0,
        )
        report["theme_20_switches_per_scenario"] = dict(page_switch_counts)
        report["theme_page_average_seconds"] = {
            key: (sum(values) / len(values) if values else 0.0)
            for key, values in page_timings.items()
        }
        report["theme_page_min_seconds"] = {
            key: min(values, default=0.0) for key, values in page_timings.items()
        }
        report["theme_page_max_seconds"] = {
            key: max(values, default=0.0) for key, values in page_timings.items()
        }
        report["theme_no_widget_reconstruction"] = all(
            item["widgets_created"] == 0 and item["widgets_destroyed"] == 0
            for item in theme_switch_details
        )
        report["theme_no_repeated_images"] = all(
            item["ctk_images_before"] == item["ctk_images_after"] for item in theme_switch_details
        )
        report["theme_no_network_or_thumbnail_fetches"] = all(
            not any((item["service_fetch_calls"], item["metadata_fetch_calls"],
                     item["search_thumbnail_fetch_calls"], item["library_thumbnail_fetch_calls"]))
            for item in theme_switch_details
        )
        report["theme_appearance_callbacks_stable"] = all(
            item["appearance_callbacks_before"] == item["appearance_callbacks_after"]
            and item["appearance_callback_ids_stable"]
            and item["appearance_callback_failures"] == 0
            for item in theme_switch_details
        )
        report["theme_image_cache_retained"] = all(
            item["ctk_image_cache_entries_after"] >= item["ctk_image_cache_entries_before"]
            for item in theme_switch_details
        )
        report["theme_visible_change_verified"] = all(
            item["ctk_appearance_mode"] == item["to_mode"].capitalize()
            and item["visible_theme_colors"] == item["expected_theme_colors"]
            for item in theme_switch_details
        )
        report["theme_main_thread_only"] = all(
            item["tk_main_thread"] for item in theme_switch_details
        )
        report["theme_player_active_on_all_scenarios"] = all(
            item["player_media_active"] and item["player_canvas_mapped"]
            for item in theme_switch_details
        )
        if not report["theme_repeated_switches"]:
            raise RuntimeError(f"Expected 20 completed switches per theme scenario; got {page_switch_counts}.")
        if not report["theme_no_widget_reconstruction"] or not report["theme_no_repeated_images"]:
            raise RuntimeError("Theme switching recreated a widget or CTkImage instance.")
        if not report["theme_no_network_or_thumbnail_fetches"]:
            raise RuntimeError("Theme switching initiated a request or thumbnail fetch.")
        if not report["theme_appearance_callbacks_stable"]:
            raise RuntimeError("Theme switching changed or failed a CustomTkinter appearance callback.")
        if not report["theme_image_cache_retained"]:
            raise RuntimeError("Theme switching discarded a cached CTkImage variant.")
        if not report["theme_visible_change_verified"] or not report["theme_main_thread_only"]:
            raise RuntimeError("The visible theme change did not complete on the Tk main thread.")
        if not report["theme_player_active_on_all_scenarios"]:
            raise RuntimeError("The embedded Player canvas/media was not visible throughout the benchmark.")
        if theme_max_seconds >= 0.5:
            slowest = max(theme_switch_details, key=lambda item: item["visible_switch_seconds"])
            raise RuntimeError(
                f"In-place theme switch on {slowest['page']} missed the 500ms target: "
                f"{theme_max_seconds:.3f}s (apply={slowest['apply_theme_seconds']:.3f}s, "
                f"idle={slowest['idle_layout_render_seconds']:.3f}s, "
                f"events={slowest['pending_event_pump_seconds']:.3f}s)."
            )
        if app.player._loaded_path != str(player_fixture):
            raise RuntimeError("Theme switching changed the active Player media.")
        report["player_media_preserved_across_theme_switch"] = True
        report["search_rows_after_theme"] = len(search._rows)
        report["theme_image_profile_total"] = image_profile
        report["theme_appearance_callback_profile_total"] = appearance_callback_profile
        report["theme_network_profile_total"] = network_profile
        report["theme_thumbnail_profile_total"] = thumbnail_profile
        app.show_view("search")

        dialog = ui_helpers.confirm_dialog(app, "Theme smoke dialog", "Fixture only.", lambda: None)
        notification = ui_helpers.UpdateNotification(
            app, utils.APP_VERSION,
            SimpleNamespace(version="1.2.1", body="- Theme smoke fixture"),
            lambda: None, lambda: None, prefer_native=False,
        )
        app.cfg["theme"] = "light"
        app.apply_theme()
        app.update_idletasks()
        if not dialog.winfo_exists() or notification.window is None or not notification.window.winfo_exists():
            raise RuntimeError("Theme switching closed an auxiliary dialog or notification.")
        report["dialogs_preserved_on_theme_switch"] = True
        report["in_app_update_fallback_rendered"] = True
        dialog.destroy()
        notification.close()

        if os.environ.get("TUBEDESK_SMOKE_NATIVE_TOAST") == "1":
            report["toast_activation_after_close_configured"] = app._native_toast_host is not None
            activated = []
            native_notification = ui_helpers.UpdateNotification(
                app, utils.APP_VERSION,
                SimpleNamespace(version="1.2.1", body="- Installed notification smoke fixture"),
                lambda: activated.append("download"), lambda: None, prefer_native=True,
            )
            handle = native_notification.native_handle
            if handle is None:
                if native_notification.window is None or not native_notification.window.winfo_exists():
                    raise RuntimeError("Native notification failure did not open the in-app fallback.")
                report["native_toast_status"] = "in-app-fallback"
                report["native_toast_fallback_window"] = True
                native_notification.close()
            else:
                duplicate_notification = ui_helpers.UpdateNotification(
                    app, utils.APP_VERSION,
                    SimpleNamespace(version="1.2.1", body="- Duplicate smoke fixture"),
                    lambda: None, lambda: None, prefer_native=True,
                )
                duplicate_handle = duplicate_notification.native_handle
                report["native_toast_status"] = "published"
                report["native_toast_tag"] = handle.tag
                report["native_toast_group"] = handle.group
                report["native_toast_duplicate_key_stable"] = bool(
                    duplicate_handle is not None and duplicate_handle.tag == handle.tag
                    and duplicate_handle.group == handle.group
                )
                if not report["native_toast_duplicate_key_stable"]:
                    raise RuntimeError("Repeated native update notifications did not use a stable duplicate key.")
                # Exercise the Python-to-Tk activation callback route. This is a
                # simulated event, not a physical click on the Windows banner.
                handle.toast.on_activated(None)
                activation_deadline = time.monotonic() + 2
                while time.monotonic() < activation_deadline and not activated:
                    app.update()
                    time.sleep(0.01)
                report["native_activation_callback_simulated"] = activated == ["download"]
                if not report["native_activation_callback_simulated"]:
                    raise RuntimeError("The native toast activation callback did not reach the app UI thread.")
                native_notification.close()
                duplicate_notification.close()

            host_callback = getattr(getattr(app._native_toast_host, "toaster", None), "on_activated", None)
            check_calls = []
            previous_update_check = app.check_for_updates
            app.check_for_updates = lambda **kwargs: check_calls.append(kwargs)
            try:
                if callable(host_callback):
                    host_callback(SimpleNamespace(
                        tag=update_toast_tag("1.2.1"), group="tubedesk-updates",
                    ))
                    host_activation_deadline = time.monotonic() + 2
                    while time.monotonic() < host_activation_deadline and not check_calls:
                        app.update()
                        time.sleep(0.01)
            finally:
                app.check_for_updates = previous_update_check
            report["native_toast_host_activation_simulated"] = bool(
                callable(host_callback) and check_calls and app._current_view == "settings"
                and check_calls[0] == {"force": True, "automatic": True}
                and app._native_toast_activation_pending
            )
            if not report["native_toast_host_activation_simulated"]:
                raise RuntimeError("The installed toast activator did not foreground Settings and check releases.")
            routed_dialogs = []
            previous_confirm_download = app.confirm_update_download
            app.confirm_update_download = lambda release=None: routed_dialogs.append(release.version)
            try:
                activated_release = SimpleNamespace(
                    version="1.2.1", version_tuple=(1, 2, 1), body="- Toast activation fixture",
                )
                app._on_update_check(activated_release, automatic=True, error=None)
            finally:
                app.confirm_update_download = previous_confirm_download
            report["native_toast_activation_update_dialog_routed"] = routed_dialogs == ["1.2.1"]
            if not report["native_toast_activation_update_dialog_routed"]:
                raise RuntimeError("A toast activation did not route to the verified update-download dialog.")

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

        scroll_duration = float(os.environ.get("TUBEDESK_SMOKE_SCROLL_SECONDS", "15"))
        scroll_duration = max(4.0, min(scroll_duration, 60.0))

        def measure_library_scroll(item_count: int, entries: list[dict], seconds: float):
            app.store.clear_history()
            app.store.add_entries(entries[:item_count])
            library.refresh()
            app.show_view("library")
            app.update()
            if len(library._shown_entries) != item_count or not 0 < len(library._cards) <= 20:
                raise RuntimeError(f"Library did not render a bounded window before scrolling {item_count} entries.")
            gc.collect()
            working_set_before = _windows_working_set_bytes()
            if working_set_before is None:
                raise RuntimeError(f"Could not measure working set before scrolling {item_count} entries.")
            scroll_started = time.perf_counter()
            scroll_deadline = scroll_started + seconds
            canvas = library.scroll._parent_canvas
            step = 0
            max_cards = len(library._cards)
            while time.perf_counter() < scroll_deadline:
                canvas.yview_moveto((step % 101) / 100)
                app.update()
                max_cards = max(max_cards, len(library._cards))
                if len(library._cards) > 20:
                    raise RuntimeError(f"Library rendering exceeded 20 cards with {item_count} entries.")
                step += 1
                time.sleep(0.02)
            canvas.yview_moveto(1.0)
            app.update()
            gc.collect()
            working_set_after = _windows_working_set_bytes()
            if working_set_after is None:
                raise RuntimeError(f"Could not measure working set after scrolling {item_count} entries.")
            return {
                "seconds": time.perf_counter() - scroll_started,
                "steps": step,
                "max_cards": max_cards,
                "working_set_before": working_set_before,
                "working_set_after": working_set_after,
                "working_set_delta": working_set_after - working_set_before,
            }

        scroll_500 = measure_library_scroll(500, library_entries, scroll_duration / 2)
        report["library_500_scroll_seconds"] = scroll_500["seconds"]
        report["library_500_scroll_steps"] = scroll_500["steps"]
        report["library_500_scroll_max_cards"] = scroll_500["max_cards"]
        report["working_set_before_500_bytes"] = scroll_500["working_set_before"]
        report["working_set_after_500_bytes"] = scroll_500["working_set_after"]
        report["working_set_delta_500_bytes"] = scroll_500["working_set_delta"]

        scroll_1000 = measure_library_scroll(1000, library_entries, scroll_duration / 2)
        report["library_1000_scroll_seconds"] = scroll_1000["seconds"]
        report["library_1000_scroll_steps"] = scroll_1000["steps"]
        report["library_1000_scroll_max_cards"] = scroll_1000["max_cards"]
        report["working_set_before_1000_bytes"] = scroll_1000["working_set_before"]
        report["working_set_after_1000_bytes"] = scroll_1000["working_set_after"]
        report["working_set_delta_1000_bytes"] = scroll_1000["working_set_delta"]
        report["library_scroll_seconds"] = scroll_500["seconds"] + scroll_1000["seconds"]
        report["library_scroll_steps"] = scroll_500["steps"] + scroll_1000["steps"]
        report["library_scroll_max_cards"] = max(scroll_500["max_cards"], scroll_1000["max_cards"])
        report["working_set_before_bytes"] = scroll_1000["working_set_before"]
        report["working_set_after_bytes"] = scroll_1000["working_set_after"]
        report["working_set_delta_bytes"] = scroll_1000["working_set_delta"]
        report["library_rows_after_prolonged_scroll"] = len(library._shown_entries)
        app.show_view("search")
        app.update_idletasks()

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
        app.volume_slider.set(42)
        app._on_volume(42)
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

        app.manager.queue = manager_queue
        downloads.rebuild()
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
                cleanup_deadline = time.monotonic() + 20
                while not app._closing and time.monotonic() < cleanup_deadline:
                    try:
                        app.update()
                    except Exception:
                        break
                    time.sleep(0.01)
                if not app._closing:
                    report.setdefault("cleanup_error", "Timed out waiting for background work to stop.")
                    app._finalize_close()
            except Exception as exc:  # noqa: BLE001
                report.setdefault("cleanup_error", f"{type(exc).__name__}: {exc}")
        if report_name:
            try:
                target = Path(report_name)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(json.dumps(report, indent=2), encoding="utf-8")
            except Exception:
                result = 1
        if previous_auto_check is None:
            os.environ.pop("TUBEDESK_DISABLE_AUTO_UPDATE_CHECK", None)
        else:
            os.environ["TUBEDESK_DISABLE_AUTO_UPDATE_CHECK"] = previous_auto_check
    return result


def main():
    if "--unregister-toast-identity" in sys.argv[1:]:
        if not unregister_native_toast_identity():
            raise SystemExit("Could not remove TubeDesk's Windows notification registration.")
        return
    if "--ci-smoke-test" in sys.argv[1:]:
        raise SystemExit(_run_ci_smoke_test())
    app = TubeDeskApp()
    app.mainloop()


if __name__ == "__main__":
    main()
