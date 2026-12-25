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

  const row = (repo, issue) => `<div class="issue"><div class="issue-line">
      <div class="issue-what"><a href="${esc(safeUrl(issue.url) || "#")}" target="_blank" rel="noopener noreferrer">#${esc(issue.number)} ${esc(issue.title)}</a>
      ${issue.labels.map((l) => UI.pill(l)).join(" ")}<span class="muted">${esc(issue.author)} · ${esc(issue.created.slice(0, 10))}</span></div>
      <div class="issue-acts">${UI.button("Discussion", { "data-talk": true, "aria-expanded": "false", "data-repo": repo.repo, "data-number": issue.number })}
      ${issue.job ? UI.button("Start crew", { "data-repo": repo.repo, "data-issue": issue.number }) : ""}</div></div><div class="talk" hidden></div></div>`;

  // the issue's text and its comments, read when opened; what you type is sent only by Comment or Close
  const talk = async (box, repo, number) => {
    const seen = await api(`/api/issues/thread?repo=${encodeURIComponent(repo)}&number=${number}`);
    if (!box.isConnected) return;
    const said = (who, when, html) => `<div class="said"><div class="muted">${esc(who)}${when ? ` · ${esc(when.slice(0, 10))}` : ""}</div><div class="doc">${html}</div></div>`;
    box.innerHTML = `<div class="said"><div class="doc">${seen.html || '<p class="muted">No description.</p>'}</div></div>`
      + seen.comments.map((c) => said(c.author, c.created, c.html)).join("")
      + `<textarea rows="3" aria-label="Your comment on issue ${number}" placeholder="A comment, posted on GitHub under your name"></textarea>
        <div class="row"><span class="spacer"></span>${UI.button("Close issue", { kind: "danger-outline", "data-shut": true })}${UI.button("Comment", { kind: "primary", "data-say": true })}</div>`;
    const area = box.querySelector("textarea"), say = box.querySelector("[data-say]"), shut = box.querySelector("[data-shut]");
    say.onclick = guard(async () => {
      if (!area.value.trim()) return;
      say.disabled = true;
      try {
        await api("/api/issues/comment", { repo, number, text: area.value });
        toast(`Comment posted on #${number}`);
        await talk(box, repo, number);
      } finally { say.disabled = false; }
    });
    shut.onclick = guard(async () => {
      const text = area.value.trim();
      const answer = await confirmDialog({
        title: `Close #${number}?`, confirm: "Close issue", kind: "primary",
        bodyHtml: `It is closed on GitHub in <strong>${esc(repo)}</strong>.${text ? " What you typed is posted with it." : ""}`,
        extraHtml: UI.field({ id: "close-reason", label: "Why", type: "select", optionsHtml: UI.options([["completed", "Done"], ["not planned", "Not planned"]]) }),
      });
      if (!answer) return;
      await api("/api/issues/close", { repo, number, reason: answer.choice, text });
      toast(`Closed #${number}`);
      data = await api("/api/issues");
      draw();
      await refreshState();
    });
  };

  const draw = () => {
    const shown = data.repos.filter((r) => r.items.length || r.error);
    note.textContent = data.fetched_at ? `Read ${new Date(data.fetched_at * 1000).toLocaleTimeString()}` : "";
    list.innerHTML = shown.map((repo) => UI.section(`${repo.repo} (${repo.items.length})`)
      + (repo.error ? UI.card({ tone: "warn", html: `<p>Not read just now: ${esc(repo.error)}</p>` }) : "")
      + (repo.items.length ? UI.card({ html: repo.items.map((i) => row(repo, i)).join("") }) : "")).join("")
      || UI.empty(!data.fetched_at ? "Reading GitHub…" : data.repos.length ? "No open issues." : "None of your tracked projects has a GitHub repository.");
    on(list, "[data-talk]", guard(async (button) => {
      const box = button.closest(".issue").querySelector(".talk");
      box.hidden = !box.hidden;
      button.setAttribute("aria-expanded", String(!box.hidden));
      if (box.hidden || box.innerHTML) return;
      box.innerHTML = '<p class="muted" role="status">Reading…</p>';
      try { await talk(box, button.dataset.repo, Number(button.dataset.number)); }
      catch (error) { box.innerHTML = ""; box.hidden = true; throw error; }
    }));
    on(list, "[data-issue]", guard(async (button) => {
      const repo = data.repos.find((r) => r.repo === button.dataset.repo);
      const issue = repo.items.find((i) => String(i.number) === button.dataset.issue);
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
