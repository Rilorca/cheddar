# SPDX-License-Identifier: GPL-2.0-or-later
#
# game_catalog.py — runtime cache of Logitech G HUB's public game command
# catalog, and translation of its named keystrokes to ratbagd macros.
#
# The catalog is fetched from Logitech's public CDN at runtime and cached
# locally. No Logitech files are bundled with Cheddar.

import http.client
import json
import logging
import os
import re
import socket
import ssl
import tempfile
import threading
import time
import urllib.parse
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from .ratbagd import RatbagdButton, RatbagdMacro, MODIFIER_KEYCODES, normalize_modifier_macro_keys

logger = logging.getLogger(__name__)

UPDATE_URL = (
    "https://gamesapps-assets.ghub.logitechg.com/v1/channels/public/update_apps.json"
)
ASSET_BASE_URL = "https://gamesapps-assets.ghub.logitechg.com/"
CACHE_TTL_SECONDS = 24 * 3600
FETCH_TIMEOUT = 15

_lock = threading.Lock()
_entries: Optional[List[Dict[str, Any]]] = None
_indexes: Optional[Tuple[Dict[str, Dict], Dict[str, Dict], Dict[str, Dict]]] = None
_refresh_thread: Optional[threading.Thread] = None


class GameAction(NamedTuple):
    name: str
    category: str
    keystrokes: Tuple[str, ...]
    macro_keys: Tuple[Tuple[int, int], ...]


def _create_preferred_socket(host: str, port: int, timeout: float) -> socket.socket:
    """Connect preferring IPv4; an unreachable IPv6 route must not stall."""
    last_error: Optional[OSError] = None
    for family in (socket.AF_INET, socket.AF_INET6):
        try:
            infos = socket.getaddrinfo(host, port, family, socket.SOCK_STREAM)
        except OSError as e:
            last_error = e
            continue
        for af, socktype, proto, _canon, sockaddr in infos:
            sock = socket.socket(af, socktype, proto)
            sock.settimeout(timeout)
            try:
                sock.connect(sockaddr)
                return sock
            except OSError as e:
                last_error = e
                sock.close()
    raise last_error or OSError("could not resolve address")


class _IPv4HTTPConnection(http.client.HTTPConnection):
    def connect(self):
        self.sock = _create_preferred_socket(self.host, self.port, self.timeout)


class _IPv4HTTPSConnection(http.client.HTTPSConnection):
    def connect(self):
        sock = _create_preferred_socket(self.host, self.port, self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def _fetch_json(url: str, timeout: float = FETCH_TIMEOUT) -> Any:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme == "https":
        conn = _IPv4HTTPSConnection(
            parsed.hostname,
            parsed.port or 443,
            timeout=timeout,
            context=ssl.create_default_context(),
        )
    else:
        conn = _IPv4HTTPConnection(
            parsed.hostname, parsed.port or 80, timeout=timeout
        )
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    try:
        conn.request(
            "GET",
            path,
            headers={"User-Agent": "Cheddar/0.8", "Accept": "application/json"},
        )
        response = conn.getresponse()
        body = response.read()
        if response.status >= 400:
            raise ValueError(f"HTTP {response.status} fetching {url}")
        return json.loads(body.decode("utf-8"))
    finally:
        conn.close()


def cache_dir() -> str:
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, "cheddar", "ghub_catalog")


def _cache_paths() -> Tuple[str, str, str]:
    directory = cache_dir()
    return (
        os.path.join(directory, "meta.json"),
        os.path.join(directory, "update.json"),
        os.path.join(directory, "applications.json"),
    )


def _read_json(path: str) -> Any:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _write_json_atomic(path: str, data: Any) -> None:
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _entry_from_doc(doc: Any) -> Optional[List[Dict[str, Any]]]:
    if not isinstance(doc, dict):
        return None
    apps = doc.get("applications")
    if not isinstance(apps, list):
        return None
    return [a for a in apps if isinstance(a, dict)]


