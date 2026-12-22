# Transcription (1.0)

Requirements and contract for the 1.0 rewrite. The API section is the source of truth between the server and the interface.

## Problem

The review of the previous version, run against a live server, found:

| # | Severity | Finding | Evidence |
|---|---|---|---|
| 1 | Critical | On Windows `GET /download/{filename}` returned any readable file on the disk | `/download/D%3A%5C...%5Cpytest.ini` answered 200 with the file content |
| 2 | High | The result page showed only the first 200 characters | 4,000-character transcript, 203 on screen |
| 3 | High | A video link carrying `&list=` downloaded the whole playlist | yt-dlp `_yes_playlist` is true without `noplaylist` |
| 4 | High | No queue: every submission ran at once | 6 submissions, 6 simultaneous transcriptions |
| 5 | High | No LICENSE file although the README declared MIT | GitHub reports no license |
| 6 | Medium | Names in non-Latin scripts were erased | `会议记录.mp3` became `.mp3` |
| 7 | Medium | A missing download answered 500; an unknown task left the page on "Connecting..." forever | 500; no WebSocket message |
| 8 | Medium | Progress stopped at 20% until the end with the default engine | stages 10, 20, 100 |
| 9 | Medium | The library matched audio with text, but the audio was always deleted first | uploads folder empty after a job |
| 10 | Medium | The chosen file name never appeared in the upload form | DOM check after selecting a file |
| 11 | Medium | The interface needed two CDNs, so it broke offline | jsdelivr and cdn.tailwindcss.com |
| 12 | Medium | Docker instructions lost every transcript when the container stopped | `--rm` without a volume |
| 13 | Medium | Development server exposed on `0.0.0.0` with no origin check on delete | README commands, route code |

## Goals

Transcriber turns speech into text. Links, the editor and subtitles are features around that.

1. Anyone goes from a file or link to text they can read, copy and save.
2. The same transcript can be corrected and exported as subtitles, without a second tool.
3. One-command install, without PyTorch by default; on Windows, one program to open.
4. Everything on the page works offline, except importing links.

Non-goals: speaker labels, burned-in captions, user accounts, cloud engines.

## Domain

A **job** is one piece of media and its transcript. States:

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> downloading: link
    queued --> transcribing: file
    downloading --> transcribing
    transcribing --> completed
    downloading --> failed
    transcribing --> failed
    queued --> cancelled
    downloading --> cancelled
    transcribing --> cancelled
    failed --> queued: retry
    cancelled --> queued: retry
