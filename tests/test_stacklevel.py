"""Tests for ``first_caller_outside_idfkit``: a warning raised inside idfkit points at the caller's line."""

from __future__ import annotations

import warnings
from pathlib import Path

import idfkit._stacklevel as stacklevel
from idfkit._stacklevel import first_caller_outside_idfkit

_PACKAGE = Path(stacklevel.__file__).resolve().parent


def _warn_from(filename: str) -> warnings.WarningMessage:
    """Warn from idfkit code called by code compiled as *filename*; the warning recorded."""
    # The warning is raised from a frame inside idfkit's own directory, as the loaders raise it.
    inner = compile(
        "def raise_it():\n    warnings.warn('w', UserWarning, stacklevel=first_caller_outside_idfkit())\n",
        str(_PACKAGE / "_fake_inner.py"),
        "exec",
    )
    inner_ns: dict[str, object] = {"warnings": warnings, "first_caller_outside_idfkit": first_caller_outside_idfkit}
    exec(inner, inner_ns)  # noqa: S102 - code written above
    outer = compile("def call(raise_it):\n    raise_it()\n", filename, "exec")
    outer_ns: dict[str, object] = {}
    exec(outer, outer_ns)  # noqa: S102 - code written above
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        outer_ns["call"](inner_ns["raise_it"])  # type: ignore[operator]
    (found,) = caught
    return found


def test_points_at_the_first_frame_outside_idfkit(tmp_path: Path) -> None:
    caller = str(tmp_path / "user_code.py")

    found = _warn_from(caller)

    assert (found.filename, found.lineno) == (caller, 2)


def test_a_sibling_package_whose_name_starts_like_idfkit_is_outside_it() -> None:
    """``idfkit_mcp`` sits beside ``idfkit`` and shares its path as a prefix, but is the caller."""
    sibling = str(_PACKAGE) + "_mcp/server.py"

    found = _warn_from(sibling)

    assert (found.filename, found.lineno) == (sibling, 2)
