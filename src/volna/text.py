"""Text helpers for one-line surfaces: log records, the journal, tooltips.

A file name may contain CR/LF or other control characters. Text logs are
line-oriented, so an unescaped name would forge a log entry (CWE-117); the
journal stores JSON where the same newline would break a line. Escaping at the
boundary keeps one event on one line everywhere.
"""

from __future__ import annotations

_CONTROL = str.maketrans({code: f"\\x{code:02x}" for code in (*range(0x20), 0x7F)})


def one_line(value: object) -> str:
    """``value`` with control characters escaped, so it stays one line."""
    return str(value).translate(_CONTROL)
