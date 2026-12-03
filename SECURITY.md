# Security

Keel is not released. When it is, vulnerabilities will be reported privately to the maintainer (contact to be added before the first public release), not as public issues.

Design rules this project follows:

- Secrets are stored as references (`env:NAME`, `keychain:NAME`) and are never returned by MCP tools or written to logs.
- Outbound and action tools are off, or ask first, by default.
- Plugins run in their own process with declared permissions; installing one is an explicit, reviewed step.
- A plugin or hook that writes files able to run commands is the highest-trust kind and is shown for review before it is written.
