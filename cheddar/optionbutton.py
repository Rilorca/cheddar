# SPDX-License-Identifier: GPL-2.0-or-later

from typing import Optional
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa


@Gtk.Template(resource_path="/io/github/rilorca/Cheddar/ui/OptionButton.ui")
class OptionButton(Gtk.Button):
    """A Gtk.Button subclass placed on the mouse SVG map for remapping."""

    __gtype_name__ = "OptionButton"

    label: Gtk.Label = Gtk.Template.Child()  # type: ignore

    def __init__(self, label: Optional[str] = None, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        if label is not None:
            self.set_label(label)

    def set_label(self, label: str) -> None:
        self.label.set_text(label)
