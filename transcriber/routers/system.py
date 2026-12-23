"""Describes this installation: device, engine, models and storage."""

import logging
import shutil
import threading
from pathlib import Path

from fastapi import APIRouter, Depends, Request

from .. import __version__
from ..services import engine as engines
from ..services import translation
from ..services.jobs import JobStore
from .deps import model_ids, store

logger = logging.getLogger(__name__)
router = APIRouter()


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
        "translation": {
            "models": translation.available(),
            "languages": [{"code": c, "name": n} for c, n in translation.TARGETS.items()],
        },
        "queue": jobs.queue(),
        "key_required": bool(jobs.settings.api_key),
        "max_upload_mb": jobs.settings.max_upload_mb,
        "storage": {
            "path": str(jobs.settings.storage_dir.resolve()),
            "used_bytes": folder_size(jobs.storage.root),
            "free_bytes": shutil.disk_usage(jobs.storage.root).free,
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
