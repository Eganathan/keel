"use strict";
// The Modes page: built-in, your own and forked modes; the diff when a built-in changed; and the proposals agents
// made, which only a person's click makes active. Loaded after app.js's helpers (api, main, UI, on, guard, toast).

const SOURCE_TONE = { builtin: "", yours: "ok", forked: "info" };
const SOURCE_TEXT = { builtin: "built-in", yours: "yours", forked: "forked" };

function modeRow(m) {
  const pills = UI.pill(SOURCE_TEXT[m.source], SOURCE_TONE[m.source])
    + (m.changed ? ` ${UI.pill("built-in changed", "warn")}` : "")
    + (m.limits !== null ? ` ${UI.pill(m.tier === "read" ? "read-only" : `${m.limits} tools`, "")}` : "");
  return { cells: [`<a href="#/modes/${encodeURIComponent(m.id)}"><strong>${esc(m.id)}</strong></a>`, esc(m.title), pills, esc(m.description)], "data-mode": m.id };
}

function proposalCard(d) {
  return UI.card({
    tone: "warn",
    title: `Proposed: ${d.title}`,
    "data-draft": d.id,
    html: `<p>${esc(d.description)}</p><p class="muted">Proposed by ${esc(d.proposed_by || "an agent")} as <code>${esc(d.id)}</code>${d.replaces ? "; approving replaces your file of that name (the old one is kept in .keel/modes/.history)" : ""}. It is not active until you approve it.</p>`
      + `<div class="row">${UI.button("Approve", { kind: "primary", "data-approve": d.id })}${UI.button("Edit", { "data-edit": d.id })}${UI.button("Reject", { kind: "danger-outline", "data-reject": d.id })}</div>`,
  });
}

async function syncDialog() {
  const preview = await api("/api/modes/sync", {});
  const rows = preview.results.map((r) => [`<code>${esc(r.path)}</code>`, esc(r.action)]);
  const writable = preview.results.some((r) => /^would (create|update)/.test(r.action));
  const answer = await confirmDialog({
    title: "Generate commands and the AGENTS.md section",
    bodyHtml: `This writes only files Keel generated, or new ones. A file you wrote is skipped, never overwritten.${UI.table(["File", "What happens"], rows)}`,
    confirm: writable ? "Write files" : "Nothing to write",
    kind: "primary",
  });
  if (!answer || !writable) return;
  const done = await api("/api/modes/sync", { write: true });
  toast(`${done.results.filter((r) => /^(created|updated)/.test(r.action)).length} file(s) written`);
  await pageModes();
}

async function pageModes(id, asDraft) {
  if (id) return pageMode(id, asDraft);
  const data = await api("/api/modes");
  main.innerHTML = sectionTabs("modes") + UI.header({
    title: "Modes",
    leadHtml: '<p class="lead">Ways of working your agents follow: plan, review, audit and more. The built-in ones are common-practice starting points, not a certified standard; fork one to change it, or write your own. Your files always win, and Keel never rewrites or deletes them.</p>',
    actionsHtml: UI.button("New mode", { "data-new": true }) + " " + UI.button("Generate commands…", { kind: "primary", "data-sync": true }),
  })
    + (data.drafts.length ? UI.section(`Waiting for your approval (${data.drafts.length})`) + data.drafts.map(proposalCard).join("") : "")
    + UI.section("All modes")
    + UI.table(["Id", "Title", "", "When to use it"], data.modes.map(modeRow))
    + (data.problems.length ? UI.card({ tone: "warn", title: "Files Keel could not read", html: `<ul>${data.problems.map((p) => `<li><code>${esc(p.id)}.md</code>: ${esc(p.message)}</li>`).join("")}</ul><p class="muted">The built-in of that name, if any, stays in use until the file is fixed.</p>` }) : "");
  on(main, "[data-sync]", guard(syncDialog));
  on(main, "[data-new]", guard(async () => {
    const name = (prompt("A short id for the new mode (lowercase letters, digits, dashes)") || "").trim();
    if (!name) return;
    await api("/api/modes/new", { id: name });
    location.hash = `#/modes/${encodeURIComponent(name)}`;
  }));
  on(main, "[data-approve]", guard(async (b) => {
    await api("/api/modes/approve", { id: b.dataset.approve });
    toast("Approved: the mode is active"); await pageModes();
  }));
  on(main, "[data-edit]", (b) => { location.hash = `#/modes/${encodeURIComponent(b.dataset.edit)}/draft`; });
  on(main, "[data-reject]", guard(async (b) => {
    if (!(await confirmDialog({ title: "Reject this proposal?", bodyHtml: "It is set aside (kept in .keel/modes/.drafts/.rejected), not activated.", confirm: "Reject" }))) return;
    await api("/api/modes/reject", { id: b.dataset.reject });
    toast("Proposal rejected"); await pageModes();
  }));
}

