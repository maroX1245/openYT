"""Offline tests for release validation, streamed integrity, and safe staging."""
from __future__ import annotations

import hashlib
import json
import struct
import threading
import zipfile
from pathlib import Path

import pytest
import requests

from scripts.verify_windows_update import _seed_preserved_data
from tubedesk import updater, utils

VERSION = "1.2.1"
TAG = f"v{VERSION}"
REPOSITORY = "maroX1245/openYT"


def _release_payload(version: str = VERSION) -> dict:
    tag = f"v{version}"
    installer_name = f"TubeDesk-Setup-{version}-win64.exe"
    portable_name = f"TubeDesk-{version}-win64-portable.zip"
    installer_digest = hashlib.sha256(b"fixture installer").hexdigest()
    portable_digest = hashlib.sha256(b"fixture portable").hexdigest()
    return {
        "tag_name": tag,
        "html_url": f"https://github.com/{REPOSITORY}/releases/tag/{tag}",
        "draft": False,
        "prerelease": False,
        "body": "- A safe fixture update",
        "published_at": "2026-12-15T00:00:00Z",
        "assets": [
            {
                "name": installer_name, "size": len(b"fixture installer"),
                "digest": f"sha256:{installer_digest}",
                "browser_download_url": f"https://github.com/{REPOSITORY}/releases/download/{tag}/{installer_name}",
            },
            {
                "name": portable_name, "size": len(b"fixture portable"),
                "digest": f"sha256:{portable_digest}",
                "browser_download_url": f"https://github.com/{REPOSITORY}/releases/download/{tag}/{portable_name}",
            },
        ],
    }


def test_release_payload_requires_exact_official_assets_and_digests():
    release = updater.parse_release_payload(_release_payload())
    assert release.version == VERSION
    assert release.tag_name == TAG
    assert release.asset_for("portable").name == f"TubeDesk-{VERSION}-win64-portable.zip"
    assert release.asset_for("installer").name == f"TubeDesk-Setup-{VERSION}-win64.exe"
    round_trip = updater.parse_release_payload(release.to_dict())
    assert round_trip == release
    assert updater.is_newer_version("1.10.0", "1.9.9")
    assert not updater.is_newer_version("1.2.0", "1.2.0")

    payload = _release_payload()
    payload["assets"][0]["digest"] = "sha256:not-a-digest"
    with pytest.raises(updater.UpdateError, match="SHA-256"):
        updater.parse_release_payload(payload)

    payload = _release_payload()
    payload["assets"][0].pop("digest")
    with pytest.raises(updater.UpdateError, match="SHA-256"):
        updater.parse_release_payload(payload)

    payload = _release_payload()
    payload["assets"].pop()
    with pytest.raises(updater.UpdateError, match="missing required TubeDesk assets"):
        updater.parse_release_payload(payload)

    payload = _release_payload()
    payload["assets"][0]["browser_download_url"] = "https://evil.example/setup.exe"
    with pytest.raises(updater.UpdateError, match="official repository"):
        updater.parse_release_payload(payload)

    payload = _release_payload()
    payload["prerelease"] = True
    with pytest.raises(updater.UpdateError, match="draft or prerelease"):
        updater.parse_release_payload(payload)


def test_update_manager_persists_etag_release_and_check_interval(tmp_path):
    release = updater.parse_release_payload(_release_payload())

    class Client:
        def __init__(self):
            self.calls = []

        def fetch_latest(self, *, etag, cached):
            self.calls.append((etag, cached))
            return release, "fixture-etag"

    client = Client()
    state_path = tmp_path / "updates.json"
    manager = updater.UpdateManager("1.2.0", state_path=state_path, client=client)
    first = manager.check_for_updates(force=True, now=1_000)
    assert first == release
    assert manager.update_available()
    assert manager.state["etag"] == "fixture-etag"
    assert manager.check_for_updates(force=False, now=1_001) == release
    assert len(client.calls) == 1

    reloaded = updater.UpdateManager("1.2.0", state_path=state_path, client=client)
    assert reloaded.release == release
    assert reloaded.pending_update() is None


