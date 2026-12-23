# Security

## Reporting a problem

Please do not open a public issue. Use **Security > Report a vulnerability** on the GitHub
repository, with the version, the steps to reproduce and what an attacker gains. You should get
an answer within a week. Fixes go into the latest release only.

## What the app protects, and what it does not

- It listens on `127.0.0.1` and accepts only the host names in `ALLOWED_HOSTS`.
- State-changing requests and WebSockets from another origin are refused.
- Link import accepts public `http`/`https` addresses on supported video sites.
- There are **no users or roles**. Without `API_KEY`, whoever reaches the app can use all of it. With it, the whole API
  asks for the key, and who has it can do everything. The key does not encrypt the connection: outside a private
  network, add a reverse proxy with HTTPS that keeps the original `Host` header, listed in `ALLOWED_HOSTS`.
- Callbacks go only to the hosts in `WEBHOOK_HOSTS`, signed, without following redirects.
