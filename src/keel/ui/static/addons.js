"use strict";
// The Add-ons page: what Keel is connected to. One that comes with Keel is turned on with one click; anyone else's is
// read first, and runs only after a yes to exactly those files.

const ADDON_KINDS = { code: "Issues and pull requests", chat: "Messages on your phone", briefing: "Notes for your agents" };
const ADDON_STATUS = { on: ["On", "ok"], off: ["Off", ""], new: ["Needs your yes", "warn"], changed: ["Changed: needs your yes", "warn"], broken: ["Cannot be used", "bad"] };

async function pageAddons() {
  const data = await api("/api/addons");
  const kinds = (a) => a.provides.map((p) => UI.pill(ADDON_KINDS[p])).join(" ");
  const setting = (a, s) => `<div class="addon-setting"><div><code>${esc(s.name)}</code> ${s.set ? UI.pill(s.secret ? "Found" : "Set", "ok") : UI.pill("Not set")}<span class="muted">${esc(s.about)}</span></div>${UI.button(s.set ? "Change" : "Set", { "data-set": a.name, "data-setting": s.name })}</div>`;
  const row = (a) => {
    const [word, tone] = ADDON_STATUS[a.status], asks = ["new", "changed"].includes(a.status);
    const chat = a.provides.includes("chat") && a.status === "on" ? (data.chat === a.name ? UI.pill("Your messages go here", "ok") : UI.button("Send my messages here", { "data-chat": a.name })) : "";
    return UI.card({ tone: asks ? "warn" : "", html: `<div class="row"><strong>${esc(a.title)}</strong>${UI.pill(word, tone)}${kinds(a)}<span class="spacer"></span>
      ${asks ? UI.button("Read and allow", { kind: "primary", "data-read": a.name }) : ""}${a.newer ? UI.button("Update", { "data-act": "turn-on", "data-name": a.name }) : ""}${a.status === "on" ? UI.button("Check", { "data-check": a.name }) + UI.button("Turn off", { "data-act": "off", "data-name": a.name }) : a.status === "off" ? UI.button("Turn on", { "data-act": "on", "data-name": a.name }) : ""}${UI.button("Remove", { kind: "danger-outline", icon: "trash", iconOnly: true, "data-remove": a.name })}</div>
      <p class="muted">${esc(a.problem || a.about)}</p><p id="said-${esc(a.name)}" role="status" hidden></p>${a.settings.map((s) => setting(a, s)).join("")}${chat ? `<div class="row">${chat}</div>` : ""}` });
  };
  const offer = (a) => `<div class="library-row"><div class="library-open"><strong>${esc(a.title)}</strong> ${a.useful.length ? UI.pill("Your projects use it", "ok") : ""}<span class="muted">${esc(a.about)}</span></div>${UI.button("Turn on", { kind: a.useful.length ? "primary" : "", "data-act": "turn-on", "data-name": a.name })}</div>`;
  main.innerHTML = sectionTabs("addons") + UI.header({ title: "Add-ons", lead: "What Keel is connected to. An add-on runs only when it is asked something, so one that is idle costs nothing.", actionsHtml: UI.button("Add your own", { id: "addon-add" }) })
    + data.addons.map(row).join("")
    + (data.chat && data.chat !== "telegram" && data.telegram ? `<p class="muted">Telegram is linked too. ${UI.button("Send my messages there", { "data-chat": "telegram" })}</p>` : "")
    + (data.ready.length ? UI.section("Comes with Keel") + UI.card({ class: "library", html: data.ready.map(offer).join("") }) : "");
  const find = (name) => data.addons.find((a) => a.name === name);
  const act = async (body, said) => { await api("/api/addons/act", body); if (said) toast(said); await refreshState(); await pageAddons(); };
  on(main, "[data-act]", guard(async (b) => {
    b.disabled = true;
    try { await act({ act: b.dataset.act, name: b.dataset.name }, b.dataset.act === "off" ? "Turned off" : "Turned on"); } finally { b.disabled = false; }
  }));
  on(main, "[data-chat]", guard((b) => act({ act: "use-chat", name: b.dataset.chat }, "Your messages go there now")));
  on(main, "[data-check]", guard(async (b) => {
    b.disabled = true;
    try {
      const { ok, said } = await api("/api/addons/check", { name: b.dataset.check });
      const box = document.getElementById(`said-${b.dataset.check}`);
      if (box) { box.hidden = false; box.className = ok ? "ok-text" : "bad-text"; box.textContent = said; }
    } finally { b.disabled = false; }
  }));
  on(main, "[data-set]", guard(async (b) => {
    const one = find(b.dataset.set).settings.find((s) => s.name === b.dataset.setting);
    const label = one.secret ? "Where it is kept: env:NAME or keychain:NAME, never the secret itself. On a Mac, save it first in a terminal: security add-generic-password -s keel -a NAME -w" : one.about || one.name;
    const value = await askText({ title: one.name, label, value: one.value });
    if (value !== null) await act({ act: "set", name: b.dataset.set, setting: one.name, value }, "Saved");
  }));
  on(main, "[data-remove]", guard(async (b) => {
    if (await confirmDialog({ title: `Remove ${b.dataset.remove}?`, bodyHtml: "Its files and settings go from this computer.", confirm: "Remove" })) await act({ act: "remove", name: b.dataset.remove }, "Removed");
  }));
  on(main, "[data-read]", guard(async (b) => {
    const seen = await api(`/api/addons/files?name=${encodeURIComponent(b.dataset.read)}`);
    const dialog = sheet(`<h3>Allow ${esc(find(b.dataset.read).title)}?</h3><p>Keel runs <code>${esc(seen.run)}</code> as you, with your files in reach. Read what it does first. If a file changes, Keel asks again.${find(b.dataset.read).settings.length ? ` It is given ${find(b.dataset.read).settings.map((s) => `<code>${esc(s.name)}</code>`).join(", ")}.` : ""}</p>
      <div class="sheet-body">${seen.files.map((f) => `<h4>${esc(f.name)}</h4><pre>${esc(f.text)}</pre>${f.cut ? '<p class="bad-text">Longer than shown here: open it in your editor.</p>' : ""}`).join("")}</div>
      <div class="row"><span class="spacer"></span>${UI.button("Not now", { "data-no": true })}${UI.button("Allow these files", { kind: "primary", "data-yes": true })}</div>`);
    on(dialog, "[data-yes]", guard(async () => { await act({ act: "allow", name: b.dataset.read, seen: seen.seen }, "Allowed"); dialog.close(); }));
  }));
  document.getElementById("addon-add").onclick = guard(async () => {
    const source = await askText({ title: "Add an add-on", label: "Its folder on this computer, or an https git address. Nothing of it runs until you allow it.", confirm: "Add" });
    if (source) await act({ act: "add", source }, "Added: read it, then allow it");
  });
}
