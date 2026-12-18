"""set_wwr: window size and placement, true orientation, and which fenestration it replaces."""

from __future__ import annotations

import pytest
from conftest import fixed_vertices

from idfkit import IDFDocument, create_block, footprint_rectangle, new_document
from idfkit.geometry import (
    Polygon3D,
    Vector3D,
    get_surface_coords,
    polygon_contains_2d,
    set_surface_coords,
    set_wwr,
)
from idfkit.objects import IDFObject
from idfkit.zoning import ZoningScheme


def _wall(doc: IDFDocument, name: str, poly: Polygon3D, obc: str = "Outdoors") -> IDFObject:
    wall = doc.add(
        "BuildingSurface:Detailed",
        name,
        surface_type="Wall",
        zone_name="Z",
        outside_boundary_condition=obc,
        validate=False,
    )
    set_surface_coords(wall, poly)
    return wall


def _xz(poly: Polygon3D) -> list[tuple[float, float]]:
    return [(v.x, v.z) for v in poly.vertices]


def _shrink(points: list[tuple[float, float]], factor: float = 1e-6) -> list[tuple[float, float]]:
    """Pull points a hair toward their mean, so a vertex lying on the wall's edge counts as inside."""
    cx = sum(p[0] for p in points) / len(points)
    cy = sum(p[1] for p in points) / len(points)
    return [(cx + (x - cx) * (1 - factor), cy + (y - cy) * (1 - factor)) for x, y in points]


def _gable_doc() -> IDFDocument:
    doc = new_document(version=(24, 1, 0))
    doc.add("Zone", "Z")
    # A gable end wall facing south: 10 m wide, eaves at 3 m, ridge at 6 m (area 45 m2).
    _wall(
        doc,
        "Gable",
        Polygon3D([Vector3D(0, 0, 3), Vector3D(0, 0, 0), Vector3D(10, 0, 0), Vector3D(10, 0, 3), Vector3D(5, 0, 6)]),
    )
    return doc


