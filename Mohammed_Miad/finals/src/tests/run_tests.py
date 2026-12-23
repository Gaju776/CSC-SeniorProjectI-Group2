"""Runs tests T1, T2, T3, the Section 9.2 feasibility check, and the Q1 benchmark.

Usage (from the project folder):   python tests/run_tests.py
Writes raw evidence to evidence/ and exits non-zero if any test fails.
"""
import json
import os
import platform
import sqlite3
import statistics
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
import pipeline as p  # noqa: E402

EVID = os.path.join(ROOT, "evidence")
os.makedirs(EVID, exist_ok=True)
SETTINGS = {"cleaning_version": "clean-0.3", "model": "model-a", "prompt_version": "extract-v1"}
results = {}
log_lines = []


def log(msg):
    print(msg)
    log_lines.append(msg)


def fresh_db(name):
    path = os.path.join(EVID, name)
    if os.path.exists(path):
        os.remove(path)
    return p.connect(path)


def revision():
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                                       stderr=subprocess.DEVNULL).decode().strip()
    except Exception:
        return "not a git checkout"


def check(name, cond, detail):
    results[name] = {"pass": bool(cond), "detail": detail}
    log(f"{'PASS' if cond else 'FAIL'}  {name}: {detail}")


# ------------------------------------------------------------- T1 normal run
log("== T1 normal run: one document, all four steps, then search ==")
conn = fresh_db("t1.sqlite")
fx = p.make_fixture(n=1)
p.run_pipeline(conn, fx, SETTINGS, "t1-run", log=log)
hits = p.search(conn, '"effect"')
log("search result: " + json.dumps(hits, indent=2))
counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
          for t in ("document_version", "cleaned_text", "ai_output", "index_entry")}
ok = (counts == {"document_version": 1, "cleaned_text": 1, "ai_output": 1, "index_entry": 1}
      and len(hits) == 1 and hits[0]["document_version"] == "rev-1001"
      and hits[0]["fields_identity"] == "D1/rev-1001/clean-0.3/model-a/extract-v1"
      and hits[0]["fields"]["effective_dates"] == ["2025-07-01"])
check("T1", ok, f"record counts {counts}; one search hit naming rev-1001 and its model/prompt")
json.dump({"counts": counts, "search": hits}, open(os.path.join(EVID, "t1_result.json"), "w"), indent=2)

# ------------------------------------------------------------- T2 crash after 50, retry
log("\n== T2 crash and retry (C1): clean step stops after item 50, then is retried ==")
conn.close()
conn = fresh_db("t2.sqlite")
fx = p.make_fixture(n=100)
versions = [(d["doc_id"], d["version_id"]) for d in fx]
p.collect(conn, fx)
try:
    p.clean(conn, versions, "clean-0.3", stop_after=50)
except p.InjectedCrash as e:
    log(f"clean attempt 1 failed as injected: {e}")
before = dict(conn.execute("SELECT status, COUNT(*) FROM cleaned_text GROUP BY status").fetchall())
log(f"before retry: {before}")
p.clean(conn, versions, "clean-0.3")            # the retry
after = dict(conn.execute("SELECT status, COUNT(*) FROM cleaned_text GROUP BY status").fetchall())
dups = conn.execute("SELECT text_identity, COUNT(*) FROM cleaned_text GROUP BY text_identity HAVING COUNT(*)>1").fetchall()
ids = {r[0] for r in conn.execute("SELECT text_identity FROM cleaned_text")}
expected = {f"D{i}/rev-1001/clean-0.3" for i in range(1, 101)}
missing = sorted(expected - ids)
log(f"after retry: {after}; duplicate identities: {len(dups)}; missing identities: {len(missing)}")
ok = (before.get("complete") == 50 and before.get("pending", 0) <= 1
      and after == {"complete": 100} and not dups and not missing)
check("T2", ok, f"before {before}, after {after}, duplicates {len(dups)}, missing {len(missing)}")
json.dump({"before_retry": before, "after_retry": after, "duplicates": dups, "missing": missing,
           "identities_after": sorted(ids)}, open(os.path.join(EVID, "t2_result.json"), "w"), indent=2)

