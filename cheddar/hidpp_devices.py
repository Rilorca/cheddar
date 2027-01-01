# SPDX-License-Identifier: GPL-2.0-or-later
#
# GObject device layer for Logitech HID++ 2.0 mice that ratbagd does not
# expose. It follows the same property/signal shape as cheddar.ratbagd so the
# GTK pages, software profiles, locks and AutoPilot can treat both backends
# uniformly.

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, GObject  # noqa: E402

from . import hidpp  # noqa: E402
from .ratbagd import (  # noqa: E402
    RatbagCapabilityError,
    RatbagDeviceType,
    RatbagError,
    RatbagSystemError,
    Ratbagd,
    RatbagdButton,
    RatbagdIncompatibleError,
    RatbagdLed,
    RatbagdMacro,
    RatbagdProfile,
    RatbagdResolution,
    RatbagdUnavailableError,
)

logger = logging.getLogger("cheddar.hidpp")


class HidppResolution(GObject.Object):
    CAP_SEPARATE_XY_RESOLUTION = RatbagdResolution.CAP_SEPARATE_XY_RESOLUTION
    CAP_DISABLE = RatbagdResolution.CAP_DISABLE

    def __init__(self, dpi: hidpp.DpiState) -> None:
        super().__init__()
        self._dpi = dpi
        self._resolution = (int(dpi.current),)
        self._active = True
        self._default = True
        self._disabled = False
        self._profile: Optional["HidppProfile"] = None
        self._supported = dpi.supported_values()

    @GObject.Property
    def index(self) -> int:
        return 0

    @GObject.Property
    def capabilities(self):
        # Live HID++ sensors do not expose per-stage disable controls reliably;
        # leave disabling hidden rather than pretending it works.
        return []

    @GObject.Property
    def resolution(self):
        return self._resolution

    @resolution.setter
    def resolution(self, value):
        val = tuple(int(round(v)) for v in value)
        if len(val) != 1:
            val = (val[0],)
        target = hidpp.snap_dpi(self._dpi, val[0])
        new_val = (int(target),)
        if new_val != self._resolution:
            self._resolution = new_val
            self.notify("resolution")

    @GObject.Property
    def resolutions(self):
        return list(self._supported)

    @GObject.Property
    def is_active(self) -> bool:
        return self._active

    @GObject.Property
    def is_default(self) -> bool:
        return self._default

    @GObject.Property
    def is_disabled(self) -> bool:
        return self._disabled

    def set_active(self):
        self._active = True
        self.notify("is-active")
        return 0

    def set_default(self):
        self._default = True
        self.notify("is-default")
        return 0

    def set_disabled(self, disabled: bool):
        logger.warning("HID++ live resolution cannot be disabled; ignoring request")


class HidppButton(GObject.Object):
    ActionType = RatbagdButton.ActionType
    ActionSpecial = RatbagdButton.ActionSpecial
    BUTTON_DESCRIPTION = RatbagdButton.BUTTON_DESCRIPTION
    SPECIAL_DESCRIPTION = RatbagdButton.SPECIAL_DESCRIPTION

    def __init__(self, index: int, mapping: Optional[int]) -> None:
        super().__init__()
        self._index = index
        self._mapping_value = int(mapping) if mapping else None
        self._action_types = [
            int(RatbagdButton.ActionType.NONE),
            int(RatbagdButton.ActionType.BUTTON),
        ]

    @GObject.Property
    def index(self) -> int:
        return self._index

    @GObject.Property
    def action_types(self):
        return list(self._action_types)

    @GObject.Property
    def action_type(self):
        if self._mapping_value is None:
            return RatbagdButton.ActionType.NONE
        return RatbagdButton.ActionType.BUTTON

    @GObject.Property
    def mapping(self):
        return self._mapping_value

    @mapping.setter
    def mapping(self, value: int):
        val = int(value)
        if val <= 0 or val > 16:
            logger.warning("HID++ button target %s is outside 1..16; ignoring", val)
            return
        if self._mapping_value != val:
            self._mapping_value = val
            self.notify("action-type")

    @GObject.Property
    def disabled(self) -> bool:
        return self._mapping_value is None

    def disable(self):
        if self._mapping_value is not None:
            self._mapping_value = None
            self.notify("action-type")

    @GObject.Property
    def macro(self):
        return None

    @macro.setter
    def macro(self, macro):
        logger.warning("HID++ live buttons do not support macros; ignoring mapping")

    @GObject.Property
    def special(self):
        return None

    @special.setter
    def special(self, special):
        logger.warning("HID++ live buttons do not support special actions; ignoring mapping")

    @GObject.Property
    def key(self):
        return None

    @key.setter
    def key(self, key):
        logger.warning("HID++ live buttons do not support key mappings; ignoring mapping")


