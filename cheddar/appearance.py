# SPDX-License-Identifier: GPL-2.0-or-later
#
# appearance.py — optional translucent "frosted glass" window style.
#
# Transparency is pure GTK CSS. Blurring the desktop behind the window needs
# GTK 4.24+ and a compositor implementing ext-background-effect-v1 (e.g.
# KWin 6.8+); older GTK or compositors simply show a translucent window.

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

GLASS_CLASS = "cheddar-glass"
_GLASS_PROVIDERS = set()

_BASE_CSS = """
window.cheddar-glass {
  background-color: alpha(@window_bg_color, 0.35);
}
window.cheddar-glass .toolbar-view,
window.cheddar-glass headerbar {
  background-color: alpha(@window_bg_color, 0.42);
}
"""

_BLUR_CSS = """
window.cheddar-glass {
  backdrop-filter: blur(24px);
}
"""


def supports_backdrop_blur() -> bool:
    return (Gtk.get_major_version(), Gtk.get_minor_version()) >= (4, 24)


def _css_text() -> str:
    return _BASE_CSS + (_BLUR_CSS if supports_backdrop_blur() else "")


def _ensure_css(display) -> None:
    if display is None or display in _GLASS_PROVIDERS:
        return
    provider = Gtk.CssProvider()
    css = _css_text()
    if hasattr(provider, "load_from_string"):
        provider.load_from_string(css)
    else:  # older GTK 4
        provider.load_from_data(css.encode("utf-8"))
    Gtk.StyleContext.add_provider_for_display(
        display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    _GLASS_PROVIDERS.add(display)


def apply_window_glass(window, enabled: bool) -> None:
    if window is None:
        return
    if enabled:
        _ensure_css(window.get_display())
        window.add_css_class(GLASS_CLASS)
    else:
        window.remove_css_class(GLASS_CLASS)
