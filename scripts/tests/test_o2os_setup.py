# SPDX-License-Identifier: GPL-3.0-only
"""Comprehensive unit tests for 02 Setup (GTK4/Adwaita installer) and 02 Welcome (OOBE)."""

from __future__ import annotations

import ast
import configparser
import importlib
import json
import os
from pathlib import Path
import py_compile
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

REPO_ROOT = Path(__file__).resolve().parents[2]
SETUP_LIB = REPO_ROOT / "profile/airootfs/usr/local/lib/02os-setup"
OOBE_LIB = REPO_ROOT / "profile/airootfs/usr/local/lib/02os-oobe"
SETUP_BIN = REPO_ROOT / "profile/airootfs/usr/local/bin/02os-setup"
OOBE_BIN = REPO_ROOT / "profile/airootfs/usr/local/bin/02os-oobe"
HELPER_BIN = REPO_ROOT / "profile/airootfs/usr/local/libexec/02os-setup-helper"
POLICY_FILE = REPO_ROOT / "profile/airootfs/usr/share/polkit-1/actions/xyz.o2os.Setup.policy"
SETUP_AUTOSTART = REPO_ROOT / "profile/airootfs/etc/xdg/autostart/02os-setup-welcome.desktop"
OOBE_AUTOSTART = REPO_ROOT / "profile/airootfs/etc/xdg/autostart/02os-oobe.desktop"

for p in (str(SETUP_LIB), str(OOBE_LIB)):
    if p not in sys.path:
        sys.path.insert(0, p)

from backend.disks import (  # noqa: E402
    GIB,
    GPT_ESP_GUID,
    MIB,
    DetectedOS,
    DiskInfo,
    HostProbe,
    PartitionInfo,
    build_simulated_host_probe,
    inspect_esp_directory,
    parse_blkid_export,
    parse_lsblk_json,
    parse_lspci_hardware,
    parse_os_release_text,
    probe_power_status,
)
from backend.ipc import (  # noqa: E402
    ProtocolError,
    decode_event,
    decode_request,
    encode_event,
    encode_request,
    make_log_event,
    make_result_event,
    make_stage_event,
)
from backend.plan import (  # noqa: E402
    ARCHINSTALL_GFX_ALL_OPEN,
    ARCHINSTALL_GFX_NVIDIA_OPEN,
    InstallPlan,
    ManualPartitionSpec,
    build_archinstall_files,
    describe_actions,
    dual_boot_min_required_bytes,
    hash_password_sha512,
    resolve_dual_boot_esp_strategy,
    resolve_gfx_driver,
    score_password_strength,
    sha512_crypt_pure,
    suggest_username,
    validate_hostname,
    validate_plan,
    validate_username,
)
from backend.redactor import REDACTED, SecretRedactor  # noqa: E402
from backend.resize import (  # noqa: E402
    FS_SAFETY_MARGIN_BYTES,
    execute_shrink,
    find_post_shrink_free_space,
    parse_btrfs_used_bytes,
    parse_ntfsresize_min_bytes,
    parse_parted_free_regions,
    parse_resize2fs_min_bytes,
    preflight_shrink,
)
import oobe  # noqa: E402
import theme as setup_theme  # noqa: E402


