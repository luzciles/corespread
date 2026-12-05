"""Tests for corespread.telemetry with a fake /proc/stat.

All expected percentages are computed by hand in the comments so the math
is visible and reviewable.
"""

from __future__ import annotations

import pytest

from corespread import telemetry


def _write_stat(root, lines):
    (root / "stat").parent.mkdir(parents=True, exist_ok=True)
    (root / "stat").write_text("\n".join(lines) + "\n")


# Field order: user nice system idle iowait irq softirq steal guest guest_nice
STAT_V1 = [
    "cpu  10 0 10 78 2 0 0 0 0 0",       # aggregate — must be ignored
    "cpu0 10 0 10 78 2 0 0 0 0 0",        # busy=20  total=100
    "cpu1 0 0 0 99 1 0 0 0 0 0",          # busy=0   total=100
    "cpu2 1 1 1",                          # short line: busy=3 total=3 -> 100%
]
STAT_V2 = [
    "cpu  35 0 35 187 3 0 0 0 0 0",
    "cpu0 30 0 30 138 2 0 0 0 0 0",       # busy=60  total=200 -> delta 40/100 = 40.0%
    "cpu1 5 0 5 189 1 0 0 0 0 0",         # busy=10  total=200 -> delta 10/100 = 10.0%
    "cpu2 2 2 2",                          # busy=6   total=6   -> delta 3/3   = 100.0%
]


class TestReadSnapshot:
    def test_parses_cores(self, tmp_path):
        _write_stat(tmp_path, STAT_V1)
        snap = telemetry.read_snapshot(tmp_path)
        assert set(snap.cores) == {0, 1, 2}
        assert snap.cores[0] == (20, 100)   # busy, total
        assert snap.cores[1] == (0, 100)
        assert snap.cores[2] == (3, 3)      # short line padded with zeros

    def test_ignores_aggregate_line(self, tmp_path):
        _write_stat(tmp_path, STAT_V1)
        snap = telemetry.read_snapshot(tmp_path)
        # aggregate "cpu" line must not produce a bogus core entry
        assert all(k >= 0 for k in snap.cores)
        assert len(snap.cores) == 3


class TestUsageBetween:
    def test_hand_computed_percentages(self, tmp_path):
        _write_stat(tmp_path, STAT_V1)
        before = telemetry.read_snapshot(tmp_path)
        _write_stat(tmp_path, STAT_V2)
        after = telemetry.read_snapshot(tmp_path)
        usage = telemetry.usage_between(before, after)
        # cpu0: (60-20)/(200-100) = 40/100 = 40.0%
        assert usage[0] == 40.0
        # cpu1: (10-0)/(200-100) = 10/100 = 10.0%
        assert usage[1] == 10.0
        # cpu2: (6-3)/(6-3) = 100.0%
        assert usage[2] == 100.0

    def test_no_delta_is_zero(self, tmp_path):
        _write_stat(tmp_path, STAT_V1)
        snap = telemetry.read_snapshot(tmp_path)
        assert telemetry.usage_between(snap, snap) == {0: 0.0, 1: 0.0, 2: 0.0}

    def test_core_vanished(self, tmp_path):
        _write_stat(tmp_path, STAT_V1)
        before = telemetry.read_snapshot(tmp_path)
        _write_stat(tmp_path, ["cpu0 10 0 10 78 2 0 0 0 0 0"])
        after = telemetry.read_snapshot(tmp_path)
        assert set(telemetry.usage_between(before, after)) == {0}


class TestNodeUsage:
    def test_average(self):
        per_core = {0: 40.0, 1: 10.0, 2: 0.0}
        assert telemetry.node_usage(per_core, [0, 1]) == 25.0
        assert telemetry.node_usage(per_core, [0, 1, 2]) == pytest.approx(16.7, abs=0.1)

    def test_missing_and_empty(self):
        assert telemetry.node_usage({0: 50.0}, [0, 99]) == 50.0
        assert telemetry.node_usage({}, [0, 1]) == 0.0
