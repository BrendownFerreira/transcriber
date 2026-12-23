import sys
import threading
import time

import pytest
from fastapi.testclient import TestClient

from transcriber.core.config import Settings
from transcriber.main import create_app
from transcriber.services import media

SEGMENTS = [
    {
        "start": 0.0,
        "end": 2.48,
        "text": " The first line.",
        "words": [
            {"start": 0.0, "end": 0.4, "text": " The"},
            {"start": 0.4, "end": 1.2, "text": " first"},
            {"start": 1.2, "end": 2.48, "text": " line."},
        ],
    },
    {"start": 2.5, "end": 4.0, "text": " Second line.", "words": []},
]


class FakeEngine:
    name = "faster-whisper"

    def __init__(self):
        self.gate = threading.Event()
        self.gate.set()
        self.started = threading.Event()
        self.error = None
        self.loaded = None
        self.seen = []
        self.active = 0
        self.peak = 0

    def describe_device(self):
        return "cpu", "Fake CPU"

    def load(self, model):
        self.loaded = model

    def unload(self):
        self.loaded = None

    def transcribe(self, path, language, task, progress):
        self.active += 1
        self.peak = max(self.peak, self.active)
        self.seen.append(path.read_bytes())
        try:
            progress(0.5)
            self.started.set()
            while not self.gate.wait(0.01):
                progress(0.5)
            if self.error:
                raise self.error
            progress(0.9)
            return {
                "language": language or "en",
                "duration": 4.0,
                "kind": "audio",
                "segments": SEGMENTS,
            }
        finally:
            self.active -= 1


class FakeTranslator:
    """Answers with the text in capitals."""

    def __init__(self):
        self.gate = threading.Event()
        self.gate.set()
        self.started = threading.Event()
        self.error = None
        self.loaded = None
        self.models = []

    def load(self, model):
        self.loaded = model
        self.models.append(model)

    def unload(self):
        self.loaded = None

    def translate(self, texts, target, progress):
        progress(0.5)
        self.started.set()
        while not self.gate.wait(0.01):
            progress(0.5)
        if self.error:
            raise self.error
        return [f"{target.upper()} {text.upper()}" for text in texts]


class FakeDownloader:
    def __init__(self):
        self.calls = []
        self.error = None

    def __call__(self, url, dest, progress, max_bytes):
        self.calls.append(url)
        progress(0.5)
        if self.error:
            raise self.error
        path = dest / "media.m4a"
        path.write_bytes(b"downloaded")
        return {"path": path, "title": "A video", "duration": 4.0}


def wait_for(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.01)
    raise AssertionError("condition not met in time")


class Api:
    def __init__(self, client, app, engine, downloader, settings, translator):
        self.translator = translator
        self.client, self.app, self.engine = client, app, engine
        self.downloader, self.settings = downloader, settings

    def events(self):
        # The test client ignores base_url for WebSockets, so name the host here.
        return self.client.websocket_connect("/api/v1/events", headers={"host": "localhost"})

    def upload(self, name="talk.mp3", data=b"audio", **fields):
        return self.client.post("/api/v1/jobs", files={"file": (name, data)}, data=fields)

    def job(self, job_id):
        return self.client.get(f"/api/v1/jobs/{job_id}").json()

    def wait(self, job_id, status="completed"):
        wait_for(lambda: self.job(job_id).get("status") == status)
        return self.job(job_id)

    def done(self, **kwargs):
        return self.wait(self.upload(**kwargs).json()["id"])


@pytest.fixture(scope="session", autouse=True)
def no_heavy_imports():
    yield
    loaded = {"torch", "whisper", "ctranslate2", "faster_whisper", "sentencepiece"} & set(
        sys.modules
    )
    assert not loaded, f"the suite imported {loaded}"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """Names resolve from this table only, so no test touches the network."""
    table = {"videos.example": "93.184.216.34", "intranet.example": "10.0.0.5"}

    def resolve(host, port, *args, **kwargs):
        if "youtu" in host:
            address = "142.250.0.1"
        else:
            address = table.get(host, host)
        if not any(c.isdigit() for c in address) and ":" not in address:
            raise OSError("unknown host")
        return [(2, 1, 6, "", (address, port or 80))]

    monkeypatch.setattr(media, "_resolve", resolve)


@pytest.fixture
def templates(tmp_path):
    folder = tmp_path / "templates"
    folder.mkdir()
    for name in ("index", "library", "job", "system", "key"):
        (folder / f"{name}.html").write_text(f"<p>{name} {{{{ job_id }}}} {{{{ version }}}}</p>")
    (folder / "error.html").write_text("<p>{{ status }} {{ title }} {{ message }}</p>")
    return folder


@pytest.fixture
def make_api(tmp_path, templates):
    clients = []

    def make(engine=None, **overrides):
        # One server per storage: the previous one stops first, as in a restart.
        for client, _ in clients:
            client.app.state.store.stop()
        settings = Settings(storage_dir=tmp_path / "storage", templates_dir=templates, **overrides)
        engine, downloader = engine or FakeEngine(), FakeDownloader()
        translator = FakeTranslator()
        app = create_app(settings, engine=engine, downloader=downloader, translator=translator)
        client = TestClient(app, base_url="http://localhost")
        client.__enter__()
        clients.append((client, engine))
        return Api(client, app, engine, downloader, settings, translator)

    yield make
    for client, engine in clients:
        client.app.state.store.translator.gate.set()
        if isinstance(engine, FakeEngine):
            engine.gate.set()
        client.__exit__(None, None, None)


@pytest.fixture
def api(make_api):
    return make_api()
