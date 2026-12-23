"""Metrics computed once per run from saved traces (DESIGN.md Section 5).

C1 energy check uses signed terms consistent with the spike, now with the
battery SOC state bounding how much energy the battery can deliver:
    E_in = int(v_pcc * i_g) dt                (power into the facility at PCC)
    E_expected = E_load - E_batt + E_loss
    E_batt  = int(P_batt) dt                  (+ = discharged)
    E_loss  = int((1-eta) * v_pcc * i_c) dt   (converter inefficiency)
               + stored-energy change in C_in and C_dc
    imbalance = |E_in - E_expected| / |E_in|

NOTE: R_G i_g^2 is deliberately NOT a loss term here — it is upstream of
the PCC measurement point (the Thevenin source supplies it), so adding it
would double-count and inflate the imbalance by ~R-loss/E_in (~15%).
"""

from __future__ import annotations

import numpy as np

from .config import ScenarioConfig


def compute_metrics(cfg: ScenarioConfig, t: np.ndarray, v_pcc: np.ndarray,
                    i_g: np.ndarray, i_c: np.ndarray, v_dc: np.ndarray,
                    p_batt: np.ndarray, p_load: np.ndarray,
                    sched_report: dict, zip_v_post: float | None,
                    nfev: int, wall_s: float) -> dict:
    dur = cfg.duration_s
    step_t = cfg.step_time_s

    pre_mask = t < (step_t - 0.5 if step_t > 0.5 else step_t)
    post_mask = t > dur - 1.0
    dyn_mask = (t >= step_t) & post_mask

    v_pre = float(v_pcc[pre_mask].mean()) if pre_mask.any() else float("nan")
    v_post = float(v_pcc[post_mask].mean()) if post_mask.any() else float("nan")

    band = 0.02 * abs(v_post)
    dev = np.abs(v_pcc[dyn_mask] - v_post) if dyn_mask.any() \
        else np.array([])
    t_dyn = t[dyn_mask]
    exc = np.where(dev > band)[0]
    t_settle = float(t_dyn[exc[-1]] - step_t) if len(exc) else 0.0
    peak_dev = float(np.max(np.abs(v_pcc[dyn_mask] - v_pre))) \
        if dyn_mask.any() else float("nan")
    v_dc_min = float(v_dc[dyn_mask].min()) if dyn_mask.any() else float("nan")

    # ---- C1 energy balance ----
    e_in = float(np.trapezoid(v_pcc * i_g, t))
    e_load = float(np.trapezoid(p_load, t))
    e_batt = float(np.trapezoid(p_batt, t))
    e_loss = float(
        np.trapezoid((1.0 - cfg.eta) * v_pcc * i_c, t)
        + 0.5 * cfg.c_in_f * (v_pcc[-1]**2 - v_pcc[0]**2)
        + 0.5 * cfg.c_dc_f * (v_dc[-1]**2 - v_dc[0]**2))
    e_expected = e_load - e_batt + e_loss
    imbalance = (abs(e_in - e_expected) / abs(e_in)
                 if abs(e_in) > 0 else float("nan"))

    return {
        "v_pcc_pre_V": round(v_pre, 2),
        "v_pcc_post_V": round(v_post, 2),
        "peak_dev_vs_pre_V": round(peak_dev, 2),
        "settling_time_s": round(t_settle, 4),
        "v_dc_min_V": round(v_dc_min, 2),
        "zip_v_pcc_post_V": (None if zip_v_post is None
                             or not np.isfinite(zip_v_post)
                             else round(float(zip_v_post), 2)),
        "dynamic_vs_zip_delta_V": (
            None if zip_v_post is None or not np.isfinite(zip_v_post)
            else round(v_post - float(zip_v_post), 2)),
        "e_in_J": round(e_in, 1),
        "e_load_J": round(e_load, 1),
        "e_batt_delivered_J": round(e_batt, 1),
        "e_loss_J": round(e_loss, 1),
        "e_expected_J": round(e_expected, 1),
        "energy_imbalance": round(float(imbalance), 5),
        "scheduler": sched_report,
        "nfev": int(nfev),
        "wall_time_s": round(wall_s, 3),
    }
