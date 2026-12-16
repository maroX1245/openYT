"""Offline tests for yt-dlp options, queueing, pause/resume, retry, and cancellation."""
import threading
import time

import pytest
import yt_dlp

from tubedesk import downloader
from tubedesk.downloader import (
    STATE_CANCELED,
    STATE_DONE,
    STATE_ERROR,
    STATE_PAUSED,
    STATE_QUEUED,
    DownloadManager,
    DownloadTask,
    TaskCanceled,
)

VIDEO_ID = "abcdefghijk"
VIDEO_URL = f"https://www.youtube.com/watch?v={VIDEO_ID}"


def wait_until(predicate, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


def test_video_options_include_quality_subtitles_and_mp4_merge(tmp_path):
    task = DownloadTask({
        "url": VIDEO_URL, "kind": "video", "quality": "720p",
        "subtitles": True, "sub_lang": "ar",
    })
    options = task.build_opts({"download_dir": str(tmp_path)}, logger=object())
    assert options["format"] == downloader.VIDEO_FORMAT["720p"]
    assert options["merge_output_format"] == "mp4"
    assert options["writesubtitles"] is True
    assert options["writeautomaticsub"] is True
    assert options["subtitleslangs"] == ["ar", "ar.*"]
    subtitle_processor = next(pp for pp in options["postprocessors"]
                              if pp["key"] == "FFmpegSubtitlesConvertor")
    assert subtitle_processor["when"] == "post_process"
    assert options["noplaylist"] is True
    assert options["overwrites"] is False


def test_best_audio_does_not_request_a_nonexistent_best_codec(tmp_path):
    task = DownloadTask({"url": VIDEO_URL, "kind": "audio", "audio_format": "best"})
    options = task.build_opts({"download_dir": str(tmp_path)}, logger=object())
    assert options["format"] == "ba/b"
    assert all(pp["key"] != "FFmpegExtractAudio" for pp in options["postprocessors"])


def test_download_task_uses_final_existing_filepath(monkeypatch, tmp_path):
    final_path = tmp_path / "final.mp4"

    class FakeYoutubeDL:
        def __init__(self, options):
            self.options = options

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def extract_info(self, _url, download=False):
            assert download is True
            final_path.write_bytes(b"local fixture media")
            return {"id": VIDEO_ID, "filepath": str(final_path)}

        def prepare_filename(self, info):
            return info["filepath"]

    monkeypatch.setattr(downloader.yt_dlp, "YoutubeDL", FakeYoutubeDL)
    task = DownloadTask({"url": VIDEO_URL, "kind": "video"})
    assert task.run({"download_dir": str(tmp_path)}) is True
    assert task.state == STATE_DONE
    assert task.filepath == str(final_path)
    assert task.progress == 1.0


def test_download_task_rejects_non_youtube_urls_before_yt_dlp(monkeypatch, tmp_path):
    called = []

    class FakeYoutubeDL:
        def __init__(self, _options):
            called.append(True)

    monkeypatch.setattr(downloader.yt_dlp, "YoutubeDL", FakeYoutubeDL)
    task = DownloadTask({"url": "file:///etc/passwd"})
    assert task.run({"download_dir": str(tmp_path)}) is False
    assert task.state == STATE_ERROR
    assert "Unsupported link" in task.message
    assert called == []


def test_download_task_maps_private_video_error(monkeypatch, tmp_path):
    class FakeYoutubeDL:
        def __init__(self, _options):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def extract_info(self, *_args, **_kwargs):
            raise yt_dlp.utils.DownloadError("Private video")

    monkeypatch.setattr(downloader.yt_dlp, "YoutubeDL", FakeYoutubeDL)
    task = DownloadTask({"url": VIDEO_URL})
    assert task.run({"download_dir": str(tmp_path)}) is False
    assert task.state == STATE_ERROR
    assert task.message == "This video is private."


def test_manager_deduplicates_and_supports_pause_resume(monkeypatch):
    started = threading.Event()
    finish = threading.Event()
    finished = threading.Event()

    def controlled_run(task, _cfg):
        started.set()
        try:
            while not finish.is_set():
                task._check_cancel()
                task._wait_if_paused()
                finish.wait(0.01)
            task.state = STATE_DONE
            finished.set()
            return True
        except TaskCanceled:
            task.state = STATE_CANCELED
            finished.set()
            return False

    monkeypatch.setattr(DownloadTask, "run", controlled_run)
    manager = DownloadManager(max_workers=1)
    try:
        first = DownloadTask({"url": VIDEO_URL, "video_id": VIDEO_ID, "quality": "720p"})
        assert manager.add(first) is first
        duplicate = DownloadTask({"url": VIDEO_URL, "video_id": VIDEO_ID, "quality": "720p"})
        assert manager.add(duplicate) is first
        assert len(manager.queue()) == 1
        assert started.wait(1)

        assert manager.pause_task(first.id)
        assert first.state == STATE_PAUSED
        time.sleep(0.05)
        assert not finished.is_set()
        assert manager.resume_task(first.id)
        assert wait_until(lambda: first.state != STATE_PAUSED)
        finish.set()
        assert finished.wait(1)
        assert wait_until(lambda: manager.active_count() == 0)
        assert first.state == STATE_DONE
    finally:
        finish.set()
        manager.shutdown()


def test_manager_cancel_and_retry(monkeypatch):
    started = threading.Event()
    finish = threading.Event()
    attempts = []

    def cancelable_run(task, _cfg):
        attempts.append(1)
        started.set()
        try:
            while not finish.is_set():
                task._check_cancel()
                task._wait_if_paused()
                finish.wait(0.01)
            task.state = STATE_DONE
            return True
        except TaskCanceled:
            task.state = STATE_CANCELED
            return False

    monkeypatch.setattr(DownloadTask, "run", cancelable_run)
    manager = DownloadManager(max_workers=1)
    try:
        task = DownloadTask({"url": VIDEO_URL})
        manager.add(task)
        assert started.wait(1)
        assert manager.cancel(task.id) is True
        assert wait_until(lambda: task.state == STATE_CANCELED and manager.active_count() == 0)
        finish.set()
        assert manager.retry(task.id) is True
        assert wait_until(lambda: task.state == STATE_DONE and manager.active_count() == 0)
        assert len(attempts) == 2
    finally:
        finish.set()
        manager.shutdown()


def test_persisted_queue_resets_inflight_work_and_omits_playback_tasks():
    manager = DownloadManager(max_workers=1)
    try:
        task = DownloadTask({"url": VIDEO_URL, "state": "running", "progress": 0.4, "duration": 180.9})
        task.state = "running"
        playback = DownloadTask({"url": VIDEO_URL, "kind": "library"})
        playback._is_playback = True
        manager._queue.extend((task, playback))
        saved = manager.persisted_queue()
        assert len(saved) == 1
        assert saved[0]["state"] == STATE_QUEUED
        assert saved[0]["progress"] == pytest.approx(0.4)
        assert saved[0]["duration"] == 180
    finally:
        manager.shutdown()
