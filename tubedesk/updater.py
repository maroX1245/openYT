"""Secure GitHub Releases update checks and staged update downloads.

The installed build downloads only version-matched TubeDesk release assets from
this repository, requires GitHub's SHA-256 asset digest, and never executes an
asset until the user confirms the installer action. Portable updates are staged
beside user data for manual replacement; the running application directory is
never overwritten.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import struct
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urljoin, urlsplit

import requests

from . import utils

logger = logging.getLogger(__name__)

REPOSITORY = "maroX1245/openYT"
API_URL = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
RELEASES_URL = f"https://github.com/{REPOSITORY}/releases"
INSTALLER_MARKER = "tubedesk-installed.marker"
CHECK_INTERVAL_SECONDS = 24 * 60 * 60
MAX_INSTALLER_BYTES = 350 * 1024 * 1024
MAX_PORTABLE_BYTES = 500 * 1024 * 1024
MAX_EXTRACTED_BYTES = 2 * 1024 * 1024 * 1024
MAX_ARCHIVE_FILES = 20_000
MAX_RELEASE_METADATA_BYTES = 2 * 1024 * 1024
_DOWNLOAD_CHUNK = 256 * 1024
_VERSION_RE = re.compile(r"^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_GITHUB_ASSET_HOSTS = {"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}


class UpdateError(RuntimeError):
    """User-safe update error; messages must not contain credentials or signed URLs."""


class UpdateCanceled(UpdateError):
    """Raised when the user cancels an update download."""


@dataclass(frozen=True)
class ReleaseAsset:
    name: str
    url: str
    size: int
    sha256: str


@dataclass(frozen=True)
class ReleaseInfo:
    tag_name: str
    version: str
    version_tuple: tuple[int, int, int]
    html_url: str
    body: str
    published_at: str
    assets: tuple[ReleaseAsset, ...]

    def asset_for(self, install_type: str) -> ReleaseAsset:
        if install_type == "installer":
            name = f"TubeDesk-Setup-{self.version}-win64.exe"
        elif install_type == "portable":
            name = f"TubeDesk-{self.version}-win64-portable.zip"
        else:
            raise UpdateError("Updates are available only for installed or portable Windows builds.")
        asset = next((item for item in self.assets if item.name == name), None)
        if asset is None:
            raise UpdateError(f"The latest release is missing the expected {name} asset.")
        return asset

    def to_dict(self) -> dict:
        return {
            "tag_name": self.tag_name,
            "html_url": self.html_url,
            "body": self.body[:12_000],
            "published_at": self.published_at,
            "assets": [
                {"name": item.name, "browser_download_url": item.url, "size": item.size, "digest": f"sha256:{item.sha256}"}
                for item in self.assets
            ],
        }


def parse_stable_version(tag_name: str) -> tuple[str, tuple[int, int, int]]:
    """Parse an exact stable ``vMAJOR.MINOR.PATCH`` tag without leading zeroes."""
    match = _VERSION_RE.fullmatch(str(tag_name or ""))
    if match is None:
        raise UpdateError("GitHub returned a release tag that is not an exact stable semantic version.")
    parts = tuple(int(part) for part in match.groups())
    return ".".join(str(part) for part in parts), parts


def is_newer_version(candidate: str | tuple[int, int, int], current: str | tuple[int, int, int]) -> bool:
    """Compare stable semantic versions numerically (not lexicographically)."""
    def as_tuple(value):
        if not isinstance(value, str):
            return tuple(value)
        tag = value if value.startswith("v") else f"v{value}"
        return parse_stable_version(tag)[1]

    return as_tuple(candidate) > as_tuple(current)


def _expected_asset_names(version: str) -> set[str]:
    return {
        f"TubeDesk-Setup-{version}-win64.exe",
        f"TubeDesk-{version}-win64-portable.zip",
    }


def _is_loopback_url(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme == "http" and parts.hostname in {"127.0.0.1", "localhost", "::1"}


def _validate_api_url(url: str, allow_loopback_http: bool = False) -> None:
    parts = urlsplit(url)
    if allow_loopback_http and _is_loopback_url(url):
        return
    if (parts.scheme != "https" or parts.hostname != "api.github.com"
            or parts.username or parts.password or parts.port not in (None, 443)
            or parts.path != f"/repos/{REPOSITORY}/releases/latest"
            or parts.query or parts.fragment):
        raise UpdateError("The update service URL is not the official HTTPS GitHub Releases endpoint.")


def _validate_asset_url(url: str, expected_name: str, tag: str, allow_loopback_http: bool = False) -> None:
    parts = urlsplit(url)
    decoded_path = unquote(parts.path)
    expected_path = f"/{REPOSITORY}/releases/download/{tag}/{expected_name}"
    if allow_loopback_http and _is_loopback_url(url):
        if parts.username or parts.password or parts.fragment:
            raise UpdateError("The test asset URL is malformed.")
        return
    if (parts.scheme != "https" or parts.hostname != "github.com"
            or parts.username or parts.password or parts.port not in (None, 443)
            or decoded_path != expected_path or parts.query or parts.fragment):
        raise UpdateError(f"The release asset URL for {expected_name} is not an official repository download.")


def _validate_final_download_url(url: str, allow_loopback_http: bool = False) -> None:
    parts = urlsplit(url)
    if allow_loopback_http and _is_loopback_url(url):
        if parts.username or parts.password or parts.fragment:
            raise UpdateError("The test asset URL is malformed.")
        return
    if (parts.scheme != "https" or parts.hostname not in _GITHUB_ASSET_HOSTS
            or parts.username or parts.password or parts.port not in (None, 443) or parts.fragment):
        raise UpdateError("The update download redirected to an untrusted host; the file was rejected.")


def _open_asset_response(session, url: str, *, allow_loopback_http: bool = False):
    """Follow only a small number of redirects that stay on approved HTTPS hosts."""
    current_url = url
    for redirect_count in range(6):
        _validate_final_download_url(current_url, allow_loopback_http=allow_loopback_http)
        try:
            response = session.get(
                current_url, stream=True, allow_redirects=False, timeout=(5, 15),
            )
        except requests.RequestException as exc:
            raise UpdateError(f"Update download failed ({type(exc).__name__}).") from exc

        if response.status_code not in (301, 302, 303, 307, 308):
            response_url = str(getattr(response, "url", current_url) or current_url)
            try:
                _validate_final_download_url(response_url, allow_loopback_http=allow_loopback_http)
            except UpdateError:
                close = getattr(response, "close", None)
                if callable(close):
                    close()
                raise
            return response

        location = str(response.headers.get("Location") or "").strip()
        close = getattr(response, "close", None)
        if callable(close):
            close()
        if not location:
            raise UpdateError("The update download returned an invalid redirect without a destination.")
        if redirect_count == 5:
            raise UpdateError("The update download redirected too many times.")
        current_url = urljoin(current_url, location)
        _validate_final_download_url(current_url, allow_loopback_http=allow_loopback_http)
    raise UpdateError("The update download redirected too many times.")


def parse_release_payload(payload: dict, *, allow_loopback_http: bool = False) -> ReleaseInfo:
    """Validate the release tag, official links, asset names, sizes, and digests."""
    if not isinstance(payload, dict):
        raise UpdateError("GitHub returned invalid release metadata.")
    if payload.get("draft") is True or payload.get("prerelease") is True:
        raise UpdateError("GitHub returned a draft or prerelease instead of the latest stable release.")
    tag_name = payload.get("tag_name")
    version, version_tuple = parse_stable_version(tag_name)
    html_url = str(payload.get("html_url") or "")
    expected_release_url = f"{RELEASES_URL}/tag/{tag_name}"
    if html_url != expected_release_url:
        raise UpdateError("GitHub returned a release page outside the official TubeDesk repository.")

    assets_raw = payload.get("assets")
    if not isinstance(assets_raw, list):
        raise UpdateError("GitHub returned an invalid release asset list.")
    expected_names = _expected_asset_names(version)
    assets: list[ReleaseAsset] = []
    seen: set[str] = set()
    for raw in assets_raw:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "")
        if name not in expected_names:
            continue
        if name in seen:
            raise UpdateError(f"GitHub returned duplicate release assets named {name}.")
        seen.add(name)
        try:
            size = int(raw.get("size") or 0)
        except (TypeError, ValueError, OverflowError) as exc:
            raise UpdateError(f"GitHub returned an invalid size for {name}.") from exc
        maximum = MAX_INSTALLER_BYTES if name.endswith(".exe") else MAX_PORTABLE_BYTES
        if size <= 0 or size > maximum:
            raise UpdateError(f"GitHub returned an unsafe size for {name}.")
        digest = str(raw.get("digest") or "").strip().lower()
        if digest.startswith("sha256:"):
            digest = digest.split(":", 1)[1]
        if not _SHA256_RE.fullmatch(digest):
            raise UpdateError(f"GitHub did not publish a valid SHA-256 digest for {name}.")
        url = str(raw.get("browser_download_url") or "")
        _validate_asset_url(url, name, tag_name, allow_loopback_http=allow_loopback_http)
        assets.append(ReleaseAsset(name=name, url=url, size=size, sha256=digest))

    missing = expected_names - seen
    if missing:
        raise UpdateError("GitHub release is missing required TubeDesk assets: " + ", ".join(sorted(missing)))

    return ReleaseInfo(
        tag_name=tag_name,
        version=version,
        version_tuple=version_tuple,
        html_url=html_url,
        body=str(payload.get("body") or "")[:12_000],
        published_at=str(payload.get("published_at") or ""),
        assets=tuple(assets),
    )


class GithubReleaseClient:
    """Read the latest stable release using ETag caching and bounded timeouts."""

    def __init__(self, session=None, *, api_url: str = API_URL, allow_loopback_http: bool = False):
        _validate_api_url(api_url, allow_loopback_http=allow_loopback_http)
        self._owns_session = session is None
        self.session = session if session is not None else requests.Session()
        self.api_url = api_url
        self.allow_loopback_http = allow_loopback_http

    def close(self) -> None:
        if self._owns_session:
            self.session.close()
            self._owns_session = False

    def fetch_latest(self, *, etag: str = "", cached: ReleaseInfo | None = None) -> tuple[ReleaseInfo, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": f"TubeDesk-Updater/{utils.APP_VERSION}",
        }
        if etag:
            headers["If-None-Match"] = etag
        try:
            response = self.session.get(
                self.api_url, headers=headers, timeout=(5, 12),
                stream=True, allow_redirects=False,
            )
        except requests.RequestException as exc:
            raise UpdateError(f"Couldn't reach GitHub to check for updates ({type(exc).__name__}).") from exc
        try:
            with response:
                response_url = str(getattr(response, "url", self.api_url) or self.api_url)
                if response_url != self.api_url:
                    raise UpdateError("The GitHub update check redirected to an untrusted URL.")
                if response.status_code == 304:
                    if cached is None:
                        raise UpdateError("GitHub returned a cached response, but no saved release metadata is available.")
                    return cached, etag
                if response.status_code == 403:
                    remaining = response.headers.get("X-RateLimit-Remaining")
                    if remaining == "0":
                        raise UpdateError("GitHub's update-check rate limit was reached. Try again later.")
                    raise UpdateError("GitHub denied the update check. Try again later.")
                if response.status_code != 200:
                    raise UpdateError(f"GitHub update check failed (HTTP {response.status_code}).")
                content_length = response.headers.get("Content-Length")
                if content_length:
                    try:
                        declared_size = int(content_length)
                    except ValueError as exc:
                        raise UpdateError("GitHub returned an invalid update metadata size.") from exc
                    if declared_size < 0 or declared_size > MAX_RELEASE_METADATA_BYTES:
                        raise UpdateError("GitHub update metadata exceeded the allowed size.")
                chunks = []
                total = 0
                for chunk in response.iter_content(chunk_size=64 * 1024):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > MAX_RELEASE_METADATA_BYTES:
                        raise UpdateError("GitHub update metadata exceeded the allowed size.")
                    chunks.append(chunk)
                try:
                    payload = json.loads(b"".join(chunks))
                except (ValueError, UnicodeDecodeError) as exc:
                    raise UpdateError("GitHub returned unreadable update metadata.") from exc
                release = parse_release_payload(payload, allow_loopback_http=self.allow_loopback_http)
                return release, str(response.headers.get("ETag") or "")
        except requests.RequestException as exc:
            raise UpdateError(f"Couldn't read GitHub update metadata ({type(exc).__name__}).") from exc


def installation_type(executable: str | os.PathLike | None = None, *, frozen: bool | None = None) -> str:
    """Return ``source``, ``installer``, or ``portable`` without guessing paths."""
    if frozen is None:
        frozen = bool(getattr(sys, "frozen", False))
    if not frozen:
        return "source"
    executable_path = Path(executable or sys.executable).resolve()
    marker = executable_path.parent / INSTALLER_MARKER
    return "installer" if marker.is_file() else "portable"


def verify_download(path: str | os.PathLike, asset: ReleaseAsset) -> bool:
    """Recheck the complete file before it can be opened or staged."""
    target = Path(path)
    if not target.is_file() or target.is_symlink() or target.stat().st_size != asset.size:
        return False
    digest = hashlib.sha256()
    with target.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest() == asset.sha256


def download_asset(
    asset: ReleaseAsset,
    *,
    tag_name: str,
    install_type: str,
    destination_dir: str | os.PathLike | None = None,
    session=None,
    cancel_event: threading.Event | None = None,
    progress_callback=None,
    allow_loopback_http: bool = False,
) -> Path:
    """Stream one expected release asset to disk and require size + SHA-256 match."""
    expected_name = (
        f"TubeDesk-Setup-{tag_name[1:]}-win64.exe" if install_type == "installer"
        else f"TubeDesk-{tag_name[1:]}-win64-portable.zip" if install_type == "portable"
        else ""
    )
    if not expected_name or asset.name != expected_name:
        raise UpdateError("The selected update asset does not match this installation type and version.")
    version, _ = parse_stable_version(tag_name)
    _validate_asset_url(asset.url, expected_name, tag_name, allow_loopback_http=allow_loopback_http)
    if asset.size <= 0 or asset.size > (MAX_INSTALLER_BYTES if install_type == "installer" else MAX_PORTABLE_BYTES):
        raise UpdateError("The update asset size is outside the allowed limit.")
    if not _SHA256_RE.fullmatch(asset.sha256):
        raise UpdateError("The update asset does not have a valid SHA-256 digest.")
    if cancel_event is not None and cancel_event.is_set():
        raise UpdateCanceled("Update download canceled.")

    directory = Path(destination_dir) if destination_dir else utils.app_data_dir() / "updates" / version
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / expected_name
    if destination.exists():
        existing_is_valid = verify_download(destination, asset)
        if cancel_event is not None and cancel_event.is_set():
            raise UpdateCanceled("Update download canceled.")
        if existing_is_valid:
            if progress_callback:
                progress_callback(asset.size, asset.size)
            if cancel_event is not None and cancel_event.is_set():
                raise UpdateCanceled("Update download canceled.")
            return destination
        raise UpdateError("A file with this update name already exists but failed integrity verification.")

    fd, temp_name = tempfile.mkstemp(prefix=".tubedesk-update-", suffix=".part", dir=directory)
    temp_path = Path(temp_name)
    digest = hashlib.sha256()
    downloaded = 0
    owns_session = session is None
    transfer = session if session is not None else requests.Session()
    try:
        response = _open_asset_response(
            transfer, asset.url, allow_loopback_http=allow_loopback_http,
        )
        with response:
            if response.status_code != 200:
                raise UpdateError(f"Update download failed (HTTP {response.status_code}).")
            content_length = response.headers.get("Content-Length")
            if content_length:
                try:
                    declared_size = int(content_length)
                except ValueError as exc:
                    raise UpdateError("The server returned an invalid update size.") from exc
                if declared_size != asset.size:
                    raise UpdateError("The server's update size does not match the release metadata.")
            with os.fdopen(fd, "wb") as output:
                fd = -1
                for chunk in response.iter_content(chunk_size=_DOWNLOAD_CHUNK):
                    if cancel_event is not None and cancel_event.is_set():
                        raise UpdateCanceled("Update download canceled.")
                    if not chunk:
                        continue
                    downloaded += len(chunk)
                    if downloaded > asset.size:
                        raise UpdateError("The update download exceeded the release asset size.")
                    output.write(chunk)
                    digest.update(chunk)
                    if progress_callback:
                        try:
                            progress_callback(downloaded, asset.size)
                        except Exception:
                            logger.debug("Update progress callback failed", exc_info=True)
            if cancel_event is not None and cancel_event.is_set():
                raise UpdateCanceled("Update download canceled.")
            if downloaded != asset.size:
                raise UpdateError("The update download was incomplete. Check your connection and try again.")
            if digest.hexdigest() != asset.sha256:
                raise UpdateError("The update failed its SHA-256 integrity check and was discarded.")
        if cancel_event is not None and cancel_event.is_set():
            raise UpdateCanceled("Update download canceled.")
        os.replace(temp_path, destination)
        return destination
    except UpdateError:
        raise
    except requests.RequestException as exc:
        raise UpdateError(f"Update download failed ({type(exc).__name__}).") from exc
    except OSError as exc:
        raise UpdateError(f"The update could not be saved ({type(exc).__name__}).") from exc
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            logger.warning("Could not remove an incomplete update download temp file")
        if owns_session:
            transfer.close()


def _safe_zip_member(info: zipfile.ZipInfo) -> str:
    name = info.filename.replace("\\", "/")
    path = PurePosixPath(name)
    if (not name or path.is_absolute() or ".." in path.parts
            or any(":" in part for part in path.parts) or "\x00" in name):
        raise UpdateError("The portable update archive contains an unsafe path.")
    mode = (info.external_attr >> 16) & 0xFFFF
    if (mode & 0o170000) == 0o120000:
        raise UpdateError("The portable update archive contains a symbolic link.")
    return path.as_posix()


def _pe_machine(path: Path) -> int:
    with path.open("rb") as executable:
        header = executable.read(64)
        if len(header) < 64 or header[:2] != b"MZ":
            raise UpdateError("The staged TubeDesk executable is not a valid Windows application.")
        offset = struct.unpack_from("<I", header, 0x3C)[0]
        if offset < 64 or offset + 6 > path.stat().st_size:
            raise UpdateError("The staged TubeDesk executable has an invalid PE header.")
        executable.seek(offset)
        if executable.read(4) != b"PE\0\0":
            raise UpdateError("The staged TubeDesk executable has an invalid PE signature.")
        machine = executable.read(2)
        if len(machine) != 2:
            raise UpdateError("The staged TubeDesk executable has a truncated PE header.")
        return struct.unpack("<H", machine)[0]


def stage_portable_update(
    archive_path: str | os.PathLike,
    *,
    version: str,
    updates_dir: str | os.PathLike | None = None,
) -> Path:
    """Safely extract a verified portable ZIP into a new user-data staging folder.

    The running installation is never modified. Users replace their portable
    folder manually after closing TubeDesk; this avoids replacing loaded DLLs.
    """
    normalized_version, _ = parse_stable_version(f"v{version}")
    source = Path(archive_path)
    if not source.is_file() or source.is_symlink():
        raise UpdateError("The portable update ZIP is missing or invalid.")
    root = Path(updates_dir) if updates_dir else utils.app_data_dir() / "updates"
    root.mkdir(parents=True, exist_ok=True)
    destination = root / f"TubeDesk-{normalized_version}-portable-stage-{uuid.uuid4().hex[:8]}"
    destination.mkdir(parents=False, exist_ok=False)
    extracted_total = 0
    names: set[str] = set()
    try:
        with zipfile.ZipFile(source) as archive:
            infos = archive.infolist()
            if not infos or len(infos) > MAX_ARCHIVE_FILES:
                raise UpdateError("The portable update ZIP has an invalid file count.")
            for info in infos:
                name = _safe_zip_member(info)
                key = name.casefold()
                if key in names:
                    raise UpdateError("The portable update ZIP contains duplicate paths.")
                names.add(key)
                if info.is_dir():
                    continue
                extracted_total += info.file_size
                if info.file_size < 0 or extracted_total > MAX_EXTRACTED_BYTES:
                    raise UpdateError("The portable update expands beyond the allowed size.")
            bad_member = archive.testzip()
            if bad_member is not None:
                raise UpdateError("The portable update ZIP failed its CRC check.")
            normalized_names = {name.casefold() for name in names}
            required_roots = {"tubedesk.exe", "third_party_notices.md", "dependency_sources.txt"}
            if not required_roots.issubset(normalized_names):
                raise UpdateError("The portable update is missing required TubeDesk files.")
            basenames = {PurePosixPath(name).name.casefold() for name in names}
            if not {"ffmpeg.exe", "ffprobe.exe"}.issubset(basenames):
                raise UpdateError("The portable update is missing FFmpeg or FFprobe.")
            if not {"mpv-2.dll", "libmpv-2.dll"}.intersection(basenames):
                raise UpdateError("The portable update is missing the mpv runtime.")
            for info in infos:
                name = _safe_zip_member(info)
                if info.is_dir():
                    (destination / Path(*PurePosixPath(name).parts)).mkdir(parents=True, exist_ok=True)
                    continue
                target = destination / Path(*PurePosixPath(name).parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as incoming, target.open("xb") as outgoing:
                    shutil.copyfileobj(incoming, outgoing, length=1024 * 1024)
            executable = destination / "TubeDesk.exe"
            if _pe_machine(executable) != 0x8664:
                raise UpdateError("The portable update is not a Windows x64 application.")
        return destination
    except (zipfile.BadZipFile, OSError, RuntimeError) as exc:
        shutil.rmtree(destination, ignore_errors=True)
        if isinstance(exc, UpdateError):
            raise
        raise UpdateError("The portable update could not be staged safely.") from exc


class UpdateManager:
    """Persist ETag/check state and perform safe latest-release operations."""

    def __init__(self, current_version: str, *, state_path: str | os.PathLike | None = None, client=None):
        self.current_version, self.current_tuple = parse_stable_version(f"v{current_version}")
        self.state_path = Path(state_path) if state_path else utils.app_data_dir() / "update_state.json"
        self.client = client or GithubReleaseClient()
        self._lock = threading.RLock()
        self._state = self._load_state()
        self._release = self._cached_release(self._state.get("release"))

    def _load_state(self) -> dict:
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except (OSError, ValueError, TypeError):
            return {}

    def _save_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.state_path.with_suffix(self.state_path.suffix + f".tmp{os.getpid()}")
        temporary.write_text(json.dumps(self._state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, self.state_path)

    def close(self) -> None:
        """Close the owned HTTP session after all updater workers have stopped."""
        close = getattr(self.client, "close", None)
        if callable(close):
            close()

    @staticmethod
    def _cached_release(raw) -> ReleaseInfo | None:
        if not isinstance(raw, dict):
            return None
        try:
            return parse_release_payload(raw, allow_loopback_http=_payload_uses_loopback(raw))
        except UpdateError:
            return None

    @property
    def state(self) -> dict:
        with self._lock:
            return dict(self._state)

    @property
    def release(self) -> ReleaseInfo | None:
        return self._release

    def check_due(self, now: float | None = None) -> bool:
        timestamp = float(now if now is not None else time.time())
        try:
            last = float(self._state.get("last_check_at") or 0)
        except (TypeError, ValueError, OverflowError):
            last = 0
        return timestamp - last >= CHECK_INTERVAL_SECONDS

    def check_for_updates(self, *, force: bool = True, now: float | None = None) -> ReleaseInfo | None:
        """Check once, persist outcome and return validated metadata (or cached metadata)."""
        timestamp = float(now if now is not None else time.time())
        with self._lock:
            if not force and not self.check_due(timestamp):
                return self._release
            etag = str(self._state.get("etag") or "")
            cached = self._release
            self._state["last_check_at"] = timestamp
            self._state["last_status"] = "Checking…"
            self._state.pop("last_error", None)
            self._save_state()

        # Do not hold the state lock during DNS, TLS, or GitHub response waits;
        # settings/status reads remain immediate while the request is in flight.
        try:
            release, new_etag = self.client.fetch_latest(etag=etag, cached=cached)
        except UpdateError as exc:
            with self._lock:
                self._state["last_status"] = "Check failed"
                self._state["last_error"] = str(exc)[:300]
                self._save_state()
            raise
        except OSError as exc:
            with self._lock:
                self._state["last_status"] = "Check failed"
                self._state["last_error"] = f"Could not save update state ({type(exc).__name__})."
            raise UpdateError("Could not save update-check state.") from exc

        with self._lock:
            self._release = release
            self._state["release"] = release.to_dict()
            self._state["etag"] = new_etag or etag
            self._state["latest_version"] = release.version
            self._state["last_status"] = "Update available" if self.update_available(release) else "Up to date"
            self._state.pop("last_error", None)
            self._save_state()
        return release

    def check_latest_uncached(self) -> ReleaseInfo:
        """Fetch a fresh 200 response without trusting a saved ETag/cache.

        Used immediately before executing an installer or staging a portable
        package so a modified local update-state file cannot establish trust.
        """
        timestamp = time.time()
        with self._lock:
            self._state["last_status"] = "Checking official release metadata…"
            self._state.pop("last_error", None)
            self._save_state()
        try:
            release, etag = self.client.fetch_latest(etag="", cached=None)
        except UpdateError as exc:
            with self._lock:
                self._state["last_status"] = "Check failed"
                self._state["last_error"] = str(exc)[:300]
                self._save_state()
            raise
        except OSError as exc:
            with self._lock:
                self._state["last_status"] = "Check failed"
                self._state["last_error"] = f"Could not save update state ({type(exc).__name__})."
            raise UpdateError("Could not save update-check state.") from exc
        with self._lock:
            self._release = release
            self._state["release"] = release.to_dict()
            self._state["etag"] = etag
            self._state["latest_version"] = release.version
            self._state["last_check_at"] = timestamp
            self._state["last_status"] = "Update available" if self.update_available(release) else "Up to date"
            self._state.pop("last_error", None)
            self._save_state()
        return release

    def update_available(self, release: ReleaseInfo | None = None) -> bool:
        candidate = release or self._release
        return bool(candidate and is_newer_version(candidate.version_tuple, self.current_tuple))

    def was_notified(self, version: str) -> bool:
        return self._state.get("notified_version") == version

    def remember_notification(self, version: str, *, dismissed: bool = False) -> None:
        with self._lock:
            self._state["notified_version"] = version
            if dismissed:
                self._state["dismissed_version"] = version
            self._save_state()

    def record_download(self, release: ReleaseInfo, asset: ReleaseAsset, kind: str, path: Path) -> None:
        with self._lock:
            self._state["pending_update"] = {
                "version": release.version,
                "tag_name": release.tag_name,
                "asset_name": asset.name,
                "sha256": asset.sha256,
                "size": asset.size,
                "kind": kind,
                "path": str(path),
            }
            self._state["last_status"] = "Update downloaded and verified"
            self._save_state()

    def pending_update(self) -> dict | None:
        pending = self._state.get("pending_update")
        if not isinstance(pending, dict):
            return None
        try:
            version, _ = parse_stable_version(f"v{pending.get('version')}")
            kind = pending.get("kind")
            expected = (f"TubeDesk-Setup-{version}-win64.exe" if kind == "installer"
                        else f"TubeDesk-{version}-win64-portable.zip" if kind == "portable" else "")
            path = Path(str(pending.get("path") or ""))
            digest = str(pending.get("sha256") or "")
            size = int(pending.get("size") or 0)
            release = self._release
            if (not expected or pending.get("asset_name") != expected or path.name != expected
                    or not _SHA256_RE.fullmatch(digest) or not path.is_file() or path.is_symlink()
                    or path.stat().st_size != size or release is None or release.version != version
                    or not is_newer_version(release.version_tuple, self.current_tuple)):
                return None
            asset = release.asset_for(kind)
            if asset.sha256 != digest or asset.size != size:
                return None
            updates_root = (utils.app_data_dir() / "updates").resolve()
            resolved_path = path.resolve()
            if os.path.commonpath((str(updates_root), str(resolved_path))) != str(updates_root):
                return None
            return dict(pending)
        except (OSError, TypeError, ValueError, UpdateError):
            return None


def _payload_uses_loopback(payload: dict) -> bool:
    assets = payload.get("assets") or []
    return any(isinstance(item, dict) and _is_loopback_url(str(item.get("browser_download_url") or ""))
               for item in assets)
