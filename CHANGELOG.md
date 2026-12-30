# Changelog

All notable changes to this project are documented in this file.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed

- Prism scan hardening (30.12.2026): `set_all_threads()` now counts only
  threads whose mask actually changed (reads the current mask first),
  instead of reporting every successful syscall as a change.
- `policy.optimize()` no longer repairs to the full online mask before
  pinning to a NUMA node, and no longer falls back to the caller's own
  affinity mask when the online CPU list is unknown; a repair or pin
  that changes 0 threads is reported as skipped, not as an action.
- `affinity.py` loads libc lazily, so a missing `libc.so.6` raises a
  clear error on first use instead of crashing the package at import.

## [0.6.1] - 2026-12-20

### Fixed

- Dashboard narrow viewports (≤ 480 px): the stacked rules cards no
  longer rely on `table-layout: fixed` — with a fixed layout the
  percentage-width pin select collapsed to 18 px, so the table now
  switches to a pure block layout (`display: block` on table/tbody/tr)
  with the select capped at the card width.
- The block-layout row rule no longer outranks the `.hidden` utility
  class: closed detail panels stay hidden on load (previously all 14
  were visible at once on narrow screens); expand/collapse verified
  0 → 1 → 0 at 390 px, desktop table unchanged at 1280 px.

## [0.6.0] - 2026-12-20

### Added

- **Live config reload** in the watch daemon: `corespread watch` re-reads
  the config whenever the file changed (dashboard toggle, `scan --write`,
  hand edit) — effective within one interval, no service restart needed.
  A missing or broken file keeps the previous rules active and is reported.
- **Node labels** (`[node_labels]` config table, keys = node numbers):
  optional display-only text per NUMA node, shown by `corespread topology`
  (new `--config` option) and by the dashboard — pin dropdowns, system
  card and node-average badges. Makes it unambiguous which physical cores,
  logical threads and GPU belong to which node.
- Dashboard: the MangoHud analysis now renders inside the rules — every
  rule row expands (▸ next to the game name) into the measured stats of
  its games (class, sessions, samples, FPS, frametime, CPU/GPU load,
  recommendation). Games without a matching rule are collected in a
  collapsible "Weitere erkannte Prozesse ohne Regel" section; the
  separate analysis table was removed. `GET /api/analyze` gained
  `rule_matches` (rule index → games of that rule).

### Changed

- `corespread topology`: new total line (physical cores vs logical
  threads), node lines now say "logical threads / physical cores",
  optional node labels are appended; new `--config` option (for labels).
- Dashboard: the pin dropdown shows the thread count for "all cores" and
  the node labels; the system card lists per-node physical cores /
  threads; `scan --write` notes that a running watch daemon picks
  changes up within one interval (was: on its next start).
- Dashboard narrow viewports (≤ 480 px): the rules table stacks into
  labelled blocks instead of scrolling horizontally, and long paths
  (config, telemetry file, exe fragments) wrap cleanly.

### Fixed

- Node-average badges in the telemetry view never rendered: they looked up
  `busy["cpu<N>"]` while the API delivers plain core-number keys — fixed,
  badges now show e.g. "Node 0 Ø 13%" with the node label as tooltip.
- Dashboard layout on narrow viewports: the rules table no longer
  stretches every card to its min-content width (1170 px on a 390 px
  phone); the table now scrolls inside its own wrapper. Fix:
  `grid-template-columns: minmax(0, 1fr)` on `main` + `min-width: 0`
  on `.card`.

## [0.5.0] - 2026-12-06

### Added

- **Web dashboard** (`corespread ui`): a stdlib-only single-page app
  (`http.server`, no new dependencies) that shows rules, live telemetry,
  topology, the MangoHud blacklist and the `analyze` reports — and edits
  the rules. Per-rule toggles: enable/disable and all-cores ↔ NUMA-pin;
  rules can be added and removed; the MangoHud `blacklist=` line is
  editable from the UI. Every write goes through
  backup → write → reload-validation (`tomllib` re-parse) → automatic
  rollback, so a bad edit can never leave a broken config behind.
- `corespread ui` options: `--host` (default `127.0.0.1`; use `0.0.0.0`
  for a trusted LAN), `--port` (default 8931), `--config`, `--read-only`
  (serve without any write endpoints). The dashboard has **no
  authentication by design** — only expose it on networks you trust.
- `packaging/corespread-ui.service`: optional user service that binds
  `0.0.0.0:8931` and starts at login (same pattern as
  `hermes-webui.service`).
