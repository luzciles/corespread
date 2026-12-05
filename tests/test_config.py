"""Tests for corespread.config (TOML parsing, defaults, validation)."""

from __future__ import annotations

import pytest

from corespread import config

SAMPLE = """
[daemon]
interval = 7.5
telemetry_dir = "/tmp/corespread-test"

[[games]]
patterns = ["fallout4*"]
exe_contains = ["steamapps/common/fallout 4"]
repair_affinity = true
numa_node = 1
numa_physical_only = false

[[games]]
patterns = ["spthegame"]
repair_affinity = false
"""


class TestLoad:
    def test_sample_parses(self, tmp_path):
        p = tmp_path / "config.toml"
        p.write_text(SAMPLE)
        cfg = config.load(p)
        assert cfg.watch_interval == 7.5
        assert cfg.telemetry_dir == "/tmp/corespread-test"
        assert len(cfg.games) == 2
        g0, g1 = cfg.games
        assert g0.patterns == ["fallout4*"]
        assert g0.exe_contains == ["steamapps/common/fallout 4"]
        assert g0.numa_node == 1
        assert g0.numa_physical_only is False
        assert g1.repair_affinity is False
        assert g1.numa_node is None  # omitted -> no pinning

    def test_missing_file_gives_defaults(self, tmp_path):
        cfg = config.load(tmp_path / "nope.toml")
        assert cfg.games == []
        assert cfg.watch_interval == 5.0

    def test_invalid_interval_raises(self, tmp_path):
        p = tmp_path / "bad.toml"
        p.write_text("[daemon]\ninterval = 0\n")
        with pytest.raises(ValueError):
            config.load(p)

    def test_invalid_numa_node_raises(self, tmp_path):
        p = tmp_path / "bad.toml"
        p.write_text("[[games]]\nnuma_node = -2\n")
        with pytest.raises(ValueError):
            config.load(p)

    def test_auto_numa_minus_one_allowed(self, tmp_path):
        p = tmp_path / "auto.toml"
        p.write_text("[[games]]\nnuma_node = -1\n")
        cfg = config.load(p)
        assert cfg.games[0].numa_node == -1


class TestPaths:
    def test_explicit_candidate(self, tmp_path):
        p = tmp_path / "c.toml"
        assert config.candidate_paths(p) == [p]

    def test_load_first_existing(self, tmp_path):
        p = tmp_path / "exists.toml"
        p.write_text("[daemon]\ninterval = 3\n")
        cfg, used = config.load_first_existing([tmp_path / "missing.toml", p])
        assert used == p
        assert cfg.watch_interval == 3.0

    def test_load_first_existing_none(self, tmp_path):
        cfg, used = config.load_first_existing([tmp_path / "missing.toml"])
        assert used is None
        assert cfg.games == []
