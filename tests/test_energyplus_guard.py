"""The guard that stops an integration run when the EnergyPlus it was promised is not there.

CI sets ``IDFKIT_TEST_ENERGYPLUS_VERSION`` in each EnergyPlus job. Without the guard, a broken
install would make every integration test skip itself, and the job would pass having tested
nothing.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from _energyplus_guard import energyplus_requirement_error

from idfkit.exceptions import EnergyPlusNotFoundError
from idfkit.simulation.config import EnergyPlusConfig


def _found(version: tuple[int, int, int]) -> EnergyPlusConfig:
    root = Path("/opt/EnergyPlus")
    return EnergyPlusConfig(
        executable=root / "energyplus", version=version, install_dir=root, idd_path=root / "Energy+.idd"
    )


def _not_found() -> EnergyPlusConfig:
    raise EnergyPlusNotFoundError(["/opt/EnergyPlus"])


@pytest.mark.parametrize("required", [None, ""])
def test_no_requirement_never_looks_for_energyplus(required: str | None) -> None:
    def find() -> EnergyPlusConfig:
        msg = "must not be called"
        raise AssertionError(msg)

    assert energyplus_requirement_error(required, find) is None


def test_the_required_version_found_passes() -> None:
    assert energyplus_requirement_error("9.2.0", lambda: _found((9, 2, 0))) is None


def test_no_energyplus_found_is_an_error_naming_the_version() -> None:
    error = energyplus_requirement_error("9.2.0", _not_found)
    assert error is not None
    assert "9.2.0" in error
    assert "IDFKIT_TEST_ENERGYPLUS_VERSION" in error


def test_another_version_found_is_an_error_naming_both() -> None:
    error = energyplus_requirement_error("9.2.0", lambda: _found((24, 1, 0)))
    assert error is not None
    assert "9.2.0" in error
    assert "24.1.0" in error


@pytest.mark.parametrize("required", ["9.2", "latest", "9.2.0.1"])
def test_a_malformed_requirement_is_an_error(required: str) -> None:
    error = energyplus_requirement_error(required, lambda: _found((9, 2, 0)))
    assert error is not None
    assert "X.Y.Z" in error
