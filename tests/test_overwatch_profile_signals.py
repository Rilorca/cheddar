# SPDX-License-Identifier: GPL-2.0-or-later
"""Hermetic AutoPilot tests for opening Overwatch and pressing its buttons.

The simulated G600 only exposes newly written mappings after commit(), just
like the mouse hardware. That lets these tests verify that opening Overwatch
really applies and flushes its profile, and that pressing each button produces
the expected signal (mouse click, key press/release, macro, DPI change or
nothing for a disabled button).
"""

import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from evdev import ecodes

from cheddar import autopilot_profiles as ap
from cheddar.autopilot_watcher import AutoPilotWatcher, _add_name
from cheddar.ratbagd import RatbagdButton, RatbagdLed, RatbagdResolution

OVERWATCH_EXE = "overwatch.exe"
OVERWATCH_TARGET = ap.SW_PREFIX + "Overwatch"
SCRATCH_SLOT = 2


class FakeResolution:
    CAP_SEPARATE_XY_RESOLUTION = RatbagdResolution.CAP_SEPARATE_XY_RESOLUTION
    CAP_DISABLE = RatbagdResolution.CAP_DISABLE

    def __init__(
        self,
        index,
        resolution=(800,),
        *,
        is_active=False,
        is_default=False,
        is_disabled=False,
        capabilities=None,
    ):
        self.index = index
        self._resolution = tuple(resolution)
        self._active = is_active
        self._default = is_default
        self._disabled = is_disabled
        self.capabilities = list(capabilities or [])
        self.resolutions = [400, 800, 1600, 3200]
        self._profile = None

    @property
    def resolution(self):
        return self._resolution

    @resolution.setter
    def resolution(self, value):
        value = tuple(value)
        if len(value) != len(self._resolution) or len(value) > 2:
            raise ValueError("invalid resolution precision")
        if value != self._resolution:
            self._resolution = value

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
        if self._profile is not None:
            for res in self._profile.resolutions:
                if res is not self:
                    res._active = False
        self._active = True
        return 0

    def set_default(self):
        if self._profile is not None:
            for res in self._profile.resolutions:
                if res is not self:
                    res._default = False
        self._default = True
        return 0

    def set_disabled(self, disabled):
        self._disabled = bool(disabled)
        return 0


class FakeButton:
    ActionType = RatbagdButton.ActionType
    ActionSpecial = RatbagdButton.ActionSpecial
    Macro = RatbagdButton.Macro

    def __init__(self, index, action_type=ActionType.BUTTON, value=None):
        self._index = index
        self._action_types = list(self.ActionType)
        self._action_type = self.ActionType.NONE
        self._mapping = None
        self._special = None
        self._key = None
        self._macro = None
        self._set(action_type, value)

    def _set(self, action_type, value):
        self._action_type = action_type
        self._mapping = self._special = self._key = self._macro = None
        if action_type == self.ActionType.BUTTON:
            self._mapping = value
        elif action_type == self.ActionType.SPECIAL:
            self._special = value
        elif action_type == self.ActionType.KEY:
            self._key = value
        elif action_type == self.ActionType.MACRO:
            self._macro = value

    @property
    def index(self):
        return self._index

    @property
    def action_type(self):
        return self._action_type

    @property
    def action_types(self):
        return self._action_types

    @property
    def mapping(self):
        return self._mapping if self._action_type == self.ActionType.BUTTON else None

    @mapping.setter
    def mapping(self, value):
        self._set(self.ActionType.BUTTON, value)

    @property
    def special(self):
        return self._special if self._action_type == self.ActionType.SPECIAL else None

    @special.setter
    def special(self, value):
        self._set(self.ActionType.SPECIAL, value)

    @property
    def key(self):
        return self._key if self._action_type == self.ActionType.KEY else None

    @key.setter
    def key(self, value):
        self._set(self.ActionType.KEY, value)

    @property
    def macro(self):
        return self._macro if self._action_type == self.ActionType.MACRO else None

    @macro.setter
    def macro(self, value):
        self._set(self.ActionType.MACRO, value)

    @property
    def disabled(self):
        return self._action_type == self.ActionType.NONE

    def disable(self):
        self._set(self.ActionType.NONE, None)


