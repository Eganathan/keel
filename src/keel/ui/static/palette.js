"use strict";
// One box to reach anything: pages, things to do, jobs that need you, items and projects. It opens with Cmd or Ctrl
// and K, with / or from the top bar. What is already loaded is filtered as you type; the search of the workspace
// follows after a short pause. The highlighted entry is shown beside the list, without leaving the page.

// what each page is for, in the words someone would look for it with
const PAGE_ABOUT = {
  home: "What needs you, what is running and what finished", chat: "Talk to an agent about the whole workspace",
  crew: "Jobs for agents: give one, follow it, answer it", "crew/~roles": "What each role does, its model, and the commands agents are allowed to run",
  issues: "Open issues of your projects", pulls: "Open pull requests of your projects",
  library: "What your agents follow on a job", modes: "How an agent works: plan, build, review", "tool-lists": "The tools an agent can find",
  numbers: "What the work costs, what failed, and what could be better",
  settings: "Everything you can set, in one place",
  addons: "Connect GitHub, Discord and other programs", connectors: "Send messages and reports to Telegram, Cliq or email", phone: "Open Keel on your phone",
  extensions: "Messages and permission buttons in Telegram while you are away", reports: "PDF reports",
  secrets: "Tokens, passwords and keys: where each one is kept", // words about a page: secret-scan: allow
  controls: "Actions you can run, and what is running", hooks: "Run something by itself when something happens", links: "The links pinned in the sidebar",
  setup: "Set up agents, projects and where the workspace lives; the health check", import: "Bring in a checklist or a folder of documents", help: "How Keel works",
};
const PALETTE_GROUPS = ["Jobs that need you", "Do", "Go to", "Items", "Projects", "Other jobs"];
const PALETTE_CAP = { Items: 12, Projects: 8, "Other jobs": 6 }; // rows shown of a group while searching
const ON_MAC = /Mac|iPhone|iPad/.test(navigator.platform);

let palette = null; // the open dialog
let paletteCrew = { tasks: [], backlog: [] }; // from the last time it was open, so it starts full

// go to a page, then do something with a part of it, once that part is drawn
function goThen(hash, selector, then) {
  if (location.hash !== hash) location.hash = hash;
  let left = 100;
  const look = () => {
    const el = main.classList.contains("loading") ? null : document.querySelector(selector);
    if (el) then(el);
    else if (--left) setTimeout(look, 60);
  };
  setTimeout(look, 60);
}

// the Crew form with these words in it. What was already written there stays, above them
function askCrew(words = "") {
  const draft = sessionStorage.getItem("keel-crew-draft") || "";
  const text = words && draft.trim() && draft.trim() !== words ? `${draft.trimEnd()}\n${words}` : words || draft;
  sessionStorage.setItem("keel-crew-draft", text);
  goThen(L("crew"), "#crew-prompt", (area) => {
    area.value = text;
    area.dispatchEvent(new Event("input"));
    area.focus();
    area.setSelectionRange(text.length, text.length);
  });
}

const newTodo = (title) => goThen(L("new/todos"), "#item-form #title", (box) => {
  box.value = title;
  box.dispatchEvent(new Event("input"));
  box.focus();
});

// -- what can be done to a job without opening it (Home and the preview use the same buttons) --------------------

const JOB_NEEDS = ["broke", "approval", "waiting", "held", "done"];
const jobStatus = (t) => (t.broke ? "broke" : t.status);
const needsYou = (t) => JOB_NEEDS.includes(jobStatus(t));

// the one thing the job waits for, as [act, label]
function jobAct(t) {
  const status = jobStatus(t), asks = t.permit && t.permit.commands.length;
  if (status === "approval") return asks ? ["permit", "Approve and allow"] : ["approve", t.held_back ? "Another round" : "Approve"];
  if (status === "waiting") return asks ? ["permit", "Allow and go on"] : ["answer", "Answer"];
  if (status === "done" && t.state === "testing") return ["accept", "Accept"];
  if (status === "broke") return ["run", "Restart"];
  if (status === "held") return ["run", "Start"];
  return null;
}

