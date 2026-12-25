# Keel guide (reference)

First time here? Read [Start here](start-here.md). This is the full reference.

One standard place for what a project tracks (todos, root-cause analyses, releases, docs, links, test accounts, and any category you define), that **people and AI agents both work in**. Agents such as Claude Code, Codex or Gemini CLI reach it through an MCP server; you reach it from the command line. Everything is small JSON files in your repository, so it is diffable, reviewable and yours.

Why bother: without it, an agent starts every session knowing nothing about your backlog, your release state or where your docs are. With it, the agent asks the workspace, and the rules you set (a todo cannot be tested until it has a changelog entry) apply to the agent as much as to you.

**Status: alpha (0.1.0a11), on PyPI.** Works: the data layer, workflows, the MCP server, the command line, importers, a doctor (with probes, a core-edit check and safe repairs), agent instructions, a web UI, connectors (Telegram, Cliq, email) and PDF reports. Also: actions (saved scripts, listeners and local servers you can run without an agent, and switch off), `confirm` and hooks on Keel events. Telegram for Claude Code (notify and reply, set up once for every project) and a size-capped log (`keel log`). Not yet: inbound webhooks, session hooks for agents other than Claude Code, sprints. It is MIT licensed and published on PyPI as `keelhq`, but it is a first alpha: data formats may change between alphas, so it is for trying out, not for depending on. See [what is not there yet](#what-is-not-there-yet).

## The web UI

`keel ui` opens Keel in your browser (it listens on this machine only, behind a one-time session link). With no workspace it starts a setup wizard; with one it shows a switch for the project (one or all), Home (what needs you, with the button to deal with it, which agents are working, what is in progress and what finished lately), a box that goes anywhere, does things and finds items (Cmd or Ctrl and K, or `/`), each collection and item, Setup (choose where the workspace lives and save and sync it, register projects, install the agent skills, AGENTS.md block and session hook with a preview of each change, copy the MCP command, run the doctor) and Help. Collections are fully editable in the page: add and edit items (secret fields take an `env:NAME` reference, never a value), move them along their workflow (a refused move shows the rule that blocked it), add sub-items, filter and search, view the lists as a table, cards, links or a tree, read and edit the Markdown docs that live in `.keel/docs`, and import a checklist or a folder of Markdown files (a preview first). Delete asks for confirmation, offers to take sub-items with it, and is audited; agents still cannot delete. The Actions page runs saved actions, starts and stops local servers, and switches actions and skills off and on (see [Actions](#actions-and-their-page)). The Connections page adds or removes a connector, switches sending off, confirm or on, and sends a message (with a preview in confirm mode); the Reports page makes a PDF from Markdown, opens it and sends it. An RSS reader is not built.

One `keel ui` runs for each profile. If you start a second one, its page asks: **Use here** stops the other and
carries on in the new window, **Keep the other one** closes the new one. Work and personal profiles each have their
own page. A server started by an older Keel is not noticed: stop it with Ctrl+C in its terminal.

### On your phone

Keel listens on your computer only. To open the same page on a phone, bring a private https address to it, then add the
phone under **Settings**, **Phone**:

1. The page looks at what is on this computer and shows the next step only: install [Tailscale](https://tailscale.com/download), start
   it, sign in (the same account on the phone), then `tailscale serve --bg 8765`. Only your own devices can open the
   address it makes.
2. Press **Use this address**, then **Check**.
3. Press **Add a phone** and scan the code. It works once, for five minutes. Then choose *Add to Home Screen*.

Tailscale's program is open source, its sign-in service is not. The page also shows a way that is open source
throughout, with a server of your own, OpenSSH and Caddy. Any https tunnel works if it passes the host name on. The computer must be on, with `keel ui` running.

A phone sees the work, answers and starts jobs, allows the commands a job asks for, chats, and adds and moves items. It
cannot allow everything, change add-ons, secrets or settings, ship or merge. Its key lasts 90 days, is kept here only as a
hash, and stops working the moment you press **Remove**.

## Quick start (about ten minutes)

You need Python 3.11 or newer and [uv](https://docs.astral.sh/uv/getting-started/installation/).

**1. Install**

```sh
uv tool install --prerelease allow "keelhq[mcp]"
keel --version
```

`--prerelease allow` is needed while Keel is an alpha (with pip: `pip install --pre "keelhq[mcp]"`). To update later, run the same command with `--force`. To try it without installing, put `uvx --prerelease allow --from "keelhq[mcp]"` in front of any `keel` command below.

**2. Create a workspace in your project**

```sh
cd your-project
keel init --preset tracker
```

This makes a hidden `.keel/` folder (so your project's own folders stay what people see) with todos, RCAs, releases, a changelog, projects and docs, and the workflows that go with them. If the folder is a git repository, Keel asks where `.keel/` should live: in that repository, or out of it (see [where `.keel` lives](#where-keel-lives-and-keeping-it-private)); either is fine, and the question has no default. Its `local/` folder (the audit log) is git-ignored already.

**3. Try it by hand**

```sh
keel add todos first-todo --title "Try Keel" --description "Add one todo and move it along."
keel move todos first-todo in-progress
keel list todos
keel search keel
keel history                 # who changed what and when (add a collection and id to narrow)
keel briefing               # what is in flight, per project
keel doctor                 # checks every file; "0 errors, 0 warnings" is what you want
```

Wherever a collection is asked for you can give its id or its title, in any case (`keel list Todos`). A name that matches nothing lists the valid ids.

**4. Connect an AI agent**

For Claude Code (use the absolute path of your project's `.keel` folder):

```sh
claude mcp add keel -- keel mcp --workspace /absolute/path/to/your-project/.keel
```

Add `--read-only` after `keel mcp` if the agent should only read and search. Codex, Gemini CLI and others read MCP servers from their own settings: the command to register is `keel mcp --workspace /absolute/path/to/your-project/.keel`; check each tool's current documentation for where it goes.

**5. Tell the agent how to use it**

```sh
keel init-agent --write skill        # Claude Code skills: how to use Keel, and how to onboard a folder
keel init-agent --write agents-md    # a marked block in AGENTS.md (Codex and others)
keel init-agent --write all          # both of those
keel init-agent --write hooks        # session start: Claude Code runs the briefing for you
keel init-agent --write mcp          # register Keel's tools for Claude Code in .mcp.json (needs `keel` on PATH)
```

The `hooks` option adds one `SessionStart` hook to `.claude/settings.json` (keeping everything else in the file, and refusing a file it cannot read) that runs `keel briefing --hook`, so every session starts with what is in flight, each project's git branch and uncommitted files, and the workspace's health, without the agent having to remember to ask. It needs `keel` on your PATH (`uv tool install` puts it there) and is the only option that touches settings, which is why `all` does not include it. Without `--write` the command only prints the text. The instructions are generated from the tool specs, so they always match the tools, and rerunning replaces only the marked block in `AGENTS.md`.

**The agent has no Keel tools?** The `mcp` option writes `.mcp.json`, a new file in your project that git does not track yet: commit it to share the setup, or add it to `.gitignore` if it is only yours. Claude Code does not use a project's MCP server until you approve it once: `claude mcp list` shows it as *Pending approval*. Start `claude` in the folder and approve `keel` when it asks, or run `/mcp` inside a session; the choice is kept in `.claude/settings.local.json`. The MCP step of `keel setup` stays pending, and `keel doctor` warns, while it is waiting (it cannot be certain, since the approval is Claude Code's to record), and if you rejected it by mistake, `claude mcp reset-project-choices` asks again. Meanwhile the `keel` command line does everything the tools do, and the session-start text tells the agent so. `keel upgrade` never writes `.mcp.json`; only `keel init-agent --write mcp` and the Setup page do.

**6. Ask the agent**

Start your agent in the project and try: "what is open in this project?", "add a todo to fix the login retry, high priority", "move fix-login to testing". The agent calls `briefing` first, then searches, then changes things; a move that breaks a rule is refused with the reason, and every change is recorded in `.keel/local/audit.jsonl`.

## One command center for many projects

Keel is built for a single folder that holds several projects, the way a team or one person keeps one place above many repositories. Put the workspace at that folder and start your agent there:

```
my-command-center/         <- run Claude Code here; this folder holds .keel/
  .keel/                   <- todos, RCAs, releases, docs, accounts for every project
  android/                 <- a project (its own git repo, if you like)
  blog/
  project2/
```

Register each project once, with its folder, then tag its work with `project`:

```sh
keel add projects android --title "Android app" --description "The Android client." --path android
keel add todos fix-login --title "Fix login" --description "Fails on retry." --field project=android
keel briefing --project android   # that project's work, what is unassigned, and every project's counts
keel briefing --all               # the whole command center
keel search login --project android
```

An item belongs to a project through its `project` field, or because its `path` lies inside the project's folder (so a doc under `android/` belongs to android without any field). In the agent, the same is `briefing`, `list_items` and `search` with `project`. Started inside a project folder (say `android/app`), `briefing` focuses on that project by itself; started at the hub it shows everything, and the agent narrows down when you say "work on android". Keep work for different companies in separate workspaces: Keel never reads across them.

## Onboarding: the first time, and every time after

The first session in a folder is for teaching Keel what is there, so later sessions start informed.

```sh
keel discover            # a dry run: lists the project folders (git repositories or folders with a build file)
keel discover --apply    # registers them in the projects collection
keel projects --root projects --ignore docs   # folders under projects/ are suggested
keel projects --track android ios             # you choose which ones Keel tracks (--untrack to stop)
keel projects --auto                          # or: every folder there is a project at once, nothing to choose
```

`discover` is a plain scan, with no AI: it reads the git branch and remote (credentials are stripped), guesses the stack from files such as `build.gradle`, `package.json` or `pyproject.toml`, and takes the description from the README. It looks two folders down and skips hidden and dependency folders.

The reading is the agent's job. With the session hook installed, the briefing says when onboarding is pending: folders not yet registered, projects with no docs, or docs gone stale. The agent then offers to follow the `keel-onboard` skill (the same steps are in the `AGENTS.md` block for other agents), and after you agree it:

1. registers the projects you confirm,
2. reads each project and writes `structure.md`, `architecture.md`, `conventions.md` and `commands.md` under `.keel/docs/<project>/`, plus `.keel/docs/hub/structure.md` for the folder above the projects,
3. registers each file as a docs item with the paths it `watches`, and calls `mark_verified`, which records the commit it is true as of.

From then on the briefing flags a doc as stale when a commit touched one of its watched paths after that commit, and the agent refreshes it from the git history and verifies it again. Nothing in a project's own source is ever changed. Workspaces made before this feature get the new docs fields with `keel preset tracker`.

## Hear from Claude Code on Telegram, once for every project

Set this up once for your machine and every project, new ones included, uses it. When Claude Code stops, needs you or hits an
error, a short message arrives on your phone, and a reply continues the same session.

```sh
keel extensions add telegram
```

It asks for your bot's token (make a bot in Telegram with @BotFather: `/newbot`; the token is shown only as you paste it, nothing
appears on screen), then tells you to open the bot and send it any message, and does the rest. The token is kept in
`~/.config/keel/telegram.key`, readable only by you, outside every project and never committed. Prefer your own store?
`--token-env NAME` or `--token-keychain NAME` use that instead.

That checks the bot, finds your chat, sends a test message and adds three hooks (`Stop`, `Notification`, `StopFailure`) to your own
`~/.claude/settings.json` (a backup is kept; your other hooks are untouched). Open `/hooks` in Claude Code once, or restart it.

- **What you get:** `✅ hub/main · 4m · 17:42` (the turn's length; `⏳` for a usage limit, `⚠️` for an error) with "Done." (or `--detail full` for Claude's last reply, `❓` when it ended on a question).
- **Replying:** after a stop the hook waits (up to 30 minutes, `--listen-minutes`) for your reply and hands it to Claude as its
  next instruction. A reply sent when nothing is waiting is kept in that project's inbox until its next stop. When your message arrives it gets 👀; when it reaches Claude it becomes 👌, and while Claude works the chat shows "typing". There is no extra message.
- **It never holds your session hostage.** It waits only while you are away from the keyboard (`--listen-when always` waits after
  every stop, for one hour only, to test at your desk), stops waiting the moment you touch the keyboard or mouse, does not wait while background agents or commands of that
  session are still running (a waiting hook would hold their reports back), ends on Esc, and has a hard time limit that ends
  before Claude Code would kill it. On a system that cannot tell whether you are there (anything but macOS) it treats you as away.
- **Allow / Deny on your phone (opt in):** `keel extensions set telegram --permissions on` makes a permission prompt arrive as a message with Allow and Deny buttons while you are away; your tap answers Claude Code. Nobody answering, you coming back to the keyboard, an error or Esc all leave the normal prompt in the terminal, and it never allows anything on its own. Only taps from your own chat count.
- **Commands from your phone:** send `/help` to see them. `/status` (keyboard, battery, who is waiting), `/todos` (the next five open todos, most urgent first) and `/keep` (listen for another full window) are answered by Keel at once without waking Claude. Any other `/name` runs the project's own approved Keel action of that name, or its `.claude/commands/name.md`, in the session, with the words after it as arguments (`/daily`, `/sync the api docs`). An unknown one is answered and never passed on.
- **Which project:** every message names its project. A reply to a message goes to that message's project; `@hub do the docs` goes
  to `hub`; a plain message goes to the one project waiting (or the last one that pinged you), and if several are waiting Keel asks
  which. Only messages from your own chat are read.
- **See and change it:** `keel extensions status` shows what is connected, whether the hooks are installed, what happens after a stop right now (and whether you count as away), and notes if another tool's Telegram hooks are installed in Claude Code. Keel handles only what is meant for it (a reply to one of its messages, `@project`, its own `/commands`, or a plain message while one of its sessions waits or just pinged) and leaves everything else unconfirmed for whoever it belongs to; the two only clash if they read the same bot, and then the fix is to give Keel its own bot. `keel extensions set telegram --listen-when always --listen-minutes 30 --detail full` changes behaviour without setting up again. `keel extensions disable-others telegram` is optional: it lists any other tool's Telegram hooks in Claude Code's settings and, once you type yes, switches them off (a backup is kept).
- **When something looks stuck:** `keel log` shows what Keel recorded, newest last (`--level warn` for trouble only). The hook
  writes a line for each step: the stop, the ping, why it did or did not wait, a reply delivered, an error. The log is about
  20 KB: new lines push the oldest out. It holds facts, never your messages, tokens or file contents. `keel doctor` mentions
  errors from the last day.
- **Per project:** `keel extensions off telegram --here` mutes one project; `keel extensions pause` stops everything on the machine;
  `keel extensions remove telegram` takes the hooks out again.
- **Privacy:** the token is only ever a reference (`env:NAME` or `keychain:NAME`). Telegram bot chats are not end to end encrypted:
  keep `status` unless you are happy with Claude's replies passing through Telegram. A failing hook never stops Claude Code; it
  writes to `~/.config/keel/telegram.log`.
- **One poller per bot:** a bot's messages can only be read by one program at a time, so switch off any other Telegram listener that
  uses the same bot (or give Keel its own bot).

## Answer the crew from your phone

When a crew job needs you, its message carries buttons: **Read it** (sends the whole document), **Approve**, **Send back** (your next reply is the correction), **Stop job**; after two rounds of review, **Another round** or **Accept as is**; for a question, **Use your recommendation**, or reply in your own words. A tap works once and only for its own question, and only from your own chat. A reply counts only for the question that is open now.

A message about Claude's session limit means the job is waiting: it keeps its session and carries on after the reset (or tries every 30 minutes when the reset time is not said).

## Unattended mode (experimental)

For work that goes on while you are away. On the web page, open **Settings → Telegram** and switch it on for the sessions you want: a crew job, or a Claude Code session (listed after its first message or stop). Only that click turns it on.

Switching it on for a Claude Code session updates Keel's hooks in Claude Code's settings (a backup is kept). Claude Code reads hooks when a session starts, so **the first time**, restart that session or open `/hooks` in it once: until then its permission prompts may stay in the terminal, or wait only 5 minutes.

While it is on:

- permission prompts of a chosen Claude Code session wait up to 4 hours for Allow or Deny, even when permission buttons are otherwise off, and nothing is ever allowed by itself;
- taps and replies are handled within seconds, and the computer does not idle-sleep;
- Telegram says when the lid closes or opens, the charger is unplugged, the battery is below 20% or the computer was asleep;
- `/status` shows it, with **Turn off** and a **Stop** for each running job.

It ends when the last chosen session ends, at 15% battery without a charger, after 12 hours, on **Turn off**, or 5 minutes after its background watcher dies. It changes no system setting.

**What it cannot do yet:** a laptop with its lid closed may still sleep, and work pauses until you open it. Holding the lid needs an administrator's setting that is being tried first (`docs/lid-test.md`). Do not put a running laptop in a bag. Windows is not offered. Linux readings are not tried on a real laptop.

## A topic for each project in Telegram

One chat for every project gets messy. Make a Telegram group, turn on Topics in its settings, add your bot to it as an admin with the Manage topics permission, then run `keel extensions link telegram` and send the code it prints (`/link 123456`) in the group. After that each project posts in its own topic, and what you type in a topic goes to that project, with no @name. Only your own messages count in the group. `keel extensions unlink telegram` goes back to the private chat.

## Finding the right tool, and permissions

- **`find_tool`:** not sure which tool does something? An agent says the task in plain words ("confirm that work is live", "save a script I keep repeating") and gets the best three to five tools and saved actions, with their arguments. It searches only what the server offers, so a read-only server never suggests a write tool, and it reads nothing off the machine.
- **Tools published elsewhere:** `keel registry add https://tools.eknath.dev/index.json` fetches a list of tools once and keeps a copy; `find_tool` then suggests them too, marked with their source and never run by Keel. `keel registry refresh` updates it, `remove` forgets it.
- **Permissions:** Claude Code asks before it runs a tool or command the first time. `keel permissions` lists the exact rules Keel's features need (the Keel tools, the read-only `keel` commands, and a git push of `main` if you use Telegram replies) and where each stands; `keel permissions add` writes them to `.claude/settings.local.json`, not committed, after you type yes at a terminal. An agent cannot write them. `keel permissions decline` stops setup asking.

## Send messages: Telegram, Cliq and email

Keel can send a message out (a briefing, a report, a note) without you writing a script. Sending is off until you set up a connector, and the connector settings are personal: they live in `.keel/local/connectors.json`, which is git-ignored, and hold only the *names* of environment variables, never a token.

```sh
export KEEL_TELEGRAM_TOKEN=...        # your bot's token, from @BotFather; set it in your shell or .env
keel connect telegram --name me --token-env KEEL_TELEGRAM_TOKEN --chat me=123456789
export KEEL_CLIQ_QA_WEBHOOK=...       # a Cliq channel webhook URL (it contains a key)
keel connect cliq --name qa --webhook-env KEEL_CLIQ_QA_WEBHOOK

keel connectors                       # what is set up, and whether each variable is set
keel send me --text "Build is green"  # you are the confirmation: it sends now
keel send me --briefing               # send today's briefing
keel send qa --stdin < summary.txt

keel connect email --name mail --host smtp.example.com --from me@example.com \
  --to me=me@example.com --username me@example.com --password-env KEEL_SMTP_PASSWORD
keel send mail --to me --subject "Weekly report" --text "See attached." --attach weekly.pdf
```

Prove each one works before you rely on it: `keel connectors check` connects with every connector without sending anything (Telegram: the token is accepted and the bot is named; email: it logs in; Cliq: the address is shaped right), `keel connectors check NAME` does one, and `keel connectors chats NAME` lists the chats that have written to a Telegram bot, so you pick a chat id instead of looking it up. The web page's **Connectors** page does the same with a guided setup per kind, a live "is the secret set?" check, a chat picker and a test message.

To see every secret the workspace refers to in one place (secret fields on items and connectors), run `keel secrets` or open the **Secrets** page: each is listed once with where it is used and whether it is set, missing ones first, with the command to save it on this machine. It never shows a value.

Email takes a host, a From address, named recipients, `--security starttls|ssl|none` (`none` only to this machine) and, if the server wants a login, a username and the place holding the password.

The secret lives in one of two places: an environment variable (`--token-env`, `--webhook-env`, `--password-env`) or the system keychain (`--token-keychain NAME`, `--webhook-keychain NAME`, `--password-keychain NAME`). Settings only ever hold the name. For the keychain, add the entry yourself under service name `keel`; on macOS that is `security add-generic-password -s keel -a NAME -w` (the final `-w` makes it ask for the value, so it never appears in your shell history). Linux uses `secret-tool` (libsecret); Windows has no supported keychain yet, so use an environment variable there. Keel only checks that a keychain entry exists; it reads the value at the moment of sending.

For an agent, `list_connectors` shows the names it may use (never a token, address or chat id) and `send_message` sends. The default is **confirm** mode: the agent's first call returns a preview of exactly what would go out, and only an identical second call sends, so you see the text twice, once before it leaves. Only the chats you named can be addressed, secret values are removed from the text, long text is split to fit, at most 20 messages an hour go out, and each send is audited by connector and target, never by content. `--read-only` removes the send tool.

## PDF reports

```sh
keel report notes.md --title "Weekly status" --name weekly     # Markdown file to .keel/local/reports/weekly.pdf
keel report --briefing --name briefing                          # the briefing as a PDF
keel send me --attach weekly.pdf --text "Weekly status"         # send it
```

The PDF is made by a Chromium-based browser already on your machine (Chrome, Chromium, Edge or Brave, found automatically; set `KEEL_BROWSER` to a path to choose one), so there is nothing to install for Keel itself. It runs headless in a throw-away profile, never touching yours, and the page is allowed to load nothing from the network. Markdown supports headings, lists, tables, quotes, code, bold and italic, and links; raw HTML and images are not rendered. For an agent the tool is `render_report`, and a message can attach only the PDFs made that way (`attachment`), so an agent cannot send any other file off your machine. Reports are kept in the git-ignored `local/` folder.

HTTPS and email use your operating system's certificate store (the small `truststore` package), so a company network that re-signs traffic with its own certificate works once your machine trusts it. Plain Python does not, which is why a naive script fails there with "self-signed certificate in certificate chain".

## Bring in what you already have

Importers never write unless you pass `--apply`, never overwrite unless you pass `--overwrite`, and give each item an id derived from its content, so running one twice changes nothing.

```sh
keel import checklist backlog.md --collection todos --project blog     # "- [ ]" / "- [x]" bullets
keel import docs notes/ --collection docs --root . --tag notes          # one item per Markdown file
keel import json projects.json --collection projects --id-key id --title-key name --field stack
```

Options every importer takes: `--state S` gives every imported item that state, as it is, with no walk through the workflow (for history that is already live); `--set NAME=VALUE` (repeatable) gives every item a field, for example `--set type=release`. `import docs` also takes `--project NAME` and `--kind KIND` (the `project` and `kind` fields, so the briefing and onboarding recognise the docs).

Two things to know about `import docs`:

- **It links, it does not copy.** An item keeps the file's path, its title and a one-line description. The text stays in the source folder, so deleting or moving that folder leaves items that point at nothing.
- **`--root` should be the folder that holds `.keel`** (usually `.`). Paths are stored relative to it, and the doctor looks for each file there. An item's id comes from its path, so importing again with a different `--root` makes new items instead of repairing the old ones; delete the stale ones (`keel delete`), or import again with the right root. The dry run warns when the linked files cannot be found.

A dry run also warns about a checklist imported without `--project` into a workspace that has registered projects (the items would have no project, so the briefing cannot group them).

Run without `--apply` first: it prints what would be created, and any warnings. Then run `keel doctor`. Anything specific to your folder layout belongs in a small script that calls these commands, not in Keel.

## Make it yours: your own categories

A collection is a folder with a `collection.json`. Create `.keel/collections/test-accounts/collection.json`:

```json
{
  "schema_version": 0,
  "id": "test-accounts",
  "title": "Test accounts",
  "description": "Accounts used by tests and demos. Passwords are references, never values.",
  "view": "table",
  "sensitive": true,
  "fields": [
    { "name": "email", "label": "Email", "type": "text", "required": true },
    { "name": "password", "label": "Password", "type": "secret" }
  ]
}
```

Field types: `text`, `url`, `number`, `date`, `tags`, `path`, `secret`. Then add items (an agent can add collections too, with the `add_collection` tool):

```sh
keel add test-accounts staging-admin --title "Staging admin" --description "Admin of staging." \
  --field email=qa@example.com --secret password=env:STAGING_PW
```

**Secrets are never stored.** A secret field holds only a reference (`env:STAGING_PW`); the value stays in your environment or `.env`. Agents see `••••`, and every tool result and error is scrubbed of any referenced value. `"sensitive": true` masks every field of the collection. Items can have sub-items (`--parent`), links (`--url`) and a file they describe (`--path`). To give a collection a lifecycle, add a workflow (see `.keel/workflows/` after `init --preset tracker` for examples, and [`spec/`](../spec/README.md) for the format).

## Actions and their page

An **action** is a Markdown file and usually a script in `.keel/actions/`: a chore worth keeping. Ask your agent to save one, and from then on you can run it yourself, with no agent: on the **Controls** page of `keel ui`, or in a terminal with `keel run publish --arg go=yes`.

```
---
title: Preview a site
description: Run one site locally with drafts, until stopped.
tier: read
run: preview.sh
args: site
arg.site: Which site to run
choices.site: blog, docs
background: true
---
Stop it when you are done.
```

`arg.site` is the hint shown beside the field, `choices.site` is the list to pick from, and `background: true` keeps it running until you stop it.

The script can read each argument as `KEEL_ARG_<NAME>`, so wrapping a script you already have is one line (`preview.sh`):

```sh
exec bash scripts/serve.sh "$KEEL_ARG_SITE"
```

- **Servers, pollers, long jobs.** With `background: true` there is no time limit. The Actions page shows each running copy with its state, its log, an **Open** button for a local address it printed, and **Stop**. It keeps running after you close the page or end the agent session. From a terminal: `keel run preview --arg site=blog`, `keel actions running`, `keel actions log preview`, `keel stop preview`. Needs macOS or Linux.
- **Switching off.** `keel actions off <id>` (or the page) stops it from running or listening, and stops running copies. It stays off even if the action is saved again. What you switch off, your agent cannot switch back on.
- **Skills.** The page and `keel skills off <name>` switch a skill in `.claude/skills` off, using Claude Code's `skillOverrides` setting; restart a session that is already running.
- **Limits.** A script that asks questions at a prompt will not work: it gets no terminal. Nothing is restarted or started at boot; for a schedule, have `cron` call `keel run`.

## What an agent can and cannot do

- It can read, search, add, update and move items, run the doctor, and send a message through a connector you set up, after a preview.
- It cannot delete: there is no delete tool. It retires an item by moving it to a final state; `keel delete` is yours.
- It cannot see a secret value, and cannot change state without passing the workflow's rules.
- It can run, stop and switch actions and project skills, but it cannot switch back on what you switched off.
- It cannot choose where `.keel/` lives or push the workspace's repository: `keel private` and `keel sync` need your typed yes at a terminal (or a click on the Setup page), and no tool does either.
- Every write is audited (tool, target, outcome, never a value). `--read-only` removes the write tools entirely.

The tools are defined in [`spec/mcp/`](../spec/mcp/), one file each, and listed on the specs page.

## Modes (ways of working)

A **mode** is a named way of working an agent follows: plan, design, dev, review, audit, release, debug. It is a Markdown file with a short frontmatter and the instructions as the body:

```
---
title: Review
description: Review a change for correctness, tests, security, readability and scope
# optional: the most an agent may do (read or write)
tier: read
# optional: or name the Keel tools it may use
tools: briefing, search
# optional: a collection, or collection/id, to load with the mode
context: docs
# optional
rules:
  - Do not edit files; report findings with where and why.
---
1. Correctness: ...
```

**Your file wins, and Keel only rewrites what it generated.**

- The built-in modes live in Keel itself, so a new release improves them with nothing to overwrite. They are common-practice starting points (for example review checks correctness, tests, security, readability and scope; audit is read-only; plan analyses, asks only what is really yours to decide, writes a brief plan and waits for approval), not a certified standard. Nothing is copied into your project until you ask.
- Your modes are files in `.keel/modes/<id>.md`. Keel never rewrites or deletes them, and a file with a built-in's id replaces that built-in. `keel modes new standup` starts one; `keel modes fork review` copies a built-in and records what it was based on, so `keel modes diff review` can show what the built-in changed since. Keep yours or adopt the new one (on the Modes page); adopting keeps your old file in `.keel/modes/.history/`.
- A mode can only **narrow** what an agent does. `tier: read` allows only the read tools (and, in the Claude Code command, removes the editing tools); `tools:` names exactly which Keel tools. It never grants anything.
- **One definition, three outputs.** `keel modes sync` previews and `--write` generates: Claude Code commands in `.claude/commands/<id>.md` (type `/review`), a short list of the modes in `AGENTS.md` (between its own markers), and, with no files at all, one MCP prompt per mode (`mode-review`) from `keel mcp`. Generated files are stamped like the other agent files: `keel upgrade` and `keel update-agent` refresh the ones Keel wrote, keep one you edited by hand (edit the mode instead), and skip a file you wrote yourself under the same name. Nothing is ever deleted.
- **Agents can propose, not decide.** The `list_modes` and `get_mode` tools read modes (`get_mode` resolves the mode's context to a token budget). `draft_mode` stores a proposal in `.keel/modes/.drafts/`, inactive; you approve, edit or reject it on the **Modes** page of `keel ui` (or `keel modes approve ID`). Approving over a file of yours keeps the old one in `.history/`. A declined or approved draft is moved aside, not deleted.

Honest limits: in Claude Code the restriction lasts only for the turn the command runs (it clears when you send your next message). Its command frontmatter only has `disallowed-tools` to restrict (its `allowed-tools` pre-approves, which would widen, so Keel never writes it); the other outputs state the limits in words, which an agent follows but nothing enforces. Keel does not yet enforce a mode on the server.

## Work by stage, and the changelog (the command-center preset)

You work through your agent, not the command line. Install the preset once (`keel init --preset command-center`, or "set up Keel with the command-center preset" to your agent), and from then on you talk to the agent: it moves work with `move_item`, and the session briefing tells it what is in flight and what needs your attention.

The preset adds **Now**, where work moves through the stages *planning, ready for implementation, implementation, testing, on hold, ready, completed* (and *archived* for dropped work), and a **changelog** whose rows have a date, type, project, version and a status that runs *dev, testing, mr, qa, ready, live*. The **Backlog** is the Todos collection: an item is pulled into Now when work starts. With `--dod`, work cannot move to testing before a changelog row names it in its `entry` field.

Now never bloats. An entry in Completed or Archived whose stage began more than the retention period ago (90 days unless you change it) is due to overflow. When some are due, the briefing says so at the start of the session; the agent shows you the list (`overflow_due`) and, if you agree, calls `overflow`. Each becomes a changelog row with its title, full description, date, type, project, release, plan, priority and sub-item hierarchy, and leaves Now. Entries in any other stage never overflow, however old, so an entry on hold or in planning stays. If a changelog row already names the entry, that row is the record. A parent entry waits until all its sub-items are also finished and old. Each call is written to the audit log. To change the period, tell the agent ("keep finished work for 60 days"; it calls `set_retention`). Read-only agents can look but not move anything.

For scripts and hooks the same exist as commands: `keel overflow [--days N] [--apply]` (a dry run without `--apply`) and `keel retention [DAYS]`.

## Checking and repairing a workspace

```sh
keel doctor            # read every file; reports errors and warnings, writes nothing
keel doctor --deep     # also call every read tool once (probes) and check the installed core for edits
keel doctor --fix      # make the safe repairs, with a backup
keel doctor --undo     # put back what the last --fix changed
```

`--deep` tells you if a tool fails or is slow against your real data, and warns "modified core" if files of the installed Keel were edited (put changes in the workspace instead, or reinstall). A source checkout reports nothing for the edit check.

`--fix` does two things only: it moves leftover `.tmp-` files from an interrupted write into `.keel/local/repair-backup/` (never deletes them), and adds `local/` to `.keel/.gitignore` if it is missing. It never touches an item, collection or workflow, and `--undo` reverses it. Anything else the doctor finds, it reports and leaves to you.

## Ask about any project: the chat

The **Chat** page of `keel ui` is one conversation about all your projects, for a quick question, a debate or some
research. It stays when you reload the page or restart `keel ui`.

- It reads the folder that holds your projects and Keel's records, and searches the web. It opens a web page only on
  a site whose address you typed in the chat.
- It changes nothing and never reads `.env` files. When something should change, it shows a card with the project
  and a prompt you can edit. **Start crew** on the card is the only thing that makes a job.
- **Model** applies from your next message, and each answer says which one wrote it. Changing model in a long
  conversation costs more for that first answer.
- **Stop** ends an answer. If your Claude limit is used up, it says when to try again.

Your budget in the crew settings applies to each answer, and the total so far is at the top of the page.

## Hand a job to a project's agent

`keel ask @project what to do` adds a todo for that project and queues it for the crew: headless Claude Code agents
that work one todo per project, in parallel. Add `--run` to start now, or run `keel crew run`.

```sh
keel ask @website add an export button --run
keel crew status
keel crew answer website-add-an-export-button "CSV only"
```

A job runs only in a repository with `keel guard install` done and nothing uncommitted. The agent commits, cannot
push, and leaves the todo in testing for you. A question reaches you on Telegram if you linked it.

### Start from the backlog

A todo that is already on your board can be the job itself, so you do not type it twice. On the web page, press
**Start crew** on its card or its page. The Crew form opens with `@backlog:` and the item's code (its id, shown on
its page) already written. Add any words of your own, such as what to leave out, and send. Nothing starts before
that.

You can also type `@backlog:` in the form and pick an item, or name it from a terminal:

```sh
keel ask @website "@backlog:website-fix-login keep the old address working"
keel ask @website '@backlog:"Fix login redirect"'
```

The quoted form takes the item's exact title. Name several items and the first becomes the job, while the others
are copied in as part of the work. You move those others on the board yourself.

The job is given a copy of each item: title, code, text and acceptance criteria, as they were when you sent it.
Editing the item later changes nothing in the job. A finished item (testing, done or dropped) is reopened only if
you say yes. Deleting such a job keeps the item.

A reference that matches nothing, or is only half typed, is refused and nothing starts. Your words stay in the
form, so you can correct it.

### Limits in the job's own words

Two lines change how a job runs. `Budget: $2` is that job's spending limit. `Files:`, with paths or `any`, says what
may change: after the job, its page lists changed files that the line did not name. A `Goal:` line becomes the job's
title.

### What its agents may run

Agents that build start with a short list of commands: git (never a push), `uv run`, `npm`, `pytest` and a few more. For
anything else they need your yes, once for each project:

- The plan lists the commands the work will run. **Approve and allow** covers them before the work starts.
- A command that is refused later is asked about where you see the job, and on the phone: **Allow and go on**.
- **Allow everything**, for one project or for all under **Crew**, **Roles and platforms**, stops the asking. Agents then
  run any command as you, on your computer. Use it for work whose words come from you, not from strangers' issues.

Whatever you allow, the guard still refuses pushes, new branches and changes to itself, and agents that only read stay that
way. The guard is a rail, not a sandbox. What you allowed is kept in your own Keel folder, never in the workspace, and can
be taken back on the same page.

### One goal, many tasks

*After 0.1.0a11: this is in the code on GitHub and comes with the next release.*

For something bigger than one job, choose **Goal** in the Crew form, or run `keel crew plan shop "Let people download
the product list"`. What happens:

1. **It plans.** An agent reads the projects, changes nothing, and splits the goal into at most six jobs. It says
   which wait for which, and what it assumed where only you could know.
2. **You approve once.** Untick a job, change its words or how it is worked on, or say what to change and let it plan
   again. Nothing runs before you press **Start**. The plan lists the commands
   its jobs need, so the same yes allows them.
3. **The jobs run in order.** Each starts by itself when the ones it needs are finished, and is told what they left
   behind. You are asked only for permissions and decisions that are yours. A job that failed or was dropped holds
   the ones that need it; you can start those without it.
4. **The result is checked.** When all are through, another reading agent compares the files with your goal. It says
   **Reached**, or what is missing with the jobs that would finish it, again for your yes.

**Stop** holds everything that is not finished, and **Go on** carries on from there. Nothing is ever pushed. With
Telegram linked, you hear when the plan is ready and how it ended.

## Your GitHub issues

An issue that sits only on GitHub is easy to miss, whoever filed it. The **Issues** page of `keel ui` lists the open
issues of every tracked project that has a GitHub repository, and of the workspace's own. `keel issues` prints the
same, and the briefing has one line with the counts, so your agent knows they are there.

Turn on the GitHub add-on first (Settings, Add-ons, or `keel addons on github`). It uses the token you give it, or your
`gh` sign-in when you give none. Nothing is copied into your records: the list is read
again when it is more than five minutes old or when you press **Refresh**, so a closed issue simply drops off.

**Start crew** on an issue fills the Crew form with it. Read it, then send it or not. The job asks for `Fixes #N` in
the commit message, which closes the issue when you push. Anyone who can open an issue wrote its text, so Keel marks
it as information for the agent, lets it set no budget or files, and never starts a job by itself. The briefing
quotes none of it.

**Discussion** shows the issue's text and comments, read when you open it and not kept. Below them you can post a
**Comment**, or **Close issue** as done or not planned, with what you typed as the last word. Both go to GitHub under
your own name, only on your click: no command, MCP tool or agent can do either.

## Pull requests: review and merge

The **Pull requests** page lists what is open on the same repositories, with the author, branches, size, checks and
whether it conflicts. The briefing counts them too.

**Review** queues a crew job that only reads. Keel fetches the change into a private ref, so your checkout and
branches stay as they are, and the agent reads the diff and writes a report: what it does, bugs, missing tests, risks
and a verdict. It runs none of the change's code, has no way to the web and posts nothing on GitHub.

**Merge** is your own click, after a confirmation that names the pull request and the branch it goes into. It merges
on GitHub exactly the commit you were shown: if more was pushed since, it refuses. A draft or a conflict cannot be
merged, the branch is not deleted, and no agent or MCP tool can reach the button. Your local folder is unchanged
until you pull.

Issues and pull requests come from whichever add-on reads your git host. GitHub's comes with Keel; for another host, see
[Add-ons](addons.md).

## Numbers, and what could be better

The **Numbers** page counts what the crew costs, by role and job, how many turns fail or ask, and what your own
conversations use, against the period before. `keel improve` prints the same.

**Look now** asks Claude one question about those numbers, the failed turns, the logs and what you rated. It has no tools
and an empty folder, so all it knows is that text, with secrets taken out; it costs at most $1, usually a few cents. A
suggestion that names no evidence is dropped. For each one you choose: **Add to backlog**, **Dismiss**, or, when it is
about Keel itself, **Report to Keel**, which opens GitHub's own form filled in, for you to read and send. A report that
names one of your projects is refused.

**Another assistant** gives you the same question to paste anywhere (`keel improve question`), and reads the answer back
(`keel improve take`).

To find out whether one way of working is worth more than another, do the same task in both: see [Evals](evals.md).

## Add-ons

An add-on connects Keel to another service: a git host, a chat, a memory. It is a small program in any language that Keel
starts for one question and that then ends. GitHub, Discord, Smriti and Sabha come with Keel, switched off. You read an
add-on's files before you allow them, and Keel asks again when one changes. An add-on runs with your rights, so allow only
what you trust. To write one, see [Add-ons](addons.md).

## Your memory in every briefing (Smriti)

[Smriti](https://projects.eknath.dev/smriti/) keeps what every agent should know about you: preferences, goals,
to-dos and notes. Connect a machine once, in `~/.smriti.env`, readable by you only:

```sh
export SMRITI=https://your-server/api/v1/smriti
export SMRITI_KEY=your-key
```

Then `keel briefing`, the `briefing` tool, the session-start hook and crew agents include it, for any model that
reads the briefing. It is left out of the web page, reports and sent briefings. To save or search from a model, connect
it to Smriti's MCP server (`.../api/v1/smriti/mcp`).

## Commands

| Command | What it does |
|---|---|
| `keel init [--preset tracker]` | create a workspace (default folder `.keel`) |
| `keel context` / `collections` | what the workspace holds |
| `keel briefing [--project P \| --all]` | what is in flight, for a project or the whole workspace, and what onboarding is pending |
| `keel discover [--apply]` | find the project folders and register them |
| `keel feedback search\|add\|repo` | report a problem or idea on the Keel repository: a duplicate check, a dry run by default, `--submit` to send |
| `keel whats-new [--since VERSION]` | what changed in Keel since a version (the briefing shows it once after an upgrade) |
| `keel setup [--mode ask\|auto]` | what is left to set up and how agents treat each decision (the `setup_status` tool shows the same list) |
| `keel projects [--root DIR] [--track IDS] [--untrack IDS] [--ignore A,B] [--auto]` | list the projects and found folders; choose which folders are tracked (`--auto`: all of them, with no step) |
| `keel preset tracker` | install or update the tracker preset in an existing workspace |
| `keel list <collection> [--state S] [--project P]` / `show <collection> <id>` / `search <words> [--project P]` | read |
| `keel list ... [--fields a,b] [--format tsv\|compact] [--count] [--group-by F]` / `search` / `show --fields` | read, in less space: only the fields you name, one line per row, counts, groups |
| `keel batch FILE\|- [--dry-run]` | write: many add/update/move operations from JSON Lines, all or nothing; a dry run proves it would work |
| `keel list ... --where FIELD=VALUE` | only items whose field has the value (repeatable; `*` set, `!` not set), e.g. `--where assignee=human` |
| `keel briefing [--budget TOKENS] [--since-last]` | what is in flight; `--budget` leaves out the least important lines to fit, `--since-last` shows first what changed since the last time. The session-start hook uses a default budget of about 1,200 tokens; to also get the changes there, change its command in `.claude/settings.json` to `keel briefing --hook --since-last` |
| `keel verify <collection> <id> [--yes] [--timeout S]` | run the item's `verify` command in its project folder, then record pass or fail and the commit on the item. Needed before a move that carries the `require_verified` rule (turn it on with `keel init --preset tracker --verify` or `keel preset NAME --verify`) |
| `keel start <collection> <id> [--branch B] [--to STATE]` / `keel note <collection> <id> TEXT` / `keel done <collection> <id> [--note T] [--no-changelog]` | the work lifecycle: start claims, moves into work and records a branch; note appends a dated line the next session reads first; done writes the changelog row (with the commit), walks to the final state with every rule checked and releases the claim. All or nothing |
| `keel claim <collection> <id> [--minutes N] [--force]` / `keel release <collection> <id>` | claim an item so no one else works on it (default four hours); someone else's update or move is refused, naming the holder, unless `--force`. Set `KEEL_ACTOR` to name a session |
| `keel upgrade [--dry-run] [--undo] [--force]` | after installing a newer Keel: back up the workspace, apply data migrations (all or nothing), refresh the agent files, run the doctor. `--undo` restores the backup |
| `keel update-agent [--dry-run] [--force]` | refresh the skills and AGENTS.md block Keel wrote when they are out of date; a file you edited is kept unless `--force` |
| `keel modes [new ID \| fork ID \| diff ID \| sync [--write] \| approve ID \| reject ID \| none]` | ways of working (plan, review, audit ...): list them, make or fork one, see what a built-in changed since you forked it, preview and generate the Claude Code commands and AGENTS.md section. See [Modes](#modes-ways-of-working) |
| `keel agent-guide` | read: a one-page guide for an AI agent (collections, states, commands, JSON shapes, common tasks), generated from the workspace |
| `keel schema [collection]` | read: fields, states, allowed moves and an `add` example for a collection |
| `keel add` / `keel update <collection> <id> [--title T] [--description D] [--field N=V] [--tag T] [--parent P \| --clear-parent]` / `keel move <collection> <id> <state> [--through]` / `keel mark-verified <collection> <id>` | write; the same checks as the agent's tools. `update` changes only what you give (`--tag` replaces all tags); the state changes only through `move` |
| `keel delete <collection> <id>` | people only; asks, or needs `--yes` outside a terminal |
| `keel import checklist\|docs\|json` | bring existing files in |
| `keel overflow [--days N] [--apply]` / `keel retention [DAYS]` | move finished work from Now into the changelog; show or set the retention (default 90 days) |
| `keel doctor [--strict] [--deep] [--fix] [--undo]` | check every file; exit 1 on errors. `--deep` adds probes and the core-edit check; `--fix` and `--undo` are described under [Checking and repairing](#checking-and-repairing-a-workspace) |
| `keel connect telegram\|cliq\|email` / `connectors` / `send <connector>` | set up where messages may go, list them, send now |
| `keel report [FILE \| --briefing]` | make a PDF report |
| `keel init-agent [--write skill\|agents-md\|hooks\|mcp\|all]` | agent instructions |
| `keel private [--keep \| --remote ADDRESS \| --clone ADDRESS] [--only-keel]` | where `.keel/` lives: in the project's repository, or in one of its own that the project ignores; at a terminal, after a typed yes (see [where `.keel` lives](#where-keel-lives-and-keeping-it-private)) |
| `keel save [-m MESSAGE]` / `keel sync [--dry-run] [--no-push]` | commit the workspace's own repository (local); bring in what a remote has, check it and send yours, after you read it and type yes |
| `keel run <id> [--arg N=V]` / `keel stop <id>` / `keel actions [list\|running\|log ID\|on ID\|off ID]` | run saved actions, stop the ones that keep running, switch them off and on (see [Actions](#actions-and-their-page)) |
| `keel skills [list\|on NAME\|off NAME]` | the project's Claude Code skills and their switches |
| `keel mcp [--read-only]` | the MCP server on stdio |
| `keel ui [--port N] [--no-open]` | the web UI, opened in your browser |
| `keel issues [--refresh]` | open issues of your projects, read through a code add-on |
| `keel addons [list\|on\|off\|add\|allow\|set\|check\|remove\|use-chat]` | connections to other services (see [Add-ons](addons.md)) |
| `keel hooks [list\|pause\|resume\|...]` | actions that run on an event (see [Hooks](hooks.md)) |
| `keel improve [look\|question\|take]` | numbers on how the work goes, and what could be better |
| `keel eval [run\|report]` | the same task done in different ways, compared (see [Evals](evals.md)) |

Every command finds the workspace from any folder inside the project; `-w PATH` or `KEEL_WORKSPACE` overrides. `--json` prints JSON.

## Work and personal on one machine

A profile says what a folder's work uses: which Claude account, which Keel home (Telegram, running sessions), which memory and which variables file. It is kept on your machine, in `~/.config/keel/profiles.json`, never in a workspace, so a cloned repository cannot choose your account.

Add one for each side, with your own folders and names. Work, kept apart:

```sh
keel profile add work ~/work \
  --set CLAUDE_CONFIG_DIR=~/.claude-work \
  --set KEEL_HOME=~/.config/keel-work \
  --set PAI_FILE=~/.config/pai/work.env \
  --set SMRITI_ENV=/dev/null \
  --unset SMRITI --unset SMRITI_KEY
```

Personal, so that a terminal carrying work settings cannot leak them into it:

```sh
keel profile add personal ~/personal --set CLAUDE_CONFIG_DIR=~/.claude-personal --unset KEEL_HOME --unset PAI_FILE --unset SMRITI_ENV
```

`SMRITI_ENV` names the file Smriti's address and key are read from and `PAI_FILE` the one pai keeps your variables in: give each side its own file, under any name you like. `--set` refuses a variable that looks like a secret; put secrets in those files.

A profile applies to every `keel` command for a workspace inside its folder: the command line, `keel ui`, the crew, the MCP server and the Claude Code hooks. The workspace decides, not the terminal, so `keel ui -w ~/work/.keel` from anywhere still uses the work account. The nearest folder wins when profiles are nested.

It does not change your terminal. Start Claude Code through it, or anything else that should see the same settings:

```sh
keel profile run claude
```

`keel profile ls` lists them, `keel profile show` says what applies where you are, and `keel profile remove work` forgets one. In a new work folder, `keel init` makes its workspace; `keel ui` there serves that workspace alone.

## What is not there yet

Be clear about the gap between this and a full project command centre:

- **Hooks work with Claude Code only.** For other agents the `AGENTS.md` block tells the agent to call `briefing` first, which is less reliable than a hook.
- **Email and Cliq only send.** Telegram, and a chat add-on, also bring your replies back.
- **A partial UI**: the UI has no RSS reader; no sprints with carry-over.
- **The doctor repairs two things only**: leftover temp files (moved aside, never deleted) and a missing `local/` line in `.gitignore`. Everything else it reports and leaves to you.

## Design and principles

- **Spec first.** The JSON Schemas in [`spec/`](../spec/README.md) are the product; the Python code implements them, and contract tests keep the two together. Another implementation could follow.
- **Two layers.** An installed core and your workspace (data, config). Customising never means editing the core.
- **Flexible at the edges.** A few building blocks (collections, workflows, rules, tools); everything else is data.
- **Safe by default.** Secrets are references; agents cannot delete; writes are audited.

The full design, including parts not built yet, is in [`docs/design.md`](design.md).

| | Milestone |
|---|---|
| M0 | Repository scaffold, CI, secret scan, schemas, contract tests (done) |
| M1 | Data layer, collections, items, sub-items, secrets, search, workflows and rules (done; sprints later) |
| M2 | MCP server: generic tools, safety tiers, audit log (done) |
| M3 | Doctor (file checks, probes, core-edit check and safe repairs with undo done) |
| M4 | CLI, importers, presets, agent instructions (first version done) |
| M5 | Web UI on the same core (setup wizard, Home, collections with add/edit/move/delete, docs, search, import and Help done; connectors page and reports done; feeds not built) |

## Develop

Requires Python 3.11 or newer and [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest
bash scripts/check_secrets.sh
```

Read [`AGENTS.md`](../AGENTS.md) and [`CONTRIBUTING.md`](../CONTRIBUTING.md) first: the specification changes together with its example and its contract test. Licence: MIT (see `LICENSE`).

## Verifying work

An item can carry `acceptance` (what done means) and `verify` (the command that proves it). A workflow move may carry the `require_verified` rule: it is refused until a passing verification is recorded at the commit the code is at now. A person runs `keel verify todos fix-login`, which shows the command, asks, runs it in the item's project folder and records pass or fail with the commit. An agent runs its own tests and records the outcome with `record_verification`. Keel never runs a command taken from item data through a tool, since an agent could have written it; only `keel verify`, typed by a person, does. When the code changes after a verification, the next move asks for a new one. Without a git repository a passing result is enough.

## Quick links: where your work lives

Pin the places you go to all the time (store listings, internal docs, build and log tools) in the sidebar. Add the collection once, from the sidebar's "+ Add quick links" or with `keel preset quick-links`. A **group** is an entry with no address (Stores); the **links** inside it point at it as their parent (App Store, Play Store, Windows site). **Pin** a group or a lone link to put it in the sidebar, where a group expands in place and every link opens in a new tab; the Quick links page lets you pin, unpin and reorder (drag, or the arrows) and add links and groups. Each entry has a short title and a one-line description of what it is and when to use it.

To fill it in one step, export your browser's bookmarks as an HTML file and run `keel import bookmarks bookmarks.html --collection links` (add `--apply` to write; it previews first), or use the Import page. Folders become groups, bookmarks become links inside them, scripts and local files are left out, and importing again changes nothing; nothing is pinned for you.

The same entries help your agent: the briefing names the pinned ones (titles and descriptions, never addresses) so a task that mentions "the store" or "the build tool" starts informed, and `keel search` and `keel list links` give the addresses on request. Keel never opens or fetches a link. Do not put a key or token in a link's address or text: the doctor warns when something looks like one, and a secret belongs in a reference such as `env:NAME`.

## Where `.keel` lives (and keeping it private)

`.keel/` is plain files, so git can hold it. It holds your todos, notes, docs and claims, so who can read the repository matters. **Both ways below are fine, and the choice is yours**: a private project repository can keep `.keel/` right next to the code, and a public one would publish it. Keel never decides from the address of a remote and never goes online to find out; it asks.

- **In the project's own repository** (the default). It is reviewed and merged with your code, and it is as public as that repository. `git diff .keel` shows what changed and `git checkout -- .keel/<path>` restores it.
- **In a repository of its own, which the project ignores** (right for a public project, or when the notes should stay yours). Keel sets this up for you, below.
- **As a submodule** at `.keel`, like a project folder. The parent then records a pinned commit of the workspace, and shows it as modified every time the workspace changes, so you must commit inside `.keel` and then update the pointer. For a public project it also puts the private repository's address in the public `.gitmodules`, and everyone who clones the project gets a submodule they cannot fetch. Choose this only if you want a parent commit to capture the exact state of the workspace.

### Choosing, and doing it

You are asked once, wherever you start: `keel init` in a git project (at a terminal), `keel setup --guided`, the first-run page and the Setup page of `keel ui`, and `keel setup` lists it as a decision. An agent that creates the workspace is told to ask you; it cannot decide for you. The answer is kept on this machine (in `local/`). Setup stops asking when you answer, and `keel doctor` warns only if you chose to keep `.keel/` out and it is not carried out.

```sh
keel private                  # the question, then what it would do, then a typed yes
keel private --keep           # keep it in the project's repository, and stop asking
keel private --remote ADDRESS # keep it out, with a remote for its own repository (nothing is sent)
keel private --only-keel      # hide only .keel/, not the agent files Keel generated
```

Keeping it out does these, and shows them first:

1. Adds `.keel/` (and the agent files Keel generated: `.mcp.json`, the skills, the mode and action commands, the session hook's settings) to the project's `.git/info/exclude`. That file belongs to your clone, so the project's `.gitignore` is not touched and nothing shows up in a pull request. A file the project already tracks (an `AGENTS.md` you commit, say) is left where it is, and Keel says so.
2. Makes `.keel/` a git repository with one first commit. `local/` is never in it.
3. Sets the remote if you gave one. Nothing is sent.

If the project's repository **already commits** files under `.keel/`, Keel offers to stop tracking them (`git rm --cached`, staged for you to commit). They stay in the repository's history: Keel never rewrites history, so if that history is already public, treat what is in it as public. Keel never commits to the project, never deletes a file, and runs git with hooks off.

The agent files are generated, so they are not versioned. On a new machine, clone the workspace and rebuild them:

```sh
cd your-project
keel private --clone ADDRESS   # clones into .keel and hides it
keel init-agent --write all    # and --write hooks, --write mcp if you use them
```

### Saving and syncing between machines

Plain `git` does the work, so Keel never handles a token and a private remote just works. Each item is one file, so changes to different items on two machines merge without a word.

```sh
keel save [-m MESSAGE]         # commit what changed (local; sends nothing)
keel sync --dry-run            # fetch and show what would come in and go out
keel sync                      # save, bring in, check, send: after you read it and type yes
```

The Setup page has the same: **Save**, **Check for changes** and **Sync now**. `keel sync` fetches, shows what is coming in (`todos: 2 changed, 1 added`), and after your yes merges it, runs the doctor on the result and **goes back to where it was if the result is worse**, then pushes. It stops, changing nothing, when the same item changed on both machines (it names the item and the git command to resolve it), when the remote holds a symbolic link or a `local/` folder, or when the remote branch is not a Keel workspace. An action or mode that arrives is not approved here: approval is kept per machine, so it waits for you.

Saving is local, so an agent's shell can run `keel save`. Choosing where the workspace lives and sending it anywhere are yours: they need a terminal and a typed yes, or a click on the page. There is no tool for them, so an agent cannot push your workspace's repository.

To move a workspace back into the project's repository, copy it out, remove `.keel/.git` and the Keel block from `.git/info/exclude` yourself; Keel does not do that for you.

Whichever you choose, `local/` (audit log, connector settings, reports) stays out of git, and `keel upgrade`, the doctor and the hook behave the same. Inside a workspace of its own, `git -C .keel log -p` and `git -C .keel checkout -- <path>` do what the lines above do, and `keel history` prints those.

## Work and git

An item that records a `branch` (`keel start` does) is compared with its repository: the briefing shows how far the branch is ahead of `main` (or `master`) and how many commits name the item id, and the doctor warns when the branch was merged but the item is still open, or when the item has been in work for two weeks with no commit. The repository is the item's project folder, or the workspace's folder when it has none. Nothing is written to git, and with no repository nothing is shown.

## Working in parallel (several agents, or people and agents)

- **Claim what you start.** `keel claim todos fix-login` (or the `claim_item` tool) records who holds an item and until when. Anyone else's edit or move is refused with the holder's name and the time, so two sessions do not quietly do the same work. A claim runs out after four hours (`--minutes` changes it) and is released with `keel release`. `--force` takes over a claim that is stale.
- **Name each session.** The holder is `KEEL_ACTOR` when it is set, otherwise the client (`cli`, or `mcp` plus the process for an MCP server). Give every agent session its own `KEEL_ACTOR`, or two sessions on the command line look like the same actor and will not block each other.
- **Merge conflicts in `.keel/`.** Each item is its own small JSON file, so two branches rarely touch the same file. If both changed one item, keep the newer fields from each side by hand, check with `keel doctor`, and note that `keel list` and `keel show` read what you merged. Claims live in the item files, so a claim made on one branch only shows on another after a merge; treat claims as a short-lived courtesy between sessions on one checkout, not a lock across branches.
