# 02 boot animation

Self-contained UKI splash, Plymouth theme, and GDM handoff for the 02 Zero Portal. Drop the `airootfs/` tree into an archiso profile, or run `install-into.sh`. GDM dconf activation (`etc/dconf/profile/gdm` and `etc/dconf/db/gdm.d/00-02os-branding`) is supplied by `02-OS/appearance` / `02-OS/02_OS`.

The sequence is the cyan 02 mark (`boot-splash.bmp` in `systemd-stub` -> `02-zero-portal` in Plymouth), the 2 slipping behind the 0, then the tall oval 0 expanding in place. Plymouth theme `02-zero-portal` plays in the initramfs. The `02-zero-portal@02os` GNOME Shell extension finishes the same motion over the real GDM login. It does not turn the 0 into a ring.

## Layout

```
02-logo.svg                  approved vector mark
portal-spec.json             canonical portal geometry, backdrop, and timing spec
generate_assets.py           regenerates logo.png, motion.js, plymouth backdrop, and boot-splash.bmp
render_boot_splash.py        renders unified-kernel boot-splash.bmp from logo.png (stdlib-only)
render_lock_field.py         renders quantized greeter field from a wallpaper
check_native.c               native Plymouth script plugin probe
install-into.sh              copy airootfs/ onto an AIROOTFS / root filesystem
airootfs/                    archiso payload (Plymouth theme, GDM extension, UKI boot-splash.bmp)
```

## Install

Copy the payload into an archiso `airootfs/` (must contain `etc/` and `usr/`):

```bash
./install-into.sh /path/to/profile/airootfs
python3 render_lock_field.py \
  --wallpaper /path/to/profile/airootfs/usr/share/backgrounds/02os/desktop.jpg \
  --output /path/to/profile/airootfs/usr/share/backgrounds/02os/portal-halo.png
```

Or install and activate directly on a live system root (or chrootable installed root with `arch-chroot`):

```bash
./install-into.sh --activate /
```

`render_lock_field.py` needs Pillow and numpy (and supports `--width` / `--height`, defaulting to `portal-spec.json`). The ISO can ship the committed `portal-halo.png` when those libraries are absent. `generate_assets.py` needs pycairo and Pillow, and is only for editing the mark or `portal-spec.json`.

### Post-install configuration

Plymouth must be in `/etc/mkinitcpio.conf` `HOOKS` after `kms` and before any `encrypt` / `sd-encrypt` hook. On the target or installed system, run:

```bash
plymouth-set-default-theme 02-zero-portal
mkinitcpio -P
systemd-tmpfiles --create /usr/lib/tmpfiles.d/02os-zero-portal.conf
dconf update
```

## Verify

- Check GNOME Shell extension JS syntax:
  ```bash
  node --check airootfs/usr/share/gnome-shell/extensions/02-zero-portal@02os/extension.js
  node --check airootfs/usr/share/gnome-shell/extensions/02-zero-portal@02os/motion.js
  ```
- Regenerate assets deterministically from `02-logo.svg` and `portal-spec.json`:
  ```bash
  python3 generate_assets.py
  python3 render_boot_splash.py --check
  python3 render_lock_field.py --wallpaper /path/to/desktop.jpg --output airootfs/usr/share/backgrounds/02os/portal-halo.png
  ```
- Compile and run `check_native.c` using the vendored Plymouth script headers (`include/plymouth-script`) and your distro's `script.so` (`/usr/lib/plymouth/script.so` on Arch Linux, `/usr/lib/x86_64-linux-gnu/plymouth/script.so` on Debian/Ubuntu):
  ```bash
  cc -O2 -Wall -Wextra -Werror check_native.c -o check_native \
    -Iinclude/plymouth-script \
    /usr/lib/plymouth/script.so \
    -l:libply.so.5 -l:libply-splash-core.so.5 -l:libply-splash-graphics.so.5 \
    $(pkg-config --cflags --libs cairo) -lm
  ./check_native airootfs/usr/share/plymouth/themes/02-zero-portal 0
  ./check_native airootfs/usr/share/plymouth/themes/02-zero-portal 1
  ```
