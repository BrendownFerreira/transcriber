# Changelog

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project
uses [Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-12-21

### Breaking changes

- The Python package is now `transcriber` (was `app`), installed with `pip install .` and
  started with the `transcriber` command. `install.py` and `requirements.txt` are gone.
- faster-whisper is the only engine installed by default. For openai-whisper, install the
  `openai` extra and set `ENGINE=openai`. There is no silent fallback between engines.
- NVIDIA users install the `gpu` extra for the CUDA libraries that PyTorch used to provide.
  `TRANSCRIPTION_DEVICE=cuda` now fails with a message instead of falling back to the CPU.
- Routes changed: the form routes `/transcribe/*`, `/library/delete`, `/download/{filename}`
  and `/ws/progress/{task_id}` were replaced by the REST API under `/api/v1` and the WebSocket
  `/api/v1/events`. `/history` redirects to `/library`.
- `STORAGE_UPLOADS`, `STORAGE_TRANSCRIPTIONS`, `TEMPLATES_DIR`, `STATIC_DIR` and `DEBUG` were
  replaced by `STORAGE_DIR`. `WHISPER_MODEL` and `TRANSCRIPTION_DEVICE` still work.
- The server listens on `127.0.0.1` and answers only the host names in `ALLOWED_HOSTS`.
- Links from sites without a dedicated yt-dlp extractor, including direct file URLs, are no
  longer downloaded. Upload the file instead.
- Python 3.12, 3.13 or 3.14 is required. Python 3.10 is past its end of life and no longer gets new yt-dlp versions.
- Linux and Windows are the supported systems. macOS is not tested.

### Added

- The whole transcript opens as text in paragraphs, with copy and export to TXT, SRT, VTT and JSON.
- An editor to correct the text while listening, and to adjust lines and times for subtitles.
- A job queue with cancel and retry. A job interrupted by a restart starts again by itself, once.
- Choice of language and model per job.
- Translation of the text to other languages, with the original kept: English to Portuguese with OPUS-MT, other pairs with
  MADLAD-400. Each version is corrected and exported on its own. A model downloads the first time it is used.
- Media is kept after transcription, so it can be played while editing.
- Optional cleanup of media and jobs by age, off by default, on the System page and in the API. A job can be kept, or bring its own rule.
- Default model changed on the System page, and downloaded models removed there.
- The model leaves memory after 10 minutes without jobs. Set `MODEL_IDLE_MINUTES=0` to keep it loaded.
- Use from other systems: a signed callback when a job ends, `Idempotency-Key` to send again without a duplicate, an
  optional `API_KEY`, a limit for the queue, and subtitles ready for YouTube or Shorts in one call. See `docs/features/service.md`.
- `Transcriber.exe` for Windows, which needs no Python. It is rebuilt on every commit to `main` that passes the tests.
- Docker Compose files, including one for NVIDIA GPUs, and a workflow that publishes a container image for each version tag.
- `LICENSE` file (MIT).

### Fixed

- Any file on disk could be downloaded on Windows.
- Only the first 200 characters of a transcript were shown.
- A video link with `&list=` downloaded the whole playlist.
- Every submission ran at the same time.
- File names in non-Latin scripts were erased.
- Progress stayed at 20% until the end, and unknown tasks waited forever.
- Transcripts from earlier versions stay listed in a source checkout, and their files are left untouched. In other
  installations, point `STORAGE_DIR` at the old `storage` folder to see them.

[1.0.0]: https://github.com/BrendownFerreira/transcriber/releases/tag/v1.0.0
