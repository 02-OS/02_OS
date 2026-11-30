#!/usr/bin/python
"""D-Bus update service. The only application arguments are fixed protocol fields."""
import datetime as dt
import fcntl
import json
import os
from pathlib import Path
import signal
import sys
import time
from threading import Thread
from urllib.parse import urlsplit

from gi.repository import Gio, GLib

sys.path.insert(0, str(Path(__file__).resolve().parent))
from transaction import (BOOT_ID, CACHE, DIGEST, FINGERPRINT, KEYRING, STATE, SYSTEM_DB, TRUST, Transaction, UpdateError,
                         inventory_digest, package_versions, read_json, root_path, write_json, invoke,
                         PACMAN, CONFIG, directives, snapshot_config, DOWNSTREAM)


BUS_NAME = "xyz.OS02.Updater"
BUS_PATH = "/xyz/OS02/Updater"
IFACE = BUS_NAME + "1"
ERROR_DOMAIN = IFACE + ".Error"
STAT_PATH = STATE / "status.json"
POLKIT_NAME = "org.freedesktop.PolicyKit1"
POLKIT_PATH = "/org/freedesktop/PolicyKit1/Authority"
POLKIT_IFACE = POLKIT_NAME + ".Authority"
LOG_PREFIX = "02os-updater"
CHECK_MIN_SECONDS = 60
XML = """<node>
  <interface name="xyz.OS02.Updater1">
    <method name="GetStatus"><arg direction="out" type="s" name="status_json"/></method>
    <method name="Check"/>
    <method name="Download"><arg direction="in" type="s" name="plan_id"/></method>
    <method name="Install"><arg direction="in" type="s" name="plan_id"/></method>
    <signal name="StatusChanged"/>
  </interface>
</node>"""
RECOVERY = "Inspect the Pacman log and the boot volume before retrying. Use the recovery guide if the " \
           "system cannot start. Preserve the package cache and your backups."


def now():
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds")


def image_version():
    for line in Path("/etc/os-release").read_text().splitlines():
        if line.startswith("IMAGE_VERSION="):
            return line.removeprefix("IMAGE_VERSION=").strip('"')
    return ""


def log(event, **fields):
    print(json.dumps({"component": LOG_PREFIX, "event": event, **fields}), flush=True)


def authorize(connection, sender, action):
    if not sender or not sender.startswith(":"):
        raise UpdateError("authorization-denied")
    uid = connection.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus",
                               "org.freedesktop.DBus", "GetConnectionUnixUser",
                               GLib.Variant("(s)", (sender,)), GLib.VariantType.new("(u)"),
                               Gio.DBusCallFlags.NONE, 5000, None).unpack()[0]
    if uid == 0:
        return
    subject = ("system-bus-name", {"name": GLib.Variant("s", sender)})
    interaction = 0 if action == "check" else 1
    reply = connection.call_sync(
        POLKIT_NAME, POLKIT_PATH, POLKIT_IFACE, "CheckAuthorization",
        GLib.Variant("((sa{sv})sa{ss}us)", (subject, f"xyz.os02.update.{action}", {}, interaction, "")),
        GLib.VariantType.new("((bba{ss}))"), Gio.DBusCallFlags.NONE, 120000, None)
    if not reply.unpack()[0][0]:
        raise UpdateError("authorization-denied")


