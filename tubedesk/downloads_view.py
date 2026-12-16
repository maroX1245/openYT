"""Downloads view: live download queue with progress, speed/ETA, controls."""
from __future__ import annotations

import os

import customtkinter as ctk

from . import ui as H
from . import utils
from .downloader import (
    STATE_CANCELED,
    STATE_CANCELING,
    STATE_DONE,
    STATE_ERROR,
    STATE_PAUSED,
    STATE_QUEUED,
    STATE_RUNNING,
)
from .theme import C, font


class DownloadRow(ctk.CTkFrame):
    def __init__(self, master, view: "DownloadsView", task):
        super().__init__(master, fg_color=C.CARD, corner_radius=12, border_width=1, border_color=C.STROKE)
        self.view = view
        self.task = task
        self.grid_columnconfigure(1, weight=1)

        kind_icon = "♪" if task.kind == "audio" else "▶"
        self.icon_lbl = ctk.CTkLabel(self, text=kind_icon, font=font(20, bold=True), text_color=C.ACCENT,
                                     width=36, height=36, fg_color=C.THUMB_BG, corner_radius=8)
        self.icon_lbl.grid(row=0, column=0, rowspan=2, padx=(12, 10), pady=10)

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.grid(row=0, column=1, sticky="ew", pady=(10, 0))
        top.grid_columnconfigure(0, weight=1)

        self.title_lbl = ctk.CTkLabel(top, text=utils.truncate(task.title, 74), font=font(13, bold=True),
                                      text_color=C.TEXT, anchor="w")
        self.title_lbl.grid(row=0, column=0, sticky="w")

        self.state_lbl = ctk.CTkLabel(top, text="", font=font(11, bold=True), text_color=C.TEXT_DIM, anchor="e")
        self.state_lbl.grid(row=0, column=1, sticky="e", padx=(8, 12))

        self.progress = ctk.CTkProgressBar(self, height=7, corner_radius=4, fg_color=C.TRACK,
                                           progress_color=C.ACCENT)
        self.progress.set(0)
        self.progress.grid(row=1, column=1, sticky="ew", pady=(8, 0))

        bottom = ctk.CTkFrame(self, fg_color="transparent")
        bottom.grid(row=2, column=1, sticky="ew", pady=(4, 8))
        bottom.grid_columnconfigure(0, weight=1)

        self.info_lbl = ctk.CTkLabel(bottom, text="", font=font(11), text_color=C.TEXT_DIM, anchor="w")
        self.info_lbl.grid(row=0, column=0, sticky="w")

        self.btns = ctk.CTkFrame(bottom, fg_color="transparent")
        self.btns.grid(row=0, column=1, sticky="e", padx=(0, 6))
        self._btn_widgets = {}
        self._build_buttons()

        self.update_row()

    # ------------------------------------------------------------------
    def _build_buttons(self):
        for w in self.btns.winfo_children():
            w.destroy()
        st = self.task.state
        def mk(text, cmd, kind="subtle", width=64):
            return H.button(self.btns, text, cmd, kind=kind, width=width, height=28, font_size=11)
        if st == STATE_RUNNING:
            mk("Pause", self._pause).pack(side="left", padx=2)
            mk("Cancel", self._cancel).pack(side="left", padx=2)
        elif st == STATE_QUEUED:
            mk("Pause", self._pause).pack(side="left", padx=2)
            mk("Cancel", self._cancel).pack(side="left", padx=2)
        elif st == STATE_PAUSED:
            mk("Resume", self._resume, kind="primary", width=66).pack(side="left", padx=2)
            mk("Cancel", self._cancel).pack(side="left", padx=2)
        elif st == STATE_CANCELING:
            mk("Canceling…", self._noop, kind="ghost", width=84).pack(side="left", padx=2)
        elif st == STATE_ERROR or st == STATE_CANCELED:
            mk("Retry", self._retry, kind="primary", width=64).pack(side="left", padx=2)
            mk("Remove", self._remove).pack(side="left", padx=2)
        elif st == STATE_DONE:
            if self.task.filepath and os.path.isfile(self.task.filepath):
                mk("Open folder", lambda: utils.open_in_explorer(self.task.filepath, select_file=True)).pack(side="left", padx=2)
                mk("Play", self._play, kind="primary", width=58).pack(side="left", padx=2)
            mk("Remove", self._remove).pack(side="left", padx=2)

    def _noop(self):
        pass

    def _cancel(self):
        self.view.app.manager.cancel(self.task.id)
        self.update_row()

    def _pause(self):
        self.view.app.manager.pause_task(self.task.id)
        self.update_row()

    def _resume(self):
        self.view.app.manager.resume_task(self.task.id)
        self.update_row()

    def _retry(self):
        self.view.app.manager.retry(self.task.id)

    def _remove(self):
        self.view.app.manager.remove(self.task.id)

    def _play(self):
        entries = self.view.app.store.entries()
        entry = next((e for e in entries if e.get("filepath") == self.task.filepath), None)
        wanted_kind = "audio" if self.task.kind == "audio" else "video"
        if entry is None:
            entry = next((e for e in entries if e.get("kind", "video") == wanted_kind
                          and ((self.task.video_id and e.get("video_id") == self.task.video_id)
                               or (self.task.url and e.get("url") == self.task.url))), None)
        if entry is None:
            entry = self.view.app.store.add_entry({
                "video_id": self.task.video_id, "url": self.task.url, "title": self.task.title,
                "uploader": self.task.uploader, "thumbnail": self.task.thumbnail,
                "duration": self.task.duration,
                "kind": "audio" if self.task.kind == "audio" else "video",
                "filepath": self.task.filepath,
            })
        self.view.app.play_entry(entry, context=[entry])

    # ------------------------------------------------------------------
    def update_row(self):
        """Refresh dynamic labels without rebuilding buttons."""
        t = self.task
        st = t.state
        colors = {
            STATE_QUEUED: C.TEXT_DIM, STATE_RUNNING: C.ACCENT, STATE_PAUSED: C.WARN,
            STATE_DONE: C.OK, STATE_ERROR: C.DANGER, STATE_CANCELED: C.TEXT_DIM,
            STATE_CANCELING: C.WARN,
        }
        names = {STATE_QUEUED: "QUEUED", STATE_RUNNING: "DOWNLOADING", STATE_PAUSED: "PAUSED",
                 STATE_DONE: "DONE", STATE_ERROR: "ERROR", STATE_CANCELED: "CANCELED",
                 STATE_CANCELING: "CANCELING"}
        try:
            self.state_lbl.configure(text=names.get(st, st.upper()), text_color=colors.get(st, C.TEXT_DIM))
            self.progress.set(max(0.0, min(1.0, t.progress)))
            if st == STATE_RUNNING:
                pct = int(t.progress * 100)
                bits = [f"{pct}%"]
                if t.speed:
                    bits.append(f"{utils.human_size(t.speed)}/s")
                if t.eta:
                    bits.append(f"ETA {utils.human_duration(t.eta)}")
                if t.message:
                    bits.append(t.message)
                self.info_lbl.configure(text="  ·  ".join(bits), text_color=C.TEXT_DIM)
            elif st == STATE_DONE:
                size = ""
                try:
                    if t.filepath and os.path.isfile(t.filepath):
                        size = utils.human_size(os.path.getsize(t.filepath))
                except Exception:
                    pass
                self.info_lbl.configure(text=f"Saved  ·  {size}" if size else "Saved", text_color=C.OK)
            elif st == STATE_ERROR:
                self.info_lbl.configure(text=f"⚠ {t.message}", text_color=C.DANGER)
            elif st == STATE_CANCELED:
                self.info_lbl.configure(text="Canceled", text_color=C.TEXT_DIM)
            elif st == STATE_PAUSED:
                self.info_lbl.configure(text="Paused — resume to continue", text_color=C.WARN)
            elif st == STATE_CANCELING:
                self.info_lbl.configure(text="Stopping…", text_color=C.WARN)
            elif st == STATE_QUEUED:
                self.info_lbl.configure(text="Waiting in queue…", text_color=C.TEXT_DIM)
        except Exception:
            pass
        # rebuild buttons if the state changed
        key = st
        if getattr(self, "_btn_state", None) != key:
            self._btn_state = key
            try:
                self._build_buttons()
            except Exception:
                pass


