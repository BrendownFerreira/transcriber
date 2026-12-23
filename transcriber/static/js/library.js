import { api, watch } from "./api.js";
import {
  $, askedLanguage, confirmDelete, el, errorLine, expiryText, exportLinks, formatDate, formatDuration, icon, isActive, knowModels, languageName, plural, renameInline,
  setKeep, statusLabel, syncRows, toast, wireMenu,
} from "./ui.js";

const PAGE = 50;
const q = $("#q");
const status = $("#status");
const list = $("#jobs");
let jobs = [];
let total = 0;
let request = 0;
let renaming = null;
const statuses = new Map(); // of every job heard of, also those not on screen

const query = new URLSearchParams(location.search);
q.value = query.get("q") ?? "";
status.value = query.get("status") ?? "";
if (status.selectedIndex < 0) status.value = "";

async function load({ size = PAGE, append = false } = {}) {
  const ticket = ++request;
  const params = new URLSearchParams({ limit: Math.min(200, size), offset: append ? jobs.length : 0 });
  if (q.value.trim()) params.set("q", q.value.trim());
  if (status.value) params.set("status", status.value);
  const page = await api(`/jobs?${params}`);
  if (ticket !== request) return; // a newer search already answered
  jobs = append ? [...jobs, ...page.items.filter((job) => !jobs.some((known) => known.id === job.id))] : page.items;
  total = page.total;
  for (const job of page.items) statuses.set(job.id, job.status);
  $("#problem").replaceChildren();
  render();
}

const reload = (options) => load(options).catch((error) => $("#problem").replaceChildren(errorLine(error.message)));

function facts(job) {
  const language = job.language && languageName(job.language);
  return [
    job.duration && formatDuration(job.duration),
    language,
    job.options.task === "translate" && "translated to English",
    ...Object.entries(job.translations).filter(([, t]) => t.ready).map(([code]) => `translated to ${languageName(code)}`),
    job.source.type === "legacy" && "from an older version, text only",
    job.status === "failed" && job.error?.message,
    expiryText(job),
  ].filter(Boolean).join(", ");
}

function row(job) {
  const title = el("a", { href: `/jobs/${job.id}`, dir: "auto" }, job.title);
  const more = el("div", { class: "menu", popover: true });
  const moreButton = el("button", { class: "btn btn-quiet btn-icon", type: "button", "aria-label": `More for ${job.title}`, title: "More" }, icon("more"));
  more.append(...[
    el("button", {
      type: "button",
      onclick: () => {
        renaming = job.id;
        renameInline(job, title, (updated) => {
          renaming = null;
          if (updated) replace(updated);
          rowOf(job.id)?.querySelector("a")?.focus();
        });
      },
    }, icon("pencil"), "Rename"),
    job.source.type === "legacy" ? null : el("button", {
      type: "button",
      onclick: async () => {
        try {
          replace(await setKeep(job, !job.keep));
          toast(job.keep ? "The cleanup rules apply to it again" : "Kept until you delete it");
        } catch (error) {
          toast(error.message);
        }
      },
    }, icon(job.keep ? "restore" : "check"), job.keep ? "Stop keeping" : "Keep"),
    el("button", { type: "button", onclick: () => removeJob(job) }, icon("trash"), "Delete"),
  ].filter(Boolean));
  wireMenu(moreButton, more);

  const actions = el("div", { class: "job-actions" });
  if (job.status === "completed" || job.status === "translating") {
    const menu = el("div", { class: "menu", popover: true }, exportLinks(job, askedLanguage(job)));
    const button = el("button", { class: "btn", type: "button", "aria-label": `Export ${job.title}` }, icon("download"), "Export");
    wireMenu(button, menu);
    actions.append(button, menu);
  } else {
    actions.append(el("a", { class: "btn", href: `/jobs/${job.id}`, "aria-label": `Open ${job.title}` }, isActive(job) ? "Progress" : "Details"));
  }
  actions.append(moreButton, more);

  return el("div", { class: "job-row", role: "listitem" },
    el("div", { class: "job-main" }, title, el("span", { class: "hint" }, facts(job))),
    statusLabel(job),
    el("span", { class: "hint job-date" }, formatDate(job.created_at)),
    actions);
}

const rowOf = (id) => list.querySelector(`[data-id="${id}"]`);

async function removeJob(job) {
  if (!(await confirmDelete(job))) return;
  try {
    await api(`/jobs/${job.id}`, { method: "DELETE" });
    drop(job.id);
    toast(`Deleted “${job.title}”`);
    q.focus({ preventScroll: true });
  } catch (error) {
    toast(error.message);
  }
}

function replace(job) {
  const i = jobs.findIndex((known) => known.id === job.id);
  if (i < 0) return;
  jobs[i] = job;
  render();
}

// Progress changes only words, and an open menu or a rename must survive any update.
function patchRow(node, job) {
  const before = node.job;
  if (before.status === job.status && before.title === job.title && before.keep === job.keep && askedLanguage(before) === askedLanguage(job)) {
    node.querySelector(".status").replaceWith(statusLabel(job));
    node.querySelector(".job-main .hint").textContent = facts(job);
    node.job = job;
    return true;
  }
  return renaming === job.id || Boolean(node.querySelector(":popover-open"));
}

function drop(id) {
  const before = jobs.length;
  jobs = jobs.filter((job) => job.id !== id);
  total -= before - jobs.length;
  render();
}

function render() {
  const filtered = Boolean(q.value.trim() || status.value);
  syncRows(list, jobs, row, patchRow);
  list.hidden = !jobs.length;
  $("#count").textContent = jobs.length ? plural(total, filtered ? "match" : "job").replace("matchs", "matches") : "";
  $("#empty").hidden = Boolean(jobs.length) || filtered;
  $("#nothing").hidden = Boolean(jobs.length) || !filtered;
  $("#filters").hidden = !jobs.length && !filtered;
  $("#nothing-title").textContent = q.value.trim() ? `Nothing found for “${q.value.trim()}”` : "No jobs with this status";
  $("#more-row").hidden = jobs.length >= total;
}

function search() {
  const params = new URLSearchParams();
  if (q.value.trim()) params.set("q", q.value.trim());
  if (status.value) params.set("status", status.value);
  history.replaceState(null, "", params.size ? `?${params}` : location.pathname);
  reload();
}

let timer;
q.addEventListener("input", () => {
  clearTimeout(timer);
  timer = setTimeout(search, 200);
});
status.addEventListener("change", search);
$("#filters").addEventListener("submit", (e) => {
  e.preventDefault();
  search();
});
$("#clear").addEventListener("click", () => {
  q.value = status.value = "";
  search();
  q.focus();
});
$("#more").addEventListener("click", () => reload({ append: true }));

reload();
api("/system").then((system) => {
  knowModels(system);
  for (const node of list.children) if (node.job.stage === "loading_model") patchRow(node, node.job);
}).catch(() => {}); // only the size of a model comes from it
watch({
  onJob: (job) => {
    const known = jobs.find((item) => item.id === job.id);
    const moved = statuses.get(job.id) !== job.status;
    statuses.set(job.id, job.status);
    if (known && !(status.value && moved)) replace(job);
    else if (moved) reload({ size: Math.max(PAGE, jobs.length) }); // it may enter or leave this list
  },
  onDeleted: drop,
  onSync: () => load({ size: Math.max(PAGE, jobs.length) }),
});
