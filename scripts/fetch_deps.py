"""Fetch and verify Windows runtime dependencies into ``packaging/``.

Release assets are resolved from upstream GitHub release metadata and their
published SHA-256 digests are verified before extraction. The local cache
manifest lets subsequent builds reuse unchanged, hash-verified files.

Usage:
    python scripts/fetch_deps.py [destination]
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

DEFAULT_DEST = Path(__file__).resolve().parents[1] / "packaging"
DEST = DEFAULT_DEST
UA = {"User-Agent": "TubeDesk-Windows-Build/1.1", "Accept": "application/vnd.github+json"}
MPV_RELEASE_TAG = "20261210"
MPV_RUNTIME_ASSET_NAME = "mpv-x86_64-20261210-git-afd386480c.7z"
MPV_DEV_ASSET_NAME = "mpv-dev-x86_64-20261210-git-afd386480c.7z"
MPV_RELEASE_ID = 476021562
MPV_RUNTIME_ASSET_ID = 858006937
MPV_RUNTIME_ASSET_SIZE = 34578079
MPV_RUNTIME_ASSET_SHA256 = "f91b579ecbbf620c7dcd4de100e5a79589fb5ea224e9d2e95c78c792d5eea63a"
MPV_DEV_ASSET_ID = 858006627
MPV_DEV_ASSET_SIZE = 32156873
MPV_DEV_ASSET_SHA256 = "9f7cb0c52e4e1297aa5ab2e33fe59273b81646a8d93b9361042d8d4c875d3af5"
MPV_SOURCE_REVISION = "afd386480c27e8556e9fdef503a9ca82ab754d4f"
MPV_BUILDER_REVISION = "75033c1e5b207aee88d0c44a5839331ba64dfb5d"
MPV_SOURCE_URL = f"https://github.com/mpv-player/mpv/tree/{MPV_SOURCE_REVISION}"
MPV_BUILDER_SOURCE_URL = (
    f"https://github.com/shinchiro/mpv-winbuild-cmake/tree/{MPV_BUILDER_REVISION}"
)
MPV_RELEASE_API = (
    f"https://api.github.com/repos/shinchiro/mpv-winbuild-cmake/releases/tags/{MPV_RELEASE_TAG}"
)
FFMPEG_RELEASE_API = "https://api.github.com/repos/FFmpeg-Builds/FFmpeg-Builds/releases/tags/latest"
FFMPEG_RELEASE_ID = 485023503
FFMPEG_ASSET_NAME = "ffmpeg-master-latest-win64-gpl.zip"
FFMPEG_ASSET_ID = 891102764
FFMPEG_ASSET_SIZE = 205738041
FFMPEG_ASSET_SHA256 = "957a41d656f48c08d7e6ee651dfb8c43468e9d4b17f137fa98729328005b1370"
FFMPEG_DOWNLOAD_URL = (
    "https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/latest/"
    f"{FFMPEG_ASSET_NAME}"
)
FFMPEG_VERSION = (
    "ffmpeg version N-130073-g2a475454f8-20261216 "
    "Copyright (c) 2000-2026 the FFmpeg developers"
)
FFMPEG_VERSION_PREFIX = "N-130073-g2a475454f8-20261216"
FFMPEG_SOURCE_REVISION = "2a475454f8a995d0ce2aee733c09ddc711376c5c"
FFMPEG_BUILDER_REVISION = "0b392d468c422feddf541738819e53fcc5a857c4"
FFMPEG_SOURCE_URL = f"https://github.com/FFmpeg/FFmpeg/tree/{FFMPEG_SOURCE_REVISION}"
FFMPEG_BUILDER_SOURCE_URL = (
    f"https://github.com/FFmpeg-Builds/FFmpeg-Builds/tree/{FFMPEG_BUILDER_REVISION}"
)
CACHE_NAME = ".dependency-cache.json"
DEPENDENCY_MANIFEST_NAME = "DEPENDENCY_SOURCES.txt"
MPV_RUNTIME_DIR = "mpv-runtime"
DOWNLOAD_MAX_ATTEMPTS = 5
DOWNLOAD_RETRY_BASE_SECONDS = 2
MAX_ARCHIVE_MEMBER_BYTES = 512 * 1024 * 1024
MAX_7Z_TOTAL_BYTES = 1024 * 1024 * 1024

_dependency_records: list[dict] = []


def _get(url: str, timeout: int = 120, max_bytes: int | None = None) -> bytes:
    headers = dict(UA)
    token = os.environ.get("GITHUB_TOKEN")
    if token and url.startswith("https://api.github.com/"):
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        length = response.headers.get("Content-Length")
        if max_bytes is not None and length:
            try:
                if int(length) > max_bytes:
                    raise RuntimeError(f"Download from {url} exceeded the expected size limit.")
            except ValueError:
                pass
        data = response.read((max_bytes + 1) if max_bytes is not None else -1)
    if max_bytes is not None and len(data) > max_bytes:
        raise RuntimeError(f"Download from {url} exceeded the expected size limit.")
    return data


def _get_json(url: str) -> dict:
    result = json.loads(_get(url, timeout=60, max_bytes=8 * 1024 * 1024).decode("utf-8"))
    if not isinstance(result, dict):
        raise RuntimeError(f"GitHub returned an unexpected release response for {url}.")
    return result


def _asset_digest(asset: dict) -> str:
    digest = str(asset.get("digest") or "").strip().lower()
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise RuntimeError(f"GitHub did not publish a valid SHA-256 digest for {asset.get('name')!r}.")
    return digest.split(":", 1)[1]


def _asset_bytes(asset: dict, timeout: int = 600, max_bytes: int = 300 * 1024 * 1024) -> bytes:
    """Read a bounded release asset into memory (used by the offline test suite)."""
    expected_size = int(asset.get("size") or 0)
    if expected_size <= 0 or expected_size > max_bytes:
        raise RuntimeError(f"Unexpected release asset size for {asset.get('name')!r}.")
    data = _get(asset["browser_download_url"], timeout=timeout, max_bytes=max_bytes)
    if len(data) != expected_size:
        raise RuntimeError(
            f"Incomplete download for {asset.get('name')!r} "
            f"(expected {expected_size}, got {len(data)} bytes)."
        )
    actual = hashlib.sha256(data).hexdigest()
    expected = _asset_digest(asset)
    if actual != expected:
        raise RuntimeError(f"SHA-256 mismatch for {asset.get('name')!r}.")
    print(f"[verify] {asset['name']} SHA-256 OK: {actual}")
    return data


def _download_error_summary(exc: Exception) -> str:
    """Summarize a failure without printing signed redirect URLs or query tokens."""
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTP {exc.code}: {exc.reason}"
    if isinstance(exc, urllib.error.URLError):
        reason = exc.reason
        return str(reason) if isinstance(reason, (str, OSError, ssl.SSLError)) else type(reason).__name__
    return f"{type(exc).__name__}: {exc}"


def _retryable_download_error(exc: Exception) -> bool:
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in {408, 425, 429, 500, 502, 503, 504}
    if isinstance(exc, (urllib.error.URLError, ssl.SSLError, TimeoutError,
                        ConnectionError, http.client.IncompleteRead)):
        return True
    if isinstance(exc, RuntimeError):
        message = str(exc).lower()
        return any(token in message for token in (
            "incomplete download", "sha-256 mismatch", "exceeded its expected size",
        ))
    return False


def _unlink_download_temp(path: Path) -> None:
    """Best-effort cleanup for download temps; Windows scanners can briefly lock them."""
    for attempt in range(6):
        try:
            path.unlink(missing_ok=True)
            return
        except OSError as exc:
            winerror = getattr(exc, "winerror", None)
            if os.name == "nt" and winerror in {5, 32, 33} and attempt < 5:
                delay = 0.2 * (attempt + 1)
                print(f"[cleanup] Windows still has a temporary download locked; retrying in {delay:.1f}s")
                time.sleep(delay)
                continue
            print(
                "[cleanup] Could not remove a temporary download; the runner will clean it up: "
                f"{type(exc).__name__}: {exc}"
            )
            return


def _download_asset_with_curl(asset: dict, timeout: int, max_bytes: int) -> Path:
    """Fallback transfer through curl.exe, still enforcing API size and digest."""
    executable = shutil.which("curl.exe") or shutil.which("curl")
    if not executable:
        raise RuntimeError("curl fallback is unavailable on this build host.")
    fd, temp_name = tempfile.mkstemp(prefix="tubedesk_curl_asset_", suffix=Path(asset["name"]).suffix)
    os.close(fd)
    temp_path = Path(temp_name)
    url = str(asset["browser_download_url"])
    command = [
        executable, "--fail", "--location", "--silent", "--show-error",
        "--proto-redir", "=https",
        "--retry", str(DOWNLOAD_MAX_ATTEMPTS - 1), "--retry-all-errors",
        "--retry-delay", str(DOWNLOAD_RETRY_BASE_SECONDS),
        "--connect-timeout", "30", "--max-time", str(timeout),
        "--max-filesize", str(max_bytes), "--output", str(temp_path), url,
    ]
    try:
        try:
            result = subprocess.run(
                command, check=False, capture_output=True, text=True,
                timeout=timeout + 60,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"curl fallback timed out after {timeout + 60}s.") from exc
        if result.returncode != 0:
            detail = (result.stderr or "").strip()
            detail = detail.split("?", 1)[0]
            raise RuntimeError(f"curl fallback exited {result.returncode}: {detail or 'no error detail'}")
        if not temp_path.is_file() or temp_path.stat().st_size != int(asset["size"]):
            actual_size = temp_path.stat().st_size if temp_path.is_file() else 0
            raise RuntimeError(
                f"curl fallback size mismatch for {asset['name']}: "
                f"expected {asset['size']} bytes, got {actual_size}"
            )
        actual_digest = _sha256_file(temp_path)
        expected_digest = _asset_digest(asset)
        if actual_digest != expected_digest:
            raise RuntimeError(
                f"curl fallback SHA-256 mismatch for {asset['name']}: "
                f"expected {expected_digest}, got {actual_digest}"
            )
        print(f"[verify] {asset['name']} SHA-256 OK via curl: {actual_digest}")
        return temp_path
    except Exception:
        _unlink_download_temp(temp_path)
        raise


def _download_asset(asset: dict, timeout: int, max_bytes: int) -> Path:
    """Stream, retry, and verify a release asset without holding it in RAM."""
    expected_size = int(asset.get("size") or 0)
    if expected_size <= 0 or expected_size > max_bytes:
        raise RuntimeError(f"Unexpected release asset size for {asset.get('name')!r}.")
    expected_digest = _asset_digest(asset)
    url = str(asset.get("browser_download_url") or "")
    if not url.startswith("https://github.com/"):
        raise RuntimeError(f"Unexpected release asset URL for {asset.get('name')!r}.")

    for attempt in range(1, DOWNLOAD_MAX_ATTEMPTS + 1):
        fd, temp_name = tempfile.mkstemp(prefix="tubedesk_asset_", suffix=Path(asset["name"]).suffix)
        temp_path = Path(temp_name)
        digest = hashlib.sha256()
        downloaded = 0
        try:
            request = urllib.request.Request(url, headers={"User-Agent": UA["User-Agent"]})
            with urllib.request.urlopen(request, timeout=timeout) as response, os.fdopen(fd, "wb") as output:
                length = response.headers.get("Content-Length")
                if length:
                    try:
                        if int(length) > max_bytes:
                            raise RuntimeError(f"Download of {asset['name']} exceeds the size limit.")
                    except ValueError:
                        pass
                while True:
                    block = response.read(1024 * 1024)
                    if not block:
                        break
                    downloaded += len(block)
                    if downloaded > max_bytes or downloaded > expected_size:
                        raise RuntimeError(f"Download of {asset['name']} exceeded its expected size.")
                    output.write(block)
                    digest.update(block)
            if downloaded != expected_size:
                raise RuntimeError(
                    f"Incomplete download for {asset['name']!r} "
                    f"(expected {expected_size}, got {downloaded} bytes)."
                )
            actual = digest.hexdigest()
            if actual != expected_digest:
                raise RuntimeError(f"SHA-256 mismatch for {asset['name']!r}.")
            print(f"[verify] {asset['name']} SHA-256 OK: {actual}")
            return temp_path
        except Exception as exc:
            try:
                os.close(fd)
            except OSError:
                pass
            _unlink_download_temp(temp_path)
            if attempt < DOWNLOAD_MAX_ATTEMPTS and _retryable_download_error(exc):
                delay = DOWNLOAD_RETRY_BASE_SECONDS * (2 ** (attempt - 1))
                print(
                    f"[download] {asset['name']} failed on attempt {attempt}/{DOWNLOAD_MAX_ATTEMPTS}: "
                    f"{_download_error_summary(exc)}; retrying in {delay}s"
                )
                time.sleep(delay)
                continue
            if _retryable_download_error(exc):
                try:
                    print(
                        f"[download] {asset['name']} exhausted {attempt} urllib attempts; "
                        "trying the curl fallback"
                    )
                    return _download_asset_with_curl(asset, timeout, max_bytes)
                except Exception as fallback_exc:
                    raise RuntimeError(
                        f"Download of {asset['name']} failed after {attempt} urllib attempts "
                        f"({_download_error_summary(exc)}); curl fallback failed "
                        f"({_download_error_summary(fallback_exc)})"
                    ) from fallback_exc
            raise


# ---------------------------------------------------------------------------
# Archive safety and extraction
# ---------------------------------------------------------------------------
def _safe_archive_member(name: str) -> bool:
    if not isinstance(name, str) or not name or "\x00" in name:
        return False
    normalized = name.replace("\\", "/")
    path = PurePosixPath(normalized)
    return (
        normalized not in ("", ".")
        and not path.is_absolute()
        and ".." not in path.parts
        and not any(":" in part for part in path.parts)
    )


def _find_7z() -> str | None:
    for name in ("7z", "7za", "7zr"):
        executable = shutil.which(name)
        if executable:
            return executable
    if os.name == "nt":
        for candidate in (
            r"C:\Program Files\7-Zip\7z.exe",
            r"C:\Program Files (x86)\7-Zip\7z.exe",
        ):
            if os.path.isfile(candidate):
                return candidate
    return None


def extract_from_7z(archive_path: str | os.PathLike, destination: str | os.PathLike) -> Path:
    """Extract a verified 7z archive after checking member paths and expansion size."""
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    try:
        import py7zr
    except ImportError as exc:
        raise RuntimeError("Install py7zr or 7-Zip to extract the mpv runtime.") from exc

    # Enumerate and validate the member table before handing the archive to any
    # extractor. The release digest is verified before this function is called.
    # Prefer 7-Zip when installed: the pinned upstream mpv archive uses BCJ2,
    # which py7zr cannot decode. Skip that failed extraction path and ensure the
    # py7zr archive handle is closed before the native extractor opens it.
    executable = _find_7z()
    with py7zr.SevenZipFile(archive_path, mode="r") as seven_zip:
        names = seven_zip.getnames()
        if not names:
            raise RuntimeError("The mpv archive is empty.")
        normalized_names = set()
        for name in names:
            if not _safe_archive_member(name):
                raise RuntimeError(f"Unsafe path in the mpv archive: {name!r}")
            key = name.replace("\\", "/").casefold()
            if key in normalized_names:
                raise RuntimeError(f"Duplicate path in the mpv archive: {name!r}")
            normalized_names.add(key)
        try:
            metadata = seven_zip.list()
            expanded = sum(max(0, int(entry.uncompressed or 0)) for entry in metadata)
        except (AttributeError, TypeError, ValueError):
            expanded = 0
        if expanded > MAX_7Z_TOTAL_BYTES:
            raise RuntimeError("The mpv archive expands beyond the configured safety limit.")
        if executable is None:
            try:
                seven_zip.extract(path=destination, targets=names)
                return destination
            except Exception as exc:
                raise RuntimeError(f"py7zr could not extract the mpv archive: {exc}") from exc
        print(f"[mpv] validated archive members; extracting with installed 7-Zip ({executable})")

    # Paths and expanded size were validated above; py7zr has closed the archive
    # before the native extractor opens it (important for Windows file locking).
    subprocess.run(
        [executable, "x", "-y", f"-o{destination}", str(archive_path)],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=600,
    )
    return destination


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _hash_tree(root: Path) -> tuple[str, dict[str, str]]:
    root = root.resolve()
    files: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise RuntimeError(f"Symbolic links are not allowed in a runtime archive: {path}")
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        if not _safe_archive_member(relative):
            raise RuntimeError(f"Unsafe extracted runtime path: {relative!r}")
        if path.stat().st_size > MAX_ARCHIVE_MEMBER_BYTES:
            raise RuntimeError(f"Extracted runtime file is unexpectedly large: {relative}")
        files[relative] = _sha256_file(path)
    if not files:
        raise RuntimeError(f"No runtime files were extracted from {root}.")
    digest = hashlib.sha256()
    for relative, file_hash in files.items():
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(file_hash.encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest(), files


def _replace_directory(source: Path, destination: Path) -> None:
    old = destination.with_name(destination.name + ".old")
    shutil.rmtree(old, ignore_errors=True)
    if destination.exists():
        os.replace(destination, old)
    try:
        os.replace(source, destination)
    except Exception:
        if old.exists() and not destination.exists():
            os.replace(old, destination)
        raise
    shutil.rmtree(old, ignore_errors=True)


# ---------------------------------------------------------------------------
# Verified local cache
# ---------------------------------------------------------------------------
def _load_cache() -> dict:
    path = DEST / CACHE_NAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _save_cache_component(component: str, record: dict) -> None:
    cache = _load_cache()
    components = cache.get("components")
    if not isinstance(components, dict):
        components = {}
    components[component] = record
    cache = {"schema": 1, "components": components}
    path = DEST / CACHE_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + f".tmp{os.getpid()}")
    temporary.write_text(json.dumps(cache, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(temporary, path)


def _verify_cached_record(
    component: str,
    release: dict,
    asset: dict,
    additional_assets: tuple[dict, ...] | None = None,
) -> dict | None:
    cache = _load_cache()
    components = cache.get("components")
    if not isinstance(components, dict):
        return None
    raw = components.get(component)
    if not isinstance(raw, dict):
        return None
    try:
        expected_digest = f"sha256:{_asset_digest(asset)}"
        if (cache.get("schema") != 1
                or raw.get("release") != str(release.get("tag_name") or "unknown")
                or raw.get("asset") != asset.get("name")
                or raw.get("asset_sha256") != expected_digest):
            return None
        if additional_assets is not None:
            expected_assets = [
                {
                    "name": item.get("name"),
                    "id": item.get("id"),
                    "size": int(item.get("size") or 0),
                    "sha256": _asset_digest(item),
                    "download_url": item.get("browser_download_url"),
                }
                for item in (asset, *additional_assets)
            ]
            if raw.get("assets") != expected_assets:
                return None
        files = raw.get("files")
        if not isinstance(files, dict) or not files:
            return None
        root = DEST.resolve()
        for relative, expected_hash in files.items():
            if not _safe_archive_member(relative) or not re.fullmatch(r"[0-9a-f]{64}", str(expected_hash)):
                return None
            path = DEST.joinpath(*PurePosixPath(relative).parts)
            if path.is_symlink() or not path.is_file():
                return None
            resolved = path.resolve()
            if os.path.commonpath((str(root), str(resolved))) != str(root):
                return None
            if _sha256_file(resolved) != expected_hash:
                return None
        return raw
    except (OSError, TypeError, ValueError, RuntimeError):
        return None


def _write_component_record(component: str, record: dict) -> None:
    _dependency_records[:] = [item for item in _dependency_records if item.get("component") != component]
    _dependency_records.append(record)


# ---------------------------------------------------------------------------
# mpv / libmpv runtime
# ---------------------------------------------------------------------------
def select_mpv_asset(release: dict) -> dict | None:
    """Select only the pinned baseline x64 runtime archive for 20261210."""
    return next((item for item in (release.get("assets") or [])
                 if isinstance(item, dict) and item.get("name") == MPV_RUNTIME_ASSET_NAME), None)


def select_mpv_dev_asset(release: dict, runtime_asset: dict) -> dict | None:
    """Find the exactly matching mpv-dev archive carrying libmpv-2.dll."""
    if runtime_asset.get("name") != MPV_RUNTIME_ASSET_NAME:
        return None
    return next((item for item in (release.get("assets") or [])
                 if isinstance(item, dict) and item.get("name") == MPV_DEV_ASSET_NAME), None)


def _verify_pinned_mpv_release(release: dict, runtime_asset: dict, dev_asset: dict) -> None:
    if release.get("id") != MPV_RELEASE_ID or str(release.get("tag_name") or "") != MPV_RELEASE_TAG:
        raise RuntimeError("The mpv release metadata no longer identifies the pinned build.")
    expected_assets = (
        (
            runtime_asset, MPV_RUNTIME_ASSET_ID, MPV_RUNTIME_ASSET_NAME,
            MPV_RUNTIME_ASSET_SIZE, MPV_RUNTIME_ASSET_SHA256,
        ),
        (
            dev_asset, MPV_DEV_ASSET_ID, MPV_DEV_ASSET_NAME,
            MPV_DEV_ASSET_SIZE, MPV_DEV_ASSET_SHA256,
        ),
    )
    for asset, asset_id, name, size, digest in expected_assets:
        expected_url = (
            f"https://github.com/shinchiro/mpv-winbuild-cmake/releases/download/"
            f"{MPV_RELEASE_TAG}/{name}"
        )
        if (asset.get("id") != asset_id
                or asset.get("name") != name
                or asset.get("size") != size
                or _asset_digest(asset) != digest
                or asset.get("browser_download_url") != expected_url):
            raise RuntimeError(f"The mpv release asset does not match the pinned archive: {name}.")


def _find_mpv_library(runtime_dir: Path) -> Path | None:
    matches = [path for path in runtime_dir.rglob("*")
               if path.is_file() and path.name.lower() in {"mpv-2.dll", "libmpv-2.dll"}]
    if not matches:
        return None
    matches.sort(key=lambda path: (path.name.lower() != "mpv-2.dll", len(path.parts), str(path).casefold()))
    return matches[0]


def _mpv_record(release: dict, asset: dict, dev_asset: dict, runtime_dir: Path) -> dict:
    library = _find_mpv_library(runtime_dir)
    if library is None or library.stat().st_size < 5_000_000:
        raise RuntimeError("The verified mpv-dev archive did not contain a usable mpv-2.dll.")
    tree_hash, files = _hash_tree(runtime_dir)
    assets = (asset, dev_asset)
    return {
        "component": "mpv / libmpv runtime",
        "release": str(release.get("tag_name") or "unknown"),
        "release_id": MPV_RELEASE_ID,
        "asset": asset["name"],
        "asset_sha256": f"sha256:{_asset_digest(asset)}",
        "assets": [
            {
                "name": item["name"],
                "id": item["id"],
                "size": int(item["size"]),
                "sha256": _asset_digest(item),
                "download_url": item["browser_download_url"],
            }
            for item in assets
        ],
        "runtime_sha256": _sha256_file(library),
        "runtime_tree_sha256": tree_hash,
        "files": {f"{MPV_RUNTIME_DIR}/{relative}": digest for relative, digest in files.items()},
        "source_revision": MPV_SOURCE_REVISION,
        "build_revision": MPV_BUILDER_REVISION,
        "source": MPV_SOURCE_URL,
        "build_source": MPV_BUILDER_SOURCE_URL,
        "corresponding_source": MPV_SOURCE_URL,
        "license": "mpv/libmpv dual-license options; exact binary license requires legal review",
    }


def fetch_mpv() -> bool:
    try:
        release = _get_json(MPV_RELEASE_API)
        if str(release.get("tag_name") or "") != MPV_RELEASE_TAG:
            raise RuntimeError(
                f"Expected mpv release tag {MPV_RELEASE_TAG}, got {release.get('tag_name')!r}."
            )
        asset = select_mpv_asset(release)
        if asset is None:
            raise RuntimeError(f"Pinned mpv x64 runtime asset was not found: {MPV_RUNTIME_ASSET_NAME}.")
        dev_asset = select_mpv_dev_asset(release, asset)
        if dev_asset is None:
            raise RuntimeError(f"No matching mpv-dev archive was found for {asset['name']}.")
        _verify_pinned_mpv_release(release, asset, dev_asset)
        cached = _verify_cached_record("mpv", release, asset, additional_assets=(dev_asset,))
        if cached:
            _write_component_record("mpv", cached)
            print("[mpv] reusing hash-verified runtime:", asset["name"], "and", dev_asset["name"])
            return True

        assets = (asset, dev_asset)
        download_paths: list[Path] = []
        try:
            for item in assets:
                print(
                    f"[mpv] API metadata: {item['name']} size={int(item['size'])} bytes "
                    f"sha256:{_asset_digest(item)}"
                )
                print(f"[mpv] downloading {item['name']} ({int(item['size']) / 1_048_576:.1f} MiB)…")
                download_paths.append(_download_asset(item, timeout=600, max_bytes=150 * 1024 * 1024))

            DEST.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="tubedesk_mpv_", dir=DEST) as temporary:
                temporary_root = Path(temporary)
                runtime_package = extract_from_7z(download_paths[0], temporary_root / "runtime-package")
                dev_package = extract_from_7z(download_paths[1], temporary_root / "development-package")
                runtime_stage = temporary_root / MPV_RUNTIME_DIR
                runtime_stage.mkdir(parents=True, exist_ok=True)
                source_root = temporary_root.resolve()

                # The regular package supplies runtime support files; its executable
                # and documentation are unnecessary for the embedded player.
                for path in sorted(runtime_package.rglob("*")):
                    if path.is_symlink():
                        raise RuntimeError(f"Symbolic links are not allowed in the mpv archive: {path}")
                    if not path.is_file():
                        continue
                    resolved = path.resolve()
                    if os.path.commonpath((str(source_root), str(resolved))) != str(source_root):
                        raise RuntimeError(f"An mpv archive member escaped its temporary extraction directory: {path}")
                    relative = path.relative_to(runtime_package)
                    if not _safe_archive_member(relative.as_posix()):
                        raise RuntimeError(f"Unsafe extracted mpv path: {relative}")
                    if path.stat().st_size > MAX_ARCHIVE_MEMBER_BYTES:
                        raise RuntimeError(f"Unexpectedly large file in the mpv runtime: {relative}")
                    if path.suffix.lower() in {".exe", ".com", ".pdf"}:
                        continue
                    target = runtime_stage / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, target)

                # Upstream keeps the embeddable libmpv binary in a separate
                # mpv-dev archive. Validate that archive, then stage only its DLL
                # (not headers or import libraries) beside the runtime tree.
                for path in sorted(dev_package.rglob("*")):
                    if path.is_symlink():
                        raise RuntimeError(f"Symbolic links are not allowed in the mpv-dev archive: {path}")
                    if not path.is_file():
                        continue
                    resolved = path.resolve()
                    if os.path.commonpath((str(source_root), str(resolved))) != str(source_root):
                        raise RuntimeError(f"An mpv-dev archive member escaped its temporary extraction directory: {path}")
                    relative = path.relative_to(dev_package)
                    if not _safe_archive_member(relative.as_posix()):
                        raise RuntimeError(f"Unsafe extracted mpv-dev path: {relative}")
                    if path.stat().st_size > MAX_ARCHIVE_MEMBER_BYTES:
                        raise RuntimeError(f"Unexpectedly large file in the mpv-dev archive: {relative}")

                dev_library = _find_mpv_library(dev_package)
                if dev_library is None or dev_library.stat().st_size < 5_000_000:
                    raise RuntimeError("The matching mpv-dev archive did not contain a usable mpv-2.dll.")
                for path in runtime_stage.rglob("*"):
                    if path.is_file() and path.name.lower() in {"mpv-2.dll", "libmpv-2.dll"}:
                        path.unlink()
                shutil.copy2(dev_library, runtime_stage / dev_library.name)

                staged_library = _find_mpv_library(runtime_stage)
                if staged_library is None or staged_library.stat().st_size < 5_000_000:
                    raise RuntimeError("The staged mpv runtime does not contain mpv-2.dll or libmpv-2.dll.")
                _hash_tree(runtime_stage)
                final_runtime = DEST / MPV_RUNTIME_DIR
                _replace_directory(runtime_stage, final_runtime)

            record = _mpv_record(release, asset, dev_asset, DEST / MPV_RUNTIME_DIR)
            _save_cache_component("mpv", record)
            _write_component_record("mpv", record)
            print("[mpv] ->", DEST / MPV_RUNTIME_DIR, "(including the matching mpv-dev library and runtime dependencies)")
            return True
        finally:
            for download_path in download_paths:
                _unlink_download_temp(download_path)
    except Exception as exc:
        print("[mpv] download/extraction failed:", exc)
        return False


# ---------------------------------------------------------------------------
# FFmpeg / FFprobe
# ---------------------------------------------------------------------------
def select_ffmpeg_asset(release: dict) -> dict | None:
    return next((item for item in (release.get("assets") or [])
                 if isinstance(item, dict) and item.get("name") == FFMPEG_ASSET_NAME), None)


def _verify_pinned_ffmpeg_release(release: dict, asset: dict) -> None:
    if release.get("id") != FFMPEG_RELEASE_ID or release.get("tag_name") != "latest":
        raise RuntimeError("The FFmpeg release metadata no longer identifies the pinned build.")
    if (asset.get("id") != FFMPEG_ASSET_ID
            or asset.get("name") != FFMPEG_ASSET_NAME
            or asset.get("size") != FFMPEG_ASSET_SIZE
            or _asset_digest(asset) != FFMPEG_ASSET_SHA256
            or asset.get("browser_download_url") != FFMPEG_DOWNLOAD_URL):
        raise RuntimeError("The FFmpeg release asset does not match the pinned binary and SHA-256.")


def _check_pe_executable(path: Path) -> None:
    with path.open("rb") as executable:
        if executable.read(2) != b"MZ":
            raise RuntimeError(f"The extracted runtime is not a Windows PE executable: {path.name}")


def _check_ffmpeg_version() -> str:
    if os.name != "nt":
        return "Version check skipped on non-Windows build host"
    result = subprocess.run([str(DEST / "ffmpeg.exe"), "-version"], check=True,
                            capture_output=True, text=True, timeout=45)
    lines = (result.stdout or "").splitlines()
    version = lines[0] if lines else ""
    configuration = next((line for line in lines if line.startswith("configuration:")), "")
    if version != FFMPEG_VERSION:
        raise RuntimeError(f"ffmpeg.exe version differs from the pinned build: {version!r}.")
    if not all(flag in configuration for flag in ("--enable-gpl", "--enable-version3")):
        raise RuntimeError("ffmpeg.exe does not report the expected GPLv3-enabled configuration.")
    probe = subprocess.run([str(DEST / "ffprobe.exe"), "-version"], check=True,
                           capture_output=True, text=True, timeout=45)
    probe_version = (probe.stdout or "").splitlines()
    if not probe_version or not probe_version[0].startswith(f"ffprobe version {FFMPEG_VERSION_PREFIX} "):
        raise RuntimeError("ffprobe.exe version differs from the pinned FFmpeg build.")
    return version


def fetch_ffmpeg() -> bool:
    names = ("ffmpeg.exe", "ffprobe.exe")
    try:
        release = _get_json(FFMPEG_RELEASE_API)
        asset = select_ffmpeg_asset(release)
        if asset is None:
            raise RuntimeError("No 64-bit GPL FFmpeg release asset was found.")
        _verify_pinned_ffmpeg_release(release, asset)
        cached = _verify_cached_record("ffmpeg", release, asset)
        if (cached
                and cached.get("version") == FFMPEG_VERSION
                and cached.get("source_revision") == FFMPEG_SOURCE_REVISION
                and cached.get("build_revision") == FFMPEG_BUILDER_REVISION
                and all(name in cached.get("files", {}) for name in names)):
            _write_component_record("ffmpeg", cached)
            print("[ffmpeg] reusing hash-verified runtime:", asset["name"])
            return True

        print(f"[ffmpeg] downloading {asset['name']} ({int(asset['size']) / 1_048_576:.1f} MiB)…")
        download_path = _download_asset(asset, timeout=900, max_bytes=300 * 1024 * 1024)
        try:
            DEST.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="tubedesk_ffmpeg_", dir=DEST) as temporary:
                staged: dict[str, Path] = {}
                with zipfile.ZipFile(download_path) as archive:
                    matches = {name: [] for name in names}
                    for member in archive.infolist():
                        normalized = member.filename.replace("\\", "/")
                        base = os.path.basename(normalized).lower()
                        if base in matches and "/bin/" in normalized.lower() and _safe_archive_member(normalized):
                            matches[base].append(member)
                    for name in names:
                        if len(matches[name]) != 1:
                            raise RuntimeError(f"FFmpeg archive must contain exactly one bin/{name}.")
                        member = matches[name][0]
                        if member.file_size <= 1_000_000 or member.file_size > MAX_ARCHIVE_MEMBER_BYTES:
                            raise RuntimeError(f"Unexpected FFmpeg file size in archive: {member.filename}")
                        target = Path(temporary) / name
                        with archive.open(member) as source, target.open("wb") as output:
                            shutil.copyfileobj(source, output, length=1024 * 1024)
                        if target.stat().st_size != member.file_size:
                            raise RuntimeError(f"Incomplete extraction of {member.filename}.")
                        _check_pe_executable(target)
                        staged[name] = target

                for name, source in staged.items():
                    os.replace(source, DEST / name)

            version = _check_ffmpeg_version()
            files = {name: _sha256_file(DEST / name) for name in names}
            tree_hash = hashlib.sha256("".join(f"{name}:{files[name]}\n" for name in sorted(files)).encode()).hexdigest()
            record = {
                "component": "FFmpeg / FFprobe",
                "release": str(release["tag_name"]),
                "release_id": FFMPEG_RELEASE_ID,
                "asset": asset["name"],
                "asset_id": FFMPEG_ASSET_ID,
                "asset_size": FFMPEG_ASSET_SIZE,
                "asset_sha256": str(asset["digest"]),
                "runtime_sha256": files["ffmpeg.exe"],
                "runtime_tree_sha256": tree_hash,
                "files": files,
                "version": version,
                "source_revision": FFMPEG_SOURCE_REVISION,
                "build_revision": FFMPEG_BUILDER_REVISION,
                "source": FFMPEG_SOURCE_URL,
                "build_source": FFMPEG_BUILDER_SOURCE_URL,
                "corresponding_source": FFMPEG_SOURCE_URL,
                "license": "GPL-3.0-or-later (--enable-gpl --enable-version3)",
                "download_url": FFMPEG_DOWNLOAD_URL,
                "version": version,
            }
            _save_cache_component("ffmpeg", record)
            _write_component_record("ffmpeg", record)
            print("[ffmpeg] ->", DEST / "ffmpeg.exe", "and", DEST / "ffprobe.exe")
            return True
        finally:
            _unlink_download_temp(download_path)
    except Exception as exc:
        print("[ffmpeg] download/verification failed:", exc)
        return False


def write_dependency_manifest() -> Path:
    path = DEST / DEPENDENCY_MANIFEST_NAME
    lines = [
        "TubeDesk Windows runtime dependency manifest",
        "==============================================",
        "",
        "The release assets were resolved from upstream GitHub metadata and their published SHA-256 digests were verified.",
        "Runtime hashes cover the libmpv runtime tree and both FFmpeg executables.",
        "Review THIRD_PARTY_NOTICES.md and the licenses/ directory before redistribution.",
        "",
    ]
    for record in _dependency_records:
        lines.append(f"Component: {record.get('component', 'unknown')}")
        if record.get("assets"):
            for asset in record["assets"]:
                lines.append(f"  asset: {asset.get('name', 'unknown')}")
                if asset.get("id") is not None:
                    lines.append(f"    asset_id: {asset['id']}")
                if asset.get("download_url"):
                    lines.append(f"    download_url: {asset['download_url']}")
                lines.append(f"    size: {asset.get('size', 'unknown')} bytes")
                lines.append(f"    sha256: {asset.get('sha256', 'unknown')}")
        else:
            for key in ("asset", "asset_id", "asset_size", "asset_sha256", "download_url"):
                if record.get(key):
                    lines.append(f"  {key}: {record[key]}")
        for key in (
            "release", "release_id", "runtime_sha256", "runtime_tree_sha256", "version",
            "source_revision", "build_revision", "source", "build_source",
            "corresponding_source", "license",
        ):
            if record.get(key):
                lines.append(f"  {key}: {record[key]}")
        lines.append("")
    if not _dependency_records:
        lines.append("No runtime dependency records were generated.")
    path.write_text("\n".join(lines), encoding="utf-8")
    print("[manifest] ->", path)
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", nargs="?", type=Path, default=DEFAULT_DEST,
                        help="directory in which to stage the Windows runtime files")
    args = parser.parse_args(argv)

    global DEST
    DEST = args.destination.expanduser().resolve()
    DEST.mkdir(parents=True, exist_ok=True)
    _dependency_records.clear()

    mpv_ok = fetch_mpv()
    ffmpeg_ok = fetch_ffmpeg()
    if mpv_ok and ffmpeg_ok:
        write_dependency_manifest()
    print("RESULT:", "mpv ok" if mpv_ok else "MPV FAILED", "|",
          "ffmpeg ok" if ffmpeg_ok else "FFMPEG FAILED")
    return 0 if mpv_ok and ffmpeg_ok else 1


if __name__ == "__main__":
    sys.exit(main())
