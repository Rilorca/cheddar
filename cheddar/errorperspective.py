# SPDX-License-Identifier: GPL-2.0-or-later

from typing import Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import GObject, Gtk, Adw  # noqa


@Gtk.Template(resource_path="/io/github/rilorca/Cheddar/ui/ErrorPerspective.ui")
class ErrorPerspective(Gtk.Box):
    """A perspective to present an error condition in a user-friendly manner."""

    __gtype_name__ = "ErrorPerspective"

    status_page: Adw.StatusPage = Gtk.Template.Child()  # type: ignore

    def __init__(self, message: Optional[str] = None, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        if message is not None:
            self.set_message(message)

    @GObject.Property
    def name(self) -> str:
        return "error_perspective"

    @GObject.Property
    def can_go_back(self) -> bool:
        return False

    @GObject.Property
    def can_shutdown(self) -> bool:
        return True

    def set_message(self, message: str) -> None:
        self.status_page.set_title(message)

    def set_detail(self, detail: str) -> None:
        self.status_page.set_description(detail)