class FakeLed:
    Mode = RatbagdLed.Mode
    ColorDepth = RatbagdLed.ColorDepth

    def __init__(
        self,
        index,
        mode=RatbagdLed.Mode.OFF,
        color=(0, 0, 0),
        brightness=0,
        duration=0,
    ):
        self.index = index
        self.mode = mode
        self.color = tuple(color)
        self.brightness = brightness
        self.effect_duration = duration
        self.modes = [
            RatbagdLed.Mode.OFF,
            RatbagdLed.Mode.ON,
            RatbagdLed.Mode.CYCLE,
            RatbagdLed.Mode.BREATHING,
        ]
        self.colordepth = RatbagdLed.ColorDepth.RGB_888


class FakeProfile:
    def __init__(
        self,
        index,
        *,
        is_active=False,
        report_rate=1000,
        resolutions=None,
        buttons=None,
        leds=None,
    ):
        self._index = index
        self.name = f"Profile {index}"
        self._active = is_active
        self._dirty = False
        self._report_rate = report_rate
        self.report_rates = [125, 250, 500, 1000]
        self.resolutions = list(resolutions or [])
        for res in self.resolutions:
            res._profile = self
        self.buttons = list(buttons or [])
        self.leds = list(leds or [])
        self._device = None

    @property
    def index(self):
        return self._index

    @property
    def is_active(self):
        return self._active

    @property
    def dirty(self):
        return self._dirty

    @property
    def report_rate(self):
        return self._report_rate

    @report_rate.setter
    def report_rate(self, rate):
        self._report_rate = rate

    @property
    def active_resolution(self):
        for res in self.resolutions:
            if res.is_active:
                return res
        return None

    def set_active(self):
        if self._device is not None:
            for profile in self._device.profiles:
                if profile is not self:
                    profile._active = False
        self._active = True
        return 0

    def notify(self, _property_name):
        pass


class SignalReceiver:
    """Records the OS-level signals emitted by the simulated mouse."""

    def __init__(self):
        self.events = []

    def emit(self, event):
        self.events.append(event)

    def clear(self):
        self.events.clear()


class SimulatedMouseFirmware:
    MOUSE_BUTTON_NAMES = {
        1: "left",
        2: "right",
        3: "middle",
        4: "back",
        5: "forward",
    }

    def __init__(self, receiver):
        self.receiver = receiver
        self.profile_index = None
        self.report_rate = None
        self.led_state = None
        self.active_dpi = None
        self._buttons = {}
        self._resolutions = []

    def flash(self, profile):
        self.profile_index = profile.index
        self.report_rate = profile.report_rate
        self.led_state = None
        if profile.leds:
            led = profile.leds[0]
            self.led_state = (
                int(led.mode),
                tuple(led.color),
                int(led.effect_duration),
                int(led.brightness),
            )
        self._resolutions = sorted(
            (res.index, int(res.resolution[0]))
            for res in profile.resolutions
        )
        active = profile.active_resolution
        self.active_dpi = int(active.resolution[0]) if active is not None else None
        self._buttons = {}
        for button in profile.buttons:
            self._buttons[button.index] = self._snapshot_button(button)

    @staticmethod
    def _snapshot_button(button):
        action = button.action_type
        if action == RatbagdButton.ActionType.BUTTON:
            return ("mouse_button", int(button.mapping))
        if action == RatbagdButton.ActionType.KEY:
            return ("key", int(button.key))
        if action == RatbagdButton.ActionType.SPECIAL:
            return ("special", int(button.special))
        if action == RatbagdButton.ActionType.MACRO:
            keys = [tuple(k) for k in button.macro.keys] if button.macro else []
            return ("macro", keys)
        return ("none", None)

    def _emit(self, *events):
        for event in events:
            self.receiver.emit(event)

    def press(self, button_index):
        kind, value = self._buttons.get(button_index, ("none", None))
        if kind == "mouse_button":
            name = self.MOUSE_BUTTON_NAMES.get(value, f"button{value}")
            self._emit(
                ("mouse_button_press", name),
                ("mouse_button_release", name),
            )
        elif kind == "key":
            self._emit(
                ("key_press", value),
                ("key_release", value),
            )
        elif kind == "macro":
            for event_type, keycode in value:
                if keycode == 0:
                    # KEY_RESERVED placeholder used to make lone modifiers valid.
                    continue
                if event_type == RatbagdButton.Macro.KEY_PRESS:
                    self._emit(("key_press", keycode))
                elif event_type == RatbagdButton.Macro.KEY_RELEASE:
                    self._emit(("key_release", keycode))
                elif event_type == RatbagdButton.Macro.WAIT:
                    self._emit(("wait", keycode))
        elif kind == "special":
            self._emit(*self._special_events(value))

    def _special_events(self, special):
        cycle_specials = {
            RatbagdButton.ActionSpecial.RESOLUTION_CYCLE_UP,
            RatbagdButton.ActionSpecial.RESOLUTION_CYCLE_DOWN,
            RatbagdButton.ActionSpecial.RESOLUTION_UP,
            RatbagdButton.ActionSpecial.RESOLUTION_DOWN,
        }
        if special in cycle_specials and self._resolutions:
            indices = [index for index, _dpi in self._resolutions]
            current_index = next(
                (i for i, (_idx, dpi) in enumerate(self._resolutions) if dpi == self.active_dpi),
                0,
            )
            if special in (
                RatbagdButton.ActionSpecial.RESOLUTION_CYCLE_UP,
                RatbagdButton.ActionSpecial.RESOLUTION_UP,
            ):
                current_index = (current_index + 1) % len(self._resolutions)
            else:
                current_index = (current_index - 1) % len(self._resolutions)
            self.active_dpi = self._resolutions[current_index][1]
            return [("dpi_change", self.active_dpi)]
        return [("special", special)]


