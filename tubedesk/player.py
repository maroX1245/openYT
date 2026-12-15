"""Playback backend.

Uses mpv (via python-mpv) to render video into an embedded window handle.
Works with libmpv on Windows (bundled in releases) and on Linux/macOS if
libmpv is installed. If mpv is unavailable, the app falls back to playing
through the system default player / browser.
"""
from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

_mpv = None
_mpv_error = None
_dll_directory_handles = []
_registered_dll_directories = set()


def _retain_dll_directory(path: str):
    """Keep Windows AddDllDirectory handles alive for the full process lifetime."""
    if not hasattr(os, "add_dll_directory"):
        return
    directory = os.path.normcase(os.path.abspath(path))
    if directory in _registered_dll_directories:
        return
    try:
        handle = os.add_dll_directory(path)
        _dll_directory_handles.append(handle)
        _registered_dll_directories.add(directory)
    except (OSError, ValueError):
        pass


def _runtime_roots() -> list[Path]:
    """Locate the directory containing the bundled mpv runtime and its DLLs."""
    roots: list[Path] = []
    frozen = bool(getattr(sys, "frozen", False))
    exe_dir = Path(sys.executable).resolve().parent if frozen else None
    meipass = Path(getattr(sys, "_MEIPASS", "")) if getattr(sys, "_MEIPASS", None) else None
    source_root = Path(__file__).resolve().parent.parent

    for base in (meipass, exe_dir, source_root):
        if base is None:
            continue
        roots.extend((base / "mpv-runtime", base / "packaging" / "mpv-runtime"))
    # Also accept a standalone runtime folder for source distributions and older
    # onedir layouts, while keeping all lookup bounded to known app directories.
    roots.extend((source_root / "mpv", source_root / "libmpv"))
    unique = []
    seen = set()
    for root in roots:
        key = os.path.normcase(os.path.abspath(root))
        if key not in seen:
            seen.add(key)
            unique.append(root)
    return unique


def _load_mpv():
    global _mpv, _mpv_error
    if _mpv is not None or _mpv_error is not None:
        return
    # On Windows, register the directory containing mpv-2.dll and every sibling
    # runtime DLL before importing python-mpv. Python 3.8+ no longer searches the
    # process PATH for transitive DLL dependencies unless AddDllDirectory is used.
    if sys.platform == "win32":
        dll = libmpv_path()
        if dll:
            dll_dir = Path(dll).resolve().parent
            search_dirs = {dll_dir}
            for root in _runtime_roots():
                if root.is_dir():
                    for directory, _subdirs, files in os.walk(root):
                        if any(filename.lower().endswith(".dll") for filename in files):
                            search_dirs.add(Path(directory).resolve())
            ordered = sorted(search_dirs, key=lambda item: (item != dll_dir, str(item).casefold()))
            for directory in ordered:
                _retain_dll_directory(str(directory))
            os.environ["PATH"] = os.pathsep.join(map(str, ordered)) + os.pathsep + os.environ.get("PATH", "")
    try:
        import mpv  # type: ignore

        _mpv = mpv
    except Exception as exc:  # noqa: BLE001
        _mpv_error = str(exc)


def libmpv_path() -> str | None:
    """Find bundled libmpv in source, the runtime staging folder, or PyInstaller."""
    env = os.environ.get("MPV_DLL")
    candidates = [Path(env)] if env else []
    bases = [Path(__file__).resolve().parent.parent]
    if getattr(sys, "frozen", False):
        bases.append(Path(sys.executable).resolve().parent)
    if getattr(sys, "_MEIPASS", None):
        bases.append(Path(sys._MEIPASS))
    for base in bases:
        for name in ("mpv-2.dll", "libmpv-2.dll"):
            candidates.extend((base / name, base / "packaging" / name))
    for root in _runtime_roots():
        for name in ("mpv-2.dll", "libmpv-2.dll"):
            direct = root / name
            if direct.is_file():
                candidates.append(direct)
        if root.is_dir():
            candidates.extend(path for path in root.rglob("*")
                              if path.is_file() and path.name.lower() in {"mpv-2.dll", "libmpv-2.dll"})
    for candidate in candidates:
        try:
            if candidate.is_file():
                absolute = candidate.resolve()
                _retain_dll_directory(str(absolute.parent))
                return str(absolute)
        except OSError:
            continue
    return None


def mpv_available() -> bool:
    _load_mpv()
    return _mpv is not None


def mpv_status() -> str:
    _load_mpv()
    if _mpv is not None:
        return "libmpv ready"
    return f"libmpv not found ({_mpv_error or 'no module'})"


