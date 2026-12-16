"""Packaging guard tests that do not download native binaries or build Windows executables."""
import hashlib
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

import py7zr
import pytest

from scripts import fetch_deps


def test_archive_member_paths_are_confined():
    assert fetch_deps._safe_archive_member("release/bin/libmpv-2.dll")
    assert not fetch_deps._safe_archive_member("../outside.dll")
    assert not fetch_deps._safe_archive_member(r"..\outside.dll")
    assert not fetch_deps._safe_archive_member("C:/outside.dll")
    assert not fetch_deps._safe_archive_member("/absolute/path.dll")
    assert not fetch_deps._safe_archive_member(r"\\server\share\file.dll")
    assert not fetch_deps._safe_archive_member("bad\x00name.dll")
    assert not fetch_deps._safe_archive_member("")


def test_7z_extractor_unpacks_into_the_requested_staging_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch_deps, "_find_7z", lambda: None)
    source = tmp_path / "source"
    source.mkdir()
    fixture = source / "codec.dll"
    fixture.write_bytes(b"local runtime fixture")
    archive = tmp_path / "fixture.7z"
    with py7zr.SevenZipFile(archive, mode="w") as seven_zip:
        seven_zip.write(fixture, "runtime/deps/codec.dll")

    destination = tmp_path / "extracted"
    assert fetch_deps.extract_from_7z(archive, destination) == destination
    assert (destination / "runtime/deps/codec.dll").read_bytes() == b"local runtime fixture"


