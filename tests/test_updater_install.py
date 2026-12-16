"""Test the confirmation boundary that launches a digest-verified installer."""
from __future__ import annotations

import pytest


def _app_module():
    pytest.importorskip("tkinter", reason="App code requires Tk at import time")
    from tubedesk import app

    return app


class _Toast:
    def __init__(self):
        self.messages = []

    def show(self, *args, **kwargs):
        self.messages.append((args, kwargs))


class _InstallHarness:
    def __init__(self):
        self.toast = _Toast()
        self.status = []
        self.shutdown = False

    def _set_update_ui(self, *args, **kwargs):
        self.status.append((args, kwargs))

    def _begin_shutdown(self):
        self.shutdown = True


def test_verified_installer_launch_uses_no_shell_and_shuts_down(monkeypatch, tmp_path):
    app_module = _app_module()
    installer = tmp_path / "TubeDesk-Setup-1.2.1-win64.exe"
    installer.write_bytes(b"test fixture already verified by the worker")
    calls = []

    def fake_popen(command, *, shell, close_fds):
        calls.append((command, shell, close_fds))
        return object()

    monkeypatch.setattr(app_module.subprocess, "Popen", fake_popen)
    harness = _InstallHarness()
    app_module.TubeDeskApp._on_installer_verified(harness, installer, True)

    assert calls == [([str(installer)], False, True)]
    assert harness.shutdown is True
    assert harness.status[-1][0][0] == "Installer launched. TubeDesk is closing…"


def test_invalid_installer_is_never_launched(monkeypatch, tmp_path):
    app_module = _app_module()
    installer = tmp_path / "TubeDesk-Setup-1.2.1-win64.exe"
    installer.write_bytes(b"corrupted")
    calls = []
    monkeypatch.setattr(app_module.subprocess, "Popen", lambda *args, **kwargs: calls.append((args, kwargs)))
    harness = _InstallHarness()
    app_module.TubeDeskApp._on_installer_verified(harness, installer, False)

    assert calls == []
    assert harness.shutdown is False
    assert "failed SHA-256 verification" in harness.status[-1][0][0]
    assert harness.toast.messages
