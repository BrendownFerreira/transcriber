# Working in this repository

Transcriber is a local web app that turns audio, video and links into text with Whisper.
Text is the main result. YouTube import, the editor and SRT/VTT subtitles are features around it, so
screens and documents lead with the transcript. It must stay easy to open, to self-host and to script.

This file is a map. The explanations are in [docs](docs/README.md); read only what the task needs.

## Read before you change

| You will change | Read |
|---|---|
| Jobs, the API, pages, the editor or exports | [transcription.md](docs/features/transcription.md) |
| Access, callbacks or anything other systems use | [service.md](docs/features/service.md) and its [decision](docs/decisions/2026-12-23-service-access.md) |
| An engine or a model | [faster-whisper by default](docs/decisions/2026-12-21-faster-whisper-default.md) |
| Translation | [Two translation models](docs/decisions/2026-12-23-translation-models.md) |
| What is removed, or a setting | [Cleanup rules](docs/decisions/2026-12-23-cleanup-rules.md) |
| Supported systems | [Linux and Windows](docs/decisions/2026-12-23-linux-and-windows.md) |
| Python versions or dependencies | [Python versions](docs/decisions/2026-12-22-python-versions.md) |
| `Transcriber.exe`, workflows or a release | [Windows program](docs/decisions/2026-12-22-windows-program.md) and [development.md](docs/development.md) |
| Branches, merge, deploy | [development.md](docs/development.md) |

## Update in the same commit

| What changed | Update |
|---|---|
| API, job states, pages, security or distribution | [transcription.md](docs/features/transcription.md) |
| Something users notice | [CHANGELOG.md](CHANGELOG.md) |
| Install, settings or usage | [README.md](README.md) and [README.pt-BR.md](README.pt-BR.md), both |
| A setting | [.env.example](.env.example) |
| Supported Python versions | `pyproject.toml`, the test matrix, both READMEs and a new decision record |
| How work is done or released | [development.md](docs/development.md) |
| A choice that is costly to undo | A new `docs/decisions/YYYY-MM-DD-name.md`, listed in the [index](docs/README.md) |
| Folders, commands or rules | This file |

## Code

| Path | Holds |
|---|---|
| `transcriber/core` | Settings, errors, the security middleware |
| `transcriber/services/jobs.py` | The queue, the single worker and what can be done to a job |
| `transcriber/services/pipeline.py` | The steps of one job: download, transcribe, save, translate |
| `transcriber/services/storage.py` | Job folders, safe writes, the storage lock and legacy transcripts |
| `transcriber/services/callbacks.py` | Tells other systems that a job ended |
| `transcriber/services/cleanup.py` | When a job or its media may be removed; no input or output |
| `transcriber/services/preferences.py` | Settings changed while the app runs, and which value wins |
| `transcriber/services/engine.py` | faster-whisper (default) and openai-whisper (extra) |
| `transcriber/services/translation.py` | Translation models, sentences and the times of the translated captions |
| `transcriber/services/media.py` | yt-dlp downloads and the private address guard |
| `transcriber/services/subtitles.py` | Text and subtitle export, reflow; no input or output |
| `transcriber/routers` | REST API, WebSocket and page shells |
| `examples` | What another system runs; the tests run it too |
| `packaging/windows.py` | Entry point of `Transcriber.exe` |
| `transcriber/static`, `transcriber/templates` | Plain ES modules, CSS and Jinja2; no build step |

```mermaid
flowchart LR
    browser[Browser] -->|REST and WebSocket| api[routers]
    scripts[Scripts] -->|REST| api
    api --> store[services/jobs]
    store --> callbacks[services/callbacks] --> other[(Other systems)]
    store --> worker[One worker thread]
    worker --> pipeline[services/pipeline]
    pipeline --> media[services/media] --> sites[(Video sites)]
    pipeline --> engine[services/engine] --> model[(Whisper model)]
    pipeline --> translation[services/translation] --> second[(Translation model)]
    api --> subtitles[services/subtitles]
    store --> storage[services/storage] --> disk[(STORAGE_DIR)]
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
- Work on a branch and follow [development.md](docs/development.md). Pushing `main` publishes a program to users: ask the maintainer first, every time.
- Commits, pull requests and releases carry only their author's name, with no line crediting a tool.
- Files are reached by job id, never by a path or name from the request.
- Every outgoing request for a user's link goes through the address guard in `media.py`. Callbacks go only to `WEBHOOK_HOSTS`, without redirects.
- The page loads nothing from other hosts: no CDN, remote font or telemetry.
- There are no users or roles, only an optional `API_KEY`. Keys and secrets come from the environment and never reach a log, a page or an answer. Do not listen on a public address by default.
- One job runs at a time, and slow work stays off the event loop.
- `storage/` is the user's data. Tests use a temporary folder.
- Screens work with a keyboard, at 360 px wide and in both themes. Color never carries meaning alone.
