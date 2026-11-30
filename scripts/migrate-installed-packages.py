#!/usr/bin/env python3
"""Move an installed 2026.11.29 system to signed 02_OS packages."""

import argparse
from collections import defaultdict
from contextlib import contextmanager, nullcontext
import fcntl
from fnmatch import fnmatchcase
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile

PACKAGES = ("02os-base", "02os-agent-runtime", "02os-desktop", "google-chrome", "brave-bin")
LEGACY = Path(__file__).resolve().parents[1] / "packaging/migration/2026.11.29.json"
OPTIONAL_PACKAGES = ("02os-keyring", "02os-updater")
STATE = Path("/var/lib/02os/package-migration")
ALLOWED_NAME = re.compile(r"[A-Za-z0-9_+.-]+")
ALLOWED_HASH = re.compile(r"[0-9a-f]{64}")


def command(*args):
    return subprocess.check_output(args, text=True)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def signature(path, signature_path, keyrings, fingerprint):
    keyring_args = [option for keyring in keyrings for option in ("--keyring", keyring)]
    status = command("gpgv", *keyring_args, "--status-fd", "1", signature_path, path)
    records = [line.split() for line in status.splitlines() if line.startswith("[GNUPG:] ")]
    valid = [record for record in records if record[1] == "VALIDSIG"]
    rejected = {"BADSIG", "ERRSIG", "EXPSIG", "EXPKEYSIG", "REVKEYSIG"}
    if len(valid) != 1 or fingerprint not in (valid[0][2], valid[0][-1]):
        raise ValueError(f"Unexpected signer for {path.name}")
    if any(record[1] in rejected for record in records):
        raise ValueError(f"Invalid or expired signature for {path.name}")


def checked_file(directory, name):
    path = directory / name
    if not path.is_file() or path.resolve().parent != directory:
        raise ValueError(f"Expected file {name} within {directory}")
    return path


def stage_artifact(source, snapshot, name):
    target = snapshot / name
    shutil.copyfile(checked_file(source, name), target)
    target.chmod(0o644)


def repo_packages(source, repo, keyrings, fingerprint, snapshot):
    """Return authenticated artifact versions and file inventory."""
    db_name = f"{repo}.db"
    for name in (db_name, db_name + ".sig"):
        stage_artifact(source, snapshot, name)
    db = snapshot / db_name
    signature(db, snapshot / (db_name + ".sig"), keyrings, fingerprint)

    found = {}
    files = {}
    for entry in command("bsdtar", "-tf", db).splitlines():
        if not entry.endswith("/desc"):
            continue
        desc = command("bsdtar", "-xOf", db, "--", entry)
        fields = dict(re.findall(r"(?m)^%([A-Z0-9]+)%\n([^\n]+)$", desc))
        name = fields.get("NAME", "")
        filename = fields.get("FILENAME", "")
        checksum = fields.get("SHA256SUM", "")
        version = fields.get("VERSION", "")
        if (name in found or not ALLOWED_NAME.fullmatch(name)
                or not ALLOWED_NAME.fullmatch(filename) or ".pkg.tar." not in filename
                or not ALLOWED_HASH.fullmatch(checksum) or not version):
            raise ValueError(f"Invalid package metadata in {entry}")
        found[name] = version
        for artifact in (filename, filename + ".sig"):
            stage_artifact(source, snapshot, artifact)
        archive = snapshot / filename
        signature(archive, snapshot / (filename + ".sig"), keyrings, fingerprint)
        if digest(archive) != checksum:
            raise ValueError(f"Package differs from signed database: {filename}")
        for member in command("bsdtar", "-tf", archive).splitlines():
            relative = member.removeprefix("./").rstrip("/")
            if relative in ("", ".", ".PKGINFO", ".BUILDINFO", ".MTREE", ".INSTALL", ".CHANGELOG"):
                continue
            parts = relative.split("/")
            if any(part in ("", ".", "..") for part in parts):
                raise ValueError(f"Invalid package member {member!r}")
            is_dir = member.endswith("/")
            previous = files.setdefault(relative, (name, is_dir))
            if previous != (name, is_dir) and (not previous[1] or not is_dir):
                raise ValueError(f"Multiple packages supply /{relative}")

    if not set(PACKAGES) <= found.keys():
        raise ValueError(f"Missing required packages: {', '.join(sorted(set(PACKAGES) - found.keys()))}")
    return found, files


