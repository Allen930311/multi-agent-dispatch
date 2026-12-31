---
name: multi-agent-dispatch
description: Coordinate multi-agent work in any repo - the Owner may name who does what. dispatch.py ask sends one worker to read or write text with no branch or review; dispatch.py run does author, review and draft PR with any named author and reviewer among OpenCode free models, Codex and headless Claude Haiku/Sonnet and agy (Antigravity CLI, headless `agy -p`). Use when the user says 派工, 統籌, dispatch, names a worker for a job (e.g. Haiku 寫 Codex 審, 交給 agy 讀), or asks to run several tasks in parallel.
---

# Multi-agent dispatch

Version 4.13.0 (2026-12-31). The same number is in `VERSION` and `dispatch.py --version`.

Three commands: `ask` (a question, nothing changes), `job.py` (routine work inside a repo), `run` (author, tests, review, draft PR).

## Decide first

1. Default: do it yourself. Writing the brief and checking the answer usually costs more than the work.
2. A second opinion or a read-only check: `ask`. For a simple read, Claude may use a native Haiku sub-agent.
3. `run` only when the acceptance command is already green on the unchanged base and you can name the main files. Only dispatch.py commits and pushes.
4. After 2 runs of the same task without a PASS, stop dispatching it: do it directly or report to the Owner.

**Who.** When the Owner names a worker, reviewer or model, use exactly that: no substitution or fallback; report a failure instead. Otherwise choose from the table, and report who did it and why.

| Worker | Good for | Limits |
|---|---|---|
| `codex` | Logic, data, security; default author and reviewer | Limited quota |
| `claude-sonnet` | Review when Codex is out, harder writing | Reviews from the diff only |
| `claude-haiku` | Fast simple reads, small scoped edits | File tools only |
| `opencode` | Quick free digests and copy | Weakest, always checked; cannot review; start several at least 30 s apart |
| `agy` | `ask`, `--author agy`, `--reviewer agy` (2026-12-19) | Input goes to Google. Never touch its login or runtime, never `--dangerously-skip-permissions`: [agy.md](references/agy.md) |

**Models.** dispatch.py picks each pool's default (Codex: newest `*-luna`). Pass `--model <pool>=<model>` (`ask`: `--model <model>`) only when the Owner names one.

**Review.** Logic, data and security changes always get an independent reviewer. Skip review only when the acceptance command really exercises the change, the risk is low and the author is not a free model. Check `ask` text you will rely on against its source. When the Owner says no review, use `--reviewer none` and say it is unreviewed.

## Ask

```powershell
python ~/.claude/skills/multi-agent-dispatch/dispatch.py ask <task-id> --pool <pool> --prompt <file> [--read <file-or-folder>]... [--model <model>]
```

The answer is in `<out>/<task-id>/result.md`. Workers see a copy of the text, never the repository. Secret-like content, sensitive names and links are refused; split a job refused as too large.

## Job

```powershell
python ~/.claude/skills/multi-agent-dispatch/job.py run --cwd <repo-folder> --prompt <file> [--name id] [--sandbox read-only|workspace-write] [--model slug]
python ~/.claude/skills/multi-agent-dispatch/job.py report [--days 7]
```

One Codex job in a repo, with that repo's AGENTS.md loaded. Default sandbox is read-only; use workspace-write only when edits are wanted. It prints `JOB <status> ... result=<path>`; a write job that stops early is told to continue. `NO_CHANGE`: it still edited nothing; `UNFINISHED`: it still says work is left, read the result.

## Run

```powershell
python ~/.claude/skills/multi-agent-dispatch/dispatch.py run <task-id> --wt auto --prompt <file> --lane low|high --accept "<command>" --allowed <path> --title "<PR title>"
```

`low`: docs, tests, small mechanical changes. `high`: logic, data, security. `--wt auto` takes and locks a free slot. Read `task_id` from the result line (a used id gets a suffix). The result is a draft PR; the runner never merges it.

**The brief** needs four things:
- What is wrong and what must be true afterwards. Settle conflicts between requirements first, and say what happens with empty, missing, tied or duplicate input. Ask the Owner only for real product choices.
- `--allowed`: the main files. You need not guess every neighbour: the author is told this list and may add a source, test or doc file it really needs; the reviewer judges each one (`scope_admitted`). Data, configuration and project rule files must be listed, otherwise the run stops.
- What must not be touched, by name, in the brief itself.
- `--accept`: a narrow command that passes on the unchanged base and collects the tests you mean. Create its `--basetemp` parent.

| Flag | Use |
|---|---|
| `--author <pool>` (repeat for order), `--reviewer <pool>` or `none` | Name who does it. `none` gives `PASS_UNREVIEWED`: never merge it as reviewed; unlisted files then stop the run |
| `--may-touch <path>` | A data, configuration or rule file the change may also need |
| `--seed-patch <patch>` | Continue from kept work without an author; no `--base` needed, a moved base is merged |
| `--hard` | Difficult task: Codex uses xhigh |
| `--final-max` | One last Codex review at max, for security or data changes |
| `--accept-timeout <s>` | Slow but green suite (default 600, max 3600) |
| `--body-file`, `--trailer-file`, `--pr-trailer-file`, `--no-trailer` | PR text and attribution; defaults come from `repos.json` |
| `--base`, `--no-pr`, `--repo` | Other base; repo without GitHub; repo other than the current folder |

`repos.json` can refuse free pools (`no_free_pools`) or protect paths (`free_pool_deny`). Never put unpublished data in `--allowed` on the low lane.

**Read the result** (`error` and `open_findings` in `summary.json`):

| State | Do |
|---|---|
| `PASS` | Reviewed and clean |
| `PASS_WITH_FINDINGS` | Tests pass, no high finding, but medium ones are open (also on the PR): fix or refute each with evidence before merge, never report it as a clean PASS |
| `BASELINE_FAILED` | `--accept` is already red on the base: fix the command or do the task directly |
| `NEEDS_SCOPE_DECISION` | You decide, not the Owner: rerun with the printed `resume_hint`, dropping files the task does not need |
| `FAIL`, "no diff" | The error ends with the author's last words: fix that cause in the brief |
| `BLOCKED` | A high finding is left after the fix rounds: sharpen the brief or change the author, do not repeat |
| `ENVIRONMENT_ERROR` | Machine or Codex quota, not the task: rerun after the reset or with another worker, with `--seed-patch <recover_patch>` |

A slot with leftovers: take another one. Delete leftovers yourself only when every path is untracked, older than 6 h, and no lock or worker holds the slot; list them in your report.

## Finish

Start `run` and `job.py` with `run_in_background`; the exit is the only wake-up, so don't poll. Every run and ask adds a line to `runs.jsonl` (`runs_report.py` sums it). Before merge check `scope_expanded` and reproduce every finding you act on. Missing evidence is never PASS. On any non-PASS and before merge read [review.md](references/review.md); before worktree cleanup [worktrees.md](references/worktrees.md); routing, quota and egress: [policy.md](references/policy.md); manual fallback: [tasks.md](references/tasks.md).
