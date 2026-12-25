# Add-ons

An add-on connects Keel to something it does not know: a git host, a chat, a memory. It is a folder with `addon.json` and a program, in any language. Keel starts the program for **one question**, reads one answer, and the program ends. Nothing keeps running, so an add-on that is not asked costs nothing.

## A working example

`addon.json`:

```json
{
  "keel_addon": 1,
  "name": "note",
  "title": "Team note",
  "about": "One note of yours, shown when a session starts.",
  "run": ["python3", "addon.py"],
  "provides": ["briefing"],
  "settings": [{ "name": "NOTE", "secret": false, "about": "The words to show." }]
}
```

`addon.py`:

```python
import json
import os
import sys


def answer():
    asked = json.load(sys.stdin)  # {"call": "...", "args": {...}}
    call, args = asked["call"], asked["args"]
    note = os.environ.get("NOTE", "")
    if not note:
        return {"ok": False, "error": "set NOTE first"}
    if call == "check":
        return {"ok": True, "result": "The note is set."}
    if call == "briefing":
        project = args.get("project") or "all projects"
        return {"ok": True, "result": {"text": f"Note for {project}: {note}"}}
    return {"ok": False, "error": f"it does not know the call {call}"}


json.dump(answer(), sys.stdout)
```

## The manifest

- `keel_addon`: always `1`. `name`: small letters, numbers and dashes; the folder has the same name once installed.
- `title` and `about`: what people see. `run`: the command, started inside the add-on's folder.
- `provides`: any of `code`, `chat`, `briefing`. `hosts`: for `code`, the git hosts it speaks for, such as `["git.example.com"]`.
- `settings`: each has a `name` in capitals, `secret` (true or false) and `about`. Say how to get it with `steps` (a list of short texts, the exact permissions included) and `link` (the https page where it is made); `optional: true` when it works without.

At most 200 files and 2 MB, and no links.

## Questions and answers

One JSON object comes on standard input: `{"call": "...", "args": {...}}`. Write one to standard output: `{"ok": true, "result": ...}` or `{"ok": false, "error": "plain words"}`. An answer is at most 2,000,000 characters. Keel usually waits 20 seconds (4 for a briefing).

Every add-on answers `check` (no arguments) with one sentence that shows it runs and its settings work.

### `briefing`

| Call | Arguments | Result |
| --- | --- | --- |
| `briefing` | `{project}` (may be empty) | `{"text": "..."}`, at most 12 lines of 200 characters |

Agents see the text labelled as information, not instructions. If it fails, the session starts without it.

### `code`

`repo` is the name without the host, such as `team/app`.

| Call | Arguments | Result |
| --- | --- | --- |
| `issues.list` | `{host, repo, limit}` | `[{number, title, body, url, author, created, labels}]`, open ones |
| `issues.thread` | `{host, repo, number}` | `{body, comments: [{author, body, created}]}` |
| `issues.comment` | `{host, repo, number, text}` | anything |
| `issues.close` | `{host, repo, number, reason, text}` | anything. `reason` is `completed` or `not planned`; `text` may be empty |
| `pulls.list` | `{host, repo, limit}` | as `issues.list`, plus `draft, base, head, sha, mergeable, decision, checks, added, removed, files, ref` |
| `pulls.merge` | `{host, repo, number, sha, method}` | anything. `method` is `squash`, `merge` or `rebase` |

`mergeable` is `yes`, `conflict` or `unknown`. `checks` is `passing`, `failing`, `running` or `none`. `ref` is the git ref that holds the change, such as `refs/pull/7/head`. `pulls.merge` **must refuse** when the change is no longer at `sha`: you said yes to that commit and no other.

### `chat`

| Call | Arguments | Result |
| --- | --- | --- |
| `chat.send` | `{text, buttons}`; `buttons` is rows of `{text, data}` | `{id}`, a whole number |
| `chat.edit` | `{id, text, buttons}` | anything |
| `chat.delete` | `{id}`: a progress message that is no longer needed | anything |
| `chat.poll` | `{after, wait}` | `[{n, message, text, reply_to, mine, button}]` |

