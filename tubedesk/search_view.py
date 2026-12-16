"""Asynchronous YouTube search with bounded, virtualized result rendering."""
from __future__ import annotations

import logging
import math
import threading
import time
import tkinter as tk

import customtkinter as ctk
from PIL import Image

from . import service, utils
from . import ui as H
from .theme import C, font
from .thumbcache import ensure_thumb, fit_thumb, get_cached_thumb

logger = logging.getLogger(__name__)

CARD_W, CARD_H = 236, 84
THUMB_W, THUMB_H = 128, 72
SEARCH_ROW_PITCH = 100
RESULT_WINDOW_ROWS = 12
RESULT_OVERSCAN_ROWS = 2


class VideoRow(ctk.CTkFrame):
    """One search result row. Thumbnail decode and resize stay off the Tk thread."""

    def __init__(self, master, view: "SearchView", item: dict):
        super().__init__(master, fg_color=C.CARD, corner_radius=12, border_width=1, border_color=C.STROKE)
        self.view = view
        self.item = item
        self._img = None
        self._destroyed = False
        self._thumb_requested = False
        self._thumb_future = None
        self.grid_columnconfigure(1, weight=1)

        self.thumb_label = ctk.CTkLabel(self, text="", width=THUMB_W, height=THUMB_H,
                                        fg_color=C.THUMB_BG, corner_radius=8)
        self.thumb_label.grid(row=0, column=0, rowspan=3, padx=(10, 12), pady=10)
        self._set_placeholder()

        self.dur_lbl = ctk.CTkLabel(
            self, text=utils.human_duration(item.get("duration")) if item.get("duration") else "",
            font=font(10, bold=True), fg_color="#000000", text_color="#ffffff",
            corner_radius=4, padx=4, height=18,
        )
        if item.get("duration"):
            self.dur_lbl.place(in_=self.thumb_label, relx=0.98, rely=0.97, anchor="se")

        self.title_lbl = ctk.CTkLabel(
            self, text=utils.truncate(item.get("title") or "Untitled", 78),
            font=font(13, bold=True), text_color=C.TEXT, anchor="w", justify="left",
        )
        self.title_lbl.grid(row=0, column=1, sticky="ew", padx=(0, 10), pady=(10, 0))

        self.meta = H.muted(self, self._meta_text())
        self.meta.grid(row=1, column=1, sticky="w", padx=(0, 10), pady=(1, 0))

        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.grid(row=2, column=1, sticky="w", padx=(0, 10), pady=(6, 8))
        H.button(actions, "▶  Play", self._play, kind="primary", width=88, height=30, font_size=12).pack(side="left", padx=(0, 6))
        H.button(actions, "⬇ MP4", lambda: self._dl("video"), kind="ghost", width=82, height=30, font_size=12).pack(side="left", padx=(0, 6))
        H.button(actions, "♪ MP3", lambda: self._dl("audio"), kind="ghost", width=82, height=30, font_size=12).pack(side="left", padx=(0, 6))
        H.button(actions, "＋ Library", self._save_fav, kind="subtle", width=92, height=30, font_size=12).pack(side="left")

    def _set_placeholder(self):
        try:
            image = fit_thumb(None, THUMB_W, THUMB_H, bg=C.THUMB_BG, fg=C.TEXT_DIM)
            self._img = ctk.CTkImage(light_image=image, dark_image=image, size=(THUMB_W, THUMB_H))
            self.thumb_label.configure(image=self._img)
        except Exception:
            logger.debug("Could not create a search thumbnail placeholder", exc_info=True)

    def _meta_text(self) -> str:
        parts = []
        if self.item.get("uploader"):
            parts.append(str(self.item["uploader"]))
        if self.item.get("view_count"):
            try:
                parts.append(f"{int(self.item['view_count']):,} views")
            except (TypeError, ValueError, OverflowError):
                pass
        return "  ·  ".join(parts) or " "

    def update_meta(self, info: dict):
        if self._destroyed:
            return
        duration = info.get("duration")
        if duration and not self.item.get("duration"):
            self.item["duration"] = duration
            try:
                self.dur_lbl.configure(text=utils.human_duration(duration))
                if not self.dur_lbl.winfo_ismapped():
                    self.dur_lbl.place(in_=self.thumb_label, relx=0.98, rely=0.97, anchor="se")
            except Exception:
                logger.debug("Could not update search duration label", exc_info=True)
        view_count = info.get("view_count")
        if view_count and not self.item.get("view_count"):
            self.item["view_count"] = view_count
        try:
            self.meta.configure(text=self._meta_text())
        except Exception:
            logger.debug("Could not update search metadata label", exc_info=True)

    def load_thumbnail(self):
        if self._thumb_requested or self._destroyed:
            return
        video_id = self.item.get("id")
        if not video_id:
            return
        self._thumb_requested = True
        item = dict(self.item)

        def work():
            try:
                path = get_cached_thumb(video_id) or ensure_thumb(video_id, item.get("thumbnail"))
                image = fit_thumb(path, THUMB_W, THUMB_H, bg=C.THUMB_BG, fg=C.TEXT_DIM)
            except Exception:
                logger.exception("Could not prepare a search thumbnail")
                image = fit_thumb(None, THUMB_W, THUMB_H, bg=C.THUMB_BG, fg=C.TEXT_DIM)
            self.view.app.post(self._show_thumb, image, _coalesce=f"thumbnail:{id(self)}")

        future = self.view.app.submit_background(work)
        self._thumb_future = future
        if future is None:
            self._thumb_requested = False
            self.view.app.after(250, self.view._schedule_visible_work)

    def _show_thumb(self, image: Image.Image):
        if self._destroyed:
            return
        try:
            self._img = ctk.CTkImage(light_image=image, dark_image=image, size=(THUMB_W, THUMB_H))
            self.thumb_label.configure(image=self._img)
        except Exception:
            logger.debug("Could not display a search thumbnail", exc_info=True)

    def destroy(self):
        self._destroyed = True
        if self._thumb_future is not None:
            self._thumb_future.cancel()
        try:
            super().destroy()
        except Exception:
            pass

    def _payload(self) -> dict:
        item = self.item
        return {
            "url": item.get("url") or f"https://www.youtube.com/watch?v={item.get('id')}",
            "video_id": item.get("id"), "title": item.get("title"), "uploader": item.get("uploader"),
            "thumbnail": item.get("thumbnail"), "duration": item.get("duration"),
        }

    def _play(self):
        entry = self.view.add_to_history_if_missing(self._payload())
        self.view.app.play_entry(entry, context=self.view.context_entries())

    def _dl(self, kind: str):
        cfg = self.view.app.cfg
        item = self._payload()
        item["kind"] = kind
        if kind == "video":
            item["quality"] = cfg.get("default_quality", "1080p")
            item["subtitles"] = bool(cfg.get("download_subtitles", False))
            item["sub_lang"] = cfg.get("subtitle_lang", "en")
        else:
            item.update(audio_format="mp3", bitrate="192", embed_thumb=True)
        self.view.app.enqueue([item])

    def _save_fav(self):
        entry = self.view.add_to_history_if_missing(self._payload())
        self.view.app.store.update_entry(entry.get("id"), favorite=True)
        self.view.app.toast.show("Saved to Library ♥", kind="info")
        try:
            self.view.app._views["library"].refresh()
        except Exception:
            logger.debug("Could not refresh the library after a favorite update", exc_info=True)


