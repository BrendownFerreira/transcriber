import pytest

from transcriber.core.errors import AppError
from transcriber.services import subtitles


def seg(text, start=0.0, end=1.0, ident="s1", **extra):
    return {"id": ident, "start": start, "end": end, "text": text, **extra}


def test_srt_hours_over_99_arrows_blank_lines_and_empty_text():
    segments = [
        seg("a --> b\n\n  <i>c</i>", 360000.0, 360001.9999),
        seg("   ", 360002, 360003, "s2"),
        seg("مرحبا 会议", 360004, 360005, "s3"),
    ]
    assert subtitles.to_srt(segments) == (
        "1\n100:00:00,000 --> 100:00:02,000\na -> b\n<i>c</i>\n\n"
        "2\n100:00:04,000 --> 100:00:05,000\nمرحبا 会议\n"
    )


def test_vtt_escapes_markup():
    text = subtitles.to_vtt([seg("<v Bob> & -->", 1.5, 2)])
    assert text == "WEBVTT\n\n00:00:01.500 --> 00:00:02.000\n&lt;v Bob&gt; &amp; --&gt;\n"


def test_txt_and_untimed():
    transcript = {"timed": False, "segments": [seg("one"), seg("", ident="s2")]}
    assert subtitles.export(transcript, "txt") == "one\n"
    with pytest.raises(AppError, match="timing"):
        subtitles.export(transcript, "vtt")


def test_txt_is_running_text_in_paragraphs():
    segments = [
        seg("Hello\nthere,", 0, 1, "a"),
        seg("friend.", 1.2, 2, "b"),
        seg("After a pause.", 5, 6, "c"),
        seg("x" * 400 + ".", 6, 7, "d"),
        seg("Next.", 7, 8, "e"),
    ]
    text = subtitles.export({"timed": True, "segments": segments}, "txt")
    long = "After a pause. " + "x" * 400 + "."
    assert text == f"Hello there, friend.\n\n{long}\n\nNext.\n"
    assert subtitles.to_txt([seg("会议", 0, 1, "a"), seg("记录", 1, 2, "b")]) == "会议记录\n"
    assert subtitles.to_txt([]) == ""


@pytest.mark.parametrize(
    "segments",
    [
        [seg("a", -1, 1)],
        [seg("a", 2, 2)],
        [seg("a", 0, float("nan"))],
        [seg("a", 5, 6), seg("b", 1, 2, "s2")],
        [seg("a"), seg("b")],
    ],
)
def test_validate_rejects(segments):
    with pytest.raises(AppError):
        subtitles.validate(segments)


def test_validate_allows_overlap():
    subtitles.validate([seg("a", 0, 5), seg("b", 1, 2, "s2")])


def test_reflow_uses_word_times_and_keeps_ids_unique():
    words = [
        {"start": i, "end": i + 0.9, "text": w}
        for i, w in enumerate("one two three four five six".split())
    ]
    cues = subtitles.reflow([seg("one two three four five six", 0, 5.9, words=words)], 9, 1, 7)
    assert [c["text"] for c in cues] == ["one two", "three", "four five", "six"]
    assert [(c["start"], c["end"]) for c in cues] == [(0, 1.9), (2, 2.9), (3, 4.9), (5, 5.9)]
    assert len({c["id"] for c in cues}) == 4 and cues[0]["id"] == "s1"


def test_reflow_wraps_two_lines_and_respects_duration():
    [cue] = subtitles.reflow([seg("aaaa bbbb cccc", 0, 3)], 9, 2, 7)
    assert cue["text"] == "aaaa bbbb\ncccc"
    assert len(subtitles.reflow([seg("aaaa bbbb cccc", 0, 30)], 42, 2, 12)) == 3


def test_reflow_cuts_text_without_spaces():
    cues = subtitles.reflow([seg("会议记录会议记录", 0, 8)], 4, 1, 7)
    assert [c["text"] for c in cues] == ["会议记录", "会议记录"]
    assert cues[0]["end"] == cues[1]["start"] == 4
    words = [{"start": 0, "end": 1, "text": "会议"}, {"start": 1, "end": 2, "text": "记录"}]
    [cue] = subtitles.reflow([seg("会议记录", 0, 2, words=words)], 42, 2, 7)
    assert cue["text"] == "会议记录"
