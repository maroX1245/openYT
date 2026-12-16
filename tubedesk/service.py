"""YouTube metadata service built on yt-dlp (search, video info, playlists)."""
from __future__ import annotations

import copy
import hashlib
import logging
import threading
import time
from collections import OrderedDict
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import yt_dlp
from yt_dlp.utils import DownloadError, ExtractorError, UnsupportedError

from . import utils

logger = logging.getLogger(__name__)
SEARCH_LIMIT = 24
PLAYLIST_LIMIT = 200
SEARCH_CACHE_SECONDS = 300
SEARCH_CACHE_MAX_ITEMS = 48
_SEARCH_CACHE: OrderedDict[str, tuple[float, list[dict]]] = OrderedDict()
_SEARCH_CACHE_LOCK = threading.Lock()
ALLOWED_YOUTUBE_HOSTS = {
    "youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com",
    "youtu.be", "www.youtu.be", "youtube-nocookie.com", "www.youtube-nocookie.com",
}


class ServiceError(Exception):
    """User-friendly error raised by the service layer."""


def base_opts(cfg: dict | None = None) -> dict:
    """Common yt-dlp options (optional local cookies, timeouts, quiet output)."""
    cfg = cfg or {}
    opts: dict = {
        "quiet": True,
        "no_warnings": True,
        "nocolor": True,
        "noplaylist": True,
        "socket_timeout": 20,
        "retries": 3,
        "extractor_retries": 2,
    }
    cookies = str(cfg.get("cookies_browser") or "").strip()
    if cookies:
        # e.g. "chrome", "firefox", "edge", "brave", "chrome:Default"
        parts = cookies.split(":", 1)
        profile = parts[1] if len(parts) > 1 and parts[1] else None
        opts["cookiesfrombrowser"] = (parts[0].lower().strip(), profile, None, None)
    cookie_file = str(cfg.get("cookies_file") or "").strip()
    if cookie_file:
        opts["cookiefile"] = cookie_file
    client = str(cfg.get("player_client") or "").strip()
    if client:
        opts["extractor_args"] = {
            "youtube": {"player_client": [c.strip() for c in client.split(",") if c.strip()]}
        }

    # The Windows portable build keeps FFmpeg next to the app executable or in
    # PyInstaller's _internal directory. Point yt-dlp directly at that copy.
    ffmpeg = utils.bundled_file("ffmpeg.exe")
    if ffmpeg:
        opts["ffmpeg_location"] = ffmpeg
    return opts


def _search_cache_key(query: str, cfg: dict | None = None) -> str:
    cfg = cfg or {}
    cookie_path = str(cfg.get("cookies_file") or "")
    cookie_signature = ""
    if cookie_path:
        try:
            stat = Path(cookie_path).stat()
            cookie_signature = f"{stat.st_mtime_ns}:{stat.st_size}"
        except OSError:
            cookie_signature = "missing"
    identity = "\0".join((
        " ".join(str(query).casefold().split()),
        str(cfg.get("cookies_browser") or ""),
        str(cfg.get("player_client") or ""),
        cookie_path,
        cookie_signature,
    ))
    return hashlib.sha256(identity.encode("utf-8", errors="replace")).hexdigest()


def _get_cached_search(key: str, now: float | None = None) -> list[dict] | None:
    timestamp = time.monotonic() if now is None else now
    with _SEARCH_CACHE_LOCK:
        cached = _SEARCH_CACHE.get(key)
        if cached is None:
            return None
        created, items = cached
        if timestamp - created >= SEARCH_CACHE_SECONDS:
            _SEARCH_CACHE.pop(key, None)
            return None
        _SEARCH_CACHE.move_to_end(key)
        return copy.deepcopy(items)


def _cache_search(key: str, items: list[dict]) -> None:
    with _SEARCH_CACHE_LOCK:
        _SEARCH_CACHE[key] = (time.monotonic(), copy.deepcopy(items))
        _SEARCH_CACHE.move_to_end(key)
        while len(_SEARCH_CACHE) > SEARCH_CACHE_MAX_ITEMS:
            _SEARCH_CACHE.popitem(last=False)


def clear_search_cache() -> None:
    with _SEARCH_CACHE_LOCK:
        _SEARCH_CACHE.clear()


def _canonical_youtube_url(url: str) -> str:
    """Validate a URL before yt-dlp sees it; this app intentionally accepts YouTube only."""
    try:
        parsed = urlsplit((url or "").strip())
        host = (parsed.hostname or "").lower().rstrip(".")
        port = parsed.port
    except ValueError as exc:
        raise ServiceError("That link is not a valid YouTube URL.") from exc
    if parsed.scheme.lower() not in ("http", "https") or host not in ALLOWED_YOUTUBE_HOSTS:
        raise ServiceError("Unsupported link. Paste a YouTube video, playlist, or channel URL.")
    if parsed.username or parsed.password or port not in (None, 80, 443):
        raise ServiceError("That YouTube link contains unsupported address information.")
    # Always use TLS and remove fragments so links do not carry browser-only state.
    return urlunsplit(("https", host, parsed.path or "/", parsed.query, ""))


