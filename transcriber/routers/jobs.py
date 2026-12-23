"""Creates, lists and controls jobs."""

import asyncio
import shutil
from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from ..core.errors import AppError
from ..services import engine as engines
from ..services.jobs import JobStore
from ..services.media import check_url, media_extension, media_kind
from ..services.storage import new_record
from .deps import model_ids, store
from .uploads import receive_upload

router = APIRouter()

Status = Literal["queued", "downloading", "transcribing", "completed", "failed", "cancelled"]


def job_options(jobs: JobStore, language: str | None, model: str | None, task: str | None) -> dict:
    language = None if language in (None, "", "auto") else language
    model = model or jobs.settings.default_model
    task = task or "transcribe"
    if language is not None and language not in engines.LANGUAGES:
        raise AppError("invalid_language", "Pick a language from the list, or leave it empty.", 422)
    if model not in model_ids(jobs):
        raise AppError("invalid_model", "Pick one of the models listed by the system page.", 422)
    if task not in ("transcribe", "translate"):
        raise AppError("invalid_task", "The task must be transcribe or translate.", 422)
    return {"language": language, "model": model, "task": task}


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
                    },
                }
            }
        },
    }
}


@router.post("/jobs", status_code=202, openapi_extra=UPLOAD_SCHEMA)
async def create_from_file(request: Request, jobs: JobStore = Depends(store)):
    job_id = jobs.storage.new_id()
    folder = jobs.storage.folder(job_id)
    folder.mkdir(parents=True)
    try:
        upload = await receive_upload(request, folder, jobs.settings.max_upload_mb * 1024 * 1024)
        options = job_options(
            jobs, upload.field("language"), upload.field("model"), upload.field("task")
        )
        name = upload.filename.replace("\\", "/").rsplit("/", 1)[-1]
        name = "".join(c for c in name if c.isprintable()).strip()
        ext = media_extension(name)
        stem = name.rsplit(".", 1)[0] if "." in name.strip(".") else name
        title = stem[:200] or "Untitled"
        record = new_record(job_id, title, {"type": "upload", "url": None}, options)
        record.update(media_file=f"media.{ext}", kind=media_kind(ext))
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


@router.post("/jobs/url", status_code=202)
def create_from_url(body: UrlJob, jobs: JobStore = Depends(store)):
    url = check_url(body.url)
    options = job_options(jobs, body.language, body.model, body.task)
    record = new_record(jobs.storage.new_id(), url, {"type": "url", "url": url}, options)
    return jobs.add(record)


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


class Title(BaseModel):
    title: str


@router.patch("/jobs/{job_id}")
def rename_job(job_id: str, body: Title, jobs: JobStore = Depends(store)):
    title = "".join(c for c in body.title if c.isprintable()).strip()
    if not 1 <= len(title) <= 200:
        raise AppError("invalid_title", "Use a title of 1 to 200 characters.", 422)
    return jobs.rename(job_id, title)


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str, jobs: JobStore = Depends(store)):
    return jobs.cancel(job_id)


@router.post("/jobs/{job_id}/retry")
def retry_job(job_id: str, jobs: JobStore = Depends(store)):
    return jobs.retry(job_id)


@router.delete("/jobs/{job_id}", status_code=204)
def delete_job(job_id: str, jobs: JobStore = Depends(store)):
    jobs.delete(job_id)
