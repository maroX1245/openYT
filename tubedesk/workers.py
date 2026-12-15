"""Small daemon-backed worker helpers for cancellable, non-blocking UI work."""
from __future__ import annotations

import queue
import threading


class DaemonThreadPool:
    """A bounded-size daemon pool for short background UI jobs.

    Unlike ``ThreadPoolExecutor``, pending work cannot keep a desktop process
    alive after the root window closes. The queue itself is bounded so a large
    library refresh cannot create an unbounded backlog of thumbnail requests.
    """

    def __init__(self, max_workers: int = 4, max_queue: int = 128, name: str = "tubedesk-bg"):
        self._queue: queue.Queue = queue.Queue(maxsize=max(1, max_queue))
        self._shutdown = threading.Event()
        self._lock = threading.Lock()
        self._threads = []
        for index in range(max(1, max_workers)):
            thread = threading.Thread(target=self._worker, name=f"{name}-{index + 1}", daemon=True)
            thread.start()
            self._threads.append(thread)

    def submit(self, fn, *args, **kwargs) -> bool:
        if not callable(fn) or self._shutdown.is_set():
            return False
        try:
            self._queue.put_nowait((fn, args, kwargs))
            return True
        except queue.Full:
            return False

    def _worker(self):
        while True:
            try:
                job = self._queue.get(timeout=0.2)
            except queue.Empty:
                if self._shutdown.is_set():
                    return
                continue
            try:
                if job is None:
                    return
                fn, args, kwargs = job
                try:
                    fn(*args, **kwargs)
                except Exception:
                    pass
            finally:
                self._queue.task_done()

    def shutdown(self, wait: bool = False, cancel_futures: bool = False):
        with self._lock:
            self._shutdown.set()
            if cancel_futures:
                while True:
                    try:
                        self._queue.get_nowait()
                        self._queue.task_done()
                    except queue.Empty:
                        break
        if wait:
            for thread in self._threads:
                thread.join()


def run_async(fn, *args, on_done=None, on_error=None, **kwargs):
    """Run a one-off job in a daemon thread and call an optional callback."""
    def _runner():
        try:
            result = fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001
            if on_error:
                try:
                    on_error(exc)
                except Exception:
                    pass
            return
        if on_done:
            try:
                on_done(result)
            except Exception:
                pass

    thread = threading.Thread(target=_runner, daemon=True)
    thread.start()
    return thread


def on_ui(widget, fn, *args, **kwargs):
    """Schedule a Tk update on the UI thread (safe from worker threads)."""
    try:
        widget.after(0, lambda: fn(*args, **kwargs))
    except Exception:
        pass
