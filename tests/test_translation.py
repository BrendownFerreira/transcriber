import errno
import json
import shutil
from collections import namedtuple

import pytest
from conftest import wait_for

from transcriber.services import cleanup, pipeline, translation
from transcriber.services.storage import read_json, write_json


def segment(start, end, text, words=()):
    return {"id": f"s{start}", "start": start, "end": end, "text": text, "words": list(words)}


def spoken(sentence):
    return " ".join(word["text"] for word in sentence)


# Sentences and their times


def test_a_sentence_cut_by_segments_is_translated_whole():
    found = translation.sentences(
        [
            segment(0, 2, "Black holes are"),
            segment(2, 4, "very dense. They pull"),
            segment(4, 5, "me."),
        ]
    )
    assert [spoken(s) for s in found] == ["Black holes are very dense.", "They pull me."]
    assert (found[0][0]["start"], found[1][-1]["end"]) == (0, 5)


def test_a_silence_or_a_very_long_run_also_ends_a_sentence():
    quiet = translation.sentences([segment(0, 1, "no full stop"), segment(5, 6, "after silence")])
    assert len(quiet) == 2
    endless = translation.sentences([segment(n, n + 1, "word " * 20) for n in range(20)])
    assert max(len(spoken(s)) for s in endless) <= translation.MAX_SENTENCE + 10


def test_a_full_stop_before_a_small_letter_does_not_end_a_sentence():
    found = translation.sentences([segment(0, 3, "It costs approx. ten dollars.")])
    assert len(found) == 1


def test_scripts_without_spaces_are_split_and_joined():
    found = translation.sentences(
        [segment(0, 2, "これは本です。"), segment(2, 4, "それも本です。")]
    )
    assert [translation._text(s) for s in found] == ["これは本です。", "それも本です。"]


@pytest.mark.parametrize(
    "text",
    [
        "यह घर है। वह नदी है।",
        "یہ گھر ہے۔ وہ دریا ہے۔",
        "Սա տուն է։ Դա գետ է։",
        "ይህ ቤት ነው። ያ ወንዝ ነው።",
        "「はい。」「いいえ。」",
    ],
)
def test_other_scripts_end_their_sentences_too(text):
    assert len(translation.sentences([segment(0, 4, text)])) == 2


def test_two_people_speaking_at_once_are_not_one_sentence():
    found = translation.sentences(
        [segment(0, 10, "the first person goes on"), segment(2, 6, "while the second answers")]
    )
    assert [spoken(s) for s in found] == ["the first person goes on", "while the second answers"]


def test_captions_of_a_translation_keep_the_times_of_the_words():
    words = [{"start": n, "end": n + 0.5, "text": f"word{n}"} for n in range(12)]
    [sentence] = translation.sentences(
        [segment(0, 11.5, " ".join(w["text"] for w in words), words)]
    )
    text = "uma frase traduzida que fica bem mais longa que a original e assim pede duas legendas"
    found = translation.cues(sentence, text)
    assert len(found) == 2
    assert " ".join(" ".join(cue["text"].split("\n")) for cue in found) == text
    assert all(len(line) <= 42 for cue in found for line in cue["text"].split("\n"))
    assert all(cue["text"].count("\n") <= 1 for cue in found)
    assert (found[0]["start"], found[-1]["end"]) == (0, 11.5)
    assert found[0]["end"] < found[1]["start"]  # the silence between two words stays
    assert {found[0]["end"], found[1]["start"]} <= {w[k] for w in words for k in ("start", "end")}


@pytest.mark.parametrize("text", ["a", "x" * 500, "palavra " * 200, "本" * 300])
@pytest.mark.parametrize("count", [1, 2, 30])
def test_captions_never_lose_text_nor_go_back(text, count):
    [sentence] = translation.sentences([segment(0, 20, " ".join(["w"] * count))])
    found = translation.cues(sentence, text)
    assert "".join("".join(c["text"].split()) for c in found) == text.replace(" ", "")
    assert all(c["start"] < c["end"] for c in found)
    assert all(a["end"] <= b["start"] for a, b in zip(found, found[1:], strict=False))


def test_a_sentence_without_an_answer_stays_in_the_original_language():
    class Silent:
        def translate(self, texts, target, progress):
            return ["" for _ in texts]

    [cue] = translation.translate(Silent(), [segment(0, 1, "Hello.")], "pt", None)
    assert cue["text"] == "Hello."


