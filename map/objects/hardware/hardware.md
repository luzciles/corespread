---
type: object
cluster: hardware
universe: live
status: verified
entity: src/corespread/topology.py
---

# Hardware (topology.py + telemetry.py + affinity.py)

Liest CPU-Topologie, NUMA-Layout und GPU-Zuordnung aus sysfs, misst Per-Core-Auslastung aus /proc/stat und setzt Thread-Affinität per sched_setaffinity.

## Why this shape

Hardware-Fakten kommen nur aus dem System (sysfs, /proc/stat, libc-Syscalls) — stdlib/ctypes, keine Fremd-Änderung. Affinität ist der eigentliche Eingriff: empirisch nur das Setzen pro Thread (`/proc/<pid>/task/<tid>/`) erreicht alle Threads, nicht `sched_setaffinity(tgid, …)`.

## Shape

- `topology.py`: `CpuTopology`, `GpuInfo`, `load()` — Topologie + NUMA + GPU-zu-NUMA aus sysfs (`online`, `nodeN/cpulist`, `thread_siblings_list`, `numa_node`). Sysfs-Root konfigurierbar, damit testbar.
- `telemetry.py`: `CpuSnapshot`, `read_snapshot`, `usage_between`, `sample` — Per-Core-Auslastung aus `/proc/stat`, delta-basierte Jiffy-Mathematik (unabhängig von USER_HZ).
- `affinity.py`: `set_affinity`, `get_affinity`, `mask_from_cpus`, `cpus_from_mask`, `thread_ids`, `set_all_threads`, `restricted_threads`, `effective_cpus` — Thread-Affinität über libc (ctypes). `set_all_threads()` setzt jeden Thread einzeln.

Citations: `src/corespread/topology.py:1-12`, `src/corespread/telemetry.py:1-11`, `src/corespread/affinity.py:1-17`

## Connected to

- **owns:** –
- **owned-by:** –
- **joins:** `decision/` (policy nutzt Topologie + `set_all_threads`), `surface/` (CLI `topology`, `status`)
- **looks-like-but-is-not:** `analyze.py` (MangoHud-CSV, nicht Live-Hardware)

## If you change this

- **Hits:** `policy.py`, `cli.py`, `tests/test_topology.py`, `tests/test_telemetry.py`, `tests/test_affinity.py`
- **Does not hit:** `detector.py`, `steam.py`, `config.py`

## Surfaces

| Surface | Role |
|---|---|
| `policy.py` | liest Topologie, setzt Affinität |
| `cli.py` | zeigt Topologie |

## See

- Source: `src/corespread/topology.py`, `src/corespread/telemetry.py`, `src/corespread/affinity.py`
