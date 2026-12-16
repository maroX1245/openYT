"""Shared helpers for TubeDesk."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path

APP_NAME = "TubeDesk"
APP_VERSION = "1.2.0"
APP_USER_MODEL_ID = "TubeDesk.Desktop"
REPO_URL = "https://github.com/maroX1245/openYT"

# ----------------------------------------------------------------------------
# Paths
# ----------------------------------------------------------------------------

def is_frozen() -> bool:
    return getattr(sys, "frozen", False)


def resource_path(rel: str) -> str:
    """Return a bundled resource path (source, PyInstaller onedir, or onefile)."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return os.path.join(base, rel)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, rel)


def bundled_file(name: str) -> str | None:
    """Find a bundled runtime executable/DLL in source or PyInstaller layouts."""
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / name)
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.extend((exe_dir / name, exe_dir / "_internal" / name))
    source_root = Path(__file__).resolve().parent.parent
    candidates.extend((source_root / name, source_root / "packaging" / name))
    for candidate in candidates:
        try:
            if candidate.is_file():
                return str(candidate.resolve())
        except OSError:
            continue
    return None


def configure_windows_app() -> None:
    """Set Windows DPI awareness and a stable taskbar identity before Tk starts."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        try:
            # PROCESS_PER_MONITOR_DPI_AWARE (2); fall back on older Windows 10 builds.
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
        except Exception:
            pass
    except Exception:
        pass


def app_data_dir() -> Path:
    env = os.environ.get("TUBEDESK_DATA_DIR")
    if env:
        p = Path(env)
    elif sys.platform == "win32":
        p = Path(os.environ.get("APPDATA") or Path.home()) / APP_NAME
    elif sys.platform == "darwin":
        p = Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        p = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")) / "tubedesk"
    p.mkdir(parents=True, exist_ok=True)
    return p


def default_download_dir() -> str:
    return str(Path.home() / "Downloads" / "TubeDesk")


# ----------------------------------------------------------------------------
# JSON persistence (atomic)
# ----------------------------------------------------------------------------

_json_locks: dict = {}
_json_locks_guard = threading.Lock()


def _lock_for(path) -> threading.RLock:
    key = str(path)
    with _json_locks_guard:
        if key not in _json_locks:
            _json_locks[key] = threading.RLock()
        return _json_locks[key]


def read_json(path, default):
    p = Path(path)
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def write_json(path, data):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    lock = _lock_for(p)
    with lock:
        tmp = p.with_suffix(p.suffix + f".tmp{os.getpid()}")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, p)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ----------------------------------------------------------------------------
# Formatting
# ----------------------------------------------------------------------------

def human_size(n) -> str:
    if n is None:
        return ""
    try:
        n = float(n)
    except (TypeError, ValueError):
        return ""
    if n < 0:
        n = 0
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(n)} B"
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def human_duration(seconds) -> str:
    try:
        seconds = int(float(seconds))
    except (TypeError, ValueError):
        return ""
    if seconds < 0:
        seconds = 0
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def parse_timestamp(text: str) -> int:
    """Parse '90', '1:30' or '1:02:03' into seconds."""
    try:
        parts = [int(p) for p in str(text).strip().split(":")]
    except ValueError:
        return 0
    parts = parts[:3]
    seconds = 0
    for p in parts:
        seconds = seconds * 60 + p
    return seconds


def truncate(text: str, n: int) -> str:
    text = text or ""
    return text if len(text) <= n else text[: max(0, n - 1)].rstrip() + "…"


def clean_error(msg: str, limit: int = 220) -> str:
    msg = re.sub(r"\x1b\[[0-9;]*m", "", str(msg or ""))
    msg = msg.replace("ERROR: ", "").strip()
    # trim multi-line yt-dlp noise down to the first meaningful line
    lines = [line.strip() for line in msg.splitlines() if line.strip()]
    msg = lines[0] if lines else "Unknown error"
    return truncate(msg, limit)


# ----------------------------------------------------------------------------
# URLs
# ----------------------------------------------------------------------------

_URL_RE = re.compile(r"https?://[^\s\"'<>]+", re.I)
_TOKEN_SPLIT = re.compile(r"[\s,;]+")


def looks_like_url(token: str) -> bool:
    t = token.lower()
    return t.startswith("http://") or t.startswith("https://") or t.startswith("www.") \
        or "youtube.com/" in t or "youtu.be/" in t


def normalize_url(token: str) -> str | None:
    t = token.strip().strip("<>\"'")
    if not t:
        return None
    if t.lower().startswith(("http://", "https://")):
        return t
    if looks_like_url(t):
        return "https://" + t
    return None


def extract_urls(text: str) -> list[str]:
    """Extract every URL-ish token from free text (one per line, commas, spaces)."""
    out, seen = [], set()
    for m in _URL_RE.finditer(text or ""):
        u = m.group(0).rstrip(".,);")
        if u not in seen:
            seen.add(u)
            out.append(u)
    if out:
        return out
    for tok in _TOKEN_SPLIT.split(text or ""):
        u = normalize_url(tok)
        if u and u not in seen:
            seen.add(u)
            out.append(u)
    return out


def is_playlist_url(url: str) -> bool:
    """Return whether a YouTube URL points to a playlist or channel page."""
    from urllib.parse import parse_qs, urlsplit

    try:
        parsed = urlsplit(url or "")
        path = parsed.path.lower()
        query = parse_qs(parsed.query)
    except ValueError:
        return False
    if (path == "/playlist" or path.startswith("/@") or "/channel/" in path
            or path.startswith("/c/") or path.startswith("/user/")):
        return True
    # A watch URL with both v= and list= is normally an individual video opened
    # from a playlist. Treat list-only links as playlist URLs.
    return bool(query.get("list")) and not bool(query.get("v"))


_VID_RE = re.compile(r"(?:v=|/videos?/|embed/|shorts/|live/|youtu\.be/)([A-Za-z0-9_-]{11})")


def extract_video_id(url: str) -> str | None:
    m = _VID_RE.search(url or "")
    return m.group(1) if m else None


# ----------------------------------------------------------------------------
# Files / OS integration
# ----------------------------------------------------------------------------

_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def sanitize_filename(name: str, fallback: str = "video") -> str:
    name = _ILLEGAL.sub(" ", name or "").strip().strip(".")
    name = re.sub(r"\s+", " ", name)
    if not name:
        name = fallback
    return name[:150]


def ensure_dir(path: str | os.PathLike) -> str:
    target = Path(path).expanduser()
    target.mkdir(parents=True, exist_ok=True)
    return str(target)


def open_in_explorer(path: str, select_file: bool = False):
    """Open a folder in the OS file manager (and optionally select a file)."""
    path = str(path)
    try:
        if sys.platform == "win32":
            if select_file and os.path.isfile(path):
                subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
            else:
                os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R" if select_file else "", path] if select_file else ["open", path])
        else:
            target = os.path.dirname(path) if select_file and os.path.isfile(path) else path
            subprocess.Popen(["xdg-open", target])
        return True
    except Exception:
        return False
