# Contributing

Thanks for considering a contribution!

## Ground rules

1. **Read [docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md) first.** Features
   that contradict the kernel-level facts documented there (e.g.
   "parallelize a single thread") will not be accepted — that scope is
   deliberate and honest.
2. **Measurements over claims.** Any performance-related change needs a
   reproducible measurement (use `corespread bench`, document the machine).
3. **No root, no system-wide side effects** unless explicitly designed
   and discussed in an issue first.

## Development setup

```bash
git clone https://github.com/luzciles/corespread.git
cd corespread
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

Requires Python ≥ 3.11 (`tomllib`).

## Before you open a PR

```bash
.venv/bin/pytest                # must pass fully
.venv/bin/ruff check src tests  # must be clean
```

- Tests must run **offline** (no root, no games, no special hardware).
  Use the fake-tree fixtures (`tests/test_topology.py`,
  `tests/test_detector.py`, `tests/test_telemetry.py`) as a pattern.
- Real syscalls are acceptable only in the style of
  `tests/test_affinity.py::TestChildProcessIntegration`: spawn a trivial
  child, always restore state in `finally`.
- New user-visible behavior needs a test and a CHANGELOG entry.

## Commit style

- Imperative subject, ≤ 72 chars: `add NUMA auto-detect for single-GPU systems`
- Body explains *why*, not *what* (the diff shows the what).
- One logical change per commit; rebase/squash before requesting review.

## Reporting issues

Please include: output of `corespread topology`, your kernel version
(`uname -r`), the game/Proton version, and the exact corespread command
you ran. Logs from `~/.local/state/corespread/*.jsonl` help a lot.
