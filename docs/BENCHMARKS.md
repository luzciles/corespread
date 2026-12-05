# Benchmarks & measurement methodology

## Honest status

**No public game benchmarks exist yet.** This project is at v0.4.0; the
claims in the README are deliberately conservative and derived from
kernel documentation plus on-machine verification, not from cherry-picked
FPS numbers. This page defines *how* to measure, so results are comparable
and reproducible — by you, on your machine.

## Why benchmarks are hard for this domain

1. **Game variance**: frame times swing with scene, weather, shader
   compilation, and online activity. A 2 % "improvement" can vanish in
   noise.
2. **GPU-bound at 4K**: on a powerful GPU the CPU often is not the
   bottleneck; affinity/NUMA changes then measurably do nothing. Measure
   at a resolution/settings where the CPU is the limiter (check with
   `corespread status --pid <game>` while playing: if one core pegs at
   ~100 % and the GPU is not saturated, you are CPU-bound).
3. **Thermals/boost**: Threadripper-class CPUs boost differently frame to
   frame. Use fixed governor, let the machine cool down, and repeat.

## Methodology (corespread `bench`)

```bash
# 1. Start the game, reach a repeatable scene (same spot, same settings).
# 2. Baseline:
corespread bench --pid $(pgrep -f <game>) --duration 60 --node 1 --json
# 3. Apply (or configure the rule in ~/.config/corespread/config.toml):
corespread pin --pid $(pgrep -f <game>) --node 1
# 4. Let the game settle (≥ 1 min), then measure again identically.
# 5. Repeat 3× per configuration; compare medians, not single runs.
```

What `bench` reports:
- per-core busy % before/after (bar chart + JSON),
- NUMA node average load before/after,
- whether the pin was actually applied (`applied: true/false`),
- the JSONL history file path for raw data.

## What to look at (in order)

1. **`corespread status --pid <game>`** — are threads restricted? Is load
   spread over both NUMA nodes while the GPU sits on one?
2. **Per-core spread after pinning** — all busy % should live on one
   node's CPUs.
3. **1 % lows / frame times** (MangoHud CSV logs, analyzed with
   `corespread analyze`, or Gamescope's built-in metrics) — the metric
   that matters for feel, not averages.

## Reference machine (for reproducing documented behavior)

| Component | Value |
|---|---|
| OS | Nobara Linux 44 (Fedora 44-based), kernel 7.3.x |
| CPU | AMD Ryzen Threadripper PRO 5955WX — 16 cores / 32 threads, 2 NUMA nodes |
| NUMA | node 0: CPUs 0-7,16-23 · node 1: CPUs 8-15,24-31 (distance 10/12) |
| GPU | 2× AMD Navi 48 `[1002:7550]` — `23:00.0` (primary, display) → node 1, `43:00.0` (headless compute) → node 0 |
| governor | `performance` (amd-pstate-epp) |

On this machine `--node -1` (auto) resolves to the **primary** GPU's node
(node 1); the headless compute card on node 0 is ignored, so auto is
unambiguous even though the GPUs span both nodes.

## Verified functional proofs (not performance claims)

These are reproducible on any ≥ 3-CPU Linux machine:

```bash
.venv/bin/pytest tests/test_affinity.py -v -k ChildProcess
```

proves the per-thread affinity loop works (TGID-only call provably does
not — see docs/HOW_IT_WORKS.md §2.2).
