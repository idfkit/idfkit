"""Tests for the zoning module."""

from __future__ import annotations

import itertools
import math
import random
from collections.abc import Callable
from typing import ClassVar

import pytest

from idfkit import IDFDocument, IDFObject, new_document, zoning
from idfkit._straight_skeleton import SkeletonError
from idfkit.geometry import (
    _point_in_polygon_2d,  # pyright: ignore[reportPrivateUsage]
    calculate_surface_area,
    get_surface_coords,
    polygon_area_2d,
)
from idfkit.zoning import (
    _GEOMETRY_TOL,
    ASHRAE_PERIMETER_DEPTH,
    ZonedBlock,
    ZoneFootprint,
    ZoningScheme,
    _classify_edge_orientation,
    _core_perimeter_skeleton,
    _perimeter_suffixes,
    _polygon_area_signed,
    _polygon_is_simple,
    _split_core_perimeter,
    create_block,
    create_courtyard_block,
    footprint_courtyard,
    footprint_courtyard_parts,
    footprint_h_shape,
    footprint_l_shape,
    footprint_rectangle,
    footprint_t_shape,
    footprint_u_shape,
    link_blocks,
)

_TOL = 1e-4


# -------------------------------------------------------------------------
# Reference: CORE_PERIMETER as it was before the straight skeleton (idfkit 1.4 + #375),
# frozen here so the skeleton is checked to give these zone coordinates bit for bit
# wherever this split succeeds.  Do not edit.  It still calls the live naming and
# simplicity helpers of idfkit.zoning: they decide names and whether it splits, never
# a coordinate.
# -------------------------------------------------------------------------


def _ref_offset_edge(
    p1: tuple[float, float],
    p2: tuple[float, float],
    dist: float,
) -> tuple[tuple[float, float], tuple[float, float]]:
    """Offset a directed edge inward (to the left) by *dist*."""
    dx = p2[0] - p1[0]
    dy = p2[1] - p1[1]
    length = math.hypot(dx, dy)
    if length < 1e-12:
        return p1, p2
    # Inward normal (left of travel direction)
    nx = -dy / length * dist
    ny = dx / length * dist
    return (p1[0] + nx, p1[1] + ny), (p2[0] + nx, p2[1] + ny)


def _ref_line_intersection(
    a1: tuple[float, float],
    a2: tuple[float, float],
    b1: tuple[float, float],
    b2: tuple[float, float],
) -> tuple[float, float] | None:
    """Intersection of infinite lines through (a1,a2) and (b1,b2)."""
    d1x = a2[0] - a1[0]
    d1y = a2[1] - a1[1]
    d2x = b2[0] - b1[0]
    d2y = b2[1] - b1[1]
    denom = d1x * d2y - d1y * d2x
    if abs(denom) < 1e-12:
        return None  # parallel
    t = ((b1[0] - a1[0]) * d2y - (b1[1] - a1[1]) * d2x) / denom
    return (a1[0] + t * d1x, a1[1] + t * d1y)


def _ref_inset(
    footprint: list[tuple[float, float]],
    depth: float,
) -> list[tuple[float, float]] | None:
    """Offset a simple CCW polygon inward by *depth*, vertex for vertex.

    Each edge moves inward by *depth* and consecutive offset lines are
    intersected, so the result has one vertex, and one edge, per input
    vertex and edge; a vertex between two collinear edges moves straight
    in along their shared normal.  Returns ``None`` unless that is one simple
    counter-clockwise polygon whose every edge is at least
    ``_GEOMETRY_TOL`` long and runs the same way as its input edge: a wing
    narrower than ``2 * depth`` reverses its edges, and a core that
    splits in two or pinches crosses or touches itself.
    """
    n = len(footprint)
    if n < 3:
        return None

    # Offset each edge inward
    offset_edges: list[tuple[tuple[float, float], tuple[float, float]]] = []
    for i in range(n):
        p1 = footprint[i]
        p2 = footprint[(i + 1) % n]
        offset_edges.append(_ref_offset_edge(p1, p2, depth))

    # Intersect consecutive offset edges to find inner vertices
    inner: list[tuple[float, float]] = []
    for i in range(n):
        prev = (i - 1) % n
        pt = _ref_line_intersection(
            offset_edges[prev][0],
            offset_edges[prev][1],
            offset_edges[i][0],
            offset_edges[i][1],
        )
        if pt is None:
            # Parallel neighbours: collinear edges running the same way share one offset
            # line, so the vertex between them moves straight in.  Anything else (a
            # zero-length edge, or an edge doubling back on the previous one) is degenerate.
            (a1, a2), (b1, b2) = offset_edges[prev], offset_edges[i]
            if (a2[0] - a1[0]) * (b2[0] - b1[0]) + (a2[1] - a1[1]) * (b2[1] - b1[1]) <= 0:
                return None
            pt = b1
        inner.append(pt)

    if _polygon_area_signed(inner) < _GEOMETRY_TOL**2:
        return None  # collapsed or inside out
    for i in range(n):
        j = (i + 1) % n
        ox, oy = footprint[j][0] - footprint[i][0], footprint[j][1] - footprint[i][1]
        ix, iy = inner[j][0] - inner[i][0], inner[j][1] - inner[i][1]
        if math.hypot(ix, iy) < _GEOMETRY_TOL or ox * ix + oy * iy <= 0:
            return None  # edge vanished or reversed
    if not _polygon_is_simple(inner, _GEOMETRY_TOL):
        return None  # core split, pinched or folded
    return inner


def _reference_quad_split(
    footprint: list[tuple[float, float]],
    depth: float,
) -> list[ZoneFootprint] | None:
    """Split a footprint into one perimeter quad per edge plus a core.

    The core is the footprint offset inward by *depth*
    (``_ref_inset``); each footprint edge and the matching core
    edge bound one perimeter quad.  *footprint* must be simple
    (``_split_core_perimeter`` checks); returns ``None`` if the core is not
    one simple polygon.

    That is enough for the zones to tile the footprint exactly, convex or
    not.  Each core edge lies on its footprint edge's inward offset line
    and runs the same way, so each quad is a trapezoid: simple and
    counter-clockwise.  The footprint's boundary minus the core's equals
    the sum of the quads' boundaries (the connecting edges cancel), so at
    every point the footprint's winding number minus the core's equals the
    sum of the quads'.  All of them are 0 or 1, so the core lies inside the
    footprint and the quads cover the rest exactly once.
    """
    if not _polygon_is_simple(footprint, _GEOMETRY_TOL):
        return None
    inner = _ref_inset(footprint, depth)
    if inner is None:
        return None

    n = len(footprint)
    zones = [
        ZoneFootprint(suffix, [footprint[i], footprint[(i + 1) % n], inner[(i + 1) % n], inner[i]])
        for i, suffix in enumerate(_perimeter_suffixes(footprint))
    ]
    zones.append(ZoneFootprint("Core", inner))
    return zones


def _close(a: float, b: float, tol: float = _TOL) -> bool:
    return abs(a - b) < tol


# =========================================================================
# Footprint generators
# =========================================================================


class TestFootprintRectangle:
    def test_default_origin(self) -> None:
        fp = footprint_rectangle(10, 5)
        assert fp == [(0.0, 0.0), (10.0, 0.0), (10.0, 5.0), (0.0, 5.0)]

    def test_custom_origin(self) -> None:
        fp = footprint_rectangle(10, 5, origin=(3.0, 7.0))
        assert fp[0] == (3.0, 7.0)
        assert fp[2] == (13.0, 12.0)

    def test_is_ccw(self) -> None:
        fp = footprint_rectangle(10, 5)
        assert _polygon_area_signed(fp) > 0


class TestFootprintLShape:
    def test_vertex_count(self) -> None:
        fp = footprint_l_shape(20, 10, 8, 5)
        assert len(fp) == 6

    def test_is_ccw(self) -> None:
        fp = footprint_l_shape(20, 10, 8, 5)
        assert _polygon_area_signed(fp) > 0

    def test_area(self) -> None:
        fp = footprint_l_shape(20, 10, 8, 5)
        area = abs(_polygon_area_signed(fp))
        # Base: 20x10 = 200, Wing: 8x5 = 40 → total 240
        assert _close(area, 240.0)

    def test_wing_wider_than_base_raises(self) -> None:
        with pytest.raises(ValueError, match="wing_width"):
            footprint_l_shape(10, 10, 15, 5)


class TestFootprintUShape:
    def test_vertex_count(self) -> None:
        fp = footprint_u_shape(30, 20, 10, 8)
        assert len(fp) == 8

    def test_is_ccw(self) -> None:
        fp = footprint_u_shape(30, 20, 10, 8)
        assert _polygon_area_signed(fp) > 0

    def test_area(self) -> None:
        fp = footprint_u_shape(30, 20, 10, 8)
        area = abs(_polygon_area_signed(fp))
        # Overall 30x20=600 minus courtyard 10x8=80 → 520
        assert _close(area, 520.0)

    def test_courtyard_wider_than_building_raises(self) -> None:
        with pytest.raises(ValueError, match="courtyard_width"):
            footprint_u_shape(20, 20, 20, 5)

    def test_courtyard_deeper_than_building_raises(self) -> None:
        with pytest.raises(ValueError, match="courtyard_depth"):
            footprint_u_shape(20, 20, 10, 20)


class TestFootprintTShape:
    def test_vertex_count(self) -> None:
        fp = footprint_t_shape(10, 15, 30, 5)
        assert len(fp) == 8

    def test_is_ccw(self) -> None:
        fp = footprint_t_shape(10, 15, 30, 5)
        assert _polygon_area_signed(fp) > 0

    def test_area(self) -> None:
        fp = footprint_t_shape(10, 15, 30, 5)
        area = abs(_polygon_area_signed(fp))
        # Stem: 10x15=150, Top bar: 30x5=150 → 300
        assert _close(area, 300.0)

    def test_top_narrower_than_base_raises(self) -> None:
        with pytest.raises(ValueError, match="top_width"):
            footprint_t_shape(20, 10, 10, 5)


class TestFootprintHShape:
    def test_vertex_count(self) -> None:
        fp = footprint_h_shape(30, 20, 10, 5)
        assert len(fp) == 12

    def test_is_ccw(self) -> None:
        fp = footprint_h_shape(30, 20, 10, 5)
        assert _polygon_area_signed(fp) > 0

    def test_area(self) -> None:
        fp = footprint_h_shape(30, 20, 10, 5)
        area = abs(_polygon_area_signed(fp))
        # Overall 30x20=600 minus 2 courtyards 10x5=50 each → 500
        assert _close(area, 500.0)

    def test_courtyard_wider_than_building_raises(self) -> None:
        with pytest.raises(ValueError, match="courtyard_width"):
            footprint_h_shape(20, 20, 25, 5)

    def test_courtyard_too_deep_raises(self) -> None:
        with pytest.raises(ValueError, match="courtyard_depth"):
            footprint_h_shape(20, 20, 5, 11)


class TestFootprintCourtyard:
    def test_is_deprecated(self) -> None:
        with pytest.warns(DeprecationWarning, match="footprint_courtyard_parts"):
            footprint_courtyard(30, 20, 10, 8)

    def test_output_is_unchanged(self) -> None:
        # Deprecated, not changed: existing callers keep getting the slit ring.
        with pytest.warns(DeprecationWarning):
            fp = footprint_courtyard(50, 40, 20, 10)
        assert fp == [
            (0, 0),
            (50, 0),
            (50, 40),
            (0, 40),
            (0, 15),
            (15, 15),
            (15, 25),
            (35, 25),
            (35, 15),
            (0, 15),
        ]

    def test_inner_wider_than_outer_raises(self) -> None:
        with pytest.warns(DeprecationWarning), pytest.raises(ValueError, match="inner_width"):
            footprint_courtyard(20, 20, 20, 5)

    def test_inner_deeper_than_outer_raises(self) -> None:
        with pytest.warns(DeprecationWarning), pytest.raises(ValueError, match="inner_depth"):
            footprint_courtyard(20, 20, 5, 20)


