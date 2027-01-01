# SPDX-License-Identifier: GPL-2.0-or-later
#
# ghub_import.py — import profiles from a Logitech G HUB settings.db.
#
# G HUB stores a JSON document in the newest row of the `data` table. This
# module maps the subset Cheddar can express through ratbagd (DPI table,
# report rate, lighting and button/macro assignments) into Cheddar software
# profile data. Integration actions and unsupported slots are reported as
# warnings instead of being silently imported.

import copy
import json
import logging
import re
import sqlite3
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from . import autopilot_profiles as ap
from .ratbagd import RatbagdButton, RatbagdLed, normalize_modifier_macro_keys

logger = logging.getLogger(__name__)

_SYNTHETIC_PREFIX = "0f82f693-5b78-4cf5-867e-"

_MODIFIER_USAGES = {
    0xE0: "KEY_LEFTCTRL",
    0xE1: "KEY_LEFTSHIFT",
    0xE2: "KEY_LEFTALT",
    0xE3: "KEY_LEFTMETA",
    0xE4: "KEY_RIGHTCTRL",
    0xE5: "KEY_RIGHTSHIFT",
    0xE6: "KEY_RIGHTALT",
    0xE7: "KEY_RIGHTMETA",
}


class GHubImportedProfile(NamedTuple):
    name: str
    application_name: Optional[str]
    data: Dict[str, Any]
    warnings: List[str]


def _ecodes():
    try:
        from evdev import ecodes

        return ecodes.ecodes
    except Exception:
        return {}


def _usage_to_keycode(usage: int) -> Optional[int]:
    codes = _ecodes()
    name = None
    if 0x04 <= usage <= 0x1D:
        name = "KEY_" + chr(ord("A") + usage - 0x04)
    elif 0x1E <= usage <= 0x26:
        name = "KEY_" + str(usage - 0x1D)
    elif usage == 0x27:
        name = "KEY_0"
    elif usage in _MODIFIER_USAGES:
        name = _MODIFIER_USAGES[usage]
    else:
        special = {
            0x28: "KEY_ENTER",
            0x29: "KEY_ESC",
            0x2A: "KEY_BACKSPACE",
            0x2B: "KEY_TAB",
            0x2C: "KEY_SPACE",
            0x2D: "KEY_MINUS",
            0x2E: "KEY_EQUAL",
            0x2F: "KEY_LEFTBRACE",
            0x30: "KEY_RIGHTBRACE",
            0x31: "KEY_BACKSLASH",
            0x32: "KEY_102ND",
            0x33: "KEY_SEMICOLON",
            0x34: "KEY_APOSTROPHE",
            0x35: "KEY_GRAVE",
            0x36: "KEY_COMMA",
            0x37: "KEY_DOT",
            0x38: "KEY_SLASH",
            0x39: "KEY_CAPSLOCK",
            0x46: "KEY_SYSRQ",
            0x47: "KEY_SCROLLLOCK",
            0x48: "KEY_PAUSE",
            0x49: "KEY_INSERT",
            0x4A: "KEY_HOME",
            0x4B: "KEY_PAGEUP",
            0x4C: "KEY_DELETE",
            0x4D: "KEY_END",
            0x4E: "KEY_PAGEDOWN",
            0x4F: "KEY_RIGHT",
            0x50: "KEY_LEFT",
            0x51: "KEY_DOWN",
            0x52: "KEY_UP",
            0x53: "KEY_NUMLOCK",
            0x54: "KEY_KPSLASH",
            0x55: "KEY_KPASTERISK",
            0x56: "KEY_KPMINUS",
            0x57: "KEY_KPPLUS",
            0x58: "KEY_KPENTER",
            0x59: "KEY_KP1",
            0x5A: "KEY_KP2",
            0x5B: "KEY_KP3",
            0x5C: "KEY_KP4",
            0x5D: "KEY_KP5",
            0x5E: "KEY_KP6",
            0x5F: "KEY_KP7",
            0x60: "KEY_KP8",
            0x61: "KEY_KP9",
            0x62: "KEY_KP0",
            0x63: "KEY_KPDOT",
            0x64: "KEY_102ND",
        }
        name = special.get(usage)
        if name is None and 0x3A <= usage <= 0x45:
            name = "KEY_F" + str(usage - 0x39)
    code = codes.get(name) if name else None
    return int(code) if code is not None else None