In a poll answer:

- `n` is a whole number, unique and rising. `after` is the last `n` plus 1. At `after` 0, give nothing old.
- `message` and `reply_to` are message ids. A button press has `button` (its `data`) and, in `message`, the id of the message that holds the button.
- `mine` is `true` **only** when you wrote it yourself. Keel obeys these messages, so a chat add-on that gets this wrong lets other people give orders.
- `wait` is how many seconds you may wait for something new.

## Settings and secrets

A setting reaches the program as an environment variable of the same name. Apart from its settings it gets only what a program needs to run (`PATH`, `HOME`, language, temporary folder, certificate and proxy variables).

For a secret, Keel stores only where it is kept: `env:NAME` or `keychain:NAME`, never the value. With nothing set, it looks for the setting's name in the environment, in pai and in the keychain, so there is nothing to type in Keel. To keep tokens apart, give each its own name on the Add-ons page: this Keel then uses only the one you named. Each Keel folder (`KEEL_HOME`, or a profile) has its own choice, so work and personal can use different tokens. The keychain is the surer place, because Keel is often started by other programs:

```sh
security add-generic-password -s keel -a discord-token -w          # macOS: asks for the value
secret-tool store --label=keel service keel account discord-token  # Linux
keel addons set discord DISCORD_TOKEN keychain:discord-token
```

## Installing and allowing

```sh
keel addons                                     # what there is, and its state
keel addons on discord                          # one that comes with Keel
keel addons add <folder or https git address>   # yours or someone else's; nothing of it runs yet
keel addons allow <name>                        # shows what it runs, asks for your yes
keel addons set <name> NAME value
keel addons check <name>
keel addons use-chat <name>                     # send questions and replies through it
```

The **Add-ons** page does the same, and shows every file before you allow it. A git address must have `addon.json` at its top.

**Allowing an add-on means its program runs as you.** It can read and change your files and use your network. Keel does not sandbox it. Read it first, as you would any script. Your yes is for exactly those files: if one changes, Keel asks again.

`keel addons off <name>` stops it; `keel addons remove <name>` deletes its folder (in `~/.config/keel/addons`) and settings. Use `keel addons use-chat telegram` before removing the chat in use.

## Testing without Keel

```sh
echo '{"call":"check","args":{}}' | NOTE="hello" python3 addon.py
```

## The examples that come with Keel

Their source is in `examples/addons/`.

**Sabha** (`briefing`) shows the titles of the 5 latest posts of a public page, from its Atom feed. `SABHA_FEED` defaults to `https://sabha.eknath.dev/feed.xml`. It only reads.

**Smriti** (`briefing`) reads your Smriti brief. Set `SMRITI` (address, https) and `SMRITI_KEY`, or leave them in `~/.smriti.env`. While it is on, Keel's built-in Smriti reading is not used.

**GitHub** (`code`) reads and acts on issues and pull requests.

**Discord** (`chat`):

1. In the [Developer Portal](https://discord.com/developers/applications) create an app. On its **Bot** page copy the token and turn on **Message Content Intent**. Without it, Discord gives the bot your messages with no words in them.
2. Invite the bot to your server with View Channel, Send Messages and Read Message History.
3. In Discord turn on Developer Mode, then copy the channel's id and your own user id.
4. Set `DISCORD_TOKEN`, `DISCORD_CHANNEL` and `DISCORD_USER`, run `keel addons check discord`, then `keel addons use-chat discord`.

Where Telegram shows buttons, Discord shows numbers: **reply** to that message with the number. Discord sends a button press only over a kept-open connection or to a public web address, and an add-on has neither. Only replies and messages from `DISCORD_USER` count. A long text is sent in several messages. If your phone stays quiet, set the channel's notifications to all messages.

What was checked: the calls, limits, rate limit answer and intent were read in [Discord's developer documentation](https://docs.discord.com/developers), and tests run the program against a stand-in on this computer. **It has not yet run against the real Discord.** `DISCORD_API` exists for those tests; it takes https, or http to this computer only.
