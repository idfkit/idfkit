"""Where a warning raised deep inside idfkit should point: at the caller's code, not at idfkit."""

from __future__ import annotations

import inspect
import os
from pathlib import Path

__all__ = ["first_caller_outside_idfkit"]

_PACKAGE = str(Path(__file__).resolve().parent)

#: What every path inside the package starts with. The separator keeps a sibling directory whose
#: name merely starts like the package's (``idfkit_mcp``) outside it.
_PACKAGE_PREFIX = os.path.join(_PACKAGE, "")


def first_caller_outside_idfkit() -> int:
    """The ``stacklevel`` of the first frame outside the idfkit package, for a warning's location.

    One finding is reached through several public entry points (``load_idf``, ``parse_idf``,
    ``get_schema``), so a fixed level would point the warning into idfkit for some of them.
    """
    frame = inspect.currentframe()
    level = 0
    while frame is not None and str(Path(frame.f_code.co_filename).resolve()).startswith(_PACKAGE_PREFIX):
        frame = frame.f_back
        level += 1
    # Counting this helper's own frame makes up for the caller of warnings.warn being level 1.
    return max(level, 1)
