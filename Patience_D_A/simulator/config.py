"""ScenarioConfig record and validation (DESIGN.md Section 6).

All powers in the JSON config are in megawatts (MW); internally the
simulator converts to watts. One ScenarioConfig per run.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class JobSpec:
    job_id: str
    arrival_time_s: float
    power_mw: float
    duration_s: float


@dataclass
class MessageSpec:
    message_id: str
    budget_mw: float
    sequence_number: int
    timestamp: float
    delay_s: float | None = None   # override channel delay; None = use config
    force_drop: bool = False      # deterministic drop for adverse-case runs


@dataclass
class GroundTruthPoint:
    time_s: float
    budget_mw: float


@dataclass
class ScenarioConfig:
    # electrical step (facility load profile)
    baseline_mw: float = 40.0
    step_mw: float = 20.0
    step_time_s: float = 2.0
    duration_s: float = 10.0
    # SMIB grid (Thevenin equivalent)
    e_g_v: float = 7974.0
    r_g_ohm: float = 0.2
    l_g_h: float = 10e-3
    # converter / DC bus
    c_in_f: float = 2e-2
    c_dc_f: float = 1.0
    tau_c_s: float = 0.05
    eta: float = 0.97
    v_dc_ref_v: float = 800.0
    k_p: float = 5e5
    k_i: float = 1e6
    # DC-bus voltage trim on the converter current reference
    kv_p: float = 0.5
    kv_i: float = 1.0
    i_trim_max_a: float = 6000.0
    # battery (SOC-limited; the Deliverable-5 fix for the energy check)
    p_batt_max_w: float = 30e6
    e_cap_j: float = 60e6
    e_batt0_j: float = 30e6
    e_taper_j: float = 1e6
    # channel + scheduler
    delay_s: float = 0.0
    loss_probability: float = 0.0
    rng_seed: int = 7
    jobs: list[JobSpec] = field(default_factory=list)
    messages: list[MessageSpec] = field(default_factory=list)
    # operator-side ground-truth budget for the schedulable (job) load
    ground_truth: list[GroundTruthPoint] = field(default_factory=list)
    run_id: str | None = None

    # ---- validation -------------------------------------------------
    def validate(self) -> list[str]:
        errs: list[str] = []

        def finite(x: float) -> bool:
            return isinstance(x, (int, float)) and math.isfinite(x)

        for name in ("baseline_mw", "step_mw", "step_time_s", "duration_s",
                     "e_g_v", "r_g_ohm", "l_g_h", "c_in_f", "c_dc_f",
                     "tau_c_s", "eta", "v_dc_ref_v", "k_p", "k_i",
                     "kv_p", "kv_i", "i_trim_max_a",
                     "p_batt_max_w", "e_cap_j", "e_batt0_j",
                     "e_taper_j"):
            if not finite(getattr(self, name)):
                errs.append(f"{name} is not finite")
        if errs:
            return errs

        if self.baseline_mw <= 0 or self.step_mw < 0:
            errs.append("baseline_mw must be > 0 and step_mw >= 0")
        if not (0.0 <= self.step_time_s <= self.duration_s):
            errs.append("step_time_s outside [0, duration_s]")
        if self.duration_s <= 0:
            errs.append("duration_s must be > 0")
        if not (0.0 <= self.loss_probability <= 1.0):
            errs.append("loss_probability outside [0, 1]")
        if self.delay_s < 0:
            errs.append("delay_s must be >= 0")
        if not (0.0 < self.eta <= 1.0):
            errs.append("eta outside (0, 1]")
        for name in ("r_g_ohm", "l_g_h", "c_in_f", "c_dc_f", "tau_c_s",
                     "k_p", "k_i", "i_trim_max_a",
                     "p_batt_max_w", "e_cap_j", "e_taper_j"):
            if getattr(self, name) <= 0:
                errs.append(f"{name} must be > 0")
        if not (0.0 <= self.e_batt0_j <= self.e_cap_j):
            errs.append("e_batt0_j outside [0, e_cap_j]")

        seen_jobs: set[str] = set()
        for j in self.jobs:
            if j.job_id in seen_jobs:
                errs.append(f"duplicate job_id {j.job_id}")
            seen_jobs.add(j.job_id)
            if not (0.0 <= j.arrival_time_s <= self.duration_s):
                errs.append(f"job {j.job_id} arrival outside run")
            if j.power_mw <= 0 or j.duration_s <= 0:
                errs.append(f"job {j.job_id} needs power_mw>0, duration_s>0")

        seqs: list[int] = []
        for m in self.messages:
            seqs.append(m.sequence_number)
            if m.budget_mw <= 0:
                errs.append(f"message {m.message_id} budget_mw <= 0")
            if not (0.0 <= m.timestamp <= self.duration_s):
                errs.append(f"message {m.message_id} timestamp outside run")
            if m.delay_s is not None and m.delay_s < 0:
                errs.append(f"message {m.message_id} delay_s < 0")
        if len(seqs) != len(set(seqs)):
            errs.append("duplicate sequence_number in messages")

        last_t = -1.0
        for g in self.ground_truth:
            if g.budget_mw <= 0:
                errs.append("ground_truth budget_mw <= 0")
            if not (0.0 <= g.time_s <= self.duration_s) or g.time_s < last_t:
                errs.append("ground_truth times must be sorted in [0, duration_s]")
            last_t = g.time_s
        return errs

    # ---- derived helpers ---------------------------------------------
    def step_power_w(self, t: float) -> float:
        """Deterministic facility step on top of baseline (W)."""
        return self.step_mw * 1e6 if t >= self.step_time_s else 0.0

    def facility_base_w(self, t: float) -> float:
        """baseline + step, before schedulable job power (W)."""
        return (self.baseline_mw * 1e6) + self.step_power_w(t)

    def ground_truth_mw(self, t: float) -> float:
        """Operator-side ground-truth budget for admitted job power."""
        if not self.ground_truth:
            return math.inf
        cur = self.ground_truth[0].budget_mw
        for g in self.ground_truth:
            if g.time_s <= t:
                cur = g.budget_mw
            else:
                break
        return cur

    # ---- IO ------------------------------------------------------------
    @staticmethod
    def from_dict(d: dict[str, Any]) -> "ScenarioConfig":
        grid = d.get("grid", {})
        conv = d.get("converter", {})
        batt = d.get("battery", {})
        chan = d.get("channel", {})
        return ScenarioConfig(
            baseline_mw=float(d.get("baseline_mw", 40.0)),
            step_mw=float(d.get("step_mw", 20.0)),
            step_time_s=float(d.get("step_time_s", 2.0)),
            duration_s=float(d.get("duration_s", 10.0)),
            e_g_v=float(grid.get("e_g_v", 7974.0)),
            r_g_ohm=float(grid.get("r_g_ohm", 0.2)),
            l_g_h=float(grid.get("l_g_h", 10e-3)),
            c_in_f=float(conv.get("c_in_f", 2e-2)),
            c_dc_f=float(conv.get("c_dc_f", 1.0)),
            tau_c_s=float(conv.get("tau_c_s", 0.05)),
            eta=float(conv.get("eta", 0.97)),
            v_dc_ref_v=float(conv.get("v_dc_ref_v", 800.0)),
            k_p=float(conv.get("k_p", 5e5)),
            k_i=float(conv.get("k_i", 1e6)),
            kv_p=float(conv.get("kv_p", 0.5)),
            kv_i=float(conv.get("kv_i", 1.0)),
            i_trim_max_a=float(conv.get("i_trim_max_a", 6000.0)),
            p_batt_max_w=float(batt.get("p_batt_max_w", 30e6)),
            e_cap_j=float(batt.get("e_cap_j", 60e6)),
            e_batt0_j=float(batt.get("e_batt0_j", 30e6)),
            e_taper_j=float(batt.get("e_taper_j", 1e6)),
            delay_s=float(chan.get("delay_s", 0.0)),
            loss_probability=float(chan.get("loss_probability", 0.0)),
            rng_seed=int(d.get("rng_seed", 7)),
            jobs=[JobSpec(str(j["job_id"]), float(j["arrival_time_s"]),
                          float(j["power_mw"]), float(j["duration_s"]))
                  for j in d.get("jobs", [])],
            messages=[MessageSpec(str(m["message_id"]),
                                  float(m["budget_mw"]),
                                  int(m["sequence_number"]),
                                  float(m["timestamp"]),
                                  delay_s=(None if m.get("delay_s") is None
                                           else float(m["delay_s"])),
                                  force_drop=bool(m.get("force_drop", False)))
                      for m in d.get("messages", [])],
            ground_truth=[GroundTruthPoint(float(g["time_s"]),
                                           float(g["budget_mw"]))
                          for g in d.get("ground_truth", [])],
            run_id=d.get("run_id"),
        )

    @classmethod
    def load(cls, path: str | Path) -> "ScenarioConfig":
        return cls.from_dict(json.loads(Path(path).read_text()))
