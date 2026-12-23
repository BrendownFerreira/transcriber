import { api, exportUrl } from "./api.js";
import { formatTime } from "./captions.js";

export const $ = (selector, root = document) => root.querySelector(selector);

// Builds an element. Strings become text nodes, so data is never parsed as HTML.
export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.flat().filter((child) => child !== null && child !== undefined));
  return node;
}

const SVG = "http://www.w3.org/2000/svg";
export function icon(name) {
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(SVG, "use");
  use.setAttribute("href", `/static/img/icons.svg#${name}`);
  svg.append(use);
  return svg;
}
export const setIcon = (svg, name) => svg.firstElementChild.setAttribute("href", `/static/img/icons.svg#${name}`);

export const CHECK_ICONS = { ok: "check", fast: "fast", long: "long", overlap: "overlap" };
export const swatch = (kind) => el("span", { class: "swatch", "data-kind": kind }, icon(CHECK_ICONS[kind]));

export function announce(text) {
  $("#announcer").textContent = text;
}

export function toast(text) {
  const node = el("p", { class: "toast" }, text);
  $("#toasts").replaceChildren(node);
  setTimeout(() => node.remove(), 5000);
}

export const errorLine = (text) => el("p", { class: "error", role: "alert" }, icon("warning"), el("span", {}, text));

// ---- words for values ----

export const formatDuration = (seconds) => (seconds === null ? "" : formatTime(seconds, 0));

export function formatBytes(bytes) {
  const units = ["bytes", "KB", "MB", "GB"];
  let i = 0;
  while (bytes >= 1024 && i < 3) { bytes /= 1024; i++; }
  return `${bytes.toLocaleString("en", { maximumFractionDigits: i > 1 && bytes < 10 ? 1 : 0 })} ${units[i]}`;
}

// Models the person added by name have no known size.
export const modelSize = (model) => (model.size_mb ? formatBytes(model.size_mb * 1024 ** 2) : "");

export const formatDate = (iso) =>
  new Date(iso).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });

const day = (iso) => {
  const date = new Date(iso);
  return date <= Date.now() ? "soon" : `on ${date.toLocaleDateString("en-GB", { dateStyle: "medium" })}`;
};

// What the cleanup rules will do to a job, in words. Empty when it stays.
export function expiryText(job) {
  if (job.keep) return "kept until you delete it";
  const { media_expires_at: media, expires_at: all } = job;
  if (all && (!media || all <= media)) return `removed ${day(all)}`;
  return [media && `media removed ${day(media)}`, all && `everything removed ${day(all)}`].filter(Boolean).join(", ");
}

export const setKeep = (job, keep) => api(`/jobs/${job.id}`, { method: "PATCH", json: { keep } });

export const plural = (n, word) => `${n.toLocaleString("en")} ${word}${n === 1 ? "" : "s"}`;

const names = new Intl.DisplayNames(["en"], { type: "language" });
export function languageName(code) {
  try { return names.of(code); } catch { return code; }
}

export const isActive = (job) => ["queued", "downloading", "transcribing", "translating"].includes(job.status);

// The translation someone asked for with the job, once it can be read. Null is the original text.
export function askedLanguage(job) {
  const language = job.options.target_language;
  return language && job.translations[language]?.ready ? language : null;
}
export const pendingLanguage = (job) => Object.keys(job.translations).find((code) => job.translations[code].status === "pending");
export const textLanguage = (job) => (job.options.task === "translate" ? "en" : job.language);

// Only this pair has a small model of its own. The server decides the same way.
export const translationModel = (source, target) => (source === "en" && target === "pt" ? "opus-mt-en-pt" : "madlad400-3b");

// The models of /system, so that every screen can tell a download from a load.
let models = [];
export const knowModels = (system) => { models = [...system.models, ...system.translation.models]; };

