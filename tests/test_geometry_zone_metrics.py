"""Zone floor area and volume: every detailed surface type, and open shells reported."""

from __future__ import annotations

import json
import warnings
from pathlib import Path
from typing import Any

import pytest

from idfkit import IDFDocument, create_block, footprint_rectangle, new_document
from idfkit.geometry import (
    Polygon3D,
    Vector3D,
    calculate_zone_ceiling_area,
    calculate_zone_floor_area,
    calculate_zone_height,
    calculate_zone_volume,
    get_surface_coords,
    set_surface_coords,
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
        obj = doc.add(
            kinds[s.surface_type],
            s.name,
            zone_name="A",
            outside_boundary_condition=s.outside_boundary_condition,
            validate=False,
        )
        set_surface_coords(obj, p)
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

    @pytest.mark.filterwarnings("error")
    def test_closed_l_shape_does_not_warn(self) -> None:
        doc = new_document(version=(24, 1, 0))
        create_block(doc, "L", footprint_l_shape(30, 30, 15, 15), 3.0)
        assert calculate_zone_volume(doc, "L") == pytest.approx(3 * calculate_zone_floor_area(doc, "L"))

    def test_simplified_surfaces_are_reported(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "S")
        doc.add("Floor:Adiabatic", "F", zone_name="S", length=10, width=10, validate=False)
        with pytest.warns(UserWarning, match="Floor:Adiabatic"):
            calculate_zone_floor_area(doc, "S")


# Zone models run through EnergyPlus 24.1.0, with the volume it reported in the eio "Zone Information"
# line and how eplusout.err says it got there. See the fixture's "_source".
_EPLUS_VOLUMES = json.loads(
    (Path(__file__).parent / "fixtures" / "geometry" / "zone_volume_energyplus.json").read_text()
)


def _eplus_case_doc(case: dict[str, Any]) -> IDFDocument:
    doc = new_document(version=(24, 1, 0))
    doc.add("Zone", "Z")
    for s in case["surfaces"]:
        obj = doc.add(
            "BuildingSurface:Detailed", s["name"], surface_type=s["surface_type"], zone_name="Z", validate=False
        )
        set_surface_coords(obj, Polygon3D([Vector3D(*v) for v in s["vertices"]]))
    for s in case["simplified"]:
        doc.add(
            s["type"],
            s["name"],
            zone_name="Z",
            tilt_angle=s["tilt_angle"],
            length=s["length"],
            width=s["width"],
            validate=False,
        )
    return doc


_COMPUTED = {k: v for k, v in _EPLUS_VOLUMES["cases"].items() if v["err_severe"] is None}
_NOT_COMPUTED = {k: v for k, v in _EPLUS_VOLUMES["cases"].items() if v["err_severe"] is not None}


class TestClockwiseVertexEntry:
    @pytest.mark.filterwarnings("error")
    def test_clockwise_model_has_the_volume_of_the_same_counterclockwise_one(self) -> None:
        """EnergyPlus reverses every ring of a ``Clockwise`` model on input; the volume does not change."""
        doc = new_document(version=(24, 1, 0))
        create_block(doc, "B", footprint_rectangle(10, 6, origin=(2.0, 3.0)), 3.0)
        for surface in doc["BuildingSurface:Detailed"]:
            poly = get_surface_coords(surface)
            assert poly is not None
            set_surface_coords(surface, Polygon3D(list(reversed(poly.vertices))))
        doc["GlobalGeometryRules"].first().vertex_entry_direction = "Clockwise"

        assert calculate_zone_volume(doc, "B") == pytest.approx(180.0)


class TestMatchesEnergyPlus:
    @pytest.mark.parametrize("name", sorted(_COMPUTED))
    def test_volume_matches_energyplus(self, name: str) -> None:
        case = _COMPUTED[name]
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            volume = calculate_zone_volume(_eplus_case_doc(case), "Z")
        assert volume == pytest.approx(case["eio_volume"], abs=0.01)
        open_shell = [w for w in caught if "not a closed" in str(w.message)]
        # EnergyPlus names a fallback method only for a zone it finds open; so does idfkit.
        assert bool(open_shell) == (case["err_volume_method"] is not None) or bool(case["simplified"])

    @pytest.mark.parametrize("name", sorted(_NOT_COMPUTED))
    def test_zone_energyplus_cannot_measure_is_reported(self, name: str) -> None:
        with pytest.warns(UserWarning, match="EnergyPlus cannot calculate"):
            calculate_zone_volume(_eplus_case_doc(_NOT_COMPUTED[name]), "Z")
