"use strict";
// The Crew page: give an agent a job, watch it work, answer it and approve its documents. Every start of an agent
// is a click here. What the owner is typing is never redrawn under them.

let crewTimer = null;
const CREW_STATUS = { approval: ["Approve", "warn"], waiting: ["Question", "warn"], running: ["Working", "info"], queued: ["Waiting to start", ""], held: ["Cannot start", "bad"], done: ["Check it", "ok"], closed: ["Closed", ""] };
const crewPill = (status) => UI.pill(...(CREW_STATUS[status] || [status || "", ""]));
const stepChips = (t) => `<span class="steps">${t.steps.map((s, i) => `<b class="${t.status === "done" || i < t.step ? "done" : i === t.step ? "now" : ""}">${esc(s)}</b>`).join("")}</span>`;
const later = (box, fn, ms) => { clearTimeout(crewTimer); crewTimer = setTimeout(() => box.isConnected && fn().catch((e) => toast(e.message, true)), ms); };
const sendOnEnter = (area, button) => (area.onkeydown = (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); button.click(); } });
const told = (result, ok) => toast(result.started ? ok : `${ok}, not started yet: ${result.why}`, !result.started);

const FLOW_BUTTONS = [
  ["auto", "Let it decide", "The project manager writes a brief, sizes the job and picks the team"],
  ["research", "Question", "One researcher reads and searches, and answers. Nothing changes"],
  ["quick", "Small fix", "Worker, then QA"],
  ["full", "Plan first", "Planner's design waits for your yes, then worker and QA"],
  ["ui", "Interface", "Plan first, with a designer"],
];

async function pageCrew(task) {
  clearTimeout(crewTimer);
  if (task === "~roles") return pageRoles();
  if (task) return pageTask(task);
  const data = await api("/api/crew");
  const ready = data.projects.filter((p) => p.ready);
  const last = localStorage.getItem("keel-crew-project");
  const flow = localStorage.getItem("keel-crew-flow") || "auto";
  const options = data.projects.map((p) => `<option value="${esc(p.id)}" ${p.id === (scope || last || (ready[0] || {}).id) ? "selected" : ""}>${esc(p.id)}${p.ready ? "" : " (no guard yet)"}</option>`).join("");
  main.innerHTML = UI.header({ title: "Crew", lead: `Agents work here on your computer. They commit, they never push.${data.budget >= 0 ? ` Budget $${data.budget} between your replies.` : " No budget is set."}`, actionsHtml: UI.button("Roles", { href: `${L("crew")}/~roles` }) })
    + (scope ? `<p class="muted">Jobs of ${esc(scope)} only. <a href="#/crew">All projects</a></p>` : "")
    + (data.projects.length ? UI.card({ class: "composer", html:
        `<div class="row"><select id="crew-project" aria-label="Project">${options}</select>
          <span class="seg" role="group" aria-label="How to work">${FLOW_BUTTONS.map(([id, label, what]) => `<button type="button" data-flow="${id}" title="${esc(what)}">${label}</button>`).join("")}</span>
          <span class="spacer"></span>${UI.button("Stop everything", { kind: "danger-outline", id: "crew-halt", title: "Stop this project's agent and hold its queued jobs" })}${UI.button("Guard this project", { id: "crew-guard", title: "Git hooks that stop an agent pushing, branching or adding AI attribution" })}</div>
        <textarea id="crew-prompt" placeholder="What should be done?  (⌘ Enter sends)" aria-label="The job"></textarea>
        <div class="row"><span class="spacer"></span>${UI.button("Send", { kind: "primary", id: "crew-send" })}</div>` }) : UI.empty("Track a project that is a git repository first."))
    + `<div id="crew-list"></div>`;
  if (data.projects.length) wireComposer(data, flow);
  drawTasks(data.tasks);
}

function wireComposer(data, flow) {
  const project = document.getElementById("crew-project"), area = document.getElementById("crew-prompt");
  const send = document.getElementById("crew-send"), protect = document.getElementById("crew-guard");
  area.value = sessionStorage.getItem("keel-crew-draft") || "";
  area.oninput = () => sessionStorage.setItem("keel-crew-draft", area.value);
  const showGuard = () => (protect.hidden = (data.projects.find((p) => p.id === project.value) || {}).ready !== false);
  project.onchange = showGuard; showGuard();
  const mark = () => main.querySelectorAll("[data-flow]").forEach((b) => b.classList.toggle("on", b.dataset.flow === flow));
  on(main, "[data-flow]", (b) => { flow = b.dataset.flow; localStorage.setItem("keel-crew-flow", flow); mark(); });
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
    if (!area.value.trim()) return;
    send.disabled = true;
    try {
      const result = await api("/api/crew/new", { project: project.value, prompt: area.value, flow });
      localStorage.setItem("keel-crew-project", project.value);
      sessionStorage.removeItem("keel-crew-draft");
      told(result, "Sent");
      location.hash = `#/crew/${result.id}`;
    } finally { send.disabled = false; }
  });
  sendOnEnter(area, send);
}

