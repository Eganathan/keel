"use strict";
// Keel's local UI: plain JavaScript, no build step. Everything the page shows comes from the JSON API, which runs
// the same tools and checks as the command line and the agent. Text is always inserted escaped.

const main = document.getElementById("main");
const nav = document.getElementById("nav");
let info = null; // /api/state

const esc = (value) =>
  String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

async function api(path, body) {
  const options = { headers: { "X-Keel": "1" }, credentials: "same-origin" };
  if (body !== undefined) {
    options.method = "POST";
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  const type = response.headers.get("Content-Type") || "";
  const data = type.includes("json") ? await response.json() : { error: await response.text() };
  if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`);
  return data;
}
const call = (tool, args = {}) => api("/api/call", { tool, arguments: args }).then((r) => r.result);

let toastTimer;
function toast(message, bad = false) {
  const el = document.getElementById("toast");
  el.textContent = message;
  el.className = bad ? "bad" : "";
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (el.hidden = true), bad ? 7000 : 3500);
}
const guard = (action) => async (...args) => {
  try { return await action(...args); } catch (error) { toast(error.message, true); }
};

// -- shell ---------------------------------------------------------------------------------------------------

function renderNav(active) {
  const link = (href, label, extra = "") =>
    `<a href="${href}" class="${active === href ? "active" : ""}">${esc(label)}${extra}</a>`;
  const collections = (info.collections || [])
    .map((c) => link(`#/c/${c.id}`, c.title, `<span class="count">${c.items}</span>`))
    .join("");
  nav.innerHTML =
    link("#/home", "Home") +
    (collections ? `<h4>Collections</h4>${collections}` : "") +
    `<h4>Keel</h4>` +
    link("#/import", "Import") +
    link("#/connectors", "Connectors") +
    link("#/reports", "Reports") +
    link("#/setup", "Setup") +
    link("#/help", "Help");
}

async function refreshState() {
  info = await api("/api/state");
  document.getElementById("workspace-name").textContent = info.workspace ? info.workspace.name : "";
}

async function renderHealth() {
  const pill = document.getElementById("health");
  if (!info.workspace) { pill.hidden = true; return; }
  try {
    const report = await call("doctor");
    pill.hidden = false;
    pill.textContent = report.errors ? `${report.errors} error(s)` : report.warnings ? `${report.warnings} warning(s)` : "healthy";
    pill.className = "pill " + (report.errors ? "bad" : report.warnings ? "warn" : "ok");
    pill.title = "Run the doctor on the Setup page";
  } catch { pill.hidden = true; }
}

// -- pages ---------------------------------------------------------------------------------------------------

function stateBlock(section) {
  const rows = section.states
    .map((s) => {
      const items = (s.items || []).map((i) => `<li><a href="#/c/${esc(section.collection)}/${esc(i.id)}">${esc(i.title)}</a></li>`).join("");
      return `<div><strong>${esc(s.title)}</strong> <span class="pill">${s.count}</span>${items ? `<ul>${items}</ul>` : ""}</div>`;
    })
    .join("");
  return `<div class="card"><h3>${esc(section.title)}${section.unassigned ? ` <span class="muted">(${section.unassigned} without a project)</span>` : ""}</h3>${rows}</div>`;
}

async function pageHome(project) {
  const briefing = await call("briefing", project ? { project } : { all_projects: true });
  const pending = briefing.onboarding;
  const projects = briefing.projects || [];
  const select = projects.length
    ? `<select id="project-pick" aria-label="Project"><option value="">All projects</option>${projects
        .map((p) => `<option value="${esc(p.project)}" ${p.project === project ? "selected" : ""}>${esc(p.project)}</option>`)
        .join("")}</select>`
    : "";
  const pendingCard = pending
    ? `<div class="card warn"><strong>Onboarding is pending.</strong>
        <ul>${pending.unregistered.map((u) => `<li>Folder <code>${esc(u.path)}</code> is not registered${u.stack ? ` (${esc(u.stack)})` : ""}</li>`).join("")}
        ${pending.projects_without_docs.map((p) => `<li>Project <code>${esc(p)}</code> has no docs yet</li>`).join("")}
        ${pending.stale_docs.map((d) => `<li>Doc <code>${esc(d.id)}</code> is stale: ${esc(d.reason)}</li>`).join("")}</ul>
        <a class="button primary" href="#/setup">Open setup</a></div>`
    : "";
  const table = projects.length
    ? `<h2>Projects</h2><table><thead><tr><th>Project</th><th>In flight</th><th>Open</th><th>Git</th></tr></thead><tbody>${projects
        .map((p) => `<tr class="link" data-project="${esc(p.project)}"><td>${esc(p.project)}</td><td>${p.in_flight}</td><td>${p.open}</td><td>${p.git ? `${esc(p.git.branch)}, ${p.git.uncommitted} uncommitted` : '<span class="muted">not a repository</span>'}</td></tr>`)
        .join("")}</tbody></table>`
    : "";
  const sections = briefing.collections
    .filter((c) => c.states.some((s) => s.count) || c.unassigned)
    .map(stateBlock)
    .join("");
  main.innerHTML = `<div class="row"><h1>${project ? esc(project) : esc(info.workspace.name)}</h1><span class="spacer"></span>${select}</div>
    <p class="lead">${project ? "This project's work" : "What is in flight across the workspace"}</p>
    ${pendingCard}${sections || '<p class="muted">Nothing is in flight yet. Add a todo from the Todos collection.</p>'}${table}`;
  const pick = document.getElementById("project-pick");
  if (pick) pick.onchange = () => pageHome(pick.value || null);
  main.querySelectorAll("tr[data-project]").forEach((tr) => (tr.onclick = () => pageHome(tr.dataset.project)));
}

function stateBadge(item) {
  // the state's title (as on the move buttons), not its id
  return item.state ? `<span class="pill">${esc(stateTitle(flowOf(metaOf(item.collection)), item.state))}</span>` : "";
}

const metaOf = (id) => (info.collections || []).find((c) => c.id === id);
const flowOf = (meta) => (meta && meta.workflow ? (info.workflows || []).find((w) => w.id === meta.workflow) : null);
const stateTitle = (flow, id) => ((flow && flow.states.find((s) => s.id === id)) || { title: id }).title;
const safeUrl = (u) => (/^https?:\/\//i.test(u || "") ? u : null);
const slugify = (text) => text.toLowerCase().normalize("NFKD").replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60);

// A small confirmation dialog. Resolves to true only if the person confirms.
function confirmDialog({ title, body, confirm, extra }) {
  return new Promise((resolve) => {
    const dialog = document.createElement("dialog");
    dialog.innerHTML = `<h3>${esc(title)}</h3><p>${body}</p>${extra || ""}<div class="row"><span class="spacer"></span><button data-no>Cancel</button><button class="danger" data-yes>${esc(confirm)}</button></div>`;
    document.body.appendChild(dialog);
    dialog.querySelector("[data-no]").onclick = () => dialog.close("no");
    dialog.querySelector("[data-yes]").onclick = () => dialog.close("yes");
    dialog.onclose = () => { const yes = dialog.returnValue === "yes"; const box = dialog.querySelector("input[type=checkbox]"); dialog.remove(); resolve(yes ? (box ? { cascade: box.checked } : { cascade: false }) : false); };
    dialog.showModal();
  });
}

function itemRow(item) {
  return `<tr class="link" data-id="${esc(item.id)}"><td>${esc(item.title)}</td><td>${stateBadge(item)}</td><td class="muted">${esc(item.description)}</td></tr>`;
}

function renderItems(meta, items, box, flow) {
  const open = (el) => (el.onclick = () => (location.hash = `#/c/${meta.id}/${el.dataset.id}`));
  if (!items.length) { box.innerHTML = '<p class="muted">Nothing here.</p>'; return; }
  if (meta.view === "cards") {
    box.innerHTML = `<div class="cards">${items.map((i) => `<div class="card link" data-id="${esc(i.id)}"><strong>${esc(i.title)}</strong> ${stateBadge(i)}<p class="muted">${esc(i.description)}</p></div>`).join("")}</div>`;
    box.querySelectorAll("[data-id]").forEach(open);
  } else if (meta.view === "links") {
    box.innerHTML = `<ul class="links">${items.map((i) => { const u = safeUrl(i.url); return `<li><a href="#/c/${esc(meta.id)}/${esc(i.id)}">${esc(i.title)}</a>${u ? ` <a class="muted" href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(u)}</a>` : ""}<div class="muted">${esc(i.description)}</div></li>`; }).join("")}</ul>`;
  } else if (meta.view === "tree") {
    const kids = (parent) => items.filter((i) => (i.parent || null) === parent);
    const ids = new Set(items.map((i) => i.id));
    const branch = (parent) => { const list = kids(parent); return list.length ? `<ul class="tree">${list.map((i) => `<li><a href="#/c/${esc(meta.id)}/${esc(i.id)}">${esc(i.title)}</a> ${stateBadge(i)}${branch(i.id)}</li>`).join("")}</ul>` : ""; };
    const orphans = items.filter((i) => i.parent && !ids.has(i.parent));
    box.innerHTML = branch(null) + (orphans.length ? `<ul class="tree">${orphans.map((i) => `<li><a href="#/c/${esc(meta.id)}/${esc(i.id)}">${esc(i.title)}</a></li>`).join("")}</ul>` : "");
  } else {
    box.innerHTML = `<table><thead><tr><th>Title</th><th>State</th><th>Description</th></tr></thead><tbody>${items.map((i) => itemRow(i)).join("")}</tbody></table>`;
    box.querySelectorAll("tr[data-id]").forEach(open);
  }
}

async function pageCollection(id) {
  const meta = metaOf(id);
  if (!meta) { main.innerHTML = `<h1>Not found</h1><p class="muted">There is no collection called ${esc(id)}.</p>`; return; }
  const data = await call("list_items", { collection: id, limit: 100 });
  const flow = flowOf(meta);
  main.innerHTML = `<div class="row"><h1>${esc(meta.title)}</h1><span class="spacer"></span><a class="button primary" href="#/new/${esc(id)}">New item</a></div>
    <p class="lead">${esc(meta.description)}</p>
    <div class="row filters"><input type="text" id="filter" placeholder="Filter this list" aria-label="Filter">
      ${flow ? `<select id="state-filter" aria-label="State"><option value="">Any state</option>${flow.states.map((s) => `<option value="${esc(s.id)}">${esc(s.title)}</option>`).join("")}</select>` : ""}</div>
    <div id="items"></div>
    ${data.truncated ? `<p class="muted">Showing ${data.items.length} of ${data.total}. Use search to find the rest.</p>` : ""}`;
  const box = document.getElementById("items");
  const apply = () => {
    const text = document.getElementById("filter").value.toLowerCase();
    const stateSel = document.getElementById("state-filter");
    const wanted = stateSel ? stateSel.value : "";
    renderItems(meta, data.items.filter((i) => (!wanted || i.state === wanted) && (!text || `${i.title} ${i.description}`.toLowerCase().includes(text))), box, flow);
  };
  document.getElementById("filter").oninput = apply;
  if (flow) document.getElementById("state-filter").onchange = apply;
  apply();
}

async function pageItem(collection, id) {
  const meta = metaOf(collection);
  const item = await call("get_item", { collection, id });
  const flow = flowOf(meta);
  const children = (await call("list_items", { collection, parent: id, limit: 100 })).items;
  const targets = flow && item.state
    ? [...new Set(flow.moves.filter((m) => (m.from === item.state || m.from === "*") && m.to !== item.state).map((m) => m.to))]
    : [];
  const defs = new Map(((meta && meta.fields) || []).map((f) => [f.name, f]));
  const fields = Object.entries(item.fields || {}).map(([k, v]) => `<dt>${esc((defs.get(k) || {}).label || k)}</dt><dd>${esc(Array.isArray(v) ? v.join(", ") : v)}</dd>`).join("");
  const url = safeUrl(item.url);
  const extra = [["parent", item.parent && `<a href="#/c/${esc(collection)}/${esc(item.parent)}">${esc(item.parent)}</a>`], ["url", url && `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(url)}</a>`], ["path", item.path && esc(item.path)], ["verified", item.last_verified && esc(item.last_verified)], ["tags", item.tags && item.tags.length && item.tags.map((t) => `<span class="pill">${esc(t)}</span>`).join(" ")]]
    .filter(([, v]) => v).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v}</dd>`).join("");
  main.innerHTML = `<p><a href="#/c/${esc(collection)}">← ${esc(meta ? meta.title : collection)}</a></p>
    <div class="row"><h1>${esc(item.title)}</h1>${stateBadge(item)}<span class="spacer"></span>
      <a class="button" href="#/edit/${esc(collection)}/${esc(id)}">Edit</a><button class="danger-outline" id="delete">Delete</button></div>
    <p class="lead">${esc(item.description)}</p>
    ${targets.length ? `<div class="row moves"><span class="muted">Move to</span>${targets.map((t) => `<button data-move="${esc(t)}">${esc(stateTitle(flow, t))}</button>`).join("")}</div>` : ""}
    <div class="card"><dl class="kv"><dt>id</dt><dd>${esc(item.id)}</dd>${extra}${fields}</dl></div>
    <div id="doc"></div>
    <h2>Sub-items <a class="button" href="#/new/${esc(collection)}/${esc(id)}">Add</a></h2>
    ${children.length ? `<ul class="links">${children.map((c) => `<li><a href="#/c/${esc(collection)}/${esc(c.id)}">${esc(c.title)}</a> ${stateBadge(c)}</li>`).join("")}</ul>` : '<p class="muted">None.</p>'}`;
  main.querySelectorAll("[data-move]").forEach((b) => (b.onclick = guard(async () => {
    await call("move_item", { collection, id, to_state: b.dataset.move });
    toast(`Moved to ${stateTitle(flow, b.dataset.move)}`);
    await refreshState(); pageItem(collection, id);
  })));
  document.getElementById("delete").onclick = guard(async () => {
    const extraBox = children.length ? `<label><input type="checkbox"> Also delete its ${children.length} sub-item(s)</label>` : "";
    const answer = await confirmDialog({ title: "Delete this item?", body: `“${esc(item.title)}” will be removed. This cannot be undone (keep <code>.keel</code> in git if you want a way back).`, confirm: "Delete", extra: extraBox });
    if (!answer) return;
    await api("/api/item/delete", { collection, id, cascade: answer.cascade });
    toast("Deleted");
    await refreshState(); location.hash = `#/c/${collection}`;
  });
  if ((item.path || "").endsWith(".md")) showDoc(collection, id);
}

