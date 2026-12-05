"""Tests for Steam library discovery (VDF parsing, exe heuristic, rules)."""

from __future__ import annotations

import json

import pytest

from corespread import steam


def _make_pe(path, size=1000):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"MZ" + b"\x00" * (size - 2))


@pytest.fixture
def steam_tree(tmp_path):
    """Fake Steam dir: libraryfolders.vdf + one reachable library."""
    root = tmp_path / "Steam"
    (root / "steamapps").mkdir(parents=True)
    lib = tmp_path / "lib1"
    (lib / "steamapps" / "common").mkdir(parents=True)
    lines = ['"libraryfolders"', "{"]
    for i, p in enumerate([root, lib, "/nonexistent/library"]):
        lines += [f'\t"{i}"', "\t{", f'\t\t"path"\t\t"{p}"', "\t}"]
    lines.append("}")
    (root / "steamapps" / "libraryfolders.vdf").write_text("\n".join(lines) + "\n")
    return root, lib


def _write_manifest(steamapps, appid, name, installdir):
    (steamapps / f"appmanifest_{appid}.acf").write_text(
        '"AppState"\n{\n'
        f'\t"appid"\t\t"{appid}"\n'
        f'\t"name"\t\t"{name}"\n'
        f'\t"StateFlags"\t\t"4"\n'
        f'\t"installdir"\t\t"{installdir}"\n'
        '}\n'
    )


class TestVdfParsing:
    def test_parse_simple(self):
        data = steam.parse_vdf('"AppState"\n{\n\t"appid"\t\t"1783560"\n}\n')
        assert data["AppState"]["appid"] == "1783560"

    def test_parse_nested(self):
        text = '"libraryfolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"/x"\n\t}\n}\n'
        data = steam.parse_vdf(text)
        assert data["libraryfolders"]["0"]["path"] == "/x"

    def test_parse_escaped_quotes(self):
        data = steam.parse_vdf('"k"\t\t"va\\"lue"\n')
        assert data["k"] == 'va"lue'

    def test_app_state_unwrapped(self, tmp_path):
        acf = tmp_path / "appmanifest_1.acf"
        acf.write_text('"AppState"\n{\n\t"appid"\t\t"42"\n\t"name"\t\t"G"\n}\n')
        state = steam._app_state(acf)
        assert state["name"] == "G"


class TestLibraries:
    def test_iter_libraries_finds_reachable_and_missing(self, steam_tree):
        root, lib = steam_tree
        libs, missing = steam.iter_libraries(root)
        assert root / "steamapps" in libs
        assert lib / "steamapps" in libs
        assert len(missing) == 1
        assert missing[0][0] == "/nonexistent/library"

    def test_iter_libraries_no_vdf(self, tmp_path):
        libs, missing = steam.iter_libraries(tmp_path)
        assert libs == []
        assert len(missing) == 1

    def test_installed_apps_parses_manifests(self, steam_tree):
        _root, lib = steam_tree
        game_dir = lib / "steamapps" / "common" / "Voyage"
        game_dir.mkdir(parents=True)
        _write_manifest(lib / "steamapps", 1783560, "The Last Caretaker", "Voyage")
        apps = steam.installed_apps(lib / "steamapps")
        assert len(apps) == 1
        assert apps[0].appid == 1783560
        assert apps[0].install_path == game_dir

    def test_installed_apps_missing_dir_is_none(self, steam_tree):
        _root, lib = steam_tree
        _write_manifest(lib / "steamapps", 999, "Gone", "NotThere")
        apps = steam.installed_apps(lib / "steamapps")
        assert apps[0].install_path is None


class TestRuntimeFilter:
    @pytest.mark.parametrize(
        "name",
        [
            "Proton Experimental",
            "Proton 9.0 (Beta)",
            "Steam Linux Runtime 3.0 (sniper)",
            "Steamworks Common Redistributables",
            "Proton BattlEye Runtime",
        ],
    )
    def test_tools_are_filtered(self, name):
        assert steam.is_runtime_app(name)

    @pytest.mark.parametrize(
        "name",
        ["The Last Caretaker", "Starfield", "Subnautica", "Monster Hunter Wilds"],
    )
    def test_games_are_not_filtered(self, name):
        assert not steam.is_runtime_app(name)


