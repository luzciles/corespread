# Changelog

All notable changes to this project are documented in this file.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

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

[Unreleased]: https://github.com/luzciles/corespread/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/luzciles/corespread/releases/tag/v0.1.0
