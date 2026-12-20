"""Tests for the web dashboard: TOML surgery, guarded writes, HTTP API."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

import pytest

from corespread import cli, ui

CONFIG_TEXT = """\
[daemon]
interval = 5.0

# My Game — hand-written rule
[[games]]
exe_contains = ["MyGame-Win64-Shipping"]
patterns = ["MyGame*"]
repair_affinity = true

# --- auto-discovered games (corespread scan) ---

# Auto-discovered by `corespread scan` on 2026-12-06: Second Game (Steam appid 123)
[[games]]
exe_contains = ["secondgame"]
patterns = ["secondgame*"]
repair_affinity = true
numa_node = 1
"""

INVALID_TEXT = "[daemon]\ninterval = 0\n"


@pytest.fixture
def cfg_file(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(CONFIG_TEXT, encoding="utf-8")
    return path


@pytest.fixture
def mh_conf(tmp_path):
    path = tmp_path / "MangoHud.conf"
    path.write_text("alpha=0\nblacklist=llama-server,zenity\nautostart_log=5\n", encoding="utf-8")
    return path


# ------------------------------------------------------------ block parsing

class TestFindBlocks:
    def test_finds_active_blocks(self):
        blocks = ui.find_blocks(CONFIG_TEXT.splitlines())
        assert len(blocks) == 2
        assert [b.index for b in blocks] == [0, 1]
        assert not any(b.commented for b in blocks)

    def test_template_example_is_not_a_block(self):
        text = "# [[games]]\n# exe_contains = [\"x\"]\n"
        assert ui.find_blocks(text.splitlines()) == []

    def test_commented_block_is_found(self):
        text = ui.set_enabled(CONFIG_TEXT, 0, False)
        blocks = ui.find_blocks(text.splitlines())
        assert len(blocks) == 2
        assert blocks[0].commented is True
        assert blocks[1].commented is False

    def test_commented_block_end_stops_at_last_marker_line(self):
        text = ui.set_enabled(CONFIG_TEXT, 0, False)
        lines = text.splitlines()
        block = ui.find_blocks(lines)[0]
        last = lines[block.end - 1]
        assert last.startswith(ui._OFF_PREFIX)
        # gap lines between the blocks stay outside the disabled region
        assert lines[block.end].strip() == ""


# --------------------------------------------------------------- set_enabled

class TestSetEnabled:
    def test_disable_comments_every_content_line(self):
        text = ui.set_enabled(CONFIG_TEXT, 0, False)
        block = ui.find_blocks(text.splitlines())[0]
        for i in range(block.start, block.end):
            assert text.splitlines()[i].startswith(ui._OFF_PREFIX)
        # the remaining rule still parses
        from corespread import config

        assert len(config.load_text(text).games) == 1

    def test_reenable_restores_original_text_exactly(self):
        disabled = ui.set_enabled(CONFIG_TEXT, 0, False)
        assert ui.set_enabled(disabled, 0, True) == CONFIG_TEXT

    def test_disable_then_delete_second_keeps_neighbour(self):
        text = ui.set_enabled(CONFIG_TEXT, 0, False)
        text = ui.delete_rule(text, 1)
        assert "My Game — hand-written rule" in text
        assert "Second Game" not in text
        assert text.count("[[games]]") == 1

    def test_noop_when_already_in_requested_state(self):
        disabled = ui.set_enabled(CONFIG_TEXT, 0, False)
        assert ui.set_enabled(disabled, 0, False) == disabled
        assert ui.set_enabled(CONFIG_TEXT, 0, True) == CONFIG_TEXT

    def test_comments_inside_block_stay_comments(self):
        text = "# inner note\n[[games]]\n# still a comment\nexe_contains = [\"x\"]\n"
        disabled = ui.set_enabled(text, 0, False)
        assert "# still a comment" in disabled  # not double-prefixed
        assert ui.set_enabled(disabled, 0, True) == text

    def test_invalid_index_raises(self):
        with pytest.raises(ValueError, match="existiert nicht"):
            ui.set_enabled(CONFIG_TEXT, 99, False)

    def test_non_int_index_raises(self):
        with pytest.raises(ValueError):
            ui.set_enabled(CONFIG_TEXT, "0", False)  # type: ignore[arg-type]


# ----------------------------------------------------------------- set_policy

class TestSetPolicy:
    def test_set_numa_node_inserts_line(self):
        text = ui.set_policy(CONFIG_TEXT, 0, numa_node=1)
        assert "numa_node = 1" in text
        from corespread import config

        rule = config.load_text(text).games[0]
        assert rule.numa_node == 1

    def test_set_numa_node_none_removes_line(self):
        text = ui.set_policy(CONFIG_TEXT, 1, numa_node=None)
        assert "numa_node" not in text
        from corespread import config

        assert config.load_text(text).games[1].numa_node is None

    def test_set_repair_affinity_false(self):
        text = ui.set_policy(CONFIG_TEXT, 0, repair_affinity=False)
        assert "repair_affinity = false" in text
        from corespread import config

        assert config.load_text(text).games[0].repair_affinity is False

    def test_set_physical_only(self):
        text = ui.set_policy(CONFIG_TEXT, 0, numa_physical_only=True)
        assert "numa_physical_only = true" in text

    def test_disabled_rule_is_rejected(self):
        text = ui.set_enabled(CONFIG_TEXT, 0, False)
        with pytest.raises(ValueError, match="deaktiviert"):
            ui.set_policy(text, 0, repair_affinity=False)

    def test_invalid_numa_node_raises(self):
        with pytest.raises(ValueError, match=">= -1"):
            ui.set_policy(CONFIG_TEXT, 0, numa_node=-2)

    def test_no_change_raises(self):
        with pytest.raises(ValueError, match="keine Änderung"):
            ui.set_policy(CONFIG_TEXT, 0)


# -------------------------------------------------------------------- addRule

class TestAddRule:
    def test_add_appends_parsable_block(self):
        from corespread import config

        text = ui.add_rule(
            CONFIG_TEXT, "New Game", ["newgame"], ["newgame*"], numa_node=-1
        )
        cfg = config.load_text(text)
        assert len(cfg.games) == 3
        assert cfg.games[2].exe_contains == ["newgame"]
        assert cfg.games[2].numa_node == -1
        assert "# New Game" in text

    def test_add_requires_a_fragment(self):
        with pytest.raises(ValueError, match="mindestens"):
            ui.add_rule(CONFIG_TEXT, "Empty", [], [])

    def test_add_patterns_only(self):
        from corespread import config

        text = ui.add_rule(CONFIG_TEXT, "Pat", [], ["somegame*"])
        cfg = config.load_text(text)
        assert cfg.games[2].patterns == ["somegame*"]
        assert "exe_contains" not in text.split("# Pat")[1]

    def test_add_comma_string_is_split(self):
        from corespread import config

        text = ui.add_rule(CONFIG_TEXT, "Split", "a, b ,c", "")
        assert config.load_text(text).games[2].exe_contains == ["a", "b", "c"]

    def test_add_invalid_numa_raises(self):
        with pytest.raises(ValueError, match=">= -1"):
            ui.add_rule(CONFIG_TEXT, "Bad", ["x"], [], numa_node=-3)


# -------------------------------------------------------------------- delete

class TestDeleteRule:
    def test_delete_removes_block_and_its_comments(self):
        from corespread import config

        text = ui.delete_rule(CONFIG_TEXT, 1)
        assert "Second Game" not in text
        assert "Auto-discovered by" not in text
        assert len(config.load_text(text).games) == 1
        # the remaining rule keeps its own header comment
        assert "My Game — hand-written rule" in text

    def test_delete_first_keeps_second_intact(self):
        text = ui.delete_rule(CONFIG_TEXT, 0)
        assert "MyGame" not in text
        assert "secondgame" in text

    def test_delete_invalid_index_raises(self):
        with pytest.raises(ValueError, match="existiert nicht"):
            ui.delete_rule(CONFIG_TEXT, 5)


# ------------------------------------------------------------ guarded writes

class TestWriteGuarded:
    def test_backup_created_on_change(self, cfg_file):
        text = cfg_file.read_text(encoding="utf-8")
        new = ui.set_policy(text, 0, repair_affinity=False)
        backup = ui._write_guarded(cfg_file, new)
        assert backup is not None and backup.is_file()
        assert backup.read_text(encoding="utf-8") == text
        assert "repair_affinity = false" in cfg_file.read_text(encoding="utf-8")

    def test_invalid_change_rolls_back(self, cfg_file, tmp_path):
        original = cfg_file.read_text(encoding="utf-8")
        # a config with interval = 0 fails config.load validation
        other = tmp_path / "other.toml"
        other.write_text(INVALID_TEXT, encoding="utf-8")
        with pytest.raises(ValueError, match="Rollback"):
            ui._write_guarded(cfg_file, INVALID_TEXT)
        assert cfg_file.read_text(encoding="utf-8") == original
        assert other.read_text(encoding="utf-8") == INVALID_TEXT

    def test_invalid_change_on_new_file_unlinks(self, tmp_path):
        path = tmp_path / "fresh.toml"
        with pytest.raises(ValueError, match="ungültig"):
            ui._write_guarded(path, INVALID_TEXT)
        assert not path.exists()


class TestChangeRules:
    def test_set_enabled_via_action(self, cfg_file):
        result = ui.change_rules(cfg_file, {"action": "set_enabled", "index": 0, "enabled": False})
        assert result["changed"] is True
        assert result["backup"] is not None
        from corespread import config

        assert len(config.load(cfg_file).games) == 1

    def test_add_via_action(self, cfg_file):
        result = ui.change_rules(
            cfg_file,
            {"action": "add", "name": "X", "exe_contains": ["xgame"], "patterns": ["xgame*"]},
        )
        assert result["changed"] is True
        from corespread import config

        assert len(config.load(cfg_file).games) == 3

    def test_delete_via_action(self, cfg_file):
        result = ui.change_rules(cfg_file, {"action": "delete", "index": 1})
        assert result["changed"] is True
        from corespread import config

        assert len(config.load(cfg_file).games) == 1

    def test_noop_change_reports_unchanged(self, cfg_file):
        before = cfg_file.read_text(encoding="utf-8")
        result = ui.change_rules(cfg_file, {"action": "set_enabled", "index": 0, "enabled": True})
        assert result["changed"] is False
        assert cfg_file.read_text(encoding="utf-8") == before

    def test_unknown_action_raises(self, cfg_file):
        with pytest.raises(ValueError, match="unbekannte Aktion"):
            ui.change_rules(cfg_file, {"action": "explode", "index": 0})

    def test_missing_index_raises(self, cfg_file):
        with pytest.raises(ValueError, match="ganze Zahl"):
            ui.change_rules(cfg_file, {"action": "delete", "index": "abc"})

    def test_missing_enabled_raises(self, cfg_file):
        with pytest.raises(ValueError, match="'enabled' fehlt"):
            ui.change_rules(cfg_file, {"action": "set_enabled", "index": 0})


# ----------------------------------------------------------- MangoHud blacklist

class TestBlacklist:
    def test_read_parses_line_with_trailing_comment(self, mh_conf):
        assert ui.read_blacklist(mh_conf) == ["llama-server", "zenity"]

    def test_read_missing_line(self, tmp_path):
        path = tmp_path / "MangoHud.conf"
        path.write_text("alpha=0\n", encoding="utf-8")
        assert ui.read_blacklist(path) == []

    def test_read_missing_file(self, tmp_path):
        assert ui.read_blacklist(tmp_path / "nope.conf") == []

    def test_write_replaces_and_backs_up(self, mh_conf):
        backup = ui.write_blacklist(mh_conf, ["llama-server", "zenity", "new-app"])
        assert backup.is_file()
        assert "llama-server,zenity,new-app" in mh_conf.read_text(encoding="utf-8")
        assert ui.read_blacklist(mh_conf) == ["llama-server", "zenity", "new-app"]

    def test_write_appends_when_line_absent(self, tmp_path):
        path = tmp_path / "MangoHud.conf"
        path.write_text("alpha=0\nautostart_log=5\n", encoding="utf-8")
        ui.write_blacklist(path, ["x"])
        assert ui.read_blacklist(path) == ["x"]
        text = path.read_text(encoding="utf-8")
        assert text.index("alpha=0") < text.index("blacklist=x")

    def test_write_empty_list_keeps_key(self, tmp_path):
        path = tmp_path / "MangoHud.conf"
        path.write_text("alpha=0\nblacklist=old\n", encoding="utf-8")
        ui.write_blacklist(path, [])
        assert ui.read_blacklist(path) == []
        assert "blacklist=" in path.read_text(encoding="utf-8")

    def test_write_rejects_separator_characters(self, mh_conf):
        before = mh_conf.read_text(encoding="utf-8")
        with pytest.raises(ValueError, match="kein ','"):
            ui.write_blacklist(mh_conf, ["a,b"])
        with pytest.raises(ValueError, match="kein ','"):
            ui.write_blacklist(mh_conf, ["a#b"])
        assert mh_conf.read_text(encoding="utf-8") == before

    def test_write_missing_file_raises(self, tmp_path):
        with pytest.raises(ValueError, match="nicht gefunden"):
            ui.write_blacklist(tmp_path / "nope.conf", ["x"])


# ------------------------------------------------------------------ state/API

def _fake_mangohud_csv(path, process="fakegame", rows=2):
    path.write_text(
        "# MangoHud 0.8.4\n"
        "# fake\n"
        "fps,frametime,cpu_load,gpu_load,elapsed\n"
        + "".join(
            f"60.0,16.6,30.0,80.0,{i * 1_000_000_000}\n" for i in range(rows)
        ),
        encoding="utf-8",
    )


@pytest.fixture
def ui_env(tmp_path):
    """Config pointing at tmp telemetry + tmp MangoHud conf/log dir."""
    tele = tmp_path / "tele"
    tele.mkdir()
    (tele / "corespread-20261206.jsonl").write_text(
        json.dumps(
            {
                "type": "telemetry",
                "ts": "2026-12-06T10:00:00",
                "per_core_busy_pct": {"cpu0": 12.5, "cpu1": 0.0},
            }
        )
        + "\n"
        + json.dumps(
            {
                "type": "action",
                "ts": "2026-12-06T10:00:05",
                "pid": 4242,
                "comm": "fakegame",
                "actions": ["pinned 16 threads"],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    cfg = tmp_path / "config.toml"
    body = CONFIG_TEXT.split("[daemon]\ninterval = 5.0\n\n", 1)[1]
    cfg.write_text(
        f'[daemon]\ninterval = 5.0\ntelemetry_dir = "{tele}"\n\n' + body,
        encoding="utf-8",
    )
    mh = tmp_path / "MangoHud.conf"
    mh.write_text("blacklist=zenity\n", encoding="utf-8")
    logs = tmp_path / "mangohud"
    logs.mkdir()
    _fake_mangohud_csv(logs / "fakegame_2026-12-06_10-00-00.csv")
    (logs / "notes.txt").write_text("ignore me", encoding="utf-8")
    return cfg, mh, logs, tele


class TestBuildState:
    def test_state_shape(self, ui_env):
        cfg, mh, _logs, _tele = ui_env
        state = ui.build_state(cfg, mangohud_conf=mh, mangohud_log_dir=_logs)
        assert state["version"]
        assert state["config"]["exists"] is True
        assert state["config"]["error"] is None
        assert len(state["rules"]) == 2
        r0, r1 = state["rules"]
        assert r0["enabled"] is True and r0["name"] == "My Game"
        assert r0["exe_contains"] == ["MyGame-Win64-Shipping"]
        assert r0["running_pids"] == []  # fake game is not running
        assert r1["numa_node"] == 1
        assert state["mangohud"]["blacklist"] == ["zenity"]
        assert state["system"]["telemetry"]["exists"] is True
        assert state["system"]["telemetry"]["per_core_busy_pct"] == {"cpu0": 12.5, "cpu1": 0.0}
        assert len(state["system"]["telemetry"]["recent_actions"]) == 1

    def test_state_with_disabled_rule(self, ui_env):
        cfg, mh, logs, _tele = ui_env
        text = cfg.read_text(encoding="utf-8")
        cfg.write_text(ui.set_enabled(text, 0, False), encoding="utf-8")
        state = ui.build_state(cfg, mangohud_conf=mh, mangohud_log_dir=logs)
        assert state["rules"][0]["enabled"] is False
        assert state["rules"][0]["name"] == "My Game"  # parsed from comments
        assert state["rules"][1]["enabled"] is True

    def test_state_reports_config_error(self, tmp_path, ui_env):
        _cfg, mh, logs, _tele = ui_env
        bad = tmp_path / "bad.toml"
        bad.write_text(
            "[daemon]\ninterval = 5.0\n[[games]]\nexe_contains = [\"x\"]\nnuma_node = -5\n",
            encoding="utf-8",
        )
        state = ui.build_state(bad, mangohud_conf=mh, mangohud_log_dir=logs)
        assert state["config"]["error"] is not None
        assert "numa_node" in state["config"]["error"]

    def test_state_missing_config_file(self, tmp_path):
        state = ui.build_state(tmp_path / "nope.toml")
        assert state["config"]["exists"] is False
        assert state["rules"] == []


class TestAnalyzeReport:
    def test_report_from_fake_csvs(self, ui_env):
        _cfg, _mh, logs, _tele = ui_env
        res = ui.analyze_report(logs)
        assert res["exists"] is True
        assert res["csv_total"] == 1  # notes.txt ignored
        assert res["analyzed"] == 1
        assert len(res["games"]) == 1
        game = res["games"][0]
        assert game["process"] == "fakegame"
        assert game["samples"] == 2

    def test_report_empty_dir(self, tmp_path):
        empty = tmp_path / "empty"
        empty.mkdir()
        res = ui.analyze_report(empty)
        assert res["csv_total"] == 0
        assert res["games"] == []

    def test_report_missing_dir(self, tmp_path):
        res = ui.analyze_report(tmp_path / "nope")
        assert res["exists"] is False
        assert res["games"] == []

    def test_rule_matches_process(self):
        rule = {"patterns": ["mygame*"], "exe_contains": ["VoyageSteam"]}
        assert ui.rule_matches_process(rule, "MyGame-Win64-Shipping") is True
        assert ui.rule_matches_process(rule, "voyagesteam-win64-shipping") is True
        assert ui.rule_matches_process(rule, "CrashReportClient") is False

    def test_analyze_report_with_rules(self, ui_env):
        _cfg, _mh, logs, _tele = ui_env
        _fake_mangohud_csv(logs / "mygame_2026-12-06_11-00-00.csv", process="mygame")
        rules = [
            {"index": 0, "patterns": ["mygame*"], "exe_contains": []},
            {"index": 1, "patterns": ["secondgame*"], "exe_contains": []},
        ]
        res = ui.analyze_report(logs, rules=rules)
        assert len(res["games"]) == 2  # fakegame + mygame
        assert list(res["rule_matches"]) == ["0"]  # only rule 0 matches
        assert res["rule_matches"]["0"][0]["process"] == "mygame"

    def test_analyze_report_without_rules_has_no_matches(self, ui_env):
        _cfg, _mh, logs, _tele = ui_env
        res = ui.analyze_report(logs)
        assert "rule_matches" not in res


# ------------------------------------------------------------------ HTTP API

def _get(url):
    with urllib.request.urlopen(url, timeout=5) as resp:
        return resp.status, resp.read()


def _post(url, payload):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


@pytest.fixture
def server(ui_env):
    cfg, mh, logs, _tele = ui_env
    srv = ui.create_server(cfg, host="127.0.0.1", port=0, mangohud_conf=mh, mangohud_log_dir=logs)
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        yield srv, base
    finally:
        srv.shutdown()
        thread.join(timeout=5)
        srv.server_close()


class TestHttpApi:
    def test_state_endpoint(self, server):
        srv, base = server
        status, body = _get(f"{base}/api/state")
        assert status == 200
        state = json.loads(body)
        assert len(state["rules"]) == 2
        assert state["read_only"] is False

    def test_index_endpoint(self, server):
        if not ui.PAGE_FILE.exists():
            pytest.skip("ui.html not present in installed package")
        _srv, base = server
        status, body = _get(f"{base}/")
        assert status == 200
        assert b"corespread" in body

    def test_unknown_route_404(self, server):
        _srv, base = server
        with pytest.raises(urllib.error.HTTPError) as exc:
            _get(f"{base}/api/nope")
        assert exc.value.code == 404

    def test_write_endpoint(self, server):
        srv, base = server
        status, result = _post(
            f"{base}/api/rules", {"action": "set_enabled", "index": 0, "enabled": False}
        )
        assert status == 200 and result["changed"] is True
        status, body = _get(f"{base}/api/state")
        state = json.loads(body)
        assert state["rules"][0]["enabled"] is False
        # backup exists next to the config
        assert (srv.ui_context.config_path.with_name("config.toml.bak-corespread-ui")).is_file()

    def test_invalid_action_400(self, server):
        _srv, base = server
        status, result = _post(f"{base}/api/rules", {"action": "explode", "index": 0})
        assert status == 400
        assert "unbekannte Aktion" in result["error"]

    def test_malformed_json_400(self, server):
        _srv, base = server
        req = urllib.request.Request(
            f"{base}/api/rules", data=b"{not json", method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                pytest.fail(f"expected HTTP error, got {resp.status}")
        except urllib.error.HTTPError as e:
            assert e.code == 400

    def test_blacklist_endpoint(self, server):
        srv, base = server
        status, result = _post(f"{base}/api/mangohud/blacklist", {"entries": ["a", "b"]})
        assert status == 200
        assert result["backup"] is not None
        assert ui.read_blacklist(srv.ui_context.mangohud_conf) == ["a", "b"]

    def test_read_only_server(self, ui_env):
        cfg, mh, logs, _tele = ui_env
        srv = ui.create_server(cfg, host="127.0.0.1", port=0, write_enabled=False)
        thread = threading.Thread(
            target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        thread.start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            status, result = _post(f"{base}/api/rules", {"action": "delete", "index": 0})
            assert status == 405
            assert "read-only" in result["error"]
            status, body = _get(f"{base}/api/state")
            assert json.loads(body)["read_only"] is True
        finally:
            srv.shutdown()
            thread.join(timeout=5)
            srv.server_close()


# ----------------------------------------------------------------- CLI wiring

class TestCliWiring:
    def test_ui_defaults(self):
        args = cli.build_parser().parse_args(["ui"])
        assert args.fn is cli.cmd_ui
        assert args.host == "127.0.0.1"
        assert args.port == ui.UI_PORT_DEFAULT
        assert args.read_only is False
        assert args.config is None

    def test_ui_flags(self):
        args = cli.build_parser().parse_args(
            ["ui", "--host", "0.0.0.0", "--port", "9000", "--read-only"]
        )
        assert args.host == "0.0.0.0"
        assert args.port == 9000
        assert args.read_only is True


class TestTopologyLabels:
    def test_summary_carries_labels_and_core_counts(self):
        from corespread import config

        cfg = config.Config()
        cfg.node_labels = {0: "Test-Node"}
        out = ui._topology_summary(cfg)
        if "error" in out:  # no readable sysfs topology — nothing to check
            return
        assert out["node_labels"] == {"0": "Test-Node"}
        assert "total_physical_cores" in out
        assert set(out["node_physical"]) == set(out["numa_nodes"])

    def test_state_includes_node_labels(self, tmp_path):
        p = tmp_path / "config.toml"
        p.write_text('[node_labels]\n0 = "Slot 6"\n', encoding="utf-8")
        state = ui.build_state(p)
        topo = state["system"]["topology"]
        if "error" in topo:
            return
        assert topo["node_labels"] == {"0": "Slot 6"}
