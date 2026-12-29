# SPDX-License-Identifier: GPL-2.0-or-later

from gettext import gettext as _
import sys
from typing import Optional
import gi

from .mousemap import MouseMap
from .ratbagd import RatbagdDevice, RatbagdProfile
from .util.gobject import connect_signal_with_weak_ref

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import GObject, Gtk, Adw  # noqa: E402


@Gtk.Template(resource_path="/io/github/rilorca/Cheddar/ui/AdvancedPage.ui")
class AdvancedPage(Gtk.Box):
    """Advanced settings stack page."""

    __gtype_name__ = "AdvancedPage"

    mousemap_box: Gtk.Box = Gtk.Template.Child()  # type: ignore
    angle_snapping_row: Adw.SwitchRow = Gtk.Template.Child()  # type: ignore
    debounce_row: Adw.ComboRow = Gtk.Template.Child()  # type: ignore
    rate_row: Adw.ActionRow = Gtk.Template.Child()  # type: ignore
    rate_1000: Gtk.ToggleButton = Gtk.Template.Child()  # type: ignore
    rate_125: Gtk.ToggleButton = Gtk.Template.Child()  # type: ignore
    rate_250: Gtk.ToggleButton = Gtk.Template.Child()  # type: ignore
    rate_500: Gtk.ToggleButton = Gtk.Template.Child()  # type: ignore
    rate_button_box: Gtk.Box = Gtk.Template.Child()  # type: ignore
    btn_reset_advanced: Gtk.Button = Gtk.Template.Child()  # type: ignore

    def __init__(
        self, device: RatbagdDevice, profile: RatbagdProfile, *args, **kwargs
    ) -> None:
        super().__init__(*args, **kwargs)

        self._profile = profile
        self._mousemap = MouseMap("#Buttons", device, spacing=20, border_width=20)
        self.mousemap_box.append(self._mousemap)

        model = Gtk.StringList.new([str(ms) for ms in profile.debounces] or [""])
        self.debounce_row.set_model(model)

        self._handler_debounce = self.debounce_row.connect(
            "notify::selected", self._on_debounce_changed
        )

        self._profile_debounce_time_changed_handler = connect_signal_with_weak_ref(
            self, self._profile, "notify::debounce", self._on_profile_debounce_time_changed
        )
        self._update_widget_debounce_time()

        has_debounce = bool(profile.debounces)
        self.debounce_row.set_sensitive(has_debounce)
        if not has_debounce:
            self.debounce_row.set_tooltip_text(_("Not supported by this device"))

        are_report_rates_supported = (
            profile.report_rate != 0 and len(profile.report_rates) != 0
        )
        self.rate_row.set_sensitive(are_report_rates_supported)
        if not are_report_rates_supported:
            msg = _("Not supported by this device")
            self.rate_row.set_tooltip_text(msg)
            self.rate_button_box.set_tooltip_text(msg)
        else:
            self.rate_125.set_sensitive(125 in profile.report_rates)
            self.rate_250.set_sensitive(250 in profile.report_rates)
            self.rate_500.set_sensitive(500 in profile.report_rates)
            self.rate_1000.set_sensitive(1000 in profile.report_rates)

        self._handler_125 = self.rate_125.connect("toggled", self._on_report_rate_toggled, 125)
        self._handler_250 = self.rate_250.connect("toggled", self._on_report_rate_toggled, 250)
        self._handler_500 = self.rate_500.connect("toggled", self._on_report_rate_toggled, 500)
        self._handler_1000 = self.rate_1000.connect("toggled", self._on_report_rate_toggled, 1000)

        self._profile_report_rate_changed_handler = connect_signal_with_weak_ref(
            self, self._profile, "notify::report-rate", self._on_profile_report_rate_changed
        )
        self._update_widget_report_rate()

        self._angle_snapping_switch_handler = self.angle_snapping_row.connect(
            "notify::active", self._on_angle_snapping_changed
        )

        has_angle_snapping = profile.angle_snapping != -1
        self.angle_snapping_row.set_sensitive(has_angle_snapping)
        if not has_angle_snapping:
            self.angle_snapping_row.set_tooltip_text(_("Not supported by this device"))

        self._profile_angle_snapping_changed_handler = connect_signal_with_weak_ref(
            self, self._profile, "notify::angle-snapping", self._on_profile_angle_snapping_changed
        )
        self._update_widget_angle_snapping()

        self.btn_reset_advanced.connect("clicked", self._on_reset_clicked)

    def _on_reset_clicked(self, _button: Gtk.Button) -> None:
        profile = self._profile
        if 1000 in profile.report_rates:
            profile.report_rate = 1000
        elif profile.report_rates:
            profile.report_rate = max(profile.report_rates)

        if profile.angle_snapping != -1:
            profile.angle_snapping = 0

        if profile.debounces:
            profile.debounce = profile.debounces[0]

        self._update_widget_report_rate()
        self._update_widget_angle_snapping()
        self._update_widget_debounce_time()

    def _on_profile_debounce_time_changed(
        self, profile: RatbagdProfile, pspec: Optional[GObject.ParamSpec]
    ) -> None:
        self._update_widget_debounce_time()

    def _update_widget_debounce_time(self) -> None:
        profile = self._profile

        with self.debounce_row.handler_block(self._handler_debounce):
            if profile.debounces and profile.debounce in profile.debounces:
                self.debounce_row.set_selected(profile.debounces.index(profile.debounce))
            else:
                self.debounce_row.set_selected(0)

    def _on_debounce_changed(self, row: Adw.ComboRow, _pspec) -> None:
        idx = row.get_selected()
        profile = self._profile
        if profile.debounces and 0 <= idx < len(profile.debounces):
            with profile.handler_block(self._profile_debounce_time_changed_handler):
                profile.debounce = profile.debounces[idx]

    def _on_angle_snapping_changed(self, row: Adw.SwitchRow, _pspec) -> None:
        profile = self._profile
        with profile.handler_block(self._profile_angle_snapping_changed_handler):
            profile.angle_snapping = 1 if row.get_active() else 0

    def _on_profile_angle_snapping_changed(
        self, profile: RatbagdProfile, pspec: Optional[GObject.ParamSpec]
    ) -> None:
        self._update_widget_angle_snapping()

    def _update_widget_angle_snapping(self) -> None:
        with self.angle_snapping_row.handler_block(self._angle_snapping_switch_handler):
            self.angle_snapping_row.set_active(self._profile.angle_snapping == 1)

    def _on_report_rate_toggled(self, button: Gtk.ToggleButton, rate: int) -> None:
        if not button.get_active():
            return
        profile = self._profile
        with profile.handler_block(self._profile_report_rate_changed_handler):
            profile.report_rate = rate

    def _on_profile_report_rate_changed(
        self, profile: RatbagdProfile, pspec: Optional[GObject.ParamSpec]
    ) -> None:
        self._update_widget_report_rate()

    def _update_widget_report_rate(self) -> None:
        for btn, rate in (
            (self.rate_125, 125),
            (self.rate_250, 250),
            (self.rate_500, 500),
            (self.rate_1000, 1000),
        ):
            handler = getattr(self, f"_handler_{rate}")
            with btn.handler_block(handler):
                if self._profile.report_rate == rate:
                    btn.set_active(True)
                    return

        if self._profile.report_rate != 0:
            print(
                f"Profile was set to a weird report rate: {self._profile.report_rate}",
                file=sys.stderr,
            )
