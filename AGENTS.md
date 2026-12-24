# Working in this repository (for AI agents)

Read `README.md` and `spec/` first. The specification is the product: change a schema, an example and its contract test together, in one change.

## Commands

```sh
uv sync
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest
bash scripts/check_secrets.sh
```

All of them must pass before a change is done. The full test run takes about 11 minutes: run it in the background.

To see a web page change: a throwaway script that builds a temporary workspace, serves it with `keel.ui.server.build_server` and runs `keel shot` on the `?t=<token>#/…` address. `docs/guide.md` has a generated copy on the site: `uv run python site/scripts/docs.py`. Headless Chrome is never narrower than 500px: shoot the narrow view at `--width 500`.

Page parts are in `ui/static/components.js`; the conversation parts there move to the design system later. The prompt coach is `coach.py` (rubric, review, report) and the main chat `chat.py` (page `ui/static/chat.js`); tests fake their `claude -p`. What was tried with real calls is in `docs/design.md`.

Unattended mode is `unattended.py` (sessions, watcher) and `crew_phone.py` (crew buttons); tests fake its battery and lid. No power setting is changed until the owner has run `docs/lid-test.md`.

## Rules

- **One milestone at a time** (see the README). Do not start M(n+1) code before M(n) contract tests pass.
- **Tests before behaviour.** Write or update the contract or acceptance test first, then the code. An `xfail(strict=True)` marker is removed in the same change that makes it pass.
- **Never write a secret** (token, password, webhook, key, real email or URL of a company) into any file, test, example, log or commit message. Examples use fake data and `example.com`. A secret field is always `{"secret_ref": "env:NAME"}`.
- **Never read** `.env`, `.env.*`, a workspace's `local/` folder or key files, and never print their contents.
- **The core is read-only for users.** Do not add behaviour that asks a user to edit core files; put it behind data, configuration or a plugin.
- **Small changes.** One concern per change; explain what and why in plain words.
- **Do not commit or push** unless the user asks. No attribution trailers unless the user asks.
- Do not add dependencies without saying why; the core stays small.
