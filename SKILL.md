---
name: multi-agent-dispatch
description: Coordinate multi-agent work in any repo - the Owner may name who does what. dispatch.py ask sends one worker to read or write text with no branch or review; dispatch.py run does author, review and draft PR with any named author and reviewer among OpenCode free models, Codex and headless Claude Haiku/Sonnet and agy (Antigravity CLI, headless `agy -p`). Use when the user says 派工, 統籌, dispatch, names a worker for a job (e.g. Haiku 寫 Codex 審, 交給 agy 讀), or asks to run several tasks in parallel.
---

# Multi-agent dispatch

Version 4.10.0 (2026-12-19). The same number is in `VERSION` and `dispatch.py --version`; every copy of this skill must match it.

**agy is usable again (v4.10.0, 2026-12-19).** The official FAQ and Antigravity Additional Terms section 6 now permit running the unmodified `agy -p` as a tool or subagent of another harness. Use `dispatch.py ask --pool agy` (read-only), `--author agy` (accept-edits in the worktree) and `--reviewer agy` (read-only diff review); the default model is `gemini-helium-medium` (`--model agy=<name>` to change, see `agy models`). Never read or reuse agy's OAuth credentials, never modify its runtime, never use `--dangerously-skip-permissions`, never share the login with other people. Repo policy (`no_free_pools`, `free_pool_deny`) and the secret scan still apply because the input goes to Google. Details and sources: [agy.md](references/agy.md).

## Decide first

Total cost is dispatch + execution + checking + redo; a cheap worker that needs redoing is not cheap. Take the first step that fits:

1. Default: do it yourself. Writing the brief and checking the answer usually costs more than the work (2026-10/11: `run` passed 52 of 203 times; `ask` 29 of 32).
2. A second opinion or a read-only check: `ask`. No branch, commit, review or PR. For a simple read, Claude may use a native Haiku sub-agent instead.
3. `run` only when the acceptance command is already green on the unchanged base and you can name the files the change may touch. dispatch.py checks the first (`BASELINE_FAILED`). Only dispatch.py commits and pushes.
4. After 2 runs of the same task that did not PASS, stop dispatching it: do it directly or report to the Owner (29 tasks were retried 95 times).

**Who.** Roles are not tied to workers. When the Owner names a worker, reviewer or model, use exactly that: no substitution or fallback; report a failure instead. Otherwise you choose from the table, may switch after a failure, and report who did it and why. There is no `auto` flag: decide, then pass explicit names.

**Models.** Each pool has one default and dispatch.py applies it; never pick another model on your own. Codex is always the newest `*-luna`. Claude pools are haiku / sonnet, OpenCode stays on its approved `-free` list. Only when the Owner names a model, pass `--model <pool>=<model>` (`run`, repeatable, every role of that pool) or `--model <model>` (`ask`). A named Codex model that `codex debug models` does not list ends as ENVIRONMENT_ERROR. Codex effort is medium; max only via `--final-max` for security- or data-related changes. A Codex stage is stopped when it has printed nothing for 900 s (`DISPATCH_CODEX_IDLE`, at least 60), or at its total cap of 2700 s (medium/high) or 3600 s (xhigh/max); `--max-minutes` still bounds the whole run. The log then ends with `[dispatch] worker stopped after ...`.

**Review in auto mode.** Logic, data and security changes always get an independent reviewer. Other code may skip review only when the acceptance command really exercises it, the risk is low and the author is not a free model. Free-model output is always checked by something stronger. `ask` text you will rely on is checked by you against its source. When the Owner says no review, use `--reviewer none` and say it is unreviewed.

| Worker | Good for | Limits seen in real runs (2026-11-05) |
|---|---|---|
| `opencode` | Quick free digests and copy | 6-29s. Weakest, always checked. Cannot review. Launch several at least 30s apart |
| `claude-haiku` | Fast simple reads, small scoped edits | 4-10s. Claude quota. File tools only |
| `claude-sonnet` | Review when Codex is out, harder writing | Reviews from the diff only |
| `codex` | Logic, data, security; default reviewer | 11-24s for an answer, stdin up to 400000 chars. Limited quota |

