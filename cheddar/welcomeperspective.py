# SPDX-License-Identifier: GPL-2.0-or-later

from typing import List

from .devicerow import DeviceRow
from .ratbagd import RatbagdDevice
from .util.gobject import clear_listbox

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GObject, Gtk  # noqa


@Gtk.Template(resource_path="/io/github/rilorca/Cheddar/ui/WelcomePerspective.ui")
class WelcomePerspective(Gtk.Box):
    """A perspective to present a list of devices for the user to pick one to
    configure."""

    __gtype_name__ = "WelcomePerspective"

    __gsignals__ = {
        "device-selected": (
            GObject.SignalFlags.RUN_FIRST,
            None,
            (GObject.TYPE_PYOBJECT,),
        ),
    }

    listbox: Gtk.ListBox = Gtk.Template.Child()  # type: ignore

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.listbox.set_sort_func(self._listbox_sort_func)
        self.listbox.set_activate_on_single_click(True)
        self.listbox.connect("row-activated", self._on_device_row_activated)

    def set_devices(self, devices: List[RatbagdDevice]) -> None:
        clear_listbox(self.listbox)
        for device in devices:
            self.add_device(device)

    def add_device(self, device: RatbagdDevice) -> None:
        self.listbox.append(DeviceRow(device))

    def remove_device(self, device: RatbagdDevice) -> None:
        child = self.listbox.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            if getattr(child, "_device", None) is device:
                self.listbox.remove(child)
            child = nxt

    @GObject.Property
    def name(self) -> str:
        return "welcome_perspective"

    @GObject.Property
    def can_go_back(self) -> bool:
        return False

    @GObject.Property
    def can_shutdown(self) -> bool:
        return True

    def _on_device_row_activated(self, listbox: Gtk.ListBox, row: DeviceRow) -> None:
        self.emit("device-selected", row.device)

    def _listbox_sort_func(self, row1: DeviceRow, row2: DeviceRow) -> int:
        name1 = row1.device.name.casefold()
        name2 = row2.device.name.casefold()
        if name1 < name2:
            return -1
        if name1 == name2:
            return 0
        return 1
