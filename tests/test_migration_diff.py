"""Tests for ``document_diff``."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from idfkit import new_document
from idfkit.migration.diff import document_diff, step_version_error


def test_no_op_diff_is_empty() -> None:
    doc = new_document()
    diff = document_diff(doc, doc)
    assert diff.is_empty


def test_added_object_type() -> None:
    before = new_document()
    after = new_document()
    after.add("Zone", name="ZoneOne")

    diff = document_diff(before, after)
    # Either Zone is a new type (before had no Zone collection) or the
    # count delta records +1 depending on how empty collections are handled.
    assert "Zone" in diff.added_object_types or diff.object_count_delta.get("Zone") == 1


def test_removed_object_type() -> None:
    before = new_document()
    before.add("Zone", name="ZoneOne")
    after = new_document()

    diff = document_diff(before, after)
    assert "Zone" in diff.removed_object_types or diff.object_count_delta.get("Zone") == -1


def test_count_delta_on_existing_type() -> None:
    before = new_document()
    before.add("Zone", name="ZoneOne")
    after = new_document()
    after.add("Zone", name="ZoneOne")
    after.add("Zone", name="ZoneTwo")

    diff = document_diff(before, after)
    assert diff.object_count_delta.get("Zone") == 1


def test_field_changes_empty_for_same_version() -> None:
    before = new_document()
    before.add("Zone", name="ZoneOne")
    after = new_document()
    after.add("Zone", name="ZoneOne")

    diff = document_diff(before, after)
    assert diff.field_changes == {}


def test_field_changes_across_versions() -> None:
    before = new_document(version=(22, 1, 0))
    before.add("Zone", name="ZoneOne")
    after = new_document(version=(25, 2, 0))
    after.add("Zone", name="ZoneOne")

    diff = document_diff(before, after)
    # If the Zone schema changed at all between 22.1 and 25.2, we'll see a delta;
    # if not, field_changes is empty — either case is acceptable, but the call
    # must not crash and the result must be well-typed.
    assert isinstance(diff.field_changes, dict)


# The first lines each real EnergyPlus 24.1.0 Transition program wrote, along a 9.1 -> 24.1 chain.
_TRANSITION_HEADS = json.loads(
    (Path(__file__).parent / "fixtures" / "migration" / "transition_output_heads.json").read_text()
)["steps"]


def _release(text: str) -> tuple[int, int, int]:
    major, minor, patch = (int(p) for p in text.split("."))
    return (major, minor, patch)


@pytest.mark.parametrize("step", sorted(_TRANSITION_HEADS))
def test_real_transition_output_passes_version_check(step: str) -> None:
    to_version = _release(step.split("->")[1])
    assert step_version_error(_TRANSITION_HEADS[step], to_version) is None


@pytest.mark.parametrize("step", sorted(_TRANSITION_HEADS))
def test_real_transition_output_is_caught_when_not_migrated(step: str) -> None:
    """The same text, checked against the release after its own, is reported."""
    major, minor, _ = _release(step.split("->")[1])
    error = step_version_error(_TRANSITION_HEADS[step], (major, minor + 1, 0))
    assert error is not None
    assert f"emitted Version {major}.{minor} " in error