def test_only_english_to_portuguese_uses_the_small_model():
    assert translation.model_for("en", "pt") == "opus-mt-en-pt"
    for pair in (("es", "pt"), ("pt", "en"), ("en", "es"), (None, "pt")):
        assert translation.model_for(*pair) == "madlad400-3b"


# Jobs


def ask(api, job_id, language="pt", **more):
    body = {"language": language, **more}
    return api.client.post(f"/api/v1/jobs/{job_id}/translations", json=body)


def text(api, job_id, language=None):
    query = {"format": "txt", **({"language": language} if language else {})}
    return api.client.get(f"/api/v1/jobs/{job_id}/export", params=query)


def code(response):
    return response.json()["error"]["code"]


def test_a_job_can_come_with_its_translation(api):
    job = api.done(target_language="pt")
    assert job["translations"]["pt"]["status"] == "completed"
    assert job["translations"]["pt"]["model"] == "opus-mt-en-pt"
    assert text(api, job["id"]).text == "The first line. Second line.\n"
    assert text(api, job["id"], "pt").text == "PT THE FIRST LINE. PT SECOND LINE.\n"
    srt = api.client.get(f"/api/v1/jobs/{job['id']}/export?format=srt&language=pt")
    assert "00:00:00,000 --> 00:00:02,480\nPT THE FIRST LINE." in srt.text
    assert 'filename="talk.pt.srt"' in srt.headers["content-disposition"]


def test_one_model_is_in_memory_at_a_time(api):
    job = api.done(target_language="pt")
    assert (api.engine.loaded, api.translator.loaded) == (None, "opus-mt-en-pt")
    assert job["status"] == "completed"
    api.done()
    assert (api.engine.loaded, api.translator.loaded) == ("base", None)


def test_nothing_is_translated_without_being_asked(api):
    assert api.done()["translations"] == {}
    assert api.done(language="pt", target_language="pt")["translations"] == {}
    assert api.translator.models == []


def test_a_finished_job_is_translated_without_the_media(api):
    job = api.done()
    api.app.state.store.storage.remove_media(job["id"])
    answer = ask(api, job["id"], "es")
    assert answer.status_code == 202
    assert answer.json()["status"] == "translating"
    assert api.wait(job["id"])["translations"]["es"]["model"] == "madlad400-3b"
    assert text(api, job["id"], "es").text.startswith("ES THE FIRST")


def test_text_translated_by_whisper_counts_as_english(api):
    job = api.done(language="es", task="translate")
    assert code(ask(api, job["id"], "en")) == "invalid_language"
    ask(api, job["id"], "pt")
    assert api.wait(job["id"])["translations"]["pt"]["model"] == "opus-mt-en-pt"


def test_the_original_is_open_while_the_translation_runs(api):
    api.translator.gate.clear()
    job_id = api.upload(target_language="pt").json()["id"]
    api.wait(job_id, "translating")
    assert text(api, job_id).status_code == 200
    assert code(text(api, job_id, "pt")) == "not_ready"
    assert code(ask(api, job_id, "es")) == "invalid_state"
    api.translator.gate.set()
    api.wait(job_id)
    assert code(text(api, job_id, "es")) == "not_translated"


def test_a_failed_translation_keeps_the_text_and_can_be_asked_again(api):
    api.translator.error = RuntimeError("no memory")
    job = api.done(target_language="pt")
    assert job["error"] is None
    assert job["translations"]["pt"]["status"] == "failed"
    assert job["translations"]["pt"]["error"]["code"] == "translation_failed"
    assert text(api, job["id"]).status_code == 200
    api.translator.error = None
    ask(api, job["id"])
    assert api.wait(job["id"])["translations"]["pt"]["error"] is None


def test_cancel_stops_only_the_translation(api):
    api.translator.gate.clear()
    job_id = api.upload(target_language="pt").json()["id"]
    assert api.translator.started.wait(5)
    answer = api.client.post(f"/api/v1/jobs/{job_id}/cancel").json()
    assert (answer["status"], answer["translations"]["pt"]["status"]) == ("completed", "cancelled")
    wait_for(lambda: api.app.state.store._running is None)
    assert api.job(job_id)["translations"]["pt"]["status"] == "cancelled"
    assert text(api, job_id).status_code == 200


