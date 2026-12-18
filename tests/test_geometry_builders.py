"""Tests for geometry builders (add_shading_block, set_default_constructions, etc.)."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from idfkit import IDFDocument, new_document
from idfkit.geometry import (
    Polygon3D,
    Vector3D,
    calculate_surface_area,
    get_surface_coords,
    polygon_intersection_parts_2d,
    rotate_building,
    set_surface_coords,
    set_wwr,
)
from idfkit.geometry_builders import (
    add_shading_block,
    bounding_box,
    counter_clockwise_footprint,
    detect_horizontal_adjacencies,
    link_horizontal_surfaces,
    scale_building,
    set_default_constructions,
    split_horizontal_surface,
    split_horizontal_surface_by_regions,
)
from idfkit.zoning import ZonedBlock, create_block, footprint_rectangle

_TOL = 1e-6


def _close(a: float, b: float, tol: float = _TOL) -> bool:
    return abs(a - b) < tol


# ---------------------------------------------------------------------------
# add_shading_block
# ---------------------------------------------------------------------------


class TestAddShadingBlock:
    def test_creates_shading_surfaces(self) -> None:
        doc = new_document()
        objs = add_shading_block(doc, "Shade", [(0, 0), (5, 0), (5, 5), (0, 5)], height=10)
        # 4 walls + 1 top cap = 5
        assert len(objs) == 5
        assert len(doc["Shading:Site:Detailed"]) == 5

    def test_no_zones_created(self) -> None:
        doc = new_document()
        add_shading_block(doc, "S", [(0, 0), (3, 0), (3, 3), (0, 3)], height=5)
        assert len(doc["Zone"]) == 0

    def test_arbitrary_polygon(self) -> None:
        doc = new_document()
        # Triangle
        add_shading_block(doc, "Tri", [(0, 0), (10, 0), (5, 8)], height=7)
        # 3 walls + 1 top = 4
        assert len(doc["Shading:Site:Detailed"]) == 4

    def test_invalid_footprint_raises(self) -> None:
        doc = new_document()
        with pytest.raises(ValueError, match="at least 3"):
            add_shading_block(doc, "Bad", [(0, 0)], height=5)


# ---------------------------------------------------------------------------
# set_default_constructions
# ---------------------------------------------------------------------------


class TestSetDefaultConstructions:
    def test_assigns_to_empty(self) -> None:
        doc = new_document()
        create_block(doc, "B", [(0, 0), (5, 0), (5, 5), (0, 5)], floor_to_floor=3)
        count = set_default_constructions(doc, "MyConstruction")
        assert count == 6  # 4 walls + floor + roof
        for srf in doc["BuildingSurface:Detailed"]:
            assert srf.construction_name == "MyConstruction"

    def test_preserves_existing(self) -> None:
        doc = new_document()
        create_block(doc, "B", [(0, 0), (5, 0), (5, 5), (0, 5)], floor_to_floor=3)
        wall = doc.getobject("BuildingSurface:Detailed", "B Wall 1")
        assert wall is not None
        wall.construction_name = "SpecialWall"
        count = set_default_constructions(doc)
        assert count == 5  # All except the one already set
        assert wall.construction_name == "SpecialWall"

    def test_returns_count(self) -> None:
        doc = new_document()
        count = set_default_constructions(doc)
        assert count == 0

    def test_leaves_windows_unset_without_window_construction(self) -> None:
        """An opaque construction on a window is fatal in EnergyPlus, so windows are not given one."""
        doc = new_document()
        create_block(doc, "B", footprint_rectangle(30.0, 20.0), floor_to_floor=3.5)
        set_wwr(doc, 0.3)
        count = set_default_constructions(doc, "Opaque")
        assert count == 6
        windows = list(doc["FenestrationSurface:Detailed"])
        assert len(windows) == 4
        assert all(not w.get("Construction Name") for w in windows)

    def test_window_construction_for_glazed_fenestration(self) -> None:
        doc = new_document()
        create_block(doc, "B", footprint_rectangle(30.0, 20.0), floor_to_floor=3.5)
        set_wwr(doc, 0.3)
        count = set_default_constructions(doc, "Opaque", window_construction="Glazing")
        assert count == 10
        assert {w.construction_name for w in doc["FenestrationSurface:Detailed"]} == {"Glazing"}
        assert {s.construction_name for s in doc["BuildingSurface:Detailed"]} == {"Opaque"}

    def test_surface_type_constructions(self) -> None:
        doc = new_document()
        create_block(doc, "B", [(0, 0), (5, 0), (5, 5), (0, 5)], floor_to_floor=3, num_stories=2)
        count = set_default_constructions(
            doc,
            "Wall",
            roof_construction="Roof",
            floor_construction="Floor",
            ceiling_construction="Ceiling",
        )
        surfaces = list(doc["BuildingSurface:Detailed"])
        assert count == len(surfaces)
        by_type: dict[str, set[str]] = {}
        for srf in surfaces:
            by_type.setdefault(str(srf.surface_type).casefold(), set()).add(srf.construction_name)
        assert by_type == {"wall": {"Wall"}, "roof": {"Roof"}, "floor": {"Floor"}, "ceiling": {"Ceiling"}}

    def test_surface_type_constructions_fall_back(self) -> None:
        """Only the given surface types change; the rest keep ``construction_name``."""
        doc = new_document()
        create_block(doc, "B", [(0, 0), (5, 0), (5, 5), (0, 5)], floor_to_floor=3)
        count = set_default_constructions(doc, "Opaque", roof_construction="Roof")
        assert count == 6
        names = {str(s.surface_type).casefold(): s.construction_name for s in doc["BuildingSurface:Detailed"]}
        assert names == {"wall": "Opaque", "floor": "Opaque", "roof": "Roof"}

    def test_surface_type_matched_case_insensitively(self) -> None:
        doc = new_document()
        doc.add("BuildingSurface:Detailed", "Top", surface_type="ROOF", validate=False)
        doc.add("BuildingSurface:Detailed", "Odd", validate=False)
        count = set_default_constructions(doc, "Opaque", roof_construction="Roof")
        assert count == 2
        assert doc["BuildingSurface:Detailed"]["Top"].construction_name == "Roof"
        assert doc["BuildingSurface:Detailed"]["Odd"].construction_name == "Opaque"

    def test_door_gets_opaque_construction(self) -> None:
        doc = new_document()
        create_block(doc, "B", [(0, 0), (5, 0), (5, 5), (0, 5)], floor_to_floor=3)
        doc.add(
            "FenestrationSurface:Detailed",
            "Door1",
            surface_type="Door",
            building_surface_name="B Wall 1",
            validate=False,
        )
        count = set_default_constructions(doc, "Opaque", window_construction="Glazing")
        assert count == 7
        door = doc.getobject("FenestrationSurface:Detailed", "Door1")
        assert door is not None
        assert door.construction_name == "Opaque"


# ---------------------------------------------------------------------------
# bounding_box
# ---------------------------------------------------------------------------


class TestBoundingBox:
    def test_correct_bbox(self) -> None:
        doc = new_document()
        create_block(doc, "B", [(2, 3), (12, 3), (12, 8), (2, 8)], floor_to_floor=3)
        bb = bounding_box(doc)
        assert bb is not None
        (min_x, min_y), (max_x, max_y) = bb
        assert _close(min_x, 2.0)
        assert _close(min_y, 3.0)
        assert _close(max_x, 12.0)
        assert _close(max_y, 8.0)

    def test_empty_returns_none(self) -> None:
        doc = new_document()
        assert bounding_box(doc) is None


# ---------------------------------------------------------------------------
# scale_building
# ---------------------------------------------------------------------------


class TestScaleBuilding:
    def test_uniform_scale(self) -> None:
        doc = new_document()
        create_block(doc, "B", [(0, 0), (10, 0), (10, 5), (0, 5)], floor_to_floor=3)
        scale_building(doc, 2.0)
        bb = bounding_box(doc)
        assert bb is not None
        (_, _), (max_x, max_y) = bb
        assert _close(max_x, 20.0)
        assert _close(max_y, 10.0)

    def test_axis_independent_scale(self) -> None:
        doc = new_document()
        create_block(doc, "B", [(0, 0), (10, 0), (10, 5), (0, 5)], floor_to_floor=3)
        scale_building(doc, (2.0, 1.0, 1.0))
        bb = bounding_box(doc)
        assert bb is not None
        (_, _), (max_x, max_y) = bb
        assert _close(max_x, 20.0)
        assert _close(max_y, 5.0)

    def test_scale_with_anchor(self) -> None:
        doc = new_document()
        create_block(doc, "B", [(0, 0), (10, 0), (10, 10), (0, 10)], floor_to_floor=3)
        # Scale by 2x around center (5, 5, 0) → box expands from (-5,-5) to (15,15)
        scale_building(doc, 2.0, anchor=Vector3D(5, 5, 0))
        bb = bounding_box(doc)
        assert bb is not None
        (min_x, min_y), (max_x, max_y) = bb
        assert _close(min_x, -5.0)
        assert _close(min_y, -5.0)
        assert _close(max_x, 15.0)
        assert _close(max_y, 15.0)

    def test_scale_preserves_surface_count(self) -> None:
        doc = new_document()
        create_block(doc, "B", [(0, 0), (5, 0), (5, 5), (0, 5)], floor_to_floor=3)
        n_before = len(doc["BuildingSurface:Detailed"])
        scale_building(doc, 3.0)
        assert len(doc["BuildingSurface:Detailed"]) == n_before

    def test_scale_fenestration_surfaces(self) -> None:
        """scale_building should also scale FenestrationSurface:Detailed objects."""
        doc = new_document()
        create_block(doc, "B", [(0, 0), (10, 0), (10, 5), (0, 5)], floor_to_floor=3)
        windows = set_wwr(doc, 0.4)
        assert len(windows) > 0
        # Record a window vertex before scaling
        win = windows[0]
        coords_before = get_surface_coords(win)
        assert coords_before is not None
        max_x_before = max(v.x for v in coords_before.vertices)

        scale_building(doc, 2.0)

        coords_after = get_surface_coords(win)
        assert coords_after is not None
        max_x_after = max(v.x for v in coords_after.vertices)
        assert _close(max_x_after, max_x_before * 2.0, tol=0.01)

    def test_scale_shading_surfaces(self) -> None:
        """scale_building should also scale Shading:Site:Detailed objects."""
        doc = new_document()
        add_shading_block(doc, "S", [(0, 0), (6, 0), (6, 4), (0, 4)], height=8)
        cap = doc.getobject("Shading:Site:Detailed", "S Top")
        assert cap is not None
        coords_before = get_surface_coords(cap)
        assert coords_before is not None

        scale_building(doc, (1.0, 1.0, 2.0))  # double Z only

        coords_after = get_surface_coords(cap)
        assert coords_after is not None
        # Cap was at z=8, should now be at z=16
        assert all(_close(v.z, 16.0) for v in coords_after.vertices)
        # X/Y should be unchanged
        for v_before, v_after in zip(coords_before.vertices, coords_after.vertices, strict=True):
            assert _close(v_before.x, v_after.x)
            assert _close(v_before.y, v_after.y)


# ---------------------------------------------------------------------------
# add_shading_block base_z
# ---------------------------------------------------------------------------


class TestAddShadingBlockBaseZ:
    def test_elevated_shading(self) -> None:
        doc = new_document()
        add_shading_block(doc, "Canopy", [(0, 0), (5, 0), (5, 5), (0, 5)], height=1, base_z=3.0)
        cap = doc.getobject("Shading:Site:Detailed", "Canopy Top")
        assert cap is not None
        coords = get_surface_coords(cap)
        assert coords is not None
        # Top should be at z = 3.0 + 1.0 = 4.0
        assert all(_close(v.z, 4.0) for v in coords.vertices)

    def test_elevated_walls_span_correct_range(self) -> None:
        doc = new_document()
        add_shading_block(doc, "C", [(0, 0), (5, 0), (5, 5), (0, 5)], height=2, base_z=5.0)
        wall = doc.getobject("Shading:Site:Detailed", "C Wall 1")
        assert wall is not None
        coords = get_surface_coords(wall)
        assert coords is not None
        z_values = sorted({v.z for v in coords.vertices})
        # Wall bottom at base_z=5, top at base_z+height=7
        assert _close(z_values[0], 5.0)
        assert _close(z_values[1], 7.0)


# ---------------------------------------------------------------------------
# GlobalGeometryRules convention
# ---------------------------------------------------------------------------


class TestGeometryConvention:
    """Verify that builders adapt vertex ordering to GlobalGeometryRules."""

    def test_default_ulc_ccw(self) -> None:
        """new_document() defaults to ULC + CCW convention."""
        doc = new_document()
        create_block(doc, "B", [(0, 0), (10, 0), (10, 5), (0, 5)], floor_to_floor=3)
        wall = doc.getobject("BuildingSurface:Detailed", "B Wall 1")
        assert wall is not None
        coords = get_surface_coords(wall)
        assert coords is not None
        # ULC+CCW: upper-left first → (p1,z_top), (p1,z_bot), (p2,z_bot), (p2,z_top)
        assert coords.vertices[0] == Vector3D(0, 0, 3)  # UL
        assert coords.vertices[1] == Vector3D(0, 0, 0)  # LL
        assert coords.vertices[2] == Vector3D(10, 0, 0)  # LR
        assert coords.vertices[3] == Vector3D(10, 0, 3)  # UR

    def test_ulc_clockwise_wall_order(self) -> None:
        """ULC + Clockwise reverses winding: UL → UR → LR → LL."""
        doc = new_document()
        rules = doc["GlobalGeometryRules"].first()
        assert rules is not None
        rules.starting_vertex_position = "UpperLeftCorner"
        rules.vertex_entry_direction = "Clockwise"
        rules.coordinate_system = "World"
        create_block(doc, "B", [(0, 0), (10, 0), (10, 5), (0, 5)], floor_to_floor=3)
        wall = doc.getobject("BuildingSurface:Detailed", "B Wall 1")
        assert wall is not None
        coords = get_surface_coords(wall)
        assert coords is not None
        assert coords.vertices[0] == Vector3D(0, 0, 3)  # UL
        assert coords.vertices[1] == Vector3D(10, 0, 3)  # UR
        assert coords.vertices[2] == Vector3D(10, 0, 0)  # LR
        assert coords.vertices[3] == Vector3D(0, 0, 0)  # LL

    def test_llc_ccw_wall_order(self) -> None:
        """LLC + CCW starts from lower-left: LL → LR → UR → UL."""
        doc = new_document()
        rules = doc["GlobalGeometryRules"].first()
        assert rules is not None
        rules.starting_vertex_position = "LowerLeftCorner"
        rules.vertex_entry_direction = "Counterclockwise"
        rules.coordinate_system = "World"
        create_block(doc, "B", [(0, 0), (10, 0), (10, 5), (0, 5)], floor_to_floor=3)
        wall = doc.getobject("BuildingSurface:Detailed", "B Wall 1")
        assert wall is not None
        coords = get_surface_coords(wall)
        assert coords is not None
        assert coords.vertices[0] == Vector3D(0, 0, 0)  # LL
        assert coords.vertices[1] == Vector3D(10, 0, 0)  # LR
        assert coords.vertices[2] == Vector3D(10, 0, 3)  # UR
        assert coords.vertices[3] == Vector3D(0, 0, 3)  # UL

    def test_clockwise_floor_winding_inverted(self) -> None:
        """In CW convention, raw Newell normal flips vs CCW (EnergyPlus negates it)."""
        doc_ccw = new_document()
        create_block(doc_ccw, "B", [(0, 0), (10, 0), (10, 5), (0, 5)], floor_to_floor=3)
        floor_ccw = doc_ccw.getobject("BuildingSurface:Detailed", "B Floor")
        assert floor_ccw is not None
        coords_ccw = get_surface_coords(floor_ccw)
        assert coords_ccw is not None

        doc_cw = new_document()
        rules = doc_cw["GlobalGeometryRules"].first()
        assert rules is not None
        rules.starting_vertex_position = "UpperLeftCorner"
        rules.vertex_entry_direction = "Clockwise"
        rules.coordinate_system = "World"
        create_block(doc_cw, "B", [(0, 0), (10, 0), (10, 5), (0, 5)], floor_to_floor=3)
        floor_cw = doc_cw.getobject("BuildingSurface:Detailed", "B Floor")
        assert floor_cw is not None
        coords_cw = get_surface_coords(floor_cw)
        assert coords_cw is not None

        # The raw Newell normals should point in opposite Z directions:
        # CCW floor → normal.z < 0 (down); CW floor → normal.z > 0.
        # EnergyPlus flips the CW normal internally so the physical
        # interpretation is the same.
        assert coords_ccw.normal.z * coords_cw.normal.z < 0

    def test_clockwise_ceiling_winding_inverted(self) -> None:
        """In CW convention, raw Newell normal of ceiling flips vs CCW."""
        doc_ccw = new_document()
        create_block(doc_ccw, "B", [(0, 0), (10, 0), (10, 5), (0, 5)], floor_to_floor=3)
        roof_ccw = doc_ccw.getobject("BuildingSurface:Detailed", "B Roof")
        assert roof_ccw is not None
        coords_ccw = get_surface_coords(roof_ccw)
        assert coords_ccw is not None

        doc_cw = new_document()
        rules = doc_cw["GlobalGeometryRules"].first()
        assert rules is not None
        rules.starting_vertex_position = "UpperLeftCorner"
        rules.vertex_entry_direction = "Clockwise"
        rules.coordinate_system = "World"
        create_block(doc_cw, "B", [(0, 0), (10, 0), (10, 5), (0, 5)], floor_to_floor=3)
        roof_cw = doc_cw.getobject("BuildingSurface:Detailed", "B Roof")
        assert roof_cw is not None
        coords_cw = get_surface_coords(roof_cw)
        assert coords_cw is not None

        assert coords_ccw.normal.z * coords_cw.normal.z < 0

    def test_shading_block_respects_clockwise(self) -> None:
        """Shading wall and cap vertices flip for CW convention."""
        doc_ccw = new_document()
        add_shading_block(doc_ccw, "S", [(0, 0), (5, 0), (5, 5), (0, 5)], height=10)
        cap_ccw = doc_ccw.getobject("Shading:Site:Detailed", "S Top")
        assert cap_ccw is not None
        coords_ccw = get_surface_coords(cap_ccw)
        assert coords_ccw is not None

        doc_cw = new_document()
        rules = doc_cw["GlobalGeometryRules"].first()
        assert rules is not None
        rules.starting_vertex_position = "UpperLeftCorner"
        rules.vertex_entry_direction = "Clockwise"
        rules.coordinate_system = "World"
        add_shading_block(doc_cw, "S", [(0, 0), (5, 0), (5, 5), (0, 5)], height=10)
        cap_cw = doc_cw.getobject("Shading:Site:Detailed", "S Top")
        assert cap_cw is not None
        coords_cw = get_surface_coords(cap_cw)
        assert coords_cw is not None

        # Normals should be opposite (same Z coords, reversed winding)
        assert coords_ccw.normal.z * coords_cw.normal.z < 0

    def test_surface_count_unchanged_by_convention(self) -> None:
        """Convention changes vertex ordering, not the number of surfaces."""
        doc = new_document()
        rules = doc["GlobalGeometryRules"].first()
        assert rules is not None
        rules.starting_vertex_position = "LowerRightCorner"
        rules.vertex_entry_direction = "Clockwise"
        rules.coordinate_system = "World"
        block = ZonedBlock(name="Box", footprint=footprint_rectangle(10, 8), floor_to_floor=3, num_stories=2)
        block.build(doc)
        assert len(doc["Zone"]) == 2
        # Per story: 4 walls + floor + ceiling/roof = 6; total = 12
        assert len(doc["BuildingSurface:Detailed"]) == 12


# ---------------------------------------------------------------------------
# detect_horizontal_adjacencies
# ---------------------------------------------------------------------------


class TestDetectHorizontalAdjacencies:
    def test_stacked_blocks(self) -> None:
        doc = new_document()
        fp = [(0, 0), (10, 0), (10, 10), (0, 10)]
        create_block(doc, "Base", fp, 3.5, num_stories=1)
        create_block(doc, "Tower", fp, 3.5, num_stories=1, base_elevation=3.5)
        adjs = detect_horizontal_adjacencies(doc)
        assert len(adjs) == 1
        assert abs(adjs[0].z - 3.5) < 0.01

    def test_no_adjacency(self) -> None:
        doc = new_document()
        create_block(doc, "A", [(0, 0), (10, 0), (10, 10), (0, 10)], 3.5, num_stories=1)
        adjs = detect_horizontal_adjacencies(doc)
        assert len(adjs) == 0


# ---------------------------------------------------------------------------
# split_horizontal_surface
# ---------------------------------------------------------------------------


class TestSplitHorizontalSurface:
    def test_splits_roof(self) -> None:
        doc = new_document()
        create_block(doc, "B", [(0, 0), (20, 0), (20, 20), (0, 20)], 3.5, num_stories=1)
        roof = doc.getobject("BuildingSurface:Detailed", "B Roof")
        assert roof is not None
        region = [(5, 5), (15, 5), (15, 15), (5, 15)]
        new_srf, remaining = split_horizontal_surface(doc, roof, region)
        assert new_srf is not None
        assert remaining is not None

    def test_interior_region_conserves_area(self) -> None:
        """Issue #164: an interior region used to leave a wrong-area slit roof."""
        from idfkit.geometry import calculate_surface_area

        doc = new_document()
        create_block(doc, "B", footprint_rectangle(105, 60), 3.5, num_stories=1)
        roof = doc.getobject("BuildingSurface:Detailed", "B Roof")
        assert roof is not None
        region = footprint_rectangle(40, 25, origin=(35, 20))
        new_srf, remaining = split_horizontal_surface(doc, roof, region)
        assert remaining is roof
        extra = doc.getobject("BuildingSurface:Detailed", "B Roof Remainder")
        assert extra is not None
        assert extra.zone_name == roof.zone_name
        assert extra.construction_name == roof.construction_name
        assert extra.outside_boundary_condition == "Outdoors"
        assert calculate_surface_area(new_srf) == pytest.approx(1000.0)
        assert calculate_surface_area(roof) + calculate_surface_area(extra) == pytest.approx(5300.0)
        for srf in (roof, extra):
            coords = get_surface_coords(srf)
            assert coords is not None
            pts = [(v.x, v.y) for v in coords.vertices]
            assert len(set(pts)) == len(pts)
            # Roof winding is preserved: outward normal points up.
            assert coords.normal.z > 0

    def test_by_regions_adjacent_regions(self) -> None:
        """Adjacent interior regions are subtracted together, so the frame is cut once."""
        from idfkit.geometry import calculate_surface_area

        doc = new_document()
        create_block(doc, "B", footprint_rectangle(30, 20), 3.5, num_stories=1)
        roof = doc.getobject("BuildingSurface:Detailed", "B Roof")
        assert roof is not None
        left = footprint_rectangle(5, 10, origin=(10, 5))
        right = footprint_rectangle(5, 10, origin=(15, 5))
        ceilings, remaining = split_horizontal_surface_by_regions(doc, roof, [left, right])
        assert [c.name for c in ceilings] == ["B Roof Split", "B Roof Split 2"]
        assert remaining[0] is roof
        assert len(remaining) == 2
        assert sum(calculate_surface_area(s) for s in ceilings) == pytest.approx(100.0)
        assert sum(calculate_surface_area(s) for s in remaining) == pytest.approx(500.0)

    def test_by_regions_full_cover(self) -> None:
        doc = new_document()
        create_block(doc, "B", footprint_rectangle(10, 10), 3.5, num_stories=1)
        roof = doc.getobject("BuildingSurface:Detailed", "B Roof")
        assert roof is not None
        ceilings, remaining = split_horizontal_surface_by_regions(
            doc, roof, [footprint_rectangle(5, 10), footprint_rectangle(5, 10, origin=(5, 0))]
        )
        assert len(ceilings) == 2
        assert remaining == []


