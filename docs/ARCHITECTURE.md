# Architecture

```
corespread
├── src/corespread/
│   ├── __init__.py      version
│   ├── __main__.py      python -m corespread
│   ├── topology.py      sysfs reader: CPUs, NUMA, SMT siblings, GPU→node
│   ├── affinity.py      sched_setaffinity(2) via ctypes; per-thread engine
│   ├── detector.py      /proc scanner: comm globs + exe fragments
│   ├── config.py        TOML rules (tomllib), search order, validation
│   ├── policy.py        decision layer: repair / pin / skip, dry-run
│   ├── telemetry.py     /proc/stat deltas → per-core busy %, node averages
│   └── cli.py           argparse: topology, status, repair, pin, bench, watch
├── tests/               pytest; fake sysfs/proc trees; child-process proof
├── docs/                this file, HOW_IT_WORKS.md, BENCHMARKS.md
├── packaging/           systemd user service
└── .github/workflows/   CI: ruff + pytest on py3.11/3.12/3.13 + build
```

## Design decisions

### 1. Stdlib only — zero runtime dependencies

`ctypes` covers `sched_setaffinity`/`sched_getaffinity`; `tomllib` covers
config; sysfs/procfs parsing is ~50 lines each. Rationale: a gaming tool
must not break when pip packages change, and RPM packaging stays trivial
(no dependency hell). Python ≥ 3.11 is required solely for `tomllib`.

### 2. Everything testable offline

`topology.load(sysfs)`, `telemetry.read_snapshot(proc)`,
`detector.iter_processes(proc)` and `affinity.*` all take an injectable
root. Tests build fake `/sys` and `/proc` trees in `tmp_path` — no root,
no special hardware, no games needed. The one real-syscall integration
test (`TestChildProcessIntegration`) spawns a trivial child and always
restores state.

### 3. Policy separated from mechanism

`policy.optimize(pid, rule, topo, dry_run)` is a pure decision function
over injected topology; it never touches the CLI. `resolve_numa_node`
encodes the auto-node semantics (`None` = no pinning, `-1` = primary GPU's
node when detectable, else the single GPU node if unambiguous, `>= 0` =
explicit) in one place, with explicit skip reasons that surface in the CLI
and telemetry.

### 4. Never trust a return code alone

The empirical finding (docs/HOW_IT_WORKS.md §2.2) drove the design:
`rc == 0` from `sched_setaffinity(TGID)` does not mean all threads are
fixed. corespread therefore always applies per-thread and re-reads state
(`thread_masks`) instead of assuming success.

### 5. Idempotent, re-appliable

Every action is safe to repeat: repair only touches threads whose mask
lacks online CPUs; pin re-writes the same mask; vanished threads are
skipped silently. That is what makes `watch` (and the systemd service)
viable without state files.

### 6. Telemetry as JSONL, never in the repo

`watch`/`bench` write to `~/.local/state/corespread/corespread-*.jsonl`
(configurable). `.gitignore` excludes `*.jsonl` and `telemetry/`.

## Data flow (watch mode)

```
config.toml ──> Config(games=[GameRule…])
                     │
   /proc scan ──> detector.find(rule) ──> GameProcess(pid, comm, exe)
                     │
   sysfs read ──> topology.load()  (once per daemon start)
                     │
              policy.optimize(pid, rule, topo)
                     │  repair: affinity.set_all_threads(pid, online)
                     │  pin:    affinity.set_all_threads(pid, node_cpus)
                     │
              telemetry.sample(interval) ──> JSONL log
```
