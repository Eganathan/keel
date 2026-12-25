"use strict";
// One goal, many tasks: the plan to approve once, then how its jobs stand, then whether it is reached.

const GOAL_STATUS = { planning: ["Planning", "info live"], plan: ["Approve the plan", "warn"], going: ["Under way", "info"], checking: ["Checking the result", "info live"], reached: ["Reached", "ok"], short: ["Not reached yet", "warn"], stopped: ["Stopped", ""] };
const GOAL_FLOWS = [["research", "Question"], ["write", "Write"], ["quick", "Fix"], ["full", "Plan, then build"], ["ui", "Design, then build"]];
const goalPill = (g) => { const [text, tone] = g.error || g.stalled ? ["Needs a look", "bad"] : GOAL_STATUS[g.status] || [g.status, ""]; return UI.pill(text, tone); };
const goalAct = (body) => api("/api/goals", body);

const goalRow = (g) => {
  const facts = [esc(g.project), day(g.at), g.tasks ? `${g.through} of ${g.tasks} tasks through` : "", g.spent ? `$${g.spent.toFixed(2)}` : ""].filter(Boolean).join(" · ");
  return `<a class="task" href="#/crew/~goal/${esc(g.id)}">${goalPill(g)}<span class="what"><span class="t">${esc(g.goal)}</span><span class="muted">${facts}</span></span></a>`;
};
const goalLine = (g) => homeRow({ pillHtml: goalPill(g), title: g.goal, href: `#/crew/~goal/${g.id}`, actsHtml: "",
  factsHtml: [esc(g.project), "goal", g.tasks ? `${g.through} of ${g.tasks} tasks through` : ""].filter(Boolean).join(" · ") });
const goalList = (goals) => goals.length ? UI.section("Goals") + `<div class="tasks">${goals.map(goalRow).join("")}</div>` : "";

async function startGoal(project, words, started = () => {}) {
  const { id } = await goalAct({ act: "new", project, goal: words });
  started();
  location.hash = `#/crew/~goal/${id}`;
}

