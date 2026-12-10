# SPDX-License-Identifier: GPL-3.0-only
"""Disk, OS, firmware, power, and network probing for 02 Setup."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Any

MIB = 1024**2
GIB = 1024**3

MIN_DISK_BYTES = 16 * GIB
RECOMMENDED_DISK_BYTES = 24 * GIB
MIN_ESP_BYTES = 100 * MIB
MIN_SHARED_ESP_TOTAL_BYTES = 450 * MIB
MIN_SHARED_ESP_FREE_BYTES = 300 * MIB
XBOOTLDR_SIZE_MIB = 1024
MIN_FREE_REGION_BYTES = 16 * GIB

# Standard GPT partition type GUIDs (lowercase).
GPT_ESP_GUID = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"
GPT_XBOOTLDR_GUID = "bc13c2ff-59e6-4262-a352-b275fd6f7172"
GPT_BIOS_BOOT_GUID = "21686148-6449-6e6f-744e-656564454649"
GPT_SWAP_GUID = "0657fd6d-a4ab-43c4-84e5-0933c84b4f22"
GPT_MICROSOFT_RECOVERY_GUID = "de94bba4-06d1-4d40-a16a-bfd50179d6ac"
GPT_MICROSOFT_RESERVED_GUID = "e3c9e316-0b5c-4db8-817d-f92df00215ae"

SIGNED_REPO_RELEASE = Path("/usr/local/share/02os/signed-repo/release.json")
ARCHISO_BOOTMNT = Path("/run/archiso/bootmnt")
PROBE_MOUNT_ROOT = Path("/run/02os-setup/probe-mnt")

RESIZABLE_FS_TYPES = frozenset({"ntfs", "ext4", "ext3", "ext2", "btrfs"})
LINUX_OS_PROBE_FS_TYPES = frozenset({"ext4", "ext3", "btrfs", "xfs", "f2fs"})
EXCLUDED_DEV_PREFIXES = ("loop", "zram", "sr", "fd", "ram", "nbd")
EXCLUDED_LSBLK_TYPES = frozenset({"loop", "rom", "zram"})


@dataclass
class DetectedOS:
    """An existing operating system found on a disk or EFI System Partition."""

    name: str
    kind: str  # "windows" | "linux" | "efi" | "other"
    dev_path: str
    esp_path: str | None = None
    loader_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DetectedOS":
        return cls(
            name=str(data.get("name", "Unknown OS")),
            kind=str(data.get("kind", "other")),
            dev_path=str(data.get("dev_path", "")),
            esp_path=data.get("esp_path"),
            loader_path=data.get("loader_path"),
        )


@dataclass
class FreeSpaceRegion:
    """An unallocated contiguous region on a disk."""

    start_bytes: int
    size_bytes: int

    @property
    def start_mib(self) -> int:
        return self.start_bytes // MIB

    @property
    def size_mib(self) -> int:
        return self.size_bytes // MIB

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FreeSpaceRegion":
        return cls(
            start_bytes=int(data.get("start_bytes", 0)),
            size_bytes=int(data.get("size_bytes", 0)),
        )


@dataclass
class PartitionInfo:
    """Normalized metadata describing a single partition."""

    dev_path: str
    parent_disk: str
    partn: int
    start_bytes: int
    size_bytes: int
    sector_size: int = 512
    fs_type: str | None = None
    label: str | None = None
    part_label: str | None = None
    part_type: str | None = None
    uuid: str | None = None
    mountpoints: list[str] = field(default_factory=list)
    is_swap: bool = False
    is_esp: bool = False
    is_live: bool = False
    is_bitlocker: bool = False
    is_luks: bool = False
    is_readonly: bool = False
    flags: list[str] = field(default_factory=list)
    used_bytes: int | None = None
    free_bytes: int | None = None
    detected_os: str | None = None
    resizable: bool = False
    resize_block_reason: str | None = None

    @property
    def start_mib(self) -> int:
        return self.start_bytes // MIB

    @property
    def size_mib(self) -> int:
        return self.size_bytes // MIB

    @property
    def end_bytes(self) -> int:
        return self.start_bytes + self.size_bytes

    @property
    def is_mounted(self) -> bool:
        return bool([m for m in self.mountpoints if m])

    @property
    def esp_has_room_for_kernels(self) -> bool:
        """True if this ESP has enough total and free space to hold 02_OS kernels at /boot."""
        if not self.is_esp:
            return False
        if self.size_bytes < MIN_SHARED_ESP_TOTAL_BYTES:
            return False
        if self.free_bytes is not None:
            return self.free_bytes >= MIN_SHARED_ESP_FREE_BYTES
        if self.used_bytes is not None:
            return max(0, self.size_bytes - self.used_bytes) >= MIN_SHARED_ESP_FREE_BYTES
        return True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PartitionInfo":
        return cls(
            dev_path=str(data["dev_path"]),
            parent_disk=str(data["parent_disk"]),
            partn=int(data.get("partn", 0)),
            start_bytes=int(data.get("start_bytes", 0)),
            size_bytes=int(data.get("size_bytes", 0)),
            sector_size=int(data.get("sector_size", 512)),
            fs_type=data.get("fs_type"),
            label=data.get("label"),
            part_label=data.get("part_label"),
            part_type=data.get("part_type"),
            uuid=data.get("uuid"),
            mountpoints=list(data.get("mountpoints") or []),
            is_swap=bool(data.get("is_swap", False)),
            is_esp=bool(data.get("is_esp", False)),
            is_live=bool(data.get("is_live", False)),
            is_bitlocker=bool(data.get("is_bitlocker", False)),
            is_luks=bool(data.get("is_luks", False)),
            is_readonly=bool(data.get("is_readonly", False)),
            flags=list(data.get("flags") or []),
            used_bytes=data.get("used_bytes"),
            free_bytes=data.get("free_bytes"),
            detected_os=data.get("detected_os"),
            resizable=bool(data.get("resizable", False)),
            resize_block_reason=data.get("resize_block_reason"),
        )


@dataclass
class DiskInfo:
    """Normalized metadata describing an eligible or excluded physical disk."""

    dev_path: str
    model: str
    size_bytes: int
    sector_size: int = 512
    transport: str = ""
    serial: str = ""
    pttype: str | None = None  # "gpt" | "dos" | None
    removable: bool = False
    readonly: bool = False
    is_live: bool = False
    partitions: list[PartitionInfo] = field(default_factory=list)
    free_regions: list[FreeSpaceRegion] = field(default_factory=list)
    detected_oses: list[DetectedOS] = field(default_factory=list)
    excluded_reason: str | None = None

    @property
    def size_mib(self) -> int:
        return self.size_bytes // MIB

    @property
    def is_eligible(self) -> bool:
        return self.excluded_reason is None and not self.is_live and not self.readonly

    @property
    def esp_partitions(self) -> list[PartitionInfo]:
        return [p for p in self.partitions if p.is_esp]

    @property
    def largest_free_region(self) -> FreeSpaceRegion | None:
        if not self.free_regions:
            return None
        return max(self.free_regions, key=lambda r: r.size_bytes)

    @property
    def display_name(self) -> str:
        parts = [self.model.strip() or Path(self.dev_path).name]
        parts.append(format_bytes(self.size_bytes))
        if self.transport:
            parts.append(self.transport.upper())
        parts.append(self.dev_path)
        return " · ".join(parts)

    def to_dict(self) -> dict[str, Any]:
        return {
            "dev_path": self.dev_path,
            "model": self.model,
            "size_bytes": self.size_bytes,
            "sector_size": self.sector_size,
            "transport": self.transport,
            "serial": self.serial,
            "pttype": self.pttype,
            "removable": self.removable,
            "readonly": self.readonly,
            "is_live": self.is_live,
            "partitions": [p.to_dict() for p in self.partitions],
            "free_regions": [r.to_dict() for r in self.free_regions],
            "detected_oses": [o.to_dict() for o in self.detected_oses],
            "excluded_reason": self.excluded_reason,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DiskInfo":
        return cls(
            dev_path=str(data["dev_path"]),
            model=str(data.get("model", "")),
            size_bytes=int(data.get("size_bytes", 0)),
            sector_size=int(data.get("sector_size", 512)),
            transport=str(data.get("transport", "")),
            serial=str(data.get("serial", "")),
            pttype=data.get("pttype"),
            removable=bool(data.get("removable", False)),
            readonly=bool(data.get("readonly", False)),
            is_live=bool(data.get("is_live", False)),
            partitions=[PartitionInfo.from_dict(p) for p in data.get("partitions", [])],
            free_regions=[FreeSpaceRegion.from_dict(r) for r in data.get("free_regions", [])],
            detected_oses=[DetectedOS.from_dict(o) for o in data.get("detected_oses", [])],
            excluded_reason=data.get("excluded_reason"),
        )


@dataclass
class HostProbe:
    """Snapshot of the live host's storage, firmware, power, and connectivity."""

    firmware: str  # "uefi" | "bios"
    disks: list[DiskInfo] = field(default_factory=list)
    excluded_disks: list[DiskInfo] = field(default_factory=list)
    live_devices: list[str] = field(default_factory=list)
    on_ac: bool | None = None
    battery_percent: int | None = None
    network_state: str = "unknown"
    network_connectivity: str = "unknown"
    has_signed_repo: bool = False
    is_simulated: bool = False
    vmd_or_raid_detected: bool = False
    gpu_vendor: str = "unknown"  # "nvidia" | "amd" | "intel" | "vm" | "unknown"
    nvidia_detected: bool = False
    nvidia_turing_plus: bool = False
    gpu_summary: str = ""

    @property
    def is_online(self) -> bool:
        return self.network_connectivity in ("full", "limited") or self.network_state.startswith("connected")

    @property
    def has_bitlocker(self) -> bool:
        return any(p.is_bitlocker for d in self.disks for p in d.partitions)

    @property
    def all_detected_oses(self) -> list[DetectedOS]:
        out: list[DetectedOS] = []
        for disk in self.disks:
            out.extend(disk.detected_oses)
        return out

    def find_disk(self, dev_path: str) -> DiskInfo | None:
        for disk in self.disks:
            if disk.dev_path == dev_path:
                return disk
        return None

    def find_partition(self, dev_path: str) -> PartitionInfo | None:
        for disk in self.disks + self.excluded_disks:
            for part in disk.partitions:
                if part.dev_path == dev_path:
                    return part
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "firmware": self.firmware,
            "disks": [d.to_dict() for d in self.disks],
            "excluded_disks": [d.to_dict() for d in self.excluded_disks],
            "live_devices": list(self.live_devices),
            "on_ac": self.on_ac,
            "battery_percent": self.battery_percent,
            "network_state": self.network_state,
            "network_connectivity": self.network_connectivity,
            "has_signed_repo": self.has_signed_repo,
            "is_simulated": self.is_simulated,
            "vmd_or_raid_detected": self.vmd_or_raid_detected,
            "gpu_vendor": self.gpu_vendor,
            "nvidia_detected": self.nvidia_detected,
            "nvidia_turing_plus": self.nvidia_turing_plus,
            "gpu_summary": self.gpu_summary,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "HostProbe":
        return cls(
            firmware=str(data.get("firmware", "uefi")),
            disks=[DiskInfo.from_dict(d) for d in data.get("disks", [])],
            excluded_disks=[DiskInfo.from_dict(d) for d in data.get("excluded_disks", [])],
            live_devices=list(data.get("live_devices", [])),
            on_ac=data.get("on_ac"),
            battery_percent=data.get("battery_percent"),
            network_state=str(data.get("network_state", "unknown")),
            network_connectivity=str(data.get("network_connectivity", "unknown")),
            has_signed_repo=bool(data.get("has_signed_repo", False)),
            is_simulated=bool(data.get("is_simulated", False)),
            vmd_or_raid_detected=bool(data.get("vmd_or_raid_detected", False)),
            gpu_vendor=str(data.get("gpu_vendor", "unknown")),
            nvidia_detected=bool(data.get("nvidia_detected", False)),
            nvidia_turing_plus=bool(data.get("nvidia_turing_plus", False)),
            gpu_summary=str(data.get("gpu_summary", "")),
        )


