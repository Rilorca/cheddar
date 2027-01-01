# SPDX-License-Identifier: GPL-2.0-or-later
#
# test_devices_and_features.py - Comprehensive unit testing suite for Cheddar
# Tests every function with the connected Logitech Gaming Mouse G600 (live hardware)
# and with 3 simulated mice:
#   1. Logitech G502 Hero (multi-profile, separate XY DPI, 11 buttons, 2 RGB LEDs)
#   2. Logitech G Pro Wireless (5 profiles, 4 DPI stages, ambidextrous buttons, 1 LED)
#   3. SteelSeries Rival 310 (single-profile edge case, 2 DPI stages, 6 buttons, 2 LEDs)

import os
import sys
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

import gi

gi.require_version("Gio", "2.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gio, GLib, GObject, Gtk, Adw  # noqa

Adw.init()

# Register the freshly built UI gresource before importing any template classes.
for _gres_path in [
    os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "builddir-gtk4", "data", "cheddar.gresource")),
    os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "builddir", "data", "cheddar.gresource")),
    os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "build", "data", "cheddar.gresource")),
]:
    if os.path.exists(_gres_path):
        try:
            _r = Gio.resource_load(_gres_path)
            Gio.Resource._register(_r)
            break
        except Exception:
            pass

# Add project root to sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from cheddar import autopilot_profiles
from cheddar.autopilot_profiles import (
    SW_PREFIX,
    activate_target,
    apply_profile,
    capture_profile,
    ensure_valid_active_resolution,
    is_software_target,
    load_store,
    save_store,
    scratch_slot_for,
    target_label,
)
from cheddar.ratbagd import (
    Ratbagd,
    RatbagdButton,
    RatbagdDevice,
    RatbagdLed,
    RatbagdMacro,
    RatbagdProfile,
    RatbagdResolution,
    RatbagDeviceType,
)


class MockRatbagdResolution(GObject.GObject):
    """Simulated RatbagdResolution object for unit testing."""

    CAP_SEPARATE_XY_RESOLUTION = 1
    CAP_DISABLE = 2

    def __init__(self, index, resolution=(800,), is_active=False, is_default=False, is_disabled=False, capabilities=None, resolutions=None):
        super().__init__()
        self._index = index
        self._resolution = resolution
        self._active = is_active
        self._default = is_default
        self._disabled = is_disabled
        self._capabilities = capabilities or []
        self._resolutions = resolutions or [400, 800, 1600, 3200]
        self._profile = None

    @GObject.Property
    def index(self):
        return self._index

    @GObject.Property
    def resolution(self):
        return self._resolution

    @resolution.setter
    def resolution(self, val):
        val = tuple(val)
        if len(val) != len(self._resolution) or len(val) > 2:
            raise ValueError("invalid resolution precision")
        if val != self._resolution:
            self._resolution = val
            self.notify("resolution")

    @GObject.Property
    def resolutions(self):
        return self._resolutions

    @GObject.Property
    def is_active(self):
        return self._active

    @GObject.Property
    def is_default(self):
        return self._default

    @GObject.Property
    def is_disabled(self):
        return self._disabled

    @GObject.Property
    def capabilities(self):
        return self._capabilities

    def set_active(self):
        if self._profile is not None:
            for r in self._profile.resolutions:
                if r is not self and r._active:
                    r._active = False
                    r.notify("is-active")
        if not self._active:
            self._active = True
            self.notify("is-active")
        return 0

    def set_default(self):
        if self._profile is not None:
            for r in self._profile.resolutions:
                if r is not self and r._default:
                    r._default = False
                    r.notify("is-default")
        if not self._default:
            self._default = True
            self.notify("is-default")
        return 0

    def set_disabled(self, disabled):
        if disabled != self._disabled:
            self._disabled = disabled
            self.notify("is-disabled")
        return 0


class MockRatbagdButton(GObject.GObject):
    """Simulated RatbagdButton object for unit testing."""

    ActionType = RatbagdButton.ActionType
    ActionSpecial = RatbagdButton.ActionSpecial
    Macro = RatbagdButton.Macro

    def __init__(self, index, action_type=ActionType.BUTTON, value=None):
        super().__init__()
        self._index = index
        self._action_type = action_type
        self._mapping = value if action_type == self.ActionType.BUTTON else None
        self._special = value if action_type == self.ActionType.SPECIAL else None
        self._key = value if action_type == self.ActionType.KEY else None
        self._macro = value if action_type == self.ActionType.MACRO else None
        self._action_types = [
            self.ActionType.NONE,
            self.ActionType.BUTTON,
            self.ActionType.SPECIAL,
            self.ActionType.KEY,
            self.ActionType.MACRO,
        ]

    @GObject.Property
    def index(self):
        return self._index

    @GObject.Property
    def action_type(self):
        return self._action_type

    @GObject.Property
    def action_types(self):
        return self._action_types

    @GObject.Property
    def mapping(self):
        return self._mapping if self._action_type == self.ActionType.BUTTON else None

    @mapping.setter
    def mapping(self, val):
        self._action_type = self.ActionType.BUTTON
        self._mapping = val
        self._special = None
        self._key = None
        self._macro = None
        self.notify("action-type")

    @GObject.Property
    def special(self):
        return self._special if self._action_type == self.ActionType.SPECIAL else None

    @special.setter
    def special(self, val):
        self._action_type = self.ActionType.SPECIAL
        self._special = val
        self._mapping = None
        self._key = None
        self._macro = None
        self.notify("action-type")

    @GObject.Property
    def key(self):
        return self._key if self._action_type == self.ActionType.KEY else None

    @key.setter
    def key(self, val):
        self._action_type = self.ActionType.KEY
        self._key = val
        self._mapping = None
        self._special = None
        self._macro = None
        self.notify("action-type")

    @GObject.Property
    def macro(self):
        return self._macro if self._action_type == self.ActionType.MACRO else None

    @macro.setter
    def macro(self, val):
        self._action_type = self.ActionType.MACRO
        self._macro = val
        self._mapping = None
        self._special = None
        self._key = None
        self.notify("action-type")

    @GObject.Property
    def disabled(self):
        return self._action_type == self.ActionType.NONE

    def disable(self):
        self._action_type = self.ActionType.NONE
        self._mapping = None
        self._special = None
        self._key = None
        self._macro = None
        self.notify("action-type")


class MockRatbagdLed(GObject.GObject):
    """Simulated RatbagdLed object for unit testing."""

    Mode = RatbagdLed.Mode
    ColorDepth = RatbagdLed.ColorDepth

    def __init__(self, index, mode=Mode.ON, color=(255, 0, 0), brightness=255, duration=1000):
        super().__init__()
        self._index = index
        self._mode = mode
        self._color = color
        self._brightness = brightness
        self._duration = duration
        self._modes = [self.Mode.OFF, self.Mode.ON, self.Mode.CYCLE, self.Mode.BREATHING]
        self._colordepth = self.ColorDepth.RGB_888

    @GObject.Property
    def index(self):
        return self._index

    @GObject.Property
    def mode(self):
        return self._mode

    @mode.setter
    def mode(self, val):
        if val != self._mode:
            self._mode = val
            self.notify("mode")

    @GObject.Property
    def modes(self):
        return self._modes

    @GObject.Property
    def color(self):
        return self._color

    @color.setter
    def color(self, val):
        val = tuple(val)
        if val != self._color:
            self._color = val
            self.notify("color")

    @GObject.Property
    def colordepth(self):
        return self._colordepth

    @GObject.Property
    def brightness(self):
        return self._brightness

    @brightness.setter
    def brightness(self, val):
        if val != self._brightness:
            self._brightness = val
            self.notify("brightness")

    @GObject.Property
    def effect_duration(self):
        return self._duration

    @effect_duration.setter
    def effect_duration(self, val):
        if val != self._duration:
            self._duration = val
            self.notify("effect-duration")


class MockRatbagdProfile(GObject.GObject):
    """Simulated RatbagdProfile object for unit testing."""

    def __init__(self, index, name="Profile", is_active=False, report_rate=1000, report_rates=None, resolutions=None, buttons=None, leds=None):
        super().__init__()
        self._index = index
        self._name = name
        self._active = is_active
        self._disabled = False
        self._dirty = False
        self._angle_snapping = 0
        self._debounce = 0
        self._report_rate = report_rate
        self._report_rates = report_rates or [125, 250, 500, 1000]
        self._resolutions = resolutions or []
        for r in self._resolutions:
            r._profile = self
        self._buttons = buttons or []
        self._leds = leds or []
        self._device = None

    @GObject.Property
    def index(self):
        return self._index

    @GObject.Property
    def name(self):
        return self._name

    @name.setter
    def name(self, val):
        if val != self._name:
            self._name = val
            self.notify("name")

    @GObject.Property
    def is_active(self):
        return self._active

    def set_active(self):
        if self._device is not None:
            for p in self._device.profiles:
                if p is not self and p._active:
                    p._active = False
                    p.notify("is-active")
        if not self._active:
            self._active = True
            self.notify("is-active")
        return 0

    @GObject.Property
    def disabled(self):
        return self._disabled

    @disabled.setter
    def disabled(self, val):
        if val != self._disabled:
            self._disabled = val
            self.notify("disabled")

    @GObject.Property
    def dirty(self):
        return self._dirty

    @GObject.Property
    def report_rate(self):
        return self._report_rate

    @report_rate.setter
    def report_rate(self, rate):
        if rate != self._report_rate:
            self._report_rate = rate
            self.notify("report-rate")

    @GObject.Property
    def report_rates(self):
        return self._report_rates

    @GObject.Property
    def angle_snapping(self):
        return self._angle_snapping

    @angle_snapping.setter
    def angle_snapping(self, val):
        if val != self._angle_snapping:
            self._angle_snapping = val
            self.notify("angle-snapping")

    @GObject.Property
    def debounce(self):
        return self._debounce

    @debounce.setter
    def debounce(self, val):
        if val != self._debounce:
            self._debounce = val
            self.notify("debounce")

    @GObject.Property
    def debounces(self):
        return [0, 2, 4, 8, 16]

    @GObject.Property
    def capabilities(self):
        return [RatbagdProfile.CAP_WRITABLE_NAME]

    @GObject.Property
    def resolutions(self):
        return self._resolutions

    @GObject.Property
    def active_resolution(self):
        for r in self._resolutions:
            if r.is_active:
                return r
        return None

    @GObject.Property
    def buttons(self):
        return self._buttons

    @GObject.Property
    def leds(self):
        return self._leds


