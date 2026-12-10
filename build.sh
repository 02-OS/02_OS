#!/usr/bin/env bash
set -euo pipefail

# 02_OS ISO build script
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROFILE_DIR="${SCRIPT_DIR}/profile"
OUT_DIR="${SCRIPT_DIR}/out"
# /tmp is often a small tmpfs. Keep the rootfs work tree on disk.
WORK_DIR="${WORK_DIR:-/var/tmp/02_OS-build-work}"
signed_generation="${OS02_SIGNED_GENERATION:-}"
if [[ -n "${signed_generation}" ]]; then
  # A legacy browser build can leave an unsigned archive under a name that
  # appears in the signed repository. Keep the build caches separate.
  PACMAN_CACHE_DIR="${PACMAN_CACHE_DIR:-${SCRIPT_DIR}/.cache/signed-iso-pacman}"
  mkdir -p -- "${PACMAN_CACHE_DIR}"
else
  PACMAN_CACHE_DIR="${PACMAN_CACHE_DIR:-/var/cache/pacman/pkg}"
fi
BROWSER_REPO_DIR="${SCRIPT_DIR}/.cache/browser-repo"
MIN_FREE_GB="${MIN_FREE_GB:-20}"

HOST_UID="$(id -u)"
HOST_GID="$(id -g)"

# Runtime and browser builders stage into the shared source profile. Hold the
# lock before preparing work or arming cleanup, including when validation fails.
mkdir -p "${SCRIPT_DIR}/.cache"
build_lock="${SCRIPT_DIR}/.cache/iso-build.lock"
[[ ! -L "${build_lock}" ]] || { echo "ERROR: refusing symlink build lock ${build_lock}." >&2; exit 1; }
exec 9>>"${build_lock}"
flock -n 9 || { echo "ERROR: another 02_OS build is active in this checkout." >&2; exit 1; }

# Drop the staged runtime on the way out, including after a failed build, so a
# later manual mkarchiso cannot package binaries that are no longer this build.
cleanup_staged_runtime() {
  rm -f -- \
    "${PROFILE_DIR}/airootfs/usr/bin/02" \
    "${PROFILE_DIR}/airootfs/usr/bin/02-agentd" \
    "${PROFILE_DIR}/airootfs/usr/bin/02agent" \
    "${PROFILE_DIR}/airootfs/usr/lib/02-agent/SOURCE_REVISION"
  python3 "${SCRIPT_DIR}/scripts/stage-browser-repo.py" --clean
}
# shellcheck source=scripts/prepare-work-dir.sh
source "${SCRIPT_DIR}/scripts/prepare-work-dir.sh"
# Validates WORK_DIR before creating it, deleting a previous marked dir, or building.
prepare_work_dir
trap cleanup_staged_runtime EXIT
python3 "${SCRIPT_DIR}/scripts/source-manifest.py" "${SCRIPT_DIR}" --output "${WORK_DIR}/source-manifest.json"

mkdir -p "${OUT_DIR}"

if [[ ! -d "${PACMAN_CACHE_DIR}" ]]; then
  PACMAN_CACHE_DIR="${SCRIPT_DIR}/.cache/pacman"
  mkdir -p "${PACMAN_CACHE_DIR}"
fi

revision="$(git -C "${SCRIPT_DIR}" rev-parse HEAD)"
if [[ -n "${signed_generation}" ]]; then
  : "${OS02_SIGNING_PUBLIC_KEY:?Set the authenticated package-signing public key path}"
  : "${OS02_SIGNING_FINGERPRINT:?Set the independently authenticated full fingerprint}"
else
  echo "Building and staging 02 Agent Runtime (02, 02agent, 02-agentd)..."
  "${SCRIPT_DIR}/scripts/build-agent-runtime.sh"
  "${SCRIPT_DIR}/scripts/verify-staged-runtime.sh"
  if [[ "${OS02_REUSE_BROWSER_REPO:-0}" == 1 && -f "${BROWSER_REPO_DIR}/manifest.json" ]]; then
    echo "Reusing verified Chrome and Brave repository in ${BROWSER_REPO_DIR}..."
  else
    echo "Building the latest stable Chrome and Brave packages..."
    "${SCRIPT_DIR}/scripts/build-browser-packages.sh"
  fi
  python3 "${SCRIPT_DIR}/scripts/stage-browser-repo.py" "${BROWSER_REPO_DIR}"
fi
BUILD_PROFILE_DIR="$(python3 "${SCRIPT_DIR}/scripts/prepare-build-profile.py" "${PROFILE_DIR}" "${WORK_DIR}")"
mkdir -p "${BUILD_PROFILE_DIR}/airootfs/usr/local/share/02os"
cp "${WORK_DIR}/source-manifest.json" "${BUILD_PROFILE_DIR}/airootfs/usr/local/share/02os/source-manifest.json"
if [[ -n "${signed_generation}" ]]; then
  python3 "${SCRIPT_DIR}/scripts/prepare-signed-iso-profile.py" "${BUILD_PROFILE_DIR}" \
    "${signed_generation}" "${OS02_SIGNING_PUBLIC_KEY}" "${OS02_SIGNING_FINGERPRINT}" \
    --installed-server "${OS02_PACKAGE_SERVER:-}"
  BROWSER_REPO_DIR="${BUILD_PROFILE_DIR}/airootfs/usr/local/share/02os/signed-repo"
else
  printf 'built_by=build.sh\nrevision=%s\n' "${revision}" \
    > "${BUILD_PROFILE_DIR}/airootfs/usr/lib/02-agent/BUILD_STAMP"
fi
MKARCHISO_WORK_DIR="${WORK_DIR}/archiso"
mkdir -- "${MKARCHISO_WORK_DIR}"

