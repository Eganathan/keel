"use strict";
// Hooks: what runs on its own, and when. One list, a switch each, a try that runs nothing, ready-made ones to add.

const HOOK_WHEN = {
  before_move: "Before an item moves",
  after_move: "After an item moves",
  after_add: "After an item is added",
  after_update: "After an item changes",
  session_start: "When a session's briefing is made",
  "claude:session_start": "When Claude Code starts",
  "claude:pre_tool_use": "Before Claude uses a tool",
  "claude:post_tool_use": "After Claude uses a tool",
  "claude:prompt_submit": "When you send a prompt",
  "claude:stop": "When Claude finishes",
  "claude:notification": "When Claude notifies you",
};
const hookWhen = (event) => HOOK_WHEN[event] || (event.startsWith("after_action:") ? `After ${event.slice(13)} runs` : event);
const hookOnly = (match) => match.map((m) => m.replace("=", " ").replace(/\|/g, " or ")).join(", ");
const times = (n, word = "time") => `${n} ${word}${n === 1 ? "" : "s"}`;

function hookRow(r) {
  const waits = r.status === "unapproved" || r.status === "changed";
  const [label, tone] = ACTION_STATUS[r.status] || [r.status, ""];
  const numbers = r.fired
    ? [`ran ${times(r.fired)}`, r.blocked ? `blocked ${r.blocked}` : "", r.failed ? `failed ${r.failed}` : "", `${r.average_ms} ms on average`].filter(Boolean).join(" · ")
    : "not run yet";
  const control = waits ? UI.button("Read and approve", { kind: "primary", "data-read": r.action })
    : r.status === "approved" || r.status === "off"
      ? `<label class="hook-switch"><input type="checkbox" role="switch" data-switch="${esc(r.action)}" ${r.status === "approved" ? "checked" : ""} aria-label="${esc(`${r.title} on`)}"> On</label>`
      : "";
  return `<div class="hook-row"><div class="hook-what"><span class="hook-when">${esc(hookWhen(r.event))}${r.match.length ? ` <span class="muted">(${esc(hookOnly(r.match))})</span>` : ""}</span>
      <strong>${esc(r.title)}</strong> ${r.status === "approved" ? "" : UI.pill(label, tone)}${r.mode === "block" ? UI.pill("can block", "warn") : ""}${r.average_ms > 1000 ? UI.pill("slow", "warn") : ""}
      <span class="muted">${esc(numbers)}</span></div>
    <div class="hook-acts">${UI.button("Try it", { "data-try": r.event, "data-of": r.action })}${control}</div></div>`;
}

const starterRow = (s) => `<div class="hook-row"><div class="hook-what"><strong>${esc(s.title)}</strong>
    <span class="muted">${esc(s.description)}</span><span class="muted">${esc(s.on.map(hookWhen).join(", "))}</span></div>
  <div class="hook-acts">${s.added ? UI.pill("Added", "ok") : UI.button("Add", { "data-starter": s.id })}</div></div>`;

async function pageHooks() {
  const data = await api("/api/hooks");
  const again = () => pageHooks();
  main.innerHTML = sectionTabs("hooks") + UI.header({ title: "Hooks", lead: "What runs on its own, and when. Each one is a script of yours that you have approved.", actionsHtml: UI.button(data.paused ? "Resume all" : "Pause all", { kind: data.paused ? "primary" : "", id: "hooks-pause" }) })
    + (data.paused ? UI.card({ tone: "warn", html: "<p>Paused on this machine, in every project: nothing below runs until you resume.</p>" }) : "")
    + (data.rows.length ? UI.card({ class: "library", html: data.rows.map(hookRow).join("") }) : UI.empty("Nothing runs on its own yet. Add a ready-made one below, or ask your agent for a hook."))
    + UI.section("Ready-made")
    + UI.card({ class: "library", html: data.starters.map(starterRow).join("") });

  document.getElementById("hooks-pause").onclick = guard(async () => {
    await api("/api/hooks/pause", { on: data.paused });
    toast(data.paused ? "Hooks run again" : "All hooks paused");
    await again();
  });
  main.querySelectorAll("[data-switch]").forEach((box) => (box.onchange = guard(async () => {
    try {
      await api("/api/actions/switch", { id: box.dataset.switch, on: box.checked });
      toast(box.checked ? "Switched on" : "Switched off");
    } finally { await again(); }
  })));
  on(main, "[data-read]", guard((b) => reviewHook(b.dataset.read, again)));
  on(main, "[data-try]", guard((b) => tryHook(b.dataset.try, b.dataset.of)));
  on(main, "[data-starter]", guard(async (b) => {
    b.disabled = true;
    try {
      const { id } = await api("/api/hooks/add", { id: b.dataset.starter });
      await again();
      await reviewHook(id, again);
    } finally { b.disabled = false; }
  }));
}

// the files as they are now; approving covers exactly what is shown (the server checks the hash)
async function reviewHook(id, again) {
  const one = await api(`/api/actions/one?id=${encodeURIComponent(id)}`);
  const dialog = sheet(`<div class="row"><h3>${esc(one.title)}</h3><span class="spacer"></span>${UI.button("Not now", { "data-no": true })}</div>
    <p class="muted">${esc(one.description)} It runs on your machine with your permissions, only as the files below.</p>
    <pre class="sheet-body">${esc(one.review || one.problem || "")}</pre>
    <div class="row"><span class="spacer"></span>${one.sha && !one.approved ? UI.button("I have read it: approve", { kind: "primary", "data-approve": true }) : ""}</div>`);
  on(dialog, "[data-approve]", guard(async () => {
    await api("/api/actions/approve", { id, sha: one.sha });
    toast("Approved");
    dialog.close();
    await again();
  }));
}

async function tryHook(event, id) {
  const found = await api(`/api/hooks/test?event=${encodeURIComponent(event)}`);
  const mine = found.actions.find((a) => a.action === id);
  const said = !mine ? "It does not listen to this event."
    : mine.would_run ? `It would run${mine.may_block ? ", and may block" : ""}.` : `It would not run: ${mine.why_not}.`;
  sheet(`<div class="row"><h3>${esc(hookWhen(event))}</h3><span class="spacer"></span>${UI.button("Close", { "data-no": true })}</div>
    <p><strong>${esc(said)}</strong></p><p class="muted">With this sample. Nothing was run or changed.</p>
    <pre>${esc(JSON.stringify(found.sample, null, 2))}</pre>`);
}
