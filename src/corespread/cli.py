"""Command-line interface for corespread.

Subcommands:
    topology  show CPU/NUMA/GPU topology of this machine
    status    per-core utilization + affinity overview (optionally --pid)
    repair    restore full CPU affinity for all threads of a process
    pin       pin all threads of a process to one NUMA node
    bench     measure per-core utilization before/after an optimization
    watch     daemon: detect configured games, optimize, log telemetry
    scan      discover installed Steam games and propose config rules
    analyze   classify MangoHud CSV logs: CPU- vs GPU-bound per game
    ui        web dashboard: rules, telemetry, analysis (guarded writes)
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from . import (
    __version__,
    affinity,
    analyze,
    config,
    detector,
    policy,
    steam,
    telemetry,
    topology,
    ui,
)

# ---------------------------------------------------------------- helpers

def _bar(pct: float, width: int = 30) -> str:
    filled = int(round(pct / 100.0 * width))
    return "█" * filled + "░" * (width - filled)


def _fmt_cpus(cpus: list[int]) -> str:
    """Compact range notation: [0,1,2,3,8] -> '0-3,8'."""
    if not cpus:
        return "(none)"
    parts: list[str] = []
    start = prev = cpus[0]
    for c in cpus[1:]:
        if c == prev + 1:
            prev = c
            continue
        parts.append(str(start) if start == prev else f"{start}-{prev}")
        start = prev = c
    parts.append(str(start) if start == prev else f"{start}-{prev}")
    return ",".join(parts)


def _state_dir(cfg: config.Config) -> Path:
    d = Path(cfg.telemetry_dir).expanduser()
    d.mkdir(parents=True, exist_ok=True)
    return d


def _log_line(state_dir: Path, record: dict) -> Path:
    name = time.strftime("corespread-%Y%m%d.jsonl", time.localtime())
    path = state_dir / name
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    return path


def _config_stat(path: Path) -> tuple[int, int] | None:
    """``(mtime_ns, size)`` of a config file — change key for live reload."""
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def _reload_config(path: Path) -> tuple[config.Config | None, str | None]:
    """Re-read the config from disk; ``(None, error)`` when that fails.

    The watch daemon keeps its previous rules on any failure (file gone or
    broken) instead of dying or silently falling back to defaults.
    """
    if not path.is_file():
        return None, "config file disappeared"
    try:
        return config.load(path), None
    except (ValueError, OSError) as e:
        return None, str(e)


# ------------------------------------------------------------- commands

def cmd_topology(args: argparse.Namespace) -> int:
    topo = topology.load()
    try:
        cfg, _ = config.load_first_existing(config.candidate_paths(args.config))
    except ValueError as e:
        cfg = config.Config()
        print(f"(config ignored: {e} — topology without node labels)", file=sys.stderr)
    total_phys = sum(len(topo.physical_cores(c)) for c in topo.node_cpus.values())
    print(f"Online CPUs : {len(topo.online)}  ({_fmt_cpus(topo.online)})")
    print(f"Total cores : {total_phys} physical / {len(topo.online)} logical threads")
    print(f"NUMA nodes  : {topo.num_numa_nodes}")
    for node, cpus in sorted(topo.node_cpus.items()):
        phys = topo.physical_cores(cpus)
        label = cfg.node_labels.get(node)
        suffix = f"  — {label}" if label else ""
        print(f"  node {node}: cpus {_fmt_cpus(cpus)}  "
              f"({len(cpus)} logical threads, {len(phys)} physical cores){suffix}")
    if topo.gpus:
        print("GPUs:")
        for g in topo.gpus:
            node = f"NUMA node {g.numa}" if g.numa is not None else "NUMA unknown"
            print(f"  {g.bdf}  {g.vendor_name} dev {g.device}  -> {node}")
        if topo.primary_gpu is not None:
            pg = topo.primary_gpu
            print(f"  primary GPU: {pg.bdf} -> NUMA node {pg.numa}  (auto-pinning target)")
        if topo.num_numa_nodes > 1 and len(topo.gpu_nodes()) > 1 and topo.primary_gpu is None:
            print("  NOTE: GPUs span multiple NUMA nodes and no primary GPU was")
            print("        detected — auto-pinning is ambiguous; set numa_node per game.")
    else:
        print("GPUs      : none detected (VGA/3D class)")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    usage = telemetry.sample(args.duration)
    topo = topology.load()

    if args.json:
        payload: dict = {"per_core_busy_pct": usage}
        if args.pid:
            payload["process"] = _process_info(args.pid, topo)
        print(json.dumps(payload, indent=2))
        return 0

    print(f"Per-core utilization over {args.duration:.1f}s:")
    for core in sorted(usage):
        print(f"  cpu{core:<3} {_bar(usage[core])} {usage[core]:5.1f}%")
    for node, cpus in sorted(topo.node_cpus.items()):
        avg = telemetry.node_usage(usage, cpus)
        print(f"  node {node} avg: {avg:5.1f}%")

    if args.pid:
        info = _process_info(args.pid, topo)
        print(f"\nProcess {args.pid} ({info['comm']}):")
        print(f"  threads        : {info['threads']}")
        print(f"  effective CPUs : {_fmt_cpus(info['effective_cpus'])}")
        if info["restricted_threads"]:
            print(f"  RESTRICTED     : {info['restricted_threads']} thread(s) "
                  f"below full mask — run: corespread repair --pid {args.pid}")
        else:
            print("  restricted     : none")
    return 0


def _process_info(pid: int, topo: topology.CpuTopology) -> dict:
    online = topo.online or affinity.get_affinity(0)
    comm = "?"
    try:
        comm = (Path("/proc") / str(pid) / "comm").read_text().strip()
    except OSError:
        comm = "<not found>"
    restricted = affinity.restricted_threads(pid, online)
    return {
        "pid": pid,
        "comm": comm,
        "threads": len(affinity.thread_ids(pid)),
        "effective_cpus": affinity.effective_cpus(pid),
        "restricted_threads": len(restricted),
    }


def _apply_one(args: argparse.Namespace, rule: policy.GameRule, label: str) -> int:
    topo = topology.load()
    result = policy.optimize(args.pid, rule, topo, dry_run=args.dry_run)
    print(f"{label} pid {args.pid}:")
    for a in result.actions:
        print(f"  ✓ {a}")
    for s in result.skipped:
        print(f"  – {s}")
    if not result.actions and not result.skipped:
        print("  (nothing to do)")
    return 0 if result.changed or result.skipped else 1


def cmd_repair(args: argparse.Namespace) -> int:
    rule = policy.GameRule(repair_affinity=True, numa_node=None)
    return _apply_one(args, rule, "repair" if not args.dry_run else "repair (dry-run)")


def cmd_pin(args: argparse.Namespace) -> int:
    rule = policy.GameRule(
        repair_affinity=args.repair,
        numa_node=args.node,
        numa_physical_only=args.physical_only,
    )
    label = "pin" if not args.dry_run else "pin (dry-run)"
    return _apply_one(args, rule, label)


def cmd_bench(args: argparse.Namespace) -> int:
    topo = topology.load()
    rule = policy.GameRule(repair_affinity=True, numa_node=args.node)

    print(f"Phase 1/2: baseline measurement ({args.duration:.0f}s) …")
    before = telemetry.sample(args.duration)

    if args.apply:
        result = policy.optimize(args.pid, rule, topo)
        print(f"Phase 2/2: applied optimization, measuring ({args.duration:.0f}s) …")
        for a in result.actions:
            print(f"  ✓ {a}")
        for s in result.skipped:
            print(f"  – {s}")
        after = telemetry.sample(args.duration)
        applied = True
    else:
        print(f"Phase 2/2: no changes (--no-apply), measuring ({args.duration:.0f}s) …")
        after = telemetry.sample(args.duration)
        applied = False
        result = policy.OptimizeResult(pid=args.pid)

    def _avg(usage: dict[int, float], cpus: list[int]) -> float:
        vals = [usage[c] for c in cpus if c in usage]
        return round(sum(vals) / len(vals), 1) if vals else 0.0

    report = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "pid": args.pid,
        "duration_s": args.duration,
        "applied": applied,
        "actions": result.actions,
        "baseline_avg_pct": _avg(before, topo.online),
        "after_avg_pct": _avg(after, topo.online),
        "baseline_per_core": before,
        "after_per_core": after,
        "baseline_by_node": {n: _avg(before, c) for n, c in sorted(topo.node_cpus.items())},
        "after_by_node": {n: _avg(after, c) for n, c in sorted(topo.node_cpus.items())},
    }
    path = _log_line(_state_dir(config.Config()), report)

    print(f"\nOverall avg busy: {report['baseline_avg_pct']}% -> {report['after_avg_pct']}%")
    for node in sorted(report["baseline_by_node"]):
        b, a = report["baseline_by_node"][node], report["after_by_node"][node]
        print(f"  NUMA node {node}: {b}% -> {a}%")
    print(f"Report written to: {path}")
    print("For a meaningful result keep the workload identical between phases")
    print("(same scene, same settings). See docs/BENCHMARKS.md.")
    return 0


def cmd_watch(args: argparse.Namespace) -> int:
    cfg, used_path = config.load_first_existing(config.candidate_paths(args.config))
    if used_path is None:
        print("No config file found. Looked at:", file=sys.stderr)
        for c in config.candidate_paths(None):
            print(f"  {c}", file=sys.stderr)
        print("Copy corespread.toml.example to one of these and adapt it.", file=sys.stderr)
        return 2
    interval = args.interval or cfg.watch_interval
    state = _state_dir(cfg)
    topo = topology.load()
    print(f"Watching (interval {interval:.0f}s, config {used_path}) — Ctrl-C to stop.")
    print(f"Telemetry: {state}")

    warned: set[tuple[int, str]] = set()
    cfg_key = _config_stat(used_path)
    try:
        while True:
            cycle_start = time.time()
            # Live reload: dashboard toggles, `scan --write` and hand edits
            # all land in the same file — pick changes up within one cycle.
            new_key = _config_stat(used_path)
            if new_key != cfg_key:
                cfg_key = new_key
                new_cfg, err = _reload_config(used_path)
                if new_cfg is None:
                    print(f"Config reload failed — keeping previous rules: {err}",
                          file=sys.stderr)
                else:
                    cfg = new_cfg
                    if not args.interval:
                        interval = cfg.watch_interval
                    state = _state_dir(cfg)
                    warned.clear()
                    print(f"Config reloaded: {len(cfg.games)} rules, "
                          f"interval {interval:.1f}s.")
                    _log_line(state, {
                        "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                        "type": "event",
                        "event": "config_reloaded",
                        "rules": len(cfg.games),
                        "interval": interval,
                    })
            for rule in cfg.games:
                for gp in detector.find(rule.patterns, rule.exe_contains):
                    res = policy.optimize(gp.pid, rule, topo)
                    if res.actions:
                        rec = {
                            "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                            "pid": gp.pid,
                            "comm": gp.comm,
                            "actions": res.actions,
                        }
                        _log_line(state, rec)
                        print(f"[{gp.pid}] {gp.comm}: " + "; ".join(res.actions))
                    elif res.skipped and (gp.pid, res.skipped[0]) not in warned:
                        warned.add((gp.pid, res.skipped[0]))
                        print(f"[{gp.pid}] {gp.comm}: {res.skipped[0]}")
            usage = telemetry.sample(min(interval, 2.0))
            _log_line(state, {
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "type": "telemetry",
                "per_core_busy_pct": usage,
            })
            sleep_for = interval - (time.time() - cycle_start)
            if sleep_for > 0:
                time.sleep(sleep_for)
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


def _fmt_size(num_bytes: int) -> str:
    if num_bytes >= 1 << 30:
        return f"{num_bytes / (1 << 30):.1f} GiB"
    if num_bytes >= 1 << 20:
        return f"{num_bytes / (1 << 20):.1f} MiB"
    return f"{num_bytes / (1 << 10):.1f} KiB"


def _default_steam_dir() -> Path:
    for cand in (Path.home() / ".local/share/Steam", Path.home() / ".steam/steam"):
        if cand.is_dir():
            return cand
    return Path.home() / ".local/share/Steam"


def cmd_scan(args: argparse.Namespace) -> int:
    steam_dir = (
        Path(args.steam_dir).expanduser() if args.steam_dir else _default_steam_dir()
    )
    if not steam_dir.is_dir():
        print(f"error: Steam directory not found: {steam_dir}", file=sys.stderr)
        print("hint: pass --steam-dir /path/to/Steam", file=sys.stderr)
        return 1

    result = steam.discover(steam_dir)
    games: list[steam.DiscoveredGame] = result["games"]

    cfg, _ = config.load_first_existing(config.candidate_paths(args.config))
    steam.mark_covered(games, cfg.games)

    target = (
        Path(args.config).expanduser() if args.config else config.default_config_path()
    )

    if args.json:
        payload = {
            "steam_dir": str(steam_dir),
            "libraries": [str(p) for p in result["libraries"]],
            "missing_libraries": [
                {"path": p, "reason": r} for p, r in result["missing"]
            ],
            "games": [
                {
                    "appid": g.app.appid,
                    "name": g.app.name,
                    "status": g.status,
                    "exe": str(g.exe.path) if g.exe else None,
                    "exe_size": g.exe.size if g.exe else None,
                    "exe_contains": g.exe_contains,
                    "patterns": g.patterns,
                    "anti_cheat": g.ac,
                }
                for g in games
            ],
        }
        print(json.dumps(payload, indent=2))
        return 0

    print(f"Steam directory : {steam_dir}")
    print(f"Libraries found : {len(result['libraries'])}")
    for path, reason in result["missing"]:
        print(f"  NOT reachable  : {path} ({reason})")
    print()

    width = max((len(g.app.name) for g in games), default=10)
    counts: dict[str, int] = {}
    for g in games:
        counts[g.status] = counts.get(g.status, 0) + 1
        exe_txt = (
            f"{g.exe.path.name} ({_fmt_size(g.exe.size)})" if g.exe else "-"
        )
        extra = ""
        if g.status == "anti-cheat":
            extra = "  [AC markers: " + ", ".join(g.ac) + "]"
        elif g.status == "rule" and g.exe_contains:
            extra = (
                f'  -> exe_contains={g.exe_contains} patterns={g.patterns}'
            )
        print(f"  [{g.status:<12}] {g.app.name:<{width}}  {exe_txt}{extra}")

    print()
    n_rules = counts.get("rule", 0)
    print(
        f"Summary: {n_rules} new rule(s), {counts.get('covered', 0)} already "
        f"covered, {counts.get('runtime', 0)} runtime/tool, "
        f"{counts.get('anti-cheat', 0)} anti-cheat (skipped), "
        f"{counts.get('no-exe', 0)} without game exe, "
        f"{counts.get('not-installed', 0)} not installed, "
        f"{counts.get('duplicate', 0)} duplicate."
    )

    if not args.write:
        if n_rules:
            print("\nNothing written. Re-run with --write to append these rules.")
        return 0

    written, backup = steam.append_rules(target, games)
    if not written:
        print("\nNothing to write (no new rules).")
        return 0
    print(f"\nWrote {len(written)} rule(s) to {target}")
    if backup:
        print(f"Backup: {backup}")
    print("Note: a running 'corespread watch' live-reloads config changes "
          "within one interval — no restart needed.")
    return 0


def cmd_analyze(args: argparse.Namespace) -> int:
    if args.csv:
        path = Path(args.csv).expanduser()
        session = analyze.parse_session_file(path)
        if session is None or not session.samples:
            print(f"error: not a readable MangoHud CSV: {path}", file=sys.stderr)
            return 1
        sessions = [session]
        source = str(path)
    else:
        directory = Path(args.dir).expanduser() if args.dir else analyze.DEFAULT_LOG_DIR
        if not directory.is_dir():
            print(f"error: MangoHud log directory not found: {directory}", file=sys.stderr)
            print("hint: pass --dir /path/to/mangohud/logs or --csv FILE", file=sys.stderr)
            return 1
        sessions = analyze.discover_sessions(directory)
        source = str(directory)

    reports = analyze.analyze_sessions(sessions)
    if args.json:
        payload = analyze.reports_to_json(reports)
        payload["source"] = source
        print(json.dumps(payload, indent=2))
    else:
        print(analyze.format_report(reports))
    return 0


def cmd_ui(args: argparse.Namespace) -> int:
    config_path = (
        Path(args.config).expanduser() if args.config else config.default_config_path()
    )
    return ui.serve(
        config_path,
        host=args.host,
        port=args.port,
        write_enabled=not args.read_only,
    )


# ----------------------------------------------------------------- main

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="corespread",
        description="Linux game CPU affinity & NUMA placement optimizer. "
                    "Honest scope: see README 'What this does NOT do'.",
    )
    p.add_argument("--version", action="version", version=f"corespread {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("topology", help="show CPU/NUMA/GPU topology")
    sp.add_argument("--config", default=None, help="config file (for node labels)")
    sp.set_defaults(fn=cmd_topology)

    sp = sub.add_parser("status", help="per-core utilization + process affinity")
    sp.add_argument("--pid", type=int, help="also inspect this process")
    sp.add_argument("--duration", type=float, default=2.0, help="sampling window (s)")
    sp.add_argument("--json", action="store_true", help="machine-readable output")
    sp.set_defaults(fn=cmd_status)

    sp = sub.add_parser("repair", help="restore full CPU affinity (all threads)")
    sp.add_argument("--pid", type=int, required=True)
    sp.add_argument("--dry-run", action="store_true")
    sp.set_defaults(fn=cmd_repair)

    sp = sub.add_parser("pin", help="pin all threads to one NUMA node")
    sp.add_argument("--pid", type=int, required=True)
    sp.add_argument("--node", type=int, required=True,
                    help="NUMA node id, or -1 for auto (primary GPU's NUMA node)")
    sp.add_argument("--physical-only", action="store_true",
                    help="use one logical CPU per physical core (no SMT siblings)")
    sp.add_argument("--repair", action="store_true",
                    help="also repair restricted affinity before pinning")
    sp.add_argument("--dry-run", action="store_true")
    sp.set_defaults(fn=cmd_pin)

    sp = sub.add_parser("bench", help="measure before/after utilization for a pid")
    sp.add_argument("--pid", type=int, required=True)
    sp.add_argument("--duration", type=float, default=15.0, help="seconds per phase")
    sp.add_argument("--node", type=int, default=None,
                    help="NUMA node to pin to (default: no pinning, repair only)")
    sp.add_argument("--no-apply", dest="apply", action="store_false",
                    help="measure twice without changing anything (control run)")
    sp.set_defaults(fn=cmd_bench)

    sp = sub.add_parser("watch", help="daemon: detect + optimize configured games")
    sp.add_argument("--config", help="path to config.toml")
    sp.add_argument("--interval", type=float, help="override daemon.interval")
    sp.set_defaults(fn=cmd_watch)

    sp = sub.add_parser("scan", help="discover installed Steam games, propose config rules")
    sp.add_argument("--steam-dir", help="Steam install dir (default: ~/.local/share/Steam)")
    sp.add_argument("--config", help="config.toml to check coverage against and write rules to")
    sp.add_argument("--write", action="store_true",
                    help="append proposed rules to the config (backs it up first)")
    sp.add_argument("--json", action="store_true", help="machine-readable output")
    sp.set_defaults(fn=cmd_scan)

    sp = sub.add_parser("analyze", help="classify MangoHud CSV logs: CPU- vs GPU-bound")
    sp.add_argument("--dir", help="MangoHud CSV directory (default: ~/.local/state/mangohud)")
    sp.add_argument("--csv", help="analyze a single CSV file instead of a directory")
    sp.add_argument("--json", action="store_true", help="machine-readable output")
    sp.set_defaults(fn=cmd_analyze)

    sp = sub.add_parser("ui", help="web dashboard: rules, telemetry, analysis")
    sp.add_argument("--host", default="127.0.0.1",
                    help="bind address (default 127.0.0.1; use 0.0.0.0 for LAN)")
    sp.add_argument("--port", type=int, default=ui.UI_PORT_DEFAULT,
                    help=f"port (default {ui.UI_PORT_DEFAULT})")
    sp.add_argument("--config",
                    help="config.toml to read/write (default: ~/.config/corespread/config.toml)")
    sp.add_argument("--read-only", action="store_true",
                    help="serve without any write endpoints")
    sp.set_defaults(fn=cmd_ui)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except OSError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
