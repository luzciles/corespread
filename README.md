# corespread

**Linux game CPU affinity & NUMA placement optimizer with measurable telemetry.**

corespread fixes what the OS layer can actually fix for games on Linux:
broken CPU affinity (threads stuck on a subset of cores), NUMA misplacement
(threads and GPU on different memory/controller nodes), and the lack of
measurement to verify any of it.

> **Honest scope.** corespread does **not** parallelize single-threaded
> programs — that is physically impossible on any OS (a thread runs on one
> core at a time; the Linux scheduler already spreads runnable threads
> across all cores by itself). See [docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md)
> for the kernel-level explanation. What corespread does is documented and
> tested — no magic, no cargo cult.

## Features

| Feature | What it does |
|---|---|
| **Affinity repair** | Detects processes whose threads are restricted to a subset of the online CPUs and restores the full mask — on **every** thread (the classic `taskset -p` / TGID-only approach silently misses worker threads; see [HOW_IT_WORKS](docs/HOW_IT_WORKS.md#the-affinity-discovery)) |
| **NUMA-aware pinning** | Places all threads of a game on the logical CPUs of one NUMA node — optionally the node the GPU sits on (`-1` = auto), optionally one logical CPU per physical core (`--physical-only`, no SMT) |
| **Game detection** | Matches processes by `/proc/<pid>/comm` globs **and** `/proc/<pid>/exe` path fragments (Steam/Proton reliable), case-insensitive |
| **Telemetry & bench** | Per-core busy % from `/proc/stat` (delta-based, USER_HZ-independent), JSONL history, before/after benchmark reports |
| **Watch daemon** | Re-applies rules periodically (catches late thread spawns — new threads inherit the mask of their creator) and **live-reloads config edits** within one interval — dashboard toggles, `scan --write` or hand edits need no daemon restart |
| **Steam auto-discovery** | `corespread scan` reads your Steam libraries (strictly read-only), finds each game's main executable, and proposes ready-made rules — anti-cheat titles and runtimes are skipped, unmounted libraries are reported |
| **Telemetry analysis** | `corespread analyze` reads MangoHud's invisible CSV logs of your real game sessions and classifies each game `gpu_bound` / `cpu_bound` / `mixed` — with an honest affinity recommendation per game |
| **Web dashboard** | `corespread ui` serves a stdlib-only single-page dashboard (default `127.0.0.1:8931`): rules with enable/disable + all-cores ↔ NUMA-pin toggles, live per-core telemetry, MangoHud blacklist management, and the analyze reports — every write goes through backup → write → reload-validation → automatic rollback |
| **Zero dependencies** | Pure Python stdlib (ctypes for `sched_setaffinity`, sysfs/procfs parsing, tomllib, `http.server`). Python ≥ 3.11, Linux only |

## What this does NOT do

- It does **not** turn a single-threaded game into a multi-threaded one.
- It does **not** change scheduling policy, priorities, or governor
  (use [GameMode](https://github.com/FeralInteractive/gamemode) for that;
  corespread complements it — GameMode has no NUMA placement and no
  affinity repair).
- It does **not** work on Windows or macOS.
- It will not help much on single-NUMA-node machines beyond affinity repair.

## Installation

```bash
# from a clone
git clone https://github.com/luzciles/corespread.git
cd corespread
python3 -m venv .venv
.venv/bin/pip install .

# or with pipx (isolated, adds `corespread` to PATH)
pipx install .
```

Requirements: Linux, Python ≥ 3.11, no root needed (affinity of your own
processes is adjustable without privileges).

## Quick start

```bash
# 1. See what the machine looks like (CPUs, NUMA nodes, GPU->node mapping)
corespread topology

# 2. Watch per-core utilization while a game runs
corespread status --duration 5

# 3. Inspect a process: threads, effective CPUs, restricted threads
corespread status --pid $(pgrep -f fallout4)

# 4. If threads are restricted: repair them (all threads, verified)
corespread repair --pid 12345

# 5. On multi-NUMA machines: pin the game to the primary GPU's NUMA node
corespread pin --pid 12345 --node 1
# or auto-detect the primary (display) GPU's node:
corespread pin --pid 12345 --node -1

# 6. Measure before/after to verify any change actually does something
corespread bench --pid 12345 --duration 30 --node 1

# 7. Auto-discover Steam games and propose rules (read-only by default)
corespread scan              # report: which games would get which rule
corespread scan --write      # append proposed rules to the config (backup first)

# 8. Analyze MangoHud CSV logs of your real sessions: CPU- vs GPU-bound
corespread analyze           # per-game classification + affinity advice
corespread analyze --csv ~/.local/state/mangohud/SomeGame_2026-12-06_21-00-00.csv

# 9. Web dashboard: view rules/telemetry/analysis, toggle them in the browser
corespread ui                     # http://127.0.0.1:8931 (localhost only)
corespread ui --host 0.0.0.0      # trusted LAN: also reachable from other devices
corespread ui --read-only         # serve without any write endpoints

# 10. Run as a daemon for all configured games
cp corespread.toml.example ~/.config/corespread/config.toml
$EDITOR ~/.config/corespread/config.toml
corespread watch
```

## Configuration

`~/.config/corespread/config.toml` (or `./corespread.toml`, or `--config`):

```toml
[daemon]
interval = 5.0
telemetry_dir = "~/.local/state/corespread"

[[games]]
# comm globs (kernel truncates comm to 15 chars!) and/or exe path fragments
patterns = ["fallout4*"]
exe_contains = ["steamapps/common/fallout 4"]
repair_affinity = true     # restore full mask when restricted
numa_node = -1             # -1 = GPU's node (auto), 0/1 = explicit, omit = no pinning
numa_physical_only = false # one logical CPU per physical core
```

Optional `[node_labels]` table (keys = NUMA node numbers) adds display-only
labels per node — shown by `corespread topology` (which also accepts
`--config`) and the dashboard, so every node is unambiguously identifiable
(physical cores / logical threads / local RAM / attached GPU):

```toml
[node_labels]
0 = "own RAM · GPU PCIe slot 6"
```

A running `corespread watch` **live-reloads** any config edit within one
interval; a missing or invalid file keeps the previous rules active.

See [`corespread.toml.example`](corespread.toml.example) for a fully
commented template including Proton examples and an anti-cheat warning.

### systemd user service (optional)

```bash
mkdir -p ~/.config/systemd/user
cp packaging/corespread.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now corespread.service
```

## How it works (short version)

1. **Detect** game processes via `/proc` (comm globs, exe fragments).
2. **Read topology** from sysfs: online CPUs, NUMA nodes, SMT siblings,
   GPU PCI addresses → NUMA nodes.
3. **Decide** per rule: repair (full online mask) and/or pin (one node's
   logical CPUs, optionally SMT-free).
4. **Apply** with `sched_setaffinity(2)` — per thread, iterating
   `/proc/<pid>/task/`, because setting the mask on the TGID alone does
   not reach worker threads of a running process (verified empirically;
   details in [docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md)).
5. **Measure** per-core utilization from `/proc/stat` deltas, log JSONL,
   produce before/after reports.

Full architecture: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Anti-cheat warning

Some online games (titles with kernel-level or aggressive user-space
anti-cheat) treat external affinity manipulation as tampering and **may
ban you**. Check the game's policy before configuring rules for it.
When in doubt: do not configure anti-cheat online games. corespread takes
no responsibility for bans.

## Development

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest          # 190+ tests, all offline (fake sysfs/proc trees)
.venv/bin/ruff check src tests
```

CI runs tests on Python 3.11/3.12/3.13 (GitHub Actions). See
[CONTRIBUTING.md](CONTRIBUTING.md).

## References

- Linux kernel scheduler design (CFS): <https://docs.kernel.org/scheduler/sched-design-CFS.html>
- `sched_setaffinity(2)` man page
- `taskset(1)` man page — "forcing a specific CPU affinity is useful only in certain applications"
- GameMode: <https://github.com/FeralInteractive/gamemode>

## License

[MIT](LICENSE) © 2026 luzcile
