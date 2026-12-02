"""Full-system Pacman updates against a verified, pinned repository snapshot."""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
from urllib.parse import urlsplit


PACMAN = "/usr/bin/pacman"
PACMAN_CONF = "/usr/bin/pacman-conf"
CONFIG = "/etc/pacman.conf"
TRUST = Path("/etc/02os-updater/trust.json")
KEYRING = Path("/usr/share/pacman/keyrings/02os.gpg")
SYSTEM_DB = Path("/var/lib/pacman")
CACHE = Path("/var/cache/02os-updater")
STATE = Path("/var/lib/02os-updater")
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")
DOWNSTREAM = "02os"
ENV = {"PATH": "/usr/bin", "LC_ALL": "C", "HOME": "/"}
PACKAGE = re.compile(r"[A-Za-z0-9@_+.-]{1,200}")
VERSION = re.compile(r"[A-Za-z0-9:~_+.-]{1,200}")
DIGEST = re.compile(r"[0-9a-f]{64}")
FINGERPRINT = re.compile(r"[0-9A-F]{40}")
REBOOT_PACKAGES = {"linux", "linux-lts", "linux-zen", "linux-hardened", "linux-firmware",
                   "intel-ucode", "amd-ucode", "mkinitcpio", "systemd", "glibc"}


class UpdateError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def invoke(*command, timeout=180):
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                                encoding="utf-8", errors="replace", timeout=timeout,
                                cwd="/", env=ENV)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise UpdateError("command-failed") from exc
    if result.returncode:
        raise UpdateError(pacman_error(result.stderr))
    return result.stdout


def pacman_error(message):
    text = message.lower()
    if "lock database" in text or "database is locked" in text:
        return "package-manager-busy"
    if any(word in text for word in ("signature", "gpgme", "pgp", "invalid or corrupted", "keyring")):
        return "verification-failed"
    if "disk space" in text or "no space left" in text:
        return "insufficient-storage"
    if any(word in text for word in ("failed to retrieve", "resolve host", "could not connect")):
        return "repository-unavailable"
    if "dependencies" in text or "conflicting" in text:
        return "dependency-conflict"
    return "command-failed"


def read_json(path, limit=2 * 1024 * 1024):
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise UpdateError("metadata-invalid")
    return json.loads(data)


