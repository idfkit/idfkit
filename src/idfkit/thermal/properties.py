"""
Thermal property calculations for EnergyPlus constructions.

Provides R-value, U-value, and SHGC calculations for opaque and glazing
constructions based on material layer properties.
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ..exceptions import DanglingReferenceError, closest_name
from .gas import GasMixture, GasProperties, gas_gap_resistance, get_gas_properties

if TYPE_CHECKING:
    from ..document import IDFDocument
    from ..objects import IDFObject

__all__ = [
    "FILM_RESISTANCE",
    "GLASS_CONDUCTIVITY",
    "NFRC_FILM_COEFFICIENTS",
    "ConstructionThermalProperties",
    "LayerThermalProperties",
    "calculate_r_value",
    "calculate_shgc",
    "calculate_u_value",
    "calculate_visible_transmittance",
    "get_construction_layers",
    "get_thermal_properties",
]

# Construction layer field names in order (outside to inside)
_LAYER_FIELDS = (
    "outside_layer",
    "layer_2",
    "layer_3",
    "layer_4",
    "layer_5",
    "layer_6",
    "layer_7",
    "layer_8",
    "layer_9",
    "layer_10",
)

# Material types to search when resolving layer references
_MATERIAL_TYPES = (
    "Material",
    "Material:NoMass",
    "Material:AirGap",
    "Material:RoofVegetation",
    "WindowMaterial:Glazing",
    "WindowMaterial:Gas",
    "WindowMaterial:GasMixture",
    "WindowMaterial:SimpleGlazingSystem",
)

_GAS_TYPES = ("WindowMaterial:Gas", "WindowMaterial:GasMixture")

# Construction types whose layers this module sums
_LAYERED_CONSTRUCTION_TYPES = (
    "Construction",
    "Construction:InternalSource",
    "Construction:WindowEquivalentLayer",
)

# Rated constructions whose R-value comes from a C-factor or F-factor field
_RATED_CONSTRUCTION_TYPES = ("Construction:CfactorUndergroundWall", "Construction:FfactorGroundFloor")

# The mean gap temperature gas_gap_resistance assumes by default (K)
_GAP_TEMPERATURE_K = 293.15

# Infrared emissivity of uncoated glass, for a gap face with no glazing layer
_CLEAR_GLASS_EMISSIVITY = 0.84

# Standard surface film resistances (m²·K/W), the ASHRAE values that EnergyPlus 24.1 adds in its
# Envelope Summary "U-Factor with Film" (0.0299, 0.1197, 0.1074 and 0.1620 there)
FILM_RESISTANCE = {
    # Exterior surface (15 mph wind); EnergyPlus adds none to a ground-contact surface
    "exterior": 0.030,
    # Interior surface (still air), vertical wall
    "interior": 0.120,
    # Interior surface - horizontal, heat flow up (ceiling)
    "interior_ceiling": 0.107,
    # Interior surface - horizontal, heat flow down (floor)
    "interior_floor": 0.162,
}

# What EnergyPlus 24.1 does with a rated ground construction, measured from its .eio and Envelope
# Summary (tests/fixtures/thermal): an F-factor floor's construction (no films) is its effective
# R = area / (perimeter * F) less this allowance for the films, and must keep more than the 0.15 m
# concrete layer EnergyPlus puts in it, or EnergyPlus stops with a severe error...
_FFACTOR_FILM_ALLOWANCE = 0.165
_FFACTOR_CONCRETE_R = 0.15 / 1.95
# ...and with no exposed perimeter it is this R (U-factor 0.00565 W/m²·K) whatever the area and F.
_FFACTOR_NO_PERIMETER_R = 177.0
# A C-factor wall's construction is 1 / C plus a soil resistance: 0.12 up to 0.25 m of wall height,
# linear in the height below 2.5 m, and 0.92 from 2.5 m.
_CFACTOR_SOIL_R_SHALLOW = 0.12
_CFACTOR_SOIL_R_DEEP = 0.92
_CFACTOR_SOIL_R_INTERCEPT = 0.0607
_CFACTOR_SOIL_R_PER_M = 0.3479

# NFRC standard film coefficients for windows (W/m²·K)
NFRC_FILM_COEFFICIENTS = {
    "exterior": 26.0,  # Winter conditions
    "interior": 7.7,  # Still air
}

# Standard glass conductivity (W/m·K)
GLASS_CONDUCTIVITY = 1.0


@dataclass
class LayerThermalProperties:
    """Thermal properties of a single layer.

    Attributes:
        name: Material name
        obj_type: EnergyPlus object type
        thickness: Layer thickness in meters (None for no-mass layers)
        conductivity: Thermal conductivity in W/m·K (None for no-mass layers)
        r_value: Thermal resistance in m²·K/W
        is_glazing: True if this is a glazing layer
        is_gas: True if this is a gas gap
        gas_type: Gas type if is_gas (Air, Argon, Krypton, Xenon, Custom), or
            ``"Mixture"`` for a ``WindowMaterial:GasMixture``
        solar_transmittance: Solar transmittance at normal incidence (glazing only; ``None``
            for spectral-data glazing, which has no normal-incidence value)
        solar_reflectance_front: Front-side solar reflectance (glazing only)
        visible_transmittance: Visible transmittance at normal incidence (glazing only)
        emissivity_front: Front-side infrared emissivity (glazing only)
        emissivity_back: Back-side infrared emissivity (glazing only)
        shgc: Solar heat gain coefficient (SimpleGlazingSystem only)
    """

    name: str
    obj_type: str
    thickness: float | None = None
    conductivity: float | None = None
    r_value: float = 0.0
    is_glazing: bool = False
    is_gas: bool = False
    gas_type: str | None = None
    solar_transmittance: float | None = None
    solar_reflectance_front: float | None = None
    visible_transmittance: float | None = None
    emissivity_front: float | None = None
    emissivity_back: float | None = None
    shgc: float | None = None


@dataclass
class ConstructionThermalProperties:
    """Thermal properties of a complete construction assembly.

    Attributes:
        name: Construction name
        layers: List of layer thermal properties (outside to inside)
        r_value: Total thermal resistance in m²·K/W (excluding films)
        r_value_with_films: Total R-value including surface films
        u_value: Overall heat transfer coefficient in W/m²·K (with films)
        is_glazing: True if this is a glazing construction
        shgc: Solar heat gain coefficient (glazing only)
        visible_transmittance: Visible transmittance (glazing only)
    """

    name: str
    layers: list[LayerThermalProperties] = field(default_factory=lambda: [])
    r_value: float = 0.0
    r_value_with_films: float = 0.0
    u_value: float = 0.0
    is_glazing: bool = False
    shgc: float | None = None
    visible_transmittance: float | None = None


def _get_material_by_name(document: IDFDocument, material_name: str) -> IDFObject | None:
    """The material named *material_name* among the types this module computes, or ``None``."""
    for mat_type in _MATERIAL_TYPES:
        if mat_type in document.collections:
            mat = document.collections[mat_type].get(material_name)
            if mat is not None:
                return mat

    return None


def _layer_types(document: IDFDocument, construction: IDFObject, field_name: str) -> list[str]:
    """Every object type the schema lets *field_name* of *construction* name (shades, blinds, ...)."""
    schema = document.schema
    if schema is None:
        return list(_MATERIAL_TYPES)
    types: list[str] = []
    for ref_list in schema.get_field_object_list(construction.obj_type, field_name) or ():
        types.extend(t for t in schema.get_types_providing_reference(ref_list) if t not in types)
    return types or list(_MATERIAL_TYPES)


def _dangling_layer(
    document: IDFDocument, construction: IDFObject, field_name: str, material_name: str
) -> DanglingReferenceError | None:
    """The error for a layer naming no object at all, or ``None`` if it names one of a type not computed here."""
    types = [t for t in _layer_types(document, construction, field_name) if t in document.collections]
    if any(document.collections[t].get(material_name) is not None for t in types):
        return None
    names = [obj.name for t in types for obj in document.collections[t] if obj.name]
    return DanglingReferenceError(
        construction, field_name, material_name, suggestion=closest_name(material_name, names)
    )


def _extract_layer_properties(material: IDFObject) -> LayerThermalProperties:
    """Extract thermal properties from a material object.

    Args:
        material: Material IDFObject

    Returns:
        LayerThermalProperties with relevant thermal data
    """
    mat_type = material.obj_type

    if mat_type == "Material":
        thickness = material.get("thickness", 0.0)
        conductivity = material.get("conductivity", 1.0)
        r_value = thickness / conductivity if conductivity > 0 else 0.0
        return LayerThermalProperties(
            name=material.name,
            obj_type=mat_type,
            thickness=thickness,
            conductivity=conductivity,
            r_value=r_value,
        )

    if mat_type == "Material:RoofVegetation":
        # The soil layer, at its dry conductivity; the plant canopy adds no conduction resistance
        thickness = material.get("thickness", 0.1)
        conductivity = material.get("conductivity_of_dry_soil", 0.35)
        return LayerThermalProperties(
            name=material.name,
            obj_type=mat_type,
            thickness=thickness,
            conductivity=conductivity,
            r_value=thickness / conductivity if conductivity > 0 else 0.0,
        )

    if mat_type == "Material:NoMass":
        r_value = material.get("thermal_resistance", 0.0)
        return LayerThermalProperties(
            name=material.name,
            obj_type=mat_type,
            r_value=r_value,
        )

    if mat_type == "Material:AirGap":
        r_value = material.get("thermal_resistance", 0.0)
        return LayerThermalProperties(
            name=material.name,
            obj_type=mat_type,
            r_value=r_value,
            is_gas=True,
            gas_type="Air",
        )

    if mat_type == "WindowMaterial:Glazing":
        thickness = material.get("thickness", 0.006)  # Default 6mm
        conductivity = material.get("conductivity", GLASS_CONDUCTIVITY)
        r_value = thickness / conductivity if conductivity > 0 else 0.0

        # Get optical properties
        solar_trans = material.solar_transmittance_at_normal_incidence
        solar_refl_front = material.front_side_solar_reflectance_at_normal_incidence
        vis_trans = material.visible_transmittance_at_normal_incidence
        emiss_front = material.get("front_side_infrared_hemispherical_emissivity", 0.84)
        emiss_back = material.get("back_side_infrared_hemispherical_emissivity", 0.84)

        return LayerThermalProperties(
            name=material.name,
            obj_type=mat_type,
            thickness=thickness,
            conductivity=conductivity,
            r_value=r_value,
            is_glazing=True,
            solar_transmittance=solar_trans,
            solar_reflectance_front=solar_refl_front,
            visible_transmittance=vis_trans,
            emissivity_front=emiss_front,
            emissivity_back=emiss_back,
        )

    if mat_type in _GAS_TYPES:
        thickness = material.get("thickness", 0.012)  # Default 12mm
        gas_type = "Mixture" if mat_type == "WindowMaterial:GasMixture" else material.get("gas_type", "Air")
        # Between clear glass; get_construction_layers redoes it with the facing panes' emissivities
        return LayerThermalProperties(
            name=material.name,
            obj_type=mat_type,
            thickness=thickness,
            r_value=gas_gap_resistance(_gas_of(material), thickness),
            is_gas=True,
            gas_type=gas_type,
        )

    if mat_type == "WindowMaterial:SimpleGlazingSystem":
        # SimpleGlazingSystem provides U-factor directly (includes films)
        u_factor = material.get("u_factor", 2.0)
        r_value = 1.0 / u_factor if u_factor > 0 else 0.0
        return LayerThermalProperties(
            name=material.name,
            obj_type=mat_type,
            r_value=r_value,
            is_glazing=True,
            shgc=material.get("solar_heat_gain_coefficient"),
            visible_transmittance=material.visible_transmittance,
        )

    # Unknown material type
    return LayerThermalProperties(
        name=material.name,
        obj_type=mat_type,
        r_value=0.0,
    )


def _gas_of(material: IDFObject) -> GasProperties | GasMixture:
    """The fill gas of a ``WindowMaterial:Gas`` or ``WindowMaterial:GasMixture``."""
    if material.obj_type == "WindowMaterial:GasMixture":
        count = int(material.get("number_of_gases_in_mixture", 4) or 4)
        fractions: dict[GasProperties, float] = {}
        for i in range(1, count + 1):
            gas_type = material.get(f"gas_{i}_type")
            fraction = material.get(f"gas_{i}_fraction")
            if gas_type and fraction:
                props = get_gas_properties(gas_type)
                fractions[props] = fractions.get(props, 0.0) + float(fraction)
        return GasMixture.from_fractions(fractions)
    gas_type = material.get("gas_type", "Air")
    if str(gas_type).upper() != "CUSTOM":
        return get_gas_properties(gas_type)
    gas = GasProperties(
        conductivity_a=material.get("conductivity_coefficient_a") or 0.0,
        conductivity_b=material.get("conductivity_coefficient_b") or 0.0,
        conductivity_c=material.get("conductivity_coefficient_c") or 0.0,
        viscosity_a=material.get("viscosity_coefficient_a") or 0.0,
        viscosity_b=material.get("viscosity_coefficient_b") or 0.0,
        viscosity_c=material.get("viscosity_coefficient_c") or 0.0,
        specific_heat_a=material.get("specific_heat_coefficient_a") or 0.0,
        specific_heat_b=material.get("specific_heat_coefficient_b") or 0.0,
        specific_heat_c=material.get("specific_heat_coefficient_c") or 0.0,
        molecular_weight=material.get("molecular_weight") or 0.0,
    )
    t = _GAP_TEMPERATURE_K
    values = {
        "molecular weight": gas.molecular_weight,
        "conductivity": gas.conductivity(t),
        "viscosity": gas.viscosity(t),
        "specific heat": gas.specific_heat(t),
    }
    bad = [f"{name} {value:g}" for name, value in values.items() if not value > 0]
    if bad:
        msg = (
            f"{material.obj_type} '{material.name}' is a Custom gas whose coefficients give a non-positive "
            f"{', '.join(bad)} at {t} K; give its conductivity, viscosity and specific heat coefficients "
            "and its molecular weight"
        )
        raise ValueError(msg)
    return gas


def _apply_facing_emissivities(layers: list[LayerThermalProperties], materials: list[IDFObject]) -> None:
    """Recompute each gas gap's R-value with the emissivities of the glazing faces it sits between."""
    for i, (layer, material) in enumerate(zip(layers, materials, strict=True)):
        if layer.obj_type not in _GAS_TYPES or not layer.thickness:
            continue
        before = layers[i - 1] if i > 0 else None
        after = layers[i + 1] if i + 1 < len(layers) else None
        emissivity_1 = before.emissivity_back if before is not None else None
        emissivity_2 = after.emissivity_front if after is not None else None
        layer.r_value = gas_gap_resistance(
            _gas_of(material),
            layer.thickness,
            emissivity_1=_CLEAR_GLASS_EMISSIVITY if emissivity_1 is None else emissivity_1,
            emissivity_2=_CLEAR_GLASS_EMISSIVITY if emissivity_2 is None else emissivity_2,
        )


