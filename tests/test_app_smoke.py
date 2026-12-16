"""Tk startup/search/theme/shutdown smoke tests (run on graphical or Windows CI hosts)."""
import threading
import time

import pytest
from PIL import Image

tkinter = pytest.importorskip("tkinter", reason="Tk is not installed in this Python environment")

from tubedesk import app as app_module  # noqa: E402
from tubedesk import config as config_module  # noqa: E402
from tubedesk import library_view, search_view, service  # noqa: E402


def test_app_startup_mocked_search_theme_and_clean_shutdown(monkeypatch, tmp_path):
    monkeypatch.setenv("TUBEDESK_DATA_DIR", str(tmp_path / "user-data"))
    monkeypatch.setenv("TUBEDESK_DISABLE_AUTO_UPDATE_CHECK", "1")
    monkeypatch.setattr(app_module, "mpv_available", lambda: False)
    real_load_config = config_module.load_config

    def load_config_without_auto_updates():
        cfg = real_load_config()
        cfg["auto_check_updates"] = False
        return cfg

    monkeypatch.setattr(config_module, "load_config", load_config_without_auto_updates)
    monkeypatch.setattr(search_view, "ensure_thumb", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(search_view, "get_cached_thumb", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(search_view, "fit_thumb", lambda *_args, **_kwargs: Image.new("RGB", (1, 1)))
    monkeypatch.setattr(library_view, "fit_thumb", lambda *_args, **_kwargs: Image.new("RGB", (1, 1)))
    monkeypatch.setattr(service, "fetch", lambda parsed, _cfg: [{
        "id": f"{index:011d}", "url": f"https://www.youtube.com/watch?v={index:011d}",
        "title": f"Mock result {index} for {parsed.get('query', 'video')}", "uploader": "Fixture",
        "duration": 30, "thumbnail": "",
    } for index in range(50)])

    try:
        app = app_module.TubeDeskApp()
    except tkinter.TclError as exc:
        pytest.skip(f"No graphical Tk display is available: {exc}")

    background_job_names = {}
    release_shutdown_worker = threading.Event()
    original_submit_background = app.submit_background

    def track_background_submission(fn, *args):
        future = original_submit_background(fn, *args)
        if future is not None:
            background_job_names[id(future)] = getattr(fn, "__qualname__", repr(fn))
        return future

    app.submit_background = track_background_submission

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
        assert 0 < len(search._rows) <= search_view.RESULT_WINDOW_ROWS

        original_results = search._results
        duplicate = {
            "id": "abcdefghijk", "title": "Duplicate fixture", "url": "https://www.youtube.com/watch?v=abcdefghijk",
        }
        search._results = [duplicate, dict(duplicate)]
        search._save_all()
        saved_duplicates = [entry for entry in app.store.entries() if entry.get("video_id") == "abcdefghijk"]
        assert len(saved_duplicates) == 1
        app.store.remove_entry(saved_duplicates[0]["id"])
        search._on_results(search._search_generation, original_results,
                           {"type": "search", "query": "mock query"}, None)

        # A running yt-dlp call cannot always be interrupted mid-socket read, but
        # Cancel must invalidate it immediately and prevent stale rows from being
        # applied after the worker returns.
        entered = threading.Event()
        release = threading.Event()

        def delayed_fetch(parsed, _cfg):
            if parsed.get("query") == "cancel fixture":
                entered.set()
                release.wait(2)
                return [{"id": "old-result", "title": "Stale result"}]
            return [{"id": "new-result", "title": "Fresh result", "duration": 30}]

        monkeypatch.setattr(service, "fetch", delayed_fetch)
        search.entry.delete(0, "end")
        search.entry.insert(0, "cancel fixture")
        search.do_search()
        assert entered.wait(1), "background search did not start"
        search.cancel_search()
        release.set()
        assert search._loading is False
        search.entry.delete(0, "end")
        search.entry.insert(0, "fresh fixture")
        search.do_search()
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and search._loading:
            app.update()
            time.sleep(0.01)
        assert [item["id"] for item in search._results] == ["new-result"]
        app.update()
        assert [item["id"] for item in search._results] == ["new-result"]

        search_identity = id(search)
        result_row_count = len(search._rows)
        library = app._views["library"]
        library_fixture = [{
            "video_id": "", "url": "", "title": f"Library fixture {index}",
            "uploader": "Fixture", "kind": "video", "filepath": "",
        } for index in range(500)]
        app.store.add_entries(library_fixture)
        library.refresh()
        assert len(library._shown_entries) == 500
        assert len(library._cards) <= 20
        library_cards = len(library._cards)

        for mode in ("light", "dark", "light", "dark", "light"):
            app.cfg["theme"] = mode
            app.apply_theme()
            app.update_idletasks()
            assert app_module.C.MODE == mode
            assert app._current_view == "search"
            assert app._views["search"] is search
            assert id(app._views["search"]) == search_identity
            assert len(search._results) == 1
            assert search._results[0]["id"] == "new-result"
            assert len(search._rows) == result_row_count
            assert app._views["library"] is library
            assert len(library._shown_entries) == 500
            assert len(library._cards) == library_cards

        settings = app._views["settings"]
        assert "settings" in app._theme_deferred_recolors
        assert settings.quality_menu.cget("fg_color") != app_module.C.ENTRY
        app.show_view("settings")
        app.update_idletasks()
        assert "settings" not in app._theme_deferred_recolors
        assert settings.quality_menu.cget("fg_color") == app_module.C.ENTRY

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

        shutdown_worker_started = threading.Event()

        def wait_for_shutdown_release():
            shutdown_worker_started.set()
            release_shutdown_worker.wait()

        shutdown_future = app.submit_background(wait_for_shutdown_release)
        assert shutdown_future is not None
        assert shutdown_worker_started.wait(1), "shutdown probe did not start"
        app.update_idletasks()
        app._on_close()
        assert app._close_requested is True
        assert app._closing is False
        release_shutdown_worker.set()
        shutdown_deadline = time.monotonic() + 4
        while not app._closing and time.monotonic() < shutdown_deadline:
            app.update()
            time.sleep(0.01)
        pending_background_jobs = [
            {
                "name": background_job_names.get(id(future), "untracked"),
                "done": future.done(),
                "running": future.running(),
            }
            for future in tuple(app._background_pool._futures)
        ]
        assert app._closing is True, (
            "Shutdown remained pending: "
            f"background_tasks={app._background_pool.pending_count}, "
            f"pending_jobs={pending_background_jobs}, "
            f"active_downloads={app.manager.active_count()}, "
            f"close_requested={app._close_requested}, "
            f"search_enrichment_futures={len(search._enrich_futures)}"
        )
        saved = config_module.load_config()
        assert saved["theme"] == "light"
        assert "x" in saved["window"] and "y" in saved["window"]
    finally:
        release_shutdown_worker.set()
        try:
            if not getattr(app, "_closing", True):
                app._begin_shutdown()
        except Exception:
            pass
