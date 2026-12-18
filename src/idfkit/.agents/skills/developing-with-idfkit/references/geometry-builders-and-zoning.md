# Geometry builders and zoning

idfkit's `geometry_builders` and `zoning` modules are for **synthesizing** building geometry from scratch — generating footprints, extruding them into multi-story blocks, splitting each floor into zones, and linking adjacent surfaces. This is the layer above `geometry.py` (which is about querying existing geometry — see [geometry-and-surfaces.md](geometry-and-surfaces.md)).

## When to use

- You're building a model from scratch and need a footprint + zones.
- You want to extrude a footprint into a multi-story block with one call.
- You need to link surfaces between adjacent zones or between stacked blocks.
- You need to scale or batch-edit existing geometry.

## Quick start

```python
from idfkit import new_document, save_idf, ZoningScheme, create_block, footprint_rectangle

doc = new_document()
create_block(
    doc,
    name="Office",
    footprint=footprint_rectangle(width=50.0, depth=30.0),
    floor_to_floor=3.5,
    num_stories=3,
    zoning=ZoningScheme.CORE_PERIMETER,
)
save_idf(doc, "block.idf")
```

That single call produces zones, floors, ceilings, exterior walls, interior walls, ground/roof boundary conditions, and inter-floor links for an entire 3-story block.

## Footprints

idfkit provides parametric footprint generators that return `list[tuple[float, float]]` in counter-clockwise order:

```python
from idfkit import (
    footprint_rectangle,
    footprint_l_shape,
    footprint_u_shape,
)

rect = footprint_rectangle(width=50, depth=30)
ell = footprint_l_shape(width=40, depth=20, wing_width=20, wing_depth=15)
u = footprint_u_shape(width=40, depth=30, courtyard_width=15, courtyard_depth=10)
```

Or pass any CCW `list[tuple[float, float]]` you generate yourself.

## Courtyards (footprints with holes)

EnergyPlus surfaces cannot have holes, so a footprint with a courtyard has to become several simple pieces. Use `create_courtyard_block` from `idfkit.zoning`: it subtracts the courtyard polygons from the outer footprint with `polygon_difference_parts_2d`, makes one zone per piece per story (`"<name> Part <k>"`, largest first), and builds the pieces as `CUSTOM` zones of one block, so the walls along the cuts are interior `Surface` walls paired between the pieces' zones, not exterior walls. Courtyards may also touch or cross the outer edge (a notch). `footprint_courtyard_parts` returns the two hole-free halves of a centred rectangular courtyard if you want the polygons themselves:

```python
from idfkit.zoning import create_courtyard_block, footprint_courtyard_parts

# One call: the footprint minus the courtyard(s), split into hole-free pieces,
# one zone per piece per story, cut walls between pieces paired as interior walls.
create_courtyard_block(
    doc,
    "Office",
    footprint_rectangle(50, 40),
    [footprint_rectangle(20, 10, origin=(15, 15))],
    floor_to_floor=3.5,
    num_stories=3,
)
# Zones: "Office Story 1 Part 1", "Office Story 1 Part 2", ...

# Just the pieces (two U-shaped halves), e.g. to inspect or zone them yourself
halves = footprint_courtyard_parts(outer_width=50, outer_depth=40, inner_width=20, inner_depth=10)
```

Each piece is concave, so there is no `zoning=` argument: every piece is one zone per story. For a finer split, compute the pieces yourself and pass them (or your own subdivision of them) as `custom_zones` to `create_block` with `ZoningScheme.CUSTOM`; walls whose edges match in reverse become interior walls.

## Zoning schemes

`ZoningScheme` controls how each story is partitioned:

- `BY_STOREY` (default) — one zone per floor.
- `CORE_PERIMETER` — core + one perimeter zone per footprint edge, per floor: 4 for a rectangle, 6 for an L, 8 for a U or T, 12 for an H. Zones are named by orientation (`Perimeter_North`; `Perimeter_North_1`, `_2` when several edges face one way). Perimeter depth defaults to `ASHRAE_PERIMETER_DEPTH` (4.57 m). The perimeter is the footprint's mitred inward offset, cut along its straight skeleton, so a narrow part never collapses the story into one zone: a wing narrower than twice the depth is perimeter zones only (no core reaches it), a connector narrower than that splits the core into `Core_1`, `Core_2`, … (numbered by the first footprint edge each faces), and a footprint too small for any core is perimeter zones only. Every footprint edge still gets exactly one perimeter zone, and neighbouring zones share whole edges, so interior walls always pair. Only a footprint that crosses or touches itself stays one zone per story, with a `UserWarning`. Code that looks up `"<name> Core"` must allow for no core or several.
- `CUSTOM` — caller supplies `ZoneFootprint` polygons for each floor. The zones, not the footprint, are built, so they should tile it: gaps, overlaps or spill-over raise a `UserWarning`. A side shared with several neighbours (a T-junction) is cut at their corners and matched. Passing `custom_zones` with another scheme raises `ValueError`.

A closed ring (last vertex repeating the first, as GeoJSON and shapely write it) and repeated consecutive vertices are dropped from any footprint, so they no longer make zero-area walls.

