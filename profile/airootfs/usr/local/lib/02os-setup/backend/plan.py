# SPDX-License-Identifier: GPL-3.0-only
"""InstallPlan validation, password hashing, review summaries, and archinstall 4.5 generation."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import re
import secrets
import shutil
import subprocess
from typing import Any, Callable
import uuid

from .disks import (
    GIB,
    MIB,
    MIN_SHARED_ESP_TOTAL_BYTES,
    XBOOTLDR_SIZE_MIB,
    DiskInfo,
    HostProbe,
    PartitionInfo,
    format_bytes,
)
from .resize import MIN_OS_HEADROOM_BYTES, MIN_ROOT_BYTES

ARCHINSTALL_VERSION = "4.5"
DEFAULT_ESP_SIZE_MIB = 1024
BIOS_BOOT_SIZE_MIB = 1024
BIOS_GRUB_SIZE_MIB = 2
MIN_MANUAL_ESP_MIB = 256
MIN_MANUAL_ROOT_MIB = 16 * 1024
MIN_PASSWORD_LEN = 4
MIN_LUKS_PASSPHRASE_LEN = 8
MIN_DUAL_BOOT_BATTERY_PCT = 25

ARCHINSTALL_GFX_ALL_OPEN = "All open-source"
ARCHINSTALL_GFX_NVIDIA_OPEN = "Nvidia (open kernel module for newer GPUs, Turing+)"

VALID_MODES = frozenset({"erase", "dual_boot", "replace", "manual"})
VALID_FILESYSTEMS = frozenset({"ext4", "btrfs"})
VALID_MANUAL_ACTIONS = frozenset({"create", "keep", "format", "delete"})
VALID_MANUAL_FS = frozenset({"ext4", "btrfs", "fat32", "xfs", "linux-swap", ""})
VALID_ESP_STRATEGIES = frozenset({"auto", "shared_boot", "xbootldr", "dedicated_esp"})
VALID_GFX_DRIVERS = frozenset({"auto", "open_source", "nvidia_open"})

USERNAME_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
HOSTNAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")

RESERVED_USERNAMES = frozenset({
    "root",
    "live",
    "nobody",
    "daemon",
    "bin",
    "sys",
    "sync",
    "games",
    "man",
    "lp",
    "mail",
    "news",
    "uucp",
    "proxy",
    "www-data",
    "backup",
    "list",
    "irc",
    "gnats",
    "gdm",
    "greeter",
    "dbus",
    "polkitd",
    "avahi",
    "colord",
    "geoclue",
    "nm-openvpn",
    "pipewire",
    "rtkit",
    "tss",
    "uuidd",
    "adm",
    "wheel",
    "sudo",
    "ftp",
    "http",
    "git",
})

_CRYPT_B64 = "./0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


@dataclass
class ValidationIssue:
    """Validation error or advisory warning for an InstallPlan."""

    field: str
    severity: str  # "error" | "warning"
    message: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ActionSummary:
    """Human-readable action item shown on the Review & Confirm page."""

    badge: str  # "DESTRUCTIVE" | "RESIZE" | "KEEP" | "ENCRYPT" | "CREATE" | "BOOT" | "INFO"
    severity: str  # "info" | "caution" | "destructive"
    target: str
    description: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ManualPartitionSpec:
    """User-authored partition edit for manual partitioning mode."""

    action: str  # "create" | "keep" | "format" | "delete"
    dev_path: str | None = None
    start_mib: int = 1
    size_mib: int = 1024
    start_bytes: int | None = None
    size_bytes: int | None = None
    fs_type: str | None = "ext4"
    mountpoint: str | None = None
    flags: list[str] = field(default_factory=list)
    encrypt: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ManualPartitionSpec":
        return cls(
            action=str(data.get("action", "keep")),
            dev_path=data.get("dev_path"),
            start_mib=int(data.get("start_mib", 0)),
            size_mib=int(data.get("size_mib", 0)),
            start_bytes=data.get("start_bytes"),
            size_bytes=data.get("size_bytes"),
            fs_type=data.get("fs_type"),
            mountpoint=data.get("mountpoint") or None,
            flags=list(data.get("flags") or []),
            encrypt=bool(data.get("encrypt", False)),
        )


@dataclass
class InstallPlan:
    """Complete installation specification shared between GUI and root helper."""

    mode: str = "erase"  # "erase" | "dual_boot" | "replace" | "manual"
    target_disk: str = ""
    target_disk_size_bytes: int = 0
    sector_size: int = 512
    filesystem: str = "ext4"  # "ext4" | "btrfs"
    encrypt_luks: bool = False
    luks_passphrase: str = ""

    # Dual-boot fields
    dual_boot_partition: str | None = None
    shrink_to_bytes: int | None = None
    use_free_space: bool = False
    free_space_start_bytes: int | None = None
    free_space_size_bytes: int | None = None
    shared_esp_path: str | None = None
    shared_esp_start_bytes: int | None = None
    shared_esp_size_bytes: int | None = None
    dual_boot_esp_strategy: str = "auto"  # "auto" | "shared_boot" | "xbootldr" | "dedicated_esp"

    # Replace-partition fields
    replace_partition: str | None = None
    replace_partition_start_bytes: int | None = None
    replace_partition_size_bytes: int | None = None

    # Manual partitioning entries
    manual_partitions: list[ManualPartitionSpec] = field(default_factory=list)

    # Locale, keyboard, timezone
    locale: str = "en_US.UTF-8"
    keyboard_layout: str = "us"
    keyboard_variant: str = ""
    timezone: str = "UTC"

    # System & account
    hostname: str = "02os"
    full_name: str = ""
    username: str = ""
    password: str = ""
    is_admin: bool = True
    install_developer_tools: bool = False
    gfx_driver: str = "auto"  # "auto" | "open_source" | "nvidia_open"

    # Host / bootloader context
    firmware: str = "uefi"  # "uefi" | "bios"
    existing_os_detected: bool = False
    mirror_urls: list[str] = field(default_factory=list)
    bootloader_timeout: int | None = None

    def resolved_bootloader_timeout(self) -> int:
        if self.bootloader_timeout is not None:
            return max(0, int(self.bootloader_timeout))
        if self.mode == "dual_boot":
            return 5
        if self.mode in ("replace", "manual") and self.existing_os_detected:
            return 5
        return 0

    def __repr__(self) -> str:
        """Never expose plaintext credentials in repr() or tracebacks."""
        return (
            f"InstallPlan(mode={self.mode!r}, target_disk={self.target_disk!r}, "
            f"filesystem={self.filesystem!r}, encrypt_luks={self.encrypt_luks!r}, "
            f"luks_passphrase='[REDACTED]' if {bool(self.luks_passphrase)} else '', "
            f"username={self.username!r}, password='[REDACTED]' if {bool(self.password)} else '', "
            f"hostname={self.hostname!r}, firmware={self.firmware!r})"
        )

    def to_dict(self, include_secrets: bool = True) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "target_disk": self.target_disk,
            "target_disk_size_bytes": self.target_disk_size_bytes,
            "sector_size": self.sector_size,
            "filesystem": self.filesystem,
            "encrypt_luks": self.encrypt_luks,
            "luks_passphrase": self.luks_passphrase if include_secrets else "[REDACTED]",
            "dual_boot_partition": self.dual_boot_partition,
            "shrink_to_bytes": self.shrink_to_bytes,
            "use_free_space": self.use_free_space,
            "free_space_start_bytes": self.free_space_start_bytes,
            "free_space_size_bytes": self.free_space_size_bytes,
            "shared_esp_path": self.shared_esp_path,
            "shared_esp_start_bytes": self.shared_esp_start_bytes,
            "shared_esp_size_bytes": self.shared_esp_size_bytes,
            "dual_boot_esp_strategy": self.dual_boot_esp_strategy,
            "replace_partition": self.replace_partition,
            "replace_partition_start_bytes": self.replace_partition_start_bytes,
            "replace_partition_size_bytes": self.replace_partition_size_bytes,
            "manual_partitions": [m.to_dict() for m in self.manual_partitions],
            "locale": self.locale,
            "keyboard_layout": self.keyboard_layout,
            "keyboard_variant": self.keyboard_variant,
            "timezone": self.timezone,
            "hostname": self.hostname,
            "full_name": self.full_name,
            "username": self.username,
            "password": self.password if include_secrets else "[REDACTED]",
            "is_admin": self.is_admin,
            "install_developer_tools": self.install_developer_tools,
            "gfx_driver": self.gfx_driver,
            "firmware": self.firmware,
            "existing_os_detected": self.existing_os_detected,
            "mirror_urls": list(self.mirror_urls),
            "bootloader_timeout": self.bootloader_timeout,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "InstallPlan":
        return cls(
            mode=str(data.get("mode", "erase")),
            target_disk=str(data.get("target_disk", "")),
            target_disk_size_bytes=int(data.get("target_disk_size_bytes", 0)),
            sector_size=int(data.get("sector_size", 512)) or 512,
            filesystem=str(data.get("filesystem", "ext4")),
            encrypt_luks=bool(data.get("encrypt_luks", False)),
            luks_passphrase=str(data.get("luks_passphrase", "")),
            dual_boot_partition=data.get("dual_boot_partition"),
            shrink_to_bytes=data.get("shrink_to_bytes"),
            use_free_space=bool(data.get("use_free_space", False)),
            free_space_start_bytes=data.get("free_space_start_bytes"),
            free_space_size_bytes=data.get("free_space_size_bytes"),
            shared_esp_path=data.get("shared_esp_path"),
            shared_esp_start_bytes=data.get("shared_esp_start_bytes"),
            shared_esp_size_bytes=data.get("shared_esp_size_bytes"),
            dual_boot_esp_strategy=str(data.get("dual_boot_esp_strategy", "auto")),
            replace_partition=data.get("replace_partition"),
            replace_partition_start_bytes=data.get("replace_partition_start_bytes"),
            replace_partition_size_bytes=data.get("replace_partition_size_bytes"),
            manual_partitions=[
                ManualPartitionSpec.from_dict(m) for m in (data.get("manual_partitions") or [])
            ],
            locale=str(data.get("locale", "en_US.UTF-8")),
            keyboard_layout=str(data.get("keyboard_layout", "us")),
            keyboard_variant=str(data.get("keyboard_variant", "")),
            timezone=str(data.get("timezone", "UTC")),
            hostname=str(data.get("hostname", "02os")),
            full_name=str(data.get("full_name", "")),
            username=str(data.get("username", "")),
            password=str(data.get("password", "")),
            is_admin=bool(data.get("is_admin", True)),
            install_developer_tools=bool(data.get("install_developer_tools", False)),
            gfx_driver=str(data.get("gfx_driver", "auto")),
            firmware=str(data.get("firmware", "uefi")),
            existing_os_detected=bool(data.get("existing_os_detected", False)),
            mirror_urls=[str(u) for u in (data.get("mirror_urls") or []) if u],
            bootloader_timeout=data.get("bootloader_timeout"),
        )


def _sha512_crypt_b64(b2: int, b1: int, b0: int, n: int) -> str:
    w = (b2 << 16) | (b1 << 8) | b0
    out = []
    for _ in range(n):
        out.append(_CRYPT_B64[w & 0x3F])
        w >>= 6
    return "".join(out)


def sha512_crypt_pure(plaintext: str, salt: str | None = None, rounds: int = 5000) -> str:
    """Pure-Python SHA-512 crypt (`$6$`) implementation per Ulrich Drepper's spec.

    Used only as a fallback when neither `openssl` nor `mkpasswd` is installed
    (Python 3.13+ removed the stdlib `crypt` module).
    """
    if "\x00" in plaintext or "\n" in plaintext or "\r" in plaintext:
        raise ValueError("Password cannot contain NUL or newline characters.")
    if salt is None:
        salt = "".join(secrets.choice(_CRYPT_B64) for _ in range(16))
    salt = salt[:16]
    explicit_rounds = rounds != 5000
    rounds = max(1000, min(999_999_999, int(rounds)))

    key_b = plaintext.encode("utf-8")
    salt_b = salt.encode("ascii")
    key_len = len(key_b)
    salt_len = len(salt_b)

    def _repeat(digest: bytes, length: int) -> bytes:
        q, r = divmod(length, len(digest))
        return digest * q + digest[:r]

    alt = hashlib.sha512(key_b + salt_b + key_b).digest()
    a_ctx = hashlib.sha512(key_b + salt_b + _repeat(alt, key_len))
    cnt = key_len
    while cnt > 0:
        a_ctx.update(alt if (cnt & 1) else key_b)
        cnt >>= 1
    digest_a = a_ctx.digest()

    dp_ctx = hashlib.sha512()
    for _ in range(key_len):
        dp_ctx.update(key_b)
    p_bytes = _repeat(dp_ctx.digest(), key_len)

    ds_ctx = hashlib.sha512()
    for _ in range(16 + digest_a[0]):
        ds_ctx.update(salt_b)
    s_bytes = _repeat(ds_ctx.digest(), salt_len)

    c = digest_a
    for i in range(rounds):
        ctx = hashlib.sha512()
        ctx.update(p_bytes if (i & 1) else c)
        if i % 3:
            ctx.update(s_bytes)
        if i % 7:
            ctx.update(p_bytes)
        ctx.update(c if (i & 1) else p_bytes)
        c = ctx.digest()

    order = (
        (0, 21, 42, 4), (22, 43, 1, 4), (44, 2, 23, 4), (3, 24, 45, 4),
        (25, 46, 4, 4), (47, 5, 26, 4), (6, 27, 48, 4), (28, 49, 7, 4),
        (50, 8, 29, 4), (9, 30, 51, 4), (31, 52, 10, 4), (53, 11, 32, 4),
        (12, 33, 54, 4), (34, 55, 13, 4), (56, 14, 35, 4), (15, 36, 57, 4),
        (37, 58, 16, 4), (59, 17, 38, 4), (18, 39, 60, 4), (40, 61, 19, 4),
        (62, 20, 41, 4),
    )
    encoded = "".join(_sha512_crypt_b64(c[i], c[j], c[k], n) for i, j, k, n in order)
    encoded += _sha512_crypt_b64(0, 0, c[63], 2)

    prefix = f"$6$rounds={rounds}${salt}$" if explicit_rounds else f"$6${salt}$"
    return prefix + encoded


def hash_password_sha512(plaintext: str) -> str:
    """Hash *plaintext* into a `$6$...` SHA-512 crypt string without passing it in argv."""
    if not plaintext:
        raise ValueError("Password cannot be empty.")
    if "\x00" in plaintext or "\n" in plaintext or "\r" in plaintext:
        raise ValueError("Password cannot contain NUL or newline characters.")

    if shutil.which("openssl"):
        proc = subprocess.run(
            ["openssl", "passwd", "-6", "-stdin"],
            input=plaintext + "\n",
            text=True,
            capture_output=True,
            check=False,
            timeout=15,
        )
        hashed = proc.stdout.strip()
        if proc.returncode == 0 and hashed.startswith("$6$"):
            return hashed

    if shutil.which("mkpasswd"):
        proc = subprocess.run(
            ["mkpasswd", "--method=sha-512", "--stdin"],
            input=plaintext + "\n",
            text=True,
            capture_output=True,
            check=False,
            timeout=15,
        )
        hashed = proc.stdout.strip()
        if proc.returncode == 0 and hashed.startswith("$6$"):
            return hashed

    return sha512_crypt_pure(plaintext)


def score_password_strength(password: str) -> tuple[float, str, str]:
    """Return `(fraction 0..1, label, css_class)` estimating password strength."""
    if not password:
        return 0.0, "", "strength-empty"
    score = 0
    if len(password) >= 6:
        score += 1
    if len(password) >= 10:
        score += 1
    if len(password) >= 14:
        score += 1
    classes = sum(
        bool(re.search(pat, password))
        for pat in (r"[a-z]", r"[A-Z]", r"[0-9]", r"[^A-Za-z0-9]")
    )
    score += max(0, classes - 1)
    unique_ratio = len(set(password)) / max(1, len(password))
    if unique_ratio < 0.4 and len(password) < 12:
        score = max(1, score - 1)
    if score <= 1:
        return 0.25, "Weak", "strength-weak"
    if score == 2:
        return 0.5, "Fair", "strength-fair"
    if score in (3, 4):
        return 0.78, "Good", "strength-good"
    return 1.0, "Strong", "strength-strong"


def suggest_username(full_name: str) -> str:
    """Derive a valid POSIX username suggestion from a user's full name."""
    cleaned = full_name.strip().lower()
    if not cleaned:
        return ""
    first = cleaned.split()[0]
    slug = re.sub(r"[^a-z0-9_-]+", "", first)
    slug = re.sub(r"^[^a-z_]+", "", slug)[:32]
    if slug in RESERVED_USERNAMES or slug.startswith("systemd-"):
        return f"{slug[:27]}-user" if slug else ""
    return slug


