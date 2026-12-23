"""Translates a transcript, one sentence at a time, and gives the times back to the result."""

import logging
import math
import shutil
from pathlib import Path

from ..core.errors import AppError
from . import subtitles
from .engine import LANGUAGES, CTranslate2Engine

logger = logging.getLogger(__name__)

# The revision is fixed: other people keep these files, and a later version was not tested.
MODELS = {
    "opus-mt-en-pt": {
        "label": "OPUS-MT, English to Portuguese",
        "size_mb": 227,
        "repo": "gabrielsmash/opus-mt-tc-big-en-pt-ct2-int8",
        "revision": "a5c120fb8f4be9de1305ada4196e99a914aa6b5e",
        "files": ("config.json", "shared_vocabulary.json", "source.spm", "target.spm", "model.bin"),
    },
    "madlad400-3b": {
        "label": "MADLAD-400 3B, other languages",
        "size_mb": 2823,
        "repo": "Nextcloud-AI/madlad400-3b-mt-ct2-int8",
        "revision": "aa32bbdeba7880eff2096ec044cb155a340a9400",
        "files": ("config.json", "shared_vocabulary.json", "spiece.model", "model.bin"),
    },
}
# MADLAD has no Cantonese, and its own names for two languages.
TARGETS = {code: name for code, name in LANGUAGES.items() if code != "yue"}
MADLAD_CODES = {"jw": "jv", "tl": "fil"}

BATCH = 8  # sentences between two looks at a cancel
MAX_SENTENCE = 400  # characters; the models lose text when they get much more
MAX_LINE, _, MAX_SECONDS = subtitles.PRESETS["youtube"]
OVERLAP = 0.5  # seconds that the times of two words may cross by mistake
MAX_CUE = 76  # characters: two lines, with room for where the words break


def model_for(source: str | None, target: str) -> str:
    return "opus-mt-en-pt" if (source, target) == ("en", "pt") else "madlad400-3b"


def _folder(model: str) -> Path:
    from huggingface_hub.constants import HF_HUB_CACHE

    return Path(HF_HUB_CACHE) / f"models--{MODELS[model]['repo'].replace('/', '--')}"


def _files(model: str) -> Path:
    return _folder(model) / "snapshots" / MODELS[model]["revision"]


def is_downloaded(model: str) -> bool:
    return all((_files(model) / name).is_file() for name in MODELS[model]["files"])


def remove_download(model: str) -> None:
    if not is_downloaded(model):
        raise AppError("not_found", "This model is not downloaded.", 404)
    shutil.rmtree(_folder(model))


def text_language(record: dict) -> str | None:
    """The language of the transcript, which Whisper may have translated already."""
    return "en" if record["options"]["task"] == "translate" else record["language"]


def usable(translations) -> dict:
    """The translations of a job read from disk that this version understands."""
    if not isinstance(translations, dict):
        return {}
    return {
        code: about
        for code, about in translations.items()
        if code in TARGETS
        and isinstance(about, dict)
        and about.get("status") in ("pending", "completed", "failed", "cancelled")
    }


def available() -> list[dict]:
    return [
        {
            "id": model,
            "label": about["label"],
            "size_mb": about["size_mb"],
            "downloaded": is_downloaded(model),
        }
        for model, about in MODELS.items()
    ]


class Translator(CTranslate2Engine):
    """Offers `load(model)` and `translate(texts, target, progress) -> texts`."""

    name = "translation"

    def _create(self, model: str, device: str):
        import ctranslate2
        import sentencepiece

        folder = _files(model)
        if not is_downloaded(model):
            from huggingface_hub import snapshot_download

            about = MODELS[model]
            logger.info("Downloading %s", about["repo"])
            snapshot_download(
                about["repo"], revision=about["revision"], allow_patterns=list(about["files"])
            )
        compute = "int8"
        if device == "cuda":
            supported = ctranslate2.get_supported_compute_types("cuda")
            compute = "int8_float16" if "int8_float16" in supported else "int8"
        logger.info("Loading %s on %s (%s)", model, device, compute)
        names = ("source.spm", "target.spm") if model == "opus-mt-en-pt" else ("spiece.model",)
        pieces = [
            sentencepiece.SentencePieceProcessor(model_file=str(folder / name)) for name in names
        ]
        translator = ctranslate2.Translator(str(folder), device=device, compute_type=compute)
        return translator, pieces[0], pieces[-1]

    def translate(self, texts: list[str], target: str, progress) -> list[str]:
        translator, encoder, decoder = self._model
        # OPUS needs to be told which Portuguese.
        mark = (
            ">>pob<<" if self._key == "opus-mt-en-pt" else f"<2{MADLAD_CODES.get(target, target)}>"
        )
        result = []
        for start in range(0, len(texts), BATCH):
            progress(start / len(texts))
            batch = [
                [mark, *encoder.encode(text, out_type=str), "</s>"]
                for text in texts[start : start + BATCH]
            ]
            answers = translator.translate_batch(batch, beam_size=4)
            result.extend(decoder.decode(answer.hypotheses[0]) for answer in answers)
        return result