def get_construction_layers(construction: IDFObject) -> list[LayerThermalProperties]:
    """Get thermal properties for all layers in a construction.

    A layer whose material is of a type this module does not compute (a shade, blind, screen or
    equivalent-layer material, say) is left out with a ``UserWarning``, as is every layer of a
    construction type that has none this module reads (``Construction:AirBoundary``, say). A layer
    naming no object at all raises, so a misspelt material never yields a silently low R-value.

    A gas gap's ``r_value`` uses the infrared emissivities of the glazing faces on either side of
    it, so a low-e coating facing the gap raises its resistance; a face that is not a
    ``WindowMaterial:Glazing`` counts as clear glass (0.84).

    Args:
        construction: Construction IDFObject

    Returns:
        List of LayerThermalProperties from outside to inside

    Raises:
        DanglingReferenceError: If a layer names a material the document does not have.
        ValueError: If *construction* has layers but is not in a document, so they cannot be resolved.
    """
    return _construction_layers(construction)


def _construction_layers(construction: IDFObject) -> list[LayerThermalProperties]:
    """[get_construction_layers][idfkit.thermal.properties.get_construction_layers], warning at the public caller's caller."""
    layers: list[LayerThermalProperties] = []
    materials: list[IDFObject] = []
    document = construction.theidf

    obj_type = construction.obj_type
    if obj_type not in _LAYERED_CONSTRUCTION_TYPES and obj_type not in _RATED_CONSTRUCTION_TYPES:
        warnings.warn(
            f"{obj_type} '{construction.name}' is not computed by idfkit.thermal: it has no layers "
            "or rating this module reads, so its R-value and U-value are reported as 0.0.",
            UserWarning,
            stacklevel=3,
        )
        return layers

    for field_name in _LAYER_FIELDS:
        material_name = getattr(construction, field_name, None)
        if not material_name:
            continue
        if document is None:
            msg = (
                f"{construction.obj_type} '{construction.name}' is not in a document, so its layer "
                f"'{material_name}' cannot be resolved; add it to the document that holds its materials."
            )
            raise ValueError(msg)
        material = _get_material_by_name(document, material_name)
        if material is not None:
            layers.append(_extract_layer_properties(material))
            materials.append(material)
            continue
        error = _dangling_layer(document, construction, field_name, material_name)
        if error is not None:
            raise error
        skipped_type = next(
            (
                t
                for t in _layer_types(document, construction, field_name)
                if t in document.collections and document.collections[t].get(material_name) is not None
            ),
            "an unsupported type",
        )
        warnings.warn(
            f"{construction.obj_type} '{construction.name}': layer '{material_name}' ({skipped_type}) "
            "is not modelled by idfkit.thermal and was left out of its R-value, U-value, SHGC and "
            "visible transmittance.",
            UserWarning,
            stacklevel=3,
        )

    _apply_facing_emissivities(layers, materials)
    return layers


