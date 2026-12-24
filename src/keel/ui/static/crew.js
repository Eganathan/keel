"use strict";
// The Crew page: give an agent a job, watch it work, answer it and approve its documents. Every start of an agent
// is a click here. What the owner is typing is never redrawn under them.

let crewTimer = null;
const CREW_STATUS = { approval: ["Approve", "warn"], waiting: ["Question", "warn"], running: ["Working", "info"], limited: ["Waiting for the limit", "warn"], queued: ["Waiting to start", ""], broke: ["Failed", "bad"], held: ["Cannot start", "bad"], done: ["Check it", "ok"], closed: ["Closed", ""] };
// "live" pulses: only for work that is really going on
const crewPill = (status) => {
  const [text, tone] = CREW_STATUS[status] || [status || "", ""];
  return UI.pill(text, status === "running" ? `${tone} live` : tone);
};
// the roles of a job, in the colours they have on its page. A finished job shows everyone who worked on it;
// one still going shows its plan, the current one ringed and the rest faded
const stepChips = (t) => {
  const over = ["done", "closed"].includes(t.status) && (t.team || []).length;
  const before = over ? [] : (t.team || []).filter((s) => !t.steps.includes(s)); // earlier rounds of a follow-up
  const chips = [...before, ...(over ? t.team : t.steps)];
  return `<span class="job-team">${chips.map((s, i) => {
    const id = Object.keys(WHO).find((key) => WHO[key] === s) || "other";
    const step = i - before.length;
    const at = over || step < 0 || ["done", "closed"].includes(t.status) || step < t.step ? "" : step === t.step ? (t.status === "running" ? "now live" : "now") : "later";
    return `<span class="crew-chip role-${id} ${at}"><b>${esc(s)}</b></span>`;
  }).join("")}</span>`;
};
const later = (box, fn, ms) => { clearTimeout(crewTimer); crewTimer = setTimeout(() => box.isConnected && fn().catch((e) => toast(e.message, true)), ms); };
const sendOnEnter = (area, button) => (area.onkeydown = (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); button.click(); } });
const told = (result, ok) => toast(result.started ? ok : `${ok}, not started yet: ${result.why}`, !result.started);

const FLOW_BUTTONS = [
  ["auto", "Auto", "The project manager writes a brief, sizes the job and picks the team"],
  ["research", "Question", "One researcher reads and searches, and answers. Nothing changes"],
  ["write", "Write", "A writer drafts it in the project; you correct it. Nothing is published"],
  ["quick", "Fix", "A small change: worker, then QA"],
  ["full", "Plan", "The planner's design waits for your yes, then worker and QA"],
  ["ui", "Design", "Plan first, for something you will look at"],
];

// Start crew on a backlog item: name it at the end of whatever is being written, once
function draftNaming(code) {
  const draft = sessionStorage.getItem("keel-crew-draft") || "";
  if (new RegExp(`(^|\\s)@backlog:${code}(?![\\w-])`, "i").test(draft)) return;
  sessionStorage.setItem("keel-crew-draft", `${draft}${draft && !/\s$/.test(draft) ? " " : ""}@backlog:${code} `);
}

async function pageCrew(task, code) {
  clearTimeout(crewTimer);
  if (task === "~roles") return pageRoles();
  const from = task === "~backlog" && /^[a-z0-9-]+$/.test(code || "") ? code : "";
  if (from) {
    draftNaming(from);
    history.replaceState(null, "", L("crew")); // a reload does not add it again
  } else if (task && task !== "~backlog") return pageTask(task);
  const data = await api("/api/crew");
  const itsProject = (data.backlog.find((i) => i.name === from) || {}).project;
  const ready = data.projects.filter((p) => p.ready);
  const last = localStorage.getItem("keel-crew-project");
  const flow = localStorage.getItem("keel-crew-flow") || "auto";
  const chosen = data.projects.some((p) => p.id === itsProject) ? itsProject : scope || last || (ready[0] || {}).id;
  const options = data.projects.map((p) => `<option value="${esc(p.id)}" ${p.id === chosen ? "selected" : ""}>${esc(p.id)}${p.ready ? "" : " (no guard yet)"}</option>`).join("");
  main.innerHTML = UI.header({ title: "Crew", lead: `Agents work here on your computer. They commit, they never push.${data.budget >= 0 ? ` Budget $${data.budget} between your replies.` : " No budget is set."}`, actionsHtml: UI.button("Roles", { href: `${L("crew")}/~roles` }) })
    + (scope ? `<p class="muted">Jobs of ${esc(scope)} only. <a href="#/crew">All projects</a></p>` : "")
    + (data.projects.length ? UI.card({ class: "composer", html:
        `<div class="row"><select id="crew-project" aria-label="Project">${options}</select>
          <span class="seg" role="group" aria-label="How to work">${FLOW_BUTTONS.map(([id, label, what]) => `<button type="button" data-flow="${id}" title="${esc(what)}">${label}</button>`).join("")}</span>
          <span class="spacer"></span>${UI.button("Stop everything", { kind: "danger-outline", id: "crew-halt", title: "Stop this project's agent and hold its queued jobs" })}${UI.button("Guard this project", { id: "crew-guard", title: "Git hooks that stop an agent pushing, branching or adding AI attribution" })}</div>
        <textarea id="crew-prompt" placeholder="What should be done?  @ for a project, skill, spec or backlog item, ⌘ Enter sends" aria-label="The job"></textarea>
        <div class="row"><span class="spacer"></span>${UI.field({ id: "crew-coach", label: "Coach", type: "checkbox", value: sessionStorage.getItem("keel-crew-coach") !== "off", title: "Review what you wrote before it goes to the crew. Untick for easy jobs" })}${UI.button("Send", { icon: "send", iconOnly: true, id: "crew-send", title: "Send (⌘ Enter)" })}</div>` }) : UI.empty("Track a project that is a git repository first."))
    + `<div id="crew-review"></div><div id="crew-list"></div>`;
  stopVoice();
  if (data.projects.length) wireComposer(data, flow);
  const area = document.getElementById("crew-prompt");
  if (from && area) { area.focus(); area.setSelectionRange(area.value.length, area.value.length); }
  drawTasks(data.tasks);
}

// typing @ offers projects, your library and backlog items (@spec: narrows to one kind; after @backlog: a word of
// the title finds an item too); what you pick stays in what you wrote
function mention(area, options, pick = () => {}) {
  area.insertAdjacentHTML("afterend", `<div class="mentions" role="listbox" aria-label="Projects, library and backlog" hidden></div>`);
  const menu = area.nextElementSibling;
  let found = [], at = 0;
  const typed = () => /(^|\s)@([\w.:-]*)$/.exec(area.value.slice(0, area.selectionStart));
  const close = () => { menu.hidden = true; found = []; };
  const take = (option) => {
    const match = typed();
    if (!match) return close();
    const start = area.selectionStart - match[2].length - 1;
    const tag = `@${option.kind}:${option.name} `;
    area.value = `${area.value.slice(0, start)}${tag}${area.value.slice(area.selectionStart)}`;
    area.selectionStart = area.selectionEnd = start + tag.length;
    close();
    pick(option);
    area.focus();
    area.dispatchEvent(new Event("input"));
  };
  const show = () => {
    menu.innerHTML = found.map((o, i) => `<button type="button" role="option" aria-selected="${i === at}" data-at="${i}"><span class="muted">@${o.kind}:</span>${esc(o.name)}${o.title ? ` <span class="muted">${esc(o.title)}</span>` : ""}</button>`).join("");
    menu.hidden = !found.length;
    for (const button of menu.children) button.onmousedown = (e) => { e.preventDefault(); take(found[Number(button.dataset.at)]); };
  };
  area.addEventListener("input", () => {
    const match = typed();
    const want = match ? match[2].toLowerCase() : "";
    const word = want.startsWith("backlog:") ? want.slice("backlog:".length) : "";
    const fits = (o) => `${o.kind}:${o.name}`.toLowerCase().includes(want) || (word && o.kind === "backlog" && o.title.toLowerCase().includes(word));
    found = match ? options.filter(fits).slice(0, 10) : [];
    at = 0;
    show();
  });
  area.addEventListener("keydown", (e) => {
    if (menu.hidden || e.metaKey || e.ctrlKey) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") at = (at + (e.key === "ArrowDown" ? 1 : found.length - 1)) % found.length;
    else if (e.key === "Enter" || e.key === "Tab") return void (e.preventDefault(), take(found[at]));
    else if (e.key === "Escape") return close();
    else return;
    e.preventDefault();
    show();
  });
  area.addEventListener("blur", close);
}

