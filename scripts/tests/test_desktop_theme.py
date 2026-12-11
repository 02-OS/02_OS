"""Check the dock artwork and all sources of GNOME Shell preset CSS."""

from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
OVERLAY = ROOT / "profile/airootfs"
GENERATOR = ROOT / "scripts/icon-generator"
LOGO = ROOT / "scripts/boot-animation/02-logo.svg"
APPS = OVERLAY / "usr/share/icons/02-OS/scalable/apps"


class DesktopThemeTests(unittest.TestCase):
    def test_quick_settings_in_presets_and_default_stylesheets(self):
        presets = OVERLAY / "usr/share/02os/appearance"
        for variant in ("01", "02", "03"):
            css = (presets / variant / "shell.css").read_text()
            for token in (".quick-toggle-menu-button:ltr", ".quick-toggle-menu-button:rtl",
                          ".quick-toggle-menu-button:checked", ".quick-toggle-separator",
                          ".o2os-light .quick-settings", "-barlevel-active-background-color"):
                self.assertIn(token, css, variant)
        variant = (OVERLAY / "etc/02os/appearance").read_text().strip()
        default = (presets / variant / "shell.css").read_bytes()
        for path in ("etc/skel/.config/gnome-shell/gnome-shell.css",
                     "usr/share/gnome-shell/theme/02os/gnome-shell.css",
                     "usr/share/gnome-shell/extensions/02-shell-theme@02os/stylesheet.css"):
            self.assertEqual((OVERLAY / path).read_bytes(), default, path)

    def test_dock_launchers_survive_regeneration(self):
        # Regenerate away from the checkout, including the browser-only path.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root / GENERATOR.relative_to(ROOT)
            shutil.copytree(GENERATOR, script)
            logo = root / LOGO.relative_to(ROOT)
            logo.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(LOGO, logo)
            apps = root / APPS.relative_to(ROOT)
            apps.mkdir(parents=True)
            # A rebuild over an old profile must never write through these links.
            for name, old in (("org.gnome.Console", "kitty"), ("org.gnome.Nautilus", "thunar")):
                (apps / f"{name}.svg").symlink_to(f"{old}.svg")
            for args in ([], ["--browsers-only"]):
                subprocess.run([sys.executable, str(script / "generate_full_icon_pack.py"), *args],
                               check=True, capture_output=True, timeout=60)
                for name in ("org.gnome.Console", "org.gnome.Nautilus", "org.gnome.Settings",
                             "google-chrome", "brave-browser"):
                    file = f"{name}.svg"
                    self.assertEqual((apps / file).read_bytes(), (APPS / file).read_bytes(), name)
                    self.assertNotIn("top-gloss", (apps / file).read_text(), name)
                for alias, target in (("nautilus", "org.gnome.Nautilus"),
                                      ("utilities-terminal", "org.gnome.Console"),
                                      ("org.gnome.Settings", "gnome-control-center"),
                                      ("com.google.Chrome", "google-chrome"),
                                      ("com.brave.Browser", "brave-browser")):
                    for folder in (apps, APPS):
                        self.assertEqual((folder / f"{alias}.svg").readlink(), Path(f"{target}.svg"))
                for name in ("org.gnome.Console", "org.gnome.Nautilus"):
                    self.assertFalse((apps / f"{name}.svg").is_symlink())
                for name in ("google-chrome", "brave-browser"):
                    svg = ET.parse(apps / f"{name}.svg")
                    self.assertIsNone(svg.find(".//{*}rect"))