class TestExeHeuristic:
    def test_shipping_beats_bigger_launcher(self, tmp_path):
        """UE convention: *-Win64-Shipping.exe outranks a bigger non-shipping exe."""
        d = tmp_path / "game"
        _make_pe(d / "GameLauncher.exe", size=5_000_000)
        _make_pe(d / "Binaries" / "Win64" / "Game-Win64-Shipping.exe", size=1_000)
        hit = steam.find_main_exe(d)
        assert hit is not None
        assert hit.path.name == "Game-Win64-Shipping.exe"
        assert hit.kind == "shipping"

    def test_dotnet_setup_not_picked(self, tmp_path):
        """Batman AC trap: Setup/dotnetfx35.exe is bigger than the game exe."""
        d = tmp_path / "game"
        _make_pe(d / "Setup" / "dotnetfx35.exe", size=242_000_000)
        _make_pe(d / "Binaries" / "Win32" / "BatmanAC.exe", size=21_000_000)
        _make_pe(d / "Binaries" / "Win32" / "BmLauncher.exe", size=9_000_000)
        hit = steam.find_main_exe(d)
        assert hit is not None
        assert hit.path.name == "BatmanAC.exe"

    def test_redist_and_crashhandler_excluded(self, tmp_path):
        d = tmp_path / "game"
        _make_pe(d / "redist" / "PhysX.exe", size=41_000_000)
        _make_pe(d / "UnityCrashHandler64.exe", size=5_000_000)
        _make_pe(d / "Subnautica.exe", size=1_000_000)
        hit = steam.find_main_exe(d)
        assert hit is not None
        assert hit.path.name == "Subnautica.exe"

    def test_non_pe_ignored(self, tmp_path):
        d = tmp_path / "game"
        d.mkdir()
        (d / "fake.exe").write_bytes(b"not a pe file at all, just text")
        _make_pe(d / "Real.exe", size=500)
        hit = steam.find_main_exe(d)
        assert hit is not None
        assert hit.path.name == "Real.exe"

    def test_no_exe_returns_none(self, tmp_path):
        d = tmp_path / "game"
        d.mkdir()
        (d / "Lossless.dll").write_bytes(b"\x00" * 10)
        assert steam.find_main_exe(d) is None

    def test_ac_markers_detected(self, tmp_path):
        d = tmp_path / "game"
        (d / "ShooterGame" / "Binaries" / "Win64" / "BattlEye").mkdir(parents=True)
        _make_pe(d / "ShooterGame" / "Binaries" / "Win64" / "BattlEye" / "BEService_x64.exe")
        markers = steam.anti_cheat_markers(d)
        assert "battleye" in markers
        assert "beservice" in markers

    def test_start_protected_game_marker(self, tmp_path):
        d = tmp_path / "game"
        _make_pe(d / "start_protected_game.exe", size=4_000_000)
        assert "start_protected_game" in steam.anti_cheat_markers(d)


