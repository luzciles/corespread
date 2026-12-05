"""Tests for corespread.detector using a fake /proc tree."""

from __future__ import annotations

from corespread import detector


def _make_proc(root, pid, comm, exe_target=None):
    d = root / str(pid)
    d.mkdir(parents=True, exist_ok=True)
    (d / "comm").write_text(comm + "\n")
    if exe_target is not None:
        (d / "exe").symlink_to(exe_target)


def make_fake_proc(root):
    _make_proc(root, 123, "Fallout4", "/fake/steamapps/common/Fallout 4/Fallout4.exe")
    _make_proc(root, 456, "kworker/0:1")           # no exe (kernel thread)
    _make_proc(root, 789, "steamwebhelper", "/fake/steam/bin/steamwebhelper")


class TestIterProcesses:
    def test_yields_readable(self, tmp_path):
        make_fake_proc(tmp_path)
        procs = dict((pid, (comm, exe)) for pid, comm, exe in detector.iter_processes(tmp_path))
        assert procs[123][0] == "Fallout4"
        assert procs[123][1] == "/fake/steamapps/common/Fallout 4/Fallout4.exe"
        assert procs[456] == ("kworker/0:1", None)

    def test_missing_dir_is_safe(self, tmp_path):
        assert list(detector.iter_processes(tmp_path / "nope")) == []


class TestMatches:
    def test_glob_on_comm_case_insensitive(self):
        assert detector.matches("fallout4", None, ["Fallout4*"], [])
        assert not detector.matches("firefox", None, ["fallout4*"], [])

    def test_exe_substring_case_insensitive(self):
        assert detector.matches("x", "/home/u/.local/share/Steam/steamapps/common/GAME/game.exe",
                                [], ["STEAMAPPS/COMMON"])
        assert not detector.matches("x", "/usr/bin/other", [], ["steamapps"])

    def test_no_criteria_no_match(self):
        assert not detector.matches("game", "/bin/game", [], [])


class TestFind:
    def test_find_by_comm_glob(self, tmp_path):
        make_fake_proc(tmp_path)
        found = detector.find(["fallout4*"], proc=tmp_path)
        assert [g.pid for g in found] == [123]
        assert found[0].comm == "Fallout4"

    def test_find_by_exe_fragment(self, tmp_path):
        make_fake_proc(tmp_path)
        found = detector.find([], ["steam/bin"], proc=tmp_path)
        assert [g.pid for g in found] == [789]

    def test_find_multiple_rules(self, tmp_path):
        make_fake_proc(tmp_path)
        found = detector.find(["fallout4*", "steamweb*"], proc=tmp_path)
        assert sorted(g.pid for g in found) == [123, 789]

    def test_find_no_match(self, tmp_path):
        make_fake_proc(tmp_path)
        assert detector.find(["nothing*"], proc=tmp_path) == []
