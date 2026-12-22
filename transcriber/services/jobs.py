"""Jobs on disk, one worker thread, and the legacy transcripts."""

import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

from ..core.config import Settings
from ..core.errors import AppError, Cancelled
from . import subtitles
from .media import media_kind

logger = logging.getLogger(__name__)

RUNNING = ("downloading", "transcribing")
JOB_ID = re.compile(r"[0-9a-f]{32}")


def now(timestamp: float | None = None) -> str:
    moment = (
        datetime.now(timezone.utc)
        if timestamp is None
        else datetime.fromtimestamp(timestamp, timezone.utc)
    )
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _replace(source: str, target: Path) -> None:
    # On Windows a scanner or indexer can hold the target open for a moment.
    for attempt in range(20):
        try:
            return os.replace(source, target)
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)


def write_json(path: Path, data) -> None:
    text = json.dumps(data, ensure_ascii=False)
    handle, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(text)
        _replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def new_record(job_id: str, title: str, source: dict, options: dict) -> dict:
    created = now()
    return {
        "id": job_id,
        "title": title,
        "source": source,
        "status": "queued",
        "progress": 0,
        "stage": "queued",
        "options": options,
        "language": options["language"],
        "duration": None,
        "media_file": None,
        "kind": "audio",
        "timed": True,
        "segment_count": 0,
        "created_at": created,
        "finished_at": None,
        "error": None,
        "queued_at": datetime.now(timezone.utc).timestamp(),
    }


class StorageInUse(RuntimeError):
    pass


def lock_storage(folder: Path):
    """Hold an exclusive lock until the returned file is closed; a crash releases it too."""
    file = (folder / ".lock").open("a+b")
    try:
        if os.name == "nt":
            import msvcrt

            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        file.close()
        raise StorageInUse(f"Transcriber is already running with the storage {folder}") from None
    return file


