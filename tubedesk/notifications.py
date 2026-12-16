"""Optional native Windows toast notifications with safe in-app fallback support."""
from __future__ import annotations

import hashlib
import logging
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import utils

logger = logging.getLogger(__name__)
APP_USER_MODEL_ID = utils.APP_USER_MODEL_ID
_TOAST_GROUP = "tubedesk-updates"


@dataclass(frozen=True)
class NativeToastHandle:
    """Strong references needed to keep a WinRT toast callback alive."""

    version: str
    tag: str
    group: str
    toaster: object
    toast: object


@dataclass
class NativeToastActivationHost:
    """COM activator listener for installed builds, including notifications from prior runs."""

    toaster: object

    def close(self) -> None:
        try:
            self.toaster.on_activated = None
        except Exception:
            logger.debug("Could not stop the Windows toast activation listener", exc_info=True)


def create_native_toast_activation_host(
    on_activated: Callable,
    *,
    app_id: str = APP_USER_MODEL_ID,
    app_name: str = utils.APP_NAME,
    executable: str | Path | None = None,
    icon_path: str | Path | None = None,
    platform_name: str | None = None,
    toaster_factory=None,
    registrar=None,
) -> NativeToastActivationHost | None:
    """Register the installed executable as the user-scoped toast COM activator.

    This permits a click on a notification in Action Center to start the
    installed app after it has exited. Portable builds do not register anything
    and use the foreground-only toast callback or in-app fallback instead.
    """
    if (platform_name or sys.platform) != "win32":
        return None
    try:
        if registrar is None:
            from windows_toasts.register_hkey_aumid import register_hkey

            registrar = register_hkey
        if toaster_factory is None:
            from windows_toasts import InteractableWindowsToaster

            toaster_factory = InteractableWindowsToaster
        exe = Path(executable or sys.executable).resolve()
        icon = Path(icon_path).resolve() if icon_path else None
        if icon is not None and not icon.is_file():
            icon = None
        registrar(app_id, app_name, iconPath=icon, activator=exe)
        toaster = toaster_factory(app_name, app_id)
        toaster.on_activated = on_activated
        return NativeToastActivationHost(toaster)
    except Exception:
        logger.warning("Could not register installed Windows toast activation; using in-app fallback", exc_info=True)
        return None


def unregister_native_toast_identity(app_id: str = APP_USER_MODEL_ID, *, platform_name: str | None = None) -> bool:
    """Remove only TubeDesk's own user-scoped toast identity/activator during uninstall."""
    if (platform_name or sys.platform) != "win32":
        return False
    try:
        from windows_toasts.register_hkey_aumid import unregister_hkey

        unregister_hkey(app_id)
        return True
    except Exception:
        logger.warning("Could not remove the TubeDesk toast identity during uninstall", exc_info=True)
        return False


def update_toast_tag(version: str) -> str:
    """Return a stable tag with an update marker within Windows' 16-character limit."""
    identity = f"tubedesk-update:{version}".encode("utf-8", errors="replace")
    return f"u{hashlib.sha256(identity).hexdigest()[:15]}"


def is_update_toast_activation(event) -> bool:
    """Recognize only this application's update tag and group in a decoded activation."""
    tag = str(getattr(event, "tag", "") or "")
    group = str(getattr(event, "group", "") or "")
    return (
        group == _TOAST_GROUP
        and len(tag) == 16
        and tag.startswith("u")
        and all(character in "0123456789abcdef" for character in tag[1:])
    )


def show_native_update_toast(
    version: str,
    title: str,
    message: str,
    on_activated: Callable,
    on_failed: Callable | None = None,
    *,
    app_id: str = APP_USER_MODEL_ID,
    platform_name: str | None = None,
    toaster=None,
    toaster_factory=None,
    toast_factory=None,
) -> NativeToastHandle | None:
    """Try to publish one native toast; return ``None`` so callers can show UI fallback.

    The package and WinRT bindings are optional at import time. A missing package,
    disabled Windows notifications, an unregistered AUMID, or a COM/WinRT error
    all result in the normal in-app notification rather than a lost update notice.
    The toast's stable tag and group replace duplicates for this release.
    """
    if (platform_name or sys.platform) != "win32":
        return None
    try:
        if toast_factory is None:
            from windows_toasts import Toast

            toast_factory = Toast
        if toaster is None:
            if toaster_factory is None:
                from windows_toasts import WindowsToaster

                toaster_factory = WindowsToaster
            toaster = toaster_factory(app_id)
        setting = getattr(toaster, "notification_setting", None)
        if setting is not None:
            setting_value = getattr(setting, "value", setting)
            try:
                enabled = int(setting_value) == 0
            except (TypeError, ValueError):
                enabled = getattr(setting, "name", None) == "Enabled"
            if not enabled:
                logger.info("Native update toast is disabled by Windows notification settings")
                return None

        toast = toast_factory()
        tag = update_toast_tag(version)
        toast.tag = tag
        toast.group = _TOAST_GROUP
        # A None launch_action lets Windows-Toasts carry the tag through to the
        # decoded activation event, where its 16-character value is exposed as event.tag.
        toast.launch_action = None
        toast.text_fields = [str(title)[:120], str(message)[:240]]
        toast.on_activated = on_activated
        if on_failed is not None:
            toast.on_failed = on_failed
        toaster.show_toast(toast)
        return NativeToastHandle(version, tag, _TOAST_GROUP, toaster, toast)
    except Exception:
        logger.warning("Native Windows update notification failed; using in-app fallback", exc_info=True)
        return None
