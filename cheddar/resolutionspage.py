# SPDX-License-Identifier: GPL-2.0-or-later

from .ratbagd import RatbagdDevice, RatbagdProfile
from .resolutionrow import ResolutionRow
from .util.gobject import iter_children

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa


@Gtk.Template(resource_path="/io/github/rilorca/Cheddar/ui/ResolutionsPage.ui")
class ResolutionsPage(Gtk.Box):
    """The compact horizontal DPI stage strip embedded in the buttons page."""

    __gtype_name__ = "ResolutionsPage"

    stages_box: Gtk.Box = Gtk.Template.Child()  # type: ignore
    btn_reset_resolutions: Gtk.Button = Gtk.Template.Child()  # type: ignore

    def __init__(
        self, ratbagd_device: RatbagdDevice, profile: RatbagdProfile, *args, **kwargs
    ) -> None:
        super().__init__(*args, **kwargs)

        self._device = ratbagd_device
        self._profile = profile

        self.btn_reset_resolutions.connect("clicked", self._on_reset_clicked)

        self._populate()

    def _populate(self) -> None:
        for child in list(iter_children(self.stages_box)):
            child.unparent()
        for resolution in self._profile.resolutions:
            self.stages_box.append(ResolutionRow(resolution, self))

    def _on_reset_clicked(self, _button: Gtk.Button) -> None:
        resolutions = self._profile.resolutions
        if not resolutions:
            return

        n = len(resolutions)
        if n == 1:
            dpis = [800]
        elif n == 2:
            dpis = [800, 1600]
        elif n == 3:
            dpis = [400, 800, 1600]
        elif n == 4:
            dpis = [400, 800, 1600, 3200]
        else:
            dpis = [400, 800, 1200, 1600, 3200][:n]

        for i, res in enumerate(resolutions):
            target_dpi = dpis[i] if i < len(dpis) else 800
            if res.resolutions and target_dpi not in res.resolutions:
                target_dpi = min(res.resolutions, key=lambda x: abs(x - target_dpi))

            cur = res.resolution
            if len(cur) == 1:
                res.resolution = (target_dpi,)
            else:
                res.resolution = (target_dpi, target_dpi)

        default_idx = 1 if len(resolutions) > 1 else 0
        resolutions[default_idx].set_default()
        resolutions[default_idx].set_active()

        self._populate()