# ------------------------------------------------------------- T3 timeout and mixed-version retry
log("\n== T3 model timeout and mixed-version retry (C1, C2, F5) ==")
conn.close()
conn = fresh_db("t3.sqlite")
fx = [d for d in p.make_fixture(n=7) if d["doc_id"] == "D7"]
p.collect(conn, fx)
p.clean(conn, [("D7", "rev-1001")], "clean-0.3")
m1 = dict(SETTINGS, model="M1")
m2 = dict(SETTINGS, model="M2")
o1 = p.extract_fields(conn, "D7", "rev-1001", m1)
m1_before = conn.execute("SELECT * FROM ai_output WHERE model='M1'").fetchone()
timeouts = {"D7/rev-1001/clean-0.3/M2/extract-v1"}
o2 = p.extract_fields(conn, "D7", "rev-1001", m2, timeouts=timeouts)
m2_row = conn.execute("SELECT status, attempts FROM ai_output WHERE model='M2'").fetchone()
o3 = p.extract_fields(conn, "D7", "rev-1001", m2)   # a later retry: already complete
m1_after = conn.execute("SELECT * FROM ai_output WHERE model='M1'").fetchone()
p.index(conn, m2)
cur = conn.execute("SELECT output_identity FROM index_entry WHERE doc_id='D7'").fetchone()[0]
n_rows = conn.execute("SELECT COUNT(*) FROM ai_output").fetchone()[0]
log(f"M1 outcome {o1}; M2 outcome {o2} with status/attempts {m2_row}; repeat call {o3}; rows {n_rows}; index -> {cur}")
ok = (o1 == "COMPLETE" and o2 == "COMPLETE" and m2_row == ("complete", 2) and o3 == "ALREADY_COMPLETE"
      and n_rows == 2 and m1_before == m1_after and cur.endswith("/M2/extract-v1"))
conn.close()
check("T3", ok, f"timeout then success on attempt 2; one M1 and one M2 row; M1 unchanged; search uses M2")

# ------------------------------------------------------------- Section 9.2 feasibility experiment
log("\n== Section 9.2 feasibility: uniqueness rule with ignore-on-conflict ==")
mem = sqlite3.connect(":memory:")
mem.execute("CREATE TABLE out (identity TEXT PRIMARY KEY)")
for i in range(1, 51):
    mem.execute("INSERT OR IGNORE INTO out VALUES (?)", (f"D{i}/M1",))
for i in range(1, 101):
    mem.execute("INSERT OR IGNORE INTO out VALUES (?)", (f"D{i}/M1",))
step4 = mem.execute("SELECT COUNT(*) FROM out").fetchone()[0]
maxdup = mem.execute("SELECT MAX(c) FROM (SELECT COUNT(*) c FROM out GROUP BY identity)").fetchone()[0]
mem.execute("INSERT OR IGNORE INTO out VALUES ('D7/M2')")
step6 = mem.execute("SELECT COUNT(*) FROM out").fetchone()[0]
d7 = [r[0] for r in mem.execute("SELECT identity FROM out WHERE identity LIKE 'D7/%' ORDER BY identity")]
log(f"after step 4: {step4} rows, max copies of one identity {maxdup}; after step 6: {step6} rows; D7 rows {d7}")
check("FEAS-9.2", step4 == 100 and maxdup == 1 and step6 == 101 and d7 == ["D7/M1", "D7/M2"],
      f"step 4 = {step4} rows, step 6 = {step6} rows, D7 = {d7}")

# ------------------------------------------------------------- Q1 benchmark
log("\n== Q1 benchmark: per-output records (B) vs one record per run (A), 100 documents, 3 runs each ==")
bench = {"A_baseline_s": [], "B_per_output_s": []}
for r in range(1, 4):
    c = fresh_db(f"bench_A_{r}.sqlite")
    t0 = time.perf_counter(); p.run_baseline(c, p.make_fixture(100), SETTINGS, f"A{r}"); bench["A_baseline_s"].append(time.perf_counter() - t0)
    c.close()
    c = fresh_db(f"bench_B_{r}.sqlite")
    t0 = time.perf_counter(); p.run_pipeline(c, p.make_fixture(100), SETTINGS, f"B{r}", log=lambda m: None); bench["B_per_output_s"].append(time.perf_counter() - t0)
    c.close()
for k in bench:
    bench[k] = [round(x, 4) for x in bench[k]]
mA, mB = statistics.median(bench["A_baseline_s"]), statistics.median(bench["B_per_output_s"])
overhead = (mB - mA) / mA * 100
bench.update({"median_A_s": mA, "median_B_s": mB, "median_overhead_percent": round(overhead, 1),
              "failed_runs": 0, "workload": "100 synthetic documents, stub model, empty store each run",
              "environment": {"python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
                              "os": platform.platform(), "machine": platform.machine()}})
log(json.dumps(bench, indent=2))
log(f"Q1 target (at most 25% median overhead): {'met' if overhead <= 25 else 'NOT met'} in this setup")
json.dump(bench, open(os.path.join(EVID, "benchmark.json"), "w"), indent=2)

# ------------------------------------------------------------- summary
summary = {"code_revision": revision(), "results": results}
json.dump(summary, open(os.path.join(EVID, "test_summary.json"), "w"), indent=2)
open(os.path.join(EVID, "test_log.txt"), "w").write("\n".join(log_lines) + "\n")
for f in os.listdir(EVID):
    if f.endswith(".sqlite"):
        os.remove(os.path.join(EVID, f))
failed = [k for k, v in results.items() if not v["pass"]]
log(f"\nRevision {summary['code_revision']}: {len(results) - len(failed)} passed, {len(failed)} failed")
sys.exit(1 if failed else 0)
