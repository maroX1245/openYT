# Third-party software notices

TubeDesk includes and/or redistributes the software listed below. The complete
license texts are shipped in the `licenses/` directory and copied into the
portable and installed application. Versions actually used in a Windows build
are recorded in `DEPENDENCY_SOURCES.txt` beside the application executable.

| Component | Purpose | License / notice |
|---|---|---|
| Python 3.11 | Runtime | Python Software Foundation License; `licenses/Python-LICENSE.txt` |
| CustomTkinter | Desktop UI | MIT; `licenses/CustomTkinter-LICENSE` |
| yt-dlp | YouTube metadata and media transfer | Public domain / Unlicense; `licenses/yt-dlp-LICENSE` |
| Pillow | Image and thumbnail processing | MIT; `licenses/Pillow-LICENSE` |
| Requests | Release metadata, verified update downloads, and thumbnail HTTP requests | Apache-2.0; `licenses/Requests-LICENSE` and `licenses/Requests-NOTICE` |
| Windows-Toasts | Optional native Windows update notifications | Apache-2.0; `licenses/Windows-Toasts-LICENSE.txt` |
| PyWinRT runtime and Windows projections | Native Windows notification bindings | MIT; `licenses/WinRT-LICENSE.txt` |
| typing_extensions | WinRT runtime compatibility dependency | PSF-2.0; `licenses/typing_extensions-LICENSE.txt` |
| python-mpv | Python binding for libmpv | Dual-licensed GPL-2.0-or-later or LGPL-2.1-or-later; both texts are included |
| mpv / libmpv | Embedded playback engine | GPL-2.0-or-later or LGPL-2.1-or-later; see the included upstream license texts |
| FFmpeg / FFprobe | Muxing, conversion, subtitles, and audio extraction | GPL-3.0-or-later build (`--enable-gpl --enable-version3`); see the pinned provenance and source-review status below |
| BtbN FFmpeg-Builds | Windows FFmpeg binary build scripts | MIT; `licenses/BtbN-FFmpeg-Builds-LICENSE` |
| PyInstaller | Windows executable bootloader/build tooling | GPL-2.0 with the PyInstaller exception; `licenses/PyInstaller-COPYING.txt` |
| certifi | TLS CA bundle used by Requests | MPL-2.0; `licenses/certifi-LICENSE` |
| urllib3 | Requests transport dependency | MIT; `licenses/urllib3-LICENSE.txt` |
| idna | Requests URL handling dependency | BSD-3-Clause; `licenses/idna-LICENSE.md` |
| charset-normalizer | Requests text decoding dependency | MIT; `licenses/charset-normalizer-LICENSE` |
| darkdetect | CustomTkinter appearance support | BSD-3-Clause; `licenses/darkdetect-LICENSE` |

## Pinned FFmpeg build and source information

The Windows build uses this exact x86-64 FFmpeg/FFprobe GPL archive:

- Download URL: <https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip>
- Upstream release ID / asset ID: `485023503` / `891102764`
- Archive size: `205738041` bytes
- Archive SHA-256: `957a41d656f48c08d7e6ee651dfb8c43468e9d4b17f137fa98729328005b1370`
- Binary version: `N-130073-g2a475454f8-20261216`
- FFmpeg source revision: `2a475454f8a995d0ce2aee733c09ddc711376c5c`
- FFmpeg-Builds workflow source revision: `0b392d468c422feddf541738819e53fcc5a857c4`
- Build configuration includes `--enable-gpl --enable-version3`, making the FFmpeg build GPL-3.0-or-later.
- FFmpeg source: <https://github.com/FFmpeg/FFmpeg/tree/2a475454f8a995d0ce2aee733c09ddc711376c5c>
- FFmpeg-Builds source: <https://github.com/FFmpeg-Builds/FFmpeg-Builds/tree/0b392d468c422feddf541738819e53fcc5a857c4>

The fetcher checks the release ID, asset ID, asset size, download URL, digest,
version, and GPL configuration, and fails closed if the upstream `latest`
release no longer matches these pins. The release manifest also records the
runtime executable hashes.

The Windows build additionally downloads the baseline x86-64 mpv runtime and
matching `mpv-dev` archives from release `20261210`; `mpv-dev` supplies
`libmpv-2.dll`. The pinned runtime archive has SHA-256
`f91b579ecbbf620c7dcd4de100e5a79589fb5ea224e9d2e95c78c792d5eea63a`; the
matching development archive has SHA-256
`9f7cb0c52e4e1297aa5ab2e33fe59273b81646a8d93b9361042d8d4c875d3af5`.
The mpv source revision is
`afd386480c27e8556e9fdef503a9ca82ab754d4f`, and the Windows build workflow
source revision is `75033c1e5b207aee88d0c44a5839331ba64dfb5d`. Exact IDs, URLs,
sizes, hashes, and source links are written to `DEPENDENCY_SOURCES.txt`.
Upstream source/build projects include:

- mpv source and licenses: <https://github.com/mpv-player/mpv>
- Windows libmpv builds: <https://github.com/shinchiro/mpv-winbuild-cmake>

## Corresponding-source and legal review status

The FFmpeg archive is a static GPLv3-enabled build with many external codec and
support libraries. The application packages upstream license texts and records
the exact FFmpeg and FFmpeg-Builds revisions, but it does not currently include
a complete corresponding-source bundle or a validated written source offer for
FFmpeg and every enabled external library. The mpv source and build-workflow
revisions and archive hashes are recorded, but the exact license configuration
of those binaries and corresponding-source coverage for every bundled mpv
dependency also require verification.

Accordingly, this repository does **not** claim that all GPL/LGPL binary
redistribution requirements have been met. Obtain legal review, establish the
license/version and source for every statically linked codec/library in the
FFmpeg build and the mpv runtime, and provide corresponding source or a valid
source offer before publishing the Windows packages. Keep this notice and the
generated `DEPENDENCY_SOURCES.txt` with redistributed packages. No browser
cookies, authentication tokens, user settings, queue files, or downloaded
media are included in releases.

## Product source

No separate license has been specified for TubeDesk's own source code. Third-party
licenses above do not grant rights to the TubeDesk source or artwork.