def write_json(path, payload):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False,
                                     encoding="utf-8") as stream:
        temp = Path(stream.name)
        try:
            json.dump(payload, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
            temp.replace(path)
            fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            temp.unlink(missing_ok=True)


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def root_path(path):
    if path.resolve() != path:
        raise UpdateError("unsafe-system-path")
    for entry in (path, *path.parents):
        metadata = entry.stat()
        if metadata.st_uid != 0 or metadata.st_mode & 0o022:
            raise UpdateError("unsafe-system-path")
    return path


def package_versions():
    output = invoke(PACMAN, "--config", CONFIG, "-Q")
    return dict(row.split(" ", 1) for row in output.splitlines())


def inventory_digest(versions):
    return hashlib.sha256(json.dumps(versions, sort_keys=True).encode()).hexdigest()


def check_space(path, required):
    filesystem = os.statvfs(path)
    if filesystem.f_bavail * filesystem.f_frsize < required:
        raise UpdateError("insufficient-storage")


def config_sections(text):
    sections = {}
    for line in text.splitlines():
        if line.startswith("[") and line.endswith("]"):
            name = line[1:-1]
            if not PACKAGE.fullmatch(name) or name in sections:
                raise UpdateError("unsupported-pacman-config")
            sections[name] = []
        elif line and line[0] != "#":
            if not sections:
                raise UpdateError("unsupported-pacman-config")
            sections[name].append(line)
    return sections


def directives(lines, name):
    return [line.split(" = ", 1)[1] for line in lines if line.startswith(name + " = ")]


def snapshot_config():
    root_path(Path(CONFIG))
    config = config_sections(invoke(PACMAN_CONF, "--config", CONFIG))
    options = config.get("options", [])
    if (directives(options, "RootDir") != ["/"]
            or directives(options, "DBPath") != [str(SYSTEM_DB) + "/"]
            or directives(options, "XferCommand")
            or "DisableSandbox" in options or "DisableSandboxFilesystem" in options
            or "DisableSandboxSyscalls" in options):
        raise UpdateError("unsupported-pacman-config")
    repos = set(config) - {"options"}
    if DOWNSTREAM not in repos:
        raise UpdateError("repository-not-configured")
    config["options"] = [line for line in options if line != "CheckSpace"] + ["CheckSpace"]
    required = {"PackageRequired", "PackageTrustedOnly"}
    for repo in repos:
        policy = set(directives(config[repo], "SigLevel") or directives(options, "SigLevel"))
        database = {"DatabaseRequired", "DatabaseTrustedOnly"} if repo == DOWNSTREAM else set()
        if (not (required | database) <= policy
                or policy & {"PackageTrustAll", "PackageOptional", "PackageNever", "DatabaseTrustAll"}):
            raise UpdateError("unsafe-signature-policy")
    return config


def config_text(config):
    return "".join(f"[{name}]\n" + "\n".join(lines) + "\n\n"
                   for name, lines in config.items())


def stage_download(server, filename, destination):
    address = urlsplit(server)
    if address.query or address.fragment or address.username or address.password:
        raise UpdateError("unsupported-update-origin")
    if address.scheme == "file" and not address.netloc:
        # The admin may use a local, root-owned immutable repository.
        source = Path(address.path) / filename
        resolved = source.resolve(strict=True)
        root_path(resolved)
        if not stat.S_ISREG(resolved.stat().st_mode) or resolved.stat().st_size > 2 * 1024 * 1024:
            raise UpdateError("metadata-invalid")
        shutil.copyfile(resolved, destination)
    elif address.scheme == "https" and address.hostname:
        try:
            invoke("/usr/bin/curl", "--disable", "--fail", "--silent", "--show-error",
               "--proto", "=https", "--max-time", "25", "--max-filesize", "2097152",
               "--output", str(destination), "--", f"{server.rstrip('/')}/{filename}",
                   timeout=30)
        except UpdateError as exc:
            raise UpdateError("repository-unavailable") from exc
    else:
        raise UpdateError("unsupported-update-origin")


def utc(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", value):
        raise UpdateError("metadata-invalid")
    return dt.datetime.fromisoformat(value)


def validate_publication(publication, previous, digest, now):
    sequence = publication.get("sequence")
    if type(sequence) is not int or not 1 <= sequence <= 2**63 - 1:
        raise UpdateError("metadata-invalid")
    issued = utc(publication.get("issued_at"))
    expires = utc(publication.get("expires_at"))
    if issued > now + dt.timedelta(minutes=5) or expires <= now:
        raise UpdateError("release-expired")
    if not issued < expires <= issued + dt.timedelta(days=31):
        raise UpdateError("metadata-invalid")
    if sequence < previous.get("sequence", 0) or (
            sequence == previous.get("sequence") and digest != previous.get("digest")):
        raise UpdateError("release-replayed")
    return {"sequence": sequence, "digest": digest}


def signed_release(server, trust, directory, previous):
    manifest = directory / "release.json"
    signature = directory / "release.json.sig"
    for path in (manifest, signature):
        stage_download(server, path.name, path)
    try:
        verified = invoke("/usr/bin/gpgv", "--keyring", str(root_path(KEYRING)),
                          "--status-fd", "1", str(signature), str(manifest))
    except UpdateError as exc:
        raise UpdateError("verification-failed") from exc
    lines = verified.splitlines()
    valid = [line.split() for line in lines if line.startswith("[GNUPG:] VALIDSIG ")]
    invalid = {"BADSIG", "ERRSIG", "EXPSIG", "EXPKEYSIG", "REVKEYSIG", "KEYEXPIRED", "SIGEXPIRED"}
    outcomes = {line.split()[1] for line in lines if line.startswith("[GNUPG:] ")}
    if len(valid) != 1 or valid[0][-1] not in trust or outcomes & invalid:
        raise UpdateError("verification-failed")
    release = read_json(manifest)
    if (release.get("repository"), release.get("architecture"),
            release.get("signing_fingerprint")) != (DOWNSTREAM, "x86_64", valid[0][-1]):
        raise UpdateError("metadata-invalid")
    publication = validate_publication(release["publication"], previous, sha256(manifest),
                                       dt.datetime.now(dt.UTC))
    return release, publication


def parse_plan(output, installed):
    packages = []
    for line in output.splitlines():
        fields = line.split("|")
        if len(fields) != 5:
            # Pacman can print replacement questions before the package list.
            # Defer transactions that require that kind of operator decision.
            raise UpdateError("manual-transaction-required")
        repo, name, target, size, filename = fields
        if (not all(PACKAGE.fullmatch(item) for item in (repo, name))
                or not VERSION.fullmatch(target) or not size.isascii() or not size.isdecimal()
                or len(size) > 16 or not re.fullmatch(r"[A-Za-z0-9@_+.~:-]+\.pkg\.tar\.[a-z0-9]+", filename)
                or len(filename) > 255):
            raise UpdateError("metadata-invalid")
        packages.append({"repository": repo, "name": name, "installed": installed.get(name, ""),
                         "target": target, "size": int(size), "archive": filename})
    if len(packages) > 10000 or len({item["name"] for item in packages}) != len(packages):
        raise UpdateError("metadata-invalid")
    return packages


class Transaction:
    def __init__(self, update):
        self.update = update
        self.scratch = None
        self.packages = []

    def close(self):
        if self.scratch:
            self.scratch.cleanup()

    def check(self, data):
        if not TRUST.exists():
            raise UpdateError("trust-not-configured")
        trust = read_json(root_path(TRUST), 16384)
        fingerprints = trust.get("fingerprints", [])
        self.channel = trust.get("channel", "")
        if (self.channel not in ("stable", "testing") or not isinstance(fingerprints, list)
                or not fingerprints or not all(FINGERPRINT.fullmatch(fpr) for fpr in fingerprints)):
            raise UpdateError("trust-not-configured")
        config = snapshot_config()
        servers = directives(config[DOWNSTREAM], "Server")
        if len(servers) != 1 or urlsplit(servers[0]).path.rstrip("/").split("/")[-1] not in (
                self.channel, trust.get("immutable_generation", "")):
            raise UpdateError("unsupported-update-origin")
        self.scratch = tempfile.TemporaryDirectory(prefix="plan-", dir=CACHE)
        self.path = Path(self.scratch.name)
        self.path.chmod(0o755)
        self.cache = root_path(CACHE / "packages")
        self.db = self.path / "db"
        self.db.mkdir()
        self.config = self.path / "pacman.conf"
        self.config.write_text(config_text(config))
        self.installed = package_versions()
        if (SYSTEM_DB / "db.lck").exists():
            raise UpdateError("package-manager-busy")
        shutil.copytree(root_path(SYSTEM_DB / "local"), self.db / "local", symlinks=True)

        release, record = signed_release(servers[0], fingerprints, self.path,
                                          data.get("channels", {}).get(self.channel, {}))
        invoke(*self.pacman(self.config, self.db), "-Sy")
        sync = self.db / "sync"
        for name in ("02os.db", "02os.db.sig"):
            artifact = sync / name
            expected = release["artifacts"][name]
            if artifact.stat().st_size != expected["size"] or sha256(artifact) != expected["sha256"]:
                raise UpdateError("repository-generation-changed")

        output = invoke(*self.pacman(self.config, self.db), "-Sup",
                        "--print-format", "%r|%n|%v|%s|%f")
        self.packages = parse_plan(output, self.installed)
        self.initial = inventory_digest(self.installed)
        if inventory_digest(package_versions()) != self.initial:
            raise UpdateError("installed-plan-changed")
        approved = {item["name"]: (item["version"], item["filename"]) for item in release["packages"]}
        for package in self.packages:
            if package["repository"] == DOWNSTREAM and approved.get(package["name"]) != (
                    package["target"], package["archive"]):
                raise UpdateError("verification-failed")
            if package["installed"] and invoke("/usr/bin/vercmp", package["target"],
                                                package["installed"]).strip() == "-1":
                raise UpdateError("downgrade-rejected")
        self.id = hashlib.sha256(json.dumps([record, self.initial, self.packages]).encode()).hexdigest()
        self.downloaded = False
        self.expires = utc(release["publication"]["expires_at"])
        self.pinned = self.path / "pinned.conf"
        self.pinned.write_text(config_text({
            name: lines if name == "options" else
            [line for line in lines if not line.startswith(("Server = ", "CacheServer = "))]
            + [f"Server = {sync.as_uri()}"]
            for name, lines in config.items()
        }))
        generation = release["generation"]
        if not PACKAGE.fullmatch(generation):
            raise UpdateError("metadata-invalid")
        notes = release.get("release_notes", "")
        data.setdefault("channels", {})[self.channel] = record
        return {"id": self.id, "packages": self.packages, "channel": self.channel,
                "generation": generation, "notes": notes[:10000] if isinstance(notes, str) else "",
                "download_size": sum(row["size"] for row in self.packages)}

    def pacman(self, config, db):
        return (PACMAN, "--config", str(config), "--dbpath", str(db),
                "--cachedir", str(self.cache), "--color", "never", "--noprogressbar", "--noconfirm")

    def confirm(self):
        if dt.datetime.now(dt.UTC) >= self.expires:
            raise UpdateError("release-expired")
        if inventory_digest(package_versions()) != self.initial:
            raise UpdateError("installed-plan-changed")

    def download(self):
        self.confirm()
        check_space(self.cache, sum(row["size"] for row in self.packages) + 64 * 1024**2)
        self.update("downloading")
        invoke(*self.pacman(self.config, self.db), "-Suw", timeout=7200)
        self.confirm()
        self.downloaded = True

    def install(self):
        if not self.downloaded:
            self.download()
        self.confirm()
        self.update("preparing")
        # Pacman performs the actual filesystem free-space and dependency checks.
        # A pre-transaction hook rechecks the approved local inventory after
        # Pacman holds the native lock. Sync databases are the checked snapshot.
        guards = self.path / "hooks"
        guards.mkdir(exist_ok=True)
        guard_input = self.path / "guard.json"
        write_json(guard_input, {"installed": self.initial})
        (guards / "00-02os-update-inventory.hook").write_text(
            "[Trigger]\nOperation = Install\nOperation = Upgrade\nOperation = Remove\n"
            "Type = Package\nTarget = *\n[Action]\nWhen = PreTransaction\n"
            "Description = Checking approved 02_OS package inventory\nAbortOnFail\n"
            f"Exec = /usr/bin/python -I /usr/lib/02os-updater/daemon.py guard {guard_input}\n")
        hook_errors = False
        error_lines = []
        with subprocess.Popen((*self.pacman(self.pinned, SYSTEM_DB), "--hookdir", str(guards), "-Syyu"),
                              cwd="/", env=ENV, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, encoding="utf-8", errors="replace") as process:
            for raw in process.stdout:
                line = raw.strip()
                if line.startswith(("error:", "==> ERROR:")):
                    hook_errors = True
                    if len(error_lines) < 24:
                        error_lines.append(line)
                if line == ":: Processing package changes...":
                    self.update("installing")
                elif "checking package integrity" in line:
                    self.update("verifying")
                elif line == ":: Running post-transaction hooks...":
                    self.update("validating")
            if process.wait() != 0 or hook_errors:
                raise UpdateError(pacman_error("\n".join(error_lines)))
        self.update("validating")
        installed = package_versions()
        if any(installed.get(row["name"]) != row["target"] for row in self.packages):
            raise UpdateError("installed-verification-failed")
        invoke(PACMAN, "--config", CONFIG, "-Dk")
        return any(row["name"] in REBOOT_PACKAGES or row["name"].startswith("linux-firmware-")
                   for row in self.packages)
