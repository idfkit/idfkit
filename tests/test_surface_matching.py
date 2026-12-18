"""Tests for robust intersect-and-match (idfkit.surface_matching)."""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

import pytest
from conftest import fixed_vertices

from idfkit import MatchOptions, MatchReport, intersect_and_match, new_document
from idfkit.document import IDFDocument
from idfkit.geometry import get_surface_coords
from idfkit.objects import IDFObject
from idfkit.scene import get_scene
from idfkit.surface_matching import (
    _clean_poly,
    _convex_difference,
    _difference_many,
    _is_convex,
    _signed_area,
    _triangulate,
)

# ---------------------------------------------------------------------------
# 2-D kernel unit tests
# ---------------------------------------------------------------------------

Poly = list[tuple[float, float]]


def _area(poly: Poly) -> float:
    return abs(_signed_area(poly))


class TestConvexDifferenceKernel:
    def test_shared_edge(self) -> None:
        """Subtracting an edge-sharing half leaves the complementary half."""
        square: Poly = [(0, 0), (2, 0), (2, 2), (0, 2)]
        left: Poly = [(0, 0), (1, 0), (1, 2), (0, 2)]
        pieces = _convex_difference(square, left)
        assert sum(_area(p) for p in pieces) == pytest.approx(2.0)
        assert all(_is_convex(p) for p in pieces)

    def test_disjoint_bbox_returns_subject(self) -> None:
        square: Poly = [(0, 0), (1, 0), (1, 1), (0, 1)]
        far: Poly = [(5, 5), (6, 5), (6, 6), (5, 6)]
        pieces = _convex_difference(square, far)
        assert len(pieces) == 1
        assert _area(pieces[0]) == pytest.approx(1.0)

    def test_interior_hole_frame(self) -> None:
        """Subtracting a fully-interior cutter yields a convex-tiled frame."""
        big: Poly = [(0, 0), (10, 0), (10, 3), (0, 3)]
        inner: Poly = [(4, 0), (5, 0), (5, 1), (4, 1)]
        pieces = _convex_difference(big, inner)
        assert sum(_area(p) for p in pieces) == pytest.approx(30.0 - 1.0)
        assert all(_is_convex(p) for p in pieces)

    def test_one_to_many_full_coverage(self) -> None:
        host: Poly = [(0, 0), (10, 0), (10, 3), (0, 3)]
        n1: Poly = [(0, 0), (5, 0), (5, 3), (0, 3)]
        n2: Poly = [(5, 0), (10, 0), (10, 3), (5, 3)]
        remainder = _difference_many(host, [n1, n2])
        assert sum(_area(p) for p in remainder) == pytest.approx(0.0, abs=1e-9)

    def test_one_to_many_partial(self) -> None:
        host: Poly = [(0, 0), (10, 0), (10, 3), (0, 3)]
        n1: Poly = [(0, 0), (5, 0), (5, 2), (0, 2)]
        n2: Poly = [(5, 0), (10, 0), (10, 2), (5, 2)]
        remainder = _difference_many(host, [n1, n2])
        assert sum(_area(p) for p in remainder) == pytest.approx(10.0)
        assert all(_is_convex(p) for p in remainder)

    def test_concave_cutter_triangulated(self) -> None:
        """An L-shaped (concave) cutter is handled via triangulation."""
        big: Poly = [(0, 0), (10, 0), (10, 10), (0, 10)]
        ell: Poly = [(0, 0), (6, 0), (6, 4), (4, 4), (4, 8), (0, 8)]
        assert not _is_convex(ell)
        remainder = _difference_many(big, [ell])
        assert sum(_area(p) for p in remainder) == pytest.approx(100.0 - _area(ell))

    def test_triangulate_tiles_polygon(self) -> None:
        ell: Poly = [(0, 0), (6, 0), (6, 4), (4, 4), (4, 8), (0, 8)]
        tris = _triangulate(ell)
        assert sum(_area(t) for t in tris) == pytest.approx(_area(ell))
        assert all(len(t) == 3 for t in tris)

    @pytest.mark.parametrize(
        "subject",
        [
            # A 10 x 10 square around a 2 x 2 courtyard, joined by a doubled bridge edge.
            [(0, 0), (10, 0), (10, 10), (0, 10), (0, 0), (4, 4), (4, 6), (6, 6), (6, 4), (4, 4)],
            # Two 4 x 2 triangles touching at a doubled vertex, rotated so the clipper starts at the pinch.
            [(4, 0), (2, 2), (4, 4), (0, 4), (2, 2), (0, 0)],
        ],
        ids=["keyhole", "pinched"],
    )
    def test_triangulate_keyhole_and_pinched(self, subject: Poly) -> None:
        """Doubled vertices must not stall the clipper into clipping triangles outside the polygon."""
        tris = _triangulate(subject)
        assert all(_signed_area(t) > 0 for t in tris)
        assert sum(_area(t) for t in tris) == pytest.approx(_area(subject))

    def test_keyhole_subject_difference(self) -> None:
        """A courtyard subject minus a corner cutter keeps only the area outside the cutter."""
        keyhole: Poly = [(0, 0), (10, 0), (10, 10), (0, 10), (0, 0), (4, 4), (4, 6), (6, 6), (6, 4), (4, 4)]
        corner: Poly = [(8, 8), (12, 8), (12, 12), (8, 12)]
        remainder = _difference_many(keyhole, [corner])
        assert sum(_area(p) for p in remainder) == pytest.approx(96.0 - 4.0)
        assert all(_is_convex(p) for p in remainder)

    def test_clean_poly_drops_collinear(self) -> None:
        poly: Poly = [(0, 0), (1, 0), (2, 0), (2, 2), (0, 2)]
        cleaned = _clean_poly(poly)
        assert len(cleaned) == 4