def _nfrc_film_resistance() -> float:
    """Total NFRC film resistance (exterior + interior) in m²·K/W."""
    return 1.0 / NFRC_FILM_COEFFICIENTS["exterior"] + 1.0 / NFRC_FILM_COEFFICIENTS["interior"]


def _cfactor_soil_r(height: float) -> float:
    """The soil resistance EnergyPlus adds to a C-factor wall of *height* metres."""
    if height <= 0.25:
        return _CFACTOR_SOIL_R_SHALLOW
    if height >= 2.5:
        return _CFACTOR_SOIL_R_DEEP
    return _CFACTOR_SOIL_R_INTERCEPT + _CFACTOR_SOIL_R_PER_M * height


def _rated_r_value(construction: IDFObject, include_films: bool) -> float:
    """R-value of a C-factor wall or F-factor floor, as EnergyPlus builds it from the rating."""
    if construction.obj_type == "Construction:CfactorUndergroundWall":
        c_factor = construction.get("c_factor")
        height = construction.get("height")
        if not c_factor or c_factor <= 0 or not height or height <= 0:
            msg = (
                f"{construction.obj_type} '{construction.name}' needs a positive c_factor and height, "
                f"got {c_factor!r}, {height!r}"
            )
            raise ValueError(msg)
        r_value = 1.0 / c_factor + _cfactor_soil_r(height)
        return r_value + FILM_RESISTANCE["interior"] if include_films else r_value

    f_factor = construction.get("f_factor")
    area = construction.get("area")
    perimeter = construction.get("perimeterexposed")
    if not f_factor or f_factor <= 0 or not area or area <= 0 or perimeter is None or perimeter < 0:
        msg = (
            f"{construction.obj_type} '{construction.name}' needs a positive f_factor and area and a "
            f"non-negative perimeterexposed, got {f_factor!r}, {area!r}, {perimeter!r}"
        )
        raise ValueError(msg)
    if perimeter == 0:
        r_value = _FFACTOR_NO_PERIMETER_R
    else:
        r_effective = area / (perimeter * f_factor)
        r_value = r_effective - _FFACTOR_FILM_ALLOWANCE
        if r_value <= _FFACTOR_CONCRETE_R:
            msg = (
                f"{construction.obj_type} '{construction.name}': its effective R-value "
                f"area / (perimeterexposed * f_factor) = {r_effective:.3f} m²·K/W is too low; EnergyPlus "
                f"rejects an F-factor floor below {_FFACTOR_FILM_ALLOWANCE + _FFACTOR_CONCRETE_R:.3f}"
            )
            raise ValueError(msg)
    return r_value + FILM_RESISTANCE["interior_floor"] if include_films else r_value


