# SPDX-License-Identifier: GPL-2.0-or-later

from typing import Optional

import gi

from .ratbagd import RatbagdResolution
from .util.gobject import connect_signal_with_weak_ref

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, GObject, Gtk  # noqa


@Gtk.Template(resource_path="/io/github/rilorca/Cheddar/ui/ResolutionRow.ui")
class ResolutionRow(Gtk.ListBoxRow):
    """A Gtk.ListBoxRow subclass containing the widgets to configure a
    resolution."""

    __gtype_name__ = "ResolutionRow"

    active_button: Gtk.Button = Gtk.Template.Child()  # type: ignore
    active_label: Gtk.Label = Gtk.Template.Child()  # type: ignore
    disable_button: Gtk.ToggleButton = Gtk.Template.Child()  # type: ignore
    dpi_label: Gtk.Label = Gtk.Template.Child()  # type: ignore
    dpi_entry: Gtk.Entry = Gtk.Template.Child()  # type: ignore
    revealer: Gtk.Revealer = Gtk.Template.Child()  # type: ignore
    scale: Gtk.Scale = Gtk.Template.Child()  # type: ignore

    CAP_SEPARATE_XY_RESOLUTION = False
    CAP_DISABLE = False

    def __init__(
        self, resolution: RatbagdResolution, resolutions_page, *args, **kwargs
    ) -> None:
        super().__init__(*args, **kwargs)

        self.resolutions_page = resolutions_page
        self._resolution = resolution
        self.resolutions = resolution.resolutions
        self._commit_timer_id = 0

        self._scale_handler = self.scale.connect("value-changed", self._on_scale_value_changed)
        self.scale.connect("change-value", self._on_change_value)
        self._disabled_button_handler = self.disable_button.connect("toggled", self._on_disable_button_toggled)
        self.active_button.connect("clicked", self._on_active_button_clicked)
        self.dpi_entry.connect("activate", self._on_dpi_entry_activate)

        focus_ctrl = Gtk.EventControllerFocus()
        focus_ctrl.connect("enter", self._on_dpi_entry_focus_in)
        focus_ctrl.connect("leave", self._on_dpi_entry_focus_out)
        self.dpi_entry.add_controller(focus_ctrl)

        scroll_ctrl = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.BOTH_AXES)
        scroll_ctrl.connect("scroll", lambda *_: True)
        self.scale.add_controller(scroll_ctrl)

        self._active_handler = connect_signal_with_weak_ref(
            self, resolution, "notify::is-active", self._on_status_changed
        )
        self._disabled_handler = connect_signal_with_weak_ref(
            self, resolution, "notify::is-disabled", self._on_status_changed
        )
        connect_signal_with_weak_ref(
            self, resolution, "notify::resolution", self._on_profile_resolution_changed
        )

        self.CAP_SEPARATE_XY_RESOLUTION = RatbagdResolution.CAP_SEPARATE_XY_RESOLUTION in resolution.capabilities
        self.CAP_DISABLE = RatbagdResolution.CAP_DISABLE in resolution.capabilities

        self.active_label.set_visible(False)
        if not self.CAP_DISABLE:
            self.disable_button.set_visible(False)

        if self.resolutions:
            res = resolution.resolution[0]
            minres = self.resolutions[0]
            maxres = self.resolutions[-1]
        else:
            res = resolution.resolution[0] if resolution.resolution else 800
            minres, maxres = 100, 12000
        res_num_chars = max(3, len(str(maxres)))

        self.dpi_entry.set_width_chars(res_num_chars)
        self.dpi_entry.set_max_length(res_num_chars)

        with self.scale.handler_block(self._scale_handler):
            self.scale.props.adjustment.configure(res, minres, maxres, 50, 50, 0)
            self.scale.set_value(res)
        if resolution.is_disabled and self.CAP_DISABLE:
            with self.disable_button.handler_block(self._disabled_button_handler):
                self.disable_button.set_active(True)
        self._on_status_changed(resolution, _pspec=None)

    def _on_change_value(
        self, scale: Gtk.Scale, scroll: Gtk.ScrollType, value: float
    ) -> bool:
        if not self.resolutions:
            return False
        value = min(max(self.resolutions[0], value), self.resolutions[-1])

        lo = max(r for r in self.resolutions if r <= value)
        hi = min(r for r in self.resolutions if r >= value)
        value = lo if value - lo < hi - value else hi

        scale.set_value(value)
        self.dpi_entry.set_text(str(value))

        idx = self.resolutions.index(value)
        if idx < len(self.resolutions) - 1:
            delta = self.resolutions[idx + 1] - self.resolutions[idx]
            scale.props.adjustment.set_step_increment(delta)
            scale.props.adjustment.set_page_increment(delta)

        return True

    def _on_disable_button_toggled(self, togglebutton: Gtk.Button) -> None:
        self._resolution.set_disabled(togglebutton.get_active())
        self._on_status_changed(self._resolution, _pspec=None)

    def _on_active_button_clicked(self, _button: Gtk.Button) -> None:
        self._resolution.set_active()
        if (
            hasattr(self, "resolutions_page")
            and hasattr(self.resolutions_page, "_device")
            and self.resolutions_page._device is not None
        ):
            self.resolutions_page._device.commit()

    def _on_scale_value_changed(self, scale: Gtk.Scale) -> None:
        res = int(scale.get_value())
        self._on_dpi_values_changed(res=res)

    def _on_status_changed(
        self, resolution: RatbagdResolution, _pspec: Optional[GObject.ParamSpec]
    ) -> None:
        self._on_dpi_values_changed()
        if resolution.is_active:
            self.active_label.set_visible(True)
            self.active_button.set_sensitive(False)
            self.disable_button.set_sensitive(False)
        else:
            self.active_label.set_visible(False)
            self.active_button.set_sensitive(True)
            if self.CAP_DISABLE:
                with self.disable_button.handler_block(self._disabled_button_handler):
                    self.disable_button.set_sensitive(not resolution.is_default)
                    if resolution.is_disabled:
                        self.disable_button.set_active(True)
                        self.active_button.set_sensitive(False)
                        self.dpi_label.set_sensitive(False)
                        self.dpi_entry.set_sensitive(False)
                        self.scale.set_sensitive(False)
                    else:
                        self.disable_button.set_active(False)
                        self.dpi_label.set_sensitive(True)
                        self.dpi_entry.set_sensitive(True)
                        self.scale.set_sensitive(True)

    def toggle_revealer(self) -> None:
        reveal = not self.revealer.get_reveal_child()
        self.revealer.set_reveal_child(reveal)
        if reveal:
            self.dpi_entry.grab_focus()

    def _commit_device(self) -> bool:
        self._commit_timer_id = 0
        if (
            hasattr(self, "resolutions_page")
            and hasattr(self.resolutions_page, "_device")
            and self.resolutions_page._device is not None
        ):
            self.resolutions_page._device.commit()
        return False

    def _on_dpi_values_changed(self, res: Optional[int] = None) -> None:
        if res is None:
            res = self._resolution.resolution[0]
        new_res = (res, res) if self.CAP_SEPARATE_XY_RESOLUTION else (res,)
        self.dpi_entry.set_text(str(res))

        if new_res != self._resolution.resolution:
            self._resolution.resolution = new_res
            if self._resolution.is_active:
                if self._commit_timer_id != 0:
                    GLib.source_remove(self._commit_timer_id)
                self._commit_timer_id = GLib.timeout_add(150, self._commit_device)

    def _on_dpi_entry_activate(self, entry: Gtk.Entry) -> None:
        try:
            res = int(entry.get_text())
            closest_res = min(self.resolutions, key=lambda x: abs(x - res))
            entry.set_text(str(closest_res))
            self._on_dpi_values_changed(res=closest_res)

            with self.scale.handler_block(self._scale_handler):
                self.scale.set_value(res)
        except ValueError:
            entry.set_text(str(self._resolution.resolution[0]))

    def _on_dpi_entry_focus_in(self, _ctrl) -> None:
        if not self.revealer.get_reveal_child():
            if self.resolutions_page is not None:
                self.resolutions_page.on_row_activated(None, self)

    def _on_dpi_entry_focus_out(self, _ctrl) -> None:
        self._on_dpi_entry_activate(self.dpi_entry)

    def _on_profile_resolution_changed(
        self, resolution: RatbagdResolution, _pspec: GObject.ParamSpec
    ) -> None:
        with self.scale.handler_block(self._scale_handler):
            res = resolution.resolution[0]
            self.scale.set_value(res)
            self.dpi_entry.set_text(str(res))