function loadingText(job) {
  const id = job.status === "translating" ? job.translations[pendingLanguage(job)]?.model : job.options.model;
  const model = models.find((m) => m.id === id);
  if (!model || model.downloaded) return "Loading model";
  return ["Downloading model", modelSize(model)].filter(Boolean).join(", ");
}

export function statusText(job) {
  const percent = job.progress === null ? "" : ` ${Math.round(job.progress)}%`;
  switch (job.status) {
    case "queued": return job.queue_position ? `Waiting, number ${job.queue_position}` : "Waiting";
    case "downloading": return `Downloading${percent}`;
    case "transcribing": return job.stage === "loading_model" ? loadingText(job) : `Transcribing${percent}`;
    case "translating":
      if (job.stage === "queued") return job.queue_position ? `Waiting to translate, number ${job.queue_position}` : "Waiting to translate";
      return job.stage === "loading_model" ? loadingText(job) : `Translating${percent}`;
    case "completed": return "Completed";
    case "failed": return "Failed";
    default: return "Cancelled";
  }
}

const STATUS_ICONS = {
  queued: "more", downloading: "download", transcribing: "lines", translating: "translate", completed: "check", failed: "warning", cancelled: "close",
};
export const statusLabel = (job) =>
  el("span", { class: "status", "data-status": job.status }, icon(STATUS_ICONS[job.status]), statusText(job));

// Fills a .progress bar. Loading a model has no percentage, so the bar only moves.
export function showProgress(bar, job) {
  const waiting = job.stage === "loading_model";
  bar.classList.toggle("is-waiting", waiting);
  bar.firstElementChild.style.transform = waiting ? "" : `scaleX(${(job.progress ?? 0) / 100})`;
}

// ---- lists that change while someone uses them ----

// Puts nodes in the container and touches only the ones out of place, so the focus stays.
export function sync(container, nodes) {
  const wanted = new Set(nodes);
  for (const child of [...container.children]) if (!wanted.has(child)) child.remove();
  nodes.forEach((node, i) => container.children[i] !== node && container.insertBefore(node, container.children[i] ?? null));
}

// One row per job. A row is rebuilt only when its job changed and patch(node, job) did not handle it.
export function syncRows(container, jobs, build, patch = () => false) {
  const holder = container.contains(document.activeElement) && document.activeElement.closest("[data-id]");
  const label = document.activeElement?.getAttribute("aria-label");
  const known = new Map([...container.children].map((node) => [node.dataset.id, node]));
  sync(container, jobs.map((job) => {
    const node = known.get(job.id);
    if (node && (JSON.stringify(node.job) === JSON.stringify(job) || patch(node, job))) return node;
    const fresh = build(job);
    fresh.dataset.id = job.id;
    return Object.assign(fresh, { job });
  }));
  if (!holder || holder.isConnected) return;
  const row = container.querySelector(`[data-id="${CSS.escape(holder.dataset.id)}"]`);
  const target = row?.querySelector(`[aria-label="${CSS.escape(label ?? "")}"]`) ?? row?.querySelector("a");
  target?.focus({ preventScroll: true });
}

// ---- shared interactions ----

// Resolves true when the person confirms. Focus starts on Cancel.
export function confirmDialog({ title, body, action, dismiss = "Cancel" }) {
  return new Promise((resolve) => {
    const dialog = el("dialog", { "aria-labelledby": "confirm-title" },
      el("div", { class: "dialog-body" },
        el("h2", { id: "confirm-title" }, title),
        el("p", {}, body),
        el("div", { class: "dialog-actions" },
          el("button", { class: "btn", type: "button", autofocus: true, onclick: () => dialog.close() }, dismiss),
          el("button", { class: "btn btn-danger", type: "button", onclick: () => dialog.close("yes") }, action))));
    dialog.addEventListener("close", () => {
      dialog.remove();
      resolve(dialog.returnValue === "yes");
    });
    document.body.append(dialog);
    dialog.showModal();
  });
}