def test_installer_update_seed_uses_a_v1_1_compatible_config(monkeypatch, tmp_path):
    data_dir = tmp_path / "legacy-user-data"
    monkeypatch.setenv("TUBEDESK_DATA_DIR", str(data_dir))

    report = _seed_preserved_data()
    legacy_config = json.loads((data_dir / "config.json").read_text(encoding="utf-8"))
    history = json.loads((data_dir / "history.json").read_text(encoding="utf-8"))

    assert report["legacy_config_format"] == "v1.1.0 (without auto_check_updates)"
    assert "auto_check_updates" not in legacy_config
    assert legacy_config["theme"] == "light"
    assert legacy_config["accent"] == "Blue"
    assert legacy_config["volume"] == 42
    favorite = next(item for item in history["entries"] if item["video_id"] == "abcdefghijk")
    assert favorite["favorite"] is True


def test_notification_postponement_is_persisted_for_the_release(tmp_path):
    manager = updater.UpdateManager("1.2.0", state_path=tmp_path / "state.json", client=object())
    assert not manager.was_notified(VERSION)
    manager.remember_notification(VERSION, dismissed=True)
    reloaded = updater.UpdateManager("1.2.0", state_path=tmp_path / "state.json", client=object())
    assert reloaded.was_notified(VERSION)
    assert reloaded.state["dismissed_version"] == VERSION


def test_update_manager_forces_uncached_metadata_for_sensitive_actions(tmp_path):
    release = updater.parse_release_payload(_release_payload())

    class Client:
        def __init__(self):
            self.calls = []

        def fetch_latest(self, *, etag, cached):
            self.calls.append((etag, cached))
            return release, "fresh-etag"

    client = Client()
    manager = updater.UpdateManager("1.2.0", state_path=tmp_path / "state.json", client=client)
    assert manager.check_latest_uncached() == release
    assert client.calls == [("", None)]
    assert manager.state["etag"] == "fresh-etag"


def test_update_manager_rejects_locally_forged_pending_metadata(monkeypatch, tmp_path):
    monkeypatch.setenv("TUBEDESK_DATA_DIR", str(tmp_path / "user-data"))
    release = updater.parse_release_payload(_release_payload())

    class Client:
        def fetch_latest(self, *, etag, cached):
            return release, "fixture-etag"

    state_path = tmp_path / "update-state.json"
    manager = updater.UpdateManager("1.2.0", state_path=state_path, client=Client())
    manager.check_for_updates(force=True, now=1_000)
    asset = release.asset_for("portable")
    download_dir = utils.app_data_dir() / "updates" / VERSION
    download_dir.mkdir(parents=True)
    downloaded = download_dir / asset.name
    downloaded.write_bytes(b"fixture portable")
    manager.record_download(release, asset, "portable", downloaded)
    assert manager.pending_update()["path"] == str(downloaded)

    state = manager.state
    state["pending_update"]["sha256"] = "0" * 64
    state_path.write_text(json.dumps(state), encoding="utf-8")
    reloaded = updater.UpdateManager("1.2.0", state_path=state_path, client=Client())
    assert reloaded.pending_update() is None


def test_installation_type_uses_only_the_explicit_installer_marker(tmp_path):
    executable = tmp_path / "TubeDesk.exe"
    executable.write_bytes(b"fixture")
    assert updater.installation_type(executable, frozen=False) == "source"
    assert updater.installation_type(executable, frozen=True) == "portable"
    (tmp_path / updater.INSTALLER_MARKER).write_text("TubeDesk installer\n", encoding="utf-8")
    assert updater.installation_type(executable, frozen=True) == "installer"


