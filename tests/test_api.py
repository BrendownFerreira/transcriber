import threading

import pytest
from conftest import wait_for

from transcriber.core.errors import AppError
from transcriber.routers.system import DeviceProbe
from transcriber.services import media

SRT = "1\n00:00:00,000 --> 00:00:02,480\nThe first line.\n\n2\n00:00:02,500 --> 00:00:04,000\n"


def error(response, status, code):
    assert response.status_code == status, response.text
    body = response.json()["error"]
    assert body["code"] == code and body["message"].endswith(".")


# Edit and export


def test_edit_reset_and_export(api):
    job = api.done(name='Résumé "x".mp3')
    base = f"/api/v1/jobs/{job['id']}"
    transcript = api.client.get(f"{base}/transcript").json()

    transcript["segments"][0]["text"] = "Changed."
    saved = api.client.put(f"{base}/transcript", json=transcript).json()
    assert saved["revision"] == 2 and saved["edited"]
    assert saved["segments"][0]["words"] == []
    error(api.client.put(f"{base}/transcript", json=transcript), 409, "revision_conflict")

    saved["segments"][0]["end"] = 0.0
    error(api.client.put(f"{base}/transcript", json=saved), 422, "invalid_timing")
    saved["segments"][0].update(start=3.0, end=3.5)
    error(api.client.put(f"{base}/transcript", json=saved), 422, "invalid_timing")

    restored = api.client.post(f"{base}/transcript/reset").json()
    assert restored["revision"] == 3 and not restored["edited"]
    assert restored["segments"][0]["text"] == "The first line."

    response = api.client.get(f"{base}/export?format=srt")
    assert response.text.startswith(SRT)
    disposition = response.headers["content-disposition"]
    assert disposition.isascii() and disposition.startswith("attachment; filename=")
    assert "filename*=UTF-8''R%C3%A9sum%C3%A9%20x.srt" in disposition
    assert api.client.get(f"{base}/export?format=vtt").text.startswith("WEBVTT\n\n")
    assert api.client.get(f"{base}/export?format=json").json()["revision"] == 3
    error(api.client.get(f"{base}/export?format=exe"), 422, "invalid_request")


def test_reflow_saves_nothing(api):
    job = api.done()
    base = f"/api/v1/jobs/{job['id']}"
    body = api.client.get(f"{base}/transcript").json()
    body.update(max_chars_per_line=6, max_lines=1, max_duration=7)
    cues = api.client.post(f"{base}/transcript/reflow", json=body).json()["segments"]
    assert all(len(c["text"]) <= 6 for c in cues) and len(cues) > 2
    assert api.client.get(f"{base}/transcript").json()["revision"] == 1


# Media and files (findings 1, 6, 7)


def test_media_supports_range(api):
    job = api.done(data=b"0123456789")
    url = f"/api/v1/jobs/{job['id']}/media"
    part = api.client.get(url, headers={"Range": "bytes=2-5"})
    assert part.status_code == 206 and part.content == b"2345"
    assert part.headers["content-type"] == "audio/mpeg"
    assert api.client.get(url).content == b"0123456789"


def test_uploaded_html_is_never_served_as_a_page(api):
    job = api.done(name="page.html", data=b"<script>alert(1)</script>")
    served = api.client.get(f"/api/v1/jobs/{job['id']}/media")
    assert served.headers["content-type"] == "application/octet-stream"
    assert served.headers["x-content-type-options"] == "nosniff"


def test_hostile_upload_name_stays_inside_the_job_folder(api):
    job = api.done(name="..\\..\\evil.mp3")
    assert job["title"] == "evil"
    assert not list(api.settings.storage_dir.parent.glob("evil*"))


PATHS = [
    "C%3A%5CWindows%5Cwin.ini",
    "%2Fetc%2Fpasswd",
    "..%5C..%5Cpyproject.toml",
    "..%2F..%2Fpyproject.toml",
    "%5C%5Cserver%5Cshare",
]
ROUTES = [
    ("get", "/api/v1/jobs/{}"),
    ("patch", "/api/v1/jobs/{}"),
    ("delete", "/api/v1/jobs/{}"),
    ("post", "/api/v1/jobs/{}/cancel"),
    ("post", "/api/v1/jobs/{}/retry"),
    ("get", "/api/v1/jobs/{}/transcript"),
    ("put", "/api/v1/jobs/{}/transcript"),
    ("post", "/api/v1/jobs/{}/transcript/reset"),
    ("post", "/api/v1/jobs/{}/transcript/reflow"),
    ("get", "/api/v1/jobs/{}/export?format=txt"),
    ("get", "/api/v1/jobs/{}/media"),
    ("get", "/jobs/{}"),
    ("get", "/download/{}"),
]
BODIES = {
    "patch": {"title": "x"},
    "put": {"revision": 1, "segments": []},
    "post": {"segments": [], "max_chars_per_line": 42, "max_lines": 2, "max_duration": 7},
}


