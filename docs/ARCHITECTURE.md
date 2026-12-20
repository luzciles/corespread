# Architecture

```
corespread
├── src/corespread/
│   ├── __init__.py      version
│   ├── __main__.py      python -m corespread
│   ├── topology.py      sysfs reader: CPUs, NUMA, SMT siblings, GPU→node
│   ├── affinity.py      sched_setaffinity(2) via ctypes; per-thread engine
│   ├── detector.py      /proc scanner: comm globs + exe fragments
│   ├── steam.py         Steam library scan: VDF/ACF parsing, exe heuristic
│   ├── config.py        TOML rules (tomllib), search order, validation
│   ├── policy.py        decision layer: repair / pin / skip, dry-run
│   ├── telemetry.py     /proc/stat deltas → per-core busy %, node averages
│   ├── analyze.py       MangoHud CSV analysis: bound classification, advice
│   └── cli.py           argparse: topology, status, repair, pin, bench, watch, scan, analyze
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

### 7. Discovery is read-only and safe by default

`corespread scan` never writes anywhere unless `--write` is passed, and
never touches Steam's own files. Generated rules are repair-only
(`repair_affinity = true`, no `numa_node`): pinning is a per-game decision
the user makes consciously, discovery must not make it silently. Entries
with anti-cheat markers (BattlEye, Easy Anti-Cheat, protected launchers)
are classified and skipped rather than written, because external affinity
manipulation can be treated as tampering by such games. Unmounted or moved
libraries are reported instead of failing the scan. `--write` creates a
timestamped backup first and re-reads the result through `config.load()`
so a malformed write can never leave a broken config behind (the backup is
restored on validation failure).

### 8. Analysis is a heuristic over logged data, not a measurement of the game

`corespread analyze` reads MangoHud CSVs — real-session data the user
already logs invisibly. Two honesty constraints shape it: `cpu_load` is
the **system-wide** load across all logical CPUs (a game using half the
machine reads ~50 %, not ~100 %), and logs contain menus and loading
screens. The classification thresholds (`analyze.py`: gpu_bound at avg
gpu_load ≥ 90 %, cpu_bound at avg cpu_load ≥ 60 % while gpu_load < 75 %)
are deliberately conservative, exported as named constants, and
documented as heuristics; fewer than 10 samples classify as
`insufficient-data` instead of guessing. The recommendation is always
repair-only (`repair_affinity = true`, no `numa_node`) — analyze advises,
it never changes anything itself.

### 9. The dashboard edits TOML as text, never re-serialises it

`corespread ui` (decision: build it, stdlib-only like the rest of the
project) needed to let users toggle rules and edit the MangoHud
`blacklist=` line without destroying the file. Re-serialising the parsed
`Config` dataclass would silently drop every comment — and the real
`config.toml` is heavily commented (rule rationale, scan headers, a
commented-out example block). So `ui.py` edits the file **line by line**:

- Rules are located by re-parsing `[[games]]` headers with `tomllib`,
  then mapping the header index back to the exact line range.
- Disabling a rule comments its whole block out with a `# [ui-off] `
  prefix; re-enabling strips exactly that prefix. The marker also keeps
  the commented-out example block in a stock config from being mistaken
  for a rule.
- Every write goes backup → write → `tomllib` reload validation →
  automatic rollback on failure — the same guard `scan --write` uses,
  now with the validation step made reusable via `config.load_text()`.
- Security model: no authentication (a local stdlib server cannot do it
  honestly), so the bind address is the guard: default `127.0.0.1`,
  `0.0.0.0` only when the user explicitly opts in, `--read-only` to
  remove all write endpoints. The write scope is limited to the corespread
  config and the MangoHud `blacklist=` line.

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

**Live config reload (v0.6.0):** `cmd_watch` re-parses `config.toml`
whenever its (mtime, size) key changes, so dashboard writes, `scan --write`
or hand edits take effect within one interval — no daemon restart. A missing
or invalid file keeps the previously loaded rules active and logs a warning
(`config_reloaded` events land in the telemetry JSONL).

## Data flow (scan mode)

```
libraryfolders.vdf ──> iter_libraries() ──> reachable steamapps dirs
                     (missing/unmounted reported, never fatal)
                            │
appmanifest_*.acf ──> installed_apps() ──> InstalledApp(appid, name,
                            │               installdir, StateFlags)
             find_main_exe(install_dir)
               rglob("*.exe") → lexical filter → exclusions
               (launchers, redists, crash handlers) → PE magic (MZ)
               → score = size + shipping bonus
                            │
              classify: runtime / anti-cheat / no-exe /
                        not-installed / duplicate / rule
                            │
   existing config.toml ──> mark_covered() (mirrors detector.matches())
                            │
              report (default) ─ or ─ --write:
                backup ─> append [[games]] ─> config.load() validates
                (backup restored on failure)
```

## Data flow (analyze mode)

```
~/.local/state/mangohud/*.csv ──> parse_session_file()
   name: <process>_<date>_<time>.csv  →  process / date / time
   3 header lines; column map from line 3; malformed rows skipped
                     │
        group by process ──> per-session Stats + per-game aggregate
                     │        (fps avg/min, frametime avg/p99,
                     │         cpu/gpu load, frozen-tail detection)
                     │
              classify(): gpu_bound / cpu_bound / mixed / insufficient
                     │
              report (default) ─ or ─ --json
```
