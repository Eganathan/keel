# The road to 1.0

Keel is an alpha. This is what must be true before it stops being one, and where each stands. Checked on 2026-12-25.

**Done** means there is evidence in the repository. **Partly** means some of it. **Not done** means none.

| Criterion | State | Evidence and what is missing |
|---|---|---|
| Data format frozen, with a migration exercised | **Done** | Format 1 is frozen ([stability](stability.md)). The step from 0 to 1, a failing step that restores the backup, and undo are tested (`tests/unit/test_format_promise.py`, `tests/unit/test_upgrade.py`), with a fixture workspace for each release up to 0.1.0a11 (`tests/contracts/test_upgrade_fixtures.py`). No step after the freeze has been needed. `spec/README.md` still says "v0, draft" and "0 for now". |
| Stability policy | **Partly** | [stability.md](stability.md) covers data, tools, commands, error codes and deprecation. The parts beyond data are new: nothing has been deprecated under them, and no test fails when a tool, option or error code disappears. |
| CI on several systems and Pythons | **Partly** | `.github/workflows/ci.yml` runs everything on Ubuntu, and on pull requests and tags a part of the tests on Ubuntu and macOS with Python 3.11 and 3.13. The second job has not run yet. It leaves out the slowest test files. No Windows. The browser check is not in CI. |
| Security review | **Partly** | [Private reporting](../SECURITY.md), a secret scan in CI, and a [threat model](threat-model.md) dated 2026-12-25 that lists known gaps. No independent review by a person is recorded. See also the gaps in [what Keel assumes about Claude Code](claude-code-assumptions.md). |
| Scale test | **Partly** | [scale.md](scale.md): 1,000 todos, measured at 0.1.0a3 with `scripts/scale_check.py`. Not in CI, not measured again since, and nothing beyond a few thousand items. |
| Users other than the owner | **Not done** | On 2026-12-25 every commit and every issue on GitHub is the owner's, with no stars or forks. Nobody else is known to use it. |
| Docs | **Partly** | [Start here](start-here.md), the [guide](guide.md) and the [specification](../spec/README.md). Missing: one source for these and the web page's Help ([issue 28](https://github.com/Eganathan/keel/issues/28)). |

## What would move each one

1. **Stability:** a test that holds the list of tools, commands and error codes, so removing one is a deliberate edit.
2. **CI:** see the second job pass on a tag, then decide about Windows. The crew and Unattended mode use POSIX file locks and
   process groups, so Windows needs work first.
3. **Security:** close or accept each known gap, then have a person who did not write the code review it.
4. **Scale:** run `uv run python scripts/scale_check.py 1000 3` before each minor release and write the numbers down.
5. **Users:** a few people who set it up from the docs alone and say where they stopped.
6. **Claude Code:** walk the [release checklist](../CONTRIBUTING.md#releasing) for each release. It has not been walked yet.
