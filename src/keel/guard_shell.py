"""The guard's Claude Code layer: what a shell command or a file edit would do, judged before it runs.

A command is read the way a shell reads it (quotes, comments, pipes, substitutions, here-documents) and each simple
command is judged by its program and arguments. Text that only *mentions* something (a commit message, a `grep`, an
`echo`, a document being written) is not an action and is left alone, and so is reading a setting.

It is not a shell: what a script or another program does inside itself is not seen. The git hooks are the floor."""

from __future__ import annotations

import os.path
import re
from dataclasses import dataclass, field

DENY = "deny"
ASK = "ask"


@dataclass(frozen=True)
class Finding:
    kind: str
    rule: str
    why: str


HOOKS_PATH = Finding(DENY, "G5", "changing where git looks for hooks is not allowed.")
NO_VERIFY = Finding(DENY, "G5", "skipping git's hooks is not allowed.")
UNINSTALL = Finding(DENY, "G5", "removing the guard is the owner's call; they run it themselves.")
GUARD_FILES = Finding(DENY, "G5", "the guard's files are not for editing from here.")
SETTINGS = Finding(
    ASK, "G5", "this changes the guard's or the crew's settings, which are the owner's."
)
UNHOOK = Finding(ASK, "G5", "this takes the guard's hook out of Claude Code's settings.")
RENAME = Finding(DENY, "G2", "renaming or copying a branch makes a new one.")
WORKTREE = Finding(DENY, "G2", "a new worktree branch is a new branch.")
PERMIT = Finding(ASK, "G4", "this gives permission the owner has to give.")


@dataclass
class Command:
    words: list[str] = field(default_factory=list)
    writes: list[str] = field(default_factory=list)  # redirection targets
    body: str = ""  # a here-document fed to this command


class Unreadable(ValueError):
    """A quote or bracket that never closes: not something to judge word by word."""


# -- reading a command line ----------------------------------------------------------------------------------------


def _closing(text: str, start: int) -> int:
    """The index of the `)` that closes a `$(` whose contents begin at `start`."""
    depth, i, quote = 1, start, ""
    while i < len(text):
        c = text[i]
        if quote:
            if c == "\\" and quote == '"':
                i += 1
            elif c == quote:
                quote = ""
        elif c == "\\":
            i += 1
        elif c in "\"'":
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if not depth:
                return i
        i += 1
    raise Unreadable("unclosed $(")


def parse(text: str) -> tuple[list[Command], list[str]]:
    """The simple commands of a line or script, and the command substitutions found inside it."""
    commands: list[Command] = []
    subs: list[str] = []
    current = Command()
    word: list[str] | None = None
    target = ""  # what the next word is: "write", "read" or a plain argument
    heredocs: list[tuple[str, Command]] = []
    i, n = 0, len(text)

    def add(piece: str) -> None:
        nonlocal word
        word = [] if word is None else word
        word.append(piece)

    def end_word() -> None:
        nonlocal word, target
        if word is None:
            return
        value = "".join(word)
        if target == "write":
            current.writes.append(value)
        elif target == "heredoc":
            heredocs.append((value, current))
        elif target != "read":
            current.words.append(value)
        word, target = None, ""

    def end_command() -> None:
        nonlocal current
        end_word()
        if current.words or current.writes:
            commands.append(current)
        current = Command()

    def substitution(at: int) -> int:
        """A `$(...)` or backticks starting at `at`: keep its contents, return the index after it."""
        if text[at] == "`":
            end = text.find("`", at + 1)
            if end < 0:
                raise Unreadable("unclosed backtick")
            subs.append(text[at + 1 : end])
        else:
            end = _closing(text, at + 2)
            subs.append(text[at + 2 : end])
        add("$()")
        return end + 1

    while i < n:
        c = text[i]
        if c == "'":
            end = text.find("'", i + 1)
            if end < 0:
                raise Unreadable("unclosed quote")
            add(text[i + 1 : end])
            i = end + 1
        elif c == '"':
            add("")
            i += 1
            while i < n and text[i] != '"':
                if text[i] == "\\" and i + 1 < n and text[i + 1] in '"\\$`\n':
                    add("" if text[i + 1] == "\n" else text[i + 1])
                    i += 2
                elif text[i] == "`" or text.startswith("$(", i):
                    i = substitution(i)
                else:
                    add(text[i])
                    i += 1
            if i >= n:
                raise Unreadable("unclosed quote")
            i += 1
        elif c == "\\":
            if i + 1 < n and text[i + 1] != "\n":
                add(text[i + 1])
            i += 2
        elif c == "`" or text.startswith("$(", i):
            i = substitution(i)
        elif c == "#" and word is None:
            end = text.find("\n", i)
            i = n if end < 0 else end
        elif c in " \t\r":
            end_word()
            i += 1
        elif c == "\n":
            end_command()
            i += 1
            while heredocs:  # the bodies follow the line that asked for them, in order
                marker, owner = heredocs.pop(0)
                lines: list[str] = []
                while i < n:
                    end = text.find("\n", i)
                    end = n if end < 0 else end
                    line, i = text[i:end], end + 1
                    if line.strip() == marker:
                        break
                    lines.append(line)
                owner.body += "\n".join(lines) + "\n"
        elif c in "<>" or text.startswith("&>", i):
            if word is not None and "".join(word).isdigit():
                word = None  # the file descriptor of `2>file`
            end_word()
            if text.startswith("<<<", i):
                target, i = "read", i + 3
            elif text.startswith("<<", i):
                target, i = "heredoc", i + (3 if text.startswith("<<-", i) else 2)
            elif c == "<":
                target, i = "read", i + 1
            else:
                match = re.match(r"(&>>|&>|>>|>\||>&|>)", text[i:])
                assert match is not None
                i += len(match.group(0))
                duplicate = re.match(r"\d+|-", text[i:]) if match.group(0) == ">&" else None
                if duplicate:
                    i += len(duplicate.group(0))
                else:
                    target = "write"
        elif c in ";&|()":
            end_command()
            i += 1
        else:
            add(c)
            i += 1
    end_command()
    return commands, subs


