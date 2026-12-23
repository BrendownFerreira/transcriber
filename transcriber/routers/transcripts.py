"""Reads, edits and exports the text of a job, and serves its media."""

from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from ..core.errors import AppError
from ..services import subtitles
from ..services.jobs import JobStore
from ..services.media import MEDIA_TYPES
from .deps import store

router = APIRouter()


class Word(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    start: float
    end: float
    text: str = Field(max_length=subtitles.MAX_TEXT)


class Segment(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    id: str = Field(min_length=1, max_length=64)
    start: float
    end: float
    text: str = Field(max_length=subtitles.MAX_TEXT)
    words: list[Word] | None = None


class TranscriptUpdate(BaseModel):
    revision: int
    segments: list[Segment] = Field(max_length=subtitles.MAX_SEGMENTS)


class Reflow(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    segments: list[Segment] = Field(max_length=subtitles.MAX_SEGMENTS)
    max_chars_per_line: int = Field(ge=1, le=200)
    max_lines: int = Field(ge=1, le=10)
    max_duration: float = Field(ge=0.5, le=60)


@router.get("/jobs/{job_id}/transcript")
def get_transcript(job_id: str, language: str | None = None, jobs: JobStore = Depends(store)):
    return jobs.transcript(job_id, language)


@router.put("/jobs/{job_id}/transcript")
def put_transcript(
    job_id: str,
    body: TranscriptUpdate,
    language: str | None = None,
    jobs: JobStore = Depends(store),
):
    segments = [s.model_dump() for s in body.segments]
    return jobs.save_transcript(job_id, body.revision, segments, language)


@router.post("/jobs/{job_id}/transcript/reset")
def reset_transcript(job_id: str, language: str | None = None, jobs: JobStore = Depends(store)):
    return jobs.reset_transcript(job_id, language)


@router.post("/jobs/{job_id}/transcript/reflow")
def reflow_transcript(job_id: str, body: Reflow, jobs: JobStore = Depends(store)):
    jobs.get(job_id)
    segments = [s.model_dump(exclude_none=True) for s in body.segments]
    subtitles.validate(segments)
    return {
        "segments": subtitles.reflow(
            segments, body.max_chars_per_line, body.max_lines, body.max_duration
        )
    }


def attachment(title: str, ext: str, language: str | None = None) -> str:
    name = "".join(c for c in title if c.isprintable() and c not in '\\/:*?"<>|').strip(" .")
    name = f"{name[:120] or 'transcript'}{f'.{language}' if language else ''}.{ext}"
    ascii_name = name.encode("ascii", "replace").decode().replace("?", "_").replace(";", "_")
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name, safe='')}"


@router.get("/jobs/{job_id}/export")
def export_job(
    job_id: str,
    format: Literal["srt", "vtt", "txt", "json"],
    preset: Literal["youtube", "shorts"] | None = None,
    language: str | None = None,
    jobs: JobStore = Depends(store),
):
    if preset and format not in ("srt", "vtt"):
        raise AppError("invalid_request", "A preset is only for srt and vtt.", 422)
    transcript = jobs.transcript(job_id, language)
    if preset and transcript["timed"]:
        segments = subtitles.reflow(transcript["segments"], *subtitles.PRESETS[preset])
        transcript = {**transcript, "segments": segments}
    content = subtitles.export(transcript, format)
    title = jobs.get(job_id)["title"]
    name = attachment(title, format, language)
    return Response(
        content.encode("utf-8", "replace"),
        media_type=f"{subtitles.FORMATS[format]}; charset=utf-8",
        headers={"Content-Disposition": name},
    )


@router.get("/jobs/{job_id}/media")
def get_media(job_id: str, jobs: JobStore = Depends(store)):
    path = jobs.media_path(job_id)
    ext = path.suffix.lstrip(".")
    return FileResponse(path, media_type=MEDIA_TYPES.get(ext, "application/octet-stream"))
