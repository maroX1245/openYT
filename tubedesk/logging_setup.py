"""Rotating local diagnostics and privacy-conscious report export."""
from __future__ import annotations

import logging
import logging.handlers
import os
import platform
import re
import sys
import threading
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from . import utils

LOG_NAME = "tubedesk.log"
MAX_LOG_BYTES = 1_000_000
BACKUP_COUNT = 4
_MAX_DIAGNOSTIC_LOG_BYTES = 2_000_000
_CONFIG_LOCK = threading.Lock()
_CONFIGURED = False

_COOKIE_SETTING_RE = re.compile(
    r"(?im)\b(cookie(?:s)?(?:[_ -]?(?:file|jar))?|cookies?[-_ ]from[-_ ]browser)"
    r"(\s*[:=]\s*)[^\r\n]*"
)
_SECRET_RE = re.compile(
    r"(?i)\b([A-Za-z0-9_-]*(?:cookie|authorization|token|password|passwd|secret|api[_-]?key|jwt|signature)"
    r"[A-Za-z0-9_-]*)(\s*[:=]\s*)(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)"
)
_QUERY_SECRET_RE = re.compile(
    r"(?i)([?&][^=&#\s]*(?:token|sig|signature|jwt|key|auth|cookie|password|secret|credential)[^=&#\s]*=)[^&#\s]+"
)
_COOKIE_HEADER_RE = re.compile(r"(?im)\b(?:cookie|set-cookie)\s*:\s*[^\r\n]+")
_AUTH_HEADER_RE = re.compile(r"(?im)\bauthorization\s*:\s*[^\r\n]+")
_BEARER_RE = re.compile(r"(?i)\b(?:bearer|basic)\s+[A-Za-z0-9._~+/=-]+")
_URL_CREDENTIAL_RE = re.compile(r"(?i)(https?://)[^/\s:@]+:[^/\s@]+@")


def log_directory() -> Path:
    path = utils.app_data_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def configure_logging() -> Path:
    """Install one rotating UTF-8 file handler and global Python exception hooks."""
    global _CONFIGURED
    with _CONFIG_LOCK:
        directory = log_directory()
        root = logging.getLogger()
        if not _CONFIGURED:
            handler = logging.handlers.RotatingFileHandler(
                directory / LOG_NAME,
                maxBytes=MAX_LOG_BYTES,
                backupCount=BACKUP_COUNT,
                encoding="utf-8",
                delay=True,
            )
            handler.setFormatter(logging.Formatter(
                "%(asctime)s %(levelname)s [%(threadName)s] %(name)s: %(message)s"
            ))
            root.addHandler(handler)
            root.setLevel(min(root.level or logging.INFO, logging.INFO))

            previous_sys_hook = sys.excepthook

            def handle_uncaught(exc_type, exc, tb):
                if issubclass(exc_type, KeyboardInterrupt):
                    previous_sys_hook(exc_type, exc, tb)
                    return
                logging.getLogger("tubedesk.crash").critical(
                    "Uncaught main-thread exception", exc_info=(exc_type, exc, tb)
                )

            sys.excepthook = handle_uncaught

            if hasattr(threading, "excepthook"):
                def handle_thread_exception(args):
                    logging.getLogger("tubedesk.crash").critical(
                        "Uncaught exception in thread %s", args.thread.name if args.thread else "unknown",
                        exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
                    )
                threading.excepthook = handle_thread_exception

            previous_unraisable = getattr(sys, "unraisablehook", None)
            if previous_unraisable is not None:
                def handle_unraisable(args):
                    logging.getLogger("tubedesk.crash").error(
                        "Unraisable exception in %r", args.object,
                        exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
                    )
                sys.unraisablehook = handle_unraisable
            _CONFIGURED = True
        return directory


def _redact(text: str) -> str:
    text = _COOKIE_SETTING_RE.sub(r"\1\2<redacted>", text)
    text = _COOKIE_HEADER_RE.sub("Cookie: <redacted>", text)
    text = _AUTH_HEADER_RE.sub("Authorization: <redacted>", text)
    text = _BEARER_RE.sub("<redacted>", text)
    text = _URL_CREDENTIAL_RE.sub(r"\1<redacted>@", text)
    text = _SECRET_RE.sub(lambda match: f"{match.group(1)}{match.group(2)}<redacted>", text)
    text = _QUERY_SECRET_RE.sub(r"\1<redacted>", text)
    try:
        home = str(Path.home())
        if home and len(home) > 2:
            text = text.replace(home, "<USER_HOME>")
        app_data = str(utils.app_data_dir())
        if app_data and len(app_data) > 2:
            text = text.replace(app_data, "<APP_DATA>")
    except OSError:
        pass
    return text


def export_diagnostic_report(destination: str | os.PathLike, app_version: str) -> Path:
    """Write a small ZIP with runtime details and redacted rotating logs only."""
    target = Path(destination).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    directory = configure_logging()
    summary = "\n".join((
        "TubeDesk diagnostic report",
        f"Created (UTC): {datetime.now(UTC).isoformat(timespec='seconds')}",
        f"Application version: {app_version}",
        f"Operating system: {platform.platform()}",
        f"Architecture: {platform.machine() or 'unknown'}",
        f"Python/runtime version: {platform.python_version()} ({Path(sys.executable).name})",
        "Included data: rotating application logs only; no media, browser profiles, cookies, tokens, or environment variables.",
        "",
    ))
    temporary = target.with_suffix(target.suffix + ".tmp")
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("diagnostic-summary.txt", _redact(summary))
            log_paths = sorted(directory.glob(f"{LOG_NAME}*"), key=lambda path: path.stat().st_mtime, reverse=True)
            total = 0
            for index, path in enumerate(log_paths):
                try:
                    raw = path.read_bytes()
                except OSError:
                    continue
                if total >= _MAX_DIAGNOSTIC_LOG_BYTES:
                    break
                remaining = _MAX_DIAGNOSTIC_LOG_BYTES - total
                raw = raw[-remaining:]
                total += len(raw)
                name = "logs/" + (path.name if index == 0 else f"{index}-{path.name}")
                archive.writestr(name, _redact(raw.decode("utf-8", errors="replace")))
        os.replace(temporary, target)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            logging.getLogger(__name__).exception("Could not remove diagnostic report temp file")
    return target