def format_bytes(num_bytes: int | float) -> str:
    """Format a byte count using clean binary GiB/MiB/TiB units."""
    val = max(0.0, float(num_bytes))
    if val >= 1024**4:
        return f"{val / 1024**4:.2f} TiB"
    if val >= GIB:
        return f"{val / GIB:.1f} GiB"
    if val >= MIB:
        return f"{val / MIB:.0f} MiB"
    return f"{val / 1024:.0f} KiB"


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes")
    return False


def _as_int(value: Any, default: int = 0) -> int:
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _extract_partn(dev_path: str, raw_partn: Any = None) -> int:
    if raw_partn is not None and str(raw_partn).isdigit():
        return int(raw_partn)
    match = re.search(r"(?:p)?([0-9]+)$", Path(dev_path).name)
    return int(match.group(1)) if match else 0


def _normalize_mountpoints(entry: dict[str, Any]) -> list[str]:
    mounts: list[str] = []
    raw_list = entry.get("mountpoints")
    if isinstance(raw_list, list):
        for item in raw_list:
            if item and isinstance(item, str):
                mounts.append(item)
    raw_single = entry.get("mountpoint")
    if raw_single and isinstance(raw_single, str) and raw_single not in mounts:
        mounts.append(raw_single)
    return mounts


def _normalize_fs_type(raw_fs: str | None) -> str | None:
    if not raw_fs:
        return None
    val = str(raw_fs).strip()
    if not val:
        return None
    lower = val.lower()
    if lower in ("vfat", "fat32", "msdos"):
        return "fat32"
    if lower == "crypto_luks":
        return "crypto_luks"
    if lower == "bitlocker":
        return "BitLocker"
    if lower in ("swap", "linux-swap"):
        return "linux-swap"
    return lower


