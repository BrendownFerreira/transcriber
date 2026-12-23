"""Speech-to-text engines. Heavy libraries are imported only when first needed.

An engine offers `load(model)` and
`transcribe(path, language, task, progress) -> {language, duration, kind, segments}`.
`progress(fraction)` is called as work advances and raises `Cancelled` to stop.
"""

import ctypes
import gc
import importlib.util
import logging
import os
import platform
import shutil
import subprocess
import sys
import threading
from functools import cache
from pathlib import Path

from ..core.errors import AppError

logger = logging.getLogger(__name__)

MODELS = {
    "tiny": ("Tiny", 75),
    "base": ("Base", 141),
    "small": ("Small", 464),
    "medium": ("Medium", 1460),
    "large-v3": ("Large v3", 2950),
    "large-v3-turbo": ("Large v3 Turbo", 1550),
}

_LANGUAGES = (
    "af:Afrikaans am:Amharic ar:Arabic as:Assamese az:Azerbaijani ba:Bashkir be:Belarusian "
    "bg:Bulgarian bn:Bengali bo:Tibetan br:Breton bs:Bosnian ca:Catalan cs:Czech cy:Welsh "
    "da:Danish de:German el:Greek en:English es:Spanish et:Estonian eu:Basque fa:Persian "
    "fi:Finnish fo:Faroese fr:French gl:Galician gu:Gujarati ha:Hausa haw:Hawaiian he:Hebrew "
    "hi:Hindi hr:Croatian ht:Haitian_Creole hu:Hungarian hy:Armenian id:Indonesian "
    "is:Icelandic it:Italian ja:Japanese jw:Javanese ka:Georgian kk:Kazakh km:Khmer "
    "kn:Kannada ko:Korean la:Latin lb:Luxembourgish ln:Lingala lo:Lao lt:Lithuanian "
    "lv:Latvian mg:Malagasy mi:Maori mk:Macedonian ml:Malayalam mn:Mongolian mr:Marathi "
    "ms:Malay mt:Maltese my:Burmese ne:Nepali nl:Dutch nn:Nynorsk no:Norwegian oc:Occitan "
    "pa:Punjabi pl:Polish ps:Pashto pt:Portuguese ro:Romanian ru:Russian sa:Sanskrit "
    "sd:Sindhi si:Sinhala sk:Slovak sl:Slovenian sn:Shona so:Somali sq:Albanian sr:Serbian "
    "su:Sundanese sv:Swedish sw:Swahili ta:Tamil te:Telugu tg:Tajik th:Thai tk:Turkmen "
    "tl:Tagalog tr:Turkish tt:Tatar uk:Ukrainian ur:Urdu uz:Uzbek vi:Vietnamese yi:Yiddish "
    "yo:Yoruba yue:Cantonese zh:Chinese"
)
LANGUAGES = {
    code: name.replace("_", " ") for code, name in (item.split(":") for item in _LANGUAGES.split())
}

CUDA_MISSING = (
    "CUDA was requested but is not usable; install the 'gpu' extra and an NVIDIA driver, "
    "or set TRANSCRIPTION_DEVICE=auto."
)


@cache
def load_cuda_libraries() -> bool:
    """Make cuBLAS and cuDNN from the NVIDIA wheels visible to CTranslate2.

    CTranslate2 opens them by name at the first inference, and neither Windows nor Linux
    looks inside site-packages, so they are loaded here by full path.
    """
    windows = sys.platform == "win32"
    spec = importlib.util.find_spec("nvidia")
    for root in spec.submodule_search_locations if spec else []:
        for package in ("cublas", "cudnn"):
            folder = Path(root) / package / ("bin" if windows else "lib")
            if not folder.is_dir():
                continue
            if windows:
                os.environ["PATH"] = f"{folder}{os.pathsep}{os.environ['PATH']}"
            for library in sorted(folder.glob("*.dll" if windows else "lib*.so*")):
                try:
                    ctypes.CDLL(str(library), mode=ctypes.RTLD_GLOBAL)
                except OSError:
                    logger.debug("Could not preload %s", library, exc_info=True)
    needed = (
        ("cublas64_12.dll", "cudnn_ops64_9.dll")
        if windows
        else ("libcublas.so.12", "libcudnn_ops.so.9")
    )
    try:
        for name in needed:
            # winmode=0 keeps PATH in the search, as CTranslate2's own lookup does.
            ctypes.CDLL(name, winmode=0) if windows else ctypes.CDLL(name)
    except OSError:
        return False
    return True


@cache
def _gpu_name() -> str | None:
    try:
        output = subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return output.splitlines()[0] if output else None


# Formats that hold the media themselves. A playlist (HLS, DASH, concat) named clip.mp4
# would make the decoder open other files and hosts.
MEDIA_FORMATS = (
    "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,flv,asf,mpegts,mpeg,mpegvideo,ogg,"
    "mp3,aac,wav,w64,flac,aiff,amr,caf,ac3,eac3"
)


def _has_video(path: Path) -> bool:
    """Open the file before the engine does, so that anything but plain media is refused."""
    import av

    with av.open(str(path), options={"format_whitelist": MEDIA_FORMATS}) as container:
        return any(
            not stream.disposition & stream.disposition.attached_pic
            for stream in container.streams.video
        )


