"""Virtualized library card grid with bounded, lazy thumbnail loading."""
from __future__ import annotations

import logging
import math
import os
import tkinter as tk

import customtkinter as ctk

from . import ui as H
from . import utils
from .theme import C, font
from .thumbcache import audio_art, ensure_thumb, fit_thumb, get_cached_thumb

logger = logging.getLogger(__name__)

CARD_W, CARD_H = 250, 218
THUMB_W, THUMB_H = 224, 126
COLS = 4
LIBRARY_ROW_PITCH = CARD_H + 18
LIBRARY_WINDOW_ROWS = 5
LIBRARY_OVERSCAN_ROWS = 1


class EntryCard(ctk.CTkFrame):
    def __init__(self, master, view: "LibraryView", entry: dict):
        super().__init__(master, fg_color=C.CARD, corner_radius=12, width=CARD_W, height=CARD_H,
                         border_width=1, border_color=C.STROKE)
        self.view = view
        self.entry = entry
        self.grid_propagate(False)
        self._img = None
        self._destroyed = False
        self._thumb_requested = False
        self._thumb_future = None

        thumb = ctk.CTkFrame(self, fg_color=C.THUMB_BG, corner_radius=8, width=THUMB_W, height=THUMB_H)
        thumb.grid(row=0, column=0, padx=12, pady=(12, 6))
        thumb.grid_propagate(False)
        thumb.pack_propagate(False)
        self.thumb_lbl = ctk.CTkLabel(thumb, text="")
        self.thumb_lbl.pack(fill="both", expand=True)
        self.thumb_lbl._thumb_frame = thumb
        self._thumb_frame = thumb

        # Placeholder generation is cached and intentionally tiny; decoding real
        # images is always dispatched through the application's bounded pool.
        try:
            ph = fit_thumb(None, THUMB_W, THUMB_H, bg=C.THUMB_BG, fg=C.TEXT_DIM)
            self._img = ctk.CTkImage(light_image=ph, dark_image=ph, size=(THUMB_W, THUMB_H))
            self.thumb_lbl.configure(image=self._img)
        except Exception:
            logger.debug("Could not create a library thumbnail placeholder", exc_info=True)

        self._overlay = ctk.CTkFrame(thumb, fg_color="transparent")
        self._overlay.place(relx=0.5, rely=0.5, anchor="center")
        self._play_btn = ctk.CTkButton(self._overlay, text="▶", width=44, height=44, corner_radius=22,
                                       fg_color=C.ACCENT, hover_color=C.ACCENT_HOVER, text_color="#ffffff",
                                       font=font(18, bold=True), command=self._play)
        self._play_btn.pack()

        title = utils.truncate(entry.get("title") or "Untitled", 46)
        self.title_lbl = ctk.CTkLabel(self, text=title, font=font(12, bold=True), text_color=C.TEXT,
                                      anchor="w", justify="left", wraplength=THUMB_W)
        self.title_lbl.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 0))

        meta_parts = []
        if entry.get("uploader"):
            meta_parts.append(utils.truncate(entry["uploader"], 18))
        if entry.get("kind") == "audio":
            meta_parts.append("♪ audio")
        elif entry.get("filepath"):
            meta_parts.append("✔ on disk")
        self.meta_lbl = ctk.CTkLabel(self, text=" · ".join(meta_parts) or " ", font=font(11),
                                     text_color=C.TEXT_DIM, anchor="w")
        self.meta_lbl.grid(row=2, column=0, sticky="ew", padx=14)

        watched = float(entry.get("watched_seconds") or 0)
        dur = float(entry.get("duration") or 0)
        self._prog = None
        if dur > 0 and watched > 1:
            self._prog = ctk.CTkProgressBar(self, height=4, fg_color=C.TRACK,
                                             progress_color=C.ACCENT, corner_radius=2)
            self._prog.set(min(1.0, watched / dur))
            self._prog.grid(row=3, column=0, sticky="ew", padx=14, pady=(2, 0))

        self.fav_lbl = None
        if entry.get("favorite"):
            self.fav_lbl = ctk.CTkLabel(self, text="♥", font=font(14, bold=True),
                                        text_color="#ffffff", fg_color=C.ACCENT, corner_radius=9,
                                        width=22, height=20)
            self.fav_lbl.place(in_=self._thumb_frame, relx=0.98, rely=0.04, anchor="ne")

        for widget in (self, self.title_lbl, self.meta_lbl, self.thumb_lbl):
            widget.bind("<Button-3>", self._context_menu)
            widget.bind("<Double-Button-1>", lambda _event: self._play())
            widget.bind("<Enter>", self._enter)
            widget.bind("<Leave>", self._leave)
        self.thumb_lbl.bind("<Button-1>", lambda _event: self._play())

    def destroy(self):
        self._destroyed = True
        if self._thumb_future is not None:
            self._thumb_future.cancel()
        try:
            super().destroy()
        except Exception:
            pass

    # ---------------- hover ----------------
    def _enter(self, _event=None):
        try:
            self.configure(fg_color=C.CARD_HOVER)
        except Exception:
            logger.debug("Could not highlight a library card", exc_info=True)

    def _leave(self, _event=None):
        try:
            self.configure(fg_color=C.CARD)
        except Exception:
            logger.debug("Could not reset a library card", exc_info=True)

    # ---------------- thumbnail ----------------
    def load_thumbnail(self):
        if self._thumb_requested or self._destroyed:
            return
        self._thumb_requested = True
        entry = dict(self.entry)
        video_id = entry.get("video_id")

        def work():
            try:
                if entry.get("kind") == "audio" and entry.get("filepath") and os.path.isfile(entry["filepath"]):
                    image = audio_art(THUMB_W, THUMB_H, bg=C.THUMB_BG, accent=C.ACCENT)
                else:
                    path = get_cached_thumb(video_id) if video_id else None
                    if path is None and video_id:
                        path = ensure_thumb(video_id, entry.get("thumbnail"))
                    image = fit_thumb(path, THUMB_W, THUMB_H, bg=C.THUMB_BG, fg=C.TEXT_DIM)
            except Exception:
                logger.exception("Could not prepare a library thumbnail")
                image = fit_thumb(None, THUMB_W, THUMB_H, bg=C.THUMB_BG, fg=C.TEXT_DIM)
            self.view.app.post(
                self._show_image, image,
                _coalesce=f"library-thumbnail:{id(self)}",
            )

        self._thumb_future = self.view.app.submit_background(work)
        if self._thumb_future is None:
            self._thumb_requested = False
            self.view._schedule_visible_work(delay=250)

    def _show_image(self, image):
        if self._destroyed:
            return
        try:
            self._img = ctk.CTkImage(light_image=image, dark_image=image, size=(THUMB_W, THUMB_H))
            self.thumb_lbl.configure(image=self._img)
        except Exception:
            logger.debug("Could not display a library thumbnail", exc_info=True)

    # ---------------- actions ----------------
    def _play(self):
        self.view.app.play_entry(self.entry, context=self.view.context_entries())

    def _context_menu(self, event):
        menu = __import__("tkinter").Menu(self, tearoff=0)
        menu.add_command(label="▶  Play", command=self._play)
        menu.add_command(label="♥  " + ("Remove favorite" if self.entry.get("favorite") else "Add favorite"),
                         command=self._toggle_fav)
        if self.entry.get("filepath") and os.path.isfile(self.entry["filepath"]):
            menu.add_command(label="📂  Show in folder",
                             command=lambda: utils.open_in_explorer(self.entry["filepath"], select_file=True))
            menu.add_command(label="⧉  Copy file path", command=self._copy_path)
        menu.add_separator()
        menu.add_command(label="⬇  Download MP4", command=lambda: self._download("video"))
        menu.add_command(label="♪  Download MP3", command=lambda: self._download("audio"))
        menu.add_command(label="🌐  Open on YouTube", command=self._open_youtube)
        menu.add_separator()
        menu.add_command(label="🗑  Remove from Library", command=self._remove)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _copy_path(self):
        try:
            self.clipboard_clear()
            self.clipboard_append(self.entry.get("filepath") or "")
            self.view.app.toast.show("File path copied", kind="info")
        except Exception:
            logger.debug("Could not copy a library file path", exc_info=True)

    def _toggle_fav(self):
        store = self.view.app.store
        new_val = not bool(self.entry.get("favorite"))
        store.update_entry(self.entry.get("id"), favorite=new_val)
        self.entry["favorite"] = new_val
        self.view.app.toast.show("Added to favorites ♥" if new_val else "Removed from favorites", kind="info")
        self.view.refresh(keep_scroll=True)

    def _download(self, kind: str):
        cfg = self.view.app.cfg
        item = {
            "url": self.entry.get("url") or f"https://www.youtube.com/watch?v={self.entry.get('video_id')}",
            "video_id": self.entry.get("video_id"), "title": self.entry.get("title"),
            "uploader": self.entry.get("uploader"), "thumbnail": self.entry.get("thumbnail"),
            "duration": self.entry.get("duration"), "kind": kind,
        }
        if kind == "video":
            item["quality"] = cfg.get("default_quality", "1080p")
            item["subtitles"] = bool(cfg.get("download_subtitles", False))
            item["sub_lang"] = cfg.get("subtitle_lang", "en")
        else:
            item.update(audio_format="mp3", bitrate="192", embed_thumb=True)
        self.view.app.enqueue([item])

    def _open_youtube(self):
        import webbrowser

        url = self.entry.get("url") or f"https://www.youtube.com/watch?v={self.entry.get('video_id')}"
        webbrowser.open(url)

    def _remove(self):
        app = self.view.app

        def do_remove():
            app.store.remove_entry(self.entry.get("id"))
            self.view.refresh()
            app.toast.show("Removed from Library", kind="info")

        H.confirm_dialog(
            app, "Remove from Library?",
            f"“{utils.truncate(self.entry.get('title') or '', 60)}” will be removed from your library. "
            "Downloaded files on disk are not deleted.",
            do_remove, yes_text="Remove",
        )


