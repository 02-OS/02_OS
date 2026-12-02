"""Draw the 02_OS unified-kernel splash from the canonical cyan 02 mark.

systemd-stub shows this BMP before Plymouth starts. Rendering from the same
02-zero-portal logo.png and #f9f9f7 portal backdrop keeps UKI -> Plymouth ->
GDM visually seamless with zero Arch splash.
"""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RENDERER_PATH = ROOT / "scripts/boot-animation/render_boot_splash.py"
DEFAULT_LOGO = ROOT / "profile/airootfs/usr/share/plymouth/themes/02-zero-portal/logo.png"
DEFAULT_SPEC = ROOT / "scripts/boot-animation/portal-spec.json"
DEFAULT_TARGET = ROOT / "profile/airootfs/usr/share/02os/boot-splash.bmp"


def _load_renderer():
    spec = importlib.util.spec_from_file_location("_02os_render_boot_splash", RENDERER_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_RENDERER = _load_renderer()
WIDTH = _RENDERER.WIDTH
HEIGHT = _RENDERER.HEIGHT
BACKGROUND = _RENDERER.DEFAULT_BACKDROP


def render_boot_splash(width=WIDTH, height=HEIGHT, logo_path=DEFAULT_LOGO, spec_path=DEFAULT_SPEC):
    return _RENDERER.render_boot_splash(
        logo_path=Path(logo_path),
        width=width,
        height=height,
        spec_path=Path(spec_path),
    )


def write_boot_splash(path=DEFAULT_TARGET):
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(render_boot_splash())


if __name__ == "__main__":
    import sys

    target = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_TARGET
    write_boot_splash(target)