def _r_value(construction: IDFObject, layers: list[LayerThermalProperties], include_films: bool) -> float:
    if construction.obj_type in _RATED_CONSTRUCTION_TYPES:
        return _rated_r_value(construction, include_films)

    if not layers:
        return 0.0

    # Check for SimpleGlazingSystem
    if len(layers) == 1 and layers[0].obj_type == "WindowMaterial:SimpleGlazingSystem":
        # r_value already includes films (1 / U-factor)
        if include_films:
            return layers[0].r_value
        return max(0.0, layers[0].r_value - _nfrc_film_resistance())

    # Sum layer resistances
    r_total = sum(layer.r_value for layer in layers)

    # Add film resistances
    if include_films:
        if any(layer.is_glazing for layer in layers):
            # NFRC film coefficients for windows
            r_total += 1.0 / NFRC_FILM_COEFFICIENTS["exterior"] + 1.0 / NFRC_FILM_COEFFICIENTS["interior"]
        else:
            # ASHRAE vertical-wall film resistances for opaque constructions
            r_total += FILM_RESISTANCE["exterior"] + FILM_RESISTANCE["interior"]

    return r_total


def calculate_r_value(construction: IDFObject, include_films: bool = True) -> float:
    """Calculate R-value for a construction assembly.

    For opaque constructions, sums the thermal resistance of all layers; the films are the
    ASHRAE values for a vertical wall (``FILM_RESISTANCE["exterior"]`` and ``["interior"]``)
    whatever the surface's orientation, which is what EnergyPlus's Envelope Summary adds for an
    outdoor wall. For a roof it adds ``["interior_ceiling"]`` instead of ``["interior"]``, for a
    floor ``["interior_floor"]``, and for a ground-contact surface no exterior film. Glazing
    assemblies use the NFRC film coefficients (``NFRC_FILM_COEFFICIENTS``). For glazing
    constructions with SimpleGlazingSystem, the stored R-value includes films; when
    ``include_films=False`` the NFRC film resistances are subtracted.

    ``Construction:CfactorUndergroundWall`` and ``Construction:FfactorGroundFloor`` give the R-value
    of the construction EnergyPlus 24.1 builds from the rating, which its Envelope Summary reports:
    for a C-factor wall, ``1 / c_factor`` plus a soil resistance that grows with ``height`` (0.12
    up to 0.25 m, ``0.0607 + 0.3479 * height`` below 2.5 m and 0.92 from there); for an F-factor
    floor, the effective ``area / (perimeterexposed * f_factor)`` less 0.165 for the films, or
    177.0 with no exposed perimeter. With films, each adds its interior film (wall or floor).

    Args:
        construction: Construction IDFObject
        include_films: Whether to include surface film resistances (default True)

    Returns:
        Thermal resistance in m²·K/W, or 0.0 for a construction with no layers (warning for a
        construction type this module does not compute)

    Raises:
        DanglingReferenceError: If a layer names a material the document does not have.
        ValueError: If *construction* has layers but is not in a document, so they cannot be
            resolved, a C-/F-factor construction lacks its rating, or an F-factor floor's
            effective R-value is too low for EnergyPlus to build it, or a ``Custom`` gas gap lacks
            usable coefficients.
    """
    return _r_value(construction, _construction_layers(construction), include_films)


