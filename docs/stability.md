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

## What is public

The rules above cover your data. These cover everything else that you, a script or an agent may depend on.

| Public | What that means | Where it is defined |
|---|---|---|
| The data format | the rules above | `spec/schemas/` |
| MCP tools | each tool's name, tier (read, write, outbound) and input | `spec/mcp/`, one file per tool |
| MCP prompts and resource | `keel-start`, `mode-<id>`, `run-<id>` and `keel://guide` | `src/keel/mcp_server.py` |
| Command line | command names, their options, exit status (0 done, 1 refused or failed, 2 wrong usage or a command that needs something else from you; `keel run` returns the action's own) and the keys of `--json` output | `keel <command> --help` |
| Error codes | the `code` in a failed tool call | the list below |
| Commands Keel writes into your files | `keel mcp`, `keel briefing --hook`, `keel record --hook`, `keel guard claude-hook`, `keel hook claude`, `python -m keel.hookfast`, `python -m keel.hookfast claude <event>` | your settings files call them, so they must keep working |
| Files you write for Keel | actions, modes and crew settings in `.keel/`, and add-ons | the guide, `docs/addons.md` |

The error codes are `invalid`, `not_found`, `conflict`, `secret`, `error`, `unknown_tool`, `unknown_collection`,
`unknown_state`, `move_not_allowed`, `rule_failed`, `claimed`, `blocked_by_action`, `read_only` and `internal`. A tool call
returns them as data: `error.code`, `error.message` and, for some, the fix (for example `allowed`). The command line prints
the message only, not the code.

Not public, and free to change in any release: the Python modules (do not import `keel` in your own code), the web page and
the HTTP routes behind it, the wording of messages, briefings and generated agent text, which tools are listed by default
(the rest are found with `find_tool`), and anything under `local/`.

## What counts as a breaking change

A change is breaking when something that worked before now fails, or does something else, with nothing changed on your side:

- removing or renaming a tool, prompt, command, option or error code;
- removing or renaming a key in a tool result or `--json` output, or changing what it means;
- making an input required, accepting fewer values, or changing a default that changes what happens;
- moving a tool to a tier that needs more approval;
- answering an existing failure with a different error code;
- asking for a newer Python, or dropping an operating system.

Adding is not breaking: a new tool, command, optional input or result key, or an error code for a new kind of refusal.
Scripts and agents should ignore keys they do not know.

A change that lets an agent do more than before is called out in the changelog as a security change, even when nothing fails.
A security fix may break things at once, without the steps below; the changelog says so.

## How something is deprecated

1. The changelog lists it under **Deprecated**, with what to use instead.
2. The old form keeps working in at least one release after that one.
3. Where it can, it says so when used: a line on stderr for a command, a note in a tool's description.
4. The release that removes it lists it under **Breaking** in the changelog.

While Keel is an alpha, this is the whole promise: things may still change, but not silently. From 1.0, a breaking change to
anything public needs a new major version. The data format follows its own rules above, at every version.

Nothing has been deprecated under these steps yet, and no code checks them: no test fails today if a tool, an option or an
error code disappears. Reviewers have to catch it.

## For contributors

A change that breaks a rule above needs a format bump: change `SCHEMA_VERSION`, change the schemas, add one `Migration` and a
fixture workspace of the previous release (see `CONTRIBUTING.md`, "Releasing"). A change that only adds needs none of that.
