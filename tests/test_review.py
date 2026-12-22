"""Regression tests for defects found in review."""

import asyncio
import socket

import pytest
from conftest import wait_for

from transcriber import cli
from transcriber.core.errors import AppError, Cancelled
from transcriber.routers.api import receive_upload
from transcriber.services import engine as engines
from transcriber.services import jobs as jobs_module
from transcriber.services import media, subtitles


def test_a_second_app_on_the_same_storage_is_refused(api, monkeypatch, capsys):
    api.engine.gate.clear()
    job_id = api.upload().json()["id"]
    api.engine.started.wait(5)
    half = api.settings.storage_dir / "jobs" / ("a" * 32)
    half.mkdir()

    monkeypatch.setenv("STORAGE_DIR", str(api.settings.storage_dir))
    monkeypatch.setattr("uvicorn.run", lambda *a, **k: pytest.fail("must not start"))
    with pytest.raises(SystemExit) as caught:
        cli.main(["--no-browser"])

    assert "already running" in str(caught.value.code)
    assert half.exists() and api.job(job_id)["status"] == "transcribing"


def test_cli_limits_the_shutdown_wait(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path))
    monkeypatch.setattr("uvicorn.run", lambda app, **options: seen.update(options))
    cli.main(["--no-browser"])
    assert seen["timeout_graceful_shutdown"] == 5


def test_put_keeps_words_that_match_the_new_text(api):
    base = f"/api/v1/jobs/{api.done()['id']}"
    transcript = api.client.get(f"{base}/transcript").json()
    first = transcript["segments"][0]
    first["text"] = "The first\nline."
    head = {**first, "text": "The", "end": 0.4, "words": first["words"][:1]}
    tail = {**first, "id": "s9", "text": "wrong", "start": 0.4, "words": first["words"][1:]}

    transcript["segments"] = [first]
    saved = api.client.put(f"{base}/transcript", json=transcript).json()
    assert len(saved["segments"][0]["words"]) == 3
    saved["segments"] = [head, tail]
    saved = api.client.put(f"{base}/transcript", json=saved).json()
    assert [len(s["words"]) for s in saved["segments"]] == [1, 0]


@pytest.mark.parametrize("error", [RuntimeError("boom"), AppError("download_failed", "No.")])
def test_a_failed_download_leaves_no_partial_file(api, error):
    def partial(url, dest, progress, max_bytes):
        with (dest / "media.m4a.part").open("wb") as file:
            file.write(b"half")
            raise error

    api.app.state.store.downloader = partial
    body = {"url": "https://videos.example/v"}
    job_id = api.client.post("/api/v1/jobs/url", json=body).json()["id"]
    api.wait(job_id, "failed")
    folder = api.settings.storage_dir / "jobs" / job_id
    wait_for(lambda: [p.name for p in folder.iterdir()] == ["job.json"])


def test_openai_engine_without_torch(make_api, monkeypatch):
    monkeypatch.setitem(__import__("sys").modules, "torch", None)
    api = make_api(engine=engines.OpenAIWhisperEngine("auto"))
    system = api.client.get("/api/v1/system")
    assert system.status_code == 200 and system.json()["device"] == "cpu"
    job = api.wait(api.upload().json()["id"], "failed")
    assert job["error"]["code"] == "engine_missing"


def test_the_guard_is_installed_and_active_during_a_download(tmp_path, monkeypatch):
    import yt_dlp

    answers = ["93.184.216.34", "10.0.0.5"]  # public at the check, private afterwards
    monkeypatch.setattr(
        media,
        "_resolve",
        lambda host, port, *a, **k: [(2, 1, 6, "", (answers.pop(0), port))],
    )
    monkeypatch.setattr(
        yt_dlp.YoutubeDL,
        "extract_info",
        lambda self, url, download=True: socket.getaddrinfo("rebind.invalid", 443),
    )
    with pytest.raises(AppError) as caught:
        media.download("https://rebind.invalid/v", tmp_path, lambda f: None, 10**9)
    assert caught.value.code == "url_not_allowed"


def test_downloads_cannot_start_ffmpeg(tmp_path, monkeypatch):
    import yt_dlp
    from yt_dlp.downloader.external import FFmpegFD
    from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor

    seen = []

    def extract(self, url, download=True):
        seen.extend([FFmpegPostProcessor(self).available, FFmpegFD.available()])

    monkeypatch.setattr(yt_dlp.YoutubeDL, "extract_info", extract)
    with pytest.raises(AppError):
        media.download("https://videos.example/v", tmp_path, lambda f: None, 10**9)
    assert seen == [False, False]


def test_a_write_that_fails_keeps_the_old_file(tmp_path, monkeypatch):
    path = tmp_path / "job.json"
    jobs_module.write_json(path, {"old": 1})

    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr("os.replace", fail)
    with pytest.raises(OSError):
        jobs_module.write_json(path, {"new": 2})
    assert path.read_text(encoding="utf-8") == '{"old": 1}'
    assert [p.name for p in tmp_path.iterdir()] == ["job.json"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [("会议\n记录", "会议记录"), ("Hello\nworld", "Hello world"), ("abc\n会议", "abc会议")],
)
def test_reflow_joins_lines_like_the_editor(text, expected):
    [cue] = subtitles.reflow([{"id": "s1", "start": 0, "end": 2, "text": text}], 42, 2, 7)
    assert cue["text"] == expected