def _u_from_r(r_value: float) -> float:
    return 1.0 / r_value if r_value > 0 else 0.0


def calculate_u_value(construction: IDFObject) -> float:
    """Calculate U-value for a construction assembly.

    ``1 / calculate_r_value(construction)``, films included; see
    [calculate_r_value][idfkit.thermal.properties.calculate_r_value] for the films and the
    C-/F-factor constructions.

    Args:
        construction: Construction IDFObject

    Returns:
        Overall heat transfer coefficient in W/m²·K, or 0.0 when the R-value is 0

    Raises:
        DanglingReferenceError: If a layer names a material the document does not have.
        ValueError: If *construction* has layers but is not in a document, so they cannot be
            resolved, or a C-/F-factor construction lacks its rating.
    """
    return _u_from_r(_r_value(construction, _construction_layers(construction), include_films=True))


def _detailed_glazing(layers: list[LayerThermalProperties]) -> list[LayerThermalProperties]:
    return [layer for layer in layers if layer.obj_type == "WindowMaterial:Glazing"]


def _shgc(layers: list[LayerThermalProperties]) -> float | None:
    if not layers:
        return None

    # Check for SimpleGlazingSystem - SHGC is provided directly
    if len(layers) == 1 and layers[0].obj_type == "WindowMaterial:SimpleGlazingSystem":
        return layers[0].shgc

    glazing_layers = _detailed_glazing(layers)
    # Spectral-data glazing has no normal-incidence transmittance to combine
    if not glazing_layers or any(layer.solar_transmittance is None for layer in glazing_layers):
        return None

    # Simplified SHGC calculation for multi-pane systems
    # Product of individual transmittances for direct component
    tau_direct = 1.0
    for layer in glazing_layers:
        tau_direct *= layer.solar_transmittance or 0.0

    # Absorbed component contribution (simplified)
    # For the outermost glazing layer, some absorbed radiation flows inward
    first_glazing = glazing_layers[0]
    if first_glazing.solar_transmittance is not None and first_glazing.solar_reflectance_front is not None:
        tau = first_glazing.solar_transmittance
        rho = first_glazing.solar_reflectance_front
        alpha = 1.0 - tau - rho

        # Inward-flowing fraction (simplified)
        # Uses NFRC film coefficients
        h_out = NFRC_FILM_COEFFICIENTS["exterior"]
        h_in = NFRC_FILM_COEFFICIENTS["interior"]
        n_i = alpha * (h_in / (h_out + h_in))

        shgc = tau_direct + n_i
        return min(shgc, 1.0)

    return tau_direct


