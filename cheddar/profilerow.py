# SPDX-License-Identifier: GPL-2.0-or-later

from gettext import gettext as _
import sys
from typing import Optional

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GObject, Gtk  # noqa

from cheddar.ratbagd import RatbagdProfile
from .promptdialog import ask_text
from .util.gobject import connect_signal_with_weak_ref


@Gtk.Template(resource_path="/io/github/rilorca/Cheddar/ui/ProfileRow.ui")
class ProfileRow(Gtk.ListBoxRow):
    """A row in the profile switcher popover for an onboard profile."""

    __gtype_name__ = "ProfileRow"

    title: Gtk.Label = Gtk.Template.Child()  # type: ignore
    edit_button: Gtk.Button = Gtk.Template.Child()  # type: ignore
    delete_button: Gtk.Button = Gtk.Template.Child()  # type: ignore

    def __init__(self, profile: RatbagdProfile, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._profile = profile
        connect_signal_with_weak_ref(
            self, self._profile, "notify::disabled", self._on_profile_notify_disabled
        )

        name = profile.name or f"Profile {profile.index}"
        self.title.set_text(name)
        self.edit_button.connect("clicked", self._on_rename_button_clicked)
        self.delete_button.connect("clicked", self._on_delete_button_clicked)
        self.set_activatable(True)
        self.set_visible(not profile.disabled)

    def _on_rename_button_clicked(self, _button: Gtk.Button) -> None:
        root = self.get_root()

        def _save(new_name):
            if new_name:
                try:
                    self._profile.name = new_name
                except Exception:
                    pass
                self.title.set_text(new_name)

        ask_text(
            root,
            _("Rename Profile"),
            _("Enter a new name for this profile:"),
            self.title.get_text(),
            _save,
        )

    def _on_profile_notify_disabled(
        self, profile: RatbagdProfile, pspec: Optional[GObject.ParamSpec]
    ) -> None:
        self.set_visible(not profile.disabled)

    def _on_delete_button_clicked(self, button: Gtk.Button) -> None:
        if not self._profile.is_active:
            self._profile.disabled = True
        else:
            print("Trying to disable the active profile", file=sys.stderr)

    def set_active(self) -> None:
        self._profile.set_active()

    @GObject.Property
    def name(self) -> str:
        return self.title.get_text()

    @GObject.Property
    def profile(self) -> RatbagdProfile:
        return self._profile
