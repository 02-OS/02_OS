#!/usr/bin/env python3
"""Build a signed local 02os repository and promote a tested generation."""

import argparse
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


REPOSITORY = "02os"
ARCHITECTURE = "x86_64"
PACKAGE_SUFFIX = ".pkg.tar.zst"
BROWSER_PACKAGES = {"google-chrome", "brave-bin"}
DATABASE_ALIASES = (f"{REPOSITORY}.db", f"{REPOSITORY}.files")
GENERATION_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}")
FINGERPRINT = re.compile(r"[0-9A-F]{40}|[0-9A-F]{64}")
SAFE_FILENAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9+_.:@~-]*")


def run(*args, capture=False):
    return subprocess.run(args, check=True, text=True, capture_output=capture).stdout


def artifact_info(path):
    with path.open("rb") as handle:
        return {
            "sha256": hashlib.file_digest(handle, "sha256").hexdigest(),
            "size": os.fstat(handle.fileno()).st_size,
        }


def signature_path(path):
    return path.with_name(f"{path.name}.sig")


def verify(path, fingerprint):
    result = subprocess.run(
        ("gpg", "--batch", "--no-tty", "--no-auto-key-retrieve", "--status-fd", "1",
         "--verify", signature_path(path), path),
        text=True, capture_output=True,
    )
    valid = [line.split() for line in result.stdout.splitlines() if line.startswith("[GNUPG:] VALIDSIG ")]
    if result.returncode or len(valid) != 1 or fingerprint not in (valid[0][2], valid[0][-1]):
        raise ValueError(f"{path.name} must have a valid signature from {fingerprint}")


def sign(path, fingerprint):
    run("gpg", "--batch", "--no-tty", "--no-armor", "--local-user", fingerprint,
        "--output", signature_path(path), "--detach-sign", path)
    verify(path, fingerprint)


def package_info(path):
    fields = {}
    for line in run("bsdtar", "-xOf", path, ".PKGINFO", capture=True).splitlines():
        key, separator, value = line.partition(" = ")
        if separator and key in ("pkgname", "pkgver", "arch"):
            if key in fields:
                raise ValueError(f"Duplicate {key} in {path.name}")
            fields[key] = value
    if fields.keys() != {"pkgname", "pkgver", "arch"}:
        raise ValueError(f"Missing package identity fields in {path.name}")
    name, version, arch = (fields[field] for field in ("pkgname", "pkgver", "arch"))
    if (not SAFE_FILENAME.fullmatch(name) or not SAFE_FILENAME.fullmatch(version)
            or arch not in (ARCHITECTURE, "any")
            or path.name != f"{name}-{version.split(':', 1)[-1]}-{arch}{PACKAGE_SUFFIX}"):
        raise ValueError(f"Invalid package name, version, architecture, or filename in {path.name}")
    return {"name": name, "version": version, "architecture": arch, "filename": path.name}


def active_generation(root, channel):
    alias = root / channel
    if not alias.is_symlink():
        if alias.exists():
            raise ValueError(f"Channel alias {alias} must be a symlink")
        return None
    target = Path(os.readlink(alias))
    if (target.parent != Path("generations") or not GENERATION_NAME.fullmatch(target.name)
            or not (root / target).is_dir() or (root / target).is_symlink()):
        raise ValueError(f"Invalid generation for channel {channel}")
    return root / target


def activate(root, channel, generation):
    with tempfile.TemporaryDirectory(prefix=".activate-", dir=root) as directory:
        alias = Path(directory) / channel
        alias.symlink_to(Path("generations") / generation.name)
        alias.replace(root / channel)


def check_upgrade(previous, packages):
    if previous is None:
        return
    previous_packages = json.loads((previous / "release.json").read_text())["packages"]
    versions = {package["name"]: package["version"] for package in packages}
    for package in previous_packages:
        name, version = package["name"], package["version"]
        if name not in versions:
            raise ValueError(f"The generation drops {name}, which is present in {previous.name}")
        if int(run("vercmp", versions[name], version, capture=True)) < 0:
            raise ValueError(f"The generation downgrades {name} from {version} to {versions[name]}")


