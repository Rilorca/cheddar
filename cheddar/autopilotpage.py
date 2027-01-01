# SPDX-License-Identifier: GPL-2.0-or-later
#
# autopilotpage.py — GTK4 / Libadwaita AutoPilot configuration page.
# All layout lives in .ui files authored in Cambalache; Python only wires data.

import threading
from gettext import gettext as _
from typing import Dict, List, Optional

from . import appearance
from . import autostart
from . import autopilot_profiles as ap
from .autopilot_config import load as cfg_load, save as cfg_save
from .autopilot_games import installed_games
from .autopilot_service import is_daemon_service_active
from .autopilot_watcher import AutoPilotWatcher, RuleTarget
from .promptdialog import ask_text, confirm_destructive
from .ratbagd import RatbagdDevice
from .svg import get_svg

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Rsvg", "2.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, GObject, Gtk, Adw, Rsvg  # noqa

try:
    gi.require_version("Notify", "0.7")
    from gi.repository import Notify
    if not Notify.is_initted():
        Notify.init("io.github.rilorca.Cheddar")
except Exception:
    Notify = None


def _load_game_texture(path: Optional[str], size: int = 36) -> Optional[Gdk.Texture]:
    if not path:
        return None
    try:
        pb = GdkPixbuf.Pixbuf.new_from_file_at_size(path, size, size)
        if pb is not None:
            return Gdk.Texture.new_for_pixbuf(pb)
    except GLib.Error:
        pass
    return None


def _profile_label(profile) -> str:
    return profile.name or f"Profile {profile.index}"


def _game_rule_key(game) -> str:
    return (game.rule_key or game.identity or game.exe).lower()


# ─── Game rule row (template in GameRuleRow.ui) ──────────────────────────────


@Gtk.Template(resource_path="/io/github/rilorca/Cheddar/ui/GameRuleRow.ui")
class GameRuleRow(Adw.ActionRow):
    __gtype_name__ = "GameRuleRow"

    icon: Gtk.Image = Gtk.Template.Child()  # type: ignore
    profile_combo: Gtk.DropDown = Gtk.Template.Child()  # type: ignore

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._target_ids: List[str] = []
        self.exe: str = ""

    def get_target_id(self) -> str:
        idx = self.profile_combo.get_selected()
        if 0 <= idx < len(self._target_ids):
            return self._target_ids[idx]
        return ""
    delete_button: Gtk.Button = Gtk.Template.Child()  # type: ignore


# ─── Add / Edit rule dialog (template in RuleDialog.ui) ──────────────────────


