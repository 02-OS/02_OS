# SPDX-License-Identifier: GPL-3.0-only
# archinstall 4.5 (packages.x86_64) loads Plugin() and calls
# on_install(installation) at the end of Installer.minimal_installation,
# before bootloader generation and desktop profile installation. Set kernel
# flags at that point so every generated bootloader/UKI retains them.
# on_genfstab runs after the desktop profile and after add_bootloader.
# Select our theme again in case the installer selected another Plymouth
# theme. Boot titles are changed only while generating this installation's
# entries, never by scanning a shared ESP or another OS's menu entries.
__archinstall__version__ = 4.5
PLYMOUTH_THEME = "02-zero-portal"
OS_TITLE = "02_OS"

# Beyond archinstall's gnome + gnome-tweaks profile. Read from the live image.
INSTALLED_PACKAGES = "/usr/local/share/02os/installed-packages.txt"
# Installed only when the live user passed --developer. The default path
# does not read this list.
DEVELOPER_PACKAGES = "/usr/local/share/02os/developer-packages.txt"
DEVELOPER_FLAG = "O2OS_DEVELOPER"
NVIDIA_MODESET_FLAG = "O2OS_NVIDIA_MODESET"
BIOS_DUALBOOT_FLAG = "O2OS_BIOS_DUALBOOT"
XBOOTLDR_GUID = "bc13c2ff-59e6-4262-a352-b275fd6f7172"
SIGNED_REPOSITORY = "/usr/local/share/02os/signed-repo/release.json"


def _has_signed_repository():
    from pathlib import Path

    return Path(SIGNED_REPOSITORY).is_file()


def _read_installed_packages(path):
    packages = []
    with open(path, encoding="utf-8") as handle:
        for raw in handle:
            line = raw.split("#", 1)[0].strip()
            if line:
                packages.append(line)
    return packages


def _developer_selected():
    import os

    return os.environ.get(DEVELOPER_FLAG) == "1"


def _nvidia_modeset_selected():
    import os

    return os.environ.get(NVIDIA_MODESET_FLAG) == "1"


def _bios_dualboot_selected():
    import os

    return os.environ.get(BIOS_DUALBOOT_FLAG) == "1"


def _has_entry(path):
    return path.exists() or path.is_symlink()


def _is_masked_unit(target_root, unit_name):
    import os

    unit = target_root / "etc/systemd/system" / unit_name
    return unit.is_symlink() and os.readlink(unit) == "/dev/null"


