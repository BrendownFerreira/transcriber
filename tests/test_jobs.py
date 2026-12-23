from conftest import FakeEngine, wait_for

from transcriber.core.errors import AppError

SHAPE = {
    "id", "title", "source", "status", "progress", "stage", "queue_position", "options",
    "language", "duration", "media", "timed", "segment_count", "created_at", "finished_at",
    "error", "callback", "keep", "translations", "media_expires_at", "expires_at",
}  # fmt: skip


def test_upload_becomes_a_completed_job_with_the_whole_transcript(api):
    response = api.upload("会议记录.mp3")
    assert response.status_code == 202
    job = api.wait(response.json()["id"])

    assert set(job) == SHAPE
    assert job["title"] == "会议记录"
    assert job["progress"] == 100 and job["stage"] == "done" and job["error"] is None
    assert job["media"] == {"kind": "audio", "available": True}
    assert job["options"] == {
        "language": None,
        "model": "base",
        "task": "transcribe",
        "target_language": None,
    }
    transcript = api.client.get(f"/api/v1/jobs/{job['id']}/transcript").json()
    assert transcript["revision"] == 1 and transcript["timed"] and not transcript["edited"]
    assert [s["text"] for s in transcript["segments"]] == ["The first line.", "Second line."]
    assert transcript["segments"][0]["words"][0] == {"start": 0.0, "end": 0.4, "text": "The"}


def test_one_job_runs_at_a_time(api):
    api.engine.gate.clear()
    ids = [api.upload().json()["id"] for _ in range(4)]
    api.engine.started.wait(5)

    jobs = [api.job(i) for i in ids]
    assert [j["status"] for j in jobs] == ["transcribing", "queued", "queued", "queued"]
    assert [j["queue_position"] for j in jobs] == [None, 1, 2, 3]
    api.engine.gate.set()
    for job_id in ids:
        api.wait(job_id)
    assert api.engine.peak == 1


def test_cancel_running_and_queued_then_retry(api):
    api.engine.gate.clear()
    first, second = (api.upload().json()["id"] for _ in range(2))
    api.engine.started.wait(5)

    assert api.client.post(f"/api/v1/jobs/{second}/cancel").json()["status"] == "cancelled"
    assert api.client.post(f"/api/v1/jobs/{first}/cancel").json()["status"] == "cancelled"
    assert api.client.post(f"/api/v1/jobs/{first}/cancel").status_code == 409
    wait_for(lambda: api.engine.active == 0)
    assert api.job(first)["status"] == "cancelled"

    api.engine.gate.set()
    assert api.client.post(f"/api/v1/jobs/{first}/retry").json()["status"] == "queued"
    api.wait(first)
    assert api.client.post(f"/api/v1/jobs/{first}/retry").status_code == 409
    assert api.job(second)["status"] == "cancelled"


def test_failure_has_a_code_and_can_be_retried(api):
    api.engine.error = RuntimeError("secret detail C:/x")
    job = api.wait(api.upload().json()["id"], "failed")
    assert job["error"]["code"] == "transcription_failed"
    assert "secret" not in job["error"]["message"]

    api.engine.error = None
    api.client.post(f"/api/v1/jobs/{job['id']}/retry")
    assert api.wait(job["id"])["error"] is None


def test_link_job_retries_after_its_media_is_gone(api):
    api.downloader.error = AppError("download_failed", "No.")
    url = "https://videos.example/watch?v=1"
    job_id = api.client.post("/api/v1/jobs/url", json={"url": url}).json()["id"]
    assert api.wait(job_id, "failed")["error"]["code"] == "download_failed"

    api.downloader.error = None
    api.client.post(f"/api/v1/jobs/{job_id}/retry")
    job = api.wait(job_id)
    assert job["title"] == "A video" and job["source"] == {"type": "url", "url": url}

    (api.settings.storage_dir / "jobs" / job_id / "media.m4a").unlink()
    record = api.app.state.store.records[job_id]
    record["status"] = "cancelled"
    assert api.client.post(f"/api/v1/jobs/{job_id}/retry").status_code == 200
    assert api.wait(job_id)["media"]["available"]
    assert len(api.downloader.calls) == 3


