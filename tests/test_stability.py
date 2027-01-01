# SPDX-License-Identifier: GPL-2.0-or-later

import os
import sys
import unittest
from unittest.mock import MagicMock, patch

import gi

gi.require_version("Gio", "2.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gio, GLib, GObject, Gtk, Adw  # noqa

Adw.init()

# Add project root to sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

# Register GResource bundle if available
gresource_paths = [
    os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "builddir-gtk4", "data", "cheddar.gresource")),
    os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "builddir", "data", "cheddar.gresource")),
    os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "builddir-local", "data", "cheddar.gresource")),
    "/usr/share/cheddar/cheddar.gresource",
    "/usr/local/share/cheddar/cheddar.gresource",
]
for gres in gresource_paths:
    if os.path.exists(gres):
        try:
            res = Gio.resource_load(gres)
            Gio.Resource._register(res)
            break
        except Exception:
            pass

from cheddar import autostart
from cheddar.autopilot_watcher import AutoPilotWatcher
from cheddar.ratbagd import RatbagdDevice, RatbagdProfile


class TestRatbagdStability(unittest.TestCase):
    """Unit tests verifying that ratbagd edge-cases (like None index) do not crash."""

    def test_active_profile_changed_with_none_index(self):
        """Verify that _on_active_profile_changed does not throw TypeError when
        profile.index is None (regression test for bug causing Cheddar exit)."""

        # Mock RatbagdDevice and RatbagdProfile
        mock_device = MagicMock(spec=RatbagdDevice)
        mock_device._profiles = [MagicMock(spec=RatbagdProfile), MagicMock(spec=RatbagdProfile)]
        mock_device.emit = MagicMock()

        # Create a mock profile where index is None
        mock_profile = MagicMock(spec=RatbagdProfile)
        mock_profile.is_active = True
        mock_profile.index = None

        # Call the actual method from RatbagdDevice
        RatbagdDevice._on_active_profile_changed(mock_device, mock_profile, None)

        # Should emit with the profile fallback, NOT raise TypeError
        mock_device.emit.assert_called_once_with("active-profile-changed", mock_profile)

    def test_active_profile_changed_with_valid_index(self):
        """Verify that _on_active_profile_changed properly indexes when index is valid."""
        mock_device = MagicMock(spec=RatbagdDevice)
        p0 = MagicMock(spec=RatbagdProfile)
        p1 = MagicMock(spec=RatbagdProfile)
        mock_device._profiles = [p0, p1]
        mock_device.emit = MagicMock()

        mock_profile = MagicMock(spec=RatbagdProfile)
        mock_profile.is_active = True
        mock_profile.index = 1

        RatbagdDevice._on_active_profile_changed(mock_device, mock_profile, None)
        mock_device.emit.assert_called_once_with("active-profile-changed", p1)

    def test_active_profile_changed_with_out_of_bounds_index(self):
        """Verify that _on_active_profile_changed handles out-of-bounds index safely."""
        mock_device = MagicMock(spec=RatbagdDevice)
        p0 = MagicMock(spec=RatbagdProfile)
        mock_device._profiles = [p0]
        mock_device.emit = MagicMock()

        mock_profile = MagicMock(spec=RatbagdProfile)
        mock_profile.is_active = True
        mock_profile.index = 99

        RatbagdDevice._on_active_profile_changed(mock_device, mock_profile, None)
        mock_device.emit.assert_called_once_with("active-profile-changed", mock_profile)


