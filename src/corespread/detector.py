"""Game process detection by name/exe patterns — stdlib only.

Two matching channels, both case-insensitive:

* ``patterns``      — globs matched against ``/proc/<pid>/comm``.
                      NOTE: comm is truncated to 15 characters by the
                      kernel, so patterns must account for that
                      (e.g. "fallout4*" not "fallout4.exe").
* ``exe_contains``  — substrings matched against the resolved
                      ``/proc/<pid>/exe`` target (full path, e.g.
                      "steamapps/common"). More reliable than comm for
                      Steam/Proton titles.
"""

from __future__ import annotations

import fnmatch
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path


@dataclass
class GameProcess:
    pid: int
    comm: str                 # /proc/<pid>/comm (<=15 chars)
    exe: str | None           # resolved /proc/<pid>/exe or None if unreadable


def iter_processes(proc: str | Path = "/proc") -> Iterator[tuple[int, str, str | None]]:
    """Yield (pid, comm, exe) for every readable process."""
    root = Path(proc)
    try:
        entries = sorted(root.iterdir(), key=lambda p: p.name)
    except OSError:
        return
    for d in entries:
        if not d.name.isdigit():
            continue
        try:
            comm = (d / "comm").read_text().strip()
        except OSError:
            continue  # process exited
        exe: str | None
        try:
            # lexists-style check: /proc/<pid>/exe exists as a symlink even for
            # kernel threads; resolve() on a missing entry would otherwise
            # silently return the (non-existent) path instead of raising.
            exe = (
                str((d / "exe").resolve()) if (d / "exe").is_symlink() else None
            )
        except OSError:
            exe = None
        yield int(d.name), comm, exe


def matches(
    comm: str,
    exe: str | None,
    patterns: list[str],
    exe_contains: list[str],
) -> bool:
    for pat in patterns:
        if fnmatch.fnmatch(comm.lower(), pat.lower()):
            return True
    if exe:
        exe_l = exe.lower()
        for frag in exe_contains:
            if frag.lower() in exe_l:
                return True
    return False


def find(
    patterns: list[str],
    exe_contains: list[str] | None = None,
    proc: str | Path = "/proc",
) -> list[GameProcess]:
    """All processes matching any pattern/exe fragment."""
    exe_contains = exe_contains or []
    found: list[GameProcess] = []
    for pid, comm, exe in iter_processes(proc):
        if matches(comm, exe, patterns, exe_contains):
            found.append(GameProcess(pid=pid, comm=comm, exe=exe))
    return found
