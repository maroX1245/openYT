"""Bounded executor helpers for background work and Tk-thread handoff."""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor

logger = logging.getLogger(__name__)


class BoundedThreadPool:
    """A ``ThreadPoolExecutor`` with an explicit limit on queued plus running work.

    ``ThreadPoolExecutor`` normally accepts an unbounded queue. GUI callers should
    either coalesce work before submitting or handle ``None`` when this bounded
    pool is saturated. A finished future always releases its queue slot.
    """

    def __init__(self, max_workers: int = 4, max_queue: int = 64, name: str = "tubedesk-bg"):
        self.max_workers = max(1, int(max_workers))
        self.max_queue = max(0, int(max_queue))
        self._slots = threading.BoundedSemaphore(self.max_workers + self.max_queue)
        self._lock = threading.Lock()
        self._closed = False
        self._futures: set[Future] = set()
        self._executor = ThreadPoolExecutor(
            max_workers=self.max_workers,
            thread_name_prefix=name,
        )

    def submit(self, fn: Callable, *args, **kwargs) -> Future | None:
        """Submit a job, returning ``None`` instead of growing an unbounded queue."""
        if not callable(fn) or not self._slots.acquire(blocking=False):
            return None
        with self._lock:
            if self._closed:
                self._slots.release()
                return None
            try:
                future = self._executor.submit(fn, *args, **kwargs)
            except RuntimeError:
                self._slots.release()
                return None
            self._futures.add(future)
        future.add_done_callback(self._release_slot)
        return future

    def _release_slot(self, future: Future) -> None:
        with self._lock:
            self._futures.discard(future)
        self._slots.release()

    @property
    def pending_count(self) -> int:
        """Number of submitted jobs that have not finished yet."""
        with self._lock:
            return len(self._futures)

    def shutdown(self, wait: bool = False, cancel_futures: bool = True) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self._executor.shutdown(wait=wait, cancel_futures=cancel_futures)


def run_async(fn, *args, on_done=None, on_error=None, **kwargs) -> Future | None:
    """Run one bounded task; callbacks must marshal UI work through an app queue."""
    def runner():
        try:
            result = fn(*args, **kwargs)
        except Exception as exc:
            logger.exception("Background task failed")
            if on_error:
                on_error(exc)
            return None
        if on_done:
            on_done(result)
        return result

    return _shared_pool.submit(runner)


_shared_pool = BoundedThreadPool(max_workers=2, max_queue=8, name="tubedesk-async")


# Compatibility name retained for callers/tests from earlier TubeDesk versions.
DaemonThreadPool = BoundedThreadPool


def on_ui(post: Callable, fn: Callable, *args, **kwargs) -> None:
    """Queue a callback through the app's thread-safe ``post`` method.

    Do not call ``widget.after`` from worker threads: Tkinter itself is not
    thread-safe. The callback should be ``app.post`` or an equivalent queue API.
    """
    if not callable(post) or not callable(fn):
        return
    try:
        post(fn, *args, **kwargs)
    except Exception:
        logger.exception("Could not queue a callback for the Tk thread")
