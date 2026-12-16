# TubeDesk 1.2.0 Windows acceptance checklist

**Status:** Pending physical Windows PC acceptance. GitHub Actions and local
tests are useful evidence, but do not replace testing on the release owner's PC.

Record the Windows edition/build, CPU architecture, package names, SHA-256
values, date, and results for each run. Use a disposable test account or back up
`%APPDATA%\TubeDesk` and the configured downloads folder before testing.

## Package and installation

- [ ] Download the portable ZIP, installer, and `SHA256SUMS.txt` from the official release; verify both package hashes.
- [ ] Extract the full portable ZIP to a writable folder and launch `TubeDesk.exe`.
- [ ] Install v1.1.0, add representative settings and Library entries, then upgrade using the v1.2.0 installer.
- [ ] Confirm settings, favorites, Library entries, queued task metadata, and configured download location survive the upgrade and restart.
- [ ] Confirm the installed shortcut, application icon/version metadata, and uninstaller work; verify uninstall removes TubeDesk's notification registration but leaves user data.
- [ ] Repeat startup and shutdown on Windows 10 22H2 and Windows 11 if both are in the supported test matrix.

## UI, playback, and media operations

- [ ] Search YouTube for publicly available content; inspect metadata and thumbnails and repeat a cached query.
- [ ] Open a public playlist/channel, browse results, and queue a small selection.
- [ ] Switch Dark/Light repeatedly while Search, Library, Downloads, Settings, and playback are active; record the slowest switch and confirm it is below 500 ms.
- [ ] Scroll a large Library, verify rows remain responsive, and check memory does not grow without bound.
- [ ] Play a local media file and a public video you are authorized to view; verify embedded playback and the browser/system-player fallback.
- [ ] Only if you have permission to save the selected media, test MP4, MP3 conversion, subtitles, pause/resume, cancel, retry, and recovery after a network interruption.

## Updates and notifications

- [ ] Use **Settings → About & updates** for manual checking; confirm the daily automatic check setting works after restart.
- [ ] Confirm update details and download progress are visible and that cancellation leaves no partial or staged corrupt file.
- [ ] Confirm a digest mismatch is rejected and no installer runs until explicitly confirmed.
- [ ] For an installed build, test a native update notification, click it while TubeDesk is running, and click one after TubeDesk has closed; verify it opens the intended update flow.
- [ ] For a portable build, verify the ZIP is staged in a new user-data location and the running folder is not replaced; manually copy only after backing up the current folder.
- [ ] Confirm installer updates and portable staging preserve settings and Library data.

## Evidence classification

Keep results separate: offline mocked tests; local-media tests; genuine
internet/YouTube tests; GitHub Actions Windows integration; and physical PC
acceptance. Record network/authentication restrictions and do not use
authentication, DRM, or copyright-restricted content without authorization.
