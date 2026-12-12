#!/usr/bin/env bash
# Build native first-party packages without exposing a signing key to Docker.
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
version="${1:-}"
output="${2:-}"
if [[ ! "$version" =~ ^[0-9]+(\.[0-9]+)+$ || -z "$output" ]]; then
    echo "Usage: $0 VERSION NEW_OUTPUT_DIR [02os-base|02os-desktop|02os-agent-runtime|02os-updater|02os-keyring ...]" >&2
    exit 2
fi
shift 2
default_packages=(02os-agent-runtime 02os-desktop 02os-updater 02os-base)
supported=(02os-agent-runtime 02os-desktop 02os-updater 02os-base 02os-keyring)
requested=("$@")
if (( ${#requested[@]} == 0 )); then
    requested=("${default_packages[@]}")
fi
declare -A selected=()
for name in "${requested[@]}"; do
    case "$name" in
        02os-agent-runtime|02os-desktop|02os-updater|02os-base|02os-keyring) selected["$name"]=1 ;;
        *) echo "Unknown package: $name" >&2; exit 2 ;;
    esac
done
if [[ -e "$output" || -L "$output" ]]; then
    echo "Output directory already exists: $output" >&2
    exit 2
fi
revision="$(git -C "$root" rev-parse HEAD)"
worktree="${OS02_PACKAGE_WORKTREE:-0}"
if [[ "$worktree" != 0 && "$worktree" != 1 ]]; then
    echo "OS02_PACKAGE_WORKTREE must be 0 or 1." >&2
    exit 2
fi
if [[ "$worktree" == 0 && -n "$(git -C "$root" status --porcelain=v1 --untracked-files=normal)" ]]; then
    echo "Release builds require a clean source revision. Set OS02_PACKAGE_WORKTREE=1 for development packages." >&2
    exit 2
fi
output="$(realpath -m -- "$output")"
if [[ "$output" == *,* ]]; then
    echo "The Docker output path cannot contain a comma: $output" >&2
    exit 2
fi
work="$(mktemp -d /tmp/02os-package-input.XXXXXXXX)"
trap 'rm -rf -- "$work"' EXIT
mkdir -p -- "$work/tree/02os-source" "$work/recipes"

if [[ ${selected[02os-agent-runtime]:-} || ${selected[02os-desktop]:-} || ${selected[02os-updater]:-} ]]; then
    # Select only inputs used by the package recipes.
    paths=()
    # Package inputs live in etc and usr. Exclude the live user's home and
    # all installer defaults, which are unrelated to the package builds.
    if [[ ${selected[02os-desktop]:-} ]]; then
        paths+=(profile/airootfs/etc/{02os,dconf,skel/.config,sysctl.d,systemd/zram-generator.conf,xdg/autostart/02os-oobe.desktop})
        paths+=(profile/airootfs/usr/lib/tmpfiles.d/02os-zero-portal.conf)
        paths+=(profile/airootfs/usr/local/bin/{02os-apply-boot-splash,02os-configure-boot-loader,02os-appearance,02os-oobe,02os-check-installed-session})
        paths+=(profile/airootfs/usr/local/libexec/02os-login-media-helper)
        paths+=(profile/airootfs/usr/local/lib/02os-oobe)
        paths+=(profile/airootfs/usr/share/applications/02os-appearance.desktop)
        paths+=(profile/airootfs/usr/share/polkit-1/actions/xyz.o2os.LoginScreenMedia.policy)
        paths+=(profile/airootfs/usr/share/glib-2.0/schemas/org.gnome.shell.extensions.{02-agent-status,o2os-layout,o2os-snap,o2os-lock-screen}.gschema.xml)
        paths+=(profile/airootfs/usr/share/libalpm/hooks/{50-02os-boot-splash.hook,95-02os-boot-splash-new-kernel.hook})
        paths+=(profile/airootfs/usr/share/{02os/boot-splash.bmp,02os/appearance,gnome-control-center/keybindings,gnome-shell/theme/02os,icons/02-OS,icons/hicolor/scalable/apps/02os-logo.svg,pixmaps/02os-logo.svg,plymouth/themes/02-zero-portal})
        paths+=(profile/airootfs/usr/share/gnome-shell/extensions/{02-zero-portal,02-index-phase,02-agent-status,02-shell-theme,02-panel-layout,02-snap-layout,02-lock-screen}@02os)
    fi
    if [[ ${selected[02os-agent-runtime]:-} ]]; then
        paths+=(components/02-agent)
        # cargo test compiles include_str! of this document from agent-index.
        paths+=(docs/agent-runtime-architecture.md)
        paths+=(profile/airootfs/usr/lib/02-agent/prepare-storage.sh)
        paths+=(profile/airootfs/usr/lib/systemd/{user-generators/02-agent-storage,user/02-agentd.service})
    fi
    if [[ ${selected[02os-updater]:-} ]]; then
        paths+=(packages/02os-updater)
    fi
    if [[ "$worktree" == 1 ]]; then
        git -C "$root" ls-files --cached --others --exclude-standard -z -- "${paths[@]}" |
            python3 -c 'import os,sys; os.chdir(sys.argv[1]); sys.stdout.buffer.write(
                b"".join(path + b"\0" for path in sorted(set(sys.stdin.buffer.read().split(b"\0")))
                         if path and os.path.lexists(path)))' "$root" |
            tar -C "$root" --no-recursion --null -cf - -T - |
            tar -xf - -C "$work/tree/02os-source"
    else
        git -C "$root" archive "$revision" "${paths[@]}" |
            tar -xf - -C "$work/tree/02os-source"
    fi
    printf '%s\n' "$revision" > "$work/tree/02os-source/SOURCE_COMMIT"
    printf '%s\n' "$worktree" > "$work/tree/02os-source/WORKTREE_BUILD"
    epoch="$(git -C "$root" show -s --format=%ct "$revision")"
    tar --sort=name --mtime="@$epoch" --owner=0 --group=0 --numeric-owner \
        -C "$work/tree" -cf - 02os-source | gzip -n > "$work/02os-source.tar.gz"
    digest="$(sha256sum "$work/02os-source.tar.gz")"
    digest="${digest%% *}"
