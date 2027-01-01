# SPDX-License-Identifier: GPL-2.0-or-later

import logging
from gettext import gettext as _
from typing import Optional

from . import autopilot_config as cfg
from . import game_catalog
from . import autopilot_profiles as ap
from .autopilot_service import is_daemon_service_active, ensure_daemon_service_running
from .autopilot_watcher import AutoPilotWatcher, RuleTarget
from .hidpp_devices import CompositeRatbagd
from .window import Window

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gio, GLib, Gtk, Adw  # noqa

logger = logging.getLogger("cheddar.application")


class Application(Adw.Application):
    """A Libadwaita application handling lifecycle, background AutoPilot
    watcher, and window management. System tray is provided by the native
    Rust daemon."""

    def __init__(self, ratbagd_api_version: int) -> None:
        super().__init__(
            application_id="io.github.rilorca.Cheddar",
            flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE,
        )
        GLib.set_prgname("io.github.rilorca.Cheddar")
        GLib.set_application_name("Cheddar")
        self.add_main_option(
            "background",
            ord("b"),
            GLib.OptionFlags.NONE,
            GLib.OptionArg.NONE,
            "Start minimized to system tray in background",
            None,
        )
        self._required_ratbagd_version = ratbagd_api_version
        self._window: Optional[Window] = None
        self._ratbagd: Optional[CompositeRatbagd] = None
        self._watcher: Optional[AutoPilotWatcher] = None
        self._config = cfg.load()
        self._held: bool = False
        self._daemon_active: bool = False

    def do_startup(self) -> None:
        """Called once when application first starts."""
        Adw.Application.do_startup(self)
        game_catalog.start()
        self._build_app_menu()

        # Native Rust daemon provides background AutoPilot & system tray.
        ensure_daemon_service_running()
        self._daemon_active = is_daemon_service_active()
        if not self._daemon_active:
            logger.warning("Could not activate cheddar-autopilot.service; running GUI without daemon")
            self._sync_watcher()

    def init_ratbagd(self) -> CompositeRatbagd:
        if self._ratbagd is None:
            self._ratbagd = CompositeRatbagd(self._required_ratbagd_version)
            self._ratbagd.connect("daemon-disappeared", self._on_ratbagd_disappeared)
        return self._ratbagd

    def _on_ratbagd_disappeared(self, *args) -> None:
        logger.info("ratbagd daemon went idle or stopped; resetting connection")
        self._ratbagd = None

    def do_command_line(self, command_line: Gio.ApplicationCommandLine) -> int:
        """Called on primary instance for every invocation."""
        options = command_line.get_options_dict()
        start_in_background = options.contains("background")

        if start_in_background:
            if not self._daemon_active:
                if not self._held:
                    self.hold()
                    self._held = True
            else:
                ensure_daemon_service_running()
        else:
            self._show_window()

        return 0

    def do_activate(self) -> None:
        """Called on launch or when user activates application from launcher."""
        self._show_window()

    def _show_window(self) -> None:
        ensure_daemon_service_running()
        if self._window is not None:
            self._window.present()
            return
        self._window = Window(self.init_ratbagd, application=self)
        self._window.present()

    # ── AutoPilot background watcher ──────────────────────────────────────────

    def _effective_rules(self) -> dict:
        if not self._config.get("enabled", False):
            return {}
        return self._config.get("rules", {})

    def _sync_watcher(self) -> None:
        if is_daemon_service_active():
            if self._watcher is not None:
                self._watcher.request_stop()
                self._watcher = None
            return

        self._config = cfg.load()
        rules = self._effective_rules()
        default_profile = self._config.get("default_profile", 0)

        if self._watcher is None:
            self._watcher = AutoPilotWatcher(
                rules=rules,
                on_switch=self._on_watcher_switch,
                default_profile=default_profile,
            )
            self._watcher.start()
        else:
            self._watcher.update_rules(rules, default_profile)

    def _on_watcher_switch(self, target: RuleTarget, exe_name: str) -> None:
        GLib.idle_add(self._switch_main_thread, target, exe_name)

    def _switch_main_thread(self, target: RuleTarget, exe_name: str) -> bool:
        try:
            ratbag = self.init_ratbagd()
        except Exception as exc:
            logger.debug("ratbagd unavailable for switch: %s", exc)
            self._ratbagd = None
            return False

        try:
            devices = list(ratbag.devices)
        except Exception as exc:
            logger.debug("Failed to list ratbag devices: %s", exc)
            self._ratbagd = None
            return False

        for device in devices:
            try:
                ap.activate_target(device, target, self._config)
                logger.info("%s: '%s' -> %s", device.name, exe_name, target)
            except Exception as exc:
                logger.error("switch failed on %s: %s", device.name, exc)
                self._ratbagd = None
        return False

    def _is_autopilot_enabled(self) -> bool:
        return bool(self._config.get("enabled", False))

    def _toggle_autopilot(self) -> None:
        new_state = not self._is_autopilot_enabled()
        self._config["enabled"] = new_state
        cfg.save(self._config)
        self._sync_watcher()

        # Update running window GUI if open
        if self._window is not None:
            try:
                mouse_perspective = self._window._get_child("mouse_perspective")
                if hasattr(mouse_perspective, "autopilot_page") and mouse_perspective.autopilot_page:
                    mouse_perspective.autopilot_page._toggle.set_active(new_state)
            except Exception:
                pass

    def notify_config_changed(self) -> None:
        """Called by GUI when rules or default profile are modified."""
        self._sync_watcher()

    # ── Menu & Quit Actions ───────────────────────────────────────────────────

    def _build_app_menu(self) -> None:
        actions = [("about", self._about), ("quit", self._quit)]
        for name, callback in actions:
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", callback)
            self.add_action(action)

    def _about(self, action: Gio.SimpleAction, param: None) -> None:
        about = Adw.AboutDialog(
            application_name="Cheddar",
            application_icon="io.github.rilorca.Cheddar",
            version="0.8",
            website="https://github.com/Rilorca/cheddar",
            issue_url="https://github.com/Rilorca/cheddar/issues",
            license_type=Gtk.License.GPL_2_0,
            translator_credits=_("translator-credits"),
        )
        about.present(self._window)

    def _quit(self, action: Gio.SimpleAction, param: None) -> None:
        self._full_quit()

    def _full_quit(self) -> None:
        """Completely exit the application."""
        if self._watcher is not None:
            self._watcher.request_stop()
            self._watcher = None

        for window in list(self.get_windows()):
            window.close()

        if self._held:
            self.release()
            self._held = False

        self.quit()
