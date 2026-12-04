"use strict";
// Keel's local UI: plain JavaScript, no build step. Everything the page shows comes from the JSON API, which runs
// the same tools and checks as the command line and the agent. Text is always inserted escaped.

const main = document.getElementById("main");
const nav = document.getElementById("nav");
let info = null; // /api/state
let scope = null; // the project the page is filtered to (from the address: #/p/<project>/...), or null
// A link to a page inside the current scope: collections, items and forms keep the project filter
const L = (path) => `#/${scope ? `p/${encodeURIComponent(scope)}/` : ""}${path}`;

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

// -- shell ---------------------------------------------------------------------------------------------------

function renderNav(key) {
  const link = (href, label, extra = "", active = false) =>
    `<a href="${esc(href)}" class="${active ? "active" : ""}">${esc(label)}${extra}</a>`;
  const count = (n) => `<span class="count">${esc(n)}</span>`;
  const projects = (info.projects || []).filter((p) => p.state === "tracked");
  const found = (info.projects || []).filter((p) => p.state === "found").length;
  const counts = info.counts || {};
  const projectLinks = projects.map((p) => link(`#/p/${encodeURIComponent(p.id)}/home`, p.id, count(p.in_flight), scope === p.id)).join("");
  const collections = (info.collections || [])
    .map((c) => link(L(`c/${c.id}`), c.title, count(counts[c.id] ?? c.items), key === `c/${c.id}`))
    .join("");
  nav.innerHTML =
    link(scope ? L("home") : "#/home", scope ? "Overview" : "Home", "", key === "home") +
    `<h4>Projects<button type="button" class="mini" id="add-project" title="Track a folder as a project" aria-label="Track a folder as a project">+</button></h4>` +
    (scope ? link("#/home", "All projects", "", false) : "") +
    (projectLinks || `<p class="muted nav-note">No projects tracked yet.</p>`) +
    (found ? `<a href="#" data-pick class="suggest">${found} folder${found === 1 ? "" : "s"} found</a>` : "") +
    `<h4>${scope ? esc(scope) : "Collections"}${scope ? "" : '<button type="button" class="mini" id="add-collection" title="New collection" aria-label="New collection">+</button>'}</h4>${collections}` +
    `<h4>Keel</h4>` +
    link("#/import", "Import", "", key === "import") +
    link("#/connectors", "Connectors", "", key === "connectors") +
    link("#/reports", "Reports", "", key === "reports") +
    link("#/setup", "Setup", "", key === "setup") +
    link("#/help", "Help", "", key === "help");
  const pick = guard(async () => {
    const paths = await chooseFolders();
    if (!paths) return;
    const result = await api("/api/projects/track", { paths });
    toast(result.tracked.length ? `Tracking ${result.tracked.join(", ")}` : "Already tracked");
    await refreshState(); route();
  });
  document.getElementById("add-project").onclick = pick;
  const addCollection = document.getElementById("add-collection");
  if (addCollection) addCollection.onclick = () => (location.hash = "#/new/collection");
  const suggest = nav.querySelector("[data-pick]");
  if (suggest) suggest.onclick = (event) => { event.preventDefault(); pick(); };
}

async function refreshState() {
  info = await api("/api/state");
  if (info.workspace) await refreshScope();
  document.getElementById("workspace-name").textContent = info.workspace ? info.workspace.name : "";
}

// the project list and the per-collection counts for the current scope
async function refreshScope() {
  info.projects = (await api("/api/projects")).projects;
  info.counts = (await api(`/api/counts${scope ? `?project=${encodeURIComponent(scope)}` : ""}`)).counts;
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
      const items = (s.items || []).map((i) => `<li><a href="${L("c/")}${esc(section.collection)}/${esc(i.id)}">${esc(i.title)}</a></li>`).join("");
      return `<div><strong>${esc(s.title)}</strong> ${UI.pill(s.count)}${items ? `<ul>${items}</ul>` : ""}</div>`;
    })
    .join("");
  const unassigned = section.unassigned ? ` <span class="muted">(${section.unassigned} without a project)</span>` : "";
  return UI.card({ titleHtml: `<h3>${esc(section.title)}${unassigned}</h3>`, html: rows });
}

function pendingCard(pending) {
  const list = [
    ...pending.unregistered.map((u) => `Folder <code>${esc(u.path)}</code> is not registered${u.stack ? ` (${esc(u.stack)})` : ""}`),
    ...pending.projects_without_docs.map((p) => `Project <code>${esc(p)}</code> has no docs yet`),
    ...pending.stale_docs.map((d) => `Doc <code>${esc(d.id)}</code> is stale: ${esc(d.reason)}`),
  ];
  return UI.card({ tone: "warn", html: `<strong>Onboarding is pending.</strong><ul>${list.map((l) => `<li>${l}</li>`).join("")}</ul>${UI.button("Open setup", { kind: "primary", href: "#/setup" })}` });
}

// What is left to set up, from the same checklist the agent reads
async function setupCard() {
  const status = await api("/api/setup/checklist");
  const open = status.steps.filter((step) => step.state !== "done");
  if (!open.length) return "";
  const list = open.map((step) => `<li><strong>${esc(step.title)}</strong>: ${esc(step.detail)}</li>`).join("");
  return UI.card({ tone: "warn", html: `<strong>Finish setting up.</strong> <span class="muted">Agents ${status.mode === "auto" ? "decide and report" : "ask you first"} (<a href="#/setup">change</a>).</span><ul>${list}</ul>${UI.button("Open setup", { kind: "primary", href: "#/setup" })}` });
}

// One project: its details, what is in flight, and its docs
async function projectPanel(id) {
  let item = null;
  try { item = await call("get_item", { collection: "projects", id }); } catch { /* a folder that is only counted, not registered */ }
  const row = (info.projects || []).find((p) => p.id === id);
  const docs = metaOf("docs") ? (await call("list_items", { collection: "docs", project: id, limit: 50 })).items : [];
  const details = UI.kv([
    ["folder", row && row.path && `<code>${esc(row.path)}</code>${row.folder ? "" : ' <span class="pill warn">missing on this machine</span>'}`],
    ["stack", item && item.fields && item.fields.stack && esc(item.fields.stack)],
    ["repository", item && item.fields && item.fields.repository && esc(item.fields.repository)],
    ["tracked", row ? UI.pill(row.state, row.state === "tracked" ? "ok" : "") : ""],
  ]);
  const docList = docs.length
    ? `<ul class="links">${docs.map((d) => `<li><a href="${L("c/")}docs/${esc(d.id)}">${esc(d.title)}</a><div class="muted">${esc(d.description)}</div></li>`).join("")}</ul>`
    : UI.empty("No docs for this project yet. Ask your agent to onboard it, or add one in Docs.");
  return UI.card({ html: details }) + UI.section("Docs") + docList;
}

