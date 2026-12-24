"""Left panel section «Сеть»: mounted shares and GVfs-discovered servers.

A renderer for :func:`volna.network.read_network`: the window hands it a
:class:`NetworkView` and receives a click as the :class:`NetworkPlace`, which
it either opens (already mounted) or mounts with a credential dialog. The
panel owns the row markup and the empty/loading states, not the discovery or
the mount policy.
"""

from __future__ import annotations

from collections.abc import Callable
from xml.sax.saxutils import escape

import gi

from ..i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk, Pango  # noqa: E402

from ..glyph import icon  # noqa: E402
from ..size import px  # noqa: E402
from .model import NetworkPlace, NetworkView  # noqa: E402


class NetworkPanel:
    """Rows of network locations with a loading and an empty state.

    ``on_select`` gets the row's place; the window decides whether that means
    «navigate» (``place.path`` is set) or «mount, then navigate».
    """

    def __init__(self, on_select: Callable[[NetworkPlace], None]) -> None:
        self._on_select = on_select
        self._rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._rows.add_css_class("volna-network-rows")

        self.widget = Gtk.ScrolledWindow()
        self.widget.add_css_class("volna-network")
        self.widget.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.widget.set_vexpand(True)
        self.widget.set_child(self._rows)

    def show_loading(self) -> None:
        """Say that discovery is in flight; the window replaces it when done."""
        self.show_message(
            _("Поиск в сети…"),
            _("GVfs опрашивает DNS-SD (Avahi) и WS-Discovery."),
        )

    def show_message(self, title: str, hint: str = "") -> None:
        """An empty panel with a reason: loading, timeout or no results."""
        self._clear()
        self._rows.append(self._message(title, hint))

    def show(self, view: NetworkView) -> None:
        """Render the places, or explain why there are none."""
        self._clear()
        if not view.places:
            self.show_message(*_empty_state(view))
            return

        for place in view.places:
            self._rows.append(self._row(place))

    def _clear(self) -> None:
        child = self._rows.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self._rows.remove(child)
            child = following

    def _row(self, place: NetworkPlace) -> Gtk.Button:
        row = Gtk.Button()
        row.add_css_class("volna-network-row")
        row.set_halign(Gtk.Align.FILL)
        row.set_tooltip_markup(_tooltip(place))

        action = _("Открыть") if place.mounted else _("Подключить")
        row.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [f"{action} «{place.label}»"],
        )

        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(6))
        content.set_hexpand(True)
        content.append(icon("network", px(16)))

        name = Gtk.Label(label=place.label, xalign=0.0)
        name.add_css_class("volna-network-name")
        name.set_ellipsize(Pango.EllipsizeMode.END)
        name.set_hexpand(True)
        content.append(name)

        if place.detail:
            detail = Gtk.Label(label=place.detail, xalign=1.0)
            detail.add_css_class("volna-network-detail")
            detail.set_ellipsize(Pango.EllipsizeMode.END)
            content.append(detail)

        row.set_child(content)
        row.connect("clicked", self._on_row_clicked, place)

        return row

    def _message(self, title: str, hint: str) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(4))
        box.add_css_class("volna-network-empty")
        box.set_valign(Gtk.Align.CENTER)
        box.set_vexpand(True)

        heading = Gtk.Label(label=title, xalign=0.5)
        heading.add_css_class("volna-network-empty-title")
        heading.set_halign(Gtk.Align.CENTER)
        box.append(heading)

        if hint:
            text = Gtk.Label(label=hint, xalign=0.5)
            text.add_css_class("volna-network-empty-hint")
            text.set_halign(Gtk.Align.CENTER)
            text.set_wrap(True)
            text.set_justify(Gtk.Justification.CENTER)
            text.set_max_width_chars(28)
            box.append(text)

        return box

    def _on_row_clicked(self, _row: Gtk.Button, place: NetworkPlace) -> None:
        self._on_select(place)


def _empty_state(view: NetworkView) -> tuple[str, str]:
    """Title and hint for an empty view: a failure is not an empty network."""
    if view.error:
        return _("Сеть недоступна"), view.error

    return (
        _("Серверы не найдены"),
        _(
            "GVfs не обнаружил серверы в локальной сети. "
            "Ресурсы, смонтированные системой или другими приложениями, "
            "появятся здесь."
        ),
    )


def _tooltip(place: NetworkPlace) -> str:
    """Rows are compact: the URI, the mount point and the action go here."""
    lines = [f"<b>{escape(place.label)}</b>", escape(place.source or place.uri)]
    if place.path is not None:
        lines.append(
            _("Точка подключения: %(path)s") % {"path": escape(str(place.path))}
        )
        lines.append(_("Нажмите, чтобы открыть"))
    else:
        lines.append(_("Нажмите, чтобы подключить"))

    return "\n".join(lines)