def _assert_clean_ring(poly: list[tuple[float, float]], tol: float = 1e-6) -> None:
    """No vertex repeats or coincides with another, anywhere in the ring."""
    for i, a in enumerate(poly):
        for b in poly[i + 1 :]:
            assert abs(a[0] - b[0]) > tol or abs(a[1] - b[1]) > tol, f"coincident vertices {a} and {b} in {poly}"


class TestFootprintCourtyardParts:
    def test_two_hole_free_pieces(self) -> None:
        parts = footprint_courtyard_parts(50, 40, 20, 10)
        assert len(parts) == 2
        for part in parts:
            _assert_clean_ring(part)
            assert polygon_area_2d(part) > 0  # CCW

    def test_area_conserved(self) -> None:
        parts = footprint_courtyard_parts(50, 40, 20, 10)
        assert _close(sum(polygon_area_2d(p) for p in parts), 50 * 40 - 20 * 10)

    def test_pieces_share_the_cut_edges(self) -> None:
        left, right = sorted(footprint_courtyard_parts(50, 40, 20, 10), key=lambda p: min(x for x, _ in p))

        def edges(poly: list[tuple[float, float]]) -> set[tuple[tuple[float, float], tuple[float, float]]]:
            return {(poly[k], poly[(k + 1) % len(poly)]) for k in range(len(poly))}

        shared = {(b, a) for a, b in edges(left)} & edges(right)
        assert shared == {((25.0, 15.0), (25.0, 0.0)), ((25.0, 40.0), (25.0, 25.0))}

    def test_origin(self) -> None:
        parts = footprint_courtyard_parts(50, 40, 20, 10, origin=(100, 200))
        xs = [x for p in parts for x, _ in p]
        ys = [y for p in parts for _, y in p]
        assert (min(xs), max(xs), min(ys), max(ys)) == (100, 150, 200, 240)

    def test_inner_wider_than_outer_raises(self) -> None:
        with pytest.raises(ValueError, match="inner_width"):
            footprint_courtyard_parts(20, 20, 20, 5)

    def test_inner_deeper_than_outer_raises(self) -> None:
        with pytest.raises(ValueError, match="inner_depth"):
            footprint_courtyard_parts(20, 20, 5, 20)

    @pytest.mark.parametrize(("inner_width", "inner_depth"), [(0, 10), (-20, 10), (20, 0), (20, -10)])
    def test_non_positive_inner_raises(self, inner_width: float, inner_depth: float) -> None:
        # Zero would return one piece; a negative size would silently cut a courtyard of |size|.
        with pytest.raises(ValueError, match="must be > 0"):
            footprint_courtyard_parts(50, 40, inner_width, inner_depth)


# =========================================================================
# Polygon utilities
# =========================================================================


class TestPolygonUtils:
    def test_polygon_area_signed_ccw(self) -> None:
        area = _polygon_area_signed(footprint_rectangle(10, 5))
        assert _close(area, 50.0)

    def test_classify_edge_south(self) -> None:
        # Edge from (0,0) to (10,0): travels east, outward normal is south
        assert _classify_edge_orientation((0, 0), (10, 0)) == "South"

    def test_classify_edge_east(self) -> None:
        # Edge from (10,0) to (10,10): travels north, outward normal is east
        assert _classify_edge_orientation((10, 0), (10, 10)) == "East"

    def test_classify_edge_north(self) -> None:
        # Edge from (10,10) to (0,10): travels west, outward normal is north
        assert _classify_edge_orientation((10, 10), (0, 10)) == "North"

    def test_classify_edge_west(self) -> None:
        # Edge from (0,10) to (0,0): travels south, outward normal is west
        assert _classify_edge_orientation((0, 10), (0, 0)) == "West"


# =========================================================================
# Core-perimeter splitting
# =========================================================================


class TestSplitCorePerimeter:
    def test_rectangle_produces_5_zones(self) -> None:
        fp = footprint_rectangle(50, 30)
        zones = _split_core_perimeter(fp, 4.57)
        assert len(zones) == 5  # 4 perimeter + 1 core
        suffixes = {z.name_suffix for z in zones}
        assert "Core" in suffixes
        assert any("South" in s for s in suffixes)
        assert any("East" in s for s in suffixes)
        assert any("North" in s for s in suffixes)
        assert any("West" in s for s in suffixes)

    def test_no_core_at_half_the_width(self) -> None:
        """Inset by exactly half the width: the core collapses to a point, so there is none."""
        zones = _split_core_perimeter(footprint_rectangle(10, 10), 5)
        assert [z.name_suffix for z in zones if z.name_suffix.startswith("Core")] == []

    def test_core_just_under_half_the_width(self) -> None:
        """An inset slightly less than half leaves a tiny but valid core."""
        zones = _split_core_perimeter(footprint_rectangle(10, 10), 4.9)
        core = next(z for z in zones if z.name_suffix == "Core")
        assert _polygon_area_signed(core.polygon) > 0

    def test_rectangle_core_area(self) -> None:
        fp = footprint_rectangle(50, 30)
        zones = _split_core_perimeter(fp, 5.0)
        core = next(z for z in zones if z.name_suffix == "Core")
        core_area = abs(_polygon_area_signed(core.polygon))
        # Core should be (50-10)x(30-10) = 40x20 = 800
        assert _close(core_area, 800.0)

    def test_perimeter_areas_sum(self) -> None:
        fp = footprint_rectangle(50, 30)
        zones = _split_core_perimeter(fp, 5.0)
        total_perim = sum(abs(_polygon_area_signed(z.polygon)) for z in zones if z.name_suffix != "Core")
        total = abs(_polygon_area_signed(fp))
        core = abs(_polygon_area_signed(next(z for z in zones if z.name_suffix == "Core").polygon))
        assert _close(total_perim, total - core, tol=0.1)

    def test_small_footprint_is_perimeter_only(self) -> None:
        """Footprint too small for a core → one triangular perimeter zone per edge, no core."""
        fp = footprint_rectangle(8, 8)
        zones = _split_core_perimeter(fp, 5)  # 5 m depth on 8 m: the offset vanishes at 4 m
        assert [z.name_suffix for z in zones] == [
            "Perimeter_South",
            "Perimeter_East",
            "Perimeter_North",
            "Perimeter_West",
        ]
        assert zones[0].polygon == [(0.0, 0.0), (8.0, 0.0), (4.0, 4.0)]

    def test_narrow_footprint_still_valid(self) -> None:
        """A footprint with small perimeter depth still splits correctly."""
        fp = footprint_rectangle(6, 6)
        zones = _split_core_perimeter(fp, 2)
        assert len(zones) == 5  # 4 perimeter + core

    def test_triangle_produces_4_zones(self) -> None:
        """Triangle: 3 perimeter zones + 1 core."""
        fp = [(0, 0), (30, 0), (15, 26)]  # roughly equilateral
        zones = _split_core_perimeter(fp, 3)
        assert len(zones) == 4  # 3 perimeter + 1 core

    def test_all_zone_polygons_have_positive_area(self) -> None:
        fp = footprint_rectangle(40, 25)
        zones = _split_core_perimeter(fp, ASHRAE_PERIMETER_DEPTH)
        for z in zones:
            area = abs(_polygon_area_signed(z.polygon))
            assert area > 0, f"Zone {z.name_suffix} has zero area"


# =========================================================================
# ZonedBlock dataclass
# =========================================================================


class TestZonedBlock:
    def test_validation_errors(self) -> None:
        with pytest.raises(ValueError, match="at least 3"):
            ZonedBlock(name="X", footprint=[(0, 0)], floor_to_floor=3)

        with pytest.raises(ValueError, match="positive"):
            ZonedBlock(name="X", footprint=[(0, 0), (1, 0), (1, 1)], floor_to_floor=0)

        with pytest.raises(ValueError, match="num_stories"):
            ZonedBlock(name="X", footprint=[(0, 0), (1, 0), (1, 1)], floor_to_floor=3, num_stories=0)

        with pytest.raises(ValueError, match="perimeter_depth"):
            ZonedBlock(
                name="X",
                footprint=[(0, 0), (1, 0), (1, 1)],
                floor_to_floor=3,
                perimeter_depth=-1,
            )

        with pytest.raises(ValueError, match="custom_zones"):
            ZonedBlock(
                name="X",
                footprint=[(0, 0), (1, 0), (1, 1)],
                floor_to_floor=3,
                zoning=ZoningScheme.CUSTOM,
            )

    def test_height(self) -> None:
        block = ZonedBlock(
            name="Box",
            footprint=footprint_rectangle(10, 8),
            floor_to_floor=3,
            num_stories=2,
        )
        assert block.height == 6.0

    def test_floor_area_rectangle(self) -> None:
        block = ZonedBlock(
            name="Box",
            footprint=footprint_rectangle(10, 8),
            floor_to_floor=3,
        )
        assert _close(block.floor_area, 80.0)

    def test_floor_area_triangle(self) -> None:
        block = ZonedBlock(
            name="Tri",
            footprint=[(0, 0), (10, 0), (5, 8)],
            floor_to_floor=3,
        )
        assert _close(block.floor_area, 40.0)

    def test_floor_area_l_shape(self) -> None:
        fp = footprint_l_shape(width=20, depth=10, wing_width=10, wing_depth=10)
        block = ZonedBlock(name="L", footprint=fp, floor_to_floor=3)
        # L area = 20*10 + 10*10 = 300
        assert _close(block.floor_area, 300.0)

    def test_total_floor_area(self) -> None:
        block = ZonedBlock(
            name="Box",
            footprint=footprint_rectangle(10, 8),
            floor_to_floor=3,
            num_stories=2,
        )
        assert _close(block.total_floor_area, 160.0)

    def test_by_storey_single_story(self) -> None:
        doc = new_document()
        block = ZonedBlock(
            name="Office",
            footprint=footprint_rectangle(50, 30),
            floor_to_floor=3.5,
            zoning=ZoningScheme.BY_STOREY,
        )
        block.build(doc)
        assert len(doc["Zone"]) == 1
        assert doc["Zone"]["Office"] is not None

    def test_by_storey_multi_story(self) -> None:
        doc = new_document()
        block = ZonedBlock(
            name="Tower",
            footprint=footprint_rectangle(20, 20),
            floor_to_floor=3,
            num_stories=5,
            zoning=ZoningScheme.BY_STOREY,
        )
        block.build(doc)
        assert len(doc["Zone"]) == 5


# =========================================================================
# BY_STOREY zoning (via create_block)
# =========================================================================


