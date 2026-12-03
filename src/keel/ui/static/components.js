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
  button(text, { kind = "", href, ...rest } = {}) {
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
      const box = dialog.querySelector("input[type=checkbox]");
      dialog.remove();
      resolve(yes ? { cascade: box ? box.checked : false } : false);
    };
    dialog.showModal();
  });
}