class JobStore:
    def __init__(self, settings: Settings, engine, downloader):
        self.settings = settings
        self.engine = engine
        self.downloader = downloader
        self.root = settings.storage_dir / "jobs"
        self.legacy_dir = settings.storage_dir / "transcriptions"
        self.records: dict[str, dict] = {}
        self.listeners: list = []
        self._lock = threading.RLock()
        self._wake = threading.Condition(self._lock)
        self._queue: deque[str] = deque()
        self._running: tuple[str, threading.Event] | None = None
        self._stopping = False
        self._thread: threading.Thread | None = None
        self._leftovers: set[Path] = set()
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock_file = lock_storage(settings.storage_dir)
        self._load()

    # Loading

    def _load(self) -> None:
        deleted = set()
        for folder in self.root.iterdir():
            if not (folder.is_dir() and JOB_ID.fullmatch(folder.name)):
                continue
            path = folder / "job.json"
            if not path.exists():
                shutil.rmtree(folder, ignore_errors=True)  # interrupted upload or delete
                continue
            try:
                record = read_json(path)
                if record.get("deleted"):
                    deleted.add(folder.name)
                    continue
                self.records[record["id"]] = record
            except (OSError, ValueError, KeyError):
                logger.error("Skipping unreadable job %s", folder.name, exc_info=True)

        for text in sorted(self.legacy_dir.glob("*.txt")):
            job_id = hashlib.md5(text.name.encode(), usedforsecurity=False).hexdigest()
            if job_id not in self.records and job_id not in deleted:
                self.records[job_id] = self._legacy_record(job_id, text)

        for record in self.records.values():
            if record["status"] in RUNNING:
                record["status"] = "failed"
                record["error"] = {
                    "code": "interrupted",
                    "message": "The app stopped during this job; retry it.",
                }
                record["finished_at"] = now()
                self._save(record)
        queued = [r for r in self.records.values() if r["status"] == "queued"]
        self._queue.extend(r["id"] for r in sorted(queued, key=lambda r: r["queued_at"]))

    def _legacy_record(self, job_id: str, path: Path) -> dict:
        record = new_record(
            job_id,
            path.stem,
            {"type": "legacy", "url": None},
            {"language": None, "model": self.settings.default_model, "task": "transcribe"},
        )
        modified = now(path.stat().st_mtime)
        record.update(
            status="completed",
            progress=100,
            stage="done",
            timed=False,
            created_at=modified,
            finished_at=modified,
            legacy_file=path.name,
        )
        record["segment_count"] = len(self._legacy_transcript(record)["segments"])
        return record

    def _legacy_transcript(self, record: dict) -> dict:
        try:
            text = (self.legacy_dir / record["legacy_file"]).read_text("utf-8", errors="replace")
        except OSError:
            text = ""
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        segments = [
            {"id": f"s{n}", "start": 0.0, "end": 0.0, "text": line, "words": []}
            for n, line in enumerate(lines, 1)
        ]
        return {
            "revision": 1,
            "language": None,
            "timed": False,
            "edited": False,
            "segments": segments,
        }

    # Lifecycle

    def start(self) -> None:
        self._stopping = False
        if self._lock_file.closed:
            self._lock_file = lock_storage(self.settings.storage_dir)
        self._thread = threading.Thread(target=self._work, name="transcriber", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        with self._lock:
            self._stopping = True
            if self._running:
                self._running[1].set()  # leaves the status on disk, so restart sees it
            self._wake.notify_all()
        if self._thread:
            self._thread.join(timeout=5)
        self._lock_file.close()

    # Persistence and events

    def folder(self, job_id: str) -> Path:
        return self.root / job_id

    def _save(self, record: dict) -> None:
        folder = self.folder(record["id"])
        folder.mkdir(parents=True, exist_ok=True)
        write_json(folder / "job.json", record)

    def _commit(self, record: dict, **changes) -> None:
        """Save first, so that a failed write leaves memory as it was."""
        self._save({**record, **changes})
        record.update(changes)

    def _emit(self, event: dict) -> None:
        for listener in self.listeners:
            listener(event)

    def _changed(self, record: dict) -> None:
        self._emit({"type": "job", "job": self.public(record)})

    def _queue_moved(self) -> None:
        for job_id in self._queue:
            self._changed(self.records[job_id])

    def public(self, record: dict) -> dict:
        with self._lock:
            keys = (
                "id title source status progress stage options language duration "
                "timed segment_count created_at finished_at error"
            ).split()
            job = {key: record[key] for key in keys}
            job["queue_position"] = (
                self._queue.index(record["id"]) + 1 if record["id"] in self._queue else None
            )
            job["media"] = {"kind": record["kind"], "available": self._media(record) is not None}
            return job

    def _media(self, record: dict) -> Path | None:
        if not record["media_file"]:
            return None
        path = self.folder(record["id"]) / record["media_file"]
        return path if path.is_file() else None

    # Operations

    def _record(self, job_id: str) -> dict:
        record = self.records.get(job_id)
        if record is None:
            raise AppError("not_found", "This job does not exist; open the library.", 404)
        return record

    def get(self, job_id: str) -> dict:
        with self._lock:
            return self.public(self._record(job_id))

    def media_path(self, job_id: str) -> Path:
        with self._lock:
            path = self._media(self._record(job_id))
        if path is None:
            raise AppError("media_missing", "The media of this job is no longer stored.", 404)
        return path

    def search(self, q: str, status: str | None, limit: int, offset: int) -> dict:
        with self._lock:
            found = [
                r
                for r in self.records.values()
                if q.casefold() in r["title"].casefold() and (not status or r["status"] == status)
            ]
            found.sort(key=lambda r: (r["created_at"], r["queued_at"]), reverse=True)
            return {
                "items": [self.public(r) for r in found[offset : offset + limit]],
                "total": len(found),
            }

    @staticmethod
    def new_id() -> str:
        return uuid.uuid4().hex

    def add(self, record: dict) -> dict:
        with self._lock:
            self._save(record)
            self.records[record["id"]] = record
            self._queue.append(record["id"])
            self._changed(record)
            self._wake.notify_all()
            return self.public(record)

    def rename(self, job_id: str, title: str) -> dict:
        with self._lock:
            record = self._record(job_id)
            self._commit(record, title=title)
            self._changed(record)
            return self.public(record)

    def cancel(self, job_id: str) -> dict:
        with self._lock:
            record = self._record(job_id)
            if record["status"] not in ("queued", *RUNNING):
                raise AppError("invalid_state", "Only unfinished jobs can be cancelled.", 409)
            self._commit(record, status="cancelled", progress=None, finished_at=now())
            if self._running and self._running[0] == job_id:
                self._running[1].set()
            if job_id in self._queue:
                self._queue.remove(job_id)
            self._changed(record)
            self._queue_moved()
            return self.public(record)

    def retry(self, job_id: str) -> dict:
        with self._lock:
            record = self._record(job_id)
            if record["status"] not in ("failed", "cancelled"):
                raise AppError(
                    "invalid_state", "Only failed or cancelled jobs can be retried.", 409
                )
            if record["source"]["type"] != "url" and self._media(record) is None:
                raise AppError("media_missing", "The file is gone; upload it again.", 409)
            self._commit(
                record,
                status="queued",
                stage="queued",
                progress=0,
                error=None,
                finished_at=None,
                queued_at=datetime.now(timezone.utc).timestamp(),
            )
            self._queue.append(job_id)
            self._changed(record)
            self._wake.notify_all()
            return self.public(record)

    def delete(self, job_id: str) -> None:
        with self._lock:
            record = self._record(job_id)
            if self._running and self._running[0] == job_id:
                self._running[1].set()
            if job_id in self._queue:
                self._queue.remove(job_id)
            del self.records[job_id]
            folder = self.folder(job_id)
            if record.get("legacy_file"):
                # The old text file is never touched; a marker hides the job instead.
                shutil.rmtree(folder, ignore_errors=True)
                folder.mkdir(parents=True, exist_ok=True)
                write_json(folder / "job.json", {"id": job_id, "deleted": True})
            else:
                (folder / "job.json").unlink(missing_ok=True)
                shutil.rmtree(folder, ignore_errors=True)
                if folder.exists():
                    self._leftovers.add(folder)
            self._emit({"type": "deleted", "id": job_id})
            self._queue_moved()

    # Transcripts

    def _load_transcript(self, record: dict, name: str = "transcript.json") -> dict:
        path = self.folder(record["id"]) / name
        if path.is_file():
            return read_json(path)
        if record.get("legacy_file"):
            return self._legacy_transcript(record)
        raise AppError("not_ready", "The transcript is not ready yet.", 409)

    def transcript(self, job_id: str) -> dict:
        with self._lock:
            record = self._record(job_id)
            if record["status"] != "completed":
                raise AppError("not_ready", "The transcript is not ready yet.", 409)
            return self._load_transcript(record)

    def _write_transcript(self, record: dict, transcript: dict) -> dict:
        self.folder(record["id"]).mkdir(parents=True, exist_ok=True)
        write_json(self.folder(record["id"]) / "transcript.json", transcript)
        self._commit(record, segment_count=len(transcript["segments"]))
        self._changed(record)
        return transcript

    def save_transcript(self, job_id: str, revision: int, segments: list[dict]) -> dict:
        with self._lock:
            current = self.transcript(job_id)
            if revision != current["revision"]:
                raise AppError(
                    "revision_conflict", "The transcript changed elsewhere; reload it.", 409
                )
            segments = [
                {**s, "start": round(s["start"], 3), "end": round(s["end"], 3)} for s in segments
            ]
            subtitles.validate(segments, current["timed"])
            previous = {s["id"]: s for s in current["segments"]}
            saved = [self._merged(s, previous.get(s["id"])) for s in segments]
            return self._write_transcript(
                self.records[job_id],
                {**current, "revision": revision + 1, "edited": True, "segments": saved},
            )

    @staticmethod
    def _merged(segment: dict, previous: dict | None) -> dict:
        start, end, text = segment["start"], segment["end"], segment["text"]
        words = segment.get("words")
        unchanged = previous is not None and previous["text"] == text
        if words is None:
            words = previous.get("words") if unchanged else []
        elif not unchanged and "".join("".join(w["text"] for w in words).split()) != "".join(
            text.split()
        ):
            words = []
        # Words left outside a moved segment would point at the wrong moment.
        if words and (words[0]["start"] < start - 0.05 or words[-1]["end"] > end + 0.05):
            words = []
        return {
            "id": segment["id"],
            "start": start,
            "end": end,
            "text": segment["text"],
            "words": words or [],
        }

    def reset_transcript(self, job_id: str) -> dict:
        with self._lock:
            current = self.transcript(job_id)
            record = self.records[job_id]
            original = self._load_transcript(record, "original.json")
            return self._write_transcript(
                record, {**original, "revision": current["revision"] + 1, "edited": False}
            )

    # Worker

    def _work(self) -> None:
        while True:
            with self._lock:
                self._wake.wait_for(lambda: self._queue or self._stopping)
                if self._stopping:
                    return
                job_id = self._queue.popleft()
                token = threading.Event()
                self._running = (job_id, token)
                self._queue_moved()
            try:
                self._run(job_id, token)
            except Exception:
                logger.exception("Worker error on job %s", job_id)
            finally:
                with self._lock:
                    self._running = None
                    if job_id not in self.records:
                        self._discard(job_id)
                    self._remove_leftovers()

    def _discard(self, job_id: str) -> None:
        folder = self.folder(job_id)
        if not (folder / "job.json").exists():
            shutil.rmtree(folder, ignore_errors=True)

    def _remove_leftovers(self) -> None:
        for folder in list(self._leftovers):
            shutil.rmtree(folder, ignore_errors=True)
            if not folder.exists():
                self._leftovers.discard(folder)

    def _update(self, job_id: str, token: threading.Event, save: bool = True, **changes) -> None:
        """Apply worker changes unless the run was cancelled or the job deleted."""
        with self._lock:
            if token.is_set():
                raise Cancelled
            record = self.records[job_id]
            if save:
                self._commit(record, **changes)
            else:
                record.update(changes)
            self._changed(record)

    def _progress(self, job_id: str, token: threading.Event):
        def report(fraction):
            value = None if fraction is None else max(0, min(99, int(fraction * 100)))
            with self._lock:
                if token.is_set():
                    raise Cancelled
                if self.records[job_id]["progress"] != value:
                    self._update(job_id, token, save=False, progress=value)

        return report

    def _run(self, job_id: str, token: threading.Event) -> None:
        stage = "transcribing"
        downloaded = False
        try:
            with self._lock:
                record = self.records.get(job_id)
                if record is None or record["status"] != "queued":
                    return
                media = self._media(record)
                url = record["source"]["url"]
                options = record["options"]
            progress = self._progress(job_id, token)

            if media is None:
                stage = "downloading"
                if not url:
                    raise AppError("media_missing", "The file is gone; upload it again.")
                self._update(job_id, token, status=stage, stage=stage, progress=0)
                self._remove_media(job_id)
                result = self.downloader(
                    url,
                    self.folder(job_id),
                    progress,
                    self.settings.max_upload_mb * 1024 * 1024,
                )
                media = result["path"]
                title = record["title"]
                if title == url:
                    title = result.get("title") or url
                self._update(
                    job_id,
                    token,
                    media_file=media.name,
                    kind=media_kind(media.suffix.lstrip(".")),
                    title=title,
                    duration=result.get("duration"),
                )
                downloaded = True

            stage = "transcribing"
            self._update(job_id, token, status=stage, stage="loading_model", progress=None)
            self.engine.load(options["model"])
            self._update(job_id, token, stage=stage, progress=0)
            result = self.engine.transcribe(media, options["language"], options["task"], progress)
            self._finish(job_id, token, result)
        except Cancelled:
            pass
        except Exception as exc:
            logger.warning("Job %s failed", job_id, exc_info=True)
            error = self._describe(exc, stage)
            try:
                self._update(job_id, token, status="failed", error=error, finished_at=now())
            except Cancelled:
                pass
            except OSError:
                logger.error("Could not save the failure of job %s", job_id, exc_info=True)
                with self._lock:
                    record = self.records[job_id]
                    record.update(status="failed", error=error, finished_at=now())
                    self._changed(record)
        if stage == "downloading" and not downloaded:
            self._remove_media(job_id)

    def _remove_media(self, job_id: str) -> None:
        for path in self.folder(job_id).glob("media.*"):
            try:
                path.unlink(missing_ok=True)
            except PermissionError:
                logger.warning("Could not remove %s yet", path)

    @staticmethod
    def _describe(exc: Exception, stage: str) -> dict:
        if isinstance(exc, AppError):
            return {"code": exc.code, "message": exc.message}
        if type(exc).__module__.split(".")[0] == "av":
            return {
                "code": "unsupported_media",
                "message": "No audio could be read; use a common audio or video format.",
            }
        if stage == "downloading":
            return {"code": "download_failed", "message": "The download failed; retry it."}
        return {
            "code": "transcription_failed",
            "message": "Transcription failed; check the server log, then retry.",
        }

    def _finish(self, job_id: str, token: threading.Event, result: dict) -> None:
        segments = []
        for segment in sorted(result["segments"], key=lambda s: s["start"]):
            text = segment["text"].strip()
            if not text:
                continue
            start = round(max(segment["start"], 0), 3)
            segments.append(
                {
                    "id": f"s{len(segments) + 1}",
                    "start": start,
                    "end": round(max(segment["end"], start + 0.001), 3),
                    "text": text,
                    "words": [
                        {
                            "start": round(w["start"], 3),
                            "end": round(w["end"], 3),
                            "text": w["text"].strip(),
                        }
                        for w in segment["words"]
                    ],
                }
            )
        transcript = {
            "revision": 1,
            "language": result["language"],
            "timed": True,
            "edited": False,
            "segments": segments,
        }
        with self._lock:
            if token.is_set():
                raise Cancelled
            record = self.records[job_id]
            write_json(self.folder(job_id) / "original.json", transcript)
            write_json(self.folder(job_id) / "transcript.json", transcript)
            duration = result.get("duration")
            self._update(
                job_id,
                token,
                status="completed",
                stage="done",
                progress=100,
                language=result["language"],
                duration=None if duration is None else round(duration, 3),
                kind=result.get("kind") or record["kind"],
                segment_count=len(segments),
                finished_at=now(),
            )