def installed():
    owners = defaultdict(set)
    for row in command("pacman", "-Ql").splitlines():
        name, _, path = row.partition(" ")
        owners[path.rstrip("/")].add(name)
    versions = dict(row.split(maxsplit=1) for row in command("pacman", "-Q").splitlines())
    return owners, versions


def record(path):
    """Return None for missing regular paths and identify eligible legacy bytes."""
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(mode):
        return {"link": os.readlink(path)}
    if stat.S_ISREG(mode):
        return {"sha256": digest(path), "mode": stat.S_IMODE(mode)}
    return {"other": True}


def conflicts(root, files, owners, legacy):
    candidates, blocked = {}, []
    for relative, (package, is_dir) in files.items():
        path = root / relative
        if path.parent != path.parent.resolve():
            blocked.append(f"/{relative} has a symlink parent")
            continue
        if is_dir and path.is_dir() and not path.is_symlink():
            continue
        claimed = owners.get(f"/{relative}", set())
        if claimed and claimed != {package}:
            blocked.append(f"/{relative} ({', '.join(sorted(claimed))})")
            continue
        if claimed:
            continue
        actual = record(path)
        if actual is None:
            continue
        if is_dir or actual != legacy.get(relative):
            blocked.append(f"/{relative} (unknown or locally modified)")
            continue
        candidates[relative] = actual
    if blocked:
        raise ValueError("Review these conflicts before migration:\n" + "\n".join(sorted(blocked)))
    return candidates


@contextmanager
def package_lock(dbpath):
    lock = dbpath / "db.lck"
    try:
        fd = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError as error:
        raise ValueError(f"Pacman is busy or has a stale lock: {lock}") from error
    try:
        yield
    finally:
        lock.unlink()
        os.close(fd)


@contextmanager
def migration_lock():
    STATE.parent.mkdir(mode=0o755, exist_ok=True)
    if STATE.parent.resolve() != STATE.parent or STATE.parent.stat().st_uid != 0 or STATE.parent.stat().st_mode & 0o022:
        raise ValueError(f"Expected a root-owned state parent: {STATE.parent}")
    STATE.mkdir(mode=0o700, exist_ok=True)
    validate_state_directory()
    lock = STATE / "migration.lock"
    with lock.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def validate_state_directory():
    if (STATE.resolve() != STATE or STATE.stat().st_uid != 0
            or STATE.stat().st_mode & 0o077 or STATE.parent.stat().st_uid != 0
            or STATE.parent.stat().st_mode & 0o022):
        raise ValueError(f"Expected a private root-owned state directory: {STATE}")


def save_state(state):
    temp = STATE / "journal.tmp"
    temp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")
    temp.replace(STATE / "journal.json")
    subprocess.run(["sync", "-f", STATE], check=True)


def backup_files(candidates, state):
    for relative, expected in candidates.items():
        archived = STATE / "backup" / relative
        if relative not in state["backups"]:
            archived.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(["cp", "-a", "--reflink=auto", "--", Path("/") / relative, archived], check=True)
        if record(archived) != expected:
            raise ValueError(f"Backup differs from known legacy file /{relative}")
    state["backups"].update(candidates)
    state["complete"] = False
    save_state(state)


def restore_missing(state, owners):
    for relative, expected in state["backups"].items():
        path = Path("/") / relative
        if owners.get(f"/{relative}") or record(path) is not None:
            continue
        backup = STATE / "backup" / relative
        if record(backup) != expected or path.parent != path.parent.resolve() or not path.parent.is_dir():
            print(f"Preserving backup for manual restoration: {backup}", file=sys.stderr)
            continue
        # A package transaction cannot run while restoration holds the Pacman lock.
        subprocess.run(["cp", "-an", "--", backup, path], check=True)


