"""Pixel geometry for previews: fitting an image into a box.

Kept apart from the folder face: the image renderer uses it to ask a decoder
for a bounded size, while the face draws cards with the same rule at snapshot
time.
"""

from __future__ import annotations


def fit(
    width: int, height: int, target_width: int, target_height: int
) -> tuple[int, int]:
    """``width`` x ``height`` scaled into a box, aspect preserved."""
    if width <= 0 or height <= 0:
        return max(1, target_width), max(1, target_height)

    if width <= target_width and height <= target_height:
        return width, height

    scale = min(target_width / width, target_height / height)
    return max(1, round(width * scale)), max(1, round(height * scale))
