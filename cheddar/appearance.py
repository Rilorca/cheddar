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
DEFAULT_TRANSPARENCY = 65
MAX_TRANSPARENCY = 85
DEFAULT_BLUR = 24
MAX_BLUR = 64

_GLASS_PROVIDERS = {}
_GLASS_CSS = {}


def supports_backdrop_blur() -> bool:
    return (Gtk.get_major_version(), Gtk.get_minor_version()) >= (4, 24)


def normalize_transparency(value) -> int:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = DEFAULT_TRANSPARENCY
    return int(round(max(0.0, min(float(MAX_TRANSPARENCY), number))))


def normalize_blur(value) -> int:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = DEFAULT_BLUR
    return int(round(max(0.0, min(float(MAX_BLUR), number))))


def _css_text(
    transparency=DEFAULT_TRANSPARENCY,
    blur=DEFAULT_BLUR,
) -> str:
    opacity = 1.0 - normalize_transparency(transparency) / 100.0
    header_opacity = min(1.0, opacity + 0.07)
    css = f"""
window.cheddar-glass {{
  background-color: alpha(@window_bg_color, {opacity:.2f});
}}
window.cheddar-glass .toolbar-view,
window.cheddar-glass headerbar {{
  background-color: alpha(@window_bg_color, {header_opacity:.2f});
}}
"""
    blur_px = normalize_blur(blur)
    if supports_backdrop_blur() and blur_px > 0:
        css += f"""
window.cheddar-glass {{
  backdrop-filter: blur({blur_px}px);
}}
"""
    return css


def _ensure_css(display, transparency, blur) -> None:
    if display is None:
        return
    css = _css_text(transparency, blur)
    provider = _GLASS_PROVIDERS.get(display)
    if provider is None:
        provider = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        _GLASS_PROVIDERS[display] = provider
    if _GLASS_CSS.get(display) == css:
        return
    if hasattr(provider, "load_from_string"):
        provider.load_from_string(css)
    else:  # older GTK 4
        provider.load_from_data(css.encode("utf-8"))
    _GLASS_CSS[display] = css


def apply_window_glass(
    window,
    enabled: bool,
    transparency=DEFAULT_TRANSPARENCY,
    blur=DEFAULT_BLUR,
) -> None:
    if window is None:
        return
    if enabled:
        _ensure_css(window.get_display(), transparency, blur)
        window.add_css_class(GLASS_CLASS)
    else:
        window.remove_css_class(GLASS_CLASS)