class LibraryView(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, fg_color=C.BG, corner_radius=0)
        self.app = app
        self._filter = "all"
        self._query = ""
        self._cards: list[EntryCard] = []
        self._shown_entries: list[dict] = []
        self._data_key = None
        self._render_start_row = 0
        self._render_end_row = 0
        self._result_spacers = []
        self._query_job = None
        self._scroll_job = None
        self._visible_job = None
        self._closed = False

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)

        head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=24, pady=(20, 4))
        head.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(head, text="Library", font=font(24, bold=True), text_color=C.TEXT).grid(row=0, column=0, sticky="w")
        self.count_lbl = H.muted(head, "")
        self.count_lbl.grid(row=0, column=1, sticky="w", padx=(12, 0), pady=(8, 0))

        tabs = ctk.CTkFrame(self, fg_color="transparent")
        tabs.grid(row=1, column=0, sticky="ew", padx=24, pady=(10, 2))
        self._tab_buttons = {}
        for key, label in (("all", "All"), ("favorites", "♥ Favorites"), ("video", "Videos"),
                           ("audio", "♪ Audio"), ("ready", "✔ On disk")):
            btn = ctk.CTkButton(tabs, text=label, height=30, corner_radius=15, width=1,
                                fg_color="transparent", hover_color=C.CARD_HOVER, text_color=C.TEXT_DIM,
                                font=font(13), command=lambda k=key: self._set_filter(k))
            btn.pack(side="left", padx=(0, 6))
            self._tab_buttons[key] = btn

        self.search_entry = H.entry(self, placeholder="Filter your library…", height=36)
        self.search_entry.grid(row=2, column=0, sticky="ew", padx=24, pady=(8, 4))
        self.search_entry.bind("<KeyRelease>", self._on_query)

        self.scroll = ctk.CTkScrollableFrame(self, fg_color="transparent", corner_radius=0)
        self.scroll.grid(row=3, column=0, sticky="nsew", padx=12, pady=(0, 10))
        for column in range(COLS):
            self.scroll.grid_columnconfigure(column, weight=1)
        H.bind_scroll_changed(self.scroll, self._on_scroll_changed)
        self._empty_lbl = None

    def _set_filter(self, key):
        self._filter = key
        self.refresh()

    def _on_query(self, _event=None):
        self._query = (self.search_entry.get() or "").strip().lower()
        if self._query_job is not None:
            try:
                self.app.after_cancel(self._query_job)
            except Exception:
                pass
        self._query_job = self.app.after(140, self.refresh)

    def _passes(self, entry: dict) -> bool:
        if self._filter == "favorites" and not entry.get("favorite"):
            return False
        if self._filter == "audio" and entry.get("kind") != "audio":
            return False
        if self._filter == "video" and entry.get("kind") == "audio":
            return False
        if self._filter == "ready" and not (entry.get("filepath") and os.path.isfile(entry["filepath"])):
            return False
        if self._query:
            haystack = ((entry.get("title") or "") + " " + (entry.get("uploader") or "")).casefold()
            if self._query not in haystack:
                return False
        return True

    def refresh(self, keep_scroll=False):
        self._query_job = None
        if self._closed:
            return
        scroll_fraction = 0.0
        if keep_scroll:
            try:
                scroll_fraction = float(self.scroll._parent_canvas.yview()[0])
            except Exception:
                pass

        revision = getattr(self.app.store, "revision", 0)
        key = (revision, self._filter, self._query)
        if key == self._data_key:
            if keep_scroll:
                self._restore_scroll(scroll_fraction)
            return
        self._data_key = key

        entries = list(reversed(self.app.store.entries()))
        shown = [entry for entry in entries if self._passes(entry)]
        self._shown_entries = shown
        self.count_lbl.configure(text=f"{len(shown)} of {len(entries)} items" if entries else "")
        for key_name, button in self._tab_buttons.items():
            if key_name == self._filter:
                button.configure(fg_color=C.CARD, text_color=C.ACCENT, font=font(13, bold=True))
            else:
                button.configure(fg_color="transparent", text_color=C.TEXT_DIM, font=font(13))

        self._clear_rendered_widgets()
        if not shown:
            self._show_empty(entries)
            return
        self._empty_lbl = None
        self._render_window(0, scroll_fraction=scroll_fraction if keep_scroll else None)

    def _show_empty(self, all_entries: list[dict]):
        self._empty_lbl = ctk.CTkFrame(self.scroll, fg_color="transparent")
        self._empty_lbl.grid(row=0, column=0, columnspan=COLS, pady=60)
        icon = "♥" if self._filter == "favorites" else "📚"
        ctk.CTkLabel(self._empty_lbl, text=icon, font=("Segoe UI", 40), text_color=C.TEXT_DIM).pack()
        text = "Nothing here yet" if not all_entries else "No items match this filter"
        ctk.CTkLabel(self._empty_lbl, text=text, font=font(15, bold=True), text_color=C.TEXT).pack(pady=(8, 2))
        if not all_entries:
            ctk.CTkLabel(
                self._empty_lbl,
                text="Play or download something from Search — it will appear here automatically.",
                font=font(13), text_color=C.TEXT_DIM,
            ).pack()

    def _clear_rendered_widgets(self):
        for card in self._cards:
            try:
                card.destroy()
            except Exception:
                logger.debug("Could not destroy a library card", exc_info=True)
        self._cards = []
        for spacer in self._result_spacers:
            try:
                spacer.destroy()
            except Exception:
                pass
        self._result_spacers = []
        for widget in tuple(self.scroll.winfo_children()):
            if widget is self._empty_lbl:
                try:
                    widget.destroy()
                except Exception:
                    pass
        self._empty_lbl = None

    def _make_spacer(self, row: int, height: int):
        spacer = ctk.CTkFrame(self.scroll, fg_color="transparent", height=max(1, int(height)), corner_radius=0)
        spacer.grid_propagate(False)
        spacer.grid(row=row, column=0, columnspan=COLS, sticky="ew")
        self._result_spacers.append(spacer)
        return spacer

    def _render_window(self, start_row: int, scroll_fraction: float | None = None):
        total = len(self._shown_entries)
        if total <= 0:
            return
        self._clear_rendered_widgets()
        total_rows = math.ceil(total / COLS)
        max_start = max(0, total_rows - LIBRARY_WINDOW_ROWS)
        start_row = max(0, min(int(start_row), max_start))
        end_row = min(total_rows, start_row + LIBRARY_WINDOW_ROWS)

        top_spacer = self._make_spacer(0, start_row * LIBRARY_ROW_PITCH)
        row_base = 1 if top_spacer is not None else 0
        start_index = start_row * COLS
        end_index = min(total, end_row * COLS)
        self._cards = []
        for index in range(start_index, end_index):
            card = EntryCard(self.scroll, self, self._shown_entries[index])
            card_row = row_base + index // COLS - start_row
            card.grid(row=card_row, column=index % COLS, padx=8, pady=8, sticky="n")
            self._cards.append(card)
        self._make_spacer(row_base + end_row - start_row,
                          (total_rows - end_row) * LIBRARY_ROW_PITCH)
        self._render_start_row, self._render_end_row = start_row, end_row
        if scroll_fraction is not None:
            self.app.after_idle(lambda fraction=scroll_fraction: self._restore_scroll(fraction))
        self._schedule_visible_work()

    def _restore_scroll(self, fraction: float):
        try:
            self.scroll._parent_canvas.yview_moveto(max(0.0, min(1.0, fraction)))
        except Exception:
            logger.debug("Could not restore library scroll position", exc_info=True)

    def _on_scroll_changed(self, *_args):
        if self._scroll_job is None and not self._closed:
            try:
                self._scroll_job = self.app.after(60, self._update_window)
            except Exception:
                self._scroll_job = None
        self._schedule_visible_work()

    def _update_window(self):
        self._scroll_job = None
        if not self._cards or self._closed:
            return
        try:
            canvas = self.scroll._parent_canvas
            top = float(canvas.canvasy(0))
            height = max(1, int(canvas.winfo_height()))
            top_spacer = self._result_spacers[0] if self._result_spacers else None
            base_y = float(top_spacer.winfo_y()) if top_spacer is not None else 0.0
            first_visible = max(0, int((top - base_y) // LIBRARY_ROW_PITCH))
            visible_rows = max(1, math.ceil(height / LIBRARY_ROW_PITCH))
            start_row = self._render_start_row
            if first_visible < self._render_start_row + LIBRARY_OVERSCAN_ROWS:
                start_row = max(0, first_visible - LIBRARY_OVERSCAN_ROWS)
            elif first_visible + visible_rows + LIBRARY_OVERSCAN_ROWS >= self._render_end_row:
                total_rows = math.ceil(len(self._shown_entries) / COLS)
                start_row = min(max(0, total_rows - LIBRARY_WINDOW_ROWS),
                                max(0, first_visible - LIBRARY_OVERSCAN_ROWS))
            if start_row != self._render_start_row:
                fraction = float(canvas.yview()[0])
                self._render_window(start_row, scroll_fraction=fraction)
        except Exception:
            logger.debug("Could not update the virtual library window", exc_info=True)

    def _schedule_visible_work(self, delay=80):
        if self._visible_job is None and not self._closed:
            try:
                self._visible_job = self.app.after(delay, self._load_visible_thumbnails)
            except Exception:
                self._visible_job = None

    def _load_visible_thumbnails(self):
        self._visible_job = None
        if self._closed:
            return
        try:
            canvas = self.scroll._parent_canvas
            top = float(canvas.canvasy(0))
            bottom = top + max(1, int(canvas.winfo_height()))
        except tk.TclError:
            logger.debug("Could not inspect the library viewport after a widget closed", exc_info=True)
            return
        for card in tuple(self._cards):
            if card._destroyed:
                continue
            try:
                card_top = float(card.winfo_y())
                card_bottom = card_top + max(1, float(card.winfo_height()))
            except tk.TclError:
                logger.debug("A library card was destroyed before visibility checks completed", exc_info=True)
                continue
            if card_bottom < top - LIBRARY_ROW_PITCH or card_top > bottom + LIBRARY_ROW_PITCH:
                continue
            card.load_thumbnail()

    def context_entries(self) -> list[dict]:
        return list(self._shown_entries)

    def on_show(self):
        self.refresh()

    def shutdown(self):
        self._closed = True
        for job in (self._query_job, self._scroll_job, self._visible_job):
            if job is not None:
                try:
                    self.app.after_cancel(job)
                except tk.TclError:
                    logger.debug("A library callback had already expired", exc_info=True)
        self._query_job = self._scroll_job = self._visible_job = None

    def apply_theme(self):
        """Theme changes are applied in place by TubeDeskApp; preserve card state."""
        self.configure(fg_color=C.BG)
        self.scroll.configure(fg_color="transparent")