function drawTasks(all) {
  const tasks = all.filter((t) => !scope || t.project === scope); // inside a project: only its conversations
  const box = document.getElementById("crew-list");
  if (!box) return;
  const groups = [["Needs you", ["approval", "waiting"]], ["Working", ["running"]], ["Waiting to start", ["queued", "held"]], ["Done, for you to check", ["done"]], ["Earlier", ["closed"]]];
  box.innerHTML = groups.map(([title, statuses]) => {
    const rows = tasks.filter((t) => statuses.includes(t.status));
    return rows.length ? UI.section(`${title} (${rows.length})`) + `<div class="tasks">${rows.map((t) => `<a class="task" href="#/crew/${esc(t.id)}">${crewPill(t.status)}<span class="t" title="${esc(t.why || t.question || t.title)}">${esc(t.title)}</span><span class="muted">${esc(t.project)}</span>${stepChips(t)}</a>`).join("")}</div>` : "";
  }).join("") || UI.empty("No jobs yet. Type one above.");
  // while something can move by itself, look again
  if (tasks.some((t) => t.status === "running" || t.status === "queued")) later(box, async () => drawTasks((await api("/api/crew")).tasks), 3000);
}

const WHO = { planner: "Planner", manager: "Project manager", researcher: "Researcher", worker: "Worker", qa: "QA", designer: "Designer" };
const TEAM_KINDS = [["research", "Question (researcher)"], ["fix", "Small fix (worker, QA)"], ["feature", "Feature (planner, worker, QA)"], ["ui", "Interface (planner, worker, designer, QA)"]];

function message(row) {
  if (row.who === "you") return `<div class="msg you">${esc(row.text)}</div>`;
  if (row.who === "tool") return `<div class="msg tool" title="${esc(row.text)}">⏺ ${esc(row.text)}</div>`;
  if (row.who === "keel") return `<div class="msg keel">${esc(row.text)}</div>`;
  return `<div class="msg agent"><span class="who">${esc(WHO[row.who] || row.who)}</span>${esc(row.text)}</div>`;
}

