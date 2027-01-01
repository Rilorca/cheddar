# SPDX-License-Identifier: GPL-2.0-or-later

import sys
from gettext import gettext as _
from typing import Optional

from . import autopilot_profiles as ap
from . import ghub_import
from .autopilotpage import AutoPilotPage
from .buttonspage import ButtonsPage
from .profilerow import ProfileRow
from .promptdialog import ask_text, confirm_destructive
from .ratbagd import RatbagdDevice, RatbagdProfile
from .advancedpage import AdvancedPage
from .ledspage import LedsPage
from .util.gobject import connect_signal_with_weak_ref, iter_children, clear_listbox

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gio, GLib, GObject, Gtk, Adw  # noqa


@Gtk.Template(resource_path="/io/github/rilorca/Cheddar/ui/UserProfileRow.ui")
class UserProfileRow(Gtk.ListBoxRow):
    """A row in the profile switcher for a user-created (AutoPilot) profile."""

    __gtype_name__ = "UserProfileRow"

    title: Gtk.Label = Gtk.Template.Child()  # type: ignore
    edit_button: Gtk.Button = Gtk.Template.Child()  # type: ignore
    duplicate_button: Gtk.Button = Gtk.Template.Child()  # type: ignore
    export_button: Gtk.Button = Gtk.Template.Child()  # type: ignore
    delete_button: Gtk.Button = Gtk.Template.Child()  # type: ignore

    def __init__(
        self,
        name: str,
        on_delete,
        on_rename=None,
        on_duplicate=None,
        on_export=None,
    ) -> None:
        super().__init__()
        self.sw_name = name
        self.title.set_text(name)
        self.title.set_tooltip_text(name)
        self.edit_button.connect("clicked", lambda _b: on_rename(name))
        self.delete_button.connect("clicked", lambda _b: on_delete(name))
        self.duplicate_button.connect(
            "clicked", lambda _b: on_duplicate(name) if on_duplicate else None
        )
        self.export_button.connect(
            "clicked", lambda _b: on_export(name) if on_export else None
        )
        if on_rename is None:
            self.edit_button.set_visible(False)
        if on_duplicate is None:
            self.duplicate_button.set_visible(False)
        if on_export is None:
            self.export_button.set_visible(False)
        self.set_activatable(True)

    @GObject.Property
    def name(self) -> str:
        return self.sw_name


