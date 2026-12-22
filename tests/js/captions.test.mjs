// Run with: node --test tests/js/captions.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import * as c from "../../transcriber/static/js/captions.js";

const list = () => [
  { id: "s1", start: 0, end: 2, text: "The quick brown fox", words: [
    { start: 0, end: 0.4, text: "The" }, { start: 0.5, end: 0.9, text: "quick" },
    { start: 1.1, end: 1.4, text: "brown" }, { start: 1.5, end: 2, text: "fox" }] },
  { id: "s2", start: 2, end: 4, text: "jumps over" },
  { id: "s3", start: 5, end: 7, text: "the lazy dog" },
];
const kinds = (caption, next) => c.check(caption, next).map((p) => p.kind);

test("time survives a round trip, hours over 99 included", () => {
  assert.equal(c.formatTime(2.48), "0:02.480");
  assert.equal(c.formatTime(59.9996), "1:00.000");
  assert.equal(c.formatTime(3723.5, 0), "1:02:04");
  for (const t of [0, 0.001, 61.25, 3599.999, 3723.456, 360000.5]) assert.equal(c.parseTime(c.formatTime(t)), t);
});

test("time accepts what people type and refuses the rest", () => {
  assert.equal(c.parseTime("62.5"), 62.5);
  assert.equal(c.parseTime(" 00:01:02,500 "), 62.5);
  assert.equal(c.parseTime("90:00"), 5400);
  for (const bad of ["", "abc", "1:75", "1:60:00", "-1", "1:2:3:4", "1..5"]) assert.equal(c.parseTime(bad), null);
});

test("checks fire past each limit and not at it", () => {
  const cap = (text, end) => ({ id: "x", start: 0, end, text });
  assert.deepEqual(kinds(cap("a".repeat(42), 7)), []);
  assert.deepEqual(kinds(cap("a".repeat(43), 5)), ["long"]);
  assert.deepEqual(kinds(cap("a\nb\nc", 2)), ["long"]);
  assert.deepEqual(kinds(cap("a", 7.1)), ["long"]);
  assert.deepEqual(kinds(cap("a".repeat(20), 1)), []);
  assert.deepEqual(kinds(cap("a".repeat(30), 1)), ["fast"]);
  assert.deepEqual(kinds(cap("a", 0.7)), []);
  assert.deepEqual(kinds(cap("a", 0.69)), ["fast"]);
  assert.deepEqual(kinds(cap("a", 2), { start: 2 }), []);
  assert.deepEqual(kinds(cap("a", 2.1), { start: 2 }), ["overlap"]);
  assert.equal(c.check(cap("\u{1F600}".repeat(42), 7)).length, 0, "counts characters, not UTF-16 units");
});

test("editing text drops words of that caption only and keeps the others identical", () => {
  const before = list();
  const after = c.setText(before, "s1", "Changed");
  assert.equal(after[0].words, undefined);
  assert.equal(after[1], before[1]);
  assert.equal(before[0].text, "The quick brown fox");
  assert.equal(c.setText(before, "s1", before[0].text), null);
});

test("split uses word times when they exist, characters otherwise", () => {
  const [a, b] = c.split(list(), "s1", 10);
  assert.deepEqual([a.text, a.end, b.text, b.start, b.end], ["The quick", 0.9, "brown fox", 1.1, 2]);
  assert.deepEqual([a.words.length, b.words.length], [2, 2]);
  const plain = c.split(list(), "s2", 5);
  assert.deepEqual([plain[1].text, plain[2].text, plain[1].end], ["jumps", "over", 3.111]);
  assert.equal(new Set(plain.map((x) => x.id)).size, 4);
  assert.equal(c.split(list(), "s2", 0), null);
  assert.equal(c.split(list(), "s2", 99), null);
});

test("position at the playhead lands between words", () => {
  assert.equal(c.positionAt(list()[0], 1), 10);
  assert.equal(c.positionAt(list()[1], 3), 5);
  assert.equal(c.positionAt(list()[1], 9), null);
});

test("merge joins text and time, without a space in Chinese or Japanese", () => {
  const merged = c.merge(list(), "s2");
  assert.deepEqual(merged[1], { id: "s2", start: 2, end: 7, text: "jumps over the lazy dog" });
  assert.equal(c.merge(list(), "s3"), null);
  const cjk = [{ id: "a", start: 0, end: 1, text: "会议" }, { id: "b", start: 1, end: 2, text: "记录" }];
  assert.equal(c.merge(cjk, "a")[0].text, "会议记录");
});

