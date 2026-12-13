"""Network left-panel section: GVfs discovery, mount handling and the renderer.

``read_network`` combines three blocking sources (``/proc/mounts`` through
:mod:`volna.devices`, the GVfs volume monitor and ``network:///``); the tests
pin the ordering, deduplication and error rules with the sources replaced, so
they do not depend on a session bus or a real network. The widget tests build
the panel under the private Xvfb display.

The ``volna`` imports are lazy for the same reason as in ``test_devices``:
Gtk must not be imported before the ``gtk_display`` fixture starts.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("gi")


# -- discovery: sources combined, sorted and deduplicated --------------------


def _place(
    uri: str, label: str, *, detail: str = "", path: Path | None = None
) -> object:
    from volna.network import NetworkPlace

    return NetworkPlace(uri=uri, label=label, detail=detail, path=path)


def _read_network() -> object:
    from volna.network import read_network

    return read_network()


def _install_sources(
    monkeypatch: pytest.MonkeyPatch,
    *,
    mounts: list[object] | None = None,
    volume: list[object] | None = None,
    gvfs: list[object] | None = None,
    mounts_error: Exception | None = None,
    gvfs_error: Exception | None = None,
) -> None:
    import volna.network.model as network

    def read_mounts() -> list[object]:
        if mounts_error is not None:
            raise mounts_error
        return mounts or []

    def read_volume() -> list[object]:
        return volume or []

    def read_gvfs() -> list[object]:
        if gvfs_error is not None:
            raise gvfs_error
        return gvfs or []

    monkeypatch.setattr(network, "_read_mounts", read_mounts)
    monkeypatch.setattr(network, "volume_places", read_volume)
    monkeypatch.setattr(network, "_read_gvfs", read_gvfs)


def test_read_network_puts_mounted_places_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_sources(
        monkeypatch,
        mounts=[_place("file:///mnt/nas", "nas", path=Path("/mnt/nas"))],
        gvfs=[_place("smb://zeta/", "zeta"), _place("smb://alpha/", "alpha")],
    )

    view = _read_network()

    assert [place.label for place in view.places] == ["nas", "alpha", "zeta"]
    assert view.error == ""


def test_read_network_uses_the_volume_mounts_read_on_the_ui_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import volna.network.model as network

    monkeypatch.setattr(
        network,
        "volume_places",
        lambda: pytest.fail("the worker must not read GVolumeMonitor"),
    )
    monkeypatch.setattr(network, "_read_mounts", lambda: [])
    monkeypatch.setattr(network, "_read_gvfs", lambda: [])
    volume = [_place("smb://nas/share", "share", path=Path("/run/gvfs/share"))]

    view = network.read_network(volume)

    assert view.places == tuple(volume)


def test_read_network_dedupes_a_mount_reported_by_both_sources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    place = _place("file:///mnt/nas", "nas", path=Path("/mnt/nas"))
    _install_sources(monkeypatch, mounts=[place], volume=[place])

    view = _read_network()

    assert [entry.label for entry in view.places] == ["nas"]


def test_read_network_keeps_mounts_when_gvfs_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_sources(
        monkeypatch,
        mounts=[_place("file:///mnt/nas", "nas", path=Path("/mnt/nas"))],
        gvfs_error=OSError("gvfs is not installed"),
    )

    view = _read_network()

    assert [place.label for place in view.places] == ["nas"]
    assert "gvfs is not installed" in view.error


def test_read_network_reports_an_error_when_every_source_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_sources(
        monkeypatch,
        mounts_error=OSError("no /proc/mounts"),
        gvfs_error=OSError("no gvfs"),
    )

    view = _read_network()

    assert view.places == ()
    assert "no /proc/mounts" in view.error
    assert "no gvfs" in view.error


def test_arrange_prefers_a_mounted_place_over_the_same_uri(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from volna.network.model import _arrange

    mounted = _place("smb://host/share", "share", path=Path("/run/gvfs/share"))
    discovered = _place("smb://host/share", "share (File Sharing)")

    assert _arrange([discovered, mounted]) == [mounted]


def test_scheme_detail_names_the_protocol() -> None:
    from volna.network.model import _scheme_detail

    assert _scheme_detail("smb://host/share") == "SMB"
    assert _scheme_detail("sftp://host/") == "SFTP"
    assert _scheme_detail("dns-sd://local/") == "DNS-SD"
    assert _scheme_detail("http://example.org/") == ""


def test_read_mounts_builds_a_mounted_place(monkeypatch: pytest.MonkeyPatch) -> None:
    import volna.network.model as network
    from volna.devices import Mount

    monkeypatch.setattr(
        network,
        "network_mounts",
        lambda: [Mount("//server/share", "/mnt/nas", "cifs", False)],
    )

    places = network._read_mounts()

    assert len(places) == 1
    assert places[0].uri == Path("/mnt/nas").as_uri()
    assert places[0].label == "nas"
    assert places[0].detail == "Подключено"
    assert places[0].path == Path("/mnt/nas")
    assert places[0].source == "//server/share"
    assert places[0].mounted is True


def test_read_gvfs_maps_target_uris_and_skips_empty_ones(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import volna.network.model as network

    infos = [
        _info("nas (File Sharing)", "smb://nas.local:445/"),
        _info("dead entry", ""),
        _info("web page", "http://example.org/"),
        _info("", "sftp://server/"),
    ]
    enumerator = _Enumerator(infos)
    file = SimpleNamespace(enumerate_children=lambda *_args: enumerator)
    fake_gio = SimpleNamespace(
        File=SimpleNamespace(new_for_uri=lambda _uri: file),
        FileQueryInfoFlags=SimpleNamespace(NONE=0),
        FILE_ATTRIBUTE_STANDARD_TARGET_URI="standard::target-uri",
    )
    monkeypatch.setattr(network, "Gio", fake_gio)

    places = network._read_gvfs()

    assert [(place.label, place.uri, place.detail) for place in places] == [
        ("nas (File Sharing)", "smb://nas.local:445/", "SMB"),
        ("sftp://server/", "sftp://server/", "SFTP"),
    ]
    assert enumerator.closed is True


def test_read_remote_mounts_skips_local_mounts() -> None:
    from volna.network.model import _read_remote_mounts

    remote = _mount("share on nas", "smb://nas/share", None)
    local = _mount("home", "file:///home", "/home")
    monitor = SimpleNamespace(get_mounts=lambda: [local, remote])

    places = list(_read_remote_mounts(monitor))

    assert [place.uri for place in places] == ["smb://nas/share"]
    assert places[0].detail == "Подключено"
    assert places[0].path is None


# -- mounting: the request and the local root path ---------------------------


def test_mount_place_starts_the_volume_mount(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import volna.network.model as network

    calls: list[object] = []

    class File:
        def mount_enclosing_volume(self, *args: object) -> None:
            calls.append(args)

    file = File()
    monkeypatch.setattr(
        network,
        "Gio",
        SimpleNamespace(
            File=SimpleNamespace(new_for_uri=lambda _uri: file),
            MountMountFlags=SimpleNamespace(NONE=0),
        ),
    )

    operation = object()
    network.mount_place(_place("smb://nas/", "nas"), operation, lambda _p, _e: None)

    # (flags, operation, cancellable, callback, place, on_done)
    assert calls[0][0] == 0
    assert calls[0][1] is operation
    assert calls[0][3] is network._mounted


def test_mounted_reports_the_gvfs_fuse_path() -> None:
    from volna.network.model import _mounted

    root = "/run/user/1000/gvfs/smb:server=nas/share"
    file = SimpleNamespace(
        mount_enclosing_volume_finish=lambda _result: None,
        find_enclosing_mount=lambda _cancellable: SimpleNamespace(
            get_root=lambda: SimpleNamespace(get_path=lambda: root)
        ),
    )
    done: list[tuple[Path | None, str]] = []

    _mounted(
        file,
        None,
        _place("smb://nas/share", "share"),
        lambda path, error: done.append((path, error)),
    )  # type: ignore[arg-type]

    assert done == [(Path(root), "")]


def test_mounted_explains_a_missing_gvfs_fuse(monkeypatch: pytest.MonkeyPatch) -> None:
    from volna.network.model import _mounted

    file = SimpleNamespace(
        mount_enclosing_volume_finish=lambda _result: None,
        find_enclosing_mount=lambda _cancellable: SimpleNamespace(
            get_root=lambda: SimpleNamespace(get_path=lambda: None)
        ),
    )
    done: list[tuple[Path | None, str]] = []

    _mounted(
        file,
        None,
        _place("smb://nas/share", "share"),
        lambda path, error: done.append((path, error)),
    )  # type: ignore[arg-type]

    assert done[0][0] is None
    assert "gvfs-fuse" in done[0][1]


def _gio_error(code: object, message: str):
    from gi.repository import Gio, GLib

    return GLib.Error.new_literal(Gio.io_error_quark(), message, int(code))


def test_a_cancelled_credential_dialog_is_not_an_error() -> None:
    from gi.repository import Gio

    from volna.network.model import _mounted

    error = _gio_error(Gio.IOErrorEnum.CANCELLED, "cancelled")

    def finish(_result: object) -> None:
        raise error

    file = SimpleNamespace(mount_enclosing_volume_finish=finish)
    done: list[tuple[Path | None, str]] = []

    _mounted(
        file,
        None,
        _place("smb://nas/share", "share"),
        lambda path, reason: done.append((path, reason)),
    )  # type: ignore[arg-type]

    assert done == [(None, "Подключение отменено")]


def test_a_failed_mount_names_the_server_and_the_reason() -> None:
    from gi.repository import Gio

    from volna.network.model import _mounted

    error = _gio_error(Gio.IOErrorEnum.FAILED, "no route to host")

    def finish(_result: object) -> None:
        raise error

    file = SimpleNamespace(mount_enclosing_volume_finish=finish)
    done: list[tuple[Path | None, str]] = []

    _mounted(
        file,
        None,
        _place("smb://nas/share", "share"),
        lambda path, reason: done.append((path, reason)),
    )  # type: ignore[arg-type]

    assert done[0][0] is None
    assert "Не удалось подключить «share»" in done[0][1]
    assert "no route to host" in done[0][1]


# -- panel: the renderer -----------------------------------------------------


def _walk(widget: object) -> Iterator[object]:
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from _walk(child)
        child = child.get_next_sibling()


def _by_class(root: object, name: str) -> list[object]:
    return [widget for widget in _walk(root) if widget.has_css_class(name)]


def _texts(root: object, name: str) -> list[str]:
    return [label.get_text() for label in _by_class(root, name)]


def _panel(on_select) -> object:
    from volna.network.panel import NetworkPanel

    return NetworkPanel(on_select)


def _view(places: list[object], error: str = "") -> object:
    from volna.network import NetworkView

    return NetworkView(places=tuple(places), error=error)


def test_network_panel_renders_a_row_per_place(gtk_display) -> None:
    panel = _panel(lambda _place: None)
    panel.show(
        _view(
            [
                _place(
                    "file:///mnt/nas", "nas", detail="Подключено", path=Path("/mnt/nas")
                ),
                _place("smb://zeta/", "zeta", detail="SMB"),
            ]
        )
    )

    assert len(_by_class(panel.widget, "volna-network-row")) == 2
    assert _texts(panel.widget, "volna-network-name") == ["nas", "zeta"]
    assert _texts(panel.widget, "volna-network-detail") == ["Подключено", "SMB"]


def test_network_panel_click_reports_the_place(gtk_display) -> None:
    import volna.network.model as network

    calls: list[network.NetworkPlace] = []
    place = _place("smb://nas/", "nas")
    panel = _panel(calls.append)
    panel.show(_view([place]))

    _by_class(panel.widget, "volna-network-row")[0].emit("clicked")

    assert calls == [place]


def test_network_panel_tooltip_says_what_a_click_does(gtk_display) -> None:
    panel = _panel(lambda _place: None)
    panel.show(
        _view(
            [
                _place("smb://nas/", "nas"),
                _place("file:///mnt/nas", "nas", path=Path("/mnt/nas")),
            ]
        )
    )

    rows = _by_class(panel.widget, "volna-network-row")

    assert "smb://nas/" in rows[0].get_tooltip_markup()
    assert "Нажмите, чтобы подключить" in rows[0].get_tooltip_markup()
    assert "Точка подключения: /mnt/nas" in rows[1].get_tooltip_markup()
    assert "Нажмите, чтобы открыть" in rows[1].get_tooltip_markup()


def test_network_panel_explains_a_discovery_error(gtk_display) -> None:
    panel = _panel(lambda _place: None)
    panel.show(_view([], error="gvfs-backends не установлены"))

    assert _texts(panel.widget, "volna-network-empty-title") == ["Сеть недоступна"]
    assert _texts(panel.widget, "volna-network-empty-hint") == [
        "gvfs-backends не установлены"
    ]


def test_network_panel_empty_state_is_not_an_error(gtk_display) -> None:
    panel = _panel(lambda _place: None)
    panel.show(_view([]))

    assert _texts(panel.widget, "volna-network-empty-title") == ["Серверы не найдены"]
    assert _by_class(panel.widget, "volna-network-row") == []


def test_network_panel_loading_message(gtk_display) -> None:
    panel = _panel(lambda _place: None)
    panel.show_loading()

    assert _texts(panel.widget, "volna-network-empty-title") == ["Поиск в сети…"]


def test_network_panel_update_rebuilds_the_rows(gtk_display) -> None:
    panel = _panel(lambda _place: None)
    panel.show(_view([_place("smb://a/", "a")]))
    panel.show(_view([_place("smb://b/", "b"), _place("smb://c/", "c")]))

    assert _texts(panel.widget, "volna-network-name") == ["b", "c"]


# -- fakes -------------------------------------------------------------------


def _info(label: str, target: str) -> SimpleNamespace:
    return SimpleNamespace(
        get_display_name=lambda: label,
        get_name=lambda: label,
        get_attribute_string=lambda name: (
            target if name == "standard::target-uri" else None
        ),
    )


class _Enumerator:
    def __init__(self, infos: list[object]) -> None:
        self._infos = infos
        self.closed = False

    def next_file(self, _cancellable: object) -> object | None:
        return self._infos.pop(0) if self._infos else None

    def close(self, _cancellable: object) -> None:
        self.closed = True


def _mount(name: str, uri: str, path: str | None) -> SimpleNamespace:
    root = SimpleNamespace(get_uri=lambda: uri, get_path=lambda: path)
    return SimpleNamespace(get_name=lambda: name, get_root=lambda: root)
