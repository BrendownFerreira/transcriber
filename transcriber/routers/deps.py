"""What more than one group of routes needs."""

from fastapi import Request

from ..services import engine as engines
from ..services.jobs import JobStore


def store(request: Request) -> JobStore:
    return request.app.state.store


def model_ids(jobs: JobStore) -> list[str]:
    return list(dict.fromkeys([*engines.MODELS, jobs.settings.default_model]))
