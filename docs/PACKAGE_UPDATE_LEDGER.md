# Package update implementation ledger

## Installed 2026.11.29 audit

| Component | Source and installed paths | Current ownership and update decisions |
| --- | --- | --- |
| Arch base, kernel, and tools | `profile/packages.x86_64`, installed package lists, Pacman config, and base install hooks | Arch owns these packages. Preserve core and extra, their trust policy, and full upgrades. |
| Chrome and Brave | `scripts/browser-packages`; package binaries and desktop launcher paths under `/opt` and `/usr` | Pacman owns both from image-local packages. The installed system had no sync repository for `google-chrome 158.0.8127.88-1` or `brave-bin 1.100.59-1`. Retain names and verify upstream signed metadata before repackaging. Browser preferences live in each user's home. |
| Rust runtime | `components/02-agent`; `02`, `02agent` and `02-agentd` in `/usr/bin`, helpers and provenance in `/usr/lib/02-agent`, user unit and generator in `/usr/lib/systemd` | These were unmanaged. `02os-agent-runtime` owns the payload and enables the per-user daemon without any root service or automatic restart. The package transaction leaves the runtime's XDG data, cache and configuration directories out of its payload. |
| First-party desktop assets | `profile/airootfs`; GNOME `@02os` extensions, wallpapers, `02-OS` icons, Plymouth theme, dconf defaults, zram and performance settings | The provisioner copied unowned files. `02os-desktop` owns these files and declares configuration backups. Its package script regenerates the dconf and icon caches. Desktop licensing for redistributed assets needs review. |
| Third-party desktop integrations | `profile/airootfs/usr/share/gnome-shell/extensions` and associated desktop helpers and schemas | Dash to Dock, Pop Shell, Flourish and Compiz retain their existing provisioning and compatibility checks. Separate package ownership and licensing are pending. |
| Boot, system identity and live installer | The Archinstall plugin configures initramfs, Plymouth and EFI boot titles. `filesystem` owns `/usr/lib/os-release`; `plymouth` owns `/etc/plymouth/plymouthd.conf`. | Keep existing installer boot code and avoid adding these Arch-owned paths to a downstream package. Existing ext4 and LUKS2 installations require boot tests. The existing 02_OS image identity is separate from package version. |
| Release machinery | `build.sh`, profile copy, source and ISO manifests, browser resolver and release scripts | The opt-in signed ISO consumes an immutable generation. The signed release JSON carries package versions and checksums for release consumers. Current production release workflows and website are outside the local development release. |

The read-only installed audit found matching CLI and daemon SHA-256 digests
for runtime source revision `260fb4f89625cb4137a5af87925501f5ea2ba4a8`. The
migration inventory is limited to version 2026.11.29. It contains only the
hashes, link targets and modes needed to validate collisions. A user-modified
file or an unrelated package owner blocks automated migration.

## Executed checks

| Check | Result and scope |
| --- | --- |
| Read-only installed-system audit | Confirmed Arch-only sync repositories, the two foreign browsers, unowned runtime and desktop paths, and Arch-owned identity and Plymouth paths. |
| Signed repository and browser transaction | Native Pacman in a disposable Arch root installed signed synthetic packages, then upgraded both browser packages and preserved preferences. Unknown-key metadata and a byte-tampered package failed verification. Repository staging refused a downgrade, a changed same-version archive, and promotion of altered metadata. |
| Installed migration mechanics | Real Pacman in a disposable Arch root migrated selected files from the installed 2026.11.29 system using synthetic downstream packages. It preserved browser preferences and exact backups, rejected local modifications and unrelated ownership, verified completed package ownership, restored files after an injected failure, and passed a retry. |
| ISO staging | Tested signature and artifact checks with a signed five-package fixture. The staging helper removed conflicting overlay copies, preserved the live installer favorite, and rejected the wrong fingerprint and a changed database. |
| Static validation | Shell and Python syntax, native PKGBUILD metadata parsing, and first-party package payload assembly with local fixtures. |

Disposable signing used test OpenPGP signatures because this sandbox could not
start a GnuPG agent. Native Pacman and GnuPG public verification were used for
the transaction tests. Docker socket access was denied, GitHub shell DNS failed,
and QEMU/KVM were unavailable. This blocked clean Cargo and vendor builds, a
bootable ISO build, and a real upgrade of an installed release.

## Remaining release gates and external setup

- Build the actual Rust, desktop and both vendor packages in the clean Arch
  workflow. Record the image digest, dependency versions and license grants.
- Test a genuine previous release in disposable ext4 and LUKS2 UEFI VMs. Cover
  GNOME and browser startup, settings, agent state and protocol compatibility,
  an active daemon at upgrade time, and fresh and installed artifact parity.
- Exercise network loss, low disk space, failed hooks and data migrations,
  interrupted Pacman transactions, a failed kernel boot, and rescue on
  encrypted storage. The preset helper now keeps a distinct fallback UKI, and
  that behavior is unit-tested. A disposable VM boot of a deliberately
  unusable kernel update is still unexecuted. Evaluate future Btrfs or atomic
  approaches, including the separate EFI volume.
- Choose and approve production HTTPS hosting, the signing identity, trust
  bootstrap and `02os-keyring`, key rotation and revocation, protected CI signing,
  and stable channel publication. Verify freshness and artifact retention at
  the origin and through any caches. The local tooling never publishes
  production artifacts.
- Implement and verify the privileged updater with its D-Bus and Polkit
  surface, isolated planning, progress, history and recovery commands. Build
  the GTK4 updater after the backend and recovery gates pass. Current installed
  updates use Pacman directly.