const LIBRARY_KINDS = ["skill", "spec", "resource"];

// your library of skills, specs and resources: kept from an address or written here, named with @ when you ask
async function pageLibrary() {
  const { skills } = await api("/api/crew/skills");
  const kinds = (chosen) => LIBRARY_KINDS.map((k) => `<option ${k === chosen ? "selected" : ""}>${k}</option>`).join("");
  const card = (skill) => UI.card({ class: "crew-doc", html: `<div class="row"><strong>@${esc(skill.kind)}:${esc(skill.name)}</strong> <span class="muted">${skill.url ? esc(skill.url) : "written here"}${skill.roles.length ? ` · every job: ${esc(skill.roles.join(", "))}` : ""}</span><span class="spacer"></span>${skill.url ? UI.button("Check for updates", { "data-check": skill.name }) : ""}${UI.button("Remove", { kind: "danger-outline", icon: "trash", iconOnly: true, "data-forget": skill.name })}</div>
    <details><summary>Edit</summary><div class="row"><input type="text" id="skill-rename-${esc(skill.name)}" value="${esc(skill.name)}" aria-label="Name of ${esc(skill.name)}"><select id="skill-kind-${esc(skill.name)}" class="library-kind" aria-label="What ${esc(skill.name)} is">${kinds(skill.kind)}</select></div>
    <textarea id="skill-text-${esc(skill.name)}" rows="12" aria-label="Text of ${esc(skill.name)}">${esc(skill.text)}</textarea>
    <div class="row"><span class="spacer"></span>${UI.button("Save", { "data-save": skill.name })}</div></details><div id="changes-${esc(skill.name)}"></div>` });
  main.innerHTML = sectionTabs("library") + UI.header({ title: "Library", lead: "Skills say how to work, specs what the work must meet, resources what to read. Name one with @ when you ask, and everyone on that job gets it. To give a role a skill on every job, use the Roles page." })
    + UI.card({ class: "composer", html: `<div class="row"><label class="muted" for="skill-kind">Add a</label><select id="skill-kind" class="library-kind">${kinds("skill")}</select></div>
      <div class="row"><input type="text" id="skill-url" placeholder="Add from an address: https://…/skills/name/skill.md" aria-label="Skill address">${UI.button("Add", { "data-add": true })}</div>
      <div class="row"><input type="text" id="skill-name" placeholder="Or write one. Its name, such as project-update" aria-label="Name of a new skill"></div>
      <textarea id="skill-body" rows="4" placeholder="What to do, in plain words" aria-label="What the new skill says"></textarea>
      <div class="row"><span class="spacer"></span>${UI.button("Save new", { "data-new": true })}</div>` })
    + (skills.length ? skills.map(card).join("") : UI.empty("Nothing kept yet."));
  const keep = (body) => api("/api/crew/library", body);
  const value = (id) => document.getElementById(id).value;
  const done = async (body, words) => { await keep(body); toast(words); await pageLibrary(); };
  on(main, "[data-add]", guard(() => value("skill-url").trim() && done({ act: "add", url: value("skill-url").trim(), kind: value("skill-kind") }, "Added")));
  on(main, "[data-new]", guard(() => done({ act: "save", name: value("skill-name").trim(), text: value("skill-body"), kind: value("skill-kind") }, "Saved")));
  on(main, "[data-save]", guard((b) => {
    const name = b.dataset.save;
    return done({ act: "edit", name, to: value(`skill-rename-${name}`).trim(), kind: value(`skill-kind-${name}`), text: value(`skill-text-${name}`) }, "Saved");
  }));
  on(main, "[data-forget]", guard(async (b) => {
    const yes = await confirmDialog({ title: `Remove @${b.dataset.forget}?`, bodyHtml: "Its saved text is deleted. Jobs already done keep what they were told.", confirm: "Remove" });
    if (yes) await done({ act: "remove", name: b.dataset.forget }, "Removed");
  }));
  on(main, "[data-check]", guard(async (b) => {
    const name = b.dataset.check;
    const { diff } = await keep({ act: "check", name });
    if (!diff) return toast("Your copy is current");
    const box = document.getElementById(`changes-${name}`);
    box.innerHTML = `<details open><summary>The published one has changed</summary><pre>${esc(diff)}</pre>${UI.button("Accept", { "data-accept": name })}</details>`;
    on(box, "[data-accept]", guard(() => done({ act: "accept", name }, "Updated")));
  }));
}

function wireComposer(data, flow) {
  const project = document.getElementById("crew-project"), area = document.getElementById("crew-prompt");
  const send = document.getElementById("crew-send"), protect = document.getElementById("crew-guard");
  area.value = sessionStorage.getItem("keel-crew-draft") || "";
  const weigh = () => {
    send.disabled = !area.value.trim();
    send.classList.toggle("primary", !send.disabled);
  };
  const coach = document.getElementById("crew-coach");
  // a review is of one prompt for one project: change either and it is gone
  const stale = () => (document.getElementById("crew-review").innerHTML = "");
  coach.onchange = () => { sessionStorage.setItem("keel-crew-coach", coach.checked ? "on" : "off"); stale(); };
  area.oninput = () => {
    sessionStorage.setItem("keel-crew-draft", area.value);
    stale();
    weigh();
  };
  weigh();
  voiceButton(area, send);
  const names = data.projects.map((p) => p.id);
  mention(area, [...names.map((name) => ({ name, kind: "project" })), ...(data.skills || []), ...data.backlog], (picked) => {
    const theirs = picked.kind === "project" ? picked.name : picked.kind === "backlog" ? picked.project : "";
    if (!names.includes(theirs)) return;
    project.value = theirs;
    project.onchange();
  });
  const showGuard = () => (protect.hidden = (data.projects.find((p) => p.id === project.value) || {}).ready !== false);
  project.onchange = () => {
    stale();
    showGuard();
    showHalt(data.tasks);
  };
  showGuard();
  const mark = () => main.querySelectorAll("[data-flow]").forEach((b) => b.classList.toggle("on", b.dataset.flow === flow));
  on(main, "[data-flow]", (b) => { flow = b.dataset.flow; localStorage.setItem("keel-crew-flow", flow); mark(); stale(); });
  mark();
  const halt = document.getElementById("crew-halt");
  halt.onclick = guard(async () => {
    const yes = await confirmDialog({ title: `Stop everything in ${project.value}?`, bodyHtml: "Its agent is stopped and every queued job there waits for you. Nothing is deleted.", confirm: "Stop everything" });
    if (!yes) return;
    const { held } = await api("/api/crew/halt", { project: project.value });
    toast(held ? `Stopped ${held} job(s)` : "Nothing was running or queued there");
    await pageCrew();
  });
  protect.onclick = guard(async () => { await api("/api/crew/guard", { project: project.value }); toast("Guard installed"); await pageCrew(); });
  send.onclick = guard(async () => {
    const tagged = /^\s*@(?:project:)?([\w.-]+)\s+/.exec(area.value); // a leading tag says the project, not part of the job
    if (tagged && names.includes(tagged[1])) {
      project.value = tagged[1];
      area.value = area.value.slice(tagged[0].length);
    }
    if (!area.value.trim()) return;
    send.disabled = true;
    try {
      const job = { project: project.value, prompt: area.value, flow };
      if (!coach.checked) return await startJob({ ...job, review: "off" });
      const box = document.getElementById("crew-review");
      box.innerHTML = UI.card({ html: `<p class="muted" role="status">Reading your prompt…</p>` });
      const seen = await api("/api/crew/review", job).catch((e) => { box.innerHTML = ""; throw e; });
      // what was typed while it looked is not what it looked at
      if (box.isConnected && area.value === job.prompt && project.value === job.project) drawReview(box, job, seen);
      else if (box.isConnected) box.innerHTML = "";
    } finally { weigh(); }
  });
  sendOnEnter(area, send);
}

