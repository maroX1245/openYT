"""Bounded thumbnail cache with safe downloads and reusable resized images."""
from __future__ import annotations

import os
import re
import tempfile
import threading
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image, ImageDraw, ImageOps, UnidentifiedImageError

from . import utils

_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) TubeDesk/1.2"}
_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_MAX_THUMB_BYTES = 4 * 1024 * 1024
_MAX_THUMB_PIXELS = 64_000_000
_CACHE_LOCKS: dict[str, tuple[threading.Lock, int]] = {}
_CACHE_LOCKS_GUARD = threading.Lock()


def cache_dir() -> Path:
    directory = utils.app_data_dir() / "thumbnails"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def thumb_url(video_id: str) -> str:
    if not _VIDEO_ID_RE.fullmatch(video_id or ""):
        return ""
    return f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg"


def thumb_path(video_id: str) -> str:
    if not _VIDEO_ID_RE.fullmatch(video_id or ""):
        raise ValueError("Invalid YouTube video ID")
    return str(cache_dir() / f"{video_id}.jpg")


def _safe_thumbnail_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").lower().rstrip(".")
        return (parsed.scheme == "https" and not parsed.username and not parsed.password
                and parsed.port in (None, 443)
                and (host == "ytimg.com" or host.endswith(".ytimg.com")))
    except ValueError:
        return False


@contextmanager
def _video_cache_lock(video_id: str):
    with _CACHE_LOCKS_GUARD:
        lock, users = _CACHE_LOCKS.get(video_id, (threading.Lock(), 0))
        _CACHE_LOCKS[video_id] = (lock, users + 1)
    try:
        with lock:
            yield
    finally:
        with _CACHE_LOCKS_GUARD:
            current_lock, users = _CACHE_LOCKS.get(video_id, (lock, 1))
            if current_lock is lock:
                if users <= 1:
                    _CACHE_LOCKS.pop(video_id, None)
                else:
                    _CACHE_LOCKS[video_id] = (lock, users - 1)


def ensure_thumb(video_id: str, url: str | None = None) -> str | None:
    """Fetch one small image safely; duplicate cards share a per-ID download lock."""
    if not _VIDEO_ID_RE.fullmatch(video_id or ""):
        return None
    path = Path(thumb_path(video_id))
    with _video_cache_lock(video_id):
        try:
            if path.is_file() and path.stat().st_size > 500:
                return str(path)
        except OSError:
            pass
        source_url = url if url and _safe_thumbnail_url(url) else thumb_url(video_id)
        if not source_url:
            return None
        temporary: Path | None = None
        try:
            import requests

            fd, temp_name = tempfile.mkstemp(prefix=f".{video_id}.", suffix=".part", dir=path.parent)
            temporary = Path(temp_name)
            total = 0
            with requests.get(
                source_url, headers=_UA, timeout=(4, 8), stream=True, allow_redirects=False,
            ) as response:
                final_url = str(response.url or source_url)
                if not _safe_thumbnail_url(final_url) or response.status_code != 200:
                    return None
                content_type = str(response.headers.get("Content-Type") or "").lower()
                if content_type and not content_type.startswith("image/"):
                    return None
                length = response.headers.get("Content-Length")
                if length:
                    try:
                        if int(length) > _MAX_THUMB_BYTES:
                            return None
                    except ValueError:
                        pass
                with os.fdopen(fd, "wb") as output:
                    fd = -1
                    for chunk in response.iter_content(chunk_size=64 * 1024):
                        if not chunk:
                            continue
                        total += len(chunk)
                        if total > _MAX_THUMB_BYTES:
                            return None
                        output.write(chunk)
            if not temporary.is_file() or temporary.stat().st_size <= 500:
                return None
            with Image.open(temporary) as image:
                if image.width * image.height > _MAX_THUMB_PIXELS:
                    return None
                image.verify()
            os.replace(temporary, path)
            temporary = None
            return str(path)
        except (OSError, UnidentifiedImageError, ValueError):
            return None
        except Exception:
            return None
        finally:
            if "fd" in locals() and fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass


def get_cached_thumb(video_id: str) -> str | None:
    if not _VIDEO_ID_RE.fullmatch(video_id or ""):
        return None
    try:
        path = Path(thumb_path(video_id))
        return str(path) if path.is_file() and path.stat().st_size > 500 else None
    except OSError:
        return None


@lru_cache(maxsize=24)
def _placeholder_cached(w: int, h: int, bg: str, fg: str) -> Image.Image:
    image = Image.new("RGB", (w, h), bg)
    draw = ImageDraw.Draw(image)
    cx, cy = w / 2, h / 2
    radius = min(w, h) * 0.18
    draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius),
                 outline=fg, width=max(2, int(radius * 0.12)))
    triangle = radius * 0.5
    draw.polygon([(cx - triangle * 0.7, cy - triangle),
                  (cx - triangle * 0.7, cy + triangle),
                  (cx + triangle * 1.1, cy)], fill=fg)
    return image


def placeholder(w: int, h: int, bg: str = "#242424", fg: str = "#8a8a8a") -> Image.Image:
    return _placeholder_cached(int(w), int(h), str(bg), str(fg)).copy()


@lru_cache(maxsize=192)
def _fit_cached(path: str, modified_ns: int, file_size: int, w: int, h: int,
                bg: str, fg: str) -> Image.Image:
    del modified_ns, file_size  # part of the cache key; protects against replaced files
    try:
        with Image.open(path) as source:
            if source.width * source.height > _MAX_THUMB_PIXELS:
                return _placeholder_cached(w, h, bg, fg)
            source.load()
            image = source.convert("RGB")
        return ImageOps.fit(image, (w, h), method=Image.Resampling.LANCZOS)
    except (OSError, ValueError, UnidentifiedImageError):
        return _placeholder_cached(w, h, bg, fg)


def fit_thumb(path: str | None, w: int, h: int,
              bg: str = "#242424", fg: str = "#8a8a8a") -> Image.Image:
    """Return a cached resized copy; callers may hand it to CTkImage safely."""
    if not path:
        return placeholder(w, h, bg=bg, fg=fg)
    try:
        target = Path(path)
        stat = target.stat()
        if not target.is_file():
            return placeholder(w, h, bg=bg, fg=fg)
        image = _fit_cached(str(target), stat.st_mtime_ns, stat.st_size, int(w), int(h), str(bg), str(fg))
        return image.copy()
    except (OSError, ValueError):
        return placeholder(w, h, bg=bg, fg=fg)


def audio_art(w: int, h: int, bg: str = "#1a1a1a", accent: str = "#ff0033") -> Image.Image:
    """Simple generated artwork for audio files."""
    image = Image.new("RGB", (w, h), bg)
    draw = ImageDraw.Draw(image)
    cx, cy = w / 2, h / 2
    radius = min(w, h) * 0.22
    draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=accent)
    draw.ellipse((cx - radius * 0.35, cy - radius * 0.35,
                  cx + radius * 0.35, cy + radius * 0.35), fill=bg)
    return image
