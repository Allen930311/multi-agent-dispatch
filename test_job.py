"""job.py: a write job that stops after a status message and changes no file is nudged, then recorded NO_CHANGE, never DONE (2026-12-19)."""
import json, os, pathlib, subprocess, sys, tempfile, types, unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import job

TMP = pathlib.Path(os.environ.get("DISPATCH_TEST_TMP", str(pathlib.Path.home() / "worktrees" / "_tmp" / "dispatch-tests")))
STUB = '''import json,os,pathlib,sys
args=sys.argv[1:]; prompt=sys.stdin.read(); root=pathlib.Path(os.environ["JOB_STUB_DIR"]); log=root/"calls.jsonl"
log.open("a",encoding="utf-8").write(json.dumps({"args":args,"prompt":prompt[:80]})+"\\n")
resumed="resume" in args; edits=os.environ.get("JOB_STUB_EDIT_ON_RESUME")=="1"
cwd=args[args.index("-C")+1]
half=os.environ.get("JOB_STUB_HALF")
if half: pathlib.Path(cwd,"changed.txt").open("a").write("x")
if resumed and edits: pathlib.Path(cwd,"changed.txt").write_text("x",encoding="utf-8")
print(json.dumps({"type":"thread.started","thread_id":"t1"}))
print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":("DONE" if half=="done" and resumed else "UNFINISHED: tests") if half else "next I will search"}}))
print(json.dumps({"type":"turn.completed","usage":{"input_tokens":10,"output_tokens":2}}))
'''

class JobTest(unittest.TestCase):
    def setUp(self):
        TMP.mkdir(parents=True, exist_ok=True)
        self.root = pathlib.Path(tempfile.mkdtemp(dir=TMP, prefix="job-"))
        self.repo = self.root / "repo"; self.repo.mkdir()
        for c in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
            subprocess.run(["git", "-C", str(self.repo), *c], check=True)
        (self.repo / "a.txt").write_text("a", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "a.txt"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-qm", "base"], check=True)
        (self.root / "stub.py").write_text(STUB, encoding="utf-8")
        (self.root / "codex.cmd").write_text('@"%s" "%s" %%*\r\n' % (sys.executable, self.root / "stub.py"), encoding="utf-8")
        self.prompt = self.root / "prompt.md"; self.prompt.write_text("do it", encoding="utf-8")
        self.old = (job.JOBS, job.LEDGER, os.environ.get("PATH"), os.environ.get("JOB_STUB_DIR"))
        job.JOBS = self.root / "jobs"; job.LEDGER = job.JOBS / "jobs.jsonl"
        os.environ["PATH"] = str(self.root) + os.pathsep + os.environ["PATH"]; os.environ["JOB_STUB_DIR"] = str(self.root)
    def tearDown(self):
        job.JOBS, job.LEDGER = self.old[0], self.old[1]; os.environ["PATH"] = self.old[2]
        os.environ.pop("JOB_STUB_EDIT_ON_RESUME", None); os.environ.pop("JOB_STUB_HALF", None)
        import shutil; shutil.rmtree(self.root, ignore_errors=True)
    def args(self, sandbox="workspace-write"):
        return types.SimpleNamespace(name="j", cwd=str(self.repo), prompt=str(self.prompt), model=None, sandbox=sandbox, effort="medium", full_access=False, idle=60, max_minutes=5)
    def calls(self):
        return [json.loads(x) for x in (self.root / "calls.jsonl").read_text(encoding="utf-8").splitlines()]
    def test_no_edit_after_nudges_is_no_change(self):
        self.assertEqual(job.run(self.args()), 1)
        rec = json.loads(job.LEDGER.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(rec["status"], "NO_CHANGE"); self.assertEqual(rec["nudges"], 2)
        self.assertEqual(len(self.calls()), 3); self.assertIn("resume", self.calls()[1]["args"])
    def test_edit_after_a_nudge_is_done(self):
        os.environ["JOB_STUB_EDIT_ON_RESUME"] = "1"
        self.assertEqual(job.run(self.args()), 0)
        rec = json.loads(job.LEDGER.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(rec["status"], "DONE"); self.assertEqual(rec["nudges"], 1); self.assertEqual(len(self.calls()), 2)
    def test_half_done_work_is_continued(self):
        for half, status, nudges in (("done", "DONE", 1), ("never", "UNFINISHED", job.MAX_NUDGES)):
            os.environ["JOB_STUB_HALF"] = half
            job.run(self.args())
            rec = json.loads(job.LEDGER.read_text(encoding="utf-8").splitlines()[-1])
            self.assertEqual((rec["status"], rec["nudges"]), (status, nudges))
    def test_says_unfinished(self):
        for text, want in (("all good\nDONE", False), ("UNFINISHED: tests", True), ("**UNFINISHED: none**", False), ("\u5c1a\u672a\u5b8c\u6210\u6e2c\u8a66", True),
                           ("The old parser was not finished; I completed it.\nDONE", False), ("Added the parser and its tests.", False), ("", False)):
            self.assertEqual(job.says_unfinished(text), want, text)
    def test_read_only_job_is_never_nudged(self):
        self.assertEqual(job.run(self.args("read-only")), 0)
        self.assertEqual(len(self.calls()), 1)
if __name__ == "__main__":
    unittest.main()
