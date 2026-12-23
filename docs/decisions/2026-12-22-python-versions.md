# Python 3.12 to 3.14

**Status:** accepted, 2026-12-22. The systems tested changed in [Linux and Windows](2026-12-23-linux-and-windows.md).

## Context

The project started on Python 3.10 because one of its libraries accepted nothing newer. That limit is gone, and Python 3.10 reached its end of life in October 2026. yt-dlp now needs 3.11, so an install on 3.10 stays on the version of 2026-10-21 and misses later fixes for video sites. NumPy already needs 3.12.

## Decision

Support 3.12 to 3.14 and test both ends on Windows, Linux and macOS. The container and `Transcriber.exe` use 3.14.

## Alternatives

- Start at 3.11: it works, but gets older NumPy versions, and its support ends a year earlier, in October 2027.
- Only 3.14: less to test, but shuts out systems that ship 3.12 or 3.13.
- No upper limit: on 3.15 the install fails with a long list of conflicts, because onnxruntime, which faster-whisper needs, has no build for it.

## Consequences

- Users on 3.10 or 3.11 need a newer Python, or `Transcriber.exe`.
- When onnxruntime supports 3.15, raise the limit in `pyproject.toml`, the test matrix and both READMEs together.
- Python 3.12 gets security fixes until October 2028.