test("timing keeps the list ordered and refuses what the server would refuse", () => {
  assert.equal(c.setTiming(list(), "s1", { end: 0 }), null);
  assert.equal(c.setTiming(list(), "s1", { start: -0.1 }), null);
  assert.deepEqual(c.setTiming(list(), "s1", { start: 2.5, end: 3 }).map((x) => x.id), ["s2", "s1", "s3"]);
  const [first] = c.setTiming(list(), "s1", { end: 1 });
  assert.ok(first.words.every((w) => w.end <= 1));
});

test("insert fits the gap, delete removes one", () => {
  const { captions, id } = c.insert(list(), "s2");
  assert.deepEqual(captions[2], { id, start: 4, end: 5, text: "" });
  const empty = c.insert([], null, 3);
  assert.deepEqual([empty.captions[0].start, empty.captions[0].end], [3, 5]);
  assert.deepEqual(c.remove(list(), "s2").map((x) => x.id), ["s1", "s3"]);
});

test("shift moves words too, starts anywhere and never goes below zero", () => {
  const moved = c.shift(list(), 1.5);
  assert.deepEqual([moved[0].start, moved[0].words[0].start, moved[2].end], [1.5, 1.5, 8.5]);
  assert.equal(c.shift(list(), -0.1), null);
  assert.deepEqual(c.shift(list(), -1, "s3").map((x) => x.start), [0, 2, 4]);
});

test("find and replace treats the query and the replacement as plain text", () => {
  const caps = [{ id: "a", start: 0, end: 1, text: "Cost: $5 (cost)" }, { id: "b", start: 1, end: 2, text: "none" }];
  assert.equal(c.find(caps, "cost").length, 2);
  assert.equal(c.find(caps, "cost", true).length, 1);
  assert.equal(c.find(caps, "$5 (").length, 1);
  const replaced = c.replaceAll(caps, "$5", "$&10");
  assert.equal(replaced[0].text, "Cost: $&10 (cost)");
  assert.equal(replaced[1], caps[1]);
  assert.equal(c.replaceAll(caps, "zzz", "x"), null);
  assert.equal(c.replaceOne(caps, c.find(caps, "cost")[1], "price")[0].text, "Cost: $5 (price)");
});

test("active captions include overlaps", () => {
  const caps = [{ id: "a", start: 0, end: 3 }, { id: "b", start: 1, end: 2 }, { id: "d", start: 4, end: 5 }];
  assert.deepEqual(c.activeAt(caps, 1.5).map((x) => x.id), ["a", "b"]);
  assert.deepEqual(c.activeAt(caps, 3.5), []);
  assert.equal(c.lastStartedAt(caps, 4), 2);
});

test("undo and redo walk every step, typing counts as one", () => {
  const start = list();
  const h = new c.History(start, "s1");
  h.push(c.setText(start, "s1", "T"), "s1", "text:s1", 1000);
  h.push(c.setText(h.present.captions, "s1", "Ty"), "s1", "text:s1", 1300);
  h.push(c.shift(h.present.captions, 1), "s1", null, 1400);
  assert.ok(h.undo());
  assert.equal(h.present.captions[0].text, "Ty");
  assert.ok(h.undo());
  assert.equal(h.present.captions, start, "back to the very same list");
  assert.equal(h.undo(), false);
  assert.ok(h.redo() && h.redo());
  assert.equal(h.present.captions[0].start, 1);
  assert.equal(h.canRedo, false);
  h.undo();
  h.push(c.remove(h.present.captions, "s2"), "s1");
  assert.equal(h.canRedo, false);
});

test("split keeps the order when another caption overlaps", () => {
  const next = c.split([{ id: "a", start: 0, end: 10, text: "one two" }, { id: "b", start: 2, end: 4, text: "x" }], "a", 3);
  assert.deepEqual(next.map((x) => x.start), next.map((x) => x.start).sort((a, b) => a - b));
  assert.equal(next[1].id, "b");
});

test("split at the playhead never cuts a character in half", () => {
  const caption = { id: "a", start: 0, end: 2, text: "\u{20000}\u{20001}\u{20002}" };
  const next = c.split([caption], "a", c.positionAt(caption, 1));
  assert.ok(next.every((x) => x.text.isWellFormed()));
});

test("insert between touching captions covers at most a second of the next", () => {
  const { captions, id } = c.insert(list(), "s1");
  const added = captions.find((x) => x.id === id);
  assert.deepEqual([added.start, added.end], [2, 3]);
});
