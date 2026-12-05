"""Tests for the MangoHud CSV analysis (`corespread analyze`)."""

from __future__ import annotations

import json

import pytest

from corespread import analyze
from corespread.cli import main

HEADER1 = "os,cpu,gpu,ram,kernel,driver,cpuscheduler"
HEADER2 = "Steam Runtime 4,AMD Test CPU,AMD Test GPU,1000,6.0,,performance"
HEADER3 = (
    "fps,frametime,cpu_load,cpu_power,gpu_load,cpu_temp,gpu_temp,"
    "gpu_core_clock,gpu_mem_clock,gpu_vram_used,gpu_power,ram_used,"
    "swap_used,process_rss,cpu_mhz,elapsed"
)


def write_session(path, rows):
    """Write a well-formed MangoHud CSV.

    ``rows``: list of (fps, frametime, cpu_load, gpu_load, elapsed_ns).
    """
    lines = [HEADER1, HEADER2, HEADER3]
    for fps, frametime, cpu, gpu, elapsed in rows:
        lines.append(
            f"{fps},{frametime},{cpu},100,{gpu},50,40,1000,1000,1,100,10,1,0,2000,{elapsed}"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def rows(n, fps=60.0, cpu=30.0, gpu=50.0, step_ns=1_000_000_000):
    return [(fps, 1000.0 / fps, cpu, gpu, i * step_ns) for i in range(n)]


class TestParse:
    def test_parses_real_layout(self, tmp_path):
        p = tmp_path / "MyGame_2026-12-06_01-02-03.csv"
        write_session(
            p,
            [
                (60.0, 16.66, 30.0, 80.0, 0),
                (61.0, 16.39, 31.0, 81.0, 1_000_000_000),
            ],
        )
        session = analyze.parse_session_file(p)
        assert session is not None
        assert session.process == "MyGame"
        assert session.date == "2026-12-06"
        assert session.time == "01-02-03"
        assert len(session.samples) == 2
        assert session.samples[0].fps == 60.0
        assert session.samples[1].gpu_load == 81.0
        assert session.duration_s == pytest.approx(1.0)
        assert session.frozen_tail == 0

    def test_wrong_name_rejected(self, tmp_path):
        p = tmp_path / "random.csv"
        write_session(p, rows(3))
        assert analyze.parse_session_file(p) is None

    def test_missing_column_rejected(self, tmp_path):
        p = tmp_path / "MyGame_2026-12-06_01-02-03.csv"
        p.write_text("a,b,c\n1,2,3\n4,5,6\n7,8,9\n", encoding="utf-8")
        assert analyze.parse_session_file(p) is None

    def test_short_file_rejected(self, tmp_path):
        p = tmp_path / "MyGame_2026-12-06_01-02-03.csv"
        p.write_text(f"{HEADER1}\n{HEADER2}\n{HEADER3}\n", encoding="utf-8")
        assert analyze.parse_session_file(p) is None

    def test_malformed_rows_skipped(self, tmp_path):
        p = tmp_path / "MyGame_2026-12-06_01-02-03.csv"
        write_session(p, rows(3))
        p.write_text(p.read_text(encoding="utf-8") + "garbage,row,here\n", encoding="utf-8")
        session = analyze.parse_session_file(p)
        assert len(session.samples) == 3
        assert session.skipped_rows == 1

    def test_nonexistent_file_returns_none(self, tmp_path):
        assert analyze.parse_session_file(tmp_path / "nope.csv") is None


class TestStats:
    def test_known_values(self):
        samples = [
            analyze.Sample(60.0, 16.0, 20.0, 50.0, 0),
            analyze.Sample(40.0, 25.0, 30.0, 60.0, 1_000_000_000),
            analyze.Sample(50.0, 20.0, 40.0, 70.0, 2_000_000_000),
        ]
        stats = analyze.stats_for(samples, duration_s=2.0)
        assert stats.samples == 3
        assert stats.fps_avg == pytest.approx(50.0)
        assert stats.fps_min == pytest.approx(40.0)
        assert stats.frametime_avg == pytest.approx(20.3333, abs=1e-3)
        assert stats.frametime_p99 == pytest.approx(25.0)  # nearest-rank over [16,20,25]
        assert stats.cpu_avg == pytest.approx(30.0)
        assert stats.cpu_max == pytest.approx(40.0)
        assert stats.gpu_avg == pytest.approx(60.0)
        assert stats.gpu_max == pytest.approx(70.0)
        assert stats.duration_s == pytest.approx(2.0)

    def test_empty_samples_no_crash(self):
        stats = analyze.stats_for([])
        assert stats.samples == 0
        assert stats.fps_avg == 0.0
        assert stats.fps_min == 0.0


class TestFrozenTail:
    def test_identical_tail_detected(self, tmp_path):
        p = tmp_path / "MyGame_2026-12-06_01-02-03.csv"
        write_session(p, rows(5) + [(99.0, 1.0, 1.0, 99.0, 50 + i) for i in range(6)])
        session = analyze.parse_session_file(p)
        assert session.frozen_tail == 6

    def test_varying_tail_zero(self, tmp_path):
        p = tmp_path / "MyGame_2026-12-06_01-02-03.csv"
        write_session(p, [(60.0 + i, 16.0, 30.0, 50.0, i * 1_000_000_000) for i in range(6)])
        session = analyze.parse_session_file(p)
        assert session.frozen_tail == 0


class TestClassify:
    def _stats(self, n, cpu, gpu):
        samples = [
            analyze.Sample(60.0, 16.0, cpu, gpu, i * 1_000_000_000) for i in range(n)
        ]
        return analyze.stats_for(samples)

    def test_gpu_bound(self):
        assert analyze.classify(self._stats(20, 30.0, 95.0)) == analyze.CLASS_GPU

    def test_gpu_boundary_inclusive(self):
        stats = self._stats(20, 30.0, analyze.GPU_BOUND_GPU_AVG)
        assert analyze.classify(stats) == analyze.CLASS_GPU

    def test_cpu_bound(self):
        assert analyze.classify(self._stats(20, 70.0, 40.0)) == analyze.CLASS_CPU

    def test_cpu_blocked_when_gpu_high(self):
        # gpu avg 80 (< 90, so not gpu_bound) but >= 75 -> not cpu_bound
        assert analyze.classify(self._stats(20, 70.0, 80.0)) == analyze.CLASS_MIXED

    def test_mixed(self):
        assert analyze.classify(self._stats(20, 30.0, 70.0)) == analyze.CLASS_MIXED

    def test_insufficient_data(self):
        assert (
            analyze.classify(self._stats(5, 70.0, 40.0)) == analyze.CLASS_INSUFFICIENT
        )

    def test_recommendation_for_every_class(self):
        for cls in (
            analyze.CLASS_GPU,
            analyze.CLASS_CPU,
            analyze.CLASS_MIXED,
            analyze.CLASS_INSUFFICIENT,
        ):
            assert analyze.recommendation(cls)


class TestGrouping:
    def test_sessions_grouped_by_process(self, tmp_path):
        write_session(tmp_path / "MyGame_2026-12-05_20-00-00.csv", rows(20, cpu=70.0, gpu=40.0))
        write_session(tmp_path / "MyGame_2026-12-06_21-00-00.csv", rows(20, cpu=70.0, gpu=40.0))
        write_session(tmp_path / "Other_2026-12-06_21-00-00.csv", rows(20, gpu=95.0))
        (tmp_path / "notes.txt").write_text("ignored", encoding="utf-8")

        sessions = analyze.discover_sessions(tmp_path)
        assert len(sessions) == 3

        reports = analyze.analyze_sessions(sessions)
        assert [r.process for r in reports] == ["MyGame", "Other"]

        mygame = reports[0]
        assert len(mygame.sessions) == 2
        assert mygame.aggregate.samples == 40
        assert mygame.classification == analyze.CLASS_CPU

        assert reports[1].classification == analyze.CLASS_GPU

    def test_discover_ignores_non_matching_files(self, tmp_path):
        write_session(tmp_path / "MyGame_2026-12-06_01-02-03.csv", rows(3))
        (tmp_path / "notalog.csv").write_text("x", encoding="utf-8")
        assert len(analyze.discover_sessions(tmp_path)) == 1


class TestCli:
    def test_analyze_dir(self, tmp_path, capsys):
        write_session(tmp_path / "MyGame_2026-12-06_01-02-03.csv", rows(20, cpu=70.0, gpu=40.0))
        assert main(["analyze", "--dir", str(tmp_path)]) == 0
        out = capsys.readouterr().out
        assert "MyGame" in out
        assert "cpu_bound" in out

    def test_analyze_missing_dir(self, capsys):
        assert main(["analyze", "--dir", "/nonexistent/path"]) == 1
        assert "not found" in capsys.readouterr().err

    def test_analyze_json(self, tmp_path, capsys):
        write_session(tmp_path / "MyGame_2026-12-06_01-02-03.csv", rows(20, gpu=95.0))
        assert main(["analyze", "--dir", str(tmp_path), "--json"]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["source"] == str(tmp_path)
        game = payload["games"][0]
        assert game["process"] == "MyGame"
        assert game["classification"] == "gpu_bound"
        assert game["samples"] == 20
        assert len(game["session_list"]) == 1
        assert game["session_list"][0]["file"] == "MyGame_2026-12-06_01-02-03.csv"

    def test_analyze_single_csv(self, tmp_path, capsys):
        p = tmp_path / "MyGame_2026-12-06_01-02-03.csv"
        write_session(p, rows(20, gpu=95.0))
        assert main(["analyze", "--csv", str(p)]) == 0
        assert "gpu_bound" in capsys.readouterr().out

    def test_analyze_bad_csv_errors(self, tmp_path, capsys):
        assert main(["analyze", "--csv", str(tmp_path / "nope.csv")]) == 1
        assert "error" in capsys.readouterr().err
