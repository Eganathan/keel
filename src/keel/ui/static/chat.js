"use strict";
// The Chat page: one conversation about every project. It only reads; a change it proposes is a card, and Start crew
// goes the way the Crew page's Send does. What the owner is typing is never redrawn under them.

const CHAT_DRAFT = "keel-chat-draft";
const startedCards = () => JSON.parse(localStorage.getItem("keel-chat-started") || "{}");

// a proposed job: its prompt can be edited, and nothing exists until Start crew
function jobCard(job, key, flows) {
  const done = startedCards()[key];
  const head = `<div class="row"><strong>Crew job for ${esc(job.project)}</strong>${done ? UI.pill("Started", "ok") : ""}</div>`;
  if (done) return UI.card({ html: `${head}<p><a href="#/crew/${esc(done)}">Open the job</a></p>` });
  if (!job.known) return UI.card({ tone: "warn", html: `${head}<pre class="notes">${esc(job.prompt)}</pre><p class="muted">${esc(job.project)} is not a project here, so it cannot start.</p>` });
  return UI.card({ class: "composer", "data-job": key, html: `${head}
    <textarea rows="6" aria-label="Prompt for ${esc(job.project)}">${esc(job.prompt)}</textarea>
    <div class="row">${UI.field({ id: `flow-${key}`, label: "How to work", type: "select", optionsHtml: UI.options(flows, job.flow) })}<span class="spacer"></span>
      ${UI.field({ id: `coach-${key}`, label: "Coach", type: "checkbox", value: sessionStorage.getItem("keel-crew-coach") !== "off" })}
      ${UI.button("Start crew", { kind: "primary", icon: "play", "data-start": true })}</div>
    <div data-review></div>` });
}

function wireJob(card, job) {
  const key = card.dataset.job, area = card.querySelector("textarea"), flow = card.querySelector("select");
  const coach = card.querySelector("input[type=checkbox]"), box = card.querySelector("[data-review]"), start = card.querySelector("[data-start]");
  const stale = () => (box.innerHTML = "");
  area.oninput = flow.onchange = stale;
  coach.onchange = () => {
    sessionStorage.setItem("keel-crew-coach", coach.checked ? "on" : "off");
    document.querySelectorAll('input[id^="coach-"]').forEach((other) => (other.checked = coach.checked)); // one setting
    stale();
  };
  const remember = (id) => localStorage.setItem("keel-chat-started", JSON.stringify({ ...startedCards(), [key]: id }));
  start.onclick = guard(async () => {
    if (!area.value.trim()) return;
    start.disabled = true;
    try {
      const asked = { project: job.project, prompt: area.value, flow: flow.value };
      if (!coach.checked) return await startJob({ ...asked, review: "off" }, remember);
      box.innerHTML = `<p class="muted" role="status">Reading the prompt…</p>`;
      const seen = await api("/api/crew/review", asked).catch((e) => { stale(); throw e; });
      if (area.value === asked.prompt) drawReview(box, asked, seen, remember);
      else stale();
    } finally { start.disabled = false; }
  });
}

async function pageChat() {
  clearTimeout(crewTimer);
  const data = await api("/api/chat");
  const model = localStorage.getItem("keel-chat-model") || data.model;
  main.innerHTML = UI.header({ title: "Chat", lead: "One conversation about all your projects. It reads and never changes: a change becomes a crew job when you start it.", actionsHtml: `<span class="muted" id="chat-cost"></span>` })
    + UI.thread("chat-thread", "Nothing said yet. Ask about any project.")
    + UI.composer({
      id: "chat-text", label: "Your message", placeholder: "Ask, debate, research…  ⌘ Enter sends",
      toolsHtml: `${UI.field({ id: "chat-model", label: "Model", type: "select", optionsHtml: UI.options(data.models, model) })}<span class="muted" id="chat-live" role="status"></span>`,
      actionsHtml: UI.button("Stop", { kind: "danger-outline", icon: "stop", id: "chat-stop", hidden: true })
        + UI.button("Send", { icon: "send", iconOnly: true, id: "chat-send", title: "Send (⌘ Enter)" }),
    });
  const thread = document.getElementById("chat-thread"), area = document.getElementById("chat-text");
  const send = document.getElementById("chat-send"), halt = document.getElementById("chat-stop"), pick = document.getElementById("chat-model");
  let shown = 0, busy = false, steps = null;

  const weigh = () => {
    send.disabled = busy || !area.value.trim();
    send.classList.toggle("primary", !send.disabled);
  };
  const add = (html) => { thread.insertAdjacentHTML("beforeend", html); return thread.lastElementChild; };
  const show = (row) => {
    thread.querySelector(".empty")?.remove();
    if (row.who === "tool") { // what it read, folded away
      if (!steps) steps = add(`<details class="turn-more"><summary></summary><div></div></details>`);
      steps.querySelector("div").insertAdjacentHTML("beforeend", UI.message(row));
      steps.querySelector("summary").innerHTML = `${UI.icon("steps")} ${steps.querySelector("div").children.length} steps`;
      return;
    }
    steps = null;
    add(UI.message({ ...row, name: row.model || "" }));
    (row.jobs || []).forEach((job, n) => {
      const card = add(jobCard(job, `${row.at.replace(/\W/g, "")}-${n}`, FLOW_BUTTONS.map(([id, label]) => [id, label])));
      if (card.dataset.job) wireJob(card, job);
    });
  };
  const draw = (seen) => {
    const atEnd = window.innerHeight + window.scrollY >= document.body.scrollHeight - 120;
    seen.rows.forEach(show);
    shown = seen.total;
    busy = seen.status === "running";
    halt.hidden = !busy;
    document.getElementById("chat-live").textContent = busy ? "Answering…" : "";
    document.getElementById("chat-cost").textContent = seen.cost ? `$${seen.cost.toFixed(2)} so far` : "";
    weigh();
    if (atEnd && seen.rows.length) window.scrollTo(0, document.body.scrollHeight);
    if (busy) later(thread, refresh, 1500);
  };
  // one look at a time: two at once would both ask for the same messages and show them twice
  let looking = Promise.resolve();
  const refresh = () => (looking = looking.catch(() => {}).then(async () => draw(await api(`/api/chat?since=${shown}`))));

  area.value = sessionStorage.getItem(CHAT_DRAFT) || "";
  area.oninput = () => { sessionStorage.setItem(CHAT_DRAFT, area.value); weigh(); };
  pick.onchange = () => localStorage.setItem("keel-chat-model", pick.value);
  voiceButton(area, send);
  send.onclick = guard(async () => {
    if (send.disabled) return;
    const text = area.value;
    send.disabled = true;
    try {
      await api("/api/chat/send", { text, model: pick.value });
      area.value = "";
      sessionStorage.removeItem(CHAT_DRAFT);
      await refresh();
      window.scrollTo(0, document.body.scrollHeight);
    } finally { weigh(); }
  });
  halt.onclick = guard(async () => { await api("/api/chat/stop", {}); await refresh(); });
  sendOnEnter(area, send);
  stopVoice();
  draw(data);
  window.scrollTo(0, document.body.scrollHeight);
}
