# SPDX-License-Identifier: GPL-2.0-or-later

from gettext import gettext as _
from typing import Optional

from . import autopilot_profiles as ap
from . import game_catalog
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
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk, GObject  # noqa


@Gtk.Template(resource_path="/io/github/rilorca/Cheddar/ui/ButtonsPage.ui")
class ButtonsPage(Gtk.Box):
    """The button configuration stack page."""

    __gtype_name__ = "ButtonsPage"

    footer_separator: Gtk.Separator = Gtk.Template.Child()  # type: ignore
    layer_box: Gtk.Box = Gtk.Template.Child()  # type: ignore
    layer_group: Adw.ToggleGroup = Gtk.Template.Child()  # type: ignore
    mousemap_box: Gtk.Box = Gtk.Template.Child()  # type: ignore
    resolutions_box: Gtk.Box = Gtk.Template.Child()  # type: ignore
    btn_reset_buttons: Gtk.Button = Gtk.Template.Child()  # type: ignore
    locks_box: Gtk.Box = Gtk.Template.Child()  # type: ignore
    btn_lock_buttons: Gtk.ToggleButton = Gtk.Template.Child()  # type: ignore
    btn_lock_dpi: Gtk.ToggleButton = Gtk.Template.Child()  # type: ignore

    def __init__(
        self,
        ratbagd_device: RatbagdDevice,
        profile: RatbagdProfile,
        *args,
        sw_profile_name: Optional[str] = None,
        **kwargs,
    ) -> None:
        super().__init__(*args, **kwargs)

        self._device = ratbagd_device
        self._profile = profile
        self._sw_profile_name = sw_profile_name
        locks = ap.get_profile_locks(sw_profile_name)
        self.btn_lock_buttons.set_active(locks.get("buttons", False))
        self.btn_lock_dpi.set_active(locks.get("dpi", False))
        if sw_profile_name:
            self.locks_box.set_visible(True)
            self.btn_lock_buttons.connect(
                "toggled", self._on_lock_toggled, "buttons"
            )
            self.btn_lock_dpi.connect("toggled", self._on_lock_toggled, "dpi")
        else:
            self.locks_box.set_visible(False)
        self._game_action_groups = game_catalog.actions_for_profile(
            profile, ratbagd_device, sw_profile_name=sw_profile_name
        )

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

        self._option_buttons = {}
        self._normal_widgets = []
        self._gshift_widgets = []

        buttons = list(profile.buttons)
        placeable = sorted(
            (
                button
                for button in buttons
                if self._mousemap.has_svg_button(f"#button{button.index}")
            ),
            key=lambda button: button.index,
        )
        placeable_indices = {button.index for button in placeable}
        base_count = len(placeable)

        # G600-style G-Shift layer: buttons after the phantom slot (index ==
        # base_count) mirror the base buttons one-to-one in the same SVG spots.
        gshift_by_base: dict[int, RatbagdButton] = {}
        if base_count:
            for button in buttons:
                if button.index in placeable_indices:
                    continue
                position = button.index - (base_count + 1)
                if 0 <= position < base_count:
                    gshift_by_base.setdefault(placeable[position].index, button)

        for ratbagd_button in placeable:
            self._normal_widgets.append(
                self._create_button_widget(
                    ratbagd_button, ratbagd_button.index, visible=True
                )
            )
        for base_index, ratbagd_button in sorted(gshift_by_base.items()):
            self._gshift_widgets.append(
                self._create_button_widget(ratbagd_button, base_index, visible=False)
            )

        if self._gshift_widgets:
            self.layer_box.set_visible(True)
            self.layer_group.set_active_name("normal")
            self.layer_group.connect("notify::active-name", self._on_layer_changed)
        else:
            self.layer_box.set_visible(False)

        self.btn_reset_buttons.connect("clicked", self._on_reset_clicked)

    def _create_button_widget(
        self, ratbagd_button: RatbagdButton, svg_button_index: int, *, visible: bool
    ) -> OptionButton:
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
        self._mousemap.add(button, f"#button{svg_button_index}")
        self._sizegroup.add_widget(button)
        button.set_visible(visible)
        self._option_buttons[ratbagd_button.index] = button
        return button

    def _on_layer_changed(self, *_args) -> None:
        gshift = self.layer_group.get_active_name() == "gshift"
        for widget in self._normal_widgets:
            widget.set_visible(not gshift)
        for widget in self._gshift_widgets:
            widget.set_visible(gshift)
        self._mousemap.queue_resize()

    def _on_lock_toggled(self, button: Gtk.ToggleButton, section: str) -> None:
        if self._sw_profile_name:
            ap.set_profile_lock(
                self._sw_profile_name, section, button.get_active()
            )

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
            macro = ratbagd_button.macro
            action_name = game_catalog.action_name_for_mapping(
                self._game_action_groups, action_type, macro
            )
            label = _(action_name) if action_name else humanize_macro(macro)
        elif action_type == RatbagdButton.ActionType.KEY:
            key = ratbagd_button.key
            action_name = game_catalog.action_name_for_mapping(
                self._game_action_groups, action_type, key
            )
            label = _(action_name) if action_name else friendly_key(key)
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
            game_action_groups=self._game_action_groups,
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
                        other = next(
                            (b for b in profile.buttons if b.index == index), None
                        )
                        if other is not None:
                            other.special = dialog.mapping
        dialog.close()

    def _find_button_type(self, button_type: int) -> Optional[RatbagdButton]:
        for button in self._profile.buttons:
            if button.index == button_type:
                return button
        return None