def pinned_config(repo, snapshot, destination):
    config = command("pacman-conf").splitlines()
    header = f"[{repo}]"
    if header not in config:
        raise ValueError(f"Configure [{repo}] in pacman.conf before migrating")
    signatures = set(command("pacman-conf", "-r", repo, "SigLevel").splitlines())
    required = {"PackageRequired", "PackageTrustedOnly", "DatabaseRequired", "DatabaseTrustedOnly"}
    if not required <= signatures:
        raise ValueError(f"[{repo}] must require trusted package and database signatures")
    if command("pacman-conf", "RootDir").strip() != "/":
        raise ValueError("Migration requires Pacman's root to be /")
    start = config.index(header)
    end = next((i for i in range(start + 1, len(config)) if config[i].startswith("[")), len(config))
    first_repo = next(i for i in range(1, len(config)) if config[i].startswith("["))
    if first_repo != start:
        raise ValueError(f"[{repo}] must precede the Arch repositories")
    # Use the signed snapshot throughout this transaction and keep the normal
    # configuration intact for future full-system upgrades.
    config[start:end] = [header, "SigLevel = Required TrustedOnly", f"Server = {snapshot.as_uri()}"]
    fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write("\n".join(config) + "\n")


def check_pacman_exclusions(config, candidates):
    for option in ("NoExtract", "NoUpgrade"):
        patterns = command("pacman-conf", "--config", config, option).splitlines()
        for relative in candidates:
            excluded = False
            for pattern in patterns:
                if fnmatchcase(relative, pattern.removeprefix("!")):
                    excluded = not pattern.startswith("!")
            if excluded:
                raise ValueError(f"Pacman {option} protects /{relative}")


def verify_versions(versions, packages):
    required = (*PACKAGES, *(name for name in OPTIONAL_PACKAGES if name in packages))
    missing = [name for name in required if versions.get(name) != packages[name]]
    if missing:
        raise ValueError(f"Package verification failed: {', '.join(missing)}")
    for check in ("-Qk", "-Qkk"):
        subprocess.run(["pacman", check, *required], check=True)


def migrate(args):
    dbpath = Path(command("pacman-conf", "DBPath").strip())
    root_check = os.geteuid() == 0
    if (args.apply or args.restore) and not root_check:
        raise ValueError("Applying or restoring the migration requires root")
    if not dbpath.is_absolute():
        raise ValueError("Pacman DBPath must be absolute")
    guard = migration_lock() if args.apply or args.restore else nullcontext()
    with guard:
        migrate_locked(args, dbpath)


