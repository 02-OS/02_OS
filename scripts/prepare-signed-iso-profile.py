#!/usr/bin/env python3
"""Stage a verified package repository in the private ArchISO profile."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tempfile
from urllib.parse import urlsplit


PACKAGES = {"02os-base", "02os-agent-runtime", "02os-desktop", "google-chrome", "brave-bin"}
PRODUCTION_PACKAGES = PACKAGES | {"02os-keyring", "02os-updater"}
FILENAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+~:@-]*")


def output(*args):
    return subprocess.check_output(args, text=True)


def verify(gpg, path, fingerprint):
    status = output(*gpg, "--status-fd", "1", "--verify", str(path) + ".sig", path)
    valid = [line.split() for line in status.splitlines() if line.startswith("[GNUPG:] VALIDSIG ")]
    if len(valid) != 1 or valid[0][-1] != fingerprint:
        raise ValueError(f"Unexpected signature on {path.name}")


def package_paths(archive):
    for line in output("bsdtar", "-tf", archive).splitlines():
        if line in (".", "./"):
            continue
        path = PurePosixPath(line)
        if path.is_absolute() or ".." in path.parts or not path.parts:
            raise ValueError(f"Invalid package entry in {archive.name}: {line}")
        if not line.endswith("/") and not path.parts[0].startswith("."):
            yield path


def prepare(profile, generation, key, fingerprint, server):
    if not re.fullmatch(r"[0-9A-F]{40}|[0-9A-F]{64}", fingerprint):
        raise ValueError("Use an independently authenticated full signing fingerprint")
    if server:
        url = urlsplit(server)
        if (url.scheme != "https" or not url.hostname or url.username or url.password
                or url.query or url.fragment or "\\" in server
                or any(char.isspace() for char in server)):
            raise ValueError("Installed package server must be a fixed HTTPS URL")

    overlay = profile / "airootfs"
    payload = overlay / "usr/local/share/02os/signed-repo"
    payload.mkdir(parents=True)
    staged_key = payload / "signing-key.asc"
    shutil.copyfile(key, staged_key)
    with tempfile.TemporaryDirectory(prefix="02os-iso-keyring-") as home:
        gpg = ("gpg", "--no-options", "--homedir", home, "--batch", "--no-autostart")
        details = output(*gpg, "--with-colons", "--show-keys", staged_key).splitlines()
        keys = [line for line in details if line.startswith(("pub:", "sec:"))]
        found = next((line.split(":")[9] for line in details if line.startswith("fpr:")), None)
        if len(keys) != 1 or not keys[0].startswith("pub:") or found != fingerprint:
            raise ValueError("Signing key file must contain only the pinned public key")
        subprocess.run((*gpg, "--import", staged_key), check=True)
        for filename in ("release.json", "release.json.sig"):
            shutil.copyfile(generation / filename, payload / filename)
        manifest = payload / "release.json"
        verify(gpg, manifest, fingerprint)
        release = json.loads(manifest.read_text())
        if (release["schema_version"], release["repository"], release["architecture"],
                release["signing_fingerprint"]) != (1, "02os", "x86_64", fingerprint):
            raise ValueError("Unsupported signed repository manifest")
        packages = release["packages"]
        names = {item["name"] for item in packages}
        if len(packages) != len(names) or not PACKAGES <= names <= PRODUCTION_PACKAGES:
            raise ValueError("The ISO needs a complete 02_OS package generation")
        channel = urlsplit(server).path.rstrip("/").split("/")[-1] if server else ""
        if server and (names != PRODUCTION_PACKAGES or channel not in ("stable", "testing")
                       or not release.get("publication")):
            raise ValueError("Hosted installs require a current release, updater, keyring, and stable/testing URL")
        archives = {item["filename"] for item in packages}
        required = {"02os.db", *archives}
        for filename in required | {f"{name}.sig" for name in required}:
            if not FILENAME.fullmatch(filename):
                raise ValueError(f"Invalid repository filename: {filename}")
            dest = payload / filename
            shutil.copyfile(generation / filename, dest)
            with dest.open("rb") as handle:
                digest = hashlib.file_digest(handle, "sha256").hexdigest()
            if {"size": dest.stat().st_size, "sha256": digest} != release["artifacts"][filename]:
                raise ValueError(f"Repository artifact changed: {filename}")
        for filename in required:
            verify(gpg, payload / filename, fingerprint)
        (payload / "fingerprint").write_text(fingerprint + "\n")
        if server:
            (payload / "installed-server").write_text(server + "\n")

    # Strip staged files owned by signed packages so ArchISO only supplies the
    # live-specific overlay. Do not follow symlink parents or remove directories.
    defaults = overlay / "etc/dconf/db/local.d/00-02os"
    favorites = [line for line in defaults.read_text().splitlines()
                 if line.startswith("favorite-apps=")]
    if len(favorites) != 1 or "02os-install.desktop" not in favorites[0]:
        raise ValueError("Expected the installer shortcut in the live dock defaults")
    (defaults.parent / "90-02os-live").write_text("[org/gnome/shell]\n" + favorites[0] + "\n")

    removed = set()
    for filename in sorted(archives):
        for relative in package_paths(payload / filename):
            dest = overlay / relative
            if dest.parent.resolve() != dest.parent:
                raise ValueError(f"Package member traverses a symlink in the ISO profile: {relative}")
            if dest.is_symlink() or dest.is_file():
                dest.unlink()
                removed.add(f"/{relative}")

    profiledef = profile / "profiledef.sh"
    permissions = re.compile(r'^\s*\["([^"]+)"\]=')
    lines = profiledef.read_text().splitlines(keepends=True)
    profiledef.write_text("".join(
        line for line in lines
        if not ((match := permissions.match(line)) and match[1] in removed)
    ))

    config = profile / "pacman.conf"
    text = config.read_text()
    old = "[02os-browsers]\nSigLevel = Optional TrustAll\nServer = file:///browser-repo"
    if text.count(old) != 1:
        raise ValueError("Expected one legacy browser build repository")
    signed = "[02os]\nSigLevel = Required TrustedOnly\nServer = file:///browser-repo\n\n"
    text = text.replace(old + "\n", "").replace("[core]\n", signed + "[core]\n", 1)
    config.write_text(text.replace("[options]\n", "[options]\nGPGDir = /etc/pacman.d/gnupg\n", 1))
    with (profile / "packages.x86_64").open("a") as packages_file:
        packages_file.write("\n" + "\n".join(sorted(names & {"02os-base", "02os-keyring", "02os-updater"})) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", type=Path)
    parser.add_argument("generation", type=Path)
    parser.add_argument("public_key", type=Path)
    parser.add_argument("fingerprint")
    parser.add_argument("--installed-server", default="")
    args = parser.parse_args()
    try:
        prepare(args.profile.resolve(), args.generation.resolve(), args.public_key,
                args.fingerprint, args.installed_server)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Signed ISO repository: {error}\n")


if __name__ == "__main__":
    main()