# -- protected files -------------------------------------------------------------------------------------------------

_HOOK_FILES = re.compile(r"(^|/)\.git(/[^/]+)*/(hooks|keel-guard)(/|$)|(^|/)\.git/config$")
_OWNER_FILES = re.compile(r"(^|/)\.keel/(guard|crew|local)(/|$)")


def protected(path: str, folder: str = "") -> Finding | None:
    full = path if os.path.isabs(path) or path.startswith("~") or not folder else f"{folder}/{path}"
    full = os.path.normpath(full).lower() if full else ""
    if _HOOK_FILES.search(full):
        return GUARD_FILES
    if _OWNER_FILES.search(full):
        return SETTINGS
    return None


# -- judging one command ----------------------------------------------------------------------------------------------

_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\+?=")
_SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
_KEYWORDS = {"if", "then", "else", "elif", "while", "until", "do", "!", "{", "}"}
# programs that run the command given after their own options
_WRAPPERS = {"env", "command", "exec", "sudo", "nohup", "time", "nice", "timeout", "xargs"}
_WRAPPER_VALUE = {"-u", "-g", "-n", "-s", "-k", "-I", "-P", "-C"}
_GIT_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env"}
_HOOKED = {"commit", "merge", "push", "pull", "rebase", "am", "cherry-pick", "revert"}
_SHORT_VALUE = "mFCctSu"  # `git commit` letters that swallow the rest of their cluster
_LONG_VALUE = {
    "--message",
    "--file",
    "--author",
    "--date",
    "--reuse-message",
    "--reedit-message",
    "--template",
    "--fixup",
    "--squash",
    "--trailer",
}


def _unwrap(words: list[str]) -> tuple[list[str], list[str]]:
    """The program and its arguments, without leading assignments, keywords and wrappers; and the assignments."""
    assigned: list[str] = []
    while words:
        head = os.path.basename(words[0])
        if _ASSIGN.match(words[0]):
            assigned.append(words[0])
            words = words[1:]
        elif head in _KEYWORDS:
            words = words[1:]
        elif head in _WRAPPERS:
            words = words[1:]
            while words and words[0].startswith("-"):
                words = words[2:] if words[0] in _WRAPPER_VALUE else words[1:]
            if head == "timeout" and words:
                words = words[1:]  # the duration
        elif head == "uv" and words[1:2] == ["run"]:
            words = words[2:]
            while words and words[0].startswith("-"):
                words = words[1:]
        elif re.match(r"python[\d.]*$", head) and words[1:3] == ["-m", "keel"]:
            words = ["keel", *words[3:]]
        else:
            break
    return words, assigned


def _keel(args: list[str]) -> list[Finding]:
    while args and args[0].startswith("-"):
        args = args[2:] if args[0] in {"-w", "--workspace"} else args[1:]
    if args[:1] != ["guard"]:
        return []
    rest = [a for a in args[1:] if not a.startswith("-")]
    if "--help" in args or "-h" in args or not rest:
        return []
    if rest[0] == "uninstall":
        return [UNINSTALL]
    return [PERMIT] if rest[0] in {"approve", "allow-branch"} else []


