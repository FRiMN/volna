"""The free-space threshold: decoding the stored choice and the red rule.

Both functions are pure, so these checks run without a display; otherwise the
widget tests in ``test_devices.py`` would be their only coverage.
"""

from __future__ import annotations

import math

import pytest

from volna.display import LowSpaceThreshold, is_low_space

GIB = 1024**3


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (1, LowSpaceThreshold.ONE),
        (5, LowSpaceThreshold.FIVE),
        (10, LowSpaceThreshold.TEN),
        (100, LowSpaceThreshold.HUNDRED),
        (10.0, LowSpaceThreshold.TEN),
        (9.6, LowSpaceThreshold.TEN),
        (10.5, LowSpaceThreshold.TEN),
        (7, LowSpaceThreshold.TEN),
        (True, LowSpaceThreshold.TEN),
        (False, LowSpaceThreshold.TEN),
        ("20", LowSpaceThreshold.TEN),
        (None, LowSpaceThreshold.TEN),
        (math.nan, LowSpaceThreshold.TEN),
        (math.inf, LowSpaceThreshold.TEN),
        (-math.inf, LowSpaceThreshold.TEN),
    ],
)
def test_a_stored_threshold_decodes_or_falls_back(
    raw: object, expected: LowSpaceThreshold
) -> None:
    assert LowSpaceThreshold.from_value(raw) is expected


@pytest.mark.parametrize(
    ("free", "total", "expected"),
    [
        # «Не больше порога» includes the threshold itself.
        (10 * GIB, 100 * GIB, True),
        (10 * GIB + 1, 100 * GIB, False),
        (9 * GIB, 100 * GIB, True),
        # A volume no larger than the threshold compares against 10 % of it.
        (3 * 10**8, 4 * GIB, True),
        (1 * GIB, 4 * GIB, False),
        # Exactly at the threshold: 1 GiB of a 10 GiB volume is the 10 % line,
        # not the whole capacity, so the row can still leave the red state.
        (1 * GIB, 10 * GIB, True),
        (2 * GIB, 10 * GIB, False),
        # No capacity reports no free space either.
        (0, 0, True),
    ],
)
def test_low_space_compares_free_with_the_effective_threshold(
    free: int, total: int, expected: bool
) -> None:
    assert is_low_space(free, total, 10) is expected
