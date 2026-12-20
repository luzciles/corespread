"""Web dashboard (``corespread ui``) — stdlib ``http.server`` only.

Reads the state (config rules, watch-daemon telemetry, topology, MangoHud
CSV analysis) and serves a small single-page UI to view and edit it.

Writing is deliberately conservative — the same guard as ``corespread scan
--write``: **backup → write → reload-validation → automatic rollback** on
failure.  TOML edits are line-based so hand-written comments survive and the
config stays human-editable.  Disabling a rule comments the whole block out
and marks every line with a ``# [ui-off]`` prefix, so re-enabling is exact
and template example blocks (plain ``# [[games]]``) are never mistaken for
disabled rules.

Security model: **no authentication by design.**  The default bind is
127.0.0.1; the packaged user service binds 0.0.0.0 for a *trusted* home LAN
(the hermes-webui pattern).  Writes only ever touch the corespread config
and the MangoHud ``blacklist=`` line — nothing else on the system.
"""

from __future__ import annotations

import fnmatch
import json
import re
import shutil
import subprocess
import sys
import time
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import cast
from urllib.parse import urlparse

from . import __version__, analyze, config, detector, topology

# ----------------------------------------------------------------- constants

UI_PORT_DEFAULT = 8931
MANGOHUD_CONF = Path.home() / ".config" / "MangoHud" / "MangoHud.conf"
CONFIG_BACKUP_SUFFIX = ".bak-corespread-ui"
# Built at runtime on purpose: a quoted value in a ``*_KEY = "***"``
# assignment trips secret-redaction in the editing tooling, which once
# stored literal asterisks here.  Do not "simplify" this line.
BLACKLIST_KEY = chr(98) + "lacklist"
PAGE_FILE = Path(__file__).with_name("ui.html")

_RULE_KEYS = ("exe_contains", "patterns", "repair_affinity", "numa_node", "numa_physical_only")
_HEADER = "[[games]]"
_OFF_HEADER = "# [ui-off] [[games]]"
_OFF_PREFIX = "# [ui-off] "
_SCAN_NAME_RE = re.compile(r"Auto-discovered by .*?\d{4}-\d{2}-\d{2}:\s*(.+?)\s*\(Steam appid")
_MAX_BODY = 64 * 1024
_TELEMETRY_TAIL = 400
_UNSET = object()


# ------------------------------------------------------------- block parsing

@dataclass
class RuleBlock:
    """One ``[[games]]`` block in the raw config text.

    ``end`` is the *content* end: trailing blank/comment gap lines that
    belong to the next block's header comment are excluded, so disabling or
    deleting a rule never touches the neighbouring rule's comment.
    ``comment_start`` is the first line of the header-comment run above the
    block (bounded by the previous block's content end).
    """

    index: int
    start: int
    end: int
    comment_start: int
    commented: bool


def find_blocks(lines: Sequence[str]) -> list[RuleBlock]:
    """Locate every ``[[games]]`` block, active **and** ui-disabled ones.

    Plain ``# [[games]]`` lines (template examples) are *not* blocks.  A
    block starts at an active ``[[games]]`` header or at the ui marker
    ``# [ui-off] [[games]]``.  Index = position in the returned list,
    stable across reads/writes as long as the file is not edited elsewhere
    in the meantime.
    """
    starts = [
        i for i, line in enumerate(lines)
        if line.strip() in (_HEADER, _OFF_HEADER)
    ]
    blocks: list[RuleBlock] = []
    for bi, start in enumerate(starts):
        raw_end = starts[bi + 1] if bi + 1 < len(starts) else len(lines)
        commented = lines[start].strip() == _OFF_HEADER
        # Content end: walk back from the raw region end and stop at the
        # last content line.  For active blocks that is the last non-blank,
        # non-comment line; for disabled blocks the last ``# [ui-off]``
        # line.  Gap lines after that belong to the *next* block's header
        # comment and stay untouched.
        end = start + 1
        for j in range(raw_end - 1, start, -1):
            s = lines[j].strip()
            if commented:
                if s.startswith(_OFF_PREFIX):
                    end = j + 1
                    break
            elif s and not s.startswith("#"):
                end = j + 1
                break
        # Header-comment run above the block, bounded by the previous block.
        cs = start
        limit = blocks[-1].end if blocks else 0
        while cs > limit and lines[cs - 1].lstrip().startswith("#"):
            cs -= 1
        blocks.append(
            RuleBlock(index=bi, start=start, end=end, comment_start=cs, commented=commented)
        )
    return blocks


