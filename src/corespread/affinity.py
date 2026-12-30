"""Per-thread CPU affinity via the sched_setaffinity(2)/sched_getaffinity(2)
system calls, implemented with ctypes over libc (no dependencies).

Empirical finding this module is built around (verified on Linux 7.x,
AMD Threadripper PRO 5955WX, 32 logical CPUs, 2026-12-05):

* ``sched_setaffinity(tgid, ...)`` changes ONLY the thread-group leader.
* ``taskset -p <mask> <pid>`` likewise does not reliably reach worker
  threads of an already-running process.
* Iterating ``/proc/<pid>/task/<tid>/`` and setting each thread
  individually DOES affect every thread — this is what games need.

New threads inherit the affinity mask of their creating thread, so a
thread that spawns workers after our repair would inherit the fixed mask.
Threads that already exist when we repair are fixed by the per-thread loop;
``watch`` mode re-applies periodically to catch late spawners.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
from pathlib import Path

# Kernel cpu_set_t is 1024 bits (CPU_SET_SIZE in include/uapi/linux/sched.h)
# = 128 bytes on 64-bit platforms = 16 unsigned longs. Getting this size
# wrong means the kernel reads past our buffer — verified empirically that
# 16 x c_ulong works on x86_64 (2026-12-05).
_CPU_SET_BYTES = 128
_ULONG_BYTES = ctypes.sizeof(ctypes.c_ulong)
_ULONG_BITS = _ULONG_BYTES * 8


class _CpuSet(ctypes.Structure):
    _fields_ = [("bits", ctypes.c_ulong * (_CPU_SET_BYTES // _ULONG_BYTES))]


_libc = None
_libc_error: OSError | None = None


def _get_libc() -> ctypes.CDLL:
    """Lazy libc load — a missing libc must not crash the whole package
    at import time, only the affinity calls that actually need it."""
    global _libc, _libc_error
    if _libc is None and _libc_error is None:
        try:
            _libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6", use_errno=True)
        except OSError as exc:
            _libc_error = exc
    if _libc is None:
        raise RuntimeError(f"libc unavailable for sched_setaffinity: {_libc_error}")
    return _libc


def _check(rc: int, fn: str) -> None:
    if rc != 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err), fn)


def mask_from_cpus(cpus: list[int] | set[int]) -> _CpuSet:
    """Build a cpu_set_t bitmask from a list of logical CPU ids."""
    m = _CpuSet()
    for c in cpus:
        if c < 0 or c >= _CPU_SET_BYTES * 8:
            raise ValueError(f"CPU {c} out of supported range (0..{_CPU_SET_BYTES * 8 - 1})")
        m.bits[c // _ULONG_BITS] |= 1 << (c % _ULONG_BITS)
    return m


def cpus_from_mask(m: _CpuSet) -> list[int]:
    """Inverse of :func:`mask_from_cpus` — sorted list of set CPU ids."""
    out: list[int] = []
    for i, word in enumerate(m.bits):
        b = word
        bit = 0
        while b:
            if b & 1:
                out.append(i * _ULONG_BITS + bit)
            b >>= 1
            bit += 1
    return sorted(out)


def get_affinity(tid: int | None = None) -> list[int]:
    """CPU affinity of one thread (``tid=None`` -> calling thread)."""
    m = _CpuSet()
    rc = _get_libc().sched_getaffinity(
        0 if tid is None else tid, ctypes.c_size_t(_CPU_SET_BYTES), ctypes.byref(m)
    )
    _check(rc, "sched_getaffinity")
    return cpus_from_mask(m)


def set_affinity(cpus: list[int] | set[int], tid: int | None = None) -> None:
    """Set the CPU affinity of one thread (``tid=None`` -> calling thread)."""
    m = mask_from_cpus(cpus)
    rc = _get_libc().sched_setaffinity(
        0 if tid is None else tid, ctypes.c_size_t(_CPU_SET_BYTES), ctypes.byref(m)
    )
    _check(rc, "sched_setaffinity")


def thread_ids(pid: int, proc: str | Path = "/proc") -> list[int]:
    """All thread ids (TIDs) of a process, from /proc/<pid>/task/."""
    task_dir = Path(proc) / str(pid) / "task"
    try:
        return sorted(int(t.name) for t in task_dir.iterdir() if t.name.isdigit())
    except OSError:
        return []


def process_exists(pid: int, proc: str | Path = "/proc") -> bool:
    return (Path(proc) / str(pid)).is_dir()


def thread_masks(pid: int, proc: str | Path = "/proc") -> dict[int, list[int]]:
    """tid -> affinity mask for every readable thread of ``pid``."""
    masks: dict[int, list[int]] = {}
    for tid in thread_ids(pid, proc):
        try:
            masks[tid] = get_affinity(tid)
        except OSError:
            continue  # thread vanished or not permitted — skip
    return masks


def effective_cpus(pid: int, proc: str | Path = "/proc") -> list[int]:
    """Union of all thread masks — the CPUs the process can actually use."""
    union: set[int] = set()
    for mask in thread_masks(pid, proc).values():
        union.update(mask)
    return sorted(union)


def set_all_threads(pid: int, cpus: list[int] | set[int], proc: str | Path = "/proc") -> int:
    """Set affinity for EVERY thread of ``pid``; returns threads actually changed.

    Only threads whose current mask differs from ``cpus`` are written and
    counted, so the return value is a real change count, not an attempt
    count. Threads that vanish mid-loop are skipped silently — re-running
    is safe and idempotent, which is exactly what watch mode relies on.
    """
    changed = 0
    wanted = set(cpus)
    for tid in thread_ids(pid, proc):
        try:
            if set(get_affinity(tid)) == wanted:
                continue
            set_affinity(cpus, tid)
            changed += 1
        except OSError:
            continue
    return changed


def restricted_threads(
    pid: int, allowed: list[int] | set[int], proc: str | Path = "/proc"
) -> dict[int, list[int]]:
    """Threads whose mask does not cover all ``allowed`` CPUs.

    These are the repair candidates: the process restricted itself (or was
    restricted externally) so that some threads cannot use every allowed CPU.
    """
    allowed_set = set(allowed)
    out: dict[int, list[int]] = {}
    for tid, mask in thread_masks(pid, proc).items():
        mask_set = set(mask)
        if mask_set and not allowed_set <= mask_set:
            out[tid] = mask
    return out
