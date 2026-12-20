"""CLI smoke tests — run subcommands against the real system (read-only ones)."""

from __future__ import annotations

import pytest

from corespread import cli


class TestParser:
    def test_version(self, capsys):
        with pytest.raises(SystemExit) as exc:
            cli.main(["--version"])
        assert exc.value.code == 0
        assert "corespread" in capsys.readouterr().out

    def test_help_lists_subcommands(self, capsys):
        with pytest.raises(SystemExit):
            cli.main(["--help"])
        out = capsys.readouterr().out
        for sub in ("topology", "status", "repair", "pin", "bench", "watch", "scan", "analyze"):
            assert sub in out

    def test_missing_subcommand_fails(self):
        with pytest.raises(SystemExit) as exc:
            cli.main([])
        assert exc.value.code == 2


class TestReadOnlyCommands:
    def test_topology_runs(self, capsys):
        assert cli.main(["topology"]) == 0
        out = capsys.readouterr().out
        assert "Online CPUs" in out
        assert "NUMA nodes" in out

    def test_status_short_sample(self, capsys):
        assert cli.main(["status", "--duration", "0.1"]) == 0
        out = capsys.readouterr().out
        assert "Per-core utilization" in out

    def test_status_json(self, capsys):
        import json
        assert cli.main(["status", "--duration", "0.1", "--json"]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert "per_core_busy_pct" in payload
        assert isinstance(payload["per_core_busy_pct"], dict)

    def test_repair_missing_pid_errors(self, capsys):
        # nonexistent pid -> optimize() reports skip; exit code stays 0
        # because a skip is a valid, reported outcome
        rc = cli.main(["repair", "--pid", "2147483647"])
        assert rc == 0
        assert "no longer exists" in capsys.readouterr().out

    def test_watch_without_config_exits_2(self, capsys, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
        rc = cli.main(["watch"])
        assert rc == 2
        assert "No config file" in capsys.readouterr().err


class TestConfigReloadHelpers:
    def test_stat_key_changes_with_content(self, tmp_path):
        p = tmp_path / "c.toml"
        p.write_text("[daemon]\ninterval = 3\n", encoding="utf-8")
        key1 = cli._config_stat(p)
        p.write_text("[daemon]\ninterval = 30\n", encoding="utf-8")  # different size
        assert cli._config_stat(p) != key1

    def test_stat_key_missing_file(self, tmp_path):
        assert cli._config_stat(tmp_path / "nope.toml") is None

    def test_reload_ok(self, tmp_path):
        p = tmp_path / "c.toml"
        p.write_text("[daemon]\ninterval = 9\n", encoding="utf-8")
        cfg, err = cli._reload_config(p)
        assert err is None
        assert cfg is not None
        assert cfg.watch_interval == 9.0

    def test_reload_missing_file(self, tmp_path):
        cfg, err = cli._reload_config(tmp_path / "nope.toml")
        assert cfg is None and err

    def test_reload_invalid_keeps_error(self, tmp_path):
        p = tmp_path / "c.toml"
        p.write_text("[daemon]\ninterval = 0\n", encoding="utf-8")
        cfg, err = cli._reload_config(p)
        assert cfg is None
        assert err is not None
        assert "interval" in err

    def test_topology_shows_node_labels(self, capsys, tmp_path):
        p = tmp_path / "c.toml"
        p.write_text('[node_labels]\n0 = "Slot-Test"\n', encoding="utf-8")
        rc = cli.main(["topology", "--config", str(p)])
        assert rc == 0
        out = capsys.readouterr().out
        assert "Total cores" in out
        if "node 0:" in out:  # real machine/CI with a node 0 present
            assert "Slot-Test" in out
