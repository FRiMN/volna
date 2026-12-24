"""XDG paths for the user's settings file.

Kept free of GTK and of the display layer: the language preference must be
read from the same file before the interface modules are imported.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class SettingsPaths:
    directory: Path
    file: Path

    @classmethod
    def default(cls, environ: Mapping[str, str] | None = None) -> SettingsPaths | None:
        """Resolve XDG paths; ``None`` when neither config dir nor home exists."""
        env = os.environ if environ is None else environ
        base = env.get("XDG_CONFIG_HOME")
        if base:
            directory = Path(base) / "volna"
        else:
            home = env.get("HOME")
            if not home:
                return None
            directory = Path(home) / ".config" / "volna"

        return cls(directory=directory, file=directory / "settings.json")
