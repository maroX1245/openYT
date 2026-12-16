"""Validate TubeDesk's final portable ZIP and Windows installer before release."""
from __future__ import annotations

import argparse
import hashlib
import struct
import zipfile
from pathlib import Path, PurePosixPath

MPV_LIBRARY_NAMES = {"mpv-2.dll", "libmpv-2.dll"}
PE_MACHINES = {0x014C: "x86", 0x8664: "x64", 0xAA64: "ARM64"}
EXPECTED_MPV_ASSETS = (
    "mpv-x86_64-20261210-git-afd386480c.7z",
    "mpv-dev-x86_64-20261210-git-afd386480c.7z",
)
REQUIRED_MPV_MANIFEST_LINES = (
    "    asset_id: 858006937",
    "    download_url: https://github.com/shinchiro/mpv-winbuild-cmake/releases/download/20261210/mpv-x86_64-20261210-git-afd386480c.7z",
    "    size: 34578079 bytes",
    "    sha256: f91b579ecbbf620c7dcd4de100e5a79589fb5ea224e9d2e95c78c792d5eea63a",
    "    asset_id: 858006627",
    "    download_url: https://github.com/shinchiro/mpv-winbuild-cmake/releases/download/20261210/mpv-dev-x86_64-20261210-git-afd386480c.7z",
    "    size: 32156873 bytes",
    "    sha256: 9f7cb0c52e4e1297aa5ab2e33fe59273b81646a8d93b9361042d8d4c875d3af5",
    "  release: 20261210",
    "  release_id: 476021562",
    "  source_revision: afd386480c27e8556e9fdef503a9ca82ab754d4f",
    "  build_revision: 75033c1e5b207aee88d0c44a5839331ba64dfb5d",
    "  source: https://github.com/mpv-player/mpv/tree/afd386480c27e8556e9fdef503a9ca82ab754d4f",
    "  build_source: https://github.com/shinchiro/mpv-winbuild-cmake/tree/75033c1e5b207aee88d0c44a5839331ba64dfb5d",
    "  corresponding_source: https://github.com/mpv-player/mpv/tree/afd386480c27e8556e9fdef503a9ca82ab754d4f",
    "  license: mpv/libmpv dual-license options; exact binary license requires legal review",
)
REQUIRED_UPDATE_LICENSES = {
    "licenses/windows-toasts-license.txt",
    "licenses/winrt-license.txt",
    "licenses/typing_extensions-license.txt",
}
REQUIRED_FFMPEG_MANIFEST_LINES = (
    "  asset: ffmpeg-master-latest-win64-gpl.zip",
    "  asset_id: 891102764",
    "  asset_size: 205738041",
    "  asset_sha256: sha256:957a41d656f48c08d7e6ee651dfb8c43468e9d4b17f137fa98729328005b1370",
    "  release: latest",
    "  release_id: 485023503",
    "  version: ffmpeg version N-130073-g2a475454f8-20261216 Copyright (c) 2000-2026 the FFmpeg developers",
    "  source_revision: 2a475454f8a995d0ce2aee733c09ddc711376c5c",
    "  build_revision: 0b392d468c422feddf541738819e53fcc5a857c4",
    "  source: https://github.com/FFmpeg/FFmpeg/tree/2a475454f8a995d0ce2aee733c09ddc711376c5c",
    "  build_source: https://github.com/FFmpeg-Builds/FFmpeg-Builds/tree/0b392d468c422feddf541738819e53fcc5a857c4",
    "  corresponding_source: https://github.com/FFmpeg/FFmpeg/tree/2a475454f8a995d0ce2aee733c09ddc711376c5c",
    "  license: GPL-3.0-or-later (--enable-gpl --enable-version3)",
)


def _require_nonempty_file(path: Path, label: str) -> int:
    if not path.is_file():
        raise RuntimeError(f"{label} is missing: {path}")
    size = path.stat().st_size
    if size <= 0:
        raise RuntimeError(f"{label} is empty: {path}")
    return size


