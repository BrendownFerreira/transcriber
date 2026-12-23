<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-lockup-dark.svg">
  <img src="docs/assets/logo-lockup-light.svg" width="377" alt="Transcriber">
</picture>

Turn audio, video and YouTube links into text with Whisper, on your own computer. Read it, copy it, correct it while you listen, and export subtitles when you need them.

[![Tests](https://github.com/BrendownFerreira/transcriber/actions/workflows/test.yml/badge.svg)](https://github.com/BrendownFerreira/transcriber/actions/workflows/test.yml)
[![MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.12 to 3.14](https://img.shields.io/badge/python-3.12%20to%203.14-blue.svg)
[![Stars](https://img.shields.io/github/stars/BrendownFerreira/transcriber)](https://github.com/BrendownFerreira/transcriber/stargazers)

[Português do Brasil](README.pt-BR.md)

![A recording is added, its progress reaches the end, the text opens and is copied, and the export menu offers TXT, SRT, VTT and JSON](docs/assets/demo.gif)

## Quick start

**Windows, nothing to install:** download [Transcriber.exe](https://github.com/BrendownFerreira/transcriber/releases/download/latest-build/Transcriber.exe) and open it.
It is not signed yet, so Windows may warn you: choose **More info**, then **Run anyway**. Keep its window open while you work; close it to stop.

**Any system,** with Python 3.12 to 3.14, Git and [uv](https://docs.astral.sh/uv/) installed:

```sh
uvx --from git+https://github.com/BrendownFerreira/transcriber transcriber
```

Either way, your browser opens at `http://127.0.0.1:8000`. Choose a short recording.
The first run downloads the selected model (141 MB for `base`).
When the job finishes, its text opens, ready to copy or save as TXT.

## What you can do

- **Transcribe files:** interviews, classes, meetings, podcasts and videos. Add several and they run one after another.
- **Transcribe links:** paste a YouTube video or another site supported by yt-dlp.
- **Choose how:** pick the language and the model.
- **Translate:** get the text and the subtitles in another language and keep the original. English to Portuguese uses a small model (227 MB); other pairs use a larger one (2.8 GB). Each downloads on first use.
- **Use the text:** read it in paragraphs, copy it, or export TXT for a document and JSON for scripts.
- **Correct it while you listen:** each line plays from its place in the recording. Replace a misspelled name throughout, and restore the original if you need it.
- **Make subtitles:** export SRT or VTT. Split, merge and retime lines, and rewrap them for YouTube or Shorts/Reels.
- **Keep everything:** the library stores the media and text on your computer, with search.

![Finished transcript as running text, with buttons to copy, export, edit and translate it](docs/assets/screenshots/transcript.png)

![File and link inputs, language and model options, and the live queue](docs/assets/screenshots/new.png)

The editor, for corrections and subtitles:

![Dark editor with the current caption over the video, cyan marks on lines that are too long, and a ribbon of colored captions along the bottom](docs/assets/screenshots/editor-dark.png)

![Library with a search field, status filter and export actions for saved jobs](docs/assets/screenshots/library.png)

<img src="docs/assets/screenshots/mobile.png" width="280" alt="Transcript on a phone, with the text below the copy, export, edit and translate buttons">

## Install options

For source and Docker, clone [the repository](https://github.com/BrendownFerreira/transcriber) and open its directory first.
Transcriber is tested on Linux and Windows. It may run on macOS, but nobody tests it there.
The default engine needs neither a separate FFmpeg installation nor PyTorch.

| Method | Command | Start |
| --- | --- | --- |
| Windows program | [Transcriber.exe](https://github.com/BrendownFerreira/transcriber/releases/download/latest-build/Transcriber.exe) | Open it |
| pipx | `pipx install git+https://github.com/BrendownFerreira/transcriber` | `transcriber` |
| pipx + NVIDIA | `pipx install "transcriber[gpu] @ git+https://github.com/BrendownFerreira/transcriber"` | `transcriber` |
| Source (virtual environment) | `pip install -e ".[dev]"` | `transcriber` |
| Docker, ready image | `docker run -d --name transcriber -p 127.0.0.1:8000:8000 -v transcriber-data:/data -v transcriber-models:/models ghcr.io/brendownferreira/transcriber:latest` | [localhost:8000](http://localhost:8000) |
| Docker, from source | `docker compose up -d` | [localhost:8000](http://localhost:8000) |
| Docker + NVIDIA | `docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --build` | [localhost:8000](http://localhost:8000) |

The Windows program is rebuilt on every change to `main`, runs on the CPU and brings Deno for YouTube links.
Allow about 2 GB for NVIDIA libraries. Docker with a GPU also needs the NVIDIA Container Toolkit. Compose builds locally and keeps data and models in separate volumes.
There is no PyPI release yet.

**Upgrading?** The `app` package, `install.py` and old routes are gone. See the [changelog](CHANGELOG.md).

### Files, updates and removal

| | |
| --- | --- |
| Your media and transcripts | `.transcriber` in your user folder, or `storage/` in a source checkout. The **System** page shows the exact place. |
| Whisper and translation models | `.cache/huggingface` in your user folder. Other AI tools can share it. |
| Update | Download the program again, run `pipx install --force git+https://github.com/BrendownFerreira/transcriber`, or `git pull` and `docker compose up -d --build` |
| Remove | Delete the program or run `pipx uninstall transcriber`, then delete the folders above if you no longer want what is in them |

## How it works

1. The local server queues your file or downloads a single video with yt-dlp when its turn comes.
2. One worker runs faster-whisper on your CPU or GPU and saves the media and timed transcript together.
3. The text opens in paragraphs. The editor keeps the times of each line, so the same transcript also becomes subtitles.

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

Once `status` is `completed`, download the text. Use `srt`, `vtt` or `json` for the other formats.

```sh
curl --fail "$api/jobs/$id/export?format=txt" -o clip.txt
```

For subtitles in another language, add `-F 'target_language=pt'` to the upload and `&language=pt` to the download.

To use it from another system, with a callback when the text is ready, see [Transcriber as a service](docs/features/service.md). The [API contract](docs/features/transcription.md) has URL imports, transcript revisions and WebSocket events.

## Configuration

Optionally copy [`.env.example`](.env.example) to `.env` in the directory where you start the app. Docker does not read that file: set the variables under `environment:` in `docker-compose.yml`.

| Variable | Default | Options or purpose |
| --- | --- | --- |
| `STORAGE_DIR` | `storage` in a source checkout, otherwise `~/.transcriber` | Media and transcripts |
| `WHISPER_MODEL` | `base` | `tiny`, `base`, `small`, `medium`, `large-v3`, `large-v3-turbo` |
| `TRANSCRIPTION_DEVICE` | `auto` | `auto`, `cuda`, `cpu` |
| `ENGINE` | `faster-whisper` | For openai-whisper, install the `openai` extra and set `ENGINE=openai` |
| `MAX_UPLOAD_MB` | `4096` | Upload limit in MB |
| `KEEP_MEDIA_DAYS` | `forever` | Days to keep audio and video; `0` removes them when the text is ready |
| `KEEP_JOB_DAYS` | `forever` | Days to keep the whole job, with the text |
| `MODEL_IDLE_MINUTES` | `10` | Minutes without jobs until the model leaves memory; `0` keeps it loaded |
| `API_KEY` | none | Key that the whole API and the pages ask for |
| `WEBHOOK_HOSTS`, `WEBHOOK_SECRET` | none | Systems told when a job ends, and the secret that signs it |
| `MAX_QUEUE` | `0` | Jobs that may wait; `0` is no limit |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1,[::1]` | Comma-separated host names |

## FAQ

### How do I transcribe a YouTube video to text?

Paste the video link and press **Transcribe**. The text opens when it is done. Only the selected video is imported, even with a playlist in the URL.

### Can I get subtitles too?

Yes. Every new transcript keeps its times: choose **Export**, then SRT or VTT. To adjust lines first, open **Edit and subtitles**.

### Why won't my video link import?

YouTube and some other sites require Deno or Node for yt-dlp. The Windows program and Docker include Deno. For direct file URLs or sites without a dedicated extractor, upload the file instead.

### Can I transcribe audio offline?

Yes, once the chosen model is downloaded. Local files stay on your machine. The interface has no telemetry, remote fonts or CDN dependencies. Links need internet access.

### Can I run Whisper without a GPU?

Yes. Without a usable NVIDIA GPU the CPU is used automatically. Forcing `cuda` reports an error if CUDA is unavailable.

### How do I fix subtitles that appear too late?

Shift all captions earlier for a constant delay. For one line, pause at the first word and set the start from the playhead.

### Why can't I export an old transcript as SRT?

Older TXT files remain in the library without timestamps. Transcribe the media again to get SRT or VTT.

## Limits

- No speaker labels. Subtitles are exported as a separate file, not burned into the video.
- No users or roles. Keep the server on `127.0.0.1`. To open it to a private network, set `API_KEY` and add the host name to `ALLOWED_HOSTS`; on the internet, also use a reverse proxy with HTTPS.
- You are responsible for having the right to use linked media.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for setup and checks. Include a regression test with bug fixes.

## License

[MIT](LICENSE). Models are downloaded from their authors and have their own licenses. Translation uses [OPUS-MT](https://huggingface.co/Helsinki-NLP/opus-mt-tc-big-en-pt) by the University of Helsinki (CC BY 4.0) and [MADLAD-400](https://huggingface.co/google/madlad400-3b-mt) by Google (Apache 2.0), converted for CTranslate2.