def migrate_locked(args, dbpath):
    journal = STATE / "journal.json"
    if journal.exists():
        validate_state_directory()
    state = json.loads(journal.read_text()) if journal.exists() else {"backups": {}, "complete": False}
    if args.restore:
        if not journal.exists() or state["complete"]:
            raise ValueError("There is no incomplete package migration to restore")
        with package_lock(dbpath):
            owners, _ = installed()
            restore_missing(state, owners)
        return

    legacy = json.loads(LEGACY.read_text())
    image = dict(line.split("=", 1) for line in Path("/etc/os-release").read_text().splitlines() if "=" in line)
    installed_release = image.get("IMAGE_ID", "").strip('"') == legacy["image_id"] and (
        image.get("IMAGE_VERSION", "").strip('"') == legacy["image_version"]
    )
    if not installed_release and not journal.exists():
        raise ValueError("This migration supports the installed 02_OS 2026.11.29 release")

    gpgdir = Path(command("pacman-conf", "GPGDir").strip())
    keyrings = tuple(path for name in ("pubring.gpg", "pubring.kbx") if (path := gpgdir / name).is_file())
    if not keyrings:
        raise ValueError(f"Pacman's public keyring is missing in {gpgdir}")
    source = args.repo_dir.resolve()
    with tempfile.TemporaryDirectory(prefix="02os-migration-", dir="/var/cache" if args.apply else None) as temp:
        snapshot = Path(temp)
        packages, files = repo_packages(source, args.repo_name, keyrings, args.signing_fingerprint.upper(), snapshot)
        config = snapshot / "pacman.conf"
        pinned_config(args.repo_name, snapshot, config)
        owners, versions = installed()
        planned = conflicts(Path("/"), files, owners, legacy["paths"])
        check_pacman_exclusions(config, planned)
        required = (*PACKAGES, *(name for name in OPTIONAL_PACKAGES if name in packages))
        for name in required:
            if name in versions and command("vercmp", packages[name], versions[name]).strip() == "-1":
                raise ValueError(f"Migration would downgrade {name}: {versions[name]} to {packages[name]}")
            print(f"{name}: {versions.get(name, '(not installed)')} -> {packages[name]}")
        print(f"Verified {len(planned)} unmanaged legacy files eligible for migration.")
        for relative in sorted(planned):
            print(f"  /{relative}")
        if not args.apply:
            return
        sys.stdout.flush()

        # Expose only artifacts whose signatures and checksums were verified.
        # Pacman's download user needs to read the copied repository.
        snapshot.chmod(0o755)

        # Validate trust and fetch the full transaction before touching the system's
        # files. The real upgrade below reuses the same authenticated snapshot.
        targets = [f"{args.repo_name}/{name}" for name in ("02os-base", *OPTIONAL_PACKAGES)
                   if name in packages]
        if args.channel and (not all(name in packages for name in OPTIONAL_PACKAGES)
                             or args.repo_name != "02os"):
            raise ValueError("Hosted migration requires the official keyring and updater packages")
        preview_db = snapshot / "preview-db"
        preview_db.mkdir()
        preview_db.chmod(0o755)
        with package_lock(dbpath):
            shutil.copytree(dbpath / "local", preview_db / "local")
            (preview_db / "local").chmod(0o700)
        subprocess.run(
            ["pacman", "--config", config, "--dbpath", preview_db, "-Syyuw", "--needed", *targets],
            check=True,
        )
        try:
            with package_lock(dbpath):
                owners, _ = installed()
                candidates = conflicts(Path("/"), files, owners, legacy["paths"])
                check_pacman_exclusions(config, candidates)
                state.update(
                    legacy_image=legacy["image_version"],
                    legacy_revision=legacy["revision"],
                    repository_database_sha256=digest(snapshot / f"{args.repo_name}.db"),
                    target_packages=packages,
                )
                backup_files(candidates, state)
                for relative, expected in candidates.items():
                    path = Path("/") / relative
                    if record(path) != expected:
                        raise ValueError(f"Legacy file changed during migration: /{relative}")
                    path.unlink()
            subprocess.run(["pacman", "--config", config, "-Syyu", "--needed", *targets], check=True)
            with package_lock(dbpath):
                owners, versions = installed()
                restore_missing(state, owners)
                verify_versions(versions, packages)
                for relative in state["backups"]:
                    if relative in files and owners.get(f"/{relative}") != {files[relative][0]}:
                        raise ValueError(f"Package ownership could not be verified for /{relative}")
                if args.channel:
                    subprocess.run(["/usr/bin/python", "-I", "/usr/lib/02os-updater/daemon.py",
                                    "configure", args.channel, args.signing_fingerprint.upper()],
                                   check=True)
                state["complete"] = True
                save_state(state)
        except (OSError, ValueError, subprocess.CalledProcessError, KeyboardInterrupt):
            try:
                with package_lock(dbpath):
                    owners, _ = installed()
                    restore_missing(state, owners)
            except (OSError, ValueError, subprocess.CalledProcessError) as recovery_error:
                print(f"Automatic restoration deferred: {recovery_error}", file=sys.stderr)
            raise
    print(f"Package migration completed. Legacy backups are retained at {STATE / 'backup'}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-dir", type=Path, help="local copy of a signed immutable repository generation")
    parser.add_argument("--repo-name", default="02os")
    parser.add_argument("--signing-fingerprint", help="independently authenticated full primary-key fingerprint")
    parser.add_argument("--channel", choices=("stable", "testing"),
                        help="enroll the authenticated production repository in Software Updates")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="back up legacy files and run the full Pacman upgrade")
    mode.add_argument("--restore", action="store_true", help="restore missing legacy files that remain unowned")
    args = parser.parse_args()
    if not ALLOWED_NAME.fullmatch(args.repo_name):
        parser.error("invalid repository name")
    if not args.restore and (not args.repo_dir or not re.fullmatch(r"[a-fA-F0-9]{40}", args.signing_fingerprint or "")):
        parser.error("--repo-dir and full --signing-fingerprint are required")
    try:
        migrate(args)
    except (OSError, ValueError, subprocess.CalledProcessError, KeyboardInterrupt) as error:
        parser.exit(1, f"Migration stopped: {error}\nBackups, if created, remain at {STATE / 'backup'}.\n")


if __name__ == "__main__":
    main()
