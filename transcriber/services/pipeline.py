"""The steps of one job: download, transcribe, save."""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING

from ..core.errors import AppError, Cancelled
from .media import media_kind
from .storage import now

if TYPE_CHECKING:
    from .jobs import JobStore

logger = logging.getLogger(__name__)


def run(store: JobStore, job_id: str, token: threading.Event) -> None:
    stage = "transcribing"
    downloaded = False
    try:
        with store.lock:
            record = store.records.get(job_id)
            if record is None or record["status"] != "queued":
                return
            media = store.storage.media(record)
            url = record["source"]["url"]
            options = record["options"]
        progress = store.progress(job_id, token)

        if media is None:
            stage = "downloading"
            if not url:
                raise AppError("media_missing", "The file is gone; upload it again.")
            store.update(job_id, token, status=stage, stage=stage, progress=0)
            store.storage.remove_media(job_id)
            result = store.downloader(
                url,
                store.storage.folder(job_id),
                progress,
                store.settings.max_upload_mb * 1024 * 1024,
            )
            media = result["path"]
            title = record["title"]
            if title == url:
                title = result.get("title") or url
            store.update(
                job_id,
                token,
                media_file=media.name,
                kind=media_kind(media.suffix.lstrip(".")),
                title=title,
                duration=result.get("duration"),
            )
            downloaded = True

        stage = "transcribing"
        store.update(job_id, token, status=stage, stage="loading_model", progress=None)
        store.engine.load(options["model"])
        store.update(job_id, token, stage=stage, progress=0)
        result = store.engine.transcribe(media, options["language"], options["task"], progress)
        finish(store, job_id, token, result)
    except Cancelled:
        pass
    except Exception as exc:
        logger.warning("Job %s failed", job_id, exc_info=True)
        error = describe(exc, stage)
        try:
            store.update(job_id, token, status="failed", error=error, finished_at=now())
        except Cancelled:
            pass
        except OSError:
            logger.error("Could not save the failure of job %s", job_id, exc_info=True)
            with store.lock:
                record = store.records[job_id]
                record.update(status="failed", error=error, finished_at=now())
                store.changed(record)
    if stage == "downloading" and not downloaded:
        store.storage.remove_media(job_id)


def describe(exc: Exception, stage: str) -> dict:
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


def first_transcript(result: dict) -> dict:
    """What the engine returned, cleaned and numbered."""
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
    return {
        "revision": 1,
        "language": result["language"],
        "timed": True,
        "edited": False,
        "segments": segments,
    }


def finish(store: JobStore, job_id: str, token: threading.Event, result: dict) -> None:
    transcript = first_transcript(result)
    with store.lock:
        if token.is_set():
            raise Cancelled
        record = store.records[job_id]
        store.storage.write_transcript(job_id, transcript, "original.json")
        store.storage.write_transcript(job_id, transcript)
        duration = result.get("duration")
        store.update(
            job_id,
            token,
            status="completed",
            stage="done",
            progress=100,
            language=result["language"],
            duration=None if duration is None else round(duration, 3),
            kind=result.get("kind") or record["kind"],
            segment_count=len(transcript["segments"]),
            edited=False,
            finished_at=now(),
        )