class PlayerBackend:
    """Thin wrapper around an mpv instance embedded in `wid` (a window id)."""

    def __init__(self):
        self._player = None
        self._lock = threading.RLock()
        self._listeners: dict[str, list] = {}
        self._playlist: list[dict] = []
        self._index = -1
        self._loaded_path = None
        self._start_at: float | None = None
        self.stop_monitor = threading.Event()

    # ------------------------------------------------------------------ events
    def on(self, event: str, cb):
        self._listeners.setdefault(event, []).append(cb)

    def _emit(self, event: str, *args):
        for cb in list(self._listeners.get(event, [])):
            try:
                cb(*args)
            except Exception:
                pass

    # ------------------------------------------------------------------ lifecycle
    def init(self, wid: int | None = None) -> bool:
        """Create the embedded mpv instance. Returns True on success."""
        _load_mpv()
        if _mpv is None:
            return False
        with self._lock:
            if self._player is not None:
                if wid:
                    try:
                        self._player.wid = int(wid)
                    except Exception:
                        pass
                return True
            kwargs = dict(
                vo="gpu-next,gpu",      # window-id embedding (works on Windows + X11/Wayland)
                keep_open="yes",
                idle="yes",
                osc="no",
                osd_level="0",
                input_default_bindings=False,
                input_vo_keyboard=False,
                hr_seek="yes",
                hwdec="auto-safe",
            )
            if sys.platform == "win32":
                kwargs["ao"] = "wasapi"
            try:
                self._player = _mpv.MPV(**kwargs)
            except Exception:  # noqa: BLE001
                # retry with minimal options
                try:
                    self._player = _mpv.MPV()
                except Exception:
                    self._player = None
                    return False
            if wid:
                try:
                    self._player.wid = int(wid)
                except Exception:
                    pass
            self._wire_events()
            return True

    def _wire_events(self):
        p = self._player
        if p is None:
            return

        @p.event_callback("end-file")
        def _on_end(event):
            try:
                reason = event.get("reason")
            except Exception:
                reason = None
            if reason in ("error", "eof"):
                self._emit("eof", reason)

        @p.event_callback("file-loaded")
        def _on_loaded(_event):
            target = self._start_at
            self._start_at = None
            if target is not None and target > 1:
                try:
                    p.command("seek", target, "absolute")
                except Exception:
                    pass
            self._emit("loaded")

        @p.property_observer("time-pos")
        def _on_time(_name, value):
            if value is not None:
                self._emit("time", value)

        @p.property_observer("duration")
        def _on_dur(_name, value):
            if value is not None:
                self._emit("duration", value)

        @p.property_observer("pause")
        def _on_pause(_name, value):
            if value is not None:
                self._emit("pause", bool(value))

    # ------------------------------------------------------------------ control
    def available(self) -> bool:
        return self._player is not None

    def stop(self):
        with self._lock:
            if self._player:
                try:
                    self._player.stop()
                except Exception:
                    pass

    def play(self, path: str, start: float = 0.0):
        with self._lock:
            if self._player is None:
                return
            try:
                self._loaded_path = path
                self._start_at = float(start) if start and start > 1 else None
                self._player.play(path)
            except Exception:
                self._start_at = None

    def _safe(self, fn):
        try:
            fn()
        except Exception:
            pass

    def toggle_pause(self):
        with self._lock:
            if self._player:
                try:
                    self._player.pause = not self._player.pause
                except Exception:
                    pass

    def set_pause(self, paused: bool):
        with self._lock:
            if self._player:
                try:
                    self._player.pause = bool(paused)
                except Exception:
                    pass

    def seek(self, seconds: float, absolute: bool = True):
        with self._lock:
            if self._player:
                try:
                    if absolute:
                        self._player.command("seek", float(seconds), "absolute")
                    else:
                        self._player.command("seek", float(seconds), "relative")
                except Exception:
                    pass

    def set_volume(self, pct: float):
        with self._lock:
            if self._player:
                try:
                    self._player.volume = float(max(0, min(130, pct)))
                except Exception:
                    pass

    def set_rate(self, rate: float):
        with self._lock:
            if self._player:
                try:
                    self._player.speed = float(rate)
                except Exception:
                    pass

    def set_mute(self, muted: bool):
        with self._lock:
            if self._player:
                try:
                    self._player.mute = bool(muted)
                except Exception:
                    pass

    def get_time(self) -> float:
        try:
            return float(self._player.time_pos or 0.0) if self._player else 0.0
        except Exception:
            return 0.0

    def get_duration(self) -> float:
        try:
            return float(self._player.duration or 0.0) if self._player else 0.0
        except Exception:
            return 0.0

    def is_paused(self) -> bool:
        try:
            return bool(self._player.pause) if self._player else True
        except Exception:
            return True

    def screenshot(self, path: str | None = None):
        with self._lock:
            if self._player:
                try:
                    self._player.command("screenshot-to-file", path or "screenshot.png", "video")
                except Exception:
                    pass

    def terminate(self):
        with self._lock:
            if self._player:
                try:
                    self._player.terminate()
                except Exception:
                    pass
                self._player = None
