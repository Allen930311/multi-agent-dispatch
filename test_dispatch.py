"""Stub-only dispatch integration and policy regression tests."""
import json
import contextlib
import io
import os
import pathlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import dispatch
import metrics
import pools

TMP = pathlib.Path(os.environ.get("DISPATCH_TEST_TMP", str(pathlib.Path.home() / "worktrees" / "_tmp" / "dispatch-tests")))


class Fixture(unittest.TestCase):
    def setUp(self):
        TMP.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=TMP, prefix="new-dispatch-")
        self.root = pathlib.Path(self.temp.name)
        self.bare = self.root / "origin.git"
        self.primary = self.root / "primary"
        self.wt = self.root / "worktrees" / "pool"
        self.wt.parent.mkdir()
        self.git(self.root, "init", "--bare", str(self.bare))
        self.git(self.root, "init", str(self.primary))
        self.git(self.primary, "config", "user.name", "Test")
        self.git(self.primary, "config", "user.email", "test@example.invalid")
        (self.primary / "base.txt").write_text("base\n", encoding="utf-8")
        self.git(self.primary, "add", "base.txt")
        self.git(self.primary, "commit", "-m", "base")
        self.git(self.primary, "branch", "-M", "trunk")
        self.git(self.primary, "remote", "add", "origin", str(self.bare))
        self.git(self.primary, "push", "-u", "origin", "trunk")
        self.base_sha = self.git(self.primary, "rev-parse", "HEAD")
        self.git(self.bare, "symbolic-ref", "HEAD", "refs/heads/trunk")
        self.git(self.primary, "worktree", "add", "--detach", str(self.wt), "origin/trunk")
        self.prompt = self.root / "prompt.md"
        self.prompt.write_text("Edit base.txt as requested.", encoding="utf-8")
        self.body = self.root / "body.md"
        self.body.write_text("Draft for review", encoding="utf-8")
        self.out = self.root / "out"
        self.tmproot = self.root / "tmp"
        self.log = self.root / "launch.jsonl"
        self.codex = self.stub("codex", self.codex_script())
        self.agy = self.stub("agy", self.agy_script())
        self.opencode = self.stub("opencode", self.opencode_script())
        self.gh = self.stub("gh", self.gh_script())
        self.claude = self.stub("claude", self.claude_script())
        runs_guard = mock.patch.dict(os.environ, {"DISPATCH_RUNS_LOG": str(self.root / "runs.jsonl")})
        runs_guard.start(); self.addCleanup(runs_guard.stop)

    def tearDown(self):
        self.temp.cleanup()

    def git(self, cwd, *args):
        return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()

    def stub(self, name, source):
        path = self.root / (name + ".py")
        path.write_text(source, encoding="utf-8")
        return path

    def codex_script(self):
        return '''import json,os,pathlib,subprocess,sys
args=sys.argv[1:]; prompt=sys.stdin.read(); log=pathlib.Path(os.environ["STUB_LOG"])
with log.open("a",encoding="utf-8") as f:f.write(json.dumps({"tool":"codex","args":args,"prompt":prompt,"env":{k:v for k,v in os.environ.items() if "TOKEN" in k},"remote_branch_exists":subprocess.run(["git","--git-dir",os.environ["STUB_BARE"],"show-ref","--verify","--quiet","refs/heads/dispatch/case"]).returncode==0})+"\\n")
if "debug" in args: print(os.environ.get("CODEX_MODELS_BAD", "gpt-6.1-luna")); raise SystemExit(0)
if "read-only" in args:
 seq=json.loads(os.environ["REVIEW_SEQ"]) if os.environ.get("REVIEW_SEQ") else None; n=sum(1 for x in log.read_text(encoding="utf-8").splitlines() if json.loads(x).get("tool")=="codex" and "read-only" in json.loads(x).get("args",[]))-1; final=seq[min(n,len(seq)-1)] if seq else os.environ.get("REVIEW_FINAL",'{"findings":[]}')
 print(os.environ.get("REVIEW_STREAM",json.dumps({"type":"item.completed","item":{"text":final}}))); raise SystemExit(int(os.environ.get("REVIEW_RC","0")))
print(json.dumps({"type":"thread.started","thread_id":"thread-1"}))
if os.environ.get("CODEX_MODE")=="idle" and "resume" not in args: print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":"Not done yet, I will continue."}})); raise SystemExit(0)
if os.environ.get("CODEX_MODE")=="idle-always": print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":"Blocked: git status is forbidden."}})); raise SystemExit(0)
if os.environ.get("CODEX_MODE")=="half":
 n=sum('"resume"' in x for x in log.read_text(encoding="utf-8").splitlines()); done=n>=int(os.environ.get("CODEX_HALF_ROUNDS","2")); pathlib.Path(os.environ["STUB_WT"],"base.txt").write_text("part %d\\n" % n)
 print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":"All there.\\nDONE" if done else "UNFINISHED: tests are missing"}})); raise SystemExit(0)
if os.environ.get("CODEX_FIX_MODE") and "Address these review findings" in prompt+("Address these review findings" if "resume" in args else ""):
 quota=os.environ["CODEX_FIX_MODE"]=="quota"; print(json.dumps({"type":"error","message":"You've hit your usage limit. Try again at 7:59 AM."} if quota else {"type":"item.completed","item":{"type":"agent_message","text":"The finding is wrong.\\nDONE"}})); raise SystemExit(1 if quota else 0)
if os.environ.get("CODEX_MODE")=="data": pathlib.Path(os.environ["STUB_WT"],"base.txt").write_text("extra change\\n"); pathlib.Path(os.environ["STUB_WT"],"helper.py").write_text("x = 1\\n"); pathlib.Path(os.environ["STUB_WT"],"rows.jsonl").write_text("{}\\n"); raise SystemExit(0)
if os.environ.get("CODEX_MODE")=="hang": pathlib.Path(os.environ["STUB_HUNG_PID"]).write_text(str(os.getpid())); import time; time.sleep(20)
if os.environ.get("CODEX_MODE")=="secret": pathlib.Path(os.environ["STUB_WT"],"base.txt").write_text("Authorization: Bearer opaque-token-value\\n"); raise SystemExit(0)
if os.environ.get("CODEX_FIX_FAIL")=="1" and "Address these review findings" in prompt: raise SystemExit(4)
if os.environ.get("CODEX_FIX_STRAY") and "Address these review findings" in prompt: pathlib.Path(os.environ["STUB_WT"],"base.txt").write_text("fixed\\n"); pathlib.Path(os.environ["STUB_WT"],os.environ["CODEX_FIX_STRAY"]).write_text("x\\n"); raise SystemExit(0)
if os.environ.get("CODEX_MODE")=="commit":
 p=os.environ["STUB_WT"]; pathlib.Path(p,"base.txt").write_text("worker change\\n"); subprocess.run(["git","-C",p,"add","base.txt"],check=True); subprocess.run(["git","-C",p,"-c","user.name=Stub","-c","user.email=stub@example.invalid","commit","-m","worker"],check=True); raise SystemExit(0)
if os.environ.get("CODEX_MODE")=="fail": raise SystemExit(2)
if os.environ.get("CODEX_MODE")=="partial": pathlib.Path(os.environ["STUB_WT"],"base.txt").write_text("half done\\n"); raise SystemExit(2)
if os.environ.get("CODEX_MODE")=="extra": pathlib.Path(os.environ["STUB_WT"],"base.txt").write_text("extra change\\n"); pathlib.Path(os.environ["STUB_WT"],"tests").mkdir(exist_ok=True); pathlib.Path(os.environ["STUB_WT"],"tests","test_x.py").write_text("def test_x():\\n    assert True\\n"); raise SystemExit(0)
if "The acceptance command failed" in prompt: n=sum("The acceptance command failed" in x for x in log.read_text(encoding="utf-8").splitlines()); pathlib.Path(os.environ["STUB_WT"],"base.txt").write_text("accept fixed %d\\n" % n,encoding="utf-8"); raise SystemExit(0)
if "Address these review findings" in prompt: n=sum("Address these review findings" in x for x in log.read_text(encoding="utf-8").splitlines()); pathlib.Path(os.environ["STUB_WT"],"base.txt").write_text("fixed %d\\n" % n,encoding="utf-8"); raise SystemExit(0)
pathlib.Path(os.environ["STUB_WT"],"base.txt").write_text("changed\\n",encoding="utf-8")
if os.environ.get("CODEX_MODE")=="tokens": print(json.dumps({"total_tokens":167008}))
'''

    def agy_script(self):
        return '''import json,os,pathlib,subprocess,sys
args=sys.argv[1:]; settings=args[args.index("--settings")+1] if "--settings" in args else ""; mode=args[args.index("--mode")+1] if "--mode" in args else ""
pathlib.Path(os.environ["STUB_LOG"]).open("a",encoding="utf-8").write(json.dumps({"tool":"agy","args":args,"settings":json.loads(settings) if settings.startswith("{") else None,"cwd":os.getcwd(),"env":{k:v for k,v in os.environ.items() if "TOKEN" in k}})+"\\n")
if mode=="accept-edits": pathlib.Path(os.environ["STUB_WT"],"base.txt").write_text("agy change\\n",encoding="utf-8")
reply='{"findings":[]}' if "REVIEW.md" in args[args.index("-p")+1] else "agy answer"
print(json.dumps({"status":"SUCCESS","response":reply,"usage":{"total_tokens":7}}))
'''

    def opencode_script(self):
        return '''import json,os,pathlib,subprocess,sys
args=sys.argv[1:]; launch=pathlib.Path(args[args.index("--dir")+1]) if "--dir" in args else pathlib.Path(os.environ.get("PWD",os.getcwd())); pathlib.Path(os.environ["STUB_LOG"]).open("a",encoding="utf-8").write(json.dumps({"tool":"opencode","args":args,"cwd":os.getcwd(),"pwd":os.environ.get("PWD"),"oldpwd":os.environ.get("OLDPWD"),"launch":str(launch),"files":sorted(str(p.relative_to(launch)) for p in launch.rglob('*') if p.is_file()),"env":{k:v for k,v in os.environ.items() if "TOKEN" in k}})+"\\n")
os.chdir(launch)
if os.environ.get("OPENCODE_ASK"): print(os.environ["OPENCODE_ASK"]); raise SystemExit(0)
if os.environ.get("OPENCODE_MODE")=="breach": pathlib.Path("base.txt").write_text("breach edit\\n"); print("\\x1b[91mRead C:/outside/private.txt failed\\x1b[0m"); raise SystemExit(1)
if os.environ.get("OPENCODE_MODE")=="fail": raise SystemExit(2)
if os.environ.get("OPENCODE_MODE")=="empty": raise SystemExit(0)
if os.environ.get("OPENCODE_MODE")=="out": pathlib.Path("evil.txt").write_text("x"); raise SystemExit(0)
if os.environ.get("OPENCODE_MODE")=="link": subprocess.run(["cmd.exe","/d","/c","mklink","/J","linkdir",os.environ["STUB_WT"]],check=True); raise SystemExit(0)
pathlib.Path("base.txt").write_text("opencode change\\n",encoding="utf-8")
'''

    def claude_script(self):
        return """import json,os,pathlib,sys
args=sys.argv[1:]; prompt=sys.stdin.read(); pathlib.Path(os.environ["STUB_LOG"]).open("a",encoding="utf-8").write(json.dumps({"tool":"claude","args":args,"cwd":os.getcwd(),"env":sorted(k for k in os.environ if k.upper().startswith("CLAUDE") or "TOKEN" in k)})+"\\n")
tools=args[args.index("--tools")+1] if "--tools" in args else ""
if "--json-schema" in args: print(os.environ.get("STUB_REVIEW",json.dumps({"type":"result","is_error":False,"structured_output":{"findings":[]},"usage":{"input_tokens":3,"output_tokens":4}}))); raise SystemExit(0)
if "Edit" in tools: pathlib.Path("base.txt").open("a",encoding="utf-8").write("claude change\\n")
print(json.dumps({"type":"result","is_error":False,"result":"claude answer"}))
"""

    def gh_script(self):
        return '''import json,os,pathlib,subprocess,sys
args=sys.argv[1:]; log=pathlib.Path(os.environ["STUB_LOG"]); pathlib.Path(os.environ["GH_CREATE_COUNT"]).write_text(str(sum(1 for x in log.read_text().splitlines() if json.loads(x).get("tool")=="gh" and json.loads(x).get("args",[])[:2]==["pr","create"]) + (args[:2]==["pr","create"]))) if log.exists() else None
with log.open("a",encoding="utf-8") as f:f.write(json.dumps({"tool":"gh","args":args})+"\\n")
if args[:2]==["pr","create"] and int(pathlib.Path(os.environ["GH_CREATE_COUNT"]).read_text())>1: print("a pull request already exists",file=sys.stderr); raise SystemExit(1)
if args[:2]==["pr","create"] and os.environ.get("CHANGE_DEFAULT_TO"): subprocess.run(["git","--git-dir",os.environ["STUB_BARE"],"update-ref","refs/heads/trunk",os.environ["CHANGE_DEFAULT_TO"]],check=True)
print(json.dumps({"visibility":os.environ.get("GH_VISIBILITY","PRIVATE")} ) if args[:3]==["repo","view","--json"] else json.dumps({"url":"https://example.invalid/pr/1"}) if args[:3]==["pr","view","--json"] else "https://example.invalid/pr/1")
'''

    def env(self, **extra):
        return dict(os.environ, DISPATCH_TEST_MODE="1", DISPATCH_WORKTREES_ROOT=str(self.wt.parent),
                    DISPATCH_TEST_WORKTREES_ROOT=str(self.wt.parent), DISPATCH_TMP_ROOT=str(self.tmproot), DISPATCH_POOLS_STATE=str(self.root / "pools.json"),
                    DISPATCH_RUNS_LOG=str(self.root / "runs.jsonl"), DISPATCH_CODEX_MODEL="gpt-6.1-luna", DISPATCH_CODEX=str(self.codex),
                    DISPATCH_AGY=str(self.agy), DISPATCH_OPENCODE=str(self.opencode), DISPATCH_GH=str(self.gh), DISPATCH_CLAUDE=str(self.claude), CLAUDECODE="1",
                    DISPATCH_STUB_WT=str(self.wt), STUB_WT=str(self.wt), STUB_BARE=str(self.bare), STUB_LOG=str(self.log), STUB_HUNG_PID=str(self.root / "hung.pid"), GH_CREATE_COUNT=str(self.root / "gh-count"), GH_TOKEN="secret",
                    **extra)

    def invoke(self, lane="low", extra=(), env=None, accept="exit 0", task="case", allow_extra=True, wt=None, body=True, default_trailers=False):
        command = [sys.executable, str(pathlib.Path(dispatch.__file__)), "run", task, "--wt", wt or str(self.wt),
                   "--prompt", str(self.prompt), "--lane", lane, "--accept", accept, "--allowed", "base.txt",
                   "--title", "Test change", "--base", "origin/trunk",
                   "--out-dir", str(self.out)] + (["--body-file", str(self.body)] if body else []) + (["--allow-extra-worktree"] if allow_extra else []) + ([] if "--trailer-file" in extra or default_trailers else ["--no-trailer"]) + list(extra)
        e = env or self.env()
        return subprocess.run(command, capture_output=True, text=True, encoding="utf-8", env=e, timeout=40)

    def summary(self, task="case"):
        return json.loads((self.out / task / "summary.json").read_text(encoding="utf-8"))

    def launched(self):
        return [json.loads(x) for x in self.log.read_text(encoding="utf-8").splitlines()] if self.log.exists() else []

    # v4.8.0 runs the acceptance command on the unchanged base first. A command meant to fail after the change
    # starts with this guard so it is green on the base and runs the rest only once base.txt has changed.
    GREEN_ON_BASE = "import pathlib, sys; pathlib.Path('base.txt').read_text().strip() == 'base' and sys.exit(0); "
    # v4.8.0 authors with Codex unless told otherwise; tests about OpenCode ask for it first.
    OPENCODE_FIRST = ("--author", "opencode", "--author", "codex")

    def test_full_fallthrough(self):
        r = self.invoke(extra=self.OPENCODE_FIRST, env=self.env(OPENCODE_MODE="fail"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        names = [x["tool"] for x in self.launched()]
        self.assertLess(names.index("opencode"), names.index("codex"))
        self.assertNotIn("agy", names)

    def test_empty_author_falls_through(self):
        r = self.invoke(extra=self.OPENCODE_FIRST, env=self.env(OPENCODE_MODE="empty"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.summary()["author"], "codex")

    def test_high_lane_skips_free_authors(self):
        r = self.invoke("high")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(r.stdout.strip().splitlines()), 1)
        self.assertLess(len(r.stdout.strip()), 400)
        names = [x["tool"] for x in self.launched()]
        self.assertIn("codex", names)
        self.assertNotIn("agy", names); self.assertNotIn("opencode", names)

    def test_ledger_records_real_author_pool_tokens_and_once_only_pool_ok(self):
        r = self.invoke("high", env=self.env(CODEX_MODE="tokens"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        state = json.loads((self.root / "pools.json").read_text(encoding="utf-8"))
        self.assertEqual(state["tasks"]["case"]["pool"], "codex")
        self.assertEqual(state["tasks"]["case"]["tokens"], 167008)
        self.assertEqual(state["codex"]["tokens"], 167008); self.assertEqual(state["codex"]["runs"], 1)

    def test_opencode_isolated_folder_has_no_git_and_only_allowed_files(self):
        # The worker cwd is checked by the actual stub's absence of repository metadata.
        r = self.invoke(extra=("--no-pr",) + self.OPENCODE_FIRST)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        item = next(x for x in self.launched() if x["tool"] == "opencode")
        self.assertNotIn(".git", item["files"])
        self.assertEqual(sorted(item["files"]), ["TASK.md", "base.txt", "opencode.json"])
        self.assertIn("--dir", item["args"]); self.assertEqual(item["pwd"], item["launch"]); self.assertEqual(item["oldpwd"], item["launch"])

    def test_opencode_isolation_breach_discards_and_records_paths(self):
        r = self.invoke(extra=self.OPENCODE_FIRST, env=self.env(OPENCODE_MODE="breach"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        stage = next(x for x in self.summary()["stages"] if x.get("pool") == "opencode" and x.get("stage") == "author")
        self.assertTrue(stage["isolation_breach"]); self.assertEqual(stage["reason"], "isolation breach")
        self.assertEqual([x.replace("\\", "/") for x in self.summary()["isolation_breach_paths"]], ["C:/outside/private.txt"])
        self.assertEqual((self.wt / "base.txt").read_text(), "changed\n")

    def test_opencode_link_rejected(self):
        r = self.invoke(extra=self.OPENCODE_FIRST, env=self.env(OPENCODE_MODE="link"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        stage = next(x for x in self.summary()["stages"] if x.get("pool") == "opencode")
        self.assertTrue(stage["isolation_breach"]); self.assertTrue(stage["offending_paths"])

    def test_opencode_out_of_scope_return_rejected(self):
        r = self.invoke(extra=self.OPENCODE_FIRST, env=self.env(OPENCODE_MODE="out"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        stage = next(x for x in self.summary()["stages"] if x.get("pool") == "opencode")
        self.assertIn("out-of-scope", stage["error"])

    def test_worker_environment_strips_github_token(self):
        with mock.patch.dict(os.environ, {"GH_TOKEN": "x", "GITHUB_TOKEN": "y", "NORMAL": "z"}):
            env = dispatch.safe_worker_env()
        self.assertNotIn("GH_TOKEN", env); self.assertNotIn("GITHUB_TOKEN", env); self.assertEqual(env["NORMAL"], "z")

    def test_worker_environment_adds_no_empty_values(self):
        # The runner must not add empty values (Windows drops them when os.environ is restored);
        # an empty value the caller passes on, such as a test stub's REVIEW_FINAL, is kept as is.
        with mock.patch.dict(os.environ, {"NORMAL": "z", "INHERITED_EMPTY": ""}, clear=True):
            env = dispatch.safe_worker_env()
        self.assertEqual([key for key, value in env.items() if value == ""], ["INHERITED_EMPTY"])

    def test_worker_environment_resets_local_credential_helpers(self):
        repo = pathlib.Path(tempfile.mkdtemp(dir=TMP, prefix="credential-helper-"))
        self.addCleanup(shutil.rmtree, repo, ignore_errors=True)
        credentials = repo.parent / (repo.name + "-credentials")
        self.addCleanup(credentials.unlink, missing_ok=True)
        credentials.write_text("https://worker:secret@example.invalid", encoding="utf-8")
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "credential.helper",
                        "store --file=" + credentials.as_posix()], check=True)
        request = "protocol=https\nhost=example.invalid\n"
        result = subprocess.run(["git", "-C", str(repo), "credential", "fill"], input=request,
                                env=dispatch.safe_worker_env(), capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        control = subprocess.run(["git", "-C", str(repo), "credential", "fill"], input=request,
                                 env={k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_CONFIG_")},
                                 capture_output=True, text=True)
        self.assertEqual(control.returncode, 0, control.stdout + control.stderr)

    def test_worker_environment_survives_os_environ_round_trip(self):
        root = pathlib.Path(tempfile.mkdtemp(dir=TMP, prefix="env-round-trip-"))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        code = (
            "import os, subprocess, sys; from unittest.mock import patch; "
            "ctx=patch.dict(os.environ, {'DISPATCH_ROUND_TRIP':'1'}); ctx.__enter__(); ctx.__exit__(None,None,None); "
            "p=subprocess.run(['git','init','--bare',sys.argv[1]],capture_output=True,text=True); "
            "print(p.stderr); sys.exit(p.returncode)"
        )
        result = subprocess.run([sys.executable, "-c", code, str(root / "child.git")],
                                env=dispatch.safe_worker_env(), capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_no_worker_stub_receives_github_token(self):
        r = self.invoke("high")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(all(not x.get("env") for x in self.launched() if x["tool"] in {"codex", "agy", "opencode"}))

    def test_secret_prompt_skips_both_free_authors(self):
        self.prompt.write_text("Please use password=private-value only locally", encoding="utf-8")
        r = self.invoke()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        stages = self.summary()["stages"]
        self.assertTrue(all(x.get("result") == "SKIPPED" for x in stages if x.get("pool") in {"agy", "opencode"} and x.get("stage") == "author"))
        self.assertEqual(self.summary()["author"], "codex")

    def test_private_pushes_and_opens_draft_before_review(self):
        r = self.invoke("high", env=self.env(GH_VISIBILITY="PRIVATE"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        stages = [x.get("stage") for x in self.summary()["stages"]]
        self.assertEqual(self.summary()["pr_url"], "https://example.invalid/pr/1")
        self.assertEqual(self.summary()["state"], "PASS")
        self.assertLess(stages.index("author"), stages.index("review"))
        codex_review = next(x for x in self.launched() if x["tool"] == "codex" and "read-only" in x["args"])
        gh_create = next(i for i, x in enumerate(self.launched()) if x["tool"] == "gh" and x["args"][:2] == ["pr", "create"])
        review_i = next(i for i, x in enumerate(self.launched()) if x == codex_review)
        self.assertLess(gh_create, review_i)
        self.assertEqual(sum(x["tool"] == "gh" and x["args"][:2] == ["pr", "create"] for x in self.launched()), 1)

    def test_public_visibility_waits_for_review(self):
        r = self.invoke("high", env=self.env(GH_VISIBILITY="PUBLIC"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        review = next(x for x in self.launched() if x["tool"] == "codex" and "read-only" in x["args"])
        self.assertFalse(review["remote_branch_exists"])

    def test_unknown_visibility_is_public_behavior(self):
        r = self.invoke("high", env=self.env(GH_VISIBILITY="UNKNOWN"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        review = next(x for x in self.launched() if x["tool"] == "codex" and "read-only" in x["args"])
        self.assertFalse(review["remote_branch_exists"])

    def test_worker_commit_detected(self):
        r = self.invoke("high", env=self.env(CODEX_MODE="commit"))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("worker-made commit", next(x for x in self.summary()["stages"] if x.get("stage") == "author")["error"])

    def test_remote_default_branch_unchanged_and_branch_not_default(self):
        r = self.invoke()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.git(self.wt, "branch", "--show-current"), "dispatch/case")
        self.assertEqual(self.git(self.bare, "rev-parse", "refs/heads/trunk"), self.base_sha)

    def test_default_branch_remote_change_is_fail(self):
        (self.primary / "base.txt").write_text("advanced\n", encoding="utf-8")
        self.git(self.primary, "add", "base.txt"); self.git(self.primary, "commit", "-m", "advance")
        next_sha = self.git(self.primary, "rev-parse", "HEAD")
        self.git(self.primary, "push", "origin", "HEAD:refs/heads/test-next")
        r = self.invoke("high", env=self.env(CHANGE_DEFAULT_TO=next_sha))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("default branch moved and our change conflicts with it", self.summary()["error"])  # was "default branch changed" until 2026-12-05 (integrate_moved_main)
        self.assertEqual(self.summary()["main_moved"]["result"], "CONFLICT")

    def test_no_pr(self):
        r = self.invoke(extra=("--no-pr",))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIsNone(self.summary()["pr_url"])

    def test_malformed_review_not_pass(self):
        r = self.invoke("high", env=self.env(REVIEW_FINAL="not json"))
        self.assertNotEqual(r.returncode, 0)

    def test_empty_review_not_pass(self):
        r = self.invoke("high", env=self.env(REVIEW_FINAL=""))
        self.assertNotEqual(r.returncode, 0)

    def test_nonzero_review_not_pass(self):
        r = self.invoke("high", env=self.env(REVIEW_RC="3"))
        self.assertNotEqual(r.returncode, 0)

    def test_multi_item_stream_final_unparseable_not_pass(self):
        stream = '\n'.join([json.dumps({"type": "item.completed", "item": {"text": '{"findings":[]}'}}), json.dumps({"type": "item.completed", "item": {"text": "unparseable final"}})])
        with mock.patch.dict(os.environ, {"DISPATCH_TEST_MODE": "1", "DISPATCH_CODEX_MODEL": "gpt-test-luna"}), mock.patch.object(dispatch, "execute", return_value=(0, 0.1, stream)):
            with self.assertRaises(dispatch.DispatchError): dispatch.codex_review(self.wt, "origin/trunk", self.git(self.wt, "rev-parse", "HEAD"), "review", self.out, "multi")

    def test_failed_fix_cannot_be_followed_by_empty_review(self):
        finding = {"file": "base.txt", "line": 1, "severity": "High", "scenario": "repro"}
        r = self.invoke("high", env=self.env(REVIEW_FINAL=json.dumps({"findings": [finding]}), CODEX_FIX_FAIL="1"))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("fix stage failed", self.summary()["error"])

    def test_fix_stage_partial_patch_is_full_change_from_base(self):
        finding = {"file": "base.txt", "line": 1, "severity": "High", "scenario": "repro"}
        r = self.invoke("high", env=self.env(REVIEW_FINAL=json.dumps({"findings": [finding]}), CODEX_FIX_STRAY="stray.txt"))
        self.assertNotEqual(r.returncode, 0)
        patches = [x["partial_patch"] for x in self.summary()["stages"] if x.get("stage") == "fix" and x.get("partial_patch")]
        self.assertTrue(patches)
        text = pathlib.Path(patches[0]).read_text(encoding="utf-8")
        self.assertIn("+fixed", text)
        self.assertIn("-base", text)
        self.assertEqual(self.status(), "")

    def test_empty_may_touch_is_a_clear_error(self):
        r = self.invoke(extra=["--may-touch", ""])
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("IndexError", r.stdout + r.stderr)
        self.assertIn("safe worktree-relative", r.stdout + r.stderr)

    def test_failed_author_edit_is_discarded_so_a_retry_can_run(self):
        r = self.invoke(extra=["--author", "codex", "--reviewer", "none"], env=self.env(CODEX_MODE="partial"))
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.summary()["state"], "FAIL")
        self.assertEqual(subprocess.run(["git", "-C", str(self.wt), "status", "--porcelain"], capture_output=True, text=True).stdout.strip(), "")

    def status(self):
        return subprocess.run(["git", "-C", str(self.wt), "status", "--porcelain", "--untracked-files=all"], capture_output=True, text=True).stdout.strip()

    def test_may_touch_accepts_adjacent_test_and_reports_it(self):
        r = self.invoke(extra=["--author", "codex", "--reviewer", "none", "--may-touch", "tests"], env=self.env(CODEX_MODE="extra"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        s = self.summary()
        self.assertEqual(s["state"], "PASS_UNREVIEWED")
        self.assertEqual(s["scope_expanded"], ["tests/test_x.py"])
        self.assertEqual(s["version"], dispatch.VERSION)

    def test_out_of_scope_keeps_patch_cleans_slot_and_seed_patch_resumes(self):
        r = self.invoke(extra=["--author", "codex", "--reviewer", "none"], env=self.env(CODEX_MODE="extra"))
        self.assertNotEqual(r.returncode, 0)
        s = self.summary()
        self.assertEqual(s["state"], "NEEDS_SCOPE_DECISION")
        self.assertEqual(s["out_of_scope"][0]["files"], ["tests/test_x.py"])
        patch = pathlib.Path(s["out_of_scope"][0]["patch"])
        text = patch.read_text(encoding="utf-8")
        self.assertIn("tests/test_x.py", text)
        self.assertIn("extra change", text)
        self.assertEqual(self.status(), "")
        self.git(self.wt, "switch", "--detach", "origin/trunk")
        before = len(self.launched())
        r = self.invoke(task="case2", extra=["--author", "codex", "--reviewer", "none", "--may-touch", "tests", "--seed-patch", str(patch)])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        s = self.summary("case2")
        self.assertEqual(s["author"], "seed")
        self.assertEqual(s["scope_expanded"], ["tests/test_x.py"])
        self.assertFalse(any(x["tool"] == "codex" and "workspace-write" in x["args"] for x in self.launched()[before:]))

    def test_seed_patch_outside_scope_is_refused_and_slot_clean(self):
        self.invoke(extra=["--author", "codex", "--reviewer", "none"], env=self.env(CODEX_MODE="extra"))
        patch = pathlib.Path(self.summary()["out_of_scope"][0]["patch"])
        self.git(self.wt, "switch", "--detach", "origin/trunk")
        r = self.invoke(task="case2", extra=["--author", "codex", "--reviewer", "none", "--seed-patch", str(patch)])
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.summary("case2")["state"], "NEEDS_SCOPE_DECISION")
        self.assertEqual(self.status(), "")

    def test_seed_patch_that_deletes_an_allowed_file_is_committed(self):
        self.git(self.primary, "rm", "-q", "base.txt")
        patch = self.root / "delete.patch"
        patch.write_text(self.git(self.primary, "diff", "--cached") + "\n", encoding="utf-8")
        self.git(self.primary, "reset", "-q", "--hard", "HEAD")
        r = self.invoke(extra=["--author", "codex", "--reviewer", "none", "--seed-patch", str(patch)])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.summary()["state"], "PASS_UNREVIEWED")
        self.assertNotIn("base.txt", self.git(self.wt, "ls-files"))
        self.assertIn("D\tbase.txt", self.git(self.wt, "show", "--name-status", "--format=", "HEAD"))

    def test_preflight_errors_say_how_to_fix(self):
        r = self.invoke(wt="codex-work-1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--wt folder does not exist", r.stdout + r.stderr)
        self.assertIn("--wt auto", r.stdout + r.stderr)
        (self.wt / "left.txt").write_text("x\n", encoding="utf-8")
        r = self.invoke(task="dirty")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("1 leftover path(s): left.txt", r.stdout + r.stderr)
        (self.wt / "left.txt").unlink()
        patch = self.root / "stale.patch"
        patch.write_text("--- a/base.txt\n+++ b/base.txt\n@@ -1 +1 @@\n-something else\n+new\n", encoding="utf-8")
        r = self.invoke(task="stale", extra=["--author", "codex", "--reviewer", "none", "--seed-patch", str(patch)])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("pass --base <that commit>", self.summary("stale")["error"])
        self.assertEqual(self.status(), "")

    # v4.12.0 (2026-12-30): needed files the brief left out no longer end the run; the reviewer judges them.
    def test_unlisted_code_file_is_admitted_and_shown_to_the_reviewer(self):
        r = self.invoke(extra=["--author", "codex"], env=self.env(CODEX_MODE="extra"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        s = self.summary()
        self.assertEqual((s["state"], s["scope_admitted"], s["scope_expanded"]), ("PASS", ["tests/test_x.py"], ["tests/test_x.py"]))
        self.assertIn("tests/test_x.py", self.git(self.wt, "ls-files"))
        calls = [x for x in self.launched() if x["tool"] == "codex" and "exec" in x["args"]]
        self.assertIn("Files this task expects you to change: base.txt.", calls[0]["prompt"])
        self.assertIn("also changed files the task did not list: tests/test_x.py", next(x for x in calls if "read-only" in x["args"])["prompt"])

    def test_unlisted_file_from_a_fix_is_admitted_too(self):
        env = self.review_env([self.finding("first")], [], CODEX_FIX_STRAY="stray.py")
        r = self.invoke("high", env=env)
        s = self.summary()
        self.assertEqual((s["state"], s["scope_admitted"]), ("PASS", ["stray.py"]), s.get("error"))

    def test_unlisted_data_file_still_stops_the_run(self):
        r = self.invoke(extra=["--author", "codex"], env=self.env(CODEX_MODE="data"))
        self.assertNotEqual(r.returncode, 0)
        s = self.summary()
        self.assertEqual(s["state"], "NEEDS_SCOPE_DECISION")
        self.assertEqual(s["out_of_scope"][0]["files"], ["helper.py", "rows.jsonl"])
        self.assertEqual(self.status(), "")

    def test_admissible_files(self):
        policy = {"free_pool_deny": ["src/data"]}
        for name, ok in (("src/a.py", True), ("docs/a.md", True), ("tests/test_a.py", True), ("src/data/a.py", False), ("a.jsonl", False), ("a.yaml", False), ("a.json", False),
                         ("AGENTS.md", False), ("tests/conftest.py", False), (".github/a.py", False), (".gitignore", False), (".env", False), ("noext", False)):
            self.assertEqual(dispatch.admissible(name, policy), ok, name)

    def test_codex_that_stops_without_an_edit_is_resumed(self):
        r = self.invoke(extra=["--author", "codex"], env=self.env(CODEX_MODE="idle"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.summary()["nudges"], {"author_codex": 1})
        resumes = [x for x in self.launched() if x["tool"] == "codex" and "resume" in x["args"]]
        self.assertEqual(len(resumes), 1)
        self.assertIn("thread-1", resumes[0]["args"])

    def test_codex_that_says_unfinished_is_continued_until_done(self):
        r = self.invoke("high", extra=["--author", "codex"], env=self.env(CODEX_MODE="half"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        s = self.summary()
        self.assertEqual((s["state"], s["nudges"]), ("PASS", {"author_codex": 2}))
        self.assertFalse(any("work is left" in x for x in s["not_verified"]))
        call = next(x for x in self.launched() if x["tool"] == "codex" and "resume" in x["args"])
        self.assertTrue(any("writable_roots" in x for x in call["args"]))

    def test_author_still_unfinished_is_told_to_the_reviewer_and_recorded(self):
        r = self.invoke("high", extra=["--author", "codex"], env=self.env(CODEX_MODE="half", CODEX_HALF_ROUNDS="99"))
        s = self.summary()
        self.assertEqual(s["nudges"], {"author_codex": dispatch.MAX_NUDGES}, s.get("error"))
        self.assertIn("UNFINISHED: tests are missing", self.review_prompts()[0])
        self.assertTrue(any("UNFINISHED: tests are missing" in x for x in s["not_verified"]))

    def test_usage_limit_in_a_fix_stage_is_an_environment_error(self):
        r = self.invoke("high", env=self.review_env([self.finding("first")], CODEX_FIX_MODE="quota"))
        s = self.summary()
        self.assertEqual(s["state"], "ENVIRONMENT_ERROR", s.get("error"))
        self.assertIn("usage limit", s["error"]); self.assertTrue(pathlib.Path(s["recover_patch"]).exists())

    def test_last_message_reports_the_error_that_ended_the_session(self):
        out = json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "I will continue"}}) + "\n" + json.dumps({"type": "turn.failed", "error": {"message": "stream closed"}})
        self.assertEqual(dispatch.last_message(out), "stream closed")

    def test_codex_author_gets_a_private_temp_folder(self):
        import job
        env = job.sandbox_env({"PYTHONPATH": "old"}, self.root / "box")
        code = "import tempfile, os; d = tempfile.mkdtemp(); print(d); os.rmdir(d)"
        out = subprocess.run([sys.executable, "-c", code], env={**os.environ, **env}, capture_output=True, text=True)
        self.assertEqual(pathlib.Path(out.stdout.strip()).parent.resolve(), (self.root / "box" / "tmp").resolve(), out.stderr)
        self.assertTrue(env["PYTHONPATH"].endswith(os.pathsep + "old"))

    def test_base_commit_targets_the_default_branch_and_moved_base_is_merged(self):
        # A seed patch made on an older commit, passed with that commit as --base (10 PR failures) or without it (5 "does not apply").
        lines = "".join("line %d\n" % i for i in range(12))
        def push(text, message):
            (self.primary / "base.txt").write_text(text, encoding="utf-8"); self.git(self.primary, "commit", "-qam", message); self.git(self.primary, "push", "-q", "origin", "trunk")
            return self.git(self.primary, "rev-parse", "HEAD")
        old = push(lines, "long")
        (self.primary / "base.txt").write_text(lines.replace("line 5\n", "mine\n"), encoding="utf-8")
        patch = self.root / "seed.patch"; patch.write_bytes(subprocess.run(["git", "-C", str(self.primary), "diff", "--binary"], capture_output=True, check=True).stdout)
        self.git(self.primary, "checkout", "-q", "base.txt")
        push(lines.replace("line 7\n", "theirs\n"), "near")  # inside the patch's context: a plain git apply refuses it
        self.git(self.wt, "fetch", "-q", "origin"); self.git(self.wt, "switch", "-q", "--detach", "origin/trunk")
        for task, base in (("one", "origin/trunk"), ("two", old)):
            r = self.invoke("high", task=task, extra=["--seed-patch", str(patch), "--base", base])
            s = self.summary(task)
            self.assertEqual(s["state"], "PASS", s.get("error"))
            text = (self.wt / "base.txt").read_text(encoding="utf-8")
            self.assertIn("mine", text); self.assertIn("theirs", text)
            self.git(self.wt, "switch", "-q", "--detach", "origin/trunk")
            self.log.write_text("", encoding="utf-8") if task == "one" else None
        create = next(x["args"] for x in self.launched() if x["tool"] == "gh" and x["args"][:2] == ["pr", "create"])
        self.assertEqual(create[create.index("--base") + 1], "trunk")

    def test_codex_that_never_edits_ends_with_its_own_words(self):
        r = self.invoke(extra=["--author", "codex"], env=self.env(CODEX_MODE="idle-always"))
        self.assertNotEqual(r.returncode, 0)
        s = self.summary()
        self.assertEqual(s["nudges"], {"author_codex": 2})
        self.assertIn("Blocked: git status is forbidden.", s["error"])

    def test_stray_out_of_scope_file_does_not_block_next_author(self):
        r = self.invoke(extra=["--author", "codex", "--author", "claude-haiku"], env=self.env(CODEX_MODE="data"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        s = self.summary()
        self.assertEqual(s["author"], "claude-haiku")
        self.assertEqual([x["result"] for x in s["stages"] if x.get("pool") == "codex" and x.get("stage") == "author"], ["OUT_OF_SCOPE"])
        self.assertNotIn("rows.jsonl", self.git(self.wt, "ls-files"))

    def test_accept_environment_error_retries_once_then_passes(self):
        marker = (self.root / "lock-once").as_posix()
        cmd = ("python -c \"" + self.GREEN_ON_BASE + "p = pathlib.Path('%s'); first = not p.exists(); p.write_text('x'); print('PermissionError: [WinError 32] in use' if first else 'ok'); sys.exit(1 if first else 0)\"") % marker
        r = self.invoke(accept=cmd, extra=["--reviewer", "none"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((self.out / "case" / "accept_retry.log").exists())

    def test_accept_environment_error_twice_is_environment_error_with_recover_patch(self):
        r = self.invoke(accept="python -c \"" + self.GREEN_ON_BASE + "print('PermissionError: [WinError 32] in use'); sys.exit(1)\"", extra=["--reviewer", "none", *self.OPENCODE_FIRST])
        self.assertNotEqual(r.returncode, 0)
        s = self.summary()
        self.assertEqual(s["state"], "ENVIRONMENT_ERROR")
        self.assertIn("+opencode change", pathlib.Path(s["recover_patch"]).read_text(encoding="utf-8"))

    def test_misconfigured_accept_is_environment_error_without_fix_or_retry(self):
        outputs = ["no tests ran in 0.00s", "ERROR: file or directory not found: or", "Ran 0 tests in 0.000s",
                   "E   FileNotFoundError: [WinError 3] path missing: C:/Users/x/_tmp/job/pt"]
        for i, text in enumerate(outputs):
            task = "mis%d" % i
            self.git(self.wt, "switch", "--detach", "origin/trunk")
            r = self.invoke("high", task=task, accept=("python -c \"" + self.GREEN_ON_BASE + "print(%r); sys.exit(5)\"") % text)
            self.assertNotEqual(r.returncode, 0)
            s = self.summary(task)
            self.assertEqual(s["state"], "ENVIRONMENT_ERROR", text)
            self.assertIn("acceptance command misconfigured", s["error"])
            self.assertFalse(any(x.get("stage") == "accept_fix" for x in s["stages"]), text)
            self.assertFalse((self.out / task / "accept_retry.log").exists())
            self.assertTrue(s.get("recover_patch"))

    def test_misconfig_pattern_ignores_output_of_the_code_under_test(self):
        for text in ("mytool: error: unrecognized arguments: --x", "AssertionError: 'no tests ran' in output", "  stdout: Ran 0 testsuites"):
            self.assertIsNone(dispatch.ACCEPT_MISCONFIG.search(text), text)
        for text in ("__main__.py: error: unrecognized arguments: -z", "============ no tests ran in 0.01s ============", "no tests ran in 1.79s"):
            self.assertIsNotNone(dispatch.ACCEPT_MISCONFIG.search(text), text)

    def test_real_test_failure_is_not_retried(self):
        r = self.invoke(accept="python -c \"" + self.GREEN_ON_BASE + "print('AssertionError: 1 != 2'); sys.exit(1)\"", extra=["--reviewer", "none"])
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.summary()["state"], "FAIL")
        self.assertFalse((self.out / "case" / "accept_retry.log").exists())

    def test_accept_gets_private_temp_folder(self):
        r = self.invoke(accept="python -c \"import os, sys; sys.exit(0 if 'accept-tmp' in os.environ['TEMP'] else 5)\"", extra=["--reviewer", "none"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_version_flag(self):
        r = subprocess.run([sys.executable, str(pathlib.Path(dispatch.__file__)), "--version"], capture_output=True, text=True)
        self.assertIn(dispatch.VERSION, r.stdout)

    def test_accept_keeps_inner_quotes_and_writes_no_bytecode(self):
        r = self.invoke(accept='python -c "import os, sys; sys.exit(0 if os.environ.get(\'PYTHONDONTWRITEBYTECODE\') else 3)"')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_accept_tracked_mutation_fails(self):
        r = self.invoke(accept="python -c \"" + self.GREEN_ON_BASE + "pathlib.Path('base.txt').write_text('bad')\"")
        self.assertNotEqual(r.returncode, 0)

    def test_accept_mutation_with_codex_author_gets_no_fix(self):
        r = self.invoke("high", accept="python -c \"" + self.GREEN_ON_BASE + "pathlib.Path('base.txt').write_text('bad')\"")
        self.assertNotEqual(r.returncode, 0)
        s = self.summary()
        self.assertEqual(s["state"], "FAIL")
        self.assertFalse(any(x.get("stage") == "accept_fix" for x in s["stages"]))
        self.assertFalse(any("The acceptance command failed" in x["prompt"] for x in self.launched() if x["tool"] == "codex"))

    def test_accept_failure_goes_back_to_author_then_passes(self):
        accept = "python -c \"" + self.GREEN_ON_BASE + "ok = pathlib.Path('base.txt').read_text().startswith('accept fixed'); print('AssertionError: base.txt not fixed'); sys.exit(0 if ok else 1)\""
        r = self.invoke("high", accept=accept)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        s = self.summary()
        self.assertEqual(s["state"], "PASS")
        self.assertEqual([x["result"] for x in s["stages"] if x.get("stage") == "accept_fix"], ["OK"])
        fix = next(x for x in self.launched() if x["tool"] == "codex" and "The acceptance command failed" in x["prompt"])
        self.assertIn("AssertionError: base.txt not fixed", fix["prompt"])
        stages = [x.get("stage") for x in s["stages"]]
        self.assertLess(stages.index("accept_fix"), stages.index("review"))

    def test_accept_keeps_failing_after_two_fixes_ends_fail(self):
        r = self.invoke("high", accept="python -c \"" + self.GREEN_ON_BASE + "print('AssertionError: never passes'); sys.exit(1)\"")
        self.assertNotEqual(r.returncode, 0)
        s = self.summary()
        self.assertEqual(s["state"], "FAIL")
        self.assertIn("accept failed or modified tracked/untracked worktree files", s["error"])
        self.assertEqual(sum(x.get("stage") == "accept_fix" for x in s["stages"]), 2)
        self.assertTrue(s["accept_log"].endswith("accept_retry_2.log"))
        self.assertTrue(pathlib.Path(s["accept_log"]).is_file())
        self.assertEqual(sum("The acceptance command failed" in x["prompt"] for x in self.launched() if x["tool"] == "codex"), 2)

    def test_seed_patch_with_failing_accept_is_not_reviewed(self):
        self.invoke(extra=["--author", "codex", "--reviewer", "none"], env=self.env(CODEX_MODE="extra"))
        patch = pathlib.Path(self.summary()["out_of_scope"][0]["patch"])
        self.git(self.wt, "switch", "--detach", "origin/trunk")
        r = self.invoke("high", task="case2", accept="python -c \"" + self.GREEN_ON_BASE + "print('AssertionError: nope'); sys.exit(1)\"",
                        extra=["--author", "codex", "--may-touch", "tests", "--seed-patch", str(patch)], env=self.env(CODEX_MODE="fail"))
        self.assertNotEqual(r.returncode, 0)
        s = self.summary("case2")
        self.assertEqual(s["state"], "FAIL")
        self.assertIn("accept failed", s["error"])
        self.assertFalse(any(x.get("stage") == "review" for x in s["stages"]))

    def test_accept_fix_never_goes_to_a_free_pool(self):
        self.invoke(extra=["--author", "codex", "--reviewer", "none"], env=self.env(CODEX_MODE="extra"))
        patch = pathlib.Path(self.summary()["out_of_scope"][0]["patch"])
        self.git(self.wt, "switch", "--detach", "origin/trunk")
        before = len(self.launched())
        r = self.invoke("low", task="case2", accept="python -c \"" + self.GREEN_ON_BASE + "print('AssertionError: nope'); sys.exit(1)\"",
                        extra=["--may-touch", "tests", "--seed-patch", str(patch)])
        self.assertNotEqual(r.returncode, 0)
        fixes = [x for x in self.summary("case2")["stages"] if x.get("stage") == "accept_fix"]
        self.assertTrue(fixes)
        self.assertEqual({x["pool"] for x in fixes}, {"codex"})
        self.assertFalse(any(x["tool"] == "opencode" for x in self.launched()[before:]))

    def test_author_is_told_the_acceptance_command_and_reviewer_is_not(self):
        r = self.invoke("high", accept="exit 0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        author = next(x for x in self.launched() if x["tool"] == "codex" and "workspace-write" in x["args"])
        reviewer = next(x for x in self.launched() if x["tool"] == "codex" and "read-only" in x["args"])
        self.assertIn("Acceptance command the runner will run", author["prompt"])
        self.assertIn("\nexit 0\n", author["prompt"])
        self.assertNotIn("Acceptance command the runner will run", reviewer["prompt"])

    def test_cleanup_failure_keeps_pass_and_is_reported(self):
        argv = ["run", "case", "--wt", str(self.wt), "--prompt", str(self.prompt), "--lane", "high", "--accept", "exit 0", "--allowed", "base.txt",
                "--title", "Test change", "--body-file", str(self.body), "--base", "origin/trunk", "--no-pr", "--no-trailer", "--allow-extra-worktree", "--out-dir", str(self.out)]
        with mock.patch.dict(os.environ, self.env()), mock.patch.object(dispatch, "remove_tree", return_value="WinError 32 file in use"), contextlib.redirect_stdout(io.StringIO()):
            code = dispatch.main(argv)
        self.assertEqual(code, 0)
        s = self.summary()
        self.assertEqual(s["state"], "PASS")
        self.assertTrue(s["cleanup_failed"].endswith("case"))
        self.assertIn("temporary folder removal failed: WinError 32 file in use", s["not_verified"])

    def test_remove_tree_deletes_read_only_file(self):
        tree = self.root / "readonly-tree"; (tree / "sub").mkdir(parents=True)
        locked = tree / "sub" / "locked.txt"; locked.write_text("x", encoding="utf-8"); os.chmod(locked, stat.S_IREAD)
        self.assertIsNone(dispatch.remove_tree(tree))
        self.assertFalse(tree.exists())

    def test_existing_temp_gets_suffix_and_content_preserved(self):
        d = self.tmproot / "case"; d.mkdir(parents=True); marker = d / "keep"; marker.write_text("safe")
        r = self.invoke()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr); self.assertEqual(marker.read_text(), "safe")
        self.assertEqual(self.summary("case-2")["task_id"], "case-2")

    def test_summary_write_failure_nonzero(self):
        args = ["run", "writefail", "--wt", str(self.wt), "--prompt", str(self.prompt), "--lane", "high", "--accept", "exit 0", "--allowed", "base.txt", "--title", "x", "--body-file", str(self.body), "--base", "origin/trunk", "--no-pr", "--out-dir", str(self.out)]
        (self.tmproot / "writefail").parent.mkdir(parents=True, exist_ok=True)
        old = dispatch.write_summary
        try:
            dispatch.write_summary = mock.Mock(side_effect=OSError("disk full"))
            with mock.patch.dict(os.environ, self.env()), contextlib.redirect_stdout(io.StringIO()):
                result = dispatch.main(args)
        finally:
            dispatch.write_summary = old
        self.assertNotEqual(result, 0)

    def test_hung_author_is_killed_and_summary_written(self):
        r = self.invoke("high", env=self.env(CODEX_MODE="hang", DISPATCH_STAGE_TIMEOUT="0.3"))
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue((self.out / "case" / "summary.json").is_file())
        pid = int((self.root / "hung.pid").read_text())
        process_list = subprocess.run(["tasklist", "/FI", "PID eq " + str(pid)], capture_output=True).stdout.decode("utf-8", "replace")
        self.assertNotIn(str(pid), process_list)

    def test_secret_diff_blocks_before_push(self):
        r = self.invoke("high", env=self.env(CODEX_MODE="secret"))
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.summary()["state"], "BLOCKED")
        result = subprocess.run(["git", "--git-dir", str(self.bare), "show-ref", "--verify", "--quiet", "refs/heads/codex/case"])
        self.assertNotEqual(result.returncode, 0)

    def test_prompt_is_stdin_not_process_argument(self):
        self.prompt.write_text('" & whoami & %PATH%', encoding="utf-8")
        r = self.invoke("high")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("whoami", " ".join(sum((x["args"] for x in self.launched()), [])))

    def test_final_max_is_explicit_and_review_schema_is_passed(self):
        sha = self.git(self.wt, "rev-parse", "HEAD")
        stream = json.dumps({"type": "item.completed", "item": {"text": '{"findings":[]}'}})
        with mock.patch.dict(os.environ, {"DISPATCH_TEST_MODE": "1", "DISPATCH_CODEX_MODEL": "gpt-test-luna"}), mock.patch.object(dispatch, "execute", return_value=(0, 0.1, stream)) as execute:
            dispatch.codex_review(self.wt, "origin/trunk", sha, "review", self.out, "medium-review", "medium")
            medium = execute.call_args.args[0]
            dispatch.codex_review(self.wt, "origin/trunk", sha, "review", self.out, "max-review", "max")
            maximum = execute.call_args.args[0]
        self.assertIn("--output-schema", medium)
        self.assertIn("model_reasoning_effort=medium", medium)
        self.assertIn("model_reasoning_effort=max", maximum)

    def test_codex_effort_levels(self):
        # v4.11.0 (2026-12-19): author/ask medium, review high, --hard xhigh, env overrides all
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DISPATCH_CODEX_EFFORT", None)
            self.assertEqual([dispatch.codex_effort("author"), dispatch.codex_effort("ask"), dispatch.codex_effort("review")], ["medium", "medium", "high"])
            self.assertEqual([dispatch.codex_effort(r, True) for r in ("author", "ask", "review")], ["xhigh"] * 3)
        with mock.patch.dict(os.environ, {"DISPATCH_CODEX_EFFORT": "max"}):
            self.assertEqual([dispatch.codex_effort("review"), dispatch.codex_effort("author", True)], ["max", "max"])
        with mock.patch.dict(os.environ, {"DISPATCH_CODEX_EFFORT": "bogus"}):
            self.assertEqual(dispatch.codex_effort("review"), "high")

    def test_codex_stage_timeout_mapping_and_fix_prompt(self):
        self.assertEqual([dispatch.codex_stage_timeout(x) for x in ("medium", "high", "xhigh", "max", "other")], [2700, 2700, 3600, 3600, 2700])
        for prompt in (dispatch.fix_prompt("task", [{"file": "a.py"}]),):
            self.assertIn("Fix the rule, not only the quoted input", prompt)
            self.assertIn("table-driven test", prompt)
            self.assertIn("Run only tests that cover the files you change, not the full suite", prompt)
            self.assertNotIn("Keep the change minimal", prompt)

    def test_author_uses_effort_timeout_with_idle_and_claude_stays_at_900(self):
        args = type("Args", (), {"wt": self.wt})()
        with mock.patch.dict(os.environ, {"DISPATCH_TEST_MODE": "1", "DISPATCH_CODEX_MODEL": "gpt-test-luna", "DISPATCH_CODEX_EFFORT": "max"}), mock.patch.object(dispatch, "execute", return_value=(0, 0.1, "")) as execute:
            dispatch.author("codex", args, "task", self.root, self.out, "fix", {})
            self.assertEqual(execute.call_args.args[3], 3600)
            self.assertEqual(execute.call_args.kwargs["idle"], dispatch.CODEX_IDLE_SECONDS)
        with mock.patch.dict(os.environ, {"DISPATCH_TEST_MODE": "1", "DISPATCH_CODEX_MODEL": "gpt-test-luna", "DISPATCH_CODEX_EFFORT": "medium"}), mock.patch.object(dispatch, "execute", return_value=(0, 0.1, "")) as execute:
            dispatch.author("codex", args, "task", self.root, self.out, "author", {})
            self.assertEqual(execute.call_args.args[3], 2700)
        with mock.patch.object(dispatch, "execute", return_value=(0, 0.1, "")) as execute, mock.patch.object(dispatch, "claude_model", return_value="haiku"):
            dispatch.author("claude-haiku", args, "task", self.root, self.out, "author", {})
            self.assertEqual(execute.call_args.args[3], 900)
            self.assertIsNone(execute.call_args.kwargs.get("idle"))

    def test_codex_max_review_uses_3600_second_cap_and_idle(self):
        sha = self.git(self.wt, "rev-parse", "HEAD")
        stream = json.dumps({"type": "item.completed", "item": {"text": '{"findings":[]}'}})
        with mock.patch.dict(os.environ, {"DISPATCH_TEST_MODE": "1", "DISPATCH_CODEX_MODEL": "gpt-test-luna"}), mock.patch.object(dispatch, "execute", return_value=(0, 0.1, stream)) as execute:
            dispatch.codex_review(self.wt, "origin/trunk", sha, "review", self.out, "max-review", "max")
            self.assertEqual(execute.call_args.args[3], 3600)
            self.assertEqual(execute.call_args.kwargs["idle"], dispatch.CODEX_IDLE_SECONDS)

    def test_codex_idle_floor_outside_test_mode(self):
        with mock.patch.dict(os.environ, {"DISPATCH_TEST_MODE": "0", "DISPATCH_CODEX_IDLE": "5"}):
            self.assertEqual(dispatch.codex_idle_timeout(), 60.0)
        with mock.patch.dict(os.environ, {"DISPATCH_TEST_MODE": "0", "DISPATCH_CODEX_IDLE": "bad"}):
            self.assertEqual(dispatch.codex_idle_timeout(), dispatch.CODEX_IDLE_SECONDS)

    def test_execute_idle_keeps_a_worker_that_prints(self):
        script = "import sys, time\nfor i in range(8):\n    print('tick', i, flush=True); time.sleep(0.25)\nprint(sys.stdin.read().strip())\n"
        log = self.root / "idle-ok.log"
        code, _, out = dispatch.execute([sys.executable, "-c", script], self.root, log, 30, "from-stdin", idle=1.0)
        self.assertEqual(code, 0, out)
        self.assertIn("tick 7", out); self.assertIn("from-stdin", out)
        self.assertNotIn("[dispatch] worker stopped", out)
        self.assertEqual(log.read_text(encoding="utf-8"), out)

    def test_execute_idle_stops_a_silent_worker_and_keeps_its_output(self):
        script = "import time\nprint('started', flush=True)\ntime.sleep(30)\n"
        start = time.monotonic()
        code, _, out = dispatch.execute([sys.executable, "-c", script], self.root, self.root / "idle-stop.log", 60, idle=0.8)
        self.assertEqual(code, 124)
        self.assertLess(time.monotonic() - start, 15)
        self.assertIn("started", out)
        self.assertIn("seconds without output", out)

    def test_execute_idle_still_has_a_total_cap(self):
        script = "import time\nwhile True:\n    print('x', flush=True); time.sleep(0.1)\n"
        code, _, out = dispatch.execute([sys.executable, "-c", script], self.root, self.root / "idle-cap.log", 1.0, idle=5)
        self.assertEqual(code, 124)
        self.assertIn("seconds in total", out)

    def test_silent_codex_author_is_stopped_by_idle_timeout(self):
        r = self.invoke("high", env=self.env(CODEX_MODE="hang", DISPATCH_IDLE_TIMEOUT="0.5"))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("seconds without output", (self.out / "case" / "author_codex.log").read_text(encoding="utf-8"))
        pid = int((self.root / "hung.pid").read_text())
        process_list = subprocess.run(["tasklist", "/FI", "PID eq " + str(pid)], capture_output=True).stdout.decode("utf-8", "replace")
        self.assertNotIn(str(pid), process_list)

    def test_repos_json_normalized_lookup(self):
        text = (ROOT / "repos.json").read_text(encoding="utf-8")
        self.assertIn("github.com/example-owner/private-repo", text)
        with mock.patch.object(dispatch, "remote_url", return_value="git@github.com:example-owner/private-repo.git"):
            policy, key = dispatch.repo_policy(self.wt)
        self.assertEqual(key, "github.com/example-owner/private-repo")
        self.assertEqual(policy["free_pool_deny"], ["src/private_data", "_reports"])

    def test_scope_rejects_out_of_scope(self):
        (self.wt / "other.txt").write_text("bad")
        with self.assertRaises(dispatch.DispatchError): dispatch.scope(self.wt, "origin/trunk", [pathlib.PurePosixPath("base.txt")])

    def test_secret_bearer_detected(self):
        self.assertTrue(dispatch.SECRET.search("Authorization: Bearer opaque-token-value"))

    def test_secret_scanner_excuses_names_code_and_placeholders_only(self):
        excused = ["token=_STAGE_RUNNER_LOADER_TOKEN", "API_KEY=fake-key-value", "SECRET=fake-secret-value", "apiKey=secret-value",
                   'secret=os.environ.get("X")', 'SECRET = re.compile(r"x")', 'token = os.environ["T"]', "token=self.api_token",
                   # v4.8.0 allows these on purpose: a 12-character lower-case hex value and constant names are not key-shaped
                   "token=abcdef012345", 'api_key="_STAGE_TOKEN_X"', "API_KEY=ABCD_EFGH_IJKL"]
        caught = ["password = hunter2x", "token=ghp_abcdefghijklmnopqrstuvwxyz12",
                  "password=Hunter2.Summer", "password=hunter2.summer", "password=SUPERSECRET1", "password=fake-Pa55word",
                  "token: eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc",
                  'secret=os.environ.get("X") or "ghp_abcdefghijklmnopqrstuvwxyz12"', "postgres://u:pw@host/db",
                  "-----BEGIN RSA PRIVATE KEY-----", "AKIAABCDEFGHIJKLMNOP"]
        for text in excused:
            self.assertIsNone(dispatch.SECRET.search(text), text)
        for text in caught:
            self.assertIsNotNone(dispatch.SECRET.search(text), text)

    def test_secret_scanner_judges_value_shape(self):
        # audit 2026-11-13 section A and unseen cases; fake values are assembled here so this file holds no credential-shaped literal
        gh = "gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"; sk = "sk-" + "ant-api03-" + "Zx9Yw8Vu7Ts6Rq5Po4Nm3Lk2Ji1Hg0Fe"
        tg = "7312345678" + ":" + "AAHk3Zx9Yw8Vu7Ts6Rq5Po4Nm3Lk2Ji1Hg0"; aws = "wJalrXUtnFEMI/K7MDENG/" + "bPxRfiCYzEXAMPLEKEY12"
        pw = "Tr0ub4dor&3xK9!"; rnd = "Qm9" + "vK2xP7rT4wZ8nB5yH3jL6cF1"
        passes = ["token = session_token", "password = new_password", "client = Client(token=refreshed_token, timeout=30)",
                  "token: AuthenticationToken", 'token = os.environ["MY_TOKEN"]', "password = getpass.getpass()", "api_key = self._api_key",
                  'token = "abc123def456"  # fixture', "Set `token=<your token>` in the env file.", "token: YOUR_TELEGRAM_BOT_TOKEN",
                  "token: ${{ secrets.GITHUB_TOKEN }}", "if token == expected_token:", "max_tokens=4096", "secret = payload_secret_field",
                  'parser.add_argument("--token", default=default_token_path)', "columns = ['user', 'token', 'secret']", "token = 120000",
                  "access_token = response.json()['access_token']", "api_key: str = Field(default=None)", "key = f'{prefix}_{name}'",
                  "password = '********'", '"family_key": "momentum_vs_value_20261010"', '"key": "A_abc_d123"',
                  'p.write_text("TELEGRAM_BOT_API_TOKEN=\\nTELEGRAM_CHAT_ID=1\\n")', "token = tokenizer.encode(text)"]
        blocks = ['GH = "%s"' % gh, "TELEGRAM_BOT_TOKEN=" + tg, 'client = Anthropic(api_key="%s")' % sk, '{"user": "a", "password": "%s"}' % pw,
                  "cfg = {'token': '%s'}" % sk, 'headers = {"x-api-key": "%s"}' % sk, 'headers = {"Authorization": "Bearer %s"}' % rnd,
                  "aws_secret_access_key = " + aws, "URL = 'https://api.telegram.org/bot%s/sendMessage'" % tg, "db:\n  password: " + pw + pw,
                  "DSN = 'postgres://app:Sup3rS3cret99@db.internal/prod'", "export OPENAI_API_KEY=" + rnd, "  token: " + rnd,
                  "access_key = '%s'" % rnd, "SECRET_KEY = 'django-insecure-%s'" % rnd, "APP_PASSWORD=Example2026!",
                  # kept on purpose: a password-shaped literal inside a test string looks exactly like a leaked one
                  'self.assertEqual(mask("password=hunter2hunter2"), "password=***")']
        self.assertEqual([t for t in passes if dispatch.SECRET.search(t)], [])
        self.assertEqual([t[:40] for t in blocks if not dispatch.SECRET.search(t)], [])

    def test_placeholder_secret_in_diff_is_committed(self):
        (self.wt / "base.txt").write_text("API_KEY=fake-key-value\ntoken=_LOADER_TOKEN\n", encoding="utf-8")
        self.assertFalse(dispatch.changed_secret_hit(self.wt, "origin/trunk"))
        (self.wt / "base.txt").write_text("password = hunter2x\n", encoding="utf-8")
        self.assertTrue(dispatch.changed_secret_hit(self.wt, "origin/trunk"))
        self.git(self.wt, "checkout", "--", "base.txt")

    def test_p12_sensitive_name_detected(self):
        self.assertTrue(dispatch.SENSITIVE.search("certs/client.p12"))

    def test_default_branch_discovery_non_main(self):
        self.assertEqual(dispatch.default_branch(self.wt), "origin/trunk")

    def test_codex_model_override_only_in_test_mode(self):
        with mock.patch.dict(os.environ, {"DISPATCH_TEST_MODE": "1", "DISPATCH_CODEX_MODEL": "gpt-test-luna"}):
            self.assertEqual(dispatch.codex_model(), "gpt-test-luna")
        with mock.patch.dict(os.environ, {"DISPATCH_TEST_MODE": "0", "DISPATCH_CODEX_MODEL": "bad"}):
            sample = (pathlib.Path(__file__).resolve().parent / "test_fixtures" / "codex-models.json").read_text(encoding="utf-8")
            compact = json.dumps(json.loads(sample))
            self.assertIn('"slug": "gpt-6-luna"', sample)
            with mock.patch.object(dispatch, "run", return_value=type("P", (), {"returncode": 0, "stdout": "codex\n" + compact})()):
                self.assertEqual(dispatch.codex_model(), "gpt-6-luna")

    def test_named_codex_model_must_exist_and_luna_stays_default(self):
        listing = type("P", (), {"returncode": 0, "stdout": "codex\n" + json.dumps({"models": [{"slug": x} for x in ("gpt-6-luna", "gpt-6.1-sol", "gpt-5.6-luna")]})})()
        try:
            with mock.patch.dict(os.environ, {"DISPATCH_TEST_MODE": "0"}), mock.patch.object(dispatch, "run", return_value=listing):
                self.assertEqual(dispatch.codex_model(), "gpt-6-luna")
                dispatch.MODEL_OVERRIDES["codex"] = "gpt-6.1-sol"
                self.assertEqual(dispatch.codex_model(), "gpt-6.1-sol")
                dispatch.MODEL_OVERRIDES["codex"] = "gpt-9-made-up"
                with self.assertRaises(dispatch.ModelLookupError):
                    dispatch.codex_model()
        finally:
            dispatch.MODEL_OVERRIDES.clear()

    def test_run_model_flag_reaches_every_codex_call_and_is_reported(self):
        r = self.invoke("high", extra=["--model", "codex=gpt-6.1-sol"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = [x["args"] for x in self.launched() if x["tool"] == "codex" and "exec" in x["args"]]
        self.assertTrue(calls)
        self.assertTrue(all(c[c.index("-m") + 1] == "gpt-6.1-sol" for c in calls))
        self.assertEqual(self.summary()["models_named"], {"codex": "gpt-6.1-sol"})

    def test_run_model_flag_rejects_bad_format(self):
        r = self.invoke(extra=["--model", "gpt-6.1-sol"])
        self.assertEqual(r.returncode, 2)
        self.assertIn("POOL=MODEL", r.stdout + r.stderr)
        r = self.invoke(task="case2", extra=["--model", "codex=gpt-6-luna", "--model", "codex=gpt-6.1-sol"])
        self.assertEqual(r.returncode, 2)
        self.assertIn("two different --model", r.stdout + r.stderr)

    def test_codex_model_lookup_failure_is_environment_error(self):
        env = self.env(OPENCODE_MODE="fail", CODEX_MODELS_BAD="invalid JSON"); env["DISPATCH_CODEX_MODEL"] = ""
        r = self.invoke(env=env)
        self.assertNotEqual(r.returncode, 0)
        summary = self.summary()
        self.assertEqual(summary["state"], "ENVIRONMENT_ERROR", json.dumps(summary)[:1500])

    def test_pools_pending_can_close_and_probe_models(self):
        self.assertIn("PENDING", pools.OPEN_STATES)
        self.assertNotIn("agy", pools.COOLDOWN)
        self.assertIn("codex_model()", pathlib.Path(pools.__file__).read_text(encoding="utf-8"))
        state = self.root / "pools-test.json"
        state.write_text(json.dumps({"opencode": pools.fresh_pool(), "agy": pools.fresh_pool(), "codex": pools.fresh_pool(), "tasks": {"pending": {"pool": "agy", "goal": "test", "start": 1, "state": "PENDING"}}}), encoding="utf-8")
        old_state, old_lock = pools.STATE, pools.LOCK
        try:
            pools.STATE, pools.LOCK = str(state), str(state) + ".lock"
            self.assertEqual(pools.main(["done", "pending", "PASS", "--tokens", "2"]), 0)
            self.assertEqual(json.loads(state.read_text(encoding="utf-8"))["tasks"]["pending"]["state"], "PASS")
            self.assertEqual(pools.main(["start", "old-agy", "agy", "test"]), 2)
            self.assertEqual(pools.main(["start", "unknown", "codex", "test"]), 0)
            self.assertEqual(pools.main(["done", "unknown", "UNKNOWN"]), 2)
        finally:
            pools.STATE, pools.LOCK = old_state, old_lock

    def test_pool_probes_use_approved_models_without_launching_real_tools(self):
        with mock.patch.object(pools, "_run", return_value=(0, '{"status":"SUCCESS","response":"OK"}')) as worker, mock.patch.object(dispatch, "resolve_tool", return_value=["agy-stub"]):
            self.assertEqual(pools.probe(["agy"]), 0)
            self.assertEqual(pools.probe(["nosuchpool"]), 2)
        with mock.patch.object(pools, "_run", return_value=(0, "OK")) as worker, mock.patch.object(dispatch, "resolve_tool", return_value=["codex-stub"]), mock.patch.dict(os.environ, {"DISPATCH_TEST_MODE": "1", "DISPATCH_CODEX_MODEL": "gpt-test-luna"}):
            pools.live_probe("codex")
            self.assertIn("gpt-test-luna", worker.call_args.args[0])

    def test_metrics_only_marks_actual_tool_use(self):
        f = self.root / "s.jsonl"
        f.write_text(json.dumps({"message": {"id": "1", "role": "assistant", "content": [{"type": "text", "text": "multi-agent-dispatch"}]}}), encoding="utf-8")
        self.assertFalse(metrics.summarize(f)["multi_agent_dispatch"])
        f.write_text(json.dumps({"message": {"id": "2", "role": "assistant", "content": [{"type": "tool_use", "name": "Skill", "input": {"skill": "multi-agent-dispatch"}}]}}), encoding="utf-8")
        self.assertTrue(metrics.summarize(f)["multi_agent_dispatch"])


    def test_empty_accept_refused_before_workers(self):
        r=self.invoke(accept="   "); self.assertNotEqual(r.returncode,0); self.assertEqual(self.launched(),[])

    def test_policy_invalid_fails_closed_and_missing_is_empty(self):
        with mock.patch.object(dispatch,"ROOT",self.root):
            (self.root/"repos.json").write_text("{",encoding="utf-8")
            with self.assertRaises(dispatch.DispatchError): dispatch.repo_policy(self.wt)
            (self.root/"repos.json").write_text('{"x": []}',encoding="utf-8")
            with self.assertRaises(dispatch.DispatchError): dispatch.repo_policy(self.wt)
            (self.root/"repos.json").unlink(); self.assertEqual(dispatch.repo_policy(self.wt)[0],{})

    def test_embedded_remote_credentials_refused_and_redacted(self):
        self.git(self.wt,"remote","set-url","origin","https://user:ghp_secretcredential123456789@github.com/o/r.git")
        r=self.invoke("high"); self.assertNotEqual(r.returncode,0); self.assertEqual(self.launched(),[])
        self.assertNotIn("ghp_secret",(self.out/"case"/"summary.json").read_text(encoding="utf-8"))

    def test_hardlink_under_allowed_refused(self):
        import os as _os
        _os.link(self.wt/"base.txt",self.wt/"linked.txt")
        r=self.invoke("high"); self.assertNotEqual(r.returncode,0); self.assertEqual(self.launched(),[])

    def test_commit_rechecks_hardlinks_after_authoring(self):
        import os as _os
        _os.link(self.wt/"base.txt",self.wt/"linked.txt")
        with self.assertRaisesRegex(dispatch.DispatchError, "hard-linked allowed file"):
            dispatch.commit(self.wt, "origin/trunk", [pathlib.PurePosixPath("base.txt"), pathlib.PurePosixPath("linked.txt")], "test", None, False)
        self.assertEqual(self.git(self.wt,"rev-parse","HEAD"), self.base_sha)

    def test_output_task_reuse_keeps_old_content(self):
        d=self.out/"case"; d.mkdir(parents=True); (d/"keep").write_text("old")
        r=self.invoke(); self.assertEqual(r.returncode,0,r.stdout+r.stderr); self.assertEqual((d/"keep").read_text(),"old"); self.assertFalse((d/"summary.json").exists())
        self.assertEqual(self.summary("case-2")["task_id"],"case-2")

    def test_branch_collision_gets_suffix_before_author(self):
        self.git(self.wt,"branch","dispatch/case","origin/trunk")
        r=self.invoke(); self.assertEqual(r.returncode,0,r.stdout+r.stderr); self.assertEqual(self.summary("case-2")["state"],"PASS")
        self.assertEqual(self.git(self.wt,"branch","--show-current"),"dispatch/case-2")

    def test_remote_branch_collision_gets_suffix_before_author(self):
        self.git(self.primary,"branch","dispatch/case","origin/trunk"); self.git(self.primary,"push","origin","dispatch/case")
        r=self.invoke(); self.assertEqual(r.returncode,0,r.stdout+r.stderr); self.assertEqual(self.summary("case-2")["state"],"PASS")
        self.assertEqual(self.summary("case-2")["task_id_requested"],"case")

    def test_pool_cooldown_skips_opencode_but_codex_available(self):
        st={x:pools.fresh_pool() for x in pools.COOLDOWN}; st["tasks"]={}; st["opencode"].update(until=9999999999,cooled=True)
        (self.root/"pools.json").write_text(json.dumps(st))
        r=self.invoke(); self.assertEqual(r.returncode,0,r.stdout+r.stderr); self.assertNotIn("opencode",[x["tool"] for x in self.launched()])

    def test_preflight_pool_is_skipped_and_required_codex_unavailable_fails(self):
        st={x:pools.fresh_pool() for x in pools.COOLDOWN}; st["tasks"]={}; st["opencode"]["cooled"]=True
        (self.root/"pools.json").write_text(json.dumps(st)); r=self.invoke(extra=self.OPENCODE_FIRST)
        self.assertEqual(r.returncode,0,r.stdout+r.stderr); self.assertEqual(self.summary()["pool_skips"]["opencode"],"PREFLIGHT")
        st["codex"]["cooled"]=True; st["codex"]["until"]=time.time()+3600; (self.root/"pools.json").write_text(json.dumps(st)); r=self.invoke("high",task="codexdown")
        self.assertNotEqual(r.returncode,0); self.assertEqual(self.summary("codexdown")["state"],"ENVIRONMENT_ERROR")

    def test_existing_ledger_task_gets_suffix(self):
        st={x:pools.fresh_pool() for x in pools.COOLDOWN}; st["tasks"]={"case":{"pool":"codex","state":"RUNNING"}}
        (self.root/"pools.json").write_text(json.dumps(st))
        r=self.invoke("high"); self.assertEqual(r.returncode,0,r.stdout+r.stderr); self.assertEqual(self.summary("case-2")["state"],"PASS")

    def test_worktree_extra_slot_requires_flag(self):
        r=self.invoke(allow_extra=False); self.assertNotEqual(r.returncode,0)
        self.assertIn("must match <root>/<repo>/<agent>-work-N",self.summary()["error"])

    def test_trailer_required_unless_explicit_no_trailer(self):
        trailer=self.root/"trailer.txt"; trailer.write_text("Session-Attribution: commit",encoding="utf-8")
        pr_trailer=self.root/"pr-trailer.txt"; pr_trailer.write_text("Session-Attribution: PR",encoding="utf-8")
        r=self.invoke(extra=("--trailer-file",str(trailer),"--pr-trailer-file",str(pr_trailer))); self.assertEqual(r.returncode,0,r.stdout+r.stderr)
        self.assertIn("Session-Attribution: commit",self.git(self.wt,"log","-1","--format=%B"))
        gh=next(x for x in self.launched() if x["tool"]=="gh" and x["args"][:2]==["pr","create"])
        self.assertTrue(gh["args"][gh["args"].index("--body")+1].endswith("Session-Attribution: PR"))
        self.assertEqual(sum(x["tool"]=="gh" and x["args"][:2]==["pr","create"] for x in self.launched()),1)

    def test_model_lookup_and_token_fixture_from_real_formats(self):
        sample = (pathlib.Path(__file__).resolve().parent / "test_fixtures" / "codex-models.json").read_text(encoding="utf-8")
        slugs = [model["slug"] for model in json.loads(sample)["models"] if model["slug"].endswith("-luna")]
        with mock.patch.dict(os.environ, {"DISPATCH_TEST_MODE": "0", "DISPATCH_CODEX_MODEL": "bad"}), mock.patch.object(dispatch, "run", return_value=type("P", (), {"returncode": 0, "stdout": "codex\n" + json.dumps({"models": [{"slug": x} for x in slugs]})})()):
            self.assertEqual(dispatch.codex_model(), "gpt-6-luna")
        usage = (pathlib.Path(__file__).resolve().parent / "test_fixtures" / "codex-stream.jsonl").read_text(encoding="utf-8")
        self.assertGreater(dispatch.token_count(usage), 0)
        # 2026-11-29: tool output in a Codex log had a line that is valid JSON but not an object,
        # and nested keys that are not objects; counting it crashed a fix stage after its commit.
        noisy = '"quoted tool output"\n[1, 2]\n7\n{"usage": "n/a", "info": "x", "item": null}\n' + json.dumps({"info": {"tokens": "x"}})
        self.assertEqual(dispatch.token_count(noisy + "\n" + usage), dispatch.token_count(usage))

    def test_free_secret_scope_and_strict_names(self):
        (self.wt / "src").mkdir(); (self.wt / "src" / "inject_token.py").write_text("safe source", encoding="utf-8")
        self.assertFalse(dispatch.SENSITIVE.search("src/inject_token.py"))
        self.assertEqual(dispatch.secret_reason(self.wt, "prompt", "", allowed=["base.txt"]), "")
        (self.wt / ".env.local").write_text("safe", encoding="utf-8")
        self.assertTrue(dispatch.SENSITIVE.search(".env.local"))

    def ask(self, *extra, env=None, task="q1"):
        return subprocess.run([sys.executable, str(pathlib.Path(dispatch.__file__)), "ask", task, "--prompt", str(self.prompt), "--out-dir", str(self.out), *extra], capture_output=True, text=True, encoding="utf-8", env=env or self.env(), timeout=40)

    def data(self, text="plain facts\n", name="data.txt"):
        path = self.root / name; path.write_text(text, encoding="utf-8"); return str(path)

    def authors(self, task="case"):
        return [s["pool"] for s in self.summary(task)["stages"] if s.get("stage") == "author"]

    def test_ask_claude_without_files_gets_no_tools_and_is_not_told_to_seek_material(self):
        r = self.ask("--pool", "claude-haiku"); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        args = self.launched()[0]["args"]; self.assertEqual(args[args.index("--tools") + 1], "")
        folder = self.root / "f"; folder.mkdir()
        with mock.patch.object(dispatch, "execute", return_value=(0, 1, "")) as ex, mock.patch.object(dispatch, "tool_cmd", return_value=["claude"]):
            dispatch.ask_launch(mock.Mock(pool="claude-haiku", model=None, timeout=5), "write copy", [], folder, self.out)
        self.assertIn("No files are involved", ex.call_args.args[4]); self.assertNotIn("not found", ex.call_args.args[4])

    def test_ask_secret_and_sensitive_name_blocked_before_launch(self):
        r = self.ask("--pool", "opencode", "--read", self.data("password = hunter2\n"), env=self.env(OPENCODE_ASK="x"))
        self.assertEqual(json.loads(r.stdout)["state"], "BLOCKED")
        r = self.ask("--pool", "codex", "--read", self.data("A=1\n", ".env"), task="q2")
        self.assertEqual(json.loads(r.stdout)["state"], "BLOCKED"); self.assertEqual(self.launched(), [])

    def test_ask_link_in_folder_refused(self):
        folder = self.root / "data"; folder.mkdir(); (folder / "a.txt").write_text("x")
        subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(folder / "link"), str(self.wt)], check=True, capture_output=True)
        r = self.ask("--pool", "opencode", "--read", str(folder), env=self.env(OPENCODE_ASK="ok"))
        self.assertNotEqual(r.returncode, 0); self.assertIn("link", r.stdout); self.assertEqual(self.launched(), [])

    def test_ask_opencode_sees_only_copy_with_reader_agent(self):
        source = self.data()
        r = self.ask("--pool", "opencode", "--read", source, env=self.env(OPENCODE_ASK="\x1b[91manswer\x1b[0m"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        call = self.launched()[0]; self.assertIn("free-reader", call["args"])
        self.assertEqual(sorted(x.replace("\\", "/") for x in call["files"]), ["TASK.md", "input/data.txt", "opencode.json"])
        self.assertEqual((self.out / "q1" / "result.md").read_text(encoding="utf-8"), "answer")

    def test_ask_opencode_progress_lines_stay_out_of_the_answer(self):
        r = self.ask("--pool", "opencode", env=self.env(OPENCODE_ASK="> free-reader · deepseek\n\n→ Read TASK.md\n→ Read input/a.txt\nFirst line\n→ kept"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.out / "q1" / "result.md").read_text(encoding="utf-8"), "First line\n→ kept")
        r = self.ask("--pool", "opencode", env=self.env(OPENCODE_ASK="> free-reader · deepseek\n→ Read TASK.md"), task="q2")
        self.assertNotEqual(r.returncode, 0)

    def test_ask_codex_gets_material_on_stdin_with_a_limit(self):
        folder = self.root / "f"; folder.mkdir(); source = pathlib.Path(self.data("bridge facts\n"))
        args = mock.Mock(pool="codex", model="m", timeout=5)
        with mock.patch.object(dispatch, "execute", return_value=(0, 1, "")) as ex, mock.patch.object(dispatch, "tool_cmd", return_value=["codex"]), mock.patch.object(dispatch, "codex_model", return_value="m"):
            dispatch.ask_launch(args, "task", [(source, "data.txt")], folder, self.out)
            self.assertIn("bridge facts", ex.call_args.args[4]); self.assertFalse((folder / "input").exists())
            big = pathlib.Path(self.data("x" * (dispatch.ASK_STDIN_LIMIT + 1), "big.txt")); ex.reset_mock()
            with self.assertRaisesRegex(dispatch.DispatchError, "too large for codex"):
                dispatch.ask_launch(args, "task", [(big, "big.txt")], folder, self.out)
            ex.assert_not_called()

    def test_ask_opencode_rejects_unapproved_model(self):
        r = self.ask("--pool", "opencode", "--model", "opencode/paid", env=self.env(OPENCODE_ASK="x"))
        self.assertNotEqual(r.returncode, 0); self.assertEqual(self.launched(), [])

    def test_ask_codex_runs_read_only(self):
        r = self.ask("--pool", "codex", "--read", self.data(), env=self.env(REVIEW_FINAL="codex answer"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        call = [c for c in self.launched() if "exec" in c["args"]][0]; self.assertEqual(call["args"][call["args"].index("-s") + 1], "read-only")
        self.assertEqual((self.out / "q1" / "result.md").read_text(encoding="utf-8"), "codex answer")

    def test_ask_claude_haiku_read_only_and_stripped_env(self):
        r = self.ask("--pool", "claude-haiku", "--read", self.data())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        call = self.launched()[0]; args = call["args"]
        self.assertEqual(args[args.index("--model") + 1], "haiku"); self.assertEqual(args[args.index("--tools") + 1], "Read,Glob,Grep"); self.assertEqual(call["env"], [])
        self.assertEqual((self.out / "q1" / "result.md").read_text(encoding="utf-8"), "claude answer")

    def test_ask_breach_discards_answer_but_quoted_paths_are_fine(self):
        r = self.ask("--pool", "opencode", env=self.env(OPENCODE_ASK="Read C:/outside/private.txt failed"))
        self.assertEqual(json.loads(r.stdout)["state"], "BLOCKED"); self.assertFalse((self.out / "q1" / "result.md").exists())
        r = self.ask("--pool", "opencode", "--read", self.data("log said C:\\outside\\private.txt\n"), env=self.env(OPENCODE_ASK="Saw C:/outside/private.txt"), task="q2")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_ask_retry_after_failure_but_never_overwrites_pass(self):
        r = self.ask("--pool", "opencode", env=self.env(OPENCODE_MODE="fail"))
        self.assertNotEqual(r.returncode, 0); self.assertIn("exited with code 2", r.stdout)
        r = self.ask("--pool", "opencode", env=self.env(OPENCODE_ASK="first")); self.assertEqual(r.returncode, 0, r.stdout)
        r = self.ask("--pool", "opencode", env=self.env(OPENCODE_ASK="second")); self.assertEqual(r.stdout.strip(), "ERROR: task output already exists")
        self.assertEqual((self.out / "q1" / "result.md").read_text(encoding="utf-8"), "first")

    def test_ask_unavailable_pool_is_environment_error(self):
        st = {x: pools.fresh_pool() for x in pools.COOLDOWN}; st["tasks"] = {}; st["opencode"]["until"] = 10 ** 12
        (self.root / "pools.json").write_text(json.dumps(st))
        r = self.ask("--pool", "opencode", env=self.env(OPENCODE_ASK="x"))
        self.assertEqual(json.loads(r.stdout)["state"], "ENVIRONMENT_ERROR"); self.assertEqual(self.launched(), [])

    def test_ask_repo_policy_blocks_free_pool_not_codex(self):
        (self.wt / "secretdata").mkdir(); path = self.wt / "secretdata" / "a.txt"; path.write_text("x")
        args = mock.Mock(read=[str(path)], pool="opencode")
        with mock.patch.object(dispatch, "repo_policy", return_value=({"free_pool_deny": ["secretdata"]}, "k")):
            with self.assertRaisesRegex(dispatch.DispatchError, "free_pool_deny"):
                dispatch.ask_read_set(args)
            args.pool = "codex"; self.assertEqual(len(dispatch.ask_read_set(args)), 1)
        with mock.patch.object(dispatch, "repo_policy", return_value=({"no_free_pools": True}, "k")):
            args.pool = "opencode"
            with self.assertRaisesRegex(dispatch.DispatchError, "no_free_pools"):
                dispatch.ask_read_set(args)

    def test_combo_opencode_author_claude_sonnet_reviewer(self):
        r = self.invoke(extra=["--author", "opencode", "--reviewer", "claude-sonnet"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr); self.assertEqual(self.summary()["author"], "opencode"); self.assertEqual(self.authors(), ["opencode"])
        calls = self.launched(); self.assertEqual([c for c in calls if c["tool"] == "codex" and "exec" in c["args"]], []); self.assertNotIn("agy", [c["tool"] for c in calls])
        review = [c for c in calls if c["tool"] == "claude"]; self.assertEqual(len(review), 1); args = review[0]["args"]
        self.assertEqual(args[args.index("--model") + 1], "sonnet"); self.assertEqual(args[args.index("--tools") + 1], ""); self.assertEqual(review[0]["env"], [])

    def test_combo_claude_haiku_author_codex_reviewer(self):
        r = self.invoke(extra=["--author", "claude-haiku", "--reviewer", "codex"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr); self.assertEqual(self.summary()["author"], "claude-haiku")
        args = [c for c in self.launched() if c["tool"] == "claude"][0]["args"]
        self.assertEqual(args[args.index("--model") + 1], "haiku"); self.assertEqual(args[args.index("--tools") + 1], "Read,Edit,Write,Glob,Grep"); self.assertNotIn("--allowedTools", args); self.assertNotIn("Bash", " ".join(args))
        self.assertEqual(len([c for c in self.launched() if c["tool"] == "codex" and "read-only" in c["args"]]), 1)
        self.assertIn("changed" if False else "claude change", self.git(self.wt, "show", "HEAD:base.txt"))

    def test_reviewer_none_is_marked_unreviewed_and_runs_no_review(self):
        r = self.invoke(extra=["--author", "opencode", "--reviewer", "none"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr); self.assertEqual(self.summary()["state"], "PASS_UNREVIEWED")
        self.assertIn("no review: requested with --reviewer none", self.summary()["not_verified"])
        calls = self.launched(); self.assertEqual([c for c in calls if c["tool"] == "codex" and "exec" in c["args"]], []); self.assertEqual([c["tool"] for c in calls if c["tool"] == "opencode"], ["opencode"]); self.assertNotIn("claude", [c["tool"] for c in calls])

    def test_reviewer_named_failure_blocks_without_fallback(self):
        r = self.invoke(extra=["--author", "opencode", "--reviewer", "claude-sonnet"], env=self.env(STUB_REVIEW=json.dumps({"type": "result", "is_error": True, "result": "limit"})), task="c2")
        self.assertEqual(self.summary("c2")["state"], "BLOCKED")
        self.assertEqual([c for c in self.launched() if c["tool"] == "codex" and "read-only" in c["args"]], [])
        r = self.invoke(extra=["--author", "opencode", "--reviewer", "claude-sonnet"], env=self.env(STUB_REVIEW=json.dumps({"type": "result", "is_error": False, "structured_output": {"findings": [{"file": "x"}]}})), task="c3")
        self.assertEqual(self.summary("c3")["state"], "BLOCKED")

    def test_claude_reviewer_findings_trigger_fix_by_same_author(self):
        finding = json.dumps({"type": "result", "is_error": False, "structured_output": {"findings": [{"file": "base.txt", "line": 1, "severity": "high", "scenario": "bad"}]}})
        r = self.invoke(extra=["--author", "claude-haiku", "--reviewer", "claude-sonnet"], env=self.env(STUB_REVIEW=finding))
        self.assertNotEqual(r.returncode, 0); self.assertEqual(self.summary()["state"], "BLOCKED", self.summary().get("error"))
        stages = self.summary()["stages"]
        # The same single finding comes back every round: the count never grows, so all three rounds run (v4.8.0).
        self.assertEqual(sum(s.get("stage") == "review" for s in stages), 3)
        self.assertEqual([s["pool"] for s in stages if s.get("stage") == "fix"], ["claude-haiku", "claude-haiku"])
        self.assertIn("high review findings remain after round 3", self.summary()["error"])
        reviews = [c for c in self.launched() if c["tool"] == "claude" and "--json-schema" in c["args"]]
        self.assertTrue(all(pathlib.Path(c["cwd"]).resolve() != self.wt.resolve() for c in reviews))

    def finding(self, scenario, severity="medium", origin=None):
        item = {"file": "base.txt", "line": 1, "severity": severity, "scenario": scenario}
        if origin:
            item["origin"] = origin
        return item

    def review_env(self, *rounds, **extra):
        return self.env(REVIEW_SEQ=json.dumps([json.dumps({"findings": list(r)}) for r in rounds]), **extra)

    def review_prompts(self):
        return [c["prompt"] for c in self.launched() if c["tool"] == "codex" and "read-only" in c["args"]]

    def test_round_one_review_is_full_and_exhaustive(self):
        r = self.invoke("high")
        self.assertEqual(self.summary()["state"], "PASS", self.summary().get("error"))
        self.assertIn("only full review", self.review_prompts()[0])
        schema = json.loads((self.out / "case" / "review.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(schema["properties"]["findings"]["items"]["properties"]["severity"]["enum"], ["high", "medium", "low"])

    def test_second_round_only_verifies_prior_findings(self):
        r = self.invoke("high", env=self.review_env([self.finding("edge case")], []))
        self.assertEqual(self.summary()["state"], "PASS", self.summary().get("error"))
        second = self.review_prompts()[1]
        self.assertIn("verification round", second)
        self.assertIn("Previous findings:", second)
        self.assertIn("Fix diff", second)
        self.assertEqual([s["mode"] for s in self.summary()["stages"] if s.get("stage") == "review"], ["full", "verify"])

    def test_review_stops_when_findings_grow(self):
        r = self.invoke("high", env=self.review_env([self.finding("first")], [self.finding("first", origin="unfixed"), self.finding("second", severity="high", origin="new")]))
        summary = self.summary()
        self.assertEqual(summary["state"], "BLOCKED")
        self.assertIn("high review findings remain after round 2", summary["error"])
        self.assertEqual(sum(s.get("stage") == "review" for s in summary["stages"]), 2)
        self.assertEqual(sum(s.get("stage") == "fix" for s in summary["stages"]), 1)

    def test_review_equal_count_continues_to_round_three(self):
        # v4.7 stopped here after two rounds; three replayed runs of this shape later passed (audit 2026-11-13).
        r = self.invoke("high", env=self.review_env([self.finding("first")], [self.finding("second", origin="fix")], []))
        summary = self.summary()
        self.assertEqual(summary["state"], "PASS", summary.get("error"))
        self.assertEqual(sum(s.get("stage") == "review" for s in summary["stages"]), 3)
        self.assertEqual(sum(s.get("stage") == "fix" for s in summary["stages"]), 2)

    def test_review_converging_reaches_round_three(self):
        r = self.invoke("high", env=self.review_env([self.finding("first"), self.finding("second")], [self.finding("first", origin="unfixed")], []))
        self.assertEqual(self.summary()["state"], "PASS", self.summary().get("error"))
        self.assertEqual(sum(s.get("stage") == "review" for s in self.summary()["stages"]), 3)

    def test_review_shrinking_findings_reach_three_rounds(self):
        r = self.invoke("high", env=self.review_env([self.finding("a"), self.finding("b"), self.finding("c")], [self.finding("a", origin="unfixed"), self.finding("b", origin="unfixed")], [self.finding("a", origin="unfixed")]))
        # v4.13.0: a medium left after the last round keeps the finished work; it is listed, not discarded.
        s = self.summary()
        self.assertEqual((r.returncode, s["state"]), (0, "PASS_WITH_FINDINGS"), s.get("error"))
        self.assertEqual([f["scenario"] for f in s["open_findings"]], ["a"])
        comment = next(x["args"] for x in self.launched() if x["tool"] == "gh" and x["args"][:2] == ["pr", "comment"])
        self.assertIn("(medium) a", comment[-1])
        self.assertEqual(json.loads(r.stdout.strip().splitlines()[-1])["open_findings"], 1)

    def test_new_medium_in_a_verify_round_is_kept_open_without_another_round(self):
        r = self.invoke("high", env=self.review_env([self.finding("first")], [self.finding("second", origin="new")]))
        s = self.summary()
        self.assertEqual(s["state"], "PASS_WITH_FINDINGS", s.get("error"))
        self.assertEqual(sum(x.get("stage") == "fix" for x in s["stages"]), 1)
        self.assertEqual([f["scenario"] for f in s["open_findings"]], ["second"])

    def test_author_that_disputes_a_finding_leaves_it_open(self):
        for severity, state in (("medium", "PASS_WITH_FINDINGS"), ("high", "BLOCKED")):
            r = self.invoke("high", task=severity, env=self.review_env([self.finding("first", severity=severity)], CODEX_FIX_MODE="noop"))
            s = self.summary(severity)
            self.assertEqual(s["state"], state, s.get("error"))
            self.assertIn("The finding is wrong.", json.dumps(s["stages"]))
            self.git(self.wt, "switch", "-q", "--detach", "origin/trunk")

    def test_unknown_severity_is_rejected(self):
        bad = {"findings": [{"file": "base.txt", "line": 1, "severity": "critical", "scenario": "x"}]}
        r = self.invoke("high", env=self.env(REVIEW_FINAL=json.dumps(bad)))
        self.assertEqual(self.summary()["state"], "BLOCKED")

    def test_low_only_findings_in_verify_round_pass(self):
        r = self.invoke("high", env=self.review_env([self.finding("first")], [self.finding("minor", severity="low", origin="new")]))
        self.assertEqual(self.summary()["state"], "PASS", self.summary().get("error"))

    def test_final_max_refused_with_non_codex_reviewer(self):
        r = self.invoke(extra=["--author", "opencode", "--reviewer", "claude-sonnet", "--final-max"])
        self.assertNotEqual(r.returncode, 0); self.assertIn("--final-max", self.summary()["error"]); self.assertEqual(self.launched(), [])

    def test_author_plan_rules(self):
        self.assertEqual(dispatch.author_plan("low", [], None, {}), ["codex"])  # v4.8.0: OpenCode only when named
        self.assertEqual(dispatch.author_plan("low", ["opencode", "codex"], None, {}), ["opencode", "codex"])
        self.assertEqual(dispatch.author_plan("high", [], None, {}), ["codex"])
        self.assertEqual(dispatch.author_plan("high", ["claude-haiku"], "codex", {}), ["claude-haiku"])
        for requested, reviewer in ((["opencode"], "codex"), (["claude-haiku", "opencode"], None), (["opencode"], None)):
            with self.assertRaisesRegex(dispatch.DispatchError, "no_free_pools"):
                dispatch.author_plan("high", requested, reviewer, {"no_free_pools": True})
        self.assertEqual(dispatch.author_plan("high", ["claude-haiku"], "claude-sonnet", {"no_free_pools": True}), ["claude-haiku"])

    # --- v4.8.0 baseline check (2b) ---
    def test_baseline_red_stops_before_any_author(self):
        r = self.invoke(accept="python -c \"import sys; print('AssertionError: red before the change'); sys.exit(1)\"")
        self.assertNotEqual(r.returncode, 0)
        s = self.summary()
        self.assertEqual(s["state"], "BASELINE_FAILED", s.get("error"))
        self.assertIn("fails on the unchanged base (exit 1)", s["error"])
        self.assertTrue(s["accept_log"].endswith("accept_baseline.log")); self.assertTrue(pathlib.Path(s["accept_log"]).is_file())
        self.assertEqual([c["tool"] for c in self.launched() if c["tool"] in ("codex", "opencode", "claude")], [])
        self.assertEqual([x["stage"] for x in s["stages"]], ["accept_baseline"])
        self.assertEqual(self.git(self.wt, "status", "--porcelain"), "")

    def test_baseline_that_writes_files_is_refused_and_slot_reset(self):
        r = self.invoke(accept="python -c \"import pathlib; pathlib.Path('junk.txt').write_text('x')\"")
        s = self.summary()
        self.assertEqual(s["state"], "BASELINE_FAILED", s.get("error"))
        self.assertIn("changes worktree files on the unchanged base", s["error"])
        self.assertEqual(self.git(self.wt, "status", "--porcelain", "--untracked-files=all"), "")
        self.assertEqual([c for c in self.launched() if c["tool"] in ("codex", "opencode", "claude")], [])

    def test_baseline_misconfigured_command_is_baseline_failed(self):
        r = self.invoke(accept="python -c \"import sys; print('no tests ran in 0.00s'); sys.exit(5)\"")
        s = self.summary()
        self.assertEqual(s["state"], "BASELINE_FAILED", s.get("error"))
        self.assertIn("does not run on the unchanged base", s["error"])
        self.assertEqual([c for c in self.launched() if c["tool"] in ("codex", "opencode", "claude")], [])

    def test_baseline_environment_error_stays_environment_error(self):
        r = self.invoke(accept="python -c \"import sys; print('PermissionError: [WinError 32] in use'); sys.exit(1)\"")
        s = self.summary()
        self.assertEqual(s["state"], "ENVIRONMENT_ERROR", s.get("error"))
        self.assertTrue((self.out / "case" / "accept_baseline_retry.log").exists())

    def test_baseline_green_runs_first_then_the_normal_flow(self):
        r = self.invoke("high")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        stages = self.summary()["stages"]
        self.assertEqual(stages[0]["stage"], "accept_baseline"); self.assertEqual(stages[0]["result"], "OK")
        self.assertLess(0, [x.get("stage") for x in stages].index("author"))

    # --- v4.8.0 default author (2d) ---
    def test_low_lane_without_author_never_launches_opencode(self):
        r = self.invoke("low")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.summary()["author"], "codex")
        self.assertNotIn("opencode", [c["tool"] for c in self.launched()])

    # --- v4.8.0 runs.jsonl (2f) ---
    def runs(self):
        path = self.root / "runs.jsonl"
        return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def test_every_run_and_ask_appends_one_line_to_runs_log(self):
        r = self.invoke("high", env=self.review_env([self.finding("first")], []))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        [line] = self.runs()
        self.assertEqual((line["state"], line["mode"], line["version"], line["task_id"], line["rounds"], line["reason"]), ("PASS", "run", dispatch.VERSION, "case", 2, ""))
        self.assertEqual(line["author"], "codex"); self.assertGreater(line["seconds"], 0); self.assertIsInstance(line["tokens"], int)
        self.git(self.wt, "switch", "--detach", "origin/trunk")
        self.invoke(task="red", accept="python -c \"import sys; sys.exit(1)\"")
        self.assertEqual(self.runs()[-1]["state"], "BASELINE_FAILED"); self.assertIn("unchanged base", self.runs()[-1]["reason"])
        self.ask("--pool", "opencode", "--read", self.data(), env=self.env(OPENCODE_ASK="x"))
        self.assertEqual((self.runs()[-1]["mode"], self.runs()[-1]["state"]), ("ask", "PASS"))
        self.assertEqual(len(self.runs()), 3)

    def test_runs_log_failure_does_not_change_the_result(self):
        r = self.invoke("high", env=dict(self.env(), DISPATCH_RUNS_LOG=str(self.root)))  # a folder: the append fails
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        s = self.summary()
        self.assertEqual(s["state"], "PASS")
        self.assertTrue(any(x.startswith("runs.jsonl not written") for x in s["not_verified"]))

    def test_author_flag_uses_only_named_author_and_no_fallback(self):
        r = self.invoke(extra=["--author", "opencode"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr); self.assertEqual(self.summary()["author"], "opencode"); self.assertEqual(self.authors(), ["opencode"])
        r = self.invoke(extra=["--author", "opencode"], env=self.env(OPENCODE_MODE="fail"), task="c2")
        self.assertNotEqual(r.returncode, 0); self.assertEqual(self.summary("c2")["author"], None); self.assertEqual(self.authors("c2"), ["opencode"])

    def test_author_flag_unavailable_pool_does_not_fall_back(self):
        st = {x: pools.fresh_pool() for x in pools.COOLDOWN}; st["tasks"] = {}; st["opencode"]["until"] = 10 ** 12
        (self.root / "pools.json").write_text(json.dumps(st))
        r = self.invoke(extra=["--author", "opencode"]); self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.summary()["state"], "ENVIRONMENT_ERROR"); self.assertEqual([c for c in self.launched() if "exec" in c["args"]], [])

    def test_worktree_slot_accepts_any_worker_and_either_repo_spelling(self):
        self.git(self.primary, "remote", "set-url", "origin", "https://github.com/x/li-lab.git")
        root = self.root / "slots"; ok = root / "primary" / "agy-work-1"; ok2 = root / "li_lab" / "opencode-work-2"; ok3 = root / "li-lab" / "claude-work-1"; bad = root / "other" / "agy-work-1"; bad2 = root / "li-lab" / "tang-work-1"
        for path in (ok, ok2, ok3, bad, bad2):
            path.parent.mkdir(parents=True, exist_ok=True); self.git(self.primary, "worktree", "add", "--detach", str(path), "HEAD")
        for good in (ok, ok2, ok3):
            self.assertTrue(dispatch.worktree_slot_ok(good.resolve(), root.resolve()), good)
        for wrong in (bad, bad2):
            self.assertFalse(dispatch.worktree_slot_ok(wrong.resolve(), root.resolve()), wrong)

    def test_preflight_failure_does_not_burn_task_id(self):
        r = self.invoke(allow_extra=False); self.assertNotEqual(r.returncode, 0)
        self.assertIn("must match", r.stdout); self.assertTrue(self.summary()["preflight_only"])
        r = self.invoke(); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("preflight_only", self.summary())
        r = self.invoke(); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.summary("case-2")["task_id_requested"], "case")

    def test_early_failure_keeps_earlier_run_summary(self):
        r = self.invoke(); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        before = (self.out / "case" / "summary.json").read_bytes() if (self.out / "case" / "summary.json").exists() else None
        self.assertIsNotNone(before)
        r = self.invoke(allow_extra=False); self.assertNotEqual(r.returncode, 0)
        self.assertEqual((self.out / "case" / "summary.json").read_bytes(), before)
        last = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertIsNone(last["summary"]); self.assertEqual(last["task_id"], "case")

    def test_failure_after_start_still_keeps_task_id(self):
        r = self.invoke(env=self.env(OPENCODE_MODE="fail", CODEX_MODE="fail"), extra=["--author", "opencode", "--author", "codex"]); self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("preflight_only", self.summary())
        r = self.invoke(); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.summary("case-2")["task_id_requested"], "case")

    def test_agy_is_usable_as_ask_author_and_reviewer(self):
        # Official FAQ + Additional Terms section 6 (checked 2026-12-19): the unmodified `agy -p` may be called as a tool or subagent.
        for pool in (dispatch.AUTHORS, dispatch.REVIEWERS):
            self.assertIn("agy", pool)
        self.assertNotIn("agy", dispatch.FREE_POOLS); self.assertIn("agy", dispatch.EXTERNAL_POOLS)
        with mock.patch.dict(os.environ, {"DISPATCH_AGY": str(self.agy)}):
            self.assertTrue(dispatch.resolve_tool("agy", "DISPATCH_AGY"))
            cmd = dispatch.agy_cmd("plan", "x")
        self.assertNotIn("--dangerously-skip-permissions", cmd); self.assertIn("--model", cmd)
        r = self.ask("--pool", "agy"); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        call = [c for c in self.launched() if c["tool"] == "agy"][0]
        self.assertEqual(call["args"][call["args"].index("--mode") + 1], "plan"); self.assertEqual((self.out / "q1" / "result.md").read_text(encoding="utf-8"), "agy answer")
        with self.assertRaisesRegex(dispatch.DispatchError, "no_free_pools"):
            dispatch.author_plan("high", ["agy"], None, {"no_free_pools": True})  # repo policy still keeps data away from Google
        self.assertIn("is permitted under our Terms of Service", (ROOT / "references/agy.md").read_text(encoding="utf-8"))
    def test_agy_author_and_agy_reviewer_run_a_full_dispatch(self):
        r = self.invoke(extra=["--author", "agy", "--reviewer", "agy"]); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        modes = [c["args"][c["args"].index("--mode") + 1] for c in self.launched() if c["tool"] == "agy"]
        self.assertEqual(modes, ["accept-edits", "plan"]); self.assertEqual(self.authors(), ["agy"])
        author_call = [c for c in self.launched() if c["tool"] == "agy"][0]
        self.assertIn(".git/", json.dumps(author_call["settings"]["permissions"]["deny"]))
    def test_author_prompt_tells_codex_the_runner_owns_git_and_acceptance(self):
        # 2026-12-19 audit: repo rules made authors run git in a sandbox that cannot write .git; they also re-ran long suites.
        r = self.invoke(extra=self.OPENCODE_FIRST[2:]); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        prompt = [c for c in self.launched() if c["tool"] == "codex" and "read-only" not in c["args"] and "prompt" in c][0]["prompt"]
        self.assertIn("the runner owns git", prompt); self.assertIn("Do not run git fetch", prompt); self.assertIn("quick tests", prompt)
    def test_codex_usage_limit_is_recorded_with_the_real_reset_time(self):
        now = time.mktime((2026, 12, 8, 4, 0, 0, 0, 0, -1))
        self.assertEqual(time.localtime(dispatch.quota_reset_epoch("try again at 6:17 AM.", now))[3:5], (6, 17))
        self.assertEqual(time.localtime(dispatch.quota_reset_epoch("try again at 3:05 AM", now))[2:5], (9, 3, 5))  # already past today: tomorrow
        self.assertEqual(time.localtime(dispatch.quota_reset_epoch("try again at 12:30 PM", now))[3], 12)
        self.assertEqual(time.localtime(dispatch.quota_reset_epoch("try again at Dec 31st, 2026 2:57 AM.", now))[:5], (2026, 12, 31, 2, 57))  # wording seen 2026-12-30
        self.assertIsNone(dispatch.quota_reset_epoch("no time here", now))
        with mock.patch.object(dispatch, "run") as r:
            self.assertFalse(dispatch.note_codex_quota("all fine")); r.assert_not_called()
            self.assertTrue(dispatch.note_codex_quota("You've hit your usage limit. try again at 6:17 AM."))
            self.assertIn("fail", r.call_args.args[0]); self.assertIn("--until", r.call_args.args[0])
    def test_pools_fail_until_sets_cooldown_and_expiry_leaves_preflight_that_run_accepts(self):
        state = self.root / "p-until.json"; old = (pools.STATE, pools.LOCK)
        try:
            pools.STATE, pools.LOCK = str(state), str(state) + ".lock"
            soon = int(time.time()) + 600
            self.assertEqual(pools.main(["fail", "codex", "usage", "limit", "--until", str(soon)]), 0)
            v = json.loads(state.read_text(encoding="utf-8"))["codex"]; self.assertEqual(v["until"], soon); self.assertTrue(v["cooled"])
            v["until"] = time.time() - 1; state.write_text(json.dumps({"codex": v, "opencode": pools.fresh_pool(), "tasks": {}}), encoding="utf-8")
        finally:
            pools.STATE, pools.LOCK = old
        env = self.env(); env["DISPATCH_POOLS_STATE"] = str(state)
        r = self.invoke(env=env); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)  # PREFLIGHT: the run goes ahead as the live check
        self.assertFalse(json.loads(state.read_text(encoding="utf-8"))["codex"]["cooled"])  # and its success clears the cooldown
    def test_agy_event_never_passes_empty_or_denied_runs(self):
        for out in ('{"status":"SUCCESS","response":""}', '{"status":"SUCCESS","response":"x","denied_actions":[{"a":1}]}', '{"status":"ERROR","response":"x"}', "no json"):
            with self.assertRaises(dispatch.DispatchError):
                dispatch.agy_text(out)
        self.assertEqual(dispatch.agy_text('noise\n{"status":"SUCCESS","response":"ok"}'), "ok")
        self.assertEqual(dispatch.agy_json_object('```json\n{"findings": []}\n```'), {"findings": []})

    def test_unpublished_content_policy_is_documented(self):
        skill=(ROOT/"SKILL.md").read_text(encoding="utf-8"); review=(ROOT/"references/review.md").read_text(encoding="utf-8")
        self.assertIn("unpublished",skill.lower()); self.assertIn("no_free_pools",skill); self.assertIn("Owner-accepted risk (2026-11-05)",review)

    def pr_body(self):
        gh = next(x for x in self.launched() if x["tool"] == "gh" and x["args"][:2] == ["pr", "create"])
        return gh["args"][gh["args"].index("--body") + 1]

    def two_slots(self):
        """Two claude slots of the primary checkout, under the same worktrees root the tests use."""
        slots = [self.wt.parent / "primary" / "claude-work-1", self.wt.parent / "primary" / "claude-work-2"]
        for slot in slots:
            slot.parent.mkdir(exist_ok=True)
            self.git(self.primary, "worktree", "add", "--detach", str(slot), "origin/trunk")
        return slots

    def test_body_file_is_optional_and_defaults_to_task_and_prompt(self):
        r = self.invoke(body=False); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Dispatched task `case`", self.pr_body()); self.assertIn("Edit base.txt as requested.", self.pr_body())

    def test_trailers_default_from_repos_json(self):
        repos = self.root / "repos-default.json"
        repos.write_text(json.dumps({"*": {"trailer": "Session-Attribution: commit-default", "pr_trailer": "Session-Attribution: PR-default"}}), encoding="utf-8")
        r = self.invoke(default_trailers=True, env=self.env(DISPATCH_REPOS_FILE=str(repos))); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Session-Attribution: commit-default", self.git(self.wt, "log", "-1", "--format=%B"))
        self.assertTrue(self.pr_body().endswith("Session-Attribution: PR-default"))

    def test_missing_trailers_without_defaults_is_refused(self):
        repos = self.root / "repos-empty.json"; repos.write_text("{}", encoding="utf-8")
        r = self.invoke(default_trailers=True, env=self.env(DISPATCH_REPOS_FILE=str(repos))); self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.summary()["error"], "provide --trailer-file and --pr-trailer-file, set trailer and pr_trailer in repos.json, or explicitly pass --no-trailer")
        self.assertEqual(self.launched(), [])

    def test_repo_entry_overrides_star_defaults(self):
        repos = self.root / "repos-override.json"
        repos.write_text(json.dumps({"*": {"trailer": "T", "pr_trailer": "P", "no_pr": True}, "github.com/x/y": {"pr_trailer": "R"}}), encoding="utf-8")
        with mock.patch.dict(os.environ, {"DISPATCH_REPOS_FILE": str(repos)}):
            with mock.patch.object(dispatch, "remote_url", return_value="https://github.com/X/y.git"):
                self.assertEqual(dispatch.repo_policy(self.wt), ({"trailer": "T", "pr_trailer": "R", "no_pr": True}, "github.com/x/y"))
            with mock.patch.object(dispatch, "remote_url", return_value="https://github.com/other/repo.git"):
                self.assertEqual(dispatch.repo_policy(self.wt), ({"trailer": "T", "pr_trailer": "P", "no_pr": True}, "github.com/other/repo"))

    def test_wt_auto_picks_free_claude_slot(self):
        slots = self.two_slots()
        env = self.env(); env["STUB_WT"] = env["DISPATCH_STUB_WT"] = str(slots[0])
        r = self.invoke(wt="auto", extra=("--repo", str(self.primary)), allow_extra=False, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(self.summary()["slot"].endswith("claude-work-1"))

    def test_wt_auto_skips_dirty_and_locked_slots(self):
        slots = self.two_slots()
        env = self.env(); env["STUB_WT"] = env["DISPATCH_STUB_WT"] = str(slots[1])
        (slots[0] / "untracked.txt").write_text("dirty", encoding="utf-8")
        r = self.invoke(wt="auto", extra=("--repo", str(self.primary)), allow_extra=False, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(self.summary()["slot"].endswith("claude-work-2"))
        self.assertIn("claude-work-1", self.summary()["slot_skipped"])
        # second case: slot 2 is held by another run and slot 1 is still dirty
        with mock.patch.dict(os.environ, {"DISPATCH_TMP_ROOT": str(self.tmproot)}):
            self.assertTrue(dispatch.acquire_slot(slots[1], "other"))
        r = self.invoke(wt="auto", extra=("--repo", str(self.primary)), allow_extra=False, env=env, task="case2"); self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.summary("case2")["state"], "ENVIRONMENT_ERROR")
        self.assertIn("no free slot", self.summary("case2")["error"]); self.assertIn("in use by task other", self.summary("case2")["error"])

    def test_wt_auto_falls_back_to_codex_slot(self):
        slots = self.two_slots()
        codex = slots[0].parent / "codex-work-1"
        self.git(self.primary, "worktree", "add", "--detach", str(codex), "HEAD")
        (slots[0] / "untracked.txt").write_text("dirty", encoding="utf-8")
        (slots[1] / "untracked.txt").write_text("dirty", encoding="utf-8")
        env = self.env(); env["STUB_WT"] = env["DISPATCH_STUB_WT"] = str(codex)
        r = self.invoke(wt="auto", extra=("--repo", str(self.primary)), allow_extra=False, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(self.summary()["slot"].endswith("codex-work-1"))
        self.assertIn("untracked", self.summary()["slot_skipped"]["claude-work-1"])

    def test_explicit_slot_in_use_is_refused_and_lock_is_released_after_run(self):
        with mock.patch.dict(os.environ, {"DISPATCH_TMP_ROOT": str(self.tmproot)}):
            self.assertTrue(dispatch.acquire_slot(self.wt, "other"))
            lock = dispatch.slot_lock_path(self.wt)
        self.assertTrue(lock.exists())
        r = self.invoke(); self.assertNotEqual(r.returncode, 0); self.assertIn("in use by task other", r.stdout)
        self.assertEqual(self.launched(), [])
        with mock.patch.dict(os.environ, {"DISPATCH_TMP_ROOT": str(self.tmproot)}):
            dispatch.release_slot(self.wt)
        r = self.invoke(); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(lock.exists())

    def test_stale_slot_lock_is_taken_over(self):
        with mock.patch.dict(os.environ, {"DISPATCH_TMP_ROOT": str(self.tmproot)}):
            self.assertTrue(dispatch.acquire_slot(self.wt, "dead"))
            lock = dispatch.slot_lock_path(self.wt)
        old = time.time() - 7 * 3600; os.utime(lock, (old, old))
        r = self.invoke(); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(lock.exists())

    def test_reused_task_id_gets_suffix(self):
        r = self.invoke(); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.invoke(); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(r.stdout.strip().splitlines()[-1])["task_id"], "case-2")
        self.assertTrue((self.out / "case-2").is_dir()); self.assertEqual(self.git(self.wt, "branch", "--show-current"), "dispatch/case-2")
        self.assertEqual(self.summary("case-2")["task_id_requested"], "case")

    def test_leftover_temp_folder_does_not_block_the_run(self):
        (self.tmproot / "case").mkdir(parents=True)
        r = self.invoke(); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.summary("case-2")["task_id"], "case-2"); self.assertTrue((self.tmproot / "case").is_dir())


ROOT = pathlib.Path(__file__).resolve().parent
if __name__ == "__main__":
    unittest.main(verbosity=2)
