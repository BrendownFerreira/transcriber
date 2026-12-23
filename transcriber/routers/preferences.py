"""Settings that people and other systems change while the app runs, and cleanup on demand."""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from ..core.config import FOREVER, MAX_DAYS, MAX_IDLE_MINUTES
from ..core.errors import AppError
from ..services import engine as engines
from ..services import translation
from ..services.jobs import JobStore
from .deps import JobDays, MediaDays, model_ids, store

router = APIRouter()


class SettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    default_model: str | None = None
    media_days: MediaDays | None = None
    job_days: JobDays | None = None
    model_idle_minutes: Annotated[int, Field(strict=True, ge=0, le=MAX_IDLE_MINUTES)] | None = None


@router.get("/settings")
def get_settings(jobs: JobStore = Depends(store)):
    return jobs.preferences.public()


@router.patch("/settings")
def update_settings(body: SettingsUpdate, jobs: JobStore = Depends(store)):
    changes = body.model_dump(exclude_none=True)
    if changes.get("default_model", jobs.settings.default_model) not in model_ids(jobs):
        raise AppError("invalid_model", "Pick one of the models listed by the system page.", 422)
    return jobs.update_preferences(changes)


Age = Annotated[int, Field(strict=True, ge=0, le=MAX_DAYS)]


class Cleanup(BaseModel):
    """Ages in days; 0 is everything that has finished. What is left out stays."""

    model_config = ConfigDict(extra="forbid")

    media_days: Age | None = None
    job_days: Age | None = None
    dry_run: bool = True


@router.post("/cleanup")
def clean(body: Cleanup, jobs: JobStore = Depends(store)):
    media, job = (FOREVER if days is None else days for days in (body.media_days, body.job_days))
    return {**jobs.clean(media, job, body.dry_run), "dry_run": body.dry_run}


@router.delete("/models/{model_id}", status_code=204)
def remove_model(model_id: str, jobs: JobStore = Depends(store)):
    if model_id in translation.MODELS:
        jobs.remove_model(model_id, lambda: translation.remove_download(model_id))
    else:
        jobs.remove_model(model_id, lambda: engines.remove_download(jobs.engine.name, model_id))