class HidppLed(GObject.Object):
    Mode = RatbagdLed.Mode
    ColorDepth = RatbagdLed.ColorDepth
    LED_DESCRIPTION = RatbagdLed.LED_DESCRIPTION

    def __init__(self, zone: hidpp.ZoneInfo) -> None:
        super().__init__()
        self._zone = zone
        effects = set(zone.effects)
        modes = []
        if hidpp.EFFECT_OFF in effects:
            modes.append(int(RatbagdLed.Mode.OFF))
        if hidpp.EFFECT_FIXED in effects:
            modes.append(int(RatbagdLed.Mode.ON))
        if hidpp.EFFECT_CYCLE in effects:
            modes.append(int(RatbagdLed.Mode.CYCLE))
        if hidpp.EFFECT_BREATHING in effects:
            modes.append(int(RatbagdLed.Mode.BREATHING))
        if not modes:
            modes = [int(RatbagdLed.Mode.ON)]
        self._modes = modes
        self._mode = (
            RatbagdLed.Mode.ON
            if int(RatbagdLed.Mode.ON) in modes
            else RatbagdLed.Mode(modes[0])
        )
        self._color = (0, 180, 255)
        self._brightness = 255
        self._effect_duration = 1000

    @GObject.Property
    def index(self) -> int:
        return self._zone.index

    @GObject.Property
    def mode(self):
        return self._mode

    @mode.setter
    def mode(self, mode):
        mode = RatbagdLed.Mode(int(mode))
        if int(mode) not in self._modes:
            raise RatbagCapabilityError("HID++ lighting zone does not support this mode")
        if mode != self._mode:
            self._mode = mode
            self.notify("mode")

    @GObject.Property
    def modes(self):
        return list(self._modes)

    @GObject.Property
    def color(self):
        return self._color

    @color.setter
    def color(self, color):
        color = tuple(max(0, min(255, int(round(c)))) for c in color)
        if len(color) != 3:
            raise RatbagCapabilityError("color must be RGB")
        if color != self._color:
            self._color = color
            self.notify("color")

    @GObject.Property
    def colordepth(self):
        if not hidpp.EFFECT_FIXED in self._zone.effects:
            return RatbagdLed.ColorDepth.MONOCHROME
        return RatbagdLed.ColorDepth.RGB_888

    @GObject.Property
    def effect_duration(self) -> int:
        return self._effect_duration

    @effect_duration.setter
    def effect_duration(self, duration):
        duration = max(0, min(10000, int(round(duration))))
        if duration != self._effect_duration:
            self._effect_duration = duration
            self.notify("effect-duration")

    @GObject.Property
    def brightness(self) -> int:
        return self._brightness

    @brightness.setter
    def brightness(self, brightness):
        brightness = max(0, min(255, int(round(brightness))))
        if brightness != self._brightness:
            self._brightness = brightness
            self.notify("brightness")