def _load_entries(entries: List[Dict[str, Any]]) -> None:
    global _entries, _indexes
    steam: Dict[str, Dict] = {}
    exes: Dict[str, Dict] = {}
    names: Dict[str, Dict] = {}

    def add(mapping: Dict[str, Dict], key: str, entry: Dict) -> None:
        key = (key or "").strip().lower()
        if key:
            mapping.setdefault(key, entry)

    for entry in entries:
        for detection in entry.get("detection") or []:
            if not isinstance(detection, dict):
                continue
            for kind, info in detection.items():
                if not isinstance(info, dict):
                    continue
                if kind == "steam":
                    appid = info.get("appId")
                    if appid is not None:
                        add(steam, str(appid), entry)
                elif kind in ("winRegistry", "executable", "registry"):
                    exe = info.get("executable")
                    if exe:
                        add(exes, os.path.basename(str(exe)), entry)
                # Other launchers are matched through the game name below.
        add(names, _normalize(entry.get("name", "")), entry)
        add(names, _normalize(entry.get("name", "").replace("®", "").replace("™", "")), entry)
    _entries = entries
    _indexes = (steam, exes, names)


def _ensure_loaded() -> List[Dict[str, Any]]:
    global _entries
    if _entries is not None:
        return _entries
    _, _, apps_path = _cache_paths()
    doc = _read_json(apps_path)
    entries = _entry_from_doc(doc)
    if entries is not None:
        _load_entries(entries)
        return _entries
    _load_entries([])
    return _entries