def _is_bitlocker_partition(
    raw_fstype: str | None,
    blkid_info: dict[str, str] | None,
) -> bool:
    if raw_fstype and raw_fstype.strip().lower() == "bitlocker":
        return True
    if blkid_info:
        btype = blkid_info.get("TYPE", "").strip().lower()
        if btype == "bitlocker":
            return True
    return False


def _compute_free_regions(
    disk_size_bytes: int,
    partitions: list[PartitionInfo],
    min_region_bytes: int = 64 * MIB,
) -> list[FreeSpaceRegion]:
    """Compute unallocated regions >= *min_region_bytes* between existing partitions."""
    if disk_size_bytes <= 2 * MIB:
        return []
    start_bound = 1 * MIB
    end_bound = disk_size_bytes - 1 * MIB  # Reserve trailing GPT backup header area.
    ordered = sorted(
        (p for p in partitions if p.size_bytes > 0),
        key=lambda p: p.start_bytes,
    )
    cursor = start_bound
    regions: list[FreeSpaceRegion] = []
    for part in ordered:
        if part.start_bytes > cursor:
            gap = part.start_bytes - cursor
            if gap >= min_region_bytes:
                regions.append(FreeSpaceRegion(start_bytes=cursor, size_bytes=gap))
        cursor = max(cursor, part.end_bytes)
    if end_bound > cursor:
        gap = end_bound - cursor
        if gap >= min_region_bytes:
            regions.append(FreeSpaceRegion(start_bytes=cursor, size_bytes=gap))
    return regions


def _evaluate_resizability(part: PartitionInfo) -> tuple[bool, str | None]:
    """Return (resizable, block_reason) for a partition based on static probe metadata."""
    if part.is_live:
        return False, "Live ISO media cannot be resized."
    if part.is_readonly:
        return False, "Partition is read-only."
    if part.is_bitlocker:
        return False, "BitLocker encryption detected. Disable BitLocker before resizing this partition."
    if part.is_luks or part.fs_type == "crypto_luks":
        return False, "Encrypted LUKS container cannot be shrunk automatically."
    if part.is_esp:
        return False, "EFI System Partition should be kept intact."
    if part.part_type and part.part_type.lower() in (
        GPT_BIOS_BOOT_GUID,
        GPT_MICROSOFT_RECOVERY_GUID,
        GPT_MICROSOFT_RESERVED_GUID,
    ):
        return False, "System/recovery partition should not be resized."
    if part.is_swap or part.fs_type == "linux-swap":
        return False, "Swap partitions cannot be resized for dual-boot."
    for mp in part.mountpoints:
        if mp in ("/", "/boot", "/efi") or mp.startswith("/run/archiso"):
            return False, f"Active live mount ({mp}) cannot be resized."
    if not part.fs_type:
        return False, "Unknown or unformatted filesystem."
    if part.fs_type.lower() not in RESIZABLE_FS_TYPES:
        return False, f"Filesystem '{part.fs_type}' does not support safe shrinking here."
    # Must be large enough to keep 10 GiB headroom + free at least 16 GiB for 02_OS.
    if part.size_bytes < 26 * GIB:
        return False, f"Partition is too small to split safely ({format_bytes(part.size_bytes)} < 26.0 GiB)."
    return True, None


def _collect_descendant_live_flags(
    node: dict[str, Any],
    live_set: set[str],
) -> bool:
    """True if *node* or any child/holder matches *live_set* or mounts /run/archiso*."""
    name = str(node.get("name", ""))
    pkname = str(node.get("pkname") or "")
    if name in live_set or (pkname and pkname in live_set and node.get("type") == "disk"):
        return True
    for mp in _normalize_mountpoints(node):
        if mp.startswith("/run/archiso") or mp == "/lib/live/mount/medium":
            return True
    for child in node.get("children") or []:
        if _collect_descendant_live_flags(child, live_set):
            return True
    return False


def _flatten_partitions(node: dict[str, Any]) -> list[dict[str, Any]]:
    """Collect partition entries under a disk node (ignoring nested dm-crypt holders as partitions)."""
    parts: list[dict[str, Any]] = []
    for child in node.get("children") or []:
        ctype = str(child.get("type", "")).lower()
        if ctype == "part":
            parts.append(child)
        elif ctype in ("md", "mpath"):
            parts.extend(_flatten_partitions(child))
    return parts