class SearchView(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, fg_color=C.BG, corner_radius=0)
        self.app = app
        self._results: list[dict] = []
        self._loading = False
        self._rows: list[VideoRow] = []
        self._search_future = None
        self._search_cancel_event: threading.Event | None = None
        self._search_generation = 0
        self._enrich_generation = 0
        self._enrich_pending: dict[str, int] = {}
        self._enrich_futures: set = set()
        self._enrich_futures_lock = threading.Lock()
        self._render_start = 0
        self._render_end = 0
        self._results_base_row = 1
        self._top_spacer = None
        self._scroll_job = None
        self._visible_job = None
        self._closed = False

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=24, pady=(20, 4))
        head.grid_columnconfigure(0, weight=1)
        self.h_title = ctk.CTkLabel(head, text="Search YouTube", font=font(24, bold=True),
                                    text_color=C.TEXT, anchor="w")
        self.h_title.grid(row=0, column=0, sticky="w")
        self.h_sub = ctk.CTkLabel(head, text="Search, paste a video link, a playlist link, or a channel link",
                                  font=font(13), text_color=C.TEXT_DIM, anchor="w")
        self.h_sub.grid(row=1, column=0, sticky="w", pady=(2, 0))

        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=1, column=0, sticky="ew", padx=24, pady=(12, 8))
        bar.grid_columnconfigure(0, weight=1)
        self.entry = H.entry(bar, placeholder="Search videos, or paste a YouTube / playlist / channel link…",
                             height=42, font=font(14))
        self.entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.entry.bind("<Return>", self._enter_search)
        self.btn_search = H.button(bar, "🔍  Search", self._toggle_search, kind="primary", width=118, height=42, font_size=14)
        self.btn_search.grid(row=0, column=1)
        self.btn_paste = H.button(bar, "📋 Paste", self.paste_clipboard, kind="ghost", width=92, height=42)
        self.btn_paste.grid(row=0, column=2, padx=(8, 0))

        self.tips = ctk.CTkFrame(self, fg_color="transparent")
        self.tips.grid(row=1, column=0, sticky="ew", padx=24, pady=(52, 0))
        for label, query in (("🎵 Music", "top songs playlist"), ("📰 News", "world news today"),
                             ("🎓 Tutorials", "python tutorial"), ("😂 Funny", "funny videos")):
            ctk.CTkButton(
                self.tips, text=label, height=26, corner_radius=13, fg_color=C.CARD,
                hover_color=C.CARD_HOVER, text_color=C.TEXT_DIM, font=font(12),
                command=lambda q=query: self._quick(q),
            ).pack(side="left", padx=(0, 8))

        self.scroll = ctk.CTkScrollableFrame(self, fg_color="transparent", corner_radius=0)
        self.scroll.grid(row=2, column=0, sticky="nsew", padx=12, pady=(4, 12))
        self.scroll.grid_columnconfigure(0, weight=1)
        H.bind_scroll_changed(self.scroll, self._on_scroll_changed)
        self._status = None
        self._render_welcome()

    def _enter_search(self, _event=None):
        if self._loading:
            self.cancel_search()
        else:
            self.do_search()
        return "break"

    def _toggle_search(self):
        if self._loading:
            self.cancel_search()
        else:
            self.do_search()

    def cancel_search(self, *, show_status=True):
        """Cancel queued search work and discard the result of any running request."""
        if not self._loading:
            return
        cancel_event = self._search_cancel_event
        if cancel_event is not None:
            cancel_event.set()
        if self._search_future is not None:
            self._search_future.cancel()
        self._search_generation += 1
        self._enrich_generation = self._search_generation
        self._loading = False
        self._search_future = None
        self._search_cancel_event = None
        self._enrich_pending.clear()
        self._cancel_enrichment()
        self._clear()
        try:
            self.btn_search.configure(text="🔍  Search", command=self._toggle_search, state="normal")
        except Exception:
            logger.debug("Could not restore the Search button after cancellation", exc_info=True)
        if show_status:
            self._status = H.muted(self.scroll, "Search canceled.")
            self._status.grid(row=0, column=0, sticky="w", padx=12, pady=(6, 2))

    def _cancel_enrichment(self):
        with self._enrich_futures_lock:
            futures = tuple(self._enrich_futures)
            self._enrich_futures.clear()
        for future in futures:
            future.cancel()

    def _track_enrichment_future(self, future):
        with self._enrich_futures_lock:
            self._enrich_futures.add(future)

        def forget(done):
            with self._enrich_futures_lock:
                self._enrich_futures.discard(done)

        future.add_done_callback(forget)

    def _render_welcome(self):
        self._clear()
        box = ctk.CTkFrame(self.scroll, fg_color="transparent")
        box.grid(row=2, column=0, pady=(40, 10))
        ctk.CTkLabel(box, text="▶", font=("Segoe UI", 46, "bold"), text_color=C.ACCENT).pack()
        ctk.CTkLabel(box, text="What do you want to watch?", font=font(20, bold=True),
                     text_color=C.TEXT).pack(pady=(6, 4))
        ctk.CTkLabel(box, text="Type a search above — or paste any YouTube link to play or download it.",
                     font=font(13), text_color=C.TEXT_DIM).pack()
        hints = ctk.CTkFrame(box, fg_color="transparent")
        hints.pack(pady=(18, 0))
        for text in (
            "▶  Play instantly in the built-in player",
            "⬇  Download MP4 up to 4K",
            "♪  Extract MP3 — with cover art",
            "📚  Playlists & channels — pick what you want",
        ):
            ctk.CTkLabel(hints, text=text, font=font(13), text_color=C.TEXT_DIM).pack(anchor="w", pady=2)

    def _quick(self, query):
        self.entry.delete(0, "end")
        self.entry.insert(0, query)
        self.do_search()

    def paste_clipboard(self):
        try:
            text = self.clipboard_get()
        except Exception:
            text = ""
        if text:
            self.entry.delete(0, "end")
            self.entry.insert(0, text.strip())
            self.do_search()

    def _clear(self):
        for widget in self.scroll.winfo_children():
            try:
                widget.destroy()
            except Exception:
                logger.debug("Could not destroy an obsolete search widget", exc_info=True)
        self._rows = []
        self._status = None
        self._top_spacer = None
        self._result_spacers = []
        self._render_start = self._render_end = 0

    def do_search(self):
        text = self.entry.get().strip()
        if not text or self._closed:
            return
        if self._loading:
            self.cancel_search(show_status=False)
        elif self._search_future is not None:
            self._search_future.cancel()
        self._search_cancel_event = None
        self._cancel_enrichment()
        self._search_generation += 1
        generation = self._search_generation
        self._enrich_generation = generation
        self._enrich_pending.clear()
        self._results = []
        try:
            parsed = service.parse_input(text)
        except service.ServiceError as exc:
            self._loading = False
            self._on_results(generation, None, {"type": "invalid"}, exc, network_seconds=0)
            return

        self._loading = True
        self._clear()
        self._status = H.muted(self.scroll, "🔎 Searching…")
        self._status.grid(row=0, column=0, sticky="w", padx=12, pady=(6, 2))
        self.btn_search.configure(text="Cancel", command=self.cancel_search, state="normal")
        cfg = dict(self.app.cfg)
        started = time.perf_counter()
        cancel_event = threading.Event()
        self._search_cancel_event = cancel_event

        def work():
            try:
                if cancel_event.is_set():
                    return
                results = service.fetch(parsed, cfg)
                if cancel_event.is_set():
                    return
                elapsed = time.perf_counter() - started
                self.app.post(self._on_results, generation, results, parsed, None,
                              network_seconds=elapsed, _coalesce=f"search-result:{id(self)}:{generation}")
            except Exception as exc:
                if cancel_event.is_set():
                    return
                logger.exception("YouTube search failed (generation %s)", generation)
                elapsed = time.perf_counter() - started
                self.app.post(self._on_results, generation, None, parsed, exc,
                              network_seconds=elapsed, _coalesce=f"search-result:{id(self)}:{generation}")

        future = self.app.submit_background(work)
        self._search_future = future
        if future is None:
            self._loading = False
            self._on_results(generation, None, parsed, service.ServiceError(
                "TubeDesk is busy with background work. Try again in a moment."), network_seconds=0)

    def _on_results(self, generation, items, parsed, error, network_seconds=0, preserve_limit=False):
        del preserve_limit  # retained for call compatibility with older smoke tests
        if generation != self._search_generation or self.app._close_requested or self._closed:
            return
        self._loading = False
        self._search_future = None
        self._search_cancel_event = None
        try:
            self.btn_search.configure(text="🔍  Search", command=self._toggle_search, state="normal")
        except Exception:
            logger.debug("Search button was unavailable while rendering results", exc_info=True)
        self._clear()
        self._last_parsed = parsed
        if error is not None:
            self._results = []
            box = ctk.CTkFrame(self.scroll, fg_color=C.CARD, corner_radius=12,
                               border_width=1, border_color=C.STROKE)
            box.grid(row=1, column=0, sticky="ew", padx=12, pady=12)
            ctk.CTkLabel(box, text="⚠  Couldn't load results", font=font(15, bold=True),
                         text_color=C.DANGER, anchor="w").pack(anchor="w", padx=16, pady=(14, 2))
            ctk.CTkLabel(box, text=utils.clean_error(error), font=font(13), text_color=C.TEXT_DIM,
                         anchor="w", justify="left", wraplength=760).pack(anchor="w", padx=16, pady=(0, 14))
            self._record_search_timing(network_seconds, 0, 0)
            return

        self._results = list(items or [])
        if not self._results:
            self._status = H.muted(self.scroll, "No results found.")
            self._status.grid(row=0, column=0, sticky="w", padx=12, pady=(6, 2))
            self._record_search_timing(network_seconds, 0, 0)
            return

        if parsed.get("type") == "search":
            label = f"{len(self._results)} results for “{utils.truncate(parsed.get('query', ''), 48)}”"
        elif parsed.get("type") == "playlist":
            label = f"Playlist · {len(self._results)} videos"
        else:
            label = "Video"
        self._status = H.muted(self.scroll, label)
        self._status.grid(row=0, column=0, sticky="w", padx=12, pady=(6, 2))

        self._results_base_row = 1
        if parsed.get("type") == "playlist" and len(self._results) > 1:
            self._create_playlist_actions()
            self._results_base_row = 2
        render_started = time.perf_counter()
        self._render_result_window(0)
        self._schedule_visible_work()
        self._record_search_timing(network_seconds, time.perf_counter() - render_started, len(self._results))

    def _record_search_timing(self, network_seconds: float, render_seconds: float, count: int) -> None:
        logger.info(
            "Search timing: network_or_service=%.3fs initial_render=%.3fs result_count=%d",
            max(0.0, float(network_seconds or 0)), max(0.0, float(render_seconds or 0)), count,
        )

    def _create_playlist_actions(self):
        card = ctk.CTkFrame(self.scroll, fg_color=C.CARD, corner_radius=12,
                            border_width=1, border_color=C.STROKE)
        card.grid(row=1, column=0, sticky="ew", padx=12, pady=(4, 8))
        card.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(card, text=f"▶ {len(self._results)} videos in this playlist",
                     font=font(13, bold=True), text_color=C.TEXT, anchor="w").grid(
            row=0, column=0, sticky="w", padx=14, pady=10)
        actions = ctk.CTkFrame(card, fg_color="transparent")
        actions.grid(row=0, column=1, padx=10, pady=8)
        H.button(actions, "⬇ Download all (MP4)", self._dl_all_mp4, kind="primary", width=170,
                 height=30, font_size=12).pack(side="left", padx=4)
        H.button(actions, "♪ All MP3", self._dl_all_mp3, kind="ghost", width=92,
                 height=30, font_size=12).pack(side="left", padx=4)
        H.button(actions, "📚 Save to Library", self._save_all, kind="ghost", width=130,
                 height=30, font_size=12).pack(side="left", padx=(4, 0))

    def _clear_result_rows(self):
        for row in self._rows:
            try:
                row.destroy()
            except Exception:
                logger.debug("Could not destroy an obsolete result row", exc_info=True)
        self._rows = []
        if self._top_spacer is not None:
            try:
                self._top_spacer.destroy()
            except Exception:
                pass
        self._top_spacer = None
        for widget in getattr(self, "_result_spacers", []):
            try:
                widget.destroy()
            except Exception:
                pass
        self._result_spacers = []

    def _make_spacer(self, row: int, height: int):
        spacer = ctk.CTkFrame(self.scroll, fg_color="transparent", height=max(1, int(height)), corner_radius=0)
        spacer.grid_propagate(False)
        spacer.grid(row=row, column=0, sticky="ew")
        self._result_spacers.append(spacer)
        return spacer

    def _render_result_window(self, start: int, scroll_fraction: float | None = None):
        total = len(self._results)
        if total <= 0:
            return
        self._clear_result_rows()
        max_start = max(0, total - RESULT_WINDOW_ROWS)
        start = max(0, min(int(start), max_start))
        end = min(total, start + RESULT_WINDOW_ROWS)
        top_row = self._results_base_row
        self._top_spacer = self._make_spacer(top_row, start * SEARCH_ROW_PITCH)
        row_start = top_row + 1 if self._top_spacer is not None else top_row
        self._rows = []
        for index in range(start, end):
            row = VideoRow(self.scroll, self, self._results[index])
            row.grid(row=row_start + index - start, column=0, sticky="ew", padx=12, pady=4)
            self._rows.append(row)
        self._make_spacer(row_start + end - start, (total - end) * SEARCH_ROW_PITCH)
        self._render_start, self._render_end = start, end
        if scroll_fraction is not None:
            self.app.after_idle(lambda: self._restore_scroll(scroll_fraction))
        self._schedule_visible_work()

    def _restore_scroll(self, fraction: float):
        try:
            self.scroll._parent_canvas.yview_moveto(max(0.0, min(1.0, fraction)))
        except Exception:
            logger.debug("Could not restore search scroll position", exc_info=True)

    def _on_scroll_changed(self, *_args):
        self._schedule_window_update()
        self._schedule_visible_work()

    def _schedule_window_update(self):
        if self._scroll_job is not None or self._closed:
            return
        try:
            self._scroll_job = self.app.after(60, self._update_result_window)
        except Exception:
            self._scroll_job = None

    def _update_result_window(self):
        self._scroll_job = None
        if not self._results or not self._rows or self._closed:
            return
        try:
            canvas = self.scroll._parent_canvas
            top = float(canvas.canvasy(0))
            height = max(1, int(canvas.winfo_height()))
            base_y = float(self._top_spacer.winfo_y()) if self._top_spacer is not None else 0.0
            first_visible = max(0, int((top - base_y) // SEARCH_ROW_PITCH))
            visible_count = max(1, math.ceil(height / SEARCH_ROW_PITCH))
            new_start = self._render_start
            if first_visible < self._render_start + RESULT_OVERSCAN_ROWS:
                new_start = max(0, first_visible - RESULT_OVERSCAN_ROWS)
            elif first_visible + visible_count + RESULT_OVERSCAN_ROWS >= self._render_end:
                new_start = min(max(0, len(self._results) - RESULT_WINDOW_ROWS),
                                max(0, first_visible - RESULT_OVERSCAN_ROWS))
            if new_start != self._render_start:
                fraction = float(canvas.yview()[0])
                self._render_result_window(new_start, scroll_fraction=fraction)
        except Exception:
            logger.debug("Could not update the virtual search window", exc_info=True)

    def _schedule_visible_work(self):
        if self._visible_job is not None or self._closed:
            return
        try:
            self._visible_job = self.app.after(80, self._load_visible_work)
        except Exception:
            self._visible_job = None

    def _load_visible_work(self):
        self._visible_job = None
        if self._closed:
            return
        try:
            canvas = self.scroll._parent_canvas
            top = float(canvas.canvasy(0))
            bottom = top + max(1, int(canvas.winfo_height()))
        except Exception:
            return
        for row in tuple(self._rows):
            if row._destroyed:
                continue
            try:
                row_top = float(row.winfo_y())
                row_bottom = row_top + max(1, float(row.winfo_height()))
            except tk.TclError:
                logger.debug("A search row closed before visibility checks completed", exc_info=True)
            else:
                if row_bottom < top - 2 * SEARCH_ROW_PITCH or row_top > bottom + 2 * SEARCH_ROW_PITCH:
                    continue
                row.load_thumbnail()
                self._enrich_visible_item(row.item)

    def _enrich_visible_item(self, item: dict):
        video_id = str(item.get("id") or "")
        if not video_id or item.get("duration") is not None or video_id in self._enrich_pending:
            return
        generation = self._enrich_generation
        self._enrich_pending[video_id] = generation
        cfg = dict(self.app.cfg)
        url = item.get("url") or f"https://www.youtube.com/watch?v={video_id}"

        def work():
            try:
                info = service.fetch_video_info(url, cfg)
                self.app.post(self._apply_enrich, generation, video_id, info, None,
                              _coalesce=f"metadata:{id(self)}:{generation}:{video_id}")
            except Exception as exc:  # noqa: BLE001
                logger.debug("Duration enrichment failed for a search result (%s)", type(exc).__name__)
                self.app.post(self._apply_enrich, generation, video_id, {}, exc,
                              _coalesce=f"metadata:{id(self)}:{generation}:{video_id}")

        future = self.app.submit_background(work)
        if future is not None:
            self._track_enrichment_future(future)
        elif self._enrich_pending.get(video_id) == generation:
            self._enrich_pending.pop(video_id, None)
            self.app.after(500, self._schedule_visible_work)

    def _apply_enrich(self, generation, video_id, info, error):
        if self._enrich_pending.get(video_id) == generation:
            self._enrich_pending.pop(video_id, None)
        if generation != self._enrich_generation or self._closed or error is not None:
            return
        target = next((item for item in self._results if item.get("id") == video_id), None)
        if target is None:
            return
        for row in tuple(self._rows):
            if row.item.get("id") == video_id:
                row.update_meta(info)
                break
        for key in ("duration", "view_count"):
            if info.get(key) is not None:
                target[key] = info[key]

    def _dl_all_mp4(self):
        cfg = self.app.cfg
        items = [{
            "url": it.get("url") or f"https://www.youtube.com/watch?v={it.get('id')}",
            "video_id": it.get("id"), "title": it.get("title"), "uploader": it.get("uploader"),
            "thumbnail": it.get("thumbnail"), "duration": it.get("duration"), "kind": "video",
            "quality": cfg.get("default_quality", "1080p"),
            "subtitles": bool(cfg.get("download_subtitles", False)),
            "sub_lang": cfg.get("subtitle_lang", "en"),
        } for it in self._results]
        self.app.enqueue(items)

    def _dl_all_mp3(self):
        items = [{
            "url": it.get("url") or f"https://www.youtube.com/watch?v={it.get('id')}",
            "video_id": it.get("id"), "title": it.get("title"), "uploader": it.get("uploader"),
            "thumbnail": it.get("thumbnail"), "duration": it.get("duration"),
            "kind": "audio", "audio_format": "mp3", "bitrate": "192", "embed_thumb": True,
        } for it in self._results]
        self.app.enqueue(items)

    def _save_all(self):
        payloads = []
        for item in self._results:
            payloads.append({
                "video_id": item.get("id"),
                "url": item.get("url") or f"https://www.youtube.com/watch?v={item.get('id')}",
                "title": item.get("title"), "uploader": item.get("uploader"),
                "thumbnail": item.get("thumbnail"), "duration": item.get("duration"),
                "kind": "video", "filepath": "",
            })
        seen_video_ids = set()
        seen_urls = set()
        for entry in self.app.store.entries():
            if entry.get("kind", "video") == "audio":
                continue
            if entry.get("video_id"):
                seen_video_ids.add(str(entry["video_id"]))
            if entry.get("url"):
                seen_urls.add(str(entry["url"]))
        fresh = []
        for item in payloads:
            video_id = str(item.get("video_id") or "")
            url = str(item.get("url") or "")
            if (not video_id or video_id in seen_video_ids or (url and url in seen_urls)):
                continue
            seen_video_ids.add(video_id)
            if url:
                seen_urls.add(url)
            fresh.append(item)
        added = self.app.store.add_entries(fresh)
        self.app.toast.show(f"Saved {len(added)} videos to Library", kind="ok")
        try:
            self.app._views["library"].refresh()
        except Exception:
            logger.exception("Could not refresh the library after batch save")

    def add_to_history_if_missing(self, payload: dict) -> dict:
        video_id = payload.get("video_id")
        url = payload.get("url") or (f"https://www.youtube.com/watch?v={video_id}" if video_id else "")
        matches = [entry for entry in self.app.store.entries()
                   if (video_id and entry.get("video_id") == video_id) or (url and entry.get("url") == url)]
        video_entry = next((entry for entry in matches if entry.get("kind", "video") != "audio"), None)
        if video_entry:
            return video_entry
        entry = self.app.store.add_entry({
            "video_id": video_id, "url": url, "title": payload.get("title"),
            "uploader": payload.get("uploader"), "thumbnail": payload.get("thumbnail"),
            "duration": payload.get("duration"), "kind": "video", "filepath": "",
        })
        try:
            self.app._views["library"].refresh()
        except Exception:
            logger.debug("Could not refresh the library after a history add", exc_info=True)
        return entry

    def context_entries(self) -> list[dict]:
        out = []
        store_entries = self.app.store.entries()
        for item in self._results:
            video_id = item.get("id")
            url = item.get("url") or f"https://www.youtube.com/watch?v={video_id}"
            found = next((entry for entry in store_entries
                          if ((video_id and entry.get("video_id") == video_id) or entry.get("url") == url)
                          and entry.get("kind", "video") != "audio"), None)
            out.append(found or {
                "id": f"tmp-{video_id}", "video_id": video_id, "url": url,
                "title": item.get("title"), "uploader": item.get("uploader"),
                "thumbnail": item.get("thumbnail"), "duration": item.get("duration"),
                "filepath": "", "kind": "video",
            })
        return out

    def on_show(self):
        try:
            self.entry.focus_set()
        except Exception:
            pass

    def shutdown(self):
        self._closed = True
        self._search_generation += 1
        self._enrich_generation += 1
        self._enrich_pending.clear()
        self._cancel_enrichment()
        if self._search_cancel_event is not None:
            self._search_cancel_event.set()
            self._search_cancel_event = None
        if self._search_future is not None:
            self._search_future.cancel()
        for after_id in (self._scroll_job, self._visible_job):
            if after_id is not None:
                try:
                    self.app.after_cancel(after_id)
                except Exception:
                    pass
        self._search_future = None

    def apply_theme(self):
        """Keep view/results intact; only update the scrollable surface."""
        self.configure(fg_color=C.BG)
        self.scroll.configure(fg_color="transparent")
