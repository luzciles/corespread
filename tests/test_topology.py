"""Tests for corespread.topology using a fake sysfs tree (no root/hw needed)."""

from __future__ import annotations

from corespread import topology


def _write(path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "\n")


def make_fake_sysfs(root):
    """4 logical CPUs / 2 physical cores / 2 NUMA nodes / 2 GPUs (1 unknown)."""
    _write(root / "devices/system/cpu/online", "0-1,16-17")
    _write(root / "devices/system/node/node0/cpulist", "0,16")
    _write(root / "devices/system/node/node1/cpulist", "1,17")
    # SMT siblings: (0,16) and (1,17)
    for cpu, sibs in [(0, "0,16"), (16, "0,16"), (1, "1,17"), (17, "1,17")]:
        _write(root / f"devices/system/cpu/cpu{cpu}/topology/thread_siblings_list", sibs)
    # GPU on node0 (AMD), GPU with unknown NUMA (-1), non-GPU device (ignored)
    _write(root / "bus/pci/devices/0000:23:00.0/class", "0x030000")
    _write(root / "bus/pci/devices/0000:23:00.0/vendor", "0x1002")
    _write(root / "bus/pci/devices/0000:23:00.0/device", "0x7550")
    _write(root / "bus/pci/devices/0000:23:00.0/numa_node", "0")
    _write(root / "bus/pci/devices/0000:43:00.0/class", "0x030200")
    _write(root / "bus/pci/devices/0000:43:00.0/vendor", "0x1002")
    _write(root / "bus/pci/devices/0000:43:00.0/device", "0x7550")
    _write(root / "bus/pci/devices/0000:43:00.0/numa_node", "-1")
    _write(root / "bus/pci/devices/0000:00:14.0/class", "0x0c0330")  # USB — not a GPU


class TestParseCpuList:
    def test_ranges_and_singles(self):
        assert topology.parse_cpu_list("0-3,8,16-19") == [0, 1, 2, 3, 8, 16, 17, 18, 19]

    def test_dedup_and_sort(self):
        assert topology.parse_cpu_list("3,1,3") == [1, 3]

    def test_empty(self):
        assert topology.parse_cpu_list("") == []


class TestLoad:
    def test_full_parse(self, tmp_path):
        make_fake_sysfs(tmp_path)
        topo = topology.load(tmp_path)
        assert topo.online == [0, 1, 16, 17]
        assert topo.node_cpus == {0: [0, 16], 1: [1, 17]}
        assert topo.siblings[0] == [0, 16]
        assert topo.num_numa_nodes == 2

    def test_gpus(self, tmp_path):
        make_fake_sysfs(tmp_path)
        topo = topology.load(tmp_path)
        assert len(topo.gpus) == 2  # USB device ignored
        by_bdf = {g.bdf: g for g in topo.gpus}
        assert by_bdf["0000:23:00.0"].numa == 0
        assert by_bdf["0000:23:00.0"].vendor_name == "AMD"
        assert by_bdf["0000:43:00.0"].numa is None  # -1 -> None
        assert topo.gpu_nodes() == {0}

    def test_node_of_cpu(self, tmp_path):
        make_fake_sysfs(tmp_path)
        topo = topology.load(tmp_path)
        assert topo.node_of_cpu(16) == 0
        assert topo.node_of_cpu(17) == 1
        assert topo.node_of_cpu(99) is None

    def test_physical_cores_dedups_smt(self, tmp_path):
        make_fake_sysfs(tmp_path)
        topo = topology.load(tmp_path)
        # node0 = [0,16]; rep of 0 is min(0,16)=0 (kept), rep of 16 is 0 (dup)
        assert topo.physical_cores([0, 16]) == [0]
        assert topo.physical_cores(topo.online) == [0, 1]

    def test_missing_sysfs_is_safe(self, tmp_path):
        topo = topology.load(tmp_path / "does-not-exist")
        assert topo.online == []
        assert topo.gpus == []
        assert topo.num_numa_nodes == 0