def sentences(segments: list[dict]) -> list[list[dict]]:
    """The timed words of each sentence, whatever the segments that carry them.

    shortcut: "Dr. Smith" counts as two sentences; needs a list of abbreviations per language.
    """
    words = []
    for segment in segments:
        tokens = subtitles.tokens_of(segment)
        if tokens and words:
            glued = subtitles.join(words[-1]["text"], tokens[0]["text"])
            tokens[0] = {**tokens[0], "space": " " in glued}
        words.extend(tokens)
    result: list[list[dict]] = [[]]
    size = 0
    for index, word in enumerate(words):
        result[-1].append(word)
        size += len(word["text"]) + 1
        following = words[index + 1] if index + 1 < len(words) else None
        if following is None:
            break
        ended = word["text"].rstrip("\"'”’»)]」』「『").endswith(subtitles.SENTENCE_END)
        silence = following["start"] - word["end"]
        # Going back in time is another person, speaking at once.
        apart = silence >= subtitles.PAUSE or silence < -OVERLAP
        if (ended and not following["text"][:1].islower()) or apart or size >= MAX_SENTENCE:
            result.append([])
            size = 0
    return [sentence for sentence in result if sentence]


def _text(tokens: list[dict]) -> str:
    return "".join((" " if t["space"] else "") + t["text"] for t in tokens).strip()


def cues(sentence: list[dict], translated: str) -> list[dict]:
    """Share a translated sentence among captions that begin and end with words of the original."""
    span = {"text": translated, "start": 0.0, "end": 1.0}
    tokens = subtitles.tokens_of(span)
    seconds = sentence[-1]["end"] - sentence[0]["start"]
    count = max(math.ceil(len(translated) / MAX_CUE), math.ceil(seconds / MAX_SECONDS), 1)
    count = min(count, len(sentence), len(tokens))
    parts: list[list[dict]] = [[] for _ in range(count)]
    for token in tokens:
        parts[min(int((token["start"] + token["end"]) / 2 * count), count - 1)].append(token)
    parts = [part for part in parts if part]

    total = sum(len(word["text"]) for word in sentence) or 1
    heard, done = [], 0
    for word in sentence:
        heard.append(done / total)
        done += len(word["text"])
    firsts = [0]
    for number, part in enumerate(parts[1:], 1):
        least, most = firsts[-1] + 1, len(sentence) - (len(parts) - number)
        near = min(range(least, most + 1), key=lambda i: abs(heard[i] - part[0]["start"]))
        firsts.append(near)
    lasts = [first - 1 for first in firsts[1:]] + [len(sentence) - 1]
    return [
        {
            "start": sentence[first]["start"],
            "end": sentence[last]["end"],
            "text": "\n".join(subtitles.wrap(part, MAX_LINE)),
            "words": [],
        }
        for part, first, last in zip(parts, firsts, lasts, strict=True)
    ]


def translate(translator, segments: list[dict], target: str, progress) -> list[dict]:
    """The segments of the translation. They follow the sentences, not the original segments."""
    originals = sentences(segments)
    texts = [_text(sentence) for sentence in originals]
    result = []
    answers = translator.translate(texts, target, progress)
    for sentence, text, answer in zip(originals, texts, answers, strict=True):
        # A sentence the model left empty stays in the original language, so none is lost.
        result.extend(cues(sentence, " ".join(answer.split()) or text))
    return result
