"""Run one Codex job inside a repo folder, record its token use, exit when done.

  python job.py run --cwd <folder> --prompt <file> [--name id] [--sandbox read-only|workspace-write]
                    [--model slug] [--effort medium] [--full-access] [--idle 900] [--max-minutes 45]
  python job.py report [--days 7]

For routine work that must see the real repo (daily runs), unlike dispatch.py ask (text copy only)
and run (author, review, PR). Start it with Bash run_in_background: the harness notifies the caller
when it exits, so nobody polls. Source: 2026-11-22 (token cost visible, notified on completion).
Output: ~/worktrees/_tmp/jobs/<name>/{events.jsonl,result.md,usage.json}; ledger jobs.jsonl.
Never starts agy itself (use dispatch.py ask --pool agy for that).
"""
import argparse, json, os, re, shutil, subprocess, sys, threading, time
from datetime import datetime, timedelta
from pathlib import Path

JOBS = Path(os.environ.get("DISPATCH_TMP_ROOT", str(Path.home() / "worktrees" / "_tmp"))) / "jobs"
# Source: measurement 2026-11-22: xhigh took 51s vs 19s at medium for the same 3-command task,
# and the sandbox user has no TLS credentials (curl/git/python HTTPS fail, node fetch works). Telling Codex up
# front stops it burning turns on probing and on 900 KB command dumps.
ENV_NOTE = """[Environment notes from the dispatcher, not part of the task]
- Sandboxed Windows user: curl, git fetch/push, PowerShell web calls and Python HTTPS FAIL (Schannel / no cert store). Do not probe them. For web pages or APIs use Node: node -e "fetch(url).then(r=>r.text()).then(console.log)".
- Never list or recurse a folder without limiting output (Select-Object -First 50, rg -m, head). Keep any single command output under about 200 lines.
- Do not try to delete temp folders you cannot remove; just report them.
- If something is blocked, say what is blocked in one line and continue with the rest. Decide small questions yourself and note the choice; stop only at the hard gates named in the task.

"""
LEDGER = JOBS / "jobs.jsonl"

# Codex ends its turn early: with a status message and no edit (15 runs, 2026-12-19/20) or with half the task done and "not finished yet"
# (14 of ~120 author stages; 1 of them passed). Replays on 2026-12-31 did it at medium and at high effort (one nudge finished the medium one: 91 tests passed), and a "finish everything" line in the
# prompt did not stop it. So the runner continues the same session while the worker itself says it is not done. Used by dispatch.py too.
MAX_NUDGES = 6
STALLED_NUDGES = 2  # this many nudges in a row without a file change = it is stuck, stop
END_RULE = "\n\nEnd your final message with one line: DONE, or UNFINISHED: <what is missing and why>. Nobody reads progress reports: do not end your turn while listed work is left."
NUDGE_IDLE = ("You stopped after a status message and changed no file. Do not report progress or ask: make the edits the task asks for now, starting with the first listed item. "
              "Stop only when every requirement is done and checked." + END_RULE)
NUDGE_UNFINISHED = "You ended your turn before the task was finished. Continue now with every requirement that is still missing, then its tests." + END_RULE
SAYS_UNFINISHED = re.compile(r"(?i)\bUNFINISHED\b|\u5c1a\u672a\u5b8c\u6210|\u672a\u5b8c\u6210|\bnot (?:yet )?(?:complete|completed|finished|done)\b")


def says_unfinished(message):
    """True when the worker's last message says work is left. Its DONE/UNFINISHED line decides; without one, the wording does."""
    for line in reversed((message or "").strip().splitlines()):
        word = re.match(r"(?i)\W*(DONE|UNFINISHED)\b\W*(none\b)?", line)
        if word:
            return word.group(1).upper() == "UNFINISHED" and not word.group(2)
    return bool(SAYS_UNFINISHED.search(message or ""))


