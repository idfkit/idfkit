# Geometry and surfaces

idfkit ships a small, dependency-free 3D geometry layer for the calculations you do most often on EnergyPlus models: surface area, azimuth, tilt, zone volume, and 2D polygon ops. `Vector3D` and `Polygon3D` are the two building-block types; everything else is a free function that takes them or operates on `IDFObject` surfaces directly.

## When to use

- You need to compute area/azimuth/tilt/volume from a model on disk.
- You want to translate or rotate a building.
- You're doing area-weighted aggregations (e.g. WWR per orientation, U-value × area).
- You're cleaning up a model with `intersect_match()` to detect adjacency.

For building **synthesis** (footprints, zoning, fenestration), see [geometry-builders-and-zoning.md](geometry-builders-and-zoning.md).

## Quick start

```python
from idfkit import (
    load_idf,
    calculate_surface_area,
    calculate_surface_azimuth,
    calculate_zone_volume,
    set_wwr,
    intersect_match,
    Vector3D,
    Polygon3D,
)

doc = load_idf("building.idf")

# Per-surface
for surface in doc["BuildingSurface:Detailed"]:
    print(surface.name, calculate_surface_area(surface), calculate_surface_azimuth(surface))

# Per-zone
print(calculate_zone_volume(doc, "Office"))

# Bulk
set_wwr(doc, wwr=0.4, orientation="South")
intersect_match(doc)
```

## Core types

### `Vector3D`

```python
v = Vector3D(1.0, 0.0, 0.0)
v.x, v.y, v.z
v + Vector3D(0, 1, 0)  # vector addition
v - Vector3D(0, 1, 0)
v.dot(other)
v.cross(other)
v.length()
v.normalize()
v.rotate_z(angle_deg=45)  # rotate about Z (vertical), degrees
```

### `Polygon3D`

```python
poly = Polygon3D([Vector3D(0, 0, 0), Vector3D(10, 0, 0), Vector3D(10, 5, 0), Vector3D(0, 5, 0)])
poly.area  # 50.0
poly.centroid  # Vector3D
poly.normal  # outward normal as Vector3D
poly.azimuth  # 0-360, degrees clockwise from North
poly.tilt  # 0-180, degrees from horizontal
```

`Polygon3D` does not expose a "reverse winding" helper — for floor↔ceiling matching, build a new polygon with the vertices in the opposite order (`Polygon3D(list(reversed(poly.vertices)))`).

## Surface calculations

```python
from idfkit import (
    calculate_surface_area,
    calculate_surface_azimuth,
    calculate_surface_tilt,
)

surface = doc["BuildingSurface:Detailed"]["South Wall"]
calculate_surface_area(surface)  # m²
calculate_surface_azimuth(surface)  # 180 for a south wall (relative to North)
calculate_surface_tilt(surface)  # 90 for a vertical wall, 0 for a roof
```

Internally these read the vertex list off the surface object and build a `Polygon3D`. To work with the polygon directly:

```python
from idfkit.geometry import get_surface_coords, set_surface_coords

poly = get_surface_coords(surface)  # Polygon3D | None
set_surface_coords(surface, new_poly)  # writes vertices back, normal recomputed
```

## Zone calculations

```python
from idfkit import (
    calculate_zone_floor_area,
    calculate_zone_ceiling_area,
    calculate_zone_height,
    calculate_zone_volume,
)

zone_name = "Office"  # any case; a name no Zone has raises ObjectNotFoundError
calculate_zone_floor_area(doc, zone_name)
calculate_zone_ceiling_area(doc, zone_name)
calculate_zone_height(doc, zone_name)
calculate_zone_volume(doc, zone_name)
calculate_zone_volume(doc, doc["Zone"]["Office"])  # the Zone object works too
```

Zone volume is computed from the bounding surfaces (`BuildingSurface:Detailed`, `Wall:Detailed`, `Floor:Detailed`, `RoofCeiling:Detailed`) as EnergyPlus computes it: the enclosed volume when every surface edge is shared with another surface. When the shell is open (no roof, an omitted interzone wall) it warns and uses EnergyPlus's fallbacks in its order: floor area × height to a ceiling over the same plan, floor area × wall height (simplified floors counted by length × width), then opposite wall area × the distance between them. When none applies, EnergyPlus itself stops with a severe error unless the `Zone` volume is entered; idfkit warns and returns floor area × height as an estimate. Simplified surfaces (`Wall:Exterior`, `Floor:Adiabatic`, …) have no vertices and are skipped with a warning.

Each helper takes the zone's name (any case) or the `Zone` object. A name no `Zone` has raises `ObjectNotFoundError` (a `KeyError`) with the closest zone names, as `doc["Zone"][name]` does, rather than returning `0.0`.

## Building-wide transforms

```python
from idfkit import translate_building, rotate_building, Vector3D

translate_building(doc, Vector3D(10.0, 5.0, 0.0))  # shift all vertices
rotate_building(doc, angle_deg=15.0)  # rotate about Z, anchor=origin
rotate_building(doc, angle_deg=15.0, anchor=Vector3D(50, 50, 0))
```