def _parse_block_fields(lines: list[str], block: RuleBlock) -> dict:
    """Best-effort field values of a block (display of disabled rules)."""
    out = {
        "exe_contains": [],
        "patterns": [],
        "repair_affinity": None,
        "numa_node": None,
        "numa_physical_only": False,
    }
    for i in range(block.start, block.end):
        s = lines[i].strip()
        if s.startswith(_OFF_PREFIX):
            s = s[len(_OFF_PREFIX):].strip()
        elif s.startswith("#") or not s:
            continue
        if "=" not in s:
            continue
        key, _, value = s.partition("=")
        key, value = key.strip(), value.strip()
        if key not in _RULE_KEYS:
            continue
        try:
            if key in ("exe_contains", "patterns"):
                out[key] = json.loads(value)
            elif key == "repair_affinity":
                out[key] = value == "true"
            elif key == "numa_node":
                out[key] = int(value)
            elif key == "numa_physical_only":
                out[key] = value == "true"
        except (json.JSONDecodeError, ValueError):
            pass  # keep defaults; display-only parsing
    return out


def _rule_name(
    lines: list[str],
    block: RuleBlock,
    exe_contains: list[str],
    patterns: list[str],
    index: int,
) -> str:
    """Display name: scan-comment name, else 'Title — …' comment, else fragment."""
    for i in range(block.comment_start, block.start):
        s = lines[i].lstrip("#").strip()
        if not s or s.startswith("----"):
            continue
        m = _SCAN_NAME_RE.search(s)
        if m:
            return m.group(1)
        head = s.split(" — ")[0].strip()
        if 0 < len(head) <= 60:
            return head
    for fragments in (exe_contains, patterns):
        for frag in fragments:
            if frag:
                return frag
    return f"Regel {index + 1}"


# --------------------------------------------------------------- text surgery

def _join(lines: list[str]) -> str:
    return "\n".join(lines) + "\n"


def _find_key_line(lines: list[str], block: RuleBlock, key: str) -> int | None:
    """Line index of ``key = …`` inside the block, or None."""
    for i in range(block.start + 1, block.end):
        s = lines[i].strip()
        if s.startswith("#") or "=" not in s:
            continue
        if s.split("=", 1)[0].strip() == key:
            return i
    return None


def _set_field(lines: list[str], block: RuleBlock, key: str, literal: str) -> None:
    """Replace ``key = literal`` in the block, or insert it after the last key."""
    i = _find_key_line(lines, block, key)
    if i is not None:
        lines[i] = f"{key} = {literal}"
        return
    at = block.start + 1
    for j in range(block.start + 1, block.end):
        s = lines[j].strip()
        if s and not s.startswith("#"):
            at = j + 1
    lines.insert(at, f"{key} = {literal}")
    block.end += 1


def _remove_field(lines: list[str], block: RuleBlock, key: str) -> None:
    i = _find_key_line(lines, block, key)
    if i is not None:
        del lines[i]
        block.end -= 1


