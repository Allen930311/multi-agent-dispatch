# agy (Antigravity CLI) as a worker

dispatch.py can run the stock `agy -p` (headless) as an `ask` pool, an author or a reviewer.

## Terms (checked 2026-12-19; re-check before relying on this)

- FAQ (https://antigravity.google/docs/faq/): running the unmodified Antigravity CLI in headless mode (`agy -p`), including calling it as a tool or subagent from another harness, "is permitted under our Terms of Service".
- Additional Terms section 6 (https://antigravity.google/terms): running the unmodified harness through its supported interfaces is permitted. Violations may suspend Antigravity access, with an appeal path, and do not affect the wider Google account.

Not allowed by those pages, so not done here: using agy's OAuth credentials inside other software (this code never reads them; it only starts the `agy` binary), modifying or bypassing its runtime or using it as a raw model proxy, `--dangerously-skip-permissions`, and sharing the login between people. If the wording changes, disable agy again.

## How it runs

- `ask --pool agy`: `--mode plan`, read-only, on an isolated copy; an allow rule opens only that folder.
- `--reviewer agy`: the diff is written to `REVIEW.md` in an empty folder; agy answers with the findings JSON.
- `--author agy`: `--mode accept-edits` inside a link-free worktree; `.git/`, `.env` and `opencode.json` are denied; the shell stays denied, the runner runs the acceptance command.
- An empty response, a denied action or a non-SUCCESS status is a failure.
- Default model `gemini-helium-medium` (`--model agy=<name>` or `DISPATCH_AGY_MODEL`; see `agy models`). The binary is found on PATH or via `DISPATCH_AGY`.
- The input goes to Google, so `no_free_pools`, `free_pool_deny` and the secret scan in `repos.json` apply as for OpenCode. agy has no cooldown ledger in `pools.json`.
- Sign in once in a visible `agy` window; on "Authentication required" the run ends as ENVIRONMENT_ERROR.
