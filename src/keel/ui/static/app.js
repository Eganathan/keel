"use strict";
// Keel's local UI: plain JavaScript, no build step. Everything the page shows comes from the JSON API, which runs
// the same tools and checks as the command line and the agent. Text is always inserted escaped.

const main = document.getElementById("main");
const nav = document.getElementById("nav");
let info = null; // /api/state
let scope = null; // the project the page is filtered to (from the address: #/p/<project>/...), or null
// A link to a page inside the current scope: collections, items and forms keep the project filter
const L = (path) => `#/${scope ? `p/${encodeURIComponent(scope)}/` : ""}${path}`;

// The health pill is checked on load and after something changed, not on every page switch: the check reads the
// whole workspace, and it slowed down the page being opened.
const READS = new Set(["doctor", "briefing", "list_items", "get_item", "search", "get_schema", "get_context", "get_history", "setup_status", "list_collections"]);
let healthStale = true;

// Each navigation takes a turn. A page still loading when the next one is asked for is dropped at its next read, so
// nothing waits behind it and it can never draw over the newer page. The frame's own reads are always finished.
let turn = 0;
let reading = new AbortController(); // cancels the reads of the page being left
const gone = () => new Promise(() => {}); // never settles: the page that asked is no longer shown
const FRAME = ["/api/state", "/api/projects", "/api/counts", "/api/pins"];
const isPageRead = (path, body) => body === undefined
  ? !FRAME.some((p) => path.startsWith(p))
  : path === "/api/call" && READS.has(body.tool) && body.tool !== "doctor";