const said = (text) => esc(text).replace(/`([^`]+)`/g, "<code>$1</code>");

function goalPlan(g) {
  const usual = (t) => g.usual[t.flow] ? ` · such a job usually costs about $${g.usual[t.flow].toFixed(2)}` : "";
  const cards = g.plan.map((t, i) => {
    const needs = t.after.length ? `after ${t.after.length > 1 ? "tasks" : "task"} ${t.after.join(" and ")}` : "can start right away";
    if (!t.known) return UI.card({ tone: "warn", html: `<strong>${i + 1}. ${esc(t.project)}</strong><pre class="notes">${esc(t.prompt)}</pre><p class="muted">${esc(t.project)} is not a project here, so this one cannot start.</p>` });
    const goal = (/^\W*Goal:\W*(.+)$/im.exec(t.prompt) || [, t.prompt.split("\n")[0]])[1];
    return UI.card({ class: "composer goal-task", "data-task": i + 1, html: `
      <label class="goal-head"><input type="checkbox" checked> <strong>${i + 1}. ${said(goal)}</strong></label>
      <div class="row"><span class="muted">${esc(t.project)} · ${needs}${usual(t)}</span><span class="spacer"></span>
        <select aria-label="How to work on task ${i + 1}">${UI.options(GOAL_FLOWS, t.flow)}</select></div>
      <details><summary>What the agent is told</summary><textarea rows="10" aria-label="Task ${i + 1}">${esc(t.prompt)}</textarea></details>` });
  }).join("");
  const asksFor = [...new Map(g.plan.flatMap((t) => (t.needs || []).map((rule) => [`${t.project} ${rule}`, [t.project, rule]]))).values()];
  const asks = (g.questions || []).length ? `<p><strong>It assumed an answer to this. Say so if it is wrong:</strong></p><ul>${g.questions.map((q) => `<li>${said(q)}</li>`).join("")}</ul>` : "";
  return UI.section(g.status === "short" ? "What would finish it" : `The plan: ${g.plan.length} ${g.plan.length === 1 ? "task" : "tasks"}`)
    + (g.status === "plan" ? `<p>${said(g.summary)}</p>` + (g.done_when ? `<p class="muted">Reached when: ${said(g.done_when)}</p>` : "") + asks : "")
    + (g.status === "plan" ? UI.card({ class: "composer", html: `<textarea id="goal-say" rows="2" placeholder="Something to change, or an answer to its question" aria-label="What to change"></textarea><div class="row"><span class="spacer"></span>${UI.button("Plan again", { id: "goal-replan" })}</div>` }) : "")
    + cards
    + (asksFor.length ? UI.card({ html: `<label><input type="checkbox" id="goal-allow" checked> <strong>Allow the commands this plan needs</strong></label><ul class="goal-needs">${asksFor.map(([project, rule]) => `<li><code>${esc(rule)}</code> <span class="muted">in ${esc(project)}</span></li>`).join("")}</ul><p class="muted">Without this, an agent stops and asks when it gets there. You can take it back under Crew, Roles and platforms.</p>` }) : "")
    + `<div class="row goal-go"><label><input type="checkbox" id="goal-trusted" checked> Do not stop for my yes at each task's own design</label><span class="spacer"></span>${UI.button("Start", { kind: "primary", id: "goal-start" })}</div>
      <p class="muted">They run by themselves, in order, and commit without pushing. You are asked only for permissions and decisions that are yours.${g.budget >= 0 ? ` Each job may spend $${g.budget} between your replies.` : ""}</p>`;
}

function goalTasks(g) {
  if (!g.tasks.length) return "";
  const rows = g.tasks.map((t, i) => {
    if (!t.job) return `<div class="muted">${i + 1}. A task that was deleted</div>`;
    const j = t.job, facts = [esc(t.project), j.seconds ? took(j.seconds) : "", j.cost ? `$${j.cost.toFixed(2)}` : ""].filter(Boolean).join(" · ");
    const why = ["approval", "waiting"].includes(j.status) ? ` · ${esc(gist(j.question))}` : j.status === "held" ? ` · ${esc(j.why)}` : j.behind ? ` · ${esc(after(j))}` : "";
    return `<a class="task" href="#/crew/${esc(t.id)}">${crewPill(j.broke ? "broke" : j.status)}<span class="what"><span class="t">${i + 1}. ${esc(j.title)}</span><span class="muted">${facts}${why}</span></span>${stepChips(j)}</a>${j.status === "held" && j.why.startsWith("it needs “") ? `<div class="row"><span class="spacer"></span>${UI.button("Start it without that one", { "data-free": t.id })}</div>` : ""}`;
  }).join("");
  return UI.section(`Tasks (${g.tasks.filter((t) => t.through).length} of ${g.tasks.length} through)`) + `<div class="tasks">${rows}</div>`;
}

async function pageGoal(id) {
  clearTimeout(crewTimer);
  const read = () => api(`/api/goals?id=${encodeURIComponent(id)}`);
  let g = await read();
  main.innerHTML = UI.header({ title: "Goal", lead: `For ${g.project}, ${day(g.at)}`, actionsHtml: UI.button("All jobs", { href: "#/crew" }) }) + `<div id="goal"></div>`;
  const box = document.getElementById("goal");
  const act = (what, more = {}) => guard(async (b) => {
    const button = b && b.disabled !== undefined ? b : null;
    if (button) button.disabled = true;
    try {
      const { why } = await goalAct({ act: what, id, ...more });
      if (why) toast(`Not started yet: ${why}`, true);
      g = await read(); draw();
    } finally { if (button) button.disabled = false; }
  });
  const draw = () => {
    if (!box.isConnected) return;
    const busy = g.thinking, moving = g.status === "going";
    const line = busy ? `<p class="muted">${g.status === "planning" ? "An agent is reading the projects and splitting the goal into tasks. It changes nothing. You can leave this page." : "Every task is through. An agent is comparing the result with your goal."} ${took(Date.now() / 1000 - g.since)} so far.</p>` : "";
    const buttons = [
      busy || moving ? UI.button("Stop", { kind: "danger-outline", id: "goal-stop" }) : "",
      g.error ? UI.button("Try again", { kind: "primary", id: "goal-again" }) : "",
      !g.error && ((moving && g.through) || (g.status === "short" && g.through)) ? UI.button("Check the result now", { id: "goal-again" }) : "",
      g.status === "stopped" || g.stalled ? UI.button("Go on", { kind: "primary", id: "goal-resume" }) : "",
      !busy && !moving ? UI.button("Forget this goal", { id: "goal-drop" }) : "",
    ].join("");
    const html = UI.card({ html: `<div class="row">${goalPill(g)}<span class="muted">${g.spent ? `$${g.spent.toFixed(2)} so far` : ""}</span><span class="spacer"></span>${buttons}</div><p class="goal-words">${esc(g.goal)}</p>${line}${g.error ? `<p>${esc(g.error)}</p>` : ""}${g.stalled ? "<p>The next task could start, but nothing is working on it. Press Go on.</p>" : ""}${g.verdict ? `<p>${said(g.verdict)}</p>` : ""}` })
      + goalTasks(g) + (g.plan.length && !busy ? goalPlan(g) : "");
    // a plan is not drawn again under what you are typing: it only changes by a press here
    box.innerHTML = html;
    crewCounts().catch(() => {});
    wire();
    if (busy || moving) later(box, async () => { g = await read(); draw(); }, 4000);
  };
  const wire = () => {
    const set = (name, run) => { const b = document.getElementById(name); if (b) b.onclick = () => run(b); };
    set("goal-stop", act("stop"));
    set("goal-again", act("again"));
    set("goal-resume", act("resume"));
    set("goal-drop", guard(async () => {
      if (!await confirmDialog({ title: "Forget this goal?", bodyHtml: "Its jobs and their work stay. They no longer wait for each other.", confirm: "Forget it" })) return;
      await goalAct({ act: "drop", id });
      location.hash = "#/crew";
    }));
    on(box, "[data-free]", (b) => act("free", { task: b.dataset.free })(b));
    const cards = [...box.querySelectorAll("[data-task]")], start = document.getElementById("goal-start");
    const chosen = () => cards.filter((c) => c.querySelector("input").checked && c.querySelector("textarea").value.trim());
    const count = () => { start.disabled = !chosen().length; start.textContent = `Start ${chosen().length} of ${cards.length}`; };
    for (const card of cards) card.oninput = count;
    if (start) {
      count();
      start.onclick = () => act("start", {
        allow: !!document.getElementById("goal-allow")?.checked,
        trusted: document.getElementById("goal-trusted").checked,
        tasks: chosen().map((c) => ({ number: Number(c.dataset.task), flow: c.querySelector("select").value, prompt: c.querySelector("textarea").value })),
      })(start);
    }
    const words = document.getElementById("goal-say");
    if (words) {
      const again = document.getElementById("goal-replan");
      const weigh = () => (again.disabled = !words.value.trim());
      words.oninput = weigh; weigh();
      again.onclick = () => act("say", { text: words.value })(again);
      sendOnEnter(words, again);
    }
  };
  draw();
}
