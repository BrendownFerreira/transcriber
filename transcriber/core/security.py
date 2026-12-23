import hashlib
import hmac
import logging
from urllib.parse import urlsplit

from starlette._utils import get_route_path
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.requests import HTTPConnection, Request
from starlette.responses import JSONResponse

logger = logging.getLogger(__name__)

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "media-src 'self' blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; "
        "form-action 'self'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
MAX_JSON_BYTES = 32 * 1024 * 1024
UPLOAD_PATH = "/api/v1/jobs"
SESSION_PATH = "/api/v1/session"
SESSION_COOKIE = "transcriber_session"


def error_body(code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message}}


def same(given: str, expected: str) -> bool:
    return hmac.compare_digest(given.encode(), expected.encode())


def session_token(key: str) -> str:
    """What the cookie holds: it proves the key without being it, and a new key ends it."""
    return hmac.new(key.encode(), b"transcriber session", hashlib.sha256).hexdigest()


def _hostname(netloc: str) -> str:
    try:
        return (urlsplit(f"//{netloc}").hostname or "").lower()
    except ValueError:
        return ""


class SecurityMiddleware:
    """Allowed hosts, same-origin writes, the optional key, headers and a cap on bodies."""

    def __init__(self, app, allowed_hosts: tuple[str, ...], on_error, api_key: str = ""):
        self.app = app
        self.on_error = on_error
        self.api_key = api_key
        self.allowed = {h.strip("[]").lower() for h in allowed_hosts}

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)

        path = get_route_path(scope)  # what the router reads: without the prefix of a proxy
        rejection = self._reject(scope, path)
        if scope["type"] == "websocket":
            if rejection:
                return await send({"type": "websocket.close", "code": 1008})
            return await self.app(scope, receive, send)

        started = False

        async def send_with_headers(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = MutableHeaders(scope=message)
                headers.update(SECURITY_HEADERS)
                if path.startswith("/static/"):
                    # Always revalidate, or an upgrade mixes old and new modules.
                    headers["Cache-Control"] = "no-cache"
            await send(message)

        if rejection:
            status = 401 if rejection[0] == "key_required" else 403
            headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
            response = JSONResponse(error_body(*rejection), status, headers)
            return await response(scope, receive, send_with_headers)

        if not (scope["method"] == "POST" and path == UPLOAD_PATH):
            receive = self._capped(receive)
        try:
            await self.app(scope, receive, send_with_headers)
        except Exception:
            # Handled here so that error responses carry the headers too.
            logger.exception("Unhandled error on %s %s", scope["method"], scope["path"])
            if not started:
                response = self.on_error(
                    Request(scope), 500, "internal_error", "Something failed; check the server log."
                )
                await response(scope, receive, send_with_headers)

    def _reject(self, scope, path: str) -> tuple[str, str] | None:
        headers = Headers(scope=scope)
        host = headers.get("host", "")
        if _hostname(host) not in self.allowed:
            return "host_not_allowed", "Add this host name to ALLOWED_HOSTS to use it."
        writes = scope["type"] == "websocket" or scope["method"] not in SAFE_METHODS
        origin = headers.get("origin")
        if writes and origin is not None and urlsplit(origin).netloc.lower() != host.lower():
            return "origin_not_allowed", "Open the app at its own address and try again."
        if self.api_key and path.startswith("/api/") and path != SESSION_PATH:
            scheme, _, given = headers.get("authorization", "").partition(" ")
            cookie = HTTPConnection(scope).cookies.get(SESSION_COOKIE, "")
            if not (
                (scheme.lower() == "bearer" and same(given.strip(), self.api_key))
                or same(cookie, session_token(self.api_key))
            ):
                return "key_required", "Send the API key as 'Authorization: Bearer <key>'."
        return None

    @staticmethod
    def _capped(receive):
        total = 0

        async def capped():
            nonlocal total
            message = await receive()
            total += len(message.get("body", b""))
            if total > MAX_JSON_BYTES:
                raise HTTPException(413, "The request body is too large.")
            return message

        return capped
