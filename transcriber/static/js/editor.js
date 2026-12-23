import { api, mediaUrl, transcriptPath } from "./api.js";
import * as captions from "./captions.js";
import { Ribbon } from "./ribbon.js";
import { commandFor, wireSingleKeys } from "./shortcuts.js";
import { $, announce, confirmDelete, confirmDialog, el, errorLine, exportLinks, renameInline, setIcon, swatch, textLanguage, toast, wireMenu } from "./ui.js";
import { VirtualList } from "./virtual-list.js";

const { formatTime, parseTime } = captions;

// version is the language of a translation, or null for the original text.
export function openEditor(job, transcript, version = null) {
  const root = $("#editor");
  const player = $("#player");
  const jobId = job.id;
  const history = new captions.History(transcript.segments, transcript.segments[0]?.id ?? null);
  let checks = []; // problems of each caption, same order
  let position = new Map(); // caption id -> index
  let time = 0;
  let duration = 0;
  let playing = null; // id of the caption under the playhead
  let closed = false;

  const list = () => history.present.captions;
  const selectedId = () => history.present.selected;
  const selectedIndex = () => position.get(selectedId()) ?? -1;
  const kindOf = (index) => checks[index][0]?.kind ?? "ok";

  // ---- saving ----

  let { revision, edited } = transcript;
  let saved = transcript.segments; // the list the server has
  let saving = null;
  let conflict = false;
  let timer = null;
  let firstChange = 0;
  let retries = 0;
  const dirty = () => list() !== saved;

  function setSave(state, text) {
    const button = $("#save");
    if (button.dataset.state === state && $("#save-text").textContent === text) return;
    if (state === "saved" && button.dataset.state !== "saved") announce("Saved");
    button.dataset.state = state;
    $("#save-text").textContent = text;
  }

  function scheduleSave() {
    clearTimeout(timer);
    if (conflict) return;
    if (!dirty()) {
      if (!saving) setSave("saved", "Saved");
      return;
    }
    setSave("pending", "Not saved yet");
    firstChange ||= Date.now();
    // 0.8 s after the last change, but never more than 5 s after the first one.
    timer = setTimeout(save, Math.min(800, Math.max(0, firstChange + 5000 - Date.now())));
  }

  function save() {
    clearTimeout(timer);
    if (saving) return saving;
    if (!dirty() || conflict || closed) return Promise.resolve();
    const sent = list();
    firstChange = 0;
    setSave("saving", "Saving");
    saving = api(transcriptPath(jobId, version), { method: "PUT", json: { revision, segments: sent } })
      .then((answer) => {
        ({ revision, edited } = answer);
        saved = sent;
        retries = 0;
        saving = null;
        showAlert();
        updateButtons();
        scheduleSave();
      })
      .catch((error) => {
        saving = null;
        setSave("failed", "Not saved");
        if (error.code === "revision_conflict") return showConflict();
        const wait = Math.min(30, 3 * 2 ** retries++);
        const temporary = error.code === "offline" || error.status >= 500;
        showAlert(`Your edits are not saved. ${error.message}`, [["Save again", save]]);
        if (temporary) timer = setTimeout(save, wait * 1000);
      });
    return saving;
  }

  // Resolves true when everything on screen is on disk.
  async function flush() {
    while (dirty()) {
      await save();
      if ($("#save").dataset.state === "failed") return false;
    }
    return true;
  }

  function showAlert(text = null, actions = []) {
    $("#alert").replaceChildren(...(text ? [el("div", { class: "notice" }, el("p", {}, text),
      ...actions.map(([label, run]) => el("button", { class: "btn", type: "button", onclick: run }, label)))] : []));
  }

  function showConflict() {
    conflict = true;
    clearTimeout(timer);
    const resolve = (keepMine) => async () => {
      try {
        const theirs = await api(transcriptPath(jobId, version));
        ({ revision, edited } = theirs);
        conflict = false;
        showAlert();
        if (keepMine) return save();
        saved = theirs.segments;
        commit(theirs.segments);
        toast("Other version loaded. Undo brings yours back.");
      } catch (error) {
        toast(error.message);
      }
    };
    showAlert("This transcript was changed in another window. Your edits are still here and are not saved.", [
      ["Keep my version", resolve(true)], ["Use the other version", resolve(false)],
    ]);
  }

  const warnBeforeLeaving = (e) => {
    if (dirty() && !closed) {
      save();
      e.preventDefault();
    }
  };
  addEventListener("beforeunload", warnBeforeLeaving);
  document.addEventListener("visibilitychange", () => document.hidden && save());

  // ---- changes ----

  // Every edit goes through here. A null list means the operation was not possible.
  function commit(next, { select = selectedId(), key = null } = {}) {
    if (!next) return false;
    history.push(next, next.some((c) => c.id === select) ? select : next[0]?.id ?? null, key);
    changed();
    return true;
  }

  function changed() {
    const items = list();
    checks = captions.checkAll(items);
    position = new Map(items.map((c, i) => [c.id, i]));
    rows.set(items);
    $("#list-empty").hidden = items.length > 0;
    $("#scroller").hidden = !items.length;
    updateDuration();
    drawRibbon();
    updateCounts();
    updateInspector();
    updateButtons();
    updatePlaying(true);
    if (!$("#find").hidden) updateFind();
    scheduleSave();
  }

  function select(id, { seek = false, scroll = true, align } = {}) {
    if (id !== selectedId()) history.present.selected = id;
    rows.render();
    if (scroll) rows.scrollTo(selectedIndex(), align);
    drawRibbon();
    updateInspector();
    updateButtons();
    if (seek && player.paused) {
      const caption = list()[selectedIndex()];
      if (caption && !(time >= caption.start && time < caption.end)) seekTo(caption.start);
    }
  }

  // ---- list ----

  const lang = version ?? textLanguage(job);

  let cursor = null; // where the person last was in a text, for a split after leaving it
  const rows = new VirtualList($("#scroller"), {
    estimate: ({ text }) => 21 + 24 * text.split("\n").reduce((n, line) => n + 1 + Math.floor(line.length / 60), 0),
    create({ id }) {
      const text = el("textarea", { rows: 1, dir: "auto", lang, spellcheck: "true" });
      text.addEventListener("focus", () => select(id, { seek: true, scroll: false }));
      text.addEventListener("blur", () => { cursor = { id, at: text.selectionStart }; });
      text.addEventListener("input", () => commit(captions.setText(list(), id, text.value), { select: id, key: `text:${id}` }));
      text.addEventListener("beforeinput", (e) => {
        if (e.inputType !== "historyUndo" && e.inputType !== "historyRedo") return;
        e.preventDefault(); // undo from the browser menu
        run(e.inputType === "historyUndo" ? "undo" : "redo");
      });
      const jump = el("button", { class: "cap-time", type: "button", title: "Play from here" }, el("b"), el("span"), el("span"));
      jump.addEventListener("click", () => {
        select(id, { scroll: false });
        seekTo(list()[position.get(id)].start);
      });
      const node = el("div", { class: "cap", role: "listitem" }, jump, text, el("div", { class: "cap-check" }));
      node.addEventListener("click", (e) => {
        if (e.target === node || e.target.closest(".cap-check")) select(id, { seek: true, scroll: false });
      });
      return Object.assign(node, { jump, text, check: node.lastElementChild });
    },
    bind(node, caption, index) {
      const problems = checks[index];
      node.classList.toggle("is-selected", caption.id === selectedId());
      if (caption.id === playing) node.setAttribute("aria-current", "time");
      else node.removeAttribute("aria-current");
      const state = problems.map((p) => p.label).join(", ");
      if (node.caption === caption && node.index === index && node.state === state) return;
      Object.assign(node, { caption, index, state });
      node.setAttribute("aria-posinset", index + 1);
      node.setAttribute("aria-setsize", list().length);
      const [number, start, end] = node.jump.children;
      number.textContent = index + 1;
      start.textContent = formatTime(caption.start);
      end.textContent = formatTime(caption.end);
      node.jump.setAttribute("aria-label", `Play caption ${index + 1} from ${formatTime(caption.start)}`);
      if (node.text.value !== caption.text) node.text.value = caption.text;
      node.text.setAttribute("aria-label", `Caption ${index + 1}, ${formatTime(caption.start)} to ${formatTime(caption.end)}${state && `, ${state}`}`);
      fit(node.text);
      node.check.replaceChildren(...(problems.length
        ? [swatch(problems[0].kind), el("span", {}, problems[0].label, problems.length > 1 ? ` +${problems.length - 1}` : "")]
        : [swatch("ok"), el("span", { class: "visually-hidden" }, "Good")]));
    },
  });

  const canFit = CSS.supports("field-sizing", "content");
  function fit(text) { // for browsers without field-sizing
    if (canFit) return;
    requestAnimationFrame(() => {
      text.style.height = "auto";
      text.style.height = `${text.scrollHeight + 2}px`;
    });
  }

  function focusText(id, caret = null) {
    rows.scrollTo(position.get(id) ?? -1);
    const text = rows.row(id)?.text;
    if (!text) return;
    text.focus({ preventScroll: true });
    const at = caret ?? text.value.length;
    text.setSelectionRange(at, at);
  }

  // ---- player ----

  const hasMedia = job.media.available;
  const screen = $("#screen");
  const note = $("#screen-note");
  if (hasMedia) player.src = mediaUrl(jobId);
  screen.classList.toggle("no-picture", job.media.kind !== "video" || !hasMedia);
  note.textContent = hasMedia ? "" : "The media file is no longer on this computer. You can still edit and export.";

  function updateDuration() {
    const media = Number.isFinite(player.duration) ? player.duration : job.duration ?? 0;
    duration = Math.max(media, list().reduce((end, c) => Math.max(end, c.end), 0));
    $("#total").textContent = `/ ${formatTime(duration, 0)}`;
    $("#ribbon").setAttribute("aria-valuemax", Math.round(duration));
  }

  function seekTo(to) {
    time = Math.min(duration, Math.max(0, to));
    if (hasMedia) player.currentTime = time;
    updateTime();
  }

  function updateTime() {
    $("#clock").textContent = formatTime(time);
    $("#playhead").style.transform = `translateX(${(duration ? time / duration : 0) * ribbon.canvas.clientWidth}px)`;
    const whole = Math.floor(time);
    const slider = $("#ribbon");
    if (Number(slider.getAttribute("aria-valuenow")) !== whole || !slider.hasAttribute("aria-valuetext")) {
      slider.setAttribute("aria-valuenow", whole);
      slider.setAttribute("aria-valuetext", `${formatTime(time, 0)} of ${formatTime(duration, 0)}`);
    }
    updatePlaying();
  }

  let shown = "";
  function updatePlaying(force = false) {
    const active = captions.activeAt(list(), time);
    const key = active.map((c) => c.id).join();
    if (!force && key === shown) return;
    shown = key;
    $("#live-caption").replaceChildren(...active.filter((c) => c.text.trim()).map((c) => el("span", { dir: "auto", lang }, c.text)));
    const id = active.at(-1)?.id ?? null;
    if (id === playing) return;
    playing = id;
    // Follow the video, unless someone is typing or has just scrolled away.
    const typing = $("#scroller").contains(document.activeElement);
    if (id && !player.paused && !typing && Date.now() - scrolledAt > 4000) rows.scrollTo(position.get(id), "nearest");
    rows.render();
  }

  let scrolledAt = 0;
  for (const type of ["wheel", "touchmove", "pointerdown"]) {
    $("#scroller").addEventListener(type, () => { scrolledAt = Date.now(); }, { passive: true });
  }

  function tick() {
    if (player.paused || closed) return;
    time = player.currentTime;
    updateTime();
    requestAnimationFrame(tick);
  }

  const setPlay = () => {
    const name = player.paused ? "Play" : "Pause";
    setIcon($("#play .icon"), name.toLowerCase());
    $("#play").setAttribute("aria-label", name);
    $("#play").title = `${name} (Space)`;
  };
  player.addEventListener("play", () => { setPlay(); tick(); });
  player.addEventListener("pause", setPlay);
  player.addEventListener("loadedmetadata", () => {
    if (!player.videoWidth) screen.classList.add("no-picture");
    updateDuration();
    drawRibbon();
    updateTime();
  });
  player.addEventListener("error", () => {
    if (!hasMedia) return;
    screen.classList.add("no-picture");
    note.textContent = "This browser cannot play the file. You can still edit and export.";
    $("#play").disabled = true;
  });
  $("#play").disabled = $("#speed").disabled = $("#mute").disabled = !hasMedia;
  $("#speed").addEventListener("change", (e) => { player.playbackRate = Number(e.target.value); });

  // ---- ribbon ----

  const ribbonRoot = $("#ribbon");
  const ribbon = new Ribbon(ribbonRoot, { ruler: true });
  const drawRibbon = () => ribbon.set(
    list().map((c, i) => ({ id: c.id, start: c.start, end: c.end, text: c.text, kind: kindOf(i) })), duration, selectedId());
  new ResizeObserver(updateTime).observe(ribbonRoot);

  const tip = $("#tip");
  ribbonRoot.addEventListener("pointermove", (e) => {
    const at = ribbon.timeAt(e.clientX);
    if (ribbonRoot.hasPointerCapture(e.pointerId)) seekTo(at);
    if (e.pointerType !== "mouse") return;
    const block = ribbon.blockAt(at);
    const problems = block ? checks[position.get(block.id)] : [];
    tip.replaceChildren(formatTime(at, 0), ...problems.flatMap((p) => [swatch(p.kind), el("b", {}, p.label)]), el("span", {}, block?.text ?? ""));
    tip.hidden = false;
    const width = ribbonRoot.clientWidth;
    const x = e.clientX - ribbonRoot.getBoundingClientRect().left;
    tip.style.transform = `translateX(${Math.max(0, Math.min(x - tip.offsetWidth / 2, width - tip.offsetWidth))}px)`;
  });
  ribbonRoot.addEventListener("pointerleave", () => { tip.hidden = true; });
  ribbonRoot.addEventListener("pointerdown", (e) => {
    if (e.button) return;
    ribbonRoot.setPointerCapture(e.pointerId);
    const at = ribbon.timeAt(e.clientX);
    const block = ribbon.blockAt(at);
    seekTo(at);
    if (block) select(block.id, { align: "center" });
  });
  ribbonRoot.addEventListener("keydown", (e) => {
    const steps = { ArrowLeft: -1, ArrowRight: 1, PageDown: -30, PageUp: 30 };
    if (e.altKey || e.ctrlKey || e.metaKey) return;
    if (e.key in steps) seekTo(time + steps[e.key]);
    else if (e.key === "Home") seekTo(0);
    else if (e.key === "End") seekTo(duration);
    else return;
    e.preventDefault();
    e.stopPropagation();
  });

  function updateCounts() {
    const counts = { ok: 0, fast: 0, long: 0, overlap: 0 };
    for (const problems of checks) {
      if (!problems.length) counts.ok++;
      for (const kind of new Set(problems.map((p) => p.kind))) counts[kind]++;
    }
    for (const [kind, n] of Object.entries(counts)) {
      const node = $(`#count-${kind}`);
      node.querySelector("b").textContent = n.toLocaleString("en");
      if (kind !== "ok") node.disabled = !n;
    }
  }

  function goToProblem(kind = null) {
    const total = checks.length;
    const from = selectedIndex();
    for (let step = 1; step <= total; step++) {
      const i = (from + step) % total;
      const problem = checks[i].find((p) => !kind || p.kind === kind);
      if (!problem) continue;
      const typing = typingIn();
      select(list()[i].id, { seek: true, align: "center" });
      if (typing) focusText(list()[i].id);
      announce(`Caption ${i + 1}. ${problem.detail}`);
      return;
    }
    toast("No problems left to fix");
  }

  // ---- inspector ----

  function updateInspector() {
    const i = selectedIndex();
    const caption = list()[i];
    $("#inspector-empty").hidden = Boolean(caption);
    $("#inspector-body").hidden = !caption;
    $("#time-problem").replaceChildren();
    if (!caption) return;
    $("#inspector-title").textContent = `Caption ${i + 1}, ${captions.round(caption.end - caption.start)} s on screen`;
    for (const side of ["start", "end"]) {
      const input = $(`#${side}`);
      input.value = formatTime(caption[side]);
      input.removeAttribute("aria-invalid");
    }
    $("#findings").replaceChildren(...checks[i].map((p) => el("li", {}, swatch(p.kind), el("span", {}, p.detail))));
  }

  function badTime(text, side = null) {
    if (side) $(`#${side}`).setAttribute("aria-invalid", "true");
    $("#time-problem").replaceChildren(errorLine(text));
  }

  function changeTime(side, value, key = null) {
    const caption = list()[selectedIndex()];
    if (!caption || value === caption[side]) return;
    const next = captions.setTiming(list(), caption.id, { [side]: value });
    if (next) {
      commit(next, { key });
      rows.scrollTo(selectedIndex());
    } else {
      badTime(value < 0 ? "A caption cannot start before 0:00." : "The end must come after the start.", side);
    }
  }

  for (const side of ["start", "end"]) {
    const input = $(`#${side}`);
    input.addEventListener("change", () => {
      const value = parseTime(input.value);
      if (value === null) badTime("Type a time like 1:02.5", side);
      else {
        changeTime(side, value);
        if (!input.hasAttribute("aria-invalid")) input.value = formatTime(value);
      }
    });
    input.addEventListener("keydown", (e) => {
      if (e.key === "Escape") updateInspector();
      else if (e.key === "Enter") input.blur();
      else if (!e.altKey && (e.key === "ArrowUp" || e.key === "ArrowDown")) {
        e.preventDefault();
        nudge(side, e.key === "ArrowUp" ? 0.1 : -0.1);
      }
    });
  }

  function nudge(side, by) {
    const caption = list()[selectedIndex()];
    if (caption) changeTime(side, captions.round(caption[side] + by), `${side}:${caption.id}`);
  }

  function updateButtons() {
    const set = (command, enabled) => {
      for (const button of root.querySelectorAll(`[data-cmd="${command}"]`)) button.disabled = !enabled;
    };
    const some = list().length > 0;
    set("undo", history.canUndo);
    set("redo", history.canRedo);
    set("reset", edited || dirty());
    set("merge", selectedIndex() >= 0 && selectedIndex() < list().length - 1);
    for (const command of ["shift", "reflow", "find", "previous", "next"]) set(command, some);
  }

  // ---- find and replace ----

  let matches = [];
  let match = -1;
  const findText = $("#find-text");

  function updateFind() {
    const before = matches[match];
    matches = captions.find(list(), findText.value, $("#match-case").checked);
    match = before ? matches.findIndex((m) => m.id === before.id && m.at >= before.at) : -1;
    showMatch();
  }

  function showMatch() {
    const result = $("#find-result");
    if (!findText.value) return result.replaceChildren();
    if (!matches.length) return result.replaceChildren("No matches");
    if (match < 0) return result.replaceChildren(`${matches.length.toLocaleString("en")} found. Press Enter to go to the first.`);
    const { id, at, size } = matches[match];
    const index = position.get(id);
    const { text } = list()[index];
    result.replaceChildren(`${match + 1} of ${matches.length}, caption ${index + 1}: `,
      el("bdi", {}, text.slice(Math.max(0, at - 24), at), el("mark", {}, text.slice(at, at + size)), text.slice(at + size, at + size + 40)));
  }

  function goToMatch(step) {
    if (!matches.length) return;
    if (match < 0) {
      const from = matches.findIndex((m) => position.get(m.id) >= selectedIndex());
      match = step > 0 ? Math.max(0, from) : (from < 0 ? matches.length : from) - 1;
      match = (match + matches.length) % matches.length;
    } else match = (match + step + matches.length) % matches.length;
    select(matches[match].id, { seek: true, align: "center" });
    showMatch();
  }

  $("#find").addEventListener("submit", (e) => { e.preventDefault(); goToMatch(1); });
  $("#find").addEventListener("keydown", (e) => {
    if (e.key === "Escape") run("find-close");
    if (e.key === "Enter" && e.target.id === "replace-text") { e.preventDefault(); run("replace"); }
  });
  findText.addEventListener("input", () => { match = -1; matches = []; updateFind(); });
  $("#match-case").addEventListener("change", updateFind);

  // ---- dialogs ----

  const shiftDialog = $("#shift-dialog");
  shiftDialog.querySelector("form").addEventListener("submit", (e) => {
    e.preventDefault();
    const problem = $("[data-problem]", shiftDialog);
    const by = Number($("#shift-by").value.trim().replace(",", "."));
    const from = shiftDialog.querySelector("[name=shift-from]:checked").value === "selected" ? selectedId() : null;
    if (!by) return problem.replaceChildren(errorLine("Type how many seconds, for example 0.5 or -1.25"));
    if (!commit(captions.shift(list(), by, from))) {
      const first = list()[from ? selectedIndex() : 0].start;
      return problem.replaceChildren(errorLine(`The first caption to move starts at ${formatTime(first)}, so it can go back ${first} s at most.`));
    }
    shiftDialog.close();
    toast(`${from ? "Later captions" : "All captions"} moved ${Math.abs(by)} s ${by > 0 ? "later" : "earlier"}`);
  });

  const reflowDialog = $("#reflow-dialog");
  const numbers = ["#max-chars", "#max-lines", "#max-seconds"].map((id) => $(id));
  for (const preset of reflowDialog.querySelectorAll("[name=preset]")) {
    preset.addEventListener("change", () => {
      if (preset.value) preset.value.split(" ").forEach((value, i) => { numbers[i].value = value; });
      else numbers[0].select();
    });
  }
  for (const input of numbers) input.addEventListener("input", () => { reflowDialog.querySelector("[name=preset][value='']").checked = true; });
  reflowDialog.querySelector("form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const button = reflowDialog.querySelector(".btn-primary");
    const [max_chars_per_line, max_lines, max_duration] = numbers.map((input) => Number(input.value));
    const before = list();
    button.disabled = true;
    try {
      const { segments } = await api(`/jobs/${jobId}/transcript/reflow`, {
        method: "POST", json: { segments: before, max_chars_per_line, max_lines, max_duration },
      });
      if (!reflowDialog.open || list() !== before) return; // cancelled while it ran
      commit(segments);
      reflowDialog.close();
      toast(before.length === segments.length
        ? "Lines rearranged"
        : `${before.length.toLocaleString("en")} captions became ${segments.length.toLocaleString("en")}`);
    } catch (error) {
      $("[data-problem]", reflowDialog).replaceChildren(errorLine(error.message));
    } finally {
      button.disabled = false;
    }
  });

  for (const dialog of [shiftDialog, reflowDialog, $("#shortcuts-dialog")]) {
    dialog.addEventListener("click", (e) => e.target.closest("[data-close]") && dialog.close());
  }
  function openDialog(dialog) {
    $("[data-problem]", dialog)?.replaceChildren();
    dialog.showModal();
  }

  async function reset() {
    const sure = await confirmDialog({
      title: "Restore the original captions?",
      body: "The captions go back to what the transcription or the translation produced. You can still undo it while this page is open.",
      action: "Restore original",
    });
    if (!sure) return;
    if (!(await flush())) return toast("Not restored: your last edits could not be saved");
    try {
      const original = await api(transcriptPath(jobId, version, "/reset"), { method: "POST" });
      ({ revision, edited } = original);
      saved = original.segments;
      commit(original.segments);
      toast("Original captions restored");
    } catch (error) {
      toast(error.message);
    }
  }

  async function removeJob() {
    if (!(await confirmDelete(job))) return;
    try {
      closed = true;
      await api(`/jobs/${jobId}`, { method: "DELETE" });
      location.href = "/library";
    } catch (error) {
      closed = false;
      toast(error.message);
    }
  }

  // ---- commands ----

  // Text field of the selected caption, when the person is typing in it.
  const typingIn = () => {
    const text = rows.row(selectedId())?.text;
    return text && document.activeElement === text ? text : null;
  };

  function split() {
    const caption = list()[selectedIndex()];
    if (!caption) return;
    const typing = typingIn();
    const at = typing ? typing.selectionStart
      : cursor?.id === caption.id && cursor.at > 0 && cursor.at < caption.text.length ? cursor.at
        : captions.positionAt(caption, time);
    const next = at === null ? null : captions.split(list(), caption.id, at);
    if (!next) return toast("Put the cursor inside the text, where the caption should break");
    const second = next.find((c) => !position.has(c.id)).id;
    commit(next, { select: second });
    cursor = null;
    if (typing) focusText(second, 0);
    else rows.scrollTo(selectedIndex());
  }

  function merge() {
    const i = selectedIndex();
    const typing = typingIn();
    const caret = list()[i]?.text.length;
    if (!commit(captions.merge(list(), selectedId()))) return toast("There is no caption after this one to merge");
    if (typing) focusText(selectedId(), caret);
  }

  function insert() {
    const { captions: next, id } = captions.insert(list(), selectedId(), time);
    commit(next, { select: id });
    focusText(id);
  }

  function remove() {
    const i = selectedIndex();
    if (i < 0) return;
    const inList = $("#scroller").contains(document.activeElement);
    const neighbour = list()[i + 1] ?? list()[i - 1];
    commit(captions.remove(list(), selectedId()), { select: neighbour?.id });
    announce(`Caption ${i + 1} deleted`);
    if (!neighbour) return;
    rows.scrollTo(selectedIndex());
    if (inList) focusText(neighbour.id);
  }

  function step(by) {
    const target = list()[Math.min(list().length - 1, Math.max(0, selectedIndex() + by))];
    if (!target) return;
    const typing = typingIn();
    select(target.id, { seek: true });
    if (!player.paused) seekTo(target.start);
    if (typing) focusText(target.id);
    else announce(`Caption ${selectedIndex() + 1}. ${target.text}`);
  }

  function travel(back) {
    const typing = typingIn();
    if (!(back ? history.undo() : history.redo())) return;
    changed();
    rows.scrollTo(selectedIndex());
    if (typing && selectedId()) focusText(selectedId());
    announce(back ? "Undone" : "Redone");
  }

  const commands = {
    play: () => {
      if (!hasMedia) return;
      if (player.paused) player.play().catch(() => {}); // the error event explains it
      else player.pause();
    },
    back: () => seekTo(time - 1),
    forward: () => seekTo(time + 1),
    mute: () => {
      player.muted = !player.muted;
      setIcon($("#mute .icon"), player.muted ? "muted" : "volume");
      $("#mute").title = player.muted ? "Unmute" : "Mute";
      $("#mute").setAttribute("aria-label", $("#mute").title);
    },
    previous: () => step(-1),
    next: () => step(1),
    problem: () => goToProblem(),
    "problem:fast": () => goToProblem("fast"),
    "problem:long": () => goToProblem("long"),
    "problem:overlap": () => goToProblem("overlap"),
    edit: () => selectedId() && focusText(selectedId()),
    "stop-typing": () => document.activeElement.blur(),
    split, merge, insert, remove, reset,
    "set-start": () => changeTime("start", captions.round(time)),
    "set-end": () => changeTime("end", captions.round(time)),
    "start-earlier": () => nudge("start", -0.1),
    "start-later": () => nudge("start", 0.1),
    "end-earlier": () => nudge("end", -0.1),
    "end-later": () => nudge("end", 0.1),
    undo: () => travel(true),
    redo: () => travel(false),
    save: () => save(),
    find: () => {
      $("#find").hidden = false;
      findText.focus();
      findText.select();
      updateFind();
    },
    "find-close": () => {
      $("#find").hidden = true;
      if (selectedId()) focusText(selectedId());
    },
    "find-previous": () => goToMatch(-1),
    replace: () => {
      if (match < 0) return goToMatch(1);
      const found = matches[match];
      const replacement = $("#replace-text").value;
      if (!commit(captions.replaceOne(list(), found, replacement), { select: found.id })) return goToMatch(1);
      // Continue after the text just written, so a replacement containing the query is not found again.
      const from = found.at + replacement.length;
      match = matches.findIndex((m) => position.get(m.id) > position.get(found.id) || (m.id === found.id && m.at >= from));
      if (match < 0 && matches.length) match = 0;
      if (match >= 0) select(matches[match].id, { align: "center" });
      showMatch();
    },
    "replace-all": () => {
      const count = matches.length;
      if (!findText.value || !commit(captions.replaceAll(list(), findText.value, $("#replace-text").value, $("#match-case").checked))) {
        return toast("Nothing to replace");
      }
      toast(`${count.toLocaleString("en")} replaced`);
    },
    shift: () => { openDialog(shiftDialog); $("#shift-by").select(); },
    reflow: () => openDialog(reflowDialog),
    shortcuts: () => openDialog($("#shortcuts-dialog")),
    rename: () => renameInline(job, $(".editor-title h1"), (updated) => {
      if (updated) {
        job = updated;
        $(".editor-title h1").textContent = updated.title;
        document.title = `${updated.title} - Transcriber`;
      }
      $('[data-cmd="rename"]').focus();
    }),
    details: () => {
      const button = $("#details");
      const { top } = button.getBoundingClientRect();
      button.setAttribute("aria-expanded", String($("#inspector").classList.toggle("is-open")));
      scrollBy(0, button.getBoundingClientRect().top - top); // a second tap must find the same button
    },
    "delete-job": removeJob,
  };
  const run = (name) => commands[name]();

  // Keep the cursor in the caption when a toolbar button acts on it.
  root.addEventListener("mousedown", (e) => {
    if (e.target.closest(".caption-tools button, [data-cmd=undo], [data-cmd=redo]") && typingIn()) e.preventDefault();
  });
  root.addEventListener("click", (e) => {
    const button = e.target.closest("[data-cmd]");
    if (button) run(button.dataset.cmd);
  });
  document.addEventListener("keydown", (e) => {
    if (closed || document.querySelector("dialog[open]") || e.target.closest("[popover]")) return;
    const command = commandFor(e);
    if (!command) return;
    e.preventDefault();
    run(command);
  });

  wireSingleKeys(root);
  wireMenu($("#more-button"), $("#more-menu"));
  $("#export-menu").append(...exportLinks(job, version, async () => {
    const ok = await flush();
    if (!ok) toast("Not exported: your last edits could not be saved");
    return ok;
  }));
  wireMenu($("#export-button"), $("#export-menu"));
  $("#to-text").addEventListener("click", async (e) => {
    if (!dirty() || e.ctrlKey || e.metaKey || e.shiftKey) return;
    e.preventDefault();
    if (await flush()) location.assign(e.target.closest("a").href);
  });

  setSave("saved", "Saved");
  changed();
  updateTime();

  return {
    close() {
      closed = true;
      player.pause();
      clearTimeout(timer);
    },
  };
}
