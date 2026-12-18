"""Where a warning raised inside idfkit should point: the user's code, not idfkit's."""

from __future__ import annotations

import inspect
import os
from pathlib import Path

_PACKAGE = str(Path(__file__).resolve().parent)

#: What every path inside the package starts with. The separator keeps a sibling directory whose
#: name merely starts like the package's (``idfkit_mcp``) outside it.
_PACKAGE_PREFIX = os.path.join(_PACKAGE, "")


def first_caller_outside_idfkit() -> int:
    """The ``stacklevel`` of the first frame outside the idfkit package, for a warning's location.

    A public function often reaches the code that warns through several others (``model.save()``
    reaches ``save_idf()`` through the compatibility layer, ``create_block()`` reaches the zoning
    splitter through ``ZonedBlock.build()``), so a fixed level would point the warning into idfkit
    for one route or another.  Pass the result straight to ``warnings.warn(..., stacklevel=...)``.
    """
    frame = inspect.currentframe()
    level = 0
    while frame is not None and str(Path(frame.f_code.co_filename).resolve()).startswith(_PACKAGE_PREFIX):
        frame = frame.f_back
        level += 1
    # Counting this helper's own frame makes up for the caller of warnings.warn being level 1.
    return max(level, 1)
