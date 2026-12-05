"""MangoHud CSV telemetry analysis.

Reads the CSV logs written by MangoHud (``autostart_log`` / ``log_interval``
in ``~/.config/MangoHud/MangoHud.conf``) and turns them into a per-game
CPU-bound vs GPU-bound classification with an honest affinity recommendation.

CSV layout written by MangoHud 0.8.x (verified against real sessions):

    line 1:  os,cpu,gpu,ram,kernel,driver,cpuscheduler
    line 2:  <values for line 1>
    line 3:  fps,frametime,cpu_load,...,elapsed   <- column header
    line 4+: data rows, one per log_interval

Caveats that shape the classification:

* ``cpu_load`` is the SYSTEM-WIDE load across all logical CPUs, not the
  game's share. On a 32-thread machine 100 % means every thread is busy;
  a game using 16 threads at full tilt only reads ~50 %.
* Logs are recorded during real play, so they include menus, cutscenes and
  loading screens. Averages hide spikes — frametime p99 is reported next
  to the mean.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

# Default MangoHud output folder (output_folder= in the user's MangoHud.conf).
DEFAULT_LOG_DIR = Path.home() / ".local" / "state" / "mangohud"

# MangoHud names its logs <process>_<YYYY-MM-DD>_<HH-MM-SS>.csv.
SESSION_FILE_RE = re.compile(
    r"^(?P<process>.+)_(?P<date>\d{4}-\d{2}-\d{2})_(?P<time>\d{2}-\d{2}-\d{2})\.csv$"
)

# Columns we need from the line-3 header (positions may vary between versions).
REQUIRED_COLUMNS = ("fps", "frametime", "cpu_load", "gpu_load", "elapsed")

# Classification thresholds in percent — documented in docs/ARCHITECTURE.md
# decision 8. cpu_load is system-wide (module docstring), so the CPU-bound
# bar is deliberately high.
GPU_BOUND_GPU_AVG = 90.0  # gpu_load avg >= this -> GPU is the limiter
CPU_BOUND_CPU_AVG = 60.0  # cpu_load avg >= this (and GPU below) -> CPU is the limiter
CPU_BOUND_GPU_MAX = 75.0  # gpu_load avg must stay below this to call it CPU bound
MIN_SAMPLES = 10  # fewer samples -> "insufficient-data"
FROZEN_TAIL_MIN = 5  # identical trailing samples >= this -> paused/frozen note


@dataclass
class Sample:
    """One logged row, ``log_interval`` apart."""

    fps: float
    frametime: float
    cpu_load: float
    gpu_load: float
    elapsed_ns: int


@dataclass
class Session:
    """All samples of one MangoHud log file (= one game session)."""

    path: Path
    process: str
    date: str
    time: str
    samples: list[Sample]
    skipped_rows: int = 0

    @property
    def duration_s(self) -> float:
        if len(self.samples) < 2:
            return 0.0
        return (self.samples[-1].elapsed_ns - self.samples[0].elapsed_ns) / 1e9

    @property
    def frozen_tail(self) -> int:
        """Trailing samples that repeat the last one exactly (session ended
        paused or frozen). Elapsed time is excluded from the comparison —
        MangoHud keeps writing it. 0 when there is no such run."""
        if len(self.samples) < 2:
            return 0

        def key(s: Sample) -> tuple[float, float, float, float]:
            return (s.fps, s.frametime, s.cpu_load, s.gpu_load)

        count = 1
        last = key(self.samples[-1])
        for s in reversed(self.samples[:-1]):
            if key(s) != last:
                break
            count += 1
        return count if count >= 2 else 0


def parse_session_file(path: Path) -> Session | None:
    """Parse one MangoHud CSV.

    Returns ``None`` when the file name does not match the log naming scheme,
    the file cannot be read, or the line-3 header lacks a required column.
    Malformed data rows are skipped and counted in ``skipped_rows``.
    """
    match = SESSION_FILE_RE.match(path.name)
    if not match:
        return None
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    if len(lines) < 4:  # 3 header lines + at least one data row
        return None
    header = [c.strip() for c in lines[2].split(",")]
    try:
        idx = {name: header.index(name) for name in REQUIRED_COLUMNS}
    except ValueError:
        return None

    samples: list[Sample] = []
    skipped = 0
    for line in lines[3:]:
        if not line.strip():
            continue
        parts = line.split(",")
        try:
            samples.append(
                Sample(
                    fps=float(parts[idx["fps"]]),
                    frametime=float(parts[idx["frametime"]]),
                    cpu_load=float(parts[idx["cpu_load"]]),
                    gpu_load=float(parts[idx["gpu_load"]]),
                    elapsed_ns=int(float(parts[idx["elapsed"]])),
                )
            )
        except (ValueError, IndexError):
            skipped += 1

    return Session(
        path=path,
        process=match.group("process"),
        date=match.group("date"),
        time=match.group("time"),
        samples=samples,
        skipped_rows=skipped,
    )


def discover_sessions(directory: Path) -> list[Session]:
    """All parseable, non-empty sessions in a MangoHud log directory."""
    sessions: list[Session] = []
    try:
        entries = sorted(directory.iterdir())
    except OSError:
        return sessions
    for entry in entries:
        if entry.suffix.lower() != ".csv" or not entry.is_file():
            continue
        session = parse_session_file(entry)
        if session is not None and session.samples:
            sessions.append(session)
    return sessions


def _avg(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _pct(values: list[float], p: float) -> float:
    """Nearest-rank percentile (``p`` in 0..100)."""
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(round(p / 100.0 * (len(ordered) - 1)), len(ordered) - 1)]


@dataclass
class Stats:
    """Aggregate numbers over one or more sessions."""

    samples: int
    duration_s: float
    fps_avg: float
    fps_min: float
    frametime_avg: float
    frametime_p99: float
    cpu_avg: float
    cpu_max: float
    gpu_avg: float
    gpu_max: float
    frozen_tail: int = 0


def stats_for(
    samples: list[Sample], duration_s: float = 0.0, frozen_tail: int = 0
) -> Stats:
    fps = [s.fps for s in samples]
    frametime = [s.frametime for s in samples]
    cpu = [s.cpu_load for s in samples]
    gpu = [s.gpu_load for s in samples]
    return Stats(
        samples=len(samples),
        duration_s=duration_s,
        fps_avg=_avg(fps),
        fps_min=min(fps) if fps else 0.0,
        frametime_avg=_avg(frametime),
        frametime_p99=_pct(frametime, 99),
        cpu_avg=_avg(cpu),
        cpu_max=max(cpu) if cpu else 0.0,
        gpu_avg=_avg(gpu),
        gpu_max=max(gpu) if gpu else 0.0,
        frozen_tail=frozen_tail,
    )


CLASS_GPU = "gpu_bound"
CLASS_CPU = "cpu_bound"
CLASS_MIXED = "mixed"
CLASS_INSUFFICIENT = "insufficient-data"


def classify(stats: Stats) -> str:
    """Honest heuristic — see docs/ARCHITECTURE.md decision 8."""
    if stats.samples < MIN_SAMPLES:
        return CLASS_INSUFFICIENT
    if stats.gpu_avg >= GPU_BOUND_GPU_AVG:
        return CLASS_GPU
    if stats.cpu_avg >= CPU_BOUND_CPU_AVG and stats.gpu_avg < CPU_BOUND_GPU_MAX:
        return CLASS_CPU
    return CLASS_MIXED


_RECOMMENDATIONS = {
    CLASS_GPU: (
        "GPU-limited: extra CPU cores will not raise FPS. Keep "
        "repair_affinity = true (no pinning needed)."
    ),
    CLASS_CPU: (
        "CPU-limited: use ALL cores — repair_affinity = true and NO "
        "numa_node (one node leaves half the physical cores unused)."
    ),
    CLASS_MIXED: (
        "Mixed load: start with repair_affinity = true, no pinning; "
        "verify with `corespread bench` before changing anything."
    ),
    CLASS_INSUFFICIENT: (
        "Too few samples to classify — log a longer session "
        "(or lower log_interval) and run analyze again."
    ),
}


def recommendation(cls: str) -> str:
    return _RECOMMENDATIONS[cls]


@dataclass
class GameReport:
    """One game (process name) with all its sessions and the aggregate."""

    process: str
    sessions: list[tuple[Session, Stats, str]]  # (session, stats, class)
    aggregate: Stats
    classification: str


def analyze_sessions(sessions: list[Session]) -> list[GameReport]:
    """Group sessions by process name; classify each game on its aggregate
    stats (sample-weighted across all of its sessions)."""
    by_process: dict[str, list[Session]] = {}
    for session in sessions:
        by_process.setdefault(session.process, []).append(session)

    reports: list[GameReport] = []
    for process in sorted(by_process):
        group = sorted(by_process[process], key=lambda s: (s.date, s.time))
        per_session: list[tuple[Session, Stats, str]] = []
        all_samples: list[Sample] = []
        for session in group:
            stats = stats_for(session.samples, session.duration_s, session.frozen_tail)
            per_session.append((session, stats, classify(stats)))
            all_samples.extend(session.samples)
        aggregate = stats_for(
            all_samples,
            sum(s.duration_s for s in group),
            max((s.frozen_tail for s in group), default=0),
        )
        reports.append(
            GameReport(
                process=process,
                sessions=per_session,
                aggregate=aggregate,
                classification=classify(aggregate),
            )
        )
    return reports


def format_report(reports: list[GameReport]) -> str:
    """Human-readable report; one block per game, sessions listed below."""
    if not reports:
        return "No MangoHud CSV sessions found."
    blocks: list[str] = []
    for report in reports:
        agg = report.aggregate
        lines = [
            report.process,
            f"  sessions {len(report.sessions)}   samples {agg.samples}   "
            f"logged {agg.duration_s / 60:.1f} min",
            f"  fps    avg {agg.fps_avg:7.1f}    min {agg.fps_min:7.1f}",
            f"  frame  avg {agg.frametime_avg:6.2f} ms   p99 {agg.frametime_p99:6.2f} ms",
            f"  cpu    avg {agg.cpu_avg:5.1f} %    max {agg.cpu_max:5.1f} %   (system-wide)",
            f"  gpu    avg {agg.gpu_avg:5.1f} %    max {agg.gpu_max:5.1f} %",
            f"  class  {report.classification}",
            f"  -> {recommendation(report.classification)}",
        ]
        if agg.frozen_tail >= FROZEN_TAIL_MIN:
            lines.append(
                f"  note: last {agg.frozen_tail} samples identical "
                "(session ended paused/frozen)"
            )
        for session, stats, cls in report.sessions:
            skipped = (
                f"  ({session.skipped_rows} malformed rows skipped)"
                if session.skipped_rows
                else ""
            )
            lines.append(
                f"    - {session.date} {session.time}  {stats.duration_s / 60:5.1f} min  "
                f"{stats.samples:5d} samples  fps avg {stats.fps_avg:6.1f}  "
                f"cpu avg {stats.cpu_avg:5.1f}  gpu avg {stats.gpu_avg:5.1f}  "
                f"[{cls}]{skipped}"
            )
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def reports_to_json(reports: list[GameReport]) -> dict:
    """Machine-readable form of :func:`format_report`."""
    return {
        "games": [
            {
                "process": r.process,
                "classification": r.classification,
                "recommendation": recommendation(r.classification),
                "sessions": len(r.sessions),
                "samples": r.aggregate.samples,
                "duration_s": round(r.aggregate.duration_s, 1),
                "fps_avg": round(r.aggregate.fps_avg, 2),
                "fps_min": round(r.aggregate.fps_min, 2),
                "frametime_avg_ms": round(r.aggregate.frametime_avg, 3),
                "frametime_p99_ms": round(r.aggregate.frametime_p99, 3),
                "cpu_load_avg": round(r.aggregate.cpu_avg, 2),
                "cpu_load_max": round(r.aggregate.cpu_max, 2),
                "gpu_load_avg": round(r.aggregate.gpu_avg, 2),
                "gpu_load_max": round(r.aggregate.gpu_max, 2),
                "frozen_tail_samples": r.aggregate.frozen_tail,
                "session_list": [
                    {
                        "file": s.path.name,
                        "date": s.date,
                        "time": s.time,
                        "duration_s": round(st.duration_s, 1),
                        "samples": st.samples,
                        "fps_avg": round(st.fps_avg, 2),
                        "cpu_load_avg": round(st.cpu_avg, 2),
                        "gpu_load_avg": round(st.gpu_avg, 2),
                        "malformed_rows": s.skipped_rows,
                        "classification": cls,
                    }
                    for s, st, cls in r.sessions
                ],
            }
            for r in reports
        ]
    }