def stage_packages(stage, previous, sources, fingerprint):
    # Keep old archives addressable for clients that fetched earlier databases.
    if previous:
        for retained in previous.glob(f"*{PACKAGE_SUFFIX}"):
            for artifact in (retained, signature_path(retained)):
                (stage / artifact.name).hardlink_to(artifact)

    packages = {}
    for source in sources:
        target = stage / source.name
        if target.exists():
            if artifact_info(source) != artifact_info(target):
                raise ValueError(f"Immutable package {target.name} differs. Bump pkgver or pkgrel")
            if (signature_path(source).exists()
                    and artifact_info(signature_path(source)) != artifact_info(signature_path(target))):
                raise ValueError(f"Immutable package signature {target.name}.sig differs")
        else:
            shutil.copyfile(source, target)
            if signature_path(source).exists():
                shutil.copyfile(signature_path(source), signature_path(target))
            else:
                sign(target, fingerprint)
        verify(target, fingerprint)
        package = package_info(target)
        if package["name"] in packages:
            raise ValueError(f"Multiple packages supplied for {package['name']}")
        packages[package["name"]] = package
    return [packages[name] for name in sorted(packages)]


def read_browser_provenance(path, packages, checksums):
    manifest = json.loads(Path(path).read_text())
    browser_packages = {
        package["name"]: (package["version"], package["filename"], checksums[package["filename"]]["sha256"])
        for package in packages if package["name"] in BROWSER_PACKAGES
    }
    evidence = {
        package["name"]: (package["version"], package["filename"], package["sha256"])
        for package in manifest["packages"]
    }
    if (manifest["format_version"] != 1 or manifest["architecture"] != ARCHITECTURE
            or len(manifest["packages"]) != len(BROWSER_PACKAGES)
            or BROWSER_PACKAGES != evidence.keys() or browser_packages != evidence
            or not isinstance(manifest["vendor_sources"], list)):
        raise ValueError("Browser provenance does not match the supplied browser packages")
    return manifest


def next_publication(previous, validity_days=21):
    if not 1 <= validity_days <= 30:
        raise ValueError("validity_days must be between 1 and 30")
    sequence = 1
    if previous is not None:
        prev_manifest = json.loads((previous / "release.json").read_text())
        prev_seq = prev_manifest.get("publication", {}).get("sequence", 0)
        if isinstance(prev_seq, int) and prev_seq >= 1:
            sequence = prev_seq + 1
    now = dt.datetime.now(dt.UTC).replace(microsecond=0)
    expires = now + dt.timedelta(days=validity_days)
    return {
        "sequence": sequence,
        "issued_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "expires_at": expires.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def write_metadata(
    stage,
    generation,
    packages,
    fingerprint,
    source_revision,
    browser_provenance,
    previous=None,
    validity_days=21,
    release_notes=None,
):
    database = stage / f"{REPOSITORY}.db.tar.gz"
    run("repo-add", "--quiet", "--include-sigs", database, *(stage / package["filename"] for package in packages))
    database_files = []
    for name in DATABASE_ALIASES:
        alias = stage / name
        archive = stage / f"{name}.tar.gz"
        if not alias.is_symlink() or os.readlink(alias) != archive.name:
            raise ValueError(f"repo-add did not create expected alias {name}")
        sign(archive, fingerprint)
        signature_path(alias).symlink_to(signature_path(archive).name)
        verify(alias, fingerprint)
        database_files.extend((archive, signature_path(archive), alias, signature_path(alias)))

    artifacts = database_files.copy()
    for package in packages:
        path = stage / package["filename"]
        artifacts.extend((path, signature_path(path)))
    checksums = {path.name: artifact_info(path) for path in sorted(artifacts)}
    release = {
        "schema_version": 1,
        "repository": REPOSITORY,
        "architecture": ARCHITECTURE,
        "generation": generation,
        "signing_fingerprint": fingerprint,
        "source_revision": source_revision,
        "publication": next_publication(previous, validity_days=validity_days),
        "packages": packages,
        "artifacts": checksums,
    }
    if release_notes is not None:
        release["release_notes"] = Path(release_notes).read_text(encoding="utf-8")
    if browser_provenance is not None:
        release["browser_provenance"] = read_browser_provenance(browser_provenance, packages, checksums)
    manifest = stage / "release.json"
    manifest.write_text(json.dumps(release, indent=2) + "\n")
    sign(manifest, fingerprint)
    sums = stage / "SHA256SUMS"
    sums.write_text("".join(f"{info['sha256']}  {name}\n" for name, info in checksums.items()))
    sign(sums, fingerprint)