def validate_username(username: str) -> str | None:
    """Return an error message if *username* is invalid, else None."""
    if not username:
        return "Username is required."
    if not USERNAME_RE.fullmatch(username):
        return "Use lowercase letters, numbers, '-' or '_', starting with a letter or '_' (max 32 chars)."
    if username in RESERVED_USERNAMES or username.startswith("systemd-"):
        return f"Username '{username}' is reserved by the system."
    return None


def validate_hostname(hostname: str) -> str | None:
    """Return an error message if *hostname* violates RFC 1123, else None."""
    if not hostname:
        return "Computer name (hostname) is required."
    if len(hostname) > 63:
        return "Hostname must be 63 characters or fewer."
    if not HOSTNAME_RE.fullmatch(hostname):
        return "Use lowercase letters, numbers, and hyphens (cannot start or end with a hyphen)."
    return None


def _is_live_path(path: str | None, probe: HostProbe) -> bool:
    if not path:
        return False
    live_set = set(probe.live_devices)
    if path in live_set:
        return True
    for disk in probe.excluded_disks:
        if disk.is_live and (disk.dev_path == path or any(p.dev_path == path for p in disk.partitions)):
            return True
    part = probe.find_partition(path)
    if part is not None and part.is_live:
        return True
    return False


def resolve_dual_boot_esp_strategy(
    plan: InstallPlan,
    host_probe: HostProbe | None = None,
) -> str:
    """Resolve the UEFI dual-boot ESP strategy: 'shared_boot', 'xbootldr', or 'dedicated_esp'.

    Returns 'bios' when firmware is BIOS.
    When an existing Windows/Linux ESP is smaller than 450 MiB (such as Windows'
    stock 100 MiB or 260 MiB ESP) or has less than 300 MiB free, automatically
    selects 'xbootldr' (mount existing ESP at /efi untouched + create a 1024 MiB
    FAT32 XBOOTLDR partition at /boot for 02_OS kernels and initramfs).
    """
    if plan.firmware != "uefi":
        return "bios"
    if plan.dual_boot_esp_strategy in ("shared_boot", "xbootldr", "dedicated_esp"):
        return plan.dual_boot_esp_strategy
    disk = host_probe.find_disk(plan.target_disk) if host_probe else None
    esp = _resolve_shared_esp(plan, disk)
    if esp is not None:
        return "shared_boot" if esp.esp_has_room_for_kernels else "xbootldr"
    if plan.shared_esp_size_bytes is not None and plan.shared_esp_size_bytes < MIN_SHARED_ESP_TOTAL_BYTES:
        return "xbootldr"
    return "shared_boot"


