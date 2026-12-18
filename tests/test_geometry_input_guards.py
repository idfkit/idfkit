"""The guards in the geometry helpers: degenerate, unreadable and unplaced input gives a defined answer.

Each helper here is reached through a public function whose usual input never trips its guard, so
the guards are exercised directly.
"""

from __future__ import annotations

import pytest

from idfkit import new_document
from idfkit._zones import placed_zones
from idfkit.geometry import (
    Polygon3D,
    Vector3D,
    _edges_closed,  # pyright: ignore[reportPrivateUsage]
    _float_field,  # pyright: ignore[reportPrivateUsage]
    _intersect_intervals,  # pyright: ignore[reportPrivateUsage]
    _largest_upright_rectangle,  # pyright: ignore[reportPrivateUsage]
    _simplified_floor_area,  # pyright: ignore[reportPrivateUsage]
    _warn_on_door_overlap,  # pyright: ignore[reportPrivateUsage]
    polygon_intersection_parts_2d,
)
from idfkit.scene import ResolvedSurface, get_scene
from idfkit.surface_matching import (
    _number,  # pyright: ignore[reportPrivateUsage]
    _ZoneFrame,  # pyright: ignore[reportPrivateUsage]
)
from idfkit.visualization.model import (
    _warn_undrawn,  # pyright: ignore[reportPrivateUsage]
    _zones_cut_at,  # pyright: ignore[reportPrivateUsage]
)
from idfkit.zoning import (
    ZoneFootprint,
    _split_at_t_junctions,  # pyright: ignore[reportPrivateUsage]
    _warn_unless_tiling,  # pyright: ignore[reportPrivateUsage]
)

_SQUARE = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]


class TestPolygonIntersectionParts:
    @pytest.mark.parametrize(
        ("a", "b"),
        [
            pytest.param(_SQUARE[:2], _SQUARE, id="fewer-than-three-vertices"),
            pytest.param(_SQUARE, [(x + 5.0, y) for x, y in _SQUARE], id="apart-in-x"),
            pytest.param(_SQUARE, [(x, y + 5.0) for x, y in _SQUARE], id="apart-in-y"),
            pytest.param([(2.0, 2.0)] * 3, [(2.0, 2.0)] * 3, id="all-one-point"),
        ],
    )
    def test_no_overlap_gives_no_parts(self, a: list[tuple[float, float]], b: list[tuple[float, float]]) -> None:
        assert polygon_intersection_parts_2d(a, b) == []


class TestGeometryHelpers:
    def test_float_field_reads_missing_and_unreadable_as_zero(self) -> None:
        zone = new_document(version=(24, 1, 0)).add("Zone", "Z")
        zone.data["x_origin"] = "east"
        assert _float_field(None, "x_origin") == 0.0
        assert _float_field(zone, "x_origin") == 0.0

    def test_intersect_intervals_advances_whichever_list_ends_first(self) -> None:
        assert _intersect_intervals([(0.0, 1.0), (2.0, 5.0)], [(0.5, 3.0)]) == [(0.5, 1.0), (2.0, 3.0)]

    def test_flat_polygon_has_no_upright_rectangle(self) -> None:
        assert _largest_upright_rectangle([(0.0, 1.0), (2.0, 1.0), (4.0, 1.0)]) is None

    def test_repeated_vertex_does_not_open_a_closed_box(self) -> None:
        """A doubled corner is a zero-length edge, which closes nothing and opens nothing."""
        lo, hi = 0.0, 1.0
        corners = [Vector3D(x, y, z) for z in (lo, hi) for x, y in ((lo, lo), (hi, lo), (hi, hi), (lo, hi))]
        faces = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
        box = [Polygon3D([corners[i] for i in face]) for face in faces]
        box[0] = Polygon3D([box[0].vertices[0], *box[0].vertices])
        assert _edges_closed(box)

    def test_simplified_floor_area_counts_only_the_zone_asked_for(self) -> None:
        doc = new_document(version=(24, 1, 0))
        for zone, length in (("A", 2.0), ("B", 3.0)):
            doc.add("Zone", zone)
            doc.add("Floor:Adiabatic", f"F{zone}", zone_name=zone, length=length, width=4.0, validate=False)
        assert _simplified_floor_area(doc, "b") == pytest.approx(12.0)

    def test_door_without_vertices_is_not_checked_for_overlap(self) -> None:
        doc = new_document(version=(24, 1, 0))
        wall = doc.add("BuildingSurface:Detailed", "W", validate=False)
        door = doc.add("FenestrationSurface:Detailed", "D", surface_type="Door", validate=False)
        window = Polygon3D([Vector3D(x, 0.0, z) for x, z in ((0.0, 1.0), (1.0, 1.0), (1.0, 2.0), (0.0, 2.0))])
        _warn_on_door_overlap(wall, window, [door])


