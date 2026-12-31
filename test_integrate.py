"""Regression tests for integrate_moved_main (default branch moved during a run). Source: 2026-12-05 repair plan; 21 of 155 runs 2026-11/12."""
import argparse, pathlib, subprocess, sys, tempfile
sys.path.insert(0, str(pathlib.Path(__file__).parent))
import pytest
import dispatch

def sh(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True, capture_output=True, text=True).stdout.strip()

@pytest.fixture
def repo():
    with tempfile.TemporaryDirectory() as t:
        t = pathlib.Path(t)
        subprocess.run(["git", "init", "--bare", "-b", "main", str(t / "o.git")], check=True, capture_output=True)
        sh(t, "clone", str(t / "o.git"), "w")
        w = t / "w"
        (w / "a.txt").write_text("a\n"); (w / "b.txt").write_text("b\n")
        sh(w, "add", "."); sh(w, "commit", "-m", "base"); sh(w, "push", "-u", "origin", "HEAD:main")
        base = sh(w, "rev-parse", "HEAD")
        sh(w, "switch", "-c", "dispatch/x")
        yield t, w, base

def move_main(t, name, text):
    sh(t, "clone", str(t / "o.git"), "m_" + name)
    m = t / ("m_" + name)
    (m / name).write_text(text); sh(m, "add", "."); sh(m, "commit", "-m", "up"); sh(m, "push", "origin", "HEAD:main")

def args(w, t, accept="exit 0"):
    return argparse.Namespace(wt=w, accept=accept, accept_tmp=t / "tmp" / "acc", reviewer="none", task_id="x")

def go(repo_, a, summary, base):
    t, w, _ = repo_
    out = t / "out"; out.mkdir(exist_ok=True)
    dispatch.integrate_moved_main(a, out, "dispatch/x", "origin/main", base, base, "p", summary, dispatch.CLAUDE_MODELS)

def test_unmoved_is_noop(repo):
    t, w, base = repo
    s = {"stages": [], "not_verified": []}
    go(repo, args(w, t), s, base)
    assert "main_moved" not in s

def test_moved_disjoint_runs_accept_only(repo):
    t, w, base = repo
    (w / "a.txt").write_text("a2\n"); sh(w, "commit", "-am", "mine")
    move_main(t, "c.txt", "c\n")
    s = {"stages": [], "not_verified": []}
    go(repo, args(w, t), s, base)
    assert s["main_moved"]["result"] == "INTEGRATED_ACCEPT_ONLY"
    assert sh(w, "rev-parse", "--abbrev-ref", "HEAD") == "dispatch/x"
    assert any(x["stage"] == "accept_integrated" and x["result"] == "OK" for x in s["stages"])
    # the branch that gets pushed IS the tested commit, and it contains the upstream change (Codex review 2026-12-05, finding 1)
    assert sh(w, "rev-parse", "HEAD") == s["main_moved"]["tested_commit"]
    assert (w / "c.txt").exists()

def test_conflict_fails_with_reason(repo):
    t, w, base = repo
    (w / "a.txt").write_text("mine\n"); sh(w, "commit", "-am", "mine")
    move_main(t, "a.txt", "theirs\n")
    with pytest.raises(dispatch.DispatchError, match="conflicts"):
        go(repo, args(w, t), {"stages": [], "not_verified": []}, base)
    assert sh(w, "rev-parse", "--abbrev-ref", "HEAD") == "dispatch/x"

def test_accept_failure_on_merged_tree(repo):
    t, w, base = repo
    (w / "a.txt").write_text("a2\n"); sh(w, "commit", "-am", "mine")
    move_main(t, "c.txt", "c\n")
    s = {"stages": [], "not_verified": []}
    with pytest.raises(dispatch.DispatchError, match="acceptance fails after integrating"):
        go(repo, args(w, t, accept="exit 3"), s, base)
    assert s["main_moved"]["result"] == "ACCEPT_FAILED"
    assert sh(w, "rev-parse", "--abbrev-ref", "HEAD") == "dispatch/x"

def test_rule_file_change_requires_rereview_path(repo, monkeypatch):
    t, w, base = repo
    (w / "a.txt").write_text("a2\n"); sh(w, "commit", "-am", "mine")
    move_main(t, "AGENTS.md", "rules\n")
    called = {}
    def fake(wt, b, sha, prompt, outdir, stage, effort="medium", **k):
        called["yes"] = (b, stage); called["upstream"] = k["upstream"]; return called.get("findings", []), 1, "m"
    monkeypatch.setattr(dispatch, "codex_review", fake)
    a = args(w, t); a.reviewer = "codex"
    s = {"stages": [], "not_verified": []}
    go(repo, a, s, base)
    assert called and s["main_moved"]["result"] == "INTEGRATED_REREVIEWED"
    assert "+rules" in called["upstream"]

def test_review_after_move_asks_only_about_the_combination(repo):
    t, w, base = repo
    (w / "a.txt").write_text("a2\n"); sh(w, "commit", "-am", "mine")
    text, _ = dispatch.review_request(w, base, sh(w, "rev-parse", "HEAD"), "task", upstream="+new rule")
    assert dispatch.REVIEW_INTEGRATED in text and dispatch.REVIEW_FULL not in text and text.rstrip().endswith("+new rule")

