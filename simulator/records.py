"""Runtime records for the scheduler and channel (DESIGN.md Section 6).

Powers here are in watts internally; MW appears only at the report
boundary. Job power is stored in MW to match the config record.
"""

from __future__ import annotations

import heapq
import itertools
from dataclasses import dataclass, field
from enum import Enum

from .config import JobSpec, MessageSpec


class JobStatus(str, Enum):
    QUEUED = "queued"
    ADMITTED = "admitted"
    DONE = "done"


@dataclass
class Job:
    job_id: str
    arrival_time_s: float
    power_mw: float
    duration_s: float
    status: JobStatus = JobStatus.QUEUED
    admit_time_s: float | None = None
    done_time_s: float | None = None

    @classmethod
    def from_spec(cls, spec: JobSpec) -> "Job":
        return cls(spec.job_id, spec.arrival_time_s, spec.power_mw,
                   spec.duration_s)


@dataclass
class LatestAccepted:
    seq: int
    budget_mw: float
    message_id: str


@dataclass
class SchedulerState:
    """Authoritative scheduler state for one run (Section 6)."""
    jobs: list[Job]
    latest_accepted: LatestAccepted | None = None
    status: str = "no_budget"
    # accumulators (job-seconds of queueing; MW*s of exceedance)
    queued_delay_s: float = 0.0
    exceedance_groundtruth_MWs: float = 0.0
    exceedance_received_MWs: float = 0.0
    admitted_log: list[dict] = field(default_factory=list)
    ignored_log: list[dict] = field(default_factory=list)

    def running_power_mw(self, now: float) -> float:
        """Power of admitted, not-yet-finished jobs at time `now`."""
        total = 0.0
        for j in self.jobs:
            if (j.status == JobStatus.ADMITTED and j.admit_time_s is not None
                    and j.admit_time_s <= now
                    and now < j.admit_time_s + j.duration_s):
                total += j.power_mw
        return total


@dataclass
class PendingMessage:
    spec: MessageSpec
    deliver_at: float
    dropped: bool = False


class EventQueue:
    """Deterministic min-heap of (time, kind, payload) simulation events.

    `kind` orders ties deterministically: 'msg' < 'arrive' < 'complete'
    < 'admit' < 'step'. `seq` makes heapq comparisons total.
    """

    KIND_ORDER = {"msg": 0, "arrive": 1, "complete": 2,
                  "admit": 3, "step": 4}

    def __init__(self) -> None:
        self._heap: list[tuple[float, int, str, object]] = []
        self._seq = itertools.count()

    def push(self, t: float, kind: str, payload: object = None) -> None:
        order = self.KIND_ORDER[kind]
        heapq.heappush(self._heap, (t, order, next(self._seq), payload))

    def peek(self) -> float | None:
        return self._heap[0][0] if self._heap else None

    def pop(self) -> tuple[float, str, object]:
        t, order, _seq, payload = heapq.heappop(self._heap)
        return t, self._heap_kind(order), payload

    @staticmethod
    def _heap_kind(order: int) -> str:
        for k, v in EventQueue.KIND_ORDER.items():
            if v == order:
                return k
        raise ValueError(order)

    def pop_all_at(self, t: float) -> list[tuple[str, object]]:
        """Pop every event scheduled exactly at `t`."""
        out: list[tuple[str, object]] = []
        while self._heap and abs(self._heap[0][0] - t) < 1e-12:
            tt, order, _seq, payload = heapq.heappop(self._heap)
            out.append((self._heap_kind(order), payload))
        return out