class Service:
    def __init__(self):
        root_path(STATE)
        root_path(CACHE)
        (CACHE / "packages").mkdir(mode=0o755, exist_ok=True)
        root_path(CACHE / "packages")
        self.data = read_json(root_path(STAT_PATH)) if STAT_PATH.exists() else {}
        self.last_request = float("-inf")
        self.boot_id = BOOT_ID.read_text().strip()
        self.status = {"image_version": image_version(), "phase": "idle", "plan": None,
                       "busy": False, "error": "", "recovery": RECOVERY}
        self.transaction = None
        self.bus = None
        self.loop = GLib.MainLoop()
        self.authorizing = False
        self.stopping = False
        if self.data.get("install_in_progress"):
            self.status.update(phase="recovery-required", error="previous-install-interrupted")

    def send_status(self):
        if self.bus:
            self.bus.emit_signal(None, BUS_PATH, IFACE, "StatusChanged", None)
        return GLib.SOURCE_REMOVE

    def status_json(self):
        return json.dumps({**self.status,
                           "last_check": self.data.get("last_check", ""),
                           "history": self.data.get("history", []),
                           "reboot_required": self.data.get("reboot_boot") == self.boot_id,
                           "recovery_required": bool(self.data.get("install_in_progress"))})

    def method_call(self, connection, sender, _path, _iface, method, parameters, invocation):
        if method == "GetStatus":
            invocation.return_value(GLib.Variant("(s)", (self.status_json(),)))
            return
        action = {"Check": "check", "Download": "download", "Install": "install"}.get(method)
        if not action:
            invocation.return_dbus_error(ERROR_DOMAIN + ".Invalid", "Unsupported operation")
            return
        supplied = parameters.unpack()
        if ((action == "check" and supplied) or
                (action != "check" and (len(supplied) != 1 or not DIGEST.fullmatch(supplied[0])))):
            invocation.return_dbus_error(ERROR_DOMAIN + ".Invalid", "Invalid operation arguments")
            return
        if self.status["busy"] or self.authorizing or self.stopping:
            invocation.return_dbus_error(ERROR_DOMAIN + ".Busy", "An update request is already active")
            return
        self.authorizing = True

        def authorize_request():
            try:
                authorize(connection, sender, action)
            except (GLib.Error, UpdateError):
                allowed = False
            else:
                allowed = True
            GLib.idle_add(self.start, allowed, action, supplied, invocation)

        Thread(target=authorize_request, daemon=True).start()

    def start(self, allowed, action, supplied, invocation):
        self.authorizing = False
        if self.stopping:
            invocation.return_dbus_error(ERROR_DOMAIN + ".Busy", "The updater is stopping")
            return GLib.SOURCE_REMOVE
        if not allowed:
            invocation.return_dbus_error(ERROR_DOMAIN + ".Denied", "Authorization was not granted")
            return GLib.SOURCE_REMOVE
        if self.data.get("install_in_progress") and action == "install":
            invocation.return_dbus_error(ERROR_DOMAIN + ".Recovery", "An earlier installation needs review")
            return GLib.SOURCE_REMOVE
        if action == "check":
            if time.monotonic() - self.last_request < CHECK_MIN_SECONDS:
                invocation.return_value(None)
                return GLib.SOURCE_REMOVE
            self.last_request = time.monotonic()
        if action != "check" and (not self.transaction or not self.status["plan"]
                or self.status["plan"]["id"] != supplied[0] or not self.transaction.packages):
            invocation.return_dbus_error(ERROR_DOMAIN + ".Stale", "Check for updates again")
            return GLib.SOURCE_REMOVE
        self.status.update(busy=True, phase={"check": "checking", "download": "downloading",
                                              "install": "preparing"}[action], error="")
        self.send_status()
        invocation.return_value(None)
        Thread(target=self.perform, args=(action,)).start()
        return GLib.SOURCE_REMOVE

    def progress(self, phase):
        self.status["phase"] = phase
        GLib.idle_add(self.send_status)

    def install(self):
        before = inventory_digest(package_versions())
        self.data["install_in_progress"] = {"when": now(), "installed": before}
        write_json(STAT_PATH, self.data)
        reboot = self.transaction.install()
        if reboot:
            self.data["reboot_boot"] = self.boot_id
        self.data.pop("install_in_progress", None)
        self.status["plan"] = None
        return "reboot-required" if self.data.get("reboot_boot") == self.boot_id else "completed"

    def perform(self, action):
        final, failure = "failed", ""
        plan = self.status["plan"]
        try:
            if action == "check":
                self.status["plan"] = None
                if self.transaction:
                    self.transaction.close()
                self.transaction = Transaction(self.progress)
                self.status["plan"] = self.transaction.check(self.data)
                self.data["last_check"] = now()
                final = "updates-available" if self.transaction.packages else "current"
            elif action == "download":
                self.transaction.download()
                final = "downloaded"
            else:
                # Finish / verify downloads before setting the durable marker.
                if not self.transaction.downloaded:
                    self.transaction.download()
                final = self.install()
        except UpdateError as exc:
            failure = exc.code
        except (OSError, ValueError, TypeError, KeyError):
            failure = "invalid-local-state"
        finally:
            if failure and action == "check" and self.transaction:
                self.transaction.close()
                self.transaction = None
            if failure and action == "install" and self.data.get("install_in_progress"):
                try:
                    unchanged = (inventory_digest(package_versions())
                                 == self.data["install_in_progress"]["installed"])
                    locked = (SYSTEM_DB / "db.lck").exists()
                except (UpdateError, OSError):
                    unchanged, locked = False, True
                # A conflict, unavailable cache, or lock may abort before files
                # change. Preserve the marker for ambiguous or post-hook failure.
                if (unchanged and not locked and self.status["phase"] not in {"installing", "validating"}):
                    self.data.pop("install_in_progress", None)
            if self.data.get("install_in_progress"):
                final = "recovery-required"
            if action != "check":
                entry = {"when": now(), "action": action, "result": final,
                         "error": failure, "generation": (plan or {}).get("generation", ""),
                         "packages": len((plan or {}).get("packages", []))}
                self.data["history"] = [entry, *self.data.get("history", [])][:50]
            try:
                write_json(STAT_PATH, self.data)
            except OSError:
                failure = "state-write-failed"
                final = "recovery-required" if action == "install" else "failed"
            log("operation-finished", action=action, state=final, error=failure)
            GLib.idle_add(self.finish, final, failure)

    def finish(self, final, failure):
        self.status.update(phase=final, error=failure, busy=False)
        self.send_status()
        if self.stopping:
            self.loop.quit()
        return GLib.SOURCE_REMOVE

    def acquired(self, connection, _name):
        self.bus = connection
        interface = Gio.DBusNodeInfo.new_for_xml(XML).interfaces[0]
        connection.register_object(BUS_PATH, interface, self.method_call, None, None)

    def stop(self):
        self.stopping = True
        if not self.status["busy"]:
            self.loop.quit()
        return GLib.SOURCE_REMOVE

    def run(self):
        ident = Gio.bus_own_name(Gio.BusType.SYSTEM, BUS_NAME, Gio.BusNameOwnerFlags.NONE, self.acquired,
                                 None, lambda *_: self.stop())
        for signum in (signal.SIGTERM, signal.SIGINT):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signum, self.stop)
        self.loop.run()
        Gio.bus_unown_name(ident)
        if self.transaction:
            self.transaction.close()