def tree_state(cwd):
    """Fingerprint of the working tree (tracked changes + untracked files); None when cwd is not a git repo."""
    def git(*args):
        return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    try:
        status, diff, new = git("status", "--porcelain=v1", "--untracked-files=all"), git("diff", "--no-ext-diff", "HEAD"), git("ls-files", "-o", "--exclude-standard", "-z")
    except (OSError, subprocess.TimeoutExpired):
        return None
    if status.returncode:
        return None
    files = []
    for name in filter(None, new.stdout.split("\0")):
        try:
            info = (Path(cwd) / name).stat(); files.append((name, info.st_size, info.st_mtime_ns))
        except OSError:
            files.append((name, None, None))
    return status.stdout, diff.stdout, tuple(files)


def resume_config(folder):
    """A resumed session does not inherit --add-dir: give it the sandbox and the writable temp folder again."""
    return ["-c", 'sandbox_mode="workspace-write"', "-c", "sandbox_workspace_write.writable_roots=['%s']" % Path(folder).as_posix()]


def sandbox_env(env, folder):
    """Temp folder a sandboxed Codex can really use. Its sandbox user may not write the normal temp folder, so pytest died in fixture setup, and
    Python 3.13 makes mode-0o700 folders owner-only, so what it did create nobody else could delete. Source: sandbox probes 2026-12-31.
    `folder` must be writable in the sandbox (--add-dir)."""
    temp = Path(folder) / "tmp"; shim = Path(folder) / "pyshim"
    temp.mkdir(parents=True, exist_ok=True); shim.mkdir(parents=True, exist_ok=True)
    (shim / "sitecustomize.py").write_text("import os\n_mkdir = os.mkdir\ndef mkdir(path, mode=0o777, *a, **k):\n    return _mkdir(path, 0o777 if mode == 0o700 else mode, *a, **k)\nos.mkdir = mkdir\n", encoding="utf-8")
    old = env.get("PYTHONPATH")
    return {**env, "TEMP": str(temp), "TMP": str(temp), "PYTHONPATH": str(shim) + (os.pathsep + old if old else ""), "PYTHONDONTWRITEBYTECODE": "1"}


