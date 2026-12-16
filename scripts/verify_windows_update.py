"""Exercise updater downloads against a local Windows-only test release.

This helper never publishes or contacts a GitHub release. The release metadata
and HTTP server are ephemeral, loopback-only fixtures built from the artifacts
produced by the same workflow run.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from tubedesk import config, updater, utils
from tubedesk.store import Store

TEST_PREVIOUS_VERSION = "1.1.0"
EXPECTED_LIBRARY_FIXTURE_ID = "abcdefghijk"
_CANCELLATION_FIXTURE = b"cancel-this-small-update-download"
_BAD_CHECKSUM_FIXTURE = b"this-is-not-the-published-update-payload"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _send_bytes(handler: BaseHTTPRequestHandler, body: bytes, content_type: str) -> None:
    handler.send_response(200)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _seed_preserved_data() -> dict:
    """Create a v1.1-compatible settings/Library fixture in the isolated CI data dir."""
    cfg = config.load_config()
    cfg.update(theme="light", accent="Blue", volume=42)
    # v1.1.0 did not know the v1.2.0 automatic-update preference. Write the
    # prior version's shape directly so this is a genuine legacy-data fixture.
    cfg.pop("auto_check_updates", None)
    utils.write_json(config.config_path(), cfg)

    store = Store()
    fixture = next((
        item for item in store.entries()
        if item.get("video_id") == EXPECTED_LIBRARY_FIXTURE_ID
    ), None)
    if fixture is None:
        fixture = store.add_entry({
            "video_id": EXPECTED_LIBRARY_FIXTURE_ID,
            "url": f"https://www.youtube.com/watch?v={EXPECTED_LIBRARY_FIXTURE_ID}",
            "title": "Installer update preservation fixture",
            "kind": "video",
            "filepath": "",
        })
    if not store.update_entry(fixture["id"], favorite=True):
        raise OSError("Could not seed the update-preservation Library favorite.")
    return {
        "settings_seeded": True,
        "legacy_config_format": "v1.1.0 (without auto_check_updates)",
        "library_favorite_seeded": True,
        "config_path": str(config.config_path()),
        "history_path": str(store.history_path),
    }


def _verify_preserved_data() -> dict:
    cfg = config.load_config()
    entries = Store().entries()
    favorite = next((
        item for item in entries
        if item.get("video_id") == EXPECTED_LIBRARY_FIXTURE_ID and item.get("favorite") is True
    ), None)
    if cfg.get("theme") != "light" or cfg.get("accent") != "Blue" or cfg.get("volume") != 42:
        raise ValueError("Installer update did not preserve the smoke-test settings.")
    if favorite is None:
        raise ValueError("Installer update did not preserve the favorited Library entry.")
    return {
        "settings_preserved": True,
        "library_favorite_preserved": True,
        "config_path": str(config.config_path()),
        "history_path": str(Store().history_path),
        "library_entry_count": len(entries),
    }


def _download_and_validate(installer: Path, portable: Path) -> dict:
    for artifact in (installer, portable):
        if not artifact.is_file() or artifact.is_symlink():
            raise ValueError(f"Expected a regular Windows update artifact: {artifact}")

    installer_version = installer.name.removeprefix("TubeDesk-Setup-").removesuffix("-win64.exe")
    portable_version = portable.name.removeprefix("TubeDesk-").removesuffix("-win64-portable.zip")
    if installer_version != portable_version:
        raise ValueError("Installer and portable ZIP versions do not match.")
    version, _ = updater.parse_stable_version(f"v{installer_version}")
    tag = f"v{version}"
    artifacts = {
        installer.name: {"path": installer, "sha256": _sha256(installer)},
        portable.name: {"path": portable, "sha256": _sha256(portable)},
    }
    server_state: dict = {"artifacts": artifacts}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            route = urlsplit(self.path).path
            if route == "/latest":
                base_url = server_state["base_url"]
                assets = []
                for name, record in artifacts.items():
                    assets.append({
                        "name": name,
                        "size": record["path"].stat().st_size,
                        "digest": f"sha256:{record['sha256']}",
                        "browser_download_url": f"{base_url}/assets/{name}",
                    })
                payload = {
                    "tag_name": tag,
                    "html_url": f"{updater.RELEASES_URL}/tag/{tag}",
                    "draft": False,
                    "prerelease": False,
                    "body": "Local test feed only; no GitHub release was created.",
                    "published_at": "2026-12-15T00:00:00Z",
                    "assets": assets,
                }
                _send_bytes(self, json.dumps(payload).encode("utf-8"), "application/json")
                return
            if route.startswith("/assets/"):
                name = route.removeprefix("/assets/")
                record = artifacts.get(name)
                if record is None:
                    self.send_error(404)
                    return
                path = record["path"]
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(path.stat().st_size))
                self.end_headers()
                with path.open("rb") as source:
                    for chunk in iter(lambda: source.read(256 * 1024), b""):
                        self.wfile.write(chunk)
                return
            if route == "/fixtures/cancel":
                _send_bytes(self, _CANCELLATION_FIXTURE, "application/octet-stream")
                return
            if route == "/fixtures/bad-checksum":
                _send_bytes(self, _BAD_CHECKSUM_FIXTURE, "application/octet-stream")
                return
            if route == "/fixtures/interrupted":
                path = artifacts[portable.name]["path"]
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(path.stat().st_size))
                self.end_headers()
                partial_bytes = min(256 * 1024, max(0, path.stat().st_size - 1))
                with path.open("rb") as source:
                    self.wfile.write(source.read(partial_bytes))
                    self.wfile.flush()
                self.close_connection = True
                return
            self.send_error(404)

        def log_message(self, _format, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    base_url = f"http://127.0.0.1:{server.server_port}"
    server_state["base_url"] = base_url
    server_thread = threading.Thread(target=server.serve_forever, name="local-update-feed", daemon=True)
    server_thread.start()
    manager = None

    try:
        client = updater.GithubReleaseClient(
            api_url=f"{base_url}/latest", allow_loopback_http=True,
        )
        manager = updater.UpdateManager(
            TEST_PREVIOUS_VERSION,
            state_path=utils.app_data_dir() / "controlled-update-state.json",
            client=client,
        )
        release = manager.check_for_updates(force=True)
        if release is None or release.version != version or not manager.update_available(release):
            raise ValueError("The local update feed did not produce an available versioned update.")

        downloaded: dict[str, Path] = {}
        for install_type in ("installer", "portable"):
            asset = release.asset_for(install_type)
            path = updater.download_asset(
                asset, tag_name=release.tag_name, install_type=install_type,
                allow_loopback_http=True,
            )
            if not updater.verify_download(path, asset):
                raise ValueError(f"The downloaded {install_type} artifact failed SHA-256 verification.")
            manager.record_download(release, asset, install_type, path)
            pending = manager.pending_update()
            if pending is None or pending.get("path") != str(path):
                raise ValueError(f"The downloaded {install_type} artifact was not accepted as a pending update.")
            downloaded[install_type] = path

        staged = updater.stage_portable_update(downloaded["portable"], version=version)
        if not (staged / "TubeDesk.exe").is_file():
            raise ValueError("The locally downloaded portable update was not staged completely.")

        fixture_dir = utils.app_data_dir() / "controlled-update-fixtures"
        cancellation_event = threading.Event()
        cancel_asset = updater.ReleaseAsset(
            name=release.asset_for("portable").name,
            url=f"{base_url}/fixtures/cancel",
            size=len(_CANCELLATION_FIXTURE),
            sha256=hashlib.sha256(_CANCELLATION_FIXTURE).hexdigest(),
        )
        cancel_path = fixture_dir / "cancel"

        def cancel_after_chunk(downloaded_bytes: int, _total: int) -> None:
            if downloaded_bytes:
                cancellation_event.set()

        try:
            updater.download_asset(
                cancel_asset, tag_name=release.tag_name, install_type="portable",
                destination_dir=cancel_path, cancel_event=cancellation_event,
                progress_callback=cancel_after_chunk, allow_loopback_http=True,
            )
        except updater.UpdateCanceled:
            pass
        else:
            raise ValueError("The local update download did not honor cancellation.")
        if list(cancel_path.glob("*.part")) or list(cancel_path.glob("TubeDesk-*.zip")):
            raise ValueError("A canceled local update left a partial or final artifact behind.")

        bad_asset = updater.ReleaseAsset(
            name=release.asset_for("portable").name,
            url=f"{base_url}/fixtures/bad-checksum",
            size=len(_BAD_CHECKSUM_FIXTURE),
            sha256="0" * 64,
        )
        bad_dir = fixture_dir / "bad-checksum"
        try:
            updater.download_asset(
                bad_asset, tag_name=release.tag_name, install_type="portable",
                destination_dir=bad_dir, allow_loopback_http=True,
            )
        except updater.UpdateError as exc:
            if "SHA-256" not in str(exc):
                raise
        else:
            raise ValueError("The local update download accepted an invalid checksum.")
        if list(bad_dir.glob("*.part")) or list(bad_dir.glob("TubeDesk-*.zip")):
            raise ValueError("A checksum-rejected local update left a partial or final artifact behind.")

        interrupted_asset = updater.ReleaseAsset(
            name=release.asset_for("portable").name,
            url=f"{base_url}/fixtures/interrupted",
            size=release.asset_for("portable").size,
            sha256=release.asset_for("portable").sha256,
        )
        interrupted_dir = fixture_dir / "interrupted"
        try:
            updater.download_asset(
                interrupted_asset, tag_name=release.tag_name, install_type="portable",
                destination_dir=interrupted_dir, allow_loopback_http=True,
            )
        except updater.UpdateError:
            pass
        else:
            raise ValueError("The local update download accepted an interrupted response.")
        if list(interrupted_dir.glob("*.part")) or list(interrupted_dir.glob("TubeDesk-*.zip")):
            raise ValueError("An interrupted local update left a partial or final artifact behind.")

        return {
            "test_feed": "127.0.0.1 only; no production release published",
            "version": release.version,
            "update_detected_from_test_previous_version": True,
            "installer_downloaded_and_verified": True,
            "portable_downloaded_and_verified": True,
            "portable_staged": str(staged),
            "installer_path_for_update_test": str(downloaded["installer"]),
            "checksum_failure_rejected_and_cleaned": True,
            "cancellation_honored_and_cleaned": True,
            "interrupted_response_rejected_and_cleaned": True,
        }
    finally:
        if manager is not None:
            manager.close()
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=5)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installer", type=Path)
    parser.add_argument("--portable", type=Path)
    parser.add_argument("--report", type=Path)
    preservation = parser.add_mutually_exclusive_group()
    preservation.add_argument("--seed-preserved-data", action="store_true")
    preservation.add_argument("--verify-preserved-data", action="store_true")
    args = parser.parse_args()
    try:
        if args.seed_preserved_data:
            report = _seed_preserved_data()
        elif args.verify_preserved_data:
            report = _verify_preserved_data()
        else:
            if args.installer is None or args.portable is None:
                parser.error("--installer and --portable are required for the local update-feed test.")
            report = _download_and_validate(args.installer, args.portable)
        text = json.dumps(report, indent=2, sort_keys=True)
        if args.report is not None:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(text + "\n", encoding="utf-8")
        print(text)
        return 0
    except (OSError, ValueError, updater.UpdateError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