class MockRatbagdDevice(GObject.GObject):
    """Simulated RatbagdDevice object for unit testing."""

    __gsignals__ = {
        "active-profile-changed": (
            GObject.SignalFlags.RUN_FIRST,
            None,
            (GObject.TYPE_PYOBJECT,),
        ),
        "resync": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self, device_id, name, model, profiles=None, device_type=RatbagDeviceType.MOUSE):
        super().__init__()
        self._id = device_id
        self._name = name
        self._model = model
        self._device_type = device_type
        self._profiles = profiles or []
        for p in self._profiles:
            p._device = self
            p.connect("notify::is-active", self._on_active_profile_changed)
        self.committed = False

    def _on_active_profile_changed(self, profile, pspec):
        if profile.is_active:
            idx = profile.index
            if idx is not None and isinstance(idx, int) and 0 <= idx < len(self._profiles):
                self.emit("active-profile-changed", self._profiles[idx])
            else:
                self.emit("active-profile-changed", profile)

    @GObject.Property
    def id(self):
        return self._id

    @GObject.Property
    def name(self):
        return self._name

    @GObject.Property
    def model(self):
        return self._model

    @GObject.Property
    def device_type(self):
        return self._device_type

    @GObject.Property
    def firmware_version(self):
        return "1.0.0"

    @GObject.Property
    def profiles(self):
        return self._profiles

    @GObject.Property
    def active_profile(self):
        for p in self._profiles:
            if p.is_active:
                return p
        return None

    def commit(self):
        self.committed = True


# ==============================================================================
# TEST SUITE 1: Real Connected Logitech Gaming Mouse G600
# ==============================================================================
class TestLiveLogitechG600(unittest.TestCase):
    """Comprehensive tests on the user's physical Logitech G600 mouse.
    Verifies every property, getters, safe non-destructive setters, and AutoPilot
    software profile capture/restore."""

    @classmethod
    def setUpClass(cls):
        try:
            cls.ratbagd = Ratbagd(2)
            cls.g600 = None
            for d in cls.ratbagd.devices:
                if "g600" in d.name.lower():
                    cls.g600 = d
                    break
        except Exception as e:
            cls.g600 = None
            cls.skip_reason = str(e)

    def setUp(self):
        if not self.g600:
            self.skipTest(f"Logitech G600 mouse not connected or ratbagd unavailable ({getattr(self, 'skip_reason', 'none')})")

    def test_g600_device_attributes(self):
        """Test reading G600 top-level attributes: id, name, model, type, profiles count."""
        self.assertIn("G600", self.g600.name)
        self.assertIsNotNone(self.g600.id)
        self.assertIsNotNone(self.g600.model)
        self.assertEqual(self.g600.device_type, RatbagDeviceType.MOUSE)
        self.assertEqual(len(self.g600.profiles), 3)

    def test_g600_active_profile_resolution_and_buttons(self):
        """Test reading G600 profile properties, resolution, report rate, buttons, LEDs."""
        active = self.g600.active_profile
        self.assertIsNotNone(active)
        self.assertTrue(active.is_active)
        self.assertEqual(len(active.buttons), 41)
        self.assertEqual(len(active.resolutions), 4)
        self.assertEqual(len(active.leds), 1)

        # Resolutions
        active_res = active.active_resolution
        self.assertIsNotNone(active_res)
        self.assertTrue(active_res.is_active)
        self.assertGreater(active_res.resolution[0], 0)
        self.assertIn(active.report_rate, active.report_rates)

        # LEDs
        led = active.leds[0]
        self.assertIn(led.mode, led.modes)
        self.assertEqual(len(led.color), 3)
        self.assertGreaterEqual(led.brightness, 0)

    def test_g600_capture_profile_structure(self):
        """Test that capture_profile correctly captures full G600 profile configuration."""
        active = self.g600.active_profile
        captured = capture_profile(active)

        self.assertEqual(captured["version"], 1)
        self.assertEqual(captured["report_rate"], active.report_rate)
        self.assertEqual(len(captured["resolutions"]), 4)
        self.assertEqual(len(captured["buttons"]), 41)
        self.assertEqual(len(captured["leds"]), 1)

        # Verify button 0 is left click
        btn0 = captured["buttons"][0]
        self.assertEqual(btn0["index"], 0)
        self.assertEqual(btn0["type"], int(RatbagdButton.ActionType.BUTTON))
        self.assertEqual(btn0["value"], 1)

    def test_g600_safe_scratch_slot_calculation(self):
        """Test scratch slot resolution for G600 under various user configurations."""
        # Default should be last slot (index 2 for G600)
        self.assertEqual(scratch_slot_for(self.g600, {}), 2)
        # Custom valid slot
        self.assertEqual(scratch_slot_for(self.g600, {"scratch_slot": 1}), 1)
        # Out-of-range custom slot falls back to last slot
        self.assertEqual(scratch_slot_for(self.g600, {"scratch_slot": 99}), 2)


# ==============================================================================
# TEST SUITE 2: Simulated Logitech G502 Hero
# Capabilities: 5 onboard profiles, 5 DPI stages, individual XY DPI support,
# 11 buttons, 2 RGB LEDs (Logo and DPI bars).
# ==============================================================================
class TestSimulatedLogitechG502Hero(unittest.TestCase):
    """Tests every feature and function against a simulated Logitech G502 Hero."""

    def setUp(self):
        profiles = []
        for p_idx in range(5):
            res_list = [
                MockRatbagdResolution(0, (400, 400), is_active=False, is_default=False, capabilities=[MockRatbagdResolution.CAP_SEPARATE_XY_RESOLUTION]),
                MockRatbagdResolution(1, (800, 800), is_active=(p_idx == 0), is_default=True, capabilities=[MockRatbagdResolution.CAP_SEPARATE_XY_RESOLUTION]),
                MockRatbagdResolution(2, (1600, 1600), is_active=False, is_default=False, capabilities=[MockRatbagdResolution.CAP_SEPARATE_XY_RESOLUTION]),
                MockRatbagdResolution(3, (3200, 3200), is_active=False, is_default=False, capabilities=[MockRatbagdResolution.CAP_SEPARATE_XY_RESOLUTION]),
                MockRatbagdResolution(4, (6400, 6400), is_active=False, is_default=False, capabilities=[MockRatbagdResolution.CAP_SEPARATE_XY_RESOLUTION]),
            ]
            btn_list = [
                MockRatbagdButton(0, RatbagdButton.ActionType.BUTTON, 1),
                MockRatbagdButton(1, RatbagdButton.ActionType.BUTTON, 2),
                MockRatbagdButton(2, RatbagdButton.ActionType.BUTTON, 3),
                MockRatbagdButton(3, RatbagdButton.ActionType.BUTTON, 4),
                MockRatbagdButton(4, RatbagdButton.ActionType.BUTTON, 5),
                MockRatbagdButton(5, RatbagdButton.ActionType.SPECIAL, RatbagdButton.ActionSpecial.RESOLUTION_DOWN),
                MockRatbagdButton(6, RatbagdButton.ActionType.SPECIAL, RatbagdButton.ActionSpecial.RESOLUTION_UP),
                MockRatbagdButton(7, RatbagdButton.ActionType.SPECIAL, RatbagdButton.ActionSpecial.PROFILE_CYCLE_UP),
                MockRatbagdButton(8, RatbagdButton.ActionType.BUTTON, 8),
                MockRatbagdButton(9, RatbagdButton.ActionType.BUTTON, 9),
                MockRatbagdButton(10, RatbagdButton.ActionType.SPECIAL, RatbagdButton.ActionSpecial.RESOLUTION_ALTERNATE),
            ]
            led_list = [
                MockRatbagdLed(0, mode=RatbagdLed.Mode.ON, color=(0, 120, 255), brightness=255),  # Logo
                MockRatbagdLed(1, mode=RatbagdLed.Mode.BREATHING, color=(0, 255, 100), brightness=200),  # DPI Indicator
            ]
            profiles.append(MockRatbagdProfile(
                p_idx,
                name=f"G502 Profile {p_idx}",
                is_active=(p_idx == 0),
                report_rate=1000,
                resolutions=res_list,
                buttons=btn_list,
                leds=led_list,
            ))

        self.g502 = MockRatbagdDevice("g502_hero_test", "Logitech G502 HERO Gaming Mouse", "usb:046d:c08b:0", profiles)

    def test_profile_switching_and_signals(self):
        """Test setting active profile and signal emission on G502."""
        signals = []
        self.g502.connect("active-profile-changed", lambda dev, prof: signals.append(prof.index))

        self.assertEqual(self.g502.active_profile.index, 0)
        self.g502.profiles[3].set_active()

        self.assertEqual(self.g502.active_profile.index, 3)
        self.assertFalse(self.g502.profiles[0].is_active)
        self.assertTrue(self.g502.profiles[3].is_active)
        self.assertIn(3, signals)

    def test_separate_xy_resolution_handling(self):
        """Test setting and getting separate XY resolution on G502."""
        prof = self.g502.profiles[0]
        res = prof.resolutions[1]

        self.assertEqual(res.resolution, (800, 800))
        res.resolution = (1200, 1000)
        self.assertEqual(res.resolution, (1200, 1000))

        # Resolution switching
        prof.resolutions[3].set_active()
        self.assertEqual(prof.active_resolution.index, 3)
        self.assertFalse(prof.resolutions[1].is_active)
        self.assertTrue(prof.resolutions[3].is_active)

    def test_dual_led_configuration(self):
        """Test controlling both primary and indicator LEDs on G502."""
        prof = self.g502.profiles[0]
        led0, led1 = prof.leds

        led0.mode = RatbagdLed.Mode.CYCLE
        led0.color = (255, 255, 0)
        self.assertEqual(led0.mode, RatbagdLed.Mode.CYCLE)
        self.assertEqual(led0.color, (255, 255, 0))

        led1.brightness = 128
        self.assertEqual(led1.brightness, 128)

    def test_autopilot_capture_and_apply_profile_xy(self):
        """Test capturing a profile with separate XY resolution and applying to scratch slot."""
        src_profile = self.g502.profiles[1]
        src_profile.resolutions[0].resolution = (600, 500)
        src_profile.resolutions[0].set_active()

        # Capture
        cap = capture_profile(src_profile)
        self.assertEqual(cap["resolutions"][0]["resolution"], [600, 500])

        # Apply to profile 4 (scratch slot)
        dst_profile = self.g502.profiles[4]
        apply_profile(cap, dst_profile)

        self.assertEqual(dst_profile.resolutions[0].resolution, (600, 500))
        self.assertTrue(dst_profile.resolutions[0].is_active)

    def test_g502_svg_and_device_mappings(self):
        """Test that all known G502 hardware and receiver variants map to valid SVGs."""
        import configparser

        config = configparser.ConfigParser()
        config.read(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "svgs", "svg-lookup.ini"))

        variants = [
            ("usb:046d:c08b:0", "logitech-g502.svg"),            # G502 Hero Wired
            ("usb:046d:c08d:0", "logitech-g502.svg"),            # G502 Hero Wireless (wired mode)
            ("usb:046d:407f:0", "logitech-g502.svg"),            # G502 Hero Wireless (wireless mode)
            ("usb:046d:c539:0", "logitech-g502.svg"),            # G502 Hero Wireless (receiver dongle)
            ("usb:046d:c07d:0", "logitech-g502.svg"),            # G502 Proteus Core
            ("usb:046d:c332:0", "logitech-g502.svg"),            # G502 Proteus Spectrum
            ("usb:046d:c099:0", "logitech-g502-x.svg"),          # G502 X
            ("usb:046d:c098:0", "logitech-g502-x.svg"),          # G502 X Wireless
            ("usb:046d:4099:0", "logitech-g502-x-plus.svg"),     # G502 X PLUS (wireless mode)
            ("usb:046d:c095:0", "logitech-g502-x-plus.svg"),     # G502 X PLUS (wired mode)
            ("usb:046d:c547:0", "logitech-g502-x-plus.svg"),     # G502 X PLUS (receiver dongle)
        ]

        for model, expected_svg in variants:
            bus, vid, pid, version = model.split(":")
            usbid = ":".join([bus, vid, pid]) if int(version) == 0 else model
            matched_svg = None
            for s in config.sections():
                matches = config[s].get("DeviceMatch", "").split(";")
                if usbid in matches:
                    matched_svg = config[s].get("Svg")
                    break
            self.assertEqual(matched_svg, expected_svg, f"Failed to match model {model} (usbid {usbid})")


