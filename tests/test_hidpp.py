# SPDX-License-Identifier: GPL-2.0-or-later

import json
import os
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from cheddar import hidpp  # noqa: E402
from cheddar import autopilot_profiles as ap  # noqa: E402
from cheddar.hidpp_devices import (  # noqa: E402
    CompositeRatbagd,
    HidppButton,
    HidppDevice,
    HidppLed,
    HidppProfile,
    HidppResolution,
)
from cheddar.ratbagd import (  # noqa: E402
    RatbagCapabilityError,
    RatbagDeviceType,
    RatbagdButton,
    RatbagdLed,
)


def reply(feature_index, function_id, params=b""):
    return hidpp.Packet(
        kind="long",
        device_index=hidpp.DEVICE_INDEX_WIRED,
        feature_index=feature_index,
        func_and_sw=(function_id << 4) | hidpp.SOFTWARE_ID,
        params=bytes(params),
    )


class FakeHandle:
    def __init__(self, features=None, callbacks=None, *, index=None):
        self.path = "/dev/hidraw99"
        self.vendor_id = 0x046D
        self.product_id = 0xC08D
        self.device_index = 0xFF
        self.protocol_version = (4, 2)
        self.features = dict(features or {})
        self.callbacks = dict(callbacks or {})
        self.index_to_feature = {idx: fid for fid, idx in self.features.items()}
        self.calls = []
        self.cached = {}
        self.unsupported = set()

    def feature_index(self, feature_id):
        if feature_id in self.cached:
            return self.cached[feature_id]
        if feature_id not in self.features:
            raise hidpp.HidppUnsupportedFeature(feature_id)
        self.cached[feature_id] = self.features[feature_id]
        return self.cached[feature_id]

    def supports(self, feature_id):
        return feature_id in self.features

    def call(self, feature_index, function_id, params=(), kind="short"):
        fid = self.index_to_feature.get(feature_index, feature_index)
        self.calls.append((fid, function_id, tuple(params), kind))
        key = (fid, function_id)
        if key not in self.callbacks:
            raise AssertionError(f"unexpected HID++ call {key} params={params}")
        result = self.callbacks[key](params)
        if result is None:
            return reply(feature_index, function_id, b"")
        if isinstance(result, hidpp.Packet):
            return result
        return reply(feature_index, function_id, bytes(result))

    def enumerate_features(self):
        return [(fid, idx, 0) for fid, idx in self.features.items()]

    def close(self):
        pass