async function showDoc(collection, id) {
  const box = document.getElementById("doc");
  let doc;
  try { doc = await api(`/api/doc?collection=${encodeURIComponent(collection)}&id=${encodeURIComponent(id)}`); } catch {
    // the file is outside .keel/docs: the page never reads or writes project files, so say where the text lives
    box.innerHTML = '<p class="muted">The text of this document lives in the file above, outside <code>.keel/docs</code>, so open it in your editor. Only documents kept in <code>.keel/docs</code> open and save here.</p>';
    return;
  }
  box.innerHTML = `<div class="card"><div class="row"><strong>Document</strong><span class="spacer"></span><button id="edit-doc">Edit text</button></div><div class="doc">${doc.html}</div></div>`;
  document.getElementById("edit-doc").onclick = () => {
    box.innerHTML = `<div class="card"><strong>Edit document</strong> <span class="muted">(Markdown)</span><textarea id="doc-text" class="doc-edit" spellcheck="false">${esc(doc.markdown)}</textarea>
      <div class="row"><button class="primary" id="save-doc">Save</button><button id="cancel-doc">Cancel</button></div></div>`;
    document.getElementById("cancel-doc").onclick = () => showDoc(collection, id);
    document.getElementById("save-doc").onclick = guard(async () => {
      await api("/api/doc/save", { collection, id, markdown: document.getElementById("doc-text").value });
      toast("Saved");
      showDoc(collection, id);
    });
  };
}

