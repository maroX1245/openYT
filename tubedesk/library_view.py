"""Library view: every video you played/saved/downloaded, as a card grid."""
from __future__ import annotations

import os

import customtkinter as ctk

from . import utils
from .theme import C, font
from . import ui as H
from .thumbcache import fit_thumb, get_cached_thumb, ensure_thumb, audio_art

CARD_W, CARD_H = 250, 218
THUMB_W, THUMB_H = 224, 126
COLS = 4


class EntryCard(ctk.CTkFrame):
    def __init__(self, master, view: "LibraryView", entry: dict):
        super().__init__(master, fg_color=C.CARD, corner_radius=12, width=CARD_W, height=CARD_H,
                         border_width=1, border_color=C.STROKE)
        self.view = view
        self.entry = entry
        self.grid_propagate(False)
        self._img = None

        thumb = ctk.CTkFrame(self, fg_color=C.THUMB_BG, corner_radius=8, width=THUMB_W, height=THUMB_H)
        thumb.grid(row=0, column=0, padx=12, pady=(12, 6))
        thumb.grid_propagate(False)
        thumb.pack_propagate(False)
        self.thumb_lbl = ctk.CTkLabel(thumb, text="")
        self.thumb_lbl.pack(fill="both", expand=True)
        self.thumb_lbl._thumb_frame = thumb
        self._thumb_frame = thumb

        # placeholder first (keeps the card laid out even before a thumbnail loads)
        try:
            ph = fit_thumb(None, THUMB_W, THUMB_H, bg=C.THUMB_BG, fg=C.TEXT_DIM)
            self._img = ctk.CTkImage(light_image=ph, dark_image=ph, size=(THUMB_W, THUMB_H))
            self.thumb_lbl.configure(image=self._img)
        except Exception:
            pass

        # hover overlay buttons (place on thumb frame)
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

        # progress bar showing watch progress
        watched = float(entry.get("watched_seconds") or 0)
        dur = float(entry.get("duration") or 0)
        self._prog = None
        if dur > 0 and watched > 1:
            self._prog = ctk.CTkProgressBar(self, height=4, fg_color=C.TRACK, progress_color=C.ACCENT, corner_radius=2)
            self._prog.set(min(1.0, watched / dur))
            self._prog.grid(row=3, column=0, sticky="ew", padx=14, pady=(2, 0))

        # small heart for favorites (only when set)
        self.fav_lbl = None
        if entry.get("favorite"):
            self.fav_lbl = ctk.CTkLabel(self, text="♥", font=font(14, bold=True),
                                        text_color="#ffffff", fg_color=C.ACCENT, corner_radius=9,
                                        width=22, height=20)
            self.fav_lbl.place(in_=self._thumb_frame, relx=0.98, rely=0.04, anchor="ne")

        # bindings
        for w in (self, self.title_lbl, self.meta_lbl, self.thumb_lbl):
            w.bind("<Button-3>", self._context_menu)
            w.bind("<Double-Button-1>", lambda e: self._play())
            w.bind("<Enter>", self._enter)
            w.bind("<Leave>", self._leave)

        self.thumb_lbl.bind("<Button-1>", lambda e: self._play())

        self._load_thumb()

    # ---------------- hover ----------------
    def _enter(self, _e=None):
        try:
            self.configure(fg_color=C.CARD_HOVER)
        except Exception:
            pass

    def _leave(self, _e=None):
        try:
            self.configure(fg_color=C.CARD)
        except Exception:
            pass

    # ---------------- thumb ----------------
    def _load_thumb(self):
        e = self.entry
        vid = e.get("video_id")

        if e.get("kind") == "audio" and e.get("filepath") and os.path.isfile(e["filepath"]):
            try:
                img = audio_art(THUMB_W, THUMB_H, bg=C.THUMB_BG, accent=C.ACCENT)
                self._img = ctk.CTkImage(light_image=img, dark_image=img, size=(THUMB_W, THUMB_H))
                self.thumb_lbl.configure(image=self._img)
                return
            except Exception:
                pass

        cached = get_cached_thumb(vid) if vid else None
        if cached:
            self._show(cached)
            return

        # local file → try to read a frame with ffmpeg-free approach: skip, use placeholder
        def work():
            path = ensure_thumb(vid, e.get("thumbnail")) if vid else None
            if path:
                self.view.app.post(self._show, path)

        self.view.app.submit_background(work)

    def _show(self, path):
        try:
            img = fit_thumb(path, THUMB_W, THUMB_H, bg=C.THUMB_BG, fg=C.TEXT_DIM)
            self._img = ctk.CTkImage(light_image=img, dark_image=img, size=(THUMB_W, THUMB_H))
            self.thumb_lbl.configure(image=self._img)
        except Exception:
            pass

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
            pass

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
            item["audio_format"] = "mp3"
            item["bitrate"] = "192"
            item["embed_thumb"] = True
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

        H.confirm_dialog(app, "Remove from Library?",
                         f"“{utils.truncate(self.entry.get('title') or '', 60)}” will be removed from your library. "
                         "Downloaded files on disk are not deleted.", do_remove, yes_text="Remove")