// the one way a job starts from this form, reviewed or not
async function startJob(job) {
  let result = await api("/api/crew/new", job);
  if (result.confirm) { // a finished item: nothing was written, and what is typed stays unless you say yes
    const yes = await confirmDialog({ title: "Reopen it and start?", bodyHtml: esc(result.confirm), confirm: "Reopen and start", kind: "primary" });
    if (!yes) return;
    result = await api("/api/crew/new", { ...job, reopen: true });
  }
  localStorage.setItem("keel-crew-project", job.project);
  sessionStorage.removeItem("keel-crew-draft");
  told(result, "Sent");
  location.hash = `#/crew/${result.id}`;
}

const GIVEN = { said: ["you said it", "ok"], filled: ["Keel filled it", ""], missing: ["missing", "warn"] };

// what the coach saw: what is missing, its rewrite for you to edit, and why it changed what it did
function drawReview(box, job, seen) {
  const pills = seen.items.map((i) => UI.pill(`${i.title}: ${GIVEN[i.state][0]}`, GIVEN[i.state][1])).join(" ");
  const unknown = seen.items.flatMap((i) => i.unknown || []);
  const { last, before } = seen.trend || {};
  box.innerHTML = UI.card({ class: "composer", html: `<strong>Review before it goes to the crew</strong>
    ${seen.error ? `<p class="bad-text">${esc(seen.error)} Your own words are below, and you can still send them.</p>` : ""}
    <div class="row">${pills}</div>
    ${unknown.length ? `<p class="bad-text">Not in the project: ${unknown.map(esc).join(", ")}</p>` : ""}
    <textarea id="crew-rewrite" rows="10" aria-label="The prompt to send"></textarea>
    ${seen.reasons.length ? `<ul>${seen.reasons.map((r) => `<li>${esc(r)}</li>`).join("")}</ul>` : ""}
    ${last == null ? "" : `<p class="muted">Missing items per prompt: ${last} over your last 10${before == null ? "" : `, ${before} over the 10 before`}.</p>`}
    <div class="row"><span class="muted">A line left at ? is not sent.</span><span class="spacer"></span>${UI.button("Cancel", { id: "review-close" })}${UI.button("Send to the crew", { kind: "primary", icon: "send", id: "review-send", title: "Send (⌘ Enter)" })}</div>` });
  const rewrite = document.getElementById("crew-rewrite"), go = document.getElementById("review-send");
  rewrite.value = seen.rewrite;
  document.getElementById("review-close").onclick = () => (box.innerHTML = "");
  go.onclick = guard(async () => {
    if (!rewrite.value.trim()) return;
    go.disabled = true;
    try { await startJob({ ...job, prompt: rewrite.value, review: seen.id }); } finally { go.disabled = false; }
  });
  sendOnEnter(rewrite, go);
  rewrite.focus();
}

// offered only while the chosen project has something running or waiting to start
function showHalt(all) {
  const halt = document.getElementById("crew-halt"), project = document.getElementById("crew-project");
  if (!halt || !project) return;
  halt.hidden = !all.some((t) => t.project === project.value && ["running", "queued", "held", "limited", "broke"].includes(t.status));
}

const after = (t) => `starts by itself after “${t.behind.length > 60 ? `${t.behind.slice(0, 60)}…` : t.behind}”`;

function drawTasks(all) {
  // the list is drawn again every few seconds: the pulse carries on where it was
  document.documentElement.style.setProperty("--beat", `-${Date.now() % 1600}ms`);
  showHalt(all);
  const tasks = all.filter((t) => !scope || t.project === scope); // inside a project: only its conversations
  const box = document.getElementById("crew-list");
  if (!box) return;
  const groups = [["Working now", ["running"]], ["Needs you", ["broke", "approval", "waiting"]], ["Waiting to start", ["limited", "queued", "held"]], ["Done, for you to check", ["done"]], ["Earlier", ["closed"]]];
  const many = (...statuses) => tasks.filter((t) => statuses.includes(t.status)).length;
  // two lines: what it is; then which project, when, how long and what it cost, and who worked on it
  const row = (t) => {
    const facts = [esc(t.project), t.at ? day(t.at) : "", t.seconds ? took(t.seconds) : "", t.cost ? `$${t.cost.toFixed(2)}` : "", t.rating ? `rated ${t.rating}/5` : ""].filter(Boolean).join(" · ");
    return `<a class="task" href="#/crew/${esc(t.id)}">${crewPill(t.broke ? "broke" : t.status)}<span class="what"><span class="t" title="${esc(t.why || t.question || t.title)}">${esc(t.title)}</span><span class="muted">${facts}${t.behind ? ` · ${esc(after(t))}` : ""}${t.broke ? ` · ${esc(t.broke)}` : ""}</span></span>${stepChips(t)}</a>`;
  };
  // a job at work is a card of its own: who, for how long, and the last thing it did
  const card = (t) => {
    const facts = [esc(t.project), t.seconds ? took(t.seconds) : "", t.cost ? `$${t.cost.toFixed(2)}` : ""].filter(Boolean).join(" · ");
    const last = t.checking ? t.checking : t.latest ? `${took(Math.max(0, (Date.now() - Date.parse(t.latest.at)) / 1000))} ago: ${short(t.latest.text).replace(/\s+/g, " ").slice(0, 110)}` : "";
    return `<a class="task now-working" href="#/crew/${esc(t.id)}">${crewPill(t.status)}<span class="what"><span class="t" title="${esc(t.title)}">${esc(t.title)}</span><span class="doing">${doing(t)}</span><span class="muted last">${esc(last)}</span><span class="muted">${facts}</span></span>${stepChips(t)}</a>`;
  };
  const doing = (t) => {
    if (t.status !== "running" || !t.since) return "";
    if (t.checking) return `checking the work for ${took(Date.now() / 1000 - t.checking_since)}`;
    return `${esc(t.role)} · ${took(Date.now() / 1000 - t.since)}`;
  };
  const line = tasks.length ? `<p class="muted">${many("running")} working · ${many("broke", "approval", "waiting")} need you · ${many("done")} to check</p>` : "";
  box.innerHTML = line + (groups.map(([title, statuses]) => {
    const rows = tasks.filter((t) => statuses.includes(t.status));
    return rows.length ? UI.section(`${title} (${rows.length})`) + `<div class="tasks">${rows.map(statuses[0] === "running" ? card : row).join("")}</div>` : "";
  }).join("") || UI.empty("No jobs yet. Type one above."));
  crewCounts().catch(() => {});
  // while something can move by itself, look again
  if (tasks.some((t) => t.status === "running" || t.status === "queued")) later(box, async () => drawTasks((await api("/api/crew")).tasks), 3000);
}

const WHO = { planner: "Planner", manager: "Project manager", researcher: "Researcher", writer: "Writer", worker: "Worker", qa: "QA", designer: "Designer", closer: "Hand-over" };
const TEAM_KINDS = [["research", "Question (researcher)"], ["write", "Article or document (writer)"], ["fix", "Small fix (worker, QA)"], ["feature", "Feature (planner, worker, QA)"], ["ui", "Interface (planner, worker, QA, and the designer if in the team)"]];

function message(row) {
  if (row.who === "you") return `<div class="msg you">${esc(row.text)}</div>`;
  if (row.who === "tool") return `<div class="msg tool" title="${esc(row.text)}">⏺ ${esc(row.text)}</div>`;
  const said = row.html ? `<div class="md">${row.html}</div>` : esc(row.text); // the server draws the Markdown
  if (row.who === "keel") return `<div class="msg keel">${said}</div>`;
  return `<div class="msg agent"><span class="who">${esc(WHO[row.who] || row.who)}</span>${said}</div>`;
}

const took = (seconds) => (seconds < 90 ? `${Math.round(seconds)} s` : `${Math.round(seconds / 60)} min`);
const sum = (rows, key) => rows.reduce((total, row) => total + (row[key] || 0), 0);