class TestDiscover:
    def test_full_flow(self, steam_tree):
        root, lib = steam_tree
        sa = lib / "steamapps"
        _write_manifest(sa, 1783560, "The Last Caretaker", "Voyage")
        _write_manifest(sa, 1493710, "Proton Experimental", "Proton - Experimental")
        _write_manifest(sa, 2399830, "ARK: Survival Ascended", "ARK")
        voyage = sa / "common" / "Voyage"
        _make_pe(voyage / "Voyage.exe", size=200_000)
        _make_pe(voyage / "Voyage" / "Binaries" / "Win64" /
                 "VoyageSteam-Win64-Shipping.exe", size=200_000_000)
        ark = sa / "common" / "ARK"
        (ark / "BattlEye").mkdir(parents=True)
        _make_pe(ark / "ShooterGame.exe", size=245_000_000)

        result = steam.discover(root)
        by_appid = {g.app.appid: g for g in result["games"]}

        tlc = by_appid[1783560]
        assert tlc.status == "rule"
        assert tlc.exe_contains == ["voyagesteam-win64-shipping"]
        assert tlc.patterns == ["voyagesteam-win*"]  # comm truncated to 15 chars

        assert by_appid[1493710].status == "runtime"
        assert by_appid[2399830].status == "anti-cheat"

    def test_not_installed(self, steam_tree):
        root, lib = steam_tree
        _write_manifest(lib / "steamapps", 123, "Missing Game", "NoDir")
        result = steam.discover(root)
        assert result["games"][0].status == "not-installed"

    def test_no_exe_status(self, steam_tree):
        root, lib = steam_tree
        _write_manifest(lib / "steamapps", 993090, "Lossless Scaling", "Lossless Scaling")
        d = lib / "steamapps" / "common" / "Lossless Scaling"
        d.mkdir(parents=True)
        (d / "Lossless.dll").write_bytes(b"\x00")
        result = steam.discover(root)
        assert result["games"][0].status == "no-exe"

    def test_substring_clash_uses_path_fragment(self, steam_tree):
        """Subnautica vs SubnauticaZero: bare stems collide -> path fragments."""
        root, lib = steam_tree
        sa = lib / "steamapps"
        _write_manifest(sa, 264710, "Subnautica", "Subnautica")
        _write_manifest(sa, 848450, "Subnautica: Below Zero", "SubnauticaZero")
        _make_pe(sa / "common" / "Subnautica" / "Subnautica.exe", size=1_000)
        _make_pe(sa / "common" / "SubnauticaZero" / "SubnauticaZero.exe", size=1_000)
        result = steam.discover(root)
        frags = {g.app.appid: g.exe_contains[0] for g in result["games"]}
        assert frags[264710] == "subnautica/subnautica.exe"
        assert frags[848450] == "subnauticazero/subnauticazero.exe"

    def test_duplicate_stems_dropped(self, steam_tree):
        root, lib = steam_tree
        sa = lib / "steamapps"
        _write_manifest(sa, 1, "Game A", "A")
        _write_manifest(sa, 2, "Game B", "B")
        _make_pe(sa / "common" / "A" / "SameName.exe", size=1_000)
        _make_pe(sa / "common" / "B" / "SameName.exe", size=2_000)
        result = steam.discover(root)
        statuses = sorted(g.status for g in result["games"])
        assert statuses == ["duplicate", "rule"]


class TestRules:
    def test_mark_covered(self):
        from pathlib import Path

        from corespread import config

        rule = config.GameRule(exe_contains=["VoyageSteam-Win64-Shipping"])
        exe = steam.ExeHit(Path("/x/VoyageSteam-Win64-Shipping.exe"), 1, "shipping")
        g = steam.DiscoveredGame(
            app=steam.InstalledApp(1783560, "TLC", "Voyage", None, None),
            exe=exe, ac=[], status="rule",
            exe_contains=["voyagesteam-win64-shipping"], patterns=["voyagesteam-win*"],
        )
        steam.mark_covered([g], [rule])
        assert g.status == "covered"

    def test_render_rule_block(self):
        from pathlib import Path

        g = steam.DiscoveredGame(
            app=steam.InstalledApp(1783560, "The Last Caretaker", "Voyage",
                                   Path("/x"), Path("/x/steamapps")),
            exe=steam.ExeHit(Path("/x/VoyageSteam-Win64-Shipping.exe"), 1, "shipping"),
            ac=[],
            status="rule",
            exe_contains=["voyagesteam-win64-shipping"],
            patterns=["voyagesteam-win*"],
        )
        block = steam.render_rule_block(g, "2026-12-05")
        assert "[[games]]" in block
        assert 'exe_contains = ["voyagesteam-win64-shipping"]' in block
        assert 'patterns = ["voyagesteam-win*"]' in block
        assert "repair_affinity = true" in block
        assert "The Last Caretaker" in block

    def test_append_rules_roundtrip(self, tmp_path):
        from pathlib import Path

        from corespread import config

        cfg_path = tmp_path / "config.toml"
        cfg_path.write_text('[daemon]\ninterval = 5.0\n')
        g = steam.DiscoveredGame(
            app=steam.InstalledApp(1, "G", "G", Path("/x"), Path("/x/steamapps")),
            exe=steam.ExeHit(Path("/x/G.exe"), 1, "largest"),
            ac=[],
            status="rule",
            exe_contains=["g"],
            patterns=["g*"],
        )
        written, backup = steam.append_rules(cfg_path, [g])
        assert written == ["G"]
        assert backup is not None and backup.is_file()
        cfg = config.load(cfg_path)
        assert len(cfg.games) == 1
        assert cfg.games[0].exe_contains == ["g"]

    def test_append_rules_restores_backup_on_invalid(self, tmp_path, monkeypatch):
        from corespread import config

        cfg_path = tmp_path / "config.toml"
        cfg_path.write_text('[daemon]\ninterval = 5.0\n')
        g = steam.DiscoveredGame(
            app=steam.InstalledApp(1, "G", "G", None, None),
            exe=None, ac=[], status="rule", exe_contains=["g"], patterns=[],
        )

        def boom(_path):
            raise ValueError("simulated corruption")

        monkeypatch.setattr(config, "load", boom)
        with pytest.raises(ValueError):
            steam.append_rules(cfg_path, [g])
        assert cfg_path.read_text() == '[daemon]\ninterval = 5.0\n'

    def test_append_rules_noop_when_nothing_new(self, tmp_path):
        cfg_path = tmp_path / "config.toml"
        cfg_path.write_text("[daemon]\ninterval = 5.0\n")
        g = steam.DiscoveredGame(
            app=steam.InstalledApp(1, "G", "G", None, None),
            exe=None, ac=[], status="covered",
        )
        written, backup = steam.append_rules(cfg_path, [g])
        assert written == []
        assert backup is None


