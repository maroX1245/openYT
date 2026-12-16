"""Offline tests for URL classification, safe yt-dlp options, and result normalization."""
import pytest
import yt_dlp

from tubedesk import service

VIDEO_ID = "abcdefghijk"


@pytest.mark.parametrize(
    ("text", "kind", "expected"),
    [
        (f"https://www.youtube.com/watch?v={VIDEO_ID}", "video", f"https://www.youtube.com/watch?v={VIDEO_ID}"),
        (f"https://youtu.be/{VIDEO_ID}?t=5", "video", f"https://youtu.be/{VIDEO_ID}?t=5"),
        ("https://www.youtube.com/playlist?list=PL123", "playlist", "https://www.youtube.com/playlist?list=PL123"),
        ("https://www.youtube.com/watch?list=PL123", "playlist", "https://www.youtube.com/watch?list=PL123"),
        (f"https://www.youtube.com/watch?v={VIDEO_ID}&list=PL123", "video", f"https://www.youtube.com/watch?v={VIDEO_ID}&list=PL123"),
        ("https://www.youtube.com/@creator/videos", "playlist", "https://www.youtube.com/@creator/videos"),
    ],
)
def test_parse_youtube_urls(text, kind, expected):
    parsed = service.parse_input(text)
    assert parsed["type"] == kind
    assert parsed["url"] == expected


def test_search_query_is_not_treated_as_a_url():
    assert service.parse_input("lofi hip hop radio") == {"type": "search", "query": "lofi hip hop radio"}


@pytest.mark.parametrize(
    "url",
    [
        "https://youtube.com.evil.example/watch?v=abcdefghijk",
        "https://127.0.0.1/private",
        "file:///etc/passwd",
        "https://user:pass@youtube.com/watch?v=abcdefghijk",
        "https://youtube.com:8443/watch?v=abcdefghijk",
    ],
)
def test_parse_rejects_non_youtube_or_unsafe_addresses(url):
    with pytest.raises(service.ServiceError):
        service.parse_input(url)


def test_base_options_do_not_enable_file_urls_and_keep_auth_local():
    opts = service.base_opts({
        "cookies_browser": "chrome:Default",
        "cookies_file": "/private/cookies.txt",
        "player_client": "web,tv",
    })
    assert "enable_file_urls" not in opts
    assert opts["cookiesfrombrowser"] == ("chrome", "Default", None, None)
    assert opts["cookiefile"] == "/private/cookies.txt"
    assert opts["extractor_args"]["youtube"]["player_client"] == ["web", "tv"]


def test_search_uses_flat_yt_dlp_results_without_network(monkeypatch):
    service.clear_search_cache()
    calls = []

    class FakeYoutubeDL:
        def __init__(self, options):
            self.options = options
            calls.append(("init", dict(options)))

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def extract_info(self, url, download=False):
            calls.append(("extract", url, download))
            return {"entries": [{
                "id": VIDEO_ID, "title": "Fixture video", "channel": "Fixture channel",
                "duration": 42.9, "url": VIDEO_ID,
            }]}

    monkeypatch.setattr(service.yt_dlp, "YoutubeDL", FakeYoutubeDL)
    results = service.fetch(service.parse_input("fixture query"), {})

    assert results[0]["id"] == VIDEO_ID
    assert results[0]["url"] == f"https://www.youtube.com/watch?v={VIDEO_ID}"
    assert results[0]["title"] == "Fixture video"
    assert results[0]["duration"] == 42
    assert calls[-1] == ("extract", "ytsearch24:fixture query", False)
    assert calls[0][1]["extract_flat"] == "in_playlist"
    assert calls[0][1]["socket_timeout"] == 8
    assert calls[0][1]["retries"] == 1


def test_playlist_fetch_is_flat_and_limited(monkeypatch):
    captured = {}

    class FakeYoutubeDL:
        def __init__(self, options):
            captured.update(options)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def extract_info(self, _url, download=False):
            assert download is False
            return {"_type": "playlist", "entries": [
                {"id": VIDEO_ID, "title": "A"},
                {"id": "lmnopqrstuv", "title": "B"},
            ]}

    monkeypatch.setattr(service.yt_dlp, "YoutubeDL", FakeYoutubeDL)
    parsed = service.parse_input("https://www.youtube.com/playlist?list=PL123")
    results = service.fetch(parsed)
    assert len(results) == 2
    assert captured["extract_flat"] == "in_playlist"
    assert captured["playlistend"] == service.PLAYLIST_LIMIT
    assert "noplaylist" not in captured


def test_service_maps_auth_and_network_errors(monkeypatch):
    class FakeYoutubeDL:
        def __init__(self, _options):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def extract_info(self, *_args, **_kwargs):
            raise yt_dlp.utils.DownloadError("Sign in to confirm you are not a bot")

    monkeypatch.setattr(service.yt_dlp, "YoutubeDL", FakeYoutubeDL)
    with pytest.raises(service.ServiceError, match="requires sign-in"):
        service.fetch(service.parse_input("https://youtube.com/watch?v=abcdefghijk"))
