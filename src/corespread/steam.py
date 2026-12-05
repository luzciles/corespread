"""Steam library discovery: find installed games and derive corespread rules.

Strictly read-only against Steam's own data.  Parses ``libraryfolders.vdf``
and ``appmanifest_*.acf`` (Valve KeyValues format), locates each game's main
executable with a size/shape heuristic, and can emit ``[[games]]`` rule
blocks for the corespread config.  Steam files are never written to; the
only write target is the corespread config (with a backup).

The executable heuristic was calibrated against the real game library on
2026-12-05 (see docs/HOW_IT_WORKS.md).  Key findings it encodes:

* Unreal Engine games ship ``*-Win64-Shipping.exe`` under ``Binaries/`` —
  that naming outranks plain file size.
* "Largest .exe wins" alone is WRONG: launchers, redist installers and
  crash handlers are frequently larger than the game itself
  (Batman: Arkham City's ``Setup/dotnetfx35.exe`` is 242 MB vs. the 21 MB
  game exe; ``BmLauncher.exe`` in Arkham Asylum is 262 MB vs. 38 MB).
  Those are excluded by name/path patterns.
* Anti-cheat titles (BattlEye, EasyAntiCheat, ``start_protected_game.exe``)
  are detected and reported, but never get an auto-generated rule —
  the config documentation advises leaving online anti-cheat games alone.
* Some Steam "apps" are runtimes/tools (Proton, Steam Linux Runtime,
  Steamworks redistributables); they are filtered by name.
* Apps without any game executable (e.g. Lossless Scaling) are reported
  as ``no-exe`` and skipped.
"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from . import config as config_mod

# ---------------------------------------------------------------------------
# Valve KeyValues (VDF / ACF) parsing — stdlib only
# ---------------------------------------------------------------------------


def _tokenize(text: str) -> list[tuple[str, str]]:
    """Split VDF text into ('str', value) / ('{' | '}', '') tokens."""
    tokens: list[tuple[str, str]] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in " \t\r\n":
            i += 1
        elif c in "{}":
            tokens.append((c, ""))
            i += 1
        elif c == '"':
            i += 1
            buf: list[str] = []
            while i < n and text[i] != '"':
                if text[i] == "\\" and i + 1 < n:
                    buf.append(text[i + 1])
                    i += 2
                else:
                    buf.append(text[i])
                    i += 1
            i += 1  # closing quote
            tokens.append(("str", "".join(buf)))
        else:
            j = i
            while j < n and text[j] not in ' \t\r\n{}"':
                j += 1
            tokens.append(("str", text[i:j]))
            i = j
    return tokens


def _parse_object(tokens: list[tuple[str, str]], i: int) -> tuple[dict, int]:
    obj: dict = {}
    while i < len(tokens):
        kind, val = tokens[i]
        if kind == "}":
            return obj, i + 1
        if kind != "str":
            raise ValueError(f"unexpected token in VDF at position {i}")
        key = val
        i += 1
        if i < len(tokens) and tokens[i][0] == "{" and tokens[i][1] == "":
            child, i = _parse_object(tokens, i + 1)
            obj[key] = child
        elif i < len(tokens) and tokens[i][0] == "str":
            obj[key] = tokens[i][1]
            i += 1
        else:  # key with no value — Valve tolerates this
            obj[key] = ""
    return obj, i


def parse_vdf(text: str) -> dict:
    """Parse Valve KeyValues text; returns the top-level key/object dict."""
    obj, _ = _parse_object(_tokenize(text), 0)
    return obj


def _app_state(acf_path: Path) -> dict:
    data = parse_vdf(acf_path.read_text(encoding="utf-8", errors="replace"))
    state = data.get("AppState")
    return state if isinstance(state, dict) else data


# ---------------------------------------------------------------------------
# Library and app discovery
# ---------------------------------------------------------------------------


@dataclass
class InstalledApp:
    appid: int
    name: str
    installdir: str
    install_path: Path | None  # None when the directory is missing
    library: Path | None  # the .../steamapps directory it was found in


# Names that mark Steam runtimes/tools rather than games (calibrated against
# the real libraryfolders.vdf manifests on 2026-12-05).
RUNTIME_MARKERS = ("proton", "steam linux runtime", "steamworks", "battleye runtime")


def is_runtime_app(name: str) -> bool:
    low = name.lower()
    return any(marker in low for marker in RUNTIME_MARKERS)


def iter_libraries(steam_dir: Path) -> tuple[list[Path], list[tuple[str, str]]]:
    """Return (reachable steamapps dirs, missing (path, reason) pairs).

    Unmounted or moved libraries are reported, never fatal.
    """
    lib_file = steam_dir / "steamapps" / "libraryfolders.vdf"
    if not lib_file.is_file():
        return [], [(str(steam_dir / "steamapps"), "no libraryfolders.vdf")]
    data = parse_vdf(lib_file.read_text(encoding="utf-8", errors="replace"))
    folders = data.get("libraryfolders", data)
    if not isinstance(folders, dict):
        folders = {}
    libs: list[Path] = []
    missing: list[tuple[str, str]] = []
    for key in sorted(folders, key=lambda k: (len(k), k)):
        entry = folders[key]
        if not isinstance(entry, dict):
            continue
        raw = entry.get("path")
        if not isinstance(raw, str) or not raw:
            continue
        steamapps = Path(raw) / "steamapps"
        if steamapps.is_dir():
            if steamapps not in libs:
                libs.append(steamapps)
        else:
            missing.append((raw, "directory not reachable"))
    return libs, missing


def installed_apps(steamapps_dir: Path) -> list[InstalledApp]:
    """Parse every appmanifest_*.acf in one library's steamapps directory."""
    apps: list[InstalledApp] = []
    common = steamapps_dir / "common"
    for acf in sorted(steamapps_dir.glob("appmanifest_*.acf")):
        state = _app_state(acf)
        try:
            appid = int(str(state.get("appid", "")))
        except ValueError:
            continue
        name = str(state.get("name", ""))
        installdir = str(state.get("installdir", ""))
        install_path = common / installdir if installdir else None
        if install_path is not None and not install_path.is_dir():
            install_path = None
        apps.append(InstalledApp(appid, name, installdir, install_path, steamapps_dir))
    return apps


