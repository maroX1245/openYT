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
| FFmpeg / FFprobe | Muxing, conversion, subtitles, and audio extraction | The selected BtbN `win64-gpl` build includes GPL components; applicable GPL/LGPL texts are included |
| BtbN FFmpeg-Builds | Windows FFmpeg binary build scripts | MIT; `licenses/BtbN-FFmpeg-Builds-LICENSE` |
| PyInstaller | Windows executable bootloader/build tooling | GPL-2.0 with the PyInstaller exception; `licenses/PyInstaller-COPYING.txt` |
| certifi | TLS CA bundle used by Requests | MPL-2.0; `licenses/certifi-LICENSE` |
| urllib3 | Requests transport dependency | MIT; `licenses/urllib3-LICENSE.txt` |
| idna | Requests URL handling dependency | BSD-3-Clause; `licenses/idna-LICENSE.md` |
| charset-normalizer | Requests text decoding dependency | MIT; `licenses/charset-normalizer-LICENSE` |
| darkdetect | CustomTkinter appearance support | BSD-3-Clause; `licenses/darkdetect-LICENSE` |

## FFmpeg and mpv source information

The Windows build downloads an x86-64 FFmpeg GPL release and a baseline x86-64
mpv runtime archive together with its matching `mpv-dev` archive, which supplies
`libmpv-2.dll`. The generated manifest lists and hashes both mpv archives and the
runtime tree. The upstream projects publish their build inputs and source at:

- FFmpeg: <https://github.com/FFmpeg/FFmpeg>
- FFmpeg Windows builds and build scripts: <https://github.com/FFmpeg-Builds/FFmpeg-Builds>
- mpv source and licenses: <https://github.com/mpv-player/mpv>
- Windows libmpv builds: <https://github.com/shinchiro/mpv-winbuild-cmake>

The bundled FFmpeg executables use the GPL build variant to support codecs used
by the app's audio conversion features. The upstream build and codec licenses
may impose source-distribution and attribution requirements in addition to the
license texts provided here. Keep the generated `DEPENDENCY_SOURCES.txt` with
any redistributed build and consult the upstream projects before redistributing
or modifying their binaries. No browser cookies, authentication tokens, user
settings, queue files, or downloaded media are included in releases.

## Product source

No separate license has been specified for TubeDesk's own source code. Third-party
licenses above do not grant rights to the TubeDesk source or artwork.
