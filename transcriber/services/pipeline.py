"""The steps of one job: download, transcribe, save, translate."""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING

from ..core.errors import AppError, Cancelled
from . import translation
from .media import media_kind
from .storage import now

if TYPE_CHECKING:
    from .jobs import JobStore

logger = logging.getLogger(__name__)


def run(store: JobStore, job_id: str, token: threading.Event) -> None:
    transcribe(store, job_id, token)
    translate(store, job_id, token)


def transcribe(store: JobStore, job_id: str, token: threading.Event) -> None:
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
        store.translator.unload()  # one model in memory at a time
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
            with store.lock:
                record = store.records[job_id]
                store.settle(record, status="failed", error=error, finished_at=now())
                store.changed(record)
    if stage == "downloading" and not downloaded:
        store.storage.remove_media(job_id)


def translate(store: JobStore, job_id: str, token: threading.Event) -> None:
    try:
        with store.lock:
            record = store.records.get(job_id)
            if record is None or record["status"] != "translating" or token.is_set():
                return
            if job_id in store._queue:  # asked just after the transcription: it has its own turn
                return
            language, about = next(
                (k, t) for k, t in record["translations"].items() if t["status"] == "pending"
            )
            original = store.storage.transcript(record)
        segments = original["segments"]
        if segments:
            store.update(job_id, token, stage="loading_model", progress=None)
            store.engine.unload()
            store.translator.load(about["model"])
            store.update(job_id, token, stage="translating", progress=0)
            progress = store.progress(job_id, token)
            segments = translation.translate(store.translator, segments, language, progress)
        finish_translation(store, job_id, token, language, original["revision"], segments)
    except Cancelled:
        pass
    except Exception as exc:
        logger.warning("Translating job %s failed", job_id, exc_info=True)
        error = describe(exc, "translating")
        with store.lock:
            if token.is_set():
                return
            record = store.records[job_id]
            store.settle(record, **store.translated(record, status="failed", error=error))
            store.changed(record)


def finish_translation(
    store: JobStore,
    job_id: str,
    token: threading.Event,
    language: str,
    revision: int,
    segments: list[dict],
) -> None:
    transcript = first_transcript({"language": language, "segments": segments})
    with store.lock:
        if token.is_set():
            raise Cancelled
        record = store.records[job_id]
        name = f"transcript.{language}.json"
        ready = record["translations"][language]["ready"]
        transcript["revision"] = store.storage.next_revision(record, name) if ready else 1
        store.storage.write_transcript(job_id, transcript, f"original.{language}.json")
        store.storage.write_transcript(job_id, transcript, name)
        about = {
            "status": "completed",
            "ready": True,
            "edited": False,
            # The transcript can be corrected while this works.
            "stale": store.storage.transcript(record)["revision"] != revision,
        }
        changes = store.translated(record, **about)
        store.update(
            job_id,
            token,
            **changes,
            edited=store.storage.edited(record),
        )


def describe(exc: Exception, stage: str) -> dict:
    if isinstance(exc, AppError):
        return {"code": exc.code, "message": exc.message}
    if stage == "translating":
        return {
            "code": "translation_failed",
            "message": "The translation failed; check the connection and the server log, "
            "then ask for it again.",
        }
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
        source = translation.text_language({**record, "language": result["language"]})
        target = record["options"].get("target_language")
        ends = {"status": "completed", "stage": "done", "progress": 100}
        if target and target != source:
            starts = store.translation_starts(record, source, target)
            ends = {**starts, "stage": "loading_model", "progress": None}
        store.update(
            job_id,
            token,
            **ends,
            restarts=0,
            language=result["language"],
            duration=None if duration is None else round(duration, 3),
            kind=result.get("kind") or record["kind"],
            segment_count=len(transcript["segments"]),
            edited=False,
            finished_at=now(),
        )
