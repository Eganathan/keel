# Evals: is a way of working worth what it costs?

`keel eval` does the **same task** in two or more ways and checks each result **by code**. You get numbers to
compare: did it pass, what did it cost, how long did it take.

```sh
keel eval run evals/bug-fix --ways plain,quick
keel eval report
```

Real runs call Claude and cost money. Before anything runs, Keel says what will run, on which project, and the most
it can cost (the task's budget × ways × times), then asks `y/N`. `--yes` skips the question.

| Option | What it does |
|---|---|
| `--ways plain,quick` | The ways to compare. Needed. |
| `--times 5` | Runs of each way (default 1). |
| `--keep` | Leaves each copy of the project and prints where, so you can read both results. |
| `--out path` | Results file or folder (default: `evals/results.jsonl` in your workspace). |

## From a finished job, with one click

On the **Numbers** page, **Compare a job** makes the task for you from a job the crew has finished: its words, the commit
it started from, the project's check, and the tests the job added as the hidden files. You choose the ways, how often, and
the most a run may cost, and see the total before anything starts. A job that added no tests is checked only by the tests
the project already had, which says less.

## The ways

| Way | What runs |
|---|---|
| `plain` | One `claude -p` with your request, with the tools and permission mode of a crew worker. No Keel. |
| `quick` | The crew: worker, then QA. |
| `full` | The crew: planner, worker, QA. |
| `auto` | The crew: the project manager sizes the job and picks the team. |

Add a model to any of them: `plain:sonnet`, `quick:haiku`. Without one, `plain` uses Claude Code's default model and
the crew uses its own model for each role, so **name the model** when you want to compare only the way of working.
The crew still moves a role one model up after it fails twice, as in real work, so `quick:haiku` can spend money on
sonnet. Each run records the models that ran.

## A task

A task is a folder. Its name is the task's name in the results.

```
bug-fix/
  task.json
  project/        a tiny project
  hidden/         tests the agent never sees
```

| Field in `task.json` | Meaning |
|---|---|
| `title` | A short name, shown before the run. |
| `request` | The words the agent gets. The same for every way. |
| `repo` | A folder inside the task folder, or the path (`/…` or `~/…`) of a git repository. |
| `at` | Optional: the commit to start from (a git repository only). |
| `check` | One command, run by Keel after the work. Exit 0 means passed. No shell: no `&&`, no pipes. |
| `hidden` | Optional folder copied over the result before the check. |
| `budget_usd` | The limit for one run of one way (default 2). |
| `crew_check` | Optional: the project's check, as you would set it in the crew's settings. |

Without `crew_check` the crew guesses one and runs it after each turn that commits. For a Python or Go project that is
the whole test suite; if it takes more than 15 minutes, the crew counts it as failed and pays for another turn.
`plain` has no such check.

Three small examples are in `evals/`: a bug fix (`bug-fix`), a small feature with an edge case (`small-feature`),
and a change that must not break something else (`keep-behaviour`). Their hidden tests fail before the work.

## Add a task from a real project

Say you keep an app in `~/projects/app`, a git repository, and you want to know which way builds a CSV export best.

1. Make a task folder **outside the app's repository**, so no agent can find the hidden tests in it, for example
   `~/evals/csv-export/`.
2. Note the commit to start from. If the feature is built already, take the commit before it. Keel removes later
   commits, branches and tags from the copy, so the answer is not in its history.
3. Write `task.json`:

   ```json
   {
     "title": "Export the list as CSV",
     "request": "Add to_csv(tasks) in export.py: one header row, then one row for each task. Commit the work.",
     "repo": "~/projects/app",
     "at": "1a2b3c4",
     "check": "python3 -m unittest hidden_tests.test_export",
     "hidden": "hidden",
     "budget_usd": 3
   }
   ```

4. Write what you would check by hand as a test in `hidden/hidden_tests/test_export.py`. Say in the request
   everything the test expects (names, format, edge cases). A test of something you never asked for measures luck.
5. Run it: `keel eval run ~/evals/csv-export --ways plain:sonnet,quick:sonnet`.

The clone holds only what is committed. `.venv`, `node_modules`, `.env` files and uncommitted work are not there,
and submodules and large-file storage are not fetched. If the check needs steps first (an install, say), put a
script in `hidden/` and use `"check": "sh check.sh"`. If the check passes before any work, Keel warns you and marks
the runs: such a check proves little.

The agents get the crew's tools only. These include `uv run`, `npm test`, `python3 -m unittest` and `pytest`, but not
every project's test command. A worker that is refused one asks about it, and the stand-in owner cannot allow it. The
check is run by Keel and is not affected.

## What happens in a run

- A new temporary folder, with its own Keel home. Your linked Telegram, add-ons, Smriti memory and allowed commands
  are not used.
- A copy of the project (a clone, for a git repository) with no remote. The real project is not changed.
- For the crew, a new workspace with the guard installed. Your crew settings, skills, rules and what the crew has
  learned from you are not there.
- A stand-in owner: it approves each document, and answers a question with "Use your recommendation.", twice at
  most. It cannot give an agent a permission it does not have.
- The run ends when the work is done, the budget is spent, or it has failed. Then the hidden files are copied in
  and the check runs.

If Claude cannot be used at all (not signed in, usage limit, no connection), the evaluation stops and records
nothing for that run: that says nothing about the way of working.

## The numbers

One line of JSON for each run, with no message text:

| Field | Meaning |
|---|---|
| `at`, `task`, `way`, `models`, `keel` | When, what, how, on which models, with which Keel. |
| `passed` | The check's answer. |
| `cost_usd` | What Claude Code reports for every call of the run. With a subscription it is not what you are billed. |
| `tokens_new`, `tokens_cached`, `tokens_out` | Read for the first time, read from the cache, written. |
| `seconds` | From the first call to the last, the crew's own checks included; setting up and the final check not. |
| `turns` | Calls of `claude -p`. |
| `answers` | Times the stand-in owner approved or answered. You would have had to. |
| `files`, `lines` | Files changed, and lines added and removed, committed or not. |
| `stopped_by` | `none`, `budget` or `failed`. A run can stop as `failed` and still pass the check. |
| `cost_complete` | `false` when a call ran out of time, so its cost is not known. |

`keel eval report` shows, for each task and way, the runs, how many passed, and the medians. `--task bug-fix` shows
one task. A web page can read the same with `keel.evals.summary(workspace_root)`.

## What they do not prove

- **A few runs prove nothing.** The same way on the same task varies a lot. Under 5 runs the report says so; 5 is a
  floor, not proof.
- **Passed means the check passed.** It says nothing about clean code, a good design or a change you would accept.
  Read the results with `--keep`.
- **A small task is not your work.** A way that is not worth it on a one-line fix may be on a feature across ten
  files.
- **The crew here is bare.** In your own work it has your skills, rules, memory and earlier answers.
- **Your Claude Code settings apply to every way** (your own `CLAUDE.md` and hooks, for example), so results from
  two computers may differ.
- **Models change.** Compare runs made close together. A run may also find part of its prompt still cached from
  the run before, which lowers its cost.

## Safety

Agents work, and the check runs, **on this computer as you**. The check runs code an agent wrote. The copy has no
remote and the tools are the crew's, but this is not a sandbox. Use projects and tasks you trust. A crew agent is
refused `keel eval run`.
