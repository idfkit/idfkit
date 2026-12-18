# Thermal properties

`idfkit.thermal` computes envelope thermal performance from a `Construction` and its referenced materials: R-value, U-value, SHGC, visible transmittance, and gas-mixture properties. The math is closed-form (no simulation needed).

## When to use

- You're sanity-checking a construction against a code requirement (R-13, U-0.30, …).
- You're parametrically tuning insulation thickness or glazing assemblies.
- You need gas-gap resistance for IGU calculations.
- You're producing a construction summary report.

## Quick start

```python
from idfkit import load_idf
from idfkit.thermal import calculate_r_value, calculate_u_value, calculate_shgc

doc = load_idf("building.idf")
wall = doc["Construction"]["ExteriorWall"]

print(calculate_r_value(wall), "m²·K/W")  # opaque R-value with film resistances
print(calculate_u_value(wall), "W/m²·K")  # 1 / R

window = doc["Construction"]["DoublePane"]
print(calculate_shgc(window))  # Solar Heat Gain Coefficient
```

## Core API

```python
from idfkit.thermal import (
    calculate_r_value,  # opaque + glazing, with/without films
    calculate_u_value,  # 1 / r_value
    calculate_shgc,  # glazing only
    calculate_visible_transmittance,  # glazing only
    get_construction_layers,  # ordered LayerThermalProperties
    get_thermal_properties,  # ConstructionThermalProperties bundle
    LayerThermalProperties,
    ConstructionThermalProperties,
    NFRC_FILM_COEFFICIENTS,
    FILM_RESISTANCE,
)

from idfkit.thermal.gas import (
    GasType,  # Literal["Air", "Argon", "Krypton", "Xenon"]
    GasProperties,  # one gas's temperature-dependent coefficients
    GasMixture,  # mole-fraction mixture of gases
    get_gas_properties,
    gas_gap_resistance,
    typical_gap_r_value,
    TYPICAL_GAP_R_VALUES,
)
```

## Construction layers

`get_construction_layers(construction)` returns the layered material data in order (exterior → interior):

```python
layers = get_construction_layers(wall)
for layer in layers:
    print(layer.name, layer.thickness, layer.conductivity, layer.r_value)
```

A layer naming a material the document does not have raises `DanglingReferenceError` (from `idfkit.exceptions`) naming the construction, the field and the closest material (`.suggestion`), so a misspelt layer never yields a silently low R-value; a layer of a type the module does not model (a shade, blind, screen or equivalent-layer material) is skipped with a `UserWarning` naming it, so its effect is missing from every result. A construction type with no layers the module reads (`Construction:AirBoundary`, `Construction:WindowDataFile`, …) warns and reports 0.0. A construction outside a document raises `ValueError`.

Modelled layers: `Material`, `Material:NoMass`, `Material:AirGap`, `Material:RoofVegetation` (its soil at dry conductivity), `WindowMaterial:Glazing`, `WindowMaterial:Gas` (including `Custom` coefficients), `WindowMaterial:GasMixture` and `WindowMaterial:SimpleGlazingSystem`. A gas gap's `r_value` comes from `gas_gap_resistance` with the infrared emissivities of the panes facing it, so a low-e coating on surface 2 or 3 lowers the U-value.

Each `LayerThermalProperties` exposes `name`, `obj_type`, `thickness`, `conductivity`, the computed `r_value`, and glazing fields (`is_glazing`, `shgc`, `visible_transmittance`, …) for that layer.

## R-value and U-value

```python
# Opaque wall: adds ASHRAE vertical-wall films (exterior 0.03 + interior 0.12) by default
r = calculate_r_value(wall)
r_no_films = calculate_r_value(wall, include_films=False)

u = calculate_u_value(wall)  # 1 / calculate_r_value(wall)
```

Films are not orientation-aware: opaque constructions always get the ASHRAE vertical-wall films (`FILM_RESISTANCE["exterior"]` + `["interior"]`, 0.03 + 0.12 m²·K/W), even for a roof or floor, and glazing gets the NFRC coefficients (`NFRC_FILM_COEFFICIENTS`). Those wall films are what EnergyPlus's Envelope Summary adds for an outdoor wall. For a roof or floor, compute `calculate_r_value(c, include_films=False)` and add the `FILM_RESISTANCE["interior_ceiling"]` (0.107) / `["interior_floor"]` (0.162) entry you need, plus `["exterior"]` unless the surface is in ground contact, as EnergyPlus does.

Rated constructions have no layers; idfkit reports the construction EnergyPlus builds from the rating, as its Envelope Summary does. `Construction:CfactorUndergroundWall` gives R = `1 / c_factor` plus a soil resistance that grows with `height` (0.12 up to 0.25 m, `0.0607 + 0.3479 × height` below 2.5 m, 0.92 from there), and `Construction:FfactorGroundFloor` gives `area / (perimeterexposed × f_factor) − 0.165` (177.0 with no exposed perimeter); with films each adds its interior film. Both raise `ValueError` if the rating is missing, and an F-factor floor whose effective R is below 0.242 raises, as EnergyPlus refuses it.

## SHGC and visible transmittance

```python
shgc = calculate_shgc(double_pane)  # 0..1
vt = calculate_visible_transmittance(double_pane)
```

These work for `WindowMaterial:SimpleGlazingSystem` (read directly from fields) and detailed glazing assemblies (computed from layered `WindowMaterial:Glazing`).

