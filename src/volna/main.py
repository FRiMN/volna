"""Application entry point for Volna."""

from __future__ import annotations

import sys
import traceback
from importlib import resources
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING

import gi

from .i18n import _, configure_from_settings

# The saved language preference must be applied before the UI modules are
# imported: they build their module-level labels at import time.
configure_from_settings()

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Graphene", "1.0")

from gi.repository import Gdk, GLib, Graphene, Gtk  # noqa: E402

from . import size  # noqa: E402
from .app_info import APP_ID, app_version  # noqa: E402
from .appearance import ThemeManager  # noqa: E402
from .bookmarks import create_bookmark_store  # noqa: E402
from .display import (  # noqa: E402
    SettingsPaths,
    ViewSettings,
    create_folder_presets_store,
    create_preset_store,
    create_store,
)
from .glyph import ICONS_DIR  # noqa: E402
from .journal import Journal, Level, create_journal_store  # noqa: E402
from .requirements import gtk_requirement, gtk_version_supported  # noqa: E402
from .startup import startup_path as resolve_startup_path  # noqa: E402
from .thumbnails import ThumbnailCache, Thumbnailer, cache_root  # noqa: E402
from .trash.scan import has_trash_items  # noqa: E402
from .watching import create_watcher  # noqa: E402

if TYPE_CHECKING:
    from .window import MainWindow


class VolnaApplication(Gtk.Application):
    def __init__(self, *, screenshot: str | None = None) -> None:
        super().__init__(application_id=APP_ID)
        self.screenshot = screenshot
        self.window: MainWindow | None = None

        self._settings_store = create_store(SettingsPaths.default())
        document = self._settings_store.load()
        self._theme_manager = ThemeManager()
        self._preset_store = create_preset_store(SettingsPaths.default())
        self._folder_presets_store = create_folder_presets_store(
            SettingsPaths.default()
        )
        self._bookmark_store = create_bookmark_store(SettingsPaths.default())
        self._journal = Journal(create_journal_store())
        # Previews: the shared freedesktop cache is read and written, the
        # generation runs on the thumbnailer's own workers, and a failed
        # generation reaches the journal (design/decisions/view/thumbnails.md).
        self._thumbnails = Thumbnailer(
            ThumbnailCache(cache_root()), journal=self._journal
        )

        # One snapshot from one read of the file: what the window opens with.
        # Resolving the startup path stays here, with the file's own rules
        # (product/startup-directory.md).
        from .window import WindowServices, WindowSnapshot

        self._window_snapshot = WindowSnapshot(
            start_path=resolve_startup_path(
                document.startup_directory, document.last_directory
            ),
            view=document.view or ViewSettings(),
            columns=document.columns,
            panels=document.panels,
            places_state=document.places,
            theme=document.theme,
            file_icons=document.file_icons,
            folder_icons=document.folder_icons,
            low_space_gib=document.low_space_gib,
            folder_size_enabled=document.folder_size_enabled,
            folder_size_depth=document.folder_size_depth,
            startup_directory=document.startup_directory,
            language=document.language,
            window=document.window,
            issues=document.issues,
        )
        self._window_services = WindowServices(
            settings_store=self._settings_store,
            preset_store=self._preset_store,
            folder_presets_store=self._folder_presets_store,
            bookmark_store=self._bookmark_store,
            journal=self._journal,
            theme_manager=self._theme_manager,
            thumbnails=self._thumbnails,
            watch_factory=create_watcher,
            trash_probe=has_trash_items,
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
            journal.record(Level.ERROR, "app", _("Internal error"), detail)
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
            Gtk.IconTheme.get_for_display(display).add_search_path(str(ICONS_DIR))
            Gtk.Window.set_default_icon_name(APP_ID)
            for css_provider in (provider, root):
                Gtk.StyleContext.add_provider_for_display(
                    display,
                    css_provider,
                    Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
                )
            # The palette goes last: a later provider wins a @define-color name.
            self._theme_manager.install(display, self._window_snapshot.theme)
        else:
            self._theme_manager.apply(self._window_snapshot.theme)

    def _on_activate(self, _application: Gtk.Application) -> None:
        from .window import MainWindow

        self.window = MainWindow(
            application=self,
            snapshot=self._window_snapshot,
            services=self._window_services,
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
    args = list(sys.argv if argv is None else argv)

    # The version is a release check (RELEASING.md §5 step 10, §7): it has to
    # answer where a GUI cannot run, so it is handled before the GTK version
    # gate and before any window exists.
    if "--version" in args:
        print(app_version())
        return 0

    major = Gtk.get_major_version()
    minor = Gtk.get_minor_version()
    if not gtk_version_supported(major, minor):
        micro = Gtk.get_micro_version()
        raise SystemExit(
            f"volna requires GTK >= {gtk_requirement()}, found {major}.{minor}.{micro}"
        )

    screenshot = None
    if "--screenshot" in args:
        index = args.index("--screenshot")
        if index + 1 >= len(args):
            raise SystemExit("--screenshot requires a path")
        screenshot = args[index + 1]
        del args[index : index + 2]
    application = VolnaApplication(screenshot=screenshot)
    return application.run(args)