class TestByStorey:
    def test_single_story(self) -> None:
        doc = new_document()
        objs = create_block(
            doc,
            "Box",
            footprint_rectangle(10, 8),
            floor_to_floor=3,
        )
        assert len(doc["Zone"]) == 1
        # 4 walls + floor + roof = 6 surfaces
        assert len(doc["BuildingSurface:Detailed"]) == 6
        # 1 zone + 6 surfaces
        assert len(objs) == 7

    def test_multi_story(self) -> None:
        doc = new_document()
        create_block(
            doc,
            "Stack",
            footprint_rectangle(10, 10),
            floor_to_floor=3,
            num_stories=3,
        )
        assert len(doc["Zone"]) == 3
        # 3 * (4 walls + floor + ceiling/roof) = 18
        assert len(doc["BuildingSurface:Detailed"]) == 18

    def test_ground_floor_bc(self) -> None:
        doc = new_document()
        create_block(doc, "B", footprint_rectangle(10, 10), floor_to_floor=3)
        floor = doc.getobject("BuildingSurface:Detailed", "B Floor")
        assert floor is not None
        assert floor.outside_boundary_condition == "Ground"

    def test_roof_bc(self) -> None:
        doc = new_document()
        create_block(doc, "B", footprint_rectangle(10, 10), floor_to_floor=3)
        roof = doc.getobject("BuildingSurface:Detailed", "B Roof")
        assert roof is not None
        assert roof.surface_type == "Roof"
        assert roof.outside_boundary_condition == "Outdoors"

    def test_inter_story_boundary(self) -> None:
        doc = new_document()
        create_block(
            doc,
            "T",
            footprint_rectangle(10, 10),
            floor_to_floor=3,
            num_stories=2,
        )
        ceil = doc.getobject("BuildingSurface:Detailed", "T Story 1 Ceiling")
        assert ceil is not None
        assert ceil.outside_boundary_condition == "Surface"
        assert ceil.outside_boundary_condition_object == "T Story 2 Floor"

        floor2 = doc.getobject("BuildingSurface:Detailed", "T Story 2 Floor")
        assert floor2 is not None
        assert floor2.outside_boundary_condition == "Surface"
        assert floor2.outside_boundary_condition_object == "T Story 1 Ceiling"


# =========================================================================
# CORE_PERIMETER zoning (via create_block)
# =========================================================================


class TestCorePerimeter:
    def test_single_story_5_zones(self) -> None:
        doc = new_document()
        create_block(
            doc,
            "Office",
            footprint_rectangle(50, 30),
            floor_to_floor=3.5,
            zoning=ZoningScheme.CORE_PERIMETER,
        )
        assert len(doc["Zone"]) == 5

    def test_zone_names(self) -> None:
        doc = new_document()
        create_block(
            doc,
            "Office",
            footprint_rectangle(50, 30),
            floor_to_floor=3.5,
            zoning=ZoningScheme.CORE_PERIMETER,
        )
        zone_names = {z.name for z in doc["Zone"]}
        assert "Office Core" in zone_names
        assert any("Perimeter_South" in n for n in zone_names)
        assert any("Perimeter_East" in n for n in zone_names)
        assert any("Perimeter_North" in n for n in zone_names)
        assert any("Perimeter_West" in n for n in zone_names)

    def test_multi_story_zone_count(self) -> None:
        doc = new_document()
        create_block(
            doc,
            "Office",
            footprint_rectangle(50, 30),
            floor_to_floor=3.5,
            num_stories=3,
            zoning=ZoningScheme.CORE_PERIMETER,
        )
        assert len(doc["Zone"]) == 15  # 5 zones * 3 stories

    def test_multi_story_zone_names(self) -> None:
        doc = new_document()
        create_block(
            doc,
            "O",
            footprint_rectangle(50, 30),
            floor_to_floor=3.5,
            num_stories=2,
            zoning=ZoningScheme.CORE_PERIMETER,
        )
        zone_names = {z.name for z in doc["Zone"]}
        assert "O Story 1 Core" in zone_names
        assert "O Story 2 Core" in zone_names

    def test_custom_perimeter_depth(self) -> None:
        """A larger perimeter depth means a smaller core."""
        doc1 = new_document()
        create_block(
            doc1,
            "A",
            footprint_rectangle(50, 30),
            floor_to_floor=3,
            zoning=ZoningScheme.CORE_PERIMETER,
            perimeter_depth=3.0,
        )
        doc2 = new_document()
        create_block(
            doc2,
            "A",
            footprint_rectangle(50, 30),
            floor_to_floor=3,
            zoning=ZoningScheme.CORE_PERIMETER,
            perimeter_depth=6.0,
        )
        core1_floor = [
            s
            for s in doc1["BuildingSurface:Detailed"]
            if (getattr(s, "zone_name", "") or "") == "A Core"
            and (getattr(s, "surface_type", "") or "").upper() == "FLOOR"
        ]
        core2_floor = [
            s
            for s in doc2["BuildingSurface:Detailed"]
            if (getattr(s, "zone_name", "") or "") == "A Core"
            and (getattr(s, "surface_type", "") or "").upper() == "FLOOR"
        ]
        area1 = calculate_surface_area(core1_floor[0])
        area2 = calculate_surface_area(core2_floor[0])
        assert area1 > area2

    def test_inter_story_boundary_core(self) -> None:
        """Core zone ceilings/floors are paired across stories."""
        doc = new_document()
        create_block(
            doc,
            "O",
            footprint_rectangle(50, 30),
            floor_to_floor=3.5,
            num_stories=2,
            zoning=ZoningScheme.CORE_PERIMETER,
        )
        ceil = doc.getobject("BuildingSurface:Detailed", "O Story 1 Core Ceiling")
        assert ceil is not None
        assert ceil.outside_boundary_condition == "Surface"
        assert ceil.outside_boundary_condition_object == "O Story 2 Core Floor"

    @pytest.mark.filterwarnings("error")
    def test_small_footprint_is_perimeter_only(self) -> None:
        """Footprint too small for a core → four perimeter zones per floor, no warning."""
        doc = new_document()
        create_block(
            doc,
            "Tiny",
            footprint_rectangle(8, 8),
            floor_to_floor=3,
            zoning=ZoningScheme.CORE_PERIMETER,
            perimeter_depth=5,
        )
        assert sorted(z.name for z in doc["Zone"]) == [
            "Tiny Perimeter_East",
            "Tiny Perimeter_North",
            "Tiny Perimeter_South",
            "Tiny Perimeter_West",
        ]


# =========================================================================
# CORE_PERIMETER zoning of convex and concave footprints
# =========================================================================

_SPLITTABLE_FOOTPRINTS: dict[str, list[tuple[float, float]]] = {
    "rectangle": footprint_rectangle(50, 30),
    "triangle": [(0.0, 0.0), (30.0, 0.0), (15.0, 26.0)],
    "L": footprint_l_shape(40, 15, 15, 15),
    "U": footprint_u_shape(40, 30, 14, 15),
    "H": footprint_h_shape(40, 30, 14, 8),
    "T": footprint_t_shape(15, 15, 40, 12),
    # A vertex midway along the south facade, as one placed to meet a neighbouring block.
    "L-collinear-vertex": [(0.0, 0.0), (20.0, 0.0), *footprint_l_shape(40, 15, 15, 15)[1:]],
}
_EACH_FOOTPRINT = pytest.mark.parametrize("fp", list(_SPLITTABLE_FOOTPRINTS.values()), ids=list(_SPLITTABLE_FOOTPRINTS))
_NARROW_L = footprint_l_shape(40, 5, 15, 15)
# Two squares that touch at one corner: the footprint is not simple.
_TOUCHING = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (20.0, 10.0), (20.0, 20.0), (10.0, 20.0), (10.0, 10.0), (0.0, 10.0)]


def _walls(doc: IDFDocument, boundary: str) -> list[IDFObject]:
    return [w for w in _surfaces(doc, "Wall") if w.outside_boundary_condition == boundary]


def _build_touching_with_create_block(doc: IDFDocument) -> None:
    create_block(doc, "Touching", _TOUCHING, 3, 2, zoning=ZoningScheme.CORE_PERIMETER, perimeter_depth=3)


def _build_touching_with_zoned_block(doc: IDFDocument) -> None:
    ZonedBlock("Touching", _TOUCHING, 3, 2, zoning=ZoningScheme.CORE_PERIMETER, perimeter_depth=3).build(doc)


class TestCorePerimeterSplit:
    """Convex and concave (L, U, H, T) footprints get a core and one perimeter zone per edge (#375)."""

    @staticmethod
    def _build(fp: list[tuple[float, float]], num_stories: int = 1) -> IDFDocument:
        doc = new_document()
        create_block(doc, "B", fp, 3, num_stories, zoning=ZoningScheme.CORE_PERIMETER, perimeter_depth=3)
        return doc

    def test_issue_example_gives_six_perimeter_zones_and_a_core(self) -> None:
        doc = new_document()
        create_block(
            doc, "Office", _SPLITTABLE_FOOTPRINTS["L"], 3.5, zoning=ZoningScheme.CORE_PERIMETER, perimeter_depth=3
        )
        names = [z.name for z in doc["Zone"]]
        assert len(names) == 7
        assert "Office Core" in names
        assert sum("Perimeter" in n for n in names) == 6

    @_EACH_FOOTPRINT
    def test_zone_per_edge_plus_core(self, fp: list[tuple[float, float]]) -> None:
        names = [z.name for z in self._build(fp)["Zone"]]
        assert len(names) == len(fp) + 1
        assert names.count("B Core") == 1
        assert all(n.startswith("B Perimeter_") for n in names if n != "B Core")

    @_EACH_FOOTPRINT
    def test_floor_area_conserved(self, fp: list[tuple[float, float]]) -> None:
        floors = _surfaces(self._build(fp, num_stories=2), "Floor")
        assert len(floors) == 2 * (len(fp) + 1)
        assert all(calculate_surface_area(f) > 0 for f in floors)
        assert _close(sum(calculate_surface_area(f) for f in floors), 2 * polygon_area_2d(fp), tol=1e-6)

    @_EACH_FOOTPRINT
    def test_exterior_walls_preserved(self, fp: list[tuple[float, float]]) -> None:
        """Every footprint edge is one exterior wall, one per perimeter zone; the core has none."""
        doc = self._build(fp)
        exterior = _walls(doc, "Outdoors")
        perimeter_zones = {z.name for z in doc["Zone"] if z.name != "B Core"}
        assert len(exterior) == len(fp)
        assert {w.zone_name for w in exterior} == perimeter_zones
        perimeter = sum(math.dist(fp[i], fp[(i + 1) % len(fp)]) for i in range(len(fp)))
        assert _close(sum(calculate_surface_area(w) for w in exterior), perimeter * 3, tol=1e-6)

    @_EACH_FOOTPRINT
    def test_interior_walls_paired(self, fp: list[tuple[float, float]]) -> None:
        doc = self._build(fp)
        interior = _walls(doc, "Surface")
        # Each perimeter zone touches the core and both neighbouring perimeter zones.
        assert len(interior) == 4 * len(fp)
        for wall in interior:
            partner = doc.getobject("BuildingSurface:Detailed", wall.outside_boundary_condition_object)
            assert partner is not None
            assert partner.outside_boundary_condition_object == wall.name
            assert partner.zone_name != wall.zone_name
            assert _vertex_key(partner) == _vertex_key(wall)

    @_EACH_FOOTPRINT
    def test_zones_do_not_overlap(self, fp: list[tuple[float, float]]) -> None:
        _assert_tiles(fp, _split_core_perimeter(fp, 3))

    @pytest.mark.parametrize(
        "fp",
        [
            pytest.param([(0.0, 0.0), (30.0, 0.0), (30.0, 20.0), (10.0, -5.0), (0.0, 20.0)], id="self-intersecting"),
            pytest.param(_TOUCHING, id="touching-itself"),
        ],
    )
    def test_falls_back_with_warning(self, fp: list[tuple[float, float]]) -> None:
        with pytest.warns(UserWarning, match="one zone per story") as record:
            zones = _split_core_perimeter(fp, 1)
        assert len(record) == 1
        assert zones == [ZoneFootprint("Whole", fp)]

    @pytest.mark.parametrize("direction", ["Counterclockwise", "Clockwise"])
    @pytest.mark.parametrize("corner", ["UpperLeftCorner", "LowerLeftCorner", "LowerRightCorner", "UpperRightCorner"])
    def test_surfaces_follow_global_geometry_rules(self, corner: str, direction: str) -> None:
        """Under every GlobalGeometryRules convention, every surface faces out and walls start at the right corner."""
        doc = new_document()
        rules = doc["GlobalGeometryRules"].first()
        assert rules is not None
        rules.starting_vertex_position = corner
        rules.vertex_entry_direction = direction
        fp = _SPLITTABLE_FOOTPRINTS["H"]
        create_block(doc, "B", fp, 3, 2, zoning=ZoningScheme.CORE_PERIMETER, perimeter_depth=3)
        # EnergyPlus reads clockwise-entered vertices in reverse, so the outward normal flips with them.
        sign = -1.0 if direction == "Clockwise" else 1.0

        def outward(surface: IDFObject) -> tuple[float, float, float]:
            poly = get_surface_coords(surface)
            assert poly is not None
            n = poly.normal
            return (sign * n.x, sign * n.y, sign * n.z)

        surfaces = list(doc["BuildingSurface:Detailed"])
        assert len(surfaces) == 2 * (len(fp) + 1) * 2 + 2 * 4 * len(fp) + 2 * len(fp)  # floors+ceilings, walls
        for s in surfaces:
            nx, ny, nz = outward(s)
            if s.surface_type == "Floor":
                assert nz == pytest.approx(-1.0)
            elif s.surface_type in ("Ceiling", "Roof"):
                assert nz == pytest.approx(1.0)
            else:
                poly = get_surface_coords(s)
                assert poly is not None
                assert nz == pytest.approx(0.0, abs=1e-9)
                if s.outside_boundary_condition == "Outdoors":
                    cx = sum(v.x for v in poly.vertices) / poly.num_vertices
                    cy = sum(v.y for v in poly.vertices) / poly.num_vertices
                    assert not _point_in_polygon_2d((cx + 0.01 * nx, cy + 0.01 * ny), fp), s.name
                # Seen from outside (looking along -n with z up), "right" is (-ny, nx).
                along = [v.x * -ny + v.y * nx for v in poly.vertices]
                heights = [v.z for v in poly.vertices]
                first = poly.vertices[0]
                assert first.z == pytest.approx(max(heights) if corner.startswith("Upper") else min(heights))
                assert first.x * -ny + first.y * nx == pytest.approx(min(along) if "Left" in corner else max(along))
            if s.outside_boundary_condition == "Surface":
                partner = doc.getobject("BuildingSurface:Detailed", s.outside_boundary_condition_object)
                assert partner is not None
                assert outward(partner) == pytest.approx((-nx, -ny, -nz), abs=1e-9)

    @pytest.mark.parametrize("build", [_build_touching_with_create_block, _build_touching_with_zoned_block])
    def test_fallback_warning_points_at_the_caller(self, build: Callable[[IDFDocument], None]) -> None:
        doc = new_document()
        with pytest.warns(UserWarning, match="block 'Touching' as one zone per story") as record:
            build(doc)
        assert len(record) == 1
        assert record[0].filename == __file__
        assert len(doc["Zone"]) == 2

    @_EACH_FOOTPRINT
    def test_split_matches_the_reference_bit_for_bit(self, fp: list[tuple[float, float]]) -> None:
        """Where the inset has no event, the zones are the earlier trapezoids and core, bit for bit."""
        reference = _reference_quad_split(fp, 3)
        assert reference is not None
        assert _split_core_perimeter(fp, 3) == reference