def test_reflow_honours_max_duration_without_words():
    segment = {"id": "s1", "start": 0.0, "end": 20.0, "text": "会议记录。" * 8}
    cues = subtitles.reflow([segment], 42, 2, 7)
    assert len(cues) >= 3 and all(c["end"] - c["start"] <= 7 for c in cues)
    assert "".join(c["text"] for c in cues) == segment["text"]
    assert not any(c["text"].startswith("。") for c in cues)


def test_a_failed_save_leaves_memory_as_it_was(api, monkeypatch):
    api.engine.gate.clear()
    running = api.upload(name="one.mp3").json()["id"]
    queued = api.upload(name="two.mp3").json()["id"]
    api.engine.started.wait(5)
    store = api.app.state.store

    def fail(record):
        raise OSError("disk full")

    monkeypatch.setattr(store, "_save", fail)
    assert api.client.patch(f"/api/v1/jobs/{queued}", json={"title": "x"}).status_code == 500
    assert api.client.post(f"/api/v1/jobs/{queued}/cancel").status_code == 500
    assert api.client.post(f"/api/v1/jobs/{running}/cancel").status_code == 500
    assert api.upload(name="three.mp3").status_code == 500
    job = api.job(queued)
    assert (job["title"], job["status"], job["queue_position"]) == ("two", "queued", 1)
    assert api.job(running)["status"] == "transcribing"
    assert api.client.get("/api/v1/jobs").json()["total"] == 2
    monkeypatch.undo()
    api.engine.gate.set()
    api.wait(queued)


def test_timing_is_validated_after_rounding(api):
    base = f"/api/v1/jobs/{api.done()['id']}"
    transcript = api.client.get(f"{base}/transcript").json()
    transcript["segments"][0].update(start=1.0001, end=1.0004)
    response = api.client.put(f"{base}/transcript", json=transcript)
    assert response.status_code == 422, response.json()["segments"][0]


def test_upload_is_added_off_the_event_loop(api, monkeypatch):
    store = api.app.state.store
    add, on_loop = store.add, []

    def spy(record):
        try:
            asyncio.get_running_loop()
            on_loop.append(True)
        except RuntimeError:
            on_loop.append(False)
        return add(record)

    monkeypatch.setattr(store, "add", spy)
    api.upload()
    assert on_loop == [False]


@pytest.mark.parametrize("arrow", ["-->", "--->", "---->", "->->-->"])
def test_srt_text_never_contains_an_arrow(arrow):
    cue = subtitles.to_srt([{"id": "s1", "start": 0, "end": 1, "text": f"a {arrow} b"}])
    assert cue.count("-->") == 1


def test_an_unexpected_page_error_renders_the_error_page(api, monkeypatch):
    def boom(job_id):
        raise RuntimeError("secret")

    monkeypatch.setattr(api.app.state.store, "get", boom)
    page = api.client.get(f"/jobs/{'0' * 32}")
    assert page.status_code == 500 and page.text.startswith("<p>500 ")
    assert "secret" not in page.text and "content-security-policy" in page.headers


def test_a_folder_that_could_not_be_deleted_is_removed_later(api, monkeypatch):
    job = api.done()
    folder = api.settings.storage_dir / "jobs" / job["id"]
    with monkeypatch.context() as patch:
        # What Windows does while the media is being streamed.
        patch.setattr("shutil.rmtree", lambda *a, **k: None)
        api.client.delete(f"/api/v1/jobs/{job['id']}")
    assert folder.exists()
    api.done()
    wait_for(lambda: not folder.exists())


class Segment:
    def __init__(self, start, end):
        self.start, self.end, self.text, self.words = start, end, " x", None


def stub_faster_whisper(monkeypatch, consumed):
    def segments():
        for n in range(4):
            consumed.append(n)
            yield Segment(n, n + 1)

    class Model:
        def transcribe(self, path, **options):
            info = type("Info", (), {"duration": 4.0, "language": "pt"})
            return segments(), info

    monkeypatch.setattr(engines, "_has_video", lambda path: True)
    engine = engines.FasterWhisperEngine("cpu")
    engine._model = Model()
    return engine


def test_faster_whisper_reports_progress(monkeypatch):
    seen = []
    result = stub_faster_whisper(monkeypatch, []).transcribe("x", None, "transcribe", seen.append)
    assert seen == [0.25, 0.5, 0.75, 1.0]
    assert (result["language"], result["kind"], len(result["segments"])) == ("pt", "video", 4)


def test_faster_whisper_stops_at_the_segment_where_it_is_cancelled(monkeypatch):
    consumed = []

    def cancel(fraction):
        if fraction >= 0.5:
            raise Cancelled

    with pytest.raises(Cancelled):
        stub_faster_whisper(monkeypatch, consumed).transcribe("x", None, "transcribe", cancel)
    assert consumed == [0, 1]


def test_the_upload_limit_is_enforced_while_streaming(tmp_path):
    sent = []

    class Request:
        headers = {"content-type": "multipart/form-data; boundary=b"}

        async def stream(self):
            yield b'--b\r\nContent-Disposition: form-data; name="file"; filename="a"\r\n\r\n'
            for n in range(100):
                sent.append(n)
                yield b"x" * 1000

    with pytest.raises(AppError) as caught:
        asyncio.run(receive_upload(Request(), tmp_path, 10_000))
    assert caught.value.code == "file_too_large"
    assert len(sent) <= 12 and (tmp_path / "upload.part").stat().st_size <= 10_000
