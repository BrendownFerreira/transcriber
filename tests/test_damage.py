"""Damaged files and failed writes never remove more, hide other jobs or stop the app."""

import json
import threading
import time

import pytest
from test_cleanup import age, clean, patch

from transcriber.core.config import FOREVER
from transcriber.services import engine as engines
from transcriber.services.cleanup import DAY


def damage(api, job_id, name="job.json", **changes):
    """Stop the app and change a file of one job, as a crash or a person could."""
    api.app.state.store.stop()
    path = api.settings.storage_dir / "jobs" / job_id / name
    data = {**json.loads(path.read_text("utf-8")), **changes}
    path.write_text(json.dumps(data), "utf-8")
    return path


def write_settings(api, values, since):
    api.app.state.store.stop()
    data = {"values": values, "since": since}
    (api.settings.storage_dir / "settings.json").write_text(json.dumps(data), "utf-8")


@pytest.mark.parametrize("wrong", ["", "../../victim", "0" * 32])
def test_a_job_with_the_id_of_another_place_is_skipped(make_api, wrong):
    api = make_api()
    bad, good = api.done()["id"], api.done()["id"]
    victim = api.settings.storage_dir.parent / "victim"
    victim.mkdir()
    damage(api, bad, id=wrong, finished_at="2020-01-01T00:00:00Z")
    again = make_api()
    clean(again, job_days=1, dry_run=False)
    assert victim.is_dir() and again.job(good)["status"] == "completed"
    assert (api.settings.storage_dir / "jobs" / bad / "transcript.json").exists()


@pytest.mark.parametrize(
    "changes",
    [
        {"finished_at": None},
        {"finished_at": "yesterday"},
        {"finished_at": "9999-12-31T00:00:00Z"},
        {"retention": {"media_days": "7"}},
        {"retention": {"media_days": None}},
        {"retention": {"job_days": -5}},
        {"retention": {"job_days": float("nan")}},
        {"retention": {"media_days": 10**15}},
        {"retention": [1]},
    ],
)
def test_an_odd_job_stays_and_does_not_stop_the_others(make_api, changes):
    api = make_api()
    odd, due = api.done()["id"], api.done()["id"]
    age(api, due, 10)
    patch(api, media_days=0)
    damage(api, odd, **changes)
    again = make_api()
    store = again.app.state.store
    store.preferences._since["media_days"] = (0, 0)
    store._tidy()
    assert not again.job(due)["media"]["available"]
    assert again.client.get("/api/v1/jobs").json()["total"] == 2
    assert again.job(odd)["status"] == "completed"


@pytest.mark.parametrize("content", ["[]", "null", "1", '{"id": "x"}'])
def test_the_app_starts_with_a_broken_job(make_api, content):
    api = make_api()
    bad, good = api.done()["id"], api.done()["id"]
    path = damage(api, bad)
    path.write_text(content.replace('"x"', f'"{bad}"'), "utf-8")
    again = make_api()
    assert [j["id"] for j in again.client.get("/api/v1/jobs").json()["items"]] == [good]
    assert path.exists()


@pytest.mark.parametrize("content", ["[]", "null", "broken"])
def test_a_broken_transcript_is_kept(make_api, content):
    api = make_api()
    job_id = api.done()["id"]
    path = damage(api, job_id)
    record = json.loads(path.read_text("utf-8"))
    del record["edited"]  # as an older version saved it
    path.write_text(json.dumps(record), "utf-8")
    path.with_name("transcript.json").write_text(content, "utf-8")
    again = make_api()
    assert clean(again, job_days=0, dry_run=False)["jobs"] == 0
    assert again.job(job_id)["id"] == job_id


@pytest.mark.parametrize("at", [float("nan"), float("inf"), 1e300, -1, 1_900_000_000_000, "x"])
@pytest.mark.parametrize("days", [0, 7])
def test_a_wrong_start_of_a_rule_counts_from_now(make_api, at, days):
    api = make_api()
    job_id = api.done()["id"]
    age(api, job_id, 100)
    write_settings(api, {"media_days": days}, {"media_days": {"value": days, "at": at}})
    again = make_api()
    again.app.state.store._tidy()
    assert again.client.get("/api/v1/jobs").status_code == 200
    assert again.job(job_id)["media"]["available"]


def test_a_wrong_saved_model_is_ignored(make_api):
    api = make_api()
    write_settings(api, {"default_model": []}, {})
    again = make_api()
    assert again.client.get("/api/v1/system").json()["default_model"] == "base"


