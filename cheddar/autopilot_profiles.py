# SPDX-License-Identifier: GPL-2.0-or-later
#
# autopilot_profiles.py — part of Cheddar AutoPilot fork
#
# Software profiles, the trick behind G HUB's "unlimited profiles": the mouse
# only has a few onboard slots, so extra profiles live on the PC as JSON and
# get written into a designated onboard slot right before activating it.
#
# A software profile captures everything Cheddar can configure on a profile:
# report rate, resolutions, every button mapping (including macros) and LEDs.
# Store: ~/.config/cheddar/autopilot_profiles.json  {name: profile-data}

import copy
import json
import logging
import os
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple, Union

from .ratbagd import (
    RatbagdButton,
    RatbagdDevice,
    RatbagdMacro,
    RatbagdProfile,
    normalize_modifier_macro_keys,
)

logger = logging.getLogger(__name__)

_STORE_DIR = os.path.expanduser("~/.config/cheddar")
_STORE_FILE = os.path.join(_STORE_DIR, "autopilot_profiles.json")
# Records which user profile (if any) is currently written on the scratch
# slot, so the GUI can label it by name even when the daemon did the switch.
_STATE_FILE = os.path.join(_STORE_DIR, "autopilot_state.json")

# Rule targets: an int selects an onboard profile by index; "sw:<name>"
# selects a stored software profile.
SW_PREFIX = "sw:"
RuleTarget = Union[int, str]
LOCK_SECTIONS = ("buttons", "dpi", "leds", "rate")
PROFILE_EXPORT_FORMAT = "cheddar-profile"
PROFILE_EXPORT_VERSION = 1


# ── Store ──────────────────────────────────────────────────────────────────────


