<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-lockup-dark.svg">
  <img src="docs/assets/logo-lockup-light.svg" width="377" alt="Transcriber">
</picture>

Turn a file or YouTube link into subtitles with local Whisper transcription, edit them alongside the video, and export SRT or VTT.

[![Tests](https://github.com/BrendownFerreira/transcriber/actions/workflows/test.yml/badge.svg)](https://github.com/BrendownFerreira/transcriber/actions/workflows/test.yml)
[![MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)
[![Stars](https://img.shields.io/github/stars/BrendownFerreira/transcriber)](https://github.com/BrendownFerreira/transcriber/stargazers)

[Português do Brasil](README.pt-BR.md)

![A misheard word is replaced, the captions are reflowed until every check is green, and an SRT is exported](docs/assets/demo.gif)

## Quick start

**Windows, nothing to install:** download [Transcriber.exe](https://github.com/BrendownFerreira/transcriber/releases/download/latest-build/Transcriber.exe) and open it.
It is not signed yet, so Windows may warn you: choose **More info**, then **Run anyway**. Keep its window open while you work; close it to stop.

**Any system,** with Python 3.10+, Git and [uv](https://docs.astral.sh/uv/) installed:

```sh
uvx --from git+https://github.com/BrendownFerreira/transcriber transcriber
```

Either way, your browser opens at `http://127.0.0.1:8000`. Choose a short recording.
The first run downloads the selected model (141 MB for `base`).
When the job finishes, play the recording, correct a caption and export **SRT**.

## What you can do

- Queue audio, video or supported links. Pick a language and model or translate speech into English.
- Split a caption at the cursor, merge it with the next one or set its end to the playback position.
- Check overlaps and reading speed. Rewrap captions for YouTube (42 characters × 2 lines) or Shorts/Reels (18 × 1).
- Replace a misspelled name throughout. Edits save automatically, and you can restore the original.
- Export SRT or VTT for video, TXT for a document or JSON for further processing.

![File and link inputs, language and model options, and the live queue](docs/assets/screenshots/new.png)

![Dark editor with the current caption over the video, cyan marks on lines that are too long, and a ribbon of colored captions along the bottom](docs/assets/screenshots/editor-dark.png)

![Library with a search field, status filter and export actions for saved jobs](docs/assets/screenshots/library.png)

<img src="docs/assets/screenshots/mobile.png" width="280" alt="Editor on a phone, with the player, the caption ribbon and the list">

## Install options

For source and Docker, clone [the repository](https://github.com/BrendownFerreira/transcriber) and open its directory first.
The default engine needs neither a separate FFmpeg installation nor PyTorch.

| Method | Command | Start |
| --- | --- | --- |
| Windows program | [Transcriber.exe](https://github.com/BrendownFerreira/transcriber/releases/download/latest-build/Transcriber.exe) | Open it |
| pipx | `pipx install git+https://github.com/BrendownFerreira/transcriber` | `transcriber` |
| pipx + NVIDIA | `pipx install "transcriber[gpu] @ git+https://github.com/BrendownFerreira/transcriber"` | `transcriber` |
| Source (virtual environment) | `pip install -e ".[dev]"` | `transcriber` |
| Docker | `docker compose up -d` | [localhost:8000](http://localhost:8000) |
| Docker + NVIDIA | `docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --build` | [localhost:8000](http://localhost:8000) |

The Windows program is rebuilt on every change to `main`, runs on the CPU and brings Deno for YouTube links.
Allow about 2 GB for NVIDIA libraries. Docker with a GPU also needs the NVIDIA Container Toolkit. Compose builds locally and keeps data and models in separate volumes.
There is no PyPI release or published container image yet.

**Upgrading?** The `app` package, `install.py` and old routes are gone. See the [changelog](CHANGELOG.md).

### Files, updates and removal

| | |
| --- | --- |
| Your media and captions | `.transcriber` in your user folder, or `storage/` in a source checkout. The **System** page shows the exact place. |
| Whisper models | `.cache/huggingface` in your user folder. Other AI tools can share it. |
| Update | Download the program again, run `pipx install --force git+https://github.com/BrendownFerreira/transcriber`, or `git pull` and `docker compose up -d --build` |
| Remove | Delete the program or run `pipx uninstall transcriber`, then delete the folders above if you no longer want what is in them |

## How it works

1. The local server queues your file or downloads a single video with yt-dlp when its turn comes.
2. One worker runs faster-whisper on your CPU or GPU and saves the media and timed transcript together.
3. The editor follows playback and exports the saved corrections with their timings.

## API

Upload an English recording named `clip.mp4` from the current directory.

```sh
api=http://localhost:8000/api/v1
curl -F 'file=@clip.mp4' -F 'language=en' -F 'model=base' -F 'task=transcribe' "$api/jobs"
```

The server returns HTTP 202 and a job. Paste its 32-character `id` between the quotes and repeat the GET to check progress.

```sh
id='0123456789abcdef0123456789abcdef'
curl "$api/jobs/$id"
```

Once `status` is `completed`, download the subtitles.

```sh
curl --fail "$api/jobs/$id/export?format=srt" -o clip.srt
```

See the [API contract](docs/features/subtitle-studio.md) for URL imports, transcript revisions and WebSocket events.

## Configuration

Optionally copy [`.env.example`](.env.example) to `.env` in the directory where you start the app. Docker does not read that file: set the variables under `environment:` in `docker-compose.yml`.

| Variable | Default | Options or purpose |
| --- | --- | --- |
| `STORAGE_DIR` | `storage` in a source checkout, otherwise `~/.transcriber` | Media and transcripts |
| `WHISPER_MODEL` | `base` | `tiny`, `base`, `small`, `medium`, `large-v3`, `large-v3-turbo` |
| `TRANSCRIPTION_DEVICE` | `auto` | `auto`, `cuda`, `cpu` |
| `ENGINE` | `faster-whisper` | For openai-whisper, install the `openai` extra and set `ENGINE=openai` |
| `MAX_UPLOAD_MB` | `4096` | Upload limit in MB |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1,[::1]` | Comma-separated host names |

## FAQ

### How do I get subtitles from a YouTube video?

Paste the video link, start transcription and review the captions before exporting SRT. Only the selected video is imported, even with a playlist in the URL.

### Why won't my video link import?

YouTube and some other sites require Deno or Node for yt-dlp. The Windows program and Docker include Deno. For direct file URLs or sites without a dedicated extractor, upload the file instead.

### Can I transcribe audio offline?

Yes, once the chosen model is downloaded. Local files stay on your machine. The interface has no telemetry, remote fonts or CDN dependencies. Links need internet access.

### Can I run Whisper without a GPU?

Yes. Without a usable NVIDIA GPU the CPU is used automatically. Forcing `cuda` reports an error if CUDA is unavailable.

### How do I fix subtitles that appear too late?

Shift all captions earlier for a constant delay. For one line, pause at the first word and set the start from the playhead.

### Why can't I export an old transcript as SRT?

Older TXT files remain in the library without timestamps. Transcribe the media again to get timed SRT or VTT captions.

## Limits

- No speaker labels or burned-in captions. Export a separate subtitle file.
- No login. Keep the server on `127.0.0.1` unless you put it behind a reverse proxy with authentication, and add its public host name to `ALLOWED_HOSTS`.
- You are responsible for having the right to use linked media.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for setup and checks. Include a regression test with bug fixes.

## License

[MIT](LICENSE)