const short = (text) => text.replace(/\/(?:Users|home|private)\/[^\s'"]*\/(?=[^\/\s'"]+)/g, "");

const ENDS = { done: "Done, for you to check", closed: "Closed", waiting: "Waiting for you", approval: "Waiting for your yes", queued: "Waiting to start", held: "Waiting to start", limited: "Waiting for Claude's limit" };

// the job as one line from start to end: a row for what you wrote and for each role's turn, opened to see more
function timeline(box) {
  let turn = null, last = null; // the turn being filled, and the last thing that happened
  let count = 0;
  const took_part = new Map(); // role title -> the turns it has taken and the models it ran on
  let asked = 0, sent = 0; // what the owner wrote after the request, and work sent back
  let worked = 0, done = 0, first = "", latest = ""; // seconds in turns, turns finished, the job's first and last moment
  let spent_on = []; // the turns that were measured
  // every row is laid out alike: how long it took left of the line, who and what right of it. Times and money
  // are a hover away: nobody acts on the minute a reply came
  const head = (who, took = "", about = "") => `<div class="tl-head" title="${esc(about)}">${who}</div><div class="tl-when" title="${esc(about)}">${esc(took)}</div>`;
  const moment = (at) => (at ? `${day(at)}, ${clock(at)}` : "");
  box.innerHTML = `<div class="tl tl-start">${head("<strong>Start</strong>")}</div><div class="tl-tail"></div>`;
  const tail = box.querySelector(".tl-tail");
  const add = (html) => { tail.insertAdjacentHTML("beforebegin", html); return tail.previousElementSibling; };
  const clock = (at) => String(at || "").slice(11, 16);
  const tag = (title) => `<span class="tag">${esc(title)}</span>`;
  const roleOf = (title) => `role-${Object.keys(WHO).find((id) => WHO[id] === title) || "other"}`;
  const start = (row, title, model) => {
    const el = add(`<div class="tl tl-turn now ${roleOf(title)}" id="turn-${++count}">
      ${head(`<button type="button" class="tag" title="Open or close the full reply">${esc(title)}</button>`, "", `Started ${moment(row.at)}`)}
      <div class="turn-out" title="Show all of it, or two lines"></div><div class="checks"></div>
      <div class="tl-foot"><details class="turn-more turn-steps" hidden><summary></summary><div></div></details>
      <details class="turn-more turn-said" hidden><summary>${UI.icon("reply")} reply</summary><div></div></details></div></div>`);
    const member = took_part.get(title) || { turns: 0, models: new Set() };
    member.turns += 1;
    if (model) member.models.add(model);
    took_part.set(title, member);
    el.querySelector("button.tag").onclick = () => {
      const said = el.querySelector(".turn-said");
      said.open = !said.open;
    };
    el.querySelector(".turn-out").onclick = (e) => e.currentTarget.classList.toggle("all");
    el.dataset.from = Date.parse(row.at) / 1000;
    el.dataset.who = title;
    turn = { el, title, at: row.at, steps: 0 };
  };
  const step = (html) => {
    const more = turn.el.querySelector(".turn-steps");
    more.hidden = false;
    more.querySelector("div").insertAdjacentHTML("beforeend", html);
    more.querySelector("summary").innerHTML = `${UI.icon("steps")} ${turn.steps} steps`;
  };
  const now = (text) => (turn.el.querySelector(".turn-out").textContent = short(text).replace(/\s+/g, " ").slice(0, 120));
  const finish = (row, turns) => {
    const text = row.text.startsWith(`${turn.title}: `) ? row.text.slice(turn.title.length + 2) : row.text;
    const spent = turns.find((t) => WHO[t.role] === turn.title && Math.abs(Date.parse(t.at) - Date.parse(row.at)) < 20000);
    const seconds = Math.max(0, (Date.parse(row.at) - Date.parse(turn.at)) / 1000);
    worked += seconds;
    done += 1;
    const out = turn.el.querySelector(".turn-out"); // the tag names the role and the buttons ask for the yes
    const back = text.startsWith("sent back to the worker: ");
    const lead = /^<p>(?:[^<:]{2,20}: )?(?:sent back to the worker: )?(?:[\w-]+\.md is ready for your approval: )?/;
    if (row.html) out.innerHTML = row.html.replace(lead, "<p>");
    else out.textContent = text;
    out.classList.add("md");
    const about = `${clock(turn.at)} → ${clock(row.at)}, ${day(row.at)}${spent ? ` · $${spent.cost.toFixed(2)}` : ""}`;
    turn.el.querySelector(".tl-when").textContent = took(seconds);
    for (const el of turn.el.querySelectorAll(".tl-when, .tl-head")) el.title = about;
    turn.el.classList.remove("now", "live");
    turn.el.dataset.to = Date.parse(row.at) / 1000;
    if (back) {
      sent += 1;
      turn.el.querySelector(".checks").insertAdjacentHTML("beforeend", `<span class="warned">${UI.icon("back")} sent back to the worker</span>`);
    }
    turn = null;
  };
  return {
    add(rows, turns, upcoming, status) {
      spent_on = turns;
      for (const row of rows) {
        first = first || row.at;
        latest = row.at;
        const began = row.who === "keel" && /^(.+?) started(?: on (\S+))?$/.exec(row.text);
        if (began) start(row, began[1], began[2]);
        else if (row.who === "you") {
          const did = action(row.text); // a button you pressed is one line; what you wrote is a message
          if (!did) asked += 1;
          add(did
            ? `<div class="tl tl-you tl-did" id="turn-${++count}"><span class="mark">${UI.icon(did.icon)}</span>${head(`<span class="muted">${esc(did.text)}</span>`, "", moment(row.at))}</div>`
            : `<div class="tl tl-you" id="turn-${++count}">${head(tag("You"), "", moment(row.at))}${message(row)}</div>`);
          turn = null;
        } else if (!turn) add(`<div class="tl tl-note">${message(row)}</div>`);
        else if (row.who === "tool") {
          turn.steps += 1;
          last = row;
          step(message({ ...row, text: short(row.text) }));
          now(row.text);
        } else if (row.who === "keel") finish(row, turns);
        else {
          const said = turn.el.querySelector(".turn-said"); // the latest is the reply; earlier ones join the steps
          if (!said.hidden) step(said.querySelector("div").innerHTML);
          said.querySelector("div").innerHTML = message(row);
          said.hidden = false;
          last = row;
          now(row.text);
        }
      }
      const next = upcoming.map((title) => `<div class="tl tl-next"><strong>${esc(title)}</strong> <span class="muted">next</span></div>`).join("");
      tail.innerHTML = `${next}<div class="tl tl-finish ${status === "running" ? "tl-next" : ""}">${head(`<strong>End</strong> <span class="muted">${esc(ENDS[status] || "")}</span>`, "", status === "running" ? "" : moment(latest))}</div>`;
      box.querySelector(".tl-start .tl-head").title = moment(first);
      // a turn with no reply is at work only while the job is, and then only the latest one
      const open = [...box.querySelectorAll(".tl-turn.now")];
      const current = status === "running" ? open[open.length - 1] : null;
      for (const el of open) {
        el.classList.toggle("live", el === current);
        el.querySelector(".tl-when").textContent = el === current ? "" : "no reply";
      }
    },
    last: () => last,
    // said once, here: what the job has cost in money, time and tokens, then a chip for each role. The rest is a
    // hover away
    roles(project, cost) {
      const count = (list) => list.reduce((sum, t) => sum + (t.tokens_in || 0) + (t.tokens_out || 0), 0);
      // older turns were not measured, and a figure that leaves some out must say so
      const tokens = (list, of) => (count(list) ? `${many(count(list))}${list.length < of ? "+" : ""} tokens` : "");
      const measured = (list, of) => (list.length < of ? `tokens measured in ${list.length} of ${of} turns` : "tokens in all turns");
      const all = first ? Math.max(0, (Date.parse(latest) - Date.parse(first)) / 1000) : 0;
      const about = [
        first ? `${moment(first)} → ${moment(latest)}: ${took(all)}, of which ${took(worked)} was work` : "",
        measured(spent_on, done),
        asked > 1 ? `${asked} requests` : "",
        sent ? `sent back ${sent}×` : "",
      ].filter(Boolean).join(" · ");
      const facts = [esc(project), cost ? `$${cost.toFixed(2)}` : "", worked ? took(worked) : "", tokens(spent_on, done)].filter(Boolean).join(" · ");
      const team = [...took_part].map(([title, m]) => {
        const turns = spent_on.filter((t) => WHO[t.role] === title);
        const hover = [tokens(turns, m.turns), measured(turns, m.turns)].filter(Boolean).join(" · ");
        const models = [...m.models].map(esc).join(", ");
        return `<span class="crew-chip ${roleOf(title)}" title="${hover}"><b>${esc(title)}${m.turns > 1 ? ` ×${m.turns}` : ""}</b>${models ? ` · ${models}` : ""}</span>`;
      });
      return `<div class="job-facts" title="${esc(about)}">${facts}</div><div class="job-team">${team.join("")}</div>`;
    },
    // each turn's checks go on its row, and each document on the row of the turn that wrote it; returns the rest
    extras(records, documents) {
      const rows = [...box.querySelectorAll(".tl-turn[data-to]")];
      const of = (title) => rows.filter((el) => el.dataset.who === title);
      const known = new Set(); // the file list is the job's so far: a new dependency is news only once
      for (const title of new Set(records.map((r) => r.who))) {
        const mine = records.filter((r) => r.who === title), els = of(title);
        els.forEach((el, i) => {
          const checks = mine[mine.length - els.length + i]?.checks; // matched from the newest back
          if (!checks?.length || el.dataset.checked) return;
          el.dataset.checked = "1";
          const wrong = checks.filter((c) => c.ok === false).map((c) => c.text.replace(/^dependency files changed, look at them/, "dependencies changed").replace(/^no screenshot .*/, "no screenshot"));
          const passed = checks.filter((c) => c.ok).map((c) => c.text.replace(/^screenshots:.*/, "screenshots taken"));
          if (wrong.length) el.querySelector(".checks").insertAdjacentHTML("beforeend", wrong.map((text) => `<span class="del${text.startsWith("dependencies") ? " dep" : ""}">${UI.icon("x")} ${esc(text)}</span>`).join(""));
          else if (passed.length) el.querySelector(".tl-head > .tag").insertAdjacentHTML("afterend", `<span class="add" title="Passed: ${esc(passed.join(", "))}">${UI.icon("check")}</span>`);
        });
      }
      for (const flag of box.querySelectorAll(".tl-turn .checks > .dep")) {
        flag.hidden = known.has(flag.textContent);
        known.add(flag.textContent);
      }
      return documents.filter((d) => {
        const el = d.name === "brief.md" ? of(d.role)[0] : of(d.role).pop();
        if (!el) return true;
        const said = el.querySelector(".turn-said");
        if (said.doc !== d.html) {
          said.doc = d.html;
          said.hidden = false;
          said.querySelector("summary").innerHTML = `${UI.icon("reply")} ${esc(d.name)}`;
          said.querySelector("div").innerHTML = `<div class="md">${d.html}</div>`;
          said.open = el === rows[rows.length - 1]; // what you are being asked about is open
        }
        return false;
      });
    },
    // what belongs to the job as a whole hangs off its end
    atEnd(html) {
      const end = box.querySelector(".tl-finish");
      if (end.dataset.extra !== html) end.querySelector(".tl-extra")?.remove();
      if (html && !end.querySelector(".tl-extra")) end.insertAdjacentHTML("beforeend", `<div class="tl-extra">${html}</div>`);
      end.dataset.extra = html;
    },
    // each picture goes to the turn that was running when it was written; the rest are returned
    shots(all) {
      const left = new Set(all);
      for (const el of box.querySelectorAll(".tl-turn")) {
        const from = Number(el.dataset.from) - 1, to = el.dataset.to ? Number(el.dataset.to) + 2 : Infinity;
        const mine = all.filter((s) => left.has(s) && s.at / 1e9 >= from && s.at / 1e9 <= to);
        mine.forEach((s) => left.delete(s));
        const key = JSON.stringify(mine);
        if (!mine.length || el.dataset.shots === key) continue;
        el.dataset.shots = key;
        const open = el.querySelector(".turn-shots")?.open;
        el.querySelector(".turn-shots")?.remove();
        el.querySelector(".tl-foot").insertAdjacentHTML("beforeend", `<details class="turn-more turn-shots" ${open ? "open" : ""}><summary>${UI.icon("image")} ${mine.length} screenshot${mine.length > 1 ? "s" : ""}</summary>${grid(mine)}</details>`);
      }
      return [...left];
    },
  };
}

// how much changed, without opening the list: git's own last line, shortened
function changedInShort(stat) {
  const total = /(\d+) files? changed(?:, (\d+) insertions?\(\+\))?(?:, (\d+) deletions?\(-\))?/.exec(stat);
  if (!total) return "Files changed";
  const [, files, added = "0", removed = "0"] = total;
  return `${files} file${files === "1" ? "" : "s"} changed <span class="add">+${added}</span> <span class="del">−${removed}</span>`;
}

// a commit id is a button that copies it, on the result card and wherever an agent mentions one
const commitId = (hash) => `<button type="button" class="hash" title="Copy this commit id">${esc(hash)}</button>`;

document.addEventListener("click", guard(async (e) => {
  const id = e.target.closest("button.hash");
  if (!id) return;
  e.stopPropagation();
  await navigator.clipboard.writeText(id.textContent);
  toast(`Copied ${id.textContent}`);
}), true);

// only this job's own commits are turned into buttons in the agents' words, so no other word is taken for one
function markCommits(box, hashes) {
  const known = (word) => hashes.some((hash) => word.startsWith(hash) || hash.startsWith(word));
  const walker = document.createTreeWalker(box, NodeFilter.SHOW_TEXT);
  const found = [];
  while (walker.nextNode()) {
    const node = walker.currentNode;
    if (!node.parentElement.closest("button, a, textarea, select") && /\b[0-9a-f]{7,40}\b/.test(node.textContent)) found.push(node);
  }
  for (const node of found) {
    const parts = node.textContent.split(/\b([0-9a-f]{7,40})\b/);
    if (!parts.some((part, i) => i % 2 && known(part))) continue;
    const holder = document.createElement("span");
    holder.innerHTML = parts.map((part, i) => (i % 2 && known(part) ? commitId(part) : esc(part))).join("");
    node.replaceWith(...holder.childNodes);
  }
}

// the rows Keel writes in your name when you press a button, and how each reads on the line
function action(text) {
  const shipped = /^Shipped (\d+) commit/.exec(text);
  if (shipped) return { icon: "ship", text: `You shipped ${shipped[1]} commit${shipped[1] === "1" ? "" : "s"}` };
  if (text === "Approved.") return { icon: "check", text: "You approved" };
  if (text === "Approved another round.") return { icon: "back", text: "You asked for another round" };
  if (text === "Go on with it as it is.") return { icon: "play", text: "You let it go on as it is" };
  return null;
}

const grid = (list) => `<div class="shots">${list.map((s) => `<figure data-shot="${esc(s.name)}" data-at="${esc(s.at)}" tabindex="0" role="button" title="${esc(s.name)}: open full screen"><figcaption class="muted">${esc(s.name)}</figcaption></figure>`).join("")}</div>`;

// pictures are fetched when their fold is opened, not before
function watchShots(id) {
  for (const details of document.querySelectorAll("details")) {
    if (!details.querySelector(":scope > .shots")) continue;
    const load = () => details.open && showShots(id, details).catch((e) => toast(e.message, true));
    details.ontoggle = load;
    load();
  }
}

// the sidebar's badge: looked up again only while something is working
let countTimer = null;
async function crewCounts() {
  clearTimeout(countTimer);
  const badge = document.getElementById("crew-count");
  if (!badge) return;
  const n = await api("/api/crew/counts");
  const parts = [[n.working, "working"], [n.needs, "need you"], [n.check, "to check"]].filter(([count]) => count);
  badge.textContent = parts.length ? parts[0].join(" ") : "";
  badge.title = parts.map((part) => part.join(" ")).join(", ");
  badge.hidden = !parts.length;
  badge.classList.toggle("live", !!n.working);
  if (n.working) countTimer = setTimeout(() => crewCounts().catch(() => {}), 5000);
}

async function pageTask(id) {
  const data = await api(`/api/crew/task?id=${encodeURIComponent(id)}`);
  main.innerHTML = UI.back("#/crew", "Crew")
    + `<div class="job-top"><div id="task-head"></div><div id="task-roles"></div></div><div id="task-verify"></div><div id="task-log" class="timeline"></div><div id="task-docs"></div><div id="task-rate"></div><div id="task-actions" class="crew-actions"></div>`;
  let shown = 0, drawn = "", docs = "", marked = "", topped = "";
  const log = document.getElementById("task-log");
  const story = timeline(log);
  const draw = (data) => {
    const t = data.task;
    const atEnd = window.innerHeight + window.scrollY >= document.body.scrollHeight - 80;
    story.add(data.log, data.turns || [], data.upcoming || [], t.status);
    document.getElementById("task-roles").innerHTML = story.roles(t.project, t.cost);
    shown = data.total;
    const now = JSON.stringify([t.status, t.step, t.why, t.question, t.cost, t.behind, t.broke, data.preview, data.result]);
    const left = story.extras(data.records || [], data.documents);
    const text = left.map((d) => attachment(d.name, d.name, t.status === "approval", `<div class="fold-body">${d.html}</div>`)).join("");
    story.atEnd(data.changed ? `<details class="turn-more"><summary>${UI.icon("steps")} ${changedInShort(data.changed)}</summary><pre>${diffStat(data.changed)}</pre></details>` : "");
    const others = story.shots(data.shots);
    const pictures = others.length ? attachment("shots", `Other screenshots (${others.length})`, false, grid(others)) : "";
    const strayed = (data.outside || []).length ? UI.card({ tone: "warn", html: `<strong>Changed outside Files:</strong> ${data.outside.map(esc).join(", ")}<p class="muted">Tests and notes are often fine. Look before you ship.</p>` }) : "";
    const below = outcome(t, data) + strayed + text + pictures;
    const top = verifyCard(t, data);
    if (below !== docs || top !== topped || now !== drawn) {
      document.getElementById("task-verify").innerHTML = (topped = top);
      document.getElementById("task-docs").innerHTML = (docs = below);
      document.querySelectorAll("[data-fold] > summary").forEach((summary) => {
        summary.onclick = () => folds.set(summary.parentElement.dataset.fold, !summary.parentElement.open);
      });
      wireResult(t, data, refresh);
    }
    if (now !== drawn) { drawn = now; drawTaskState(t, data, refresh); crewCounts().catch(() => {}); }
    watchShots(t.id);
    markCommits(main, (data.result?.commits || []).map((c) => c.hash));
    const live = document.getElementById("task-live");
    if (live) {
      live.classList.toggle("live", t.status === "running");
      const waits = t.behind ? `This job ${after(t)}. Nothing to press.` : t.status === "broke" ? t.broke : ""; // a question says it itself
      live.textContent = t.status === "running" ? working(t, story.last()) : waits;
    }
    // redrawn only when the mark changes, so words being typed are not wiped
    const mark = JSON.stringify([["done", "closed", "waiting"].includes(t.status), data.rated]);
    if (mark !== marked) { marked = mark; drawRating(t, data.rated, refresh); }
    if (atEnd && data.log.length) window.scrollTo(0, document.body.scrollHeight);
  };
  const look = async () => {
    const fresh = await api(`/api/crew/task?id=${encodeURIComponent(id)}&since=${shown}`);
    draw(fresh);
    if (["running", "queued"].includes(fresh.task.status)) later(log, refresh, 1500);
  };
  // one look at a time: two at once would both ask for the same messages and show them twice
  let looking = Promise.resolve();
  const refresh = () => (looking = looking.catch(() => {}).then(look));
  draw(data);
  if (["running", "queued"].includes(data.task.status)) later(log, refresh, 1500);
}

// "is it doing anything?": who, for how long, and when it last did something
function working(t, last) {
  const since = (ms) => took(Math.max(0, (Date.now() - ms) / 1000));
  if (t.checking) return `Checking the work: ${t.checking} · ${since(t.checking_since * 1000)}`;
  const doing = last ? `: ${short(last.text).replace(/\s+/g, " ").slice(0, 80)}` : "";
  return [t.role, t.since ? since(t.since * 1000) : "", last && last.at ? `${since(Date.parse(last.at))} ago${doing}` : ""].filter(Boolean).join(" · ");
}

function drawRating(t, rated, refresh) {
  const box = document.getElementById("task-rate");
  // `rated` is missing from a server older than this page
  if (rated === undefined || !["done", "closed", "waiting"].includes(t.status)) return (box.innerHTML = "");
  let picked = rated ? rated.rating : 0;
  box.innerHTML = UI.card({ class: "crew-doc rate", html: `<strong>How did the crew do?</strong>
    <div class="row"><span class="seg" role="group" aria-label="Rating, 1 is poor and 5 is great">${[1, 2, 3, 4, 5].map((n) => `<button type="button" data-rate="${n}" class="${n === picked ? "on" : ""}" aria-pressed="${n === picked}">${n}</button>`).join("")}</span>
      <input type="text" id="rate-why" placeholder="What was good or bad? (optional)" aria-label="Feedback" value="${esc(rated ? rated.feedback : "")}">
      ${UI.button("Save rating", { id: "rate-save" })}</div>
    <p class="muted">${rated ? `Saved: ${rated.rating} of 5.` : "1 is poor, 5 is great."} Kept with the job; your words are also given to this project's next jobs.</p>` });
  box.querySelectorAll("[data-rate]").forEach((button) => {
    button.onclick = () => {
      picked = Number(button.dataset.rate);
      box.querySelectorAll("[data-rate]").forEach((b) => { b.classList.toggle("on", b === button); b.setAttribute("aria-pressed", String(b === button)); });
    };
  });
  document.getElementById("rate-save").onclick = guard(async () => {
    if (!picked) return toast("Pick a number from 1 to 5", true);
    await api("/api/crew/rate", { id: t.id, rating: picked, feedback: document.getElementById("rate-why").value });
    toast("Rating saved");
    await refresh();
  });
}

const day = (at) => new Date(at).toLocaleDateString(undefined, { day: "numeric", month: "short" });

const many = (n) => n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${Math.round(n / 1e3)}k` : String(n);

const diffStat = (text) => esc(text)
  .replace(/^(.*\|\s*\d+ )(\+*)(-*)$/gm, (_, head, plus, minus) => `${head}<span class="add">${plus}</span><span class="del">${minus}</span>`)
  .replace(/\d+ insertions?\(\+\)/, '<span class="add">$&</span>')
  .replace(/\d+ deletions?\(-\)/, '<span class="del">$&</span>');

// what the job left behind and what to do about it, in words
const finished = (t) => ["done", "closed"].includes(t.status);
const unpushed = (result) => (result ? result.commits.filter((c) => c.pushed === false).length : 0);

function outcome(t, data) {
  const result = data.result;
  if (!result || !["done", "waiting", "approval", "closed"].includes(t.status)) return "";
  // when they all share a state it is said once, in the title; otherwise on each
  const all = result.commits.length;
  const waiting = unpushed(result);
  const alike = all && (waiting === 0 || waiting === all) && result.commits.every((c) => c.pushed !== null);
  const pill = (pushed) => UI.pill(pushed ? "Pushed" : "Not pushed", pushed ? "ok" : "warn");
  const rows = result.commits.map((c) => `<li>${commitId(c.hash)} ${esc(c.subject)} ${alike || c.pushed === null ? "" : pill(c.pushed)}</li>`).join("");
  const did = result.commits.length ? `<ul>${rows}</ul>` : `<p class="muted">Nothing has been committed.</p>`;
  const dropped = t.state === "dropped";
  const next = dropped ? (unpushed(result) ? "Discarded, but its commits are still in the project and would go with the next push." : "Discarded.")
    : t.status === "done" ? `Try it, then ${unpushed(result) ? "Ship" : "Accept"}, or ask for more below.${unpushed(result) ? " Accept keeps it without pushing." : ""}`
    : t.status === "closed" ? (unpushed(result) ? "Not pushed yet: Ship when you are ready." : "")
    : "It is waiting for you: see below.";
  // with steps to verify, trying is up there with them
  const trying = !finished(t) || dropped || data.upcoming === undefined || data.verify ? "" : tryButtons(data);
  return UI.card({ class: "crew-doc", html: `<strong>Result: ${all > 1 ? `${all} commits` : "commit"} in ${esc(result.folder)}</strong> ${alike ? pill(!waiting) : ""}${did}${next ? `<p>${next}</p>` : ""}${trying}` });
}

function tryButtons(data) {
  return data.preview
    ? `<div class="row"><a href="${esc(data.preview)}" target="_blank" rel="noreferrer">Open the preview</a> ${UI.button("Stop preview", { id: "task-untry" })}</div>`
    : `<div class="row">${UI.button("Try it", { id: "task-try", title: "Serve this project on your computer" })}</div>`;
}

// the builder's own steps, there as soon as the build ends
function verifyCard(t, data) {
  if (!data.verify || t.state === "dropped") return "";
  const keep = data.keep ? `<div class="row"><span class="muted">Keel does not know how to serve this project.</span> ${UI.button("Use this command for Try it", { id: "task-keep" })}</div>` : "";
  return UI.card({ class: "crew-doc", html: `<strong>To verify</strong><div class="md fold-body">${data.verify}</div>${data.can_try ? tryButtons(data) : keep}` });
}

function wireResult(t, data, refresh) {
  const keep = document.getElementById("task-keep");
  if (keep) keep.onclick = guard(async () => {
    const yes = await confirmDialog({ title: "Keep this command for the project?", bodyHtml: `<p>An agent wrote it. Keel will run it on your computer each time you press Try it.</p><pre>${esc(data.keep)}</pre>`, confirm: "Keep it", kind: "primary" });
    if (!yes) return;
    await api("/api/crew/preview", { id: t.id, keep: data.keep });
    toast("Kept");
    await refresh();
  });
  for (const [buttonId, stop] of [["task-try", false], ["task-untry", true]]) {
    const button = document.getElementById(buttonId);
    if (button) button.onclick = guard(async () => {
      button.disabled = true;
      try {
        const said = await api("/api/crew/preview", { id: t.id, stop });
        if (said.allow) {
          const yes = await confirmDialog({ title: "Run this command on your computer?", bodyHtml: `<p>It comes from the workspace's crew/config.json and has not run on this machine. Allow it only if you know what it does.</p><pre>${esc(said.allow)}</pre>`, confirm: "Allow and run", kind: "primary" });
          if (yes) await api("/api/crew/preview", { id: t.id, allow: said.allow });
        }
        await refresh();
      } finally { button.disabled = false; }
    });
  }
}