# ---------------------------------------------------------------------------
# Integration helpers
# ---------------------------------------------------------------------------


def _wall(
    doc: IDFDocument,
    name: str,
    zone: str,
    verts: list[tuple[float, float, float]],
    *,
    surface_type: str = "Wall",
    bc: str = "Outdoors",
    obj_type: str = "BuildingSurface:Detailed",
) -> IDFObject:
    """Add a surface; ``surface_type`` is only written for ``BuildingSurface:Detailed``, which has the field."""
    type_field = {"surface_type": surface_type} if obj_type == "BuildingSurface:Detailed" else {}
    return doc.add(
        obj_type,
        name,
        {
            **type_field,
            "zone_name": zone,
            "construction_name": "",
            "outside_boundary_condition": bc,
            "sun_exposure": "SunExposed",
            "wind_exposure": "WindExposed",
            "number_of_vertices": len(verts),
            "vertices": [
                {"vertex_x_coordinate": x, "vertex_y_coordinate": y, "vertex_z_coordinate": z} for (x, y, z) in verts
            ],
        },
        validate=False,
    )


def _congruent_pair_doc() -> IDFDocument:
    """Two zones whose walls ``A_w`` and ``B_w`` face each other exactly across the plane y=0."""
    doc = new_document(version=(24, 1, 0))
    doc.add("Zone", "A", {})
    doc.add("Zone", "B", {})
    _wall(doc, "A_w", "A", [(0, 0, 3), (0, 0, 0), (5, 0, 0), (5, 0, 3)])
    _wall(doc, "B_w", "B", [(5, 0, 3), (5, 0, 0), (0, 0, 0), (0, 0, 3)])
    return doc


def _window(doc: IDFDocument, name: str, base: str, verts: list[tuple[float, float, float]]) -> IDFObject:
    return doc.add(
        "FenestrationSurface:Detailed",
        name,
        {
            "surface_type": "Window",
            "building_surface_name": base,
            "number_of_vertices": len(verts),
            **fixed_vertices(*verts),
        },
        validate=False,
    )


def _long_wall_two_zones() -> IDFDocument:
    doc = new_document(version=(24, 1, 0))
    for z in ("A", "B", "C"):
        doc.add("Zone", z, {})
    # Zone A long wall on y=0, x 0..10, z 0..3 (normal -Y)
    _wall(doc, "A_east", "A", [(0, 0, 3), (0, 0, 0), (10, 0, 0), (10, 0, 3)])
    # Neighbours on the opposite side (normal +Y), sharing edge x=5
    _wall(doc, "B_west", "B", [(5, 0, 3), (5, 0, 0), (0, 0, 0), (0, 0, 3)])
    _wall(doc, "C_west", "C", [(10, 0, 3), (10, 0, 0), (5, 0, 0), (5, 0, 3)])
    return doc


