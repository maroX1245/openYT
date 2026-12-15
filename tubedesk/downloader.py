"""Download tasks and a bounded background worker manager."""
from __future__ import annotations

import os
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yt_dlp

from . import service, utils

QUALITIES = ["best", "2160p", "1440p", "1080p", "720p", "480p", "360p", "240p", "144p"]
AUDIO_FORMATS = ["mp3", "m4a", "opus", "flac", "wav", "best"]
BITRATES = ["best", "320", "256", "192", "128"]
BROWSERS = ["", "chrome", "edge", "firefox", "brave", "opera", "vivaldi", "chromium"]

VIDEO_FORMAT = {
    "best": "bv*+ba/b",
    "2160p": "bv*[height<=2160][ext=mp4]+ba[ext=m4a]/bv*[height<=2160]+ba/b[height<=2160]/b",
    "1440p": "bv*[height<=1440][ext=mp4]+ba[ext=m4a]/bv*[height<=1440]+ba/b[height<=1440]/b",
    "1080p": "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]/b",
    "720p": "bv*[height<=720][ext=mp4]+ba[ext=m4a]/bv*[height<=720]+ba/b[height<=720]/b",
    "480p": "bv*[height<=480][ext=mp4]+ba[ext=m4a]/bv*[height<=480]+ba/b[height<=480]/b",
    "360p": "bv*[height<=360][ext=mp4]+ba[ext=m4a]/bv*[height<=360]+ba/b[height<=360]/b",
    "240p": "bv*[height<=240][ext=mp4]+ba[ext=m4a]/bv*[height<=240]+ba/b[height<=240]/b",
    "144p": "bv*[height<=144]/b[height<=144]/b",
}

STATE_QUEUED = "queued"
STATE_RUNNING = "running"
STATE_PAUSED = "paused"
STATE_DONE = "done"
STATE_ERROR = "error"
STATE_CANCELED = "canceled"
STATE_CANCELING = "canceling"

_TERMINAL_STATES = {STATE_DONE, STATE_ERROR, STATE_CANCELED}
_IN_FLIGHT_STATES = {STATE_RUNNING, STATE_PAUSED, STATE_CANCELING}


def _new_task_id() -> str:
    import uuid
    return uuid.uuid4().hex[:12]


class TaskCanceled(Exception):
    """Internal cooperative cancellation signal."""


class _Logger:
    def __init__(self, task):
        self.task = task

    def debug(self, msg):
        pass

    def info(self, msg):
        pass

    def warning(self, msg):
        pass

    def error(self, msg):
        self.task.error_log = str(msg)