def dual_boot_needs_extra_boot_partition(
    plan: InstallPlan,
    host_probe: HostProbe | None = None,
) -> bool:
    """True when dual-boot allocates a new 1024 MiB /boot partition inside freed space."""
    if plan.mode != "dual_boot":
        return False
    if plan.firmware == "uefi":
        return resolve_dual_boot_esp_strategy(plan, host_probe) in ("xbootldr", "dedicated_esp")
    disk = host_probe.find_disk(plan.target_disk) if host_probe else None
    if (
        disk is not None
        and disk.pttype == "dos"
        and len(disk.partitions) >= 3
        and not plan.encrypt_luks
        and plan.filesystem == "ext4"
    ):
        return False
    return True


def dual_boot_min_required_bytes(
    plan: InstallPlan,
    host_probe: HostProbe | None = None,
) -> int:
    """Minimum free/freed bytes required for dual-boot (16 GiB, or 17 GiB with XBOOTLDR/BIOS /boot)."""
    extra = XBOOTLDR_SIZE_MIB * MIB if dual_boot_needs_extra_boot_partition(plan, host_probe) else 0
    return MIN_ROOT_BYTES + extra


def resolve_gfx_driver(
    plan: InstallPlan,
    host_probe: HostProbe | None = None,
) -> str:
    """Resolve the archinstall 4.5 `gfx_driver` string for *plan* and *host_probe*."""
    choice = (plan.gfx_driver or "auto").strip().lower()
    if choice == "nvidia_open":
        return ARCHINSTALL_GFX_NVIDIA_OPEN
    if choice == "open_source":
        return ARCHINSTALL_GFX_ALL_OPEN
    if host_probe is not None and host_probe.nvidia_turing_plus:
        return ARCHINSTALL_GFX_NVIDIA_OPEN
    return ARCHINSTALL_GFX_ALL_OPEN


def plan_uses_nvidia_open(
    plan: InstallPlan,
    host_probe: HostProbe | None = None,
) -> bool:
    """True when the resolved graphics driver uses NVIDIA's open kernel module."""
    return resolve_gfx_driver(plan, host_probe) == ARCHINSTALL_GFX_NVIDIA_OPEN