# ---------------------------------------------------------------------------
# Integration tests
# ---------------------------------------------------------------------------


class TestIntersectAndMatch:
    def test_one_to_many_split(self) -> None:
        doc = _long_wall_two_zones()
        report = intersect_and_match(doc)
        assert isinstance(report, MatchReport)
        assert report.pairs_matched == 2
        assert report.surfaces_split == 1
        assert report.fragments_created == 1

        surfaces = {s.name: s for s in doc["BuildingSurface:Detailed"]}
        assert len(surfaces) == 4  # A_east split into A_east + one new fragment
        # Both neighbours are now interior, each referencing an A-side fragment.
        b, c = surfaces["B_west"], surfaces["C_west"]
        assert b.outside_boundary_condition == "Surface"
        assert c.outside_boundary_condition == "Surface"
        a_side = {surfaces[b.outside_boundary_condition_object], surfaces[c.outside_boundary_condition_object]}
        assert len(a_side) == 2  # two distinct A fragments
        for frag in a_side:
            assert frag.zone_name == "A"
            assert frag.outside_boundary_condition == "Surface"
            assert get_surface_coords(frag).area == pytest.approx(15.0)

    def test_matched_pair_has_reversed_normals(self) -> None:
        doc = _long_wall_two_zones()
        intersect_and_match(doc)
        surfaces = {s.name: s for s in doc["BuildingSurface:Detailed"]}
        b = surfaces["B_west"]
        partner = surfaces[b.outside_boundary_condition_object]
        nb = get_surface_coords(b).normal
        npart = get_surface_coords(partner).normal
        assert nb.dot(npart) == pytest.approx(-1.0, abs=1e-6)

    def test_area_conserved_on_split(self) -> None:
        doc = _long_wall_two_zones()
        intersect_and_match(doc)
        a_area = sum(get_surface_coords(s).area for s in doc["BuildingSurface:Detailed"] if s.zone_name == "A")
        assert a_area == pytest.approx(30.0)

    def test_idempotent(self) -> None:
        doc = _long_wall_two_zones()
        intersect_and_match(doc)
        count_after_first = len(list(doc["BuildingSurface:Detailed"]))
        report2 = intersect_and_match(doc)
        count_after_second = len(list(doc["BuildingSurface:Detailed"]))
        assert count_after_second == count_after_first
        assert report2.surfaces_split == 0
        assert report2.fragments_created == 0

    def test_congruent_match_no_split(self) -> None:
        """Two equal opposing walls match without creating new surfaces."""
        doc = _congruent_pair_doc()
        report = intersect_and_match(doc)
        assert report.pairs_matched == 1
        assert report.fragments_created == 0
        assert len(list(doc["BuildingSurface:Detailed"])) == 2
        a = doc.getobject("BuildingSurface:Detailed", "A_w")
        assert a.outside_boundary_condition == "Surface"
        assert a.outside_boundary_condition_object == "B_w"

    def test_horizontal_floor_ceiling_match(self) -> None:
        """Stacked zones: a ceiling and the floor above match across z."""
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Lower", {})
        doc.add("Zone", "Upper", {})
        # Lower zone ceiling at z=3, outward normal +Z
        _wall(
            doc,
            "Lower_ceiling",
            "Lower",
            [(0, 0, 3), (5, 0, 3), (5, 5, 3), (0, 5, 3)],
            surface_type="Ceiling",
        )
        # Upper zone floor at z=3, outward normal -Z (reversed winding)
        _wall(
            doc,
            "Upper_floor",
            "Upper",
            [(0, 0, 3), (0, 5, 3), (5, 5, 3), (5, 0, 3)],
            surface_type="Floor",
        )
        report = intersect_and_match(doc)
        assert report.pairs_matched == 1
        ceiling = doc.getobject("BuildingSurface:Detailed", "Lower_ceiling")
        assert ceiling.outside_boundary_condition == "Surface"
        assert ceiling.outside_boundary_condition_object == "Upper_floor"

    def test_same_zone_not_matched(self) -> None:
        """Opposite-facing surfaces in the same zone are not matched by default."""
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "A", {})
        _wall(doc, "w1", "A", [(0, 0, 3), (0, 0, 0), (5, 0, 0), (5, 0, 3)])
        _wall(doc, "w2", "A", [(5, 0, 3), (5, 0, 0), (0, 0, 0), (0, 0, 3)])
        report = intersect_and_match(doc)
        assert report.pairs_matched == 0
        w1 = doc.getobject("BuildingSurface:Detailed", "w1")
        assert w1.outside_boundary_condition == "Outdoors"

    def test_keyhole_ceiling_split_keeps_its_area(self) -> None:
        """A courtyard ceiling drawn as a keyhole splits into fragments that still total its area."""
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Lower", {})
        doc.add("Zone", "Upper", {})
        ring = [(0, 0), (10, 0), (10, 10), (0, 10), (0, 0), (4, 4), (4, 6), (6, 6), (6, 4), (4, 4)]
        _wall(doc, "c", "Lower", [(x, y, 3) for x, y in ring], surface_type="Ceiling")
        _wall(doc, "f", "Upper", [(8, 8, 3), (8, 10, 3), (10, 10, 3), (10, 8, 3)], surface_type="Floor")
        report = intersect_and_match(doc)
        assert report.pairs_matched == 1
        lower = [s for s in doc["BuildingSurface:Detailed"] if s.zone_name == "Lower"]
        areas = {s.name: get_surface_coords(s).area for s in lower}
        assert sum(areas.values()) == pytest.approx(96.0)
        exterior = [s for s in lower if s.outside_boundary_condition == "Outdoors"]
        assert sum(areas[s.name] for s in exterior) == pytest.approx(92.0)