class HidppProfile(GObject.Object):
    CAP_WRITABLE_NAME = RatbagdProfile.CAP_WRITABLE_NAME
    CAP_SET_DEFAULT = RatbagdProfile.CAP_SET_DEFAULT
    CAP_DISABLE = RatbagdProfile.CAP_DISABLE

    def __init__(self, info: hidpp.DeviceInfo) -> None:
        super().__init__()
        self._info = info
        self._name = "Profile 0"
        self._index = 0
        self._active = True
        self._dirty = False
        self._disabled = False
        self._device: Optional["HidppDevice"] = None
        self._resolutions = [HidppResolution(info.dpi)] if info.dpi is not None else []
        count = max(0, min(info.button_count, hidpp.FALLBACK_BUTTON_LIMIT))
        self._buttons = []
        for i in range(count):
            raw = info.remapping[i] if i < len(info.remapping) else (i + 1)
            mapping = raw if raw > 0 else None
            button = HidppButton(i, mapping)
            self._buttons.append(button)
            button.connect("notify", self._on_child_notify)
        self._leds = [HidppLed(z) for z in info.zones[: hidpp.FALLBACK_LED_LIMIT]]
        for res in self._resolutions:
            res._profile = self
            res.connect("notify", self._on_child_notify)
        for led in self._leds:
            led.connect("notify", self._on_child_notify)
        rate = info.report_rate
        self._report_rate = int(rate.current_hz) if rate else 0
        self._report_rates = list(rate.available_hz) if rate else []

    def _on_child_notify(self, *_args) -> None:
        if not self._dirty:
            self._dirty = True
            self.notify("dirty")

    @GObject.Property
    def capabilities(self):
        return [RatbagdProfile.CAP_WRITABLE_NAME]

    @GObject.Property
    def name(self) -> str:
        return self._name

    @name.setter
    def name(self, value: str):
        if value != self._name:
            self._name = str(value)
            self.notify("name")

    @GObject.Property
    def index(self) -> int:
        return self._index

    @GObject.Property
    def dirty(self) -> bool:
        return self._dirty

    @GObject.Property
    def disabled(self) -> bool:
        return self._disabled

    @disabled.setter
    def disabled(self, disabled: bool):
        self._disabled = bool(disabled)
        self.notify("disabled")

    @GObject.Property
    def report_rate(self) -> int:
        return self._report_rate

    @report_rate.setter
    def report_rate(self, rate: int):
        rate = int(rate)
        if rate != self._report_rate:
            self._report_rate = rate
            self.notify("report-rate")
            self._on_child_notify()

    @GObject.Property
    def report_rates(self):
        return list(self._report_rates)

    @GObject.Property
    def angle_snapping(self) -> int:
        return -1

    @angle_snapping.setter
    def angle_snapping(self, value):
        logger.warning("HID++ live profile has no angle snapping; ignoring request")

    @GObject.Property
    def debounce(self) -> int:
        return 0

    @debounce.setter
    def debounce(self, value):
        logger.warning("HID++ live profile has no debounce control; ignoring request")

    @GObject.Property
    def debounces(self):
        return []

    @GObject.Property
    def resolutions(self):
        return self._resolutions

    @GObject.Property
    def active_resolution(self):
        return self._resolutions[0] if self._resolutions else None

    @GObject.Property
    def buttons(self):
        return self._buttons

    @GObject.Property
    def leds(self):
        return self._leds

    @GObject.Property
    def is_active(self) -> bool:
        return self._active

    def set_active(self):
        self._active = True
        self.notify("is-active")
        return 0

    def refresh_from_dbus(self) -> None:
        # The live state is cached in the proxy and updated after commit.
        return None

    def _fetch_live_dbus_property(self, name: str):
        mapping = {
            "ReportRate": "report_rate",
            "IsActive": "is_active",
            "IsDirty": "dirty",
            "Disabled": "disabled",
            "Name": "name",
        }
        attr = mapping.get(name)
        if attr:
            return getattr(self, attr, None)
        return None