def validate_plan(
    plan: InstallPlan,
    host_probe: HostProbe,
    *,
    require_network: bool = False,
) -> list[ValidationIssue]:
    """Validate *plan* against *host_probe*, returning errors and warnings."""
    issues: list[ValidationIssue] = []

    def err(field_name: str, msg: str) -> None:
        issues.append(ValidationIssue(field=field_name, severity="error", message=msg))

    def warn(field_name: str, msg: str) -> None:
        issues.append(ValidationIssue(field=field_name, severity="warning", message=msg))

    if plan.mode not in VALID_MODES:
        err("mode", f"Unsupported install mode: {plan.mode!r}.")

    if plan.filesystem not in VALID_FILESYSTEMS:
        err("filesystem", f"Unsupported root filesystem: {plan.filesystem!r}.")

    if plan.firmware not in ("uefi", "bios"):
        err("firmware", f"Unsupported firmware mode: {plan.firmware!r}.")

    if plan.dual_boot_esp_strategy not in VALID_ESP_STRATEGIES:
        err("dual_boot_esp_strategy", f"Unsupported dual-boot ESP strategy: {plan.dual_boot_esp_strategy!r}.")

    if plan.gfx_driver not in VALID_GFX_DRIVERS:
        err("gfx_driver", f"Unsupported graphics driver choice: {plan.gfx_driver!r}.")

    # Hard pre-install network gate: refuse to touch or shrink any disk if offline without offline repo/mirrors.
    if not host_probe.is_online and not host_probe.has_signed_repo and not plan.mirror_urls:
        if require_network:
            err(
                "network",
                "An active internet connection is required before modifying disks or installing 02_OS. "
                "Connect to Wi-Fi or Ethernet first.",
            )
        elif not host_probe.is_simulated:
            warn(
                "network",
                "Offline — connect to Wi-Fi or Ethernet before starting installation.",
            )

    # Account & system validation
    u_err = validate_username(plan.username)
    if u_err:
        err("username", u_err)

    h_err = validate_hostname(plan.hostname)
    if h_err:
        err("hostname", h_err)

    if any(ch in plan.full_name for ch in (":", "\n", "\r", "\x00")):
        err("full_name", "Full name cannot contain colons or line breaks.")

    if not plan.password:
        err("password", "Account password is required.")
    elif any(ch in plan.password for ch in ("\n", "\r", "\x00")):
        err("password", "Password cannot contain newlines or NUL bytes.")
    elif len(plan.password) < MIN_PASSWORD_LEN:
        err("password", f"Password must be at least {MIN_PASSWORD_LEN} characters long.")
    elif len(plan.password) < 8:
        warn("password", "Consider using at least 8 characters for stronger account security.")

    if plan.encrypt_luks:
        if not plan.luks_passphrase:
            err("luks_passphrase", "Disk encryption passphrase is required when LUKS2 is enabled.")
        elif any(ch in plan.luks_passphrase for ch in ("\n", "\r", "\x00")):
            err("luks_passphrase", "Encryption passphrase cannot contain newlines or NUL bytes.")
        elif len(plan.luks_passphrase) < MIN_LUKS_PASSPHRASE_LEN:
            err(
                "luks_passphrase",
                f"LUKS2 encryption passphrase must be at least {MIN_LUKS_PASSPHRASE_LEN} characters long.",
            )

    if not plan.locale or not re.fullmatch(r"[A-Za-z0-9_.@-]+", plan.locale):
        err("locale", "Select a valid system locale.")
    if not plan.keyboard_layout or not re.fullmatch(r"[A-Za-z0-9_/-]+", plan.keyboard_layout):
        err("keyboard_layout", "Select a valid keyboard layout.")
    if plan.keyboard_variant and not re.fullmatch(r"[A-Za-z0-9_-]+", plan.keyboard_variant):
        err("keyboard_variant", "Keyboard variant contains unsupported characters.")
    if not plan.timezone or not re.fullmatch(r"[A-Za-z0-9_+/.-]+", plan.timezone) or ".." in plan.timezone:
        err("timezone", "Select a valid timezone.")

    # Target disk validation — unconditionally reject live ISO media!
    if not plan.target_disk:
        err("target_disk", "Select a target disk.")
        return issues

    if _is_live_path(plan.target_disk, host_probe):
        err("target_disk", f"Refusing to target booted live ISO device {plan.target_disk}.")
        return issues

    disk = host_probe.find_disk(plan.target_disk)
    if disk is None:
        excl = next((d for d in host_probe.excluded_disks if d.dev_path == plan.target_disk), None)
        if excl is not None:
            err("target_disk", f"Disk {plan.target_disk} is ineligible: {excl.excluded_reason}.")
        else:
            err("target_disk", f"Target disk {plan.target_disk} was not found on this system.")
        return issues

    if disk.is_live or disk.readonly:
        err("target_disk", f"Disk {disk.dev_path} cannot be modified.")
        return issues

    if disk.size_bytes < 24 * GIB:
        warn(
            "target_disk",
            f"Disk {disk.dev_path} ({format_bytes(disk.size_bytes)}) is smaller than the recommended 24.0 GiB.",
        )

    if host_probe.on_ac is False and host_probe.battery_percent is not None:
        if (
            plan.mode == "dual_boot"
            and not plan.use_free_space
            and host_probe.battery_percent < MIN_DUAL_BOOT_BATTERY_PCT
        ):
            err(
                "power",
                f"Connect AC power (or charge above {MIN_DUAL_BOOT_BATTERY_PCT}%) before resizing an "
                f"existing OS partition (currently {host_probe.battery_percent}%).",
            )
        elif host_probe.battery_percent < 30:
            warn(
                "power",
                f"Battery is at {host_probe.battery_percent}% and unplugged. Connect AC power before installing.",
            )

    # Mode-specific storage checks
    if plan.mode == "erase":
        if disk.detected_oses:
            names = ", ".join(o.name for o in disk.detected_oses)
            warn("target_disk", f"Erasing {disk.dev_path} will permanently remove: {names}.")

    elif plan.mode == "dual_boot":
        strategy = resolve_dual_boot_esp_strategy(plan, host_probe)
        min_needed_bytes = dual_boot_min_required_bytes(plan, host_probe)
        if plan.firmware == "uefi":
            esp = _resolve_shared_esp(plan, disk)
            if strategy != "dedicated_esp":
                if esp is None:
                    err(
                        "shared_esp_path",
                        "Dual-boot in UEFI mode requires an existing FAT32 EFI System Partition on the target disk.",
                    )
                elif _is_live_path(esp.dev_path, host_probe):
                    err("shared_esp_path", "Refusing to use a live ISO partition as the EFI System Partition.")
        elif disk.pttype == "dos":
            if len(disk.partitions) >= 4:
                err(
                    "target_disk",
                    "MBR disk already uses all 4 primary partition slots; free a slot or use Manual partitioning.",
                )
            elif len(disk.partitions) == 3 and (plan.encrypt_luks or plan.filesystem == "btrfs"):
                err(
                    "target_disk",
                    "MBR disk has only 1 primary partition slot left; choose unencrypted ext4 or free a partition slot.",
                )

        if plan.use_free_space:
            free_region = disk.largest_free_region
            avail = plan.free_space_size_bytes or (free_region.size_bytes if free_region else 0)
            if avail < min_needed_bytes:
                err(
                    "dual_boot_partition",
                    f"Not enough unallocated space ({format_bytes(avail)}); need at least {format_bytes(min_needed_bytes)}.",
                )
        else:
            if not plan.dual_boot_partition:
                err("dual_boot_partition", "Select an existing partition to shrink for dual-boot.")
            elif _is_live_path(plan.dual_boot_partition, host_probe):
                err("dual_boot_partition", "Refusing to resize a live ISO partition.")
            else:
                part = next((p for p in disk.partitions if p.dev_path == plan.dual_boot_partition), None)
                if part is None:
                    err("dual_boot_partition", f"Partition {plan.dual_boot_partition} is not on {disk.dev_path}.")
                elif not part.resizable:
                    err(
                        "dual_boot_partition",
                        part.resize_block_reason or f"Partition {part.dev_path} cannot be resized safely.",
                    )
                elif plan.shrink_to_bytes is None:
                    err("shrink_to_bytes", "Choose the new size for the shrunk partition.")
                else:
                    if plan.shrink_to_bytes >= part.size_bytes:
                        err("shrink_to_bytes", "New partition size must be smaller than the current size.")
                    freed = part.size_bytes - plan.shrink_to_bytes
                    if freed < min_needed_bytes:
                        err(
                            "shrink_to_bytes",
                            f"Dual-boot needs at least {format_bytes(min_needed_bytes)} freed for 02_OS "
                            f"(currently {format_bytes(freed)}).",
                        )
                    min_used = (part.used_bytes or 0) + MIN_OS_HEADROOM_BYTES
                    if plan.shrink_to_bytes < min_used:
                        err(
                            "shrink_to_bytes",
                            f"Keep at least {format_bytes(MIN_OS_HEADROOM_BYTES)} free headroom on "
                            f"{part.dev_path} (minimum {format_bytes(min_used)}).",
                        )

    elif plan.mode == "replace":
        if not plan.replace_partition:
            err("replace_partition", "Select an existing partition to replace with 02_OS.")
        elif _is_live_path(plan.replace_partition, host_probe):
            err("replace_partition", "Refusing to overwrite a live ISO partition.")
        else:
            part = next((p for p in disk.partitions if p.dev_path == plan.replace_partition), None)
            if part is None:
                err("replace_partition", f"Partition {plan.replace_partition} is not on {disk.dev_path}.")
            elif part.is_esp:
                err("replace_partition", "Cannot replace the EFI System Partition with the root filesystem.")
            elif part.size_bytes < MIN_ROOT_BYTES:
                err(
                    "replace_partition",
                    f"Selected partition ({format_bytes(part.size_bytes)}) is smaller than "
                    f"the minimum {format_bytes(MIN_ROOT_BYTES)}.",
                )
        if plan.firmware == "uefi":
            esp = _resolve_shared_esp(plan, disk)
            if esp is None:
                err(
                    "shared_esp_path",
                    "Replacing a partition in UEFI mode requires an existing EFI System Partition on the target disk.",
                )
            elif esp.dev_path == plan.replace_partition:
                err("shared_esp_path", "Shared EFI System Partition cannot be the same as the replaced root partition.")
            elif not esp.esp_has_room_for_kernels:
                warn(
                    "shared_esp_path",
                    f"Existing EFI System Partition {esp.dev_path} ({format_bytes(esp.size_bytes)}) "
                    "is small for Linux kernels; consider Dual-Boot or Manual partitioning with a 1 GiB /boot XBOOTLDR partition.",
                )

    elif plan.mode == "manual":
        _validate_manual_partitions(plan, disk, host_probe, err, warn)

    return issues


