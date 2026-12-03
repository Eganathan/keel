# Onboarding a folder

The first time Keel sees a folder, it needs to learn what is in it. Later sessions then start informed.

1. **Discover.** Keel scans two levels down for project folders and reads each one's branch, remote and stack. This is a plain scan, with no AI.
2. **Read.** With your go-ahead, the agent reads each project (README, build files, folders) and writes four short documents under `.keel/docs/<project>/`: structure, architecture, conventions and commands. It also describes the folder above the projects.
3. **Verify.** Each document records the paths it watches and the commit it is true as of.

## Keeping it current

When a commit touches a watched path after that commit, the briefing marks the document stale and the agent refreshes it from the git history, then verifies it again. The agent never changes a project's own source files.

## Starting it

Open Setup. If a folder is not registered, a project has no docs, or a doc is stale, Home says so, and the agent offers to run the onboarding when a session starts.
