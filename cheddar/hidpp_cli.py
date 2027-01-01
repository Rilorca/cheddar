# SPDX-License-Identifier: GPL-2.0-or-later
"""Command line bridge for the HID++ backend.

Read-only diagnostics:
    python3 -m cheddar.hidpp_cli probe

AutoPilot helper (used by the Rust daemon for mice ratbagd does not know):
    python3 -m cheddar.hidpp_cli apply-target sw:Overwatch
    python3 -m cheddar.hidpp_cli apply-target 0
"""

import argparse
import dataclasses
import json
import logging
import sys
from typing import Any, Dict

from . import hidpp

logger = logging.getLogger("cheddar.hidpp.cli")


def _device_to_dict(info: hidpp.DeviceInfo) -> Dict[str, Any]:
    return {
        "id": info.id,
        "name": info.name,
        "model": info.model,
        "path": info.path,
        "product_id": f"0x{info.product_id:04x}",
        "model_ids": [f"0x{pid:04x}" for pid in info.product_ids],
        "protocol": list(info.protocol_version),
        "battery": dataclasses.asdict(info.battery) if info.battery else None,
        "dpi": dataclasses.asdict(info.dpi) if info.dpi else None,
        "report_rate": dataclasses.asdict(info.report_rate) if info.report_rate else None,
        "buttons": info.button_count,
        "remapping": info.remapping,
        "zones": [dataclasses.asdict(z) for z in info.zones],
        "has_onboard": info.has_onboard,
        "features": [
            {"id": f"0x{fid:04x}", "index": idx, "kind": kind}
            for fid, idx, kind in info.features
        ],
    }


def cmd_probe(_args) -> int:
    infos, errors = hidpp.probe_all()
    payload = {
        "devices": [_device_to_dict(i) for i in infos],
        "errors": errors,
    }
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0


def cmd_apply_target(args) -> int:
    # Imported lazily so `probe` also works on a machine without GTK typelibs.
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import GLib  # noqa: F401

    from . import autopilot_config as cfg
    from . import autopilot_profiles as ap
    from .hidpp_devices import CompositeRatbagd, HidppDevice

    raw_target = str(args.target)
    if raw_target.startswith("sw:"):
        target = raw_target
    elif raw_target.isdigit():
        target = int(raw_target)
    elif raw_target.startswith("index:"):
        target = int(raw_target.split(":", 1)[1])
    else:
        target = "sw:" + raw_target

    manager = CompositeRatbagd(2)
    config = cfg.load()
    failures = 0
    try:
        hidpp_devices = [d for d in manager.devices if isinstance(d, HidppDevice)]
        if not hidpp_devices:
            logger.debug("no unmanaged HID++ devices found")
            return 0
        for device in hidpp_devices:
            try:
                ap.activate_target(device, target, config)
                logger.info("HID++ switch OK on %s -> %s", device.name, target)
            except Exception as exc:
                failures += 1
                logger.error("HID++ switch failed on %s: %s", device.name, exc)
    finally:
        manager.close()
    return 1 if failures else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Cheddar HID++ probe/helper")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("probe", help="read-only HID++ device/feature dump")
    apply_p = sub.add_parser("apply-target", help="activate an AutoPilot target on unmanaged HID++ mice")
    apply_p.add_argument("target", help="onboard profile index or sw:<profile-name>")
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s: %(message)s",
    )
    if args.command == "probe":
        return cmd_probe(args)
    return cmd_apply_target(args)


if __name__ == "__main__":
    sys.exit(main())
