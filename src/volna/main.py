"""Application entry point for Volna."""

from __future__ import annotations

import sys
import traceback
from importlib import resources
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Graphene", "1.0")

from gi.repository import Gdk, GLib, Graphene, Gtk  # noqa: E402

from . import size  # noqa: E402
from .appearance import ThemeManager  # noqa: E402
from .bookmarks_store import create_bookmark_store  # noqa: E402
from .display import (  # noqa: E402
    DEFAULT_CAPABILITIES,
    SettingsPaths,
    ViewSettings,
    create_preset_store,
    create_store,
)
from .journal import Journal, Level, create_journal_store  # noqa: E402
from .requirements import gtk_requirement, gtk_version_supported  # noqa: E402
from .startup import startup_path as resolve_startup_path  # noqa: E402
from .thumbnails import ThumbnailCache, Thumbnailer, cache_root  # noqa: E402
from .trash.scan import has_trash_items  # noqa: E402
from .watching import create_watcher  # noqa: E402

if TYPE_CHECKING:
    from .window import MainWindow

APP_ID = "io.github.frimn.volna"


class VolnaApplication(Gtk.Application):
    def __init__(self, *, screenshot: str | None = None) -> None:
        super().__init__(application_id=APP_ID)
        self.screenshot = screenshot
        self.window: MainWindow | None = None

        self._settings_store = create_store(SettingsPaths.default())
        document = self._settings_store.load()
        self._initial_settings = (document.view or ViewSettings()).normalized(
            DEFAULT_CAPABILITIES
        )
        self._initial_columns = document.columns
        self._initial_panels = document.panels
        self._initial_places = document.places
        self._initial_theme = document.theme
        self._initial_file_icons = document.file_icons
        self._initial_folder_icons = document.folder_icons
        self._initial_low_space_gib = document.low_space_gib
        self._startup_directory = document.startup_directory
        self._startup_path = resolve_startup_path(
            self._startup_directory, document.last_directory
        )
        self._startup_issues = document.issues
        self._theme_manager = ThemeManager()
        self._preset_store = create_preset_store(SettingsPaths.default())
        self._bookmark_store = create_bookmark_store(SettingsPaths.default())
        self._journal = Journal(create_journal_store())
        # Previews: the shared freedesktop cache is read and written, the
        # generation runs on the thumbnailer's own workers, and a failed
        # generation reaches the journal (design/decisions/view/thumbnails.md).
        self._thumbnails = Thumbnailer(
            ThumbnailCache(cache_root()), journal=self._journal
        )
        self._install_excepthook()
        self.set_accels_for_action("win.new-tab", ["<Control>t"])
        self.set_accels_for_action("win.close-tab", ["<Control>w"])
        self.set_accels_for_action("win.focus-filter", ["<Control>f"])
        self.set_accels_for_action("win.bookmark-add", ["<Control>b"])
        self.set_accels_for_action("win.reload", ["<Control>r"])
        self.connect("startup", self._on_startup)
        self.connect("activate", self._on_activate)

    def _install_excepthook(self) -> None:
        """Record an uncaught callback error before the default handler prints it.

        PyGObject routes exceptions from GLib/GTK callbacks through
        ``sys.excepthook``; without this hook the only trace is stderr, which a
        desktop launch usually loses.
        """
        previous = sys.excepthook
        journal = self._journal

        def hook(
            exc_type: type[BaseException],
            exc: BaseException,
            tb: TracebackType | None,
        ) -> None:
            detail = "".join(traceback.format_exception(exc_type, exc, tb))
            journal.record(Level.ERROR, "app", "Внутренняя ошибка", detail)
            previous(exc_type, exc, tb)

        sys.excepthook = hook

    def _on_startup(self, _application: Gtk.Application) -> None:
        # Desktop settings are readable only now, and every later px()/CSS
        # metric derives from the scale resolved here.
        size.configure()

        css = resources.files("volna").joinpath("theme.css").read_text(encoding="utf-8")
        provider = Gtk.CssProvider()
        try:
            provider.load_from_string(css)
        except AttributeError:  # GTK < 4.12
            provider.load_from_data(css.encode("utf-8"))

        # The stylesheet is the compact grid in em; this provider sets the root
        # font size the grid scales against. Added after the theme so it wins.
        # size.root_font_css() covers every surface root (window and popover):
        # a popover is its own surface and does not inherit the window's font.
        root = Gtk.CssProvider()
        root.load_from_string(size.root_font_css())

        display = Gdk.Display.get_default()
        if display is not None:
            for css_provider in (provider, root):
                Gtk.StyleContext.add_provider_for_display(
                    display,
                    css_provider,
                    Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
                )
            # The palette goes last: a later provider wins a @define-color name.
            self._theme_manager.install(display, self._initial_theme)
        else:
            self._theme_manager.apply(self._initial_theme)

    def _on_activate(self, _application: Gtk.Application) -> None:
        from .window import MainWindow

        self.window = MainWindow(
            application=self,
            start_path=self._startup_path,
            initial_settings=self._initial_settings,
            initial_columns=self._initial_columns,
            initial_panels=self._initial_panels,
            initial_places=self._initial_places,
            initial_theme=self._initial_theme,
            initial_file_icons=self._initial_file_icons,
            initial_folder_icons=self._initial_folder_icons,
            initial_low_space_gib=self._initial_low_space_gib,
            initial_startup_directory=self._startup_directory,
            theme_manager=self._theme_manager,
            settings_store=self._settings_store,
            startup_issues=self._startup_issues,
            preset_store=self._preset_store,
            bookmark_store=self._bookmark_store,
            journal=self._journal,
            trash_probe=has_trash_items,
            thumbnails=self._thumbnails,
            watch_factory=create_watcher,
        )
        self.window.present()
        if self.screenshot:
            GLib.timeout_add(700, self._capture)

    def _capture(self) -> bool:
        window = self.window
        if window is None or self.screenshot is None:
            return False

        content = window.get_child()
        width = content.get_width()
        height = content.get_height()
        paintable = Gtk.WidgetPaintable.new(content)
        snapshot = Gtk.Snapshot.new()
        paintable.snapshot(snapshot, width, height)
        node = snapshot.to_node()
        renderer = window.get_native().get_renderer()
        viewport = Graphene.Rect().init(0, 0, width, height)
        texture = renderer.render_texture(node, viewport)
        texture.save_to_png(str(Path(self.screenshot).expanduser()))
        self.quit()
        return False


def main(argv: list[str] | None = None) -> int:
    major = Gtk.get_major_version()
    minor = Gtk.get_minor_version()
    if not gtk_version_supported(major, minor):
        micro = Gtk.get_micro_version()
        raise SystemExit(
            f"volna requires GTK >= {gtk_requirement()}, found {major}.{minor}.{micro}"
        )

    args = list(sys.argv if argv is None else argv)
    screenshot = None
    if "--screenshot" in args:
        index = args.index("--screenshot")
        if index + 1 >= len(args):
            raise SystemExit("--screenshot requires a path")
        screenshot = args[index + 1]
        del args[index : index + 2]
    application = VolnaApplication(screenshot=screenshot)
    return application.run(args)