class LibraryView(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, fg_color=C.BG, corner_radius=0)
        self.app = app
        self._filter = "all"  # all | favorites | audio | video | ready
        self._query = ""
        self._cards: list[EntryCard] = []

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)

        # header
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=24, pady=(20, 4))
        head.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(head, text="Library", font=font(24, bold=True), text_color=C.TEXT).grid(row=0, column=0, sticky="w")
        self.count_lbl = H.muted(head, "")
        self.count_lbl.grid(row=0, column=1, sticky="w", padx=(12, 0), pady=(8, 0))

        # filter tabs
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

        # search entry
        self.search_entry = H.entry(self, placeholder="Filter your library…", height=36)
        self.search_entry.grid(row=2, column=0, sticky="ew", padx=24, pady=(8, 4))
        self.search_entry.bind("<KeyRelease>", self._on_query)

        # scroll grid
        self.scroll = ctk.CTkScrollableFrame(self, fg_color="transparent", corner_radius=0)
        self.scroll.grid(row=3, column=0, sticky="nsew", padx=12, pady=(0, 10))
        for c in range(COLS):
            self.scroll.grid_columnconfigure(c, weight=1)

        self._empty_lbl = None

    # ------------------------------------------------------------------
    def _set_filter(self, key):
        self._filter = key
        self.refresh()

    def _on_query(self, _e=None):
        self._query = (self.search_entry.get() or "").strip().lower()
        self.refresh()

    def _passes(self, e: dict) -> bool:
        f = self._filter
        if f == "favorites" and not e.get("favorite"):
            return False
        if f == "audio" and e.get("kind") != "audio":
            return False
        if f == "video" and e.get("kind") == "audio":
            return False
        if f == "ready" and not (e.get("filepath") and os.path.isfile(e["filepath"])):
            return False
        if self._query:
            hay = ((e.get("title") or "") + " " + (e.get("uploader") or "")).lower()
            if self._query not in hay:
                return False
        return True

    def refresh(self, keep_scroll=False):
        entries = list(reversed(self.app.store.entries()))  # newest first
        shown = [e for e in entries if self._passes(e)]

        self.count_lbl.configure(
            text=f"{len(shown)} of {len(entries)} items" if entries else "")

        for k, btn in self._tab_buttons.items():
            if k == self._filter:
                btn.configure(fg_color=C.CARD, text_color=C.ACCENT, font=font(13, bold=True))
            else:
                btn.configure(fg_color="transparent", text_color=C.TEXT_DIM, font=font(13))

        for w in self.scroll.winfo_children():
            try:
                w.destroy()
            except Exception:
                pass
        self._cards = []

        if not shown:
            self._empty_lbl = ctk.CTkFrame(self.scroll, fg_color="transparent")
            self._empty_lbl.grid(row=0, column=0, columnspan=COLS, pady=60)
            icon = "♥" if self._filter == "favorites" else "📚"
            ctk.CTkLabel(self._empty_lbl, text=icon, font=("Segoe UI", 40), text_color=C.TEXT_DIM).pack()
            txt = "Nothing here yet" if not entries else "No items match this filter"
            ctk.CTkLabel(self._empty_lbl, text=txt, font=font(15, bold=True), text_color=C.TEXT).pack(pady=(8, 2))
            if not entries:
                ctk.CTkLabel(self._empty_lbl,
                             text="Play or download something from Search — it will appear here automatically.",
                             font=font(13), text_color=C.TEXT_DIM).pack()
            return

        for i, e in enumerate(shown):
            card = EntryCard(self.scroll, self, e)
            card.grid(row=i // COLS, column=i % COLS, padx=8, pady=8, sticky="n")
            self._cards.append(card)

    def context_entries(self) -> list[dict]:
        return [c.entry for c in self._cards]

    def on_show(self):
        self.refresh()

    def apply_theme(self):
        self.configure(fg_color=C.BG)
        self.scroll.configure(fg_color="transparent")
        self.refresh()
