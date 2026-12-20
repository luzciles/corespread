"""TOML configuration (stdlib ``tomllib``, Python >= 3.11).

Config file search order (first existing wins):
1. ``--config`` CLI flag
2. ``$XDG_CONFIG_HOME/corespread/config.toml`` (default ``~/.config/corespread/config.toml``)
3. ``./corespread.toml`` in the working directory

See ``corespread.toml.example`` in the repo root for a fully commented
template.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class GameRule:
    """Optimization policy for one game (or game family)."""

    patterns: list[str] = field(default_factory=list)       # /proc comm globs
    exe_contains: list[str] = field(default_factory=list)   # exe path fragments
    repair_affinity: bool = True    # restore full online mask when restricted
    numa_node: int | None = None    # None = no pinning; -1 = auto (GPU node); >=0 = explicit node
    numa_physical_only: bool = False  # pin to one CPU per physical core (disable SMT)


@dataclass
class Config:
    watch_interval: float = 5.0
    telemetry_dir: str = "~/.local/state/corespread"
    games: list[GameRule] = field(default_factory=list)
    # Optional display-only labels per NUMA node (node id -> text). Never
    # changes behaviour — just makes `topology` and the dashboard output
    # unambiguous about which cores/GPU belong to which node.
    node_labels: dict[int, str] = field(default_factory=dict)


def default_config_path() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME", "")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "corespread" / "config.toml"


def candidate_paths(explicit: str | Path | None = None) -> list[Path]:
    if explicit:
        return [Path(explicit)]
    return [default_config_path(), Path.cwd() / "corespread.toml"]


def _parse_game(raw: dict) -> GameRule:
    numa = raw.get("numa_node")
    if numa is not None:
        numa = int(numa)
        if numa < -1:
            raise ValueError(f"numa_node must be >= -1, got {numa}")
    return GameRule(
        patterns=[str(p) for p in raw.get("patterns", [])],
        exe_contains=[str(p) for p in raw.get("exe_contains", [])],
        repair_affinity=bool(raw.get("repair_affinity", True)),
        numa_node=numa,
        numa_physical_only=bool(raw.get("numa_physical_only", False)),
    )


def load(path: str | Path) -> Config:
    """Parse a config file. Missing file -> defaults (no game rules)."""
    cfg = Config()
    p = Path(path)
    if not p.is_file():
        return cfg
    with p.open("rb") as fh:
        raw = tomllib.load(fh)
    return _from_raw(raw)


def load_text(text: str) -> Config:
    """Parse config TOML from a string (same validation as :func:`load`)."""
    return _from_raw(tomllib.loads(text))


def _from_raw(raw: dict) -> Config:
    cfg = Config()
    daemon = raw.get("daemon", {})
    if "interval" in daemon:
        cfg.watch_interval = float(daemon["interval"])
        if cfg.watch_interval <= 0:
            raise ValueError("daemon.interval must be > 0")
    if "telemetry_dir" in daemon:
        cfg.telemetry_dir = str(daemon["telemetry_dir"])
    cfg.games = [_parse_game(g) for g in raw.get("games", [])]
    raw_labels = raw.get("node_labels", {})
    if not isinstance(raw_labels, dict):
        raise ValueError('node_labels must be a table, e.g. [node_labels] with 0 = "..."')
    for key, value in raw_labels.items():
        try:
            node = int(str(key))
        except ValueError:
            raise ValueError(f"node_labels: key '{key}' is not a node number") from None
        if node < 0:
            raise ValueError(f"node_labels: node '{key}' must be >= 0")
        if not isinstance(value, str):
            raise ValueError(f"node_labels[{node}]: label must be text")
        cfg.node_labels[node] = value
    return cfg


def load_first_existing(candidates: list[Path]) -> tuple[Config, Path | None]:
    for c in candidates:
        if c.is_file():
            return load(c), c
    return Config(), None