def test_delete_during_a_translation_leaves_nothing(api):
    api.translator.gate.clear()
    job_id = api.upload(target_language="pt").json()["id"]
    assert api.translator.started.wait(5)
    assert api.client.delete(f"/api/v1/jobs/{job_id}").status_code == 204
    wait_for(lambda: api.app.state.store._running is None)
    assert not api.app.state.store.storage.folder(job_id).exists()


def test_a_translation_is_refused_when_it_cannot_be_made(api):
    job = api.done()
    assert code(ask(api, job["id"], "en")) == "invalid_language"
    for wrong in ("yue", "xx", "../x"):
        assert code(ask(api, job["id"], wrong)) == "invalid_language"
        assert code(api.upload(target_language=wrong)) == "invalid_language"
    assert code(ask(api, "0" * 32)) == "not_found"


def test_silence_is_translated_to_nothing_without_a_model(api, monkeypatch):
    monkeypatch.setattr("conftest.SEGMENTS", [])
    job = api.done(target_language="pt")
    assert job["translations"]["pt"]["status"] == "completed"
    assert text(api, job["id"], "pt").text == ""
    assert api.translator.models == []


# Each version is corrected on its own


def put(api, job_id, language, new_text):
    path, params = f"/api/v1/jobs/{job_id}/transcript", {"language": language} if language else {}
    current = api.client.get(path, params=params).json()
    current["segments"][0]["text"] = new_text
    body = {"revision": current["revision"], "segments": current["segments"]}
    return api.client.put(path, params=params, json=body)


def test_versions_are_corrected_and_restored_apart(api):
    job_id = api.done(target_language="pt")["id"]
    assert put(api, job_id, "pt", "Corrigido.").json()["edited"]
    assert text(api, job_id, "pt").text.startswith("Corrigido.")
    assert text(api, job_id).text.startswith("The first")
    job = api.job(job_id)
    assert (job["translations"]["pt"]["edited"], job["translations"]["pt"]["stale"]) == (
        True,
        False,
    )
    restored = api.client.post(f"/api/v1/jobs/{job_id}/transcript/reset?language=pt").json()
    assert restored["segments"][0]["text"] == "PT THE FIRST LINE."
    assert not api.app.state.store.records[job_id]["edited"]


def test_a_corrected_original_makes_the_translation_stale(api):
    job_id = api.done(target_language="pt")["id"]
    put(api, job_id, None, "A better line.")
    assert api.job(job_id)["translations"]["pt"]["stale"]
    ask(api, job_id)
    assert not api.wait(job_id)["translations"]["pt"]["stale"]
    assert text(api, job_id, "pt").text.startswith("PT A BETTER LINE.")


def test_a_correction_during_the_translation_makes_it_stale(api):
    api.translator.gate.clear()
    job_id = api.upload(target_language="pt").json()["id"]
    assert api.translator.started.wait(5)
    assert put(api, job_id, None, "Changed meanwhile.").status_code == 200
    api.translator.gate.set()
    assert api.wait(job_id)["translations"]["pt"]["stale"]


def test_corrections_are_lost_only_on_purpose(api):
    job_id = api.done(target_language="pt")["id"]
    revision = put(api, job_id, "pt", "Corrigido.").json()["revision"]
    assert code(ask(api, job_id)) == "translation_edited"
    api.translator.gate.clear()
    assert ask(api, job_id, replace_edited=True).status_code == 202
    assert text(api, job_id, "pt").text.startswith("Corrigido.")  # until the new one is ready
    assert code(put(api, job_id, "pt", "Late.")) == "invalid_state"
    api.translator.gate.set()
    api.wait(job_id)
    made = api.client.get(f"/api/v1/jobs/{job_id}/transcript?language=pt").json()
    assert (made["edited"], made["revision"]) == (False, revision + 1)


def test_a_correction_is_seen_even_when_the_job_was_not_saved(api, monkeypatch):
    job_id = api.done(target_language="pt")["id"]
    store = api.app.state.store
    with monkeypatch.context() as patched:

        def full(record):
            raise OSError(errno.ENOSPC, "No space left on device")

        patched.setattr(store.storage, "save", full)
        assert put(api, job_id, "pt", "Corrigido.").status_code >= 500
    assert text(api, job_id, "pt").text.startswith("Corrigido.")
    assert code(ask(api, job_id)) == "translation_edited"


