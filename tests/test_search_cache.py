"""Search-result cache TTL, privacy-keying, and mutation isolation."""
from tubedesk import service


def test_search_cache_uses_normalized_query_and_returns_isolated_copies(monkeypatch):
    service.clear_search_cache()
    calls = []

    class FakeYoutubeDL:
        def __init__(self, options):
            self.options = options

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def extract_info(self, url, download=False):
            calls.append(url)
            return {"entries": [{
                "id": "abcdefghijk", "title": "Original", "duration": 30,
            }]}

    monkeypatch.setattr(service.yt_dlp, "YoutubeDL", FakeYoutubeDL)
    first = service.fetch(service.parse_input("  Example   Search  "), {"player_client": "web"})
    first[0]["title"] = "mutated caller data"
    second = service.fetch(service.parse_input("example search"), {"player_client": "web"})

    assert len(calls) == 1
    assert second[0]["title"] == "Original"
    assert calls[0] == "ytsearch24:Example   Search"


def test_search_cache_ttl_and_settings_identity(monkeypatch):
    service.clear_search_cache()
    now = [100.0]
    monkeypatch.setattr(service.time, "monotonic", lambda: now[0])
    key = service._search_cache_key("same query", {"player_client": "web"})
    other_settings_key = service._search_cache_key("same query", {"player_client": "tv"})
    assert key != other_settings_key

    service._cache_search(key, [{"id": "abcdefghijk", "title": "Cached"}])
    assert service._get_cached_search(key) == [{"id": "abcdefghijk", "title": "Cached"}]
    assert service._get_cached_search(other_settings_key) is None
    now[0] += service.SEARCH_CACHE_SECONDS
    assert service._get_cached_search(key) is None
    service.clear_search_cache()
