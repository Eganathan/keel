# Connectors

Keel can send a message out (a briefing, a note, a PDF report) through Telegram, a Cliq channel or email, without a script of your own.

## Safe by design

| Rule | What it means |
|---|---|
| Off until you set it up | No connector, no sending tool |
| Secrets are references | Settings hold the *name* of an environment variable, never a token |
| Personal settings | Kept in `.keel/local/connectors.json`, which git ignores |
| Named targets only | An agent can address only the chats and recipients you listed |
| Preview first | An agent's first send returns a preview; only an identical second call sends |
| Reports only | The only file an agent can attach is a PDF Keel made |

## Setting up

For now, from a terminal: `keel connect telegram`, `keel connect cliq` or `keel connect email`, then `keel connectors` to check and `keel send` to try. A page for this is coming.

## Networks that re-sign traffic

Some company networks re-sign HTTPS traffic with their own certificate. Keel checks certificates against your operating system's store, so it works once your machine trusts that certificate.