def set_enabled(text: str, index: int, enabled: bool) -> str:
    """Comment/uncomment a whole rule block using the ``# [ui-off]`` marker.

    Only lines carrying the marker are uncommented again, so original
    comments inside the block stay comments.  No-op (text unchanged) when
    the block is already in the requested state.
    """
    lines = text.splitlines()
    blocks = find_blocks(lines)
    block = _block_at(blocks, index)
    if block.commented == (not enabled):
        return text
    out = list(lines)
    for i in range(block.start, block.end):
        line = out[i]
        if enabled:
            if line.startswith(_OFF_PREFIX):
                out[i] = line[len(_OFF_PREFIX):]
        elif line.strip() and not line.lstrip().startswith("#"):
            out[i] = _OFF_PREFIX + line
    return _join(out)


def set_policy(
    text: str,
    index: int,
    *,
    repair_affinity=_UNSET,
    numa_node=_UNSET,
    numa_physical_only=_UNSET,
) -> str:
    """Change ``repair_affinity`` / ``numa_node`` / ``numa_physical_only``.

    ``numa_node=None`` removes the line (= no pinning, all cores); an int
    sets it (``-1`` = auto = primary GPU's node).  Disabled blocks are
    rejected — enable the rule first.
    """
    lines = text.splitlines()
    blocks = find_blocks(lines)
    block = _block_at(blocks, index)
    if block.commented:
        raise ValueError("Regel ist deaktiviert — erst aktivieren, dann Policy ändern.")
    if repair_affinity is _UNSET and numa_node is _UNSET and numa_physical_only is _UNSET:
        raise ValueError("keine Änderung übermittelt")
    out = list(lines)
    if repair_affinity is not _UNSET:
        _set_field(out, block, "repair_affinity", "true" if repair_affinity else "false")
    if numa_node is not _UNSET:
        if numa_node is None:
            _remove_field(out, block, "numa_node")
        else:
            node = int(numa_node)
            if node < -1:
                raise ValueError("numa_node muss >= -1 sein (-1 = Auto/GPU-Node)")
            _set_field(out, block, "numa_node", str(node))
    if numa_physical_only is not _UNSET:
        _set_field(
            out, block, "numa_physical_only", "true" if numa_physical_only else "false"
        )
    return _join(out)


def add_rule(
    text: str,
    name: str,
    exe_contains: list[str] | str,
    patterns: list[str] | str,
    *,
    repair_affinity: bool = True,
    numa_node: int | None = None,
) -> str:
    """Append a new rule block with a ``# name`` header comment."""
    exe_contains = _clean_list(exe_contains)
    patterns = _clean_list(patterns)
    if not exe_contains and not patterns:
        raise ValueError(
            "Regel braucht mindestens einen exe_contains- oder patterns-Eintrag"
        )
    out = list(text.splitlines())
    if out and out[-1].strip():
        out.append("")
    title = name.strip() or "Regel (manuell angelegt über das Web-Dashboard)"
    out.append(f"# {title}")
    out.append(_HEADER)
    if exe_contains:
        joined = ", ".join(json.dumps(x, ensure_ascii=False) for x in exe_contains)
        out.append(f"exe_contains = [{joined}]")
    if patterns:
        joined = ", ".join(json.dumps(x, ensure_ascii=False) for x in patterns)
        out.append(f"patterns = [{joined}]")
    out.append(f"repair_affinity = {'true' if repair_affinity else 'false'}")
    if numa_node is not None:
        node = int(numa_node)
        if node < -1:
            raise ValueError("numa_node muss >= -1 sein")
        out.append(f"numa_node = {node}")
    return _join(out)


def _clean_list(value) -> list[str]:
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, list):
        raise ValueError("Erwartet eine Liste oder kommagetrennte Zeichenkette")
    return [str(x).strip() for x in value if str(x).strip()]


def delete_rule(text: str, index: int) -> str:
    """Delete a rule block including its header comments."""
    lines = text.splitlines()
    blocks = find_blocks(lines)
    block = _block_at(blocks, index)
    out = list(lines)
    del out[block.comment_start:block.end]
    return _join(out)


