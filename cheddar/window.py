# SPDX-License-Identifier: GPL-2.0-or-later

from gettext import gettext as _
from typing import Callable, List, Optional

from . import appearance
from . import autopilot_config as autopilot_cfg
from .errorperspective import ErrorPerspective
from .mouseperspective import MousePerspective
from .welcomeperspective import WelcomePerspective
from .ratbagd import (
    Ratbagd,
    RatbagdDevice,
    RatbagdIncompatibleError,
    RatbagdUnavailableError,
)

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import GLib, Gtk, Gio, Adw  # noqa


@Gtk.Template(resource_path="/io/github/rilorca/Cheddar/ui/Window.ui")
class Window(Adw.ApplicationWindow):
    """Main Libadwaita application window with a single header bar that
    updates according to the active perspective (error, mouse, welcome)."""

    __gtype_name__ = "Window"

    stack_perspectives: Gtk.Stack = Gtk.Template.Child()  # type: ignore
    back_button: Gtk.Button = Gtk.Template.Child()  # type: ignore
    button_profile: Gtk.MenuButton = Gtk.Template.Child()  # type: ignore
    button_commit: Gtk.Button = Gtk.Template.Child()  # type: ignore
    label_profile: Gtk.Label = Gtk.Template.Child()  # type: ignore
    window_title: Adw.WindowTitle = Gtk.Template.Child()  # type: ignore
    stack_switcher: Adw.ViewSwitcher = Gtk.Template.Child()  # type: ignore
    title_stack: Gtk.Stack = Gtk.Template.Child()  # type: ignore

    def __init__(self, init_ratbagd_cb: Callable[[], Ratbagd], *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._init_ratbagd_cb = init_ratbagd_cb
        self._reconnect_timer_id: int = 0
        self._ratbag: Optional[Ratbagd] = None
        self._ratbag_handlers: List[int] = []
        self._force_close: bool = False
        self._cleanup_done: bool = False

        config = autopilot_cfg.load()
        appearance.apply_window_glass(
            self,
            bool(config.get("glass_effect", False)),
            config.get("glass_transparency", appearance.DEFAULT_TRANSPARENCY),
            config.get("glass_blur", appearance.DEFAULT_BLUR),
        )
        self._add_perspective(ErrorPerspective(), None)
        self.back_button.connect("clicked", self._on_back_clicked)
        self.connect("close-request", self._on_close_request)

        try:
            ratbag = self._init_ratbagd_cb()
        except RatbagdUnavailableError:
            self._present_error_perspective(
                _("Cannot connect to ratbagd"),
                _(
                    "Please make sure ratbagd is running and your user is in the required group"
                ),
            )
            self._start_reconnect_timer()
            return
        except RatbagdIncompatibleError as e:
            self._present_error_perspective(
                _(
                    f"Incompatible ratbagd API version (required: {e.required_version}, provided: {e.ratbagd_version})"
                ),
                _("Please update both cheddar and libratbag to the latest versions"),
            )
            return

        self._setup_ratbag(ratbag)

    def _setup_ratbag(self, ratbag: Ratbagd) -> None:
        self._ratbag = ratbag
        self._ratbag_handlers = [
            ratbag.connect("device-added", self._on_device_added),
            ratbag.connect("device-removed", self._on_device_removed),
            ratbag.connect("daemon-disappeared", self._on_daemon_disappeared),
        ]

        if self.stack_perspectives.get_child_by_name("mouse_perspective") is None:
            mouse_persp = MousePerspective()
            welcome_persp = WelcomePerspective()
            for perspective in (mouse_persp, welcome_persp):
                self._add_perspective(perspective, ratbag)
            welcome_persp.connect("device-selected", self._on_device_selected)
            try:
                mouse_persp.setup_header(self)
            except AttributeError:
                pass

        if len(ratbag.devices) == 0:
            self._present_error_perspective(
                _("Cannot find any devices"),
                _("Please make sure your device is supported and plugged in"),
            )
        elif len(ratbag.devices) == 1:
            self._present_mouse_perspective(ratbag.devices[0])
        else:
            self._present_welcome_perspective(ratbag.devices)

    def _on_back_clicked(self, _button: Gtk.Button) -> None:
        if self._ratbag is not None and len(self._ratbag.devices) > 1:
            self._present_welcome_perspective(self._ratbag.devices)

    def _on_close_request(self, _window: Gtk.Window) -> bool:
        if self._force_close:
            self._do_cleanup()
            return False

        dirty = False
        for perspective in list(self._iter_stack()):
            if hasattr(perspective, "can_shutdown") and not perspective.can_shutdown:
                dirty = True
                break

        if dirty:
            dlg = Adw.AlertDialog.new(
                _("Unapplied changes"),
                _("There are unapplied changes. Are you sure you want to close the window?"),
            )
            dlg.add_response("cancel", _("Cancel"))
            dlg.add_response("close", _("Close anyway"))
            dlg.set_response_appearance("close", Adw.ResponseAppearance.DESTRUCTIVE)
            dlg.set_default_response("cancel")
            dlg.set_close_response("cancel")

            def _resp(_d, response):
                if response == "close":
                    self._force_close = True
                    GLib.idle_add(self.close)

            dlg.connect("response", _resp)
            dlg.present(self)
            return True

        self._do_cleanup()
        return False

    def _iter_stack(self):
        child = self.stack_perspectives.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            yield child
            child = nxt

    def _do_cleanup(self) -> None:
        if self._cleanup_done:
            return
        self._cleanup_done = True
        if self._reconnect_timer_id:
            GLib.source_remove(self._reconnect_timer_id)
            self._reconnect_timer_id = 0

        self._disconnect_ratbag()

        if self.props.application is not None and hasattr(self.props.application, "_window"):
            if self.props.application._window is self:
                self.props.application._window = None
        for perspective in list(self._iter_stack()):
            shutdown = getattr(perspective, "shutdown", None)
            if shutdown is not None:
                try:
                    shutdown()
                except Exception:
                    pass

    def _disconnect_ratbag(self) -> None:
        if hasattr(self, "_ratbag") and self._ratbag is not None:
            for handler_id in getattr(self, "_ratbag_handlers", []):
                try:
                    self._ratbag.disconnect(handler_id)
                except Exception:
                    pass
            self._ratbag_handlers = []
            self._ratbag = None

    def _start_reconnect_timer(self) -> None:
        if self._reconnect_timer_id == 0:
            self._reconnect_timer_id = GLib.timeout_add_seconds(2, self._try_reconnect)

    def _try_reconnect(self) -> bool:
        try:
            ratbag = self._init_ratbagd_cb()
            self._reconnect_timer_id = 0
            self._setup_ratbag(ratbag)
            return GLib.SOURCE_REMOVE
        except (RatbagdUnavailableError, Exception):
            return GLib.SOURCE_CONTINUE

    def _on_daemon_disappeared(self, ratbag: Ratbagd) -> None:
        self._disconnect_ratbag()
        try:
            self._present_error_perspective(
                _("ratbagd has gone idle or disconnected"),
                _("Attempting to reconnect automatically..."),
            )
        except Exception:
            pass
        self._start_reconnect_timer()

    def _on_device_added(self, ratbag: Ratbagd, device: RatbagdDevice) -> None:
        welcome_perspective = self.stack_perspectives.get_child_by_name(
            "welcome_perspective"
        )
        visible = self.stack_perspectives.get_visible_child_name()

        if visible == "welcome_perspective" and welcome_perspective is not None:
            welcome_perspective.add_device(device)
            return

        if len(ratbag.devices) == 1:
            self._present_mouse_perspective(ratbag.devices[0])
        elif len(ratbag.devices) > 1:
            if visible == "mouse_perspective":
                # More than one device connected: allow going back to the picker.
                self.back_button.set_visible(True)
            else:
                self._present_welcome_perspective(ratbag.devices)

    def _on_device_removed(self, ratbag: Ratbagd, device: RatbagdDevice) -> None:
        welcome_perspective = self.stack_perspectives.get_child_by_name(
            "welcome_perspective"
        )
        if welcome_perspective is not None:
            welcome_perspective.remove_device(device)

        mouse_perspective = self.stack_perspectives.get_child_by_name(
            "mouse_perspective"
        )
        current_device = (
            getattr(mouse_perspective, "_device", None)
            if mouse_perspective is not None
            else None
        )
        remaining = list(ratbag.devices)

        if device is current_device:
            if remaining:
                self._present_welcome_perspective(remaining)
            else:
                self._present_error_perspective(
                    _("Your device disconnected!"),
                    _("Please make sure your device is plugged in"),
                )
            return

        if self.stack_perspectives.get_visible_child_name() == "welcome_perspective":
            if not remaining:
                self._present_error_perspective(
                    _("Cannot find any devices"),
                    _("Please make sure your device is supported and plugged in"),
                )
            return

        if self._ratbag is not None:
            self.back_button.set_visible(len(remaining) > 1)

    def _add_perspective(self, perspective, ratbag: Optional[Ratbagd]) -> None:
        self.stack_perspectives.add_named(perspective, perspective.name)
        if perspective.can_go_back and ratbag is None:
            raise ValueError("`ratbag` must be provided if the perspective can go back")

    def _present_welcome_perspective(self, devices: List[RatbagdDevice]) -> None:
        welcome_perspective: WelcomePerspective = self._get_child("welcome_perspective")  # type: ignore
        welcome_perspective.set_devices(devices)

        self.stack_perspectives.set_visible_child_name(welcome_perspective.name)
        self.title_stack.set_visible_child(self.window_title)
        self.window_title.set_title("Cheddar")
        self.button_profile.set_visible(False)
        self.button_commit.set_visible(False)
        self.back_button.set_visible(False)

    def _present_mouse_perspective(self, device: RatbagdDevice) -> None:
        try:
            mouse_perspective: MousePerspective = self._get_child("mouse_perspective")  # type: ignore
            mouse_perspective.set_device(device)

            self.stack_perspectives.set_visible_child_name(mouse_perspective.name)
            self.title_stack.set_visible_child(self.stack_switcher)
            self.button_profile.set_visible(True)
            has_back = self._ratbag is not None and len(self._ratbag.devices) > 1
            self.back_button.set_visible(has_back)
            mouse_perspective._update_header_controls_visibility()
        except ValueError as e:
            self._present_error_perspective(_("Cannot display device SVG"), str(e))
        except GLib.Error as e:
            if e.code == Gio.DBusError.UNKNOWN_METHOD:
                self._present_error_perspective(
                    _("Newer version of ratbagd required"),
                    _("Please update to the latest available version"),
                )
            else:
                self._present_error_perspective(
                    _("Unknown exception occurred"), e.message
                )

    def _present_error_perspective(self, message: str, detail: str) -> None:
        error_perspective: ErrorPerspective = self._get_child("error_perspective")  # type: ignore
        error_perspective.set_message(message)
        error_perspective.set_detail(detail)

        self.stack_perspectives.set_visible_child_name(error_perspective.name)
        self.title_stack.set_visible_child(self.window_title)
        self.window_title.set_title("Cheddar")
        self.button_profile.set_visible(False)
        self.button_commit.set_visible(False)
        self.back_button.set_visible(False)

    def _on_device_selected(self, perspective, device: RatbagdDevice) -> None:
        self._present_mouse_perspective(device)

    def _get_child(self, name: str) -> Gtk.Widget:
        child = self.stack_perspectives.get_child_by_name(name)
        if child is None:
            raise ValueError(f"Child `{name}` was not found")
        return child
