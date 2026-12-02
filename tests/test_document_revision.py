"""Tests for ``IDFDocument.revision`` and the derived-view cache (research R-06, R-21)."""

from __future__ import annotations

import pytest

from idfkit import IDFDocument, new_document
from idfkit._derived import get_or_build


def _doc_with_zone() -> tuple[IDFDocument, int]:
    doc = new_document()
    doc.add("Zone", "Office")
    doc.add(
        "BuildingSurface:Detailed",
        "Wall 1",
        surface_type="Wall",
        construction_name="",
        zone_name="Office",
        outside_boundary_condition="Outdoors",
        sun_exposure="SunExposed",
        wind_exposure="WindExposed",
        validate=False,
    )
    return doc, doc.revision


class TestMutationsBumpOnce:
    def test_new_document_starts_low_and_add_bumps_once(self) -> None:
        doc = new_document()
        before = doc.revision
        doc.add("Zone", "Office")
        assert doc.revision > before

    def test_remove_bumps_once(self) -> None:
        doc, before = _doc_with_zone()
        doc.removeidfobject(doc.getobject("Zone", "Office"))  # type: ignore[arg-type]
        assert doc.revision > before

    def test_plain_field_assignment_bumps_once(self) -> None:
        doc, before = _doc_with_zone()
        zone = doc.getobject("Zone", "Office")
        assert zone is not None
        zone.x_origin = 3.0
        assert doc.revision > before

    def test_reference_field_assignment_bumps_once(self) -> None:
        doc, before = _doc_with_zone()
        doc.add("Zone", "Lab")
        before = doc.revision
        wall = doc.getobject("BuildingSurface:Detailed", "Wall 1")
        assert wall is not None
        wall.zone_name = "Lab"
        assert doc.revision > before

    def test_rename_bumps_once(self) -> None:
        doc, before = _doc_with_zone()
        doc.rename("Zone", "Office", "Office East")
        assert doc.revision > before

    def test_name_assignment_bumps_once(self) -> None:
        doc, before = _doc_with_zone()
        zone = doc.getobject("Zone", "Office")
        assert zone is not None
        zone.name = "Office West"
        assert doc.revision > before

    def test_extensible_edit_bumps(self) -> None:
        doc = new_document()
        doc.add("Zone", "A")
        doc.add("Zone", "B")
        zone_list = doc.add("ZoneList", "All", zones=[{"zone_name": "A"}], validate=False)
        before = doc.revision
        zone_list.zones.append(zone_name="B")
        assert doc.revision > before

    def test_addidfobject_bumps_once(self) -> None:
        doc, _ = _doc_with_zone()
        other = new_document()
        copy = doc.getobject("Zone", "Office")
        assert copy is not None
        before = other.revision
        other.addidfobject(copy.copy())
        assert other.revision > before

    def test_writing_the_same_value_is_not_a_change(self) -> None:
        doc, _ = _doc_with_zone()
        zone = doc.getobject("Zone", "Office")
        assert zone is not None
        zone.x_origin = 3.0
        before = doc.revision
        zone.x_origin = 3.0
        assert doc.revision == before

    def test_revision_is_monotonic(self) -> None:
        doc, _ = _doc_with_zone()
        seen = [doc.revision]
        zone = doc.getobject("Zone", "Office")
        assert zone is not None
        for value in (1.0, 2.0, 3.0):
            zone.x_origin = value
            seen.append(doc.revision)
        assert seen == sorted(seen)
        assert len(set(seen)) == len(seen)


