"""What other systems rely on: the key, callbacks, repeated uploads and limits."""

import hashlib
import hmac
import json
import os
import runpy
import shutil
import socket
import sys
import threading
import time
from collections import namedtuple
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
import uvicorn
from conftest import wait_for
from starlette.websockets import WebSocketDisconnect
from test_cleanup import clean

from transcriber.core.config import PACKAGE_DIR, Settings
from transcriber.services import callbacks, subtitles

KEY = "a-key-with-enough-letters"
SECRET = "a-secret-with-enough-letters"
EXAMPLE = Path(__file__).parents[1] / "examples" / "send_and_receive.py"
BEARER = {"Authorization": f"Bearer {KEY}"}


class Receiver:
    """A system that is called back; answers with each status in turn, then with 204."""

    def __init__(self, *statuses, location=None):
        self.requests, answers = [], list(statuses)

        class Handler(BaseHTTPRequestHandler):
            def do_POST(handler):
                body = handler.rfile.read(int(handler.headers["Content-Length"]))
                self.requests.append((handler.path, dict(handler.headers), body))
                handler.send_response(answers.pop(0) if answers else 204)
                if location:
                    handler.send_header("Location", location)
                handler.end_headers()

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()

    def events(self):
        return [json.loads(body) for _, _, body in self.requests]


@pytest.fixture
def receive():
    made = []

    def make(*args, **kwargs):
        made.append(Receiver(*args, **kwargs))
        return made[-1]

    yield make
    for receiver in made:
        receiver.server.shutdown()
        receiver.server.server_close()


@pytest.fixture
def hooked(make_api, monkeypatch):
    monkeypatch.setattr(callbacks, "WAITS", (0.01, 0.01, 0.01, 0.01))
    return make_api(webhook_hosts=("127.0.0.1",), webhook_secret=SECRET)


def callback(api, job_id):
    return api.job(job_id)["callback"]


def ended(api, job_id):
    return wait_for(lambda: callback(api, job_id)["status"] in ("delivered", "failed"))


# Key


def test_without_a_key_nothing_changes(api):
    assert api.client.get("/api/v1/jobs").status_code == 200
    assert api.client.get("/api/v1/system").json()["key_required"] is False
    assert api.client.post("/api/v1/session", json={"key": "x"}).headers.get("set-cookie") is None


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer wrong"},
        {"Authorization": KEY},
        {"Authorization": f"Basic {KEY}"},
        {"Authorization": "Bearer é".encode("latin-1")},
        {"Cookie": f"transcriber_session={KEY}"},
        {"Cookie": "transcriber_session="},
    ],
)
def test_the_whole_api_asks_for_the_key(make_api, headers):
    api = make_api(api_key=KEY)
    paths = api.client.get("/api/v1/openapi.json", headers=BEARER).json()["paths"]
    for path, methods in paths.items():
        if path == "/api/v1/session":
            continue
        for method in methods:
            url = path.replace("{job_id}", "x").replace("{model_id}", "x")
            response = api.client.request(method, url, headers=headers)
            assert response.status_code == 401, (method, path)
            assert response.json()["error"]["code"] == "key_required"
            assert response.headers["www-authenticate"] == "Bearer"
    assert api.client.get("/api/v1/openapi.json", headers=headers).status_code == 401
    with pytest.raises(WebSocketDisconnect), api.events():
        pass


def test_the_key_opens_the_api_and_the_pages_stay_open(make_api):
    api = make_api(api_key=KEY)
    assert api.client.get("/api/v1/jobs", headers=BEARER).status_code == 200
    for page in ("/", "/key", "/health"):
        assert api.client.get(page).status_code == 200