def _realistic_lsblk_fixture() -> dict:
    """Return a rich lsblk JSON fixture covering NVMe, VirtIO, SATA live USB, loop, zram, sr0, small, RO."""
    return {
        "blockdevices": [
            # Live USB (32 GiB) — MUST be excluded via child pkname walking & bootmnt
            {
                "name": "/dev/sdb",
                "pkname": None,
                "type": "disk",
                "size": 32 * GIB,
                "model": "SanDisk Ultra USB",
                "tran": "usb",
                "serial": "LIVE-USB-999",
                "pttype": "dos",
                "rm": True,
                "ro": False,
                "log-sec": 512,
                "children": [
                    {
                        "name": "/dev/sdb1",
                        "pkname": "/dev/sdb",
                        "type": "part",
                        "size": 4 * GIB,
                        "fstype": "iso9660",
                        "label": "02_OS_202612",
                        "partn": 1,
                        "start": 2048,
                        "mountpoints": ["/run/archiso/bootmnt"],
                    }
                ],
            },
            # Secondary live USB passed only by child partition in live_devices (no bootmnt mountpoint)
            {
                "name": "/dev/sdc",
                "pkname": None,
                "type": "disk",
                "size": 64 * GIB,
                "model": "Ventoy Live Key",
                "tran": "usb",
                "serial": "LIVE-PK-777",
                "pttype": "gpt",
                "rm": True,
                "ro": False,
                "log-sec": 512,
                "children": [
                    {
                        "name": "/dev/sdc1",
                        "pkname": "sdc",
                        "type": "part",
                        "size": 60 * GIB,
                        "fstype": "exfat",
                        "partn": 1,
                        "start": 2048,
                        "mountpoints": [],
                    }
                ],
            },
            # Primary NVMe 512 GiB with ESP + Windows NTFS + BitLocker D: + Linux ext4
            {
                "name": "/dev/nvme0n1",
                "pkname": None,
                "type": "disk",
                "size": 512 * GIB,
                "model": "Samsung SSD 980 PRO",
                "tran": "nvme",
                "serial": "S5GX-001",
                "pttype": "gpt",
                "rm": False,
                "ro": False,
                "log-sec": 512,
                "children": [
                    {
                        "name": "/dev/nvme0n1p1",
                        "pkname": "/dev/nvme0n1",
                        "type": "part",
                        "size": 512 * MIB,
                        "fstype": "vfat",
                        "label": "SYSTEM",
                        "partlabel": "EFI System Partition",
                        "parttype": GPT_ESP_GUID.upper(),
                        "partn": 1,
                        "start": 2048,  # 1 MiB
                        "fsused": 80 * MIB,
                        "mountpoints": [],
                    },
                    {
                        "name": "/dev/nvme0n1p2",
                        "pkname": "/dev/nvme0n1",
                        "type": "part",
                        "size": 200 * GIB,
                        "fstype": "ntfs",
                        "label": "Windows",
                        "partn": 2,
                        "start": 2048 + (512 * MIB // 512),  # 513 MiB
                        "fsused": 60 * GIB,
                        "mountpoints": [],
                    },
                    {
                        "name": "/dev/nvme0n1p3",
                        "pkname": "/dev/nvme0n1",
                        "type": "part",
                        "size": 100 * GIB,
                        "fstype": "BitLocker",
                        "label": "Vault",
                        "partn": 3,
                        "start": 2048 + (512 * MIB // 512) + (200 * GIB // 512),
                        "mountpoints": [],
                    },
                    {
                        "name": "/dev/nvme0n1p4",
                        "pkname": "/dev/nvme0n1",
                        "type": "part",
                        "size": 80 * GIB,
                        "fstype": "ext4",
                        "label": "linux-root",
                        "partn": 4,
                        "start": 2048 + (512 * MIB // 512) + (300 * GIB // 512),
                        "fsused": 18 * GIB,
                        "mountpoints": ["/mnt/other"],
                    },
                ],
            },
            # VirtIO clean 64 GiB 4Kn disk
            {
                "name": "/dev/vda",
                "pkname": None,
                "type": "disk",
                "size": 64 * GIB,
                "model": "QEMU VirtIO",
                "tran": "virtio",
                "serial": "VD-001",
                "pttype": "gpt",
                "rm": False,
                "ro": False,
                "log-sec": 4096,
                "children": [
                    {
                        "name": "/dev/vda1",
                        "pkname": "/dev/vda",
                        "type": "part",
                        "size": 40 * GIB,
                        "fstype": "ext4",
                        "partn": 1,
                        "start": 2048,  # Always 512-byte kernel sectors -> 1 MiB!
                        "mountpoints": [],
                    }
                ],
            },
            # SATA 128 GiB with blkid-only BitLocker & swap
            {
                "name": "/dev/sda",
                "pkname": None,
                "type": "disk",
                "size": 128 * GIB,
                "model": "Crucial MX500",
                "tran": "sata",
                "serial": "CR-128",
                "pttype": "gpt",
                "rm": False,
                "ro": False,
                "log-sec": 512,
                "children": [
                    {
                        "name": "/dev/sda1",
                        "pkname": "/dev/sda",
                        "type": "part",
                        "size": 80 * GIB,
                        "fstype": None,
                        "partn": 1,
                        "start": 2048,
                        "mountpoints": [],
                    },
                    {
                        "name": "/dev/sda2",
                        "pkname": "/dev/sda",
                        "type": "part",
                        "size": 8 * GIB,
                        "fstype": "swap",
                        "partn": 2,
                        "start": 2048 + (80 * GIB // 512),
                        "mountpoints": ["[SWAP]"],
                    },
                ],
            },
            # Too-small disk (< 16 GiB) -> excluded
            {
                "name": "/dev/sdd",
                "pkname": None,
                "type": "disk",
                "size": 8 * GIB,
                "model": "Tiny Flash",
                "tran": "usb",
                "rm": True,
                "ro": False,
                "log-sec": 512,
            },
            # Read-only disk -> excluded
            {
                "name": "/dev/sde",
                "pkname": None,
                "type": "disk",
                "size": 64 * GIB,
                "model": "Write-Protected SSD",
                "tran": "sata",
                "rm": False,
                "ro": True,
                "log-sec": 512,
            },
            # Ignored virtual/optical devices
            {"name": "/dev/loop0", "type": "loop", "size": 2 * GIB, "ro": True},
            {"name": "/dev/zram0", "type": "disk", "size": 8 * GIB, "ro": False},
            {"name": "/dev/sr0", "type": "rom", "size": 4 * GIB, "ro": True},
        ]
    }


def _make_base_plan(**overrides) -> InstallPlan:
    base = dict(
        mode="erase",
        target_disk="/dev/nvme0n1",
        target_disk_size_bytes=256 * GIB,
        sector_size=512,
        filesystem="ext4",
        encrypt_luks=False,
        luks_passphrase="",
        locale="en_US.UTF-8",
        keyboard_layout="us",
        keyboard_variant="",
        timezone="Asia/Kolkata",
        hostname="02os-box",
        full_name="Ada Lovelace",
        username="ada",
        password="CorrectHorseBattery99!",
        is_admin=True,
        install_developer_tools=False,
        firmware="uefi",
        existing_os_detected=False,
    )
    base.update(overrides)
    return InstallPlan(**base)


class DiskProbingTests(unittest.TestCase):
    def test_parse_lsblk_exclusions_and_live_parent_walking(self) -> None:
        fixture = _realistic_lsblk_fixture()
        efi_map = {
            "/dev/nvme0n1p1": [
                DetectedOS(
                    name="Windows Boot Manager",
                    kind="windows",
                    dev_path="/dev/nvme0n1p1",
                    esp_path="/dev/nvme0n1p1",
                    loader_path="/EFI/Microsoft/Boot/bootmgfw.efi",
                )
            ]
        }
        blkid_map = {
            "/dev/sda1": {"DEVNAME": "/dev/sda1", "TYPE": "BitLocker", "LABEL": "Locked"},
        }
        eligible, excluded = parse_lsblk_json(
            fixture,
            live_devices={"/dev/sdc1"},  # Only child partition supplied!
            efi_entries=efi_map,
            blkid_map=blkid_map,
            active_swaps={"/dev/sda2"},
        )
        eligible_paths = {d.dev_path for d in eligible}
        excluded_paths = {d.dev_path for d in excluded}

        self.assertEqual(eligible_paths, {"/dev/nvme0n1", "/dev/vda", "/dev/sda"})
        self.assertEqual(excluded_paths, {"/dev/sdb", "/dev/sdc", "/dev/sdd", "/dev/sde"})
        # loop, zram, sr0 are completely ignored (not even in excluded disks)
        all_paths = eligible_paths | excluded_paths
        for ignored in ("/dev/loop0", "/dev/zram0", "/dev/sr0"):
            self.assertNotIn(ignored, all_paths)

        # Verify parent-walk marked /dev/sdc as live
        sdc = next(d for d in excluded if d.dev_path == "/dev/sdc")
        self.assertTrue(sdc.is_live)
        sdb = next(d for d in excluded if d.dev_path == "/dev/sdb")
        self.assertTrue(sdb.is_live)

        # Verify NVMe partition metadata
        nvme = next(d for d in eligible if d.dev_path == "/dev/nvme0n1")
        p1, p2, p3, p4 = nvme.partitions
        self.assertTrue(p1.is_esp)
        self.assertEqual(p1.start_bytes, 1 * MIB)
        self.assertEqual(p1.size_bytes, 512 * MIB)
        self.assertEqual(p1.sector_size, 512)
        self.assertFalse(p1.resizable)

        self.assertEqual(p2.detected_os, "Windows")
        self.assertTrue(p2.resizable)
        self.assertEqual(p2.start_bytes, 513 * MIB)

        self.assertTrue(p3.is_bitlocker)
        self.assertFalse(p3.resizable)
        self.assertIn("BitLocker", p3.resize_block_reason or "")

        self.assertTrue(p4.is_mounted)
        self.assertEqual(p4.mountpoints, ["/mnt/other"])

        # Free space tail on 512 GiB NVMe (after 513 MiB + 380 GiB)
        self.assertIsNotNone(nvme.largest_free_region)
        self.assertGreater(nvme.largest_free_region.size_bytes, 120 * GIB)

        # Verify 4Kn VirtIO disk uses 512-byte kernel sector for START while recording sector_size=4096
        vda = next(d for d in eligible if d.dev_path == "/dev/vda")
        self.assertEqual(vda.sector_size, 4096)
        self.assertEqual(vda.partitions[0].sector_size, 4096)
        self.assertEqual(vda.partitions[0].start_bytes, 1 * MIB)

        # Verify blkid BitLocker detection and active swap detection on SATA
        sda = next(d for d in eligible if d.dev_path == "/dev/sda")
        self.assertTrue(sda.partitions[0].is_bitlocker)
        self.assertFalse(sda.partitions[0].resizable)
        self.assertTrue(sda.partitions[1].is_swap)
        self.assertEqual(sda.partitions[1].mountpoints, [])

    def test_parse_blkid_export_and_os_release(self) -> None:
        raw = (
            "DEVNAME=/dev/nvme0n1p1\nUUID=ABCD-1234\nTYPE=vfat\n\n"
            "DEVNAME=/dev/nvme0n1p2\nTYPE=BitLocker\nLABEL=WinDrive\n"
        )
        parsed = parse_blkid_export(raw)
        self.assertEqual(parsed["/dev/nvme0n1p1"]["TYPE"], "vfat")
        self.assertEqual(parsed["/dev/nvme0n1p2"]["TYPE"], "BitLocker")
        self.assertEqual(
            parse_os_release_text('NAME="Arch Linux"\nPRETTY_NAME="02_OS 2026"\n'),
            "02_OS 2026",
        )

    def test_inspect_esp_directory(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "EFI/Microsoft/Boot").mkdir(parents=True)
            (root / "EFI/Microsoft/Boot/bootmgfw.efi").write_bytes(b"MZ")
            (root / "EFI/fedora").mkdir(parents=True)
            (root / "EFI/fedora/shimx64.efi").write_bytes(b"MZ")
            (root / "EFI/Boot").mkdir(parents=True)
            (root / "EFI/Boot/bootx64.efi").write_bytes(b"MZ")
            found = inspect_esp_directory(root, "/dev/nvme0n1p1")
            names = [f.name for f in found]
            self.assertIn("Windows Boot Manager", names)
            self.assertIn("Fedora Linux", names)
            self.assertEqual(len(found), 2)

    def test_probe_power_status(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sup = Path(td)
            (sup / "ACAD").mkdir()
            (sup / "ACAD/type").write_text("Mains\n")
            (sup / "ACAD/online").write_text("0\n")
            (sup / "BAT0").mkdir()
            (sup / "BAT0/type").write_text("Battery\n")
            (sup / "BAT0/capacity").write_text("22\n")
            (sup / "BAT0/status").write_text("Discharging\n")
            on_ac, pct = probe_power_status(sup)
            self.assertFalse(on_ac)
            self.assertEqual(pct, 22)


class ResizeTests(unittest.TestCase):
    @staticmethod
    def _mk_part(fs_type: str = "ext4", size_gib: int = 200, **kw) -> PartitionInfo:
        defaults = dict(
            dev_path="/dev/nvme0n1p2",
            parent_disk="/dev/nvme0n1",
            partn=2,
            start_bytes=513 * MIB,
            size_bytes=size_gib * GIB,
            fs_type=fs_type,
            resizable=True,
        )
        defaults.update(kw)
        return PartitionInfo(**defaults)

    def test_preflight_ext4_clean_and_dirty(self) -> None:
        part = self._mk_part("ext4", 200)
        # 50 GiB minimum in 4096-byte blocks
        min_blocks = (50 * GIB) // 4096

        def ok_runner(cmd, **_kw):
            if cmd[0] == "e2fsck":
                return subprocess.CompletedProcess(cmd, 0, "clean", "")
            if cmd[0] == "dumpe2fs":
                return subprocess.CompletedProcess(cmd, 0, "Block size:               4096\n", "")
            if cmd[0] == "resize2fs":
                return subprocess.CompletedProcess(
                    cmd, 0, f"Estimated minimum size of the filesystem: {min_blocks}\n", ""
                )
            raise AssertionError(f"Unexpected cmd: {cmd}")

        res = preflight_shrink(part, 120 * GIB, runner=ok_runner, which=lambda x: f"/usr/bin/{x}")
        self.assertTrue(res.ok)
        self.assertEqual(res.min_fs_bytes, 50 * GIB)
        self.assertEqual(res.freed_bytes, 80 * GIB)

        # Violating 10 GiB headroom floor (50 + 10 = 60 GiB) -> refused!
        too_small = preflight_shrink(part, 55 * GIB, runner=ok_runner, which=lambda x: f"/usr/bin/{x}")
        self.assertFalse(too_small.ok)
        self.assertIn("headroom", too_small.error.lower())

        # Dirty ext4 -> refused!
        def dirty_runner(cmd, **_kw):
            return subprocess.CompletedProcess(cmd, 4, "", "filesystem errors")

        bad = preflight_shrink(part, 120 * GIB, runner=dirty_runner, which=lambda x: f"/usr/bin/{x}")
        self.assertFalse(bad.ok)
        self.assertIn("e2fsck", bad.error.lower())

    def test_preflight_ntfs_clean_and_dirty_and_never_uses_force(self) -> None:
        part = self._mk_part("ntfs", 200)
        seen_cmds: list[list[str]] = []

        def clean_ntfs(cmd, **_kw):
            seen_cmds.append(cmd)
            return subprocess.CompletedProcess(
                cmd, 0, f"You might resize at {40 * GIB} bytes or 42950 MB.\n", ""
            )

        res = preflight_shrink(part, 120 * GIB, runner=clean_ntfs, which=lambda x: f"/usr/bin/{x}")
        self.assertTrue(res.ok)
        self.assertTrue(seen_cmds)
        for cmd in seen_cmds:
            self.assertNotIn("--force", cmd)
            self.assertNotIn("-f", cmd)
            self.assertIn("--no-action", cmd)

        # Hibernated / Fast Startup NTFS -> refused!
        def hibernated_ntfs(cmd, **_kw):
            return subprocess.CompletedProcess(
                cmd, 1, "", "ERROR: Windows is hibernated, refused to mount. Metadata kept in Windows cache."
            )

        hib = preflight_shrink(part, 120 * GIB, runner=hibernated_ntfs, which=lambda x: f"/usr/bin/{x}")
        self.assertFalse(hib.ok)
        self.assertIn("hibernated", hib.error.lower())

    def test_preflight_refuses_bitlocker_mounted_live_and_tiny_freed(self) -> None:
        bl = self._mk_part("BitLocker", 200, is_bitlocker=True)
        self.assertFalse(preflight_shrink(bl, 100 * GIB).ok)

        mnt = self._mk_part("ext4", 200, mountpoints=["/media/data"])
        self.assertFalse(preflight_shrink(mnt, 100 * GIB).ok)

        live = self._mk_part("ext4", 200, is_live=True)
        self.assertFalse(preflight_shrink(live, 100 * GIB).ok)

        tiny_free = self._mk_part("ext4", 200)
        res = preflight_shrink(tiny_free, 195 * GIB)  # Only 5 GiB freed < 16 GiB floor
        self.assertFalse(res.ok)
        self.assertIn("16.0 GiB", res.error)

    def test_parted_free_regions_and_post_shrink_alignment(self) -> None:
        out = (
            "BYT;\n"
            "/dev/nvme0n1:274877906944B:nvme:512:512:gpt:Simulated:;\n"
            "1:17408B:1048575B:1031168B:free;\n"
            "1:1048576B:537919487B:536870912B:fat32:EFI System Partition:boot, esp;\n"
            "2:537919488B:129385889791B:128847970304B:ntfs:OS:msftdata;\n"
            "1:129385890304B:274877889535B:145491999232B:free;\n"
        )
        regions = parse_parted_free_regions(out)
        self.assertEqual(len(regions), 2)
        gap = find_post_shrink_free_space(
            "/dev/nvme0n1",
            min_start_bytes=129385889792,
            runner=lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 0, out, ""),
            which=lambda x: f"/usr/bin/{x}",
        )
        self.assertIsNotNone(gap)
        start_b, size_b = gap
        self.assertEqual(start_b % MIB, 0)
        self.assertEqual(size_b % MIB, 0)
        self.assertGreaterEqual(start_b, 129385890304)
        self.assertLessEqual(start_b + size_b, 129385890304 + 145491999232)

    def test_execute_shrink_margin_and_expand_back(self) -> None:
        part = self._mk_part("ext4", 200)
        target_new = 120 * GIB
        min_blocks = (40 * GIB) // 4096
        calls: list[list[str]] = []

        def fake_run(cmd, **_kw):
            calls.append(cmd)
            if cmd[0] == "dumpe2fs":
                return subprocess.CompletedProcess(cmd, 0, "Block size: 4096\n", "")
            if cmd[0] == "resize2fs" and "-P" in cmd:
                return subprocess.CompletedProcess(
                    cmd, 0, f"Estimated minimum size of the filesystem: {min_blocks}\n", ""
                )
            return subprocess.CompletedProcess(cmd, 0, "", "")

        logs: list[str] = []
        free_start, freed = execute_shrink(
            part,
            target_new,
            lambda msg, _s: logs.append(msg),
            runner=fake_run,
            which=lambda x: f"/usr/bin/{x}",
        )
        expected_fs_mib = (target_new - FS_SAFETY_MARGIN_BYTES) // MIB
        self.assertIn(["resize2fs", "/dev/nvme0n1p2", f"{expected_fs_mib}M"], calls)
        self.assertTrue(any(c[0] == "parted" and "resizepart" in c for c in calls))
        self.assertIn(["udevadm", "settle"], calls)
        # Final expand-back call without size argument!
        self.assertEqual(calls[-1], ["resize2fs", "/dev/nvme0n1p2"])
        self.assertEqual(free_start, 513 * MIB + target_new)
        self.assertEqual(freed, 80 * GIB)

    def test_btrfs_and_resize2fs_parsers(self) -> None:
        self.assertEqual(parse_btrfs_used_bytes("    Device size: 100\n    Used: 12345678900\n"), 12345678900)
        self.assertEqual(
            parse_resize2fs_min_bytes("Estimated minimum size of the filesystem: 1000", "Block size: 4096"),
            4096000,
        )
        val, err = parse_ntfsresize_min_bytes("Volume is dirty; please run chkdsk")
        self.assertIsNone(val)
        self.assertIsNotNone(err)


class PlanValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.probe = build_simulated_host_probe()

    def test_username_and_hostname_rules(self) -> None:
        self.assertIsNone(validate_username("ada"))
        self.assertIsNone(validate_username("user_02-dev"))
        for bad in ("", "Root", "root", "live", "nobody", "gdm", "systemd-journal", "123abc", "a b", "a" * 33):
            self.assertIsNotNone(validate_username(bad), f"Expected {bad!r} to be rejected")

        self.assertEqual(suggest_username("Ada Lovelace"), "ada")
        self.assertEqual(suggest_username("Root Admin"), "root-user")

        self.assertIsNone(validate_hostname("02os"))
        self.assertIsNone(validate_hostname("my-laptop-02"))
        for bad_h in ("", "-bad", "bad-", "BadHost", "has space", "bad.dot", "a" * 64):
            self.assertIsNotNone(validate_hostname(bad_h), f"Expected {bad_h!r} to be rejected")

    def test_password_strength_and_plan_repr_redaction(self) -> None:
        plan = _make_base_plan(
            encrypt_luks=True,
            luks_passphrase="SuperSecretLuksPass42!",
            password="TopSecretUserPass99!",
        )
        r = repr(plan)
        self.assertNotIn("SuperSecretLuksPass42!", r)
        self.assertNotIn("TopSecretUserPass99!", r)
        d = plan.to_dict(include_secrets=False)
        self.assertEqual(d["password"], REDACTED)
        self.assertEqual(d["luks_passphrase"], REDACTED)

        frac_w, lbl_w, _ = score_password_strength("1234")
        frac_s, lbl_s, _ = score_password_strength("C0rr3ct!H0rse#Battery99")
        self.assertLess(frac_w, frac_s)
        self.assertEqual(lbl_w, "Weak")
        self.assertEqual(lbl_s, "Strong")

    def test_rejects_live_usb_and_weak_luks(self) -> None:
        live_plan = _make_base_plan(target_disk="/dev/sda")  # in simulated live_devices!
        issues = validate_plan(live_plan, self.probe)
        self.assertTrue(any(i.severity == "error" and i.field == "target_disk" for i in issues))

        short_luks = _make_base_plan(encrypt_luks=True, luks_passphrase="short")
        issues2 = validate_plan(short_luks, self.probe)
        self.assertTrue(any(i.severity == "error" and i.field == "luks_passphrase" for i in issues2))

        short_pw = _make_base_plan(password="123")
        issues3 = validate_plan(short_pw, self.probe)
        self.assertTrue(any(i.severity == "error" and i.field == "password" for i in issues3))

    def test_validate_dual_boot_and_replace(self) -> None:
        dual_ok = _make_base_plan(
            mode="dual_boot",
            dual_boot_partition="/dev/nvme0n1p2",
            shrink_to_bytes=120 * GIB,
            shared_esp_path="/dev/nvme0n1p1",
            existing_os_detected=True,
        )
        errs = [i for i in validate_plan(dual_ok, self.probe) if i.severity == "error"]
        self.assertEqual(errs, [])

        # Shrink below used (68 GiB) + 10 GiB headroom -> error
        dual_bad = _make_base_plan(
            mode="dual_boot",
            dual_boot_partition="/dev/nvme0n1p2",
            shrink_to_bytes=70 * GIB,
            shared_esp_path="/dev/nvme0n1p1",
        )
        self.assertTrue(any(i.severity == "error" and i.field == "shrink_to_bytes" for i in validate_plan(dual_bad, self.probe)))

        # Replace ESP directly -> rejected!
        rep_esp = _make_base_plan(
            mode="replace",
            replace_partition="/dev/nvme0n1p1",
            shared_esp_path="/dev/nvme0n1p1",
        )
        self.assertTrue(any(i.severity == "error" and i.field == "replace_partition" for i in validate_plan(rep_esp, self.probe)))

        rep_ok = _make_base_plan(
            mode="replace",
            replace_partition="/dev/nvme0n1p2",
            shared_esp_path="/dev/nvme0n1p1",
        )
        self.assertEqual([i for i in validate_plan(rep_ok, self.probe) if i.severity == "error"], [])

    def test_validate_manual_mode_edge_cases(self) -> None:
        # Clean valid manual plan on empty /dev/vda (64 GiB)
        good = _make_base_plan(
            target_disk="/dev/vda",
            target_disk_size_bytes=64 * GIB,
            mode="manual",
            manual_partitions=[
                ManualPartitionSpec(action="create", start_mib=1, size_mib=512, fs_type="fat32", mountpoint="/boot", flags=["boot", "esp"]),
                ManualPartitionSpec(action="create", start_mib=513, size_mib=40000, fs_type="ext4", mountpoint="/"),
            ],
        )
        self.assertEqual([i for i in validate_plan(good, self.probe) if i.severity == "error"], [])

        # Overlapping partitions -> rejected
        overlap = _make_base_plan(
            target_disk="/dev/vda",
            mode="manual",
            manual_partitions=[
                ManualPartitionSpec(action="create", start_mib=1, size_mib=1024, fs_type="fat32", mountpoint="/boot", flags=["boot", "esp"]),
                ManualPartitionSpec(action="create", start_mib=500, size_mib=30000, fs_type="ext4", mountpoint="/"),
            ],
        )
        self.assertTrue(any("overlap" in i.message.lower() for i in validate_plan(overlap, self.probe)))

        # Missing UEFI ESP -> rejected
        no_esp = _make_base_plan(
            target_disk="/dev/vda",
            mode="manual",
            manual_partitions=[
                ManualPartitionSpec(action="create", start_mib=1, size_mib=30000, fs_type="ext4", mountpoint="/"),
            ],
        )
        self.assertTrue(any("uefi" in i.message.lower() for i in validate_plan(no_esp, self.probe)))

        # Missing root -> rejected
        no_root = _make_base_plan(
            target_disk="/dev/vda",
            mode="manual",
            manual_partitions=[
                ManualPartitionSpec(action="create", start_mib=1, size_mib=512, fs_type="fat32", mountpoint="/boot", flags=["boot", "esp"]),
            ],
        )
        self.assertTrue(any("root (/)" in i.message.lower() for i in validate_plan(no_root, self.probe)))

        # Duplicate mountpoint & tiny root -> rejected
        dup = _make_base_plan(
            target_disk="/dev/vda",
            mode="manual",
            manual_partitions=[
                ManualPartitionSpec(action="create", start_mib=1, size_mib=512, fs_type="fat32", mountpoint="/boot", flags=["boot", "esp"]),
                ManualPartitionSpec(action="create", start_mib=513, size_mib=10000, fs_type="ext4", mountpoint="/"),
                ManualPartitionSpec(action="create", start_mib=11000, size_mib=20000, fs_type="ext4", mountpoint="/"),
            ],
        )
        dup_msgs = " ".join(i.message.lower() for i in validate_plan(dup, self.probe))
        self.assertIn("duplicate mountpoint", dup_msgs)
        self.assertIn("at least 16 gib", dup_msgs)


class ArchinstallGenerationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.probe = build_simulated_host_probe()
        self.fake_hash = lambda pw: "$6$saltsaltsaltsalt$FAKEHASHVALUE0123456789abcdefghijklmnopqrstuvwxyz"

    def test_uefi_ext4_erase(self) -> None:
        plan = _make_base_plan(target_disk="/dev/vda", target_disk_size_bytes=64 * GIB)
        cfg, creds = build_archinstall_files(plan, host_probe=self.probe, password_hasher=self.fake_hash)

        self.assertEqual(cfg["version"], "4.5")
        self.assertEqual(cfg["script"], "guided")
        self.assertEqual(cfg["bootloader_config"]["bootloader"], "Systemd-boot")
        self.assertEqual(cfg["profile_config"]["profile"]["details"], ["GNOME"])
        self.assertEqual(cfg["profile_config"]["greeter"], "gdm")
        self.assertEqual(cfg["network_config"], {"type": "nm"})
        self.assertEqual(cfg["app_config"]["audio_config"]["audio"], "pipewire")
        self.assertTrue(cfg["app_config"]["bluetooth_config"]["enabled"])
        self.assertEqual(cfg["swap"], {"enabled": True, "algorithm": "zstd"})
        self.assertTrue(cfg["ntp"])
        self.assertEqual(cfg["kernels"], ["linux"])
        self.assertNotIn("disk_encryption", cfg)
        self.assertNotIn("disk_encryption", cfg["disk_config"])
        self.assertEqual(plan.resolved_bootloader_timeout(), 0)

        dev_mod = cfg["disk_config"]["device_modifications"][0]
        self.assertTrue(dev_mod["wipe"])
        esp, root = dev_mod["partitions"]
        self.assertEqual(esp["status"], "create")
        self.assertEqual(esp["fs_type"], "fat32")
        self.assertEqual(esp["mountpoint"], "/boot")
        self.assertEqual(esp["flags"], ["boot", "esp"])
        self.assertEqual(root["status"], "create")
        self.assertEqual(root["fs_type"], "ext4")
        self.assertEqual(root["mountpoint"], "/")

        self.assertEqual(creds["users"][0]["username"], "ada")
        self.assertTrue(creds["users"][0]["enc_password"].startswith("$6$"))
        self.assertTrue(creds["users"][0]["sudo"])
        self.assertNotIn("encryption_password", creds)

    def test_uefi_btrfs_subvolumes(self) -> None:
        plan = _make_base_plan(target_disk="/dev/vda", filesystem="btrfs")
        cfg, _creds = build_archinstall_files(plan, host_probe=self.probe, password_hasher=self.fake_hash)
        root = cfg["disk_config"]["device_modifications"][0]["partitions"][1]
        self.assertEqual(root["fs_type"], "btrfs")
        self.assertIsNone(root["mountpoint"])
        self.assertEqual(root["mount_options"], ["compress=zstd"])
        names = [sv["name"] for sv in root["btrfs"]]
        self.assertEqual(names, ["@", "@home", "@log", "@pkg"])

    def test_uefi_luks2_canonical_disk_config_location_and_no_secret_leak(self) -> None:
        secret_pw = "UserSecretPass#2026"
        secret_luks = "LuksMasterPhrase#2026"
        plan = _make_base_plan(
            target_disk="/dev/vda",
            password=secret_pw,
            encrypt_luks=True,
            luks_passphrase=secret_luks,
        )
        cfg, creds = build_archinstall_files(plan, host_probe=self.probe, password_hasher=self.fake_hash)
        root_id = cfg["disk_config"]["device_modifications"][0]["partitions"][1]["obj_id"]

        # archinstall 4.5 canonical location: inside disk_config, NOT top-level!
        self.assertNotIn("disk_encryption", cfg)
        enc = cfg["disk_config"]["disk_encryption"]
        self.assertEqual(enc["encryption_type"], "luks")
        self.assertEqual(enc["partitions"], [root_id])
        self.assertEqual(enc["lvm_volumes"], [])

        # Secrets MUST be only in creds.json, NEVER in config.json!
        cfg_blob = json.dumps(cfg)
        self.assertNotIn(secret_pw, cfg_blob)
        self.assertNotIn(secret_luks, cfg_blob)
        self.assertNotIn("encryption_password", cfg_blob)
        self.assertNotIn("enc_password", cfg_blob)
        self.assertEqual(creds["encryption_password"], secret_luks)

    def test_bios_grub_erase(self) -> None:
        plan = _make_base_plan(target_disk="/dev/vda", firmware="bios")
        cfg, _creds = build_archinstall_files(plan, host_probe=self.probe, password_hasher=self.fake_hash)
        self.assertEqual(cfg["bootloader_config"]["bootloader"], "Grub")
        boot_p, root_p = cfg["disk_config"]["device_modifications"][0]["partitions"]
        self.assertEqual(boot_p["flags"], ["boot"])
        self.assertEqual(boot_p["fs_type"], "ext4")
        self.assertEqual(boot_p["mountpoint"], "/boot")
        self.assertEqual(boot_p["size"]["value"], 1024)
        self.assertEqual(root_p["start"]["value"], 1025)

    def test_parse_lspci_vmd_and_nvidia_turing_vs_legacy(self) -> None:
        vmd_and_rtx = (
            "00:0e.0 RAID bus controller [0104]: Intel Corporation Volume Management Device NVMe RAID Controller [8086:9a0b]\n"
            "00:02.0 VGA compatible controller [0300]: Intel Corporation Alder Lake-P Integrated Graphics Controller [8086:46a6] (rev 0c)\n"
            "01:00.0 3D controller [0302]: NVIDIA Corporation AD104M [GeForce RTX 4070 Max-Q / Mobile] [10de:2820] (rev a1)\n"
        )
        hw = parse_lspci_hardware(vmd_and_rtx)
        self.assertTrue(hw["vmd_or_raid_detected"])
        self.assertEqual(hw["gpu_vendor"], "nvidia")
        self.assertTrue(hw["nvidia_detected"])
        self.assertTrue(hw["nvidia_turing_plus"])
        self.assertIn("RTX 4070", hw["gpu_summary"])

        pascal = (
            "01:00.0 VGA compatible controller [0300]: NVIDIA Corporation GP104 [GeForce GTX 1080] [10de:1b80] (rev a1)\n"
        )
        hw_old = parse_lspci_hardware(pascal)
        self.assertFalse(hw_old["vmd_or_raid_detected"])
        self.assertEqual(hw_old["gpu_vendor"], "nvidia")
        self.assertTrue(hw_old["nvidia_detected"])
        self.assertFalse(hw_old["nvidia_turing_plus"])

        amd_vm = (
            "00:01.0 VGA compatible controller [0300]: Red Hat, Inc. Virtio 1.0 GPU [1af4:1050] (rev 01)\n"
        )
        hw_vm = parse_lspci_hardware(amd_vm)
        self.assertEqual(hw_vm["gpu_vendor"], "vm")
        self.assertFalse(hw_vm["nvidia_detected"])

    def test_small_100mib_windows_esp_selects_xbootldr_and_preserves_efi(self) -> None:
        probe = build_simulated_host_probe()
        esp = probe.disks[0].partitions[0]
        esp.size_bytes = 100 * MIB
        esp.used_bytes = 35 * MIB
        esp.free_bytes = 65 * MIB
        self.assertFalse(esp.esp_has_room_for_kernels)

        plan = _make_base_plan(
            mode="dual_boot",
            target_disk="/dev/nvme0n1",
            dual_boot_partition="/dev/nvme0n1p2",
            shrink_to_bytes=120 * GIB,
            shared_esp_path="/dev/nvme0n1p1",
            existing_os_detected=True,
        )
        self.assertEqual(resolve_dual_boot_esp_strategy(plan, probe), "xbootldr")
        self.assertEqual(dual_boot_min_required_bytes(plan, probe), 17 * GIB)

        # Freeing only 16 GiB fails under xbootldr (needs 16 GiB root + 1 GiB /boot = 17 GiB)
        too_tight = _make_base_plan(
            mode="dual_boot",
            target_disk="/dev/nvme0n1",
            dual_boot_partition="/dev/nvme0n1p2",
            shrink_to_bytes=184 * GIB,
            shared_esp_path="/dev/nvme0n1p1",
            existing_os_detected=True,
        )
        self.assertTrue(any(i.severity == "error" and i.field == "shrink_to_bytes" for i in validate_plan(too_tight, probe)))

        cfg, _creds = build_archinstall_files(plan, host_probe=probe, password_hasher=self.fake_hash)
        dev_mod = cfg["disk_config"]["device_modifications"][0]
        self.assertFalse(dev_mod["wipe"])
        efi_p, boot_p, root_p = dev_mod["partitions"]

        # Existing 100 MiB Windows ESP mounted at /efi with status="existing" and flags=["esp"] ONLY!
        self.assertEqual(efi_p["status"], "existing")
        self.assertEqual(efi_p["dev_path"], "/dev/nvme0n1p1")
        self.assertEqual(efi_p["mountpoint"], "/efi")
        self.assertEqual(efi_p["flags"], ["esp"])
        self.assertEqual(efi_p["size"]["value"], 100 * MIB)

        # New 1024 MiB FAT32 XBOOTLDR /boot with flags=["boot", "bls_boot"]
        self.assertEqual(boot_p["status"], "create")
        self.assertIsNone(boot_p["dev_path"])
        self.assertEqual(boot_p["fs_type"], "fat32")
        self.assertEqual(boot_p["mountpoint"], "/boot")
        self.assertEqual(boot_p["flags"], ["boot", "bls_boot"])
        self.assertEqual(boot_p["size"]["value"], 1024)

        # Root starts immediately after XBOOTLDR /boot
        self.assertEqual(root_p["status"], "create")
        self.assertEqual(root_p["start"]["value"], boot_p["start"]["value"] + 1024)
        self.assertEqual(root_p["size"]["value"], 80 * 1024 - 1024)

        # Actions clearly mention XBOOTLDR and Windows LOCAL RTC
        actions = describe_actions(plan, probe)
        descs = " ".join(a.description for a in actions)
        self.assertIn("XBOOTLDR", descs)
        self.assertIn("/efi", descs)
        self.assertIn("LOCAL", descs)

    def test_512mib_esp_with_low_free_space_switches_to_xbootldr(self) -> None:
        probe = build_simulated_host_probe()
        esp = probe.disks[0].partitions[0]
        esp.size_bytes = 512 * MIB
        esp.free_bytes = 120 * MIB  # < 300 MiB free threshold
        self.assertFalse(esp.esp_has_room_for_kernels)
        plan = _make_base_plan(
            mode="dual_boot",
            target_disk="/dev/nvme0n1",
            dual_boot_partition="/dev/nvme0n1p2",
            shrink_to_bytes=120 * GIB,
            shared_esp_path="/dev/nvme0n1p1",
            existing_os_detected=True,
        )
        self.assertEqual(resolve_dual_boot_esp_strategy(plan, probe), "xbootldr")

    def test_hard_pre_shrink_offline_and_low_battery_gates(self) -> None:
        probe = build_simulated_host_probe()
        probe.network_state = "disconnected"
        probe.network_connectivity = "none"
        probe.has_signed_repo = False
        probe.is_simulated = False

        plan = _make_base_plan(
            mode="dual_boot",
            target_disk="/dev/nvme0n1",
            dual_boot_partition="/dev/nvme0n1p2",
            shrink_to_bytes=120 * GIB,
            shared_esp_path="/dev/nvme0n1p1",
            existing_os_detected=True,
        )
        issues_offline = validate_plan(plan, probe, require_network=True)
        self.assertTrue(any(i.severity == "error" and i.field == "network" for i in issues_offline))

        # Supplying mirrors or online state clears the network error
        probe.network_state = "connected"
        probe.network_connectivity = "full"
        self.assertFalse(any(i.severity == "error" and i.field == "network" for i in validate_plan(plan, probe, require_network=True)))

        # Battery < 25% unplugged blocks active dual-boot shrink!
        probe.on_ac = False
        probe.battery_percent = 18
        issues_bat = validate_plan(plan, probe, require_network=True)
        self.assertTrue(any(i.severity == "error" and i.field == "power" for i in issues_bat))

        # Plugging in AC or charging >= 25% clears the hard battery gate
        probe.on_ac = True
        self.assertFalse(any(i.severity == "error" and i.field == "power" for i in validate_plan(plan, probe, require_network=True)))

    def test_bios_dual_boot_layouts_and_mbr_limit(self) -> None:
        p1 = PartitionInfo(
            dev_path="/dev/vda1", parent_disk="/dev/vda", partn=1,
            start_bytes=1 * MIB, size_bytes=20 * GIB, fs_type="ext4",
            detected_os="Existing Linux", resizable=False,
        )
        disk = DiskInfo(
            dev_path="/dev/vda", model="BIOS MBR Disk", size_bytes=60 * GIB,
            pttype="dos", partitions=[p1],
            free_regions=[type(self.probe.disks[1].free_regions[0])(start_bytes=20 * GIB + 1 * MIB, size_bytes=39 * GIB)],
            detected_oses=[DetectedOS(name="Existing Linux", kind="linux", dev_path="/dev/vda1")],
        )
        bios_probe = HostProbe(
            firmware="bios", disks=[disk], on_ac=True,
            network_state="connected", network_connectivity="full",
        )
        plan = _make_base_plan(
            mode="dual_boot", target_disk="/dev/vda", target_disk_size_bytes=60 * GIB,
            firmware="bios", use_free_space=True, existing_os_detected=True,
        )
        self.assertEqual([i for i in validate_plan(plan, bios_probe) if i.severity == "error"], [])
        cfg, _ = build_archinstall_files(plan, host_probe=bios_probe, password_hasher=self.fake_hash)
        self.assertEqual(cfg["bootloader_config"]["bootloader"], "Grub")
        boot_p, root_p = cfg["disk_config"]["device_modifications"][0]["partitions"]
        self.assertEqual(boot_p["mountpoint"], "/boot")
        self.assertEqual(boot_p["fs_type"], "ext4")
        self.assertEqual(boot_p["flags"], ["boot"])
        self.assertEqual(root_p["mountpoint"], "/")

        # 3 existing MBR partitions + unencrypted ext4 -> single root with flags=["boot"]
        p2 = PartitionInfo(dev_path="/dev/vda2", parent_disk="/dev/vda", partn=2, start_bytes=10 * GIB, size_bytes=5 * GIB, fs_type="ext4")
        p3 = PartitionInfo(dev_path="/dev/vda3", parent_disk="/dev/vda", partn=3, start_bytes=15 * GIB, size_bytes=5 * GIB, fs_type="ext4")
        disk.partitions = [p1, p2, p3]
        cfg3, _ = build_archinstall_files(plan, host_probe=bios_probe, password_hasher=self.fake_hash)
        self.assertEqual(len(cfg3["disk_config"]["device_modifications"][0]["partitions"]), 1)
        self.assertEqual(cfg3["disk_config"]["device_modifications"][0]["partitions"][0]["flags"], ["boot"])

        # 4 existing MBR partitions -> rejected
        p4 = PartitionInfo(dev_path="/dev/vda4", parent_disk="/dev/vda", partn=4, start_bytes=20 * GIB, size_bytes=2 * GIB, fs_type="ext4")
        disk.partitions = [p1, p2, p3, p4]
        self.assertTrue(any(i.severity == "error" and "4 primary" in i.message for i in validate_plan(plan, bios_probe)))

    def test_nvidia_gfx_driver_resolution(self) -> None:
        probe = build_simulated_host_probe()
        plan_auto = _make_base_plan(target_disk="/dev/vda", gfx_driver="auto")
        self.assertEqual(resolve_gfx_driver(plan_auto, probe), ARCHINSTALL_GFX_ALL_OPEN)

        probe.nvidia_detected = True
        probe.nvidia_turing_plus = True
        probe.gpu_vendor = "nvidia"
        self.assertEqual(resolve_gfx_driver(plan_auto, probe), ARCHINSTALL_GFX_NVIDIA_OPEN)
        cfg, _ = build_archinstall_files(plan_auto, host_probe=probe, password_hasher=self.fake_hash)
        self.assertEqual(cfg["profile_config"]["gfx_driver"], ARCHINSTALL_GFX_NVIDIA_OPEN)

        # Explicit user override to open_source wins over NVIDIA auto-detection
        plan_open = _make_base_plan(target_disk="/dev/vda", gfx_driver="open_source")
        self.assertEqual(resolve_gfx_driver(plan_open, probe), ARCHINSTALL_GFX_ALL_OPEN)

        # Legacy pre-Turing NVIDIA stays on open-source
        probe.nvidia_turing_plus = False
        self.assertEqual(resolve_gfx_driver(plan_auto, probe), ARCHINSTALL_GFX_ALL_OPEN)

    def test_dual_boot_shared_esp_existing_invariant_and_timeout(self) -> None:
        plan = _make_base_plan(
            mode="dual_boot",
            target_disk="/dev/nvme0n1",
            dual_boot_partition="/dev/nvme0n1p2",
            shrink_to_bytes=120 * GIB,
            shared_esp_path="/dev/nvme0n1p1",
            existing_os_detected=True,
        )
        self.assertEqual(plan.resolved_bootloader_timeout(), 5)
        cfg, _creds = build_archinstall_files(plan, host_probe=self.probe, password_hasher=self.fake_hash)
        dev_mod = cfg["disk_config"]["device_modifications"][0]
        self.assertFalse(dev_mod["wipe"])

        esp, root = dev_mod["partitions"]
        # CRITICAL archinstall 4.5 invariant: MUST be "existing" (ModificationStatus.EXIST)!
        self.assertEqual(esp["status"], "existing")
        self.assertNotEqual(esp["status"], "create")
        self.assertNotEqual(esp["status"], "modify")
        self.assertNotIn("format", esp)
        self.assertEqual(esp["dev_path"], "/dev/nvme0n1p1")
        self.assertEqual(esp["fs_type"], "fat32")
        self.assertEqual(esp["mountpoint"], "/boot")
        self.assertEqual(esp["flags"], ["boot", "esp"])
        self.assertEqual(esp["start"]["unit"], "B")
        self.assertEqual(esp["start"]["value"], 1 * MIB)
        self.assertEqual(esp["size"]["value"], 512 * MIB)

        # New root starts cleanly at or after shrunk partition's end (513 MiB + 120 GiB)
        self.assertEqual(root["status"], "create")
        self.assertIsNone(root["dev_path"])
        shrunk_end_mib = 513 + 120 * 1024
        self.assertGreaterEqual(root["start"]["value"], shrunk_end_mib)
        self.assertEqual(root["size"]["value"], 80 * 1024)

        actions = describe_actions(plan, self.probe)
        badges = [a.badge for a in actions]
        self.assertIn("KEEP", badges)
        self.assertIn("RESIZE", badges)
        self.assertIn("CREATE", badges)
        self.assertIn("BOOT", badges)

    def test_replace_and_manual_keep_use_existing_vs_modify(self) -> None:
        rep = _make_base_plan(
            mode="replace",
            target_disk="/dev/nvme0n1",
            replace_partition="/dev/nvme0n1p2",
            shared_esp_path="/dev/nvme0n1p1",
            existing_os_detected=True,
        )
        cfg, _ = build_archinstall_files(rep, host_probe=self.probe, password_hasher=self.fake_hash)
        esp, root = cfg["disk_config"]["device_modifications"][0]["partitions"]
        self.assertEqual(esp["status"], "existing")
        self.assertEqual(root["status"], "modify")
        self.assertEqual(root["dev_path"], "/dev/nvme0n1p2")
        self.assertEqual(rep.resolved_bootloader_timeout(), 5)

        manual = _make_base_plan(
            mode="manual",
            target_disk="/dev/nvme0n1",
            manual_partitions=[
                ManualPartitionSpec(action="keep", dev_path="/dev/nvme0n1p1", start_mib=1, size_mib=512, fs_type="fat32", mountpoint="/boot", flags=["boot", "esp"]),
                ManualPartitionSpec(action="format", dev_path="/dev/nvme0n1p2", start_mib=513, size_mib=200 * 1024, fs_type="ext4", mountpoint="/"),
            ],
        )
        mcfg, _ = build_archinstall_files(manual, host_probe=self.probe, password_hasher=self.fake_hash)
        m_esp, m_root = mcfg["disk_config"]["device_modifications"][0]["partitions"]
        self.assertEqual(m_esp["status"], "existing")
        self.assertEqual(m_root["status"], "modify")

    def test_sha512_password_hashing_and_pure_fallback_matches_openssl(self) -> None:
        pw = "P@ssw0rd!02os-test"
        hashed = hash_password_sha512(pw)
        self.assertTrue(hashed.startswith("$6$"))
        self.assertNotIn(pw, hashed)

        # Verify pure-Python SHA-512 crypt matches OpenSSL byte-for-byte!
        if shutil.which("openssl"):
            salt = "AbCdEf0123456789"
            ossl = subprocess.check_output(
                ["openssl", "passwd", "-6", "-salt", salt, "-stdin"],
                input=pw + "\n",
                text=True,
            ).strip()
            pure = sha512_crypt_pure(pw, salt=salt)
            self.assertEqual(pure, ossl)


class RedactorAndIPCTests(unittest.TestCase):
    def test_secret_redactor(self) -> None:
        r = SecretRedactor(["MyPass!", "MyPass!Longer", 'Quote"Slash\\Pw', "x"])
        line = 'Trying MyPass!Longer and MyPass! and Quote\\"Slash\\\\Pw with x inside text'
        out = r.redact(line)
        self.assertNotIn("MyPass!", out)
        self.assertNotIn("Longer", out)
        self.assertNotIn('Quote\\"', out)
        # Single-char literal 'x' does NOT corrupt normal log text!
        self.assertIn("with x inside text", out)

        # JSON fields mask even 1-character passwords!
        blob = '{"password":"x","enc_password":"$6$salt$abcdefghijklmnop","encryption_password":"abc","root-password":"z","user":"ada"}'
        masked = r.redact(blob)
        self.assertIn('"password":"[REDACTED]"', masked)
        self.assertIn('"enc_password":"[REDACTED]"', masked)
        self.assertIn('"encryption_password":"[REDACTED]"', masked)
        self.assertIn('"root-password":"[REDACTED]"', masked)
        self.assertIn('"user":"ada"', masked)

        d = r.redact_dict({"users": [{"username": "ada", "enc_password": "secret"}], "note": "hi MyPass!"})
        self.assertEqual(d["users"][0]["enc_password"], REDACTED)
        self.assertEqual(d["note"], f"hi {REDACTED}")

    def test_ipc_round_trip_and_errors(self) -> None:
        req = encode_request("probe", {"deep": True})
        self.assertTrue(req.endswith("\n"))
        cmd, payload = decode_request(req)
        self.assertEqual(cmd, "probe")
        self.assertEqual(payload, {"deep": True})

        with self.assertRaises(ProtocolError):
            encode_request("evil_cmd")
        with self.assertRaises(ProtocolError):
            decode_request('{"command":"rm_rf"}')
        with self.assertRaises(ProtocolError):
            decode_event('{"event":"stage","stage":"bad","percent":10}')

        for evt in (
            make_stage_event("base", 42, "Installing base"),
            make_log_event("hello world\n", "stdout"),
            make_result_event(True, {"done": True}),
        ):
            decoded = decode_event(encode_event(evt))
            self.assertEqual(decoded["event"], evt["event"])

    def test_helper_end_to_end_dry_run_and_creds_scrub(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            run_root = td_path / "runs"
            last_log = td_path / "last.log"
            perm_report = td_path / "perms.json"
            mock_install = td_path / "mock-02os-install"
            mock_install.write_text(
                "#!/usr/bin/env python3\n"
                "import json, os, stat, sys\n"
                "from pathlib import Path\n"
                "args = sys.argv[1:]\n"
                "cfg_p = Path(args[args.index('--config') + 1])\n"
                "cred_p = Path(args[args.index('--creds') + 1])\n"
                "assert '--dry-run' in args\n"
                "creds = json.loads(cred_p.read_text())\n"
                "report = {\n"
                "  'dir_mode': stat.S_IMODE(cfg_p.parent.stat().st_mode),\n"
                "  'cfg_mode': stat.S_IMODE(cfg_p.stat().st_mode),\n"
                "  'cred_mode': stat.S_IMODE(cred_p.stat().st_mode),\n"
                "  'has_enc_pw': creds['users'][0]['enc_password'].startswith('$6$'),\n"
                "  'has_luks_pw': 'encryption_password' in creds,\n"
                "  'dev_env': os.environ.get('O2OS_DEVELOPER', ''),\n"
                "  'cred_path': str(cred_p),\n"
                "}\n"
                f"Path({str(perm_report)!r}).write_text(json.dumps(report))\n"
                "# Deliberately echo a secret line to verify helper redacts stdout!\n"
                "print('MOCK_LEAK_CHECK', creds['encryption_password'], creds['users'][0]['enc_password'])\n"
                "print('dry-run ok')\n",
                encoding="utf-8",
            )
            mock_install.chmod(0o755)

            user_pw = "PlainUserSecret#77"
            luks_pw = "PlainLuksSecret#88"
            plan = _make_base_plan(
                target_disk="/dev/nvme0n1",
                mode="dual_boot",
                dual_boot_partition="/dev/nvme0n1p2",
                shrink_to_bytes=120 * GIB,
                shared_esp_path="/dev/nvme0n1p1",
                existing_os_detected=True,
                password=user_pw,
                encrypt_luks=True,
                luks_passphrase=luks_pw,
                install_developer_tools=True,
            )
            env = os.environ.copy()
            env.update({
                "O2OS_TEST_RUN_ROOT": str(run_root),
                "O2OS_TEST_INSTALL_BIN": str(mock_install),
                "O2OS_TEST_LAST_LOG": str(last_log),
                "O2OS_TEST_FAKE_PROBE": "1",
            })
            proc = subprocess.run(
                [sys.executable, str(HELPER_BIN), "--mode", "dry-run"],
                input=encode_request("install", {"plan": plan.to_dict(include_secrets=True)}),
                text=True,
                capture_output=True,
                env=env,
                timeout=30,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
            events = [decode_event(ln) for ln in proc.stdout.splitlines() if ln.strip()]
            self.assertEqual(events[-1]["event"], "result")
            self.assertTrue(events[-1]["ok"])
            self.assertEqual(events[-1]["data"]["bootloader_timeout"], 5)

            # Verify strict file permissions & developer flag
            rep = json.loads(perm_report.read_text())
            self.assertEqual(rep["dir_mode"], 0o700)
            self.assertEqual(rep["cfg_mode"], 0o600)
            self.assertEqual(rep["cred_mode"], 0o600)
            self.assertTrue(rep["has_enc_pw"])
            self.assertTrue(rep["has_luks_pw"])
            self.assertEqual(rep["dev_env"], "1")

            # Verify creds.json was removed after exit!
            self.assertFalse(Path(rep["cred_path"]).exists())

            # Verify zero secret leakage in stdout stream AND persisted log!
            saved_log = last_log.read_text(encoding="utf-8")
            for blob in (proc.stdout, saved_log):
                self.assertNotIn(user_pw, blob)
                self.assertNotIn(luks_pw, blob)
                self.assertNotIn("$6$", blob)
            self.assertIn(REDACTED, saved_log)

            # Verify validate_plan rejects live disk /dev/sda
            bad_plan = _make_base_plan(target_disk="/dev/sda")
            bad_proc = subprocess.run(
                [sys.executable, str(HELPER_BIN)],
                input=encode_request("validate_plan", {"plan": bad_plan.to_dict(include_secrets=True)}),
                text=True,
                capture_output=True,
                env=env,
                timeout=15,
            )
            self.assertEqual(bad_proc.returncode, 1)
            bad_evt = decode_event(bad_proc.stdout.strip().splitlines()[-1])
            self.assertFalse(bad_evt["ok"])
            self.assertIn("live", bad_evt["error"].lower())


class OOBETests(unittest.TestCase):
    def test_autostart_guards_and_atomic_marker(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg_dir = root / "config"
            fake_archiso = root / "archiso"

            # Neither exists -> should launch (not skip)
            self.assertFalse(oobe.should_skip_autostart(config_dir=cfg_dir, archiso_marker=fake_archiso))

            # Fake archiso exists -> MUST skip!
            fake_archiso.mkdir()
            self.assertTrue(oobe.should_skip_autostart(config_dir=cfg_dir, archiso_marker=fake_archiso))
            rc = oobe.main(["--autostart", "--config-dir", str(cfg_dir), "--archiso-marker", str(fake_archiso)])
            self.assertEqual(rc, 0)
            fake_archiso.rmdir()

            # Write atomic marker -> now MUST skip!
            dest = oobe.write_done_marker(cfg_dir)
            self.assertTrue(dest.is_file())
            self.assertEqual(dest, cfg_dir / "02os" / "oobe-done")
            data = json.loads(dest.read_text(encoding="utf-8"))
            self.assertIn("completed_at", data)
            self.assertTrue(oobe.should_skip_autostart(config_dir=cfg_dir, archiso_marker=fake_archiso))
            rc2 = oobe.main(["--autostart", "--config-dir", str(cfg_dir), "--archiso-marker", str(fake_archiso)])
            self.assertEqual(rc2, 0)

    def test_oobe_has_zero_third_party_os_brands_and_zero_installer_imports(self) -> None:
        forbidden_brands_ci = re.compile(
            r"\b(?:macos|mac\s*os|os\s*x|osx|ubuntu|apple|microsoft|fedora|"
            r"zorin|pop!_os|chromeos|chromebook|android|ios|debian|manjaro|linux\s*mint|win11|win10)\b",
            re.IGNORECASE,
        )
        # Capitalized OS brand 'Windows' must never appear (lowercase 'open windows' is a desktop noun).
        forbidden_windows_brand = re.compile(r"\bWindows\b")
        forbidden_installer = re.compile(
            r"\b(?:02os-setup|02os-setup-helper|archinstall|pkexec|parted|ntfsresize|cryptsetup)\b"
        )
        for path in (OOBE_BIN, OOBE_LIB / "__init__.py", OOBE_LIB / "oobe.py"):
            text = path.read_text(encoding="utf-8")
            m_brand = forbidden_brands_ci.search(text)
            if m_brand is not None:
                self.fail(f"Forbidden third-party OS brand {m_brand.group(0)!r} in {path}")
            m_win = forbidden_windows_brand.search(text)
            if m_win is not None:
                self.fail(f"Forbidden capitalized OS brand {m_win.group(0)!r} in {path}")
            m_inst = forbidden_installer.search(text)
            if m_inst is not None:
                self.fail(f"Forbidden installer reference {m_inst.group(0)!r} in {path}")

        self.assertEqual(oobe.VALID_THEMES, ("01", "02", "03"))
        self.assertEqual(oobe.BUTTON_LAYOUT_RIGHT, "appmenu:minimize,maximize,close")
        self.assertEqual(oobe.EXT_SNAP_LAYOUTS, "02-snap-layout@02os")

    def test_stock_gnome_welcome_tour_suppressed_in_dconf(self) -> None:
        dconf_file = REPO_ROOT / "profile/airootfs/etc/dconf/db/local.d/00-02os"
        text = dconf_file.read_text(encoding="utf-8")
        self.assertIn("welcome-dialog-last-shown-version='99.0'", text)

    def test_setup_autostart_guard_and_launcher_bits(self) -> None:
        import app as setup_app

        with tempfile.TemporaryDirectory() as td:
            missing = Path(td) / "no-archiso"
            present = Path(td) / "archiso"
            present.mkdir()
            self.assertTrue(setup_app.should_skip_autostart(missing))
            self.assertFalse(setup_app.should_skip_autostart(present))

        if not Path("/run/archiso").exists():
            proc = subprocess.run([str(SETUP_BIN), "--autostart", "--welcome"], timeout=10, check=False)
            self.assertEqual(proc.returncode, 0)

        for exe in (SETUP_BIN, OOBE_BIN, HELPER_BIN):
            mode = stat.S_IMODE(exe.stat().st_mode)
            self.assertTrue(mode & 0o111, f"Expected executable permission on {exe} (got {oct(mode)})")

    def test_ui_modules_import_and_data_valid(self) -> None:
        gi = importlib.import_module("gi")
        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        import data as setup_data
        import pages as setup_pages  # noqa: F401
        import widgets as setup_widgets  # noqa: F401

        self.assertGreaterEqual(len(setup_data.LOCALES), 25)
        self.assertGreaterEqual(len(setup_data.KEYBOARD_LAYOUTS), 20)
        self.assertIn("UTC", setup_data.load_timezones())
        self.assertEqual(len(setup_data.INSTALL_SLIDES), 4)
        # Ensure install highlight cards also have zero third-party OS brand names.
        slides_blob = json.dumps(setup_data.INSTALL_SLIDES)
        self.assertIsNone(re.search(r"\b(?:Windows|macOS|Ubuntu|Fedora|Apple|Microsoft)\b", slides_blob))


class StaticGtkAndPangoTests(unittest.TestCase):
    def _all_python_files(self) -> list[Path]:
        files = [SETUP_BIN, OOBE_BIN, HELPER_BIN]
        files.extend(sorted(SETUP_LIB.rglob("*.py")))
        files.extend(sorted(OOBE_LIB.rglob("*.py")))
        return files

    def test_python_syntax_all_files(self) -> None:
        files = self._all_python_files()
        self.assertGreaterEqual(len(files), 14)
        for path in files:
            self.assertTrue(path.is_file(), f"Missing file: {path}")
            py_compile.compile(str(path), doraise=True)

    def test_polkit_xml_and_desktop_files(self) -> None:
        tree = ET.parse(POLICY_FILE)
        root = tree.getroot()
        action = root.find("action")
        self.assertIsNotNone(action)
        self.assertEqual(action.attrib.get("id"), "xyz.o2os.setup.install")
        ann = {a.attrib.get("key"): (a.text or "").strip() for a in action.findall("annotate")}
        self.assertEqual(ann.get("org.freedesktop.policykit.exec.path"), "/usr/local/libexec/02os-setup-helper")

        for desktop, expected_exec in (
            (SETUP_AUTOSTART, "/usr/local/bin/02os-setup --autostart --welcome"),
            (OOBE_AUTOSTART, "/usr/local/bin/02os-oobe --autostart"),
        ):
            cfg = configparser.ConfigParser(interpolation=None)
            cfg.optionxform = str
            cfg.read(desktop, encoding="utf-8")
            entry = cfg["Desktop Entry"]
            self.assertEqual(entry["Exec"], expected_exec)
            self.assertEqual(entry["X-GNOME-Autostart-enabled"], "true")

    def test_gtk4_css_parses_with_zero_errors(self) -> None:
        gi = importlib.import_module("gi")
        gi.require_version("Gtk", "4.0")
        from gi.repository import Gtk

        for name, css_text in (
            ("theme.PORCELAIN_CSS", setup_theme.PORCELAIN_CSS),
            ("theme.OBSIDIAN_CSS", setup_theme.OBSIDIAN_CSS),
            ("theme.APP_CSS", setup_theme.APP_CSS),
            ("oobe.OOBE_PORCELAIN_CSS", oobe.OOBE_PORCELAIN_CSS),
            ("oobe.OOBE_OBSIDIAN_CSS", oobe.OOBE_OBSIDIAN_CSS),
            ("oobe.OOBE_CSS", oobe.OOBE_CSS),
        ):
            errors: list[str] = []
            provider = Gtk.CssProvider()
            provider.connect(
                "parsing-error",
                lambda _p, section, err, bucket=errors: bucket.append(
                    f"line {section.get_start_location().lines + 1}: {err.message}"
                ),
            )
            provider.load_from_string(css_text)
            self.assertEqual(errors, [], f"GTK4 CSS parsing errors in {name}: {errors}")

    def test_pango_markup_escaping_audit_across_ui(self) -> None:
        gi = importlib.import_module("gi")
        gi.require_version("Pango", "1.0")
        from gi.repository import GLib, Pango

        # Direct Adw constructors whose title/subtitle/description parse Pango markup by default.
        adw_markup_widgets = {
            "PreferencesGroup",
            "ActionRow",
            "ExpanderRow",
            "SwitchRow",
            "ComboRow",
            "EntryRow",
            "PasswordEntryRow",
            "SpinRow",
        }
        markup_keywords = {"title", "subtitle", "description"}
        ui_files = [
            SETUP_LIB / "widgets.py",
            SETUP_LIB / "pages.py",
            SETUP_LIB / "app.py",
            OOBE_LIB / "oobe.py",
        ]

        unwrapped: list[str] = []
        raw_texts: list[str] = []

        for path in ui_files:
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(path))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                func_name = ""
                if isinstance(node.func, ast.Attribute):
                    func_name = node.func.attr
                elif isinstance(node.func, ast.Name):
                    func_name = node.func.id

                # Collect strings passed to esc(...) or make_*(...) and validate with Pango.parse_markup.
                if func_name == "esc" and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                    raw_texts.append(node.args[0].value)
                elif func_name in ("make_group", "make_action_row", "make_switch_row", "make_expander_row", "make_combo_row"):
                    for arg in node.args[1:]:
                        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                            raw_texts.append(arg.value)
                    for kw in node.keywords:
                        if kw.arg in markup_keywords and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                            raw_texts.append(kw.value.value)

                # Enforce direct Adw.<Widget>(title=..., subtitle=..., description=...) uses esc(...).
                if func_name in adw_markup_widgets:
                    for kw in node.keywords:
                        if kw.arg in markup_keywords:
                            is_esc = (
                                isinstance(kw.value, ast.Call)
                                and isinstance(kw.value.func, ast.Name)
                                and kw.value.func.id == "esc"
                            )
                            if not is_esc:
                                unwrapped.append(f"{path.name}:{node.lineno} {func_name}({kw.arg}=...)")

                # Enforce set_title / set_subtitle / set_description on Adw rows use esc(...) when containing literal '&' or '<'.
                if func_name in ("set_title", "set_subtitle", "set_description") and node.args:
                    arg0 = node.args[0]
                    if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                        if any(ch in arg0.value for ch in ("&", "<", ">")):
                            unwrapped.append(f"{path.name}:{node.lineno} {func_name}({arg0.value!r})")

        self.assertEqual(unwrapped, [], f"Unescaped Pango markup arguments found: {unwrapped}")
        # Verify Pango.parse_markup accepts every collected title/subtitle after esc(), plus tricky samples.
        samples = raw_texts + [
            "Timezone & Network",
            "Disk & Encryption",
            "Account & System",
            "Review & Confirm",
            "Desktop & apps <beta> > 16 GiB",
        ]
        self.assertGreater(len(raw_texts), 15)
        for sample in samples:
            escaped = GLib.markup_escape_text(sample, -1)
            ok, _attrs, plain, _accel = Pango.parse_markup(escaped, -1, "\x00")
            self.assertTrue(ok, f"Pango failed to parse escaped text for {sample!r}")
            self.assertEqual(plain, sample)


if __name__ == "__main__":
    unittest.main(verbosity=2)
