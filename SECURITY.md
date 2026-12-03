# Security

Keel is an alpha. Please report a vulnerability **privately**, not as a public issue: on the repository's page open **Security**, then **Report a vulnerability** (GitHub private vulnerability reporting). Include what you found, how to reproduce it, and which version.

You can expect an acknowledgement; there is no service-level promise yet, as this is a small project.

Design rules this project follows:

- Secrets are stored as references (`env:NAME`, `keychain:NAME`) and are never returned by MCP tools or written to logs.
- Outbound and action tools are off, or ask first, by default.
- Plugins (not built yet) will run in their own process with declared permissions; installing one will be an explicit, reviewed step.
- A plugin or hook that writes files able to run commands is the highest-trust kind and is shown for review before it is written.
- The local web UI listens on this machine only, behind a one-time session link.
