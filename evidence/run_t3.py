"""T3 evidence runner: fresh / delayed / dropped budget-message conditions.

Reads configs/t3_fresh.json, derives the delayed (M-2 +3 s) and dropped
(M-2 force_drop) variants, runs all three, and prints the scheduler
metrics used for the pre-registered ordering check:

    exceedance_groundtruth: fresh < delayed < lost
    queued_delay_s:         fresh > delayed > lost

Run:  python evidence/run_t3.py
"""

import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from simulator.runner import run_scenario  # noqa: E402


def main() -> None:
    base = json.loads((ROOT / "configs" / "t3_fresh.json").read_text())
    variants = {
        "t3-fresh": {},
        "t3-delayed": {"delay_s": 3.0},
        "t3-lost": {"force_drop": True},
    }
    rows = []
    for run_id, m2_over in variants.items():
        cfg = copy.deepcopy(base)
        cfg["run_id"] = run_id
        for m in cfg["messages"]:
            if m["message_id"] == "M-2":
                m.update({k: v for k, v in m2_over.items() if v is not None})
        cfg_path = ROOT / "evidence" / f"{run_id}.json"
        cfg_path.write_text(json.dumps(cfg, indent=2))
        res = run_scenario(cfg_path)
        rep = res["metrics"].get("scheduler", {})
        rows.append({
            "run": run_id,
            "status": res["status"],
            "exceedance_groundtruth_MWs":
                rep.get("exceedance_groundtruth_MWs"),
            "queued_delay_s": rep.get("queued_delay_s"),
            "energy_imbalance": res["metrics"].get("energy_imbalance"),
            "v_pcc_post_V": res["metrics"].get("v_pcc_post_V"),
        })
    print(json.dumps(rows, indent=2))
    ex = [r["exceedance_groundtruth_MWs"] for r in rows]
    qd = [r["queued_delay_s"] for r in rows]
    ok_ex = ex[0] < ex[1] < ex[2]
    ok_qd = qd[0] > qd[1] > qd[2]
    print(f"ordering exceedance fresh<delayed<lost: {ok_ex} {ex}")
    print(f"ordering queue_delay fresh>delayed>lost: {ok_qd} {qd}")
    print(f"T3 pre-registered expectation: {'MET' if ok_ex and ok_qd else 'NOT MET'}")


if __name__ == "__main__":
    main()
