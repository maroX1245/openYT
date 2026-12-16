# TubeDesk

**A focused Windows desktop companion for searching, watching, organizing, and downloading YouTube videos.** TubeDesk brings a dark/light desktop interface, an embedded mpv player, and a personal media library together in one application.

![TubeDesk Search screen](docs/screenshots/search.png)

> TubeDesk is an independent project and is not affiliated with YouTube or Google. Use it only for content you are permitted to access and save.

## Features

| Feature | What it does |
|---|---|
| **YouTube search** | Search YouTube or paste a video, playlist, or channel URL. Results load in the background so the window stays responsive. |
| **Embedded player** | Play downloaded or fetched media with libmpv/mpv. If the player library is unavailable, TubeDesk offers system-player or browser playback instead. |
| **Video downloads** | Choose a default quality from best available through 144p. FFmpeg merges supported video/audio streams into MP4. |
| **Audio downloads** | Extract MP3, M4A, Opus, FLAC, WAV, or keep the best available audio stream; MP3 bitrate and cover art are supported. |
| **Subtitles** | Optionally download manual and automatic subtitles with MP4 downloads and choose a language. |
| **Playlists and channels** | Browse up to 200 available items and queue selected items individually or use the batch actions. |
| **Download queue** | Progress, transfer speed, ETA, pause/resume, cancel, retry, duplicate-in-flight protection, and queue restoration after restart. Pause takes effect at the next yt-dlp progress checkpoint. |
| **Personal library** | Keep played and downloaded items, filter by type or on-disk status, search, favorite, and open files. Audio and video downloads remain separate library entries. |
| **Watch progress** | Save playback position periodically and mark an item watched at the end. |
| **Appearance** | Switch dark/light mode and choose an accent color. Settings, download folder, concurrency, and playback preferences are persisted locally. |
| **In-app updates** | Windows builds can check official GitHub Releases, verify published SHA-256 digests, and offer a confirmed installer launch or safe portable staging. |
| **Diagnostics** | Export a small ZIP with runtime details and redacted rotating application logs; review it before sharing. |
| **Windows integration** | Product metadata and icon, Start Menu shortcut, optional desktop shortcut, and a standard uninstaller. |

### Screenshots

| Library | Downloads |
|---|---|
| ![TubeDesk Library](docs/screenshots/library.png) | ![TubeDesk Downloads](docs/screenshots/downloads.png) |

| Settings |
|---|
| ![TubeDesk Settings](docs/screenshots/settings.png) |

## Download and install

### Portable version