@pytest.mark.parametrize("severity,blocked", [("medium", False), ("high", True)])
def test_only_high_findings_after_a_move_block(repo, monkeypatch, severity, blocked):
    t, w, base = repo
    (w / "a.txt").write_text("a2\n"); sh(w, "commit", "-am", "mine")
    move_main(t, "AGENTS.md", "rules\n")
    f = {"file": "a.txt", "line": 1, "severity": severity, "scenario": "x"}
    monkeypatch.setattr(dispatch, "codex_review", lambda *x, **k: ([f], 1, "m"))
    a = args(w, t); a.reviewer = "codex"; s = {"stages": [], "not_verified": []}
    if blocked:
        with pytest.raises(dispatch.DispatchError):
            go(repo, a, s, base)
    else:
        go(repo, a, s, base)
        assert s["open_findings"] == [f]

# ---- create_pr ----
REAL_RUN = dispatch.run
class FakeRun:
    def __init__(self, rc=0, out="", err=""): self.returncode, self.stdout, self.stderr = rc, out, err

def test_create_pr_retries_transient_then_succeeds(repo, monkeypatch):
    t, w, base = repo
    sh(w, "push", "origin", "dispatch/x")
    calls = []
    def fake_run(cmd, **k):
        if cmd[0] != "gh": return REAL_RUN(cmd, **k)
        if "list" in cmd: return FakeRun(0, "[]")
        calls.append(1)
        return FakeRun(1, "", "GraphQL: Head sha can't be blank") if len(calls) < 3 else FakeRun(0, "https://x/pull/1\n")
    monkeypatch.setattr(dispatch, "run", fake_run)
    waits = []
    url = dispatch.create_pr(["gh"], w, "t", "b", "dispatch/x", "origin/main", sleep=waits.append)
    assert url == "https://x/pull/1" and len(calls) == 3 and waits == [5, 15]

def test_create_pr_permanent_error_not_retried(repo, monkeypatch):
    t, w, base = repo
    sh(w, "push", "origin", "dispatch/x")
    n = []
    def fake_run(cmd, **k):
        if cmd[0] != "gh": return REAL_RUN(cmd, **k)
        if "list" in cmd: return FakeRun(0, "[]")
        n.append(1); return FakeRun(1, "", "HTTP 403: Resource not accessible")
    monkeypatch.setattr(dispatch, "run", fake_run)
    with pytest.raises(dispatch.DispatchError, match="permanent"):
        dispatch.create_pr(["gh"], w, "t", "b", "dispatch/x", "origin/main", sleep=lambda s: None)
    assert len(n) == 1

def test_create_pr_reuses_existing_pr(repo, monkeypatch):
    t, w, base = repo
    sh(w, "push", "origin", "dispatch/x")
    def fake_run(cmd, **k):
        if cmd[0] != "gh": return REAL_RUN(cmd, **k)
        assert "create" not in cmd
        return FakeRun(0, '[{"url": "https://x/pull/9"}]')
    monkeypatch.setattr(dispatch, "run", fake_run)
    assert dispatch.create_pr(["gh"], w, "t", "b", "dispatch/x", "origin/main", sleep=lambda s: None) == "https://x/pull/9"

def test_create_pr_waits_for_remote_branch(repo, monkeypatch):
    t, w, base = repo  # branch never pushed: no create call is made, clear error after the attempts
    monkeypatch.setattr(dispatch, "run", lambda cmd, **k: (_ for _ in ()).throw(AssertionError("gh must not run")) if cmd[0] == "gh" else REAL_RUN(cmd, **k))
    with pytest.raises(dispatch.DispatchError, match="remote branch"):
        dispatch.create_pr(["gh"], w, "t", "b", "dispatch/x", "origin/main", sleep=lambda s: None)

def test_baseline_tail_and_accept_timeout_flag():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        f = pathlib.Path(d) / "l.log"; f.write_text("\n".join("line%d" % i for i in range(30)))
        assert dispatch.baseline_tail(f, 3) == "line27\nline28\nline29"
    assert dispatch.baseline_tail("nope") == ""
    out = subprocess.run([sys.executable, str(pathlib.Path(dispatch.__file__)), "run", "--help"], capture_output=True, text=True).stdout
    assert "--accept-timeout" in out

def test_runs_report_splits_ask_and_run():
    import runs_report
    rows = [{"time": "2026-12-01", "mode": "ask", "state": "PASS", "seconds": 20, "tokens": 1},
            {"time": "2026-12-01", "mode": "run", "state": "PASS", "seconds": 100, "tokens": 5},
            {"time": "2026-12-01", "mode": "run", "state": "FAIL", "seconds": 300, "tokens": 0, "seeded_from": "t1"}]
    r = runs_report.report(rows)
    assert r["ask"]["n"] == 1 and r["run"]["n"] == 2 and r["run"]["pass"] == 1 and r["retries_linked"] == 1 and r["run"]["hours_not_pass"] == round(300 / 3600, 1)


def test_until_stable_is_bounded(repo, monkeypatch):
    t, w, base = repo
    calls = []
    monkeypatch.setattr(dispatch, "integrate_moved_main", lambda *x: calls.append(1) or ("n%d" % len(calls)))
    s = {"stages": [], "not_verified": []}
    with pytest.raises(dispatch.DispatchError, match="kept moving"):
        dispatch.integrate_until_stable(args(w, t), t / "out", "dispatch/x", "origin/main", base, base, "p", s, dispatch.CLAUDE_MODELS, limit=3)
    assert len(calls) == 3 and s["main_moved"]["result"] == "KEPT_MOVING"

def test_until_stable_returns_new_base_after_one_move(repo, monkeypatch):
    t, w, base = repo
    seq = iter(["newsha", None])
    monkeypatch.setattr(dispatch, "integrate_moved_main", lambda *x: next(seq))
    assert dispatch.integrate_until_stable(args(w, t), t / "out", "dispatch/x", "origin/main", base, base, "p", {}, dispatch.CLAUDE_MODELS) == ("newsha", "newsha")
