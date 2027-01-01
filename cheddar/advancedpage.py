# SPDX-License-Identifier: GPL-2.0-or-later

from gettext import gettext as _
import sys
from typing import Optional
import gi

from . import autopilot_profiles as ap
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
    rate_group: Adw.ToggleGroup = Gtk.Template.Child()  # type: ignore
    btn_reset_advanced: Gtk.Button = Gtk.Template.Child()  # type: ignore
    btn_lock_rate: Gtk.ToggleButton = Gtk.Template.Child()  # type: ignore

    _RATES = (125, 250, 500, 1000)

    def __init__(
        self,
        device: RatbagdDevice,
        profile: RatbagdProfile,
        *args,
        sw_profile_name: Optional[str] = None,
        **kwargs,
    ) -> None:
        super().__init__(*args, **kwargs)

        self._profile = profile
        self._sw_profile_name = sw_profile_name
        locks = ap.get_profile_locks(sw_profile_name)
        self.btn_lock_rate.set_active(locks.get("rate", False))
        if sw_profile_name:
            self.btn_lock_rate.set_visible(True)
            self.btn_lock_rate.connect("toggled", self._on_lock_toggled)
        else:
            self.btn_lock_rate.set_visible(False)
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
        self.rate_group.set_sensitive(are_report_rates_supported)
        if not are_report_rates_supported:
            msg = _("Not supported by this device")
            self.rate_row.set_tooltip_text(msg)
            self.rate_group.set_tooltip_text(msg)
        else:
            for i, rate in enumerate(self._RATES):
                tog = self.rate_group.get_toggle(i)
                if tog is not None:
                    tog.set_property("enabled", rate in profile.report_rates)

        self._rate_handler = self.rate_group.connect("notify::active", self._on_rate_changed)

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

    def _on_lock_toggled(self, button: Gtk.ToggleButton) -> None:
        if self._sw_profile_name:
            ap.set_profile_lock(
                self._sw_profile_name, "rate", button.get_active()
            )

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

    def _on_rate_changed(self, group: Adw.ToggleGroup, _pspec) -> None:
        name = group.get_active_name()
        if not name:
            return
        rate = int(name)
        tog = group.get_toggle_by_name(name) if hasattr(group, "get_toggle_by_name") else None
        if tog is not None and not tog.get_property("enabled"):
            return
        profile = self._profile
        with profile.handler_block(self._profile_report_rate_changed_handler):
            profile.report_rate = rate

    def _on_profile_report_rate_changed(
        self, profile: RatbagdProfile, pspec: Optional[GObject.ParamSpec]
    ) -> None:
        self._update_widget_report_rate()

    def _update_widget_report_rate(self) -> None:
        target = str(self._profile.report_rate)
        supported = self._profile.report_rates or []
        with self.rate_group.handler_block(self._rate_handler):
            if int(target) in self._RATES and self._profile.report_rate in supported:
                self.rate_group.set_active_name(target)
                return
            # Fall back to highest supported rate if current rate is outside group
            enabled_rates = [r for r in self._RATES if r in supported]
            if enabled_rates:
                self.rate_group.set_active_name(str(max(enabled_rates)))
                return

        if self._profile.report_rate != 0:
            print(
                f"Profile was set to a weird report rate: {self._profile.report_rate}",
                file=sys.stderr,
            )
