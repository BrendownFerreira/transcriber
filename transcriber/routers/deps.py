"""What more than one group of routes needs."""

from typing import Annotated, Literal

from fastapi import Request
from pydantic import Field

from ..core.config import MAX_DAYS
from ..services import engine as engines
from ..services.jobs import JobStore

MediaDays = Annotated[int, Field(strict=True, ge=0, le=MAX_DAYS)] | Literal["forever"]
JobDays = Annotated[int, Field(strict=True, ge=1, le=MAX_DAYS)] | Literal["forever"]


def store(request: Request) -> JobStore:
    return request.app.state.store


def model_ids(jobs: JobStore) -> list[str]:
    return list(dict.fromkeys([*engines.MODELS, jobs.settings.default_model]))