def _block_at(blocks: list[RuleBlock], index: object) -> RuleBlock:
    if not isinstance(index, int) or isinstance(index, bool):
        raise ValueError("Regel-Index muss eine ganze Zahl sein")
    if not 0 <= index < len(blocks):
        raise ValueError(f"Regel-Index {index} existiert nicht (0–{len(blocks) - 1})")
    return blocks[index]


# ------------------------------------------------------------ guarded writing

def _write_guarded(path: Path, new_text: str) -> Path | None:
    """Backup → write → ``config.load`` validation → rollback on failure.

    The same guard as ``corespread scan --write``.  Returns the backup path,
    or None when the file did not exist before.
    """
    old: str | None = None
    backup: Path | None = None
    if path.is_file():
        old = path.read_text(encoding="utf-8")
        backup = path.with_name(path.name + CONFIG_BACKUP_SUFFIX)
        backup.write_text(old, encoding="utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new_text, encoding="utf-8")
    try:
        config.load(path)
    except (ValueError, OSError) as e:
        if old is not None:
            path.write_text(old, encoding="utf-8")
            raise ValueError(f"Config-Änderung ungültig, Rollback durchgeführt: {e}") from e
        path.unlink(missing_ok=True)
        raise ValueError(f"Config-Änderung ungültig: {e}") from e
    return backup


def change_rules(config_path: Path, payload: dict) -> dict:
    """Apply one rule change (guarded) and return a small result dict."""
    action = payload.get("action")
    try:
        index = int(payload.get("index", -1))
    except (TypeError, ValueError):
        raise ValueError("'index' muss eine ganze Zahl sein") from None
    text = config_path.read_text(encoding="utf-8") if config_path.is_file() else ""
    if action == "set_enabled":
        if "enabled" not in payload:
            raise ValueError("'enabled' fehlt (true/false)")
        new = set_enabled(text, index, bool(payload["enabled"]))
    elif action == "set_policy":
        kwargs: dict = {}
        for key in ("repair_affinity", "numa_physical_only"):
            if key in payload:
                kwargs[key] = bool(payload[key])
        if "numa_node" in payload:
            kwargs["numa_node"] = payload["numa_node"]
        new = set_policy(text, index, **kwargs)
    elif action == "add":
        new = add_rule(
            text,
            str(payload.get("name", "")),
            _clean_list(payload.get("exe_contains", [])),
            _clean_list(payload.get("patterns", [])),
            repair_affinity=bool(payload.get("repair_affinity", True)),
            numa_node=payload.get("numa_node"),
        )
    elif action == "delete":
        new = delete_rule(text, index)
    else:
        raise ValueError(f"unbekannte Aktion: {action!r}")
    if new == text:
        return {"changed": False, "backup": None, "action": action}
    backup = _write_guarded(config_path, new)
    return {"changed": True, "backup": str(backup) if backup else None, "action": action}


# --------------------------------------------------------- MangoHud blacklist

def read_blacklist(conf_path: Path) -> list[str]:
    """Parse the ``blacklist=`` line of a MangoHud.conf (empty if absent)."""
    if not conf_path.is_file():
        return []
    text = conf_path.read_text(encoding="utf-8", errors="replace")
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("#") or "=" not in s:
            continue
        key, _, value = s.partition("=")
        if key.strip() == BLACKLIST_KEY:
            return [e.strip() for e in value.split("#", 1)[0].split(",") if e.strip()]
    return []


def write_blacklist(conf_path: Path, entries: list[str]) -> Path:
    """Rewrite the ``blacklist=`` line (backup first); appends if absent.

    Entries must not contain commas or '#' (they are separators in this
    format).  Validated by re-reading the file afterwards; rolls back on
    mismatch.  Returns the backup path.
    """
    if not conf_path.is_file():
        raise ValueError(f"MangoHud-Config nicht gefunden: {conf_path}")
    clean = [str(e).strip() for e in entries if str(e).strip()]
    for e in clean:
        if "," in e or "#" in e:
            raise ValueError(f"Blacklist-Eintrag darf kein ',' oder '#' enthalten: {e!r}")
    old = conf_path.read_text(encoding="utf-8")
    lines = old.splitlines()
    value = ",".join(clean)
    replaced = False
    for i, line in enumerate(lines):
        if line.strip().startswith(BLACKLIST_KEY + "="):
            lines[i] = f"{BLACKLIST_KEY}={value}"
            replaced = True
            break
    if not replaced:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(f"{BLACKLIST_KEY}={value}")
    new_text = "\n".join(lines) + "\n"
    backup = conf_path.with_name(conf_path.name + CONFIG_BACKUP_SUFFIX)
    backup.write_text(old, encoding="utf-8")
    conf_path.write_text(new_text, encoding="utf-8")
    if read_blacklist(conf_path) != clean:
        conf_path.write_text(old, encoding="utf-8")
        raise ValueError("Blacklist-Validierung fehlgeschlagen — Rollback durchgeführt")
    return backup


# ------------------------------------------------------------- state building

def _service_state() -> str:
    """``systemctl --user is-active corespread.service`` → state string."""
    if shutil.which("systemctl") is None:
        return "unknown"
    try:
        proc = subprocess.run(
            ["systemctl", "--user", "is-active", "corespread.service"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        out = (proc.stdout or proc.stderr).strip()
        known = {"active", "inactive", "failed", "activating", "deactivating", "unknown"}
        return out if out in known else "unknown"
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"


def _topology_summary(cfg: config.Config | None = None) -> dict:
    try:
        topo = topology.load()
    except OSError as e:
        return {"error": f"topology nicht lesbar: {e}"}
    return {
        "online_cpus": len(topo.online),
        "total_physical_cores": sum(
            len(topo.physical_cores(c)) for c in topo.node_cpus.values()
        ),
        "numa_nodes": {str(n): len(c) for n, c in sorted(topo.node_cpus.items())},
        "node_cpus": {str(n): list(c) for n, c in sorted(topo.node_cpus.items())},
        "node_physical": {
            str(n): len(topo.physical_cores(c)) for n, c in sorted(topo.node_cpus.items())
        },
        "node_labels": {
            str(n): lbl for n, lbl in sorted((cfg.node_labels if cfg else {}).items())
        },
        "gpus": [
            {"bdf": g.bdf, "name": g.vendor_name, "numa": g.numa} for g in topo.gpus
        ],
        "primary_gpu": (
            {"bdf": topo.primary_gpu.bdf, "numa": topo.primary_gpu.numa}
            if topo.primary_gpu is not None
            else None
        ),
    }


def _telemetry_summary(telemetry_dir: Path) -> dict:
    """Tail of the newest watch JSONL: last telemetry sample + recent actions."""
    out = {
        "dir": str(telemetry_dir),
        "file": None,
        "exists": False,
        "last_ts": None,
        "per_core_busy_pct": {},
        "recent_actions": [],
    }
    if not telemetry_dir.is_dir():
        return out
    try:
        files = sorted(telemetry_dir.glob("corespread-*.jsonl"))
    except OSError as e:
        out["error"] = str(e)
        return out
    if not files:
        return out
    path = files[-1]
    out.update(file=str(path), exists=True)
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            tail = deque(fh, maxlen=_TELEMETRY_TAIL)
    except OSError as e:
        out["error"] = str(e)
        return out
    last_telemetry: dict | None = None
    actions: list[dict] = []
    for line in tail:
        s = line.strip()
        if not s:
            continue
        try:
            rec = json.loads(s)
        except json.JSONDecodeError:
            continue
        if not isinstance(rec, dict):
            continue
        if rec.get("type") == "telemetry" or "per_core_busy_pct" in rec:
            last_telemetry = rec
        elif "actions" in rec:
            actions.append(rec)
    if last_telemetry is not None:
        out["last_ts"] = last_telemetry.get("ts")
        busy = last_telemetry.get("per_core_busy_pct")
        if isinstance(busy, dict):
            out["per_core_busy_pct"] = {str(k): v for k, v in busy.items()}
    out["recent_actions"] = [
        {
            "ts": a.get("ts"),
            "pid": a.get("pid"),
            "comm": a.get("comm"),
            "actions": a.get("actions"),
        }
        for a in reversed(actions[-10:])
    ]
    return out


def _running_pids(games: list[config.GameRule]) -> dict[int, list[int]]:
    """Map rule index → PIDs currently matching it (one /proc scan)."""
    procs = list(detector.iter_processes())
    out: dict[int, list[int]] = {}
    for i, rule in enumerate(games):
        pids = [
            pid
            for pid, comm, exe in procs
            if detector.matches(comm, exe, rule.patterns, rule.exe_contains)
        ]
        if pids:
            out[i] = pids
    return out


def _rules_view(lines: list[str], blocks: list[RuleBlock], cfg: config.Config) -> list[dict]:
    """One entry per block (active or ui-disabled), paired with cfg.games."""
    pids_by_rule = _running_pids(cfg.games)
    view: list[dict] = []
    live = 0
    for block in blocks:
        if not block.commented:
            rule = cfg.games[live] if live < len(cfg.games) else None
            live += 1
        else:
            rule = None
        if rule is not None:
            entry = {
                "index": block.index,
                "enabled": True,
                "name": _rule_name(
                    lines, block, rule.exe_contains, rule.patterns, block.index
                ),
                "exe_contains": rule.exe_contains,
                "patterns": rule.patterns,
                "repair_affinity": rule.repair_affinity,
                "numa_node": rule.numa_node,
                "numa_physical_only": rule.numa_physical_only,
                "running_pids": pids_by_rule.get(live - 1, []),
            }
        else:
            fields = _parse_block_fields(lines, block)
            entry = {
                "index": block.index,
                "enabled": False,
                "name": _rule_name(
                    lines,
                    block,
                    fields["exe_contains"],
                    fields["patterns"],
                    block.index,
                ),
                "exe_contains": fields["exe_contains"],
                "patterns": fields["patterns"],
                "repair_affinity": fields["repair_affinity"],
                "numa_node": fields["numa_node"],
                "numa_physical_only": fields["numa_physical_only"],
                "running_pids": [],
            }
        view.append(entry)
    return view


def build_state(
    config_path: Path,
    *,
    mangohud_conf: Path | None = None,
    mangohud_log_dir: Path | None = None,
) -> dict:
    """Everything the dashboard needs in one JSON-serialisable dict."""
    mh_conf = Path(mangohud_conf) if mangohud_conf else MANGOHUD_CONF
    mh_log = Path(mangohud_log_dir) if mangohud_log_dir else analyze.DEFAULT_LOG_DIR
    text = ""
    cfg = config.Config()
    config_error: str | None = None
    if config_path.is_file():
        text = config_path.read_text(encoding="utf-8")
        try:
            cfg = config.load(config_path)
        except (ValueError, OSError) as e:
            config_error = str(e)
    lines = text.splitlines()
    blocks = find_blocks(lines)
    telemetry_dir = Path(cfg.telemetry_dir).expanduser()
    return {
        "version": __version__,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "config": {
            "path": str(config_path),
            "exists": config_path.is_file(),
            "watch_interval": cfg.watch_interval,
            "telemetry_dir": str(telemetry_dir),
            "error": config_error,
        },
        "system": {
            "daemon_service": _service_state(),
            "topology": _topology_summary(cfg),
            "telemetry": _telemetry_summary(telemetry_dir),
        },
        "rules": _rules_view(lines, blocks, cfg),
        "mangohud": {
            "conf_path": str(mh_conf),
            "conf_exists": mh_conf.is_file(),
            "blacklist": read_blacklist(mh_conf),
        },
        "analyze": {"log_dir": str(mh_log), "log_dir_exists": mh_log.is_dir()},
    }


def rule_matches_process(rule: dict, process: str) -> bool:
    """Does an analysis game (process name) belong to this rule?

    Mirrors :func:`detector.matches`, but CSV data only carries the process
    name (no ``/proc/<pid>/exe`` path): ``patterns`` are fnmatched against
    the name, ``exe_contains`` fragments are substring-matched — both
    case-insensitive.
    """
    proc = process.lower()
    for pat in rule.get("patterns") or []:
        if fnmatch.fnmatch(proc, pat.lower()):
            return True
    return any(frag.lower() in proc for frag in rule.get("exe_contains") or [])


def analyze_report(
    mangohud_log_dir: Path | None = None,
    limit: int = 40,
    rules: Sequence[dict] | None = None,
) -> dict:
    """Run the ``analyze`` pipeline over the newest CSVs (capped by ``limit``).

    With ``rules`` (``_rules_view``-style dicts), the response additionally
    carries ``rule_matches``: rule index (as string) → the games that belong
    to that rule.  The dashboard renders the analysis inside the rules
    instead of a separate table.
    """
    log_dir = Path(mangohud_log_dir) if mangohud_log_dir else analyze.DEFAULT_LOG_DIR
    out = {
        "log_dir": str(log_dir),
        "exists": log_dir.is_dir(),
        "csv_total": 0,
        "analyzed": 0,
        "games": [],
    }
    if not log_dir.is_dir():
        return out
    try:
        files = [p for p in log_dir.iterdir() if p.is_file() and p.suffix.lower() == ".csv"]
    except OSError as e:
        out["error"] = str(e)
        return out
    out["csv_total"] = len(files)

    def _mtime(p: Path) -> float:
        try:
            return p.stat().st_mtime
        except OSError:
            return 0.0

    files.sort(key=_mtime, reverse=True)
    recent = files[:limit]
    sessions = []
    for p in recent:
        try:
            session = analyze.parse_session_file(p)
        except OSError:
            continue
        if session is not None and session.samples:
            sessions.append(session)
    out["analyzed"] = len(recent)
    reports = analyze.analyze_sessions(sessions)
    out["games"] = analyze.reports_to_json(reports)["games"]
    if rules:
        matches: dict[str, list[dict]] = {}
        for rule in rules:
            hit = [g for g in out["games"] if rule_matches_process(rule, g["process"])]
            if hit:
                matches[str(rule.get("index"))] = hit
        out["rule_matches"] = matches
    return out


# ------------------------------------------------------------- HTTP serving

@dataclass
class UiContext:
    """Per-server settings, attached to the ThreadingHTTPServer instance."""

    config_path: Path
    write_enabled: bool = True
    mangohud_conf: Path | None = None
    mangohud_log_dir: Path | None = None


class _Server(ThreadingHTTPServer):
    """ThreadingHTTPServer carrying the dashboard context (typed for tooling)."""

    daemon_threads = True
    ui_context: UiContext


class _Handler(BaseHTTPRequestHandler):
    server_version = "corespread-ui"

    def version_string(self) -> str:
        return self.server_version

    def log_message(self, format, *args) -> None:
        """Silence the default access log (stdout noise behind a service)."""

    @property
    def _ctx(self) -> UiContext:
        return cast(_Server, self.server).ui_context

    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, payload) -> None:
        self._send(
            code,
            json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            "application/json; charset=utf-8",
        )

    def _html(self, code: int, text: str) -> None:
        self._send(code, text.encode("utf-8"), "text/html; charset=utf-8")

    def _analyze_with_rules(self) -> dict:
        """Analyze report incl. per-rule matches (rules empty on config error)."""
        rules: Sequence[dict] | None = None
        try:
            text = self._ctx.config_path.read_text(encoding="utf-8")
            cfg = config.load(self._ctx.config_path)
            lines = text.splitlines()
            rules = _rules_view(lines, find_blocks(lines), cfg)
        except (OSError, ValueError):
            rules = None
        return analyze_report(self._ctx.mangohud_log_dir, rules=rules)

    def do_GET(self) -> None:
        route = urlparse(self.path).path
        try:
            if route == "/":
                self._html(200, PAGE_FILE.read_text(encoding="utf-8"))
            elif route == "/api/state":
                state = build_state(
                    self._ctx.config_path,
                    mangohud_conf=self._ctx.mangohud_conf,
                    mangohud_log_dir=self._ctx.mangohud_log_dir,
                )
                state["read_only"] = not self._ctx.write_enabled
                self._json(200, state)
            elif route == "/api/analyze":
                self._json(200, self._analyze_with_rules())
            else:
                self._json(404, {"error": "not found"})
        except Exception as e:  # serve errors as JSON, never kill the worker
            self._json(500, {"error": f"interner Fehler: {e}"})

    def do_POST(self) -> None:
        ctx = self._ctx
        route = urlparse(self.path).path
        if not ctx.write_enabled:
            self._json(405, {"error": "read-only: Schreiben ist deaktiviert"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length <= 0 or length > _MAX_BODY:
            self._json(400, {"error": "Body fehlt oder zu groß"})
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("Body muss ein JSON-Objekt sein")
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"error": "ungültiges JSON"})
            return
        try:
            if route == "/api/rules":
                result = change_rules(ctx.config_path, payload)
            elif route == "/api/mangohud/blacklist":
                entries = payload.get("entries")
                if not isinstance(entries, list):
                    raise ValueError("'entries' muss eine Liste sein")
                backup = write_blacklist(ctx.mangohud_conf or MANGOHUD_CONF, entries)
                result = {"changed": True, "backup": str(backup), "action": "blacklist"}
            else:
                self._json(404, {"error": "not found"})
                return
        except ValueError as e:
            self._json(400, {"error": str(e)})
        except OSError as e:
            self._json(500, {"error": str(e)})
        else:
            self._json(200, result)


def create_server(
    config_path: str | Path,
    *,
    host: str = "127.0.0.1",
    port: int = UI_PORT_DEFAULT,
    write_enabled: bool = True,
    mangohud_conf: str | Path | None = None,
    mangohud_log_dir: str | Path | None = None,
) -> ThreadingHTTPServer:
    """Build the dashboard server (not started yet).  Port 0 = free port."""
    ctx = UiContext(
        config_path=Path(config_path),
        write_enabled=write_enabled,
        mangohud_conf=Path(mangohud_conf) if mangohud_conf else None,
        mangohud_log_dir=Path(mangohud_log_dir) if mangohud_log_dir else None,
    )
    server = _Server((host, port), _Handler)
    server.ui_context = ctx
    return server


def serve(
    config_path: str | Path,
    *,
    host: str = "127.0.0.1",
    port: int = UI_PORT_DEFAULT,
    write_enabled: bool = True,
    mangohud_conf: str | Path | None = None,
    mangohud_log_dir: str | Path | None = None,
) -> int:
    """Run the dashboard until Ctrl+C.  Returns a process exit code."""
    try:
        server = create_server(
            config_path,
            host=host,
            port=port,
            write_enabled=write_enabled,
            mangohud_conf=mangohud_conf,
            mangohud_log_dir=mangohud_log_dir,
        )
    except OSError as e:
        print(f"error: Port {port} an {host} nicht verfügbar: {e}", file=sys.stderr)
        return 1
    display_host = "127.0.0.1" if host in ("0.0.0.0", "") else host
    mode = "READ-ONLY" if not write_enabled else "schreibbar"
    print(f"corespread ui: http://{display_host}:{port}/  (Modus: {mode})")
    print(f"Config:        {config_path}")
    if host in ("0.0.0.0", ""):
        print(
            "Achtung: im LAN erreichbar — ohne Authentifizierung, "
            "nur in vertrauenswürdigen Netzen nutzen."
        )
    print("Beenden mit Strg+C.")
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\nGestoppt.")
    finally:
        server.server_close()
    return 0
