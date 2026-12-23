"""Workload scheduler: deliver_budget_and_admit (DESIGN.md Sections 5,7).

Admission and message-acceptance are each atomic within one event-loop
step (single process, deterministic event order).
"""

from __future__ import annotations

from .config import ScenarioConfig
from .records import Job, JobStatus, SchedulerState


def build_scheduler(config: ScenarioConfig) -> SchedulerState:
    return SchedulerState(jobs=[Job.from_spec(s) for s in config.jobs])


def accumulate_exceedance(config: ScenarioConfig, sched: SchedulerState,
                          p_adm_mw: float, dt: float,
                          gt_mw_at_interval_start: float) -> None:
    """Integrate exceedance of admitted job power over one interval.

    Primary reference is the operator-side ground-truth budget evaluated at
    the interval's left edge (the runner guarantees no GT change inside an
    interval); the received-budget exceedance is a diagnostic, normally ~0
    because admission is capped by the accepted budget.
    """
    sched.exceedance_groundtruth_MWs += max(
        0.0, p_adm_mw - gt_mw_at_interval_start) * dt
    if sched.latest_accepted is not None:
        sched.exceedance_received_MWs += max(
            0.0, p_adm_mw - sched.latest_accepted.budget_mw) * dt


def admit_queued_jobs(config: ScenarioConfig, sched: SchedulerState,
                      now: float) -> list[str]:
    """Admit queued jobs within latest_accepted budget (non-preemptive)."""
    if sched.latest_accepted is None:
        return []
    budget = sched.latest_accepted.budget_mw
    admitted_now = sched.running_power_mw(now)
    newly: list[str] = []
    # arrival order = order in sched.jobs (config order is arrival order
    # for the fixed workload; sort defensively)
    for job in sorted((j for j in sched.jobs
                       if j.status == JobStatus.QUEUED
                       and j.arrival_time_s <= now + 1e-12),
                      key=lambda j: j.arrival_time_s):
        if admitted_now + job.power_mw <= budget + 1e-9:
            job.status = JobStatus.ADMITTED
            job.admit_time_s = now
            admitted_now += job.power_mw
            newly.append(job.job_id)
            sched.admitted_log.append(
                {"job_id": job.job_id, "admit_time_s": now,
                 "power_mw": job.power_mw})
        # else: stays queued; delay accumulated by the runner per interval
    return newly


def accumulate_queue_delay(sched: SchedulerState, dt: float,
                           now: float) -> None:
    """job-seconds queued during one interval (arrived jobs only)."""
    n_queued = sum(1 for j in sched.jobs
                   if j.status == JobStatus.QUEUED
                   and j.arrival_time_s <= now + 1e-12)
    sched.queued_delay_s += n_queued * dt


def scheduler_report(config: ScenarioConfig,
                     sched: SchedulerState) -> dict:
    return {
        "latest_accepted": (
            None if sched.latest_accepted is None else {
                "seq": sched.latest_accepted.seq,
                "budget_mw": sched.latest_accepted.budget_mw,
                "message_id": sched.latest_accepted.message_id}),
        "status": sched.status,
        "exceedance_groundtruth_MWs": round(
            sched.exceedance_groundtruth_MWs, 4),
        "exceedance_received_MWs": round(
            sched.exceedance_received_MWs, 6),
        "queued_delay_s": round(sched.queued_delay_s, 4),
        "jobs": [{"job_id": j.job_id, "arrival_time_s": j.arrival_time_s,
                  "power_mw": j.power_mw, "duration_s": j.duration_s,
                  "status": j.status.value,
                  "admit_time_s": j.admit_time_s,
                  "done_time_s": j.done_time_s} for j in sched.jobs],
        "admissions": sched.admitted_log,
        "ignored_messages": sched.ignored_log,
    }
