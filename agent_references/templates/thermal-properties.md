# Thermal properties

`idfkit.thermal` computes envelope thermal performance from a `Construction` and its referenced materials: R-value, U-value, SHGC, visible transmittance, and gas-mixture properties. The math is closed-form (no simulation needed).

## When to use

- You're sanity-checking a construction against a code requirement (R-13, U-0.30, …).
- You're parametrically tuning insulation thickness or glazing assemblies.
- You need gas-gap resistance for IGU calculations.
- You're producing a construction summary report.

## Quick start

```python
--8<-- "agent_references/snippets/thermal-properties.py:quickstart"
```

## Core API

```python
--8<-- "agent_references/snippets/thermal-properties.py:core-api"
```

## Construction layers

`get_construction_layers(construction)` returns the layered material data in order (exterior → interior):

```python
--8<-- "agent_references/snippets/thermal-properties.py:construction-layers"
```

A layer naming a material the document does not have raises `DanglingReferenceError` (from `idfkit.exceptions`) naming the construction, the field and the closest material (`.suggestion`), so a misspelt layer never yields a silently low R-value; a layer of a type the module does not model (a shade, blind, screen or equivalent-layer material) is skipped with a `UserWarning` naming it, so its effect is missing from every result. A construction type with no layers the module reads (`Construction:AirBoundary`, `Construction:WindowDataFile`, …) warns and reports 0.0. A construction outside a document raises `ValueError`.

Modelled layers: `Material`, `Material:NoMass`, `Material:AirGap`, `Material:RoofVegetation` (its soil at dry conductivity), `WindowMaterial:Glazing`, `WindowMaterial:Gas` (including `Custom` coefficients), `WindowMaterial:GasMixture` and `WindowMaterial:SimpleGlazingSystem`. A gas gap's `r_value` comes from `gas_gap_resistance` with the infrared emissivities of the panes facing it, so a low-e coating on surface 2 or 3 lowers the U-value.

Each `LayerThermalProperties` exposes `name`, `obj_type`, `thickness`, `conductivity`, the computed `r_value`, and glazing fields (`is_glazing`, `shgc`, `visible_transmittance`, …) for that layer.

## R-value and U-value

```python
--8<-- "agent_references/snippets/thermal-properties.py:r-u-value"
```

Films are not orientation-aware: opaque constructions always get the ASHRAE vertical-wall films (`FILM_RESISTANCE["exterior"]` + `["interior"]`, 0.03 + 0.12 m²·K/W), even for a roof or floor, and glazing gets the NFRC coefficients (`NFRC_FILM_COEFFICIENTS`). Those wall films are what EnergyPlus's Envelope Summary adds for an outdoor wall. For a roof or floor, compute `calculate_r_value(c, include_films=False)` and add the `FILM_RESISTANCE["interior_ceiling"]` (0.107) / `["interior_floor"]` (0.162) entry you need, plus `["exterior"]` unless the surface is in ground contact, as EnergyPlus does.

Rated constructions have no layers; idfkit reports the construction EnergyPlus builds from the rating, as its Envelope Summary does. `Construction:CfactorUndergroundWall` gives R = `1 / c_factor` plus a soil resistance that grows with `height` (0.12 up to 0.25 m, `0.0607 + 0.3479 × height` below 2.5 m, 0.92 from there), and `Construction:FfactorGroundFloor` gives `area / (perimeterexposed × f_factor) − 0.165` (177.0 with no exposed perimeter); with films each adds its interior film. Both raise `ValueError` if the rating is missing, and an F-factor floor whose effective R is below 0.242 raises, as EnergyPlus refuses it.

## SHGC and visible transmittance

```python
--8<-- "agent_references/snippets/thermal-properties.py:shgc-vt"
```

These work for `WindowMaterial:SimpleGlazingSystem` (read directly from fields) and detailed glazing assemblies (computed from layered `WindowMaterial:Glazing`).

Detailed glazing is a simplified model, not EnergyPlus's window solver. Against the glass U-factor EnergyPlus 24.1 reports, it is within 13%: about +9% for clear double glazing, −4% to −6% for low-e double, +13% for a clear triple. SHGC can be up to 0.1 low, while visible transmittance is within 2%. Use a simulation when the number matters.

For an unsupported glazing assembly, both return `None` — including any assembly with a `WindowMaterial:Glazing` pane given by spectral data (`optical_data_type="Spectral"`), which has no normal-incidence values to combine. Shades and blinds are left out (with a warning), so a shaded assembly reports its unshaded SHGC.

## Whole-construction summary

```python
--8<-- "agent_references/snippets/thermal-properties.py:summary"
```

Use this when you're emitting a construction report and don't want N round-trips.

## Gas-gap properties

```python
--8<-- "agent_references/snippets/thermal-properties.py:gas-gap"
```

`gas_gap_resistance` accounts for conduction, convection, and radiation through the gas film — useful for IGU design when you're not relying on EnergyPlus's own glazing solver.

`gas_gap_resistance` takes a `GasType` string, a `GasProperties` (a custom gas: the `a + b·T + c·T²` coefficients of conductivity, viscosity and specific heat, plus molecular weight) or a `GasMixture` (mole fractions, mixed by the ISO 15099 rules EnergyPlus uses):

```python
--8<-- "agent_references/snippets/thermal-properties.py:gas-mixture"
```

`typical_gap_r_value` interpolates `TYPICAL_GAP_R_VALUES`, which is `gas_gap_resistance` for clear glass at 6, 9, 12 and 15 mm, and computes `gas_gap_resistance` outside that range, so it has no step at the edges.

A `GasMixture`'s fractions are used as given, not normalised and whatever they sum to, as EnergyPlus uses them; each must be finite and not negative, and one positive. A `Custom` `WindowMaterial:Gas` whose coefficients give a non-positive conductivity, viscosity, specific heat or molecular weight raises `ValueError` naming it.

## Worked example: comparing wall assemblies

```python
--8<-- "agent_references/snippets/thermal-properties.py:worked-example"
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
    --8<-- "agent_references/snippets/thermal-properties.py:mistake-films-good"
    ```

!!! failure "using SHGC for an opaque construction"

    ```python
    shgc = calculate_shgc(opaque_wall)         # returns None
    ```

!!! success "branch on construction type or trust `None`"

    ```python
    --8<-- "agent_references/snippets/thermal-properties.py:mistake-shgc-good"
    ```

!!! failure "running thermal calcs against an `IDFObject` that lacks `_document`"

    ```python
    loose_obj = IDFObject("Construction", "X", ...)   # no _document
    calculate_r_value(loose_obj)                       # ValueError: can't resolve material references
    ```

!!! success "operate on objects belonging to a `doc`"

    ```python
    --8<-- "agent_references/snippets/thermal-properties.py:mistake-doc-good"
    ```

## Related

- [document-and-objects.md](document-and-objects.md) — looking up constructions and materials.
- [geometry-and-surfaces.md](geometry-and-surfaces.md) — combining U-value with surface area for whole-wall heat loss.
- API docs: [py.idfkit.com/api/thermal/](https://py.idfkit.com/api/thermal/)