- `config.load_text()`: validate config text without touching the disk
  (used by the dashboard's reload validation).

### Changed

- TOML editing in the dashboard is line-based (`ui.py`), not
  re-serialisation: hand-written comments and rule ordering survive
  every UI edit. Disabling a rule comments its block out with a
  `# [ui-off]` marker instead of deleting it, so re-enabling restores
  the exact original lines.

## [0.4.0] - 2026-12-06

### Added

- **MangoHud CSV telemetry analysis** (`corespread analyze`): reads the
  invisible background logs written by MangoHud (`~/.local/state/mangohud`
  by default; `--dir` / `--csv` to override) and classifies each game from
  its real sessions: `gpu_bound`, `cpu_bound`, `mixed` or
  `insufficient-data`. Reports per game: fps avg/min, frametime avg/p99,
  system-wide cpu_load and gpu_load averages, the session list, and a
  frozen-tail note when a session ends paused. Every classification comes
  with an honest affinity recommendation (repair-only; no pinning for
  CPU-bound titles). `--json` prints a machine-readable report.
- Test suite for the analysis (`tests/test_analyze.py`): CSV parsing
  (real MangoHud 0.8.x layout, malformed rows, rejected files),
  statistics, classification thresholds incl. boundaries, frozen-tail
  detection, per-game grouping, and the CLI paths.

## [0.3.0] - 2026-12-05

### Added

- **Steam library auto-discovery** (`corespread scan`): read-only scan of
  all registered Steam libraries (`libraryfolders.vdf` + `appmanifest_*.acf`).
  For every installed game it locates the main executable with an
  engine-aware heuristic (UE5 `-Win64-Shipping` preference, launcher /
  redistributable / crash-handler exclusions, PE magic check), proposes
  ready-to-use `[[games]]` rules, and classifies each entry: `rule` (new
  rule proposed), `covered` (already matched by an existing rule),
  `runtime` (Proton / Steam Linux Runtime / redistributables),
  `anti-cheat` (flagged markers, skipped by default), `no-exe`,
  `not-installed`, `duplicate`. Unmounted libraries are reported, never
  fatal. `--write` appends the proposed rules to the config after a
  timestamped backup and re-reads the result for validation (backup is
  restored if validation fails); `--json` prints a machine-readable report.
- Substring-collision handling: when two games' executables have names
  where one is a substring of the other (e.g. `Subnautica` vs
  `SubnauticaZero`), the proposed `exe_contains` fragment is anchored to
  the install path so a rule can never match the wrong game.
- Test suite for discovery (`tests/test_steam.py`, fake Steam trees in
  `tmp_path`): VDF parser, library iteration with missing-library
  tolerance, manifest parsing, exe-heuristic calibration cases, rule
  rendering, and `--write` round-trip with backup restore.

## [0.2.0] - 2026-12-05

### Added

- **Primary-GPU detection** for unambiguous auto NUMA pinning on multi-GPU
  machines. The primary GPU is the boot VGA (`/sys/class/graphics/fb0`) or
  the first DRM connector reporting a connected display; headless compute
  cards (e.g. a dedicated LLM-inference GPU) are ignored. `corespread
  topology` now prints the primary GPU and marks it as the auto-pinning
  target.

### Changed

- `--node -1` (auto) now resolves to the **primary GPU's** NUMA node instead
  of refusing to guess when GPUs span multiple nodes. Single-GPU systems and
  an explicit `numa_node` behave exactly as before; auto is only refused when
  no primary GPU can be detected *and* the GPUs still span multiple nodes.

### Fixed

- systemd user service `Documentation` URL corrected to the canonical repo
  (`luzciles`, was `luzcile`).

## [0.1.0] - 2026-12-05

### Added

- Initial release.
- **Topology discovery** (`corespread topology`): online CPUs, NUMA nodes,
  SMT siblings, physical core counts, GPU PCI addresses → NUMA nodes
  (sysfs-based, read-only).
- **Affinity repair** (`corespread repair --pid|--all [--dry-run]`): restores
  the full online-CPU mask on every restricted thread of a process, via a
  per-thread `sched_setaffinity(2)` loop (see docs/HOW_IT_WORKS.md §2.2 for
  why TGID-only calls are insufficient).
- **NUMA-aware pinning** (`corespread pin --pid|--all [--node N] [--physical-only]`):
  pins all threads to one NUMA node; `--node -1` auto-detects the GPU's
  node and refuses to guess when GPUs span multiple nodes;
  `--physical-only` drops SMT siblings.
- **Process detection** by `/proc/<pid>/comm` globs and `/proc/<pid>/exe`
  path fragments (case-insensitive, Proton-safe).
- **Telemetry** (`corespread status [--pid] [--json] [--duration]`):
  per-core busy % from `/proc/stat` deltas, NUMA node averages, per-process
  thread mask report.
- **Benchmark reports** (`corespread bench --pid --duration --node`):
  before/after measurement with applied changes, JSONL history in
  `~/.local/state/corespread/`.
- **Watch daemon** (`corespread watch [--config] [--interval]`): periodic
  re-application of configured game rules (catches late thread spawns),
  JSONL logging.
- TOML configuration (`~/.config/corespread/config.toml`,
  `./corespread.toml`, or `--config`); commented template in
  `corespread.toml.example`.
- systemd **user** service template (`packaging/corespread.service`) —
  no root required.
- Test suite (pytest, 63 tests): fake sysfs/proc trees for offline testing
  of topology/detector/telemetry/config/policy; real-syscall affinity tests
  including a child-process per-thread proof; CLI smoke tests.
- GitHub Actions CI: ruff + pytest on Python 3.11/3.12/3.13, sdist/wheel
  build job.

[Unreleased]: https://github.com/luzciles/corespread/compare/v0.6.1...HEAD
[0.6.1]: https://github.com/luzciles/corespread/releases/tag/v0.6.1
[0.6.0]: https://github.com/luzciles/corespread/releases/tag/v0.6.0
[0.5.0]: https://github.com/luzciles/corespread/releases/tag/v0.5.0
[0.4.0]: https://github.com/luzciles/corespread/releases/tag/v0.4.0
[0.3.0]: https://github.com/luzciles/corespread/releases/tag/v0.3.0
[0.2.0]: https://github.com/luzciles/corespread/releases/tag/v0.2.0
[0.1.0]: https://github.com/luzciles/corespread/releases/tag/v0.1.0
