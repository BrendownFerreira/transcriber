import asyncio
import logging
from contextlib import asynccontextmanager
from http import HTTPStatus

from dotenv import find_dotenv, load_dotenv
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from jinja2 import TemplateNotFound
from starlette.exceptions import HTTPException

from . import __version__
from .core.config import Settings
from .core.errors import AppError
from .core.security import SecurityMiddleware, error_body
from .routers import events, jobs, pages, preferences, session, system, transcripts
from .services import engine as engines
from .services import media, translation
from .services.jobs import JobStore

HTTP_MESSAGES = {
    404: "This address does not exist; check it or go to the start page.",
    405: "This address does not accept that method.",
    413: "The request body is too large.",
}


def error_response(request: Request, status: int, code: str, message: str, headers=None):
    if request.url.path.startswith("/api/"):
        return JSONResponse(error_body(code, message), status, headers)
    title = HTTPStatus(status).phrase
    try:
        return request.app.state.templates.TemplateResponse(
            request=request,
            name="error.html",
            context={"status": status, "title": title, "message": message, "version": __version__},
            status_code=status,
        )
    except TemplateNotFound:
        return HTMLResponse(f"<!doctype html><title>{title}</title><h1>{status}</h1>", status)


def on_app_error(request: Request, exc: AppError):
    return error_response(request, exc.status, exc.code, exc.message, exc.headers)


def on_http_error(request: Request, exc: HTTPException):
    status = HTTPStatus(exc.status_code)
    message = HTTP_MESSAGES.get(status, f"{status.phrase}.")
    return error_response(request, status.value, status.name.lower(), message)


def on_invalid_request(request: Request, exc: RequestValidationError):
    first = exc.errors()[0]
    where = ".".join(str(part) for part in first["loc"][1:]) or "body"
    message = f"Fix the field '{where}': {first['msg']}."
    return error_response(request, 422, "invalid_request", message)


def create_app(
    settings: Settings | None = None, *, engine=None, downloader=None, translator=None
) -> FastAPI:
    if settings is None:
        load_dotenv(find_dotenv(usecwd=True))
        settings = Settings.from_env()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    hub = events.Hub()
    store = JobStore(
        settings,
        engine or engines.create_engine(settings.engine, settings.device),
        downloader or media.download,
        translator or translation.Translator(settings.device),
    )
    store.listeners.append(hub.publish)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        hub.loop = asyncio.get_running_loop()
        store.start()
        try:
            yield
        finally:
            await asyncio.to_thread(store.stop)

    app = FastAPI(
        title="Transcriber",
        version=__version__,
        lifespan=lifespan,
        # The bundled documentation pages load scripts from a CDN, which the policy forbids.
        docs_url=None,
        redoc_url=None,
        openapi_url="/api/v1/openapi.json",
        exception_handlers={
            AppError: on_app_error,
            HTTPException: on_http_error,
            RequestValidationError: on_invalid_request,
        },
    )
    app.state.store = store
    app.state.hub = hub
    app.state.device_probe = system.DeviceProbe(store.engine)
    app.state.templates = Jinja2Templates(directory=settings.templates_dir)
    app.add_middleware(
        SecurityMiddleware,
        allowed_hosts=settings.allowed_hosts,
        on_error=error_response,
        api_key=settings.api_key,
    )
    app.mount("/static", StaticFiles(directory=settings.static_dir, check_dir=False), name="static")
    for part in (jobs, transcripts, system, preferences, session, events):
        app.include_router(part.router, prefix="/api/v1")
    app.include_router(pages.router)

    @app.get("/health", include_in_schema=False)
    def health():
        return {"status": "ok"}

    return app
