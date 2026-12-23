"""Jobs as folders on disk, and the legacy transcripts."""

import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

from ..core.config import Settings
from ..core.errors import AppError

logger = logging.getLogger(__name__)

RUNNING = ("downloading", "transcribing")
ACTIVE = ("queued", *RUNNING, "translating")
JOB_ID = re.compile(r"[0-9a-f]{32}")


def now(timestamp: float | None = None) -> str:
    moment = datetime.now(UTC) if timestamp is None else datetime.fromtimestamp(timestamp, UTC)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _replace(source: str, target: Path) -> None:
    # On Windows a scanner or indexer can hold the target open for a moment.
    for attempt in range(20):
        try:
            return os.replace(source, target)
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)


def write_json(path: Path, data) -> None:
    text = json.dumps(data, ensure_ascii=False)
    handle, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(text)
        _replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


# What 1.0.0 saves. A later field does not belong here, or older jobs would disappear.
REQUIRED = frozenset(
    "id title source options status stage progress language duration kind media_file timed "
    "segment_count created_at queued_at finished_at error".split()
)


def new_record(job_id: str, title: str, source: dict, options: dict) -> dict:
    created = now()
    return {
        "id": job_id,
        "title": title,
        "source": source,
        "status": "queued",
        "progress": 0,
        "stage": "queued",
        "options": options,
        "language": options["language"],
        "duration": None,
        "media_file": None,
        "kind": "audio",
        "timed": True,
        "segment_count": 0,
        "created_at": created,
        "finished_at": None,
        "error": None,
        "keep": False,
        "edited": False,
        "translations": {},
        "queued_at": datetime.now(UTC).timestamp(),
    }


class StorageInUse(RuntimeError):
    pass


def lock_storage(folder: Path):
    """Hold an exclusive lock until the returned file is closed; a crash releases it too."""
    file = (folder / ".lock").open("a+b")
    try:
        if os.name == "nt":
            import msvcrt

            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        file.close()
        raise StorageInUse(f"Transcriber is already running with the storage {folder}") from None
    return file


