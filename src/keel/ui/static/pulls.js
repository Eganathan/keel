"use strict";
// The Pull requests page: what is open for the tracked projects. Review starts an agent that only reads; Merge is the
// owner's own click, of the commit shown here and no other.

const CHECK_PILL = { passing: ["checks pass", "tone-ok"], failing: ["checks fail", "bad"], running: ["checks running", "tone-warn"], none: ["no checks", ""] };

async function pagePulls() {
  const blocked = (pr) => (pr.draft ? "It is a draft" : pr.mergeable === "conflict" ? "It has a conflict with the target branch" : "");
  const row = (repo, pr) => {
    const [checkText, checkTone] = CHECK_PILL[pr.checks] || CHECK_PILL.none;
    const pills = [pr.draft ? UI.pill("draft", "tone-off") : "", UI.pill(checkText, checkTone), pr.mergeable === "conflict" ? UI.pill("conflict", "bad") : "",
      pr.decision ? UI.pill(pr.decision, pr.decision === "approved" ? "tone-ok" : "tone-warn") : ""].join(" ");
    const why = blocked(pr);
    const at = { "data-repo": repo.repo, "data-number": pr.number };
    return `<div class="issue"><div class="issue-line">
      <div class="issue-what"><a href="${esc(safeUrl(pr.url) || "#")}" target="_blank" rel="noopener noreferrer">#${esc(pr.number)} ${esc(pr.title)}</a> ${pills}
        <div class="muted">${esc(pr.author)} · ${esc(pr.head)} → ${esc(pr.base)} · +${esc(pr.added)} −${esc(pr.removed)} in ${esc(pr.files)} file(s) · ${esc(pr.created.slice(0, 10))}</div></div>
      <div class="issue-acts">${repo.projects.length ? UI.button("Review", { "data-review-pr": true, ...at }) : ""}
      ${UI.button("Merge", { "data-merge-pr": true, ...at, ...(why ? { disabled: true, title: why } : {}) })}</div></div></div>`;
  };
  const wire = (list, view) => {
    const found = (button) => view.find(button.dataset.repo, button.dataset.number);
    on(list, "[data-review-pr]", guard(async (button) => {
      const [repo, pr] = found(button);
      button.disabled = true;
      try {
        const made = await api("/api/pulls/review", { repo: repo.repo, number: pr.number });
        told(made, "Review queued");
        location.hash = `#/crew/${made.id}`;
      } finally { button.disabled = false; }
    }));
    on(list, "[data-merge-pr]", guard(async (button) => {
      const [repo, pr] = found(button);
      const warn = pr.checks === "failing" || pr.checks === "running" ? `<p class="bad-text">Its ${CHECK_PILL[pr.checks][0]}.</p>` : "";
      const answer = await confirmDialog({
        title: `Merge #${pr.number} into ${pr.base}?`, confirm: "Merge", kind: "primary",
        bodyHtml: `“${esc(pr.title)}” by ${esc(pr.author)} goes into <code>${esc(pr.base)}</code> of <strong>${esc(repo.repo)}</strong>. This is not undone from here.`,
        extraHtml: `${warn}${UI.field({ id: "merge-method", label: "How", type: "select", optionsHtml: UI.options([["squash", "Squash into one commit"], ["merge", "Merge commit"], ["rebase", "Rebase"]]) })}`,
      });
      if (!answer) return;
      await api("/api/pulls/merge", { repo: repo.repo, number: pr.number, head: pr.sha, method: answer.choice });
      toast(`Merged #${pr.number}. Your folder is unchanged: pull when you want it.`);
      await view.again();
    }));
  };

  await hostPage({ kind: "pulls", title: "Pull requests", none: "No open pull requests.", row, wire,
    lead: "Open for your projects. A review reads the change and runs none of it. Merge merges on the host and leaves your folders as they are." });
}
