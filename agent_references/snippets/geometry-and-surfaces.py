from __future__ import annotations

from idfkit import IDFDocument, IDFObject, Polygon3D, Vector3D

doc: IDFDocument = ...  # type: ignore[assignment]
surface: IDFObject = ...  # type: ignore[assignment]
other: Vector3D = ...  # type: ignore[assignment]
new_poly: Polygon3D = ...  # type: ignore[assignment]

# --8<-- [start:quickstart]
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
# --8<-- [end:quickstart]


# --8<-- [start:vector3d]
v = Vector3D(1.0, 0.0, 0.0)
v.x, v.y, v.z
v + Vector3D(0, 1, 0)  # vector addition
v - Vector3D(0, 1, 0)
v.dot(other)
v.cross(other)
v.length()
v.normalize()
v.rotate_z(angle_deg=45)  # rotate about Z (vertical), degrees
# --8<-- [end:vector3d]


# --8<-- [start:polygon3d]
poly = Polygon3D([Vector3D(0, 0, 0), Vector3D(10, 0, 0), Vector3D(10, 5, 0), Vector3D(0, 5, 0)])
poly.area  # 50.0
poly.centroid  # Vector3D
poly.normal  # outward normal as Vector3D
poly.azimuth  # 0-360, degrees clockwise from North
poly.tilt  # 0-180, degrees from horizontal
# --8<-- [end:polygon3d]


# --8<-- [start:surface-calculations]
from idfkit import (
    calculate_surface_area,
    calculate_surface_azimuth,
    calculate_surface_tilt,
)

surface = doc["BuildingSurface:Detailed"]["South Wall"]
calculate_surface_area(surface)  # m²
calculate_surface_azimuth(surface)  # 180 for a south wall (relative to North)
calculate_surface_tilt(surface)  # 90 for a vertical wall, 0 for a roof
# --8<-- [end:surface-calculations]


# --8<-- [start:surface-coords]
from idfkit.geometry import get_surface_coords, set_surface_coords

poly = get_surface_coords(surface)  # Polygon3D | None
set_surface_coords(surface, new_poly)  # writes vertices back, normal recomputed
# --8<-- [end:surface-coords]


# --8<-- [start:zone-calculations]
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
# --8<-- [end:zone-calculations]


# --8<-- [start:transforms]
from idfkit import translate_building, rotate_building, Vector3D

translate_building(doc, Vector3D(10.0, 5.0, 0.0))  # shift all vertices
rotate_building(doc, angle_deg=15.0)  # rotate about Z, anchor=origin
rotate_building(doc, angle_deg=15.0, anchor=Vector3D(50, 50, 0))
# --8<-- [end:transforms]


# --8<-- [start:wwr]
from idfkit import set_wwr

set_wwr(doc, wwr=0.4)  # all exterior walls
set_wwr(doc, wwr=0.4, orientation="South")  # only south walls
# Per-orientation ratios: call once per orientation.
for orientation, ratio in [("North", 0.3), ("South", 0.5), ("East", 0.4), ("West", 0.4)]:
    set_wwr(doc, wwr=ratio, orientation=orientation)
# --8<-- [end:wwr]


# --8<-- [start:intersect-match]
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
# --8<-- [end:intersect-match]


# --8<-- [start:polygon-2d]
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
# --8<-- [end:polygon-2d]


# --8<-- [start:polygon-difference-parts]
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
# --8<-- [end:polygon-difference-parts]


# --8<-- [start:triangulate-2d]
from idfkit.geometry import triangulate_2d

l_shape = [(10, 5), (5, 5), (5, 10), (0, 10), (0, 0), (10, 0)]
triangles = triangulate_2d(l_shape)  # [(5, 0, 1), (1, 2, 3), (1, 3, 4), (1, 4, 5)]
total = sum(polygon_area_2d([l_shape[i] for i in tri]) for tri in triangles)  # 75.0
# --8<-- [end:triangulate-2d]


# --8<-- [start:mistake-hole-good]
from idfkit.zoning import create_courtyard_block

create_courtyard_block(doc, "Block", site, [courtyard], floor_to_floor=3.5)
# --8<-- [end:mistake-hole-good]


# --8<-- [start:mistake-area-good]
calculate_surface_area(surface)
# --8<-- [end:mistake-area-good]


# --8<-- [start:mistake-rotate-good]
rotate_building(doc, angle_deg=90.0)  # rotates all vertices and zone origins
# --8<-- [end:mistake-rotate-good]


# --8<-- [start:mistake-wwr-good]
for orientation, ratio in [("North", 0.3), ("South", 0.5), ("East", 0.4), ("West", 0.4)]:
    set_wwr(doc, wwr=ratio, orientation=orientation)
# --8<-- [end:mistake-wwr-good]