echo "============================================================"
echo " Building 02_OS ISO via Docker (Arch Linux container)"
echo " Profile: ${BUILD_PROFILE_DIR}"
echo " Output:  ${OUT_DIR}"
echo " Work:    ${WORK_DIR}"
echo " Cache:   ${PACMAN_CACHE_DIR}"
echo "============================================================"

# Names and mtimes already in out/, so a later day (or a same-day rewrite)
# can be told apart from older images this run did not touch.
snapshot_existing_isos() {
  declare -gA ISO_MTIME_BEFORE
  ISO_MTIME_BEFORE=()
  [[ -d "${OUT_DIR}" ]] || return 0
  local iso name
  while IFS= read -r iso; do
    [[ -n "${iso}" ]] || continue
    name="$(basename -- "${iso}")"
    ISO_MTIME_BEFORE["${name}"]="$(stat -c '%y:%s:%i' -- "${iso}")"
  done < <(find "${OUT_DIR}" -maxdepth 1 -type f -name '02_OS-*.iso' -print | sort)
}

# Stamp only the ISO this run created or replaced. Never delete older images.
identify_built_iso() {
  local -a new_isos=() changed_isos=()
  local iso name mtime
  [[ -d "${OUT_DIR}" ]] || { echo "ERROR: ISO output directory ${OUT_DIR} does not exist" >&2; exit 1; }
  while IFS= read -r iso; do
    [[ -n "${iso}" ]] || continue
    name="$(basename -- "${iso}")"
    mtime="$(stat -c '%y:%s:%i' -- "${iso}")"
    if [[ -z "${ISO_MTIME_BEFORE[${name}]+x}" ]]; then
      new_isos+=("${iso}")
    elif [[ "${ISO_MTIME_BEFORE[${name}]}" != "${mtime}" ]]; then
      changed_isos+=("${iso}")
    fi
  done < <(find "${OUT_DIR}" -maxdepth 1 -type f -name '02_OS-*.iso' -print | sort)

  if [[ "${#new_isos[@]}" -eq 1 && "${#changed_isos[@]}" -eq 0 ]]; then
    ISO_PATH="${new_isos[0]}"
  elif [[ "${#new_isos[@]}" -eq 0 && "${#changed_isos[@]}" -eq 1 ]]; then
    ISO_PATH="${changed_isos[0]}"
  else
    echo "ERROR: could not identify the ISO this build wrote in ${OUT_DIR} (new: ${#new_isos[@]}, replaced: ${#changed_isos[@]})" >&2
    exit 1
  fi
  python3 "${SCRIPT_DIR}/scripts/source-manifest.py" "${SCRIPT_DIR}" --output "${WORK_DIR}/source-after.json"
  cmp "${WORK_DIR}/source-manifest.json" "${WORK_DIR}/source-after.json" \
    || { echo "ERROR: source inputs changed during build; refusing completion metadata." >&2; exit 1; }
  python3 "${SCRIPT_DIR}/scripts/iso-manifest.py" create "${ISO_PATH}" "${revision}" \
    --source-manifest "${WORK_DIR}/source-manifest.json" --packages "${MKARCHISO_WORK_DIR}/packages.txt"
  echo "Built ISO: ${ISO_PATH}"
}

snapshot_existing_isos

docker run --rm --privileged \
  -e HOST_UID="${HOST_UID}" \
  -e HOST_GID="${HOST_GID}" \
  -e SIGNED_GENERATION="${signed_generation:+1}" \
  -e MKARCHISO_WORK_DIR="${MKARCHISO_WORK_DIR}" \
  -v "${BUILD_PROFILE_DIR}:/02_OS:ro" \
  -v "${OUT_DIR}:/out" \
  -v "${MKARCHISO_WORK_DIR}:${MKARCHISO_WORK_DIR}" \
  -v "${PACMAN_CACHE_DIR}:/var/cache/pacman/pkg" \
  -v "${BROWSER_REPO_DIR}:/browser-repo:ro" \
  archlinux:latest bash -c '
    set -euo pipefail
    trap "chown -R \"${HOST_UID}:${HOST_GID}\" /out \"${MKARCHISO_WORK_DIR}\" 2>/dev/null || true" EXIT
    grep -q "^DisableDownloadTimeout" /etc/pacman.conf || sed -i "/^\[options\]/a DisableDownloadTimeout" /etc/pacman.conf
    cat > /etc/pacman.d/mirrorlist <<'\''MIRRORS'\''
Server = https://geo.mirror.pkgbuild.com/$repo/os/$arch
Server = https://mirror.rackspace.com/archlinux/$repo/os/$arch
Server = https://mirror.osbeck.com/archlinux/$repo/os/$arch
Server = https://berlin.mirror.pkgbuild.com/$repo/os/$arch
Server = https://fastly.mirror.pkgbuild.com/$repo/os/$arch
MIRRORS
    pacman -Syu --noconfirm archiso
    if [[ "${SIGNED_GENERATION}" == 1 ]]; then
      read -r signing_fingerprint < /browser-repo/fingerprint
      pacman-key --add /browser-repo/signing-key.asc
      pacman-key --lsign-key "$signing_fingerprint"
    fi
    mkarchiso -v -w "${MKARCHISO_WORK_DIR}" -o /out /02_OS
    pacman --root "${MKARCHISO_WORK_DIR}/x86_64/airootfs" -Q > "${MKARCHISO_WORK_DIR}/packages.txt"
  '

identify_built_iso

echo ""
echo "============================================================"
echo " ISO Build Complete!"
echo " Output ISO directory: ${OUT_DIR}"
echo "============================================================"
ls -lh "${OUT_DIR}"
