# SPDX-License-Identifier: GPL-2.0-or-later
#
# HID++ 2.0 transport and feature helpers for Logitech mice that are not
# handled by ratbagd. Protocol framing and feature logic are adapted from
# OpenGHub (MIT License, Copyright (c) 2026 Silvan Paul); see
# LICENSES/OpenGHub-MIT.txt. No Logitech assets or firmware are bundled.

import logging
import os
import select
import struct
import time
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

LOGITECH_VID = 0x046D

REPORT_ID_SHORT = 0x10
SHORT_LEN = 7
REPORT_ID_LONG = 0x11
LONG_LEN = 20
REPORT_ID_VERY_LONG = 0x12
VERY_LONG_LEN = 64

DEVICE_INDEX_WIRED = 0xFF
RECEIVER_CHILD_INDICES = (0x01, 0x02, 0x03, 0x04, 0x05, 0x06)
SOFTWARE_ID = 0x0A
ERROR_FEATURE_INDEX = 0xFF
ERROR_SUB_ID_V1 = 0x8F
IO_TIMEOUT = 0.7
EXCHANGE_DEADLINE = 1.2

# Product IDs that are receivers rather than a mouse themselves.
RECEIVER_PIDS = {
    0xC52B,
    0xC532,
    0xC534,
    0xC539,
    0xC53A,
    0xC53F,
    0xC541,
    0xC545,
    0xC547,
    0xC548,
    0xC52F,
}

# Curated names from OpenGHub's registry (MIT). Unknown devices still work and
# use the HID++ DeviceName feature instead.
KNOWN_DEVICES: Dict[int, str] = {
    0xC081: "G900 CHAOS SPECTRUM",
    0xC083: "G403 PRODIGY",
    0xC084: "G203 PRODIGY",
    0xC085: "G402 HYPERION FURY",
    0xC086: "G903 LIGHTSPEED",
    0xC087: "G703 LIGHTSPEED",
    0xC088: "PRO WIRELESS",
    0xC08B: "G502 HERO",
    0xC08D: "G502 LIGHTSPEED",
    0xC08F: "G403 HERO",
    0xC090: "G203 LIGHTSYNC",
    0xC092: "G102 LIGHTSYNC",
    0xC094: "PRO X SUPERLIGHT",
    0xC095: "G502 X PLUS",
    0xC097: "G502 X",
    0xC098: "G502 X LIGHTSPEED",
    0xC09B: "PRO X SUPERLIGHT 2",
    0x4074: "G305 LIGHTSPEED",
    0x4079: "PRO WIRELESS",
    0x407F: "G502 LIGHTSPEED",
    0x4082: "MX MASTER 3",
    0x4086: "G903 LIGHTSPEED",
    0x4093: "PRO X SUPERLIGHT",
    0x4099: "G502 X PLUS",
}

# HID++ 2.0 feature ids/functions used below.
FEATURE_ROOT = 0x0000
FEATURE_FEATURE_SET = 0x0001
FEATURE_DEVICE_INFO = 0x0003
FEATURE_DEVICE_NAME = 0x0005
FEATURE_BATTERY_UNIFIED = 0x1004
FEATURE_BATTERY_LEVEL = 0x1000
FEATURE_BATTERY_VOLTAGE = 0x1001
FEATURE_ADJUSTABLE_DPI = 0x2201
FEATURE_COLOR_LED = 0x8070
FEATURE_RGB_EFFECTS = 0x8071
FEATURE_REPORT_RATE = 0x8060
FEATURE_REPORT_RATE_EXT = 0x8061
FEATURE_ONBOARD_PROFILES = 0x8100
FEATURE_BUTTON_SPY = 0x8110

EXTENDED_RATES_HZ = (125, 250, 500, 1000, 2000, 4000, 8000)

# Cheddar/Ratbagd LED mode -> HID++ effect id.
EFFECT_OFF = 0x00
EFFECT_FIXED = 0x01
EFFECT_CYCLE = 0x03
EFFECT_BREATHING = 0x0A

ONBOARD_MODE_ONBOARD = 0x01
ONBOARD_MODE_HOST = 0x02

# HID++ ButtonSpy has 16 remapping entries; lighting APIs expose a small
# number of zones. Known devices use their full SVG layout; the generic
# fallback only has 8 buttons and 3 LEDs and MouseMap skips the rest.
MAX_BUTTONS = 16
MAX_LED_ZONES = 16


class HidppError(Exception):
    pass