async function pageMode(id, asDraft) {
  const m = await api(`/api/modes/one?id=${encodeURIComponent(id)}${asDraft ? "&draft=1" : ""}`);
  const lead = m.draft ? `Proposed by an agent. Edit it if you like, then approve; nothing is active until you do.` : m.source === "builtin" ? "Built into Keel, so a new release can improve it. Fork it to make your own copy." : m.source === "forked" ? `A fork of the built-in (${m.based_on}). It is yours: Keel never rewrites it.` : "Your own mode: a file in .keel/modes/.";
  const actions = m.draft
    ? UI.button("Approve", { kind: "primary", "data-approve": true }) + " " + UI.button("Reject", { kind: "danger-outline", "data-reject": true })
    : m.source === "builtin" ? UI.button("Fork to edit", { kind: "primary", "data-fork": true })
    : UI.button("Save", { kind: "primary", "data-save": true });
  const limits = m.allowed_tools ? `<p>${UI.pill(m.tier === "read" ? "read-only" : "limited", "warn")} This mode only lets an agent use: ${m.allowed_tools.map((t) => `<code>${esc(t)}</code>`).join(" ") || "no Keel tools"}. A mode can narrow what an agent does, never widen it.</p>` : "";
  const changed = m.changed
    ? UI.card({ tone: "warn", title: "The built-in changed since you forked it", html: `<pre>${esc(m.diff)}</pre><div class="row">${UI.button("Keep mine", { "data-keep": true })}${UI.button("Adopt the built-in", { kind: "danger-outline", "data-adopt": true })}</div><p class="muted">Adopting replaces your file; your old one is kept in .keel/modes/.history.</p>` })
    : m.source === "forked" && m.diff ? UI.details("How yours differs from the built-in", `<pre>${esc(m.diff)}</pre>`) : "";
  const against = m.draft && m.current ? UI.details("The file it would replace", `<pre>${esc(m.current)}</pre>`) : "";
  main.innerHTML = UI.back("#/modes", "All modes")
    + UI.header({ title: m.title, badgeHtml: UI.pill(m.draft ? "proposal" : SOURCE_TEXT[m.source], m.draft ? "warn" : SOURCE_TONE[m.source]), lead, actionsHtml: actions })
    + limits + changed + against
    + (m.editable
      ? UI.field({ id: "mode-text", label: "The mode file (frontmatter, then the instructions)", type: "textarea", value: m.text, rows: 22 })
      : `<pre>${esc(m.text)}</pre>`);
  const text = () => document.getElementById("mode-text").value;
  on(main, "[data-fork]", guard(async () => { await api("/api/modes/fork", { id }); toast("Forked: it is yours now"); await pageMode(id); }));
  on(main, "[data-save]", guard(async () => { await api("/api/modes/save", { id, text: text() }); toast("Saved"); await pageMode(id); }));
  on(main, "[data-keep]", guard(async () => { await api("/api/modes/keep", { id }); toast("Kept yours"); await pageMode(id); }));
  on(main, "[data-adopt]", guard(async () => {
    if (!(await confirmDialog({ title: "Adopt the built-in?", bodyHtml: "Your file is replaced by the current built-in. Your old one is kept in .keel/modes/.history.", confirm: "Adopt" }))) return;
    await api("/api/modes/adopt", { id }); toast("Adopted"); await pageMode(id);
  }));
  on(main, "[data-approve]", guard(async () => { await api("/api/modes/approve", { id, text: text() }); toast("Approved: the mode is active"); location.hash = `#/modes/${encodeURIComponent(id)}`; }));
  on(main, "[data-reject]", guard(async () => { await api("/api/modes/reject", { id }); toast("Proposal rejected"); location.hash = "#/modes"; }));
}