def calculate_shgc(construction: IDFObject) -> float | None:
    """Calculate Solar Heat Gain Coefficient for a glazing construction.

    Uses simplified calculation based on solar transmittance and absorptance.
    For accurate values, use the full WINDOW/TARCOG algorithm.

    Args:
        construction: Construction IDFObject (must be glazing)

    Returns:
        SHGC value (0-1), or None if not a glazing construction or if a
        ``WindowMaterial:Glazing`` layer has no normal-incidence solar
        transmittance (spectral-data glazing), which this calculation cannot use

    Raises:
        DanglingReferenceError: If a layer names a material the document does not have.
        ValueError: If *construction* has layers but is not in a document, so they cannot be resolved.
    """
    return _shgc(_construction_layers(construction))


def _visible_transmittance(layers: list[LayerThermalProperties]) -> float | None:
    if not layers:
        return None

    # Check for SimpleGlazingSystem - VT is provided directly
    if len(layers) == 1 and layers[0].obj_type == "WindowMaterial:SimpleGlazingSystem":
        return layers[0].visible_transmittance

    glazing_layers = _detailed_glazing(layers)
    # Spectral-data glazing has no normal-incidence visible transmittance to combine
    if not glazing_layers or any(layer.visible_transmittance is None for layer in glazing_layers):
        return None

    # Product of individual visible transmittances
    vt = 1.0
    for layer in glazing_layers:
        vt *= layer.visible_transmittance or 0.0
    return vt


