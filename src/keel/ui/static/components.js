"use strict";
// Keel UI components: small functions that return HTML strings, so every page is built from the same parts and
// looks and behaves the same. Rules:
//   - Plain parameters are text and are always escaped here. Parameters ending in `Html` are trusted markup that
//     the caller built from these same components (or escaped itself).
//   - Styling lives in style.css; a component only chooses class names. Tones are: ok, warn, bad, info, accent.
//   - Behaviour is attached by the page with `on(root, selector, handler)` after the markup is in the page.

const esc = (value) =>
  String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

// attribute list from an object: false/null/undefined are left out, true gives a bare attribute
const attrs = (map = {}) =>
  Object.entries(map)
    .filter(([, v]) => v !== false && v !== null && v !== undefined)
    .map(([k, v]) => (v === true ? k : `${k}="${esc(v)}"`))
    .join(" ");

const cls = (...names) => names.filter(Boolean).join(" ");

const UI = {
  // A short label. tone: "", ok, warn, bad
  pill: (text, tone = "") => `<span class="${cls("pill", tone)}">${esc(text)}</span>`,

  // A button, or a link that looks like one when `href` is given. kind: "", primary, danger, danger-outline
  // small line drawings in the text's own colour; a button that shows only one needs a title, which names it
  icon(name) {
    const paths = {
      check: "M3 8.5l3.2 3.2L13 4.8",
      back: "M6 3.5 2.5 7 6 10.5M2.5 7H10a3.5 3.5 0 0 1 0 7H8",
      trash: "M2.5 4h11M6 4V2.5h4V4M4 4l.7 9.5h6.6L12 4M6.5 6.5v4.5M9.5 6.5v4.5",
      drop: "M8 2a6 6 0 1 0 0 12A6 6 0 0 0 8 2ZM3.8 3.8l8.4 8.4",
      stop: "M4 4h8v8H4Z",
      send: "M14 2 2 7l5 2 2 5 5-12ZM7 9l7-7",
      ship: "M8 13V3M4 7l4-4 4 4M3 13.5h10",
      play: "M5 3l8 5-8 5Z",
      x: "M4 4l8 8M12 4l-8 8",
      mic: "M8 1.8a2.2 2.2 0 0 0-2.2 2.2v3.8a2.2 2.2 0 0 0 4.4 0V4A2.2 2.2 0 0 0 8 1.8ZM3.5 7.5a4.5 4.5 0 0 0 9 0M8 12v2.5M5.5 14.5h5",
      sun: "M8 5a3 3 0 1 0 0 6 3 3 0 0 0 0-6ZM8 1v1.5M8 13.5V15M1 8h1.5M13.500 8H15M3 3l1.1 1.1M11.900 11.900 13 13M13 3l-1.1 1.1M4.1 11.900 3 13",
      moon: "M13.500 9.500A5.800 5.800 0 0 1 6.500 2.500a5.800 5.800 0 1 0 7 7Z",
      gear: "M8 5.800a2.200 2.200 0 1 0 0 4.400 2.200 2.200 0 0 0 0-4.400ZM6.900 1.500h2.2l.35 1.800 1.200.7 1.700-.6 1.1 1.900-1.4 1.2v1.400l1.400 1.200-1.1 1.900-1.700-.6-1.200.7-.35 1.800H6.900l-.35-1.800-1.200-.7-1.7.6-1.1-1.9 1.400-1.2V7.200L2.550 6l1.1-1.900 1.700.6 1.200-.7Z",
      help: "M8 1.500a6.500 6.500 0 1 0 0 13 6.500 6.500 0 0 0 0-13ZM6 6.200a2 2 0 1 1 2.800 1.8c-.5.25-.8.6-.8 1.200v.3M8 11.700v.1",
      steps: "M6 4h8M6 8h8M6 12h8M2 4h.5M2 8h.5M2 12h.5",
      reply: "M2.5 3h11v8H7l-3.5 3v-3h-1Z",
      image: "M2 3h12v10H2ZM2 11l3.5-3.500 3 3 2-2 3.500 3.500M10.500 6h.01",
    };
    return `<svg class="ico" viewBox="0 0 16 16" aria-hidden="true"><path d="${paths[name]}"/></svg>`;
  },

  button(text, { kind = "", href, icon = "", iconOnly = false, ...rest } = {}) {
    if (icon) {
      const name = iconOnly ? { "aria-label": text, title: rest.title || text } : {};
      return `<button ${attrs({ class: cls(kind, "iconed", iconOnly && "only"), type: "button", ...rest, ...name })}>${UI.icon(icon)}${iconOnly ? "" : esc(text)}</button>`;
    }
    if (href) return `<a ${attrs({ class: cls("button", kind), href, ...rest })}>${esc(text)}</a>`;
    return `<button ${attrs({ class: kind, type: "button", ...rest })}>${esc(text)}</button>`;
  },

  // A submit button for a form
  submit: (text, { kind = "primary", ...rest } = {}) => `<button ${attrs({ class: kind, type: "submit", ...rest })}>${esc(text)}</button>`,

  // A page header: title, optional badge markup next to it, and actions on the right
  header({ title, lead = "", leadHtml = "", badgeHtml = "", actionsHtml = "" }) {
    return `<div class="row"><h1>${esc(title)}</h1>${badgeHtml}<span class="spacer"></span>${actionsHtml}</div>${leadHtml || (lead ? `<p class="lead">${esc(lead)}</p>` : "")}`;
  },

  back: (href, text) => `<p><a href="${esc(href)}">← ${esc(text)}</a></p>`,

  // A small uppercase divider heading inside a page
  section: (text, actionsHtml = "") => `<h2>${esc(text)}${actionsHtml}</h2>`,

  // A panel. tone "warn" for attention; `link` makes the whole card clickable (pass a data attribute in `rest`)
  card({ title = "", titleHtml = "", html = "", tone = "", link = false, tag = "div", class: extra = "", ...rest } = {}) {
    const head = titleHtml || (title ? `<h3>${esc(title)}</h3>` : "");
    return `<${tag} ${attrs({ class: cls("card", tone, link && "link", extra), ...rest })}>${head}${html}</${tag}>`;
  },

  // A big number with a label, for the top of a page. tone: accent, info, ok, warn, bad
  tile: (value, label, tone = "accent") => `<div class="tile ${esc(tone)}"><div class="n">${esc(value)}</div><div class="l">${esc(label)}</div></div>`,
  tiles: (list) => `<div class="tiles">${list.map(([value, label, tone]) => UI.tile(value, label, tone)).join("")}</div>`,

  // What to show when there is nothing to show; `actionHtml` is an optional next step
  empty: (text, actionHtml = "") => `<div class="empty"><p class="muted">${esc(text)}</p>${actionHtml}</div>`,

  // A table. `columns` are header texts; `rows` are arrays of cell HTML, or { cells, ...attributes } for a row
  table(columns, rows) {
    const head = columns.length ? `<thead><tr>${columns.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead>` : "";
    const body = rows
      .map((row) => {
        const { cells, ...rest } = Array.isArray(row) ? { cells: row } : row;
        return `<tr ${attrs(rest)}>${cells.map((c) => `<td>${c}</td>`).join("")}</tr>`;
      })
      .join("");
    return `<table>${head}<tbody>${body}</tbody></table>`;
  },

  // A list of label/value pairs; values are trusted markup, pairs with an empty value are left out
  kv: (pairs) => `<dl class="kv">${pairs.filter(([, v]) => v).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v}</dd>`).join("")}</dl>`,

  // <option> list. `items` are strings or [value, label]
  options: (items, selected = "") =>
    items
      .map((item) => {
        const [v, l] = Array.isArray(item) ? item : [item, item];
        return `<option value="${esc(v)}" ${String(v) === String(selected) ? "selected" : ""}>${esc(l)}</option>`;
      })
      .join(""),

  // A form control with its label and hint. type: text, number, date, textarea, select, checkbox.
  // `star` shows the required mark (default: same as `required`)
  field({ id, label, type = "text", value = "", hint = "", hintHtml = "", required = false, star = required, optionsHtml = "", wrapId, ...rest }) {
    const hintMarkup = hintHtml || (hint ? `<span class="hint">${esc(hint)}</span>` : "");
    const common = { id, required, ...rest };
    let control;
    if (type === "checkbox") return `<label for="${esc(id)}"><input type="checkbox" ${attrs({ ...common, checked: Boolean(value) })}> ${esc(label)}</label>`;
    if (type === "textarea") control = `<textarea ${attrs(common)}>${esc(value)}</textarea>`;
    else if (type === "select") control = `<select ${attrs(common)}>${optionsHtml}</select>`;
    else control = `<input ${attrs({ type, value, ...common })}>`;
    const markup = `<label for="${esc(id)}">${esc(label)}${star ? " *" : ""}</label>${control}${hintMarkup}`;
    return wrapId ? `<div id="${esc(wrapId)}">${markup}</div>` : markup;
  },

  // A collapsible block; `open` expands it
  details: (summary, html, { open = false, ...rest } = {}) => `<details ${attrs({ open, ...rest })}><summary>${esc(summary)}</summary>${html}</details>`,

  // One numbered step of a checklist; `done` shows it as complete
  step: (n, title, html, done = false) => `<li class="${cls("step", done && "done")}"><span class="num">${esc(n)}</span><div><h3>${esc(title)}</h3>${html}</div></li>`,
  steps: (list) => `<ol class="steps">${list.join("")}</ol>`,

  // A conversation: what was said, in order, and a place to say more. Kept here until the design system has one.
  thread: (id, empty = "") => `<div class="thread" id="${esc(id)}">${empty ? UI.empty(empty) : ""}</div>`,
  // one message. who: you, tool (a step taken), keel (the program), anyone else is an agent, named by `name`.
  // `html` is trusted Markdown the server drew; `text` is escaped here
  message({ who, name = "", text = "", html = "" }) {
    if (who === "you") return `<div class="msg you">${esc(text)}</div>`;
    if (who === "tool") return `<div class="msg tool" title="${esc(text)}">⏺ ${esc(text)}</div>`;
    const said = html ? `<div class="md">${html}</div>` : esc(text);
    if (who === "keel") return `<div class="msg keel">${said}</div>`;
    return `<div class="msg agent">${name ? `<span class="who">${esc(name)}</span>` : ""}${said}</div>`;
  },
  // the box a message is written in, held at the foot of the page: choices on the left, buttons on the right
  composer({ id, label, placeholder = "", toolsHtml = "", actionsHtml = "" }) {
    return UI.card({ class: "composer thread-composer", html: `<textarea id="${esc(id)}" placeholder="${esc(placeholder)}" aria-label="${esc(label)}"></textarea><div class="row">${toolsHtml}<span class="spacer"></span>${actionsHtml}</div>` });
  },

  // A copyable code block; the page wires `[data-copy]` buttons
  code: (id, text) => `<pre id="${esc(id)}">${esc(text)}</pre><p>${UI.button("Copy", { "data-copy": id })}</p>`,
};

// -- behaviour ---------------------------------------------------------------------------------------------------

// Attach a click handler to every element under `root` that matches `selector`
const on = (root, selector, handler) => root.querySelectorAll(selector).forEach((el) => (el.onclick = (event) => handler(el, event)));

let toastTimer;
function toast(message, bad = false) {
  const el = document.getElementById("toast");
  el.textContent = message;
  el.className = bad ? "bad" : "";
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (el.hidden = true), bad ? 7000 : 3500);
}

// Wrap an action so a failure shows a toast instead of vanishing
const guard = (action) => async (...args) => {
  try { return await action(...args); } catch (error) { toast(error.message, true); }
};

// A confirmation dialog. Resolves to false, or { cascade } (the state of an optional checkbox in `extraHtml`).
function confirmDialog({ title, bodyHtml, confirm, extraHtml = "", kind = "danger" }) {
  return new Promise((resolve) => {
    const dialog = document.createElement("dialog");
    dialog.innerHTML = `<h3>${esc(title)}</h3><p>${bodyHtml}</p>${extraHtml}<div class="row"><span class="spacer"></span>${UI.button("Cancel", { "data-no": true })}${UI.button(confirm, { kind, "data-yes": true })}</div>`;
    document.body.appendChild(dialog);
    dialog.querySelector("[data-no]").onclick = () => dialog.close("no");
    dialog.querySelector("[data-yes]").onclick = () => dialog.close("yes");
    dialog.onclose = () => {
      const yes = dialog.returnValue === "yes";
      const box = dialog.querySelector("input[type=checkbox]"), pick = dialog.querySelector("select");
      dialog.remove();
      resolve(yes ? { cascade: box ? box.checked : false, choice: pick ? pick.value : "" } : false);
    };
    dialog.showModal();
  });
}

// One line of text asked for in a dialog. Resolves to what was typed, or null when cancelled.
function askText({ title, label, value = "", confirm = "Save" }) {
  return new Promise((resolve) => {
    const dialog = document.createElement("dialog");
    dialog.innerHTML = `<form method="dialog"><h3>${esc(title)}</h3>${UI.field({ id: "ask-text", label })}<div class="row"><span class="spacer"></span>${UI.button("Cancel", { "data-no": true })}<button type="submit" class="primary" value="yes">${esc(confirm)}</button></div></form>`;
    document.body.appendChild(dialog);
    const input = dialog.querySelector("#ask-text");
    input.value = value;
    dialog.querySelector("[data-no]").onclick = () => dialog.close("no");
    dialog.onclose = () => { const typed = dialog.returnValue === "yes" ? input.value.trim() : null; dialog.remove(); resolve(typed); };
    dialog.showModal();
    input.select();
  });
}

// A folder picker: browse the folders inside the project folder and tick the ones to track. Resolves to a list
// of folders (relative paths), or null when cancelled. It lists names only, from /api/fs, which refuses anything
// outside the project folder.
function chooseFolders() {
  return new Promise((resolve) => {
    const dialog = document.createElement("dialog");
    dialog.className = "picker";
    dialog.innerHTML = `<h3>Track folders as projects</h3><p class="muted">Tick the folders Keel should track. Only folders inside your project folder are shown.</p>
      <div class="crumbs" role="navigation" aria-label="Folder"></div><ul class="folders"></ul>
      <div class="row"><span class="muted" data-count>Nothing ticked</span><span class="spacer"></span>${UI.button("Cancel", { "data-no": true })}${UI.button("Track", { kind: "primary", "data-yes": true, disabled: true })}</div>`;
    document.body.appendChild(dialog);
    const picked = new Set();
    const list = dialog.querySelector(".folders");
    const yes = dialog.querySelector("[data-yes]");
    const refresh = () => {
      dialog.querySelector("[data-count]").textContent = picked.size ? `${picked.size} ticked` : "Nothing ticked";
      yes.disabled = !picked.size;
    };
    const show = async (path) => {
      const data = await api(`/api/fs?path=${encodeURIComponent(path)}`);
      const parts = data.path ? data.path.split("/") : [];
      const crumbs = [[data.base, ""], ...parts.map((name, i) => [name, parts.slice(0, i + 1).join("/")])];
      dialog.querySelector(".crumbs").innerHTML = crumbs.map(([name, to]) => `<button type="button" class="link" data-go="${esc(to)}">${esc(name)}</button>`).join(" / ");
      list.innerHTML = data.folders.length
        ? data.folders.map((f) => `<li><label><input type="checkbox" data-path="${esc(f.path)}" ${f.tracked ? "disabled checked" : ""} ${picked.has(f.path) ? "checked" : ""}> <strong>${esc(f.name)}</strong></label>
            ${f.repository ? UI.pill("git") : ""}${f.tracked ? UI.pill("tracked", "ok") : ""}<span class="spacer"></span><button type="button" class="link" data-go="${esc(f.path)}" aria-label="Open ${esc(f.name)}">open ›</button></li>`).join("")
        : `<li class="muted">No folders here.</li>`;
      dialog.querySelectorAll("[data-go]").forEach((b) => (b.onclick = () => show(b.dataset.go).catch((e) => toast(e.message, true))));
      list.querySelectorAll("input[data-path]").forEach((box) => (box.onchange = () => { box.checked ? picked.add(box.dataset.path) : picked.delete(box.dataset.path); refresh(); }));
    };
    dialog.querySelector("[data-no]").onclick = () => dialog.close("no");
    yes.onclick = () => dialog.close("yes");
    dialog.onclose = () => { const done = dialog.returnValue === "yes"; dialog.remove(); resolve(done ? [...picked] : null); };
    show("").then(() => dialog.showModal()).catch((e) => { dialog.remove(); toast(e.message, true); resolve(null); });
  });
}

// Speaking instead of typing, where the browser can turn speech into text. The browser does it: on this computer
// when it can; otherwise its maker's service may get the recording, and you are told that once
const speechApi = () => window.SpeechRecognition || window.webkitSpeechRecognition;
let voiceNow = null; // one box listens at a time
const stopVoice = () => voiceNow && voiceNow.abort();
window.addEventListener("hashchange", stopVoice);

const NO_SPEECH_ENGINE = "This browser could not turn speech into text. Chrome, Edge and Safari can; other browsers built on Chromium often cannot. Your Mac's own dictation works in any box.";
const VOICE_ERRORS = {
  "not-allowed": "The browser did not allow the microphone. Allow it for this page and try again.",
  "service-not-allowed": "Speech to text is off. On a Mac, turn on Dictation in System Settings, Keyboard.",
  "audio-capture": "No microphone was found.",
  network: NO_SPEECH_ENGINE,
  "language-not-supported": NO_SPEECH_ENGINE,
};

const within = (promise, ms) => Promise.race([promise, new Promise((done) => setTimeout(done, ms, false))]);

async function speechOnThisComputer(api, lang) {
  if (!api.available) return false;
  const wanted = { langs: [lang], processLocally: true };
  const state = await api.available(wanted);
  if (state === "available") return true;
  return state === "downloadable" && Boolean(await api.install(wanted));
}

// a microphone button before `send`, writing into `area`; nothing where the browser cannot
function voiceButton(area, send) {
  if (!speechApi()) return;
  send.insertAdjacentHTML("beforebegin", UI.button("Speak", { icon: "mic", iconOnly: true, "data-mic": true, "aria-pressed": "false", title: "Speak instead of typing; press again to stop" }));
  const button = send.previousElementSibling;
  send.addEventListener("click", stopVoice); // what was sent must not be written back
  button.onclick = guard(async () => {
    if (voiceNow) return voiceNow.stop();
    const api = speechApi();
    const lang = navigator.language || "en-US";
    // some browsers never answer this question, and a button that does nothing is the worst reply
    const here = await within(speechOnThisComputer(api, lang).catch(() => false), 2000);
    if (!here && !localStorage.getItem("keel-voice-ok")) {
      const yes = await confirmDialog({ title: "Speak instead of typing?", bodyHtml: "Your browser turns speech into text, and may send the recording to its maker's service to do it (Google for Chrome, Apple for Safari). Keel itself keeps and sends no audio.", confirm: "Use the microphone", kind: "primary" });
      if (!yes) return;
      localStorage.setItem("keel-voice-ok", "1");
    }
    const speech = new api();
    Object.assign(speech, { lang, continuous: true, interimResults: true });
    if (here) speech.processLocally = true;
    const typed = area.value.trimEnd();
    speech.onresult = (e) => {
      const said = Array.from(e.results, (result) => result[0].transcript).join("").trim();
      area.value = [typed, said].filter(Boolean).join(" ");
      area.dispatchEvent(new Event("input"));
    };
    speech.onerror = (e) => {
      if (!["aborted", "no-speech"].includes(e.error)) toast(VOICE_ERRORS[e.error] || `The microphone stopped: ${e.error}`, true);
    };
    // nothing heard from the engine at all: say so (long enough to answer the browser's own microphone question)
    const silent = setTimeout(() => {
      speech.abort();
      toast(NO_SPEECH_ENGINE, true);
    }, 15000);
    speech.onstart = () => clearTimeout(silent);
    speech.onend = () => {
      clearTimeout(silent);
      voiceNow = null;
      button.setAttribute("aria-pressed", "false");
    };
    speech.start();
    voiceNow = speech;
    button.setAttribute("aria-pressed", "true");
    area.addEventListener("keydown", () => speech.stop(), { once: true }); // typing takes over
  });
}
