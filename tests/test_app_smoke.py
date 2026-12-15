"""Tk startup/search/theme/shutdown smoke tests (run on graphical or Windows CI hosts)."""
import time

import pytest


tkinter = pytest.importorskip("tkinter", reason="Tk is not installed in this Python environment")

from tubedesk import app as app_module  # noqa: E402
from tubedesk import config as config_module  # noqa: E402
from tubedesk import search_view, service  # noqa: E402


def test_app_startup_mocked_search_theme_and_clean_shutdown(monkeypatch, tmp_path):
    monkeypatch.setenv("TUBEDESK_DATA_DIR", str(tmp_path / "user-data"))
    monkeypatch.setattr(app_module, "mpv_available", lambda: False)
    monkeypatch.setattr(search_view, "ensure_thumb", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(search_view, "get_cached_thumb", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(service, "fetch", lambda parsed, _cfg: [{
        "id": f"{index:011d}", "url": f"https://www.youtube.com/watch?v={index:011d}",
        "title": f"Mock result {index} for {parsed.get('query', 'video')}", "uploader": "Fixture",
        "duration": 30, "thumbnail": "",
    } for index in range(50)])

    try:
        app = app_module.TubeDeskApp()
    except tkinter.TclError as exc:
        pytest.skip(f"No graphical Tk display is available: {exc}")

    try:
        app.update_idletasks()
        assert app.title() == app_module.APP_TITLE

        search = app._views["search"]
        search.entry.insert(0, "mock query")
        search.do_search()
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and search._loading:
            app.update()
            time.sleep(0.01)
        app.update_idletasks()
        assert len(search._results) == 50
        assert search._results[0]["title"] == "Mock result 0 for mock query"
        assert len(search._rows) == search_view.RESULT_LIMIT_RENDER
        search._show_more()
        assert len(search._rows) == search_view.RESULT_LIMIT_RENDER * 2
        search._show_more()
        assert len(search._rows) == 50
        search._show_more()
        assert len(search._rows) == 50

        app.cfg["theme"] = "light"
        app.apply_theme()
        assert app_module.C.MODE == "light"
        assert app._current_view == "search"
        assert len(app._views["search"]._results) == 50
        assert len(app._views["search"]._rows) == 50

        entries = [
            {"id": "first", "video_id": "abcdefghijk", "url": "https://www.youtube.com/watch?v=abcdefghijk",
             "title": "First", "kind": "video"},
            {"id": "second", "video_id": "lmnopqrstuv", "url": "https://www.youtube.com/watch?v=lmnopqrstuv",
             "title": "Second", "kind": "video"},
        ]
        app._play_external = lambda _entry: None
        app.play_entry(entries[0], context=entries)
        app.play_relative(1)
        assert app._context_index == 1
        assert app._current_entry["id"] == "second"
        app.play_relative(-1)
        assert app._context_index == 0
        assert app._current_entry["id"] == "first"

        app.update_idletasks()
        app._on_close()
        assert app._closing is True
        saved = config_module.load_config()
        assert saved["theme"] == "light"
        assert "x" in saved["window"] and "y" in saved["window"]
    finally:
        try:
            if not getattr(app, "_closing", True):
                app._begin_shutdown()
        except Exception:
            pass
