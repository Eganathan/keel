"use strict";
// The Issues page: what is open for the tracked projects. It copies nothing, so a closed issue is gone at
// the next read. Start crew only fills the Crew form: the owner reads the issue's words there before sending them.

// without an add-on for a git host there is nothing to read: say what to do instead
function noHost(title) {
  if (info.code) return false;
  main.innerHTML = UI.header({ title }) + UI.empty("Keel reads these through an add-on, such as GitHub.", UI.button("Choose an add-on", { kind: "primary", href: "#/addons" }));
  return true;
}

const lastRead = {}; // shown at once on the next visit, while it is read again

// a page that lists what is open, by repository: `row(repo, item)` draws one, `wire(list, view)` its buttons
async function hostPage({ kind, title, lead, none, row, wire }) {
  clearTimeout(crewTimer);
  if (noHost(title)) return;
  const view = { data: lastRead[kind] || (await api(`/api/${kind}`)) };
  main.innerHTML = UI.header({ title, lead, actionsHtml: `<span class="muted" id="host-when" role="status"></span>${UI.button("Refresh", { id: "host-refresh" })}` }) + `<div id="host-list"></div>`;
  const list = document.getElementById("host-list"), note = document.getElementById("host-when"), again = document.getElementById("host-refresh");
  const draw = () => {
    lastRead[kind] = view.data;
    const { fetched_at: at } = view.data;
    const repos = view.data.repos.filter((r) => !scope || r.projects.includes(scope));
    note.textContent = at ? `Read ${new Date(at * 1000).toLocaleTimeString()}` : "";
    list.innerHTML = repos.filter((r) => r.items.length || r.error).map((repo) => UI.section(`${repo.repo} (${repo.items.length})`)
      + (repo.error ? UI.card({ tone: "warn", html: `<p>Not read just now: ${esc(repo.error)}</p>` }) : "")
      + (repo.items.length ? UI.card({ html: repo.items.map((item) => row(repo, item)).join("") }) : "")).join("")
      || UI.empty(!at ? "Reading…" : repos.length ? none : scope ? `${scope} is not on a host your add-ons know.` : "None of your tracked projects is on a host your add-ons know.");
    wire(list, view);
  };
  // after something was done: what is known now, without asking the host again
  view.again = async () => { view.data = await api(`/api/${kind}`); draw(); await refreshState(); };
  view.find = (repoName, number) => {
    const repo = view.data.repos.find((r) => r.repo === repoName);
    return [repo, repo.items.find((item) => item.number === Number(number))];
  };
  const refresh = async () => {
    again.disabled = true;
    const over = loading();
    try {
      view.data = await api(`/api/${kind}/refresh`, {});
      if (!list.isConnected) return;
      draw();
      await refreshState(); // the sidebar's count
    } finally { again.disabled = false; over(); }
  };
  again.onclick = guard(refresh);
  draw();
  if (view.data.stale || Date.now() / 1000 - view.data.fetched_at > 300) refresh().catch((error) => list.isConnected && toast(error.message, true)); // the page is there meanwhile
}

async function pageIssues() {
  const row = (repo, issue) => `<div class="issue"><div class="issue-line">
      <div class="issue-what"><a href="${esc(safeUrl(issue.url) || "#")}" target="_blank" rel="noopener noreferrer">#${esc(issue.number)} ${esc(issue.title)}</a>
      ${issue.labels.map((l) => UI.pill(l)).join(" ")}<span class="muted">${esc(issue.author)} · ${esc(issue.created.slice(0, 10))}</span></div>
      <div class="issue-acts">${UI.button("Discussion", { "data-talk": true, "aria-expanded": "false", "data-repo": repo.repo, "data-number": issue.number })}
      ${issue.job ? UI.button("Start crew", { "data-repo": repo.repo, "data-issue": issue.number }) : ""}</div></div><div class="talk" hidden></div></div>`;

  // the issue's text and its comments, read when opened; what you type is sent only by Comment or Close
  const talk = async (view, box, repo, number) => {
    const seen = await api(`/api/issues/thread?repo=${encodeURIComponent(repo)}&number=${number}`);
    if (!box.isConnected) return;
    const said = (who, when, html) => `<div class="said"><div class="muted">${esc(who)}${when ? ` · ${esc(when.slice(0, 10))}` : ""}</div><div class="doc">${html}</div></div>`;
    box.innerHTML = `<div class="said"><div class="doc">${seen.html || '<p class="muted">No description.</p>'}</div></div>`
      + seen.comments.map((c) => said(c.author, c.created, c.html)).join("")
      + `<textarea rows="3" aria-label="Your comment on issue ${number}" placeholder="A comment, posted under your name"></textarea>
        <div class="row"><span class="spacer"></span>${UI.button("Close issue", { kind: "danger-outline", "data-shut": true })}${UI.button("Comment", { kind: "primary", "data-say": true })}</div>`;
    const area = box.querySelector("textarea"), say = box.querySelector("[data-say]"), shut = box.querySelector("[data-shut]");
    say.onclick = guard(async () => {
      if (!area.value.trim()) return;
      say.disabled = true;
      try {
        await api("/api/issues/comment", { repo, number, text: area.value });
        toast(`Comment posted on #${number}`);
        await talk(view, box, repo, number);
      } finally { say.disabled = false; }
    });
    shut.onclick = guard(async () => {
      const text = area.value.trim();
      const answer = await confirmDialog({
        title: `Close #${number}?`, confirm: "Close issue", kind: "primary",
        bodyHtml: `It is closed in <strong>${esc(repo)}</strong>.${text ? " What you typed is posted with it." : ""}`,
        extraHtml: UI.field({ id: "close-reason", label: "Why", type: "select", optionsHtml: UI.options([["completed", "Done"], ["not planned", "Not planned"]]) }),
      });
      if (!answer) return;
      await api("/api/issues/close", { repo, number, reason: answer.choice, text });
      toast(`Closed #${number}`);
      await view.again();
    });
  };

  const wire = (list, view) => {
    on(list, "[data-talk]", guard(async (button) => {
      const box = button.closest(".issue").querySelector(".talk");
      box.hidden = !box.hidden;
      button.setAttribute("aria-expanded", String(!box.hidden));
      if (box.hidden || box.innerHTML) return;
      box.innerHTML = '<p class="muted" role="status">Reading…</p>';
      try { await talk(view, box, button.dataset.repo, Number(button.dataset.number)); }
      catch (error) { box.innerHTML = ""; box.hidden = true; throw error; }
    }));
    on(list, "[data-issue]", guard(async (button) => {
      const [repo, issue] = view.find(button.dataset.repo, button.dataset.issue);
      if ((sessionStorage.getItem("keel-crew-draft") || "").trim()) {
        const yes = await confirmDialog({ title: "Replace what you typed?", bodyHtml: "The Crew form still holds a job you have not sent.", confirm: "Replace", kind: "primary" });
        if (!yes) return;
      }
      sessionStorage.setItem("keel-crew-draft", issue.job);
      localStorage.setItem("keel-crew-project", repo.projects[0]);
      location.hash = "#/crew";
    }));
  };

  await hostPage({ kind: "issues", title: "Issues", none: "No open issues.", row, wire,
    lead: "Open for your projects. Whoever opened an issue wrote its text: read it before you start a job on it." });
}
