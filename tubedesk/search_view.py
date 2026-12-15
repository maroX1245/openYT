"""Search / browse view: search YouTube, paste links, pick a result → play or download."""
from __future__ import annotations

import threading

import customtkinter as ctk

from . import service, utils
from .theme import C, font
from . import ui as H
from .thumbcache import fit_thumb, get_cached_thumb, ensure_thumb
from .workers import DaemonThreadPool

CARD_W, CARD_H = 236, 84
THUMB_W, THUMB_H = 128, 72

RESULT_LIMIT_RENDER = 24


class VideoRow(ctk.CTkFrame):
    """One search result row."""

    def __init__(self, master, view: "SearchView", item: dict):
        super().__init__(master, fg_color=C.CARD, corner_radius=12, border_width=1, border_color=C.STROKE)
        self.view = view
        self.item = item
        self._img = None

        self.grid_columnconfigure(1, weight=1)

        # thumbnail
        self.thumb_label = ctk.CTkLabel(self, text="", width=THUMB_W, height=THUMB_H, fg_color=C.THUMB_BG,
                                        corner_radius=8)
        self.thumb_label.grid(row=0, column=0, rowspan=3, padx=(10, 12), pady=10)
        self._set_placeholder()

        # duration badge on the thumb
        self.dur_lbl = ctk.CTkLabel(self, text=utils.human_duration(item.get("duration")) if item.get("duration") else "",
                                    font=font(10, bold=True), fg_color="#000000", text_color="#ffffff",
                                    corner_radius=4, padx=4, height=18)
        if item.get("duration"):
            self.dur_lbl.place(in_=self.thumb_label, relx=0.98, rely=0.97, anchor="se")

        title = ctk.CTkLabel(self, text=utils.truncate(item.get("title") or "Untitled", 78),
                             font=font(13, bold=True), text_color=C.TEXT, anchor="w", justify="left")
        title.grid(row=0, column=1, sticky="ew", padx=(0, 10), pady=(10, 0))

        meta_parts = []
        if item.get("uploader"):
            meta_parts.append(item["uploader"])
        if item.get("view_count"):
            try:
                meta_parts.append(f"{int(item['view_count']):,} views")
            except Exception:
                pass
        self.meta = H.muted(self, "  ·  ".join(meta_parts) or " ")
        self.meta.grid(row=1, column=1, sticky="w", padx=(0, 10), pady=(1, 0))

        # actions
        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.grid(row=2, column=1, sticky="w", padx=(0, 10), pady=(6, 8))

        btn_play = H.button(actions, "▶  Play", lambda: self._play(), kind="primary", width=88, height=30, font_size=12)
        btn_play.pack(side="left", padx=(0, 6))
        btn_mp4 = H.button(actions, "⬇ MP4", lambda: self._dl("video"), kind="ghost", width=82, height=30, font_size=12)
        btn_mp4.pack(side="left", padx=(0, 6))
        btn_mp3 = H.button(actions, "♪ MP3", lambda: self._dl("audio"), kind="ghost", width=82, height=30, font_size=12)
        btn_mp3.pack(side="left", padx=(0, 6))
        btn_fav = H.button(actions, "＋ Library", lambda: self._save_fav(), kind="subtle", width=92, height=30, font_size=12)
        btn_fav.pack(side="left")

        self._load_thumb()

    def _set_placeholder(self):
        try:
            img = fit_thumb(None, THUMB_W, THUMB_H, bg=C.THUMB_BG, fg=C.TEXT_DIM)
            self._img = ctk.CTkImage(light_image=img, dark_image=img, size=(THUMB_W, THUMB_H))
            self.thumb_label.configure(image=self._img)
        except Exception:
            pass

    def update_meta(self, info: dict):
        """Apply lazily-fetched duration / views to this row."""
        try:
            dur = info.get("duration")
            if dur and not self.item.get("duration"):
                self.item["duration"] = dur
                self.dur_lbl.configure(text=utils.human_duration(dur))
                if not self.dur_lbl.winfo_ismapped():
                    self.dur_lbl.place(in_=self.thumb_label, relx=0.98, rely=0.97, anchor="se")
            vc = info.get("view_count")
            if vc and not self.item.get("view_count"):
                self.item["view_count"] = vc
            parts = []
            if self.item.get("uploader"):
                parts.append(self.item["uploader"])
            if self.item.get("view_count"):
                try:
                    parts.append(f"{int(self.item['view_count']):,} views")
                except Exception:
                    pass
            self.meta.configure(text="  ·  ".join(parts) or " ")
        except Exception:
            pass

    def _load_thumb(self):
        vid = self.item.get("id")
        if not vid:
            return
        cached = get_cached_thumb(vid)

        def work():
            path = cached or ensure_thumb(vid, self.item.get("thumbnail"))
            if path:
                self.view.app.post(self._show_thumb, path)

        self.view.app.submit_background(work)

    def _show_thumb(self, path: str):
        try:
            img = fit_thumb(path, THUMB_W, THUMB_H, bg=C.THUMB_BG, fg=C.TEXT_DIM)
            self._img = ctk.CTkImage(light_image=img, dark_image=img, size=(THUMB_W, THUMB_H))
            self.thumb_label.configure(image=self._img)
        except Exception:
            pass

    # ---------------- actions ----------------
    def _payload(self) -> dict:
        it = self.item
        return {
            "url": it.get("url") or f"https://www.youtube.com/watch?v={it.get('id')}",
            "video_id": it.get("id"), "title": it.get("title"), "uploader": it.get("uploader"),
            "thumbnail": it.get("thumbnail"), "duration": it.get("duration"),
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
            item["audio_format"] = "mp3"
            item["bitrate"] = "192"
            item["embed_thumb"] = True
        self.view.app.enqueue([item])

    def _save_fav(self):
        entry = self.view.add_to_history_if_missing(self._payload())
        self.view.app.store.update_entry(entry.get("id"), favorite=True)
        self.view.app.toast.show("Saved to Library ♥", kind="info")
        try:
            self.view.app._views["library"].refresh()
        except Exception:
            pass


class SearchView(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, fg_color=C.BG, corner_radius=0)
        self.app = app
        self._results: list[dict] = []
        self._loading = False
        self._rows: list[VideoRow] = []
        self._enrich_pool = DaemonThreadPool(max_workers=4, max_queue=32, name="td-enrich")
        self._enrich_token = 0
        self._search_generation = 0

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        # header
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=24, pady=(20, 4))
        head.grid_columnconfigure(0, weight=1)
        self.h_title = ctk.CTkLabel(head, text="Search YouTube", font=font(24, bold=True),
                                    text_color=C.TEXT, anchor="w")
        self.h_title.grid(row=0, column=0, sticky="w")
        self.h_sub = ctk.CTkLabel(head, text="Search, paste a video link, a playlist link, or a channel link",
                                  font=font(13), text_color=C.TEXT_DIM, anchor="w")
        self.h_sub.grid(row=1, column=0, sticky="w", pady=(2, 0))

        # search bar
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=1, column=0, sticky="ew", padx=24, pady=(12, 8))
        bar.grid_columnconfigure(0, weight=1)
        self.entry = H.entry(bar, placeholder="Search videos, or paste a YouTube / playlist / channel link…",
                             height=42, font=font(14))
        self.entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.entry.bind("<Return>", lambda e: self.do_search())
        self.btn_search = H.button(bar, "🔍  Search", self.do_search, kind="primary", width=118, height=42, font_size=14)
        self.btn_search.grid(row=0, column=1)
        self.btn_paste = H.button(bar, "📋 Paste", self.paste_clipboard, kind="ghost", width=92, height=42)
        self.btn_paste.grid(row=0, column=2, padx=(8, 0))

        # tips row (chips)
        self.tips = ctk.CTkFrame(self, fg_color="transparent")
        self.tips.grid(row=1, column=0, sticky="ew", padx=24, pady=(52, 0))
        for i, (label, q) in enumerate([("🎵 Music", "top songs playlist"), ("📰 News", "world news today"),
                                        ("🎓 Tutorials", "python tutorial"), ("😂 Funny", "funny videos")]):
            chip = ctk.CTkButton(self.tips, text=label, height=26, corner_radius=13, fg_color=C.CARD,
                                 hover_color=C.CARD_HOVER, text_color=C.TEXT_DIM, font=font(12),
                                 command=lambda query=q: self._quick(query))
            chip.pack(side="left", padx=(0, 8))

        # results scroll area
        self.scroll = ctk.CTkScrollableFrame(self, fg_color="transparent", corner_radius=0)
        self.scroll.grid(row=2, column=0, sticky="nsew", padx=12, pady=(4, 12))
        self.scroll.grid_columnconfigure(0, weight=1)

        # status line
        self.status = H.muted(self.scroll, "")
        self.status.grid(row=0, column=0, sticky="w", padx=12, pady=(6, 2))

        self._welcome = None
        self._render_welcome()

    # ------------------------------------------------------------------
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
        for text, color in (
            ("▶  Play instantly in the built-in player", C.TEXT_DIM),
            ("⬇  Download MP4 up to 4K", C.TEXT_DIM),
            ("♪  Extract MP3 — with cover art", C.TEXT_DIM),
            ("📚  Playlists & channels — pick what you want", C.TEXT_DIM),
        ):
            ctk.CTkLabel(hints, text=text, font=font(13), text_color=color).pack(anchor="w", pady=2)

    def _quick(self, q):
        self.entry.delete(0, "end")
        self.entry.insert(0, q)
        self.do_search()

    def paste_clipboard(self):
        try:
            txt = self.clipboard_get()
        except Exception:
            txt = ""
        if txt:
            self.entry.delete(0, "end")
            self.entry.insert(0, txt.strip())
            self.do_search()

    def _clear(self):
        for w in self.scroll.winfo_children():
            try:
                w.destroy()
            except Exception:
                pass
        self._rows = []
        self._welcome = None

    # ------------------------------------------------------------------
    def do_search(self):
        text = self.entry.get().strip()
        if not text:
            return
        # A new query supersedes any older request; stale replies are discarded.
        self._search_generation += 1
        generation = self._search_generation
        self._enrich_token += 1
        self._results = []
        try:
            parsed = service.parse_input(text)
        except service.ServiceError as exc:
            self._loading = False
            self._on_results(generation, None, {"type": "invalid"}, exc)
            return
        self._loading = True
        self._clear()
        self.status = H.muted(self.scroll, "🔎 Searching…")
        self.status.grid(row=0, column=0, sticky="w", padx=12, pady=(6, 2))
        self.btn_search.configure(text="…", state="disabled")
        cfg = dict(self.app.cfg)

        def work():
            try:
                items = service.fetch(parsed, cfg)
                self.app.post(self._on_results, generation, items, parsed, None)
            except Exception as exc:  # noqa: BLE001
                self.app.post(self._on_results, generation, None, parsed, exc)

        threading.Thread(target=work, name="td-search", daemon=True).start()

    def _on_results(self, generation, items, parsed, error, preserve_limit=False):
        if generation != self._search_generation or self.app._close_requested:
            return
        self._loading = False
        try:
            self.btn_search.configure(text="🔍  Search", state="normal")
        except Exception:
            return
        if (error is not None or items is not None) and not preserve_limit:
            self._render_limit = RESULT_LIMIT_RENDER
        self._last_parsed = parsed
        self._clear()
        if error is not None:
            self._results = []
            box = ctk.CTkFrame(self.scroll, fg_color=C.CARD, corner_radius=12, border_width=1, border_color=C.STROKE)
            box.grid(row=1, column=0, sticky="ew", padx=12, pady=12)
            ctk.CTkLabel(box, text="⚠  Couldn't load results", font=font(15, bold=True),
                         text_color=C.DANGER, anchor="w").pack(anchor="w", padx=16, pady=(14, 2))
            ctk.CTkLabel(box, text=str(error), font=font(13), text_color=C.TEXT_DIM,
                         anchor="w", justify="left", wraplength=760).pack(anchor="w", padx=16, pady=(0, 14))
            return

        self._results = items or []
        if not self._results:
            self.status = H.muted(self.scroll, "No results found.")
            self.status.grid(row=0, column=0, sticky="w", padx=12, pady=(6, 2))
            return

        if parsed.get("type") == "search":
            label = f"{len(self._results)} results for “{utils.truncate(parsed.get('query', ''), 48)}”"
        elif parsed.get("type") == "playlist":
            label = f"Playlist · {len(self._results)} videos"
        else:
            label = "Video"
        self.status = H.muted(self.scroll, label)
        self.status.grid(row=0, column=0, sticky="w", padx=12, pady=(6, 2))

        # playlist/channel action row
        row0 = 1
        if parsed.get("type") == "playlist" and len(self._results) > 1:
            action_card = ctk.CTkFrame(self.scroll, fg_color=C.CARD, corner_radius=12,
                                       border_width=1, border_color=C.STROKE)
            action_card.grid(row=1, column=0, sticky="ew", padx=12, pady=(4, 8))
            action_card.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(action_card, text=f"▶ {len(self._results)} videos in this playlist",
                         font=font(13, bold=True), text_color=C.TEXT, anchor="w").grid(row=0, column=0,
                                                                                      sticky="w", padx=14, pady=10)
            btns = ctk.CTkFrame(action_card, fg_color="transparent")
            btns.grid(row=0, column=1, padx=10, pady=8)
            H.button(btns, "⬇ Download all (MP4)", self._dl_all_mp4, kind="primary", width=170, height=30,
                     font_size=12).pack(side="left", padx=4)
            H.button(btns, "♪ All MP3", self._dl_all_mp3, kind="ghost", width=92, height=30,
                     font_size=12).pack(side="left", padx=4)
            H.button(btns, "📚 Save to Library", self._save_all, kind="ghost", width=130, height=30,
                     font_size=12).pack(side="left", padx=(4, 0))
            row0 = 2

        limit = getattr(self, "_render_limit", RESULT_LIMIT_RENDER)
        shown = self._results[:limit]
        for i, item in enumerate(shown):
            row = VideoRow(self.scroll, self, item)
            row.grid(row=row0 + i, column=0, sticky="ew", padx=12, pady=4)
            self._rows.append(row)

        remaining = len(self._results) - len(shown)
        if remaining > 0:
            more = H.button(self.scroll, f"Show {remaining} more results",
                            self._show_more, kind="ghost", height=34)
            more.grid(row=row0 + len(shown), column=0, pady=10)

        # lazily fill in missing durations / view counts (flat search omits them)
        self._enrich(shown)

    def _enrich(self, items):
        """Fetch duration/view_count for rows that lack them, in the background."""
        todo = [(i, it) for i, it in enumerate(items) if it.get("id") and it.get("duration") is None]
        if not todo:
            return
        self._enrich_token += 1
        token = self._enrich_token

        def work(idx, item):
            if self._enrich_token != token:
                return
            try:
                info = service.fetch_video_info(
                    item.get("url") or f"https://www.youtube.com/watch?v={item['id']}", self.app.cfg)
                if self._enrich_token != token:
                    return
                merged = {"duration": info.get("duration"), "view_count": info.get("view_count")}
                self.app.post(self._apply_enrich, idx, item.get("id"), merged)
            except Exception:
                pass

        for idx, item in todo:
            try:
                self._enrich_pool.submit(work, idx, item)
            except Exception:
                break

    def _apply_enrich(self, idx, vid, info):
        for row in self._rows:
            if row.item.get("id") == vid:
                row.update_meta(info)
                return

    def _show_more(self):
        self._render_limit = getattr(self, "_render_limit", RESULT_LIMIT_RENDER) + RESULT_LIMIT_RENDER
        results, parsed = self._results, getattr(self, "_last_parsed", {"type": "search"})
        self._on_results(self._search_generation, results, parsed, None, preserve_limit=True)

    # ------------------------------------------------------------------
    def _dl_all_mp4(self):
        cfg = self.app.cfg
        items = []
        for it in self._results:
            items.append({
                "url": it.get("url") or f"https://www.youtube.com/watch?v={it.get('id')}",
                "video_id": it.get("id"), "title": it.get("title"), "uploader": it.get("uploader"),
                "thumbnail": it.get("thumbnail"), "duration": it.get("duration"), "kind": "video",
                "quality": cfg.get("default_quality", "1080p"),
                "subtitles": bool(cfg.get("download_subtitles", False)),
                "sub_lang": cfg.get("subtitle_lang", "en"),
            })
        self.app.enqueue(items)

    def _dl_all_mp3(self):
        items = []
        for it in self._results:
            items.append({
                "url": it.get("url") or f"https://www.youtube.com/watch?v={it.get('id')}",
                "video_id": it.get("id"), "title": it.get("title"), "uploader": it.get("uploader"),
                "thumbnail": it.get("thumbnail"), "duration": it.get("duration"),
                "kind": "audio", "audio_format": "mp3", "bitrate": "192",
                "embed_thumb": True,
            })
        self.app.enqueue(items)

    def _save_all(self):
        n = 0
        for it in self._results:
            self.add_to_history_if_missing({
                "url": it.get("url") or f"https://www.youtube.com/watch?v={it.get('id')}",
                "video_id": it.get("id"), "title": it.get("title"), "uploader": it.get("uploader"),
                "thumbnail": it.get("thumbnail"), "duration": it.get("duration"),
            })
            n += 1
        self.app.toast.show(f"Saved {n} videos to Library", kind="ok")
        try:
            self.app._views["library"].refresh()
        except Exception:
            pass

    # ------------------------------------------------------------------
    def add_to_history_if_missing(self, payload: dict) -> dict:
        """Ensure an entry exists in the Library store and return it (with id)."""
        vid = payload.get("video_id")
        url = payload.get("url") or (f"https://www.youtube.com/watch?v={vid}" if vid else "")
        matches = [e for e in self.app.store.entries()
                   if (vid and e.get("video_id") == vid) or (url and e.get("url") == url)]
        video_entry = next((e for e in matches if e.get("kind", "video") != "audio"), None)
        if video_entry:
            return video_entry
        entry = self.app.store.add_entry({
            "video_id": vid, "url": url, "title": payload.get("title"),
            "uploader": payload.get("uploader"), "thumbnail": payload.get("thumbnail"),
            "duration": payload.get("duration"), "kind": "video", "filepath": "",
        })
        try:
            self.app._views["library"].refresh()
        except Exception:
            pass
        return entry

    def context_entries(self) -> list[dict]:
        """Entries for the current results — enables next/prev along the search list."""
        out = []
        for it in self._results:
            vid = it.get("id")
            url = it.get("url") or f"https://www.youtube.com/watch?v={vid}"
            matches = [e for e in self.app.store.entries()
                       if (vid and e.get("video_id") == vid) or e.get("url") == url]
            found = next((e for e in matches if e.get("kind", "video") != "audio"), None)
            if found is None:
                found = {
                    "id": f"tmp-{vid}", "video_id": vid, "url": url, "title": it.get("title"),
                    "uploader": it.get("uploader"), "thumbnail": it.get("thumbnail"),
                    "duration": it.get("duration"), "filepath": "", "kind": "video",
                }
            out.append(found)
        return out

    # ------------------------------------------------------------------
    def on_show(self):
        try:
            self.entry.focus_set()
        except Exception:
            pass

    def shutdown(self):
        """Stop background enrichment so the process can exit instantly."""
        try:
            self._search_generation += 1
            self._enrich_token += 1
            self._enrich_pool.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass

    def apply_theme(self):
        self.configure(fg_color=C.BG)
        self.scroll.configure(fg_color="transparent")
        # rebuild dynamic content to pick up new colors
        try:
            self.do_search() if self.entry.get().strip() else self._render_welcome()
        except Exception:
            pass