async function pageHome(project) {
  const briefing = await call("briefing", project ? { project } : { all_projects: true });
  const pending = briefing.onboarding;
  const projects = briefing.projects || [];
  const sum = (key) => projects.reduce((n, p) => n + (p[key] || 0), 0);
  const attention = pending ? pending.unregistered.length + pending.projects_without_docs.length + pending.stale_docs.length : 0;
  const tiles = projects.length && !project
    ? UI.tiles([[projects.length, "Projects", "accent"], [sum("in_flight"), "In flight", "info"], [sum("open"), "Open", "ok"], [attention, "Needs attention", attention ? "warn" : "ok"]])
    : "";
  const table = projects.length && !project
    ? UI.section("Projects") + UI.table(["Project", "In flight", "Open", "Git"], projects.map((p) => ({
        class: "link", "data-project": p.project,
        cells: [esc(p.project), p.in_flight, p.open, p.git ? `${esc(p.git.branch)}, ${p.git.uncommitted} uncommitted` : '<span class="muted">not a repository</span>'],
      })))
    : "";
  const sections = briefing.collections.filter((c) => c.states.some((s) => s.count) || c.unassigned).map(stateBlock).join("");
  const mine = project ? projects.find((p) => p.project === project) : null;
  const projectTiles = mine ? UI.tiles([[mine.in_flight, "In flight", "info"], [mine.open, "Open", "ok"], [mine.git ? mine.git.uncommitted : "-", "Uncommitted", mine.git && mine.git.uncommitted ? "warn" : "ok"]]) : "";
  main.innerHTML = UI.header({
      title: project ? project : info.workspace.name,
      lead: project ? "Everything for this project. The sidebar keeps this filter while you move around." : "What is in flight across the workspace",
      actionsHtml: project ? UI.button("Edit", { href: `#/edit/projects/${encodeURIComponent(project)}` }) + UI.button("Stop tracking", { kind: "danger-outline", id: "untrack" }) : "",
    })
    + (project ? "" : (await setupCard()))
    + tiles + projectTiles + (pending && !project ? pendingCard(pending) : "")
    + (sections || UI.empty(project ? "Nothing is in flight for this project yet." : "Nothing is in flight yet. Add a todo from the Todos collection."))
    + (project ? await projectPanel(project) : table);
  on(main, "tr[data-project]", (tr) => (location.hash = `#/p/${encodeURIComponent(tr.dataset["project"])}/home`));
  const stop = document.getElementById("untrack");
  if (stop) stop.onclick = guard(async () => {
    const answer = await confirmDialog({ title: "Stop tracking this project?", bodyHtml: `“${esc(project)}” leaves the sidebar and the briefing. Its todos, docs and history stay, and its folder is not touched. You can track it again from the folder picker.`, confirm: "Stop tracking" });
    if (!answer) return;
    await api("/api/projects/untrack", { id: project });
    toast("Stopped tracking");
    location.hash = "#/home"; await refreshState(); route();
  });
}

function stateBadge(item) {
  // the state's title (as on the move buttons), not its id
  return item.state ? UI.pill(stateTitle(flowOf(metaOf(item.collection)), item.state)) : "";
}

const metaOf = (id) => (info.collections || []).find((c) => c.id === id);
const flowOf = (meta) => (meta && meta.workflow ? (info.workflows || []).find((w) => w.id === meta.workflow) : null);
const stateTitle = (flow, id) => ((flow && flow.states.find((s) => s.id === id)) || { title: id }).title;
const safeUrl = (u) => (/^https?:\/\//i.test(u || "") ? u : null);
const slugify = (text) => text.toLowerCase().normalize("NFKD").replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60);

function itemRow(item) {
  return { class: "link", "data-id": item.id, cells: [esc(item.title), stateBadge(item), `<span class="muted desc">${esc(item.description)}</span>`] };
}

function renderItems(meta, items, box, flow, select = null) {
  const open = (el) => (el.onclick = () => (location.hash = `${L("c/")}${meta.id}/${el.dataset.id}`));
  if (!items.length) { box.innerHTML = UI.empty("Nothing here."); return; }
  if (meta.view === "cards") {
    box.innerHTML = `<div class="cards">${items.map((i) => UI.card({ link: true, "data-id": i.id, html: `<strong>${esc(i.title)}</strong> ${stateBadge(i)}<p class="muted">${esc(i.description)}</p>` })).join("")}</div>`;
    box.querySelectorAll("[data-id]").forEach(open);
  } else if (meta.view === "links") {
    box.innerHTML = `<ul class="links">${items.map((i) => { const u = safeUrl(i.url); return `<li><a href="${L("c/")}${esc(meta.id)}/${esc(i.id)}">${esc(i.title)}</a>${u ? ` <a class="muted" href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(u)}</a>` : ""}<div class="muted">${esc(i.description)}</div></li>`; }).join("")}</ul>`;
  } else if (meta.view === "tree") {
    const kids = (parent) => items.filter((i) => (i.parent || null) === parent);
    const ids = new Set(items.map((i) => i.id));
    const branch = (parent) => { const list = kids(parent); return list.length ? `<ul class="tree">${list.map((i) => `<li><a href="${L("c/")}${esc(meta.id)}/${esc(i.id)}">${esc(i.title)}</a> ${stateBadge(i)}${branch(i.id)}</li>`).join("")}</ul>` : ""; };
    const orphans = items.filter((i) => i.parent && !ids.has(i.parent));
    box.innerHTML = branch(null) + (orphans.length ? `<ul class="tree">${orphans.map((i) => `<li><a href="${L("c/")}${esc(meta.id)}/${esc(i.id)}">${esc(i.title)}</a></li>`).join("")}</ul>` : "");
  } else {
    const pick = (item) => (select ? `<input type="checkbox" data-select="${esc(item.id)}" aria-label="Select ${esc(item.title)}" ${select.selected.has(item.id) ? "checked" : ""}>` : "");
    box.innerHTML = UI.table(select ? ["", "Title", "State", "Description"] : ["Title", "State", "Description"], items.map((i) => { const row = itemRow(i); return select ? { ...row, cells: [pick(i), ...row.cells] } : row; }));
    box.querySelectorAll("tr[data-id]").forEach(open);
    if (select) box.querySelectorAll("input[data-select]").forEach((c) => {
      c.onclick = (event) => event.stopPropagation(); // ticking a row must not open it
      c.onchange = () => { c.checked ? select.selected.add(c.dataset.select) : select.selected.delete(c.dataset.select); select.onSelect(); };
    });
  }
}

