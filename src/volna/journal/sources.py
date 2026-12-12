"""Event sources of the journal and their user-facing names.

The file stores the stable ASCII key, so the format does not depend on the
translation; the panel turns it into a Russian label. A key without a label is
shown as is: an unknown source is better than a blank line.
"""

from __future__ import annotations

SOURCE_LABELS: dict[str, str] = {
    "app": "Волна",
    "devices": "Устройства",
    "files": "Файлы",
    "journal": "Журнал",
    "launch": "Запуск",
    "network": "Сеть",
    "preview": "Превью",
    "scan": "Каталог",
    "settings": "Настройки",
    "trash": "Корзина",
}


def source_label(source: str) -> str:
    """The row label of ``source``; unknown keys are shown unchanged."""
    return SOURCE_LABELS.get(source, source)
