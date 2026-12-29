# SPDX-License-Identifier: GPL-2.0-or-later

from typing import Tuple

from .ratbagd import RatbagdLed

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gdk, GObject, Gtk, Adw  # noqa


@Gtk.Template(resource_path="/io/github/rilorca/Cheddar/ui/LedDialog.ui")
class LedDialog(Adw.Dialog):
    """Dialog to configure LED effects using native GTK4/Libadwaita widgets."""

    __gtype_name__ = "LedDialog"

    __gsignals__ = {
        "response": (GObject.SignalFlags.RUN_FIRST, None, (int,)),
    }

    adjustment_brightness: Gtk.Adjustment = Gtk.Template.Child()  # type: ignore
    adjustment_effect_duration: Gtk.Adjustment = Gtk.Template.Child()  # type: ignore
    colorbutton: Gtk.ColorDialogButton = Gtk.Template.Child()  # type: ignore
    solid_colorbutton: Gtk.ColorDialogButton = Gtk.Template.Child()  # type: ignore
    led_off_image: Gtk.Image = Gtk.Template.Child()  # type: ignore
    duration_scale_cycle: Gtk.Scale = Gtk.Template.Child()  # type: ignore
    duration_scale_breath: Gtk.Scale = Gtk.Template.Child()  # type: ignore
    stack: Adw.ViewStack = Gtk.Template.Child()  # type: ignore
    titlebar: Adw.HeaderBar = Gtk.Template.Child()  # type: ignore
    cancel: Gtk.Button = Gtk.Template.Child()  # type: ignore
    apply: Gtk.Button = Gtk.Template.Child()  # type: ignore

    def __init__(self, ratbagd_led: RatbagdLed, *args, **kwargs) -> None:
        kwargs.pop("use_header_bar", None)
        self._parent_win = kwargs.pop("transient_for", None)
        super().__init__()
        self._led = ratbagd_led
        self._modes = {
            "solid": RatbagdLed.Mode.ON,
            "cycle": RatbagdLed.Mode.CYCLE,
            "breathing": RatbagdLed.Mode.BREATHING,
            "off": RatbagdLed.Mode.OFF,
        }

        self.cancel.connect("clicked", lambda *_: self.response(Gtk.ResponseType.CANCEL))
        self.apply.connect("clicked", lambda *_: self.response(Gtk.ResponseType.APPLY))

        mode = self._led.mode
        current_name = None
        first_visible = None
        for k, v in self._modes.items():
            child = self.stack.get_child_by_name(k)
            if v not in self._led.modes:
                if child is not None:
                    child.set_visible(False)
            else:
                if first_visible is None:
                    first_visible = k
                if mode == v:
                    current_name = k

        self.stack.set_visible_child_name(current_name or first_visible or "off")

        rgba = self._get_led_color_as_rgba()
        self.solid_colorbutton.set_rgba(rgba)
        self.colorbutton.set_rgba(rgba)
        self.adjustment_brightness.set_value(self._led.brightness)
        self.adjustment_effect_duration.set_value(self._led.effect_duration)

        for scale in self._duration_scales():
            scale.connect("change-value", self._on_change_value)

    def _duration_scales(self):
        return [s for s in (self.duration_scale_cycle, self.duration_scale_breath) if s is not None]

    def _on_change_value(
        self, scale: Gtk.Scale, scroll: Gtk.ScrollType, value: float
    ) -> bool:
        step = scale.get_adjustment().get_step_increment()
        scale.set_value(int(round(value / step) * step))
        return True

    def present(self, parent=None) -> None:
        super().present(parent or self._parent_win)

    def close(self) -> bool:
        if self.get_root() is not None:
            return super().close()
        return True

    def response(self, response_id: int) -> None:
        self.emit("response", int(response_id))

    def _get_led_color_as_rgba(self) -> Gdk.RGBA:
        r, g, b = self._led.color
        return Gdk.RGBA(r / 255.0, g / 255.0, b / 255.0, 1.0)

    @GObject.Property
    def mode(self) -> RatbagdLed.Mode:
        visible_child = self.stack.get_visible_child_name()
        assert visible_child is not None
        return self._modes[visible_child]

    @GObject.Property
    def color(self) -> Tuple[int, int, int]:
        if self.mode == RatbagdLed.Mode.ON:
            rgba = self.solid_colorbutton.get_rgba()
        else:
            rgba = self.colorbutton.get_rgba()
        return (
            int(round(rgba.red * 255.0)),
            int(round(rgba.green * 255.0)),
            int(round(rgba.blue * 255.0)),
        )

    @GObject.Property
    def brightness(self) -> int:
        return int(round(self.adjustment_brightness.get_value()))

    @GObject.Property
    def effect_duration(self) -> int:
        return int(round(self.adjustment_effect_duration.get_value()))