# ---------------------------------------------------------------------------
# link_horizontal_surfaces
# ---------------------------------------------------------------------------


class TestLinkHorizontalSurfaces:
    def test_sets_boundary_conditions(self) -> None:
        doc = new_document()
        create_block(doc, "Base", [(0, 0), (10, 0), (10, 10), (0, 10)], 3.5, num_stories=1)
        create_block(doc, "Tower", [(0, 0), (10, 0), (10, 10), (0, 10)], 3.5, num_stories=1, base_elevation=3.5)
        roof = doc.getobject("BuildingSurface:Detailed", "Base Roof")
        floor = doc.getobject("BuildingSurface:Detailed", "Tower Floor")
        assert roof is not None
        assert floor is not None
        link_horizontal_surfaces(roof, floor)
        assert roof.surface_type == "Ceiling"
        assert roof.outside_boundary_condition == "Surface"
        assert roof.outside_boundary_condition_object == floor.name
        assert floor.outside_boundary_condition == "Surface"
        assert floor.outside_boundary_condition_object == roof.name


# ---------------------------------------------------------------------------
# Additional edge-case coverage
# ---------------------------------------------------------------------------


class TestAddShadingBlockNegativeHeight:
    def test_non_positive_height_raises(self) -> None:
        doc = new_document()
        with pytest.raises(ValueError, match="positive"):
            add_shading_block(doc, "S", [(0, 0), (5, 0), (5, 5), (0, 5)], height=0)


