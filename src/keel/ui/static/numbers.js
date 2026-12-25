"use strict";
// The Numbers page: what the work costs and where it goes wrong, counted by code, and a look at what could be better.
// Nothing is changed by looking: each suggestion waits for the owner's click.

const NUMBER_ABOUT = { keel: ["Keel itself", "info"], project: ["A project", "accent"], setup: ["Your setup", ""] };
const money = (n) => (n === null || n === undefined ? "–" : `$${Number(n).toFixed(2)}`);
const bigNumber = (n) => (n >= 1e9 ? `${(n / 1e9).toFixed(1)}B` : n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${Math.round(n / 1e3)}k` : String(n));

// a finished job done again in copies of the project, and what each way came to
function compareHtml(data) {
  const now = data.running;
  const row = (e) => [esc(e.task), esc(e.way), `${esc(e.passed)} of ${esc(e.runs)}`, money(e.cost_usd), e.minutes === null ? "–" : esc(e.minutes)];
  return `<p class="muted">Pick a finished job. Agents do it again from the same starting point, in copies, and the job's own tests say who got it right. They never see those tests.</p>`
    + (data.evals.length ? UI.table(["Task", "Way", "Passed", "Cost", "Minutes"], data.evals.map(row)) + (data.evals.some((e) => !e.enough) ? '<p class="muted">Fewer than five runs of a way are too few to conclude from.</p>' : "") : "")
    + `<pre id="eval-said" ${now.said.length ? "" : "hidden"}>${esc(now.said.join("\n"))}</pre><div class="row"><span class="spacer"></span>${now.on ? UI.button("Stop", { kind: "danger-outline", id: "eval-stop" }) : UI.button("Compare a job", { kind: data.looks.length ? "primary" : "", id: "eval-new", disabled: !data.again.length })}</div>${data.again.length ? "" : '<p class="muted">Nothing to compare yet: it needs a finished job that committed something.</p>'}`;
}

function askCompare(jobs, run) {
  const ways = [["plain:sonnet", "Plain Claude, one session", true], ["quick:sonnet", "Crew: worker, then QA", true], ["full:sonnet", "Crew: planner, worker, QA", false], ["auto", "Crew: the manager decides, its own models", false]];
  const dialog = sheet(`<h3>Compare a job</h3>${UI.field({ id: "eval-job", label: "The job", type: "select", optionsHtml: UI.options(jobs.map((j) => [j.id, `${j.project}: ${j.title}`])) })}
    <fieldset><legend>Ways</legend>${ways.map(([id, label, on]) => `<label class="check"><input type="checkbox" value="${id}" ${on ? "checked" : ""}> ${esc(label)}</label>`).join("")}</fieldset>
    <div class="row"><label>Times each <select id="eval-times">${UI.options([1, 2, 3, 5].map((n) => [n, n]), 1)}</select></label><label>Most for a run <select id="eval-budget">${UI.options([1, 2, 5, 10].map((n) => [n, `$${n}`]), 2)}</select></label></div>
    <p id="eval-most" role="status"></p><div class="row"><span class="spacer"></span>${UI.button("Cancel", { "data-no": true })}${UI.button("Run", { kind: "primary", id: "eval-go" })}</div>`);
  const read = () => ({ job: dialog.querySelector("#eval-job").value, ways: [...dialog.querySelectorAll("input:checked")].map((x) => x.value), times: Number(dialog.querySelector("#eval-times").value), budget: Number(dialog.querySelector("#eval-budget").value) });
  const say = () => {
    const r = read();
    dialog.querySelector("#eval-most").textContent = r.ways.length < 2 ? "Choose at least two ways." : `At most about $${r.ways.length * r.times * r.budget}. The agents run on this computer, as you, in copies of the project.`;
    dialog.querySelector("#eval-go").disabled = r.ways.length < 2;
  };
  dialog.onchange = say;
  say();
  dialog.querySelector("#eval-go").onclick = guard(async () => { await run(read()); dialog.close(); });
}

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
    + UI.section("Is it worth it? The same job, done in different ways") + UI.card({ html: compareHtml(data) });
  const redraw = () => pageNumbers(String(data.days));
  const act = (body) => api("/api/improve/act", body);
  const which = (b) => ({ look: b.dataset.look, index: Number(b.dataset.index) });
  document.getElementById("numbers-days").onchange = guard((e) => pageNumbers(e.target.value));
  const wait = () => { crewTimer = setTimeout(guard(async () => {
    const button = document.getElementById("look-now");
    if (!button) return; // another page now
    const now = await api("/api/improve/working");
    const said = document.getElementById("eval-said");
    if (said) { said.hidden = !now.eval.said.length; said.textContent = now.eval.said.join("\n"); }
    now.on || now.eval.on ? wait() : await redraw();
  }), 3000); };
  if (data.working.on || data.running.on) wait();
  const compare = document.getElementById("eval-new"), halt = document.getElementById("eval-stop");
  if (compare) compare.onclick = guard(() => askCompare(data.again, async (body) => { await act({ act: "eval", ...body }); toast("Comparing"); await redraw(); }));
  if (halt) halt.onclick = guard(async () => { await act({ act: "eval-stop" }); await redraw(); });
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
