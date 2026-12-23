"""The queue, its single worker, and what can be done to a job."""

import errno
import logging
import shutil
import threading
import time
from collections import deque
from datetime import UTC, datetime
from pathlib import Path

from ..core.config import Settings
from ..core.errors import AppError, Cancelled, storage_full
from . import callbacks, cleanup, pipeline, subtitles, translation
from .engine import MODELS
from .preferences import Preferences
from .storage import ACTIVE, RUNNING, Storage, now

logger = logging.getLogger(__name__)

TICK = 60
TRANSLATION_KEYS = ("status", "ready", "stale", "edited", "model", "error")
FREE_BYTES = 64 * 1024 * 1024  # left on the disk for transcripts and the system


def file_name(name: str, version: str | None) -> str:
    return f"{name}.{version}.json" if version else f"{name}.json"


class JobStore:
    def __init__(self, settings: Settings, engine, downloader, translator):
        self.settings = settings
        self.engine = engine
        self.translator = translator
        self.downloader = downloader
        self.storage = Storage(settings)
        self.preferences = Preferences(settings)
        self.records = self.storage.load()
        self.listeners: list = []
        self.lock = threading.RLock()
        self._wake = threading.Condition(self.lock)
        self._queue: deque[str] = deque()
        self._running: tuple[str, threading.Event] | None = None
        self._stopping = False
        self._thread: threading.Thread | None = None
        self._closed = threading.Event()
        self._idle_since = time.monotonic()
        self._arriving: set[str] = set()
        self.callbacks = callbacks.Callbacks(self)
        self._resume()
        queued = [r for r in self.records.values() if r["status"] in ("queued", "translating")]
        self._queue.extend(r["id"] for r in sorted(queued, key=lambda r: r["queued_at"]))

    def _resume(self) -> None:
        """Queue again, once, the jobs that a stop interrupted."""
        for record in self.records.values():
            if record.get("callback") and not callbacks.is_valid(record["callback"]):
                logger.error("Dropping the unreadable callback of job %s", record["id"])
                record["callback"] = None
            kept = translation.usable(record.setdefault("translations", {}))
            if kept != record["translations"]:
                logger.error("Dropping unreadable translations of job %s", record["id"])
                record["translations"] = kept
            if record["status"] == "completed" and self._pending(record):
                self._resume_translation(record)
            if record["status"] not in RUNNING:
                continue
            if record.get("restarts"):
                message = "The app stopped twice during this job; retry it."
                error = {"code": "interrupted", "message": message}
                changes = {"status": "failed", "error": error, "finished_at": now()}
            else:
                changes = {"status": "queued", "stage": "queued", "progress": 0, "restarts": 1}
            self.settle(record, **changes)

    @staticmethod
    def _pending(record: dict) -> str | None:
        """The language a job is being translated to."""
        found = (k for k, t in record["translations"].items() if t["status"] == "pending")
        return next(found, None)

    def _resume_translation(self, record: dict) -> None:
        record["status"] = "translating"  # saved as completed
        if record["stage"] == "queued":
            return
        if record.get("restarts"):
            message = "The app stopped twice during this translation; ask for it again."
            error = {"code": "interrupted", "message": message}
            self.settle(record, **self.translated(record, status="failed", error=error))
        else:
            self.settle(record, status="translating", stage="queued", progress=0, restarts=1)

    # Lifecycle

    def start(self) -> None:
        self._stopping = False
        self.storage.open()
        self._thread = threading.Thread(target=self._work, name="transcriber", daemon=True)
        self._thread.start()
        self._closed.clear()
        threading.Thread(target=self._tend, name="cleanup", daemon=True).start()
        self.callbacks.start()

    def stop(self) -> None:
        with self.lock:
            self._stopping = True
            self._closed.set()
            self.callbacks.stop()
            if self._running:
                self._running[1].set()  # leaves the status on disk, so restart sees it
            self._wake.notify_all()
        if self._thread:
            self._thread.join(timeout=5)
        self.storage.close()

    # Persistence and events

    def _commit(self, record: dict, **changes) -> None:
        """Save first, so that a failed write leaves memory as it was."""
        self._add_callback(record, changes)
        self.storage.save({**record, **changes})
        record.update(changes)
        self.callbacks.wake()

    def settle(self, record: dict, **changes) -> None:
        """Commit what already happened: it stands, and calls back, even if it cannot be saved."""
        self._add_callback(record, changes)
        record.update(changes)
        try:
            self.storage.save(record)
        except OSError:
            logger.error("Could not save job %s", record["id"], exc_info=True)
        self.callbacks.wake()

    @staticmethod
    def _add_callback(record: dict, changes: dict) -> None:
        if record.get("callback") and "status" in changes:
            changes["callback"] = callbacks.after(record["callback"], changes["status"])

    def _emit(self, event: dict) -> None:
        for listener in self.listeners:
            listener(event)

    def changed(self, record: dict) -> None:
        self._emit({"type": "job", "job": self.public(record)})

    def _queue_moved(self) -> None:
        for job_id in self._queue:
            if job_id in self.records:  # an error here would end the worker
                self.changed(self.records[job_id])

    def public(self, record: dict) -> dict:
        with self.lock:
            keys = (
                "id title source status progress stage options language duration "
                "timed segment_count created_at finished_at error"
            ).split()
            job = {key: record[key] for key in keys}
            job["queue_position"] = (
                self._queue.index(record["id"]) + 1 if record["id"] in self._queue else None
            )
            job["translations"] = {
                language: {key: about.get(key) for key in TRANSLATION_KEYS}
                for language, about in record["translations"].items()
            }
            job["media"] = {
                "kind": record["kind"],
                "available": self.storage.media(record) is not None,
            }
            callback = record.get("callback")
            job["callback"] = callback and {k: callback[k] for k in ("status", "attempts")}
            media_at, job_at = self._expiry(record)
            job["keep"] = record.get("keep", False)
            job["media_expires_at"] = (
                now(media_at) if media_at is not None and job["media"]["available"] else None
            )
            job["expires_at"] = None if job_at is None else now(job_at)
            return job

    def _expiry(self, record: dict) -> tuple[float | None, float | None]:
        rule = self.preferences.rule
        return cleanup.expiry(record, rule("media_days"), rule("job_days"))

    # Operations

    def _record(self, job_id: str) -> dict:
        record = self.records.get(job_id)
        if record is None:
            raise AppError("not_found", "This job does not exist; open the library.", 404)
        return record

    def get(self, job_id: str) -> dict:
        with self.lock:
            return self.public(self._record(job_id))

    def media_path(self, job_id: str) -> Path:
        with self.lock:
            path = self.storage.media(self._record(job_id))
        if path is None:
            raise AppError("media_missing", "The media of this job is no longer stored.", 404)
        return path

    def search(self, q: str, status: str | None, limit: int, offset: int) -> dict:
        with self.lock:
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

    def claim(self, key: str | None) -> dict | None:
        """The job this Idempotency-Key already made, or None and the key is held until release."""
        if key is None:
            return None
        with self.lock:
            for record in self.records.values():
                if record.get("idempotency_key") == key:
                    return self.public(record)
            if key in self._arriving:
                message = "The first upload with this Idempotency-Key is still arriving."
                raise AppError("still_arriving", message, 409, {"Retry-After": "10"})
            self._arriving.add(key)
            return None

    def release(self, key: str | None) -> None:
        self._arriving.discard(key)  # no lock: this runs on the event loop

    def _check_queue(self) -> None:
        limit = self.settings.max_queue
        if limit and len(self._queue) >= limit:
            message = "The queue is full; try again later."
            raise AppError("queue_full", message, 429, {"Retry-After": "30"})

    def check_room(self, size: int = 0) -> None:
        """Refuse work before it arrives, when the queue or the disk has no room for it."""
        with self.lock:
            self._check_queue()
        if shutil.disk_usage(self.storage.root).free < size + FREE_BYTES:
            raise storage_full()

    def queue(self) -> dict:
        with self.lock:
            return {
                "waiting": len(self._queue),
                "running": self._running is not None,
                "limit": self.settings.max_queue or None,
            }

    def add(self, record: dict) -> dict:
        with self.lock:
            self._check_queue()
            try:
                self.storage.save(record)
            except OSError as exc:
                self.storage.discard(record["id"])
                if exc.errno == errno.ENOSPC:
                    raise storage_full() from None
                raise
            self.records[record["id"]] = record
            self._queue.append(record["id"])
            self.changed(record)
            self._wake.notify_all()
            return self.public(record)

    def edit(self, job_id: str, **changes) -> dict:
        with self.lock:
            record = self._record(job_id)
            self._commit(record, **changes)
            self.changed(record)
            return self.public(record)

    def cancel(self, job_id: str) -> dict:
        with self.lock:
            record = self._record(job_id)
            if record["status"] not in ACTIVE:
                raise AppError("invalid_state", "Only unfinished jobs can be cancelled.", 409)
            if record["status"] == "translating":  # the transcript stays
                self._commit(record, **self.translated(record, status="cancelled"))
            else:
                self._commit(record, status="cancelled", progress=None, finished_at=now())
            if self._running and self._running[0] == job_id:
                self._running[1].set()
            if job_id in self._queue:
                self._queue.remove(job_id)
            self.changed(record)
            self._queue_moved()
            return self.public(record)

    def retry(self, job_id: str) -> dict:
        with self.lock:
            record = self._record(job_id)
            if record["status"] not in ("failed", "cancelled"):
                raise AppError(
                    "invalid_state", "Only failed or cancelled jobs can be retried.", 409
                )
            if record["source"]["type"] != "url" and self.storage.media(record) is None:
                raise AppError("media_missing", "The file is gone; upload it again.", 409)
            self._check_queue()
            self._commit(
                record,
                status="queued",
                stage="queued",
                progress=0,
                error=None,
                finished_at=None,
                restarts=0,
                queued_at=datetime.now(UTC).timestamp(),
            )
            self._queue.append(job_id)
            self.changed(record)
            self._wake.notify_all()
            return self.public(record)

    def request_translation(self, job_id: str, language: str, replace_edited: bool) -> dict:
        """Translate the transcript as it is now, without listening to the media again."""
        with self.lock:
            record = self._record(job_id)
            if record["status"] != "completed":
                raise AppError("invalid_state", "Wait for this job to end, then translate it.", 409)
            if not record["timed"]:
                message = "This transcript has no timing; transcribe the file again first."
                raise AppError("not_timed", message, 409)
            if language == translation.text_language(record):
                raise AppError("invalid_language", "The transcript is already in it.", 422)
            known = record["translations"].get(language, {})
            # The file counts too: a full disk or damage can leave the record behind it.
            name = file_name("transcript", language)
            edited = known.get("edited") or self.storage.corrected(record, name)
            if edited and not replace_edited:
                message = "Someone corrected this translation; send replace_edited to lose that."
                raise AppError("translation_edited", message, 409)
            self.check_room()
            self._commit(
                record,
                **self.translation_starts(record, translation.text_language(record), language),
                stage="queued",
                progress=0,
                restarts=0,
                queued_at=datetime.now(UTC).timestamp(),
            )
            self._queue.append(job_id)
            self.changed(record)
            self._wake.notify_all()
            return self.public(record)

    @staticmethod
    def translation_starts(record: dict, source: str | None, target: str) -> dict:
        about = {"ready": False, "stale": False, "edited": False}
        about |= record["translations"].get(target, {})  # an earlier one stays until the end
        about |= {
            "status": "pending",
            "error": None,
            "model": translation.model_for(source, target),
        }
        translations = {**record["translations"], target: about}
        return {"status": "translating", "translations": translations}

    def translated(self, record: dict, **about) -> dict:
        """What the end of a translation, good or bad, does to its job: it is completed again."""
        language = self._pending(record)
        about = {**record["translations"][language], **about}
        return {
            "status": "completed",
            "stage": "done",
            "progress": 100,
            "translations": {**record["translations"], language: about},
            "translated_at": time.time(),  # also after a failure, to leave time to ask again
        }

    def delete(self, job_id: str) -> None:
        with self.lock:
            self._record(job_id)
            self._forget(job_id)
            if self._running and self._running[0] == job_id:
                self._running[1].set()
            if job_id in self._queue:
                self._queue.remove(job_id)
            self._queue_moved()

    def _forget(self, job_id: str) -> None:
        self.storage.remove(self.records[job_id])  # first: a file in use keeps the job listed
        del self.records[job_id]
        self._emit({"type": "deleted", "id": job_id})

    # Cleanup

    def clean(self, media_days: int | str, job_days: int | str, dry_run: bool) -> dict:
        """Remove now what is older than this, whatever the saved rules say."""
        return self._clean(
            lambda r: cleanup.expiry({**r, "retention": None}, (media_days, 0), (job_days, 0)),
            dry_run,
        )

    def _clean(self, expiry, dry_run: bool = False) -> dict:
        """Takes the lock for one job at a time, so that the others go on meanwhile."""
        moment = time.time()
        found = {"jobs": 0, "media": 0, "bytes": 0}
        with self.lock:
            records = list(self.records.values())
        for record in records:
            try:
                kind, size = self._clean_one(record, expiry, moment, dry_run)
            except Exception:
                logger.warning("Could not clean job %s", record["id"], exc_info=True)
                continue
            if kind:
                found[kind] += 1
                found["bytes"] += size
        return found

    def _clean_one(self, record: dict, expiry, moment: float, dry_run: bool) -> tuple:
        def due(at: float | None) -> bool:
            return at is not None and at <= moment

        # The file decides, not only the record: an older version may have changed the text.
        corrected = not dry_run and due(expiry(record)[1]) and self.storage.edited(record)
        with self.lock:
            if self._stopping or self.records.get(record["id"]) is not record:
                return None, 0
            if corrected:
                record["edited"] = True
            media_at, job_at = expiry(record)
            if due(job_at):
                size = self.storage.size(record)
                if not dry_run:
                    self._forget(record["id"])
                return "jobs", size
            media = self.storage.media(record) if due(media_at) else None
            if media is None:
                return None, 0
            size = media.stat().st_size
            if not dry_run:
                self.storage.remove_media(record["id"])
                if media.exists():
                    return None, 0  # in use on Windows; the next pass tries again
                self.changed(record)
            return "media", size

    def _tend(self) -> None:
        while True:
            self._tidy()
            if self._closed.wait(TICK):
                return

    def _tidy(self) -> None:
        try:
            self._clean(self._expiry)
            with self.lock:
                if self._stopping:
                    return
                self.storage.remove_leftovers()
                minutes = self.settings.model_idle_minutes
                idle = not self._running and not self._queue
                if idle and minutes and time.monotonic() - self._idle_since >= minutes * 60:
                    self.engine.unload()
                    self.translator.unload()
        except Exception:
            logger.exception("Cleanup failed; it runs again in a minute")

    def update_preferences(self, changes: dict) -> dict:
        with self.lock:
            return self.preferences.update(changes)

    def remove_model(self, model: str, remove) -> None:
        with self.lock:
            if model in translation.MODELS:
                return self._remove_translation_model(remove)
            needed = {
                r["options"]["model"]
                for r in self.records.values()
                if r["status"] in ("queued", *RUNNING)
            }
            if self._running:  # also one just cancelled or deleted, until the engine lets go
                running = self.records.get(self._running[0])
                needed.add(running["options"]["model"] if running else model)
            # A name outside the list may be another name of this model.
            if model in needed or needed - MODELS.keys():
                raise AppError("model_in_use", "A job needs this model; wait for it to end.", 409)
            if not self._running:
                self.engine.unload()
            remove()

    def _remove_translation_model(self, remove) -> None:
        # The language is only known after the transcription, so any job that translates counts.
        if self._running or any(
            r["status"] == "translating"
            or (r["status"] in ACTIVE and r["options"].get("target_language"))
            for r in self.records.values()
        ):
            raise AppError("model_in_use", "A job may need this model; wait for it to end.", 409)
        self.translator.unload()
        remove()

    # Transcripts

    def _version(self, record: dict, language: str | None) -> str | None:
        """The language of a translation that can be read, or None for the transcript itself."""
        if language is None or language == translation.text_language(record):
            return None
        about = record["translations"].get(language, {})
        if about.get("ready"):
            return language
        waiting = about.get("status") == "pending" or (
            record["status"] in ACTIVE and record["options"].get("target_language") == language
        )
        if waiting:
            raise AppError("not_ready", "The translation is not ready yet.", 409)
        raise AppError("not_translated", "This job has no translation to that language.", 404)

    def transcript(self, job_id: str, language: str | None = None) -> dict:
        with self.lock:
            record = self._record(job_id)
            version = self._version(record, language)
            if record["status"] not in ("completed", "translating"):
                raise AppError("not_ready", "The transcript is not ready yet.", 409)
            return self.storage.transcript(record, file_name("transcript", version))

    def _write_transcript(self, record: dict, transcript: dict, version: str | None) -> dict:
        translations = record["translations"]
        if version and translations[version]["status"] == "pending":
            message = "This translation is being made again; wait for it."
            raise AppError("invalid_state", message, 409)
        self.storage.write_transcript(record["id"], transcript, file_name("transcript", version))
        edited = transcript["edited"]
        if version:
            about = {**translations[version], "edited": edited}
            changes = {"translations": {**translations, version: about}}
        else:
            stale = {code: {**about, "stale": True} for code, about in translations.items()}
            changes = {"translations": stale, "segment_count": len(transcript["segments"])}
        self._commit(record, **changes, edited=edited or self.storage.edited(record))
        self.changed(record)
        return transcript

    def save_transcript(
        self, job_id: str, revision: int, segments: list[dict], language: str | None = None
    ) -> dict:
        with self.lock:
            current = self.transcript(job_id, language)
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
            record = self.records[job_id]
            return self._write_transcript(
                record,
                {**current, "revision": revision + 1, "edited": True, "segments": saved},
                self._version(record, language),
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

    def reset_transcript(self, job_id: str, language: str | None = None) -> dict:
        with self.lock:
            current = self.transcript(job_id, language)
            record = self.records[job_id]
            version = self._version(record, language)
            original = self.storage.transcript(record, file_name("original", version))
            return self._write_transcript(
                record, {**original, "revision": current["revision"] + 1, "edited": False}, version
            )

    # Worker

    def _work(self) -> None:
        while True:
            with self.lock:
                self._wake.wait_for(lambda: self._queue or self._stopping)
                if self._stopping:
                    return
                job_id = self._queue.popleft()
                token = threading.Event()
                self._running = (job_id, token)
                self._queue_moved()
            try:
                pipeline.run(self, job_id, token)
            except Exception:
                logger.exception("Worker error on job %s", job_id)
            finally:
                with self.lock:
                    self._running = None
                    self._idle_since = time.monotonic()
                    if job_id not in self.records:
                        self.storage.discard(job_id)
                self._tidy()

    def update(self, job_id: str, token: threading.Event, save: bool = True, **changes) -> None:
        """Apply worker changes unless the run was cancelled or the job deleted."""
        with self.lock:
            if token.is_set():
                raise Cancelled
            record = self.records[job_id]
            if save:
                self._commit(record, **changes)
            else:
                record.update(changes)
            self.changed(record)

    def progress(self, job_id: str, token: threading.Event):
        def report(fraction):
            value = None if fraction is None else max(0, min(99, int(fraction * 100)))
            with self.lock:
                if token.is_set():
                    raise Cancelled
                if self.records[job_id]["progress"] != value:
                    self.update(job_id, token, save=False, progress=value)

        return report