// the one place a push happens: it says what goes, and whether that puts a site live
async function shipJob(t, refresh) {
  const plan = await api(`/api/crew/ship?id=${encodeURIComponent(t.id)}`);
  if (plan.why) return toast(`Not ready to ship: ${plan.why}`, true);
  const list = `<ul>${plan.commits.map((c) => `<li>${commitId(c.hash)} ${esc(c.subject)}</li>`).join("")}</ul>`;
  const live = plan.publishes ? "<p><strong>This push runs a workflow, so it may go live.</strong></p>" : "";
  const check = plan.allow ? `<p>That check comes from the workspace's crew/config.json and has not run on this machine. Ship allows it:</p><pre>${esc(plan.allow)}</pre>` : "";
  const yes = await confirmDialog({ title: `Push ${plan.commits.length} commit(s) from ${plan.project} to ${plan.branch}?`, bodyHtml: `${live}<p>Every commit not yet pushed goes, not only this job's. The project's check runs first.</p>${check}${list}`, confirm: "Ship", kind: "primary" });
  if (!yes) return;
  toast("Checking, then pushing…");
  await api("/api/crew/ship", { id: t.id, head: plan.head, allow: plan.allow });
  toast("Shipped");
  await refresh();
}

// an attachment the owner can fold away; their choice outlasts the redraws
const folds = new Map();
function attachment(key, title, open, body) {
  const shown = folds.has(key) ? folds.get(key) : open;
  return `<details class="card crew-doc" data-fold="${esc(key)}" ${shown ? "open" : ""}><summary>${esc(title)}</summary>${body}</details>`;
}