These walk every `BuildingSurface:Detailed`, `Shading:*`, and `FenestrationSurface:Detailed` and transform vertices in place. Zone origins, zone relative north and `Building.north_axis` are **not** updated. In a `Relative` model whose zones have a non-zero origin or relative north, `rotate_building`, `scale_building` and `bounding_box` therefore warn (`UserWarning`): call `translate_to_world(doc)` first to work in world coordinates.

## Window-to-wall ratio (WWR)

`set_wwr` rewrites fenestration on exterior walls to match a target WWR:

```python
from idfkit import set_wwr

set_wwr(doc, wwr=0.4)  # all exterior walls
set_wwr(doc, wwr=0.4, orientation="South")  # only south walls
# Per-orientation ratios: call once per orientation.
for orientation, ratio in [("North", 0.3), ("South", 0.5), ("East", 0.4), ("West", 0.4)]:
    set_wwr(doc, wwr=ratio, orientation=orientation)
```

`wwr` is a single float in the open interval `(0, 1)`. Only `Outdoors` walls are touched. On each, the existing windows (detailed and simplified `Window`) are removed and one new `FenestrationSurface:Detailed` of area `wwr × wall area` is inserted inside the wall: a convex triangle or quadrilateral wall gets a scaled copy of itself, any other shape (a gable) an upright rectangle; a wall where no such rectangle fits is skipped with a `UserWarning`. Doors are kept (a warning flags one the new window overlaps). `orientation=` selects by true orientation: it applies `Building.north_axis`, zone relative north (in `Relative` models) and a `Clockwise` vertex entry direction. `calculate_surface_azimuth` does not; it reads the model frame. For world-frame azimuths use `get_scene(doc)`.

## Surface matching

`intersect_and_match()` finds coplanar, oppositely-facing surfaces from adjacent zones that overlap and **splits** them as needed into congruent matched fragments (interior `Surface` boundary, cross-referenced) plus exterior remainders. A single long wall shared with several smaller neighbouring zones is split into one matched fragment per neighbour. It works for walls and horizontal floor/ceiling pairs alike, returns a typed `MatchReport`, and accepts a `MatchOptions` for tuning tolerances and scope. It reads `BuildingSurface:Detailed`, `Wall:Detailed`, `Floor:Detailed` and `RoofCeiling:Detailed` (not the simplified vertex-less types), compares them in world coordinates (zone origins and `direction_of_relative_north` apply under `Relative` `GlobalGeometryRules`) and writes each fragment back in its own zone's frame, as the source's object type with every non-geometry field copied. Concave outlines (two L-shaped floor plates) match too; an overlap that falls apart into several pieces gives one matched pair per piece. Detailed windows are re-homed onto the fragment that contains them; a window straddling a cut leaves that surface unsplit, and a window or door that would land on a matched interior fragment (which would need a partner subsurface) leaves that overlap unmatched. Both are recorded in `report.fenestration_conflicts` (never silently clipped). `report.unmatched_exteriors` counts every eligible surface left without a match. `intersect_match()` is a void-returning shorthand that runs it with default options.

```python
from idfkit import MatchOptions, intersect_and_match, intersect_match

# Split-and-match: overlapping coplanar surfaces from adjacent zones are split
# into congruent matched fragments (interior "Surface" boundary, cross-referenced)
# plus exterior remainders. A long wall shared with several smaller zones is split
# into one matched fragment per neighbour. Returns a typed MatchReport.
report = intersect_and_match(doc)
print(report.pairs_matched, report.surfaces_split, report.fenestration_conflicts)

# Tune tolerances and scope with MatchOptions (e.g. walls only, thicker walls):
intersect_and_match(doc, MatchOptions(surface_classes=("WALL",), max_thickness=0.6))

# intersect_match() is the void-returning shorthand for the default options:
intersect_match(doc)  # mutates surfaces in place
```

For higher-level ceiling↔floor helpers, see [geometry-builders-and-zoning.md](geometry-builders-and-zoning.md) for `link_horizontal_surfaces` and `detect_horizontal_adjacencies`.

## 2D polygon utilities

For computing footprint overlaps or differences (e.g. corner cut-outs):

```python
from idfkit import (
    polygon_area_2d,
    polygon_contains_2d,
    polygon_intersection_2d,
    polygon_difference_2d,
)
from idfkit.geometry import polygon_intersection_parts_2d

a = [(0, 0), (10, 0), (10, 5), (0, 5)]
b = [(5, 0), (15, 0), (15, 5), (5, 5)]
inner = [(1, 1), (4, 1), (4, 4), (1, 4)]

polygon_area_2d(a)  # 50.0
polygon_contains_2d(a, inner)  # True (every vertex of inner is inside a)
polygon_intersection_2d(a, b)  # overlapping rectangle
polygon_difference_2d(a, b)  # a minus b: [(0, 0), (5, 0), (5, 5), (0, 5)]

# A bar across a U's notch overlaps both arms: two pieces, so use the parts form.
u_shape = [(0, 0), (10, 0), (10, 10), (7, 10), (7, 3), (3, 3), (3, 10), (0, 10)]
bar = [(0, 5), (10, 5), (10, 8), (0, 8)]
polygon_intersection_parts_2d(u_shape, bar)  # two 3 x 3 squares, largest first
```