const SORTS = {
  "": ["Default order", null],
  title: ["Title", (a, b) => a.title.localeCompare(b.title)],
  state: ["State", (a, b) => (a.state || "").localeCompare(b.state || "")],
  priority: ["Priority", (a, b) => String((a.fields || {}).priority || "~").localeCompare(String((b.fields || {}).priority || "~"))],
};

// Move several items to one state in a single all-or-nothing call, after a dry run proves it would succeed
async function bulkMove(collection, ids, state) {
  const operations = ids.map((id) => ({ op: "move_item", arguments: { collection, id, to_state: state } }));
  await call("batch", { operations, dry_run: true });
  await call("batch", { operations });
}

async function pageCollection(id) {
  const meta = metaOf(id);
  if (!meta) { main.innerHTML = UI.header({ title: "Not found", lead: `There is no collection called ${id}.` }); return; }
  const data = await call("list_items", { collection: id, limit: 100, ...(scope ? { project: scope } : {}) });
  const flow = flowOf(meta);
  const hasPriority = (meta.fields || []).some((f) => f.name === "priority");
  const actions = (flow && meta.view !== "tree" ? UI.button("Board", { href: L(`board/${id}`) }) : "") + UI.button("New item", { kind: "primary", href: L(`new/${id}`) });
  main.innerHTML = UI.header({ title: meta.title, lead: scope ? `${meta.description} Showing ${scope} only.` : meta.description, actionsHtml: actions })
    + `<div class="row filters"><input type="text" id="filter" placeholder="Filter this list" aria-label="Filter">
      ${flow ? `<select id="state-filter" aria-label="State"><option value="">Any state</option>${UI.options(flow.states.map((s) => [s.id, s.title]))}</select>` : ""}
      <select id="sort" aria-label="Sort by">${UI.options(Object.entries(SORTS).filter(([k]) => k !== "priority" || hasPriority).map(([k, [label]]) => [k, k ? `Sort: ${label}` : "Sort: default"]))}</select></div>
    <div id="bulk" class="bulk" hidden></div>
    <div id="items"></div>
    ${data.truncated ? `<p class="muted">Showing ${data.items.length} of ${data.total}. Use search or a project to narrow it.</p>` : ""}`;
  const box = document.getElementById("items");
  const selected = new Set();
  const bulk = document.getElementById("bulk");
  const targetsOf = () => {
    // states every selected item may move to
    const sets = [...selected].map((sid) => {
      const item = data.items.find((i) => i.id === sid);
      return new Set(flow.moves.filter((m) => (m.from === item.state || m.from === "*") && m.to !== item.state).map((m) => m.to));
    });
    return sets.length ? [...sets[0]].filter((t) => sets.every((x) => x.has(t))) : [];
  };
  const showBulk = () => {
    bulk.hidden = !selected.size || !flow;
    if (bulk.hidden) return;
    const targets = targetsOf();
    bulk.innerHTML = `<strong>${selected.size} selected</strong>
      ${targets.length ? `<select id="bulk-state" aria-label="Move selected to">${UI.options(targets.map((t) => [t, stateTitle(flow, t)]))}</select>${UI.button("Move", { kind: "primary", id: "bulk-go" })}` : '<span class="muted">No state they can all move to.</span>'}
      ${UI.button("Clear", { id: "bulk-clear" })}`;
    document.getElementById("bulk-clear").onclick = () => { selected.clear(); apply(); };
    const go = document.getElementById("bulk-go");
    if (go) go.onclick = guard(async () => {
      const state = document.getElementById("bulk-state").value;
      await bulkMove(id, [...selected], state);
      toast(`Moved ${selected.size} to ${stateTitle(flow, state)}`);
      await refreshState(); pageCollection(id);
    });
  };
  const apply = () => {
    const text = document.getElementById("filter").value.toLowerCase();
    const stateSel = document.getElementById("state-filter");
    const wanted = stateSel ? stateSel.value : "";
    const order = SORTS[document.getElementById("sort").value][1];
    let shown = data.items.filter((i) => (!wanted || i.state === wanted) && (!text || `${i.title} ${i.description}`.toLowerCase().includes(text)));
    if (order) shown = [...shown].sort(order);
    renderItems(meta, shown, box, flow, flow && meta.view === "table" || (flow && !meta.view) ? { selected, onSelect: showBulk } : null);
    showBulk();
  };
  document.getElementById("filter").oninput = apply;
  document.getElementById("sort").onchange = apply;
  if (flow) document.getElementById("state-filter").onchange = apply;
  apply();
}

// A board: one column per state; drag a card to move it (or use its Move select). A refused move shows why.
const COLUMN_CARDS = 15; // a long column (finished work) shows its first cards and a button for the rest