def run(a):
    name = a.name or datetime.now().strftime("%Y%m%d-%H%M%S")
    out = JOBS / name
    out.mkdir(parents=True, exist_ok=True)
    cmd = [shutil.which("codex") or "codex", "exec", "--json", "-s", a.sandbox, "-C", a.cwd,
           "--skip-git-repo-check", "--add-dir", str(JOBS)]
    if a.model:
        cmd += ["-m", a.model]
    cmd += ["-c", f"model_reasoning_effort={a.effort}"]
    if a.full_access:  # no sandbox: Codex acts as your own user. Off by default; the ledger records it.
        cmd = [c for c in cmd if c not in ("-s", a.sandbox)] + ["--dangerously-bypass-approvals-and-sandbox"]
    cmd.append("-")
    start = time.time()
    last = [start]
    usage = {"input": 0, "cached": 0, "output": 0, "reasoning": 0, "turns": 0}
    final = []
    status = "DONE"
    thread = [None]
    writes = a.full_access or a.sandbox == "workspace-write"
    env = {**os.environ, "PYTHONUTF8": "1"}
    if writes and not a.full_access:
        env = sandbox_env(env, out)
    log = open(out / "events.jsonl", "w", encoding="utf-8")

    def launch(command, text):
        """One codex process; its events go to the same log and usage totals. Returns the exit code."""
        nonlocal status
        p = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             env=env, text=True, encoding="utf-8", errors="replace")
        p.stdin.write(text); p.stdin.close()
        last[0] = time.time()

        def watchdog():
            nonlocal status
            while p.poll() is None:
                time.sleep(5)
                now = time.time()
                if now - last[0] > a.idle or now - start > a.max_minutes * 60:
                    status = "STOPPED_IDLE_OR_CAP"
                    p.kill()
        threading.Thread(target=watchdog, daemon=True).start()
        for line in p.stdout:
            last[0] = time.time()
            log.write(line)
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("type") == "thread.started" and not thread[0]:
                thread[0] = ev.get("thread_id")
            elif ev.get("type") == "turn.completed":
                u = ev.get("usage", {})
                usage["turns"] += 1
                usage["input"] += u.get("input_tokens", 0)
                usage["cached"] += u.get("cached_input_tokens", 0)
                usage["output"] += u.get("output_tokens", 0)
                usage["reasoning"] += u.get("reasoning_output_tokens", 0)
            elif ev.get("type") == "item.completed" and ev.get("item", {}).get("type") == "agent_message":
                final.append(ev["item"].get("text", ""))
        return p.wait()

    before = tree_state(a.cwd) if writes else None
    code = launch(cmd, ENV_NOTE + Path(a.prompt).read_text(encoding="utf-8") + (END_RULE if writes else ""))
    # A write job that leaves the tree untouched is not done: it is recorded as NO_CHANGE. Source: 2026-12-19, three jobs recorded DONE after one status message.
    nudges = stalled = said = 0  # final[said:] = messages of the latest turn
    now = tree_state(a.cwd) if writes else None
    while before is not None and status == "DONE" and code == 0 and thread[0] and nudges < MAX_NUDGES and stalled < STALLED_NUDGES:
        idle = now == before
        if not idle and not says_unfinished("\n".join(final[said:][-1:])):
            break
        nudges += 1
        nudge = cmd[:2] + ["-C", a.cwd, "resume", "--json"] + (["-m", a.model] if a.model else []) + ["-c", f"model_reasoning_effort={a.effort}"]
        nudge += resume_config(JOBS) if not a.full_access else ["--dangerously-bypass-approvals-and-sandbox"]
        nudge += ["--skip-git-repo-check", thread[0], "-"]
        said = len(final)
        code = launch(nudge, NUDGE_IDLE if idle else NUDGE_UNFINISHED)
        was, now = now, tree_state(a.cwd)
        stalled = stalled + 1 if now == was else 0
    log.close()
    shutil.rmtree(out / "tmp", ignore_errors=True); shutil.rmtree(out / "pyshim", ignore_errors=True)
    if before is not None and status == "DONE" and code == 0 and now == before:
        status = "NO_CHANGE"
    if before is not None and status == "DONE" and code == 0 and says_unfinished("\n".join(final[said:][-1:])):
        status = "UNFINISHED"
    if status == "DONE" and code != 0:
        status = f"FAILED_EXIT_{code}"
    if status == "DONE" and not final:
        status = "NO_ANSWER"
    (out / "result.md").write_text("\n\n".join(final[-1:]), encoding="utf-8")
    minutes = round((time.time() - start) / 60, 1)
    rec = {"time": datetime.now().isoformat(timespec="seconds"), "name": name, "cwd": a.cwd,
           "status": status, "minutes": minutes, "effort": a.effort,
           "sandbox": "NONE(full-access)" if a.full_access else a.sandbox, "nudges": nudges, **usage}
    (out / "usage.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    with open(LEDGER, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(f"JOB {status} {name} {minutes}min tokens in={usage['input']} cached={usage['cached']} "
          f"out={usage['output']} result={out / 'result.md'}")
    return 0 if status == "DONE" else 1


def report(a):
    if not LEDGER.exists():
        print("no jobs yet"); return 0
    since = datetime.now() - timedelta(days=a.days)
    tot = {"input": 0, "cached": 0, "output": 0}
    n = 0
    for line in LEDGER.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if datetime.fromisoformat(r["time"]) < since:
            continue
        n += 1
        for k in tot: tot[k] += r[k]
        print(f"{r['time']} {r['status']:<10} {r['name']:<30} {r['minutes']}min in={r['input']} out={r['output']}")
    print(f"total {n} jobs in last {a.days} days: input={tot['input']} cached={tot['cached']} output={tot['output']}")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--cwd", required=True); r.add_argument("--prompt", required=True)
    r.add_argument("--name"); r.add_argument("--model")
    r.add_argument("--sandbox", default="read-only", choices=["read-only", "workspace-write"])
    r.add_argument("--effort", default="medium", choices=["low", "medium", "high", "xhigh"])
    r.add_argument("--full-access", action="store_true", help="no sandbox (dangerous); only when the Owner approved")
    r.add_argument("--idle", type=int, default=900); r.add_argument("--max-minutes", type=int, default=45)
    q = sub.add_parser("report"); q.add_argument("--days", type=int, default=7)
    a = ap.parse_args()
    sys.exit(run(a) if a.cmd == "run" else report(a))


if __name__ == "__main__":
    main()
