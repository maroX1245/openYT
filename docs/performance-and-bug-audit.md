# TubeDesk performance and reliability audit (pre-change baseline)

- **Baseline:** `main` / `v1.1.0`, commit `ebda17b118b9e6e462ddf369cd35520ee8e9824f`
- **Audit date:** 2026-12-15
- **Scope:** All tracked application, test, packaging, installer, workflow, dependency, and documentation files were inventoried and reviewed before architectural changes.

## Executive summary

The reported long theme switch is explained by the implementation, not by a single slow color update: `TubeDeskApp.apply_theme()` destroys and reconstructs the sidebar, player bar, and all four views. It also asks Search to restore results through `_on_results()` (which starts metadata enrichment again) and asks Library to refresh (which recreates every matching card and schedules thumbnail work). It closes the theater player window. Thus a theme toggle can trigger widget creation/destruction, image work, filesystem checks, and fresh network metadata requests. The view rebuild is the primary confirmed root cause of the multi-minute switch and is also a correctness/state-loss risk. Inspection of CustomTkinter 6.0 also found that every `CTkScrollableFrame` registers global wheel/Shift bindings but does not remove them in `destroy()`; rebuilding four scrollable views per toggle therefore leaks global handlers and can make later scrolling progressively more expensive.

The other primary responsiveness risks are unbounded one-thread-per-search requests, full-library card rendering on each refresh, synchronous image decode/resize in callbacks that run on Tk's event loop, synchronous JSON writes from UI actions, and an unbounded UI callback queue that receives every progress/time update.

## Measured baseline

Measurements below were taken in this Linux sandbox, not on the user's Windows PC. They are reproducible local baseline measurements, not claims about every Windows machine.

| Measurement | Result | Method / relevance |
|---|---:|---|
| Existing unit suite | **56 passed, 1 skipped** in **1.08 s** | `python -m pytest -q`; the Tk GUI smoke test skipped because this sandbox has no `tkinter` module/display. |
| 500 library inserts | **0.985 s** | `Store.add_entry()` called 500 times, including one atomic, indented full-history JSON rewrite per item. Batch import / Save All on the UI thread can therefore block. |
| Copy of 500 stored entries | **0.21 ms** | `Store.entries()` on the same fixture; the list copy is not the dominant library cost. |
| Resulting 500-entry history file | **110,299 bytes** | Same fixture. Each later mutation rewrites this file under the store lock. |
| 24 image fits/resizes | **2.671 s** | Current `fit_thumb()` on a synthetic 3840×2160 JPEG, target 224×126. Current row/card callbacks can run this Pillow decode/resize on the UI thread. This is an intentionally large-input stress measurement, not a typical YouTube thumbnail latency. |
| GUI startup/theme timings | **Not measurable here** | Python was built without `tkinter` (`ModuleNotFoundError: No module named 'tkinter'`) and no display is configured. No live YouTube query was made, so internet latency was not conflated with app processing. Windows CI will be needed for real Tk/packaged measurements. |

## Findings by area

### Critical: theme switch rebuilds the application UI

- `tubedesk/app.py::apply_theme()` destroys/recreates sidebar controls, the player bar and its Canvas, and all view instances. It also closes Theater mode and rebinds the mpv window handle.
- Search state restoration invokes `_on_results()` on a new `SearchView`; this starts duration/view-count enrichment again for flat results. If an old query was in progress, switching views can also restart it.
- Library state restoration calls `refresh()`, which synchronously filters the complete library, destroys all cards, rebuilds them, and requests thumbnails again.
- `SettingsView.apply_theme()` separately destroys and rebuilds every Settings control, losing unsaved widget values.
- Existing theme smoke coverage verifies state only; it does not time repeated switches, exercise every view/modal, or assert no new service requests. The rebuild path is consistent with the reported minutes-long switch and intermittent Tcl errors.

### Critical: excessive widget and thumbnail work

- Search renders up to 24 `VideoRow`s initially; each row creates a card, image label, duration label, title/meta labels, action frame, and several buttons. “Show more” calls `_on_results()` and destroys/recreates all currently shown rows, not just the next page.
- Library `refresh()` creates a card for every matching entry. There is no visible-window virtualization or batching; 500 entries produce hundreds of cards and repeated placeholder/image objects.
- `EntryCard` and `VideoRow` load/resize images through main-thread `_show()` / `_show_thumb()` callbacks. Thumbnail fetching is backgrounded, but image decoding, `ImageOps.fit`, and `CTkImage` creation happen when the Tk event pump invokes the callback.
- Placeholder images are regenerated for each card. There is no scaled-image LRU cache or in-flight cache keyed by video ID. Concurrent duplicate requests share a PID-only `.part` filename, so the same video may race while writing its cache file.
- The app-level worker pool is bounded, but callers ignore `submit()` returning `False`; large library refreshes silently drop later thumbnail jobs. The separate search enrichment pool has another worker/queue budget.

### High: search latency, cancellation, cache, and error visibility

- Search is moved off the Tk thread, but every submitted search starts a new daemon `threading.Thread`; obsolete network calls continue. Generation checks reject stale results only after the work completes.
- Search is button/Enter driven (not currently issued per keystroke), so there is no request debounce to remove from existing behavior. There is no query/result metadata cache, no pagination beyond the initial 24 flat items, and no cancellation mechanism in the service layer.
- Flat search results are shown before enrichment, which is a good base, but enrichment launches one full video-info extraction per missing duration/view count and may repeat after theme rebuilds. YouTube latency/retries (20s socket timeout, multiple retries) can make individual enrichment work very slow.
- Search errors are often reduced to broad, cleaned messages; background worker exceptions and most UI callback exceptions are otherwise swallowed without a diagnostic log.