export const confirmDelete = (job) => confirmDialog({
  title: `Delete “${job.title}”?`,
  body: job.source.type === "legacy"
    ? "It leaves the library. The original text file stays in the storage folder."
    : "The media, the transcript and every edit are removed from this computer. This cannot be undone.",
  action: "Delete",
});

// A running job loses its work, so it asks first. One that waits does not.
export const confirmCancel = async (job) => job.status !== "transcribing" || confirmDialog({
  title: `Stop “${job.title}”?`,
  body: "The part already transcribed is discarded. You can run the job again later.",
  action: "Stop",
  dismiss: "Keep going",
});

// Connects a button to a popover menu: places it by the button, arrow keys move inside it.
export function wireMenu(button, menu) {
  // As the invoker, the button also closes the menu, and the browser reports expanded or collapsed.
  button.popoverTargetElement = menu;
  const items = () => [...menu.querySelectorAll("a, button")].filter((item) => !item.disabled && item.offsetParent !== null);
  menu.addEventListener("beforetoggle", (e) => {
    if (e.newState === "open") menu.style.visibility = "hidden"; // until it is placed
  });
  menu.addEventListener("toggle", (e) => {
    if (e.newState !== "open") return;
    const box = button.getBoundingClientRect();
    const { offsetWidth: width, offsetHeight: height } = menu;
    const below = box.bottom + 4 + height < innerHeight;
    menu.style.left = `${Math.max(8, Math.min(box.right - width, innerWidth - width - 8))}px`;
    menu.style.top = `${below ? box.bottom + 4 : Math.max(8, box.top - height - 4)}px`;
    menu.style.visibility = "";
    items()[0]?.focus();
  });
  menu.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    e.stopPropagation();
    const list = items();
    const next = list.indexOf(document.activeElement) + (e.key === "ArrowDown" ? 1 : -1);
    list.at(next % list.length)?.focus();
  });
  menu.addEventListener("click", (e) => e.target.closest("a, button") && menu.hidePopover());
}

const FORMATS = [
  ["txt", "Text in paragraphs"],
  ["srt", "Subtitles for YouTube and most editors"],
  ["vtt", "Subtitles for the web"],
  ["json", "Times and words, for scripts"],
];

// before() may save pending edits; the download starts only if it resolves to true.
export function exportLinks(job, language = null, before = async () => true) {
  return FORMATS.filter(([format]) => job.timed || format === "txt").map(([format, use]) =>
    el("a", {
      href: exportUrl(job.id, format, language), download: true, title: use,
      onclick: async (e) => {
        if (e.currentTarget.dataset.ready) return delete e.currentTarget.dataset.ready;
        e.preventDefault();
        const link = e.currentTarget;
        if (!(await before())) return;
        link.dataset.ready = "1";
        link.click();
      },
    }, format.toUpperCase(), el("small", {}, use)));
}

// Swaps `target` for a small form until the person saves or gives up.
export function renameInline(job, target, onDone) {
  const input = el("input", { class: "input", value: job.title, "aria-label": "Title", maxlength: 200, required: true, dir: "auto" });
  const problem = el("div");
  const close = (updated) => {
    form.replaceWith(target);
    onDone(updated);
  };
  const form = el("form", {
    class: "rename",
    onsubmit: async (e) => {
      e.preventDefault();
      const title = input.value.trim();
      if (!title) return problem.replaceChildren(errorLine("Type a title."));
      try {
        close(await api(`/jobs/${job.id}`, { method: "PATCH", json: { title } }));
      } catch (error) {
        problem.replaceChildren(errorLine(error.message));
      }
    },
    onkeydown: (e) => {
      e.stopPropagation();
      if (e.key === "Escape") close(null);
    },
  }, input, el("button", { class: "btn btn-primary" }, "Save"),
  el("button", { class: "btn", type: "button", onclick: () => close(null) }, "Cancel"), problem);
  target.replaceWith(form);
  input.focus();
  input.select();
}
