// Caption rules and operations. No DOM here: tests/js runs this file with node --test.
// Every operation returns a new list (unchanged captions keep their identity) or null
// when it cannot be done.

export const LIMITS = { lineChars: 42, lines: 2, cps: 20, minDuration: 0.7, maxDuration: 7 };

export const round = (seconds) => Math.round(seconds * 1000) / 1000;
const length = (text) => [...text].length;
const byStart = (a, b) => a.start - b.start;

// ---- time ----

export function formatTime(seconds, decimals = 3) {
  const unit = 10 ** decimals;
  const total = Math.max(0, Math.round(seconds * unit));
  const whole = Math.floor(total / unit);
  const h = Math.floor(whole / 3600);
  const m = Math.floor((whole % 3600) / 60);
  const s = String(whole % 60).padStart(2, "0");
  const fraction = decimals ? "." + String(total % unit).padStart(decimals, "0") : "";
  return (h ? `${h}:${String(m).padStart(2, "0")}` : m) + `:${s}${fraction}`;
}

// Accepts 62.5, 1:02.5, 1:02:03.456 and a comma as the decimal mark. Null when unreadable.
export function parseTime(text) {
  const match = /^\s*(?:(?:(\d+):)?(\d+):)?(\d+)(?:[.,](\d+))?\s*$/.exec(text);
  if (!match) return null;
  const [, h, m, s, fraction] = match;
  if (m !== undefined && Number(s) > 59) return null;
  if (h !== undefined && Number(m) > 59) return null;
  return round(Number(h ?? 0) * 3600 + Number(m ?? 0) * 60 + Number(`${s}.${fraction ?? 0}`));
}

// ---- checks ----

// kind: "overlap" | "fast" | "long". The first problem decides the colour.
export function check(caption, next) {
  const problems = [];
  const duration = round(caption.end - caption.start);
  const lines = caption.text.trim().split("\n");
  const longest = Math.max(...lines.map(length));
  const cps = Math.round(length(caption.text.replace(/\n/g, "").trim()) / duration);
  const add = (kind, label, detail) => problems.push({ kind, label, detail });

  if (next && caption.end > next.start) {
    const by = round(caption.end - next.start);
    add("overlap", "Overlaps next", `Overlaps the next caption by ${by} s.`);
  }
  if (cps > LIMITS.cps) {
    add("fast", `${cps} chars/s`, `Reads too fast: ${cps} characters per second, the limit is ${LIMITS.cps}. Extend it or shorten the text.`);
  }
  if (duration < LIMITS.minDuration) {
    add("fast", `Only ${duration} s`, `On screen for only ${duration} s, the minimum is ${LIMITS.minDuration} s. Extend it.`);
  }
  if (longest > LIMITS.lineChars) {
    add("long", `Line of ${longest}`, `A line has ${longest} characters, the limit is ${LIMITS.lineChars}. Break it, split the caption or reflow them all.`);
  }
  if (lines.length > LIMITS.lines) {
    add("long", `${lines.length} lines`, `${lines.length} lines, the limit is ${LIMITS.lines}. Split the caption.`);
  }
  if (duration > LIMITS.maxDuration) {
    add("long", `${duration.toFixed(1)} s`, `On screen for ${duration.toFixed(1)} s, the limit is ${LIMITS.maxDuration} s. Split the caption.`);
  }
  return problems;
}

export const checkAll = (captions) => captions.map((caption, i) => check(caption, captions[i + 1]));

// ---- lookup ----

export const indexOf = (captions, id) => captions.findIndex((c) => c.id === id);

// Index of the last caption that starts at or before the time, or -1.
export function lastStartedAt(captions, time) {
  let low = 0;
  let high = captions.length;
  while (low < high) {
    const middle = (low + high) >> 1;
    if (captions[middle].start <= time) low = middle + 1;
    else high = middle;
  }
  return low - 1;
}

