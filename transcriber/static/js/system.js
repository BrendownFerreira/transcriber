import { api } from "./api.js";
import { wireSingleKeys } from "./shortcuts.js";
import { $, el, errorLine, formatBytes, icon, modelSize } from "./ui.js";

wireSingleKeys(document);

try {
  let system = await api("/system");
  show(system);
  while (system.device === null) {
    await new Promise((resolve) => setTimeout(resolve, 1000));
    system = await api("/system");
    show(system);
  }
} catch (error) {
  $("#facts").replaceChildren();
  $("#problem").replaceChildren(errorLine(error.message));
}

function show(system) {
  const facts = {
    "Runs on": system.device_name ? `${system.device_name} (${system.device})` : system.device ?? "Checking…",
    Engine: system.engine,
    "Also installed": system.engines.filter((name) => name !== system.engine).join(", "),
    "Upload limit": formatBytes(system.max_upload_mb * 1024 ** 2),
    "Saved in": system.storage.path,
    "Space used": `${formatBytes(system.storage.used_bytes)}, ${formatBytes(system.storage.free_bytes)} free`,
    Version: system.version,
  };
  $("#facts").replaceChildren(...Object.entries(facts).filter(([, value]) => value)
    .flatMap(([name, value]) => [el("dt", {}, name), el("dd", {}, value)]));
  $("#models").replaceChildren(...system.models.map((model) => el("tr", {},
    el("td", {}, el("strong", {}, model.label), model.id === system.default_model ? " (default)" : ""),
    el("td", {}, modelSize(model)),
    el("td", {}, model.downloaded
      ? el("span", { class: "status", "data-status": "completed" }, icon("check"), "Downloaded")
      : el("span", { class: "hint" }, "Not downloaded")))));
}
