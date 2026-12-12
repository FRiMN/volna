"""Rows for the optional «Места» groups: bookmarks, volumes and network mounts.

The groups are copies of data the rail sections already show, rendered as
single-line place rows. Mapping happens here, away from GTK, so the rules can
be tested without a display; the section hands the result to the panel.

Network discovery (`network:///`, DNS-SD/WS-Discovery) deliberately stays in
the «Сеть» section: enumerating it blocks on D-Bus, while the panel is built in
the UI thread. The «Места» group lists only locations that already have a
local mount point and can be opened right away
(design/decisions/panels/places.md).
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from pathlib import Path

from .bookmarks import Bookmark
from .devices import network_mounts, read_devices
from .network import volume_places
from .places import Place
from .views.format import format_size

_LOG = logging.getLogger("volna.places_rows")


def bookmark_rows(bookmarks: Iterable[Bookmark]) -> tuple[Place, ...]:
    """One row per saved bookmark, in the order the user added them."""
    return tuple(
        Place(f"bookmark:{bookmark.path}", bookmark.label, bookmark.path, "folder")
        for bookmark in bookmarks
    )


def device_rows() -> tuple[Place, ...]:
    """One row per mounted volume, with free space in the tooltip."""
    return tuple(
        Place(
            f"device:{device.path}",
            device.label,
            device.path,
            "drive",
            summary=(
                f"{device.path} · свободно {format_size(device.free)} "
                f"из {format_size(device.total)}"
            ),
        )
        for device in read_devices().entries
    )


def network_rows() -> tuple[Place, ...]:
    """Connected network locations: system mounts and mounted GVfs shares.

    A discovered-but-unmounted server has no local path yet, so it is not a
    place row; mounting it with the credential dialog belongs to «Сеть».
    """
    rows: list[Place] = []
    seen: set[Path] = set()

    for mount in network_mounts():
        path = Path(mount.point)
        if path in seen:
            continue
        seen.add(path)
        rows.append(
            Place(
                f"network:{path}",
                path.name or mount.point,
                path,
                "network",
                summary=f"{mount.point} · {mount.fstype or 'Подключено'}",
            )
        )

    try:
        gvfs = volume_places()
    except Exception:  # a broken volume monitor must not break the group
        _LOG.exception("reading GVfs mounts for «Места» failed")
        gvfs = []

    for place in gvfs:
        mount_path = place.path
        if mount_path is None or mount_path in seen:
            continue
        seen.add(mount_path)
        detail = f" · {place.detail}" if place.detail else ""
        rows.append(
            Place(
                f"network:{place.uri}",
                place.label,
                mount_path,
                "network",
                summary=f"{place.uri}{detail}",
            )
        )

    return tuple(rows)
