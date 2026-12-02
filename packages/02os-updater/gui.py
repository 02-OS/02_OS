#!/usr/bin/python
"""Unprivileged GTK application for the 02_OS update service."""
import datetime as dt
import json
import os
import sys

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk


APP_ID = "xyz.OS02.Updates"
BUS_NAME = "xyz.OS02.Updater"
BUS_PATH = "/xyz/OS02/Updater"
IFACE = BUS_NAME + "1"
PHASES = {
    "idle": "Ready to check for updates",
    "checking": "Checking for updates…",
    "current": "Your system is up to date",
    "updates-available": "Updates available",
    "downloading": "Downloading full system update…",
    "downloaded": "Updates downloaded",
    "preparing": "Preparing the package transaction…",
    "verifying": "Verifying packages and signatures…",
    "installing": "Installing updates…",
    "validating": "Validating the system…",
    "completed": "Updates installed",
    "reboot-required": "Restart required",
    "failed": "Update operation failed",
    "recovery-required": "The last installation needs attention",
}
ERRORS = {
    "verification-failed": "The update could not be authenticated.",
    "unsafe-signature-policy": "Pacman must require trusted package and repository signatures.",
    "insufficient-storage": "Free up disk space and try again.",
    "repository-unavailable": "The repository could not be reached. Check your connection and retry.",
    "package-manager-busy": "Another Pacman transaction is active. Wait and try again.",
    "dependency-conflict": "The package transaction has a dependency conflict.",
    "repository-generation-changed": "The repository changed during the check. Check again.",
    "installed-plan-changed": "Installed packages changed. Check again.",
    "release-expired": "The repository release is expired or your system clock needs review.",
    "release-replayed": "The repository offered an older or different signed release.",
    "repository-not-configured": "Set up the signed 02_OS repository to receive distribution updates.",
    "unsupported-update-origin": "The configured repository does not match the selected release channel.",
    "trust-not-configured": "Set up the distribution keyring and update trust configuration.",
    "metadata-invalid": "The signed update metadata has an unsupported format.",
    "manual-transaction-required": "Review package replacement decisions in a terminal using a full Pacman upgrade.",
    "downgrade-rejected": "The repository offered a package downgrade.",
}


def format_size(size):
    return GLib.format_size(size)


def local_date(value):
    if not value:
        return "Never"
    try:
        return dt.datetime.fromisoformat(value).astimezone().strftime("%x %X")
    except ValueError:
        return "Unavailable"


class UpdateApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.proxy = None
        self.status = {}
        self.previous = ""

    def get_group(self, view, title):
        page = Adw.PreferencesPage()
        group = Adw.PreferencesGroup(title=title)
        page.add(group)
        self.stack.add_titled(page, view.lower(), view)
        return group

    def do_activate(self):
        window = self.get_active_window()
        if window:
            window.present()
            return
        window = Adw.ApplicationWindow(application=self, default_width=740, default_height=620)
        window.set_title("Software Updates")
        shell = Adw.ToolbarView()
        header = Adw.HeaderBar(show_end_title_buttons=True)
        header.set_title_widget(Adw.WindowTitle(title="Software Updates", subtitle="02_OS"))
        shell.add_top_bar(header)
        self.stack = Adw.ViewStack()
        switch = Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE)
        shell.add_top_bar(switch)
        shell.set_content(self.stack)
        window.set_content(shell)
        self.overview = self.get_group("Overview", "System updates")
        self.available = self.get_group("Packages", "Available packages")
        self.history = self.get_group("History", "Update history")
        self.recovery = self.get_group("Recovery", "System recovery")
        self.package_rows, self.history_rows = [], []
        self.phase = Adw.ActionRow(title="Connecting to the update service")
        self.phase_icon = Gtk.Spinner()
        self.phase.add_prefix(self.phase_icon)
        self.overview.add(self.phase)
        self.image = Adw.ActionRow(title="Installed OS version")
        self.channel = Adw.ActionRow(title="Release channel")
        self.last = Adw.ActionRow(title="Last successful check")
        self.notes = Adw.ActionRow(title="Release notes")
        self.notes.set_visible(False)
        self.notes_btn = Gtk.Button(label="Read")
        self.notes_btn.set_valign(Gtk.Align.CENTER)
        self.notes_btn.connect("clicked", self.show_notes)
        self.notes.add_suffix(self.notes_btn)
        for row in (self.image, self.channel, self.last, self.notes):
            self.overview.add(row)
        row = Adw.ActionRow(title="Update actions")
        self.check_btn = self.action(row, "Check", lambda: self.call("Check"))
        self.download_btn = self.action(row, "Download", lambda: self.call("Download"))
        self.install_btn = self.action(row, "Install", self.ask_install)
        self.restart_btn = self.action(row, "Restart", self.ask_restart)
        self.install_btn.add_css_class("suggested-action")
        self.overview.add(row)
        self.guide = Adw.ActionRow(title="Recovery guidance")
        self.guide.set_subtitle(
            "Verify /var/log/pacman.log and boot entries, then run "
            "'sudo /usr/bin/python -I /usr/lib/02os-updater/daemon.py recover' "
            "to clear recovery mode, or use an authenticated recovery image if the system cannot start."
        )
        self.recovery.add(self.guide)
        self.log = Adw.ActionRow(title="Transaction log", subtitle="/var/log/pacman.log")
        self.recovery.add(self.log)
        window.present()
        self.phase_icon.start()
        self.enable_actions()
        Gio.DBusProxy.new_for_bus(Gio.BusType.SYSTEM, Gio.DBusProxyFlags.NONE, None,
                                 BUS_NAME, BUS_PATH, IFACE, None, self.connected)

    def action(self, row, label, handler):
        button = Gtk.Button(label=label, valign=Gtk.Align.CENTER)
        button.connect("clicked", lambda _: handler())
        row.add_suffix(button)
        return button

    def connected(self, _source, result):
        try:
            self.proxy = Gio.DBusProxy.new_for_bus_finish(result)
        except GLib.Error:
            self.service_error("The update service is unavailable.")
            return
        self.proxy.connect("g-signal", lambda *_: self.refresh())
        self.proxy.connect("notify::g-name-owner", lambda *_: self.refresh())
        self.refresh(first=True)
        GLib.timeout_add_seconds(900, self.auto_check)

    def auto_check(self):
        if self.proxy and not self.status.get("busy"):
            last = self.status.get("last_check")
            if not last or dt.datetime.now(dt.UTC) - dt.datetime.fromisoformat(last) > dt.timedelta(hours=6):
                self.call("Check", automatic=True)
        return GLib.SOURCE_CONTINUE

    def refresh(self, first=False):
        def finish(proxy, result):
            try:
                text, = proxy.call_finish(result).unpack()
                self.status = json.loads(text)
            except (GLib.Error, ValueError):
                self.service_error("The update service is unavailable.")
                return
            self.render()
            if first:
                self.auto_check()

        self.proxy.call("GetStatus", None, Gio.DBusCallFlags.NONE, 10000, None, finish)

    def call(self, method, automatic=False, plan_id=None):
        if not self.proxy:
            return
        plan = self.status.get("plan") or {}
        if method != "Check" and not (plan_id or plan.get("id")):
            return
        parameters = None if method == "Check" else GLib.Variant("(s)", (plan_id or plan["id"],))

        def complete(proxy, result):
            try:
                proxy.call_finish(result)
            except GLib.Error as error:
                if not automatic:
                    remote = Gio.DBusError.get_remote_error(error) or ""
                    messages = {"Denied": "Authorization was not granted.",
                                "Busy": "An update operation is already active.",
                                "Stale": "The package plan changed. Check again.",
                                "Recovery": "Review the previous installation first."}
                    self.toast(messages.get(remote.rsplit(".", 1)[-1], "The update request could not be started."))
            self.refresh()

        self.proxy.call(method, parameters, Gio.DBusCallFlags.NONE, 130000, None, complete)

    def toast(self, message):
        dialog = Adw.AlertDialog(heading="Software Updates", body=message)
        dialog.add_response("close", "Close")
        dialog.present(self.get_active_window())

    def service_error(self, message):
        self.phase_icon.stop()
        self.phase.set_title(message)
        self.enable_actions()

    def enable_actions(self):
        plan = self.status.get("plan") or {}
        available = bool(plan.get("packages"))
        allowed = self.proxy is not None and not self.status.get("busy", False)
        self.check_btn.set_sensitive(allowed)
        self.download_btn.set_sensitive(allowed and available and self.status.get("phase") != "downloaded")
        self.install_btn.set_sensitive(allowed and available and not self.status.get("recovery_required"))
        self.restart_btn.set_visible(bool(self.status.get("reboot_required")))
        self.restart_btn.set_sensitive(allowed)

    def render(self):
        plan = self.status.get("plan") or {}
        phase = self.status.get("phase", "idle")
        packages = plan.get("packages", [])
        self.phase.set_title(PHASES.get(phase, phase))
        description = ERRORS.get(self.status.get("error"))
        if not description and self.status.get("error"):
            description = "See the system update service journal and the Pacman log."
        if not description and packages:
            description = f"{len(packages)} packages · {format_size(plan['download_size'])} to download"
        self.phase.set_subtitle(description or "")
        self.phase_icon.set_spinning(bool(self.status.get("busy")))
        self.image.set_subtitle(self.status.get("image_version") or "Unavailable")
        self.channel.set_subtitle(plan.get("channel", "Check for updates to identify the channel").capitalize())
        self.last.set_subtitle(local_date(self.status.get("last_check")))
        self.notes.set_visible(bool(plan.get("notes")))
        self.guide.set_subtitle(self.status.get("recovery", ""))
        self.package_rows = self.populate(self.available, self.package_rows, [
            (item["name"], f"{item['installed'] or 'New'} → {item['target']} · {format_size(item['size'])}")
            for item in packages
        ] or [("No package list", "Check for updates to load package versions.")])
        self.history_rows = self.populate(self.history, self.history_rows, [
            (f"{record['action'].capitalize()} · {PHASES.get(record['result'], record['result'])}",
             f"{local_date(record['when'])} · {record['packages']} packages"
             + (f" · {record['generation']}" if record["generation"] else ""))
            for record in self.status.get("history", [])
        ] or [("No update history", "")])
        self.enable_actions()
        if phase != self.previous and phase in {"updates-available", "reboot-required", "recovery-required"}:
            notification = Gio.Notification.new(PHASES[phase])
            self.send_notification("system-update", notification)
        self.previous = phase

    @staticmethod
    def populate(group, previous, contents):
        for row in previous:
            group.remove(row)
        rows = []
        for title, subtitle in contents:
            row = Adw.ActionRow(title=title, subtitle=subtitle, use_markup=False)
            group.add(row)
            rows.append(row)
        return rows

    def show_notes(self, _button):
        notes = (self.status.get("plan") or {}).get("notes", "")
        self.toast(notes)

    def ask_install(self):
        approved = self.status["plan"]["id"]
        dialog = Adw.AlertDialog(heading="Install system updates?",
                                 body="Pacman will apply the displayed full-system update. Keep the system powered on.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("install", "Install")
        dialog.set_response_appearance("install", Adw.ResponseAppearance.SUGGESTED)
        dialog.connect("response", lambda _, response: self.call("Install", plan_id=approved) if response == "install" else None)
        dialog.present(self.get_active_window())

    def ask_restart(self):
        dialog = Adw.AlertDialog(heading="Restart now?",
                                 body="Save open work before restarting.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("restart", "Restart")
        dialog.connect("response", lambda _, response: self.restart() if response == "restart" else None)
        dialog.present(self.get_active_window())

    def restart(self):
        def restarted(connection, result):
            try:
                connection.call_finish(result)
            except GLib.Error:
                self.toast("The system could not restart.")
        self.proxy.get_connection().call("org.freedesktop.login1", "/org/freedesktop/login1",
                                         "org.freedesktop.login1.Manager", "Reboot",
                                         GLib.Variant("(b)", (True,)), None, Gio.DBusCallFlags.NONE,
                                         120000, None, restarted)


if __name__ == "__main__":
    if os.geteuid() == 0:
        raise SystemExit("Software Updates runs as the signed-in desktop user.")
    sys.exit(UpdateApp().run())