class TestGetGeometryConventionFallback:
    """Cover lines 69 and 72 in geometry_builders: no GlobalGeometryRules object."""

    def test_missing_rules_defaults_to_ulc_ccw(self) -> None:
        from idfkit.geometry_builders import get_geometry_convention  # pyright: ignore[reportPrivateUsage]

        doc = new_document()
        # Remove the GlobalGeometryRules singleton
        collection = doc["GlobalGeometryRules"]
        rules = collection.first()
        if rules is not None:
            collection.remove(rules)
        svp, clockwise = get_geometry_convention(doc)
        assert svp == "UpperLeftCorner"
        assert clockwise is False


class TestBoundingBoxNoCoords:
    """Cover line 206: bounding_box returns None when no surfaces exist."""

    def test_surface_without_coords_skipped(self) -> None:
        doc = new_document()
        # Add a BuildingSurface:Detailed with no geometry
        doc.add("BuildingSurface:Detailed", "NoCoords", validate=False)
        bb = bounding_box(doc)
        assert bb is None


class TestScaleBuildingNoCoords:
    """Cover line 245: scale_building skips surfaces that have no coordinates."""

    def test_surface_without_coords_is_skipped(self) -> None:
        from idfkit.geometry_builders import scale_building

        doc = new_document()
        # A BuildingSurface:Detailed with no geometry (coords is None → continue at line 245)
        doc.add("BuildingSurface:Detailed", "NoCoordsWall", validate=False)
        scale_building(doc, 2.0)  # Should complete without error


