"""Rotating local logs and diagnostics export privacy checks."""
from __future__ import annotations

import logging
import sys
import threading
import zipfile

from tubedesk import logging_setup


def test_diagnostic_export_contains_only_redacted_logs_and_summary(monkeypatch, tmp_path):
    monkeypatch.setenv("TUBEDESK_DATA_DIR", str(tmp_path / "private-data"))
    monkeypatch.setattr(logging_setup, "_CONFIGURED", False)
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    if hasattr(threading, "excepthook"):
        monkeypatch.setattr(threading, "excepthook", threading.excepthook)

    root = logging.getLogger()
    previous_handlers = list(root.handlers)
    previous_level = root.level
    added_handlers = []
    try:
        logging_setup.configure_logging()
        added_handlers = [handler for handler in root.handlers if handler not in previous_handlers]
        assert len(added_handlers) == 1
        handler = added_handlers[0]
        assert handler.maxBytes == logging_setup.MAX_LOG_BYTES
        assert handler.backupCount == logging_setup.BACKUP_COUNT

        logger = logging.getLogger("privacy-fixture")
        logger.error(
            "cookiefile=/private/profile/cookies.txt\n"
            "cookies_file=/private custom/profile cookies.txt\npassword=hunter2\n"
            "Cookie: sessionid=cookie-secret; auth=private-value\n"
            "Authorization: Bearer bearer-secret\n"
            "access_token=access-secret refresh_token=refresh-secret client_secret=client-secret\n"
            "url=https://private-user:private-pass@example.com/?token=query-secret"
        )
        (tmp_path / "private-data" / "downloaded-media.mp4").write_bytes(b"private media fixture")
        (tmp_path / "private-data" / "cookies.txt").write_text("private cookie fixture", encoding="utf-8")

        destination = tmp_path / "diagnostics.zip"
        logging_setup.export_diagnostic_report(destination, "1.2.0")
        with zipfile.ZipFile(destination) as archive:
            names = set(archive.namelist())
            assert "diagnostic-summary.txt" in names
            assert all(name.startswith("logs/") for name in names if name != "diagnostic-summary.txt")
            assert not any("mp4" in name or "cookies.txt" in name for name in names)
            contents = "\n".join(archive.read(name).decode("utf-8") for name in names)

        for secret in (
            "hunter2", "cookie-secret", "private-value", "bearer-secret",
            "access-secret", "refresh-secret", "client-secret",
            "private-user", "private-pass", "query-secret", "/private/profile/cookies.txt",
            "private custom", "profile cookies.txt",
        ):
            assert secret not in contents
        assert "<redacted>" in contents
        assert "no media, browser profiles, cookies, tokens" in contents
    finally:
        for handler in added_handlers:
            try:
                root.removeHandler(handler)
                handler.close()
            except OSError:
                logging.getLogger(__name__).warning("Could not close a test log handler", exc_info=True)
        root.setLevel(previous_level)