def make_fake_handle():
    features = {
        hidpp.FEATURE_DEVICE_NAME: 0x02,
        hidpp.FEATURE_DEVICE_INFO: 0x03,
        hidpp.FEATURE_ADJUSTABLE_DPI: 0x04,
        hidpp.FEATURE_REPORT_RATE_EXT: 0x05,
        hidpp.FEATURE_BUTTON_SPY: 0x06,
        hidpp.FEATURE_COLOR_LED: 0x07,
    }

    def name_count(_p):
        return bytes([5])

    def name_chunk(p):
        text = b"G502 HERO"
        off = int(p[0])
        return text[off : off + 16]

    def model_ids(_p):
        # entityCnt, unitId(4), transport(2), modelId(6)
        return bytes([0, 0, 0, 0, 0, 0, 0]) + struct.pack(">HHH", 0xC08D, 0, 0)

    def dpi_current(_p):
        return bytes([0x00, 0x06, 0x40, 0x00, 0x03, 0x20])  # current 1600 default 800

    def dpi_list(_p):
        # min 100, step 50 (0xE032), max 8200
        return bytes([0]) + struct.pack(">HHH", 100, 0xE032, 8200)

    def set_dpi(p):
        assert len(p) == 3
        return bytes([p[0], p[1], p[2]])

    def ext_caps(_p):
        return bytes([0b00001111])  # 125..1000

    def ext_get(_p):
        return bytes([3])  # 1000 Hz

    def ext_set(p):
        assert p[0] in (0, 1, 2, 3)
        return bytes(p)

    def spy_count(_p):
        return bytes([5])

    def remap_get(_p):
        return bytes([1, 2, 3, 4, 5] + [0] * 11)

    def remap_set(p):
        assert len(p) == 16
        return bytes(p)

    def led_info(_p):
        return bytes([1, 0, 0, 0, 0, 0, 0, 0])  # 1 zone

    def zone_info(_p):
        return bytes([0, 0x00, 0x01, 4])  # location primary, 4 effects

    def effect_info(p):
        effects = [0x00, 0x01, 0x03, 0x0A]
        return bytes([0, 0, 0, effects[int(p[1])]])

    def set_effect(p):
        assert len(p) == 13
        return bytes(p)

    callbacks = {
        (hidpp.FEATURE_DEVICE_NAME, 0): name_count,
        (hidpp.FEATURE_DEVICE_NAME, 1): name_chunk,
        (hidpp.FEATURE_DEVICE_INFO, 0): model_ids,
        (hidpp.FEATURE_ADJUSTABLE_DPI, 2): dpi_current,
        (hidpp.FEATURE_ADJUSTABLE_DPI, 1): dpi_list,
        (hidpp.FEATURE_ADJUSTABLE_DPI, 3): set_dpi,
        (hidpp.FEATURE_REPORT_RATE_EXT, 0): ext_caps,
        (hidpp.FEATURE_REPORT_RATE_EXT, 1): ext_get,
        (hidpp.FEATURE_REPORT_RATE_EXT, 2): ext_set,
        (hidpp.FEATURE_BUTTON_SPY, 0): spy_count,
        (hidpp.FEATURE_BUTTON_SPY, 3): remap_get,
        (hidpp.FEATURE_BUTTON_SPY, 4): remap_set,
        (hidpp.FEATURE_COLOR_LED, 0): led_info,
        (hidpp.FEATURE_COLOR_LED, 1): zone_info,
        (hidpp.FEATURE_COLOR_LED, 2): effect_info,
        (hidpp.FEATURE_COLOR_LED, 3): set_effect,
    }
    return FakeHandle(features, callbacks)