class HidppDevice(GObject.Object):
    __gsignals__ = {
        "active-profile-changed": (
            GObject.SignalFlags.RUN_FIRST,
            None,
            (GObject.TYPE_PYOBJECT,),
        ),
        "resync": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self, info: hidpp.DeviceInfo) -> None:
        super().__init__()
        self._info = info
        self._id = "hidpp:" + info.id
        self._object_path = self._id
        self._profile = HidppProfile(info)
        self._profile._device = self
        self._profiles = [self._profile]
        self._profile.connect("notify::is-active", self._on_active_profile_changed)

    @GObject.Property
    def id(self) -> str:
        return self._id

    @id.setter
    def id(self, value: str):
        self._id = str(value)

    @GObject.Property
    def model(self) -> str:
        return self._info.model

    @GObject.Property
    def name(self) -> str:
        return self._info.name

    @GObject.Property
    def device_type(self):
        return RatbagDeviceType.MOUSE

    @GObject.Property
    def firmware_version(self) -> str:
        major, minor = self._info.protocol_version
        return f"HID++ {major}.{minor}"

    @GObject.Property
    def profiles(self):
        return self._profiles

    @GObject.Property
    def active_profile(self):
        return self._profile

    @GObject.Property
    def battery_percentage(self) -> Optional[int]:
        return self._info.battery.percentage if self._info.battery else None

    def _on_active_profile_changed(self, profile, _pspec) -> None:
        self.emit("active-profile-changed", profile)

    def refresh_state_from_dbus(self):
        return self._profile

    def commit(self):
        info = self._info
        profile = self._profile
        if not profile.dirty:
            return 0
        handle = None
        try:
            handle = hidpp.HidppHandle.open(
                info.path,
                info.vendor_id,
                info.product_id,
                info.device_index,
                timeout=hidpp.IO_TIMEOUT,
            )
            if profile.report_rates and profile.report_rate:
                try:
                    new_rate = hidpp.write_report_rate(handle, profile.report_rate)
                    profile._report_rate = new_rate
                except hidpp.HidppError:
                    logger.debug("HID++ report-rate write unsupported on %s", info.name)
            res = profile.active_resolution
            if res is not None and info.dpi is not None:
                new_dpi = hidpp.write_dpi(handle, res.resolution[0], info.dpi.sensor)
                res._resolution = (new_dpi,)
                info.dpi.current = new_dpi
            if profile.buttons:
                table = [0] * 16
                for i in range(len(profile.buttons)):
                    table[i] = i + 1
                for btn in profile.buttons:
                    if btn.action_type == RatbagdButton.ActionType.BUTTON and btn.mapping:
                        table[btn.index] = int(btn.mapping)
                    else:
                        table[btn.index] = 0
                try:
                    hidpp.write_remapping(handle, table)
                    info.remapping = table
                except hidpp.HidppError:
                    logger.debug("HID++ remapping write unsupported on %s", info.name)
            for led in profile.leds:
                mode = int(led.mode)
                try:
                    hidpp.write_lighting(
                        handle,
                        led.index,
                        mode,
                        tuple(led.color or (0, 0, 0)),
                        int(led.effect_duration or 0),
                        int(led.brightness or 0),
                        persist=False,
                    )
                except hidpp.HidppError as exc:
                    logger.warning("HID++ LED write failed on %s: %s", info.name, exc)
        except hidpp.HidppPermissionError as exc:
            raise RatbagSystemError(str(exc)) from exc
        except hidpp.HidppError as exc:
            raise RatbagSystemError(f"{info.name}: {exc}") from exc
        finally:
            if handle is not None:
                handle.close()
        profile._dirty = False
        profile.notify("dirty")
        return 0