class HidppTimeout(HidppError):
    pass


class HidppPermissionError(HidppError):
    pass


class HidppUnsupportedFeature(HidppError):
    def __init__(self, feature_id: int) -> None:
        super().__init__(f"device does not support feature {feature_id:#06x}")
        self.feature_id = feature_id


class HidppProtocolError(HidppError):
    def __init__(self, code: int) -> None:
        names = {
            0x00: "no error",
            0x01: "unknown",
            0x02: "invalid argument",
            0x03: "out of range",
            0x04: "hardware error",
            0x05: "logitech internal",
            0x06: "invalid feature index",
            0x07: "invalid function id",
            0x08: "busy",
            0x09: "unsupported",
        }
        super().__init__(f"device reported error: {names.get(code, 'unspecified')} ({code:#04x})")
        self.code = code

    @property
    def is_invalid_argument(self) -> bool:
        return self.code == 0x02

    @property
    def is_busy(self) -> bool:
        return self.code == 0x08


@dataclass
class Packet:
    kind: str  # "short", "long", "very_long"
    device_index: int
    feature_index: int
    func_and_sw: int
    params: bytes = b""

    @staticmethod
    def report_id(kind: str) -> int:
        return {"short": REPORT_ID_SHORT, "long": REPORT_ID_LONG, "very_long": REPORT_ID_VERY_LONG}[kind]

    @staticmethod
    def length(kind: str) -> int:
        return {"short": SHORT_LEN, "long": LONG_LEN, "very_long": VERY_LONG_LEN}[kind]

    @staticmethod
    def kind_for_report_id(report_id: int) -> Optional[str]:
        return {
            REPORT_ID_SHORT: "short",
            REPORT_ID_LONG: "long",
            REPORT_ID_VERY_LONG: "very_long",
        }.get(report_id)

    @staticmethod
    def request(kind: str, device_index: int, feature_index: int, function_id: int, params: Sequence[int] = ()) -> "Packet":
        size = Packet.length(kind) - 4
        buf = bytearray(size)
        raw = bytes(params)[:size]
        buf[: len(raw)] = raw
        return Packet(
            kind=kind,
            device_index=device_index,
            feature_index=feature_index,
            func_and_sw=((function_id & 0x0F) << 4) | (SOFTWARE_ID & 0x0F),
            params=bytes(buf),
        )

    @staticmethod
    def parse(raw: bytes) -> Optional["Packet"]:
        if len(raw) < 4:
            return None
        kind = Packet.kind_for_report_id(raw[0])
        if kind is None:
            return None
        end = min(len(raw), Packet.length(kind))
        return Packet(
            kind=kind,
            device_index=raw[1],
            feature_index=raw[2],
            func_and_sw=raw[3],
            params=raw[4:end],
        )

    def to_bytes(self) -> bytes:
        out = bytearray(Packet.length(self.kind))
        out[0] = Packet.report_id(self.kind)
        out[1] = self.device_index
        out[2] = self.feature_index
        out[3] = self.func_and_sw
        raw = self.params[: len(out) - 4]
        out[4 : 4 + len(raw)] = raw
        return bytes(out)

    @property
    def function_id(self) -> int:
        return self.func_and_sw >> 4

    @property
    def software_id(self) -> int:
        return self.func_and_sw & 0x0F

    @property
    def is_notification(self) -> bool:
        return self.software_id == 0

    @property
    def is_error_reply(self) -> bool:
        return self.feature_index in (ERROR_FEATURE_INDEX, ERROR_SUB_ID_V1)

    @property
    def errored_feature_index(self) -> int:
        return self.func_and_sw

    @property
    def protocol_error(self) -> Optional[HidppProtocolError]:
        if self.is_error_reply:
            return HidppProtocolError(self.param(1))
        return None

    def param(self, index: int) -> int:
        return self.params[index] if 0 <= index < len(self.params) else 0

    def param_u16(self, index: int) -> int:
        return (self.param(index) << 8) | self.param(index + 1)