def _verify_portable_zip(path: Path) -> tuple[int, list[str]]:
    size = _require_nonempty_file(path, "Portable ZIP")
    try:
        with zipfile.ZipFile(path) as archive:
            bad_member = archive.testzip()
            if bad_member is not None:
                raise RuntimeError(f"Portable ZIP CRC check failed for {bad_member!r}.")
            members = [
                (item.filename.replace("\\", "/"), item)
                for item in archive.infolist()
                if not item.is_dir()
            ]
            names = [name for name, _item in members]
            normalized = [name.casefold() for name in names]
            if len(normalized) != len(set(normalized)):
                raise RuntimeError("Portable ZIP contains duplicate case-insensitive file paths.")
            by_name = dict(zip(normalized, members, strict=True))

            required_root_files = (
                "tubedesk.exe",
                "third_party_notices.md",
                "dependency_sources.txt",
            )
            for required in required_root_files:
                if required not in by_name:
                    raise RuntimeError(f"Portable ZIP is missing root file {required}.")

            basenames = {PurePosixPath(name).name.casefold() for name in names}
            for required in ("ffmpeg.exe", "ffprobe.exe"):
                if required not in basenames:
                    raise RuntimeError(f"Portable ZIP is missing {required}.")

            mpv_dlls = [
                name for name in names
                if PurePosixPath(name).name.casefold() in MPV_LIBRARY_NAMES
            ]
            if not mpv_dlls:
                raise RuntimeError("Portable ZIP is missing mpv-2.dll/libmpv-2.dll.")
            mpv_runtime_dlls = [
                name for name in names
                if "mpv-runtime" in {part.casefold() for part in PurePosixPath(name).parts}
                and name.casefold().endswith(".dll")
            ]
            if not mpv_runtime_dlls:
                raise RuntimeError("Portable ZIP is missing the mpv runtime DLL directory contents.")

            license_files = [
                name for name in names
                if PurePosixPath(name).parts
                and PurePosixPath(name).parts[0].casefold() == "licenses"
            ]
            if not license_files:
                raise RuntimeError("Portable ZIP is missing third-party license files.")
            missing_update_licenses = REQUIRED_UPDATE_LICENSES - set(normalized)
            if missing_update_licenses:
                raise RuntimeError(
                    "Portable ZIP is missing updater/notification dependency licenses: "
                    + ", ".join(sorted(missing_update_licenses))
                )

            manifest_info = by_name["dependency_sources.txt"][1]
            manifest = archive.read(manifest_info).decode("utf-8-sig")
            for asset_name in EXPECTED_MPV_ASSETS:
                if asset_name not in manifest:
                    raise RuntimeError(f"Portable ZIP manifest is missing {asset_name}.")
            manifest_lines = manifest.splitlines()
            full_hashes = [
                line for line in manifest_lines
                if len(line) == 4 + len("sha256: ") + 64
                and line.startswith("    sha256: ")
                and all(char in "0123456789abcdef" for char in line[-64:])
            ]
            archive_sizes = [
                line for line in manifest_lines
                if line.startswith("    size: ") and line.endswith(" bytes")
                and line[10:-6].isdigit()
            ]
            if len(full_hashes) < 2 or len(archive_sizes) < 2:
                raise RuntimeError("Portable ZIP manifest is missing the two full mpv archive hashes or sizes.")
            missing_mpv_metadata = [
                line for line in REQUIRED_MPV_MANIFEST_LINES
                if line not in manifest_lines
            ]
            if missing_mpv_metadata:
                raise RuntimeError(
                    "Portable ZIP manifest is missing pinned mpv provenance: "
                    + ", ".join(missing_mpv_metadata)
                )
            missing_ffmpeg_metadata = [
                line for line in REQUIRED_FFMPEG_MANIFEST_LINES
                if line not in manifest_lines
            ]
            if missing_ffmpeg_metadata:
                raise RuntimeError(
                    "Portable ZIP manifest is missing pinned FFmpeg provenance: "
                    + ", ".join(missing_ffmpeg_metadata)
                )
    except zipfile.BadZipFile as exc:
        raise RuntimeError(f"Portable artifact is not a valid ZIP archive: {exc}") from exc

    return size, sorted(names)


def _verify_windows_pe(path: Path) -> tuple[int, str]:
    size = _require_nonempty_file(path, "Windows installer")
    with path.open("rb") as executable:
        dos_header = executable.read(64)
        if len(dos_header) < 64 or dos_header[:2] != b"MZ":
            raise RuntimeError("Installer does not have a valid DOS/Windows MZ header.")
        pe_offset = struct.unpack_from("<I", dos_header, 0x3C)[0]
        if pe_offset < 64 or pe_offset + 6 > size:
            raise RuntimeError("Installer has an invalid PE header offset.")
        executable.seek(pe_offset)
        if executable.read(4) != b"PE\0\0":
            raise RuntimeError("Installer does not have a valid Windows PE signature.")
        machine_bytes = executable.read(2)
        if len(machine_bytes) != 2:
            raise RuntimeError("Installer has a truncated PE machine field.")
        machine = struct.unpack("<H", machine_bytes)[0]
        architecture = PE_MACHINES.get(machine)
        if architecture is None:
            raise RuntimeError(f"Installer uses an unsupported PE machine type: 0x{machine:04X}.")
    return size, architecture


def verify_release_assets(portable: Path, installer: Path) -> None:
    portable_size, members = _verify_portable_zip(portable)
    installer_size, architecture = _verify_windows_pe(installer)
    print(
        f"Verified portable ZIP: {portable} ({portable_size} bytes, "
        f"{len(members)} files; mpv, FFmpeg/FFprobe, notices and licenses present)."
    )
    print(
        f"Verified Windows PE installer: {installer} ({installer_size} bytes, "
        f"{architecture} machine type)."
    )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _sha256sums_text(portable: Path, installer: Path) -> str:
    return "\n".join((
        f"{_sha256_file(portable)}  {portable.name}",
        f"{_sha256_file(installer)}  {installer.name}",
        "",
    ))


def write_sha256sums(portable: Path, installer: Path, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(_sha256sums_text(portable, installer), encoding="ascii")
    print(f"Wrote SHA-256 checksums: {output}")


def verify_sha256sums(portable: Path, installer: Path, checksums: Path) -> None:
    expected = _sha256sums_text(portable, installer)
    actual = checksums.read_text(encoding="ascii")
    if actual != expected:
        raise RuntimeError("SHA256SUMS.txt does not match the final Windows packages.")
    print(f"Verified package checksums: {checksums}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--portable", type=Path, required=True, help="TubeDesk portable ZIP")
    parser.add_argument("--installer", type=Path, required=True, help="TubeDesk Windows installer EXE")
    checksum_group = parser.add_mutually_exclusive_group()
    checksum_group.add_argument(
        "--write-checksums", type=Path, help="write SHA256SUMS.txt for both packages",
    )
    checksum_group.add_argument(
        "--checksums", type=Path, help="verify an existing SHA256SUMS.txt",
    )
    args = parser.parse_args(argv)
    try:
        verify_release_assets(args.portable, args.installer)
        if args.write_checksums:
            write_sha256sums(args.portable, args.installer, args.write_checksums)
        if args.checksums:
            verify_sha256sums(args.portable, args.installer, args.checksums)
    except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
        parser.exit(1, f"release artifact verification failed: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