class FakeDevice:
    def __init__(self, profiles):
        self.name = "Logitech Gaming Mouse G600"
        self.profiles = list(profiles)
        for profile in self.profiles:
            profile._device = self
        self.receiver = SignalReceiver()
        self.firmware = SimulatedMouseFirmware(self.receiver)
        self.commit_count = 0
        self.firmware.flash(self.active_profile)

    @property
    def active_profile(self):
        for profile in self.profiles:
            if profile.is_active:
                return profile
        return None

    def commit(self):
        self.commit_count += 1
        self.firmware.flash(self.active_profile)

    def press(self, button_index):
        self.receiver.clear()
        self.firmware.press(button_index)
        return list(self.receiver.events)


def _default_buttons():
    return [
        FakeButton(0, RatbagdButton.ActionType.BUTTON, 1),
        FakeButton(1, RatbagdButton.ActionType.BUTTON, 2),
        FakeButton(2, RatbagdButton.ActionType.BUTTON, 3),
        FakeButton(3, RatbagdButton.ActionType.KEY, ecodes.KEY_F),
        FakeButton(4, RatbagdButton.ActionType.KEY, ecodes.KEY_R),
        FakeButton(5, RatbagdButton.ActionType.KEY, ecodes.KEY_SPACE),
        FakeButton(6, RatbagdButton.ActionType.KEY, ecodes.KEY_B),
        FakeButton(7, RatbagdButton.ActionType.KEY, ecodes.KEY_C),
        FakeButton(8, RatbagdButton.ActionType.KEY, ecodes.KEY_V),
    ]


def _default_resolutions(active_index=1):
    return [
        FakeResolution(
            0,
            (400,),
            is_active=active_index == 0,
            is_default=False,
        ),
        FakeResolution(
            1,
            (800,),
            is_active=active_index == 1,
            is_default=True,
        ),
        FakeResolution(
            2,
            (1600,),
            is_active=active_index == 2,
            is_default=False,
        ),
        FakeResolution(
            3,
            (3200,),
            is_active=active_index == 3,
            is_default=False,
        ),
    ]


