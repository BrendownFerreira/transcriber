import { api, exportText, transcriptPath, watch } from "./api.js";
import {
  $, announce, askedLanguage, confirmCancel, confirmDelete, confirmDialog, el, errorLine, expiryText, exportLinks, formatDuration, isActive, knowModels, languageName,
  modelSize, pendingLanguage, setKeep, showProgress, statusText, textLanguage, toast, translationModel, wireMenu,
} from "./ui.js";

const id = $("#job").dataset.id;
let job = null;
let opened = false; // the transcript is on screen: later events only refresh the title
let editor = null;
let models = [];
let targets = null; // languages and models of translation
let version = null; // language of the translation on screen, null for the original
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
    Translation: options.task === "translate" ? "To English" : options.target_language && `To ${languageName(options.target_language)}`,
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
    const query = new URLSearchParams(location.search);
    const asked = query.get("language");
    version = asked ? (job.translations[asked]?.ready ? asked : null) : askedLanguage(job);
    const here = version ?? textLanguage(job) ?? "";
    $("#to-editor").href = `?view=editor&language=${here}`;
    $("#to-text").href = `/jobs/${id}?language=${here}`;
    if (!job.timed || query.get("view") !== "editor") return await text();
    $("#editor-language").textContent = Object.values(job.translations).some((t) => t.ready) ? languageName(here) : "";
    const transcript = await api(transcriptPath(id, version));
    const { openEditor } = await import("./editor.js");
    show("editor"); // measured by the editor, so it is visible first
    editor = openEditor(job, transcript, version);
  } catch (error) {
    opened = false;
    if (error.status === 404) missing();
    else message("The transcript did not open", error.message ?? "Try again.", () => update(job));
  }
}

async function text() {
  const content = await exportText(id, version);
  $("#text").replaceChildren(...content.split(/\n+/).filter(Boolean).map((line) => el("p", { dir: "auto" }, line)));
  $("#text-facts").textContent = [
    job.duration && formatDuration(job.duration),
    job.language && languageName(job.language),
    version && `translated to ${languageName(version)}`,
    !version && job.options.task === "translate" && "translated to English",
  ].filter(Boolean).join(", ");
  $("#text-export-menu").replaceChildren(...exportLinks(job, version));
  $("#text-old").hidden = job.timed;
  $("#to-editor").hidden = !job.timed;
  $("#text-empty").hidden = Boolean(content);
  $("#text-copy").disabled = !content;
  translation();
  show("view-text");
}

// ---- translation ----

const failure = (code) => `${languageName(code)}: ${job.translations[code].error?.message ?? "The translation failed."}`;
const PANEL = { cancel: "Cancel", retry: "Try again", again: "Translate again" };

function translation(before = job) {
  const ready = Object.keys(job.translations).filter((code) => job.translations[code].ready);
  const link = (code, label, current) => el("a", { href: `?language=${code}`, "aria-current": current && "true" }, label);
  const original = textLanguage(job);
  $("#versions").hidden = !ready.length;
  $("#versions").replaceChildren(
    link(original ?? "original", `${original ? languageName(original) : "Original"} (original)`, !version),
    ...ready.map((code) => link(code, languageName(code), code === version)));

  const pending = pendingLanguage(job);
  const failed = (code) => job.translations[code]?.status === "failed";
  const stale = version && job.translations[version].stale;
  // What is on screen comes first.
  const broken = failed(version) ? version : !stale && Object.keys(job.translations).find(failed);
  let state = null;
  if (pending) state = [pending, "cancel", `${languageName(pending)}: ${statusText(job)}`];
  else if (broken) state = [broken, "retry", failure(broken)];
  else if (stale) state = [version, "again", "The original was corrected after this translation."];
  const held = document.activeElement === $("#translation-act");
  $("#translation").hidden = !state;
  $("#translate").hidden = !job.timed || Boolean(pending) || $("#text-empty").hidden === false;
  if (state) {
    const [code, action, text] = state;
    $("#translation-text").textContent = text;
    const button = $("#translation-act");
    button.textContent = PANEL[action];
    button.onclick = async () => {
      if (action !== "cancel") return askTranslation(code, button);
      await act("cancel", button);
      if ($("#translation").hidden) $("#translate").focus({ preventScroll: true });
    };
  }

  if (held && !state) $("#translate").focus({ preventScroll: true });

  const done = pendingLanguage(before);
  if (!done || pending) return;
  const { status } = job.translations[done];
  if (status === "failed") (done === broken ? announce : toast)(failure(done));
  if (status !== "completed") return;
  announce(`${languageName(done)} translation ready`);
  if (done === version) text().catch((error) => toast(error.message));
  else toast(`${languageName(done)} translation ready. Open it above the text.`);
}

async function askTranslation(language, button, lost = job.translations[language]?.edited) {
  if (lost && !(await confirmDialog({
    title: "Translate again?",
    body: `The corrections made to the ${languageName(language)} text are lost. The original stays.`,
    action: "Translate again",
  }))) return;
  button.disabled = true;
  try {
    update(await api(`/jobs/${id}/translations`, { method: "POST", json: { language, replace_edited: Boolean(lost) } }));
    announce($("#translation-text").textContent);
    button.disabled = false; // it may be the one that gets the focus
    $("#translation-act").focus({ preventScroll: true });
  } catch (error) {
    if (error.code === "translation_edited" && !lost) return await askTranslation(language, button, true);
    toast(error.message);
  } finally {
    button.disabled = false;
  }
}

function translateHint() {
  const model = targets.models.find((m) => m.id === translationModel(textLanguage(job), $("#translate-to").value));
  $("#translate-hint").textContent = model.downloaded ? "" : `The first time downloads ${modelSize(model)}. Later it works offline.`;
}
$("#translate-to").addEventListener("change", translateHint);
$("#translate").addEventListener("click", () => {
  if (!targets) return toast("Still reading the languages. Try again in a moment.");
  const select = $("#translate-to");
  const languages = targets.languages.filter(({ code }) => code !== textLanguage(job));
  select.replaceChildren(...languages.map(({ code, name }) => el("option", { value: code }, name)));
  const mine = navigator.language.split("-")[0];
  if (languages.some(({ code }) => code === mine)) select.value = mine;
  translateHint();
  $("#translate-dialog").returnValue = "";
  $("#translate-dialog").showModal();
});
$("#translate-dialog").addEventListener("close", ({ target }) => {
  if (target.returnValue === "yes") askTranslation($("#translate-to").value, $("#translate"));
});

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
  const before = job ?? next;
  job = next;
  storage();
  for (const title of document.querySelectorAll("[data-title]")) title.textContent = job.title;
  if (opened) {
    if (!$("#view-text").hidden) translation(before);
    return;
  }
  facts();
  if (job.status === "completed" || job.status === "translating") finished();
  else if (isActive(job)) progress();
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
  targets = system.translation;
  knowModels(system);
  if (job && !opened) update(job);
}).catch(() => {}); // only names and sizes come from it

watch({
  onJob: (next) => next.id === id && update(next),
  onDeleted: (gone) => gone === id && missing(),
  onSync: refresh,
});
