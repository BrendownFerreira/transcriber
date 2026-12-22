from html import escape

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from .. import __version__

router = APIRouter(include_in_schema=False)


def render(request: Request, name: str, job_id: str | None = None):
    return request.app.state.templates.TemplateResponse(
        request=request, name=name, context={"job_id": job_id, "version": __version__}
    )


@router.get("/")
def index(request: Request):
    return render(request, "index.html")


@router.get("/library")
def library(request: Request):
    return render(request, "library.html")


@router.get("/jobs/{job_id}")
def job(request: Request, job_id: str):
    request.app.state.store.get(job_id)
    return render(request, "job.html", job_id)


@router.get("/system")
def system(request: Request):
    return render(request, "system.html")


@router.get("/docs")
def docs(request: Request):
    # Built here because the stock documentation pages load scripts from a CDN.
    rows = "".join(
        f"<tr><td>{method.upper()}</td><td><code>{escape(path)}</code></td>"
        f"<td>{escape(operation.get('summary', ''))}</td></tr>"
        for path, operations in request.app.openapi()["paths"].items()
        for method, operation in operations.items()
    )
    return HTMLResponse(
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        "<title>Transcriber API reference</title><h1>API reference</h1>"
        f"<table>{rows}</table>"
        "<p>WebSocket: <code>/api/v1/events</code>. Full schema: "
        '<a href="/api/v1/openapi.json">openapi.json</a>.</p>'
    )


@router.get("/history")
def history():
    return RedirectResponse("/library", status_code=301)
