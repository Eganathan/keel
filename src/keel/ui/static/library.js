"use strict";
// The Library: what your agents follow. One list to search, yours or a catalogue's; a click opens the page to read,
// and there you say which roles get it on every job. A catalogue is read only when you open Browse.

const LIBRARY_KINDS = { skill: ["Skill", "How to work", "info"], spec: ["Spec", "What the work must meet", "accent"], resource: ["Resource", "Something to read", ""] };
const kindPill = (kind) => UI.pill(LIBRARY_KINDS[kind][0], LIBRARY_KINDS[kind][2]);
const kindOptions = (chosen) => UI.options(Object.entries(LIBRARY_KINDS).map(([id, [title, what]]) => [id, `${title}: ${what.toLowerCase()}`]), chosen);
const SHOWN = 60; // rows drawn at once: a search finds the rest
let libraryView = { from: "yours", kind: "", text: "" };

async function pageLibrary() {
  const yours = (await api("/api/crew/skills")).skills;
  let listed = null;
  main.innerHTML = sectionTabs("library") + UI.header({ title: "Library", lead: "What your agents follow. Open one to read it, and tick the roles that get it on every job. For one job only, name it with @ when you ask.", actionsHtml: UI.button("Add", { kind: "primary", id: "library-add" }) })
    + `<div class="library-bar"><div class="seg" role="group" aria-label="Where from">${UI.button(`Yours (${yours.length})`, { "data-from": "yours" })}${UI.button("Browse", { "data-from": "browse" })}</div>
      <input type="search" id="library-search" placeholder="Search by name or topic" aria-label="Search the library">
      <div class="seg" role="group" aria-label="Kind">${[["", "All"], ...Object.entries(LIBRARY_KINDS).map(([id, [title]]) => [id, `${title}s`])].map(([id, title]) => UI.button(title, { "data-kind": id })).join("")}</div></div>
      <div id="library-list" aria-live="polite"></div>`;
  const list = document.getElementById("library-list"), search = document.getElementById("library-search");
  const again = () => pageLibrary();

  const row = (e) => {
    const given = [...(e.roles || []), ...(e.standard || [])];
    return `<div class="library-row"><button type="button" class="library-open" data-open="${esc(e.url && !e.mine ? e.url : e.name)}"><strong>${esc(e.title || e.name)}</strong> ${kindPill(e.kind)}
      <span class="muted">${esc(e.about || "")}</span>${given.length ? `<span class="library-who">Every job: ${esc([...new Set(given)].join(", "))}</span>` : ""}</button>
      ${e.mine ? "" : e.kept ? UI.pill("In yours", "ok") : UI.button("Add", { "data-keep": e.url, "data-kindof": e.kind })}</div>`;
  };
  const draw = () => {
    main.querySelectorAll("[data-from]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.from === libraryView.from)));
    main.querySelectorAll("[data-kind]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.kind === libraryView.kind)));
    const all = libraryView.from === "yours" ? yours.map((e) => ({ ...e, mine: true })) : listed ? listed.entries : null;
    if (!all) { list.innerHTML = '<p class="muted">Reading the catalogue…</p>'; return; }
    const words = libraryView.text.toLowerCase().split(/\s+/).filter(Boolean);
    const found = all.filter((e) => (!libraryView.kind || e.kind === libraryView.kind) && words.every((w) => `${e.name} ${e.title || ""} ${e.about}`.toLowerCase().includes(w)));
    const nothing = libraryView.from === "yours" && !yours.length ? UI.empty("Nothing here yet. Browse has ready skills and specs.", UI.button("Browse", { kind: "primary", "data-from": "browse" })) : UI.empty("Nothing matches.");
    list.innerHTML = (libraryView.from === "browse" ? listed.failed.map((f) => UI.card({ tone: "warn", html: `<p>${esc(f.site)} was not read: ${esc(f.error)}</p>` })).join("") : "")
      + (found.length ? UI.card({ class: "library", html: found.slice(0, SHOWN).map(row).join("") }) : nothing)
      + (found.length > SHOWN ? `<p class="muted">${found.length - SHOWN} more: search to narrow it down.</p>` : "")
      + (libraryView.from === "browse" ? UI.details("Catalogues", `<p class="muted">Any site with an llms.txt list works.</p>${listed.catalogues.map((c) => `<div class="row"><code>${esc(c)}</code><span class="spacer"></span>${UI.button("Remove", { "data-drop": c })}</div>`).join("")}${UI.button("Add a catalogue", { id: "catalogue-add" })}`) : "");
    on(list, "[data-open]", guard((b) => readPage(found.find((e) => b.dataset.open === (e.url && !e.mine ? e.url : e.name)), again)));
    on(list, "[data-keep]", guard(async (b) => {
      b.disabled = true;
      try {
        const { name } = await api("/api/crew/library", { act: "add", url: b.dataset.keep, kind: b.dataset.kindof });
        toast(`Added @${b.dataset.kindof}:${name}`);
        await again();
      } finally { b.disabled = false; }
    }));
    on(list, "[data-from]", () => show("browse"));
    on(list, "[data-drop]", guard(async (b) => { await api("/api/crew/catalogue", { act: "remove", url: b.dataset.drop }); await again(); }));
    const more = document.getElementById("catalogue-add");
    if (more) more.onclick = guard(async () => {
      const url = await askText({ title: "Add a catalogue", label: "Address of its llms.txt", confirm: "Add" });
      if (url) { await api("/api/crew/catalogue", { act: "add", url }); toast("Catalogue added"); await again(); }
    });
  };
  const show = guard(async (from) => {
    libraryView.from = from;
    draw();
    if (from !== "browse" || listed) return;
    listed = await api("/api/crew/browse");
    if (list.isConnected) draw();
  });
  on(main, "[data-from]", (b) => show(b.dataset.from));
  on(main, "[data-kind]", (b) => { libraryView.kind = b.dataset.kind; draw(); });
  search.value = libraryView.text;
  search.oninput = () => { libraryView.text = search.value; draw(); };
  document.getElementById("library-add").onclick = () => addToLibrary(again);
  await show(libraryView.from);
}

function sheet(html) {
  const dialog = document.createElement("dialog");
  dialog.className = "sheet";
  dialog.innerHTML = html;
  document.body.appendChild(dialog);
  dialog.onclose = () => dialog.remove();
  dialog.onclick = (event) => { if (event.target === dialog) dialog.close(); }; // a click beside it closes it
  on(dialog, "[data-no]", () => dialog.close());
  dialog.showModal();
  return dialog;
}

// one box for both ways: an address is fetched, anything else is a page you wrote
function addToLibrary(again) {
  const dialog = sheet(`<h3>Add to your library</h3><label for="new-text">Paste an address, or write it here</label>
    <textarea id="new-text" rows="9" placeholder="https://example.com/skills/name/skill.md&#10;&#10;or: what to do, in plain words"></textarea>
    <div id="new-name-row" hidden>${UI.field({ id: "new-name", label: "Name", placeholder: "project-update" })}</div>
    ${UI.field({ id: "new-kind", label: "It is a", type: "select", optionsHtml: kindOptions("skill") })}
    <div class="row"><span class="spacer"></span>${UI.button("Cancel", { "data-no": true })}${UI.button("Add", { kind: "primary", id: "new-go", disabled: true })}</div>`);
  const get = (id) => dialog.querySelector(id);
  const area = get("#new-text"), name = get("#new-name"), go = get("#new-go");
  const address = () => /^https?:\/\/\S+$/.test(area.value.trim());
  const weigh = () => {
    get("#new-name-row").hidden = address() || !area.value.trim();
    go.disabled = !area.value.trim() || (!address() && !name.value.trim());
  };
  area.oninput = name.oninput = weigh;
  go.onclick = guard(async () => {
    const kind = get("#new-kind").value, text = area.value.trim();
    go.disabled = true;
    try {
      const said = await api("/api/crew/library", address() ? { act: "add", url: text, kind } : { act: "save", name: name.value.trim().toLowerCase().replace(/\s+/g, "-"), text, kind });
      toast(`Added @${kind}:${said.name}`);
      dialog.close();
      libraryView.from = "yours";
      await again();
    } finally { weigh(); }
  });
}

// one page to read, and what you can do with it
async function readPage(entry, again) {
  const page = await api(`/api/crew/page?${entry.mine ? `name=${encodeURIComponent(entry.name)}` : `url=${encodeURIComponent(entry.url)}`}`);
  const { name, kind, url } = entry;
  const keep = (body) => api("/api/crew/library", { name, ...body });
  const always = entry.standard && entry.standard.length ? `<p class="muted">Keel already gives it to ${esc(entry.standard.join(", "))} where the project needs it.</p>` : "";
  const dialog = sheet(`<div class="row"><h3>${esc(entry.title || name)}</h3>${kindPill(kind)}<span class="spacer"></span>${UI.button("Close", { "data-no": true })}</div>
    <p class="muted">${url ? `<a href="${esc(safeUrl(url) || "#")}" target="_blank" rel="noopener noreferrer">${esc(url)}</a>` : "Written here"}</p>
    ${entry.mine ? `<fieldset class="library-roles"><legend>Give it on every job to</legend>${page.roles.map((r) => `<label><input type="checkbox" value="${esc(r.id)}" ${r.on ? "checked" : ""}> ${esc(r.title)}</label>`).join("")}</fieldset>${always}` : ""}
    <div id="page-changes"></div><div class="doc sheet-body" id="page-read">${page.html}</div>
    <div id="page-edit" hidden>${UI.field({ id: "edit-name", label: "Name", value: name })}${UI.field({ id: "edit-kind", label: "It is a", type: "select", optionsHtml: kindOptions(kind) })}${UI.field({ id: "edit-text", label: "Text", type: "textarea", value: page.text, rows: 16 })}</div>
    <div class="row">${entry.mine ? `${UI.button("Remove", { kind: "danger-outline", "data-do": "remove" })}<span class="spacer"></span>${url ? UI.button("Check for updates", { "data-do": "check" }) : ""}${UI.button("Edit", { "data-do": "edit" })}${UI.button("Use in a job", { kind: "primary", "data-do": "use" })}` : `<span class="spacer"></span>${entry.kept ? UI.pill("In yours", "ok") : UI.button("Add to yours", { kind: "primary", "data-do": "add" })}`}</div>`);
  const get = (id) => dialog.querySelector(id);
  const finish = async (words) => { toast(words); dialog.close(); await again(); };
  const boxes = [...dialog.querySelectorAll(".library-roles input")];
  let touched = false;
  boxes.forEach((box) => (box.onchange = guard(async () => {
    touched = true;
    await keep({ act: "give", roles: boxes.filter((b) => b.checked).map((b) => b.value) });
    toast("Saved");
  })));
  dialog.addEventListener("close", () => { if (touched) guard(again)(); });
  const act = {
    add: async () => { await keep({ act: "add", url, kind }); await finish("Added to yours"); },
    use: async () => { dialog.close(); touched = false; draftMention(`@${kind}:${name}`); location.hash = L("crew"); },
    remove: async () => {
      if (await confirmDialog({ title: `Remove @${name}?`, bodyHtml: "Its saved text is deleted. Jobs already done keep what they were told.", confirm: "Remove" })) { await keep({ act: "remove" }); await finish("Removed"); }
    },
    check: async () => {
      const { diff } = await keep({ act: "check" });
      if (!diff) return toast("Your copy is current");
      get("#page-changes").innerHTML = `<h3>The published one has changed</h3><pre>${esc(diff)}</pre>${UI.button("Take the new one", { kind: "primary", "data-accept": true })}`;
      on(dialog, "[data-accept]", guard(async () => { await keep({ act: "accept" }); await finish("Updated"); }));
    },
    edit: async (button) => {
      if (get("#page-edit").hidden) {
        get("#page-edit").hidden = false; get("#page-read").hidden = true; button.textContent = "Save";
        return;
      }
      await keep({ act: "edit", to: get("#edit-name").value.trim(), kind: get("#edit-kind").value, text: get("#edit-text").value });
      await finish("Saved");
    },
  };
  on(dialog, "[data-do]", guard((b) => act[b.dataset.do](b)));
}