def test_the_browser_trades_the_key_for_a_cookie(make_api):
    api = make_api(api_key=KEY)
    wrong = api.client.post("/api/v1/session", json={"key": "wrong"})
    assert wrong.status_code == 401 and wrong.json()["error"]["code"] == "wrong_key"
    cookie = api.client.post("/api/v1/session", json={"key": KEY}).headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie and KEY not in cookie
    assert api.client.get("/api/v1/jobs").status_code == 200
    foreign = {"Origin": "http://evil.example"}
    assert api.client.post("/api/v1/cleanup", json={}, headers=foreign).status_code == 403
    api.client.delete("/api/v1/session")
    assert api.client.get("/api/v1/jobs").status_code == 401


def test_a_new_key_ends_the_old_cookies(make_api):
    old = make_api(api_key=KEY)
    old.client.post("/api/v1/session", json={"key": KEY})
    cookie = old.client.cookies["transcriber_session"]
    new = make_api(api_key=KEY + "2")
    headers = {"Cookie": f"transcriber_session={cookie}"}
    assert new.client.get("/api/v1/jobs", headers=headers).status_code == 401


@pytest.mark.parametrize(
    "values",
    [
        {"api_key": "short"},
        {"api_key": "ã" * 20},
        {"max_queue": -1},
        {"webhook_hosts": ("app",)},
        {"webhook_hosts": ("app",), "webhook_secret": "short"},
    ],
)
def test_weak_settings_are_refused_and_secrets_are_not_printed(tmp_path, values):
    with pytest.raises(ValueError) as error:
        Settings(storage_dir=tmp_path, **values)
    assert "short" not in str(error.value)
    shown = repr(Settings(storage_dir=tmp_path, api_key=KEY, webhook_secret=SECRET))
    assert KEY not in shown and SECRET not in shown


# Callbacks


@pytest.mark.parametrize(
    ("url", "allowed"),
    [
        ("http://app/done", True),
        ("https://APP:8443/done?x=1", True),
        ("http://api.example:9000/", True),
        ("http://api.example/", False),
        ("http://[::1]:5/", True),
        ("http://app.evil.example/", False),
        ("http://app@evil.example/", False),
        ("http://user:pass@app/", False),
        ("http://evil.example\\@app/", False),
        ("http://app/a b", False),
        ("http://app/\r\nX: y", False),
        ("ftp://app/", False),
        ("//app/", False),
        ("http://app:99999/", False),
        ("http://", False),
        ("http://127.0.0.1/", False),
    ],
)
def test_only_listed_hosts_are_called(url, allowed):
    assert callbacks.is_allowed(url, ("app", "api.example:9000", "[::1]")) is allowed


def test_a_callback_is_refused_when_off_or_not_listed(make_api, hooked):
    refused = hooked.upload(callback_url="http://other.example/")
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "callback_not_allowed"
    assert list((hooked.settings.storage_dir / "jobs").iterdir()) == []
    off = make_api()
    body = {"url": "https://videos.example/v", "callback_url": "http://127.0.0.1/"}
    assert off.client.post("/api/v1/jobs/url", json=body).status_code == 422


def test_a_finished_job_calls_back_once_with_a_signature(hooked, receive):
    receiver = receive()
    job = hooked.done(callback_url=f"{receiver.url}/done?x=1")
    ended(hooked, job["id"])
    time.sleep(0.05)
    ((path, headers, body),) = receiver.requests
    event = json.loads(body)
    assert path == "/done?x=1" and event["event"] == "job.completed"
    assert event["job"]["id"] == job["id"] and event["job"]["status"] == "completed"
    assert event["id"] == headers["X-Transcriber-Delivery"]
    signed = f"{event['id']}.{headers['X-Transcriber-Timestamp']}.".encode() + body
    expected = "sha256=" + hmac.new(SECRET.encode(), signed, hashlib.sha256).hexdigest()
    assert headers["X-Transcriber-Signature"] == expected
    assert callback(hooked, job["id"]) == {"status": "delivered", "attempts": 1}
    assert receiver.url not in json.dumps(hooked.client.get("/api/v1/jobs").json())


