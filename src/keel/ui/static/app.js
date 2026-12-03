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
  return item.state ? `<span class="pill">${esc(item.state)}</span>` : "";
}

async function pageCollection(id) {
  const meta = info.collections.find((c) => c.id === id);
  if (!meta) { main.innerHTML = `<h1>Not found</h1><p class="muted">There is no collection called ${esc(id)}.</p>`; return; }
  const data = await call("list_items", { collection: id, limit: 100 });
  const rows = data.items
    .map((i) => `<tr class="link" data-id="${esc(i.id)}"><td>${esc(i.title)}</td><td>${stateBadge(i)}</td><td class="muted">${esc(i.description)}</td></tr>`)
    .join("");
  main.innerHTML = `<h1>${esc(meta.title)}</h1><p class="lead">${esc(meta.description)}</p>
    ${data.items.length ? `<table><thead><tr><th>Title</th><th>State</th><th>Description</th></tr></thead><tbody>${rows}</tbody></table>` : '<p class="muted">No items yet.</p>'}
    ${data.truncated ? `<p class="muted">Showing ${data.items.length} of ${data.total}.</p>` : ""}`;
  main.querySelectorAll("tr[data-id]").forEach((tr) => (tr.onclick = () => (location.hash = `#/c/${id}/${tr.dataset.id}`)));
}

async function pageItem(collection, id) {
  const item = await call("get_item", { collection, id });
  const fields = Object.entries(item.fields || {}).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(Array.isArray(v) ? v.join(", ") : v)}</dd>`).join("");
  const extra = ["parent", "url", "path", "last_verified"].filter((k) => item[k]).map((k) => `<dt>${esc(k)}</dt><dd>${esc(item[k])}</dd>`).join("");
  main.innerHTML = `<p><a href="#/c/${esc(collection)}">← ${esc(collection)}</a></p>
    <div class="row"><h1>${esc(item.title)}</h1>${stateBadge(item)}</div>
    <p class="lead">${esc(item.description)}</p>
    <div class="card"><dl class="kv"><dt>id</dt><dd>${esc(item.id)}</dd>${extra}${fields}</dl></div>`;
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
    <li class="step"><span class="num">5</span><div><h3>Connectors</h3><p>Telegram, Cliq and email are set up with <code>keel connect</code> for now; a page for it is next.</p></div></li>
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
    renderNav("#/" + (parts[0] === "c" && parts[1] ? `c/${parts[1]}` : parts[0]));
    renderHealth();
    if (parts[0] === "home") await pageHome(null);
    else if (parts[0] === "c" && parts[2]) await pageItem(parts[1], parts[2]);
    else if (parts[0] === "c") await pageCollection(parts[1]);
    else if (parts[0] === "setup") await pageSetup();
    else if (parts[0] === "help") await pageHelp(parts[1]);
    else await pageHome(null);
    main.focus({ preventScroll: true });
  } catch (error) {
    main.innerHTML = `<h1>Something went wrong</h1><p class="muted">${esc(error.message)}</p>`;
  }
}

window.addEventListener("hashchange", route);
refreshState().then(route).catch((error) => (main.innerHTML = `<p>${esc(error.message)}</p>`));
