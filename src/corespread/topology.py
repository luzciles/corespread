"""CPU topology, NUMA layout and GPU-to-NUMA mapping from sysfs.

Every path is resolved against a configurable sysfs root so the module is
fully testable without special hardware or privileges (see tests/).

Facts used here (verified on Linux, kernel docs):
- /sys/devices/system/cpu/online          -> online CPU list ("0-31")
- /sys/devices/system/node/nodeN/cpulist  -> logical CPUs per NUMA node
- /sys/devices/system/cpu/cpuN/topology/thread_siblings_list
                                           -> SMT siblings of a logical CPU
- /sys/bus/pci/devices/<bdf>/numa_node    -> NUMA node a PCI device sits on
  (-1 when the firmware reports no affinity, common on single-socket boards)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

# PCI class codes: 0x030000 VGA compatible controller, 0x030200 3D controller
_GPU_CLASS_PREFIXES = ("0x0300", "0x0302")

# Known GPU PCI vendor IDs (for display only; anything reporting as VGA/3D
# controller is treated as a GPU regardless of vendor).
_KNOWN_VENDORS = {"0x1002": "AMD", "0x10de": "NVIDIA", "0x8086": "Intel"}


def parse_cpu_list(spec: str) -> list[int]:
    """Parse a Linux cpu-list spec like ``0-3,8,16-19`` into sorted ints."""
    cpus: list[int] = []
    for part in spec.strip().split(","):
        if not part:
            continue
        if "-" in part:
            lo, hi = part.split("-", 1)
            cpus.extend(range(int(lo), int(hi) + 1))
        else:
            cpus.append(int(part))
    return sorted(set(cpus))


def _read(path: Path) -> str:
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def _bdf_from_device_symlink(path: Path) -> str | None:
    """Resolve a sysfs ``device`` symlink to its PCI BDF (directory basename)."""
    try:
        if not path.exists():
            return None
        return path.resolve().name or None
    except OSError:
        return None


def detect_primary_gpu_bdf(root: Path = Path("/sys")) -> str | None:
    """Best-effort detection of the primary (display / boot-VGA) GPU's PCI BDF.

    Games render on the GPU that drives a display or the system console; a
    headless compute GPU (e.g. a dedicated LLM-inference card) should be
    ignored for NUMA placement. Signals, in order:

    1. ``fb0`` — the boot framebuffer console device.
    2. the first DRM card reporting a *connected* display output.

    Returns ``None`` when neither signal exists, so callers keep their old
    behaviour.
    """
    root = Path(root)
    bdf = _bdf_from_device_symlink(root / "class/graphics/fb0/device")
    if bdf:
        return bdf
    drm = root / "class/drm"
    if drm.is_dir():
        for conn in sorted(drm.glob("card[0-9]-*")):
            try:
                if (conn / "status").read_text(errors="ignore").strip() != "connected":
                    continue
            except OSError:
                continue
            card = drm / conn.name.split("-")[0]  # "card2-DP-3" -> "card2"
            bdf = _bdf_from_device_symlink(card / "device")
            if bdf:
                return bdf
    return None


@dataclass
class GpuInfo:
    """A VGA/3D controller found on the PCI bus."""

    bdf: str                      # PCI bus address, e.g. "0000:23:00.0"
    vendor: str                   # PCI vendor id as string, e.g. "0x1002"
    device: str                   # PCI device id as string, e.g. "0x7550"
    numa: int | None              # NUMA node, None if firmware reports -1/unknown

    @property
    def vendor_name(self) -> str:
        return _KNOWN_VENDORS.get(self.vendor, self.vendor)


@dataclass
class CpuTopology:
    """Snapshot of the machine's CPU/NUMA/GPU layout."""

    online: list[int] = field(default_factory=list)
    node_cpus: dict[int, list[int]] = field(default_factory=dict)
    # cpu -> SMT siblings (logical CPUs sharing one physical core), incl. itself
    siblings: dict[int, list[int]] = field(default_factory=dict)
    gpus: list[GpuInfo] = field(default_factory=list)
    # GPU that games actually render on (boot-VGA / connected display). Auto
    # NUMA pinning targets this card's node and ignores headless compute GPUs.
    primary_gpu: GpuInfo | None = None

    @property
    def num_numa_nodes(self) -> int:
        return len(self.node_cpus)

    def node_of_cpu(self, cpu: int) -> int | None:
        for node, cpus in self.node_cpus.items():
            if cpu in cpus:
                return node
        return None

    def gpu_nodes(self) -> set[int]:
        """NUMA nodes that host at least one GPU (unknown nodes excluded)."""
        return {g.numa for g in self.gpus if g.numa is not None}

    def physical_cores(self, cpus: list[int]) -> list[int]:
        """Reduce logical CPUs to one representative per physical core.

        Keeps the CPU that is the minimum of its SMT sibling list, so the
        result is deterministic regardless of input order.
        """
        kept: list[int] = []
        seen_reps: set[int] = set()
        for c in sorted(cpus):
            rep = min(self.siblings.get(c, [c]))
            if rep not in seen_reps:
                seen_reps.add(rep)
                kept.append(c)
        return kept


def load(sysfs: str | Path = "/sys") -> CpuTopology:
    """Read the topology below ``sysfs`` (override for tests)."""
    root = Path(sysfs)
    topo = CpuTopology()

    online_spec = _read(root / "devices/system/cpu/online")
    if online_spec:
        topo.online = parse_cpu_list(online_spec)

    node_dir = root / "devices/system/node"
    if node_dir.is_dir():
        for nd in sorted(node_dir.glob("node[0-9]*")):
            try:
                node_id = int(nd.name[len("node"):])
            except ValueError:
                continue
            spec = _read(nd / "cpulist")
            if spec:
                topo.node_cpus[node_id] = parse_cpu_list(spec)

    for cpu in topo.online:
        spec = _read(root / f"devices/system/cpu/cpu{cpu}/topology/thread_siblings_list")
        if spec:
            topo.siblings[cpu] = parse_cpu_list(spec)

    pci_dir = root / "bus/pci/devices"
    if pci_dir.is_dir():
        for dev in sorted(pci_dir.iterdir()):
            cls = _read(dev / "class")
            if not cls or not any(cls.startswith(p) for p in _GPU_CLASS_PREFIXES):
                continue
            numa_raw = _read(dev / "numa_node")
            numa: int | None
            try:
                numa = int(numa_raw)
                if numa < 0:
                    numa = None
            except ValueError:
                numa = None
            topo.gpus.append(
                GpuInfo(
                    bdf=dev.name,
                    vendor=_read(dev / "vendor"),
                    device=_read(dev / "device"),
                    numa=numa,
                )
            )

    # Identify the primary (display / boot) GPU so auto NUMA pinning targets
    # the card games render on and ignores headless compute GPUs.
    primary_bdf = detect_primary_gpu_bdf(root)
    if primary_bdf:
        for g in topo.gpus:
            if g.bdf == primary_bdf:
                topo.primary_gpu = g
                break

    return topo
