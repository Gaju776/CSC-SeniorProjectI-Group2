"""Budget channel: delay/loss model for operator->scheduler messages.

Simulated, not a real protocol (DESIGN.md Section 4). One seeded RNG per
run drives every loss draw so runs replay exactly.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .config import ScenarioConfig
from .records import PendingMessage


@dataclass
class ChannelState:
    config: ScenarioConfig
    rng: np.random.Generator
    pending: list[PendingMessage] = field(default_factory=list)
    log: list[str] = field(default_factory=list)

    @classmethod
    def from_config(cls, config: ScenarioConfig) -> "ChannelState":
        return cls(config=config,
                   rng=np.random.default_rng(config.rng_seed))

    def enqueue(self, spec, now: float) -> None:
        """Operator issues a message at `now`; delivery at now+delay."""
        delay = spec.delay_s if spec.delay_s is not None else self.config.delay_s
        self.pending.append(PendingMessage(spec=spec,
                                           deliver_at=now + delay))
        self.pending.sort(key=lambda p: p.deliver_at)
        self.log.append(
            f"t={now:.3f} issued {spec.message_id} "
            f"budget={spec.budget_mw}MW seq={spec.sequence_number} "
            f"deliver_at={now + delay:.3f}")

    def due(self, now: float) -> list[PendingMessage]:
        out = [p for p in self.pending if p.deliver_at <= now + 1e-12]
        self.pending = [p for p in self.pending if p.deliver_at > now + 1e-12]
        return out

    def draw_drop(self, msg: PendingMessage) -> bool:
        """Decide drop for one due message. force_drop is deterministic."""
        if msg.spec.force_drop:
            return True
        return bool(self.rng.random() < self.config.loss_probability)
