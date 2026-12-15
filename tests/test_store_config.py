"""Local persistence and configuration-validation tests."""
from tubedesk import config, theme, utils
from tubedesk.store import Store


def test_store_persists_history_favorites_progress_and_queue(tmp_path):
    store = Store(tmp_path)
    entry = store.add_entry({
        "video_id": "abcdefghijk", "url": "https://www.youtube.com/watch?v=abcdefghijk",
        "title": "Local fixture", "kind": "video", "filepath": "fixture.mp4",
    })
    assert store.update_entry(entry["id"], favorite=True, watched_seconds=75)
    store.save_queue([{"id": "task-1", "url": "https://www.youtube.com/watch?v=abcdefghijk", "state": "queued"}])

    reopened = Store(tmp_path)
    saved = reopened.get_entry(entry["id"])
    assert saved["favorite"] is True
    assert saved["watched_seconds"] == 75
    assert reopened.load_queue()[0]["id"] == "task-1"
    assert reopened.remove_entry(entry["id"])["title"] == "Local fixture"
    assert reopened.entries() == []


def test_store_recovers_from_malformed_json_shapes(tmp_path):
    utils.write_json(tmp_path / "history.json", {"entries": "not a list"})
    utils.write_json(tmp_path / "queue.json", {"items": {"bad": "shape"}})
    store = Store(tmp_path)
    assert store.entries() == []
    assert store.load_queue() == []


def test_config_sanitizes_invalid_values_and_saves_to_user_data(monkeypatch, tmp_path):
    monkeypatch.setenv("TUBEDESK_DATA_DIR", str(tmp_path))
    utils.write_json(config.config_path(), {
        "theme": "ultraviolet", "accent": {"invalid": True},
        "max_concurrent": 99, "default_quality": "infinite", "volume": -30,
        "download_subtitles": "false", "window": {"w": -10, "h": 90000, "x": "bad"},
        "cookies_browser": "not-a-browser",
    })
    loaded = config.load_config()
    assert loaded["theme"] == "dark"
    assert loaded["accent"] == "Red"
    assert loaded["max_concurrent"] == 4
    assert loaded["default_quality"] == "1080p"
    assert loaded["volume"] == 0
    assert loaded["download_subtitles"] is False
    assert loaded["window"] == {"w": 640, "h": 4320, "x": None, "y": None}
    assert loaded["cookies_browser"] == ""
    assert config.save_config({**loaded, "theme": "light", "download_subtitles": True})
    assert config.load_config()["theme"] == "light"
    assert config.load_config()["download_subtitles"] is True


def test_theme_switches_palettes_and_accent():
    theme.apply("light", "Blue")
    assert theme.C.MODE == "light"
    assert theme.C.ACCENT == theme.ACCENTS["Blue"]
    assert theme.C.BG == theme.LIGHT["BG"]
    theme.apply("dark", "Red")
    assert theme.C.MODE == "dark"
    assert theme.C.BG == theme.DARK["BG"]
