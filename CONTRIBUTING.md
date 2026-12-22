# Contributing

Bug reports and pull requests are welcome.

## Set up

```bash
git clone https://github.com/BrendownFerreira/transcriber
cd transcriber
python -m venv .venv
. .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
transcriber
```

## Before a pull request

```bash
ruff check . && ruff format --check .
pytest
node --test tests/js/*.test.mjs     # Node 22 or newer
```

- Tests use a fake engine and a fake downloader: they need no model and no network.
- A bug fix comes with a test that fails without it.
- The server and the interface meet at the API described in
  [docs/features/transcription.md](docs/features/transcription.md). Change that file in the
  same pull request as the API.
- Add user-visible changes to `CHANGELOG.md`.

## After that

Open the pull request against `main`. The tests run on Windows, Linux and macOS, and a maintainer merges it.
The whole path, including releases, is in [docs/development.md](docs/development.md).