// one screenshot over the whole window, the rest a key press away
function viewShot(figures, at) {
  const dialog = document.createElement("dialog");
  dialog.className = "viewer";
  dialog.innerHTML = `<div class="row"><strong></strong><span class="spacer"></span>${UI.button("‹", { "data-prev": true, title: "Previous (left arrow)" })}${UI.button("›", { "data-next": true, title: "Next (right arrow)" })}${UI.button("Close", { "data-close": true })}</div><div class="stage"><img alt=""></div>`;
  const show = (i) => {
    at = (i + figures.length) % figures.length;
    const image = figures[at].querySelector("img");
    if (!image) return;
    Object.assign(dialog.querySelector("img"), { src: image.src, alt: image.alt });
    dialog.querySelector("strong").textContent = `${image.alt} (${at + 1} of ${figures.length})`;
  };
  dialog.querySelector("[data-prev]").onclick = () => show(at - 1);
  dialog.querySelector("[data-next]").onclick = () => show(at + 1);
  dialog.querySelector("[data-close]").onclick = () => dialog.close();
  dialog.onkeydown = (e) => { if (e.key === "ArrowLeft") show(at - 1); if (e.key === "ArrowRight") show(at + 1); };
  dialog.onclose = () => dialog.remove();
  document.body.appendChild(dialog);
  show(at);
  dialog.showModal();
}

