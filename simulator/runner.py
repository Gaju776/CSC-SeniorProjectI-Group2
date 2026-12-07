"""Scenario runner: orchestrates one run and writes artifacts.

run_scenario(config_path, run_id=None, out_root="results") -> status dict
Artifacts per run (DESIGN.md Section 6, RunArtifacts):
    results/<run_id>/config.json, timeseries.csv, metrics.json,
    scheduler_report.json, run_log.txt
"""

from __future__ import annotations

import csv
import json
import platform
import time
from pathlib import Path

import numpy as np
from scipy.integrate import solve_ivp

from . import __version__
from .channel import ChannelState
from .config import MessageSpec, ScenarioConfig
from .electrical import (_rhs_factory, initial_state, plausible,
                         zip_v_pcc)
from .metrics import compute_metrics
from .records import (EventQueue, JobStatus, LatestAccepted,
                      PendingMessage)
from .scheduler import (accumulate_exceedance, accumulate_queue_delay,
                        admit_queued_jobs, build_scheduler,
                        scheduler_report)

OUT_DT = 5e-4          # 2000 Hz output grid, same density as the spike
EPS = 1e-9


def _effective_delay_s(cfg: ScenarioConfig, spec: MessageSpec) -> float:
    return spec.delay_s if spec.delay_s is not None else cfg.delay_s


def _battery_power(cfg: ScenarioConfig, v_dc: float, x_i: float,
                   e_batt: float) -> float:
    p = float(np.clip(cfg.k_p * (cfg.v_dc_ref_v - v_dc)
                      + cfg.k_i * x_i, -cfg.p_batt_max_w, cfg.p_batt_max_w))
    if p > 0.0:
        return p * float(np.clip(e_batt / cfg.e_taper_j, 0.0, 1.0))
    if p < 0.0:
        return p * float(np.clip((cfg.e_cap_j - e_batt) / cfg.e_taper_j,
                                 0.0, 1.0))
    return 0.0


def _deliver_message(cfg: ScenarioConfig, channel: ChannelState,
                     sched, pm: PendingMessage, now: float) -> None:
    """One due message: loss draw -> stale check -> accept (Section 5)."""
    spec = pm.spec
    if channel.draw_drop(pm):
        channel.log.append(f"t={now:.3f} dropped {spec.message_id} "
                           f"(loss draw / force_drop)")
        return
    la = sched.latest_accepted
    if la is not None and spec.sequence_number <= la.seq:
        channel.log.append(f"t={now:.3f} ignored {spec.message_id} "
                           f"seq={spec.sequence_number} (stale/duplicate)")
        sched.ignored_log.append({"message_id": spec.message_id,
                                  "time_s": now,
                                  "reason": "stale_or_duplicate"})
        return
    sched.latest_accepted = LatestAccepted(
        seq=spec.sequence_number, budget_mw=spec.budget_mw,
        message_id=spec.message_id)
    sched.status = "ok"
    channel.log.append(f"t={now:.3f} accepted {spec.message_id} "
                       f"budget={spec.budget_mw}MW "
                       f"seq={spec.sequence_number}")


