import json
import time

import pytest
from conftest import wait_for

from transcriber.core.config import FOREVER, Settings
from transcriber.services import engine as engines
from transcriber.services.cleanup import DAY, expiry
from transcriber.services.storage import now

T = 1_800_000_000
NEVER = (FOREVER, 0)


def record(status="completed", **extra):
    return {"status": status, "finished_at": now(T), **extra}


@pytest.mark.parametrize(
    ("job", "media_rule", "job_rule", "expected"),
    [
        (record(), NEVER, NEVER, (None, None)),
        (record(), (7, 0), (30, 0), (T + 7 * DAY, T + 30 * DAY)),
        # A rule that began later counts from its own start.
        (record(), (7, T + 100), NEVER, (T + 100 + 7 * DAY, None)),
        (record(), (0, T - 1), NEVER, (T, None)),
        (record(), (0, T + 1), NEVER, (None, None)),
        (record("failed"), (0, 0), NEVER, (T + DAY, None)),
        (record("cancelled"), (0, 0), NEVER, (T + DAY, None)),
        (record("queued"), (0, 0), (1, 0), (None, None)),
        (record("transcribing"), (0, 0), (1, 0), (None, None)),
        (record(keep=True), (0, 0), (1, 0), (None, None)),
        (record(edited=True), (1, 0), (1, 0), (T + DAY, None)),
        (record(legacy_file="old.txt"), (0, 0), (1, 0), (None, None)),
        # What the job brought wins, in both directions.
        (record(retention={"media_days": 0}), NEVER, (1, 0), (T, T + DAY)),
        (record(retention={"job_days": FOREVER}), (1, 0), (1, 0), (T + DAY, None)),
    ],
)
def test_expiry(job, media_rule, job_rule, expected):
    assert expiry(job, media_rule, job_rule) == expected


def age(api, job_id, days):
    store = api.app.state.store
    with store.lock:
        store._commit(store.records[job_id], finished_at=now(time.time() - days * DAY))


def patch(api, **changes):
    response = api.client.patch("/api/v1/settings", json=changes)
    assert response.status_code == 200, response.text
    return response.json()


def clean(api, **body):
    return api.client.post("/api/v1/cleanup", json=body).json()


def test_by_default_nothing_expires(api):
    job = api.done()
    assert not (job["keep"] or job["media_expires_at"] or job["expires_at"])
    age(api, job["id"], 5000)
    api.app.state.store._tidy()
    assert api.job(job["id"])["media"]["available"]
    assert not (api.settings.storage_dir / "settings.json").exists()


def test_a_new_rule_removes_nothing_at_once(api):
    job = api.done()
    age(api, job["id"], 100)
    patch(api, media_days=7, job_days=30)
    api.app.state.store._tidy()
    seen = api.job(job["id"])
    assert seen["media"]["available"] and seen["media_expires_at"] > now()
    assert seen["expires_at"] > seen["media_expires_at"]


def test_rules_remove_what_is_due(api, monkeypatch):
    first, kept, edited = (api.done(name=f"{n}.mp3")["id"] for n in "abc")
    api.client.patch(f"/api/v1/jobs/{kept}", json={"keep": True})
    base = f"/api/v1/jobs/{edited}/transcript"
    transcript = api.client.get(base).json()
    assert api.client.put(base, json=transcript).status_code == 200
    patch(api, media_days=7, job_days=30)

    later = time.time() + 8 * DAY
    monkeypatch.setattr("time.time", lambda: later)
    api.app.state.store._tidy()
    assert not api.job(first)["media"]["available"]
    assert api.client.get(f"/api/v1/jobs/{first}/export?format=txt").status_code == 200
    assert api.job(kept)["media"]["available"]

    monkeypatch.setattr("time.time", lambda: later + 30 * DAY)
    api.app.state.store._tidy()
    assert api.client.get(f"/api/v1/jobs/{first}").status_code == 404
    assert not (api.settings.storage_dir / "jobs" / first).exists()
    assert api.job(kept)["media"]["available"]
    assert api.job(edited)["status"] == "completed" and not api.job(edited)["media"]["available"]


def test_text_edited_by_an_older_version_is_protected(api):
    job = api.done()
    path = api.settings.storage_dir / "jobs" / job["id"] / "transcript.json"
    path.write_text(json.dumps({**json.loads(path.read_text("utf-8")), "edited": True}), "utf-8")
    assert clean(api, job_days=0, dry_run=False)["jobs"] == 0
    path.write_text("broken", "utf-8")
    assert clean(api, job_days=0, dry_run=False)["jobs"] == 0
    assert api.job(job["id"])["id"] == job["id"]


def test_a_job_brings_its_own_rule(api):
    job = api.done(media_days="0")
    wait_for(lambda: not api.job(job["id"])["media"]["available"])
    assert api.client.get(f"/api/v1/jobs/{job['id']}/transcript").status_code == 200

    body = {"url": "https://videos.example/v", "media_days": 3, "job_days": "forever"}
    link = api.wait(api.client.post("/api/v1/jobs/url", json=body).json()["id"])
    assert link["media_expires_at"] and link["expires_at"] is None


@pytest.mark.parametrize("value", ["-1", "1.5", "never", "9" * 5000, "0000009999999999999", "٣"])
def test_a_bad_rule_is_refused_and_leaves_no_file(api, value):
    response = api.upload(media_days=value)
    assert response.status_code == 422 and list((api.settings.storage_dir / "jobs").iterdir()) == []


def test_failed_media_waits_for_a_retry(api):
    api.engine.error = RuntimeError("x")
    job = api.wait(api.upload(media_days="0").json()["id"], "failed")
    api.app.state.store._tidy()
    assert api.job(job["id"])["media"]["available"]
    api.engine.error = None
    api.client.post(f"/api/v1/jobs/{job['id']}/retry")
    api.wait(job["id"])