def calculate_visible_transmittance(construction: IDFObject) -> float | None:
    """Calculate visible transmittance for a glazing construction.

    Args:
        construction: Construction IDFObject (must be glazing)

    Returns:
        Visible transmittance (0-1), or None if not a glazing construction or if a
        ``WindowMaterial:Glazing`` layer has no normal-incidence visible
        transmittance (spectral-data glazing)

    Raises:
        DanglingReferenceError: If a layer names a material the document does not have.
        ValueError: If *construction* has layers but is not in a document, so they cannot be resolved.
    """
    return _visible_transmittance(_construction_layers(construction))


def get_thermal_properties(construction: IDFObject) -> ConstructionThermalProperties:
    """Get complete thermal properties for a construction.

    Args:
        construction: Construction IDFObject

    Returns:
        ConstructionThermalProperties with all calculated values

    Raises:
        DanglingReferenceError: If a layer names a material the document does not have.
        ValueError: If *construction* has layers but is not in a document, so they cannot be
            resolved, or a C-/F-factor construction lacks its rating.
    """
    layers = _construction_layers(construction)
    is_glazing = any(layer.is_glazing for layer in layers)
    r_value_with_films = _r_value(construction, layers, include_films=True)

    return ConstructionThermalProperties(
        name=construction.name,
        layers=layers,
        r_value=_r_value(construction, layers, include_films=False),
        r_value_with_films=r_value_with_films,
        u_value=_u_from_r(r_value_with_films),
        is_glazing=is_glazing,
        shgc=_shgc(layers) if is_glazing else None,
        visible_transmittance=_visible_transmittance(layers) if is_glazing else None,
    )
