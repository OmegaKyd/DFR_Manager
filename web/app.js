const ANDROID = [
  "Enabled Developer Options", "Enabled USB Debugging", "Set to Stay Awake",
  "USB Settings Set to File Transfer or MTP", "Verify Apps Turned Off",
  "Screen Timeout Set to Longest Setting", "Unknown Sources Selected in Developer Options",
  "Turned Lock Off", "Enabled Recovery Mode"
];
const APPLE = [
  "Enabled Developer Options", "Turned Off Stolen Device Protection", "Trust Computer",
  "Screen Timeout Set to Never", "Turned Off Low Power Mode", "Turned Off Lock",
  "Entered Recovery Mode", "Entered DFU Mode"
];
const state = { boot: null, view: "dashboard", caseId: null, settingsPage: "examiner", selected: new Set(), evidenceFilters: { status: "Open" } };

const $ = (id) => document.getElementById(id);
const TOKEN = document.querySelector('meta[name="dfr-token"]')?.content || "";

async function api(path, options = {}) {
  options.headers = { ...(options.headers || {}), "X-DFR-Token": TOKEN };
  const response = await fetch(path, options);
  const kind = response.headers.get("content-type") || "";
  if (!response.ok) {
    let message = response.statusText;
    let data = {};
    if (kind.includes("json")) data = await response.json();
    const error = new Error(data.error || message);
    error.status = response.status;
    error.data = data;
    throw error;
  }
  if (kind.includes("json")) return response.json();
  return response;
}

let browsing = false;
async function browsePath(kind, extra = {}) {
  if (browsing) return "";
  browsing = true;
  try {
    return (await send("/api/browse", { kind, ...extra })).path || "";
  } finally {
    browsing = false;
  }
}

async function send(path, payload, method = "POST") {
  return api(path, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
}

async function upload(path, file, extraHeaders = {}) {
  if (!file) throw new Error("Choose a file first.");
  // NEW-36: the File itself is the body, so the browser streams it from disk (big evidence files are never read into memory).
  // NEW-59b: the file is sent as it is (saved byte for byte under its own name) with its modified time.
  const stamp = Number.isFinite(file.lastModified) && file.lastModified > 0 ? { "X-Last-Modified": String(Math.round(file.lastModified)) } : {};
  return api(path, { method: "POST", headers: { "Content-Type": "application/octet-stream", "X-Filename": encodeURIComponent(file.name), ...stamp, ...extraHeaders }, body: file });
}

// NEW-59: a drag that starts in the page (a thumbnail, a photo box) is never an upload. Chrome attaches a dragged
// <img> to the drag as a file named after its address (thumb.jpg for /api/files/<id>/thumb), which 1.0.11 saved as a
// new photo. Drop zones take files only from drags that come from outside the page (Explorer).
let pageDrag = false;
document.addEventListener("dragstart", () => { pageDrag = true; }, true);
document.addEventListener("dragend", () => { pageDrag = false; }, true);
document.addEventListener("drop", () => setTimeout(() => { pageDrag = false; }, 0), true);
function droppedFiles(event) {
  const data = event.dataTransfer;
  if (pageDrag || !data) return [];
  if ([...(data.types || [])].some((type) => String(type).startsWith("application/x-dfr-"))) return [];
  return [...(data.files || [])];
}

function esc(value) {
  return String(value ?? "")
    .replace(/&/g, "\u0026amp;")
    .replace(/</g, "\u0026lt;")
    .replace(/>/g, "\u0026gt;")
    .replace(/"/g, "\u0026quot;");
}

function options(values, selected = "") {
  return values.map((value) => `<option ${value === selected ? "selected" : ""}>${esc(value)}</option>`).join("");
}

function fitAgency() {
  document.querySelectorAll(".agency-line").forEach((line) => {
    if (!line.textContent) return;
    let size = 14;
    line.style.fontSize = size + "px";
    const width = line.parentElement.clientWidth;
    while (line.scrollWidth > width && size > 9) {
      size -= 0.5;
      line.style.fontSize = size + "px";
    }
  });
}

function applyTheme() {
  document.documentElement.dataset.theme = state.boot?.settings?.theme === "dark" ? "dark" : "light";
}

function paintBrand() {
  const settings = state.boot.settings;
  $("examinerName").textContent = settings.examiner_name || "";
  $("productName").textContent = settings.app_title || "DFR Manager";  // NEW-32/33: "DFR Manager 1.0.0"
  // NEW-94: the sidebar shows only the logo (centred, twice the old size) and the examiner; the agency name and city
  // are no longer repeated under it (they still head the reports and are set in Settings).
  const logo = $("agencyLogo");
  const showBadge = () => {
    logo.classList.add("hidden");
    logo.removeAttribute("src");
    $("logoFallback").classList.remove("hidden");
  };
  // A logo that cannot be drawn falls back to the DFR badge instead of a broken-image icon.
  logo.onerror = showBadge;
  if (settings.has_logo) {
    logo.src = "/api/logo?t=" + Date.now();
    logo.classList.remove("hidden");
    $("logoFallback").classList.add("hidden");
  } else {
    showBadge();
  }
}

function showModalError(message) {
  $("modalError").textContent = message || "";
  $("modalError").classList.toggle("hidden", !message);
}

function formSnapshot(root) {
  if (!root) return "";
  return [...root.querySelectorAll("input, select, textarea")].map((el) => {
    if (el.type === "checkbox" || el.type === "radio") return el.checked ? "1" : "0";
    if (el.type === "file") return (el.files && el.files[0] && el.files[0].name) || "";
    return el.value;
  }).join("\n");
}

function openModal(title, body, onSubmit, extra) {
  $("modalTitle").textContent = title;
  $("modalBody").innerHTML = body;
  $("modal").classList.remove("hidden");
  showModalError("");
  $("modalExtra").classList.toggle("hidden", !extra);
  $("modalExtra").textContent = "Save and new";
  $("modalSave").textContent = "Save";
  $("modalCancel").textContent = "Cancel";  // NEW-97: the set follow-up names it "Do it later"
  const run = async (andNew) => {
    showModalError("");
    try {
      await onSubmit(andNew);
    } catch (error) {
      showModalError(error.message || String(error));
    }
  };
  $("modalForm").onsubmit = async (event) => {
    event.preventDefault();
    await run(false);
  };
  $("modalExtra").onclick = () => run(true);
  openModal.snap = formSnapshot($("modalBody"));
}

function modalHasChanges() {
  return !$("modal").classList.contains("hidden") && formSnapshot($("modalBody")) !== (openModal.snap || "");
}

function dismissModal() {
  if (modalHasChanges() && !confirm("This dialog has unsaved changes. Close without saving?")) return false;
  closeModal();
  return true;
}

function showToast(message) {
  let box = $("toast");
  if (!box) {
    box = document.createElement("div");
    box.id = "toast";
    box.className = "toast";
    box.setAttribute("role", "alert");
    document.body.appendChild(box);
  }
  box.textContent = message;
  box.classList.remove("hidden");
  clearTimeout(showToast.timer);
  showToast.timer = setTimeout(() => box.classList.add("hidden"), 8000);
}

window.addEventListener("unhandledrejection", (event) => {
  const reason = event.reason;
  showToast((reason && reason.message) || String(reason || "Something went wrong."));
});

function closeModal() {
  $("modal").classList.add("hidden");
  $("modal").classList.remove("pdf-preview");  // NEW-85
}


function showDate(value) {
  const text = String(value || "");
  const match = text.match(/^(\d{4})-(\d{2})-(\d{2})/);
  return match ? `${Number(match[2])}/${Number(match[3])}/${match[1]}` : text;
}

// NEW-25: a calendar button on every date field. The fields stay text boxes (typed M/D/YYYY still works and
// what is sent to the server is unchanged); the button opens the browser's own date picker on a hidden
// <input type="date"> and writes the chosen day back as M/D/YYYY. Any input with placeholder "M/D/YYYY"
// (or data-date) gets one automatically, including fields added later in dialogs.
const ICON_CALENDAR = `<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" focusable="false"><rect x="3.5" y="5" width="17" height="15.5" rx="2" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="M3.5 10h17M8 3v4M16 3v4" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/><path d="M7.5 13.5h2M11 13.5h2M14.5 13.5h2M7.5 17h2M11 17h2" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>`;
const DATE_FIELD_SELECTOR = 'input[placeholder="M/D/YYYY"], input[data-date]';

function isoFromShown(value) {
  const raw = String(value || "").trim();
  const valid = (y, m, d) => {
    const when = new Date(Date.UTC(y, m - 1, d));
    return when.getUTCFullYear() === y && when.getUTCMonth() === m - 1 && when.getUTCDate() === d
      ? `${String(y).padStart(4, "0")}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}` : "";
  };
  let match = raw.match(/^(\d{4})-(\d{1,2})-(\d{1,2})/);
  if (match) return valid(Number(match[1]), Number(match[2]), Number(match[3]));
  match = raw.match(/^(\d{1,2})[\/.-](\d{1,2})[\/.-](\d{2}|\d{4})$/);
  if (!match) return "";
  let year = Number(match[3]);
  if (match[3].length === 2) { const pivot = (new Date().getFullYear() + 1) % 100; year += year <= pivot ? 2000 : 1900; }
  return valid(year, Number(match[1]), Number(match[2]));
}

function attachDatePicker(input) {
  if (!input || input.dataset.datePicker || input.type === "date" || !input.parentNode) return;
  input.dataset.datePicker = "1";
  const wrap = document.createElement("span");
  wrap.className = "date-field";
  input.parentNode.insertBefore(wrap, input);
  wrap.appendChild(input);
  const native = document.createElement("input");
  native.type = "date";
  native.className = "date-native";
  native.tabIndex = -1;
  native.setAttribute("aria-hidden", "true");
  const label = input.closest("label");
  const name = label ? (label.firstChild?.textContent || "").trim() : "";
  const button = document.createElement("button");
  button.type = "button";
  button.className = "date-picker-btn";
  button.title = "Pick a date";
  button.setAttribute("aria-label", name ? `Pick ${name.toLowerCase()} from a calendar` : "Pick a date from a calendar");
  button.innerHTML = ICON_CALENDAR;
  wrap.append(native, button);
  button.addEventListener("click", (event) => {
    event.preventDefault();
    event.stopPropagation();
    if (input.disabled || input.readOnly) return;
    native.value = isoFromShown(input.value);
    try {
      native.showPicker();
    } catch (error) {
      native.focus();
      native.click();
    }
  });
  native.addEventListener("change", () => {
    if (!native.value) return;
    input.value = showDate(native.value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
    input.focus();
  });
}

function enhanceDateInputs(root = document) {
  root.querySelectorAll(DATE_FIELD_SELECTOR).forEach(attachDatePicker);
}
new MutationObserver(() => enhanceDateInputs()).observe(document.documentElement, { childList: true, subtree: true });

function formValue(id) {
  return ($(id) || {}).value || "";
}

// NEW-27: one rule for every dropdown in the app: width = 1.25 x the rendered width of its longest option
// text, plus the select's own padding, border and arrow (measured from an auto-width copy, the way NEW-17
// sized the custody Action list). Never narrower than the copy's natural width, so the selected value always
// shows. Every select is fitted when it appears and re-fitted whenever its options or their text change.
// Listboxes (size > 1 or multiple) are lists, not dropdowns, and keep their layout widths; data-fit="off" opts out.
const SELECT_FIT_FACTOR = 1.25;
const selectFitSignature = new WeakMap();

function measureText(texts, style) {
  const canvas = measureText.canvas || (measureText.canvas = document.createElement("canvas"));
  const pen = canvas.getContext("2d");
  pen.font = `${style.fontStyle} ${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
  if ("letterSpacing" in pen) pen.letterSpacing = style.letterSpacing === "normal" ? "0px" : style.letterSpacing;
  const shown = (text) => style.textTransform === "uppercase" ? text.toUpperCase() : style.textTransform === "lowercase" ? text.toLowerCase() : text;
  return Math.max(0, ...texts.map((text) => pen.measureText(shown(text)).width));
}

function isDropdown(select) {
  return select && select.tagName === "SELECT" && !select.multiple && !(select.size > 1) && select.dataset.fit !== "off";
}

function fitSelectWidth(select, factor = SELECT_FIT_FACTOR) {
  if (!isDropdown(select)) return;
  const style = getComputedStyle(select);
  const text = measureText([...select.options].map((option) => option.text), style);
  const probe = select.cloneNode(true);
  probe.removeAttribute("id");
  probe.removeAttribute("name");
  probe.tabIndex = -1;
  probe.setAttribute("aria-hidden", "true");
  for (const key of ["fontStyle", "fontWeight", "fontSize", "fontFamily", "letterSpacing", "textTransform", "paddingLeft", "paddingRight",
    "borderLeftWidth", "borderRightWidth", "borderLeftStyle", "borderRightStyle", "boxSizing", "appearance"]) probe.style[key] = style[key];
  Object.assign(probe.style, { position: "fixed", left: "-10000px", top: "0", width: "auto", minWidth: "0", maxWidth: "none", visibility: "hidden" });
  document.body.appendChild(probe);
  const natural = probe.getBoundingClientRect().width;
  probe.remove();
  const chrome = Math.max(0, natural - text);
  const width = Math.ceil(Math.max(natural, text * factor + chrome));
  Object.assign(select.dataset, { textWidth: text.toFixed(1), chromeWidth: chrome.toFixed(1), naturalWidth: natural.toFixed(1), fitWidth: String(width) });
  Object.assign(select.style, { width: width + "px", minWidth: Math.ceil(natural) + "px", flex: "none" });
  const label = select.closest("label.fit-label");
  if (label) fitLabelTo(label, width);
}

// A label over a narrow dropdown is as wide as the dropdown; its text wraps onto (at most) two lines instead
// of widening the field. Only when even two lines cannot fit does the label grow to the widest of the two.
function fitLabelTo(label, width) {
  const words = (label.firstChild?.nodeType === 3 ? label.firstChild.textContent : "").trim().split(/\s+/).filter(Boolean);
  const style = getComputedStyle(label);
  let need = measureText([words.join(" ")], style);
  if (need > width && words.length > 1) {
    need = Math.min(...words.slice(1).map((_, i) => Math.max(measureText([words.slice(0, i + 1).join(" ")], style), measureText([words.slice(i + 1).join(" ")], style))));
  }
  label.style.width = Math.ceil(Math.max(width, need > width ? need + 1 : width)) + "px";
  label.style.flex = "none";
}

function fitAllSelects(root = document) {
  root.querySelectorAll("select").forEach((select) => {
    if (!isDropdown(select) || !select.isConnected) return;
    const style = getComputedStyle(select);
    const signature = [...select.options].map((option) => option.text).join("\u0001") + "|" + style.font + "|" + style.letterSpacing + "|" + style.paddingLeft + "|" + style.paddingRight + "|" + style.borderLeftWidth;
    if (selectFitSignature.get(select) === signature) return;
    selectFitSignature.set(select, signature);
    fitSelectWidth(select);
  });
}
new MutationObserver(() => fitAllSelects()).observe(document.documentElement, { childList: true, subtree: true, characterData: true });
if (document.fonts && document.fonts.ready) document.fonts.ready.then(() => { document.querySelectorAll("select").forEach((select) => selectFitSignature.delete(select)); fitAllSelects(); });

function agencyRows() {
  return (state.boot?.settings?.agencies || []).map((item) => typeof item === "string" ? { title: item, abbr: "" } : item);
}

function matchesNamed(row, query) {
  const text = query.toLowerCase();
  return row.title.toLowerCase().includes(text) || (row.abbr || "").toLowerCase().includes(text) || (row.akas || []).some((aka) => aka.toLowerCase().includes(text));
}

function expandNamed(value, rows) {
  const text = (value || "").trim().toLowerCase();
  const byName = rows.find((row) => row.title.toLowerCase() === text || (row.akas || []).some((aka) => aka.toLowerCase() === text));
  if (byName) return byName.title;
  const byAbbr = rows.filter((row) => (row.abbr || "").toLowerCase() === text);
  return byAbbr.length === 1 ? byAbbr[0].title : value;
}
function bindTypeahead(id, rows) {
  const input = $(id);
  if (!input) return;
  input.removeAttribute("list");
  let box = input.parentElement.querySelector(".typeahead");
  if (!box) {
    box = document.createElement("div");
    box.className = "typeahead hidden";
    input.after(box);
  }
  // NEW-36: Up/Down move through the suggestions, Enter picks the highlighted one, Esc closes (mouse still works).
  let active = -1;
  const buttons = () => [...box.querySelectorAll("button")];
  const mark = (index) => {
    active = index;
    buttons().forEach((button, i) => { button.classList.toggle("active", i === active); button.setAttribute("aria-selected", String(i === active)); });
    buttons()[active]?.scrollIntoView({ block: "nearest" });
  };
  const pick = (value) => {
    input.value = value;
    box.classList.add("hidden");
    active = -1;
    input.dispatchEvent(new Event("change", { bubbles: true }));
  };
  const paint = () => {
    const query = input.value.trim();
    const found = query ? rows.filter((row) => matchesNamed(row, query)).slice(0, 8) : [];
    box.innerHTML = found.map((row) => `<button type="button" tabindex="-1" role="option" data-pick="${esc(row.title)}">${esc(row.title)}</button>`).join("");
    box.setAttribute("role", "listbox");
    box.classList.toggle("hidden", !found.length);
    active = -1;
    buttons().forEach((button) => button.onmousedown = (event) => {
      event.preventDefault();
      pick(button.dataset.pick);
    });
  };
  input.setAttribute("autocomplete", "off");
  input.oninput = paint;
  input.onfocus = paint;
  input.onkeydown = (event) => {
    const open = !box.classList.contains("hidden") && buttons().length;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      if (!open) { paint(); if (box.classList.contains("hidden")) return; }
      event.preventDefault();
      const count = buttons().length;
      mark(event.key === "ArrowDown" ? (active + 1) % count : (active <= 0 ? count - 1 : active - 1));
    } else if (event.key === "Enter" && open && active >= 0) {
      event.preventDefault();
      pick(buttons()[active].dataset.pick);
    } else if (event.key === "Escape" && open) {
      event.preventDefault();
      event.stopPropagation();
      box.classList.add("hidden");
      active = -1;
    }
  };
  input.onblur = () => {
    input.value = expandNamed(input.value, rows);
    setTimeout(() => box.classList.add("hidden"), 150);
  };
}


// NEW-39: the request officer name is a type-ahead of the saved officer contacts. Each suggestion shows the name with
// the agency, email and phone beside it, so two people with the same name can be told apart; picking one binds that
// contact (by id) and hands it to onPick. Up/Down + Enter pick, Esc closes, free text is kept (a new contact).
function contactMeta(row) { return [row.agency, row.email, row.phone].map((part) => (part || "").trim()).filter(Boolean).join(" · "); }

function bindContactTypeahead(input, rows, onPick) {
  if (!input) return;
  input.removeAttribute("list");
  let box = input.parentElement.querySelector(".typeahead");
  if (!box) {
    box = document.createElement("div");
    box.className = "typeahead contact-typeahead hidden";
    box.id = input.id + "Contacts";
    input.after(box);
  }
  let active = -1;
  const buttons = () => [...box.querySelectorAll("button")];
  const mark = (index) => {
    active = index;
    buttons().forEach((button, i) => { button.classList.toggle("active", i === active); button.setAttribute("aria-selected", String(i === active)); });
    buttons()[active]?.scrollIntoView({ block: "nearest" });
  };
  const hide = () => { box.classList.add("hidden"); active = -1; };
  const pick = (id) => {
    const row = rows.find((item) => String(item.id) === String(id));
    hide();
    if (row) onPick(row);
  };
  const paint = () => {
    const query = input.value.trim().toLowerCase();
    const found = query ? rows.filter((row) => (row.name || "").toLowerCase().includes(query)).slice(0, 12) : [];
    box.innerHTML = found.map((row) => `<button type="button" tabindex="-1" role="option" data-contact="${row.id}"><span class="contact-name">${esc([shortTitle(row.title || ""), row.name].filter(Boolean).join(" "))}</span><span class="contact-meta">${esc(contactMeta(row) || "no agency, email or phone saved")}</span></button>`).join("");
    box.setAttribute("role", "listbox");
    box.classList.toggle("hidden", !found.length);
    active = -1;
    buttons().forEach((button) => button.onmousedown = (event) => {
      event.preventDefault();
      pick(button.dataset.contact);
    });
  };
  input.setAttribute("autocomplete", "off");
  input.oninput = paint;
  input.onfocus = paint;
  input.onkeydown = (event) => {
    const open = !box.classList.contains("hidden") && buttons().length;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      if (!open) { paint(); if (box.classList.contains("hidden")) return; }
      event.preventDefault();
      const count = buttons().length;
      mark(event.key === "ArrowDown" ? (active + 1) % count : (active <= 0 ? count - 1 : active - 1));
    } else if (event.key === "Enter" && open && active >= 0) {
      event.preventDefault();
      pick(buttons()[active].dataset.contact);
    } else if (event.key === "Escape" && open) {
      event.preventDefault();
      event.stopPropagation();
      hide();
    }
  };
  input.onblur = () => setTimeout(hide, 150);
}

// NEW-39: a small choice dialog over the open form. Resolves with the chosen value ("" for Cancel).
function askChoice(title, html, choices) {
  return new Promise((resolve) => {
    const box = document.createElement("div");
    box.className = "modal choice-modal";
    box.id = "choiceModal";
    box.innerHTML = `<div class="sheet choice-sheet" role="alertdialog" aria-modal="true" aria-labelledby="choiceTitle">
      <h2 id="choiceTitle">${esc(title)}</h2><div class="sheet-body">${html}</div>
      <div class="row end sheet-footer">${choices.map((choice) => `<button type="button" class="${choice.solid ? "solid" : "ghost"}" data-choice="${esc(choice.value)}">${esc(choice.label)}</button>`).join("")}</div></div>`;
    document.body.appendChild(box);
    const done = (value) => { box.remove(); window.removeEventListener("keydown", onKey, true); resolve(value); };
    const onKey = (event) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      event.stopPropagation();
      done("");
    };
    window.addEventListener("keydown", onKey, true);
    box.querySelectorAll("[data-choice]").forEach((button) => button.onclick = () => done(button.dataset.choice));
    box.querySelector(".solid, [data-choice]")?.focus();
  });
}

// NEW-28: title fields are a type-ahead combobox fed by the Settings > Titles list (settings.titles).
// The arrow shows every title, typing filters (case-insensitive substring of the title or its abbreviation),
// Up/Down + Enter pick, Esc closes, and free text is kept. The server adds a new title to that same list when the form is saved.
// The popup is fixed-position on <body>, so a scrolling dialog body never clips it.
let comboSeq = 0;
const comboPlacers = new Set();
window.addEventListener("resize", () => comboPlacers.forEach((place) => place()));
document.addEventListener("scroll", () => comboPlacers.forEach((place) => place()), true);
function bindTitleCombo(id, root = document) {
  return bindListCombo(id, root, { rows: titleRows, kind: "title", noun: "titles", label: "Titles",
    empty: "No match. The title is kept as typed and added to Settings &gt; Titles when you save." });
}

// NEW-37: Settings > Providers list as a combobox (the same control as the titles). A value that is not on the list is
// offered as "Add new", which adds it to Settings > Providers at once.
function providerRows() {
  return (state.boot?.settings?.providers || []).map((item) => typeof item === "string" ? { title: item, abbr: "" } : item);
}
async function addProvider(value) {
  const list = providerRows().map((row) => row.title);
  if (list.some((title) => title.toLowerCase() === value.toLowerCase())) return;
  const saved = await send("/api/settings", { providers: [...list, value] });
  state.boot.settings.providers = saved?.providers || [...list, value];  // /api/settings answers with the saved settings
  toast(`Added "${value}" to Settings > Providers.`);
}
function bindProviderCombo(id, root = document) {
  return bindListCombo(id, root, { rows: providerRows, kind: "provider", noun: "providers", label: "Providers", addNew: addProvider, place: "Settings &gt; Providers",
    empty: "No providers in Settings &gt; Providers yet." });
}

function bindListCombo(id, root, opts) {
  const input = root.querySelector("#" + id);
  if (!input || input.dataset.combo) return;
  input.dataset.combo = opts.kind;
  input.removeAttribute("list");
  input.parentElement.querySelector(".typeahead")?.remove();
  const listId = "comboList" + (++comboSeq);
  const wrap = document.createElement("span");
  wrap.className = "combo";
  input.before(wrap);
  wrap.append(input);
  const arrow = document.createElement("button");
  arrow.type = "button";
  arrow.className = "combo-btn";
  arrow.tabIndex = -1;
  arrow.setAttribute("aria-label", "Show " + opts.noun);
  arrow.title = "Show " + opts.noun;
  arrow.innerHTML = '<svg viewBox="0 0 12 12" width="12" height="12" aria-hidden="true"><path d="M2 4l4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.8"/></svg>';
  wrap.append(arrow);
  Object.assign(input, { autocomplete: "off" });
  input.setAttribute("role", "combobox");
  input.setAttribute("aria-autocomplete", "list");
  input.setAttribute("aria-expanded", "false");
  input.setAttribute("aria-controls", listId);
  const list = document.createElement("ul");
  list.id = listId;
  list.className = "combo-list hidden";
  list.setAttribute("role", "listbox");
  list.setAttribute("aria-label", opts.label);
  document.body.append(list);
  let shown = [], active = -1;
  const isOpen = () => !list.classList.contains("hidden");
  const place = () => {
    if (!input.isConnected) { comboPlacers.delete(place); list.remove(); return; }
    if (!isOpen()) return;
    const r = input.getBoundingClientRect();
    const clip = input.closest(".sheet-body")?.getBoundingClientRect();
    if (clip && (r.bottom < clip.top || r.top > clip.bottom)) return close();
    const below = window.innerHeight - r.bottom - 8, above = r.top - 8;
    const up = below < 160 && above > below;
    const room = Math.max(80, Math.min(260, up ? above : below));
    Object.assign(list.style, { left: Math.round(r.left) + "px", minWidth: Math.round(r.width) + "px", maxHeight: room + "px",
      top: up ? "" : Math.round(r.bottom + 2) + "px", bottom: up ? Math.round(window.innerHeight - r.top + 2) + "px" : "" });
  };
  const mark = (index) => {
    active = index;
    [...list.children].forEach((item, i) => item.setAttribute("aria-selected", String(i === active)));
    const item = list.children[active];
    if (item) { input.setAttribute("aria-activedescendant", item.id); item.scrollIntoView({ block: "nearest" }); }
    else input.removeAttribute("aria-activedescendant");
  };
  const open = (all) => {
    const query = all ? "" : input.value.trim().toLowerCase();
    shown = opts.rows().filter((row) => !query || row.title.toLowerCase().includes(query) || (row.abbr || "").toLowerCase().includes(query));
    const typed = input.value.trim();
    if (opts.addNew && typed && !all && !opts.rows().some((row) => row.title.toLowerCase() === typed.toLowerCase())) shown = [...shown, { title: typed, add: true }];
    list.innerHTML = shown.length
      ? shown.map((row, i) => row.add
        ? `<li role="option" id="${listId}-${i}" class="combo-add" aria-selected="false" data-pick="${esc(row.title)}" data-add="1">Add new: “${esc(row.title)}” to ${opts.place}</li>`
        : `<li role="option" id="${listId}-${i}" aria-selected="false" data-pick="${esc(row.title)}">${esc(row.title)}</li>`).join("")
      : `<li class="combo-empty" aria-disabled="true">${opts.empty}</li>`;
    list.classList.remove("hidden");
    input.setAttribute("aria-expanded", "true");
    const exact = shown.findIndex((row) => !row.add && row.title.toLowerCase() === input.value.trim().toLowerCase());
    mark(shown.length ? (exact >= 0 ? exact : all ? -1 : 0) : -1);
    if (exact >= 0 || all) list.children[Math.max(exact, 0)]?.scrollIntoView({ block: "nearest" });
    place();
  };
  function close() {
    list.classList.add("hidden");
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
    active = -1;
  }
  const pick = (index) => {
    if (!shown[index]) return;
    const row = shown[index];
    input.value = row.title;
    close();
    input.dispatchEvent(new Event("change", { bubbles: true }));
    if (row.add && opts.addNew) opts.addNew(row.title).catch((error) => toast(error.message));
  };
  list.onmousedown = (event) => {
    event.preventDefault();
    const item = event.target.closest("[data-pick]");
    if (item) pick([...list.children].indexOf(item));
  };
  arrow.onmousedown = (event) => event.preventDefault();
  arrow.onclick = () => { input.focus(); isOpen() ? close() : open(true); };
  input.addEventListener("input", () => open(false));
  input.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (!isOpen()) return open(event.altKey || !input.value.trim());
      if (!shown.length) return;
      mark(event.key === "ArrowDown" ? Math.min(shown.length - 1, active + 1) : Math.max(0, active - 1));
    } else if (event.key === "Enter" && isOpen() && active >= 0) {
      event.preventDefault();
      pick(active);
    } else if (event.key === "Escape" && isOpen()) {
      event.preventDefault();
      event.stopPropagation();
      close();
    } else if (event.key === "Tab") close();
  });
  input.addEventListener("blur", () => {
    close();
    input.value = expandNamed(input.value, opts.rows());
  });
  comboPlacers.add(place);
  comboPlacers.forEach((other) => other());  // drops lists of forms that were closed
}

// NEW-23: Cases/Dashboard show the request officer's last name (worked out by the server) with the full name as a tooltip.
// NEW-29: the case's CVIP Submission task (auto_key "cvip") shows a Submission ID box in the row right after it while it is complete.
function submissionField(task) {
  if (task.auto_key !== "cvip" || !task.done) return "";
  const value = esc(task.submission_id || "");
  return `<tr class="task-submission-row"><td colspan="2"><label class="task-submission">Submission ID<input data-task-submission="${task.id}" data-saved="${value}" value="${value}" maxlength="200" autocomplete="off"></label></td></tr>`;
}
function officerFull(item) { return [item.request_officer_title, item.request_officer_name].filter(Boolean).join(" "); }
function officerLast(item) { return item.officer_last ?? item.request_officer_name ?? ""; }
function tip(text) { return text ? ` title="${esc(text)}"` : ""; }
const ICON_EDIT = `<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" focusable="false"><path d="M4 20h4L18.5 9.5a2.12 2.12 0 0 0-4-4L4 16v4z" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/><path d="M13.5 6.5l4 4" fill="none" stroke="currentColor" stroke-width="2"/></svg>`;
// NEW-36: standard icon buttons. One down-arrow icon is used by every download button in the program.
const ICON_DOWNLOAD = `<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" focusable="false"><path d="M12 4v11M7 10.5l5 5 5-5M5 20h14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
const ICON_UPLOAD = `<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" focusable="false"><path d="M12 16V5M7 9.5l5-5 5 5M5 20h14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
const ICON_FOLDER = `<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" focusable="false"><path d="M3 6.5A1.5 1.5 0 0 1 4.5 5H9l2 2h8.5A1.5 1.5 0 0 1 21 8.5v9A1.5 1.5 0 0 1 19.5 19h-15A1.5 1.5 0 0 1 3 17.5v-11z" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/></svg>`;
const ICON_CLOSE_CASE = `<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" focusable="false"><rect x="4" y="4" width="16" height="16" rx="2" fill="none" stroke="currentColor" stroke-width="2"/><path d="M8 12.5l2.8 2.8L16.5 9" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
const downloadLabel = (text) => `${ICON_DOWNLOAD}<span>${esc(text)}</span>`;

// NEW-36: SW Data shows "Service provider / Account" where other items show make / model (in the app only).
function itemModel(item) {
  if (item.evidence_type === "SW Data") return [item.provider, item.account_identifier].filter(Boolean).join(" / ");
  return [item.make, item.model].filter(Boolean).join(" ");
}

// NEW-64: the suggested report file name. SW Data uses the old DFR Report Writer's warrant name,
// '(DFR #) - (Provider) (AccountID) Return.docx'; other items '(DFR #) - (Owner) (Model).docx'. No stray separators.
// NEW-72: SW Data names carry the suspect too (the item's Owner, else the case's Suspect Name):
// '(DFR #) - (Suspect) - (Provider) (AccountID) Return.docx'.
function swSuspect(item, caseRow) {
  return String(item.owner || (caseRow && caseRow.suspect_name) || "").trim();
}
// NEW-75 (1.0.14): a person's name in a report file name is First Last: "Doe, John" -> "John Doe",
// "Doe, John, Jr." -> "John Doe Jr."; a name without a comma is kept as typed (same rule as report_engine.name_first_last).
function nameFirstLast(name) {
  const one = (text) => {
    const parts = text.split(",").map((piece) => piece.trim());
    if (parts.length === 2) return [parts[1], parts[0]].filter(Boolean).join(" ");
    if (parts.length === 3) return [parts[1], parts[0], parts[2]].filter(Boolean).join(" ");
    return text.trim();
  };
  return String(name || "").split(/(\s*[;&]\s*)/).map((piece, index) => index % 2 === 0 ? one(piece) : piece).join("").replace(/\s+/g, " ").trim();
}
function reportFileName(item, caseRow) {
  const part = (value) => String(value || "").replace(/[<>:"/\\|?*]/g, "").replace(/\s+/g, " ").trim();
  if (item.evidence_type === "SW Data") {
    const dfr = part(item.evidence_number), provider = part(item.provider), account = part(item.account_identifier);
    const detail = [part(nameFirstLast(swSuspect(item, caseRow))), [provider, account ? `(${account})` : ""].filter(Boolean).join(" ")].filter(Boolean).join(" - ");
    const base = dfr && detail ? `${dfr} - ${detail} Return` : dfr ? `${dfr} - Return` : detail ? `${detail} Return` : "DFR_Warrant_Return";
    return `${base}.docx`;
  }
  return `${[part(item.evidence_number), [part(nameFirstLast(item.owner)), part(item.model)].filter(Boolean).join(" ")].filter(Boolean).join(" - ") || "DFR report"}.docx`;
}

// NEW-36: the extraction volume of the item's latest extraction (the device capacity is separate).
// NEW-66: SW Data shows only the data volume entered on Edit evidence (Volume + Scale), never an extraction's.
function swVolume(item) {
  const amount = String(item.volume ?? "").trim();
  return amount ? `${amount} ${item.scale || "GB"}` : "";
}
function extractionVolume(item) {
  if (item.evidence_type === "SW Data") return swVolume(item);
  const acq = (item.acquisitions || [])[(item.acquisitions || []).length - 1];
  return acq ? [acq.volume, acq.scale].filter(Boolean).join(" ") : "";
}

// NEW-36: evidence tables sort by any column header, like the Cases table (click again to reverse).
const EVIDENCE_SORT_VALUE = {
  dfr: (item) => `${String(item.year || 0).padStart(4, "0")}-${String(item.seq || 0).padStart(6, "0")}-${item.evidence_number || ""}`,
  owner: (item) => item.owner || "",
  model: (item) => itemModel(item),
  type: (item) => item.evidence_type || "",
  volume: (item) => {
    if (item.evidence_type === "SW Data") return swVolume(item) ? toGb(item.volume, item.scale || "GB") : -1;  // NEW-66
    const acq = (item.acquisitions || []).slice(-1)[0]; return acq ? toGb(acq.volume, acq.scale) : -1;
  },
  role: (item) => item.examiner_role || "",
  status: (item) => item.status || "",
  // NEW-37: by rank, so ascending lists Critical, High, Normal, Low
  priority: (item) => { const at = ["Critical", "High", "Normal", "Low"].indexOf(item.priority || "Normal"); return at < 0 ? 2 : at; },
};
function sortEvidence(items, sort) {
  const value = EVIDENCE_SORT_VALUE[sort?.key];
  if (!value) return items;
  return [...items].sort((a, b) => {
    const x = value(a), y = value(b);
    const order = typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y), undefined, { numeric: true, sensitivity: "base" });
    return order * sort.dir;
  });
}
function evidenceHead(columns, sort) {
  const label = { dfr: "DFR", owner: "Owner", model: "Make / model", type: "Type", volume: "Extraction volume", role: "Role", status: "Status", priority: "Priority" };
  return `<thead><tr><th></th>${columns.map((key) => `<th data-evsort="${key}" class="sortable${sort?.key === key ? (sort.dir > 0 ? " sorted-asc" : " sorted-desc") : ""}" aria-sort="${sort?.key === key ? (sort.dir > 0 ? "ascending" : "descending") : "none"}">${label[key]}</th>`).join("")}<th></th></tr></thead>`;
}
function bindEvidenceSort(root, sort, repaint) {
  root.querySelectorAll("th[data-evsort]").forEach((header) => header.onclick = () => {
    sort.dir = sort.key === header.dataset.evsort ? sort.dir * -1 : 1;
    sort.key = header.dataset.evsort;
    repaint();
  });
}

// NEW-73: icons of the item panel (Option A)
const ICON_CHECKLIST = `<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" focusable="false"><rect x="4" y="4" width="16" height="16" rx="2" fill="none" stroke="currentColor" stroke-width="2"/><path d="M8 12.5l2.8 2.8L16.5 9" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
const ICON_EXAM = `<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" focusable="false"><path d="M6 3h9l4 4v14H6z" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/><path d="M9 11h7M9 15h7" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>`;
const ICON_PHOTO = `<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" focusable="false"><rect x="3" y="6" width="18" height="14" rx="2" fill="none" stroke="currentColor" stroke-width="2"/><circle cx="12" cy="13" r="3.5" fill="none" stroke="currentColor" stroke-width="2"/><path d="M8.5 6l1.5-2h4l1.5 2" fill="none" stroke="currentColor" stroke-width="2"/></svg>`;
const ICON_COPY = `<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" focusable="false"><rect x="8" y="8" width="12" height="12" rx="2" fill="none" stroke="currentColor" stroke-width="2"/><path d="M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3" fill="none" stroke="currentColor" stroke-width="2"/></svg>`;
const ICON_X = `<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" focusable="false"><path d="M6 6l12 12M18 6L6 18" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"/></svg>`;
const ICON_REMOVE = `<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" focusable="false"><path d="M6 6l12 12M18 6L6 18" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"/></svg>`;
function shortAgency(item) {
  // NEW-20: the server sends agency_short (Settings > Agencies abbreviation, else state code + initials).
  // Display only; the stored agency and the reports keep the full name.
  return item.agency_short || (item.request_agency || "").trim();
}

function titleRows() {
  return (state.boot?.settings?.titles || []).map((item) => typeof item === "string" ? { title: item, abbr: "" } : item);
}

function titleNames() {
  return titleRows().map((item) => item.title);
}

function shortTitle(title) {
  const row = titleRows().find((item) => item.title === title);
  return row?.abbr || title || "";
}

function fitFilters(root) {
  fitAllSelects(root);
}

// NEW-93 (1.0.19): the B+3 layout. Breadcrumbs above the page title, tags (pills), the side panel for one item.
function pill(text, cls = "") { return text ? `<span class="pill ${cls}">${esc(text)}</span>` : ""; }
function setCrumbs(parts) {
  const box = $("crumbs");
  if (!box) return;
  box.innerHTML = parts.map((part, index) => index === parts.length - 1 ? `<b aria-current="page">${esc(part.t)}</b>`
    : `<button type="button" class="crumb-link" ${part.id ? `id="${part.id}"` : ""} data-crumb="${index}">${esc(part.t)}</button>`).join('<span class="sep" aria-hidden="true">/</span>');
  box.querySelectorAll("[data-crumb]").forEach((link) => link.onclick = () => { const go = parts[Number(link.dataset.crumb)].go; if (go) go(); });
}
const VIEW_NAMES = { dashboard: "Dashboard", cases: "Cases", evidence: "Evidence", stats: "Stats", settings: "Settings" };
async function paintNavCount() {
  try {
    const cases = await api("/api/cases");
    const box = $("navCaseCount");
    if (box) { const open = cases.filter((item) => item.status !== "Closed").length; box.textContent = open; box.title = `${open} open case${open === 1 ? "" : "s"}`; }
  } catch (error) { /* the count is only a hint */ }
}
let panelStale = false;
function itemPanelOpen() { return !$("itemPanel").classList.contains("hidden"); }
function closeItemPanel(clear = true) {
  const panel = $("itemPanel");
  if (!panel) return;
  panel.classList.add("hidden");
  panel.innerHTML = "";
  document.documentElement.classList.remove("panel-open");
  if (!clear) return;
  const id = state.expandedId;
  state.expandedId = null;
  document.querySelectorAll("[data-toggle].selected-dfr").forEach((row) => { row.classList.remove("selected-dfr"); row.querySelector(".chevron")?.classList.remove("open"); });
  const row = id && document.querySelector(`[data-toggle="${id}"]`);
  if (row) row.focus?.({ preventScroll: true });
}

async function boot() {
  state.boot = await api("/api/bootstrap");
  $("setupTitle").value = "";
  bindTitleCombo("setupTitle");
  if (state.boot.setup_needed) $("setup").classList.remove("hidden");
  else paintBrand();
  applyTheme();
  document.querySelectorAll("#nav button").forEach((button) => button.classList.toggle("active", button.dataset.view === state.view));
  render();
  bindGlobalSearch();
  if (state.boot.photo_cleanup) photoCleanupNotice(state.boot.photo_cleanup);
}

// NEW-59: once after the update: thumbnail copies (thumb.jpg) that 1.0.11 saved as photos were taken off their items
// and moved, not deleted, to a cleanup folder in the vault.
async function photoCleanupNotice(info) {
  const count = Number(info.moved) || 0;
  const html = `<p>DFR Manager 1.0.11 could save a photo's small preview (<b>thumb.jpg</b>) as an extra photo when a thumbnail was dragged in the page.
    This update found <b>${count}</b> such cop${count === 1 ? "y" : "ies"}, took ${count === 1 ? "it" : "them"} off the evidence items and moved ${count === 1 ? "it" : "them"} to:</p>
    <p class="path-line"><code>${esc(info.folder)}</code></p>
    <p>Nothing was deleted, and the original photos are unchanged. <i>cleanup-log.json</i> in that folder lists each copy and the photo it came from. You can delete the folder once you have looked.</p>`;
  for (;;) {
    const go = await askChoice("Photo previews cleaned up", html, [{ value: "folder", label: "Open folder" }, { value: "ok", label: "OK", solid: true }]);
    if (go === "folder") { try { await send("/api/open-path", { path: info.folder }); } catch (error) { alert(error.message); } continue; }
    break;
  }
  await send("/api/photo-cleanup/ack", {});
}

let renderToken = 0;

// NEW-37: every list screen keeps its place. Sort, filters and the case tab live in `state` (and are copied to
// sessionStorage, so a page reload in the same window keeps them; a fresh start of the app begins clean). The
// scroll position of the page and of every scrolled box is remembered per screen (Dashboard, Cases, Evidence,
// Stats, each Settings page, each case and tab) when you leave it or when it is redrawn after Save / close /
// delete, and put back when you return by Back, the browser's back, the sidebar or a link. An edited row is
// highlighted and scrolled into view only if it is off screen.
const VIEW_MEMORY_KEY = "dfr.viewMemory.v1";
const PREF_KEYS = ["caseFilters", "caseSort", "evidenceFilters", "evidenceSort", "caseEvidenceSort", "dashSort", "statFilters", "caseTabs", "settingsPage", "filesView"];
const viewMemory = (() => { try { return JSON.parse(sessionStorage.getItem(VIEW_MEMORY_KEY) || "{}") || {}; } catch (error) { return {}; } })();
if (!viewMemory.screens) viewMemory.screens = {};
PREF_KEYS.forEach((key) => { if (viewMemory.prefs && viewMemory.prefs[key] !== undefined) state[key] = viewMemory.prefs[key]; });
function persistViewMemory() {
  viewMemory.prefs = Object.fromEntries(PREF_KEYS.filter((key) => state[key] !== undefined).map((key) => [key, state[key]]));
  try { sessionStorage.setItem(VIEW_MEMORY_KEY, JSON.stringify(viewMemory)); } catch (error) { /* private mode: memory only */ }
}
function screenKey(view = state.view, caseId = state.caseId) {
  if (view === "cases" && caseId) return `case:${caseId}:${(state.caseTabs || {})[caseId] || "evidence"}`;  // each case keeps its own tab
  if (view === "settings") return `settings:${state.settingsPage || "examiner"}`;
  return view;
}
function scrollBoxKey(el, root) {
  if (el.id) return "#" + el.id;
  const classes = [...el.classList].filter((name) => /^[\w-]+$/.test(name) && !/^(selected|active|open|hidden)/.test(name));
  const selector = el.tagName.toLowerCase() + classes.map((name) => "." + name).join("");
  return selector + ":" + [...root.querySelectorAll(selector)].indexOf(el);
}
function findScrollBox(key, root) {
  if (key.startsWith("#")) return document.getElementById(key.slice(1));
  const at = key.lastIndexOf(":");
  try { return root.querySelectorAll(key.slice(0, at))[Number(key.slice(at + 1))] || null; } catch (error) { return null; }
}
function rememberScreen(key = state.renderedKey) {
  const view = $("view");
  if (!key || !view || !view.firstElementChild || view.querySelector(":scope > p.help:only-child")) return;  // nothing drawn yet
  const boxes = {};
  view.querySelectorAll("*").forEach((el) => { if (el.scrollTop > 0 || el.scrollLeft > 0) boxes[scrollBoxKey(el, view)] = [el.scrollTop, el.scrollLeft]; });
  viewMemory.screens[key] = { y: window.scrollY, x: window.scrollX, boxes };
  persistViewMemory();
}
let restoreRun = 0;
function restoreScreen(key) {
  const run = ++restoreRun;
  const memory = viewMemory.screens[key];
  const view = $("view");
  const apply = () => {
    if (run !== restoreRun) return true;
    let done = true;
    Object.entries(memory?.boxes || {}).forEach(([boxKey, [top, left]]) => {
      const el = findScrollBox(boxKey, view);
      if (!el) { done = false; return; }
      el.scrollTop = top; el.scrollLeft = left;
      if (Math.abs(el.scrollTop - top) > 2) done = false;
    });
    window.scrollTo(memory?.x || 0, memory?.y || 0);
    if (Math.abs(window.scrollY - (memory?.y || 0)) > 2) done = false;
    return done;
  };
  const stop = () => { restoreRun++; ["wheel", "keydown", "mousedown", "touchstart"].forEach((name) => window.removeEventListener(name, stop, true)); };
  ["wheel", "keydown", "mousedown", "touchstart"].forEach((name) => window.addEventListener(name, stop, { capture: true, once: true }));
  const started = Date.now();
  const again = () => {
    const done = apply();
    if (!done && run === restoreRun && Date.now() - started < 900) setTimeout(again, 60);
    else { if (run === restoreRun) stop(); flashEdited(); }
  };
  again();
}
function flashEdited() {
  const target = state.flash;
  state.flash = null;
  if (!target) return;
  const hit = $("view").querySelector(target);
  const row = hit && (hit.closest("tr, .dash-row, li") || hit);
  if (!row) return;
  row.classList.remove("row-flash"); void row.offsetWidth; row.classList.add("row-flash");
  setTimeout(() => row.classList.remove("row-flash"), 2600);
  const box = row.getBoundingClientRect();
  const scroller = row.closest(".dfr-scroll");
  const area = scroller ? scroller.getBoundingClientRect() : { top: 0, bottom: window.innerHeight };
  if (box.top < area.top || box.bottom > area.bottom) row.scrollIntoView({ block: "nearest" });
}
function navigate(view, caseId = null, fromHistory = false) {
  rememberScreen();
  state.view = view;
  state.caseId = caseId;
  // NEW-48: a case opened from the Dashboard's Evidence waiting list goes Back to the Dashboard (also after the browser's back / forward)
  const from = fromHistory ? ((history.state && history.state.from) || null) : (state.nextFrom || null);
  state.nextFrom = null;
  state.caseFrom = view === "cases" && caseId ? from : null;
  if (!fromHistory) {
    try { history.pushState({ dfr: true, view, caseId, from: state.caseFrom }, "", location.pathname + location.search); } catch (error) { /* ignore */ }
  }
  document.querySelectorAll("#nav button").forEach((button) => button.classList.toggle("active", button.dataset.view === view));
  render();
}
window.addEventListener("popstate", (event) => {
  const target = event.state && event.state.dfr ? event.state : { view: "dashboard", caseId: null };
  if (!$("modal").classList.contains("hidden")) closeModal();
  closePhotoGallery();
  navigate(target.view, target.caseId || null, true);
});
try { history.replaceState({ dfr: true, view: state.view, caseId: state.caseId }, "", location.pathname + location.search); } catch (error) { /* ignore */ }

function setView(view, caseId = null) {
  navigate(view, caseId);
}

async function render() {
  const token = ++renderToken;
  const view = $("view");
  const sameScreen = state.renderedKey && state.renderedKey === screenKey();
  if (sameScreen) rememberScreen();  // redrawn after Save / close / delete: keep the place
  view.style.minHeight = sameScreen ? view.offsetHeight + "px" : "";  // no jump to the top while it reloads
  view.innerHTML = "<p class='help'>Loading...</p>";
  panelStale = true;  // NEW-93: the item panel stays only if the new screen shows the item again
  document.body.classList.toggle("on-case", state.view === "cases" && !!state.caseId);
  if (!(state.view === "cases" && state.caseId)) state.addEvidence = null;
  if (!(state.view === "cases")) setCrumbs([{ t: "DFR Manager", go: () => setView("dashboard") }, { t: VIEW_NAMES[state.view] || "" }]);
  const current = () => token === renderToken && state.view;
  try {
    if (state.view === "dashboard") {
      await renderDashboard(view, current);
      const note = state.boot && state.boot.settings && state.boot.settings.recovery_note;
      if (note && current() && !$("recoveryNote")) view.insertAdjacentHTML("afterbegin", `<p class="help" id="recoveryNote"><strong>Data recovered.</strong> ${esc(note)}</p>`);  // NEW-35
    } else if (state.view === "cases") await (state.caseId ? renderCase(view, current) : renderCases(view, current));
    else if (state.view === "evidence") await renderEvidence(view, current);
    else if (state.view === "stats") await renderStats(view, current);
    else if (state.view === "settings") await renderSettings(view, current);
  } catch (error) {
    if (!current()) return;
    view.innerHTML = `<p class="error">This screen did not load. ${esc(error.message || error)}</p>`;
  }
  if (token !== renderToken) return;
  if (panelStale && itemPanelOpen()) closeItemPanel(false);
  paintNavCount();
  view.style.minHeight = "";
  state.renderedKey = screenKey();
  persistViewMemory();
  restoreScreen(state.renderedKey);
}

async function renderDashboard(view, current = () => true) {
  $("kicker").textContent = "Workstation";
  $("title").textContent = "Dashboard";
  const cases = await api("/api/cases");
  const evidence = await api("/api/evidence");
  if (!current()) return;
  const openCases = cases.filter((item) => item.status === "Open");
  const caseNumbers = Object.fromEntries(cases.map((item) => [item.id, item.case_number]));  // NEW-48: named in each waiting row's label
  // NEW-36 item 14: the waiting evidence is listed by the item's own priority, Critical first (same priority keeps the list order).
  const rank = (item) => { const at = ["Critical", "High", "Normal", "Low"].indexOf(item.priority || "Normal"); return at < 0 ? 2 : at; };
  const waiting = evidence.filter((item) => !item.exam_complete).sort((a, b) => rank(a) - rank(b));
  const sortCases = () => {
    const mode = $("dashSort").value;
    const sorted = [...openCases].sort((a, b) => {
      const date = (item) => item.request_date || "";
      if (mode === "number") return (a.case_number || "").localeCompare(b.case_number || "");
      if (mode === "number-desc") return (b.case_number || "").localeCompare(a.case_number || "");
      if (mode === "priority") return ["Critical", "High", "Normal", "Low"].indexOf(a.priority) - ["Critical", "High", "Normal", "Low"].indexOf(b.priority) || (a.case_number || "").localeCompare(b.case_number || "");
      const byDate = date(a).localeCompare(date(b));
      const byNumber = (a.case_number || "").localeCompare(b.case_number || "");
      if (mode === "oldest") return byDate || byNumber;
      return -byDate || byNumber;
    });
    $("dashCases").innerHTML = sorted.map((item) => `<p class="${item.icac === "Yes" ? "case-icac" : "case-clear"} dash-row dash-case-row"><span class="dash-text"><button class="ghost" data-open="${item.id}">${esc(item.case_number)}</button> <span class="dash-agency" title="${esc(item.request_agency || "")}">${esc(shortAgency(item))}</span> · ${officerLast(item) ? `<span class="dash-officer" title="${esc(officerFull(item))}">${esc(officerLast(item))}</span>` : "No officer"}${item.suspect_name ? ` · <span class="dash-suspect" title="${esc(item.suspect_name)}">${esc(item.suspect_name)}</span>` : ""} · ${esc(item.crime || "No crime")}</span><button class="icon-btn icon-close-case" data-close-case="${item.id}" title="Close case ${esc(item.case_number)}" aria-label="Close case ${esc(item.case_number)}">${ICON_CLOSE_CASE}</button></p>`).join("") || "<p class='help'>No open cases.</p>";
    $("dashCases").querySelectorAll("[data-open]").forEach((button) => button.onclick = () => setView("cases", Number(button.dataset.open)));
    $("dashCases").querySelectorAll("[data-close-case]").forEach((button) => button.onclick = () => closeCase(openCases.find((item) => item.id === Number(button.dataset.closeCase))));
  };
  view.innerHTML = `<div class="grid-2">
    <section class="card"><div class="box-head"><h3>Open cases (${openCases.length})</h3><span class="push"><select id="dashSort"><option value="number">Case number A-Z</option><option value="number-desc">Case number Z-A</option><option value="newest">Newest first</option><option value="oldest">Oldest first</option><option value="priority">Priority</option></select><button class="solid" id="dashNewCase">New case</button></span></div><div class="dash-list" id="dashCases"></div></section>
    <section class="card"><h3>Evidence waiting (${waiting.length})</h3><div class="dash-list" id="dashEvidence">${waiting.map((item) => `<p class="${item.icac === "Yes" ? "case-icac" : "case-clear"} dash-row dash-item" data-priority="${esc(item.priority || "Normal")}" data-open-item="${item.id}" role="button" tabindex="0" title="Open this item in its case" aria-label="Open evidence item ${esc(item.evidence_number)}${caseNumbers[item.case_id] ? ` (case ${esc(caseNumbers[item.case_id])})` : ""}">${item.priority && item.priority !== "Normal" ? `<strong class="dash-priority">${esc(item.priority)}</strong> · ` : ""}${esc(item.evidence_number)} · ${esc(itemModel(item) || (item.evidence_type === "SW Data" ? "No provider" : "No model"))} · ${esc(item.owner || "No owner")}</p>`).join("") || "<p class='help'>Nothing waiting.</p>"}</div></section>
  </div>`;
  if (state.dashSort && [...$("dashSort").options].some((option) => option.value === state.dashSort)) $("dashSort").value = state.dashSort;  // NEW-37
  $("dashSort").onchange = () => { state.dashSort = $("dashSort").value; persistViewMemory(); sortCases(); };
  sortCases();
  $("dashNewCase").onclick = () => caseForm();
  // NEW-48: each waiting item opens in its case's Evidence tab, expanded (as a click on its row there); Enter or Space from the keyboard
  $("dashEvidence").querySelectorAll("[data-open-item]").forEach((row) => {
    const item = waiting.find((entry) => entry.id === Number(row.dataset.openItem));
    row.onclick = () => openItemFromDashboard(item);
    row.onkeydown = (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); openItemFromDashboard(item); } };
  });
  const back = state.dashFocus && $("dashEvidence").querySelector(`[data-open-item="${state.dashFocus}"]`);
  state.dashFocus = null;
  if (back) back.focus({ preventScroll: true });  // NEW-48: back from the item, the keyboard focus is on its row again
}

function openItemFromDashboard(item) {
  if (!item || !item.case_id) return;
  state.caseTabs = { ...(state.caseTabs || {}), [item.case_id]: "evidence" };
  state.expandedId = item.id;
  state.flash = `[data-toggle="${item.id}"]`;
  state.dashFocus = item.id;
  state.nextFrom = "dashboard";
  setView("cases", item.case_id);
}

function toGb(volume, scale) {
  const amount = Number(volume);
  if (!amount) return 0;
  if (scale === "TB") return amount * 1024;
  if (scale === "MB") return amount / 1024;
  return amount;
}

async function renderStats(view, current = () => true) {
  $("kicker").textContent = "Stats";
  $("title").textContent = "Stats";
  const cases = await api("/api/cases");
  const evidence = await api("/api/evidence");
  if (!current()) return;
  const years = [...new Set(cases.map((item) => item.year).filter(Boolean))].sort();
  view.innerHTML = `<div class="toolbar filters">
    <select id="statYear"><option value="">All years</option>${years.map((year) => `<option>${year}</option>`).join("")}</select>
    <select id="statMonth"><option value="">All months</option>${["01","02","03","04","05","06","07","08","09","10","11","12"].map((month, index) => `<option value="${month}">${["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"][index]}</option>`).join("")}</select>
  </div><div id="statBody"></div>`;
  // NEW-37: the Stats year / month stay chosen when you come back
  const statSaved = state.statFilters || {};
  if (statSaved.year && [...$("statYear").options].some((option) => option.value === statSaved.year)) $("statYear").value = statSaved.year;
  if (statSaved.month) $("statMonth").value = statSaved.month;
  let paintRun = 0;
  const paint = async () => {
    const run = ++paintRun;
    const year = $("statYear").value;
    const month = $("statMonth").value;
    // NEW-37 / NEW-83: Search Warrants / Subpoenas come from the server (Investigator or Assisting cases, dated by the record's Date)
    let legal = null;
    try { legal = await api(`/api/stats/legal?year=${encodeURIComponent(year)}&month=${encodeURIComponent(month)}`); } catch (error) { legal = null; }
    if (run !== paintRun || !current() || !$("statBody")) return;
    const undated = legal ? legal.undated.search_warrants + legal.undated.subpoenas : 0;
    const legalNote = legal ? `Records of type Search Warrant (not the affidavit, inventory or return) and Subpoena on cases where your role is ${esc(legal.roles_counted.join(" / "))}. Counted by each record's Date${(year || month) && undated ? `; ${undated} undated record${undated === 1 ? " is" : "s are"} left out of this period` : ""}.` : "Legal document counts could not be loaded.";
    const chosenCases = cases.filter((item) => (!year || item.year === year) && (!month || (item.request_date || "").slice(5, 7) === month));
    const caseIds = new Set(chosenCases.map((item) => item.id));
    const items = evidence.filter((item) => !year && !month ? true : caseIds.has(item.case_id));
    const icacCases = chosenCases.filter((item) => item.icac === "Yes").length;
    const icacItems = items.filter((item) => item.icac === "Yes").length;
    const types = {};
    items.forEach((item) => { types[item.evidence_type || "Other"] = (types[item.evidence_type || "Other"] || 0) + 1; });
    const gb = items.reduce((sum, item) => sum + toGb(item.effective_volume ?? item.volume, item.effective_scale || item.scale), 0);
    const icacGb = items.filter((item) => item.icac === "Yes").reduce((sum, item) => sum + toGb(item.effective_volume ?? item.volume, item.effective_scale || item.scale), 0);
    $("statBody").innerHTML = `<div class="stat-row cases-row">
      <article class="card stat"><h3>Cases</h3><strong>${chosenCases.length}</strong></article>
      <article class="card stat case-icac"><h3>ICAC cases</h3><strong>${icacCases}</strong></article>
      <article class="card stat case-clear"><h3>Non-ICAC cases</h3><strong>${chosenCases.length - icacCases}</strong></article>
    </div>
    <div class="stat-row exams-row">
      <article class="card stat"><h3>Exams</h3><strong>${items.length}</strong></article>
      <article class="card stat case-icac"><h3>ICAC exams</h3><strong>${icacItems}</strong></article>
      <article class="card stat case-clear"><h3>Non-ICAC exams</h3><strong>${items.length - icacItems}</strong></article>
    </div>
    <div class="stat-row cases-row">
      <article class="card stat"><h3>GB examined</h3><strong>${gb.toFixed(1)}</strong></article>
      <article class="card stat case-icac"><h3>ICAC GB</h3><strong>${icacGb.toFixed(1)}</strong></article>
      <article class="card stat case-clear"><h3>Non-ICAC GB</h3><strong>${(gb - icacGb).toFixed(1)}</strong></article>
    </div>
    <div class="stat-row legal-row">
      <article class="card stat" id="statWarrants"><h3>Search Warrants</h3><strong>${legal ? legal.search_warrants : "–"}</strong></article>
      <article class="card stat" id="statSubpoenas"><h3>Subpoenas</h3><strong>${legal ? legal.subpoenas : "–"}</strong></article>
      <p class="help legal-stat-note" id="legalStatNote">${legalNote}</p>
    </div>
    <section class="card exam-types"><h3>Exam types</h3><table><tbody>${Object.entries(types).sort((a, b) => b[1] - a[1]).map(([type, count]) => `<tr><td>${esc(type)}</td><td>${count}</td></tr>`).join("") || "<tr><td>No exams in that period.</td></tr>"}</tbody></table></section>`;
  };
  view.querySelectorAll("select").forEach((input) => input.onchange = () => {
    state.statFilters = { year: $("statYear").value, month: $("statMonth").value };
    persistViewMemory();
    paint();
  });
  paint();
}

async function renderCases(view, current = () => true) {
  $("kicker").textContent = "Cases";
  $("title").textContent = "Cases";
  setCrumbs([{ t: "Cases", go: () => setView("cases") }, { t: "All cases" }]);
  const cases = await api("/api/cases");
  if (!current()) return;
  const years = [...new Set(cases.map((item) => item.year).filter(Boolean))].sort();
  view.innerHTML = `<div class="toolbar filters">
    <button class="solid" id="newCase">Add case</button>
    <select id="year"><option value="">Year</option>${years.map((year) => `<option>${year}</option>`).join("")}</select>
    <select id="status">${options([...state.boot.statuses, "All"], "Open")  /* NEW-50: Open / Closed / All */}</select>
    <select id="role"><option value="">Role</option>${options(state.boot.roles)}</select>
    <select id="priority"><option value="">Priority</option>${options(state.boot.priorities)}</select>
    <select id="icac"><option value="">All ICAC statuses</option><option>ICAC</option><option>Non-ICAC</option></select>
  </div>
  <div class="chips" id="caseChips" role="group" aria-label="Quick filters"><span class="lbl">Quick filters</span>
    <button type="button" class="chip" data-chip="status:Open" aria-pressed="false">Open</button>
    <button type="button" class="chip" data-chip="icac:ICAC" aria-pressed="false"><span class="dot icac"></span>ICAC</button>
    <button type="button" class="chip" data-chip="icac:Non-ICAC" aria-pressed="false"><span class="dot non"></span>Non-ICAC</button>
    <button type="button" class="chip" data-chip="priority:High" aria-pressed="false">High priority</button>
    <button type="button" class="chip" data-chip="role:Investigator" aria-pressed="false">I'm investigator</button></div>
  <div class="listbar" id="caseListbar"><b id="caseShown">0</b>&nbsp;cases shown<span class="legend" id="caseLegend"></span></div>
  <div class="gridwrap"><table class="cases-table data-grid"><colgroup><col class="col-case"><col class="col-reqdate"><col class="col-agency"><col class="col-officer"><col class="col-suspect"><col class="col-crime"><col class="col-status"><col class="col-priority"><col class="col-actions"></colgroup><thead><tr>
    <th data-sort="case_number">Case number</th><th data-sort="request_date">Request date</th><th data-sort="agency">Request agency</th><th data-sort="officer">Officer</th><th data-sort="suspect_name">Suspect</th><th data-sort="crime">Crime</th>
    <th data-sort="status">Status</th><th data-sort="priority">Priority</th><th><span class="sr-only">Actions</span></th>
  </tr></thead>
  <tbody id="caseRows"></tbody></table></div>`;
  // NEW-37: the filters and sort survive a re-render (closing a case from its row keeps "All" / the year selected)
  const saved = state.caseFilters || {};
  ["year", "status", "role", "priority", "icac"].forEach((id) => {
    if (saved[id] !== undefined && [...$(id).options].some((option) => option.value === saved[id])) $(id).value = saved[id];
  });
  const sort = state.caseSort || (state.caseSort = { key: "case_number", dir: 1 });
  const valueOf = (item, key) => key === "agency" ? shortAgency(item) : key === "officer" ? officerLast(item) : (item[key] || "");
  const paint = () => {
    const rows = cases.filter((item) => {
      if ($("year").value && item.year !== $("year").value) return false;
      if ($("status").value !== "All" && item.status !== $("status").value) return false;
      if ($("role").value && item.examiner_role !== $("role").value) return false;
      if ($("priority").value && item.priority !== $("priority").value) return false;
      if ($("icac").value === "ICAC" && item.icac !== "Yes") return false;
      if ($("icac").value === "Non-ICAC" && item.icac === "Yes") return false;
      return true;
    }).sort((a, b) => String(valueOf(a, sort.key)).localeCompare(String(valueOf(b, sort.key)), undefined, { numeric: true }) * sort.dir);
    $("caseRows").innerHTML = rows.map((item) => `<tr class="${item.icac === "Yes" ? "case-icac" : "case-clear"}">
      <td class="case-number-cell"><button class="ghost" data-open="${item.id}" title="${esc(item.case_number)}">${esc(item.case_number || "(no case number)")}</button>${item.icac === "Yes" ? '<span class="pill icac inline-tag">ICAC</span>' : ""}</td>
      <td class="reqdate-cell">${esc(showDate(item.request_date || ""))}</td>
      <td title="${esc(item.request_agency || "")}">${esc(shortAgency(item))}</td><td class="officer-cell"${tip(officerFull(item))}>${esc(officerLast(item))}</td><td class="suspect-cell"${tip(item.suspect_name)}>${esc(item.suspect_name || "")}</td><td class="crime-cell"${tip(item.crime)}>${esc(item.crime || "")}</td>
      <td class="status-cell"${tip(item.status)}>${pill(item.status, item.status === "Closed" ? "closed" : "open")}</td><td class="priority-cell"${tip(item.priority)}>${["High", "Critical"].includes(item.priority) ? pill(item.priority, "high") : esc(item.priority)}</td>
      <td class="row-actions-cell">${item.status === "Closed" ? `<span class="icon-btn icon-spacer" aria-hidden="true"></span>` : `<button class="icon-btn icon-close-case" data-close-row="${item.id}" title="Close case ${esc(item.case_number)}" aria-label="Close case ${esc(item.case_number)}">${ICON_CLOSE_CASE}</button>`}<button class="icon-btn icon-edit" data-edit="${item.id}" title="Edit case" aria-label="Edit case">${ICON_EDIT}</button><button class="icon-btn icon-remove" data-remove="${item.id}" title="Remove case" aria-label="Remove case">${ICON_REMOVE}</button></td>
    </tr>`).join("");
    // NEW-93: count, ICAC legend and the quick-filter chips follow the real filters
    const icacShown = rows.filter((item) => item.icac === "Yes").length;
    $("caseShown").textContent = rows.length;
    $("caseLegend").innerHTML = ` · <span class="dot icac"></span>${icacShown} ICAC · <span class="dot non"></span>${rows.length - icacShown} non-ICAC`;
    view.querySelectorAll("[data-chip]").forEach((chip) => { const [id, value] = chip.dataset.chip.split(":"); const on = $(id).value === value; chip.classList.toggle("on", on); chip.setAttribute("aria-pressed", String(on)); });
    view.querySelectorAll("th[data-sort]").forEach((header) => {  // NEW-37: show which column sorts (it is kept when you come back)
      const on = header.dataset.sort === sort.key;
      header.classList.toggle("sorted-asc", on && sort.dir > 0); header.classList.toggle("sorted-desc", on && sort.dir < 0);
      header.setAttribute("aria-sort", on ? (sort.dir > 0 ? "ascending" : "descending") : "none");
    });
    view.querySelectorAll("[data-open]").forEach((button) => button.onclick = () => setView("cases", Number(button.dataset.open)));
    view.querySelectorAll("[data-edit]").forEach((button) => button.onclick = () => caseForm(cases.find((item) => item.id === Number(button.dataset.edit))));
    // NEW-37: close a case from its row (same confirm and close as the case screen and the Dashboard)
    view.querySelectorAll("[data-close-row]").forEach((button) => button.onclick = () => closeCase(cases.find((item) => item.id === Number(button.dataset.closeRow))));
    view.querySelectorAll("[data-remove]").forEach((button) => button.onclick = async () => {
      if (confirm("Remove this case and its evidence?")) { await api("/api/cases/" + button.dataset.remove, { method: "DELETE" }); render(); }
    });
  };
  view.querySelectorAll("select").forEach((input) => input.onchange = () => {
    state.caseFilters = Object.fromEntries(["year", "status", "role", "priority", "icac"].map((id) => [id, $(id).value]));
    paint();
  });
  view.querySelectorAll("[data-chip]").forEach((chip) => chip.onclick = () => {  // NEW-93: a chip sets (or clears) its filter
    const [id, value] = chip.dataset.chip.split(":");
    const select = $(id);
    if (![...select.options].some((option) => option.value === value)) return;
    select.value = select.value === value ? (id === "status" ? "All" : "") : value;
    select.dispatchEvent(new Event("change"));
  });
  view.querySelectorAll("th[data-sort]").forEach((header) => header.onclick = () => {
    sort.dir = sort.key === header.dataset.sort ? sort.dir * -1 : 1;
    sort.key = header.dataset.sort;
    paint();
  });
  $("newCase").onclick = () => caseForm();
  paint();
  fitFilters(view);
}

function caseForm(existing, fromTemplate) {
  const settings = state.boot.settings;
  const templates = state.boot.case_templates || [];
  // NEW-27: the Cases toolbar has filters with the same ids (role, status, priority, icac); read this dialog's own fields.
  const field = (id) => $("modalBody").querySelector("#" + id);
  const value = (id) => (field(id) || {}).value || "";
  const startPicker = existing ? "" : `<label>Start from template<select id="caseFromTemplate"><option value="">Blank case</option>${templates.map((row) => `<option value="${row.id}" ${fromTemplate && String(fromTemplate.id) === String(row.id) ? "selected" : ""}>${esc(row.name)}</option>`).join("")}</select></label>
    <p class="help">Templates fill agency, offense, role and other case defaults. Suspect name, case number and dates stay blank. Manage templates in Settings &gt; Case templates.</p>
    <input type="hidden" id="caseTemplateId" value="${esc(fromTemplate?.id || "")}">`;
  openModal(existing ? "Edit case" : "Add case", `${startPicker}<div class="case-top">
    <label>Examiner<input id="examiner" value="${esc(existing?.examiner || settings.examiner_name)}"></label>
    <label>Role<select id="role">${options(state.boot.roles, existing?.examiner_role || "Assisting")}</select></label>
    <label>Status<select id="status">${options(state.boot.statuses, existing?.status || "Open")}</select></label>
    <label>Priority<select id="priority">${options(state.boot.priorities, existing?.priority || "Normal")}</select></label>
  </div>
  <div class="case-id-line">
    <label class="case-number">Case number<input id="caseNumber" value="${esc(existing?.case_number || "")}"></label>
    <label>Crime<select id="crime"><option value=""></option>${options(state.boot.crimes, existing?.crime || "")}</select></label>
    <label class="case-icac">ICAC<select id="icac">${options(["No", "Yes"], existing?.icac || "No")}</select></label>
  </div>
  <div class="case-date-line">
    <label class="case-date">Request date<input id="requestDate" value="${esc(showDate(existing?.request_date || ""))}" placeholder="M/D/YYYY"></label>
    <label class="case-agency">Request agency<input id="agency" value="${esc(existing?.request_agency || "")}"></label>
  </div>
  <div class="case-officer-line">
    <label class="officer-title">Request officer title<input id="officerTitle" value="${esc(existing?.request_officer_title || "")}"></label>
    <label class="officer-name">Request officer name<input id="officerName" value="${esc(existing?.request_officer_name || "")}" placeholder="Type to pick a saved contact"></label>
  </div>
  <p class="help contact-note" id="contactNote" aria-live="polite"></p>
  <div class="grid-2">
    <label>Phone<input id="phone" value="${esc(existing?.phone || "")}"></label>
    <label>Email<input id="email" value="${esc(existing?.email || "")}"></label>
  </div>
  <div class="grid-2 case-city-line">
    <label>Suspect Name<input id="suspectName" value="${esc(existing?.suspect_name || "")}"></label>
    <label>Offense City<input id="city" value="${esc(existing?.request_city || "")}"></label>
  </div>
  <div class="case-folder-line">
    <div class="case-subfolder"><span class="field-label">Vault folder</span>
      <span class="subfolder-pick"><input type="hidden" id="caseSubfolder" value="${esc(existing ? (existing.subfolder || "") : (settings.last_case_subfolder || ""))}">
      <output id="caseSubfolderShow" class="subfolder-show" aria-live="polite"></output>
      <button type="button" class="ghost" id="caseBrowse" title="Choose a folder inside the vault (a native folder picker opens)">Browse…</button>
      <button type="button" class="ghost" id="caseSubfolderReset" title="">Reset</button></span></div>
    <span class="help folder-preview" id="folderPreview"></span>
  </div>
  <label>Exam request notes<textarea id="notes">${esc(existing?.exam_notes || "")}</textarea></label>
  `, async () => {
    // NEW-39: a picked contact whose details were changed asks what the change means; Cancel keeps the form open.
    let contactAction = "";
    const changes = contactChanges();
    if (contact && changes.length) {
      contactAction = await askChoice("Officer contact changed", `<p>You changed ${changes.map((change) => `<b>${esc(change.label)}</b> (${esc(change.from || "blank")} → ${esc(change.to || "blank")})`).join(", ")} for the saved contact <b>${esc(contact.name)}</b>${contact.meta ? " — " + esc(contact.meta) : ""}.</p>
        <p class="help">Update: this contact gets the new details (other cases keep the details they were saved with). New contact: the same name, but a different person.</p>`, [
        { value: "", label: "Cancel" },
        { value: "new", label: "Save as a new contact" },
        { value: "update", label: "Update this officer's contact details", solid: true },
      ]);
      if (!contactAction) return;
    }
    const payload = {
      officer_contact_id: contact ? contact.id : null, contact_action: contactAction, contact_sync: true,
      subfolder: value("caseSubfolder"),
      examiner: value("examiner"), examiner_role: value("role"), status: value("status"), priority: value("priority"),
      case_number: value("caseNumber"), title: "", request_agency: value("agency"), request_city: value("city"), suspect_name: value("suspectName"),
      request_officer_title: value("officerTitle"), request_officer_name: value("officerName"), phone: value("phone"),
      email: value("email"), request_date: value("requestDate"), crime: value("crime"), icac: value("icac"), exam_notes: value("notes"),
      case_template_id: existing ? (existing.case_template_id || null) : (value("caseTemplateId") || null)
    };
    await send(existing ? "/api/cases/" + existing.id : "/api/cases", payload, existing ? "PATCH" : "POST");
    if (existing) state.flash = `#caseRows [data-edit="${existing.id}"], #dashCases [data-open="${existing.id}"]`;  // NEW-37
    closeModal();
    state.boot = await api("/api/bootstrap");
    render();
  });
  bindTypeahead("agency", agencyRows());
  bindTitleCombo("officerTitle", $("modalBody"));
  // NEW-39: the officer name is a type-ahead of saved contacts; picking one fills title/agency/email/phone and binds the
  // contact id. The values as loaded are kept so a change can be detected on save. Typing a different name unbinds it.
  const contacts = state.boot.contacts || [];
  const snapshot = () => ({ title: value("officerTitle").trim(), agency: value("agency").trim(), email: value("email").trim(), phone: value("phone").trim() });
  const bindContact = (row) => row ? { id: row.id, name: (row.name || "").trim(), meta: contactMeta(row), loaded: snapshot() } : null;
  let contact = bindContact(existing?.officer_contact_id ? contacts.find((row) => row.id === existing.officer_contact_id && row.name.trim().toLowerCase() === (existing.request_officer_name || "").trim().toLowerCase()) : null);
  const contactLabels = { title: "Title", agency: "Agency", email: "Email", phone: "Phone" };
  const contactChanges = () => {
    if (!contact) return [];
    const current = snapshot();
    return Object.keys(contactLabels).filter((key) => current[key] !== contact.loaded[key]).map((key) => ({ label: contactLabels[key], from: contact.loaded[key], to: current[key] }));
  };
  const showContact = () => {
    const name = value("officerName").trim();
    if (contact && name.toLowerCase() !== contact.name.toLowerCase()) contact = null;
    const note = field("contactNote");
    note.dataset.contact = contact ? String(contact.id) : "";
    const sameName = contacts.filter((row) => (row.name || "").trim().toLowerCase() === name.toLowerCase()).length;
    note.textContent = contact ? `Saved contact${contact.meta ? ": " + contact.meta : ""}`
      : !name ? ""
      : sameName ? `${sameName} saved contact${sameName === 1 ? "" : "s"} with this name. Pick one from the list, or save to keep this as a new contact.`
      : "New contact. It is saved when you save the case.";
  };
  bindContactTypeahead(field("officerName"), contacts, (row) => {
    field("officerName").value = row.name || "";
    if ((row.title || "").trim()) field("officerTitle").value = row.title;
    field("agency").value = row.agency || "";
    field("email").value = row.email || "";
    field("phone").value = row.phone || "";
    contact = bindContact(row);
    showContact();
  });
  field("officerName").addEventListener("input", showContact);
  showContact();
  // NEW-36: the case folder is <vault>\<subfolder>\<case number>; a new case suggests the subfolder used for the last
  // new case. NEW-38: the case number is never prefilled; the next number from the Settings template (for the request
  // date's year) is only shown as a greyed hint (placeholder) in the empty field.
  const preview = () => {
    const parts = [settings.vault_name || "Vault", ...value("caseSubfolder").split(/[\\/]+/).map((part) => part.trim()).filter(Boolean), value("caseNumber") || "(case number)"];
    field("folderPreview").textContent = "Case folder: " + parts.join("\\");
  };
  const suggest = async () => {
    if (existing || field("caseNumber").dataset.typed) return;
    const iso = isoFromShown(value("requestDate"));
    try {
      const next = await api("/api/next-case?year=" + (iso ? iso.slice(0, 4) : new Date().getFullYear()));
      field("caseNumber").placeholder = "e.g. " + next.case_number;
      field("caseNumber").dataset.hint = next.case_number;
    } catch (error) { /* typed numbers still work */ }
    preview();
  };
  field("caseNumber").addEventListener("input", () => { field("caseNumber").dataset.typed = field("caseNumber").value ? "1" : ""; preview(); });
  // NEW-37: the vault folder is chosen with Browse (native folder picker run by the desk, inside the vault only) and
  // shown read-only; Reset goes back to the default (the suggestion for a new case, the current folder when editing).
  const defaultSubfolder = existing ? (existing.subfolder || "") : (settings.last_case_subfolder || "");
  const showSubfolder = () => {
    const rel = value("caseSubfolder");
    const label = [settings.vault_name || "Vault", ...rel.split("/").filter(Boolean)].join("\\");
    field("caseSubfolderShow").textContent = rel ? label : `${label} (vault root)`;
    field("caseSubfolderShow").title = label;
    field("caseSubfolderReset").disabled = rel === defaultSubfolder;
    field("caseSubfolderReset").title = defaultSubfolder ? `Back to ${[settings.vault_name || "Vault", ...defaultSubfolder.split("/")].join("\\")}` : "Back to the vault root";
    preview();
  };
  field("caseBrowse").onclick = async () => {
    showModalError("");
    field("caseBrowse").disabled = true;
    try {
      const picked = await send("/api/browse-vault", { start: value("caseSubfolder"), case_id: existing?.id || null });
      if (!picked.cancelled) { field("caseSubfolder").value = picked.subfolder || ""; showSubfolder(); }
    } catch (error) {
      showModalError(error.message);
    } finally {
      field("caseBrowse").disabled = false;
    }
  };
  field("caseSubfolderReset").onclick = () => { field("caseSubfolder").value = defaultSubfolder; showModalError(""); showSubfolder(); };
  showSubfolder();
  field("requestDate").addEventListener("change", suggest);
  preview();
  suggest();
  field("role").onchange = () => {
    if (field("role").value === "Investigator") {
      field("agency").value = settings.agency;
      field("officerTitle").value = settings.examiner_title;
      field("officerName").value = settings.examiner_name;
      showContact();
    }
  };
  // NEW-90: choosing a template fills case-level defaults only (not suspect, case number, dates, officer name).
  if (!existing && field("caseFromTemplate")) {
    const applyTemplate = (row) => {
      field("caseTemplateId").value = row ? row.id : "";
      if (!row) return;
      if (row.examiner_role) field("role").value = row.examiner_role;
      if (row.priority) field("priority").value = row.priority;
      field("crime").value = row.crime || "";
      if (row.icac) field("icac").value = row.icac;
      field("agency").value = row.request_agency || "";
      field("city").value = row.request_city || "";
      field("notes").value = row.exam_notes || "";
      if (row.request_officer_title) field("officerTitle").value = row.request_officer_title;
      if (field("role").value === "Investigator") {
        field("agency").value = field("agency").value || settings.agency;
        field("officerTitle").value = field("officerTitle").value || settings.examiner_title;
        field("officerName").value = field("officerName").value || settings.examiner_name;
      }
      showContact();
    };
    field("caseFromTemplate").onchange = () => {
      const row = templates.find((item) => String(item.id) === value("caseFromTemplate"));
      applyTemplate(row || null);
    };
    if (fromTemplate) applyTemplate(fromTemplate);
  }
}

async function renderCase(view, current = () => true) {
  const detail = await api("/api/cases/" + state.caseId);
  if (!current()) return;
  $("kicker").textContent = "Case";
  $("title").textContent = [detail.case.case_number, shortAgency(detail.case), [shortTitle(detail.case.request_officer_title), detail.case.request_officer_name].filter(Boolean).join(" "), detail.case.crime].filter(Boolean).join(" · ");
  // NEW-93: breadcrumbs (the first one is Back), the case header card and tabs with counts; Add evidence is on the Evidence tab
  const c = detail.case;
  const fromDash = state.caseFrom === "dashboard";
  const tabNames = { evidence: "Evidence", legal: "Legal Docs", files: "Files", tasks: "Tasks", custody: "Chain of custody" };
  setCrumbs([{ t: fromDash ? "Dashboard" : "Cases", id: "back" }, { t: c.case_number || "(no case number)" }, { t: tabNames[(state.caseTabs || {})[c.id] || "evidence"] || "Evidence" }]);
  const officer = [c.request_officer_title, c.request_officer_name].filter(Boolean).join(" ");
  const tasks = detail.tasks || [];
  let fileCount = 0;
  try { fileCount = caseFileEntries(detail).length; } catch (error) { fileCount = (detail.files || []).length; }
  const counts = { evidence: detail.evidence.length, legal: (detail.legal || []).length, files: fileCount, tasks: tasks.length, custody: detail.evidence.reduce((sum, item) => sum + (item.custody || []).length, 0) };
  const icac = c.icac === "Yes";
  view.innerHTML = `<section class="casehead ${icac ? "is-icac" : "is-nonicac"}" id="caseHead" aria-label="Case ${esc(c.case_number || "")}">
    <div class="casehead-row1"><span class="case-num" id="caseNum">${esc(c.case_number || "(no case number)")}</span><span class="case-sub">${esc(c.crime || "")}${c.suspect_name ? (c.crime ? " · " : "") + esc(c.suspect_name) : ""}</span>
      <span class="casehead-tags">${pill(c.status, c.status === "Closed" ? "closed" : "open")}${icac ? pill("ICAC", "icac") : pill("Non-ICAC", "nonicac")}${pill((c.priority || "Normal") + " priority", ["High", "Critical"].includes(c.priority) ? "high" : "")}</span></div>
    <div class="facts" id="caseFacts">
      <div><em>Request date</em><span id="factDate">${esc(showDate(c.request_date || "") || "—")}</span></div>
      <div><em>Examiner role</em><span id="factRole">${esc(c.examiner_role || "—")}</span></div>
      <div><em>Requesting agency</em><span id="factAgency" title="${esc(c.request_agency || "")}">${esc(shortAgency(c) || "—")}</span></div>
      <div class="fact-officer"><em>Officer</em><span id="factOfficer">${esc(officer || "—")}</span></div>
    </div></section>
  <div class="toolbar case-actions">
    <span class="center-actions">
      <button class="ghost" id="editCase">View/edit case info</button>
      <button class="ghost" id="custody">Record custody</button>
      ${detail.case.status === "Closed" ? `<span class="case-closed-note" id="closedNote">Closed ${esc(showDate(detail.case.closed_on || ""))}</span>` : `<button class="ghost icon-text" id="closeCase" title="Close this case">${ICON_CLOSE_CASE}<span>Close case</span></button>`}
    </span>
    <span class="push"><button class="solid" id="fillFpr">Fill FPR</button>
    <button class="solid icon-text" id="exportDfr">${downloadLabel("Export DFR")}</button></span>
  </div>
  ${detail.case.folder_missing ? `<p class="custody-missing" id="folderMissing">The case folder (${esc(detail.case.folder || "")}) is not in the vault right now. It is made again when a file is added; files moved outside DFR Manager show as missing.</p>` : ""}
  <div class="toolbar case-tabs" role="tablist">${Object.entries(tabNames).map(([key, name]) => `<button class="tab" data-tab="${key}" role="tab">${name}<span class="tc" data-count="${key}">${counts[key]}</span></button>`).join("")}</div>
  <div id="casePane"></div>`;
  if (fromDash) { $("back").title = "Back to the Dashboard"; $("back").setAttribute("aria-label", "Back to the Dashboard"); }
  else { $("back").title = "Back to the cases"; $("back").setAttribute("aria-label", "Back to the cases"); }
  $("back").onclick = () => setView(state.caseFrom === "dashboard" ? "dashboard" : "cases");  // NEW-48
  if ($("closeCase")) $("closeCase").onclick = () => closeCase(detail.case, detail.tasks);
  $("editCase").onclick = () => caseForm(detail.case);
  state.addEvidence = () => evidenceForm(detail.case);  // NEW-93: Ctrl+Shift+N works on every tab of the case
  $("custody").onclick = () => custodyForm(detail.evidence);
  $("fillFpr").onclick = () => fprForm(detail.evidence);
  $("exportDfr").onclick = () => exportWorkbook("/api/export/dfr", scopedIds(detail.evidence));
  const paint = (tab) => {
    state.caseTab = tab;
    state.caseTabs = { ...(state.caseTabs || {}), [detail.case.id]: tab };
    view.querySelectorAll("[data-tab]").forEach((button) => { button.classList.toggle("active", button.dataset.tab === tab); button.setAttribute("aria-selected", String(button.dataset.tab === tab)); });
    const last = $("crumbs").querySelector("b"); if (last) last.textContent = tabNames[tab] || "";
    if (tab !== "evidence" && itemPanelOpen()) closeItemPanel(false);
    if (tab === "tasks") {
      const tasks = detail.tasks || [];
      $("casePane").innerHTML = `<div class="toolbar"><input id="taskTitle" placeholder="Task"><button class="solid" id="addTask">Add task</button></div>
        <table>${tasks.map((task) => `<tr class="${task.done ? "done-task" : ""}"><td><label class="check-line"><input type="checkbox" data-task-done="${task.id}" ${task.done ? "checked" : ""}> ${esc(task.title)}</label></td>
        <td><button class="ghost" data-task-edit="${task.id}">Edit</button><button class="ghost" data-task-remove="${task.id}">Remove</button></td></tr>${submissionField(task)}`).join("") || "<tr><td>No tasks yet.</td></tr>"}</table>`;
      $("addTask").onclick = async () => {
        if (!formValue("taskTitle")) return;
        await send("/api/tasks", { case_id: detail.case.id, title: formValue("taskTitle") });
        render();
      };
      $("casePane").querySelectorAll("[data-task-done]").forEach((box) => box.onchange = async () => {
        const task = tasks.find((item) => item.id === Number(box.dataset.taskDone));
        await send("/api/tasks/" + task.id, { title: task.title, done: box.checked }, "PATCH");
        if (box.checked && task.auto_key === "cvip") state.focusSubmission = task.id;
        render();
      });
      // NEW-29: Submission ID of the CVIP task, saved when it changes (blur or Enter); unchecking keeps it.
      $("casePane").querySelectorAll("[data-task-submission]").forEach((input) => {
        const save = async () => {
          if (input.value.trim() === input.dataset.saved) return;
          const saved = await send("/api/tasks/" + input.dataset.taskSubmission, { submission_id: input.value }, "PATCH");
          input.value = input.dataset.saved = saved.submission_id || "";
        };
        input.onchange = save;
        input.onkeydown = (event) => { if (event.key === "Enter") { event.preventDefault(); save(); } };
        if (state.focusSubmission === Number(input.dataset.taskSubmission)) { state.focusSubmission = null; input.focus(); }
      });
      $("casePane").querySelectorAll("[data-task-edit]").forEach((button) => button.onclick = async () => {
        const task = tasks.find((item) => item.id === Number(button.dataset.taskEdit));
        const title = prompt("Task", task.title);
        if (!title) return;
        await send("/api/tasks/" + task.id, { title, done: task.done }, "PATCH");
        render();
      });
      $("casePane").querySelectorAll("[data-task-remove]").forEach((button) => button.onclick = async () => {
        if (!confirm("Remove this task?")) return;
        await api("/api/tasks/" + button.dataset.taskRemove, { method: "DELETE" });
        render();
      });
      return;
    }
    if (tab === "custody") return paintCustody(detail);
    if (tab === "files") return paintFiles(detail);
    if (tab === "legal") return paintLegal(detail);
    const sort = state.caseEvidenceSort || (state.caseEvidenceSort = { key: "dfr", dir: 1 });
    $("casePane").innerHTML = `<div class="evbar"><span class="evlabel">Evidence items <span class="tc">${detail.evidence.length}</span></span>
      <button type="button" class="addbtn" id="addEvidence" title="Add evidence (Ctrl+Shift+N)"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>Add evidence</button></div>
      <div class="dfr-scroll gridwrap"><table class="evidence-table data-grid">${evidenceHead(["dfr", "owner", "model", "type", "volume", "status"], sort)}
      <tbody>${sortEvidence(detail.evidence, sort).map((item) => evidenceRow(item, false, true)).join("")}</tbody></table></div>`;
    $("addEvidence").onclick = () => evidenceForm(detail.case);
    bindEvidence(detail);
    bindEvidenceSort($("casePane"), sort, () => paint("evidence"));
    if (state.expandedId) showItem(detail.evidence.find((item) => item.id === state.expandedId));
  };
  view.querySelectorAll("[data-tab]").forEach((button) => button.onclick = () => {
    rememberScreen();  // NEW-37: each case tab keeps its own place
    paint(button.dataset.tab);
    state.renderedKey = screenKey();
    persistViewMemory();
    restoreScreen(state.renderedKey);
  });
  paint((state.caseTabs || {})[detail.case.id] || "evidence");
  if (state.jump && state.jump.caseId === detail.case.id) {
    const jump = state.jump;
    state.jump = null;
    applyCaseJump(jump, detail);
  }
}

async function uploadFile(caseId, file) {
  // NEW-36: streamed (the File is the request body), so a large evidence file is never read into memory.
  return upload("/api/files", file, { "X-Case-Id": String(caseId) });
}

function sizeText(bytes) {
  const n = Number(bytes) || 0;
  if (n >= 1024 ** 3) return (n / 1024 ** 3).toFixed(2) + " GB";
  if (n >= 1024 ** 2) return (n / 1024 ** 2).toFixed(1) + " MB";
  if (n >= 1024) return Math.round(n / 1024) + " KB";
  return n + " B";
}

// NEW-46: picture thumbnails. The desk makes a small JPEG (256 px) on first view and caches it in the app data folder;
// <img loading="lazy"> only asks for the ones scrolled into view, so a case with hundreds of photos stays quick.
// A picture the desk cannot read (HEIC without a codec, a damaged file) falls back to a file-type icon.
const IMAGE_EXTS = ["jpg", "jpeg", "png", "gif", "bmp", "webp", "heic", "heif", "tif", "tiff"];
const INLINE_EXTS = ["jpg", "jpeg", "png", "gif", "bmp", "webp"];
function fileExt(name) { const match = String(name || "").match(/\.([^.\\/]+)$/); return match ? match[1].toLowerCase() : ""; }
function isImageFile(name) { return IMAGE_EXTS.includes(fileExt(name)); }
function fileTypeIcon(name) {
  const ext = fileExt(name);
  const label = esc((ext || "file").slice(0, 5).toUpperCase());
  return `<span class="type-icon" data-ext="${esc(ext)}" aria-hidden="true"><svg viewBox="0 0 48 56" width="48" height="56" focusable="false"><path d="M6 2h26l12 12v38a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2z" class="type-sheet" stroke="currentColor" stroke-width="2"/><path d="M32 2v12h12" fill="none" stroke="currentColor" stroke-width="2"/></svg><b>${label}</b></span>`;
}
function thumbImg(file) {
  if (file.missing || !isImageFile(file.filename)) return fileTypeIcon(file.filename);
  return `<img class="thumb-img" draggable="false" loading="lazy" decoding="async" src="/api/files/${file.id}/thumb?s=${encodeURIComponent(file.size || 0)}" alt="${esc(file.filename)}" data-ext="${esc(fileExt(file.filename))}">`;
}
document.addEventListener("error", (event) => {
  const img = event.target;
  if (!(img instanceof HTMLImageElement) || !img.classList.contains("thumb-img")) return;
  const holder = document.createElement("span");
  holder.className = "thumb-fallback";
  holder.innerHTML = fileTypeIcon(img.alt);
  img.replaceWith(holder.firstElementChild);
}, true);
function fileDownloadHref(file) {
  return file.download || `/api/files/${file.id}/download`;
}
function fileActionButtons(file, opts = {}) {
  // NEW-86: rename/remove stay on Add-file (files table kind "file") entries on the Files tab; photos, reports,
  // custody PDFs and legal docs are managed from their own place so a record cannot lose its file by accident.
  const canEdit = opts.canEdit !== undefined ? opts.canEdit : true;
  const href = fileDownloadHref(file);
  return `${file.missing ? "" : `<a class="icon-btn icon-download" href="${esc(href)}" title="Download" aria-label="Download ${esc(file.filename)}" data-download-file="${esc(String(file.id))}">${ICON_DOWNLOAD}</a>`}${canEdit ? `<button class="icon-btn icon-edit" data-rename-file="${file.id}" title="Rename file" aria-label="Rename ${esc(file.filename)}">${ICON_EDIT}</button>` : ""}<button class="icon-btn icon-folder" data-open-file="${esc(file.path || "")}" title="Show in Explorer" aria-label="Show ${esc(file.filename)} in Explorer">${ICON_FOLDER}</button>${canEdit ? `<button class="icon-btn icon-remove" data-remove-file="${file.id}" title="Remove file" aria-label="Remove ${esc(file.filename)}">${ICON_REMOVE}</button>` : ""}`;
}
function thumbTile(file, index, opts = {}) {
  const image = isImageFile(file.filename) && !file.missing && file.origin !== "legal" && Number.isInteger(file.id);
  const source = file.source ? `<span class="file-source">${esc(file.source)}</span>` : "";
  return `<figure class="thumb-tile${file.missing ? " file-missing" : ""}" data-file-tile="${esc(String(file.id))}">
    <button type="button" class="thumb-open" ${image ? `data-view-index="${index}"` : `data-open-other="${esc(String(file.id))}"`} title="${esc(image ? "Open " + file.filename : file.filename)}" aria-label="${esc((image ? "Open " : "") + file.filename)}">${image ? thumbImg(file) : fileTypeIcon(file.filename)}</button>
    <figcaption${tip(file.filename)}>${esc(file.filename)}${file.missing ? ' <span class="missing-tag">missing</span>' : ""}</figcaption>${source}
    <div class="thumb-actions">${fileActionButtons(file, opts)}</div></figure>`;
}
// Download / rename / Show in Explorer / remove, the same everywhere a case file is listed (Files tab and item photos).
function bindFileActions(root, files) {
  root.querySelectorAll("[data-download-file]").forEach((link) => link.onclick = (event) => {
    const file = files.find((row) => String(row.id) === String(link.dataset.downloadFile));
    if (file?.missing) { event.preventDefault(); alert(`${file.filename} is no longer in the case folder (moved or deleted outside DFR Manager).`); }
  });
  root.querySelectorAll("[data-open-file]").forEach((button) => button.onclick = async () => {
    try { await send("/api/open-path", { path: button.dataset.openFile }); }
    catch (error) { alert(error.message); }
  });
  root.querySelectorAll("[data-remove-file]").forEach((button) => button.onclick = async () => {
    if (!confirm("Remove this file?")) return;
    await api("/api/files/" + button.dataset.removeFile, { method: "DELETE" });
    render();
    filesChanged();
  });
  root.querySelectorAll("[data-rename-file]").forEach((button) => button.onclick = () => renameFileForm(files.find((row) => row.id === Number(button.dataset.renameFile))));
  root.querySelectorAll("[data-open-other]").forEach((button) => button.onclick = () => {
    const file = files.find((row) => String(row.id) === String(button.dataset.openOther));
    if (file && !file.missing) location.href = fileDownloadHref(file);
  });
  const pictures = files.filter((file) => isImageFile(file.filename) && !file.missing);
  root.querySelectorAll("[data-view-index]").forEach((button) => button.onclick = () => openLightbox(pictures, Number(button.dataset.viewIndex)));
}
function renameFileForm(file) {
  if (!file) return;
  const ext = fileExt(file.filename);
  const stem = ext ? file.filename.slice(0, -(ext.length + 1)) : file.filename;
  openModal("Rename file", `<label>File name<span class="rename-line"><input id="renameFile" maxlength="140" value="${esc(stem)}">${ext ? `<span class="help">.${esc(ext)}</span>` : ""}</span></label>
    <p class="help">The file is renamed in its folder; the extension stays.</p>`, async () => {
    const name = formValue("renameFile").trim();
    if (!name) throw new Error("Enter a file name.");
    await send("/api/files/" + file.id, { filename: ext ? `${name}.${ext}` : name }, "PATCH");
    closeModal();
    render();
    filesChanged();
  });
  setTimeout(() => $("renameFile")?.select(), 0);
}
let lightboxReturn = null;
function openLightbox(pictures, index) {
  if (!pictures.length) return;
  closeLightbox();
  lightboxReturn = document.activeElement;  // NEW-60: focus goes back (e.g. to the Photos gallery) when it closes
  const box = document.createElement("div");
  box.id = "lightbox";
  box.className = "lightbox";
  box.setAttribute("role", "dialog");
  box.setAttribute("aria-modal", "true");
  box.tabIndex = -1;
  document.body.appendChild(box);
  let at = Math.max(0, Math.min(index, pictures.length - 1));
  const paint = () => {
    const file = pictures[at];
    const inline = INLINE_EXTS.includes(fileExt(file.filename));
    box.setAttribute("aria-label", file.filename);
    box.innerHTML = `<div class="lightbox-bar"><span class="lightbox-name"${tip(file.filename)}>${esc(file.filename)}</span><span class="help">${at + 1} of ${pictures.length}</span>
        <span class="push"><a class="ghost" href="/api/files/${file.id}/download">${ICON_DOWNLOAD} Download</a><button class="ghost" id="lightboxFolder">Show in Explorer</button><button class="ghost" id="lightboxClose" aria-label="Close">${ICON_REMOVE}</button></span></div>
      <div class="lightbox-stage">${pictures.length > 1 ? '<button class="lightbox-nav prev" id="lightboxPrev" aria-label="Previous picture">&lsaquo;</button>' : ""}
        ${inline ? `<img id="lightboxImg" src="/api/files/${file.id}/view" alt="${esc(file.filename)}">` : `<div class="lightbox-noview"><img class="thumb-img" src="/api/files/${file.id}/thumb" alt="${esc(file.filename)}"><p class="help">A .${esc(fileExt(file.filename))} picture cannot be shown full size in the page. Use Download or Show in Explorer to open it in Windows.</p></div>`}
        ${pictures.length > 1 ? '<button class="lightbox-nav next" id="lightboxNext" aria-label="Next picture">&rsaquo;</button>' : ""}</div>`;
    $("lightboxClose").onclick = closeLightbox;
    $("lightboxFolder").onclick = async () => { try { await send("/api/open-path", { path: file.path }); } catch (error) { alert(error.message); } };
    if ($("lightboxPrev")) $("lightboxPrev").onclick = () => { at = (at - 1 + pictures.length) % pictures.length; paint(); };
    if ($("lightboxNext")) $("lightboxNext").onclick = () => { at = (at + 1) % pictures.length; paint(); };
  };
  box.onclick = (event) => { if (event.target === box || event.target.classList.contains("lightbox-stage")) closeLightbox(); };
  box.onkeydown = (event) => {
    if (event.key === "Escape") { event.preventDefault(); closeLightbox(); }
    else if (event.key === "ArrowLeft" && pictures.length > 1) { at = (at - 1 + pictures.length) % pictures.length; paint(); }
    else if (event.key === "ArrowRight" && pictures.length > 1) { at = (at + 1) % pictures.length; paint(); }
  };
  paint();
  box.focus();
}
function closeLightbox() {
  const box = document.getElementById("lightbox");
  if (!box) return;
  box.remove();
  if (lightboxReturn && lightboxReturn.isConnected) lightboxReturn.focus();
  lightboxReturn = null;
}
// NEW-60: the Photos gallery repaints itself after a photo is renamed or removed from it
let galleryRefresh = null;
function filesChanged() { if (galleryRefresh) galleryRefresh(); }

// NEW-62: 'Open folder' buttons. Only ids go to the desk; it works out the folder (case, item, or where reports are
// written) and opens it in Windows Explorer.
async function openFolder(route) {
  try { return await send(route, {}); } catch (error) { alert(error.message); return null; }
}
function reportsWhere() {
  const current = state.boot.settings || {};
  return current.report_location === "custom" && current.report_folder ? current.report_folder : "the item's Reports folder in the vault";
}

// NEW-86: the Files tab lists every file on the case (Add-file uploads, legal docs, item photos, written reports,
// and chain-of-custody PDFs saved to the case folder), tagged by source. Legal docs stay in legal_docs (not copied
// into the files table). Rename/remove on this tab apply only to Add-file uploads.
const FILE_GROUP_ORDER = ["Case files", "Legal documents", "Item photos", "Reports", "Chain of custody"];
function caseFileEntries(detail) {
  const items = Object.fromEntries((detail.evidence || []).map((row) => [row.id, row]));
  const files = (detail.files || []).map((file) => {
    const kind = file.kind || "file";
    let source = "Case file", group = "Case files";
    if (kind === "photo") {
      const ev = items[file.evidence_id];
      source = ev?.evidence_number ? `Item photo ${ev.evidence_number}` : "Item photo";
      group = "Item photos";
    } else if (kind === "report") {
      source = "Report";
      group = "Reports";
    } else if (kind === "custody") {
      source = "Chain of custody";
      group = "Chain of custody";
    }
    return { ...file, origin: kind === "file" ? "file" : kind, source, group, canEdit: kind === "file", download: `/api/files/${file.id}/download` };
  });
  const legal = (detail.legal || []).filter((row) => row.filename || row.path).map((row) => ({
    id: "legal-" + row.id,
    legal_id: row.id,
    filename: row.filename || String(row.path || "").split(/[\\/]/).pop() || "file",
    path: row.path || "",
    size: row.size || 0,
    missing: !!row.missing,
    origin: "legal",
    source: row.record_type || "Legal document",
    group: "Legal documents",
    canEdit: false,
    download: `/api/legal/${row.id}/download`,
  }));
  return [...files, ...legal];
}
function groupedFileEntries(entries) {
  const groups = new Map();
  for (const row of entries) {
    const name = row.group || "Case files";
    if (!groups.has(name)) groups.set(name, []);
    groups.get(name).push(row);
  }
  return FILE_GROUP_ORDER.filter((name) => groups.has(name)).concat([...groups.keys()].filter((name) => !FILE_GROUP_ORDER.includes(name))).map((name) => [name, groups.get(name)]);
}

// NEW-36: Files tab. ADD FILE opens the native picker (several files at once); files can also be dropped on the tab.
function paintFiles(detail) {
  const files = caseFileEntries(detail);
  const mode = state.filesView === "thumbs" ? "thumbs" : "list";  // NEW-46: List / Thumbnails, remembered like the other list settings
  const pictures = files.filter((file) => isImageFile(file.filename) && !file.missing && file.origin !== "legal" && Number.isInteger(file.id));
  const fileRow = (file) => `<tr class="${file.missing ? "file-missing" : ""}" data-file-source="${esc(file.source)}"><td class="file-name"${tip(file.filename)}>${esc(file.filename)}${file.missing ? ' <span class="missing-tag">missing</span>' : ""}</td><td class="source-col">${esc(file.source)}</td><td class="size-col">${esc(sizeText(file.size))}</td>
      <td class="row-actions-cell">${fileActionButtons(file, { canEdit: !!file.canEdit })}</td></tr>`;
  const grouped = groupedFileEntries(files);
  const listBody = files.length
    ? grouped.map(([name, rows]) => `<tr class="file-group"><th colspan="4">${esc(name)}</th></tr>${rows.map(fileRow).join("")}`).join("")
    : '<tr><td colspan="4" class="help">No files yet. Use Add file or drop files above. Search warrants, item photos and written reports also appear here.</td></tr>';
  const listView = `<table class="files-table"><thead><tr><th>File</th><th class="source-col">Source</th><th class="size-col">Size</th><th class="actions-col"><span class="sr-only">Actions</span></th></tr></thead><tbody>${listBody}</tbody></table>`;
  const thumbView = files.length ? `<div id="fileThumbs">${grouped.map(([name, rows]) => `<section class="file-group-block"><h4 class="file-group-title">${esc(name)}</h4><div class="thumb-grid">${rows.map((file) => thumbTile(file, pictures.indexOf(file), { canEdit: !!file.canEdit })).join("")}</div></section>`).join("")}</div>` : '<p class="help">No files yet. Use Add file or drop files above. Search warrants, item photos and written reports also appear here.</p>';
  $("casePane").innerHTML = `<div class="toolbar files-tools"><button class="solid icon-text" id="addFiles">${ICON_UPLOAD}<span>Add file</span></button>
      <input id="caseFile" type="file" multiple class="hidden" aria-hidden="true" tabindex="-1">
      <button class="ghost icon-text" id="openCaseFolder" type="button" title="Open the case folder in Windows Explorer (search warrants, photos, reports and other files are in it)">${ICON_FOLDER}<span>Open case folder</span></button><span class="help" id="fileProgress"></span>
      <span class="push view-toggle" role="group" aria-label="Files view"><button type="button" class="tab${mode === "list" ? " active" : ""}" data-files-view="list" aria-pressed="${mode === "list"}">List</button><button type="button" class="tab${mode === "thumbs" ? " active" : ""}" data-files-view="thumbs" aria-pressed="${mode === "thumbs"}">Thumbnails</button></span></div>
    <div class="drop-zone" id="dropZone" tabindex="0" aria-label="Drop files here to add them to the case">Drop files here to add them to the case folder</div>
    ${mode === "thumbs" ? thumbView : listView}`;
  $("casePane").querySelectorAll("[data-files-view]").forEach((button) => button.onclick = () => {
    if (state.filesView === button.dataset.filesView) return;
    state.filesView = button.dataset.filesView;
    persistViewMemory();
    paintFiles(detail);
  });
  const send_all = async (list) => {
    const chosen = [...(list || [])].filter((file) => file && file.size !== undefined);
    if (!chosen.length) return;
    const failed = [];
    for (const [index, file] of chosen.entries()) {
      $("fileProgress").textContent = `Adding ${index + 1} of ${chosen.length}: ${file.name}`;
      try { await uploadFile(detail.case.id, file); }
      catch (error) { failed.push(`${file.name}: ${error.message}`); }
    }
    if (failed.length) alert("Some files were not added:\n" + failed.join("\n"));
    render();
  };
  $("addFiles").onclick = () => $("caseFile").click();
  $("openCaseFolder").onclick = () => openFolder(`/api/cases/${detail.case.id}/open-folder`);
  $("caseFile").onchange = () => send_all($("caseFile").files);
  const zone = $("dropZone");
  ["dragenter", "dragover"].forEach((name) => zone.addEventListener(name, (event) => { event.preventDefault(); zone.classList.add("drag-over"); }));
  ["dragleave", "dragend"].forEach((name) => zone.addEventListener(name, () => zone.classList.remove("drag-over")));
  zone.addEventListener("drop", (event) => { event.preventDefault(); zone.classList.remove("drag-over"); send_all(droppedFiles(event)); });
  zone.onclick = () => $("caseFile").click();
  zone.onkeydown = (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); $("caseFile").click(); } };
  bindFileActions($("casePane"), files);
}

// ---------------- NEW-97: linked search warrant sets ----------------
// A set ties one Search Warrant Affidavit, one Search Warrant and one Verified Inventory together. The list shows a set
// as a group (a header row naming the set's folder and offering the missing members, then its records indented); a
// standalone affidavit gets the same header offering its warrant and inventory. Files of a set share one folder under
// Documents\Search Warrants; a standalone record keeps its own folder.
const AFFIDAVIT = "Search Warrant Affidavit";
const SET_TYPES = [AFFIDAVIT, "Search Warrant", "Verified Inventory"];
const SET_LABEL = { [AFFIDAVIT]: "affidavit", "Search Warrant": "warrant", "Verified Inventory": "inventory" };
const ICON_LINK = `<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" focusable="false"><path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>`;
const ICON_UNLINK = `<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" focusable="false"><path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1M4 4l16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>`;

function legalGroups(records) {
  const groups = [], bySet = {};
  records.forEach((row) => {
    if (row.set_id) {
      if (!bySet[row.set_id]) { bySet[row.set_id] = { kind: "set", key: "s" + row.set_id, rows: [] }; groups.push(bySet[row.set_id]); }
      bySet[row.set_id].rows.push(row);
    } else if (row.record_type === AFFIDAVIT) {
      groups.push({ kind: "pending", key: "a" + row.id, rows: [row] });
    } else {
      groups.push({ kind: "single", key: "r" + row.id, rows: [row] });
    }
  });
  // NEW-102 (1.0.23): members in a fixed order (Affidavit, Search Warrant, Verified Inventory); groups (sets and
  // standalone records) by date, oldest first: a set's date is its earliest dated member; undated groups go last
  // (in the order they were added).
  groups.forEach((group) => group.kind === "set" && group.rows.sort((a, b) => SET_TYPES.indexOf(a.record_type) - SET_TYPES.indexOf(b.record_type)));
  const dateKey = (row) => { const d = String(row.record_date || ""); const m = d.match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})$/); return m ? `${m[3]}-${m[1].padStart(2, "0")}-${m[2].padStart(2, "0")}` : d; };
  const groupKey = (group) => group.rows.map(dateKey).filter(Boolean).sort()[0] || "9999";
  const firstId = (group) => Math.min(...group.rows.map((row) => row.id));
  groups.sort((a, b) => groupKey(a) < groupKey(b) ? -1 : groupKey(a) > groupKey(b) ? 1 : firstId(a) - firstId(b));
  return groups;
}

// NEW-102: collapse state of each set header, kept for the session (sessionStorage); expanded by default.
function legalCollapsed() {
  if (!state.legalCollapsed) {
    try { state.legalCollapsed = new Set(JSON.parse(sessionStorage.getItem("dfrLegalCollapsed") || "[]")); } catch (_) { state.legalCollapsed = new Set(); }
  }
  return state.legalCollapsed;
}
function setLegalCollapsed(key, collapsed) {
  const keys = legalCollapsed();
  if (collapsed) keys.add(key); else keys.delete(key);
  try { sessionStorage.setItem("dfrLegalCollapsed", JSON.stringify([...keys])); } catch (_) { /* private mode: memory only */ }
}

function legalGroupHead(group) {
  if (group.kind === "single") return "";
  const have = group.rows.map((row) => row.record_type);
  const anchor = group.rows[0];
  const missing = SET_TYPES.filter((kind) => !have.includes(kind));
  const collapsed = legalCollapsed().has(group.key);
  const adds = missing.map((kind) => `<button type="button" class="ghost btn-sm" data-legal-add-member="${anchor.id}" data-kind="${esc(kind)}">Add ${SET_LABEL[kind]}</button>`).join("");
  const name = group.kind === "set" ? (anchor.set_folder || "Search warrant set") : anchor.record_name || AFFIDAVIT;
  const count = `<span class="set-count" title="${group.rows.length} of 3 linked documents">${group.rows.length} of 3 docs</span>`;
  const caret = `<button type="button" class="set-caret" data-legal-caret="${group.key}" aria-expanded="${collapsed ? "false" : "true"}" title="${collapsed ? "Expand" : "Collapse"} this set" aria-label="${collapsed ? "Expand" : "Collapse"} ${esc(name)}"><svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" focusable="false"><path d="M9 6l6 6-6 6" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg></button>`;
  const label = group.kind === "set"
    ? `${caret}<span class="set-tag">${ICON_LINK}<span class="set-name"${tip("Folder: Documents\\Search Warrants\\" + (anchor.set_folder || ""))}>${esc(name)}</span></span>${count}<button type="button" class="ghost btn-sm" data-legal-set-rename="${anchor.set_id}" title="Rename the set's folder">Rename set</button>`
    : `${caret}<span class="set-tag">${ICON_LINK}<span class="set-name">${esc(name)}</span></span>${count}<span class="set-folder">related documents not added yet</span>`;
  return `<tr class="legal-set-head${collapsed ? " collapsed" : ""}" data-legal-set="${group.key}"><td colspan="4"><div class="set-head-line">${label}${missing.length ? `<span class="set-missing">${missing.length && group.kind === "set" ? "Missing:" : ""}</span>${adds}` : '<span class="set-complete">complete</span>'}</div></td></tr>`;
}

// One related document: name, date and an optional file (a box to drop it on, or Browse). Used by the follow-up and by Add later.
function setSlot(kind, key) {
  return `<fieldset class="set-slot" data-slot="${key}"><legend>${esc(kind)}</legend>
    <div class="grid-2"><label>Record name<input id="${key}Name" placeholder="${esc(kind)}" maxlength="150"></label>
    <label>Date<input id="${key}Date" placeholder="M/D/YYYY" autocomplete="off"></label></div>
    <div class="drop-zone set-drop" id="${key}Drop" tabindex="0" role="button" aria-label="Drop the ${esc(kind)} file here or press Enter to choose it">Drop the file here or <u>choose it</u> <span class="help" id="${key}Chosen">(optional)</span></div>
    <input type="file" id="${key}File" class="hidden" aria-hidden="true" tabindex="-1"></fieldset>`;
}

function bindSetSlot(key) {
  const zone = $(key + "Drop"), input = $(key + "File");
  const show = () => { $(key + "Chosen").textContent = zone.file ? "· " + zone.file.name : "(optional)"; };
  zone.onclick = () => input.click();
  zone.onkeydown = (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); input.click(); } };
  input.onchange = () => { zone.file = input.files[0] || null; show(); };
  ["dragenter", "dragover"].forEach((name) => zone.addEventListener(name, (event) => { event.preventDefault(); zone.classList.add("drag-over"); }));
  ["dragleave", "dragend"].forEach((name) => zone.addEventListener(name, () => zone.classList.remove("drag-over")));
  zone.addEventListener("drop", (event) => {
    event.preventDefault(); zone.classList.remove("drag-over");
    const files = droppedFiles(event);
    if (files.length > 1) { alert("Each record can only have one file. Drop a single file."); return; }
    if (files.length) { zone.file = files[0]; show(); }
  });
}

async function saveSetSlot(anchor, kind, key, caseId) {
  const name = formValue(key + "Name").trim(), date = formValue(key + "Date"), file = $(key + "Drop").file || null;
  if (!name && !date && !file) return null;
  const row = await send("/api/legal", { case_id: caseId, record_type: kind, record_name: name, record_date: date, link_to: anchor.id });
  if (file) await upload(`/api/legal/${row.id}/file`, file);
  return row;
}

function movesNote(anchor, records) {
  const set = anchor.set_id ? records.filter((item) => item.set_id === anchor.set_id) : [anchor];
  return !anchor.set_id && anchor.filename ? ` ${anchor.record_name}'s file moves with them into the set's folder under Documents\\Search Warrants.` : (set.length ? "" : "");
}

// Right after an affidavit is added (record or first file, by upload or drop): offer the warrant and inventory now.
function offerSetMembers(affidavit, records) {
  const later = $("modalCancel").onclick;
  openModal("Add the related search warrant and verified inventory?", `<p class="help">Link them to the affidavit <b>${esc(affidavit.record_name)}</b> now: fill in either or both (a file is optional), or choose Do it later. A set can be completed later from its row, and a search warrant can still be added on its own.${movesNote(affidavit, records)}</p>
    ${setSlot("Search Warrant", "setSw")}${setSlot("Verified Inventory", "setInv")}`, async () => {
      const caseId = affidavit.case_id;
      const made = [await saveSetSlot(affidavit, "Search Warrant", "setSw", caseId), await saveSetSlot(affidavit, "Verified Inventory", "setInv", caseId)];
      $("modalCancel").onclick = later;
      closeModal(); render();
      return made;
    });
  $("modalSave").textContent = "Add to set";
  $("modalCancel").textContent = "Do it later";
  bindSetSlot("setSw"); bindSetSlot("setInv");
  openModal.snap = formSnapshot($("modalBody"));
  $("modalCancel").onclick = () => { closeModal(); $("modalCancel").onclick = later; render(); };
}

function addSetMember(anchor, kind, records) {
  openModal(`Add the ${SET_LABEL[kind]} to the set`, `<p class="help">It is linked with <b>${esc(anchor.record_name)}</b>.${movesNote(anchor, records)}</p>${setSlot(kind, "setOne")}`, async () => {
    const name = formValue("setOneName").trim(), date = formValue("setOneDate");
    if (!name && !date && !$("setOneDrop").file) $("setOneName").value = kind;  // an empty slot still adds the record
    await saveSetSlot(anchor, kind, "setOne", anchor.case_id);
    closeModal(); render();
  });
  $("modalSave").textContent = `Add ${SET_LABEL[kind]}`;
  bindSetSlot("setOne");
}

// Link a standalone affidavit / warrant / inventory with another record: a standalone one (a new set) or a set missing its type.
function linkLegalDialog(row, records) {
  const fits = (other) => other.id !== row.id && SET_TYPES.includes(other.record_type) && (
    other.set_id ? !records.some((item) => item.set_id === other.set_id && item.record_type === row.record_type)
      : other.record_type !== row.record_type);
  const seen = new Set();
  const choices = records.filter(fits).filter((other) => { const key = other.set_id ? "s" + other.set_id : "r" + other.id; if (seen.has(key)) return false; seen.add(key); return true; });
  if (!choices.length) { alert("There is no record to link it with: add a search warrant affidavit, search warrant or verified inventory first, or a set that is missing this type."); return; }
  openModal(`Link "${row.record_name}" into a search warrant set`, `<label>Link with<select id="legalLinkWith">${choices.map((other) => `<option value="${other.id}">${esc(other.set_id ? `Set: ${other.set_folder}` : `${other.record_type}: ${other.record_name}`)}</option>`).join("")}</select></label>
    <p class="help">The files of a set are kept together in one folder under Documents\\Search Warrants, so the linked records' files move there (nothing is deleted; Unlink moves them back).</p>`, async () => {
      const other = records.find((item) => item.id === Number($("legalLinkWith").value));
      const moving = [row, ...(other.set_id ? [] : [other])].filter((item) => item.filename).map((item) => item.filename);
      if (moving.length && !confirm(`Move ${moving.join(" and ")} into the set's folder under Documents\\Search Warrants and update the records?`)) return;
      await send(`/api/legal/${row.id}/link`, { with: other.id });
      closeModal(); render();
    });
  $("modalSave").textContent = "Link";
}

// NEW-36: Legal Docs tab. Each record has a type and a name; its file goes to the type's subfolder of the case folder.
// NEW-84: the record itself is a drop target; a dropped file uses the same /api/legal/<id>/file attach/replace path as the upload button (one file per record).
function paintLegal(detail) {
  const records = detail.legal || [];
  const types = Object.keys(state.boot.legal_types || {});
  $("casePane").innerHTML = `<div class="toolbar legal-tools">
      <label class="inline-label">Record type<select id="legalType">${options(types, types[0])}</select></label>
      <label class="inline-label legal-date">Date<input id="legalDate" placeholder="M/D/YYYY" autocomplete="off"></label>
      <label class="inline-label legal-name">Record name<input id="legalName" placeholder="Name (optional)"></label>
      <button class="solid" id="addLegal">Add record</button>
      <input id="legalFile" type="file" class="hidden" aria-hidden="true" tabindex="-1"></div>
    <table class="legal-table"><thead><tr><th class="legal-type-col">Record Type</th><th class="legal-date-col">Date</th><th>Record Name</th><th class="legal-actions-col"><span class="sr-only">Actions</span></th></tr></thead><tbody>${legalGroups(records).map((group) => legalGroupHead(group) + group.rows.map((row) => `<tr data-legal="${row.id}"${group.kind !== "single" ? ` class="legal-set-member${row === group.rows[group.rows.length - 1] ? " legal-set-last" : ""}" data-legal-set-of="${group.key}"${legalCollapsed().has(group.key) ? " hidden" : ""}` : ""}>
      <td${tip(row.record_type)}>${group.kind !== "single" ? '<span class="tree-elbow" aria-hidden="true"></span>' : ""}${esc(row.record_type)}</td>
      <td class="legal-date-cell"${row.record_date ? "" : ' title="No date entered (counts as undated in Stats)"'}>${row.record_date ? esc(showDate(row.record_date)) : '<span class="help">undated</span>'}</td>
      <td class="legal-name-cell"${tip(row.filename ? `${row.record_name} (${row.filename})` : row.record_name)}>${esc(row.record_name)}${row.filename ? ` <span class="help">· ${esc(row.filename)}</span>` : ' <span class="help legal-drop-hint">· no file yet — drop a file here or use the upload button</span>'}${row.missing ? ' <span class="missing-tag">missing</span>' : ""}</td>
      <td class="row-actions-cell"><button class="icon-btn icon-upload" data-legal-upload="${row.id}" title="${row.filename ? "Replace the file" : "Upload a file"}" aria-label="Upload a file for ${esc(row.record_name)}">${ICON_UPLOAD}</button>${row.filename ? `<a class="icon-btn icon-download" href="/api/legal/${row.id}/download" title="Download" aria-label="Download ${esc(row.filename)}">${ICON_DOWNLOAD}</a>` : ""}<button class="icon-btn icon-edit" data-legal-rename="${row.id}" title="Edit name, date or type" aria-label="Edit ${esc(row.record_name)}">${ICON_EDIT}</button><button class="icon-btn icon-folder" data-legal-folder="${row.id}" title="Open folder in Explorer" aria-label="Open the ${esc(row.subfolder)} folder">${ICON_FOLDER}</button>${row.set_id ? `<button class="icon-btn icon-unlink" data-legal-unlink="${row.id}" title="Unlink from the set" aria-label="Unlink ${esc(row.record_name)} from the set">${ICON_UNLINK}</button>` : SET_TYPES.includes(row.record_type) ? `<button class="icon-btn icon-link" data-legal-link="${row.id}" title="Link into a search warrant set" aria-label="Link ${esc(row.record_name)} into a search warrant set">${ICON_LINK}</button>` : ""}<button class="icon-btn icon-remove" data-legal-remove="${row.id}" title="Remove record and file" aria-label="Remove ${esc(row.record_name)}">${ICON_REMOVE}</button></td></tr>`).join("")).join("") || '<tr><td colspan="4" class="help">No legal documents yet.</td></tr>'}</tbody></table>`;
  $("addLegal").onclick = async () => {
    let added;
    try {
      added = await send("/api/legal", { case_id: detail.case.id, record_type: formValue("legalType"), record_name: formValue("legalName"), record_date: formValue("legalDate") });
    } catch (error) { alert(error.message); return; }
    if (added?.record_type === AFFIDAVIT) { offerSetMembers(added, records); return; }  // NEW-97
    render();
  };
  // Shared path for the upload button and a drop on the row: POST /api/legal/<id>/file (one file; a new upload replaces the old one).
  const attachLegalFile = async (row, file) => {
    if (!file || !row) return false;
    if (row.filename && !confirm(`Replace ${row.filename} with ${file.name}? The current file is deleted from the case folder.`)) return false;
    await upload(`/api/legal/${row.id}/file`, file);
    // NEW-97: the first file of an affidavit that is not in a set yet: offer the warrant and inventory now
    if (row.record_type === AFFIDAVIT && !row.set_id && !row.filename) { offerSetMembers(row, records); return "offered"; }
    return true;
  };
  let target = null;
  $("legalFile").onchange = async () => {
    const file = $("legalFile").files[0];
    const row = records.find((item) => item.id === Number(target));
    if (!file || !row) return;
    let done = false;
    try { done = await attachLegalFile(row, file); }
    catch (error) { alert(error.message); }
    if (done !== "offered") render();
  };
  $("casePane").querySelectorAll("[data-legal-upload]").forEach((button) => button.onclick = () => { target = button.dataset.legalUpload; $("legalFile").value = ""; $("legalFile").click(); });
  $("casePane").querySelectorAll("tr[data-legal]").forEach((line) => {
    const withFiles = (event) => !pageDrag && [...(event.dataTransfer?.types || [])].includes("Files");
    ["dragenter", "dragover"].forEach((name) => line.addEventListener(name, (event) => { if (!withFiles(event)) return; event.preventDefault(); line.classList.add("drag-over"); }));
    ["dragleave", "dragend"].forEach((name) => line.addEventListener(name, () => line.classList.remove("drag-over")));
    line.addEventListener("drop", async (event) => {
      const files = droppedFiles(event);
      if (!files.length) return;
      event.preventDefault();
      line.classList.remove("drag-over");
      if (files.length > 1) { alert("Each record can only have one file. Drop a single file."); return; }
      const row = records.find((item) => item.id === Number(line.dataset.legal));
      let done = false;
      try { done = await attachLegalFile(row, files[0]); }
      catch (error) { alert(error.message); }
      if (done !== "offered") render();
    });
  });
  $("casePane").querySelectorAll("[data-legal-rename]").forEach((button) => button.onclick = async () => {
    const row = records.find((item) => item.id === Number(button.dataset.legalRename));
    // NEW-37: an edit dialog (name, user-entered date with the calendar, type) instead of a name-only prompt
    openModal("Edit legal record", `<div class="grid-2">
        <label>Record type<select id="legalEditType">${options(types, row.record_type)}</select></label>
        <label>Date<input id="legalEditDate" placeholder="M/D/YYYY" autocomplete="off" value="${esc(showDate(row.record_date || ""))}"></label></div>
        <label>Record name<input id="legalEditName" maxlength="150" value="${esc(row.record_name)}"></label>
        <p class="help">The Date is the document's date, used by Stats. Leave it empty if unknown (the record counts as undated).${row.filename ? " Changing the type moves the file to that type's folder." : ""}</p>`, async () => {
      const name = formValue("legalEditName").trim();
      if (!name) throw new Error("Enter a record name.");
      const kind = formValue("legalEditType");
      // NEW-97: the file (and a folder named by it) follows the name; ask first. Cancel saves the name but keeps the disk name.
      let renameFiles = false;
      if (name !== row.record_name && kind === row.record_type) {
        const plan = await send(`/api/legal/${row.id}/rename-plan`, { record_name: name, record_type: kind });
        if (plan.rename) renameFiles = confirm(`${plan.message}\n\nCancel saves the new name but keeps the current file and folder names.`);
      }
      await send("/api/legal/" + row.id, { record_name: name, record_date: formValue("legalEditDate"), record_type: kind, rename_files: renameFiles }, "PATCH");
      state.flash = `tr[data-legal="${row.id}"]`;  // NEW-37
      closeModal();
      render();
    });
  });
  $("casePane").querySelectorAll("[data-legal-folder]").forEach((button) => button.onclick = async () => {
    try { await send(`/api/legal/${button.dataset.legalFolder}/open-folder`, {}); }
    catch (error) { alert(error.message); }
  });
  $("casePane").querySelectorAll("[data-legal-remove]").forEach((button) => button.onclick = async () => {
    const row = records.find((item) => item.id === Number(button.dataset.legalRemove));
    const what = row.filename ? `the record "${row.record_name}" and its file ${row.filename}` : `the record "${row.record_name}"`;
    const inSet = row.set_id ? records.filter((item) => item.set_id === row.set_id && item.id !== row.id) : [];
    const setNote = inSet.length ? ` The other ${inSet.length === 1 ? "document" : "documents"} of its search warrant set (${inSet.map((item) => item.record_name).join(", ")}) ${inSet.length === 1 ? "is" : "are"} kept${inSet.length === 1 ? " and become" + "s standalone (its file moves back to its own folder)" : ""}.` : "";
    if (!confirm(`Delete ${what}? The file is deleted from the case folder.${setNote}`)) return;
    try { await api("/api/legal/" + row.id, { method: "DELETE" }); }
    catch (error) { alert(error.message); }
    render();
  });
  // NEW-97: complete a set later, link a standalone record into a set, or take one out
  // NEW-102: the caret collapses / expands the set's member rows (remembered for the session)
  $("casePane").querySelectorAll("[data-legal-caret]").forEach((button) => button.onclick = () => {
    const key = button.dataset.legalCaret, collapse = button.getAttribute("aria-expanded") === "true";
    setLegalCollapsed(key, collapse);
    button.setAttribute("aria-expanded", String(!collapse));
    button.title = `${collapse ? "Expand" : "Collapse"} this set`;
    button.closest("tr").classList.toggle("collapsed", collapse);
    $("casePane").querySelectorAll(`[data-legal-set-of="${key}"]`).forEach((row) => { row.hidden = collapse; });
  });
  $("casePane").querySelectorAll("[data-legal-add-member]").forEach((button) => button.onclick = () => {
    const anchor = records.find((item) => item.id === Number(button.dataset.legalAddMember));
    addSetMember(anchor, button.dataset.kind, records);
  });
  $("casePane").querySelectorAll("[data-legal-link]").forEach((button) => button.onclick = () => {
    linkLegalDialog(records.find((item) => item.id === Number(button.dataset.legalLink)), records);
  });
  $("casePane").querySelectorAll("[data-legal-set-rename]").forEach((button) => button.onclick = () => {
    const setId = Number(button.dataset.legalSetRename);
    const current = (records.find((item) => item.set_id === setId) || {}).set_folder || "";
    openModal("Rename the set's folder", `<label>Folder name<input id="legalSetFolder" maxlength="80" value="${esc(current)}"></label>
      <p class="help">The folder under Documents\\Search Warrants that holds this set's files.</p>`, async () => {
        const folder = formValue("legalSetFolder").trim();
        if (!folder) throw new Error("Enter a folder name.");
        const plan = await send(`/api/legal-sets/${setId}/rename-plan`, { folder });
        if (plan.rename && !confirm(`${plan.message}`)) return;
        await send(`/api/legal-sets/${setId}/rename`, { folder });  // with no files yet only the stored name changes
        closeModal(); render();
      });
  });
  $("casePane").querySelectorAll("[data-legal-unlink]").forEach((button) => button.onclick = async () => {
    const row = records.find((item) => item.id === Number(button.dataset.legalUnlink));
    const rest = records.filter((item) => item.set_id === row.set_id && item.id !== row.id);
    const files = rest.length === 1 && rest[0].filename ? " Only one document would be left, so the set is dissolved and both files go back to their own folders." : (row.filename ? " Its file moves out of the set folder into its own folder." : "");
    if (!confirm(`Unlink "${row.record_name}" from its search warrant set?${files} Nothing is deleted.`)) return;
    try { await send(`/api/legal/${row.id}/unlink`, {}); }
    catch (error) { alert(error.message); }
    render();
  });
}

// NEW-36: close a case from the case screen or the Dashboard. Open tasks do not block it; the closed date is stored.
async function closeCase(caseItem, tasks) {
  if (!tasks) tasks = (await api("/api/cases/" + caseItem.id)).tasks || [];
  const open = (tasks || []).filter((task) => !task.done).length;
  const note = open ? `\n\n${open} task${open === 1 ? " is" : "s are"} still open. They stay on the case.` : "";
  if (!confirm(`Close case ${caseItem.case_number}?${note}`)) return false;
  await send(`/api/cases/${caseItem.id}/close`, {});
  render();
  return true;
}

function evidenceRow(item, showRole, showVolume, showPriority) {
  const model = itemModel(item);
  const open = state.expandedId === item.id;
  const icon = (name) => ({
    camera: `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 7l1.2-2h3.6L15 7h3a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V9a2 2 0 0 1 2-2h3zm3 9.2a3.2 3.2 0 1 0 0-6.4 3.2 3.2 0 0 0 0 6.4z"/></svg>`,
    folder: `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 6.5A1.5 1.5 0 0 1 4.5 5H9l2 2h8.5A1.5 1.5 0 0 1 21 8.5v9A1.5 1.5 0 0 1 19.5 19h-15A1.5 1.5 0 0 1 3 17.5v-11z"/></svg>`,
    close: `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>`,
    check: `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6.5 12.5l3.6 3.6L17.5 8.5"/></svg>`,
    open: `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 12h8"/></svg>`
  })[name];
  const tone = item.icac === "Yes" ? "case-icac" : "case-clear";
  const roleCell = showRole ? `<td>${esc(item.examiner_role || "")}</td>` : "";
  const volumeCell = showVolume ? `<td class="volume-cell">${esc(extractionVolume(item))}</td>` : "";
  return `<tr data-toggle="${item.id}" class="${tone} ${open ? "selected-dfr" : ""}"><td><span class="chevron ${open ? "open" : ""}" aria-hidden="true"></span></td><td class="dfr-link">${esc(item.evidence_number)}</td><td>${esc(item.owner)}</td><td>${esc(model)}</td><td>${esc(item.evidence_type)}</td>${roleCell}${volumeCell}<td>${esc(item.status)}</td>${showPriority ? `<td class="priority-cell">${esc(item.priority || "Normal")}</td>` : ""}
    <td class="row-actions-cell"><div class="row-actions"><button class="ghost" data-report="${item.id}">Write report</button>
    <button class="icon" title="Photos" aria-label="Photos" data-photo="${item.id}">${icon("camera")}</button>
    <button class="icon" title="Item folder" data-folder="${item.id}">${icon("folder")}</button>
    <button class="icon danger" title="Remove" data-remove-item="${item.id}">${icon("close")}</button>
    ${examStatusButton(item, icon)}</div></td></tr>`;
}

// NEW-49: complete = filled green circle with a white check; incomplete = hollow dashed amber circle with a dash.
// The state is in the tooltip and the accessible name (aria-pressed too); a click still toggles it.
function examStatusButton(item, icon) {
  const done = !!item.exam_complete;
  const label = done ? "Complete (click to reopen)" : "Incomplete (click to mark complete)";
  return `<button class="icon exam-status ${done ? "is-complete" : "is-incomplete"}" title="${label}" aria-label="${done ? "Complete" : "Incomplete"}: evidence item ${esc(item.evidence_number || "")}. Click to ${done ? "reopen" : "mark complete"}" aria-pressed="${done}" data-complete="${item.id}" data-status="${done ? "complete" : "incomplete"}">${icon(done ? "check" : "open")}</button>`;
}

let panelDetail = null;  // NEW-93: the screen's data, for the item panel's Write report / custody buttons
function bindEvidence(detail) {
  panelDetail = detail;
  const toggle = (id) => {
    if (state.expandedId === id) { closeItemPanel(); return; }
    state.expandedId = id;
    showItem(detail.evidence.find((item) => item.id === id));
  };
  document.querySelectorAll("[data-check]").forEach((box) => box.onchange = () => {
    box.checked ? state.selected.add(Number(box.dataset.check)) : state.selected.delete(Number(box.dataset.check));
  });
  document.querySelectorAll("[data-toggle]").forEach((row) => row.onclick = (event) => {
    if (event.target.closest("button, input, a, select")) return;
    toggle(Number(row.dataset.toggle));
  });
  document.querySelectorAll("[data-complete]").forEach((button) => button.onclick = async (event) => {
    event.stopPropagation();
    const item = detail.evidence.find((row) => row.id === Number(button.dataset.complete));
    await send("/api/evidence/" + item.id, { ...item, case_id: item.case_id, exam_complete: !item.exam_complete }, "PATCH");
    render();
  });
  document.querySelectorAll("[data-report]").forEach((button) => button.onclick = () => reportForm(detail.evidence.find((item) => item.id === Number(button.dataset.report)), detail.case));
  document.querySelectorAll("[data-photo]").forEach((button) => button.onclick = () => photoGallery(detail.evidence.find((row) => row.id === Number(button.dataset.photo)), button));
  document.querySelectorAll("[data-folder]").forEach((button) => button.onclick = () => send("/api/evidence/" + button.dataset.folder + "/open-folder", {}));
  document.querySelectorAll("[data-remove-item]").forEach((button) => button.onclick = async (event) => {
    event.stopPropagation();
    if (!confirm("Remove this evidence item?")) return;
    await api("/api/evidence/" + button.dataset.removeItem, { method: "DELETE" });
    render();
  });
}

// NEW-60: the item view no longer lists its photos inline. A 'Photos (N)' button beside Forensic exam info opens the
// Photos gallery. Photos dropped from Explorer onto that button are still added to the item (NEW-57).
function itemPhotosButton(item) {
  const count = (item.photos || []).length;
  return `<button type="button" class="ghost icon-text" id="itemPhotosBtn" data-photo-drop="${item.id}" aria-label="Photos (${count}): open the photo gallery of this item; you can also drop photos on this button">${ICON_PHOTO}<span>Photos (${count})</span></button>`;
}
function bindPhotoDrop(item) {
  document.querySelectorAll(`[data-photo-drop="${item.id}"]`).forEach((area) => bindPhotoDropArea(item, area));
}
function bindPhotoDropArea(item, area) {
  const withFiles = (event) => !pageDrag && [...(event.dataTransfer?.types || [])].includes("Files");
  ["dragenter", "dragover"].forEach((name) => area.addEventListener(name, (event) => { if (!withFiles(event)) return; event.preventDefault(); area.classList.add("drag-over"); }));
  ["dragleave", "dragend"].forEach((name) => area.addEventListener(name, () => area.classList.remove("drag-over")));
  area.addEventListener("drop", async (event) => {
    const files = droppedFiles(event);
    if (!files.length) return;
    event.preventDefault();
    area.classList.remove("drag-over");
    area.textContent = "Adding photos…";
    const result = await uploadItemPhotos(item.id, files, (text) => { area.textContent = text; });
    const problems = [...result.failed, ...result.added.filter((photo) => photo.reused).map((photo) => `${photo.filename}: already on this item, not added again`)];
    if (problems.length) alert("Some files were not added:\n" + problems.join("\n"));
    state.expandedId = item.id;
    render();
  });
}

// NEW-99 (1.0.23): the fields each device type shows in the item panel's Details tab. Phones / tablets (Etech) show
// the cellular identifiers and OS version; storage devices show make, model, type, colour, serial and capacity (no
// IMEI, phone, carrier, ICCID or OS); computers have no cellular fields; Other is a general device. A field outside the
// type's map is still listed when it has a value, so no stored data is ever hidden. Sections with nothing are left out.
const DETAIL_EXTRAS = [["imei", "IMEI", 1], ["phone_number", "Phone number"], ["carrier", "Carrier"], ["iccid", "ICCID", 1], ["os_version", "OS version"], ["serial", "Serial", 1]];
function itemCapacity(item) { return item.volume ? [item.volume, item.scale || "GB"].join(" ") : ""; }
function itemDetailSections(item) {
  const kind = item.evidence_type || "Other";
  const typeName = kind === "Other" && item.other_type ? item.other_type : kind;
  const f = (label, value, mono) => [label, value || "", mono || 0];
  let device, ids = [], extra = [];
  if (kind === "SW Data") {
    return [{ title: "Account", fields: [f("Provider", item.provider), f("Account", item.account_identifier, 1), f("Warrant from", showDate(item.warrant_start || "")), f("Warrant to", showDate(item.warrant_end || ""))] }];
  } else if (kind === "Etech") {
    device = [f("Make", item.make), f("Model", item.model), f("Device type", item.device_type || typeName), f("Color", item.color), f("OS version", item.os_version), f("Serial", item.serial, 1), f("Capacity", itemCapacity(item))];
    ids = [f("IMEI", item.imei, 1), f("Phone number", item.phone_number), f("Carrier", item.carrier), f("ICCID", item.iccid, 1)];
  } else if (kind === "CPU") {
    const drive = (item.drives || [])[0] || {};
    device = [f("Make", item.make), f("Model", item.model), f("Device type", item.device_type || "Computer"), f("Color", item.color), f("OS version", item.os_version), f("Serial", item.serial, 1)];
    if (item.install_date) device.push(f("OS install date", showDate(item.install_date)));
    if (drive.make || drive.model || drive.serial || drive.volume) extra = [{ title: "Hard drive", fields: [f("Drive make", drive.make), f("Drive model", drive.model), f("Drive serial", drive.serial, 1), f("Capacity", drive.volume ? [drive.volume, drive.scale || "GB"].join(" ") : "")] }];
  } else if (kind === "Storage Device") {
    device = [f("Make", item.make), f("Model", item.model), f("Device type", item.device_type || "Storage device"), f("Color", item.color), f("Serial", item.serial, 1), f("Capacity", itemCapacity(item))];
    if (item.encrypted === "Yes") device.push(f("Encrypted", "Yes"));
  } else {
    device = [f("Make", item.make), f("Model", item.model), f("Device type", typeName), f("Color", item.color), f("Capacity", itemCapacity(item))];
    if (item.encrypted === "Yes") device.push(f("Encrypted", "Yes"));
  }
  const shown = new Set([...device, ...ids].map((row) => row[0]));
  DETAIL_EXTRAS.forEach(([key, label, mono]) => { if (!shown.has(label) && String(item[key] || "").trim()) (label === "OS version" || label === "Serial" ? device : ids).push(f(label, item[key], mono)); });
  return [{ title: "Device", fields: device }, { title: "Identifiers", fields: ids }, ...extra].filter((sec) => sec.fields.length);
}

// NEW-101 (1.0.23): the Exam tab. Forensic exam info is summarised inline (processing software with versions, the
// AXIOM / Cellebrite reports read and the artifacts ticked) and edited with the same Forensic exam info dialog
// (button id examInfo, as before). The Pre-exam checklist moved here from the top buttons (NEW-100): mobile devices
// (Etech) only; other types show it disabled with the reason.
function examPaneHtml(item) {
  const exam = item.exam || {};
  const versions = exam.versions || {};
  const tools = [["axiom", "Axiom", exam.proc_axiom || exam.proc_examine], ["cellebrite", "Cellebrite", exam.proc_cellebrite], ["griffeye", "Griffeye", exam.proc_griffeye], ["xways", "X-Ways", exam.proc_xways]]
    .filter((row) => row[2]).map(([id, label]) => label + (versions[id] ? ` ${versions[id]}` : ""));
  if (exam.other_name) tools.push(exam.other_name + (exam.other_version ? ` ${exam.other_version}` : ""));
  const row = (label, value, cls = "") => `<div><em>${label}</em><span class="${cls}">${value}</span></div>`;
  const axiomN = (exam.artifacts || []).filter((name) => !name.includes(" -- ")).length;
  const cbN = (exam.cellebrite_artifacts || []).length;
  const saved = examHasData(exam);
  const summary = `<div class="fact-grid exam-facts" id="examSummary">
      ${row("Processing software", tools.length ? esc(tools.join(", ")) : '<span class="help">None selected</span>')}
      ${row("Axiom artifacts", axiomN ? String(axiomN) : "—")}
      ${row("Axiom report", exam.axiom_path ? esc(exam.axiom_path) : "—", "mono")}
      ${row("Cellebrite artifacts", cbN ? String(cbN) : "—")}
      ${row("Cellebrite report", exam.cellebrite_path ? esc(exam.cellebrite_path) : "—", "mono")}
    </div>`;
  const mobile = item.evidence_type === "Etech";
  const checklist = mobile ? fillButton("checklistBtn", ICON_CHECKLIST, "Pre-exam checklist", checklistFill(item))
    : `<button class="ghost icon-text" id="checklistBtnOff" type="button" disabled title="The Pre-exam checklist is for mobile devices (Etech) only" aria-label="Pre-exam checklist (for mobile devices only)">${ICON_CHECKLIST}<span>Pre-exam checklist</span></button>`;
  return `<div class="sec-head"><h4>Forensic exam info</h4><span class="exam-state ${saved ? "on" : ""}">${saved ? "Saved" : "Nothing saved yet"}</span>
      <div class="push">${fillButton("examInfo", ICON_EXAM, "Edit exam info", examFill(item))}</div></div>
    ${summary}
    <div class="sec-head"><h4>Pre-exam checklist</h4><span class="exam-state">${mobile ? esc(checklistFill(item).title.split(": ")[1]) : "Mobile devices only"}</span>
      <div class="push">${checklist}</div></div>`;
}

function showItem(item) {
  if (!item) return;
  document.querySelectorAll("[data-toggle]").forEach((row) => {
    const selected = Number(row.dataset.toggle) === item.id;
    row.classList.toggle("selected-dfr", selected);
    row.querySelector(".chevron")?.classList.toggle("open", selected);
  });
  const host = document.querySelector(`[data-toggle="${item.id}"]`);
  if (!host) return;
  // NEW-93 (1.0.19): the item opens in a side panel on the right (Details / Extractions / Custody / Photos). Every
  // button of the old item row (Option A toolbar, extraction cards, No extraction, photos drop) keeps its id and hook.
  const panel = $("itemPanel");
  const caseRow = (panelDetail && panelDetail.case) || null;
  const icac = item.icac === "Yes";
  // NEW-73 (1.0.14): the item panel of mockup Option A. Item actions (with icons) on the left, the folder shortcuts
  // grouped under "Open" on the right; then "Extractions (N)" with "+ Add extraction" and one card per extraction with
  // its own Original / Working copy buttons and small Edit / Remove icons. The ids and data-* hooks are unchanged.
  const isSw = item.evidence_type === "SW Data";
  const acqKey = (acq) => `${String(acq.acquire_date || "").slice(0, 10)}|${String(acq.id).padStart(9, "0")}`;
  const acqs = [...(item.acquisitions || [])].sort((a, b) => acqKey(a) < acqKey(b) ? -1 : acqKey(a) > acqKey(b) ? 1 : 0);  // date order, as in the report
  const latestId = acqs.length > 1 ? acqs[acqs.length - 1].id : null;  // the most recent extraction date (the last entered on a tie)
  const pathButton = (attrs, path, icon, label, missing) =>
    `<button class="ghost icon-text btn-sm" type="button" ${attrs} data-path="${esc(path || "")}" ${path ? `title="${esc(path)}"` : `disabled title="${esc(missing)}"`}>${icon}<span>${label}</span></button>`;
  const meta = (label, value, cls = "") => `<span><em>${label}</em> <span class="${cls}">${esc(value || "—")}</span></span>`;
  const custody = item.custody || [];
  const photos = item.photos || [];
  const field = (label, value, mono) => `<div><em>${label}</em><span class="${mono ? "mono" : ""}">${esc(value || "—")}</span></div>`;
  const typeName = item.evidence_type === "Other" && item.other_type ? item.other_type : item.evidence_type;
  // NEW-99 (1.0.23): Details shows the fields of the item's device type (itemDetailSections); a field outside the
  // type's map is still shown when it has a value, and a section with nothing to show is left out.
  const detailsPane = itemDetailSections(item).map((sec) => `<h4 class="sec">${sec.title}</h4><div class="fact-grid">${sec.fields.map(([label, value, mono]) => field(label, value, mono)).join("")}</div>`).join("")
    + `<h4 class="sec">Case</h4><div class="fact-grid">${field("Owner", item.owner) + field("Priority", item.priority || "Normal") + field("Examiner role", item.examiner_role) + field("Intake", showDate(item.intake_date || "")) + field("Legal authority", item.legal) + field("Exam", item.exam_complete ? "Complete" : "Incomplete")}</div>`;
  // NEW-101 (1.0.23): the Exam tab holds Forensic exam info (inline summary, edited with the same dialog) and the
  // Pre-exam checklist (mobile devices only; shown disabled with the reason for other types).
  const examPane = examPaneHtml(item);
  const custodyPane = `${custody.length ? `<ol class="timeline" id="panelTimeline">${custody.map((row) => `<li><div class="tl-top"><b>${esc(row.action || "")}</b><span>${esc(showDate(row.at || ""))}</span></div>
      <div class="tl-who">${esc(row.from_person || "")}<small>${esc(row.from_agency || "")}</small></div><div class="tl-arrow" aria-hidden="true">\u2192</div><div class="tl-who">${esc(row.to_person || "")}<small>${esc(row.to_agency || "")}</small></div>${row.notes ? `<div class="tl-notes">${esc(row.notes)}</div>` : ""}</li>`).join("")}</ol>` : '<p class="help">No custody entries yet.</p>'}
    <div class="tp-foot"><button class="ghost btn-sm" type="button" id="panelCustody">+ Add custody entry</button>${custody.length ? '<button class="ghost btn-sm" type="button" id="panelCustodyPreview">Print preview</button>' : ""}</div>`;
  const photosPane = `${photos.length ? `<div class="panel-photos">${photos.map((photo) => `<figure><button type="button" class="panel-photo" data-panel-photo="${photo.id}" title="${esc(photo.filename || "")}">${thumbImg(photo)}</button><figcaption${tip(photo.filename)}>${esc(photo.filename || "")}</figcaption></figure>`).join("")}</div>` : ""}
    <div class="drop-zone panel-drop" id="panelPhotoDrop" data-photo-drop="${item.id}" role="button" tabindex="0" aria-label="Drop photos here to add them to this item, or press Enter to open the photo gallery">Drop photos here or <u>open the gallery</u></div>`;
  const tabs = [["det", "Details", ""], ["cus", "Custody", custody.length], ["pho", "Photos", photos.length], ["ext", "Extractions", acqs.length], ["exam", "Exam", ""]];  // NEW-101 order
  panel.className = `item-drawer ${icac ? "is-icac" : "is-nonicac"}`;
  panel.dataset.item = item.id;
  panel.innerHTML = `<div class="ip-head"><div class="ip-top">${pill(typeName)}${icac ? pill("ICAC", "icac") : pill("Non-ICAC", "nonicac")}${pill(item.status || "Open", item.status === "Complete" ? "closed" : "open")}
      <button class="ghost ibtn danger ip-remove" id="panelRemove" type="button" title="Remove this evidence item" aria-label="Remove this evidence item">${ICON_X}</button>
      <button class="ghost ip-close" id="itemPanelClose" type="button" title="Close (Esc)" aria-label="Close the item panel">&times; Close</button></div>
    <h2 id="itemPanelTitle">${esc(item.evidence_number || "")}</h2><div class="ip-sub">${esc([itemModel(item), item.owner].filter(Boolean).join(" · "))}</div>
    <div class="item-bar">
      <button class="solid icon-text btn-sm" id="panelReport" type="button" title="Write the report of this item">${ICON_EXAM}<span>Write report</span></button>
      <button class="ghost icon-text" id="editItem" type="button">${ICON_EDIT}<span>Edit item</span></button>
      ${itemPhotosButton(item)}
      <div class="item-open" role="group" aria-label="Open folders"><span class="grp-label">Open</span>
        <button class="ghost icon-text btn-sm" id="openItemFolder" type="button" title="Open item folder: this item's folder in Windows Explorer (Photos, Reports and its other files)" aria-label="Open item folder">${ICON_FOLDER}<span>Item folder</span></button>
        <button class="ghost icon-text btn-sm" id="openItemReports" type="button" title="Open reports folder: the folder this item's reports are written to: ${esc(reportsWhere())}" aria-label="Open reports folder">${ICON_FOLDER}<span>Reports</span></button>
      </div>
    </div></div>
    <div class="ip-tabs" role="tablist">${tabs.map(([key, name, n]) => `<button type="button" role="tab" data-ip="${key}" id="ipTab-${key}">${name}${n !== "" ? `<span class="tc">${n}</span>` : ""}</button>`).join("")}</div>
    <div class="ip-body">
    <div class="ip-pane" data-pane="det">${detailsPane}</div>
    <div class="ip-pane" data-pane="cus">${custodyPane}</div>
    <div class="ip-pane" data-pane="pho">${photosPane}</div>
    <section class="ip-pane item-panel" data-pane="ext">
    ${isSw ? `<div class="sec-head"><h4>SW Data return</h4>${!acqs.length ? `<div class="push"><label class="check-line"><input type="checkbox" id="itemNoExtraction" ${item.no_extraction ? "checked" : ""}> No extraction was possible</label></div>` : ""}</div>
    <div class="acq-cards"><div class="acq-card sw-line">
      <div class="acq-title">${esc(item.provider || "Provider not set")}${item.account_identifier ? `<small class="mono">${esc(item.account_identifier)}</small>` : ""}</div>
      <div class="acq-meta">${meta("Volume", swVolume(item), "num")}</div>
      <div class="acq-foot">
        ${pathButton('id="swOriginalBtn"', item.original_path, ICON_FOLDER, "Original", "No original location yet (Edit item)")}
        ${pathButton('id="swWorkingBtn"', item.working_path, ICON_COPY, "Working copy", "No working copy location yet (Edit item)")}
      </div>
    </div></div>` : ""}
    ${isSw && !acqs.length ? "" : `<div class="sec-head"><h4>Extractions</h4><span class="count" id="extractionCount">${acqs.length}</span>
      <div class="push"><label class="check-line"><input type="checkbox" id="itemNoExtraction" ${item.no_extraction ? "checked" : ""}> No extraction was possible</label>
      ${isSw ? "" : `<button class="link-btn" id="addExtraction" type="button" title="Record another extraction of this item (for example a GrayKey and a Cellebrite extraction of the same phone)">+ Add extraction</button>`}</div></div>
    <div class="acq-cards">${acqs.length ? acqs.map((acq) => `<div class="acq-card acq-line" data-acq="${acq.id}">
      <div class="acq-title">${esc(acq.software || "Software not set")}${acq.software_version ? `<small class="mono">v${esc(acq.software_version)}</small>` : ""}${acq.id === latestId ? '<span class="tag" title="The most recent extraction of this item">Latest</span>' : ""}</div>
      <div class="acq-acts">
        <button class="ghost ibtn" type="button" data-edit-acq="${acq.id}" title="Edit extraction" aria-label="Edit extraction">${ICON_EDIT}</button>
        <button class="ghost ibtn danger" type="button" data-remove-acq="${acq.id}" title="Remove extraction" aria-label="Remove extraction">${ICON_X}</button>
      </div>
      <div class="acq-meta">${meta("Date", showDate(acq.acquire_date))}${meta("Type", acq.extraction_type)}${meta("Volume", [acq.volume, acq.scale].filter(Boolean).join(" "), "num")}</div>
      <div class="acq-foot">
        ${pathButton("", acq.original_path, ICON_FOLDER, "Original", "No original location recorded (Edit extraction)")}
        ${pathButton("", acq.working_path, ICON_COPY, "Working copy", "No working copy location recorded (Edit extraction)")}
      </div>
    </div>`).join("") : `<p class="help acq-none">No extractions recorded yet.</p>`}</div>`}
  </section>
    <div class="ip-pane exam-pane" data-pane="exam">${examPane}</div>
    </div>`;
  panel.classList.remove("hidden");
  document.documentElement.classList.add("panel-open");
  panelStale = false;
  const showPane = (key) => {
    state.panelTab = key;
    panel.querySelectorAll("[data-ip]").forEach((button) => { const on = button.dataset.ip === key; button.classList.toggle("on", on); button.setAttribute("aria-selected", String(on)); });
    panel.querySelectorAll(".ip-pane").forEach((pane) => { pane.hidden = pane.dataset.pane !== key; });
  };
  panel.querySelectorAll("[data-ip]").forEach((button) => button.onclick = () => showPane(button.dataset.ip));
  showPane(panel.querySelector(`[data-ip="${state.panelTab}"]`) ? state.panelTab : "det");
  $("itemPanelClose").onclick = () => closeItemPanel();
  $("panelReport").onclick = () => reportForm(item, caseRow);
  $("panelRemove").onclick = async () => {
    if (!confirm("Remove this evidence item?")) return;
    await api("/api/evidence/" + item.id, { method: "DELETE" });
    closeItemPanel();
    render();
  };
  $("panelCustody").onclick = () => {
    custodyForm(panelDetail && panelDetail.case ? panelDetail.evidence : [item]);
    const box = document.querySelector(`[data-custody="${item.id}"]`);
    if (box) box.checked = true;
  };
  if ($("panelCustodyPreview")) $("panelCustodyPreview").onclick = () => previewCustody({ case: caseRow || { id: item.case_id }, evidence: [item] }, [item.id]);
  panel.querySelectorAll("[data-panel-photo]").forEach((button) => button.onclick = () => photoGallery(item, button));
  $("panelPhotoDrop").onclick = () => photoGallery(item, $("panelPhotoDrop"));
  $("panelPhotoDrop").onkeydown = (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); photoGallery(item, $("panelPhotoDrop")); } };
  bindPhotoDrop(item);  // NEW-57 / NEW-60: photos dropped on the Photos button are added
  $("itemPhotosBtn").onclick = () => photoGallery(item, $("itemPhotosBtn"));
  $("examInfo").onclick = () => examForm(item);
  $("openItemFolder").onclick = () => openFolder(`/api/evidence/${item.id}/open-folder`);
  $("openItemReports").onclick = () => openFolder(`/api/evidence/${item.id}/open-reports`);
  $("editItem").onclick = () => evidenceForm(null, item);
  if ($("itemNoExtraction")) $("itemNoExtraction").onchange = async () => {  // NEW-87
    const checked = $("itemNoExtraction").checked;
    try {
      const saved = await send("/api/evidence/" + item.id, { ...item, case_id: item.case_id, no_extraction: checked }, "PATCH");
      item.no_extraction = !!saved.no_extraction;
    } catch (error) {
      alert(error.message);
      $("itemNoExtraction").checked = !checked;
    }
  };
  if ($("checklistBtn")) $("checklistBtn").onclick = () => checklistForm(item);
  document.querySelectorAll("[data-path]").forEach((button) => button.onclick = () => button.dataset.path && send("/api/open-path", { path: button.dataset.path }));
  // NEW-68: Add extraction / Edit each extraction; Remove asks first (it cannot be undone).
  if ($("addExtraction")) $("addExtraction").onclick = () => extractionForm(item, null);
  document.querySelectorAll("[data-edit-acq]").forEach((button) => button.onclick = () =>
    extractionForm(item, item.acquisitions.find((acq) => String(acq.id) === button.dataset.editAcq)));
  document.querySelectorAll("[data-remove-acq]").forEach((button) => button.onclick = async () => {
    const acq = item.acquisitions.find((row) => String(row.id) === button.dataset.removeAcq) || {};
    const what = [acq.software, acq.extraction_type, showDate(acq.acquire_date)].filter(Boolean).join(", ") || "this extraction";
    if (!confirm(`Remove the extraction (${what}) from ${item.evidence_number || "this item"}?\n\nIts record is deleted from DFR Manager; the extraction files themselves are not touched.`)) return;
    try { await api("/api/acquisitions/" + button.dataset.removeAcq, { method: "DELETE" }); }
    catch (error) { alert(error.message); return; }
    state.flash = `tr[data-toggle="${item.id}"]`;
    render();
  });
}

// NEW-68: one extraction of a device item (add or edit). A device can have several, for example a GrayKey and a
// Cellebrite extraction of the same phone; each is written in the report with its own tool paragraph (date order).
// NEW-103 (1.0.23): TX1 (Tableau TX1), FTK Imager and X-Ways Forensics are named choices (not "Other"). The stored
// names are the ones the log reader writes and the report engine recognises: "TX1", "FTK Imager", "X-Ways".
const EXTRACTION_SOFTWARE = ["Cellebrite", "GrayKey", "AXIOM", "TX1", "FTK Imager", "X-Ways", "Other"];
const SOFTWARE_LABEL = { TX1: "TX1 (Tableau TX1)", "X-Ways": "X-Ways Forensics" };
// Typed names that mean one of the named choices (the desk migrates stored extractions the same way on startup).
function canonicalSoftware(text) {
  const name = String(text || "").trim();
  if (/\btx1\b|tableau/i.test(name)) return "TX1";
  if (/ftk/i.test(name)) return "FTK Imager";
  if (/x-?ways/i.test(name)) return "X-Ways";
  return name;
}
const EXTRACTION_TYPES = ["Full File System", "Advanced Logical", "Logical", "Physical", "File System", "BFU", "AFU", "Instant", "Partial"];
function softwareChoice(name) {
  const text = String(name || "").trim();
  if (!text) return ["", ""];
  const canon = canonicalSoftware(text);
  const known = EXTRACTION_SOFTWARE.find((choice) => choice !== "Other" && choice.toLowerCase() === canon.toLowerCase());
  return known ? [known, ""] : ["Other", text];
}
function extractionForm(item, acq) {
  const row = acq || {};
  const [choice, otherName] = softwareChoice(row.software);
  let extractionSerial = row.extraction_serial || "";  // NEW-70: the TX1 S/N read from a TX1 log (used by the TX1 report paragraph)
  openModal(acq ? `Edit extraction · ${item.evidence_number || ""}` : `Add extraction · ${item.evidence_number || ""}`, `
  <p class="help">${acq ? "Change this extraction." : "Record another extraction of this item, for example a GrayKey and a Cellebrite extraction of the same phone."} Read a summary file to fill it, or type the values.</p>
  <div class="drop-zone xform-drop" id="xformDrop">Read extraction summary: GrayKey PDF, Cellebrite Extraction Summary / Quick View PDF or UFD, or a TX1 / computer imaging log
    <span class="inline"><button type="button" class="ghost" id="xformRead">Choose file</button><input id="xformFile" type="file" class="hidden" accept=".pdf,.ufd,.txt,.log"></span>
    <span id="xformNote" class="help"></span></div>
  <div class="xform-grid">
    <label>Extraction date<input id="xDate" value="${esc(showDate(row.acquire_date || ""))}" placeholder="M/D/YYYY"></label>
    <label>Software<select id="xSoftware"><option value=""></option>${EXTRACTION_SOFTWARE.map((value) => `<option value="${esc(value)}" ${value === choice ? "selected" : ""}>${esc(SOFTWARE_LABEL[value] || value)}</option>`).join("")}</select></label>
    <label id="xOtherLabel" class="${choice === "Other" ? "" : "hidden"}">Other software<input id="xOther" value="${esc(otherName)}" placeholder="Software name"></label>
    <label>Software version<input id="xVersion" value="${esc(row.software_version || "")}"></label>
    <label>Extraction type<input id="xType" list="xTypes" value="${esc(row.extraction_type || "")}"><datalist id="xTypes">${EXTRACTION_TYPES.map((value) => `<option value="${esc(value)}">`).join("")}</datalist></label>
    <div class="vol-pair">
      <label>Extraction volume<input id="xVolume" value="${esc(row.volume || "")}"></label>
      <label>Scale<select id="xScale">${options(["GB", "TB", "MB"], row.scale || "GB")}</select></label>
    </div>
  </div>
  <div class="extract-paths">
    <label>Original extraction path<span class="inline"><input id="xOriginal" value="${esc(row.original_path || "")}"><button type="button" class="ghost" id="xBrowseOriginal">Browse</button></span></label>
    <label>Working copy path<span class="inline"><input id="xWorking" value="${esc(row.working_path || "")}"><button type="button" class="ghost" id="xBrowseWorking">Browse</button></span></label>
  </div>`, async () => {
    const software = $("xSoftware").value === "Other" ? formValue("xOther") : $("xSoftware").value;
    if ($("xSoftware").value === "Other" && !software) throw new Error("Type the name of the other software, or choose one from the list.");
    const payload = {
      evidence_id: item.id, acquire_date: formValue("xDate"), software, software_version: formValue("xVersion"),
      extraction_type: formValue("xType"), volume: formValue("xVolume"), scale: $("xScale").value,
      original_path: formValue("xOriginal"), working_path: formValue("xWorking"), extraction_serial: extractionSerial,
    };
    if (!acq && !Object.entries(payload).some(([key, value]) => key !== "evidence_id" && key !== "scale" && value)) throw new Error("Enter at least the extraction date or software.");
    await send(acq ? "/api/acquisitions/" + acq.id : "/api/acquisitions", payload, acq ? "PATCH" : "POST");
    state.flash = `tr[data-toggle="${item.id}"]`;
    closeModal(); render();
  });
  $("modalSave").textContent = acq ? "Save extraction" : "Add extraction";
  $("xSoftware").onchange = () => $("xOtherLabel").classList.toggle("hidden", $("xSoftware").value !== "Other");
  $("xBrowseOriginal").onclick = async () => { try { $("xOriginal").value = await browsePath("folder") || $("xOriginal").value; } catch (error) { alert(error.message); } };
  $("xBrowseWorking").onclick = async () => { try { $("xWorking").value = await browsePath("folder") || $("xWorking").value; } catch (error) { alert(error.message); } };
  // The same reading (and Cellebrite / GrayKey parsing) as Edit item > Read extraction file. Only the extraction
  // values are used here; the device's own details (make, model, IMEI ...) stay with Edit item.
  const read = async (file) => {
    if (!file) return;
    $("xformDrop").classList.add("busy");
    $("xformNote").textContent = "Reading " + file.name + "…";
    let parsed;
    try { parsed = await upload("/api/acquisitions/import", file); }
    catch (error) { $("xformNote").textContent = "Could not read that extraction file. " + error.message; return; }
    finally { $("xformDrop").classList.remove("busy"); $("xformFile").value = ""; }
    const filled = [];
    const put = (id, value, label) => { if (value) { $(id).value = value; filled.push(label); } };
    put("xDate", parsed.acquire_date ? showDate(parsed.acquire_date) : "", "date");
    if (parsed.software) {
      const [pick, other] = softwareChoice(/gray ?key/i.test(parsed.software) ? "GrayKey" : /cellebrite|ufed/i.test(parsed.software) ? "Cellebrite" : parsed.software);
      $("xSoftware").value = pick; $("xOther").value = other; $("xSoftware").onchange(); filled.push("software");
    }
    put("xVersion", parsed.software_version, "version");
    put("xType", parsed.extraction_type, "extraction type");
    if (parsed.volume) { $("xVolume").value = parsed.volume; $("xScale").value = parsed.scale || "GB"; filled.push("volume"); }
    put("xOriginal", parsed.original_path, "original extraction path");  // NEW-70: TX1 Image Destination folder
    if (parsed.extraction_serial) extractionSerial = parsed.extraction_serial;
    $("xformNote").textContent = filled.length ? `Read ${file.name}: filled the ${filled.join(", ")}. Check the values, then save.`
      : (parsed.note || `Nothing to fill was found in ${file.name}.`);
  };
  $("xformRead").onclick = (event) => { event.stopPropagation(); $("xformFile").click(); };
  $("xformFile").onchange = () => read($("xformFile").files[0]);
  const zone = $("xformDrop");
  const outside = (event) => !pageDrag && [...(event.dataTransfer?.types || [])].includes("Files")
    && ![...(event.dataTransfer?.types || [])].some((type) => type.startsWith("application/x-dfr-"));
  zone.addEventListener("dragover", (event) => { if (!outside(event)) return; event.preventDefault(); zone.classList.add("drag-over"); });
  zone.addEventListener("dragleave", () => zone.classList.remove("drag-over"));
  zone.addEventListener("drop", (event) => {
    zone.classList.remove("drag-over");
    if (!outside(event)) return;
    event.preventDefault();
    const files = droppedFiles(event);
    if (files.length !== 1) { $("xformNote").textContent = "Drop one extraction summary file at a time."; return; }
    read(files[0]);
  });
}

// NEW-78: the Pre-exam checklist and Forensic exam info buttons show whether they have been filled in: green with a
// check mark when done (every checklist item / any saved exam data), a subtle amber when the checklist is part done.
// The panel is drawn again by render() after either form is saved, so the state changes at once.
function checklistFill(item) {
  const list = item.checklist_platform === "apple" ? APPLE : item.checklist_platform === "android" ? ANDROID : [];
  const done = new Set((item.checklist || []).filter((index) => Number.isInteger(index) && index >= 0 && index < list.length)).size;
  if (!list.length || !done) return { state: "", title: "Pre-exam checklist: not started" };
  if (done >= list.length) return { state: "done", title: `Pre-exam checklist: all ${list.length} items completed` };
  return { state: "partial", title: `Pre-exam checklist: ${done} of ${list.length} items completed` };
}
function examHasData(value, key = "") {
  if (key === "media_subtags_saved") return false;          // bookkeeping, set by every save
  if (Array.isArray(value)) return value.some((entry) => examHasData(entry));
  if (value && typeof value === "object") return Object.entries(value).some(([k, v]) => examHasData(v, k));
  if (typeof value === "string") return value.trim() !== "";
  return value === true || (typeof value === "number" && value !== 0);
}
function examFill(item) {
  return examHasData(item.exam || {}) ? { state: "done", title: "Forensic exam info: saved" } : { state: "", title: "Forensic exam info: nothing saved yet" };
}
function fillButton(id, icon, label, fill) {
  const mark = fill.state === "done" ? `<span class="fill-mark" aria-hidden="true">${ICON_TICK}</span>` : fill.state === "partial" ? '<span class="fill-mark" aria-hidden="true"></span>' : "";
  return `<button class="ghost icon-text${fill.state ? " fill-" + fill.state : ""}" id="${id}" type="button" data-fill="${fill.state || "empty"}" title="${esc(fill.title)}" aria-label="${esc(label + " (" + fill.title.split(": ")[1] + ")")}">${icon}<span>${label}</span>${mark}</button>`;
}
const ICON_TICK = `<svg viewBox="0 0 24 24" width="10" height="10" aria-hidden="true" focusable="false"><path d="M5 12.5l4.5 4.5L19 7.5" fill="none" stroke="currentColor" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/></svg>`;

// NEW-96: the confirm prompt before an item folder is renamed (OK renames it and updates the file records; Cancel keeps it)
function confirmFolderRename(plan) {
  return confirm(`The item folder will be renamed from\n${plan.current}\nto ${plan.proposed}.\n\n`
    + "Its file records (photos, reports, files, legal docs, extractions) will be updated to match. "
    + "Cancel still saves your changes but keeps the old folder name.");
}

function checklistForm(item) {
  openModal("Pre-exam checklist", `<label>Platform<select id="platform"><option value="">None</option><option value="android">Android</option><option value="apple">Apple</option></select></label>
    <div id="checks"></div>`, async () => {
    item.checklist_platform = $("platform").value;
    item.checklist = [...document.querySelectorAll("#checks input:checked")].map((box) => Number(box.dataset.index));
    await send("/api/evidence/" + item.id, item, "PATCH");
    closeModal(); render();
  });
  $("platform").value = item.checklist_platform || "";
  const paintChecks = () => {
    const list = $("platform").value === "apple" ? APPLE : $("platform").value === "android" ? ANDROID : [];
    $("checks").innerHTML = list.map((label, index) => `<label class="check-line"><input type="checkbox" data-index="${index}" ${(item.checklist || []).includes(index) ? "checked" : ""}> ${esc(label)}</label>`).join("") || "<p class='help'>Choose Android or Apple.</p>";
  };
  $("platform").onchange = () => { item.checklist = []; paintChecks(); };
  paintChecks();
}

let pendingImport = {};
const IMPORT_FORM_IDS = {
  phone_number: "phoneNumber", os_version: "os", display_name: "display", account_identifier: "account",
  serial: "serial", imei: "imei", make: "make", model: "model", iccid: "iccid", carrier: "carrier",
  owner: "owner", color: "color", device_type: "deviceType"
};

function evidenceForm(caseItem, existing) {
  pendingImport = {};
  const type = existing?.evidence_type || "Etech";
  const inherited = !existing && caseItem?.case_template_id
    ? (state.boot.case_templates || []).find((row) => row.id === caseItem.case_template_id) : null;
  const assigned = existing?.evidence_number || "Assigned on save";
  const acq = existing?.acquisitions?.[0] || {};
  const swNoExtraction = () => $("evidenceType")?.value === "SW Data" && !acq.id;
  openModal(existing ? "Edit evidence" : "Add evidence", `<div class="evidence-top">
    <label>DFR<input id="dfr" value="${esc(assigned)}"></label>
    <label>Type<select id="evidenceType">${options(state.boot.types, type)}</select></label>
    <label>Evidence Number<input id="agencyNumber" value="${esc(existing?.agency_number || "")}"></label>
    <label>Priority<select id="evidencePriority">${options(state.boot.priorities, existing?.priority || "Normal")}</select></label>
  </div>
  <div class="owner-line">
    <label>Owner<input id="owner" value="${esc(existing?.owner || "")}"></label>
    <label class="fit-label">Legal<select id="legal"><option value=""></option>${options(state.boot.legal, existing?.legal || inherited?.legal || "")}</select></label>
    <label class="fit-label">Search limit<select id="limited">${options(["No", "Yes"], existing?.warrant_limited || "No")}</select></label>
    <span id="dates" class="${existing?.warrant_limited === "Yes" ? "date-pair" : "date-pair date-pair-off"}" aria-hidden="${existing?.warrant_limited === "Yes" ? "false" : "true"}">
      <label>Start<input id="wstart" value="${esc(showDate(existing?.warrant_start || ""))}" placeholder="M/D/YYYY"></label>
      <label>End<input id="wend" value="${esc(showDate(existing?.warrant_end || ""))}" placeholder="M/D/YYYY"></label>
    </span>
  </div>
  <div id="typeFields"></div>
  <label>Notes<textarea id="notes">${esc(existing?.notes || "")}</textarea></label>
  <button type="button" class="ghost" id="toggleExtraction">Extraction</button>
  <label class="check-line"><input type="checkbox" id="itemFormNoExtraction" ${existing?.no_extraction ? "checked" : ""}> No extraction was possible</label>
  <div id="extractionFields" class="hidden">
  ${(existing?.acquisitions || []).length > 1 ? `<p class="help" id="firstExtractionNote">This is the item's first extraction. Use Edit on the extraction rows (open the item) for the other ${(existing.acquisitions.length - 1)}.</p>` : ""}
  <label class="extract-date">Extraction date<input id="acqDate" value="${esc(showDate(acq.acquire_date || ""))}" placeholder="M/D/YYYY"></label>
  <div class="extract-tools">
    <label>Software<input id="software" list="softwareChoices" value="${esc(acq.software || "")}"><datalist id="softwareChoices">${EXTRACTION_SOFTWARE.filter((name) => name !== "Other").map((name) => `<option value="${esc(name)}">${esc(SOFTWARE_LABEL[name] || name)}</option>`).join("")}</datalist></label>
    <label>Software version<input id="version" value="${esc(acq.software_version || "")}"></label>
    <div class="vol-pair">
      <label><span id="acqVolumeLabel">Extraction volume</span><input id="acqVolume" value="${esc(acq.volume || "")}"></label>
      <label>Scale<select id="acqScale">${options(["GB", "TB", "MB"], acq.scale || "GB")}</select></label>
    </div>
  </div>
  <input id="extractionType" type="hidden" value="${esc(acq.extraction_type || "")}">
  <input id="extractionSerial" type="hidden" value="${esc(acq.extraction_serial || "")}">
  <div class="extract-paths">
    <label>Original extraction path<span class="inline"><input id="original" value="${esc(acq.original_path || "")}"><button type="button" class="ghost" id="browseOriginal">Browse</button></span></label>
    <label>Working copy path<span class="inline"><input id="working" value="${esc(acq.working_path || "")}"><button type="button" class="ghost" id="browseWorking">Browse</button></span></label>
  </div>
  <label>Read extraction file<input id="acqFile" type="file"></label>
  </div>`, async (andNew) => {
    const payload = collectEvidence(caseItem?.id || existing.case_id);
    // NEW-96: a new DFR number, make or model renames the item folder ('<DFR number> <Make Model>'). Ask first; Cancel
    // still saves the change but keeps the old folder name.
    if (existing) {
      const plan = await send("/api/evidence/" + existing.id + "/folder-plan", payload, "PATCH");
      if (plan.rename) payload.rename_folder = confirmFolderRename(plan);
    }
    // NEW-36: the Evidence Number (agency package number) is optional; no prompt when it is blank.
    const saved = await send(existing ? "/api/evidence/" + existing.id : "/api/evidence", payload, existing ? "PATCH" : "POST");
    const moved = saved.folder_rename;
    if (moved?.error) alert(moved.error);
    const movedPath = (text) => moved?.renamed && text && [moved.from].some((root) => text === root || text.startsWith(root + "/") || text.startsWith(root + "\\"))
      ? moved.to + text.slice(moved.from.length) : text;
    // NEW-37: the server remembers a new provider in Settings > Providers; refresh so the next form offers it
    if (payload.provider && !providerRows().some((row) => row.title.toLowerCase() === String(payload.provider).toLowerCase())) state.boot = await api("/api/bootstrap");
    if (!swNoExtraction() && (formValue("acqDate") || formValue("software") || formValue("original") || formValue("working") || formValue("acqVolume"))) {
      const extraction = {
        evidence_id: saved.id, acquire_date: formValue("acqDate"), extraction_type: formValue("extractionType"),
        extraction_serial: formValue("extractionSerial"),
        software: canonicalSoftware(formValue("software")), software_version: formValue("version"), volume: formValue("acqVolume"),
        scale: formValue("acqScale"), original_path: movedPath(formValue("original")), working_path: movedPath(formValue("working"))
      };
      await send(acq.id ? "/api/acquisitions/" + acq.id : "/api/acquisitions", extraction, acq.id ? "PATCH" : "POST");
    }
    if (existing) state.flash = `tr[data-toggle="${existing.id}"]`;  // NEW-37: re-highlight the edited item
    if (andNew) evidenceForm(caseItem); else { closeModal(); render(); }
  }, !existing);
  if (!existing) $("modalSave").textContent = "Save and close";
  const paintType = () => {
    $("typeFields").innerHTML = typeFields($("evidenceType").value, existing);
    // NEW-36 item 24: SW Data has no extraction, so the Extraction section is hidden for it. An SW item that already
    // has an extraction row (made by an older version) keeps the section, so that row can still be seen and edited.
    const hideAcq = swNoExtraction();
    $("toggleExtraction").classList.toggle("hidden", hideAcq);
    if (hideAcq) $("extractionFields").classList.add("hidden");
    // NEW-36: SW Data has one size, so its extraction keeps the plain "Volume" label.
    $("acqVolumeLabel").textContent = $("evidenceType").value === "SW Data" ? "Volume" : "Extraction volume";
    if ($("memory")) $("memory").onchange = () => $("cardFields").classList.toggle("hidden", $("memory").value !== "Yes");
    if ($("sim")) $("sim").onchange = () => $("iccidField").classList.toggle("hidden", $("sim").value !== "Yes");
    if ($("deviceType") && $("deviceOther")) $("deviceType").onchange = () => $("deviceOther").classList.toggle("hidden", $("deviceType").value !== "Other");
    if ($("provider")) bindProviderCombo("provider", $("modalBody"));  // NEW-37: same combobox as the titles
    // NEW-67: SW Data's Original / Working copy locations use the same folder window as the extraction paths
    [["browseSwOriginal", "swOriginal"], ["browseSwWorking", "swWorking"]].forEach(([button, input]) => {
      if ($(button)) $(button).onclick = async () => {
        try { $(input).value = await browsePath("folder") || $(input).value; } catch (error) { alert(error.message); }
      };
    });
  };
  // NEW-26: Start/End keep their space when hidden, so Owner/Legal/Search limit never move or resize.
  $("limited").onchange = () => { const off = $("limited").value !== "Yes"; $("dates").classList.toggle("date-pair-off", off); $("dates").setAttribute("aria-hidden", String(off)); };
  $("evidenceType").onchange = paintType;
  paintType();
  $("toggleExtraction").onclick = () => $("extractionFields").classList.toggle("hidden");
  bindExtraction(existing || {});
  api("/api/evidence").then((all) => {
    const owners = [...new Set(all.map((row) => (row.owner || "").trim()).filter(Boolean))].sort((a, b) => a.localeCompare(b));
    bindTypeahead("owner", owners.map((title) => ({ title, abbr: "" })));
  }).catch(() => {});
  if (!existing) {
    const year = (caseItem?.request_date || "").slice(0, 4) || new Date().getFullYear();
    api("/api/next-dfr?year=" + year).then((next) => { if ($("dfr")) $("dfr").value = next.evidence_number; }).catch(() => {});
  }
}

function typeFields(kind, item = {}) {
  return typeFieldsBase(kind, item) + keptFields(kind, item);
}
// NEW-99 (1.0.23): a value stored in a field this device type's form has no box for (an IMEI on a memory card, made by
// an import or an older version) is still shown and editable under "Also on record", so saving never drops it.
const KEPT_FIELDS = { imei: ["imei", "IMEI"], phone_number: ["phoneNumber", "Phone number"], carrier: ["carrier", "Carrier"], iccid: ["iccid", "ICCID"], os_version: ["os", "OS version"], serial: ["serial", "Serial"] };
function keptFields(kind, item = {}) {
  if (kind === "Etech" || !item || !item.id) return "";
  const html = typeFieldsBase(kind, item);
  const rows = Object.entries(KEPT_FIELDS).filter(([key, [id]]) => String(item[key] || "").trim() && !html.includes(`id="${id}"`))
    .map(([key, [id, label]]) => `<label>${label}<input id="${id}" value="${esc(item[key])}"></label>`);
  return rows.length ? `<div class="kept-fields" id="keptFields"><h3>Also on record</h3><p class="help">Not used for this device type, kept because it has a value. Clear a box to remove it.</p><div class="line-3">${rows.join("")}</div></div>` : "";
}
function typeFieldsBase(kind, item = {}) {
  const color = `<label>Color<input id="color" value="${esc(item.color || "")}"></label>`;
  if (kind === "Etech") return `<div class="line-3">
    <label>Make<input id="make" value="${esc(item.make || "")}"></label>
    <label>Model<input id="model" value="${esc(item.model || "")}"></label>
    <label>Color<input id="color" value="${esc(item.color || "")}"></label>
  </div>
  <div class="line-3">
    <label>Phone number<input id="phoneNumber" value="${esc(item.phone_number || "")}"></label>
    <label>Serial number<input id="serial" value="${esc(item.serial || "")}"></label>
    <label>IMEI<input id="imei" value="${esc(item.imei || "")}"></label>
  </div>
  <div class="vol-line">
    <div class="vol-pair">
      <label>Device capacity<input id="volume" value="${esc(item.volume || "")}"></label>
      <label>Scale<select id="scale">${options(["GB", "TB", "MB"], item.scale || "GB")}</select></label>
    </div>
    <label>Display name<input id="display" value="${esc(item.display_name || "")}"></label>
    <label>Account identifier<input id="account" value="${esc(item.account_identifier || "")}"></label>
  </div>
  <div class="line-3">
    <label>Carrier<input id="carrier" value="${esc(item.carrier || "")}"></label>
    <label>OS version<input id="os" value="${esc(item.os_version || "")}"></label>
    <label>Airplane mode<select id="airplane">${options(["", "Yes", "No"], item.airplane_mode || "")}</select></label>
  </div>
  <div class="pair-line condition-line">
    <label>Password<input id="password" value="${esc(item.password || "")}"></label>
    <label>Brute force<select id="brute">${options(["", "Yes", "No"], item.brute_force || "")}</select></label>
    <label class="fit-label">Condition<select id="condition">${options(["", ...(state.boot.conditions || [])], item.device_condition || "")}</select></label>
  </div>
  <div class="card-line">
    <label>Memory card<select id="memory">${options(["", "Yes", "No"], item.memory_card || "")}</select></label>
    <span id="cardFields" class="card-extra ${item.memory_card === "Yes" ? "" : "hidden"}">
      <label>Card make<input id="cardMake" value="${esc(item.card_make || "")}"></label>
      <label>Card volume<input id="cardCapacity" value="${esc(item.card_capacity || "")}"></label>
      <label>Scale<select id="cardScale">${options(["GB", "TB", "MB"], item.card_scale || "GB")}</select></label>
    </span>
  </div>
  <div class="sim-line">
    <label>SIM card<select id="sim">${options(["", "Yes", "No"], item.sim_card || "")}</select></label>
    <label id="iccidField" class="${item.sim_card === "Yes" ? "" : "hidden"}">ICCID<input id="iccid" value="${esc(item.iccid || "")}"></label>
  </div>`;
  if (kind === "CPU") return `<div class="line-3">
    <label>Device type<select id="deviceType">${options(["Laptop", "Desktop", "Loose OS Hard Drive"], item.device_type || "Laptop")}</select></label>
    <label>Make<input id="make" value="${esc(item.make || "")}"></label>
    <label>Model<input id="model" value="${esc(item.model || "")}"></label>
  </div>
  <div class="line-4">
    <label>Color<input id="color" value="${esc(item.color || "")}"></label>
    <label>Serial<input id="serial" value="${esc(item.serial || "")}"></label>
    <label>OS version<input id="os" value="${esc(item.os_version || "")}"></label>
    <label>OS install date<input id="install" value="${esc(showDate(item.install_date || ""))}" placeholder="M/D/YYYY"></label>
  </div>
  <div class="pair-line half-line">
    <label>Password<input id="password" value="${esc(item.password || "")}"></label>
    <label>Examiner recovered it<select id="recovered">${options(["No", "Yes"], item.recovered || "No")}</select></label>
  </div>
  <h3>Hard drive</h3>
  <div class="line-3">
    <label>Drive make<input id="driveMake" value="${esc(item.drives?.[0]?.make || "")}"></label>
    <label>Drive model<input id="driveModel" value="${esc(item.drives?.[0]?.model || "")}"></label>
    <label>Drive serial<input id="driveSerial" value="${esc(item.drives?.[0]?.serial || "")}"></label>
  </div>
  <div class="drive-line">
    <div class="vol-pair">
      <label>Device capacity<input id="driveVolume" value="${esc(item.drives?.[0]?.volume || "")}"></label>
      <label>Scale<select id="driveScale">${options(["GB", "TB", "MB"], item.drives?.[0]?.scale || "GB")}</select></label>
    </div>
    <label>Encrypted<select id="encrypted">${options(["No", "Yes"], item.drives?.[0]?.encrypted || "No")}</select></label>
  </div>`;
  if (kind === "SW Data") return `<div class="line-3">
    <label>Warrant served date<input id="served" value="${esc(showDate(item.warrant_served || ""))}" placeholder="M/D/YYYY"></label>
    <label>Data returned date<input id="returned" value="${esc(showDate(item.data_returned || ""))}" placeholder="M/D/YYYY"></label>
    <label>Decryption password<input id="decrypt" value="${esc(item.decrypt_password || "")}"></label>
  </div>
  <div class="line-3">
    <label>Service provider<input id="provider" value="${esc(item.provider || "")}"></label>
    <label>Account identifier<input id="account" value="${esc(item.account_identifier || "")}"></label>
  </div>
  <div class="drive-line">
    <div class="vol-pair">
      <label>Volume<input id="volume" value="${esc(item.volume || "")}"></label>
      <label>Scale<select id="scale">${options(["GB", "TB", "MB"], item.scale || "GB")}</select></label>
    </div>
  </div>
  <div class="extract-paths sw-paths">
    <label>Original location<span class="inline"><input id="swOriginal" value="${esc(item.original_path || "")}"><button type="button" class="ghost" id="browseSwOriginal">Browse</button></span></label>
    <label>Working copy location<span class="inline"><input id="swWorking" value="${esc(item.working_path || "")}"><button type="button" class="ghost" id="browseSwWorking">Browse</button></span></label>
  </div>`;
  if (kind === "Storage Device") {
    // NEW-36: "Loose Hard Drive" is a Storage Device type now (the separate Loose Drive type is gone).
    const storageTypes = state.boot.storage_types || ["Loose Hard Drive", "External Hard Drive", "USB Flash Drive", "Memory Card", "Other"];
    const stored = item.device_type || "External Hard Drive";
    const isOther = stored && !storageTypes.includes(stored);
    return `<div class="line-3">
      <div class="device-type-line"><label>Device type<select id="deviceType">${options(storageTypes, isOther ? "Other" : stored)}</select></label>
      <label id="deviceOther" class="${isOther ? "" : "hidden"}">Other type<input id="deviceOtherText" value="${esc(isOther ? stored : "")}"></label></div>
      <label>Make<input id="make" value="${esc(item.make || "")}"></label>
      <label>Model<input id="model" value="${esc(item.model || "")}"></label>
    </div>
    <div class="storage-line">
      <label>Serial<input id="serial" value="${esc(item.serial || "")}"></label>
      <label>Color<input id="color" value="${esc(item.color || "")}"></label>
      <div class="vol-pair">
        <label>Device capacity<input id="volume" value="${esc(item.volume || "")}"></label>
        <label>Scale<select id="scale">${options(["GB", "TB", "MB"], item.scale || "GB")}</select></label>
      </div>
    </div>
    <div class="pair-line half-line">
      <label>Encrypted<select id="encrypted">${options(["No", "Yes"], item.encrypted || "No")}</select></label>
      <label>Password<input id="encryptPassword" value="${esc(item.encrypt_password || "")}"></label>
    </div>`;
  }
  return `<div class="grid-2">${kind === "Other" ? `<label>Other type<input id="otherType" value="${esc(item.other_type || item.device_type || "")}"></label>` : `<label>Device type<input id="deviceType" value="${esc(item.device_type || "")}"></label>`}
    ${color}
    <label>Make<input id="make" value="${esc(item.make || "")}"></label><label>Model<input id="model" value="${esc(item.model || "")}"></label>
    <label>Device capacity<input id="volume" value="${esc(item.volume || "")}"></label><label>Scale<select id="scale">${options(["GB", "TB", "MB"], item.scale || "GB")}</select></label>
    <label>Encrypted<select id="encrypted">${options(["No", "Yes"], item.encrypted || "No")}</select></label>
    <label>Password<input id="encryptPassword" value="${esc(item.encrypt_password || "")}"></label></div>`;
}

function collectEvidence(caseId) {
  const value = (id) => ($(id) || {}).value || "";
  const payload = {
    case_id: caseId, evidence_type: value("evidenceType"), evidence_number: value("dfr"),
    priority: value("evidencePriority"), owner: value("owner"), legal: value("legal"), warrant_limited: value("limited") || "No",
    warrant_start: value("wstart"), warrant_end: value("wend"), color: value("color"), make: value("make"), model: value("model"),
    phone_number: value("phoneNumber"), serial: value("serial"), imei: value("imei"), volume: value("volume"), scale: value("scale") || "GB",
    display_name: value("display"), account_identifier: value("account"), memory_card: value("memory"), card_make: value("cardMake"),
    card_capacity: value("cardCapacity"), card_scale: value("cardScale") || "GB", agency_number: value("agencyNumber"), sim_card: value("sim"), device_condition: value("condition"), iccid: value("iccid"), carrier: value("carrier"),
    os_version: value("os"), airplane_mode: value("airplane"), password: value("password"), brute_force: value("brute"),
    device_type: value("deviceType") === "Other" ? (value("deviceOtherText") || "Other") : value("deviceType"), install_date: value("install"), recovered: value("recovered") || "No", encrypted: value("encrypted") || "No",
    encrypt_password: value("encryptPassword"), provider: value("provider"), decrypt_password: value("decrypt"),
    warrant_served: value("served"), data_returned: value("returned"),
    other_type: value("otherType"), notes: value("notes"), drives: []
  };
  // NEW-67: SW Data's Original / Working copy locations (other types do not send them, so the desk keeps what is stored)
  if ($("swOriginal")) { payload.original_path = value("swOriginal"); payload.working_path = value("swWorking"); }
  // NEW-87: only send when the form has the box, so a leftover payload cannot clear it
  if ($("itemFormNoExtraction")) payload.no_extraction = $("itemFormNoExtraction").checked;
  // "Other" items have one description box; keep device_type in step for exports.
  if (payload.evidence_type === "Other") payload.device_type = payload.other_type;
  // Imported values for fields this evidence type has no box for.
  Object.entries(pendingImport).forEach(([key, incoming]) => {
    if (!$(IMPORT_FORM_IDS[key] || key) && incoming) payload[key] = incoming;
  });
  if (value("driveMake") || value("driveModel") || value("driveSerial")) {
    payload.drives = [{ make: value("driveMake"), model: value("driveModel"), serial: value("driveSerial"), volume: value("driveVolume"), scale: value("driveScale") || "GB", encrypted: value("encrypted") || "No", password: "" }];
  }
  return payload;
}

function bindExtraction(item) {
  $("browseOriginal").onclick = async () => {
    try { $("original").value = await browsePath("folder") || $("original").value; }
    catch (error) { alert(error.message); }
  };
  $("browseWorking").onclick = async () => {
    try { $("working").value = await browsePath("folder") || $("working").value; }
    catch (error) { alert(error.message); }
  };
  // NEW-36: after one Cellebrite PDF, offer the other one and say what it adds.
  const seenKinds = new Set();
  const OTHER_CELLEBRITE = {
    "Cellebrite Quick View": ["Cellebrite PDF", "That was the Cellebrite Quick View. Read the Extraction Summary PDF too?\n\nIt adds the UFED version, the extraction type, the extraction size and the passcode."],
    "Cellebrite PDF": ["Cellebrite Quick View", "That was the Cellebrite Extraction Summary. Read the Quick View PDF too?\n\nIt adds the carrier and ICCID (SIM), and fills the IMEI, phone number and account when the summary has none."],
  };
  const offerOther = (kind) => {
    const other = OTHER_CELLEBRITE[kind];
    if (!other || seenKinds.has(other[0])) return;
    if (confirm(other[1])) { $("acqFile").value = ""; $("acqFile").click(); }
  };
  $("acqFile").onchange = async () => {
    if (!$("acqFile").files[0]) return;
    let parsed;
    try {
      parsed = await upload("/api/acquisitions/import", $("acqFile").files[0]);
    } catch (error) {
      alert("Could not read that extraction file. " + error.message);
      $("acqFile").value = "";
      return;
    }
    if (parsed.note && !(parsed.fields || []).length) alert(parsed.note);
    if (parsed.kind) seenKinds.add(parsed.kind);
    const fields = (parsed.fields || []).filter((field) => field.id !== "extractionType");
    const pulledType = (parsed.fields || []).find((field) => field.id === "extractionType");
    if (pulledType) $("extractionType").value = pulledType.value || "";
    const formId = { volume: "acqVolume", scale: "acqScale" };
    const volume = fields.find((field) => field.id === "volume");
    const scale = fields.find((field) => field.id === "scale");
    const rest = fields.filter((field) => field.id !== "volume" && field.id !== "scale");
    const row = (field, index) => {
      // Compare with what is in the form now (typed or saved), so a typed value is never overwritten silently.
      const current = field.target === "extraction" ? formValue(formId[field.id] || field.id) : (formValue(IMPORT_FORM_IDS[field.key] || field.key) || item[field.key] || "");
      // Dates are shown M/D/YYYY like the rest of the desk (the parser returns ISO).
      const shown = /^\d{4}-\d{2}-\d{2}/.test(field.value || "") ? showDate(field.value) : (field.value || "");
      const conflict = current && shown && showDate(current) !== shown;
      return `<label class="import-row"><strong>${esc(field.label)}</strong><input id="imp_${index}" value="${esc(shown)}">${conflict ? `<span class="check-line"><input type="checkbox" id="keep_${index}" checked> Keep ${esc(current)}</span>` : ""}</label>`;
    };
    const volumeRow = volume ? `<div class="review-volume"><label>Extraction volume<input id="imp_volume" value="${esc(volume.value || "")}"></label><label>Scale<select id="imp_scale">${options(["GB", "TB", "MB"], scale?.value || "GB")}</select></label></div>` : "";
    $("reviewBody").innerHTML = `<p class="help">Change a value if it is wrong.</p>
      <div class="review-grid">${rest.map(row).join("")}${volumeRow}</div>`;
    $("review").classList.remove("hidden");
    $("reviewCancel").onclick = () => $("review").classList.add("hidden");
    $("reviewForm").onsubmit = async (event) => {
      event.preventDefault();
      rest.forEach((field, index) => {
        if ($("keep_" + index)?.checked) return;
        const incoming = formValue("imp_" + index);
        if (!incoming) return;
        const target = formId[field.id] || field.id;
        if (field.target === "extraction") {
          if ($(target)) $(target).value = incoming;
        } else {
          // Fill the form; nothing is saved until the examiner presses Save.
          const box = $(IMPORT_FORM_IDS[field.key] || field.key);
          if (box) box.value = incoming;
          else pendingImport[field.key] = incoming;
          if (field.key === "iccid" && $("sim")) {
            $("sim").value = "Yes";
            $("iccidField")?.classList.remove("hidden");
          }
        }
      });
      if ($("imp_volume")) {
        $("acqVolume").value = formValue("imp_volume");
        $("acqScale").value = formValue("imp_scale");
        // Device capacity is only filled when it is still empty; the extraction size is not the device size.
        if ($("volume") && !$("volume").value) {
          $("volume").value = formValue("imp_volume");
          if ($("scale")) $("scale").value = formValue("imp_scale");
        }
      }
      $("review").classList.add("hidden");
      offerOther(parsed.kind);
    };
  };
}

const MEDIA_PARENTS = ["Pictures", "Videos"];
const MEDIA_KINDS = ["Child Pornography", "Child Erotica", "Age Difficult"];

function examForm(item) {
  const exam = item.exam || {};
  const versions = exam.versions || {};
  const axiomOn = exam.proc_axiom || exam.proc_examine;
  const selected = new Set(exam.artifacts || []);
  let scan = { sources: exam.artifact_sources || {}, report_tags: exam.artifact_tags || {}, tag_counts: exam.artifact_counts || {} };
  // NEW-51: Pictures and Videos carry the Child Pornography / Child Erotica / Age Difficult sub-tags, as in the old
  // DFR Report Writer's artifact picker. Exams saved before 1.0.8 lost those ticks: tick the ones the AXIOM report had.
  if (!exam.media_subtags_saved) {
    MEDIA_PARENTS.forEach((parent) => {
      if (!selected.has(parent)) return;
      MEDIA_KINDS.forEach((kind) => { if ((exam.artifact_tags || {})[parent + " -- " + kind]) selected.add(parent + " -- " + kind); });
    });
  }
  const toolRow = (id, label, checked) => `<div class="tool-line"><label class="check-line"><input id="${id}" type="checkbox" ${checked ? "checked" : ""}> ${label}</label><input id="ver_${id}" placeholder="Version" value="${esc(versions[id] || "")}"></div>`;
  const artifactRow = (name) => {
    const row = `<label class="check-line"><input type="checkbox" data-artifact="${esc(name)}" ${selected.has(name) ? "checked" : ""}> ${esc(name)}</label>`;
    if (!MEDIA_PARENTS.includes(name)) return row;
    const counts = scan.tag_counts || {};
    return row + MEDIA_KINDS.map((kind) => {
      const sub = name + " -- " + kind;
      const labels = (scan.report_tags || {})[sub] || [];
      const count = labels.reduce((sum, label) => sum + (Number(counts[label]) || 0), 0);
      return `<label class="check-line artifact-sub"><input type="checkbox" data-artifact="${esc(sub)}" data-media-parent="${esc(name)}" ${selected.has(sub) ? "checked" : ""} ${selected.has(name) ? "" : "disabled"}> ${esc(kind)}${labels.length ? ` <span class="help">(tag ${esc(labels.join(", "))}${count ? ", " + count : ""})</span>` : ""}</label>`;
    }).join("");
  };
  const paintArtifacts = (names, categories) => {
    const groups = categories && Object.keys(categories).length ? categories : { "": names.filter((name) => !name.includes(" -- ")) };
    $("artifactList").innerHTML = Object.entries(groups).map(([category, items]) => `<div class="artifact-group">${category ? `<h4>${esc(category)}</h4>` : ""}
      ${items.map(artifactRow).join("")}</div>`).join("") || "<p class='help'>No artifacts yet. Read an Axiom report.</p>";
  };
  openModal("Forensic exam info", `${toolRow("axiom", "Axiom", axiomOn)}
    ${toolRow("cellebrite", "Cellebrite", exam.proc_cellebrite)}
    ${toolRow("griffeye", "Griffeye", exam.proc_griffeye)}
    ${toolRow("xways", "X-Ways", exam.proc_xways)}
    <div class="tool-line"><label class="check-line"><input id="other" type="checkbox" ${exam.other_name ? "checked" : ""}> Other</label>
      <input id="otherName" placeholder="Software name" value="${esc(exam.other_name || "")}">
      <input id="otherVersion" placeholder="Version" value="${esc(exam.other_version || "")}"></div>
    <h3>Axiom artifacts</h3>
    <div class="drop-zone axiom-drop" id="axiomDrop" tabindex="0" role="button" aria-label="Drop the AXIOM report here (Report.html or Export.xml), or press Enter to choose it">Drop the AXIOM report here (Report.html or Export.xml) to read it</div>
    <div class="row"><button type="button" class="ghost" id="readAxiom">Choose file</button>
      <button type="button" class="ghost" id="clearAxiom">Clear report</button></div>
    <p id="axiomNote" class="help">${exam.axiom_path ? esc(exam.axiom_path) : "Choose the Axiom HTML report or Export.xml. Found artifacts are checked from the Magnet guide."}</p>
    <div id="artifactList" class="custody-list"></div>
    <h3>Cellebrite artifacts</h3>
    <div class="drop-zone axiom-drop cellebrite-drop" id="cellebriteDrop" tabindex="0" role="button" aria-label="Drop the Cellebrite report here (.ufdr, report.xml, Excel, HTML or PDF), or press Enter to choose it">Drop the Cellebrite report here (.ufdr, report.xml, Excel, HTML or PDF) to read it</div>
    <div class="row"><button type="button" class="ghost" id="readCellebrite">Choose file</button>
      <button type="button" class="ghost" id="readCellebriteFolder">Choose folder</button>
      <button type="button" class="ghost" id="clearCellebrite">Clear report</button></div>
    <p id="cellebriteNote" class="help">${exam.cellebrite_path ? esc(exam.cellebrite_path) : CB_NOTE}</p>
    <div id="cellebriteList" class="custody-list cellebrite-list"></div>`, async () => {
    const chosen = [];
    const nextVersions = {};
    const versionParts = [];
    [["axiom", "Axiom"], ["cellebrite", "Cellebrite"], ["griffeye", "Griffeye"], ["xways", "X-Ways"]].forEach(([id, label]) => {
      if ($(id).checked) {
        chosen.push(label);
        nextVersions[id] = formValue("ver_" + id);
        if (nextVersions[id]) versionParts.push(nextVersions[id]);
      }
    });
    const otherName = $("other").checked ? formValue("otherName") : "";
    const otherVersion = $("other").checked ? formValue("otherVersion") : "";
    if (otherName) {
      chosen.push(otherName);
      if (otherVersion) versionParts.push(otherVersion);
    }
    item.exam = {
      software: chosen.join(", "),
      software_version: versionParts.join(", "),
      versions: nextVersions,
      other_name: otherName,
      other_version: otherVersion,
      proc_axiom: $("axiom").checked,
      proc_examine: $("axiom").checked,
      proc_cellebrite: $("cellebrite").checked,
      proc_griffeye: $("griffeye").checked,
      proc_xways: $("xways").checked,
      artifacts: [...document.querySelectorAll("[data-artifact]:checked")].filter((box) => !box.disabled).map((box) => box.dataset.artifact),
      media_subtags_saved: true,
      artifact_categories: exam.artifact_categories || scan.categories || {},
      artifact_sources: scan.sources || {},
      artifact_tags: scan.report_tags || {},
      artifact_counts: scan.tag_counts || {},
      axiom_path: exam.axiom_path || "",
      // NEW-76: Read Cellebrite report
      cellebrite_path: cb.path || "",
      cellebrite_format: cb.format || "",
      cellebrite_artifacts: [...document.querySelectorAll("[data-cb-artifact]:checked")].map((box) => box.dataset.cbArtifact),
      cellebrite_categories: cb.categories || {},
      cellebrite_counts: cb.counts || {},
      cellebrite_tags: cb.tags || {}
    };
    await send("/api/evidence/" + item.id, item, "PATCH");
    closeModal(); render();
  });
  paintArtifacts([...selected], exam.artifact_categories || {});
  // A sub-tag needs its Pictures / Videos parent: ticking one ticks the parent, unticking the parent clears them.
  $("artifactList").addEventListener("change", (event) => {
    const box = event.target;
    if (!box.dataset || !box.dataset.artifact) return;
    if (box.dataset.mediaParent) {
      const parent = document.querySelector(`[data-artifact="${box.dataset.mediaParent}"]:not([data-media-parent])`);
      if (box.checked && parent) parent.checked = true;
      return;
    }
    if (MEDIA_PARENTS.includes(box.dataset.artifact)) {
      document.querySelectorAll(`[data-media-parent="${box.dataset.artifact}"]`).forEach((sub) => {
        sub.disabled = !box.checked;
        if (!box.checked) sub.checked = false;
      });
    }
  });
  const clearReport = () => {
    exam.axiom_path = "";
    exam.artifact_categories = {};
    selected.clear();
    scan = { sources: {}, report_tags: {}, tag_counts: {}, categories: {} };
    $("axiom").checked = false;
    $("ver_axiom").value = "";
    $("axiomNote").textContent = "Choose the Axiom HTML report or Export.xml. Found artifacts are checked from the Magnet guide.";
    paintArtifacts([]);
  };
  $("clearAxiom").onclick = clearReport;
  // The same steps for Choose file and for a dropped report (NEW-65).
  const applyScan = (result, where) => {
    scan = result;
    selected.clear();
    [...(result.matched || []), ...(result.subtags || [])].forEach((name) => selected.add(name));
    exam.axiom_path = result.path || where;
    exam.artifact_categories = result.categories || {};
    if (result.version) {
      $("axiom").checked = true;
      $("ver_axiom").value = result.version;
    }
    $("axiomNote").textContent = `${selected.size} artifacts found${result.version ? " · Axiom " + result.version : ""} · ${exam.axiom_path}. Uncheck any you do not want in the report.`;
    paintArtifacts([...selected], result.categories || {});
  };
  $("readAxiom").onclick = async () => {
    try {
      const path = await browsePath("file");
      if (!path) return;
      applyScan(await send("/api/artifacts/scan", { path, evidence_type: item.evidence_type }), path);
    } catch (error) { alert(error.message); }
  };
  // NEW-65: drop the AXIOM report on the zone. One .html / .htm / .xml file from outside the page (Explorer); a drag
  // that starts in the page (a photo thumbnail, NEW-59) is ignored, and folders or several files get a plain message.
  const zone = $("axiomDrop");
  let reading = false;
  const outside = (event) => !pageDrag && [...(event.dataTransfer?.types || [])].includes("Files")
    && ![...(event.dataTransfer?.types || [])].some((type) => String(type).startsWith("application/x-dfr-"));
  ["dragenter", "dragover"].forEach((name) => zone.addEventListener(name, (event) => {
    if (!outside(event)) return;
    event.preventDefault();
    zone.classList.add("drag-over");
  }));
  ["dragleave", "dragend"].forEach((name) => zone.addEventListener(name, () => zone.classList.remove("drag-over")));
  zone.addEventListener("drop", async (event) => {
    event.preventDefault();
    zone.classList.remove("drag-over");
    const entries = [...(event.dataTransfer?.items || [])].map((entry) => entry.webkitGetAsEntry ? entry.webkitGetAsEntry() : null);
    const files = droppedFiles(event);
    if (!files.length || reading) return;
    if (files.length > 1) { alert("Drop one AXIOM report at a time (Report.html or Export.xml)."); return; }
    if (entries.some((entry) => entry && entry.isDirectory)) { alert("A folder cannot be read by dropping it. Drop the report's Report.html or Export.xml, or use Choose file to pick the export folder."); return; }
    const file = files[0];
    if (!/\.(html?|xml)$/i.test(file.name)) { alert(`${file.name} is not an AXIOM report. Drop the report's Report.html (or other .html) or its Export.xml.`); return; }
    reading = true;
    zone.classList.add("busy");
    $("axiomNote").textContent = `Reading ${file.name}…`;
    try {
      const response = await fetch("/api/artifacts/scan-file", { method: "POST", body: file, headers: {
        "Content-Type": "application/octet-stream", "X-DFR-Token": TOKEN, "X-Filename": encodeURIComponent(file.name), "X-Evidence-Type": encodeURIComponent(item.evidence_type || "") } });
      const result = await response.json().catch(() => ({ error: "The desk did not answer." }));
      if (!response.ok) throw new Error(result.error || "Could not read that report.");
      applyScan(result, file.name);
    } catch (error) {
      $("axiomNote").textContent = exam.axiom_path ? exam.axiom_path : "Choose the Axiom HTML report or Export.xml. Found artifacts are checked from the Magnet guide.";
      alert(error.message);
    } finally { reading = false; zone.classList.remove("busy"); }
  });
  zone.onclick = () => $("readAxiom").click();
  zone.onkeydown = (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); $("readAxiom").click(); } };
  // NEW-76: Read Cellebrite report, the same base functions as Read AXIOM report (drop zone, Choose file, Clear).
  const cb = { path: exam.cellebrite_path || "", format: exam.cellebrite_format || "", categories: exam.cellebrite_categories || {},
    counts: exam.cellebrite_counts || {}, tags: exam.cellebrite_tags || {} };
  const cbSelected = new Set(exam.cellebrite_artifacts || []);
  const paintCellebrite = () => {
    const groups = Object.keys(cb.categories || {}).length ? cb.categories : (cbSelected.size ? { "": [...cbSelected] } : {});
    $("cellebriteList").innerHTML = Object.entries(groups).map(([category, names]) => `<div class="artifact-group">${category ? `<h4>${esc(category)}</h4>` : ""}
      ${names.map((name) => {
        const count = (cb.counts || {})[name];
        const tags = Object.entries((cb.tags || {})[name] || {});
        return `<label class="check-line"><input type="checkbox" data-cb-artifact="${esc(name)}" ${cbSelected.has(name) ? "checked" : ""}> ${esc(name)}${count !== undefined ? ` <span class="help">(${esc(String(count))})</span>` : ""}</label>`
          + tags.map(([tag, n]) => `<div class="artifact-sub help cb-tag">Tag: ${esc(tag)} (${esc(String(n))})</div>`).join("");
      }).join("")}</div>`).join("") || "<p class='help'>No Cellebrite artifacts yet. Read a Cellebrite report.</p>";
  };
  paintCellebrite();
  $("cellebriteList").addEventListener("change", (event) => {
    const box = event.target;
    if (!box.dataset || !box.dataset.cbArtifact) return;
    if (box.checked) cbSelected.add(box.dataset.cbArtifact); else cbSelected.delete(box.dataset.cbArtifact);
  });
  const applyCellebrite = (result, where) => {
    Object.assign(cb, { path: result.path || where, format: result.format || "", categories: result.categories || {}, counts: result.counts || {}, tags: result.tags || {} });
    cbSelected.clear();
    (result.matched || []).forEach((name) => cbSelected.add(name));
    if (result.version) {
      $("cellebrite").checked = true;
      $("ver_cellebrite").value = result.version;
    } else if ((result.artifacts || []).length) {
      $("cellebrite").checked = true;
    }
    const found = (result.artifacts || []).length;
    const warn = (result.warnings || []).join(" ");
    $("cellebriteNote").textContent = `${found} artifact type${found === 1 ? "" : "s"} found${result.version ? " · Cellebrite " + result.version : ""} · ${result.format || "Cellebrite report"} · ${cb.path}.`
      + (found ? " Uncheck any you do not want in the report." : "") + (warn ? " " + warn : "");
    paintCellebrite();
  };
  $("clearCellebrite").onclick = () => {
    Object.assign(cb, { path: "", format: "", categories: {}, counts: {}, tags: {} });
    cbSelected.clear();
    $("cellebriteNote").textContent = CB_NOTE;
    paintCellebrite();
  };
  const readCellebritePath = async (kind) => {
    try {
      const path = await browsePath(kind);
      if (!path) return;
      $("cellebriteNote").textContent = "Reading the Cellebrite report…";
      applyCellebrite(await send("/api/cellebrite/scan", { path }), path);
    } catch (error) {
      $("cellebriteNote").textContent = cb.path || CB_NOTE;
      alert(error.message);
    }
  };
  $("readCellebrite").onclick = () => readCellebritePath("file");
  $("readCellebriteFolder").onclick = () => readCellebritePath("folder");
  const cbZone = $("cellebriteDrop");
  let cbReading = false;
  ["dragenter", "dragover"].forEach((name) => cbZone.addEventListener(name, (event) => {
    if (!outside(event)) return;
    event.preventDefault();
    cbZone.classList.add("drag-over");
  }));
  ["dragleave", "dragend"].forEach((name) => cbZone.addEventListener(name, () => cbZone.classList.remove("drag-over")));
  cbZone.addEventListener("drop", async (event) => {
    event.preventDefault();
    cbZone.classList.remove("drag-over");
    const entries = [...(event.dataTransfer?.items || [])].map((entry) => entry.webkitGetAsEntry ? entry.webkitGetAsEntry() : null);
    const files = droppedFiles(event);
    if (!files.length || cbReading) return;
    if (files.length > 1) { alert("Drop one Cellebrite report at a time (.ufdr, report.xml, Excel, HTML or PDF)."); return; }
    if (entries.some((entry) => entry && entry.isDirectory)) { alert("A folder cannot be read by dropping it. Use Choose folder to pick the portable case or report folder."); return; }
    const file = files[0];
    if (!CB_FILE.test(file.name)) { alert(`${file.name} is not a Cellebrite report. Drop a .ufdr, report.xml, Excel (.xlsx), HTML or PDF report.`); return; }
    cbReading = true;
    cbZone.classList.add("busy");
    $("cellebriteNote").textContent = `Reading ${file.name}…`;
    try {
      const response = await fetch("/api/cellebrite/scan-file", { method: "POST", body: file, headers: {
        "Content-Type": "application/octet-stream", "X-DFR-Token": TOKEN, "X-Filename": encodeURIComponent(file.name) } });
      const result = await response.json().catch(() => ({ error: "The desk did not answer." }));
      if (!response.ok) throw new Error(result.error || "Could not read that report.");
      applyCellebrite(result, file.name);
    } catch (error) {
      $("cellebriteNote").textContent = cb.path || CB_NOTE;
      alert(error.message);
    } finally { cbReading = false; cbZone.classList.remove("busy"); }
  });
  cbZone.onclick = () => $("readCellebrite").click();
  cbZone.onkeydown = (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); $("readCellebrite").click(); } };
}
const CB_NOTE = "Choose the Cellebrite report (.ufdr, report.xml, Excel, HTML or PDF from Physical Analyzer / Reader) or the portable case folder. The artifact types it lists are checked.";
const CB_FILE = /\.(ufdr|xml|xlsx|html?|pdf|ufd|ufdx|zip)$/i;

// NEW-43: true when a report would be written without any processing software for an item that was extracted.
const PROCESSING_TOOLS = ["axiom", "examine", "cellebrite", "griffeye", "xways"];
function missingProcessing(item, kind, noExtraction) {
  if (noExtraction || kind === "warrant") return false;
  const exam = item.exam || {};
  return !PROCESSING_TOOLS.some((name) => exam["proc_" + name]);
}
// NEW-55 (1.0.9): Write report requires processing software for Mobile, Computer and Storage reports unless 'No
// extraction was possible' is ticked (the desk refuses the same cases). The Warrant (SW Data) flow is not checked.
// NEW-56 (1.0.10): any processing software is enough; Mobile Full with only X-Ways writes its X-Ways paragraph.
function processingProblem(item, kind, noExtraction) {
  return missingProcessing(item, kind, noExtraction) ? "none" : "";
}
// NEW-54: the old program asked about additional extractions only after a Cellebrite extraction was loaded.
// Same rule as the report's extraction tool (report_engine._software_name): GrayKey first, then Cellebrite / UFED.
const isCellebrite = (acq) => { const name = (acq && acq.software) || ""; return !/gray ?key/i.test(name) && /cellebrite|ufed/i.test(name); };
function itemLabel(item) {
  return [item.evidence_number || "This item", item.owner, itemModel(item)].filter(Boolean).join(" · ");
}

// NEW-61: Write report could not use the custom report folder. Offer the vault default this once or another folder.
function reportFolderProblem(error, oneOff = false) {
  const html = `<p id="reportFolderWhy">${esc(error.message)}</p>
    <p>Nothing was saved. Save this report in the item's Reports folder in the vault this time, or choose another folder ${oneOff ? "for this report" : "for your reports (it is then used for the next reports too)"}.</p>`;
  return askChoice("Report folder not available", html, [
    { value: "vault", label: "Save to the vault this time", solid: true },
    { value: "choose", label: "Choose another folder" },
    { value: "", label: "Cancel" },
  ]);
}

async function reportForm(item, caseRow) {
  const catalog = await api("/api/reports/catalog");
  const kind = item.evidence_type === "SW Data" ? "warrant" : item.evidence_type === "CPU" ? "pc_full" : item.evidence_type === "Etech" ? "mobile_full" : "pc_portable";
  const official = {
    mobile_full: "DFR Mobile.docx",
    mobile_portable: "DFR Mobile.docx",
    pc_full: "DFR Computer.docx",
    pc_portable: "DFR Storage.docx",
    warrant: "DFR SW Return.docx",
  };
  // NEW-58: a template with PY_PHOTO1..4 boxes (Mobile / Computer / Storage; not SW Data) gets a second step,
  // 'Device photos', after the options; the report is written from there.
  const photoStep = reportPhotoStep(item);
  let pending = null;
  const photoSlotsOf = (name, flow) => flow !== "warrant" && Number((catalog.templates.find((row) => row.name === name) || {}).photo_slots || 0) > 0;
  const showStep = (step) => {
    $("reportStep1").classList.toggle("hidden", step !== 1);
    $("reportPrecheck").classList.add("hidden");
    $("reportStep2").classList.toggle("hidden", step !== 2);
    $("modalTitle").textContent = step === 2 ? "Write report: Device photos" : "Write report";
    $("modalExtra").classList.toggle("hidden", step !== 2);
    $("modalExtra").textContent = "Back";
    refreshNext();
    $("modalBody").scrollTop = 0;
  };
  const showPrecheck = (on) => {
    $("reportStep1").classList.toggle("hidden", on);
    $("reportPrecheck").classList.toggle("hidden", !on);
    $("reportStep2").classList.add("hidden");
    $("modalTitle").textContent = on ? "Write report: Check first" : "Write report";
    $("modalExtra").classList.toggle("hidden", !on);
    $("modalExtra").textContent = "Back";
    $("modalSave").textContent = "Write anyway";
    $("modalBody").scrollTop = 0;
  };
  const refreshNext = () => {
    if (!$("reportPrecheck").classList.contains("hidden")) { $("modalSave").textContent = "Write anyway"; return; }
    if (!$("reportStep2").classList.contains("hidden")) { $("modalSave").textContent = "Write report"; return; }
    $("modalSave").textContent = photoSlotsOf($("template").value, $("flow").value) ? "Next: Device photos" : "Save";
  };
  const writeIt = async (payload) => {
    let saved = null;
    let body = payload;
    while (!saved) {
      try {
        saved = await send("/api/reports/generate", body);
      } catch (error) {
        if (error.status === 409 && error.data && error.data.folder_unavailable) {
          // NEW-61: the custom report folder is missing or read-only (e.g. an offline network drive): never fail silently
          const pick = await reportFolderProblem(error, !!body.folder);
          if (pick === "vault") { body = { ...body, save_to: "vault" }; continue; }
          if (pick === "choose" && body.folder) {  // NEW-74: a folder chosen for this report only: choose again for this report
            const folder = await browsePath("vault-folder", { start: error.data.folder || "", title: "Choose the folder for this report" });
            if (folder) body = { ...body, folder };
            continue;
          }
          if (pick === "choose") {
            const folder = await browsePath("vault-folder", { start: error.data.folder || "", title: "Choose the folder for written reports" });
            if (folder) {
              try { state.boot.settings = await send("/api/settings/report-folder", { mode: "custom", folder }); }
              catch (problem) { alert(problem.message); }
            }
            continue;
          }
          return;  // Cancel: the Write report dialog stays open, nothing was saved
        }
        if (error.status !== 409 || body.overwrite || !confirm(error.message)) throw error;
        body = { ...body, overwrite: true };
      }
    }
    closeModal();
    if (saved.remembered && saved.settings) state.boot.settings = saved.settings;  // NEW-74: "Use this folder for all reports"
    render();  // NEW-87: the item's no_extraction flag (and any new report on the Files tab) is up to date
    const where = saved.location === "custom" ? ` in ${saved.folder}` + (saved.remembered ? "\n\nThis folder is now used for all reports (Settings > Vault > Report save location)." : "") : "";
    alert("Saved " + saved.filename + where + ((saved.warnings || []).length ? "\n\nCheck these before using the report:\n" + saved.warnings.join("\n") : ""));
  };
  openModal("Write report", `<div id="reportStep1" class="fields"><p>${esc(item.evidence_number)} · ${esc(item.owner)} · ${esc(itemModel(item))}</p>
    <label>Flow<select id="flow">
      <option value="mobile_full">Mobile Full</option><option value="mobile_portable">Mobile Portable</option>
      <option value="pc_portable">PC Portable</option>
      <option value="pc_full">PC Full</option><option value="warrant">Warrant</option>
    </select></label>
    <label>Template<select id="template">${catalog.templates.map((template) => `<option>${esc(template.name)}</option>`).join("")}</select></label>
    <label id="conditionRow" class="hidden">Device condition (the Mobile DFR needs it)<select id="reportCondition">${options(["", ...(state.boot.conditions || [])], item.device_condition || "")}</select></label>
    <label>File name<input id="reportName" value="${esc(reportFileName(item, caseRow))}"></label>
    <div class="report-where" id="reportWhereBox"><p class="help">Saved in <span id="reportWhere">${esc(reportsWhere())}</span></p>
      <div class="report-where-actions">
        <button class="ghost" id="changeReportFolder" type="button" title="Choose a different folder to save this report in">Change…</button>
        <button class="ghost hidden" id="resetReportFolder" type="button" title="Save this report where reports normally go (Settings > Vault > Report save location)">Use default</button>
      </div>
      <label class="check-line hidden" id="rememberFolderRow"><input type="checkbox" id="rememberFolder"> Use this folder for all reports</label></div>
    <label class="check-line"><input type="checkbox" id="noExtraction" ${item.no_extraction ? "checked" : ""}> No extraction was possible</label>
    <label class="check-line"><input type="checkbox" id="noEvidence"> No evidence of value was found</label>
    <label class="check-line" id="multiRow"><input type="checkbox" id="multipleExtractions" ${(item.acquisitions || []).filter(isCellebrite).length > 1 ? "checked" : ""}> Additional extractions were performed (Cellebrite)</label></div>
    <div id="reportPrecheck" class="hidden">
      <p>The following may be missing or incomplete for this report. These are warnings only; you can write the report anyway. Click a line to go to that field.</p>
      <ul class="precheck-list" id="precheckList"></ul>
    </div>
    <div id="reportStep2" class="hidden report-photos-step"></div>`, async (back) => {
    if (!$("reportStep2").classList.contains("hidden")) {
      if (back) { showStep(1); return; }
      await writeIt({ ...pending, photos: photoStep.ids() });
      return;
    }
    if (!$("reportPrecheck").classList.contains("hidden")) {
      if (back) { showPrecheck(false); return; }
      pending.prechecked = true;
      if (photoSlotsOf(pending.template, pending.kind)) {
        await photoStep.open();
        showStep(2);
        photoStep.focus();
        return;
      }
      await writeIt(pending);
      return;
    }
    const payload = { evidence_id: item.id, kind: formValue("flow"), template: formValue("template"), filename: formValue("reportName"), no_extraction: $("noExtraction").checked, no_evidence: $("noEvidence").checked };
    if (chosenFolder) { payload.folder = chosenFolder; payload.remember_folder = $("rememberFolder").checked; }  // NEW-74
    // NEW-51: the old DFR Report Writer asked "Were additional extractions performed?" for a Cellebrite extraction.
    if (!$("multiRow").classList.contains("hidden")) payload.multiple_extractions = $("multipleExtractions").checked;
    // NEW-36: the condition is not required when the item is saved, only here; it is saved on the item too.
    if (!$("conditionRow").classList.contains("hidden")) {
      if (!formValue("reportCondition")) throw new Error("Choose the device condition (Good, Scratched / Cracked, Severely Cracked or Not Working).");
      payload.condition = formValue("reportCondition");
    }
    // NEW-43 / NEW-55: the processing paragraphs (portable case and the like) follow the processing software ticked in
    // Forensic exam info. From 1.0.9 a Mobile, Computer or Storage report needs it unless 'No extraction was possible'
    // is ticked; the report is not written without it (not checked for the Warrant flow).
    const problem = processingProblem(item, payload.kind, payload.no_extraction);
    if (problem) {
      const why = `<p><b>${esc(itemLabel(item))}</b> has no processing software selected (Axiom / Examine, Cellebrite Physical Analyzer, Griffeye or X-Ways in <i>Forensic exam info</i>).</p>
        <p>The report's processing paragraphs, such as the portable case, depend on it. Select it in <i>Forensic exam info</i>, or tick <i>No extraction was possible</i>, then write the report.</p>`;
      const go = await askChoice("Processing software needed", why,
        [{ value: "", label: "Go back", solid: true }, { value: "exam", label: "Open Forensic exam info" }]);
      if (go === "exam") { closeModal(); examForm(item); }
      return;
    }
    // NEW-89: after hard rules, a checklist of missing or likely-wrong data. Write anyway continues.
    if (!payload.prechecked) {
      const check = await send("/api/reports/precheck", payload);
      const warnings = check.warnings || [];
      if (warnings.length) {
        pending = payload;
        $("precheckList").innerHTML = warnings.map((row) => `<li><button type="button" class="ghost" data-precheck="${esc(row.jump || "")}" data-field="${esc(row.field || "")}">${esc(row.message)}</button></li>`).join("");
        $("precheckList").querySelectorAll("[data-precheck]").forEach((button) => button.onclick = () => {
          applyCaseJump({ target: button.dataset.precheck, field: button.dataset.field, caseId: caseRow?.id || item.case_id, itemId: item.id }, { case: caseRow, evidence: [item] }, true);
        });
        showPrecheck(true);
        return;
      }
    }
    if (photoSlotsOf(payload.template, payload.kind)) {
      pending = payload;
      await photoStep.open();
      showStep(2);
      photoStep.focus();
      return;
    }
    await writeIt(payload);
  });
  // NEW-42: the default template is the one whose file name has the flow's type word (Mobile / Computer / Storage /
  // SW Data or SW Return), the one last used for that type first (the desk works it out: catalog.defaults). Changing the
  // Flow picks again, unless a template was chosen by hand in this dialog; then that choice is kept.
  let chosenByHand = false;
  $("template").addEventListener("change", () => { chosenByHand = true; refreshNext(); });
  // NEW-74: Change... picks a folder for this report (the same desk folder picker and check as Settings > Vault >
  // Report save location, NEW-61); Use default goes back; "Use this folder for all reports" also saves it as the setting.
  let chosenFolder = "";
  const showWhere = () => {
    $("reportWhere").textContent = chosenFolder ? `${chosenFolder} (chosen for this report)` : reportsWhere();
    $("reportWhere").title = chosenFolder || "";
    $("resetReportFolder").classList.toggle("hidden", !chosenFolder);
    $("rememberFolderRow").classList.toggle("hidden", !chosenFolder);
    if (!chosenFolder) $("rememberFolder").checked = false;
  };
  // NEW-79 (1.0.15): no Open folder here; the item panel's Open > Reports and the case's Open folder stay.
  $("changeReportFolder").onclick = async () => {
    try {
      const current = state.boot.settings || {};
      const picked = await browsePath("vault-folder", { start: chosenFolder || current.report_folder || current.vault_path || "", title: "Choose the folder for this report" });
      if (!picked) return;
      chosenFolder = (await send("/api/reports/check-folder", { folder: picked })).folder;
      showWhere();
    } catch (error) { alert(error.message); }
  };
  $("resetReportFolder").onclick = () => { chosenFolder = ""; showWhere(); };
  const pickTemplate = () => {
    if (chosenByHand) return;
    const preferred = (catalog.defaults || {})[$("flow").value] || official[$("flow").value];
    if (preferred && [...$("template").options].some((option) => option.value === preferred)) $("template").value = preferred;
  };
  const askCondition = () => $("conditionRow").classList.toggle("hidden", !(item.evidence_type === "Etech" && !item.device_condition && $("flow").value.startsWith("mobile")));
  $("flow").value = kind;
  // NEW-54: only for Cellebrite extractions; ticked by default when the item has more than one Cellebrite extraction.
  // NEW-68: every extraction is written now, so the question is asked when the item has any Cellebrite extraction
  // (it changes only the Cellebrite paragraph; a GrayKey extraction keeps its own).
  const hasCellebrite = (item.acquisitions || []).some(isCellebrite);
  const askMultiple = () => $("multiRow").classList.toggle("hidden", !($("flow").value.startsWith("mobile") && hasCellebrite));
  $("flow").onchange = () => { pickTemplate(); askCondition(); askMultiple(); refreshNext(); };
  pickTemplate();
  askCondition();
  askMultiple();
  refreshNext();
}

// NEW-57: Add photos works like the Files tab: drop several photos on the box or use Choose files; each is uploaded to
// the item's Photos folder in turn (progress shown), then the item opens with its refreshed thumbnails. Only pictures
// are photos (the NEW-46 types, HEIC included: kept and listed, with a file icon when it cannot be previewed).
const PHOTO_ACCEPT = "image/*," + IMAGE_EXTS.map((ext) => "." + ext).join(",");
async function uploadItemPhotos(id, list, progress, extraHeaders = {}) {
  const chosen = [...(list || [])].filter((file) => file && file.size !== undefined);
  const added = [], failed = [];
  for (const [index, file] of chosen.entries()) {
    if (!isImageFile(file.name)) { failed.push(`${file.name}: not a picture (JPEG, PNG, HEIC, GIF, BMP, WebP or TIFF)`); continue; }
    if (progress) progress(`Adding ${index + 1} of ${chosen.length}: ${file.name}`);
    try { added.push(await upload("/api/evidence/" + id + "/photos", file, extraHeaders)); }
    catch (error) { failed.push(`${file.name}: ${error.message}`); }
  }
  return { added, failed, total: chosen.length };
}
// NEW-60: the Photos gallery of an evidence item (the camera button and 'Photos (N)' open it). Thumbnails (click for
// the full-size viewer), download / rename / Show in Explorer / remove under each, and the NEW-57 drop zone and
// Choose files to add several photos at once. Its own dialog: Esc or Close shuts it and focus goes back to the button.
function photoGallery(item, opener) {
  if (!item) return;
  closePhotoGallery();
  const box = document.createElement("div");
  box.id = "photoGallery";
  box.className = "modal photo-gallery";
  box.innerHTML = `<div class="sheet gallery-sheet" role="dialog" aria-modal="true" aria-labelledby="galleryTitle">
    <h2 id="galleryTitle">Photos: ${esc(itemLabel(item))}</h2>
    <div class="sheet-body">
      <div class="drop-zone photo-drop" id="photoDrop" tabindex="0" role="button" aria-label="Drop photos here, or press Enter to choose photos to add to this item">Drop photos here to add them to this item</div>
      <div class="photo-pick-line"><button type="button" class="solid icon-text" id="photoChoose">${ICON_UPLOAD}<span>Choose files</span></button>
        <input id="photo" type="file" multiple accept="${PHOTO_ACCEPT}" class="hidden" aria-hidden="true" tabindex="-1">
        <span class="help" id="photoProgress" role="status" aria-live="polite">You can add several photos at once. They are saved unchanged under their own names.</span></div>
      <p id="galleryError" class="error modal-error hidden" role="alert"></p>
      <div id="galleryGrid"></div>
    </div>
    <div class="row end sheet-footer"><button type="button" class="solid" id="galleryClose">Close</button></div></div>`;
  document.body.appendChild(box);
  let photos = item.photos || [];
  let busy = false;
  const error = (text) => { const line = $("galleryError"); line.textContent = text; line.classList.toggle("hidden", !text); };
  const paint = () => {
    const pictures = photos.filter((file) => isImageFile(file.filename) && !file.missing);
    $("galleryTitle").textContent = `Photos (${photos.length}): ${itemLabel(item)}`;
    $("galleryGrid").innerHTML = photos.length ? `<div class="thumb-grid" id="itemPhotos">${photos.map((file) => thumbTile(file, pictures.indexOf(file))).join("")}</div>`
      : '<p class="help" id="itemPhotos">No photos yet. Drop photos above or use Choose files.</p>';
    bindFileActions($("galleryGrid"), photos);
  };
  const reload = async () => {
    if (!document.getElementById("photoGallery")) return;
    const fresh = await api(`/api/evidence/${item.id}/report-photos`);
    photos = fresh.photos || [];
    item.photos = photos;
    paint();
    // a removed or renamed photo's button is gone after the repaint: keep the keyboard inside the gallery
    const open = document.getElementById("photoGallery");
    if (open && !open.contains(document.activeElement) && $("modal").classList.contains("hidden")) $("photoDrop").focus();
  };
  galleryRefresh = reload;
  const sendAll = async (list) => {
    if (busy || !list || !list.length) return;
    busy = true;
    error("");
    const result = await uploadItemPhotos(item.id, list, (text) => { $("photoProgress").textContent = text; });
    busy = false;
    const fresh = result.added.filter((photo) => !photo.reused);
    const known = result.added.filter((photo) => photo.reused).map((photo) => `${photo.filename}: already on this item, not added again`);
    $("photoProgress").textContent = fresh.length ? `Added ${fresh.length} of ${result.total} photo${result.total === 1 ? "" : "s"}.` : "No new photos were added.";
    const problems = [...result.failed, ...known];
    if (problems.length) error("Some files were not added:\n" + problems.join("\n"));
    await reload();
    state.expandedId = item.id;
    render();
  };
  $("photoChoose").onclick = () => $("photo").click();
  $("photo").onchange = () => { const files = [...$("photo").files]; $("photo").value = ""; sendAll(files); };
  const zone = $("photoDrop");
  ["dragenter", "dragover"].forEach((name) => zone.addEventListener(name, (event) => { event.preventDefault(); if (!pageDrag) zone.classList.add("drag-over"); }));
  ["dragleave", "dragend"].forEach((name) => zone.addEventListener(name, () => zone.classList.remove("drag-over")));
  zone.addEventListener("drop", (event) => { event.preventDefault(); zone.classList.remove("drag-over"); sendAll(droppedFiles(event)); });
  zone.onclick = () => $("photo").click();
  zone.onkeydown = (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); $("photo").click(); } };
  $("galleryClose").onclick = closePhotoGallery;
  box.addEventListener("mousedown", (event) => { if (event.target === box) closePhotoGallery(); });
  box.addEventListener("keydown", (event) => {
    if (event.key === "Escape") { event.preventDefault(); closePhotoGallery(); return; }
    if (event.key !== "Tab") return;  // keep Tab inside the gallery
    const stops = [...box.querySelectorAll('a[href], button:not([disabled]), [tabindex="0"]')].filter((el) => el.offsetParent);
    if (!stops.length) return;
    const first = stops[0], last = stops[stops.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  });
  box.dataset.item = String(item.id);
  // the list is repainted after an upload, so the button is found again by its selector
  photoGallery.opener = opener && opener.id ? `#${opener.id}` : `[data-photo="${item.id}"]`;
  paint();
  zone.focus();
}
// Esc also closes the gallery when the focus fell outside it (e.g. onto the page after a dialog), unless a dialog or
// the photo viewer is on top (they handle Esc themselves)
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || event.defaultPrevented) return;  // the viewer / a list already handled this Esc
  const box = document.getElementById("photoGallery");
  if (!box || box.contains(event.target) || !$("modal").classList.contains("hidden") || document.getElementById("lightbox")) return;
  event.preventDefault();
  closePhotoGallery();
});
function closePhotoGallery() {
  const box = document.getElementById("photoGallery");
  if (!box) return;
  box.remove();
  galleryRefresh = null;
  const opener = photoGallery.opener;
  photoGallery.opener = null;
  if (!opener) return;
  // NEW-93: while the item panel is open the row's camera button is hidden; focus goes to the panel's Photos button then
  const el = document.querySelector(opener);
  if (el && el.offsetParent) el.focus(); else ($("itemPhotosBtn") || el)?.focus();
}

// NEW-58: the Write report 'Device photos' step. Four boxes in a 2x2 grid, as on page 3 of the report (PY_PHOTO1 top
// left, 2 top right, 3 bottom left, 4 bottom right). The item's photos are shown below: drag one into a box, or select
// it (click / Enter) to put it in the next empty box. A box also takes a picture file dropped from Explorer or chosen
// with Browse: it is saved full size to the item's folder as a normal item photo (an identical photo already on the
// item is reused). Photos can be dragged between boxes (swapped), moved with the arrow buttons, or removed. Empty boxes
// stay blank in the report; no captions. The choice is remembered per item when the report is written.
function reportPhotoStep(item) {
  let slots = [null, null, null, null];
  let tray = [];
  let heic = false;
  let loaded = false;
  let changed = false;
  let target = null;
  const isHeic = (photo) => ["heic", "heif"].includes(fileExt(photo && photo.filename));
  const blocked = (photo) => isHeic(photo) && !heic;
  const heicText = (name) => `${name} is a HEIC photo. This computer can't convert HEIC photos, so it can't be placed in the report. Save it as a JPEG (for example with the Windows Photos app) and add that instead.`;
  const status = (text) => { const line = $("photoStepStatus"); if (line) line.textContent = text; };
  const where = (photo) => slots.findIndex((slot) => slot && photo && slot.id === photo.id);
  const slotHtml = (photo, i) => photo ? `<div class="photo-slot filled" data-slot="${i}" draggable="true" role="group" aria-label="Box ${i + 1}: ${esc(photo.filename)}">
      <div class="slot-pic">${thumbImg(photo)}</div>
      <div class="slot-bar"><span class="slot-name" title="${esc(photo.filename)}">${i + 1}. ${esc(photo.filename)}</span>
        <button type="button" class="slot-btn" data-slot-move="${i}" data-dir="-1" ${i === 0 ? "disabled" : ""} aria-label="Move ${esc(photo.filename)} to box ${i}" title="Move to box ${i}">◀</button>
        <button type="button" class="slot-btn" data-slot-move="${i}" data-dir="1" ${i === 3 ? "disabled" : ""} aria-label="Move ${esc(photo.filename)} to box ${i + 2}" title="Move to box ${i + 2}">▶</button>
        <button type="button" class="slot-btn" data-slot-remove="${i}" aria-label="Remove ${esc(photo.filename)} from box ${i + 1}" title="Remove from the report">✕</button></div></div>`
    : `<div class="photo-slot empty" data-slot="${i}" role="group" aria-label="Box ${i + 1}: empty">
      <span class="slot-num">Box ${i + 1}</span><span class="help">Drag a photo here, drop a file, or</span>
      <button type="button" class="ghost" data-slot-browse="${i}" aria-label="Browse for a photo for box ${i + 1}">Browse…</button></div>`;
  const trayHtml = (photo) => {
    const box = where(photo);
    const label = blocked(photo) ? heicText(photo.filename) : box >= 0 ? `${photo.filename} (in box ${box + 1})` : `Put ${photo.filename} in the next empty box`;
    return `<button type="button" class="tray-photo${box >= 0 ? " placed" : ""}${blocked(photo) ? " blocked" : ""}" data-tray="${photo.id}" draggable="${blocked(photo) ? "false" : "true"}" ${blocked(photo) ? 'aria-disabled="true"' : ""} aria-label="${esc(label)}" title="${esc(label)}">
      ${thumbImg(photo)}<span class="tray-name">${esc(photo.filename)}</span>${box >= 0 ? `<b class="tray-box">Box ${box + 1}</b>` : ""}</button>`;
  };
  const paint = (focus) => {
    const root = $("reportStep2");
    root.innerHTML = `<p class="help">Page 3 of the report has four photo boxes. Drag a photo of this item into a box, or select a photo to put it in the next empty box. You can also drop a picture file on a box or use Browse: new pictures are saved to this item's folder. Photos are turned upright and scaled to fit; empty boxes stay blank.</p>
      <div class="photo-slots" id="photoSlots">${slots.map(slotHtml).join("")}</div>
      <div class="photo-tray-head"><em>This item's photos</em>
        <button type="button" class="ghost icon-text" id="photoStepAdd">${ICON_UPLOAD}<span>Add photos…</span></button>
        <span class="help" id="photoStepStatus" role="status" aria-live="polite"></span></div>
      <div class="photo-tray" id="photoTray">${tray.length ? tray.map(trayHtml).join("") : `<p class="help">This item has no photos yet. Drop pictures on the boxes or use Add photos.</p>`}</div>
      <input type="file" id="slotFile" class="hidden" multiple accept="${PHOTO_ACCEPT}" aria-hidden="true" tabindex="-1">`;
    bind();
    if (focus) root.querySelector(focus)?.focus();
  };
  const place = (photo, i, focus) => {
    if (!photo) return;
    if (blocked(photo)) { status(heicText(photo.filename)); return; }
    const from = where(photo);
    if (from === i) return;
    if (from >= 0) slots[from] = slots[i];
    slots[i] = photo;
    paint(focus);
    status(`${photo.filename} is in box ${i + 1}.`);
  };
  const swap = (a, b, focus) => {
    if (a === b || a < 0 || b < 0 || a > 3 || b > 3) return;
    [slots[a], slots[b]] = [slots[b], slots[a]];
    paint(focus);
  };
  const addFiles = async (list, start) => {
    const files = [...(list || [])];
    const problems = [];
    const usable = [];
    for (const file of files) {
      if (!isImageFile(file.name)) problems.push(`${file.name}: not a picture (JPEG, PNG, HEIC, GIF, BMP, WebP or TIFF)`);
      else if (!heic && ["heic", "heif"].includes(fileExt(file.name))) problems.push(heicText(file.name));
      else usable.push(file);
    }
    // the box it was dropped on (its photo is replaced), then the empty boxes after it, then any other empty box
    const targets = [];
    if (start !== null && start !== undefined) targets.push(start);
    for (let k = 0; k < 4; k++) { const j = ((start ?? 0) + k) % 4; if (!slots[j] && !targets.includes(j)) targets.push(j); }
    const take = usable.slice(0, targets.length);
    usable.slice(targets.length).forEach((file) => problems.push(`${file.name}: not added, all four boxes have a photo`));
    const result = await uploadItemPhotos(item.id, take, status, { "X-Reuse-Same": "1" });
    result.failed.forEach((text) => problems.push(text));
    result.added.forEach((photo, k) => {
      if (!photo.reused) changed = true;
      if (!tray.some((row) => row.id === photo.id)) tray.push(photo);
      const known = tray.find((row) => row.id === photo.id);
      const from = where(known);
      const to = targets[k];
      if (from >= 0 && from !== to) slots[from] = slots[to];
      slots[to] = known;
    });
    paint();
    status(result.added.length ? `Added ${result.added.length} photo${result.added.length === 1 ? "" : "s"}${result.added.some((photo) => !photo.reused) ? " (saved to this item's folder)" : ""}.` : "");
    showModalError(problems.length ? "Some files were not placed:\n" + problems.join("\n") : "");
  };
  const dragData = (event, kind, value) => {
    event.dataTransfer.setData("application/x-dfr-" + kind, String(value));
    event.dataTransfer.setData("text/plain", String(value));
    event.dataTransfer.effectAllowed = "move";
  };
  const bind = () => {
    const root = $("reportStep2");
    root.querySelectorAll("[data-tray]").forEach((button) => {
      const photo = tray.find((row) => String(row.id) === button.dataset.tray);
      button.onclick = () => {
        if (blocked(photo)) { status(heicText(photo.filename)); return; }
        const box = where(photo);
        if (box >= 0) { status(`${photo.filename} is already in box ${box + 1}. Drag it to another box or use the arrows to move it.`); return; }
        const free = slots.findIndex((slot) => !slot);
        if (free < 0) { status("All four boxes have a photo. Remove one first, or drag this photo onto a box to replace its photo."); return; }
        place(photo, free, `[data-tray="${photo.id}"]`);
      };
      button.addEventListener("dragstart", (event) => { if (blocked(photo)) { event.preventDefault(); return; } dragData(event, "photo", photo.id); });
    });
    root.querySelectorAll("[data-slot]").forEach((box) => {
      const i = Number(box.dataset.slot);
      box.addEventListener("dragstart", (event) => { if (slots[i]) dragData(event, "slot", i); });
      ["dragenter", "dragover"].forEach((name) => box.addEventListener(name, (event) => { event.preventDefault(); box.classList.add("drag-over"); }));
      ["dragleave", "dragend"].forEach((name) => box.addEventListener(name, () => box.classList.remove("drag-over")));
      box.addEventListener("drop", async (event) => {
        event.preventDefault();
        box.classList.remove("drag-over");
        const data = event.dataTransfer;
        // NEW-59: a photo or box dragged in the page is placed by its id (the original file is used for the report);
        // only files dragged in from outside the page are uploaded
        const from = data.getData("application/x-dfr-slot");
        if (from !== "") { swap(Number(from), i); return; }
        const id = data.getData("application/x-dfr-photo");
        if (id) { place(tray.find((row) => String(row.id) === id), i); return; }
        const files = droppedFiles(event);
        if (files.length) await addFiles(files, i);
      });
    });
    root.querySelectorAll("[data-slot-move]").forEach((button) => {
      button.onclick = () => {
        const i = Number(button.dataset.slotMove), to = i + Number(button.dataset.dir);
        swap(i, to, `[data-slot="${to}"] [data-slot-move][data-dir="${button.dataset.dir}"]:not([disabled]), [data-slot="${to}"] [data-slot-remove]`);
      };
    });
    root.querySelectorAll("[data-slot-remove]").forEach((button) => {
      button.onclick = () => {
        const i = Number(button.dataset.slotRemove);
        const name = slots[i] && slots[i].filename;
        slots[i] = null;
        paint(`[data-slot-browse="${i}"]`);
        status(`${name} removed from box ${i + 1}; the box will be blank.`);
      };
    });
    root.querySelectorAll("[data-slot-browse]").forEach((button) => {
      button.onclick = () => { target = Number(button.dataset.slotBrowse); $("slotFile").click(); };
    });
    $("photoStepAdd").onclick = () => { target = null; $("slotFile").click(); };
    $("slotFile").onchange = async () => { const files = [...$("slotFile").files]; $("slotFile").value = ""; await addFiles(files, target); };
    const trayBox = $("photoTray");
    ["dragenter", "dragover"].forEach((name) => trayBox.addEventListener(name, (event) => { if ([...event.dataTransfer.types].includes("application/x-dfr-slot")) event.preventDefault(); }));
    trayBox.addEventListener("drop", (event) => {  // a box's photo dragged back to the photos list is taken out of the report
      const from = event.dataTransfer.getData("application/x-dfr-slot");
      if (from === "") return;
      event.preventDefault();
      slots[Number(from)] = null;
      paint();
    });
  };
  return {
    async open() {
      if (!loaded) {
        const saved = await api(`/api/evidence/${item.id}/report-photos`);
        tray = (saved.photos || []).filter((photo) => !photo.missing);
        heic = Boolean(saved.heic);
        slots = [0, 1, 2, 3].map((i) => { const last = (saved.slots || [])[i]; const id = last && typeof last === "object" ? last.id : last; return tray.find((photo) => photo.id === id) || null; });
        loaded = true;
      }
      paint();
    },
    focus() {  // after the step is shown: a hidden element can't take focus
      const root = $("reportStep2");
      (root.querySelector("[data-tray]:not([aria-disabled])") || root.querySelector("[data-slot-browse]"))?.focus();
    },
    ids: () => slots.map((photo) => (photo ? photo.id : null)),
    changed: () => changed,
  };
}

function custodyForm(items) {
  const list = items || [];
  openModal("Record custody", `<div class="custody-list">${list.map((item) => `<label class="check-line"><input type="checkbox" data-custody="${item.id}" ${state.selected.has(item.id) ? "checked" : ""}> ${esc(item.evidence_number)} - ${esc(item.owner || "No owner")} ${esc(item.model || item.make || "")}</label>`).join("") || "<p class='help'>No evidence on this case.</p>"}</div>
    <div class="custody-line"><label class="action-fit">Action<select id="action">${options(["Intake", "Transfer", "Release", "Return"], "Transfer")}</select></label><label class="date-fit">Date<input id="at" placeholder="M/D/YYYY"></label></div>
    <div class="custody-parties">
      <label>From name<input id="fromPerson" autocomplete="off"></label><label>To name<input id="toPerson" autocomplete="off"></label>
      <label>From agency<input id="fromAgency" autocomplete="off"></label><label>To agency<input id="toAgency" autocomplete="off"></label>
    </div>
    <label>Notes<textarea id="notes"></textarea></label>`, async () => {
    const ids = [...document.querySelectorAll("[data-custody]:checked")].map((box) => Number(box.dataset.custody));
    if (!ids.length) return alert("Select at least one evidence item.");
    await send("/api/custody", { evidence_ids: ids, action: formValue("action"), from_person: formValue("fromPerson"), from_agency: formValue("fromAgency"), to_person: formValue("toPerson"), to_agency: formValue("toAgency"), at: formValue("at"), notes: formValue("notes") });
    closeModal(); render();
  });
  // NEW-40: From / To name suggest the saved contacts (agency, email, phone shown beside the name). Picking one fills
  // the name and, when the contact has one, the matching agency (still editable). A free name is kept as typed; custody
  // entries never create contacts.
  const contacts = state.boot.contacts || [];
  [["fromPerson", "fromAgency"], ["toPerson", "toAgency"]].forEach(([person, agency]) => bindContactTypeahead($(person), contacts, (row) => {
    $(person).value = row.name || "";
    if ((row.agency || "").trim()) $(agency).value = row.agency;
  }));
  bindTypeahead("fromAgency", agencyRows());
  bindTypeahead("toAgency", agencyRows());
  fitAllSelects($("modalBody"));
}

function custodyParty(name, agency) {
  if (!name && !agency) return "<span class='help'>-</span>";
  return [name ? esc(name) : "", agency ? `<span class="help">${esc(agency)}</span>` : ""].filter(Boolean).join("<br>");
}

// Chain of custody tab: every custody event per item, oldest first, with printing to PDF.
function paintCustody(detail) {
  if (state.custodyCase !== detail.case.id) state.custodyPicked = new Set();
  state.custodyCase = detail.case.id;
  const picked = state.custodyPicked;
  const items = detail.evidence;
  // NEW-64: SW Data shows its provider / account where devices show make / model (itemModel)
  const describe = (item) => [item.evidence_type === "Other" && item.other_type ? item.other_type : item.evidence_type, itemModel(item), item.owner ? "Owner: " + item.owner : item.evidence_type === "SW Data" && detail.case.suspect_name ? "Suspect: " + detail.case.suspect_name : ""].filter(Boolean).join(" · ");  // NEW-72
  $("casePane").innerHTML = `<div class="toolbar custody-tools">
      <label class="check-line"><input type="checkbox" id="custodyAll" ${items.length && items.every((item) => picked.has(item.id)) ? "checked" : ""}> Select all</label>
      <span class="push">
        <label class="check-line"><input type="checkbox" id="custodySave" ${state.custodySave === false ? "" : "checked"}> Save a copy to the case folder</label>
        <button class="solid icon-text" id="printSelected">${downloadLabel("Print selected")}</button>
        <button class="solid icon-text" id="printAll">${downloadLabel("Print all items")}</button>
      </span>
    </div>
    ${state.boot.settings.custody_pdf_note ? `<p class="custody-missing" id="custodyMissing" role="alert">${esc(state.boot.settings.custody_pdf_note)}</p>` : ""}
    <div class="custody-history">${items.map((item) => {
      const events = item.custody || [];
      const ids = [["DFR", item.evidence_number], ["Agency #", item.agency_number], ["Serial", item.serial], ["IMEI", item.imei]].filter((pair) => pair[1]).map((pair) => `${pair[0]}: ${esc(pair[1])}`).join(" · ");
      return `<section class="custody-item" data-custody-item="${item.id}">
        <label class="check-line custody-head"><input type="checkbox" data-custody-pick="${item.id}" ${picked.has(item.id) ? "checked" : ""}> <strong>${esc(item.evidence_number)}</strong> <span class="help">${esc(describe(item))}</span></label>
        <div class="help custody-ids">${ids}</div>
        ${events.length ? `<table class="custody-table"><thead><tr><th>Date</th><th>Action</th><th>From</th><th>To</th><th>Notes</th></tr></thead><tbody>
          ${events.map((event) => `<tr><td>${esc(showDate(event.at))}</td><td>${esc(event.action)}</td><td>${custodyParty(event.from_person, event.from_agency)}</td><td>${custodyParty(event.to_person, event.to_agency)}</td><td class="custody-notes">${esc(event.notes)}</td></tr>`).join("")}
        </tbody></table>` : `<p class="help custody-empty">No custody events recorded</p>`}
      </section>`;
    }).join("") || "<p class='help'>No evidence on this case.</p>"}</div>`;
  const sync = () => { $("custodyAll").checked = items.length > 0 && items.every((item) => picked.has(item.id)); };
  $("casePane").querySelectorAll("[data-custody-pick]").forEach((box) => box.onchange = () => {
    box.checked ? picked.add(Number(box.dataset.custodyPick)) : picked.delete(Number(box.dataset.custodyPick));
    sync();
  });
  $("custodyAll").onchange = () => {
    items.forEach((item) => $("custodyAll").checked ? picked.add(item.id) : picked.delete(item.id));
    $("casePane").querySelectorAll("[data-custody-pick]").forEach((box) => { box.checked = $("custodyAll").checked; });
  };
  $("custodySave").onchange = () => { state.custodySave = $("custodySave").checked; };
  const print = (ids) => previewCustody(detail, ids);
  $("printSelected").onclick = () => {
    const ids = items.map((item) => item.id).filter((id) => picked.has(id));
    if (!ids.length) return alert("Select at least one evidence item, or use Print all items.");
    return print(ids);
  };
  $("printAll").onclick = () => items.length ? print([]) : alert("This case has no evidence items.");
}

// NEW-85: Print selected / Print all first show an in-app preview of the exact custody PDF. Cancel does not
// save a copy to the case folder. Print uses the browser print dialog on that preview; Save (and Print with the
// save-copy box ticked) copies the already-generated export, not a newly built PDF.
async function previewCustody(detail, ids) {
  let saved;
  try {
    saved = await send("/api/custody/report", { case_id: detail.case.id, evidence_ids: ids, save_copy: false });
  } catch (error) {
    showToast(error.message);
    return alert(error.message);
  }
  const inline = `/api/download?name=${encodeURIComponent(saved.filename)}&inline=1`;
  $("modal").classList.add("pdf-preview");
  openModal("Print preview — Chain of custody",
    `<iframe class="pdf-preview-frame" id="custodyPreview" title="Chain of custody preview" src="${esc(inline)}"></iframe>
     <label class="check-line"><input type="checkbox" id="previewSaveCopy" ${state.custodySave === false ? "" : "checked"}> Save a copy to the case folder</label>
     <p class="help">This is the document that will be printed. Cancel closes the preview without saving a copy to the case folder.</p>`,
    async () => {
      const wantSave = $("previewSaveCopy").checked;
      state.custodySave = wantSave;
      if ($("custodySave")) $("custodySave").checked = wantSave;
      const frame = $("custodyPreview");
      const printNow = () => {
        try { frame.contentWindow.focus(); frame.contentWindow.print(); }
        catch (error) { location.href = saved.download; }
      };
      if (wantSave) {
        const out = await send("/api/custody/report", { case_id: detail.case.id, evidence_ids: ids, save_copy: true, copy_from: saved.filename });
        if (out.saved) showToast("Saved a copy to " + out.saved);
      }
      printNow();
    }, true);
  $("modalSave").textContent = "Print";
  $("modalExtra").textContent = "Save";
  $("modalExtra").onclick = async () => {
    showModalError("");
    try {
      const out = await send("/api/custody/report", { case_id: detail.case.id, evidence_ids: ids, save_copy: true, copy_from: saved.filename });
      if (out.saved) showToast("Saved a copy to " + out.saved);
      state.custodySave = true;
      if ($("custodySave")) $("custodySave").checked = true;
      closeModal();
    } catch (error) {
      showModalError(error.message || String(error));
    }
  };
  $("previewSaveCopy").onchange = () => { state.custodySave = $("previewSaveCopy").checked; };
}

async function fprForm(items) {
  const list = items || [];
  openModal("Fill FPR", `<label>FPR template<input id="fprFile" type="file" accept=".xlsx"></label>
    <p>This fills from evidence exams. Case number, crime, city, and request date come from the related case. Owner comes from the exam, so two owners on one case become two FPR records.</p>
    <div class="choice-line">
      <label class="check-line"><input type="radio" name="scope" value="all" checked> All DFR records</label>
      <label class="check-line"><input type="radio" name="scope" value="selected"> Select</label>
    </div>
    <div id="fprPick" class="hidden">${list.map((item) => `<label class="check-line"><input type="checkbox" data-fpr="${item.id}" ${state.selected.has(item.id) ? "checked" : ""}> ${esc(item.evidence_number)} · ${esc(item.owner || "No owner")} · ${esc(item.evidence_type)}</label>`).join("") || "<p class='help'>No evidence exams.</p>"}</div>`, async () => {
    const file = $("fprFile").files[0];
    if (!file) return alert("Choose the FPR template file.");
    const selected = document.querySelector("input[name=scope]:checked").value === "selected";
    const ids = selected ? [...document.querySelectorAll("[data-fpr]:checked")].map((box) => Number(box.dataset.fpr)) : [];
    if (selected && !ids.length) return alert("Select at least one exam.");
    const saved = await api("/api/export/fpr", { method: "POST", headers: { "Content-Type": "application/octet-stream", "X-Filename": encodeURIComponent(file.name), "X-Evidence-Ids": ids.join(",") }, body: await file.arrayBuffer() });
    location.href = saved.download;
    if ((saved.notes || []).length) alert("FPR filled with notes:\n\n" + saved.notes.join("\n"));
    closeModal();
  });
  document.querySelectorAll("input[name=scope]").forEach((input) => input.onchange = () => {
    $("fprPick").classList.toggle("hidden", document.querySelector("input[name=scope]:checked").value !== "selected");
  });
}

// Checked rows within what is on screen; with nothing checked, everything on screen.
function scopedIds(items) {
  const shown = items.map((item) => item.id);
  const picked = shown.filter((id) => state.selected.has(id));
  return picked.length ? picked : shown;
}

async function exportWorkbook(path, ids) {
  if (!ids.length) return alert("There are no DFR records to export.");
  const saved = await send(path, { evidence_ids: ids });
  location.href = saved.download;
}

async function renderEvidence(view, current = () => true) {
  $("kicker").textContent = "Evidence";
  $("title").textContent = "Evidence";
  const items = await api("/api/evidence");
  if (!current()) return;
  const years = [...new Set(items.map((item) => String(item.year)))];
  const filters = state.evidenceFilters || { status: "Open" };
  const selected = (id, value) => filters[id] === value ? "selected" : "";
  view.innerHTML = `<div class="toolbar filters">
    <select id="year"><option value="">Year</option>${years.map((year) => `<option ${selected("year", year)}>${year}</option>`).join("")}</select>
    <select id="type"><option value="">Type</option>${options(state.boot.types, filters.type || "")}</select>
    <select id="status"><option value="">All</option><option value="Open" ${selected("status", "Open")}>Open</option><option value="Complete" ${selected("status", "Complete")}>Complete</option></select>
    <select id="priority"><option value="">Priority</option>${options(state.boot.priorities, filters.priority || "")}</select>
    <select id="role"><option value="">Role</option>${options(state.boot.roles, filters.role || "")}</select>
    <select id="icac"><option value="">All ICAC statuses</option><option ${selected("icac", "ICAC")}>ICAC</option><option ${selected("icac", "Non-ICAC")}>Non-ICAC</option></select>
    <span class="push"><button class="solid" id="fillFpr">Fill FPR</button><button class="solid icon-text" id="exportDfr">${downloadLabel("Export DFR")}</button></span>
  </div><div class="dfr-scroll"><table class="evidence-table" id="evidenceTable"><tbody id="rows"></tbody></table></div>`;
  let visible = [];
  const sort = state.evidenceSort || (state.evidenceSort = { key: "dfr", dir: -1 });
  const paint = () => {
    state.evidenceFilters = { year: $("year").value, type: $("type").value, status: $("status").value, priority: $("priority").value, role: $("role").value, icac: $("icac").value };
    const rows = items.filter((item) => {
      if ($("year").value && String(item.year) !== $("year").value) return false;
      if ($("type").value && item.evidence_type !== $("type").value) return false;
      if ($("status").value && item.status !== $("status").value) return false;
      if ($("priority").value && item.priority !== $("priority").value) return false;
      if ($("role").value && item.examiner_role !== $("role").value) return false;
      if ($("icac").value === "ICAC" && item.icac !== "Yes") return false;
      if ($("icac").value === "Non-ICAC" && item.icac === "Yes") return false;
      return true;
    });
    visible = sortEvidence(rows, sort);
    $("evidenceTable").querySelector("thead")?.remove();
    $("evidenceTable").insertAdjacentHTML("afterbegin", evidenceHead(["dfr", "owner", "model", "type", "role", "status", "priority"], sort));
    bindEvidenceSort($("evidenceTable"), sort, paint);
    $("rows").innerHTML = visible.map((item) => evidenceRow(item, true, false, true)).join("");
    bindEvidence({ evidence: items });
    if (state.expandedId) showItem(items.find((item) => item.id === state.expandedId));
  };
  view.querySelectorAll("select").forEach((input) => input.onchange = paint);
  $("fillFpr").onclick = () => fprForm(items);
  $("exportDfr").onclick = () => exportWorkbook("/api/export/dfr", scopedIds(visible));
  paint();
  fitFilters(view);
}

async function renderSettings(view, current = () => true) {
  if (!current()) return;
  $("kicker").textContent = "Settings";
  $("title").textContent = "Settings";
  const pages = ["examiner", "vault", "backup", "templates", "titles", "contacts", "casetemplates", "agencies", "providers", "paragraphs", "about"];
  if (!pages.includes(state.settingsPage)) state.settingsPage = state.settingsPage === "officers" ? "contacts" : "examiner";  // NEW-40: Officers tab removed
  const labels = { examiner: "Examiner", vault: "Vault", backup: "Backup", templates: "Templates", titles: "Titles", contacts: "Contacts", casetemplates: "Case templates", agencies: "Agencies", providers: "Providers", paragraphs: "Paragraphs", about: "About" };
  view.innerHTML = `<div class="settings"><nav>${pages.map((page) => `<button class="tab ${page === state.settingsPage ? "active" : ""}" data-page="${page}">${labels[page]}</button>`).join("")}</nav><div id="settingsPage" class="card"></div></div>`;
  view.querySelectorAll("[data-page]").forEach((button) => button.onclick = () => { rememberScreen(); state.settingsPage = button.dataset.page; render(); });
  const page = $("settingsPage");
  const settings = state.boot.settings;
  if (state.settingsPage === "examiner") {
    page.innerHTML = `<div class="stack"><div class="grid-3"><label>Title<input id="examinerTitle" value="${esc(settings.examiner_title || "")}"></label>
      <label>Examiner Name<input id="name" value="${esc(settings.examiner_name)}"></label>
      <label>Initials<input id="initials" value="${esc(settings.initials)}"></label></div>
      <div class="grid-2"><label>Agency<input id="agency" value="${esc(settings.agency || "")}"></label>
      <label>Location<input id="location" value="${esc(settings.location)}"></label></div>
      <h3>DFR number format</h3>
      <div class="dfr-format"><label>Prefix<input id="dfrPrefix" value="${esc(settings.dfr_prefix || "DFR")}"></label>
      <label>Year<select id="dfrYear">${options(["Yes", "No"], settings.dfr_year || "Yes")}</select></label>
      <label>Hyphen<select id="dfrHyphen">${options(["Yes", "No"], settings.dfr_hyphen || "Yes")}</select></label>
      <label>Digits<select id="dfrDigits">${options(["2", "3", "4", "5"], settings.dfr_digits || "3")}</select></label>
      <label>Suffix<select id="dfrSuffix">${options(["initials", "none", "custom"], settings.dfr_suffix || "initials")}</select></label>
      <label id="customSuffix" class="${settings.dfr_suffix === "custom" ? "" : "hidden"}">Custom suffix<input id="dfrSuffixText" value="${esc(settings.dfr_suffix_text || "")}"></label></div>
      <p class="help" id="dfrExample">Example: ${esc(settings.dfr_example || "")}</p>
      <h3>Case number format</h3>
      <p class="help">Build the number a new case gets. Click a token to add it where the cursor is; type separators (such as - or _) anywhere. [year2]/[year4] is the request date's year, [seqN] is the case ID with N digits (zero-padded, counting up within the year). Existing cases keep their numbers, and each case folder is named from its case number.</p>
      <div class="case-format"><label class="case-template">Template<input id="caseTemplate" value="${esc(settings.case_template || "[year4][seq4][suffix]")}" spellcheck="false"></label>
      <label>Prefix<input id="casePrefix" value="${esc(settings.case_prefix || "")}"></label>
      <label>Suffix<input id="caseSuffix" value="${esc(settings.case_suffix ?? "NR")}"></label></div>
      <div class="token-row" id="caseTokens">${["[prefix]", "[year2]", "[year4]", "[seq3]", "[seq4]", "[seq5]", "[seq6]", "[suffix]", "-", "_"].map((token) => `<button type="button" class="ghost token-btn" data-case-token="${esc(token)}">${esc(token)}</button>`).join("")}<button type="button" class="ghost" id="caseTemplateReset">Default</button></div>
      <p class="help" id="caseExample">Example: ${esc(settings.case_example || "")}</p>
      <label>Logo<input id="logo" type="file" accept="image/*"></label>
      <label class="check-line"><input id="darkMode" type="checkbox" ${settings.theme === "dark" ? "checked" : ""}> Dark mode</label>
      <button class="solid" id="save">Save</button></div>`;
    const paintExample = () => {
      const year = new Date().getFullYear();
      const prefix = formValue("dfrPrefix");
      const hyphen = $("dfrHyphen").value === "Yes" ? "-" : "";
      const digits = Number($("dfrDigits").value) || 3;
      const suffix = $("dfrSuffix").value === "none" ? "" : $("dfrSuffix").value === "custom" ? formValue("dfrSuffixText") : formValue("initials");
      $("dfrExample").textContent = "Example: " + prefix + ($("dfrYear").value === "Yes" ? year : "") + hyphen + String(1).padStart(digits, "0") + suffix;
    };
    ["dfrPrefix", "dfrYear", "dfrHyphen", "dfrDigits", "dfrSuffix", "dfrSuffixText", "initials"].forEach((id) => { if ($(id)) $(id).oninput = $(id).onchange = paintExample; });
    $("dfrSuffix").onchange = () => { $("customSuffix").classList.toggle("hidden", $("dfrSuffix").value !== "custom"); paintExample(); };
    // NEW-36: case number template builder with a live example.
    const paintCaseExample = () => {
      const year = new Date().getFullYear();
      const text = formValue("caseTemplate").replace(/\[(prefix|suffix|year2|year4|seq3|seq4|seq5|seq6)\]/gi, (match, name) => {
        name = name.toLowerCase();
        if (name === "prefix") return formValue("casePrefix");
        if (name === "suffix") return formValue("caseSuffix");
        if (name === "year2") return String(year % 100).padStart(2, "0");
        if (name === "year4") return String(year);
        return "1".padStart(Number(name.slice(3)), "0");
      });
      const seqs = (formValue("caseTemplate").match(/\[seq[3-6]\]/gi) || []).length;
      $("caseExample").textContent = seqs === 1 ? "Example: " + text : "The template needs exactly one case ID token ([seq3] to [seq6]).";
    };
    ["caseTemplate", "casePrefix", "caseSuffix"].forEach((id) => $(id).oninput = paintCaseExample);
    $("caseTokens").querySelectorAll("[data-case-token]").forEach((button) => button.onclick = () => {
      const input = $("caseTemplate");
      const start = input.selectionStart ?? input.value.length, end = input.selectionEnd ?? input.value.length;
      input.value = input.value.slice(0, start) + button.dataset.caseToken + input.value.slice(end);
      input.focus();
      input.setSelectionRange(start + button.dataset.caseToken.length, start + button.dataset.caseToken.length);
      paintCaseExample();
    });
    $("caseTemplateReset").onclick = () => { $("caseTemplate").value = "[year4][seq4][suffix]"; $("casePrefix").value = ""; $("caseSuffix").value = "NR"; paintCaseExample(); };
    paintCaseExample();
    $("save").onclick = async () => {
      if ($("logo").files[0]) await upload("/api/logo", $("logo").files[0]);
      state.boot.settings = await send("/api/settings", { examiner_title: formValue("examinerTitle"), examiner_name: formValue("name"), initials: formValue("initials"), agency: formValue("agency"), location: formValue("location"), theme: $("darkMode").checked ? "dark" : "light", dfr_prefix: formValue("dfrPrefix"), dfr_year: formValue("dfrYear"), dfr_hyphen: formValue("dfrHyphen"), dfr_digits: formValue("dfrDigits"), dfr_suffix: formValue("dfrSuffix"), dfr_suffix_text: formValue("dfrSuffixText"), case_template: formValue("caseTemplate"), case_prefix: formValue("casePrefix"), case_suffix: formValue("caseSuffix") });
      paintBrand();
      applyTheme();
      paintExample();
    };
    bindTitleCombo("examinerTitle");
    bindTypeahead("agency", agencyRows());
  } else if (state.settingsPage === "vault") {
    page.innerHTML = `<div class="stack"><label>Vault folder<input id="vault" value="${esc(settings.vault_path)}"></label>
      <label>Vault name<input id="vaultName" value="${esc(settings.vault_name)}"></label>
      <button class="ghost" id="browse">Browse</button><button class="solid" id="move">Move vault</button>
      <h3 id="reportLocationTitle">Report save location</h3>
      <p class="help">Where Write report saves the DFR reports it writes. This is set for this computer only. Reports already written stay where they are, and the case still lists and opens them.</p>
      <div class="radio-stack" role="radiogroup" aria-labelledby="reportLocationTitle">
        <label class="check-line"><input type="radio" name="reportLocation" id="reportVault" value="vault" ${settings.report_location === "custom" ? "" : "checked"}> Default: the item's Reports folder in the vault (case folder &gt; item &gt; Reports)</label>
        <label class="check-line"><input type="radio" name="reportLocation" id="reportCustom" value="custom" ${settings.report_location === "custom" ? "checked" : ""}> Custom folder: every written report is saved in one folder</label></div>
      <label>Report folder<input id="reportFolder" value="${esc(settings.report_folder || "")}" autocomplete="off" placeholder="For example C:\\DFR Reports"></label>
      <div class="row"><button class="ghost" id="browseReports" type="button">Browse</button><button class="solid" id="useReports" type="button">Use this folder</button><button class="ghost icon-text" id="openReports" type="button" title="Open the folder reports are written to in Windows Explorer (the vault with the default)">${ICON_FOLDER}<span>Open folder</span></button></div>
      <p class="help" id="reportNote"></p></div>`;
    // NEW-61: report save location (Default = vault, or one custom folder); Browse uses the same folder window as the vault
    const reportNote = (saved) => {
      const current = state.boot.settings;
      $("reportNote").textContent = (saved ? "Saved. " : "") + (current.report_location === "custom"
        ? `Currently: every written report is saved in ${current.report_folder}. A name already used there gets ' (2)', nothing is replaced.`
        : "Currently: the default. Each report is saved in its item's Reports folder in the vault.");
      $("reportNote").classList.toggle("saved-note", Boolean(saved));
    };
    const useReportFolder = async (folder) => {
      try {
        state.boot.settings = await send("/api/settings/report-folder", { mode: "custom", folder });
        $("reportFolder").value = state.boot.settings.report_folder;
        $("reportCustom").checked = true;
        reportNote(true);
      } catch (error) {
        $("reportNote").textContent = error.message;
        $("reportNote").classList.remove("saved-note");
        $(state.boot.settings.report_location === "custom" ? "reportCustom" : "reportVault").checked = true;
      }
    };
    reportNote(false);
    $("reportVault").onchange = async () => {
      try { state.boot.settings = await send("/api/settings/report-folder", { mode: "vault" }); reportNote(true); }
      catch (error) { alert(error.message); }
    };
    $("reportCustom").onchange = () => {
      if (formValue("reportFolder")) { useReportFolder(formValue("reportFolder")); return; }
      $("reportNote").textContent = "Choose the folder with Browse (or type its full path and click Use this folder).";
      $("reportFolder").focus();
    };
    $("browseReports").onclick = async () => {
      try {
        const picked = await browsePath("vault-folder", { start: formValue("reportFolder") || settings.vault_path || "", title: "Choose the folder for written reports" });
        if (picked) await useReportFolder(picked);
      } catch (error) { alert(error.message); }
    };
    $("useReports").onclick = () => useReportFolder(formValue("reportFolder"));
    $("openReports").onclick = () => openFolder("/api/reports/open-folder");
    $("reportFolder").onkeydown = (event) => { if (event.key === "Enter") { event.preventDefault(); useReportFolder(formValue("reportFolder")); } };
    $("browse").onclick = async () => {
      try { $("vault").value = await browsePath("folder") || $("vault").value; } catch (error) { alert(error.message); }
    };
    $("move").onclick = async () => {
      await send("/api/settings", { vault_name: formValue("vaultName") });
      state.boot.settings = await send("/api/vault/move", { vault_path: formValue("vault") });
      renderSettings(view);
    };
    $("vaultName").onchange = async () => { state.boot.settings = await send("/api/settings", { vault_name: formValue("vaultName") }); };
  } else if (state.settingsPage === "backup") {
    page.innerHTML = `<div class="backup-stack"><button class="solid icon-text" id="downloadBackup">${downloadLabel("Download backup")}</button>
      <div class="backup-import"><input id="zip" type="file" accept=".zip"><button class="solid" id="import">Import backup</button></div>
      <p class="help" id="backupNote"></p>
      <p class="help">A backup is checked completely before anything changes. One that is not a DFR Manager backup, is damaged or comes from a newer version is refused, and your data stays as it is. Before a restore the desk keeps a copy of your current data in the data folder's backups folder.</p>
      <h3>Automatic backups</h3>
      <p class="help">The desk writes a backup of your current data to the data folder's Auto Backups folder when it starts (the previous state, before anything changes), about every 12 minutes if anything has changed, and when you quit. The 10 most recent backups are kept, plus the latest from each of the last 7 days. These are the same zip as Download backup, so they can be restored here.</p>
      <p class="help" id="autoBackupLatest">Latest automatic backup: ${esc(settings.last_background_backup || "None yet")}</p>
      <p class="help"><code id="autoBackupDir">${esc(settings.auto_backup_dir || "")}</code></p>
      <div class="row"><button class="ghost" id="openAutoBackups" type="button">Open Auto Backups folder</button></div>
      ${(settings.auto_backups || []).length ? `<table class="about-table auto-backups" id="autoBackupList"><thead><tr><th>Backup</th><th>When</th><th></th></tr></thead><tbody>
        ${(settings.auto_backups || []).map((row) => `<tr data-auto-backup="${esc(row.name)}"><td><code>${esc(row.name)}</code></td><td>${esc(row.at)}</td><td><button class="solid" type="button" data-restore-auto="${esc(row.name)}">Restore</button></td></tr>`).join("")}
      </tbody></table>` : `<p class="help" id="autoBackupEmpty">No automatic backups have been written yet.</p>`}
      <h3>Undo last restore</h3>
      <p class="help" id="undoInfo">${(settings.pre_restore_backups || []).length ? "Puts back your data as it was just before the last restore (" + esc(settings.pre_restore_backups[0]) + "). The data you have now is kept as another copy first." : "No restore has been made on this desk yet."}</p>
      <div class="row"><button class="ghost" id="undoRestore" type="button" ${(settings.pre_restore_backups || []).length ? "" : "disabled"}>Undo last restore</button></div>
      <h3>Stats file for your supervisor</h3>
      <p class="help">Writes one .dfrstats file with case counts for the Supervisor Hub: examiner, crime, request month, request agency, status, ICAC, completed CVIP count and device type/make/model/capacity (a search-warrant return sends only its service provider, never the account). Case and DFR numbers are included only so the hub can match updates. No names, notes, serials, passcodes, hashes, files or full dates.</p>
      <div class="row"><button class="solid icon-text" id="exportStats">${downloadLabel("Export stats file")}</button></div>
      <p class="help" id="statsNote"></p></div>`;
    $("exportStats").onclick = async () => {
      $("statsNote").textContent = "Writing stats file...";
      try {
        const out = await send("/api/stats-export", {});
        const link = document.createElement("a");
        link.href = out.download; link.download = out.filename; link.click();
        $("statsNote").textContent = "Saved " + out.filename + ". Give this file to your supervisor (USB or agency e-mail).";
      } catch (error) { $("statsNote").textContent = "Export failed: " + error.message; }
    };
    $("openAutoBackups").onclick = () => send("/api/backup/open-folder", {}).catch((error) => alert(error.message));
    page.querySelectorAll("[data-restore-auto]").forEach((button) => {
      button.onclick = async () => {
        const name = button.getAttribute("data-restore-auto");
        if (!confirm("Restore this automatic backup (" + name + ")? Your current data is saved as a safety copy first. The desk will reload.")) return;
        try {
          await send("/api/backup/restore-auto", { name });
          location.reload();
        } catch (error) { $("backupNote").textContent = "Restore refused: " + error.message; }
      };
    });
    $("downloadBackup").onclick = async () => {
      $("backupNote").textContent = "Preparing backup...";
      const response = await fetch("/api/backup?t=" + Date.now());
      if (!response.ok) {
        $("backupNote").textContent = "Backup failed.";
        return;
      }
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "DFR-Manager-backup-" + new Date().toISOString().slice(0, 10) + ".zip";
      link.click();
      URL.revokeObjectURL(url);
      $("backupNote").textContent = "Backup downloaded. Open the zip and confirm data/dfr_manager.db is larger than a few kilobytes before relying on it.";
    };
    $("import").onclick = async () => {
      if (!$("zip").files[0]) { $("backupNote").textContent = "Choose a backup zip first."; return; }
      try {
        await upload("/api/backup/import", $("zip").files[0]);
        location.reload();
      } catch (error) { $("backupNote").textContent = "Import refused: " + error.message; }
    };
    $("undoRestore").onclick = async () => {
      if (!confirm("Put back your data as it was before the last restore? The data you have now is kept as a copy first.")) return;
      try {
        await send("/api/backup/undo-restore", {});
        location.reload();
      } catch (error) { $("backupNote").textContent = "Undo failed: " + error.message; }
    };
  } else if (state.settingsPage === "about") {
    // NEW-30: version, data folder and offline updates
    page.innerHTML = `<div class="stack about-page"><table class="about-table"><tbody>
      <tr><th>Program</th><td id="aboutProduct"><img class="about-icon" src="/web/icon-64.png" alt=""> ${esc(settings.app_name || "DFR Manager")}</td></tr>
      <tr><th>Version</th><td id="aboutVersion">${esc(settings.app_version)}</td></tr>
      <tr><th>Data schema</th><td>${esc(settings.schema_version)}</td></tr>
      <tr><th>Data folder</th><td><code id="aboutData">${esc(settings.data_dir)}</code> <button class="ghost" id="openData" type="button">Open</button></td></tr>
      <tr><th>Program folder</th><td><code>${esc(settings.program_dir)}</code></td></tr>
      <tr><th>Last automatic backup</th><td>${esc(settings.last_auto_backup || "None yet (made before each upgrade)")}</td></tr></tbody></table>
      <p class="help">Your cases, settings, lists, logo and edited report wording are kept in the data folder, never in the program folder, so installing a new version cannot overwrite them. Before a new version changes the database it saves a backup in the data folder's backups folder.</p>
      <h3>Install update from file</h3>
      <p class="help">No internet needed. Choose the .dfrupdate file you were given. It is checked completely before anything changes, and only program files are replaced.</p>
      <div class="backup-import"><input id="updateFile" type="file" accept=".dfrupdate"><button class="solid" id="installUpdate">Install update</button></div>
      <p class="help" id="updateNote"></p></div>`;
    $("openData").onclick = () => send("/api/open-data-folder", {}).catch((error) => alert(error.message));
    $("installUpdate").onclick = async () => {
      if (!$("updateFile").files[0]) { $("updateNote").textContent = "Choose an update file first."; return; }
      $("updateNote").textContent = "Checking the update...";
      try {
        const out = await upload("/api/update", $("updateFile").files[0]);
        $("updateNote").textContent = out.message;
      } catch (error) { $("updateNote").textContent = "Update not installed: " + error.message; }
    };
  } else if (state.settingsPage === "templates") {
    const catalog = await api("/api/reports/catalog");
    page.innerHTML = `<div class="stack"><p class="help">Templates in the working folder. Add a Word file or remove one you no longer use.</p>
      <label>Templates folder<input id="templates" value="${esc(settings.templates_path || settings.templates_dir)}" autocomplete="off"></label>
      <div class="row"><button class="ghost" id="browseTemplates">Browse</button><button class="solid" id="useTemplates">Use this folder</button><button class="ghost" id="moveTemplates" title="Copy the templates of the current folder into the folder above, then use it">Copy templates there</button></div>
      <p class="help" id="templatesNote">Write report lists the Word templates in this folder. Use this folder switches to the folder above (the official templates it lacks are added); Copy templates there also copies your current templates into it first. The old folder is left as it is.</p>
      ${catalog.templates.some((item) => item.outdated) ? `<p class="custody-missing" id="templatesOutdated">${esc(catalog.templates.filter((item) => item.outdated).map((item) => item.name).join(", "))} ${catalog.templates.filter((item) => item.outdated).length === 1 ? "is an older copy" : "are older copies"} of the official template and miss the newer fields. Use Update official templates (your copy is kept beside it).</p>` : ""}
      <div class="list-editor"><select id="templateList" size="10">${catalog.templates.map((item) => `<option value="${esc(item.name)}">${esc(item.name)}${item.outdated ? " (outdated)" : ""}</option>`).join("")}</select>
        <div class="stack"><input id="templateFile" type="file" accept=".docx">
        <div class="row"><button class="solid" id="addTemplate">Add</button><button class="ghost" id="removeTemplate">Remove</button></div>
        <button class="ghost" id="updateOfficial" type="button">Update official templates</button>
        <p class="help">Puts the official DFR Mobile, Computer, Storage and SW Return templates that came with this version in the folder. A copy that differs is kept as "(previous date)".</p></div></div></div>`;
    $("updateOfficial").onclick = async () => {
      const out = await send("/api/templates/update-official", {});
      alert(out.replaced.length ? "Updated: " + out.replaced.join(", ") : "The official templates were already up to date.");
      renderSettings(view);
    };
    // NEW-47: the folder is saved by Use this folder / Copy templates there (or Enter); a changed but unsaved path is flagged
    const savedFolder = settings.templates_path || settings.templates_dir || "";
    const flagUnsaved = () => {
      const dirty = formValue("templates") !== savedFolder;
      $("templates").classList.toggle("unsaved", dirty);
      $("templatesNote").textContent = dirty ? "Not saved yet: click Use this folder (or Copy templates there) to switch to this folder."
        : "Write report lists the Word templates in this folder. Use this folder switches to the folder above (the official templates it lacks are added); Copy templates there also copies your current templates into it first. The old folder is left as it is.";
    };
    const applyFolder = async (copy) => {
      try {
        const out = await send("/api/templates/folder", { templates_path: formValue("templates"), copy });
        state.boot.settings = out;
        await renderSettings(view);
        const copied = copy && out.copied?.length ? ` Copied: ${out.copied.join(", ")}.` : "";
        const kept = copy && out.kept?.length ? ` Already there (kept): ${out.kept.join(", ")}.` : "";
        if ($("templatesNote")) { $("templatesNote").textContent = `Saved. Write report now uses the templates in ${out.templates_path}.${copied}${kept}`; $("templatesNote").classList.add("saved-note"); }
      } catch (error) { alert(error.message); }
    };
    $("templates").oninput = flagUnsaved;
    $("templates").onkeydown = (event) => { if (event.key === "Enter") { event.preventDefault(); applyFolder(false); } };
    $("browseTemplates").onclick = async () => {
      try {
        const picked = await browsePath("vault-folder", { start: formValue("templates") || savedFolder, title: "Choose the templates folder" });
        if (picked) { $("templates").value = picked; flagUnsaved(); }
      } catch (error) { alert(error.message); }
    };
    $("useTemplates").onclick = () => applyFolder(false);
    $("moveTemplates").onclick = () => applyFolder(true);
    $("addTemplate").onclick = async () => {
      if (!$("templateFile").files[0]) return alert("Choose a Word template.");
      await upload("/api/templates", $("templateFile").files[0]);
      renderSettings(view);
    };
    $("removeTemplate").onclick = async () => {
      const name = $("templateList").value;
      if (!name || !confirm("Remove " + name + "?")) return;
      try {
        await send("/api/templates/delete", { name });
        renderSettings(view);
      } catch (error) { alert(error.message); }
    };
  } else if (state.settingsPage === "titles") {
    const rows = titleRows();
    page.innerHTML = `<div class="list-editor"><select id="listValues" size="12">${rows.map((item) => `<option value="${esc(item.title)}">${esc(item.title)}</option>`).join("")}</select>
      <div class="stack"><label>Title<input id="listValue"></label><label>Abbreviation<input id="listAbbr"></label>
      <div class="row"><button type="button" class="solid" id="addValue">Add</button><button type="button" class="ghost" id="editValue">Edit</button><button type="button" class="ghost" id="removeValue">Remove</button></div>
      <p class="help">The abbreviation is used on the dashboard and case list. A title added from a case stays blank until you set it here.</p></div></div>`;
    $("listValues").onchange = () => {
      const row = rows.find((item) => item.title === $("listValues").value) || { title: "", abbr: "" };
      $("listValue").value = row.title;
      $("listAbbr").value = row.abbr;
    };
    const saveValues = async (next) => {
      state.boot.settings = await send("/api/settings", { titles: next });
      renderSettings(view);
    };
    $("addValue").onclick = () => saveValues([...rows, { title: formValue("listValue"), abbr: formValue("listAbbr") }]);
    $("editValue").onclick = () => saveValues(rows.map((item) => item.title === $("listValues").value ? { title: formValue("listValue"), abbr: formValue("listAbbr") } : item));
    $("removeValue").onclick = () => saveValues(rows.filter((item) => item.title !== $("listValues").value));
  } else if (state.settingsPage === "agencies") {
    const rows = agencyRows();
    page.innerHTML = `<div class="list-editor"><select id="listValues" size="12">${rows.map((item) => `<option value="${esc(item.title)}">${esc(item.title)}</option>`).join("")}</select>
      <div class="stack"><div class="row"><button type="button" class="solid" id="addValue">Add</button><button type="button" class="ghost" id="editValue">Edit</button><button type="button" class="ghost" id="removeValue">Remove</button></div>
      <p class="help">Add or edit opens a window for the name, abbreviation, and alternate names. Similar agencies can share one abbreviation.</p></div></div>`;
    const saveValues = async (next) => {
      try {
        state.boot.settings = await send("/api/settings", { agencies: next });
        closeModal();
        renderSettings(view);
      } catch (error) { alert(error.message); }
    };
    const agencyForm = (existing) => {
      const akas = [...(existing?.akas || [])];
      const paintAkas = () => {
        $("akaList").innerHTML = akas.map((name, index) => `<p class="aka-line"><span>${esc(name)}</span> <button type="button" class="ghost" data-aka="${index}">Remove</button></p>`).join("") || "<p class='help'>No alternate names.</p>";
        $("akaList").querySelectorAll("[data-aka]").forEach((button) => button.onclick = () => { akas.splice(Number(button.dataset.aka), 1); paintAkas(); });
      };
      openModal(existing ? "Edit agency" : "Add agency", `<label>Agency<input id="agencyName" value="${esc(existing?.title || "")}"></label>
        <label>Abbreviation<input id="agencyAbbr" value="${esc(existing?.abbr || "")}"></label>
        <label>Add aka<span class="inline"><input id="akaName"><button type="button" class="ghost" id="addAka">Add aka</button></span></label>
        <div id="akaList"></div>`, async () => {
        const title = formValue("agencyName");
        if (!title) return alert("Enter the agency name.");
        const next = { title, abbr: formValue("agencyAbbr"), akas };
        saveValues(existing ? rows.map((item) => item.title === existing.title ? next : item) : [...rows, next]);
      });
      $("addAka").onclick = () => {
        const name = formValue("akaName");
        if (name && !akas.some((item) => item.toLowerCase() === name.toLowerCase())) akas.push(name);
        $("akaName").value = "";
        paintAkas();
      };
      paintAkas();
    };
    $("addValue").onclick = () => agencyForm();
    $("editValue").onclick = () => {
      const row = rows.find((item) => item.title === $("listValues").value);
      if (!row) return alert("Select an agency first.");
      agencyForm(row);
    };
    $("removeValue").onclick = () => {
      if (!$("listValues").value) return alert("Select an agency first.");
      if (confirm("Remove this agency?")) saveValues(rows.filter((item) => item.title !== $("listValues").value));
    };
  } else if (state.settingsPage === "contacts") {
    // NEW-39: request officer contacts offered on the case form. Edit or delete one; cases are never changed by this.
    const rows = state.boot.contacts || [];
    const fields = [["contactTitle", "title", "Title"], ["contactName", "name", "Name"], ["contactAgency", "agency", "Agency"], ["contactEmail", "email", "Email"], ["contactPhone", "phone", "Phone"]];
    page.innerHTML = `<div class="list-editor"><select id="contactValues" size="12">${rows.map((row) => `<option value="${row.id}">${esc([row.title, row.name].filter(Boolean).join(" "))}${contactMeta(row) ? " — " + esc(contactMeta(row)) : ""}</option>`).join("")}</select>
      <div class="stack">${fields.map(([id, , label]) => `<label>${label}<input id="${id}"></label>`).join("")}
      <div class="row"><button type="button" class="solid" id="addContact">Add</button><button type="button" class="ghost" id="saveContact">Save changes</button><button type="button" class="ghost" id="deleteContact">Delete</button></div>
      <p class="help">Officers typed on a case are saved here and offered when you type a request officer name. Editing or deleting a contact never changes the officer details already saved on cases.</p></div></div>`;
    const selected = () => rows.find((row) => String(row.id) === $("contactValues").value);
    const body = () => Object.fromEntries(fields.map(([id, key]) => [key, formValue(id)]));
    const refresh = async () => { state.boot.contacts = await api("/api/contacts"); renderSettings(view); };
    $("contactValues").onchange = () => { const row = selected() || {}; fields.forEach(([id, key]) => { $(id).value = row[key] || ""; }); };
    $("addContact").onclick = async () => { await send("/api/contacts", body()); await refresh(); };
    $("saveContact").onclick = async () => {
      const row = selected();
      if (!row) return alert("Select a contact first.");
      await send("/api/contacts/" + row.id, body(), "PATCH");
      await refresh();
    };
    $("deleteContact").onclick = async () => {
      const row = selected();
      if (!row) return alert("Select a contact first.");
      if (!confirm(`Delete the contact ${row.name}? Cases keep the officer details they were saved with.`)) return;
      await send("/api/contacts/" + row.id, {}, "DELETE");
      await refresh();
    };
  } else if (state.settingsPage === "casetemplates") {
    // NEW-90: reusable case presets (no suspect, case number or dates).
    const rows = state.boot.case_templates || [];
    page.innerHTML = `<div class="list-editor"><select id="templateValues" size="12">${rows.map((row) => `<option value="${row.id}">${esc(row.name)}</option>`).join("")}</select>
      <div class="stack"><p class="help">A case template fills agency, offense type and city, role, priority, ICAC, request notes, request officer title, and defaults for new items (legal authority and pre-exam checklist). It never stores a suspect name, case number or dates.</p>
      <div class="row"><button type="button" class="solid" id="addCaseTemplate">Add</button><button type="button" class="ghost" id="editCaseTemplate">Edit</button><button type="button" class="ghost" id="deleteCaseTemplate">Delete</button></div></div></div>`;
    const selected = () => rows.find((row) => String(row.id) === $("templateValues").value);
    const refresh = async () => { state.boot.case_templates = await api("/api/case-templates"); renderSettings(view); };
    const templateForm = (existing) => {
      const list = existing?.checklist_platform === "apple" ? APPLE : existing?.checklist_platform === "android" ? ANDROID : [];
      const checked = new Set(existing?.checklist || []);
      openModal(existing ? "Edit case template" : "Add case template", `<label>Name<input id="tplName" value="${esc(existing?.name || "")}"></label>
        <div class="grid-2"><label>Role<select id="tplRole">${options(state.boot.roles, existing?.examiner_role || "Assisting")}</select></label>
        <label>Priority<select id="tplPriority">${options(state.boot.priorities, existing?.priority || "Normal")}</select></label></div>
        <div class="grid-2"><label>Crime<select id="tplCrime"><option value=""></option>${options(state.boot.crimes, existing?.crime || "")}</select></label>
        <label>ICAC<select id="tplIcac">${options(["No", "Yes"], existing?.icac || "No")}</select></label></div>
        <div class="grid-2"><label>Request agency<input id="tplAgency" value="${esc(existing?.request_agency || "")}"></label>
        <label>Offense city<input id="tplCity" value="${esc(existing?.request_city || "")}"></label></div>
        <div class="grid-2"><label>Request officer title<input id="tplOfficerTitle" value="${esc(existing?.request_officer_title || "")}"></label>
        <label>Legal (new items)<select id="tplLegal"><option value=""></option>${options(state.boot.legal, existing?.legal || "")}</select></label></div>
        <label>Exam request notes<textarea id="tplNotes">${esc(existing?.exam_notes || "")}</textarea></label>
        <label>Pre-exam checklist platform<select id="tplPlatform"><option value="">None</option><option value="android">Android</option><option value="apple">Apple</option></select></label>
        <div id="tplChecks"></div>`, async () => {
        const payload = {
          name: formValue("tplName"), examiner_role: formValue("tplRole"), priority: formValue("tplPriority"),
          crime: formValue("tplCrime"), icac: formValue("tplIcac"), request_agency: formValue("tplAgency"),
          request_city: formValue("tplCity"), request_officer_title: formValue("tplOfficerTitle"), legal: formValue("tplLegal"),
          exam_notes: formValue("tplNotes"), checklist_platform: formValue("tplPlatform"),
          checklist: [...document.querySelectorAll("#tplChecks input:checked")].map((box) => Number(box.dataset.index)),
        };
        if (existing) await send("/api/case-templates/" + existing.id, payload, "PATCH");
        else await send("/api/case-templates", payload);
        closeModal();
        await refresh();
      });
      $("tplPlatform").value = existing?.checklist_platform || "";
      const paintChecks = () => {
        const items = $("tplPlatform").value === "apple" ? APPLE : $("tplPlatform").value === "android" ? ANDROID : [];
        $("tplChecks").innerHTML = items.map((label, index) => `<label class="check-line"><input type="checkbox" data-index="${index}" ${checked.has(index) ? "checked" : ""}> ${esc(label)}</label>`).join("") || "<p class='help'>Choose Android or Apple to set default checklist answers for new items.</p>";
      };
      $("tplPlatform").onchange = () => { checked.clear(); paintChecks(); };
      paintChecks();
      bindTypeahead("tplAgency", agencyRows());
      bindTitleCombo("tplOfficerTitle", $("modalBody"));
    };
    $("addCaseTemplate").onclick = () => templateForm();
    $("editCaseTemplate").onclick = () => {
      const row = selected();
      if (!row) return alert("Select a case template first.");
      templateForm(row);
    };
    $("deleteCaseTemplate").onclick = async () => {
      const row = selected();
      if (!row) return alert("Select a case template first.");
      if (!confirm(`Delete the case template ${row.name}? Cases already started from it keep their data.`)) return;
      await send("/api/case-templates/" + row.id, {}, "DELETE");
      await refresh();
    };
  } else if (state.settingsPage === "providers") {
    const key = state.settingsPage;
    const values = settings[key] || [];
    page.innerHTML = `<div class="list-editor"><select id="listValues" size="12">${values.map((item) => `<option>${esc(item)}</option>`).join("")}</select>
      <div class="stack"><label>Value<input id="listValue"></label>
      <div class="row"><button type="button" class="solid" id="addValue">Add</button><button type="button" class="ghost" id="editValue">Edit</button><button type="button" class="ghost" id="removeValue">Remove</button></div>
      <p class="help">Select a value to edit or remove it. New providers typed on an item are added here and kept alphabetical.</p></div></div>`;
    $("listValues").onchange = () => { $("listValue").value = $("listValues").value; };
    const saveValues = async (next) => {
      state.boot.settings = await send("/api/settings", { [key]: next });
      renderSettings(view);
    };
    $("addValue").onclick = () => saveValues([...(settings[key] || []), formValue("listValue")]);
    $("editValue").onclick = () => {
      const selected = $("listValues").value;
      saveValues((settings[key] || []).map((item) => item === selected ? formValue("listValue") : item));
    };
    $("removeValue").onclick = () => saveValues((settings[key] || []).filter((item) => item !== $("listValues").value));
  } else {
    const catalog = await api("/api/reports/catalog");
    const groups = [
      { id: "mobile", label: "Mobile", kinds: ["mobile_full", "mobile_portable"] },
      { id: "computer", label: "Computer", kinds: ["pc_full", "pc_portable"] },
      { id: "warrant", label: "Warrant / SW", kinds: ["warrant"] },
    ];
    const labels = { mobile_full: "Mobile — Full Exam", mobile_portable: "Mobile — Portable Case", pc_full: "PC — Full Exam", pc_portable: "PC — Portable Case", warrant: "Warrant Data Returns" };
    page.innerHTML = `<div class="paragraph-editor">
      <div><label>Process<select id="process">${groups.map((group) => `<option value="${group.id}">${group.label}</option>`).join("")}</select></label>
        <label>Report type<select id="kind" size="4"></select></label>
        <label>Paragraph<select id="paragraph" size="16"></select></label></div>
      <div><h3 id="paragraphTitle"></h3><p id="paragraphWhen" class="help"></p>
        <div id="text" class="token-editor" contenteditable="true"></div>
        <div class="row"><button class="solid" id="saveParagraph">Save</button><button class="ghost" id="revert">Revert this paragraph</button><span id="paragraphState" class="help" role="status"></span></div></div>
      <div><label>Field tokens<p class="help">Click a token to insert it.</p><div id="tokenList" class="token-list"></div></label></div>
    </div>`;
    const colorTokens = (text) => esc(text).replace(/\{[A-Za-z_][A-Za-z0-9_]*\}/g, (token) => `<span class="token">${token}</span>`);
    const caretOffset = (el) => {
      const sel = window.getSelection();
      if (!sel.rangeCount || !el.contains(sel.anchorNode)) return el.innerText.length;
      const range = sel.getRangeAt(0);
      const pre = range.cloneRange();
      pre.selectNodeContents(el);
      pre.setEnd(range.endContainer, range.endOffset);
      return pre.toString().length;
    };
    const setCaret = (el, offset) => {
      const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
      let count = 0;
      let node = walker.nextNode();
      while (node) {
        const next = count + node.textContent.length;
        if (offset <= next) {
          const range = document.createRange();
          range.setStart(node, Math.max(0, offset - count));
          range.collapse(true);
          const sel = window.getSelection();
          sel.removeAllRanges();
          sel.addRange(range);
          return;
        }
        count = next;
        node = walker.nextNode();
      }
    };
    const paintEditor = (text, caret) => {
      $("text").innerHTML = colorTokens(text);
      if (caret != null) setCaret($("text"), caret);
    };
    const paintKinds = () => {
      const group = groups.find((item) => item.id === $("process").value) || groups[0];
      $("kind").innerHTML = group.kinds.map((kind) => `<option value="${kind}">${labels[kind]}</option>`).join("");
      paint();
    };
    const paint = (keep) => {
      const rows = catalog.paragraphs[$("kind").value] || [];
      const selected = keep || $("paragraph").value;
      $("paragraph").innerHTML = rows.map((row) => `<option value="${esc(row.key)}">${esc(row.label)}${row.modified ? " (modified)" : ""}</option>`).join("");
      if ($("paragraphState")) $("paragraphState").textContent = "";
      if (rows.some((row) => row.key === selected)) $("paragraph").value = selected;
      const row = rows.find((item) => item.key === $("paragraph").value) || rows[0] || { text: "", tokens: [], label: "", when: "" };
      $("paragraphTitle").textContent = row.label || "";
      $("paragraphWhen").textContent = row.when || "";
      $("text").innerHTML = colorTokens(row.text || "");
      $("tokenList").innerHTML = (row.tokens || []).map((token) => `<button type="button" data-token="{${esc(token)}}">{${esc(token)}}</button>`).join("");
      $("tokenList").querySelectorAll("button").forEach((button) => {
        button.onmousedown = (event) => event.preventDefault();
        button.onclick = () => {
          const offset = caretOffset($("text"));
          const token = button.dataset.token;
          const text = $("text").innerText;
          paintEditor(text.slice(0, offset) + token + text.slice(offset), offset + token.length);
          $("text").focus();
        };
      });
    };
    $("process").onchange = paintKinds;
    $("kind").onchange = paint;
    $("paragraph").onchange = () => paint($("paragraph").value);
    $("text").oninput = () => {
      const text = $("text").innerText;
      const offset = caretOffset($("text"));
      if (text[offset - 1] === "}" && /\{[A-Za-z_][A-Za-z0-9_]*\}/.test(text)) paintEditor(text, offset);
    };
    $("text").onblur = () => { $("text").innerHTML = colorTokens($("text").innerText); };
    paintKinds();
    const pick = state.paragraphPick;
    state.paragraphPick = null;
    const pickGroup = pick && groups.find((group) => group.kinds.includes(pick.kind));
    if (pickGroup) {
      $("process").value = pickGroup.id;
      paintKinds();
      $("kind").value = pick.kind;
      paint(pick.key);
    }
    $("saveParagraph").onclick = async () => {
      const text = $("text").innerText;
      try {
        await send("/api/reports/paragraphs", { kind: formValue("kind"), key: formValue("paragraph"), text });
      } catch (error) {
        $("paragraphState").textContent = error.message;
        return;
      }
      const row = (catalog.paragraphs[formValue("kind")] || []).find((item) => item.key === formValue("paragraph"));
      if (row) { row.text = text; row.modified = true; }
      paint(formValue("paragraph"));
      $("paragraphState").textContent = "Saved.";
    };
    $("revert").onclick = async () => {
      if (!confirm("Replace this paragraph with the original wording? Your edits to it will be lost.")) return;
      state.paragraphPick = { kind: formValue("kind"), key: formValue("paragraph") };
      await send("/api/reports/paragraphs/revert", state.paragraphPick);
      renderSettings(view);
    };
  }
}

function listEditor(id, label, values) {
  return `<label>${label}<textarea id="${id}" rows="4">${esc(values.join("\n"))}</textarea></label>`;
}


// NEW-89 / NEW-91 / NEW-92: jump to a field from the pre-write check or a search hit; global search; shortcuts.
function applyCaseJump(jump, detail, fromDialog) {
  if (!jump || !jump.target) return;
  const caseRow = (detail && detail.case) || null;
  const item = (detail && detail.evidence || []).find((row) => row.id === jump.itemId);
  const openTarget = () => {
    if (jump.target === "suspect" && caseRow) {
      caseForm(caseRow);
      setTimeout(() => $("suspectName")?.focus(), 0);
    } else if (jump.target === "legal") {
      /* legal tab already shown */
    } else if (jump.target === "exam" && item) examForm(item);
    else if (jump.target === "checklist" && item) checklistForm(item);
    else if (jump.target === "photos" && item) photoGallery(item, document.querySelector(`[data-photo="${item.id}"]`));
    else if ((jump.target === "item" || jump.target === "extraction") && item && caseRow) {
      evidenceForm(caseRow, item);
      setTimeout(() => {
        if (jump.target === "extraction") {
          $("extractionFields")?.classList.remove("hidden");
          $("acqDate")?.focus();
        } else if (jump.field && $(jump.field)) $(jump.field).focus();
      }, 0);
    }
  };
  if (fromDialog) {
    closeModal();
    if (jump.target === "legal") {
      state.caseTabs = { ...(state.caseTabs || {}), [jump.caseId]: "legal" };
      state.jump = jump;
      setView("cases", jump.caseId);
      return;
    }
    if (item) { state.expandedId = item.id; state.caseTabs = { ...(state.caseTabs || {}), [jump.caseId]: "evidence" }; }
    if (state.view === "cases" && state.caseId === jump.caseId) { openTarget(); return; }
    state.jump = jump;
    setView("cases", jump.caseId);
    return;
  }
  openTarget();
}

function hideSearchResults() {
  const box = $("deskSearchResults");
  if (!box) return;
  box.classList.add("hidden");
  box.innerHTML = "";
}

function bindGlobalSearch() {
  const input = $("deskSearch");
  const box = $("deskSearchResults");
  if (!input || !box || input.dataset.bound) return;
  input.dataset.bound = "1";
  let timer = 0, seq = 0, active = -1, buttons = [];
  const hide = () => { hideSearchResults(); active = -1; buttons = []; };
  const highlight = () => {
    buttons.forEach((btn, i) => btn.setAttribute("aria-selected", i === active ? "true" : "false"));
    if (active >= 0) buttons[active]?.scrollIntoView({ block: "nearest" });
  };
  const openHit = (btn) => {
    if (!btn) return;
    hide();
    const caseId = Number(btn.dataset.case);
    if (btn.dataset.kind === "item") {
      state.caseTabs = { ...(state.caseTabs || {}), [caseId]: "evidence" };
      state.expandedId = Number(btn.dataset.item);
      state.flash = `[data-toggle="${btn.dataset.item}"]`;
      setView("cases", caseId);
    } else if (btn.dataset.kind === "legal") {
      state.caseTabs = { ...(state.caseTabs || {}), [caseId]: "legal" };
      setView("cases", caseId);
    } else {
      setView("cases", caseId);
    }
  };
  const paint = (data) => {
    const groups = data.groups || [];
    if (!input.value.trim()) { hide(); return; }
    if (!groups.length) {
      box.innerHTML = `<p class="search-empty help">No cases or items match “${esc(data.q || input.value)}”.</p>`;
      box.classList.remove("hidden");
      buttons = [];
      active = -1;
      return;
    }
    box.innerHTML = groups.map((group) => {
      const caseLabel = [group.case_number, group.suspect_name, group.request_agency].filter(Boolean).join(" · ");
      const caseBtn = `<button type="button" class="search-case" role="option" data-kind="case" data-case="${group.case_id}">${esc(caseLabel || "Case")}${group.case_match ? ` <span class="search-why">case</span>` : ""}</button>`;
      const items = (group.items || []).map((row) => `<button type="button" class="search-item" role="option" data-kind="item" data-case="${group.case_id}" data-item="${row.id}">${esc([row.evidence_number, row.owner, row.model].filter(Boolean).join(" · "))}${row.why ? ` <span class="search-why">${esc(row.why)}</span>` : ""}</button>`).join("");
      const legal = (group.legal || []).map((row) => `<button type="button" class="search-legal" role="option" data-kind="legal" data-case="${group.case_id}" data-legal="${row.id}">${esc(row.record_name)} <span class="search-why">legal doc</span></button>`).join("");
      return `<div class="search-group">${caseBtn}${items}${legal}</div>`;
    }).join("");
    box.classList.remove("hidden");
    buttons = [...box.querySelectorAll("button")];
    buttons.forEach((btn) => btn.onclick = () => openHit(btn));
    active = buttons.length ? 0 : -1;
    highlight();
  };
  const run = async () => {
    const q = input.value.trim();
    if (!q) { hide(); return; }
    const n = ++seq;
    try {
      const data = await api("/api/search?q=" + encodeURIComponent(q));
      if (n !== seq) return;
      paint(data);
    } catch (error) {
      if (n !== seq) return;
      box.innerHTML = `<p class="search-empty help">${esc(error.message || "Search failed.")}</p>`;
      box.classList.remove("hidden");
    }
  };
  input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(run, 150); });
  input.addEventListener("focus", () => { if (input.value.trim()) run(); });
  input.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown" && buttons.length) { event.preventDefault(); active = (active + 1) % buttons.length; highlight(); }
    else if (event.key === "ArrowUp" && buttons.length) { event.preventDefault(); active = (active - 1 + buttons.length) % buttons.length; highlight(); }
    else if (event.key === "Enter") { event.preventDefault(); openHit(buttons[active] || buttons[0]); }
    else if (event.key === "Escape") { event.preventDefault(); if (!$("deskSearchResults").classList.contains("hidden")) hide(); else input.blur(); }
  });
  document.addEventListener("mousedown", (event) => {
    if ($("globalSearchWrap") && !$("globalSearchWrap").contains(event.target)) hide();
  });
}

function isTypingTarget(el) {
  if (!el) return false;
  const tag = (el.tagName || "").toLowerCase();
  if (tag === "textarea" || tag === "select") return true;
  if (tag === "input") return !["button", "submit", "checkbox", "radio", "file", "hidden"].includes((el.type || "").toLowerCase());
  return !!el.isContentEditable;
}

function dialogIsOpen() {
  return !$("modal").classList.contains("hidden") || !$("review").classList.contains("hidden") || !$("setup").classList.contains("hidden") || !!document.getElementById("choiceModal") || !!document.getElementById("photoGallery") || !!document.getElementById("lightbox");
}

async function showShortcutHelp() {
  await askChoice("Keyboard shortcuts", `<div class="shortcut-help">
    <p><kbd>Ctrl</kbd>+<kbd>K</kbd> or <kbd>Ctrl</kbd>+<kbd>F</kbd> — focus the search box</p>
    <p><kbd>Ctrl</kbd>+<kbd>N</kbd> — new case</p>
    <p><kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>N</kbd> — new item (on a case page)</p>
    <p><kbd>Ctrl</kbd>+<kbd>S</kbd> — save the open dialog</p>
    <p><kbd>Esc</kbd> — close the open dialog (asks first if there are unsaved changes)</p>
    <p><kbd>?</kbd> — this help</p>
    <p class="help">Shortcuts do not type into fields. <kbd>?</kbd> is ignored while you are typing. Browser shortcuts such as copy, paste, print and reload are left alone.</p>
  </div>`, [{ value: "ok", label: "OK", solid: true }]);
}

function saveOpenDialog() {
  if (document.getElementById("choiceModal")) return false;
  if (!$("modal").classList.contains("hidden")) {
    $("modalSave")?.click() || $("modalForm")?.requestSubmit();
    return true;
  }
  if (!$("review").classList.contains("hidden")) {
    $("reviewApply")?.click() || $("reviewForm")?.requestSubmit();
    return true;
  }
  if (!$("setup").classList.contains("hidden")) {
    $("setupForm")?.requestSubmit();
    return true;
  }
  return false;
}

document.addEventListener("keydown", (event) => {
  const key = event.key;
  const cmd = event.ctrlKey || event.metaKey;
  // NEW-91: Ctrl+K / Ctrl+F focus the desk search (prevent the browser find bar in the app window).
  if (cmd && !event.altKey && (key === "k" || key === "K" || key === "f" || key === "F") && !event.shiftKey) {
    event.preventDefault();
    $("deskSearch")?.focus();
    $("deskSearch")?.select();
    return;
  }
  // NEW-92
  if (cmd && !event.altKey && (key === "s" || key === "S") && !event.shiftKey) {
    if (saveOpenDialog()) event.preventDefault();
    return;
  }
  if (cmd && !event.altKey && (key === "n" || key === "N")) {
    if (event.shiftKey) {
      if (state.view === "cases" && state.caseId && !dialogIsOpen() && !$("setup").classList.contains("hidden") === false) {
        event.preventDefault();
        const add = $("addEvidence");
        if (add) add.click();
        else if (state.addEvidence) state.addEvidence();  // NEW-93: the button is only on the Evidence tab
      }
      return;
    }
    if (!dialogIsOpen() && $("setup").classList.contains("hidden")) {
      event.preventDefault();
      caseForm();
    }
    return;
  }
  if (!cmd && !event.altKey && (key === "?" || (key === "/" && event.shiftKey)) && !isTypingTarget(event.target) && !document.getElementById("choiceModal")) {
    event.preventDefault();
    showShortcutHelp();
    return;
  }
  if (key !== "Escape" || event.defaultPrevented) return;
  if (document.getElementById("choiceModal")) return;  // the choice dialog handles Esc itself
  // a type-ahead or title list already handles Esc on the field; if the event still bubbles, close the list not the dialog
  const openList = document.querySelector(".combo-list:not(.hidden), .typeahead:not(.hidden)");
  if (openList) {
    event.preventDefault();
    openList.classList.add("hidden");
    return;
  }
  if ($("deskSearchResults") && !$("deskSearchResults").classList.contains("hidden")) {
    event.preventDefault();
    hideSearchResults();
    return;
  }
  const gallery = document.getElementById("photoGallery");
  if (gallery && (gallery.contains(event.target) || $("modal").classList.contains("hidden")) && !document.getElementById("lightbox")) {
    // existing gallery handler also runs; if a modal is open, close the modal first
  }
  if (!$("modal").classList.contains("hidden")) {
    event.preventDefault();
    dismissModal();
    return;
  }
  if (!$("review").classList.contains("hidden")) {
    event.preventDefault();
    if (formSnapshot($("reviewBody")) !== (openModal.reviewSnap || "") && !confirm("This dialog has unsaved changes. Close without saving?")) return;
    $("review").classList.add("hidden");
    return;
  }
  // NEW-93: Esc closes the item side panel when no dialog is open (a dialog's own Esc and its unsaved-changes confirm come first)
  if (itemPanelOpen() && !dialogIsOpen() && !document.querySelector(".lightbox, #lightbox")) {
    event.preventDefault();
    closeItemPanel();
  }
});

$("nav").onclick = (event) => { const button = event.target.closest("[data-view]"); if (button) setView(button.dataset.view); };
$("navToggle").onclick = () => $("sidebar").classList.toggle("collapsed");
// NEW-36: when the desk runs in a normal browser tab (no Chrome/Edge app window), the page reports that it is closing;
// the desk quits if no page checks in again within its grace period (a reload checks in again at once).
window.addEventListener("pagehide", () => { try { navigator.sendBeacon("/api/page-closed", new Blob([TOKEN], { type: "text/plain" })); } catch (error) { /* ignore */ } });
$("quitApp").onclick = async () => {
  // NEW-30: a clean Quit: the desk finishes what it is doing, closes the database and stops.
  try { await send("/api/shutdown", {}); } catch (error) { /* already stopped */ }
  document.body.innerHTML = '<div class="stopped-page"><h2>DFR Manager has stopped.</h2><p>Your work is saved. You can close this tab. To open the desk again, start DFR Manager.</p></div>';
  window.close();
};
// NEW-77: the desk window's size, place and maximized state are kept (in this computer's data folder) and the next
// launch opens the window the same way. A move has no event: the place is checked every 2 seconds (only changes are sent).
const windowPlace = { last: "", normal: null, timer: 0 };
function windowReport() {
  const s = window.screen || {};
  const availWidth = s.availWidth || 0, availHeight = s.availHeight || 0;
  const maximized = !!availWidth && window.outerWidth >= availWidth - 8 && window.outerHeight >= availHeight - 8;
  if (!maximized && window.outerWidth > 0 && window.outerHeight > 0) {
    windowPlace.normal = { x: window.screenX, y: window.screenY, width: window.outerWidth, height: window.outerHeight };
  }
  return { ...(windowPlace.normal || {}), maximized,
    screen: { left: s.availLeft || 0, top: s.availTop || 0, width: availWidth, height: availHeight } };
}
function sendWindowPlace(keepalive) {
  const body = JSON.stringify(windowReport());
  if (body === windowPlace.last) return;
  windowPlace.last = body;
  fetch("/api/window-state", { method: "POST", keepalive: !!keepalive, body,
    headers: { "Content-Type": "application/json", "X-DFR-Token": TOKEN } }).catch(() => { windowPlace.last = ""; });
}
window.addEventListener("resize", () => { clearTimeout(windowPlace.timer); windowPlace.timer = setTimeout(() => sendWindowPlace(false), 500); });
window.addEventListener("pagehide", () => sendWindowPlace(true));
setInterval(() => sendWindowPlace(false), 2000);
setTimeout(() => sendWindowPlace(false), 1500);
setInterval(() => { fetch("/api/heartbeat", { method: "POST", headers: { "X-DFR-Token": TOKEN } }).catch(() => {}); }, 4000);
$("modalCancel").onclick = () => dismissModal();
$("setupBrowse").onclick = async () => {
  try { $("setupVault").value = await browsePath("folder") || $("setupVault").value; }
  catch (error) { alert(error.message); }
};
$("setupTemplatesBrowse").onclick = async () => {
  try { $("setupTemplates").value = await browsePath("folder") || $("setupTemplates").value; }
  catch (error) { alert(error.message); }
};
$("setupForm").onsubmit = async (event) => {
  event.preventDefault();
  try {
    await send("/api/setup", {
      examiner_title: formValue("setupTitle"), examiner_name: formValue("setupName"), initials: formValue("setupInitials"),
      agency: formValue("setupAgency"), location: formValue("setupLocation"), vault_path: formValue("setupVault"),
      templates_path: formValue("setupTemplates")
    });
    if ($("setupLogo").files[0]) await upload("/api/logo", $("setupLogo").files[0]);
    $("setup").classList.add("hidden");
    await boot().catch((error) => {
  const view = document.getElementById("view");
  if (view) view.innerHTML = `<p class="error">The desk did not finish loading. ${esc(error.message || error)}</p><p class="help">If the window closed, open data/crash.log beside the program. start-console.bat keeps the error on screen.</p>`;
});
  } catch (error) { alert(error.message); }
};
$("setupImport").onclick = async () => {
  if (!$("setupZip").files[0]) return alert("Choose a backup zip.");
  try {
    await upload("/api/backup/import", $("setupZip").files[0]);
    location.reload();
  } catch (error) { alert(error.message); }
};
boot();
