# SPDX-License-Identifier: GPL-2.0-or-later

from typing import Any, List, Optional, Tuple

import cairo
import gi
import sys
from lxml import etree

from cheddar.svg import get_svg
from .ratbagd import RatbagdDevice

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Rsvg", "2.0")
from gi.repository import Gdk, Gsk, Graphene, Gtk, GLib, GObject, Rsvg  # noqa


class _MouseMapChild:
    def __init__(self, widget: Gtk.Widget, is_left: bool, svg_id: str) -> None:
        self._widget = widget
        self._is_left = is_left
        self._svg_id = svg_id
        self._svg_leader = f"{svg_id}-leader"
        self._svg_path = f"{svg_id}-path"

    @property
    def widget(self) -> Gtk.Widget:
        return self._widget

    @property
    def svg_id(self) -> str:
        return self._svg_id

    @property
    def svg_leader(self) -> str:
        return self._svg_leader

    @property
    def svg_path(self) -> str:
        return self._svg_path

    @property
    def is_left(self) -> bool:
        return self._is_left


class MouseMap(Gtk.Widget):
    """Custom GTK4 widget drawing a device SVG in the center and laying out
    child widgets alongside the SVG's leader elements."""

    __gtype_name__ = "MouseMap"

    __gproperties__ = {
        "spacing": (
            int,
            "spacing",
            "The amount of space between children and the SVG leaders",
            0,
            GLib.MAXINT,
            0,
            GObject.ParamFlags.READABLE,
        ),
    }

    def __init__(
        self,
        layer: str,
        ratbagd_device: RatbagdDevice,
        spacing: int = 10,
        border_width: int = 20,
        *args,
        **kwargs,
    ) -> None:
        if layer is None:
            raise ValueError("Layer cannot be None")
        if ratbagd_device is None:
            raise ValueError("Device cannot be None")
        try:
            svg_bytes = get_svg(ratbagd_device.model)
            assert svg_bytes is not None
            handle = Rsvg.Handle.new_from_data(svg_bytes)
            assert handle is not None
            self._handle: Rsvg.Handle = handle
            self._svg_data = etree.fromstring(svg_bytes)
        except FileNotFoundError as e:
            raise ValueError("Device has no image or its path is invalid") from e

        super().__init__(*args, **kwargs)
        self.set_overflow(Gtk.Overflow.VISIBLE)

        self.spacing = spacing
        self._border_width = border_width
        self._layer = layer
        self._device = ratbagd_device
        self._children: List[_MouseMapChild] = []
        self._highlight_element: Optional[str] = None

        if not (
            self._handle.has_sub("#Device")
            and self._handle.has_sub("#Buttons")
            and self._handle.has_sub("#LEDs")
        ):
            print("Device SVG is incompatible", file=sys.stderr)

    def add(self, widget: Gtk.Widget, svg_id: str) -> bool:
        svg_leader = f"{svg_id}-leader"
        if (
            widget is None
            or svg_id is None
            or not self._handle.has_sub(svg_id)
            or not self._handle.has_sub(svg_leader)
        ):
            return False

        is_left = self._xpath_has_style(svg_leader[1:], "text-align:end")
        child = _MouseMapChild(widget, is_left, svg_id)
        self._children.append(child)

        motion = Gtk.EventControllerMotion()
        motion.connect("enter", self._on_enter, child)
        motion.connect("leave", self._on_leave, child)
        widget.add_controller(motion)
        widget.set_parent(self)
        self.queue_resize()
        return True

    def has_svg_button(self, svg_id: str) -> bool:
        return self._handle.has_sub(svg_id) and self._handle.has_sub(f"{svg_id}-leader")

    def do_remove(self, widget: Gtk.Widget) -> None:
        if widget is not None:
            for child in list(self._children):
                if child.widget == widget:
                    self._children.remove(child)
                    child.widget.unparent()
                    break
        self.queue_resize()

    def do_forall(
        self, include_internals: bool, callback: "Gtk.Callback", *parameters
    ) -> None:
        try:
            if callback is not None:
                for child in list(self._children):
                    callback(child.widget, *parameters)
        except AttributeError:
            pass

    def _measure_natural(self, widget: Gtk.Widget) -> Tuple[int, int]:
        _, nw, _, _ = widget.measure(Gtk.Orientation.HORIZONTAL, -1)
        _, nh, _, _ = widget.measure(Gtk.Orientation.VERTICAL, -1)
        return nw, nh

    def _natural_total_size(self) -> Tuple[int, int]:
        bw = self._border_width
        width = 2 * bw
        width_svg = self._handle.props.width
        height_svg = self._handle.props.height
        visible_children = [c for c in self._children if c.widget.get_visible()]

        left_w = max(
            (
                self._measure_natural(c.widget)[0]
                for c in visible_children
                if c.is_left
            ),
            default=0,
        )
        right_w = max(
            (
                self._measure_natural(c.widget)[0]
                for c in visible_children
                if not c.is_left
            ),
            default=0,
        )

        width += left_w + width_svg + right_w + self.spacing
        if left_w > 0 or right_w > 0:
            width += self.spacing

        height = max(
            height_svg,
            max(
                (self._measure_natural(c.widget)[1] for c in visible_children),
                default=0,
            ),
        ) + 2 * bw
        return int(width), int(height)

    def do_measure(self, orientation, for_size):
        w, h = self._natural_total_size()
        val = w if orientation == Gtk.Orientation.HORIZONTAL else h
        return val, val, -1, -1

    def do_size_allocate(self, width: int, height: int, baseline: int) -> None:
        x, y = self._origin_in(width, height)
        for child in self._children:
            if not child.widget.get_visible():
                continue
            ok, svg_geom = self._get_svg_sub_geometry(child.svg_leader)
            if not ok:
                continue
            cw, ch = self._measure_natural(child.widget)
            if child.is_left:
                cx = x + svg_geom.x - self.spacing - cw
            else:
                cx = x + svg_geom.x + svg_geom.width + self.spacing
            cy = y + svg_geom.y + 0.5 * svg_geom.height - 0.5 * ch
            rect = Gdk.Rectangle()
            rect.x, rect.y = round(cx), round(cy)
            rect.width, rect.height = int(cw), int(ch)
            child.widget.size_allocate(rect, -1)

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        w, h = self.get_width(), self.get_height()
        if w <= 0 or h <= 0:
            w, h = self._natural_total_size()

        rect = Graphene.Rect()
        rect.init(0, 0, float(w), float(h))
        cr = snapshot.append_cairo(rect)
        cr.save()
        x, y = self._origin_in(w, h)
        cr.translate(x, y)
        self._draw_device(cr)
        cr.restore()

        # Draw children on top of the SVG via default snapshot implementation
        Gtk.Widget.do_snapshot(self, snapshot)

    def do_get_property(self, prop: GObject.ParamSpec) -> Any:
        if prop.name == "spacing":
            return self.spacing
        raise AttributeError(f"Unknown property {prop.name}")

    def _on_enter(self, ctrl, _x, _y, child: _MouseMapChild) -> None:
        self._highlight_element = child.svg_id
        self.queue_draw()

    def _on_leave(self, ctrl, child: _MouseMapChild) -> None:
        self._highlight_element = None
        self.queue_draw()

    def _xpath_has_style(self, svg_id: str, style: str) -> bool:
        namespaces = {
            "sodipodi": "http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd",
            "cc": "http://web.resource.org/cc/",
            "svg": "http://www.w3.org/2000/svg",
            "dc": "http://purl.org/dc/elements/1.1/",
            "xlink": "http://www.w3.org/1999/xlink",
            "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
            "inkscape": "http://www.inkscape.org/namespaces/inkscape",
        }
        query = f'//svg:rect[@id="{svg_id}"][contains(@style, "{style}")]'
        element = self._svg_data.xpath(query, namespaces=namespaces)
        return element is not None and len(element) == 1 and element[0] is not None

    def _get_svg_sub_geometry(self, svg_id: str):
        ret = Gdk.Rectangle()
        ok, svg_pos = self._handle.get_position_sub(svg_id)
        if not ok:
            return False, ret
        ret.x = svg_pos.x
        ret.y = svg_pos.y

        ok, svg_dim = self._handle.get_dimensions_sub(svg_id)
        if not ok:
            return False, ret
        ret.width = svg_dim.width
        ret.height = svg_dim.height
        return True, ret

    def _origin_in(self, avail_w: int, avail_h: int) -> Tuple[int, int]:
        bw = self._border_width
        width_svg = self._handle.props.width
        height_svg = self._handle.props.height
        visible_children = [c for c in self._children if c.widget.get_visible()]
        left_w = max(
            (
                self._measure_natural(c.widget)[0]
                for c in visible_children
                if c.is_left
            ),
            default=0,
        )
        right_w = max(
            (
                self._measure_natural(c.widget)[0]
                for c in visible_children
                if not c.is_left
            ),
            default=0,
        )
        total_w = width_svg + (left_w + self.spacing if left_w > 0 else 0) + (right_w + self.spacing if right_w > 0 else 0)

        x = (avail_w - total_w - 2 * bw) / 2 + bw + (left_w + self.spacing if left_w > 0 else 0)
        y = (avail_h - height_svg - 2 * bw) / 2 + bw
        return round(x), round(y)

    def _draw_device(self, cr: cairo.Context) -> None:
        color = self.get_color()
        cr.set_source_rgba(color.red, color.green, color.blue, 0.5)

        self._handle.render_cairo_sub(cr, id="#Device")
        if self._highlight_element is not None:
            svg_surface = cr.get_target()
            highlight_surface = svg_surface.create_similar(
                cairo.CONTENT_COLOR_ALPHA,
                int(self._handle.props.width),
                int(self._handle.props.height),
            )
            highlight_context = cairo.Context(highlight_surface)
            self._handle.render_cairo_sub(highlight_context, self._highlight_element)
            cr.mask_surface(highlight_surface, 0, 0)
        for child in self._children:
            if not child.widget.get_visible():
                continue
            self._handle.render_cairo_sub(cr, id=child.svg_path)
            self._handle.render_cairo_sub(cr, id=child.svg_leader)