## Ask

```powershell
python ~/.claude/skills/multi-agent-dispatch/dispatch.py ask <task-id> --pool <pool> --prompt <file> [--read <file-or-folder>]... [--model <model>]
```

The answer is in `<out>/<task-id>/result.md`; the one-line JSON gives the path. Workers see a copy or embedded UTF-8 text, never the repository. Secret-like content, sensitive names and links are refused (so a file that itself contains secret-detection patterns must be excerpted). Split a job refused as too large. A failed id can be retried; a PASS is never overwritten.

## Job (routine work inside a real repo)

## Run

```powershell
python ~/.claude/skills/multi-agent-dispatch/dispatch.py run <task-id> --wt auto --prompt <file> --lane low|high --accept "<command>" --allowed <path> --title "<PR title>"
```

Confirm task, allowed paths, acceptance command and authorization with the Owner once. `low`: docs, tests, small mechanical changes. `high`: logic, data, security. Both lanes author with Codex unless `--author` names another (OpenCode authored 0 of 6 stages, 2026-10/11; `--author opencode --author codex` still tries it first). `--wt auto` takes the first free `claude-work-1|2` slot (then `codex-`, `opencode-`, `agy-work-1|2`) of the repository in the current directory (or of `--repo <checkout path or folder name>`) and reports it as `slot` in the result line; a slot can still be named explicitly as `--wt <root>/<repo>/<agent>-work-1|2`; the slot name does not pick the author; a slot is locked for the whole run, so two runs never share one, and when no slot is free the run ends with "environment unavailable: no free slot" and the reason per slot. A task id that was already used gets `-2` … `-9` appended automatically; always read `task_id` from the result line. The runner registers the task, so don't pre-register it.