@Gtk.Template(resource_path="/io/github/rilorca/Cheddar/ui/RuleDialog.ui")
class RuleDialog(Adw.Dialog):
    __gtype_name__ = "RuleDialog"

    cancel_btn: Gtk.Button = Gtk.Template.Child()  # type: ignore
    save_btn: Gtk.Button = Gtk.Template.Child()  # type: ignore
    game_dropdown: Gtk.DropDown = Gtk.Template.Child()  # type: ignore
    exe_entry: Adw.EntryRow = Gtk.Template.Child()  # type: ignore
    profile_combo: Adw.ComboRow = Gtk.Template.Child()  # type: ignore
    warning_label: Gtk.Label = Gtk.Template.Child()  # type: ignore

    def __init__(
        self,
        profiles: List,
        exe: str = "",
        profile_index=0,
        title: str = "",
        default_profile: Optional[int] = None,
    ) -> None:
        super().__init__()
        self._saved = False
        self._default_profile = default_profile
        self._profile_ids: List[str] = []
        self._selected_game = None
        if title:
            self.set_title(title)

        self.cancel_btn.connect("clicked", lambda *_: self.close())
        self.save_btn.connect("clicked", self._on_save_clicked)
        self.exe_entry.connect("changed", self._update_warning)
        self.exe_entry.connect("activate", self._on_save_clicked)
        self.profile_combo.connect("notify::selected", self._update_warning)

        # Installed games picker
        self._games = installed_games()
        initial_key = exe.strip().lower()
        if initial_key:
            self._selected_game = next(
                (
                    game
                    for game in self._games
                    if _game_rule_key(game) == initial_key
                ),
                None,
            )
        if self._games:
            labels = [_("Choose a game…")] + [f"{g.name}  ({g.source})" for g in self._games]
            self.game_dropdown.set_model(Gtk.StringList.new(labels))
            selected = 0
            if self._selected_game is not None:
                selected = self._games.index(self._selected_game) + 1
            self.game_dropdown.set_selected(selected)
        else:
            self.game_dropdown.set_model(Gtk.StringList.new([_("No games detected")]))
            self.game_dropdown.set_selected(0)
            self.game_dropdown.set_sensitive(False)
        self.game_dropdown.connect("notify::selected", self._on_game_selected)

        self.exe_entry.set_text(
            self._selected_game.exe if self._selected_game is not None else exe
        )

        # Target profiles (onboard slots + named software profiles)
        labels = []
        for p in profiles:
            self._profile_ids.append(str(p.index))
            labels.append(_profile_label(p))
        for name in sorted(ap.load_store()):
            self._profile_ids.append(ap.SW_PREFIX + name)
            labels.append(name)
        self.profile_combo.set_model(Gtk.StringList.new(labels))

        want_id = str(profile_index)
        sel = self._profile_ids.index(want_id) if want_id in self._profile_ids else 0
        if self._profile_ids:
            self.profile_combo.set_selected(sel)

        self._update_warning()

    def _on_game_selected(self, dropdown: Gtk.DropDown, _pspec) -> None:
        sel = dropdown.get_selected()
        if sel > 0 and 0 <= sel - 1 < len(self._games):
            game = self._games[sel - 1]
            self._selected_game = game
            self.exe_entry.set_text(game.exe)
        elif sel == 0:
            self._selected_game = None

    def _on_save_clicked(self, *_args) -> None:
        if not self.exe:
            self.exe_entry.grab_focus()
            return
        self._saved = True
        self.close()

    def present(self, parent=None) -> None:
        super().present(parent)
        GLib.idle_add(self._focus_initial)

    def _focus_initial(self) -> bool:
        if self.exe:
            self.exe_entry.grab_focus()
        else:
            self.game_dropdown.grab_focus()
        return False

    def _update_warning(self, *_args) -> None:
        self.save_btn.set_sensitive(bool(self.exe))
        if self._default_profile is not None and self._profile_ids and self.exe and self.target == self._default_profile:
            self.warning_label.set_text(
                _("This is already the default profile — the rule won't change anything.")
            )
            self.warning_label.set_visible(True)
        else:
            self.warning_label.set_visible(False)

    @property
    def accepted(self) -> bool:
        return self._saved

    @property
    def exe(self) -> str:
        text = self.exe_entry.get_text().strip().lower()
        if (
            self._selected_game is not None
            and text == self._selected_game.exe.lower()
        ):
            return _game_rule_key(self._selected_game)
        return text

    @property
    def target(self) -> RuleTarget:
        idx = self.profile_combo.get_selected()
        if not self._profile_ids or idx >= len(self._profile_ids):
            return 0
        aid = self._profile_ids[idx]
        return aid if aid.startswith(ap.SW_PREFIX) else int(aid)


# ─── Main AutoPilot page ─────────────────────────────────────────────────────


