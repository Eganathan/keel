"use strict";
// The Issues page: what is open on GitHub for the tracked projects. It copies nothing, so a closed issue is gone at
// the next read. Start crew only fills the Crew form: the owner reads the issue's words there before sending them.

async function pageIssues() {
  clearTimeout(crewTimer);
  let data = await api("/api/issues");
  main.innerHTML = UI.header({
    title: "Issues", lead: "Open on GitHub for your projects. Whoever opened an issue wrote its text: read it before you start a job on it.",
    actionsHtml: `<span class="muted" id="issues-when" role="status"></span>${UI.button("Refresh", { id: "issues-refresh" })}`,
  }) + `<div id="issues-list"></div>`;
  const list = document.getElementById("issues-list"), note = document.getElementById("issues-when"), again = document.getElementById("issues-refresh");

  const row = (repo, issue) => `<div class="row issue">
      <a href="${esc(safeUrl(issue.url) || "#")}" target="_blank" rel="noopener noreferrer">#${esc(issue.number)} ${esc(issue.title)}</a>
      ${issue.labels.map((l) => UI.pill(l)).join(" ")}<span class="muted">${esc(issue.author)} · ${esc(issue.created.slice(0, 10))}</span>
      <span class="spacer"></span>${issue.job ? UI.button("Start crew", { "data-repo": repo.repo, "data-issue": issue.number }) : ""}</div>`;

  const draw = () => {
    const shown = data.repos.filter((r) => r.issues.length || r.error);
    note.textContent = data.fetched_at ? `Read ${new Date(data.fetched_at * 1000).toLocaleTimeString()}` : "";
    list.innerHTML = shown.map((repo) => UI.section(`${repo.repo} (${repo.issues.length})`)
      + (repo.error ? UI.card({ tone: "warn", html: `<p>Not read just now: ${esc(repo.error)}</p>` }) : "")
      + (repo.issues.length ? UI.card({ html: repo.issues.map((i) => row(repo, i)).join("") }) : "")).join("")
      || UI.empty(!data.fetched_at ? "Reading GitHub…" : data.repos.length ? "No open issues." : "None of your tracked projects has a GitHub repository.");
    on(list, "[data-issue]", guard(async (button) => {
      const repo = data.repos.find((r) => r.repo === button.dataset.repo);
      const issue = repo.issues.find((i) => String(i.number) === button.dataset.issue);
      if ((sessionStorage.getItem("keel-crew-draft") || "").trim()) {
        const yes = await confirmDialog({ title: "Replace what you typed?", bodyHtml: "The Crew form still holds a job you have not sent.", confirm: "Replace", kind: "primary" });
        if (!yes) return;
      }
      sessionStorage.setItem("keel-crew-draft", issue.job);
      localStorage.setItem("keel-crew-project", repo.projects[0]);
      location.hash = "#/crew";
    }));
  };

  const refresh = async () => {
    again.disabled = true;
    try {
      data = await api("/api/issues/refresh", {});
      if (!list.isConnected) return;
      draw();
      await refreshState(); // the sidebar's count
    } finally { again.disabled = false; }
  };
  again.onclick = guard(refresh);
  draw();
  if (data.stale) await refresh();
}
