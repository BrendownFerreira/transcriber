// The caption ribbon: one block per caption, placed by time, coloured by its check.
import { formatTime, lastStartedAt } from "./captions.js";

const RTL = /^[^\p{L}]*[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufeff]/u;
const FONT = '600 13px "Atkinson Hyperlegible Next", system-ui, sans-serif';
const STEPS = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 18000, 36000];
const COLOURS = { ok: "green", fast: "yellow", long: "cyan", overlap: "magenta" };
// The icons of the checks, in the 20-unit box of the icon file.
const ICONS = {
  fast: new Path2D("m3 4.5 6 5.5-6 5.5M10.5 4.5l6 5.5-6 5.5"),
  long: new Path2D("M2.5 4v12M17.5 4v12M5 10h10M7.5 7.5 5 10l2.5 2.5M12.5 7.5 15 10l-2.5 2.5"),
  overlap: new Path2D("M2.5 4.5h10v7h-10zM7.5 8.5h10v7h-10z"),
};

export class Ribbon {
  #blocks = [];
  #duration = 0;
  #selected = null;
  #ruler;
  #frame = 0;

  // blocks: [{id, start, end, kind, text}] ordered by start
  constructor(root, { ruler = false } = {}) {
    this.root = root;
    this.#ruler = ruler;
    this.canvas = document.createElement("canvas");
    this.canvas.setAttribute("aria-hidden", "true");
    root.prepend(this.canvas);
    new ResizeObserver(() => this.#queue()).observe(root);
    addEventListener("themechange", () => this.#queue());
    document.fonts.ready.then(() => this.#queue());
  }

  set(blocks, duration, selected = null) {
    this.#blocks = blocks;
    this.#duration = duration;
    this.#selected = selected;
    this.#queue();
  }

  timeAt(clientX) {
    const box = this.canvas.getBoundingClientRect();
    return Math.min(1, Math.max(0, (clientX - box.left) / box.width)) * this.#duration;
  }

  blockAt(time) {
    const block = this.#blocks[lastStartedAt(this.#blocks, time)];
    return block && block.end > time ? block : null;
  }

  // One drawing per frame however many changes arrive.
  #queue() {
    this.#frame ||= requestAnimationFrame(() => {
      this.#frame = 0;
      this.#draw();
    });
  }

  #draw() {
    const { canvas } = this;
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    if (!width || !height) return;
    const ratio = devicePixelRatio;
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    const c = canvas.getContext("2d");
    c.scale(ratio, ratio);
    if (!this.#duration) return;

    const style = getComputedStyle(canvas);
    const colour = (kind) => style.getPropertyValue(`--bar-${COLOURS[kind]}`);
    const scale = width / this.#duration;
    const bottom = height - (this.#ruler ? 18 : 0);
    const ink = style.getPropertyValue("--bar-ink");
    c.font = FONT;
    c.textBaseline = "middle";

    if (width / this.#blocks.length < 3) this.#drawDensity(c, width, bottom, colour);
    else this.#drawBlocks(c, scale, bottom, colour, ink);

    const selected = this.#selected && this.#blocks.find((b) => b.id === this.#selected);
    if (selected) {
      const w = Math.max(5, (selected.end - selected.start) * scale - 1);
      c.strokeStyle = style.color;
      c.lineWidth = 3;
      c.strokeRect(selected.start * scale + 0.5, 1.5, w - 1, bottom - 3);
    }
    if (this.#ruler) this.#drawRuler(c, width, height, scale, style.outlineColor);
  }

  #drawBlocks(c, scale, bottom, colour, ink) {
    // Good captions sit lower than the ones that need work, so height says it too,
    // and problems are drawn last so that neighbours never cover them.
    const groups = Map.groupBy(this.#blocks, (block) => block.kind);
    for (const kind of ["ok", "long", "fast", "overlap"]) {
      const problem = kind !== "ok";
      const top = problem ? 0 : Math.round(bottom * 0.28);
      const fill = colour(kind);
      for (const block of groups.get(kind) ?? []) {
        const x = block.start * scale;
        const full = (block.end - block.start) * scale;
        const w = Math.max(problem ? 2 : 0.75, full > 4 ? full - 1 : full);
        c.fillStyle = fill;
        c.fillRect(x, top, w, bottom - top);
        const icon = problem && w >= 20;
        if (icon) this.#icon(c, kind, x, ink);
        if (w > 48 && block.text) this.#label(c, block.text, x, w, icon ? 16 : top, bottom, ink);
      }
    }
  }

  // Too many captions to show one by one: each column is a slice of time, split by the share
  // of captions in each state. Tall colours mean many problems there.
  #drawDensity(c, width, bottom, colour) {
    const step = 5;
    const columns = Array.from({ length: Math.ceil(width / step) }, () => ({}));
    for (const { start, kind } of this.#blocks) {
      const column = columns[Math.min(columns.length - 1, Math.floor((start / this.#duration) * width / step))];
      column[kind] = (column[kind] ?? 0) + 1;
    }
    columns.forEach((column, i) => {
      const total = Object.values(column).reduce((sum, n) => sum + n, 0);
      let y = bottom;
      for (const kind of ["ok", "long", "fast", "overlap"]) {
        if (!column[kind]) continue;
        const h = (column[kind] / total) * bottom;
        c.fillStyle = colour(kind);
        c.fillRect(i * step, y - h, step - 1, h);
        y -= h;
      }
    });
  }

  #icon(c, kind, x, ink) {
    c.save();
    c.translate(x + 3, 2);
    c.scale(0.75, 0.75);
    c.strokeStyle = ink;
    c.lineWidth = 2.2;
    c.stroke(ICONS[kind]);
    c.restore();
  }

  #label(c, text, x, w, top, bottom, ink) {
    const rtl = RTL.test(text);
    c.save();
    c.beginPath();
    c.rect(x, top, w - 4, bottom - top);
    c.clip();
    c.fillStyle = ink;
    c.direction = rtl ? "rtl" : "ltr";
    c.textAlign = rtl ? "right" : "left";
    c.fillText(text.replace(/\s+/g, " "), rtl ? x + w - 8 : x + 8, (top + bottom) / 2);
    c.restore();
  }

  #drawRuler(c, width, height, scale, colour) {
    const step = STEPS.find((s) => s * scale >= 72) ?? STEPS.at(-1);
    c.fillStyle = colour;
    c.font = FONT.replace("600 13px", "400 12px");
    for (let t = 0; t * scale < width; t += step) {
      c.fillRect(t * scale, height - 16, 1, 5);
      if (t * scale < width - 40) c.fillText(formatTime(t, 0), t * scale + 4, height - 7);
    }
  }
}