class CompositeRatbagd(GObject.Object):
    """Combines ratbagd devices with direct HID++ devices.

    ratbagd always wins for devices it already recognizes; direct HID++ is a
    fallback for newer Logitech mice that the installed libratbag does not
    know. This avoids two backends fighting over the same hidraw node.
    """

    __gsignals__ = {
        "device-added": (GObject.SignalFlags.RUN_FIRST, None, (GObject.TYPE_PYOBJECT,)),
        "device-removed": (GObject.SignalFlags.RUN_FIRST, None, (GObject.TYPE_PYOBJECT,)),
        "daemon-disappeared": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self, api_version: int) -> None:
        super().__init__()
        self._api_version = api_version
        self._ratbag: Optional[Ratbagd] = None
        self._ratbag_error: Optional[Exception] = None
        self._hidpp_devices: List[HidppDevice] = []
        self._signature = None
        self._timer_id = 0
        try:
            self._ratbag = Ratbagd(api_version)
            self._ratbag.connect("device-added", self._on_ratbag_device_added)
            self._ratbag.connect("device-removed", self._on_ratbag_device_removed)
            self._ratbag.connect("daemon-disappeared", self._on_daemon_disappeared)
        except (RatbagdUnavailableError, RatbagdIncompatibleError) as exc:
            self._ratbag_error = exc
            logger.info("ratbagd unavailable for composite backend: %s", exc)
        self.scan_hidpp()
        self._timer_id = GLib.timeout_add_seconds(3, self._poll_hidpp)

    def close(self) -> None:
        if self._timer_id:
            GLib.source_remove(self._timer_id)
            self._timer_id = 0

    @GObject.Property
    def api_version(self):
        if self._ratbag is not None:
            try:
                return self._ratbag.api_version
            except Exception:
                pass
        return self._api_version

    @GObject.Property
    def devices(self):
        result = []
        if self._ratbag is not None:
            try:
                result.extend(self._ratbag.devices)
            except Exception:
                pass
        result.extend(self._hidpp_devices)
        return result

    def __getitem__(self, id):
        for device in self.devices:
            if getattr(device, "id", None) == id:
                return device
        return None

    def _ratbag_list(self):
        if self._ratbag is None:
            return []
        try:
            return list(self._ratbag.devices)
        except Exception:
            return []

    @staticmethod
    def _norm(value: str) -> str:
        return re.sub(r"[^a-z0-9]", "", (value or "").lower())

    def _is_shadowed(self, info: hidpp.DeviceInfo, ratbag_devices) -> bool:
        names = {self._norm(info.name), self._norm(info.model)}
        product_ids = {pid for pid in info.product_ids}
        for dev in ratbag_devices:
            for attr in ("name", "model"):
                value = getattr(dev, attr, "") or ""
                norm_value = self._norm(value)
                if norm_value and any(n and (n in norm_value or norm_value in n) for n in names):
                    return True
                match = re.search(r"usb:046d:([0-9a-fA-F]{4})", str(value))
                if match:
                    try:
                        pid = int(match.group(1), 16)
                    except ValueError:
                        pid = 0
                    if pid and (pid in product_ids or pid == info.product_id):
                        return True
        return False

    def _endpoint_signature(self):
        endpoints, unreadable = hidpp.list_logitech_hidraw()
        return tuple((e.path, e.product_id, e.vendor_interface) for e in endpoints), tuple(unreadable)

    def scan_hidpp(self):
        self._signature = self._endpoint_signature()
        handles, errors = hidpp.probe_handles(timeout=0.25)
        infos: List[hidpp.DeviceInfo] = []
        for handle in handles:
            try:
                infos.append(hidpp.probe_device(handle))
            except hidpp.HidppError as exc:
                logger.debug("HID++ probe failed for %s: %s", handle.path, exc)
            finally:
                handle.close()
        ratbag_devices = self._ratbag_list()
        wanted = [info for info in infos if not self._is_shadowed(info, ratbag_devices)]
        existing = {dev.id: dev for dev in self._hidpp_devices}
        new_devices: List[HidppDevice] = []
        for info in wanted:
            device_id = "hidpp:" + info.id
            if device_id in existing:
                device = existing.pop(device_id)
                device._info = info  # refresh snapshot, keep GObject identity
            else:
                device = HidppDevice(info)
                self.emit("device-added", device)
            new_devices.append(device)
        for removed in existing.values():
            self.emit("device-removed", removed)
        self._hidpp_devices = new_devices
        if errors and not infos:
            logger.debug("HID++ scan errors: %s", errors)
        return new_devices

    def _poll_hidpp(self) -> bool:
        try:
            if self._endpoint_signature() != self._signature:
                self.scan_hidpp()
        except Exception as exc:
            logger.debug("HID++ hotplug poll failed: %s", exc)
        return True

    def _on_ratbag_device_added(self, _manager, device) -> None:
        self.emit("device-added", device)
        self.scan_hidpp()

    def _on_ratbag_device_removed(self, _manager, device) -> None:
        self.emit("device-removed", device)
        self.scan_hidpp()

    def _on_daemon_disappeared(self, *_args) -> None:
        self._ratbag = None
        if not self._hidpp_devices:
            self.emit("daemon-disappeared")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()