def _overwatch_profile_data():
    return {
        "version": 1,
        "report_rate": 500,
        "resolutions": [
            {"index": 0, "resolution": [400], "active": False, "default": False, "disabled": False},
            {"index": 1, "resolution": [800], "active": True, "default": True, "disabled": False},
            {"index": 2, "resolution": [1600], "active": False, "default": False, "disabled": False},
            {"index": 3, "resolution": [3200], "active": False, "default": False, "disabled": False},
        ],
        "buttons": [
            {"index": 0, "type": int(RatbagdButton.ActionType.BUTTON), "value": 1},
            {"index": 1, "type": int(RatbagdButton.ActionType.BUTTON), "value": 2},
            {"index": 2, "type": int(RatbagdButton.ActionType.BUTTON), "value": 5},
            {"index": 3, "type": int(RatbagdButton.ActionType.KEY), "value": ecodes.KEY_E},
            {
                "index": 4,
                "type": int(RatbagdButton.ActionType.MACRO),
                "value": [
                    [RatbagdButton.Macro.KEY_PRESS, ecodes.KEY_LEFTCTRL],
                    [RatbagdButton.Macro.KEY_PRESS, ecodes.KEY_1],
                    [RatbagdButton.Macro.KEY_RELEASE, ecodes.KEY_1],
                    [RatbagdButton.Macro.KEY_RELEASE, ecodes.KEY_LEFTCTRL],
                ],
            },
            {
                "index": 5,
                "type": int(RatbagdButton.ActionType.MACRO),
                "value": [
                    [RatbagdButton.Macro.KEY_PRESS, ecodes.KEY_LEFTSHIFT],
                    [RatbagdButton.Macro.KEY_RELEASE, ecodes.KEY_LEFTSHIFT],
                ],
            },
            {
                "index": 6,
                "type": int(RatbagdButton.ActionType.SPECIAL),
                "value": int(RatbagdButton.ActionSpecial.RESOLUTION_CYCLE_UP),
            },
            {"index": 7, "type": int(RatbagdButton.ActionType.NONE)},
            {
                "index": 8,
                "type": int(RatbagdButton.ActionType.SPECIAL),
                "value": int(RatbagdButton.ActionSpecial.RESOLUTION_CYCLE_DOWN),
            },
        ],
        "leds": [
            {
                "index": 0,
                "mode": int(RatbagdLed.Mode.BREATHING),
                "color": [255, 80, 0],
                "effect_duration": 2000,
                "brightness": 180,
            }
        ],
    }


def _g600_device():
    """Three-slot G600 double: default profile, spare slot and scratch slot."""
    default_profile = FakeProfile(
        0,
        is_active=True,
        report_rate=1000,
        resolutions=_default_resolutions(active_index=1),
        buttons=_default_buttons(),
        leds=[FakeLed(0, mode=RatbagdLed.Mode.OFF)],
    )
    spare_profile = FakeProfile(
        1,
        report_rate=1000,
        resolutions=_default_resolutions(active_index=0),
        buttons=_default_buttons(),
        leds=[FakeLed(0, mode=RatbagdLed.Mode.OFF)],
    )
    scratch_profile = FakeProfile(
        SCRATCH_SLOT,
        report_rate=1000,
        resolutions=_default_resolutions(active_index=3),
        buttons=_default_buttons(),
        leds=[FakeLed(0, mode=RatbagdLed.Mode.OFF)],
    )
    return FakeDevice([default_profile, spare_profile, scratch_profile])


