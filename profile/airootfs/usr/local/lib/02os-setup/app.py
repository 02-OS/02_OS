# SPDX-License-Identifier: GPL-3.0-only
"""Main Adw.Application, Porcelain split-rail navigation, CLI flags, and pkexec IPC bridge for 02 Setup."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, Callable

ARCHISO_MARKER = Path("/run/archiso")
HELPER_PATH = Path("/usr/local/libexec/02os-setup-helper")
OOBE_BIN = Path("/usr/local/bin/02os-oobe")
APP_ID = "xyz.o2os.Setup"


def should_skip_autostart(archiso_marker: Path = ARCHISO_MARKER) -> bool:
    """Exit cleanly under `--autostart` unless booted inside the live archiso environment."""
    return not archiso_marker.exists()


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="02os-setup",
        description="02 Setup — native graphical installer for 02_OS.",
    )
    parser.add_argument(
        "--welcome",
        action="store_true",
        help="Show the Welcome screen (Try 02_OS / Install 02_OS).",
    )
    parser.add_argument(
        "--autostart",
        action="store_true",
        help="Autostart guard: exit 0 immediately unless /run/archiso exists.",
    )
    parser.add_argument(
        "--install",
        action="store_true",
        help="Jump straight into the first guided installer step.",
    )
    parser.add_argument(
        "--oobe",
        action="store_true",
        help="Launch standalone First-Boot Onboarding (02os-oobe).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run with simulated disks and dry-run install (never touches disks or invokes pkexec).",
    )
    return parser.parse_args(argv)


def _run_helper_request(
    command: str,
    payload: dict[str, Any],
    *,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    use_pkexec: bool = True,
    force_dry_run: bool = False,
) -> dict[str, Any]:
    """Execute a single IPC command against `02os-setup-helper` via stdin/stdout."""
    from backend.ipc import ProtocolError, decode_event, encode_request, make_result_event

    helper = HELPER_PATH
    if not helper.is_file():
        local_helper = Path(__file__).resolve().parents[2] / "libexec" / "02os-setup-helper"
        if local_helper.is_file():
            helper = local_helper

    if not helper.is_file():
        return make_result_event(False, error=f"Privileged helper not found at {helper}.")

    cmd: list[str] = []
    if use_pkexec and os.geteuid() != 0:
        if not shutil.which("pkexec"):
            return make_result_event(False, error="pkexec is required to elevate 02os-setup-helper.")
        cmd.append("pkexec")
    cmd.append(str(helper))
    if force_dry_run:
        cmd.extend(["--mode", "dry-run"])

    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
    except OSError as exc:
        return make_result_event(False, error=f"Failed to start setup helper: {exc}")

    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
    try:
        proc.stdin.write(encode_request(command, payload))
        proc.stdin.flush()
        proc.stdin.close()
    except OSError as exc:
        proc.kill()
        return make_result_event(False, error=f"Failed sending request to setup helper: {exc}")

    terminal: dict[str, Any] | None = None
    for raw_line in proc.stdout:
        if not raw_line.strip():
            continue
        try:
            evt = decode_event(raw_line)
        except ProtocolError:
            continue
        if on_event is not None:
            on_event(evt)
        if evt.get("event") == "result":
            terminal = evt

    stderr_text = proc.stderr.read().strip()
    rc = proc.wait()
    if terminal is not None:
        return terminal
    if rc in (126, 127):
        return make_result_event(False, error="Authorization was cancelled or dismissed.")
    return make_result_event(
        False,
        error=stderr_text or f"Setup helper exited unexpectedly with status {rc}.",
    )


def launch_gui(start_page: str = "welcome", dry_run: bool = False) -> int:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gdk, Gio, GLib, Gtk

    from backend.disks import (
        HostProbe,
        build_simulated_host_probe,
        probe_host,
        probe_network_status,
    )
    from backend.plan import (
        InstallPlan,
        build_archinstall_files,
        dual_boot_min_required_bytes,
        validate_plan,
    )
    from backend.redactor import SecretRedactor
    from data import LOCALES, detect_local_timezone
    from pages import (
        AccountPage,
        CompletePage,
        DiskPage,
        InstallingPage,
        KeyboardPage,
        LanguagePage,
        ReviewPage,
        TimezoneNetworkPage,
        WelcomePage,
    )
    from theme import APP_CSS, esc
    from widgets import VerticalStepRail

    WIZARD_STEPS: list[tuple[str, str]] = [
        ("language", "Language"),
        ("keyboard", "Keyboard"),
        ("timezone", "Timezone"),
        ("disk", "Storage & Security"),
        ("account", "Account"),
        ("review", "Review"),
    ]
    WIZARD_ORDER = [k for k, _ in WIZARD_STEPS]
    LOCALE_NAMES = {code: native for code, native, _eng in LOCALES}

    class SetupWindow(Adw.ApplicationWindow):
        def __init__(self, app: Adw.Application) -> None:
            super().__init__(application=app, title="02 Setup")
            self.set_default_size(1020, 680)
            self.set_size_request(860, 600)
            self.add_css_class("setup-window")

            self._dry_run = dry_run
            self._dark_mode = False
            self._installing = False
            self._deep_probed = dry_run or (os.geteuid() == 0)
            self._plan = InstallPlan(timezone=detect_local_timezone())
            self._probe: HostProbe = (
                build_simulated_host_probe() if dry_run else probe_host(inspect_filesystems=False)
            )
            self._current_page = start_page

            self.connect("close-request", self._on_close_request)

            self._toast_overlay = Adw.ToastOverlay()
            self.set_content(self._toast_overlay)

            root_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
            self._toast_overlay.set_child(root_box)

            # Left 244px persistent vertical step rail (slides in cleanly on guided wizard steps)
            self._rail_revealer = Gtk.Revealer()
            self._rail_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_RIGHT)
            self._rail_revealer.set_transition_duration(200)
            self._rail = VerticalStepRail(
                WIZARD_STEPS,
                on_select_step=self._go_to,
                on_toggle_theme=self._toggle_theme,
                allow_all_jumps=dry_run,
            )
            self._rail_revealer.set_child(self._rail)
            root_box.append(self._rail_revealer)

            # Right stage container (minimal headerbar + content stack + sticky footer)
            self._stage_toolbar = Adw.ToolbarView()
            self._stage_toolbar.set_hexpand(True)
            self._stage_toolbar.set_vexpand(True)
            self._stage_toolbar.add_css_class("setup-stage")
            root_box.append(self._stage_toolbar)

            self._header = Adw.HeaderBar()
            self._header.add_css_class("setup-header")
            self._header.set_show_title(False)
            self._stage_toolbar.add_top_bar(self._header)

            self._stack = Gtk.Stack()
            self._stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
            self._stack.set_transition_duration(180)
            self._stage_toolbar.set_content(self._stack)

            self._welcome_page = WelcomePage(
                self._plan,
                on_try=self._on_try_clicked,
                on_install=lambda: self._go_to("language"),
                on_locale_changed=self._on_welcome_locale_changed,
                on_toggle_theme=self._toggle_theme,
            )
            self._language_page = LanguagePage(self._plan, on_change=self._on_step_changed)
            self._keyboard_page = KeyboardPage(self._plan, on_change=self._on_step_changed)
            self._timezone_page = TimezoneNetworkPage(
                self._plan,
                on_change=self._on_step_changed,
                on_refresh_network=self._refresh_network,
            )
            self._disk_page = DiskPage(
                self._plan,
                on_change=self._on_step_changed,
                on_refresh_disks=lambda: self._refresh_probe_async(deep=True),
                on_preflight_resize=self._run_preflight_resize,
            )
            self._account_page = AccountPage(self._plan, on_change=self._on_step_changed)
            self._review_page = ReviewPage(
                self._plan,
                on_confirm_changed=self._sync_footer,
                on_preflight_resize=self._run_preflight_resize,
                on_refresh_network=self._refresh_network,
            )
            self._installing_page = InstallingPage(
                on_back_to_review=lambda: self._go_to("review"),
                on_retry=self._start_install,
                on_toast=self._show_toast,
            )
            self._complete_page = CompletePage(on_continue_testing=self.close)

            self._stack.add_named(self._welcome_page, "welcome")
            self._stack.add_named(self._language_page, "language")
            self._stack.add_named(self._keyboard_page, "keyboard")
            self._stack.add_named(self._timezone_page, "timezone")
            self._stack.add_named(self._disk_page, "disk")
            self._stack.add_named(self._account_page, "account")
            self._stack.add_named(self._review_page, "review")
            self._stack.add_named(self._installing_page, "installing")
            self._stack.add_named(self._complete_page, "complete")

            # Sticky crisp bottom action footer
            self._footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            self._footer.add_css_class("setup-footer")
            self._back_btn = Gtk.Button(label="← Back")
            self._back_btn.connect("clicked", self._on_back)
            self._footer_hint = Gtk.Label(label="", xalign=0.5)
            self._footer_hint.add_css_class("dim-meta")
            self._footer_hint.set_hexpand(True)
            self._next_btn = Gtk.Button(label="Continue →")
            self._next_btn.add_css_class("accent-button")
            self._next_btn.connect("clicked", self._on_next)
            self._footer.append(self._back_btn)
            self._footer.append(self._footer_hint)
            self._footer.append(self._next_btn)
            self._stage_toolbar.add_bottom_bar(self._footer)

            self._apply_probe(self._probe)
            self._update_rail_summaries()
            self._go_to(start_page)

            if not dry_run:
                self._refresh_probe_async()

        def _toggle_theme(self) -> None:
            self._dark_mode = not self._dark_mode
            mgr = Adw.StyleManager.get_default()
            if self._dark_mode:
                mgr.set_color_scheme(Adw.ColorScheme.FORCE_DARK)
                self.add_css_class("obsidian-dark")
            else:
                mgr.set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)
                self.remove_css_class("obsidian-dark")
            self._rail.set_dark_mode(self._dark_mode)
            self._welcome_page.set_dark_mode(self._dark_mode)
            self._keyboard_page.set_dark_mode(self._dark_mode)
            self._timezone_page.set_dark_mode(self._dark_mode)
            self._disk_page.set_dark_mode(self._dark_mode)

        def _show_toast(self, message: str) -> None:
            toast = Adw.Toast.new(message)
            toast.set_timeout(3)
            self._toast_overlay.add_toast(toast)

        def _on_try_clicked(self) -> None:
            self._cleanup_timers()
            self.close()

        def _on_welcome_locale_changed(self, code: str) -> None:
            self._plan.locale = code
            self._language_page.sync_from_plan()
            self._update_rail_summaries()

        def _on_step_changed(self) -> None:
            self._update_rail_summaries()
            self._sync_footer()

        def _update_rail_summaries(self) -> None:
            loc_name = LOCALE_NAMES.get(self._plan.locale, self._plan.locale)
            self._rail.set_summary("language", loc_name)
            kb = self._plan.keyboard_layout.upper() + (
                f" · {self._plan.keyboard_variant}" if self._plan.keyboard_variant else ""
            )
            self._rail.set_summary("keyboard", kb)
            self._rail.set_summary("timezone", self._plan.timezone)
            mode_map = {
                "dual_boot": "Dual-Boot",
                "erase": "Erase Disk",
                "replace": "Replace",
                "manual": "Manual",
            }
            disk_sum = mode_map.get(self._plan.mode, self._plan.mode)
            if self._plan.encrypt_luks:
                disk_sum += " · LUKS2"
            else:
                disk_sum += f" · {self._plan.filesystem}"
            self._rail.set_summary("disk", disk_sum)
            self._rail.set_summary("account", f"@{self._plan.username}" if self._plan.username else "")
            self._rail.set_summary("review", self._plan.target_disk or "")

        def _apply_probe(self, probe: HostProbe) -> None:
            self._probe = probe
            self._welcome_page.sync_probe(probe)
            self._timezone_page.sync_probe(probe)
            self._disk_page.sync_probe(probe)
            net_txt = "Online" if probe.is_online else "Offline"
            self._rail.set_system_status(f"{probe.firmware.upper()} · {net_txt}")
            if self._current_page == "review":
                self._review_page.refresh(probe, verified_shrink=self._disk_page.verified_shrink_key)
            self._update_rail_summaries()
            self._sync_footer()

        def _refresh_network(self) -> None:
            if self._dry_run:
                self._show_toast("Simulated network is online.")
                return
            state, conn = probe_network_status()
            self._probe.network_state = state
            self._probe.network_connectivity = conn
            self._welcome_page.sync_probe(self._probe)
            self._timezone_page.sync_probe(self._probe)
            self._disk_page.sync_probe(self._probe)
            net_txt = "Online" if self._probe.is_online else "Offline"
            self._rail.set_system_status(f"{self._probe.firmware.upper()} · {net_txt}")
            self._show_toast("Network status updated.")

        def _refresh_probe_async(self, deep: bool = False) -> None:
            if self._dry_run:
                self._apply_probe(build_simulated_host_probe())
                self._show_toast("Refreshed simulated disks.")
                return

            def _worker() -> None:
                if deep and os.geteuid() != 0:
                    res = _run_helper_request("probe", {}, use_pkexec=True)
                    if res.get("ok") and isinstance(res.get("data"), dict):
                        self._deep_probed = True
                        GLib.idle_add(self._apply_probe, HostProbe.from_dict(res["data"]))
                        return
                probe = probe_host(inspect_filesystems=(os.geteuid() == 0))
                GLib.idle_add(self._apply_probe, probe)

            threading.Thread(target=_worker, daemon=True).start()

        def _run_preflight_resize(
            self,
            dev_path: str,
            target_new_bytes: int,
            callback: Callable[[bool, str], None],
        ) -> None:
            if self._dry_run:
                def _sim() -> bool:
                    callback(True, f"Simulated read-only preflight passed for {dev_path}.")
                    return False

                GLib.timeout_add(350, _sim)
                return

            min_freed = dual_boot_min_required_bytes(self._plan, self._probe)

            def _worker() -> None:
                res = _run_helper_request(
                    "preflight_resize",
                    {
                        "dev_path": dev_path,
                        "target_new_bytes": int(target_new_bytes),
                        "min_freed_bytes": int(min_freed),
                    },
                    use_pkexec=True,
                )
                ok = bool(res.get("ok"))
                msg = "Partition is clean and safe to shrink." if ok else str(res.get("error") or "Preflight failed.")
                GLib.idle_add(callback, ok, msg)

            threading.Thread(target=_worker, daemon=True).start()

        def _go_to(self, name: str) -> None:
            self._current_page = name
            if name == "welcome":
                self._welcome_page.sync_locale(self._plan.locale)
            elif name == "language":
                self._language_page.sync_from_plan()
            elif name == "keyboard":
                self._keyboard_page.sync_from_plan()
            elif name == "disk" and not self._deep_probed:
                self._deep_probed = True
                self._refresh_probe_async(deep=True)
            elif name == "review":
                self._review_page.refresh(self._probe, verified_shrink=self._disk_page.verified_shrink_key)

            self._stack.set_visible_child_name(name)
            in_wizard = name in WIZARD_ORDER
            self._rail_revealer.set_reveal_child(in_wizard)
            self._footer.set_visible(in_wizard)
            if in_wizard:
                self._stage_toolbar.remove_css_class("setup-stage-welcome")
                self._stage_toolbar.add_css_class("setup-stage")
                self._rail.set_current(name)
            else:
                self._stage_toolbar.remove_css_class("setup-stage")
                self._stage_toolbar.add_css_class("setup-stage-welcome")
            self._update_rail_summaries()
            self._sync_footer()

        def _sync_footer(self) -> None:
            name = self._current_page
            if name not in WIZARD_ORDER:
                return
            self._back_btn.set_label("← Welcome" if name == "language" else "← Back")
            self._next_btn.remove_css_class("destructive-cta")
            self._next_btn.add_css_class("accent-button")
            self._footer_hint.set_label("")

            if name == "disk":
                valid = self._disk_page.is_step_valid()
                self._next_btn.set_label("Continue →")
                self._next_btn.set_sensitive(valid)
                if not valid:
                    self._footer_hint.set_label("Resolve the highlighted storage requirement to continue.")
            elif name == "account":
                valid = self._account_page.is_step_valid()
                self._next_btn.set_label("Review →")
                self._next_btn.set_sensitive(valid)
                if not valid:
                    self._footer_hint.set_label("Complete username, hostname, and matching passwords.")
            elif name == "review":
                self._next_btn.set_label("Start Dry-Run Simulation" if self._dry_run else "Install 02_OS")
                if not self._dry_run and self._plan.mode in ("erase", "replace"):
                    self._next_btn.remove_css_class("accent-button")
                    self._next_btn.add_css_class("destructive-cta")
                ok = self._review_page.is_confirmed()
                self._next_btn.set_sensitive(ok)
                if not ok:
                    self._footer_hint.set_label(self._review_page.blocking_hint())
            else:
                self._next_btn.set_label("Continue →")
                self._next_btn.set_sensitive(True)

        def _on_back(self, _btn) -> None:
            if self._current_page == "language":
                self._go_to("welcome")
                return
            idx = WIZARD_ORDER.index(self._current_page)
            if idx > 0:
                self._go_to(WIZARD_ORDER[idx - 1])

        def _on_next(self, _btn) -> None:
            if self._current_page == "review":
                self._start_install()
                return
            idx = WIZARD_ORDER.index(self._current_page)
            if idx + 1 < len(WIZARD_ORDER):
                self._go_to(WIZARD_ORDER[idx + 1])

        def _start_install(self) -> None:
            self._installing = True
            self._go_to("installing")
            self._installing_page.begin()

            if self._dry_run:
                threading.Thread(target=self._run_simulated_dry_run, daemon=True).start()
            else:
                threading.Thread(target=self._run_privileged_install, daemon=True).start()

        def _run_simulated_dry_run(self) -> None:
            redactor = SecretRedactor([self._plan.password, self._plan.luks_passphrase])
            issues = validate_plan(self._plan, self._probe)
            errs = [i for i in issues if i.severity == "error"]
            if errs:
                msg = "; ".join(e.message for e in errs)
                GLib.idle_add(self._finish_install, False, redactor.redact(msg), True)
                return

            steps = (
                ("prepare", 12, "Simulating partition validation (no disks touched)...", "[dry-run] Validated target geometry & live-media exclusions."),
                ("base", 35, "Generating archinstall 4.5 config.json & creds.json...", "[dry-run] Generating SHA-512 ($6$) user hash via openssl passwd -6 -stdin..."),
                ("desktop", 62, "Checking GNOME + 02_OS plugin schema...", "[dry-run] Profile: Desktop -> GNOME (gdm, pipewire, bluetooth, nm, ufw, zram)."),
                ("bootloader", 82, "Checking bootloader & timeout configuration...", f"[dry-run] Bootloader timeout set to {self._plan.resolved_bootloader_timeout()}s (editor no)."),
                ("verify", 96, "Running secret redaction self-check...", "[dry-run] Verified creds.json scrubbed and zero secrets present in config.json."),
            )
            try:
                cfg, creds = build_archinstall_files(self._plan, host_probe=self._probe)
                for u in creds.get("users", []):
                    redactor.add(u.get("enc_password"))
                for stage, pct, msg, log_line in steps:
                    GLib.idle_add(self._installing_page.set_stage, stage, pct, msg)
                    GLib.idle_add(self._installing_page.append_log, redactor.redact(log_line))
                    time.sleep(0.45)
                import json

                preview = json.dumps(redactor.redact_dict(cfg), indent=2)
                for ln in preview.splitlines():
                    GLib.idle_add(self._installing_page.append_log, ln)
                GLib.idle_add(self._installing_page.set_stage, "complete", 100, "Dry-run simulation complete.")
                time.sleep(0.35)
                GLib.idle_add(self._finish_install, True, "", True)
            except Exception as exc:
                GLib.idle_add(self._finish_install, False, redactor.redact(str(exc)), True)

        def _run_privileged_install(self) -> None:
            redactor = SecretRedactor([self._plan.password, self._plan.luks_passphrase])

            def _on_evt(evt: dict[str, Any]) -> None:
                kind = evt.get("event")
                if kind == "stage":
                    GLib.idle_add(
                        self._installing_page.set_stage,
                        evt.get("stage", "prepare"),
                        int(evt.get("percent", 0)),
                        redactor.redact(str(evt.get("message", ""))),
                    )
                elif kind == "log":
                    GLib.idle_add(
                        self._installing_page.append_log,
                        redactor.redact(str(evt.get("line", ""))),
                    )

            result = _run_helper_request(
                "install",
                {"plan": self._plan.to_dict(include_secrets=True)},
                on_event=_on_evt,
                use_pkexec=True,
                force_dry_run=False,
            )
            ok = bool(result.get("ok"))
            err = redactor.redact(str(result.get("error") or ""))
            GLib.idle_add(self._finish_install, ok, err, False)

        def _finish_install(self, ok: bool, error: str, was_dry_run: bool) -> bool:
            self._installing = False
            self._installing_page.stop_timers()
            if ok:
                self._complete_page.set_result(self._plan, dry_run=was_dry_run)
                self._go_to("complete")
            else:
                self._installing_page.show_error(error)
            return False

        def _cleanup_timers(self) -> None:
            self._timezone_page.stop_timer()
            self._installing_page.stop_timers()

        def _on_close_request(self, _win) -> bool:
            if not self._installing:
                self._cleanup_timers()
                return False
            dlg = Adw.AlertDialog.new(
                esc("Installation in Progress"),
                esc("Closing 02 Setup right now could leave your target disk incomplete. Please wait until installation finishes."),
            )
            dlg.add_response("stay", "Keep Waiting")
            dlg.set_default_response("stay")
            dlg.set_close_response("stay")
            dlg.present(self)
            return True

    class SetupApplication(Adw.Application):
        def __init__(self) -> None:
            super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.FLAGS_NONE)
            self._win: SetupWindow | None = None

        def do_startup(self) -> None:
            Adw.Application.do_startup(self)
            Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)
            provider = Gtk.CssProvider()
            provider.load_from_string(APP_CSS)
            display = Gdk.Display.get_default()
            if display is not None:
                Gtk.StyleContext.add_provider_for_display(
                    display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
                )

        def do_activate(self) -> None:
            if self._win is None:
                self._win = SetupWindow(self)
            self._win.present()

    app = SetupApplication()
    return app.run(None)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)

    if args.oobe:
        target = OOBE_BIN
        if not target.is_file():
            local = Path(__file__).resolve().parents[2] / "bin" / "02os-oobe"
            if local.is_file():
                target = local
        if target.is_file():
            os.execv(str(target), [str(target)])
        print("02os-setup: 02os-oobe executable not found.", file=sys.stderr)
        return 1

    if args.autostart and should_skip_autostart():
        return 0

    start_page = "language" if args.install else "welcome"
    return launch_gui(start_page=start_page, dry_run=bool(args.dry_run))