// Every caption on screen at that time, in order.
// shortcut: looks back 8 captions, raise it if more than 8 ever overlap at once
export function activeAt(captions, time) {
  const last = lastStartedAt(captions, time);
  return captions.slice(Math.max(0, last - 7), last + 1).filter((c) => c.end > time);
}

let counter = 0;
export function newId(captions) {
  const used = new Set(captions.map((c) => c.id));
  let id;
  do id = `n${++counter}`;
  while (used.has(id));
  return id;
}

// ---- operations ----

const replaceAt = (captions, index, count, ...items) => [
  ...captions.slice(0, index), ...items, ...captions.slice(index + count),
];

const withText = ({ words, ...caption }, text) => ({ ...caption, text });

export function setText(captions, id, text) {
  const i = indexOf(captions, id);
  if (i < 0 || captions[i].text === text) return null;
  return replaceAt(captions, i, 1, withText(captions[i], text));
}

export function setTiming(captions, id, { start, end }) {
  const i = indexOf(captions, id);
  if (i < 0) return null;
  const old = captions[i];
  const next = { ...old, start: round(start ?? old.start), end: round(end ?? old.end) };
  if (next.start < 0 || next.end <= next.start) return null;
  if (next.start === old.start && next.end === old.end) return null;
  if (old.words) {
    const clamp = (t) => Math.min(next.end, Math.max(next.start, t));
    next.words = old.words.map((w) => ({ ...w, start: clamp(w.start), end: clamp(w.end) }));
  }
  return replaceAt(captions, i, 1, next).sort(byStart);
}

// Character position of each word in the text, or null when the words no longer match it.
function wordOffsets({ text, words }) {
  if (!words?.length) return null;
  const offsets = [];
  let from = 0;
  for (const word of words) {
    const at = text.indexOf(word.text.trim(), from);
    if (at < 0) return null;
    offsets.push(at);
    from = at + word.text.trim().length;
  }
  return offsets;
}

export function split(captions, id, position) {
  const i = indexOf(captions, id);
  if (i < 0) return null;
  const caption = captions[i];
  const before = caption.text.slice(0, position).trimEnd();
  const after = caption.text.slice(position).trimStart();
  if (!before || !after) return null;

  const share = length(before) / (length(before) + length(after));
  let endOfFirst = caption.start + (caption.end - caption.start) * share;
  let startOfSecond = endOfFirst;
  const first = withText(caption, before);
  const second = { ...withText(caption, after), id: newId(captions) };

  const offsets = wordOffsets(caption);
  const k = offsets ? offsets.filter((at) => at < position).length : 0;
  if (k > 0 && k < caption.words.length) {
    endOfFirst = caption.words[k - 1].end;
    startOfSecond = Math.max(endOfFirst, caption.words[k].start);
    first.words = caption.words.slice(0, k);
    second.words = caption.words.slice(k);
  }
  first.end = round(endOfFirst);
  second.start = round(startOfSecond);
  if (first.end <= first.start || second.end <= second.start) return null;
  // The second half can start after captions that overlapped the original.
  return replaceAt(captions, i, 1, first, second).sort(byStart);
}

// Text position closest to a moment, on a gap between words. Used to split at the playhead.
export function positionAt(caption, time) {
  const share = (time - caption.start) / (caption.end - caption.start);
  if (!(share > 0 && share < 1)) return null;
  const offsets = wordOffsets(caption);
  if (offsets) {
    const k = caption.words.findIndex((w) => (w.start + w.end) / 2 > time);
    return k > 0 ? offsets[k] : null;
  }
  const target = caption.text.length * share;
  const gaps = [...caption.text.matchAll(/\s+/g)].map((m) => m.index).filter((at) => at > 0);
  if (!gaps.length) {
    const at = Math.round(target);
    return /[\udc00-\udfff]/.test(caption.text[at] ?? "") ? at + 1 : at; // never inside a surrogate pair
  }
  return gaps.reduce((best, at) => (Math.abs(at - target) < Math.abs(best - target) ? at : best));
}