const jobAsks = (t) => (t.permit && t.permit.commands.length ? `<div class="permit"><strong>It asks to run</strong>${t.permit.commands.map((c) => `<code>${esc(c)}</code>`).join("")}</div>` : "");
const jobFacts = (t) => [esc(t.project), t.at ? day(t.at) : "", t.seconds ? took(t.seconds) : "", t.cost ? `$${t.cost.toFixed(2)}` : ""].filter(Boolean).join(" · ");
const jobButton = (t) => { const act = jobAct(t); return act ? UI.button(act[1], { kind: jobStatus(t) === "held" ? "" : "primary", "data-job": t.id, "data-act": act[0] }) : ""; };

async function doJob(t, act) {
  const said = {
    approve: ["/api/crew/approve", { id: t.id, kind: t.asks_team ? t.kind : "" }, "Approved"],
    permit: ["/api/crew/permit", { id: t.id, commands: t.permit ? t.permit.commands : [] }, "Allowed"],
    accept: ["/api/crew/accept", { id: t.id }, "Accepted"],
    run: ["/api/crew/run", { id: t.id }, "Started"],
  }[act];
  if (act === "answer") {
    const text = await askText({ title: t.title, label: t.question || "Your answer", confirm: "Send" });
    if (!text) return false;
    told(await api("/api/crew/say", { id: t.id, text }), "Sent");
    return true;
  }
  const result = await api(said[0], said[1]);
  if (result.started === undefined) toast(said[2]); else told(result, said[2]);
  return true;
}

// `tasks` is asked for at the click: the list may have been read again since
const wireJobs = (root, tasks, done) => on(root, "[data-job]", guard(async (b) => {
  const t = tasks().find((one) => one.id === b.dataset.job);
  if (!t) return;
  b.disabled = true;
  try { if (await doJob(t, b.dataset.act)) await done(); } finally { b.disabled = false; }
}));

// -- the entries -------------------------------------------------------------------------------------------------

function palettePages() {
  const page = (path, title, hash = `#/${path}`) => ({ key: `page:${path}`, group: "Go to", title, about: PAGE_ABOUT[path] || "", hash });
  const tabs = (section, before) => SECTION_TABS[section].map(([path, label]) => page(path, path === section ? before : `${before}: ${label}`));
  return [
    page("home", "Home"), page("crew", "Crew", L("crew")), page("chat", "Chat"),
    ...(info.code || info.issues ? [page("issues", "Issues")] : []), ...(info.code || info.pulls ? [page("pulls", "Pull requests")] : []),
    page("numbers", "Numbers"), ...tabs("library", "Library"), page("crew/~roles", "Crew: Roles and platforms"), ...tabs("settings", "Settings"),
    ...(info.collections || []).filter((c) => !OWN_SECTION.includes(c.id)).map((c) => ({ key: `page:c/${c.id}`, group: "Go to", title: c.title, about: c.description || "", hash: L(`c/${c.id}`) })),
    page("help", "Help"),
  ];
}

function paletteDeeds(typed) {
  const deed = (key, title, about, run) => ({ key: `do:${key}`, group: "Do", title, about, run });
  const words = typed.split(/\s+/).length > 1;
  return [
    deed("job", "Give the crew a job", "Say what should be done and an agent starts on it when you send it", () => askCrew()),
    ...(metaOf("todos") ? [deed("todo", "New todo", "Write something down to do later", () => newTodo(""))] : []),
    deed("look", "Look what could be better", "One question to a model about your numbers and failures; you press the button", () => goThen("#/numbers", "#look-now", (b) => b.focus())),
    deed("skill", "Add a skill", "Or a spec or resource for your agents to follow, from an address or written here", () => goThen("#/library", "#library-add", (b) => b.click())),
    deed("addon", "Add an add-on", "Connect another program from a folder or a git address", () => goThen("#/addons", "#addon-add", (b) => b.click())),
    deed("allow", "Allow commands", "What agents may run in each project: permissions, approve all", () => goThen(L("crew/~roles"), "#platforms .permit-all", (row) => { row.scrollIntoView({ block: "center" }); row.querySelector("button")?.focus({ preventScroll: true }); })),
    deed("folder", "Track a folder as a project", "Pick folders for Keel to follow", () => document.getElementById("add-project")?.click()),
    // what was typed can itself be the job or the todo; these come last, or first when nothing else matches
    ...(words ? [{ ...deed("job-typed", `Give the crew this job: “${typed}”`, "Opens the Crew form with these words", () => askCrew(typed)), always: true }] : []),
    ...(words && metaOf("todos") ? [{ ...deed("todo-typed", `New todo: “${typed}”`, "Opens the form with this title", () => newTodo(typed)), always: true }] : []),
  ];
}