class TestCliScan:
    def test_scan_report_and_json(self, steam_tree, capsys, monkeypatch, tmp_path):
        from corespread import cli

        root, lib = steam_tree
        sa = lib / "steamapps"
        _write_manifest(sa, 1783560, "The Last Caretaker", "Voyage")
        _make_pe(sa / "common" / "Voyage" / "Voyage.exe", size=100)
        _make_pe(sa / "common" / "Voyage" / "Binaries" / "Win64" /
                 "VoyageSteam-Win64-Shipping.exe", size=999)

        cfg = tmp_path / "config.toml"
        cfg.write_text("[daemon]\ninterval = 5.0\n")

        rc = cli.main(["scan", "--steam-dir", str(root), "--config", str(cfg)])
        assert rc == 0
        out = capsys.readouterr().out
        assert "The Last Caretaker" in out
        assert "VoyageSteam-Win64-Shipping.exe" in out
        assert "Nothing written" in out
        assert "auto-discovered" not in cfg.read_text()

        rc = cli.main(["scan", "--steam-dir", str(root), "--config", str(cfg), "--json"])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["games"][0]["status"] == "rule"

    def test_scan_write_flag(self, steam_tree, capsys, tmp_path):
        from corespread import cli

        root, lib = steam_tree
        sa = lib / "steamapps"
        _write_manifest(sa, 1783560, "The Last Caretaker", "Voyage")
        _make_pe(sa / "common" / "Voyage" / "Voyage.exe", size=100)

        cfg = tmp_path / "config.toml"
        cfg.write_text("[daemon]\ninterval = 5.0\n")

        rc = cli.main(["scan", "--steam-dir", str(root), "--config", str(cfg), "--write"])
        assert rc == 0
        out = capsys.readouterr().out
        assert "Wrote 1 rule(s)" in out
        assert "Backup:" in out
        assert "[[games]]" in cfg.read_text()
        # second run: nothing new to write
        rc = cli.main(["scan", "--steam-dir", str(root), "--config", str(cfg), "--write"])
        assert rc == 0
        assert "Nothing to write" in capsys.readouterr().out

    def test_scan_missing_steam_dir(self, capsys, tmp_path):
        from corespread import cli

        rc = cli.main(["scan", "--steam-dir", str(tmp_path / "nope")])
        assert rc == 1
        assert "Steam directory not found" in capsys.readouterr().err