class HidrawTransport:
    def __init__(self, path: str, timeout: float = IO_TIMEOUT) -> None:
        self.path = path
        self.timeout = timeout
        try:
            self.fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
        except PermissionError as exc:
            raise HidppPermissionError(f"cannot open {path}: permission denied") from exc
        except OSError as exc:
            raise HidppError(f"cannot open {path}: {exc}") from exc

    def write(self, data: bytes) -> None:
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                n = os.write(self.fd, data)
                if n == len(data):
                    return
            except BlockingIOError:
                pass
            except OSError as exc:
                raise HidppError(f"write to {self.path} failed: {exc}") from exc
            if time.monotonic() >= deadline:
                raise HidppTimeout(f"timed out writing to {self.path}")
            select.select([], [self.fd], [], 0.02)

    def read(self, timeout: float) -> Optional[bytes]:
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            ready, _, _ = select.select([self.fd], [], [], remaining)
            if not ready:
                return None
            try:
                data = os.read(self.fd, VERY_LONG_LEN)
            except BlockingIOError:
                continue
            except OSError as exc:
                raise HidppError(f"read from {self.path} failed: {exc}") from exc
            if data:
                return data

    def close(self) -> None:
        try:
            os.close(self.fd)
        except OSError:
            pass


class HidppHandle:
    """Opened HID++ endpoint with runtime feature-index discovery."""

    def __init__(
        self,
        transport,
        path: str,
        vendor_id: int,
        product_id: int,
        device_index: int,
        *,
        timeout: float = IO_TIMEOUT,
    ) -> None:
        self.transport = transport
        self.path = path
        self.vendor_id = vendor_id
        self.product_id = product_id
        self.device_index = device_index
        self.timeout = timeout
        self.protocol_version: Tuple[int, int] = (0, 0)
        self._features: Dict[int, Tuple[int, int]] = {}
        self._unsupported: set = set()

    @classmethod
    def open(
        cls,
        path: str,
        vendor_id: int,
        product_id: int,
        device_index: int,
        *,
        timeout: float = IO_TIMEOUT,
    ) -> "HidppHandle":
        transport = HidrawTransport(path, timeout=timeout)
        handle = cls(transport, path, vendor_id, product_id, device_index, timeout=timeout)
        try:
            handle.protocol_version = handle.ping()
        except Exception:
            handle.close()
            raise
        return handle

    def close(self) -> None:
        self.transport.close()

    def __enter__(self) -> "HidppHandle":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def ping(self) -> Tuple[int, int]:
        reply = self.exchange(
            Packet.request("short", self.device_index, 0x00, 0x01, (0x00, 0x00, 0x5A))
        )
        if reply.param(2) != 0x5A:
            raise HidppError("malformed HID++ ping reply")
        return reply.param(0), reply.param(1)

    def feature_index(self, feature_id: int) -> int:
        cached = self._features.get(feature_id)
        if cached is not None:
            return cached[0]
        if feature_id in self._unsupported:
            raise HidppUnsupportedFeature(feature_id)
        hi, lo = (feature_id >> 8) & 0xFF, feature_id & 0xFF
        reply = self.exchange(Packet.request("short", self.device_index, 0, 0, (hi, lo)))
        index = reply.param(0)
        version = reply.param(2)
        if index == 0:
            self._unsupported.add(feature_id)
            raise HidppUnsupportedFeature(feature_id)
        self._features[feature_id] = (index, version)
        return index

    def supports(self, feature_id: int) -> bool:
        try:
            self.feature_index(feature_id)
            return True
        except HidppUnsupportedFeature:
            return False

    def enumerate_features(self) -> List[Tuple[int, int, int]]:
        idx = self.feature_index(FEATURE_FEATURE_SET)
        count = self.call(idx, 0x00, (), "short").param(0)
        out: List[Tuple[int, int, int]] = []
        for pos in range(min(count, 128)):
            reply = self.call(idx, 0x01, (pos,), "long")
            feature_id = reply.param_u16(0)
            if feature_id == 0:
                continue
            out.append((feature_id, reply.param(2), reply.param(3)))
        return out

    def call(self, feature_index: int, function_id: int, params: Sequence[int] = (), kind: str = "long") -> Packet:
        req = Packet.request(kind, self.device_index, feature_index, function_id, params)
        for attempt in range(20):
            try:
                return self.exchange(req)
            except HidppProtocolError as exc:
                if exc.is_busy and attempt < 19:
                    time.sleep(0.025)
                    continue
                raise
        raise HidppTimeout("device stayed busy")

    def call_feature(self, feature_id: int, function_id: int, params: Sequence[int] = (), kind: str = "long") -> Packet:
        return self.call(self.feature_index(feature_id), function_id, params, kind)

    def exchange(self, request: Packet) -> Packet:
        data = request.to_bytes()
        self._drain_events()
        self.transport.write(data)
        deadline = time.monotonic() + EXCHANGE_DEADLINE
        while time.monotonic() < deadline:
            remaining = max(0.01, min(self.timeout, deadline - time.monotonic()))
            raw = self.transport.read(remaining)
            if raw is None:
                continue
            reply = Packet.parse(raw)
            if reply is None or reply.device_index != request.device_index:
                continue
            if reply.is_notification and not reply.is_error_reply:
                continue
            error = reply.protocol_error
            if error is not None:
                if reply.errored_feature_index == request.feature_index or reply.feature_index == ERROR_SUB_ID_V1:
                    raise error
                continue
            if reply.feature_index == request.feature_index and reply.func_and_sw == request.func_and_sw:
                return reply
        raise HidppTimeout("timed out waiting for HID++ reply")

    def _drain_events(self) -> None:
        for _ in range(16):
            try:
                raw = self.transport.read(0.001)
            except HidppError:
                break
            if raw is None:
                break


