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

Hardware-Fakten kommen nur aus dem System (sysfs, /proc/stat, libc-Syscalls) — stdlib/ctypes, keine Fremd-Änderung. Affinität ist der eigentliche Eingriff.

## Shape

- `topology.py`: `CpuTopology`, `GpuInfo`, `load()` — Topologie + NUMA + GPU-zu-NUMA aus sysfs.
- `telemetry.py`: `CpuSnapshot`, `read_snapshot`, `usage_between`, `sample` — Per-Core-Auslastung aus /proc/stat.
- `affinity.py`: `set_affinity`, `get_affinity`, `mask_from_cpus`, `cpus_from_mask`, `thread_ids` — Thread-Affinität über libc (ctypes).

Citations: `src/corespread/topology.py`, `src/corespread/telemetry.py`, `src/corespread/affinity.py`

## Connected to

- **owns:** –
- **owned-by:** –
- **joins:** `decision/` (policy nutzt Topologie für NUMA-Entscheid), `surface/` (CLI `topology`)
- **looks-like-but-is-not:** `analyze.py` (MangoHud-CSV, nicht Live-Hardware)

## If you change this

- **Hits:** `policy.py`, `cli.py`, `tests/test_topology.py`, `tests/test_telemetry.py`, `tests/test_affinity.py`
- **Does not hit:** `detector.py`, `steam.py`, `config.py`

## Surfaces

| Surface | Role |
|---|---|
| `policy.py` | liest Topologie |
| `cli.py` | zeigt Topologie |

## See

- Source: `src/corespread/topology.py`, `src/corespread/telemetry.py`, `src/corespread/affinity.py`