# =========================================================================
# CORE_PERIMETER zoning of narrow wings, split cores and footprints too small for a core
# =========================================================================

# A wing 4 m wide and a 3 m perimeter: the wing is perimeter zones only (worked by hand).
_WING_L = [(0.0, 0.0), (20.0, 0.0), (20.0, 4.0), (10.0, 4.0), (10.0, 10.0), (0.0, 10.0)]
# Two 10 m bars joined by a 2 m connector: a 3 m perimeter splits the core in two.
_SPLIT_H = [
    (0.0, 0.0),
    (10.0, 0.0),
    (10.0, 14.0),
    (18.0, 14.0),
    (18.0, 0.0),
    (28.0, 0.0),
    (28.0, 30.0),
    (18.0, 30.0),
    (18.0, 16.0),
    (10.0, 16.0),
    (10.0, 30.0),
    (0.0, 30.0),
]

# (footprint, perimeter depth, number of cores)
_SKELETON_CASES: dict[str, tuple[list[tuple[float, float]], float, int]] = {
    "L-narrow-wing": (_NARROW_L, 3, 1),
    "L-wing-exactly-twice-depth": (footprint_l_shape(40, 6, 15, 15), 3, 1),
    "L-hand-worked": (_WING_L, 3, 1),
    "U-narrow-arms": (footprint_u_shape(40, 30, 32, 15), 3, 1),
    "U-arms-collapse": (footprint_u_shape(40, 30, 14, 15), 14, 0),
    "T-narrow-stem": (footprint_t_shape(5, 20, 40, 12), 3, 1),
    "H-core-splits": (footprint_h_shape(40, 20, 14, 7.5), 3, 2),
    "H-core-pinched": (footprint_h_shape(40, 20, 14, 7), 3, 2),
    "H-hand-worked": (_SPLIT_H, 3, 2),
    "rectangle-too-small": (footprint_rectangle(8, 8), 5, 0),
    "strip": (footprint_rectangle(40, 4), 3, 0),
}
_EACH_SKELETON_CASE = pytest.mark.parametrize(
    ("fp", "depth", "cores"), list(_SKELETON_CASES.values()), ids=list(_SKELETON_CASES)
)


def _assert_tiles(fp: list[tuple[float, float]], zones: list[ZoneFootprint]) -> None:
    """The zones tile *fp*: same area, each sample point in exactly one zone, shared edges paired."""
    assert all(_polygon_area_signed(z.polygon) > 0 for z in zones)
    assert _close(sum(_polygon_area_signed(z.polygon) for z in zones), _polygon_area_signed(fp), tol=1e-6)
    x0, x1 = min(x for x, _ in fp), max(x for x, _ in fp)
    y0, y1 = min(y for _, y in fp), max(y for _, y in fp)
    steps = 20
    for i, j in itertools.product(range(steps), repeat=2):
        pt = (x0 + (x1 - x0) * (i + 0.37) / steps, y0 + (y1 - y0) * (j + 0.61) / steps)
        assert sum(_point_in_polygon_2d(pt, z.polygon) for z in zones) == int(_point_in_polygon_2d(pt, fp)), pt
    # Every zone edge is a footprint edge or has its exact reverse in another zone: no T-junctions.
    edges = [
        (z.name_suffix, z.polygon[k], z.polygon[(k + 1) % len(z.polygon)]) for z in zones for k in range(len(z.polygon))
    ]
    owner = {(p, q): name for name, p, q in edges}
    assert len(owner) == len(edges)
    outer = {(fp[k], fp[(k + 1) % len(fp)]) for k in range(len(fp))}
    for name, p, q in edges:
        if (p, q) in outer:
            assert (q, p) not in owner
        else:
            assert owner.get((q, p)) not in (None, name), (name, p, q)


