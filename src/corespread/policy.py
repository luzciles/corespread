"""Optimization decisions and their application.

This is where the honest scope of corespread lives: every action here is
something the OS layer can actually do. We never claim to parallelize a
single-threaded program — see docs/HOW_IT_WORKS.md for why that is
physically impossible and what the kernel already does by default.

Actions:
* repair  — restore the full online CPU mask on every thread of a process
            whose affinity was restricted to a subset (affinity-bug fix).
* pin     — place every thread on the logical CPUs of one NUMA node
            (optionally one per physical core), for GPU-locality.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import affinity, topology
from .config import GameRule


@dataclass
class OptimizeResult:
    pid: int
    actions: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.actions)


def resolve_numa_node(rule: GameRule, topo: topology.CpuTopology) -> tuple[int | None, str | None]:
    """Resolve a rule's numa_node setting. Returns (node, reason_if_skipped)."""
    if rule.numa_node is None:
        return None, None
    if rule.numa_node >= 0:
        if rule.numa_node not in topo.node_cpus:
            return None, f"NUMA node {rule.numa_node} does not exist on this machine"
        return rule.numa_node, None
    # numa_node == -1 -> auto. Prefer the PRIMARY (display / boot-VGA) GPU's
    # NUMA node: games render on that card, while a headless compute GPU (e.g.
    # a dedicated LLM-inference card) is deliberately ignored. Falls back to
    # the previous behaviour when no primary GPU could be detected.
    pg = topo.primary_gpu
    if pg is not None and pg.numa is not None and pg.numa in topo.node_cpus:
        return pg.numa, None
    gpu_nodes = topo.gpu_nodes()
    if len(gpu_nodes) == 1:
        return next(iter(gpu_nodes)), None
    if not gpu_nodes:
        return None, "auto NUMA: no GPU with known NUMA affinity found"
    return None, (
        "auto NUMA: GPUs span multiple NUMA nodes "
        f"({sorted(gpu_nodes)}) and no primary GPU was detected — "
        f"set numa_node explicitly in the config"
    )


def optimize(
    pid: int,
    rule: GameRule,
    topo: topology.CpuTopology,
    proc: str = "/proc",
    dry_run: bool = False,
) -> OptimizeResult:
    """Apply a game rule to one process. Never raises on per-thread errors."""
    result = OptimizeResult(pid=pid)

    if not affinity.process_exists(pid, proc):
        result.skipped.append(f"process {pid} no longer exists")
        return result

    # Resolve NUMA first: when pinning runs, it sets the final mask, so a
    # preceding full-mask repair would be overwritten immediately.
    node, skip_reason = resolve_numa_node(rule, topo)

    # 1) Affinity repair (only when no NUMA pin follows)
    if rule.repair_affinity and node is None:
        if not topo.online:
            result.skipped.append("online CPU list unknown — affinity repair skipped")
        else:
            online = topo.online
            restricted = affinity.restricted_threads(pid, online, proc)
            if restricted:
                detail = (
                    f"{len(restricted)}/{len(affinity.thread_ids(pid, proc))} threads "
                    f"restricted to a subset of the {len(online)} online CPUs"
                )
                if dry_run:
                    result.actions.append(f"[dry-run] would repair affinity: {detail}")
                else:
                    n = affinity.set_all_threads(pid, online, proc)
                    if n:
                        result.actions.append(f"repaired affinity on {n} threads ({detail})")
                    else:
                        result.skipped.append("affinity repair: no threads changed (process may have exited)")
            else:
                result.skipped.append("affinity already full — nothing to repair")

    # 2) NUMA pinning
    if node is None:
        if skip_reason:
            result.skipped.append(skip_reason)
    else:
        cpus = list(topo.node_cpus[node])
        if rule.numa_physical_only:
            cpus = topo.physical_cores(cpus)
        target = f"NUMA node {node} ({len(cpus)} logical CPUs"
        target += ", physical cores only)" if rule.numa_physical_only else ")"
        if dry_run:
            result.actions.append(f"[dry-run] would pin threads to {target}")
        else:
            n = affinity.set_all_threads(pid, cpus, proc)
            if n:
                result.actions.append(f"pinned {n} threads to {target}")
            else:
                result.skipped.append(f"NUMA pin: no threads changed ({target})")

    return result