const shots = new Map();
async function showShots(id, box) {
  const figures = [...box.querySelectorAll("[data-shot]")];
  figures.forEach((figure, i) => {
    figure.onclick = () => viewShot(figures, i);
    figure.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); viewShot(figures, i); } };
  });
  for (const box of figures) {
    if (box.querySelector("img")) continue;
    const path = `/api/crew/shot?id=${encodeURIComponent(id)}&name=${encodeURIComponent(box.dataset.shot)}`;
    const key = `${path}&at=${box.dataset.at}`;
    // the request itself is remembered, so two draws never fetch one picture twice
    if (!shots.has(key)) shots.set(key, api(path).then((got) => got.src, (error) => { shots.delete(key); throw error; }));
    const image = new Image();
    image.src = await shots.get(key);
    image.alt = box.dataset.shot;
    box.append(image);
  }
}

function drawTaskState(t, data, refresh) {
  document.getElementById("task-head").innerHTML = UI.header({
    title: t.title,
    badgeHtml: crewPill(t.broke ? "broke" : t.status),
    actionsHtml: `<a href="#/c/todos/${encodeURIComponent(t.id)}">open the item</a>`,
    leadHtml: t.why ? `<p class="lead bad-text">${esc(t.why)}</p>` : "",
  });
  const say = { approval: "Or say what to change", waiting: "Your answer", done: "Ask for more" }[t.status];
  const actions = document.getElementById("task-actions");
  stopVoice();
  // taking a job away is on the left; going on with it is on the right, the likeliest step last
  const typed = document.getElementById("task-say")?.value || "";
  const ship = finished(t) && data.upcoming && t.state !== "dropped" && unpushed(data.result);
  actions.innerHTML = `<div id="task-live" class="muted" role="status"></div>${say && t.question ? `<div class="md asked">${data.question_html || esc(t.question)}</div>` : ""}
    ${say ? `<textarea id="task-say" placeholder="${esc(say)}  (⌘ Enter sends)" aria-label="${esc(say)}"></textarea>` : ""}
    <div class="row">${UI.button("Delete job", { kind: "danger-outline", icon: "trash", iconOnly: true, id: "task-delete", title: "Remove the job, its conversation and documents" })}
      ${t.status === "closed" ? "" : UI.button("Drop job", { icon: "drop", iconOnly: true, id: "task-discard", title: "Not wanted: stop it and close it, keeping its conversation" })}
      ${t.status === "running" ? UI.button("Stop", { kind: "danger-outline", icon: "stop", id: "task-stop", title: "Stop the agent now" }) : ""}
      <span class="spacer"></span>
      ${t.asks_team ? `<label class="muted">Team <select id="task-kind">${TEAM_KINDS.map(([id, label]) => `<option value="${id}" ${id === t.kind ? "selected" : ""}>${label}</option>`).join("")}</select></label>` : ""}
      ${t.later.length && t.status !== "closed" ? `<label class="muted">Wait for me before <select id="task-pause"><option value="">nothing</option>${t.later.map((r) => `<option value="${esc(r.id)}" ${t.pause.includes(r.id) ? "selected" : ""}>${esc(r.title)}</option>`).join("")}</select></label>` : ""}
      ${t.held_back ? UI.button("Go on as it is", { icon: "play", id: "task-asis", title: "Accept the work although the reviewer wanted more" }) : ""}
      ${say ? UI.button("Send", { icon: "send", iconOnly: true, id: "task-send", title: "Send (⌘ Enter)" }) : ""}
      ${t.status === "done" && t.state === "testing" ? UI.button("Accept", { kind: ship ? "" : "primary", icon: "check", id: "task-accept", title: "You have checked it: mark the todo done" }) : ""}
      ${ship ? UI.button("Ship", { kind: "primary", icon: "ship", id: "task-ship", title: "Check again, then push" }) : ""}
      ${t.status === "approval" ? UI.button(t.held_back ? "Another round" : "Approve", { kind: "primary", icon: "check", id: "task-approve" }) : ""}
      ${t.broke ? UI.button("Restart", { kind: "primary", icon: "play", id: "task-run" }) : (t.status === "queued" && !t.behind) || t.status === "held" ? UI.button("Start", { kind: "primary", icon: "play", id: "task-run" }) : ""}</div>`;
  const stays = `Anything it already changed or committed in ${esc(t.project)} stays.`;
  const takeAway = (buttonId, path, question, done) => {
    const button = document.getElementById(buttonId);
    if (button) button.onclick = guard(async () => {
      if (!(await confirmDialog(question))) return;
      await api(path, { id: t.id });
      clearTimeout(crewTimer);
      toast(done);
      location.hash = L("crew");
    });
  };
  const dropped = data.from_backlog ? "The backlog item is marked dropped; you can reopen it on the board. " : "";
  const kept = data.from_backlog ? "The backlog item stays in your backlog. " : "";
  takeAway("task-discard", "/api/crew/discard", { title: "Drop this job?", bodyHtml: `Its agent is stopped and the job is closed. The conversation stays under Earlier. ${dropped}${stays}`, confirm: "Drop job" }, "Dropped");
  takeAway("task-delete", "/api/crew/delete", { title: "Delete this job?", bodyHtml: `The job, its conversation and its documents are removed for good. ${kept}${stays}`, confirm: "Delete" }, "Deleted");
  const act = (buttonId, path, body, ok) => {
    const button = document.getElementById(buttonId);
    if (button) button.onclick = guard(async () => {
      const content = body();
      if (!content) return;
      button.disabled = true;
      try {
        const result = await api(path, content);
        if (result.started === undefined) toast(ok); else told(result, ok);
        await refresh();
      } finally { button.disabled = false; }
    });
  };
  const area = document.getElementById("task-say");
  act("task-send", "/api/crew/say", () => area.value.trim() && { id: t.id, text: area.value }, "Sent");
  act("task-approve", "/api/crew/approve", () => ({ id: t.id, kind: (document.getElementById("task-kind") || {}).value || "" }), "Approved");
  act("task-accept", "/api/crew/accept", () => ({ id: t.id }), "Accepted");
  act("task-asis", "/api/crew/approve", () => ({ id: t.id, kind: "asis" }), "Going on");
  const shipIt = document.getElementById("task-ship");
  if (shipIt) shipIt.onclick = guard(async () => {
    shipIt.disabled = true;
    try { await shipJob(t, refresh); } finally { shipIt.disabled = false; }
  });
  const pause = document.getElementById("task-pause");
  if (pause) pause.onchange = guard(async () => {
    await api("/api/crew/pause", { id: t.id, before: pause.value ? [pause.value] : [] });
    toast(pause.value ? "It will wait there" : "It will not wait");
  });
  act("task-run", "/api/crew/run", () => ({ id: t.id }), "Started");
  act("task-stop", "/api/crew/stop", () => ({ id: t.id }), "Stopped");
  if (area) {
    // nothing to send until something is written; once it is, sending is the next step
    const send = document.getElementById("task-send");
    const usual = [...actions.querySelectorAll("button.primary")];
    const weigh = () => {
      const written = Boolean(area.value.trim());
      send.disabled = !written;
      send.classList.toggle("primary", written);
      usual.forEach((button) => button.classList.toggle("primary", !written));
    };
    area.value = typed;
    area.oninput = weigh;
    weigh();
    voiceButton(area, send);
    mention(area, data.skills || []);
    sendOnEnter(area, send);
  }
}

