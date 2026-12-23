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
3. The transcript can be translated to other languages, and the original stays.
4. One-command install, without PyTorch by default; on Windows, one program to open.
5. Everything on the page works offline, except importing links and the first use of a model.

Non-goals: speaker labels, burned-in captions, user accounts, cloud engines.

Used by another program: [Transcriber as a service](service.md).

## Domain

A **job** is one piece of media and its transcript. States:

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> downloading: link
    queued --> transcribing: file
    downloading --> transcribing
    transcribing --> completed
    transcribing --> translating: target_language
    completed --> translating: asked later
    translating --> completed: done, failed or cancelled
    downloading --> failed
    transcribing --> failed
    queued --> cancelled
    downloading --> cancelled
    transcribing --> cancelled
    downloading --> queued: first restart
    transcribing --> queued: first restart
    failed --> queued: retry
    cancelled --> queued: retry
```

One worker runs one job at a time. After a restart, `queued` jobs continue and an interrupted one goes back to the queue, once. If it is interrupted again, it becomes `failed` with code `interrupted`. An interrupted translation goes on without transcribing again; the second time, only the translation fails.

Storage: `STORAGE_DIR/jobs/<id>/` holds `job.json`, `transcript.json`, `original.json` and `media.<ext>`, and for each translation `transcript.<language>.json` and `original.<language>.json`. Writes are atomic (temporary file, then replace). Transcripts from older versions (`storage/transcriptions/*.txt`) show up as completed jobs with `timed: false`; the files are not moved.

## API contract (`/api/v1`)

```jsonc
// Job
{
  "id": "32 hex characters",
  "title": "会议记录",                  // original name, any script
  "source": {"type": "upload|url|legacy", "url": null},
  "status": "queued|downloading|transcribing|translating|completed|failed|cancelled",
  "progress": 42,                      // 0-100, or null when unknown (model loading)
  "stage": "queued|downloading|loading_model|transcribing|translating|done",
  "queue_position": 1,                 // 1-based, null unless it waits
  "options": {"language": null, "model": "base", "task": "transcribe|translate", "target_language": null},
  "language": "en",                    // detected or chosen, null until known
  "duration": 60.3,                    // seconds or null
  "media": {"kind": "audio|video", "available": true},
  "timed": true,
  "segment_count": 12,
  "translations": {                    // by language, {} when there is none
    "pt": {"status": "pending|completed|failed|cancelled", "ready": true, "stale": false, "edited": false,
           "model": "opus-mt-en-pt", "error": null}
  },
  "callback": null,                    // {"status": "waiting|pending|delivered|failed", "attempts": 0}
  "keep": false,                       // true: no cleanup rule removes it
  "media_expires_at": null,            // when a rule removes the media, null if none does
  "expires_at": null,                  // same, for the whole job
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
| `POST /jobs` | multipart `file` + `language`, `model`, `task`, `target_language`, `media_days`, `job_days`, `callback_url`; header `Idempotency-Key` | 202 Job |
| `POST /jobs/url` | JSON `{url, language, model, task, target_language, media_days, job_days, callback_url}`; header `Idempotency-Key` | 202 Job (the download happens inside the job) |
| `GET /jobs` | `q`, `status`, `limit` (50, max 200), `offset` | `{items, total}` newest first |
| `GET /jobs/{id}` | | Job |
| `PATCH /jobs/{id}` | `{title, keep}`, at least one | Job |
| `POST /jobs/{id}/cancel`, `/retry` | | Job, 409 when the state does not allow it |
| `POST /jobs/{id}/translations` | `{language, replace_edited}` | 202 Job; 409 `invalid_state` unless completed, `translation_edited` when corrections would be lost, `not_timed` for text of an older version |
| `DELETE /jobs/{id}` | | 204; cancels first if running |
| `GET /jobs/{id}/transcript` | `language` | Transcript; 404 `not_translated`, 409 `not_ready` |
| `PUT /jobs/{id}/transcript` | `{revision, segments}`; `language` | Transcript with the next revision; 409 `revision_conflict`; 422 invalid timing |
| `POST /jobs/{id}/transcript/reset` | `language` | Transcript as the transcription or the translation made it |
| `POST /jobs/{id}/transcript/reflow` | `{segments, max_chars_per_line, max_lines, max_duration}` | `{segments}`, nothing saved |
| `GET /jobs/{id}/export` | `format=srt\|vtt\|txt\|json`; `preset=youtube\|shorts` for srt and vtt, which breaks the lines and saves nothing; `language` | attachment; 409 `not_timed` for srt/vtt of an untimed job |
| `GET /jobs/{id}/media` | supports `Range` | the media file |
| `GET /system` | | `{version, device, device_name, engine, engines, models: [{id, label, size_mb, downloaded}], default_model, languages: [{code, name}], max_upload_mb, translation: {models, languages}, queue: {waiting, running, limit}, key_required, storage: {path, used_bytes, free_bytes}}`; `device` is null for a moment while the engine is first loaded |
| `GET /settings` | | `{values: {default_model, media_days, job_days, model_idle_minutes}, locked: [names set by the environment]}` |
| `PATCH /settings` | any of those values | the same as `GET`; 409 `setting_locked` |
| `POST /cleanup` | `{media_days, job_days, dry_run}`, ages in days, `dry_run` is true unless sent | `{jobs, media, bytes, dry_run}` |
| `DELETE /models/{id}` | | 204; 404 when it is not downloaded, 409 `model_in_use` while a job needs it |
| `POST /session` | `{key}` | 204 with the cookie for the pages; 401 `wrong_key` |
| `DELETE /session` | | 204, and the cookie is gone |
| `WS /events` | | `{"type": "job", "job": Job}` or `{"type": "deleted", "id": "..."}` |

Errors always look like `{"error": {"code": "snake_case", "message": "one English sentence that says what to do"}}`.

`PUT` rules: `0 <= start < end`, starts in ascending order, overlap allowed (the editor warns), at most 20,000 segments. Times are rounded to 3 decimals before they are checked. `words` are kept while they spell the segment text, spaces aside; otherwise that segment loses them.

## Translation

`target_language` with a new job, or `POST /jobs/{id}/translations` for a finished one. Neither listens to the media again.

- `language` in the transcript and export routes picks a version. Without it, or with the language of the transcript, the answer is the original. Each version has its own corrections and revisions.
- When the speech is already in `target_language`, nothing is translated and `translations` stays `{}`.
- `ready` says there is text to read. It stays true while a translation is made again, and the older text is served until the new one is done; it cannot be corrected meanwhile.
- `stale` says the original changed after the translation. A version without translations does not mark it.
- A failed or cancelled translation does not change the job, which is `completed`. The reason of a failure is in `translations.<language>.error`.
- `task: translate` is Whisper's own translation to English. It replaces the original, which counts as English from then on.
- One model is in memory at a time: the transcription model leaves before the translation model loads. Which model does which pair, and why, is in the [decision](../decisions/2026-12-23-translation-models.md).

## Cleanup

By default nothing is removed. Two rules can change that, in the System page, in `PATCH /settings` or by environment variable. A value from the environment wins and shows as locked; then comes what was saved in `STORAGE_DIR/settings.json`, then the default. See the [decision](../decisions/2026-12-23-cleanup-rules.md).

| Rule | Values | Removes |
|---|---|---|
| `media_days` | `forever`, `0` (when the job finishes) or 1 to 3650 | the media; the text stays |
| `job_days` | `forever` or 1 to 3650 | the whole job, with the text |

- Days count from the end of the job, or from the moment the rule changed if that is later. Turning a rule on removes nothing at once, and `0` applies only to jobs that finish afterwards.
- `media_days` and `job_days` sent with a job replace the rules for that job. Both choices of the first page promise that something stays, so they also send `job_days: forever`.
- A job with `keep` is never removed by a rule. A corrected transcript or translation is not either, but its media follows the media rule.
- With `media_days` at `0`, a failed or cancelled job keeps its media for 24 hours, so it can be retried.
- A job whose [callback](service.md#callbacks) is still pending stays, but its media follows the media rule.
- The age of a job counts from the end of its last translation, good or bad, if that is later. The age of its media does not.
- Waiting and running jobs, and transcripts from older versions, are never touched.
- When a date or a rule in a file makes no sense, nothing is removed by it: a job without a valid end or with an invalid rule of its own stays, and a rule without a valid start counts from now. A job whose `id` is not the name of its folder is skipped and left on disk.
- `POST /cleanup` is a one-time order: it uses the ages in the request instead of the rules, with the same protections, including the 24 hours. Call it first without `dry_run` to see what would go.

Rules run at start, after each job and every minute. A file in use on Windows waits for the next pass, and its job stays listed. The lock is taken for one job at a time, so a long cleanup does not stop the others. The model leaves memory after `model_idle_minutes` without jobs (10; `0` keeps it loaded).

## Pages

| Path | Screen |
|---|---|
| `/` | New transcription (file or link, options, what to do with the media) and the live queue |
| `/library` | All jobs: search, status filter, rename, keep, delete, export, removal dates |
| `/jobs/{id}` | Progress while running; the text when completed, with copy, export, translate and a link for each language; failure with retry. `?language=` picks the version |
| `/jobs/{id}?view=editor` | Editor for corrections and subtitles; transcripts without times show the text instead |
| `/system` | Device, engine, models and their removal, storage, cleanup rules, clean now with a preview, keyboard shortcuts, API link |
| `/key` | Asks for the API key, when the server has one |
| `/docs` | Examples and the list of routes |
| errors | 404 and 500 pages in the same system |

`/history` redirects to `/library`. The server passes only `job_id` and `version` to templates; pages read data from the API.

## Text

The result opens as running text, the same as the `txt` export: lines joined into paragraphs, with a new one after 2 seconds of silence, or at the end of a sentence once a paragraph has 400 characters. Transcripts without times keep their lines.

## Editor

Player with the live caption over it, synchronized list, inline text editing, split at cursor, merge with next, insert, delete, start/end editing and nudging, set start/end from the playhead, shift all captions, find and replace, undo and redo, autosave with a visible state, restore original, reflow presets (YouTube 42 characters x 2 lines, Shorts/Reels 18 x 1), quality warnings: over 42 characters per line, over 2 lines, over 20 characters per second, under 0.7 s, over 7 s, overlap.

## Security

Bound to `127.0.0.1` by default. `ALLOWED_HOSTS` (default `localhost,127.0.0.1,[::1]`) rejects DNS rebinding; state-changing requests and WebSockets with a foreign `Origin` get 403. Files are addressed by job id only, never by path or name. Callbacks go only to `WEBHOOK_HOSTS`. Links: `http`/`https` only, hosts that resolve to private or loopback addresses are refused, single video only. Upload limit `MAX_UPLOAD_MB` (4096), enforced while streaming. The decoder accepts media formats only, so a playlist named as a video cannot make it open other files. With `API_KEY`, the whole API asks for a key; there are no users or roles. See [the service page](service.md#the-key). Without it, exposing the app needs a reverse proxy with authentication.

## Acceptance

Tests cover each finding above, the job state machine, translations, cancel, restart recovery, subtitle formats (including hours over 99, empty text, `-->` inside text, RTL and CJK), and origin/host rejection. A real transcription and an edit-to-export pass run in a browser before release.

## Distribution

| Channel | Built by | When |
|---|---|---|
| `Transcriber.exe` in the `latest-build` pre-release | `.github/workflows/test.yml` | every commit on `main` that passes all tests |
| `Transcriber.exe` in a numbered release, and the container image | `.github/workflows/release.yml` | every `v*` tag |
| Python package from the repository | pip, pipx or uv, with Python 3.12 to 3.14 | on demand |

The workflow opens the finished program and transcribes a sound with it before anything is published. Other branches and pull requests build and test it too, without publishing. See the [decision](../decisions/2026-12-22-windows-program.md).

## Rollback

The older `storage/transcriptions` files are never changed, so going back to the previous commit keeps them readable. That version also opens the jobs of this one, but it ignores `settings.json`, `keep` and the translations: nothing is removed by it.
