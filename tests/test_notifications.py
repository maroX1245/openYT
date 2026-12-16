"""Deterministic native-toast routing tests; Windows integration runs in packaged CI."""
from __future__ import annotations

import sys
from enum import Enum
from types import ModuleType, SimpleNamespace

from tubedesk import notifications


class NotificationSetting(Enum):
    Enabled = 0
    DisabledForApplication = 1


class FakeToast:
    def __init__(self):
        self.text_fields = []
        self.tag = ""
        self.group = ""
        self.launch_action = None
        self.on_activated = None
        self.on_failed = None


class FakeToaster:
    def __init__(self, app_id, *, setting=NotificationSetting.Enabled, error=None):
        self.app_id = app_id
        self.notification_setting = setting
        self.error = error
        self.shown = []

    def show_toast(self, toast):
        if self.error is not None:
            raise self.error
        self.shown.append(toast)


def test_native_update_toast_uses_stable_dedupe_key_and_routes_activation():
    toasters = []

    def make_toaster(app_id):
        toaster = FakeToaster(app_id)
        toasters.append(toaster)
        return toaster

    activated = []
    failed = []
    first = notifications.show_native_update_toast(
        "1.2.1", "TubeDesk update available", "Version 1.2.1 is ready.",
        activated.append, failed.append, platform_name="win32",
        toaster_factory=make_toaster, toast_factory=FakeToast,
    )
    second = notifications.show_native_update_toast(
        "1.2.1", "TubeDesk update available", "Version 1.2.1 is ready.",
        activated.append, failed.append, platform_name="win32",
        toaster_factory=make_toaster, toast_factory=FakeToast,
    )

    assert first is not None and second is not None
    assert first.tag == second.tag == notifications.update_toast_tag("1.2.1")
    assert len(first.tag) == 16
    assert first.group == second.group == "tubedesk-updates"
    assert toasters[0].app_id == notifications.APP_USER_MODEL_ID
    assert first.toast.text_fields == ["TubeDesk update available", "Version 1.2.1 is ready."]
    assert first.toast.launch_action is None
    assert notifications.is_update_toast_activation(
        SimpleNamespace(tag=first.tag, group=first.group)
    )
    assert not notifications.is_update_toast_activation(
        SimpleNamespace(tag=first.tag, group="other-group")
    )
    assert not notifications.is_update_toast_activation(
        SimpleNamespace(tag="other-action", group=first.group)
    )
    assert not notifications.is_update_toast_activation(
        SimpleNamespace(arguments=first.tag, group=first.group)
    )
    first.toast.on_activated("clicked")
    first.toast.on_failed("failed")
    assert activated == ["clicked"]
    assert failed == ["failed"]


def test_native_notification_failure_or_disabled_settings_requests_in_app_fallback():
    disabled_toaster = FakeToaster("TubeDesk.Desktop", setting=NotificationSetting.DisabledForApplication)
    result = notifications.show_native_update_toast(
        "1.2.1", "Update", "Ready", lambda _event: None,
        platform_name="win32", toaster_factory=lambda _app_id: disabled_toaster,
        toast_factory=FakeToast,
    )
    assert result is None
    assert disabled_toaster.shown == []

    broken_toaster = FakeToaster("TubeDesk.Desktop", error=OSError("WinRT unavailable"))
    result = notifications.show_native_update_toast(
        "1.2.1", "Update", "Ready", lambda _event: None,
        platform_name="win32", toaster_factory=lambda _app_id: broken_toaster,
        toast_factory=FakeToast,
    )
    assert result is None


def test_native_notification_is_optional_outside_windows():
    called = []
    result = notifications.show_native_update_toast(
        "1.2.1", "Update", "Ready", lambda _event: None,
        platform_name="linux",
        toaster_factory=lambda _app_id: called.append("toaster"),
        toast_factory=FakeToast,
    )
    assert result is None
    assert called == []


def test_installed_activation_host_registers_executable_and_routes_callback(tmp_path):
    executable = tmp_path / "TubeDesk.exe"
    executable.write_bytes(b"fixture executable")
    icon = tmp_path / "icon.ico"
    icon.write_bytes(b"fixture icon")
    registrations = []
    toasters = []
    activated = []

    class ActivationToaster:
        def __init__(self, app_name, app_id):
            self.app_name = app_name
            self.app_id = app_id
            self.on_activated = None
            toasters.append(self)

    host = notifications.create_native_toast_activation_host(
        activated.append, app_id="TubeDesk.Desktop", app_name="TubeDesk",
        executable=executable, icon_path=icon, platform_name="win32",
        toaster_factory=ActivationToaster,
        registrar=lambda *args, **kwargs: registrations.append((args, kwargs)),
    )

    assert host is not None
    assert registrations[0][0][:2] == ("TubeDesk.Desktop", "TubeDesk")
    assert registrations[0][1]["activator"] == executable.resolve()
    assert registrations[0][1]["iconPath"] == icon.resolve()
    assert toasters[0].app_id == "TubeDesk.Desktop"
    toasters[0].on_activated("activation event")
    assert activated == ["activation event"]
    host.close()
    assert toasters[0].on_activated is None


def test_installed_activation_host_is_not_registered_outside_windows(tmp_path):
    calls = []
    host = notifications.create_native_toast_activation_host(
        calls.append, platform_name="linux",
        toaster_factory=lambda *_args: calls.append("toaster"),
        registrar=lambda *_args, **_kwargs: calls.append("registry"),
    )
    assert host is None
    assert calls == []


def test_uninstall_identity_helper_is_platform_guarded():
    assert notifications.unregister_native_toast_identity(platform_name="linux") is False


def test_uninstall_identity_helper_removes_the_registered_aumid(monkeypatch):
    calls = []
    package = ModuleType("windows_toasts")
    package.__path__ = []
    registry = ModuleType("windows_toasts.register_hkey_aumid")
    registry.unregister_hkey = calls.append
    monkeypatch.setitem(sys.modules, package.__name__, package)
    monkeypatch.setitem(sys.modules, registry.__name__, registry)

    assert notifications.unregister_native_toast_identity(
        "TubeDesk.Desktop", platform_name="win32",
    ) is True
    assert calls == ["TubeDesk.Desktop"]