class TestFenestration:
    def test_window_rehomed_to_correct_fragment(self) -> None:
        doc = new_document(version=(24, 1, 0))
        for z in ("A", "B"):
            doc.add("Zone", z, {})
        _wall(doc, "A_east", "A", [(0, 0, 3), (0, 0, 0), (10, 0, 0), (10, 0, 3)])
        _wall(doc, "B_west", "B", [(5, 0, 3), (5, 0, 0), (0, 0, 0), (0, 0, 3)])
        # Window on A_east in the exterior half (x 6..9), inset from edges.
        _window(doc, "A_win", "A_east", [(6, 0, 2.5), (6, 0, 0.5), (9, 0, 0.5), (9, 0, 2.5)])
        report = intersect_and_match(doc)
        assert report.pairs_matched == 1
        assert report.fenestration_conflicts == []
        win = doc.getobject("FenestrationSurface:Detailed", "A_win")
        host = doc.getobject("BuildingSurface:Detailed", win.building_surface_name)
        # The window's host fragment is the exterior remainder (x 5..10), not the matched one.
        assert host.outside_boundary_condition == "Outdoors"
        assert get_surface_coords(host).area == pytest.approx(15.0)

    def test_window_in_overlap_blocks_that_match(self) -> None:
        """A window would land on an interior surface with no partner: that match is skipped."""
        doc = _long_wall_two_zones()
        # Window on A_east in the C-side half (x 6..9).
        _window(doc, "A_win", "A_east", [(6, 0, 2.5), (6, 0, 0.5), (9, 0, 0.5), (9, 0, 2.5)])
        report = intersect_and_match(doc)
        assert "A_east" in report.fenestration_conflicts
        assert report.pairs_matched == 1  # only the B side matched
        win = doc.getobject("FenestrationSurface:Detailed", "A_win")
        host = doc.getobject("BuildingSurface:Detailed", win.building_surface_name)
        assert host.outside_boundary_condition == "Outdoors"
        assert doc.getobject("BuildingSurface:Detailed", "C_west").outside_boundary_condition == "Outdoors"
        assert doc.getobject("BuildingSurface:Detailed", "B_west").outside_boundary_condition == "Surface"

    def test_window_on_congruent_pair_blocks_match(self) -> None:
        doc = _congruent_pair_doc()
        _window(doc, "Win", "B_w", [(4, 0, 2.5), (4, 0, 0.5), (1, 0, 0.5), (1, 0, 2.5)])
        report = intersect_and_match(doc)
        assert report.pairs_matched == 0
        assert report.fenestration_conflicts == ["B_w"]
        for name in ("A_w", "B_w"):
            assert doc.getobject("BuildingSurface:Detailed", name).outside_boundary_condition == "Outdoors"

    @pytest.mark.parametrize("child_type", ["Window", "Door", "GlazedDoor"])
    def test_simple_fenestration_blocks_congruent_match(self, child_type: str) -> None:
        doc = _congruent_pair_doc()
        doc.add(
            child_type,
            "Opening",
            {"building_surface_name": "A_w", "starting_x_coordinate": 1, "starting_z_coordinate": 0.5},
            validate=False,
        )
        report = intersect_and_match(doc)
        assert report.pairs_matched == 0
        assert report.fenestration_conflicts == ["A_w"]
        assert doc.getobject("BuildingSurface:Detailed", "A_w").outside_boundary_condition == "Outdoors"

    def test_straddling_window_blocks_split(self) -> None:
        doc = _long_wall_two_zones()
        # Window spanning the x=5 cut line -> straddles two fragments.
        _window(doc, "A_win", "A_east", [(3, 0, 2.5), (3, 0, 0.5), (7, 0, 0.5), (7, 0, 2.5)])
        report = intersect_and_match(doc)
        assert "A_east" in report.fenestration_conflicts
        # A_east left intact and exterior; neighbours not matched to it.
        surfaces = list(doc["BuildingSurface:Detailed"])
        assert len(surfaces) == 3  # no split occurred
        a = doc.getobject("BuildingSurface:Detailed", "A_east")
        assert a.outside_boundary_condition == "Outdoors"