def _normalize(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def _is_stale() -> bool:
    meta_path, _, apps_path = _cache_paths()
    meta = _read_json(meta_path)
    if not isinstance(meta, dict) or not os.path.isfile(apps_path):
        return True
    fetched = meta.get("fetched_at", 0)
    try:
        fetched = float(fetched)
    except (TypeError, ValueError):
        return True
    return time.time() - fetched > CACHE_TTL_SECONDS


def refresh(force: bool = False) -> bool:
    """Fetch the catalog if the cache is missing/stale (or force=True).

    Returns True when new catalog data was loaded. Network and parse errors
    are logged and leave the existing cache untouched.
    """
    if not force and not _is_stale():
        _ensure_loaded()
        return False
    meta_path, update_path, apps_path = _cache_paths()
    meta = _read_json(meta_path)
    if not isinstance(meta, dict):
        meta = {}
    try:
        update = _fetch_json(UPDATE_URL)
        if not isinstance(update, dict):
            raise ValueError("invalid update_apps.json")
        update_data = update
        version = str(update.get("version") or "")
        app_path = str(update.get("applicationPath") or "")
        if not app_path:
            raise ValueError("update_apps.json has no applicationPath")
        same_version = (
            version
            and version == meta.get("version")
            and app_path == meta.get("application_path")
            and os.path.isfile(apps_path)
        )
        if same_version:
            _write_json_atomic(
                meta_path,
                {
                    "version": version,
                    "application_path": app_path,
                    "fetched_at": time.time(),
                },
            )
            _ensure_loaded()
            return False
        url = app_path
        if not url.startswith("http://") and not url.startswith("https://"):
            url = ASSET_BASE_URL + url.lstrip("/")
        doc = _fetch_json(url)
        entries = _entry_from_doc(doc)
        if entries is None:
            raise ValueError("applications.json has no applications list")
        _write_json_atomic(apps_path, doc)
        _write_json_atomic(update_path, update_data)
        _write_json_atomic(
            meta_path,
            {
                "version": version,
                "application_path": app_path,
                "fetched_at": time.time(),
            },
        )
        with _lock:
            _load_entries(entries)
        logger.info("game catalog updated: %s (%d applications)", version, len(entries))
        return True
    except Exception as e:
        logger.debug("could not refresh game catalog: %s", e)
        _ensure_loaded()
        return False


def start() -> None:
    """Load the cache immediately and refresh it in a background thread."""
    global _refresh_thread
    _ensure_loaded()
    if not _is_stale():
        return
    with _lock:
        if _refresh_thread is not None and _refresh_thread.is_alive():
            return
        _refresh_thread = threading.Thread(
            target=refresh, name="CheddarGameCatalog", daemon=True
        )
        _refresh_thread.start()


def _resolve_token(token: str) -> Optional[int]:
    try:
        from evdev import ecodes
    except Exception:
        return None
    aliases = {
        "SPACEBAR": "KEY_SPACE",
        "ESCAPE": "KEY_ESC",
        "ENTER": "KEY_ENTER",
        "TAB": "KEY_TAB",
        "BACKSPACE": "KEY_BACKSPACE",
        "CAPSLOCK": "KEY_CAPSLOCK",
        "UP": "KEY_UP",
        "DOWN": "KEY_DOWN",
        "LEFT": "KEY_LEFT",
        "RIGHT": "KEY_RIGHT",
        "PAGEUP": "KEY_PAGEUP",
        "PAGEDOWN": "KEY_PAGEDOWN",
        "HOME": "KEY_HOME",
        "END": "KEY_END",
        "INSERT": "KEY_INSERT",
        "DELETE": "KEY_DELETE",
        "PRINTSCREEN": "KEY_SYSRQ",
        "SCROLLLOCK": "KEY_SCROLLLOCK",
        "PAUSE": "KEY_PAUSE",
        "LCTRL": "KEY_LEFTCTRL",
        "RCTRL": "KEY_RIGHTCTRL",
        "LSHIFT": "KEY_LEFTSHIFT",
        "RSHIFT": "KEY_RIGHTSHIFT",
        "LALT": "KEY_LEFTALT",
        "RALT": "KEY_RIGHTALT",
        "LGUI": "KEY_LEFTMETA",
        "RGUI": "KEY_RIGHTMETA",
        "MINUS": "KEY_MINUS",
        "EQUAL": "KEY_EQUAL",
        "LBRACKET": "KEY_LEFTBRACE",
        "RBRACKET": "KEY_RIGHTBRACE",
        "BACKSLASH": "KEY_BACKSLASH",
        "COMMA": "KEY_COMMA",
        "PERIOD": "KEY_DOT",
        "SLASH": "KEY_SLASH",
        "SEMICOLON": "KEY_SEMICOLON",
        "QUOTE": "KEY_APOSTROPHE",
        "TILDE": "KEY_GRAVE",
        "NUMLOCK": "KEY_NUMLOCK",
        "NUM0": "KEY_KP0",
        "NUM1": "KEY_KP1",
        "NUM2": "KEY_KP2",
        "NUM3": "KEY_KP3",
        "NUM4": "KEY_KP4",
        "NUM5": "KEY_KP5",
        "NUM6": "KEY_KP6",
        "NUM7": "KEY_KP7",
        "NUM8": "KEY_KP8",
        "NUM9": "KEY_KP9",
        "NUMPLUS": "KEY_KPPLUS",
        "NUMMINUS": "KEY_KPMINUS",
        "NUMPERIOD": "KEY_KPDOT",
        "NUMSLASH": "KEY_KPSLASH",
        "NUMSTAR": "KEY_KPASTERISK",
        "NUMENTER": "KEY_KPENTER",
        "NON_US_SLASH": "KEY_102ND",
        "MAIL": "KEY_MAIL",
    }
    name = aliases.get(token)
    if name is None:
        if len(token) == 1 and token.isalnum():
            name = "KEY_" + token.upper()
        elif re.fullmatch(r"F\d{1,2}", token):
            name = "KEY_" + token
        else:
            return None
    code = ecodes.ecodes.get(name)
    return int(code) if code is not None else None


def macro_keys_for_keystrokes(
    keystrokes: List[str],
) -> Optional[List[Tuple[int, int]]]:
    """Translate a G HUB keystroke chord/sequence into ratbagd macro keys."""
    tokens = [str(k) for k in keystrokes if str(k)]
    if not tokens:
        return None
    codes = [_resolve_token(tok) for tok in tokens]
    if any(code is None for code in codes):
        return None
    press = int(RatbagdButton.Macro.KEY_PRESS)
    release = int(RatbagdButton.Macro.KEY_RELEASE)
    if len(codes) == 1:
        keys = [(press, codes[0]), (release, codes[0])]
    elif all(code in MODIFIER_KEYCODES for code in codes[:-1]):
        keys = []
        for code in codes[:-1]:
            keys.append((press, code))
        keys.append((press, codes[-1]))
        keys.append((release, codes[-1]))
        for code in reversed(codes[:-1]):
            keys.append((release, code))
    else:
        keys = []
        for code in codes:
            keys.append((press, code))
            keys.append((release, code))
    return [(int(t), int(k)) for t, k in normalize_modifier_macro_keys(keys)]


def _commands_for_entry(entry: Dict[str, Any]) -> List[GameAction]:
    actions: List[GameAction] = []
    for command in entry.get("commands") or []:
        if not isinstance(command, dict):
            continue
        name = command.get("name")
        keystrokes = command.get("keystroke")
        if not name or not isinstance(keystrokes, list) or not keystrokes:
            continue
        keys = macro_keys_for_keystrokes(keystrokes)
        if keys is None:
            continue
        actions.append(
            GameAction(
                str(name),
                str(command.get("category") or ""),
                tuple(str(k) for k in keystrokes),
                tuple(keys),
            )
        )
    return actions


def _entry_for_game(game: Any) -> Optional[Dict[str, Any]]:
    if game is None:
        return None
    _ensure_loaded()
    steam, exes, names = _indexes or ({}, {}, {})
    identity = str(getattr(game, "identity", "") or "")
    m = re.match(r"steam:(\d+):", identity, re.IGNORECASE)
    if m and m.group(1) in steam:
        return steam[m.group(1)]
    exe = os.path.basename(str(getattr(game, "exe", "") or "").replace("\\", "/")).lower()
    if exe and exe in exes:
        return exes[exe]
    name = getattr(game, "name", "") or ""
    for key in (
        _normalize(name),
        _normalize(str(name).replace("®", "").replace("™", "")),
    ):
        if key in names:
            return names[key]
    return None


def _entry_for_rule_key(key: str) -> Optional[Dict[str, Any]]:
    _ensure_loaded()
    steam, exes, names = _indexes or ({}, {}, {})
    key = str(key or "").lower()
    m = re.match(r"steam:(\d+):", key)
    if m and m.group(1) in steam:
        return steam[m.group(1)]
    base = os.path.basename(key.replace("\\", "/"))
    if base in exes:
        return exes[base]
    if key in names:
        return names[key]
    normalized = _normalize(key)
    if normalized in names:
        return names[normalized]
    return None


def actions_for_game(game: Any) -> Optional[Tuple[str, List[GameAction]]]:
    entry = _entry_for_game(game)
    if entry is None:
        return None
    actions = _commands_for_entry(entry)
    if not actions:
        return None
    return str(entry.get("name") or getattr(game, "name", "")), actions


def format_keystrokes(keystrokes: Tuple[str, ...]) -> str:
    return "+".join(keystrokes)


def describe_keystrokes(keystrokes: Tuple[str, ...]) -> str:
    """Readable label for the real keys a game action sends."""
    keys = macro_keys_for_keystrokes(list(keystrokes))
    if not keys:
        return format_keystrokes(keystrokes)
    macro = RatbagdMacro()
    for ktype, kval in keys:
        macro.append(ktype, kval)
    try:
        from .keyhumanize import humanize_macro

        return humanize_macro(macro)
    except Exception:
        return format_keystrokes(keystrokes)


def _profile_matches_rule_target(
    profile, device, target, active_name: Optional[str], slot: int
) -> bool:
    if isinstance(target, bool):
        return False
    if isinstance(target, int):
        return profile.index == target
    if isinstance(target, str) and target.startswith("sw:"):
        name = target[3:]
        if profile.index != slot:
            return False
        if active_name == name:
            return True
    return False


def actions_for_profile(
    profile, device, sw_profile_name: Optional[str] = None
) -> List[Tuple[str, List[GameAction]]]:
    """Catalog action groups matching the game rules targeting this profile."""
    if profile is None or device is None:
        return []
    try:
        from . import autopilot_config as cfg
        from . import autopilot_games as games_mod
        from . import autopilot_profiles as ap
    except Exception:
        return []
    config = cfg.load()
    rules = config.get("rules", {}) or {}
    active_name = ap.active_user_profile()
    effective_name = sw_profile_name or active_name
    slot = ap.scratch_slot_for(device, config)
    matched_entries: List[Tuple[str, Dict[str, Any]]] = []
    seen_ids = set()

    def add_entry(label: Optional[str], entry: Optional[Dict[str, Any]]) -> None:
        if entry is None:
            return
        ident = str(entry.get("applicationId") or entry.get("name") or id(entry))
        if ident in seen_ids:
            return
        seen_ids.add(ident)
        matched_entries.append(
            (str(entry.get("name") or label or ""), entry)
        )

    matched_keys = [
        key
        for key, target in rules.items()
        if _profile_matches_rule_target(
            profile, device, target, effective_name, slot
        )
    ]
    installed = []
    if matched_keys:
        try:
            installed = games_mod.installed_games()
        except Exception:
            installed = []
        by_key = {
            str(g.rule_key or g.identity or g.exe).lower(): g for g in installed
        }
        for key in matched_keys:
            game = by_key.get(str(key).lower())
            if game is not None:
                add_entry(getattr(game, "name", None), _entry_for_game(game))
            else:
                add_entry(None, _entry_for_rule_key(key))

    # Software profiles named after an installed game (without a rule yet).
    if not matched_entries and effective_name:
        try:
            installed = installed or games_mod.installed_games()
        except Exception:
            installed = []
        wanted = _normalize(effective_name)
        for game in installed:
            if _normalize(game.name) == wanted or _normalize(
                str(game.name).replace("®", "").replace("™", "")
            ) == wanted:
                add_entry(game.name, _entry_for_game(game))
                break

    result: List[Tuple[str, List[GameAction]]] = []
    for label, entry in matched_entries:
        actions = _commands_for_entry(entry)
        if actions:
            result.append((label or str(entry.get("name") or ""), actions))
    return result


def mapping_keys(action_type: Any, mapping: Any) -> Optional[Tuple[Tuple[int, int], ...]]:
    """Return normalized macro key tuples for a ratbagd button mapping."""
    if action_type == RatbagdButton.ActionType.MACRO:
        keys = getattr(mapping, "keys", None)
        if keys is None:
            return None
        pairs = [(int(t), int(k)) for t, k in keys]
        return tuple(normalize_modifier_macro_keys(pairs))
    if action_type == RatbagdButton.ActionType.KEY:
        if mapping is None:
            return None
        code = int(mapping)
        return tuple(
            normalize_modifier_macro_keys(
                [
                    (int(RatbagdButton.Macro.KEY_PRESS), code),
                    (int(RatbagdButton.Macro.KEY_RELEASE), code),
                ]
            )
        )
    return None


def action_name_for_mapping(
    groups: List[Tuple[str, List[GameAction]]], action_type: Any, mapping: Any
) -> Optional[str]:
    keys = mapping_keys(action_type, mapping)
    if keys is None:
        return None
    for _label, actions in groups:
        for action in actions:
            if action.macro_keys == keys:
                return action.name
    return None


def clear_cache_for_tests() -> None:
    global _entries, _indexes, _refresh_thread
    with _lock:
        _entries = None
        _indexes = None
        _refresh_thread = None