# ---------------------------------------------------------------------------
# Main-executable heuristic
# ---------------------------------------------------------------------------

# Directories whose .exe files are installers/services, never the game.
EXCLUDED_DIR_NAMES = {
    "setup", "redist", "_commonredist", "__installer", "battleye",
    "installscript", "directx", "jre",
}

# Name fragments marking launchers, redists, crash handlers and tooling.
EXCLUDED_NAME_SUBSTRINGS = (
    "launcher", "crash", "uninstall", "vcredist", "dotnet", "dxsetup",
    "dxwebsetup", "physx_", "shadercompile", "startapp", "beservice",
    "installer", "setup",
)

# Anti-cheat indicators (file/dir names).  Detection only — such games get
# NO auto-generated rule (see module docstring).
AC_MARKERS = ("battleye", "beservice", "easyanticheat", "start_protected_game")

SHIPPING_BONUS = 1 << 40  # Unreal Engine "-Win64-Shipping.exe" outranks size


@dataclass
class ExeHit:
    path: Path
    size: int
    kind: str  # "shipping" (UE convention) or "largest"


def _is_pe(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            return fh.read(2) == b"MZ"
    except OSError:
        return False


def find_main_exe(install_dir: Path) -> ExeHit | None:
    """Locate the most likely main game executable under an install dir."""
    candidates: list[Path] = []
    try:
        for p in install_dir.rglob("*"):
            if p.suffix.lower() == ".exe":  # lexical check, no stat() per file
                candidates.append(p)
    except OSError:
        return None
    best: ExeHit | None = None
    best_score = -1
    for p in sorted(candidates, key=lambda x: str(x).lower()):
        try:
            if not p.is_file():
                continue
            rel_parts = [x.lower() for x in p.relative_to(install_dir).parts[:-1]]
            if any(part in EXCLUDED_DIR_NAMES for part in rel_parts):
                continue
            name = p.name.lower()
            if any(x in name for x in EXCLUDED_NAME_SUBSTRINGS):
                continue
            if not _is_pe(p):
                continue
            size = p.stat().st_size
            shipping = "shipping" in name
            score = size + (SHIPPING_BONUS if shipping else 0)
            if score > best_score:
                best_score = score
                best = ExeHit(p, size, "shipping" if shipping else "largest")
        except OSError:
            continue
    return best


def anti_cheat_markers(install_dir: Path) -> list[str]:
    """Return the anti-cheat indicator names found under an install dir."""
    found: set[str] = set()
    try:
        entries = install_dir.rglob("*")
        for p in entries:
            low = str(p).lower()
            for marker in AC_MARKERS:
                if marker in low:
                    found.add(marker)
    except OSError:
        pass
    return sorted(found)


# ---------------------------------------------------------------------------
# Rule derivation
# ---------------------------------------------------------------------------


@dataclass
class DiscoveredGame:
    app: InstalledApp
    exe: ExeHit | None
    ac: list[str]
    status: str  # rule | covered | runtime | not-installed | anti-cheat | no-exe
    exe_contains: list[str] = field(default_factory=list)
    patterns: list[str] = field(default_factory=list)


def comm_pattern(stem: str) -> str:
    """Glob pattern for /proc comm, which the kernel truncates to 15 chars."""
    low = stem.lower()
    return low if len(low) <= 15 else low[:15] + "*"


def discover(steam_dir: Path) -> dict:
    """Scan a Steam directory; returns libraries, missing libs and games."""
    libs, missing = iter_libraries(steam_dir)
    apps: dict[int, InstalledApp] = {}
    for steamapps in libs:
        for app in installed_apps(steamapps):
            apps.setdefault(app.appid, app)

    games: list[DiscoveredGame] = []
    for appid in sorted(apps):
        app = apps[appid]
        if is_runtime_app(app.name):
            games.append(DiscoveredGame(app, None, [], "runtime"))
            continue
        if app.install_path is None:
            games.append(DiscoveredGame(app, None, [], "not-installed"))
            continue
        ac = anti_cheat_markers(app.install_path)
        if ac:
            games.append(DiscoveredGame(app, None, ac, "anti-cheat"))
            continue
        exe = find_main_exe(app.install_path)
        if exe is None:
            games.append(DiscoveredGame(app, None, [], "no-exe"))
            continue
        games.append(DiscoveredGame(app, exe, [], "rule"))

    _dedupe_stems(games)
    _fill_fragments(games)
    return {"libraries": libs, "missing": missing, "games": games}


def _dedupe_stems(games: list[DiscoveredGame]) -> None:
    seen: set[str] = set()
    for g in games:
        if g.status != "rule" or g.exe is None:
            continue
        stem = g.exe.path.stem.lower()
        if stem in seen:
            g.status = "duplicate"
            g.exe = None
        seen.add(stem)


def _fill_fragments(games: list[DiscoveredGame]) -> None:
    """Build exe_contains fragments and comm patterns; disambiguate clashes.

    A bare exe stem can substring-match another game (Subnautica vs.
    SubnauticaZero), so colliding games fall back to the install-relative
    path fragment.  A generated comm pattern that also matches another
    game's comm is dropped (exe_contains still carries the rule).
    """
    actionable: list[tuple[DiscoveredGame, ExeHit]] = [
        (g, g.exe) for g in games if g.status == "rule" and g.exe is not None
    ]
    stems = [exe.path.stem.lower() for _, exe in actionable]
    comms = {g.app.appid: exe.path.stem.lower() for g, exe in actionable}

    for g, exe in actionable:
        stem = exe.path.stem.lower()
        collides = any(other != stem and (stem in other or other in stem) for other in stems)
        if collides and g.app.install_path is not None:
            # Anchor the fragment at the library's common/ dir so the
            # install dir name is part of it ("subnautica/subnautica.exe"
            # can never match ".../subnauticazero/..." by substring).
            try:
                rel = exe.path.relative_to(g.app.install_path.parent).as_posix().lower()
            except ValueError:  # pragma: no cover — exe always lives under install_path
                rel = stem
            g.exe_contains = [rel]
        else:
            g.exe_contains = [stem]
        g.patterns = [comm_pattern(stem)]

    for g, _exe in actionable:
        others = [c for appid, c in comms.items() if appid != g.app.appid]
        if any(fnmatch.fnmatch(c, g.patterns[0]) for c in others):
            g.patterns = []


def mark_covered(games: list[DiscoveredGame], rules: list) -> None:
    """Flag games already matched by an existing config rule as 'covered'.

    Matching mirrors ``detector.matches()``: exe_contains fragments are
    checked against the full exe path, comm patterns against the exe stem.
    """
    for g in games:
        if g.status != "rule" or g.exe is None:
            continue
        exe_l = str(g.exe.path).lower()
        stem = g.exe.path.stem.lower()
        for rule in rules:
            hit = any(ec.lower() in exe_l for ec in rule.exe_contains) or any(
                fnmatch.fnmatch(stem, pat.lower()) for pat in rule.patterns
            )
            if hit:
                g.status = "covered"
                break


# ---------------------------------------------------------------------------
# Config writing (the ONLY thing corespread scan ever writes)
# ---------------------------------------------------------------------------


def render_rule_block(game: DiscoveredGame, today: str) -> str:
    app = game.app
    lines = [
        f"# Auto-discovered by `corespread scan` on {today}: "
        f"{app.name} (Steam appid {app.appid})"
    ]
    lines.append("[[games]]")
    if game.exe_contains:
        joined = ", ".join(f'"{x}"' for x in game.exe_contains)
        lines.append(f"exe_contains = [{joined}]")
    if game.patterns:
        joined = ", ".join(f'"{x}"' for x in game.patterns)
        lines.append(f"patterns = [{joined}]")
    lines.append("repair_affinity = true")
    return "\n".join(lines) + "\n"


def append_rules(config_path: Path, games: list[DiscoveredGame]) -> tuple[list[str], Path | None]:
    """Append rule blocks for all 'rule'-status games to the config.

    Creates the config if missing, backs it up before modifying, validates
    the result by re-loading it, and restores the backup if validation
    fails.  Returns (written game names, backup path or None).
    """
    todo = [g for g in games if g.status == "rule"]
    if not todo:
        return [], None

    old = ""
    backup: Path | None = None
    if config_path.is_file():
        old = config_path.read_text(encoding="utf-8")
        backup = config_path.with_name(config_path.name + ".bak-corespread-scan")
        backup.write_text(old, encoding="utf-8")

    text = old
    if text and not text.endswith("\n"):
        text += "\n"
    text += "\n# --- auto-discovered games (corespread scan) ---\n\n"
    today = date.today().isoformat()
    for g in todo:
        text += render_rule_block(g, today) + "\n"

    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(text, encoding="utf-8")
    try:
        config_mod.load(config_path)
    except (ValueError, OSError):
        if backup is not None:
            config_path.write_text(backup.read_text(encoding="utf-8"), encoding="utf-8")
        raise
    return [g.app.name for g in todo], backup