async function pageBoard(id) {
  const meta = metaOf(id);
  const flow = flowOf(meta);
  if (!meta || !flow) { main.innerHTML = UI.header({ title: "No board", lead: "A board needs a collection with states." }); return; }
  const data = await call("list_items", { collection: id, limit: 100, ...(scope ? { project: scope } : {}) });
  const targetsFor = (item) => [...new Set(flow.moves.filter((m) => (m.from === item.state || m.from === "*") && m.to !== item.state).map((m) => m.to))];
  const card = (item) => {
    const priority = (item.fields || {}).priority;
    const options = targetsFor(item);
    return `<article class="kcard" draggable="true" data-id="${esc(item.id)}"><a href="${L(`c/${id}/${esc(item.id)}`)}">${esc(item.title)}</a>
      ${priority ? UI.pill(priority) : ""}${(item.fields || {}).project && !scope ? `<span class="muted"> ${esc(item.fields.project)}</span>` : ""}
      ${options.length ? `<select class="kmove" aria-label="Move ${esc(item.title)} to"><option value="">Move to…</option>${UI.options(options.map((t) => [t, stateTitle(flow, t)]))}</select>` : ""}</article>`;
  };
  main.innerHTML = UI.back(L(`c/${id}`), meta.title) + UI.header({ title: `${meta.title}: board`, lead: scope ? `Showing ${scope} only.` : "Drag a card to another column to move it, or use the Move select. Rules still apply." })
    + `<div class="board">${flow.states.map((st) => {
      const items = data.items.filter((i) => i.state === st.id);
      const shown = items.slice(0, COLUMN_CARDS), hidden = items.slice(COLUMN_CARDS);
      return `<section class="col" data-state="${esc(st.id)}"><h3>${esc(st.title)} ${UI.pill(items.length)}</h3>${shown.map(card).join("") || '<p class="muted empty-col">Empty</p>'}${hidden.length ? `<template>${hidden.map(card).join("")}</template>${UI.button(`Show ${hidden.length} more`, { class: "more", "data-more": true })}` : ""}</section>`;
    }).join("")}</div>`
    + (data.truncated ? `<p class="muted">Showing ${data.items.length} of ${data.total}; pick a project to narrow it.</p>` : "");
  const move = guard(async (itemId, state) => {
    await call("move_item", { collection: id, id: itemId, to_state: state });
    toast(`Moved to ${stateTitle(flow, state)}`);
    await refreshState(); pageBoard(id);
  });
  let dragged = null;
  const wireCards = () => {
    main.querySelectorAll(".kcard").forEach((el) => {
      el.ondragstart = (event) => { dragged = el.dataset.id; event.dataTransfer.setData("text/plain", dragged); el.classList.add("dragging"); };
      el.ondragend = () => { el.classList.remove("dragging"); main.querySelectorAll(".col").forEach((c) => c.classList.remove("over")); };
    });
    main.querySelectorAll(".kmove").forEach((select) => (select.onchange = () => select.value && move(select.closest(".kcard").dataset.id, select.value)));
  };
  wireCards();
  main.querySelectorAll("[data-more]").forEach((button) => (button.onclick = () => {
    const rest = button.previousElementSibling; // the <template> with the hidden cards
    button.insertAdjacentHTML("beforebegin", rest.innerHTML);
    rest.remove(); button.remove(); wireCards();
  }));
  main.querySelectorAll(".col").forEach((col) => {
    col.ondragover = (event) => { event.preventDefault(); col.classList.add("over"); };
    col.ondragleave = () => col.classList.remove("over");
    col.ondrop = (event) => { event.preventDefault(); col.classList.remove("over"); const item = data.items.find((i) => i.id === dragged); if (item && item.state !== col.dataset.state) move(dragged, col.dataset.state); };
  });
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
  const hasNotes = ((meta && meta.fields) || []).some((f) => f.name === "notes");
  const fields = Object.entries(item.fields || {}).filter(([k]) => !(hasNotes && k === "notes")).map(([k, v]) => [(defs.get(k) || {}).label || k, esc(Array.isArray(v) ? v.join(", ") : v)]);
  const url = safeUrl(item.url);
  const details = [
    ["id", esc(item.id)],
    ["parent", item.parent && `<a href="${L("c/")}${esc(collection)}/${esc(item.parent)}">${esc(item.parent)}</a>`],
    ["url", url && `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(url)}</a>`],
    ["path", item.path && esc(item.path)],
    ["verified", item.last_verified && esc(item.last_verified)],
    ["tags", item.tags && item.tags.length && item.tags.map((t) => UI.pill(t)).join(" ")],
    ...fields,
  ];
  main.innerHTML = UI.back(`${L("c/")}${collection}`, meta ? meta.title : collection)
    + UI.header({ title: item.title, lead: item.description, badgeHtml: stateBadge(item),
        actionsHtml: UI.button("Edit", { href: `${L("edit/")}${collection}/${id}` }) + UI.button("Delete", { kind: "danger-outline", id: "delete" }) })
    + (targets.length ? `<div class="row moves"><span class="muted">Move to</span>${targets.map((t) => UI.button(stateTitle(flow, t), { "data-move": t })).join("")}</div>` : "")
    + UI.card({ html: UI.kv(details) })
    + `<div id="doc"></div>`
    + (hasNotes ? UI.section("Notes") + UI.card({ html: ((item.fields || {}).notes ? `<pre class="notes">${esc(item.fields.notes)}</pre>` : '<p class="muted">No notes yet. A note records what was tried or what to do next, so the next session resumes from it.</p>')
        + `<form id="note-form" class="row"><input type="text" id="note-text" placeholder="Add a note" aria-label="Add a note" maxlength="500" required>${UI.submit("Add note", { kind: "" })}</form>` }) : "")
    + UI.section("Sub-items", UI.button("Add", { href: `${L("new/")}${collection}/${id}` }))
    + (children.length ? `<ul class="links">${children.map((c) => `<li><a href="${L("c/")}${esc(collection)}/${esc(c.id)}">${esc(c.title)}</a> ${stateBadge(c)}</li>`).join("")}</ul>` : UI.empty("No sub-items."));
  on(main, "[data-move]", guard(async (b) => {
    await call("move_item", { collection, id, to_state: b.dataset.move });
    toast(`Moved to ${stateTitle(flow, b.dataset.move)}`);
    await refreshState(); pageItem(collection, id);
  }));
  const noteForm = document.getElementById("note-form");
  if (noteForm) noteForm.onsubmit = guard(async (event) => {
    event.preventDefault();
    await call("add_note", { collection, id, text: document.getElementById("note-text").value.trim() });
    toast("Note added"); pageItem(collection, id);
  });
  document.getElementById("delete").onclick = guard(async () => {
    const extraBox = children.length ? `<label><input type="checkbox"> Also delete its ${children.length} sub-item(s)</label>` : "";
    const answer = await confirmDialog({ title: "Delete this item?", bodyHtml: `“${esc(item.title)}” will be removed. This cannot be undone (keep <code>.keel</code> in git if you want a way back).`, confirm: "Delete", extraHtml: extraBox });
    if (!answer) return;
    await api("/api/item/delete", { collection, id, cascade: answer.cascade });
    toast("Deleted");
    await refreshState(); location.hash = `${L("c/")}${collection}`;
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
  box.innerHTML = UI.card({ html: `<div class="row"><strong>Document</strong><span class="spacer"></span>${UI.button("Edit text", { id: "edit-doc" })}</div><div class="doc">${doc.html}</div>` });
  document.getElementById("edit-doc").onclick = () => {
    box.innerHTML = UI.card({ html: `<strong>Edit document</strong> <span class="muted">(Markdown)</span><textarea id="doc-text" class="doc-edit" spellcheck="false">${esc(doc.markdown)}</textarea>
      <div class="row">${UI.button("Save", { kind: "primary", id: "save-doc" })}${UI.button("Cancel", { id: "cancel-doc" })}</div>` });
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
  const masked = value === MASKED;
  const shown = masked ? "" : Array.isArray(value) ? value.join(", ") : value ?? "";
  const base = { id: `f-${def.name}`, label: def.label || def.name, required: Boolean(def.required), value: shown, "data-field": def.name, "data-type": def.type, "data-initial": shown };
  if (def.type === "secret") {
    return UI.field({ ...base, placeholder: editing && masked ? "unchanged (a reference is set)" : "env:NAME", autocomplete: "off",
      hintHtml: '<span class="hint">A reference to an environment variable, like <code>env:STAGING_PASSWORD</code>. Never the password itself.</span>' });
  }
  if (def.type === "number") return UI.field({ ...base, type: "number", step: "any" });
  if (def.type === "date") return UI.field({ ...base, type: "date" });
  if (def.type === "tags") return UI.field({ ...base, placeholder: "comma, separated", hint: "Separate with commas." });
  return UI.field(base);
}

const splitTags = (text) => [...new Set(text.split(",").map((t) => t.trim()).filter(Boolean))];

async function pageForm(collection, id, parentPreset) {
  const meta = metaOf(collection);
  if (!meta) { main.innerHTML = UI.header({ title: "Not found" }); return; }
  const editing = Boolean(id);
  const inProject = scope && (meta.fields || []).some((f) => f.name === "project");
  const item = editing ? await call("get_item", { collection, id }) : { fields: inProject ? { project: scope } : {}, parent: parentPreset || "" };
  const others = (await call("list_items", { collection, limit: 100 })).items.filter((i) => i.id !== id);
  const parents = UI.options([["", "(none)"], ...others.map((i) => [i.id, i.title])], item.parent || "");
  const defs = meta.fields || [];
  const backHref = `${L("c/")}${collection}${editing ? "/" + id : ""}`;
  main.innerHTML = UI.back(backHref, "Back") + UI.header({ title: `${editing ? "Edit" : "New"} ${editing ? item.title : meta.title.replace(/s$/, "")}` })
    + `<form class="card form" id="item-form" autocomplete="off">`
    + UI.field({ id: "title", label: "Title", value: item.title || "", required: true })
    + (editing
      ? `<label>Id</label><code>${esc(id)}</code>`
      : UI.field({ id: "id", label: "Id", star: true, placeholder: "made from the title", pattern: "[a-z0-9][a-z0-9\\-]*", hint: "Lowercase letters, digits and hyphens. Fixed once created." }))
    + UI.field({ id: "description", label: "Description", type: "textarea", value: item.description || "", required: true, hint: "What this is and when to use it. Your agent reads this, so write it so someone could understand it cold." })
    + defs.map((d) => fieldInput(d, (item.fields || {})[d.name], editing)).join("")
    + UI.details("More",
        UI.field({ id: "parent", label: "Parent", type: "select", optionsHtml: parents })
        + UI.field({ id: "url", label: "URL", value: item.url || "", placeholder: "https://" })
        + UI.field({ id: "path", label: "File path", value: item.path || "" })
        + UI.field({ id: "tags", label: "Tags", value: (item.tags || []).join(", "), placeholder: "comma, separated" })
        + UI.field({ id: "last_verified", label: "Last verified", type: "date", value: item.last_verified || "" }))
    + `<div class="row">${UI.submit(editing ? "Save" : "Create")}${UI.button("Cancel", { href: backHref })}</div></form>`;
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
    location.hash = `${L("c/")}${collection}/${newId}`;
  });
}

// -- new collection -----------------------------------------------------------------------------------------

const FIELD_TYPES = ["text", "url", "path", "number", "date", "tags", "secret"];

async function pageNewCollection() {
  const fieldRow = () => `<div class="row field-row"><input type="text" data-fname placeholder="name (letters, digits, _)" pattern="[a-z][a-z0-9_]*" aria-label="Field name">
    <select data-ftype aria-label="Field type">${UI.options(FIELD_TYPES)}</select>
    <label><input type="checkbox" data-freq> required</label>${UI.button("Remove", { "data-fremove": true })}</div>`;
  const workflows = [["", "(no states)"], ...(info.workflows || []).map((w) => [w.id, w.title || w.id])];
  main.innerHTML = UI.back("#/home", "Back") + UI.header({ title: "New collection", lead: "A collection is a kind of thing you track: test accounts, product links, API references. Give it fields for what you want to record about each one." })
    + `<form class="card form" id="collection-form" autocomplete="off">`
    + UI.field({ id: "c-title", label: "Title", required: true, placeholder: "Product links" })
    + UI.field({ id: "c-id", label: "Id", star: true, placeholder: "made from the title", pattern: "[a-z0-9][a-z0-9\\-]*", hint: "Lowercase letters, digits and hyphens. Fixed once created." })
    + UI.field({ id: "c-description", label: "Description", type: "textarea", required: true, hint: "What belongs here. Your agent reads this to decide what to put in it." })
    + UI.field({ id: "c-view", label: "Shown as", type: "select", optionsHtml: UI.options([["table", "Table"], ["cards", "Cards"], ["links", "Links"], ["tree", "Tree (items with parents)"]]) })
    + UI.field({ id: "c-workflow", label: "States", type: "select", optionsHtml: UI.options(workflows), hint: "Pick a workflow to give items states you can move them through." })
    + UI.field({ id: "c-sensitive", label: "Sensitive (titles are kept out of the briefing)", type: "checkbox" })
    + `<h3>Fields</h3><div id="field-rows">${fieldRow()}</div><p>${UI.button("Add a field", { id: "add-field" })}</p>`
    + `<div class="row">${UI.submit("Create")}${UI.button("Cancel", { href: "#/home" })}</div></form>`;
  const rows = document.getElementById("field-rows");
  const wire = () => rows.querySelectorAll("[data-fremove]").forEach((b) => (b.onclick = () => b.closest(".field-row").remove()));
  wire();
  document.getElementById("add-field").onclick = () => { rows.insertAdjacentHTML("beforeend", fieldRow()); wire(); };
  let touched = false;
  document.getElementById("c-id").oninput = () => (touched = true);
  document.getElementById("c-title").oninput = (e) => { if (!touched) document.getElementById("c-id").value = slugify(e.target.value); };
  document.getElementById("collection-form").onsubmit = guard(async (event) => {
    event.preventDefault();
    const fields = [...rows.querySelectorAll(".field-row")].map((r) => ({ name: r.querySelector("[data-fname]").value.trim(), type: r.querySelector("[data-ftype]").value, required: r.querySelector("[data-freq]").checked })).filter((f) => f.name);
    const args = { id: document.getElementById("c-id").value.trim() || slugify(document.getElementById("c-title").value), title: document.getElementById("c-title").value.trim(), description: document.getElementById("c-description").value.trim(), view: document.getElementById("c-view").value, sensitive: document.getElementById("c-sensitive").checked };
    if (fields.length) args.fields = fields;
    const workflow = document.getElementById("c-workflow").value;
    if (workflow) args.workflow = workflow;
    await call("add_collection", args);
    toast("Collection created");
    await refreshState();
    location.hash = `#/c/${args.id}`;
  });
}

// -- import --------------------------------------------------------------------------------------------------

async function pageImport() {
  const options = UI.options(info.collections.map((c) => [c.id, c.title]));
  main.innerHTML = UI.header({ title: "Import", lead: "Bring in what you already have. Nothing is written until you have seen the preview and press Import." })
    + `<form class="card form" id="import-form" autocomplete="off">`
    + UI.field({ id: "imp-kind", label: "What are you importing?", type: "select", optionsHtml: UI.options([["checklist", "A Markdown checklist (- [ ] and - [x] lines), one item per line"], ["docs", "A folder of Markdown files, one item per file"]]) })
    + UI.field({ id: "imp-path", star: false, label: "Path inside your project folder", required: true, placeholder: "notes/backlog.md", hintHtml: `<span class="hint">Relative to <code>${esc(info.workspace.project_dir)}</code>. Files outside it are refused. A folder of Markdown files is linked, not copied: each item points at its file, so keep the files where they are.</span>` })
    + UI.field({ id: "imp-collection", label: "Into which collection", type: "select", optionsHtml: options })
    + UI.field({ id: "imp-project", label: "Project name (optional)", placeholder: "android", wrapId: "imp-project-row" })
    + UI.field({ id: "imp-overwrite", label: "Replace items that already exist and differ", type: "checkbox" })
    + `<div class="row">${UI.submit("Preview")}</div></form><div id="imp-out"></div>`;
  const kind = document.getElementById("imp-kind");
  const sync = () => (document.getElementById("imp-project-row").hidden = kind.value !== "checklist");
  kind.onchange = sync; sync();
  const run = async (apply) => {
    const body = { kind: kind.value, path: document.getElementById("imp-path").value.trim(), collection: document.getElementById("imp-collection").value, project: document.getElementById("imp-project").value.trim(), overwrite: document.getElementById("imp-overwrite").checked, apply };
    document.getElementById("imp-out").innerHTML = ""; // a failed preview must not leave the last one (and its button) on screen
    const r = await api("/api/import", body);
    const lines = [["to create", r.created], ["to update", r.updated], ["unchanged", r.unchanged], ["already there", r.skipped]];
    const out = document.getElementById("imp-out");
    out.innerHTML = UI.card({ html: `<strong>${r.applied ? "Imported" : "Preview"}</strong>
      <p>${lines.map(([label, list]) => `${list.length} ${r.applied && label === "to create" ? "created" : r.applied && label === "to update" ? "updated" : label}`).join(", ")}${r.problems.length ? `, ${UI.pill(`${r.problems.length} problem(s)`, "bad")}` : ""}</p>
      ${r.problems.length ? `<ul>${r.problems.map((p) => `<li>${esc(p)}</li>`).join("")}</ul>` : ""}
      ${r.warnings && r.warnings.length ? `<ul>${r.warnings.map((w) => `<li>${UI.pill("warning", "warn")} ${esc(w)}</li>`).join("")}</ul>` : ""}
      ${!r.applied && (r.created.length || r.updated.length) ? UI.button("Import now", { kind: "primary", id: "imp-go" }) : ""}` });
    const go = document.getElementById("imp-go");
    if (go) go.onclick = guard(async () => { await run(true); await refreshState(); renderNav("import"); });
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
  if (!connectors.length) { box.innerHTML = UI.empty("Add a connector on the Connectors page to send a message or a report."); return; }
  if (outbound === "off") { box.innerHTML = UI.empty("Sending is off. Switch it to Confirm or On on the Connectors page to send.", UI.button("Open Connectors", { href: "#/connectors" })); return; }
  box.innerHTML = `<form class="card form" id="send-form" autocomplete="off"><h3>Send a message</h3>`
    + UI.field({ id: "snd-connector", label: "Through", type: "select", optionsHtml: UI.options(connectors.map((c) => [c.name, `${c.name} (${c.kind})`])) })
    + UI.field({ id: "snd-to", label: "To", type: "select" })
    + UI.field({ id: "snd-subject", label: "Subject (email)", value: "Message from Keel", wrapId: "snd-subject-row" })
    + UI.field({ id: "snd-text", star: false, label: "Message", type: "textarea", required: true })
    + UI.field({ id: "snd-attachment", label: "Attach a report", type: "select", optionsHtml: UI.options([["", "No attachment"], ...reports.map((r) => r.name)], attachment) })
    + `<div class="row">${UI.submit("Send")}</div></form>`;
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
    const yes = await confirmDialog({ title: `Send through ${where}?`, bodyHtml: "This leaves your machine and cannot be taken back.", confirm: "Send", extraHtml: shown, kind: "primary" });
    if (!yes) return;
    let result = await call("send_message", args);
    if (result.status === "preview") result = await call("send_message", args); // an agent-style preview: we already asked
    toast(result.status === "sent" ? "Sent" : `Not sent: ${result.status}`, result.status !== "sent");
  });
}