1. Open the [TubeDesk Releases](https://github.com/maroX1245/openYT/releases) page.
2. Download the `TubeDesk-*-win64-portable.zip` release asset. Releases produced by the updated workflow also include `SHA256SUMS.txt`; earlier releases may not.
3. When provided, verify the archive against `SHA256SUMS.txt` before extracting it.
4. Extract the **entire** ZIP to a writable folder. Keep `TubeDesk.exe` and its `_internal` directory together.
5. Run `TubeDesk.exe`.

No Python installation is required. The portable build includes the application runtime, mpv, FFmpeg/FFprobe, application assets, the dependency manifest, third-party notices, and license texts.

### Windows installer

Download `TubeDesk-Setup-*-win64.exe` from the Releases page. Releases produced by the updated workflow also include `SHA256SUMS.txt`; when provided, verify the installer against it before running. The setup wizard lets you choose the installation directory, creates a Start Menu shortcut, and offers an optional desktop shortcut. Uninstalling removes the installed application, shortcuts, and TubeDesk's per-user Windows notification identity/activator. User settings and library data are kept in the user's app-data folder unless the user removes them separately.

> Builds are currently unsigned. Windows SmartScreen may show a first-run warning; verify the download source and release checksums before continuing.

### In-app updates on Windows

Open **Settings → About & updates** to check manually or change the daily automatic-check preference. Update checks retrieve release metadata from the official GitHub API; they do not upload your library, downloads, cookies, or media. TubeDesk shows the published SHA-256 digest before downloading and verifies the downloaded file before offering it for use. An installer is launched only after a separate confirmation. For portable builds, TubeDesk extracts a verified ZIP into a new folder under your user-data directory; it never replaces the running folder, so close the app and manually copy the staged files after backing up your current portable folder. Installed Windows builds may show a native update notification whose activation can reopen TubeDesk; Windows notification settings or policy may instead cause an in-app fallback. Source builds and non-Windows systems use the official release page instead of an in-app installer.

## Windows requirements

- Windows 10 **22H2** or Windows 11, 64-bit.
- A 64-bit x86 processor; the current release does not target Windows ARM64.
- Internet access for YouTube search and online media operations.
- Disk space for the application and any media you choose to download.

The player is optional at runtime: if libmpv cannot initialize, local files can still be opened in the system's default player and YouTube links in the browser. FFmpeg is required for merging, audio conversion, and subtitle conversion; it is bundled in official Windows builds.

## Using TubeDesk

### Search and playback

1. Open **Search**, enter a query, or paste a YouTube video/playlist/channel URL.
2. Use **Play** to play a result, **MP4** or **MP3** to add it to the queue, or **Library** to save it for later.
3. A playlist or channel result shows batch actions. The app expands available entries into individual queue items; very large collections are capped at 200 items per lookup.
4. Double-click the video area to toggle Theater mode. The player bar includes seek, volume, mute, playback speed, previous/next, and play/pause controls.

### Downloads

The **Downloads** page shows current state and transfer progress. A task-level **Pause** takes effect when yt-dlp reaches its next progress hook (normally a fragment/chunk boundary); it cannot interrupt a request already blocked in the network stack. **Pause all** prevents new work from starting and cooperatively pauses running transfers. Canceled/failed tasks can be retried. In-flight duplicates with the same media type and options are not queued again.

On clean shutdown, pending work is saved to the local queue file. Incomplete `.part` downloads can resume on the next launch when yt-dlp supports it. Do not remove the queue or partial file if you want to resume.

### Library and favorites

Use the Library filters for all items, favorites, video, audio, or files on disk. Right-click a card to play, favorite/unfavorite, open its containing folder, copy its path, queue a new download, open the YouTube page, or remove the library entry. Removing an entry does **not** delete the downloaded media file.

### Settings

Settings include download folder, default video quality, concurrent downloads, subtitle language and opt-in subtitle downloads, autoplay, dark/light theme, accent color, optional local YouTube cookie sources, update checks, and diagnostic export. Changes are stored locally. Diagnostic archives contain a runtime summary and redacted application logs only; logs may still include error context or activity metadata, so inspect the archive before sharing it.

### Keyboard shortcuts

| Key | Action |
|---|---|
| `Space` | Play or pause |
| `Left` / `Right` | Seek backward/forward by 5 seconds |
| `Up` / `Down` | Adjust volume |
| `Enter` in Search | Start a search |
| Double-click video area | Toggle Theater mode |

## Troubleshooting

| Problem | What to try |
|---|---|
| Search/download says sign-in is required | Some videos require your own YouTube account. In Settings, you may select a local browser cookie source or a `cookies.txt` file you control. Close the browser if the browser database is locked. TubeDesk does not upload cookies or tokens. |
| YouTube rate-limits a request | Wait and retry later. Repeated requests can trigger temporary restrictions. |
| A video is private, removed, age-restricted, geo-restricted, or has no supported formats | TubeDesk reports the restriction when yt-dlp can identify it. Choose another video or quality; access restrictions are not bypassed. |
| Video plays externally instead of in TubeDesk | The optional mpv engine failed to initialize. Check the Windows release contains the `mpv-runtime` directory with `mpv-2.dll` and its sibling DLLs; the system-player/browser fallback remains available. |
| MP4 merge, MP3 conversion, or subtitle conversion fails | Verify that `ffmpeg.exe` and `ffprobe.exe` are present in the installation's runtime directory. Official builds bundle them. |
| The app will not start after extracting the portable ZIP | Extract the whole archive, not only the EXE. Keep `TubeDesk.exe`, `_internal`, and the bundled libraries together; try a folder your user account can write to. |
| SmartScreen shows an unknown-publisher warning | Current builds are unsigned. Download only from the official repository/release and compare any published checksum. |
| Where is my data? | `%APPDATA%\TubeDesk` on Windows: `config.json`, `history.json`, `queue.json`, `update_state.json`, `logs\`, `thumbnails\`, and playback cache. Downloads are saved separately to the configured download folder. |

## Privacy and responsible use

TubeDesk stores settings, library entries, queue metadata, thumbnails, and playback cache locally. If you opt into browser cookies or a `cookies.txt` path, yt-dlp reads that data locally to make the request you asked for; TubeDesk does not send cookies or personal download data to the TubeDesk repository or GitHub Actions. Update checks request public release metadata from GitHub and do not include library or download data. Diagnostic export redacts common credential patterns but can retain technical error context or activity metadata; inspect the archive before sharing. Never commit cookies, tokens, browser profiles, user settings, media files, or personal data to this project.

Only download media you own or have permission to save. Respect YouTube's Terms of Service, applicable copyright law, and creator rights. TubeDesk does not implement DRM circumvention or unauthorized access mechanisms.

## Developer setup

### Prerequisites

- 64-bit Python 3.11 or later.
- Windows for the native Windows GUI/package build. On Linux/macOS, pure unit tests and source-level checks work; Tk tests run only where Tk can create a window.
- For local Windows packaging: Inno Setup 6 and 7-Zip. The dependency fetcher validates archive members with `py7zr` and prefers 7-Zip for extraction because the pinned mpv archives use BCJ2; `py7zr` is the fallback when 7-Zip is unavailable.

### Install and run

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt
python main.py
```

On Linux/macOS, activate `.venv` with the platform's shell and run `python main.py`. If Tk is not installed or no graphical display is available, run the headless unit tests instead.

Set `TUBEDESK_DATA_DIR` to a temporary directory to isolate local settings and library data during development.

### Tests and quality checks

```bash
python -m pytest -q
python -m compileall -q tubedesk tests scripts
```

Tests use mocked yt-dlp/player responses and local temporary files. They deliberately do not claim live YouTube availability. The Windows workflow also performs a native Tk startup/shutdown smoke test where available and checks that the executable contains the required runtime files and version metadata.

The [Windows acceptance checklist](docs/windows-acceptance-checklist.md) covers final physical-PC tests that GitHub Actions cannot establish.

### Build Windows artifacts

On a 64-bit Windows PC:

1. Install Python 3.11+, Inno Setup 6, and 7-Zip.
2. Run `build.bat`.
3. Find the portable ZIP under `dist\artifacts\` and the installer under `dist\installer\`.

The build pins the baseline x86-64 mpv runtime and matching `mpv-dev` archives from release `20261210` (`mpv-dev` supplies `libmpv-2.dll`). FFmpeg is locked to the x86-64 GPL asset with SHA-256 `957a41d656f48c08d7e6ee651dfb8c43468e9d4b17f137fa98729328005b1370`, version `N-130073-g2a475454f8-20261216`, and FFmpeg source revision `2a475454f8a995d0ce2aee733c09ddc711376c5c`; the fetcher fails closed if upstream metadata changes. The build records source revisions, download provenance, archive/runtime hashes, and license details in `DEPENDENCY_SOURCES.txt`. Hash-verified local assets are cached under the ignored `packaging/` directory. PyInstaller runs in **onedir** mode; the `_internal` folder must travel with `TubeDesk.exe`. The FFmpeg GPLv3 source-distribution obligations still require legal review before redistributing the packages.

### GitHub Actions

`.github/workflows/build-windows.yml` runs tests and packages the portable ZIP plus Inno Setup installer on pushes to `main`, on manual dispatch, and on `v*` tags. Artifacts are retained for 30 days. A version tag publishes both files as GitHub Release assets. Only the release job has `contents: write`; ordinary build/test jobs are read-only.

## Architecture

```text
main.py
  └── tubedesk.app.TubeDeskApp (CustomTkinter UI and Tk-thread event pump)
       ├── SearchView ─── service.py (validated YouTube inputs + yt-dlp)
       ├── DownloadsView ─ downloader.py (bounded workers, queue, pause/cancel/retry)
       ├── LibraryView ─── store.py (local history, favorites, watch progress)
       ├── SettingsView ── config.py (validated, atomic JSON persistence)
       ├── UpdateManager ─ updater.py (GitHub release validation, digest checks, safe staging)
       └── PlayerBackend ─ player.py (embedded libmpv with external fallback)

logging_setup.py ─────── rotating local logs and privacy-conscious diagnostics export
scripts/fetch_deps.py ─ downloads/checksums/records mpv + FFmpeg build inputs
TubeDesk.spec          ─ PyInstaller onedir application layout
installer/TubeDesk.iss ─ Inno Setup x64 installer/uninstaller/shortcuts
```

### Project layout

```text
.
├── .github/workflows/build-windows.yml
├── assets/                 # application icon and brand artwork
├── docs/screenshots/       # product screenshots used above
├── installer/              # Inno Setup script and Windows version metadata
├── licenses/               # upstream third-party license texts
├── scripts/fetch_deps.py   # fetch and verify native Windows dependencies
├── tests/                  # offline unit and UI smoke tests
├── tubedesk/               # UI, services, download manager, player, persistence
├── main.py
├── requirements.txt
├── requirements-dev.txt
└── TubeDesk.spec
```

## Licensing

No separate license has been specified for TubeDesk's own source code or artwork. Third-party component license texts and attribution details are in [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) and [`licenses/`](licenses/). Official Windows packages include these notices. In particular, the selected FFmpeg build uses GPL components; review the upstream requirements and dependency manifest before redistributing modified binaries.