```

One worker runs one job at a time. After a restart, `queued` jobs continue and interrupted ones become `failed` with code `interrupted`.

Storage: `STORAGE_DIR/jobs/<id>/` holds `job.json`, `transcript.json`, `original.json` and `media.<ext>`. Writes are atomic (temporary file, then replace). Transcripts from older versions (`storage/transcriptions/*.txt`) show up as completed jobs with `timed: false`; the files are not moved.

## API contract (`/api/v1`)

```jsonc
// Job
{
  "id": "32 hex characters",
  "title": "会议记录",                  // original name, any script
  "source": {"type": "upload|url|legacy", "url": null},
  "status": "queued|downloading|transcribing|completed|failed|cancelled",
  "progress": 42,                      // 0-100, or null when unknown (model loading)
  "stage": "queued|downloading|loading_model|transcribing|done",
  "queue_position": 1,                 // 1-based, null unless queued
  "options": {"language": null, "model": "base", "task": "transcribe|translate"},
  "language": "en",                    // detected or chosen, null until known
  "duration": 60.3,                    // seconds or null
  "media": {"kind": "audio|video", "available": true},
  "timed": true,
  "segment_count": 12,
  "created_at": "2026-12-21T22:00:00Z",
  "finished_at": null,
  "error": null                        // {"code": "...", "message": "..."}
}
// Segment: seconds, 3 decimals; ids are strings unique inside the transcript
{"id": "s1", "start": 0.0, "end": 2.48, "text": "...", "words": [{"start": 0.0, "end": 0.4, "text": "The"}]}
// Transcript
{"revision": 3, "language": "en", "timed": true, "edited": true, "segments": []}
```

| Method and path | Body / query | Answer |
|---|---|---|
| `POST /jobs` | multipart `file` + `language`, `model`, `task` | 202 Job |
| `POST /jobs/url` | JSON `{url, language, model, task}` | 202 Job (the download happens inside the job) |
| `GET /jobs` | `q`, `status`, `limit` (50, max 200), `offset` | `{items, total}` newest first |
| `GET /jobs/{id}` | | Job |
| `PATCH /jobs/{id}` | `{title}` | Job |
| `POST /jobs/{id}/cancel`, `/retry` | | Job, 409 when the state does not allow it |
| `DELETE /jobs/{id}` | | 204; cancels first if running |
| `GET /jobs/{id}/transcript` | | Transcript |
| `PUT /jobs/{id}/transcript` | `{revision, segments}` | Transcript with the next revision; 409 `revision_conflict`; 422 invalid timing |
| `POST /jobs/{id}/transcript/reset` | | Transcript restored from the original |
| `POST /jobs/{id}/transcript/reflow` | `{segments, max_chars_per_line, max_lines, max_duration}` | `{segments}`, nothing saved |
| `GET /jobs/{id}/export` | `format=srt\|vtt\|txt\|json` | attachment; 409 `not_timed` for srt/vtt of an untimed job |
| `GET /jobs/{id}/media` | supports `Range` | the media file |
| `GET /system` | | `{version, device, device_name, engine, engines, models: [{id, label, size_mb, downloaded}], default_model, languages: [{code, name}], max_upload_mb, storage: {path, used_bytes, free_bytes}}`; `device` is null for a moment while the engine is first loaded |
| `WS /events` | | `{"type": "job", "job": Job}` or `{"type": "deleted", "id": "..."}` |

Errors always look like `{"error": {"code": "snake_case", "message": "one English sentence that says what to do"}}`.

`PUT` rules: `0 <= start < end`, starts in ascending order, overlap allowed (the editor warns), at most 20,000 segments. Times are rounded to 3 decimals before they are checked. `words` are kept while they spell the segment text, spaces aside; otherwise that segment loses them.

## Pages

| Path | Screen |
|---|---|
| `/` | New transcription (file or link, options) and the live queue |
| `/library` | All jobs: search, status filter, rename, delete, export |
| `/jobs/{id}` | Progress while running; the text when completed, with copy and export; failure with retry |
| `/jobs/{id}?view=editor` | Editor for corrections and subtitles; transcripts without times show the text instead |
| `/system` | Device, engine, models, storage, keyboard shortcuts, API link |
| errors | 404 and 500 pages in the same system |

`/history` redirects to `/library`. The server passes only `job_id` and `version` to templates; pages read data from the API.

## Text

The result opens as running text, the same as the `txt` export: lines joined into paragraphs, with a new one after 2 seconds of silence, or at the end of a sentence once a paragraph has 400 characters. Transcripts without times keep their lines.

## Editor

Player with the live caption over it, synchronized list, inline text editing, split at cursor, merge with next, insert, delete, start/end editing and nudging, set start/end from the playhead, shift all captions, find and replace, undo and redo, autosave with a visible state, restore original, reflow presets (YouTube 42 characters x 2 lines, Shorts/Reels 18 x 1), quality warnings: over 42 characters per line, over 2 lines, over 20 characters per second, under 0.7 s, over 7 s, overlap.

## Security

Bound to `127.0.0.1` by default. `ALLOWED_HOSTS` (default `localhost,127.0.0.1,[::1]`) rejects DNS rebinding; state-changing requests and WebSockets with a foreign `Origin` get 403. Files are addressed by job id only, never by path or name. Links: `http`/`https` only, hosts that resolve to private or loopback addresses are refused, single video only. Upload limit `MAX_UPLOAD_MB` (4096), enforced while streaming. The decoder accepts media formats only, so a playlist named as a video cannot make it open other files. There is no login: exposing the app needs a reverse proxy with authentication.

## Acceptance

Tests cover each finding above, the job state machine, cancel, restart recovery, subtitle formats (including hours over 99, empty text, `-->` inside text, RTL and CJK), and origin/host rejection. A real transcription and an edit-to-export pass run in a browser before release.

## Distribution

| Channel | Built by | When |
|---|---|---|
| `Transcriber.exe` in the `latest-build` pre-release | `.github/workflows/test.yml` | every commit on `main` that passes all tests |
| `Transcriber.exe` in a numbered release, and the container image | `.github/workflows/release.yml` | every `v*` tag |
| Python package from the repository | pip, pipx or uv, with Python 3.12 to 3.14 | on demand |

The workflow opens the finished program and transcribes a sound with it before anything is published. Other branches and pull requests build and test it too, without publishing. See the [decision](../decisions/2026-12-22-windows-program.md).

## Rollback

The older `storage/transcriptions` files are never changed, so going back to the previous commit keeps them readable.
