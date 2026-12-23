import { api, upload, watch } from "./api.js";
import {
  $, announce, confirmCancel, el, errorLine, formatBytes, formatDate, formatDuration, icon, isActive, knowModels, modelSize, plural,
  showProgress, statusLabel, statusText, sync, syncRows, toast, translationModel,
} from "./ui.js";

const SAVED = "transcriber.options";
const HINTS = [
  [/^tiny/, "For a quick draft. Expect mistakes."],
  [/^base/, "Quick, fine for clear speech."],
  [/^small/, "A good balance for most videos."],
  [/^medium/, "Handles accents and noise better, slower."],
  [/turbo/, "Close to the best quality in less time."],
  [/^large/, "Best quality, slowest. A graphics card helps."],
];

const form = $("#new-job");
const url = $("#url");
const language = $("#language");
const target = $("#target");
let file = null;
let system = null;
let current = null; // upload in progress

// ---- source ----

function showProblem(message) {
  $("#problem").replaceChildren(...(message ? [errorLine(message)] : []));
}

function setFile(chosen) {
  file = chosen;
  showProblem(null);
  $("#drop-empty").hidden = Boolean(file);
  $("#drop-chosen").hidden = !file;
  if (!file) return;
  url.value = "";
  url.removeAttribute("aria-invalid");
  $("#file-name").textContent = file.name;
  $("#file-size").textContent = formatBytes(file.size);
  announce(`${file.name}, ${formatBytes(file.size)}, ready to transcribe`);
  showProblem(fileProblem());
}

function fileProblem() {
  if (!file.size) return "This file is empty. Choose another one.";
  if (system && file.size > system.max_upload_mb * 1024 ** 2) {
    return `This file has ${formatBytes(file.size)} and the limit is ${formatBytes(system.max_upload_mb * 1024 ** 2)}. Raise MAX_UPLOAD_MB or export a smaller file.`;
  }
  return null;
}

$("#choose").addEventListener("click", () => $("#file").click());
$("#file").addEventListener("change", (e) => {
  if (e.target.files[0]) setFile(e.target.files[0]);
  e.target.value = "";
  $("#remove-file").focus();
});
$("#remove-file").addEventListener("click", () => {
  setFile(null);
  $("#choose").focus();
});
url.addEventListener("input", () => {
  url.removeAttribute("aria-invalid");
  showProblem(null);
  if (url.value && file) setFile(null);
});

const hasFiles = (e) => e.dataTransfer?.types.includes("Files");
let depth = 0; // dragenter and dragleave also fire for every child
addEventListener("dragenter", (e) => {
  if (hasFiles(e) && !current && ++depth) form.classList.add("is-over");
});
addEventListener("dragleave", (e) => {
  if (hasFiles(e) && depth && !--depth) form.classList.remove("is-over");
});
addEventListener("dragover", (e) => hasFiles(e) && e.preventDefault());
addEventListener("drop", (e) => {
  if (!hasFiles(e)) return;
  e.preventDefault();
  depth = 0;
  form.classList.remove("is-over");
  if (current) return;
  const { files } = e.dataTransfer;
  if (files[0]) setFile(files[0]);
  if (files.length > 1) toast(`One file at a time: using ${files[0].name}`);
});

// ---- options ----

const chosenModel = () => $("#models input:checked")?.value;

function options() {
  const english = target.value === "en"; // Whisper does it alone, without a second model
  const spoken = target.value === language.value;
  return {
    language: language.value || null, model: chosenModel() ?? null,
    task: english && !spoken ? "translate" : "transcribe", target_language: english ? null : target.value || null,
  };
}

function targetHint(model) {
  if (!target.value) return "The text stays in the spoken language.";
  if (target.value === language.value) return "It is the spoken language, so nothing is translated.";
  if (target.value === "en") {
    return /turbo/.test(model ?? "")
      ? "The turbo model was not trained to translate. Choose another model."
      : "The transcription model writes the text in English.";
  }
  const missing = (source) => {
    const found = system?.translation.models.find((m) => m.id === translationModel(source, target.value));
    return found && !found.downloaded ? modelSize(found) : "";
  };
  const text = "Translated after the transcription. You get both texts.";
  if (language.value || target.value !== "pt") {
    const size = missing(language.value);
    return size ? `${text} The first time downloads ${size}.` : text;
  }
  const sizes = [missing("en") && `${missing("en")} for English`, missing("") && `${missing("")} for other languages`].filter(Boolean);
  return sizes.length ? `${text} The first time downloads ${sizes.join(", or ")}.` : text;
}

