# The Mac lid test (issue #52)

Before Keel changes any power setting itself, the owner tries the setting by hand once. This answers one question: **does work go on with the lid closed?** It takes about 30 minutes. Only you run these commands; Keel and its agents do not.

`pmset disablesleep` is not in Apple's `pmset` manual, so nothing about it is taken as true until this test says so. While it is on, the laptop stays awake and warm: keep it on a desk, not in a bag.

## Before

Note the value you start with (`SleepDisabled 0`, or no such line):

```sh
pmset -g | grep -i sleepdisabled
```

Start the Keel page (`keel ui`), open **Settings → Telegram** and switch Unattended mode on for one session. Its watcher reads Telegram, so your phone can test work, Wi-Fi and the token at once.

## Test

1. Turn the setting on, and start a clock that writes a line every 30 seconds:

   ```sh
   sudo pmset -a disablesleep 1
   while true; do date '+%T'; pmset -g batt | tail -1; pmset -g therm; sleep 30; done | tee ~/lid-test.log
   ```

2. Lock the screen, close the lid, wait 10 minutes **on battery**. From the phone send `/status`.
3. Open the lid, plug in, close it for 10 minutes more. Send `/status` again.
4. Open the lid, press Ctrl-C to stop the clock, then put the setting back:

   ```sh
   sudo pmset -a disablesleep 0
   pmset -g | grep -i sleepdisabled
   ```

5. Close the lid once more for 5 minutes and check that the Mac did sleep.
6. Optional: `sudo pmset -a disablesleep 1`, restart, read the value again, then set it back to `0`. This says whether the setting survives a restart.

## What to tell the crew

| Look at | Answer |
|---|---|
| `~/lid-test.log` | Is there a line about every 30 seconds while the lid was closed, on battery and on power? |
| Telegram | Did `/status` answer both times, saying "lid closed"? |
| After step 5 | Did the Mac sleep once the value was back to 0? |
| Heat and battery | How much battery did 10 minutes take? Did `pmset -g therm` show a warning? Was it hot? |
| Step 6 | The value after the restart. |

If work went on, Keel gets a small root helper that sets this from the macOS password dialog and always restores it. If it stopped, there is no helper, and working with the lid closed needs an external display.