function connectorRow(c) {
  const ready = c.ready ? UI.pill("ready", "ok") : UI.pill(c.secret_env ? `${c.secret_env} is not set` : "entry not found", "warn");
  return [esc(c.name), esc(c.kind), c.targets.map(esc).join(", ") || '<span class="muted">single channel</span>', `${c.secret ? `<code>${esc(c.secret)}</code> ` : ""}${ready}`, UI.button("Remove", { kind: "danger-outline", "data-remove": c.name })];
}

async function pageConnectors() {
  const [data, reportList] = await Promise.all([api("/api/connectors"), api("/api/reports")]);
  const rows = data.connectors.map(connectorRow);
  const connectorForm = `<form id="conn-form" autocomplete="off">`
    + UI.field({ id: "cn-kind", label: "Kind", type: "select", optionsHtml: UI.options([["telegram", "Telegram bot"], ["cliq", "Zoho Cliq channel webhook"], ["email", "Email (SMTP)"]]) })
    + UI.field({ id: "cn-name", star: false, label: "Name", required: true, placeholder: "telegram", pattern: "[a-z0-9][a-z0-9\\-]*", hint: "Lowercase letters, digits and dashes." })
    + `<div id="cn-secret-row">`
    + UI.field({ id: "cn-source", label: "Where the secret lives", type: "select", optionsHtml: UI.options([["env", "An environment variable"], ["keychain", "The system keychain (service name keel)"]]) })
    + UI.field({ id: "cn-secret", label: "Its name", placeholder: "TELEGRAM_BOT_TOKEN", hintHtml: '<span class="hint" id="cn-secret-hint"></span>' })
    + `</div>`
    + UI.field({ id: "cn-targets", label: "Who you may message", type: "textarea", placeholder: "me=123456789", hintHtml: '<span class="hint" id="cn-targets-hint"></span>', wrapId: "cn-targets-row" })
    + `<div id="cn-email">`
    + UI.field({ id: "cn-host", label: "SMTP host", placeholder: "smtp.example.com" })
    + UI.field({ id: "cn-sender", label: "From address", placeholder: "me@example.com" })
    + UI.field({ id: "cn-security", label: "Security", type: "select", optionsHtml: UI.options([["starttls", "STARTTLS"], ["ssl", "SSL"], ["none", "None (this machine only)"]]) })
    + UI.field({ id: "cn-username", label: "Username (if the server asks for a login)" })
    + `</div><div class="row">${UI.submit("Save connector")}</div></form>`;
  main.innerHTML = UI.header({ title: "Connectors", lead: "Where messages and reports may go. A secret is never stored here: you give the name of an environment variable and set its value yourself, in the environment where Keel runs." })
    + UI.card({ html: UI.field({ id: "mode", label: "Sending", type: "select", optionsHtml: UI.options(Object.entries(MODES), data.outbound) }) })
    + (rows.length ? UI.table(["Name", "Kind", "Targets", "Secret", ""], rows) : UI.empty("No connectors yet."))
    + `<div class="card form">${UI.details("Add or replace a connector", connectorForm)}</div><div id="send-box"></div>`;
  document.getElementById("mode").onchange = guard(async (event) => { await api("/api/connectors/outbound", { mode: event.target.value }); toast("Saved"); await pageConnectors(); });
  on(main, "[data-remove]", guard(async (b) => {
    if (!(await confirmDialog({ title: `Remove ${b.dataset.remove}?`, bodyHtml: "Messages can no longer go through it. The secret itself is not touched.", confirm: "Remove" }))) return;
    await api("/api/connectors/remove", { name: b.dataset.remove });
    toast("Removed"); await pageConnectors();
  }));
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
  const rows = list.reports.map((r) => [`<a href="/report/${encodeURIComponent(r.name)}" target="_blank" rel="noopener">${esc(r.name)}</a>`, `${Math.max(1, Math.round(r.bytes / 1024))} KB`, esc(new Date(r.modified * 1000).toLocaleString()), UI.button("Send…", { "data-send": r.name })]);
  main.innerHTML = UI.header({ title: "Reports", leadHtml: '<p class="lead">PDF reports made from Markdown with a browser on this machine (Chrome, Chromium, Edge or Brave). They stay in <code>.keel/local/reports</code>, which git ignores.</p>' })
    + (rows.length ? UI.table(["Report", "Size", "Made", ""], rows) : UI.empty("No reports yet."))
    + `<form class="card form" id="rep-form" autocomplete="off"><h3>New report</h3>`
    + UI.field({ id: "rp-title", star: false, label: "Title", required: true, maxlength: "200" })
    + UI.field({ id: "rp-md", star: false, label: "Content (Markdown)", type: "textarea", required: true, class: "doc-edit" })
    + `<div class="row">${UI.submit("Make PDF", { id: "rp-go" })}</div></form><div id="send-box"></div>`;
  const box = document.getElementById("send-box");
  on(main, "[data-send]", (b) => { sendBox(box, data.outbound, data.connectors, list.reports, b.dataset["send"]); box.scrollIntoView({ behavior: "smooth" }); });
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
  main.innerHTML = UI.header({ title: "Search", lead: `${result.count} result(s) for “${query}”` })
    + (result.hits.length ? `<ul class="links">${result.hits.map((h) => `<li><a href="${L("c/")}${esc(h.collection)}/${esc(h.id)}">${esc(h.title)}</a> ${UI.pill(h.collection)}<div class="muted">${esc(h.description)}</div></li>`).join("")}</ul>` : UI.empty("Nothing matched. Try fewer or different words."));
}

