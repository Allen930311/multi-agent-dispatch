# Review and acceptance

The runner reviews the exact committed diff with a fresh read-only reviewer: Codex by default, or the one named with `--reviewer`. Classify every finding as confirmed, false positive with evidence, Owner-accepted risk, deferred Low with written reason, or unclassified. Confirmed findings return to the author pool; each successful fix is a new runner-owned commit and gets a fresh review. A failed fix stage cannot be followed by PASS. Severity has fixed meanings given to the reviewer (`SEVERITY_RULE`): high means a missing or wrong requirement, wrong results, data loss, a security hole or a crash on a normal path; medium means an edge case the real callers or data can produce, with the source of that input named; low means style, speculation or input nobody sends (hand-corrupted files, absurd sizes), never blocking. Round 1 reviews the whole diff exhaustively. Rounds 2 and 3 are verify rounds: the reviewer gets the earlier blocking findings and the diff of the fix, marks each finding `unfixed`, `fix` (introduced by the fix) or `new`, and may add a new finding only with a concrete failing scenario; stage records carry `mode` `full` or `verify`. A `new` medium in a verify round starts no further round; it is kept in `open_findings`. Fixing stops after round 3, earlier when a verify round has more to fix than the round before (an equal count continues, audit 2026-11-13), or when the author looks at the findings and changes nothing. Then: a high finding left = `BLOCKED`; only mediums left = `PASS_WITH_FINDINGS`, listed in summary.json and as a comment on a private PR (v4.13.0; before, one medium discarded the whole finished run). The coordinator fixes or refutes each open finding before merge. When the default branch moved over the same files or a rule file, the reviewer gets the upstream diff and reports only defects of the combination, not a second full review. Low findings remain in the summary. Since v4.7.0 the fix prompt asks the author to fix the rule behind each finding, not only the quoted input, and to add a table-driven test of its variants: 33 of 42 BLOCKED runs (2026-10/11) were review rounds finding new variants of the same rule after single-case fixes.

Private repositories receive a draft PR before review; public or unknown visibility is pushed only after clean review. The runner never marks a PR ready or merges it. `--accept` runs credential-free at the specified point in the workflow; a nonzero result or tracked-file mutation fails. Scope violations, secret-like diffs (a `key=value` hit is excused only when the value is made of placeholder words such as `fake-key-value`, or, unquoted, is an UPPER_SNAKE name that says what it holds (`_LOADER_TOKEN`, not `ABCD_EFGH`) or code such as `os.environ.get(`; bearer headers, URLs with passwords, private keys and GitHub/AWS key formats are never excused), missing evidence, unparseable review output, or summary-write failure cannot PASS.

For implementation, verify the required tests ran, not only that output contains a pass message. Check regressions and edge cases; for behavior defects, capture fail-before on the correct base and pass-after. Review tasks confirm the reviewed source version and reproduce findings. Diagnosis separates evidence from hypotheses. Benchmarks use fixed inputs and environment with repeated measurements. Passing regressions never excuse an open finding or an unrun required suite.

Set `PYTHONUTF8=1` for Windows tools. Never use `git add -A`; stage explicit scoped files. Free reviewers are advisory only and see an empty isolated folder and diff text. Re-scan secrets before each free-pool request.

## Recovery without re-authoring (v4.1)

A kept patch is applied to the current base; when that moved, the runner merges it three-way and stops only on a real conflict (v4.13.0). `--base <commit>` still works: the PR then targets the default branch.

`BASELINE_FAILED` (v4.8.0): before any author starts, the acceptance command runs once on the unchanged base. It fails, changes worktree files (the slot is reset) or runs no tests: the run stops with `accept_log` pointing to `accept_baseline.log`. A Windows lock or permission error is still retried once and otherwise ends as ENVIRONMENT_ERROR. Fix the command or do the task directly; 16 of 37 acceptance failures in 2026-10/11 were doomed before the author started.

`NEEDS_SCOPE_DECISION`: an author changed a data, configuration or rule file outside `--allowed`/`--may-touch`, or any unlisted file in an unreviewed run (other source, test and doc files are admitted and reviewed, v4.12.0). The slot is reset, the patch is kept (`out_of_scope[].patch` in summary.json). Every kept patch (`partial_author_*`, `partial_fix_*`, `recover_patch`) is the full change from the run's base, so any of them can be passed to `--seed-patch` as-is. The coordinator decides without asking the Owner: when the extra files are tests, interfaces, docs or ledgers the change genuinely needs and repository rules expect them, rerun with a new task id, `--may-touch <path>` and `--seed-patch <patch>`; when they are unrelated or sensitive, drop them (edit the patch or rerun the author with a sharper prompt) and say so in the report. Never widen scope into `free_pool_deny`, secrets, CI, deploy or credential paths this way.

`ENVIRONMENT_ERROR` "acceptance command misconfigured": the command ran no tests (pytest "no tests ran", unittest "Ran 0 tests"), got bad arguments or file paths, or hit `[WinError 3]` on a `_tmp` path that does not exist. No retry and no author fix: correct `--accept` (check that the change did not remove the tests), then rerun with `--seed-patch <recover_patch>`.

`ENVIRONMENT_ERROR` from the acceptance command otherwise: the runner already retried once in a fresh temp folder. Fix the machine problem (locks, permissions, disk), then rerun with a new task id and `--seed-patch <recover_patch>`; the change is not re-authored. A seeded patch is untrusted: it gets the same scope, link, secret and review checks as any author output.

Deleting a file that exists on the base is a normal in-scope change (before v4.7.1 it was refused as "not a regular file", which killed a seeded run). A deleted path must still be inside `--allowed`/`--may-touch`, and links on its parent folders are still refused.

`FAIL` after a commit also leaves `recover_patch`. Use it only when the failure was not in the change itself.

## Owner-accepted risks (2026-11-04)

The Owner explicitly accepted review3 findings 8, 24, 25, and 26 on 2026-11-04. They remain accepted risks unless the Owner revisits them.

## Owner-accepted risk (2026-11-05)

Content scanning cannot recognize unpublished data that has no secret pattern. The coordinator must not include unpublished data in `--allowed` on the low lane, or set `no_free_pools` for that repository in `repos.json`.

## Test cadence 

Full project suite once per PR on the final version after the last code change. Review-round fixes run only affected test files and obvious dependents plus cheap verify steps. Additive-only changes run the new tests and a small sample. Kill an obsolete full-suite run as soon as code changes again.
