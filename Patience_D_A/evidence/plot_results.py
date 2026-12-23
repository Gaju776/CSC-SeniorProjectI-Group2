"""Generate result figures for DESIGN.md evidence.

Reads results/<run_id>/{timeseries.csv,metrics.json,config.json} and writes
PNGs to evidence/figures/. Requires matplotlib (see requirements.txt).

Usage: python evidence/plot_results.py
"""

import csv
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"
FIGURES = ROOT / "evidence" / "figures"

COLORS = {"t3-fresh": "#2a9d8f", "t3-delayed": "#e9c46a", "t3-lost": "#e63946"}


def load_timeseries(run_id):
    path = RESULTS / run_id / "timeseries.csv"
    with path.open(newline="") as f:
        rows = list(csv.DictReader(f))
    cols = {k: [float(r[k]) for r in rows] for k in rows[0]}
    return cols


def load_metrics(run_id):
    with (RESULTS / run_id / "metrics.json").open() as f:
        return json.load(f)


def fig_case_s():
    ts = load_timeseries("case-s")
    m = load_metrics("case-s")
    t = ts["t"]

    fig, axes = plt.subplots(3, 1, figsize=(8, 9), sharex=True)

    ax = axes[0]
    ax.plot(t, ts["v_pcc"], color="#264653", lw=1.2, label="dynamic model")
    ax.axhline(m["v_pcc_pre_V"], color="gray", ls="--", lw=1, label="pre-step")
    ax.axhline(m["zip_v_pcc_post_V"], color="#e76f51", ls="--", lw=1,
               label=f"ZIP baseline ({m['zip_v_pcc_post_V']:.0f} V)")
    ax.set_ylabel("v_pcc (V)")
    ax.legend(loc="lower right", fontsize=8)
    ax.set_title("Case S (normal run): PCC voltage — dynamic vs ZIP baseline")

    ax = axes[1]
    ax.plot(t, ts["v_dc"], color="#2a9d8f", lw=1.2)
    ax.axhline(800.0, color="gray", ls=":", lw=1, label="800 V nominal")
    ax.set_ylabel("v_dc (V)")
    ax.legend(loc="upper right", fontsize=8)
    ax.set_title(f"DC bus — min {m['v_dc_min_V']:.1f} V")

    ax = axes[2]
    ax.plot(t, [p / 1e6 for p in ts["p_batt_w"]], color="#8338ec", lw=1.2,
            label="battery power")
    ax.plot(t, [p / 1e6 for p in ts["p_load_w"]], color="#6d6875", lw=1.0,
            alpha=0.7, label="load power")
    ax.plot(t, ts["p_admitted_mw"], color="#2a9d8f", lw=1.0, ls="--",
            label="admitted MW")
    ax.set_ylabel("power (MW)")
    ax.set_xlabel("time (s)")
    ax.legend(loc="upper right", fontsize=8)

    fig.tight_layout()
    fig.savefig(FIGURES / "case_s_timeseries.png", dpi=150)
    plt.close(fig)


def fig_t3_comparison():
    fig, axes = plt.subplots(1, 3, figsize=(13, 4))

    ax = axes[0]
    for run in ("t3-fresh", "t3-delayed", "t3-lost"):
        ts = load_timeseries(run)
        m = load_metrics(run)
        ax.plot(ts["t"], ts["v_pcc"], color=COLORS[run], lw=1.2,
                label=f"{run} ({m['status'].split('/')[0]})")
    ax.set_ylabel("v_pcc (V)")
    ax.set_xlabel("time (s)")
    ax.set_title("T3: budget-message conditions")
    ax.legend(fontsize=8)

    ax = axes[1]
    runs = ("t3-fresh", "t3-delayed", "t3-lost")
    exc = [load_metrics(r)["scheduler"]["exceedance_groundtruth_MWs"] for r in runs]
    ax.bar([r.replace("t3-", "") for r in runs], exc, color=[COLORS[r] for r in runs])
    ax.set_ylabel("budget exceedance (MW·s)")
    ax.set_title("Ground-truth budget exceedance")

    ax = axes[2]
    delay = [load_metrics(r)["scheduler"]["queued_delay_s"] for r in runs]
    ax.bar([r.replace("t3-", "") for r in runs], delay,
           color=[COLORS[r] for r in runs])
    ax.set_ylabel("queue delay (job·s)")
    ax.set_title("Scheduler queue delay")

    fig.tight_layout()
    fig.savefig(FIGURES / "t3_message_conditions.png", dpi=150)
    plt.close(fig)


def fig_case_u():
    ts = load_timeseries("case-u")
    m = load_metrics("case-u")
    t = ts["t"]

    fig, axes = plt.subplots(3, 1, figsize=(8, 9), sharex=True)

    ax = axes[0]
    ax.plot(t, ts["v_pcc"], color="#e63946", lw=1.0)
    ax.set_ylabel("v_pcc (V)")
    ax.set_title(f"Case U (adverse): {m['status']}")
    ax.text(0.02, 0.9, m.get("status_detail", ""), transform=ax.transAxes,
            fontsize=8, va="top")

    ax = axes[1]
    ax.plot(t, ts["v_dc"], color="#e63946", lw=1.0)
    ax.set_ylabel("v_dc (V)")
    ax.set_yscale("symlog", linthresh=1e3)

    ax = axes[2]
    ax.plot(t, [e / 1e6 for e in ts["e_batt"]], color="#2a9d8f", lw=1.2)
    ax.set_ylabel("battery energy (MJ)")
    ax.set_xlabel("time (s)")

    fig.tight_layout()
    fig.savefig(FIGURES / "case_u_unstable.png", dpi=150)
    plt.close(fig)


if __name__ == "__main__":
    FIGURES.mkdir(parents=True, exist_ok=True)
    fig_case_s()
    fig_t3_comparison()
    fig_case_u()
    for p in sorted(FIGURES.glob("*.png")):
        print(p.name, f"{p.stat().st_size / 1024:.0f} KiB")