@pytest.mark.parametrize("path", PATHS)
def test_no_route_takes_a_file_path(api, path):
    for method, route in ROUTES:
        body = {"json": BODIES[method]} if method in BODIES else {}
        response = api.client.request(method, route.format(path), **body)
        assert response.status_code in (404, 405), (method, route, response.text)
        assert "[fonts]" not in response.text and "[project]" not in response.text


def test_unknown_job_is_a_404_everywhere(api):
    error(api.client.get(f"/api/v1/jobs/{'0' * 32}"), 404, "not_found")
    error(api.client.get(f"/api/v1/jobs/{'0' * 32}/media"), 404, "not_found")
    page = api.client.get(f"/jobs/{'0' * 32}")
    assert page.status_code == 404 and "text/html" in page.headers["content-type"]


# Upload limits


def test_upload_limit_removes_the_partial_file(make_api):
    api = make_api(max_upload_mb=1)
    error(api.upload(data=b"x" * (1024 * 1024 + 1)), 413, "file_too_large")

    def chunks():
        yield (b'--b\r\nContent-Disposition: form-data; name="file"; filename="a.mp3"\r\n\r\n')
        for _ in range(40):
            yield b"x" * 65536
        yield b"\r\n--b--\r\n"

    headers = {"content-type": "multipart/form-data; boundary=b"}
    response = api.client.post("/api/v1/jobs", content=chunks(), headers=headers)
    error(response, 413, "file_too_large")
    assert list((api.settings.storage_dir / "jobs").iterdir()) == []


@pytest.mark.parametrize(
    ("kwargs", "status", "code"),
    [
        ({"data": b""}, 422, "empty_file"),
        ({"model": "../../evil"}, 422, "invalid_model"),
        ({"language": "xx"}, 422, "invalid_language"),
        ({"task": "sing"}, 422, "invalid_task"),
    ],
)
def test_bad_uploads_are_refused_and_leave_nothing(api, kwargs, status, code):
    error(api.upload(**kwargs), status, code)
    assert list((api.settings.storage_dir / "jobs").iterdir()) == []


def test_upload_without_a_file(api):
    error(api.client.post("/api/v1/jobs", data={"model": "base"}), 400, "invalid_upload")


# Links (finding 3)


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://videos.example/x",
        "http://127.0.0.1:9/x.mp4",
        "http://[::1]/x",
        "http://[::ffff:127.0.0.1]/x",
        "http://169.254.169.254/latest",
        "http://intranet.example/x",
        "http://no-such-host.invalid/x",
        "not a link",
    ],
)
def test_private_and_odd_links_are_refused(api, url):
    error(api.client.post("/api/v1/jobs/url", json={"url": url}), 422, "url_not_allowed")
    assert api.downloader.calls == []


def test_generic_extractor_is_disabled(tmp_path):
    import yt_dlp

    with yt_dlp.YoutubeDL(media.ydl_options(tmp_path, 1, lambda d: None)) as ydl:
        assert "Generic" not in ydl._ies and "Youtube" in ydl._ies

    with pytest.raises(AppError) as caught:
        media.download("https://videos.example/clip.mp4", tmp_path, lambda f: None, 10**9)
    assert caught.value.code == "unsupported_link"
    assert "videos.example" not in caught.value.message


def test_youtube_link_with_a_list_is_a_single_video(tmp_path):
    import yt_dlp

    url = "https://www.youtube.com/watch?v=BaW_jenozKc&list=PL0123456789abcdef"
    with yt_dlp.YoutubeDL(media.ydl_options(tmp_path, 1, lambda d: None)) as ydl:
        [handler] = [key for key, ie in ydl._ies.items() if ie.suitable(url)][:1]
        assert handler == "Youtube" or handler == "YoutubeTab"
        extractor = ydl.get_info_extractor("YoutubeTab")
        assert extractor._yes_playlist("PL0123456789abcdef", "BaW_jenozKc") is False


@pytest.mark.parametrize(
    ("kind", "code"), [("playlist", "not_a_single_video"), ("video", "download_failed")]
)
def test_download_errors_have_fixed_messages(tmp_path, monkeypatch, kind, code):
    import yt_dlp

    def extract(self, url, download=True):
        if kind == "playlist":
            return {"_type": "playlist", "entries": []}
        raise yt_dlp.utils.DownloadError("ERROR: secret C:/Users/x")

    monkeypatch.setattr(yt_dlp.YoutubeDL, "extract_info", extract)
    with pytest.raises(AppError) as caught:
        media.download("https://videos.example/v", tmp_path, lambda f: None, 10**9)
    assert caught.value.code == code and "secret" not in caught.value.message


# Security


def test_foreign_host_is_refused(api):
    error(api.client.get("/api/v1/jobs", headers={"host": "evil.example"}), 403, "host_not_allowed")
    for host in ("127.0.0.1:8000", "[::1]:8000", "localhost"):
        assert api.client.get("/health", headers={"host": host}).status_code == 200