def test_failure_cancel_and_retry_call_back_too(hooked, receive):
    receiver = receive()
    hooked.engine.error = RuntimeError("x")
    failed = hooked.upload(callback_url=receiver.url).json()["id"]
    hooked.wait(failed, "failed")
    ended(hooked, failed)
    hooked.engine.error = None
    hooked.client.post(f"/api/v1/jobs/{failed}/retry")
    wait_for(lambda: len(receiver.requests) == 2)
    hooked.engine.gate.clear()
    hooked.engine.started.clear()
    other = hooked.upload(callback_url=receiver.url).json()["id"]
    assert hooked.engine.started.wait(5)
    hooked.client.post(f"/api/v1/jobs/{other}/cancel")
    wait_for(lambda: len(receiver.requests) == 3)
    events = receiver.events()
    assert [e["event"] for e in events] == ["job.failed", "job.completed", "job.cancelled"]
    assert len({e["id"] for e in events}) == 3


def test_a_callback_is_tried_five_times_with_the_same_id(hooked, receive):
    receiver = receive(500, 500, 404, 500, 503)
    job = hooked.done(callback_url=receiver.url)
    ended(hooked, job["id"])
    assert callback(hooked, job["id"]) == {"status": "failed", "attempts": 5}
    assert len({e["id"] for e in receiver.events()}) == 1


def test_a_redirect_is_not_followed(hooked, receive):
    target = receive()
    receiver = receive(302, 307, 308, 301, 303, location=target.url)
    job = hooked.done(callback_url=receiver.url)
    ended(hooked, job["id"])
    assert callback(hooked, job["id"])["status"] == "failed" and target.requests == []


def test_a_pending_callback_survives_a_restart_and_the_cleanup(make_api, receive, monkeypatch):
    settings = {"webhook_hosts": ("127.0.0.1",), "webhook_secret": SECRET}
    receiver = receive(500)
    first = make_api(**settings)
    job = first.done(callback_url=receiver.url)
    wait_for(lambda: callback(first, job["id"])["attempts"] == 1)
    assert clean(first, job_days=0, dry_run=False)["jobs"] == 0
    first.app.state.store.stop()
    path = first.settings.storage_dir / "jobs" / job["id"] / "job.json"
    record = json.loads(path.read_text("utf-8"))
    record["callback"]["next_at"] = time.time() + 10**9  # as if the clock had moved back
    path.write_text(json.dumps(record), "utf-8")
    second = make_api(**settings)
    ended(second, job["id"])
    assert len(receiver.requests) == 2
    assert clean(second, job_days=0, dry_run=False)["jobs"] == 1


def test_a_host_taken_off_the_list_is_not_called(make_api, receive):
    receiver = receive(500)
    first = make_api(webhook_hosts=("127.0.0.1",), webhook_secret=SECRET)
    job = first.done(callback_url=receiver.url)
    wait_for(lambda: callback(first, job["id"])["attempts"] == 1)
    first.app.state.store.stop()
    path = first.settings.storage_dir / "jobs" / job["id"] / "job.json"
    record = json.loads(path.read_text("utf-8"))
    record["callback"]["next_at"] = 0
    path.write_text(json.dumps(record), "utf-8")
    second = make_api()
    ended(second, job["id"])
    assert callback(second, job["id"])["status"] == "failed" and len(receiver.requests) == 1


@pytest.mark.parametrize(
    "broken", ["x", [], {"url": 1}, {"url": "u", "status": "pending", "attempts": 0}]
)
def test_a_broken_callback_does_not_stop_the_app(make_api, broken):
    api = make_api()
    job = api.done()
    api.app.state.store.stop()
    path = api.settings.storage_dir / "jobs" / job["id"] / "job.json"
    path.write_text(json.dumps({**json.loads(path.read_text("utf-8")), "callback": broken}))
    again = make_api()
    assert again.job(job["id"])["callback"] in (None, [])
    assert again.client.get("/api/v1/jobs").json()["total"] == 1


