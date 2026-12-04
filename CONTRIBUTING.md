# Contributing

Keel is not open for contributions yet (M0, private). This file records how it will work.

- Most contributions are plugins, not core changes. Core changes start with an issue and a short decision record.
- Every pull request must pass CI: lint, format, type check, tests, and the secret scan.
- A pull request says what it does, which safety tier its tools use (read, write, outbound, action), what tests and docs it adds, and whether an AI model wrote it. Keep it small.
- AI-assisted pull requests are welcome and are reviewed by a person; plugin code runs on other people's machines.
- Never include secrets, real accounts, company names or internal URLs. Use fake data.

## Watch the context cost

Everything Keel puts in front of an agent is paid for in every session, so it has a budget (`tests/test_context_cost.py`): the generated `AGENTS.md` block (always loaded), the skills (loaded when used) and the session briefing. A feature that wants to add text there must first remove or move some: the agent already learns the tools from the MCP server, and detail belongs behind `get_schema`, `keel agent-guide` or a skill, which cost nothing until asked for.

## Upgrades must stay smooth

People keep their workspaces across releases, so a release may never strand one. The rules:

- **A format change is a migration.** Bump `keel.model.SCHEMA_VERSION`, change the schemas, and add one `Migration(old, new, "what changes", function)` to `MIGRATIONS` in `src/keel/upgrade.py`. `keel upgrade` backs up, runs it, and restores the backup if it fails. Never ask a person to edit files by hand.
- **A newer workspace is refused, never written.** An older Keel must not touch data in a format it does not know.
- **Generated files are stamped.** Anything Keel writes into a project that it will later need to refresh (the skills, the AGENTS.md block) carries a version stamp (`src/keel/stamp.py`), so `keel update-agent` can refresh it without overwriting a hand edit.
- **Optional config keys are written only when a person asks.** A new optional key in `keel.config.json` (for example `projects_root`) is added by an explicit command, never by default, so a workspace that did not opt in stays readable by older Keels. A change an older Keel cannot read, or that existing data must go through, is a format change: bump and migrate (first rule).
- **Generated text carries its own refresh path.** A release that changes generated text needs nothing more, because the stamp tells old from new. A release written before stamps existed is recognised from `src/keel/asset_history.json`; if a future change ever stops stamping a generated file, record the hash of each released text there first.
- **Every release gets a fixture.** When you cut a release, create a workspace with that release (a few items, a doc, a project, a changelog row) and run `keel init-agent --write all` in it, so the agent files it wrote are part of the fixture and put its project folder, without `local/`, under `tests/fixtures/workspaces/<version>/`. `tests/contracts/test_upgrade_fixtures.py` opens, upgrades, probes and diagnoses every fixture with the current code, and fails if a version listed in `CHANGELOG.md` has no fixture. This is what keeps old workspaces working however much the features change.