def verify_generation(generation, fingerprint):
    manifest = generation / "release.json"
    verify(manifest, fingerprint)
    release = json.loads(manifest.read_text())
    if (release["schema_version"] != 1 or release["repository"] != REPOSITORY
            or release["architecture"] != ARCHITECTURE or release["generation"] != generation.name
            or release["signing_fingerprint"] != fingerprint):
        raise ValueError("Signed release manifest does not match the requested generation")
    verify(generation / "SHA256SUMS", fingerprint)
    for filename, info in release["artifacts"].items():
        if not SAFE_FILENAME.fullmatch(filename) or artifact_info(generation / filename) != info:
            raise ValueError(f"Published artifact does not match the manifest: {filename}")
    for name in (*DATABASE_ALIASES, *(package["filename"] for package in release["packages"])):
        verify(generation / name, fingerprint)
    return release["packages"]


def build(
    root,
    generation,
    sources,
    fingerprint,
    source_revision,
    browser_provenance,
    validity_days=21,
    release_notes=None,
):
    previous = active_generation(root, "testing")
    stable = active_generation(root, "stable")
    if previous is None and stable is not None:
        raise ValueError("Restore the testing alias before creating another generation")
    destination = root / "generations" / generation
    if destination.exists() or destination.is_symlink():
        raise ValueError(f"Generation {generation} already exists")

    with tempfile.TemporaryDirectory(prefix=".build-", dir=destination.parent) as directory:
        stage = Path(directory) / generation
        stage.mkdir(mode=0o755)
        packages = stage_packages(stage, previous, sources, fingerprint)
        check_upgrade(previous, packages)
        write_metadata(
            stage,
            generation,
            packages,
            fingerprint,
            source_revision,
            browser_provenance,
            previous=previous,
            validity_days=validity_days,
            release_notes=release_notes,
        )
        for path in stage.iterdir():
            if not path.is_symlink():
                path.chmod(0o444)
        stage.rename(destination)
    activate(root, "testing", destination)
    return destination


def promote(root, generation, fingerprint):
    testing = active_generation(root, "testing")
    if testing is None or testing.name != generation:
        raise ValueError("Only the current testing generation can be promoted")
    packages = verify_generation(testing, fingerprint)
    check_upgrade(active_generation(root, "stable"), packages)
    activate(root, "stable", testing)
    return testing


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--promote", action="store_true", help="point stable to the current testing generation")
    parser.add_argument("--validity-days", type=int, default=21, help="publication expiry window in days (1..30)")
    parser.add_argument("--release-notes", type=Path, default=None, help="optional release notes text file")
    parser.add_argument("root", type=Path, help="local repository output directory")
    parser.add_argument("generation", help="unique release generation identifier")
    parser.add_argument("fingerprint", help="full GPG signing key fingerprint")
    parser.add_argument("packages", nargs="*", type=Path, help="complete set of .pkg.tar.zst archives for testing")
    args = parser.parse_args()
    fingerprint = args.fingerprint.upper()
    source_revision = os.environ.get("OS02_SOURCE_REVISION")
    if not GENERATION_NAME.fullmatch(args.generation) or not FINGERPRINT.fullmatch(fingerprint):
        parser.error("supply a valid generation name and a full GPG key fingerprint")
    if bool(args.packages) == args.promote:
        parser.error("supply package archives when building, or use --promote without archives")
    if source_revision is not None and not FINGERPRINT.fullmatch(source_revision.upper()):
        parser.error("OS02_SOURCE_REVISION must be a full Git commit ID")
    for source in args.packages:
        if not source.is_file() or not SAFE_FILENAME.fullmatch(source.name) or not source.name.endswith(PACKAGE_SUFFIX):
            parser.error(f"invalid package archive: {source}")

    root = args.root.resolve()
    try:
        (root / "generations").mkdir(parents=True, exist_ok=True)
        with (root / ".publish.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if args.promote:
                destination = promote(root, args.generation, fingerprint)
            else:
                destination = build(
                    root,
                    args.generation,
                    args.packages,
                    fingerprint,
                    source_revision,
                    os.environ.get("OS02_BROWSER_PROVENANCE"),
                    validity_days=args.validity_days,
                    release_notes=args.release_notes,
                )
        print(destination)
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    main()
