"""Installed toast activations must lead to the appropriate verified-update dialog."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("tkinter", reason="The application updater imports Tk-backed UI modules")

from tubedesk import app as app_module


class _Updater:
    def __init__(self, pending=None):
        self.pending = pending
        self.notified = []

    def update_available(self, _release=None):
        return True

    def pending_update(self):
        return self.pending

    def was_notified(self, version):
        return version in self.notified

    def remember_notification(self, version):
        self.notified.append(version)


class _Harness:
    def __init__(self, pending=None):
        self._update_check_future = object()
        self._native_toast_activation_pending = True
        self._update_release = None
        self.updater = _Updater(pending)
        self.status = []
        self.actions = []
        self.notifications = []
        self.toast = SimpleNamespace(show=lambda *args, **kwargs: None)

    def _set_update_ui(self, *args, **kwargs):
        self.status.append((args, kwargs))

    def _show_update_notification(self, release, *, can_download: bool):
        self.notifications.append((release.version, can_download))

    def _update_install_type(self):
        return "installer"

    def confirm_update_download(self, release=None):
        self.actions.append(("download", release.version))

    def confirm_update_install(self):
        self.actions.append(("install", None))

    def confirm_stage_portable_update(self):
        self.actions.append(("stage", None))

    def _open_release_page(self, release=None):
        self.actions.append(("release", getattr(release, "version", None)))


def _release():
    return SimpleNamespace(version="1.2.1", version_tuple=(1, 2, 1))


def test_activation_opens_confirmation_to_download_the_latest_update():
    harness = _Harness()
    app_module.TubeDeskApp._on_update_check(harness, _release(), automatic=True, error=None)

    assert harness.actions == [("download", "1.2.1")]
    assert harness.notifications == []
    assert harness._native_toast_activation_pending is False
    assert harness.updater.notified == []


def test_activation_with_a_verified_pending_installer_opens_install_confirmation():
    harness = _Harness(pending={"version": "1.2.1", "kind": "installer"})
    app_module.TubeDeskApp._on_update_check(harness, _release(), automatic=True, error=None)

    assert harness.actions == [("install", None)]
    assert harness.notifications == []
    assert harness._native_toast_activation_pending is False


def test_automatic_check_does_not_open_a_dialog_without_toast_activation():
    harness = _Harness()
    harness._native_toast_activation_pending = False
    app_module.TubeDeskApp._on_update_check(harness, _release(), automatic=True, error=None)

    assert harness.actions == []
    assert harness.notifications == [("1.2.1", True)]
    assert harness.updater.notified == ["1.2.1"]