def _validate_manual_partitions(
    plan: InstallPlan,
    disk: DiskInfo,
    host_probe: HostProbe,
    err: Callable[[str, str], None],
    warn: Callable[[str, str], None],
) -> None:
    specs = plan.manual_partitions
    if not specs:
        err("manual_partitions", "Define at least a root (/) partition in manual mode.")
        return

    active_specs = [s for s in specs if s.action != "delete"]
    disk_mib = disk.size_mib
    roots: list[ManualPartitionSpec] = []
    esps: list[ManualPartitionSpec] = []
    seen_mounts: set[str] = set()
    intervals: list[tuple[int, int, str]] = []
    existing_by_path = {p.dev_path: p for p in disk.partitions}

    for idx, spec in enumerate(specs):
        label = spec.dev_path or f"new partition #{idx + 1}"
        if spec.action not in VALID_MANUAL_ACTIONS:
            err("manual_partitions", f"Invalid action {spec.action!r} on {label}.")
            continue
        if spec.dev_path and _is_live_path(spec.dev_path, host_probe):
            err("manual_partitions", f"Refusing to include live ISO partition {spec.dev_path}.")
            continue
        if spec.action in ("keep", "format", "delete"):
            if not spec.dev_path or spec.dev_path not in existing_by_path:
                err("manual_partitions", f"Existing partition {spec.dev_path!r} was not found on {disk.dev_path}.")
                continue
        if spec.action == "delete":
            continue

        if spec.size_mib <= 0:
            err("manual_partitions", f"Partition {label} must have a positive size.")
        if spec.start_mib < 0 or spec.start_mib + spec.size_mib > disk_mib:
            err(
                "manual_partitions",
                f"Partition {label} ({spec.start_mib}..{spec.start_mib + spec.size_mib} MiB) "
                f"exceeds disk capacity ({disk_mib} MiB).",
            )
        else:
            intervals.append((spec.start_mib, spec.start_mib + spec.size_mib, label))

        fs_norm = (spec.fs_type or "").lower()
        if fs_norm not in VALID_MANUAL_FS and spec.action in ("create", "format"):
            err("manual_partitions", f"Unsupported filesystem '{spec.fs_type}' on {label}.")

        mp = (spec.mountpoint or "").strip() or None
        if mp:
            if not mp.startswith("/"):
                err("manual_partitions", f"Mountpoint '{mp}' on {label} must start with '/'.")
            elif mp in seen_mounts:
                err("manual_partitions", f"Duplicate mountpoint '{mp}'.")
            else:
                seen_mounts.add(mp)

        if mp == "/":
            roots.append(spec)
            if spec.size_mib < MIN_MANUAL_ROOT_MIB:
                err(
                    "manual_partitions",
                    f"Root (/) partition must be at least {MIN_MANUAL_ROOT_MIB // 1024} GiB "
                    f"(got {spec.size_mib / 1024:.1f} GiB).",
                )
            if spec.action == "keep":
                warn("manual_partitions", "Keeping root (/) unformatted may leave conflicting system files.")
            if fs_norm not in ("ext4", "btrfs", "xfs"):
                err("manual_partitions", f"Root (/) partition requires ext4, btrfs, or xfs (got '{fs_norm or 'none'}').")

        if mp in ("/boot", "/efi"):
            flags_lower = {f.lower() for f in spec.flags}
            if fs_norm == "fat32" and ("boot" in flags_lower or "esp" in flags_lower):
                esps.append(spec)
                if spec.size_mib < MIN_MANUAL_ESP_MIB:
                    err(
                        "manual_partitions",
                        f"EFI partition at {mp} must be at least {MIN_MANUAL_ESP_MIB} MiB (got {spec.size_mib} MiB).",
                    )
            elif plan.firmware == "uefi":
                err(
                    "manual_partitions",
                    f"UEFI partition at {mp} must use fat32 with 'boot' and 'esp' flags.",
                )

        if spec.action == "format" and spec.dev_path in existing_by_path:
            existing_p = existing_by_path[spec.dev_path]
            if existing_p.is_esp and disk.detected_oses:
                warn(
                    "manual_partitions",
                    f"Formatting existing EFI partition {spec.dev_path} will erase bootloaders for existing OSes!",
                )

    # Check overlaps across all non-deleted partitions.
    intervals.sort(key=lambda t: (t[0], t[1]))
    for prev, curr in zip(intervals, intervals[1:]):
        if curr[0] < prev[1]:
            err(
                "manual_partitions",
                f"Overlapping partitions: {prev[2]} ({prev[0]}..{prev[1]} MiB) and "
                f"{curr[2]} ({curr[0]}..{curr[1]} MiB).",
            )

    if len(roots) != 1:
        err("manual_partitions", f"Manual partitioning requires exactly one root (/) mountpoint (found {len(roots)}).")

    if plan.firmware == "uefi" and not esps:
        err(
            "manual_partitions",
            "UEFI installation requires a FAT32 /boot or /efi partition (>= 256 MiB) with 'boot' and 'esp' flags.",
        )

    if not active_specs:
        err("manual_partitions", "At least one active partition must remain.")


def _resolve_shared_esp(plan: InstallPlan, disk: DiskInfo | None) -> PartitionInfo | None:
    if disk is None:
        return None
    if plan.shared_esp_path:
        for p in disk.partitions:
            if p.dev_path == plan.shared_esp_path and p.is_esp:
                return p
    esps = disk.esp_partitions
    return esps[0] if esps else None


def _size_obj(value: int, unit: str, sector_size: int) -> dict[str, Any]:
    return {
        "value": int(value),
        "unit": unit,
        "sector_size": {
            "value": int(sector_size),
            "unit": "B",
        },
    }


def _btrfs_subvolumes() -> list[dict[str, str]]:
    return [
        {"name": "@", "mountpoint": "/"},
        {"name": "@home", "mountpoint": "/home"},
        {"name": "@log", "mountpoint": "/var/log"},
        {"name": "@pkg", "mountpoint": "/var/cache/pacman/pkg"},
    ]


def _make_root_modification(
    *,
    obj_id: str,
    status: str,
    start_val: int,
    size_val: int,
    unit: str,
    sector_size: int,
    filesystem: str,
    dev_path: str | None = None,
    flags: list[str] | None = None,
) -> dict[str, Any]:
    is_btrfs = filesystem == "btrfs"
    return {
        "obj_id": obj_id,
        "status": status,
        "type": "primary",
        "start": _size_obj(start_val, unit, sector_size),
        "size": _size_obj(size_val, unit, sector_size),
        "fs_type": filesystem,
        "mountpoint": None if is_btrfs else "/",
        "mount_options": ["compress=zstd"] if is_btrfs else [],
        "flags": list(flags or []),
        "dev_path": dev_path,
        "btrfs": _btrfs_subvolumes() if is_btrfs else [],
    }


def _make_preserved_esp_modification(
    dev_path: str,
    start_bytes: int,
    size_bytes: int,
    sector_size: int,
    mountpoint: str = "/boot",
    flags: list[str] | None = None,
) -> dict[str, Any]:
    """Emit a non-destructive shared ESP PartitionModification.

    In archinstall 4.5 (`ModificationStatus.EXIST`), `status: "existing"` mounts
    without formatting (`is_create_or_modify() == False`). `status: "modify"`
    WOULD format the partition and must NEVER be used on a shared ESP.

    When mounting alongside a separate XBOOTLDR `/boot` partition (`mountpoint="/efi"`),
    pass `flags=["esp"]` (without `"boot"`) so archinstall 4.5 distinguishes
    `get_efi_partition()` (`/efi`) from `get_boot_partition()` (`/boot`) and
    passes `--esp-path=/efi --boot-path=/boot` to `bootctl install`.
    """
    return {
        "obj_id": str(uuid.uuid4()),
        "status": "existing",
        "type": "primary",
        "start": _size_obj(start_bytes, "B", sector_size),
        "size": _size_obj(size_bytes, "B", sector_size),
        "fs_type": "fat32",
        "mountpoint": mountpoint,
        "mount_options": [],
        "flags": list(flags) if flags is not None else ["boot", "esp"],
        "dev_path": dev_path,
        "btrfs": [],
    }


