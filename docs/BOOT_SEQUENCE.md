# 02_OS Boot Sequence Architecture

## Target Normal Boot Flow

`Manufacturer UEFI logo -> Full-screen Plymouth 02-zero-portal splash -> GDM Zero Portal reveal -> Login screen`

There is **one** `02` logo presentation per boot, **no** visible bootloader menu during ordinary startup, **no** Arch Linux splash bitmap, and **no** early rectangular `systemd-stub` `.splash` box.

## Root Causes Resolved (Verified on Physical UEFI Hardware)

Audit baseline captured on physical Acer laptop (`INSYDE UEFI 2.70`, AMD Lucienne `amdgpu` `1920x1080`, `systemd-boot 262.2`, `systemd-stub 262.2`):

| Issue | Before | Verified Root Cause | Durable Fix |
| :--- | :--- | :--- | :--- |
| Visible bootloader menu | `systemd-boot` text menu + countdown (`4.47s` in loader) | `archinstall` wrote nonzero `timeout` into `/boot/loader/loader.conf` | `archinstall_plugin.py` + `02os-configure-boot-loader` set `timeout 0` and `console-mode keep` while preserving `default`, `editor`, fallback entries, and firmware entry |
| Rectangular white `02` splash surrounded by black | `640x360` `#f9f9f7` box centered on `1920x1080` black screen | `mkinitcpio --splash` embedded a `.splash` PE section; `systemd-stub` blits it centered over a black GOP framebuffer instead of filling the display | `02os-apply-boot-splash` strips all `--splash` flags and disables `*_splash` directives across `/etc/mkinitcpio.d/*.preset` (both initial install and via `50-`/`95-` pacman hooks) |
| Duplicate `02` logo | Early boxed `02` logo followed by black KMS switch then full-screen `02` logo | `systemd-stub` `.splash` rendered logo #1 before KMS; Plymouth `02-zero-portal` rendered logo #2 after KMS | Plymouth `02-zero-portal` is the sole full-screen splash owner (`Theme=02-zero-portal`, `ShowDelay=0`, `DeviceTimeout=5`) |
| Prolonged bright white glare rectangle | Camera-overexposed white box held for ~9.5s | Small bright `#f9f9f7` box surrounded by black triggered camera auto-exposure while initramfs waited on hardware probe (e.g. `5.98s` SD-card `mmcblk0` settle) | Eliminated with the UKI `.splash` PE section |
| Console/mode-switch flicker | Extra GOP mode change & cursor/log noise | Missing `console-mode keep` and silent kernel params | `console-mode keep` + `quiet splash loglevel=3 rd.systemd.show_status=auto rd.udev.log_level=3 vt.global_cursor_default=0` |

## Accessing Recovery, Fallback Kernel, and Firmware Setup

Hiding the menu on normal startup does **not** remove recovery entries:
- **Separate fallback recovery image (`-S autodetect`)** is automatically generated alongside the default image for both UKI (`/boot/EFI/Linux/arch-linux-fallback.efi`) and non-UKI BLS (`/boot/initramfs-linux-fallback.img` + `02_OS (linux, fallback)` loader entry) installs. After booting the fallback entry, repair the default image with `sudo mkinitcpio -P && sudo reboot`.
- **From power-on:** Hold **`Space`** (or press `Space` / `Down` during firmware handoff) to open the `systemd-boot` menu with `02_OS`, fallback recovery entry, and `Reboot Into Firmware Interface`.
- **From a running session:**
  - Show menu once on next reboot: `systemctl reboot --boot-loader-menu=5`
  - Enter UEFI firmware settings: `systemctl reboot --firmware-setup`
  - Re-enable a persistent countdown (e.g. 3 seconds): `sudo 02os-configure-boot-loader --timeout 3`

## Boot Timing Notes

On the audited physical laptop (`systemd-analyze`):
- **Before:** `3.73s` firmware + `4.47s` loader + `10.21s` kernel/initramfs + `9.71s` userspace (`gdm` started at `+2.5s`, `plymouth-quit-wait` completed at `+6.2s`, `02-zero-portal` animation `2.6s`).
  - `loader` (`4.47s`) drops to ~`0.1s` with `timeout 0`.
  - `kernel/initramfs` included `5.98s` (`3.43s -> 9.41s`) waiting for a slow removable SD card (`mmc0: SS32G`) during initramfs `udevadm settle`. Removing an idle slow SD card cuts ~6s from early boot.
  - `NetworkManager-wait-online.service` (`6.0s`) only gates `network-online.target` (`docker.service`), not `gdm.service`.
