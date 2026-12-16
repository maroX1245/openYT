"""Release artifact verification tests use synthetic local fixtures only."""
from __future__ import annotations

import struct
import zipfile
from pathlib import Path

import pytest

from scripts.verify_release_assets import verify_release_assets


def _write_valid_portable(
    path: Path, *, include_mp4_tools: bool = True, include_update_licenses: bool = True,
) -> None:
    manifest = "\n".join((
        "Component: mpv / libmpv runtime",
        "  asset: mpv-x86_64-20261210-git-afd386480c.7z",
        "    size: 34578079 bytes",
        "    sha256: " + "a" * 64,
        "  asset: mpv-dev-x86_64-20261210-git-afd386480c.7z",
        "    size: 32156873 bytes",
        "    sha256: " + "b" * 64,
    ))
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("TubeDesk.exe", b"MZ portable application fixture")
        archive.writestr("THIRD_PARTY_NOTICES.md", b"Third-party notices")
        archive.writestr("DEPENDENCY_SOURCES.txt", manifest)
        archive.writestr("licenses/mpv-LICENSE.txt", b"License fixture")
        if include_update_licenses:
            archive.writestr("licenses/Windows-Toasts-LICENSE.txt", b"License fixture")
            archive.writestr("licenses/WinRT-LICENSE.txt", b"License fixture")
            archive.writestr("licenses/typing_extensions-LICENSE.txt", b"License fixture")
        archive.writestr("_internal/mpv-runtime/libmpv-2.dll", b"MZ mpv fixture")
        archive.writestr("_internal/mpv-runtime/avcodec.dll", b"MZ codec fixture")
        if include_mp4_tools:
            archive.writestr("_internal/ffmpeg.exe", b"MZ ffmpeg fixture")
            archive.writestr("_internal/ffprobe.exe", b"MZ ffprobe fixture")


def _write_minimal_pe(path: Path, machine: int = 0x014C) -> None:
    image = bytearray(0x100)
    image[:2] = b"MZ"
    struct.pack_into("<I", image, 0x3C, 0x80)
    image[0x80:0x84] = b"PE\0\0"
    struct.pack_into("<H", image, 0x84, machine)
    path.write_bytes(image)


def test_release_artifact_verifier_accepts_complete_zip_and_windows_pe(tmp_path):
    portable = tmp_path / "TubeDesk-1.1.0-win64-portable.zip"
    installer = tmp_path / "TubeDesk-Setup-1.1.0-win64.exe"
    _write_valid_portable(portable)
    _write_minimal_pe(installer)

    verify_release_assets(portable, installer)


def test_release_artifact_verifier_rejects_missing_runtime_tools(tmp_path):
    portable = tmp_path / "incomplete.zip"
    installer = tmp_path / "installer.exe"
    _write_valid_portable(portable, include_mp4_tools=False)
    _write_minimal_pe(installer)

    with pytest.raises(RuntimeError, match="ffmpeg.exe"):
        verify_release_assets(portable, installer)


def test_release_artifact_verifier_rejects_missing_updater_and_toast_licenses(tmp_path):
    portable = tmp_path / "portable.zip"
    installer = tmp_path / "installer.exe"
    _write_valid_portable(portable, include_update_licenses=False)
    _write_minimal_pe(installer)

    with pytest.raises(RuntimeError, match="updater/notification dependency licenses"):
        verify_release_assets(portable, installer)


def test_release_artifact_verifier_rejects_non_pe_installer(tmp_path):
    portable = tmp_path / "portable.zip"
    installer = tmp_path / "installer.exe"
    _write_valid_portable(portable)
    installer.write_bytes(b"not a Windows executable")

    with pytest.raises(RuntimeError, match="MZ header"):
        verify_release_assets(portable, installer)
