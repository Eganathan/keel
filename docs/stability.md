# Keeping your data safe across releases

Everything Keel keeps is plain files in `.keel/`, and the format of those files is versioned. This page says what a release
may and may not do to them. Keel is still an alpha, but **data format 1 is frozen**: what is below is a promise, and the tests
in `tests/unit/test_format_promise.py` and `tests/contracts/test_upgrade_fixtures.py` hold it.

## The rules

- **The version.** Every document carries `schema_version`, and the workspace's config says which format the workspace is in.
  Format 1 is the first stable one (the alphas were format 0).
- **Inside a format, changes only add.** A release may add a new optional field, a new collection kind, a new tool or a new
  preset. It may not rename or remove a field, make an optional field required, or change what a stored value means. A
  workspace made by an older release in the same format opens and works with no step.
- **A format change is a new number, and it ships with `keel upgrade`.** The upgrade snapshots the workspace into a backup first,
  runs one small step per format number, and puts the backup back if any step fails, so a failed upgrade changes nothing.
  `keel upgrade --undo` restores the last backup. Run `keel upgrade --dry-run` to see what it would do.
- **A step does only what it says.** The step from format 0 to 1 changes the number in each file and nothing else, byte for
  byte. Later steps list what they change in `keel upgrade` and in the changelog.
- **Keel never deletes your data.** Not on upgrade, not on repair. Anything it cannot read is reported by `keel doctor` and left
  where it is.
- **An older Keel refuses a newer format** instead of guessing, and prints the command that upgrades Keel.
- **Your own files are yours.** Your actions, modes, docs and anything under `local/` are never rewritten by an upgrade.
  Files Keel generates (the agent text, skills) are stamped, and one you have edited is left alone.

## What is not covered

- The command-line output text and the web page layout may change in any release. Scripts should use `--json`.
- The connectors file (`local/connectors.json`) belongs to one machine, has its own version, and is not part of the workspace
  format.
- Alpha releases before 0.1.0a3 used format 0. They still open and upgrade, which is tested with a fixture workspace from every
  release.

## For contributors

A change that breaks a rule above needs a format bump: change `SCHEMA_VERSION`, change the schemas, add one `Migration` and a
fixture workspace of the previous release (see `CONTRIBUTING.md`, "Releasing"). A change that only adds needs none of that.