class TestCollectOutdoorHorizontalOtherType:
    """Cover line 342->330: OUTDOORS horizontal surface with type != ROOF and != FLOOR."""

    def test_ceiling_type_is_ignored(self) -> None:
        """A horizontal Ceiling with OUTDOORS BC hits the else-branch (line 342->330)."""
        doc = new_document()
        srf = doc.add(
            "BuildingSurface:Detailed",
            "HorizCeiling",
            surface_type="Ceiling",
            outside_boundary_condition="Outdoors",
            validate=False,
        )
        set_surface_coords(
            srf,
            Polygon3D([Vector3D(0, 0, 3), Vector3D(10, 0, 3), Vector3D(10, 10, 3), Vector3D(0, 10, 3)]),
        )
        adjs = detect_horizontal_adjacencies(doc)
        assert adjs == []


class TestDetectHorizontalAdjacenciesEdgeCases:
    """Cover lines 376 (None intersection) and 379 (tiny area)."""

    def test_non_overlapping_polygons_produce_no_adjacency(self) -> None:
        """Roof and floor at same z but no spatial overlap → inter is None (line 376)."""
        doc = new_document()
        roof = doc.add(
            "BuildingSurface:Detailed",
            "FarRoof",
            surface_type="Roof",
            outside_boundary_condition="Outdoors",
            validate=False,
        )
        set_surface_coords(
            roof,
            Polygon3D([Vector3D(0, 0, 3), Vector3D(5, 0, 3), Vector3D(5, 5, 3), Vector3D(0, 5, 3)]),
        )
        floor = doc.add(
            "BuildingSurface:Detailed",
            "FarFloor",
            surface_type="Floor",
            outside_boundary_condition="Outdoors",
            validate=False,
        )
        set_surface_coords(
            floor,
            Polygon3D([Vector3D(20, 0, 3), Vector3D(25, 0, 3), Vector3D(25, 5, 3), Vector3D(20, 5, 3)]),
        )
        adjs = detect_horizontal_adjacencies(doc)
        assert adjs == []

    def test_tiny_intersection_not_recorded(self) -> None:
        """Overlap area < 0.01 m² → adjacency discarded (line 379)."""
        doc = new_document()
        roof = doc.add(
            "BuildingSurface:Detailed",
            "SmallRoof",
            surface_type="Roof",
            outside_boundary_condition="Outdoors",
            validate=False,
        )
        set_surface_coords(
            roof,
            Polygon3D([Vector3D(0, 0, 3), Vector3D(1, 0, 3), Vector3D(1, 1, 3), Vector3D(0, 1, 3)]),
        )
        floor_srf = doc.add(
            "BuildingSurface:Detailed",
            "SmallFloor",
            surface_type="Floor",
            outside_boundary_condition="Outdoors",
            validate=False,
        )
        # Tiny overlap: 0.05 x 0.05 = 0.0025 m² < threshold
        set_surface_coords(
            floor_srf,
            Polygon3D([Vector3D(0.95, 0.95, 3), Vector3D(2, 0.95, 3), Vector3D(2, 2, 3), Vector3D(0.95, 2, 3)]),
        )
        adjs = detect_horizontal_adjacencies(doc)
        assert adjs == []