def run_scenario(config_path: str | Path, run_id: str | None = None,
                 out_root: str | Path = "results") -> dict:
    t_start = time.perf_counter()
    cfg = ScenarioConfig.load(config_path)
    errors = cfg.validate()
    if errors:
        return {"status": "validation_error", "errors": errors,
                "run_id": None, "artifacts": {}}

    run_id = run_id or cfg.run_id or time.strftime("run-%Y%m%d-%H%M%S")
    out_dir = Path(out_root) / run_id
    out_dir.mkdir(parents=True, exist_ok=True)

    channel = ChannelState.from_config(cfg)
    sched = build_scheduler(cfg)

    # ---- schedule events ---------------------------------------------
    eq = EventQueue()
    eq.push(cfg.step_time_s, "step")
    for g in cfg.ground_truth:
        eq.push(g.time_s, "step")       # GT changes bound intervals too
    for spec in cfg.messages:
        deliver_at = spec.timestamp + _effective_delay_s(cfg, spec)
        channel.log.append(
            f"t={spec.timestamp:.3f} issued {spec.message_id} "
            f"budget={spec.budget_mw}MW seq={spec.sequence_number} "
            f"deliver_at={deliver_at:.3f}")
        eq.push(deliver_at, "msg", PendingMessage(spec=spec,
                                                  deliver_at=deliver_at))
    for job in sched.jobs:
        eq.push(job.arrival_time_s, "arrive", job)

    # ---- electrical state ---------------------------------------------
    p_load0 = cfg.facility_base_w(0.0)
    y = np.array(initial_state(cfg, p_load0), dtype=float)
    nfev = 0
    solver_failed: str | None = None

    n_out = int(round(cfg.duration_s / OUT_DT)) + 1
    t_grid = np.linspace(0.0, cfg.duration_s, n_out)
    cols = {k: np.full(n_out, np.nan) for k in
            ("v_pcc", "i_g", "i_c", "v_dc", "e_batt", "p_batt",
             "p_load", "p_admitted_mw", "p_grid")}
    cols["t"] = t_grid

    def record(t_s: float, yv: np.ndarray, p_load_w: float,
               p_adm_mw: float) -> None:
        idx = int(round(t_s / OUT_DT))
        if not (0 <= idx < n_out) or np.isfinite(cols["v_pcc"][idx]):
            return
        i_g, v, i_c, v_dc, x_i, e_b, _x_v = yv
        cols["v_pcc"][idx] = v
        cols["i_g"][idx] = i_g
        cols["i_c"][idx] = i_c
        cols["v_dc"][idx] = v_dc
        cols["e_batt"][idx] = e_b
        cols["p_batt"][idx] = _battery_power(cfg, v_dc, x_i, e_b)
        cols["p_load"][idx] = p_load_w
        cols["p_admitted_mw"][idx] = p_adm_mw
        cols["p_grid"][idx] = v * i_g

    record(0.0, y, p_load0, sched.running_power_mw(0.0))
    scheduled_completions: set[str] = set()

    # ---- event loop ----------------------------------------------------
    t_prev = 0.0
    while True:
        nxt = eq.peek()
        t1 = cfg.duration_s if nxt is None else min(nxt, cfg.duration_s)
        if t1 < t_prev - EPS:
            break
        dt = t1 - t_prev

        if dt > EPS:
            p_adm_mw = sched.running_power_mw(t_prev)
            p_load_w = cfg.facility_base_w(t_prev) + p_adm_mw * 1e6
            rhs = _rhs_factory(cfg, p_load_w)
            t_eval = t_grid[(t_grid > t_prev + EPS)
                            & (t_grid <= t1 + EPS)]
            sol = solve_ivp(rhs, [t_prev, t1], y, method="LSODA",
                            t_eval=t_eval, rtol=1e-6, atol=1e-3,
                            max_step=1e-3)
            nfev += sol.nfev
            if not sol.success:
                solver_failed = f"SOLVER FAILED: {sol.message}"
                break
            for k in range(sol.y.shape[1]):
                record(float(sol.t[k]), sol.y[:, k], p_load_w, p_adm_mw)
            # endpoint may be an event boundary with no grid sample
            if sol.y.size == 0 or abs(float(sol.t[-1]) - t1) > EPS:
                sol_end = solve_ivp(rhs, [t_prev, t1], y, method="LSODA",
                                    rtol=1e-6, atol=1e-3, max_step=1e-3)
                nfev += sol_end.nfev
                if not sol_end.success:
                    solver_failed = f"SOLVER FAILED: {sol_end.message}"
                    break
                y = sol_end.y[:, -1].copy()
                record(t1, y, p_load_w, p_adm_mw)
            else:
                y = sol.y[:, -1].copy()

            accumulate_exceedance(cfg, sched, p_adm_mw, dt,
                                  cfg.ground_truth_mw(t_prev))
            accumulate_queue_delay(sched, dt, t_prev)

        t_prev = t1

        # process every event at this instant (kind-ordered, then seq)
        events = eq.pop_all_at(t1) if nxt is not None \
            and abs(nxt - t1) < 1e-6 else []
        for kind, payload in events:
            if kind == "msg":
                _deliver_message(cfg, channel, sched, payload, t1)
            elif kind == "complete":
                job = payload
                if job.status == JobStatus.ADMITTED:
                    job.status = JobStatus.DONE
                    job.done_time_s = t1
            # 'arrive' and 'step' are interval-boundary markers only

        admit_queued_jobs(cfg, sched, t1)
        for j in sched.jobs:
            if (j.status == JobStatus.ADMITTED
                    and j.admit_time_s == t1
                    and j.job_id not in scheduled_completions):
                scheduled_completions.add(j.job_id)
                eq.push(t1 + j.duration_s, "complete", j)

        if t1 >= cfg.duration_s - 1e-6:
            break

    # ---- finalize ------------------------------------------------------
    wall_s = time.perf_counter() - t_start
    t, v_pcc = cols["t"], cols["v_pcc"]
    i_g, i_c, v_dc = cols["i_g"], cols["i_c"], cols["v_dc"]
    e_batt, p_batt = cols["e_batt"], cols["p_batt"]
    p_load, p_adm = cols["p_load"], cols["p_admitted_mw"]

    status, detail = "ok", ""
    if solver_failed:
        status, detail = solver_failed.split(":", 1)[0], solver_failed
    elif not (np.isfinite(v_pcc).all() and np.isfinite(v_dc).all()):
        status = "NON-FINITE STATE (diverged)"
    else:
        post_mask = t > cfg.duration_s - 1.0
        ok_pl, why = plausible(cfg, float(v_pcc[post_mask].mean()),
                               v_dc, e_batt)
        if not ok_pl:
            status, detail = "UNSTABLE/NONPHYSICAL", why

    # ZIP baseline driven by the same admitted-power trace
    p_total = np.array([cfg.facility_base_w(tt) for tt in t]) \
        + np.nan_to_num(p_adm, nan=0.0) * 1e6
    v_zip = zip_v_pcc(cfg, p_total)
    post = t > cfg.duration_s - 1.0
    zip_post = float(np.nanmean(v_zip[post])) \
        if np.isfinite(v_zip[post]).any() else None

    sched_rep = scheduler_report(cfg, sched)
    metrics = compute_metrics(cfg, t, v_pcc, i_g, i_c, v_dc, p_batt,
                              p_load, sched_rep, zip_post, nfev, wall_s)
    if status == "ok":
        metrics["energy_check"] = ("passed"
                                   if metrics["energy_imbalance"] < 0.01
                                   else "FAILED")
    else:
        metrics["energy_check"] = "not_evaluated"

    # ---- write artifacts ----------------------------------------------
    (out_dir / "config.json").write_text(json.dumps(
        {"run_id": run_id, "simulator_version": __version__,
         "python": platform.python_version(), "numpy": np.__version__,
         "scipy": __import__("scipy").__version__,
         "config": _config_echo(cfg)}, indent=2))
    with open(out_dir / "timeseries.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["t", "v_pcc", "p_grid", "v_dc", "p_admitted_mw",
                    "e_batt", "p_batt_w", "p_load_w"])
        for k in range(n_out):
            w.writerow([f"{t[k]:.4f}", f"{cols['v_pcc'][k]:.6g}",
                        f"{cols['p_grid'][k]:.6g}", f"{cols['v_dc'][k]:.6g}",
                        f"{cols['p_admitted_mw'][k]:.6g}",
                        f"{cols['e_batt'][k]:.6g}",
                        f"{cols['p_batt'][k]:.6g}",
                        f"{cols['p_load'][k]:.6g}"])
    metrics["status"] = status
    if detail:
        metrics["status_detail"] = detail
    (out_dir / "metrics.json").write_text(json.dumps(metrics, indent=2))
    (out_dir / "scheduler_report.json").write_text(
        json.dumps(sched_rep, indent=2))
    (out_dir / "run_log.txt").write_text(
        "\n".join(channel.log) + "\n")

    return {"status": status, "run_id": run_id,
            "artifacts": {p.name: str(p) for p in out_dir.iterdir()},
            "metrics": metrics}


