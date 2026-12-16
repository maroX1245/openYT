"""Thumbnail download safety, duplicate-request locking, and image cache behavior."""
from __future__ import annotations

import io
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from PIL import Image

from tubedesk import thumbcache

VIDEO_ID = "abcdefghijk"


def _jpeg_fixture() -> bytes:
    image = Image.effect_noise((320, 180), 100).convert("RGB")
    output = io.BytesIO()
    image.save(output, format="JPEG", quality=85)
    return output.getvalue()


class FakeResponse:
    def __init__(self, payload, url=None, *, status=200, content_type="image/jpeg"):
        self.payload = payload
        self.url = url or thumbcache.thumb_url(VIDEO_ID)
        self.status_code = status
        self.headers = {"Content-Type": content_type, "Content-Length": str(len(payload))}

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def iter_content(self, chunk_size):
        for offset in range(0, len(self.payload), chunk_size):
            yield self.payload[offset:offset + chunk_size]


def test_thumbnail_download_is_shared_and_resized_images_are_cached(monkeypatch, tmp_path):
    monkeypatch.setenv("TUBEDESK_DATA_DIR", str(tmp_path / "user-data"))
    payload = _jpeg_fixture()
    calls = []
    calls_lock = threading.Lock()

    def fake_get(url, **kwargs):
        with calls_lock:
            calls.append((url, kwargs))
        time.sleep(0.03)
        return FakeResponse(payload, url)

    import requests
    monkeypatch.setattr(requests, "get", fake_get)
    with ThreadPoolExecutor(max_workers=4) as pool:
        paths = list(pool.map(lambda _index: thumbcache.ensure_thumb(VIDEO_ID), range(4)))

    assert len(set(paths)) == 1
    assert paths[0] is not None
    assert len(calls) == 1
    assert calls[0][1]["allow_redirects"] is False
    assert thumbcache.get_cached_thumb(VIDEO_ID) == paths[0]
    resized = thumbcache.fit_thumb(paths[0], 224, 126)
    assert resized.size == (224, 126)
    assert thumbcache._CACHE_LOCKS == {}


def test_thumbnail_rejects_untrusted_redirects_and_invalid_images(monkeypatch, tmp_path):
    monkeypatch.setenv("TUBEDESK_DATA_DIR", str(tmp_path / "user-data"))
    import requests

    payload = _jpeg_fixture()
    calls = []

    def fake_redirect(url, **kwargs):
        calls.append((url, kwargs))
        response = FakeResponse(b"", url, status=302)
        response.headers["Location"] = "http://127.0.0.1/private"
        return response

    monkeypatch.setattr(requests, "get", fake_redirect)
    assert thumbcache.ensure_thumb(VIDEO_ID) is None
    assert len(calls) == 1 and calls[0][1]["allow_redirects"] is False
    assert thumbcache.get_cached_thumb(VIDEO_ID) is None

    monkeypatch.setattr(
        requests, "get",
        lambda url, **_kwargs: FakeResponse(payload, "https://evil.example/not-a-thumbnail.jpg"),
    )
    assert thumbcache.ensure_thumb(VIDEO_ID) is None
    assert thumbcache.get_cached_thumb(VIDEO_ID) is None

    monkeypatch.setattr(
        requests, "get",
        lambda url, **_kwargs: FakeResponse(b"not an image" * 100, url),
    )
    assert thumbcache.ensure_thumb(VIDEO_ID) is None
    thumb_dir = tmp_path / "user-data" / "thumbnails"
    assert list(thumb_dir.glob("*.part")) == []
    assert not (thumb_dir / f"{VIDEO_ID}.jpg").exists()


def test_thumbnail_url_allowlist_and_video_id_validation():
    assert thumbcache.thumb_url(VIDEO_ID) == f"https://i.ytimg.com/vi/{VIDEO_ID}/mqdefault.jpg"
    assert thumbcache.thumb_url("../../etc/passwd") == ""
    assert not thumbcache._safe_thumbnail_url("http://i.ytimg.com/image.jpg")
    assert not thumbcache._safe_thumbnail_url("https://ytimg.com.evil.example/image.jpg")
    assert thumbcache._safe_thumbnail_url("https://i.ytimg.com/vi/example.jpg")