def test_foreign_origin_cannot_change_anything(api):
    job = api.done()
    url = f"/api/v1/jobs/{job['id']}"
    for origin in ("https://evil.example", "http://localhost:3000", "null"):
        response = api.client.delete(url, headers={"origin": origin})
        error(response, 403, "origin_not_allowed")
    assert api.client.delete(url, headers={"origin": "http://localhost"}).status_code == 204


@pytest.mark.parametrize("headers", [{"origin": "https://evil.example"}, {"host": "evil.example"}])
def test_foreign_websocket_is_refused(api, headers):
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect):
        headers = {"host": "localhost", **headers}
        with api.client.websocket_connect("/api/v1/events", headers=headers):
            pass


@pytest.mark.parametrize("path", ["/", "/library", "/system", "/health", "/api/v1/jobs", "/nope"])
def test_security_headers(api, path):
    headers = api.client.get(path).headers
    policy = headers["content-security-policy"]
    assert "default-src 'self'" in policy and "frame-ancestors 'none'" in policy
    assert "unsafe" not in policy and "http" not in policy
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["referrer-policy"] == "same-origin"


def test_unexpected_errors_are_json_without_details(api, monkeypatch):
    def boom(*args):
        raise RuntimeError("secret")

    monkeypatch.setattr(api.app.state.store, "search", boom)
    response = api.client.get("/api/v1/jobs")
    error(response, 500, "internal_error")
    assert "secret" not in response.text and "content-security-policy" in response.headers


# Pages and system


def test_pages_get_job_id_and_version(api):
    assert api.client.get("/").text == "<p>index None 1.0.0</p>"
    job = api.done()
    assert api.client.get(f"/jobs/{job['id']}").text == f"<p>job {job['id']} 1.0.0</p>"
    moved = api.client.get("/history", follow_redirects=False)
    assert moved.headers["location"] == "/library"
    missing = api.client.get("/nope")
    assert missing.status_code == 404 and missing.text.startswith("<p>404 Not Found")
    error(api.client.get("/api/v1/nope"), 404, "not_found")


def test_shipped_templates_render(make_api, tmp_path):
    from transcriber.core.config import PACKAGE_DIR, Settings

    api = make_api()
    api.app.state.templates.env.loader.searchpath = [str(Settings().templates_dir)]
    assert Settings().templates_dir == PACKAGE_DIR / "templates"
    job = api.done()
    for path in ("/", "/library", f"/jobs/{job['id']}", "/system", "/nope"):
        assert "<html" in api.client.get(path).text.lower(), path


def test_api_reference_is_offline(api):
    page = api.client.get("/docs")
    assert "/api/v1/jobs/{job_id}/export" in page.text and "<script" not in page.text
    assert api.client.get("/api/v1/openapi.json").status_code == 200


def test_system(api):
    body = api.client.get("/api/v1/system").json()
    assert set(body) == {
        "version", "device", "device_name", "engine", "engines", "models", "default_model",
        "languages", "max_upload_mb",
        "storage", "queue", "key_required", "translation",
    }  # fmt: skip
    assert body["default_model"] == "base" and body["max_upload_mb"] == 4096
    assert set(body["models"][0]) == {"id", "label", "size_mb", "downloaded"}
    assert {"code": "pt", "name": "Portuguese"} in body["languages"]


# Events (findings 7, 8)


def test_events_reach_every_client(api):
    with api.events() as one:
        with api.events() as two:
            wait_for(lambda: len(api.app.state.hub.clients) == 2)
            job_id = api.upload().json()["id"]
            for socket in (one, two):
                seen = []
                while not seen or seen[-1]["status"] != "completed":
                    seen.append(socket.receive_json()["job"])
                assert {50, 90} <= {j["progress"] for j in seen}
                assert "loading_model" in {j["stage"] for j in seen}
    wait_for(lambda: not api.app.state.hub.clients)
    with api.events() as socket:
        wait_for(lambda: api.app.state.hub.clients)
        api.client.delete(f"/api/v1/jobs/{job_id}")
        assert socket.receive_json() == {"type": "deleted", "id": job_id}


def test_system_reports_storage_and_does_not_wait_for_a_slow_device(api):
    gate = threading.Event()

    class SlowEngine:
        def describe_device(self):
            gate.wait(5)
            return "cuda", "Slow GPU"

    probe = DeviceProbe(SlowEngine())
    assert probe.result(wait=0.05) == (None, None)
    gate.set()
    assert probe.result() == ("cuda", "Slow GPU")

    (api.app.state.store.storage.root / "x").mkdir()
    (api.app.state.store.storage.root / "x" / "media.bin").write_bytes(b"12345")
    storage = api.client.get("/api/v1/system").json()["storage"]
    assert storage["used_bytes"] == 5 and storage["free_bytes"] > 0


def test_static_files_are_revalidated(api):
    assert api.client.get("/static/js/api.js").headers["cache-control"] == "no-cache"