class Plugin:
    def on_install(self, installation):
        # Plymouth owns /etc/plymouth/plymouthd.conf. Install it before the
        # provisioner writes our configuration, avoiding an unowned-file conflict.
        installation.add_additional_packages(["plymouth"])
        if _has_signed_repository():
            import subprocess

            subprocess.check_call([
                "/usr/local/bin/02os-install-signed-packages", str(installation.target),
            ])
        self._provision(installation)
        self._configure_login_defs(installation)
        self._prepare_boot(installation)
        self._configure_boot_branding(installation)
        self._activate_theme(installation)

    def on_genfstab(self, installation):
        self._install_desktop_packages(installation)
        self._ensure_hardware_defaults(installation)
        self._provision(installation)
        self._configure_security_baseline(installation)
        installation.arch_chroot("/usr/local/bin/02os-check-desktop")
        # The desktop and its official dependencies are installed by this point.
        # Run inside the target so browser payloads and dependency transactions
        # cannot accidentally install into the live system instead.
        if _has_signed_repository():
            installation.arch_chroot("/usr/local/bin/02os-check-runtime")
        else:
            self._install_browsers(installation)
        self._activate_theme(installation)
        installation.arch_chroot("/usr/local/bin/02os-check-installed-session")

    def _install_browsers(self, installation):
        import subprocess

        helper = "/usr/local/bin/02os-install-browsers"
        target = str(installation.target)
        # This query reads only the manifest and target package database. A
        # repeated final hook must not restore hundreds of MB of spent payload.
        result = subprocess.run(["arch-chroot", "-S", target, helper, "--verify-only"], check=False)
        if result.returncode != 0:
            subprocess.check_call(["/usr/local/bin/02os-provision", "--browser-payload", target])
            installation.arch_chroot(helper)
        # A failed query/stage/transaction leaves payload available for diagnosis.
        # Cleanup occurs only after the exact installed versions are confirmed.
        self._cleanup_browser_payload(installation)

    def _cleanup_browser_payload(self, installation):
        import hashlib
        import json
        from pathlib import Path
        import re

        target = Path(str(installation.target)).resolve()
        if target == Path("/"):
            raise RuntimeError("Refusing to clean browser payload in the live system")
        repo = target / "usr/local/share/02os/browser-repo"
        manifest_path = repo / "manifest.json"
        if repo.resolve() != repo or manifest_path.is_symlink():
            raise RuntimeError("Refusing to clean browser payload through a symlink")
        manifest = json.loads(manifest_path.read_text())
        repository = manifest["repository"]
        files = [(package["filename"], package["sha256"]) for package in manifest["packages"]]
        files.extend((repository[name], repository[digest]) for name, digest in (
            ("filename", "sha256"), ("database_filename", "database_sha256")))
        owned = []
        # Validate every candidate before removing any file. Unrelated package
        # caches, source payload and files placed alongside the repo stay intact.
        for name, expected in files:
            if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.+_\-]*", name):
                raise RuntimeError("Invalid browser payload filename during cleanup")
            if name == "manifest.json" or not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
                raise RuntimeError("Invalid browser payload manifest during cleanup")
            path = repo / name
            if path.is_symlink():
                raise RuntimeError(f"Refusing to remove browser payload symlink: {name}")
            if not path.exists():
                continue
            if not path.is_file():
                raise RuntimeError(f"Refusing to remove browser payload directory: {name}")
            digest = hashlib.sha256()
            with path.open("rb") as payload:
                for chunk in iter(lambda: payload.read(1024 * 1024), b""):
                    digest.update(chunk)
            if digest.hexdigest() != expected:
                raise RuntimeError(f"Browser payload changed; preserving files for diagnosis: {name}")
            owned.append(path)
        for path in owned:
            path.unlink()

    def _prepare_boot(self, installation):
        # archinstall's own Plymouth integration uses these installer-owned
        # lists. Keep the installed target's autodetect, keyboard, encryption,
        # LVM, and resume hooks; never copy the live archiso hook configuration.
        hooks = getattr(installation, "_hooks", None)
        parameters = getattr(installation, "_kernel_params", None)
        if not isinstance(hooks, list) or not isinstance(parameters, list):
            raise RuntimeError("Unsupported archinstall boot configuration")
        backend = "systemd" if "systemd" in hooks else "udev"
        if backend not in hooks:
            raise RuntimeError("Plymouth requires a systemd or udev initramfs")

        hooks = [hook for hook in hooks if hook != "plymouth"]
        insert_at = hooks.index(backend) + 1
        if "kms" in hooks:
            insert_at = max(insert_at, hooks.index("kms") + 1)
        for encryption in ("encrypt", "sd-encrypt"):
            if encryption in hooks and hooks.index(encryption) < insert_at:
                raise RuntimeError("Unsupported initramfs encryption hook ordering")
        hooks.insert(insert_at, "plymouth")
        installation._hooks = hooks
        desired_params = [
            "quiet",
            "splash",
            "loglevel=3",
            "rd.systemd.show_status=auto",
            "rd.udev.log_level=3",
            "vt.global_cursor_default=0",
        ]
        if _nvidia_modeset_selected():
            desired_params.append("nvidia_drm.modeset=1")
        for parameter in desired_params:
            key = parameter.split("=", 1)[0]
            if not any(existing == parameter or (("=" in parameter) and existing.startswith(key + "="))
                       for existing in parameters):
                parameters.append(parameter)

    def _activate_theme(self, installation):
        import hashlib
        from pathlib import Path

        target_root = Path(str(getattr(installation, "target", "")))
        plymouth_conf = target_root / "etc/plymouth/plymouthd.conf"
        mkinitcpio_conf = target_root / "etc/mkinitcpio.conf"
        preset_dir = target_root / "etc/mkinitcpio.d"

        def snapshot_state():
            if not (plymouth_conf.is_file() and mkinitcpio_conf.is_file()):
                return None, False
            presets = []
            has_uki_splash = False
            if preset_dir.is_dir():
                for preset in sorted(preset_dir.glob("*.preset")):
                    if not preset.is_file() or preset.is_symlink():
                        continue
                    data = preset.read_bytes()
                    if b"splash-arch.bmp" in data or b"--splash" in data:
                        has_uki_splash = True
                    presets.append((preset.name, hashlib.sha256(data).hexdigest()))
            return (
                tuple(getattr(installation, "_hooks", ()) or ()),
                tuple(getattr(installation, "_kernel_params", ()) or ()),
                plymouth_conf.stat().st_mtime_ns,
                mkinitcpio_conf.stat().st_mtime_ns,
                tuple(presets),
            ), has_uki_splash

        state, has_uki_splash = snapshot_state()
        if (
            state is not None
            and not has_uki_splash
            and getattr(installation, "_02os_theme_activated_state", None) == state
        ):
            return
        installation.arch_chroot(f"plymouth-set-default-theme {PLYMOUTH_THEME}")
        # Upstream plymouth-set-default-theme invokes `sed -ie`, leaving a stray plymouthd.confe backup.
        plymouth_backup = target_root / "etc/plymouth/plymouthd.confe"
        if plymouth_backup.is_file() and not plymouth_backup.is_symlink():
            plymouth_backup.unlink()
        # Strip any UKI --splash bitmap (including splash-arch.bmp) so systemd-stub
        # never paints a rectangular early box or duplicates Plymouth 02-zero-portal.
        installation.arch_chroot("/usr/local/bin/02os-apply-boot-splash")
        if not installation.mkinitcpio(["-P"]):
            raise RuntimeError("Could not generate the installed Plymouth initramfs")
        updated_state, updated_has_uki_splash = snapshot_state()
        if updated_state is not None and not updated_has_uki_splash:
            installation._02os_theme_activated_state = updated_state

    def _configure_boot_branding(self, installation):
        # on_install runs before guided.py calls add_bootloader. Archinstall
        # 4.5 has no firmware-label option or post-bootloader plugin hook, so
        # adapt this Installer instance only. Never patch its module globals
        # or rename existing Boot#### entries in NVRAM.
        if not hasattr(installation, "add_bootloader"):
            # Lightweight provisioning test doubles have no bootloader API.
            return
        if getattr(installation, "_02os_boot_branding", False):
            return

        from importlib.metadata import version
        from inspect import signature
        from types import MethodType

        release = version("archinstall")
        if release.split(".")[:2] != ["4", "5"]:
            raise RuntimeError(f"02_OS boot branding requires archinstall 4.5, found {release}")
        expected = {
            "add_bootloader": ("bootloader", "uki_enabled", "bootloader_removable", "plymouth"),
            "_add_efistub_bootloader": ("boot_partition", "root", "uki_enabled"),
        }
        for name, parameters in expected.items():
            method = getattr(installation, name, None)
            if not callable(method) or tuple(signature(method).parameters) != parameters:
                raise RuntimeError(f"Unsupported archinstall 4.5 bootloader API: {name}")

        original = installation.add_bootloader

        def add_bootloader(_installation, bootloader, uki_enabled=False,
                           bootloader_removable=False, plymouth=None):
            self._ensure_xbootldr_guid(_installation)
            result = original(bootloader, uki_enabled, bootloader_removable, plymouth)
            self._rename_os_titles(_installation, uki_enabled, bootloader_removable)
            return result

        installation._add_efistub_bootloader = MethodType(_add_02os_efistub_bootloader, installation)
        installation.add_bootloader = MethodType(add_bootloader, installation)
        installation._02os_boot_branding = True

    def _ensure_xbootldr_guid(self, installation):
        """When /boot and /efi are distinct GPT partitions, ensure /boot has the XBOOTLDR type GUID."""
        from pathlib import Path
        import re
        import shutil
        import subprocess

        get_boot = getattr(installation, "_get_boot_partition", None)
        get_efi = getattr(installation, "_get_efi_partition", None)
        if not callable(get_boot) or not callable(get_efi):
            return
        boot = get_boot()
        efi = get_efi()
        if boot is None or efi is None:
            return
        boot_dev = getattr(boot, "dev_path", None)
        efi_dev = getattr(efi, "dev_path", None)
        if not boot_dev or not efi_dev or str(boot_dev) == str(efi_dev):
            return
        dev_str = str(boot_dev)
        if not Path(dev_str).exists() or not shutil.which("lsblk"):
            return
        cur = subprocess.run(
            ["lsblk", "-no", "PARTTYPE,PKNAME,PARTN", "-p", dev_str],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        if cur.returncode != 0 or not cur.stdout.strip():
            return
        fields = cur.stdout.strip().splitlines()[0].split()
        if not fields:
            return
        parttype = fields[0].strip().lower()
        if parttype == XBOOTLDR_GUID:
            return
        if len(fields) >= 3 and shutil.which("sfdisk"):
            parent = fields[1].strip()
            partn = fields[2].strip()
            if re.fullmatch(r"[0-9]+", partn):
                subprocess.run(
                    ["sfdisk", "--part-type", parent, partn, XBOOTLDR_GUID],
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=15,
                )
                if shutil.which("udevadm"):
                    subprocess.run(["udevadm", "settle"], capture_output=True, check=False, timeout=15)

    def _rename_os_titles(self, installation, uki_enabled=False, bootloader_removable=False):
        from pathlib import Path

        root = Path(str(installation.target))
        selected = installation._helper_flags.get("bootloader")
        if selected not in {"systemd", "grub", "limine", "refind"}:
            return
        boot = installation._get_boot_partition()
        efi = installation._get_efi_partition()
        parameters = installation._get_kernel_params(installation._get_root())
        # These are the exact output paths used by Archinstall 4.5. Invoke
        # immediately after generation, before later custom commands can add
        # foreign entries to these files. Other configurations are untouched.
        candidates = []
        if selected == "systemd" and not uki_enabled:
            entries = root / boot.relative_mountpoint / "loader/entries"
            candidates = [entries / f"{installation.init_time}_{kernel}.conf"
                          for kernel in installation.kernels]
        elif selected == "grub":
            boot_mp = getattr(boot, "mountpoint", None) or Path("/boot")
            grub_cfg = (root / "boot/grub/grub.cfg") if boot_mp == Path("/") else (root / boot_mp.relative_to("/") / "grub/grub.cfg")
            candidates = [grub_cfg]
        elif selected == "limine":
            if efi is not None:
                directory = "BOOT" if bootloader_removable else "arch-limine"
                candidates = [root / efi.mountpoint.relative_to("/") / "EFI" / directory / "limine.conf"]
            else:
                candidates = [root / "boot/limine/limine.conf"]
        elif selected == "refind":
            separate = boot != efi and boot.dev_path != efi.dev_path
            directory = boot.mountpoint.relative_to("/") if separate else Path("boot")
            candidates = [root / directory / "refind_linux.conf"]
        for path in candidates:
            if not path.is_file() or path.is_symlink():
                continue
            original = path.read_text()
            updated = (retitle_grub_text(original) if selected == "grub" else
                       retitle_owned_boot_text(original, parameters, selected))
            if updated != original:
                path.write_text(updated)
            if selected == "systemd" and not uki_enabled:
                stem = path.stem
                prefix = f"{installation.init_time}_"
                kernel = stem[len(prefix):] if stem.startswith(prefix) else ""
                if kernel:
                    fallback_path = path.with_name(f"{stem}-fallback.conf")
                    if not fallback_path.exists() and not fallback_path.is_symlink():
                        fb_text = build_systemd_fallback_entry_text(updated, kernel)
                        if fb_text:
                            fallback_path.write_text(fb_text, encoding="utf-8")
        if selected == "systemd":
            loader_paths = []
            if boot is not None and getattr(boot, "relative_mountpoint", None) is not None:
                loader_paths.append(root / boot.relative_mountpoint / "loader/loader.conf")
            if efi is not None and getattr(efi, "relative_mountpoint", None) is not None:
                efi_loader = root / efi.relative_mountpoint / "loader/loader.conf"
                if efi_loader not in loader_paths:
                    loader_paths.append(efi_loader)
            for loader_conf in loader_paths:
                if not loader_conf.is_file() or loader_conf.is_symlink():
                    continue
                original = loader_conf.read_text(encoding="utf-8")
                updated = configure_systemd_boot_loader_text(original)
                if updated != original:
                    loader_conf.write_text(updated, encoding="utf-8")

    def _install_desktop_packages(self, installation):
        add = getattr(installation, "add_additional_packages", None)
        # Recording stubs have no archinstall Installer API.
        if add is None:
            return
        packages = _read_installed_packages(INSTALLED_PACKAGES)
        if not packages:
            raise RuntimeError("02_OS installed-system package list is empty")
        if _developer_selected():
            extra = _read_installed_packages(DEVELOPER_PACKAGES)
            if not extra:
                raise RuntimeError("02_OS developer package list is empty")
            for name in extra:
                if name not in packages:
                    packages.append(name)
        if _bios_dualboot_selected() and "os-prober" not in packages:
            packages.append("os-prober")
        add(packages)

    def _ensure_hardware_defaults(self, installation):
        """Ensure Wi-Fi/network, PipeWire audio, and Bluetooth work on first boot."""
        import os
        from pathlib import Path

        target_value = getattr(installation, "target", None)
        if not target_value:
            return
        target_root = Path(str(target_value))
        if not target_root.is_dir():
            return

        # 1. Conflict-free PipeWire fallback when user left Audio unconfigured.
        if not _has_entry(target_root / "usr/bin/pulseaudio"):
            pipewire_markers = (
                target_root / "usr/bin/pipewire-pulse",
                target_root / "usr/share/alsa/alsa.conf.d/99-pipewire-default.conf",
                target_root / "usr/bin/wireplumber",
            )
            if not all(_has_entry(marker) for marker in pipewire_markers):
                add = getattr(installation, "add_additional_packages", None)
                if callable(add):
                    add(["pipewire", "pipewire-alsa", "pipewire-pulse", "wireplumber"])

        # 2. Ensure a network manager runs and clean up dangling stub-resolv.conf
        # left behind if someone chose "Copy ISO network configuration" on 02_OS.
        multi_user_wants = target_root / "etc/systemd/system/multi-user.target.wants"
        network_units = (
            "NetworkManager.service",
            "systemd-networkd.service",
            "iwd.service",
            "dhcpcd.service",
        )
        network_enabled = any(_has_entry(multi_user_wants / unit) for unit in network_units)
        enable = getattr(installation, "enable_service", None)
        if not network_enabled and not _is_masked_unit(target_root, "NetworkManager.service"):
            if callable(enable):
                enable("NetworkManager.service")
            resolv = target_root / "etc/resolv.conf"
            resolved_enabled = _has_entry(multi_user_wants / "systemd-resolved.service")
            if resolv.is_symlink() and not resolved_enabled:
                if os.readlink(resolv) == "/run/systemd/resolve/stub-resolv.conf":
                    resolv.unlink()

        # 3. Enable bluetooth.service (creating dbus-org.bluez.service alias) when installed.
        bt_unit = target_root / "usr/lib/systemd/system/bluetooth.service"
        bt_wants = target_root / "etc/systemd/system/bluetooth.target.wants/bluetooth.service"
        bt_multi = multi_user_wants / "bluetooth.service"
        bt_alias = target_root / "etc/systemd/system/dbus-org.bluez.service"
        bt_enabled = (_has_entry(bt_wants) or _has_entry(bt_multi)) and _has_entry(bt_alias)
        if _has_entry(bt_unit) and not _is_masked_unit(target_root, "bluetooth.service") and not bt_enabled:
            if callable(enable):
                enable("bluetooth.service")

    def _configure_login_defs(self, installation):
        """Ensure newly created user home directories default to mode 0700."""
        from pathlib import Path
        import re

        target_value = getattr(installation, "target", None)
        if not target_value:
            return
        target_root = Path(str(target_value))
        login_defs = target_root / "etc/login.defs"
        if not login_defs.is_file() or login_defs.is_symlink():
            return
        lines = login_defs.read_text(encoding="utf-8", errors="replace").splitlines()
        out = []
        saw = False
        for line in lines:
            if re.match(r"^\s*#?\s*HOME_MODE\b", line):
                if not saw:
                    out.append("HOME_MODE\t0700")
                    saw = True
                continue
            out.append(line)
        if not saw:
            out.append("HOME_MODE\t0700")
        updated = "\n".join(out) + "\n"
        if updated != login_defs.read_text(encoding="utf-8", errors="replace"):
            login_defs.write_text(updated, encoding="utf-8")

    def _configure_security_baseline(self, installation):
        """Enforce 02_OS launch security defaults: ufw default-deny firewall & private home mode."""
        from pathlib import Path
        import re

        target_value = getattr(installation, "target", None)
        if not target_value:
            return
        target_root = Path(str(target_value))
        if not target_root.is_dir():
            return

        self._configure_login_defs(installation)

        # Configure ufw default-deny incoming / allow outgoing / deny routed and enable at boot.
        ufw_defaults = target_root / "etc/default/ufw"
        if ufw_defaults.is_file() and not ufw_defaults.is_symlink():
            desired_policies = {
                "DEFAULT_INPUT_POLICY": '"DROP"',
                "DEFAULT_OUTPUT_POLICY": '"ACCEPT"',
                "DEFAULT_FORWARD_POLICY": '"DROP"',
            }
            lines = ufw_defaults.read_text(encoding="utf-8", errors="replace").splitlines()
            seen = set()
            out = []
            for line in lines:
                replaced = False
                for key, val in desired_policies.items():
                    if re.match(rf"^\s*#?\s*{key}=", line):
                        if key not in seen:
                            out.append(f"{key}={val}")
                            seen.add(key)
                        replaced = True
                        break
                if not replaced:
                    out.append(line)
            for key, val in desired_policies.items():
                if key not in seen:
                    out.append(f"{key}={val}")
            ufw_defaults.write_text("\n".join(out) + "\n", encoding="utf-8")

        ufw_conf = target_root / "etc/ufw/ufw.conf"
        if ufw_conf.is_file() and not ufw_conf.is_symlink():
            lines = ufw_conf.read_text(encoding="utf-8", errors="replace").splitlines()
            out = []
            saw_enabled = False
            for line in lines:
                if re.match(r"^\s*#?\s*ENABLED=", line):
                    if not saw_enabled:
                        out.append("ENABLED=yes")
                        saw_enabled = True
                    continue
                out.append(line)
            if not saw_enabled:
                out.append("ENABLED=yes")
            ufw_conf.write_text("\n".join(out) + "\n", encoding="utf-8")

        ufw_unit = target_root / "usr/lib/systemd/system/ufw.service"
        ufw_wants = target_root / "etc/systemd/system/multi-user.target.wants/ufw.service"
        if _has_entry(ufw_unit) and not _is_masked_unit(target_root, "ufw.service") and not _has_entry(ufw_wants):
            enable = getattr(installation, "enable_service", None)
            if callable(enable):
                enable("ufw.service")
            if not _has_entry(ufw_wants):
                ufw_wants.parent.mkdir(parents=True, exist_ok=True)
                ufw_wants.symlink_to("/usr/lib/systemd/system/ufw.service")

    def _provision(self, installation):
        from pathlib import Path
        import subprocess

        target = str(installation.target)
        target_root = Path(target)
        os_release = target_root / "etc/os-release"
        dconf_db = target_root / "etc/dconf/db/local"
        if (
            os_release.is_file()
            and dconf_db.is_file()
            and getattr(installation, "_02os_provisioned_target", None) == target
        ):
            return
        command = ["/usr/local/bin/02os-provision"]
        if _has_signed_repository():
            command.append("--packaged")
        subprocess.check_call([*command, target])
        if os_release.is_file() and dconf_db.is_file():
            installation._02os_provisioned_target = target


def retitle_boot_text(text):
    """Retitle an owned generated entry; preserve arguments and paths."""
    import re

    label = re.compile(r"^(\s*(?:menuentry|submenu)\s+)(['\"])(.*?)\2")
    lines = []
    for line in text.splitlines(keepends=True):
        body = line.lstrip(" \t")
        title = body.startswith("title ") or body.startswith("title\t")
        match = label.match(line)
        if match:
            start, end = match.span(3)
            line = line[:start] + match.group(3).replace("Arch Linux", OS_TITLE, 1) + line[end:]
        elif (title or body.startswith("/Arch Linux") or body.startswith('"Arch Linux')) and "Arch Linux" in line:
            line = line.replace("Arch Linux", OS_TITLE, 1)
        lines.append(line)
    return "".join(lines)


def retitle_grub_text(text):
    """Only GRUB's local-kernel generators belong to this installation."""
    import re

    marker = re.compile(r"^### (BEGIN|END) /etc/grub\.d/(10_linux|15_uki) ###\s*$")
    owned = False
    lines = []
    for line in text.splitlines(keepends=True):
        match = marker.match(line)
        if match:
            owned = match.group(1) == "BEGIN"
        lines.append(retitle_boot_text(line) if owned else line)
    return "".join(lines)


def retitle_owned_boot_text(text, kernel_parameters, kind):
    """Preserve foreign stanzas even if a generated config includes them."""
    import re
    import shlex

    identity_keys = {"root", "rootflags", "cryptdevice", "rd.luks.name", "rd.luks.uuid"}
    identity = {parameter for parameter in kernel_parameters
                if parameter.partition("=")[0] in identity_keys}

    def owns(command_line):
        if not identity:
            return False
        try:
            tokens = set(shlex.split(command_line))
        except ValueError:
            return False
        actual = {token for token in tokens if token.partition("=")[0] in identity_keys}
        return actual == identity

    lines = text.splitlines(keepends=True)
    if kind == "systemd":
        options = next((line.split(None, 1)[1] for line in lines
                        if line.lstrip().startswith(("options ", "options\t"))), "")
        return retitle_boot_text(text) if owns(options) else text
    if kind == "refind":
        entry = re.compile(r'^\s*"[^"]*"\s+"([^"]*)"')
        return "".join(retitle_boot_text(line) if (match := entry.match(line)) and owns(match.group(1))
                       else line for line in lines)
    if kind == "limine":
        sections = []
        for line in lines:
            if line.lstrip().startswith("/") or not sections:
                sections.append([])
            sections[-1].append(line)
        result = []
        for section in sections:
            options = next((line.split(":", 1)[1] for line in section
                            if line.lstrip().startswith("cmdline:")), "")
            block = "".join(section)
            result.append(retitle_boot_text(block) if owns(options) else block)
        return "".join(result)
    return text


def build_systemd_fallback_entry_text(entry_text, kernel):
    """Derive a systemd-boot fallback BLS entry pointing to initramfs-<kernel>-fallback.img."""
    needle = f"initramfs-{kernel}.img"
    replacement = f"initramfs-{kernel}-fallback.img"
    if needle not in entry_text:
        return None
    out = []
    replaced_initrd = False
    for line in entry_text.splitlines(keepends=True):
        stripped = line.lstrip(" \t")
        if stripped.startswith(("title ", "title\t")):
            nl = "\n" if line.endswith("\n") else ""
            body = line.rstrip("\r\n")
            if "fallback" not in body.lower():
                if body.endswith(")"):
                    body = body[:-1] + ", fallback)"
                else:
                    body = body + " (fallback)"
            out.append(body + nl)
        elif stripped.startswith(("initrd ", "initrd\t")) and needle in line:
            out.append(line.replace(needle, replacement, 1))
            replaced_initrd = True
        else:
            out.append(line)
    return "".join(out) if replaced_initrd else None


def configure_systemd_boot_loader_text(text, timeout="0"):
    """Hide systemd-boot countdown on normal boot, keep firmware GOP mode, and disable kernel-cmdline editor.

    Hold Space during power-on (or run `systemctl reboot --boot-loader-menu=5`)
    to show the boot menu, fallback UKI, and firmware entry at any time.
    """
    out = []
    saw_timeout = False
    saw_console = False
    saw_editor = False
    for line in text.splitlines():
        stripped = line.lstrip()
        if stripped == "timeout" or stripped.startswith(("timeout ", "timeout\t")):
            if not saw_timeout:
                out.append(f"timeout {timeout}")
                saw_timeout = True
            continue
        if stripped == "console-mode" or stripped.startswith(("console-mode ", "console-mode\t")):
            if not saw_console:
                out.append("console-mode keep")
                saw_console = True
            continue
        if stripped == "editor" or stripped.startswith(("editor ", "editor\t")):
            if not saw_editor:
                out.append("editor no")
                saw_editor = True
            continue
        out.append(line)
    if not saw_timeout:
        out.append(f"timeout {timeout}")
    if not saw_console:
        out.append("console-mode keep")
    if not saw_editor:
        out.append("editor no")
    return "\n".join(out) + "\n"


def _add_02os_efistub_bootloader(installation, boot_partition, root, uki_enabled=False):
    # Derived from Archinstall 4.5, by the Archinstall contributors (GPL-3.0-only):
    # https://github.com/archlinux/archinstall/blob/4.5/archinstall/lib/installer.py
    # Full upstream file SHA-256:
    # 8a891c129a4baf266f60c0fe9cbbcc38b22c4e895c6708b3fabef0aea7abdea3
    # Modified 2026-10-08: per-instance adapter using the 02_OS firmware label.
    # Preserve package installation, hardware check, partition, loader, kernel
    # command line, UKI handling, and per-kernel creation. The upstream license
    # is retained in scripts/tests/fixtures/LICENSE.archinstall in this source tree.
    from archinstall.lib.command import SysCommand
    from archinstall.lib.disk.utils import get_parent_device_path
    from archinstall.lib.exceptions import HardwareIncompatibilityError
    from archinstall.lib.hardware import SysInfo

    installation.pacman.strap("efibootmgr")
    if not SysInfo.has_uefi():
        raise HardwareIncompatibilityError
    if not uki_enabled:
        loader = "/vmlinuz-{kernel}"
        entries = (r"initrd=\initramfs-{kernel}.img", *installation._get_kernel_params(root))
        cmdline = [" ".join(entries)]
    else:
        loader = "/EFI/Linux/arch-{kernel}.efi"
        cmdline = []
    parent_dev_path = get_parent_device_path(boot_partition.safe_dev_path)
    command = (
        "efibootmgr", "--create", "--disk", str(parent_dev_path),
        "--part", str(boot_partition.partn), "--label", OS_TITLE + " ({kernel})",
        "--loader", loader, "--unicode", *cmdline, "--verbose",
    )
    for kernel in installation.kernels:
        SysCommand([argument.format(kernel=kernel) for argument in command])
    installation._helper_flags["bootloader"] = "efistub"
