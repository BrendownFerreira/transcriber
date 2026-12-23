"""Pure functions over transcript segments: validation, export and reflow."""

import json
import math
import re

from ..core.errors import AppError

MAX_SEGMENTS = 20_000
MAX_TEXT = 10_000
FORMATS = {
    "srt": "application/x-subrip",
    "vtt": "text/vtt",
    "txt": "text/plain",
    "json": "application/json",
}
SENTENCE_END = (".", "!", "?", "…", "。", "！", "？", "؟", "।", "۔", "։", "።", "។", "။")
PAUSE = 2.0  # seconds of silence that start a paragraph in TXT
PARAGRAPH = 400  # characters after which the next sentence starts a paragraph
ARROW = re.compile("-{2,}>")
# Same ranges as NO_SPACE in static/js/captions.js: scripts written without spaces.
NO_SPACE = r"\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff\u3000-\u303f\uff00-\uff60"
# One such character with the punctuation after it, or a run of anything else.
UNIT = re.compile(
    rf"[{NO_SPACE}][\u3000-\u303f\uff01\uff0c\uff0e\uff1a\uff1b\uff1f]*|[^{NO_SPACE}]+"
)


def _invalid(message: str) -> AppError:
    return AppError("invalid_timing", message, 422)


def validate(segments: list[dict], timed: bool = True) -> None:
    if len(segments) > MAX_SEGMENTS:
        raise _invalid(f"Keep the transcript under {MAX_SEGMENTS} segments.")
    seen = set()
    previous = 0.0
    for number, seg in enumerate(segments, 1):
        if seg["id"] in seen:
            raise AppError("invalid_segments", f"Give segment {number} a unique id.", 422)
        seen.add(seg["id"])
        if not timed:
            continue
        start, end = seg["start"], seg["end"]
        if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end):
            raise _invalid(f"Segment {number} must start at 0 or later and end after it starts.")
        if start < previous:
            raise _invalid(f"Segment {number} starts before the one above it; sort by start time.")
        previous = start