// -- add and edit --------------------------------------------------------------------------------------------

const MASKED = "••••";

function fieldInput(def, value, editing) {
  const name = `f-${def.name}`;
  const label = `<label for="${esc(name)}">${esc(def.label || def.name)}${def.required ? " *" : ""}</label>`;
  const masked = value === MASKED;
  const shown = masked ? "" : Array.isArray(value) ? value.join(", ") : value ?? "";
  const common = `id="${esc(name)}" data-field="${esc(def.name)}" data-type="${esc(def.type)}" data-initial="${esc(shown)}"`;
  if (def.type === "secret") {
    return `${label}<input type="text" ${common} placeholder="${editing && masked ? "unchanged (a reference is set)" : "env:NAME"}" autocomplete="off"><span class="hint">A reference to an environment variable, like <code>env:STAGING_PASSWORD</code>. Never the password itself.</span>`;
  }
  if (def.type === "number") return `${label}<input type="number" step="any" ${common} value="${esc(shown)}">`;
  if (def.type === "date") return `${label}<input type="date" ${common} value="${esc(shown)}">`;
  if (def.type === "tags") return `${label}<input type="text" ${common} value="${esc(shown)}" placeholder="comma, separated"><span class="hint">Separate with commas.</span>`;
  return `${label}<input type="text" ${common} value="${esc(shown)}">`;
}

