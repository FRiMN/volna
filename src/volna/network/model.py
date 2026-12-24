"""Network locations: discovery for the left panel section «Сеть».

The section shows what GVfs knows about the network, in two layers:

* mounted network filesystems (CIFS/SMB, NFS, SSHFS, DavFS, …) from
  ``/proc/mounts`` — their mount point is a local path the tabs can browse;
* servers and browse locations discovered by the GVfs ``network:///`` backend
  (DNS-SD/Avahi and WS-Discovery) — they are mounted on click.

GVfs is optional at runtime: when discovery fails (no ``gvfs-backends``, a
broken session bus), the failure lands in ``error`` and the panel says so
instead of pretending the network is empty. Reading is blocking (D-Bus and the
network are slow), so the window calls :func:`read_network` off the UI thread.

Mounting lives in :func:`mount_place`: it takes the operation that will own the
credential dialog (the window passes a ``Gtk.MountOperation``) and reports the
local path of the mounted root. GVfs exposes remote mounts through gvfs-fuse
(``/run/user/<uid>/gvfs/…``); without that mount there is no local path and the
callback gets an explanation instead.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import gi

from ..i18n import _

gi.require_version("Gio", "2.0")

from gi.repository import Gio, GLib  # noqa: E402

from ..devices import network_mounts  # noqa: E402

NETWORK_URI = "network:///"

# URI schemes the section treats as remote. ``network``/``dns-sd``/``wsdd`` are
# GVfs browse locations, the rest are file protocols.
_NETWORK_SCHEMES = frozenset(
    {
        "afp",
        "dav",
        "davs",
        "dns-sd",
        "ftp",
        "ftps",
        "network",
        "nfs",
        "sftp",
        "smb",
        "ssh",
        "wsdd",
    }
)

_SCHEME_LABELS = {
    "afp": "AFP",
    "dav": "WebDAV",
    "davs": "WebDAV",
    "dns-sd": "DNS-SD",
    "ftp": "FTP",
    "ftps": "FTP",
    "network": _("Сеть"),
    "nfs": "NFS",
    "sftp": "SFTP",
    "smb": "SMB",
    "ssh": "SFTP",
    "wsdd": "WS-Discovery",
}

_ATTRIBUTES = ",".join(
    (
        Gio.FILE_ATTRIBUTE_STANDARD_DISPLAY_NAME,
        Gio.FILE_ATTRIBUTE_STANDARD_TARGET_URI,
    )
)


@dataclass(frozen=True, slots=True)
class NetworkPlace:
    """One row of the section: a mounted share or a discovered server.

    ``uri`` is what a click mounts; ``path`` is the local mount point when the
    place is already mounted. ``detail`` is the short secondary text ("SMB",
    "Подключено") shown on the right of the row.
    """

    uri: str
    label: str
    detail: str = ""
    path: Path | None = None
    source: str = ""

    @property
    def mounted(self) -> bool:
        return self.path is not None


@dataclass(frozen=True, slots=True)
class NetworkView:
    """What the section should render, plus why discovery failed, if it did.

    A machine without GVfs is not the same as a network without servers: the
    first fills ``error`` and the panel explains it; the second is an empty
    view with no error.
    """

    places: tuple[NetworkPlace, ...] = ()
    error: str = ""


def read_network(
    volume_mounts: Iterable[NetworkPlace] | None = None,
) -> NetworkView:
    """Read mounted shares and GVfs-discovered servers.

    Never raises: a failing source contributes to ``error`` and the places the
    other source found are still returned. Blocking — call it off the UI
    thread.

    ``volume_mounts`` is what :func:`volume_places` read on the UI thread: the
    volume monitor belongs to the main context, so the window reads it there
    and hands the result to the worker. Tests and other callers may omit it;
    then it is read here.
    """
    places: list[NetworkPlace] = []
    errors: list[str] = []

    sources: tuple[Callable[[], list[NetworkPlace]], ...]
    if volume_mounts is not None:
        places.extend(volume_mounts)
        sources = (_read_mounts, _read_gvfs)
    else:
        sources = (_read_mounts, volume_places, _read_gvfs)

    for source in sources:
        try:
            places.extend(source())
        except (GLib.Error, OSError, ValueError) as exc:
            errors.append(_message(exc))

    return NetworkView(places=tuple(_arrange(places)), error="; ".join(errors))


def mount_place(
    place: NetworkPlace,
    operation: Gio.MountOperation,
    on_done: Callable[[Path | None, str], None],
) -> None:
    """Mount ``place`` and report the local root path (or why there is none).

    ``on_done`` runs on the main context of ``operation``. The callback gets
    ``(path, "")`` on success and ``(None, message)`` otherwise. Cancelling the
    credential dialog is reported as «Подключение отменено», not as an error
    the user should debug.
    """
    file = Gio.File.new_for_uri(place.uri)
    file.mount_enclosing_volume(
        Gio.MountMountFlags.NONE, operation, None, _mounted, place, on_done
    )


def _mounted(
    file: Gio.File,
    result: Gio.AsyncResult,
    place: NetworkPlace,
    on_done: Callable[[Path | None, str], None],
) -> None:
    try:
        file.mount_enclosing_volume_finish(result)
    except GLib.Error as exc:
        # ``matches`` wants the error domain as a GQuark: the enum type never
        # equals it, so cancellation used to read as a mount failure.
        if exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED):
            on_done(None, _("Подключение отменено"))
        else:
            on_done(
                None,
                _("Не удалось подключить «%(label)s»: %(reason)s")
                % {"label": place.label, "reason": _message(exc)},
            )
        return

    try:
        mount = file.find_enclosing_mount(None)
    except GLib.Error as exc:
        on_done(
            None,
            _("Не удалось подключить «%(label)s»: %(reason)s")
            % {"label": place.label, "reason": _message(exc)},
        )
        return

    root = mount.get_root() if mount is not None else None
    path = root.get_path() if root is not None else None
    if path is None:
        on_done(
            None,
            _(
                "Сетевое расположение подключено, но локального пути нет: "
                "установите gvfs-fuse"
            ),
        )
        return

    on_done(Path(path), "")


def _read_mounts() -> list[NetworkPlace]:
    """Network filesystems already mounted by the system, keyed by mount point."""
    places: list[NetworkPlace] = []
    for mount in network_mounts():
        path = Path(mount.point)
        places.append(
            NetworkPlace(
                uri=path.as_uri(),
                label=path.name or mount.point,
                detail=_("Подключено"),
                path=path,
                source=mount.device,
            )
        )

    return places


def volume_places() -> list[NetworkPlace]:
    """Mounted GVfs locations; read it on the UI thread (main-context object)."""
    return list(_read_remote_mounts(Gio.VolumeMonitor.get()))


def _read_gvfs() -> list[NetworkPlace]:
    """Servers and browse roots the GVfs ``network:///`` backend reports.

    Each child is a shortcut: ``standard::target-uri`` names the location to
    mount (``smb://host/``, ``sftp://host/``, ``smb:///`` for the workgroup
    browser). A child without a target URI is skipped rather than shown as a
    dead row.
    """
    file = Gio.File.new_for_uri(NETWORK_URI)
    enumerator = file.enumerate_children(_ATTRIBUTES, Gio.FileQueryInfoFlags.NONE, None)
    places: list[NetworkPlace] = []
    try:
        while True:
            info = enumerator.next_file(None)
            if info is None:
                break

            uri = info.get_attribute_string(Gio.FILE_ATTRIBUTE_STANDARD_TARGET_URI)
            if not uri or _scheme(uri) not in _NETWORK_SCHEMES:
                # A network-advertised shortcut may name any scheme; only the
                # protocols this section understands are offered for mounting.
                continue

            label = info.get_display_name() or info.get_name() or uri
            places.append(
                NetworkPlace(uri=uri, label=label, detail=_scheme_detail(uri))
            )
    finally:
        enumerator.close(None)

    return places


def _read_remote_mounts(monitor: Gio.VolumeMonitor) -> Iterable[NetworkPlace]:
    """GVfs mounts (smb/sftp/…) that the volume monitor reports, not /proc."""
    for mount in monitor.get_mounts():
        root = mount.get_root()
        if root is None:
            continue

        uri = root.get_uri()
        if _scheme(uri) not in _NETWORK_SCHEMES:
            continue

        path = root.get_path()
        label = mount.get_name() or _scheme_detail(uri) or uri
        yield NetworkPlace(
            uri=uri,
            label=label,
            detail=_("Подключено"),
            path=Path(path) if path else None,
            source=uri,
        )


def _arrange(places: Iterable[NetworkPlace]) -> list[NetworkPlace]:
    """Mounted places first, then discovered ones; one row per location.

    A mounted place and a discovered server can name the same URI; the mount
    wins because it already has a path to open. Sorting before deduplication
    puts the mounted entry first and keeps the resulting order.
    """
    ordered = sorted(
        places, key=lambda place: (place.path is None, place.label.casefold())
    )
    unique: dict[str, NetworkPlace] = {}
    for place in ordered:
        unique.setdefault(place.uri, place)

    return list(unique.values())


def _scheme(uri: str) -> str:
    return urlsplit(uri).scheme.casefold()


def _scheme_detail(uri: str) -> str:
    return _SCHEME_LABELS.get(_scheme(uri), "")


def _message(exc: BaseException) -> str:
    """A human-readable reason; GError's own message is localized by GVfs."""
    text: object = getattr(exc, "message", "") or str(exc)
    return str(text)
