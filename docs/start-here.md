# Start here

For someone who has never heard of Keel. It takes about five minutes to read.

## The problem

An AI agent starts every session knowing nothing about your projects. You explain again what is half done, what is blocked and
how you like things done. Meanwhile your todos, bugs, release steps and notes sit in different places, and some only in your
head. A rule such as "write the changelog line before testing" holds only while somebody remembers it.

## What Keel is

Keel is a folder of small files, `.keel/`, next to your projects, and the tools to work with it. You use it from a terminal or
a web page on your own machine. Your agent uses the same data through MCP, a common way to give an agent tools.

**Keel is not an agent.** It is part of a **harness**: everything around a model that turns it into a dependable worker. Claude
Code is a harness for code. Keel adds the part for project work:

| Keel adds | What that means |
|---|---|
| Shared memory | todos, bugs, releases, docs, links and notes you and the agent both read and write |
| A briefing | a short summary at the start of a session: what is in flight and what needs you |
| Rules | a workflow can refuse a move until a condition holds |
| Safe tools | no delete tool; secrets are stored as references such as `env:NAME`, never as values |
| A record | every write through Keel is logged with who did it |

```
 you: terminal, web page ──┐
                           ├──▶ Keel: rules, checks, log ──▶ .keel/ (plain files)
 your agent: MCP tools ────┘
```

## A short walkthrough

One small project, from nothing. These commands were run as shown, in an empty folder; the output is trimmed. You need
[Keel installed](../README.md#install) and `git`.

```sh
mkdir -p work/projects/recipes
cd work/projects/recipes
git init && echo "# Recipes" > README.md && git add README.md && git commit -m "first"
cd ../..

keel init --preset tracker --dod      # --dod: no testing without a changelog entry
keel projects --root projects         # suggests the folders under projects/
keel projects --track recipes         # you choose which ones
```

Add a piece of work, start it and leave a note:

```sh
keel add todos print-view --title "Printable recipe page" \
  --description "A recipe prints on one page without the menu." --field project=recipes
keel start todos print-view
keel note todos print-view "Print stylesheet added; the photo still spills to page two."
keel briefing
```

```
Todos
  In progress (1)
    print-view: Printable recipe page (claimed by cli) | last note: ... the photo still spills to page two. | ...

Projects
  recipes: 1 in flight, 0 open | master, 0 uncommitted
```

`claimed by cli` means the terminal holds this todo, so a second worker does not pick it up. Now try to move it on:

```sh
keel move todos print-view testing
```

```
keel: cannot move print-view to testing: add a changelog entry for this todo first
```

That is a rule doing its job. Satisfy it and go on:

```sh
keel add changelog print-view --title "Printable recipe page" \
  --description "Recipes print on one page." --field todo=print-view --field project=recipes
keel move todos print-view testing
keel done todos print-view --note "Photo scaled to fit; checked in print preview."
keel history todos print-view         # who did what, the refused move included
keel doctor                           # 0 errors, 0 warnings
```

`keel ui` shows the same data as a web page.

## Bringing in your agent

In the `work` folder:

```sh
keel init-agent --write hooks     # .claude/settings.json: the briefing at session start, a record when the agent stops
keel init-agent --write mcp       # .mcp.json: the Keel tools
```

Then start `claude` there. Claude Code asks you to trust the folder and to approve the `keel` server. Until you approve it, the
agent has no Keel tools.

On a normal day the agent reads the briefing, picks up a todo, claims it, leaves notes and finishes it, under the same rules
you met above. If it changed files and recorded nothing, Keel writes a record when it stops.

**What you approve:** the tool calls your Claude Code settings ask about; which project folders Keel tracks (unless you told
it to decide); and each message it sends, which is shown to you first. Sending is off until you connect a service.

Other MCP clients can use the same tools. The session hooks above are for Claude Code only.

## The pieces

- **Workspace:** the `.keel/` folder. One small JSON file per item, checked against published schemas.
- **Collections:** kinds of item. The `tracker` preset gives todos, RCAs (root-cause analyses), releases, a changelog,
  projects and docs. You can define your own.
- **Workflows and rules:** which states an item has, which moves are allowed, and what a move requires.
- **Projects:** folders. You point Keel at the folder that holds them.
- **Tools:** 45 are defined; an agent is shown 15 and finds the rest with `find_tool`.
- **Modes:** ready ways of working, such as plan, review and audit, that can only narrow what the agent does.
- **Upgrades:** `keel upgrade` backs up the workspace before it changes its format. See [stability](stability.md).

## What is built, and what is not

Built: the workspace, rules and claims; the terminal and the web page; the MCP server; briefings; docs that are flagged when
their code changes; PDF reports and messages (Telegram, Cliq, email); replies from Telegram to a Claude Code session; saved
actions; and a crew and a chat that run your own `claude` for you. Apart from those last two, Keel calls no model.

Not built:

- A hosted or multi-user version.
- Sprints: a todo has a `sprint` text field and nothing more.
- Issues and pull requests from git hosts other than GitHub.
- Session hooks for agents other than Claude Code.
- Editing a collection's fields from the web page.

Being built, not released: [hooks](hooks.md) that run your own actions on events, and [add-ons](addons.md) that connect Keel
to other services.

The [changelog](../CHANGELOG.md) lists what each release added.

## Is it for you?

**Yes**, if you work on several projects with an AI agent, like plain files you can read and diff, and will try an early
project.

**Not yet**, if a team must depend on it. Keel is an **alpha** made by one person, and no other user is known yet. How Claude Code
behaves can change under it: see [what Keel assumes](claude-code-assumptions.md). What is still needed is in
[the road to 1.0](road-to-1-0.md).

## Words used here

| Word | Meaning |
|---|---|
| Agent | an AI that does work with tools, such as Claude Code |
| Harness | everything around the model: memory, tools, rules, approvals, record |
| MCP | Model Context Protocol, how an agent is given tools |
| Workspace | the `.keel/` folder |
| Collection | one kind of item, such as todos |
| Workflow | the states of an item and the moves between them |
| Claim | a hold on an item so two workers do not take it |
| Briefing | the short summary of where things stand |

Next: the [quick start](../README.md#quick-start) and the [guide](guide.md).