// -- setup wizard --------------------------------------------------------------------------------------------

const AGENT_STEPS = [
  { what: "skill", key: "skill", title: "Claude Code skills", text: "Two skills: how to use the Keel tools, and how to onboard a folder." },
  { what: "agents-md", key: "agents_md", title: "AGENTS.md block", text: "The same guidance for Codex and other agents, in a marked block that only Keel edits." },
  { what: "mcp", key: "mcp", title: "MCP server registration", text: "Registers Keel's tools for Claude Code in .mcp.json (Claude asks you to approve it the first time). Needs keel on your PATH. Other MCP clients: use the command below." },
  { what: "hooks", key: "hooks", title: "Session-start hook", text: "Claude Code runs the briefing at the start of every session, so it always begins informed. Edits .claude/settings.json (everything else in it is kept)." },
];

async function pageSetup() {
  if (!info.workspace) return setupFirstRun();
  const s = await api("/api/setup/status");
  const checklist = await api("/api/setup/checklist");
  const found = (await api("/api/setup/discover")).candidates;
  const projectsRows = found
    .map((c) => `<label><input type="checkbox" data-path="${esc(c.path)}" ${c.registered ? "checked disabled" : "checked"}> <code>${esc(c.path)}</code> ${c.stack ? `<span class="muted">${esc(c.stack)}</span>` : ""} ${c.registered ? UI.pill("registered", "ok") : ""}</label>`)
    .join("");
  const agentCards = AGENT_STEPS.map((a) => UI.card({ "data-agent": a.what, html: `
      <div class="row"><strong>${esc(a.title)}</strong> ${s.agent[a.key] ? UI.pill("installed", "ok") : ""}<span class="spacer"></span>
      ${UI.button("Preview", { "data-preview": a.what })} ${UI.button("Install", { kind: "primary", "data-apply": a.what, disabled: Boolean(s.agent[a.key]) })}</div>
      <p class="muted">${esc(a.text)}</p><div class="preview"></div>` })).join("");
  const agentDone = s.agent.skill && s.agent.agents_md && s.agent.hooks && s.agent.mcp;
  const allRegistered = s.projects.found && s.projects.registered >= s.projects.found;
  const tone = { done: "ok", pending: "warn", decide: "warn" };
  const modeCard = UI.card({ html: `<div class="row"><strong>How your agent handles setup</strong><span class="spacer"></span>
      <select id="setup-mode" aria-label="Agent setup mode">${UI.options([["ask", "Ask me first"], ["auto", "Decide and report"]], checklist.mode)}</select></div>
    <p class="muted">${esc(checklist.summary)}. In <em>ask</em> mode an agent puts each decision to you; in <em>auto</em> it applies the defaults and tells you what it did. It never moves your folders or writes secrets.</p>
    <ul class="checklist">${checklist.steps.map((step) => `<li>${UI.pill(step.state, tone[step.state] || "")} <strong>${esc(step.title)}</strong> <span class="muted">${esc(step.detail)}</span></li>`).join("")}</ul>` });
  main.innerHTML = UI.header({ title: "Setup", lead: "Each step is safe to repeat. Nothing is written until you press a button." }) + modeCard + UI.steps([
    UI.step(1, "Workspace", `<p>“${esc(info.workspace.name)}” lives in <code>${esc(info.workspace.root)}</code>, which is git-friendly and hidden from your project's own folders.</p>`, true),
    UI.step(2, "Projects", `<p>Folders that look like projects (a git repository or a build file). Registering them lets the briefing show each one.</p>
      ${found.length ? projectsRows + (found.some((c) => !c.registered) ? `<p>${UI.button("Register selected", { kind: "primary", id: "register" })}</p>` : "") : '<p class="muted">No project folders found under this folder.</p>'}`, allRegistered),
    UI.step(3, "Teach your agent", `<p>Generated from the tool list, so it always matches.</p>${agentCards}`, agentDone),
    UI.step(4, "Connect your agent", `<p>Run this once in a terminal so Claude Code can use Keel's tools. Other agents: register the generic command as an MCP server in their settings.</p>
      <p><strong>Claude Code</strong></p>${UI.code("cmd-claude", s.mcp.claude)}<p><strong>Any MCP client</strong></p>${UI.code("cmd-generic", s.mcp.generic)}`),
    UI.step(5, "Connectors", '<p>Telegram, Cliq and email are set up on the <a href="#/connectors">Connectors</a> page (or with <code>keel connect</code>).</p>'),
    UI.step(6, "Health check", `<p>${s.doctor.errors ? `${s.doctor.errors} error(s)` : "No errors"}, ${s.doctor.warnings} warning(s). ${UI.button("Run the doctor", { id: "run-doctor" })}</p><div id="doctor-out"></div>`, !s.doctor.errors),
  ]);
  document.getElementById("setup-mode").onchange = guard(async (event) => {
    await api("/api/setup/mode", { mode: event.target.value });
    toast(event.target.value === "auto" ? "Agents will decide and report" : "Agents will ask you first");
    pageSetup();
  });
  const register = document.getElementById("register");
  if (register) register.onclick = guard(async () => {
    const paths = [...main.querySelectorAll("input[data-path]:not(:disabled):checked")].map((i) => i.dataset.path);
    const result = await api("/api/setup/discover", { paths });
    toast(`Registered ${result.created} project(s)`);
    await refreshState(); renderNav("setup"); pageSetup();
  });
  on(main, "[data-preview]", guard(async (b) => {
    const preview = await api(`/api/setup/agent?what=${b.dataset.preview}`);
    const box = b.closest(".card").querySelector(".preview");
    box.innerHTML = preview.files.map((f) => `<p><code>${esc(f.path)}</code> ${f.changed ? "" : UI.pill("up to date", "ok")}</p>${f.changed ? `<pre>${esc(f.diff || f.proposed)}</pre>` : ""}`).join("");
  }));
  on(main, "[data-apply]", guard(async (b) => {
    const result = await api("/api/setup/agent", { what: b.dataset.apply });
    toast(result.written.length ? `Wrote ${result.written.join(", ")}` : "Already up to date");
    pageSetup();
  }));
  on(main, "[data-copy]", guard(async (b) => {
    await navigator.clipboard.writeText(document.getElementById(b.dataset.copy).textContent);
    toast("Copied");
  }));
  document.getElementById("run-doctor").onclick = guard(async () => {
    const report = await call("doctor");
    document.getElementById("doctor-out").innerHTML = report.findings.length
      ? UI.table([], report.findings.map((f) => [UI.pill(f.severity, f.severity === "error" ? "bad" : "warn"), `<code>${esc(f.where || "workspace")}</code>`, esc(f.message)]))
      : `<p>${UI.pill("all clear", "ok")}</p>`;
    renderHealth();
  });
}