function optionsChanged() {
  const { model } = options();
  const info = system?.models.find((m) => m.id === model);
  $("#target-hint").textContent = targetHint(model);
  $("#summary").textContent = info
    ? [language.value ? language.selectedOptions[0].text : "Language detected", `${info.label} model`,
      target.value && target.value !== language.value ? `translated to ${target.selectedOptions[0].text}` : null, info.downloaded ? null : `downloads ${modelSize(info) || "the model"} first`].filter(Boolean).join(", ")
    : "";
}

function modelRow(model, checked) {
  return el("label", {},
    el("input", { type: "radio", name: "model", value: model.id, form: "new-job", checked }),
    el("strong", {}, model.label),
    el("span", { class: "hint" }, HINTS.find(([id]) => id.test(model.id))?.[1] ?? ""),
    el("span", { class: "size" }, modelSize(model), model.downloaded ? el("b", {}, icon("check"), "Downloaded") : el("div", { class: "hint" }, "Not downloaded")));
}

async function loadSystem() {
  system = await api("/system");
  knowModels(system);
  renderQueue();
  const saved = JSON.parse(localStorage.getItem(SAVED) ?? "{}");
  language.append(...system.languages.map((l) => el("option", { value: l.code }, l.name)));
  if (system.languages.some((l) => l.code === saved.language)) language.value = saved.language;
  target.append(...system.translation.languages.map((l) => el("option", { value: l.code }, l.name)));
  const wanted = saved.task === "translate" ? "en" : saved.target_language;
  if (system.translation.languages.some((l) => l.code === wanted)) target.value = wanted;
  const model = system.models.some((m) => m.id === saved.model) ? saved.model : system.default_model;
  $("#models").replaceChildren(...system.models.map((m) => modelRow(m, m.id === model)));
  $("#limit").textContent = `Up to ${formatBytes(system.max_upload_mb * 1024 ** 2)}. The file stays on this computer.`;
  if (file) showProblem(fileProblem());
  optionsChanged();
}

for (const control of [language, target, $("#models")]) {
  control.addEventListener("change", () => {
    localStorage.setItem(SAVED, JSON.stringify(options()));
    optionsChanged();
  });
}

// Not remembered, so that one choice to remove never applies to the next files.
function mediaRule() {
  const { value } = $("#after");
  // Both choices promise that something stays, so the rule for whole jobs is off too.
  return value === "" ? {} : { media_days: value === "0" ? 0 : value, job_days: "forever" };
}

// ---- submit ----

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (current) return;
  showProblem(null);
  const link = url.value.trim();
  if (!file && !link) return showProblem("Choose a file or paste a link first.");
  if (file && fileProblem()) return showProblem(fileProblem());
  if (!file && !(/^https?:\/\//i.test(link) && URL.canParse(link))) {
    url.setAttribute("aria-invalid", "true");
    url.focus();
    return showProblem("This is not a full link. It should start with https://");
  }
  const button = $("#go button");
  button.disabled = true;
  try {
    const job = file ? await sendFile() : await api("/jobs/url", { method: "POST", json: { url: link, ...options(), ...mediaRule() } });
    file = null;
    setFile(null);
    url.value = "";
    $("#after").value = "";
    put(job);
    toast("Added to the queue");
  } catch (error) {
    if (error.code !== "aborted") showProblem(error.message);
  } finally {
    button.disabled = false;
  }
});

async function sendFile() {
  const data = new FormData();
  for (const [key, value] of Object.entries(options())) if (value) data.append(key, value);
  for (const [key, value] of Object.entries(mediaRule())) data.append(key, value);
  data.append("file", file);
  const bar = $("#upload-bar");
  let announced = 0;
  const progress = (loaded, total) => {
    const percent = Math.floor((loaded / total) * 100);
    bar.setAttribute("aria-valuenow", percent);
    bar.firstElementChild.style.transform = `scaleX(${loaded / total})`;
    $("#upload-amount").textContent = percent < 100 ? `${formatBytes(loaded)} of ${formatBytes(total)}` : "Saving";
    if (percent >= announced + 25) announce(`Upload ${announced = percent}%`);
  };
  $("#upload-name").textContent = `Copying ${file.name}`;
  progress(0, file.size);
  toggleUpload(true);
  current = upload(data, progress);
  $("#cancel-upload").focus();
  try {
    return await current.done;
  } finally {
    current = null;
    toggleUpload(false);
    $("#go button").disabled = false;
    $("#go button").focus({ preventScroll: true });
  }
}