class TestOptions:
    def test_match_same_zone_option(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "A", {})
        _wall(doc, "w1", "A", [(0, 0, 3), (0, 0, 0), (5, 0, 0), (5, 0, 3)])
        _wall(doc, "w2", "A", [(5, 0, 3), (5, 0, 0), (0, 0, 0), (0, 0, 3)])
        report = intersect_and_match(doc, MatchOptions(match_same_zone=True))
        assert report.pairs_matched == 1

    def test_surface_classes_filter(self) -> None:
        """Restricting to walls leaves floors/ceilings untouched."""
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Lower", {})
        doc.add("Zone", "Upper", {})
        _wall(doc, "c", "Lower", [(0, 0, 3), (5, 0, 3), (5, 5, 3), (0, 5, 3)], surface_type="Ceiling")
        _wall(doc, "f", "Upper", [(0, 0, 3), (0, 5, 3), (5, 5, 3), (5, 0, 3)], surface_type="Floor")
        report = intersect_and_match(doc, MatchOptions(surface_classes=("WALL",)))
        assert report.pairs_matched == 0


class TestRelativeCoordinates:
    """Zone origins and rotations apply under ``Relative`` coordinates; matching works in world space."""

    def test_zone_origin_respected(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc["GlobalGeometryRules"].first().coordinate_system = "Relative"
        doc.add("Zone", "A", {})
        doc.add("Zone", "B", {"x_origin": 5.0})
        _wall(doc, "A_E", "A", [(5, 0, 3), (5, 0, 0), (5, 10, 0), (5, 10, 3)])
        # B's west wall at local x=0 is world x=5, facing A's east wall.
        _wall(doc, "B_W", "B", [(0, 10, 3), (0, 10, 0), (0, 0, 0), (0, 0, 3)])
        # Locally coincides with A_E but is really at world x=10.
        _wall(doc, "B_E", "B", [(5, 10, 3), (5, 10, 0), (5, 0, 0), (5, 0, 3)])
        report = intersect_and_match(doc)
        assert report.pairs_matched == 1
        a = doc.getobject("BuildingSurface:Detailed", "A_E")
        assert a.outside_boundary_condition_object == "B_W"
        assert doc.getobject("BuildingSurface:Detailed", "B_E").outside_boundary_condition == "Outdoors"

    def test_world_coordinates_ignore_zone_origin(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc["GlobalGeometryRules"].first().coordinate_system = "World"
        doc.add("Zone", "A", {})
        doc.add("Zone", "B", {"x_origin": 5.0})
        _wall(doc, "A_E", "A", [(5, 0, 3), (5, 0, 0), (5, 10, 0), (5, 10, 3)])
        _wall(doc, "B_W", "B", [(5, 10, 3), (5, 10, 0), (5, 0, 0), (5, 0, 3)])
        assert intersect_and_match(doc).pairs_matched == 1

    def test_rotated_zone_split_fragments_written_in_local_frame(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc["GlobalGeometryRules"].first().coordinate_system = "Relative"
        doc.add("Zone", "A", {})
        doc.add("Zone", "B", {"x_origin": 5.0, "direction_of_relative_north": 90.0})
        # A's east wall, world x=5, y 0..5, facing +x.
        _wall(doc, "A_E", "A", [(5, 0, 3), (5, 0, 0), (5, 5, 0), (5, 5, 3)])
        # B's wall: world x=5, y 0..10, facing -x, stated in B's rotated frame.
        _wall(doc, "B_W", "B", [(-10, 0, 3), (-10, 0, 0), (0, 0, 0), (0, 0, 3)])
        report = intersect_and_match(doc)
        assert report.pairs_matched == 1
        assert report.surfaces_split == 1
        a = doc.getobject("BuildingSurface:Detailed", "A_E")
        partner = a.outside_boundary_condition_object
        assert partner
        scene = get_scene(doc)
        world = {s.name: s.polygon for s in scene.surfaces}
        a_world, b_world = world["A_E"], world[partner]
        assert b_world.area == pytest.approx(15.0)
        assert a_world.normal.dot(b_world.normal) == pytest.approx(-1.0, abs=1e-6)
        assert sorted((round(v.x, 6), round(v.y, 6), round(v.z, 6)) for v in b_world.vertices) == sorted(
            (round(v.x, 6), round(v.y, 6), round(v.z, 6)) for v in a_world.vertices
        )
        # B's total area is conserved and every B surface still lies on world x=5.
        b_surfs = [s for s in scene.surfaces if s.zone == "B"]
        assert sum(s.polygon.area for s in b_surfs) == pytest.approx(30.0)
        assert all(abs(v.x - 5) < 1e-6 for s in b_surfs for v in s.polygon.vertices)


class TestConcaveOverlaps:
    _ELL: ClassVar[list[tuple[float, float]]] = [(0, 0), (10, 0), (10, 4), (4, 4), (4, 10), (0, 10)]

    def test_concave_floor_ceiling_pair_matches(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Lo", {})
        doc.add("Zone", "Up", {})
        _wall(doc, "Lo_C", "Lo", [(x, y, 3) for x, y in self._ELL], surface_type="Ceiling")
        _wall(doc, "Up_F", "Up", [(x, y, 3) for x, y in reversed(self._ELL)], surface_type="Floor")
        report = intersect_and_match(doc)
        assert report.pairs_matched == 1
        assert report.fragments_created == 0
        c = doc.getobject("BuildingSurface:Detailed", "Lo_C")
        assert c.outside_boundary_condition_object == "Up_F"
        assert get_surface_coords(c).area == pytest.approx(64.0)

    def test_disconnected_overlap_matched_piecewise(self) -> None:
        """A floor across a U-shaped ceiling's notch overlaps it in two pieces, each matched on its own."""
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Lo", {})
        doc.add("Zone", "Up", {})
        u_shape = [(0, 0), (10, 0), (10, 10), (7, 10), (7, 3), (3, 3), (3, 10), (0, 10)]
        rect = [(0, 5), (10, 5), (10, 8), (0, 8)]
        _wall(doc, "Lo_C", "Lo", [(x, y, 3) for x, y in u_shape], surface_type="Ceiling")
        _wall(doc, "Up_F", "Up", [(x, y, 3) for x, y in reversed(rect)], surface_type="Floor")
        report = intersect_and_match(doc)
        assert report.pairs_matched == 2
        surfaces = list(doc["BuildingSurface:Detailed"])
        matched = [s for s in surfaces if s.outside_boundary_condition == "Surface"]
        assert len(matched) == 4
        for s in matched:
            assert get_surface_coords(s).area == pytest.approx(9.0)
            partner = doc.getobject("BuildingSurface:Detailed", s.outside_boundary_condition_object)
            assert partner.outside_boundary_condition_object == s.name
        lo_area = sum(get_surface_coords(s).area for s in surfaces if s.zone_name == "Lo")
        up_area = sum(get_surface_coords(s).area for s in surfaces if s.zone_name == "Up")
        assert lo_area == pytest.approx(72.0)  # 100 minus the 4 x 7 notch
        assert up_area == pytest.approx(30.0)


class TestReportCounts:
    def test_unmatched_exteriors_counts_surfaces_without_coplanar_neighbour(self) -> None:
        doc = _congruent_pair_doc()
        # Alone on its plane, and two same-facing walls sharing a plane with nothing opposite.
        _wall(doc, "A_n", "A", [(5, 5, 3), (5, 5, 0), (0, 5, 0), (0, 5, 3)])
        _wall(doc, "A_e", "A", [(20, 0, 3), (20, 0, 0), (20, 5, 0), (20, 5, 3)])
        _wall(doc, "B_e", "B", [(20, 5, 3), (20, 5, 0), (20, 9, 0), (20, 9, 3)])
        report = intersect_and_match(doc)
        assert report.pairs_matched == 1
        assert report.unmatched_exteriors == 3


class TestOtherDetailedSurfaceTypes:
    def test_wall_detailed_matches_building_surface(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "A", {})
        doc.add("Zone", "B", {})
        _wall(doc, "A_E", "A", [(5, 0, 3), (5, 0, 0), (5, 10, 0), (5, 10, 3)], obj_type="Wall:Detailed")
        _wall(doc, "B_W", "B", [(5, 10, 3), (5, 10, 0), (5, 0, 0), (5, 0, 3)])
        report = intersect_and_match(doc)
        assert report.pairs_matched == 1
        a = doc.getobject("Wall:Detailed", "A_E")
        assert a.outside_boundary_condition == "Surface"
        assert a.outside_boundary_condition_object == "B_W"

    def test_roofceiling_and_floor_detailed_match(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Lo", {})
        doc.add("Zone", "Up", {})
        _wall(doc, "c", "Lo", [(0, 0, 3), (5, 0, 3), (5, 5, 3), (0, 5, 3)], obj_type="RoofCeiling:Detailed")
        _wall(doc, "f", "Up", [(0, 0, 3), (0, 5, 3), (5, 5, 3), (5, 0, 3)], obj_type="Floor:Detailed")
        assert intersect_and_match(doc).pairs_matched == 1
        assert doc.getobject("Floor:Detailed", "f").outside_boundary_condition_object == "c"
        assert intersect_and_match(doc, MatchOptions(surface_classes=("WALL",))).pairs_matched == 0

    def test_split_wall_detailed_fragment_keeps_its_type(self) -> None:
        doc = new_document(version=(24, 1, 0))
        for z in ("A", "B", "C"):
            doc.add("Zone", z, {})
        _wall(doc, "A_S", "A", [(0, 0, 3), (0, 0, 0), (10, 0, 0), (10, 0, 3)], obj_type="Wall:Detailed")
        _wall(doc, "B_N", "B", [(5, 0, 3), (5, 0, 0), (0, 0, 0), (0, 0, 3)])
        _wall(doc, "C_N", "C", [(10, 0, 3), (10, 0, 0), (5, 0, 0), (5, 0, 3)])
        report = intersect_and_match(doc)
        assert report.pairs_matched == 2
        walls = list(doc["Wall:Detailed"])
        assert len(walls) == 2
        assert all(w.outside_boundary_condition == "Surface" for w in walls)
        assert len(list(doc["BuildingSurface:Detailed"])) == 2


class TestFragmentFields:
    def test_split_fragments_keep_non_geometry_fields(self) -> None:
        doc = new_document(version=(24, 1, 0))
        for z in ("A", "B", "C"):
            doc.add("Zone", z, {})
        doc.add("Space", "A_sp", {"zone_name": "A"}, validate=False)
        host = _wall(doc, "A_S", "A", [(0, 0, 3), (0, 0, 0), (10, 0, 0), (10, 0, 3)])
        host.space_name = "A_sp"
        host.view_factor_to_ground = 0.3
        host.construction_name = "Ext Wall"
        _wall(doc, "B_N", "B", [(5, 0, 3), (5, 0, 0), (0, 0, 0), (0, 0, 3)])
        _wall(doc, "C_N", "C", [(10, 0, 3), (10, 0, 0), (5, 0, 0), (5, 0, 3)])
        intersect_and_match(doc)
        a_side = [s for s in doc["BuildingSurface:Detailed"] if s.zone_name == "A"]
        assert len(a_side) == 2
        for s in a_side:
            assert s.space_name == "A_sp"
            assert s.view_factor_to_ground == pytest.approx(0.3)
            assert s.construction_name == "Ext Wall"
            assert s.surface_type == "Wall"


class TestRelativeMatchAgainstEnergyPlus:
    """The fixture holds EnergyPlus 24.1.0's own world vertices for this model after matching."""

    @staticmethod
    def _box(doc: IDFDocument, zone: str, x0: float, y0: float, w: float, d: float) -> None:
        x1, y1 = x0 + w, y0 + d
        faces = {
            "Floor": ("Floor", [(x1, y0, 0), (x0, y0, 0), (x0, y1, 0), (x1, y1, 0)]),
            "Roof": ("Roof", [(x0, y1, 3), (x0, y0, 3), (x1, y0, 3), (x1, y1, 3)]),
            "S": ("Wall", [(x0, y0, 3), (x0, y0, 0), (x1, y0, 0), (x1, y0, 3)]),
            "E": ("Wall", [(x1, y0, 3), (x1, y0, 0), (x1, y1, 0), (x1, y1, 3)]),
            "N": ("Wall", [(x1, y1, 3), (x1, y1, 0), (x0, y1, 0), (x0, y1, 3)]),
            "W": ("Wall", [(x0, y1, 3), (x0, y1, 0), (x0, y0, 0), (x0, y0, 3)]),
        }
        for key, (surface_type, verts) in faces.items():
            _wall(doc, f"{zone}_{key}", zone, verts, surface_type=surface_type)

    def test_matched_pairs_coincide_in_energyplus_world_frame(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc["GlobalGeometryRules"].first().coordinate_system = "Relative"
        doc.add("Zone", "A", {"x_origin": 100.0, "y_origin": 50.0})
        doc.add("Zone", "B", {"x_origin": 110.0, "y_origin": 52.0, "direction_of_relative_north": 90.0})
        self._box(doc, "A", 0, 0, 10, 8)
        self._box(doc, "B", -4, 0, 4, 6)  # world x 110..116, y 52..56: against the middle of A's east wall
        intersect_and_match(doc)

        def key(points: list[tuple[float, float, float]]) -> list[tuple[float, float, float]]:
            return sorted((round(x, 2), round(y, 2), round(z, 2)) for x, y, z in points)

        eio = (Path(__file__).parent / "fixtures" / "geometry" / "interzone_relative_energyplus.eio").read_text()
        energyplus: dict[str, tuple[str, list[tuple[float, float, float]]]] = {}
        for line in eio.splitlines()[1:]:
            cells = line.split(",")
            coords = [float(c) for c in cells[27:]]
            energyplus[cells[1].upper()] = (cells[17].upper(), key(list(zip(*[iter(coords)] * 3, strict=True))))

        world = {s.name.upper(): s.polygon for s in get_scene(doc).surfaces}
        assert set(world) == set(energyplus)
        for name, polygon in world.items():
            assert key([v.as_tuple() for v in polygon.vertices]) == energyplus[name][1], name
        a_east = doc.getobject("BuildingSurface:Detailed", "A_E")
        assert energyplus["A_E"][0] == a_east.outside_boundary_condition_object.upper() == "B_S"
        assert energyplus["B_S"][0] == "A_E"
