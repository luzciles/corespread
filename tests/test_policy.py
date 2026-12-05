"""Tests for corespread.policy — decision logic without touching real processes."""

from __future__ import annotations

import pytest

from corespread import affinity, policy, topology
from corespread.config import GameRule


def make_topo(numa_nodes=2, gpu_nodes=(0, 1)):
    """Topology fixture: 4 online CPUs, 2 NUMA nodes, GPUs on given nodes."""
    topo = topology.CpuTopology()
    topo.online = [0, 1, 2, 3]
    topo.node_cpus = {0: [0, 1], 1: [2, 3]}
    for cpu in topo.online:
        topo.siblings[cpu] = [cpu]  # no SMT in fixture
    for i, node in enumerate(gpu_nodes):
        topo.gpus.append(topology.GpuInfo(bdf=f"0000:0{i}:00.0", vendor="0x1002",
                                          device="0x7550", numa=node))
    return topo


class TestResolveNumaNode:
    def test_explicit_node(self):
        node, reason = policy.resolve_numa_node(GameRule(numa_node=1), make_topo())
        assert node == 1 and reason is None

    def test_explicit_missing_node(self):
        node, reason = policy.resolve_numa_node(GameRule(numa_node=9), make_topo())
        assert node is None and "does not exist" in reason

    def test_auto_unambiguous(self):
        topo = make_topo(gpu_nodes=(1,))
        node, reason = policy.resolve_numa_node(GameRule(numa_node=-1), topo)
        assert node == 1 and reason is None

    def test_auto_ambiguous_multi_gpu_nodes(self):
        topo = make_topo(gpu_nodes=(0, 1))
        node, reason = policy.resolve_numa_node(GameRule(numa_node=-1), topo)
        assert node is None
        assert "multiple NUMA nodes" in reason

    def test_auto_no_gpus(self):
        topo = make_topo(gpu_nodes=())
        node, reason = policy.resolve_numa_node(GameRule(numa_node=-1), topo)
        assert node is None and "no GPU" in reason

    def test_none_means_no_pinning(self):
        node, reason = policy.resolve_numa_node(GameRule(numa_node=None), make_topo())
        assert node is None and reason is None

    def test_auto_uses_primary_gpu_node(self):
        # Two GPU NUMA nodes, but a primary (display) GPU is known: auto must
        # follow the primary GPU instead of bailing out as ambiguous.
        topo = make_topo(gpu_nodes=(0, 1))
        topo.primary_gpu = next(g for g in topo.gpus if g.numa == 1)
        node, reason = policy.resolve_numa_node(GameRule(numa_node=-1), topo)
        assert node == 1 and reason is None

    def test_auto_primary_unknown_numa_falls_back(self):
        # Primary GPU whose NUMA node is unknown -> old ambiguous behaviour.
        topo = make_topo(gpu_nodes=(0, 1))
        topo.primary_gpu = topology.GpuInfo(bdf="0000:99:00.0", vendor="0x1002",
                                            device="0x7550", numa=None)
        node, reason = policy.resolve_numa_node(GameRule(numa_node=-1), topo)
        assert node is None and "multiple NUMA nodes" in reason

    def test_auto_primary_single_node_consistent(self):
        # Single GPU node that is also the primary -> same answer either way.
        topo = make_topo(gpu_nodes=(1,))
        topo.primary_gpu = topo.gpus[0]
        node, reason = policy.resolve_numa_node(GameRule(numa_node=-1), topo)
        assert node == 1 and reason is None


@pytest.fixture
def fake_process(monkeypatch):
    """Pretend pid 4242 exists with 3 threads; mask state is scriptable."""
    state = {"exists": True, "masks": {4242: [0, 1, 2, 3], 4243: [0, 1, 2, 3], 4244: [0, 1, 2, 3]},
             "set_calls": []}

    monkeypatch.setattr(affinity, "process_exists", lambda pid, proc="/proc": state["exists"])
    monkeypatch.setattr(affinity, "thread_ids", lambda pid, proc="/proc": sorted(state["masks"]))
    monkeypatch.setattr(affinity, "thread_masks", lambda pid, proc="/proc": dict(state["masks"]))
    monkeypatch.setattr(affinity, "get_affinity", lambda tid=None: [0, 1, 2, 3])

    def fake_set_all(pid, cpus, proc="/proc"):
        state["set_calls"].append((pid, sorted(cpus)))
        for tid in state["masks"]:
            state["masks"][tid] = sorted(cpus)
        return len(state["masks"])

    monkeypatch.setattr(affinity, "set_all_threads", fake_set_all)
    return state


class TestOptimize:
    def test_nothing_to_do(self, fake_process):
        topo = make_topo()
        res = policy.optimize(4242, GameRule(repair_affinity=True), topo)
        assert not res.changed
        assert any("already full" in s for s in res.skipped)
        assert fake_process["set_calls"] == []

    def test_repairs_restricted_threads(self, fake_process):
        fake_process["masks"][4243] = [0, 1]  # one thread restricted
        topo = make_topo()
        res = policy.optimize(4242, GameRule(repair_affinity=True), topo)
        assert res.changed
        assert any("repaired affinity on 3 threads" in a for a in res.actions)
        assert fake_process["set_calls"] == [(4242, [0, 1, 2, 3])]

    def test_dry_run_changes_nothing(self, fake_process):
        fake_process["masks"][4243] = [2]
        topo = make_topo()
        res = policy.optimize(4242, GameRule(repair_affinity=True), topo, dry_run=True)
        assert res.changed
        assert all("[dry-run]" in a for a in res.actions)
        assert fake_process["set_calls"] == []

    def test_pin_to_node(self, fake_process):
        topo = make_topo()
        res = policy.optimize(4242, GameRule(repair_affinity=False, numa_node=1), topo)
        assert res.changed
        assert any("pinned 3 threads to NUMA node 1" in a for a in res.actions)
        assert fake_process["set_calls"] == [(4242, [2, 3])]

    def test_pin_physical_only(self, fake_process):
        topo = make_topo()
        topo.siblings = {0: [0, 2], 1: [1, 3], 2: [0, 2], 3: [1, 3]}
        topo.node_cpus = {0: [0, 2], 1: [1, 3]}
        policy.optimize(4242, GameRule(repair_affinity=False, numa_node=1,
                                         numa_physical_only=True), topo)
        assert fake_process["set_calls"] == [(4242, [1])]  # rep of 1 and 3 is 1

    def test_gone_process(self, fake_process):
        fake_process["exists"] = False
        res = policy.optimize(4242, GameRule(), make_topo())
        assert not res.changed
        assert any("no longer exists" in s for s in res.skipped)

    def test_auto_numa_ambiguity_reported(self, fake_process):
        topo = make_topo(gpu_nodes=(0, 1))
        res = policy.optimize(4242, GameRule(repair_affinity=False, numa_node=-1), topo)
        assert any("multiple NUMA nodes" in s for s in res.skipped)

    def test_auto_numa_uses_primary_gpu(self, fake_process):
        # With a primary (display) GPU on node 1, auto NUMA must pin to node 1
        # rather than reporting ambiguity — the point of the primary-GPU feature
        # (games render there; a headless compute card on the other node is
        # deliberately ignored).
        topo = make_topo(gpu_nodes=(0, 1))
        topo.primary_gpu = next(g for g in topo.gpus if g.numa == 1)
        res = policy.optimize(4242, GameRule(repair_affinity=False, numa_node=-1), topo)
        assert any("pinned" in a and "NUMA node 1" in a for a in res.actions)
        assert fake_process["set_calls"] == [(4242, [2, 3])]