def _friendly(exc: Exception) -> str:
    msg = str(exc)
    low = msg.lower()
    if isinstance(exc, (DownloadError, ExtractorError, UnsupportedError)):
        if "confirm you" in low or "not a bot" in low or "sign in" in low or "login required" in low:
            return "YouTube requires sign-in for this video. Configure your own browser cookies in Settings, or try another video."
        if "private" in low:
            return "This video is private."
        if "members-only" in low or "join this channel" in low:
            return "This video is members-only."
        if "age" in low and ("restrict" in low or "confirm" in low):
            return "This video is age-restricted; YouTube may require sign-in."
        if "geo" in low and "restrict" in low:
            return "This video is not available in your region."
        if "removed" in low:
            return "This video was removed by the uploader."
        if "unavailable" in low or "video is not available" in low:
            return "This video is unavailable. It may have been removed or restricted."
        if "unsupported url" in low:
            return "Unsupported URL — paste a YouTube video, playlist, or channel link."
        if "no formats found" in low or "requested format is not available" in low:
            return "No supported formats are available for this video. Try another quality or video."
        if "429" in low or "too many requests" in low:
            return "YouTube is rate-limiting requests. Wait a little and try again."
        if "403" in low:
            return "YouTube denied this request. The video may require sign-in or may not be available."
        if "timed out" in low or "timeout" in low:
            return "Network timeout. Check your internet connection and try again."
        if "name or service not known" in low or "getaddrinfo" in low or "connection" in low:
            return "Network error. Check your internet connection and try again."
    return utils.clean_error(msg)


def _duration(info: dict) -> int | None:
    value = info.get("duration")
    if isinstance(value, (int, float)):
        try:
            return max(0, int(value))
        except (ValueError, OverflowError):
            return None
    return None


def _normalize(info: dict | None, flat: bool = False) -> dict:
    info = info if isinstance(info, dict) else {}
    video_id = str(info.get("id") or "")
    url = str(info.get("webpage_url") or info.get("url") or "")
    if not url.startswith(("http://", "https://")):
        url = f"https://www.youtube.com/watch?v={video_id}" if video_id else ""
    else:
        try:
            url = _canonical_youtube_url(url)
        except ServiceError:
            url = f"https://www.youtube.com/watch?v={video_id}" if video_id else ""
    description = info.get("description")
    if not isinstance(description, str):
        description = ""
    return {
        "id": video_id,
        "url": url,
        "title": str(info.get("title") or "Untitled"),
        "uploader": str(info.get("uploader") or info.get("channel") or info.get("uploader_id") or ""),
        "duration": _duration(info),
        "view_count": info.get("view_count"),
        "publish_date": info.get("upload_date") or info.get("release_date") or "",
        "thumbnail": str(info.get("thumbnail") or image_url(video_id)),
        "description": description[:600],
        "is_live": bool(info.get("is_live")),
        "webpage_url": url,
    }


def image_url(video_id: str) -> str:
    return f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg" if video_id else ""


def parse_input(text: str) -> dict:
    """Classify a search query or validate a pasted YouTube video/playlist/channel URL."""
    text = (text or "").strip()
    urls = utils.extract_urls(text)
    if urls:
        url = _canonical_youtube_url(urls[0])
        return {"type": "playlist" if utils.is_playlist_url(url) else "video", "url": url, "urls": [url]}
    if "://" in text:
        raise ServiceError("Unsupported link. Paste a YouTube video, playlist, or channel URL.")
    return {"type": "search", "query": text}


def fetch(parsed: dict, cfg: dict | None = None) -> list[dict]:
    """Resolve a validated search, video, playlist, or channel into normalized items."""
    kind = parsed.get("type")
    opts = base_opts(cfg)
    try:
        if kind == "search":
            query = str(parsed.get("query") or "").strip()
            if not query:
                return []
            cache_key = _search_cache_key(query, cfg)
            cached = _get_cached_search(cache_key)
            if cached is not None:
                return cached
            sopts = dict(opts)
            sopts["extract_flat"] = "in_playlist"
            sopts["socket_timeout"] = 8
            sopts["retries"] = 1
            sopts["extractor_retries"] = 1
            with yt_dlp.YoutubeDL(sopts) as ydl:
                info = ydl.extract_info(f"ytsearch{SEARCH_LIMIT}:{query}", download=False)
            entries = (info or {}).get("entries") or []
            results = [_normalize(entry, flat=True) for entry in entries if entry]
            _cache_search(cache_key, results)
            return copy.deepcopy(results)

        if kind not in ("video", "playlist"):
            raise ServiceError("Choose a YouTube search, video, playlist, or channel link.")
        # Metadata calls are not downloads. Use a bounded timeout and one retry
        # so a stale duration enrichment cannot occupy a worker indefinitely.
        opts["socket_timeout"] = 12
        opts["retries"] = 1
        opts["extractor_retries"] = 1
        url = _canonical_youtube_url(str(parsed.get("url") or ""))
        if kind == "playlist":
            popts = dict(opts)
            popts.pop("noplaylist", None)
            popts["extract_flat"] = "in_playlist"
            popts["playlistend"] = PLAYLIST_LIMIT
            with yt_dlp.YoutubeDL(popts) as ydl:
                info = ydl.extract_info(url, download=False)
            info = info if isinstance(info, dict) else {}
            if info.get("_type") in ("playlist", "multi_video") or info.get("entries") is not None:
                entries = info.get("entries") or []
                results = [_normalize(entry, flat=True) for entry in entries if entry and entry.get("id")]
                if not results:
                    raise ServiceError("The playlist is empty or not accessible.")
                return results
            return [_normalize(info)]

        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
        info = info if isinstance(info, dict) else {}
        if info.get("_type") in ("playlist", "multi_video"):
            entries = [entry for entry in (info.get("entries") or []) if entry]
            return [_normalize(entry, flat=True) for entry in entries[:PLAYLIST_LIMIT]]
        return [_normalize(info)]
    except ServiceError:
        raise
    except Exception as exc:
        raise ServiceError(_friendly(exc)) from exc


def fetch_video_info(url: str, cfg: dict | None = None) -> dict:
    """Fetch fresh metadata for one YouTube video."""
    item = _canonical_youtube_url(url)
    items = fetch({"type": "video", "url": item}, cfg)
    if not items:
        raise ServiceError("No video found at this URL.")
    return items[0]