class TestSplitHorizontalSurfaceCoverageEdges:
    """Cover lines 415-416, 423-424, 441-442, and 466."""

    def test_no_coordinates_raises(self) -> None:
        """Surface with no geometry raises ValueError (lines 415-416)."""
        doc = new_document()
        srf = doc.add("BuildingSurface:Detailed", "NoCoordsRoof", validate=False)
        with pytest.raises(ValueError, match="has no coordinates"):
            split_horizontal_surface(doc, srf, [(0, 0), (5, 0), (5, 5), (0, 5)])

    def test_name_collision_increments_counter(self) -> None:
        """When a Split surface already exists, a numbered suffix is used (lines 441-442)."""
        doc = new_document()
        create_block(doc, "B", [(0, 0), (20, 0), (20, 20), (0, 20)], 3.5, num_stories=1)
        roof = doc.getobject("BuildingSurface:Detailed", "B Roof")
        assert roof is not None
        # Pre-create the "B Roof Split" name to force the counter loop
        doc.add("BuildingSurface:Detailed", "B Roof Split", validate=False)
        region = [(2, 2), (8, 2), (8, 8), (2, 8)]
        new_srf, _remaining = split_horizontal_surface(doc, roof, region)
        assert new_srf.name == "B Roof Split 2"

    def test_no_overlap_raises(self) -> None:
        """When region doesn't overlap surface at all, ValueError is raised (lines 423-424)."""
        doc = new_document()
        create_block(doc, "B", [(0, 0), (10, 0), (10, 10), (0, 10)], 3.5, num_stories=1)
        roof = doc.getobject("BuildingSurface:Detailed", "B Roof")
        assert roof is not None
        with pytest.raises(ValueError, match="overlap"):
            split_horizontal_surface(doc, roof, [(50, 50), (60, 50), (60, 60), (50, 60)])

    def test_overlap_in_several_pieces_raises_and_leaves_the_model_alone(self) -> None:
        """A bar across the notch of a U overlaps it twice; each piece has to be passed as its own region."""
        u_shape = [(0, 0), (10, 0), (10, 10), (7, 10), (7, 3), (3, 3), (3, 10), (0, 10)]
        bar = [(0, 5), (10, 5), (10, 8), (0, 8)]
        doc = new_document()
        create_block(doc, "U", u_shape, 3.5, num_stories=1)
        roof = doc.getobject("BuildingSurface:Detailed", "U Roof")
        assert roof is not None
        before = len(doc["BuildingSurface:Detailed"])
        with pytest.raises(ValueError, match="2 separate pieces"):
            split_horizontal_surface(doc, roof, bar)
        assert len(doc["BuildingSurface:Detailed"]) == before
        pieces = polygon_intersection_parts_2d(u_shape, bar)
        region_surfaces, _ = split_horizontal_surface_by_regions(doc, roof, pieces)
        assert [calculate_surface_area(s) for s in region_surfaces] == pytest.approx([9.0, 9.0])

    def test_region_covers_full_surface_returns_none_remaining(self) -> None:
        """When region equals the full surface footprint, no remaining surface (lines 459-460)."""
        doc = new_document()
        create_block(doc, "B", [(0, 0), (10, 0), (10, 10), (0, 10)], 3.5, num_stories=1)
        roof = doc.getobject("BuildingSurface:Detailed", "B Roof")
        assert roof is not None
        region = [(0, 0), (10, 0), (10, 10), (0, 10)]
        new_srf, remaining = split_horizontal_surface(doc, roof, region)
        assert new_srf is not None
        assert remaining is None

    def test_tiny_remaining_returns_none_remaining(self) -> None:
        """When polygon_difference leaves negligible area, remaining is None (line 466)."""
        doc = new_document()
        srf = doc.add(
            "BuildingSurface:Detailed",
            "TinyRemain",
            surface_type="Roof",
            outside_boundary_condition="Outdoors",
            validate=False,
        )
        # 1x1 m surface
        set_surface_coords(
            srf,
            Polygon3D([Vector3D(0, 0, 3), Vector3D(1, 0, 3), Vector3D(1, 1, 3), Vector3D(0, 1, 3)]),
        )
        # Region 0.999x0.999 -> remaining ~0.002 m2 < 0.01 m2 threshold
        region = [(0.0, 0.0), (0.999, 0.0), (0.999, 0.999), (0.0, 0.999)]
        new_srf, remaining = split_horizontal_surface(doc, srf, region)
        assert new_srf is not None
        assert remaining is None


