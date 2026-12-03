# Contributing

Keel is not open for contributions yet (M0, private). This file records how it will work.

- Most contributions are plugins, not core changes. Core changes start with an issue and a short decision record.
- Every pull request must pass CI: lint, format, type check, tests, and the secret scan.
- A pull request says what it does, which safety tier its tools use (read, write, outbound, action), what tests and docs it adds, and whether an AI model wrote it. Keep it small.
- AI-assisted pull requests are welcome and are reviewed by a person; plugin code runs on other people's machines.
- Never include secrets, real accounts, company names or internal URLs. Use fake data.

## Upgrades must stay smooth

People keep their workspaces across releases, so a release may never strand one. The rules:

- **A format change is a migration.** Bump `keel.model.SCHEMA_VERSION`, change the schemas, and add one `Migration(old, new, "what changes", function)` to `MIGRATIONS` in `src/keel/upgrade.py`. `keel upgrade` backs up, runs it, and restores the backup if it fails. Never ask a person to edit files by hand.
- **A newer workspace is refused, never written.** An older Keel must not touch data in a format it does not know.
- **Generated files are stamped.** Anything Keel writes into a project that it will later need to refresh (the skills, the AGENTS.md block) carries a version stamp (`src/keel/stamp.py`), so `keel update-agent` can refresh it without overwriting a hand edit.
- **Every release gets a fixture.** When you cut a release, create a workspace with that release (a few items, a doc, a project, a changelog row) and put its project folder, without `local/`, under `tests/fixtures/workspaces/<version>/`. `tests/contracts/test_upgrade_fixtures.py` opens, upgrades, probes and diagnoses every fixture with the current code, and fails if a version listed in `CHANGELOG.md` has no fixture. This is what keeps old workspaces working however much the features change.