def test_clean_now_previews_and_then_removes(api):
    old, new = api.done(data=b"x" * 1000)["id"], api.done(data=b"y" * 500)["id"]
    age(api, old, 10)
    assert clean(api, media_days=5) == {"jobs": 0, "media": 1, "bytes": 1000, "dry_run": True}
    assert api.job(old)["media"]["available"]
    assert clean(api, media_days=5, dry_run=False)["bytes"] == 1000
    assert not api.job(old)["media"]["available"] and api.job(new)["media"]["available"]
    assert clean(api)["jobs"] == 0
    assert clean(api, job_days=0, dry_run=False)["jobs"] == 2


def test_unfinished_jobs_are_never_cleaned(api):
    api.engine.gate.clear()
    ids = [api.upload().json()["id"] for _ in range(2)]
    api.engine.started.wait(5)
    assert clean(api, media_days=0, job_days=0, dry_run=False)["jobs"] == 0
    api.engine.gate.set()
    for job_id in ids:
        api.wait(job_id)


def test_media_in_use_is_removed_on_a_later_pass(api, monkeypatch):
    job = api.done()

    def in_use(*args, **kwargs):
        raise PermissionError

    with monkeypatch.context() as patched:
        patched.setattr("pathlib.Path.unlink", in_use)
        assert clean(api, media_days=0, dry_run=False)["media"] == 0
    assert api.job(job["id"])["media"]["available"]
    assert clean(api, media_days=0, dry_run=False)["media"] == 1


def test_settings_survive_a_restart_and_keep_their_start(make_api):
    api = make_api()
    values = patch(api, media_days=7, default_model="small", model_idle_minutes=0)["values"]
    started = api.app.state.store.preferences.rule("media_days")
    again = make_api()
    assert again.client.get("/api/v1/settings").json() == {"values": values, "locked": []}
    assert again.app.state.store.preferences.rule("media_days") == started
    assert again.client.get("/api/v1/system").json()["default_model"] == "small"


def test_the_environment_wins_and_locks(make_api, monkeypatch):
    patch(make_api(), media_days=7)
    monkeypatch.setenv("KEEP_MEDIA_DAYS", "forever")
    monkeypatch.setenv("KEEP_JOB_DAYS", "90")
    env = Settings.from_env()
    api = make_api(media_days=env.media_days, job_days=env.job_days, locked=env.locked)
    body = api.client.get("/api/v1/settings").json()
    assert body["values"]["media_days"] == FOREVER and body["values"]["job_days"] == 90
    assert body["locked"] == ["media_days", "job_days"]
    refused = api.client.patch("/api/v1/settings", json={"job_days": 1})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "setting_locked"


@pytest.mark.parametrize("content", ["broken", "[]", '{"values": {"media_days": 0}}'])
def test_unreadable_settings_never_remove_anything(make_api, content):
    api = make_api()
    job = api.done()
    api.app.state.store.stop()
    (api.settings.storage_dir / "settings.json").write_text(content, "utf-8")
    again = make_api()
    assert again.client.get("/api/v1/settings").json()["values"]["media_days"] == FOREVER
    assert again.job(job["id"])["media"]["available"]


@pytest.mark.parametrize(
    "body",
    [
        {"media_days": -1},
        {"job_days": 0},
        {"media_days": True},
        {"default_model": "nope"},
        {"model_idle_minutes": 99999},
        {"allowed_hosts": ["*"]},
    ],
)
def test_bad_settings_are_refused(api, body):
    assert api.client.patch("/api/v1/settings", json=body).status_code == 422


def test_a_setting_that_cannot_be_saved_does_not_apply(api, monkeypatch):
    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr("os.replace", fail)
    assert api.client.patch("/api/v1/settings", json={"media_days": 0}).status_code == 500
    assert api.client.get("/api/v1/settings").json()["values"]["media_days"] == FOREVER


def test_the_model_leaves_memory_only_when_idle(api, monkeypatch):
    api.done()
    store = api.app.state.store
    wait_for(lambda: store._running is None)
    store._tidy()
    assert api.engine.loaded == "base"
    monkeypatch.setattr(store, "_idle_since", time.monotonic() - 11 * 60)
    store.settings.model_idle_minutes = 0
    store._tidy()
    assert api.engine.loaded == "base"
    store.settings.model_idle_minutes = 10
    store._tidy()
    assert api.engine.loaded is None


def test_a_downloaded_model_can_be_removed(api, monkeypatch, tmp_path):
    folder = tmp_path / "models--Systran--faster-whisper-base"
    (folder / "snapshots" / "1").mkdir(parents=True)
    (folder / "snapshots" / "1" / "model.bin").write_bytes(b"x")
    monkeypatch.setattr(engines, "_model_path", lambda engine, model: tmp_path / folder.name)
    api.engine.gate.clear()
    job_id = api.upload().json()["id"]
    api.engine.started.wait(5)
    assert api.client.delete("/api/v1/models/base").status_code == 409
    api.engine.gate.set()
    api.wait(job_id)
    assert api.client.delete("/api/v1/models/..%2Fjobs").status_code == 404
    assert api.client.delete("/api/v1/models/unknown").status_code == 404
    assert api.client.delete("/api/v1/models/base").status_code == 204
    assert not folder.exists()
    assert api.client.delete("/api/v1/models/base").status_code == 404


def test_half_written_files_leave_on_start(make_api):
    api = make_api()
    job = api.done()
    api.app.state.store.stop()
    half = api.settings.storage_dir / "jobs" / job["id"] / "x.tmp"
    half.write_text("{", "utf-8")
    make_api()
    assert not half.exists()
