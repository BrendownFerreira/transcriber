"""Creates, lists and controls jobs."""

import asyncio
import shutil
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel, Field

from ..core.config import FOREVER, MAX_DAYS
from ..core.errors import AppError
from ..services import callbacks, translation
from ..services import engine as engines
from ..services.jobs import JobStore
from ..services.media import check_url, media_extension, media_kind
from ..services.storage import new_record
from .deps import JobDays, MediaDays, model_ids, store
from .uploads import declared_size, drain, receive_upload

router = APIRouter()

# Sending the same key again returns the first job instead of making another.
IdempotencyKey = Annotated[str | None, Header(min_length=1, max_length=200)]

Status = Literal[
    "queued", "downloading", "transcribing", "translating", "completed", "failed", "cancelled"
]


def check_target(language: str) -> str:
    if language not in translation.TARGETS:
        raise AppError("invalid_language", "Pick a language from the translation list.", 422)
    return language


def job_options(
    jobs: JobStore, language: str | None, model: str | None, task: str | None, target: str | None
) -> dict:
    language = None if language in (None, "", "auto") else language
    model = model or jobs.settings.default_model
    task = task or "transcribe"
    if language is not None and language not in engines.LANGUAGES:
        raise AppError("invalid_language", "Pick a language from the list, or leave it empty.", 422)
    if model not in model_ids(jobs):
        raise AppError("invalid_model", "Pick one of the models listed by the system page.", 422)
    if task not in ("transcribe", "translate"):
        raise AppError("invalid_task", "The task must be transcribe or translate.", 422)
    if task == "translate" and "turbo" in model:
        raise AppError("invalid_model", "The turbo model cannot translate; pick another one.", 422)
    target = check_target(target) if target else None
    return {"language": language, "model": model, "task": task, "target_language": target}


def form_days(name: str, text: str | None, least: int) -> int | str | None:
    if text in (None, "", FOREVER):
        return text or None
    if not (
        text.isascii() and text.isdigit() and len(text) <= 4 and least <= int(text) <= MAX_DAYS
    ):
        message = f"Use forever or a number from {least} to {MAX_DAYS} for {name}."
        raise AppError("invalid_request", message, 422)
    return int(text)


def retention(media_days: int | str | None, job_days: int | str | None) -> dict:
    """The rules this job brings; the ones it leaves out follow the settings."""
    given = {"media_days": media_days, "job_days": job_days}
    return {"retention": {name: days for name, days in given.items() if days is not None}}


UPLOAD_SCHEMA = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {
                        "file": {"type": "string", "format": "binary"},
                        "language": {"type": "string"},
                        "model": {"type": "string"},
                        "task": {"type": "string", "enum": ["transcribe", "translate"]},
                        "target_language": {"type": "string"},
                        "media_days": {"type": "string", "description": "0 to 3650, or forever"},
                        "job_days": {"type": "string", "description": "1 to 3650, or forever"},
                        "callback_url": {"type": "string", "maxLength": 2048},
                    },
                }
            }
        },
    }
}


@router.post("/jobs", status_code=202, openapi_extra=UPLOAD_SCHEMA)
async def create_from_file(
    request: Request, idempotency_key: IdempotencyKey = None, jobs: JobStore = Depends(store)
):
    max_bytes = jobs.settings.max_upload_mb * 1024 * 1024

    async def before_the_body(check, value):
        try:
            return await asyncio.to_thread(check, value)
        except AppError:
            await drain(request, max_bytes)
            raise

    known = await before_the_body(jobs.claim, idempotency_key)
    if known:
        await drain(request, max_bytes)
        return known
    try:
        await before_the_body(jobs.check_room, declared_size(request))
        return await save_upload(request, jobs, max_bytes, idempotency_key)
    finally:
        jobs.release(idempotency_key)


