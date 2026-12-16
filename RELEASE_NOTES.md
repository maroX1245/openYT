# TubeDesk 1.2.0

TubeDesk is a Windows desktop application for finding, organizing, playing, and managing permitted YouTube media downloads from one interface. Version 1.2.0 focuses on responsive in-place theme changes, bounded Search and Library rendering, a verified update flow, and improved diagnostics.

## Highlights

- Recolors existing views and dialogs in place when switching themes, preserving Search results, Library state, player media, Theater mode, and open windows.
- Adds bounded Search and Library result windows, lazy thumbnail work, a shared thumbnail cache, cancellation of stale searches, and short-lived search-result caching.
- Uses bounded background workers and a coalesced Tk-thread callback queue; batches Library saves to avoid repeated full-file writes.
- Adds a Windows GitHub Releases updater with strict release/asset validation, HTTPS-only downloads, published SHA-256 verification, cancellation, and re-verification before use.
- Requires confirmation before launching a verified installer. Portable updates are extracted to a new user-data staging directory and must be copied into place manually; the running folder is never overwritten.
- Adds optional native Windows update notifications for installed builds, including an AUMID activation host for notifications from earlier runs and user-scoped registration cleanup during uninstall. An in-app notification remains the fallback.
- Adds rotating local logs and a diagnostic ZIP export that includes redacted logs and runtime details, not media, browser profiles, or environment variables.
- Expands the Windows packaged smoke workflow to cover portable and installed builds, local embedded playback, repeated theme timing, persistence, Library virtualization/scroll working set, notification routing, and uninstall cleanup.
- Ships Windows-Toasts/WinRT notices and license files with the packaged application.
- Pins the FFmpeg build by release/asset ID, SHA-256, exact version, and FFmpeg source revision; the package manifest records the build-script revision and source links.
- Generates `SHA256SUMS.txt` from the final portable ZIP and Windows installer, then verifies it again before release publication.

## Windows compatibility

- Target platform: **64-bit Windows 10 and Windows 11**.
- Official Windows packages are built on a 64-bit GitHub Actions Windows runner. The workflow validates source tests, dependency digests, package contents, portable and installed startup, GUI behavior, and installer/uninstaller behavior.
- The smoke test uses local fixtures. It does not perform live YouTube searches, playback, or downloads, and its notification activation callback is simulated rather than a physical click on a Windows toast.

## Install with the Windows installer

1. Download `TubeDesk-Setup-1.2.0-win64.exe` from the **Assets** section of the official release.
2. Run the installer and follow the setup prompts. Administrator access is not required for a per-user installation.
3. Launch TubeDesk from the Start menu; a desktop shortcut can be selected during setup.

This release is unsigned. Windows SmartScreen may show an unknown-publisher prompt; obtain the installer from this repository's official Release page.

## Use the portable version

1. Download `TubeDesk-1.2.0-win64-portable.zip` from the **Assets** section of the official release.
2. Extract the **entire** ZIP to a writable folder. Do not run `TubeDesk.exe` from inside the archive or separate it from the `_internal` folder and bundled files.
3. Run `TubeDesk.exe` from the extracted folder. No installer is required.

Settings, library metadata, queue data, thumbnails, update state, logs, and playback cache are stored under `%APPDATA%\TubeDesk`. Downloads are saved to the configured download folder.

## In-app updates

Open **Settings → About & updates** to check manually or change the daily automatic-check preference. Update checks retrieve public release metadata from the official GitHub API; they do not upload your library, downloads, cookies, or media. TubeDesk displays the published SHA-256 digest before downloading and verifies the downloaded file before offering it for use. An installer is launched only after a separate confirmation. For portable builds, TubeDesk extracts a verified ZIP into a new folder under your user-data directory; close the app and manually replace your current folder after backing it up. Source builds and non-Windows systems use the official release page instead of an in-app installer.

## Known limitations

- Search, metadata, playback, and downloads depend on YouTube, network availability, and the formats available to yt-dlp. Videos may be unavailable because they are private, removed, age-restricted, geo-restricted, or otherwise unsupported.
- Live YouTube availability and current video playback/download behavior are not guaranteed by the local test suite or the packaged-app smoke test.
- Native Windows notifications can be unavailable because of Windows notification settings or environment policy; TubeDesk shows its in-app update notification instead.
- TubeDesk does not bypass DRM, access restrictions, or copyright controls. Download only media you own or are authorized to save, and follow YouTube's terms and applicable law.
- This release targets Windows x64; it is not a native macOS or Linux build. The release is unsigned and may trigger SmartScreen warnings.

## Third-party acknowledgments and licenses

TubeDesk acknowledges the maintainers of Python 3.11 (PSF License), CustomTkinter and Pillow (MIT), yt-dlp (Unlicense), Requests (Apache-2.0), Windows-Toasts (Apache-2.0), PyWinRT (MIT), python-mpv/libmpv (GPL-2.0-or-later or LGPL-2.1-or-later), FFmpeg/FFprobe (GPL-3.0-or-later build), PyInstaller (GPL-2.0 with its exception), and supporting libraries including certifi (MPL-2.0), idna/darkdetect (BSD-3-Clause), and urllib3/charset-normalizer (MIT). BtbN's FFmpeg build scripts are MIT-licensed.

The package includes license texts in `licenses/`, a component summary in `THIRD_PARTY_NOTICES.md`, and exact dependency provenance in `DEPENDENCY_SOURCES.txt`. The selected FFmpeg build uses `--enable-gpl --enable-version3`; its distribution is GPL-3.0-or-later. The FFmpeg source revision is linked in the manifest, but a complete corresponding-source package or valid source offer for FFmpeg and every enabled external codec has not yet been established. Legal review is a release gate; this release note does not claim that all redistribution obligations have been satisfied.

## Verification

The automated suite uses local mocks and fixtures; it makes no live YouTube requests. The Windows Actions workflow verifies upstream dependency digests, tests and packages the app, inspects the resulting portable ZIP and installer, runs the packaged Windows smoke tests, and checks that uninstall removes the app's per-user toast registration. Release assets are expected to include the portable ZIP, installer, and `SHA256SUMS.txt`; the workflow creates the sums from the final package bytes and validates them before publication. Official publication requires a successful Windows release build, resolved corresponding-source/legal review, and explicit release-owner approval.