def test_download_temp_cleanup_retries_windows_sharing_violation(monkeypatch, tmp_path):
    path = tmp_path / "verified-download.7z"
    path.write_bytes(b"verified archive")
    real_unlink = Path.unlink
    calls = []
    delays = []

    def locked_once(target, *args, **kwargs):
        if target == path and not calls:
            calls.append(target)
            error = PermissionError("sharing violation")
            error.winerror = 32
            raise error
        calls.append(target)
        return real_unlink(target, *args, **kwargs)

    monkeypatch.setattr(fetch_deps, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(fetch_deps.time, "sleep", delays.append)
    monkeypatch.setattr(Path, "unlink", locked_once)
    fetch_deps._unlink_download_temp(path)

    assert calls == [path, path]
    assert delays == [0.2]
    assert not path.exists()


def test_7z_extractor_prefers_external_7zip_after_member_validation(monkeypatch, tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    fixture = source / "codec.dll"
    fixture.write_bytes(b"native extractor fixture")
    archive = tmp_path / "fixture.7z"
    with py7zr.SevenZipFile(archive, mode="w") as seven_zip:
        seven_zip.write(fixture, "runtime/deps/codec.dll")

    destination = tmp_path / "native-extracted"
    calls = []
    monkeypatch.setattr(fetch_deps, "_find_7z", lambda: "7z.exe")

    def forbidden_py7zr_extract(*_args, **_kwargs):
        pytest.fail("py7zr extraction must be skipped when native 7-Zip is available")

    monkeypatch.setattr(py7zr.SevenZipFile, "extract", forbidden_py7zr_extract)

    def fake_7zip(command, **kwargs):
        calls.append(command)
        assert kwargs["check"] is True
        assert kwargs["timeout"] == 600
        output = Path(next(arg[2:] for arg in command if arg.startswith("-o")))
        staged = output / "runtime" / "deps" / "codec.dll"
        staged.parent.mkdir(parents=True)
        staged.write_bytes(fixture.read_bytes())

    monkeypatch.setattr(fetch_deps.subprocess, "run", fake_7zip)
    assert fetch_deps.extract_from_7z(archive, destination) == destination
    assert (destination / "runtime/deps/codec.dll").read_bytes() == b"native extractor fixture"
    assert calls == [["7z.exe", "x", "-y", f"-o{destination}", str(archive)]]


def test_release_archive_sha256_is_verified(monkeypatch):
    payload = b"known runtime archive"
    expected = hashlib.sha256(payload).hexdigest()
    monkeypatch.setattr(fetch_deps, "_get", lambda *_args, **_kwargs: payload)
    asset = {
        "name": "fixture.7z", "size": len(payload), "digest": f"sha256:{expected}",
        "browser_download_url": "https://github.com/example/release/fixture.7z",
    }
    assert fetch_deps._asset_bytes(asset, max_bytes=1024) == payload

    asset["digest"] = "sha256:" + "0" * 64
    with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
        fetch_deps._asset_bytes(asset, max_bytes=1024)
    asset["digest"] = ""
    with pytest.raises(RuntimeError, match="did not publish"):
        fetch_deps._asset_bytes(asset, max_bytes=1024)


def test_streamed_asset_download_checks_size_and_digest(monkeypatch):
    payload = b"streamed release fixture"
    digest = hashlib.sha256(payload).hexdigest()

    class FakeResponse:
        headers = {"Content-Length": str(len(payload))}

        def __init__(self):
            self.offset = 0

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, count):
            part = payload[self.offset:self.offset + count]
            self.offset += len(part)
            return part

    monkeypatch.setattr(fetch_deps.urllib.request, "urlopen", lambda *_args, **_kwargs: FakeResponse())
    asset = {
        "name": "fixture.zip", "size": len(payload), "digest": f"sha256:{digest}",
        "browser_download_url": "https://github.com/example/release/fixture.zip",
    }
    path = fetch_deps._download_asset(asset, timeout=1, max_bytes=1024)
    try:
        assert path.read_bytes() == payload
    finally:
        path.unlink(missing_ok=True)


def test_github_api_requests_use_workflow_token_without_forwarding_it_to_asset_hosts(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    requests = []

    class FakeResponse:
        headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _count=-1):
            return b'{"ok": true}'

    def fake_urlopen(request, **_kwargs):
        requests.append(request)
        return FakeResponse()

    monkeypatch.setattr(fetch_deps.urllib.request, "urlopen", fake_urlopen)
    assert fetch_deps._get("https://api.github.com/repos/example/project") == b'{"ok": true}'
    assert fetch_deps._get("https://github.com/example/project/releases/download/v1/asset.zip") == b'{"ok": true}'

    assert requests[0].get_header("Authorization") == "Bearer test-token"
    assert requests[1].get_header("Authorization") is None


def test_streamed_download_retries_transient_tls_error_then_verifies(monkeypatch):
    payload = b"retryable release fixture"
    digest = hashlib.sha256(payload).hexdigest()
    calls = []
    delays = []

    class FakeResponse:
        headers = {"Content-Length": str(len(payload))}

        def __init__(self):
            self.offset = 0

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, count):
            part = payload[self.offset:self.offset + count]
            self.offset += len(part)
            return part

    def fake_urlopen(*_args, **_kwargs):
        calls.append(True)
        if len(calls) == 1:
            raise fetch_deps.urllib.error.URLError("temporary TLS EOF")
        return FakeResponse()

    monkeypatch.setattr(fetch_deps.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(fetch_deps.time, "sleep", delays.append)
    asset = {
        "name": "fixture.7z", "size": len(payload), "digest": f"sha256:{digest}",
        "browser_download_url": "https://github.com/example/release/fixture.7z",
    }
    path = fetch_deps._download_asset(asset, timeout=1, max_bytes=1024)
    try:
        assert path.read_bytes() == payload
    finally:
        path.unlink(missing_ok=True)
    assert len(calls) == 2
    assert delays == [fetch_deps.DOWNLOAD_RETRY_BASE_SECONDS]


def test_streamed_download_uses_curl_fallback_after_python_retries(monkeypatch, tmp_path):
    payload = b"curl fallback release fixture"
    digest = hashlib.sha256(payload).hexdigest()
    calls = []
    delays = []
    command_seen = []
    monkeypatch.setattr(fetch_deps.tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(fetch_deps.urllib.request, "urlopen",
                        lambda *_args, **_kwargs: (_ for _ in ()).throw(
                            fetch_deps.urllib.error.URLError("temporary TLS EOF")))
    monkeypatch.setattr(fetch_deps.time, "sleep", delays.append)
    monkeypatch.setattr(fetch_deps.shutil, "which", lambda _name: "curl.exe")

    def fake_curl(command, **_kwargs):
        calls.append(True)
        command_seen.extend(command)
        output = Path(command[command.index("--output") + 1])
        output.write_bytes(payload)
        return fetch_deps.subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(fetch_deps.subprocess, "run", fake_curl)
    asset = {
        "name": "fixture.7z", "size": len(payload), "digest": f"sha256:{digest}",
        "browser_download_url": "https://github.com/example/release/fixture.7z",
    }
    path = fetch_deps._download_asset(asset, timeout=1, max_bytes=1024)
    try:
        assert path.read_bytes() == payload
    finally:
        path.unlink(missing_ok=True)
    assert calls == [True]
    assert len(delays) == fetch_deps.DOWNLOAD_MAX_ATTEMPTS - 1
    assert "--retry-all-errors" in command_seen
    assert "--proto-redir" in command_seen and "=https" in command_seen
    assert "--max-filesize" in command_seen
    assert not list(tmp_path.glob("tubedesk_*"))


def test_curl_fallback_does_not_bypass_published_digest(monkeypatch, tmp_path):
    payload = b"untrusted fallback fixture"
    monkeypatch.setattr(fetch_deps.tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(fetch_deps.urllib.request, "urlopen",
                        lambda *_args, **_kwargs: (_ for _ in ()).throw(
                            fetch_deps.urllib.error.URLError("temporary TLS EOF")))
    monkeypatch.setattr(fetch_deps.time, "sleep", lambda _delay: None)
    monkeypatch.setattr(fetch_deps.shutil, "which", lambda _name: "curl.exe")

    def fake_curl(command, **_kwargs):
        output = Path(command[command.index("--output") + 1])
        output.write_bytes(payload)
        return fetch_deps.subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(fetch_deps.subprocess, "run", fake_curl)
    asset = {
        "name": "fixture.7z", "size": len(payload), "digest": "sha256:" + "0" * 64,
        "browser_download_url": "https://github.com/example/release/fixture.7z",
    }
    with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
        fetch_deps._download_asset(asset, timeout=1, max_bytes=1024)
    assert not list(tmp_path.glob("tubedesk_*"))


def test_release_selectors_pin_matching_x64_mpv_20261210_archives():
    runtime_name = "mpv-x86_64-20261210-git-afd386480c.7z"
    dev_name = "mpv-dev-x86_64-20261210-git-afd386480c.7z"
    assert fetch_deps.MPV_RELEASE_TAG == "20261210"
    assert fetch_deps.MPV_RUNTIME_ASSET_NAME == runtime_name
    assert fetch_deps.MPV_DEV_ASSET_NAME == dev_name
    assert fetch_deps.MPV_SOURCE_REVISION == "afd386480c27e8556e9fdef503a9ca82ab754d4f"
    assert fetch_deps.MPV_BUILDER_REVISION == "75033c1e5b207aee88d0c44a5839331ba64dfb5d"
    release = {"assets": [
        {"name": "mpv-dev-x86_64-v3-20261210-git-afd386480c.7z"},
        {"name": "mpv-x86_64-v3-20261210-git-afd386480c.7z"},
        {"name": "mpv-x86_64-20261211-git-newer.7z"},
        {"name": dev_name},
        {"name": runtime_name},
        {"name": "mpv-dev-x86_64-20261209-git-older.7z"},
    ]}
    runtime_asset = fetch_deps.select_mpv_asset(release)
    assert runtime_asset["name"] == runtime_name
    assert fetch_deps.select_mpv_dev_asset(release, runtime_asset)["name"] == dev_name
    assert fetch_deps.select_mpv_dev_asset({"assets": []}, runtime_asset) is None
    assert fetch_deps.select_mpv_asset({"assets": [{"name": "mpv-x86_64-20261211-git-newer.7z"}]}) is None
    assert fetch_deps.FFMPEG_ASSET_NAME == "ffmpeg-master-latest-win64-gpl.zip"
    assert fetch_deps.FFMPEG_ASSET_SHA256 == "957a41d656f48c08d7e6ee651dfb8c43468e9d4b17f137fa98729328005b1370"
    assert fetch_deps.FFMPEG_VERSION.startswith("ffmpeg version N-130073-g2a475454f8-20261216")
    assert fetch_deps.FFMPEG_SOURCE_REVISION == "2a475454f8a995d0ce2aee733c09ddc711376c5c"

    ffmpeg_release = {"assets": [
        {"name": "ffmpeg-master-latest-win64-lgpl.zip"},
        {"name": fetch_deps.FFMPEG_ASSET_NAME},
    ]}
    assert fetch_deps.select_ffmpeg_asset(ffmpeg_release)["name"] == fetch_deps.FFMPEG_ASSET_NAME


def test_mpv_release_metadata_must_match_both_pinned_archives():
    release = {"id": fetch_deps.MPV_RELEASE_ID, "tag_name": fetch_deps.MPV_RELEASE_TAG}

    def asset(name, asset_id, size, digest):
        return {
            "id": asset_id,
            "name": name,
            "size": size,
            "digest": "sha256:" + digest,
            "browser_download_url": (
                f"https://github.com/shinchiro/mpv-winbuild-cmake/releases/download/"
                f"{fetch_deps.MPV_RELEASE_TAG}/{name}"
            ),
        }

    runtime = asset(
        fetch_deps.MPV_RUNTIME_ASSET_NAME,
        fetch_deps.MPV_RUNTIME_ASSET_ID,
        fetch_deps.MPV_RUNTIME_ASSET_SIZE,
        fetch_deps.MPV_RUNTIME_ASSET_SHA256,
    )
    dev = asset(
        fetch_deps.MPV_DEV_ASSET_NAME,
        fetch_deps.MPV_DEV_ASSET_ID,
        fetch_deps.MPV_DEV_ASSET_SIZE,
        fetch_deps.MPV_DEV_ASSET_SHA256,
    )
    fetch_deps._verify_pinned_mpv_release(release, runtime, dev)

    with pytest.raises(RuntimeError, match="pinned"):
        fetch_deps._verify_pinned_mpv_release({**release, "id": -1}, runtime, dev)
    with pytest.raises(RuntimeError, match="pinned archive"):
        fetch_deps._verify_pinned_mpv_release(
            release, {**runtime, "digest": "sha256:" + "0" * 64}, dev,
        )


def test_ffmpeg_release_metadata_must_match_the_pinned_release_and_asset():
    release = {
        "id": fetch_deps.FFMPEG_RELEASE_ID,
        "tag_name": "latest",
    }
    asset = {
        "id": fetch_deps.FFMPEG_ASSET_ID,
        "name": fetch_deps.FFMPEG_ASSET_NAME,
        "size": fetch_deps.FFMPEG_ASSET_SIZE,
        "digest": "sha256:" + fetch_deps.FFMPEG_ASSET_SHA256,
        "browser_download_url": fetch_deps.FFMPEG_DOWNLOAD_URL,
    }
    fetch_deps._verify_pinned_ffmpeg_release(release, asset)

    for changed_release, changed_asset in (
        ({**release, "id": release["id"] + 1}, asset),
        (release, {**asset, "id": asset["id"] + 1}),
        (release, {**asset, "size": asset["size"] + 1}),
        (release, {**asset, "digest": "sha256:" + "0" * 64}),
        (release, {**asset, "browser_download_url": "https://example.com/ffmpeg.zip"}),
    ):
        with pytest.raises(RuntimeError, match="pinned"):
            fetch_deps._verify_pinned_ffmpeg_release(changed_release, changed_asset)


def test_mpv_fetch_fails_closed_when_matching_dev_archive_is_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(fetch_deps, "DEST", tmp_path)
    monkeypatch.setattr(fetch_deps, "_get_json", lambda _url: {
        "tag_name": "20261210", "assets": [{"name": fetch_deps.MPV_RUNTIME_ASSET_NAME}],
    })
    monkeypatch.setattr(fetch_deps, "_download_asset", lambda *_args, **_kwargs: pytest.fail("must not download"))
    assert fetch_deps.fetch_mpv() is False


def test_verified_local_cache_reuses_only_matching_release_files(monkeypatch, tmp_path):
    monkeypatch.setattr(fetch_deps, "DEST", tmp_path)
    payload = b"cached binary"
    (tmp_path / "ffmpeg.exe").write_bytes(payload)
    record = {
        "release": "latest", "asset": "fixture.zip", "asset_sha256": "sha256:" + "a" * 64,
        "files": {"ffmpeg.exe": hashlib.sha256(payload).hexdigest()},
    }
    fetch_deps._save_cache_component("ffmpeg", record)
    release = {"tag_name": "latest"}
    asset = {"name": "fixture.zip", "digest": "sha256:" + "a" * 64}
    assert fetch_deps._verify_cached_record("ffmpeg", release, asset) == record

    (tmp_path / "ffmpeg.exe").write_bytes(b"modified")
    assert fetch_deps._verify_cached_record("ffmpeg", release, asset) is None
    cache = json.loads((tmp_path / fetch_deps.CACHE_NAME).read_text(encoding="utf-8"))
    assert cache["components"]["ffmpeg"]["asset"] == "fixture.zip"
    (tmp_path / fetch_deps.CACHE_NAME).write_text('{"schema": 1, "components": []}', encoding="utf-8")
    assert fetch_deps._verify_cached_record("ffmpeg", release, asset) is None


def test_mpv_fetch_combines_runtime_and_dev_archives_and_reuses_verified_cache(monkeypatch, tmp_path):
    destination = tmp_path / "packaging"
    destination.mkdir()
    runtime_source = tmp_path / "runtime-source"
    (runtime_source / "runtime" / "mpv").mkdir(parents=True)
    (runtime_source / "runtime" / "codec.dll").write_bytes(b"MZcodec")
    (runtime_source / "runtime" / "mpv" / "fonts.conf").write_text("local fixture", encoding="utf-8")
    (runtime_source / "runtime" / "mpv.exe").write_bytes(b"standalone player")
    runtime_archive = tmp_path / "mpv.7z"
    with py7zr.SevenZipFile(runtime_archive, mode="w") as seven_zip:
        seven_zip.write(runtime_source / "runtime" / "codec.dll", "mpv-x86_64-20261210/runtime/codec.dll")
        seven_zip.write(runtime_source / "runtime" / "mpv" / "fonts.conf",
                        "mpv-x86_64-20261210/mpv/fonts.conf")
        seven_zip.write(runtime_source / "runtime" / "mpv.exe", "mpv-x86_64-20261210/mpv.exe")

    dev_source = tmp_path / "dev-source"
    (dev_source / "dev" / "include" / "mpv").mkdir(parents=True)
    (dev_source / "dev" / "libmpv-2.dll").write_bytes(b"MZ" + b"x" * (5 * 1024 * 1024))
    (dev_source / "dev" / "libmpv.dll.a").write_bytes(b"import library")
    (dev_source / "dev" / "include" / "mpv" / "client.h").write_text("header", encoding="utf-8")
    dev_archive = tmp_path / "mpv-dev.7z"
    with py7zr.SevenZipFile(dev_archive, mode="w") as seven_zip:
        seven_zip.write(dev_source / "dev" / "libmpv-2.dll",
                        "mpv-dev-x86_64-20261210/libmpv-2.dll")
        seven_zip.write(dev_source / "dev" / "libmpv.dll.a",
                        "mpv-dev-x86_64-20261210/libmpv.dll.a")
        seven_zip.write(dev_source / "dev" / "include" / "mpv" / "client.h",
                        "mpv-dev-x86_64-20261210/include/mpv/client.h")

    runtime_asset = {
        "id": fetch_deps.MPV_RUNTIME_ASSET_ID,
        "name": fetch_deps.MPV_RUNTIME_ASSET_NAME, "size": runtime_archive.stat().st_size,
        "digest": "sha256:" + "d" * 64,
        "browser_download_url": (
            f"https://github.com/shinchiro/mpv-winbuild-cmake/releases/download/"
            f"{fetch_deps.MPV_RELEASE_TAG}/{fetch_deps.MPV_RUNTIME_ASSET_NAME}"
        ),
    }
    dev_asset = {
        "id": fetch_deps.MPV_DEV_ASSET_ID,
        "name": fetch_deps.MPV_DEV_ASSET_NAME, "size": dev_archive.stat().st_size,
        "digest": "sha256:" + "c" * 64,
        "browser_download_url": (
            f"https://github.com/shinchiro/mpv-winbuild-cmake/releases/download/"
            f"{fetch_deps.MPV_RELEASE_TAG}/{fetch_deps.MPV_DEV_ASSET_NAME}"
        ),
    }
    monkeypatch.setattr(fetch_deps, "MPV_RUNTIME_ASSET_SIZE", runtime_archive.stat().st_size)
    monkeypatch.setattr(fetch_deps, "MPV_RUNTIME_ASSET_SHA256", "d" * 64)
    monkeypatch.setattr(fetch_deps, "MPV_DEV_ASSET_SIZE", dev_archive.stat().st_size)
    monkeypatch.setattr(fetch_deps, "MPV_DEV_ASSET_SHA256", "c" * 64)
    release = {
        "id": fetch_deps.MPV_RELEASE_ID,
        "tag_name": fetch_deps.MPV_RELEASE_TAG,
        "assets": [runtime_asset, dev_asset],
    }
    archives = {runtime_asset["name"]: runtime_archive, dev_asset["name"]: dev_archive}
    downloaded = []
    monkeypatch.setattr(fetch_deps, "DEST", destination)
    monkeypatch.setattr(fetch_deps, "_dependency_records", [])
    monkeypatch.setattr(fetch_deps, "_get_json", lambda _url: release)

    def fake_download(asset, *_args, **_kwargs):
        downloaded.append(asset["name"])
        path = tmp_path / f"download-{len(downloaded)}.7z"
        path.write_bytes(archives[asset["name"]].read_bytes())
        return path

    monkeypatch.setattr(fetch_deps, "_download_asset", fake_download)

    assert fetch_deps.fetch_mpv() is True
    runtime = destination / "mpv-runtime"
    assert len(list(runtime.rglob("libmpv-2.dll"))) == 1
    assert list(runtime.rglob("codec.dll"))
    assert list(runtime.rglob("fonts.conf"))
    assert not list(runtime.rglob("mpv.exe"))
    assert not list(runtime.rglob("*.a"))
    assert not list(runtime.rglob("*.h"))
    assert downloaded == [runtime_asset["name"], dev_asset["name"]]
    cache = json.loads((destination / fetch_deps.CACHE_NAME).read_text(encoding="utf-8"))
    assert [item["name"] for item in cache["components"]["mpv"]["assets"]] == [
        runtime_asset["name"], dev_asset["name"]
    ]
    manifest = fetch_deps.write_dependency_manifest().read_text(encoding="utf-8")
    assert runtime_asset["name"] in manifest and dev_asset["name"] in manifest
    assert f"size: {runtime_asset['size']} bytes" in manifest
    assert f"size: {dev_asset['size']} bytes" in manifest
    assert fetch_deps.fetch_mpv() is True
    assert downloaded == [runtime_asset["name"], dev_asset["name"]]

    changed_dev_asset = {**dev_asset, "digest": "sha256:" + "e" * 64}
    assert fetch_deps._verify_cached_record(
        "mpv", release, runtime_asset, additional_assets=(changed_dev_asset,)
    ) is None


def test_ffmpeg_fetch_verifies_pe_files_and_reuses_hash_verified_cache(monkeypatch, tmp_path):
    destination = tmp_path / "packaging"
    destination.mkdir()
    archive = tmp_path / "ffmpeg.zip"
    payload = b"MZ" + b"x" * (1_000_001)
    with zipfile.ZipFile(archive, "w") as zip_file:
        zip_file.writestr("ffmpeg-master-latest-win64-gpl/bin/ffmpeg.exe", payload)
        zip_file.writestr("ffmpeg-master-latest-win64-gpl/bin/ffprobe.exe", payload)

    asset = {
        "id": fetch_deps.FFMPEG_ASSET_ID,
        "name": fetch_deps.FFMPEG_ASSET_NAME, "size": archive.stat().st_size,
        "digest": "sha256:" + "e" * 64,
        "browser_download_url": "https://github.com/example/release/ffmpeg.zip",
    }
    monkeypatch.setattr(fetch_deps, "FFMPEG_ASSET_SIZE", archive.stat().st_size)
    monkeypatch.setattr(fetch_deps, "FFMPEG_ASSET_SHA256", "e" * 64)
    monkeypatch.setattr(fetch_deps, "FFMPEG_DOWNLOAD_URL", asset["browser_download_url"])
    release = {
        "id": fetch_deps.FFMPEG_RELEASE_ID,
        "tag_name": "latest",
        "assets": [asset],
    }
    downloaded = []
    monkeypatch.setattr(fetch_deps, "DEST", destination)
    monkeypatch.setattr(fetch_deps, "_dependency_records", [])
    monkeypatch.setattr(fetch_deps, "_get_json", lambda _url: release)
    monkeypatch.setattr(fetch_deps, "_download_asset",
                        lambda *_args, **_kwargs: (downloaded.append(True), archive)[1])
    monkeypatch.setattr(fetch_deps, "_check_ffmpeg_version", lambda: fetch_deps.FFMPEG_VERSION)

    assert fetch_deps.fetch_ffmpeg() is True
    assert (destination / "ffmpeg.exe").read_bytes() == payload
    assert (destination / "ffprobe.exe").read_bytes() == payload
    assert len(downloaded) == 1
    assert fetch_deps.fetch_ffmpeg() is True
    assert len(downloaded) == 1


def test_manifest_writer_includes_verified_cached_records(monkeypatch, tmp_path):
    monkeypatch.setattr(fetch_deps, "DEST", tmp_path)
    monkeypatch.setattr(fetch_deps, "_dependency_records", [])
    record = {
        "component": "FFmpeg / FFprobe", "release": "latest", "asset": "fixture.zip",
        "asset_sha256": "sha256:" + "a" * 64, "runtime_sha256": "b" * 64,
        "runtime_tree_sha256": "c" * 64, "source": "https://github.com/example/repo",
    }
    fetch_deps._write_component_record("ffmpeg", record)
    path = fetch_deps.write_dependency_manifest()
    contents = path.read_text(encoding="utf-8")
    assert "fixture.zip" in contents
    assert "runtime_tree_sha256" in contents
    assert "https://github.com/example/repo" in contents


def test_release_assets_and_license_inputs_are_declared():
    root = Path(__file__).resolve().parents[1]
    spec = (root / "TubeDesk.spec").read_text(encoding="utf-8")
    fetcher = (root / "scripts/fetch_deps.py").read_text(encoding="utf-8")
    workflow = (root / ".github/workflows/build-windows.yml").read_text(encoding="utf-8")
    installer = (root / "installer/TubeDesk.iss").read_text(encoding="utf-8")
    requirements = (root / "requirements.txt").read_text(encoding="utf-8")
    notices = (root / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    assert "mpv-runtime" in spec and "mpv-2.dll" in spec
    assert "select_mpv_dev_asset" in fetcher and "mpv-dev" in fetcher
    assert "mpv-runtime" in workflow
    assert "Stage top-level notices and licenses" in workflow
    assert "Verify native toast dependencies and license inputs" in workflow
    assert "446b1fb9b61a8ae72a0c64ba95c45ae4e4c7c2800ab5ef8bfa77623210020444" in workflow
    assert "--seed-preserved-data" in workflow
    assert "python -m scripts.verify_windows_update" in workflow
    assert "ffmpeg.exe" in spec and "ffprobe.exe" in spec
    assert "THIRD_PARTY_NOTICES.md" in spec
    assert "actions/upload-artifact@v4" in workflow
    assert "TubeDesk-win64-portable" in workflow
    assert "TubeDesk-windows-installer" in workflow
    assert "softprops/action-gh-release@v2" in workflow
    assert "actions/checkout@v4" in workflow
    assert "ArchitecturesAllowed=x64compatible" in installer
    assert "desktopicon" in installer
    assert 'AppUserModelID: "TubeDesk.Desktop"' in installer
    assert 'windows-toasts>=1.4.0,<2; sys_platform == "win32"' in requirements
    assert 'collect_submodules("windows_toasts")' in spec
    assert 'collect_submodules("winrt")' in spec
    assert "from .updater import" in (root / "tubedesk/app.py").read_text(encoding="utf-8")
    assert "from .notifications import" in (root / "tubedesk/ui.py").read_text(encoding="utf-8")
    assert "Windows-Toasts" in notices and "PyWinRT" in notices
    for license_name in (
        "Windows-Toasts-LICENSE.txt", "WinRT-LICENSE.txt", "typing_extensions-LICENSE.txt",
    ):
        assert (root / "licenses" / license_name).is_file()
