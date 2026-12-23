"""The queue, its single worker, and what can be done to a job."""

import logging
import threading
from collections import deque
from datetime import UTC, datetime
from pathlib import Path

from ..core.config import Settings
from ..core.errors import AppError, Cancelled
from . import pipeline, subtitles
from .storage import RUNNING, Storage, now

logger = logging.getLogger(__name__)


class JobStore:
    def __init__(self, settings: Settings, engine, downloader):
        self.settings = settings
        self.engine = engine
        self.downloader = downloader
        self.storage = Storage(settings)
        self.records = self.storage.load()
        self.listeners: list = []
        self.lock = threading.RLock()
        self._wake = threading.Condition(self.lock)
        self._queue: deque[str] = deque()
        self._running: tuple[str, threading.Event] | None = None
        self._stopping = False
        self._thread: threading.Thread | None = None
        queued = [r for r in self.records.values() if r["status"] == "queued"]
        self._queue.extend(r["id"] for r in sorted(queued, key=lambda r: r["queued_at"]))

    # Lifecycle

    def start(self) -> None:
        self._stopping = False
        self.storage.open()
        self._thread = threading.Thread(target=self._work, name="transcriber", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        with self.lock:
            self._stopping = True
            if self._running:
                self._running[1].set()  # leaves the status on disk, so restart sees it
            self._wake.notify_all()
        if self._thread:
            self._thread.join(timeout=5)
        self.storage.close()

    # Persistence and events

    def _commit(self, record: dict, **changes) -> None:
        """Save first, so that a failed write leaves memory as it was."""
        self.storage.save({**record, **changes})
        record.update(changes)

    def _emit(self, event: dict) -> None:
        for listener in self.listeners:
            listener(event)

    def changed(self, record: dict) -> None:
        self._emit({"type": "job", "job": self.public(record)})

    def _queue_moved(self) -> None:
        for job_id in self._queue:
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
            job["media"] = {
                "kind": record["kind"],
                "available": self.storage.media(record) is not None,
            }
            return job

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

    def add(self, record: dict) -> dict:
        with self.lock:
            self.storage.save(record)
            self.records[record["id"]] = record
            self._queue.append(record["id"])
            self.changed(record)
            self._wake.notify_all()
            return self.public(record)

    def rename(self, job_id: str, title: str) -> dict:
        with self.lock:
            record = self._record(job_id)
            self._commit(record, title=title)
            self.changed(record)
            return self.public(record)

    def cancel(self, job_id: str) -> dict:
        with self.lock:
            record = self._record(job_id)
            if record["status"] not in ("queued", *RUNNING):
                raise AppError("invalid_state", "Only unfinished jobs can be cancelled.", 409)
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
            self._commit(
                record,
                status="queued",
                stage="queued",
                progress=0,
                error=None,
                finished_at=None,
                queued_at=datetime.now(UTC).timestamp(),
            )
            self._queue.append(job_id)
            self.changed(record)
            self._wake.notify_all()
            return self.public(record)

    def delete(self, job_id: str) -> None:
        with self.lock:
            record = self._record(job_id)
            if self._running and self._running[0] == job_id:
                self._running[1].set()
            if job_id in self._queue:
                self._queue.remove(job_id)
            del self.records[job_id]
            self.storage.remove(record)
            self._emit({"type": "deleted", "id": job_id})
            self._queue_moved()

    # Transcripts

    def transcript(self, job_id: str) -> dict:
        with self.lock:
            record = self._record(job_id)
            if record["status"] != "completed":
                raise AppError("not_ready", "The transcript is not ready yet.", 409)
            return self.storage.transcript(record)

    def _write_transcript(self, record: dict, transcript: dict) -> dict:
        self.storage.write_transcript(record["id"], transcript)
        self._commit(record, segment_count=len(transcript["segments"]))
        self.changed(record)
        return transcript

    def save_transcript(self, job_id: str, revision: int, segments: list[dict]) -> dict:
        with self.lock:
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
        with self.lock:
            current = self.transcript(job_id)
            record = self.records[job_id]
            original = self.storage.transcript(record, "original.json")
            return self._write_transcript(
                record, {**original, "revision": current["revision"] + 1, "edited": False}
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
                    if job_id not in self.records:
                        self.storage.discard(job_id)
                    self.storage.remove_leftovers()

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
