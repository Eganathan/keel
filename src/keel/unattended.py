"""Unattended mode (experimental): work goes on while the owner is away from the keyboard, and Telegram carries it.

It belongs to the sessions the owner chose on the page (a crew job or a Claude Code session) and to nothing else: there
is no global switch, only a click turns it on, and it ends with the last of those sessions, at 15% battery without a
charger, after 12 hours, on Turn off, or when its watcher is gone. While it is on, one background process (the watcher)
reads Telegram, reports what happens to the computer and keeps it from idle-sleeping.

It changes no setting of the computer. A laptop with its lid closed still sleeps: holding the lid needs an
administrator's change (`pmset disablesleep` on a Mac) which is not built until it has been tried on a real one
(see `docs/lid-test.md`).

The state is one small file, `unattended/mode.json`, in the owner's own Keel folder."""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from keel import crew, notify
from keel.errors import KeelError, ValidationError
from keel.projectkey import user_dir
from keel.store import Workspace

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

FOLDER = "unattended"
MAX_HOURS = 12
WARN_BELOW = 20  # percent: one warning
STOP_AT = 15  # percent without a charger: it ends
SILENT_SECONDS = 4 * 3600  # a Claude Code session with no sign of life this long has ended
DEAD_SECONDS = 300  # it ends this long after its watcher is gone
LONG_WAIT = 4 * 3600  # how long a permission prompt of a chosen session waits for a tap
SESSION = re.compile(r"^[A-Za-z0-9._:-]{1,120}$")


@dataclass(frozen=True)
class Reading:
    """What the computer says about itself. None: it has no such thing, or does not say."""

    lid_closed: bool | None = None
    charging: bool | None = None  # on external power
    battery: int | None = None


Read = Callable[[], Reading]


def _say_of(*line: str) -> str:
    try:
        done = subprocess.run(list(line), capture_output=True, text=True, timeout=5, check=False)  # noqa: S603
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout


def mac_lid(printed: str) -> bool | None:
    found = re.search(r'"AppleClamshellState"\s*=\s*(Yes|No)', printed)
    return found.group(1) == "Yes" if found else None


def mac_power(printed: str) -> tuple[bool | None, int | None]:
    """(on external power, percent) from `pmset -g batt`."""
    source = re.search(r"drawing from '([^']+)'", printed)
    percent = re.search(r"InternalBattery[^\n]*?(\d{1,3})%", printed)
    return (
        source.group(1) == "AC Power" if source else None,
        int(percent.group(1)) if percent else None,
    )


def linux_reading(root: Path = Path("/")) -> Reading:
    """From `/proc` and `/sys`. Not tried on a real Linux laptop."""

    def text(path: Path) -> str:
        try:
            return path.read_text(encoding="utf-8").strip()
        except OSError:
            return ""

    lid = None
    for path in sorted(root.glob("proc/acpi/button/lid/*/state")):
        if found := text(path).split():
            lid = found[-1] == "closed"
    charging, battery = None, None
    for supply in sorted(root.glob("sys/class/power_supply/*")):
        kind = text(supply / "type")
        if kind == "Mains" and (online := text(supply / "online")):
            charging = online == "1"
        if kind == "Battery" and battery is None and (level := text(supply / "capacity")).isdigit():
            battery = int(level)
            if charging is None and text(supply / "status"):
                charging = text(supply / "status") != "Discharging"
    return Reading(lid, charging, battery)


def lid_closed() -> bool | None:
    """Just the lid: asked often while a session waits."""
    if sys.platform == "darwin":
        return mac_lid(_say_of("ioreg", "-r", "-k", "AppleClamshellState", "-d", "4"))
    return linux_reading().lid_closed


def reading() -> Reading:
    if sys.platform == "darwin":
        charging, battery = mac_power(_say_of("pmset", "-g", "batt"))
        return Reading(lid_closed(), charging, battery)
    return linux_reading()


def supported(now: Reading) -> str:
    """One line on what this computer can do, shown on the page."""
    if sys.platform == "win32":
        return "Windows: not offered, because the crew runs only on macOS and Linux."
    if now.lid_closed is None:
        return "No lid found: idle sleep is prevented on a Mac; on Linux your own sleep setting applies."
    return (
        "Keel cannot hold this laptop awake with the lid closed yet: close the lid and it may sleep, and work "
        "pauses until you open it."
    )