def parse_lsblk_json(
    data: dict[str, Any],
    live_devices: set[str] | list[str] | None = None,
    efi_entries: dict[str, list[DetectedOS]] | None = None,
    blkid_map: dict[str, dict[str, str]] | None = None,
    active_swaps: set[str] | None = None,
    os_by_partition: dict[str, DetectedOS] | None = None,
    esp_free_bytes: dict[str, int] | None = None,
    min_disk_bytes: int = MIN_DISK_BYTES,
) -> tuple[list[DiskInfo], list[DiskInfo]]:
    """Pure parser converting `lsblk --json --bytes --paths` output into (eligible, excluded) disks.

    Parameters
    ----------
    data:
        Parsed JSON dict containing `"blockdevices"`.
    live_devices:
        Device paths belonging to the booted live ISO (partitions and parent disks).
    efi_entries:
        Optional map `esp_dev_path -> list[DetectedOS]` discovered from EFI loaders.
    blkid_map:
        Optional map `dev_path -> {KEY: VALUE}` from `blkid -o export`.
    active_swaps:
        Optional set of active swap device paths from `/proc/swaps`.
    os_by_partition:
        Optional map `part_dev_path -> DetectedOS` discovered from `/etc/os-release` probes.
    min_disk_bytes:
        Minimum eligible disk size in bytes.
    """
    live_set = {str(p) for p in (live_devices or ()) if p}
    efi_map = efi_entries or {}
    blkid = blkid_map or {}
    swaps = active_swaps or set()
    os_parts = os_by_partition or {}
    esp_free = esp_free_bytes or {}

    # Walk pkname references across the JSON tree so passing only a partition like /dev/sdb1
    # in live_devices automatically marks parent /dev/sdb as live too!
    pk_lookup: dict[str, str] = {}

    def _index_parents(nodes: list[dict[str, Any]], parent_name: str = "") -> None:
        for item in nodes:
            name = str(item.get("name", ""))
            pk = str(item.get("pkname") or "") or parent_name
            if pk and not pk.startswith("/dev/"):
                pk = f"/dev/{pk}"
            if name and pk:
                pk_lookup[name] = pk
            _index_parents(item.get("children") or [], name or parent_name)

    devices_raw = data.get("blockdevices") or []
    _index_parents(devices_raw)

    expanded_live = set(live_set)
    for dev in list(live_set):
        cur = dev
        seen: set[str] = set()
        while cur in pk_lookup and cur not in seen:
            seen.add(cur)
            cur = pk_lookup[cur]
            expanded_live.add(cur)

    eligible: list[DiskInfo] = []
    excluded: list[DiskInfo] = []

    for item in devices_raw:
        dev_path = str(item.get("name", ""))
        if not dev_path:
            continue
        base_name = Path(dev_path).name
        dtype = str(item.get("type", "")).lower()

        if dtype in EXCLUDED_LSBLK_TYPES or base_name.startswith(EXCLUDED_DEV_PREFIXES):
            continue
        if dtype != "disk":
            continue

        size_bytes = _as_int(item.get("size"), 0)
        sector_size = _as_int(item.get("log-sec") or item.get("phy-sec"), 512) or 512
        model = str(item.get("model") or "").strip()
        transport = str(item.get("tran") or "").strip().lower()
        serial = str(item.get("serial") or "").strip()
        pttype = item.get("pttype")
        pttype_str = str(pttype).strip().lower() if pttype else None
        removable = _as_bool(item.get("rm"))
        readonly = _as_bool(item.get("ro"))
        is_live = _collect_descendant_live_flags(item, expanded_live)

        partitions: list[PartitionInfo] = []
        disk_oses: list[DetectedOS] = []
        seen_os_keys: set[tuple[str, str]] = set()

        for p_raw in _flatten_partitions(item):
            p_path = str(p_raw.get("name", ""))
            if not p_path:
                continue
            p_blkid = blkid.get(p_path, {})
            raw_fs = p_raw.get("fstype") or p_blkid.get("TYPE")
            norm_fs = _normalize_fs_type(raw_fs)
            part_type = (
                str(p_raw.get("parttype") or p_blkid.get("PART_ENTRY_TYPE") or "")
                .strip()
                .lower()
                or None
            )
            part_flags_raw = str(p_raw.get("partflags") or "")
            flags: list[str] = []
            for tok in re.split(r"[\s,]+", part_flags_raw.lower()):
                if tok in ("boot", "esp", "bios_grub", "legacy_boot", "msftdata", "swap", "lvm", "raid"):
                    flags.append(tok)

            p_mounts = _normalize_mountpoints(p_raw)
            is_swap = (p_path in swaps) or ("[SWAP]" in p_mounts) or (norm_fs == "linux-swap")
            clean_mounts = [m for m in p_mounts if m != "[SWAP]"]

            is_esp = (
                part_type == GPT_ESP_GUID
                or (norm_fs == "fat32" and ("esp" in flags or "boot" in flags))
                or (
                    norm_fs == "fat32"
                    and str(p_raw.get("partlabel") or "").strip().lower()
                    in ("efi system partition", "efi", "esp")
                )
            )
            if is_esp:
                for flag in ("boot", "esp"):
                    if flag not in flags:
                        flags.append(flag)

            is_bitlocker = _is_bitlocker_partition(raw_fs, p_blkid)
            if is_bitlocker:
                norm_fs = "BitLocker"
            is_luks = norm_fs == "crypto_luks"

            # Linux kernel sysfs `start` (reported by lsblk START) is always in 512-byte sectors.
            start_raw = p_raw.get("start")
            if start_raw is not None:
                start_bytes = _as_int(start_raw, 0) * 512
            elif p_raw.get("offset") is not None:
                start_bytes = _as_int(p_raw.get("offset"), 0)
            else:
                sysfs_start = Path("/sys/class/block") / Path(p_path).name / "start"
                try:
                    start_bytes = int(sysfs_start.read_text(encoding="utf-8").strip()) * 512
                except (OSError, ValueError):
                    start_bytes = 0

            p_size = _as_int(p_raw.get("size"), 0)
            p_used_raw = p_raw.get("fsused")
            p_used = _as_int(p_used_raw) if p_used_raw not in (None, "") else None
            p_avail_raw = p_raw.get("fsavail")
            p_free: int | None = esp_free.get(p_path)
            if p_free is None and p_avail_raw not in (None, ""):
                p_free = _as_int(p_avail_raw)

            p_live = is_live or (p_path in expanded_live) or any(
                m.startswith("/run/archiso") for m in clean_mounts
            )

            p_os_label: str | None = None
            if p_path in os_parts:
                det = os_parts[p_path]
                p_os_label = det.name
                key = (det.name, det.dev_path)
                if key not in seen_os_keys:
                    seen_os_keys.add(key)
                    disk_oses.append(det)

            if p_path in efi_map:
                for det in efi_map[p_path]:
                    key = (det.name, det.loader_path or det.dev_path)
                    if key not in seen_os_keys:
                        seen_os_keys.add(key)
                        disk_oses.append(det)

            pinfo = PartitionInfo(
                dev_path=p_path,
                parent_disk=dev_path,
                partn=_extract_partn(p_path, p_raw.get("partn")),
                start_bytes=start_bytes,
                size_bytes=p_size,
                sector_size=sector_size,
                fs_type=norm_fs,
                label=(p_raw.get("label") or p_blkid.get("LABEL") or None),
                part_label=(p_raw.get("partlabel") or None),
                part_type=part_type,
                uuid=(p_raw.get("uuid") or p_blkid.get("UUID") or None),
                mountpoints=clean_mounts,
                is_swap=is_swap,
                is_esp=is_esp,
                is_live=p_live,
                is_bitlocker=is_bitlocker,
                is_luks=is_luks,
                is_readonly=readonly or _as_bool(p_raw.get("ro")),
                flags=flags,
                used_bytes=p_used,
                free_bytes=p_free,
                detected_os=p_os_label,
            )
            pinfo.resizable, pinfo.resize_block_reason = _evaluate_resizability(pinfo)
            partitions.append(pinfo)

        # Propagate "Windows Boot Manager" hint to primary large NTFS partition if present.
        has_win_loader = any(o.kind == "windows" for o in disk_oses)
        if has_win_loader:
            ntfs_candidates = [
                p for p in partitions
                if (p.fs_type in ("ntfs", "BitLocker"))
                and not p.detected_os
                and (p.part_type or "").lower() != GPT_MICROSOFT_RECOVERY_GUID
            ]
            if ntfs_candidates:
                largest_ntfs = max(ntfs_candidates, key=lambda p: p.size_bytes)
                if largest_ntfs.size_bytes >= 10 * GIB:
                    largest_ntfs.detected_os = "Windows"

        partitions.sort(key=lambda p: (p.start_bytes, p.partn))
        free_regions = _compute_free_regions(size_bytes, partitions)

        excluded_reason: str | None = None
        if is_live:
            excluded_reason = "Booted live ISO medium"
        elif readonly:
            excluded_reason = "Read-only block device"
        elif size_bytes < min_disk_bytes:
            excluded_reason = (
                f"Smaller than minimum {format_bytes(min_disk_bytes)} "
                f"({format_bytes(size_bytes)})"
            )

        disk = DiskInfo(
            dev_path=dev_path,
            model=model or base_name,
            size_bytes=size_bytes,
            sector_size=sector_size,
            transport=transport,
            serial=serial,
            pttype=pttype_str,
            removable=removable,
            readonly=readonly,
            is_live=is_live,
            partitions=partitions,
            free_regions=free_regions,
            detected_oses=disk_oses,
            excluded_reason=excluded_reason,
        )
        if excluded_reason is None:
            eligible.append(disk)
        else:
            excluded.append(disk)

    return eligible, excluded


