"""The /api/v1 contract (docs/features/subtitle-studio.md)."""

import asyncio
import logging
import shutil
import threading
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from python_multipart.exceptions import MultipartParseError
from python_multipart.multipart import MultipartParser, parse_options_header

from .. import __version__
from ..core.errors import AppError
from ..services import engine as engines
from ..services import subtitles
from ..services.jobs import JobStore, new_record
from ..services.media import MEDIA_TYPES, check_url, media_extension, media_kind

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1")

Status = Literal["queued", "downloading", "transcribing", "completed", "failed", "cancelled"]
MAX_FIELD_BYTES = 64 * 1024


def store(request: Request) -> JobStore:
    return request.app.state.store


def model_ids(jobs: JobStore) -> list[str]:
    return list(dict.fromkeys([*engines.MODELS, jobs.settings.default_model]))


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


# Upload


def too_large(max_bytes: int) -> AppError:
    limit = max_bytes // (1024 * 1024)
    return AppError("file_too_large", f"Send a file of at most {limit} MB.", 413)


class Upload:
    """Streams a multipart body, writing the `file` part straight into the job folder."""

    def __init__(self, folder, max_bytes: int):
        self.path = folder / "upload.part"
        self.max_bytes = max_bytes
        self.fields: dict[str, bytearray] = {}
        self.filename: str | None = None
        self.size = 0
        self.complete = False
        self._file = None
        self._target: bytearray | None = None
        self._headers: list[list[bytes]] = []

    def callbacks(self) -> dict:
        return {
            "on_part_begin": self._begin,
            "on_header_begin": lambda: self._headers.append([b"", b""]),
            "on_header_field": lambda d, a, b: self._header(0, d[a:b]),
            "on_header_value": lambda d, a, b: self._header(1, d[a:b]),
            "on_headers_finished": self._headers_finished,
            "on_part_data": lambda d, a, b: self._data(d[a:b]),
            "on_part_end": self._end,
            "on_end": self._finished,
        }

    def _begin(self):
        self._headers, self._target = [], None

    def _header(self, index: int, data: bytes):
        self._headers[-1][index] += data
        if len(self._headers) > 8 or len(self._headers[-1][index]) > 8192:
            raise AppError("invalid_upload", "Send the file as a normal multipart form.")

    def _headers_finished(self):
        headers = {name.lower(): value for name, value in self._headers}
        _, options = parse_options_header(headers.get(b"content-disposition", b""))
        name = options.get(b"name", b"").decode("utf-8", "replace")
        if name == "file" and b"filename" in options and self.filename is None:
            self.filename = options[b"filename"].decode("utf-8", "replace").replace("%22", '"')
            self._file = self.path.open("wb")
        elif len(self.fields) < 8:
            self._target = self.fields.setdefault(name, bytearray())

    def _data(self, data: bytes):
        if self._file:
            self.size += len(data)
            if self.size > self.max_bytes:
                raise too_large(self.max_bytes)
            self._file.write(data)
        elif self._target is not None:
            if len(self._target) + len(data) > MAX_FIELD_BYTES:
                raise AppError("invalid_upload", "A form field is too long.")
            self._target += data

    def _end(self):
        self.close()
        self._target = None

    def _finished(self):
        self.complete = True

    def close(self):
        if self._file:
            self._file.close()
            self._file = None

    def field(self, name: str) -> str | None:
        value = self.fields.get(name)
        return None if value is None else value.decode("utf-8", "replace")


async def receive_upload(request: Request, folder, max_bytes: int) -> Upload:
    content_type, options = parse_options_header(request.headers.get("content-type", ""))
    if content_type != b"multipart/form-data" or not options.get(b"boundary"):
        raise AppError("invalid_upload", "Send the file as multipart/form-data.")
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > max_bytes + MAX_FIELD_BYTES * 16:
        raise too_large(max_bytes)
    upload = Upload(folder, max_bytes)
    parser = MultipartParser(options[b"boundary"], upload.callbacks())
    try:
        async for chunk in request.stream():
            parser.write(chunk)
    except MultipartParseError:
        raise AppError("invalid_upload", "The upload is malformed; send it again.") from None
    finally:
        upload.close()
    if upload.filename is None or not upload.complete:
        raise AppError("invalid_upload", "Choose a file and send it again.", 422)
    if upload.size == 0:
        raise AppError("empty_file", "The file is empty; choose another one.", 422)
    return upload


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
    job_id = jobs.new_id()
    folder = jobs.folder(job_id)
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
    record = new_record(jobs.new_id(), url, {"type": "url", "url": url}, options)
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


# Transcript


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
def get_transcript(job_id: str, jobs: JobStore = Depends(store)):
    return jobs.transcript(job_id)


