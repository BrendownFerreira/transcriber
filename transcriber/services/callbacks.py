"""Tells another system that a job ended. Only hosts the operator listed are called."""

from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import logging
import socket
import threading
import time
import uuid
from contextlib import suppress
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from ..core.errors import AppError
from .cleanup import FINISHED

if TYPE_CHECKING:
    from .jobs import JobStore

logger = logging.getLogger(__name__)

WAITS = (10, 60, 300, 1800)  # seconds before each new attempt
TIMEOUT = 10  # to connect, and then for the whole answer


def is_allowed(url: str, hosts: tuple[str, ...]) -> bool:
    """Each entry is a host name, which allows every port, or host:port."""
    if not (url.isascii() and url.isprintable()) or " " in url or "\\" in url:
        return False
    try:
        parts = urlsplit(url)
        port = parts.port or (443 if parts.scheme == "https" else 80)
        if parts.scheme not in ("http", "https") or not parts.hostname or "@" in parts.netloc:
            return False
        for host in hosts:
            entry = urlsplit(f"//{host}")
            if entry.hostname == parts.hostname and entry.port in (None, port):
                return True
    except ValueError:
        pass
    return False


def new_callback(url: str | None, hosts: tuple[str, ...]) -> dict | None:
    if not url:
        return None
    if len(url) > 2048 or not is_allowed(url, hosts):
        raise AppError(
            "callback_not_allowed", "Add the host of callback_url to WEBHOOK_HOSTS to use it.", 422
        )
    return {"url": url, "status": "waiting", "attempts": 0}


def after(callback: dict, status: str) -> dict:
    """What a new job status does to its callback."""
    fresh = {"url": callback["url"], "status": "waiting", "attempts": 0}
    if status not in FINISHED:
        return fresh
    return {**fresh, "status": "pending", "id": uuid.uuid4().hex, "next_at": time.time()}


def _is_moment(at) -> bool:
    return type(at) in (int, float) and 0 <= at < 2**33  # until the year 2242


def is_valid(callback) -> bool:
    """Whether a callback read from disk can be used."""
    if not (isinstance(callback, dict) and isinstance(callback.get("url"), str)):
        return False
    if type(callback.get("attempts")) is not int:
        return False
    if callback.get("status") == "waiting":
        return True
    if callback.get("status") in ("delivered", "failed"):
        return _is_moment(callback.get("ended_at"))
    if callback.get("status") != "pending":
        return False
    return isinstance(callback.get("id"), str) and _is_moment(callback.get("next_at"))


def sign(secret: str, delivery: str, timestamp: str, body: bytes) -> str:
    message = f"{delivery}.{timestamp}.".encode() + body
    return "sha256=" + hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def send(url: str, secret: str, delivery: str, job: dict) -> int:
    """POST once and return the HTTP status. Redirects and proxies are not followed."""
    body = json.dumps({"id": delivery, "event": f"job.{job['status']}", "job": job}).encode()
    timestamp = str(int(time.time()))
    parts = urlsplit(url)
    secure = parts.scheme == "https"
    kind = http.client.HTTPSConnection if secure else http.client.HTTPConnection
    # Without a port, http.client would read one from the end of an IPv6 address.
    port = parts.port or (443 if secure else 80)
    connection = kind(parts.hostname, port, timeout=TIMEOUT)
    late = threading.Event()

    def give_up(sock: socket.socket) -> None:
        late.set()
        with suppress(OSError):
            sock.shutdown(socket.SHUT_RDWR)

    timer = None
    try:
        connection.connect()
        timer = threading.Timer(TIMEOUT, give_up, (connection.sock,))
        timer.daemon = True
        timer.start()
        target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "Transcriber",
            "X-Transcriber-Delivery": delivery,
            "X-Transcriber-Timestamp": timestamp,
            "X-Transcriber-Signature": sign(secret, delivery, timestamp, body),
        }
        connection.request("POST", target, body, headers)
        status = connection.getresponse().status
        if late.is_set():
            raise TimeoutError
        return status
    finally:
        if timer:
            timer.cancel()
        connection.close()


class Callbacks:
    """Delivers in its own thread. What is pending lives in job.json, so a restart goes on."""

    # shortcut: one delivery at a time, so a host that hangs delays the others by TIMEOUT
    # per attempt; use a small pool if several systems share one installation.

    def __init__(self, store: JobStore):
        self.store = store
        self._closed = threading.Event()
        self._wake = threading.Event()

    def start(self) -> None:
        self._closed = threading.Event()
        threading.Thread(
            target=self._run, args=(self._closed,), name="callbacks", daemon=True
        ).start()

    def stop(self) -> None:
        self._closed.set()
        self._wake.set()

    def wake(self) -> None:
        self._wake.set()

    def _run(self, closed: threading.Event) -> None:
        while not closed.is_set():
            try:
                delay = self._step(closed)
            except Exception:
                logger.exception("Callback delivery failed; it goes on in a minute")
                delay = 60
            self._wake.wait(delay)
            self._wake.clear()

    def _step(self, closed: threading.Event) -> float | None:
        """Deliver the next one. Returns how long to wait; None is until something happens."""
        store = self.store
        with store.lock:
            pending = [
                r
                for r in store.records.values()
                if r.get("callback") and r["callback"]["status"] == "pending"
            ]
            if not pending:
                return None
            record = min(pending, key=lambda r: r["callback"]["next_at"])
            callback = record["callback"]
            wait = callback["next_at"] - time.time()
            if 0 < wait <= WAITS[-1]:  # longer means that the clock was moved back
                return wait
            job = store.public(record)
        delivered, last = False, False
        if is_allowed(callback["url"], store.settings.webhook_hosts):
            try:
                status = send(callback["url"], store.settings.webhook_secret, callback["id"], job)
                delivered = 200 <= status < 300
                problem = f"HTTP {status}"
            except Exception as exc:  # whatever it is, the others must go on
                problem = type(exc).__name__
        else:
            problem, last = "its host left WEBHOOK_HOSTS", True
        attempts = callback["attempts"] + 1
        new = {**callback, "attempts": attempts}
        if delivered:
            new["status"] = "delivered"
        elif last or attempts > len(WAITS):
            new["status"] = "failed"
        else:
            new["next_at"] = time.time() + WAITS[attempts - 1]
        if new["status"] != "pending":
            new["ended_at"] = time.time()
        if not delivered:
            logger.warning("Callback of job %s, attempt %d: %s", job["id"], attempts, problem)
        with store.lock:
            current = store.records.get(job["id"])
            same = current is record and (record["callback"] or {}).get("id") == callback["id"]
            if same and not closed.is_set():
                try:
                    store.edit(job["id"], callback=new)
                except OSError:
                    logger.error("Could not save the callback of job %s", job["id"])
                    record["callback"] = new  # or it would be sent again without a pause
        return 0