class TestHidppProtocol(unittest.TestCase):
    def test_packet_roundtrip_and_error(self):
        p = hidpp.Packet.request("short", 0xFF, 0x00, 0x00, [0x22, 0x01])
        raw = p.to_bytes()
        self.assertEqual(len(raw), 7)
        self.assertEqual(raw[0], 0x10)
        self.assertEqual(hidpp.Packet.parse(raw), p)
        err = hidpp.Packet.parse(bytes([0x10, 0xFF, 0xFF, 0x0A, 0x1A, 0x09, 0]))
        self.assertTrue(err.is_error_reply)
        self.assertEqual(err.errored_feature_index, 0x0A)
        self.assertEqual(err.protocol_error.code, 0x09)
        self.assertTrue(hidpp.Packet.parse(bytes([0x11, 1, 2, 3])).kind == "long")

    def test_device_name_and_model_ids(self):
        h = make_fake_handle()
        self.assertEqual(hidpp.read_device_name(h), "G502 HERO")
        self.assertEqual(hidpp.read_model_ids(h), [0xC08D])

    def test_dpi_read_write_and_snap(self):
        h = make_fake_handle()
        state = hidpp.read_dpi(h)
        self.assertEqual(state.current, 1600)
        self.assertEqual((state.minimum, state.maximum, state.step), (100, 8200, 50))
        self.assertEqual(hidpp.snap_dpi(state, 1620), 1600)
        self.assertEqual(hidpp.snap_dpi(state, 99999), 8200)
        self.assertEqual(hidpp.write_dpi(h, 1620), 1600)
        calls = [c for c in h.calls if c[0] == hidpp.FEATURE_ADJUSTABLE_DPI and c[1] == 3]
        self.assertTrue(calls)
        self.assertEqual(calls[-1][2], (0, 0x06, 0x40))

    def test_report_rate_extended(self):
        h = make_fake_handle()
        state = hidpp.read_report_rate(h)
        self.assertTrue(state.extended)
        self.assertEqual(state.current_hz, 1000)
        self.assertEqual(state.available_hz, [125, 250, 500, 1000])
        self.assertEqual(hidpp.write_report_rate(h, 480), 500)
        calls = [c for c in h.calls if c[0] == hidpp.FEATURE_REPORT_RATE_EXT and c[1] == 2]
        self.assertEqual(calls[-1][2], (2,))

    def test_buttons_and_lighting(self):
        h = make_fake_handle()
        self.assertEqual(hidpp.spy_button_count(h), 5)
        self.assertEqual(hidpp.read_remapping(h)[:5], [1, 2, 3, 4, 5])
        table = [1, 0, 3] + [0] * 13
        hidpp.write_remapping(h, table)
        calls = [c for c in h.calls if c[0] == hidpp.FEATURE_BUTTON_SPY and c[1] == 4]
        self.assertEqual(list(calls[-1][2]), table)
        zones = hidpp.read_zones(h)
        self.assertEqual(len(zones), 1)
        self.assertEqual(zones[0].name, "Primary")
        self.assertEqual(zones[0].effects, [0, 1, 3, 10])
        hidpp.write_lighting(h, 0, int(RatbagdLed.Mode.BREATHING), (10, 20, 30), 2000, 200)
        calls = [c for c in h.calls if c[0] == hidpp.FEATURE_COLOR_LED and c[1] == 3]
        self.assertTrue(calls)
        params = calls[-1][2]
        self.assertEqual(params[0], 0)
        self.assertEqual(params[1], 3)  # zone-local index of breathing (0x0a)
        self.assertEqual(params[2:5], (10, 20, 30))

    def test_probe_device(self):
        h = make_fake_handle()
        info = hidpp.probe_device(h)
        self.assertEqual(info.name, "G502 LIGHTSPEED")
        self.assertEqual(info.model, "usb:046d:c08d:0")
        self.assertEqual(info.button_count, 5)
        self.assertEqual(info.dpi.current, 1600)
        self.assertEqual(info.report_rate.current_hz, 1000)
        self.assertEqual([z.name for z in info.zones], ["Primary"])
        self.assertFalse(info.has_onboard)



class FakeTransport:
    def __init__(self, responder):
        self.responder = responder
        self.pending = []

    def write(self, data):
        req = hidpp.Packet.parse(data)
        self.pending.append(self.responder(req).to_bytes())

    def read(self, timeout):
        return self.pending.pop(0) if self.pending else None

    def close(self):
        pass


class TestHidppHandle(unittest.TestCase):
    def test_exchange_ping_and_feature_discovery(self):
        def responder(req):
            if req.feature_index == 0 and req.function_id == 1:
                return hidpp.Packet("short", req.device_index, 0, req.func_and_sw, bytes([4, 2, 0x5A]))
            if req.feature_index == 0 and req.function_id == 0:
                fid = (req.param(0) << 8) | req.param(1)
                if fid == hidpp.FEATURE_DEVICE_NAME:
                    return hidpp.Packet("short", req.device_index, 0, req.func_and_sw, bytes([0x02, 0, 1]))
                return hidpp.Packet("short", req.device_index, 0, req.func_and_sw, bytes([0, 0, 0]))
            if req.feature_index == 2 and req.function_id == 0:
                return hidpp.Packet("short", req.device_index, 2, req.func_and_sw, bytes([5, 0, 0]))
            return hidpp.Packet("short", req.device_index, req.feature_index, req.func_and_sw, b"")

        transport = FakeTransport(responder)
        h = hidpp.HidppHandle(transport, "/dev/fake", 0x046D, 0xC08D, 0xFF)
        self.assertEqual(h.ping(), (4, 2))
        self.assertEqual(h.feature_index(hidpp.FEATURE_DEVICE_NAME), 2)
        self.assertEqual(h.feature_index(hidpp.FEATURE_DEVICE_NAME), 2)  # cached
        with self.assertRaises(hidpp.HidppUnsupportedFeature):
            h.feature_index(hidpp.FEATURE_BATTERY_UNIFIED)

    def test_protocol_error_is_raised(self):
        def responder(req):
            if req.feature_index == 0 and req.function_id == 0:
                return hidpp.Packet("short", req.device_index, 0xFF, req.feature_index, bytes([req.func_and_sw, 0x09]))
            return hidpp.Packet("short", req.device_index, req.feature_index, req.func_and_sw, b"")

        h = hidpp.HidppHandle(FakeTransport(responder), "/dev/fake", 0x046D, 0xC08D, 0xFF)
        with self.assertRaises(hidpp.HidppProtocolError) as ctx:
            h.feature_index(hidpp.FEATURE_DEVICE_NAME)
        self.assertEqual(ctx.exception.code, 0x09)


