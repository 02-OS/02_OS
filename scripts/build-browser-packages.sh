#!/usr/bin/env bash
# Resolve fresh signed stable metadata, then build local native pacman packages.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

if [[ ${1:-} != --inside-container ]]; then
  output="${REPO_ROOT}/.cache/browser-repo"
  resolve_only=0
  package_only=0
  explicit_output=0
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --output) [[ $# -ge 2 && -n $2 ]] || exit 2; output="$2"; explicit_output=1; shift 2 ;;
      --resolve-only) resolve_only=1; shift ;;
      --package-only) package_only=1; shift ;;
      *) echo "Usage: $0 [--output DIR] [--resolve-only | --package-only]" >&2; exit 2 ;;
    esac
  done
  if [[ ${package_only} == 1 && ( ${resolve_only} == 1 || ${explicit_output} == 0 ) ]]; then
    echo '--package-only requires --output DIR and cannot be used with --resolve-only' >&2
    exit 2
  fi
  mkdir -p -- "${output}"
  output="$(realpath -- "${output}")"
  case "${output}" in /|/home|/tmp|"${REPO_ROOT}"|"${REPO_ROOT}/profile")
    echo 'Refusing an unsafe browser repository output directory' >&2; exit 2 ;;
  esac
  browser_cache="${REPO_ROOT}/.cache/browser-build-pacman"
  mkdir -p "${browser_cache}"
  exec 9<"${output}"
  flock -n 9 || { echo 'Another browser package build is active' >&2; exit 1; }
  if [[ ${package_only} == 1 ]]; then
    shopt -s dotglob nullglob
    contents=("${output}"/*)
    [[ ${#contents[@]} == 0 ]] || { echo '--package-only requires an empty output directory' >&2; exit 2; }
  fi
  docker run --rm \
    -e "HOST_UID=$(id -u)" -e "HOST_GID=$(id -g)" \
    -e "RESOLVE_ONLY=${resolve_only}" -e "PACKAGE_ONLY=${package_only}" \
    --mount "type=bind,src=${REPO_ROOT},dst=/source,readonly" \
    --mount "type=bind,src=${output},dst=/browser-repo" \
    --mount "type=bind,src=${browser_cache},dst=/var/cache/pacman/pkg" \
    "${BROWSER_BUILD_IMAGE:-archlinux:latest}" \
    bash /source/scripts/build-browser-packages.sh --inside-container
  exit
fi
shift
[[ $# == 0 && $(id -u) == 0 && -d /browser-repo ]]
pacman-key --init
pacman -Syu --needed --noconfirm base-devel python gnupg curl
useradd --create-home --shell /bin/bash browserbuilder
work="$(mktemp -d /tmp/02os-browser-build.XXXXXXXX)"
trap 'rm -rf -- "${work}"' EXIT
chmod 755 "${work}"
mkdir "${work}/sources" "${work}/packages" "${work}/repo"
chown -R browserbuilder:browserbuilder "${work}"
runuser -u browserbuilder -- python /source/scripts/browser-packages/resolve_sources.py \
  --output "${work}/sources"
if [[ ${RESOLVE_ONLY:-0} == 1 ]]; then
  cp "${work}/sources/sources.json" /browser-repo/resolved-sources.json
  chown "${HOST_UID}:${HOST_GID}" /browser-repo/resolved-sources.json
  exit
fi
for browser in google-chrome brave-bin; do
  build="${work}/packages/${browser}"
  mkdir "${build}"
  cp "/source/scripts/browser-packages/${browser}/PKGBUILD" "${build}/PKGBUILD"
  cp "${work}/sources/${browser}/browser.deb" "${build}/browser.deb"
  python - "${build}/PKGBUILD" "${work}/sources/${browser}/source.json" "${browser}" <<'PY'
import json
from pathlib import Path
import re
import sys

path = Path(sys.argv[1])
source = json.loads(Path(sys.argv[2]).read_text())
if (source['name'] != sys.argv[3]
        or not re.fullmatch(r'[0-9]+(?:\.[0-9]+)+', source['pkgver'])
        or not re.fullmatch(r'[0-9]+', source['pkgrel'])
        or not re.fullmatch(r'[a-f0-9]{64}', source['source_sha256'])):
    raise SystemExit('Invalid verified browser source manifest')
text = path.read_text()
for placeholder, replacement in (
    ('\npkgver=0\n', f'\npkgver={source["pkgver"]}\n'),
    ('\npkgrel=1\n', f'\npkgrel={source["pkgrel"]}\n'),
    ('REPLACED_BY_VERIFIED_MANIFEST', source['source_sha256']),
):
    if text.count(placeholder) != 1:
        raise SystemExit(f'Missing or duplicate PKGBUILD placeholder: {placeholder!r}')
    text = text.replace(placeholder, replacement)
path.write_text(text)
PY
  chown -R browserbuilder:browserbuilder "${build}"
  # Dependencies are represented in package metadata, and installed by pacman
  # in the image/target. Repackaging a vendor binary needs none of those at build.
  runuser -u browserbuilder -- bash -c 'cd "$1"; makepkg --nodeps --noconfirm --cleanbuild' _ "${build}"
  packages=("${build}"/*.pkg.tar.zst)
  [[ ${#packages[@]} == 1 && -f ${packages[0]} ]]
  cp "${packages[0]}" "${work}/repo/"
done
manifest=browser-manifest.json
if [[ ${PACKAGE_ONLY:-0} == 0 ]]; then
  manifest=manifest.json
  repo-add "${work}/repo/02os-browsers.db.tar.gz" "${work}/repo/"*.pkg.tar.zst
  # Use regular database files so image/installer path validation need not trust links.
  rm "${work}/repo/02os-browsers.db" "${work}/repo/02os-browsers.files"
  cp "${work}/repo/02os-browsers.db.tar.gz" "${work}/repo/02os-browsers.db"
  cp "${work}/repo/02os-browsers.files.tar.gz" "${work}/repo/02os-browsers.files"
fi
python - "${work}/repo" "${work}/sources/sources.json" "${manifest}" <<'PY'
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


root = Path(sys.argv[1])
sources = json.loads(Path(sys.argv[2]).read_text())
manifest_name = sys.argv[3]
versions = {source['name']: f'{source["pkgver"]}-{source["pkgrel"]}' for source in sources}
packages = []
for path in sorted(root.glob('*.pkg.tar.zst')):
    name, version = subprocess.check_output(['pacman', '-Qp', str(path)], text=True).split()
    if versions.get(name) != version:
        raise SystemExit(f'Package does not match verified browser source version: {path.name}')
    packages.append({'name': name, 'version': version, 'filename': path.name, 'sha256': sha(path)})
if len(packages) != 2 or {p['name'] for p in packages} != {'google-chrome', 'brave-bin'}:
    raise SystemExit('Expected both Google Chrome and Brave packages')
manifest = {
    'format_version': 1,
    'architecture': 'x86_64',
    'generated_at_utc': datetime.now(timezone.utc).isoformat(),
    'packages': packages,
    'vendor_sources': sources,
}
if manifest_name == 'manifest.json':
    archive = root / '02os-browsers.db.tar.gz'
    database = root / '02os-browsers.db'
    manifest['repository'] = {
        'name': '02os-browsers', 'filename': archive.name, 'sha256': sha(archive),
        'database_filename': database.name, 'database_sha256': sha(database),
    }
(root / manifest_name).write_text(json.dumps(manifest, indent=2) + '\n')
PY
# Publish the manifest last. Callers use its exact archive names and hashes.
install -m644 -o "${HOST_UID}" -g "${HOST_GID}" "${work}/repo/"*.pkg.tar.zst /browser-repo/
if [[ ${PACKAGE_ONLY:-0} == 0 ]]; then
  install -m644 -o "${HOST_UID}" -g "${HOST_GID}" "${work}/repo/"*.gz \
    "${work}/repo/02os-browsers.db" "${work}/repo/02os-browsers.files" /browser-repo/
fi
install -m644 -o "${HOST_UID}" -g "${HOST_GID}" "${work}/repo/${manifest}" /browser-repo/
cat "/browser-repo/${manifest}"