@pytest.mark.parametrize("damage", [lambda f: f.unlink(), lambda f: f.write_text("")])
def test_a_damaged_translation_is_made_again(api, damage):
    job_id = api.done(target_language="pt")["id"]
    damage(saved(api, job_id).with_name("transcript.pt.json"))
    assert ask(api, job_id).status_code == 202
    assert api.wait(job_id)["translations"]["pt"]["status"] == "completed"
    made = api.client.get(f"/api/v1/jobs/{job_id}/transcript?language=pt").json()
    assert made["revision"] > 1000  # no open page can hold it


def test_a_corrected_translation_protects_the_whole_job(api):
    job_id = api.done(target_language="pt")["id"]
    put(api, job_id, "pt", "Corrigido.")
    api.client.post(f"/api/v1/jobs/{job_id}/transcript/reset")  # the original is as it came
    store = api.app.state.store
    assert store.records[job_id]["edited"]
    assert store.clean("forever", 0, dry_run=False)["jobs"] == 0


def test_a_translation_that_fails_also_gives_the_job_more_time(api):
    job_id = api.done()["id"]
    api.translator.error = RuntimeError("broken")
    ask(api, job_id)
    api.wait(job_id)
    assert api.app.state.store.records[job_id]["translated_at"]


def test_a_damaged_age_does_not_hide_the_library():
    job = {"status": "completed", "finished_at": "2026-01-01T00:00:00Z"}
    for wrong in (1e300, float("nan"), "x"):
        assert cleanup.expiry({**job, "translated_at": wrong}, (1, 0), (1, 0)) == cleanup.expiry(
            job, (1, 0), (1, 0)
        )


# Queue and disk


def test_a_translation_asked_as_the_transcription_ends_waits_its_turn(api, monkeypatch):
    store = api.app.state.store
    transcribe, translate = pipeline.transcribe, api.translator.translate
    early = []

    def asked_at_the_end(jobs, job_id, token):
        transcribe(jobs, job_id, token)
        if not jobs.records[job_id]["translations"]:
            jobs.request_translation(job_id, "pt", False)

    def watched(*args):
        early.extend(store._queue)
        return translate(*args)

    monkeypatch.setattr(pipeline, "transcribe", asked_at_the_end)
    monkeypatch.setattr(api.translator, "translate", watched)
    job_id = api.upload().json()["id"]
    wait_for(lambda: api.job(job_id)["translations"].get("pt", {}).get("ready"))
    assert (early, store.queue()["waiting"]) == ([], 0)


def test_a_deleted_job_in_the_queue_does_not_stop_the_others(api):
    store = api.app.state.store
    api.engine.gate.clear()
    api.upload()
    last = api.upload().json()["id"]
    with store.lock:
        store._queue.append("0" * 32)
    api.engine.gate.set()
    assert api.wait(last)["status"] == "completed"


def test_a_translation_is_refused_when_the_disk_is_full(api, monkeypatch):
    job_id = api.done()["id"]
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda path: usage(1, 1, 1000))
    refused = ask(api, job_id)
    assert (refused.status_code, code(refused)) == (507, "storage_full")
    assert api.job(job_id)["status"] == "completed"


def test_the_age_of_a_job_counts_from_its_last_translation():
    job = {"status": "completed", "finished_at": "2026-01-01T00:00:00Z"}
    media, whole = cleanup.expiry(job, (1, 0), (1, 0))
    later = cleanup.expiry({**job, "translated_at": whole + 100}, (1, 0), (1, 0))
    assert later == (media, whole + 100 + cleanup.DAY)


# Restarts and older versions


def saved(api, job_id):
    return api.app.state.store.storage.folder(job_id) / "job.json"


def test_an_older_version_sees_a_completed_job(api):
    api.translator.gate.clear()
    job_id = api.upload(target_language="pt").json()["id"]
    assert api.translator.started.wait(5)
    assert read_json(saved(api, job_id))["status"] == "completed"


def test_a_stop_during_a_translation_continues_once_without_transcribing_again(make_api):
    api = make_api()
    api.translator.gate.clear()
    job_id = api.upload(target_language="pt").json()["id"]
    assert api.translator.started.wait(5)
    api = make_api()
    assert api.wait(job_id)["translations"]["pt"]["status"] == "completed"
    assert api.engine.seen == []


def test_a_second_stop_ends_the_translation_and_keeps_the_text(make_api):
    api = make_api()
    job_id = api.done(target_language="pt")["id"]
    api.app.state.store.stop()
    record = read_json(saved(api, job_id))
    record["translations"]["pt"]["status"] = "pending"
    write_json(saved(api, job_id), {**record, "stage": "translating", "restarts": 1})
    api = make_api()
    job = api.job(job_id)
    assert (job["status"], job["translations"]["pt"]["status"]) == ("completed", "failed")
    assert job["translations"]["pt"]["error"]["code"] == "interrupted"