Detailed glazing is a simplified model, not EnergyPlus's window solver. Against the glass U-factor EnergyPlus 24.1 reports, it is within 13%: about +9% for clear double glazing, −4% to −6% for low-e double, +13% for a clear triple. SHGC can be up to 0.1 low, while visible transmittance is within 2%. Use a simulation when the number matters.

For an unsupported glazing assembly, both return `None` — including any assembly with a `WindowMaterial:Glazing` pane given by spectral data (`optical_data_type="Spectral"`), which has no normal-incidence values to combine. Shades and blinds are left out (with a warning), so a shaded assembly reports its unshaded SHGC.

## Whole-construction summary

```python
from idfkit.thermal import get_thermal_properties

p = get_thermal_properties(wall)
p.r_value  # m²·K/W (material layers only)
p.r_value_with_films  # m²·K/W including NFRC surface films
p.u_value  # W/m²·K
p.shgc  # None for opaque
p.visible_transmittance  # None for opaque
p.is_glazing  # bool
p.layers  # list[LayerThermalProperties]
```

Use this when you're emitting a construction report and don't want N round-trips.

## Gas-gap properties

```python
from idfkit.thermal.gas import gas_gap_resistance, typical_gap_r_value

# Resistance of a 12 mm argon gap between two glass panes at 293 K mean temperature
r_gap = gas_gap_resistance(
    gas_type="Argon",  # "Air", "Argon", "Krypton", "Xenon"
    thickness=0.012,
    temperature_k=293.15,
    delta_t=15.0,
)

# Quick clear-glass R-value: gas_gap_resistance, interpolated between 6, 9, 12 and 15 mm
r = typical_gap_r_value("Argon", thickness_mm=12.0)

# Low-e: pass the emissivities of the two faces bounding the gap
r_low_e = gas_gap_resistance("Argon", 0.012, emissivity_1=0.04, emissivity_2=0.84)
```

`gas_gap_resistance` accounts for conduction, convection, and radiation through the gas film — useful for IGU design when you're not relying on EnergyPlus's own glazing solver.

`gas_gap_resistance` takes a `GasType` string, a `GasProperties` (a custom gas: the `a + b·T + c·T²` coefficients of conductivity, viscosity and specific heat, plus molecular weight) or a `GasMixture` (mole fractions, mixed by the ISO 15099 rules EnergyPlus uses):

```python
from idfkit.thermal.gas import GasMixture, GasProperties, gas_gap_resistance, get_gas_properties

mix = GasMixture.from_fractions({"Argon": 0.9, "Air": 0.1})  # used as given, not normalised
r_mix = gas_gap_resistance(mix, thickness=0.0127)

argon = get_gas_properties("Argon")  # a GasProperties; build your own for a custom gas
custom = GasProperties(
    conductivity_a=argon.conductivity_a,
    conductivity_b=argon.conductivity_b,
    conductivity_c=0.0,
    viscosity_a=argon.viscosity_a,
    viscosity_b=argon.viscosity_b,
    viscosity_c=0.0,
    specific_heat_a=521.93,
    specific_heat_b=0.0,
    specific_heat_c=0.0,
    molecular_weight=39.948,
)
r_custom = gas_gap_resistance(custom, thickness=0.0127)
```

`typical_gap_r_value` interpolates `TYPICAL_GAP_R_VALUES`, which is `gas_gap_resistance` for clear glass at 6, 9, 12 and 15 mm, and computes `gas_gap_resistance` outside that range, so it has no step at the edges.

A `GasMixture`'s fractions are used as given, not normalised and whatever they sum to, as EnergyPlus uses them; each must be finite and not negative, and one positive. A `Custom` `WindowMaterial:Gas` whose coefficients give a non-positive conductivity, viscosity, specific heat or molecular weight raises `ValueError` naming it.

## Worked example: comparing wall assemblies

```python
from idfkit.thermal import calculate_r_value

for name in ("ExteriorWall_Baseline", "ExteriorWall_R30", "ExteriorWall_R40"):
    wall = doc["Construction"][name]
    r = calculate_r_value(wall)
    print(f"{name}: R-{r * 5.678:.0f} (R-{r:.2f} m²·K/W)")
```

(`R-value × 5.678` converts m²·K/W to IP-units ft²·°F·h/Btu.)

## Common mistakes

!!! failure "comparing R-values without films"

    ```python
    r_a = calculate_r_value(wall_a, include_films=False)
    r_b = calculate_r_value(wall_b)                         # includes films
    # Apples and oranges; r_a is intentionally lower
    ```

!!! success "fix one mode and stick to it"

    ```python
    r_a = calculate_r_value(wall_a)
    r_b = calculate_r_value(wall_b)
    ```

!!! failure "using SHGC for an opaque construction"

    ```python
    shgc = calculate_shgc(opaque_wall)         # returns None
    ```

!!! success "branch on construction type or trust `None`"

    ```python
    shgc = calculate_shgc(construction)
    if shgc is None:
        pass  # opaque, no SHGC to report
    ```

!!! failure "running thermal calcs against an `IDFObject` that lacks `_document`"

    ```python
    loose_obj = IDFObject("Construction", "X", ...)   # no _document
    calculate_r_value(loose_obj)                       # ValueError: can't resolve material references
    ```

!!! success "operate on objects belonging to a `doc`"

    ```python
    construction = doc["Construction"]["ExteriorWall"]
    calculate_r_value(construction)
    ```

## Related

- [document-and-objects.md](document-and-objects.md) — looking up constructions and materials.
- [geometry-and-surfaces.md](geometry-and-surfaces.md) — combining U-value with surface area for whole-wall heat loss.
- API docs: [py.idfkit.com/api/thermal/](https://py.idfkit.com/api/thermal/)