async function api(path, body) {
  const mine = turn;
  const options = { headers: { "X-Keel": "1" }, credentials: "same-origin" };
  if (body !== undefined) {
    options.method = "POST";
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  if (body !== undefined && path !== "/api/call" && path !== "/api/render") healthStale = true; // a change outside the tools
  else if (body !== undefined && !READS.has(body.tool)) healthStale = true;
  const page = isPageRead(path, body);
  if (page) options.signal = reading.signal;
  let response, data;
  try {
    response = await fetch(path, options);
    const type = response.headers.get("Content-Type") || "";
    data = type.includes("json") ? await response.json() : { error: await response.text() };
  } catch (error) {
    if (error.name === "AbortError") return gone();
    throw error;
  }
  if (page && mine !== turn) return gone();
  if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`);
  return data;
}
const call = (tool, args = {}) => api("/api/call", { tool, arguments: args }).then((r) => r.result);
// What a list shows of a description: its first line of text, without Markdown marks.
const gist = (text) => ((text || "").split("\n").find((l) => l.trim() && !/^\s*#/.test(l)) || "").replace(/^\s*([-*+>]|\d+[.)])\s+/, "").replace(/\*\*|`/g, "");

// -- shell ---------------------------------------------------------------------------------------------------

// -- quick links in the sidebar: pinned groups expand in place; links open in a new tab ------------------------

const QL_CAP = 8; // pinned entries shown before "Show more"
const qlOpen = () => { try { return new Set(JSON.parse(sessionStorage.getItem("keel-ql") || "[]")); } catch { return new Set(); } };
const qlSave = (open) => sessionStorage.setItem("keel-ql", JSON.stringify([...open]));

function qlLink(entry, extra = "") {
  const href = entry.url;
  if (!href) return `<span class="ql-link muted" title="${esc(entry.description)}">${esc(entry.title)}</span>`;
  return `<a class="ql-link ${extra}" href="${esc(href)}" target="_blank" rel="noopener noreferrer" title="${esc(entry.description)}">${esc(entry.title)}<span class="ext" aria-hidden="true">↗</span></a>`;
}

function quickLinksNav(key) {
  const pins = info.pins || { installed: false, pinned: [] };
  if (pins.installed && !pins.pinned.length) return ""; // nothing to show: they are managed in Settings
  if (!pins.installed) return `<h4>Quick links</h4><button type="button" class="mini wide" id="add-quick-links" title="Pin the places your work lives">+ Add quick links</button>`;
  const open = qlOpen();
  const entry = (e) => e.children.length
    ? `<div class="ql-group"><button type="button" class="ql-head" data-ql="${esc(e.id)}" aria-expanded="${open.has(e.id)}" title="${esc(e.description)}"><span>${esc(e.title)}</span><span class="caret" aria-hidden="true">▸</span></button>
        <div class="ql-items" ${open.has(e.id) ? "" : "hidden"}>${e.children.map((c) => qlLink(c)).join("")}</div></div>`
    : qlLink(e, "ql-top");
  const shown = pins.pinned.slice(0, QL_CAP), more = pins.pinned.slice(QL_CAP);
  return `<h4>Quick links<a class="mini" href="#/links" title="Manage quick links" aria-label="Manage quick links">⚙</a></h4>`
    + shown.map(entry).join("")
    + (more.length ? `<div class="ql-more" hidden>${more.map(entry).join("")}</div><button type="button" class="ql-showmore" aria-expanded="false">Show ${more.length} more</button>` : "");
}

function wireQuickLinks() {
  nav.querySelectorAll("[data-ql]").forEach((head) => (head.onclick = () => {
    const open = qlOpen(), id = head.dataset.ql, items = head.nextElementSibling;
    const expanded = head.getAttribute("aria-expanded") === "true";
    head.setAttribute("aria-expanded", String(!expanded)); items.hidden = expanded;
    expanded ? open.delete(id) : open.add(id); qlSave(open);
  }));
  const more = nav.querySelector(".ql-showmore");
  if (more) more.onclick = () => { const box = nav.querySelector(".ql-more"); box.hidden = !box.hidden; more.setAttribute("aria-expanded", String(!box.hidden)); more.textContent = box.hidden ? `Show ${box.querySelectorAll(".ql-link").length} more` : "Show fewer"; wireQuickLinks(); };
  const add = document.getElementById("add-quick-links");
  if (add) add.onclick = guard(async () => { await api("/api/preset/quick-links", {}); toast("Quick links added"); await refreshState(); location.hash = "#/links"; route(); });
}

// pages that share one entry in the sidebar, shown there as tabs
const SECTION_TABS = {
  library: [["library", "Skills, specs and resources"], ["modes", "Modes"], ["tool-lists", "Tool lists"]],
  settings: [["settings", "Settings"], ["addons", "Add-ons"], ["connectors", "Connections"], ["extensions", "Telegram"], ["phone", "Phone"], ["controls", "Actions"], ["hooks", "Hooks"],
    ["setup", "Setup"], ["links", "Quick links"], ["secrets", "Secrets"], ["reports", "Reports"], ["import", "Import"]],
};
const sectionOf = (key) => Object.keys(SECTION_TABS).find((id) => SECTION_TABS[id].some(([page]) => page === key)) || key;
const sectionTabs = (current) => {
  const group = SETTINGS_GROUPS.find(([, pages]) => pages.some(([page]) => page === current));
  const shown = SECTION_TABS[sectionOf(current)].filter(([page]) => !group || group[1].some(([one]) => one === page));
  return `<div class="tabs" role="navigation" aria-label="Pages in this section">${group && !ON_PHONE ? '<a href="#/settings">← Settings</a>' : ""}${shown
    .map(([page, label]) => `<a href="#/${page}" ${page === current ? 'class="active" aria-current="page"' : ""}>${label}</a>`).join("")}</div>`;
};
const OWN_SECTION = ["projects", "links"]; // collections the sidebar already lists under their own heading

// light or dark: the choice made here, else what the system says
const SYSTEM_LIGHT = matchMedia("(prefers-color-scheme: light)");
function showTheme() {
  const theme = localStorage.getItem("keel-theme") || (SYSTEM_LIGHT.matches ? "light" : "dark");
  const button = document.getElementById("theme");
  document.documentElement.dataset.theme = theme;
  button.innerHTML = UI.icon(theme === "light" ? "moon" : "sun");
  button.title = button.ariaLabel = theme === "light" ? "Switch to dark" : "Switch to light";
  button.onclick = () => { localStorage.setItem("keel-theme", theme === "light" ? "dark" : "light"); showTheme(); };
}
SYSTEM_LIGHT.addEventListener("change", showTheme);
showTheme();
document.getElementById("to-settings").innerHTML = UI.icon("gear");
// on a narrow screen the sidebar is behind a button, and going somewhere closes it
const menuOpen = (open) => {
  document.getElementById("nav").classList.toggle("open", open);
  document.getElementById("menu").setAttribute("aria-expanded", String(open));
};
document.getElementById("menu").onclick = () => menuOpen(!document.getElementById("nav").classList.contains("open"));
window.addEventListener("hashchange", () => menuOpen(false));
document.getElementById("to-help").innerHTML = UI.icon("help");

// which top bar button stands for the page being read
function lightTopBar(key) {
  document.getElementById("to-settings").classList.toggle("active", key === "settings");
  document.getElementById("to-help").classList.toggle("active", key === "help");
}

function renderNav(key) {
  lightTopBar(key);
  const link = (href, label, extra = "", active = false) =>
    `<a href="${esc(href)}" class="${active ? "active" : ""}">${esc(label)}${extra}</a>`;
  const count = (n) => (n ? `<span class="count">${esc(n)}</span>` : "");
  const projects = (info.projects || []).filter((p) => p.state === "tracked")
    .sort((a, b) => (b.last_commit || 0) - (a.last_commit || 0) || a.id.localeCompare(b.id));
  const found = (info.projects || []).filter((p) => p.state === "found").length;
  const counts = info.counts || {};
  const switcher = `<select id="project-switch" aria-label="Show one project or all">${UI.options([["", "All projects"], ...projects.map((p) => [p.id, p.id + (p.in_flight ? ` (${p.in_flight})` : "")])], scope || "")}</select>`;
  const hasProjects = (info.collections || []).some((c) => c.id === "projects");
  const collections = (info.collections || [])
    .filter((c) => !OWN_SECTION.includes(c.id))
    .map((c) => link(L(`c/${c.id}`), c.title, count(counts[c.id] ?? c.items), key === `c/${c.id}`))
    .join("");
  // what follows the switch first, then what is the same for every project
  nav.innerHTML =
    `<h4>${hasProjects ? '<a class="head" href="#/c/projects" title="Every project and its details">Project</a>' : "Project"}<button type="button" class="mini" id="add-project" title="Track a folder as a project" aria-label="Track a folder as a project">+</button></h4>` +
    (projects.length ? switcher : `<p class="muted nav-note">No projects tracked yet.</p>`) +
    (found ? `<a href="#" data-pick class="suggest">${found} folder${found === 1 ? "" : "s"} found</a>` : "") +
    link(L("home"), scope ? "Overview" : "Home", "", key === "home") +
    link(L("crew"), "Crew", '<span class="count" id="crew-count" hidden></span>', key === "crew") +
    (info.code || info.issues ? link(L("issues"), "Issues", count((!scope && info.issues) || undefined), key === "issues") : "") +
    (info.code || info.pulls ? link(L("pulls"), "Pull requests", count((!scope && info.pulls) || undefined), key === "pulls") : "") +
    `<h4>Collections${scope ? "" : '<button type="button" class="mini" id="add-collection" title="New collection" aria-label="New collection">+</button>'}</h4>${collections}` +
    "<h4>For all projects</h4>" +
    link(L("chat"), "Chat", "", key === "chat") +
    link(L("library"), "Library", "", key === "library") +
    link(L("numbers"), "Numbers", "", key === "numbers") +
    quickLinksNav(key);
  nav.insertAdjacentHTML("beforeend", `<div class="nav-foot"><a href="${L("settings")}" class="${key === "settings" ? "active" : ""}"><span>${UI.icon("gear")}Settings</span></a>
    <p><a href="https://keel.eknath.dev/" target="_blank" rel="noopener noreferrer" title="Keel's own site: what it does and the guide">keel.eknath.dev</a><span>v${esc(info.version || "")}</span></p></div>`);
  const pick = guard(async () => {
    const paths = await chooseFolders();
    if (!paths) return;
    const result = await api("/api/projects/track", { paths });
    toast(result.tracked.length ? `Tracking ${result.tracked.join(", ")}` : "Already tracked");
    await refreshState(); route();
  });
  document.getElementById("add-project").onclick = pick;
  const choose = document.getElementById("project-switch");
  if (choose) choose.onchange = () => { // the same page for the other project, where it has one
    const parts = location.hash.slice(2).split("/").slice(scope ? 2 : 0);
    const same = ["home", "crew", "issues", "pulls"].includes(parts[0]) ? parts[0] : ["c", "board"].includes(parts[0]) ? parts.slice(0, 2).join("/") : "home";
    location.hash = choose.value ? `#/p/${encodeURIComponent(choose.value)}/${same}` : `#/${same}`;
  };
  wireQuickLinks();
  if (typeof crewCounts === "function") crewCounts().catch(() => {}); // crew.js may still be loading
  const addCollection = document.getElementById("add-collection");
  if (addCollection) addCollection.onclick = () => (location.hash = "#/new/collection");
  const suggest = nav.querySelector("[data-pick]");
  if (suggest) suggest.onclick = (event) => { event.preventDefault(); pick(); };
}

// a thin line under the header while something is read; call what it returns when that is over
let reads = 0;
function loading() {
  const bar = document.getElementById("bar");
  let on = true;
  reads += 1;
  bar.hidden = false;
  return () => { if (!on) return; on = false; reads -= 1; bar.hidden = !reads; };
}

let navKey = null; // which sidebar entry is active, so the sidebar can be redrawn after a change
let pageKey = null; // the page being read; several can share one entry

async function refreshState() {
  info = await api("/api/state");
  if (info.workspace) await refreshScope();
  if (navKey && info.workspace) renderNav(navKey); // counts, projects and pins change with the data
  document.getElementById("workspace-name").textContent = info.workspace ? info.workspace.name : "";
}

// the project list and the per-collection counts for the current scope
async function refreshScope() {
  const [projects, counts, pins] = await Promise.all([ // together, not one after the other
    api("/api/projects"),
    api(`/api/counts${scope ? `?project=${encodeURIComponent(scope)}` : ""}`),
    api("/api/pins"),
  ]);
  info.projects = projects.projects;
  info.counts = counts.counts;
  info.pins = pins;
}

async function renderHealth(force = false) {
  const pill = document.getElementById("health");
  if (!info.workspace) { pill.hidden = true; return; }
  if (!healthStale && !force) return;
  healthStale = false;
  try {
    const report = await call("doctor");
    pill.hidden = false;
    pill.textContent = report.errors ? `${report.errors} error(s)` : report.warnings ? `${report.warnings} warning(s)` : "healthy";
    pill.className = "pill " + (report.errors ? "bad" : report.warnings ? "warn" : "ok");
    pill.title = "Run the doctor on the Setup page";
  } catch { pill.hidden = true; }
}

// -- pages ---------------------------------------------------------------------------------------------------

// What is left to set up, from the same checklist the agent reads: one line, kept so that it does not jump in late
let setupLine = "";
async function readSetup() {
  const status = await api("/api/setup/checklist");
  const open = status.steps.filter((step) => step.state !== "done");
  setupLine = open.length ? homeRow({ pillHtml: UI.pill("Set up", "warn"), title: `${open.length} setup step${open.length === 1 ? "" : "s"} left`, href: "#/setup", factsHtml: esc(open.map((step) => step.title).join(" · ")), actsHtml: UI.button("Open setup", { href: "#/setup" }) }) : "";
  return status.steps;
}

// One project: its details, what is in flight, and its docs
async function projectPanel(id) {
  let item = null;
  try { item = await call("get_item", { collection: "projects", id }); } catch { /* a folder that is only counted, not registered */ }
  const row = (info.projects || []).find((p) => p.id === id);
  const docs = metaOf("docs") ? (await call("list_items", { collection: "docs", project: id, limit: 50, fields: ["*"] })).items : [];
  const details = UI.kv([
    ["folder", row && row.path && `<code>${esc(row.path)}</code>${row.folder ? "" : ' <span class="pill warn">missing on this machine</span>'}`],
    ["stack", item && item.fields && item.fields.stack && esc(item.fields.stack)],
    ["repository", item && item.fields && item.fields.repository && esc(item.fields.repository)],
    ["tracked", row ? UI.pill(row.state, row.state === "tracked" ? "ok" : "") : ""],
  ]);
  const docList = docs.length
    ? `<ul class="links">${docs.map((d) => `<li><a href="${L("c/")}docs/${esc(d.id)}">${esc(d.title)}</a><div class="muted desc">${esc(gist(d.description))}</div></li>`).join("")}</ul>`
    : UI.empty("No docs for this project yet. Ask your agent to onboard it, or add one in Docs.");
  return UI.card({ html: details }) + UI.section("Docs") + docList;
}

// one line of Home: what it is, a little about it, and the button to deal with it
const homeRow = ({ pillHtml = "", title, href, factsHtml = "", extraHtml = "", actsHtml = "" }) =>
  `<div class="home-row">${pillHtml}<div class="home-what"><a href="${esc(href)}">${esc(title)}</a>${factsHtml ? `<span class="muted">${factsHtml}</span>` : ""}${extraHtml}</div>${actsHtml ? `<div class="home-acts">${actsHtml}</div>` : ""}</div>`;
// the greeting follows the clock of whoever reads the page
const greeting = (hour) => (hour < 5 ? "Working late" : hour < 12 ? "Good morning" : hour < 17 ? "Good afternoon" : "Good evening");
function homeClock() {
  const slot = document.getElementById("home-clock");
  if (!slot) return;
  const now = new Date();
  slot.textContent = `${now.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" })}, ${now.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })}`;
  const hello = main.querySelector("[data-hello]"); // a page left open says evening when it is
  if (hello) hello.textContent = `${greeting(now.getHours())}${hello.dataset.hello ? `, ${hello.dataset.hello}` : ""}`;
  setTimeout(() => slot.isConnected && homeClock(), 60_500 - now.getSeconds() * 1000);
}
// what the crew cost: a bar for each day, and where today went when it is far above a usual day
function homeSpent(spent) {
  if (!spent) return "";
  const most = Math.max(...spent.days.map((d) => d.cost)), named = (d) => new Date(`${d.day}T12:00`).toLocaleDateString(undefined, { weekday: "short" });
  const bars = spent.days.map((d, i) => `<i class="${i === 6 ? "today" : ""}" style="height:${d.cost ? Math.max(8, Math.round((d.cost / most) * 100)) : 3}%" title="${esc(named(d))}: ${money(d.cost)}"></i>`).join("");
  const s = spent.spike;
  return `<a class="home-spent" href="#/numbers/7" title="As Claude Code reports it, at list prices. A subscription is not billed this way."><span class="bars" role="img" aria-label="Cost by day: ${esc(spent.days.map((d) => `${named(d)} ${money(d.cost)}`).join(", "))}">${bars}</span><b>${money(spent.week)}</b><span>agents this week, ${spent.jobs} ${spent.jobs === 1 ? "job" : "jobs"} · ${money(spent.today)} today</span></a>`
    + (s ? `<p class="home-spike"><strong>Today cost ${(spent.today / spent.usual).toFixed(1)} times a usual day.</strong> ${money(s.cost)} of it went to <a href="#/crew/${encodeURIComponent(s.task)}">${esc(s.title)}</a>${s.failed ? `, where ${s.failed} ${s.failed === 1 ? "turn" : "turns"} failed` : ""}.</p>` : "");
}
const HOME_ROWS = 5; // of the backlog in each part; the board has the rest

function homeJob(t) {
  const running = t.status === "running" && !t.broke;
  const now = running && t.since ? `${esc(t.role)} for ${took(Date.now() / 1000 - t.since)}${t.latest ? `: ${esc(short(t.latest.text).slice(0, 110))}` : ""}` : "";
  const why = esc(t.broke || t.why || (needsYou(t) ? gist(t.question) : "") || (t.behind ? after(t) : ""));
  return homeRow({
    pillHtml: crewPill(jobStatus(t)), title: t.title, href: `#/crew/${encodeURIComponent(t.id)}`, factsHtml: jobFacts(t),
    extraHtml: `${now || why ? `<span class="home-why">${now || why}</span>` : ""}${jobAsks(t)}`, actsHtml: jobButton(t),
  });
}

function homeTodo(t) {
  const href = t.crew ? `#/crew/${encodeURIComponent(t.id)}` : `${L("c/todos/")}${encodeURIComponent(t.id)}`;
  const acts = { testing: UI.button("Mark done", { "data-finish": t.id }), "in-progress": crewLink(t) }[t.state] || "";
  return homeRow({ pillHtml: stateBadge({ collection: "todos", state: t.state }), title: t.title, href, factsHtml: [esc(t.project), t.since ? day(t.since) : ""].filter(Boolean).join(" · "), actsHtml: t.crew ? "" : acts });
}

// Home answers, from the top: what needs you, which agents are working, what is in progress, what finished lately; and takes the next thing to do
async function pageHome(project) {
  if (document.readyState === "loading") await new Promise((done) => document.addEventListener("DOMContentLoaded", done, { once: true })); // it uses parts of crew.js and palette.js
  clearTimeout(crewTimer);
  const only = project ? `?project=${encodeURIComponent(project)}` : "";
  const read = async () => {
    const [jobs, todos] = await Promise.all([metaOf("todos") ? api("/api/crew") : { tasks: [], goals: [] }, api(`/api/today${only}`)]);
    return { jobs: jobs.tasks.filter((t) => !project || t.project === project), todos, goals: jobs.goals.filter((g) => !project || g.project === project) };
  };
  const panel = project ? projectPanel(project) : null;
  let data = await read();
  const tracked = (info.projects || []).some((p) => p.state === "tracked");
  const started = data.todos.any || data.jobs.length > 0;
  const fresh = !project && !(tracked && started);

  main.innerHTML = UI.header({
      title: project || "Hello",
      leadHtml: `<p class="lead"><span id="home-clock"></span><span id="home-word"></span></p>`,
      actionsHtml: project ? UI.button("Edit", { href: `#/edit/projects/${encodeURIComponent(project)}` }) + UI.button("Stop tracking", { kind: "danger-outline", id: "untrack" }) : "",
    })
    + (fresh ? "" : `<div id="home-counts" class="home-counts"></div><div id="home-now"></div>`)
    + (panel ? UI.section("About this project") + (await panel) : "")
    + (fresh ? `<div id="home-steps"></div>` : "")
    + (tracked && metaOf("todos") ? `<div class="home-ask">${UI.composer({ id: "home-ask", label: "What do you want done?", placeholder: "What do you want done?", actionsHtml: UI.button("To the crew", { icon: "send", iconOnly: true, id: "home-send", title: "Open the crew's form with these words (⌘ Enter)" }) })}</div>` : "");

  if (!project) main.querySelector("h1").dataset.hello = data.todos.name || "";
  homeClock();

  const area = document.getElementById("home-ask");
  if (area) {
    // the same draft as the Crew form's, so words are never in two places
    const send = document.getElementById("home-send");
    const weigh = () => { send.disabled = !area.value.trim(); send.classList.toggle("primary", !send.disabled); };
    area.value = sessionStorage.getItem("keel-crew-draft") || "";
    area.oninput = () => { sessionStorage.setItem("keel-crew-draft", area.value); weigh(); };
    weigh();
    voiceButton(area, send);
    sendOnEnter(area, send);
    send.onclick = () => askCrew();
  }

  const box = document.getElementById("home-now");
  const many = (rows, state) => rows.slice(0, HOME_ROWS).map(homeTodo).join("") + (rows.length > HOME_ROWS ? `<p class="home-more"><a href="${L("board/todos")}">${rows.length - HOME_ROWS} more ${state}</a></p>` : "");
  const draw = () => {
    if (!box || !box.isConnected) return;
    const { jobs, todos } = data;
    const mine = (rows) => rows.filter((t) => !t.crew); // a job of the crew is listed as a job
    const { goals } = data;
    const waiting = goals.filter((g) => g.error || g.stalled || ["plan", "short"].includes(g.status)).length + jobs.filter(needsYou).length;
    const working = jobs.filter((t) => t.status === "running" && !t.broke).length;
    const word = [waiting ? `${waiting} ${waiting === 1 ? "thing needs" : "things need"} your word` : "nothing waits for your word", working ? `${working} ${working === 1 ? "agent is" : "agents are"} working` : ""].filter(Boolean).join(", ");
    document.getElementById("home-word").textContent = ` · ${word}`;
    const n = todos.counts, number = (value, what, state) => `<a href="${state === "board" ? L("board/todos") : L("c/todos")}"><b>${value}</b><span>${what}</span></a>`;
    if (n && "open" in n) document.getElementById("home-counts").innerHTML = number(n.open, "open") + number(n.doing, "in progress", "board") + number(n.check, "to check", "board") + number(n.week, "done this week") + homeSpent(todos.spent);
    const needs = goals.filter((g) => g.error || g.stalled || ["plan", "short"].includes(g.status)).map(goalLine).join("") + jobs.filter(needsYou).map(homeJob).join("") + many(mine(todos.check), "to check") + (project ? "" : setupLine);
    const running = goals.filter((g) => !g.error && !g.stalled && ["planning", "checking", "going"].includes(g.status)).map(goalLine).join("") + jobs.filter((t) => !t.broke && ["running", "queued", "limited"].includes(t.status)).map(homeJob).join("");
    const doing = many(mine(todos.doing), "in progress"); // someone said so: no agent of Keel's is at it
    const part = (title, rows, none) => UI.section(title) + (rows ? UI.card({ class: "home-list", html: rows }) : `<p class="muted">${none}</p>`);
    const html = part("Needs you", needs, "Nothing needs you.") + part("Running now", running, "No agent is working.") + (doing ? part("In progress", doing) : "") + part("Finished lately", todos.finished.slice(0, HOME_ROWS).map(homeTodo).join(""), "Nothing yet.");
    if (box.drawn !== html && !(box.drawn && box.contains(document.activeElement))) { // not under a button about to be pressed
      box.innerHTML = box.drawn = html;
      wireJobs(box, () => data.jobs, again);
      on(box, "[data-finish]", guard(async (b) => {
        b.disabled = true;
        try {
          await call("move_item", { collection: "todos", id: b.dataset.finish, to_state: "done" });
          toast("Marked done"); await again();
        } finally { b.disabled = false; }
      }));
    }
    if (jobs.some((t) => ["running", "queued"].includes(t.status)) || goals.some((g) => g.thinking)) later(box, look, 4000); // something can move by itself
  };
  const look = async () => { data = await read(); draw(); };
  const again = async () => { document.activeElement?.blur(); await look(); await refreshState(); };
  draw();

  const steps = (list) => {
    const slot = document.getElementById("home-steps");
    if (!slot) return;
    const agent = list.some((step) => step.id === "agent-files" && step.state === "done");
    slot.innerHTML = UI.card({ html: UI.steps([
      UI.step(1, "Pick your projects", `<p>The folders you work in. Keel only reads them.</p>${tracked ? "" : UI.button("Pick folders", { kind: "primary", id: "home-pick" })}`, tracked),
      UI.step(2, "Connect your agent", `<p>So that it knows your todos and notes in every session.</p>${agent ? "" : UI.button("Open setup", { kind: tracked ? "primary" : "", href: "#/setup" })}`, agent),
      UI.step(3, "Say what you want done", `<p>${tracked ? "Write it below for the crew, or keep it as a todo." : "Write it down as a todo. With a project picked, the crew can do it too."}</p>${metaOf("todos") ? UI.button("New todo", { href: "#/new/todos" }) : ""}`, started),
    ]) });
    const pick = document.getElementById("home-pick");
    if (pick) pick.onclick = () => document.getElementById("add-project").click();
  };
  if (fresh) steps([]);
  if (!project) readSetup().then((list) => (fresh ? steps(list) : draw())).catch(() => {});

  const stop = document.getElementById("untrack");
  if (stop) stop.onclick = guard(async () => {
    const answer = await confirmDialog({ title: "Stop tracking this project?", bodyHtml: `“${esc(project)}” leaves the sidebar and the briefing. Its todos, docs and history stay, and its folder is not touched. You can track it again from the folder picker.`, confirm: "Stop tracking" });
    if (!answer) return;
    await api("/api/projects/untrack", { id: project });
    toast("Stopped tracking");
    location.hash = "#/home"; await refreshState(); route();
  });
}

// One colour family for what a state means, the same on chips, move buttons and board columns: blue for being
// worked on, amber for being checked, green for finished, faded for set aside, plain for not started. A state of
// your own workflow that is not listed stays plain.
const STATE_TONE = {
  open: "", planning: "", planned: "", "ready-for-implementation": "",
  "in-progress": "info", implementation: "info", analysing: "info", dev: "info", mr: "info",
  testing: "warn", qa: "warn",
  done: "ok", completed: "ok", ready: "ok", live: "ok", fixed: "ok", closed: "ok",
  "on-hold": "off", dropped: "off", archived: "off",
};
const toneClass = (state) => (STATE_TONE[state] ? `tone-${STATE_TONE[state]}` : "");

function stateBadge(item) {
  // the state's title (as on the move buttons), not its id
  return item.state ? UI.pill(stateTitle(flowOf(metaOf(item.collection)), item.state), toneClass(item.state)) : "";
}

const metaOf = (id) => (info.collections || []).find((c) => c.id === id);
const flowOf = (meta) => (meta && meta.workflow ? (info.workflows || []).find((w) => w.id === meta.workflow) : null);
const stateTitle = (flow, id) => ((flow && flow.states.find((s) => s.id === id)) || { title: id }).title;
const safeUrl = (u) => (/^https?:\/\//i.test(u || "") ? u : null);
const slugify = (text) => text.toLowerCase().normalize("NFKD").replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60);

function itemRow(item) {
  return { class: "link", "data-id": item.id, cells: [esc(item.title), stateBadge(item), `<span class="muted desc">${esc(gist(item.description))}</span>`] };
}

function renderItems(meta, items, box, flow, select = null) {
  const open = (el) => (el.onclick = () => (location.hash = `${L("c/")}${meta.id}/${el.dataset.id}`));
  if (!items.length) { box.innerHTML = UI.empty("Nothing here."); return; }
  if (meta.view === "cards") {
    box.innerHTML = `<div class="cards">${items.map((i) => UI.card({ link: true, "data-id": i.id, html: `<strong>${esc(i.title)}</strong> ${stateBadge(i)}<p class="muted desc">${esc(gist(i.description))}</p>` })).join("")}</div>`;
    box.querySelectorAll("[data-id]").forEach(open);
  } else if (meta.view === "links") {
    box.innerHTML = `<ul class="links">${items.map((i) => { const u = safeUrl(i.url); return `<li><a href="${L("c/")}${esc(meta.id)}/${esc(i.id)}">${esc(i.title)}</a>${u ? ` <a class="muted" href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(u)}</a>` : ""}<div class="muted desc">${esc(gist(i.description))}</div></li>`; }).join("")}</ul>`;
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
  const data = await call("list_items", { collection: id, limit: 100, fields: ["*"], ...(scope ? { project: scope } : {}) });
  const flow = flowOf(meta);
  const hasPriority = (meta.fields || []).some((f) => f.name === "priority");
  const actions = (flow && meta.view !== "tree" ? UI.button("Board", { href: L(`board/${id}`) }) : "") + UI.button("Edit", { href: `#/fields/${id}`, title: "Its name, how it is shown and its fields" }) + UI.button("New item", { kind: "primary", href: L(`new/${id}`) });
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

// A todo becomes a crew job from its card or its page. Both are links: the Crew form opens with the item named in
// it, and nothing is sent from here
function crewLink(item) {
  if ((item.tags || []).includes("crew")) return UI.button("Open crew job", { href: `${L("crew")}/${encodeURIComponent(item.id)}` });
  if (["testing", "done", "dropped", "archived"].includes(item.state)) return "";
  return UI.button("Start crew", { href: `${L("crew")}/~backlog/${encodeURIComponent(item.id)}` });
}

// A board: one column per state; drag a card to move it (or use its Move select). A refused move shows why.
const COLUMN_CARDS = 15; // a long column (finished work) shows its first cards and a button for the rest

async function pageBoard(id) {
  const meta = metaOf(id);
  const flow = flowOf(meta);
  if (!meta || !flow) { main.innerHTML = UI.header({ title: "No board", lead: "A board needs a collection with states." }); return; }
  const data = await call("list_items", { collection: id, limit: 100, fields: ["*"], ...(scope ? { project: scope } : {}) });
  const targetsFor = (item) => [...new Set(flow.moves.filter((m) => (m.from === item.state || m.from === "*") && m.to !== item.state).map((m) => m.to))];
  const card = (item) => {
    const priority = (item.fields || {}).priority;
    const options = targetsFor(item);
    return `<article class="kcard" draggable="true" data-id="${esc(item.id)}"><a href="${L(`c/${id}/${esc(item.id)}`)}">${esc(item.title)}</a>
      ${priority ? UI.pill(priority) : ""}${(item.fields || {}).project && !scope ? `<span class="muted"> ${esc(item.fields.project)}</span>` : ""}
      ${options.length ? `<select class="kmove" aria-label="Move ${esc(item.title)} to"><option value="">Move to…</option>${UI.options(options.map((t) => [t, stateTitle(flow, t)]))}</select>` : ""}
      ${id === "todos" && crewLink(item) ? `<div class="row">${crewLink(item)}</div>` : ""}</article>`;
  };
  main.innerHTML = UI.back(L(`c/${id}`), meta.title) + UI.header({ title: `${meta.title}: board`, lead: scope ? `Showing ${scope} only.` : "Drag a card to another column to move it, or use the Move select. Rules still apply." })
    + `<div class="board">${flow.states.map((st) => {
      const items = data.items.filter((i) => i.state === st.id);
      const shown = items.slice(0, COLUMN_CARDS), hidden = items.slice(COLUMN_CARDS);
      return `<section class="${`col ${toneClass(st.id)}`.trim()}" data-state="${esc(st.id)}"><h3>${esc(st.title)} ${UI.pill(items.length)}</h3>${shown.map(card).join("") || '<p class="muted empty-col">Empty</p>'}${hidden.length ? `<template>${hidden.map(card).join("")}</template>${UI.button(`Show ${hidden.length} more`, { class: "more", "data-more": true })}` : ""}</section>`;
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
  const children = (await call("list_items", { collection, parent: id, limit: 100, fields: ["*"] })).items;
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
  // drawn as Markdown: headings and lists stay readable, and nothing in it becomes HTML of its own
  const plain = () => ({ html: `<p style="white-space: pre-line">${esc(item.description)}</p>` }); // a server still on older code
  const about = item.description ? (await api("/api/render", { markdown: item.description }).catch(plain)).html : "";
  const moves = targets.length ? `<span class="moves"><span class="muted">Move to</span>${targets.map((t) => UI.button(stateTitle(flow, t), { kind: toneClass(t), "data-move": t })).join("")}</span>` : "";
  const shown = details.filter(([, value]) => value);
  main.innerHTML = UI.back(`${L("c/")}${collection}`, meta ? meta.title : collection)
    + UI.header({ title: item.title, badgeHtml: stateBadge(item) + moves,
        actionsHtml: (collection === "todos" ? crewLink(item) : "") + UI.button("Edit", { href: `${L("edit/")}${collection}/${id}` }) + UI.button("Delete", { kind: "danger-outline", id: "delete" }) })
    + (about ? UI.card({ html: `<div class="doc about">${about}</div>` }) : "")
    // an id on its own needs no panel
    + (shown.length === 1 ? `<p class="muted item-id">ID <code>${esc(item.id)}</code></p>` : UI.card({ html: UI.kv(details) }))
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
  const others = (await call("list_items", { collection, limit: 100, fields: ["*"] })).items.filter((i) => i.id !== id);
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

// the same page for a collection that exists: its id, states and sensitive mark stay
async function pageEditCollection(id) {
  const meta = metaOf(id);
  if (!meta) throw new Error(`There is no collection called ${id}.`);
  const row = (f) => `<div class="field-row field-grid" data-name="${esc(f ? f.name : "")}">
    ${f ? `<code>${esc(f.name)}</code>` : '<input type="text" data-fname placeholder="name (letters, digits, _)" pattern="[a-z][a-z0-9_]*" aria-label="Field name">'}
    <input type="text" data-flabel placeholder="Label" value="${esc((f && f.label) || "")}" aria-label="Label${f ? ` of ${esc(f.name)}` : ""}">
    <select data-ftype aria-label="Type${f ? ` of ${esc(f.name)}` : ""}">${UI.options(FIELD_TYPES, f ? f.type : "text")}</select>
    <label><input type="checkbox" data-freq ${f && f.required ? "checked" : ""}> required</label>
    ${UI.button("↑", { "data-fup": true, title: "Move up" })}${UI.button("Remove", { "data-fremove": true })}</div>`;
  const fields = meta.fields || [];
  main.innerHTML = UI.back(`#/c/${encodeURIComponent(id)}`, meta.title) + UI.header({ title: `Edit ${meta.title}`, lead: "Its name, how it is shown and what you record about each item. A field that items have filled in cannot be removed." })
    + `<form class="card form" id="collection-form" autocomplete="off">`
    + UI.field({ id: "c-title", label: "Title", required: true, value: meta.title })
    + UI.field({ id: "c-description", label: "Description", type: "textarea", required: true, value: meta.description, hint: "What belongs here. Your agent reads this to decide what to put in it." })
    + UI.field({ id: "c-view", label: "Shown as", type: "select", optionsHtml: UI.options([["table", "Table"], ["cards", "Cards"], ["links", "Links"], ["tree", "Tree (items with parents)"]], meta.view) })
    + `<h3>Fields</h3><div id="field-rows">${fields.map(row).join("")}</div><p>${UI.button("Add a field", { id: "add-field" })}</p>`
    + `<div class="row">${UI.submit("Save")}${UI.button("Cancel", { href: `#/c/${encodeURIComponent(id)}` })}</div></form>`;
  const rows = document.getElementById("field-rows");
  rows.onclick = (event) => {
    const button = event.target.closest("button"), line = event.target.closest(".field-row");
    if (!button) return;
    if (button.matches("[data-fremove]")) line.remove();
    else if (line.previousElementSibling) { line.previousElementSibling.before(line); button.focus(); }
  };
  document.getElementById("add-field").onclick = () => { rows.insertAdjacentHTML("beforeend", row(null)); rows.lastElementChild.querySelector("input").focus(); };
  document.getElementById("collection-form").onsubmit = guard(async (event) => {
    event.preventDefault();
    const now = [...rows.children].map((r) => {
      const label = r.querySelector("[data-flabel]").value.trim();
      return { name: r.dataset.name || r.querySelector("[data-fname]").value.trim(), ...(label ? { label } : {}), type: r.querySelector("[data-ftype]").value, required: r.querySelector("[data-freq]").checked };
    }).filter((f) => f.name);
    await api("/api/collection", { id, title: document.getElementById("c-title").value.trim(), description: document.getElementById("c-description").value.trim(), view: document.getElementById("c-view").value, fields: now });
    toast("Saved");
    await refreshState();
    location.hash = `#/c/${encodeURIComponent(id)}`;
  });
}

// -- import --------------------------------------------------------------------------------------------------

async function pageImport() {
  const options = UI.options(info.collections.map((c) => [c.id, c.title]));
  main.innerHTML = sectionTabs("import") + UI.header({ title: "Import", lead: "Bring in what you already have. Nothing is written until you have seen the preview and press Import." })
    + `<form class="card form" id="import-form" autocomplete="off">`
    + UI.field({ id: "imp-kind", label: "What are you importing?", type: "select", optionsHtml: UI.options([["checklist", "A Markdown checklist (- [ ] and - [x] lines), one item per line"], ["docs", "A folder of Markdown files, one item per file"], ["bookmarks", "Your browser's exported bookmarks (an HTML file): folders become groups, bookmarks become links"]]) })
    + UI.field({ id: "imp-path", star: false, label: "Path inside your project folder", required: true, placeholder: "notes/backlog.md", hintHtml: `<span class="hint">Relative to <code>${esc(info.workspace.project_dir)}</code>. Files outside it are refused. A folder of Markdown files is linked, not copied: each item points at its file, so keep the files where they are.</span>` })
    + UI.field({ id: "imp-collection", label: "Into which collection", type: "select", optionsHtml: options })
    + UI.field({ id: "imp-project", label: "Project name (optional)", placeholder: "android", wrapId: "imp-project-row" })
    + UI.field({ id: "imp-overwrite", label: "Replace items that already exist and differ", type: "checkbox" })
    + `<div class="row">${UI.submit("Preview")}</div></form><div id="imp-out"></div>`;
  const kind = document.getElementById("imp-kind");
  const sync = () => {
    document.getElementById("imp-project-row").hidden = kind.value !== "checklist";
    document.getElementById("imp-path").placeholder = { checklist: "notes/backlog.md", docs: "notes", bookmarks: "bookmarks.html" }[kind.value];
    if (kind.value === "bookmarks" && [...document.getElementById("imp-collection").options].some((o) => o.value === "links")) document.getElementById("imp-collection").value = "links";
  };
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
  if (!connectors.length) { box.innerHTML = location.hash === "#/connectors" ? "" : UI.empty("Add a connector on the Connectors page to send a message or a report."); return; }
  if (outbound === "off") { box.innerHTML = UI.empty("Sending is off. Switch it to Confirm or On on the Connectors page to send.", location.hash === "#/connectors" ? "" : UI.button("Open Connectors", { href: "#/connectors" })); return; }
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

// -- connectors: guided setup, health checks and test messages -----------------------------------------------

const KINDS = {
  telegram: { title: "Telegram bot", blurb: "Messages and PDF reports to chats and groups, through a bot you create with BotFather.", name: "telegram", secret: "TELEGRAM_BOT_TOKEN", what: "the bot token" }, // secret-scan: allow
  cliq: { title: "Cliq channel", blurb: "Messages to a Cliq channel through its incoming webhook.", name: "cliq", secret: "CLIQ_WEBHOOK_URL", what: "the webhook address (it carries the key)" }, // secret-scan: allow
  email: { title: "Email (SMTP)", blurb: "Messages and reports by email, through your mail server.", name: "email", secret: "SMTP_PASSWORD", what: "the mail password" }, // secret-scan: allow
};

const ago = (iso) => {
  const seconds = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (seconds < 90) return "just now";
  if (seconds < 5400) return `${Math.round(seconds / 60)} min ago`;
  if (seconds < 129600) return `${Math.round(seconds / 3600)} h ago`;
  return `${Math.round(seconds / 86400)} days ago`;
};

// How to save a secret on this machine. Keel never stores the value: a person puts it in the keychain or the
// environment, and the page only asks whether it is there.
function secretHowTo(source, name, info) {
  const n = name || "NAME";
  if (source === "keychain") {
    if (!info.keychain) return { text: "This system has no keychain Keel can read. Use an environment variable instead.", code: "" };
    if (info.platform === "darwin") return { text: "Run this in a terminal. It asks you for the value, so the secret is never typed on the command line:", code: `security add-generic-password -U -s keel -a ${n} -w` };
    return { text: "Run this in a terminal. It asks you for the value:", code: `secret-tool store --label="keel ${n}" service keel account ${n}` };
  }
  if (info.platform === "win32") return { text: "In PowerShell, then restart the terminal. Replace the placeholder with the value:", code: `setx ${n} "paste-the-value-here"` };
  return { text: "Add this line to your shell profile (for example ~/.zshrc), replace the placeholder with the value, then open a new terminal. Restart your agent and `keel ui` too: a program only sees variables that existed when it started.", code: `export ${n}='paste-the-value-here'` };
}

// The secret step: where it lives, its name, the exact command to save it here, and a live "is it set?" check.
function secretPanel(prefix, kind, info, optional = false) {
  const spec = KINDS[kind];
  const defaultSource = info.keychain ? "keychain" : "env";
  const html = `<p>Keel never stores ${esc(spec.what)}. You save it yourself, once, and Keel keeps only where to find it.${optional ? " Skip this if your mail server needs no login." : ""}</p>
    <div class="row">${UI.field({ id: `${prefix}-source`, label: "Keep it in", type: "select", optionsHtml: UI.options([["keychain", info.keychain ? "The system keychain (recommended)" : "The system keychain (not available here)"], ["env", "An environment variable"]], defaultSource) })}
    ${UI.field({ id: `${prefix}-secret`, label: "Its name", value: spec.secret, placeholder: spec.secret })}</div>
    <div id="${prefix}-howto" class="howto"></div>
    <p>${UI.button("Check that it is set", { id: `${prefix}-verify` })} <span id="${prefix}-status" role="status" class="muted"></span></p>`;
  const wire = () => {
    const source = document.getElementById(`${prefix}-source`), name = document.getElementById(`${prefix}-secret`), howto = document.getElementById(`${prefix}-howto`), status = document.getElementById(`${prefix}-status`);
    const show = () => {
      const h = secretHowTo(source.value, name.value.trim(), info);
      howto.innerHTML = `<p class="muted">${esc(h.text)}</p>${h.code ? UI.code(`${prefix}-cmd`, h.code) : ""}`;
      status.textContent = ""; status.className = "muted";
    };
    source.onchange = show; name.oninput = show; show();
    document.getElementById(`${prefix}-verify`).onclick = guard(async () => {
      const result = await api(`/api/secrets/status?source=${encodeURIComponent(source.value)}&name=${encodeURIComponent(name.value.trim())}`);
      status.className = result.found ? "ok-text" : "bad-text";
      status.textContent = result.found
        ? "Found. This page can see it. Your agent runs in its own environment, so ask it \"is the secret available to you?\" once connected."
        : source.value === "env" ? "Not found. Run the command above, then restart `keel ui` and check again." : "Not found in the keychain yet. Run the command above, then check again.";
    });
    return () => ({ [source.value === "env" ? "secret_env" : "secret_keychain"]: name.value.trim() }); // secret-scan: allow
  };
  return { html, wire };
}

// One result line under a button: a tick or a cross, in plain words
const verdict = (box, ok, text) => { box.className = ok ? "ok-text" : "bad-text"; box.textContent = (ok ? "✓ " : "✗ ") + text; };

// A list of chats that wrote to the bot, each with a box and a name for it; returns what was chosen
function chatPicker(box, chats, taken = []) {
  if (!chats.length) { box.innerHTML = UI.empty("No chat has written to the bot yet. Open the bot in Telegram and press Start (or send it a message), then try again."); return () => ({}); }
  box.innerHTML = `<ul class="folders chat-list">${chats.map((c, i) => `<li><label><input type="checkbox" data-chat="${i}"> <strong>${esc(c.title)}</strong></label> ${UI.pill(c.type)} <span class="muted">${esc(c.id)}</span><span class="spacer"></span>
    <input type="text" data-chat-name="${i}" value="${esc(slugify(c.title) || "chat")}" pattern="[a-z0-9][a-z0-9\\-]*" aria-label="Name for ${esc(c.title)}" size="14"></li>`).join("")}</ul>`;
  return () => {
    const chosen = {};
    chats.forEach((c, i) => { if (box.querySelector(`[data-chat="${i}"]`).checked) chosen[box.querySelector(`[data-chat-name="${i}"]`).value.trim() || slugify(c.title) || "chat"] = c.id; });
    return chosen;
  };
}

const CHAT_HELP = "Open your bot in Telegram and press Start. For a group, add the bot to it and send a message there; for a channel, add the bot as an administrator. A bot cannot start a conversation, and a webhook on the bot blocks this list (then enter the id by hand).";

function manualRows(prefix, labels) {
  return `<details><summary>Enter one by hand</summary><div class="row">${UI.field({ id: `${prefix}-hand-name`, label: labels[0], placeholder: labels[2] })}${UI.field({ id: `${prefix}-hand-value`, label: labels[1], placeholder: labels[3] })}</div></details>`;
}
function manualTarget(prefix) {
  const name = document.getElementById(`${prefix}-hand-name`).value.trim(), value = document.getElementById(`${prefix}-hand-value`).value.trim();
  return name && value ? { [name]: value } : {};
}

// -- the guided setup, one function per kind ------------------------------------------------------------------

function setupTelegram(box, info, done) {
  const secret = secretPanel("tg", "telegram", info);
  box.innerHTML = UI.steps([
    UI.step(1, "Create a bot", `<ol><li>In Telegram, open <strong>@BotFather</strong> and send <code>/newbot</code>.</li><li>Choose a name, then a username that ends in <code>bot</code>.</li><li>BotFather replies with a token that looks like <code>123456789:ABC…</code>. Copy it.</li></ol>
      ${UI.field({ id: "tg-name", label: "Call this connector", value: "telegram", pattern: "[a-z0-9][a-z0-9\\-]*", hint: "Lowercase letters, digits and dashes." })}
      ${UI.details("Advanced", UI.field({ id: "tg-base", label: "Bot API address", placeholder: "https://api.telegram.org", hint: "Only for a self-hosted Bot API server. Leave empty to use Telegram's." }))}`),
    UI.step(2, "Save the token", secret.html),
    UI.step(3, "Check the token", `<p>${UI.button("Check the token", { id: "tg-check" })} <span id="tg-check-out" role="status"></span></p>`),
    UI.step(4, "Choose chats", `<p class="muted">${esc(CHAT_HELP)}</p><p>${UI.button("Find my chats", { id: "tg-find" })}</p><div id="tg-chats"></div>${manualRows("tg", ["Name", "Chat id or @channel", "me", "123456789"])}`),
    UI.step(5, "Save and test", `<p>${UI.button("Save the connector", { kind: "primary", id: "tg-save" })} <span id="tg-save-out" role="status"></span></p><div id="tg-test"></div>`),
  ]);
  const secretBody = secret.wire();
  const draft = () => {
    const base = document.getElementById("tg-base").value.trim();
    return { kind: "telegram", name: document.getElementById("tg-name").value.trim(), ...(base ? { api_base: base } : {}), ...secretBody() };
  };
  let pick = () => ({});
  document.getElementById("tg-check").onclick = guard(async () => {
    const out = document.getElementById("tg-check-out");
    const r = await api("/api/connectors/check", { draft: draft() });
    r.ok ? verdict(out, true, `Token accepted: ${r.bot.name} (@${r.bot.username}).`) : verdict(out, false, r.problem);
  });
  document.getElementById("tg-find").onclick = guard(async () => {
    const r = await api("/api/connectors/discover", { draft: draft() });
    const target = document.getElementById("tg-chats");
    if (!r.ok) { target.innerHTML = `<p class="bad-text">✗ ${esc(r.problem)}</p>`; return; }
    pick = chatPicker(target, r.chats);
  });
  document.getElementById("tg-save").onclick = guard(async () => {
    const targets = { ...pick(), ...manualTarget("tg") };
    const out = document.getElementById("tg-save-out");
    if (!Object.keys(targets).length) { verdict(out, false, "Choose at least one chat first (step 4)."); return; }
    const body = { ...draft(), targets };
    await api("/api/connectors/save", body);
    verdict(out, true, "Saved.");
    testButtons(document.getElementById("tg-test"), body.name, Object.keys(targets), done);
  });
}

function setupCliq(box, info, done) {
  const secret = secretPanel("cq", "cliq", info);
  box.innerHTML = UI.steps([
    UI.step(1, "Create an incoming webhook in Cliq", `<p>In Cliq, create an incoming webhook for the channel you want to post to (search Cliq's help for "incoming webhook"), and copy its address. It already contains the key, so treat the whole address as the secret.</p>
      ${UI.field({ id: "cq-name", label: "Call this connector", value: "cliq", pattern: "[a-z0-9][a-z0-9\\-]*" })}`),
    UI.step(2, "Save the address", secret.html),
    UI.step(3, "Check the address", `<p class="muted">Cliq cannot confirm a webhook without posting to it, so this checks the shape of the address. The test message in the next step is the real proof.</p><p>${UI.button("Check the address", { id: "cq-check" })} <span id="cq-check-out" role="status"></span></p>`),
    UI.step(4, "Save and test", `<p>${UI.button("Save the connector", { kind: "primary", id: "cq-save" })} <span id="cq-save-out" role="status"></span></p><div id="cq-test"></div>`),
  ]);
  const secretBody = secret.wire();
  const draft = () => ({ kind: "cliq", name: document.getElementById("cq-name").value.trim(), ...secretBody() });
  document.getElementById("cq-check").onclick = guard(async () => {
    const r = await api("/api/connectors/check", { draft: draft() });
    verdict(document.getElementById("cq-check-out"), r.ok, r.ok ? (r.notes.join("; ") || "The address looks right.") : (r.problem || r.notes.join("; ")));
  });
  document.getElementById("cq-save").onclick = guard(async () => {
    const body = draft();
    await api("/api/connectors/save", body);
    verdict(document.getElementById("cq-save-out"), true, "Saved.");
    testButtons(document.getElementById("cq-test"), body.name, [], done);
  });
}

function setupEmail(box, info, done) {
  const secret = secretPanel("em", "email", info, true);
  box.innerHTML = UI.steps([
    UI.step(1, "Your mail server", `<div class="row">${UI.field({ id: "em-name", label: "Call this connector", value: "email", pattern: "[a-z0-9][a-z0-9\\-]*" })}
      ${UI.field({ id: "em-host", label: "SMTP server", placeholder: "smtp.example.com", hint: "From your mail provider's SMTP settings." })}</div>
      <div class="row">${UI.field({ id: "em-security", label: "Security", type: "select", optionsHtml: UI.options([["starttls", "STARTTLS (usually port 587)"], ["ssl", "SSL (usually port 465)"], ["none", "None (this machine only)"]]) })}
      ${UI.field({ id: "em-port", label: "Port", type: "number", placeholder: "587" })}</div>
      <div class="row">${UI.field({ id: "em-sender", label: "Send from", placeholder: "me@example.com" })}${UI.field({ id: "em-username", label: "Username (if it asks for a login)", placeholder: "me@example.com" })}</div>`),
    UI.step(2, "Save the password", secret.html),
    UI.step(3, "Check the connection", `<p class="muted">Connects, secures the link and logs in. Nothing is sent.</p><p>${UI.button("Check the connection", { id: "em-check" })} <span id="em-check-out" role="status"></span></p>`),
    UI.step(4, "Who may receive mail", `<p class="muted">Messages can only go to people you list here.</p>${UI.field({ id: "em-hand-name", label: "Name", placeholder: "me" })}${UI.field({ id: "em-hand-value", label: "Address", placeholder: "me@example.com" })}`),
    UI.step(5, "Save and test", `<p>${UI.button("Save the connector", { kind: "primary", id: "em-save" })} <span id="em-save-out" role="status"></span></p><div id="em-test"></div>`),
  ]);
  const secretBody = secret.wire();
  const security = document.getElementById("em-security"), port = document.getElementById("em-port");
  const PORTS = { starttls: "587", ssl: "465", none: "25" };
  security.onchange = () => (port.placeholder = PORTS[security.value]); security.onchange();
  const draft = () => {
    const value = (id) => document.getElementById(id).value.trim();
    const body = { kind: "email", name: value("em-name"), host: value("em-host"), sender: value("em-sender"), security: security.value };
    if (value("em-port")) body.port = Number(value("em-port"));
    if (value("em-username")) { body.username = value("em-username"); Object.assign(body, secretBody()); }
    return body;
  };
  document.getElementById("em-check").onclick = guard(async () => {
    const r = await api("/api/connectors/check", { draft: draft() });
    verdict(document.getElementById("em-check-out"), r.ok, r.ok ? r.note : r.problem);
  });
  document.getElementById("em-save").onclick = guard(async () => {
    const targets = manualTarget("em"), out = document.getElementById("em-save-out");
    if (!Object.keys(targets).length) { verdict(out, false, "Add at least one recipient first (step 4)."); return; }
    const body = { ...draft(), targets };
    await api("/api/connectors/save", body);
    verdict(out, true, "Saved.");
    testButtons(document.getElementById("em-test"), body.name, Object.keys(targets), done);
  });
}

const SETUPS = { telegram: setupTelegram, cliq: setupCliq, email: setupEmail };

// "Send a test message" buttons for a saved connector: one per target (Cliq has a single channel)
function testButtons(box, name, targetNames, done) {
  const names = targetNames.length ? targetNames : [""];
  box.innerHTML = `<p>Send a test message to ${names.map((t) => UI.button(t ? `“${t}”` : "the channel", { "data-test-to": t })).join(" ")}</p><p id="${esc(name)}-test-out" role="status"></p>
    <p>${UI.button("Finish", { kind: "primary", id: "setup-finish" })}</p>`;
  on(box, "[data-test-to]", guard(async (b) => {
    const r = await api("/api/connectors/test", { name, to: b.dataset.testTo });
    verdict(box.querySelector("[role=status]"), r.ok, r.ok ? "Sent. Check your messages." : r.problem);
  }));
  document.getElementById("setup-finish").onclick = () => done();
}

function connectorCard(c, info) {
  const last = c.last_check;
  const health = !c.ready ? UI.pill(c.secret_env ? `${c.secret_env} is not set` : "secret not found", "warn")
    : last ? (last.ok ? UI.pill(`verified ${ago(last.time)}`, "ok") : UI.pill(`check failed ${ago(last.time)}`, "bad"))
    : UI.pill("not checked yet");
  const targets = c.targets.length ? c.targets.map((t) => UI.pill(t)).join(" ") : '<span class="muted">one channel</span>';
  const host = c.kind === "email" && c.host ? `<span class="muted">${esc(c.host)}${c.port ? ":" + esc(c.port) : ""}, ${esc(c.security || "starttls")}</span>` : "";
  const picker = c.targets.length ? `<select class="test-to" aria-label="Test target">${UI.options(c.targets)}</select>` : "";
  return UI.card({ "data-connector": c.name, html: `<div class="row"><strong>${esc(c.name)}</strong> ${UI.pill(KINDS[c.kind] ? KINDS[c.kind].title : c.kind)} ${health}<span class="spacer"></span>
      ${UI.button("Remove", { kind: "danger-outline", "data-remove": c.name })}</div>
    <p class="muted">${last ? esc(last.note) : "Run a check to confirm it works."}</p>
    <p>${targets} ${host}</p>
    <div class="row">${UI.button("Check", { "data-check": c.name })}${c.kind === "telegram" ? UI.button("Find chats", { "data-find": c.name }) : ""}${picker}${UI.button("Send a test message", { kind: "primary", "data-test": c.name })}</div>` });
}

async function pageConnectors() {
  const [data, reportList] = await Promise.all([api("/api/connectors"), api("/api/reports")]);
  const info = { platform: data.platform, keychain: data.keychain };
  const kindCards = Object.entries(KINDS).map(([k, v]) => UI.card({ link: true, class: "kind", role: "button", tabindex: "0", "data-kind": k, html: `<strong>${esc(v.title)}</strong><p class="muted">${esc(v.blurb)}</p>` })).join("");
  main.innerHTML = sectionTabs("connectors") + UI.header({ title: "Connections", lead: "Where messages and reports may go. Each connector keeps only a pointer to its secret; you save the secret yourself, and the page confirms it is there. Check a connector to prove it works, then send yourself a test." })
    + UI.card({ html: UI.field({ id: "mode", label: "Sending (what an agent may do)", type: "select", optionsHtml: UI.options(Object.entries(MODES), data.outbound) }) + '<p class="muted">Your own test messages from this page always work, whatever this says.</p>' })
    + UI.section("Your connectors")
    + (data.connectors.length ? data.connectors.map((c) => connectorCard(c, info)).join("") : UI.empty("No connectors yet. Add one below."))
    + UI.section("Add a connector") + `<div id="add-area"><div class="cards kinds">${kindCards}</div></div>`
    + `<div id="send-box"></div>`;
  document.getElementById("mode").onchange = guard(async (event) => { await api("/api/connectors/outbound", { mode: event.target.value }); toast("Saved"); await pageConnectors(); });
  on(main, "[data-remove]", guard(async (b) => {
    if (!(await confirmDialog({ title: `Remove ${b.dataset.remove}?`, bodyHtml: "Messages can no longer go through it. The secret itself is not touched.", confirm: "Remove" }))) return;
    await api("/api/connectors/remove", { name: b.dataset.remove });
    toast("Removed"); await pageConnectors();
  }));
  on(main, "[data-check]", guard(async (b) => {
    const r = await api("/api/connectors/check", { name: b.dataset.check });
    toast(r.ok ? "Check passed" : r.problem, !r.ok); await pageConnectors();
  }));
  on(main, "[data-test]", guard(async (b) => {
    const card = b.closest("[data-connector]"), to = card.querySelector(".test-to");
    const r = await api("/api/connectors/test", { name: b.dataset.test, to: to ? to.value : "" });
    toast(r.ok ? "Test message sent" : r.problem, !r.ok); await pageConnectors();
  }));
  on(main, "[data-find]", guard(async (b) => {
    const r = await api("/api/connectors/discover", { name: b.dataset.find });
    if (!r.ok) { toast(r.problem, true); return; }
    const dialog = document.createElement("dialog");
    dialog.className = "picker";
    dialog.innerHTML = `<h3>Chats that wrote to the bot</h3><p class="muted">${esc(CHAT_HELP)}</p><div id="found-chats"></div><div class="row"><span class="spacer"></span>${UI.button("Cancel", { "data-no": true })}${UI.button("Add chosen", { kind: "primary", "data-yes": true })}</div>`;
    document.body.appendChild(dialog);
    const pick = chatPicker(dialog.querySelector("#found-chats"), r.chats);
    dialog.querySelector("[data-no]").onclick = () => dialog.close("no");
    dialog.querySelector("[data-yes]").onclick = () => dialog.close("yes");
    dialog.onclose = guard(async () => {
      const chosen = dialog.returnValue === "yes" ? pick() : {};
      dialog.remove();
      if (Object.keys(chosen).length) { await api("/api/connectors/targets", { name: b.dataset.find, add: chosen }); toast("Chats added"); await pageConnectors(); }
    });
    dialog.showModal();
  }));
  main.querySelectorAll("[data-kind]").forEach((card) => (card.onkeydown = (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); card.click(); } }));
  on(main, "[data-kind]", (card) => {
    const kind = card.dataset.kind;
    const area = document.getElementById("add-area");
    area.innerHTML = `<p><a href="#" id="back-kinds">← Choose another kind</a></p>${UI.header({ title: KINDS[kind].title, lead: KINDS[kind].blurb })}<div id="wizard"></div>`;
    document.getElementById("back-kinds").onclick = (event) => { event.preventDefault(); pageConnectors(); };
    SETUPS[kind](document.getElementById("wizard"), info, () => { toast("Connector ready"); pageConnectors(); });
  });
  sendBox(document.getElementById("send-box"), data.outbound, data.connectors, reportList.reports, "");
}

// Every secret the workspace refers to: where it is used, whether this page finds it, and how to save a missing one
async function pageSecrets() {
  const data = await api("/api/secrets");
  const info = { platform: data.platform, keychain: data.keychain };
  const missing = data.secrets.filter((s) => !s.found);
  const row = (s) => {
    const how = secretHowTo(s.scheme, s.name, info);
    return UI.card({ html: `<div class="row"><code>${esc(s.scheme)}:${esc(s.name)}</code> ${s.found ? UI.pill("found", "ok") : UI.pill("missing", "warn")}<span class="spacer"></span>${UI.button("Check again", { "data-recheck": true })}</div>
      <p class="muted">Used by ${s.used_by.map((u) => `<code>${esc(u)}</code>`).join(", ")}</p>
      ${s.found ? "" : `<p class="muted">${esc(how.text)}</p>${how.code ? UI.code(`sec-${esc(s.name)}`, how.code) : ""}`}` });
  };
  main.innerHTML = sectionTabs("secrets") + UI.header({ title: "Secrets", actionsHtml: UI.button("New connection", { kind: "primary", href: "#/connectors" }), lead: "Every password, token and key your workspace refers to. Keel never stores a value: it keeps only where to find it, and this page tells you which ones are set. A value is never shown." })
    + UI.tiles([[data.secrets.length, "Referenced", "accent"], [data.secrets.length - missing.length, "Found", "ok"], [missing.length, "Missing", missing.length ? "warn" : "ok"]])
    + `<p class="muted">“Found” means this page can see it. Your agent runs in its own environment, which may differ: after saving a secret, restart your agent, then ask it whether the secret is available to it. An environment variable is only seen by programs started after it was set; the keychain is seen at once.</p>`
    + (data.secrets.length ? data.secrets.map(row).join("") : UI.empty("Nothing refers to a secret yet. A secret field on an item, or a connector, will appear here."));
  on(main, "[data-recheck]", () => pageSecrets());
}

// -- the Controls page: what is running, the saved scripts, and the skills. Everything here works with no agent.

const ACTION_STATUS = {
  approved: ["approved", "ok"], unapproved: ["waiting for you", "warn"], changed: ["changed: off", "warn"],
  off: ["off", ""], invalid: ["invalid", "bad"], "no-script": ["script missing", "bad"],
};
const RUN_STATE = { running: "ok", finished: "", failed: "bad", stopped: "", ended: "warn" };
const openLogs = new Set(); // the runs whose log is showing, kept across refreshes
const logTexts = new Map(); // what each log last showed, so a redraw does not blink
let runsShown = ""; // the runs as drawn: they are redrawn only when something about them changed
let controlsTimer = null;

const argText = (args) => Object.entries(args).map(([k, v]) => `${k}=${v}`).join(" ");

function runCard(run) {
  const links = run.state === "running" ? run.urls.map((u) => UI.button(run.urls.length > 1 ? `Open ${u.replace(/^https?:\/\//, "").replace(/\/$/, "")}` : "Open", { href: u, target: "_blank", rel: "noopener noreferrer" })).join("") : "";
  const when = run.state === "running" ? `since ${run.started}` : `${run.ended ? `ended ${run.ended}` : `started ${run.started}`}${run.state === "failed" ? `, exit ${run.exit_code}` : ""}`;
  return UI.card({ html: `<div class="row"><strong>${esc(run.action)}</strong>${argText(run.args) ? ` <code>${esc(argText(run.args))}</code>` : ""} ${UI.pill(run.state, RUN_STATE[run.state])}<span class="spacer"></span>${links}
    ${UI.button(openLogs.has(run.key) ? "Hide log" : "Log", { "data-log": run.key })}${run.state === "running" ? UI.button("Stop", { kind: "danger-outline", "data-stop": run.key }) : ""}</div>
    <p class="muted">${esc(when.replace(/T/g, " ").replace(/\+00:00/g, " UTC"))}</p>
    ${openLogs.has(run.key) ? `<pre class="code run-log" data-log-text="${esc(run.key)}">${esc(logTexts.get(run.key) ?? "…")}</pre>` : ""}` });
}

// Only this part of the page is redrawn while something runs, so what is typed in a form stays.
function drawRuns(runs) {
  const box = document.getElementById("runs");
  const signature = JSON.stringify([runs, [...openLogs]]);
  if (box.innerHTML && signature === runsShown) { fillLogs(box); return; }
  runsShown = signature;
  box.innerHTML = runs.length ? UI.section("Running") + runs.map(runCard).join("") : "";
  const count = document.querySelector("#controls-running .n");
  if (count) count.textContent = runs.filter((r) => r.state === "running").length;
  on(box, "[data-log]", (el) => {
    openLogs.has(el.dataset.log) ? openLogs.delete(el.dataset.log) : openLogs.add(el.dataset.log);
    drawRuns(runs);
  });
  on(box, "[data-stop]", guard(async (el) => {
    const run = runs.find((r) => r.key === el.dataset.stop);
    el.disabled = true;
    await api("/api/actions/stop", { id: run.action, args: run.args });
    toast(`Stopped ${run.action}`);
    await refreshRuns();
  }));
  fillLogs(box);
}

// The newest lines stay in view, unless the reader has scrolled up to read something.
function fillLogs(box) {
  box.querySelectorAll("[data-log-text]").forEach(async (pre) => {
    const data = await api(`/api/actions/log?key=${encodeURIComponent(pre.dataset.logText)}`).catch(() => null);
    if (!data) return;
    const first = pre.textContent === "…";
    const atEnd = pre.scrollHeight - pre.scrollTop - pre.clientHeight < 8;
    const text = data.text || "(nothing printed yet)";
    logTexts.set(pre.dataset.logText, text);
    if (pre.textContent !== text) pre.textContent = text;
    if (first || atEnd) pre.scrollTop = pre.scrollHeight;
  });
}

async function refreshRuns() {
  clearTimeout(controlsTimer);
  if (pageKey !== "controls") return;
  const data = await api("/api/actions");
  if (pageKey !== "controls" || !document.getElementById("runs")) return;
  drawRuns(data.runs);
  if (data.runs.some((r) => r.state === "running")) controlsTimer = setTimeout(guard(refreshRuns), 3000);
}

function argFields(r) {
  return r.args.map((name) => {
    const id = `arg-${r.id}-${name}`;
    const choices = r.choices[name];
    return `<div>${UI.field({ id, label: name, type: choices ? "select" : "text", hint: r.arg_help[name] || "", optionsHtml: choices ? UI.options([["", "(not given)"], ...choices]) : "", "data-arg": name })}</div>`;
  }).join("");
}

function actionCard(r) {
  const [label, kind] = ACTION_STATUS[r.status] || [r.status, ""];
  const listens = r.listens.length ? ` · listens to ${r.listens.map(esc).join(", ")}${r.mode === "block" ? " (can block)" : ""}` : "";
  const used = r.runs ? `ran ${r.runs}×${r.failures ? `, ${r.failures} failed` : ""}${r.last_run ? `, last ${esc(r.last_run.slice(0, 10))}` : ""}` : "never run";
  const buttons = (r.status === "invalid" ? "" : UI.button(r.status === "approved" ? "View" : "Review", { "data-review": r.id }))
    + (r.status === "invalid" || r.status === "no-script" ? "" : r.status === "off" ? UI.button("Switch on", { "data-on": r.id }) : UI.button("Switch off", { "data-off": r.id }))
    + UI.button("Delete", { kind: "danger", "data-remove": r.id });
  const run = r.runnable ? `<div class="row run-form" data-form="${esc(r.id)}">${argFields(r)}${UI.button(r.background ? "Start" : "Run", { kind: "primary", "data-run": r.id })}</div>` : "";
  const pills = UI.pill(r.status === "off" && !r.off_by_person ? "off (by the agent)" : label, kind) + (r.tier ? UI.pill(r.tier) : "")
    + (r.background ? UI.pill("keeps running") : "") + (r.tier && !r.script ? UI.pill("needs an agent", "warn") : "");
  return UI.card({ html: `<div class="row"><strong>${esc(r.title)}</strong> <code>${esc(r.id)}</code> ${pills}<span class="spacer"></span>${buttons}</div>
    <p class="muted">${esc(r.problem || r.description)}</p>
    <p class="muted">${used}${listens}</p>
    ${r.instructions ? UI.details("Instructions", `<pre class="code">${esc(r.instructions)}</pre>`) : ""}
    ${run}<div id="out-${esc(r.id)}"></div><div id="review-${esc(r.id)}"></div>` });
}

function skillRow(k) {
  const state = k.state === "off" ? (k.off_by_person ? "off" : "off (by the agent)") : k.state === "on" ? "on" : k.state;
  return [`<strong>${esc(k.name)}</strong>`, `<span class="muted">${esc(k.description)}</span>`, UI.pill(state, k.state === "on" ? "ok" : ""),
    UI.button(k.state === "off" ? "Switch on" : "Switch off", { "data-skill": k.name, "data-to": k.state === "off" ? "1" : "0", "aria-label": `Switch ${k.name} ${k.state === "off" ? "on" : "off"}` })];
}

async function pageControls() {
  clearTimeout(controlsTimer);
  const data = await api("/api/actions");
  const rows = data.actions;
  const waiting = rows.filter((r) => r.status === "unapproved" || r.status === "changed").length;
  const running = data.runs.filter((r) => r.state === "running").length;
  main.innerHTML = sectionTabs("controls") + UI.header({ title: "Actions", lead: "Saved scripts and switches. You can run everything here without an agent. A script your agent saved is ready at once; one added by hand, or changed since, waits until you have read it. They run on your machine with your permissions." })
    + `<div class="tiles"><div id="controls-running">${UI.tile(running, "Running", running ? "ok" : "accent")}</div>${UI.tile(rows.length, "Actions", "accent")}${UI.tile(waiting, "Waiting for you", waiting ? "warn" : "ok")}</div>`
    + '<div id="runs"></div>'
    + UI.section("Actions")
    + (rows.length ? rows.map(actionCard).join("") : UI.empty("No actions yet. Ask your agent to save a repeated task as an action, or add a Markdown file and its script to .keel/actions/."))
    + UI.section("Skills")
    + (data.skills.length
      ? UI.table(["Skill", "When it is used", "State", ""], data.skills.map(skillRow)) + '<p class="muted">Claude Code skills in .claude/skills. Switching one writes the skillOverrides setting in .claude/settings.local.json; restart a session that is already running.</p>'
      : UI.empty("No skills in .claude/skills."));
  on(main, "[data-review]", guard(async (el) => {
    const id = el.dataset.review;
    const box = document.getElementById(`review-${id}`);
    if (box.innerHTML) { box.innerHTML = ""; return; }
    const one = await api(`/api/actions/one?id=${encodeURIComponent(id)}`);
    box.innerHTML = `<pre class="code">${esc(one.review)}</pre>` + (one.approved ? "" : `<div class="row">${UI.button("I have read it: approve", { kind: "primary", "data-approve": id })}</div>`);
    on(box, "[data-approve]", guard(async () => {
      await api("/api/actions/approve", { id, sha: one.sha });
      toast(`Approved ${id}`);
      await pageControls();
    }));
  }));
  on(main, "[data-run]", guard(async (el) => {
    const r = rows.find((row) => row.id === el.dataset.run);
    const args = {};
    el.closest("[data-form]").querySelectorAll("[data-arg]").forEach((input) => { if (input.value) args[input.dataset.arg] = input.value; });
    if (r.tier === "outbound") {
      const yes = await confirmDialog({ title: `Run ${r.id}?`, bodyHtml: `It sends something off this machine${argText(args) ? `, with <code>${esc(argText(args))}</code>` : ""}.`, confirm: r.background ? "Start" : "Run", kind: "primary" });
      if (!yes) return;
    }
    const box = document.getElementById(`out-${r.id}`);
    el.disabled = true;
    box.innerHTML = `<p class="muted">${r.background ? "Starting" : "Running"}…</p>`;
    try {
      const result = await api("/api/actions/run", { id: r.id, args });
      const output = result.output || {};
      if (r.background && result.ok && output.state === "running") {
        box.innerHTML = "";
        toast(`Started ${r.id}`);
      } else {
        const shown = !result.ok ? `Failed: ${result.error}${output.text ? `\n\n${output.text}` : ""}` : output.text !== undefined ? output.text : JSON.stringify(output, null, 2);
        box.innerHTML = `<pre class="code">${esc(String(shown))}</pre><p class="muted">${result.ms} ms</p>`;
      }
    } catch (error) {
      box.innerHTML = "";
      throw error;
    } finally {
      el.disabled = false;
    }
    await refreshRuns();
  }));
  const switchAction = (to) => guard(async (el) => {
    const id = el.dataset[to ? "on" : "off"];
    await api("/api/actions/switch", { id, on: to });
    toast(to ? "Switched on" : "Switched off");
    await pageControls();
  });
  on(main, "[data-on]", switchAction(true));
  on(main, "[data-off]", switchAction(false));
  on(main, "[data-skill]", guard(async (el) => {
    await api("/api/skills/switch", { name: el.dataset.skill, on: el.dataset.to === "1" });
    toast(el.dataset.to === "1" ? "Switched on" : "Switched off");
    await pageControls();
  }));
  on(main, "[data-remove]", guard(async (el) => {
    const id = el.dataset.remove;
    const yes = await confirmDialog({ title: `Delete ${id}?`, bodyHtml: "Its Markdown file and script are deleted for good, along with its approval, its run count and its logs. A running copy is stopped. Nothing else changes.", confirm: "Delete" });
    if (!yes) return;
    await api("/api/actions/remove", { id });
    toast(`Deleted ${id}`);
    await pageControls();
  }));
  runsShown = "";
  drawRuns(data.runs);
  if (running) controlsTimer = setTimeout(guard(refreshRuns), 3000);
}

// -- the Extensions page: Telegram's settings and the lists of tools find_tool can suggest -------------------------

const SWITCHES = [
  ["midturn", "Messages while Claude works", "What you send from your phone reaches Claude between its tool calls; /stop halts it."],
  ["progress", "Progress message", "While you are away, one message shows what Claude is doing, edited in place and removed at the end."],
  ["permissions", "Permission buttons", "Allow or Deny a permission prompt from your phone while you are away."],
];

const onChange = (root, selector, handler) => root.querySelectorAll(selector).forEach((el) => (el.onchange = () => handler(el)));

async function pageExtensions() {
  const data = await api("/api/extensions");
  const t = data.telegram;
  const switchRow = ([key, label, help]) => `<label class="row"><input type="checkbox" data-switch="${key}" ${t[key] ? "checked" : ""}> <strong>${esc(label)}</strong></label><p class="muted">${esc(help)}</p>`;
  const telegram = !t.installed
    ? UI.card({ html: `<p>Telegram is not set up on this machine. It needs your bot's token, which only you should type, so it is done in a terminal:</p><pre class="code">keel setup --guided</pre><p class="muted">One setup serves every project.</p>` })
    : UI.card({ html: `<div class="row"><strong>Telegram</strong> ${UI.pill(t.paused ? "paused" : "on", t.paused ? "warn" : "ok")}<span class="spacer"></span>${UI.button(t.paused ? "Resume" : "Pause", { "data-pause": t.paused ? "0" : "1" })}</div>
      <p class="muted">Chat ${esc(String(t.chat_id))}${t.muted ? ` · quiet in ${t.muted} project${t.muted === 1 ? "" : "s"}` : ""}. Pings you when Claude finishes and takes your reply into the session. ${t.group_linked ? "Each project posts in its own topic of your linked group." : "One chat for every project; <code>keel extensions link telegram</code> gives each project its own topic."}</p>
      ${SWITCHES.map(switchRow).join("")}
      <div class="row"><label>Ping contains <select data-choice="detail"><option value="status" ${t.detail === "status" ? "selected" : ""}>status only</option><option value="full" ${t.detail === "full" ? "selected" : ""}>its last reply too</option></select></label>
      <label>Wait for a reply (minutes) <input type="number" min="0" max="240" value="${t.listen_minutes}" data-number="listen_minutes" style="width:5em"></label>
      <label>Keep the Mac awake (minutes) <input type="number" min="0" max="120" value="${t.awake_minutes}" data-number="awake_minutes" style="width:5em"></label></div>
      <p class="muted">Waiting happens only while you are away from the keyboard (${esc(String(t.away_seconds))} s idle)${t.listen_when === "always" ? "; testing mode is on for the next hour" : ""}.</p>` });
  main.innerHTML = sectionTabs("extensions") + UI.header({ title: "Telegram", lead: "Set up once on this machine, for every project." }) + telegram;
  onChange(main, "[data-switch]", guard(async (el) => { await api("/api/extensions/set", { field: el.dataset.switch, value: el.checked }); toast("Saved"); await pageExtensions(); }));
  onChange(main, "[data-choice]", guard(async (el) => { await api("/api/extensions/set", { field: el.dataset.choice, value: el.value }); toast("Saved"); }));
  onChange(main, "[data-number]", guard(async (el) => { await api("/api/extensions/set", { field: el.dataset.number, value: parseInt(el.value, 10) || 0 }); toast("Saved"); }));
  on(main, "[data-pause]", guard(async (el) => { await api("/api/extensions/pause", { paused: el.dataset.pause === "1" }); await pageExtensions(); }));
  if (t.installed) await unattendedCard();
}

// Unattended mode (experimental): one switch for each running session; only a click here turns it on
async function unattendedCard() {
  const u = await api("/api/unattended");
  const facts = [
    u.on ? `${Math.floor(u.minutes_left / 60)} h ${u.minutes_left % 60} min left` : "",
    u.battery === null ? "" : `battery ${u.battery}%`,
    u.charging === null ? "" : u.charging ? "on power" : "on battery",
  ].filter(Boolean).join(" · ");
  const rows = u.sessions.map((s) => `<p><label class="row"><input type="checkbox" data-unattended="${esc(s.id)}" data-label="${esc(s.label)}" ${s.on ? "checked" : ""} ${u.offered ? "" : "disabled"}> ${esc(s.label)}</label></p>`).join("");
  const card = UI.card({ html: `<div class="row"><strong>Unattended mode</strong> ${UI.pill("experimental", "warn")} ${UI.pill(u.on ? "on" : "off", u.on ? "ok" : "")}<span class="spacer"></span>${u.on ? UI.button("Turn off", { "data-unattended-off": true }) : ""}</div>
    <p class="muted">Work goes on while you are away: what it needs reaches Telegram as buttons. Switch it on for the sessions you want. It ends when they end, at 15% battery without a charger, or after 12 hours.</p>
    <p class="muted">${esc(u.supported)}</p>${facts ? `<p class="muted">${esc(facts)}</p>` : ""}${rows || UI.empty("No session is running. A Claude Code session appears here after its first message or stop, a crew job while it is going.")}` });
  main.insertAdjacentHTML("beforeend", card);
  onChange(main, "[data-unattended]", guard(async (el) => {
    const turnOn = el.checked;
    if (turnOn && !(await confirmDialog({ title: "Turn on Unattended mode?", bodyHtml: `Experimental. For “${esc(el.dataset.label)}”: questions, documents and permission prompts wait for you on Telegram, and this computer does not idle-sleep. ${esc(u.supported)} Do not put a running laptop in a bag.`, confirm: "Turn on", kind: "primary" }))) return pageExtensions();
    try { await api("/api/unattended/set", { id: el.dataset.unattended, on: turnOn }); } finally { await pageExtensions(); }
  }));
  on(main, "[data-unattended-off]", guard(async () => { await api("/api/unattended/off", {}); await pageExtensions(); }));
}

// lists of tools published on the web, part of the library
async function pageToolLists() {
  const data = await api("/api/extensions");
  const lists = data.registries.length
    ? data.registries.map((r) => `<div class="row"><code>${esc(r.url)}</code> <span class="muted">${r.count} tools, fetched ${esc(r.fetched.slice(0, 10))}</span><span class="spacer"></span>${UI.button("Remove", { kind: "danger", "data-reg-remove": r.url })}</div>`).join("") + `<p>${UI.button("Refresh all", { "data-reg-refresh": "1" })}</p>`
    : `<p class="muted">None yet. Add one so your agent can also be pointed to tools published elsewhere.</p>`;
  const registry = UI.card({ html: `<strong>Tool lists</strong><p class="muted">Lists of tools published on the web (for example the Tools site). They are fetched only when you add or refresh one; searching reads the saved copy and never goes online. What they say is only a suggestion: Keel never runs it.</p>${lists}
    <div class="row"><input type="url" id="reg-url" placeholder="https://tools.eknath.dev/index.json" style="flex:1">${UI.button("Add", { kind: "primary", "data-reg-add": "1" })}</div>` });
  main.innerHTML = sectionTabs("tool-lists") + UI.header({ title: "Tool lists", lead: "Tools published elsewhere that your agents may be pointed to." }) + registry;
  on(main, "[data-reg-add]", guard(async () => { await api("/api/extensions/registry/add", { url: document.getElementById("reg-url").value }); toast("Added"); await pageToolLists(); }));
  on(main, "[data-reg-refresh]", guard(async () => { await api("/api/extensions/registry/refresh", {}); toast("Refreshed"); await pageToolLists(); }));
  on(main, "[data-reg-remove]", guard(async (el) => { await api("/api/extensions/registry/remove", { url: el.dataset.regRemove }); toast("Removed"); await pageToolLists(); }));
}

// -- the Quick links page: pin, order, and add -----------------------------------------------------------------

async function pageQuickLinks() {
  const data = await api("/api/pins?all=1");
  if (!data.installed) {
    main.innerHTML = sectionTabs("links") + UI.header({ title: "Quick links", lead: "Bookmarks for the places your work lives: stores, internal docs, tools. Pinned ones show in the sidebar and in your agent's briefing." })
      + UI.empty("No quick links yet.", UI.button("Add quick links", { kind: "primary", id: "install-ql" }));
    document.getElementById("install-ql").onclick = guard(async () => { await api("/api/preset/quick-links", {}); await refreshState(); pageQuickLinks(); });
    return;
  }
  const pinned = data.entries.filter((e) => e.pin !== null);
  const save = guard(async (ids) => { await api("/api/pins/order", { ids }); await refreshState(); pageQuickLinks(); });
  const order = pinned.map((e) => e.id);
  const orderRows = pinned.map((e, i) => `<li draggable="true" data-pin-id="${esc(e.id)}"><span class="grip" aria-hidden="true">⋮⋮</span><strong>${esc(e.title)}</strong>
      <span class="muted">${e.children.length ? `${e.children.length} link${e.children.length === 1 ? "" : "s"}` : "link"}</span><span class="spacer"></span>
      ${UI.button("↑", { "data-up": e.id, "aria-label": `Move ${e.title} up`, disabled: i === 0 })}${UI.button("↓", { "data-down": e.id, "aria-label": `Move ${e.title} down`, disabled: i === pinned.length - 1 })}${UI.button("Unpin", { "data-unpin": e.id })}</li>`).join("");
  const entryCard = (e) => UI.card({ html: `<div class="row"><strong>${esc(e.title)}</strong> ${e.pin !== null ? UI.pill(`pinned #${e.pin}`, "ok") : ""}<span class="spacer"></span>
      ${e.pin === null ? UI.button("Pin", { "data-pin": e.id }) : ""}${UI.button("Edit", { href: `#/edit/links/${e.id}` })}</div>
    <p class="muted">${esc(e.description)}</p>
    ${e.url ? `<p>${qlLink(e)}</p>` : ""}
    ${e.children.length ? `<ul class="links">${e.children.map((c) => `<li>${qlLink(c)} <span class="muted">${esc(c.description)}</span> <a class="muted" href="#/edit/links/${esc(c.id)}">edit</a></li>`).join("")}</ul>` : (e.url ? "" : '<p class="muted">An empty group. Add a link to it below.</p>')}` });
  const groups = data.entries.filter((e) => !e.url);
  main.innerHTML = sectionTabs("links") + UI.header({ title: "Quick links", lead: "The places your work lives. Pinned entries show in the sidebar, in this order, and in your agent's briefing (titles and descriptions, never addresses), so give each a short title and a one-line description of what it is and when to use it." })
    + UI.section("Pinned order")
    + (pinned.length ? `<ul class="pin-order" id="pin-order">${orderRows}</ul><p class="muted">Drag to reorder, or use the arrows.</p>` : UI.empty("Nothing is pinned yet. Pin an entry below."))
    + UI.section("Add")
    + `<div class="grid two">${UI.card({ html: `<h3>A link</h3><form id="ql-link" autocomplete="off">
        ${UI.field({ id: "ql-title", label: "Title", required: true, placeholder: "App Store" })}
        ${UI.field({ id: "ql-url", label: "Address", required: true, placeholder: "https://", type: "url" })}
        ${UI.field({ id: "ql-desc", label: "What is it, and when to use it", required: true, placeholder: "The iOS listing: check ratings and release notes" })}
        ${UI.field({ id: "ql-group", label: "In group", type: "select", optionsHtml: UI.options([["", "(none: a lone link)"], ...groups.map((g) => [g.id, g.title])]) })}
        ${UI.field({ id: "ql-pin", label: "Pin it (only for a lone link)", type: "checkbox" })}${UI.submit("Add the link")}</form>` })}
      ${UI.card({ html: `<h3>A group</h3><form id="ql-grp" autocomplete="off">
        ${UI.field({ id: "qg-title", label: "Title", required: true, placeholder: "Stores" })}
        ${UI.field({ id: "qg-desc", label: "What is in it", required: true, placeholder: "Where the apps are listed" })}
        ${UI.field({ id: "qg-pin", label: "Pin it", type: "checkbox", value: true })}${UI.submit("Add the group")}</form>` })}</div>`
    + UI.section("All entries") + (data.entries.map(entryCard).join("") || UI.empty("No entries yet."));
  const taken = new Set([...data.entries.flatMap((e) => [e.id, ...e.children.map((c) => c.id)])]);
  const freshId = (title) => { const base = slugify(title) || "link"; let id = base, n = 2; while (taken.has(id)) id = `${base}-${n++}`; return id; };
  const move = (id, delta) => { const ids = [...order], i = ids.indexOf(id); ids.splice(i + delta, 0, ids.splice(i, 1)[0]); save(ids); };
  on(main, "[data-up]", (b) => move(b.dataset.up, -1));
  on(main, "[data-down]", (b) => move(b.dataset.down, 1));
  on(main, "[data-unpin]", (b) => save(order.filter((i) => i !== b.dataset.unpin)));
  on(main, "[data-pin]", (b) => save([...order, b.dataset.pin]));
  let dragged = null;
  main.querySelectorAll("[data-pin-id]").forEach((li) => {
    li.ondragstart = (event) => { dragged = li.dataset.pinId; event.dataTransfer.setData("text/plain", dragged); };
    li.ondragover = (event) => event.preventDefault();
    li.ondrop = (event) => { event.preventDefault(); if (!dragged || dragged === li.dataset.pinId) return; const ids = order.filter((i) => i !== dragged); ids.splice(ids.indexOf(li.dataset.pinId), 0, dragged); save(ids); };
  });
  const val = (id) => document.getElementById(id).value.trim();
  document.getElementById("ql-link").onsubmit = guard(async (event) => {
    event.preventDefault();
    const id = freshId(val("ql-title")), parent = val("ql-group");
    await call("add_item", { collection: "links", id, title: val("ql-title"), description: val("ql-desc"), url: val("ql-url"), ...(parent ? { parent } : {}) });
    if (!parent && document.getElementById("ql-pin").checked) await api("/api/pins/order", { ids: [...order, id] });
    toast("Link added"); await refreshState(); pageQuickLinks();
  });
  document.getElementById("ql-grp").onsubmit = guard(async (event) => {
    event.preventDefault();
    const id = freshId(val("qg-title"));
    await call("add_item", { collection: "links", id, title: val("qg-title"), description: val("qg-desc") });
    if (document.getElementById("qg-pin").checked) await api("/api/pins/order", { ids: [...order, id] });
    toast("Group added"); await refreshState(); pageQuickLinks();
  });
}

async function pageReports() {
  const [list, data] = await Promise.all([api("/api/reports"), api("/api/connectors")]);
  const rows = list.reports.map((r) => [`<a href="/report/${encodeURIComponent(r.name)}" target="_blank" rel="noopener">${esc(r.name)}</a>`, `${Math.max(1, Math.round(r.bytes / 1024))} KB`, esc(new Date(r.modified * 1000).toLocaleString()), UI.button("Send…", { "data-send": r.name })]);
  main.innerHTML = sectionTabs("reports") + UI.header({ title: "Reports", leadHtml: '<p class="lead">PDF reports made from Markdown with a browser on this machine (Chrome, Chromium, Edge or Brave). They stay in <code>.keel/local/reports</code>, which git ignores.</p>' })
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
    + (result.hits.length ? `<ul class="links">${result.hits.map((h) => `<li><a href="${L("c/")}${esc(h.collection)}/${esc(h.id)}">${esc(h.title)}</a> ${UI.pill(h.collection)}<div class="muted desc">${esc(gist(h.description))}</div></li>`).join("")}</ul>` : UI.empty("Nothing matched. Try fewer or different words."));
}

// -- setup wizard --------------------------------------------------------------------------------------------

const AGENT_STEPS = [
  { what: "skill", key: "skill", title: "Claude Code skills", text: "Two skills: how to use the Keel tools, and how to onboard a folder." },
  { what: "agents-md", key: "agents_md", title: "AGENTS.md block", text: "The same guidance for Codex and other agents, in a marked block that only Keel edits." },
  { what: "mcp", key: "mcp", title: "MCP server registration", text: "Registers Keel's tools for Claude Code in .mcp.json, a new file in your project that git does not track yet (commit it to share the setup, or ignore it). Claude Code asks you to approve the server once: start claude in this folder and approve it, or run /mcp; until then the agent has no Keel tools and the keel command line still works. Needs keel on your PATH. Other MCP clients: use the command below." },
  { what: "hooks", key: "hooks", title: "Session-start hook", text: "Claude Code runs the briefing at the start of every session, so it always begins informed. Edits .claude/settings.json (everything else in it is kept)." },
];

async function pageSetup() {
  if (!info.workspace) return setupFirstRun();
  const [s, checklist, { candidates: found }, home] = await Promise.all(["status", "checklist", "discover", "home"].map((name) => api(`/api/setup/${name}`)));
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
  main.innerHTML = sectionTabs("setup") + UI.header({ title: "Setup", lead: "Each step is safe to repeat. Nothing is written until you press a button." }) + modeCard + UI.steps([
    UI.step(1, "Workspace", `<p>“${esc(info.workspace.name)}” lives in <code>${esc(info.workspace.root)}</code>, which is git-friendly and hidden from your project's own folders.</p>`, true),
    UI.step(2, "Projects", `<p>Folders that look like projects (a git repository or a build file). Registering them lets the briefing show each one.</p>
      ${found.length ? projectsRows + (found.some((c) => !c.registered) ? `<p>${UI.button("Register selected", { kind: "primary", id: "register" })}</p>` : "") : '<p class="muted">No project folders found under this folder.</p>'}`, allRegistered),
    ...(home.applies ? [UI.step(3, "Where the workspace lives", homeHtml(home), home.settled)] : []),
    UI.step(4, "Teach your agent", `<p>Generated from the tool list, so it always matches.</p>${agentCards}`, agentDone),
    UI.step(5, "Connect your agent", `<p>Run this once in a terminal so Claude Code can use Keel's tools. Other agents: register the generic command as an MCP server in their settings.</p>
      <p><strong>Claude Code</strong></p>${UI.code("cmd-claude", s.mcp.claude)}<p><strong>Any MCP client</strong></p>${UI.code("cmd-generic", s.mcp.generic)}`),
    UI.step(6, "Connectors", '<p>Telegram, Cliq and email are set up on the <a href="#/connectors">Connectors</a> page (or with <code>keel connect</code>).</p>'),
    UI.step(7, "Health check", `<p>${s.doctor.errors ? `${s.doctor.errors} error(s)` : "No errors"}, ${s.doctor.warnings} warning(s). ${UI.button("Run the doctor", { id: "run-doctor" })}</p><div id="doctor-out"></div>`, !s.doctor.errors),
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
  wireHome();
  document.getElementById("run-doctor").onclick = guard(async () => {
    const report = await call("doctor");
    document.getElementById("doctor-out").innerHTML = report.findings.length
      ? UI.table([], report.findings.map((f) => [UI.pill(f.severity, f.severity === "error" ? "bad" : "warn"), `<code>${esc(f.where || "workspace")}</code>`, esc(f.message)]))
      : `<p>${UI.pill("all clear", "ok")}</p>`;
    renderHealth(true);
  });
}

// -- where the workspace lives, and saving it between machines -------------------------------------------------

const HOME_CHOICES = [["", "Choose…"], ["project", "In this project's repository (fine for a private one)"], ["separate", "Out of it, in a repository of its own (right for a public one)"]];

function homeHtml(home) {
  if (home.own_repo && home.hidden) return syncHtml(home);
  if (home.choice === "project" && !home.own_repo) return `<p>${UI.pill("kept in this repository", "ok")} You chose that on this machine. The todos, notes and docs are reviewed and merged with the code, so keep them there only if the repository is private.</p>`;
  const untrack = home.plan && home.plan.untrack ? `<label><input type="checkbox" id="home-untrack"> Stop tracking the ${esc(home.plan.untrack)} <code>.keel/</code> file(s) this project already commits <span class="muted">(they stay in its history; you commit the removal)</span></label>` : "";
  return `<p><code>.keel/</code> holds your todos, notes and docs. A private repository can keep it; a public one would publish it. Either is fine: it is your choice, and nothing changes until you press Apply.</p>
    ${home.own_repo ? `<p>${UI.pill("not hidden yet", "warn")} <code>.keel/</code> is a repository of its own, but this project's repository does not ignore it yet.</p>` : ""}
    ${UI.field({ id: "home-choice", label: "Where should it live?", type: "select", optionsHtml: UI.options(HOME_CHOICES, home.own_repo ? "separate" : "") })}
    <div id="home-out" ${home.own_repo ? "" : "hidden"}>
      ${UI.field({ id: "home-remote", label: "Address of its own repository", hint: "Optional, and nothing is sent. Use a private one if you want a backup, for example https://example.com/me/notes.git." })}
      <label><input type="checkbox" id="home-agent" checked> Also hide the agent files Keel generated (<code>.mcp.json</code>, skills, commands) <span class="muted">(they are rebuilt with <code>keel init-agent</code>)</span></label>
      ${untrack}
      <p class="muted">This is what Apply will do:</p><pre id="home-plan">${esc((home.plan ? home.plan.lines : []).join("\n"))}</pre>
    </div>
    <p>${UI.button("Apply", { kind: "primary", id: "home-apply" })}</p>`;
}

function syncHtml(home) {
  const s = home.sync || {};
  const where = home.remote ? `, remote <code>${esc(home.remote)}</code>` : ", no remote yet";
  const head = `<p>${UI.pill("in its own repository", "ok")} The project's repository ignores <code>.keel/</code>${where}.</p>`;
  if (!home.remote) {
    return head + `<p class="muted">It has no remote yet, so it is kept on this machine only. Give it the address of a repository (a private one, if you like) to back it up and share it between machines.</p>${UI.field({ id: "home-remote", label: "Address of the remote", hint: "Nothing is sent until you press Sync now." })}<p>${UI.button("Set the remote", { id: "home-setremote" })}</p>`;
  }
  if (s.problem) return head + `<p class="muted">${esc(s.problem)}</p>`;
  const counts = s.behind == null
    ? `${s.changed} unsaved file(s) · nothing sent to the remote yet`
    : `${s.changed} unsaved file(s) · ${s.ahead} to send · ${s.behind} to bring in <span class="muted">(as of the last check)</span>`;
  return head + `<p>Branch <code>${esc(s.branch)}</code>: ${counts}</p>
    <p>${UI.button("Save", { id: "sync-save" })} ${UI.button("Check for changes", { id: "sync-check" })}</p>
    <div id="sync-out"></div>`;
}

function wireHome() {
  const choice = document.getElementById("home-choice");
  if (choice) {
    const out = document.getElementById("home-out");
    const agent = document.getElementById("home-agent");
    choice.onchange = () => { out.hidden = choice.value !== "separate"; };
    if (agent) agent.onchange = guard(async () => {
      const fresh = await api(`/api/setup/home?agent_files=${agent.checked ? 1 : 0}`);
      if (fresh.plan) document.getElementById("home-plan").textContent = fresh.plan.lines.join("\n");
    });
    document.getElementById("home-apply").onclick = guard(async () => {
      if (!choice.value) { toast("Choose where it should live first", true); return; }
      if (choice.value === "project") {
        await api("/api/setup/home", { choice: "project" });
        toast("Kept in this repository"); pageSetup(); return;
      }
      const untrack = document.getElementById("home-untrack");
      const body = { choice: "separate", remote: document.getElementById("home-remote").value, agent_files: agent.checked, untrack: Boolean(untrack && untrack.checked) };
      const yes = await confirmDialog({ title: "Keep the workspace out of this repository?", bodyHtml: `<pre>${esc(document.getElementById("home-plan").textContent)}</pre>`, confirm: "Do it", kind: "primary" });
      if (!yes) return;
      const result = await api("/api/setup/home", body);
      toast(result.notes.join(". ")); await refreshState(); pageSetup();
    });
  }
  const setRemote = document.getElementById("home-setremote");
  if (setRemote) setRemote.onclick = guard(async () => {
    await api("/api/setup/home", { choice: "separate", remote: document.getElementById("home-remote").value });
    toast("Remote set; nothing was sent"); pageSetup();
  });
  const save = document.getElementById("sync-save");
  if (save) save.onclick = guard(async () => {
    const r = await api("/api/sync/save", {});
    toast(r.committed ? `Saved ${r.files} file(s)` : "Nothing to save"); pageSetup();
  });
  const check = document.getElementById("sync-check");
  if (check) check.onclick = guard(async () => {
    const seen = await api("/api/sync/preview");
    const box = document.getElementById("sync-out");
    box.innerHTML = `<pre>${esc(seen.lines.join("\n"))}</pre>` + (seen.refused.length ? "" : `<p>${UI.button("Sync now", { kind: "primary", id: "sync-run" })} <span class="muted">Saves, brings in what is new, checks it, then sends yours.</span></p>`);
    const run = document.getElementById("sync-run");
    if (run) run.onclick = guard(async () => {
      const done = await api("/api/sync/run", {});
      toast(done.notes.join(". ")); await refreshState(); pageSetup();
    });
  });
}

function setupFirstRun() {
  nav.innerHTML = "";
  main.innerHTML = UI.header({ title: "Welcome to Keel", lead: "One place for what your projects track, shared by you and your AI agents. Let's create a workspace." })
    + UI.card({ html: `<p>It will live in a hidden <code>.keel</code> folder inside <code>${esc(info.folder)}</code>.</p>`
      + UI.field({ id: "ws-name", label: "Name", value: info.folder.split(/[\\/]/).pop() })
      + UI.field({ id: "ws-preset", label: "Start with todos, RCAs, releases, a changelog, projects and docs", type: "checkbox", value: true })
      + UI.field({ id: "ws-dod", label: "Require a changelog entry before a todo can move to Testing", type: "checkbox" })
      + (info.in_git ? `<p class="muted">This folder is a git repository. <code>.keel/</code> holds your todos, notes and docs: a private repository can keep it, a public one would publish it. Either is fine; it is your choice.</p>`
        + UI.field({ id: "ws-home", label: "Where should the workspace live?", type: "select", optionsHtml: UI.options(HOME_CHOICES, "") })
        + `<div id="ws-out" hidden>${UI.field({ id: "ws-remote", label: "Address of its own repository", hint: "Optional, and nothing is sent." })}</div>` : "")
      + `<p>${UI.button("Create workspace", { kind: "primary", id: "ws-create" })}</p>`, class: "form" })
    + (info.in_git ? UI.card({ html: UI.details("I already have my workspace in a repository (a new machine)", `<p>Clone it into <code>.keel</code> here. The project's repository will ignore it.</p>${UI.field({ id: "ws-clone-url", label: "Address of the workspace's repository" })}<p>${UI.button("Clone it", { id: "ws-clone" })}</p>`) }) : "");
  const home = document.getElementById("ws-home");
  if (home) home.onchange = () => { document.getElementById("ws-out").hidden = home.value !== "separate"; };
  const clone = document.getElementById("ws-clone");
  if (clone) clone.onclick = guard(async () => {
    const result = await api("/api/setup/home/clone", { url: document.getElementById("ws-clone-url").value });
    toast(result.notes.join(". ")); await refreshState(); location.hash = "#/setup"; route();
  });
  document.getElementById("ws-create").onclick = guard(async () => {
    if (home && !home.value) { toast("Choose where the workspace should live first", true); return; }
    const made = await api("/api/setup/init", { name: document.getElementById("ws-name").value, preset: document.getElementById("ws-preset").checked, dod: document.getElementById("ws-dod").checked, ...(home ? { home: home.value, remote: document.getElementById("ws-remote").value } : {}) });
    if (made.home_error) toast(`Created, but: ${made.home_error}`, true);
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
  const mine = ++turn;
  reading.abort();
  reading = new AbortController();
  const over = loading(); // what is on screen stays as it is until the new page is there
  const hash = location.hash || "#/home";
  let parts = hash.slice(2).split("/").map(decodeURIComponent);
  const before = scope;
  scope = null;
  if (parts[0] === "p" && parts[1]) { scope = parts[1]; parts = parts.slice(2); }
  if (!parts.length) parts = ["home"];
  try {
    if (!info) await refreshState();
    else if (info.workspace && (scope !== before || !info.counts)) await refreshScope();
    if (mine !== turn) return;
    if (!info.workspace && parts[0] !== "help") { await pageSetup(); return; }
    const key = ["c", "new", "edit", "board", "fields"].includes(parts[0]) && parts[1] ? `c/${parts[1]}` : parts[0];
    pageKey = key === "actions" ? "controls" : key;
    navKey = sectionOf(pageKey);
    renderNav(navKey);
    renderHealth();
    if (parts[0] === "home") await pageHome(scope);
    else if (parts[0] === "c" && parts[2]) await pageItem(parts[1], parts[2]);
    else if (parts[0] === "c") await pageCollection(parts[1]);
    else if (parts[0] === "board") await pageBoard(parts[1]);
    else if (parts[0] === "new" && parts[1] === "collection") await pageNewCollection();
    else if (parts[0] === "new") await pageForm(parts[1], null, parts[2]);
    else if (parts[0] === "fields") await pageEditCollection(parts[1]);
    else if (parts[0] === "edit") await pageForm(parts[1], parts[2]);
    else if (parts[0] === "crew") await pageCrew(parts[1], parts[2]);
    else if (parts[0] === "chat") await pageChat();
    else if (parts[0] === "library") await pageLibrary();
    else if (parts[0] === "import") await pageImport();
    else if (parts[0] === "connectors") await pageConnectors();
    else if (parts[0] === "secrets") await pageSecrets();
    else if (parts[0] === "links") await pageQuickLinks();
    else if (parts[0] === "reports") await pageReports();
    else if (parts[0] === "controls" || parts[0] === "actions") await pageControls();
    else if (parts[0] === "hooks") await pageHooks();
    else if (parts[0] === "extensions") await pageExtensions();
    else if (parts[0] === "tool-lists") await pageToolLists();
    else if (parts[0] === "modes") await pageModes(parts[1], parts[2] === "draft");
    else if (parts[0] === "issues") await pageIssues();
    else if (parts[0] === "pulls") await pagePulls();
    else if (parts[0] === "addons") await pageAddons();
    else if (parts[0] === "numbers") await pageNumbers(["7", "30", "90"].includes(parts[1]) ? parts[1] : undefined);
    else if (parts[0] === "phone") await pagePhone();
    else if (parts[0] === "settings") await pageSettings();
    else if (parts[0] === "search") await pageSearch(parts.slice(1).join("/"));
    else if (parts[0] === "setup") await pageSetup();
    else if (parts[0] === "help") await pageHelp(parts[1]);
    else await pageHome(scope);
    main.focus({ preventScroll: true });
  } catch (error) {
    if (mine === turn) main.innerHTML = UI.header({ title: "Something went wrong", lead: error.message });
  } finally { over(); } // also when another page was asked for meanwhile
}

// One Keel per profile: when another `keel ui` is in use, nothing else shows until the owner picks one of the two
async function claim() {
  // a server started before this file was changed has no such address: carry on, do not stop at "not found"
  const { other } = await api("/api/server").catch(() => ({}));
  if (!other) return;
  const since = other.since ? ` since ${new Date(other.since).toLocaleString()}` : "";
  main.innerHTML = UI.header({ title: "Keel is already open", lead: "One Keel runs for each profile. Pick which one stays." })
    + UI.card({ html: `<p>Another one has been running${esc(since)} on port ${esc(other.port)}, for <code>${esc(other.folder)}</code>.</p>
      <p class="muted">Use here stops it, with any previews it started, and carries on in this window. Crew agents keep working.</p>
      <div class="row"><span class="spacer"></span>${UI.button("Keep the other one", { id: "keep-other" })}${UI.button("Use here", { kind: "primary", id: "use-here" })}</div>` });
  await new Promise((resolve) => {
    document.getElementById("use-here").onclick = guard(async () => { await api("/api/server/use-here", {}); resolve(); });
    document.getElementById("keep-other").onclick = guard(async () => {
      await api("/api/server/leave", {});
      main.innerHTML = UI.header({ title: "This one has stopped", lead: "Go back to the Keel window you already had open. You can close this tab." });
    });
  });
}

claim().then(() => { window.addEventListener("hashchange", route); return refreshState().then(route); })
  .catch((error) => (main.innerHTML = `<p>${esc(error.message)}</p>`));