def _config_echo(cfg: ScenarioConfig) -> dict:
    return {
        "baseline_mw": cfg.baseline_mw, "step_mw": cfg.step_mw,
        "step_time_s": cfg.step_time_s, "duration_s": cfg.duration_s,
        "grid": {"e_g_v": cfg.e_g_v, "r_g_ohm": cfg.r_g_ohm,
                 "l_g_h": cfg.l_g_h},
        "converter": {"c_in_f": cfg.c_in_f, "c_dc_f": cfg.c_dc_f,
                      "tau_c_s": cfg.tau_c_s, "eta": cfg.eta,
                      "v_dc_ref_v": cfg.v_dc_ref_v, "k_p": cfg.k_p,
                      "k_i": cfg.k_i, "kv_p": cfg.kv_p,
                      "kv_i": cfg.kv_i,
                      "i_trim_max_a": cfg.i_trim_max_a},
        "battery": {"p_batt_max_w": cfg.p_batt_max_w,
                    "e_cap_j": cfg.e_cap_j, "e_batt0_j": cfg.e_batt0_j,
                    "e_taper_j": cfg.e_taper_j},
        "channel": {"delay_s": cfg.delay_s,
                    "loss_probability": cfg.loss_probability},
        "rng_seed": cfg.rng_seed,
        "jobs": [{"job_id": j.job_id,
                  "arrival_time_s": j.arrival_time_s,
                  "power_mw": j.power_mw, "duration_s": j.duration_s}
                 for j in cfg.jobs],
        "messages": [{"message_id": m.message_id,
                      "budget_mw": m.budget_mw,
                      "sequence_number": m.sequence_number,
                      "timestamp": m.timestamp,
                      "delay_s": m.delay_s, "force_drop": m.force_drop}
                     for m in cfg.messages],
        "ground_truth": [{"time_s": g.time_s, "budget_mw": g.budget_mw}
                         for g in cfg.ground_truth],
    }