class TestSetWWRWindowFitsTheWall:
    """The window's area is wwr x wall area and it lies inside the wall, whatever the wall's shape."""

    def test_rectangular_wall_window_is_centred_scaled_rectangle(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Z")
        _wall(doc, "W", Polygon3D([Vector3D(0, 0, 3), Vector3D(0, 0, 0), Vector3D(10, 0, 0), Vector3D(10, 0, 3)]))
        (win,) = set_wwr(doc, 0.36)
        poly = get_surface_coords(win)
        assert poly is not None
        assert poly.area == pytest.approx(0.36 * 30.0)
        xs = sorted({round(v.x, 6) for v in poly.vertices})
        zs = sorted({round(v.z, 6) for v in poly.vertices})
        assert xs == pytest.approx([2.0, 8.0])
        assert zs == pytest.approx([0.6, 2.4])

    def test_gable_wall_window_area_matches_ratio_and_lies_inside(self) -> None:
        doc = _gable_doc()
        (win,) = set_wwr(doc, 0.4)
        wall = get_surface_coords(doc.getobject("BuildingSurface:Detailed", "Gable"))
        poly = get_surface_coords(win)
        assert wall is not None
        assert poly is not None
        assert poly.area == pytest.approx(0.4 * wall.area)
        assert poly.num_vertices <= 4
        assert polygon_contains_2d(_xz(wall), _shrink(_xz(poly)))
        # Same outward direction as its wall.
        assert poly.normal.dot(wall.normal) == pytest.approx(1.0)

    def test_triangular_wall_window_area_matches_ratio_and_lies_inside(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Z")
        _wall(doc, "Tri", Polygon3D([Vector3D(0, 5, 6), Vector3D(10, 5, 0), Vector3D(0, 5, 0)]))
        (win,) = set_wwr(doc, 0.4)
        wall = get_surface_coords(doc.getobject("BuildingSurface:Detailed", "Tri"))
        poly = get_surface_coords(win)
        assert wall is not None
        assert poly is not None
        assert poly.area == pytest.approx(0.4 * wall.area)
        assert polygon_contains_2d(_xz(wall), _shrink(_xz(poly)))
        assert poly.normal.dot(wall.normal) == pytest.approx(1.0)

    def test_concave_wall_window_lies_inside(self) -> None:
        # An L-shaped (stepped) wall, six vertices: 10 m wide to 3 m, then 4 m wide up to 6 m.
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Z")
        ring = [(0, 6), (0, 0), (10, 0), (10, 3), (4, 3), (4, 6)]
        _wall(doc, "Step", Polygon3D([Vector3D(x, 0, z) for x, z in ring]))
        (win,) = set_wwr(doc, 0.3)
        wall = get_surface_coords(doc.getobject("BuildingSurface:Detailed", "Step"))
        poly = get_surface_coords(win)
        assert wall is not None
        assert poly is not None
        assert poly.area == pytest.approx(0.3 * wall.area)
        assert polygon_contains_2d(_xz(wall), _shrink(_xz(poly)))

    def test_window_that_cannot_fit_warns_and_keeps_existing_glazing(self) -> None:
        # The largest rectangle inside a triangle covers half of it; at 0.9 a rectangle cannot fit,
        # but a triangle scaled about its centre can, so use a pentagon whose best rectangle is small.
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Z")
        ring = [(0, 0), (10, 0), (10, 1), (5, 8), (0, 1)]
        _wall(doc, "Spire", Polygon3D([Vector3D(x, 0, z) for x, z in reversed(ring)]))
        doc.add(
            "FenestrationSurface:Detailed",
            "Old",
            {
                "surface_type": "Window",
                "building_surface_name": "Spire",
                "number_of_vertices": 4,
                **fixed_vertices((2, 0, 0.8), (2, 0, 0.2), (8, 0, 0.2), (8, 0, 0.8)),
            },
            validate=False,
        )
        with pytest.warns(UserWarning, match="Spire"):
            new = set_wwr(doc, 0.9)
        assert new == []
        assert doc.getobject("FenestrationSurface:Detailed", "Old") is not None


class TestSetWWRTrueOrientation:
    """``orientation`` selects walls by the direction they face in the world, not in the model's axes."""

    def test_north_axis_is_applied(self) -> None:
        doc = new_document(version=(24, 1, 0))
        create_block(doc, "B", footprint_rectangle(30, 20), 3.0)
        if doc["Building"]:
            doc["Building"].first().north_axis = 90.0
        else:
            doc.add("Building", "Bldg", north_axis=90.0)
        # Wall 1 faces model -y ("south"); turned 90 deg clockwise it faces west.
        south = [w.building_surface_name for w in set_wwr(doc, 0.4, orientation="south")]
        assert south == ["B Wall 2"]  # Wall 2 faces model +x ("east"), which now faces south.

    def test_clockwise_vertex_entry_is_honoured(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc["GlobalGeometryRules"].first().vertex_entry_direction = "Clockwise"
        create_block(doc, "B", footprint_rectangle(30, 20), 3.0)
        south = [w.building_surface_name for w in set_wwr(doc, 0.4, orientation="south")]
        assert south == ["B Wall 1"]

    def test_clockwise_window_follows_wall_winding(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc["GlobalGeometryRules"].first().vertex_entry_direction = "Clockwise"
        create_block(doc, "B", footprint_rectangle(30, 20), 3.0)
        (win,) = set_wwr(doc, 0.4, orientation="south")
        wall = get_surface_coords(doc.getobject("BuildingSurface:Detailed", "B Wall 1"))
        poly = get_surface_coords(win)
        assert wall is not None
        assert poly is not None
        assert poly.normal.dot(wall.normal) == pytest.approx(1.0)

    def test_zone_relative_north_is_applied_in_relative_models(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc["GlobalGeometryRules"].first().coordinate_system = "Relative"
        create_block(doc, "B", footprint_rectangle(30, 20), 3.0)
        doc.getobject("Zone", "B").direction_of_relative_north = 180.0
        south = [w.building_surface_name for w in set_wwr(doc, 0.4, orientation="south")]
        assert south == ["B Wall 3"]


class TestSetWWRLeavesOtherFenestration:
    """Only exterior walls are re-glazed; doors and non-exterior glazing are kept, simple windows replaced."""

    def test_interior_wall_glazing_is_kept(self) -> None:
        doc = new_document(version=(24, 1, 0))
        create_block(doc, "B", footprint_rectangle(30, 20), 3.0, zoning=ZoningScheme.CORE_PERIMETER)
        interior = next(
            w
            for w in doc["BuildingSurface:Detailed"]
            if w.surface_type == "Wall" and w.outside_boundary_condition == "Surface"
        )
        c = get_surface_coords(interior)
        assert c is not None
        v = c.vertices
        pts = [v[0] * 0.9 + v[2] * 0.1, v[1] * 0.9 + v[3] * 0.1, v[2] * 0.9 + v[0] * 0.1, v[3] * 0.9 + v[1] * 0.1]
        doc.add(
            "FenestrationSurface:Detailed",
            "InteriorGlass",
            {
                "surface_type": "Window",
                "building_surface_name": interior.name,
                "number_of_vertices": 4,
                **fixed_vertices(*(p.as_tuple() for p in pts)),
            },
            validate=False,
        )
        set_wwr(doc, 0.3)
        assert doc.getobject("FenestrationSurface:Detailed", "InteriorGlass") is not None

    def test_doors_on_exterior_walls_are_kept(self) -> None:
        doc = new_document(version=(24, 1, 0))
        create_block(doc, "B", footprint_rectangle(30, 20), 3.0)
        doc.add(
            "FenestrationSurface:Detailed",
            "ExtDoor",
            {
                "surface_type": "Door",
                "building_surface_name": "B Wall 1",
                "number_of_vertices": 4,
                **fixed_vertices((1, 0, 2.1), (1, 0, 0), (2, 0, 0), (2, 0, 2.1)),
            },
            validate=False,
        )
        doc.add("Door", "SimpleDoor", building_surface_name="B Wall 1", validate=False)
        set_wwr(doc, 0.3)
        assert doc.getobject("FenestrationSurface:Detailed", "ExtDoor") is not None
        assert doc.getobject("Door", "SimpleDoor") is not None

    def test_simple_window_is_replaced(self) -> None:
        doc = new_document(version=(24, 1, 0))
        create_block(doc, "B", footprint_rectangle(30, 20), 3.0)
        doc.add(
            "Window",
            "W1",
            building_surface_name="B Wall 1",
            construction_name="Glass",
            starting_x_coordinate=1,
            starting_z_coordinate=1,
            length=5,
            height=1.5,
            validate=False,
        )
        new = set_wwr(doc, 0.4)
        assert doc.getobject("Window", "W1") is None
        on_wall_1 = [w for w in new if w.building_surface_name == "B Wall 1"]
        assert len(on_wall_1) == 1
        assert on_wall_1[0].construction_name == "Glass"

    def test_door_overlapping_new_window_warns(self) -> None:
        doc = new_document(version=(24, 1, 0))
        create_block(doc, "B", footprint_rectangle(30, 20), 3.0)
        # A wide door across the middle of the wall, where the centred window goes.
        doc.add(
            "FenestrationSurface:Detailed",
            "BigDoor",
            {
                "surface_type": "GlassDoor",
                "building_surface_name": "B Wall 1",
                "number_of_vertices": 4,
                **fixed_vertices((10, 0, 2.5), (10, 0, 0), (20, 0, 0), (20, 0, 2.5)),
            },
            validate=False,
        )
        with pytest.warns(UserWarning, match="BigDoor"):
            set_wwr(doc, 0.4)