fi
if [[ ${selected[02os-keyring]:-} ]]; then
    keyring_pub="${OS02_KEYRING_PUBLIC_KEY:-}"
    keyring_fpr="${OS02_KEYRING_FINGERPRINT:-}"
    if [[ ! -f "$keyring_pub" || ! "$keyring_fpr" =~ ^([0-9A-Fa-f]{40}|[0-9A-Fa-f]{64})$ ]]; then
        echo "Building 02os-keyring requires OS02_KEYRING_PUBLIC_KEY (file) and OS02_KEYRING_FINGERPRINT (40/64 hex)." >&2
        exit 2
    fi
    keyring_fpr="${keyring_fpr^^}"
    mkdir -p "$work/keyring"
    cp "$keyring_pub" "$work/keyring/02os.gpg"
    printf '%s:4:\n' "$keyring_fpr" > "$work/keyring/02os-trusted"
    : > "$work/keyring/02os-revoked"
    keyring_gpg_sha="$(sha256sum "$work/keyring/02os.gpg" | awk '{print $1}')"
    keyring_trusted_sha="$(sha256sum "$work/keyring/02os-trusted" | awk '{print $1}')"
    keyring_revoked_sha="$(sha256sum "$work/keyring/02os-revoked" | awk '{print $1}')"
fi
for name in "${supported[@]}"; do
    [[ ${selected[$name]:-} ]] || continue
    if [[ "$worktree" == 1 ]]; then
        mkdir "$work/recipes/$name"
        cp "$root/packages/$name/PKGBUILD" "$work/recipes/$name/"
        if [[ -f "$root/packages/$name/$name.install" ]]; then
            cp "$root/packages/$name/$name.install" "$work/recipes/$name/"
        fi
    else
        git -C "$root" archive "$revision" "packages/$name" |
            tar -xf - --strip-components=1 -C "$work/recipes"
    fi
    sed -i -e "s/^pkgver=0$/pkgver=$version/" \
        -e "s/REPLACED_BY_SOURCE_SHA256/${digest:-}/" \
        -e "s/REPLACED_BY_KEYRING_GPG_SHA256/${keyring_gpg_sha:-}/" \
        -e "s/REPLACED_BY_KEYRING_TRUSTED_SHA256/${keyring_trusted_sha:-}/" \
        -e "s/REPLACED_BY_KEYRING_REVOKED_SHA256/${keyring_revoked_sha:-}/" \
        "$work/recipes/$name/PKGBUILD"
done

mkdir -- "$output"
if [[ "${OS02_PACKAGE_STAGE_ONLY:-0}" == 1 ]]; then
    if [[ -f "$work/02os-source.tar.gz" ]]; then
        install -m644 "$work/02os-source.tar.gz" "$output/02os-source.tar.gz"
    fi
    cp -a "$work/recipes" "$output/recipes"
    printf '%s\n' "$revision" > "$output/source-revision"
    printf '%s\n' "$worktree" > "$output/worktree-build"
    exit 0
fi
docker run --rm \
    -e CARGO_HTTP_MULTIPLEXING=false \
    -e CARGO_NET_RETRY=5 \
    --mount "type=bind,src=$work,dst=/input,readonly" \
    --mount "type=bind,src=$output,dst=/output" \
    "${OS02_ARCH_BUILD_IMAGE:-archlinux:latest}" bash -c '
    set -euo pipefail
    host_uid="$1"
    host_gid="$2"
    build_revision="$3"
    worktree_build="$4"
    packages=("${@:5}")
    dependencies=(base-devel)
    for name in "${packages[@]}"; do
        case "$name" in
            02os-agent-runtime) dependencies+=(cargo pkgconf zlib) ;;
            02os-desktop) dependencies+=(glib2) ;;
            02os-updater) dependencies+=(python) ;;
        esac
    done
    pacman -Syu --needed --noconfirm "${dependencies[@]}"
    useradd -m -s /bin/bash packagebuilder
    work="$(mktemp -d)"
    chmod 755 "$work"
    for name in "${packages[@]}"; do
        build="$work/$name"
        cp -r "/input/recipes/$name" "$build"
        if [[ "$name" == 02os-keyring ]]; then
            cp /input/keyring/{02os.gpg,02os-trusted,02os-revoked} "$build/"
        elif [[ "$name" != 02os-base ]]; then
            cp /input/02os-source.tar.gz "$build/"
        fi
        chown -R packagebuilder:packagebuilder "$build"
        # makepkg skips runtime dependencies needed only on the target.
        runuser -u packagebuilder -- bash -c '\''cd "$1"; makepkg --nodeps --noconfirm --cleanbuild'\'' _ "$build"
        archives=("$build/"*.pkg.tar.*)
        [[ ${#archives[@]} -eq 1 && -f "${archives[0]}" ]]
        install -m644 -o "$host_uid" -g "$host_gid" "${archives[0]}" /output/
    done
    printf "%s\n" "$build_revision" > /output/source-revision
    printf "%s\n" "$worktree_build" > /output/worktree-build
    chown "$host_uid:$host_gid" /output/{source-revision,worktree-build}
' _ "$(id -u)" "$(id -g)" "$revision" "$worktree" "${!selected[@]}"
