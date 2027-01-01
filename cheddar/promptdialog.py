# SPDX-License-Identifier: GPL-2.0-or-later

"""Async Libadwaita dialogs shared by profile and rule management."""

from gettext import gettext as _
from typing import Callable, Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa


@Gtk.Template(resource_path="/io/github/rilorca/Cheddar/ui/PromptDialog.ui")
class PromptDialog(Adw.Dialog):
    __gtype_name__ = "PromptDialog"

    cancel_btn: Gtk.Button = Gtk.Template.Child()  # type: ignore
    ok_btn: Gtk.Button = Gtk.Template.Child()  # type: ignore
    prompt_label: Gtk.Label = Gtk.Template.Child()  # type: ignore
    name_entry: Adw.EntryRow = Gtk.Template.Child()  # type: ignore

    def __init__(self, title: str, prompt: str, initial: str = "") -> None:
        super().__init__()
        self.set_title(title)
        self.prompt_label.set_text(prompt)
        self.name_entry.set_title(title)
        self.name_entry.set_text(initial)
        self.cancel_btn.connect("clicked", lambda *_: self.close())
        self.ok_btn.connect("clicked", self._on_ok)
        self.name_entry.connect("activate", self._on_ok)
        self.name_entry.connect("notify::text", self._on_text_changed)
        self.ok_btn.set_sensitive(bool(initial.strip()))

    def _on_text_changed(self, *_args) -> None:
        self.ok_btn.set_sensitive(bool(self.name_entry.get_text().strip()))

    def present(self, parent=None) -> None:
        super().present(parent)
        GLib.idle_add(self._focus_name)

    def _focus_name(self) -> bool:
        self.name_entry.grab_focus()
        self.name_entry.select_region(0, -1)
        return False

    def _on_ok(self, *_args) -> None:
        text = self.name_entry.get_text().strip()
        if text:
            self._result = text
            self.close()

    @property
    def result_text(self) -> Optional[str]:
        return getattr(self, "_result", None)


def ask_text(
    parent: Optional[Gtk.Widget],
    title: str,
    prompt: str,
    initial: str,
    on_done: Callable[[Optional[str]], None],
) -> None:
    """Open an Adw prompt dialog and call on_done(text or None on cancel)."""
    dlg = PromptDialog(title, prompt, initial)
    dlg._result = None

    def _closed(dialog, *_args):
        on_done(dialog.result_text)

    dlg.connect("closed", _closed)
    dlg.present(parent)


def confirm_destructive(
    parent: Optional[Gtk.Widget],
    heading: str,
    body: str,
    confirm_label: str,
    on_confirm: Callable[[], None],
) -> None:
    dlg = Adw.AlertDialog.new(heading, body)
    dlg.add_response("cancel", _("Cancel"))
    dlg.add_response("confirm", confirm_label)
    dlg.set_response_appearance("confirm", Adw.ResponseAppearance.DESTRUCTIVE)
    dlg.set_default_response("cancel")
    dlg.set_close_response("cancel")

    def _response(_d, response):
        if response == "confirm":
            on_confirm()

    dlg.connect("response", _response)
    dlg.present(parent)
