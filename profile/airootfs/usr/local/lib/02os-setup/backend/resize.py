# SPDX-License-Identifier: GPL-3.0-only
"""Safe non-destructive partition shrinking and free-space partition creation."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Any, Callable

from .disks import GIB, MIB, PartitionInfo, format_bytes

MIN_OS_HEADROOM_BYTES = 10 * GIB
RECOMMENDED_ROOT_BYTES = 20 * GIB
MIN_ROOT_BYTES = 16 * GIB
FS_SAFETY_MARGIN_BYTES = 32 * MIB

LogCallback = Callable[[str, str], None]
Runner = Callable[..., subprocess.CompletedProcess[str]]

_DIRTY_NTFS_MARKERS = (
    "volume is scheduled for check",
    "volume is dirty",
    "windows is hibernated",
    "hibernated",
    "fast restart",
    "unclean",
    "run chkdsk",
    "please run chkdsk",
    "refusing to operate",
    "metadata kept in windows cache",
)


@dataclass
class ResizePreflightResult:
    """Outcome of a read-only shrink preflight check."""

    ok: bool
    dev_path: str
    fs_type: str
    current_bytes: int
    target_new_bytes: int
    min_fs_bytes: int | None = None
    min_safe_bytes: int | None = None
    max_safe_bytes: int | None = None
    freed_bytes: int = 0
    error: str = ""
    warnings: list[str] | None = None

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["warnings"] = list(self.warnings or [])
        return out


def _default_run(
    cmd: list[str],
    *,
    input_text: str | None = None,
    timeout: int = 120,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        input=input_text,
        text=True,
        capture_output=True,
        check=False,
        timeout=timeout,
    )


def parse_ntfsresize_min_bytes(output: str) -> tuple[int | None, str | None]:
    """Parse `ntfsresize --info --no-action` stdout/stderr -> (min_bytes, error)."""
    lower = output.lower()
    for marker in _DIRTY_NTFS_MARKERS:
        if marker in lower:
            return None, (
                "NTFS volume appears dirty or hibernated (Fast Startup). "
                "Boot into that OS, perform a full shutdown (disable Fast Startup) "
                "and run chkdsk before shrinking."
            )
    # Match: "You might resize at 54321098752 bytes or 54322 MB (freeing 145678 MB)."
    match = re.search(r"you might resize at\s+([0-9]+)\s+bytes", output, re.IGNORECASE)
    if match:
        return int(match.group(1)), None
    match_mb = re.search(r"minimum volume size\s*:\s*([0-9]+)\s*bytes", output, re.IGNORECASE)
    if match_mb:
        return int(match_mb.group(1)), None
    return None, "Unable to determine minimum safe NTFS size from ntfsresize output."


def parse_resize2fs_min_bytes(
    resize_output: str,
    dumpe2fs_output: str = "",
    default_block_size: int = 4096,
) -> int | None:
    """Parse `resize2fs -P` minimum block count multiplied by block size."""
    block_size = default_block_size
    bs_match = re.search(r"block size:\s*([0-9]+)", dumpe2fs_output, re.IGNORECASE)
    if bs_match:
        block_size = int(bs_match.group(1))
    min_match = re.search(r"estimated minimum size of the filesystem:\s*([0-9]+)", resize_output, re.IGNORECASE)
    if not min_match:
        return None
    return int(min_match.group(1)) * block_size


def parse_btrfs_used_bytes(output: str) -> int | None:
    """Parse `btrfs filesystem usage -b` used data/metadata bytes."""
    match = re.search(r"^\s*Used:\s*([0-9]+)\b", output, re.MULTILINE)
    if match:
        return int(match.group(1))
    total = 0
    found = False
    for m in re.finditer(r"Used:([0-9]+)", output):
        total += int(m.group(1))
        found = True
    return total if found else None


def _align_down_mib(num_bytes: int) -> int:
    return (num_bytes // MIB) * MIB


def _align_up_mib(num_bytes: int) -> int:
    return ((num_bytes + MIB - 1) // MIB) * MIB


def preflight_shrink(
    partition: PartitionInfo,
    target_new_bytes: int,
    *,
    runner: Runner = _default_run,
    which: Callable[[str], str | None] = shutil.which,
    allow_mounted: bool = False,
    min_freed_bytes: int = MIN_ROOT_BYTES,
) -> ResizePreflightResult:
    """Run strictly read-only checks verifying *partition* can be shrunk to *target_new_bytes*."""
    fs = (partition.fs_type or "").lower()
    warnings: list[str] = []
    min_freed = max(MIN_ROOT_BYTES, int(min_freed_bytes))

    def fail(msg: str, min_fs: int | None = None, min_safe: int | None = None) -> ResizePreflightResult:
        return ResizePreflightResult(
            ok=False,
            dev_path=partition.dev_path,
            fs_type=partition.fs_type or "unknown",
            current_bytes=partition.size_bytes,
            target_new_bytes=target_new_bytes,
            min_fs_bytes=min_fs,
            min_safe_bytes=min_safe,
            max_safe_bytes=max(0, partition.size_bytes - min_freed),
            freed_bytes=max(0, partition.size_bytes - target_new_bytes),
            error=msg,
            warnings=warnings,
        )

    if partition.is_live:
        return fail("Refusing to shrink a partition on the booted live ISO medium.")
    if partition.is_readonly:
        return fail("Refusing to shrink a read-only partition.")
    if partition.is_bitlocker or fs == "bitlocker":
        return fail(
            "BitLocker encryption detected. Disable or decrypt BitLocker before resizing."
        )
    if partition.is_luks or fs == "crypto_luks":
        return fail("Encrypted LUKS containers cannot be shrunk automatically.")
    if partition.is_esp:
        return fail("Refusing to shrink an EFI System Partition.")
    for mp in partition.mountpoints:
        if mp in ("/", "/boot", "/efi") or mp.startswith("/run/archiso"):
            return fail(f"Refusing to shrink protected system mount {mp}.")
    if partition.is_mounted and not allow_mounted:
        return fail(
            f"Partition {partition.dev_path} is currently mounted at "
            f"{', '.join(partition.mountpoints)}. Unmount it before shrinking."
        )
    if target_new_bytes >= partition.size_bytes:
        return fail("Target size must be smaller than the current partition size.")
    freed = partition.size_bytes - target_new_bytes
    if freed < min_freed:
        return fail(
            f"Shrinking would only free {format_bytes(freed)}; at least "
            f"{format_bytes(min_freed)} is required for 02_OS."
        )
    if freed < RECOMMENDED_ROOT_BYTES:
        warnings.append(
            f"Freed space ({format_bytes(freed)}) is below the recommended "
            f"{format_bytes(RECOMMENDED_ROOT_BYTES)}."
        )

    min_fs_bytes: int | None = None

    if fs == "ntfs":
        if not which("ntfsresize"):
            return fail("ntfsresize tool is not installed (requires ntfs-3g / ntfsprogs).")
        # NEVER pass --force! Fail safely on dirty or hibernated NTFS volumes.
        proc = runner(["ntfsresize", "--info", "--no-action", partition.dev_path], timeout=120)
        combined = f"{proc.stdout}\n{proc.stderr}"
        parsed_min, ntfs_err = parse_ntfsresize_min_bytes(combined)
        if ntfs_err:
            return fail(ntfs_err)
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip().splitlines()[-1:] or ["unknown error"]
            return fail(f"ntfsresize preflight failed (exit {proc.returncode}): {detail[0]}")
        min_fs_bytes = parsed_min

    elif fs in ("ext4", "ext3", "ext2"):
        for tool in ("e2fsck", "resize2fs"):
            if not which(tool):
                return fail(f"Required ext filesystem tool '{tool}' is not installed.")
        check = runner(["e2fsck", "-n", "-f", partition.dev_path], timeout=180)
        if check.returncode != 0:
            return fail(
                "Filesystem check (e2fsck -n) reported errors on "
                f"{partition.dev_path}. Repair it before shrinking."
            )
        dump_out = ""
        if which("dumpe2fs"):
            dump = runner(["dumpe2fs", "-h", partition.dev_path], timeout=30)
            if dump.returncode == 0:
                dump_out = dump.stdout
        rproc = runner(["resize2fs", "-P", partition.dev_path], timeout=120)
        if rproc.returncode != 0:
            return fail(f"resize2fs -P failed on {partition.dev_path}: {rproc.stderr.strip()}")
        min_fs_bytes = parse_resize2fs_min_bytes(rproc.stdout + "\n" + rproc.stderr, dump_out)
        if min_fs_bytes is None:
            return fail("Unable to parse minimum ext filesystem size from resize2fs -P.")

    elif fs == "btrfs":
        if not which("btrfs"):
            return fail("btrfs-progs is not installed.")
        if partition.mountpoints:
            uproc = runner(["btrfs", "filesystem", "usage", "-b", partition.mountpoints[0]], timeout=60)
            if uproc.returncode != 0:
                return fail(f"btrfs filesystem usage failed: {uproc.stderr.strip()}")
            used = parse_btrfs_used_bytes(uproc.stdout)
        else:
            if os.geteuid() != 0 and partition.used_bytes is not None:
                used = partition.used_bytes
            else:
                tmp_root = Path("/run/02os-setup/probe-mnt")
                tmp_root.mkdir(parents=True, exist_ok=True, mode=0o700)
                tmp_dir = Path(tempfile.mkdtemp(prefix="btrfs-preflight-", dir=str(tmp_root)))
                mounted = False
                try:
                    mproc = runner(["mount", "-o", "ro,nosuid,nodev,noexec", partition.dev_path, str(tmp_dir)], timeout=15)
                    if mproc.returncode != 0:
                        return fail(f"Unable to mount btrfs read-only for usage check: {mproc.stderr.strip()}")
                    mounted = True
                    uproc = runner(["btrfs", "filesystem", "usage", "-b", str(tmp_dir)], timeout=60)
                    if uproc.returncode != 0:
                        return fail(f"btrfs filesystem usage failed: {uproc.stderr.strip()}")
                    used = parse_btrfs_used_bytes(uproc.stdout)
                finally:
                    if mounted:
                        runner(["umount", str(tmp_dir)], timeout=15)
                    try:
                        tmp_dir.rmdir()
                    except OSError:
                        pass
        if used is None:
            return fail("Unable to determine used bytes on btrfs partition.")
        # Leave extra room for btrfs metadata chunk overhead.
        min_fs_bytes = int(used * 1.1) + 512 * MIB

    else:
        return fail(f"Filesystem '{partition.fs_type or 'unknown'}' does not support safe shrinking.")

    min_safe_bytes = _align_up_mib(min_fs_bytes + MIN_OS_HEADROOM_BYTES + FS_SAFETY_MARGIN_BYTES)
    max_safe_bytes = _align_down_mib(partition.size_bytes - min_freed)

    if min_safe_bytes > max_safe_bytes:
        return fail(
            f"Not enough free space inside {partition.dev_path} to keep "
            f"{format_bytes(MIN_OS_HEADROOM_BYTES)} headroom and free "
            f"{format_bytes(min_freed)} for 02_OS.",
            min_fs=min_fs_bytes,
            min_safe=min_safe_bytes,
        )

    if target_new_bytes < min_safe_bytes:
        return fail(
            f"Requested size ({format_bytes(target_new_bytes)}) violates the minimum safe size "
            f"of {format_bytes(min_safe_bytes)} (data + {format_bytes(MIN_OS_HEADROOM_BYTES)} headroom).",
            min_fs=min_fs_bytes,
            min_safe=min_safe_bytes,
        )

    return ResizePreflightResult(
        ok=True,
        dev_path=partition.dev_path,
        fs_type=fs,
        current_bytes=partition.size_bytes,
        target_new_bytes=target_new_bytes,
        min_fs_bytes=min_fs_bytes,
        min_safe_bytes=min_safe_bytes,
        max_safe_bytes=max_safe_bytes,
        freed_bytes=freed,
        warnings=warnings,
    )


def _unmount_safely(partition: PartitionInfo, emit_log: LogCallback, runner: Runner) -> None:
    for mp in partition.mountpoints:
        if mp in ("/", "/boot", "/efi") or mp.startswith("/run/archiso"):
            raise RuntimeError(f"Refusing to unmount protected mountpoint {mp}")
    for mp in reversed(partition.mountpoints):
        emit_log(f"Unmounting {partition.dev_path} from {mp}...", "stdout")
        proc = runner(["umount", mp], timeout=30)
        if proc.returncode != 0:
            raise RuntimeError(f"Failed to unmount {mp}: {proc.stderr.strip()}")


def execute_shrink(
    partition: PartitionInfo,
    new_size_bytes: int,
    emit_log: LogCallback,
    *,
    runner: Runner = _default_run,
    which: Callable[[str], str | None] = shutil.which,
    min_freed_bytes: int = MIN_ROOT_BYTES,
) -> tuple[int, int]:
    """Shrink *partition* filesystem and partition table entry to *new_size_bytes*.

    Leaves a 32 MiB filesystem safety margin during `parted resizepart`, runs
    `udevadm settle`, and expands the filesystem cleanly back to the exact
    new partition boundary (for ext2/3/4 and ntfs).

    Returns `(new_start_bytes_of_free_space, freed_bytes)`.
    """
    aligned_new_bytes = _align_down_mib(new_size_bytes)
    if partition.is_mounted:
        _unmount_safely(partition, emit_log, runner)
        partition = PartitionInfo(**{**partition.to_dict(), "mountpoints": []})

    preflight = preflight_shrink(
        partition,
        aligned_new_bytes,
        runner=runner,
        which=which,
        min_freed_bytes=min_freed_bytes,
    )
    if not preflight.ok:
        raise RuntimeError(f"Resize preflight refused: {preflight.error}")

    if not which("parted"):
        raise RuntimeError("parted is required to update the partition table.")

    fs = (partition.fs_type or "").lower()
    # Shrink filesystem slightly smaller than the final partition end to avoid off-by-sector truncation.
    fs_target_bytes = aligned_new_bytes - FS_SAFETY_MARGIN_BYTES
    if preflight.min_fs_bytes and fs_target_bytes <= preflight.min_fs_bytes:
        raise RuntimeError("Safety margin leaves insufficient room above minimum filesystem size.")

    new_end_bytes = partition.start_bytes + aligned_new_bytes - 1
    fs_target_mib = fs_target_bytes // MIB

    emit_log(
        f"Shrinking {fs} filesystem on {partition.dev_path} to {format_bytes(fs_target_bytes)} "
        f"(with 32 MiB safety margin)...",
        "stdout",
    )

    if fs == "ntfs":
        # Dry-run exact target size first, still WITHOUT --force.
        dry = runner(
            ["ntfsresize", "--no-action", "--size", str(fs_target_bytes), partition.dev_path],
            timeout=180,
        )
        if dry.returncode != 0:
            raise RuntimeError(f"ntfsresize simulation failed: {dry.stderr.strip() or dry.stdout.strip()}")
        real = runner(
            ["ntfsresize", "--size", str(fs_target_bytes), partition.dev_path],
            input_text="y\n",
            timeout=1800,
        )
        if real.returncode != 0:
            raise RuntimeError(f"ntfsresize failed: {real.stderr.strip() or real.stdout.strip()}")

    elif fs in ("ext4", "ext3", "ext2"):
        emit_log(f"Running e2fsck -f -p on {partition.dev_path}...", "stdout")
        chk = runner(["e2fsck", "-f", "-p", partition.dev_path], timeout=600)
        if chk.returncode not in (0, 1):
            raise RuntimeError(f"e2fsck failed (exit {chk.returncode}): {chk.stderr.strip()}")
        res = runner(["resize2fs", partition.dev_path, f"{fs_target_mib}M"], timeout=1800)
        if res.returncode != 0:
            raise RuntimeError(f"resize2fs shrink failed: {res.stderr.strip()}")

    elif fs == "btrfs":
        tmp_root = Path("/run/02os-setup/probe-mnt")
        tmp_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp_dir = Path(tempfile.mkdtemp(prefix="btrfs-resize-", dir=str(tmp_root)))
        mounted = False
        try:
            mproc = runner(["mount", partition.dev_path, str(tmp_dir)], timeout=30)
            if mproc.returncode != 0:
                raise RuntimeError(f"Failed to mount btrfs for online shrink: {mproc.stderr.strip()}")
            mounted = True
            rproc = runner(
                ["btrfs", "filesystem", "resize", f"{fs_target_mib}M", str(tmp_dir)],
                timeout=1800,
            )
            if rproc.returncode != 0:
                raise RuntimeError(f"btrfs filesystem resize failed: {rproc.stderr.strip()}")
            runner(["sync"], timeout=60)
        finally:
            if mounted:
                uproc = runner(["umount", str(tmp_dir)], timeout=60)
                if uproc.returncode != 0:
                    raise RuntimeError(f"Failed to unmount btrfs after shrink: {uproc.stderr.strip()}")
            try:
                tmp_dir.rmdir()
            except OSError:
                pass
    else:
        raise RuntimeError(f"Unsupported shrink filesystem: {fs}")

    emit_log(
        f"Updating partition {partition.partn} on {partition.parent_disk} end to {new_end_bytes}B...",
        "stdout",
    )
    part_cmd = [
        "parted",
        "---pretend-input-tty",
        partition.parent_disk,
        "unit",
        "B",
        "resizepart",
        str(partition.partn),
        f"{new_end_bytes}B",
    ]
    pproc = runner(part_cmd, input_text="Yes\n", timeout=60)
    if pproc.returncode != 0:
        raise RuntimeError(f"parted resizepart failed: {pproc.stderr.strip() or pproc.stdout.strip()}")

    if which("udevadm"):
        runner(["udevadm", "settle"], timeout=30)

    # Expand the filesystem back cleanly to occupy the exact new partition size (removes the 32 MiB gap).
    emit_log(f"Expanding {fs} filesystem on {partition.dev_path} to match new partition size...", "stdout")
    if fs == "ntfs":
        exp = runner(["ntfsresize", partition.dev_path], input_text="y\n", timeout=600)
        if exp.returncode != 0:
            emit_log(
                f"Warning: post-shrink ntfsresize expand returned {exp.returncode}: {exp.stderr.strip()}",
                "stderr",
            )
    elif fs in ("ext4", "ext3", "ext2"):
        exp = runner(["resize2fs", partition.dev_path], timeout=600)
        if exp.returncode != 0:
            emit_log(
                f"Warning: post-shrink resize2fs expand returned {exp.returncode}: {exp.stderr.strip()}",
                "stderr",
            )
    elif fs == "btrfs":
        tmp_root = Path("/run/02os-setup/probe-mnt")
        tmp_dir = Path(tempfile.mkdtemp(prefix="btrfs-grow-", dir=str(tmp_root)))
        mounted = False
        try:
            mproc = runner(["mount", partition.dev_path, str(tmp_dir)], timeout=30)
            if mproc.returncode == 0:
                mounted = True
                runner(["btrfs", "filesystem", "resize", "max", str(tmp_dir)], timeout=300)
        finally:
            if mounted:
                runner(["umount", str(tmp_dir)], timeout=30)
            try:
                tmp_dir.rmdir()
            except OSError:
                pass

    free_start = _align_up_mib(partition.start_bytes + aligned_new_bytes)
    freed = max(0, (partition.start_bytes + partition.size_bytes) - free_start)
    emit_log(
        f"Shrink completed cleanly: freed {format_bytes(freed)} starting at {free_start // MIB} MiB.",
        "stdout",
    )
    return free_start, freed


def parse_parted_free_regions(output: str) -> list[tuple[int, int]]:
    """Parse `parted -sm <disk> unit B print free` -> list of `(start_bytes, size_bytes)` free gaps.

    Aligned to exact inclusive byte bounds reported by GNU parted (`1:startB:endB:sizeB:free;`).
    """
    regions: list[tuple[int, int]] = []
    for raw in output.splitlines():
        line = raw.strip().rstrip(";")
        if not line or line == "BYT":
            continue
        cols = line.split(":")
        if len(cols) < 5:
            continue
        if cols[4].strip().lower() != "free":
            continue
        start_s = cols[1].strip().rstrip("Bb")
        end_s = cols[2].strip().rstrip("Bb")
        size_s = cols[3].strip().rstrip("Bb")
        try:
            start_b = int(start_s)
            end_b = int(end_s)
            size_b = int(size_s) if size_s.isdigit() else max(0, end_b - start_b + 1)
        except ValueError:
            continue
        if size_b > 0 and end_b >= start_b:
            regions.append((start_b, size_b))
    return regions


def find_post_shrink_free_space(
    disk_path: str,
    min_start_bytes: int,
    min_size_bytes: int = MIN_ROOT_BYTES,
    *,
    runner: Runner = _default_run,
    which: Callable[[str], str | None] = shutil.which,
) -> tuple[int, int] | None:
    """Re-read actual post-shrink free space from `parted -sm <disk> unit B print free`.

    Returns `(aligned_start_bytes, aligned_size_bytes)` aligned strictly INSIDE the
    kernel/parted free gap (1 MiB aligned) so the created root partition can NEVER
    overlap the shrunk partition by even a single sector.
    """
    if not which("parted"):
        return None
    proc = runner(["parted", "-sm", disk_path, "unit", "B", "print", "free"], timeout=30)
    if proc.returncode != 0:
        return None
    candidates: list[tuple[int, int]] = []
    for raw_start, raw_size in parse_parted_free_regions(proc.stdout):
        raw_end_excl = raw_start + raw_size
        # Stay at or after min_start_bytes (and >= 1 MiB) and strictly <= raw_end_excl.
        aligned_start = _align_up_mib(max(raw_start, min_start_bytes, 1 * MIB))
        # Leave 1 MiB safety clearance if ending flush at the disk tail.
        aligned_end_excl = _align_down_mib(raw_end_excl)
        aligned_size = aligned_end_excl - aligned_start
        if aligned_size >= min_size_bytes:
            candidates.append((aligned_start, aligned_size))
    if not candidates:
        return None
    # Prefer the free region starting closest to the shrunk partition's end.
    candidates.sort(key=lambda pair: (pair[0], -pair[1]))
    return candidates[0]


def create_partition_in_free_space(
    disk_path: str,
    start_bytes: int,
    size_bytes: int,
    fs_type: str = "ext4",
    emit_log: LogCallback | None = None,
    *,
    runner: Runner = _default_run,
    which: Callable[[str], str | None] = shutil.which,
) -> tuple[int, int]:
    """Create a primary partition inside an unallocated region using `parted -s`."""
    if not which("parted"):
        raise RuntimeError("parted is required to create partitions.")
    aligned_start = _align_up_mib(start_bytes)
    aligned_end = _align_down_mib(start_bytes + size_bytes) - 1
    if aligned_end <= aligned_start:
        raise RuntimeError("Invalid free-space bounds for new partition.")
    parted_fs = "btrfs" if fs_type == "btrfs" else "ext4"
    if emit_log:
        emit_log(
            f"Creating {parted_fs} partition on {disk_path} "
            f"({aligned_start // MIB} MiB .. {(aligned_end + 1) // MIB} MiB)...",
            "stdout",
        )
    proc = runner(
        [
            "parted",
            "-s",
            "--align",
            "optimal",
            disk_path,
            "unit",
            "B",
            "mkpart",
            "primary",
            parted_fs,
            f"{aligned_start}B",
            f"{aligned_end}B",
        ],
        timeout=60,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"parted mkpart failed: {proc.stderr.strip() or proc.stdout.strip()}")
    if which("udevadm"):
        runner(["udevadm", "settle"], timeout=30)
    return aligned_start, (aligned_end + 1) - aligned_start