class TestCorePerimeterSkeleton:
    """Wings narrower than twice the depth are perimeter zones only; a narrow connector splits the core."""

    @staticmethod
    def _build(fp: list[tuple[float, float]], depth: float, num_stories: int = 1) -> IDFDocument:
        doc = new_document()
        create_block(doc, "B", fp, 3, num_stories, zoning=ZoningScheme.CORE_PERIMETER, perimeter_depth=depth)
        return doc

    def test_narrow_wing_is_perimeter_only(self) -> None:
        zones = {z.name_suffix: z.polygon for z in _split_core_perimeter(_WING_L, 3)}
        assert zones == {
            "Perimeter_South": [(0.0, 0.0), (20.0, 0.0), (18.0, 2.0), (8.0, 2.0), (7.0, 3.0), (3.0, 3.0)],
            "Perimeter_East_1": [(20.0, 0.0), (20.0, 4.0), (18.0, 2.0)],
            "Perimeter_North_1": [(20.0, 4.0), (10.0, 4.0), (8.0, 2.0), (18.0, 2.0)],
            "Perimeter_East_2": [(10.0, 4.0), (10.0, 10.0), (7.0, 7.0), (7.0, 3.0), (8.0, 2.0)],
            "Perimeter_North_2": [(10.0, 10.0), (0.0, 10.0), (3.0, 7.0), (7.0, 7.0)],
            "Perimeter_West": [(0.0, 10.0), (0.0, 0.0), (3.0, 3.0), (3.0, 7.0)],
            "Core": [(3.0, 3.0), (7.0, 3.0), (7.0, 7.0), (3.0, 7.0)],
        }

    def test_split_core_gives_two_cores(self) -> None:
        zones = {z.name_suffix: z.polygon for z in _split_core_perimeter(_SPLIT_H, 3)}
        assert zones["Core_1"] == [(3.0, 3.0), (7.0, 3.0), (7.0, 15.0), (7.0, 27.0), (3.0, 27.0)]
        assert zones["Core_2"] == [(21.0, 15.0), (21.0, 3.0), (25.0, 3.0), (25.0, 27.0), (21.0, 27.0)]
        # The connector's walls are perimeter zones of their own, from bar to bar.
        assert zones["Perimeter_South_2"] == [(10.0, 14.0), (18.0, 14.0), (19.0, 15.0), (9.0, 15.0)]
        assert "Core" not in zones

    @_EACH_SKELETON_CASE
    @pytest.mark.filterwarnings("error")
    def test_zone_per_edge_plus_cores(self, fp: list[tuple[float, float]], depth: float, cores: int) -> None:
        names = [z.name for z in self._build(fp, depth)["Zone"]]
        perimeter = [n for n in names if n.startswith("B Perimeter_")]
        assert len(perimeter) == len(fp)
        expected = ["B Core"] if cores == 1 else [f"B Core_{k + 1}" for k in range(cores)]
        assert sorted(set(names) - set(perimeter)) == expected

    @_EACH_SKELETON_CASE
    def test_zones_tile_the_footprint(self, fp: list[tuple[float, float]], depth: float, cores: int) -> None:
        _assert_tiles(fp, _split_core_perimeter(fp, depth))

    @_EACH_SKELETON_CASE
    def test_walls_paired_and_floor_area_conserved(
        self, fp: list[tuple[float, float]], depth: float, cores: int
    ) -> None:
        doc = self._build(fp, depth, num_stories=2)
        floors = _surfaces(doc, "Floor")
        assert _close(sum(calculate_surface_area(f) for f in floors), 2 * polygon_area_2d(fp), tol=1e-6)
        exterior = _walls(doc, "Outdoors")
        assert len(exterior) == 2 * len(fp)
        for wall in _walls(doc, "Surface"):
            partner = doc.getobject("BuildingSurface:Detailed", wall.outside_boundary_condition_object)
            assert partner is not None
            assert partner.outside_boundary_condition_object == wall.name
            assert partner.zone_name != wall.zone_name
            assert _vertex_key(partner) == _vertex_key(wall)

    def test_zone_within_a_millimetre_of_itself_falls_back(self) -> None:
        """A spiky outline whose skeleton gives a zone pinched below 1 mm keeps one zone per story."""
        fp = [
            (14.038, 2.74),
            (14.048, 4.886),
            (3.035, 6.03),
            (-1.643, 11.302),
            (-5.728, 7.58),
            (-3.205, 17.11),
            (-9.118, 9.383),
            (-9.871, 3.68),
            (-16.234, -4.635),
            (-15.26, -8.442),
            (5.307, -5.832),
            (17.752, -4.874),
            (15.223, -3.646),
        ]
        assert _core_perimeter_skeleton(fp, 3) is None
        with pytest.warns(UserWarning, match="one zone per story"):
            assert _split_core_perimeter(fp, 3) == [ZoneFootprint("Whole", fp)]

    def test_skeleton_error_gives_no_split(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def fail(*_: object) -> None:
            raise SkeletonError

        monkeypatch.setattr(zoning, "truncated_skeleton", fail)
        assert _core_perimeter_skeleton(_WING_L, 3) is None

    def test_split_cores_stack_between_stories(self) -> None:
        doc = self._build(_SPLIT_H, 3, num_stories=2)
        for k in (1, 2):
            ceiling = doc.getobject("BuildingSurface:Detailed", f"B Story 1 Core_{k} Ceiling")
            assert ceiling is not None
            assert ceiling.outside_boundary_condition_object == f"B Story 2 Core_{k} Floor"


def _random_orthogonal_footprint(rng: random.Random) -> list[tuple[float, float]] | None:
    """Outline of a random union of grid cells, or ``None`` if it has a hole or a pinch."""
    k, cell = rng.randint(2, 6), rng.choice([3.0, 4.0, 6.0, 9.14])
    cells = {(i, j) for i in range(k) for j in range(k) if rng.random() < 0.6}
    if not cells:
        return None
    start = min(cells)
    shape, stack = {start}, [start]
    while stack:
        i, j = stack.pop()
        for nb in ((i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1)):
            if nb in cells and nb not in shape:
                shape.add(nb)
                stack.append(nb)
    loop = _cells_outline(shape)
    if loop is None:
        return None
    # Keep corners, and now and then a vertex between collinear edges.
    corners = [
        loop[t]
        for t in range(len(loop))
        if (loop[t - 1][0] != loop[(t + 1) % len(loop)][0] and loop[t - 1][1] != loop[(t + 1) % len(loop)][1])
        or rng.random() < 0.1
    ]
    theta = rng.choice([0.0, 0.3, math.pi / 6])
    c, s = math.cos(theta), math.sin(theta)
    return [(x * cell * c - y * cell * s, x * cell * s + y * cell * c) for x, y in corners]


def _cells_outline(shape: set[tuple[int, int]]) -> list[tuple[int, int]] | None:
    """Counter-clockwise outline of a connected set of grid cells, or ``None`` if it has a hole or a pinch."""
    succ: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for i, j in shape:
        sides = [
            ((i, j), (i + 1, j), (i, j - 1)),
            ((i + 1, j), (i + 1, j + 1), (i + 1, j)),
            ((i + 1, j + 1), (i, j + 1), (i, j + 1)),
            ((i, j + 1), (i, j), (i - 1, j)),
        ]
        for a, b, nb in sides:
            if nb not in shape:
                succ.setdefault(a, []).append(b)
    if any(len(v) > 1 for v in succ.values()):
        return None
    start = min(shape)
    loop = [start]
    while (nxt := succ[loop[-1]][0]) != start:
        loop.append(nxt)
    return loop if len(loop) == len(succ) else None


def _random_star_footprint(rng: random.Random) -> list[tuple[float, float]]:
    angles = sorted(rng.uniform(0, 2 * math.pi) for _ in range(rng.randint(3, 12)))
    return [(20 * rng.uniform(0.3, 1) * math.cos(a), 20 * rng.uniform(0.3, 1) * math.sin(a)) for a in angles]


class TestCorePerimeterProperties:
    @pytest.mark.parametrize("seed", range(4))
    def test_random_footprints_tile_and_match_the_reference(self, seed: int) -> None:
        """Random simple footprints and depths: the zones tile the footprint, and match the reference where it splits."""
        rng = random.Random(seed)  # noqa: S311 - reproducible test data, not cryptography
        checked = 0
        while checked < 60:
            star = checked % 2 == 0
            fp = _random_star_footprint(rng) if star else _random_orthogonal_footprint(rng)
            if fp is None or _polygon_area_signed(fp) <= 0 or not _polygon_is_simple(fp, 1e-3):
                continue
            checked += 1
            depth = rng.choice([1.5, 2.0, 3.0, 4.57, 6.0, 30.0])
            reference = _reference_quad_split(fp, depth)
            zones = _core_perimeter_skeleton(fp, depth)
            if zones is None:
                # Only a very spiky star outline may have a zone come within 1 mm of itself.
                assert star
                continue
            _assert_tiles(fp, zones)
            assert [z.name_suffix for z in zones[: len(fp)]] == _perimeter_suffixes(fp)
            if reference is not None:
                assert zones == reference


# =========================================================================
# CUSTOM zoning
# =========================================================================


class TestCustomZoning:
    def test_custom_zones(self) -> None:
        doc = new_document()
        custom = [
            ZoneFootprint("East_Wing", [(0, 0), (10, 0), (10, 10), (0, 10)]),
            ZoneFootprint("West_Wing", [(10, 0), (20, 0), (20, 10), (10, 10)]),
        ]
        create_block(
            doc,
            "Building",
            footprint_rectangle(20, 10),
            floor_to_floor=3,
            zoning=ZoningScheme.CUSTOM,
            custom_zones=custom,
        )
        assert len(doc["Zone"]) == 2
        zone_names = {z.name for z in doc["Zone"]}
        assert "Building East_Wing" in zone_names
        assert "Building West_Wing" in zone_names


# =========================================================================
# Air boundary support
# =========================================================================


class TestAirBoundary:
    def test_air_boundary_created(self) -> None:
        doc = new_document()
        create_block(
            doc,
            "Open",
            footprint_rectangle(50, 30),
            floor_to_floor=3,
            zoning=ZoningScheme.CORE_PERIMETER,
            air_boundary=True,
        )
        # Construction:AirBoundary object should exist
        air_boundaries = list(doc["Construction:AirBoundary"])
        assert len(air_boundaries) == 1

    def test_interior_walls_use_air_boundary(self) -> None:
        doc = new_document()
        create_block(
            doc,
            "Open",
            footprint_rectangle(50, 30),
            floor_to_floor=3,
            zoning=ZoningScheme.CORE_PERIMETER,
            air_boundary=True,
        )
        interior_walls = [
            s
            for s in doc["BuildingSurface:Detailed"]
            if (getattr(s, "surface_type", "") or "").upper() == "WALL"
            and (getattr(s, "outside_boundary_condition", "") or "").upper() == "SURFACE"
        ]
        for wall in interior_walls:
            assert wall.construction_name == "Air Boundary"

    def test_exterior_walls_not_air_boundary(self) -> None:
        doc = new_document()
        create_block(
            doc,
            "Open",
            footprint_rectangle(50, 30),
            floor_to_floor=3,
            zoning=ZoningScheme.CORE_PERIMETER,
            air_boundary=True,
        )
        exterior_walls = [
            s
            for s in doc["BuildingSurface:Detailed"]
            if (getattr(s, "surface_type", "") or "").upper() == "WALL"
            and (getattr(s, "outside_boundary_condition", "") or "").upper() == "OUTDOORS"
        ]
        for wall in exterior_walls:
            assert wall.construction_name != "Air Boundary"

    def test_no_air_boundary_by_default(self) -> None:
        doc = new_document()
        create_block(
            doc,
            "B",
            footprint_rectangle(50, 30),
            floor_to_floor=3,
            zoning=ZoningScheme.CORE_PERIMETER,
        )
        assert len(list(doc["Construction:AirBoundary"])) == 0

    def test_air_boundary_still_works_on_9_2(self) -> None:
        doc = new_document(version=(9, 2, 0))
        create_block(
            doc,
            "Open",
            footprint_rectangle(50, 30),
            floor_to_floor=3,
            zoning=ZoningScheme.CORE_PERIMETER,
            air_boundary=True,
        )
        assert len(list(doc["Construction:AirBoundary"])) == 1

    @pytest.mark.parametrize("version", [(8, 9, 0), (9, 1, 0)])
    def test_air_boundary_before_9_2_raises_without_adding(self, version: tuple[int, int, int]) -> None:
        doc = new_document(version=version)
        before = len(list(doc.all_objects))
        with pytest.raises(ValueError, match=r"Construction:AirBoundary.*added in 9\.2"):
            create_block(
                doc,
                "Open",
                footprint_rectangle(50, 30),
                floor_to_floor=3,
                zoning=ZoningScheme.CORE_PERIMETER,
                air_boundary=True,
            )
        assert len(list(doc.all_objects)) == before

    def test_air_boundary_before_9_2_raises_without_a_schema(self) -> None:
        doc = IDFDocument(version=(9, 1, 0))
        with pytest.raises(ValueError, match="Construction:AirBoundary"):
            create_block(doc, "Open", footprint_rectangle(50, 30), floor_to_floor=3, air_boundary=True)
        assert not list(doc.all_objects)

    def test_courtyard_air_boundary_before_9_2_raises(self) -> None:
        doc = new_document(version=(9, 1, 0))
        before = len(list(doc.all_objects))
        with pytest.raises(ValueError, match="Construction:AirBoundary"):
            create_courtyard_block(
                doc,
                "Court",
                footprint_rectangle(50, 40),
                [footprint_rectangle(20, 10, origin=(15, 15))],
                floor_to_floor=3,
                air_boundary=True,
            )
        assert len(list(doc.all_objects)) == before


# =========================================================================
# Default perimeter depth
# =========================================================================


class TestDefaultPerimeterDepth:
    def test_ashrae_default(self) -> None:
        assert _close(ASHRAE_PERIMETER_DEPTH, 4.57, tol=0.01)

    def test_default_used_by_create_block(self) -> None:
        """Verify the default perimeter depth is ASHRAE 4.57 m."""
        doc = new_document()
        fp = footprint_rectangle(50, 30)
        create_block(
            doc,
            "B",
            fp,
            floor_to_floor=3,
            zoning=ZoningScheme.CORE_PERIMETER,
        )
        # With 4.57m depth on 50x30: core = (50-2*4.57)x(30-2*4.57)
        core_floors = [
            s
            for s in doc["BuildingSurface:Detailed"]
            if (getattr(s, "zone_name", "") or "") == "B Core"
            and (getattr(s, "surface_type", "") or "").upper() == "FLOOR"
        ]
        assert len(core_floors) == 1
        core_area = calculate_surface_area(core_floors[0])
        expected = (50 - 2 * 4.57) * (30 - 2 * 4.57)
        assert _close(core_area, expected, tol=1.0)


# =========================================================================
# Wall geometry correctness
# =========================================================================


class TestWallGeometry:
    def test_exterior_wall_area(self) -> None:
        doc = new_document()
        create_block(
            doc,
            "B",
            footprint_rectangle(10, 8),
            floor_to_floor=3,
        )
        south_wall = doc.getobject("BuildingSurface:Detailed", "B Wall 1")
        assert south_wall is not None
        area = calculate_surface_area(south_wall)
        # Edge (0,0)→(10,0), height 3 → 30 m²
        assert _close(area, 30.0, tol=0.1)

    def test_wall_height(self) -> None:
        doc = new_document()
        create_block(
            doc,
            "B",
            footprint_rectangle(10, 8),
            floor_to_floor=4.2,
        )
        wall = doc.getobject("BuildingSurface:Detailed", "B Wall 1")
        assert wall is not None
        coords = get_surface_coords(wall)
        assert coords is not None
        z_values = sorted({v.z for v in coords.vertices})
        assert _close(z_values[0], 0.0)
        assert _close(z_values[1], 4.2)

    def test_core_perimeter_wall_heights(self) -> None:
        """All walls in core-perimeter mode should have correct height."""
        doc = new_document()
        create_block(
            doc,
            "B",
            footprint_rectangle(50, 30),
            floor_to_floor=3,
            zoning=ZoningScheme.CORE_PERIMETER,
        )
        for s in doc["BuildingSurface:Detailed"]:
            st = (getattr(s, "surface_type", "") or "").upper()
            if st != "WALL":
                continue
            coords = get_surface_coords(s)
            assert coords is not None
            z_vals = sorted({v.z for v in coords.vertices})
            assert len(z_vals) == 2
            assert _close(z_vals[1] - z_vals[0], 3.0, tol=0.01)


# =========================================================================
# Footprint generator origin support
# =========================================================================


class TestOriginSupport:
    def test_rectangle_origin(self) -> None:
        fp = footprint_rectangle(10, 5, origin=(100, 200))
        assert fp[0] == (100.0, 200.0)
        assert fp[2] == (110.0, 205.0)

    def test_l_shape_origin(self) -> None:
        fp = footprint_l_shape(20, 10, 8, 5, origin=(50, 50))
        assert fp[0] == (50, 50)


# =========================================================================
# Base elevation support
# =========================================================================


class TestBaseElevation:
    def test_offsets_z_coordinates(self) -> None:
        doc = new_document()
        create_block(doc, "Tower", footprint_rectangle(10, 10), floor_to_floor=3, num_stories=2, base_elevation=10.0)
        floor = doc.getobject("BuildingSurface:Detailed", "Tower Story 1 Floor")
        assert floor is not None
        coords = get_surface_coords(floor)
        assert coords is not None
        z_values = sorted({v.z for v in coords.vertices})
        assert _close(z_values[0], 10.0)

    def test_elevated_floor_bc_outdoors(self) -> None:
        doc = new_document()
        create_block(doc, "Tower", footprint_rectangle(10, 10), floor_to_floor=3, base_elevation=5.0)
        floor = doc.getobject("BuildingSurface:Detailed", "Tower Floor")
        assert floor is not None
        assert floor.outside_boundary_condition == "Outdoors"

    def test_zero_elevation_ground_bc(self) -> None:
        doc = new_document()
        create_block(doc, "B", footprint_rectangle(10, 10), floor_to_floor=3)
        floor = doc.getobject("BuildingSurface:Detailed", "B Floor")
        assert floor is not None
        assert floor.outside_boundary_condition == "Ground"

    def test_roof_elevation(self) -> None:
        doc = new_document()
        create_block(doc, "T", footprint_rectangle(10, 10), floor_to_floor=3.5, num_stories=2, base_elevation=7.0)
        roof = doc.getobject("BuildingSurface:Detailed", "T Story 2 Roof")
        assert roof is not None
        coords = get_surface_coords(roof)
        assert coords is not None
        assert _close(coords.vertices[0].z, 14.0)  # 7 + 2*3.5

    def test_negative_elevation_raises(self) -> None:
        with pytest.raises(ValueError, match="base_elevation"):
            ZonedBlock(name="X", footprint=[(0, 0), (1, 0), (1, 1)], floor_to_floor=3, base_elevation=-1)


# =========================================================================
# link_blocks
# =========================================================================


class TestLinkBlocks:
    def test_same_footprint(self) -> None:
        doc = new_document()
        fp = footprint_rectangle(10, 10)
        create_block(doc, "Base", fp, 3.5, num_stories=2)
        create_block(doc, "Tower", fp, 3.5, num_stories=2, base_elevation=7.0)
        linked = link_blocks(doc)
        assert len(linked) > 0
        # Check that a ceiling was created and linked to a floor
        has_ceiling = any(
            (getattr(s, "surface_type", "") or "").upper() == "CEILING"
            and (getattr(s, "outside_boundary_condition", "") or "").upper() == "SURFACE"
            for s in linked
        )
        assert has_ceiling

    def test_setback_rectangle(self) -> None:
        doc = new_document()
        create_block(doc, "Base", footprint_rectangle(50, 30), 3.5, num_stories=5)
        create_block(doc, "Tower", footprint_rectangle(40, 24), 3.5, num_stories=3, base_elevation=17.5)
        linked = link_blocks(doc)
        assert len(linked) > 0
        # There should be a remaining roof surface (the setback area)
        roofs_outdoors = [
            s
            for s in doc["BuildingSurface:Detailed"]
            if (getattr(s, "surface_type", "") or "").upper() == "ROOF"
            and (getattr(s, "outside_boundary_condition", "") or "").upper() == "OUTDOORS"
        ]
        # The exposed setback roof should still exist
        assert len(roofs_outdoors) > 0

    def test_area_conservation(self) -> None:
        doc = new_document()
        create_block(doc, "Base", footprint_rectangle(20, 20), 3.5, num_stories=1)
        create_block(doc, "Tower", footprint_rectangle(10, 10), 3.5, num_stories=1, base_elevation=3.5)
        # Get original roof area before linking
        original_roof_area = 20 * 20  # 400 m²
        link_blocks(doc)
        # Sum all horizontal surfaces at z=3.5 (ceiling + remaining roof)
        total_area = 0.0
        for s in doc["BuildingSurface:Detailed"]:
            st = (getattr(s, "surface_type", "") or "").upper()
            if st in ("ROOF", "CEILING"):
                coords = get_surface_coords(s)
                if coords and _close(coords.vertices[0].z, 3.5):
                    total_area += calculate_surface_area(s)
        assert _close(total_area, original_roof_area, tol=1.0)

    def test_centred_tower_area_conservation(self) -> None:
        """Issue #164: a tower centred on its podium leaves a frame-shaped exposed roof."""
        doc = new_document()
        create_block(doc, "Base", footprint_rectangle(105, 60), 3.5, num_stories=1)
        create_block(
            doc,
            "Tower",
            footprint_rectangle(40, 25, origin=(35, 20)),
            3.5,
            num_stories=1,
            base_elevation=3.5,
            zoning=ZoningScheme.CORE_PERIMETER,
        )
        link_blocks(doc)
        exposed = 0.0
        ceilings = 0.0
        for s in doc["BuildingSurface:Detailed"]:
            st = (getattr(s, "surface_type", "") or "").upper()
            coords = get_surface_coords(s)
            if st not in ("ROOF", "CEILING") or coords is None or not _close(coords.vertices[0].z, 3.5):
                continue
            pts = [(v.x, v.y) for v in coords.vertices]
            assert len(set(pts)) == len(pts)
            if st == "ROOF":
                assert s.outside_boundary_condition == "Outdoors"
                exposed += calculate_surface_area(s)
            elif st == "CEILING":
                assert s.outside_boundary_condition == "Surface"
                ceilings += calculate_surface_area(s)
        assert _close(ceilings, 1000.0, tol=1e-6)
        assert _close(exposed, 5300.0, tol=1e-6)

    def test_no_overlap_no_changes(self) -> None:
        doc = new_document()
        create_block(doc, "A", footprint_rectangle(10, 10), 3, num_stories=2)
        create_block(doc, "B", footprint_rectangle(10, 10), 3, num_stories=2, base_elevation=100.0)
        linked = link_blocks(doc)
        assert len(linked) == 0

    def test_named_blocks(self) -> None:
        doc = new_document()
        fp = footprint_rectangle(10, 10)
        create_block(doc, "Base", fp, 3.5, num_stories=1)
        create_block(doc, "Tower", fp, 3.5, num_stories=1, base_elevation=3.5)
        linked = link_blocks(doc, "Base", "Tower")
        assert len(linked) > 0

    def test_lower_upper_must_be_both_or_neither(self) -> None:
        doc = new_document()
        with pytest.raises(ValueError, match="lower and upper"):
            link_blocks(doc, "Base")


# =========================================================================
# Edge-case coverage for internal helpers
# =========================================================================


class TestDegenerateFootprints:
    def test_collinear_vertex_moves_straight_in(self) -> None:
        """Collinear neighbours share one offset line, so the vertex between them moves along its normal."""
        fp = [
            (0.0, 0.0),
            (5.0, 0.0),
            (10.0, 0.0),  # collinear with previous edge
            (10.0, 5.0),
            (0.0, 5.0),
        ]
        core = next(z for z in _split_core_perimeter(fp, 1.0) if z.name_suffix == "Core")
        assert [c for p in core.polygon for c in p] == pytest.approx([1.0, 1.0, 5.0, 1.0, 9.0, 1.0, 9.0, 4.0, 1.0, 4.0])

    @pytest.mark.parametrize(
        "fp",
        [
            pytest.param([(0.0, 0.0), (1.0, 0.0)], id="two-vertices"),
            pytest.param([(0.0, 0.0), (10.0, 0.0), (10.0, 5.0), (0.0, 5.0), (0.0, 0.0)], id="zero-length-edge"),
        ],
    )
    def test_gives_no_split(self, fp: list[tuple[float, float]]) -> None:
        assert _core_perimeter_skeleton(fp, 0.5) is None


class TestSegmentsIntersectParallel:
    """Cover the parallel branch in _segments_intersect."""

    def test_parallel_segments_return_false(self) -> None:
        from idfkit.zoning import _segments_intersect  # pyright: ignore[reportPrivateUsage]

        # Two horizontal parallel segments
        result = _segments_intersect((0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1.0, 1.0))
        assert result is False


class TestDuplicateOrientationRenaming:
    """Several edges facing one way are numbered ``_1``, ``_2``... in edge order."""

    def test_first_zone_not_matching_target_triggers_loop_continue(self) -> None:
        """The numbering does not depend on which orientation the first edge has."""
        # L-shaped polygon: West edge first, then South, then two East edges and two North edges.
        fp = [
            (0.0, 10.0),
            (0.0, 0.0),  # West edge
            (30.0, 0.0),  # South edge
            (30.0, 5.0),  # East edge (first)
            (15.0, 5.0),  # North edge (first)
            (15.0, 10.0),  # East edge (second)
        ]
        zones = _core_perimeter_skeleton(fp, depth=2.0)
        assert zones is not None
        suffixes = [z.name_suffix for z in zones]
        # Duplicate East and North orientations → renaming triggered
        assert any("East_1" in s for s in suffixes)

    def test_non_rectangular_polygon_duplicate_orientations(self) -> None:
        """A polygon with more edges than 4 can produce duplicate orientation labels."""
        fp = [
            (0.0, 0.0),
            (30.0, 0.0),
            (35.0, 5.0),
            (35.0, 15.0),
            (30.0, 20.0),
            (0.0, 20.0),
        ]
        zones = _split_core_perimeter(fp, depth=3.0)
        assert len(zones) >= 1


class TestFindMatchingZoneFallback:
    """Cover lines 801 and 814: zone-below/above fallback when suffix not found."""

    def test_multi_story_with_different_zone_counts_per_story(self) -> None:
        """Story 1 uses BY_STOREY, story 2 uses a different custom layout.

        This exercises the fallback path in _find_matching_zone_below and
        _find_matching_zone_above since the suffix 'Whole' won't exist in
        the perimeter layout.
        """
        # We need to manually call _find_matching_zone_below with a suffix
        # that is not present in the spec's zones.
        from idfkit.zoning import (  # pyright: ignore[reportPrivateUsage]
            ZoneFootprint,
            _find_matching_zone_above,
            _find_matching_zone_below,
            _StorySpec,
        )

        zones_a = [ZoneFootprint("Whole", [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)])]
        spec_a = _StorySpec(story=1, z_bot=0.0, z_top=3.5, zones=zones_a)

        zones_b = [ZoneFootprint("Core", [(2.0, 2.0), (8.0, 2.0), (8.0, 8.0), (2.0, 8.0)])]
        spec_b = _StorySpec(story=2, z_bot=3.5, z_top=7.0, zones=zones_b)

        # "NotPresent" is not in spec_a.zones → fallback to first zone ("Whole")
        # _make_zone_name strips "Whole" from the name, so just check it contains "Building Story 1"
        result_below = _find_matching_zone_below("NotPresent", spec_a, "Building", 2)
        assert "Building" in result_below
        assert "Story 1" in result_below

        # "NotPresent" is not in spec_b.zones → fallback to first zone ("Core")
        result_above = _find_matching_zone_above("NotPresent", spec_b, "Building", 2)
        assert "Building" in result_above
        assert "Core" in result_above


