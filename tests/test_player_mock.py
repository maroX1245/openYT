"""Offline tests for mpv initialization, runtime discovery, and player controls."""
import sys
import types
from pathlib import Path

from tubedesk import player as player_module


class FakeMPV:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.wid = None
        self.pause = True
        self.volume = 100
        self.speed = 1.0
        self.mute = False
        self.time_pos = 0.0
        self.duration = 20.0
        self.calls = []
        self.callbacks = {}
        self.terminated = False

    def play(self, path):
        self.calls.append(("play", path))
        self.pause = False

    def stop(self):
        self.calls.append(("stop",))

    def command(self, *args):
        self.calls.append(("command",) + args)

    def terminate(self):
        self.terminated = True

    def event_callback(self, name):
        def register(callback):
            self.callbacks[name] = callback
            return callback
        return register

    def property_observer(self, name):
        def register(callback):
            self.callbacks[f"property:{name}"] = callback
            return callback
        return register


def test_player_lifecycle_controls_events_and_resume_position(monkeypatch):
    fake_module = types.SimpleNamespace(MPV=FakeMPV)
    monkeypatch.setattr(player_module, "_mpv", fake_module)
    monkeypatch.setattr(player_module, "_mpv_error", None)

    backend = player_module.PlayerBackend()
    events = []
    for name in ("time", "duration", "pause", "eof", "loaded"):
        backend.on(name, lambda *args, name=name: events.append((name, *args)))

    assert backend.init(wid=12345)
    instance = backend._player
    assert instance.wid == 12345
    assert "gpu" in instance.kwargs.get("vo", "")

    backend.play("sample.mp4", start=7.5)
    assert ("play", "sample.mp4") in instance.calls
    instance.callbacks["file-loaded"]({})
    assert ("command", "seek", 7.5, "absolute") in instance.calls

    backend.toggle_pause()
    assert instance.pause is True
    backend.toggle_pause()
    assert instance.pause is False
    backend.set_volume(55)
    backend.set_rate(1.5)
    backend.set_mute(True)
    backend.seek(10)
    backend.seek(-5, absolute=False)
    assert instance.volume == 55
    assert instance.speed == 1.5
    assert instance.mute is True
    assert ("command", "seek", 10.0, "absolute") in instance.calls
    assert ("command", "seek", -5.0, "relative") in instance.calls

    instance.callbacks["property:time-pos"]("time-pos", 3.5)
    instance.callbacks["property:duration"]("duration", 20.0)
    instance.callbacks["property:pause"]("pause", True)
    instance.callbacks["end-file"]({"reason": "eof"})
    assert ("time", 3.5) in events
    assert ("duration", 20.0) in events
    assert ("pause", True) in events
    assert ("eof", "eof") in events
    assert "property:eof-reached" not in instance.callbacks

    backend.terminate()
    assert instance.terminated
    assert backend.available() is False


def test_mpv_missing_dependency_is_reported_without_crashing(monkeypatch):
    monkeypatch.setattr(player_module, "_mpv", None)
    monkeypatch.setattr(player_module, "_mpv_error", "mock missing DLL")
    assert player_module.mpv_available() is False
    assert "mock missing DLL" in player_module.mpv_status()
    assert player_module.PlayerBackend().init() is False


def test_libmpv_path_finds_runtime_staged_for_source_build(monkeypatch, tmp_path):
    package = tmp_path / "tubedesk"
    package.mkdir()
    (package / "player.py").touch()
    runtime_dll = tmp_path / "packaging" / "mpv-runtime" / "mpv-2.dll"
    runtime_dll.parent.mkdir(parents=True)
    runtime_dll.write_bytes(b"mock DLL")

    monkeypatch.setattr(player_module, "__file__", str(package / "player.py"))
    monkeypatch.setattr(player_module.sys, "frozen", False, raising=False)
    monkeypatch.delattr(player_module.sys, "_MEIPASS", raising=False)
    assert Path(player_module.libmpv_path()) == runtime_dll.resolve()


def test_windows_mpv_loader_registers_runtime_dependency_directories(monkeypatch, tmp_path):
    package = tmp_path / "tubedesk"
    package.mkdir()
    (package / "player.py").touch()
    runtime = tmp_path / "mpv-runtime"
    library_dir = runtime / "lib"
    dependency_dir = runtime / "deps"
    library_dir.mkdir(parents=True)
    dependency_dir.mkdir()
    (library_dir / "mpv-2.dll").write_bytes(b"mock DLL")
    (dependency_dir / "codec.dll").write_bytes(b"mock dependency")

    registered = []
    monkeypatch.setattr(player_module, "__file__", str(package / "player.py"))
    monkeypatch.setattr(player_module.sys, "frozen", False, raising=False)
    monkeypatch.setattr(player_module.sys, "platform", "win32")
    monkeypatch.delattr(player_module.sys, "_MEIPASS", raising=False)
    monkeypatch.setattr(player_module.os, "add_dll_directory",
                        lambda path: registered.append(path) or object(), raising=False)
    monkeypatch.setattr(player_module, "_registered_dll_directories", set())
    monkeypatch.setattr(player_module, "_dll_directory_handles", [])
    monkeypatch.setattr(player_module, "_mpv", None)
    monkeypatch.setattr(player_module, "_mpv_error", None)
    monkeypatch.setitem(sys.modules, "mpv", types.SimpleNamespace(MPV=FakeMPV))
    monkeypatch.setenv("PATH", "original-path")

    player_module._load_mpv()

    normalized = {str(Path(path).resolve()) for path in registered}
    assert str(library_dir.resolve()) in normalized
    assert str(dependency_dir.resolve()) in normalized
    assert "original-path" in __import__("os").environ["PATH"]
    assert player_module.mpv_available() is True