def configure(channel, fingerprints):
    if (channel not in ("stable", "testing") or not fingerprints
            or len(set(fingerprints)) != len(fingerprints)
            or not all(FINGERPRINT.fullmatch(item) for item in fingerprints)):
        raise UpdateError("trust-not-configured")
    servers = directives(snapshot_config()[DOWNSTREAM], "Server")
    if len(servers) != 1:
        raise UpdateError("unsupported-update-origin")
    url = urlsplit(servers[0])
    if url.scheme != "https" or url.path.rstrip("/").split("/")[-1] != channel:
        raise UpdateError("unsupported-update-origin")
    listing = invoke("/usr/bin/gpg", "--batch", "--no-options", "--no-autostart",
                     "--with-colons", "--show-keys", str(root_path(KEYRING)))
    primaries, primary = set(), False
    for line in listing.splitlines():
        fields = line.split(":")
        if fields[0] in {"pub", "sub"}:
            primary = fields[0] == "pub" and fields[1] not in {"e", "r", "d", "i"}
        if fields[0] == "fpr" and primary:
            primaries.add(fields[9])
            primary = False
    if not set(fingerprints) <= primaries:
        raise UpdateError("verification-failed")
    TRUST.parent.mkdir(mode=0o755, exist_ok=True)
    root_path(TRUST.parent)
    write_json(TRUST, {"channel": channel, "fingerprints": fingerprints})


def main():
    if os.geteuid() != 0:
        return 1
    if len(sys.argv) == 3 and sys.argv[1] == "guard":
        path = root_path(Path(sys.argv[2]))
        if path.parent.parent != CACHE or path.name != "guard.json":
            return 1
        return int(inventory_digest(package_versions()) != read_json(path)["installed"])
    if len(sys.argv) >= 4 and sys.argv[1] == "configure":
        configure(sys.argv[2], sys.argv[3:])
        return 0
    if sys.argv[1:] not in ([], ["recover"]):
        return 2
    root_path(STATE)
    lock = os.open(STATE / "daemon.lock", os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if sys.argv[1:] == ["recover"]:
            # Acknowledge only after repair and boot checks by the administrator.
            if (SYSTEM_DB / "db.lck").exists():
                raise UpdateError("package-manager-busy")
            invoke(PACMAN, "--config", CONFIG, "-Dk")
            data = read_json(root_path(STAT_PATH))
            data.pop("install_in_progress", None)
            write_json(STAT_PATH, data)
        else:
            Service().run()
    finally:
        os.close(lock)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, UpdateError, GLib.Error):
        log("service-error")
        sys.exit(1)
