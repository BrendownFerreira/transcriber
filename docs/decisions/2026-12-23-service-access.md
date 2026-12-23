# Optional key, and callbacks only to listed hosts

**Status:** accepted, 2026-12-23

## Context

Other systems use the API on the same machine or on a private network. Until now there was no way to protect it without a proxy, and a system had to keep asking whether a job had ended. A callback address usually points to the internal network, which the guard for links refuses on purpose.

## Decision

- **One optional key, `API_KEY`.** Without it nothing changes. With it, every route and the WebSocket ask for it, and the pages trade it for a cookie. The cookie is `HttpOnly`, `SameSite=Strict` and holds a value derived from the key, so there are no sessions to store and a new key ends the old cookies.
- **Callbacks go only to `WEBHOOK_HOSTS`.** The list replaces the address guard for this one case, because the operator wrote it. It is checked when the job is sent and again before each attempt. Redirects and proxies are not followed, or they would leave the list.
- **Callbacks are signed**, and `WEBHOOK_HOSTS` without `WEBHOOK_SECRET` stops the start. An unsigned callback would teach receivers to trust anyone.
- **The pending callback lives in `job.json`**, saved in the same write as the end of the job, so neither can exist without the other.
- **A job interrupted once goes back to the queue by itself.** Before, it failed and waited for someone.

## Alternatives

- Users and roles: a local tool has one owner; a proxy with login remains possible.
- `callback_url` to any public address: it would let whoever sends a job make the server call others, and would not reach the internal systems that need it.
- Redis or another queue: one more program to install for one worker.

## Consequences

- This replaces "there is no login or roles" as a rule of the project: there is still no user, but there may be a key.
- Delivery is at least once. The receiver has to drop repeated ids.
- One thread delivers, so a host that hangs delays the others by up to 10 seconds per attempt.
- The callback address and the idempotency key are written in `job.json`, in the storage folder. A token inside the address is as safe as that folder.
- Closing the app during a job counts as an interruption, the same as a crash.
- Going back to an older version keeps the jobs; pending callbacks are not sent by it, and the key is not asked for.