function toggleUpload(on) {
  $("#uploading").hidden = !on;
  $("#ways").hidden = on;
  $("#go").hidden = on;
}

$("#cancel-upload").addEventListener("click", () => current?.abort());
addEventListener("beforeunload", (e) => current && e.preventDefault());

// ---- queue ----

const jobs = new Map();
const rows = new Map(); // running jobs keep their row, so the bar moves and the focus stays

function put(job) {
  const before = jobs.get(job.id);
  jobs.set(job.id, job);
  if (before && before.status !== job.status && !isActive(job)) announce(`${job.title}: ${statusText(job)}`);
  renderQueue();
}

function queueRow(job) {
  let row = rows.get(job.id);
  if (!row) {
    const link = el("a", { href: `/jobs/${job.id}`, dir: "auto" });
    const line = el("div", { class: "line" });
    const cancel = el("button", {
      class: "btn", type: "button",
      onclick: async () => {
        if (!(await confirmCancel(jobs.get(job.id)))) return;
        cancel.disabled = true;
        try {
          put(await api(`/jobs/${job.id}/cancel`, { method: "POST" }));
        } catch (error) {
          toast(error.message);
          cancel.disabled = false;
        }
      },
    }, "Cancel");
    const bar = el("div", { class: "progress", "aria-hidden": "true" }, el("div"));
    row = { root: el("div", { class: "queue-item" }, link, cancel, line, bar), link, line, cancel, bar };
    rows.set(job.id, row);
  }
  row.link.textContent = job.title;
  row.cancel.setAttribute("aria-label", `Cancel ${job.title}`);
  row.line.replaceChildren(statusLabel(job), ...(job.duration ? [formatDuration(job.duration)] : []));
  row.bar.hidden = job.stage === "queued";
  showProgress(row.bar, job);
  return row.root;
}

function recentRow(job) {
  return el("div", { class: "queue-item" },
    el("a", { href: `/jobs/${job.id}`, dir: "auto" }, job.title),
    el("div", { class: "line" }, statusLabel(job),
      job.duration ? el("span", {}, formatDuration(job.duration)) : null, el("span", {}, formatDate(job.finished_at ?? job.created_at))));
}

function renderQueue() {
  const all = [...jobs.values()];
  const active = all.filter(isActive).sort((a, b) => (a.queue_position ?? 0) - (b.queue_position ?? 0));
  const recent = all.filter((job) => !isActive(job))
    .sort((a, b) => (b.finished_at ?? b.created_at).localeCompare(a.finished_at ?? a.created_at)).slice(0, 5);
  const focused = [...rows].find(([, row]) => row.root.contains(document.activeElement))?.[0];
  sync($("#queue"), active.map(queueRow));
  for (const id of rows.keys()) if (!active.some((job) => job.id === id)) rows.delete(id);
  $("#queue-count").textContent = active.length ? plural(active.length, "job") : "";
  $("#queue-empty").hidden = active.length > 0;
  $("#recent-section").hidden = !recent.length;
  syncRows($("#recent"), recent, recentRow);
  // The job someone was on just finished: follow it to the other list.
  if (focused && !rows.has(focused)) $(`#recent [data-id="${CSS.escape(focused)}"] a`)?.focus({ preventScroll: true });
}

loadSystem().catch((error) => {
  $("#models").replaceChildren(errorLine(error.message));
});

watch({
  onJob: put,
  onDeleted: (id) => {
    jobs.delete(id);
    renderQueue();
  },
  onSync: async () => {
    const [newest, ...active] = await Promise.all(
      ["", "&status=queued", "&status=downloading", "&status=transcribing", "&status=translating"].map((filter) => api(`/jobs?limit=200${filter}`)));
    jobs.clear();
    for (const page of [newest, ...active]) for (const job of page.items) jobs.set(job.id, job);
    renderQueue();
  },
});