class DownloadsView(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, fg_color=C.BG, corner_radius=0)
        self.app = app
        self._rows: dict[str, DownloadRow] = {}

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)

        # header
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=24, pady=(20, 4))
        head.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(head, text="Downloads", font=font(24, bold=True), text_color=C.TEXT).grid(row=0, column=0, sticky="w")
        self.summary = H.muted(head, "")
        self.summary.grid(row=0, column=1, sticky="w", padx=(12, 0), pady=(8, 0))

        # toolbar
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=1, column=0, sticky="ew", padx=24, pady=(10, 4))
        self.btn_pause = H.button(bar, "⏸  Pause all", self._toggle_pause, kind="ghost", width=112, height=32)
        self.btn_pause.pack(side="left", padx=(0, 6))
        H.button(bar, "✕  Cancel all", self._cancel_all, kind="ghost", width=106, height=32).pack(side="left", padx=(0, 6))
        H.button(bar, "🧹  Clear finished", self._clear_finished, kind="ghost", width=126, height=32).pack(side="left", padx=(0, 6))
        H.button(bar, "📂  Open folder", self._open_folder, kind="ghost", width=118, height=32).pack(side="left")

        # legend / empty state
        self.empty = ctk.CTkFrame(self, fg_color="transparent")
        self.empty.grid(row=2, column=0, pady=(30, 0))

        # list
        self.scroll = ctk.CTkScrollableFrame(self, fg_color="transparent", corner_radius=0)
        self.scroll.grid(row=3, column=0, sticky="nsew", padx=12, pady=(0, 10))
        self.scroll.grid_columnconfigure(0, weight=1)

        self._first_build = True

    # ------------------------------------------------------------------
    def _toggle_pause(self):
        m = self.app.manager
        if m.is_paused():
            m.resume()
            self.btn_pause.configure(text="⏸  Pause all")
            self.app.toast.show("Downloads resumed", kind="info")
        else:
            m.pause()
            self.btn_pause.configure(text="▶  Resume all")
            self.app.toast.show("Downloads paused — transfers stop at the next chunk", kind="info")

    def _cancel_all(self):
        self.app.manager.cancel_all()

    def _clear_finished(self):
        self.app.manager.clear_finished()
        self.rebuild()

    def _open_folder(self):
        folder = self.app.cfg.get("download_dir") or utils.default_download_dir()
        utils.ensure_dir(folder)
        utils.open_in_explorer(folder)

    # ------------------------------------------------------------------
    def rebuild(self):
        tasks = self.app.manager.queue()
        # remove rows for tasks that no longer exist
        alive = {t.id for t in tasks}
        for tid in list(self._rows.keys()):
            if tid not in alive:
                try:
                    self._rows[tid].destroy()
                except Exception:
                    pass
                self._rows.pop(tid, None)

        if not tasks:
            self._show_empty(True)
            self.summary.configure(text="")
            return
        self._show_empty(False)

        # add new rows in order
        for idx, t in enumerate(tasks):
            row = self._rows.get(t.id)
            if row is None:
                row = DownloadRow(self.scroll, self, t)
                self._rows[t.id] = row
            row.grid(row=idx, column=0, sticky="ew", padx=12, pady=4)

        done = sum(1 for t in tasks if t.state == STATE_DONE)
        errs = sum(1 for t in tasks if t.state == STATE_ERROR)
        act = sum(1 for t in tasks if t.state in (STATE_RUNNING, STATE_CANCELING))
        paused = sum(1 for t in tasks if t.state == STATE_PAUSED)
        qd = sum(1 for t in tasks if t.state == STATE_QUEUED)
        bits = [f"{len(tasks)} total"]
        if act:
            bits.append(f"{act} downloading")
        if paused:
            bits.append(f"{paused} paused")
        if qd:
            bits.append(f"{qd} queued")
        if done:
            bits.append(f"{done} done")
        if errs:
            bits.append(f"{errs} failed")
        self.summary.configure(text="  ·  ".join(bits))

    def _show_empty(self, show: bool):
        if show and not self.empty.winfo_children():
            ctk.CTkLabel(self.empty, text="⬇", font=("Segoe UI", 40), text_color=C.TEXT_DIM).pack()
            ctk.CTkLabel(self.empty, text="No downloads yet", font=font(15, bold=True),
                         text_color=C.TEXT).pack(pady=(8, 2))
            ctk.CTkLabel(self.empty, text="Use ⬇ MP4 or ♪ MP3 on any search result — the queue lives here.",
                         font=font(13), text_color=C.TEXT_DIM).pack()
        try:
            if show:
                self.empty.grid()
            else:
                self.empty.grid_remove()
            if show:
                self.scroll.grid_remove()
            else:
                self.scroll.grid()
        except Exception:
            pass

    def update_row(self, task_id: str):
        row = self._rows.get(task_id)
        if row is not None:
            row.update_row()

    def on_show(self):
        self.rebuild()

    def apply_theme(self):
        """Recolor the existing queue in place without rebuilding rows or empty-state widgets."""
        self.configure(fg_color=C.BG)
        self.scroll.configure(fg_color="transparent")
