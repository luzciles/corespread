"""Tests for corespread.topology using a fake sysfs tree (no root/hw needed)."""

from __future__ import annotations

from corespread import topology


def _write(path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "\n")


def _add_fb0(root, bdf: str):
    """Create a boot-VGA fb0 whose 'device' symlink resolves to <bdf>."""
    target = root / "bus/pci/devices" / bdf
    target.mkdir(parents=True, exist_ok=True)
    fb0 = root / "class/graphics/fb0"
    fb0.mkdir(parents=True, exist_ok=True)
    (fb0 / "device").symlink_to(target)


def _add_connected_drm(root, card: str, bdf: str):
    """Create a DRM <card> with one 'connected' output pointing at <bdf>."""
    target = root / "bus/pci/devices" / bdf
    target.mkdir(parents=True, exist_ok=True)
    drm = root / "class/drm"
    (drm / card).mkdir(parents=True, exist_ok=True)
    (drm / card / "device").symlink_to(target)
    conn = drm / f"{card}-DP-1"
    conn.mkdir(parents=True, exist_ok=True)
    (conn / "status").write_text("connected\n")


def make_fake_sysfs(root, fb0: bool = False, drm_connected: bool = False):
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
    if fb0:
        _add_fb0(root, "0000:23:00.0")
    if drm_connected:
        _add_connected_drm(root, "card2", "0000:23:00.0")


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

    def test_primary_gpu_from_fb0(self, tmp_path):
        make_fake_sysfs(tmp_path, fb0=True)
        topo = topology.load(tmp_path)
        assert topo.primary_gpu is not None
        assert topo.primary_gpu.bdf == "0000:23:00.0"
        assert topo.primary_gpu.numa == 0

    def test_primary_gpu_from_connected_display(self, tmp_path):
        make_fake_sysfs(tmp_path, drm_connected=True)
        topo = topology.load(tmp_path)
        assert topo.primary_gpu is not None
        assert topo.primary_gpu.bdf == "0000:23:00.0"

    def test_no_primary_signal_leaves_none(self, tmp_path):
        make_fake_sysfs(tmp_path)  # neither fb0 nor a connected display
        topo = topology.load(tmp_path)
        assert topo.primary_gpu is None


class TestDetectPrimaryGpu:
    def test_fb0_signal(self, tmp_path):
        _add_fb0(tmp_path, "0000:23:00.0")
        assert topology.detect_primary_gpu_bdf(tmp_path) == "0000:23:00.0"

    def test_drm_connected_fallback(self, tmp_path):
        _add_connected_drm(tmp_path, "card2", "0000:23:00.0")
        assert topology.detect_primary_gpu_bdf(tmp_path) == "0000:23:00.0"

    def test_fb0_takes_precedence_over_drm(self, tmp_path):
        _add_fb0(tmp_path, "0000:23:00.0")
        _add_connected_drm(tmp_path, "card1", "0000:43:00.0")
        assert topology.detect_primary_gpu_bdf(tmp_path) == "0000:23:00.0"

    def test_no_signal_returns_none(self, tmp_path):
        assert topology.detect_primary_gpu_bdf(tmp_path) is None