const NO_SPACE = /[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff\u3000-\u303f\uff00-\uff60]/;

export function merge(captions, id) {
  const i = indexOf(captions, id);
  const [a, b] = [captions[i], captions[i + 1]];
  if (!a || !b) return null;
  const joinedBare = !a.text || !b.text || NO_SPACE.test(a.text.at(-1)) || NO_SPACE.test(b.text[0]);
  const joined = { ...withText(a, a.text + (joinedBare ? "" : " ") + b.text), end: Math.max(a.end, b.end) };
  if (a.words?.length && b.words?.length) joined.words = [...a.words, ...b.words];
  return replaceAt(captions, i, 2, joined);
}

// New empty caption after the given one, or at a time when there is none to follow.
export function insert(captions, afterId, time = 0) {
  const i = indexOf(captions, afterId);
  const start = i < 0 ? time : captions[i].end;
  const following = captions.find((c, at) => at !== i && c.start >= start);
  const room = following ? following.start - start : Infinity;
  const duration = room >= LIMITS.minDuration ? Math.min(2, room) : 1;
  const caption = { id: newId(captions), start: round(start), end: round(start + duration), text: "" };
  const index = i < 0 ? lastStartedAt(captions, start) + 1 : i + 1;
  return { captions: replaceAt(captions, index, 0, caption).sort(byStart), id: caption.id };
}

export function remove(captions, id) {
  const i = indexOf(captions, id);
  return i < 0 ? null : replaceAt(captions, i, 1);
}

// Moves every caption, or only those from fromId on. Null when one would start before zero.
export function shift(captions, delta, fromId = null) {
  const from = fromId ? indexOf(captions, fromId) : 0;
  if (from < 0 || !delta || !captions.length || round(captions[from].start + delta) < 0) return null;
  const move = (item) => ({ ...item, start: round(item.start + delta), end: round(item.end + delta) });
  return captions
    .map((c, i) => (i < from ? c : { ...move(c), ...(c.words && { words: c.words.map(move) }) }))
    .sort(byStart);
}

// ---- find and replace ----

const pattern = (query, matchCase) =>
  new RegExp(query.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), matchCase ? "gu" : "giu");

export function find(captions, query, matchCase = false) {
  if (!query) return [];
  const expression = pattern(query, matchCase);
  return captions.flatMap((c) =>
    [...c.text.matchAll(expression)].map((m) => ({ id: c.id, at: m.index, size: m[0].length })));
}

export function replaceOne(captions, match, replacement) {
  const { text } = captions[indexOf(captions, match.id)];
  return setText(captions, match.id, text.slice(0, match.at) + replacement + text.slice(match.at + match.size));
}

export function replaceAll(captions, query, replacement, matchCase = false) {
  const expression = pattern(query, matchCase);
  let changed = false;
  const list = captions.map((c) => {
    const text = c.text.replace(expression, () => replacement);
    if (text === c.text) return c;
    changed = true;
    return withText(c, text);
  });
  return changed ? list : null;
}

// ---- undo ----

export class History {
  #past = [];
  #future = [];
  #key = null;
  #at = 0;

  constructor(captions, selected = null) {
    this.present = { captions, selected };
  }

  get canUndo() { return this.#past.length > 0; }
  get canRedo() { return this.#future.length > 0; }

  // Steps with the same key less than a second apart (typing, holding a nudge key) count as one.
  push(captions, selected, key = null, now = Date.now()) {
    const same = key && key === this.#key && now - this.#at < 1000;
    if (!same) this.#past.push(this.present);
    if (this.#past.length > 300) this.#past.shift();
    this.#future = [];
    this.#key = key;
    this.#at = now;
    this.present = { captions, selected };
  }

  undo() { return this.#move(this.#past, this.#future); }
  redo() { return this.#move(this.#future, this.#past); }

  #move(from, to) {
    if (!from.length) return false;
    to.push(this.present);
    this.present = from.pop();
    this.#key = null;
    return true;
  }
}
