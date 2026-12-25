"use strict";
// Settings: one place that says what each page is for and how it stands.

const SETTINGS_GROUPS = [
  ["Connect", [
    ["addons", "GitHub, Discord, Smriti and others, or your own"],
    ["phone", "This page on your phone"],
    ["extensions", "Be asked, and answer, from anywhere"],
    ["connectors", "Where messages and reports may be sent"],
  ]],
  ["What agents may do", [
    ["crew/~roles", "Roles, platforms and the commands they may run", "Crew"],
    ["controls", "Scripts you approved, to run with one click"],
    ["hooks", "What runs by itself when something happens"],
  ]],
  ["This workspace", [
    ["setup", "Projects, agent files, health and sync"],
    ["secrets", "Which passwords and keys are found; never their values"],
    ["links", "The links pinned in the menu"],
    ["reports", "PDF reports made so far"],
    ["import", "Bring in work from files you already have"],
  ]],
];

async function pageSettings() {
  const now = await api("/api/settings");
  const names = Object.fromEntries(SECTION_TABS.settings);
  const row = ([page, about, name]) => {
    const said = now[page.split("/")[0]];
    return `<a class="setting" href="#/${page}"><span class="setting-what"><strong>${esc(name || names[page])}</strong><span class="muted">${esc(about)}</span></span>${said ? UI.pill(said.text, said.tone) : ""}<span aria-hidden="true" class="muted">›</span></a>`;
  };
  main.innerHTML = UI.header({ title: "Settings", lead: "What Keel is connected to, and what agents may do." })
    + `<div class="settings">${SETTINGS_GROUPS.map(([title, pages]) => `<section>${UI.section(title)}<div class="card">${pages.map(row).join("")}</div></section>`).join("")}</div>`;
}
