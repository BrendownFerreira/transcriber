# Working in this repository

Transcriber is a local web app that turns audio, video and links into text with Whisper.
Text is the main result. YouTube import, the editor and SRT/VTT subtitles are features around it, so
screens and documents lead with the transcript. It must stay easy to open, to self-host and to script.

Read [docs/features/transcription.md](docs/features/transcription.md) first. It holds the
requirements, the job states and the API contract. Decisions are in [docs/decisions](docs/decisions).

## Map

| Path | Holds |
|---|---|
| `transcriber/core` | Settings, errors, the security middleware |
| `transcriber/services/jobs.py` | Job store and the single worker |
| `transcriber/services/engine.py` | faster-whisper (default) and openai-whisper (extra) |
| `transcriber/services/media.py` | yt-dlp downloads and the private address guard |
| `transcriber/services/subtitles.py` | Text and subtitle export, reflow; no input or output |
| `transcriber/routers` | REST API, WebSocket and page shells |
| `packaging/windows.py` | Entry point of `Transcriber.exe` |
| `transcriber/static`, `transcriber/templates` | Plain ES modules, CSS and Jinja2; no build step |

```mermaid
flowchart LR
    browser[Browser] -->|REST and WebSocket| api[routers/api]
    scripts[Scripts] -->|REST| api
    api --> store[services/jobs]
    store --> worker[One worker thread]
    worker --> media[services/media] --> sites[(Video sites)]
    worker --> engine[services/engine] --> model[(Whisper model)]
    api --> subtitles[services/subtitles]
    store --> disk[(STORAGE_DIR)]
```

## Commands

```sh
pip install -e ".[dev]"
ruff check . && ruff format --check .
pytest
node --test tests/js/*.test.mjs
```

## Rules

- A bug fix comes with a test that fails without it.
- A change to the API changes the contract document in the same commit. A change users notice goes in `CHANGELOG.md`.
- A choice that is costly to undo gets a record in `docs/decisions/YYYY-MM-DD-name.md`.
- Files are reached by job id, never by a path or name from the request.
- Every outgoing request for a user's link goes through the address guard in `media.py`.
- The page loads nothing from other hosts: no CDN, remote font or telemetry.
- There is no login or roles. Do not listen on a public address by default.
- One job runs at a time, and slow work stays off the event loop.
- `storage/` is the user's data. Tests use a temporary folder.
- Screens work with a keyboard, at 360 px wide and in both themes. Color never carries meaning alone.