These take 2D `(x, y)` tuples (not `Vector3D`) because the typical use is on building footprints in plan view. `polygon_intersection_2d` accepts convex and concave outlines alike; when the overlap of two concave outlines falls apart into several pieces it raises `ValueError` (one ring cannot hold them) and `polygon_intersection_parts_2d` returns the pieces instead.

`polygon_difference_2d` returns one clean, counter-clockwise, simple polygon with no duplicate or coincident vertices, ready for `create_block`. The subtracted polygon may cross the outer boundary, sit flush with a corner, or extend outside it. A single ring cannot describe a result with a hole (the subtracted polygon strictly inside) or a result in several pieces, so `polygon_difference_2d` raises `ValueError` for those. Use `polygon_difference_parts_2d` from `idfkit.geometry` there. It subtracts any number of polygons and returns hole-free pieces, largest first, each one a valid EnergyPlus surface outline or `create_block` footprint. Building each piece with its own `create_block` call leaves the walls along the cuts as exterior walls; `create_courtyard_block` (in `idfkit.zoning`) builds the pieces as zones of one block so those walls are paired interior walls:

```python
from idfkit import footprint_rectangle
from idfkit.geometry import polygon_difference_parts_2d
from idfkit.zoning import create_courtyard_block

site = footprint_rectangle(105, 60)
courtyard = footprint_rectangle(40, 25, origin=(35, 20))  # strictly inside: leaves a hole
office = footprint_rectangle(33.3, 9.0)  # corner cut-out

# polygon_difference_2d(site, courtyard) raises ValueError: the result has a hole.
pieces = polygon_difference_parts_2d(site, courtyard, office)

# To build them, keep the pieces in one block so the cut walls become interior walls:
create_courtyard_block(doc, "Wing", site, [courtyard, office], floor_to_floor=3.5)
```

To cut a concave outline into triangles (for a mesh, or for area-weighted sampling), use `triangulate_2d` from `idfkit.geometry`. It returns index triples into the input, in the input's winding, and it handles keyhole outlines whose bridge vertices are doubled:

```python
from idfkit.geometry import triangulate_2d

l_shape = [(10, 5), (5, 5), (5, 10), (0, 10), (0, 0), (10, 0)]
triangles = triangulate_2d(l_shape)  # [(5, 0, 1), (1, 2, 3), (1, 3, 4), (1, 4, 5)]
total = sum(polygon_area_2d([l_shape[i] for i in tri]) for tri in triangles)  # 75.0
```

## Common mistakes

!!! failure "stitching a hole into one polygon with a slit"

    ```python
    # Joining the outer ring and the hole ring with a zero-width "bridge" edge
    # gives coincident vertices, so create_block makes degenerate surfaces and EnergyPlus fatals.
    slit = [*outer, outer[0], hole[0], *reversed(hole), hole[0]]
    create_block(doc, "Block", slit, floor_to_floor=3.5)
    ```

!!! success "split it into hole-free pieces in one block"

    ```python
    from idfkit.zoning import create_courtyard_block

    create_courtyard_block(doc, "Block", site, [courtyard], floor_to_floor=3.5)
    ```

!!! failure "manually summing vertex coordinates"

    ```python
    verts = surface._data.get("vertices", [])
    # ... bespoke area calculation, easy to get wrong on non-planar inputs
    ```

!!! success "`calculate_surface_area`"

    ```python
    calculate_surface_area(surface)
    ```

!!! failure "rotating only `Zone` objects"

    ```python
    for zone in doc["Zone"]:
        zone.direction_of_relative_north = 90.0
    # surfaces still have their original vertices; the geometry is now inconsistent.
    ```

!!! success "`rotate_building`"

    ```python
    rotate_building(doc, angle_deg=90.0)  # rotates all vertices and zone origins
    ```

!!! failure "passing a dict to `set_wwr`"

    ```python
    set_wwr(doc, wwr={"North": 0.3, "South": 0.5, "East": 0.4, "West": 0.4})  # TypeError
    ```

!!! success "call once per orientation"

    ```python
    for orientation, ratio in [("North", 0.3), ("South", 0.5), ("East", 0.4), ("West", 0.4)]:
        set_wwr(doc, wwr=ratio, orientation=orientation)
    ```

## Related

- [geometry-builders-and-zoning.md](geometry-builders-and-zoning.md) — building footprints and zoning.
- [visualization.md](visualization.md) — render the geometry to confirm what you just edited.
- [thermal-properties.md](thermal-properties.md) — combine geometry with material properties for whole-wall U-values.
- API docs: [py.idfkit.com/api/geometry/](https://py.idfkit.com/api/geometry/)
