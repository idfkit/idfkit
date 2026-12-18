"""Zone floor area and volume: every detailed surface type, and open shells reported."""

from __future__ import annotations

import pytest

from idfkit import IDFDocument, create_block, footprint_rectangle, new_document
from idfkit.geometry import (
    calculate_zone_ceiling_area,
    calculate_zone_floor_area,
    calculate_zone_height,
    calculate_zone_volume,
    get_surface_coords,
)
from idfkit.zoning import footprint_l_shape


def _as_split_types(source: IDFDocument) -> IDFDocument:
    """The same zone with Wall:Detailed / Floor:Detailed / RoofCeiling:Detailed in place of BuildingSurface:Detailed."""
    kinds = {"Wall": "Wall:Detailed", "Floor": "Floor:Detailed", "Roof": "RoofCeiling:Detailed"}
    doc = new_document(version=(24, 1, 0))
    doc.add("Zone", "A")
    for s in source["BuildingSurface:Detailed"]:
        p = get_surface_coords(s)
        assert p is not None
        doc.add(
            kinds[s.surface_type],
            s.name,
            zone_name="A",
            outside_boundary_condition=s.outside_boundary_condition,
            number_of_vertices=len(p.vertices),
            vertices=[
                {"vertex_x_coordinate": v.x, "vertex_y_coordinate": v.y, "vertex_z_coordinate": v.z} for v in p.vertices
            ],
            validate=False,
        )
    return doc


class TestDetailedSurfaceTypes:
    def test_wall_floor_roofceiling_detailed_are_read(self) -> None:
        src = new_document(version=(24, 1, 0))
        create_block(src, "A", footprint_rectangle(10, 10), 3.0)
        doc = _as_split_types(src)
        assert calculate_zone_floor_area(doc, "A") == pytest.approx(100.0)
        assert calculate_zone_ceiling_area(doc, "A") == pytest.approx(100.0)
        assert calculate_zone_height(doc, "A") == pytest.approx(3.0)
        assert calculate_zone_volume(doc, "A") == pytest.approx(300.0)


class TestOpenShell:
    def test_zone_without_roof_warns_and_is_position_independent(self) -> None:
        volumes: list[float] = []
        for origin in [(0.0, 0.0), (1000.0, 1000.0)]:
            doc = new_document(version=(24, 1, 0))
            create_block(doc, "R", footprint_rectangle(10, 10, origin=origin), 3.0)
            doc.remove(doc.getobject("BuildingSurface:Detailed", "R Roof"))
            with pytest.warns(UserWarning, match="closed"):
                volumes.append(calculate_zone_volume(doc, "R"))
        assert volumes[0] == pytest.approx(volumes[1])
        # EnergyPlus's own fallback for an open zone: floor area times height.
        assert volumes[0] == pytest.approx(300.0)

    def test_closed_l_shape_does_not_warn(self) -> None:
        import warnings

        doc = new_document(version=(24, 1, 0))
        create_block(doc, "L", footprint_l_shape(30, 30, 15, 15), 3.0)
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            assert calculate_zone_volume(doc, "L") == pytest.approx(3 * calculate_zone_floor_area(doc, "L"))

    def test_simplified_surfaces_are_reported(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "S")
        doc.add("Floor:Adiabatic", "F", zone_name="S", length=10, width=10, validate=False)
        with pytest.warns(UserWarning, match="Floor:Adiabatic"):
            calculate_zone_floor_area(doc, "S")
