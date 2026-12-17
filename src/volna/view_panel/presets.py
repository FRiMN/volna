"""«Пресеты» section of the View panel: select field, save button, dropdown list.

The field is a ``Gtk.MenuButton``: the preset list opens as a dropdown menu
under it instead of growing the panel. A menu row keeps the design's anatomy
(check, name, rename/delete for custom presets) and clicking a row's action does
not select the preset — measured: the button consumes the press, the row stays
inactive and the menu stays open.

The section owns only widgets and whether the menu is open. Every rule (names,
overrides, selection, deletion fallback) and every mutation goes through
``PresetHost``, which the window implements (design/spec/04 §2, 05 §18, and
design/view-panel.md §10.1 for the dropdown decision).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk, Pango  # noqa: E402

from ..display.folder_presets import single_line_path  # noqa: E402
from ..display.presets import Preset  # noqa: E402
from ..glyph import icon  # noqa: E402
from ..size import px  # noqa: E402
from .controls import section  # noqa: E402

PRESETS_TITLE = "Пресеты"
UNMANAGED_LABEL = "Настроено вручную"
MANUAL_BIND_HINT = "Нельзя привязать «Настроено вручную»: выберите пресет в списке"

# The menu is a popup surface: GTK positions it near the anchor but does not
# scroll it, so a long list used to run off the screen and the tail was
# unreachable (34 real presets gave an 805 px menu on a 900 px screen). The list
# is capped and scrolls instead; the cap follows the monitor.
_MENU_MAX_ROWS = 14
_MENU_MIN_ROWS = 4
_MENU_ROW_PX = 26  # the row height; the list has no extra spacing
_MENU_CHROME_PX = 220  # panel anchor, margins, popup padding


@dataclass(frozen=True, slots=True)
class BindingView:
    """What the «Пресеты» section shows about the active folder's binding."""

    state: str = "unavailable"  # unavailable | none | own | inherited | broken
    preset_name: str | None = None
    preset_id: str | None = None
    origin: str | None = None
    own: bool = False
    temporary: bool = False
    base_preset_name: str | None = None
    active_preset_name: str | None = None
    active_preset_id: str | None = None
    trash: bool = False


class PresetHost(Protocol):
    """What the section asks of the window; no GTK, no storage here."""

    def visible_presets(self) -> tuple[Preset, ...]: ...

    def active_preset(self) -> Preset | None: ...

    def apply_preset(self, preset_id: str) -> None: ...

    def open_rename_dialog(self, preset_id: str) -> None: ...

    def open_save_dialog(self) -> None: ...

    def open_delete_dialog(self, preset_id: str) -> None: ...

    def close_panel(self) -> None:
        """Dismiss the View panel itself (the preset is chosen, the task is done)."""
        ...

    def binding_view(self) -> BindingView: ...

    def bind_current_preset(self) -> None: ...

    def unbind_current_preset(self) -> None: ...


