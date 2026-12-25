"use strict";
// The Numbers page: what the work costs and where it goes wrong, counted by code, and a look at what could be better.
// Nothing is changed by looking: each suggestion waits for the owner's click.

const NUMBER_ABOUT = { keel: ["Keel itself", "info"], project: ["A project", "accent"], setup: ["Your setup", ""] };
const money = (n) => (n === null || n === undefined ? "–" : `$${Number(n).toFixed(2)}`);
const bigNumber = (n) => (n >= 1e9 ? `${(n / 1e9).toFixed(1)}B` : n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${Math.round(n / 1e3)}k` : String(n));

async function pageNumbers(days = "30") {
  clearTimeout(crewTimer);
  const data = await api(`/api/improve?days=${encodeURIComponent(days)}`);
  const now = data.crew, before = data.before, talk = data.sessions;
  const versus = (a, b, show = String) => (before.jobs && b !== null ? ` (before: ${show(b)})` : "");
  const suggestion = (look, s, i) => {
    const did = s.became.startsWith("todo:") ? `${UI.pill("In the backlog", "ok")}${UI.button("Start crew", { href: `#/crew/~backlog/${encodeURIComponent(s.became.slice(5))}` })}` : s.became ? UI.pill(s.became === "reported" ? "Report opened" : "Dismissed") : "";
    const at = { "data-look": look.id, "data-index": i };
    return `<div class="suggestion"><div class="row"><strong>${esc(s.title)}</strong>${UI.pill(...NUMBER_ABOUT[s.about])}${s.project ? UI.pill(s.project) : ""}${UI.pill({ S: "Small", M: "Medium", L: "Large" }[s.size])}</div>
      <p>${esc(s.do)}</p><p class="muted">${esc(s.why)}</p>${UI.details("What it stands on", `<ul>${s.evidence.map((e) => `<li>${esc(e)}</li>`).join("")}</ul>`)}
      <div class="row"><span class="spacer"></span>${did || `${UI.button("Dismiss", { "data-do": "dismiss", ...at })}${s.about === "keel" ? UI.button("Report to Keel", { "data-report": true, ...at }) : ""}${UI.button("Add to backlog", { kind: "primary", "data-do": "backlog", ...at })}`}</div></div>`;
  };
  const look = (l) => UI.section(`${l.at.slice(0, 16).replace("T", " ")} · ${l.by}${l.cost ? ` · ${money(l.cost)}` : ""}`) + (l.suggestions.length ? UI.card({ html: l.suggestions.map((s, i) => suggestion(l, s, i)).join("") }) : UI.empty("Nothing stood out."));
  main.innerHTML = UI.header({ title: "Numbers", lead: "What the work costs and where it goes wrong. The numbers are counted by code; only the suggestions come from a model.",
    actionsHtml: `<select id="numbers-days" aria-label="Period">${UI.options([["7", "Last 7 days"], ["30", "Last 30 days"], ["90", "Last 90 days"]], String(data.days))}</select>` })
    + UI.tiles([[money(now.cost), `spent by the crew${versus(now.cost, before.cost, money)}`], [`${now.finished} of ${now.jobs}`, "jobs finished", "ok"], [money(now.job_cost), `a finished job, in the middle${versus(now.job_cost, before.job_cost, money)}`, "info"], [now.failed + now.asked, `of ${now.turns} turns failed or asked`, now.failed ? "warn" : "ok"]])
    + `<div class="card look-card"><div class="row"><div><strong>What could be better?</strong><p class="muted">One question to Claude, with no tools: it reads these numbers, the failed turns and the logs, and suggests changes. At most ${money(data.most)}.</p></div><span class="spacer"></span>${UI.button("Another assistant", { id: "look-other" })}${UI.button(data.working.on ? "Looking…" : "Look now", { kind: "primary", id: "look-now", disabled: data.working.on })}</div>${data.working.error ? `<p class="bad-text">The last look gave nothing: ${esc(data.working.error)}</p>` : ""}</div>`
    + data.looks.map(look).join("")
    + (now.roles.length ? UI.section("The crew, by role") + UI.table(["Role", "Turns", "Not done", "Cost", "Minutes"], now.roles.map((r) => [esc(r.role), r.turns, r.not_done || "–", money(r.cost), r.minutes])) : "")
    + (now.dear.length ? UI.section("What cost most") + UI.table(["Job", "Cost"], now.dear.map((d) => [`<a href="#/crew/${encodeURIComponent(d.task)}">${esc(d.task)}</a>`, money(d.cost)])) : "")
    + UI.section("Your conversations with an agent") + UI.card({ html: UI.kv([["Sessions", esc(talk.sessions)], ["Your messages", esc(talk.prompts)], ["Read from cache", `${bigNumber(talk.cached_tokens)} tokens`], ["Read new", `${bigNumber(talk.input_tokens)} tokens`], ["Written", `${bigNumber(talk.output_tokens)} tokens`]]) + (data.findings.length ? `<ul>${data.findings.map((f) => `<li>${esc(f)}</li>`).join("")}</ul>` : "") })
    + (data.evals.length ? UI.section("The same task, done in different ways") + UI.table(["Task", "Way", "Passed", "Cost", "Minutes"], data.evals.map((e) => [esc(e.task), esc(e.way), `${esc(e.passed)} of ${esc(e.runs)}`, money(e.cost_usd), e.minutes === null ? "–" : esc(e.minutes)])) + (data.evals.some((e) => !e.enough) ? '<p class="muted">Fewer than five runs of a way are too few to conclude from.</p>' : "") : "");
  const redraw = () => pageNumbers(String(data.days));
  const act = (body) => api("/api/improve/act", body);
  const which = (b) => ({ look: b.dataset.look, index: Number(b.dataset.index) });
  document.getElementById("numbers-days").onchange = guard((e) => pageNumbers(e.target.value));
  const wait = () => { crewTimer = setTimeout(guard(async () => {
    const button = document.getElementById("look-now");
    if (!button) return; // another page now
    (await api("/api/improve/working")).on ? wait() : await redraw();
  }), 3000); };
  if (data.working.on) wait();
  document.getElementById("look-now").onclick = guard(async (e) => { e.target.disabled = true; e.target.textContent = "Looking…"; await act({ act: "look" }); wait(); });
  document.getElementById("look-other").onclick = guard(async () => {
    const { text } = await act({ act: "question" });
    const dialog = sheet(`<h3>Ask another assistant</h3><p>Copy the question into any assistant, then paste its answer here. It holds your project names and what failed: give it only to one you trust with that.</p>
      <textarea id="look-question" rows="7" readonly aria-label="The question">${esc(text)}</textarea><div class="row"><span class="spacer"></span>${UI.button("Copy", { id: "look-copy" })}</div>
      <label for="look-answer">Its answer</label><textarea id="look-answer" rows="6"></textarea><div class="row"><span class="spacer"></span>${UI.button("Cancel", { "data-no": true })}${UI.button("Read the answer", { kind: "primary", id: "look-take" })}</div>`);
    dialog.querySelector("#look-copy").onclick = guard(async () => { await navigator.clipboard.writeText(text); toast("Copied"); });
    dialog.querySelector("#look-take").onclick = guard(async () => { await act({ act: "take", answer: dialog.querySelector("#look-answer").value }); dialog.close(); await redraw(); });
  });
  on(main, "[data-do]", guard(async (b) => { await act({ act: b.dataset.do, ...which(b) }); toast(b.dataset.do === "backlog" ? "In the backlog" : "Dismissed"); await redraw(); }));
  on(main, "[data-report]", guard((b) => {
    const s = data.looks.find((l) => l.id === b.dataset.look).suggestions[Number(b.dataset.index)];
    const dialog = sheet(`<h3>Report to Keel</h3><p>Issues there are public. Take out anything about your own projects. The next page is GitHub's own form: nothing is sent until you press its button.</p>
      ${UI.field({ id: "report-title", label: "Title", value: s.title })}${UI.field({ id: "report-body", label: "Text", type: "textarea", value: `${s.do}\n\nWhy: ${s.why}`, rows: 9 })}<div id="report-wrong" class="bad-text"></div>
      <div class="row"><span class="spacer"></span>${UI.button("Cancel", { "data-no": true })}${UI.button("Open the form", { kind: "primary", id: "report-go" })}</div>`);
    dialog.querySelector("#report-go").onclick = guard(async () => {
      const said = await act({ act: "report", ...which(b), title: dialog.querySelector("#report-title").value, body: dialog.querySelector("#report-body").value });
      if (said.wrong.length) { dialog.querySelector("#report-wrong").textContent = `Not yet: ${said.wrong.join("; ")}.`; return; }
      window.open(said.link, "_blank", "noopener");
      dialog.close();
      await redraw();
    });
  }));
}