def _git_config(args: list[str]) -> list[Finding]:
    """Only a change counts: `git config core.hooksPath` and `--get` just read it."""
    lowered = [a.lower() for a in args]
    if ("--remove-section" in lowered or "--rename-section" in lowered) and "core" in lowered:
        return [HOOKS_PATH]
    if "core.hookspath" not in lowered:
        return []
    at = lowered.index("core.hookspath")
    before = lowered[:at]
    if {"--unset", "--unset-all", "--add", "--replace-all", "unset", "set"} & set(before):
        return [HOOKS_PATH]
    if any(a.startswith("--get") or a in {"get", "--list", "-l"} for a in before):
        return []
    return [HOOKS_PATH] if any(not a.startswith("-") for a in args[at + 1 :]) else []


def _skips_hooks(sub: str, args: list[str]) -> bool:
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            break
        if arg in _LONG_VALUE:
            i += 2
            continue
        if len(arg) >= len("--no-verif") and "--no-verify".startswith(arg):
            return True
        if arg.startswith("-") and not arg.startswith("--"):
            for place, letter in enumerate(arg[1:], start=1):
                if letter == "n" and sub == "commit":  # elsewhere -n means something harmless
                    return True
                if letter in _SHORT_VALUE:
                    if place == len(arg) - 1 and letter in "mFCct":
                        i += 1  # its value is the next word
                    break
        i += 1
    return False


def _git(args: list[str]) -> list[Finding]:
    found: list[Finding] = []
    while args and args[0].startswith("-"):
        if args[0] in {"-c", "--config-env"} and len(args) > 1:
            if args[1].lower().startswith("core.hookspath"):
                found.append(HOOKS_PATH)
        elif args[0].lower().startswith("--config-env=core.hookspath"):
            found.append(HOOKS_PATH)
        args = args[2:] if args[0] in _GIT_VALUE else args[1:]
    if not args:
        return found
    sub, rest = args[0], args[1:]
    flags = rest[: rest.index("--")] if "--" in rest else rest
    if sub == "config":
        found += _git_config(rest)
    elif sub in _HOOKED and _skips_hooks(sub, rest):
        found.append(NO_VERIFY)
    elif sub == "branch" and any(
        a in {"--move", "--copy"} or re.match(r"-[a-zA-Z]*[mMcC]", a) for a in flags
    ):
        found.append(RENAME)
    elif sub == "worktree" and rest[:1] == ["add"] and any(a in {"-b", "-B"} for a in flags):
        found.append(WORKTREE)
    return found


def _written(program: str, args: list[str]) -> list[str]:
    """The paths this program would change, for the programs that are used to change files."""
    plain = [a for a in args if not a.startswith("-")]
    if program in {"rm", "unlink", "rmdir", "mv", "chmod", "chown", "truncate", "tee"}:
        return plain
    if program in {"cp", "ln", "install", "rsync"}:
        return plain[-1:]
    if program in {"sed", "perl"} and any(re.match(r"-[a-zA-Z]*i|--in-place", a) for a in args):
        return plain
    return []


def judge(text: str, folder: str = "", depth: int = 0) -> list[Finding]:
    """Everything in this command line that a rule has something to say about. Raises Unreadable."""
    if depth > 4:
        return []
    commands, subs = parse(text)
    found: list[Finding] = []
    for sub in subs:
        found += judge(sub, folder, depth + 1)
    for command in commands:
        words, assigned = _unwrap(command.words)
        program = os.path.basename(words[0]) if words else ""
        args = words[1:]
        if program == "export":
            assigned = assigned + args
        if any(a.startswith("GIT_CONFIG") and "hookspath" in a.lower() for a in assigned):
            found.append(HOOKS_PATH)
        if program in _SHELLS:
            flag = next((i for i, a in enumerate(args) if re.match(r"-[a-z]*c$", a)), None)
            if flag is not None and flag + 1 < len(args):
                found += judge(args[flag + 1], folder, depth + 1)
            elif command.body:
                found += judge(command.body, folder, depth + 1)
        elif program == "eval":
            found += judge(" ".join(args), folder, depth + 1)
        elif program == "git":
            found += _git(args)
        elif program == "keel":
            found += _keel(args)
        for path in command.writes + _written(program, args):
            finding = protected(path, folder)
            if finding:
                found.append(finding)
        if program == "cd" and args:
            folder = args[0] if os.path.isabs(args[0]) or not folder else f"{folder}/{args[0]}"
    return found
