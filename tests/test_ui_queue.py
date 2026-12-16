"""Thread-safe UI callback queue tests that do not require a live display."""
import queue
import threading
from unittest.mock import Mock

import pytest

pytest.importorskip("tkinter", reason="Tk is not installed in this Python environment")

from tubedesk.app import TubeDeskApp


def test_app_post_coalesces_stale_updates_and_preserves_kwargs():
    app = TubeDeskApp.__new__(TubeDeskApp)
    app._closing = False
    app._close_requested = False
    app._ui_queue = queue.Queue()
    app._ui_lock = threading.Lock()
    app._ui_coalesced = {}
    calls = []

    app.post(calls.append, "old", _coalesce="progress:one")
    app.post(calls.append, "latest", _coalesce="progress:one")
    app.post(lambda value, *, suffix: calls.append(value + suffix), "kw", suffix="args")

    assert app._ui_queue.qsize() == 2
    kind, key = app._ui_queue.get_nowait()
    assert (kind, key) == ("coalesced", "progress:one")
    fn, args, kwargs = app._ui_coalesced.pop(key)
    fn(*args, **kwargs)
    kind, fn, args, kwargs = app._ui_queue.get_nowait()
    assert kind == "call"
    fn(*args, **kwargs)
    assert calls == ["latest", "kwargs"]


def test_pump_does_not_schedule_tk_work_after_a_callback_requests_shutdown():
    app = TubeDeskApp.__new__(TubeDeskApp)
    app._closing = False
    app._close_requested = False
    app._ui_queue = queue.Queue()
    app._ui_lock = threading.Lock()
    app._ui_coalesced = {}
    app.after = Mock()

    def request_shutdown():
        app._close_requested = True

    app._ui_queue.put(("call", request_shutdown, (), {}))
    app._pump()

    app.after.assert_not_called()