const splitTags = (text) => [...new Set(text.split(",").map((t) => t.trim()).filter(Boolean))];

async function pageForm(collection, id, parentPreset) {
  const meta = metaOf(collection);
  if (!meta) { main.innerHTML = `<h1>Not found</h1>`; return; }
  const editing = Boolean(id);
  const item = editing ? await call("get_item", { collection, id }) : { fields: {}, parent: parentPreset || "" };
  const others = (await call("list_items", { collection, limit: 100 })).items.filter((i) => i.id !== id);
  const parents = `<option value="">(none)</option>${others.map((i) => `<option value="${esc(i.id)}" ${i.id === item.parent ? "selected" : ""}>${esc(i.title)}</option>`).join("")}`;
  const defs = meta.fields || [];
  main.innerHTML = `<p><a href="#/c/${esc(collection)}${editing ? "/" + esc(id) : ""}">← Back</a></p>
    <h1>${editing ? "Edit" : "New"} ${editing ? esc(item.title) : esc(meta.title.replace(/s$/, ""))}</h1>
    <form class="card form" id="item-form" autocomplete="off">
      <label for="title">Title *</label><input type="text" id="title" value="${esc(item.title || "")}" required>
      ${editing ? `<label>Id</label><code>${esc(id)}</code>` : `<label for="id">Id *</label><input type="text" id="id" placeholder="made from the title" pattern="[a-z0-9][a-z0-9\\-]*"><span class="hint">Lowercase letters, digits and hyphens. Fixed once created.</span>`}
      <label for="description">Description *</label><textarea id="description" required>${esc(item.description || "")}</textarea>
      <span class="hint">What this is and when to use it. Your agent reads this, so write it so someone could understand it cold.</span>
      ${defs.map((d) => fieldInput(d, (item.fields || {})[d.name], editing)).join("")}
      <details><summary>More</summary>
        <label for="parent">Parent</label><select id="parent">${parents}</select>
        <label for="url">URL</label><input type="text" id="url" value="${esc(item.url || "")}" placeholder="https://">
        <label for="path">File path</label><input type="text" id="path" value="${esc(item.path || "")}">
        <label for="tags">Tags</label><input type="text" id="tags" value="${esc((item.tags || []).join(", "))}" placeholder="comma, separated">
        <label for="last_verified">Last verified</label><input type="date" id="last_verified" value="${esc(item.last_verified || "")}">
      </details>
      <div class="row"><button class="primary" type="submit">${editing ? "Save" : "Create"}</button><a class="button" href="#/c/${esc(collection)}${editing ? "/" + esc(id) : ""}">Cancel</a></div>
    </form>`;
  const val = (name) => document.getElementById(name).value.trim();
  if (!editing) {
    const idBox = document.getElementById("id"); let touched = false;
    idBox.oninput = () => (touched = true);
    document.getElementById("title").oninput = (e) => { if (!touched) idBox.value = slugify(e.target.value); };
  }
  document.getElementById("item-form").onsubmit = guard(async (event) => {
    event.preventDefault();
    const fieldValues = {};
    main.querySelectorAll("[data-field]").forEach((el) => {
      const text = el.value.trim(), type = el.dataset.type;
      if (editing && text === el.dataset.initial) return; // unchanged
      if (text === "") return; // a field cannot be removed, only changed
      fieldValues[el.dataset.field] = type === "secret" ? { secret_ref: text } : type === "number" ? Number(text) : type === "tags" ? splitTags(text) : text;
    });
    const args = { collection, title: val("title"), description: val("description") };
    if (Object.keys(fieldValues).length || !editing) args.fields = fieldValues;
    const optional = { parent: val("parent"), url: val("url"), path: val("path"), last_verified: val("last_verified") };
    for (const [key, value] of Object.entries(optional)) {
      if (value) args[key] = value; else if (editing && item[key]) args[key] = null;
    }
    const tags = splitTags(val("tags"));
    if (tags.length) args.tags = tags; else if (editing && (item.tags || []).length) args.tags = [];
    const newId = editing ? id : val("id") || slugify(args.title);
    await call(editing ? "update_item" : "add_item", { ...args, id: newId });
    toast(editing ? "Saved" : "Created");
    await refreshState();
    location.hash = `#/c/${collection}/${newId}`;
  });
}

// -- import --------------------------------------------------------------------------------------------------