# -- the state --------------------------------------------------------------------------------------------------------


def _path(home: Path, *parts: str) -> Path:
    return home.joinpath(FOLDER, *parts)


def load(home: Path) -> dict[str, Any] | None:
    try:
        found = json.loads(_path(home, "mode.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) and isinstance(found.get("sessions"), dict) else None


@contextlib.contextmanager
def _locked(home: Path) -> Iterator[None]:
    path = _path(home, "lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        if fcntl is not None:
            fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def _save(home: Path, state: dict[str, Any]) -> None:
    notify._write(_path(home, "mode.json"), json.dumps(state, indent=2) + "\n")


def _change(home: Path, **changes: Any) -> None:
    with _locked(home):
        if state := load(home):
            _save(home, {**state, **changes})


def chosen(home: Path, session: str) -> bool:
    if not session or not is_on(home):
        return False
    state = load(home)
    return bool(state and session in state["sessions"])


@contextlib.contextmanager
def watcher_lock(home: Path, wait: bool = False) -> Iterator[bool]:
    """Held by the watcher for as long as it lives, which says more than its process number: a dead process can
    linger, and its number can be given to another. Yields False when someone else holds it."""
    path = _path(home, "watcher.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        if fcntl is None:  # pragma: no cover - the mode is not offered there
            yield True
            return
        try:
            fcntl.flock(handle, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True


def _watched(home: Path) -> bool:
    with watcher_lock(home) as free:
        return not free


def is_on(home: Path, now: float | None = None) -> bool:
    """Whether it is on. A watcher that is gone for long enough ends it here."""
    state = load(home)
    if state is None:
        return False
    now = time.time() if now is None else now
    if now - float(state.get("beat", 0)) > DEAD_SECONDS and not _watched(home):
        end(home, "its watcher stopped")
        return False
    return True


# -- telling the owner ------------------------------------------------------------------------------------------------


def keyboard(token: str) -> dict[str, Any]:
    return {
        "inline_keyboard": [
            [
                {"text": "📊 Status", "callback_data": f"mode:{token}:status"},
                {"text": "⏹ Turn off", "callback_data": f"mode:{token}:off"},
            ]
        ]
    }


def _tell(home: Path, text: str, token: str = "", api: notify.Api | None = None) -> None:
    config = notify.load_config(home)
    if config is None:
        return
    with contextlib.suppress(KeelError):
        api = api or notify.open_api(config, home)
        payload: dict[str, Any] = {"chat_id": config.chat_id, "text": text}
        if token:
            payload["reply_markup"] = keyboard(token)
        api.call("sendMessage", payload, timeout=notify.API_TIMEOUT)


def describe(home: Path, now: Reading | None = None) -> str:
    state = load(home)
    if state is None:
        return "Unattended mode is off."
    now = now or reading()
    left = max(0, float(state["since"]) + MAX_HOURS * 3600 - time.time())
    lines = [f"Unattended mode (experimental) is on, {left / 3600:.1f} h left."]
    lines += [f"• {entry.get('label', sid)}" for sid, entry in state["sessions"].items()]
    facts = []
    if now.battery is not None:
        facts.append(f"battery {now.battery}%")
    if now.charging is not None:
        facts.append("on power" if now.charging else "on battery")
    if now.lid_closed is not None:
        facts.append("lid closed" if now.lid_closed else "lid open")
    return "\n".join([*lines, ", ".join(facts)] if facts else lines)


# -- turning it on and off --------------------------------------------------------------------------------------------


def turn_on(home: Path, session: str, entry: dict[str, str], now: Reading | None = None) -> None:
    """For one session. Only the page calls this: the owner's click, never an agent or a Telegram message."""
    if sys.platform == "win32":
        raise ValidationError(supported(Reading()))
    if notify.load_config(home) is None:
        raise ValidationError("set up Telegram first: what needs you arrives there")
    if not SESSION.match(session):
        raise ValidationError("that is not a session")
    now = now or reading()
    if now.battery is not None and now.battery <= STOP_AT and now.charging is False:
        raise ValidationError(f"the battery is at {now.battery}%: plug in a charger first")
    with _locked(home):
        state = load(home)
        first = state is None
        if state is None:
            state = {
                "token": secrets.token_hex(4),
                "since": time.time(),
                "beat": time.time(),
                "pid": 0,
                "sessions": {},
                "charging": now.charging,
                "lid_closed": now.lid_closed,
            }
        state["sessions"][session] = entry
        _save(home, state)
    said = (
        f"is on for {entry.get('label', session)}"
        if first
        else f"also covers {entry.get('label', session)}"
    )
    note = f"\n{supported(now)}" if first and now.lid_closed is not None else ""
    _tell(home, f"🟢 Unattended mode (experimental) {said}.{note}", state["token"])


def end(home: Path, reason: str) -> bool:
    """Off for every session, said once however many ask."""
    with _locked(home):
        try:
            _path(home, "mode.json").unlink()
        except OSError:
            return False
    _tell(home, f"⚪ Unattended mode is off: {reason}.")
    notify.note(home, "info", "unattended mode off", why=reason)
    return True


def turn_off(home: Path, session: str, reason: str = "you turned it off") -> None:
    """For one session; with the last one, it is off."""
    with _locked(home):
        state = load(home)
        if state is None or state["sessions"].pop(session, None) is None:
            return
        _save(home, state)
    if not state["sessions"]:
        end(home, reason)


# -- Claude Code sessions, as the hooks see them ----------------------------------------------------------------------


def _seen(home: Path, session: str) -> Path | None:
    return _path(home, "seen", f"{session}.json") if SESSION.match(session) else None


def saw(home: Path, session: str, key: str) -> None:
    """A sign of life from a Claude Code session: the page lists these, and a silent one ends."""
    if path := _seen(home, session):
        with contextlib.suppress(OSError):
            notify._write(path, json.dumps({"project": key}))


def closed(home: Path, session: str) -> None:
    """It closed, or its wait for a reply ran out."""
    if path := _seen(home, session):
        path.unlink(missing_ok=True)
    turn_off(home, session, "the last session ended")


def claude_sessions(home: Path, now: float | None = None) -> dict[str, str]:
    """Session id to project, for those heard from lately. A silent one is forgotten."""
    now = time.time() if now is None else now
    found = {}
    for path in sorted(_path(home, "seen").glob("*.json")):
        try:
            if now - path.stat().st_mtime > SILENT_SECONDS:
                path.unlink(missing_ok=True)
                continue
            found[path.stem] = str(json.loads(path.read_text(encoding="utf-8"))["project"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return found


def _finished(home: Path, session: str, entry: dict[str, str], now: float) -> bool:
    if entry.get("kind") != "crew":
        return session not in claude_sessions(home, now)
    task = entry.get("task", "")
    try:
        ws = Workspace.open(entry.get("root", ""))
        item = ws.get_item(crew.TODOS, task)
    except KeelError:
        return True  # discarded or deleted
    if item.state in crew.FINISHED:
        return True
    job = crew.load_state(ws.root).get(task, {})
    return job.get("status") == "waiting" and job.get("question") in {crew.STOPPED, crew.HALTED}


# -- the watcher ------------------------------------------------------------------------------------------------------


def _resume_limited(entry: dict[str, str], now: float) -> None:
    """A job whose limit has passed and whose runner is gone is started again."""
    with contextlib.suppress(KeelError):
        ws = Workspace.open(entry.get("root", ""))
        job = crew.load_state(ws.root).get(entry.get("task", ""), {})
        if job.get("status") == "limited" and now > float(job.get("resume_at", 0)) + 60:
            crew.start(ws, ws.get_item(crew.TODOS, entry["task"]))


def tick(home: Path, now: Reading, clock: float | None = None) -> bool:
    """One look at the computer and the sessions. Sends what changed, once each. False when it has ended."""
    clock = time.time() if clock is None else clock
    state = load(home)
    if state is None:
        return False
    token = str(state["token"])
    if clock - float(state["since"]) >= MAX_HOURS * 3600:
        end(home, f"{MAX_HOURS} hours have passed")
        return False
    if now.battery is not None and now.battery <= STOP_AT and now.charging is False:
        end(home, f"the battery is at {now.battery}% and not charging")
        return False
    for session, entry in list(state["sessions"].items()):
        if _finished(home, session, entry, clock):
            turn_off(home, session, "the last session ended")
        elif entry.get("kind") == "crew":
            _resume_limited(entry, clock)
    if load(home) is None:
        return False
    changes: dict[str, Any] = {"beat": clock}
    level = "" if now.battery is None else f" (battery {now.battery}%)"
    if now.lid_closed is not None:
        if now.lid_closed and not state.get("lid_closed"):
            _tell(home, f"💻 Lid closed{level}. {supported(now)}", token)
        elif state.get("lid_closed") and not now.lid_closed:
            _tell(home, f"💻 Lid opened{level}.", token)
        changes["lid_closed"] = now.lid_closed
    if now.charging is not None:
        if state.get("charging") and not now.charging:
            _tell(home, f"🔋 Unplugged{level}.", token)
        changes["charging"] = now.charging
    if now.battery is not None and now.battery < WARN_BELOW and not state.get("warned"):
        _tell(
            home,
            f"🪫 The battery is at {now.battery}%, below {WARN_BELOW}%. Unattended mode turns off at {STOP_AT}% "
            "unless it is charging.",
            token,
        )
        changes["warned"] = True
    _change(home, **changes)
    return True


def _hold_idle() -> Callable[[], None]:
    """Keep a Mac from idle-sleeping for as long as this process lives. No setting is changed."""
    if sys.platform != "darwin" or not shutil.which("caffeinate"):
        return lambda: None
    process = subprocess.Popen(  # noqa: S603
        ["caffeinate", "-i", "-w", str(os.getpid())],  # noqa: S607
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return process.terminate


def watch(
    home: Path,
    read: Read = reading,
    hold: Callable[[], Callable[[], None]] = _hold_idle,
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
    wait: int = notify.LONG_POLL,
) -> None:
    """Run while any session is chosen: look, report, and take taps and replies at once."""
    with watcher_lock(home, wait=True):  # an earlier one may still be on its way out
        _watch(home, read, hold, clock, sleep, wait)


def _watch(
    home: Path,
    read: Read,
    hold: Callable[[], Callable[[], None]],
    clock: Callable[[], float],
    sleep: Callable[[float], None],
    wait: int,
) -> None:
    mine = os.getpid()
    _change(home, pid=mine, beat=clock())
    release = hold()
    last = clock()
    try:
        while (state := load(home)) is not None and state.get("pid") == mine:
            now = clock()
            if now - last > notify.SLEEP_GAP_SECONDS:
                gap = max(1, round((now - last) / 60))
                _tell(
                    home, f"💤 This computer was asleep for about {gap} min.", str(state["token"])
                )
            last = now
            polled = False
            try:
                if not tick(home, read(), now):
                    return
                if config := notify.load_config(home):
                    polled = notify.poll_once(config, home, timeout=wait)
            except (KeelError, OSError, ValueError) as error:  # the net is down: try again
                notify.note(home, "warn", "unattended watcher", error=str(error))
            if not polled or not wait:
                sleep(2)
    finally:
        release()


def start_watcher(home: Path) -> None:
    """One background process, unless it is already there."""
    state = load(home)
    if state is None or (state.get("pid") and _watched(home)):
        return
    with _path(home, "watcher.log").open("a", encoding="utf-8") as out:
        process = subprocess.Popen(  # noqa: S603
            [sys.executable, "-P", "-m", "keel.unattended"],
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=out,
            start_new_session=True,
            env={**os.environ, "KEEL_HOME": str(home)},
        )
    _change(home, pid=process.pid, beat=time.time())


def tap(config: notify.Config, home: Path, api: notify.Api, query: dict[str, Any]) -> bool:
    """Status or Turn off, pressed on the phone. A button of an earlier run of the mode does nothing."""
    parts = str(query.get("data", "")).split(":")
    if len(parts) != 3 or parts[2] not in {"status", "off"}:
        return False
    state = load(home)
    current = state is not None and state["token"] == parts[1]
    said = "OK" if current else "That button is no longer live"
    with contextlib.suppress(KeelError):
        api.call(
            "answerCallbackQuery",
            {"callback_query_id": query.get("id"), "text": said},
            timeout=notify.API_TIMEOUT,
        )
    if current and parts[2] == "off":
        end(home, "you turned it off from your phone")
    elif current:
        from keel import crew_phone

        crew_phone.status(config, home, api)
    return True


if __name__ == "__main__":  # pragma: no cover - the background process
    watch(user_dir())