def _timestamp(seconds: float, separator: str) -> str:
    total = round(seconds * 1000)
    hours, rest = divmod(total, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    secs, millis = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{separator}{millis:03d}"


def _lines(text: str) -> str:
    # A blank line would end the cue early in both SRT and VTT.
    return "\n".join(line.strip() for line in text.replace("\r", "\n").split("\n") if line.strip())


def _cues(segments: list[dict]):
    for seg in segments:
        text = _lines(seg["text"])
        if text:
            yield seg["start"], seg["end"], text


def to_srt(segments: list[dict]) -> str:
    blocks = [
        f"{n}\n{_timestamp(start, ',')} --> {_timestamp(end, ',')}\n{ARROW.sub('->', text)}\n"
        for n, (start, end, text) in enumerate(_cues(segments), 1)
    ]
    return "\n".join(blocks)


def to_vtt(segments: list[dict]) -> str:
    blocks = ["WEBVTT\n"]
    for start, end, text in _cues(segments):
        text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        blocks.append(f"{_timestamp(start, '.')} --> {_timestamp(end, '.')}\n{text}\n")
    return "\n".join(blocks)


def join(text: str, more: str) -> str:
    bare = not text or re.match(f"[{NO_SPACE}]", text[-1]) or re.match(f"[{NO_SPACE}]", more)
    return text + more if bare else f"{text} {more}"


def to_txt(segments: list[dict], timed: bool = True) -> str:
    """Running text in paragraphs. Without times, the lines stay as they were."""
    if not timed:
        return "".join(f"{text}\n" for _, _, text in _cues(segments))
    paragraphs, last_end = [], 0.0
    for start, end, text in _cues(segments):
        last = paragraphs[-1] if paragraphs else ""
        full = len(last) >= PARAGRAPH and last.endswith(SENTENCE_END)
        if not last or full or start - last_end >= PAUSE:
            paragraphs.append("")
        for line in text.split("\n"):
            paragraphs[-1] = join(paragraphs[-1], line)
        last_end = end
    return "\n\n".join(paragraphs) + "\n" if paragraphs else ""


def export(transcript: dict, fmt: str) -> str:
    if fmt == "json":
        return json.dumps(transcript, ensure_ascii=False, indent=2)
    if fmt != "txt" and not transcript["timed"]:
        raise AppError("not_timed", "This transcript has no timing; export it as txt.", 409)
    if fmt == "txt":
        return to_txt(transcript["segments"], transcript["timed"])
    return {"srt": to_srt, "vtt": to_vtt}[fmt](transcript["segments"])


def tokens_of(seg: dict) -> list[dict]:
    """Split a segment into timed words; `space` says whether it is preceded by one."""
    text = ""
    for line in filter(None, (" ".join(line.split()) for line in seg["text"].split("\n"))):
        text = join(text, line)
    words = seg.get("words") or []
    if words and "".join("".join(w["text"].split()) for w in words) == text.replace(" ", ""):
        tokens, position = [], 0
        for word in words:
            value = word["text"].strip()
            found = text.find(value, position)
            if found < 0:
                break
            tokens.append({**word, "text": value, "space": found > position})
            position = found + len(value)
        else:
            return tokens
    pieces = [
        (unit, index == 0)
        for piece in text.split()
        for index, unit in enumerate(UNIT.findall(piece))
    ]
    total = sum(len(piece) for piece, _ in pieces) or 1
    tokens, done = [], 0
    for piece, space in pieces:
        start = seg["start"] + (seg["end"] - seg["start"]) * done / total
        done += len(piece)
        end = seg["start"] + (seg["end"] - seg["start"]) * done / total
        tokens.append({"start": start, "end": end, "text": piece, "space": space})
    return tokens


def _split_long(tokens: list[dict], width: int):
    # Scripts without spaces (and very long words) are cut at the line width.
    for token in tokens:
        text = token["text"]
        if len(text) <= width:
            yield token
            continue
        span = (token["end"] - token["start"]) / len(text)
        for offset in range(0, len(text), width):
            part = text[offset : offset + width]
            yield {
                "start": token["start"] + span * offset,
                "end": token["start"] + span * (offset + len(part)),
                "text": part,
                "space": token["space"] and offset == 0,
            }


def wrap(tokens: list[dict], width: int) -> list[str]:
    lines: list[str] = []
    for token in tokens:
        glue = " " if token["space"] else ""
        if lines and len(lines[-1]) + len(glue) + len(token["text"]) <= width:
            lines[-1] += glue + token["text"]
        else:
            lines.append(token["text"])
    return lines


# Characters per line, lines and seconds of a caption; the editor offers the same.
PRESETS = {"youtube": (42, 2, 7), "shorts": (18, 1, 3)}


def reflow(
    segments: list[dict], max_chars_per_line: int, max_lines: int, max_duration: float
) -> list[dict]:
    """Split segments that do not fit and wrap the lines; never merges segments."""
    taken = {s["id"] for s in segments}
    result = []
    for seg in segments:
        chunks: list[list[dict]] = []
        for token in _split_long(tokens_of(seg), max_chars_per_line):
            current = chunks[-1] if chunks else None
            if (
                current
                and len(wrap([*current, token], max_chars_per_line)) <= max_lines
                and token["end"] - current[0]["start"] <= max_duration
                and not (
                    current[-1]["text"].endswith(SENTENCE_END)
                    and len(" ".join(t["text"] for t in current)) >= max_chars_per_line / 2
                )
            ):
                current.append(token)
            else:
                chunks.append([token])
        if not chunks:
            result.append(seg)
            continue
        suffix = 1
        for index, chunk in enumerate(chunks):
            ident = seg["id"]
            if index:
                while ident in taken:
                    suffix += 1
                    ident = f"{seg['id']}-{suffix}"
                taken.add(ident)
            start = seg["start"] if index == 0 else chunk[0]["start"]
            end = seg["end"] if index == len(chunks) - 1 else chunk[-1]["end"]
            cue = {
                "id": ident,
                "start": round(start, 3),
                "end": round(max(end, start + 0.001), 3),
                "text": "\n".join(wrap(chunk, max_chars_per_line)),
            }
            if seg.get("words"):
                cue["words"] = [
                    {"start": t["start"], "end": t["end"], "text": t["text"]} for t in chunk
                ]
            result.append(cue)
    result.sort(key=lambda s: s["start"])
    return result