def detect_firmware_mode(sys_efi_path: Path = Path("/sys/firmware/efi")) -> str:
    """Return 'uefi' when booted under UEFI firmware, else 'bios'."""
    return "uefi" if sys_efi_path.is_dir() else "bios"


def read_active_swaps(proc_swaps: Path = Path("/proc/swaps")) -> set[str]:
    """Return active block device swap paths from /proc/swaps."""
    swaps: set[str] = set()
    try:
        lines = proc_swaps.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return swaps
    for line in lines[1:]:
        parts = line.split()
        if parts and parts[0].startswith("/dev/"):
            swaps.add(parts[0])
    return swaps


def parse_blkid_export(text: str) -> dict[str, dict[str, str]]:
    """Parse `blkid -o export` output into `{dev_path: {KEY: VALUE}}`."""
    result: dict[str, dict[str, str]] = {}
    current: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            dev = current.get("DEVNAME")
            if dev:
                result[dev] = dict(current)
            current = {}
            continue
        if "=" in line:
            key, value = line.split("=", 1)
            current[key.strip()] = value.strip()
    dev = current.get("DEVNAME")
    if dev:
        result[dev] = dict(current)
    return result


def detect_live_devices(bootmnt: Path = ARCHISO_BOOTMNT) -> set[str]:
    """Identify the booted live ISO partition and walk all parent PKNAME block devices."""
    devices: set[str] = set()
    if not bootmnt.exists():
        return devices

    sources: list[str] = []
    if shutil.which("findmnt"):
        for target in (str(bootmnt), "/run/archiso/airootfs", "/run/archiso/cowspace"):
            proc = subprocess.run(
                ["findmnt", "-no", "SOURCE", target],
                text=True,
                capture_output=True,
                check=False,
                timeout=5,
            )
            if proc.returncode == 0:
                src = proc.stdout.strip().split("[", 1)[0]
                if src.startswith("/dev/"):
                    sources.append(src)

    for src in sources:
        real = os.path.realpath(src)
        devices.add(src)
        devices.add(real)
        cur = real
        seen: set[str] = set()
        while cur and cur not in seen and shutil.which("lsblk"):
            seen.add(cur)
            proc = subprocess.run(
                ["lsblk", "-no", "PKNAME", "-p", cur],
                text=True,
                capture_output=True,
                check=False,
                timeout=5,
            )
            parent = proc.stdout.strip().splitlines()[0].strip() if proc.stdout.strip() else ""
            if parent and parent.startswith("/dev/"):
                devices.add(parent)
                devices.add(os.path.realpath(parent))
                cur = os.path.realpath(parent)
            else:
                break
    return devices