@Gtk.Template(resource_path="/io/github/rilorca/Cheddar/ui/AutoPilotPage.ui")
class AutoPilotPage(Adw.PreferencesPage):
    """AutoPilot page showing master switch, game→profile rules, and system
    settings using Libadwaita preference groups."""

    __gtype_name__ = "AutoPilotPage"

    enabled_row: Adw.SwitchRow = Gtk.Template.Child()  # type: ignore
    games_group: Adw.PreferencesGroup = Gtk.Template.Child()  # type: ignore
    add_game_row: Adw.ButtonRow = Gtk.Template.Child()  # type: ignore
    startup_row: Adw.SwitchRow = Gtk.Template.Child()  # type: ignore
    notifications_row: Adw.SwitchRow = Gtk.Template.Child()  # type: ignore
    glass_row: Adw.SwitchRow = Gtk.Template.Child()  # type: ignore
    glass_transparency_row: Adw.ActionRow = Gtk.Template.Child()  # type: ignore
    glass_transparency_scale: Gtk.Scale = Gtk.Template.Child()  # type: ignore
    glass_transparency_value: Gtk.Label = Gtk.Template.Child()  # type: ignore
    glass_blur_row: Adw.ActionRow = Gtk.Template.Child()  # type: ignore
    glass_blur_scale: Gtk.Scale = Gtk.Template.Child()  # type: ignore
    glass_blur_value: Gtk.Label = Gtk.Template.Child()  # type: ignore

    def __init__(self, device: RatbagdDevice) -> None:
        super().__init__()
        self._device = device
        self._config: Dict = cfg_load()
        self._watcher: Optional[AutoPilotWatcher] = None
        self._editing_name: Optional[str] = None
        self._rule_rows: List[GameRuleRow] = []
        self._placeholder_row: Optional[Adw.ActionRow] = None
        self._glass_save_source: int = 0

        self._toggle = self.enabled_row
        self._startup_toggle = self.startup_row
        self._notifications_toggle = self.notifications_row
        self._glass_toggle = self.glass_row
        self._glass_transparency_row = self.glass_transparency_row
        self._glass_transparency_scale = self.glass_transparency_scale
        self._glass_transparency_value = self.glass_transparency_value
        self._glass_blur_row = self.glass_blur_row
        self._glass_blur_scale = self.glass_blur_scale
        self._glass_blur_value = self.glass_blur_value

        self._toggle.set_active(self._config.get("enabled", False))
        self._toggle.connect("notify::active", self._on_toggle_changed)

        self._startup_toggle.set_active(autostart.is_autostart_enabled())
        self._startup_toggle.connect("notify::active", self._on_startup_toggled)

        self._notifications_toggle.set_active(self._config.get("notifications_enabled", True))
        self._notifications_toggle.connect("notify::active", self._on_notifications_toggled)
        self._glass_toggle.set_active(self._config.get("glass_effect", False))
        self._glass_toggle.connect("notify::active", self._on_glass_toggled)
        self._glass_transparency_scale.set_value(
            appearance.normalize_transparency(
                self._config.get("glass_transparency", appearance.DEFAULT_TRANSPARENCY)
            )
        )
        self._glass_blur_scale.set_value(
            appearance.normalize_blur(
                self._config.get("glass_blur", appearance.DEFAULT_BLUR)
            )
        )
        self._update_glass_labels()
        self._update_glass_sensitivity()
        self._glass_transparency_scale.connect(
            "value-changed", self._on_glass_transparency_changed
        )
        self._glass_blur_scale.connect("value-changed", self._on_glass_blur_changed)

        self.add_game_row.connect("activated", self._on_add_rule)

        self._game_by_key: Dict[str, object] = {}
        self._game_by_exe: Dict[str, object] = {}
        for game in installed_games():
            self._game_by_key[_game_rule_key(game)] = game
            self._game_by_exe.setdefault(game.exe, game)
            self._game_by_exe.setdefault(game.exe.removesuffix(".exe"), game)
            self._game_by_exe.setdefault(game.exe.lower(), game)
            self._game_by_exe.setdefault(game.exe.lower().removesuffix(".exe"), game)
            if " " in game.exe:
                self._game_by_exe.setdefault(game.exe.lower().replace(" ", ""), game)
                self._game_by_exe.setdefault(
                    game.exe.lower().removesuffix(".exe").replace(" ", ""), game
                )

        self._update_status_label()
        self._refresh_rules()

        if self._config.get("enabled", False):
            GLib.idle_add(self._start_watcher)

    # ── Startup & watcher control ─────────────────────────────────────────────

    def _on_startup_toggled(self, row: Adw.SwitchRow, _pspec) -> None:
        autostart.set_autostart_enabled(row.get_active())

    def _start_watcher(self) -> bool:
        if is_daemon_service_active():
            if self._watcher and self._watcher.is_running():
                threading.Thread(target=self._watcher.stop, daemon=True).start()
                self._watcher = None
            self._update_status_label()
            return False
        if self._watcher and self._watcher.is_running():
            return False
        rules = self._config.get("rules", {})
        default = self._config.get("default_profile", 0)
        self._watcher = AutoPilotWatcher(
            rules=rules,
            on_switch=self._on_watcher_switch,
            default_profile=default,
        )
        self._watcher.start()
        self._update_status_label()
        return False

    def _stop_watcher(self) -> None:
        if self._watcher:
            threading.Thread(target=self._watcher.stop, daemon=True).start()
            self._watcher = None
        self._update_status_label()

    # ── Public API for MousePerspective ────────────────────────────────────────

    @property
    def autopilot_enabled(self) -> bool:
        return bool(self._config.get("enabled", False))

    @property
    def scratch_slot(self) -> int:
        return ap.scratch_slot_for(self._device, self._config)

    def connect_enabled_changed(self, callback) -> None:
        self._toggle.connect("notify::active", lambda *_: callback())

    @property
    def current_user_profile(self) -> Optional[str]:
        name = ap.active_user_profile()
        return name if name in ap.load_store() else None

    def user_profile_names(self) -> List[str]:
        return sorted(ap.load_store())

    def load_user_profile(self, name: str) -> bool:
        try:
            ap.activate_target(self._device, ap.SW_PREFIX + name, self._config)
        except Exception as exc:
            self._update_status_label(error=str(exc))
            return False
        self._editing_name = name
        return True

    def refresh_rules(self) -> None:
        self._refresh_rules()

    def save_active_as_user_profile(self, name: str) -> None:
        store = ap.load_store()
        store[name] = ap.capture_profile_for_store(
            self._device.active_profile, store.get(name)
        )
        ap.save_store(store)
        self._refresh_rules()

    def duplicate_user_profile(self, name: str) -> Optional[str]:
        new_name = ap.duplicate_profile(name)
        if new_name:
            self._refresh_rules()
        return new_name

    def import_user_profile(self, suggested_name: str, data: Dict) -> str:
        new_name = ap.add_imported_profile(
            suggested_name, data, device=self._device
        )
        self._refresh_rules()
        return new_name

    def save_current_setup_dialog(self, parent, on_saved=None) -> None:
        """Prompt for a name and save current mouse setup asynchronously."""
        active = self._device.active_profile

        def _done(name):
            if not name:
                if on_saved:
                    on_saved(None)
                return
            store = ap.load_store()
            store[name] = ap.capture_profile_for_store(active, store.get(name))
            ap.save_store(store)
            self.load_user_profile(name)
            self._refresh_rules()
            if on_saved:
                on_saved(name)

        ask_text(
            parent,
            _("New Profile"),
            _("Name for the new profile (saved from current mouse setup):"),
            "",
            _done,
        )

    def delete_user_profile(self, name: str) -> None:
        store = ap.load_store()
        store.pop(name, None)
        ap.save_store(store)
        rules = self._config.get("rules", {})
        target = ap.SW_PREFIX + name
        for exe in [e for e, t in rules.items() if t == target]:
            rules.pop(exe)
        cfg_save(self._config)
        self._sync_watcher_rules()
        self._refresh_rules()

        if ap.active_user_profile() == name or self._editing_name == name:
            remaining = sorted(store.keys())
            if remaining:
                self.load_user_profile(remaining[0])
            else:
                ap._set_active_user_profile(None)
                default_slot = self._config.get("default_profile", 0)
                if self._device is not None and self._device.profiles:
                    for p in self._device.profiles:
                        if p.index == default_slot:
                            p.set_active()
                            break
                    self._device.commit()
                self._editing_name = None

    def rename_user_profile(self, old_name: str, new_name: str) -> bool:
        if not new_name or old_name == new_name:
            return False
        store = ap.load_store()
        if not old_name in store:
            return False
        store[new_name] = store.pop(old_name)
        ap.save_store(store)

        self._config = cfg_load()
        rules = self._config.get("rules", {})
        old_target = ap.SW_PREFIX + old_name
        new_target = ap.SW_PREFIX + new_name
        updated = False
        for exe, target in list(rules.items()):
            if target == old_target:
                rules[exe] = new_target
                updated = True
        if updated:
            cfg_save(self._config)
            self._sync_watcher_rules()

        if ap.active_user_profile() == old_name:
            ap._set_active_user_profile(new_name)

        if self._editing_name == old_name:
            self._editing_name = new_name

        self._refresh_rules()
        return True

    def _target_label(self, target: RuleTarget) -> str:
        if ap.is_software_target(target):
            return ap.target_label(target)
        for p in self._device.profiles:
            if p.index == target:
                return _profile_label(p)
        return f"Profile {target}"

    def _on_watcher_switch(self, target: RuleTarget, exe_name: str) -> None:
        GLib.idle_add(self._switch_profile_main_thread, target, exe_name)

    def _switch_profile_main_thread(self, target: RuleTarget, exe_name: str) -> bool:
        try:
            ap.activate_target(self._device, target, self._config)
            self._update_status_label(last_switch=(exe_name, target))
            if self._config.get("notifications_enabled", True) and Notify:
                try:
                    p_name = self._target_label(target)
                    n = Notify.Notification.new(
                        "Cheddar AutoPilot",
                        _("Perfil activado: {}").format(p_name),
                        "io.github.rilorca.Cheddar",
                    )
                    n.set_timeout(2000)
                    n.show()
                    GLib.timeout_add(2000, lambda: (n.close(), False)[1])
                except Exception:
                    pass
        except Exception as exc:
            self._update_status_label(error=str(exc))
        return False

    def _update_status_label(
        self,
        last_switch=None,
        error: Optional[str] = None,
    ) -> None:
        daemon_active = is_daemon_service_active()
        running = (self._watcher is not None and self._watcher.is_running()) or daemon_active
        is_active = running and self._toggle.get_active()
        if error:
            text = f"{_('Error')}: {error}"
        elif is_active:
            if last_switch:
                _exe, target = last_switch
                p_name = self._target_label(target)
            else:
                active_prof = self._device.active_profile
                p_name = self.current_user_profile or (_profile_label(active_prof) if active_prof is not None else "")
            text = _("Active") + (f" · {p_name}" if p_name else "")
        else:
            text = _("Automation disabled")
        self._toggle.set_subtitle(text)

    # ── Signal handlers ────────────────────────────────────────────────────────

    def _on_notifications_toggled(self, row: Adw.SwitchRow, _pspec) -> None:
        self._config["notifications_enabled"] = row.get_active()
        cfg_save(self._config)

    def _glass_windows(self) -> List:
        windows = []
        app = Gio.Application.get_default()
        if app is not None:
            windows.extend(app.get_windows())
        root = self.get_root()
        if root is not None and root not in windows:
            windows.append(root)
        return windows

    def _apply_glass(self) -> None:
        enabled = bool(self._glass_toggle.get_active())
        transparency = int(round(self._glass_transparency_scale.get_value()))
        blur = int(round(self._glass_blur_scale.get_value()))
        for window in self._glass_windows():
            appearance.apply_window_glass(window, enabled, transparency, blur)

    def _update_glass_labels(self) -> None:
        transparency = int(round(self._glass_transparency_scale.get_value()))
        blur = int(round(self._glass_blur_scale.get_value()))
        self._glass_transparency_value.set_text(f"{transparency} %")
        self._glass_blur_value.set_text(f"{blur} px")

    def _update_glass_sensitivity(self) -> None:
        enabled = bool(self._glass_toggle.get_active())
        self._glass_transparency_row.set_sensitive(enabled)
        self._glass_blur_row.set_sensitive(enabled)

    def _schedule_glass_save(self) -> None:
        if self._glass_save_source:
            GLib.source_remove(self._glass_save_source)
        self._glass_save_source = GLib.timeout_add(250, self._flush_glass_save)

    def _flush_glass_save(self) -> bool:
        self._glass_save_source = 0
        cfg_save(self._config)
        return GLib.SOURCE_REMOVE

    def _save_glass_config(self) -> None:
        if self._glass_save_source:
            GLib.source_remove(self._glass_save_source)
            self._glass_save_source = 0
        cfg_save(self._config)

    def _on_glass_toggled(self, row: Adw.SwitchRow, _pspec) -> None:
        enabled = bool(row.get_active())
        self._config["glass_effect"] = enabled
        cfg_save(self._config)
        self._update_glass_sensitivity()
        self._apply_glass()

    def _on_glass_transparency_changed(self, scale: Gtk.Scale) -> None:
        self._config["glass_transparency"] = int(round(scale.get_value()))
        self._update_glass_labels()
        self._apply_glass()
        self._schedule_glass_save()

    def _on_glass_blur_changed(self, scale: Gtk.Scale) -> None:
        self._config["glass_blur"] = int(round(scale.get_value()))
        self._update_glass_labels()
        self._apply_glass()
        self._schedule_glass_save()

    def _on_toggle_changed(self, row: Adw.SwitchRow, _param) -> None:
        active = row.get_active()
        self._config["enabled"] = active
        cfg_save(self._config)
        if is_daemon_service_active():
            self._update_status_label()
        else:
            if active:
                self._start_watcher()
            else:
                self._stop_watcher()

    def _on_add_rule(self, *_args) -> None:
        dlg = RuleDialog(
            self._device.profiles,
            title=_("Add game"),
            default_profile=self._config.get("default_profile", 0),
        )

        def _closed(_d, *_a):
            if dlg.accepted and dlg.exe:
                self._config = cfg_load()
                self._config.setdefault("rules", {})[dlg.exe] = dlg.target
                cfg_save(self._config)
                self._sync_watcher_rules()
                self._refresh_rules()

        dlg.connect("closed", _closed)
        dlg.present(self)

    def _on_edit_rule(self, exe: str) -> None:
        target = self._config.get("rules", {}).get(exe, 0)
        dlg = RuleDialog(
            self._device.profiles,
            exe=exe,
            profile_index=target,
            title=_("Edit game rule"),
            default_profile=self._config.get("default_profile", 0),
        )

        def _closed(_d, *_a):
            if dlg.accepted:
                self._config = cfg_load()
                rules = self._config.setdefault("rules", {})
                if dlg.exe and dlg.exe != exe:
                    rules.pop(exe, None)
                if dlg.exe:
                    rules[dlg.exe] = dlg.target
                cfg_save(self._config)
                self._sync_watcher_rules()
                self._refresh_rules()

        dlg.connect("closed", _closed)
        dlg.present(self)

    def _on_delete_rule(self, _btn: Gtk.Button, exe: str) -> None:
        def _do_delete():
            self._config = cfg_load()
            self._config.get("rules", {}).pop(exe, None)
            cfg_save(self._config)
            self._sync_watcher_rules()
            self._refresh_rules()

        confirm_destructive(
            self.get_root(),
            _("Remove game rule?"),
            _("Rule for “{}” will be removed. The game itself is not affected.").format(exe),
            _("Remove"),
            _do_delete,
        )

    def _sync_watcher_rules(self) -> None:
        if self._watcher:
            self._watcher.update_rules(
                self._config.get("rules", {}),
                self._config.get("default_profile", 0),
            )
        app = Gio.Application.get_default()
        if app is not None and hasattr(app, "notify_config_changed"):
            app.notify_config_changed()

    # ── Rules list ─────────────────────────────────────────────────────────────

    def _refresh_rules(self) -> None:
        self._config = cfg_load()
        for row in list(self._rule_rows):
            self.games_group.remove(row)
        self._rule_rows = []
        if self._placeholder_row is not None:
            self.games_group.remove(self._placeholder_row)
            self._placeholder_row = None

        # Keep the Add game button row at the end of the group.
        self.games_group.remove(self.add_game_row)

        rules: Dict = self._config.get("rules", {})
        for exe, target in sorted(rules.items()):
            row = self._make_rule_row(exe, target)
            self._rule_rows.append(row)
            self.games_group.add(row)

        if not rules:
            self._placeholder_row = Adw.ActionRow(
                title=_("No games mapped yet"),
                subtitle=_("Use “Add game” to switch profiles automatically."),
            )
            self._placeholder_row.add_css_class("dimmed")
            self.games_group.add(self._placeholder_row)

        self.games_group.add(self.add_game_row)

    def _on_rule_combo_scrolled(self, widget: Gtk.Widget, event=None) -> bool:
        return True

    def _make_rule_row(self, exe: str, target: RuleTarget) -> GameRuleRow:
        row = GameRuleRow()

        game = (
            self._game_by_key.get(exe.lower())
            or self._game_by_exe.get(exe)
            or self._game_by_exe.get(exe.lower())
            or self._game_by_exe.get(exe.lower().replace(" ", ""))
        )
        display = game.name if game else exe.removesuffix(".exe")
        subtitle = game.source if game and game.source else _("Manual rule")
        row.set_title(display)
        row.set_subtitle(subtitle)

        tex = _load_game_texture(game.icon if game else None, 36)
        if tex is not None:
            row.icon.set_from_paintable(tex)
        else:
            row.icon.set_from_icon_name("applications-games-symbolic")

        combo = row.profile_combo
        row.exe = exe
        ids: List[str] = []
        labels: List[str] = []
        for p in self._device.profiles:
            ids.append(str(p.index))
            labels.append(_profile_label(p))
        for name in sorted(ap.load_store()):
            ids.append(ap.SW_PREFIX + name)
            labels.append(name)

        target_val = str(target)
        if target_val not in ids:
            label = (
                target_val.removeprefix(ap.SW_PREFIX)
                if target_val.startswith(ap.SW_PREFIX)
                else f"Profile {target_val}"
            )
            ids.append(target_val)
            labels.append(f"{label} ({_('missing')})")

        row._target_ids = ids
        combo.set_model(Gtk.StringList.new(labels))
        combo.set_selected(ids.index(target_val))

        scroll_ctrl = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.BOTH_AXES)
        scroll_ctrl.connect("scroll", lambda *_: True)
        combo.add_controller(scroll_ctrl)

        combo.connect("notify::selected", self._on_rule_combo_changed, row)
        row.delete_button.connect("clicked", self._on_delete_rule, row.exe)
        return row

    def _on_rule_combo_changed(self, _combo: Gtk.DropDown, _pspec, row: GameRuleRow) -> None:
        val = row.get_target_id()
        exe = row.exe
        if not val:
            return
        target = val if val.startswith(ap.SW_PREFIX) else int(val)
        self._config = cfg_load()
        self._config.setdefault("rules", {})[exe] = target
        cfg_save(self._config)
        self._sync_watcher_rules()

    # ── Lifecycle ──────────────────────────────────────────────────────────────

    def shutdown(self) -> None:
        if self._watcher is not None:
            self._watcher.request_stop()
            self._watcher = None