def test_a_job_interrupted_twice_fails_and_the_queue_goes_on(make_api):
    first = make_api()
    first.engine.gate.clear()
    running, queued = (first.upload().json()["id"] for _ in range(2))
    first.engine.started.wait(5)
    first.app.state.store.stop()

    engine = FakeEngine()
    engine.gate.clear()
    second = make_api(engine=engine)
    assert engine.started.wait(5)
    assert second.job(running)["status"] == "transcribing"  # again, and before the other
    assert second.job(queued)["queue_position"] == 1
    second.app.state.store.stop()

    third = make_api()
    assert third.job(running)["error"]["code"] == "interrupted"
    third.wait(queued)
    third.client.post(f"/api/v1/jobs/{running}/retry")
    third.wait(running)


def test_a_job_interrupted_once_ends_by_itself(make_api):
    first = make_api()
    first.engine.gate.clear()
    job_id = first.upload().json()["id"]
    first.engine.started.wait(5)
    first.app.state.store.stop()
    assert make_api().wait(job_id)["error"] is None


def test_delete_running_job_removes_its_files(api):
    api.engine.gate.clear()
    job_id = api.upload().json()["id"]
    api.engine.started.wait(5)
    assert api.client.delete(f"/api/v1/jobs/{job_id}").status_code == 204
    wait_for(lambda: not (api.settings.storage_dir / "jobs" / job_id).exists())
    assert api.client.get(f"/api/v1/jobs/{job_id}").status_code == 404


def test_list_search_filter_rename_and_paging(api):
    one = api.done(name="alpha.mp3")
    api.done(name="beta.mp3")

    listing = api.client.get("/api/v1/jobs").json()
    assert listing["total"] == 2 and listing["items"][0]["title"] == "beta"
    assert api.client.get("/api/v1/jobs", params={"q": "ALP"}).json()["total"] == 1
    assert api.client.get("/api/v1/jobs", params={"status": "failed"}).json()["total"] == 0
    page = api.client.get("/api/v1/jobs", params={"limit": 1, "offset": 1}).json()
    assert [j["id"] for j in page["items"]] == [one["id"]]

    renamed = api.client.patch(f"/api/v1/jobs/{one['id']}", json={"title": " Gamma "}).json()
    assert renamed["title"] == "Gamma"
    bad = api.client.patch(f"/api/v1/jobs/{one['id']}", json={"title": "  "})
    assert bad.status_code == 422


def test_legacy_text_files_are_listed_and_never_changed(tmp_path, make_api):
    folder = tmp_path / "storage" / "transcriptions"
    folder.mkdir(parents=True)
    old = folder / "Old_talk.txt"
    old.write_text("Some old words.", encoding="utf-8")

    api = make_api()
    [job] = api.client.get("/api/v1/jobs").json()["items"]
    assert job["status"] == "completed" and not job["timed"] and job["source"]["type"] == "legacy"
    assert len(job["id"]) == 32 and job["media"]["available"] is False
    base = f"/api/v1/jobs/{job['id']}"
    transcript = api.client.get(f"{base}/transcript").json()
    assert transcript["segments"][0]["text"] == "Some old words."
    assert api.client.get(f"{base}/export?format=srt").json()["error"]["code"] == "not_timed"
    assert api.client.get(f"{base}/export?format=txt").text == "Some old words.\n"

    transcript["segments"][0]["text"] = "Fixed words."
    saved = api.client.put(f"{base}/transcript", json=transcript)
    assert saved.status_code == 200 and saved.json()["revision"] == 2
    assert api.client.get(f"{base}/export?format=txt").text == "Fixed words.\n"
    assert api.client.post(f"{base}/transcript/reset").json()["segments"][0]["text"] == (
        "Some old words."
    )

    assert api.client.delete(base).status_code == 204
    assert old.read_text(encoding="utf-8") == "Some old words."
    assert make_api().client.get("/api/v1/jobs").json()["total"] == 0
