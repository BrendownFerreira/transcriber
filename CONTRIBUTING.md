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
  [docs/features/subtitle-studio.md](docs/features/subtitle-studio.md). Change that file in the
  same pull request as the API.
- Add user-visible changes to `CHANGELOG.md`.

## Releasing

Set `__version__` in `transcriber/__init__.py`, date the changelog entry, then push a `vX.Y.Z` tag.
The tag publishes the container image and a release with `Transcriber.exe`. Every commit on `main` also
replaces the program in the `latest-build` pre-release.