async def save_upload(request: Request, jobs: JobStore, max_bytes: int, key: str | None) -> dict:
    job_id = jobs.storage.new_id()
    folder = jobs.storage.folder(job_id)
    folder.mkdir(parents=True)
    try:
        upload = await receive_upload(request, folder, max_bytes)
        options = job_options(
            jobs,
            upload.field("language"),
            upload.field("model"),
            upload.field("task"),
            upload.field("target_language"),
        )
        kept = retention(
            form_days("media_days", upload.field("media_days"), 0),
            form_days("job_days", upload.field("job_days"), 1),
        )
        callback = callbacks.new_callback(upload.field("callback_url"), jobs.settings.webhook_hosts)
        name = upload.filename.replace("\\", "/").rsplit("/", 1)[-1]
        name = "".join(c for c in name if c.isprintable()).strip()
        ext = media_extension(name)
        stem = name.rsplit(".", 1)[0] if "." in name.strip(".") else name
        title = stem[:200] or "Untitled"
        record = new_record(job_id, title, {"type": "upload", "url": None}, options)
        record.update(media_file=f"media.{ext}", kind=media_kind(ext), **kept)
        record.update(idempotency_key=key, callback=callback)
        upload.path.replace(folder / record["media_file"])
        return await asyncio.to_thread(jobs.add, record)
    except BaseException:
        if job_id not in jobs.records:
            shutil.rmtree(folder, ignore_errors=True)
        raise


class UrlJob(BaseModel):
    url: str = Field(max_length=4096)
    language: str | None = None
    model: str | None = None
    task: str | None = None
    target_language: str | None = None
    media_days: MediaDays | None = None
    job_days: JobDays | None = None
    callback_url: str | None = Field(None, max_length=2048)


@router.post("/jobs/url", status_code=202)
def create_from_url(
    body: UrlJob, idempotency_key: IdempotencyKey = None, jobs: JobStore = Depends(store)
):
    known = jobs.claim(idempotency_key)
    if known:
        return known
    try:
        jobs.check_room()
        url = check_url(body.url)
        options = job_options(jobs, body.language, body.model, body.task, body.target_language)
        callback = callbacks.new_callback(body.callback_url, jobs.settings.webhook_hosts)
        record = new_record(jobs.storage.new_id(), url, {"type": "url", "url": url}, options)
        record.update(retention(body.media_days, body.job_days))
        record.update(idempotency_key=idempotency_key, callback=callback)
        return jobs.add(record)
    finally:
        jobs.release(idempotency_key)


@router.get("/jobs")
def list_jobs(
    q: str = "",
    status: Status | None = None,
    limit: int = 50,
    offset: int = 0,
    jobs: JobStore = Depends(store),
):
    return jobs.search(q, status, max(1, min(limit, 200)), max(0, offset))


@router.get("/jobs/{job_id}")
def get_job(job_id: str, jobs: JobStore = Depends(store)):
    return jobs.get(job_id)


class JobUpdate(BaseModel):
    title: str | None = None
    keep: bool | None = None


@router.patch("/jobs/{job_id}")
def update_job(job_id: str, body: JobUpdate, jobs: JobStore = Depends(store)):
    changes = body.model_dump(exclude_none=True)
    if not changes:
        raise AppError("invalid_request", "Send a title or keep.", 422)
    if "title" in changes:
        title = "".join(c for c in body.title if c.isprintable()).strip()
        if not 1 <= len(title) <= 200:
            raise AppError("invalid_title", "Use a title of 1 to 200 characters.", 422)
        changes["title"] = title
    return jobs.edit(job_id, **changes)


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str, jobs: JobStore = Depends(store)):
    return jobs.cancel(job_id)


@router.post("/jobs/{job_id}/retry")
def retry_job(job_id: str, jobs: JobStore = Depends(store)):
    return jobs.retry(job_id)


class Translation(BaseModel):
    language: str
    replace_edited: bool = False


@router.post("/jobs/{job_id}/translations", status_code=202)
def translate_job(job_id: str, body: Translation, jobs: JobStore = Depends(store)):
    return jobs.request_translation(job_id, check_target(body.language), body.replace_edited)


@router.delete("/jobs/{job_id}", status_code=204)
def delete_job(job_id: str, jobs: JobStore = Depends(store)):
    jobs.delete(job_id)