# ==============================================================================
# TEST SUITE 3: Simulated Logitech G Pro Wireless
# Capabilities: 5 onboard profiles, 4 DPI stages, ambidextrous side buttons (8 buttons),
# 1 RGB LED.
# ==============================================================================
class TestSimulatedLogitechGProWireless(unittest.TestCase):
    """Tests every feature and function against a simulated Logitech G Pro Wireless."""

    def setUp(self):
        profiles = []
        for p_idx in range(5):
            res_list = [
                MockRatbagdResolution(0, (400,), is_active=False, is_default=False),
                MockRatbagdResolution(1, (800,), is_active=(p_idx == 0), is_default=True),
                MockRatbagdResolution(2, (1600,), is_active=False, is_default=False),
                MockRatbagdResolution(3, (3200,), is_active=False, is_default=False),
            ]
            # 8 buttons: Left, Right, Middle, Left Back, Left Fwd, Right Back, Right Fwd, DPI cycle bottom
            btn_list = [
                MockRatbagdButton(0, RatbagdButton.ActionType.BUTTON, 1),
                MockRatbagdButton(1, RatbagdButton.ActionType.BUTTON, 2),
                MockRatbagdButton(2, RatbagdButton.ActionType.BUTTON, 3),
                MockRatbagdButton(3, RatbagdButton.ActionType.BUTTON, 4),
                MockRatbagdButton(4, RatbagdButton.ActionType.BUTTON, 5),
                MockRatbagdButton(5, RatbagdButton.ActionType.NONE, None),  # Right side disabled
                MockRatbagdButton(6, RatbagdButton.ActionType.NONE, None),  # Right side disabled
                MockRatbagdButton(7, RatbagdButton.ActionType.SPECIAL, RatbagdButton.ActionSpecial.RESOLUTION_CYCLE_UP),
            ]
            led_list = [
                MockRatbagdLed(0, mode=RatbagdLed.Mode.ON, color=(255, 0, 128), brightness=255),
            ]
            profiles.append(MockRatbagdProfile(
                p_idx,
                name=f"GPW Profile {p_idx}",
                is_active=(p_idx == 0),
                report_rate=1000,
                resolutions=res_list,
                buttons=btn_list,
                leds=led_list,
            ))

        self.gpw = MockRatbagdDevice("gpw_test", "Logitech G Pro Wireless Gaming Mouse", "usb:046d:4079:0", profiles)

    def test_ambidextrous_button_disabling_and_mapping(self):
        """Test enabling and mapping previously disabled side buttons on G Pro Wireless."""
        prof = self.gpw.profiles[0]
        btn5 = prof.buttons[5]
        btn6 = prof.buttons[6]

        self.assertTrue(btn5.disabled)
        self.assertTrue(btn6.disabled)

        # Enable button 5 as mouse button 6
        btn5.mapping = 6
        self.assertFalse(btn5.disabled)
        self.assertEqual(btn5.action_type, RatbagdButton.ActionType.BUTTON)
        self.assertEqual(btn5.mapping, 6)

        # Enable button 6 as keyboard key
        btn6.key = 30  # KEY_A
        self.assertFalse(btn6.disabled)
        self.assertEqual(btn6.action_type, RatbagdButton.ActionType.KEY)
        self.assertEqual(btn6.key, 30)

        # Re-disable button 5
        btn5.disable()
        self.assertTrue(btn5.disabled)
        self.assertEqual(btn5.action_type, RatbagdButton.ActionType.NONE)

    def test_macro_creation_and_application(self):
        """Test macro mapping and execution flow on G Pro Wireless."""
        prof = self.gpw.profiles[0]
        btn = prof.buttons[3]

        macro = RatbagdMacro()
        macro.append(RatbagdButton.Macro.KEY_PRESS, 29)    # KEY_LEFTCTRL
        macro.append(RatbagdButton.Macro.KEY_PRESS, 46)    # KEY_C
        macro.append(RatbagdButton.Macro.KEY_RELEASE, 46)
        macro.append(RatbagdButton.Macro.KEY_RELEASE, 29)

        btn.macro = macro
        self.assertEqual(btn.action_type, RatbagdButton.ActionType.MACRO)
        self.assertIsNotNone(btn.macro)
        self.assertEqual(len(btn.macro.keys), 4)

    def test_autopilot_full_lifecycle_with_temp_store(self):
        """Test AutoPilot software profile saving, loading, and activating on G Pro Wireless."""
        with tempfile.TemporaryDirectory() as tmpdir:
            store_file = os.path.join(tmpdir, "autopilot_profiles.json")
            state_file = os.path.join(tmpdir, "autopilot_state.json")

            with patch("cheddar.autopilot_profiles._STORE_FILE", store_file), \
                 patch("cheddar.autopilot_profiles._STATE_FILE", state_file), \
                 patch("cheddar.autopilot_profiles._STORE_DIR", tmpdir):

                # 1. Capture current profile 0
                prof0 = self.gpw.profiles[0]
                prof0_data = capture_profile(prof0)
                prof0_data["report_rate"] = 500

                # 2. Save into store as 'Apex Legends'
                save_store({"Apex Legends": prof0_data})
                loaded = load_store()
                self.assertIn("Apex Legends", loaded)

                # 3. Activate software target 'sw:Apex Legends'
                activate_target(self.gpw, "sw:Apex Legends", {})

                # Verify scratch slot (index 4) was updated and activated
                scratch = self.gpw.profiles[4]
                self.assertTrue(scratch.is_active)
                self.assertEqual(scratch.report_rate, 500)
                self.assertTrue(self.gpw.committed)
                self.assertEqual(autopilot_profiles.active_user_profile(), "Apex Legends")

                # 4. Activate hardware profile index 1
                activate_target(self.gpw, 1, {})
                self.assertTrue(self.gpw.profiles[1].is_active)
                self.assertFalse(self.gpw.profiles[4].is_active)
                self.assertIsNone(autopilot_profiles.active_user_profile())


# ==============================================================================
# TEST SUITE 4: Simulated Single-Profile Mouse (SteelSeries Rival 310 / Generic)
# Capabilities: Only 1 onboard profile (critical AutoPilot edge-case: len(profiles) == 1),
# 2 DPI stages, 6 buttons, 2 RGB LEDs.
# ==============================================================================
class TestSimulatedSingleProfileMouse(unittest.TestCase):
    """Tests Cheddar functions and AutoPilot edge-cases on a single-profile mouse."""

    def setUp(self):
        res_list = [
            MockRatbagdResolution(0, (800,), is_active=True, is_default=True),
            MockRatbagdResolution(1, (1600,), is_active=False, is_default=False),
        ]
        btn_list = [
            MockRatbagdButton(0, RatbagdButton.ActionType.BUTTON, 1),
            MockRatbagdButton(1, RatbagdButton.ActionType.BUTTON, 2),
            MockRatbagdButton(2, RatbagdButton.ActionType.BUTTON, 3),
            MockRatbagdButton(3, RatbagdButton.ActionType.BUTTON, 4),
            MockRatbagdButton(4, RatbagdButton.ActionType.BUTTON, 5),
            MockRatbagdButton(5, RatbagdButton.ActionType.SPECIAL, RatbagdButton.ActionSpecial.RESOLUTION_CYCLE_UP),
        ]
        led_list = [
            MockRatbagdLed(0, mode=RatbagdLed.Mode.ON, color=(255, 60, 0), brightness=255),
            MockRatbagdLed(1, mode=RatbagdLed.Mode.BREATHING, color=(255, 60, 0), brightness=180),
        ]
        single_profile = MockRatbagdProfile(
            0,
            name="Default",
            is_active=True,
            report_rate=1000,
            resolutions=res_list,
            buttons=btn_list,
            leds=led_list,
        )

        self.mouse = MockRatbagdDevice("rival_310_test", "SteelSeries Rival 310", "usb:1038:1720:0", [single_profile])

    def test_single_profile_scratch_slot_calculation(self):
        """Ensure single-profile mouse resolves scratch slot cleanly to slot 0 without crashing."""
        self.assertEqual(len(self.mouse.profiles), 1)
        slot = scratch_slot_for(self.mouse, {})
        self.assertEqual(slot, 0)

    def test_single_profile_software_profile_swapping(self):
        """Ensure AutoPilot can overwrite and use slot 0 on single-profile mice without error."""
        with tempfile.TemporaryDirectory() as tmpdir:
            store_file = os.path.join(tmpdir, "autopilot_profiles.json")
            state_file = os.path.join(tmpdir, "autopilot_state.json")

            with patch("cheddar.autopilot_profiles._STORE_FILE", store_file), \
                 patch("cheddar.autopilot_profiles._STATE_FILE", state_file), \
                 patch("cheddar.autopilot_profiles._STORE_DIR", tmpdir):

                prof = self.mouse.profiles[0]
                prof_data = capture_profile(prof)
                # Modify profile data for specialized work profile
                prof_data["resolutions"][0]["resolution"] = [1200]
                prof_data["leds"][0]["color"] = [0, 255, 255]

                save_store({"Productivity": prof_data})

                # Activate software profile on single-profile mouse
                activate_target(self.mouse, "sw:Productivity", {})

                self.assertEqual(prof.resolutions[0].resolution, (1200,))
                self.assertEqual(prof.leds[0].color, (0, 255, 255))
                self.assertTrue(self.mouse.committed)
                self.assertEqual(autopilot_profiles.active_user_profile(), "Productivity")

    def test_target_label_helpers(self):
        """Test target_label and is_software_target utilities."""
        self.assertTrue(is_software_target("sw:Dota2"))
        self.assertFalse(is_software_target(0))
        self.assertFalse(is_software_target("0"))

        self.assertEqual(target_label("sw:Dota2"), "Dota2")
        self.assertEqual(target_label(0), "0")


