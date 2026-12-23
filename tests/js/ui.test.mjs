import assert from "node:assert/strict";
import test from "node:test";

import { askedLanguage, expiryText, knowModels, statusText, translationModel } from "../../transcriber/static/js/ui.js";

const job = (extra) => ({ keep: false, media_expires_at: null, expires_at: null, ...extra });

test("a job without a date says nothing", () => {
  assert.equal(expiryText(job()), "");
});

test("a kept job says so", () => {
  assert.equal(expiryText(job({ keep: true })), "kept until you delete it");
});

test("the media and the job have their own dates", () => {
  const text = expiryText(job({ media_expires_at: "2199-01-02T12:00:00Z", expires_at: "2199-02-03T12:00:00Z" }));
  assert.equal(text, "media removed on 2 Jan 2199, everything removed on 3 Feb 2199");
});

test("a job that leaves first hides the date of its media", () => {
  const text = expiryText(job({ media_expires_at: "2199-02-03T12:00:00Z", expires_at: "2199-01-02T12:00:00Z" }));
  assert.equal(text, "removed on 2 Jan 2199");
});

test("a date that passed is soon", () => {
  assert.equal(expiryText(job({ media_expires_at: "2020-01-01T00:00:00Z" })), "media removed soon");
});

const translated = (status, ready, extra) => ({
  status, stage: "translating", progress: 40, queue_position: null, options: { model: "base", task: "transcribe", target_language: "pt" },
  language: "en", translations: { pt: { status: "pending", ready, model: "opus-mt-en-pt" } }, ...extra,
});

test("a translation is shown only when it can be read", () => {
  assert.equal(askedLanguage(translated("translating", false)), null);
  assert.equal(askedLanguage(translated("completed", true)), "pt");
  assert.equal(askedLanguage(translated("completed", true, { translations: {} })), null);
});

test("only English to Portuguese uses the small model", () => {
  assert.equal(translationModel("en", "pt"), "opus-mt-en-pt");
  for (const [source, target] of [["es", "pt"], ["pt", "en"], ["en", "es"], [null, "pt"]]) {
    assert.equal(translationModel(source, target), "madlad400-3b");
  }
});

test("the state of a translation names its own wait and its own model", () => {
  knowModels({ models: [{ id: "base", downloaded: true }], translation: { models: [{ id: "opus-mt-en-pt", downloaded: false }] } });
  assert.equal(statusText(translated("translating", false)), "Translating 40%");
  assert.equal(statusText(translated("translating", false, { stage: "queued", queue_position: 2 })), "Waiting to translate, number 2");
  assert.match(statusText(translated("translating", false, { stage: "loading_model" })), /^Downloading model/);
});