```python
from idfkit import ZoningScheme, ZoneFootprint

create_block(doc, "Office", rect, floor_to_floor=3.5, num_stories=3, zoning=ZoningScheme.BY_STOREY)

create_block(
    doc, "Office", rect, floor_to_floor=3.5, num_stories=3, zoning=ZoningScheme.CORE_PERIMETER, perimeter_depth=4.0
)

# An H whose 6 m connector is narrower than twice the depth: the connector is perimeter zones
# only and the core splits in two, "Wings Core_1" and "Wings Core_2".
from idfkit import footprint_h_shape

create_block(
    doc,
    "Wings",
    footprint_h_shape(width=40, depth=30, courtyard_width=14, courtyard_depth=12),
    floor_to_floor=3.5,
    zoning=ZoningScheme.CORE_PERIMETER,
)
cores = [z.name for z in doc["Zone"] if z.name.startswith("Wings Core")]  # 0, 1 or several

create_block(
    doc,
    "Office",
    rect,
    floor_to_floor=3.5,
    num_stories=3,
    zoning=ZoningScheme.CUSTOM,
    custom_zones=[
        ZoneFootprint(name_suffix="MeetingRoom", polygon=[(0, 0), (10, 0), (10, 10), (0, 10)]),
        ZoneFootprint(name_suffix="OpenPlan", polygon=[(10, 0), (50, 0), (50, 30), (0, 30), (0, 10), (10, 10)]),
    ],
)
```

`create_block` also accepts:

- `air_boundary=True` — apply a `Construction:AirBoundary` named `"Air Boundary"` (created when the model has none of that name) to all inter-zone walls. Use for open-plan spaces that share air but are still thermally distinct. Needs EnergyPlus 9.2+; on an older document it raises `ValueError` before adding anything.
- `base_elevation` — ground floor Z (default 0). When > 0, the ground-floor boundary becomes `Outdoors` instead of `Ground`.

## Multi-block buildings (setbacks)

For setback geometries (e.g. a base + tower), call `create_block` twice and link the stacked surfaces:

```python
from idfkit import create_block, link_blocks, footprint_rectangle, ZoningScheme

create_block(
    doc, "Base", footprint_rectangle(50, 30), floor_to_floor=3.5, num_stories=3, zoning=ZoningScheme.CORE_PERIMETER
)
create_block(
    doc,
    "Tower",
    footprint_rectangle(30, 20, origin=(10, 5)),
    floor_to_floor=3.5,
    num_stories=8,
    base_elevation=3.5 * 3,
    zoning=ZoningScheme.CORE_PERIMETER,
)

link_blocks(doc)  # auto-detect and link all stacked blocks
# or
link_blocks(doc, lower="Base", upper="Tower")  # link a specific pair
```

`link_blocks` finds matching ceiling/floor pairs between blocks and sets their boundary conditions to `Surface` pointing at each other. Both sides are split: a roof under several floors becomes one ceiling per floor, and a floor spanning several roofs (a tower on a core-and-perimeter podium) becomes one floor piece per roof, so every link is reciprocal and of equal area. The part of a floor over no roof (a cantilever) stays `Outdoors`, as does the exposed part of a roof. Two concave footprints that overlap in several separate pieces (a bar across the notch of a U) are linked once per piece. `link_blocks(doc, lower, upper)` raises a `UserWarning` when it links nothing.

## Shading blocks

For solar shading from neighbouring structures (not conditioned space):

```python
from idfkit import add_shading_block, footprint_rectangle

add_shading_block(
    doc,
    name="ParkingGarage",
    footprint=footprint_rectangle(40, 20, origin=(60, 0)),
    height=12.0,
)
```

This adds `Shading:Building:Detailed` surfaces (not zones or interior walls).

## Building-wide edits

```python
from idfkit import bounding_box, scale_building, set_default_constructions

# Inspect — returns None if the model has no surfaces
bb = bounding_box(doc)
if bb is not None:
    (xmin, ymin), (xmax, ymax) = bb

# Scale all surfaces uniformly (e.g. for unit conversion or sensitivity studies)
scale_building(doc, factor=1.1)  # 10% larger

# Quickly assign placeholder constructions to surfaces that lack one. Roofs, floors and ceilings
# take their own construction when named and construction_name otherwise. Windows need a window
# construction (EnergyPlus stops on an opaque one), so they are left unset unless one is named.
# Surface types match every storey: on this 3-storey block "Floor" covers the ground floor and the
# interzone floors, and each interzone floor faces a "Ceiling", so give the two constructions the
# same layers in reverse order. No construction is created: add each one, or validate_document()
# reports E009.
set_default_constructions(
    doc,
    construction_name="Default Wall",
    roof_construction="Default Roof",
    floor_construction="Default Floor",
    ceiling_construction="Default Floor Reversed",
    window_construction="Default Glazing",
)
```

## Horizontal adjacencies

For multi-story models where floors and ceilings need to be linked to their neighbours above/below:

