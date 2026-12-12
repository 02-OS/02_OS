# Package updates and recovery

This is a development workflow for issues [#174](https://github.com/02-OS/02_OS/issues/174)
and [#177](https://github.com/02-OS/02_OS/issues/177). The repository and migration
use native Pacman transactions. Production signing, hosting, and the real
installed-image release tests are pending.

## Build a local signed repository

Use an Arch workstation with Git, Docker, GnuPG, `pacman`, `repo-add`,
`bsdtar` and Python 3.11 or newer. The builders use separate disposable Arch
containers and require network access to Arch and the verified vendor origins.
Build from a clean checkout of the revision you want to test. Pick a new,
monotonically increasing version for each changed package. A package's
filename, bytes, and signature identify an immutable artifact.

Create and export a testing-only key as your regular user. GnuPG will prompt
for a passphrase. Record the full primary fingerprint from the listing. Keep
the private keyring out of the source checkout and out of Docker.

```bash
export GNUPGHOME="$(mktemp -d)"
chmod 700 "$GNUPGHOME"
gpg --quick-generate-key '02_OS disposable development signing' ed25519 sign 30d
gpg --list-keys --with-fingerprint
# Set fingerprint to the full primary fingerprint displayed above.
gpg --armor --export "$fingerprint" > "$HOME/02os-dev-signing-key.asc"
```

Use an output directory outside the checkout. For an initial repository, build
all five packages. The browser builder resolves vendor releases using the
pinned vendor keys and verifies the package download hashes before repackaging.

```bash
work="$(mktemp -d)"
version=2026.11.30
bash scripts/build-02os-packages.sh "$version" "$work/first-party"
bash scripts/build-browser-packages.sh --package-only --output "$work/browsers"
OS02_SOURCE_REVISION="$(cat "$work/first-party/source-revision")" \
OS02_BROWSER_PROVENANCE="$work/browsers/browser-manifest.json" \
  python3 scripts/build-package-repo.py "$work/repo" "$version" "$fingerprint" \
  "$work/first-party/"*.pkg.tar.zst "$work/browsers/"*.pkg.tar.zst
```

For an independent runtime update, pass `02os-agent-runtime` after the output
directory in the first-party build command. To try uncommitted source in your
VM, set `OS02_PACKAGE_WORKTREE=1` for the first-party build and use a
development-only version and repository. The runtime records the base commit,
worktree flag, and source archive checksum in its provenance. Assemble the next complete
repository using the new archive and the unchanged archives and signatures
from the active generation. Use the browser build manifest that matches the
browser archives byte for byte. A vendor package whose version is unchanged
keeps its previous archive, signature, and matching provenance. Inspect a
newer release's signed `release.json` and package versions before promotion.

Testing is staged at `$work/repo/testing`. After testing the exact generation,
promote it by name. Promotion verifies the artifacts again and changes the
local stable pointer.

```bash
python3 scripts/build-package-repo.py --promote "$work/repo" "$version" "$fingerprint"
```

## Test an in-place upgrade of 2026.11.29

Use a disposable VM installed from the previous release and take a snapshot.
Use the account fixture described in [VM testing](VM_TESTING.md). Copy the
source checkout, the complete immutable signed generation, and the public key
to the VM. Keep the generation in a read-only directory whose parents are
traversable by Pacman's download user. Obtain the complete key fingerprint
independently from the signer, compare it to the key file, and explicitly
enroll it in the VM's Pacman keyring.

```bash
gpg --show-keys --with-fingerprint /path/to/02os-dev-signing-key.asc
sudo pacman-key --add /path/to/02os-dev-signing-key.asc
sudo pacman-key --lsign-key "$fingerprint"
sudoedit /etc/pacman.conf
```

Add this section immediately before the Arch repositories, using the real
absolute path to the copied generation. Ordinary Arch mirrors remain configured
with their existing trust policy.

```ini
[02os]
SigLevel = Required TrustedOnly
Server = file:///srv/02os/generations/2026.11.30
```

From the checkout, run the dry run first. It stops on unknown system files, a
downgrade, another package's ownership, or a signature failure. Copy the
migration summary into the VM test record. After reviewing the plan, run the
same command with `--apply`. The migration preserves known legacy files in a
journaled backup under `/var/lib/02os/package-migration`.

```bash
generation=/srv/02os/generations/2026.11.30
sudo python3 scripts/migrate-installed-packages.py \
  --repo-dir "$generation" --signing-fingerprint "$fingerprint"
sudo python3 scripts/migrate-installed-packages.py \
  --repo-dir "$generation" --signing-fingerprint "$fingerprint" --apply
pacman -Q 02os-base 02os-agent-runtime 02os-desktop google-chrome brave-bin
pacman -Qo /usr/bin/02 /usr/bin/02-agentd /usr/share/icons/02-OS/index.theme
```

If the dry run reports a locally modified file, save and review it separately.
The migration requires release-matching copies to take ownership. Pacman
retains subsequent changes to package-managed configuration and may write
`.pacnew` files for review. An interrupted migration can be rerun with the
same signed generation. Use `--restore` to restore missing, still-unowned files
from an incomplete migration. Once Pacman has claimed a path, inspect the
package transaction and backup before attempting repairs.

After migration, a normal `sudo pacman -Syu` takes signed updates from the
configured repository. To test another immutable generation, update the
configured URL and run the same full upgrade. Test browser startup and
preferences, login, desktop settings, agent context and background indexing.
Use `pacman -Q` for installed versions, `/etc/os-release` for image identity,
`/usr/lib/02-agent/SOURCE_REVISION` for runtime build provenance, and
`/var/log/pacman.log` for committed transactions. A signature authenticates an
artifact and does not establish its freshness. Pacman does not provide a
separate expiry or anti-replay policy for this repository.

The daemon remains a per-user process. Package changes do not force a restart
of an active agent task. Finish work before upgrading the runtime, then run
`systemctl --user daemon-reload` and
`systemctl --user restart 02-agentd.service` before using the new CLI against
the daemon. Plan to sign out and back in after desktop upgrades. The observable
compatibility boundary is the running daemon and CLI version pair. IPC
cross-version compatibility and data migration are release tests.

## Build an ISO with the same packages

Use the exact immutable generation that the VM tests consumed. The build input
accepts an authenticated public key file and the independently verified
fingerprint. The installer uses the signed artifacts stored in the image, so
the 02_OS part of the install needs no network server. The Arch base and
ordinary system packages still use the existing installer mirrors. Set
`OS02_PACKAGE_SERVER` to an approved HTTPS stable endpoint when it exists.
Leaving the endpoint unset allows local validation before hosting is ready.

```bash
OS02_SIGNED_GENERATION="$work/repo/generations/$version" \
OS02_SIGNING_PUBLIC_KEY="$HOME/02os-dev-signing-key.asc" \
OS02_SIGNING_FINGERPRINT="$fingerprint" \
bash build.sh
```

In a fresh VM verify desktop login, ownership for the five packages, and exact
versions against the generation's manifest. Exercise UEFI and systemd-boot on
ext4, with a separate test for LUKS2 ext4. Compare the versions in the image and
fresh target to the signed manifest. The existing image-only build is still
available without the signed generation variables during rollout.

## Recovery validation

Retain a known-good bootable installer or Arch rescue USB and retain the last
verified packages, their signatures, and the relevant configuration backups.
Record the target EFI mount and root device layout before testing a kernel
change. In a disposable VM first validate normal boot, then make the new entry
unusable and exercise recovery. `02os-apply-boot-splash` enables the `-S autodetect` fallback preset for both UKI (`fallback_uki`) and non-UKI (`fallback_image`) configurations when commented out, and `archinstall_plugin.py` creates a matching `02_OS (<kernel>, fallback)` systemd-boot BLS entry for non-UKI UEFI installs. The fallback image
is a different file from the default image and is built with `-S autodetect`,
so a broken default image does not remove the fallback entry. At the
systemd-boot menu (hold `Space` during power-on), choose the fallback entry,
rebuild with `sudo mkinitcpio -P`, and reboot into the repaired default entry.

If there is no working entry, boot the verified rescue image in UEFI mode.
Identify the VM's root and EFI partitions with `lsblk -f` and the installed
`fstab`. Open the LUKS2 mapping with `cryptsetup open` when required and mount
the root, then any separate boot and EFI partitions at their installed paths
under the root mount. Enter the installation with `arch-chroot`, inspect the
Pacman log, and verify the boot mounts and installed preset files before
reinstalling the signed kernel as part of a coherent full-system transaction.
Run `mkinitcpio -P` and verify that the expected UKI or boot-entry artifacts
exist on the correct mounted partition before rebooting. Restore user data or
preferences only if the specific recovery requires it. Repeat with networking
unavailable using a previously validated package cache or known-good entry.
Record which recovery steps actually worked. A package downgrade is not a
snapshot of the root and EFI volumes.

If the graphical updater enters `recovery-required` mode after an interrupted or
failed transaction, verify `/var/log/pacman.log` and your boot entries first,
then clear the lock explicitly as root:

```bash
sudo /usr/bin/python -I /usr/lib/02os-updater/daemon.py recover
```

## Publication constraints

Use a static HTTPS server with serialized publishing and a single origin that
can atomically switch a local pointer. Keep all old archives referenced by
historical database generations available. A static object store with
immutable generation prefixes is a possible later option when metadata
activation and caching can be coordinated. A VPS adds ongoing administration.
No hosting has been provisioned. Publish files before exposing repository
metadata. If a client gets mixed database and signature generations across
an alias change, signatures fail closed. Retry or use the known immutable
generation. Retain separate stable and testing channels, and plan channel
switches explicitly because moving to stable may involve a coordinated downgrade.
Both channels still depend on Arch's rolling repositories and require a
consistent full upgrade.

For production, authorize a dedicated key and publish its fingerprint through
an independent authenticated channel. Use a reviewed bootstrap keyring,
pinned clean-build inputs, an isolated signing environment, revocation and
rotation procedures, and a protected stable publication environment. Keep the
untrusted build workflow read-only and free of signing credentials. Stable
requires explicit approval after the installed upgrade and recovery gates.
