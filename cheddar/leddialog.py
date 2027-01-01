# SPDX-License-Identifier: GPL-2.0-or-later

from typing import Tuple

from .ratbagd import RatbagdLed

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gdk, GObject, Gtk, Adw  # noqa


@Gtk.Template(resource_path="/io/github/rilorca/Cheddar/ui/LedDialog.ui")
class LedDialog(Adw.Dialog):
    """LED configuration with a single-choice mode selector and global controls.

    Color, brightness and effect duration are shared across modes (solid,
    cycle, breathing). The Off mode shows only its status page.
    """

    __gtype_name__ = "LedDialog"

    __gsignals__ = {
        "response": (GObject.SignalFlags.RUN_FIRST, None, (int,)),
    }

    adjustment_brightness: Gtk.Adjustment = Gtk.Template.Child()  # type: ignore
    adjustment_effect_duration: Gtk.Adjustment = Gtk.Template.Child()  # type: ignore
    colorbutton: Gtk.ColorDialogButton = Gtk.Template.Child()  # type: ignore
    led_off_image: Gtk.Image = Gtk.Template.Child()  # type: ignore
    mode_group: Adw.ToggleGroup = Gtk.Template.Child()  # type: ignore
    stack: Adw.ViewStack = Gtk.Template.Child()  # type: ignore
    color_row: Adw.ActionRow = Gtk.Template.Child()  # type: ignore
    brightness_row: Adw.ActionRow = Gtk.Template.Child()  # type: ignore
    duration_row: Adw.ActionRow = Gtk.Template.Child()  # type: ignore
    duration_scale: Gtk.Scale = Gtk.Template.Child()  # type: ignore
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
        self._mode_names = list(self._modes)

        self.cancel.connect("clicked", lambda *_: self.response(Gtk.ResponseType.CANCEL))
        self.apply.connect("clicked", lambda *_: self.response(Gtk.ResponseType.APPLY))

        for i, name in enumerate(self._mode_names):
            toggle = self.mode_group.get_toggle(i)
            if toggle is not None:
                toggle.set_property("enabled", self._modes[name] in self._led.modes)

        current = None
        for name, mode in self._modes.items():
            if self._led.mode == mode:
                current = name
                break
        if current is None:
            current = next(
                (n for n in self._mode_names if self._modes[n] in self._led.modes),
                "off",
            )
        self.mode_group.set_active_name(current)

        rgba = self._get_led_color_as_rgba()
        self.colorbutton.set_rgba(rgba)
        self.adjustment_brightness.set_value(self._led.brightness)
        self.adjustment_effect_duration.set_value(self._led.effect_duration)
        self.duration_scale.connect("change-value", self._on_change_value)

        self.mode_group.connect("notify::active-name", self._on_mode_changed)
        self._update_visible_controls()

    def _on_mode_changed(self, *_args) -> None:
        self._update_visible_controls()

    def _update_visible_controls(self) -> None:
        name = self.mode_group.get_active_name() or "solid"
        self.stack.set_visible_child_name("off" if name == "off" else "controls")
        self.duration_row.set_visible(name in ("cycle", "breathing"))
        self.color_row.set_sensitive(name != "off")
        self.brightness_row.set_sensitive(name != "off")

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
        name = self.mode_group.get_active_name() or "off"
        return self._modes[name]

    @GObject.Property
    def color(self) -> Tuple[int, int, int]:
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
