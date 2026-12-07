"""CI / evidence runner: executes the Deliverable-5 test set end to end.

Runs case S (T1/T2), case U (T4), the three T3 message conditions, and
the three invalid configs (T5 expected rejections), then prints a summary.

Run:  python evidence/run_all.py
"""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run_cli(config: str) -> tuple[int, dict]:
    p = subprocess.run(
        [sys.executable, "-m", "simulator", "run", config],
        cwd=ROOT, capture_output=True, text=True)
    status = None
    for line in p.stdout.splitlines():
        line = line.strip()
        if line.startswith('"status"'):
            status = line.split(":", 1)[1].strip().strip('",')
    return p.returncode, {"status": status, "stdout": p.stdout,
                          "stderr": p.stderr}


def main() -> int:
    summary = []
    for cfg in ("configs/case_s.json", "configs/case_u.json",
                "configs/bad_budget.json", "configs/bad_loss.json",
                "configs/bad_step.json"):
        code, res = run_cli(cfg)
        summary.append({"config": cfg, "exit": code, **res})

    # T3 three conditions via the dedicated runner
    p = subprocess.run([sys.executable, "evidence/run_t3.py"],
                       cwd=ROOT, capture_output=True, text=True)
    summary.append({"config": "evidence/run_t3.py", "exit": p.returncode,
                    "stdout": p.stdout, "stderr": p.stderr})

    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
