# SPDX-License-Identifier: GPL-2.0-or-later

from gettext import gettext as _
from cheddar.svg import get_svg

import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Rsvg", "2.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, GObject, Gtk, Rsvg  # noqa

from .ratbagd import RatbagdDevice


@Gtk.Template(resource_path="/io/github/rilorca/Cheddar/ui/DeviceRow.ui")
class DeviceRow(Gtk.ListBoxRow):
    """A Gtk.ListBoxRow subclass to present devices in the welcome
    perspective."""

    __gtype_name__ = "DeviceRow"

    image: Gtk.Image = Gtk.Template.Child()  # type: ignore
    title: Gtk.Label = Gtk.Template.Child()  # type: ignore

    def __init__(self, device: RatbagdDevice, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._device = device
        self.set_activatable(True)

        self.title.set_text(device.name)
        if device.firmware_version:
            self.set_tooltip_text(f"{_('Firmware')}: {device.firmware_version}")

        try:
            svg_bytes = get_svg(device.model)
            assert svg_bytes is not None
            handle = Rsvg.Handle.new_from_data(svg_bytes)
            assert handle is not None
            svg = handle.get_pixbuf_sub("#Device")
            if svg is not None:
                self.image.set_from_paintable(Gdk.Texture.new_for_pixbuf(svg))
        except Exception as e:
            print(f"Device {device.name} icon: {e}", file=sys.stderr)

    @GObject.Property
    def device(self) -> RatbagdDevice:
        return self._device
