"""Tests for thermal property calculations."""

from __future__ import annotations

import csv
import dataclasses
import math
from pathlib import Path

import pytest

from idfkit import IDFDocument, load_idf, new_document
from idfkit.exceptions import DanglingReferenceError
from idfkit.objects import IDFObject
from idfkit.thermal import (
    FILM_RESISTANCE,
    NFRC_FILM_COEFFICIENTS,
    GasMixture,
    calculate_r_value,
    calculate_shgc,
    calculate_u_value,
    calculate_visible_transmittance,
    get_construction_layers,
    get_thermal_properties,
)
from idfkit.thermal.gas import (
    TYPICAL_GAP_R_VALUES,
    gas_gap_resistance,
    get_gas_properties,
    typical_gap_r_value,
)


class TestGasProperties:
    """Tests for gas property correlations."""

    def test_get_gas_properties_air(self) -> None:
        props = get_gas_properties("Air")
        assert props.molecular_weight == pytest.approx(28.97, rel=0.01)

    def test_get_gas_properties_argon(self) -> None:
        props = get_gas_properties("Argon")
        assert props.molecular_weight == pytest.approx(39.948, rel=0.01)

    def test_get_gas_properties_krypton(self) -> None:
        props = get_gas_properties("Krypton")
        assert props.molecular_weight == pytest.approx(83.80, rel=0.01)

    def test_get_gas_properties_xenon(self) -> None:
        props = get_gas_properties("Xenon")
        assert props.molecular_weight == pytest.approx(131.30, rel=0.01)

    def test_get_gas_properties_case_insensitive(self) -> None:
        props1 = get_gas_properties("air")
        props2 = get_gas_properties("AIR")
        props3 = get_gas_properties("Air")
        assert props1 == props2 == props3

    def test_get_gas_properties_unknown_raises(self) -> None:
        with pytest.raises(ValueError, match="Unknown gas type"):
            get_gas_properties("Helium")

    def test_conductivity_increases_with_temperature(self) -> None:
        props = get_gas_properties("Air")
        k_low = props.conductivity(273.15)  # 0°C
        k_high = props.conductivity(323.15)  # 50°C
        assert k_high > k_low

    @pytest.mark.parametrize("gas", ["Air", "Argon", "Krypton"])
    def test_typical_gap_r_value_at_a_table_entry(self, gas: str) -> None:
        assert typical_gap_r_value(gas, 12) == pytest.approx(gas_gap_resistance(gas, 0.012))

    def test_typical_gap_r_value_interpolates(self) -> None:
        r_6 = typical_gap_r_value("Argon", 6)
        r_9 = typical_gap_r_value("Argon", 9)
        r_7 = typical_gap_r_value("Argon", 7.5)
        # Should be between the two known values
        assert r_6 < r_7 < r_9

    def test_typical_gap_r_value_falls_back_to_calculation(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """When gas type is not in TYPICAL_GAP_R_VALUES, fall back to gas_gap_resistance."""
        # Temporarily remove AIR from the lookup table
        monkeypatch.delitem(TYPICAL_GAP_R_VALUES, "AIR")
        r = typical_gap_r_value("Air", 12)
        assert r > 0

    def test_gas_gap_resistance_returns_positive(self) -> None:
        r = gas_gap_resistance("Air", 0.012)
        assert r > 0

    def test_gas_gap_resistance_horizontal_tilt(self) -> None:
        """Test gas_gap_resistance with tilt < 60 (more horizontal orientation)."""
        r_vertical = gas_gap_resistance("Air", 0.012, tilt=90.0)
        r_horizontal = gas_gap_resistance("Air", 0.012, tilt=30.0)
        # Both should be positive
        assert r_vertical > 0
        assert r_horizontal > 0

    def test_gas_gap_resistance_low_e(self) -> None:
        """Low-E coating should increase gap thermal resistance."""
        r_clear = gas_gap_resistance("Air", 0.012, emissivity_1=0.84, emissivity_2=0.84)
        r_low_e = gas_gap_resistance("Air", 0.012, emissivity_1=0.84, emissivity_2=0.10)
        assert r_low_e > r_clear


class TestOpaqueConstruction:
    """Tests for opaque construction thermal calculations."""

    @pytest.fixture
    def simple_wall(self) -> IDFObject:
        """Create a simple wall construction."""
        doc = new_document(version=(24, 1, 0))

        # Add materials
        doc.add(
            "Material",
            "Concrete",
            {
                "roughness": "MediumRough",
                "thickness": 0.2,
                "conductivity": 1.7,
                "density": 2300,
                "specific_heat": 900,
            },
        )
        doc.add(
            "Material",
            "Insulation",
            {
                "roughness": "MediumSmooth",
                "thickness": 0.05,
                "conductivity": 0.04,
                "density": 30,
                "specific_heat": 1000,
            },
        )
        doc.add(
            "Material",
            "Gypsum",
            {
                "roughness": "Smooth",
                "thickness": 0.013,
                "conductivity": 0.16,
                "density": 800,
                "specific_heat": 1000,
            },
        )

        # Add construction
        doc.add(
            "Construction",
            "InsulatedWall",
            {
                "outside_layer": "Concrete",
                "layer_2": "Insulation",
                "layer_3": "Gypsum",
            },
        )

        return doc["Construction"]["InsulatedWall"]

    @pytest.fixture
    def wall_with_air_gap(self) -> IDFObject:
        """Create a wall with an air gap."""
        doc = new_document(version=(24, 1, 0))

        doc.add(
            "Material",
            "Brick",
            {
                "roughness": "Rough",
                "thickness": 0.1,
                "conductivity": 0.6,
                "density": 1800,
                "specific_heat": 900,
            },
        )
        doc.add(
            "Material:AirGap",
            "AirGap",
            {"thermal_resistance": 0.15},
        )
        doc.add(
            "Material",
            "Block",
            {
                "roughness": "MediumRough",
                "thickness": 0.1,
                "conductivity": 0.8,
                "density": 1600,
                "specific_heat": 900,
            },
        )

        doc.add(
            "Construction",
            "CavityWall",
            {
                "outside_layer": "Brick",
                "layer_2": "AirGap",
                "layer_3": "Block",
            },
        )

        return doc["Construction"]["CavityWall"]

    @pytest.fixture
    def wall_with_nomass(self) -> IDFObject:
        """Create a wall with a no-mass layer."""
        doc = new_document(version=(24, 1, 0))

        doc.add(
            "Material",
            "Concrete",
            {
                "roughness": "MediumRough",
                "thickness": 0.2,
                "conductivity": 1.7,
                "density": 2300,
                "specific_heat": 900,
            },
        )
        doc.add(
            "Material:NoMass",
            "RigidInsulation",
            {"thermal_resistance": 1.5, "roughness": "Smooth"},
        )

        doc.add(
            "Construction",
            "InsulatedMass",
            {
                "outside_layer": "Concrete",
                "layer_2": "RigidInsulation",
            },
        )

        return doc["Construction"]["InsulatedMass"]

    def test_get_construction_layers(self, simple_wall: IDFObject) -> None:
        layers = get_construction_layers(simple_wall)
        assert len(layers) == 3
        assert layers[0].name == "Concrete"
        assert layers[1].name == "Insulation"
        assert layers[2].name == "Gypsum"

    def test_layer_r_values(self, simple_wall: IDFObject) -> None:
        layers = get_construction_layers(simple_wall)

        # Concrete: 0.2 / 1.7 = 0.118
        assert layers[0].r_value == pytest.approx(0.2 / 1.7, rel=0.01)

        # Insulation: 0.05 / 0.04 = 1.25
        assert layers[1].r_value == pytest.approx(0.05 / 0.04, rel=0.01)

        # Gypsum: 0.013 / 0.16 = 0.081
        assert layers[2].r_value == pytest.approx(0.013 / 0.16, rel=0.01)

    def test_calculate_r_value_without_films(self, simple_wall: IDFObject) -> None:
        r = calculate_r_value(simple_wall, include_films=False)
        expected = (0.2 / 1.7) + (0.05 / 0.04) + (0.013 / 0.16)
        assert r == pytest.approx(expected, rel=0.01)

    def test_calculate_r_value_with_films(self, simple_wall: IDFObject) -> None:
        r = calculate_r_value(simple_wall, include_films=True)
        expected = (
            FILM_RESISTANCE["exterior"] + (0.2 / 1.7) + (0.05 / 0.04) + (0.013 / 0.16) + FILM_RESISTANCE["interior"]
        )
        assert r == pytest.approx(expected, rel=0.01)

    def test_calculate_u_value(self, simple_wall: IDFObject) -> None:
        u = calculate_u_value(simple_wall)
        r = calculate_r_value(simple_wall, include_films=True)
        assert u == pytest.approx(1.0 / r, rel=0.01)

    def test_air_gap_resistance(self, wall_with_air_gap: IDFObject) -> None:
        layers = get_construction_layers(wall_with_air_gap)
        assert layers[1].r_value == pytest.approx(0.15, rel=0.01)
        assert layers[1].is_gas is True
        assert layers[1].gas_type == "Air"

    def test_nomass_resistance(self, wall_with_nomass: IDFObject) -> None:
        layers = get_construction_layers(wall_with_nomass)
        assert layers[1].r_value == pytest.approx(1.5, rel=0.01)
        assert layers[1].thickness is None

    def test_get_thermal_properties(self, simple_wall: IDFObject) -> None:
        props = get_thermal_properties(simple_wall)

        assert props.name == "InsulatedWall"
        assert len(props.layers) == 3
        assert props.is_glazing is False
        assert props.shgc is None
        assert props.u_value > 0
        assert props.r_value > 0
        assert props.r_value_with_films > props.r_value

    def test_shgc_returns_none_for_opaque(self, simple_wall: IDFObject) -> None:
        shgc = calculate_shgc(simple_wall)
        assert shgc is None

    def test_visible_transmittance_returns_none_for_opaque(self, simple_wall: IDFObject) -> None:
        vt = calculate_visible_transmittance(simple_wall)
        assert vt is None


class TestGlazingConstruction:
    """Tests for glazing construction thermal calculations."""

    @pytest.fixture
    def simple_glazing(self) -> IDFObject:
        """Create a simple glazing system."""
        doc = new_document(version=(24, 1, 0))

        doc.add(
            "WindowMaterial:SimpleGlazingSystem",
            "SimpleWindow",
            {
                "u_factor": 2.0,
                "solar_heat_gain_coefficient": 0.4,
                "visible_transmittance": 0.6,
            },
        )

        doc.add(
            "Construction",
            "SimpleGlazing",
            {"outside_layer": "SimpleWindow"},
        )

        return doc["Construction"]["SimpleGlazing"]

    @pytest.fixture
    def double_glazing(self) -> IDFObject:
        """Create a double-pane glazing system."""
        doc = new_document(version=(24, 1, 0))

        doc.add(
            "WindowMaterial:Glazing",
            "ClearGlass",
            {
                "optical_data_type": "SpectralAverage",
                "thickness": 0.006,
                "conductivity": 1.0,
                "solar_transmittance_at_normal_incidence": 0.775,
                "front_side_solar_reflectance_at_normal_incidence": 0.071,
                "back_side_solar_reflectance_at_normal_incidence": 0.071,
                "visible_transmittance_at_normal_incidence": 0.881,
                "front_side_infrared_hemispherical_emissivity": 0.84,
                "back_side_infrared_hemispherical_emissivity": 0.84,
            },
        )

        doc.add(
            "WindowMaterial:Gas",
            "ArgonGap",
            {
                "gas_type": "Argon",
                "thickness": 0.012,
            },
        )

        doc.add(
            "Construction",
            "DoubleGlazing",
            {
                "outside_layer": "ClearGlass",
                "layer_2": "ArgonGap",
                "layer_3": "ClearGlass",
            },
        )

        return doc["Construction"]["DoubleGlazing"]

    @pytest.fixture
    def low_e_glazing(self) -> IDFObject:
        """Create a low-e glazing system."""
        doc = new_document(version=(24, 1, 0))

        doc.add(
            "WindowMaterial:Glazing",
            "ClearGlass",
            {
                "optical_data_type": "SpectralAverage",
                "thickness": 0.006,
                "conductivity": 1.0,
                "solar_transmittance_at_normal_incidence": 0.6,
                "front_side_solar_reflectance_at_normal_incidence": 0.17,
                "back_side_solar_reflectance_at_normal_incidence": 0.22,
                "visible_transmittance_at_normal_incidence": 0.78,
                "front_side_infrared_hemispherical_emissivity": 0.84,
                "back_side_infrared_hemispherical_emissivity": 0.10,  # Low-E coating
            },
        )

        doc.add(
            "WindowMaterial:Gas",
            "ArgonGap",
            {
                "gas_type": "Argon",
                "thickness": 0.012,
            },
        )

        doc.add(
            "WindowMaterial:Glazing",
            "ClearGlassInner",
            {
                "optical_data_type": "SpectralAverage",
                "thickness": 0.006,
                "conductivity": 1.0,
                "solar_transmittance_at_normal_incidence": 0.775,
                "front_side_solar_reflectance_at_normal_incidence": 0.071,
                "back_side_solar_reflectance_at_normal_incidence": 0.071,
                "visible_transmittance_at_normal_incidence": 0.881,
                "front_side_infrared_hemispherical_emissivity": 0.84,
                "back_side_infrared_hemispherical_emissivity": 0.84,
            },
        )

        doc.add(
            "Construction",
            "LowEGlazing",
            {
                "outside_layer": "ClearGlass",
                "layer_2": "ArgonGap",
                "layer_3": "ClearGlassInner",
            },
        )

        return doc["Construction"]["LowEGlazing"]

    def test_simple_glazing_u_value(self, simple_glazing: IDFObject) -> None:
        u = calculate_u_value(simple_glazing)
        # SimpleGlazingSystem provides U-factor directly
        assert u == pytest.approx(2.0, rel=0.01)

    def test_simple_glazing_shgc(self, simple_glazing: IDFObject) -> None:
        shgc = calculate_shgc(simple_glazing)
        assert shgc == pytest.approx(0.4, rel=0.01)

    def test_simple_glazing_visible_transmittance(self, simple_glazing: IDFObject) -> None:
        vt = calculate_visible_transmittance(simple_glazing)
        assert vt == pytest.approx(0.6, rel=0.01)

    def test_simple_glazing_r_value_without_films(self, simple_glazing: IDFObject) -> None:
        """SimpleGlazingSystem include_films=False should subtract NFRC film resistances."""
        r_with = calculate_r_value(simple_glazing, include_films=True)
        r_without = calculate_r_value(simple_glazing, include_films=False)
        film_r = 1.0 / NFRC_FILM_COEFFICIENTS["exterior"] + 1.0 / NFRC_FILM_COEFFICIENTS["interior"]
        assert r_with == pytest.approx(0.5, rel=0.01)  # 1/2.0
        assert r_without == pytest.approx(r_with - film_r, rel=0.01)
        assert r_without < r_with

    def test_simple_glazing_thermal_properties_r_values_differ(self, simple_glazing: IDFObject) -> None:
        """get_thermal_properties should report different r_value and r_value_with_films."""
        props = get_thermal_properties(simple_glazing)
        assert props.r_value_with_films > props.r_value

    def test_double_glazing_layers(self, double_glazing: IDFObject) -> None:
        layers = get_construction_layers(double_glazing)
        assert len(layers) == 3
        assert layers[0].is_glazing is True
        assert layers[1].is_gas is True
        assert layers[1].gas_type == "Argon"
        assert layers[2].is_glazing is True

    def test_double_glazing_u_value(self, double_glazing: IDFObject) -> None:
        u = calculate_u_value(double_glazing)
        # Typical double glazing U-value is around 1.5-3.5 W/m²K
        # (simplified calculation gives slightly higher values)
        assert 1.0 < u < 4.0

    def test_double_glazing_shgc(self, double_glazing: IDFObject) -> None:
        shgc = calculate_shgc(double_glazing)
        # SHGC should be less than single pane transmittance
        assert shgc is not None
        assert 0.3 < shgc < 0.8

    def test_double_glazing_visible_transmittance(self, double_glazing: IDFObject) -> None:
        vt = calculate_visible_transmittance(double_glazing)
        assert vt is not None
        # Product of two panes of clear glass (0.881 * 0.881 ≈ 0.776)
        assert 0.5 < vt < 0.9

    def test_low_e_layer_detected(self, low_e_glazing: IDFObject) -> None:
        layers = get_construction_layers(low_e_glazing)
        # First layer has low-e on back side
        assert layers[0].emissivity_back is not None
        assert layers[0].emissivity_back < 0.2
        # ... and the argon gap it faces is more resistive than one between clear panes
        assert layers[1].r_value == pytest.approx(
            gas_gap_resistance("Argon", 0.012, emissivity_1=0.10, emissivity_2=0.84)
        )
        assert layers[1].r_value > gas_gap_resistance("Argon", 0.012)

    def test_get_thermal_properties_glazing(self, double_glazing: IDFObject) -> None:
        props = get_thermal_properties(double_glazing)

        assert props.name == "DoubleGlazing"
        assert props.is_glazing is True
        assert props.shgc is not None
        assert props.u_value > 0


class TestEdgeCases:
    """Tests for edge cases and error handling."""

    def test_construction_with_missing_material_raises(self) -> None:
        """A layer naming no material raises instead of being left out of the R-value."""
        doc = new_document(version=(24, 1, 0))
        doc.add(
            "Construction",
            "MissingMaterial",
            {"outside_layer": "NonexistentMaterial"},
        )
        construction = doc["Construction"]["MissingMaterial"]

        with pytest.raises(
            DanglingReferenceError, match=r"'MissingMaterial' field 'outside_layer'.*'NonexistentMaterial'"
        ):
            get_construction_layers(construction)
        with pytest.raises(DanglingReferenceError):
            calculate_r_value(construction)

    def test_misspelt_layer_raises_with_the_closest_material(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add(
            "Material",
            "Concrete",
            roughness="Rough",
            thickness=0.2,
            conductivity=1.7,
            density=2000.0,
            specific_heat=900.0,
        )
        doc.add(
            "Material",
            "Insulation",
            roughness="Rough",
            thickness=0.1,
            conductivity=0.04,
            density=30.0,
            specific_heat=900.0,
        )
        doc.add("Construction", "Wall", outside_layer="Concrete", layer_2="Insulx", validate=False)
        wall = doc["Construction"]["Wall"]

        for calculate in (calculate_r_value, calculate_u_value, calculate_shgc):
            with pytest.raises(DanglingReferenceError, match="Did you mean 'Insulation'") as excinfo:
                calculate(wall)
            assert excinfo.value.source is wall
            assert excinfo.value.field == "layer_2"
            assert excinfo.value.target == "Insulx"
            assert excinfo.value.suggestion == "Insulation"

    def test_layer_of_a_type_not_computed_is_left_out_with_a_warning(self) -> None:
        """A shade is a valid layer the calculations do not model: it is skipped and named, not refused."""
        doc = new_document(version=(24, 1, 0))
        doc.add("WindowMaterial:SimpleGlazingSystem", "Glass", u_factor=2.0, solar_heat_gain_coefficient=0.4)
        doc.add(
            "WindowMaterial:Shade",
            "Shade",
            solar_transmittance=0.1,
            solar_reflectance=0.5,
            visible_transmittance=0.1,
            visible_reflectance=0.5,
            infrared_hemispherical_emissivity=0.9,
            infrared_transmittance=0.0,
            thickness=0.003,
            conductivity=0.1,
            validate=False,
        )
        doc.add("Construction", "ShadedWindow", outside_layer="Shade", layer_2="Glass")

        with pytest.warns(UserWarning, match=r"layer 'Shade' \(WindowMaterial:Shade\) is not modelled"):
            layers = get_construction_layers(doc["Construction"]["ShadedWindow"])

        assert [layer.name for layer in layers] == ["Glass"]

    def test_construction_without_document_raises(self) -> None:
        obj = IDFObject(
            obj_type="Construction",
            name="Orphan",
            data={"outside_layer": "SomeMaterial"},
        )

        with pytest.raises(ValueError, match="'Orphan' is not in a document"):
            get_construction_layers(obj)

    def test_gas_gap_resistance_invalid_thickness_raises(self) -> None:
        with pytest.raises(ValueError, match="thickness"):
            gas_gap_resistance("Air", thickness=0.0)

    def test_gas_gap_resistance_invalid_emissivity_raises(self) -> None:
        with pytest.raises(ValueError, match="Emissivities"):
            gas_gap_resistance("Air", thickness=0.012, emissivity_1=0.0)

    def test_typical_gap_r_value_below_table_uses_physics(self) -> None:
        """Below the 6 mm table minimum it computes the gap rather than clamping to the 6 mm value."""
        r = typical_gap_r_value("Air", 3.0)
        assert r == pytest.approx(gas_gap_resistance("Air", 0.003))
        assert r < typical_gap_r_value("Air", 6.0)

    def test_typical_gap_r_value_above_table_uses_physics(self) -> None:
        """Above the 15 mm table maximum it computes the gap rather than clamping to the 15 mm value."""
        assert typical_gap_r_value("Air", 100.0) == pytest.approx(gas_gap_resistance("Air", 0.1))

    def test_calculate_r_value_empty_construction_returns_zero(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Construction", "Empty", {}, validate=False)
        r = calculate_r_value(doc["Construction"]["Empty"])
        assert r == 0.0

    def test_calculate_shgc_empty_construction_returns_none(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Construction", "Empty", {}, validate=False)
        assert calculate_shgc(doc["Construction"]["Empty"]) is None

    def test_calculate_visible_transmittance_empty_returns_none(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Construction", "Empty", {}, validate=False)
        assert calculate_visible_transmittance(doc["Construction"]["Empty"]) is None

    def test_calculate_u_value_empty_construction_returns_zero(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Construction", "Empty", {}, validate=False)
        assert calculate_u_value(doc["Construction"]["Empty"]) == 0.0

    def test_glazing_shgc_without_reflectance_returns_tau_direct(self) -> None:
        """SHGC falls back to tau_direct when no solar_reflectance_front."""
        doc = new_document(version=(24, 1, 0))
        doc.add(
            "WindowMaterial:Glazing",
            "NoReflGlass",
            {
                "optical_data_type": "SpectralAverage",
                "thickness": 0.006,
                "conductivity": 1.0,
                "solar_transmittance_at_normal_incidence": 0.8,
                # no solar_reflectance_front → falls back to tau_direct
                "visible_transmittance_at_normal_incidence": 0.9,
            },
        )
        doc.add("Construction", "NoReflGlazing", {"outside_layer": "NoReflGlass"})
        shgc = calculate_shgc(doc["Construction"]["NoReflGlazing"])
        assert shgc is not None
        assert pytest.approx(shgc, rel=0.01) == 0.8  # tau_direct = 0.8

    def test_unknown_material_type_yields_zero_r(self) -> None:
        """Unknown material obj_type produces LayerThermalProperties with r_value=0."""
        from idfkit.thermal.properties import _extract_layer_properties  # pyright: ignore[reportPrivateUsage]

        obj = IDFObject(obj_type="Material:UnknownType", name="Weird")
        layer = _extract_layer_properties(obj)
        assert layer.r_value == 0.0
        assert layer.obj_type == "Material:UnknownType"

    def test_glazing_layer_without_solar_transmittance_has_no_shgc(self) -> None:
        """A pane with no normal-incidence solar transmittance makes the SHGC unknown, not 1.0."""
        doc = new_document(version=(24, 1, 0))
        doc.add(
            "WindowMaterial:Glazing",
            "NoTauGlass",
            {
                "optical_data_type": "SpectralAverage",
                "thickness": 0.006,
                "conductivity": 1.0,
                # No solar_transmittance_at_normal_incidence → solar_transmittance is None
                "visible_transmittance_at_normal_incidence": 0.9,
            },
        )
        doc.add("Construction", "NoTauGlazing", {"outside_layer": "NoTauGlass"})
        shgc = calculate_shgc(doc["Construction"]["NoTauGlazing"])
        assert shgc is None


def _glazing(doc: IDFDocument, name: str, *, emissivity_back: float = 0.84, **overrides: object) -> None:
    fields: dict[str, object] = {
        "optical_data_type": "SpectralAverage",
        "thickness": 0.006,
        "conductivity": 0.9,
        "solar_transmittance_at_normal_incidence": 0.775,
        "front_side_solar_reflectance_at_normal_incidence": 0.071,
        "back_side_solar_reflectance_at_normal_incidence": 0.071,
        "visible_transmittance_at_normal_incidence": 0.881,
        "front_side_visible_reflectance_at_normal_incidence": 0.08,
        "back_side_visible_reflectance_at_normal_incidence": 0.08,
        "infrared_transmittance_at_normal_incidence": 0.0,
        "front_side_infrared_hemispherical_emissivity": 0.84,
        "back_side_infrared_hemispherical_emissivity": emissivity_back,
    }
    fields.update(overrides)
    doc.add("WindowMaterial:Glazing", name, fields)


class TestGlazingGapPhysics:
    """Gas gaps between panes use the facing emissivities and every EnergyPlus gas layer type."""

    def test_low_e_coating_facing_the_gap_lowers_u_value(self) -> None:
        doc = new_document(version=(24, 1, 0))
        _glazing(doc, "Clear")
        _glazing(doc, "LowE", emissivity_back=0.04)
        doc.add("WindowMaterial:Gas", "Air13", gas_type="Air", thickness=0.0127)
        clear = doc.add("Construction", "Clear", outside_layer="Clear", layer_2="Air13", layer_3="Clear")
        low_e = doc.add("Construction", "LowE", outside_layer="LowE", layer_2="Air13", layer_3="Clear")

        gap = get_construction_layers(low_e)[1]
        assert gap.r_value == pytest.approx(gas_gap_resistance("Air", 0.0127, emissivity_1=0.04, emissivity_2=0.84))
        assert calculate_u_value(low_e) < calculate_u_value(clear) - 0.8

    def test_gas_mixture_layer_is_computed(self) -> None:
        doc = new_document(version=(24, 1, 0))
        _glazing(doc, "Clear")
        doc.add("WindowMaterial:Gas", "Ar13", gas_type="Argon", thickness=0.0127)
        doc.add("WindowMaterial:Gas", "Air13", gas_type="Air", thickness=0.0127)
        doc.add(
            "WindowMaterial:GasMixture",
            "ArAir13",
            thickness=0.0127,
            number_of_gases_in_mixture=2,
            gas_1_type="Argon",
            gas_1_fraction=0.9,
            gas_2_type="Air",
            gas_2_fraction=0.1,
        )
        mix = doc.add("Construction", "Mix", outside_layer="Clear", layer_2="ArAir13", layer_3="Clear")
        argon = doc.add("Construction", "Ar", outside_layer="Clear", layer_2="Ar13", layer_3="Clear")
        air = doc.add("Construction", "Air", outside_layer="Clear", layer_2="Air13", layer_3="Clear")

        layers = get_construction_layers(mix)
        assert [layer.name for layer in layers] == ["Clear", "ArAir13", "Clear"]
        assert layers[1].is_gas
        assert calculate_u_value(argon) < calculate_u_value(mix) < calculate_u_value(air)

    def test_custom_gas_layer_uses_its_coefficients(self) -> None:
        doc = new_document(version=(24, 1, 0))
        _glazing(doc, "Clear")
        argon = get_gas_properties("Argon")
        doc.add(
            "WindowMaterial:Gas",
            "CustomAr",
            gas_type="Custom",
            thickness=0.012,
            conductivity_coefficient_a=argon.conductivity_a,
            conductivity_coefficient_b=argon.conductivity_b,
            conductivity_coefficient_c=argon.conductivity_c,
            viscosity_coefficient_a=argon.viscosity_a,
            viscosity_coefficient_b=argon.viscosity_b,
            viscosity_coefficient_c=argon.viscosity_c,
            specific_heat_coefficient_a=argon.specific_heat_a,
            specific_heat_coefficient_b=argon.specific_heat_b,
            specific_heat_coefficient_c=argon.specific_heat_c,
            molecular_weight=argon.molecular_weight,
            specific_heat_ratio=1.67,
        )
        c = doc.add("Construction", "C", outside_layer="Clear", layer_2="CustomAr", layer_3="Clear")
        assert get_construction_layers(c)[1].r_value == pytest.approx(gas_gap_resistance("Argon", 0.012))


class TestGasMixtureProperties:
    def test_pure_component_mixture_matches_the_gas(self) -> None:
        mix = GasMixture.from_fractions({"Argon": 1.0})
        argon = get_gas_properties("Argon")
        assert mix.conductivity(290.0) == pytest.approx(argon.conductivity(290.0))
        assert mix.viscosity(290.0) == pytest.approx(argon.viscosity(290.0))
        assert mix.specific_heat(290.0) == pytest.approx(argon.specific_heat(290.0))
        assert mix.molecular_weight == pytest.approx(argon.molecular_weight)

    def test_binary_mixture_lies_between_components(self) -> None:
        mix = GasMixture.from_fractions({"Argon": 0.9, "Air": 0.1})
        k_ar = get_gas_properties("Argon").conductivity(290.0)
        k_air = get_gas_properties("Air").conductivity(290.0)
        assert k_ar < mix.conductivity(290.0) < k_air
        assert mix.molecular_weight == pytest.approx(0.9 * 39.948 + 0.1 * 28.97)

    def test_fractions_are_not_required_to_sum_to_one(self) -> None:
        """EnergyPlus 24.1 runs a mixture of Argon 0.5 and Air 0.2 without a message; only a fraction above 1 stops it."""
        mix = GasMixture.from_fractions({"Argon": 0.5, "Air": 0.2})
        assert mix.molecular_weight == pytest.approx(0.5 * 39.948 + 0.2 * 28.97)

    def test_a_mixture_needs_a_positive_fraction(self) -> None:
        with pytest.raises(ValueError, match="positive"):
            GasMixture.from_fractions({"Argon": 0.0, "Air": 0.0})

    def test_gas_gap_resistance_accepts_properties_and_mixtures(self) -> None:
        argon = get_gas_properties("Argon")
        assert gas_gap_resistance(argon, 0.012) == pytest.approx(gas_gap_resistance("Argon", 0.012))
        mixed = gas_gap_resistance(GasMixture.from_fractions({"Argon": 0.9, "Air": 0.1}), 0.012)
        assert gas_gap_resistance("Air", 0.012) < mixed < gas_gap_resistance("Argon", 0.012)


class TestUnsupportedInputsAreLoud:
    def test_spectral_glazing_shgc_and_vt_are_none(self) -> None:
        """Spectral-data glazing has no normal-incidence values to combine; report unsupported, not 1.0."""
        doc = new_document(version=(24, 1, 0))
        doc.add(
            "MaterialProperty:GlazingSpectralData",
            "SpecData",
            extensions=[
                {"wavelength": 0.3, "transmittance": 0.0, "front_reflectance": 0.05, "back_reflectance": 0.05},
                {"wavelength": 2.5, "transmittance": 0.8, "front_reflectance": 0.07, "back_reflectance": 0.07},
            ],
        )
        doc.add(
            "WindowMaterial:Glazing",
            "Spec6",
            optical_data_type="Spectral",
            window_glass_spectral_data_set_name="SpecData",
            thickness=0.006,
            infrared_transmittance_at_normal_incidence=0,
            front_side_infrared_hemispherical_emissivity=0.84,
            back_side_infrared_hemispherical_emissivity=0.84,
            conductivity=0.9,
        )
        _glazing(doc, "Clear")
        doc.add("WindowMaterial:Gas", "Air13", gas_type="Air", thickness=0.0127)
        single = doc.add("Construction", "Spec", outside_layer="Spec6")
        double = doc.add("Construction", "SpecDbl", outside_layer="Spec6", layer_2="Air13", layer_3="Clear")

        for construction in (single, double):
            assert calculate_shgc(construction) is None
            assert calculate_visible_transmittance(construction) is None
            props = get_thermal_properties(construction)
            assert props.shgc is None
            assert props.visible_transmittance is None
            assert props.u_value > 0

    def test_cfactor_underground_wall_adds_the_soil_energyplus_adds(self) -> None:
        doc = new_document(version=(24, 1, 0))
        wall = doc.add("Construction:CfactorUndergroundWall", "CW", c_factor=0.5, height=2.0)
        r_no_films = 2.0 + 0.0607 + 0.3479 * 2.0
        assert calculate_r_value(wall, include_films=False) == pytest.approx(r_no_films)
        assert calculate_u_value(wall) == pytest.approx(1.0 / (r_no_films + FILM_RESISTANCE["interior"]))

    def test_ffactor_ground_floor_u_value_from_f_factor(self) -> None:
        doc = new_document(version=(24, 1, 0))
        floor = doc.add("Construction:FfactorGroundFloor", "FF", f_factor=0.8, area=100.0, perimeterexposed=40.0)
        r_no_films = 100.0 / (40.0 * 0.8) - 0.165
        assert calculate_r_value(floor, include_films=False) == pytest.approx(r_no_films)
        assert calculate_u_value(floor) == pytest.approx(1.0 / (r_no_films + FILM_RESISTANCE["interior_floor"]))

    def test_construction_type_without_layers_warns(self) -> None:
        doc = new_document(version=(24, 1, 0))
        boundary = doc.add("Construction:AirBoundary", "AB")
        with pytest.warns(UserWarning, match=r"Construction:AirBoundary.*not computed"):
            assert calculate_u_value(boundary) == 0.0

    def test_roof_vegetation_soil_layer_is_counted(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add(
            "Material:RoofVegetation",
            "Soil",
            roughness="Rough",
            thickness=0.3,
            conductivity_of_dry_soil=0.35,
            density_of_dry_soil=1100,
            specific_heat_of_dry_soil=1200,
        )
        doc.add("Material", "Ins", roughness="Rough", thickness=0.1, conductivity=0.04, density=30, specific_heat=1000)
        roof = doc.add("Construction", "GreenRoof", outside_layer="Soil", layer_2="Ins")
        assert calculate_r_value(roof, include_films=False) == pytest.approx(0.3 / 0.35 + 2.5)

    @pytest.mark.parametrize(
        ("components", "match"),
        [((), "at least one component"), ((("ARGON", 1.1), ("AIR", -0.1)), "must not be negative")],
    )
    def test_gas_mixture_rejects_empty_or_negative_components(
        self, components: tuple[tuple[str, float], ...], match: str
    ) -> None:
        with pytest.raises(ValueError, match=match):
            GasMixture(tuple((get_gas_properties(gas), fraction) for gas, fraction in components))

    def test_gas_gap_resistance_rejects_non_positive_gas_properties(self) -> None:
        """A custom gas whose polynomials go negative at the gap temperature is an error, not a number."""
        no_conductivity = dataclasses.replace(get_gas_properties("AIR"), conductivity_a=-1.0, conductivity_b=0.0)
        with pytest.raises(ValueError, match="Gas properties must be positive"):
            gas_gap_resistance(no_conductivity, 0.012)

    @pytest.mark.parametrize(
        ("obj_type", "fields"),
        [
            ("Construction:CfactorUndergroundWall", {"c_factor": 0.0, "height": 2.0}),
            ("Construction:CfactorUndergroundWall", {"c_factor": 0.5}),
            ("Construction:FfactorGroundFloor", {"f_factor": 0.8, "area": 0.0, "perimeterexposed": 40.0}),
            ("Construction:FfactorGroundFloor", {"f_factor": 0.8, "area": 100.0, "perimeterexposed": -1.0}),
        ],
    )
    def test_rated_construction_without_a_usable_rating_raises(self, obj_type: str, fields: dict[str, float]) -> None:
        """A C- or F-factor construction missing its rating inputs has no R-value; it must not read as 0."""
        construction = new_document(version=(24, 1, 0)).add(obj_type, "Rated", **fields, validate=False)
        with pytest.raises(ValueError, match="needs a positive"):
            calculate_r_value(construction)


# Reference values from EnergyPlus 24.1.0 runs; see tests/fixtures/thermal/README.md
_EPLUS = Path(__file__).parent / "fixtures" / "thermal"


def _eplus_rows(name: str) -> list[dict[str, str]]:
    with (_EPLUS / name).open(newline="") as f:
        return list(csv.DictReader(f))


def _eplus_constructions() -> IDFDocument:
    return load_idf(_EPLUS / "constructions.idf")


_OPAQUE = _eplus_rows("envelope_summary_opaque.csv")
_RATED = [row for row in _OPAQUE if row["construction"].startswith(("C_", "F_"))]
# The film resistance EnergyPlus adds, per tilt and boundary, from a 0.01 m²·K/W no-mass layer
_EPLUS_FILMS = {
    (row["tilt"], row["boundary"]): 1 / float(row["u_with_film"]) - 0.01
    for row in _OPAQUE
    if row["construction"] == "O_THIN"
}


class TestMatchesEnergyPlus:
    """idfkit.thermal against the values EnergyPlus 24.1.0 reports in its Envelope Summary."""

    @pytest.mark.parametrize("row", _RATED, ids=[row["construction"] for row in _RATED])
    def test_rated_construction_u_factor(self, row: dict[str, str]) -> None:
        """C-factor walls (soil included, by height) and F-factor floors, with and without the interior film."""
        doc = _eplus_constructions()
        kind = (
            "Construction:CfactorUndergroundWall"
            if row["construction"].startswith("C_")
            else "Construction:FfactorGroundFloor"
        )
        construction = doc[kind][row["construction"]]
        u_no_film = 1 / calculate_r_value(construction, include_films=False)
        # EnergyPlus prints 3 decimals; its interior wall film is 0.1197, idfkit's 0.120
        assert u_no_film == pytest.approx(float(row["u_no_film"]), abs=6e-4)
        assert calculate_u_value(construction) == pytest.approx(float(row["u_with_film"]), rel=1e-3, abs=6e-4)

    def test_ffactor_floor_energyplus_rejects_raises(self) -> None:
        """EnergyPlus stops on an F-factor floor whose effective R leaves no room for its films and slab."""
        assert "has calculated R value <= 0.0" in (_EPLUS / "ffactor_nonpositive_r.err").read_text()
        doc = new_document(version=(24, 1, 0))
        floor = doc.add(
            "Construction:FfactorGroundFloor", "F_20_A10_P40", f_factor=2.0, area=10.0, perimeterexposed=40.0
        )
        with pytest.raises(ValueError, match="F_20_A10_P40"):
            calculate_r_value(floor)

    def test_film_resistances(self) -> None:
        """FILM_RESISTANCE matches the films EnergyPlus adds for a wall, a roof and a floor."""
        assert FILM_RESISTANCE["interior"] == pytest.approx(_EPLUS_FILMS["90.00", "Ground"], abs=1e-3)
        assert FILM_RESISTANCE["interior_floor"] == pytest.approx(_EPLUS_FILMS["180.00", "Ground"], abs=1e-3)
        exterior = _EPLUS_FILMS["90.00", "Outdoors"] - _EPLUS_FILMS["90.00", "Ground"]
        assert FILM_RESISTANCE["exterior"] == pytest.approx(exterior, abs=1e-3)
        assert FILM_RESISTANCE["interior_ceiling"] == pytest.approx(
            _EPLUS_FILMS["0.00", "Outdoors"] - exterior, abs=1e-3
        )

    @pytest.mark.parametrize("name", ["O_MASS", "O_NOMASS", "O_AIRGAP", "O_THIN"])
    def test_layered_wall_u_factor(self, name: str) -> None:
        """The vertical-wall films idfkit adds to every opaque construction are EnergyPlus's wall films."""
        row = next(
            r for r in _OPAQUE if r["construction"] == name and r["tilt"] == "90.00" and r["boundary"] == "Outdoors"
        )
        construction = _eplus_constructions()["Construction"][name]
        assert calculate_u_value(construction) == pytest.approx(float(row["u_with_film"]), rel=3e-3)
        assert 1 / calculate_r_value(construction, include_films=False) == pytest.approx(
            float(row["u_no_film"]), rel=1e-3
        )

    @pytest.mark.parametrize(
        "row", _eplus_rows("envelope_summary_fenestration.csv"), ids=lambda row: row["construction"]
    )
    def test_glazing_against_energyplus(self, row: dict[str, str]) -> None:
        """The simplified glazing model's documented accuracy against EnergyPlus's glass U-factor, SHGC and VT."""
        construction = _eplus_constructions()["Construction"][row["construction"]]
        props = get_thermal_properties(construction)
        assert props.u_value == pytest.approx(float(row["glass_u"]), rel=0.13)
        if props.shgc is not None:  # None for the spectral-data pane
            assert props.shgc == pytest.approx(float(row["glass_shgc"]), abs=0.1)
            assert props.visible_transmittance == pytest.approx(float(row["glass_vt"]), rel=0.02)

    def test_gas_mixture_fractions_are_used_as_given(self) -> None:
        """EnergyPlus does not normalise mixture fractions, whatever they sum to; neither does idfkit."""
        rows = {
            (r["argon_fraction"], r["air_fraction"]): float(r["glass_u"])
            for r in _eplus_rows("gas_mixture_fractions.csv")
        }

        def u(argon: float, air: float) -> float:
            mix = GasMixture.from_fractions({"Argon": argon, "Air": air})
            return 1 / (_nfrc_films() + 2 * 0.006 / 0.9 + gas_gap_resistance(mix, 0.013))

        # The simplified gap model follows EnergyPlus's shift from the 0.9/0.1 mixture to within 0.005
        # W/m2K for every measured mixture (0.0047 at Argon 0.5 + Air 0.4), sums of 0.9 and 1.05 included.
        for argon, air in rows:
            eplus_shift = rows[argon, air] - rows["0.9", "0.1"]
            assert u(float(argon), float(air)) - u(0.9, 0.1) == pytest.approx(eplus_shift, abs=5e-3), (argon, air)
        assert GasMixture.from_fractions({"Argon": 0.909, "Air": 0.1}).molecular_weight == pytest.approx(
            0.909 * 39.948 + 0.1 * 28.97
        )


def _nfrc_films() -> float:
    return 1 / NFRC_FILM_COEFFICIENTS["exterior"] + 1 / NFRC_FILM_COEFFICIENTS["interior"]


class TestReviewFindings:
    def test_typical_gap_r_value_is_continuous_at_the_table_edges(self) -> None:
        for gas in ("Air", "Argon", "Krypton", "Xenon"):
            assert typical_gap_r_value(gas, 5.999) == pytest.approx(typical_gap_r_value(gas, 6.0), abs=1e-3)
            assert typical_gap_r_value(gas, 15.001) == pytest.approx(typical_gap_r_value(gas, 15.0), abs=1e-3)

    def test_typical_gap_table_is_gas_gap_resistance_for_clear_glass(self) -> None:
        for gas, table in TYPICAL_GAP_R_VALUES.items():
            for thickness_mm, r_value in table.items():
                assert r_value == pytest.approx(gas_gap_resistance(gas, thickness_mm / 1000))

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("conductivity_coefficient_a", None),
            ("viscosity_coefficient_a", None),
            ("specific_heat_coefficient_a", None),
            ("molecular_weight", None),
            ("conductivity_coefficient_a", -1.0),
        ],
    )
    def test_custom_gas_without_usable_coefficients_raises(self, field: str, value: float | None) -> None:
        doc = new_document(version=(24, 1, 0))
        _glazing(doc, "Clear")
        argon = get_gas_properties("Argon")
        fields: dict[str, object] = {
            "gas_type": "Custom",
            "thickness": 0.012,
            "conductivity_coefficient_a": argon.conductivity_a,
            "conductivity_coefficient_b": argon.conductivity_b,
            "viscosity_coefficient_a": argon.viscosity_a,
            "viscosity_coefficient_b": argon.viscosity_b,
            "specific_heat_coefficient_a": argon.specific_heat_a,
            "molecular_weight": argon.molecular_weight,
        }
        if value is None:
            fields.pop(field)
            if field == "conductivity_coefficient_a":
                fields.pop("conductivity_coefficient_b")
            if field == "viscosity_coefficient_a":
                fields.pop("viscosity_coefficient_b")
        else:
            fields.update({field: value, "conductivity_coefficient_b": 0.0})
        doc.add("WindowMaterial:Gas", "BadGas", fields)
        c = doc.add("Construction", "C", outside_layer="Clear", layer_2="BadGas", layer_3="Clear")
        with pytest.raises(ValueError, match="BadGas"):
            calculate_u_value(c)

    def test_gas_mixture_rejects_non_finite_fractions(self) -> None:
        with pytest.raises(ValueError, match="finite"):
            GasMixture.from_fractions({"Argon": math.nan, "Air": 1.0})
        with pytest.raises(ValueError, match="finite"):
            GasMixture.from_fractions({"Argon": math.inf, "Air": 0.1})

    def test_zero_emissivity_is_not_replaced_by_clear_glass(self) -> None:
        doc = new_document(version=(24, 1, 0))
        _glazing(doc, "Clear")
        doc.add(
            "WindowMaterial:Glazing",
            "Zero",
            optical_data_type="SpectralAverage",
            thickness=0.006,
            back_side_infrared_hemispherical_emissivity=0.0,
            validate=False,
        )
        doc.add("WindowMaterial:Gas", "Air13", gas_type="Air", thickness=0.013)
        c = doc.add("Construction", "C", outside_layer="Zero", layer_2="Air13", layer_3="Clear")
        with pytest.raises(ValueError, match="Emissivities"):
            calculate_u_value(c)