def probe_power_status(
    supply_dir: Path = Path("/sys/class/power_supply"),
) -> tuple[bool | None, int | None]:
    """Read (on_ac, battery_percent) from Linux sysfs power_supply entries."""
    if not supply_dir.is_dir():
        return None, None
    on_ac: bool | None = None
    battery_levels: list[int] = []
    try:
        entries = sorted(supply_dir.iterdir())
    except OSError:
        return None, None
    for entry in entries:
        try:
            kind = (entry / "type").read_text(encoding="utf-8").strip().lower()
        except OSError:
            continue
        if kind in ("mains", "usb", "usb_pd", "usb_c"):
            try:
                online = (entry / "online").read_text(encoding="utf-8").strip()
                if online == "1":
                    on_ac = True
                elif on_ac is None and online == "0":
                    on_ac = False
            except OSError:
                pass
        elif kind == "battery":
            try:
                cap = int((entry / "capacity").read_text(encoding="utf-8").strip())
                battery_levels.append(max(0, min(100, cap)))
            except (OSError, ValueError):
                pass
            if on_ac is None:
                try:
                    status = (entry / "status").read_text(encoding="utf-8").strip().lower()
                    if status in ("charging", "full", "not charging"):
                        on_ac = True
                    elif status == "discharging":
                        on_ac = False
                except OSError:
                    pass
    avg_bat = round(sum(battery_levels) / len(battery_levels)) if battery_levels else None
    return on_ac, avg_bat


def probe_network_status() -> tuple[str, str]:
    """Query NetworkManager (state, connectivity) via `nmcli`."""
    if not shutil.which("nmcli"):
        return "unknown", "unknown"
    try:
        proc = subprocess.run(
            ["nmcli", "-t", "-f", "STATE,CONNECTIVITY", "general"],
            text=True,
            capture_output=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown", "unknown"
    if proc.returncode != 0 or not proc.stdout.strip():
        return "unknown", "unknown"
    line = proc.stdout.strip().splitlines()[0]
    parts = line.split(":", 1)
    state = parts[0].strip().lower() if parts else "unknown"
    conn = parts[1].strip().lower() if len(parts) > 1 else "unknown"
    return state, conn


def inspect_esp_directory(esp_root: Path, esp_dev_path: str) -> list[DetectedOS]:
    """Inspect a mounted EFI System Partition root for known OS bootloaders."""
    found: list[DetectedOS] = []
    efi_dir = None
    for candidate in ("EFI", "efi"):
        path = esp_root / candidate
        if path.is_dir():
            efi_dir = path
            break
    if efi_dir is None:
        return found

    # Case-insensitive lookup for Windows Boot Manager.
    for child in sorted(efi_dir.iterdir(), key=lambda p: p.name.lower()):
        if not child.is_dir():
            continue
        vendor = child.name
        vendor_lower = vendor.lower()
        if vendor_lower == "boot":
            continue
        if vendor_lower == "microsoft":
            for sub in child.rglob("*"):
                if sub.is_file() and sub.name.lower() == "bootmgfw.efi":
                    rel = "/" + sub.relative_to(esp_root).as_posix()
                    found.append(
                        DetectedOS(
                            name="Windows Boot Manager",
                            kind="windows",
                            dev_path=esp_dev_path,
                            esp_path=esp_dev_path,
                            loader_path=rel,
                        )
                    )
                    break
            continue

        # Look for Linux/third-party EFI loaders (grub*.efi, shim*.efi, systemd-boot*.efi).
        loader = None
        for file_path in sorted(child.iterdir(), key=lambda p: p.name.lower()):
            if not file_path.is_file():
                continue
            fname = file_path.name.lower()
            if fname.startswith(("shim", "grub", "vmlinuz", "systemd-boot", "refind", "limine")) and fname.endswith(".efi"):
                loader = "/" + file_path.relative_to(esp_root).as_posix()
                break
        if loader is not None:
            if vendor_lower == "systemd":
                label = "Linux (systemd-boot)"
            else:
                label = f"{vendor.capitalize()} Linux"
            found.append(
                DetectedOS(
                    name=label,
                    kind="linux",
                    dev_path=esp_dev_path,
                    esp_path=esp_dev_path,
                    loader_path=loader,
                )
            )
    return found


def parse_os_release_text(text: str) -> str | None:
    """Extract PRETTY_NAME or NAME from `/etc/os-release` text."""
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        val = val.strip().strip('"').strip("'")
        values[key.strip()] = val
    return values.get("PRETTY_NAME") or values.get("NAME") or None


def _probe_mounted_or_temp_ro(
    dev_path: str,
    existing_mounts: list[str],
    fs_type: str | None,
    callback,
    mount_root: Path = PROBE_MOUNT_ROOT,
) -> Any:
    """Run *callback(Path)* on an existing mount or a temporary read-only mount (root only)."""
    for mp in existing_mounts:
        p = Path(mp)
        if p.is_dir():
            return callback(p)
    if os.geteuid() != 0:
        return None
    mount_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp_dir = Path(tempfile.mkdtemp(prefix="probe-", dir=str(mount_root)))
    mounted = False
    try:
        opts = "ro,nosuid,nodev,noexec"
        if fs_type in ("ext4", "ext3", "xfs", "btrfs"):
            opts += ",noload" if fs_type in ("ext4", "ext3") else ""
        cmd = ["mount", "-o", opts]
        if fs_type == "fat32":
            cmd += ["-t", "vfat"]
        elif fs_type:
            cmd += ["-t", fs_type]
        cmd += [dev_path, str(tmp_dir)]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=8)
        if res.returncode != 0 and "noload" in opts:
            # Retry read-only without noload if journal is clean/unsupported.
            cmd = ["mount", "-o", "ro,nosuid,nodev,noexec", dev_path, str(tmp_dir)]
            res = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=8)
        if res.returncode != 0:
            return None
        mounted = True
        return callback(tmp_dir)
    finally:
        if mounted:
            subprocess.run(["umount", str(tmp_dir)], capture_output=True, check=False, timeout=10)
        try:
            tmp_dir.rmdir()
        except OSError:
            pass