function setupFirstRun() {
  nav.innerHTML = "";
  main.innerHTML = UI.header({ title: "Welcome to Keel", lead: "One place for what your projects track, shared by you and your AI agents. Let's create a workspace." })
    + UI.card({ html: `<p>It will live in a hidden <code>.keel</code> folder inside <code>${esc(info.folder)}</code>.</p>`
      + UI.field({ id: "ws-name", label: "Name", value: info.folder.split(/[\\/]/).pop() })
      + UI.field({ id: "ws-preset", label: "Start with todos, RCAs, releases, a changelog, projects and docs", type: "checkbox", value: true })
      + UI.field({ id: "ws-dod", label: "Require a changelog entry before a todo can move to Testing", type: "checkbox" })
      + `<p>${UI.button("Create workspace", { kind: "primary", id: "ws-create" })}</p>`, class: "form" });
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
  let parts = hash.slice(2).split("/").map(decodeURIComponent);
  const before = scope;
  scope = null;
  if (parts[0] === "p" && parts[1]) { scope = parts[1]; parts = parts.slice(2); }
  if (!parts.length) parts = ["home"];
  try {
    if (!info) await refreshState();
    else if (info.workspace && (scope !== before || !info.counts)) await refreshScope();
    if (!info.workspace && parts[0] !== "help") { await pageSetup(); return; }
    const key = ["c", "new", "edit", "board"].includes(parts[0]) && parts[1] ? `c/${parts[1]}` : parts[0];
    renderNav(key);
    renderHealth();
    if (parts[0] === "home") await pageHome(scope);
    else if (parts[0] === "c" && parts[2]) await pageItem(parts[1], parts[2]);
    else if (parts[0] === "c") await pageCollection(parts[1]);
    else if (parts[0] === "board") await pageBoard(parts[1]);
    else if (parts[0] === "new" && parts[1] === "collection") await pageNewCollection();
    else if (parts[0] === "new") await pageForm(parts[1], null, parts[2]);
    else if (parts[0] === "edit") await pageForm(parts[1], parts[2]);
    else if (parts[0] === "import") await pageImport();
    else if (parts[0] === "connectors") await pageConnectors();
    else if (parts[0] === "reports") await pageReports();
    else if (parts[0] === "search") await pageSearch(parts.slice(1).join("/"));
    else if (parts[0] === "setup") await pageSetup();
    else if (parts[0] === "help") await pageHelp(parts[1]);
    else await pageHome(scope);
    main.focus({ preventScroll: true });
  } catch (error) {
    main.innerHTML = UI.header({ title: "Something went wrong", lead: error.message });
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