@Gtk.Template(resource_path="/io/github/rilorca/Cheddar/ui/MousePerspective.ui")
class MousePerspective(Gtk.Box):
    """The perspective to configure a mouse and its AutoPilot rules."""

    __gtype_name__ = "MousePerspective"

    top_stack: Adw.ViewStack = Gtk.Template.Child()  # type: ignore
    mouse_setup_box: Gtk.Box = Gtk.Template.Child()  # type: ignore
    error_banner: Adw.Banner = Gtk.Template.Child()  # type: ignore
    sub_switcher: Adw.ViewSwitcher = Gtk.Template.Child()  # type: ignore
    config_stack: Adw.ViewStack = Gtk.Template.Child()  # type: ignore
    popover_profiles: Gtk.Popover = Gtk.Template.Child()  # type: ignore
    listbox_profiles: Gtk.ListBox = Gtk.Template.Child()  # type: ignore
    add_profile_button: Gtk.Button = Gtk.Template.Child()  # type: ignore
    restore_backup_button: Gtk.Button = Gtk.Template.Child()  # type: ignore
    import_profile_button: Gtk.Button = Gtk.Template.Child()  # type: ignore
    import_ghub_button: Gtk.Button = Gtk.Template.Child()  # type: ignore

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._device: Optional[RatbagdDevice] = None
        self._profile: Optional[RatbagdProfile] = None
        self._notification_error_timeout_id = 0
        self._autopilot_page: Optional[AutoPilotPage] = None
        self._editing_sw_profile: Optional[str] = None
        self._config_stack = self.config_stack
        self._state_monitor = None
        self._tab_handler_connected = False

        self.label_profile = Gtk.Label()
        self._button_commit = Gtk.Button(label=_("Apply"))
        self.stack_switcher = None

        self.listbox_profiles.connect("row-activated", self._on_profile_row_activated)
        self.listbox_profiles.set_activate_on_single_click(True)
        self.add_profile_button.connect("clicked", self._on_add_profile_button_clicked)
        self.restore_backup_button.connect(
            "clicked", self._on_restore_backup_clicked
        )
        self.import_profile_button.connect(
            "clicked", self._on_import_profile_clicked
        )
        self.import_ghub_button.connect("clicked", self._on_import_ghub_clicked)
        self.top_stack.connect("notify::visible-child-name", self._on_top_level_tab_changed)

    def setup_header(self, window) -> None:
        """Bind the shared window header controls to this perspective."""
        window.button_profile.set_popover(self.popover_profiles)
        self.label_profile = window.label_profile
        self._button_commit = window.button_commit
        self._button_commit.connect("clicked", self._on_save_button_clicked)
        window.stack_switcher.set_stack(self.top_stack)
        self.stack_switcher = window.stack_switcher

    @GObject.Property
    def name(self) -> str:
        return "mouse_perspective"

    @GObject.Property
    def can_go_back(self) -> bool:
        return True

    @GObject.Property
    def can_shutdown(self) -> bool:
        if self._device is None:
            return True
        return all(not profile.dirty for profile in self._device.profiles)

    @GObject.Property
    def device(self) -> RatbagdDevice:
        assert self._device is not None
        return self._device

    @property
    def autopilot_page(self) -> Optional[AutoPilotPage]:
        return self._autopilot_page

    def set_device(self, device: RatbagdDevice) -> None:
        self._device = device
        connect_signal_with_weak_ref(
            self, device, "resync", self._on_device_resync
        )
        connect_signal_with_weak_ref(
            self, self._device, "active-profile-changed", self._on_active_profile_changed
        )

        if self._autopilot_page is not None:
            self._autopilot_page.shutdown()
        self._autopilot_page = AutoPilotPage(device)

        for child in list(iter_children(self.top_stack)):
            self.top_stack.remove(child)

        self.top_stack.add_titled_with_icon(
            self._autopilot_page, "autopilot", _("AutoPilot"), "media-flash-symbolic"
        )
        self.top_stack.add_titled_with_icon(
            self.mouse_setup_box, "mousesetup", _("Mouse setup"), "input-mouse-symbolic"
        )
        self.top_stack.set_visible_child_name("autopilot")

        active_profile = device.active_profile
        assert active_profile is not None
        self._editing_sw_profile = (
            self._autopilot_page.current_user_profile
            if active_profile.index == self._autopilot_page.scratch_slot
            else None
        )
        self._set_profile(active_profile)
        self._update_header_controls_visibility()

        clear_listbox(self.listbox_profiles)
        for profile in device.profiles:
            connect_signal_with_weak_ref(
                self, profile, "notify::disabled", self._on_profile_notify_disabled
            )
            connect_signal_with_weak_ref(
                self, profile, "notify::dirty", self._on_profile_notify_dirty
            )
            row = ProfileRow(profile)
            self.listbox_profiles.insert(row, profile.index)

        self._on_profile_notify_disabled(active_profile, None)
        self._select_profile_row(active_profile)

        self._autopilot_page.connect_enabled_changed(self._update_reserved_slot_row)
        self._update_reserved_slot_row()
        self._refresh_user_profile_rows()

        if self._state_monitor is not None:
            self._state_monitor.cancel()
        self._state_monitor = Gio.File.new_for_path(ap._STATE_FILE).monitor_file(
            Gio.FileMonitorFlags.NONE, None
        )
        self._state_monitor.connect("changed", self._on_autopilot_state_changed)

    def _on_device_resync(self, _device) -> None:
        self._show_notification_error()
        if self._device is not None:
            active = self._device.active_profile
            if active is not None:
                page = self._autopilot_page
                self._editing_sw_profile = (
                    page.current_user_profile
                    if page is not None and active.index == page.scratch_slot
                    else None
                )
                self._set_profile(active)

    def _verify_active_profile(self, expected_index: int) -> bool:
        if self._device is None:
            return False
        actual = self._device.active_profile
        if actual is None or actual.index != expected_index:
            if actual is not None:
                self._set_profile(actual)
        return False

    def _on_autopilot_state_changed(self, _monitor, _file, _other, event) -> None:
        if event not in (
            Gio.FileMonitorEvent.CHANGES_DONE_HINT,
            Gio.FileMonitorEvent.CREATED,
        ):
            return
        GLib.timeout_add(400, self._refresh_active_label)

    def _refresh_active_label(self) -> bool:
        if self._device is None:
            return False
        is_dirty = any(p.dirty for p in self._device.profiles)
        if not is_dirty:
            try:
                self._device.refresh_state_from_dbus()
            except Exception:
                pass
            active = self._device.active_profile
            if active is not None:
                page = self._autopilot_page
                self._editing_sw_profile = (
                    page.current_user_profile
                    if page is not None and active.index == page.scratch_slot
                    else None
                )
                self._set_profile(active)
        return False

    def _update_reserved_slot_row(self) -> None:
        page = self._autopilot_page
        if page is None:
            return
        hide = page.autopilot_enabled
        slot = page.scratch_slot
        for row in iter_children(self.listbox_profiles):
            if isinstance(row, ProfileRow) and row.profile.index == slot:
                row.set_visible(not hide)

    def _refresh_user_profile_rows(self) -> None:
        if self._autopilot_page is None:
            return
        for row in list(iter_children(self.listbox_profiles)):
            if isinstance(row, UserProfileRow):
                self.listbox_profiles.remove(row)
        for name in self._autopilot_page.user_profile_names():
            self.listbox_profiles.append(
                UserProfileRow(
                    name,
                    self._delete_user_profile,
                    self._rename_user_profile,
                    self._duplicate_user_profile,
                    self._export_user_profile,
                )
            )
        self._update_backup_restore_button()

    def _rename_user_profile(self, old_name: str) -> None:
        def _done(new_name):
            if new_name and new_name != old_name:
                assert self._autopilot_page is not None
                if self._autopilot_page.rename_user_profile(old_name, new_name):
                    if self._editing_sw_profile == old_name:
                        self._editing_sw_profile = new_name
                    self._refresh_user_profile_rows()
                    self._select_profile_row_label(new_name)

        ask_text(
            self.get_root(),
            _("Rename Profile"),
            _('Enter a new name for profile "{}":').format(old_name),
            old_name,
            _done,
        )

    def _duplicate_user_profile(self, name: str) -> None:
        if self._autopilot_page is not None:
            new_name = self._autopilot_page.duplicate_user_profile(name)
        else:
            new_name = ap.duplicate_profile(name)
        if new_name:
            self._refresh_user_profile_rows()

    def _show_alert(self, title: str, body: str) -> None:
        dlg = Adw.AlertDialog.new(title, body)
        dlg.add_response("ok", _("OK"))
        dlg.set_close_response("ok")
        dlg.present(self.get_root())

    def _export_user_profile(self, name: str) -> None:
        data = ap.load_store().get(name)
        if data is None:
            return
        try:
            text = ap.serialize_profile_export(name, data)
        except ValueError as e:
            self._show_alert(_("Export failed"), str(e))
            return
        dialog = Gtk.FileDialog()
        dialog.set_title(_("Export profile"))
        dialog.set_initial_name(f"{name}.json")

        def _done(dlg, result):
            try:
                file = dlg.save_finish(result)
            except GLib.Error:
                return
            path = file.get_path() if file is not None else None
            if not path:
                self._show_alert(
                    _("Export failed"), _("Could not write the selected file.")
                )
                return
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
            except OSError as e:
                self._show_alert(_("Export failed"), str(e))

        dialog.save(self.get_root(), None, _done)

    def _on_import_profile_clicked(self, *_args) -> None:
        dialog = Gtk.FileDialog()
        dialog.set_title(_("Import profile"))

        def _done(dlg, result):
            try:
                file = dlg.open_finish(result)
            except GLib.Error:
                return
            path = file.get_path() if file is not None else None
            if not path:
                return
            try:
                with open(path, encoding="utf-8") as f:
                    suggested, data = ap.parse_profile_export(f.read())
                if self._autopilot_page is not None:
                    new_name = self._autopilot_page.import_user_profile(
                        suggested, data
                    )
                else:
                    new_name = ap.add_imported_profile(
                        suggested, data, device=self._device
                    )
                self._refresh_user_profile_rows()
                if self._autopilot_page is not None:
                    self._autopilot_page.refresh_rules()
            except (OSError, ValueError) as e:
                self._show_alert(_("Import failed"), str(e))

        dialog.open(self.get_root(), None, _done)

    def _on_import_ghub_clicked(self, *_args) -> None:
        if self._device is None or self._device.active_profile is None:
            return
        dialog = Gtk.FileDialog()
        dialog.set_title(_("Import G HUB profiles"))

        def _done(dlg, result):
            try:
                file = dlg.open_finish(result)
            except GLib.Error:
                return
            path = file.get_path() if file is not None else None
            if not path:
                return
            active = self._device.active_profile
            try:
                base = ap.capture_profile(active)
                imported, warnings = ghub_import.read_ghub_profiles(
                    path, base, active
                )
                names = []
                for profile in imported:
                    names.append(
                        ap.add_imported_profile(
                            profile.name, profile.data, device=self._device
                        )
                    )
                if self._autopilot_page is not None:
                    self._autopilot_page.refresh_rules()
                self._refresh_user_profile_rows()
                lines = [
                    _("Imported {} profile(s): {}").format(
                        len(names), ", ".join(names)
                    )
                ] if names else [_("No importable profiles were found.")]
                if warnings:
                    shown = warnings[:8]
                    lines.append(_("Warnings:"))
                    lines.extend(f"• {w}" for w in shown)
                    if len(warnings) > len(shown):
                        lines.append(
                            _("… and {} more").format(len(warnings) - len(shown))
                        )
                self._show_alert(_("Import G HUB profiles"), "\n".join(lines))
            except (OSError, ValueError) as e:
                self._show_alert(_("Import failed"), str(e))

        dialog.open(self.get_root(), None, _done)

    def _update_backup_restore_button(self) -> None:
        try:
            page = self._autopilot_page
            device = self._device
            if page is None or device is None:
                self.restore_backup_button.set_visible(False)
                return
            slot = page.scratch_slot
            self.restore_backup_button.set_visible(
                ap.load_onboard_backup(device, slot) is not None
            )
        except Exception:
            self.restore_backup_button.set_visible(False)

    def _on_restore_backup_clicked(self, *_args) -> None:
        if self._device is None or self._autopilot_page is None:
            return
        slot = self._autopilot_page.scratch_slot
        try:
            ap.restore_onboard_backup(self._device, slot)
            self._editing_sw_profile = None
            active = self._device.active_profile
            if active is not None:
                self._set_profile(active)
            self._refresh_user_profile_rows()
            self.popover_profiles.popdown()
        except Exception as e:
            self._show_alert(_("Restore failed"), str(e))

    def _select_profile_row_label(self, label: str) -> None:
        for row in iter_children(self.listbox_profiles):
            if isinstance(row, UserProfileRow) and row.sw_name == label:
                self.listbox_profiles.select_row(row)
                self.label_profile.set_label(label)
                return

    def _delete_user_profile(self, name: str) -> None:
        def _do():
            assert self._autopilot_page is not None
            self._autopilot_page.delete_user_profile(name)
            self._editing_sw_profile = self._autopilot_page.current_user_profile
            self._refresh_user_profile_rows()
            self._refresh_active_label()

        confirm_destructive(
            self.get_root(),
            _('Delete profile "{}"?').format(name),
            _("Game rules that use it will be removed too."),
            _("Delete"),
            _do,
        )

    def _select_profile_row(self, profile: RatbagdProfile) -> None:
        page = self._autopilot_page
        if page is not None and profile.index == page.scratch_slot:
            sw_name = self._editing_sw_profile or page.current_user_profile
            if sw_name:
                self.label_profile.set_label(sw_name)
                self._select_profile_row_label(sw_name)
                return
        for row in iter_children(self.listbox_profiles):
            if isinstance(row, ProfileRow) and row.profile is profile:
                self.listbox_profiles.select_row(row)
                self.label_profile.set_label(row.name)
                break

    def _set_profile(self, profile: RatbagdProfile) -> None:
        assert self._device is not None
        self._select_profile_row(profile)
        self._profile = profile

        if self._config_stack is None:
            return

        visible_child_name = self._config_stack.get_visible_child_name()

        for child in list(iter_children(self._config_stack)):
            self._config_stack.remove(child)

        sw_profile_name = self._sw_profile_name_for(profile)
        if profile.buttons or profile.resolutions:
            self._config_stack.add_titled_with_icon(
                ButtonsPage(
                    self._device, profile, sw_profile_name=sw_profile_name
                ),
                "buttons",
                _("Controls"),
                "input-gaming-symbolic",
            )
        if profile.leds:
            self._config_stack.add_titled_with_icon(
                LedsPage(self._device, profile, sw_profile_name=sw_profile_name),
                "leds",
                _("LEDs"),
                "display-brightness-symbolic",
            )
        are_report_rates_supported = (
            profile.report_rate != 0 and len(profile.report_rates) != 0
        )
        if (
            profile.angle_snapping != -1
            or profile.debounces
            or are_report_rates_supported
        ):
            self._config_stack.add_titled_with_icon(
                AdvancedPage(
                    self._device, profile, sw_profile_name=sw_profile_name
                ),
                "advanced",
                _("Advanced"),
                "preferences-system-symbolic",
            )

        if visible_child_name:
            for p in self._config_stack.get_pages():
                if p.props.name == visible_child_name:
                    self._config_stack.set_visible_child_name(visible_child_name)
                    break

        self._on_profile_notify_dirty(profile, None)
        self._update_backup_restore_button()

    def _sw_profile_name_for(self, profile) -> Optional[str]:
        page = self._autopilot_page
        if page is None or self._device is None or profile is None:
            return None
        if profile.index != page.scratch_slot:
            return None
        return self._editing_sw_profile or page.current_user_profile

    def _hide_notification_error(self) -> None:
        if self._notification_error_timeout_id != 0:
            GLib.Source.remove(self._notification_error_timeout_id)
            self._notification_error_timeout_id = 0
        self.error_banner.set_revealed(False)

    def _show_notification_error(self) -> None:
        self.error_banner.set_revealed(True)
        self._notification_error_timeout_id = GLib.timeout_add_seconds(
            5, self._on_notification_error_timeout
        )

    def _on_active_profile_changed(
        self, _device: RatbagdDevice, profile: RatbagdProfile
    ) -> None:
        self._set_profile(profile)

    def _on_notification_error_timeout(self) -> bool:
        self._hide_notification_error()
        return False

    def _on_save_button_clicked(self, _button) -> None:
        assert self._device is not None
        self._device.commit()
        page = self._autopilot_page
        if page is None:
            return
        name = self._editing_sw_profile or page.current_user_profile
        active = self._device.active_profile
        if (
            name is not None
            and active is not None
            and active.index == page.scratch_slot
        ):
            page.save_active_as_user_profile(name)
            ap._set_active_user_profile(name)

    def _on_notification_error_close_clicked(self, button) -> None:
        self._hide_notification_error()

    def _on_profile_row_activated(self, listbox: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        if isinstance(row, UserProfileRow):
            assert self._autopilot_page is not None
            if self._autopilot_page.load_user_profile(row.sw_name):
                self._editing_sw_profile = row.sw_name
                if self._device is not None and self._device.active_profile is not None:
                    self._set_profile(self._device.active_profile)
                self.label_profile.set_label(row.sw_name)
                self.listbox_profiles.select_row(row)
                self.popover_profiles.popdown()
        elif isinstance(row, ProfileRow):
            expected = row.profile.index
            try:
                self._editing_sw_profile = None
                ap._set_active_user_profile(None)
                row.set_active()
                try:
                    ap.ensure_valid_active_resolution(row.profile)
                except Exception as e:
                    print(f"Could not heal active resolution: {e}", file=sys.stderr)
                if self._device is not None:
                    self._device.commit()
                    ap.schedule_settled_recommit(self._device, expected)
                self._set_profile(row.profile)
                self.popover_profiles.popdown()
            except Exception as e:
                print(f"Failed to activate profile {expected}: {e}", file=sys.stderr)
                self._show_notification_error()
            finally:
                GLib.timeout_add(600, self._verify_active_profile, expected)

    def _on_add_profile_button_clicked(self, button: Gtk.Button) -> None:
        assert self._device is not None
        if self._autopilot_page is not None:
            def _saved(saved):
                if saved:
                    self._editing_sw_profile = saved
                    self._refresh_user_profile_rows()
                    self._autopilot_page.refresh_rules()
                    if self._device.active_profile is not None:
                        self._set_profile(self._device.active_profile)
                    self.popover_profiles.popdown()

            self._autopilot_page.save_current_setup_dialog(self.get_root(), on_saved=_saved)
            return
        for profile in self._device.profiles:
            if not profile.disabled:
                profile.disabled = False
                break

    def _on_profile_notify_disabled(
        self, profile: RatbagdProfile, pspec: Optional[GObject.ParamSpec]
    ) -> None:
        assert self._device is not None
        self.add_profile_button.set_sensitive(True)

    def _on_profile_notify_dirty(
        self, profile: RatbagdProfile, pspec: Optional[GObject.ParamSpec]
    ) -> None:
        assert self._device is not None
        device_dirty = any(p.dirty for p in self._device.profiles)
        self._button_commit.set_sensitive(device_dirty)
        self._update_header_controls_visibility()

    def _on_top_level_tab_changed(
        self, _stack: Adw.ViewStack, _pspec: Optional[GObject.ParamSpec]
    ) -> None:
        self._update_header_controls_visibility()
        if self.top_stack.get_visible_child_name() == "autopilot" and self._autopilot_page is not None:
            self._autopilot_page.refresh_rules()

    def _update_header_controls_visibility(self) -> None:
        if self._device is None:
            return
        is_mousesetup = self.top_stack.get_visible_child_name() == "mousesetup"
        device_dirty = any(p.dirty for p in self._device.profiles)
        self._button_commit.set_visible(is_mousesetup and device_dirty)

    def shutdown(self) -> None:
        if self._state_monitor is not None:
            self._state_monitor.cancel()
            self._state_monitor = None
        if self._notification_error_timeout_id != 0:
            GLib.Source.remove(self._notification_error_timeout_id)
            self._notification_error_timeout_id = 0
        if self._autopilot_page is not None:
            self._autopilot_page.shutdown()
