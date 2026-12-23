import { api, exportText, watch } from "./api.js";
import {
  $, announce, confirmCancel, confirmDelete, el, errorLine, expiryText, exportLinks, formatDuration, isActive, knowModels, languageName, modelSize, setKeep, showProgress,
  statusText, toast, wireMenu,
} from "./ui.js";

const id = $("#job").dataset.id;
let job = null;
let opened = false; // the transcript is on screen: later events only refresh the title
let editor = null;
let models = [];
let announced = "";

function show(view) {
  for (const section of document.querySelectorAll("#job > *")) section.hidden = section.id !== view;
  document.body.classList.toggle("is-editor", view === "editor");
}

function message(title, text, retry = null) {
  editor?.close();
  $("#message-title").textContent = title;
  $("#message-text").textContent = text;
  const button = $("#message-retry");
  button.hidden = !retry;
  button.onclick = retry;
  document.title = `${title} - Transcriber`;
  show("view-message");
}

const missing = () => message("This job does not exist", "It may have been deleted, or the address is incomplete. Look for it in the library.");

const modelName = () => models.find((m) => m.id === job.options.model)?.label ?? job.options.model;

function facts() {
  const { options, source } = job;
  const list = {
    Model: modelName(),
    Language: job.language ? languageName(job.language) : "Detected from the audio",
    Translation: options.task === "translate" ? "To English" : null,
    Duration: job.duration ? formatDuration(job.duration) : null,
    Link: source.url,
    Storage: expiryText(job) || null,
  };
  for (const dl of document.querySelectorAll("[data-facts]")) {
    dl.replaceChildren(...Object.entries(list).filter(([, value]) => value)
      .flatMap(([name, value]) => [el("dt", {}, name), el("dd", {}, value)]));
  }
}

function explain() {
  if (job.status === "queued") {
    return "One job runs at a time, so this one starts when those before it finish. You can close this page: the work goes on.";
  }
  if (job.status === "downloading") return "Getting the media from the link.";
  if (job.stage === "loading_model") {
    const model = models.find((m) => m.id === job.options.model);
    if (model?.downloaded) return "Reading the model from disk. This takes a moment.";
    const size = model && modelSize(model) ? `, about ${modelSize(model)}` : "";
    return `The first run with the ${modelName()} model downloads it${size}. Later runs start right away and work offline.`;
  }
  return "The text opens here when the whole file is done. You can close this page: the work goes on.";
}

function progress() {
  const percent = job.progress === null || job.status === "queued" ? null : Math.round(job.progress);
  const label = statusText({ ...job, progress: null });
  $("#now").textContent = label;
  $("#percent").textContent = percent === null ? "" : `${percent}%`;
  $("#explain").textContent = explain();
  show("view-progress");
  const bar = $("#live");
  showProgress(bar, job);
  bar.setAttribute("aria-valuetext", percent === null ? label : `${label}, ${percent}%`);
  if (percent === null) bar.removeAttribute("aria-valuenow");
  else bar.setAttribute("aria-valuenow", percent);
  document.title = `${percent === null ? label : `${percent}%`} - ${job.title}`;

  const step = `${label}${percent === null ? "" : ` ${Math.floor(percent / 10) * 10}%`}`; // every 10% is enough to hear
  if (step !== announced) announce(announced = step);
}

function stopped() {
  const failed = job.status === "failed";
  $("#stopped").replaceChildren(failed
    ? errorLine(job.error?.message ?? "The job failed. Try again.")
    : el("p", {}, "This job was cancelled. Nothing was transcribed."));
  $("#retry").hidden = job.source.type !== "url" && !job.media.available;
  show("view-stopped");
  document.title = `${statusText(job)} - ${job.title}`;
}

async function finished() {
  opened = true;
  try {
    document.title = `${job.title} - Transcriber`;
    if (!job.timed || new URLSearchParams(location.search).get("view") !== "editor") return await text();
    const transcript = await api(`/jobs/${id}/transcript`);
    const { openEditor } = await import("./editor.js");
    show("editor"); // measured by the editor, so it is visible first
    editor = openEditor(job, transcript);
  } catch (error) {
    opened = false;
    if (error.status === 404) missing();
    else message("The transcript did not open", error.message ?? "Try again.", () => update(job));
  }
}

async function text() {
  const content = await exportText(id);
  $("#text").replaceChildren(...content.split(/\n+/).filter(Boolean).map((line) => el("p", { dir: "auto" }, line)));
  $("#text-facts").textContent = [
    job.duration && formatDuration(job.duration),
    job.language && languageName(job.language),
    job.options.task === "translate" && "translated to English",
  ].filter(Boolean).join(", ");
  $("#text-export-menu").replaceChildren(...exportLinks(job));
  $("#text-old").hidden = job.timed;
  $("#to-editor").hidden = !job.timed;
  $("#text-empty").hidden = Boolean(content);
  $("#text-copy").disabled = !content;
  show("view-text");
}
$("#text-copy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText([...$("#text").children].map((p) => p.textContent).join(job.timed ? "\n\n" : "\n"));
    toast("Text copied");
  } catch {
    toast("The browser blocked the copy. Select the text or export it as TXT.");
  }
});
wireMenu($("#text-export"), $("#text-export-menu"));

function storage() {
  const text = expiryText(job);
  $("#text-expiry").textContent = text && `${text[0].toUpperCase()}${text.slice(1)}.`;
  const button = $("#keep");
  button.hidden = job.source.type === "legacy" || !text;
  button.textContent = job.keep ? "Stop keeping" : "Keep it";
}
$("#keep").addEventListener("click", async ({ currentTarget }) => {
  currentTarget.disabled = true;
  try {
    update(await setKeep(job, !job.keep));
    announce($("#text-expiry").textContent || "The cleanup rules apply to it again");
  } catch (error) {
    toast(error.message);
  } finally {
    currentTarget.disabled = false;
  }
});

function update(next) {
  job = next;
  storage();
  for (const title of document.querySelectorAll("[data-title]")) title.textContent = job.title;
  if (opened) return;
  facts();
  if (isActive(job)) progress();
  else if (job.status === "completed") finished();
  else stopped();
}

async function act(path, button) {
  button.disabled = true;
  try {
    update(await api(`/jobs/${id}/${path}`, { method: "POST" }));
  } catch (error) {
    if (error.status === 409) update(await api(`/jobs/${id}`)); // it finished meanwhile
    toast(error.message);
  } finally {
    button.disabled = false;
  }
}
$("#cancel").addEventListener("click", async ({ currentTarget }) => {
  if (await confirmCancel(job)) act("cancel", currentTarget);
});
$("#retry").addEventListener("click", (e) => act("retry", e.currentTarget));
$("#delete").addEventListener("click", async () => {
  if (!(await confirmDelete(job))) return;
  try {
    await api(`/jobs/${id}`, { method: "DELETE" });
    location.href = "/library";
  } catch (error) {
    $("#stopped-problem").replaceChildren(errorLine(error.message));
  }
});

async function refresh() {
  try {
    update(await api(`/jobs/${id}`));
  } catch (error) {
    if (error.status === 404) missing();
    else if (!job) message("Transcriber is not responding", "Check that it is still running. This page keeps trying.", refresh);
    throw error;
  }
}

api("/system").then((system) => {
  models = system.models;
  knowModels(models);
  if (job && !opened) update(job);
}).catch(() => {}); // only names and sizes come from it

watch({
  onJob: (next) => next.id === id && update(next),
  onDeleted: (gone) => gone === id && missing(),
  onSync: refresh,
});
