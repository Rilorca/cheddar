# SPDX-License-Identifier: GPL-2.0-or-later

from gettext import gettext as _
from typing import Optional

from .leddialog import LedDialog
from .mousemap import MouseMap
from .optionbutton import OptionButton
from .ratbagd import RatbagdDevice, RatbagdLed, RatbagdProfile
from .util.gobject import connect_signal_with_weak_ref

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, GObject  # noqa


@Gtk.Template(resource_path="/io/github/rilorca/Cheddar/ui/LedsPage.ui")
class LedsPage(Gtk.Box):
    """The LED configuration stack page."""

    __gtype_name__ = "LedsPage"

    mousemap_box: Gtk.Box = Gtk.Template.Child()  # type: ignore
    btn_reset_leds: Gtk.Button = Gtk.Template.Child()  # type: ignore

    def __init__(
        self, ratbagd_device: RatbagdDevice, profile: RatbagdProfile, *args, **kwargs
    ) -> None:
        super().__init__(*args, **kwargs)
        self._device = ratbagd_device
        self._profile = profile

        self._mousemap = MouseMap("#Leds", self._device, spacing=20, border_width=20)
        self.mousemap_box.append(self._mousemap)
        self._sizegroup = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)

        for led in profile.leds:
            mode = _(RatbagdLed.LED_DESCRIPTION[led.mode])
            button = OptionButton(mode)
            button.connect("clicked", self._on_button_clicked, led)

            connect_signal_with_weak_ref(
                self, led, "notify::mode", self._on_led_mode_changed, button
            )

            self._mousemap.add(button, f"#led{led.index}")
            self._sizegroup.add_widget(button)

        self.btn_reset_leds.connect("clicked", self._on_reset_clicked)

    def _on_reset_clicked(self, _btn: Gtk.Button) -> None:
        for led in self._profile.leds:
            if RatbagdLed.Mode.CYCLE in led.modes:
                led.mode = RatbagdLed.Mode.CYCLE
            elif RatbagdLed.Mode.STATIC in led.modes:
                led.mode = RatbagdLed.Mode.STATIC
                led.color = (0, 200, 255)
            led.brightness = 100

    def _on_led_mode_changed(
        self, led: RatbagdLed, pspec: Optional[GObject.ParamSpec], button: OptionButton
    ) -> None:
        mode = _(RatbagdLed.LED_DESCRIPTION[led.mode])
        button.set_label(mode)

    def _on_button_clicked(self, button: OptionButton, led: RatbagdLed) -> None:
        dialog = LedDialog(
            led,
            transient_for=self.get_root() if isinstance(self.get_root(), Gtk.Window) else None,
        )
        dialog.connect("response", self._on_dialog_response, led)
        dialog.present()

    def _on_dialog_response(
        self, dialog: LedDialog, response: int, led: RatbagdLed
    ) -> None:
        if response == Gtk.ResponseType.APPLY:
            led.mode = dialog.mode
            led.color = dialog.color
            led.brightness = dialog.brightness
            led.effect_duration = dialog.effect_duration
        dialog.close()
