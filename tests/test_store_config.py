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


def test_store_add_entries_persists_once_and_advances_revision(tmp_path, monkeypatch):
    store = Store(tmp_path)
    save_calls = []
    original_save = store._save

    def count_save():
        save_calls.append(True)
        original_save()

    monkeypatch.setattr(store, "_save", count_save)
    added = store.add_entries([{"video_id": f"{index:011d}", "title": f"Item {index}"}
                               for index in range(150)])
    assert len(added) == 150
    assert len(store.entries()) == 150
    assert store.revision == 1
    assert save_calls == [True]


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


def test_theme_recolors_widget_tree_without_replacing_widgets():
    class FakeWidget:
        def __init__(self, **options):
            self.options = dict(options)
            self.children = []

        def configure(self, **options):
            self.options.update(options)

        def cget(self, option):
            return self.options[option]

        def winfo_children(self):
            return self.children

    theme.apply("dark", "Red")
    old = theme.snapshot()
    root = FakeWidget(fg_color=theme.C.BG)
    child = FakeWidget(
        fg_color=theme.C.CARD, text_color=theme.C.TEXT,
        hover_color=theme.C.CARD_HOVER,
    )
    accent = FakeWidget(text_color=theme.C.ACCENT)
    root.children.extend((child, accent))
    identities = (id(root), id(child), id(accent))

    theme.apply("light", "Blue")
    stats = {}
    changed = theme.recolor_widget_tree(root, old, theme.snapshot(), stats=stats)

    assert changed >= 5
    assert stats["widgets_visited"] == 3
    assert stats["color_cget_calls"] == 3 * len(theme._COLOR_OPTIONS)
    assert stats["configure_calls"] >= 2
    assert stats["widget_classes"]["FakeWidget"]["widgets_visited"] == 3
    assert stats["cget_seconds"] >= 0
    assert stats["configure_seconds"] >= 0
    assert child.options["fg_color"] == theme.C.CARD
    assert child.options["text_color"] == theme.C.TEXT
    assert child.options["hover_color"] == theme.C.CARD_HOVER
    assert accent.options["text_color"] == theme.C.ACCENT
    assert identities == (id(root), id(child), id(accent))
    theme.apply("dark", "Red")


def test_theme_skips_hidden_subtrees_until_they_are_shown():
    class FakeWidget:
        def __init__(self, **options):
            self.options = dict(options)
            self.children = []

        def configure(self, **options):
            self.options.update(options)

        def cget(self, option):
            return self.options[option]

        def winfo_children(self):
            return self.children

    theme.apply("dark", "Red")
    old = theme.snapshot()
    root = FakeWidget(fg_color=theme.C.BG)
    hidden = FakeWidget(fg_color=theme.C.CARD)
    hidden_child = FakeWidget(text_color=theme.C.TEXT)
    hidden.children.append(hidden_child)
    root.children.append(hidden)

    theme.apply("light", "Blue")
    stats = {}
    theme.recolor_widget_tree(
        root, old, theme.snapshot(), skip_subtrees={id(hidden)}, stats=stats,
    )

    assert root.options["fg_color"] == theme.C.BG
    assert hidden.options["fg_color"] == theme.DARK["CARD"]
    assert hidden_child.options["text_color"] == theme.DARK["TEXT"]
    assert stats["widgets_visited"] == 1
    theme.apply("dark", "Red")


def test_theme_caches_supported_customtkinter_color_options():
    class FakeWidget:
        __module__ = "customtkinter.tests"

        def __init__(self, **options):
            self.options = dict(options)
            self.children = []
            self.cget_calls = 0

        def configure(self, **options):
            self.options.update(options)

        def cget(self, option):
            self.cget_calls += 1
            return self.options[option]

        def winfo_children(self):
            return self.children

    theme._CUSTOMTK_COLOR_OPTIONS.pop(FakeWidget, None)
    try:
        theme.apply("dark", "Red")
        old = theme.snapshot()
        root = FakeWidget(fg_color=theme.C.BG, text_color=theme.C.TEXT)
        child = FakeWidget(fg_color=theme.C.CARD, text_color=theme.C.TEXT)
        root.children.append(child)

        theme.apply("light", "Blue")
        stats = {}
        theme.recolor_widget_tree(root, old, theme.snapshot(), stats=stats)

        assert root.options["fg_color"] == theme.C.BG
        assert child.options["fg_color"] == theme.C.CARD
        assert stats["color_cget_calls"] == len(theme._COLOR_OPTIONS) + 4
        assert stats["unsupported_color_options"] == len(theme._COLOR_OPTIONS) - 2
    finally:
        theme._CUSTOMTK_COLOR_OPTIONS.pop(FakeWidget, None)
        theme.apply("dark", "Red")


def test_theme_appearance_redraws_are_batched_and_hidden_widgets_can_be_deferred():
    class FakeMisc:
        idle_calls = 0

        def update_idletasks(self):
            type(self).idle_calls += 1

    class FakeWidget(FakeMisc):
        def __init__(self):
            self.draw_calls = 0
            self.mode = None

        def _draw(self):
            self.draw_calls += 1

        def on_appearance_mode(self, mode):
            self.mode = mode
            self._draw()
            self.update_idletasks()

    widget = FakeWidget()
    callback = widget.on_appearance_mode

    def measured_callback(mode):
        return callback(mode)

    measured_callback._theme_original_callback = callback
    tracker = type("Tracker", (), {"callback_list": [measured_callback]})
    original_idle_update = FakeMisc.update_idletasks
    deferred = {}

    with theme.batch_appearance_redraws(
        tracker,
        defer_redraw=lambda owner: "library" if owner is widget else None,
        deferred_draws=deferred,
        tk_misc=FakeMisc,
    ) as stats:
        measured_callback("Light")
        assert widget.draw_calls == 0
        assert FakeMisc.idle_calls == 0

    assert widget.mode == "Light"
    assert widget.draw_calls == 0
    assert stats["widgets_with_deferred_draw"] == 1
    assert stats["idle_updates_deferred"] == 1
    assert stats["hidden_draws_deferred"] == 1
    assert FakeMisc.update_idletasks is original_idle_update
    owner_ref, draw_ref = deferred["library"][id(widget)]
    assert owner_ref() is widget
    draw = draw_ref()
    assert draw is not None
    draw()
    assert widget.draw_calls == 1

    with theme.batch_appearance_redraws(tracker, tk_misc=FakeMisc) as visible_stats:
        measured_callback("Dark")
    assert widget.mode == "Dark"
    assert widget.draw_calls == 2
    assert visible_stats["draws_flushed"] == 1
