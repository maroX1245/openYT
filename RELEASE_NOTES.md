# TubeDesk 1.1.0

## Highlights

- Restores pending downloads from the local queue after a clean restart and saves queue changes atomically.
- Adds cooperative per-item and global pause/resume, safer cancellation, retries, and duplicate-in-flight protection.
- Improves YouTube URL validation, friendly network/authentication/format errors, and packaged FFmpeg discovery.
- Keeps audio and video library items separate when both formats are downloaded.
- Adds an opt-in subtitle setting for MP4 downloads and persists window position as well as size.
- Adds bounded thumbnail workers, validates thumbnail hosts and sizes, and prevents stale search replies from replacing newer results.
- Improves Windows DPI/taskbar identity, embedded mpv DLL loading, file metadata, and shutdown handling.
- Builds both a portable ZIP and an Inno Setup installer; includes third-party notices and runtime dependency manifests.

## Verification notes

Automated tests use local mocks and fixtures. They do not make live YouTube requests,
and they do not establish that any current video can be searched or downloaded.
The Windows executable and installer are produced by the Windows GitHub Actions
workflow; Linux developer machines cannot cross-compile a native Windows PyInstaller
application.
