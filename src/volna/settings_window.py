"""Application settings window.

The toolbar gear opens this modeless window for settings that live outside the
per-view settings in the «Вид» panel. Its first control is the colour theme:
the choice applies at once, without a separate «Применить», and is persisted
by the window (product/light-theme-switch.md, amended by
product/theme-palettes.md).

Like the preset dialogs it is its own transient window rather than an overlay
inside the main one, so opening it never repaints the whole main window. It is
modeless for browsing, but it yields to a main-window popup: a Gtk.Popover
grabs the seat, and a click on this separate toplevel would be swallowed by the
grab (window.py closes the settings window when such a popup opens).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Generic, Protocol, TypeVar

import gi

from .i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk  # noqa: E402

from .display import (  # noqa: E402
    DEFAULT_FILE_ICONS,
    DEFAULT_FOLDER_ICONS,
    DEFAULT_FOLDER_SIZE_DEPTH,
    DEFAULT_INTERFACE_LANGUAGE,
    DEFAULT_LOW_SPACE_THRESHOLD,
    DEFAULT_STARTUP_DIRECTORY,
    DEFAULT_THEME,
    INTERFACE_LANGUAGES,
    LOW_SPACE_THRESHOLDS,
    THEMES,
    FileIcons,
    FolderIcons,
    FolderSizeDepth,
    InterfaceLanguage,
    LowSpaceThreshold,
    PlacesState,
    StartupDirectory,
    Theme,
    single_line_path,
)
from .glyph import icon  # noqa: E402
from .places import PLACE_GROUPS, Place  # noqa: E402
from .size import px  # noqa: E402
from .widgets import dismiss_on_outside_click  # noqa: E402


class _LabeledChoice(Protocol):
    """The names a selectable choice has to provide."""

    @property
    def label(self) -> str: ...

    @property
    def hint(self) -> str: ...


_ChoiceT = TypeVar("_ChoiceT", bound=_LabeledChoice)


class _LabeledSelect(Generic[_ChoiceT]):
    """A select field whose hint follows the current choice.

    One widget serves «Иконки файлов», «Иконки папок», «Порог свободного
    места» и «Папка при запуске»: they differ only in their choices, and a
    second copy of the popover plumbing would drift apart. The palette picker
    keeps its own widget: its list is grouped and carries the source
    attribution.
    """

    def __init__(
        self,
        *,
        title: str,
        items: Sequence[_ChoiceT],
        current: _ChoiceT,
        marker: str,
        on_change: Callable[[_ChoiceT], None],
    ) -> None:
        self._title = title
        self._items = tuple(items)
        self._on_change = on_change
        self.current = current

        self.value = Gtk.Label()
        self.value.add_css_class("volna-select-value")
        self.value.set_halign(Gtk.Align.START)
        self.value.set_hexpand(True)
        self.value.set_ellipsize(3)  # Pango.EllipsizeMode.END

        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(6))
        content.append(self.value)
        content.append(icon("down", px(16), dim=True))

        self.menu = Gtk.MenuButton()
        self.menu.add_css_class(marker)
        self.menu.add_css_class("volna-select")
        self.menu.set_halign(Gtk.Align.START)
        self.menu.set_valign(Gtk.Align.CENTER)
        self.menu.set_child(content)

        self.popover = Gtk.Popover()
        self.popover.add_css_class("volna-select-popover")
        self.popover.set_has_arrow(False)
        self.popover.set_halign(Gtk.Align.START)
        self.popover.set_offset(0, px(4))

        self.list = Gtk.ListBox()
        self.list.add_css_class("volna-select-menu")
        # The check names the current variant; a selected row would paint a
        # second, competing highlight (same reason as the palette picker).
        self.list.set_selection_mode(Gtk.SelectionMode.NONE)
        self.list.connect("row-activated", self._on_activated)

        self.popover.set_child(self.list)
        dismiss_on_outside_click(self.popover)
        self.menu.set_popover(self.popover)
        self.rows: dict[Gtk.ListBoxRow, _ChoiceT] = {}

        self.hint = Gtk.Label()
        self.hint.set_halign(Gtk.Align.START)
        self.hint.set_wrap(True)
        self.hint.add_css_class("volna-settings-hint")

        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(4))
        self.widget.append(self.menu)
        self.widget.append(self.hint)

        self.sync(current)

    def sync(self, mode: _ChoiceT) -> None:
        """Show ``mode`` in the field, the hint, the list and accessibility."""
        self.current = mode
        self.value.set_text(mode.label)
        self.hint.set_text(mode.hint)
        label = f"{self._title}: {mode.label}"
        self.menu.set_tooltip_text(label)
        # The visible hint is the field's description for AT too: the field
        # names the variant, the description says what it means.
        self.menu.update_property(
            [
                Gtk.AccessibleProperty.LABEL,
                Gtk.AccessibleProperty.DESCRIPTION,
            ],
            [label, mode.hint],
        )
        self._rebuild_rows()

    def _rebuild_rows(self) -> None:
        child = self.list.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self.list.remove(child)
            child = following

        self.rows.clear()
        for mode in self._items:
            row = Gtk.ListBoxRow()

            line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(8))
            check = icon("check", px(14))
            check.set_opacity(1.0 if mode is self.current else 0.0)
            line.append(check)

            name = Gtk.Label(label=mode.label)
            name.add_css_class("volna-select-item-name")
            name.set_halign(Gtk.Align.START)
            name.set_hexpand(True)
            line.append(name)

            row.set_child(line)
            self.rows[row] = mode
            self.list.append(row)

    def _on_activated(self, _listing: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        mode = self.rows.get(row)
        self.menu.set_active(False)
        if mode is None or mode is self.current:
            return

        self.sync(mode)
        self._on_change(mode)


@dataclass(frozen=True, slots=True)
class FolderRuleRow:
    """One own folder rule shown on the «Папки» page."""

    path: str
    preset_name: str | None
    broken: bool


class SettingsWindow(Gtk.Window):
    """A modeless window for application settings, transient over the main one."""

    def __init__(
        self,
        parent: Gtk.Window,
        *,
        theme: Theme = DEFAULT_THEME,
        on_theme_change: Callable[[Theme], None] | None = None,
        file_icons: FileIcons = DEFAULT_FILE_ICONS,
        on_file_icons_change: Callable[[FileIcons], None] | None = None,
        folder_icons: FolderIcons = DEFAULT_FOLDER_ICONS,
        on_folder_icons_change: Callable[[FolderIcons], None] | None = None,
        low_space_gib: int = DEFAULT_LOW_SPACE_THRESHOLD.value,
        on_low_space_change: Callable[[int], None] | None = None,
        folder_size_enabled: bool = False,
        on_folder_size_enabled_change: Callable[[bool], None] | None = None,
        folder_size_depth: FolderSizeDepth = DEFAULT_FOLDER_SIZE_DEPTH,
        on_folder_size_depth_change: Callable[[FolderSizeDepth], None] | None = None,
        startup_directory: StartupDirectory = DEFAULT_STARTUP_DIRECTORY,
        on_startup_directory_change: Callable[[StartupDirectory], None] | None = None,
        language: InterfaceLanguage = DEFAULT_INTERFACE_LANGUAGE,
        on_language_change: Callable[[InterfaceLanguage], None] | None = None,
        places: Sequence[Place] = (),
        places_state: PlacesState | None = None,
        on_place_change: Callable[[str, bool], None] | None = None,
        on_place_group_change: Callable[[str, bool], None] | None = None,
        folder_rules: Sequence[FolderRuleRow] = (),
        on_unbind_folder: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__()
        self.set_transient_for(parent)
        self.set_modal(False)
        self.set_decorated(True)
        self.set_default_size(px(520), px(640))
        self.set_size_request(px(400), px(200))
        self.set_title(_("Settings"))
        self.add_css_class("volna-settings-window")
        self.set_visible(False)
        # A title-bar close button destroys a plain Gtk.Window (hide-on-close
        # defaults to false); presenting the destroyed object afterwards paints
        # it black. Hide instead, so the modeless window survives a close and
        # opens again on the next click of the gear.
        self.set_hide_on_close(True)

        self._themes = THEMES
        self._theme = theme
        self._on_theme_change = on_theme_change
        self._file_icons = file_icons
        self._on_file_icons_change = on_file_icons_change
        self._folder_icons = folder_icons
        self._on_folder_icons_change = on_folder_icons_change
        self._low_space = LowSpaceThreshold.from_value(low_space_gib)
        self._on_low_space_change = on_low_space_change
        self._folder_size_enabled = folder_size_enabled
        self._on_folder_size_enabled_change = on_folder_size_enabled_change
        self._folder_size_depth = folder_size_depth
        self._on_folder_size_depth_change = on_folder_size_depth_change
        self._syncing_folder_size = False
        self._startup_directory = startup_directory
        self._on_startup_directory_change = on_startup_directory_change
        self._language = language
        self._on_language_change = on_language_change
        self._places = tuple(places)
        self._places_state = places_state if places_state is not None else PlacesState()
        self._on_place_change = on_place_change
        self._on_place_group_change = on_place_group_change
        self._folder_rules = tuple(folder_rules)
        self._on_unbind_folder = on_unbind_folder
        self._place_checks: dict[str, Gtk.CheckButton] = {}
        self._group_checks: dict[str, Gtk.CheckButton] = {}
        # Applying a stored state sets every check; that must not be read as a
        # user action and written back (R-REBIND).
        self._syncing_places = False
        self._theme_menu: Gtk.MenuButton
        self._theme_name: Gtk.Label
        self._theme_list: Gtk.ListBox
        self._theme_popover: Gtk.Popover
        self._theme_rows: dict[Gtk.ListBoxRow, Theme] = {}
        self._source_row: Gtk.Widget
        self._source_link: Gtk.LinkButton
        self._source_author: Gtk.Label

        # App-wide appearance and the «Места» panel are different scopes:
        # separate tabs keep the panel's long list of switches out of the
        # appearance page (design/decisions/panels/places.md).
        self._settings_tabs = Gtk.Stack()
        self._settings_tabs.set_transition_type(Gtk.StackTransitionType.NONE)
        self._settings_tabs.set_vexpand(True)
        self._settings_tabs.add_titled(
            self._page(
                self._theme_section(),
                self._file_icons_section(),
                self._folder_icons_section(),
                self._low_space_section(),
            ),
            "appearance",
            _("Appearance"),
        )
        self._settings_tabs.add_titled(
            self._page(
                self._language_section(),
                self._folder_size_section(),
                self._startup_directory_section(),
            ),
            "behavior",
            _("Behavior"),
        )
        if self._places:
            self._settings_tabs.add_titled(
                self._page(self._places_section()),
                "places",
                _("Places"),
            )
        self._settings_tabs.add_titled(
            self._page(self._folders_section()),
            "folders",
            _("Folders"),
        )

        self._settings_switcher = Gtk.StackSwitcher()
        self._settings_switcher.set_stack(self._settings_tabs)
        self._settings_switcher.add_css_class("volna-settings-tabs")
        self._settings_switcher.set_halign(Gtk.Align.START)
        # One page needs no tab strip; a build without places keeps a single
        # appearance page and no dead tab.
        self._settings_switcher.set_visible(self._places != ())

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        root.add_css_class("volna-settings-root")
        root.append(self._settings_switcher)
        root.append(self._settings_tabs)
        self.set_child(root)

    def _page(self, *sections: Gtk.Widget) -> Gtk.Widget:
        """One tab's scrollable content, padded like the window's old page."""
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(16))
        content.add_css_class("volna-settings")
        content.set_hexpand(True)
        for section in sections:
            content.append(section)

        # A tab can be taller than the window (the places list is); scroll
        # instead of growing past the screen.
        scroller = Gtk.ScrolledWindow()
        scroller.add_css_class("volna-settings-scroll")
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_vexpand(True)
        scroller.set_child(content)
        return scroller

    def _theme_section(self) -> Gtk.Widget:
        """«Тема»: a menu button plus the palette's source, applied at once.

        The list outgrew the two radio rows of product/light-theme-switch.md
        when the Omarchy palettes arrived. A menu button is the app's existing
        select pattern (the «Вид» preset picker): it draws its own chevron from
        the shipped glyphs, so the field does not depend on the desktop's
        symbolic-icon theme, and the rows are the same flat list as the presets.
        """
        section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(4))

        heading = Gtk.Label(label=_("Application theme"))
        heading.set_halign(Gtk.Align.START)
        heading.add_css_class("volna-settings-title")
        section.append(heading)

        section.append(self._theme_menu_widget())
        section.append(self._theme_source_row())

        hint = Gtk.Label(
            label=_("Application palette: applied immediately and remembered.")
        )
        hint.set_halign(Gtk.Align.START)
        hint.add_css_class("volna-settings-hint")
        section.append(hint)

        self._sync_theme()
        return section

    def _file_icons_section(self) -> Gtk.Widget:
        """«Иконки файлов»: a select field with the explanation of the choice.

        A dropdown, the same control as the palette: mutually exclusive
        variants do not need a row of permanent radio buttons, and the field
        shows the current one at a glance. The hint below it describes the
        chosen variant, so the row itself can stay a short name.
        """
        section = self._section(_("File icons"))
        self._file_icons_select = _LabeledSelect(
            title=_("File icons"),
            items=list(FileIcons),
            current=self._file_icons,
            marker="volna-file-icons-select",
            on_change=self._file_icons_chosen,
        )
        section.append(self._file_icons_select.widget)
        return section

    def _folder_icons_section(self) -> Gtk.Widget:
        """«Иконки папок»: the folder's source, independent of the file mode."""
        section = self._section(_("Folder icons"))
        self._folder_icons_select = _LabeledSelect(
            title=_("Folder icons"),
            items=list(FolderIcons),
            current=self._folder_icons,
            marker="volna-folder-icons-select",
            on_change=self._folder_icons_chosen,
        )
        section.append(self._folder_icons_select.widget)
        return section

    def _low_space_section(self) -> Gtk.Widget:
        """«Порог свободного места»: when the device number turns red."""
        section = self._section(_("Free space threshold"))
        self._low_space_select = _LabeledSelect(
            title=_("Free space threshold"),
            items=LOW_SPACE_THRESHOLDS,
            current=self._low_space,
            marker="volna-low-space-select",
            on_change=self._low_space_chosen,
        )
        section.append(self._low_space_select.widget)
        return section

    def _folder_size_section(self) -> Gtk.Widget:
        """«Размеры папок»: opt-in background calculation and its depth."""
        section = self._section(_("Folder sizes"))

        self._folder_size_check = Gtk.CheckButton.new_with_label(
            _("Calculate folder sizes")
        )
        self._folder_size_check.add_css_class("volna-settings-check")
        self._folder_size_check.set_active(self._folder_size_enabled)
        self._folder_size_check.connect("toggled", self._folder_size_toggled)
        section.append(self._folder_size_check)

        self._folder_size_hint = Gtk.Label(
            label=_(
                "The total is calculated in the background and used for sorting and grouping by size."
            )
        )
        self._folder_size_hint.set_halign(Gtk.Align.START)
        self._folder_size_hint.set_wrap(True)
        self._folder_size_hint.add_css_class("volna-settings-hint")
        section.append(self._folder_size_hint)

        dependent = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(4))
        dependent.add_css_class("volna-settings-dependent")
        section.append(dependent)

        self._folder_size_depth_title = Gtk.Label(label=_("Nesting depth"))
        self._folder_size_depth_title.set_halign(Gtk.Align.START)
        self._folder_size_depth_title.add_css_class("volna-settings-subtitle")
        dependent.append(self._folder_size_depth_title)

        self._folder_size_depth_spin = Gtk.SpinButton.new_with_range(1, 5, 1)
        self._folder_size_depth_spin.set_numeric(True)
        self._folder_size_depth_spin.set_value(int(self._folder_size_depth))
        self._folder_size_depth_spin.set_halign(Gtk.Align.START)
        self._folder_size_depth_spin.add_css_class("volna-settings-spin")
        self._folder_size_depth_spin.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [_("Nesting depth")],
        )
        self._folder_size_depth_spin.connect(
            "value-changed", self._folder_size_depth_changed
        )
        dependent.append(self._folder_size_depth_spin)

        self._folder_size_depth_hint = Gtk.Label()
        self._folder_size_depth_hint.set_halign(Gtk.Align.START)
        self._folder_size_depth_hint.set_wrap(True)
        self._folder_size_depth_hint.add_css_class("volna-settings-hint")
        dependent.append(self._folder_size_depth_hint)

        self._sync_folder_size_controls()
        return section

    def _folder_size_toggled(self, check: Gtk.CheckButton) -> None:
        if self._syncing_folder_size:
            return
        enabled = check.get_active()
        self._folder_size_enabled = enabled
        self._sync_folder_size_controls()
        if self._on_folder_size_enabled_change is not None:
            self._on_folder_size_enabled_change(enabled)

    def _folder_size_depth_changed(self, spin: Gtk.SpinButton) -> None:
        if self._syncing_folder_size:
            return
        depth = FolderSizeDepth.from_value(spin.get_value_as_int())
        self._folder_size_depth = depth
        if self._on_folder_size_depth_change is not None:
            self._on_folder_size_depth_change(depth)

    def _sync_folder_size_controls(self) -> None:
        self._folder_size_depth_spin.set_sensitive(self._folder_size_enabled)
        if self._folder_size_enabled:
            hint = _(
                "Files at this level are still counted, deeper subfolders are not; an incomplete total is marked “~”."
            )
        else:
            hint = _("Available only when folder size calculation is enabled.")
        self._folder_size_depth_hint.set_text(hint)
        self._folder_size_depth_spin.update_property(
            [Gtk.AccessibleProperty.DESCRIPTION],
            [hint],
        )

    def _startup_directory_section(self) -> Gtk.Widget:
        """«Папка при запуске»: home or the directory from the last session."""
        section = self._section(_("Startup folder"))
        self._startup_directory_select = _LabeledSelect(
            title=_("Startup folder"),
            items=list(StartupDirectory),
            current=self._startup_directory,
            marker="volna-startup-directory-select",
            on_change=self._startup_directory_chosen,
        )
        section.append(self._startup_directory_select.widget)
        return section

    def _language_section(self) -> Gtk.Widget:
        """«Язык интерфейса»: the system locale or an explicit language."""
        section = self._section(_("Interface language"))
        self._language_select = _LabeledSelect(
            title=_("Interface language"),
            items=INTERFACE_LANGUAGES,
            current=self._language,
            marker="volna-language-select",
            on_change=self._language_chosen,
        )
        section.append(self._language_select.widget)

        restart_hint = Gtk.Label(label=_("The new language applies after restart."))
        restart_hint.set_halign(Gtk.Align.START)
        restart_hint.set_wrap(True)
        restart_hint.add_css_class("volna-settings-hint")
        section.append(restart_hint)
        return section

    def _places_section(self) -> Gtk.Widget:
        """The «Места» tab: entry points and optional groups, applied at once.

        Only visibility is configurable: the registry order is product policy
        (design/decisions/panels/places.md), so the section offers no reorder.
        """
        section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(8))

        # The hint comes before the list: the sentence explaining that the
        # order is not a setting must not be the first thing to fall below
        # the fold.
        hint = Gtk.Label(
            label=_(
                "The order is fixed by the application: the setting hides places but does not reorder them."
            )
        )
        hint.set_halign(Gtk.Align.START)
        hint.set_wrap(True)
        hint.add_css_class("volna-settings-hint")
        section.append(hint)

        subtitle = Gtk.Label(label=_("Entry points"))
        subtitle.set_halign(Gtk.Align.START)
        subtitle.add_css_class("volna-settings-subtitle")
        section.append(subtitle)

        checks = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2))
        checks.add_css_class("volna-settings-checks")
        for place in self._places:
            check = Gtk.CheckButton.new_with_label(place.label)
            check.add_css_class("volna-settings-check")
            check.set_active(self._places_state.is_visible(place.id))
            check.set_tooltip_text(str(place.path))
            check.connect("toggled", self._place_toggled, place.id)
            self._place_checks[place.id] = check
            checks.append(check)

        section.append(checks)
        section.append(self._place_groups())

        return section

    def _folders_section(self) -> Gtk.Widget:
        """«Папки»: own folder-preset rules, with deletion but no creation."""
        section = self._section(_("Folders"))

        hint = Gtk.Label(
            label=_(
                "The rule applies to the folder and its subfolders; the deepest match wins."
            )
        )
        hint.set_halign(Gtk.Align.START)
        hint.set_wrap(True)
        hint.add_css_class("volna-settings-hint")
        section.append(hint)

        add_hint = Gtk.Label(
            label=_(
                "You can add a binding in the View panel: choose a preset and click “Bind folder to preset”."
            )
        )
        add_hint.set_halign(Gtk.Align.START)
        add_hint.set_wrap(True)
        add_hint.add_css_class("volna-settings-hint")
        add_hint.add_css_class("volna-folders-add-hint")
        section.append(add_hint)

        self._folders_empty = Gtk.Label(label=_("No bindings yet."))
        self._folders_empty.set_halign(Gtk.Align.START)
        self._folders_empty.set_wrap(True)
        self._folders_empty.add_css_class("volna-settings-hint")
        section.append(self._folders_empty)

        self._folders_list = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=px(4),
        )
        self._folders_list.add_css_class("volna-folders-list")
        section.append(self._folders_list)
        self._rebuild_folders()
        return section

    def _rebuild_folders(self) -> None:
        child = self._folders_list.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self._folders_list.remove(child)
            child = following

        has_rules = bool(self._folder_rules)
        self._folders_empty.set_visible(not has_rules)
        for rule in self._folder_rules:
            self._folders_list.append(self._folder_row(rule))

    def _folder_row(self, rule: FolderRuleRow) -> Gtk.Widget:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(8))
        row.add_css_class("volna-folder-rule")

        path = Gtk.Label(label=single_line_path(rule.path))
        path.add_css_class("volna-folder-rule-path")
        path.set_halign(Gtk.Align.START)
        path.set_hexpand(True)
        path.set_ellipsize(2)  # Pango.EllipsizeMode.MIDDLE
        path.set_tooltip_text(rule.path)
        row.append(path)

        preset = Gtk.Label(
            label=_("preset not found") if rule.broken else (rule.preset_name or "")
        )
        preset.add_css_class("volna-folder-rule-preset")
        preset.set_halign(Gtk.Align.END)
        if rule.broken:
            preset.add_css_class("is-broken")
            preset.set_tooltip_text(_("Preset not found"))
        row.append(preset)

        remove = Gtk.Button()
        remove.add_css_class("volna-folder-rule-remove")
        remove.set_tooltip_text(_("Delete binding"))
        remove.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [_("Delete binding: %(path)s") % {"path": single_line_path(rule.path)}],
        )
        remove.set_child(icon("trash", px(14)))
        remove.connect(
            "clicked", lambda _b, value=rule.path: self._remove_folder(value)
        )
        row.append(remove)
        return row

    def _remove_folder(self, path: str) -> None:
        self._folder_rules = tuple(
            rule for rule in self._folder_rules if rule.path != path
        )
        self._rebuild_folders()
        if self._on_unbind_folder is not None:
            self._on_unbind_folder(path)

    def sync_folders(self, rules: Sequence[FolderRuleRow]) -> None:
        """Show an outside binding change without rebuilding an equal list."""
        updated = tuple(rules)
        if updated == self._folder_rules:
            return

        self._folder_rules = updated
        self._rebuild_folders()

    def _place_groups(self) -> Gtk.Widget:
        """The optional groups below the places: bookmarks, volumes, network."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2))
        box.add_css_class("volna-settings-checks")

        subtitle = Gtk.Label(label=_("Groups"))
        subtitle.set_halign(Gtk.Align.START)
        subtitle.add_css_class("volna-settings-subtitle")
        box.append(subtitle)

        hint = Gtk.Label(
            label=_(
                "Collected from bookmarks, mounted volumes, and connected network locations; the order is fixed by the application."
            )
        )
        hint.set_halign(Gtk.Align.START)
        hint.set_wrap(True)
        hint.add_css_class("volna-settings-hint")
        box.append(hint)

        for group in PLACE_GROUPS:
            check = Gtk.CheckButton.new_with_label(group.label)
            check.add_css_class("volna-settings-check")
            check.set_active(self._places_state.is_group_enabled(group.id))
            check.connect("toggled", self._group_toggled, group.id)
            self._group_checks[group.id] = check
            box.append(check)

        return box

    def _group_toggled(self, check: Gtk.CheckButton, group_id: str) -> None:
        if self._syncing_places:
            return

        enabled = check.get_active()
        self._places_state = self._places_state.with_group(group_id, enabled)
        if self._on_place_group_change is not None:
            self._on_place_group_change(group_id, enabled)

    def _place_toggled(self, check: Gtk.CheckButton, place_id: str) -> None:
        if self._syncing_places:
            return

        visible = check.get_active()
        self._places_state = self._places_state.with_visible(place_id, visible)
        if self._on_place_change is not None:
            self._on_place_change(place_id, visible)

    def _sync_places(self, state: PlacesState) -> None:
        """Show an outside change without echoing it back as a user action."""
        if state == self._places_state:
            return

        self._places_state = state
        self._syncing_places = True
        try:
            for place_id, check in self._place_checks.items():
                check.set_active(state.is_visible(place_id))
            for group_id, check in self._group_checks.items():
                check.set_active(state.is_group_enabled(group_id))
        finally:
            self._syncing_places = False

    @staticmethod
    def _section(title: str) -> Gtk.Box:
        section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(4))
        heading = Gtk.Label(label=title)
        heading.set_halign(Gtk.Align.START)
        heading.add_css_class("volna-settings-title")
        section.append(heading)
        return section

    def _file_icons_chosen(self, mode: FileIcons) -> None:
        self._file_icons = mode
        if self._on_file_icons_change is not None:
            self._on_file_icons_change(mode)

    def _folder_icons_chosen(self, mode: FolderIcons) -> None:
        self._folder_icons = mode
        if self._on_folder_icons_change is not None:
            self._on_folder_icons_change(mode)

    def _low_space_chosen(self, threshold: LowSpaceThreshold) -> None:
        self._low_space = threshold
        if self._on_low_space_change is not None:
            self._on_low_space_change(int(threshold.value))

    def _startup_directory_chosen(self, mode: StartupDirectory) -> None:
        self._startup_directory = mode
        if self._on_startup_directory_change is not None:
            self._on_startup_directory_change(mode)

    def _language_chosen(self, language: InterfaceLanguage) -> None:
        self._language = language
        if self._on_language_change is not None:
            self._on_language_change(language)

    def _theme_menu_widget(self) -> Gtk.Widget:
        """The select field and its popover list of palettes."""
        self._theme_name = Gtk.Label()
        self._theme_name.add_css_class("volna-select-value")
        self._theme_name.set_halign(Gtk.Align.START)
        self._theme_name.set_hexpand(True)
        self._theme_name.set_ellipsize(3)  # Pango.EllipsizeMode.END

        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(6))
        content.append(self._theme_name)
        content.append(icon("down", px(16), dim=True))

        menu = Gtk.MenuButton()
        menu.add_css_class("volna-theme-select")
        menu.add_css_class("volna-select")
        menu.set_halign(Gtk.Align.START)
        menu.set_valign(Gtk.Align.CENTER)
        menu.set_child(content)

        popover = Gtk.Popover()
        popover.add_css_class("volna-select-popover")
        popover.set_has_arrow(False)
        # Align with the field and keep the same 4 px gap as the other menus;
        # a popover wider than its trigger is otherwise centred on it.
        popover.set_halign(Gtk.Align.START)
        popover.set_offset(0, px(4))

        listing = Gtk.ListBox()
        listing.add_css_class("volna-select-menu")
        # The check names the current palette; a selected row would paint a
        # second, competing highlight (same reason as the preset picker).
        listing.set_selection_mode(Gtk.SelectionMode.NONE)
        listing.connect("row-activated", self._on_theme_activated)

        # The list outgrew the screen: cap it and let it scroll, or the last
        # themes fall below the bottom edge of the display.
        scroller = Gtk.ScrolledWindow()
        scroller.add_css_class("volna-select-scroller")
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_propagate_natural_height(True)
        scroller.set_max_content_height(px(360))
        scroller.set_child(listing)
        popover.set_child(scroller)
        dismiss_on_outside_click(popover)
        menu.set_popover(popover)

        self._theme_menu = menu
        self._theme_list = listing
        self._theme_popover = popover
        return menu

    def _theme_source_row(self) -> Gtk.Widget:
        """«По мотивам: <palette> — <author>» with the repository as the link."""
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(4))
        row.add_css_class("volna-theme-source")

        prefix = Gtk.Label(label=_("Inspired by:"))
        prefix.add_css_class("volna-settings-hint")
        row.append(prefix)

        link = Gtk.LinkButton(label="")
        link.add_css_class("volna-theme-source-link")
        link.set_halign(Gtk.Align.START)
        row.append(link)

        author = Gtk.Label()
        author.add_css_class("volna-theme-source-author")
        author.add_css_class("volna-settings-hint")
        row.append(author)

        self._source_row = row
        self._source_link = link
        self._source_author = author
        return row

    def _sync_theme(self) -> None:
        """Mirror the current palette onto the field, the list and the source."""
        theme_label = _(self._theme.label)
        self._theme_name.set_text(theme_label)
        label = _("Application theme: %(theme)s") % {"theme": theme_label}
        self._theme_menu.set_tooltip_text(label)
        self._theme_menu.update_property([Gtk.AccessibleProperty.LABEL], [label])
        self._rebuild_theme_rows()
        self._sync_source()

    def _rebuild_theme_rows(self) -> None:
        child = self._theme_list.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self._theme_list.remove(child)
            child = following

        self._theme_rows.clear()
        for title, themes in self._theme_groups():
            self._theme_list.append(self._theme_group_row(title))
            for theme in themes:
                row = self._theme_row(theme, is_current=theme is self._theme)
                self._theme_rows[row] = theme
                self._theme_list.append(row)

    def _theme_groups(self) -> tuple[tuple[str, tuple[Theme, ...]], ...]:
        """Dark palettes first, then light ones; order inside a group is Theme's."""
        return (
            (_("Dark themes"), tuple(theme for theme in self._themes if theme.is_dark)),
            (
                _("Light themes"),
                tuple(theme for theme in self._themes if not theme.is_dark),
            ),
        )

    def _theme_group_row(self, title: str) -> Gtk.ListBoxRow:
        """A caption that splits the list; it is not a palette to pick."""
        row = Gtk.ListBoxRow()
        row.add_css_class("volna-theme-group-row")
        row.set_activatable(False)
        row.set_selectable(False)
        row.set_focusable(False)

        caption = Gtk.Label(label=title)
        caption.add_css_class("volna-theme-group")
        caption.set_halign(Gtk.Align.START)
        row.set_child(caption)
        return row

    def _theme_row(self, theme: Theme, *, is_current: bool) -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow()
        row.add_css_class("volna-theme-item")

        line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(8))
        check = icon("check", px(14))
        check.set_opacity(1.0 if is_current else 0.0)
        line.append(check)

        name = Gtk.Label(label=_(theme.label))
        name.add_css_class("volna-theme-item-name")
        name.add_css_class("volna-select-item-name")
        name.set_halign(Gtk.Align.START)
        name.set_hexpand(True)
        line.append(name)

        row.set_child(line)
        return row

    def _on_theme_activated(self, _listing: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        theme = self._theme_rows.get(row)
        self._theme_menu.set_active(False)
        if theme is None or theme is self._theme:
            return

        self._theme = theme
        self._sync_theme()
        if self._on_theme_change is not None:
            self._on_theme_change(theme)

    def _sync_source(self) -> None:
        """Show the current palette's origin, or hide the row for our own."""
        source = self._theme.source
        self._source_row.set_visible(source is not None)
        if source is None:
            return

        self._source_link.set_uri(source.url)
        self._source_link.set_label(_(self._theme.label))
        self._source_author.set_label(f"— {source.author}")

    def sync(
        self,
        theme: Theme,
        file_icons: FileIcons | None = None,
        folder_icons: FolderIcons | None = None,
        places: PlacesState | None = None,
        low_space_gib: int | None = None,
        folder_size_enabled: bool | None = None,
        folder_size_depth: FolderSizeDepth | None = None,
        startup_directory: StartupDirectory | None = None,
        language: InterfaceLanguage | None = None,
    ) -> None:
        """Show an outside change: palette, modes, folder sizes, startup."""
        if theme is not self._theme:
            self._theme = theme
            self._sync_theme()

        if file_icons is not None and file_icons != self._file_icons:
            self._file_icons = file_icons
            self._file_icons_select.sync(file_icons)

        if folder_icons is not None and folder_icons != self._folder_icons:
            self._folder_icons = folder_icons
            self._folder_icons_select.sync(folder_icons)

        if low_space_gib is not None and low_space_gib != int(self._low_space.value):
            self._low_space = LowSpaceThreshold.from_value(low_space_gib)
            self._low_space_select.sync(self._low_space)

        folder_size_changed = False
        if (
            folder_size_enabled is not None
            and folder_size_enabled != self._folder_size_enabled
        ):
            self._folder_size_enabled = folder_size_enabled
            self._syncing_folder_size = True
            try:
                self._folder_size_check.set_active(folder_size_enabled)
            finally:
                self._syncing_folder_size = False
            folder_size_changed = True

        if (
            folder_size_depth is not None
            and folder_size_depth != self._folder_size_depth
        ):
            self._folder_size_depth = folder_size_depth
            self._syncing_folder_size = True
            try:
                self._folder_size_depth_spin.set_value(int(folder_size_depth))
            finally:
                self._syncing_folder_size = False
            folder_size_changed = True

        if folder_size_changed:
            self._sync_folder_size_controls()

        if (
            startup_directory is not None
            and startup_directory != self._startup_directory
        ):
            self._startup_directory = startup_directory
            self._startup_directory_select.sync(startup_directory)

        if language is not None and language != self._language:
            self._language = language
            self._language_select.sync(language)

        if places is not None:
            self._sync_places(places)

    def open(self) -> None:
        """Show the window and hand it focus."""
        self.set_visible(True)
        self.present()

    def close(self) -> None:
        """Hide the window without destroying it; it is rebuilt lazily."""
        self.set_visible(False)