class TestZoneFrames:
    def test_unreadable_zone_origin_does_not_place_the_zone(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Z").data["x_origin"] = "east"
        assert placed_zones(doc) == []

    def test_identity_frame_returns_points_unchanged(self) -> None:
        frame = _ZoneFrame()
        p = Vector3D(1.0, 2.0, 3.0)
        assert frame.to_world(p) is p
        assert frame.to_local(p) is p

    def test_unreadable_number_reads_as_zero(self) -> None:
        zone = new_document(version=(24, 1, 0)).add("Zone", "Z")
        zone.data["x_origin"] = ["not", "a", "number"]
        assert _number(zone, "x_origin") == 0.0


class TestZoningGuards:
    def test_zero_length_edges_and_shared_corners_add_no_cuts(self) -> None:
        doubled = ZoneFootprint("A", [(0.0, 0.0), (0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)])
        neighbour = ZoneFootprint("B", [(1.0, 0.0), (2.0, 0.0), (2.0, 1.0), (1.0, 1.0)])
        a, b = _split_at_t_junctions([doubled, neighbour])
        assert a.polygon == doubled.polygon
        assert b.polygon == neighbour.polygon

    def test_corner_within_tolerance_of_an_end_does_not_cut_the_edge(self) -> None:
        near_end = ZoneFootprint("B", [(5e-7, 0.0), (5e-7, -1.0), (1.0, -1.0)])
        (a, _) = _split_at_t_junctions([ZoneFootprint("A", _SQUARE), near_end])
        assert a.polygon == _SQUARE

    def test_zones_outside_or_overlapping_warn(self) -> None:
        outside = ZoneFootprint("Out", [(x + 5.0, y) for x, y in _SQUARE])
        first = ZoneFootprint("A", _SQUARE)
        second = ZoneFootprint("B", _SQUARE)
        with pytest.warns(UserWarning, match=r"'Out' extends outside the footprint.*'A' overlaps zone 'B'"):
            _warn_unless_tiling(_SQUARE, [outside, first, second])


class TestViewerGuards:
    def test_long_unresolved_list_is_cut_short(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Z")
        vertices = [
            {"vertex_x_coordinate": x, "vertex_y_coordinate": 0.0, "vertex_z_coordinate": z}
            for x, z in ((0.0, 3.0), (5.0, 3.0), (5.0, 4.0))
        ]
        for i in range(12):
            doc.add("Shading:Zone:Detailed", f"S{i}", base_surface_name="Missing", vertices=vertices, validate=False)
        with pytest.warns(UserWarning, match="and 2 more"):
            _warn_undrawn(get_scene(doc))

    def test_surfaces_without_a_zone_do_not_set_a_cut(self) -> None:
        square = Polygon3D([Vector3D(x, y, 0.0) for x, y in _SQUARE])
        assert _zones_cut_at([ResolvedSurface("Shading:Site:Detailed", "S", square)], 0.0) == set()
