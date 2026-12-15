"""Bounded, validated thumbnail cache and local placeholder artwork."""
from __future__ import annotations

import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image, ImageDraw, ImageOps

from . import utils

_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) TubeDesk/1.1"}
_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_MAX_THUMB_BYTES = 4 * 1024 * 1024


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
                and (host == "ytimg.com" or host.endswith(".ytimg.com")))
    except ValueError:
        return False


def ensure_thumb(video_id: str, url: str | None = None) -> str | None:
    """Download a small YouTube thumbnail with a host allowlist and size cap."""
    if not _VIDEO_ID_RE.fullmatch(video_id or ""):
        return None
    path = thumb_path(video_id)
    if os.path.isfile(path) and os.path.getsize(path) > 500:
        return path
    source_url = url if url and _safe_thumbnail_url(url) else thumb_url(video_id)
    if not source_url:
        return None
    temporary = path + f".{os.getpid()}.part"
    try:
        import requests
        with requests.get(source_url, headers=_UA, timeout=(4, 8), stream=True) as response:
            if response.status_code != 200:
                return None
            length = response.headers.get("Content-Length")
            if length:
                try:
                    if int(length) > _MAX_THUMB_BYTES:
                        return None
                except ValueError:
                    pass
            total = 0
            with open(temporary, "wb") as output:
                for chunk in response.iter_content(chunk_size=64 * 1024):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > _MAX_THUMB_BYTES:
                        return None
                    output.write(chunk)
        if os.path.getsize(temporary) <= 500:
            return None
        with Image.open(temporary) as image:
            image.verify()
        os.replace(temporary, path)
        return path
    except Exception:
        return None
    finally:
        try:
            if os.path.exists(temporary):
                os.remove(temporary)
        except OSError:
            pass


def get_cached_thumb(video_id: str) -> str | None:
    if not _VIDEO_ID_RE.fullmatch(video_id or ""):
        return None
    path = thumb_path(video_id)
    return path if os.path.isfile(path) and os.path.getsize(path) > 500 else None


def placeholder(w: int, h: int, bg: str = "#242424", fg: str = "#8a8a8a") -> Image.Image:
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


def fit_thumb(path: str | None, w: int, h: int,
              bg: str = "#242424", fg: str = "#8a8a8a") -> Image.Image:
    """Load and cover-fit an image. Return a generated placeholder on failure."""
    if path:
        try:
            with Image.open(path) as source:
                image = source.convert("RGB")
            return ImageOps.fit(image, (w, h), Image.Resampling.LANCZOS)
        except Exception:
            pass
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
