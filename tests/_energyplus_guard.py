"""Check that a test run has the EnergyPlus it was promised (see ``tests/conftest.py``)."""

from __future__ import annotations

import re
from collections.abc import Callable

from idfkit.exceptions import EnergyPlusNotFoundError
from idfkit.simulation.config import EnergyPlusConfig

ENV_VAR = "IDFKIT_TEST_ENERGYPLUS_VERSION"
_VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)")


def energyplus_requirement_error(required: str | None, find: Callable[[], EnergyPlusConfig]) -> str | None:
    """Why the run cannot go ahead with the EnergyPlus *required*, or ``None`` when it can.

    *required* is the value of ``IDFKIT_TEST_ENERGYPLUS_VERSION``: unset or empty asks for nothing,
    so a local run without EnergyPlus still skips its integration tests. Set to ``X.Y.Z``, the run
    must find exactly that release, or every integration test would skip and the run would pass.
    """
    if not required:
        return None
    match = _VERSION.fullmatch(required)
    if match is None:
        return f"{ENV_VAR}={required!r} is not an EnergyPlus release of the form X.Y.Z"
    wanted = (int(match[1]), int(match[2]), int(match[3]))
    try:
        found = find().version
    except EnergyPlusNotFoundError as exc:
        return f"{ENV_VAR}={required} asks for EnergyPlus {required}, and none was found: {exc}"
    if found != wanted:
        version = ".".join(map(str, found))
        return f"{ENV_VAR}={required} asks for EnergyPlus {required}, but EnergyPlus {version} was found"
    return None
