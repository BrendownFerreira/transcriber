# Transcriber as a service

Another program sends media, is told when the text is ready, and takes it. The page and the API run together: everything the page does goes through the same API. The routes and fields are in the [API contract](transcription.md#api-contract-apiv1); this page is about using them from another system. The reasons are in the [decision](../decisions/2026-12-23-service-access.md).

## The whole path

```mermaid
sequenceDiagram
    participant App as Your system
    participant T as Transcriber
    App->>T: POST /jobs (file, callback_url, Idempotency-Key)
    T-->>App: 202, the job and its id
    Note over T: queue, transcription
    T->>App: POST callback_url (signed)
    App-->>T: 204
    App->>T: GET /jobs/{id}/export?format=srt&preset=youtube
    T-->>App: the file
```

[`examples/send_and_receive.py`](../../examples/send_and_receive.py) does all of it with the Python standard library.

## Settings

All of them come from the environment only. Nobody changes them from the page.

| Variable | Default | Use |
|---|---|---|
| `API_KEY` | none | With it, the whole API asks for `Authorization: Bearer <key>`. 16 characters or more |
| `WEBHOOK_HOSTS` | none | Hosts that may be called back, comma separated: `my-app` for any port, or `my-app:9000`. Empty turns callbacks off |
| `WEBHOOK_SECRET` | none | Signs the callbacks. Required with `WEBHOOK_HOSTS`, 16 characters or more |
| `MAX_QUEUE` | `0` | Jobs that may wait, counting retries. `0` is no limit |

`ALLOWED_HOSTS` must have the name your system uses to reach Transcriber. Between two containers:

```yaml
services:
  transcriber:
    build: .
    environment:
      ALLOWED_HOSTS: localhost,127.0.0.1,transcriber
      API_KEY: ${API_KEY}
      WEBHOOK_HOSTS: my-app
      WEBHOOK_SECRET: ${WEBHOOK_SECRET}
      KEEP_MEDIA_DAYS: "0"
      KEEP_JOB_DAYS: "30"
  my-app:
    image: my-app
    environment:
      TRANSCRIBER_API: http://transcriber:8000/api/v1
```

`python -c "import secrets; print(secrets.token_urlsafe(32))"` makes a good key or secret. Without TLS, the key and the media cross the network in the open: stay on a private network, or put a reverse proxy with HTTPS in front.

## The key

- `/health` and the pages stay open; the pages hold no data. Without the key they lead to `/key`, which trades it once for a cookie that scripts cannot read. "Forget the key" on the System page removes it.
- There is one key and no roles: who has it can do everything, also delete jobs.
- A new `API_KEY` ends every cookie.
- A wrong key is refused at once. In the middle of a large upload the connection may close before the answer is read, so ask `GET /system` first, as the example does.
- Behind an HTTPS proxy on another address, set `FORWARDED_ALLOW_IPS` to it, or the cookie is not marked `Secure`.

## Callbacks

Send `callback_url` with the file or the link. When the job is completed, fails or is cancelled:

```jsonc
// POST callback_url
{"id": "<delivery id>", "event": "job.completed|job.failed|job.cancelled", "job": { /* Job */ }}
```

| Header | Value |
|---|---|
| `X-Transcriber-Delivery` | The same id as in the body |
| `X-Transcriber-Timestamp` | Seconds since 1970, when this attempt was sent |
| `X-Transcriber-Signature` | `sha256=` and the HMAC-SHA256, in hexadecimal, of `<delivery>.<timestamp>.<body>` with `WEBHOOK_SECRET` |

- Check the signature over the raw body, and refuse old timestamps.
- Answer 2xx within 10 seconds, headers included, and work afterwards. Anything else counts as a failure, redirects too.
- There are 5 attempts: at once, then after 10 seconds, 1 minute, 5 minutes and 30 minutes. They go on after a restart.
- The same callback may arrive twice. Its `id` repeats, so drop the second one. A job that is retried makes a new callback with a new `id`.
- `job.callback` shows `waiting`, `pending`, `delivered` or `failed`. The address is not shown.
- The age rules do not remove a job while its callback is pending, and count its age from the delivery if that is later. Deleting the job by hand drops the callback.

If callbacks do not suit you, ask `GET /jobs/{id}` every few seconds, or open the WebSocket.

## Text in another language

Send `target_language` with the file, and ask for that version when the callback comes: `GET /jobs/{id}/export?format=srt&preset=youtube&language=pt`. The callback waits for the translation. A failed translation still ends in `job.completed`, because the original text is there, so check `job.translations.pt.ready`. When the speech was already in that language, `translations` is empty and `language=pt` gives the original.

A job that is translated later, with `POST /jobs/{id}/translations`, makes a new callback. See [Translation](transcription.md#translation).

## Sending again without a duplicate

When a connection drops, you cannot know whether the file arrived. Send an `Idempotency-Key` header, 1 to 200 characters that name this work, such as your own record id. The same key returns the job that exists, with whatever was sent the first time. It lasts as long as the job.

## Answers to expect

| Status | Code | What to do |
|---|---|---|
| 401 | `key_required` | Send the key |
| 409 | `still_arriving` | The first upload with this key has not ended; wait and send again |
| 422 | `callback_not_allowed` | Add the host to `WEBHOOK_HOSTS` |
| 429 | `queue_full` | Wait what `Retry-After` says |
| 507 | `storage_full` | Free the disk; [cleanup rules](transcription.md#cleanup) avoid it |

One job runs at a time, so a long file holds the others. `GET /system` has `queue` with `waiting`, `running` and `limit`. If the app stops during a job, the job starts again by itself once; the second time it fails with `interrupted`.