def test_a_job_in_use_stays_listed_and_the_rest_is_cleaned(api, monkeypatch):
    busy, other = api.done()["id"], api.done()["id"]
    remove = api.app.state.store.storage.remove

    def in_use(record):
        if record["id"] == busy:
            raise PermissionError
        remove(record)

    with monkeypatch.context() as patched:
        patched.setattr(api.app.state.store.storage, "remove", in_use)
        assert clean(api, job_days=0, dry_run=False)["jobs"] == 1
        assert api.client.get(f"/api/v1/jobs/{other}").status_code == 404
        assert api.job(busy)["id"] == busy
    assert clean(api, job_days=0, dry_run=False)["jobs"] == 1


def test_transcripts_are_read_without_holding_the_others(api, monkeypatch):
    api.done()
    store = api.app.state.store
    edited, free = store.storage.edited, []

    def watched(record):
        def attempt():
            if store.lock.acquire(timeout=1):
                store.lock.release()
                free.append(True)

        thread = threading.Thread(target=attempt)
        thread.start()
        thread.join()
        return edited(record)

    monkeypatch.setattr(store.storage, "edited", watched)
    assert clean(api, job_days=0)["jobs"] == 1 and free == []  # a preview reads none
    assert clean(api, job_days=0, dry_run=False)["jobs"] == 1 and free == [True]


def test_a_text_corrected_during_the_check_is_kept(api, monkeypatch):
    job_id = api.done()["id"]
    store = api.app.state.store

    def correct_meanwhile(record):
        current = store.transcript(job_id)
        store.save_transcript(job_id, current["revision"], current["segments"])
        return False

    monkeypatch.setattr(store.storage, "edited", correct_meanwhile)
    assert clean(api, job_days=0, dry_run=False)["jobs"] == 0
    assert api.job(job_id)["id"] == job_id


@pytest.mark.parametrize("allowed", [0, 1])
def test_a_refused_change_never_applies_later(make_api, monkeypatch, allowed):
    api = make_api()
    from transcriber.services import preferences

    write, calls = preferences.write_json, []

    def fail(*args):
        calls.append(args)
        if len(calls) > allowed:
            raise OSError("disk full")
        write(*args)

    with monkeypatch.context() as patched:
        patched.setattr(preferences, "write_json", fail)
        status = api.client.patch("/api/v1/settings", json={"job_days": 1}).status_code
    shown = api.client.get("/api/v1/settings").json()["values"]["job_days"]
    api.app.state.store.stop()
    after = make_api().client.get("/api/v1/settings").json()["values"]["job_days"]
    assert (status, shown, after) == ((200, 1, 1) if allowed else (500, FOREVER, FOREVER))


def test_a_full_disk_does_not_stop_the_start_nor_use_an_old_date(make_api, monkeypatch):
    api = make_api()
    job_id = api.done()["id"]
    age(api, job_id, 100)
    api.app.state.store.stop()
    from transcriber.services import preferences

    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr(preferences, "write_json", fail)
    again = make_api(media_days=7)
    again.app.state.store._tidy()
    assert again.job(job_id)["media"]["available"]


def test_clean_now_leaves_time_to_retry(api):
    api.engine.error = RuntimeError("x")
    job = api.wait(api.upload().json()["id"], "failed")
    assert clean(api, media_days=0, dry_run=False)["media"] == 0
    age(api, job["id"], 2)
    assert clean(api, media_days=0, dry_run=False)["media"] == 1


@pytest.mark.parametrize("ending", ["running", "cancel", "delete"])
def test_a_model_known_by_another_name_is_in_use(make_api, monkeypatch, ending):
    api = make_api(default_model="turbo")
    removed = []
    monkeypatch.setattr(engines, "remove_download", lambda *args: removed.append(args))
    leave = threading.Event()
    api.engine.load = lambda model: (api.engine.started.set(), leave.wait(5))
    job_id = api.upload().json()["id"]
    assert api.engine.started.wait(5)
    if ending == "cancel":
        api.client.post(f"/api/v1/jobs/{job_id}/cancel")
    elif ending == "delete":
        api.client.delete(f"/api/v1/jobs/{job_id}")
    status = api.client.delete("/api/v1/models/large-v3-turbo").status_code
    leave.set()
    assert status == 409 and not removed


def test_dates_far_ahead_still_have_a_day():
    from transcriber.services.cleanup import expiry
    from transcriber.services.storage import now

    record = {"status": "completed", "finished_at": now(time.time())}
    media, job = expiry(record, (3650, 0), (3650, 0))
    assert now(media) and job - time.time() > 3649 * DAY
