"""Per-core utilization telemetry from /proc/stat — stdlib only.

Usage pattern (the same one the ``bench`` subcommand uses):

    before = read_snapshot()
    time.sleep(seconds)
    after = read_snapshot()
    per_core = usage_between(before, after)   # core -> busy percent

All jiffy math is delta-based, so results are independent of the system's
USER_HZ and of boot-time counters.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

# /proc/stat cpuN line fields after the name:
# user nice system idle iowait irq softirq steal guest guest_nice
_FIELDS = 10
_IDLE_FIELDS = (3, 4)  # idle + iowait


@dataclass
class CpuSnapshot:
    """core id -> (busy_jiffies, total_jiffies) at sampling time."""

    cores: dict[int, tuple[int, int]] = field(default_factory=dict)
    timestamp: float = 0.0


def read_snapshot(proc: str | Path = "/proc") -> CpuSnapshot:
    """Sample per-core counters once."""
    snap = CpuSnapshot(timestamp=time.monotonic())
    text = (Path(proc) / "stat").read_text()
    for line in text.splitlines():
        if not line.startswith("cpu"):
            continue
        parts = line.split()
        name = parts[0]
        if name == "cpu":  # aggregate line — we want per-core
            continue
        try:
            vals = [int(v) for v in parts[1:]]
            core = int(name[3:])
        except ValueError:
            continue
        vals += [0] * (_FIELDS - len(vals))  # older kernels: fewer fields
        idle = sum(vals[i] for i in _IDLE_FIELDS)
        total = sum(vals)
        snap.cores[core] = (total - idle, total)
    return snap


def usage_between(before: CpuSnapshot, after: CpuSnapshot) -> dict[int, float]:
    """Busy percent per core between two snapshots (0.0 when idle/invalid)."""
    out: dict[int, float] = {}
    for core, (b_busy, b_total) in before.cores.items():
        if core not in after.cores:
            continue
        a_busy, a_total = after.cores[core]
        d_total = a_total - b_total
        d_busy = a_busy - b_busy
        out[core] = round(100.0 * d_busy / d_total, 1) if d_total > 0 else 0.0
    return out


def node_usage(per_core: dict[int, float], node_cpus: list[int]) -> float:
    """Average busy percent across the logical CPUs of one NUMA node."""
    vals = [per_core[c] for c in node_cpus if c in per_core]
    return round(sum(vals) / len(vals), 1) if vals else 0.0


def sample(interval: float, proc: str | Path = "/proc") -> dict[int, float]:
    """Convenience: snapshot, sleep ``interval`` seconds, return usage."""
    before = read_snapshot(proc)
    time.sleep(interval)
    after = read_snapshot(proc)
    return usage_between(before, after)
