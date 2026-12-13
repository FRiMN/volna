"""Network locations: mounted shares and GVfs-discovered servers.

The GTK panel and the left-panel section live in :mod:`volna.network.panel`
and :mod:`volna.network.section`; they are not imported here, so discovery
stays usable without GTK.
"""

from .model import NetworkPlace, NetworkView, mount_place, read_network, volume_places

__all__ = [
    "NetworkPlace",
    "NetworkView",
    "mount_place",
    "read_network",
    "volume_places",
]