async function pageImport() {
  const options = info.collections.map((c) => `<option value="${esc(c.id)}">${esc(c.title)}</option>`).join("");
  main.innerHTML = `<h1>Import</h1><p class="lead">Bring in what you already have. Nothing is written until you have seen the preview and press Import.</p>
    <form class="card form" id="import-form" autocomplete="off">
      <label for="imp-kind">What are you importing?</label>
      <select id="imp-kind"><option value="checklist">A Markdown checklist (- [ ] and - [x] lines), one item per line</option>
        <option value="docs">A folder of Markdown files, one item per file</option></select>
      <label for="imp-path">Path inside your project folder</label>
      <input type="text" id="imp-path" placeholder="notes/backlog.md" required>
      <span class="hint">Relative to <code>${esc(info.workspace.project_dir)}</code>. Files outside it are refused.</span>
      <label for="imp-collection">Into which collection</label><select id="imp-collection">${options}</select>
      <div id="imp-project-row"><label for="imp-project">Project name (optional)</label><input type="text" id="imp-project" placeholder="android"></div>
      <label><input type="checkbox" id="imp-overwrite"> Replace items that already exist and differ</label>
      <div class="row"><button class="primary" type="submit">Preview</button></div>
    </form><div id="imp-out"></div>`;
  const kind = document.getElementById("imp-kind");
  const sync = () => (document.getElementById("imp-project-row").hidden = kind.value !== "checklist");
  kind.onchange = sync; sync();
  const run = async (apply) => {
    const body = { kind: kind.value, path: document.getElementById("imp-path").value.trim(), collection: document.getElementById("imp-collection").value, project: document.getElementById("imp-project").value.trim(), overwrite: document.getElementById("imp-overwrite").checked, apply };
    document.getElementById("imp-out").innerHTML = ""; // a failed preview must not leave the last one (and its button) on screen
    const r = await api("/api/import", body);
    const lines = [["to create", r.created], ["to update", r.updated], ["unchanged", r.unchanged], ["already there", r.skipped]];
    const out = document.getElementById("imp-out");
    out.innerHTML = `<div class="card"><strong>${r.applied ? "Imported" : "Preview"}</strong>
      <p>${lines.map(([label, list]) => `${list.length} ${r.applied && label === "to create" ? "created" : r.applied && label === "to update" ? "updated" : label}`).join(", ")}${r.problems.length ? `, <span class="pill bad">${r.problems.length} problem(s)</span>` : ""}</p>
      ${r.problems.length ? `<ul>${r.problems.map((p) => `<li>${esc(p)}</li>`).join("")}</ul>` : ""}
      ${!r.applied && (r.created.length || r.updated.length) ? '<button class="primary" id="imp-go">Import now</button>' : ""}</div>`;
    const go = document.getElementById("imp-go");
    if (go) go.onclick = guard(async () => { await run(true); await refreshState(); renderNav("#/import"); });
    if (r.applied) toast("Imported");
  };
  document.getElementById("import-form").onsubmit = guard(async (event) => { event.preventDefault(); await run(false); });
}

// -- connectors and reports ----------------------------------------------------------------------------------

const MODES = {
  off: "Off: nothing can be sent, and agents are not offered the send tool",
  confirm: "Confirm: an agent shows you exactly what it would send first, then sends on your yes",
  on: "On: an agent sends at once when you ask it to",
};

// The send form, shared by the Connectors and Reports pages. The person always sees what will go out, and
// agrees, before anything is sent.
function sendBox(box, outbound, connectors, reports, attachment) {
  if (!connectors.length) { box.innerHTML = '<p class="muted">Add a connector on the Connectors page to send a message or a report.</p>'; return; }
  if (outbound === "off") { box.innerHTML = '<p class="muted">Sending is off. Switch it to Confirm or On on the <a href="#/connectors">Connectors</a> page to send.</p>'; return; }
  const connectorOptions = connectors.map((c) => `<option value="${esc(c.name)}">${esc(c.name)} (${esc(c.kind)})</option>`).join("");
  const reportOptions = ['<option value="">No attachment</option>'].concat(reports.map((r) => `<option value="${esc(r.name)}" ${r.name === attachment ? "selected" : ""}>${esc(r.name)}</option>`)).join("");
  box.innerHTML = `<form class="card form" id="send-form" autocomplete="off"><h3>Send a message</h3>
    <label for="snd-connector">Through</label><select id="snd-connector">${connectorOptions}</select>
    <label for="snd-to">To</label><select id="snd-to"></select>
    <div id="snd-subject-row"><label for="snd-subject">Subject (email)</label><input type="text" id="snd-subject" value="Message from Keel"></div>
    <label for="snd-text">Message</label><textarea id="snd-text" required></textarea>
    <label for="snd-attachment">Attach a report</label><select id="snd-attachment">${reportOptions}</select>
    <div class="row"><button class="primary" type="submit">Send</button></div></form>`;
  const connector = () => connectors.find((c) => c.name === document.getElementById("snd-connector").value);
  const sync = () => {
    const c = connector();
    document.getElementById("snd-to").innerHTML = c.targets.length ? c.targets.map((t) => `<option>${esc(t)}</option>`).join("") : '<option value="">(this connector is a single channel)</option>';
    document.getElementById("snd-to").disabled = !c.targets.length;
    document.getElementById("snd-subject-row").hidden = c.kind !== "email";
  };
  document.getElementById("snd-connector").onchange = sync; sync();
  document.getElementById("send-form").onsubmit = guard(async (event) => {
    event.preventDefault();
    const c = connector();
    const args = { connector: c.name, text: document.getElementById("snd-text").value };
    if (c.targets.length) args.to = document.getElementById("snd-to").value;
    if (c.kind === "email") args.subject = document.getElementById("snd-subject").value;
    const file = document.getElementById("snd-attachment").value;
    if (file) args.attachment = file;
    // sending leaves this machine and cannot be taken back, so the page always asks first, in every mode
    const where = args.to ? `${c.name}, to ${args.to}` : c.name;
    const shown = `<pre>${esc(args.text)}</pre>${args.attachment ? `<p>Attachment: <code>${esc(args.attachment)}</code></p>` : ""}`;
    const yes = await confirmDialog({ title: `Send through ${where}?`, body: "This leaves your machine and cannot be taken back.", confirm: "Send", extra: shown });
    if (!yes) return;
    let result = await call("send_message", args);
    if (result.status === "preview") result = await call("send_message", args); // an agent-style preview: we already asked
    toast(result.status === "sent" ? "Sent" : `Not sent: ${result.status}`, result.status !== "sent");
  });
}

function connectorRow(c) {
  const ready = c.ready ? '<span class="pill ok">ready</span>' : `<span class="pill warn">${c.secret_env ? `${esc(c.secret_env)} is not set` : "entry not found"}</span>`;
  return `<tr><td>${esc(c.name)}</td><td>${esc(c.kind)}</td><td>${c.targets.map(esc).join(", ") || '<span class="muted">single channel</span>'}</td><td>${c.secret ? `<code>${esc(c.secret)}</code> ` : ""}${ready}</td><td><button class="danger-outline" data-remove="${esc(c.name)}">Remove</button></td></tr>`;
}

