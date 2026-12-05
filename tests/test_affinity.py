"""Tests for corespread.affinity — mask math, syscalls, /proc handling.

Includes real-syscall integration tests (self + child process); they only
touch the test process's own affinity and always restore it.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time

import pytest

from corespread import affinity


class TestMaskMath:
    def test_roundtrip(self):
        cpus = [0, 1, 7, 16, 31, 63, 64, 100]
        assert affinity.cpus_from_mask(affinity.mask_from_cpus(cpus)) == cpus

    def test_empty(self):
        assert affinity.cpus_from_mask(affinity.mask_from_cpus([])) == []

    def test_out_of_range_raises(self):
        with pytest.raises(ValueError):
            affinity.mask_from_cpus([affinity._CPU_SET_BYTES * 8])
        with pytest.raises(ValueError):
            affinity.mask_from_cpus([-1])

    def test_struct_size_matches_kernel(self):
        # kernel cpu_set_t = 1024 bits; on 64-bit platforms that is 128 bytes
        import ctypes

        assert ctypes.sizeof(affinity._CpuSet) == affinity._CPU_SET_BYTES


class TestSelfAffinity:
    def test_get_set_restore(self):
        original = affinity.get_affinity(0)  # calling thread
        assert original, "test process must have at least one CPU"
        subset = original[:1]
        try:
            affinity.set_affinity(subset, 0)
            assert affinity.get_affinity(0) == subset
        finally:
            affinity.set_affinity(original, 0)
        assert affinity.get_affinity(0) == original

    def test_thread_ids_self(self):
        tids = affinity.thread_ids(os.getpid())
        assert os.getpid() in tids

    def test_thread_ids_missing_pid(self):
        assert affinity.thread_ids(2**31 - 1) == []

    def test_restricted_threads_logic(self, monkeypatch):
        fake = {10: [0, 1, 2, 3], 11: [0, 1]}
        monkeypatch.setattr(affinity, "thread_masks", lambda pid, proc="/proc": fake)
        # thread 10 has the full allowed mask -> not restricted;
        # thread 11 misses CPUs 2,3 -> restricted
        assert affinity.restricted_threads(1, [0, 1, 2, 3]) == {11: [0, 1]}
        # allowed now includes CPU 4: BOTH threads miss it -> both restricted
        assert affinity.restricted_threads(1, [0, 1, 2, 3, 4]) == {10: [0, 1, 2, 3], 11: [0, 1]}
        # allowed=[5]: no thread has CPU 5 -> both restricted
        assert affinity.restricted_threads(1, [5]) == {10: [0, 1, 2, 3], 11: [0, 1]}


class TestChildProcessIntegration:
    def test_set_all_threads_reaches_every_thread(self):
        """The core empirical guarantee: per-thread loop hits ALL threads."""
        full = sorted(set(affinity.get_affinity(0)))
        if len(full) < 3:
            pytest.skip("needs >=3 CPUs to make a meaningful subset")
        child = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(10)"],
        )
        try:
            time.sleep(0.5)
            target = full[:2]
            n = affinity.set_all_threads(child.pid, target)
            assert n >= 1
            masks = affinity.thread_masks(child.pid)
            assert masks, "child must have readable threads"
            assert all(m == target for m in masks.values()), masks
            # every thread now counts as restricted vs. the full mask
            restricted = affinity.restricted_threads(child.pid, full)
            assert len(restricted) == len(masks)
            assert affinity.effective_cpus(child.pid) == target
        finally:
            child.terminate()
            child.wait(timeout=5)

    def test_process_exists(self):
        assert affinity.process_exists(os.getpid())
        assert not affinity.process_exists(2**31 - 1)