class TestApplyAirBoundariesExisting:
    """Cover lines 858->861: _apply_air_boundaries when boundary already exists."""

    def test_reuses_existing_air_boundary_object(self) -> None:
        """If Construction:AirBoundary already exists, don't create a duplicate."""
        doc = new_document()
        doc.add("Construction:AirBoundary", "Air Boundary", validate=False)
        create_block(
            doc,
            "Open",
            footprint_rectangle(50, 30),
            floor_to_floor=3,
            zoning=ZoningScheme.CORE_PERIMETER,
            air_boundary=True,
        )
        air_boundaries = list(doc["Construction:AirBoundary"])
        assert len(air_boundaries) == 1


# =========================================================================
# create_courtyard_block
# =========================================================================


def _surfaces(doc: IDFDocument, surface_type: str) -> list[IDFObject]:
    return [s for s in doc["BuildingSurface:Detailed"] if s.surface_type == surface_type]


def _vertex_key(surface: IDFObject) -> frozenset[tuple[float, float, float]]:
    poly = get_surface_coords(surface)
    assert poly is not None
    return frozenset((round(v.x, 6), round(v.y, 6), round(v.z, 6)) for v in poly.vertices)


class TestCreateCourtyardBlock:
    def _build(self, num_stories: int = 1, **kwargs: bool) -> IDFDocument:
        doc = new_document()
        create_courtyard_block(
            doc,
            "Office",
            footprint_rectangle(50, 40),
            [footprint_rectangle(20, 10, origin=(15, 15))],
            floor_to_floor=3.5,
            num_stories=num_stories,
            **kwargs,
        )
        return doc

    def test_zone_per_piece_per_story(self) -> None:
        doc = self._build(num_stories=2)
        assert sorted(z.name for z in doc["Zone"]) == [
            "Office Story 1 Part 1",
            "Office Story 1 Part 2",
            "Office Story 2 Part 1",
            "Office Story 2 Part 2",
        ]

    def test_no_repeated_or_coincident_vertices(self) -> None:
        doc = self._build(num_stories=2)
        for srf in doc["BuildingSurface:Detailed"]:
            poly = get_surface_coords(srf)
            assert poly is not None
            verts = poly.vertices
            for i, a in enumerate(verts):
                for b in verts[i + 1 :]:
                    assert (a - b).length() > 1e-6, f"{srf.name}: coincident vertices {a}"

    def test_area_conserved(self) -> None:
        doc = self._build()
        for surface_type in ("Floor", "Roof"):
            area = sum(calculate_surface_area(s) for s in _surfaces(doc, surface_type))
            assert _close(area, 50 * 40 - 20 * 10)

    def test_cut_walls_are_paired_interior_walls(self) -> None:
        doc = self._build()
        walls = {w.name: w for w in _surfaces(doc, "Wall")}
        interior = [w for w in walls.values() if w.outside_boundary_condition == "Surface"]
        assert len(interior) == 4  # two cuts, one wall on each side
        for wall in interior:
            other = walls[wall.outside_boundary_condition_object]
            assert other.outside_boundary_condition_object == wall.name
            assert other.zone_name != wall.zone_name
            assert _vertex_key(other) == _vertex_key(wall)
            assert wall.sun_exposure == "NoSun"
            assert _close(calculate_surface_area(wall), 15 * 3.5)

    def test_exterior_walls_cover_both_facades(self) -> None:
        doc = self._build()
        exterior = [w for w in _surfaces(doc, "Wall") if w.outside_boundary_condition == "Outdoors"]
        area = sum(calculate_surface_area(w) for w in exterior)
        assert _close(area, (2 * (50 + 40) + 2 * (20 + 10)) * 3.5)
        keys = [_vertex_key(w) for w in exterior]
        assert len(set(keys)) == len(keys), "two exterior walls coincide"

    def test_floors_link_between_stories(self) -> None:
        doc = self._build(num_stories=2)
        floor = doc["BuildingSurface:Detailed"]["Office Story 2 Part 1 Floor"]
        assert floor.outside_boundary_condition == "Surface"
        assert floor.outside_boundary_condition_object == "Office Story 1 Part 1 Ceiling"

    def test_air_boundary(self) -> None:
        doc = self._build(air_boundary=True)
        interior = [w for w in _surfaces(doc, "Wall") if w.outside_boundary_condition == "Surface"]
        assert interior
        assert all(w.construction_name == "Air Boundary" for w in interior)

    def test_two_courtyards_pieces_are_matched(self) -> None:
        # Two courtyards apart in x each get their own cut: three pieces, and
        # every shared wall pairs up.
        doc = new_document()
        create_courtyard_block(
            doc,
            "Block",
            footprint_rectangle(60, 40),
            [footprint_rectangle(10, 10, origin=(5, 5)), footprint_rectangle(10, 10, origin=(40, 20))],
            floor_to_floor=3.0,
        )
        assert len(doc["Zone"]) == 3
        assert len([w for w in _surfaces(doc, "Wall") if w.outside_boundary_condition == "Surface"]) == 8
        walls = _surfaces(doc, "Wall")
        exterior = [w for w in walls if w.outside_boundary_condition == "Outdoors"]
        exterior_area = sum(calculate_surface_area(w) for w in exterior)
        assert _close(exterior_area, (2 * (60 + 40) + 4 * (10 + 10)) * 3.0)
        by_name = {w.name: w for w in walls}
        for wall in walls:
            if wall.outside_boundary_condition == "Surface":
                assert _vertex_key(by_name[wall.outside_boundary_condition_object]) == _vertex_key(wall)
        floor_area = sum(calculate_surface_area(s) for s in _surfaces(doc, "Floor"))
        assert _close(floor_area, 60 * 40 - 2 * 100)

    def test_nearly_aligned_courtyards_make_no_sliver_zones(self) -> None:
        doc = new_document()
        create_courtyard_block(
            doc,
            "Block",
            footprint_rectangle(60, 40),
            [footprint_rectangle(10, 10, origin=(5, 5)), footprint_rectangle(10, 10, origin=(5.01, 20))],
            floor_to_floor=3.0,
        )
        assert len(doc["Zone"]) == 2
        assert min(calculate_surface_area(f) for f in _surfaces(doc, "Floor")) > 1.0

    def test_courtyard_covering_footprint_raises(self) -> None:
        with pytest.raises(ValueError, match="cover the whole footprint"):
            create_courtyard_block(
                new_document(), "X", footprint_rectangle(10, 10), [footprint_rectangle(20, 20, (-5, -5))], 3.0
            )

    def test_single_polygon_instead_of_list_raises(self) -> None:
        # Its (x, y) points would each subtract nothing and the courtyard would vanish.
        with pytest.raises(ValueError, match=r"courtyards\[0\]"):
            create_courtyard_block(
                new_document(),
                "X",
                footprint_rectangle(50, 40),
                footprint_rectangle(20, 10, origin=(15, 15)),  # type: ignore[arg-type]
                3.0,
            )

    def test_degenerate_outer_raises(self) -> None:
        with pytest.raises(ValueError, match="outer must have at least 3 vertices"):
            create_courtyard_block(new_document(), "X", [(0, 0), (1, 0)], [], 3.0)

    def test_slit_footprint_is_what_this_replaces(self) -> None:
        # The deprecated slit ring repeats (0, 15) and runs back out along the
        # slit, so create_block builds two overlapping, opposite-facing
        # exterior walls on y = 15 that share the 15 m slit.
        doc = new_document()
        with pytest.warns(DeprecationWarning):
            fp = footprint_courtyard(50, 40, 20, 10)
        assert fp.count((0, 15)) == 2
        create_block(doc, "Old", fp, floor_to_floor=3.5)
        on_slit = []
        for wall in _surfaces(doc, "Wall"):
            poly = get_surface_coords(wall)
            assert poly is not None
            if all(_close(v.y, 15.0) for v in poly.vertices):
                on_slit.append(sorted(v.x for v in poly.vertices))
        overlaps = [min(a[-1], b[-1]) - max(a[0], b[0]) for i, a in enumerate(on_slit) for b in on_slit[i + 1 :]]
        assert any(_close(o, 15.0) for o in overlaps)


