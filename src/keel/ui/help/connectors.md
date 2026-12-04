# Connectors

Keel can send a message out (a briefing, a note, a PDF report) through Telegram, a Cliq channel or email, without a script of your own.

## Safe by design

| Rule | What it means |
|---|---|
| Off until you set it up | No connector, no sending tool |
| Secrets are references | Settings hold the *name* of an environment variable or keychain entry, never a token |
| Personal settings | Kept in `.keel/local/connectors.json`, which git ignores |
| Named targets only | An agent can address only the chats and recipients you listed |
| Preview first | An agent's first send returns a preview; only an identical second call sends |
| Reports only | The only file an agent can attach is a PDF Keel made |

## Setting up

Open the **Connectors** page and pick a kind. Each one is a short guided setup:

1. **Get the credentials.** Telegram: create a bot with @BotFather and copy its token. Cliq: create an incoming webhook for a channel and copy its address. Email: your mail server's SMTP settings.
2. **Save the secret yourself.** Keel never stores it. The page shows the exact command for this machine and a **Check that it is set** button that answers found or not found, never the value. The system keychain is recommended where it exists: a program only sees environment variables that existed when it started, so after setting one you restart `keel ui` and your agent.
3. **Check it.** Telegram: the token is accepted and the bot is named. Email: connects, secures the link and logs in, sending nothing. Cliq: the address is shaped right (only a test message can prove the rest).
4. **Choose who may receive.** Telegram: **Find my chats** lists the chats that wrote to your bot, so you pick one instead of looking up an id. Email: list the recipients.
5. **Save, then send a test message.** A connector shows when it was last verified, and **Check** and **Send a test message** are on every card.

Your own tests from the page work whatever the *Sending* switch says; that switch is what an agent may do. From a terminal: `keel connect ...`, then `keel connectors check` (every connector, or one by name), `keel connectors chats NAME` and `keel send`.

## Networks that re-sign traffic

Some company networks re-sign HTTPS traffic with their own certificate. Keel checks certificates against your operating system's store, so it works once your machine trusts that certificate.
