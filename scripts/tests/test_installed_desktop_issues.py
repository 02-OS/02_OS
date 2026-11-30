"""Installed-session checks for issues 171, 172, 173, and 176."""
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[2]
OVERLAY = ROOT / "profile/airootfs"
CHECK = OVERLAY / "usr/local/bin/02os-check-installed-session"
SPLASH_SCRIPT = OVERLAY / "usr/local/bin/02os-apply-boot-splash"
LAUNCHER = OVERLAY / "usr/local/bin/pop-launcher"
README = ROOT / "README.md"


def load_module(path, name):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    previous = sys.dont_write_bytecode
    try:
        sys.dont_write_bytecode = True
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


def package_names(path):
    names = []
    for raw in path.read_text().splitlines():
        line = raw.split("#", 1)[0].strip()
        if line:
            names.append(line)
    return names


def write_desktop(path, name, generic="", keywords="", executable="true"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={name}\n"
        f"GenericName={generic}\n"
        f"Keywords={keywords}\n"
        f"Exec={executable}\n",
        encoding="utf-8",
    )


def run_search(data_dirs, query):
    env = os.environ.copy()
    env["XDG_DATA_HOME"] = str(data_dirs / "unused-home")
    env["XDG_DATA_DIRS"] = str(data_dirs)
    result = subprocess.run(
        [str(LAUNCHER)],
        input=json.dumps({"Search": query}) + "\n\"Exit\"\n",
        text=True,
        capture_output=True,
        env=env,
        timeout=10,
        check=False,
    )
    names = []
    for line in result.stdout.splitlines():
        if not line.strip():
            continue
        payload = json.loads(line)
        if "Update" in payload:
            names = [row["name"] for row in payload["Update"]]
    return result, names


ARCH_PRESET = """\
# mkinitcpio preset file for the 'linux' package

ALL_config="/etc/mkinitcpio.conf"
ALL_kver="/boot/vmlinuz-linux"

PRESETS=('default' 'fallback')

default_config="/etc/mkinitcpio.conf"
default_image="/boot/initramfs-linux.img"
default_uki="/efi/EFI/Linux/arch-linux.efi"
default_options="--splash /usr/share/systemd/bootctl/splash-arch.bmp"

fallback_config="/etc/mkinitcpio.conf"
fallback_image="/boot/initramfs-linux-fallback.img"
fallback_uki="/efi/EFI/Linux/arch-linux-fallback.efi"
fallback_options="-S autodetect --splash /usr/share/systemd/bootctl/splash-arch.bmp"
"""


class InstalledDesktopIssueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.session = load_module(CHECK, "installed_session_check")
        cls.splash = load_module(ROOT / "scripts/boot_splash.py", "boot_splash")

    def test_appearance_variant_02_dock_and_top_panel_twice(self):
        first = self.session.check_appearance(OVERLAY)
        second = self.session.check_appearance(OVERLAY)
        self.assertEqual(first, "02")
        self.assertEqual(second, first)
        variant = (OVERLAY / "etc/dconf/db/local.d/10-variant").read_text()
        self.assertIn("autohide=true", variant)
        self.assertIn("dock-fixed=false", variant)
        self.assertIn("dock-position='BOTTOM'", variant)
        self.assertNotIn("['<Super>Up']", variant)
        base = (OVERLAY / "etc/dconf/db/local.d/00-02os").read_text()
        self.assertIn("clock-show-weekday=true", base)
        self.assertIn("toggle-maximized=['<Super>m']", base)

    def test_boot_splash_replaces_arch_bitmap_and_survives_a_second_rebuild(self):
        committed = (OVERLAY / "usr/share/02os/boot-splash.bmp").read_bytes()
        self.assertEqual(committed, self.splash.render_boot_splash())
        self.assertTrue(committed.startswith(b"BM"))
        self.assertNotIn(b"Arch", committed)
        with tempfile.TemporaryDirectory(prefix="02os-splash-") as tmp:
            root = Path(tmp)
            splash = root / "usr/share/02os/boot-splash.bmp"
            splash.parent.mkdir(parents=True)
            shutil.copyfile(OVERLAY / "usr/share/02os/boot-splash.bmp", splash)
            preset = root / "etc/mkinitcpio.d/linux.preset"
            preset.parent.mkdir(parents=True)
            preset.write_text(ARCH_PRESET)
            custom = root / "etc/mkinitcpio.d/custom.preset"
            custom.write_text('default_options="--splash /usr/share/custom/mark.bmp"\n')
            bare = root / "etc/mkinitcpio.d/linux-lts.preset"
            bare.write_text('default_options=""\n')
            for _ in range(2):
                result = subprocess.run([str(SPLASH_SCRIPT), str(root)], text=True, capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
            text = preset.read_text()
            self.assertNotIn("splash-arch.bmp", text)
            self.assertEqual(text.count("/usr/share/02os/boot-splash.bmp"), 2)
            self.assertIn("--splash /usr/share/custom/mark.bmp", custom.read_text())
            self.assertNotIn("splash-arch.bmp", custom.read_text())
            self.assertIn("--splash /usr/share/02os/boot-splash.bmp", bare.read_text())
            again = preset.read_text()
            subprocess.run([str(SPLASH_SCRIPT), str(root)], check=True, timeout=10)
            self.assertEqual(preset.read_text(), again)
            self.assertEqual(self.session.check_boot_splash(root), "splash-presets:3")
            self.assertEqual(self.session.check_boot_splash(root), "splash-presets:3")

    def test_commented_fallback_uki_becomes_a_separate_recovery_entry(self):
        commented = """\
PRESETS=('default')
default_uki="/efi/EFI/Linux/arch-linux.efi"
default_image="/boot/initramfs-linux.img"
default_options="--splash /usr/share/systemd/bootctl/splash-arch.bmp"
#fallback_uki="/efi/EFI/Linux/arch-linux-fallback.efi"
#fallback_options="-S autodetect --splash /usr/share/systemd/bootctl/splash-arch.bmp"
"""
        with tempfile.TemporaryDirectory(prefix="02os-fallback-") as tmp:
            root = Path(tmp)
            splash = root / "usr/share/02os/boot-splash.bmp"
            splash.parent.mkdir(parents=True)
            shutil.copyfile(OVERLAY / "usr/share/02os/boot-splash.bmp", splash)
            preset = root / "etc/mkinitcpio.d/linux.preset"
            preset.parent.mkdir(parents=True)
            preset.write_text(commented)
            for _ in range(2):
                result = subprocess.run([str(SPLASH_SCRIPT), str(root)], text=True, capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
            text = preset.read_text()
            self.assertIn("PRESETS=('default' 'fallback')", text)
            self.assertNotIn("splash-arch.bmp", text)
            self.assertIn('fallback_uki="/efi/EFI/Linux/arch-linux-fallback.efi"', text)
            self.assertIn("-S autodetect", text)
            self.assertNotIn("\n#fallback_", text)
            first = text
            subprocess.run([str(SPLASH_SCRIPT), str(root)], check=True, timeout=10)
            self.assertEqual(preset.read_text(), first)
            self.assertEqual(self.session.check_boot_splash(root), "splash-presets:1")

    def test_live_archiso_preset_is_not_a_uki_splash(self):
        live = (OVERLAY / "etc/mkinitcpio.d/linux.preset").read_text()
        self.assertNotIn("splash-arch.bmp", live)
        self.assertIn("archiso", live)
        theme = (OVERLAY / "etc/plymouth/plymouthd.conf").read_text()
        self.assertIn("Theme=02-zero-portal", theme)
        script = (OVERLAY / "usr/share/plymouth/themes/02-zero-portal/02-zero-portal.script").read_text()
        self.assertIn('Image("logo.png")', script)
        self.assertNotIn("zorin", script.casefold())

    def test_firmware_plugin_requires_fwupd_and_libfwupd(self):
        iso = package_names(ROOT / "profile/packages.x86_64")
        installed = package_names(OVERLAY / "usr/local/share/02os/installed-packages.txt")
        self.assertIn("fwupd", iso)
        self.assertIn("fwupd", installed)
        hook = (OVERLAY / "usr/share/libalpm/hooks/50-02os-boot-splash.hook").read_text()
        self.assertIn("When = PostTransaction", hook)
        self.assertLess("50-02os-boot-splash.hook", "90-mkinitcpio-install.hook")
        with tempfile.TemporaryDirectory(prefix="02os-fwupd-") as tmp:
            root = Path(tmp)
            database = root / "var/lib/pacman/local"
            (database / "fwupd-2.0.19-1").mkdir(parents=True)
            (database / "gnome-software-51.1-1").mkdir()
            (database / "fwupd-efi-1.8-1").mkdir()
            plugin = root / "usr/lib/gnome-software/plugins-21/libgs_plugin_fwupd.so"
            plugin.parent.mkdir(parents=True)
            plugin.write_bytes(b"plugin")
            with self.assertRaisesRegex(ValueError, "libfwupd.so.3"):
                self.session.check_firmware(root)
            library = root / "usr/lib/libfwupd.so.3"
            library.write_bytes(b"lib")
            self.assertEqual(self.session.check_firmware(root), "firmware-plugin-loaded")
            self.assertEqual(self.session.check_firmware(root), "firmware-plugin-loaded")
            shutil.rmtree(database / "fwupd-2.0.19-1")
            with self.assertRaisesRegex(ValueError, "fwupd is not installed"):
                self.session.check_firmware(root)

    def test_launcher_walkthrough_twice(self):
        readme = README.read_text()
        self.assertIn("**Super+A**", readme)
        self.assertIn("**Super+/**", readme)
        self.assertIn("nine-dot", readme)
        self.assertIn("bottom edge", readme)
        self.assertIn("top panel", readme.casefold())
        shortcuts = (OVERLAY / "usr/local/bin/pop-shell-shortcuts").read_text()
        self.assertIn("Super + /", shortcuts)
        self.assertIn("Super + A", shortcuts)
        schema = (OVERLAY / "usr/share/glib-2.0/schemas/org.gnome.shell.extensions.pop-shell.gschema.xml").read_text()
        self.assertIn("<Super>slash", schema)
        panel = (OVERLAY / "usr/share/gnome-shell/extensions/pop-shell@system76.com/panel_settings.js").read_text()
        self.assertIn("Super + /", panel)
        with tempfile.TemporaryDirectory(prefix="02os-launcher-walk-") as tmp:
            root = Path(tmp)
            apps = root / "applications"
            write_desktop(apps / "org.gnome.Nautilus.desktop", "Files", "File Manager", "folder;manager;")
            write_desktop(apps / "org.gnome.Console.desktop", "Console", "Terminal", "shell;prompt;command;")
            write_desktop(apps / "org.gnome.Settings.desktop", "Settings", "Control Center", "preferences;")
            write_desktop(apps / "org.example.UniqueLaunch.desktop", "02OS_LAUNCH_UNIQUE", "02OS_GENERIC_UNIQUE")
            write_desktop(root / "gnome" / "autostart" / "noise.desktop", "02OS_SHOULD_NOT_APPEAR")
            for _ in range(2):
                files_result, files = run_search(root, "files")
                terminal_result, terminal = run_search(root, "terminal")
                settings_result, settings = run_search(root, "settings")
                unique_result, unique = run_search(root, "02os_launch_unique")
                hidden_result, hidden = run_search(root, "02os_should_not_appear")
                missing_result, missing = run_search(root, "zzznomatch-02os")
                self.assertEqual(files_result.returncode, 0, files_result.stderr)
                self.assertEqual(terminal_result.returncode, 0, terminal_result.stderr)
                self.assertEqual(settings_result.returncode, 0, settings_result.stderr)
                self.assertEqual(unique_result.returncode, 0, unique_result.stderr)
                self.assertEqual(hidden_result.returncode, 0, hidden_result.stderr)
                self.assertEqual(missing_result.returncode, 0, missing_result.stderr)
                self.assertIn("Files", files)
                self.assertIn("Console", terminal)
                self.assertIn("Settings", settings)
                self.assertEqual(unique, ["02OS_LAUNCH_UNIQUE"])
                self.assertEqual(hidden, [])
                self.assertEqual(missing, [])
                self.assertNotIn("02OS_SHOULD_NOT_APPEAR", files + terminal + settings + unique)
            started = time.monotonic()
            for index in range(200):
                write_desktop(apps / f"extra-{index}.desktop", f"Extra Application {index}")
            _, crowded = run_search(root, "extra application 199")
            elapsed = time.monotonic() - started
            self.assertEqual(crowded, ["Extra Application 199"])
            self.assertLess(elapsed, 2.0, "first crowded launcher search was too slow")
            _, crowded_again = run_search(root, "extra application 199")
            self.assertEqual(crowded_again, crowded)
        self.assertEqual(self.session.check_launcher(OVERLAY), "launcher-ready")
        self.assertEqual(self.session.check_launcher(OVERLAY), "launcher-ready")

    def test_full_session_check_on_the_image_tree_twice(self):
        first = self.session.check(OVERLAY)
        second = self.session.check(OVERLAY)
        self.assertEqual(first, second)
        self.assertEqual(first["appearance"], "02")
        self.assertEqual(first["launcher"], "launcher-ready")
        self.assertEqual(first["firmware"], "firmware-plugin-absent")
        self.assertTrue(first["boot"].startswith("splash-"))


if __name__ == "__main__":
    unittest.main()
