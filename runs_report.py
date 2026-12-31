"""Dispatch delivery report from runs.jsonl. Splits read-only `ask` from code-writing `run`, and follows retries by seeded_from (rows before 2026-12-05 have none: UNKNOWN).
Source: 2026-12-05 dispatch repair plan (the old pass rate mixed 21 ask runs into 134 run runs).
Usage: python runs_report.py [--since 2026-11-28]"""
import argparse, collections, json, pathlib
ROOT = pathlib.Path(__file__).parent
def load(since, path=None, version=None):
    rows = [json.loads(l) for l in (path or ROOT / "runs.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    return [r for r in rows if r["time"] >= since and (not version or r.get("version") == version)]
def report(rows):
    out = {}
    for mode in ("ask", "run"):
        rs = [r for r in rows if r["mode"] == mode and not r.get("preflight_only")] if mode == "run" else [r for r in rows if r["mode"] == mode]
        n = len(rs)
        out[mode] = {"n": n, "pass": sum(r["state"] in ("PASS", "PASS_UNREVIEWED", "PASS_WITH_FINDINGS") for r in rs), "states": dict(collections.Counter(r["state"] for r in rs)),
                     "hours": round(sum(r["seconds"] for r in rs) / 3600, 1), "hours_not_pass": round(sum(r["seconds"] for r in rs if r["state"] not in ("PASS", "PASS_UNREVIEWED", "PASS_WITH_FINDINGS")) / 3600, 1)}
    runs = [r for r in rows if r["mode"] == "run"]
    linked = [r for r in runs if r.get("seeded_from")]
    out["retries_linked"] = len(linked)
    out["retries_unknown"] = "UNKNOWN for rows without seeded_from (before 2026-12-05)"
    out["run_tokens_unknown_rows"] = sum(1 for r in runs if not r.get("tokens"))
    return out
if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--since", default="2026-11-28"); ap.add_argument("--version", help="only rows written by this dispatch version, e.g. 4.9.0"); a = ap.parse_args()
    print(json.dumps(report(load(a.since, version=a.version)), ensure_ascii=False, indent=1))