### High: UI event queue and progress update pressure

- `TubeDeskApp.post()` appends every event to an unbounded `queue.Queue`. `_pump()` drains at most 200 callbacks every 80 ms. Download progress callbacks and mpv time observers can enqueue events faster than the UI can process them, producing stale progress work and input lag.
- Download row progress is posted on each yt-dlp progress hook. The task row reconfigures labels/progress for each event; completed-row file size checks may perform filesystem work while painting.
- The app polls mpv time for watch-position saving and Theater updates in the same pump loop. `Store.update_entry()` rewrites the entire history JSON synchronously from that loop.
- `workers.on_ui()` calls `widget.after()` from whichever thread invoked it; Tkinter calls from worker threads are not safe. The main app's `post()` queue is safer and should be the only cross-thread UI boundary.

### Medium: library/store filesystem work and large queues

- Library key releases call `refresh()` for every character; that filters all entries, destroys/rebuilds cards, and performs `os.path.isfile()` checks for the Ready filter. There is no debounce or incremental filter update.
- `Store.add_entry`, `update_entry`, `remove_entry`, and queue persistence write whole JSON documents synchronously. For 500 items, repeated writes accumulate and can block bulk UI actions. The baseline shows this is noticeable under batch operations but not sufficient by itself to explain a two-minute theme change.
- Queue rows are reused, which is better than Library/Search, but each queue rebuild still regrids all rows. Progress updates are not coalesced at the manager boundary.

### Medium: startup and player initialization

- All four views are created eagerly before the first window is shown; Settings constructs every control even when hidden.
- `mpv_available()` is called during status rendering and player init. The player loader can recursively scan candidate runtime trees and then `os.walk()` directories to register Windows DLL search paths. This work is synchronous during startup.
- Search, `yt-dlp`, CustomTkinter, Pillow, player and other modules are imported before window creation. The packaged exe has no startup timing instrumentation.
- Config and Store JSON are read synchronously on startup. These files are normally small, but malformed/slow storage has no logged diagnostic path.

### Medium: theme correctness and UI polish

- Widgets embed color values from global `theme.C` at construction, which drove the destructive rebuild workaround. Several modal/toast/native-menu and Theater colors are hard-coded; pending notifications/dialogs may not follow a theme change.
- Theme switching writes config synchronously and there is no guarded rollback if persistence fails.
- `show_view()` suppresses view activation exceptions; most components use broad `except: pass`, making intermittent Tcl errors hard to diagnose.
- `bind_all()` shortcuts are registered once per app instance and no explicit unbind is performed before root teardown. More importantly, the installed CustomTkinter 6.0 `CTkScrollableFrame` source adds global `<MouseWheel>` / Linux wheel and Shift-key bindings in each constructor, but its `destroy()` method does not remove those bindings. Because the app rebuilds/destroys four scrollable views per theme switch, repeated toggles accumulate stale global handlers; each later wheel event has to run every stale handler and validate the widget ancestry. This is a confirmed CustomTkinter binding leak and a likely contributor to degrading scroll responsiveness. Search itself does not add manual wheel bindings.

### Critical missing functionality: built-in updater and diagnostics

- No `tubedesk/updater.py`, release API client, update preference, download progress/cancel UI, update notification history, or secure installer/portable update flow exists.
- The Settings button only offers a source-mode `pip install -U yt-dlp`; frozen builds explicitly tell users to install a new release manually. It is not a product updater.
- No rotating application log, UI/thread exception capture, or privacy-safe diagnostic export exists.
- `tubedesk/utils.py::REPO_URL` points to `https://github.com/maroX1245/TubeDesk`, not the actual `maroX1245/openYT` repository. The installer script and release pipeline already point at the correct repository.

### Build/release constraints and existing strengths

- Existing GitHub Actions preserves a Windows x64 build, pinned mpv/mpv-dev dependencies, published-digest SHA-256 checks, FFmpeg/FFprobe validation, PyInstaller onedir layout, and Inno Setup packaging. This must remain intact.
- Existing release gate correctly requires a stable version-matching tag push and same-run artifact verification. The current `v1.1.0` release/tag must remain unchanged.
- Existing tests cover URL validation, queue controls, store/config behavior, packaging inputs, player wrappers, and a Windows packaged smoke path, but not search coalescing, cache/cancellation behavior, updater integrity/rollback, performance budgets, memory accumulation, or repeated view/theme behavior.

## Proposed order of work

1. Add logging/exception capture and unit-testable performance/update infrastructure without touching the v1.1.0 tag/release.
2. Replace destructive theme switching with in-place semantic color updates; add timed repeated-switch checks to the Windows smoke path.
3. Make library/search/thumbnail rendering bounded, cached, incremental and strictly Tk-thread-safe; coalesce worker events and background durable persistence.
4. Add a versioned, HTTPS-only GitHub Releases updater with digest verification, background checks/downloads, permission-gated installed updates, and a conservative portable manual-replacement path unless safe rollback/relaunch is proven on Windows.
5. Run local tests and the real `windows-latest` PyInstaller/installer/smoke workflow. This sandbox lacks Tk and Windows, so Windows CI results are required before release claims.

## Limitations

The two-minute behavior was reported by the user; it was not timed on that user's installed Windows executable. This audit directly identifies the destructive rebuild and repeated work that can produce it, and measures supporting CPU/storage operations locally. Final performance claims must be based on the packaged Windows smoke measurements and user-machine retest, not on Linux estimates alone.
