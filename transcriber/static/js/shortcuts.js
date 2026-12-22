// Which command each key runs in the editor. Single keys work only outside text fields;
// with Alt they work anywhere.
const SINGLE = "transcriber.singleKeys";
const KEYS = {
  " ": "play", k: "play", j: "back", l: "forward", arrowup: "previous", arrowdown: "next", p: "problem",
  enter: "edit", s: "split", m: "merge", n: "insert", delete: "remove", i: "set-start", o: "set-end",
  "[": "start-earlier", "]": "start-later", "{": "end-earlier", "}": "end-later", "?": "shortcuts",
};
const CONTROL = { z: "undo", y: "redo", f: "find", h: "find", s: "save", enter: "split" };
const NOT_WITH_ALT = [" ", "enter", "?"];

const singleKeysOn = () => localStorage.getItem(SINGLE) !== "off";

export function wireSingleKeys(root) {
  for (const box of root.querySelectorAll("[data-single-keys]")) {
    box.checked = singleKeysOn();
    box.addEventListener("change", () => localStorage.setItem(SINGLE, box.checked ? "on" : "off"));
  }
}

export function commandFor(event) {
  const { target, altKey, shiftKey } = event;
  const control = event.ctrlKey || event.metaKey;
  if (event.isComposing || (control && altKey)) return null; // AltGr arrives as Ctrl+Alt
  const field = target.closest("input:not([type=checkbox]), textarea, select");
  const caption = target.matches("textarea");

  // Option on a Mac turns letters into symbols, the physical key does not change.
  const key = altKey && /^Key[A-Z]$/.test(event.code) ? event.code[3].toLowerCase() : event.key.toLowerCase();

  if (control) {
    const command = CONTROL[key] ?? null;
    if (["undo", "redo"].includes(command) && field && !caption) return null; // that field has its own undo
    if (command === "split" && !caption) return null;
    return command === "undo" && shiftKey ? "redo" : command;
  }
  if (altKey) return target.matches("select") || NOT_WITH_ALT.includes(key) ? null : KEYS[key] ?? null;
  if (key === "escape" && caption) return "stop-typing";
  if (field || !singleKeysOn()) return null;
  if (target.closest("button, a, [role=slider], [type=checkbox]") && [" ", "enter"].includes(key)) return null;
  return KEYS[key] ?? null;
}
