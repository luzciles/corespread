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