class Storage:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.root = settings.storage_dir / "jobs"
        self.legacy_dir = settings.storage_dir / "transcriptions"
        self._leftovers: set[Path] = set()
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock_file = lock_storage(settings.storage_dir)

    def open(self) -> None:
        if self._lock_file.closed:
            self._lock_file = lock_storage(self.settings.storage_dir)

    def close(self) -> None:
        self._lock_file.close()

    @staticmethod
    def new_id() -> str:
        return uuid.uuid4().hex

    def load(self) -> dict[str, dict]:
        """Read every job as it was saved."""
        records: dict[str, dict] = {}
        deleted = set()
        for folder in self.root.iterdir():
            if not (folder.is_dir() and JOB_ID.fullmatch(folder.name)):
                continue
            path = folder / "job.json"
            if not path.exists():
                shutil.rmtree(folder, ignore_errors=True)  # interrupted upload or delete
                continue
            try:
                record = read_json(path)
                if record.get("deleted"):
                    deleted.add(folder.name)
                    continue
                # Every path of a job comes from its id, so a wrong one would reach other files.
                if record["id"] != folder.name:
                    raise ValueError("The id is not the name of the folder")
                missing = REQUIRED - record.keys()
                if missing:
                    raise KeyError(*sorted(missing))
                if "edited" not in record:  # saved by an older version
                    record["edited"] = self.edited(record)
                records[record["id"]] = record
                for unfinished in folder.glob("*.tmp"):
                    unfinished.unlink(missing_ok=True)
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                logger.error("Skipping unreadable job %s", folder.name, exc_info=True)

        for text in sorted(self.legacy_dir.glob("*.txt")):
            job_id = hashlib.md5(text.name.encode(), usedforsecurity=False).hexdigest()
            if job_id not in records and job_id not in deleted:
                records[job_id] = self._legacy_record(job_id, text)

        return records

    def _legacy_record(self, job_id: str, path: Path) -> dict:
        record = new_record(
            job_id,
            path.stem,
            {"type": "legacy", "url": None},
            {"language": None, "model": self.settings.default_model, "task": "transcribe"},
        )
        modified = now(path.stat().st_mtime)
        record.update(
            status="completed",
            progress=100,
            stage="done",
            timed=False,
            created_at=modified,
            finished_at=modified,
            legacy_file=path.name,
        )
        record["segment_count"] = len(self._legacy_transcript(record)["segments"])
        return record

    def _legacy_transcript(self, record: dict) -> dict:
        try:
            text = (self.legacy_dir / record["legacy_file"]).read_text("utf-8", errors="replace")
        except OSError:
            text = ""
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        segments = [
            {"id": f"s{n}", "start": 0.0, "end": 0.0, "text": line, "words": []}
            for n, line in enumerate(lines, 1)
        ]
        return {
            "revision": 1,
            "language": None,
            "timed": False,
            "edited": False,
            "segments": segments,
        }

    def folder(self, job_id: str) -> Path:
        return self.root / job_id

    def save(self, record: dict) -> None:
        folder = self.folder(record["id"])
        folder.mkdir(parents=True, exist_ok=True)
        if record["status"] == "translating":
            # The transcript is ready, and a version without translations must see it so.
            record = {**record, "status": "completed"}
        write_json(folder / "job.json", record)

    def media(self, record: dict) -> Path | None:
        if not record["media_file"]:
            return None
        path = self.folder(record["id"]) / record["media_file"]
        return path if path.is_file() else None

    def transcript(self, record: dict, name: str = "transcript.json") -> dict:
        path = self.folder(record["id"]) / name
        if path.is_file():
            return read_json(path)
        if record.get("legacy_file"):
            return self._legacy_transcript(record)
        raise AppError("not_ready", "The transcript is not ready yet.", 409)

    def next_revision(self, record: dict, name: str) -> int:
        """For a text that is written again: a page still open on the old one must notice."""
        try:
            return self.transcript(record, name)["revision"] + 1
        except (AppError, OSError, ValueError, KeyError, TypeError):
            return int(time.time())  # missing or damaged; no page can hold a number so high

    def corrected(self, record: dict, name: str) -> bool:
        """Whether this text has corrections that can still be read."""
        try:
            return bool(read_json(self.folder(record["id"]) / name)["edited"])
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def edited(self, record: dict) -> bool:
        """Whether someone corrected the text or a translation; in doubt, yes."""
        try:
            files = self.folder(record["id"]).glob("transcript*.json")
            return any(read_json(file)["edited"] for file in files)
        except (OSError, ValueError, KeyError, TypeError):
            return True

    def size(self, record: dict) -> int:
        folder = self.folder(record["id"])
        return sum(file.stat().st_size for file in folder.glob("*") if file.is_file())

    def write_transcript(
        self, job_id: str, transcript: dict, name: str = "transcript.json"
    ) -> None:
        self.folder(job_id).mkdir(parents=True, exist_ok=True)
        write_json(self.folder(job_id) / name, transcript)

    def remove(self, record: dict) -> None:
        folder = self.folder(record["id"])
        if record.get("legacy_file"):
            # The old text file is never touched; a marker hides the job instead.
            shutil.rmtree(folder, ignore_errors=True)
            folder.mkdir(parents=True, exist_ok=True)
            write_json(folder / "job.json", {"id": record["id"], "deleted": True})
        else:
            (folder / "job.json").unlink(missing_ok=True)
            shutil.rmtree(folder, ignore_errors=True)
            if folder.exists():
                self._leftovers.add(folder)

    def remove_media(self, job_id: str) -> None:
        for path in self.folder(job_id).glob("media.*"):
            try:
                path.unlink(missing_ok=True)
            except PermissionError:
                logger.warning("Could not remove %s yet", path)

    def discard(self, job_id: str) -> None:
        folder = self.folder(job_id)
        if not (folder / "job.json").exists():
            shutil.rmtree(folder, ignore_errors=True)

    def remove_leftovers(self) -> None:
        for folder in list(self._leftovers):
            shutil.rmtree(folder, ignore_errors=True)
            if not folder.exists():
                self._leftovers.discard(folder)