# ── Discovery ────────────────────────────────────────────────────────────────


@dataclass
class HidppEndpoint:
    path: str
    vendor_id: int
    product_id: int
    hid_name: str
    vendor_interface: bool = True
    receiver: bool = False


def _legacy_hidraw_dir() -> str:
    return "/sys/class/hidraw"


def list_logitech_hidraw() -> Tuple[List[HidppEndpoint], List[str]]:
    """List Logitech hidraw endpoints and unreadable paths (permission issues)."""
    endpoints: List[HidppEndpoint] = []
    unreadable: List[str] = []
    sysdir = _legacy_hidraw_dir()
    if not os.path.isdir(sysdir):
        return endpoints, unreadable
    for node in sorted(os.listdir(sysdir)):
        if not node.startswith("hidraw"):
            continue
        path = f"/dev/{node}"
        if not os.path.exists(path):
            continue
        uevent = os.path.join(sysdir, node, "device", "uevent")
        try:
            text = open(uevent, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        info = {}
        for line in text.splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                info[key] = value
        hid_id = info.get("HID_ID", "")
        parts = hid_id.split(":")
        if len(parts) != 3:
            continue
        try:
            vendor = int(parts[1], 16)
            product = int(parts[2], 16)
        except ValueError:
            continue
        if vendor != LOGITECH_VID:
            continue
        if not os.access(path, os.R_OK | os.W_OK):
            unreadable.append(path)
            continue
        # Only vendor-defined HID interfaces speak HID++. Prefer the report
        # descriptor when available, with an interface-number fallback.
        desc_path = os.path.join(sysdir, node, "device", "report_descriptor")
        vendor_iface = True
        try:
            desc = open(desc_path, "rb").read()
            vendor_iface = (
                b"\x06\x00\xff" in desc
                or b"\x06\x80\xff" in desc
                or info.get("HID_PHYS", "").endswith(("input1", "input2"))
            )
        except OSError:
            pass
        if not vendor_iface:
            continue
        endpoints.append(
            HidppEndpoint(
                path=path,
                vendor_id=vendor,
                product_id=product,
                hid_name=info.get("HID_NAME", ""),
                vendor_interface=True,
                receiver=product in RECEIVER_PIDS,
            )
        )
    return endpoints, unreadable


def probe_handles(
    timeout: float = 0.35,
    *,
    include_unreadable: bool = False,
):
    """Open every reachable Logitech HID++ device (and receiver child)."""
    endpoints, unreadable = list_logitech_hidraw()
    handles: List[HidppHandle] = []
    errors: List[str] = []
    for endpoint in endpoints:
        opened = False
        # Wired / Bluetooth direct device.
        try:
            handles.append(
                HidppHandle.open(
                    endpoint.path,
                    endpoint.vendor_id,
                    endpoint.product_id,
                    DEVICE_INDEX_WIRED,
                    timeout=timeout,
                )
            )
            opened = True
        except HidppPermissionError as exc:
            errors.append(str(exc))
        except HidppError:
            pass
        if opened and not endpoint.receiver:
            continue
        # Receiver (or a direct ping that failed): try paired child indices.
        for child in RECEIVER_CHILD_INDICES:
            try:
                handles.append(
                    HidppHandle.open(
                        endpoint.path,
                        endpoint.vendor_id,
                        endpoint.product_id,
                        child,
                        timeout=timeout,
                    )
                )
            except HidppPermissionError as exc:
                errors.append(str(exc))
                break
            except HidppError:
                continue
    if include_unreadable:
        for path in unreadable:
            errors.append(f"cannot open {path}: permission denied")
    return handles, errors


# ── Feature helpers ──────────────────────────────────────────────────────────


def read_device_name(h: HidppHandle) -> str:
    idx = h.feature_index(FEATURE_DEVICE_NAME)
    length = h.call(idx, 0, (), "short").param(0)
    name = []
    offset = 0
    while offset < min(length, 64):
        reply = h.call(idx, 1, (offset,), "long")
        got = 0
        for byte in reply.params:
            if byte == 0:
                break
            name.append(chr(byte))
            got += 1
        if got == 0:
            break
        offset += got
    result = "".join(name).strip()
    return result


def read_model_ids(h: HidppHandle) -> List[int]:
    idx = h.feature_index(FEATURE_DEVICE_INFO)
    reply = h.call(idx, 0, (), "long")
    ids = []
    for i in range(3):
        value = reply.param_u16(7 + i * 2)
        if value:
            ids.append(value)
    return ids


def read_device_type(h: HidppHandle) -> int:
    idx = h.feature_index(FEATURE_DEVICE_NAME)
    return h.call(idx, 2, (), "short").param(0)


@dataclass
class BatteryInfo:
    percentage: int
    charging: bool = False
    approximate: bool = True


def read_battery(h: HidppHandle) -> Optional[BatteryInfo]:
    try:
        idx = h.feature_index(FEATURE_BATTERY_UNIFIED)
        status = h.call(idx, 0x01, (), "short")
        soc = status.param(0)
        level = status.param(1)
        charging = bool(status.param(2) & 0x80)
        if soc == 0 and level:
            soc = int(round(level * 100 / 4))
        return BatteryInfo(percentage=int(soc), charging=charging, approximate=True)
    except HidppError:
        pass
    try:
        idx = h.feature_index(FEATURE_BATTERY_LEVEL)
        reply = h.call(idx, 0x00, (), "short")
        level = reply.param(0)
        status = reply.param(1)
        return BatteryInfo(
            percentage=min(100, int(level * 100 / 4)),
            charging=bool(status & 0x80),
            approximate=True,
        )
    except HidppError:
        pass
    try:
        idx = h.feature_index(FEATURE_BATTERY_VOLTAGE)
        reply = h.call(idx, 0x00, (), "short")
        mv = reply.param_u16(0)
        pct = max(0, min(100, int(round((mv - 3500) / (4186 - 3500) * 100))))
        return BatteryInfo(percentage=pct, approximate=True)
    except HidppError:
        return None


@dataclass
class DpiState:
    sensor: int
    current: int
    default: int
    steps: List[int]
    minimum: int
    maximum: int
    step: int

    def supported_values(self, limit: int = 32) -> List[int]:
        if self.steps:
            return sorted(self.steps)
        if self.step > 0 and self.minimum and self.maximum:
            vals = list(range(self.minimum, min(self.maximum, self.minimum + self.step * limit) + 1, self.step))
            if vals and vals[-1] != self.maximum and len(vals) < limit:
                vals.append(self.maximum)
            return vals
        return []


def _parse_dpi_list(reply: Packet) -> Tuple[List[int], int, int, int]:
    values = []
    step_marker = None
    i = 1
    while i + 1 < len(reply.params):
        raw = reply.param_u16(i)
        i += 2
        if raw == 0:
            break
        if raw & 0xE000 == 0xE000:
            step_marker = raw & 0x1FFF
        else:
            values.append(raw)
    if not values:
        return [], 0, 0, 0
    if step_marker and step_marker > 0 and len(values) >= 2:
        return [], min(values), max(values), step_marker
    values = sorted(set(values))
    return values, values[0], values[-1], 0


def read_dpi(h: HidppHandle, sensor: int = 0) -> DpiState:
    idx = h.feature_index(FEATURE_ADJUSTABLE_DPI)
    current = h.call(idx, 0x02, (sensor,), "short")
    dpi_list = h.call(idx, 0x01, (sensor,), "long")
    steps, minimum, maximum, step = _parse_dpi_list(dpi_list)
    return DpiState(
        sensor=sensor,
        current=current.param_u16(1),
        default=current.param_u16(3),
        steps=steps,
        minimum=minimum,
        maximum=maximum,
        step=step,
    )


def _read_onboard_mode(h: HidppHandle) -> int:
    idx = h.feature_index(FEATURE_ONBOARD_PROFILES)
    return h.call(idx, 0x02, (), "short").param(0)


def _write_onboard_mode(h: HidppHandle, mode: int) -> None:
    idx = h.feature_index(FEATURE_ONBOARD_PROFILES)
    h.call(idx, 0x01, (mode,), "long")


def _with_host_mode(h: HidppHandle, op):
    try:
        return op()
    except HidppProtocolError as exc:
        if not exc.is_invalid_argument or not h.supports(FEATURE_ONBOARD_PROFILES):
            raise
        try:
            if _read_onboard_mode(h) == ONBOARD_MODE_HOST:
                raise
        except HidppError:
            raise exc
        _write_onboard_mode(h, ONBOARD_MODE_HOST)
        return op()


def snap_dpi(state: DpiState, requested: int) -> int:
    if state.minimum == 0 and state.maximum == 0:
        return int(requested)
    clamped = max(state.minimum, min(state.maximum, int(requested)))
    if state.step > 0:
        offset = max(0, clamped - state.minimum)
        snapped = state.minimum + ((offset + state.step // 2) // state.step) * state.step
        return min(state.maximum, snapped)
    if state.steps:
        return min(state.steps, key=lambda v: (abs(v - clamped), v))
    return clamped


def write_dpi(h: HidppHandle, dpi: int, sensor: int = 0) -> int:
    state = read_dpi(h, sensor)
    target = snap_dpi(state, dpi)
    idx = h.feature_index(FEATURE_ADJUSTABLE_DPI)
    hi, lo = (target >> 8) & 0xFF, target & 0xFF
    _with_host_mode(h, lambda: h.call(idx, 0x03, (sensor, hi, lo), "short"))
    return target


@dataclass
class ReportRateState:
    current_hz: int
    available_hz: List[int]
    extended: bool = False


def read_report_rate(h: HidppHandle) -> ReportRateState:
    try:
        idx = h.feature_index(FEATURE_REPORT_RATE_EXT)
        caps = h.call(idx, 0x00, (0,), "short")
        mask = caps.param(0)
        current_idx = h.call(idx, 0x01, (), "short").param(0)
        available = [hz for i, hz in enumerate(EXTENDED_RATES_HZ) if mask & (1 << i)]
        if available:
            current = EXTENDED_RATES_HZ[current_idx] if current_idx < len(EXTENDED_RATES_HZ) else 1000
            return ReportRateState(current_hz=current, available_hz=available, extended=True)
    except HidppError:
        pass
    idx = h.feature_index(FEATURE_REPORT_RATE)
    mask = h.call(idx, 0x00, (), "short").param(0)
    current_ms = h.call(idx, 0x01, (), "short").param(0)
    available = sorted(1000 // (n + 1) for n in range(8) if mask & (1 << n))
    current = 1000 if current_ms == 0 else 1000 // current_ms
    return ReportRateState(current_hz=current, available_hz=available, extended=False)


def write_report_rate(h: HidppHandle, hz: int) -> int:
    state = read_report_rate(h)
    if not state.available_hz:
        raise HidppUnsupportedFeature(FEATURE_REPORT_RATE)
    target = min(state.available_hz, key=lambda v: (abs(v - hz), v))
    if state.extended:
        idx = h.feature_index(FEATURE_REPORT_RATE_EXT)
        index = EXTENDED_RATES_HZ.index(target)
        _with_host_mode(h, lambda: h.call(idx, 0x02, (index,), "short"))
    else:
        period = max(1, min(8, round(1000 / max(1, target))))
        idx = h.feature_index(FEATURE_REPORT_RATE)
        _with_host_mode(h, lambda: h.call(idx, 0x02, (period,), "short"))
    return target


def spy_button_count(h: HidppHandle) -> int:
    idx = h.feature_index(FEATURE_BUTTON_SPY)
    return h.call(idx, 0x00, (), "short").param(0)


def read_remapping(h: HidppHandle) -> List[int]:
    idx = h.feature_index(FEATURE_BUTTON_SPY)
    reply = h.call(idx, 0x03, (), "long")
    return list(reply.params[:16]) + [0] * max(0, 16 - len(reply.params))


def write_remapping(h: HidppHandle, table: Sequence[int]) -> None:
    idx = h.feature_index(FEATURE_BUTTON_SPY)
    payload = list(table[:16]) + [0] * max(0, 16 - len(table))
    _with_host_mode(h, lambda: h.call(idx, 0x04, payload, "long"))


@dataclass
class ZoneInfo:
    index: int
    location: int
    name: str
    effects: List[int]


def _lighting_api(h: HidppHandle) -> Tuple[int, str]:
    if h.supports(FEATURE_COLOR_LED):
        return h.feature_index(FEATURE_COLOR_LED), "color"
    if h.supports(FEATURE_RGB_EFFECTS):
        return h.feature_index(FEATURE_RGB_EFFECTS), "rgb"
    raise HidppUnsupportedFeature(FEATURE_COLOR_LED)


def _zone_info(h: HidppHandle, api: Tuple[int, str], zone: int) -> Tuple[int, int]:
    idx, kind = api
    if kind == "color":
        info = h.call(idx, 0x01, (zone,), "long")
        return info.param_u16(1), info.param(3)
    info = h.call(idx, 0x00, (zone, 0xFF, 0x00), "long")
    return info.param_u16(2), info.param(4)


def _effect_id(h: HidppHandle, api: Tuple[int, str], zone: int, effect: int) -> int:
    idx, kind = api
    if kind == "color":
        reply = h.call(idx, 0x02, (zone, effect), "long")
    else:
        reply = h.call(idx, 0x00, (zone, effect, 0x00), "long")
    return reply.param(3)


def lighting_zone_count(h: HidppHandle) -> int:
    api = _lighting_api(h)
    idx, kind = api
    if kind == "color":
        reply = h.call(idx, 0x00, (0xFF, 0x00, 0x00), "long")
        return reply.param(0)
    reply = h.call(idx, 0x00, (0xFF, 0xFF, 0x00), "long")
    return reply.param(2)


_ZONE_NAMES = {
    0x0001: "Primary",
    0x0002: "Logo",
    0x0003: "Left",
    0x0004: "Right",
    0x0005: "Combined",
    0x0006: "Primary 1",
    0x0007: "Primary 2",
    0x0008: "Primary 3",
    0x0009: "Primary 4",
    0x000A: "Primary 5",
    0x000B: "Primary 6",
}


def read_zones(h: HidppHandle) -> List[ZoneInfo]:
    api = _lighting_api(h)
    count = lighting_zone_count(h)
    zones = []
    for zone in range(min(count, MAX_LED_ZONES)):
        location, effect_count = _zone_info(h, api, zone)
        effects = []
        for effect in range(min(effect_count, 16)):
            try:
                effects.append(_effect_id(h, api, zone, effect))
            except HidppError:
                pass
        zones.append(ZoneInfo(zone, location, _ZONE_NAMES.get(location, "Zone"), effects))
    return zones


def _encode_light_effect(effect_id: int, rgb: Tuple[int, int, int], duration_ms: int, brightness: int) -> Tuple[int, List[int]]:
    # 10-byte effect payload from OpenGHub's LightEffect::encode.
    r, g, b = rgb
    bright = max(0, min(100, int(round(brightness * 100 / 255))))
    rate = max(0, min(0xFFFF, int(duration_ms)))
    hi, lo = (rate >> 8) & 0xFF, rate & 0xFF
    p = [0] * 10
    if effect_id == EFFECT_OFF:
        return effect_id, p
    if effect_id == EFFECT_FIXED:
        p[0:3] = [r, g, b]
        return effect_id, p
    if effect_id == EFFECT_BREATHING:
        p[0:3] = [r, g, b]
        p[3:5] = [hi, lo]
        p[6] = bright
        return effect_id, p
    if effect_id == EFFECT_CYCLE:
        p[5:7] = [hi, lo]
        p[7] = bright
        return effect_id, p
    p[0:3] = [r, g, b]
    return effect_id, p


def write_lighting(
    h: HidppHandle,
    zone: int,
    mode: int,
    rgb: Tuple[int, int, int],
    duration_ms: int = 1000,
    brightness: int = 255,
    persist: bool = False,
) -> None:
    """Apply Cheddar LED mode (0 off, 1 solid, 2 cycle, 3 breathing)."""
    api = _lighting_api(h)
    idx, kind = api
    if h.supports(FEATURE_ONBOARD_PROFILES):
        try:
            if _read_onboard_mode(h) != ONBOARD_MODE_HOST:
                _write_onboard_mode(h, ONBOARD_MODE_HOST)
        except HidppError:
            pass
    if kind == "rgb":
        try:
            h.call(idx, 0x05, (0x01, 0x03, 0x05), "long")
            h.call(idx, 0x08, (0x01, 0x01), "long")
        except HidppError:
            pass
    effect_id = {
        0: EFFECT_OFF,
        1: EFFECT_FIXED,
        2: EFFECT_CYCLE,
        3: EFFECT_BREATHING,
    }.get(int(mode), EFFECT_FIXED)
    effects = _zone_info(h, api, zone)[1]
    supported = []
    for i in range(min(effects, 16)):
        try:
            supported.append(_effect_id(h, api, zone, i))
        except HidppError:
            pass
    try:
        effect_index = supported.index(effect_id)
    except ValueError:
        if effect_id == EFFECT_FIXED and EFFECT_FIXED in supported:
            effect_index = supported.index(EFFECT_FIXED)
        else:
            raise HidppError(f"lighting zone {zone} does not support effect {effect_id:#04x}")
    encoded_id, union = _encode_light_effect(effect_id, rgb, duration_ms, brightness)
    params = [zone, effect_index] + union[:10] + [1 if persist else 0]
    if kind == "color":
        h.call(idx, 0x03, params, "long")
    else:
        params[12] = 1
        if effect_id == EFFECT_FIXED and len(params) > 5:
            params[5] = 0x02
        h.call(idx, 0x01, params, "long")


@dataclass
class DeviceInfo:
    path: str
    vendor_id: int
    product_id: int
    device_index: int
    product_ids: List[int] = field(default_factory=list)
    name: str = "Logitech HID++ mouse"
    model: str = "hidpp:0000:0000"
    serial: str = ""
    protocol_version: Tuple[int, int] = (0, 0)
    battery: Optional[BatteryInfo] = None
    dpi: Optional[DpiState] = None
    report_rate: Optional[ReportRateState] = None
    button_count: int = 0
    remapping: List[int] = field(default_factory=list)
    zones: List[ZoneInfo] = field(default_factory=list)
    features: List[Tuple[int, int, int]] = field(default_factory=list)
    has_onboard: bool = False

    @property
    def id(self) -> str:
        return f"{self.vendor_id:04x}:{self.product_id:04x}:{self.device_index}"


def probe_device(h: HidppHandle) -> DeviceInfo:
    """Read everything supported by one opened HID++ endpoint (read-only)."""
    info = DeviceInfo(
        path=h.path,
        vendor_id=h.vendor_id,
        product_id=h.product_id,
        device_index=h.device_index,
        protocol_version=h.protocol_version,
    )
    try:
        info.product_ids = read_model_ids(h)
    except HidppError:
        pass
    # Behind a receiver the USB PID is the dongle; model ids identify the mouse.
    identity_pid = next((pid for pid in info.product_ids if pid in KNOWN_DEVICES), None)
    if identity_pid is None:
        identity_pid = next((pid for pid in info.product_ids if pid not in RECEIVER_PIDS), None)
    if identity_pid is None:
        identity_pid = h.product_id
    friendly = KNOWN_DEVICES.get(identity_pid)
    try:
        reported_name = read_device_name(h)
    except HidppError:
        reported_name = ""
    info.name = friendly or reported_name or KNOWN_DEVICES.get(h.product_id, "Logitech HID++ device")
    info.model = f"usb:046d:{identity_pid:04x}:0" if identity_pid in KNOWN_DEVICES else f"hidpp:046d:{identity_pid:04x}"
    if not info.model.startswith("usb:"):
        info.model = "hidpp:0000:0000"
    info.battery = read_battery(h)
    try:
        info.dpi = read_dpi(h)
    except HidppError:
        info.dpi = None
    try:
        info.report_rate = read_report_rate(h)
    except HidppError:
        info.report_rate = None
    if h.supports(FEATURE_BUTTON_SPY):
        try:
            info.button_count = spy_button_count(h)
            info.remapping = read_remapping(h)
        except HidppError:
            pass
    if h.supports(FEATURE_COLOR_LED) or h.supports(FEATURE_RGB_EFFECTS):
        try:
            info.zones = read_zones(h)
        except HidppError:
            pass
    info.has_onboard = h.supports(FEATURE_ONBOARD_PROFILES)
    try:
        info.features = h.enumerate_features()
    except HidppError:
        pass
    return info


def probe_all(timeout: float = 0.35):
    handles, errors = probe_handles(timeout=timeout)
    infos = []
    for h in handles:
        try:
            infos.append(probe_device(h))
        except HidppError as exc:
            errors.append(f"{h.path}#{h.device_index}: {exc}")
        finally:
            h.close()
    return infos, errors