async function pageTask(id) {
  const data = await api(`/api/crew/task?id=${encodeURIComponent(id)}`);
  main.innerHTML = UI.back("#/crew", "Crew")
    + `<div id="task-head"></div><div id="task-log" class="chat"></div><div id="task-docs"></div><div id="task-actions" class="crew-actions"></div>`;
  let shown = 0, drawn = "", docs = "";
  const log = document.getElementById("task-log");
  const draw = (data) => {
    const t = data.task;
    const atEnd = window.innerHeight + window.scrollY >= document.body.scrollHeight - 80;
    if (data.log.length) log.insertAdjacentHTML("beforeend", data.log.map(message).join(""));
    shown = data.total;
    const now = JSON.stringify([t.status, t.step, t.why, t.question, t.cost]);
    const text = data.documents.map((d) => `<details class="card crew-doc" ${t.status === "approval" || d.name === "answer.md" ? "open" : ""}><summary>${esc(d.name)}</summary>${d.html}</details>`).join("");
    const changed = data.changed ? `<details class="card crew-doc" ${["approval", "done"].includes(t.status) ? "open" : ""}><summary>Files changed</summary><pre>${esc(data.changed)}</pre></details>` : "";
    const past = data.history ? `<details class="card crew-doc" ${t.status === "done" ? "open" : ""}><summary>History and checks</summary>${data.history}</details>` : "";
    const pictures = data.shots.length ? `<details class="card crew-doc" open><summary>Screenshots</summary>${data.shots.map((s) => `<figure data-shot="${esc(s.name)}" data-at="${esc(s.at)}"><figcaption class="muted">${esc(s.name)}</figcaption></figure>`).join("")}</details>` : "";
    const below = outcome(t, data.result) + text + changed + pictures + past;
    if (below !== docs || now !== drawn) {
      document.getElementById("task-docs").innerHTML = (docs = below);
      showShots(t.id).catch((e) => toast(e.message, true));
    }
    if (now !== drawn) { drawn = now; drawTaskState(t, refresh); }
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

// what the job left behind and what to do about it, in words
function outcome(t, result) {
  if (!result || !["done", "waiting", "approval", "closed"].includes(t.status)) return "";
  const local = result.commits.filter((c) => c.pushed === false).length;
  const rows = result.commits.map((c) => `<li><code>${esc(c.hash)}</code> ${esc(c.subject)} ${c.pushed === null ? "" : UI.pill(c.pushed ? "Pushed" : "Not pushed", c.pushed ? "ok" : "warn")}</li>`).join("");
  const did = result.commits.length ? `<ul>${rows}</ul>` : `<p class="muted">Nothing has been committed.</p>`;
  const push = local ? ` The crew never pushes. When you are happy, run <code>cd ${esc(result.folder)} &amp;&amp; git push</code>.` : "";
  const next = t.status === "done" ? `Try it, then press Accept, or ask for more below.${push}`
    : t.status === "closed" ? push.trim()
    : "It is waiting for you: see below.";
  return UI.card({ class: "crew-doc", html: `<strong>Result: commits in ${esc(result.folder)}</strong>${did}${next ? `<p>${next}</p>` : ""}` });
}

const shots = new Map();
async function showShots(id) {
  for (const box of document.querySelectorAll("[data-shot]")) {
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

function drawTaskState(t, refresh) {
  document.getElementById("task-head").innerHTML = UI.header({
    title: t.title,
    badgeHtml: crewPill(t.status),
    leadHtml: `<p class="lead">${esc(t.project)} · $${t.cost.toFixed(2)} so far · <a href="#/c/todos/${encodeURIComponent(t.id)}">open the item</a> ${stepChips(t)}${t.why ? `<br><span class="bad-text">${esc(t.why)}</span>` : ""}</p>`,
  });
  const say = { approval: "Or say what to change", waiting: "Your answer", done: "Ask for more" }[t.status];
  const actions = document.getElementById("task-actions");
  // every way to act on a job is here: approve or start it on the left, stop, discard and delete on the right
  actions.innerHTML = `${say && t.question ? `<strong>${esc(t.question)}</strong>` : ""}
    ${say ? `<textarea id="task-say" placeholder="${esc(say)}  (⌘ Enter sends)" aria-label="${esc(say)}"></textarea>` : ""}
    <div class="row">${t.asks_team ? `<label class="muted">Team <select id="task-kind">${TEAM_KINDS.map(([id, label]) => `<option value="${id}" ${id === t.kind ? "selected" : ""}>${label}</option>`).join("")}</select></label>` : ""}
      ${t.status === "approval" ? UI.button("Approve", { kind: "primary", id: "task-approve" }) : ""}
      ${t.status === "done" && t.state === "testing" ? UI.button("Accept", { kind: "primary", id: "task-accept", title: "You have checked it: mark the todo done" }) : ""}
      ${say ? UI.button("Send", { id: "task-send" }) : ""}
      ${t.status === "queued" || t.status === "held" ? UI.button("Start", { kind: "primary", id: "task-run" }) : ""}
      ${t.later.length && t.status !== "closed" ? `<label class="muted">Wait for me before <select id="task-pause"><option value="">nothing</option>${t.later.map((r) => `<option value="${esc(r.id)}" ${t.pause.includes(r.id) ? "selected" : ""}>${esc(r.title)}</option>`).join("")}</select></label>` : ""}
      <span class="spacer"></span>
      ${t.status === "running" ? UI.button("Stop", { kind: "danger-outline", id: "task-stop" }) : ""}
      ${t.status === "closed" ? "" : UI.button("Discard", { id: "task-discard", title: "Stop and close the job; keep its conversation" })}
      ${UI.button("Delete", { kind: "danger-outline", id: "task-delete", title: "Remove the job, its conversation and documents" })}</div>`;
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
  takeAway("task-discard", "/api/crew/discard", { title: "Discard this job?", bodyHtml: `Its agent is stopped and the job is closed. The conversation stays under Earlier. ${stays}`, confirm: "Discard" }, "Discarded");
  takeAway("task-delete", "/api/crew/delete", { title: "Delete this job?", bodyHtml: `The job, its conversation and its documents are removed for good. ${stays}`, confirm: "Delete" }, "Deleted");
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
  const pause = document.getElementById("task-pause");
  if (pause) pause.onchange = guard(async () => {
    await api("/api/crew/pause", { id: t.id, before: pause.value ? [pause.value] : [] });
    toast(pause.value ? "It will wait there" : "It will not wait");
  });
  act("task-run", "/api/crew/run", () => ({ id: t.id }), "Started");
  act("task-stop", "/api/crew/stop", () => ({ id: t.id }), "Stopped");
  if (area) sendOnEnter(area, document.getElementById("task-send"));
}

// what each role is told, which model it runs on, and the owner's additions
async function pageRoles() {
  const data = await api("/api/crew/roles");
  const card = (r) => {
    const options = ["", ...data.models].map((m) => `<option value="${m}" ${m === r.model ? "selected" : ""}>${m || `Default (${esc(r.default_model)})`}</option>`).join("");
    return UI.card({ class: "crew-role", html: `<div class="row"><strong>${esc(r.title)}</strong> ${UI.pill(r.writes ? "Changes files" : "Reads only", r.writes ? "warn" : "info")}<span class="spacer"></span><label class="muted">Model <select data-model="${esc(r.id)}">${options}</select></label></div>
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
  main.querySelectorAll("[data-model]").forEach((s) => (s.onchange = guard(() => save({ id: s.dataset.model, model: s.value }, "Model saved"))));
}