# =========================================================================
# Footprint winding
# =========================================================================

_CW_RECT = [(0.0, 0.0), (0.0, 20.0), (30.0, 20.0), (30.0, 0.0)]


class TestClockwiseFootprint:
    def test_block_stores_a_clockwise_footprint_counter_clockwise(self) -> None:
        block = ZonedBlock("B", _CW_RECT, floor_to_floor=3.5)
        assert polygon_area_2d(list(block.footprint)) > 0
        assert block.footprint[0] == (0.0, 0.0)

    def test_create_block_with_clockwise_footprint_faces_outward(self) -> None:
        doc = new_document()
        create_block(doc, "Office", _CW_RECT, floor_to_floor=3.5)
        tilts: dict[str, float] = {}
        azimuths: list[float] = []
        for srf in doc["BuildingSurface:Detailed"]:
            poly = get_surface_coords(srf)
            assert poly is not None
            if srf.surface_type == "Wall":
                azimuths.append(round(poly.azimuth))
                # The wall at x=0 faces west.
                if all(v.x == 0 for v in poly.vertices):
                    assert round(poly.azimuth) == 270
            else:
                tilts[srf.surface_type] = poly.tilt
        assert sorted(azimuths) == [0, 90, 180, 270]
        assert _close(tilts["Floor"], 180.0)
        assert _close(tilts["Roof"], 0.0)

    def test_clockwise_footprint_builds_the_same_surfaces_as_counter_clockwise(self) -> None:
        cw, ccw = new_document(), new_document()
        create_block(cw, "B", _CW_RECT, floor_to_floor=3.0, num_stories=2, zoning=ZoningScheme.CORE_PERIMETER)
        create_block(
            ccw, "B", footprint_rectangle(30, 20), floor_to_floor=3.0, num_stories=2, zoning=ZoningScheme.CORE_PERIMETER
        )

        def outlines(doc: IDFDocument) -> set[tuple[str, str, frozenset[tuple[float, float, float]], float]]:
            out: set[tuple[str, str, frozenset[tuple[float, float, float]], float]] = set()
            for srf in doc["BuildingSurface:Detailed"]:
                poly = get_surface_coords(srf)
                assert poly is not None
                pts = frozenset((v.x, v.y, v.z) for v in poly.vertices)
                out.add((srf.zone_name, srf.surface_type, pts, round(poly.tilt)))
            return out

        assert outlines(cw) == outlines(ccw)

    def test_clockwise_custom_zone_polygon_is_reversed(self) -> None:
        zones = [
            ZoneFootprint("West", [(0, 0), (0, 10), (5, 10), (5, 0)]),
            ZoneFootprint("East", [(5, 0), (10, 0), (10, 10), (5, 10)]),
        ]
        block = ZonedBlock("B", footprint_rectangle(10, 10), 3.0, zoning=ZoningScheme.CUSTOM, custom_zones=zones)
        assert block.custom_zones is not None
        assert all(polygon_area_2d(z.polygon) > 0 for z in block.custom_zones)
        # The caller's ZoneFootprint objects are left as given.
        assert polygon_area_2d(zones[0].polygon) < 0

    def test_zero_area_footprint_raises(self) -> None:
        with pytest.raises(ValueError, match="zero area"):
            ZonedBlock("B", [(0, 0), (5, 0), (10, 0)], floor_to_floor=3.0)


# =========================================================================
# link_blocks: reciprocal links, overhangs, full cover
# =========================================================================


def _horizontal_at(doc: IDFDocument, z: float) -> list[IDFObject]:
    out: list[IDFObject] = []
    for s in doc["BuildingSurface:Detailed"]:
        coords = get_surface_coords(s)
        if s.surface_type in ("Roof", "Ceiling", "Floor") and coords is not None and _close(coords.vertices[0].z, z):
            out.append(s)
    return out


