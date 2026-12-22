# Safety

Keel is built so that giving an agent access to your project does not mean trusting it with everything.

## What an agent can do

- Read, search, add, update and move items, and run the doctor.
- Make PDF reports, and, after a preview you see, send a message through a connector you set up.
- Run, stop and switch your saved actions and project skills. Actions run with your permissions.

## What an agent cannot do

- **Delete.** There is no delete tool.
- **See a secret.** Secret fields show `••••`, and every result and error is scrubbed of secret values.
- **Switch back on what you switched off** on the Controls page or in your terminal.
- **Skip a rule.** A workflow move that breaks a rule is refused, with the reason.
- **Send anywhere you did not list**, or attach any file but a Keel PDF.
- **Choose where the workspace lives, or push it.** Keeping `.keel/` out of a public repository, and syncing it to a remote, are yours: a typed yes at a terminal, or a click on the Setup page. There is no tool for either.

## Every change is recorded

Each write is logged in `.keel/local/audit.jsonl`: which tool, which item, whether it worked, who asked. Never a value.

## This page

Keel's UI runs only on your own machine. It is reachable only with the session link `keel ui` opens, and every request must carry it, so another website cannot make your browser act on Keel.
