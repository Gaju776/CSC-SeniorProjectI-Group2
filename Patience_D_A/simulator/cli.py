"""Command line interface: python -m simulator run <config.json> [options]."""

from __future__ import annotations

import argparse
import json
import sys

from .runner import run_scenario


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="simulator")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run one scenario config")
    r.add_argument("config", help="path to scenario JSON config")
    r.add_argument("--run-id", default=None,
                   help="artifact directory name under --out")
    r.add_argument("--out", default="results",
                   help="output root (default: results/)")
    args = ap.parse_args(argv)

    if args.cmd == "run":
        result = run_scenario(args.config, run_id=args.run_id,
                              out_root=args.out)
        print(json.dumps({k: result[k] for k in
                          ("status", "run_id") if k in result}, indent=2))
        if result["status"] == "validation_error":
            for e in result["errors"]:
                print(f"  validation_error: {e}", file=sys.stderr)
            return 2
        m = result.get("metrics", {})
        for k in ("v_pcc_post_V", "dynamic_vs_zip_delta_V",
                  "energy_imbalance", "energy_check", "wall_time_s"):
            if k in m:
                print(f"  {k}: {m[k]}")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
