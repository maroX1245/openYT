"""Bounded worker-pool and coalesced completion invariants."""
import time
from threading import Event

from tubedesk.workers import BoundedThreadPool


def test_pool_bounds_running_plus_queued_work_and_releases_slots():
    pool = BoundedThreadPool(max_workers=1, max_queue=1, name="test-pool")
    entered = Event()
    release = Event()

    def blocked():
        entered.set()
        assert release.wait(2)
        return "finished"

    try:
        first = pool.submit(blocked)
        assert first is not None
        assert entered.wait(1)
        second = pool.submit(lambda: "queued")
        assert second is not None
        assert pool.submit(lambda: "overflow") is None
        assert pool.pending_count == 2
        release.set()
        assert first.result(timeout=2) == "finished"
        assert second.result(timeout=2) == "queued"
        deadline = time.monotonic() + 1
        while pool.pending_count and time.monotonic() < deadline:
            time.sleep(0.001)
        assert pool.pending_count == 0
        reused = pool.submit(lambda: "reused")
        assert reused is not None and reused.result(timeout=2) == "reused"
    finally:
        release.set()
        pool.shutdown(wait=True)


def test_shutdown_cancels_queued_futures_and_rejects_new_work():
    pool = BoundedThreadPool(max_workers=1, max_queue=2, name="test-shutdown")
    entered = Event()
    release = Event()

    def blocked():
        entered.set()
        release.wait(2)

    first = pool.submit(blocked)
    assert first is not None and entered.wait(1)
    queued = pool.submit(lambda: None)
    assert queued is not None
    pool.shutdown(wait=False, cancel_futures=True)
    assert queued.cancelled()
    assert pool.submit(lambda: None) is None
    release.set()
    first.result(timeout=2)