def _portable_asset(payload: bytes) -> updater.ReleaseAsset:
    digest = hashlib.sha256(payload).hexdigest()
    return updater.ReleaseAsset(
        name=f"TubeDesk-{VERSION}-win64-portable.zip",
        url="http://127.0.0.1:8765/mock/download",
        size=len(payload), sha256=digest,
    )


class _FakeResponse:
    def __init__(self, payload: bytes, url: str, *, headers=None, status=200):
        self.payload = payload
        self.url = url
        self.headers = headers or {"Content-Length": str(len(payload))}
        self.status_code = status

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def close(self):
        pass

    def iter_content(self, chunk_size):
        del chunk_size
        for offset in range(0, len(self.payload), 7):
            yield self.payload[offset:offset + 7]


class _FakeSession:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.response


def test_streamed_download_verifies_size_and_digest_before_finalizing(tmp_path):
    payload = b"offline verified update payload"
    asset = _portable_asset(payload)
    response = _FakeResponse(payload, asset.url)
    session = _FakeSession(response)
    path = updater.download_asset(
        asset, tag_name=TAG, install_type="portable", destination_dir=tmp_path,
        session=session, allow_loopback_http=True,
    )
    assert path.read_bytes() == payload
    assert updater.verify_download(path, asset)
    assert session.calls[0][1]["stream"] is True
    assert session.calls[0][1]["allow_redirects"] is False
    assert not list(tmp_path.glob("*.part"))


def test_streamed_download_follows_only_allowlisted_redirects(tmp_path):
    payload = b"redirected verified update payload"
    asset = _portable_asset(payload)
    redirected_url = "https://release-assets.githubusercontent.com/fixture?signature=local-test"
    redirect = _FakeResponse(
        b"", asset.url, headers={"Location": redirected_url}, status=302,
    )
    final = _FakeResponse(payload, redirected_url)

    class RedirectSession:
        def __init__(self):
            self.calls = []

        def get(self, url, **kwargs):
            self.calls.append((url, kwargs))
            return redirect if len(self.calls) == 1 else final

    session = RedirectSession()
    target_dir = tmp_path / "redirected"
    path = updater.download_asset(
        asset, tag_name=TAG, install_type="portable", destination_dir=target_dir,
        session=session, allow_loopback_http=True,
    )
    assert path.read_bytes() == payload
    assert [call[0] for call in session.calls] == [asset.url, redirected_url]
    assert all(call[1]["allow_redirects"] is False for call in session.calls)


def test_download_honors_cancellation_after_verifying_an_existing_asset(monkeypatch, tmp_path):
    payload = b"previously downloaded verified update"
    asset = _portable_asset(payload)
    destination = tmp_path / asset.name
    destination.write_bytes(payload)
    event = threading.Event()

    def verify_then_cancel(_path, _asset):
        event.set()
        return True

    monkeypatch.setattr(updater, "verify_download", verify_then_cancel)
    with pytest.raises(updater.UpdateCanceled):
        updater.download_asset(
            asset, tag_name=TAG, install_type="portable", destination_dir=tmp_path,
            session=_FakeSession(_FakeResponse(payload, asset.url)), cancel_event=event,
            allow_loopback_http=True,
        )
    assert destination.read_bytes() == payload


def test_streamed_download_discards_canceled_or_corrupted_partial_files(tmp_path):
    payload = b"offline update payload that must not survive failure"
    asset = _portable_asset(payload)
    event = threading.Event()
    event.set()
    with pytest.raises(updater.UpdateCanceled):
        updater.download_asset(
            asset, tag_name=TAG, install_type="portable", destination_dir=tmp_path,
            session=_FakeSession(_FakeResponse(payload, asset.url)), cancel_event=event,
            allow_loopback_http=True,
        )
    assert not list(tmp_path.glob("*.part"))
    assert not list(tmp_path.glob("TubeDesk-*.zip"))

    bad_asset = updater.ReleaseAsset(asset.name, asset.url, len(payload), "0" * 64)
    with pytest.raises(updater.UpdateError, match="SHA-256"):
        updater.download_asset(
            bad_asset, tag_name=TAG, install_type="portable", destination_dir=tmp_path,
            session=_FakeSession(_FakeResponse(payload, asset.url)), allow_loopback_http=True,
        )
    assert not list(tmp_path.glob("*.part"))
    assert not list(tmp_path.glob("TubeDesk-*.zip"))


