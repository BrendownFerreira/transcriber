import logging
from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.requests import Request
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


def error_body(code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message}}


def _hostname(netloc: str) -> str:
    try:
        return (urlsplit(f"//{netloc}").hostname or "").lower()
    except ValueError:
        return ""


class SecurityMiddleware:
    """Allowed hosts, same-origin writes, response headers and a cap on non-upload bodies."""

    def __init__(self, app, allowed_hosts: tuple[str, ...], on_error):
        self.app = app
        self.on_error = on_error
        self.allowed = {h.strip("[]").lower() for h in allowed_hosts}

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)

        rejection = self._reject(scope)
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
                if scope["path"].startswith("/static/"):
                    # Always revalidate, or an upgrade mixes old and new modules.
                    headers["Cache-Control"] = "no-cache"
            await send(message)

        if rejection:
            response = JSONResponse(error_body(*rejection), status_code=403)
            return await response(scope, receive, send_with_headers)

        if not (scope["method"] == "POST" and scope["path"] == UPLOAD_PATH):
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

    def _reject(self, scope) -> tuple[str, str] | None:
        headers = Headers(scope=scope)
        host = headers.get("host", "")
        if _hostname(host) not in self.allowed:
            return "host_not_allowed", "Add this host name to ALLOWED_HOSTS to use it."
        writes = scope["type"] == "websocket" or scope["method"] not in SAFE_METHODS
        origin = headers.get("origin")
        if writes and origin is not None and urlsplit(origin).netloc.lower() != host.lower():
            return "origin_not_allowed", "Open the app at its own address and try again."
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