class TestSvgScaledLayers:
    """Cover line 310-311: SVG layer width scaling when total exceeds available."""

    def test_many_layers_are_scaled(self) -> None:
        from idfkit.thermal.properties import ConstructionThermalProperties, LayerThermalProperties
        from idfkit.visualization import generate_construction_svg

        # Create a construction with many thick layers to force scaling
        layers = [
            LayerThermalProperties(name=f"Layer{i}", obj_type="Material", thickness=0.5, r_value=0.5) for i in range(20)
        ]
        props = ConstructionThermalProperties(
            name="ThickWall",
            layers=layers,
            r_value=10.0,
            r_value_with_films=10.15,
            u_value=0.099,
            is_glazing=False,
        )
        svg = generate_construction_svg(props)
        assert "ThickWall" in svg
        assert "<svg" in svg


# ---------------------------------------------------------------------------
# Footprint winding
# ---------------------------------------------------------------------------


class TestCounterClockwiseFootprint:
    def test_counter_clockwise_is_returned_unchanged(self) -> None:
        fp = [(0.0, 0.0), (3.0, 0.0), (3.0, 2.0), (0.0, 2.0)]
        assert counter_clockwise_footprint(fp) == fp

    def test_clockwise_is_reversed_keeping_the_first_vertex(self) -> None:
        assert counter_clockwise_footprint([(0, 0), (0, 2), (3, 2), (3, 0)]) == [(0, 0), (3, 0), (3, 2), (0, 2)]

    def test_too_few_vertices_raise(self) -> None:
        with pytest.raises(ValueError, match="at least 3 vertices"):
            counter_clockwise_footprint([(0, 0), (1, 1)])

    def test_closing_vertex_is_dropped(self) -> None:
        """A closed ring (GeoJSON / shapely style) repeats its first vertex; that would make a 0-area wall."""
        closed = [(0, 0), (10, 0), (10, 10), (0, 10), (0, 0)]
        assert counter_clockwise_footprint(closed) == [(0, 0), (10, 0), (10, 10), (0, 10)]

    def test_consecutive_duplicate_vertices_are_dropped(self) -> None:
        assert counter_clockwise_footprint([(0, 0), (10, 0), (10, 0), (10, 10), (0, 10)]) == [
            (0, 0),
            (10, 0),
            (10, 10),
            (0, 10),
        ]

    def test_collinear_vertices_raise(self) -> None:
        with pytest.raises(ValueError, match="zero area"):
            counter_clockwise_footprint([(0, 0), (1, 1), (2, 2)])

    def test_shading_block_from_clockwise_footprint_faces_outward(self) -> None:
        doc = new_document()
        objs = add_shading_block(doc, "Tree", [(0, 0), (0, 10), (10, 10), (10, 0)], height=5.0)
        polys = [get_surface_coords(o) for o in objs]
        assert all(p is not None for p in polys)
        walls = [p for p in polys if p is not None and abs(p.tilt - 90) < 1e-6]
        assert sorted(round(p.azimuth) for p in walls) == [0, 90, 180, 270]
        for p in walls:
            if all(v.x == 0 for v in p.vertices):
                assert round(p.azimuth) == 270
        top = polys[-1]
        assert top is not None
        assert abs(top.tilt) < 1e-6


