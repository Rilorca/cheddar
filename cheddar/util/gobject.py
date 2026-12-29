from typing import Callable, Iterator, Union

from gi.repository import GObject, Gtk


def connect_signal_with_weak_ref(
    ref_obj: Union[GObject.Object, GObject.GObject],
    obj: Union[GObject.Object, GObject.GObject],
    signal: str,
    func: Callable,
    *args,
) -> int:
    """
    Connect handler to an object `obj` tied to the life time of `ref_obj`.

    Use this to work around https://gitlab.gnome.org/GNOME/pygobject/-/issues/557.
    """

    handler = obj.connect(signal, func, *args)
    ref_obj.weak_ref(lambda: obj.disconnect(handler))
    return handler


def iter_children(widget: Gtk.Widget) -> Iterator[Gtk.Widget]:
    """Yield direct child widgets in GTK4 (replacement for GTK3 get_children())."""
    child = widget.get_first_child()
    while child is not None:
        nxt = child.get_next_sibling()
        yield child
        child = nxt


def clear_listbox(listbox: Gtk.ListBox) -> None:
    for child in list(iter_children(listbox)):
        listbox.remove(child)
