# TubeDesk 1.1.0

TubeDesk is a Windows desktop application for finding, organizing, playing, and managing permitted YouTube media downloads from one interface. Version 1.1.0 focuses on reliable queue recovery, safer download controls, a more resilient embedded player, and reproducible Windows packaging.

## Highlights

- Restores queued downloads after restart and writes queue changes atomically.
- Adds per-item and global pause/resume, safer cancellation, retries, and protection against duplicate in-flight downloads.
- Improves YouTube URL validation and provides clearer network, authentication, and format errors.
- Keeps audio and video library entries separate when both formats are saved.
- Adds an opt-in subtitle setting for MP4 downloads and persists window position and size.
- Bounds thumbnail workers, validates thumbnail sources and sizes, and prevents stale search results from replacing newer results.
- Improves Windows DPI/taskbar identity, embedded mpv loading, file metadata, and shutdown handling.
- Provides both a portable ZIP and an installer. The packaged application includes FFmpeg/FFprobe, the matching mpv runtime, dependency provenance, notices, and license files.

## Windows compatibility

- Target platform: **64-bit Windows 10 and Windows 11**.
- The release is built and packaged on a 64-bit GitHub Actions Windows runner. The packaged-app smoke test exercises startup/shutdown, libmpv loading and initialization, theme changes, local URL validation, local library/queue/settings persistence, and FFmpeg/FFprobe version reporting.
- The smoke test does not perform live YouTube searches, playback, or downloads. Windows 10 and Windows 11 editions are not separately matrix-tested.

## Install with the Windows installer

1. Download `TubeDesk-Setup-1.1.0-win64.exe` from the **Assets** section of this release.
2. Run the installer and follow the setup prompts. Administrator access is not required for a per-user installation.
3. Launch TubeDesk from the Start menu; a desktop shortcut can be selected during setup.

This release is unsigned. Windows SmartScreen may show an unknown-publisher prompt; obtain the installer from this repository's official Release page.

## Use the portable version

1. Download `TubeDesk-1.1.0-win64-portable.zip` from the **Assets** section of this release.
2. Extract the **entire** ZIP to a writable folder. Do not run `TubeDesk.exe` from inside the archive or separate it from the `_internal` folder and bundled files.
3. Run `TubeDesk.exe` from the extracted folder. No installer is required.

Settings, library metadata, queue data, thumbnails, and playback cache are stored under `%APPDATA%\TubeDesk`. Downloads are saved to the configured download folder.

## Known limitations

- Search, metadata, playback, and downloads depend on YouTube, network availability, and the formats available to yt-dlp. Videos may be unavailable because they are private, removed, age-restricted, geo-restricted, or otherwise unsupported.
- Live YouTube availability and current video playback/download behavior are not guaranteed by the local test suite or the packaged-app smoke test.
- TubeDesk does not bypass DRM, access restrictions, or copyright controls. Download only media you own or are authorized to save, and follow YouTube's terms and applicable law.
- This release targets Windows x64; it is not a native macOS or Linux build. The release is unsigned and may trigger SmartScreen warnings.

## Third-party acknowledgments and licenses

TubeDesk acknowledges the maintainers of Python 3.11 (PSF License), CustomTkinter and Pillow (MIT), yt-dlp (Unlicense), Requests (Apache-2.0), python-mpv/libmpv (GPL-2.0-or-later or LGPL-2.1-or-later), FFmpeg/FFprobe (the selected GPL build), PyInstaller (GPL-2.0 with its exception), and supporting libraries including certifi (MPL-2.0), idna/darkdetect (BSD-3-Clause), and urllib3/charset-normalizer (MIT). BtbN's FFmpeg build scripts are MIT-licensed.

The package includes applicable license texts in `licenses/` and a component summary in `THIRD_PARTY_NOTICES.md`. `DEPENDENCY_SOURCES.txt` records the exact upstream archive names, sizes, and published SHA-256 digests. Review the included notices and licenses before redistributing the application or its bundled binaries.

## Verification

The automated suite uses local mocks and fixtures; it makes no live YouTube requests. The Windows Actions workflow verifies the upstream dependency digests, tests and packages the app, inspects the resulting portable ZIP and installer, and runs the packaged Windows smoke test described above.
