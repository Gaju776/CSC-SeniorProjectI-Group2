# Source-Version Traceability: smallest working path

The design is in [DESIGN.md](DESIGN.md). This folder holds the smallest working path from Section 9: four steps (collect, clean, extract, index) and a search, all recording provenance in one SQLite file.

## Requirements

- Python 3.11 or later
- Nothing to install: the code uses only the Python standard library (`sqlite3` with full-text search, which ships with Python)

## Run the tests and benchmark

From this folder:

```bash
python tests/run_tests.py
```

This runs:

- **T1** normal run: one document through all four steps, then a search that shows its provenance
- **T2** crash and retry: the clean step is stopped after item 50 of 100, then retried
- **T3** model timeout: a model change plus a timed-out call, then a retry
- **Section 9.2 feasibility check**: the uniqueness rule with ignore-on-conflict
- **Q1 benchmark**: per-output records versus one record per run, 100 documents, 3 runs each

Raw evidence is written to `evidence/`: `test_log.txt`, `test_summary.json`, `t1_result.json`, `t2_result.json`, and `benchmark.json`. The command exits with code 0 if every test passes and 1 otherwise. The benchmark is a measurement, not a pass/fail test.

## What is built, reused, and simulated

| Part | Status |
|---|---|
| Collect, clean, extract, index, search, provenance tables, identity and skip-if-complete logic, failure injector | Built (`src/pipeline.py`) |
| SQLite storage and full-text search | Reused (Python standard library) |
| Airflow scheduling and task retry | Simulated: `run_pipeline()` runs the steps in order and retries a failed step once |
| Language model | Simulated: `stub_model()` returns the same typed fields with a deterministic rule |
| Wikipedia and eCFR fixture | Simulated: synthetic documents stand in for saved revisions |
| Real Airflow DAG, Common AI provider, real model, fixture builder | Not built yet (see DESIGN.md Section 9) |

## Continuous integration

`.github/workflows/ci.yml` runs `python tests/run_tests.py` on every push and uploads the `evidence/` folder as a build artifact.