def load_store() -> Dict[str, Dict]:
    try:
        with open(_STORE_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_store(store: Dict[str, Dict]) -> None:
    os.makedirs(_STORE_DIR, exist_ok=True)
    try:
        with open(_STORE_FILE, "w", encoding="utf-8") as f:
            json.dump(store, f, indent=2, ensure_ascii=False)
    except OSError as e:
        logger.error("could not save software profiles: %s", e)


def unique_profile_name(store: Dict[str, Dict], base: str) -> str:
    base = (base or "Imported Profile").strip() or "Imported Profile"
    if base not in store:
        return base
    index = 2
    while f"{base} ({index})" in store:
        index += 1
    return f"{base} ({index})"


def validate_profile_data(data: Any) -> Dict[str, Any]:
    """Validate and normalize the parts of a profile Cheddar can apply."""
    if not isinstance(data, dict):
        raise ValueError("profile data must be a JSON object")
    if data.get("version", 1) != 1:
        raise ValueError("unsupported profile version")
    if not isinstance(data.get("resolutions", []), list):
        raise ValueError("resolutions must be a list")
    if not isinstance(data.get("buttons", []), list):
        raise ValueError("buttons must be a list")
    if not isinstance(data.get("leds", []), list):
        raise ValueError("leds must be a list")
    for group, keys in (
        ("resolutions", ("index", "resolution")),
        ("buttons", ("index", "type")),
        ("leds", ("index",)),
    ):
        for entry in data.get(group, []):
            if not isinstance(entry, dict) or not all(k in entry for k in keys):
                raise ValueError(f"invalid {group} entry")
            if not isinstance(entry.get("index"), int):
                raise ValueError(f"invalid {group} index")
    for entry in data.get("resolutions", []):
        resolution = entry.get("resolution")
        if (
            not isinstance(resolution, list)
            or not resolution
            or not all(isinstance(v, (int, float)) for v in resolution)
        ):
            raise ValueError("invalid resolution value")
    for entry in data.get("buttons", []):
        if not isinstance(entry.get("type"), int):
            raise ValueError("invalid button action type")
    locked = data.get("locked")
    if locked is not None:
        if not isinstance(locked, dict):
            raise ValueError("locked must be an object")
        for key, value in locked.items():
            if key not in LOCK_SECTIONS or not isinstance(value, bool):
                raise ValueError(f"invalid lock entry: {key}")
    return data


def serialize_profile_export(name: str, data: Dict[str, Any]) -> str:
    validate_profile_data(data)
    return json.dumps(
        {
            "format": PROFILE_EXPORT_FORMAT,
            "version": PROFILE_EXPORT_VERSION,
            "name": name,
            "profile": data,
        },
        indent=2,
        ensure_ascii=False,
    )


def parse_profile_export(text: str) -> Tuple[str, Dict[str, Any]]:
    try:
        doc = json.loads(text)
    except ValueError as e:
        raise ValueError(f"invalid JSON: {e}") from e
    if not isinstance(doc, dict):
        raise ValueError("profile file must be a JSON object")
    if doc.get("format") == PROFILE_EXPORT_FORMAT:
        if doc.get("version", PROFILE_EXPORT_VERSION) != PROFILE_EXPORT_VERSION:
            raise ValueError("unsupported profile export version")
        profile = doc.get("profile")
        validate_profile_data(profile)
        name = str(doc.get("name") or "Imported Profile")
        return name, profile
    # Also accept a plain captured profile object.
    validate_profile_data(doc)
    return "Imported Profile", doc


def add_imported_profile(
    suggested_name: str,
    data: Dict[str, Any],
    *,
    device=None,
) -> str:
    validate_profile_data(data)
    if device is not None:
        _require_primary_click(data, device.active_profile)
    store = load_store()
    name = unique_profile_name(store, suggested_name)
    store[name] = copy.deepcopy(data)
    save_store(store)
    return name


def duplicate_profile(name: str) -> Optional[str]:
    store = load_store()
    if name not in store:
        return None
    new_name = unique_profile_name(store, f"{name} copy")
    store[new_name] = copy.deepcopy(store[name])
    save_store(store)
    return new_name


def get_profile_locks(name: Optional[str]) -> Dict[str, bool]:
    if not name:
        return {}
    data = load_store().get(name)
    if not isinstance(data, dict):
        return {}
    locks = data.get("locked")
    if not isinstance(locks, dict):
        return {}
    return {key: True for key in LOCK_SECTIONS if locks.get(key)}


def set_profile_lock(name: str, section: str, locked: bool) -> bool:
    if section not in LOCK_SECTIONS:
        raise ValueError(f"unknown lock section: {section}")
    store = load_store()
    data = store.get(name)
    if not isinstance(data, dict):
        return False
    locks = dict(data.get("locked") or {})
    if locked:
        locks[section] = True
    else:
        locks.pop(section, None)
    if locks:
        data["locked"] = locks
    else:
        data.pop("locked", None)
    save_store(store)
    return True


def active_user_profile() -> Optional[str]:
    """Name of the user profile currently on the scratch slot, or None if an
    onboard profile is active. Written by activate_target(), so the GUI sees
    switches the daemon made too."""
    try:
        with open(_STATE_FILE, encoding="utf-8") as f:
            name = json.load(f).get("active_user_profile")
        return name if isinstance(name, str) else None
    except (OSError, ValueError):
        return None


def _set_active_user_profile(name: Optional[str]) -> None:
    os.makedirs(_STORE_DIR, exist_ok=True)
    try:
        with open(_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump({"active_user_profile": name}, f)
    except OSError as e:
        logger.error("could not save autopilot state: %s", e)


# ── Capture ────────────────────────────────────────────────────────────────────


def capture_profile(profile: RatbagdProfile) -> Dict[str, Any]:
    """Serialize an onboard profile's full configuration."""
    data: Dict[str, Any] = {"version": 1}

    data["report_rate"] = profile.report_rate

    resolutions: List[Dict] = []
    for res in profile.resolutions:
        resolutions.append(
            {
                "index": res.index,
                "resolution": [int(round(v)) for v in res.resolution],
                "active": bool(res.is_active),
                "default": bool(res.is_default),
                "disabled": bool(res.is_disabled),
            }
        )
    data["resolutions"] = resolutions

    buttons: List[Dict] = []
    for btn in profile.buttons:
        t = btn.action_type
        entry: Dict[str, Any] = {"index": btn.index, "type": int(t)}
        if t == RatbagdButton.ActionType.BUTTON:
            entry["value"] = btn.mapping
        elif t == RatbagdButton.ActionType.KEY:
            entry["value"] = btn.key
        elif t == RatbagdButton.ActionType.SPECIAL:
            entry["value"] = int(btn.special)
        elif t == RatbagdButton.ActionType.MACRO:
            entry["value"] = [list(k) for k in btn.macro.keys]
        buttons.append(entry)
    data["buttons"] = buttons

    leds: List[Dict] = []
    for led in profile.leds:
        leds.append(
            {
                "index": led.index,
                "mode": int(led.mode),
                "color": [int(round(c)) for c in (led.color or (0, 0, 0))],
                "effect_duration": int(round(led.effect_duration or 0)),
                "brightness": int(round(led.brightness or 0)),
            }
        )
    data["leds"] = leds

    return data


def capture_profile_for_store(
    profile: RatbagdProfile, existing: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    data = capture_profile(profile)
    if isinstance(existing, dict) and isinstance(existing.get("locked"), dict):
        locks = {
            key: True
            for key, value in existing["locked"].items()
            if key in LOCK_SECTIONS and value
        }
        if locks:
            data["locked"] = locks
    return data


def _button_entry_from_data(entry: Dict[str, Any]) -> Dict[str, Any]:
    result = {"index": int(entry["index"]), "type": int(entry["type"])}
    if "value" in entry:
        result["value"] = entry["value"]
    return result


def _button_entry_from_live(button) -> Dict[str, Any]:
    t = button.action_type
    entry = {"index": int(button.index), "type": int(t)}
    if t == RatbagdButton.ActionType.BUTTON:
        entry["value"] = button.mapping
    elif t == RatbagdButton.ActionType.KEY:
        entry["value"] = button.key
    elif t == RatbagdButton.ActionType.SPECIAL:
        entry["value"] = int(button.special)
    elif t == RatbagdButton.ActionType.MACRO:
        entry["value"] = [list(k) for k in button.macro.keys]
    return entry


def _is_primary_click_entry(entry: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(entry, dict):
        return False
    if entry.get("type") != int(RatbagdButton.ActionType.BUTTON):
        return False
    try:
        return int(entry.get("value")) in (1, 2)
    except (TypeError, ValueError):
        return False


def primary_click_preserved(data: Dict[str, Any], profile) -> bool:
    """A mouse profile must keep at least one left/right primary click."""
    buttons = list(getattr(profile, "buttons", None) or [])
    by_index = {getattr(b, "index", None): b for b in buttons}
    if 0 not in by_index or 1 not in by_index:
        return True
    incoming = {
        int(entry["index"]): _button_entry_from_data(entry)
        for entry in data.get("buttons", [])
        if isinstance(entry, dict) and isinstance(entry.get("index"), int)
    }
    for index in (0, 1):
        entry = incoming.get(index)
        if entry is None:
            entry = _button_entry_from_live(by_index[index])
        if _is_primary_click_entry(entry):
            return True
    return False


def _require_primary_click(data: Dict[str, Any], profile) -> None:
    if not primary_click_preserved(data, profile):
        raise ValueError("profile would leave the mouse without a primary click")


def _device_slug(device) -> str:
    name = str(
        getattr(device, "name", None)
        or getattr(device, "model", None)
        or "device"
    ).lower()
    match = re.search(r"\bg\d+[a-z0-9]*\b", name)
    if match:
        return match.group(0)
    slug = re.sub(r"[^a-z0-9]+", "-", name).strip("-")
    return slug or "device"


def backup_dir() -> str:
    return os.path.join(_STORE_DIR, "backups")


def onboard_backup_path(device, profile_index: int) -> str:
    return os.path.join(
        backup_dir(),
        f"{_device_slug(device)}-onboard-profile-{int(profile_index)}.json",
    )


def load_onboard_backup(device, profile_index: int) -> Optional[Dict[str, Any]]:
    data = None
    try:
        with open(onboard_backup_path(device, profile_index), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def backup_onboard_profile_if_needed(device, profile) -> Optional[str]:
    """Keep the original scratch-slot configuration before first overwrite."""
    path = onboard_backup_path(device, profile.index)
    if os.path.exists(path):
        return path
    refresh = getattr(profile, "refresh_from_dbus", None)
    if callable(refresh):
        try:
            refresh()
        except Exception as e:
            logger.debug("could not refresh profile before backup: %s", e)
    data = capture_profile(profile)
    try:
        os.makedirs(backup_dir(), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        logger.info("backed up onboard profile %s to %s", profile.index, path)
    except OSError as e:
        logger.error("could not back up onboard profile %s: %s", profile.index, e)
        return None
    return path


def restore_onboard_backup(device, profile_index: int) -> bool:
    data = load_onboard_backup(device, profile_index)
    if data is None:
        raise FileNotFoundError(
            f"no onboard backup for profile {profile_index}"
        )
    validate_profile_data(data)
    for profile in device.profiles:
        if profile.index != profile_index:
            continue
        _require_primary_click(data, profile)
        apply_profile(data, profile)
        try:
            ensure_valid_active_resolution(profile)
        except Exception as e:
            logger.error("could not heal active resolution: %s", e)
        profile.set_active()
        device.commit()
        if getattr(profile, "_dirty", False):
            profile._dirty = False
            try:
                profile.notify("dirty")
            except Exception:
                pass
        _set_active_user_profile(None)
        schedule_settled_recommit(device, profile_index)
        return True
    raise IndexError(f"profile {profile_index} not found on {device.name}")


# ── Apply ──────────────────────────────────────────────────────────────────────


def apply_profile(data: Dict[str, Any], profile: RatbagdProfile) -> None:
    """Write a captured configuration into an onboard profile slot.

    Only touches properties that differ from the current state, avoiding
    saturating ratbagd and mouse firmware EEPROM writes with dozens of
    redundant D-Bus calls on profile switches. The caller commits.
    """
    refresh = getattr(profile, "refresh_from_dbus", None)
    if callable(refresh):
        try:
            refresh()
        except Exception as e:
            logger.debug("could not refresh profile from D-Bus before apply: %s", e)

    validate_profile_data(data)
    _require_primary_click(data, profile)
    locked = data.get("locked") if isinstance(data.get("locked"), dict) else {}

    if not locked.get("rate"):
        rate = data.get("report_rate")
        rates = profile.report_rates or []
        if rate and (rate in rates or not rates):
            target_rate = int(round(rate))
            if getattr(profile, "report_rate", None) != target_rate:
                profile.report_rate = target_rate

    by_index = {r["index"]: r for r in data.get("resolutions", [])}
    if not locked.get("dpi"):
        for res in profile.resolutions:
            want = by_index.get(res.index)
            if want is None:
                continue
            target = tuple(int(round(v)) for v in want["resolution"])
            if len(target) == len(res.resolution) and tuple(res.resolution) != target:
                res.resolution = target
            want_disabled = bool(want.get("disabled", False))
            if want_disabled != getattr(res, "is_disabled", False) and (
                res.CAP_DISABLE in res.capabilities or not want_disabled
            ):
                res.set_disabled(want_disabled)
            if want.get("default") and not getattr(res, "is_default", False):
                res.set_default()
            if want.get("active") and not getattr(res, "is_active", False):
                res.set_active()

    by_index = {b["index"]: b for b in data.get("buttons", [])}
    if not locked.get("buttons"):
        for btn in profile.buttons:
            want = by_index.get(btn.index)
            if want is None:
                continue
            t = want["type"]
            value = want.get("value")
            current_type = getattr(btn, "action_type", None)
            is_dis = getattr(btn, "disabled", False)

            if t == int(RatbagdButton.ActionType.NONE):
                if not is_dis:
                    btn.disable()
            elif t == int(RatbagdButton.ActionType.BUTTON):
                val = int(value)
                if is_dis or current_type != RatbagdButton.ActionType.BUTTON or getattr(btn, "mapping", None) != val:
                    btn.mapping = val
            elif t == int(RatbagdButton.ActionType.KEY):
                val = int(value)
                if is_dis or current_type != RatbagdButton.ActionType.KEY or getattr(btn, "key", None) != val:
                    btn.key = val
            elif t == int(RatbagdButton.ActionType.SPECIAL):
                val = int(value)
                if is_dis or current_type != RatbagdButton.ActionType.SPECIAL or getattr(btn, "special", None) != val:
                    btn.special = val
            elif t == int(RatbagdButton.ActionType.MACRO):
                keys = [(int(k[0]), int(k[1])) for k in value or []]
                keys = [tuple(k) for k in normalize_modifier_macro_keys(keys)]
                current_macro = getattr(btn, "macro", None)
                current_keys = []
                if current_macro is not None:
                    current_keys = [tuple(k) for k in getattr(current_macro, "keys", [])]
                if is_dis or current_type != RatbagdButton.ActionType.MACRO or current_keys != keys:
                    macro = RatbagdMacro()
                    for ktype, kval in keys:
                        macro.append(ktype, kval)
                    btn.macro = macro

    by_index = {led_d["index"]: led_d for led_d in data.get("leds", [])}
    if not locked.get("leds"):
        for led in profile.leds:
            want = by_index.get(led.index)
            if want is None:
                continue
            modes = led.modes or []
            if want.get("mode") is not None and (want["mode"] in modes or not modes):
                mode_val = int(want["mode"])
                if getattr(led, "mode", None) != mode_val:
                    led.mode = mode_val
            if want.get("color") is not None:
                color_val = tuple(int(round(c)) for c in want["color"])
                current_color = getattr(led, "color", None)
                if current_color is None or tuple(current_color) != color_val:
                    led.color = color_val
            if want.get("effect_duration") is not None:
                dur_val = int(round(want["effect_duration"]))
                if getattr(led, "effect_duration", None) != dur_val:
                    led.effect_duration = dur_val
            if want.get("brightness") is not None:
                br_val = int(round(want["brightness"]))
                if getattr(led, "brightness", None) != br_val:
                    led.brightness = br_val


# ── Active-resolution healing ────────────────────────────────────────────────


def ensure_valid_active_resolution(profile) -> bool:
    """Make sure the profile has exactly one usable active DPI stage.

    After a profile switch the newly active profile may have no active
    resolution at all (or point at a disabled one); on the hardware the
    DPI-cycle button then appears dead until something re-asserts a
    valid stage. Picks the current active one if usable, else the
    default one if enabled, else the first enabled one.

    Returns True if it changed anything (the caller should commit).
    Works duck-typed on both RatbagdProfile and test doubles.
    """
    resolutions = list(profile.resolutions or [])
    if not resolutions:
        return False
    try:
        active = profile.active_resolution
    except Exception:
        active = None
    if (
        active is not None
        and active in resolutions
        and not active.is_disabled
        and active.is_active
        and all(not r.is_active for r in resolutions if r is not active)
    ):
        return False
    target = None
    if active is not None and active in resolutions and not active.is_disabled:
        target = active
    else:
        for res in resolutions:
            if res.is_default and not res.is_disabled:
                target = res
                break
        if target is None:
            for res in resolutions:
                if not res.is_disabled:
                    target = res
                    break
    if target is None:
        return False
    if target.is_active and all(
        not r.is_active for r in resolutions if r is not target
    ):
        return False
    target.set_active()
    return True


# ── Rule-target activation (shared by the GUI page and the daemon) ────────────


def schedule_settled_recommit(
    device, expected_index: int, delay: float = 2.0
) -> None:
    """Re-commit a profile switch once the mouse has settled.

    Proven by live G600 debugging: the Commit issued immediately after
    Profile.SetActive is lost by the firmware (the on-mouse DPI-cycle
    button stays dead even though ratbagd reports everything correct),
    while a second Commit issued a couple of seconds later — e.g. the
    manual "Apply" for a pending IsDirty at GUI startup — unwedges it.
    Fires once; skips if the device moved to another profile meanwhile.
    Daemon thread so it never blocks interpreters/tests on exit.
    Works duck-typed on RatbagdDevice and test doubles.
    """

    def _cb() -> None:
        try:
            active = device.active_profile
            if active is not None and active.index == expected_index:
                device.commit()
                logger.info(
                    "settled re-commit for profile %s done", expected_index
                )
        except Exception as e:
            logger.error("settled re-commit failed: %s", e)

    t = threading.Timer(delay, _cb)
    t.daemon = True
    t.start()


def is_software_target(target: RuleTarget) -> bool:
    return isinstance(target, str) and target.startswith(SW_PREFIX)


def target_label(target: RuleTarget) -> str:
    """Human-readable name of a rule target (software profile name as-is;
    onboard targets are labeled by the caller, which knows the device)."""
    return target[len(SW_PREFIX) :] if is_software_target(target) else str(target)


def scratch_slot_for(device: RatbagdDevice, config: Dict) -> int:
    """The onboard slot software profiles get written into. Defaults to the
    last slot; override with "scratch_slot" in autopilot.json."""
    n = len(device.profiles)
    if n == 0:
        return 0
    slot = config.get("scratch_slot")
    if isinstance(slot, int) and 0 <= slot < n:
        return slot
    return n - 1


def activate_target(device: RatbagdDevice, target: RuleTarget, config: Dict) -> None:
    """Switch the device to a rule target: activate an onboard profile, or
    write a software profile into the scratch slot and activate that.
    Raises on unknown software profiles; the caller reports errors."""
    if not device.profiles:
        raise IndexError(f"Device {device.name} has no profiles")

    if is_software_target(target):
        name = target[len(SW_PREFIX) :]
        data = load_store().get(name)
        if data is None:
            raise KeyError(f"software profile '{name}' does not exist")
        slot = scratch_slot_for(device, config)
        for profile in device.profiles:
            if profile.index == slot:
                backup_onboard_profile_if_needed(device, profile)
                applied = False
                try:
                    apply_profile(data, profile)
                    applied = True
                    try:
                        ensure_valid_active_resolution(profile)
                    except Exception as e:
                        logger.error("could not heal active resolution: %s", e)
                    _set_active_user_profile(name)
                    profile.set_active()
                    device.commit()
                except Exception:
                    if applied:
                        backup = load_onboard_backup(device, slot)
                        if backup is not None:
                            try:
                                apply_profile(backup, profile)
                            except Exception as rollback_error:
                                logger.error(
                                    "could not roll back scratch profile: %s",
                                    rollback_error,
                                )
                    raise
                if getattr(profile, "_dirty", False):
                    profile._dirty = False
                    try:
                        profile.notify("dirty")
                    except Exception:
                        pass
                schedule_settled_recommit(device, slot)
                logger.info("software profile '%s' -> slot %d", name, slot)
                return
        raise IndexError(f"scratch slot {slot} not found")

    index = int(target)
    for profile in device.profiles:
        if profile.index == index:
            # NOTE: the Commit IS required here (verified with live dumps
            # on a G600): Profile.SetActive alone only flips ratbagd's
            # in-memory IsActive flag, but the mouse hardware stays on the
            # previous profile — so a DPI button that only exists on the
            # requested profile appears dead. Commit flushes to hardware.
            _set_active_user_profile(None)
            profile.set_active()
            try:
                ensure_valid_active_resolution(profile)
            except Exception as e:
                logger.error("could not heal active resolution: %s", e)
            device.commit()
            if getattr(profile, "_dirty", False):
                profile._dirty = False
                try:
                    profile.notify("dirty")
                except Exception:
                    pass
            schedule_settled_recommit(device, index)
            return
    raise IndexError(f"profile {index} not found on {device.name}")