@router.put("/jobs/{job_id}/transcript")
def put_transcript(job_id: str, body: TranscriptUpdate, jobs: JobStore = Depends(store)):
    segments = [s.model_dump() for s in body.segments]
    return jobs.save_transcript(job_id, body.revision, segments)


@router.post("/jobs/{job_id}/transcript/reset")
def reset_transcript(job_id: str, jobs: JobStore = Depends(store)):
    return jobs.reset_transcript(job_id)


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


def attachment(title: str, ext: str) -> str:
    name = "".join(c for c in title if c.isprintable() and c not in '\\/:*?"<>|').strip(" .")
    name = f"{name[:120] or 'transcript'}.{ext}"
    ascii_name = name.encode("ascii", "replace").decode().replace("?", "_").replace(";", "_")
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name, safe='')}"


@router.get("/jobs/{job_id}/export")
def export_job(
    job_id: str, format: Literal["srt", "vtt", "txt", "json"], jobs: JobStore = Depends(store)
):
    content = subtitles.export(jobs.transcript(job_id), format)
    return Response(
        content.encode("utf-8", "replace"),
        media_type=f"{subtitles.FORMATS[format]}; charset=utf-8",
        headers={"Content-Disposition": attachment(jobs.get(job_id)["title"], format)},
    )


@router.get("/jobs/{job_id}/media")
def get_media(job_id: str, jobs: JobStore = Depends(store)):
    path = jobs.media_path(job_id)
    ext = path.suffix.lstrip(".")
    return FileResponse(path, media_type=MEDIA_TYPES.get(ext, "application/octet-stream"))


# System and events


@router.get("/system")
def system(request: Request, jobs: JobStore = Depends(store)):
    engine = jobs.engine
    device, device_name = request.app.state.device_probe.result()
    models = []
    for model in model_ids(jobs):
        label, size_mb = engines.MODELS.get(model, (model, None))
        downloaded = engines.is_downloaded(engine.name, model)
        models.append({"id": model, "label": label, "size_mb": size_mb, "downloaded": downloaded})
    return {
        "version": __version__,
        "device": device,
        "device_name": device_name,
        "engine": engine.name,
        "engines": engines.installed_engines(),
        "models": models,
        "default_model": jobs.settings.default_model,
        "languages": [{"code": c, "name": n} for c, n in engines.LANGUAGES.items()],
        "max_upload_mb": jobs.settings.max_upload_mb,
        "storage": {
            "path": str(jobs.settings.storage_dir.resolve()),
            "used_bytes": folder_size(jobs.root),
            "free_bytes": shutil.disk_usage(jobs.root).free,
        },
    }


def folder_size(folder: Path) -> int:
    total = 0
    for file in folder.glob("*/*"):
        try:
            total += file.stat().st_size
        except FileNotFoundError:
            continue  # deleted while counting
    return total


class DeviceProbe:
    """Finds the device once, outside the request: the first import of the engine can take long."""

    def __init__(self, engine):
        self.engine = engine
        self.found = (None, None)
        self.done = threading.Event()
        self.lock = threading.Lock()
        self.thread: threading.Thread | None = None

    def result(self, wait: float = 1.0) -> tuple[str | None, str | None]:
        with self.lock:
            if self.thread is None:
                self.thread = threading.Thread(target=self._run, daemon=True)
                self.thread.start()
        self.done.wait(wait)
        return self.found

    def _run(self) -> None:
        try:
            self.found = self.engine.describe_device()
        except Exception:
            logger.exception("Could not detect the device")
            self.found = ("unknown", None)
        finally:
            self.done.set()


class Hub:
    """Fans job events out to WebSocket clients; `publish` is safe from any thread."""

    def __init__(self):
        self.loop: asyncio.AbstractEventLoop | None = None
        self.clients: set[asyncio.Queue] = set()

    def publish(self, event: dict) -> None:
        if self.loop and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self._deliver, event)

    def _deliver(self, event: dict) -> None:
        for queue in list(self.clients):
            if queue.full():
                # A client this far behind is stuck; closing makes it reconnect and reload.
                self.clients.discard(queue)
                queue.get_nowait()
                queue.put_nowait(None)
            else:
                queue.put_nowait(event)


@router.websocket("/events")
async def events(websocket: WebSocket):
    hub: Hub = websocket.app.state.hub
    queue: asyncio.Queue = asyncio.Queue(maxsize=1000)
    hub.clients.add(queue)
    sender = None

    async def send():
        try:
            while (event := await queue.get()) is not None:
                await websocket.send_json(event)
            await websocket.close(1013)
        except (WebSocketDisconnect, RuntimeError, OSError):
            hub.clients.discard(queue)

    try:
        await websocket.accept()
        sender = asyncio.create_task(send())
        while (await websocket.receive())["type"] != "websocket.disconnect":
            pass
    finally:
        hub.clients.discard(queue)
        if sender:
            sender.cancel()