def _assert_reciprocal(doc: IDFDocument, surfaces: list[IDFObject]) -> None:
    for s in surfaces:
        if s.outside_boundary_condition != "Surface":
            continue
        other = doc.getobject("BuildingSurface:Detailed", s.outside_boundary_condition_object)
        assert other is not None, s.name
        assert other.outside_boundary_condition_object == s.name, (s.name, other.name)
        assert _close(calculate_surface_area(s), calculate_surface_area(other), tol=1e-6), (s.name, other.name)


class TestLinkBlocksReciprocal:
    def test_same_footprint_leaves_no_exposed_roof(self) -> None:
        doc = new_document()
        create_block(doc, "Base", footprint_rectangle(10, 10), 3.0)
        create_block(doc, "Tower", footprint_rectangle(10, 10), 3.0, base_elevation=3.0)
        link_blocks(doc)
        at3 = _horizontal_at(doc, 3.0)
        assert [s for s in at3 if s.outside_boundary_condition == "Outdoors"] == []
        base_area = sum(calculate_surface_area(s) for s in at3 if s.zone_name == "Base")
        assert _close(base_area, 100.0)
        _assert_reciprocal(doc, at3)

    def test_tower_over_core_perimeter_podium_splits_the_floor(self) -> None:
        doc = new_document()
        create_block(doc, "Base", footprint_rectangle(30, 30), 3.0, zoning=ZoningScheme.CORE_PERIMETER)
        # 24 x 24 reaches past the 4.57 m perimeter zones into all five podium zones.
        create_block(doc, "Tower", footprint_rectangle(24, 24, origin=(3, 3)), 3.0, base_elevation=3.0)
        link_blocks(doc)
        at3 = _horizontal_at(doc, 3.0)
        _assert_reciprocal(doc, at3)
        tower_floors = [s for s in at3 if s.zone_name == "Tower"]
        assert len(tower_floors) == 5
        assert all(s.outside_boundary_condition == "Surface" for s in tower_floors)
        assert _close(sum(calculate_surface_area(s) for s in tower_floors), 576.0)

    def test_overhang_keeps_outdoor_exposure(self) -> None:
        doc = new_document()
        create_block(doc, "Base", footprint_rectangle(20, 20), 3.0)
        create_block(doc, "Tower", footprint_rectangle(20, 20, origin=(10, 0)), 3.0, base_elevation=3.0)
        link_blocks(doc)
        at3 = _horizontal_at(doc, 3.0)
        _assert_reciprocal(doc, at3)
        tower = [s for s in at3 if s.zone_name == "Tower"]
        linked = sum(calculate_surface_area(s) for s in tower if s.outside_boundary_condition == "Surface")
        exposed = sum(calculate_surface_area(s) for s in tower if s.outside_boundary_condition == "Outdoors")
        assert _close(linked, 200.0)
        assert _close(exposed, 200.0)

    def test_overlap_that_cannot_be_linked_is_reported(self) -> None:
        import warnings

        doc = new_document()
        fp = footprint_l_shape(30, 30, 15, 15)
        create_block(doc, "Base", fp, 3.0)
        create_block(doc, "Tower", fp, 3.0, base_elevation=3.0)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            linked = link_blocks(doc)
        assert linked or any(issubclass(w.category, UserWarning) for w in caught)

    def test_a_fully_covered_roof_or_floor_stays_for_what_names_it(self) -> None:
        """A roof or floor cut wholly into linked pieces is kept as one of them, so its subsurfaces keep a parent."""
        doc = new_document()
        create_block(doc, "Base", footprint_rectangle(30, 30), 3.0, zoning=ZoningScheme.CORE_PERIMETER)
        create_block(doc, "Tower", footprint_rectangle(30, 30), 3.0, base_elevation=3.0)
        roof = next(s for s in _horizontal_at(doc, 3.0) if s.zone_name == "Base Core")
        floor = next(s for s in _horizontal_at(doc, 3.0) if s.zone_name == "Tower")
        sky = doc.add(
            "FenestrationSurface:Detailed",
            "Sky",
            surface_type="Window",
            building_surface_name=roof.name,
            validate=False,
        )

        link_blocks(doc)

        surfaces = list(doc["BuildingSurface:Detailed"])
        assert any(s is roof for s in surfaces)
        assert any(s is floor for s in surfaces)
        assert doc.getobject("BuildingSurface:Detailed", sky.building_surface_name) is roof
        _assert_reciprocal(doc, _horizontal_at(doc, 3.0))

    def test_named_blocks_that_link_nothing_warn(self) -> None:
        doc = new_document()
        create_block(doc, "A", footprint_rectangle(10, 10), 3.0)
        create_block(doc, "B", footprint_rectangle(10, 10, origin=(50, 0)), 3.0, base_elevation=3.0)
        with pytest.warns(UserWarning, match="linked nothing"):
            assert link_blocks(doc, "A", "B") == []


# =========================================================================
# CORE_PERIMETER: footprint normalisation and loud fallback
# =========================================================================


class TestCorePerimeterFallbackIsLoud:
    def test_collinear_vertex_still_splits(self) -> None:
        doc = new_document()
        create_block(doc, "C", [(0, 0), (15, 0), (30, 0), (30, 20), (0, 20)], 3.0, zoning=ZoningScheme.CORE_PERIMETER)
        # One perimeter zone per edge (the collinear vertex splits the south side in two) plus the core.
        assert len(doc["Zone"]) == 6

    def test_closed_ring_splits_and_has_no_zero_area_wall(self) -> None:
        closed = [(0, 0), (10, 0), (10, 10), (0, 10), (0, 0)]
        doc = new_document()
        create_block(doc, "G", closed, 3.0, zoning=ZoningScheme.CORE_PERIMETER, perimeter_depth=3)
        assert len(doc["Zone"]) == 5
        doc = new_document()
        create_block(doc, "G", closed, 3.0)
        walls = [s for s in doc["BuildingSurface:Detailed"] if s.surface_type == "Wall"]
        assert len(walls) == 4
        assert all(calculate_surface_area(w) > 0 for w in walls)

    @pytest.mark.filterwarnings("error")
    @pytest.mark.parametrize("fp", [footprint_rectangle(8, 8), footprint_rectangle(40, 9)], ids=["small", "thin"])
    def test_footprint_too_narrow_for_a_core_is_perimeter_only(self, fp: list[tuple[float, float]]) -> None:
        """At the default 4.57 m depth these leave no core: four perimeter zones, and no fallback."""
        doc = new_document()
        create_block(doc, "S", fp, 3.0, zoning=ZoningScheme.CORE_PERIMETER)
        assert sorted(z.name for z in doc["Zone"]) == [
            "S Perimeter_East",
            "S Perimeter_North",
            "S Perimeter_South",
            "S Perimeter_West",
        ]


# =========================================================================
# CUSTOM zoning: T-junctions, misuse, tiling
# =========================================================================


class TestCustomZoningGaps:
    _WEST = ZoneFootprint("West", [(0, 0), (10, 0), (10, 10), (0, 10)])
    _EAST = ZoneFootprint("East", [(10, 0), (20, 0), (20, 10), (10, 10)])

    def test_custom_zones_without_custom_zoning_raise(self) -> None:
        doc = new_document()
        with pytest.raises(ValueError, match="custom_zones"):
            create_block(doc, "C", footprint_rectangle(20, 10), 3.0, custom_zones=[self._WEST, self._EAST])

    def test_t_junction_walls_are_matched(self) -> None:
        zones = [
            self._WEST,
            ZoneFootprint("EastS", [(10, 0), (20, 0), (20, 5), (10, 5)]),
            ZoneFootprint("EastN", [(10, 5), (20, 5), (20, 10), (10, 10)]),
        ]
        doc = new_document()
        create_block(doc, "T", footprint_rectangle(20, 10), 3.0, zoning=ZoningScheme.CUSTOM, custom_zones=zones)
        on_x10: list[IDFObject] = []
        for s in doc["BuildingSurface:Detailed"]:
            poly = get_surface_coords(s)
            if s.surface_type == "Wall" and poly is not None and {round(v.x, 6) for v in poly.vertices} == {10.0}:
                on_x10.append(s)
        assert on_x10
        assert all(s.outside_boundary_condition == "Surface" for s in on_x10), [s.name for s in on_x10]
        _assert_reciprocal(doc, on_x10)

    def test_zones_not_tiling_the_footprint_warn(self) -> None:
        doc = new_document()
        with pytest.warns(UserWarning, match="footprint"):
            create_block(
                doc,
                "D",
                footprint_rectangle(100, 100),
                3.0,
                zoning=ZoningScheme.CUSTOM,
                custom_zones=[self._WEST, self._EAST],
            )

    @pytest.mark.filterwarnings("error")
    def test_tiling_zones_do_not_warn(self) -> None:
        doc = new_document()
        create_block(
            doc,
            "D",
            footprint_rectangle(20, 10),
            3.0,
            zoning=ZoningScheme.CUSTOM,
            custom_zones=[self._WEST, self._EAST],
        )


class TestAirBoundaryWithOtherExisting:
    def test_walls_never_point_at_a_missing_air_boundary(self) -> None:
        doc = new_document()
        doc.add("Construction:AirBoundary", "Open Plan AB", validate=False)
        create_block(doc, "B", footprint_rectangle(30, 20), 3.0, zoning=ZoningScheme.CORE_PERIMETER, air_boundary=True)
        names = {
            s.construction_name
            for s in doc["BuildingSurface:Detailed"]
            if s.surface_type == "Wall" and s.outside_boundary_condition == "Surface"
        }
        assert names
        for name in names:
            assert doc.getobject("Construction:AirBoundary", name) is not None


class TestZoningWarningsPointAtTheCaller:
    """A zoning warning names the line that asked for the block, by either public entry point."""

    _SQUARE: ClassVar[list[tuple[float, float]]] = [(0, 0), (10, 0), (10, 10), (0, 10)]
    _NOT_TILING: ClassVar[list[ZoneFootprint]] = [ZoneFootprint("Half", [(0, 0), (5, 0), (5, 10), (0, 10)])]

    def test_single_zone_fallback_via_create_block(self) -> None:
        with pytest.warns(UserWarning, match="one zone per story") as caught:
            create_block(
                new_document(version=(24, 1, 0)),
                "B",
                _TOUCHING,
                3.0,
                zoning=ZoningScheme.CORE_PERIMETER,
                perimeter_depth=6.0,
            )
        assert caught[0].filename == __file__

    def test_single_zone_fallback_via_zoned_block_build(self) -> None:
        block = ZonedBlock(
            name="B",
            footprint=_TOUCHING,
            floor_to_floor=3.0,
            zoning=ZoningScheme.CORE_PERIMETER,
            perimeter_depth=6.0,
        )
        with pytest.warns(UserWarning, match="one zone per story") as caught:
            block.build(new_document(version=(24, 1, 0)))
        assert caught[0].filename == __file__

    def test_custom_zones_not_tiling_via_create_block(self) -> None:
        with pytest.warns(UserWarning, match="do not tile") as caught:
            create_block(
                new_document(version=(24, 1, 0)),
                "B",
                self._SQUARE,
                3.0,
                zoning=ZoningScheme.CUSTOM,
                custom_zones=self._NOT_TILING,
            )
        assert caught[0].filename == __file__

    def test_custom_zones_not_tiling_via_zoned_block_build(self) -> None:
        block = ZonedBlock(
            name="B",
            footprint=self._SQUARE,
            floor_to_floor=3.0,
            zoning=ZoningScheme.CUSTOM,
            custom_zones=self._NOT_TILING,
        )
        with pytest.warns(UserWarning, match="do not tile") as caught:
            block.build(new_document(version=(24, 1, 0)))
        assert caught[0].filename == __file__
