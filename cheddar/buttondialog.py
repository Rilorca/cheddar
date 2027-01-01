# SPDX-License-Identifier: GPL-2.0-or-later

import sys

from gettext import gettext as _
from typing import List, Optional, Tuple, Union

from . import game_catalog
from .ratbagd import (
    MODIFIER_KEYCODES,
    RatbagdButton,
    RatbagdMacro,
    RatbagDeviceType,
    normalize_modifier_macro_keys,
)

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gdk, GLib, GObject, Gtk, Adw  # noqa


@Gtk.Template(resource_path="/io/github/rilorca/Cheddar/ui/ButtonRow.ui")
class ButtonRow(Gtk.ListBoxRow):
    """A Gtk.ListBoxRow subclass to implement the rows in ButtonDialog."""

    __gtype_name__ = "ButtonRow"

    description_label: Gtk.Label = Gtk.Template.Child()  # type: ignore
    detail_label: Gtk.Label = Gtk.Template.Child()  # type: ignore
    chevron_icon: Gtk.Image = Gtk.Template.Child()  # type: ignore
    check_icon: Gtk.Image = Gtk.Template.Child()  # type: ignore

    def __init__(
        self,
        description: str,
        section: str,
        action_type: RatbagdButton.ActionType,
        value: Union[int, RatbagdButton.ActionSpecial, None],
        *args,
        game_action=None,
        detail: str = "",
        chevron_icon_name: str = "",
        **kwargs,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._section = section
        self._action_type = action_type
        self._value = value
        self._game_action = game_action

        self.description_label.set_text(description)
        self.detail_label.set_text(detail)
        self.detail_label.set_visible(bool(detail))
        if chevron_icon_name:
            self.chevron_icon.set_from_icon_name(chevron_icon_name)
            self.chevron_icon.set_visible(True)
        self.check_icon.set_visible(False)

    def set_chevron_icon_name(self, name: str) -> None:
        self.chevron_icon.set_from_icon_name(name)
        self.chevron_icon.set_visible(True)

    @GObject.Property
    def description(self) -> str:
        return self.description_label.get_text()

    @GObject.Property
    def detail(self) -> str:
        return self.detail_label.get_text()


@Gtk.Template(resource_path="/io/github/rilorca/Cheddar/ui/ButtonDialog.ui")
class ButtonDialog(Adw.Dialog):
    """Dialog to configure mouse button mappings."""

    __gtype_name__ = "ButtonDialog"

    __gsignals__ = {
        "response": (GObject.SignalFlags.RUN_FIRST, None, (int,)),
    }

    LEFT_HANDED_MODE = -1000
    RIGHT_HANDED_MODE = -1001

    # Gdk keycodes in GTK4 on Linux are XKB keycodes (evdev + 8).
    _XORG_KEYCODE_OFFSET = 8

    empty_search_placeholder: Adw.StatusPage = Gtk.Template.Child()  # type: ignore
    label_keystroke: Gtk.Label = Gtk.Template.Child()  # type: ignore
    label_preview: Gtk.Label = Gtk.Template.Child()  # type: ignore
    listbox: Gtk.ListBox = Gtk.Template.Child()  # type: ignore
    radio_left_handed: Gtk.ToggleButton = Gtk.Template.Child()  # type: ignore
    radio_right_handed: Gtk.ToggleButton = Gtk.Template.Child()  # type: ignore
    row_keystroke: Gtk.Button = Gtk.Template.Child()  # type: ignore
    row_keystroke_label: Gtk.Label = Gtk.Template.Child()  # type: ignore
    keystroke_check: Gtk.Image = Gtk.Template.Child()  # type: ignore
    search_bar: Gtk.SearchBar = Gtk.Template.Child()  # type: ignore
    search_entry: Gtk.SearchEntry = Gtk.Template.Child()  # type: ignore
    stack: Adw.ViewStack = Gtk.Template.Child()  # type: ignore
    cancel: Gtk.Button = Gtk.Template.Child()  # type: ignore
    apply: Gtk.Button = Gtk.Template.Child()  # type: ignore
    dialog_title: Adw.WindowTitle = Gtk.Template.Child()  # type: ignore

    def __init__(
        self,
        ratbagd_button: RatbagdButton,
        buttons: List[RatbagdButton],
        device_type: RatbagDeviceType,
        *args,
        **kwargs,
    ) -> None:
        kwargs.pop("use_header_bar", None)
        self._parent_win = kwargs.pop("transient_for", None)
        title = kwargs.pop("title", None)
        self._game_action_groups = kwargs.pop("game_action_groups", None) or []
        super().__init__()
        if title is not None:
            self.dialog_title.set_title(title)
            self.set_title(title)

        self._current_macro: Optional[RatbagdMacro] = None
        self._game_group_row: Optional[ButtonRow] = None
        self._game_action_rows: List[ButtonRow] = []
        self._game_actions_collapsed = False
        self._button = ratbagd_button
        self._device_type = device_type
        self._action_type = self._button.action_type

        if self.action_type == RatbagdButton.ActionType.NONE:
            self._mapping = None
        elif self._action_type == RatbagdButton.ActionType.BUTTON:
            self._mapping = self._button.mapping
        elif self._action_type == RatbagdButton.ActionType.MACRO:
            self._mapping = self._button.macro
        elif self._action_type == RatbagdButton.ActionType.KEY:
            self._mapping = self._button.key
        elif self._action_type == RatbagdButton.ActionType.SPECIAL:
            self._mapping = self._button.special
        else:
            self._mapping = -1

        self.cancel.connect("clicked", lambda *_: self.response(Gtk.ResponseType.CANCEL))
        self.apply.connect("clicked", self._on_apply_clicked)
        self.listbox.connect("row-activated", self._on_row_activated)
        self.row_keystroke.connect("clicked", self._on_custom_keystroke_clicked)
        self.radio_left_handed.connect("toggled", self._on_primary_mode_toggled)
        self.radio_right_handed.connect("toggled", self._on_primary_mode_toggled)
        self.search_entry.connect("notify::text", self._on_search_changed)

        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        key_ctrl.connect("key-pressed", self._on_key_pressed)
        key_ctrl.connect("key-released", self._on_key_released)
        self.add_controller(key_ctrl)

        self._init_ui(buttons)

    def _init_ui(self, buttons: List[RatbagdButton]) -> None:
        if self._device_type is RatbagDeviceType.MOUSE and self._button.index in [0, 1]:
            self._init_primary_buttons_ui()
        else:
            self._init_other_buttons_ui(buttons)

    def _init_primary_buttons_ui(self) -> None:
        self.stack.set_visible_child_name("handedness")
        if (
            self._button.index == 0
            and self._mapping == 2
            or self._button.index == 1
            and self._mapping == 1
        ):
            self.radio_left_handed.set_active(True)
        else:
            self.radio_right_handed.set_active(True)

    def _init_other_buttons_ui(self, buttons: List[RatbagdButton]) -> None:
        self.listbox.set_header_func(self._listbox_header_func)
        self.listbox.set_filter_func(self._listbox_filter_func)
        self.listbox.set_placeholder(self.empty_search_placeholder)

        i = 0
        action_types = set(self._button.action_types)
        button_supported = RatbagdButton.ActionType.BUTTON in action_types
        special_supported = RatbagdButton.ActionType.SPECIAL in action_types
        keystroke_supported = any(
            action in action_types
            for action in (RatbagdButton.ActionType.MACRO, RatbagdButton.ActionType.KEY)
        )
        game_groups = [
            (game_name, list(actions))
            for game_name, actions in self._game_action_groups
            if actions
        ]
        if game_groups:
            game_names = []
            for game_name, _actions in game_groups:
                if game_name and game_name not in game_names:
                    game_names.append(game_name)
            group_title = _("Game actions")
            if game_names:
                group_title = f"{group_title} · {', '.join(game_names)}"
            group_row = ButtonRow(
                group_title,
                "",
                RatbagdButton.ActionType.NONE,
                None,
                chevron_icon_name="pan-down-symbolic",
            )
            group_row._game_group_toggle = True
            group_row.description_label.add_css_class("heading")
            group_row.set_tooltip_text(_("Show or hide game actions"))
            self._game_group_row = group_row
            self.listbox.insert(group_row, i)
            i += 1
            single_game = len(game_names) <= 1
            for game_name, actions in game_groups:
                for action in actions:
                    if action.category:
                        section = (
                            _(action.category)
                            if single_game
                            else f"{game_name} · {_(action.category)}"
                        )
                    else:
                        section = "" if single_game else game_name
                    row = ButtonRow(
                        _(action.name),
                        section,
                        RatbagdButton.ActionType.MACRO,
                        None,
                        game_action=action,
                        detail=game_catalog.describe_keystrokes(action.keystrokes),
                    )
                    row.set_tooltip_text(
                        game_catalog.format_keystrokes(action.keystrokes)
                    )
                    plain_key = len(action.macro_keys) == 2
                    row.set_sensitive(
                        RatbagdButton.ActionType.MACRO in action_types
                        or (
                            RatbagdButton.ActionType.KEY in action_types
                            and plain_key
                        )
                    )
                    self._game_action_rows.append(row)
                    self.listbox.insert(row, i)
                    i += 1
        for button in buttons:
            key, name = self._get_button_name_and_description(button)
            row = ButtonRow(
                name,
                _("Button mapping"),
                RatbagdButton.ActionType.BUTTON,
                button.index + 1,
            )
            row.set_sensitive(button_supported)
            self.listbox.insert(row, i)
            i += 1
        for key, name in RatbagdButton.SPECIAL_DESCRIPTION.items():
            if name in ["Unknown", "Invalid"]:
                continue
            row = ButtonRow(
                _(name), _("Special mapping"), RatbagdButton.ActionType.SPECIAL, key
            )
            row.set_sensitive(special_supported)
            self.listbox.insert(row, i)
            i += 1

        row = ButtonRow(_("Disable"), _("Other"), RatbagdButton.ActionType.NONE, None)
        row.set_sensitive(RatbagdButton.ActionType.NONE in action_types)
        self.listbox.insert(row, i)
        i += 1
        self.row_keystroke.set_sensitive(keystroke_supported)

        if self._action_type == RatbagdButton.ActionType.MACRO:
            self._create_current_macro(macro=self._mapping)
        elif self._action_type == RatbagdButton.ActionType.KEY:
            macro = RatbagdMacro()
            macro.append(RatbagdButton.Macro.KEY_PRESS, self._mapping)
            macro.append(RatbagdButton.Macro.KEY_RELEASE, self._mapping)
            self._create_current_macro(macro=macro)
        else:
            self._create_current_macro()
        self._update_selection_checks()

    def _update_selection_checks(self) -> None:
        current_keys = game_catalog.mapping_keys(self._action_type, self._mapping)
        row = self.listbox.get_first_child()
        while row is not None:
            nxt = row.get_next_sibling()
            if isinstance(row, ButtonRow):
                if getattr(row, "_game_group_toggle", False):
                    row.check_icon.set_visible(False)
                else:
                    if row._game_action is not None:
                        current = (
                            current_keys is not None
                            and current_keys == row._game_action.macro_keys
                        )
                    else:
                        current = (
                            row._action_type == self._action_type
                            and row._value == self._mapping
                        )
                    row.check_icon.set_visible(current)
            row = nxt
        if self.keystroke_check is not None:
            is_key = self._action_type in (RatbagdButton.ActionType.MACRO, RatbagdButton.ActionType.KEY)
            self.keystroke_check.set_visible(is_key)

    def _create_current_macro(self, macro: Optional[RatbagdMacro] = None) -> None:
        if macro is not None:
            self._current_macro = macro
            self._on_macro_updated(macro, None)
        else:
            self._current_macro = RatbagdMacro()
        self._current_macro.connect("macro-set", self._on_macro_set)
        self._current_macro.connect("notify::keys", self._on_macro_updated)

    def _previous_visible_row(self, row: Gtk.Widget) -> Optional[Gtk.Widget]:
        is_searching = bool(self.search_entry.get_text().strip())
        prev = row.get_prev_sibling()
        while prev is not None:
            if prev.get_visible() and not (
                getattr(prev, "_game_action", None) is not None
                and self._game_actions_collapsed
                and not is_searching
            ):
                return prev
            prev = prev.get_prev_sibling()
        return None

    def _listbox_header_func(self, row: ButtonRow, _before=None) -> None:
        if getattr(row, "_game_group_toggle", False):
            row.set_header(None)
            return
        if (
            getattr(row, "_game_action", None) is not None
            and self._game_actions_collapsed
            and not self.search_entry.get_text().strip()
        ):
            row.set_header(None)
            return
        prev = self._previous_visible_row(row)
        add_header = True if prev is None else row._section != getattr(prev, "_section", None)
        if not row._section or not add_header:
            row.set_header(None)
            return

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_margin_top(18 if prev is not None else 6)

        label = Gtk.Label(label=row._section, xalign=0.0, margin_start=12)
        label.add_css_class("heading")
        box.append(label)
        row.set_header(box)

    def _on_search_changed(self, *_args) -> None:
        searching = bool(self.search_entry.get_text().strip())
        for row in self._game_action_rows:
            row.set_visible(searching or not self._game_actions_collapsed)
        if self._game_group_row is not None:
            self._game_group_row.set_visible(not searching)
        self._update_game_group_chevron()
        self.listbox.invalidate_filter()
        self.listbox.invalidate_headers()

    def _update_game_group_chevron(self) -> None:
        if self._game_group_row is None:
            return
        self._game_group_row.set_chevron_icon_name(
            "pan-end-symbolic"
            if self._game_actions_collapsed
            else "pan-down-symbolic"
        )

    def _set_game_actions_collapsed(self, collapsed: bool) -> None:
        self._game_actions_collapsed = collapsed
        searching = bool(self.search_entry.get_text().strip())
        for row in self._game_action_rows:
            row.set_visible(searching or not collapsed)
        self._update_game_group_chevron()
        self.listbox.invalidate_headers()
        self.listbox.invalidate_filter()

    def _listbox_filter_func(self, row: Gtk.ListBoxRow) -> bool:
        if not self.search_entry.get_text():
            return True

        if getattr(row, "_game_group_toggle", False):
            return False
        if not hasattr(row, "description"):
            return False
        parts = [row.description]
        if hasattr(row, "detail"):
            parts.append(row.detail)
        description = " ".join(parts).casefold()
        search = self.search_entry.get_text().casefold()

        return all(term in description for term in search.split(" "))

    def _get_button_name_and_description(
        self, button: RatbagdButton
    ) -> Tuple[str, str]:
        name = _("Button {} click").format(button.index)
        if button.index in RatbagdButton.BUTTON_DESCRIPTION:
            description = _(RatbagdButton.BUTTON_DESCRIPTION[button.index])
        else:
            description = name
        return name, description

    def _on_key_pressed(self, _ctrl, keyval, keycode, state) -> bool:
        if self.stack.get_visible_child_name() != "capture":
            return False
        return self._do_key_event(True, keyval, keycode, state)

    def _on_key_released(self, _ctrl, keyval, keycode, state) -> bool:
        if self.stack.get_visible_child_name() != "capture":
            return False
        return self._do_key_event(False, keyval, keycode, state)

    def _do_key_event(self, is_press: bool, keyval, keycode, state) -> bool:
        if keyval == Gdk.KEY_ISO_Left_Tab:
            keyval = Gdk.KEY_Tab

        if keyval == Gdk.KEY_Sys_Req and (state & Gdk.ModifierType.ALT_MASK):
            keyval = Gdk.KEY_Print

        type_ = RatbagdButton.Macro.KEY_PRESS if is_press else RatbagdButton.Macro.KEY_RELEASE
        evdev_keycode = int(keycode) - self._XORG_KEYCODE_OFFSET
        if not self._XORG_KEYCODE_OFFSET <= int(keycode) <= 255:
            print("Keycode is not within the valid range.", file=sys.stderr)
        else:
            assert self._current_macro is not None
            self._current_macro.append(type_, evdev_keycode)
        return True

    def _release_grab(self) -> None:
        # GTK4 modal dialog keeps keyboard events routed via EventControllerKey.
        pass

    def _on_macro_updated(
        self, macro: RatbagdMacro, pspec: Optional[GObject.ParamSpec]
    ) -> None:
        current_macro = str(self._current_macro)
        self.label_keystroke.set_label(current_macro)
        self.label_preview.set_label(current_macro)

    def _on_macro_set(self, macro: RatbagdMacro) -> None:
        self._apply_macro_mapping(macro)
        self.stack.set_visible_child_name("overview")
        self._release_grab()

    def _apply_macro_mapping(self, macro: RatbagdMacro) -> None:
        keys = list(macro.keys)
        is_plain_key_tap = (
            len(keys) == 2
            and int(keys[0][0]) == int(RatbagdButton.Macro.KEY_PRESS)
            and int(keys[1][0]) == int(RatbagdButton.Macro.KEY_RELEASE)
            and keys[0][1] == keys[1][1]
            and int(keys[0][1]) not in MODIFIER_KEYCODES
        )
        if (
            RatbagdButton.ActionType.KEY in self._button.action_types
            and is_plain_key_tap
        ):
            self._action_type = RatbagdButton.ActionType.KEY
            self._mapping = keys[0][1]
        else:
            self._action_type = RatbagdButton.ActionType.MACRO
            norm_keys = normalize_modifier_macro_keys(keys)
            if norm_keys != keys:
                new_macro = RatbagdMacro()
                for ktype, kval in norm_keys:
                    new_macro.append(ktype, kval)
                self._mapping = new_macro
            else:
                self._mapping = macro
        self._update_selection_checks()

    def _on_custom_keystroke_clicked(self, *_args) -> None:
        self._create_current_macro()
        self.stack.set_visible_child_name("capture")
        self.label_preview.set_can_focus(True)
        self.label_preview.grab_focus()

    def _on_row_activated(self, _listbox: Gtk.ListBox, row: ButtonRow) -> None:
        if getattr(row, "_game_group_toggle", False):
            self._set_game_actions_collapsed(not self._game_actions_collapsed)
            return
        if row._game_action is not None:
            macro = RatbagdMacro()
            for ktype, kval in row._game_action.macro_keys:
                macro.append(ktype, kval)
            self._apply_macro_mapping(macro)
        else:
            self._action_type = row._action_type
            self._mapping = row._value
            self._update_selection_checks()

    def _on_apply_clicked(self, _button: Gtk.Button) -> None:
        if self.stack.get_visible_child_name() == "capture":
            assert self._current_macro is not None
            self._current_macro.accept()
        self.response(Gtk.ResponseType.APPLY)

    def present(self, parent=None) -> None:
        super().present(parent or self._parent_win)
        GLib.idle_add(self._focus_initial)

    def _focus_initial(self) -> bool:
        if self.stack.get_visible_child_name() == "overview":
            self.search_entry.grab_focus()
        elif self.stack.get_visible_child_name() == "handedness":
            self.radio_right_handed.grab_focus()
        return False

    def close(self) -> bool:
        if self.get_root() is not None:
            return super().close()
        return True

    def response(self, response_id: int) -> None:
        self.emit("response", int(response_id))

    def _on_primary_mode_toggled(self, toggle: Gtk.ToggleButton) -> None:
        if not toggle.get_active():
            return
        self._action_type = RatbagdButton.ActionType.BUTTON
        if toggle is self.radio_left_handed:
            self._mapping = ButtonDialog.LEFT_HANDED_MODE
        elif toggle is self.radio_right_handed:
            self._mapping = ButtonDialog.RIGHT_HANDED_MODE

    @GObject.Property
    def action_type(self) -> RatbagdButton.ActionType:
        return self._action_type

    @GObject.Property
    def mapping(self) -> Union[RatbagdMacro, int]:
        return self._mapping