def read_document(path: str) -> Dict[str, Any]:
    uri = f"file:{path}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True)
    except sqlite3.Error as e:
        raise ValueError(f"could not open {path}: {e}") from e
    try:
        columns = [row[1] for row in conn.execute("PRAGMA table_info(data)")]
        if "file" not in columns:
            raise ValueError("not a G HUB settings database (missing data.file)")
        order = "_id" if "_id" in columns else "rowid"
        row = conn.execute(
            f"SELECT file FROM data ORDER BY {order} DESC LIMIT 1"
        ).fetchone()
    except sqlite3.Error as e:
        raise ValueError(f"not a G HUB settings database: {e}") from e
    finally:
        conn.close()
    if not row or row[0] is None:
        raise ValueError("G HUB settings database has no profiles")
    raw = row[0]
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    try:
        doc = json.loads(raw)
    except ValueError as e:
        raise ValueError(f"G HUB settings document is not JSON: {e}") from e
    if not isinstance(doc, dict):
        raise ValueError("G HUB settings document is not a JSON object")
    return doc


def _device_assignments(assignments: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Group assignment cards by settings/lighting/button slot."""
    devices: Dict[str, List[Dict[str, Any]]] = {}
    for assignment in assignments:
        if not isinstance(assignment, dict):
            continue
        slot = assignment.get("slotId")
        card_id = assignment.get("cardId")
        if not isinstance(slot, str) or not isinstance(card_id, str):
            continue
        if "_" not in slot:
            continue
        device, rest = slot.split("_", 1)
        devices.setdefault(device, []).append({"rest": rest, "card_id": card_id})
    return devices


def _gshift_index(base_data: Dict[str, Any], base_index: int) -> Optional[int]:
    indices = {
        int(entry["index"])
        for entry in base_data.get("buttons", [])
        if isinstance(entry, dict) and isinstance(entry.get("index"), int)
    }
    # Cheddar's G-Shift layer mirrors a base layer separated by the phantom
    # colour-buffer slot (e.g. G600: 0..19 normal, 20 phantom, 21..40 G-Shift).
    if len(indices) < 21 or len(indices) % 2 == 0:
        return None
    base_count = (len(indices) - 1) // 2
    candidate = base_count + 1 + base_index
    if base_index < base_count and candidate in indices:
        return candidate
    return None


def _apply_mouse_settings(
    data: Dict[str, Any], mouse_settings: Dict[str, Any], warnings: List[str]
) -> None:
    table = mouse_settings.get("dpiTable")
    if isinstance(table, dict):
        levels = [
            int(v) for v in (table.get("levels") or []) if isinstance(v, (int, float))
        ]
        resolutions = sorted(
            data.get("resolutions", []), key=lambda r: r.get("index", 0)
        )
        for i, resolution in enumerate(resolutions):
            if i >= len(levels):
                break
            level = levels[i]
            values = [int(round(v)) for v in resolution.get("resolution", [800])]
            if len(values) == 1:
                resolution["resolution"] = [level]
            else:
                resolution["resolution"] = [level, level]
        active_dpi = table.get("activeDpi")
        if active_dpi is not None and active_dpi in levels:
            active_i = levels.index(active_dpi)
            for i, resolution in enumerate(resolutions):
                resolution["active"] = i == active_i
        default_dpi = table.get("defaultDpi")
        if default_dpi is not None and default_dpi in levels:
            default_i = levels.index(default_dpi)
            for i, resolution in enumerate(resolutions):
                resolution["default"] = i == default_i
        if table.get("shiftDpi") is not None:
            warnings.append("DPI shift stage is not represented in Cheddar profiles")
    rate = mouse_settings.get("reportRate")
    if isinstance(rate, dict) and isinstance(rate.get("value"), (int, float)):
        data["report_rate"] = int(rate["value"])


def _color_from_params(params: Any) -> Optional[List[int]]:
    if not isinstance(params, dict):
        return None
    color = params.get("color")
    if not isinstance(color, dict):
        return None
    try:
        return [
            max(0, min(255, int(color.get("red", 0)))),
            max(0, min(255, int(color.get("green", 0)))),
            max(0, min(255, int(color.get("blue", 0)))),
        ]
    except (TypeError, ValueError):
        return None


def _intensity(params: Any) -> Optional[int]:
    if not isinstance(params, dict) or "intensity" not in params:
        return None
    try:
        return max(0, min(100, int(round(float(params["intensity"]) * 100))))
    except (TypeError, ValueError):
        return None


def _apply_lighting(
    data: Dict[str, Any], lighting: Dict[str, Any], warnings: List[str]
) -> None:
    effects = lighting.get("effects")
    if not isinstance(effects, list):
        return
    leds = sorted(data.get("leds", []), key=lambda led: led.get("index", 0))
    for effect in effects:
        if not isinstance(effect, dict):
            continue
        zone_type = str(effect.get("zoneType") or "")
        zone_match = re.search(r"(\d+)$", zone_type)
        if zone_type in ("ZONE_PRIMARY", "ZONE_KEYS", "ZONE_MAIN"):
            zone = 0
        elif zone_type in ("ZONE_BRANDING", "ZONE_LOGO"):
            zone = 1
        elif zone_match:
            zone = int(zone_match.group(1))
        else:
            zone = 0
        target = next((led for led in leds if led.get("index") == zone), None)
        if target is None:
            if zone != 0:
                warnings.append(f"lighting zone {zone_type} is not present on this mouse")
            continue
        effect_id = str(effect.get("id") or "OFF").upper()
        if effect_id == "FIXED":
            target["mode"] = int(RatbagdLed.Mode.ON)
            target["effect_duration"] = 0
            params = effect.get("fixedParams") or {}
            color = _color_from_params(params)
            if color is not None:
                target["color"] = color
            intensity = _intensity(params)
            if intensity is not None:
                target["brightness"] = intensity
        elif effect_id == "BREATHING":
            target["mode"] = int(RatbagdLed.Mode.BREATHING)
            params = effect.get("breathingParams") or {}
            color = _color_from_params(params)
            if color is not None:
                target["color"] = color
            if isinstance(params.get("periodInMs"), (int, float)):
                target["effect_duration"] = int(params["periodInMs"])
            intensity = _intensity(params)
            if intensity is not None:
                target["brightness"] = intensity
        elif effect_id == "CYCLE":
            target["mode"] = int(RatbagdLed.Mode.CYCLE)
            params = effect.get("cycleParams") or {}
            if isinstance(params.get("periodInMs"), (int, float)):
                target["effect_duration"] = int(params["periodInMs"])
            intensity = _intensity(params)
            if intensity is not None:
                target["brightness"] = intensity
        else:
            target["mode"] = int(RatbagdLed.Mode.OFF)


def _assignment_from_builtin(card_id: str, warnings: List[str]) -> Optional[Dict[str, Any]]:
    suffix = card_id[len(_SYNTHETIC_PREFIX) :].lower()
    if len(suffix) < 4:
        warnings.append(f"{card_id}: malformed built-in function")
        return None
    try:
        kind = int(suffix[0:2], 16)
        number = int(suffix[2:4], 16)
    except ValueError:
        warnings.append(f"{card_id}: malformed built-in function")
        return None
    if kind == 0x02 and number in (1, 2, 3, 4, 5):
        return {"type": int(RatbagdButton.ActionType.BUTTON), "value": number}
    specials = {
        (0x04, 1): RatbagdButton.ActionSpecial.RESOLUTION_UP,
        (0x04, 2): RatbagdButton.ActionSpecial.RESOLUTION_DOWN,
        (0x04, 3): RatbagdButton.ActionSpecial.RESOLUTION_ALTERNATE,
        (0x04, 4): RatbagdButton.ActionSpecial.RESOLUTION_CYCLE_UP,
        (0x04, 5): RatbagdButton.ActionSpecial.RESOLUTION_DEFAULT,
        (0x09, 6): RatbagdButton.ActionSpecial.BATTERY_LEVEL,
    }
    if (kind, number) in specials:
        return {
            "type": int(RatbagdButton.ActionType.SPECIAL),
            "value": int(specials[(kind, number)]),
        }
    if kind == 0x09 and number == 7:
        return {"type": int(RatbagdButton.ActionType.NONE)}
    warnings.append(f"{card_id}: unsupported built-in function")
    return None


def _assignment_from_card(
    card_id: str, card: Optional[Dict[str, Any]], warnings: List[str]
) -> Optional[Dict[str, Any]]:
    if card_id.lower().startswith(_SYNTHETIC_PREFIX):
        return _assignment_from_builtin(card_id, warnings)
    if not isinstance(card, dict):
        warnings.append(f"{card_id}: card not found in database")
        return None
    name = str(card.get("name") or card_id)
    macro = card.get("macro")
    if not isinstance(macro, dict):
        warnings.append(f"{name}: not a macro card")
        return None
    macro_type = str(macro.get("type") or "")
    if macro_type == "KEYSTROKE":
        keystroke = macro.get("keystroke")
        if not isinstance(keystroke, dict):
            warnings.append(f"{name}: malformed keystroke")
            return None
        try:
            code_usage = int(keystroke.get("code"))
        except (TypeError, ValueError):
            warnings.append(f"{name}: missing key code")
            return None
        keycode = _usage_to_keycode(code_usage)
        if keycode is None:
            warnings.append(f"{name}: unsupported key usage {code_usage}")
            return None
        press = int(RatbagdButton.Macro.KEY_PRESS)
        release = int(RatbagdButton.Macro.KEY_RELEASE)
        modifier_keys: List[int] = []
        for mod in keystroke.get("modifiers") or []:
            try:
                mod_code = _usage_to_keycode(int(mod))
            except (TypeError, ValueError):
                mod_code = None
            if mod_code is None:
                warnings.append(f"{name}: unsupported modifier {mod}")
                return None
            modifier_keys.append(mod_code)
        keys: List[Tuple[int, int]] = []
        for mod_code in modifier_keys:
            keys.append((press, mod_code))
        keys.append((press, keycode))
        keys.append((release, keycode))
        for mod_code in reversed(modifier_keys):
            keys.append((release, mod_code))
        keys = normalize_modifier_macro_keys(keys)
        return {
            "type": int(RatbagdButton.ActionType.MACRO),
            "value": [[int(t), int(k)] for t, k in keys],
        }
    if macro_type == "ACTION":
        warnings.append(f"{name}: integration action has no Linux equivalent")
        return None
    warnings.append(f"{name}: macro type {macro_type or 'unknown'} is not imported")
    return None


def _slot_to_button_index(
    slot: str, _base_data: Dict[str, Any]
) -> Optional[Tuple[int, bool]]:
    match = re.search(r"(?:^|_)g(\d+)(?:_m\d+)?(_shifted)?$", slot)
    if not match:
        return None
    try:
        number = int(match.group(1))
    except ValueError:
        return None
    if number < 1:
        return None
    return number - 1, bool(match.group(2))


def parse_ghub_document(
    doc: Dict[str, Any],
    base_data: Dict[str, Any],
    target_profile=None,
) -> Tuple[List[GHubImportedProfile], List[str]]:
    cards = {
        str(card.get("id")): card
        for card in ((doc.get("cards") or {}).get("cards") or [])
        if isinstance(card, dict) and card.get("id")
    }
    app_names = {
        str(app.get("applicationId")): str(app.get("name"))
        for app in ((doc.get("applications") or {}).get("applications") or [])
        if isinstance(app, dict) and app.get("applicationId")
    }
    raw_profiles = (doc.get("profiles") or {}).get("profiles") or []
    imported: List[GHubImportedProfile] = []
    all_warnings: List[str] = []
    for profile in raw_profiles:
        if not isinstance(profile, dict):
            continue
        profile_id = str(profile.get("id") or "")
        app_id = profile.get("applicationId")
        app_name = app_names.get(str(app_id)) if app_id is not None else None
        is_desktop = app_name == "APPLICATION_NAME_DESKTOP" or app_id == profile_id
        raw_name = str(profile.get("name") or "PROFILE_NAME_DEFAULT")
        if raw_name == "PROFILE_NAME_DEFAULT":
            if is_desktop:
                name = "Desktop"
            elif app_name and not app_name.startswith("APPLICATION_NAME_"):
                name = app_name
            else:
                name = f"G HUB Profile {len(imported) + 1}"
        else:
            name = raw_name
        if app_name and app_name.startswith("APPLICATION_NAME_"):
            app_label = None
        else:
            app_label = app_name
        data = copy.deepcopy(base_data)
        data.pop("locked", None)
        warnings: List[str] = []
        assignment_groups = _device_assignments(profile.get("assignments") or [])
        for _device, assignments in assignment_groups.items():
            for assignment in assignments:
                rest = assignment["rest"]
                card_id = assignment["card_id"]
                card = cards.get(card_id)
                if rest == "mouse_settings":
                    settings = (card or {}).get("mouseSettings")
                    if isinstance(settings, dict):
                        _apply_mouse_settings(data, settings, warnings)
                    else:
                        warnings.append(f"{card_id}: mouse settings card missing")
                elif rest.startswith("lighting_setting"):
                    settings = (card or {}).get("firmwareLightingSettings")
                    if isinstance(settings, dict):
                        _apply_lighting(data, settings, warnings)
                    else:
                        warnings.append(f"{card_id}: lighting card missing")
                else:
                    parsed = _slot_to_button_index(rest, data)
                    if parsed is None:
                        warnings.append(f"{rest}: unsupported slot")
                        continue
                    base_index, shifted = parsed
                    button_index = base_index
                    if shifted:
                        gshift_index = _gshift_index(data, base_index)
                        if gshift_index is None:
                            warnings.append(
                                f"{rest}: G-Shift slot not available on this mouse"
                            )
                            continue
                        button_index = gshift_index
                    buttons = {
                        int(entry["index"]): entry
                        for entry in data.get("buttons", [])
                        if isinstance(entry, dict) and isinstance(entry.get("index"), int)
                    }
                    if button_index not in buttons:
                        warnings.append(f"{rest}: button is not present on this mouse")
                        continue
                    assignment_data = _assignment_from_card(card_id, card, warnings)
                    if assignment_data is None:
                        continue
                    buttons[button_index].update(assignment_data)
        if target_profile is not None:
            try:
                ap._require_primary_click(data, target_profile)
            except ValueError as e:
                warnings.append(str(e))
                all_warnings.extend(f"{name}: {w}" for w in warnings)
                continue
        all_warnings.extend(f"{name}: {w}" for w in warnings)
        imported.append(
            GHubImportedProfile(name[:80], app_label, data, warnings)
        )
    return imported, all_warnings


def read_ghub_profiles(
    path: str, base_data: Dict[str, Any], target_profile=None
) -> Tuple[List[GHubImportedProfile], List[str]]:
    doc = read_document(path)
    return parse_ghub_document(doc, base_data, target_profile)
