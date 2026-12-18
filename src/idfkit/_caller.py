"""Where a warning raised inside idfkit should point: the user's code, not idfkit's."""

from __future__ import annotations

import inspect
from pathlib import Path

_PACKAGE = str(Path(__file__).resolve().parent)


def first_caller_outside_idfkit() -> int:
    """The ``stacklevel`` of the first frame outside the idfkit package, for a warning's location.

    A public function often reaches the code that warns through several others (``model.save()``
    reaches ``save_idf()`` through the compatibility layer, ``create_block()`` reaches the zoning
    splitter through ``ZonedBlock.build()``), so a fixed level would point the warning into idfkit
    for one route or another.  Pass the result straight to ``warnings.warn(..., stacklevel=...)``.
    """
    frame = inspect.currentframe()
    level = 0
    while frame is not None and str(Path(frame.f_code.co_filename).resolve()).startswith(_PACKAGE):
        frame = frame.f_back
        level += 1
    # Counting this helper's own frame makes up for the caller of warnings.warn being level 1.
    return max(level, 1)
