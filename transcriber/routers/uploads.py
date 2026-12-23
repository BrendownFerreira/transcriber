"""Receives a file as multipart, straight to disk."""

import errno
import shutil
from contextlib import suppress

from fastapi import Request
from python_multipart.exceptions import MultipartParseError
from python_multipart.multipart import MultipartParser, parse_options_header

from ..core.errors import AppError
from ..services.jobs import FREE_BYTES

MAX_FIELD_BYTES = 64 * 1024
CHECK_BYTES = 16 * 1024 * 1024  # how often the free space is checked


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


def storage_full() -> AppError:
    return AppError("storage_full", "The disk is full; remove old jobs first.", 507)


def declared_size(request: Request) -> int:
    declared = request.headers.get("content-length", "")
    return int(declared) if declared.isascii() and declared.isdigit() else 0


async def drain(request: Request, max_bytes: int) -> None:
    """Read and drop the body: a client still sending would lose the answer."""
    async for chunk in request.stream():
        max_bytes -= len(chunk)
        if max_bytes < 0:
            return


async def receive_upload(request: Request, folder, max_bytes: int) -> Upload:
    content_type, options = parse_options_header(request.headers.get("content-type", ""))
    if content_type != b"multipart/form-data" or not options.get(b"boundary"):
        raise AppError("invalid_upload", "Send the file as multipart/form-data.")
    if declared_size(request) > max_bytes + MAX_FIELD_BYTES * 16:
        raise too_large(max_bytes)
    upload = Upload(folder, max_bytes)
    parser = MultipartParser(options[b"boundary"], upload.callbacks())
    try:
        check_at = 0
        async for chunk in request.stream():
            parser.write(chunk)
            if upload.size >= check_at:  # the size may not be declared, or others are arriving
                check_at = upload.size + CHECK_BYTES
                if shutil.disk_usage(folder).free < FREE_BYTES:
                    raise storage_full()
    except MultipartParseError:
        raise AppError("invalid_upload", "The upload is malformed; send it again.") from None
    except OSError as exc:
        if exc.errno != errno.ENOSPC:
            raise
        raise storage_full() from None
    finally:
        with suppress(OSError):  # a full disk fails again here
            upload.close()
    if upload.filename is None or not upload.complete:
        raise AppError("invalid_upload", "Choose a file and send it again.", 422)
    if upload.size == 0:
        raise AppError("empty_file", "The file is empty; choose another one.", 422)
    return upload
