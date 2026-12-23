"""Averaged converter+storage + SMIB grid model (DESIGN.md Sections 4-5).

Extends evidence/feasibility_step.py with the Deliverable-5 addition:
`e_batt`, a bounded state-of-charge state (0 <= e_batt <= e_cap_j), so the
battery cannot supply net energy indefinitely. SOC gating zeroes
charge/discharge demand at the bounds.

States y = [i_g, v_pcc, i_c, v_dc, x_i, e_batt, x_v]
  Grid Thevenin :  L_g di_g/dt   = E_g - R_g i_g - v_pcc
  Input cap     :  C_in dv/dt    = i_g - i_c
  Converter lag :  tau_c di_c/dt + i_c = P_ac_ref / (eta * v_pcc)
  DC bus        :  C_dc dv_dc/dt = eta * v_pcc * i_c - P_load + P_batt
  Battery ctrl  :  P_batt = clip(Kp (V_ref - v_dc) + Ki x_i,
                                  -P_batt_max, +P_batt_max), SOC-gated
                  dx_i/dt = V_ref - v_dc
  Battery SOC   :  de_batt/dt   = -P_batt   (+P_batt = discharge)
  DC-bus trim   :  i_ref = P_ac_ref/(eta*v_pcc) + trim
                  trim = clip(Kv_p (V_ref - v_dc) + Kv_i x_v,
                               -i_trim_max, +i_trim_max)
                  dx_v/dt = V_ref - v_dc
  P_ac_ref = (P_load - P_batt) / eta   (DC-bus demand / efficiency)

The DC-bus trim is the Deliverable-5 structural fix: the battery alone
cannot regulate v_dc once its SOC empties (the spike masked this with an
unbounded battery). The trim gives the converter a slow feedback path so
the DC bus stays regulated with or without battery assist.

P_load is piecewise constant between simulation events, so the runner
integrates interval-by-interval.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.integrate import solve_ivp

from .config import ScenarioConfig


@dataclass
class SimResult:
    t: np.ndarray
    v_pcc: np.ndarray
    i_g: np.ndarray
    i_c: np.ndarray
    v_dc: np.ndarray
    e_batt: np.ndarray
    p_batt: np.ndarray
    p_load: np.ndarray
    p_grid: np.ndarray
    nfev: int
    status: str           # "ok" | "SOLVER FAILED..." | "NON-FINITE STATE..."
                         # | "UNSTABLE/NONPHYSICAL ..."
    detail: str = ""


def _rhs_factory(cfg: ScenarioConfig, p_load_w: float):
    e_g, r_g, l_g = cfg.e_g_v, cfg.r_g_ohm, cfg.l_g_h
    c_in, c_dc, tau, eta = cfg.c_in_f, cfg.c_dc_f, cfg.tau_c_s, cfg.eta
    v_ref, kp, ki = cfg.v_dc_ref_v, cfg.k_p, cfg.k_i
    p_max, e_cap = cfg.p_batt_max_w, cfg.e_cap_j
    kv_p, kv_i = cfg.kv_p, cfg.kv_i
    i_trim_max = cfg.i_trim_max_a

    def rhs(t, y):
        i_g, v, i_c, v_dc, x_i, e_batt, x_v = y
        p_batt = float(np.clip(kp * (v_ref - v_dc) + ki * x_i,
                               -p_max, p_max))
        # SOC gating, tapered over e_taper_j so the solver sees a
        # continuous (not discontinuous) power limit at the bounds:
        # cannot discharge an empty battery nor charge a full one.
        if p_batt > 0.0:
            p_batt *= float(np.clip(e_batt / cfg.e_taper_j, 0.0, 1.0))
        elif p_batt < 0.0:
            p_batt *= float(np.clip(
                (e_cap - e_batt) / cfg.e_taper_j, 0.0, 1.0))
        p_ac = max(p_load_w - p_batt, 1e3) / eta
        trim = float(np.clip(kv_p * (v_ref - v_dc) + kv_i * x_v,
                             -i_trim_max, i_trim_max))
        i_ref = max(p_ac / max(v, 1.0) + trim, 0.0)
        return [
            (e_g - r_g * i_g - v) / l_g,              # di_g
            (i_g - i_c) / c_in,                        # dv_pcc
            (i_ref - i_c) / tau,                       # di_c
            (eta * v * i_c - p_load_w + p_batt) / c_dc,  # dv_dc
            v_ref - v_dc,                             # d(x_i)
            -p_batt,                                  # de_batt
            v_ref - v_dc,                             # d(x_v)
        ]

    return rhs


def initial_state(cfg: ScenarioConfig, p_load0_w: float) -> list[float]:
    """Steady-state-ish initial condition (same as the spike)."""
    i0 = p_load0_w / cfg.eta / cfg.e_g_v
    return [i0, cfg.e_g_v, i0, cfg.v_dc_ref_v, 0.0, cfg.e_batt0_j, 0.0]


def plausible(cfg: ScenarioConfig, v_pcc_post: float, v_dc: np.ndarray,
              e_batt: np.ndarray) -> tuple[bool, str]:
    m = np.isfinite(v_dc) & np.isfinite(e_batt)
    if not m.all():
        return False, "non-finite state"
    if not (0.5 * cfg.e_g_v < v_pcc_post < 1.5 * cfg.e_g_v):
        return False, f"v_pcc_post={v_pcc_post:.1f}V outside bounds"
    if not (0.0 < float(v_dc[m].min()) and float(v_dc[m].max())
            < 2.0 * cfg.v_dc_ref_v):
        return False, (f"v_dc range [{v_dc[m].min():.1f},"
                       f"{v_dc[m].max():.1f}]V outside bounds")
    if float(e_batt[m].min()) < -1e-6 or \
       float(e_batt[m].max()) > cfg.e_cap_j * 1.001:
        return False, (f"e_batt range [{e_batt[m].min():.3g},"
                       f"{e_batt[m].max():.3g}]J outside [0,{cfg.e_cap_j:.3g}]")
    return True, ""


def zip_v_pcc(cfg: ScenarioConfig, p_total_w: np.ndarray) -> np.ndarray:
    """Static ZIP baseline: high-voltage root of v^2 - E v + R P = 0.

    Returns NaN where the discriminant is negative (voltage collapse).
    """
    disc = cfg.e_g_v**2 - 4.0 * cfg.r_g_ohm * p_total_w
    out = np.full_like(p_total_w, np.nan, dtype=float)
    ok = disc >= 0
    out[ok] = (cfg.e_g_v + np.sqrt(disc[ok])) / 2.0
    return out
