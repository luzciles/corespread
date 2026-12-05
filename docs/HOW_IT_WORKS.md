# How it works — and what is physically impossible

This document explains the kernel-level facts corespread is built on. Every
claim below has a source (kernel docs, man pages) or is marked as an
empirical finding verified on the reference machine.

## 1. Why you cannot "spread one thread over all cores"

The original project idea was: *force the CPU load of any game onto all
cores, even if the game itself is single-threaded.* That is impossible —
not because a tool is missing, but because of how CPUs and the scheduler
work:

1. **A thread executes on exactly one logical CPU at any instant.**
   Parallelism comes from *multiple threads*, not from spreading one.
   (Source: any computer-architecture textbook; this is not Linux-specific.)

2. **The Linux scheduler (CFS) already distributes runnable threads
   across all available CPUs by itself.** CFS tracks a *virtual runtime*
   per task (`p->se.vruntime`, nanoseconds) in a red-black tree ordered by
   it; the task with the smallest virtual runtime (most "under-served") runs
   next. SMP load balancing moves tasks between runqueues so no CPU idles
   while another is overloaded.
   (Source: <https://docs.kernel.org/scheduler/sched-design-CFS.html> —
   "virtual runtime", `queue_task`/`dequeue_task`, "SMP load-balancing
   has been reworked … the runqueue-walking assumptions are gone".)

3. **Consequence:** if a game has 4 busy threads, the kernel already uses
   up to 4 cores. No tool can make those 4 threads use 32 cores. What a
   tool *can* do is remove artificial restrictions (affinity masks) and
   bad placement (NUMA) — that is corespread's scope.

The `taskset(1)` man page states the same from the other side: *"The Linux
scheduler also supports natural CPU affinity … forcing a specific CPU
affinity is useful only in certain applications."*

## 2. What IS fixable — and why games need it

### 2.1 Affinity bugs (corespread `repair`)

Some games, launchers, Wine/Proton prefixes, or previous manual tuning
leave a process with an affinity mask that covers only a *subset* of the
online CPUs (e.g. CPU 0–3 of 32). The scheduler can then never use the
other cores for that process, no matter how balanced the system is.
corespread detects exactly this (any thread whose mask does not contain
all online CPUs) and restores the full mask.

### 2.2 The affinity discovery (empirical, reference machine 2026-12-05)

Test setup: a Python child process with 4 threads, 32 logical CPUs
(AMD Threadripper PRO 5955WX, Nobara Linux, kernel 7.3.x).

| Step | Result |
|---|---|
| Initial state | all 4 threads: `0-31` |
| `taskset -p 0-3 <pid>` | **no effect** — all threads still `0-31` |
| `sched_setaffinity(TGID, {4,5})` | rc=0, but **only the TGID thread** changed to `4-5`; the 3 worker threads stayed `0-31` |
| Loop over `/proc/<pid>/task/*`, set each thread | **all 4 threads** → `4-5` ✓ |

Two lessons, both encoded in `corespread/affinity.py`:

1. Setting affinity on a *running multi-threaded process* requires the
   per-thread loop. `taskset -p` on the PID and a single
   `sched_setaffinity(pid, …)` call do not reliably reach worker threads.
2. `sched_setaffinity(TGID, …)` succeeds (rc=0) while silently affecting
   only one thread — a tool that trusts the return code alone would
   report false success.

Also relevant: the kernel's `cpu_set_t` is **1024 bits**
(`CPU_SET_SIZE` in `include/uapi/linux/sched.h`) = 128 bytes on 64-bit
platforms = 16 × `unsigned long`. Getting the struct size wrong makes the
kernel read past your buffer.

### 2.3 New threads

A thread inherits the affinity mask of its creating thread. So after a
repair, threads spawned *later* inherit the fixed mask — but threads that
already existed at repair time are only fixed by the per-thread loop.
`corespread watch` re-applies rules periodically to catch late spawners
and processes that re-restrict themselves.

### 2.4 NUMA locality (corespread `pin`)

On multi-node machines (Threadripper, EPYC, dual-socket), memory and PCIe
devices belong to NUMA nodes. A game whose GPU sits on node 1 but whose
worker threads are spread over both nodes pays cross-node memory latency
on every frame. Pinning all threads to the GPU's node keeps both on the
same memory controller.

Measured on the reference machine (`corespread topology`):

```
Online CPUs : 32  (0-31)
NUMA nodes  : 2
  node 0: cpus 0-7,16-23  (16 logical, 8 physical)
  node 1: cpus 8-15,24-31  (16 logical, 8 physical)
GPUs:
  0000:23:00.0  AMD dev 0x7550  -> NUMA node 1
  0000:43:00.0  AMD dev 0x7550  -> NUMA node 0
  primary GPU: 0000:23:00.0 -> NUMA node 1  (auto-pinning target)
```

Here the two GPUs sit on *different* nodes, but only one is the **primary**
GPU — the boot VGA, or the card with a connected display. `numa_node = -1`
(auto) therefore resolves to the primary GPU's node (node 1) and ignores
the headless compute card on node 0. Auto is only refused when no primary
GPU can be detected *and* the GPUs still span multiple nodes.

`--physical-only` pins to one logical CPU per physical core (SMT sibling
detection via `/sys/devices/system/cpu/cpuN/topology/thread_siblings_list`),
which can help cache-sensitive workloads at the cost of half the threads.

### 2.5 Measurement (corespread `status` / `bench`)

Per-core busy % = Δ(busy jiffies) / Δ(total jiffies) from `/proc/stat`,
computed between two snapshots (delta-based ⇒ independent of `USER_HZ`
and boot-time counters). Idle = `idle + iowait` fields. Without this,
"my optimizer made it faster" is unverifiable — corespread always gives
you the numbers, before and after, in the same report.

## 3. What corespread deliberately does NOT touch

- **Scheduling policy / priority / governor** — that is GameMode's job
  (nice, I/O priority, SCHED_ISO, CPU governor). Run both if you want.
- **Core parking / offline** — aggressive, risky, distro-level concern.
- **IRQ affinity** — system-wide, needs root, easy to shoot yourself in
  the foot; out of scope for a user-space game tool.

## Sources

- Kernel scheduler design: https://docs.kernel.org/scheduler/sched-design-CFS.html
- `sched_setaffinity(2)`: "A thread's CPU affinity mask determines the set
  of CPUs on which it is eligible to run."
- `taskset(1)`: natural CPU affinity; forcing affinity "useful only in
  certain applications"
- `include/uapi/linux/sched.h`: `CPU_SET_SIZE = 1024`
- GameMode README: https://github.com/FeralInteractive/gamemode
- Empirical affinity findings: this repo, `tests/test_affinity.py`
  (`TestChildProcessIntegration`) reproduces the per-thread-loop proof on
  any Linux machine with ≥ 3 CPUs.
