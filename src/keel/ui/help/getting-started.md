# Getting started

Keel keeps what a project tracks (todos, root-cause analyses, releases, docs, links, accounts) in one workspace that you and your AI agents both use. The workspace is a hidden `.keel` folder of small JSON files, so it is easy to read, review and keep in git.

## The first ten minutes

1. **Setup.** Open the Setup page and go through the steps in order. Every step is safe to repeat, and nothing is written until you press its button.
2. **Choose where the workspace lives** (only when the folder is a git repository). A private repository can keep `.keel/` in place; a public one would publish your todos, notes and docs, so keep it out, in a repository of its own. Either is fine: it is your choice, and Keel does not guess.
3. **Register your projects.** Keel finds folders that look like projects (a git repository or a build file) and lists them. Tick the ones you want.
4. **Teach your agent.** Install the skills, the AGENTS.md block and the session-start hook. The hook makes every Claude Code session begin with what is in flight.
5. **Connect your agent.** Copy the one command shown and run it in a terminal.
6. **Ask it something.** Start your agent in this folder and say "what is open in this project?".

## Where things are

| You want to | Go to |
|---|---|
| See what is in flight | Home |
| Look through todos, RCAs, docs and the rest | The collections in the left menu |
| Set Keel up, or check it is healthy | Setup |
| Understand a word | Help, Concepts |

The same things work from a terminal: `keel briefing`, `keel list todos`, `keel search login`, `keel doctor`.
