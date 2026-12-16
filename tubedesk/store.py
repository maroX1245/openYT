"""Persistent library (history) and download-queue storage."""
from __future__ import annotations

import threading
import uuid
from pathlib import Path

from . import utils


def new_id() -> str:
    return uuid.uuid4().hex[:12]


class Store:
    def __init__(self, data_dir=None):
        self.dir = Path(data_dir) if data_dir else utils.app_data_dir()
        self.dir.mkdir(parents=True, exist_ok=True)
        self.history_path = self.dir / "history.json"
        self.queue_path = self.dir / "queue.json"
        self._lock = threading.RLock()
        hist = utils.read_json(self.history_path, {"entries": []})
        raw_entries = hist.get("entries", []) if isinstance(hist, dict) else []
        self._entries: list[dict] = [
            dict(entry) for entry in raw_entries
            if isinstance(entry, dict) and isinstance(entry.get("id"), str) and entry.get("id")
        ] if isinstance(raw_entries, list) else []
        q = utils.read_json(self.queue_path, {"items": []})
        raw_queue = q.get("items", []) if isinstance(q, dict) else []
        self._queue: list[dict] = [dict(item) for item in raw_queue if isinstance(item, dict)] \
            if isinstance(raw_queue, list) else []
        self._revision = 0

    # ---------------- history / library ----------------

    def _save(self):
        utils.write_json(self.history_path, {"entries": self._entries})

    def entries(self) -> list[dict]:
        with self._lock:
            return [dict(e) for e in self._entries]

    def get_entry(self, entry_id: str) -> dict | None:
        with self._lock:
            for e in self._entries:
                if e.get("id") == entry_id:
                    return dict(e)
        return None

    def add_entry(self, entry: dict) -> dict:
        entry = dict(entry)
        entry.setdefault("id", new_id())
        entry.setdefault("created_at", utils.now_iso())
        entry.setdefault("favorite", False)
        entry.setdefault("watched_seconds", 0)
        entry.setdefault("watched", False)
        with self._lock:
            self._entries.append(entry)
            self._revision += 1
            self._save()
        return entry

    def add_entries(self, entries: list[dict]) -> list[dict]:
        """Add a batch with one durable write rather than rewriting per item."""
        created = []
        timestamp = utils.now_iso()
        for raw in entries:
            if not isinstance(raw, dict):
                continue
            entry = dict(raw)
            entry.setdefault("id", new_id())
            entry.setdefault("created_at", timestamp)
            entry.setdefault("favorite", False)
            entry.setdefault("watched_seconds", 0)
            entry.setdefault("watched", False)
            created.append(entry)
        if not created:
            return []
        with self._lock:
            self._entries.extend(created)
            self._revision += 1
            self._save()
        return [dict(entry) for entry in created]

    @property
    def revision(self) -> int:
        with self._lock:
            return self._revision

    def update_entry(self, entry_id: str, **fields) -> bool:
        with self._lock:
            for e in self._entries:
                if e.get("id") == entry_id:
                    e.update(fields)
                    self._revision += 1
                    self._save()
                    return True
        return False

    def remove_entry(self, entry_id: str) -> dict | None:
        with self._lock:
            for i, e in enumerate(self._entries):
                if e.get("id") == entry_id:
                    removed = self._entries.pop(i)
                    self._revision += 1
                    self._save()
                    return removed
        return None

    def clear_history(self):
        with self._lock:
            self._entries = []
            self._revision += 1
            self._save()

    # ---------------- queue persistence ----------------

    def save_queue(self, items: list[dict]):
        safe_items = [dict(item) for item in items if isinstance(item, dict)]
        with self._lock:
            self._queue = safe_items
            utils.write_json(self.queue_path, {"items": self._queue})

    def load_queue(self) -> list[dict]:
        with self._lock:
            return [dict(item) for item in self._queue]