# Repeated uploads and limits


def test_the_same_key_returns_the_same_job(api):
    headers = {"Idempotency-Key": "order-42"}
    files = {"file": ("a.mp3", b"x")}
    first = api.client.post("/api/v1/jobs", files=files, headers=headers).json()
    api.wait(first["id"])
    again = api.client.post("/api/v1/jobs", files=files, headers=headers)
    assert again.status_code == 202 and again.json()["id"] == first["id"]
    body = {"url": "https://videos.example/v"}
    assert (
        api.client.post("/api/v1/jobs/url", json=body, headers=headers).json()["id"]
        == (first["id"])
    )
    assert api.client.get("/api/v1/jobs").json()["total"] == 1
    api.client.delete(f"/api/v1/jobs/{first['id']}")
    third = api.client.post("/api/v1/jobs", files=files, headers=headers).json()
    assert third["id"] != first["id"]


def test_a_key_in_use_is_refused_and_a_failed_upload_frees_it(api):
    headers = {"Idempotency-Key": "k"}
    bad = api.client.post("/api/v1/jobs", files={"file": ("a.mp3", b"")}, headers=headers)
    assert bad.status_code == 422
    store = api.app.state.store
    assert store.claim("k") is None
    busy = api.client.post("/api/v1/jobs", files={"file": ("a.mp3", b"x")}, headers=headers)
    assert busy.status_code == 409 and busy.json()["error"]["code"] == "still_arriving"
    store.release("k")
    good = api.client.post("/api/v1/jobs", files={"file": ("a.mp3", b"x")}, headers=headers)
    assert good.status_code == 202


def test_a_full_queue_answers_429(make_api):
    api = make_api(max_queue=1)
    api.engine.gate.clear()
    api.upload()
    assert api.engine.started.wait(5)
    headers = {"Idempotency-Key": "k"}
    files = {"file": ("a.mp3", b"x")}
    waiting = api.client.post("/api/v1/jobs", files=files, headers=headers).json()
    full = api.upload()
    assert full.status_code == 429 and full.headers["retry-after"] == "30"
    assert api.client.get("/api/v1/system").json()["queue"] == {
        "waiting": 1,
        "running": True,
        "limit": 1,
    }
    again = api.client.post("/api/v1/jobs", files=files, headers=headers)
    assert again.json()["id"] == waiting["id"]  # not new work
    assert len(list((api.settings.storage_dir / "jobs").iterdir())) == 2


def test_a_full_disk_is_refused_before_and_during_the_upload(api, monkeypatch):
    usage = namedtuple("usage", "total used free")
    with monkeypatch.context() as patched:
        patched.setattr(shutil, "disk_usage", lambda path: usage(1, 1, 1000))
        assert api.upload().status_code == 507
        body = {"url": "https://videos.example/v"}
        assert api.client.post("/api/v1/jobs/url", json=body).status_code == 507

    def full(self, data):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("transcriber.routers.uploads.Upload._data", full)
    response = api.upload()
    assert response.status_code == 507 and response.json()["error"]["code"] == "storage_full"
    assert list((api.settings.storage_dir / "jobs").iterdir()) == []


def test_the_disk_keeps_its_reserve_when_the_size_is_not_declared(api, monkeypatch):
    usage = namedtuple("usage", "total used free")
    free = iter([10**12])  # room at first, and then something fills the disk
    monkeypatch.setattr(shutil, "disk_usage", lambda path: usage(1, 1, next(free, 1000)))
    head = b'--b\r\nContent-Disposition: form-data; name="file"; filename="a.mp3"\r\n\r\n'

    def body():
        yield head
        for _ in range(20):
            yield b"x" * 1024 * 1024
        yield b"\r\n--b--\r\n"

    headers = {"Content-Type": "multipart/form-data; boundary=b"}
    response = api.client.post("/api/v1/jobs", content=body(), headers=headers)
    assert response.status_code == 507
    assert list((api.settings.storage_dir / "jobs").iterdir()) == []