class TestDetectHorizontalAdjacenciesDisconnected:
    def test_disconnected_overlap_reported_per_piece(self) -> None:
        """A floor across a U-shaped roof's notch overlaps it twice: one adjacency per simple piece."""
        doc = new_document()
        roof = doc.add(
            "BuildingSurface:Detailed",
            "URoof",
            surface_type="Roof",
            outside_boundary_condition="Outdoors",
            validate=False,
        )
        u_shape = [(0, 0), (10, 0), (10, 10), (7, 10), (7, 3), (3, 3), (3, 10), (0, 10)]
        set_surface_coords(roof, Polygon3D([Vector3D(x, y, 3) for x, y in u_shape]))
        floor_srf = doc.add(
            "BuildingSurface:Detailed",
            "Bar",
            surface_type="Floor",
            outside_boundary_condition="Outdoors",
            validate=False,
        )
        rect = [(0, 5), (0, 8), (10, 8), (10, 5)]
        set_surface_coords(floor_srf, Polygon3D([Vector3D(x, y, 3) for x, y in rect]))
        adjs = detect_horizontal_adjacencies(doc)
        assert [round(a.intersection_area, 6) for a in adjs] == [9.0, 9.0]
        assert all(len(a.intersection) == 4 for a in adjs)


class TestTransformsWarnOnZoneOrigins:
    """In a Relative model, zone origins place each zone; the building transforms move vertices only."""

    @staticmethod
    def _two_zone_relative_doc() -> IDFDocument:
        doc = new_document(version=(24, 1, 0))
        doc["GlobalGeometryRules"].first().coordinate_system = "Relative"
        create_block(doc, "A", footprint_rectangle(10, 10), 3.0)
        create_block(doc, "B", footprint_rectangle(10, 10), 3.0)
        doc.getobject("Zone", "B").x_origin = 10.0
        return doc

    @pytest.mark.parametrize(
        "transform",
        [lambda doc: rotate_building(doc, 90), lambda doc: scale_building(doc, 2.0), bounding_box],
        ids=["rotate_building", "scale_building", "bounding_box"],
    )
    def test_transform_warns(self, transform: Callable[[IDFDocument], object]) -> None:
        doc = self._two_zone_relative_doc()
        with pytest.warns(UserWarning, match="translate_to_world"):
            transform(doc)

    @pytest.mark.filterwarnings("error")
    def test_world_model_does_not_warn(self) -> None:
        doc = new_document(version=(24, 1, 0))
        create_block(doc, "A", footprint_rectangle(10, 10), 3.0)
        rotate_building(doc, 90)
        scale_building(doc, 2.0)
        bounding_box(doc)
