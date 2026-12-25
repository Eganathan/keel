# Keel threat model

What Keel protects, from whom, and what stops each. Paths are under `src/keel/`. Reviewed 2026-12-25, partly by
trying attacks against a temporary server and workspace.

## What is protected

- **This computer**: no code runs that the owner did not choose.
- **Secrets**: tokens and passwords behind `env:` and `keychain:` references, and the owner's other files.
- **The projects**: source, history and what gets pushed or merged.
- **The owner's records**: todos, notes and docs, above all when the code repository is public.
- **The owner's name**: what is sent, commented or published as them.

## Who Keel does not trust, and what stops them

### Another web page open in the browser

- The server listens on 127.0.0.1 only (`ui/server.py`, `build_server`).
- The API needs a random session token held in an HTTP-only, same-site cookie, and the header `X-Keel`, which
  another origin cannot add without a permission check that Keel never grants (`ui/server.py`, `Handler._guard`).
- The `Host` header must be this machine's own name and port, which stops DNS rebinding (`_host_ok`).
- Responses forbid framing and foreign scripts (Content-Security-Policy, `_write`).
- Markdown is escaped, raw HTML and images are dropped, and only http(s) links become links (`minimd.py`). Page
  parts escape what they draw (`ui/static/components.js`).
- Static files, help pages, reports and the folder picker accept only names inside their own folders (`do_GET`,
  `report_file`, `api_fs`).

### Another user or program on this computer

- The same token, cookie and header rules apply. Token comparisons take constant time.
- The note that lets one `keel ui` find another is readable by the owner only, and its key can only ask a server
  whether it is there or to stop (`ui/running.py`).
- A program running as the owner is outside what Keel can defend against: it can read and change the same files.

### A cloned repository's settings

- Crew permissions, checks and preview commands that widen what may run count only after the owner's yes on this
  machine, recorded outside the workspace (`crew.py`, `allowed`, `trusted`, `project_check`).
- An action runs only as the exact files that were approved (`actions.py`, `content_hash`).
- `keel sync` refuses incoming files that should never travel, and symbolic links (`sync.py`).
- Git calls on the workspace repository run with hooks and the `ext::` transport off (`private.py`, `git`).

### A stranger's issue or pull request text

- It is labelled as information, each line is marked so it cannot pass for Keel's own instructions, and `@` names
  are broken so it cannot pull in a skill (`issues.py`, `quoted`, `quiet`).
- A job starts only when the owner sends it. A pull request is read by a role that cannot edit, has no web access
  and runs none of the change (`pulls.py`, `review_job`; `crew.py`, `command`).
- Merging is a person's click, for exactly the commit shown. No agent tool can merge (`pulls.py`, `merge`).

### A published skill, spec or list that changes

- Agents read saved copies only; nothing is fetched while they work (`skills.py`, `crew.py`, `skill_texts`).
- A changed page is shown as a difference and replaces the copy only when the owner accepts it.
- Only https (or this machine) addresses can be entered, with a size limit and a time limit (`skills.fetch`,
  `catalogue.py`, `registries.py`). Registry entries are trimmed and never run.
- The first copy is taken as it is: read a page before giving it to a role.

### An agent

- Crew agents get a fixed tool list, a guard hook that stops pushes, new branches and edits to the guard's own
  settings, and no Keel or memory tools (`crew.py`, `command`; `guard.py`, `guard_shell.py`).
- Pushing is the owner's click, to main or master only, never forced (`ship.py`).
- The main chat can only read; a change it proposes is a card the owner starts (`chat.py`).
- Results and logs are scrubbed of referenced secrets and token-shaped text (`scrub.py`).
- Sending is off until the owner turns it on; in confirm mode an agent sends twice (`tools.py`,
  `connectors.py`). Connector errors never contain an address or a token.
- An agent with Keel's write tools can draft an action that is approved as saved. This is a chosen trade-off:
  such an agent is trusted as much as the owner's own shell.

## Known gaps

Described broadly on purpose, since this repository is public.

- Not all per-machine state is yet kept apart from what a repository can carry.
- Some limits on folders and addresses are checked at the start of an operation but not all the way through it.
- Browser cookies give weaker separation between local servers than between websites.
- Secret detection covers common token shapes, not every one.
- The guard is a guard rail for agents, not a sandbox. Actions, checks and previews run with the owner's rights.

## What the owner can do

- Open only workspaces and repositories you trust, and look at what a clone brought before running Keel in it.
- Stop `keel ui` when you are done, especially on a shared computer.
- Leave sending off unless it is needed.