class DownloadTask:
    """A queued YouTube download or temporary playback-cache fetch."""

    def __init__(self, item: dict):
        item = item if isinstance(item, dict) else {}
        self.id = str(item.get("id") or _new_task_id())
        self.url = str(item.get("url") or "")
        self.video_id = str(item.get("video_id") or utils.extract_video_id(self.url) or "")
        self.title = str(item.get("title") or "Untitled")
        self.uploader = str(item.get("uploader") or "")
        self.thumbnail = str(item.get("thumbnail") or service.image_url(self.video_id))
        try:
            raw_duration = item.get("duration")
            self.duration = max(0, int(float(raw_duration))) if raw_duration is not None else None
        except (TypeError, ValueError, OverflowError):
            self.duration = None
        self.kind = item.get("kind") if item.get("kind") in ("video", "audio", "library") else "video"
        self.quality = item.get("quality") if item.get("quality") in QUALITIES else "1080p"
        self.audio_format = item.get("audio_format") if item.get("audio_format") in AUDIO_FORMATS else "mp3"
        self.bitrate = item.get("bitrate") if item.get("bitrate") in BITRATES else "best"
        self.subtitles = bool(item.get("subtitles"))
        self.sub_lang = str(item.get("sub_lang") or "en")[:32]
        self.embed_thumb = bool(item.get("embed_thumb", True))
        self.save_to = str(item.get("save_to") or "")
        saved_state = item.get("state")
        known_states = _TERMINAL_STATES | {STATE_QUEUED, STATE_RUNNING, STATE_PAUSED, STATE_CANCELING}
        self.state = saved_state if isinstance(saved_state, str) and saved_state in known_states else STATE_QUEUED
        try:
            self.progress = max(0.0, min(1.0, float(item.get("progress") or 0.0)))
        except (TypeError, ValueError):
            self.progress = 0.0
        self.speed: float | None = None
        self.eta: float | None = None
        self.message = ""
        self.error_log = ""
        self.filepath = str(item.get("filepath") or item.get("path") or "")
        self.canceled = False
        self.cancel_event = threading.Event()
        self._resume_event = threading.Event()
        self._resume_event.set()
        self.on_progress = None

    def to_dict(self) -> dict:
        return {
            "id": self.id, "url": self.url, "video_id": self.video_id, "title": self.title,
            "uploader": self.uploader, "thumbnail": self.thumbnail, "duration": self.duration, "kind": self.kind,
            "quality": self.quality, "audio_format": self.audio_format, "bitrate": self.bitrate,
            "subtitles": self.subtitles, "sub_lang": self.sub_lang, "embed_thumb": self.embed_thumb,
            "save_to": self.save_to, "state": self.state, "progress": self.progress,
            "filepath": self.filepath,
        }

    def cancel(self):
        self.canceled = True
        self.cancel_event.set()
        # Also wake a worker paused between yt-dlp progress callbacks.
        self._resume_event.set()

    def pause(self):
        if not self.canceled:
            self._resume_event.clear()

    def resume(self):
        self._resume_event.set()

    def _check_cancel(self):
        if self.canceled or self.cancel_event.is_set():
            raise TaskCanceled()

    def _wait_if_paused(self):
        while not self._resume_event.wait(0.2):
            self._check_cancel()
        self._check_cancel()

    # ------------------------------------------------------------------ options
    def build_opts(self, cfg: dict, logger) -> dict:
        opts = service.base_opts(cfg)
        outdir = utils.app_data_dir() / "playback" if self.kind == "library" else Path(
            self.save_to or cfg.get("download_dir") or utils.default_download_dir()).expanduser()
        utils.ensure_dir(outdir)
        template = "%(id)s.%(ext)s" if self.kind == "library" else "%(title).150B [%(id)s].%(ext)s"
        opts.update({
            "outtmpl": {"default": os.path.join(str(outdir), template)},
            "windowsfilenames": os.name == "nt",
            "restrictfilenames": False,
            "nopart": False,
            "overwrites": False,
            "continuedl": True,
            "consoletitle": False,
            "logger": logger,
            "progress_hooks": [self._progress_hook],
            "postprocessor_hooks": [self._pp_hook],
        })

        if self.kind == "audio":
            audio_format = self.audio_format if self.audio_format in AUDIO_FORMATS else "mp3"
            opts["format"] = "ba/b"
            opts["postprocessors"] = []
            if audio_format == "best":
                # Preserve the source audio codec; do not ask FFmpeg to convert to
                # a fictional "best" codec.
                if self.subtitles:
                    self._add_subs(opts)
            else:
                bitrate = self.bitrate if self.bitrate in BITRATES else "best"
                if bitrate == "best":
                    bitrate = "0"
                opts["postprocessors"] = [
                    {"key": "FFmpegExtractAudio", "preferredcodec": audio_format,
                     "preferredquality": str(bitrate)},
                    {"key": "FFmpegMetadata"},
                ]
                if self.embed_thumb:
                    opts["writethumbnail"] = True
                    opts["postprocessors"].append({"key": "EmbedThumbnail", "already_have_thumbnail": False})
                if self.subtitles:
                    self._add_subs(opts)
        else:
            opts["format"] = VIDEO_FORMAT.get(self.quality, VIDEO_FORMAT["1080p"])
            opts["merge_output_format"] = "mp4"
            opts["postprocessors"] = [{"key": "FFmpegMetadata"}] if self.kind == "video" else []
            if self.kind == "video" and self.subtitles:
                self._add_subs(opts)
        return opts

    def _add_subs(self, opts: dict):
        lang = (self.sub_lang or "en").strip().lower()
        opts["writesubtitles"] = True
        opts["writeautomaticsub"] = True
        opts["subtitleslangs"] = ["all"] if lang in ("all", "") else [lang, f"{lang}.*"]
        opts["subtitlesformat"] = "srt/best"
        opts.setdefault("postprocessors", []).append(
            {"key": "FFmpegSubtitlesConvertor", "format": "srt", "when": "post_process"}
        )

    # ------------------------------------------------------------------ hooks
    def _progress_hook(self, data):
        self._check_cancel()
        self._wait_if_paused()
        status = data.get("status")
        if status == "downloading":
            total = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
            downloaded = data.get("downloaded_bytes") or 0
            if total:
                # Leave space for merge/conversion work after the transfer ends.
                fraction = min(downloaded / total, 1.0) * 0.92
                if fraction > self.progress:
                    self.progress = fraction
            self.speed = data.get("speed")
            self.eta = data.get("eta")
            self.message = "Downloading…"
            self._notify()
        elif status == "finished":
            self.progress = max(self.progress, 0.92)
            self.message = "Processing…"
            self.speed = None
            self.eta = None
            self._notify()

    def _pp_hook(self, data):
        self._check_cancel()
        self._wait_if_paused()
        status = data.get("status")
        if status == "started":
            self.message = "Processing…"
            self._notify()
        elif status == "finished":
            self.progress = min(max(self.progress, 0.97), 1.0)
            self._notify()

    def _notify(self):
        callback = self.on_progress
        if callback:
            try:
                callback(self)
            except Exception:
                pass

    # ------------------------------------------------------------------ execute
    def run(self, cfg: dict):
        """Execute the download. This method must only be called by a worker."""
        logger = _Logger(self)
        try:
            self._check_cancel()
            self._wait_if_paused()
            parsed_url = service.parse_input(self.url)
            if parsed_url.get("type") != "video":
                raise service.ServiceError("Only individual YouTube video URLs can be downloaded.")
            self.url = parsed_url["url"]
            opts = self.build_opts(cfg, logger)
            self.message = "Starting…"
            self._notify()
            prepared_path = ""
            with yt_dlp.YoutubeDL(opts) as ydl:
                self._check_cancel()
                info = ydl.extract_info(self.url, download=True)
                if isinstance(info, dict):
                    try:
                        prepared_path = ydl.prepare_filename(info)
                    except Exception:
                        pass
            info = info if isinstance(info, dict) else {}
            candidates = [info.get("filepath"), prepared_path, info.get("_filename")]
            candidates.extend(
                download.get("filepath") for download in (info.get("requested_downloads") or [])
                if isinstance(download, dict)
            )
            path = next((str(candidate) for candidate in candidates
                         if candidate and os.path.isfile(str(candidate))), None)
            if path is None:
                raise RuntimeError("yt-dlp completed without a readable output file path.")
            self.filepath = path
            self.progress = 1.0
            self.state = STATE_DONE
            self.message = ""
            self.speed = None
            self.eta = None
            self._notify()
            return True
        except TaskCanceled:
            self.state = STATE_CANCELED
            self.message = "Canceled"
            self._notify()
            return False
        except Exception as exc:  # noqa: BLE001
            if self.canceled or self.cancel_event.is_set():
                self.state = STATE_CANCELED
                self.message = "Canceled"
                self._notify()
                return False
            detail = self.error_log or str(exc)
            self.state = STATE_ERROR
            self.message = service._friendly(exc)
            self.error_log = detail
            self._notify()
            return False