class TestAutostart(unittest.TestCase):
    """Unit tests for XDG autostart configuration."""

    def test_enable_and_disable_autostart(self):
        """Test enabling and disabling autostart file generation in isolation."""
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            test_autostart_file = os.path.join(tmpdir, "io.github.rilorca.Cheddar.desktop")
            test_legacy_file = os.path.join(tmpdir, "cheddar.desktop")

            with patch("cheddar.autostart._get_autostart_dir", return_value=tmpdir), \
                 patch("cheddar.autostart._get_autostart_path", return_value=test_autostart_file), \
                 patch("cheddar.autostart._get_legacy_path", return_value=test_legacy_file), \
                 patch("cheddar.autopilot_service.enable_daemon_service") as mock_enable_daemon, \
                 patch("cheddar.autopilot_service.disable_daemon_service") as mock_disable_daemon, \
                 patch("cheddar.autopilot_service.ensure_daemon_service_running"), \
                 patch("cheddar.autopilot_service.is_daemon_service_enabled", return_value=False):

                # Enable autostart
                self.assertTrue(autostart.set_autostart_enabled(True))
                mock_enable_daemon.assert_called_once()
                self.assertTrue(autostart.is_autostart_enabled())

                self.assertTrue(os.path.isfile(test_autostart_file))

                with open(test_autostart_file, "r", encoding="utf-8") as f:
                    content = f.read()

                self.assertIn("[Desktop Entry]", content)
                self.assertIn("--background", content)
                self.assertIn("X-GNOME-Autostart-enabled=true", content)

                # Disable autostart
                self.assertTrue(autostart.set_autostart_enabled(False))
                mock_disable_daemon.assert_called_once()
                self.assertFalse(autostart.is_autostart_enabled())
                self.assertFalse(os.path.isfile(test_autostart_file))

    def test_appimage_autostart_uses_appimage_path(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            test_file = os.path.join(tmpdir, "io.github.rilorca.Cheddar.desktop")
            legacy_file = os.path.join(tmpdir, "cheddar.desktop")
            with patch("cheddar.autostart._get_autostart_dir", return_value=tmpdir), \
                 patch("cheddar.autostart._get_autostart_path", return_value=test_file), \
                 patch("cheddar.autostart._get_legacy_path", return_value=legacy_file), \
                 patch("cheddar.autostart.is_flatpak", return_value=False), \
                 patch("cheddar.autopilot_service.enable_daemon_service"), \
                 patch("cheddar.autopilot_service.ensure_daemon_service_running"), \
                 patch("cheddar.autopilot_service.is_daemon_service_enabled", return_value=False), \
                 patch.dict(os.environ, {"APPIMAGE": "/home/user/My Apps/Cheddar.AppImage"}):
                self.assertTrue(autostart.set_autostart_enabled(True))
                with open(test_file, "r", encoding="utf-8") as f:
                    content = f.read()
                self.assertIn(
                    'Exec="/home/user/My Apps/Cheddar.AppImage" --background',
                    content,
                )

    def test_flatpak_autostart_uses_host_config_dir(self):
        """Flatpak's XDG_CONFIG_HOME is app-private; autostart must target host."""
        with patch("cheddar.autostart.is_flatpak", return_value=True), patch.dict(
            os.environ, {"XDG_CONFIG_HOME": "/tmp/flatpak-app-config"}
        ):
            self.assertEqual(
                autostart._get_autostart_dir(),
                os.path.join(os.path.expanduser("~/.config"), "autostart"),
            )

    def test_native_autostart_honors_xdg_config_home(self):
        with patch("cheddar.autostart.is_flatpak", return_value=False), patch.dict(
            os.environ, {"XDG_CONFIG_HOME": "/tmp/custom-config"}
        ):
            self.assertEqual(
                autostart._get_autostart_dir(),
                os.path.join("/tmp/custom-config", "autostart"),
            )


class TestAutoPilotWatcherStability(unittest.TestCase):
    """Unit tests for AutoPilotWatcher exception resilience."""

    def test_watcher_tick_exception_resilience(self):
        """Ensure that an unexpected exception during tick does not crash the loop."""
        callback = MagicMock()
        watcher = AutoPilotWatcher(rules={"game.exe": 1}, on_switch=callback)

        # Force _tick to raise an exception
        with patch.object(watcher, "_tick", side_effect=RuntimeError("Simulated proc error")):
            # Running loop for one tick iteration via event timeout
            watcher._stop_event.set()
            # _loop should complete without uncaught exception
            watcher._loop()

        self.assertFalse(watcher.is_running())


class TestFaugusIntegration(unittest.TestCase):
    """Unit tests for Faugus launcher game detection and AutoPilot profile switching."""

    def test_faugus_discovery_if_present(self):
        """If Faugus is installed on the system (e.g. user has Battle.net with WoW & HotS),
        verify they are properly detected with the right executables."""
        from cheddar.autopilot_games import installed_games

        games_by_name = {g.name: g for g in installed_games()}
        # If user has Battle.net / WoW / HotS installed via Faugus on this machine:
        if "World of Warcraft" in games_by_name:
            wow = games_by_name["World of Warcraft"]
            self.assertEqual(wow.source, "Faugus")
            self.assertEqual(wow.exe, "wow.exe")
            self.assertTrue(wow.icon and os.path.isfile(wow.icon))

        if "Heroes of the Storm" in games_by_name:
            hots = games_by_name["Heroes of the Storm"]
            self.assertEqual(hots.source, "Faugus")
            self.assertIn("heroes of the storm", hots.exe)
            self.assertTrue(hots.icon and os.path.isfile(hots.icon))

        if "Battle.net" in games_by_name:
            bnet = games_by_name["Battle.net"]
            self.assertEqual(bnet.source, "Faugus")
            self.assertEqual(bnet.exe, "battle.net.exe")

    def test_faugus_mocked_prefix_scanning(self):
        """Test _scan_faugus with a mock Faugus configuration and Wine prefix."""
        import json
        import tempfile
        from cheddar.autopilot_games import _scan_faugus

        with tempfile.TemporaryDirectory() as tmpdir:
            faugus_root = os.path.join(tmpdir, "faugus")
            prefix_dir = os.path.join(tmpdir, "prefix")
            shortcuts_dir = os.path.join(prefix_dir, "drive_c", "proton_shortcuts")
            icons_dir = os.path.join(shortcuts_dir, "icons", "256x256", "apps")
            game_install_dir = os.path.join(prefix_dir, "drive_c", "Program Files (x86)", "Test Game")

            os.makedirs(faugus_root)
            os.makedirs(icons_dir)
            os.makedirs(game_install_dir)

            # Create dummy game executable (>100KB so _find_game_exe accepts it)
            game_exe = os.path.join(game_install_dir, "TestGame.exe")
            with open(game_exe, "wb") as f:
                f.write(b"\0" * (120 * 1024))

            # Create dummy icon
            icon_file = os.path.join(icons_dir, "testgame_icon.png")
            with open(icon_file, "wb") as f:
                f.write(b"\0" * 100)

            # Create proton_shortcuts desktop file
            desktop_content = (
                f"[Desktop Entry]\n"
                f"Name=Test Game\n"
                f"Path={game_install_dir}\n"
                f"Icon=testgame_icon\n"
                f"StartupWMClass=testgame.exe\n"
            )
            with open(os.path.join(shortcuts_dir, "Test Game.desktop"), "w") as f:
                f.write(desktop_content)

            # Create games.json
            games_json_data = [
                {
                    "gameid": "test_game",
                    "title": "Test Game",
                    "path": game_exe,
                    "prefix": prefix_dir,
                    "icon": icon_file,
                }
            ]
            with open(os.path.join(faugus_root, "games.json"), "w") as f:
                json.dump(games_json_data, f)

            with patch("cheddar.autopilot_games._FAUGUS_ROOTS", (faugus_root,)):
                scanned = _scan_faugus()
                self.assertEqual(len(scanned), 1)
                self.assertEqual(scanned[0].name, "Test Game")
                self.assertEqual(scanned[0].exe, "testgame.exe")
                self.assertEqual(scanned[0].source, "Faugus")
                self.assertEqual(scanned[0].icon, icon_file)

    def test_watcher_hots_matching_with_spaces_and_arch(self):
        """Test AutoPilotWatcher matching for Heroes of the Storm when process is
        HeroesOfTheStorm_x64.exe and rule is 'heroes of the storm.exe'."""
        from cheddar.autopilot_watcher import AutoPilotWatcher, _add_name

        names = set()
        _add_name(names, "HeroesOfTheStorm_x64.exe")

        self.assertIn("heroesofthestorm_x64.exe", names)
        self.assertIn("heroesofthestorm_x64", names)
        self.assertIn("heroesofthestorm.exe", names)
        self.assertIn("heroesofthestorm", names)

        proc_map = {9999: names}
        switches = []
        watcher = AutoPilotWatcher(
            rules={"heroes of the storm.exe": 2},
            on_switch=lambda p, l: switches.append((p, l)),
            default_profile=0,
        )

        with patch("cheddar.autopilot_watcher._scan_processes", return_value=proc_map), \
             patch("cheddar.autopilot_watcher._focused_pid", return_value=9999):
            watcher._tick()

        self.assertEqual(watcher._active_profile, 2)

    def test_window_daemon_disappeared_and_reconnect(self):
        """Test that Window auto-reconnects when ratbagd disconnects."""
        from cheddar.window import Window
        from cheddar.ratbagd import Ratbagd, RatbagdDevice

        mock_device = MagicMock(spec=RatbagdDevice)
        mock_ratbag = MagicMock(spec=Ratbagd)
        mock_ratbag.devices = [mock_device]
        mock_ratbag.connect = MagicMock(return_value=123)
        mock_ratbag.disconnect = MagicMock()

        mock_init = MagicMock(return_value=mock_ratbag)

        win = MagicMock(spec=Window)
        win._init_ratbagd_cb = mock_init
        win._reconnect_timer_id = 0
        win._ratbag = None
        win._ratbag_handlers = []
        win.stack_perspectives = MagicMock()
        win.props = MagicMock()
        win.props.application = None

        # Bind methods from Window class to our test instance
        win._setup_ratbag = Window._setup_ratbag.__get__(win, Window)
        win._disconnect_ratbag = Window._disconnect_ratbag.__get__(win, Window)
        win._start_reconnect_timer = Window._start_reconnect_timer.__get__(win, Window)
        win._try_reconnect = Window._try_reconnect.__get__(win, Window)
        win._on_daemon_disappeared = Window._on_daemon_disappeared.__get__(win, Window)
        win._present_error_perspective = MagicMock()
        win._present_mouse_perspective = MagicMock()
        win._present_welcome_perspective = MagicMock()

        # Initial setup
        win._setup_ratbag(mock_ratbag)
        self.assertIs(win._ratbag, mock_ratbag)
        self.assertEqual(len(win._ratbag_handlers), 3)

        # Simulate daemon disappearing (idle timeout or crash)
        win._on_daemon_disappeared(mock_ratbag)

        # ratbag should be disconnected and cleared, and timer should be started
        self.assertIsNone(win._ratbag)
        mock_ratbag.disconnect.assert_called_with(123)
        self.assertNotEqual(win._reconnect_timer_id, 0)
        win._present_error_perspective.assert_called()

        # Simulate daemon becoming available again on timer tick
        mock_ratbag2 = MagicMock(spec=Ratbagd)
        mock_ratbag2.devices = [mock_device]
        mock_ratbag2.connect = MagicMock(return_value=456)
        mock_init.return_value = mock_ratbag2

        res = win._try_reconnect()
        self.assertEqual(res, GLib.SOURCE_REMOVE)
        self.assertIs(win._ratbag, mock_ratbag2)
        self.assertEqual(win._reconnect_timer_id, 0)

        # Verify disconnect cleanup
        win._disconnect_ratbag()
        self.assertIsNone(win._ratbag)
        self.assertEqual(len(win._ratbag_handlers), 0)


class TestSeparateLauncherInstalls(unittest.TestCase):
    """Steam and Faugus/Battle.net can both ship Overwatch.exe."""

    def test_installed_games_keeps_same_exe_from_different_launchers(self):
        from cheddar.autopilot_games import Game, installed_games

        steam = Game(
            "Overwatch®",
            "overwatch.exe",
            "Steam",
            "/tmp/steam.png",
            identity="steam:2357570:overwatch.exe",
        )
        faugus = Game(
            "Overwatch",
            "overwatch.exe",
            "Faugus",
            "/tmp/faugus.png",
            identity="wineprefix:/home/rodrigo/Faugus/battlenet:overwatch.exe",
        )
        with patch("cheddar.autopilot_games._scan_steam", return_value=[steam]), \
             patch("cheddar.autopilot_games._scan_lutris", return_value=[]), \
             patch("cheddar.autopilot_games._scan_heroic", return_value=[]), \
             patch("cheddar.autopilot_games._scan_faugus", return_value=[faugus]):
            games = installed_games()

        self.assertEqual(len(games), 2)
        by_source = {g.source: g for g in games}
        self.assertEqual(by_source["Steam"].exe, "overwatch.exe")
        self.assertEqual(by_source["Faugus"].exe, "overwatch.exe")
        self.assertEqual(
            by_source["Steam"].rule_key,
            "steam:2357570:overwatch.exe",
        )
        self.assertEqual(
            by_source["Faugus"].rule_key,
            "wineprefix:/home/rodrigo/faugus/battlenet:overwatch.exe",
        )
        self.assertNotEqual(
            by_source["Steam"].rule_key,
            by_source["Faugus"].rule_key,
        )

    def test_installed_games_unique_exe_keeps_legacy_rule_key(self):
        from cheddar.autopilot_games import Game, installed_games

        game = Game("Disco Elysium", "disco.exe", "Steam", "/tmp/disco.png")
        with patch("cheddar.autopilot_games._scan_steam", return_value=[game]), \
             patch("cheddar.autopilot_games._scan_lutris", return_value=[]), \
             patch("cheddar.autopilot_games._scan_heroic", return_value=[]), \
             patch("cheddar.autopilot_games._scan_faugus", return_value=[]):
            games = installed_games()

        self.assertEqual(len(games), 1)
        self.assertEqual(games[0].rule_key, "disco.exe")

    def test_watcher_matches_steam_and_faugus_rules_separately(self):
        from cheddar.autopilot_watcher import (
            AutoPilotWatcher,
            _add_name,
            _add_process_identity,
        )

        steam_key = "steam:2357570:overwatch.exe"
        faugus_key = (
            "wineprefix:/home/rodrigo/faugus/battlenet:overwatch.exe"
        )
        steam_names = set()
        _add_name(steam_names, "Overwatch.exe")
        _add_process_identity(
            steam_names,
            r"Z:\home\rodrigo\.local\share\Steam\steamapps\common\Overwatch\Overwatch.exe",
            {"SteamAppId": "2357570"},
        )
        faugus_names = set()
        _add_name(faugus_names, "Overwatch.exe")
        _add_process_identity(
            faugus_names,
            r"C:\Program Files (x86)\Overwatch\_retail_\Overwatch.exe",
            {"WINEPREFIX": "/home/rodrigo/Faugus/battlenet"},
        )

        switches = []
        watcher = AutoPilotWatcher(
            rules={steam_key: 1, faugus_key: 2},
            on_switch=lambda target, exe: switches.append((target, exe)),
            default_profile=0,
        )
        procs = {100: steam_names, 200: faugus_names}

        with patch("cheddar.autopilot_watcher._scan_processes", return_value=procs), \
             patch("cheddar.autopilot_watcher._focused_pid", return_value=100):
            watcher._tick()
        self.assertEqual(switches[-1], (1, steam_key))

        with patch("cheddar.autopilot_watcher._scan_processes", return_value=procs), \
             patch("cheddar.autopilot_watcher._focused_pid", return_value=200):
            watcher._tick()
        self.assertEqual(switches[-1], (2, faugus_key))

    def test_rule_dialog_saves_distinct_rule_keys_for_duplicate_games(self):
        from types import SimpleNamespace
        from cheddar.autopilot_games import Game
        from cheddar.autopilotpage import RuleDialog

        steam = Game(
            "Overwatch®",
            "overwatch.exe",
            "Steam",
            identity="steam:2357570:overwatch.exe",
        )
        faugus = Game(
            "Overwatch",
            "overwatch.exe",
            "Faugus",
            identity="wineprefix:/home/rodrigo/Faugus/battlenet:overwatch.exe",
        )
        profile = SimpleNamespace(index=0, name="Profile 1")
        with patch("cheddar.autopilotpage.installed_games", return_value=[steam, faugus]), \
             patch("cheddar.autopilotpage.ap.load_store", return_value={}):
            dlg = RuleDialog([profile], title="Add game")
            try:
                dlg.game_dropdown.set_selected(1)
                self.assertEqual(dlg.exe_entry.get_text(), "overwatch.exe")
                self.assertEqual(dlg.exe, "steam:2357570:overwatch.exe")

                dlg.game_dropdown.set_selected(2)
                self.assertEqual(dlg.exe_entry.get_text(), "overwatch.exe")
                self.assertEqual(
                    dlg.exe,
                    "wineprefix:/home/rodrigo/faugus/battlenet:overwatch.exe",
                )
            finally:
                dlg.force_close()

        with patch("cheddar.autopilotpage.installed_games", return_value=[steam, faugus]), \
             patch("cheddar.autopilotpage.ap.load_store", return_value={}):
            dlg = RuleDialog(
                [profile],
                exe="steam:2357570:overwatch.exe",
                title="Edit game rule",
            )
            try:
                self.assertEqual(dlg.game_dropdown.get_selected(), 1)
                self.assertEqual(dlg.exe_entry.get_text(), "overwatch.exe")
                self.assertEqual(dlg.exe, "steam:2357570:overwatch.exe")
            finally:
                dlg.force_close()


class TestDeviceCoverageAndHotplug(unittest.TestCase):
    def test_all_svg_lookup_devices_resolve_to_compatible_svg(self):
        import configparser
        import gi

        gi.require_version("Rsvg", "2.0")
        from gi.repository import Gio, Rsvg
        from cheddar.svg import get_svg

        raw = Gio.resources_lookup_data(
            "/io/github/rilorca/Cheddar/svgs/svg-lookup.ini",
            Gio.ResourceLookupFlags.NONE,
        ).get_data()
        config = configparser.ConfigParser()
        config.optionxform = str
        config.read_string(raw.decode("utf-8"))

        checked = 0
        for section in config.sections():
            for match in config[section]["DeviceMatch"].split(";"):
                match = match.strip()
                if not match:
                    continue
                model = match if match.count(":") >= 3 else f"{match}:0"
                handle = Rsvg.Handle.new_from_data(get_svg(model))
                for layer in ("#Device", "#Buttons", "#LEDs"):
                    self.assertTrue(
                        handle.has_sub(layer),
                        f"{section} / {match} missing {layer}",
                    )
                checked += 1
        self.assertGreater(checked, 100)

    def _make_window_for_hotplug(self, mouse, welcome, visible):
        from types import SimpleNamespace
        from cheddar.window import Window

        win = MagicMock(spec=Window)
        stack = MagicMock()
        children = {
            "mouse_perspective": mouse,
            "welcome_perspective": welcome,
            "error_perspective": MagicMock(),
        }
        stack.get_child_by_name.side_effect = lambda name: children.get(name)
        stack.get_visible_child_name.return_value = visible
        win.stack_perspectives = stack
        win.back_button = MagicMock()
        win._present_error_perspective = MagicMock()
        win._present_welcome_perspective = MagicMock()
        win._ratbag = None
        return win, SimpleNamespace

    def test_window_removes_device_from_welcome_without_mouse_selected(self):
        from types import SimpleNamespace
        from cheddar.window import Window

        dev1 = SimpleNamespace(name="Mouse 1")
        dev2 = SimpleNamespace(name="Mouse 2")
        mouse = SimpleNamespace(_device=None)
        welcome = MagicMock()
        win, _ = self._make_window_for_hotplug(
            mouse, welcome, "welcome_perspective"
        )
        ratbag = SimpleNamespace(devices=[dev2])

        Window._on_device_removed(win, ratbag, dev1)

        welcome.remove_device.assert_called_once_with(dev1)
        win._present_error_perspective.assert_not_called()
        win._present_welcome_perspective.assert_not_called()

    def test_window_removing_active_device_with_remaining_devices_opens_picker(self):
        from types import SimpleNamespace
        from cheddar.window import Window

        dev1 = SimpleNamespace(name="Mouse 1")
        dev2 = SimpleNamespace(name="Mouse 2")
        mouse = SimpleNamespace(_device=dev1)
        welcome = MagicMock()
        win, _ = self._make_window_for_hotplug(
            mouse, welcome, "mouse_perspective"
        )
        ratbag = SimpleNamespace(devices=[dev2])

        Window._on_device_removed(win, ratbag, dev1)

        welcome.remove_device.assert_called_once_with(dev1)
        win._present_welcome_perspective.assert_called_once_with([dev2])
        win._present_error_perspective.assert_not_called()

    def test_window_removing_last_device_shows_error(self):
        from types import SimpleNamespace
        from cheddar.window import Window

        dev1 = SimpleNamespace(name="Mouse 1")
        mouse = SimpleNamespace(_device=dev1)
        welcome = MagicMock()
        win, _ = self._make_window_for_hotplug(
            mouse, welcome, "mouse_perspective"
        )
        ratbag = SimpleNamespace(devices=[])

        Window._on_device_removed(win, ratbag, dev1)

        win._present_error_perspective.assert_called_once()

    def test_window_handles_hotplug_add(self):
        from types import SimpleNamespace
        from cheddar.window import Window

        dev1 = SimpleNamespace(name="Mouse 1")
        dev2 = SimpleNamespace(name="Mouse 2")
        mouse = SimpleNamespace(_device=dev1)
        welcome = MagicMock()
        win, _ = self._make_window_for_hotplug(
            mouse, welcome, "welcome_perspective"
        )
        ratbag = SimpleNamespace(devices=[dev1, dev2])

        Window._on_device_added(win, ratbag, dev2)
        welcome.add_device.assert_called_once_with(dev2)
        win._present_mouse_perspective = MagicMock()
        win._present_mouse_perspective.assert_not_called()

        win.stack_perspectives.get_visible_child_name.return_value = "mouse_perspective"
        win.back_button.reset_mock()
        Window._on_device_added(win, ratbag, dev2)
        win.back_button.set_visible.assert_called_once_with(True)

    def test_flatpak_process_scan_parses_launcher_identity_tokens(self):
        import cheddar.autopilot_watcher as watcher
        from types import SimpleNamespace

        stdout = (
            "4242\twine64-preloader\tZ:\\home\\rodrigo\\.local\\share\\Steam"
            "\\steamapps\\common\\Overwatch\\Overwatch.exe\t2357570\t\t\t\n"
            "5252\twine64-preloader\tC:\\Program Files (x86)\\Overwatch"
            "\\_retail_\\Overwatch.exe\t\t\t/home/rodrigo/Faugus/battlenet\t\n"
        )
        with patch.object(watcher, "is_flatpak", return_value=True), patch.object(
            watcher.subprocess,
            "run",
            return_value=SimpleNamespace(stdout=stdout),
        ):
            procs = watcher._scan_processes()

        self.assertIn("steam:2357570:overwatch.exe", procs[4242])
        self.assertIn(
            "wineprefix:/home/rodrigo/faugus/battlenet:overwatch.exe",
            procs[5252],
        )


if __name__ == "__main__":
    unittest.main()

