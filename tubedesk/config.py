"""Validated user configuration persisted in the per-user app-data directory."""
from __future__ import annotations

import copy

from . import utils

DEFAULTS = {
    "download_dir": utils.default_download_dir(),
    "max_concurrent": 2,
    "theme": "dark",
    "accent": "Red",
    "default_quality": "1080p",
    "subtitle_lang": "en",
    "download_subtitles": False,
    "autoplay_next": True,
    "volume": 80,
    "auto_start": True,
    "window": {"w": 1280, "h": 820, "x": None, "y": None},
    "first_run": True,
    "cookies_browser": "",
    "cookies_file": "",
    "player_client": "",
    "auto_check_updates": True,
}

_QUALITIES = {"best", "2160p", "1440p", "1080p", "720p", "480p", "360p", "240p", "144p"}
_ACCENTS = {"Red", "Crimson", "Orange", "Amber", "Green", "Blue", "Violet"}
_BROWSERS = {"", "chrome", "edge", "firefox", "brave", "opera", "vivaldi", "chromium"}


def _merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def config_path():
    return utils.app_data_dir() / "config.json"


def _int_in_range(value, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError, OverflowError):
        return default


def _validate(cfg: dict) -> dict:
    cfg["download_dir"] = str(cfg.get("download_dir") or utils.default_download_dir()).strip()
    cfg["max_concurrent"] = _int_in_range(cfg.get("max_concurrent"), 2, 1, 4)
    cfg["theme"] = "light" if str(cfg.get("theme", "dark")).lower() == "light" else "dark"
    if not isinstance(cfg.get("accent"), str) or cfg["accent"] not in _ACCENTS:
        cfg["accent"] = "Red"
    if not isinstance(cfg.get("default_quality"), str) or cfg["default_quality"] not in _QUALITIES:
        cfg["default_quality"] = "1080p"
    cfg["volume"] = _int_in_range(cfg.get("volume"), 80, 0, 100)
    for key in ("autoplay_next", "auto_start", "first_run", "download_subtitles", "auto_check_updates"):
        value = cfg.get(key, DEFAULTS[key])
        cfg[key] = value if isinstance(value, bool) else DEFAULTS[key]
    for key in ("cookies_browser", "cookies_file", "player_client", "subtitle_lang"):
        value = cfg.get(key, DEFAULTS[key])
        cfg[key] = str(value).strip()[:1024] if value is not None else DEFAULTS[key]
    # Preserve optional browser profile syntax (for example chrome:Default).
    browser = cfg["cookies_browser"].split(":", 1)[0].lower()
    if browser not in _BROWSERS:
        cfg["cookies_browser"] = ""
    if not cfg["subtitle_lang"]:
        cfg["subtitle_lang"] = "en"

    raw_window = cfg.get("window") if isinstance(cfg.get("window"), dict) else {}
    cfg["window"] = {
        "w": _int_in_range(raw_window.get("w"), 1280, 640, 7680),
        "h": _int_in_range(raw_window.get("h"), 820, 480, 4320),
        "x": _optional_int(raw_window.get("x")),
        "y": _optional_int(raw_window.get("y")),
    }
    return cfg


def _optional_int(value):
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def load_config() -> dict:
    raw = utils.read_json(config_path(), {})
    cfg = _merge(DEFAULTS, raw if isinstance(raw, dict) else {})
    return _validate(cfg)


def save_config(cfg: dict) -> bool:
    try:
        utils.write_json(config_path(), _validate(_merge(DEFAULTS, cfg if isinstance(cfg, dict) else {})))
        return True
    except Exception:
        return False