# ==============================================================================
# TEST SUITE 5: Profile-switch DPI regression (GUI: profile 1 -> profile 0
# kills the DPI-cycle button until GUI restart)
# ==============================================================================


# TEST SUITE 5: Profile-switch DPI regression (GUI: profile 1 -> profile 0
# kills the DPI-cycle button until GUI restart)
# ==============================================================================


class TestProfileSwitchDpiRegression(unittest.TestCase):
    """Regression tests for: open GUI, activate profile 1, activate profile 0
    (which holds the DPI-cycle button), press the button -> nothing happens;
    after GUI restart it works again.

    Root cause (proven by live ratbagd dumps on a G600): the D-Bus state
    was always correct (profile 0 IsActive, healthy stages, button mapping
    intact) — Profile.SetActive alone never reached the hardware, so the
    mouse stayed on profile 1 where that physical button is a macro.
    Device.Commit() is what flushes the switch to the mouse. A restart
    "fixed" it only because the Rust daemon re-asserts the default
    profile with a commit on startup.
    """

    def _make_profile(self, index, active_res=None, disabled_res=(), is_active=False):
        res_list = [
            MockRatbagdResolution(0, (800,), is_active=(active_res == 0),
                                  is_default=True,
                                  is_disabled=(0 in disabled_res)),
            MockRatbagdResolution(1, (1600,), is_active=(active_res == 1),
                                  is_default=False,
                                  is_disabled=(1 in disabled_res)),
            MockRatbagdResolution(2, (3200,), is_active=(active_res == 2),
                                  is_default=False,
                                  is_disabled=(2 in disabled_res)),
        ]
        btn_list = [
            MockRatbagdButton(0, RatbagdButton.ActionType.BUTTON, 1),
            MockRatbagdButton(1, RatbagdButton.ActionType.BUTTON, 2),
            MockRatbagdButton(2, RatbagdButton.ActionType.BUTTON, 3),
            MockRatbagdButton(
                3,
                RatbagdButton.ActionType.SPECIAL,
                RatbagdButton.ActionSpecial.RESOLUTION_CYCLE_UP,
            ),
        ]
        return MockRatbagdProfile(
            index,
            name=f"Profile {index}",
            is_active=is_active,
            report_rate=1000,
            resolutions=res_list,
            buttons=btn_list,
            leds=[],
        )

    def _make_device(self, profiles):
        return MockRatbagdDevice(
            "dpi_regression_test", "Regression Mouse", "usb:046d:0000:0", profiles
        )

    def _patched_state(self, tmpdir):
        return (
            patch("cheddar.autopilot_profiles._STORE_FILE",
                  os.path.join(tmpdir, "autopilot_profiles.json")),
            patch("cheddar.autopilot_profiles._STATE_FILE",
                  os.path.join(tmpdir, "autopilot_state.json")),
            patch("cheddar.autopilot_profiles._STORE_DIR", tmpdir),
        )

    def test_healthy_switch_commits_to_hardware(self):
        """A switch between healthy profiles must Commit: SetActive alone
        only flips ratbagd's in-memory flag (proven by live G600 dumps —
        IsActive=True while the mouse stayed on the old profile), the
        Commit is what flushes the switch to the hardware."""
        dev = self._make_device(
            [self._make_profile(0, active_res=1, is_active=True),
             self._make_profile(1, active_res=0)]
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            patches = self._patched_state(tmpdir)
            for p in patches:
                p.start()
            try:
                activate_target(dev, 1, {})
            finally:
                for p in patches:
                    p.stop()
        self.assertTrue(dev.profiles[1].is_active)
        self.assertFalse(dev.profiles[0].is_active)
        self.assertEqual(dev.active_profile.index, 1)
        self.assertTrue(dev.committed)

    def test_switch_heals_missing_active_resolution(self):
        """If the target profile has no active DPI stage, the switch must
        assert one (and persist it) so the hardware button keeps working."""
        dev = self._make_device(
            [self._make_profile(0, active_res=None, is_active=True),
             self._make_profile(1, active_res=0)]
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            patches = self._patched_state(tmpdir)
            for p in patches:
                p.start()
            try:
                activate_target(dev, 0, {})
            finally:
                for p in patches:
                    p.stop()
        prof0 = dev.profiles[0]
        self.assertTrue(prof0.is_active)
        self.assertIsNotNone(prof0.active_resolution)
        self.assertFalse(prof0.active_resolution.is_disabled)
        self.assertTrue(dev.committed)

    def test_switch_heals_disabled_active_resolution(self):
        """If the target's active stage is disabled, fall back to the
        default (enabled) stage instead of leaving the button dead."""
        dev = self._make_device(
            [self._make_profile(0, active_res=1, disabled_res=(1,),
                                is_active=False),
             self._make_profile(1, active_res=0, is_active=True)]
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            patches = self._patched_state(tmpdir)
            for p in patches:
                p.start()
            try:
                activate_target(dev, 0, {})
            finally:
                for p in patches:
                    p.stop()
        prof0 = dev.profiles[0]
        self.assertTrue(prof0.is_active)
        # resolution 0 is the default & enabled one -> must take over
        self.assertEqual(prof0.active_resolution.index, 0)
        self.assertTrue(dev.committed)

    def test_rapid_switch_ends_on_usable_stage(self):
        """The exact bug scenario: 1 -> 0 in one session must leave profile
        0 active with a usable DPI stage (no restart needed)."""
        dev = self._make_device(
            [self._make_profile(0, active_res=1, is_active=True),
             self._make_profile(1, active_res=2)]
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            patches = self._patched_state(tmpdir)
            for p in patches:
                p.start()
            try:
                activate_target(dev, 1, {})
                activate_target(dev, 0, {})
            finally:
                for p in patches:
                    p.stop()
        self.assertEqual(dev.active_profile.index, 0)
        stage = dev.profiles[0].active_resolution
        self.assertIsNotNone(stage)
        self.assertFalse(stage.is_disabled)

    def test_ensure_valid_noop_when_healthy(self):
        """Healing a healthy profile is a no-op (returns False)."""
        prof = self._make_profile(0, active_res=1)
        self.assertFalse(ensure_valid_active_resolution(prof))
        self.assertEqual(prof.active_resolution.index, 1)

    def test_settled_recommit_fires_when_still_on_target(self):
        """The delayed settled re-commit (the automatic equivalent of the
        manual 'Apply' that unwedges the G600 DPI button) fires when the
        device is still on the expected profile."""
        from cheddar.autopilot_profiles import schedule_settled_recommit

        dev = self._make_device(
            [self._make_profile(0, active_res=1, is_active=True),
             self._make_profile(1, active_res=0)]
        )
        self.assertFalse(dev.committed)
        schedule_settled_recommit(dev, 0, delay=0.05)
        time.sleep(0.4)
        self.assertTrue(dev.committed)

    def test_settled_recommit_skips_after_newer_switch(self):
        """The delayed re-commit must not fire after the user switched to
        another profile meanwhile."""
        from cheddar.autopilot_profiles import schedule_settled_recommit

        dev = self._make_device(
            [self._make_profile(0, active_res=1, is_active=True),
             self._make_profile(1, active_res=0)]
        )
        schedule_settled_recommit(dev, 0, delay=0.05)
        dev.profiles[1].set_active()  # newer switch wins before timer fires
        dev.committed = False  # reset latch to observe the timer alone
        time.sleep(0.4)
        self.assertFalse(dev.committed)

    def test_autopilot_page_refreshes_game_rule_combobox_on_new_profile(self):
        """When a user creates a new profile, existing game rules' target
        comboboxes must immediately include the new profile without requiring
        an app restart."""
        from cheddar.autopilotpage import AutoPilotPage
        from cheddar import autopilot_config, autopilot_profiles

        prof = self._make_profile(0, active_res=0, is_active=True)
        dev = self._make_device([prof])

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_file = os.path.join(tmpdir, "config.json")
            store_file = os.path.join(tmpdir, "profiles.json")
            with patch("cheddar.autopilot_config._CONFIG_FILE", cfg_file), \
                 patch("cheddar.autopilotpage.is_daemon_service_active", return_value=False), \
                 patch("cheddar.autopilotpage.autostart.is_autostart_enabled", return_value=False), \
                 patch("cheddar.autopilot_profiles._STORE_FILE", store_file), \
                 patch("cheddar.autopilot_profiles._STORE_DIR", tmpdir):

                autopilot_config.save({"enabled": True, "rules": {"repo.exe": 0}})
                page = AutoPilotPage(dev)

                # Find the target combo in the repo.exe row
                row = page._rule_rows[0]
                # Initially, only Profile 0 exists
                initial_targets = list(row._target_ids)
                self.assertIn("0", initial_targets)
                self.assertNotIn("sw:RepoProfile", initial_targets)

                # Now save a new profile into the store and refresh rules (as done by save_current_setup_dialog)
                autopilot_profiles.save_store({"RepoProfile": {"name": "RepoProfile"}})
                page.refresh_rules()

                # Verify the existing game rule row now contains the new profile in its dropdown immediately
                row2 = page._rule_rows[0]
                updated_targets = list(row2._target_ids)
                self.assertIn("sw:RepoProfile", updated_targets)
                self.assertIn("0", updated_targets)

                # Also verify save_active_as_user_profile automatically refreshes the dropdown
                page.save_active_as_user_profile("Overwatch2")
                row3 = page._rule_rows[0]
                targets3 = list(row3._target_ids)
                self.assertIn("sw:Overwatch2", targets3)

    def test_autopilot_macro_button_capture_and_apply(self):
        """Ensure macro buttons (action_type 4) are preserved and applied with exact key sequences."""
        from cheddar.ratbagd import RatbagdMacro, RatbagdButton
        from cheddar.autopilot_profiles import capture_profile, apply_profile

        m = RatbagdMacro()
        m.append(1, 29)  # KEY_LEFTCTRL press
        m.append(1, 57)  # KEY_SPACE press
        m.append(2, 57)  # KEY_SPACE release
        m.append(2, 29)  # KEY_LEFTCTRL release

        src_btn = MockRatbagdButton(0, RatbagdButton.ActionType.MACRO, m)
        src_profile = MockRatbagdProfile(0, buttons=[src_btn])

        cap = capture_profile(src_profile)
        self.assertEqual(cap["buttons"][0]["type"], 4)
        self.assertEqual(cap["buttons"][0]["value"], [[1, 29], [1, 57], [2, 57], [2, 29]])

        dst_btn = MockRatbagdButton(0, RatbagdButton.ActionType.BUTTON, 1)
        dst_profile = MockRatbagdProfile(0, buttons=[dst_btn])

        apply_profile(cap, dst_profile)
        self.assertEqual(dst_profile.buttons[0].action_type, RatbagdButton.ActionType.MACRO)
        self.assertEqual(dst_profile.buttons[0].macro.keys, [(1, 29), (1, 57), (2, 57), (2, 29)])

    def test_autopilot_combobox_scroll_event_suppressed(self):
        """Ensure mouse scroll over rule dropdowns does not unintentionally cycle profiles."""
        from cheddar.autopilotpage import AutoPilotPage
        from cheddar import autopilot_config

        prof0 = self._make_profile(0, active_res=0, is_active=True)
        prof1 = self._make_profile(1, active_res=0, is_active=False)
        dev = self._make_device([prof0, prof1])

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_file = os.path.join(tmpdir, "config.json")
            store_file = os.path.join(tmpdir, "profiles.json")
            with patch("cheddar.autopilot_config._CONFIG_FILE", cfg_file), \
                 patch("cheddar.autopilotpage.is_daemon_service_active", return_value=False), \
                 patch("cheddar.autopilotpage.autostart.is_autostart_enabled", return_value=False), \
                 patch("cheddar.autopilot_profiles._STORE_FILE", store_file), \
                 patch("cheddar.autopilot_profiles._STORE_DIR", tmpdir):

                autopilot_config.save({"enabled": True, "rules": {"repo.exe": 0}})
                page = AutoPilotPage(dev)

                row = page._rule_rows[0]
                combo = row.profile_combo
                self.assertIsInstance(combo, Gtk.DropDown)
                self.assertEqual(row.get_target_id(), "0")

                # Consuming scroll on the dropdown must not scramble selection
                res = page._on_rule_combo_scrolled(combo, None)
                self.assertTrue(res)
                self.assertEqual(row.get_target_id(), "0")

    def test_autopilot_glass_sliders_update_config_and_windows(self):
        from cheddar.autopilotpage import AutoPilotPage
        from cheddar import autopilot_config

        prof = self._make_profile(0, active_res=0, is_active=True)
        dev = self._make_device([prof])

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_file = os.path.join(tmpdir, "config.json")
            store_file = os.path.join(tmpdir, "profiles.json")
            with patch("cheddar.autopilot_config._CONFIG_FILE", cfg_file), \
                 patch("cheddar.autopilotpage.is_daemon_service_active", return_value=False), \
                 patch("cheddar.autopilotpage.autostart.is_autostart_enabled", return_value=False), \
                 patch("cheddar.autopilot_profiles._STORE_FILE", store_file), \
                 patch("cheddar.autopilot_profiles._STORE_DIR", tmpdir):
                page = AutoPilotPage(dev)
                window = Gtk.Window()
                window.set_child(page)
                try:
                    self.assertFalse(page._glass_transparency_row.get_sensitive())
                    self.assertEqual(page._glass_transparency_value.get_text(), "65 %")
                    self.assertEqual(page._glass_blur_value.get_text(), "24 px")

                    with patch(
                        "cheddar.autopilotpage.appearance.apply_window_glass"
                    ) as apply:
                        page.glass_row.set_active(True)
                        apply.assert_called_with(window, True, 65, 24)
                        self.assertTrue(page._glass_transparency_row.get_sensitive())

                        page._glass_transparency_scale.set_value(80)
                        apply.assert_called_with(window, True, 80, 24)
                        self.assertEqual(page._glass_transparency_value.get_text(), "80 %")

                        page._glass_blur_scale.set_value(0)
                        apply.assert_called_with(window, True, 80, 0)
                        self.assertEqual(page._glass_blur_value.get_text(), "0 px")

                    page._save_glass_config()
                    saved = autopilot_config.load()
                    self.assertTrue(saved["glass_effect"])
                    self.assertEqual(saved["glass_transparency"], 80)
                    self.assertEqual(saved["glass_blur"], 0)
                finally:
                    page._save_glass_config()
                    window.destroy()

    def test_autopilot_missing_profile_placeholder_no_corruption(self):
        """If a rule points to a missing software profile, it should display as missing
        rather than crashing or resetting to profile 0."""
        from cheddar.autopilotpage import AutoPilotPage
        from cheddar import autopilot_config

        prof = self._make_profile(0, active_res=0, is_active=True)
        dev = self._make_device([prof])

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_file = os.path.join(tmpdir, "config.json")
            store_file = os.path.join(tmpdir, "profiles.json")
            with patch("cheddar.autopilot_config._CONFIG_FILE", cfg_file), \
                 patch("cheddar.autopilotpage.is_daemon_service_active", return_value=False), \
                 patch("cheddar.autopilotpage.autostart.is_autostart_enabled", return_value=False), \
                 patch("cheddar.autopilot_profiles._STORE_FILE", store_file), \
                 patch("cheddar.autopilot_profiles._STORE_DIR", tmpdir):

                autopilot_config.save({"enabled": True, "rules": {"game.exe": "sw:NonExistent"}})
                page = AutoPilotPage(dev)

                row = page._rule_rows[0]

                # The dropdown should have preserved the missing target ID
                self.assertEqual(row.get_target_id(), "sw:NonExistent")
                # And the config on disk should remain untouched
                saved = autopilot_config.load()
                self.assertEqual(saved["rules"]["game.exe"], "sw:NonExistent")

    def test_normalize_lone_modifier_macro_keys(self):
        """Ensure standalone modifier keys (like Left Shift) are normalized with KEY_RESERVED (0)
        so libratbag drivers (such as G600) accept the hardware write without erroring."""
        from cheddar.ratbagd import normalize_modifier_macro_keys, RatbagdMacro, RatbagdButton

        # Lone Left Shift (KEY_LEFTSHIFT = 42)
        shift_keys = [(1, 42), (2, 42)]
        norm = normalize_modifier_macro_keys(shift_keys)
        self.assertEqual(norm, [(1, 42), (1, 0), (2, 0), (2, 42)])

        # Already normalized macro
        self.assertEqual(normalize_modifier_macro_keys(norm), norm)

        # Combination with a regular key (Shift + A: 42 + 30) -> should not inject 0
        combo = [(1, 42), (1, 30), (2, 30), (2, 42)]
        self.assertEqual(normalize_modifier_macro_keys(combo), combo)

    def test_lone_modifier_macro_string_preview(self):
        """RatbagdMacro string preview should display ↕KEY_LEFTSHIFT cleanly
        without exposing the internal dummy KEY_RESERVED keycode."""
        from cheddar.ratbagd import RatbagdMacro, RatbagdButton

        m = RatbagdMacro()
        m.append(RatbagdButton.Macro.KEY_PRESS, 42)
        m.append(RatbagdButton.Macro.KEY_PRESS, 0)
        m.append(RatbagdButton.Macro.KEY_RELEASE, 0)
        m.append(RatbagdButton.Macro.KEY_RELEASE, 42)

        self.assertEqual(str(m), "↕KEY_LEFTSHIFT")

    def test_humanize_macro_lone_modifier_shows_only_key_name(self):
        """In the GUI button label, standalone modifier keys must display purely as
        their friendly name (e.g. 'Shift') rather than 'Shift + Reserved'."""
        from cheddar.keyhumanize import humanize_macro

        # Normalized lone Left Shift (42) with dummy key (0)
        shift_macro = [(1, 42), (1, 0), (2, 0), (2, 42)]
        self.assertEqual(humanize_macro(shift_macro), "Shift")

        # Normalized lone Left Ctrl (29) with dummy key (0)
        ctrl_macro = [(1, 29), (1, 0), (2, 0), (2, 29)]
        self.assertEqual(humanize_macro(ctrl_macro), "Ctrl")

        # Normal key (Space: 57)
        space_macro = [(1, 57), (2, 57)]
        self.assertEqual(humanize_macro(space_macro), "Space")

        # Actual combo: Shift + Space
        combo_macro = [(1, 42), (1, 57), (2, 57), (2, 42)]
        self.assertEqual(humanize_macro(combo_macro), "Shift + Space")

    def test_autopilot_rename_user_profile(self):
        """Renaming a software profile should update both the profile store and
        any rules mapped to that profile, keeping the active state in sync."""
        from cheddar.autopilotpage import AutoPilotPage
        from cheddar import autopilot_config, autopilot_profiles

        prof = self._make_profile(0, active_res=0, is_active=True)
        dev = self._make_device([prof])

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_file = os.path.join(tmpdir, "config.json")
            store_file = os.path.join(tmpdir, "profiles.json")
            with patch("cheddar.autopilot_config._CONFIG_FILE", cfg_file), \
                 patch("cheddar.autopilotpage.is_daemon_service_active", return_value=False), \
                 patch("cheddar.autopilotpage.autostart.is_autostart_enabled", return_value=False), \
                 patch("cheddar.autopilot_profiles._STORE_FILE", store_file), \
                 patch("cheddar.autopilot_profiles._STORE_DIR", tmpdir):

                # Save initial store and rule
                autopilot_profiles.save_store({"OriginalName": {"dummy": 123}})
                autopilot_config.save({"enabled": True, "rules": {"game.exe": "sw:OriginalName"}})

                page = AutoPilotPage(dev)
                self.assertIn("OriginalName", page.user_profile_names())

                # Set active
                autopilot_profiles._set_active_user_profile("OriginalName")
                self.assertEqual(autopilot_profiles.active_user_profile(), "OriginalName")

                # Rename
                success = page.rename_user_profile("OriginalName", "RenamedName")
                self.assertTrue(success)

                # Store should now contain RenamedName and not OriginalName
                names = page.user_profile_names()
                self.assertIn("RenamedName", names)
                self.assertNotIn("OriginalName", names)

                # Active profile should be updated
                self.assertEqual(autopilot_profiles.active_user_profile(), "RenamedName")

                # Rule target should be updated in config
                cfg = autopilot_config.load()
                self.assertEqual(cfg["rules"]["game.exe"], "sw:RenamedName")

    def _ensure_gresource_registered(self):
        try:
            Gio.resources_lookup_data(
                "/io/github/rilorca/Cheddar/ui/ButtonRow.ui",
                Gio.ResourceLookupFlags.NONE,
            )
            return
        except GLib.Error:
            pass
        candidates = [
            os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "builddir-gtk4", "data", "cheddar.gresource")),
            os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "build", "data", "cheddar.gresource")),
            os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "builddir", "data", "cheddar.gresource")),
        ]
        gresource_path = next((c for c in candidates if os.path.exists(c)), None)
        if gresource_path is None:
            self.skipTest("cheddar.gresource not compiled yet")
        res = Gio.Resource.load(gresource_path)
        Gio.resources_register(res)

    def test_profile_rows_instantiation_and_rename_button(self):
        """Verify that UserProfileRow and ProfileRow instantiate without missing names or errors."""
        self._ensure_gresource_registered()
        from cheddar.mouseperspective import UserProfileRow
        from cheddar.profilerow import ProfileRow

        renamed = []
        row = UserProfileRow("TestProfile", on_delete=lambda n: None, on_rename=lambda n: renamed.append(n))
        self.assertEqual(row.sw_name, "TestProfile")

        prof = self._make_profile(0, active_res=0, is_active=True)
        # ProfileRow loads a Gtk.Template from gresource, ensure it doesn't crash on undefined symbols
        prow = ProfileRow(prof)
        self.assertIsNotNone(prow)

    def test_creating_new_profile_activates_it_and_prevents_overwriting_previous_profile(self):
        """Regression test: when user is on profile 'Farfar', creates a new profile 'DeadLock',
        and then edits buttons and clicks Apply, 'DeadLock' must be active so edits save to
        'DeadLock' and do NOT overwrite 'Farfar'."""
        from cheddar.autopilotpage import AutoPilotPage
        from cheddar import autopilot_config, autopilot_profiles

        prof0 = self._make_profile(0, active_res=0, is_active=False)
        prof1 = self._make_profile(1, active_res=0, is_active=False)
        prof2 = self._make_profile(2, active_res=0, is_active=True)
        prof2._leds = [MockRatbagdLed(0, mode=RatbagdLed.Mode.ON, color=(255, 255, 255), brightness=0, duration=0)]
        dev = self._make_device([prof0, prof1, prof2])

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_file = os.path.join(tmpdir, "config.json")
            store_file = os.path.join(tmpdir, "profiles.json")
            state_file = os.path.join(tmpdir, "state.json")
            with patch("cheddar.autopilot_config._CONFIG_FILE", cfg_file), \
                 patch("cheddar.autopilotpage.is_daemon_service_active", return_value=False), \
                 patch("cheddar.autopilotpage.autostart.is_autostart_enabled", return_value=False), \
                 patch("cheddar.autopilot_profiles._STORE_FILE", store_file), \
                 patch("cheddar.autopilot_profiles._STATE_FILE", state_file), \
                 patch("cheddar.autopilot_profiles._STORE_DIR", tmpdir):

                autopilot_config.save({"enabled": True, "rules": {}})
                page = AutoPilotPage(dev)

                # Initial setup on 'Farfar': button 0 is mapped to 1
                prof2.buttons[0].mapping = 1
                autopilot_profiles.save_store({"Farfar": autopilot_profiles.capture_profile(prof2)})
                page.load_user_profile("Farfar")
                self.assertEqual(page.current_user_profile, "Farfar")

                # Simulate save_current_setup_dialog confirming "DeadLock" while on "Farfar"
                with patch("cheddar.autopilotpage.ask_text", side_effect=lambda parent, title, prompt, initial, cb: cb("DeadLock")):
                    page.save_current_setup_dialog(None)
                # Crucial: the newly created profile must now be the active user profile!
                self.assertEqual(page.current_user_profile, "DeadLock")

                # Now user edits button 0 on the mouse for "DeadLock" (mapped to 9) and hits Apply
                dev.active_profile.buttons[0].mapping = 9
                page.save_active_as_user_profile(page.current_user_profile)

                store = autopilot_profiles.load_store()
                self.assertEqual(store["DeadLock"]["buttons"][0]["value"], 9)
                # "Farfar" must still have its original button 0 mapping (1), untouched!
                self.assertEqual(store["Farfar"]["buttons"][0]["value"], 1)

    def test_capture_and_apply_profile_coerces_float_led_colors_and_clears_dirty(self):
        """Ensure float LED colors (from Gdk.RGBA * 255.0) are coerced to ints and
        activate_target clears profile._dirty after committing."""
        from cheddar import autopilot_profiles

        prof0 = self._make_profile(0, active_res=0, is_active=True)
        prof1 = self._make_profile(1, active_res=0, is_active=False)
        prof2 = self._make_profile(2, active_res=0, is_active=False)
        prof2._leds = [MockRatbagdLed(0, mode=RatbagdLed.Mode.ON, color=(87.4, 227.2, 136.8), brightness=199.6)]
        dev = self._make_device([prof0, prof1, prof2])

        captured = autopilot_profiles.capture_profile(prof2)
        self.assertEqual(captured["leds"][0]["color"], [87, 227, 137])
        self.assertEqual(captured["leds"][0]["brightness"], 200)

        with tempfile.TemporaryDirectory() as tmpdir:
            patches = self._patched_state(tmpdir)
            for p in patches:
                p.start()
            try:
                autopilot_profiles.save_store({"TestFloatLed": {
                    "version": 1,
                    "report_rate": 1000,
                    "resolutions": [],
                    "buttons": [{"index": 0, "type": 1, "value": 5}],
                    "leds": [{"index": 0, "mode": 1, "color": [53.0, 132.0, 228.0], "effect_duration": 0.0, "brightness": 100.0}],
                }})
                autopilot_profiles.activate_target(dev, "sw:TestFloatLed", {})
                self.assertEqual(prof2.leds[0].color, (53, 132, 228))
                self.assertTrue( all(isinstance(c, int) for c in prof2.leds[0].color) )
                self.assertEqual(prof2.buttons[0].mapping, 5)
                self.assertFalse(getattr(prof2, "_dirty", False))
            finally:
                for p in patches:
                    p.stop()

    def test_apply_profile_refreshes_from_dbus_and_handles_none_led_color(self):
        """apply_profile must refresh live D-Bus caches before diffing and not crash if led.color is None."""
        prof = self._make_profile(2, active_res=0, is_active=True)
        prof._buttons[0].mapping = 1
        prof._leds = [MockRatbagdLed(0, mode=RatbagdLed.Mode.ON, color=(0, 0, 0), brightness=0, duration=0)]
        prof._leds[0]._color = None

        refreshed = {"called": False}

        def _fake_refresh():
            refreshed["called"] = True
            # Simulate live ratbagd having a different button mapping than the stale cache.
            prof._buttons[0].mapping = 2

        prof.refresh_from_dbus = _fake_refresh

        data = {
            "version": 1,
            "report_rate": 1000,
            "resolutions": [],
            "buttons": [{"index": 0, "type": 1, "value": 1}],
            "leds": [{"index": 0, "mode": 1, "color": [255, 120, 0], "effect_duration": 0, "brightness": 0}],
        }
        apply_profile(data, prof)

        self.assertTrue(refreshed["called"])
        # Because refresh updated cached mapping to 2, differential write must set it back to 1.
        self.assertEqual(prof._buttons[0].mapping, 1)
        self.assertEqual(prof._leds[0].color, (255, 120, 0))

    def test_editing_overwatch_then_switching_to_deadlock_keeps_profiles_isolated(self):
        """Regression test: editing Overwatch, applying, then switching to DeadLock and editing it
        must keep both profiles completely isolated without cross-contamination."""
        self._ensure_gresource_registered()
        from cheddar.mouseperspective import MousePerspective, UserProfileRow
        from cheddar import autopilot_config

        prof0 = self._make_profile(0, active_res=0, is_active=False)
        prof1 = self._make_profile(1, active_res=0, is_active=False)
        prof2 = self._make_profile(2, active_res=0, is_active=True)
        prof2._leds = [MockRatbagdLed(0, mode=RatbagdLed.Mode.ON, color=(255, 255, 255), brightness=0, duration=0)]
        dev = self._make_device([prof0, prof1, prof2])

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_file = os.path.join(tmpdir, "config.json")
            store_file = os.path.join(tmpdir, "profiles.json")
            state_file = os.path.join(tmpdir, "state.json")
            with patch("cheddar.autopilot_config._CONFIG_FILE", cfg_file), \
                 patch("cheddar.autopilotpage.is_daemon_service_active", return_value=False), \
                 patch("cheddar.autopilotpage.autostart.is_autostart_enabled", return_value=False), \
                 patch("cheddar.autopilot_profiles._STORE_FILE", store_file), \
                 patch("cheddar.autopilot_profiles._STATE_FILE", state_file), \
                 patch("cheddar.autopilot_profiles._STORE_DIR", tmpdir):

                ow_data = capture_profile(prof2)
                ow_data["buttons"][1] = {"index": 1, "type": 4, "value": [[1, 18], [2, 18]]}
                ow_data["leds"] = [{"index": 0, "mode": 1, "color": [255, 120, 0], "effect_duration": 0, "brightness": 0}]

                dl_data = capture_profile(prof2)
                dl_data["buttons"][1] = {"index": 1, "type": 4, "value": [[1, 29], [1, 0], [2, 0], [2, 29]]}
                dl_data["leds"] = [{"index": 0, "mode": 1, "color": [87, 227, 137], "effect_duration": 0, "brightness": 0}]

                save_store({"Overwatch": ow_data, "DeadLock": dl_data})
                autopilot_config.save({"enabled": False, "rules": {}})

                mp = MousePerspective()
                try:
                    mp.set_device(dev)

                    rows = {
                        r.sw_name: r
                        for r in list(__import__('cheddar.util.gobject', fromlist=['iter_children']).iter_children(mp.listbox_profiles))
                        if isinstance(r, UserProfileRow)
                    }
                    # Activate Overwatch, edit button 0 -> 7, hit Apply
                    mp._on_profile_row_activated(mp.listbox_profiles, rows["Overwatch"])
                    self.assertEqual(mp._editing_sw_profile, "Overwatch")
                    dev.active_profile.buttons[0].mapping = 7
                    mp._on_save_button_clicked(None)

                    # Switch to DeadLock, verify DeadLock loaded cleanly, edit button 0 -> 8, hit Apply
                    mp._on_profile_row_activated(mp.listbox_profiles, rows["DeadLock"])
                    self.assertEqual(mp._editing_sw_profile, "DeadLock")
                    self.assertEqual(dev.active_profile.leds[0].color, (87, 227, 137))
                    self.assertEqual(
                        [list(k) for k in dev.active_profile.buttons[1].macro.keys],
                        [[1, 29], [1, 0], [2, 0], [2, 29]],
                    )
                    dev.active_profile.buttons[0].mapping = 8
                    mp._on_save_button_clicked(None)

                    store = load_store()
                    self.assertEqual(store["Overwatch"]["buttons"][0]["value"], 7)
                    self.assertEqual(store["Overwatch"]["buttons"][1]["value"], [[1, 18], [2, 18]])
                    self.assertEqual(store["Overwatch"]["leds"][0]["color"], [255, 120, 0])

                    self.assertEqual(store["DeadLock"]["buttons"][0]["value"], 8)
                    self.assertEqual(
                        store["DeadLock"]["buttons"][1]["value"],
                        [[1, 29], [1, 0], [2, 0], [2, 29]],
                    )
                    self.assertEqual(store["DeadLock"]["leds"][0]["color"], [87, 227, 137])
                finally:
                    mp.shutdown()

    def test_save_button_saves_to_editing_sw_profile_even_if_state_file_changed_externally(self):
        """Applying edits must save under _editing_sw_profile even if autopilot_state.json changed."""
        self._ensure_gresource_registered()
        from cheddar.mouseperspective import MousePerspective, UserProfileRow
        from cheddar import autopilot_config

        prof0 = self._make_profile(0, active_res=0, is_active=False)
        prof1 = self._make_profile(1, active_res=0, is_active=False)
        prof2 = self._make_profile(2, active_res=0, is_active=True)
        prof2._leds = [MockRatbagdLed(0, mode=RatbagdLed.Mode.ON, color=(255, 255, 255), brightness=0, duration=0)]
        dev = self._make_device([prof0, prof1, prof2])

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_file = os.path.join(tmpdir, "config.json")
            store_file = os.path.join(tmpdir, "profiles.json")
            state_file = os.path.join(tmpdir, "state.json")
            with patch("cheddar.autopilot_config._CONFIG_FILE", cfg_file), \
                 patch("cheddar.autopilotpage.is_daemon_service_active", return_value=False), \
                 patch("cheddar.autopilotpage.autostart.is_autostart_enabled", return_value=False), \
                 patch("cheddar.autopilot_profiles._STORE_FILE", store_file), \
                 patch("cheddar.autopilot_profiles._STATE_FILE", state_file), \
                 patch("cheddar.autopilot_profiles._STORE_DIR", tmpdir):

                base = capture_profile(prof2)
                save_store({"Overwatch": base, "DeadLock": capture_profile(prof2)})
                autopilot_config.save({"enabled": False, "rules": {}})

                mp = MousePerspective()
                try:
                    mp.set_device(dev)
                    rows = {
                        r.sw_name: r
                        for r in list(__import__('cheddar.util.gobject', fromlist=['iter_children']).iter_children(mp.listbox_profiles))
                        if isinstance(r, UserProfileRow)
                    }
                    mp._on_profile_row_activated(mp.listbox_profiles, rows["Overwatch"])
                    dev.active_profile.buttons[0].mapping = 4

                    # Simulate external daemon rewriting state file to DeadLock
                    autopilot_profiles._set_active_user_profile("DeadLock")
                    mp._on_save_button_clicked(None)

                    store = load_store()
                    self.assertEqual(store["Overwatch"]["buttons"][0]["value"], 4)
                    self.assertEqual(store["DeadLock"]["buttons"][0]["value"], base["buttons"][0]["value"])
                    self.assertEqual(autopilot_profiles.active_user_profile(), "Overwatch")
                finally:
                    mp.shutdown()

    def test_led_dialog_uses_exclusive_modes_and_shared_controls(self):
        """All LED modes share color, brightness and duration controls."""
        self._ensure_gresource_registered()
        from cheddar.leddialog import LedDialog

        led = MockRatbagdLed(
            0,
            mode=RatbagdLed.Mode.BREATHING,
            color=(10, 20, 30),
            brightness=140,
            duration=1500,
        )
        dialog = LedDialog(led)
        try:
            self.assertEqual(dialog.mode, RatbagdLed.Mode.BREATHING)
            self.assertEqual(dialog.color, (10, 20, 30))
            self.assertEqual(dialog.brightness, 140)
            self.assertEqual(dialog.effect_duration, 1500)

            for name, mode, has_duration, is_off in (
                ("solid", RatbagdLed.Mode.ON, False, False),
                ("cycle", RatbagdLed.Mode.CYCLE, True, False),
                ("breathing", RatbagdLed.Mode.BREATHING, True, False),
                ("off", RatbagdLed.Mode.OFF, False, True),
            ):
                dialog.mode_group.set_active_name(name)
                self.assertEqual(dialog.mode, mode)
                self.assertEqual(dialog.duration_row.get_visible(), has_duration)
                self.assertEqual(
                    dialog.stack.get_visible_child_name(),
                    "off" if is_off else "controls",
                )
        finally:
            dialog.close()

    def test_buttons_page_embeds_compact_resolutions_panel(self):
        """ButtonsPage owns the compact resolutions panel; no separate tab."""
        self._ensure_gresource_registered()
        from cheddar.buttonspage import ButtonsPage
        from cheddar.resolutionspage import ResolutionsPage
        from cheddar.util.gobject import iter_children

        prof = self._make_profile(0, active_res=0, is_active=True)
        dev = self._make_device([prof])
        page = ButtonsPage(dev, prof)
        try:
            self.assertTrue(page.resolutions_box.get_visible())
            panels = list(iter_children(page.resolutions_box))
            self.assertEqual(len(panels), 1)
            self.assertIsInstance(panels[0], ResolutionsPage)
            rows = list(iter_children(panels[0].stages_box))
            self.assertEqual(len(rows), len(prof.resolutions))
            self.assertEqual([row.get_label() for row in rows], ["800", "1600", "3200"])
            self.assertIn("suggested-action", rows[0].get_css_classes())
            self.assertNotIn("suggested-action", rows[1].get_css_classes())

            rows[1].dpi_entry.set_text("3200")
            rows[1]._on_dpi_entry_activate(rows[1].dpi_entry)
            self.assertEqual(prof.resolutions[1].resolution, (3200,))
            self.assertEqual(rows[1].get_label(), "3200")

            rows[1].active_button.emit("clicked")
            self.assertTrue(prof.resolutions[1].is_active)
            self.assertTrue(dev.committed)
            self.assertIn("suggested-action", rows[1].get_css_classes())
            self.assertNotIn("suggested-action", rows[0].get_css_classes())
        finally:
            page.unparent()

    def test_buttons_page_locks_persist_for_software_profile(self):
        """Per-profile section locks are shown for software profiles and saved."""
        self._ensure_gresource_registered()
        from cheddar.buttonspage import ButtonsPage
        from cheddar import autopilot_profiles as ap_mod

        prof = self._make_profile(0, active_res=0, is_active=True)
        prof._leds = [
            MockRatbagdLed(
                0, mode=RatbagdLed.Mode.ON, color=(1, 2, 3), brightness=100
            )
        ]
        dev = self._make_device([prof])
        with tempfile.TemporaryDirectory() as tmpdir:
            patches = self._patched_state(tmpdir)
            for patcher in patches:
                patcher.start()
            try:
                ap_mod.save_store({"Game": ap_mod.capture_profile(prof)})
                ap_mod.set_profile_lock("Game", "buttons", True)
                page = ButtonsPage(dev, prof, sw_profile_name="Game")
                try:
                    self.assertTrue(page.locks_box.get_visible())
                    self.assertTrue(page.btn_lock_buttons.get_active())
                    self.assertFalse(page.btn_lock_dpi.get_active())
                    page.btn_lock_dpi.set_active(True)
                    self.assertEqual(
                        ap_mod.get_profile_locks("Game"),
                        {"buttons": True, "dpi": True},
                    )
                    page.btn_lock_buttons.set_active(False)
                    self.assertEqual(
                        ap_mod.get_profile_locks("Game"), {"dpi": True}
                    )
                finally:
                    page.unparent()
                # Without a software profile context locks stay hidden.
                plain = ButtonsPage(dev, prof)
                try:
                    self.assertFalse(plain.locks_box.get_visible())
                finally:
                    plain.unparent()
            finally:
                for patcher in patches:
                    patcher.stop()

    def test_mouse_setup_has_no_separate_resolutions_page(self):
        """Config stack exposes buttons, leds and advanced without resolutions."""
        self._ensure_gresource_registered()
        from cheddar.mouseperspective import MousePerspective
        from cheddar.resolutionspage import ResolutionsPage
        from cheddar.util.gobject import iter_children

        with tempfile.TemporaryDirectory() as tmpdir:
            patches = list(self._patched_state(tmpdir)) + [
                patch("cheddar.autopilotpage.is_daemon_service_active", return_value=False),
                patch("cheddar.autopilotpage.autostart.is_autostart_enabled", return_value=False),
            ]
            for p in patches:
                p.start()
            mp = MousePerspective()
            try:
                prof = self._make_profile(
                    0, active_res=0, is_active=True
                )
                mp.set_device(self._make_device([prof]))
                names = [page.get_name() for page in mp.config_stack.get_pages()]
                self.assertIn("buttons", names)
                self.assertNotIn("resolutions", names)
                buttons = mp.config_stack.get_child_by_name("buttons")
                panels = list(iter_children(buttons.resolutions_box))
                self.assertEqual(len(panels), 1)
                self.assertIsInstance(panels[0], ResolutionsPage)
            finally:
                mp.shutdown()
                for p in patches:
                    p.stop()

    def test_dpi_entry_unsupported_value_snaps_entry_and_scale(self):
        """Typing an unsupported DPI must snap both entry and scale to the closest stage."""
        self._ensure_gresource_registered()
        from cheddar.resolutionrow import ResolutionRow

        resolution = MockRatbagdResolution(
            0, (400,), is_active=False, resolutions=[400, 800, 1600, 3200]
        )
        row = ResolutionRow(resolution, None)
        row.dpi_entry.set_text("1200")
        row._on_dpi_entry_activate(row.dpi_entry)

        self.assertEqual(resolution.resolution, (800,))
        self.assertEqual(row.dpi_entry.get_text(), "800")
        self.assertEqual(int(row.scale.get_value()), 800)
        self.assertEqual(row.get_label(), "800")

    def test_button_dialog_respects_action_capabilities(self):
        """Unsupported mapping types must be disabled in ButtonDialog."""
        self._ensure_gresource_registered()
        from cheddar.buttondialog import ButtonDialog, ButtonRow

        button = MockRatbagdButton(2, RatbagdButton.ActionType.BUTTON, 1)
        button._action_types = [
            RatbagdButton.ActionType.NONE,
            RatbagdButton.ActionType.BUTTON,
        ]
        dialog = ButtonDialog(button, [button], RatbagDeviceType.MOUSE)
        try:
            self.assertFalse(dialog.row_keystroke.get_sensitive())
            rows = []
            child = dialog.listbox.get_first_child()
            while child is not None:
                if isinstance(child, ButtonRow):
                    rows.append(child)
                child = child.get_next_sibling()
            button_rows = [r for r in rows if r._action_type == RatbagdButton.ActionType.BUTTON]
            special_rows = [r for r in rows if r._action_type == RatbagdButton.ActionType.SPECIAL]
            disable_rows = [r for r in rows if r._action_type == RatbagdButton.ActionType.NONE]
            self.assertTrue(button_rows)
            self.assertTrue(special_rows)
            self.assertTrue(disable_rows)
            self.assertTrue(all(r.get_sensitive() for r in button_rows))
            self.assertTrue(all(not r.get_sensitive() for r in special_rows))
            self.assertTrue(disable_rows[0].get_sensitive())
        finally:
            dialog.force_close()

    def test_button_dialog_standalone_modifier_stays_normalized_macro(self):
        """Left Shift must be stored as a normalized MACRO even if KEY is supported."""
        self._ensure_gresource_registered()
        from cheddar.buttondialog import ButtonDialog

        button = MockRatbagdButton(2, RatbagdButton.ActionType.BUTTON, 1)
        self.assertIn(RatbagdButton.ActionType.KEY, button.action_types)
        dialog = ButtonDialog(button, [button], RatbagDeviceType.MOUSE)
        try:
            macro = dialog._current_macro
            macro.append(RatbagdButton.Macro.KEY_PRESS, 42)
            macro.append(RatbagdButton.Macro.KEY_RELEASE, 42)
            macro.accept()

            self.assertEqual(dialog.action_type, RatbagdButton.ActionType.MACRO)
            self.assertEqual(
                dialog.mapping.keys,
                [(1, 42), (1, 0), (2, 0), (2, 42)],
            )
        finally:
            dialog.force_close()

    def test_button_dialog_plain_key_still_collapses_to_key(self):
        """A regular key tap still uses KEY when the button supports it."""
        self._ensure_gresource_registered()
        from cheddar.buttondialog import ButtonDialog

        button = MockRatbagdButton(2, RatbagdButton.ActionType.BUTTON, 1)
        dialog = ButtonDialog(button, [button], RatbagDeviceType.MOUSE)
        try:
            macro = dialog._current_macro
            macro.append(RatbagdButton.Macro.KEY_PRESS, 18)
            macro.append(RatbagdButton.Macro.KEY_RELEASE, 18)
            macro.accept()
            self.assertEqual(dialog.action_type, RatbagdButton.ActionType.KEY)
            self.assertEqual(dialog.mapping, 18)
        finally:
            dialog.force_close()

    def test_button_dialog_exposes_gshift_second_mode(self):
        """G600 G-Shift (SECOND_MODE) must be selectable and applied as SPECIAL."""
        self._ensure_gresource_registered()
        from cheddar.buttondialog import ButtonDialog, ButtonRow

        button = MockRatbagdButton(5, RatbagdButton.ActionType.MACRO, None)
        dialog = ButtonDialog(button, [button], RatbagDeviceType.MOUSE)
        try:
            row = None
            child = dialog.listbox.get_first_child()
            while child is not None:
                if (
                    isinstance(child, ButtonRow)
                    and child._value == RatbagdButton.ActionSpecial.SECOND_MODE
                ):
                    row = child
                    break
                child = child.get_next_sibling()
            self.assertIsNotNone(row)
            dialog._on_row_activated(dialog.listbox, row)
            self.assertEqual(dialog.action_type, RatbagdButton.ActionType.SPECIAL)
            self.assertEqual(dialog.mapping, RatbagdButton.ActionSpecial.SECOND_MODE)
        finally:
            dialog.force_close()

    def test_g600_gshift_layer_buttons_are_exposed_on_buttons_page(self):
        """G600's 20 G-Shift buttons must be usable; phantom button 20 hidden."""
        self._ensure_gresource_registered()
        from cheddar.buttonspage import ButtonsPage

        buttons = [
            MockRatbagdButton(i, RatbagdButton.ActionType.BUTTON, (i % 5) + 1)
            for i in range(41)
        ]
        profile = MockRatbagdProfile(
            0,
            resolutions=[],
            buttons=buttons,
            leds=[],
            is_active=True,
        )
        device = MockRatbagdDevice(
            "g600_layers", "Logitech G600", "usb:046d:c24a:0", [profile]
        )
        page = ButtonsPage(device, profile)
        try:
            self.assertTrue(page.layer_box.get_visible())
            self.assertEqual(len(page._normal_widgets), 20)
            self.assertEqual(len(page._gshift_widgets), 20)
            self.assertEqual(
                set(page._option_buttons),
                set(range(41)) - {20},
            )
            self.assertTrue(all(w.get_visible() for w in page._normal_widgets))
            self.assertTrue(all(not w.get_visible() for w in page._gshift_widgets))

            page.layer_group.set_active_name("gshift")
            self.assertTrue(all(not w.get_visible() for w in page._normal_widgets))
            self.assertTrue(all(w.get_visible() for w in page._gshift_widgets))

            gshift_button = profile.buttons[21]
            before = page._option_buttons[21].label.get_text()
            gshift_button.mapping = 4
            self.assertNotEqual(page._option_buttons[21].label.get_text(), before)

            page.layer_group.set_active_name("normal")
            self.assertTrue(all(w.get_visible() for w in page._normal_widgets))
            self.assertTrue(all(not w.get_visible() for w in page._gshift_widgets))
        finally:
            page.unparent()

    def test_profile_cycle_special_propagates_by_button_index(self):
        """Profile-cycle specials must update the same button index on sibling profiles."""
        self._ensure_gresource_registered()
        from types import SimpleNamespace
        from cheddar.buttonspage import ButtonsPage

        def make_profile(active):
            buttons = [
                MockRatbagdButton(1, RatbagdButton.ActionType.BUTTON, 2),
                MockRatbagdButton(0, RatbagdButton.ActionType.BUTTON, 1),
            ]
            return MockRatbagdProfile(
                0 if active else 1,
                resolutions=[],
                buttons=buttons,
                leds=[],
                is_active=active,
            )

        profile = make_profile(True)
        other = make_profile(False)
        device = MockRatbagdDevice(
            "cycle_test", "Test Mouse", "usb:046d:0000:0", [profile, other]
        )
        page = ButtonsPage(device, profile)
        try:
            target_button = next(
                b for b in profile.buttons if b.index == 0
            )
            dialog = SimpleNamespace(
                action_type=RatbagdButton.ActionType.SPECIAL,
                mapping=RatbagdButton.ActionSpecial.PROFILE_CYCLE_UP,
                close=lambda: None,
            )
            page._on_dialog_response(dialog, Gtk.ResponseType.APPLY, target_button)

            self.assertEqual(
                target_button.special,
                RatbagdButton.ActionSpecial.PROFILE_CYCLE_UP,
            )
            other_button = next(b for b in other.buttons if b.index == 0)
            wrong_button = next(b for b in other.buttons if b.index == 1)
            self.assertEqual(
                other_button.special,
                RatbagdButton.ActionSpecial.PROFILE_CYCLE_UP,
            )
            self.assertNotEqual(
                wrong_button.special,
                RatbagdButton.ActionSpecial.PROFILE_CYCLE_UP,
            )
        finally:
            page.unparent()

    def test_button_dialog_keystroke_action_is_separate_from_mapping_list(self):
        """The custom keystroke action is its own prominent button, not a list row."""
        self._ensure_gresource_registered()
        from cheddar.buttondialog import ButtonDialog

        prof = self._make_profile(0, active_res=0, is_active=True)
        dialog = ButtonDialog(prof.buttons[2], prof.buttons, RatbagDeviceType.MOUSE)
        try:
            self.assertIsInstance(dialog.row_keystroke, Gtk.Button)
            self.assertIsNotNone(dialog.row_keystroke.get_parent())
            self.assertNotIn("boxed-list", dialog.row_keystroke.get_css_classes())
            self.assertIn("card", dialog.row_keystroke.get_css_classes())
            children = []
            c = dialog.listbox.get_first_child()
            while c is not None:
                children.append(c)
                c = c.get_next_sibling()
            self.assertGreater(len(children), 1)
            self.assertNotIn(dialog.row_keystroke, children)
            dialog.listbox.invalidate_headers()
            dialog._listbox_header_func(children[0], None)
            self.assertIsNotNone(children[0].get_header())
            other_section = next(
                (c for c in children[1:] if c._section != children[0]._section),
                None,
            )
            if other_section is not None:
                dialog._listbox_header_func(other_section, children[0])
                self.assertIsNotNone(other_section.get_header())
        finally:
            dialog.close()


if __name__ == "__main__":
    unittest.main()

