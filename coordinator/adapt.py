"""Self-correction rules the coordinator applies while a sweep runs. Pure functions, unit-tested in isolation.

- DivergenceMonitor: abort a run mid-flight when its loss is non-finite or blows up past `factor` x its first value.
- lower_lr: after a divergence, retry once with half the learning rate.
- is_node_lost: the run died with its node (no RunResult / dispatch error), not because the job itself failed.
- propose_widening: if the best config sits at the edge of a searched range, propose one step beyond it.
"""
from __future__ import annotations

import math

LR_KEYS = ("lr", "learning_rate")
LOST_PREFIX = "node lost:"
LOAD_PREFIX = "node load changed:"


class DivergenceMonitor:
    def __init__(self, metric: str = "loss", factor: float = 5.0, min_steps: int = 2):
        self.metric, self.factor, self.min_steps = metric, factor, min_steps
        self.first: float | None = None

    def check(self, step: int, metrics: dict[str, float]) -> str | None:
        """Return an abort reason, or None to let the run continue."""
        value = metrics.get(self.metric)
        if value is None:
            return None
        if not math.isfinite(value):
            return f"{self.metric} became {value} at step {step}"
        if self.first is None:
            self.first = value
            return None
        if step >= self.min_steps and self.first > 0 and value > self.factor * self.first:
            return f"diverging: {self.metric} {value:.4g} > {self.factor:g}x initial {self.first:.4g} at step {step}"
        return None


def lower_lr(params: dict) -> dict | None:
    for key in LR_KEYS:
        value = params.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            return {**params, key: value / 2}
    return None


def is_node_lost(reason: str) -> bool:
    return reason.startswith(LOST_PREFIX)


def _numeric(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def propose_widening(tried: list[dict], best: dict, factor: float = 2.0,
                     keys: list[str] | None = None) -> list[tuple[str, dict]]:
    """Search dimensions are `keys` if given, else the keys the sweep actually varied."""
    proposals: list[tuple[str, dict]] = []
    seen = {tuple(sorted(cfg.items())) for cfg in tried}
    for key, value in best.items():
        if keys is not None and key not in keys:
            continue
        values = sorted({cfg[key] for cfg in tried if key in cfg and _numeric(cfg[key])})
        if not _numeric(value) or len(values) < 2 or value not in (values[0], values[-1]):
            continue
        lo, hi = values[0], values[-1]
        if value == hi:
            new = hi * factor if hi > 0 else hi + (hi - values[-2])
            edge = "upper"
        else:
            new = lo / factor if lo > 0 else lo - (values[1] - lo)
            edge = "lower"
        if isinstance(value, int):
            new = int(round(new))
        candidate = {**best, key: new}
        if new == value or tuple(sorted(candidate.items())) in seen:
            continue
        seen.add(tuple(sorted(candidate.items())))
        proposals.append((f"best {key}={value:g} is at the {edge} edge of tried range [{lo:g}, {hi:g}]; "
                          f"widening to {key}={new:g}", candidate))
    return proposals