def parse_lspci_hardware(text: str) -> dict[str, Any]:
    """Parse `lspci -nn` output for Intel VMD/RAID storage controllers and GPU vendors.

    Detects:
      - Intel VMD / RAID storage controllers (PCI class 0104 or Intel VMD/RST IDs).
      - PCI display controllers (classes 0300, 0302, 0380) and distinguishes
        NVIDIA Turing+ (open kernel module capable, device ID >= 0x1e00) from
        legacy pre-Turing NVIDIA, AMD, Intel, and virtual GPUs.
    """
    vmd_or_raid = False
    gpus: list[tuple[str, str, bool]] = []  # (vendor, summary, nvidia_turing_plus)
    intel_vmd_ids = frozenset({"9a0b", "467f", "a77f", "7d0b", "282a", "2822"})

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        lower = line.lower()

        # PCI class code appears in brackets before the colon, e.g. `VGA compatible controller [0300]:`
        cls_match = re.search(r"\[([0-9a-f]{4})\]:", lower)
        pci_class = cls_match.group(1) if cls_match else ""
        # Vendor:Device ID appears in brackets at the end of the description, e.g. `[10de:2684]`
        id_match = re.search(r"\[([0-9a-f]{4}):([0-9a-f]{4})\]", lower)
        vendor_id = id_match.group(1) if id_match else ""
        device_id = id_match.group(2) if id_match else ""

        if pci_class == "0104" or (
            vendor_id == "8086"
            and (
                device_id in intel_vmd_ids
                or "volume management device" in lower
                or "rapid storage" in lower
                or ("raid" in lower and ("storage" in lower or "sata" in lower or "nvme" in lower))
            )
        ):
            vmd_or_raid = True

        if pci_class in ("0300", "0302", "0380"):
            desc = line.split(":", 2)[-1].strip() if ":" in line else line
            # Strip trailing `(rev xx)` and `[vvvv:dddd]` for clean human summary.
            clean_desc = re.sub(r"\s*\(rev [^)]+\)\s*$", "", desc)
            clean_desc = re.sub(r"\s*\[[0-9a-fA-F]{4}:[0-9a-fA-F]{4}\]\s*", " ", clean_desc).strip()
            if vendor_id == "10de" or (not vendor_id and "nvidia" in lower):
                turing_plus = False
                if device_id:
                    try:
                        turing_plus = int(device_id, 16) >= 0x1E00
                    except ValueError:
                        turing_plus = False
                if not turing_plus and re.search(
                    r"\b(?:rtx|gtx\s*16|tu1\d\d|ga1\d\d|ad1\d\d|gb[12]\d\d|l40|l4|h100|h200|a100|a40|a10|t4|t1000|t600|t400)\b",
                    lower,
                ):
                    turing_plus = True
                gpus.append(("nvidia", clean_desc or "NVIDIA GPU", turing_plus))
            elif vendor_id == "1002" or (not vendor_id and re.search(r"\b(?:amd|ati|radeon)\b", lower)):
                gpus.append(("amd", clean_desc or "AMD GPU", False))
            elif vendor_id == "8086" or (not vendor_id and re.search(r"\bintel\b", lower)):
                gpus.append(("intel", clean_desc or "Intel Graphics", False))
            elif vendor_id in ("1af4", "1234", "15ad", "80ee") or any(
                k in lower for k in ("virtio", "qxl", "bochs", "vmware", "virtualbox")
            ):
                gpus.append(("vm", clean_desc or "Virtual Display", False))
            else:
                gpus.append(("unknown", clean_desc or "Display Controller", False))

    nvidia_gpus = [g for g in gpus if g[0] == "nvidia"]
    nvidia_detected = bool(nvidia_gpus)
    nvidia_turing_plus = any(g[2] for g in nvidia_gpus)
    if nvidia_detected:
        gpu_vendor = "nvidia"
    elif gpus:
        gpu_vendor = gpus[0][0]
    else:
        gpu_vendor = "unknown"
    gpu_summary = " + ".join(g[1] for g in gpus)

    return {
        "vmd_or_raid_detected": vmd_or_raid,
        "gpu_vendor": gpu_vendor,
        "nvidia_detected": nvidia_detected,
        "nvidia_turing_plus": nvidia_turing_plus,
        "gpu_summary": gpu_summary,
    }