class DownloadManager:
    """Run downloads with a bounded pool, cooperative pause/cancel, and de-duplication."""

    def __init__(self, max_workers: int = 2):
        self._lock = threading.RLock()
        self._executor: ThreadPoolExecutor | None = None
        self.max_workers = max(1, min(4, int(max_workers or 2)))
        self._futures: dict[str, object] = {}
        self._queue: list[DownloadTask] = []
        self._active = 0
        self._paused = False
        self._shutdown = False
        self._cfg_snapshot: dict = {}
        self._on_change = None
        self._on_progress = None
        self._finished_cb = None

    def _ensure_executor(self):
        if self._executor is None:
            self._executor = ThreadPoolExecutor(max_workers=self.max_workers, thread_name_prefix="td-dl")

    def set_max_workers(self, count: int):
        with self._lock:
            count = max(1, min(4, int(count)))
            if count == self.max_workers:
                return
            self.max_workers = count
            if self._executor is not None:
                # Existing workers finish normally; the shared active counter keeps
                # the total number of live tasks within the new limit.
                self._executor.shutdown(wait=False, cancel_futures=False)
                self._executor = None
        self._pump()

    def set_config(self, cfg: dict):
        with self._lock:
            self._cfg_snapshot = dict(cfg or {})

    def queue(self) -> list[DownloadTask]:
        with self._lock:
            return list(self._queue)

    def persisted_queue(self) -> list[dict]:
        """Snapshot the queue so interrupted in-flight items resume after relaunch."""
        with self._lock:
            items = []
            for task in self._queue:
                if getattr(task, "_is_playback", False):
                    continue
                data = task.to_dict()
                if data["state"] in (STATE_RUNNING, STATE_PAUSED, STATE_CANCELING):
                    data["state"] = STATE_QUEUED
                items.append(data)
            return items

    def active_count(self) -> int:
        with self._lock:
            return self._active

    @staticmethod
    def _dedupe_key(task: DownloadTask):
        source = task.video_id or task.url.strip().lower()
        output = (task.audio_format, task.bitrate) if task.kind == "audio" else (task.quality,)
        return (source, task.kind, output, task.subtitles, task.sub_lang, task.save_to.casefold())

    def add(self, task: DownloadTask) -> DownloadTask:
        task.on_progress = self._on_task_progress
        with self._lock:
            if self._shutdown:
                raise RuntimeError("The download manager is shutting down.")
            key = self._dedupe_key(task)
            for queued in self._queue:
                if queued.state not in _TERMINAL_STATES and self._dedupe_key(queued) == key:
                    return queued
            self._queue.append(task)
        self._pump()
        self._emit_change()
        return task

    def remove(self, task_id: str) -> DownloadTask | None:
        with self._lock:
            victim = next((task for task in self._queue if task.id == task_id), None)
            if victim is None:
                return None
            in_flight = task_id in self._futures
            if in_flight:
                victim.cancel()
                victim.state = STATE_CANCELING
            else:
                self._queue.remove(victim)
        self._emit_change()
        return victim

    def cancel(self, task_id: str) -> bool:
        with self._lock:
            task = next((item for item in self._queue if item.id == task_id), None)
            if task is None or task.state in _TERMINAL_STATES:
                return False
            in_flight = task_id in self._futures
            task.cancel()
            task.state = STATE_CANCELING if in_flight else STATE_CANCELED
        self._emit_change()
        return True

    def cancel_all(self):
        with self._lock:
            for task in self._queue:
                if task.state in _TERMINAL_STATES:
                    continue
                in_flight = task.id in self._futures
                task.cancel()
                task.state = STATE_CANCELING if in_flight else STATE_CANCELED
        self._emit_change()

    def pause_task(self, task_id: str) -> bool:
        with self._lock:
            task = next((item for item in self._queue if item.id == task_id), None)
            if task is None or task.state not in (STATE_QUEUED, STATE_RUNNING):
                return False
            task.pause()
            task.state = STATE_PAUSED
        self._emit_change()
        return True

    def resume_task(self, task_id: str) -> bool:
        with self._lock:
            task = next((item for item in self._queue if item.id == task_id), None)
            if task is None or task.state != STATE_PAUSED:
                return False
            task.resume()
            task.state = STATE_RUNNING if task_id in self._futures else STATE_QUEUED
        self._pump()
        self._emit_change()
        return True

    def retry(self, task_id: str) -> bool:
        with self._lock:
            task = next((item for item in self._queue if item.id == task_id), None)
            if task is None or task.state not in (STATE_ERROR, STATE_CANCELED):
                return False
            task.canceled = False
            task.cancel_event.clear()
            task._resume_event.set()
            task.state = STATE_QUEUED
            task.progress = 0.0
            task.message = ""
            task.error_log = ""
            task.speed = None
            task.eta = None
        self._pump()
        self._emit_change()
        return True

    def clear_finished(self):
        with self._lock:
            self._queue = [task for task in self._queue if task.state not in _TERMINAL_STATES]
        self._emit_change()

    def pause(self):
        with self._lock:
            self._paused = True
            for task in self._queue:
                if task.state == STATE_RUNNING:
                    task.pause()
                    task.state = STATE_PAUSED
        self._emit_change()

    def resume(self):
        with self._lock:
            self._paused = False
            for task in self._queue:
                if task.state == STATE_PAUSED:
                    task.resume()
                    task.state = STATE_RUNNING if task.id in self._futures else STATE_QUEUED
        self._pump()
        self._emit_change()

    def is_paused(self) -> bool:
        with self._lock:
            return self._paused

    def _pump(self):
        with self._lock:
            if self._paused or self._shutdown:
                return
            self._ensure_executor()
            for task in self._queue:
                if self._active >= self.max_workers:
                    break
                if task.state != STATE_QUEUED or task.id in self._futures:
                    continue
                task.state = STATE_RUNNING
                self._active += 1
                cfg = dict(self._cfg_snapshot)
                try:
                    future = self._executor.submit(self._run_task, task, cfg)
                except Exception as exc:
                    self._active = max(0, self._active - 1)
                    task.state = STATE_ERROR
                    task.message = utils.clean_error(exc)
                    task.error_log = traceback.format_exc()
                    task._notify()
                    continue
                self._futures[task.id] = future

    def _run_task(self, task: DownloadTask, cfg: dict):
        try:
            task.run(cfg)
        except Exception as exc:  # noqa: BLE001
            task.state = STATE_ERROR
            task.message = utils.clean_error(exc) or "Unexpected error"
            task.error_log = traceback.format_exc()
            task._notify()
        finally:
            with self._lock:
                self._active = max(0, self._active - 1)
                self._futures.pop(task.id, None)
            self._emit_change()
            self._pump()

    def set_callbacks(self, on_change=None, on_progress=None, on_finished=None):
        with self._lock:
            self._on_change = on_change
            self._on_progress = on_progress
            self._finished_cb = on_finished

    def _on_task_progress(self, task: DownloadTask):
        if self._on_progress:
            try:
                self._on_progress(task)
            except Exception:
                pass
        if task.state in _TERMINAL_STATES and self._finished_cb:
            try:
                self._finished_cb(task)
            except Exception:
                pass

    def _emit_change(self):
        callback = self._on_change
        if callback:
            try:
                callback()
            except Exception:
                pass

    def shutdown(self):
        """Stop accepting work and cooperatively cancel running tasks without blocking Tk."""
        with self._lock:
            if self._shutdown:
                return
            self._shutdown = True
            for task in self._queue:
                if task.state in _TERMINAL_STATES:
                    continue
                in_flight = task.id in self._futures
                task.cancel()
                task.state = STATE_CANCELING if in_flight else STATE_CANCELED
            executor = self._executor
        if executor is not None:
            # Do not cancel submitted futures: their worker finally blocks own the
            # active counter, and each will observe its task's cancellation event.
            executor.shutdown(wait=False, cancel_futures=False)
