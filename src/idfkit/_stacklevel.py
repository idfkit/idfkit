"""Where a warning raised deep inside idfkit should point: at the caller's code, not at idfkit."""

from __future__ import annotations

import inspect
from pathlib import Path

__all__ = ["first_caller_outside_idfkit"]

_PACKAGE = str(Path(__file__).resolve().parent)


def first_caller_outside_idfkit() -> int:
    """The ``stacklevel`` of the first frame outside the idfkit package, for a warning's location.

    One finding is reached through several public entry points (``load_idf``, ``parse_idf``,
    ``get_schema``), so a fixed level would point the warning into idfkit for some of them.
    """
    frame = inspect.currentframe()
    level = 0
    while frame is not None and str(Path(frame.f_code.co_filename).resolve()).startswith(_PACKAGE):
        frame = frame.f_back
        level += 1
    # Counting this helper's own frame makes up for the caller of warnings.warn being level 1.
    return max(level, 1)
