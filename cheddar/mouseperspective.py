# SPDX-License-Identifier: GPL-2.0-or-later

import sys
from gettext import gettext as _
from typing import Optional

from . import autopilot_profiles as ap
from .autopilotpage import AutoPilotPage
from .buttonspage import ButtonsPage
from .profilerow import ProfileRow
from .ratbagd import RatbagdDevice, RatbagdProfile
from .resolutionspage import ResolutionsPage
from .advancedpage import AdvancedPage
from .ledspage import LedsPage
from .util.gobject import connect_signal_with_weak_ref

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gio, GLib, GObject, Gtk  # noqa


class UserProfileRow(Gtk.ListBoxRow):
    """A row in the profile switcher for a user-created (AutoPilot) profile.

    Marked with a person icon to distinguish it from the mouse's onboard
    profiles. Activating it writes the profile onto the mouse.
    """

    def __init__(self, name: str, on_delete, on_rename=None) -> None:
        super().__init__()
        self.sw_name = name
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, border_width=4)
        mark = Gtk.Image.new_from_icon_name(
            "avatar-default-symbolic", Gtk.IconSize.MENU
        )
        mark.set_tooltip_text(_("Your profile — stored on this PC"))
        box.pack_start(mark, False, False, 4)
        lbl = Gtk.Label(label=name, xalign=0, hexpand=True)
        lbl.set_ellipsize(3)  # PANGO_ELLIPSIZE_END
        box.pack_start(lbl, True, True, 0)

        if on_rename is not None:
            edit_btn = Gtk.Button(relief=Gtk.ReliefStyle.NONE)
            edit_btn.add(
                Gtk.Image.new_from_icon_name("document-edit-symbolic", Gtk.IconSize.MENU)
            )
            edit_btn.set_tooltip_text(_("Rename this profile"))
            edit_btn.connect("clicked", lambda _b: on_rename(name))
            box.pack_start(edit_btn, False, False, 0)

        del_btn = Gtk.Button(relief=Gtk.ReliefStyle.NONE)
        del_btn.add(
            Gtk.Image.new_from_icon_name("edit-delete-symbolic", Gtk.IconSize.MENU)
        )
        del_btn.set_tooltip_text(_("Delete this profile"))
        del_btn.connect("clicked", lambda _b: on_delete(name))
        box.pack_start(del_btn, False, False, 0)
        self.add(box)
        self.show_all()

    @GObject.Property
    def name(self) -> str:
        return self.sw_name


