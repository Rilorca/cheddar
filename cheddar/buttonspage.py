# SPDX-License-Identifier: GPL-2.0-or-later

from gettext import gettext as _
from typing import Optional

from .buttondialog import ButtonDialog
from .keyhumanize import friendly_key, humanize_macro
from .mousemap import MouseMap
from .optionbutton import OptionButton
from .ratbagd import (
    RatbagdButton,
    RatbagdDevice,
    RatbagdProfile,
)
from .resolutionspage import ResolutionsPage
from .util.gobject import connect_signal_with_weak_ref

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, GObject  # noqa


@Gtk.Template(resource_path="/io/github/rilorca/Cheddar/ui/ButtonsPage.ui")
class ButtonsPage(Gtk.Box):
    """The button configuration stack page."""

    __gtype_name__ = "ButtonsPage"

    footer_separator: Gtk.Separator = Gtk.Template.Child()  # type: ignore
    mousemap_box: Gtk.Box = Gtk.Template.Child()  # type: ignore
    resolutions_box: Gtk.Box = Gtk.Template.Child()  # type: ignore
    btn_reset_buttons: Gtk.Button = Gtk.Template.Child()  # type: ignore

    def __init__(
        self, ratbagd_device: RatbagdDevice, profile: RatbagdProfile, *args, **kwargs
    ) -> None:
        super().__init__(*args, **kwargs)

        self._device = ratbagd_device
        self._profile = profile

        self._mousemap = MouseMap("#Buttons", self._device, spacing=20, border_width=20)
        self._mousemap.set_hexpand(True)
        self._mousemap.set_vexpand(True)
        self.mousemap_box.append(self._mousemap)
        self._sizegroup = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)

        if profile.resolutions:
            self.resolutions_box.append(ResolutionsPage(self._device, self._profile))
        else:
            self.resolutions_box.set_visible(False)
            self.footer_separator.set_visible(False)

        for ratbagd_button in profile.buttons:
            button = OptionButton()
            self._on_button_mapping_changed(ratbagd_button, None, button)
            button.connect("clicked", self._on_button_clicked, ratbagd_button)
            connect_signal_with_weak_ref(
                self, ratbagd_button, "notify::mapping", self._on_button_mapping_changed, button
            )
            connect_signal_with_weak_ref(
                self, ratbagd_button, "notify::special", self._on_button_mapping_changed, button
            )
            connect_signal_with_weak_ref(
                self, ratbagd_button, "notify::macro", self._on_button_mapping_changed, button
            )
            connect_signal_with_weak_ref(
                self, ratbagd_button, "notify::key", self._on_button_mapping_changed, button
            )
            connect_signal_with_weak_ref(
                self, ratbagd_button, "notify::action-type", self._on_button_mapping_changed, button
            )
            self._mousemap.add(button, f"#button{ratbagd_button.index}")
            self._sizegroup.add_widget(button)

        self.btn_reset_buttons.connect("clicked", self._on_reset_clicked)

    def _on_reset_clicked(self, _btn: Gtk.Button) -> None:
        for button in self._profile.buttons:
            button.mapping = button.index + 1

    def _on_button_mapping_changed(
        self,
        ratbagd_button: RatbagdButton,
        pspec: Optional[GObject.ParamSpec],
        optionbutton: OptionButton,
    ) -> None:
        action_type = ratbagd_button.action_type
        if action_type == RatbagdButton.ActionType.BUTTON:
            if ratbagd_button.mapping - 1 in RatbagdButton.BUTTON_DESCRIPTION:
                label = _(RatbagdButton.BUTTON_DESCRIPTION[ratbagd_button.mapping - 1])
            else:
                label = _("Button {} click").format(ratbagd_button.mapping - 1)
        elif action_type == RatbagdButton.ActionType.SPECIAL:
            label = _(RatbagdButton.SPECIAL_DESCRIPTION[ratbagd_button.special])
        elif action_type == RatbagdButton.ActionType.MACRO:
            label = humanize_macro(ratbagd_button.macro)
        elif action_type == RatbagdButton.ActionType.KEY:
            label = friendly_key(ratbagd_button.key)
        elif action_type == RatbagdButton.ActionType.NONE:
            label = _("Disabled")
        else:
            label = _("Unknown")
        optionbutton.set_label(label)

    def _on_button_clicked(
        self, button: OptionButton, ratbagd_button: RatbagdButton
    ) -> None:
        buttons = self._profile.buttons
        device_type = self._device.device_type
        dialog = ButtonDialog(
            ratbagd_button,
            buttons,
            device_type,
            title=_("Configure button {}").format(ratbagd_button.index),
            transient_for=self.get_root() if isinstance(self.get_root(), Gtk.Window) else None,
        )
        dialog.connect("response", self._on_dialog_response, ratbagd_button)
        dialog.present()

    def _on_dialog_response(
        self,
        dialog: ButtonDialog,
        response: int,
        ratbagd_button: RatbagdButton,
    ) -> None:
        if response == Gtk.ResponseType.APPLY:
            if dialog.action_type == RatbagdButton.ActionType.NONE:
                ratbagd_button.disable()
            elif dialog.action_type == RatbagdButton.ActionType.BUTTON:
                if dialog.mapping in [
                    ButtonDialog.LEFT_HANDED_MODE,
                    ButtonDialog.RIGHT_HANDED_MODE,
                ]:
                    left = self._find_button_type(0)
                    right = self._find_button_type(1)
                    if left is None or right is None:
                        return
                    if dialog.mapping == ButtonDialog.LEFT_HANDED_MODE:
                        left.mapping, right.mapping = 2, 1
                    elif dialog.mapping == ButtonDialog.RIGHT_HANDED_MODE:
                        left.mapping, right.mapping = 1, 2
                else:
                    ratbagd_button.mapping = dialog.mapping
            elif dialog.action_type == RatbagdButton.ActionType.MACRO:
                ratbagd_button.macro = dialog.mapping
            elif dialog.action_type == RatbagdButton.ActionType.KEY:
                ratbagd_button.key = dialog.mapping
            elif dialog.action_type == RatbagdButton.ActionType.SPECIAL:
                ratbagd_button.special = dialog.mapping
                lower = RatbagdButton.ActionSpecial.PROFILE_CYCLE_UP
                upper = RatbagdButton.ActionSpecial.PROFILE_DOWN
                if lower <= dialog.mapping <= upper:
                    index = ratbagd_button.index
                    for profile in self._device.profiles:
                        if profile is self._profile:
                            continue
                        profile.buttons[index].special = dialog.mapping
        dialog.close()

    def _find_button_type(self, button_type: int) -> Optional[RatbagdButton]:
        for button in self._profile.buttons:
            if button.index == button_type:
                return button
        return None