class TestCollectionMutationsGoThroughTheDocument:
    """A document's collection adds and removes through the document (stale topology view, T035 review)."""

    def test_collection_remove_bumps_and_unregisters(self) -> None:
        doc, before = _doc_with_zone()
        wall = doc["BuildingSurface:Detailed"]["Wall 1"]
        doc["BuildingSurface:Detailed"].remove(wall)
        assert doc.revision > before
        assert wall not in doc.get_referencing("Office")
        assert "Wall 1" not in doc["BuildingSurface:Detailed"]

    def test_idfobjects_remove_bumps(self) -> None:
        doc, before = _doc_with_zone()
        doc.idfobjects["Zone"].remove(doc["Zone"]["Office"])
        assert doc.revision > before
        assert len(doc["Zone"]) == 0

    def test_collection_add_bumps_and_indexes(self) -> None:
        doc, before = _doc_with_zone()
        wall = doc.get_collection("BuildingSurface:Detailed").add("Wall 2", zone_name="Office", validate=False)
        assert doc.revision > before
        assert wall in doc.get_referencing("Office")

    def test_a_cached_topology_view_is_rebuilt_after_collection_remove(self) -> None:
        from idfkit.hvac import HVACTopology

        doc = new_document()
        fan = doc.add("Fan:ConstantVolume", "Fan", air_inlet_node_name="A", air_outlet_node_name="B", validate=False)
        assert HVACTopology.from_document(doc).nodes()
        doc.get_collection("Fan:ConstantVolume").remove(fan)
        assert HVACTopology.from_document(doc).nodes() == []


class TestReadsDoNotBump:
    def test_reads_leave_revision_alone(self) -> None:
        doc, before = _doc_with_zone()
        zone = doc.getobject("Zone", "Office")
        assert zone is not None
        _ = zone.x_origin
        _ = zone.name
        _ = list(doc["Zone"])
        _ = doc.get_referencing("Office")
        _ = len(doc)
        _ = list(doc.all_objects)
        assert doc.revision == before


class TestGetOrBuild:
    def test_cached_until_revision_changes(self) -> None:
        doc, _ = _doc_with_zone()
        calls: list[int] = []

        def build() -> int:
            calls.append(doc.revision)
            return len(calls)

        first = get_or_build(doc, "view", build)
        second = get_or_build(doc, "view", build)
        assert first == second == 1
        assert len(calls) == 1

        zone = doc.getobject("Zone", "Office")
        assert zone is not None
        zone.x_origin = 9.0
        third = get_or_build(doc, "view", build)
        assert third == 2
        assert len(calls) == 2
        assert get_or_build(doc, "view", build) == 2
        assert len(calls) == 2

    def test_views_are_cached_separately(self) -> None:
        doc, _ = _doc_with_zone()
        assert get_or_build(doc, "a", lambda: "A") == "A"
        assert get_or_build(doc, "b", lambda: "B") == "B"
        assert get_or_build(doc, "a", lambda: "changed") == "A"

    def test_cache_belongs_to_one_document(self) -> None:
        doc1, _ = _doc_with_zone()
        doc2, _ = _doc_with_zone()
        assert get_or_build(doc1, "v", lambda: 1) == 1
        assert get_or_build(doc2, "v", lambda: 2) == 2

    def test_copy_starts_with_an_empty_cache(self) -> None:
        doc, _ = _doc_with_zone()
        get_or_build(doc, "v", lambda: "original")
        copied = doc.copy()
        assert get_or_build(copied, "v", lambda: "fresh") == "fresh"


class TestOlderPicklesAndDeprecatedAdd:
    def test_a_document_pickled_before_revision_existed_still_mutates(self) -> None:
        """v1.3.0 pickles have neither slot; main reads its other late slots with a default too."""
        import pickle

        from idfkit.hvac import HVACTopology

        doc, _ = _doc_with_zone()
        old = pickle.loads(pickle.dumps(doc))  # noqa: S301
        for slot in ("_revision", "_derived"):
            object.__delattr__(old, slot)
        assert old.revision == 0
        old.add("Zone", "Lab")
        old["Zone"]["Lab"].x_origin = 2.0
        old.removeidfobject(old["Zone"]["Lab"])
        assert old.revision > 0
        assert HVACTopology.from_document(old).nodes() == []

    def test_the_deprecated_collection_add_moves_the_revision(self) -> None:
        doc, before = _doc_with_zone()
        twin = doc["Zone"]["Office"].copy()
        twin.name = "Office 2"
        with pytest.warns(DeprecationWarning):
            doc["Zone"].add(twin)  # pyright: ignore[reportCallIssue, reportArgumentType]
        assert doc.revision > before