@Gtk.Template(resource_path="/io/github/rilorca/Cheddar/ui/MousePerspective.ui")
class MousePerspective(Gtk.Overlay):
    """The perspective to configure a mouse."""

    __gtype_name__ = "MousePerspective"

    _titlebar: Gtk.HeaderBar = Gtk.Template.Child()  # type: ignore
    add_profile_button: Gtk.Button = Gtk.Template.Child()  # type: ignore
    button_commit: Gtk.Button = Gtk.Template.Child()  # type: ignore
    button_profile: Gtk.Button = Gtk.Template.Child()  # type: ignore
    label_profile: Gtk.Label = Gtk.Template.Child()  # type: ignore
    listbox_profiles: Gtk.ListBox = Gtk.Template.Child()  # type: ignore
    notification_error: Gtk.Revealer = Gtk.Template.Child()  # type: ignore
    stack: Gtk.Stack = Gtk.Template.Child()  # type: ignore
    stack_switcher: Gtk.StackSwitcher = Gtk.Template.Child()  # type: ignore

    def __init__(self, *args, **kwargs) -> None:
        """Instantiates a new MousePerspective."""
        Gtk.Overlay.__init__(self, *args, **kwargs)
        self._device: Optional[RatbagdDevice] = None
        self._profile: Optional[RatbagdProfile] = None
        self._notification_error_timeout_id = 0
        self._autopilot_page: Optional[AutoPilotPage] = None
        self._editing_sw_profile: Optional[str] = None
        # Sub-stack holding the per-profile mouse-config pages (Resolutions,
        # Buttons, LEDs, Advanced), nested inside the "Mouse setup" top view.
        self._config_stack: Optional[Gtk.Stack] = None

    @GObject.Property
    def name(self) -> str:
        """The name of this perspective."""
        return "mouse_perspective"

    @GObject.Property
    def titlebar(self) -> Gtk.Widget:
        """The titlebar to this perspective."""
        return self._titlebar

    @GObject.Property
    def can_go_back(self) -> bool:
        """Whether this perspective wants a back button to be displayed in case
        there is more than one connected device."""
        return True

    @GObject.Property
    def can_shutdown(self) -> bool:
        if self._device is None:
            return True

        """Whether this perspective can safely shutdown."""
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
            self,
            self._device,
            "active-profile-changed",
            self._on_active_profile_changed,
        )

        # Two top-level views (Direction A redesign): "AutoPilot" is the home
        # — the game→profile automation you touch daily — and "Mouse setup"
        # holds the per-profile hardware configuration. The header switcher is
        # bound to `stack`, so its two children become the top-level tabs.
        if self._autopilot_page is not None:
            self._autopilot_page.shutdown()
        self._autopilot_page = AutoPilotPage(device)

        self.stack.foreach(Gtk.Widget.destroy)

        # View 1 — AutoPilot home (device-scoped: it survives profile switches
        # because only the nested config stack is rebuilt, never this one).
        self.stack.add_titled(self._autopilot_page, "autopilot", _("AutoPilot"))

        # View 2 — Mouse setup: a centered sub-switcher over the per-profile
        # config pages. Those pages render the connected device's own SVG map,
        # so the mouse shape stays correct for whatever mouse is plugged in.
        mousesetup = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._config_stack = Gtk.Stack()
        self._config_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        sub_switcher = Gtk.StackSwitcher(
            stack=self._config_stack,
            halign=Gtk.Align.CENTER,
            margin_top=8,
            margin_bottom=8,
        )
        sub_switcher.get_style_context().remove_class("linked")
        sub_switcher.get_style_context().add_class("adw-view-switcher")
        mousesetup.pack_start(sub_switcher, False, False, 0)
        mousesetup.pack_start(self._config_stack, True, True, 0)
        mousesetup.show_all()
        self.stack.add_titled(mousesetup, "mousesetup", _("Mouse setup"))

        # Open on the AutoPilot home.
        self.stack.set_visible_child_name("autopilot")
        self.stack.connect("notify::visible-child-name", self._on_top_level_tab_changed)
        self.stack_switcher.get_style_context().remove_class("linked")
        self.stack_switcher.get_style_context().add_class("adw-view-switcher")
        GLib.idle_add(self._update_stack_switcher_pills)

        active_profile = device.active_profile
        assert active_profile is not None
        self._editing_sw_profile = (
            self._autopilot_page.current_user_profile
            if active_profile.index == self._autopilot_page.scratch_slot
            else None
        )
        self._set_profile(active_profile)

        self._update_header_controls_visibility()

        self.listbox_profiles.foreach(Gtk.Widget.destroy)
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

        # AutoPilot reserves one onboard slot for the user's named profiles;
        # hide it from the switcher while AutoPilot is on so nobody edits a
        # slot that gets overwritten on the next game launch.
        self._autopilot_page.connect_enabled_changed(self._update_reserved_slot_row)
        self._update_reserved_slot_row()

        # The user's own profiles list right below the onboard ones.
        self._refresh_user_profile_rows()

        # Two games mapped to different user profiles share the scratch slot,
        # so switching between them never fires active-profile-changed. Watch
        # the shared state file instead — every activate_target (ours or the
        # background daemon's) rewrites it — and refresh the label from it.
        self._state_monitor = Gio.File.new_for_path(ap._STATE_FILE).monitor_file(
            Gio.FileMonitorFlags.NONE, None
        )
        self._state_monitor.connect("changed", self._on_autopilot_state_changed)

    def _on_device_resync(self, _device) -> None:
        # ratbagd reverted the device (an async Commit failed): our caches
        # were already refreshed from D-Bus before this signal, so just
        # show the banner and re-select whatever is truly active instead
        # of keeping a stale profile displayed until restart.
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
        # Safety net for profile switches: if the async Commit failed and
        # ratbagd reverted (Resync), the UI must fall back to the hardware
        # truth instead of displaying the requested profile as active.
        if self._device is None:
            return False
        actual = self._device.active_profile
        if actual is None or actual.index != expected_index:
            if actual is not None:
                self._set_profile(actual)
        return False  # one-shot

    def _on_autopilot_state_changed(self, _monitor, _file, _other, event) -> None:
        if event not in (
            Gio.FileMonitorEvent.CHANGES_DONE_HINT,
            Gio.FileMonitorEvent.CREATED,
        ):
            return
        # Defer briefly: this file event races the D-Bus active-profile
        # update, and refreshing with a stale active index would label the
        # wrong row. A short delay lets both settle.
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
        return False  # one-shot

    def _update_reserved_slot_row(self) -> None:
        page = self._autopilot_page
        if page is None:
            return
        hide = page.autopilot_enabled
        slot = page.scratch_slot
        for row in self.listbox_profiles.get_children():
            if isinstance(row, ProfileRow) and row.profile.index == slot:
                row.set_no_show_all(hide)
                row.set_visible(not hide)

    def _refresh_user_profile_rows(self) -> None:
        if self._autopilot_page is None:
            return
        for row in self.listbox_profiles.get_children():
            if isinstance(row, UserProfileRow):
                self.listbox_profiles.remove(row)
        for name in self._autopilot_page.user_profile_names():
            self.listbox_profiles.add(
                UserProfileRow(name, self._delete_user_profile, self._rename_user_profile)
            )

    def _rename_user_profile(self, old_name: str) -> None:
        dlg = Gtk.Dialog(
            title=_("Rename Profile"),
            transient_for=self.get_toplevel(),
            modal=True,
            use_header_bar=True,
        )
        dlg.add_button(_("_Cancel"), Gtk.ResponseType.CANCEL)
        ok = dlg.add_button(_("_Save"), Gtk.ResponseType.OK)
        ok.get_style_context().add_class("suggested-action")
        dlg.set_default_response(Gtk.ResponseType.OK)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, border_width=18)
        box.add(
            Gtk.Label(
                label=_('Enter a new name for profile "{}":').format(old_name),
                xalign=0,
            )
        )
        entry = Gtk.Entry(
            text=old_name,
            activates_default=True,
        )
        box.add(entry)
        dlg.get_content_area().add(box)
        box.show_all()
        if dlg.run() == Gtk.ResponseType.OK:
            new_name = entry.get_text().strip()
            if new_name and new_name != old_name:
                assert self._autopilot_page is not None
                if self._autopilot_page.rename_user_profile(old_name, new_name):
                    if self._editing_sw_profile == old_name:
                        self._editing_sw_profile = new_name
                    self._refresh_user_profile_rows()
                    if self.label_profile.get_label() == old_name:
                        self.label_profile.set_label(new_name)
        dlg.destroy()

    def _delete_user_profile(self, name: str) -> None:
        confirm = Gtk.MessageDialog(
            transient_for=self.get_toplevel(),
            modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.YES_NO,
            text=_(
                'Delete profile "{}"? Game rules that use it will be removed too.'
            ).format(name),
        )
        if confirm.run() == Gtk.ResponseType.YES:
            assert self._autopilot_page is not None
            self._autopilot_page.delete_user_profile(name)
            self._editing_sw_profile = self._autopilot_page.current_user_profile
            self._refresh_user_profile_rows()
            self._refresh_active_label()
        confirm.destroy()

    def _select_profile_row(self, profile: RatbagdProfile) -> None:
        page = self._autopilot_page
        # When the active profile is the slot AutoPilot manages, what's on
        # the mouse is one of the user's named profiles — label and select
        # that instead of the hidden "Profile N" slot.
        if page is not None and profile.index == page.scratch_slot:
            sw_name = self._editing_sw_profile or page.current_user_profile
            if sw_name:
                self.label_profile.set_label(sw_name)
                for row in self.listbox_profiles.get_children():
                    if isinstance(row, UserProfileRow) and row.sw_name == sw_name:
                        self.listbox_profiles.select_row(row)
                        break
                return
        for row in self.listbox_profiles.get_children():
            if isinstance(row, ProfileRow) and row.profile is profile:
                self.listbox_profiles.select_row(row)
                self.label_profile.set_label(row.name)
                break

    def _set_profile(self, profile: RatbagdProfile) -> None:
        assert self._device is not None

        self._select_profile_row(profile)

        self._profile = profile

        # Only the nested config stack is rebuilt on a profile switch; the
        # AutoPilot home (top-level view) is left untouched.
        if self._config_stack is None:
            return

        # Remember the visible config page so switching profiles (including the
        # ones AutoPilot triggers in the background) doesn't jump back to the
        # first page.
        visible_child_name = self._config_stack.get_visible_child_name()

        self._config_stack.foreach(Gtk.Widget.destroy)
        if profile.resolutions:
            self._config_stack.add_titled(
                ResolutionsPage(self._device, profile), "resolutions", _("Resolutions")
            )
        if profile.buttons:
            self._config_stack.add_titled(
                ButtonsPage(self._device, profile), "buttons", _("Buttons")
            )
        if profile.leds:
            self._config_stack.add_titled(
                LedsPage(self._device, profile), "leds", _("LEDs")
            )
        # TODO: get rid of this duplicated logic.
        are_report_rates_supported = (
            profile.report_rate != 0 and len(profile.report_rates) != 0
        )
        if (
            profile.angle_snapping != -1
            or profile.debounces
            or are_report_rates_supported
        ):
            self._config_stack.add_titled(
                AdvancedPage(self._device, profile), "advanced", _("Advanced")
            )

        # Restore the previously visible config page if it still exists.
        if (
            visible_child_name is not None
            and self._config_stack.get_child_by_name(visible_child_name) is not None
        ):
            self._config_stack.set_visible_child_name(visible_child_name)

        self._config_stack.show_all()

        self._on_profile_notify_dirty(profile, None)

    def _hide_notification_error(self) -> None:
        if self._notification_error_timeout_id != 0:
            GLib.Source.remove(self._notification_error_timeout_id)
            self._notification_error_timeout_id = 0
        self.notification_error.set_reveal_child(False)

    def _show_notification_error(self) -> None:
        self.notification_error.set_reveal_child(True)
        self._notification_error_timeout_id = GLib.timeout_add_seconds(
            5, self._on_notification_error_timeout
        )

    def _on_active_profile_changed(
        self, _device: RatbagdDevice, profile: RatbagdProfile
    ) -> None:
        # TODO: preserve the active tab.
        self._set_profile(profile)

    def _on_notification_error_timeout(self) -> bool:
        self._hide_notification_error()
        return False

    @Gtk.Template.Callback("_on_save_button_clicked")
    def _on_save_button_clicked(self, _button: Gtk.Button) -> None:
        assert self._device is not None
        self._device.commit()
        # If the active profile is a user profile loaded on the scratch slot,
        # persist the edits back to its stored definition too — otherwise
        # "Apply" would only touch the mouse's scratch slot, which gets
        # overwritten on the next game launch, losing the changes.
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

    @Gtk.Template.Callback("_on_notification_error_close_clicked")
    def _on_notification_error_close_clicked(self, button: Gtk.Button) -> None:
        self._hide_notification_error()

    @Gtk.Template.Callback("_on_profile_row_activated")
    def _on_profile_row_activated(
        self, listbox: Gtk.ListBox, row: Gtk.ListBoxRow
    ) -> None:
        if isinstance(row, UserProfileRow):
            # A user profile: write it onto the mouse's reserved slot.
            assert self._autopilot_page is not None
            if self._autopilot_page.load_user_profile(row.sw_name):
                self._editing_sw_profile = row.sw_name
                if self._device is not None and self._device.active_profile is not None:
                    self._set_profile(self._device.active_profile)
                self.label_profile.set_label(row.sw_name)
                self.listbox_profiles.select_row(row)
                popover = self.button_profile.get_popover()
                if popover is not None:
                    popover.popdown()
        else:
            # NOTE: Device.Commit() after SetActive is mandatory, not
            # optional (verified with live dumps on a G600): SetActive
            # alone only flips ratbagd's in-memory IsActive, the mouse
            # hardware stays on the previous profile, and a DPI button
            # that only exists on the requested profile appears dead.
            # Healing runs first so a single commit flushes everything.
            expected = row.profile.index
            try:
                self._editing_sw_profile = None
                ap._set_active_user_profile(None)
                row.set_active()
                try:
                    ap.ensure_valid_active_resolution(row.profile)
                except Exception as e:
                    print(
                        f"Could not heal active resolution: {e}",
                        file=sys.stderr,
                    )
                if self._device is not None:
                    self._device.commit()
                    # Settled re-commit (see schedule_settled_recommit):
                    # replicates the manual "Apply" that unwedges the
                    # on-mouse DPI-cycle button on G600-class hardware.
                    ap.schedule_settled_recommit(self._device, expected)
                self._set_profile(row.profile)
                popover = self.button_profile.get_popover()
                if popover is not None:
                    popover.popdown()
            except Exception as e:
                print(f"Failed to activate profile {expected}: {e}", file=sys.stderr)
                self._show_notification_error()
            finally:
                GLib.timeout_add(600, self._verify_active_profile, expected)

    @Gtk.Template.Callback("_on_add_profile_button_clicked")
    def _on_add_profile_button_clicked(self, button: Gtk.Button) -> None:
        assert self._device is not None
        # Fork behavior: create a new user profile from the mouse's current
        # setup (the upstream behavior — enabling a disabled onboard slot —
        # doesn't apply to mice like the G600 whose slots are all enabled).
        if self._autopilot_page is not None:
            saved = self._autopilot_page.save_current_setup_dialog(self.get_toplevel())
            if saved:
                self._editing_sw_profile = saved
                self._refresh_user_profile_rows()
                self._autopilot_page.refresh_rules()
                if self._device.active_profile is not None:
                    self._set_profile(self._device.active_profile)
                popover = self.button_profile.get_popover()
                if popover is not None:
                    popover.popdown()
            return
        # No AutoPilot page (shouldn't happen): fall back to upstream behavior.
        for profile in self._device.profiles:
            if not profile.disabled:
                continue
            profile.disabled = False
            break

    def _on_profile_notify_disabled(
        self, profile: RatbagdProfile, pspec: Optional[GObject.ParamSpec]
    ) -> None:
        assert self._device is not None

        # Always sensitive in this fork: the button creates user profiles.
        self.add_profile_button.set_sensitive(True)

    def _on_profile_notify_dirty(
        self, profile: RatbagdProfile, pspec: Optional[GObject.ParamSpec]
    ) -> None:
        assert self._device is not None

        device_dirty = any(p.dirty for p in self._device.profiles)

        style_context = self.button_commit.get_style_context()
        if device_dirty:
            style_context.add_class("suggested-action")
            self.button_commit.set_sensitive(True)
        else:
            # There is no way to make a single profile non-dirty, so this works
            # for now. Ideally, this should however check if there are any other
            # profiles on the device that are dirty.
            style_context.remove_class("suggested-action")
            self.button_commit.set_sensitive(False)
        self._update_header_controls_visibility()

    def _on_top_level_tab_changed(
        self, _stack: Gtk.Stack, _pspec: Optional[GObject.ParamSpec]
    ) -> None:
        self._update_header_controls_visibility()
        if self.stack.get_visible_child_name() == "autopilot" and self._autopilot_page is not None:
            self._autopilot_page.refresh_rules()

    def _update_header_controls_visibility(self) -> None:
        if self._device is None:
            return
        is_mousesetup = self.stack.get_visible_child_name() == "mousesetup"
        device_dirty = any(p.dirty for p in self._device.profiles)
        self.button_profile.set_visible(True)
        self.button_commit.set_visible(is_mousesetup and device_dirty)

    def _update_stack_switcher_pills(self) -> bool:
        if not hasattr(self, "stack_switcher") or self.stack_switcher is None:
            return False
        self.stack_switcher.get_style_context().remove_class("linked")
        self.stack_switcher.get_style_context().add_class("adw-view-switcher")
        tabs = [
            ("media-flash-symbolic", _("AutoPilot")),
            ("input-mouse-symbolic", _("Mouse setup")),
        ]
        children = self.stack_switcher.get_children()
        for i, (icon_name, title) in enumerate(tabs):
            if i < len(children):
                btn = children[i]
                btn.get_style_context().remove_class("linked")
                btn.get_style_context().add_class("adw-view-tab")
                old = btn.get_child()
                if old:
                    btn.remove(old)
                box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                img = Gtk.Image.new_from_icon_name(icon_name, Gtk.IconSize.BUTTON)
                lbl = Gtk.Label(label=title)
                box.pack_start(img, False, False, 0)
                box.pack_start(lbl, False, False, 0)
                box.show_all()
                btn.add(box)
        return False  # GLib.idle_add one-shot

    def shutdown(self) -> None:
        """Release resources held by this perspective.

        Called by Window when the application window is destroyed. This cannot
        be a delete-event handler: that signal is only emitted on toplevels,
        and this perspective is a Gtk.Overlay nested inside the window.
        """
        if self._autopilot_page is not None:
            self._autopilot_page.shutdown()