def test_streamed_download_cancellation_during_and_after_last_chunk_cleans_partial_file(tmp_path):
    payload = b"cancel between streamed chunks and before finalization"
    asset = _portable_asset(payload)
    event = threading.Event()

    class CancelDuringResponse(_FakeResponse):
        def iter_content(self, chunk_size):
            del chunk_size
            yield self.payload[:8]
            event.set()
            yield self.payload[8:]

    with pytest.raises(updater.UpdateCanceled):
        updater.download_asset(
            asset, tag_name=TAG, install_type="portable", destination_dir=tmp_path,
            session=_FakeSession(CancelDuringResponse(payload, asset.url)), cancel_event=event,
            allow_loopback_http=True,
        )
    assert not list(tmp_path.glob("*.part"))
    assert not list(tmp_path.glob("TubeDesk-*.zip"))

    event.clear()

    class CancelAfterLastChunk(_FakeResponse):
        def iter_content(self, chunk_size):
            del chunk_size
            yield self.payload
            event.set()

    with pytest.raises(updater.UpdateCanceled):
        updater.download_asset(
            asset, tag_name=TAG, install_type="portable", destination_dir=tmp_path,
            session=_FakeSession(CancelAfterLastChunk(payload, asset.url)), cancel_event=event,
            allow_loopback_http=True,
        )
    assert not list(tmp_path.glob("*.part"))
    assert not list(tmp_path.glob("TubeDesk-*.zip"))


def _valid_pe_x64() -> bytes:
    executable = bytearray(70)
    executable[:2] = b"MZ"
    struct.pack_into("<I", executable, 0x3C, 64)
    executable[64:68] = b"PE\0\0"
    struct.pack_into("<H", executable, 68, 0x8664)
    return bytes(executable)


def _write_portable_zip(path: Path, *, unsafe_member: bool = False):
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("TubeDesk.exe", _valid_pe_x64())
        archive.writestr("THIRD_PARTY_NOTICES.md", "Fixture notices\n")
        archive.writestr("DEPENDENCY_SOURCES.txt", "Fixture dependency sources\n")
        archive.writestr("ffmpeg.exe", b"ffmpeg fixture")
        archive.writestr("ffprobe.exe", b"ffprobe fixture")
        archive.writestr("mpv-runtime/mpv-2.dll", b"mpv fixture")
        if unsafe_member:
            archive.writestr("../outside.txt", b"unsafe")


def test_portable_update_stages_only_safe_x64_contents(tmp_path):
    archive = tmp_path / "portable.zip"
    _write_portable_zip(archive)
    stage_root = tmp_path / "staged"
    staged = updater.stage_portable_update(archive, version=VERSION, updates_dir=stage_root)
    assert staged.parent == stage_root
    assert (staged / "TubeDesk.exe").read_bytes() == _valid_pe_x64()
    assert (staged / "mpv-runtime" / "mpv-2.dll").is_file()
    assert archive.exists()


def test_portable_update_rejects_zip_traversal_and_cleans_partial_stage(tmp_path):
    archive = tmp_path / "unsafe.zip"
    _write_portable_zip(archive, unsafe_member=True)
    stage_root = tmp_path / "staged"
    with pytest.raises(updater.UpdateError, match="unsafe path"):
        updater.stage_portable_update(archive, version=VERSION, updates_dir=stage_root)
    assert list(stage_root.iterdir()) == []


class _FakeApiResponse:
    def __init__(self, status, body=b"", *, url=updater.API_URL, headers=None):
        self.status_code = status
        self.body = body
        self.url = url
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def iter_content(self, chunk_size):
        for offset in range(0, len(self.body), chunk_size):
            yield self.body[offset:offset + chunk_size]