const paletteJob = (t) => ({ key: `todos/${t.id}`, group: needsYou(t) ? "Jobs that need you" : "Other jobs", title: t.title, about: t.project, job: t, hash: `#/crew/${encodeURIComponent(t.id)}` });
const paletteItem = (i) => ({ key: `${i.collection}/${i.id}`, group: "Items", title: i.title, about: i.about || "", item: [i.collection, i.id], hash: `${L("c/")}${i.collection}/${encodeURIComponent(i.id)}` });

function paletteEntries(typed, hits) {
  const jobs = paletteCrew.tasks.map(paletteJob);
  const projects = (info.projects || []).filter((p) => p.state === "tracked").map((p) => ({ key: `projects/${p.id}`, group: "Projects", title: p.id, about: p.path || "", item: ["projects", p.id], hash: `#/p/${encodeURIComponent(p.id)}/home` }));
  const known = [...jobs, ...paletteDeeds(typed), ...palettePages(), ...projects];
  if (!typed) return known.filter((e) => e.group !== "Other jobs");
  const backlog = paletteCrew.backlog.map((b) => paletteItem({ collection: "todos", id: b.name, title: b.title, about: b.project }));
  const words = typed.toLowerCase().split(/\s+/);
  const score = (e) => {
    let total = 0;
    const title = e.title.toLowerCase(), about = e.about.toLowerCase();
    for (const word of words) {
      const at = title.indexOf(word);
      const one = at === 0 ? 4 : at > 0 && /\W/.test(title[at - 1]) ? 3 : at > 0 ? 2 : about.includes(word) ? 1 : 0;
      if (!one) return 0;
      total += one;
    }
    return total / words.length;
  };
  const found = [...known, ...backlog].map((e) => ({ ...e, score: e.always ? 0.5 : score(e) })).filter((e) => e.score).sort((a, b) => b.score - a.score);
  // the search of the workspace adds to its own group only, so nothing above it moves when the answer comes
  const seen = new Set(found.map((e) => e.key));
  const more = hits.map((h) => paletteItem({ ...h, about: (metaOf(h.collection) || { title: h.collection }).title })).filter((e) => !seen.has(e.key));
  const best = (group) => Math.max(0, ...found.filter((e) => e.group === group).map((e) => e.score));
  const order = PALETTE_GROUPS.map((group) => [group, best(group)]).sort((a, b) => b[1] - a[1]).map(([group]) => group);
  const every = { key: "do:search", group: "Items", title: `Search everything for “${typed}”`, about: "", hash: `#/search/${encodeURIComponent(typed)}` };
  return order.flatMap((group) => [...[...found, ...more].filter((e) => e.group === group).slice(0, PALETTE_CAP[group] || 20), ...(group === "Items" ? [every] : [])]);
}

// -- the preview -------------------------------------------------------------------------------------------------

const lastNote = (item) => String((item.fields || {}).notes || "").trim().split("\n").pop();

async function previewOf(e) {
  if (e.job) {
    const t = e.job;
    const seen = await api(`/api/crew/task?id=${encodeURIComponent(t.id)}&since=999999999`); // the question drawn, not the conversation
    const asked = seen.question_html || esc(t.question);
    return `<h3>${esc(t.title)}</h3><div class="row">${crewPill(jobStatus(t))}<span class="muted">${jobFacts(t)}</span></div>${stepChips(t)}
      ${t.why || t.broke ? `<p class="bad-text">${esc(t.why || t.broke)}</p>` : ""}${asked ? `<div class="md">${asked}</div>` : ""}${jobAsks(t)}
      ${t.latest ? `<p class="muted">${esc(short(t.latest.text))}</p>` : ""}
      <div class="row palette-acts">${jobButton(t)}${UI.button("Open", { href: e.hash })}</div>`;
  }
  if (!e.item) return `<h3>${esc(e.title)}</h3><p class="muted">${esc(e.about)}</p>`;
  const [collection, id] = e.item;
  const item = await call("get_item", { collection, id });
  const about = item.description ? (await api("/api/render", { markdown: item.description })).html : "";
  const row = collection === "projects" ? (info.projects || []).find((p) => p.id === id) : null;
  const project = (item.fields || {}).project, note = lastNote(item);
  return `<h3>${esc(item.title)}</h3><div class="row">${UI.pill((metaOf(collection) || { title: collection }).title)}${stateBadge(item)}${project ? UI.pill(project) : ""}${row ? `<code>${esc(row.path)}</code>` : ""}</div>
    ${about ? `<div class="doc about">${about}</div>` : ""}${note ? `<h4>Last note</h4><p class="palette-note">${esc(note)}</p>` : ""}
    <div class="row palette-acts">${collection === "todos" ? crewLink(item) : ""}${UI.button("Open", { href: e.hash })}</div>`;
}