def build_archinstall_files(
    plan: InstallPlan,
    host_probe: HostProbe | None = None,
    password_hasher: Callable[[str], str] = hash_password_sha512,
    id_factory: Callable[[], str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build `(config_json, creds_json)` matching the `archinstall 4.5` contract.

    Secrets (`enc_password`, `encryption_password`) appear strictly in `creds_json`,
    never in `config_json`.
    """
    make_id = id_factory or (lambda: str(uuid.uuid4()))
    disk = host_probe.find_disk(plan.target_disk) if host_probe else None
    sector_size = (disk.sector_size if disk else plan.sector_size) or 512
    disk_bytes = disk.size_bytes if disk else plan.target_disk_size_bytes
    disk_mib = disk_bytes // MIB if disk_bytes else 32768

    partitions_mod: list[dict[str, Any]] = []
    encrypted_obj_ids: list[str] = []
    wipe_disk = False

    if plan.mode == "erase":
        wipe_disk = True
        root_id = make_id()
        if plan.firmware == "uefi":
            esp_id = make_id()
            partitions_mod.append({
                "obj_id": esp_id,
                "status": "create",
                "type": "primary",
                "start": _size_obj(1, "MiB", sector_size),
                "size": _size_obj(DEFAULT_ESP_SIZE_MIB, "MiB", sector_size),
                "fs_type": "fat32",
                "mountpoint": "/boot",
                "mount_options": [],
                "flags": ["boot", "esp"],
                "dev_path": None,
                "btrfs": [],
            })
            root_start_mib = 1 + DEFAULT_ESP_SIZE_MIB
        else:
            # archinstall 4.5 wipes BIOS disks as MBR and requires a mounted boot_partition with flag "boot".
            boot_id = make_id()
            partitions_mod.append({
                "obj_id": boot_id,
                "status": "create",
                "type": "primary",
                "start": _size_obj(1, "MiB", sector_size),
                "size": _size_obj(BIOS_BOOT_SIZE_MIB, "MiB", sector_size),
                "fs_type": "ext4",
                "mountpoint": "/boot",
                "mount_options": [],
                "flags": ["boot"],
                "dev_path": None,
                "btrfs": [],
            })
            root_start_mib = 1 + BIOS_BOOT_SIZE_MIB

        root_size_mib = max(1024, disk_mib - root_start_mib - 1)
        partitions_mod.append(
            _make_root_modification(
                obj_id=root_id,
                status="create",
                start_val=root_start_mib,
                size_val=root_size_mib,
                unit="MiB",
                sector_size=sector_size,
                filesystem=plan.filesystem,
            )
        )
        if plan.encrypt_luks:
            encrypted_obj_ids.append(root_id)

    elif plan.mode == "dual_boot":
        wipe_disk = False
        strategy = resolve_dual_boot_esp_strategy(plan, host_probe)
        if plan.firmware == "uefi" and strategy in ("shared_boot", "xbootldr"):
            esp = _resolve_shared_esp(plan, disk)
            esp_path = esp.dev_path if esp else plan.shared_esp_path
            if not esp_path:
                raise ValueError("Dual-boot UEFI plan missing shared_esp_path.")
            esp_start = esp.start_bytes if esp else (plan.shared_esp_start_bytes or 1 * MIB)
            esp_size = esp.size_bytes if esp else (plan.shared_esp_size_bytes or 512 * MIB)
            if strategy == "xbootldr":
                # Keep existing small ESP (e.g. 100 MiB Windows ESP) at /efi untouched.
                mod_esp = _make_preserved_esp_modification(
                    esp_path,
                    esp_start,
                    esp_size,
                    sector_size,
                    mountpoint="/efi",
                    flags=["esp"],
                )
            else:
                mod_esp = _make_preserved_esp_modification(
                    esp_path,
                    esp_start,
                    esp_size,
                    sector_size,
                    mountpoint="/boot",
                    flags=["boot", "esp"],
                )
            mod_esp["obj_id"] = make_id()
            partitions_mod.append(mod_esp)

        # Determine start & size of newly created 02_OS region strictly inside free bounds.
        if plan.free_space_start_bytes is not None and plan.free_space_size_bytes is not None:
            raw_end = plan.free_space_start_bytes + plan.free_space_size_bytes
            start_mib = max(1, (plan.free_space_start_bytes + MIB - 1) // MIB)
            end_mib = raw_end // MIB
            size_mib = max(0, end_mib - start_mib)
        elif plan.use_free_space and disk and disk.largest_free_region:
            reg = disk.largest_free_region
            raw_end = reg.start_bytes + reg.size_bytes
            start_mib = max(1, (reg.start_bytes + MIB - 1) // MIB)
            end_mib = raw_end // MIB
            size_mib = max(0, end_mib - start_mib)
        elif plan.dual_boot_partition and plan.shrink_to_bytes is not None and disk:
            part = next((p for p in disk.partitions if p.dev_path == plan.dual_boot_partition), None)
            if part is None:
                raise ValueError(f"Dual-boot partition {plan.dual_boot_partition} not found on {disk.dev_path}")
            aligned_shrink = (plan.shrink_to_bytes // MIB) * MIB
            start_bytes = ((part.start_bytes + aligned_shrink + MIB - 1) // MIB) * MIB
            end_bytes = ((part.start_bytes + part.size_bytes) // MIB) * MIB
            freed_bytes = max(0, end_bytes - start_bytes)
            start_mib = max(1, start_bytes // MIB)
            size_mib = freed_bytes // MIB
        else:
            raise ValueError("Dual-boot plan lacks free-space geometry or shrink target.")

        needs_boot_part = dual_boot_needs_extra_boot_partition(plan, host_probe)
        root_start_mib = start_mib
        root_size_mib = size_mib
        root_flags: list[str] = []

        if needs_boot_part:
            boot_size_mib = XBOOTLDR_SIZE_MIB if plan.firmware == "uefi" else BIOS_BOOT_SIZE_MIB
            if size_mib < boot_size_mib + 1024:
                raise ValueError(
                    f"Dual-boot free space is too small after 1 MiB alignment ({size_mib} MiB) "
                    f"to allocate {boot_size_mib} MiB /boot plus root."
                )
            boot_id = make_id()
            if plan.firmware == "uefi":
                boot_flags = ["boot", "bls_boot"] if strategy == "xbootldr" else ["boot", "esp"]
                partitions_mod.append({
                    "obj_id": boot_id,
                    "status": "create",
                    "type": "primary",
                    "start": _size_obj(start_mib, "MiB", sector_size),
                    "size": _size_obj(boot_size_mib, "MiB", sector_size),
                    "fs_type": "fat32",
                    "mountpoint": "/boot",
                    "mount_options": [],
                    "flags": boot_flags,
                    "dev_path": None,
                    "btrfs": [],
                })
            else:
                partitions_mod.append({
                    "obj_id": boot_id,
                    "status": "create",
                    "type": "primary",
                    "start": _size_obj(start_mib, "MiB", sector_size),
                    "size": _size_obj(boot_size_mib, "MiB", sector_size),
                    "fs_type": "ext4",
                    "mountpoint": "/boot",
                    "mount_options": [],
                    "flags": ["boot"],
                    "dev_path": None,
                    "btrfs": [],
                })
            root_start_mib = start_mib + boot_size_mib
            root_size_mib = size_mib - boot_size_mib
        else:
            if size_mib < 1024:
                raise ValueError(f"Dual-boot free space is too small after 1 MiB alignment ({size_mib} MiB).")
            if plan.firmware == "bios":
                root_flags = ["boot"]

        root_id = make_id()
        partitions_mod.append(
            _make_root_modification(
                obj_id=root_id,
                status="create",
                start_val=root_start_mib,
                size_val=root_size_mib,
                unit="MiB",
                sector_size=sector_size,
                filesystem=plan.filesystem,
                flags=root_flags,
            )
        )
        if plan.encrypt_luks:
            encrypted_obj_ids.append(root_id)

    elif plan.mode == "replace":
        wipe_disk = False
        if plan.firmware == "uefi":
            esp = _resolve_shared_esp(plan, disk)
            esp_path = esp.dev_path if esp else plan.shared_esp_path
            if not esp_path:
                raise ValueError("Replace-partition UEFI plan missing shared_esp_path.")
            esp_start = esp.start_bytes if esp else (plan.shared_esp_start_bytes or 1 * MIB)
            esp_size = esp.size_bytes if esp else (plan.shared_esp_size_bytes or 512 * MIB)
            mod_esp = _make_preserved_esp_modification(esp_path, esp_start, esp_size, sector_size)
            mod_esp["obj_id"] = make_id()
            partitions_mod.append(mod_esp)

        rep_part = (
            next((p for p in disk.partitions if p.dev_path == plan.replace_partition), None)
            if disk and plan.replace_partition
            else None
        )
        rep_path = rep_part.dev_path if rep_part else plan.replace_partition
        if not rep_path:
            raise ValueError("Replace-partition plan missing replace_partition.")
        rep_start = rep_part.start_bytes if rep_part else (plan.replace_partition_start_bytes or 0)
        rep_size = rep_part.size_bytes if rep_part else (plan.replace_partition_size_bytes or 0)
        root_id = make_id()
        rep_flags = ["boot"] if (plan.firmware == "bios" and plan.filesystem != "btrfs") else []
        partitions_mod.append(
            _make_root_modification(
                obj_id=root_id,
                status="modify",
                start_val=rep_start,
                size_val=rep_size,
                unit="B",
                sector_size=sector_size,
                filesystem=plan.filesystem,
                dev_path=rep_path,
                flags=rep_flags,
            )
        )
        if plan.encrypt_luks:
            encrypted_obj_ids.append(root_id)

    elif plan.mode == "manual":
        wipe_disk = False
        existing_map = {p.dev_path: p for p in disk.partitions} if disk else {}
        for spec in plan.manual_partitions:
            obj_id = make_id()
            existing = existing_map.get(spec.dev_path or "")
            use_bytes = existing is not None or (
                spec.start_bytes is not None and spec.size_bytes is not None
            )
            start_val = (
                existing.start_bytes
                if existing is not None
                else (spec.start_bytes if spec.start_bytes is not None else spec.start_mib)
            )
            size_val = (
                existing.size_bytes
                if existing is not None
                else (spec.size_bytes if spec.size_bytes is not None else spec.size_mib)
            )
            unit = "B" if use_bytes else "MiB"

            if spec.action == "delete":
                partitions_mod.append({
                    "obj_id": obj_id,
                    "status": "delete",
                    "type": "primary",
                    "start": _size_obj(start_val, unit, sector_size),
                    "size": _size_obj(size_val, unit, sector_size),
                    "fs_type": existing.fs_type if existing else spec.fs_type,
                    "mountpoint": None,
                    "mount_options": [],
                    "flags": list(existing.flags if existing else spec.flags),
                    "dev_path": spec.dev_path,
                    "btrfs": [],
                })
                continue

            if spec.action == "keep":
                if not spec.mountpoint:
                    # Untouched existing partition — omit from device_modifications.
                    continue
                fs = (spec.fs_type or (existing.fs_type if existing else None))
                flags = list(spec.flags or (existing.flags if existing else []))
                partitions_mod.append({
                    "obj_id": obj_id,
                    "status": "existing",
                    "type": "primary",
                    "start": _size_obj(start_val, unit, sector_size),
                    "size": _size_obj(size_val, unit, sector_size),
                    "fs_type": fs,
                    "mountpoint": spec.mountpoint,
                    "mount_options": ["compress=zstd"] if fs == "btrfs" else [],
                    "flags": flags,
                    "dev_path": spec.dev_path,
                    "btrfs": [],
                })
                continue

            # "create" or "format"
            status = "create" if spec.action == "create" else "modify"
            fs = (spec.fs_type or "ext4").lower()
            is_btrfs_root = fs == "btrfs" and spec.mountpoint == "/"
            entry = {
                "obj_id": obj_id,
                "status": status,
                "type": "primary",
                "start": _size_obj(start_val, unit, sector_size),
                "size": _size_obj(size_val, unit, sector_size),
                "fs_type": fs if fs else None,
                "mountpoint": None if is_btrfs_root else spec.mountpoint,
                "mount_options": ["compress=zstd"] if fs == "btrfs" else [],
                "flags": list(spec.flags),
                "dev_path": None if status == "create" else spec.dev_path,
                "btrfs": _btrfs_subvolumes() if is_btrfs_root else [],
            }
            partitions_mod.append(entry)
            if (spec.encrypt or (plan.encrypt_luks and spec.mountpoint == "/")) and spec.mountpoint not in ("/boot", "/efi"):
                encrypted_obj_ids.append(obj_id)
    else:
        raise ValueError(f"Unsupported install mode: {plan.mode!r}")

    bootloader = "Systemd-boot" if plan.firmware == "uefi" else "Grub"

    config: dict[str, Any] = {
        "version": ARCHINSTALL_VERSION,
        "archinstall-language": "English",
        "script": "guided",
        "hostname": plan.hostname,
        "disk_config": {
            "config_type": "manual_partitioning",
            "device_modifications": [
                {
                    "device": plan.target_disk,
                    "wipe": wipe_disk,
                    "partitions": partitions_mod,
                }
            ],
        },
        "bootloader_config": {
            "bootloader": bootloader,
            "uki": False,
            "removable": False,
        },
        "locale_config": {
            "kb_layout": plan.keyboard_layout,
            "sys_lang": plan.locale,
            "sys_enc": "UTF-8",
            "console_font": "default8x16",
        },
        "profile_config": {
            "profile": {
                "main": "Desktop",
                "details": ["GNOME"],
                "custom_settings": {},
            },
            "gfx_driver": resolve_gfx_driver(plan, host_probe),
            "greeter": "gdm",
        },
        "network_config": {
            "type": "nm",
        },
        "app_config": {
            "audio_config": {
                "audio": "pipewire",
            },
            "bluetooth_config": {
                "enabled": True,
            },
        },
        "pacman_config": {
            "color": False,
            "parallel_downloads": 5,
        },
        "swap": {
            "enabled": True,
            "algorithm": "zstd",
        },
        "timezone": plan.timezone,
        "ntp": True,
        "kernels": ["linux"],
        "packages": [],
        "services": [],
        "custom_commands": [],
    }

    if plan.mirror_urls:
        config["mirror_config"] = {
            "custom_servers": [{"url": url} for url in plan.mirror_urls],
            "mirror_regions": {},
            "optional_repositories": [],
            "custom_repositories": [],
        }

    enc_password = password_hasher(plan.password)
    if not enc_password.startswith("$6$"):
        raise ValueError("Password hash must use SHA-512 crypt ($6$...).")

    creds: dict[str, Any] = {
        "users": [
            {
                "username": plan.username,
                "enc_password": enc_password,
                "sudo": bool(plan.is_admin),
            }
        ],
    }

    if plan.encrypt_luks or encrypted_obj_ids:
        if not encrypted_obj_ids:
            raise ValueError("LUKS2 encryption enabled but no root partition obj_id was selected.")
        if not plan.luks_passphrase:
            raise ValueError("LUKS2 encryption enabled without a passphrase.")
        config["disk_config"]["disk_encryption"] = {
            "encryption_type": "luks",
            "partitions": list(encrypted_obj_ids),
            "lvm_volumes": [],
        }
        creds["encryption_password"] = plan.luks_passphrase

    return config, creds


def describe_actions(plan: InstallPlan, host_probe: HostProbe | None = None) -> list[ActionSummary]:
    """Generate concise review-screen action rows with clear severity badges."""
    disk = host_probe.find_disk(plan.target_disk) if host_probe else None
    actions: list[ActionSummary] = []

    if plan.mode == "erase":
        os_note = ""
        if disk and disk.detected_oses:
            os_note = " (removes " + ", ".join(o.name for o in disk.detected_oses) + ")"
        size_note = f" ({format_bytes(disk.size_bytes)})" if disk else ""
        actions.append(
            ActionSummary(
                badge="DESTRUCTIVE",
                severity="destructive",
                target=plan.target_disk,
                description=f"Wipe entire disk{size_note} and create a fresh GPT partition table{os_note}.",
            )
        )
        if plan.firmware == "uefi":
            actions.append(
                ActionSummary(
                    badge="CREATE",
                    severity="info",
                    target=f"{plan.target_disk} (ESP)",
                    description=f"Create {DEFAULT_ESP_SIZE_MIB} MiB FAT32 EFI System Partition mounted at /boot.",
                )
            )
        else:
            actions.append(
                ActionSummary(
                    badge="CREATE",
                    severity="info",
                    target=f"{plan.target_disk} (/boot)",
                    description=f"Create {BIOS_BOOT_SIZE_MIB} MiB ext4 /boot partition for GRUB (MBR).",
                )
            )
        fs_desc = (
            "btrfs with @, @home, @log, @pkg subvolumes (compress=zstd)"
            if plan.filesystem == "btrfs"
            else "ext4"
        )
        actions.append(
            ActionSummary(
                badge="CREATE",
                severity="info",
                target=f"{plan.target_disk} (/)",
                description=f"Create {fs_desc} root partition using remaining disk space.",
            )
        )

    elif plan.mode == "dual_boot":
        strategy = resolve_dual_boot_esp_strategy(plan, host_probe)
        needs_boot = dual_boot_needs_extra_boot_partition(plan, host_probe)
        if plan.firmware == "uefi":
            if strategy == "xbootldr" and plan.shared_esp_path:
                actions.append(
                    ActionSummary(
                        badge="KEEP",
                        severity="info",
                        target=plan.shared_esp_path,
                        description=(
                            "Reuse existing EFI System Partition at /efi WITHOUT formatting "
                            "(only ~300 KiB used for systemd-boot; existing bootloaders stay intact)."
                        ),
                    )
                )
                actions.append(
                    ActionSummary(
                        badge="CREATE",
                        severity="info",
                        target=f"{plan.target_disk} (/boot XBOOTLDR)",
                        description=(
                            f"Create {XBOOTLDR_SIZE_MIB} MiB FAT32 XBOOTLDR /boot partition in freed space "
                            "for 02_OS kernels & initramfs (avoids filling a 100–260 MiB Windows ESP)."
                        ),
                    )
                )
            elif strategy == "dedicated_esp":
                actions.append(
                    ActionSummary(
                        badge="CREATE",
                        severity="info",
                        target=f"{plan.target_disk} (/boot ESP)",
                        description=(
                            f"Create standalone {XBOOTLDR_SIZE_MIB} MiB FAT32 EFI partition at /boot "
                            "(existing OS ESP untouched; use your firmware boot menu key to switch OSes)."
                        ),
                    )
                )
            elif plan.shared_esp_path:
                actions.append(
                    ActionSummary(
                        badge="KEEP",
                        severity="info",
                        target=plan.shared_esp_path,
                        description="Reuse existing EFI System Partition mounted at /boot WITHOUT formatting.",
                    )
                )
        elif needs_boot:
            actions.append(
                ActionSummary(
                    badge="CREATE",
                    severity="info",
                    target=f"{plan.target_disk} (/boot)",
                    description=f"Create {BIOS_BOOT_SIZE_MIB} MiB ext4 /boot partition for GRUB dual-boot.",
                )
            )
        boot_overhead = (XBOOTLDR_SIZE_MIB * MIB) if needs_boot else 0
        if plan.use_free_space:
            avail = plan.free_space_size_bytes or (
                disk.largest_free_region.size_bytes if disk and disk.largest_free_region else 0
            )
            root_avail = max(0, avail - boot_overhead)
            actions.append(
                ActionSummary(
                    badge="CREATE",
                    severity="info",
                    target=plan.target_disk,
                    description=f"Create new {plan.filesystem} root (/) partition in {format_bytes(root_avail)} unallocated space.",
                )
            )
        elif plan.dual_boot_partition:
            part = (
                next((p for p in disk.partitions if p.dev_path == plan.dual_boot_partition), None)
                if disk
                else None
            )
            old_size = part.size_bytes if part else 0
            new_size = plan.shrink_to_bytes or old_size
            freed = max(0, old_size - new_size)
            root_freed = max(0, freed - boot_overhead)
            actions.append(
                ActionSummary(
                    badge="RESIZE",
                    severity="caution",
                    target=plan.dual_boot_partition,
                    description=(
                        f"Shrink existing partition from {format_bytes(old_size)} to "
                        f"{format_bytes(new_size)} (freeing {format_bytes(freed)})."
                    ),
                )
            )
            actions.append(
                ActionSummary(
                    badge="CREATE",
                    severity="info",
                    target=f"{plan.target_disk} (/)",
                    description=f"Create new {plan.filesystem} root (/) partition in freed {format_bytes(root_freed)}.",
                )
            )

    elif plan.mode == "replace":
        if plan.firmware == "uefi" and plan.shared_esp_path:
            actions.append(
                ActionSummary(
                    badge="KEEP",
                    severity="info",
                    target=plan.shared_esp_path,
                    description="Reuse existing EFI System Partition mounted at /boot WITHOUT formatting.",
                )
            )
        if plan.replace_partition:
            actions.append(
                ActionSummary(
                    badge="DESTRUCTIVE",
                    severity="destructive",
                    target=plan.replace_partition,
                    description=f"Format partition as {plan.filesystem} and mount at / (all data on this partition erased).",
                )
            )

    elif plan.mode == "manual":
        for spec in plan.manual_partitions:
            tgt = spec.dev_path or f"{plan.target_disk} @ {spec.start_mib} MiB"
            if spec.action == "delete":
                actions.append(
                    ActionSummary(
                        badge="DESTRUCTIVE",
                        severity="destructive",
                        target=tgt,
                        description=f"Delete partition ({spec.size_mib / 1024:.1f} GiB).",
                    )
                )
            elif spec.action == "format":
                actions.append(
                    ActionSummary(
                        badge="DESTRUCTIVE",
                        severity="destructive",
                        target=tgt,
                        description=f"Format as {spec.fs_type or 'ext4'} ({spec.size_mib / 1024:.1f} GiB), mount at {spec.mountpoint or 'none'}.",
                    )
                )
            elif spec.action == "create":
                actions.append(
                    ActionSummary(
                        badge="CREATE",
                        severity="caution",
                        target=tgt,
                        description=f"Create {spec.size_mib / 1024:.1f} GiB {spec.fs_type or 'ext4'} partition, mount at {spec.mountpoint or 'none'}.",
                    )
                )
            elif spec.action == "keep" and spec.mountpoint:
                actions.append(
                    ActionSummary(
                        badge="KEEP",
                        severity="info",
                        target=tgt,
                        description=f"Keep existing {spec.fs_type or 'filesystem'} unformatted, mount at {spec.mountpoint}.",
                    )
                )

    if plan.encrypt_luks:
        actions.append(
            ActionSummary(
                badge="ENCRYPT",
                severity="caution",
                target=f"{plan.target_disk} (/)",
                description="Encrypt root partition with LUKS2 (passphrase required at every boot).",
            )
        )

    if plan_uses_nvidia_open(plan, host_probe):
        actions.append(
            ActionSummary(
                badge="INFO",
                severity="info",
                target="Graphics Driver",
                description="Install NVIDIA open kernel module (Turing+) with nvidia_drm.modeset=1 for Wayland.",
            )
        )

    if host_probe is not None and any(o.kind == "windows" for o in host_probe.all_detected_oses):
        actions.append(
            ActionSummary(
                badge="INFO",
                severity="info",
                target="Hardware Clock (RTC)",
                description="Configure /etc/adjtime to LOCAL time so Windows and 02_OS clocks stay synchronized.",
            )
        )

    timeout = plan.resolved_bootloader_timeout()
    loader_name = "systemd-boot (UEFI)" if plan.firmware == "uefi" else "GRUB (BIOS)"
    if plan.firmware == "bios" and plan.existing_os_detected:
        timeout_note = f"{timeout}s boot menu timeout with os-prober for existing OS detection"
    elif timeout > 0:
        timeout_note = f"{timeout}s boot menu timeout (existing OS detected)"
    else:
        timeout_note = "0s seamless boot (hold Space to show boot menu)"
    actions.append(
        ActionSummary(
            badge="BOOT",
            severity="info",
            target=loader_name,
            description=f"Install {loader_name} with {timeout_note}.",
        )
    )
    return actions
