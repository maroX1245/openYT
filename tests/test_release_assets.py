"""Release artifact verification tests use synthetic local fixtures only."""
from __future__ import annotations

import struct
import zipfile
from pathlib import Path

import pytest

from scripts import fetch_deps
from scripts.verify_release_assets import (
    verify_release_assets,
    verify_sha256sums,
    write_sha256sums,
)


def _write_valid_portable(
    path: Path, *, include_mp4_tools: bool = True, include_update_licenses: bool = True,
    ffmpeg_source_revision: str = fetch_deps.FFMPEG_SOURCE_REVISION,
) -> None:
    manifest = "\n".join((
        "Component: mpv / libmpv runtime",
        "  asset: mpv-x86_64-20261210-git-afd386480c.7z",
        "    asset_id: 858006937",
        "    download_url: https://github.com/shinchiro/mpv-winbuild-cmake/releases/download/20261210/mpv-x86_64-20261210-git-afd386480c.7z",
        "    size: 34578079 bytes",
        "    sha256: f91b579ecbbf620c7dcd4de100e5a79589fb5ea224e9d2e95c78c792d5eea63a",
        "  asset: mpv-dev-x86_64-20261210-git-afd386480c.7z",
        "    asset_id: 858006627",
        "    download_url: https://github.com/shinchiro/mpv-winbuild-cmake/releases/download/20261210/mpv-dev-x86_64-20261210-git-afd386480c.7z",
        "    size: 32156873 bytes",
        "    sha256: 9f7cb0c52e4e1297aa5ab2e33fe59273b81646a8d93b9361042d8d4c875d3af5",
        "  release: 20261210",
        "  release_id: 476021562",
        f"  source_revision: {fetch_deps.MPV_SOURCE_REVISION}",
        f"  build_revision: {fetch_deps.MPV_BUILDER_REVISION}",
        f"  source: {fetch_deps.MPV_SOURCE_URL}",
        f"  build_source: {fetch_deps.MPV_BUILDER_SOURCE_URL}",
        f"  corresponding_source: {fetch_deps.MPV_SOURCE_URL}",
        "  license: mpv/libmpv dual-license options; exact binary license requires legal review",
        "Component: FFmpeg / FFprobe",
        f"  asset: {fetch_deps.FFMPEG_ASSET_NAME}",
        f"  asset_id: {fetch_deps.FFMPEG_ASSET_ID}",
        f"  asset_size: {fetch_deps.FFMPEG_ASSET_SIZE}",
        f"  asset_sha256: sha256:{fetch_deps.FFMPEG_ASSET_SHA256}",
        "  release: latest",
        f"  release_id: {fetch_deps.FFMPEG_RELEASE_ID}",
        f"  version: {fetch_deps.FFMPEG_VERSION}",
        f"  source_revision: {ffmpeg_source_revision}",
        f"  build_revision: {fetch_deps.FFMPEG_BUILDER_REVISION}",
        f"  source: {fetch_deps.FFMPEG_SOURCE_URL}",
        f"  build_source: {fetch_deps.FFMPEG_BUILDER_SOURCE_URL}",
        f"  corresponding_source: {fetch_deps.FFMPEG_SOURCE_URL}",
        "  license: GPL-3.0-or-later (--enable-gpl --enable-version3)",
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


def test_release_artifact_verifier_rejects_unpinned_ffmpeg_manifest(tmp_path):
    portable = tmp_path / "portable.zip"
    installer = tmp_path / "installer.exe"
    _write_valid_portable(portable, ffmpeg_source_revision="0" * 40)
    _write_minimal_pe(installer)

    with pytest.raises(RuntimeError, match="pinned FFmpeg provenance"):
        verify_release_assets(portable, installer)


def test_release_checksums_are_written_and_verified_against_final_packages(tmp_path):
    portable = tmp_path / "TubeDesk-1.2.0-win64-portable.zip"
    installer = tmp_path / "TubeDesk-Setup-1.2.0-win64.exe"
    portable.write_bytes(b"portable package")
    installer.write_bytes(b"installer package")
    checksums = tmp_path / "SHA256SUMS.txt"

    write_sha256sums(portable, installer, checksums)
    verify_sha256sums(portable, installer, checksums)

    installer.write_bytes(b"changed installer")
    with pytest.raises(RuntimeError, match="does not match"):
        verify_sha256sums(portable, installer, checksums)
