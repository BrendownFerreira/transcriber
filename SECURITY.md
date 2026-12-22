# Security

## Reporting a problem

Please do not open a public issue. Use **Security > Report a vulnerability** on the GitHub
repository, with the version, the steps to reproduce and what an attacker gains. You should get
an answer within a week. Fixes go into the latest release only.

## What the app protects, and what it does not

- It listens on `127.0.0.1` and accepts only the host names in `ALLOWED_HOSTS`.
- State-changing requests and WebSockets from another origin are refused.
- Link import accepts public `http`/`https` addresses on supported video sites.
- There is **no login**. To reach it from other machines, put it behind a reverse proxy that
  authenticates users, keeps the original `Host` header, and is listed in `ALLOWED_HOSTS`.
