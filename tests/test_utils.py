"""Small helper and local media fixture tests."""
from PIL import Image

from tubedesk import utils
from tubedesk import thumbcache
from tubedesk.workers import DaemonThreadPool


def test_video_id_extraction_for_watch_short_and_shorts_urls():
    video_id = "abcdefghijk"
    assert utils.extract_video_id(f"https://www.youtube.com/watch?v={video_id}") == video_id
    assert utils.extract_video_id(f"https://youtu.be/{video_id}") == video_id
    assert utils.extract_video_id(f"https://youtube.com/shorts/{video_id}") == video_id
    assert utils.extract_video_id("https://youtube.com/watch?v=short") is None


def test_formatting_and_filename_sanitization():
    assert utils.human_duration(3661) == "1:01:01"
    assert utils.human_duration(-4) == "0:00"
    assert utils.human_size(1024) == "1.0 KB"
    assert "/" not in utils.sanitize_filename("a/b:c*", fallback="video")


def test_thumb_cache_rejects_bad_ids_and_non_youtube_hosts(tmp_path, monkeypatch):
    monkeypatch.setenv("TUBEDESK_DATA_DIR", str(tmp_path))
    assert thumbcache.thumb_url("../bad") == ""
    assert thumbcache.ensure_thumb("../bad", "https://i.ytimg.com/vi/x.jpg") is None
    assert thumbcache._safe_thumbnail_url("https://i.ytimg.com/vi/abcdefghijk/default.jpg")
    assert not thumbcache._safe_thumbnail_url("https://127.0.0.1/private.jpg")
    assert not thumbcache._safe_thumbnail_url("http://i.ytimg.com/vi/abcdefghijk/default.jpg")


def test_placeholder_and_audio_art_are_local_images():
    placeholder = thumbcache.fit_thumb(None, 128, 72)
    art = thumbcache.audio_art(128, 72)
    assert isinstance(placeholder, Image.Image)
    assert placeholder.size == (128, 72)
    assert art.size == (128, 72)


def test_daemon_worker_pool_runs_jobs_without_creating_user_thread_state():
    pool = DaemonThreadPool(max_workers=1, max_queue=2, name="test-worker")
    finished = []
    event = __import__("threading").Event()
    try:
        assert pool.submit(lambda value: (finished.append(value), event.set()), "ok")
        assert event.wait(1)
        assert finished == ["ok"]
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