```python
from idfkit import detect_horizontal_adjacencies, link_horizontal_surfaces

adjacencies = detect_horizontal_adjacencies(doc)
for adj in adjacencies:
    link_horizontal_surfaces(adj.roof_surface, adj.floor_surface)
```

`create_block` calls this automatically for the block it produces; you need to invoke it yourself only when stitching together hand-authored stories.

## Splitting a single surface

When a footprint changes and you want to keep one surface but redraw it:

```python
from idfkit.geometry_builders import split_horizontal_surface

new_a, new_b = split_horizontal_surface(
    doc,
    surface,
    region=[(10, 0), (20, 0), (20, 10), (10, 10)],
)
```

The remainder is always EnergyPlus-safe: no holes and no zero-width slits. When the region sits strictly inside the surface, the remainder would be a frame with a hole, so it is cut into hole-free pieces. The original surface keeps the largest piece, and each other piece becomes a new `"<name> Remainder"` surface that copies its construction, zone and boundary conditions. To get those surfaces back, or to split under several adjacent regions at once (as `link_blocks` does for every floor resting on one roof), use `split_horizontal_surface_by_regions`. A region that overlaps the surface in several separate pieces raises `ValueError` and changes nothing; pass each piece of `polygon_intersection_parts_2d(footprint, region)` as its own region:

```python
from idfkit.geometry_builders import split_horizontal_surface_by_regions

region_surfaces, remaining_surfaces = split_horizontal_surface_by_regions(
    doc,
    surface,
    regions=[
        [(10, 5), (15, 5), (15, 15), (10, 15)],
        [(15, 5), (20, 5), (20, 15), (15, 15)],
    ],
)
# region_surfaces: one new surface per region, in order
# remaining_surfaces: the original surface first, then any extra remainder pieces
```

## Common mistakes

!!! failure "extruding a clockwise footprint by hand"

    ```python
    cw_rect = [(0,0), (0,30), (50,30), (50,0)]  # clockwise
    for p1, p2 in zip(cw_rect, cw_rect[1:] + cw_rect[:1]):
        ...  # walls built from these edges face into the building
    ```

!!! success "let the builders orient it, or normalize it first"

    `create_block`, `ZonedBlock` (footprint and `custom_zones`) and `add_shading_block` reverse a clockwise footprint, so a block is never built inside-out. A footprint with no area raises `ValueError`. Hand-built geometry should go through `counter_clockwise_footprint`; `validate_document` reports an upside-down floor or roof as `W005`.

    ```python
    from idfkit import counter_clockwise_footprint

    ccw_rect = footprint_rectangle(50, 30)  # CCW by construction
    ccw_drawn = counter_clockwise_footprint([(0, 0), (0, 30), (50, 30), (50, 0)])  # reversed: [(0, 0), (50, 0), ...]
    ```

!!! failure "relying on `create_block` to add HVAC"

    ```python
    create_block(doc, "Office", rect, floor_to_floor=3.5, num_stories=3,
                 zoning=ZoningScheme.CORE_PERIMETER)
    simulate(doc, "weather.epw")               # zones have no HVAC — uncontrolled
    ```

!!! success "add HVAC explicitly"

    ```python
    create_block(doc, "Office", footprint_rectangle(50, 30), floor_to_floor=3.5, num_stories=3)
    for zone in doc["Zone"]:
        doc.hvac_template_zone_ideal_loads_air_systems.add(zone_name=zone.name, template_thermostat_name="OfficeThermostat")
    ```

See [hvac-templates.md](hvac-templates.md).

!!! failure "the deprecated `footprint_courtyard` slit polygon"

    ```python
    fp = footprint_courtyard(50, 40, 20, 10)  # DeprecationWarning
    create_block(doc, "Office", fp, floor_to_floor=3.5)
    # The ring repeats a vertex and runs out and back along a zero-width slit:
    # two overlapping exterior walls and a self-touching floor. EnergyPlus fails.
    ```

!!! success "`create_courtyard_block`"

    ```python
    create_courtyard_block(
        doc, "Office", footprint_rectangle(50, 40), [footprint_rectangle(20, 10, origin=(15, 15))], floor_to_floor=3.5
    )
    ```

!!! failure "forgetting `link_blocks` between setbacks"

    ```python
    create_block(doc, "Base", base_footprint, floor_to_floor=3.5, num_stories=3)
    create_block(doc, "Tower", tower_footprint, floor_to_floor=3.5, num_stories=8,
                 base_elevation=10.5)
    # Tower floor and base ceiling are both `Outdoors` — heat flows where it shouldn't.
    ```

!!! success "link them"

    ```python
    link_blocks(doc)
    ```

## Related

- [geometry-and-surfaces.md](geometry-and-surfaces.md) — calculations on the geometry once it's built.
- [hvac-templates.md](hvac-templates.md) — what to do with the zones you just generated.
- [visualization.md](visualization.md) — render the block to sanity-check it.
- API docs: [py.idfkit.com/api/zoning/](https://py.idfkit.com/api/zoning/) and [py.idfkit.com/api/geometry/](https://py.idfkit.com/api/geometry/)