// what each role is told, which model it runs on, and the owner's additions
async function pageRoles() {
  const data = await api("/api/crew/roles");
  const card = (r) => {
    const options = ["", ...data.models].map((m) => `<option value="${m}" ${m === r.model ? "selected" : ""}>${m || `Default (${esc(r.default_model)})`}</option>`).join("");
    return UI.card({ class: "crew-role", html: `<div class="row"><strong>${esc(r.title)}</strong> ${UI.pill(r.writes ? "Changes files" : "Reads only", r.writes ? "warn" : "info")}<span class="spacer"></span>${r.id === "designer" ? `<label class="muted" title="Off: no team has a designer, and you judge the look from the screenshots"><input type="checkbox" id="use-designer" ${r.off ? "" : "checked"}> In the team</label>` : ""}<label class="muted">Model <select data-model="${esc(r.id)}">${options}</select></label></div>
      <label for="add-${esc(r.id)}" class="muted">Your rules, added to the card</label>
      <textarea id="add-${esc(r.id)}" rows="3" placeholder="For example: keep screens to one page.">${esc(r.added)}</textarea>
      <div class="row"><span class="spacer"></span>${UI.button("Save rules", { "data-save": r.id })}</div>
      ${r.upstream_changed ? `<p class="bad-text">Keel's card changed since you wrote yours. Compare them, then save yours again.</p>` : ""}
      <div class="row"><span class="muted">Skills</span>${r.skills.map((s) => `${UI.pill(s.name)}${UI.button("Remove", { "data-unskill": r.id, "data-url": s.url })}`).join("") || '<span class="muted">none</span>'}<span class="spacer"></span>${r.skills.length ? UI.button("Check for updates", { "data-check": r.id }) : ""}</div>
      <div class="row"><input type="text" id="skill-${esc(r.id)}" placeholder="https://…/skills/name/skill.md" aria-label="Skill address for ${esc(r.title)}">${UI.button("Add skill", { "data-addskill": r.id })}</div>
      <div id="changes-${esc(r.id)}"></div>
      <details><summary>Keel's card${r.replaced ? " (replaced by yours)" : ""}</summary><pre>${esc(r.card)}</pre></details>
      <details ${r.upstream_changed ? "open" : ""}><summary>Replace the card</summary>
        <textarea id="own-${esc(r.id)}" rows="8" aria-label="Your own card for ${esc(r.title)}">${esc(r.replaced || r.card)}</textarea>
        <div class="row"><span class="spacer"></span>${r.replaced ? UI.button("Use Keel's card", { "data-drop": r.id }) : ""}${UI.button("Save my card", { "data-own": r.id })}</div></details>` });
  };
  main.innerHTML = UI.back(L("crew"), "Crew") + UI.header({ title: "Roles", lead: "What each role is told. Your rules are kept when Keel is upgraded." }) + data.roles.map(card).join("");
  const save = async (body, done) => { await api("/api/crew/role", body); toast(done); };
  const value = (id) => document.getElementById(id).value;
  on(main, "[data-save]", guard((b) => save({ id: b.dataset.save, added: value(`add-${b.dataset.save}`) }, "Saved")));
  on(main, "[data-own]", guard(async (b) => { await save({ id: b.dataset.own, replaced: value(`own-${b.dataset.own}`) }, "Saved your card"); await pageRoles(); }));
  on(main, "[data-drop]", guard(async (b) => { await save({ id: b.dataset.drop, replaced: "" }, "Back to Keel's card"); await pageRoles(); }));
  const skill = (body) => api("/api/crew/skill", body);
  on(main, "[data-addskill]", guard(async (b) => { await skill({ act: "add", id: b.dataset.addskill, url: value(`skill-${b.dataset.addskill}`) }); toast("Skill saved"); await pageRoles(); }));
  on(main, "[data-unskill]", guard(async (b) => { await skill({ act: "remove", id: b.dataset.unskill, url: b.dataset.url }); await pageRoles(); }));
  on(main, "[data-check]", guard(async (b) => {
    const role = b.dataset.check;
    const { changes } = await skill({ act: "check", id: role });
    if (!changes.length) return toast("Your copies are current");
    const box = document.getElementById(`changes-${role}`);
    box.innerHTML = changes.map((c) => `<details open><summary>${esc(c.name)} has changed</summary><pre>${esc(c.diff)}</pre>${UI.button("Accept", { "data-accept": c.name })}</details>`).join("");
    on(box, "[data-accept]", guard(async (a) => { await skill({ act: "accept", id: role, name: a.dataset.accept }); toast("Updated"); a.closest("details").remove(); }));
  }));
  const use = document.getElementById("use-designer");
  if (use) use.onchange = guard(() => save({ id: "designer", off: !use.checked }, use.checked ? "The designer is back in the team" : "No designer: you judge the look"));
  main.querySelectorAll("[data-model]").forEach((s) => (s.onchange = guard(() => save({ id: s.dataset.model, model: s.value }, "Model saved"))));
}