def test_a_waiting_translation_survives_restarts_without_counting(make_api):
    api = make_api()
    job_id = api.done()["id"]
    api.engine.gate.clear()
    api.upload()
    assert ask(api, job_id).json()["queue_position"] == 1
    api = make_api()
    assert api.wait(job_id)["translations"]["pt"]["status"] == "completed"


def test_damaged_translations_do_not_hide_the_job(make_api):
    api = make_api()
    ids = [api.done(target_language="pt")["id"] for _ in range(3)]
    api.app.state.store.stop()
    for job_id, wrong in zip(ids, ([], {"../x": {"status": "completed"}}, {"pt": 1}), strict=True):
        write_json(saved(api, job_id), {**read_json(saved(api, job_id)), "translations": wrong})
    api = make_api()
    assert [api.job(job_id)["translations"] for job_id in ids] == [{}, {}, {}]


def test_one_unreadable_translation_does_not_take_the_others(make_api):
    api = make_api()
    job_id = api.done(target_language="pt")["id"]
    put(api, job_id, "pt", "Corrigido.")
    api.app.state.store.stop()
    record = read_json(saved(api, job_id))
    record["translations"]["es"] = {"status": "from a newer version"}
    write_json(saved(api, job_id), record)
    api = make_api()
    assert list(api.job(job_id)["translations"]) == ["pt"]
    assert code(ask(api, job_id)) == "translation_edited"


def test_a_job_saved_before_translations_can_be_translated(make_api):
    api = make_api()
    job_id = api.done()["id"]
    api.app.state.store.stop()
    record = read_json(saved(api, job_id))
    del record["translations"], record["options"]["target_language"]
    write_json(saved(api, job_id), record)
    api = make_api()
    assert ask(api, job_id).status_code == 202
    assert api.wait(job_id)["translations"]["pt"]["ready"]


# Models and callbacks


def test_the_system_lists_the_translation_models(api):
    found = api.client.get("/api/v1/system").json()["translation"]
    assert [m["id"] for m in found["models"]] == list(translation.MODELS)
    assert "yue" not in [language["code"] for language in found["languages"]]


def test_a_translation_model_is_removed_when_no_job_needs_it(api, monkeypatch):
    removed = []
    monkeypatch.setattr(translation, "remove_download", removed.append)
    api.translator.gate.clear()
    job_id = api.upload(target_language="pt").json()["id"]
    assert api.translator.started.wait(5)
    assert code(api.client.delete("/api/v1/models/madlad400-3b")) == "model_in_use"
    api.translator.gate.set()
    api.wait(job_id)
    wait_for(lambda: api.app.state.store._running is None)
    assert api.client.delete("/api/v1/models/opus-mt-en-pt").status_code == 204
    assert (removed, api.translator.loaded) == (["opus-mt-en-pt"], None)


def test_a_partial_download_is_not_a_model(tmp_path, monkeypatch):
    monkeypatch.setattr(translation, "_folder", lambda model: tmp_path)
    folder = translation._files("opus-mt-en-pt")
    folder.mkdir(parents=True)
    for name in translation.MODELS["opus-mt-en-pt"]["files"][:-1]:
        (folder / name).write_text("x")
    assert not translation.is_downloaded("opus-mt-en-pt")
    (folder / "model.bin").write_text("x")
    assert translation.is_downloaded("opus-mt-en-pt")


def test_the_callback_waits_for_the_translation(make_api, monkeypatch):
    calls = []
    monkeypatch.setattr(
        "transcriber.services.callbacks.send", lambda *args: calls.append(args[-1]) or 204
    )
    api = make_api(webhook_hosts=("app",), webhook_secret="s" * 16)
    api.translator.gate.clear()
    job_id = api.upload(target_language="pt", callback_url="http://app/done").json()["id"]
    assert api.translator.started.wait(5)
    assert (calls, api.job(job_id)["callback"]["status"]) == ([], "waiting")
    api.translator.gate.set()
    wait_for(lambda: calls)
    assert calls[0]["status"] == "completed"
    assert json.dumps(calls[0]["translations"]["pt"]["status"]) == '"completed"'
