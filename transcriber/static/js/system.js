import { api } from "./api.js";
import { wireSingleKeys } from "./shortcuts.js";
import { $, confirmDialog, el, errorLine, formatBytes, icon, modelSize, plural, toast } from "./ui.js";

wireSingleKeys(document);

const CHOICES = {
  media_days: [["forever", "Keep until I delete it"], [0, "Remove when the text is ready"], ...days(1, 7, 30, 90)],
  job_days: [["forever", "Keep until I delete it"], ...days(7, 30, 90, 365)],
  model_idle_minutes: [[0, "Keep loaded"], ...minutes(5, 10, 30, 60)],
};
const HINTS = {
  media_days: "It takes most of the space. Without it, the text stays but you cannot listen to it.",
  job_days: "The text goes too. Export what you need first.",
  model_idle_minutes: "The next job waits a moment while it loads again.",
  default_model: "Used when a job does not choose one.",
};
function days(...list) { return list.map((n) => [n, `Remove after ${plural(n, "day")}`]); }
function minutes(...list) { return list.map((n) => [n, `Release after ${n} minutes`]); }

let system;
try {
  system = await api("/system");
  show(system);
  $("#forget").hidden = !system.key_required;
  showSettings(await api("/settings"));
  while (system.device === null) {
    await new Promise((resolve) => setTimeout(resolve, 1000));
    system = await api("/system");
    show(system);
  }
} catch (error) {
  $("#facts").replaceChildren();
  $("#problem").replaceChildren(errorLine(error.message));
}

function showSettings({ values, locked }) {
  for (const [name, value] of Object.entries(values)) {
    const select = $(`#${name}`);
    const choices = [...(CHOICES[name] ?? system.models.map((model) => [model.id, model.label]))];
    // A value another program set may not be one of the usual ones.
    if (!choices.some(([choice]) => choice === value)) choices.push(...(name === "model_idle_minutes" ? minutes(value) : days(value)));
    select.replaceChildren(...choices.map(([choice, label]) => el("option", { value: String(choice), selected: choice === value }, label)));
    select.disabled = locked.includes(name);
    $(`#${name}-hint`).textContent = locked.includes(name) ? "Set by the server, so it cannot change here." : HINTS[name];
  }
  $("#settings").removeAttribute("aria-busy");
}

$("#settings").addEventListener("change", async ({ target }) => {
  $("#settings-problem").replaceChildren();
  const value = /^\d+$/.test(target.value) ? Number(target.value) : target.value;
  try {
    showSettings(await api("/settings", { method: "PATCH", json: { [target.name]: value } }));
    toast("Saved");
    if (target.name === "default_model") show(system = await api("/system"));
  } catch (error) {
    $("#settings-problem").replaceChildren(errorLine(error.message));
    api("/settings").then(showSettings).catch(() => {}); // back to what is saved
  }
});
$("#settings").addEventListener("submit", (e) => e.preventDefault());

$("#forget").addEventListener("click", async () => {
  try {
    await api("/session", { method: "DELETE" });
    location.assign("/key");
  } catch (error) {
    toast(error.message);
  }
});

// ---- clean now ----

const dialog = $("#clean-dialog");
let asked = 0;
const cleanup = (dry_run) => api("/cleanup", {
  method: "POST", json: { [$("#clean-what").value]: Number($("#clean-age").value), dry_run },
});

function amount({ jobs, media, bytes }) {
  return [jobs && plural(jobs, "job"), media && plural(media, "media file"), formatBytes(bytes)].filter(Boolean).join(", ");
}

async function preview() {
  const ticket = ++asked;
  $("#clean-go").disabled = true;
  $("#clean-preview").textContent = "Checking…";
  let text;
  let some = false;
  try {
    const found = await cleanup(true);
    some = found.jobs + found.media > 0;
    text = some ? `Removes ${amount(found)}.` : "Nothing to remove.";
  } catch (error) {
    text = error.message;
  }
  if (ticket !== asked) return; // another choice was made meanwhile
  $("#clean-preview").textContent = text;
  $("#clean-go").disabled = !some;
}
$("#clean").addEventListener("click", () => {
  dialog.showModal();
  preview();
});
dialog.addEventListener("change", preview);
$("#clean-go").addEventListener("click", async () => {
  $("#clean-go").disabled = true;
  try {
    const removed = await cleanup(false);
    dialog.close();
    toast(`Removed ${amount(removed)}`);
    show(system = await api("/system"));
  } catch (error) {
    $("#clean-preview").textContent = error.message;
  }
});

async function removeModel(model) {
  const sure = await confirmDialog({
    title: `Remove the ${model.label} model?`,
    body: `It frees ${modelSize(model) || "its space"}. Other programs may use the same file. The next job that needs it downloads it again.`,
    action: "Remove",
  });
  if (!sure) return;
  try {
    await api(`/models/${encodeURIComponent(model.id)}`, { method: "DELETE" });
    toast(`Removed the ${model.label} model`);
    show(system = await api("/system"));
    $("#models-title").focus();
  } catch (error) {
    toast(error.message);
  }
}

function show(system) {
  const facts = {
    "Runs on": system.device_name ? `${system.device_name} (${system.device})` : system.device ?? "Checking…",
    Engine: system.engine,
    "Also installed": system.engines.filter((name) => name !== system.engine).join(", "),
    Queue: `${system.queue.waiting} waiting${system.queue.limit ? `, at most ${system.queue.limit}` : ""}`,
    "Upload limit": formatBytes(system.max_upload_mb * 1024 ** 2),
    "Saved in": system.storage.path,
    "Space used": `${formatBytes(system.storage.used_bytes)}, ${formatBytes(system.storage.free_bytes)} free`,
    Version: system.version,
  };
  $("#facts").replaceChildren(...Object.entries(facts).filter(([, value]) => value)
    .flatMap(([name, value]) => [el("dt", {}, name), el("dd", {}, value)]));
  $("#models").replaceChildren(...[...system.models, ...system.translation.models].map((model) => el("tr", {},
    el("td", {}, el("strong", {}, model.label), model.id === system.default_model ? " (default)" : ""),
    el("td", {}, modelSize(model)),
    el("td", {}, model.downloaded
      ? el("span", { class: "status", "data-status": "completed" }, icon("check"), "Downloaded")
      : el("span", { class: "hint" }, "Not downloaded")),
    el("td", {}, model.downloaded && model.size_mb
      ? el("button", { class: "btn btn-quiet btn-icon", type: "button", "aria-label": `Remove the ${model.label} model`, title: "Remove", onclick: () => removeModel(model) }, icon("trash"))
      : null))));
}
