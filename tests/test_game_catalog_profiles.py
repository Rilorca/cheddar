# SPDX-License-Identifier: GPL-2.0-or-later

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import gi

gi.require_version("Gio", "2.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, Gtk  # noqa: E402

Adw.init()

# Register freshly built UI templates for the dialog/page tests.
for _gres in (
    os.path.abspath(
        os.path.join(
            os.path.dirname(__file__), "..", "builddir-gtk4", "data", "cheddar.gresource"
        )
    ),
    os.path.abspath(
        os.path.join(
            os.path.dirname(__file__), "..", "builddir", "data", "cheddar.gresource"
        )
    ),
):
    if os.path.exists(_gres):
        try:
            _r = Gio.resource_load(_gres)
            Gio.Resource._register(_r)
            break
        except Exception:
            pass

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from evdev import ecodes  # noqa: E402

from cheddar import autopilot_profiles as ap  # noqa: E402
from cheddar import game_catalog  # noqa: E402
from cheddar import ghub_import  # noqa: E402
from cheddar.autopilot_games import Game  # noqa: E402
from cheddar.ratbagd import (  # noqa: E402
    RatbagdButton,
    RatbagdLed,
    RatbagDeviceType,
    RatbagdResolution,
)


class TMacro:
    def __init__(self, keys=()):
        if hasattr(keys, "keys"):
            keys = keys.keys
        self.keys = [(int(t), int(k)) for t, k in keys]

    def append(self, t, k):
        self.keys.append((int(t), int(k)))


class TButton:
    ActionType = RatbagdButton.ActionType
    ActionSpecial = RatbagdButton.ActionSpecial
    Macro = RatbagdButton.Macro

    def __init__(
        self,
        index,
        action_type=RatbagdButton.ActionType.NONE,
        value=None,
        action_types=None,
    ):
        self.index = index
        self.action_types = list(
            action_types
            or [
                RatbagdButton.ActionType.NONE,
                RatbagdButton.ActionType.BUTTON,
                RatbagdButton.ActionType.SPECIAL,
                RatbagdButton.ActionType.MACRO,
            ]
        )
        self._action_type = action_type
        self._mapping = None
        self._special = None
        self._key = None
        self._macro = None
        self._set(action_type, value)

    def _set(self, action_type, value):
        self._action_type = action_type
        self._mapping = self._special = self._key = self._macro = None
        if action_type == RatbagdButton.ActionType.BUTTON:
            self._mapping = value
        elif action_type == RatbagdButton.ActionType.SPECIAL:
            self._special = value
        elif action_type == RatbagdButton.ActionType.KEY:
            self._key = value
        elif action_type == RatbagdButton.ActionType.MACRO:
            self._macro = value if isinstance(value, TMacro) else TMacro(value)

    @property
    def action_type(self):
        return self._action_type

    @property
    def mapping(self):
        return self._mapping if self._action_type == RatbagdButton.ActionType.BUTTON else None

    @mapping.setter
    def mapping(self, value):
        self._set(RatbagdButton.ActionType.BUTTON, value)

    @property
    def special(self):
        return self._special if self._action_type == RatbagdButton.ActionType.SPECIAL else None

    @special.setter
    def special(self, value):
        self._set(RatbagdButton.ActionType.SPECIAL, value)

    @property
    def key(self):
        return self._key if self._action_type == RatbagdButton.ActionType.KEY else None

    @key.setter
    def key(self, value):
        self._set(RatbagdButton.ActionType.KEY, value)

    @property
    def macro(self):
        return self._macro if self._action_type == RatbagdButton.ActionType.MACRO else None

    @macro.setter
    def macro(self, value):
        self._set(RatbagdButton.ActionType.MACRO, value)

    @property
    def disabled(self):
        return self._action_type == RatbagdButton.ActionType.NONE

    def disable(self):
        self._set(RatbagdButton.ActionType.NONE, None)


class TResolution:
    CAP_SEPARATE_XY_RESOLUTION = RatbagdResolution.CAP_SEPARATE_XY_RESOLUTION
    CAP_DISABLE = RatbagdResolution.CAP_DISABLE

    def __init__(self, index, dpi, active=False, default=False, disabled=False):
        self.index = index
        self._resolution = (dpi,)
        self._active = active
        self._default = default
        self._disabled = disabled
        self.capabilities = [self.CAP_DISABLE]
        self._profile = None

    @property
    def resolution(self):
        return self._resolution

    @resolution.setter
    def resolution(self, value):
        self._resolution = tuple(int(v) for v in value)

    @property
    def is_active(self):
        return self._active

    @property
    def is_default(self):
        return self._default

    @property
    def is_disabled(self):
        return self._disabled

    def set_active(self):
        if self._profile:
            for res in self._profile.resolutions:
                res._active = res is self
        self._active = True

    def set_default(self):
        if self._profile:
            for res in self._profile.resolutions:
                res._default = res is self
        self._default = True

    def set_disabled(self, disabled):
        self._disabled = bool(disabled)


class TLed:
    Mode = RatbagdLed.Mode

    def __init__(self, index, mode=RatbagdLed.Mode.ON, color=(1, 2, 3)):
        self.index = index
        self.mode = mode
        self.color = tuple(color)
        self.effect_duration = 0
        self.brightness = 100
        self.modes = [
            RatbagdLed.Mode.OFF,
            RatbagdLed.Mode.ON,
            RatbagdLed.Mode.CYCLE,
            RatbagdLed.Mode.BREATHING,
        ]


class TProfile:
    def __init__(self, index, *, is_active=False, buttons=None, resolutions=None, leds=None):
        self.index = index
        self.name = f"Profile {index}"
        self._active = is_active
        self._dirty = False
        self.report_rate = 1000
        self.report_rates = [125, 250, 500, 1000]
        self.angle_snapping = -1
        self.debounces = []
        self.resolutions = resolutions or []
        for r in self.resolutions:
            r._profile = self
        self.buttons = buttons or []
        self.leds = leds or []
        self._device = None

    @property
    def is_active(self):
        return self._active

    @property
    def dirty(self):
        return self._dirty

    @property
    def active_resolution(self):
        return next((r for r in self.resolutions if r.is_active), None)

    def set_active(self):
        if self._device:
            for p in self._device.profiles:
                p._active = p is self
        self._active = True
        return 0

    def refresh_from_dbus(self):
        pass

    def notify(self, *_args):
        pass


class TDevice:
    def __init__(self, profiles, name="Logitech Gaming Mouse G600", model="usb:046d:c24a"):
        self.id = "test-device"
        self.name = name
        self.model = model
        self.device_type = RatbagDeviceType.MOUSE
        self.profiles = profiles
        for p in profiles:
            p._device = self
        self.committed = False

    @property
    def active_profile(self):
        return next((p for p in self.profiles if p.is_active), None)

    def commit(self):
        self.committed = True


def make_device():
    profile0 = TProfile(
        0,
        is_active=True,
        resolutions=[
            TResolution(0, 400),
            TResolution(1, 1200, active=True, default=True),
            TResolution(2, 1600),
            TResolution(3, 3200),
        ],
        buttons=[TButton(0, RatbagdButton.ActionType.BUTTON, 1),
                 TButton(1, RatbagdButton.ActionType.BUTTON, 2),
                 TButton(2, RatbagdButton.ActionType.BUTTON, 3)],
        leds=[TLed(0)],
    )
    profile1 = TProfile(1, buttons=[TButton(0), TButton(1)])
    profile2 = TProfile(
        2,
        resolutions=[
            TResolution(0, 400),
            TResolution(1, 1200, active=True, default=True),
            TResolution(2, 1600),
            TResolution(3, 3200),
        ],
        buttons=[
            TButton(0, RatbagdButton.ActionType.BUTTON, 1),
            TButton(1, RatbagdButton.ActionType.BUTTON, 2),
            TButton(2, RatbagdButton.ActionType.BUTTON, 3),
        ],
        leds=[TLed(0)],
    )
    profile2.report_rate = 500
    return TDevice([profile0, profile1, profile2])


def sample_profile_data():
    return {
        "version": 1,
        "report_rate": 1000,
        "resolutions": [
            {"index": 0, "resolution": [400], "active": False, "default": False, "disabled": False},
            {"index": 1, "resolution": [1200], "active": True, "default": True, "disabled": False},
            {"index": 2, "resolution": [1600], "active": False, "default": False, "disabled": False},
            {"index": 3, "resolution": [3200], "active": False, "default": False, "disabled": False},
        ],
        "buttons": [
            {"index": 0, "type": int(RatbagdButton.ActionType.BUTTON), "value": 1},
            {"index": 1, "type": int(RatbagdButton.ActionType.BUTTON), "value": 2},
            {"index": 2, "type": int(RatbagdButton.ActionType.BUTTON), "value": 3},
        ],
        "leds": [
            {"index": 0, "mode": int(RatbagdLed.Mode.ON), "color": [10, 20, 30], "effect_duration": 0, "brightness": 100}
        ],
    }


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return json.dumps(self.payload).encode()


class TestGameCatalog(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = patch.dict(os.environ, {"XDG_DATA_HOME": self.tmp.name})
        self.env.start()
        self.addCleanup(self.env.stop)
        game_catalog.clear_cache_for_tests()
        self.addCleanup(game_catalog.clear_cache_for_tests)
        self.apps_doc = {
            "applications": [
                {
                    "applicationId": "ow-id",
                    "name": "Overwatch",
                    "detection": [{"steam": {"appId": "2357570"}}],
                    "commands": [
                        {"name": "Jump", "category": "Movement", "keystroke": ["SPACEBAR"]},
                        {"name": "Crouch", "category": "Movement", "keystroke": ["LCTRL"]},
                        {"name": "Ability 1", "category": "Weapon & Abilities", "keystroke": ["LSHIFT"]},
                        {"name": "Modifier", "category": "Communication", "keystroke": ["LSHIFT", "LCTRL", "C"]},
                        {"name": "Weird", "category": "Misc", "keystroke": ["UNKNOWNKEY"]},
                    ],
                }
            ]
        }
        self.update_doc = {
            "version": "test-1",
            "applicationPath": "assets/test/applications.json",
        }

    def _mock_urlopen(self):
        responses = [self.update_doc, self.apps_doc]

        def fake_fetch(url, timeout=0):
            return responses.pop(0)

        return patch.object(game_catalog, "_fetch_json", side_effect=fake_fetch)

    def test_fetch_cache_match_and_macro_mapping(self):
        with self._mock_urlopen() as mocked:
            self.assertTrue(game_catalog.refresh(force=True))
            self.assertEqual(mocked.call_count, 2)
            self.assertFalse(game_catalog.refresh(force=False))
            self.assertEqual(mocked.call_count, 2)
        cache = game_catalog.cache_dir()
        self.assertTrue(os.path.isfile(os.path.join(cache, "applications.json")))
        self.assertTrue(os.path.isfile(os.path.join(cache, "meta.json")))
        self.assertNotIn("applications.json", os.listdir(os.path.join(os.path.dirname(__file__), "..", "data")))

        steam_game = Game(
            "Overwatch®", "overwatch.exe", "Steam", identity="steam:2357570:overwatch.exe"
        )
        faugus_game = Game(
            "Overwatch",
            "overwatch.exe",
            "Faugus",
            identity="wineprefix:/home/rodrigo/faugus/battlenet:overwatch.exe",
        )
        for game in (steam_game, faugus_game):
            result = game_catalog.actions_for_game(game)
            self.assertIsNotNone(result)
            name, actions = result
            self.assertEqual(name, "Overwatch")
            names = [a.name for a in actions]
            self.assertIn("Jump", names)
            self.assertNotIn("Weird", names)
            jump = next(a for a in actions if a.name == "Jump")
            self.assertEqual(jump.macro_keys, ((1, ecodes.KEY_SPACE), (2, ecodes.KEY_SPACE)))

        combo = game_catalog.macro_keys_for_keystrokes(["LSHIFT", "LCTRL", "C"])
        self.assertEqual(
            combo,
            [
                (1, ecodes.KEY_LEFTSHIFT),
                (1, ecodes.KEY_LEFTCTRL),
                (1, ecodes.KEY_C),
                (2, ecodes.KEY_C),
                (2, ecodes.KEY_LEFTCTRL),
                (2, ecodes.KEY_LEFTSHIFT),
            ],
        )
        self.assertIsNone(game_catalog.macro_keys_for_keystrokes(["UNKNOWNKEY"]))

        # Partial cache survives a failed refresh.
        meta_path = os.path.join(cache, "meta.json")
        with open(meta_path, encoding="utf-8") as mf:
            meta = json.load(mf)
        meta["fetched_at"] = 0
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(meta, f)
        with patch.object(
            game_catalog, "_fetch_json", side_effect=OSError("offline")
        ):
            self.assertFalse(game_catalog.refresh(force=True))
        self.assertIsNotNone(game_catalog.actions_for_game(steam_game))

    def test_profile_action_groups_from_rules(self):
        with self._mock_urlopen():
            game_catalog.refresh(force=True)
        device = make_device()
        game = Game(
            "Overwatch®", "overwatch.exe", "Steam", identity="steam:2357570:overwatch.exe"
        )
        game = game._replace(rule_key="steam:2357570:overwatch.exe")
        config = {"enabled": True, "rules": {game.rule_key: "sw:Overwatch"}}
        with patch("cheddar.autopilot_config.load", return_value=config), patch(
            "cheddar.autopilot_profiles.active_user_profile", return_value="Overwatch"
        ), patch("cheddar.autopilot_games.installed_games", return_value=[game]):
            groups = game_catalog.actions_for_profile(device.profiles[2], device)
            self.assertEqual(len(groups), 1)
            self.assertEqual(groups[0][0], "Overwatch")
            self.assertIn("Jump", [a.name for a in groups[0][1]])
            # Explicit software profile name still resolves when state file differs.
            groups2 = game_catalog.actions_for_profile(
                device.profiles[2], device, sw_profile_name="Overwatch"
            )
            self.assertEqual(len(groups2), 1)

    def test_button_dialog_game_actions_and_button_label(self):
        from cheddar.buttondialog import ButtonDialog, ButtonRow
        from cheddar.buttonspage import ButtonsPage

        entry = self.apps_doc["applications"][0]
        actions = game_catalog._commands_for_entry(entry)
        groups = [("Overwatch", actions)]
        jump = next(a for a in actions if a.name == "Jump")
        self.assertEqual(
            game_catalog.action_name_for_mapping(
                groups,
                RatbagdButton.ActionType.MACRO,
                TMacro(jump.macro_keys),
            ),
            "Jump",
        )

        button = TButton(5, RatbagdButton.ActionType.BUTTON, 1)
        dialog = ButtonDialog(
            button,
            [button],
            RatbagDeviceType.MOUSE,
            game_action_groups=groups,
        )
        game_rows = []
        row = dialog.listbox.get_first_child()
        while row is not None:
            if isinstance(row, ButtonRow) and row._game_action is not None:
                game_rows.append(row)
            row = row.get_next_sibling()
        self.assertTrue(any(r._game_action.name == "Jump" for r in game_rows))
        jump_row = next(r for r in game_rows if r._game_action.name == "Jump")
        self.assertIn("Movement", jump_row._section)
        self.assertEqual(jump_row.description, "Jump")
        self.assertEqual(jump_row.detail, "Space")
        self.assertTrue(jump_row.detail_label.get_visible())
        self.assertEqual(
            game_catalog.describe_keystrokes(("LSHIFT", "LCTRL", "C")),
            "Shift + Ctrl + C",
        )
        dialog._on_row_activated(dialog.listbox, jump_row)
        self.assertEqual(dialog.action_type, RatbagdButton.ActionType.MACRO)
        self.assertEqual(
            [tuple(k) for k in dialog.mapping.keys],
            list(jump.macro_keys),
        )
        dialog._update_selection_checks()
        self.assertTrue(jump_row.check_icon.get_visible())

        # The game actions section is collapsible and hides its rows/headers.
        group_row = dialog._game_group_row
        self.assertIsNotNone(group_row)
        self.assertTrue(all(r.get_visible() for r in dialog._game_action_rows))
        self.assertEqual(group_row.chevron_icon.get_icon_name(), "pan-down-symbolic")
        dialog._on_row_activated(dialog.listbox, group_row)
        self.assertTrue(dialog._game_actions_collapsed)
        self.assertTrue(all(not r.get_visible() for r in dialog._game_action_rows))
        self.assertEqual(group_row.chevron_icon.get_icon_name(), "pan-end-symbolic")
        # Non-game rows remain available when collapsed.
        non_game = []
        child = dialog.listbox.get_first_child()
        while child is not None:
            if isinstance(child, ButtonRow) and child._game_action is None and not getattr(
                child, "_game_group_toggle", False
            ):
                non_game.append(child)
            child = child.get_next_sibling()
        self.assertTrue(non_game and all(r.get_visible() for r in non_game))
        dialog._on_row_activated(dialog.listbox, group_row)
        self.assertFalse(dialog._game_actions_collapsed)
        self.assertTrue(all(r.get_visible() for r in dialog._game_action_rows))
        # Searching expands game actions temporarily and hides the group toggle.
        dialog._set_game_actions_collapsed(True)
        dialog.search_entry.set_text("Jump")
        dialog._on_search_changed()
        self.assertTrue(all(r.get_visible() for r in dialog._game_action_rows))
        self.assertFalse(group_row.get_visible())
        dialog.search_entry.set_text("")
        dialog._on_search_changed()
        self.assertTrue(group_row.get_visible())
        self.assertTrue(all(not r.get_visible() for r in dialog._game_action_rows))

        # Controls page button label uses the action name for a matching macro.
        option = MagicMock()
        dummy_page = SimpleNamespace(_game_action_groups=groups)
        ratbagd_button = SimpleNamespace(
            action_type=RatbagdButton.ActionType.MACRO,
            macro=TMacro(jump.macro_keys),
            mapping=None,
            special=None,
            key=None,
        )
        with patch("cheddar.buttonspage._", side_effect=lambda s: s):
            ButtonsPage._on_button_mapping_changed(
                dummy_page, ratbagd_button, None, option
            )
        option.set_label.assert_called_once_with("Jump")


class TestProfileLocksExportAndPrimaryGuard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for target, value in (
            ("cheddar.autopilot_profiles._STORE_DIR", self.tmp.name),
            (
                "cheddar.autopilot_profiles._STORE_FILE",
                os.path.join(self.tmp.name, "autopilot_profiles.json"),
            ),
            (
                "cheddar.autopilot_profiles._STATE_FILE",
                os.path.join(self.tmp.name, "autopilot_state.json"),
            ),
            (
                "cheddar.autopilot_profiles.schedule_settled_recommit",
                MagicMock(),
            ),
        ):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_apply_profile_respects_locks(self):
        profile = TProfile(
            0,
            resolutions=[TResolution(1, 1200, active=True, default=True)],
            buttons=[
                TButton(0, RatbagdButton.ActionType.BUTTON, 1),
                TButton(1, RatbagdButton.ActionType.BUTTON, 2),
                TButton(2, RatbagdButton.ActionType.BUTTON, 3),
            ],
            leds=[TLed(0, RatbagdLed.Mode.ON, (1, 2, 3))],
        )
        profile.report_rate = 1000
        data = sample_profile_data()
        data["report_rate"] = 500
        data["resolutions"][1]["resolution"] = [800]
        data["buttons"][2]["value"] = 5
        data["leds"][0] = {
            "index": 0,
            "mode": int(RatbagdLed.Mode.CYCLE),
            "color": [200, 100, 50],
            "effect_duration": 4000,
            "brightness": 70,
        }
        data["locked"] = {"buttons": True, "dpi": True, "leds": True, "rate": True}
        ap.apply_profile(data, profile)
        self.assertEqual(profile.report_rate, 1000)
        self.assertEqual(profile.resolutions[0].resolution, (1200,))
        self.assertEqual(profile.buttons[2].mapping, 3)
        self.assertEqual(profile.leds[0].mode, RatbagdLed.Mode.ON)
        self.assertEqual(profile.leds[0].color, (1, 2, 3))

        data["locked"] = {"buttons": True}
        ap.apply_profile(data, profile)
        self.assertEqual(profile.report_rate, 500)
        self.assertEqual(profile.resolutions[0].resolution, (800,))
        self.assertEqual(profile.buttons[2].mapping, 3)  # locked
        self.assertEqual(profile.leds[0].color, (200, 100, 50))

    def test_lock_store_and_capture_preserve_locks(self):
        base = sample_profile_data()
        ap.save_store({"Game": base})
        self.assertTrue(ap.set_profile_lock("Game", "dpi", True))
        self.assertEqual(ap.get_profile_locks("Game"), {"dpi": True})
        profile = make_device().profiles[2]
        captured = ap.capture_profile_for_store(profile, ap.load_store()["Game"])
        self.assertEqual(captured["locked"], {"dpi": True})
        with self.assertRaises(ValueError):
            ap.set_profile_lock("Game", "unknown", True)

    def test_export_import_parse_and_duplicate(self):
        data = sample_profile_data()
        data["locked"] = {"dpi": True, "leds": True}
        text = ap.serialize_profile_export("Overwatch", data)
        name, parsed = ap.parse_profile_export(text)
        self.assertEqual(name, "Overwatch")
        self.assertEqual(parsed["locked"], {"dpi": True, "leds": True})
        name2, raw = ap.parse_profile_export(json.dumps(sample_profile_data()))
        self.assertEqual(name2, "Imported Profile")
        self.assertEqual(raw["version"], 1)
        with self.assertRaises(ValueError):
            ap.parse_profile_export("{not json")
        bad = sample_profile_data()
        bad["locked"] = {"bogus": True}
        with self.assertRaises(ValueError):
            ap.validate_profile_data(bad)

        ap.save_store({"Overwatch": data})
        self.assertEqual(ap.duplicate_profile("Overwatch"), "Overwatch copy")
        self.assertEqual(ap.duplicate_profile("Overwatch"), "Overwatch copy (2)")
        self.assertEqual(
            ap.load_store()["Overwatch copy"]["locked"], {"dpi": True, "leds": True}
        )
        new_name = ap.add_imported_profile("Overwatch", sample_profile_data())
        self.assertEqual(new_name, "Overwatch (2)")
        new_name2 = ap.add_imported_profile("Overwatch", sample_profile_data())
        self.assertEqual(new_name2, "Overwatch (3)")

    def test_primary_click_guard(self):
        dev = make_device()
        profile = dev.profiles[0]
        ok = sample_profile_data()
        self.assertTrue(ap.primary_click_preserved(ok, profile))
        bad = sample_profile_data()
        bad["buttons"][0] = {"index": 0, "type": int(RatbagdButton.ActionType.NONE)}
        bad["buttons"][1] = {"index": 1, "type": int(RatbagdButton.ActionType.NONE)}
        self.assertFalse(ap.primary_click_preserved(bad, profile))
        with self.assertRaises(ValueError):
            ap.apply_profile(bad, profile)
        with self.assertRaises(ValueError):
            ap.add_imported_profile("Bad", bad, device=dev)
        # Keeping one primary click is enough (e.g. left/right handed remaps).
        one = sample_profile_data()
        one["buttons"][0] = {"index": 0, "type": int(RatbagdButton.ActionType.MACRO), "value": [[1, 57], [2, 57]]}
        self.assertTrue(ap.primary_click_preserved(one, profile))


class TestGHubImport(unittest.TestCase):
    def _base_data(self):
        profile = TProfile(
            2,
            resolutions=[
                TResolution(0, 400),
                TResolution(1, 1200, active=True, default=True),
                TResolution(2, 1600),
                TResolution(3, 3200),
            ],
            buttons=[
                TButton(i, RatbagdButton.ActionType.BUTTON if i in (0, 1) else RatbagdButton.ActionType.NONE,
                        {0: 1, 1: 2}.get(i))
                for i in range(41)
            ],
            leds=[TLed(0, RatbagdLed.Mode.ON, (1, 2, 3))],
        )
        profile.report_rate = 1000
        return ap.capture_profile(profile), profile

    def _doc(self):
        return {
            "applications": {
                "applications": [
                    {"applicationId": "desktop-id", "name": "APPLICATION_NAME_DESKTOP"},
                    {"applicationId": "ow-id", "name": "Overwatch"},
                ]
            },
            "cards": {
                "cards": [
                    {
                        "id": "ms",
                        "mouseSettings": {
                            "dpiTable": {
                                "levels": [400, 800, 1600, 3200],
                                "activeDpi": 800,
                                "defaultDpi": 1600,
                                "shiftDpi": 400,
                            },
                            "reportRate": {"value": 500},
                        },
                    },
                    {
                        "id": "fw",
                        "firmwareLightingSettings": {
                            "effects": [
                                {
                                    "id": "FIXED",
                                    "zoneType": "ZONE_PRIMARY",
                                    "fixedParams": {
                                        "color": {"red": 10, "green": 20, "blue": 30},
                                        "intensity": 0.5,
                                    },
                                }
                            ]
                        },
                    },
                    {
                        "id": "copy",
                        "name": "Copy",
                        "macro": {
                            "type": "KEYSTROKE",
                            "actionName": "CTRL + C",
                            "keystroke": {"code": 6, "modifiers": [224]},
                        },
                    },
                    {
                        "id": "integ",
                        "name": "OBS",
                        "macro": {"type": "ACTION", "actionName": "Toggle Stream"},
                    },
                ]
            },
            "profiles": {
                "profiles": [
                    {
                        "id": "desktop-id",
                        "applicationId": "desktop-id",
                        "name": "PROFILE_NAME_DEFAULT",
                        "assignments": [
                            {"cardId": "ms", "slotId": "g600_mouse_settings"},
                            {"cardId": "fw", "slotId": "g600_lighting_setting_firmware"},
                            {"cardId": "copy", "slotId": "g600_g8_m1"},
                            {"cardId": "0f82f693-5b78-4cf5-867e-040100000000", "slotId": "g600_g9_m1"},
                            {"cardId": "copy", "slotId": "g600_g8_m1_shifted"},
                            {"cardId": "integ", "slotId": "g600_g10_m1"},
                        ],
                    },
                    {
                        "id": "profile-ow",
                        "applicationId": "ow-id",
                        "name": "PROFILE_NAME_DEFAULT",
                        "assignments": [
                            {"cardId": "copy", "slotId": "g600_g7_m1"},
                        ],
                    },
                    {
                        "id": "profile-bad",
                        "applicationId": "bad-app",
                        "name": "BadProfile",
                        "assignments": [
                            {"cardId": "copy", "slotId": "g600_g1_m1"},
                            {"cardId": "copy", "slotId": "g600_g2_m1"},
                        ],
                    },
                ]
            },
        }

    def test_parse_document_maps_profiles_macros_and_warnings(self):
        base, profile = self._base_data()
        imported, warnings = ghub_import.parse_ghub_document(
            self._doc(), base, profile
        )
        by_name = {p.name: p for p in imported}
        self.assertIn("Desktop", by_name)
        self.assertIn("Overwatch", by_name)
        self.assertNotIn("BadProfile", by_name)
        self.assertTrue(any("primary click" in w for w in warnings))

        desktop = by_name["Desktop"].data
        self.assertEqual(desktop["report_rate"], 500)
        self.assertEqual(
            [r["resolution"] for r in desktop["resolutions"]],
            [[400], [800], [1600], [3200]],
        )
        self.assertEqual(
            [r["index"] for r in desktop["resolutions"] if r["active"]], [1]
        )
        self.assertEqual(
            [r["index"] for r in desktop["resolutions"] if r["default"]], [2]
        )
        self.assertEqual(desktop["leds"][0]["mode"], int(RatbagdLed.Mode.ON))
        self.assertEqual(desktop["leds"][0]["color"], [10, 20, 30])
        self.assertEqual(desktop["leds"][0]["brightness"], 50)
        self.assertEqual(desktop["leds"][0]["effect_duration"], 0)

        buttons = {b["index"]: b for b in desktop["buttons"]}
        expected_macro = [
            [int(RatbagdButton.Macro.KEY_PRESS), ecodes.KEY_LEFTCTRL],
            [int(RatbagdButton.Macro.KEY_PRESS), ecodes.KEY_C],
            [int(RatbagdButton.Macro.KEY_RELEASE), ecodes.KEY_C],
            [int(RatbagdButton.Macro.KEY_RELEASE), ecodes.KEY_LEFTCTRL],
        ]
        self.assertEqual(buttons[7]["type"], int(RatbagdButton.ActionType.MACRO))
        self.assertEqual(buttons[7]["value"], expected_macro)
        self.assertEqual(
            buttons[8]["type"], int(RatbagdButton.ActionType.SPECIAL)
        )
        self.assertEqual(
            buttons[8]["value"], int(RatbagdButton.ActionSpecial.RESOLUTION_UP)
        )
        # G600 G-Shift mirror of button 7 is index 21 + 7 = 28.
        self.assertEqual(buttons[28]["value"], expected_macro)
        # Integration action is skipped, leaving button 9 at its base mapping.
        self.assertEqual(buttons[9]["type"], int(RatbagdButton.ActionType.NONE))
        self.assertTrue(any("integration action" in w for w in warnings))
        self.assertTrue(any("DPI shift" in w for w in warnings))

        ow = by_name["Overwatch"].data
        ow_buttons = {b["index"]: b for b in ow["buttons"]}
        self.assertEqual(ow_buttons[6]["value"], expected_macro)
        self.assertEqual(by_name["Overwatch"].application_name, "Overwatch")

    def test_read_settings_database(self):
        doc = self._doc()
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "settings.db")
            conn = sqlite3.connect(path)
            conn.execute("CREATE TABLE data (_id INTEGER PRIMARY KEY, file BLOB)")
            conn.execute(
                "INSERT INTO data (_id, file) VALUES (?, ?)",
                (1, json.dumps(doc).encode("utf-8")),
            )
            conn.commit()
            conn.close()
            loaded = ghub_import.read_document(path)
            self.assertEqual(loaded["applications"]["applications"][1]["name"], "Overwatch")
            base, profile = self._base_data()
            profiles, warnings = ghub_import.read_ghub_profiles(path, base, profile)
            self.assertEqual({p.name for p in profiles}, {"Desktop", "Overwatch"})


class TestOnboardBackupAndPrimaryGuard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for target, value in (
            ("cheddar.autopilot_profiles._STORE_DIR", self.tmp.name),
            (
                "cheddar.autopilot_profiles._STORE_FILE",
                os.path.join(self.tmp.name, "autopilot_profiles.json"),
            ),
            (
                "cheddar.autopilot_profiles._STATE_FILE",
                os.path.join(self.tmp.name, "autopilot_state.json"),
            ),
            (
                "cheddar.autopilot_profiles.schedule_settled_recommit",
                MagicMock(),
            ),
        ):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_activate_target_backs_up_once_and_restore_works(self):
        dev = make_device()
        original = ap.capture_profile(dev.profiles[2])
        data1 = sample_profile_data()
        data1["report_rate"] = 250
        data1["buttons"][2] = {
            "index": 2,
            "type": int(RatbagdButton.ActionType.MACRO),
            "value": [[int(RatbagdButton.Macro.KEY_PRESS), ecodes.KEY_SPACE],
                      [int(RatbagdButton.Macro.KEY_RELEASE), ecodes.KEY_SPACE]],
        }
        data2 = sample_profile_data()
        data2["report_rate"] = 125
        ap.save_store({"One": data1, "Two": data2})

        ap.activate_target(dev, "sw:One", {})
        backup_path = ap.onboard_backup_path(dev, 2)
        self.assertTrue(os.path.isfile(backup_path))
        with open(backup_path, encoding="utf-8") as f:
            backup = json.load(f)
        self.assertEqual(backup, original)
        self.assertEqual(dev.profiles[2].report_rate, 250)
        self.assertEqual(ap.active_user_profile(), "One")
        self.assertTrue(dev.committed)

        # A second switch must not overwrite the original scratch-slot backup.
        ap.activate_target(dev, "sw:Two", {})
        with open(backup_path, encoding="utf-8") as f:
            self.assertEqual(json.load(f), original)
        self.assertEqual(dev.profiles[2].report_rate, 125)

        self.assertTrue(ap.restore_onboard_backup(dev, 2))
        restored = ap.capture_profile(dev.profiles[2])
        self.assertEqual(restored, original)
        self.assertIsNone(ap.active_user_profile())

    def test_autopilot_backup_name_matches_g600_convention(self):
        dev = make_device()
        self.assertTrue(
            ap.onboard_backup_path(dev, 2).endswith("g600-onboard-profile-2.json")
        )


class TestAppearance(unittest.TestCase):
    def test_glass_class_and_blur_css(self):
        from cheddar import appearance

        self.assertEqual(
            appearance.supports_backdrop_blur(),
            (Gtk.get_major_version(), Gtk.get_minor_version()) >= (4, 24),
        )
        css = appearance._css_text()
        self.assertIn("window.cheddar-glass", css)
        self.assertIn("alpha(@window_bg_color, 0.35)", css)
        self.assertIn("alpha(@window_bg_color, 0.55)", css)
        self.assertIn("alpha(@view_bg_color, 0.75)", css)
        self.assertIn("text-shadow", css)
        self.assertEqual("backdrop-filter" in css, appearance.supports_backdrop_blur())
        window = Gtk.Window()
        try:
            appearance.apply_window_glass(window, True)
            self.assertIn(appearance.GLASS_CLASS, window.get_css_classes())
            appearance.apply_window_glass(window, False)
            self.assertNotIn(appearance.GLASS_CLASS, window.get_css_classes())
        finally:
            window.destroy()

    def test_glass_css_adjusts_transparency_and_blur(self):
        from cheddar import appearance

        css = appearance._css_text(transparency=85, blur=0)
        self.assertIn("alpha(@window_bg_color, 0.15)", css)
        self.assertIn("alpha(@window_bg_color, 0.45)", css)
        self.assertIn("alpha(@view_bg_color, 0.72)", css)
        self.assertNotIn("backdrop-filter", css)

        css = appearance._css_text(transparency=0, blur=64)
        self.assertIn("alpha(@window_bg_color, 1.00)", css)
        self.assertIn("alpha(@view_bg_color, 1.00)", css)
        if appearance.supports_backdrop_blur():
            self.assertIn("backdrop-filter: blur(64px)", css)

        self.assertEqual(appearance.normalize_transparency(-10), 0)
        self.assertEqual(appearance.normalize_transparency(200), 85)
        self.assertEqual(appearance.normalize_transparency("bad"), 65)
        self.assertEqual(appearance.normalize_blur(-5), 0)
        self.assertEqual(appearance.normalize_blur(200), 64)
        self.assertEqual(appearance.normalize_blur("bad"), 24)

    def test_glass_config_defaults(self):
        from cheddar import autopilot_config

        self.assertFalse(autopilot_config._DEFAULTS.get("glass_effect", True))
        self.assertEqual(autopilot_config._DEFAULTS.get("glass_transparency"), 65)
        self.assertEqual(autopilot_config._DEFAULTS.get("glass_blur"), 24)


class TestFlatpakPackaging(unittest.TestCase):
    def test_manifest_allows_catalog_network_fetch(self):
        path = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", "io.github.rilorca.Cheddar.json")
        )
        with open(path, encoding="utf-8") as f:
            manifest = json.load(f)
        self.assertIn("--share=network", manifest["finish-args"])


if __name__ == "__main__":
    unittest.main()