class PresetsSection:
    """Select field + save button; the preset list is the field's dropdown menu."""

    def __init__(self, actions: PresetHost) -> None:
        self._actions = actions
        self._rows: dict[Gtk.ListBoxRow, str] = {}
        self._container, self._body = section(PRESETS_TITLE)

        self._name = Gtk.Label()
        self._name.add_css_class("volna-preset-name")
        self._name.set_halign(Gtk.Align.START)
        self._name.set_hexpand(True)
        self._name.set_ellipsize(3)  # Pango.EllipsizeMode.END

        self._select = Gtk.MenuButton()
        self._select.add_css_class("volna-preset-select")
        self._select.set_hexpand(True)
        self._select.set_halign(Gtk.Align.FILL)
        self._select.set_valign(Gtk.Align.CENTER)
        self._select.set_child(self._select_child())

        self._popover = Gtk.Popover()
        self._popover.add_css_class("volna-preset-menu-popover")
        self._popover.set_has_arrow(False)
        # Align with the field and leave the same 4 px gap as the «Вид» panel:
        # a menu that overlaps its field reads as a glitch, not a dropdown.
        self._popover.set_halign(Gtk.Align.START)
        self._popover.set_offset(0, px(4))
        self._list = Gtk.ListBox()
        self._list.add_css_class("volna-preset-menu")
        # No selection state: the check mark names the current preset, and a
        # selected row would paint a second, competing highlight over it.
        self._list.set_selection_mode(Gtk.SelectionMode.NONE)
        self._list.connect("row-activated", self._on_row_activated)
        self._scroller = Gtk.ScrolledWindow()
        self._scroller.add_css_class("volna-preset-menu-scroller")
        self._scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._scroller.set_propagate_natural_height(True)
        self._scroller.set_max_content_height(px(_MENU_MAX_ROWS * _MENU_ROW_PX))
        self._scroller.set_child(self._list)
        self._popover.set_child(self._scroller)
        self._select.set_popover(self._popover)

        self._save = Gtk.Button()
        self._save.add_css_class("volna-preset-save")
        self._save.set_tooltip_text("Сохранить пресет")
        self._save.update_property([Gtk.AccessibleProperty.LABEL], ["Сохранить пресет"])
        self._save.set_child(icon("save", px(16)))
        self._save.connect("clicked", lambda _b: self._actions.open_save_dialog())

        self._binding = Gtk.Button()
        self._binding.add_css_class("volna-preset-binding")
        self._binding.add_css_class("volna-preset-binding-toggle")
        self._binding.set_halign(Gtk.Align.FILL)
        self._binding.set_hexpand(True)
        self._binding.connect("clicked", self._on_binding_toggled)
        self._binding_expanded = False

        self._binding_actions = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=px(3),
        )
        self._binding_actions.add_css_class("volna-preset-binding-actions")
        self._binding_actions.set_halign(Gtk.Align.FILL)
        self._binding_actions.set_visible(False)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(4))
        row.add_css_class("volna-preset-row")
        row.append(self._select)
        row.append(self._save)
        self._body.append(row)
        self._body.append(self._binding)
        self._body.append(self._binding_actions)

    # -- public surface ---------------------------------------------------

    def widget(self) -> Gtk.Widget:
        return self._container

    @property
    def popover(self) -> Gtk.Popover:
        return self._popover

    @property
    def menu_open(self) -> bool:
        return self._popover.get_visible()

    def open_menu(self) -> None:
        # Resize before showing: changing the height of an open popup makes GTK
        # re-present it, which reads as a jump.
        self._scroller.set_max_content_height(self._menu_max_height())
        self._select.set_active(True)

    def _menu_max_height(self) -> int:
        """The tallest list that still leaves the anchor and margins on screen."""
        available = px(600)
        display = self._select.get_display()
        if display is not None:
            native = self._select.get_native()
            surface = native.get_surface() if native is not None else None
            monitor = (
                display.get_monitor_at_surface(surface)
                if surface is not None
                else display.get_monitor(0)
            )
            if monitor is not None:
                available = monitor.get_geometry().height

        tallest = px(_MENU_MAX_ROWS * _MENU_ROW_PX)
        shortest = px(_MENU_MIN_ROWS * _MENU_ROW_PX)
        return max(shortest, min(tallest, available - px(_MENU_CHROME_PX)))

    def close_menu(self) -> None:
        self._select.set_active(False)

    def sync(self) -> None:
        """Reflect the current presets, selection and derived label."""
        active = self._actions.active_preset()
        label_text = active.name if active is not None else UNMANAGED_LABEL
        self._name.set_text(label_text)
        self._select.set_tooltip_text(f"Пресет: {label_text}")
        self._select.update_property(
            [Gtk.AccessibleProperty.LABEL], [f"Пресет: {label_text}"]
        )
        self._rebuild_rows(active)
        self._sync_binding(self._actions.binding_view())

    def reset_expanded(self) -> None:
        self._binding_expanded = False

    def _on_binding_toggled(self, _button: Gtk.Button) -> None:
        self._binding_expanded = not self._binding_expanded
        self._sync_binding(self._actions.binding_view())

    def _sync_binding(self, view: BindingView) -> None:
        """Show the folder rule, its state and the explicit actions."""
        hint = self._return_hint(view)
        text = self._binding_text(view)
        interactive = not view.trash and view.state != "unavailable"
        self._binding.set_sensitive(interactive)
        if not interactive:
            self._binding_expanded = False
        self._binding.set_child(self._binding_content(text, interactive))
        self._binding.set_visible(True)
        self._binding.remove_css_class("is-warning")
        self._binding.remove_css_class("is-expanded")
        if view.state == "broken":
            self._binding.add_css_class("is-warning")
        if self._binding_expanded:
            self._binding.add_css_class("is-expanded")
        self._binding.set_tooltip_text(hint)
        action_label = (
            "Скрыть действия привязки"
            if self._binding_expanded
            else "Показать действия привязки"
        )
        self._binding.update_property(
            [Gtk.AccessibleProperty.DESCRIPTION],
            [hint or text],
        )
        self._binding.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [f"{text}. {action_label}"] if interactive else [text],
        )
        self._rebuild_binding_actions(view)

    def _binding_content(self, text: str, interactive: bool) -> Gtk.Widget:
        content = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=px(6),
        )
        label = Gtk.Label(label=text)
        label.add_css_class("volna-preset-binding-text")
        label.set_halign(Gtk.Align.START)
        label.set_xalign(0)
        label.set_hexpand(True)
        label.set_wrap(True)
        content.append(label)
        if interactive:
            chevron = icon("down", px(14), dim=True)
            chevron.add_css_class("volna-preset-binding-chevron")
            content.append(chevron)
        return content

    @staticmethod
    def _return_hint(view: BindingView) -> str | None:
        if not view.temporary:
            return None
        if view.base_preset_name is None:
            return "При выходе вернётся: настроено вручную"

        return f"При выходе вернётся: «{view.base_preset_name}»"

    @staticmethod
    def _binding_text(view: BindingView) -> str:
        if view.state == "own":
            text = f"Папка и вложенные: «{view.preset_name}»"
            return f"{text} · временно" if view.temporary else text
        if view.state == "inherited":
            origin = single_line_path(view.origin or "")
            text = f"Наследуется от {origin}: «{view.preset_name}»"
            return f"{text} · временно" if view.temporary else text
        if view.state == "broken":
            if view.own or not view.origin:
                return "Папка и вложенные: пресет не найден"
            return f"Наследуется от {single_line_path(view.origin)}: пресет не найден"
        if view.trash:
            return "Вид папки: недоступно в корзине"
        if view.state in ("none", "unavailable"):
            return "Вид папки: не задан"
        return ""

    def _rebuild_binding_actions(self, view: BindingView) -> None:
        focused = self._binding_action_focus()
        child = self._binding_actions.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self._binding_actions.remove(child)
            child = following

        if view.trash or view.state == "unavailable":
            self._binding_actions.set_visible(False)
            self._restore_binding_action_focus(focused)
            return
        if not self._binding_expanded:
            self._binding_actions.set_visible(False)
            self._restore_binding_action_focus(focused)
            return

        active_name = view.active_preset_name
        active_id = view.active_preset_id
        bound_id = view.preset_id if view.state in ("own", "inherited") else None
        same_preset = (
            active_id is not None and bound_id is not None and active_id == bound_id
        )
        if view.state == "none":
            tooltip = (
                f"Привязать папку и вложенные к пресету «{active_name}»"
                if active_name is not None
                else MANUAL_BIND_HINT
            )
            self._binding_actions.append(
                self._binding_link(
                    "Привязать папку к пресету",
                    self._actions.bind_current_preset,
                    enabled=active_name is not None,
                    tooltip=tooltip,
                )
            )
        elif view.state == "inherited" or (view.state == "broken" and not view.own):
            if active_name is not None:
                self._binding_actions.append(
                    self._binding_link(
                        f"Закрепить «{active_name}» для этой папки",
                        self._actions.bind_current_preset,
                    )
                )
            else:
                self._binding_actions.append(
                    self._binding_link(
                        "Закрепить пресет для этой папки",
                        self._actions.bind_current_preset,
                        enabled=False,
                    )
                )
        else:
            if active_name is not None and not same_preset:
                self._binding_actions.append(
                    self._binding_link(
                        f"Заменить на «{active_name}»",
                        self._actions.bind_current_preset,
                    )
                )
            elif active_name is None:
                self._binding_actions.append(
                    self._binding_link(
                        "Заменить привязку",
                        self._actions.bind_current_preset,
                        enabled=False,
                    )
                )
            self._binding_actions.append(
                self._binding_link(
                    "Снять привязку",
                    self._actions.unbind_current_preset,
                    danger=True,
                )
            )

        self._binding_actions.set_visible(
            self._binding_actions.get_first_child() is not None
        )
        self._restore_binding_action_focus(focused)

    def _binding_action_focus(self) -> tuple[int, str] | None:
        """The focused binding action, if focus is inside the actions block."""
        root = self._binding_actions.get_root()
        focused = root.get_focus() if root is not None else None
        if focused is None:
            return None

        child = self._binding_actions.get_first_child()
        index = 0
        while child is not None:
            if focused is child or focused.is_ancestor(child):
                label = child.get_label() if isinstance(child, Gtk.Button) else ""
                return index, label
            index += 1
            child = child.get_next_sibling()
        return None

    def _restore_binding_action_focus(self, focused: tuple[int, str] | None) -> None:
        """Keep keyboard focus in the binding block after its buttons rebuild.

        A rebuilt action keeps focus on the same action when it survives, or
        moves to the nearest actionable link. With no actionable link left,
        focus goes to the binding state row instead of escaping the block.
        """
        if focused is None:
            return

        old_index, old_label = focused
        buttons = []
        child = self._binding_actions.get_first_child()
        while child is not None:
            if isinstance(child, Gtk.Button):
                buttons.append(child)
            child = child.get_next_sibling()

        target = next(
            (
                button
                for button in buttons
                if button.get_label() == old_label and self._takes_focus(button)
            ),
            None,
        )
        if target is None:
            target = next(
                (button for button in buttons[old_index:] if self._takes_focus(button)),
                None,
            )
        if target is None:
            target = next(
                (
                    button
                    for button in reversed(buttons[:old_index])
                    if self._takes_focus(button)
                ),
                None,
            )
        if target is None and self._takes_focus(self._binding):
            target = self._binding
        if target is not None:
            target.grab_focus()

    @staticmethod
    def _takes_focus(widget: Gtk.Widget) -> bool:
        return bool(
            widget.get_visible() and widget.get_sensitive() and widget.get_focusable()
        )

    def _binding_link(
        self,
        label: str,
        callback: Callable[[], None],
        *,
        enabled: bool = True,
        danger: bool = False,
        tooltip: str | None = None,
    ) -> Gtk.Button:
        button = Gtk.Button(label=label)
        self._wrap_button_label(button)
        button.add_css_class("volna-preset-binding-link")
        if danger:
            button.add_css_class("is-danger")
        button.set_halign(Gtk.Align.START)
        button.set_sensitive(enabled)
        if not enabled:
            button.set_tooltip_text(MANUAL_BIND_HINT)
        elif tooltip is not None:
            button.set_tooltip_text(tooltip)
        button.connect("clicked", lambda _b: callback())
        return button

    @staticmethod
    def _wrap_button_label(button: Gtk.Button) -> None:
        child = button.get_child()
        if isinstance(child, Gtk.Label):
            child.add_css_class("volna-preset-binding-label")
            child.set_wrap(True)
            child.set_xalign(0)
            PresetsSection._underline_label(child)

    @staticmethod
    def _underline_label(label: Gtk.Label) -> None:
        attributes = Pango.AttrList()
        attributes.insert(Pango.attr_underline_new(Pango.Underline.SINGLE))
        label.set_attributes(attributes)

    # -- construction -----------------------------------------------------

    def _select_child(self) -> Gtk.Widget:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(6))
        row.append(self._name)
        row.append(icon("down", px(16), dim=True))
        return row

    def _rebuild_rows(self, active: Preset | None) -> None:
        child = self._list.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self._list.remove(child)
            child = following

        self._rows.clear()
        for preset in self._actions.visible_presets():
            is_current = active is not None and preset.id == active.id
            row = self._row(preset, is_current=is_current)
            self._rows[row] = preset.id
            self._list.append(row)

    def _row(self, preset: Preset, *, is_current: bool) -> Gtk.ListBoxRow:
        item = Gtk.ListBoxRow()
        item.add_css_class("volna-preset-item")
        if is_current:
            item.add_css_class("is-current")

        line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(8))
        check = icon("check", px(14))
        check.set_opacity(1.0 if is_current else 0.0)
        line.append(check)

        name = Gtk.Label(label=preset.name)
        name.add_css_class("volna-preset-item-name")
        name.set_halign(Gtk.Align.START)
        name.set_hexpand(True)
        line.append(name)

        if not preset.builtin:
            line.append(self._action_buttons(preset))

        item.set_child(line)
        return item

    def _action_buttons(self, preset: Preset) -> Gtk.Widget:
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(2))

        rename = Gtk.Button()
        rename.add_css_class("volna-preset-act")
        rename.set_tooltip_text("Переименовать")
        rename.update_property([Gtk.AccessibleProperty.LABEL], ["Переименовать"])
        rename.set_child(icon("pencil", px(14)))
        rename.connect(
            "clicked", lambda _b: self._actions.open_rename_dialog(preset.id)
        )
        actions.append(rename)

        delete = Gtk.Button()
        delete.add_css_class("volna-preset-act")
        delete.add_css_class("is-danger")
        delete.set_tooltip_text("Удалить")
        delete.update_property([Gtk.AccessibleProperty.LABEL], ["Удалить"])
        delete.set_child(icon("trash", px(14)))
        delete.connect(
            "clicked", lambda _b: self._actions.open_delete_dialog(preset.id)
        )
        actions.append(delete)

        return actions

    # -- menu interaction -------------------------------------------------

    def _on_row_activated(self, _list: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        preset_id = self._rows.get(row)
        if preset_id is None:
            return

        # Close the menu before anything rebuilds the rows: the row that emitted
        # this signal must not be destroyed while GtkListBox is still in it.
        self.close_menu()
        self._actions.apply_preset(preset_id)
        # Choosing a preset ends the interaction: leaving the panel open kept a
        # popup floating over the other windows after the user had moved on.
        self._actions.close_panel()


__all__ = [
    "MANUAL_BIND_HINT",
    "PRESETS_TITLE",
    "PresetHost",
    "PresetsSection",
    "UNMANAGED_LABEL",
]