| Flag | Use |
|---|---|
| `--author <pool>` (repeat for order) | Only these authors run |
| `--reviewer <pool>` | `codex`, `claude-haiku`, `claude-sonnet` or `none` (state `PASS_UNREVIEWED` in summary.json; never merge it as reviewed). Its failure is BLOCKED. OpenCode cannot review |
| `--model <pool>=<model>` | Owner-named model only, see **Models** |
| `--may-touch <path>` | Adjacent files the change may need (tests, ledger, interface); listed as `scope_expanded` |
| `--seed-patch <patch>` | Resume from kept work; no author runs, still scope/secret/review checked |
| `--body-file`, `--trailer-file`, `--pr-trailer-file` | Optional; the PR body defaults to the task id plus the first 3000 characters of the prompt, and the commit / PR attribution lines default to `trailer` / `pr_trailer` of the `"*"` entry (or the repository's entry) in `repos.json` |
| `--prescreen` | Advisory free pre-screen (OpenCode). Off by default: its findings feed no decision |
| `--final-max` | Codex reviewer at max effort for the last round |
| `--base`, `--no-pr`, `--no-trailer` | Other base; repo without GitHub; deliberately no attribution |

`repos.json` per repository can refuse free pools (`no_free_pools`) or deny paths to free pools (`free_pool_deny`, now applied to OpenCode); never put unpublished data in `--allowed` on the low lane. The `"*"` entry holds defaults for every repository and a repository's own entry overrides it. Workers never get Git or GitHub credentials. The result is a draft PR, never marked ready or merged by the runner.

**Before launch** (19 of the 2026-10/11 runs died here, before any worker ran):
- `--wt auto`, not a bare slot name (`codex-work-1` resolves against the current folder and does not exist) or a hand-made folder. A named slot must be clean. `--wt auto` tries the claude slots first, then codex, opencode and agy slots; never report "no free slot" before the error lists them all. Leftovers: the error shows each path as tracked/untracked with its age. Delete them yourself (only those paths, and list them in your report) only when ALL hold: every path is untracked, no slot lock or running worker, each older than 6h. Anything else (tracked changes, fresh files, a lock): take another slot, never clean it.
- `--seed-patch`: the file exists and was made on the commit you pass as `--base` (default is the latest base, which may have moved). A patch may delete files.
- `--accept` collects the tests you mean and passes on the base: the runner runs it on the unchanged base first and stops as `BASELINE_FAILED` (no author started, about 80 s) when it fails, writes files or runs no tests. A command that is meant to be red before the change cannot be used; do that task directly. Create its `--basetemp` parent.

**Rule-heavy prompts.** For logic and data tasks (selection, retirement, quotas, schedules, parsers) write the edge-case rules into the prompt before dispatch, because the author picks one reading and review then finds the others round after round. Settle every conflict between requirements first ("retire all X" vs "at most 200 per run": which wins, and in what order are the 200 chosen); say what happens to missing or unreadable input files, empty input, ties and duplicates, and whether a failure skips the item, stops the run or fails open; name the cases the tests must cover. Ask the Owner only when the answer is a real product choice; otherwise decide and write it down.

**When it does not PASS.** `BASELINE_FAILED`: the acceptance command already fails on the base; fix the command or do the task directly, never rerun as is. A failed acceptance command is handed back to the author up to twice before review (with the output tail); `accept_log` in summary.json points to the failing log; a failed temp-folder cleanup is reported as `cleanup_failed` and no longer changes the result. `NEEDS_SCOPE_DECISION`: you decide, not the Owner; rerun with `--may-touch` and `--seed-patch`, or drop the extra files. `ENVIRONMENT_ERROR`: fix the machine, rerun with `--seed-patch <recover_patch>`; "acceptance command misconfigured" means `--accept` ran no tests, had bad arguments or a missing `_tmp` path (create `--basetemp` parents yourself): fix the command, not the change. Kept patches (`partial_*`, `recover_patch`) are always the full change from the run's base. Review round 1 is a full review; later rounds only verify the earlier findings and the fix, and a new finding blocks only with a concrete failing scenario. When a verify round has more blocking findings than the round before, the run stops as BLOCKED with "review findings are not converging" instead of using all three rounds (an equal count continues: replayed on 2026-10/11 runs, stopping on equal killed 3 runs that later passed): rerun with a sharper prompt or a stronger author rather than repeating. Details in [review.md](references/review.md).

**4.9.0 repairs (2026-12-05; 155 runs 2026-11-28..12-04, 74% of run time went to non-PASS runs).** (1) The default branch moving during a run no longer fails it: before the push the runner merges the new default branch into a temporary commit (`git merge-tree`, the pushed branch is never rewritten), runs the acceptance command on that merged tree, and re-reviews only when upstream touched the same files or project rule/config files; a real merge conflict still fails and keeps `recover.patch` (summary `main_moved`). (2) Draft PR creation verifies the remote branch SHA, reuses an existing open PR, and retries only transient GitHub errors (5/15/30 s). (3) A baseline failure names its kind in summary `baseline_kind` (`BASELINE_TIMEOUT`, `BASELINE_RED`, `BASELINE_WRITES_FILES`) with the log tail; `--accept-timeout <s>` (default 600, max 3600) is for slow but green suites, never a way to skip tests. (4) `repos.json` key `may_touch_default` (with `may_touch_default_source`) adds project-owned adjacent paths that exist in the checkout; a scope stop prints `resume_hint`. (5) `python runs_report.py` reports `ask` and `run` separately and follows retries by `seeded_from` (rows before this version: UNKNOWN). Not changed: workspace leftovers are still never deleted automatically; review rounds stay at three.

## Finish

Run the runner with `run_in_background` and keep the session open; its exit is the only wake-up, so don't Monitor, poll or call pools.py around it. After a resumed session check `pools.py status`. Read the one-line result; every run and ask also appends one line to `runs.jsonl` in this folder (state, version, seconds, tokens, rounds, reason) so results outlive `_tmp`. Open `summary.json` only when it is not PASS, and check `scope_expanded` before merge. Reproduce every finding before accepting a fix. Missing evidence is BLOCKED or ENVIRONMENT_ERROR, never PASS. On any non-PASS and before merge read [review.md](references/review.md); before worktree cleanup read [worktrees.md](references/worktrees.md). Routing internals, quota and egress rules: [policy.md](references/policy.md); manual fallback: [tasks.md](references/tasks.md); agy hand-off: [agy.md](references/agy.md).