def test_a_retry_respects_the_queue_limit(make_api):
    api = make_api(max_queue=1)
    api.engine.error = RuntimeError("x")
    failed = api.upload().json()["id"]
    api.wait(failed, "failed")
    api.engine.error = None
    api.engine.gate.clear()
    api.engine.started.clear()
    api.upload()
    assert api.engine.started.wait(5)
    api.upload()
    assert api.client.post(f"/api/v1/jobs/{failed}/retry").status_code == 429
    assert api.job(failed)["status"] == "failed"


@pytest.mark.parametrize("length", ["-1", "x", "1048577", None])
def test_the_example_refuses_a_body_without_a_sane_length(length):
    example = runpy.run_path(str(EXAMPLE))
    server, received, _ = example["listen"](0, SECRET)
    try:
        with socket.create_connection(("127.0.0.1", server.server_port), timeout=2) as client:
            line = "" if length is None else f"Content-Length: {length}\r\n"
            client.sendall(f"POST / HTTP/1.1\r\nHost: x\r\n{line}\r\n".encode())
            assert b" 400 " in client.recv(100)
    finally:
        server.shutdown()
        server.server_close()
    assert received == {}


def test_turbo_does_not_translate(api):
    response = api.upload(model="large-v3-turbo", task="translate")
    assert response.status_code == 422 and response.json()["error"]["code"] == "invalid_model"


def test_ready_subtitles_leave_the_transcript_as_it_is(api):
    job_id = api.done()["id"]
    base = f"/api/v1/jobs/{job_id}"
    before = api.client.get(f"{base}/transcript").json()
    plain = api.client.get(f"{base}/export?format=srt").text
    shorts = api.client.get(f"{base}/export?format=srt&preset=shorts")
    assert shorts.status_code == 200 and "The first line." in shorts.text
    for line in shorts.text.splitlines():
        assert "-->" in line or len(line) <= 18
    assert api.client.get(f"{base}/export?format=srt").text == plain
    assert api.client.get(f"{base}/transcript").json() == before
    assert api.client.get(f"{base}/export?format=txt&preset=shorts").status_code == 422


def test_the_editor_offers_the_same_presets():
    page = (PACKAGE_DIR / "templates" / "job.html").read_text("utf-8")
    for preset in subtitles.PRESETS.values():
        assert f'value="{" ".join(map(str, preset))}"' in page


# The example, over a real connection


@pytest.mark.parametrize("key", ["", KEY])
def test_the_example_sends_is_called_back_and_saves_subtitles(make_api, monkeypatch, tmp_path, key):
    api = make_api(webhook_hosts=("127.0.0.1",), webhook_secret=SECRET, api_key=key)
    sockets = [socket.create_server(("127.0.0.1", 0)) for _ in range(2)]
    port = sockets[1].getsockname()[1]
    sockets[1].close()
    config = uvicorn.Config(api.app, lifespan="off", log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, kwargs={"sockets": sockets[:1]})
    thread.start()
    media = tmp_path / "talk.mp3"
    media.write_bytes(b"x" * 3_000_000)
    monkeypatch.setitem(os.environ, "WEBHOOK_SECRET", SECRET)
    monkeypatch.setitem(os.environ, "API_KEY", key)
    address = f"http://127.0.0.1:{sockets[0].getsockname()[1]}/api/v1"
    arguments = [str(media), "--api", address, "--port", str(port), "--wait", "10"]
    arguments += ["--callback", f"http://127.0.0.1:{port}/done"]
    monkeypatch.setattr(sys, "argv", [str(EXAMPLE), *arguments])
    try:
        runpy.run_path(str(EXAMPLE), run_name="__main__")
    finally:
        server.should_exit = True
        thread.join(5)
    assert "The first line." in media.with_suffix(".srt").read_text("utf-8")
    assert api.engine.seen == [b"x" * 3_000_000]