class TestOverwatchAutoPilotSignals(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        for target, value in (
            ("cheddar.autopilot_profiles._STORE_DIR", self._tmpdir.name),
            (
                "cheddar.autopilot_profiles._STORE_FILE",
                os.path.join(self._tmpdir.name, "autopilot_profiles.json"),
            ),
            (
                "cheddar.autopilot_profiles._STATE_FILE",
                os.path.join(self._tmpdir.name, "autopilot_state.json"),
            ),
        ):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.schedule_recommit = MagicMock()
        patcher = patch(
            "cheddar.autopilot_profiles.schedule_settled_recommit",
            self.schedule_recommit,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        self.config = {
            "enabled": True,
            "rules": {OVERWATCH_EXE: OVERWATCH_TARGET},
            "default_profile": 0,
        }
        ap.save_store({"Overwatch": _overwatch_profile_data()})
        self.device = _g600_device()
        self.switches = []
        self.watcher = AutoPilotWatcher(
            rules=self.config["rules"],
            on_switch=self._on_switch,
            default_profile=0,
        )

    def _on_switch(self, target, exe_name):
        self.switches.append((target, exe_name))
        ap.activate_target(self.device, target, self.config)

    def _open_overwatch(self):
        names = set()
        _add_name(names, "Overwatch.exe")
        with patch(
            "cheddar.autopilot_watcher._scan_processes",
            return_value={4242: names},
        ), patch("cheddar.autopilot_watcher._focused_pid", return_value=4242):
            self.watcher._tick()

    def _focus_other_app_while_overwatch_runs(self):
        names = set()
        _add_name(names, "Overwatch.exe")
        with patch(
            "cheddar.autopilot_watcher._scan_processes",
            return_value={4242: names, 5555: {"zen-browser"}},
        ), patch("cheddar.autopilot_watcher._focused_pid", return_value=5555):
            self.watcher._tick()

    def test_open_overwatch_activates_scratch_profile_and_commits(self):
        self.assertEqual(self.device.active_profile.index, 0)
        self.assertEqual(self.device.commit_count, 0)

        self._open_overwatch()

        self.assertEqual(self.switches, [(OVERWATCH_TARGET, OVERWATCH_EXE)])
        self.assertEqual(self.device.active_profile.index, SCRATCH_SLOT)
        self.assertEqual(ap.active_user_profile(), "Overwatch")
        self.assertEqual(self.device.commit_count, 1)
        self.schedule_recommit.assert_called_once_with(self.device, SCRATCH_SLOT)

    def test_open_overwatch_applies_settings_and_all_button_mappings(self):
        self._open_overwatch()

        captured = ap.capture_profile(self.device.active_profile)
        self.assertEqual(captured["report_rate"], 500)
        self.assertEqual(
            [res["resolution"] for res in captured["resolutions"]],
            [[400], [800], [1600], [3200]],
        )
        self.assertEqual(
            [res["index"] for res in captured["resolutions"] if res["active"]],
            [1],
        )
        self.assertEqual(
            [res["index"] for res in captured["resolutions"] if res["default"]],
            [1],
        )
        self.assertEqual(
            captured["leds"],
            [
                {
                    "index": 0,
                    "mode": int(RatbagdLed.Mode.BREATHING),
                    "color": [255, 80, 0],
                    "effect_duration": 2000,
                    "brightness": 180,
                }
            ],
        )
        buttons = {entry["index"]: entry for entry in captured["buttons"]}
        self.assertEqual(buttons[0], {"index": 0, "type": 1, "value": 1})
        self.assertEqual(buttons[1], {"index": 1, "type": 1, "value": 2})
        self.assertEqual(buttons[2], {"index": 2, "type": 1, "value": 5})
        self.assertEqual(
            buttons[3],
            {"index": 3, "type": 3, "value": ecodes.KEY_E},
        )
        self.assertEqual(
            buttons[4]["value"],
            [
                [RatbagdButton.Macro.KEY_PRESS, ecodes.KEY_LEFTCTRL],
                [RatbagdButton.Macro.KEY_PRESS, ecodes.KEY_1],
                [RatbagdButton.Macro.KEY_RELEASE, ecodes.KEY_1],
                [RatbagdButton.Macro.KEY_RELEASE, ecodes.KEY_LEFTCTRL],
            ],
        )
        self.assertEqual(
            buttons[5]["value"],
            [
                [RatbagdButton.Macro.KEY_PRESS, ecodes.KEY_LEFTSHIFT],
                [RatbagdButton.Macro.KEY_PRESS, 0],
                [RatbagdButton.Macro.KEY_RELEASE, 0],
                [RatbagdButton.Macro.KEY_RELEASE, ecodes.KEY_LEFTSHIFT],
            ],
        )
        self.assertEqual(
            buttons[6],
            {
                "index": 6,
                "type": 2,
                "value": int(RatbagdButton.ActionSpecial.RESOLUTION_CYCLE_UP),
            },
        )
        self.assertEqual(buttons[7], {"index": 7, "type": 0})
        self.assertEqual(
            buttons[8],
            {
                "index": 8,
                "type": 2,
                "value": int(RatbagdButton.ActionSpecial.RESOLUTION_CYCLE_DOWN),
            },
        )

        # The committed hardware snapshot must match the newly active slot.
        self.assertEqual(self.device.firmware.profile_index, SCRATCH_SLOT)
        self.assertEqual(self.device.firmware.report_rate, 500)
        self.assertEqual(self.device.firmware.active_dpi, 800)
        self.assertEqual(
            self.device.firmware.led_state,
            (int(RatbagdLed.Mode.BREATHING), (255, 80, 0), 2000, 180),
        )

    def test_open_overwatch_changes_emitted_signals_from_default_profile(self):
        self.assertEqual(
            self.device.press(3),
            [("key_press", ecodes.KEY_F), ("key_release", ecodes.KEY_F)],
        )
        self.assertEqual(
            self.device.press(4),
            [("key_press", ecodes.KEY_R), ("key_release", ecodes.KEY_R)],
        )
        self.assertEqual(
            self.device.press(6),
            [("key_press", ecodes.KEY_B), ("key_release", ecodes.KEY_B)],
        )

        self._open_overwatch()

        self.assertEqual(
            self.device.press(3),
            [("key_press", ecodes.KEY_E), ("key_release", ecodes.KEY_E)],
        )
        self.assertEqual(
            self.device.press(4),
            [
                ("key_press", ecodes.KEY_LEFTCTRL),
                ("key_press", ecodes.KEY_1),
                ("key_release", ecodes.KEY_1),
                ("key_release", ecodes.KEY_LEFTCTRL),
            ],
        )
        self.assertEqual(self.device.press(6), [("dpi_change", 1600)])

    def test_mouse_button_mappings_emit_expected_click_signals(self):
        self._open_overwatch()

        self.assertEqual(
            self.device.press(0),
            [("mouse_button_press", "left"), ("mouse_button_release", "left")],
        )
        self.assertEqual(
            self.device.press(1),
            [("mouse_button_press", "right"), ("mouse_button_release", "right")],
        )
        self.assertEqual(
            self.device.press(2),
            [
                ("mouse_button_press", "forward"),
                ("mouse_button_release", "forward"),
            ],
        )

    def test_key_mapping_emits_press_and_release(self):
        self._open_overwatch()

        self.assertEqual(
            self.device.press(3),
            [("key_press", ecodes.KEY_E), ("key_release", ecodes.KEY_E)],
        )

    def test_macro_mapping_emits_exact_key_sequence(self):
        self._open_overwatch()

        self.assertEqual(
            self.device.press(4),
            [
                ("key_press", ecodes.KEY_LEFTCTRL),
                ("key_press", ecodes.KEY_1),
                ("key_release", ecodes.KEY_1),
                ("key_release", ecodes.KEY_LEFTCTRL),
            ],
        )

    def test_lone_modifier_macro_is_normalized_and_emits_shift(self):
        self._open_overwatch()

        raw_macro = self.device.firmware._buttons[5][1]
        self.assertEqual(
            raw_macro,
            [
                (RatbagdButton.Macro.KEY_PRESS, ecodes.KEY_LEFTSHIFT),
                (RatbagdButton.Macro.KEY_PRESS, 0),
                (RatbagdButton.Macro.KEY_RELEASE, 0),
                (RatbagdButton.Macro.KEY_RELEASE, ecodes.KEY_LEFTSHIFT),
            ],
        )
        self.assertEqual(
            self.device.press(5),
            [
                ("key_press", ecodes.KEY_LEFTSHIFT),
                ("key_release", ecodes.KEY_LEFTSHIFT),
            ],
        )

    def test_dpi_cycle_buttons_emit_dpi_changes(self):
        self._open_overwatch()
        self.assertEqual(self.device.firmware.active_dpi, 800)

        self.assertEqual(self.device.press(6), [("dpi_change", 1600)])
        self.assertEqual(self.device.firmware.active_dpi, 1600)

        self.assertEqual(self.device.press(8), [("dpi_change", 800)])
        self.assertEqual(self.device.firmware.active_dpi, 800)

    def test_disabled_button_emits_no_signal(self):
        self._open_overwatch()

        self.assertEqual(self.device.press(7), [])

    def test_losing_overwatch_focus_restores_default_profile_and_signals(self):
        self._open_overwatch()
        self.assertEqual(self.device.active_profile.index, SCRATCH_SLOT)

        self._focus_other_app_while_overwatch_runs()

        self.assertEqual(
            self.switches,
            [
                (OVERWATCH_TARGET, OVERWATCH_EXE),
                (0, "__default__"),
            ],
        )
        self.assertEqual(self.device.active_profile.index, 0)
        self.assertIsNone(ap.active_user_profile())
        self.assertEqual(self.device.commit_count, 2)
        self.assertEqual(
            self.device.press(3),
            [("key_press", ecodes.KEY_F), ("key_release", ecodes.KEY_F)],
        )
        self.assertEqual(
            self.device.press(6),
            [("key_press", ecodes.KEY_B), ("key_release", ecodes.KEY_B)],
        )


if __name__ == "__main__":
    unittest.main()