def probe_pci_hardware() -> dict[str, Any]:
    """Query `lspci -nn` to detect Intel VMD/RAID storage controllers and GPUs."""
    default = {
        "vmd_or_raid_detected": False,
        "gpu_vendor": "unknown",
        "nvidia_detected": False,
        "nvidia_turing_plus": False,
        "gpu_summary": "",
    }
    if not shutil.which("lspci"):
        return default
    try:
        proc = subprocess.run(
            ["lspci", "-nn"],
            text=True,
            capture_output=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return default
    if proc.returncode != 0 or not proc.stdout.strip():
        return default
    return parse_lspci_hardware(proc.stdout)


def probe_host(
    inspect_filesystems: bool = True,
    min_disk_bytes: int = MIN_DISK_BYTES,
) -> HostProbe:
    """Perform a full non-destructive probe of the running system."""
    firmware = detect_firmware_mode()
    live_devs = detect_live_devices()
    swaps = read_active_swaps()
    on_ac, battery_percent = probe_power_status()
    net_state, net_conn = probe_network_status()
    has_signed = SIGNED_REPO_RELEASE.is_file()
    pci_hw = probe_pci_hardware()

    columns = (
        "NAME,PKNAME,TYPE,SIZE,MODEL,TRAN,SERIAL,PTTYPE,RM,RO,"
        "FSTYPE,LABEL,PARTLABEL,PARTTYPE,PARTFLAGS,PARTN,START,FSUSED,FSAVAIL,UUID,MOUNTPOINTS,LOG-SEC"
    )
    lsblk_data: dict[str, Any] = {"blockdevices": []}
    if shutil.which("lsblk"):
        proc = subprocess.run(
            ["lsblk", "--json", "--bytes", "--paths", "--output", columns],
            text=True,
            capture_output=True,
            check=False,
            timeout=15,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            lsblk_data = json.loads(proc.stdout)

    blkid_map: dict[str, dict[str, str]] = {}
    if shutil.which("blkid") and os.geteuid() == 0:
        bproc = subprocess.run(
            ["blkid", "-o", "export"],
            text=True,
            capture_output=True,
            check=False,
            timeout=15,
        )
        if bproc.returncode == 0 and bproc.stdout.strip():
            blkid_map = parse_blkid_export(bproc.stdout)

    # First pass to identify ESPs and Linux candidate partitions.
    eligible, _ = parse_lsblk_json(
        lsblk_data,
        live_devices=live_devs,
        blkid_map=blkid_map,
        active_swaps=swaps,
        min_disk_bytes=min_disk_bytes,
    )

    efi_entries: dict[str, list[DetectedOS]] = {}
    esp_free_bytes: dict[str, int] = {}
    os_by_partition: dict[str, DetectedOS] = {}
    if inspect_filesystems:
        for disk in eligible:
            for part in disk.partitions:
                if part.is_live or part.is_bitlocker or part.is_luks:
                    continue
                if part.is_esp:
                    def _inspect_esp_and_space(root: Path, dp: str = part.dev_path) -> tuple[list[DetectedOS], int | None]:
                        entries = inspect_esp_directory(root, dp)
                        free_b: int | None = None
                        try:
                            st = os.statvfs(root)
                            free_b = int(st.f_bavail) * int(st.f_frsize)
                        except OSError:
                            free_b = None
                        return entries, free_b

                    esp_res = _probe_mounted_or_temp_ro(
                        part.dev_path,
                        part.mountpoints,
                        "fat32",
                        _inspect_esp_and_space,
                    )
                    if esp_res is not None:
                        found, free_b = esp_res
                        if found:
                            efi_entries[part.dev_path] = found
                        if free_b is not None:
                            esp_free_bytes[part.dev_path] = free_b
                elif part.fs_type in LINUX_OS_PROBE_FS_TYPES and part.size_bytes >= 4 * GIB:
                    def _read_linux_os(root: Path, dp: str = part.dev_path) -> DetectedOS | None:
                        for rel in ("etc/os-release", "usr/lib/os-release", "@/etc/os-release"):
                            candidate = root / rel
                            if candidate.is_file() and not candidate.is_symlink():
                                try:
                                    name = parse_os_release_text(candidate.read_text(encoding="utf-8", errors="replace"))
                                except OSError:
                                    continue
                                if name:
                                    return DetectedOS(name=name, kind="linux", dev_path=dp)
                        return None

                    det = _probe_mounted_or_temp_ro(
                        part.dev_path,
                        part.mountpoints,
                        part.fs_type,
                        _read_linux_os,
                    )
                    if det is not None:
                        os_by_partition[part.dev_path] = det

    eligible, excluded = parse_lsblk_json(
        lsblk_data,
        live_devices=live_devs,
        efi_entries=efi_entries,
        blkid_map=blkid_map,
        active_swaps=swaps,
        os_by_partition=os_by_partition,
        esp_free_bytes=esp_free_bytes,
        min_disk_bytes=min_disk_bytes,
    )

    return HostProbe(
        firmware=firmware,
        disks=eligible,
        excluded_disks=excluded,
        live_devices=sorted(live_devs),
        on_ac=on_ac,
        battery_percent=battery_percent,
        network_state=net_state,
        network_connectivity=net_conn,
        has_signed_repo=has_signed,
        is_simulated=False,
        vmd_or_raid_detected=pci_hw["vmd_or_raid_detected"],
        gpu_vendor=pci_hw["gpu_vendor"],
        nvidia_detected=pci_hw["nvidia_detected"],
        nvidia_turing_plus=pci_hw["nvidia_turing_plus"],
        gpu_summary=pci_hw["gpu_summary"],
    )


def build_simulated_host_probe() -> HostProbe:
    """Return a realistic simulated HostProbe for `--dry-run` testing without touching disks."""
    nvme_esp = PartitionInfo(
        dev_path="/dev/nvme0n1p1",
        parent_disk="/dev/nvme0n1",
        partn=1,
        start_bytes=1 * MIB,
        size_bytes=512 * MIB,
        fs_type="fat32",
        label="SYSTEM",
        part_label="EFI System Partition",
        part_type=GPT_ESP_GUID,
        flags=["boot", "esp"],
        is_esp=True,
        used_bytes=96 * MIB,
        free_bytes=416 * MIB,
        resizable=False,
        resize_block_reason="EFI System Partition should be kept intact.",
    )
    nvme_os = PartitionInfo(
        dev_path="/dev/nvme0n1p2",
        parent_disk="/dev/nvme0n1",
        partn=2,
        start_bytes=513 * MIB,
        size_bytes=200 * GIB,
        fs_type="ntfs",
        label="OS",
        used_bytes=68 * GIB,
        detected_os="Windows",
        resizable=True,
    )
    nvme_disk = DiskInfo(
        dev_path="/dev/nvme0n1",
        model="Simulated NVMe SSD 256G",
        size_bytes=256 * GIB,
        transport="nvme",
        serial="SIM-NVME-001",
        pttype="gpt",
        partitions=[nvme_esp, nvme_os],
        free_regions=_compute_free_regions(256 * GIB, [nvme_esp, nvme_os]),
        detected_oses=[
            DetectedOS(
                name="Windows Boot Manager",
                kind="windows",
                dev_path="/dev/nvme0n1p1",
                esp_path="/dev/nvme0n1p1",
                loader_path="/EFI/Microsoft/Boot/bootmgfw.efi",
            )
        ],
    )
    empty_disk = DiskInfo(
        dev_path="/dev/vda",
        model="Simulated VirtIO Disk 64G",
        size_bytes=64 * GIB,
        transport="virtio",
        serial="SIM-VDA-002",
        pttype=None,
        partitions=[],
        free_regions=[FreeSpaceRegion(start_bytes=1 * MIB, size_bytes=64 * GIB - 2 * MIB)],
        detected_oses=[],
    )
    return HostProbe(
        firmware="uefi",
        disks=[nvme_disk, empty_disk],
        excluded_disks=[],
        live_devices=["/dev/sda", "/dev/sda1"],
        on_ac=True,
        battery_percent=94,
        network_state="connected",
        network_connectivity="full",
        has_signed_repo=SIGNED_REPO_RELEASE.is_file(),
        is_simulated=True,
    )