async function pageConnectors() {
  const [data, reportList] = await Promise.all([api("/api/connectors"), api("/api/reports")]);
  const rows = data.connectors.map(connectorRow).join("");
  main.innerHTML = `<h1>Connectors</h1><p class="lead">Where messages and reports may go. A secret is never stored here: you give the name of an environment variable and set its value yourself, in the environment where Keel runs.</p>
    <div class="card"><label for="mode"><strong>Sending</strong></label>
      <select id="mode">${Object.entries(MODES).map(([k, v]) => `<option value="${k}" ${k === data.outbound ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></div>
    ${rows ? `<table><thead><tr><th>Name</th><th>Kind</th><th>Targets</th><th>Secret</th><th></th></tr></thead><tbody>${rows}</tbody></table>` : '<p class="muted">No connectors yet.</p>'}
    <details class="card form"><summary>Add or replace a connector</summary>
      <form id="conn-form" autocomplete="off">
        <label for="cn-kind">Kind</label><select id="cn-kind"><option value="telegram">Telegram bot</option><option value="cliq">Zoho Cliq channel webhook</option><option value="email">Email (SMTP)</option></select>
        <label for="cn-name">Name</label><input type="text" id="cn-name" placeholder="telegram" pattern="[a-z0-9][a-z0-9\\-]*" required>
        <span class="hint">Lowercase letters, digits and dashes.</span>
        <div id="cn-secret-row"><label for="cn-source">Where the secret lives</label><select id="cn-source"><option value="env">An environment variable</option><option value="keychain">The system keychain (service name keel)</option></select>
          <label for="cn-secret">Its name</label><input type="text" id="cn-secret" placeholder="TELEGRAM_BOT_TOKEN"><span class="hint" id="cn-secret-hint"></span></div>
        <div id="cn-targets-row"><label for="cn-targets">Who you may message</label><textarea id="cn-targets" placeholder="me=123456789"></textarea><span class="hint" id="cn-targets-hint"></span></div>
        <div id="cn-email"><label for="cn-host">SMTP host</label><input type="text" id="cn-host" placeholder="smtp.example.com">
          <label for="cn-sender">From address</label><input type="text" id="cn-sender" placeholder="me@example.com">
          <label for="cn-security">Security</label><select id="cn-security"><option value="starttls">STARTTLS</option><option value="ssl">SSL</option><option value="none">None (this machine only)</option></select>
          <label for="cn-username">Username (if the server asks for a login)</label><input type="text" id="cn-username"></div>
        <div class="row"><button class="primary" type="submit">Save connector</button></div></form></details>
    <div id="send-box"></div>`;
  document.getElementById("mode").onchange = guard(async (event) => { await api("/api/connectors/outbound", { mode: event.target.value }); toast("Saved"); await pageConnectors(); });
  main.querySelectorAll("[data-remove]").forEach((b) => (b.onclick = guard(async () => {
    if (!(await confirmDialog({ title: `Remove ${b.dataset.remove}?`, body: "Messages can no longer go through it. The secret itself is not touched.", confirm: "Remove" }))) return;
    await api("/api/connectors/remove", { name: b.dataset.remove });
    toast("Removed"); await pageConnectors();
  })));
  const kind = document.getElementById("cn-kind");
  const syncKind = () => {
    const k = kind.value;
    document.getElementById("cn-email").hidden = k !== "email";
    document.getElementById("cn-targets-row").hidden = k === "cliq";
    document.getElementById("cn-targets-hint").textContent = k === "email" ? "One per line: name=address" : "One per line: name=chat id";
  };
  const source = document.getElementById("cn-source");
  const syncSource = () => {
    document.getElementById("cn-secret-hint").textContent = source.value === "env"
      ? "The variable's name only, never its value. Set the value in the environment where Keel runs."
      : "The entry's account name. Add the entry yourself; on macOS: security add-generic-password -s keel -a NAME -w";
  };
  source.onchange = syncSource; syncSource();
  kind.onchange = syncKind; syncKind();
  document.getElementById("conn-form").onsubmit = guard(async (event) => {
    event.preventDefault();
    const targets = {};
    for (const line of document.getElementById("cn-targets").value.split("\n")) {
      const at = line.indexOf("=");
      if (at > 0) targets[line.slice(0, at).trim()] = line.slice(at + 1).trim();
    }
    const secret = document.getElementById("cn-secret").value.trim();
    const body = { kind: kind.value, name: document.getElementById("cn-name").value.trim(), targets };
    body[source.value === "env" ? "secret_env" : "secret_keychain"] = secret; // secret-scan: allow
    if (kind.value === "email") Object.assign(body, { host: document.getElementById("cn-host").value.trim(), sender: document.getElementById("cn-sender").value.trim(), security: document.getElementById("cn-security").value, username: document.getElementById("cn-username").value.trim() });
    await api("/api/connectors/save", body);
    toast("Saved"); await pageConnectors();
  });
  sendBox(document.getElementById("send-box"), data.outbound, data.connectors, reportList.reports, "");
}

async function pageReports() {
  const [list, data] = await Promise.all([api("/api/reports"), api("/api/connectors")]);
  const rows = list.reports.map((r) => `<tr><td><a href="/report/${encodeURIComponent(r.name)}" target="_blank" rel="noopener">${esc(r.name)}</a></td><td>${Math.max(1, Math.round(r.bytes / 1024))} KB</td><td>${esc(new Date(r.modified * 1000).toLocaleString())}</td><td><button data-send="${esc(r.name)}">Send…</button></td></tr>`).join("");
  main.innerHTML = `<h1>Reports</h1><p class="lead">PDF reports made from Markdown with a browser on this machine (Chrome, Chromium, Edge or Brave). They stay in <code>.keel/local/reports</code>, which git ignores.</p>
    ${rows ? `<table><thead><tr><th>Report</th><th>Size</th><th>Made</th><th></th></tr></thead><tbody>${rows}</tbody></table>` : '<p class="muted">No reports yet.</p>'}
    <form class="card form" id="rep-form" autocomplete="off"><h3>New report</h3>
      <label for="rp-title">Title</label><input type="text" id="rp-title" required maxlength="200">
      <label for="rp-md">Content (Markdown)</label><textarea id="rp-md" class="doc-edit" required></textarea>
      <div class="row"><button class="primary" type="submit" id="rp-go">Make PDF</button></div></form>
    <div id="send-box"></div>`;
  const box = document.getElementById("send-box");
  main.querySelectorAll("[data-send]").forEach((b) => (b.onclick = () => { sendBox(box, data.outbound, data.connectors, list.reports, b.dataset.send); box.scrollIntoView({ behavior: "smooth" }); }));
  sendBox(box, data.outbound, data.connectors, list.reports, "");
  document.getElementById("rep-form").onsubmit = guard(async (event) => {
    event.preventDefault();
    const go = document.getElementById("rp-go"); go.disabled = true; go.textContent = "Making…";
    try {
      const title = document.getElementById("rp-title").value.trim();
      await call("render_report", { title, markdown: document.getElementById("rp-md").value });
      toast("Report made"); await pageReports();
    } finally { go.disabled = false; go.textContent = "Make PDF"; }
  });
}

// -- search --------------------------------------------------------------------------------------------------

async function pageSearch(query) {
  const result = await call("search", { query, limit: 20 });
  main.innerHTML = `<h1>Search</h1><p class="lead">${result.count} result(s) for “${esc(query)}”</p>
    ${result.hits.length ? `<ul class="links">${result.hits.map((h) => `<li><a href="#/c/${esc(h.collection)}/${esc(h.id)}">${esc(h.title)}</a> <span class="pill">${esc(h.collection)}</span><div class="muted">${esc(h.description)}</div></li>`).join("")}</ul>` : '<p class="muted">Nothing matched. Try fewer or different words.</p>'}`;
}

// -- setup wizard --------------------------------------------------------------------------------------------

const AGENT_STEPS = [
  { what: "skill", key: "skill", title: "Claude Code skills", text: "Two skills: how to use the Keel tools, and how to onboard a folder." },
  { what: "agents-md", key: "agents_md", title: "AGENTS.md block", text: "The same guidance for Codex and other agents, in a marked block that only Keel edits." },
  { what: "hooks", key: "hooks", title: "Session-start hook", text: "Claude Code runs the briefing at the start of every session, so it always begins informed. Edits .claude/settings.json (everything else in it is kept)." },
];

async function pageSetup() {
  if (!info.workspace) return setupFirstRun();
  const s = await api("/api/setup/status");
  const found = (await api("/api/setup/discover")).candidates;
  const stepClass = (ok) => `step ${ok ? "done" : ""}`;
  const projectsRows = found
    .map((c) => `<label><input type="checkbox" data-path="${esc(c.path)}" ${c.registered ? "checked disabled" : "checked"}> <code>${esc(c.path)}</code> ${c.stack ? `<span class="muted">${esc(c.stack)}</span>` : ""} ${c.registered ? '<span class="pill ok">registered</span>' : ""}</label>`)
    .join("");
  const agentCards = AGENT_STEPS.map((a) => `<div class="card" data-agent="${a.what}">
      <div class="row"><strong>${esc(a.title)}</strong> ${s.agent[a.key] ? '<span class="pill ok">installed</span>' : ""}<span class="spacer"></span>
      <button data-preview="${a.what}">Preview</button> <button class="primary" data-apply="${a.what}" ${s.agent[a.key] ? "disabled" : ""}>Install</button></div>
      <p class="muted">${esc(a.text)}</p><div class="preview"></div></div>`).join("");
  const agentDone = s.agent.skill && s.agent.agents_md && s.agent.hooks;
  main.innerHTML = `<h1>Setup</h1><p class="lead">Each step is safe to repeat. Nothing is written until you press a button.</p>
  <ol class="steps">
    <li class="${stepClass(true)}"><span class="num">1</span><div><h3>Workspace</h3><p>“${esc(info.workspace.name)}” lives in <code>${esc(info.workspace.root)}</code>, which is git-friendly and hidden from your project's own folders.</p></div></li>
    <li class="${stepClass(s.projects.found && s.projects.registered >= s.projects.found)}"><span class="num">2</span><div><h3>Projects</h3>
      <p>Folders that look like projects (a git repository or a build file). Registering them lets the briefing show each one.</p>
      ${found.length ? projectsRows + (found.some((c) => !c.registered) ? '<p><button class="primary" id="register">Register selected</button></p>' : '') : '<p class="muted">No project folders found under this folder.</p>'}</div></li>
    <li class="${stepClass(agentDone)}"><span class="num">3</span><div><h3>Teach your agent</h3><p>Generated from the tool list, so it always matches.</p>${agentCards}</div></li>
    <li class="step"><span class="num">4</span><div><h3>Connect your agent</h3><p>Run this once in a terminal so Claude Code can use Keel's tools. Other agents: register the generic command as an MCP server in their settings.</p>
      <p><strong>Claude Code</strong></p><pre id="cmd-claude">${esc(s.mcp.claude)}</pre><p><button data-copy="cmd-claude">Copy</button></p>
      <p><strong>Any MCP client</strong></p><pre id="cmd-generic">${esc(s.mcp.generic)}</pre><p><button data-copy="cmd-generic">Copy</button></p></div></li>
    <li class="step"><span class="num">5</span><div><h3>Connectors</h3><p>Telegram, Cliq and email are set up on the <a href="#/connectors">Connectors</a> page (or with <code>keel connect</code>).</p></div></li>
    <li class="${stepClass(!s.doctor.errors)}"><span class="num">6</span><div><h3>Health check</h3>
      <p>${s.doctor.errors ? `${s.doctor.errors} error(s)` : "No errors"}, ${s.doctor.warnings} warning(s). <button id="run-doctor">Run the doctor</button></p><div id="doctor-out"></div></div></li>
  </ol>`;
  const register = document.getElementById("register");
  if (register) register.onclick = guard(async () => {
    const paths = [...main.querySelectorAll("input[data-path]:not(:disabled):checked")].map((i) => i.dataset.path);
    const result = await api("/api/setup/discover", { paths });
    toast(`Registered ${result.created} project(s)`);
    await refreshState(); renderNav("#/setup"); pageSetup();
  });
  main.querySelectorAll("[data-preview]").forEach((b) => (b.onclick = guard(async () => {
    const preview = await api(`/api/setup/agent?what=${b.dataset.preview}`);
    const box = b.closest(".card").querySelector(".preview");
    box.innerHTML = preview.files.map((f) => `<p><code>${esc(f.path)}</code> ${f.changed ? "" : '<span class="pill ok">up to date</span>'}</p>${f.changed ? `<pre>${esc(f.diff || f.proposed)}</pre>` : ""}`).join("");
  })));
  main.querySelectorAll("[data-apply]").forEach((b) => (b.onclick = guard(async () => {
    const result = await api("/api/setup/agent", { what: b.dataset.apply });
    toast(result.written.length ? `Wrote ${result.written.join(", ")}` : "Already up to date");
    pageSetup();
  })));
  main.querySelectorAll("[data-copy]").forEach((b) => (b.onclick = guard(async () => {
    await navigator.clipboard.writeText(document.getElementById(b.dataset.copy).textContent);
    toast("Copied");
  })));
  document.getElementById("run-doctor").onclick = guard(async () => {
    const report = await call("doctor");
    document.getElementById("doctor-out").innerHTML = report.findings.length
      ? `<table><tbody>${report.findings.map((f) => `<tr><td><span class="pill ${f.severity === "error" ? "bad" : "warn"}">${esc(f.severity)}</span></td><td><code>${esc(f.where || "workspace")}</code></td><td>${esc(f.message)}</td></tr>`).join("")}</tbody></table>`
      : '<p><span class="pill ok">all clear</span></p>';
    renderHealth();
  });
}

function setupFirstRun() {
  nav.innerHTML = "";
  main.innerHTML = `<h1>Welcome to Keel</h1>
    <p class="lead">One place for what your projects track, shared by you and your AI agents. Let's create a workspace.</p>
    <div class="card"><p>It will live in a hidden <code>.keel</code> folder inside <code>${esc(info.folder)}</code>.</p>
      <label>Name <br><input type="text" id="ws-name" value="${esc(info.folder.split(/[\\/]/).pop())}"></label>
      <label><input type="checkbox" id="ws-preset" checked> Start with todos, RCAs, releases, a changelog, projects and docs</label>
      <label><input type="checkbox" id="ws-dod"> Require a changelog entry before a todo can move to Testing</label>
      <p><button class="primary" id="ws-create">Create workspace</button></p></div>`;
  document.getElementById("ws-create").onclick = guard(async () => {
    await api("/api/setup/init", { name: document.getElementById("ws-name").value, preset: document.getElementById("ws-preset").checked, dod: document.getElementById("ws-dod").checked });
    await refreshState();
    location.hash = "#/setup";
    route();
  });
}

// -- help ----------------------------------------------------------------------------------------------------

async function pageHelp(name) {
  const pages = (await api("/api/help")).pages;
  const current = name || pages[0].name;
  const doc = await api(`/api/help/${encodeURIComponent(current)}`);
  main.innerHTML = `<div class="help"><ul class="pages">${pages.map((p) => `<li><a href="#/help/${esc(p.name)}" class="${p.name === current ? "active" : ""}">${esc(p.title)}</a></li>`).join("")}</ul>
    <div class="doc">${doc.html}</div></div>`;
}

// -- router --------------------------------------------------------------------------------------------------

async function route() {
  const hash = location.hash || "#/home";
  const parts = hash.slice(2).split("/").map(decodeURIComponent);
  try {
    if (!info) await refreshState();
    if (!info.workspace && parts[0] !== "help") { await pageSetup(); return; }
    renderNav("#/" + (["c", "new", "edit"].includes(parts[0]) && parts[1] ? `c/${parts[1]}` : parts[0]));
    renderHealth();
    if (parts[0] === "home") await pageHome(null);
    else if (parts[0] === "c" && parts[2]) await pageItem(parts[1], parts[2]);
    else if (parts[0] === "c") await pageCollection(parts[1]);
    else if (parts[0] === "new") await pageForm(parts[1], null, parts[2]);
    else if (parts[0] === "edit") await pageForm(parts[1], parts[2]);
    else if (parts[0] === "import") await pageImport();
    else if (parts[0] === "connectors") await pageConnectors();
    else if (parts[0] === "reports") await pageReports();
    else if (parts[0] === "search") await pageSearch(parts.slice(1).join("/"));
    else if (parts[0] === "setup") await pageSetup();
    else if (parts[0] === "help") await pageHelp(parts[1]);
    else await pageHome(null);
    main.focus({ preventScroll: true });
  } catch (error) {
    main.innerHTML = `<h1>Something went wrong</h1><p class="muted">${esc(error.message)}</p>`;
  }
}

document.getElementById("search").onsubmit = (event) => {
  event.preventDefault();
  const query = document.getElementById("search-box").value.trim();
  if (query) location.hash = `#/search/${encodeURIComponent(query)}`;
};
// Routes run one after another, so a slow page cannot finish after a newer one and overwrite it.
let routing = Promise.resolve();
const queueRoute = () => (routing = routing.then(route, route));
window.addEventListener("hashchange", queueRoute);
refreshState().then(queueRoute).catch((error) => (main.innerHTML = `<p>${esc(error.message)}</p>`));