class Engine:
    name = ""

    def __init__(self, device: str):
        self.requested = device
        self._lock = threading.Lock()
        self._model = None
        self._key = None

    def cuda_available(self) -> bool:
        raise NotImplementedError

    def device(self) -> str:
        if self.requested != "auto":
            return self.requested
        return "cuda" if self.cuda_available() else "cpu"

    def describe_device(self) -> tuple[str, str]:
        device = self.device()
        if device == "cpu":
            return device, platform.processor() or platform.machine() or "CPU"
        if not self.cuda_available():
            return device, "Not available: install the gpu extra"
        return device, _gpu_name() or "NVIDIA GPU"

    def load(self, model: str) -> None:
        with self._lock:
            if self._key == model:
                return
            if self.requested == "cuda" and not self.cuda_available():
                raise AppError("cuda_unavailable", CUDA_MISSING)
            device = self.device()
            self._model = self._key = None
            try:
                self._model = self._create(model, device)
            except Exception:
                if self.requested != "auto" or device == "cpu":
                    raise
                logger.warning("Loading on CUDA failed; using the CPU", exc_info=True)
                self._model = self._create(model, "cpu")
            self._key = model

    def unload(self) -> None:
        with self._lock:
            if self._model is not None:
                logger.info("Releasing %s from memory", self._key)
                self._model = self._key = None
                gc.collect()

    def _create(self, model: str, device: str):
        raise NotImplementedError


class CTranslate2Engine(Engine):
    def cuda_available(self) -> bool:
        import ctranslate2

        return ctranslate2.get_cuda_device_count() > 0 and load_cuda_libraries()


class FasterWhisperEngine(CTranslate2Engine):
    name = "faster-whisper"

    def _create(self, model: str, device: str):
        import ctranslate2
        from faster_whisper import WhisperModel

        compute = "int8"
        if device == "cuda":
            supported = ctranslate2.get_supported_compute_types("cuda")
            compute = "float16" if "float16" in supported else "int8"
        logger.info("Loading %s on %s (%s)", model, device, compute)
        return WhisperModel(model, device=device, compute_type=compute)

    def transcribe(self, path, language, task, progress) -> dict:
        kind = _has_video(path)
        segments, info = self._model.transcribe(
            str(path), language=language, task=task, word_timestamps=True, vad_filter=True
        )
        result = []
        for segment in segments:
            progress(segment.end / info.duration if info.duration else 0)
            result.append(
                {
                    "start": segment.start,
                    "end": segment.end,
                    "text": segment.text,
                    "words": [
                        {"start": w.start, "end": w.end, "text": w.word}
                        for w in segment.words or []
                    ],
                }
            )
        return {
            "language": info.language,
            "duration": info.duration,
            "kind": "video" if kind else "audio",
            "segments": result,
        }


class OpenAIWhisperEngine(Engine):
    name = "openai-whisper"

    def cuda_available(self) -> bool:
        try:
            import torch
        except ImportError:
            return False

        return torch.cuda.is_available()

    def _create(self, model: str, device: str):
        import whisper

        return whisper.load_model(model, device=device)

    def unload(self) -> None:
        super().unload()
        if "torch" in sys.modules:
            sys.modules["torch"].cuda.empty_cache()

    def load(self, model: str) -> None:
        if not all(importlib.util.find_spec(name) for name in ("whisper", "torch")):
            raise AppError("engine_missing", "Install the 'openai' extra to use ENGINE=openai.")
        super().load(model)

    def transcribe(self, path, language, task, progress) -> dict:
        import whisper  # noqa: F401
        from faster_whisper.audio import decode_audio

        kind = _has_video(path)
        # Decoding here avoids requiring an ffmpeg executable.
        audio = decode_audio(str(path), sampling_rate=16000)
        module = sys.modules["whisper.transcribe"]
        original = module.tqdm

        class Bar:
            def __init__(self, total=None, **_):
                self.total, self.done = total or 1, 0

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def update(self, amount):
                self.done += amount
                progress(self.done / self.total)

        module.tqdm = type("tqdm_shim", (), {"tqdm": Bar})
        try:
            result = self._model.transcribe(
                audio,
                language=language,
                task=task,
                word_timestamps=True,
                fp16=self._model.device.type == "cuda",
            )
        finally:
            module.tqdm = original
        return {
            "language": result.get("language"),
            "duration": len(audio) / 16000,
            "kind": "video" if kind else "audio",
            "segments": [
                {
                    "start": s["start"],
                    "end": s["end"],
                    "text": s["text"],
                    "words": [
                        {"start": w["start"], "end": w["end"], "text": w["word"]}
                        for w in s.get("words", [])
                    ],
                }
                for s in result["segments"]
            ],
        }


def create_engine(name: str, device: str) -> Engine:
    return (OpenAIWhisperEngine if name == "openai" else FasterWhisperEngine)(device)


def installed_engines() -> list[str]:
    modules = {"faster-whisper": "faster_whisper", "openai-whisper": "whisper"}
    return [name for name, module in modules.items() if importlib.util.find_spec(module)]


def _model_path(engine: str, model: str) -> Path:
    if engine == "openai-whisper":
        cache_home = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
        return cache_home / "whisper" / f"{model}.pt"
    from huggingface_hub.constants import HF_HUB_CACHE

    owner = "mobiuslabsgmbh" if model == "large-v3-turbo" else "Systran"
    return Path(HF_HUB_CACHE) / f"models--{owner}--faster-whisper-{model}"


def is_downloaded(engine: str, model: str) -> bool:
    path = _model_path(engine, model)
    return path.is_file() or any(path.glob("snapshots/*/model.bin"))


def remove_download(engine: str, model: str) -> None:
    if model not in MODELS or not is_downloaded(engine, model):
        raise AppError("not_found", "This model is not downloaded.", 404)
    path = _model_path(engine, model)
    path.unlink() if path.is_file() else shutil.rmtree(path)