// -- the dialog --------------------------------------------------------------------------------------------------

function openPalette() {
  if (palette || !info || !info.workspace || document.querySelector("dialog[open]")) return;
  const dialog = document.createElement("dialog");
  dialog.className = "palette";
  dialog.setAttribute("aria-label", "Go to, do or find anything");
  dialog.innerHTML = `<div class="palette-top"><input type="text" role="combobox" aria-expanded="true" aria-controls="palette-list" aria-autocomplete="list" aria-label="Go to, do or find anything" placeholder="Go to, do or find anything" autocomplete="off" spellcheck="false">${UI.button("Close", { icon: "x", iconOnly: true, "data-no": true })}</div>
    <div class="palette-body"><div id="palette-list" role="listbox" aria-label="Results"></div><div class="palette-preview" role="region" aria-label="Preview"></div></div>
    <p class="palette-keys muted"><span><kbd>↑</kbd> <kbd>↓</kbd> choose</span><span><kbd>Enter</kbd> open</span><span><kbd>${ON_MAC ? "⌘" : "Ctrl"}</kbd> <kbd>Enter</kbd> start crew</span><span><kbd>Esc</kbd> close</span></p>`;
  document.body.appendChild(dialog);
  palette = dialog;
  const input = dialog.querySelector("input"), list = dialog.querySelector("#palette-list"), pane = dialog.querySelector(".palette-preview");
  const narrow = matchMedia("(max-width: 720px)");
  const drawn = new Map(); // previews already made while this is open
  let moved = false; // the highlight is where the owner put it
  let entries = [], active = null, hits = [], asked = 0, pauseSearch = null, pauseShow = null, dwell = null;

  const close = () => dialog.close();
  dialog.onclose = () => {
    [pauseSearch, pauseShow, dwell].forEach(clearTimeout);
    window.removeEventListener("hashchange", close);
    dialog.remove();
    palette = null;
  };
  window.addEventListener("hashchange", close);

  const go = (e) => {
    close();
    if (e.run) e.run();
    else location.hash = e.hash;
  };

  // draws the preview of the highlighted entry; an answer for an entry left behind is dropped
  const show = async () => {
    const e = active;
    pane.hidden = !e || (narrow.matches && !e.item && !e.job); // on a phone a page or a deed needs no second look
    if (pane.hidden) return;
    if (pane.dataset.key === e.key) return;
    let html = drawn.get(e.key);
    if (!html) {
      try { html = await previewOf(e); } catch (error) { html = `<h3>${esc(e.title)}</h3><p class="muted">${esc(error.message)}</p><div class="row palette-acts">${UI.button("Open", { href: e.hash })}</div>`; }
      drawn.set(e.key, html);
    }
    if (active !== e || !dialog.open) return;
    pane.dataset.key = e.key;
    pane.innerHTML = html;
    pane.scrollTop = 0;
    on(pane, "a[href^='#']", close);
    wireJobs(pane, () => paletteCrew.tasks, async () => { drawn.clear(); delete pane.dataset.key; await readCrew(); if (navKey === "home") await route(); });
  };

  const mark = (e, scroll = false) => {
    active = e;
    moved = moved || scroll;
    list.querySelectorAll("[role=option]").forEach((row, i) => {
      const on = entries[i] === e;
      row.setAttribute("aria-selected", String(on));
      if (on) input.setAttribute("aria-activedescendant", row.id);
      if (on && scroll) row.scrollIntoView({ block: "nearest" });
    });
    if (!e) input.removeAttribute("aria-activedescendant");
    clearTimeout(pauseShow);
    pauseShow = setTimeout(show, e && (drawn.has(e.key) || !(e.item || e.job)) ? 0 : 120);
  };

  // `keep`: the same words with more answers, so the highlight stays where it is
  const draw = (keep) => {
    const key = keep && active ? active.key : "";
    entries = paletteEntries(input.value.trim(), hits);
    let group = "";
    const rows = entries.map((e, i) => {
      const head = e.group === group ? "" : `${group ? "</div>" : ""}<div role="group" aria-label="${esc(e.group)}"><div class="palette-group" aria-hidden="true">${esc(e.group)}</div>`;
      group = e.group;
      return `${head}<div role="option" id="palette-${i}" data-at="${i}" aria-selected="false"><span class="t">${esc(e.title)}</span>${e.job ? crewPill(jobStatus(e.job)) : `<span class="muted">${esc(e.item ? e.about : "")}</span>`}</div>`;
    });
    list.innerHTML = rows.join("") + (group ? "</div>" : "");
    list.querySelectorAll("[role=option]").forEach((row) => {
      const e = entries[Number(row.dataset.at)];
      // on a phone there is no pointer to rest on a row: the first tap shows it, the second opens it
      row.onclick = () => (narrow.matches && (e.item || e.job) && active !== e ? mark(e) : go(e));
      row.onmousemove = () => { clearTimeout(dwell); if (active !== e && !narrow.matches) dwell = setTimeout(() => mark(e), 60); };
      row.onmouseleave = () => clearTimeout(dwell);
    });
    mark(entries.find((e) => e.key === key) || entries[0] || null);
    if (!keep) list.scrollTop = 0;
  };

  const readCrew = async () => {
    paletteCrew = await api("/api/crew");
    if (dialog.open) draw(moved || Boolean(input.value.trim()));
  };

  input.oninput = () => {
    const words = input.value.trim(), mine = ++asked;
    hits = [];
    draw(false);
    clearTimeout(pauseSearch);
    if (words.length < 2) return;
    pauseSearch = setTimeout(async () => {
      const found = await call("search", { query: words, limit: 12 }).catch(() => ({ hits: [] }));
      if (mine !== asked || !dialog.open) return; // more was typed since
      hits = found.hits;
      draw(true);
    }, 150);
  };
  input.onkeydown = async (event) => {
    if (event.isComposing) return;
    const at = entries.indexOf(active);
    if (event.key === "ArrowDown" || event.key === "ArrowUp") mark(entries[(at + (event.key === "ArrowDown" ? 1 : entries.length - 1)) % entries.length] || null, true);
    else if (event.key === "Enter" && active) {
      event.preventDefault();
      const e = active;
      // the main action is a link, Start crew: it opens the Crew form, and nothing starts from a key alone
      if ((event.metaKey || event.ctrlKey) && e.item && e.item[0] === "todos") {
        clearTimeout(pauseShow);
        await show();
        const link = active === e && pane.querySelector(".palette-acts a");
        if (link) { location.hash = link.getAttribute("href"); close(); }
        return;
      }
      go(e);
    } else return;
    event.preventDefault();
  };
  on(dialog, "[data-no]", close);
  dialog.addEventListener("click", (event) => { if (event.target === dialog) close(); }); // a click beside it closes it
  dialog.showModal();
  input.focus();
  draw(false);
  readCrew().catch(() => {});
}

document.getElementById("search-box").onclick = openPalette;
document.querySelector("#search-box kbd").textContent = ON_MAC ? "⌘K" : "Ctrl K";
document.addEventListener("keydown", (event) => {
  const typing = event.target.closest?.("input, textarea, select, [contenteditable]");
  if ((event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey && event.key.toLowerCase() === "k") {
    event.preventDefault();
    if (palette) palette.close(); else openPalette();
  } else if (event.key === "/" && !typing && !event.metaKey && !event.ctrlKey && !event.altKey && !document.querySelector("dialog[open]")) {
    event.preventDefault();
    openPalette();
  }
});