class TestHidppProxy(unittest.TestCase):
    def _info(self):
        return hidpp.DeviceInfo(
            path="/dev/hidraw99",
            vendor_id=0x046D,
            product_id=0xC08D,
            device_index=0xFF,
            product_ids=[0xC08D],
            name="G502 LIGHTSPEED",
            model="usb:046d:c08d:0",
            dpi=hidpp.DpiState(0, 1600, 800, [], 100, 8200, 50),
            report_rate=hidpp.ReportRateState(1000, [125, 250, 500, 1000], True),
            button_count=5,
            remapping=[1, 2, 3, 4, 5],
            zones=[hidpp.ZoneInfo(0, 1, "Primary", [0, 1, 3, 10])],
        )

    def test_profile_proxies_and_capture_apply(self):
        dev = HidppDevice(self._info())
        self.assertEqual(dev.device_type, RatbagDeviceType.MOUSE)
        self.assertEqual(dev.model, "usb:046d:c08d:0")
        prof = dev.active_profile
        self.assertEqual(len(prof.resolutions), 1)
        self.assertEqual(prof.resolutions[0].resolution, (1600,))
        self.assertEqual([b.mapping for b in prof.buttons], [1, 2, 3, 4, 5])
        self.assertEqual(len(prof.leds), 1)
        data = ap.capture_profile(prof)
        prof.resolutions[0].resolution = (800,)
        prof.buttons[1].mapping = 4
        prof.buttons[2].disable()
        prof.leds[0].mode = RatbagdLed.Mode.BREATHING
        prof.leds[0].color = (255, 0, 0)
        prof.report_rate = 500
        self.assertTrue(prof.dirty)
        ap.apply_profile(data, prof)
        self.assertEqual(prof.resolutions[0].resolution, (1600,))
        self.assertEqual(prof.buttons[1].mapping, 2)
        self.assertEqual(prof.buttons[2].mapping, 3)
        self.assertEqual(prof.report_rate, 1000)

    def test_all_spy_buttons_are_exposed_for_real_svg_layouts(self):
        info = self._info()
        info.button_count = 11
        info.remapping = list(range(1, 12)) + [0] * 5
        dev = HidppDevice(info)
        self.assertEqual(len(dev.active_profile.buttons), 11)
        self.assertEqual(dev.active_profile.buttons[-1].mapping, 11)

    def test_unsupported_button_actions_are_rejected(self):
        btn = HidppButton(0, 1)
        self.assertEqual(
            btn.action_types,
            [
                int(RatbagdButton.ActionType.NONE),
                int(RatbagdButton.ActionType.BUTTON),
            ],
        )
        btn.key = 30
        btn.macro = object()
        self.assertEqual(btn.action_type, RatbagdButton.ActionType.BUTTON)
        self.assertEqual(btn.mapping, 1)

    def test_commit_writes_all_supported_features(self):
        dev = HidppDevice(self._info())
        prof = dev.active_profile
        fake = make_fake_handle()
        prof.resolutions[0].resolution = (3200,)
        prof.buttons[1].mapping = 4
        prof.buttons[2].disable()
        prof.leds[0].mode = RatbagdLed.Mode.CYCLE
        prof.leds[0].color = (0, 255, 0)
        prof.report_rate = 500
        with patch("cheddar.hidpp.HidppHandle.open", return_value=fake):
            dev.commit()
        self.assertFalse(prof.dirty)
        writes = [(c[0], c[1]) for c in fake.calls]
        self.assertIn((hidpp.FEATURE_ADJUSTABLE_DPI, 3), writes)
        self.assertIn((hidpp.FEATURE_REPORT_RATE_EXT, 2), writes)
        self.assertIn((hidpp.FEATURE_BUTTON_SPY, 4), writes)
        self.assertIn((hidpp.FEATURE_COLOR_LED, 3), writes)
        remap = [c[2] for c in fake.calls if c[0] == hidpp.FEATURE_BUTTON_SPY and c[1] == 4][-1]
        self.assertEqual(remap[0], 1)
        self.assertEqual(remap[1], 4)
        self.assertEqual(remap[2], 0)

    def test_software_profile_autopilot_target(self):
        dev = HidppDevice(self._info())
        fake = make_fake_handle()
        target_data = {
            "version": 1,
            "report_rate": 500,
            "resolutions": [
                {"index": 0, "resolution": [800], "active": True, "default": True, "disabled": False}
            ],
            "buttons": [
                {"index": i, "type": int(RatbagdButton.ActionType.BUTTON), "value": i + 1}
                for i in range(5)
            ],
            "leds": [
                {"index": 0, "mode": int(RatbagdLed.Mode.ON), "color": [0, 100, 255], "effect_duration": 1000, "brightness": 255}
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            store = os.path.join(tmp, "profiles.json")
            with open(store, "w", encoding="utf-8") as f:
                json.dump({"Overwatch": target_data}, f)
            with patch.object(ap, "_STORE_FILE", store), \
                 patch.object(ap, "_STORE_DIR", tmp), \
                 patch.object(ap, "_STATE_FILE", os.path.join(tmp, "state.json")), \
                 patch.object(ap, "schedule_settled_recommit", lambda *a, **k: None), \
                 patch("cheddar.hidpp.HidppHandle.open", return_value=fake):
                ap.activate_target(dev, "sw:Overwatch", {"enabled": True, "default_profile": 0})
        self.assertEqual(dev.active_profile.resolutions[0].resolution, (800,))
        self.assertEqual(dev.active_profile.report_rate, 500)
        self.assertTrue(any(c[0] == hidpp.FEATURE_ADJUSTABLE_DPI and c[1] == 3 for c in fake.calls))

    def test_composite_manager_merges_and_shadows(self):
        info = self._info()

        class FakeRatbag:
            def __init__(self, api_version):
                self.api_version = api_version
                self.devices = []

            def connect(self, *args):
                return 0

        class FakeRatbagDevice:
            id = "ratbag-g502"
            name = "G502 LIGHTSPEED"
            model = "usb:046d:c08d:0"

        with patch("cheddar.hidpp_devices.Ratbagd", FakeRatbag), \
             patch("cheddar.hidpp.list_logitech_hidraw", return_value=([], [])), \
             patch("cheddar.hidpp_devices.hidpp.probe_handles", return_value=([make_fake_handle()], [])), \
             patch("cheddar.hidpp_devices.hidpp.probe_device", return_value=info):
            mgr = CompositeRatbagd(2)
            # Shadowed by the ratbagd device with the same name/pid.
            mgr._ratbag.devices = [FakeRatbagDevice()]
            mgr.scan_hidpp()
            self.assertEqual(mgr.devices, [mgr._ratbag.devices[0]])
            # Without ratbagd the HID++ fallback is exposed.
            mgr._ratbag.devices = []
            mgr.scan_hidpp()
            self.assertEqual(len(mgr.devices), 1)
            self.assertIsInstance(mgr.devices[0], HidppDevice)
            mgr.close()


if __name__ == "__main__":
    unittest.main()