class _FakeApiSession:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.response


def test_github_release_client_bounds_metadata_and_honors_etag_safely():
    payload = json.dumps(_release_payload()).encode("utf-8")
    response = _FakeApiResponse(200, payload, headers={"ETag": "api-etag"})
    session = _FakeApiSession(response)
    client = updater.GithubReleaseClient(session=session)
    release, etag = client.fetch_latest()
    assert release.version == VERSION
    assert etag == "api-etag"
    assert session.calls[0][1]["stream"] is True
    assert session.calls[0][1]["allow_redirects"] is False

    session.response = _FakeApiResponse(304)
    assert client.fetch_latest(etag="api-etag", cached=release) == (release, "api-etag")
    with pytest.raises(updater.UpdateError, match="no saved release metadata"):
        client.fetch_latest(etag="", cached=None)

    session.response = _FakeApiResponse(200, payload, url="https://evil.example/releases/latest")
    with pytest.raises(updater.UpdateError, match="redirected"):
        client.fetch_latest()

    session.response = _FakeApiResponse(
        200, payload, headers={"Content-Length": str(updater.MAX_RELEASE_METADATA_BYTES + 1)},
    )
    with pytest.raises(updater.UpdateError, match="allowed size"):
        client.fetch_latest()


def test_github_release_client_handles_rate_limits_server_errors_and_offline_networks():
    payload = json.dumps(_release_payload()).encode("utf-8")
    client = updater.GithubReleaseClient(session=_FakeApiSession(
        _FakeApiResponse(403, headers={"X-RateLimit-Remaining": "0"}),
    ))
    with pytest.raises(updater.UpdateError, match="rate limit"):
        client.fetch_latest()

    client.session.response = _FakeApiResponse(403, headers={"X-RateLimit-Remaining": "2"})
    with pytest.raises(updater.UpdateError, match="denied"):
        client.fetch_latest()

    client.session.response = _FakeApiResponse(503, payload)
    with pytest.raises(updater.UpdateError, match="HTTP 503"):
        client.fetch_latest()

    client.session.response = _FakeApiResponse(200, b"not-json")
    with pytest.raises(updater.UpdateError, match="unreadable"):
        client.fetch_latest()

    class OfflineSession:
        def get(self, *_args, **_kwargs):
            raise requests.ConnectionError("offline test fixture")

    offline_client = updater.GithubReleaseClient(session=OfflineSession())
    with pytest.raises(updater.UpdateError, match="reach GitHub"):
        offline_client.fetch_latest()


def test_streamed_download_rejects_truncated_and_untrusted_redirected_responses(tmp_path):
    payload = b"complete update payload"
    asset = _portable_asset(payload)
    truncated = _FakeResponse(
        payload[:-4], asset.url, headers={"Content-Length": str(asset.size)},
    )
    with pytest.raises(updater.UpdateError, match="incomplete"):
        updater.download_asset(
            asset, tag_name=TAG, install_type="portable", destination_dir=tmp_path,
            session=_FakeSession(truncated), allow_loopback_http=True,
        )
    assert not list(tmp_path.glob("*.part"))
    assert not list(tmp_path.glob("TubeDesk-*.zip"))

    evil_url = "https://downloads.evil.example/payload.zip"
    redirected = _FakeResponse(
        b"", asset.url, headers={"Location": evil_url}, status=302,
    )
    session = _FakeSession(redirected)
    with pytest.raises(updater.UpdateError, match="untrusted host"):
        updater.download_asset(
            asset, tag_name=TAG, install_type="portable", destination_dir=tmp_path,
            session=session, allow_loopback_http=True,
        )
    assert [call[0] for call in session.calls] == [asset.url]
    assert not list(tmp_path.glob("*.part"))
    assert not list(tmp_path.glob("TubeDesk-*.zip"))
