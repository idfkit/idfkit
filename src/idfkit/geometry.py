"""
Geometry utilities for IDF models.

Provides coordinate handling and transformations without geomeppy dependency.
"""

from __future__ import annotations

import logging
import math
import warnings
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import TYPE_CHECKING, Any, cast

from ._surface_types import VERTEX_SURFACE_TYPES as _VERTEX_SURFACE_TYPES
from ._zones import resolve_zone_name, warn_if_zones_placed

__all__ = [
    "Polygon2D",
    "Polygon3D",
    "Vector3D",
    "calculate_surface_area",
    "calculate_surface_azimuth",
    "calculate_surface_tilt",
    "calculate_zone_ceiling_area",
    "calculate_zone_floor_area",
    "calculate_zone_height",
    "calculate_zone_volume",
    "get_surface_coords",
    "get_zone_origin",
    "get_zone_rotation",
    "intersect_match",
    "is_convex_2d",
    "line_intersect_2d",
    "polygon_area_2d",
    "polygon_contains_2d",
    "polygon_difference_2d",
    "polygon_difference_parts_2d",
    "polygon_intersection_2d",
    "polygon_intersection_parts_2d",
    "rotate_building",
    "set_surface_coords",
    "set_wwr",
    "translate_building",
    "translate_to_world",
    "triangulate_2d",
]

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from .document import AnyIDFDocument
    from .objects import IDFObject

# Surface types that carry vertex geometry, as a public list. translate_building, rotate_building,
# scale_building and translate_to_world read the typed tuple in ``_surface_types`` instead, so
# changing this list does not change which types they move.
VERTEX_SURFACE_TYPES: list[str] = list(_VERTEX_SURFACE_TYPES)


@dataclass(frozen=True, slots=True)
class Vector3D:
    """
    Immutable 3D vector.

    Supports arithmetic operations (``+``, ``-``, ``*``, ``/``, unary ``-``)
    and common vector operations (dot product, cross product, normalization).

    Examples:
        >>> v = Vector3D(1.0, 2.0, 3.0)
        >>> v.x, v.y, v.z
        (1.0, 2.0, 3.0)

        Vectors support arithmetic:

        >>> Vector3D(1, 2, 3) + Vector3D(4, 5, 6)
        Vector3D(x=5, y=7, z=9)
        >>> Vector3D(3, 0, 0) * 2
        Vector3D(x=6, y=0, z=0)
        >>> -Vector3D(1, 0, 0)
        Vector3D(x=-1, y=0, z=0)
    """

    x: float
    y: float
    z: float

    def __add__(self, other: Vector3D) -> Vector3D:
        return Vector3D(self.x + other.x, self.y + other.y, self.z + other.z)

    def __sub__(self, other: Vector3D) -> Vector3D:
        return Vector3D(self.x - other.x, self.y - other.y, self.z - other.z)

    def __mul__(self, scalar: float) -> Vector3D:
        return Vector3D(self.x * scalar, self.y * scalar, self.z * scalar)

    def __rmul__(self, scalar: float) -> Vector3D:
        return self * scalar

    def __truediv__(self, scalar: float) -> Vector3D:
        return Vector3D(self.x / scalar, self.y / scalar, self.z / scalar)

    def __neg__(self) -> Vector3D:
        return Vector3D(-self.x, -self.y, -self.z)

    def dot(self, other: Vector3D) -> float:
        """Dot product.

        Examples:
            >>> Vector3D(1, 0, 0).dot(Vector3D(0, 1, 0))
            0
            >>> Vector3D(3.0, 0.0, 0.0).dot(Vector3D(4.0, 0.0, 0.0))
            12.0
        """
        return self.x * other.x + self.y * other.y + self.z * other.z

    def cross(self, other: Vector3D) -> Vector3D:
        """Cross product.

        Examples:
            >>> Vector3D(1, 0, 0).cross(Vector3D(0, 1, 0))
            Vector3D(x=0, y=0, z=1)
            >>> Vector3D(3, 0, 0).cross(Vector3D(0, 4, 0))
            Vector3D(x=0, y=0, z=12)
        """
        return Vector3D(
            self.y * other.z - self.z * other.y,
            self.z * other.x - self.x * other.z,
            self.x * other.y - self.y * other.x,
        )

    def length(self) -> float:
        """Vector magnitude.

        Examples:
            >>> Vector3D(3, 4, 0).length()
            5.0
            >>> Vector3D(1, 0, 0).length()
            1.0
        """
        return math.hypot(self.x, self.y, self.z)

    def normalize(self) -> Vector3D:
        """Return unit vector.

        Examples:
            >>> Vector3D(3, 0, 0).normalize()
            Vector3D(x=1.0, y=0.0, z=0.0)
            >>> Vector3D(0, 0, 5).normalize()
            Vector3D(x=0.0, y=0.0, z=1.0)
        """
        mag = self.length()
        if mag == 0:
            return Vector3D(0, 0, 0)
        return self / mag

    def rotate_z(self, angle_deg: float) -> Vector3D:
        """Rotate around Z axis by angle in degrees.

        Examples:
            >>> v = Vector3D(1, 0, 0).rotate_z(90)
            >>> round(v.x, 10), round(v.y, 10)
            (0.0, 1.0)
            >>> Vector3D(1, 0, 5).rotate_z(180)  # doctest: +SKIP
            Vector3D(x=-1.0, y=0.0, z=5.0)
        """
        angle_rad = math.radians(angle_deg)
        cos_a = math.cos(angle_rad)
        sin_a = math.sin(angle_rad)
        return Vector3D(
            self.x * cos_a - self.y * sin_a,
            self.x * sin_a + self.y * cos_a,
            self.z,
        )

    def as_tuple(self) -> tuple[float, float, float]:
        """Return as tuple.

        Examples:
            >>> Vector3D(1.0, 2.0, 3.0).as_tuple()
            (1.0, 2.0, 3.0)
            >>> Vector3D.origin().as_tuple()
            (0.0, 0.0, 0.0)
        """
        return (self.x, self.y, self.z)

    @classmethod
    def from_tuple(cls, t: Sequence[float]) -> Vector3D:
        """Create from tuple or list.

        Examples:
            >>> Vector3D.from_tuple((1.0, 2.0, 3.0))
            Vector3D(x=1.0, y=2.0, z=3.0)
            >>> Vector3D.from_tuple([0, 0, 0])
            Vector3D(x=0.0, y=0.0, z=0.0)
        """
        return cls(float(t[0]), float(t[1]), float(t[2]))

    @classmethod
    def origin(cls) -> Vector3D:
        """Return origin vector.

        Examples:
            >>> Vector3D.origin()
            Vector3D(x=0.0, y=0.0, z=0.0)
        """
        return cls(0.0, 0.0, 0.0)


@dataclass
class Polygon3D:
    """
    3D polygon defined by vertices.

    Computes geometric properties (area, normal, tilt, azimuth) and supports
    transformations (translate, rotate).

    Examples:
        A 5 m x 4 m ground-floor slab:

        >>> floor = Polygon3D([
        ...     Vector3D(0, 0, 0), Vector3D(5, 0, 0),
        ...     Vector3D(5, 4, 0), Vector3D(0, 4, 0),
        ... ])
        >>> floor.area
        20.0
        >>> floor.is_horizontal
        True

        A 10 m wide, 3 m high south-facing exterior wall:

        >>> south_wall = Polygon3D([
        ...     Vector3D(0, 0, 0), Vector3D(10, 0, 0),
        ...     Vector3D(10, 0, 3), Vector3D(0, 0, 3),
        ... ])
        >>> south_wall.area
        30.0
        >>> south_wall.tilt
        90.0
        >>> south_wall.azimuth
        180.0
    """

    vertices: list[Vector3D]

    @property
    def num_vertices(self) -> int:
        """Number of vertices.

        Examples:
            >>> Polygon3D([Vector3D(0,0,0), Vector3D(1,0,0), Vector3D(0,1,0)]).num_vertices
            3
        """
        return len(self.vertices)

    @property
    def normal(self) -> Vector3D:
        """Surface normal vector.

        Examples:
            >>> floor = Polygon3D([
            ...     Vector3D(0, 0, 0), Vector3D(1, 0, 0),
            ...     Vector3D(1, 1, 0), Vector3D(0, 1, 0),
            ... ])
            >>> floor.normal
            Vector3D(x=0.0, y=0.0, z=1.0)
        """
        if self.num_vertices < 3:
            return Vector3D(0, 0, 1)

        # Use Newell's method for robustness
        n = Vector3D(0, 0, 0)
        for i in range(self.num_vertices):
            v1 = self.vertices[i]
            v2 = self.vertices[(i + 1) % self.num_vertices]
            n = Vector3D(
                n.x + (v1.y - v2.y) * (v1.z + v2.z),
                n.y + (v1.z - v2.z) * (v1.x + v2.x),
                n.z + (v1.x - v2.x) * (v1.y + v2.y),
            )
        return n.normalize()

    @property
    def area(self) -> float:
        """Surface area using cross product method.

        Examples:
            A 5 m x 5 m floor slab:

            >>> Polygon3D([
            ...     Vector3D(0,0,0), Vector3D(5,0,0),
            ...     Vector3D(5,5,0), Vector3D(0,5,0),
            ... ]).area
            25.0
        """
        if self.num_vertices < 3:
            return 0.0

        # Triangulate and sum areas
        total = Vector3D(0, 0, 0)
        v0 = self.vertices[0]

        for i in range(1, self.num_vertices - 1):
            v1 = self.vertices[i]
            v2 = self.vertices[i + 1]
            edge1 = v1 - v0
            edge2 = v2 - v0
            cross = edge1.cross(edge2)
            total = total + cross

        return total.length() / 2.0

    @property
    def centroid(self) -> Vector3D:
        """Geometric center.

        Examples:
            >>> Polygon3D([
            ...     Vector3D(0,0,0), Vector3D(4,0,0),
            ...     Vector3D(4,4,0), Vector3D(0,4,0),
            ... ]).centroid
            Vector3D(x=2.0, y=2.0, z=0.0)
        """
        if not self.vertices:
            return Vector3D.origin()

        x = sum(v.x for v in self.vertices) / self.num_vertices
        y = sum(v.y for v in self.vertices) / self.num_vertices
        z = sum(v.z for v in self.vertices) / self.num_vertices
        return Vector3D(x, y, z)

    @property
    def tilt(self) -> float:
        """Surface tilt angle in degrees.

        0 = facing up (horizontal roof/ceiling), 90 = vertical wall,
        180 = facing down (horizontal floor).  Computed from the surface
        normal using the same convention as EnergyPlus / eppy.

        Examples:
            Flat roof (tilt 0 = facing up):

            >>> Polygon3D([
            ...     Vector3D(0,0,3), Vector3D(5,0,3),
            ...     Vector3D(5,5,3), Vector3D(0,5,3),
            ... ]).tilt
            0.0

            Exterior wall (tilt 90 = vertical):

            >>> Polygon3D([
            ...     Vector3D(0,0,0), Vector3D(10,0,0),
            ...     Vector3D(10,0,3), Vector3D(0,0,3),
            ... ]).tilt
            90.0
        """
        n = self.normal
        # Clamp to avoid floating-point issues with acos
        clamped = max(-1.0, min(1.0, n.z))
        return math.degrees(math.acos(clamped))

    @property
    def azimuth(self) -> float:
        """Surface azimuth in degrees (0=north, 90=east, 180=south, 270=west).

        Uses the same convention as EnergyPlus / eppy: the angle of the
        outward normal projected onto the horizontal plane, measured
        clockwise from north (+Y axis).

        The normal is taken from a counter-clockwise ring in the polygon's
        own axes; no north axis, zone rotation or clockwise vertex entry is
        applied. See [get_scene][idfkit.scene.get_scene] for world-frame
        polygons.

        Returns 0.0 for perfectly horizontal surfaces (tilt 0 or 180).

        Examples:
            South-facing wall (normal points toward -Y):

            >>> Polygon3D([
            ...     Vector3D(0,0,0), Vector3D(10,0,0),
            ...     Vector3D(10,0,3), Vector3D(0,0,3),
            ... ]).azimuth
            180.0

            Horizontal surface has azimuth 0:

            >>> Polygon3D([
            ...     Vector3D(0,0,0), Vector3D(1,0,0),
            ...     Vector3D(1,1,0), Vector3D(0,1,0),
            ... ]).azimuth
            0.0
        """
        n = self.normal
        # For horizontal surfaces the azimuth is undefined
        if abs(n.x) < 1e-10 and abs(n.y) < 1e-10:
            return 0.0
        # atan2(x, y) gives the angle from +Y axis toward +X axis,
        # which is clockwise from north -- exactly the convention we need.
        angle = math.degrees(math.atan2(n.x, n.y))
        if angle < 0:
            angle += 360.0
        return angle

    @property
    def is_horizontal(self) -> bool:
        """Check if polygon is horizontal (floor/ceiling).

        Examples:
            >>> Polygon3D([
            ...     Vector3D(0,0,0), Vector3D(1,0,0),
            ...     Vector3D(1,1,0), Vector3D(0,1,0),
            ... ]).is_horizontal
            True
            >>> Polygon3D([
            ...     Vector3D(0,0,0), Vector3D(1,0,0),
            ...     Vector3D(1,0,1), Vector3D(0,0,1),
            ... ]).is_horizontal
            False
        """
        n = self.normal
        return abs(n.z) > 0.99

    @property
    def is_vertical(self) -> bool:
        """Check if polygon is vertical (wall).

        Examples:
            >>> Polygon3D([
            ...     Vector3D(0,0,0), Vector3D(1,0,0),
            ...     Vector3D(1,0,1), Vector3D(0,0,1),
            ... ]).is_vertical
            True
            >>> Polygon3D([
            ...     Vector3D(0,0,0), Vector3D(1,0,0),
            ...     Vector3D(1,1,0), Vector3D(0,1,0),
            ... ]).is_vertical
            False
        """
        n = self.normal
        return abs(n.z) < 0.01

    def translate(self, offset: Vector3D) -> Polygon3D:
        """Return translated polygon.

        Examples:
            >>> tri = Polygon3D([Vector3D(0,0,0), Vector3D(1,0,0), Vector3D(0,1,0)])
            >>> moved = tri.translate(Vector3D(10, 20, 0))
            >>> moved.centroid
            Vector3D(x=10.333333333333334, y=20.333333333333332, z=0.0)
        """
        return Polygon3D([v + offset for v in self.vertices])

    def rotate_z(self, angle_deg: float, anchor: Vector3D | None = None) -> Polygon3D:
        """Rotate around Z axis."""
        if anchor is None:
            anchor = self.centroid

        rotated: list[Vector3D] = []
        for v in self.vertices:
            # Translate to anchor, rotate, translate back
            relative = v - anchor
            rotated_rel = relative.rotate_z(angle_deg)
            rotated.append(rotated_rel + anchor)

        return Polygon3D(rotated)

    def as_tuple_list(self) -> list[tuple[float, float, float]]:
        """Return vertices as list of tuples.

        Examples:
            >>> tri = Polygon3D([Vector3D(0,0,0), Vector3D(1,0,0), Vector3D(0,1,0)])
            >>> tri.as_tuple_list()
            [(0, 0, 0), (1, 0, 0), (0, 1, 0)]
        """
        return [v.as_tuple() for v in self.vertices]

    @classmethod
    def from_tuples(cls, coords: Sequence[Sequence[float]]) -> Polygon3D:
        """Create from sequence of coordinate tuples.

        Examples:
            >>> poly = Polygon3D.from_tuples([(0,0,0), (5,0,0), (5,5,0), (0,5,0)])
            >>> poly.area
            25.0
            >>> poly.num_vertices
            4
        """
        return cls([Vector3D.from_tuple(c) for c in coords])


def get_surface_coords(surface: IDFObject) -> Polygon3D | None:
    """
    Extract coordinates from a surface object.

    Reads from the canonical wrapper array (``surface.data["vertices"]``)
    for extensible types like ``BuildingSurface:Detailed``, and falls back
    to fixed flat ``vertex_N_x_coordinate`` fields for surface types whose
    vertex count is fixed in the schema (e.g. ``FenestrationSurface:Detailed``).

    Examples:
        Extract geometry from a 10 m x 3 m south-facing exterior wall:

        >>> from idfkit import new_document
        >>> model = new_document()
        >>> wall = model.add("BuildingSurface:Detailed", "South_Wall",
        ...     surface_type="Wall", construction_name="", zone_name="",
        ...     outside_boundary_condition="Outdoors",
        ...     sun_exposure="SunExposed", wind_exposure="WindExposed",
        ...     number_of_vertices=4,
        ...     vertices=[
        ...         {"vertex_x_coordinate": 0, "vertex_y_coordinate": 0, "vertex_z_coordinate": 3},
        ...         {"vertex_x_coordinate": 0, "vertex_y_coordinate": 0, "vertex_z_coordinate": 0},
        ...         {"vertex_x_coordinate": 10, "vertex_y_coordinate": 0, "vertex_z_coordinate": 0},
        ...         {"vertex_x_coordinate": 10, "vertex_y_coordinate": 0, "vertex_z_coordinate": 3},
        ...     ],
        ...     validate=False)
        >>> poly = get_surface_coords(wall)
        >>> poly.area
        30.0
        >>> poly.azimuth
        180.0
    """
    vertices = _get_vertices(surface)
    if len(vertices) < 3:
        return None
    return Polygon3D(vertices)


def _get_vertices(surface: IDFObject) -> list[Vector3D]:
    """Extract vertices from a surface, supporting both surface flavours.

    - Extensible types (``BuildingSurface:Detailed``,
      ``Shading:Site:Detailed``, …) store vertices canonically under the
      ``vertices`` wrapper key.
    - Non-extensible types with fixed vertex counts
      (``FenestrationSurface:Detailed`` and friends) store vertices as
      flat ``vertex_N_x_coordinate`` fields per the schema's fixed
      ``legacy_idd.fields`` ordering.
    """
    vertices: list[Vector3D] = []
    items_raw: Any = surface.data.get("vertices")
    if isinstance(items_raw, list):
        for item in cast("list[dict[str, Any]]", items_raw):
            x = item.get("vertex_x_coordinate")
            y = item.get("vertex_y_coordinate")
            z = item.get("vertex_z_coordinate")
            if x is None or y is None or z is None or x == "" or y == "" or z == "":
                continue
            vertices.append(Vector3D(float(x), float(y), float(z)))
        return vertices

    # Fixed flat-field surfaces (e.g. FenestrationSurface:Detailed).
    i = 1
    while True:
        x = surface.data.get(f"vertex_{i}_x_coordinate")
        y = surface.data.get(f"vertex_{i}_y_coordinate")
        z = surface.data.get(f"vertex_{i}_z_coordinate")
        if x is None or y is None or z is None or x == "" or y == "" or z == "":
            break
        vertices.append(Vector3D(float(x), float(y), float(z)))
        i += 1
    return vertices


def set_surface_coords(surface: IDFObject, polygon: Polygon3D) -> None:
    """
    Set coordinates on a surface object.

    Updates vertex fields and number_of_vertices.

    Examples:
        Shorten a wall from 10 m to 5 m by replacing its vertices:

        >>> from idfkit import new_document
        >>> model = new_document()
        >>> wall = model.add("BuildingSurface:Detailed", "South_Wall",
        ...     surface_type="Wall", construction_name="", zone_name="",
        ...     outside_boundary_condition="Outdoors",
        ...     sun_exposure="SunExposed", wind_exposure="WindExposed",
        ...     number_of_vertices=4,
        ...     vertices=[
        ...         {"vertex_x_coordinate": 0, "vertex_y_coordinate": 0, "vertex_z_coordinate": 3},
        ...         {"vertex_x_coordinate": 0, "vertex_y_coordinate": 0, "vertex_z_coordinate": 0},
        ...         {"vertex_x_coordinate": 10, "vertex_y_coordinate": 0, "vertex_z_coordinate": 0},
        ...         {"vertex_x_coordinate": 10, "vertex_y_coordinate": 0, "vertex_z_coordinate": 3},
        ...     ],
        ...     validate=False)
        >>> shorter = Polygon3D.from_tuples([(0,0,0),(5,0,0),(5,0,3),(0,0,3)])
        >>> set_surface_coords(wall, shorter)
        >>> get_surface_coords(wall).area
        15.0
    """
    # Set number of vertices
    surface.number_of_vertices = len(polygon.vertices)

    # Extensible surface types (BuildingSurface:Detailed etc.) use the
    # canonical wrapper. Fixed-vertex types (FenestrationSurface:Detailed)
    # use flat ``vertex_N_x_coordinate`` fields per the schema's fixed
    # legacy_idd ordering.
    doc = surface._document  # pyright: ignore[reportPrivateUsage]
    pc = doc.schema.get_parsing_cache(surface.obj_type) if doc and doc.schema else None
    if pc and pc.ext_wrapper_key == "vertices":
        surface.data["vertices"] = [
            {
                "vertex_x_coordinate": vertex.x,
                "vertex_y_coordinate": vertex.y,
                "vertex_z_coordinate": vertex.z,
            }
            for vertex in polygon.vertices
        ]
    else:
        # Fixed flat-field surface — write vertex_N_x/y/z_coordinate.
        # Clear any stale vertex flat keys so removed vertices vanish.
        for key in [k for k in surface.data if k.startswith("vertex_") and k != "vertices"]:
            del surface.data[key]
        for i, v in enumerate(polygon.vertices, 1):
            surface.data[f"vertex_{i}_x_coordinate"] = v.x
            surface.data[f"vertex_{i}_y_coordinate"] = v.y
            surface.data[f"vertex_{i}_z_coordinate"] = v.z
    surface._bump_version()  # pyright: ignore[reportPrivateUsage]


def get_zone_origin(zone: IDFObject) -> Vector3D:
    """Get the origin point of a zone.

    Examples:
        A second-floor zone offset 3.5 m above ground:

        >>> from idfkit import new_document
        >>> model = new_document()
        >>> zone = model.add("Zone", "Floor2_Office",
        ...     x_origin=10.0, y_origin=20.0, z_origin=3.5)
        >>> get_zone_origin(zone)
        Vector3D(x=10.0, y=20.0, z=3.5)
    """
    x = getattr(zone, "x_origin", 0) or 0
    y = getattr(zone, "y_origin", 0) or 0
    z = getattr(zone, "z_origin", 0) or 0
    return Vector3D(float(x), float(y), float(z))


def get_zone_rotation(zone: IDFObject) -> float:
    """Get the rotation angle of a zone in degrees.

    Examples:
        A zone rotated 45 degrees from true north (common for
        buildings aligned to a street grid):

        >>> from idfkit import new_document
        >>> model = new_document()
        >>> zone = model.add("Zone", "Corner_Office",
        ...     direction_of_relative_north=45.0)
        >>> get_zone_rotation(zone)
        45.0
    """
    angle = getattr(zone, "direction_of_relative_north", 0)
    return float(angle) if angle else 0.0


def translate_to_world(doc: AnyIDFDocument) -> None:
    """Rewrite every detailed surface's vertices into the frame the engine computes, in place.

    This is the mutating counterpart of [get_scene][idfkit.scene.get_scene], and it is that function
    that does the work: the polygons written back here are the ones the scene resolved, so the two
    cannot drift apart. The document, and not a copy, is what changes, which is what this function
    is for.

    BEHAVIOUR CHANGE, WITH THE MEASUREMENT THAT PROMPTED IT

    Until idfkit 1.0.0-rc.6 this function resolved coordinates by a rule that disagreed with
    EnergyPlus. Against the engine's own ``Output:Surfaces:List`` vertex report over seventeen of the
    shipped example models and five hundred and thirty-two surfaces, the old rule agreed with the
    engine on **five of the seventeen models**, worst case **201.98 m** of displacement. The rule it
    now applies agrees on **seventeen of seventeen**, worst case **0.0045 m**, against a report that
    prints two decimals. Three defects account for the difference:

    1. It rotated each surface by ``Building.north_axis`` inside its own zone frame, about the
       polygon's centroid. The engine turns the resolved building as one body about the world
       origin, and in the opposite sense: the north axis is measured clockwise from true north. Each
       surface therefore came out correctly oriented with its zone in the wrong place, a drawing that
       passes an eyeball test at up to 201.98 m of error.
    2. It translated by the zone origin without rotating that origin by the building axis first, so
       the two clauses composed in the wrong order.
    3. It collected a zone's surfaces with ``get_referencing(zone_name)``, which fenestration never
       matches: a window names its parent wall and not the zone, so no window was ever moved.

    The same defects measured on the corpus's own fixture set, which is what
    ``checks/geometry-vertices`` in ``idfkit-conformance`` now runs this function against: the old
    rule failed **60 of the 234 surfaces** over four of the seven fixtures, worst case **40.00 m**,
    and left a fifth unreadable by declaring the world system while leaving clockwise entry in
    place. The corrected rule fails none of them.

    Two further differences follow from the corrected rule rather than from a defect. A model
    declaring ``World`` is no longer returned from untouched: the building north axis applies to such
    a model too, and only the zone origin and the zone's relative north are conditional on the
    relative system. And a model declaring clockwise vertex entry has its rings reversed, the first
    vertex held in place, with ``GlobalGeometryRules`` restated as counter-clockwise, so that the
    right-hand rule gives the outward normal in the result.

    WHAT IT DOES NOT TOUCH, WHICH MATTERS FOR A MIXED MODEL

    Only the five detailed vertex types are read: ``BuildingSurface:Detailed``,
    ``FenestrationSurface:Detailed`` and the three detailed shading forms. The simplified surface
    family (``Wall:Exterior``, ``Window``, ``Roof`` and their siblings) and
    ``Daylighting:ReferencePoint`` state their geometry against the zone origin under their own
    coordinate-system fields, which this function does not read and cannot transform. Zeroing
    ``Building.north_axis`` at the end therefore leaves such objects unrotated in a document that no
    longer declares the rotation. A model holding both families is outside what this function can
    make consistent; [get_scene][idfkit.scene.get_scene] reports the types it did not attempt
    instead of editing the document, and is the better tool there.

    An object the scene could not place is not rewritten either, for the same reason and with the
    same consequence: its vertices stay as the author wrote them while the declarations they were
    written against are restated underneath it. Each one is logged at warning level, and
    [get_scene][idfkit.scene.get_scene] names them with a reason in ``Scene.unresolved``.

    Args:
        doc: the document to rewrite. Every surface the scene resolved has its vertices replaced,
            and the declarations those vertices were resolved against are restated so that reading
            the result back applies nothing a second time.

    Examples:
        A zone at (10, 20, 0) with one wall authored at the zone's own origin:

        >>> from idfkit import new_document
        >>> model = new_document(version=(24, 1, 0))
        >>> rules = model["GlobalGeometryRules"].first()
        >>> rules.coordinate_system = "Relative"
        >>> zone = model.add("Zone", "Office", x_origin=10.0, y_origin=20.0, z_origin=0.0)
        >>> wall = model.add("BuildingSurface:Detailed", "OfficeWall",
        ...     surface_type="Wall", zone_name="Office",
        ...     outside_boundary_condition="Outdoors", number_of_vertices=3,
        ...     vertices=[
        ...         {"vertex_x_coordinate": 0, "vertex_y_coordinate": 0, "vertex_z_coordinate": 3},
        ...         {"vertex_x_coordinate": 0, "vertex_y_coordinate": 0, "vertex_z_coordinate": 0},
        ...         {"vertex_x_coordinate": 5, "vertex_y_coordinate": 0, "vertex_z_coordinate": 0},
        ...     ],
        ...     validate=False)
        >>> translate_to_world(model)
        >>> get_surface_coords(wall).vertices[0]
        Vector3D(x=10.0, y=20.0, z=3.0)
        >>> rules.coordinate_system
        'World'
    """
    from .scene import get_scene

    scene = get_scene(doc)

    # Address a surface by its type and name together. A name is unique within a type and not
    # across them, and the scene reports both, so this is the pairing that finds the object the
    # scene resolved rather than one that happens to share its name.
    objects: dict[tuple[str, str], IDFObject] = {}
    for object_type in _VERTEX_SURFACE_TYPES:
        if object_type not in doc:
            continue
        for obj in doc[object_type]:
            objects[(object_type, obj.name.upper())] = obj

    for resolved in scene.surfaces:
        obj = objects.get((resolved.object_type, resolved.name.upper()))
        if obj is not None:
            set_surface_coords(obj, resolved.polygon)

    # An object the scene could not place keeps the vertices the author wrote, while the
    # declarations those vertices were written against are restated underneath it. It is therefore
    # read afterwards in a frame it was never stated in. This function cannot resolve what the scene
    # could not, but the rewritten document records nothing about the omission, so the omission is
    # reported here. ``get_scene`` reports the same objects with a reason and edits nothing.
    if scene.unresolved:
        logger.warning(
            "translate_to_world left %d object(s) in the frame they were authored in, because the "
            "scene could not place them: %s",
            len(scene.unresolved),
            ", ".join(f"{item.object_type} {item.name} ({item.reason})" for item in scene.unresolved),
        )

    _restate_resolved_declarations(
        doc, was_relative=scene.applied.is_relative, was_clockwise=scene.applied.is_clockwise
    )


def _restate_resolved_declarations(doc: AnyIDFDocument, *, was_relative: bool, was_clockwise: bool) -> None:
    """Rewrite what the vertices were resolved against, so that a reread applies nothing again.

    The zone fields are cleared only when they were applied. Under the world system they were not,
    and they still govern the simplified surface family and the daylighting reference points, which
    read the zone origin under their own coordinate-system fields.
    """
    if was_relative:
        for zone in doc["Zone"]:
            zone.x_origin = 0.0
            zone.y_origin = 0.0
            zone.z_origin = 0.0
            zone.direction_of_relative_north = 0.0

    building = doc["Building"].first()
    if building is not None:
        building.north_axis = 0.0

    rules = doc["GlobalGeometryRules"].first()
    if rules is None:
        return
    rules.coordinate_system = "World"
    if was_clockwise:
        rules.vertex_entry_direction = "Counterclockwise"


def calculate_surface_area(surface: IDFObject) -> float:
    """Calculate the area of a surface in m².

    Examples:
        Area of a 10 m wide, 3 m high exterior wall:

        >>> from idfkit import new_document
        >>> model = new_document()
        >>> wall = model.add("BuildingSurface:Detailed", "South_Wall",
        ...     surface_type="Wall", construction_name="", zone_name="",
        ...     outside_boundary_condition="Outdoors",
        ...     sun_exposure="SunExposed", wind_exposure="WindExposed",
        ...     number_of_vertices=4,
        ...     vertices=[
        ...         {"vertex_x_coordinate": 0, "vertex_y_coordinate": 0, "vertex_z_coordinate": 3},
        ...         {"vertex_x_coordinate": 0, "vertex_y_coordinate": 0, "vertex_z_coordinate": 0},
        ...         {"vertex_x_coordinate": 10, "vertex_y_coordinate": 0, "vertex_z_coordinate": 0},
        ...         {"vertex_x_coordinate": 10, "vertex_y_coordinate": 0, "vertex_z_coordinate": 3},
        ...     ],
        ...     validate=False)
        >>> calculate_surface_area(wall)
        30.0
    """
    coords = get_surface_coords(surface)
    return coords.area if coords else 0.0


def calculate_surface_tilt(surface: IDFObject) -> float:
    """Calculate the tilt of a surface in degrees (eppy compatibility).

    0 = facing up (roof), 90 = vertical (wall), 180 = facing down (floor).

    The tilt assumes a counter-clockwise ring: under a ``Clockwise``
    ``GlobalGeometryRules`` vertex entry direction a roof reads 180 and a
    floor 0. [get_scene][idfkit.scene.get_scene] resolves the winding.

    Examples:
        Verify that an exterior wall is vertical:

        >>> from idfkit import new_document
        >>> model = new_document()
        >>> wall = model.add("BuildingSurface:Detailed", "South_Wall",
        ...     surface_type="Wall", construction_name="", zone_name="",
        ...     outside_boundary_condition="Outdoors",
        ...     sun_exposure="SunExposed", wind_exposure="WindExposed",
        ...     number_of_vertices=4,
        ...     vertices=[
        ...         {"vertex_x_coordinate": 0, "vertex_y_coordinate": 0, "vertex_z_coordinate": 3},
        ...         {"vertex_x_coordinate": 0, "vertex_y_coordinate": 0, "vertex_z_coordinate": 0},
        ...         {"vertex_x_coordinate": 10, "vertex_y_coordinate": 0, "vertex_z_coordinate": 0},
        ...         {"vertex_x_coordinate": 10, "vertex_y_coordinate": 0, "vertex_z_coordinate": 3},
        ...     ],
        ...     validate=False)
        >>> calculate_surface_tilt(wall)
        90.0
    """
    coords = get_surface_coords(surface)
    return coords.tilt if coords else 0.0


def calculate_surface_azimuth(surface: IDFObject) -> float:
    """Calculate the azimuth of a surface in degrees (eppy compatibility).

    0 = north, 90 = east, 180 = south, 270 = west.  Useful for
    identifying solar exposure for glazing and shading studies.

    !!! warning "Model frame, not true orientation"
        The azimuth is read from the vertices as entered, assuming a
        counter-clockwise ring in the model's own axes (+Y = north). It does
        not apply ``Building.north_axis``, a zone's ``Direction of Relative
        North`` or a ``Clockwise`` ``GlobalGeometryRules`` vertex entry
        direction (which reverses it by 180°). For the direction a surface
        faces in the world, read ``polygon.azimuth`` of its
        [ResolvedSurface][idfkit.scene.ResolvedSurface] in
        [get_scene][idfkit.scene.get_scene]``(doc)``.

    Examples:
        Confirm a wall faces south (azimuth 180):

        >>> from idfkit import new_document
        >>> model = new_document()
        >>> wall = model.add("BuildingSurface:Detailed", "SouthWall",
        ...     surface_type="Wall", construction_name="", zone_name="",
        ...     outside_boundary_condition="Outdoors",
        ...     sun_exposure="SunExposed", wind_exposure="WindExposed",
        ...     number_of_vertices=4,
        ...     vertices=[
        ...         {"vertex_x_coordinate": 0, "vertex_y_coordinate": 0, "vertex_z_coordinate": 3},
        ...         {"vertex_x_coordinate": 0, "vertex_y_coordinate": 0, "vertex_z_coordinate": 0},
        ...         {"vertex_x_coordinate": 10, "vertex_y_coordinate": 0, "vertex_z_coordinate": 0},
        ...         {"vertex_x_coordinate": 10, "vertex_y_coordinate": 0, "vertex_z_coordinate": 3},
        ...     ],
        ...     validate=False)
        >>> calculate_surface_azimuth(wall)
        180.0
    """
    coords = get_surface_coords(surface)
    return coords.azimuth if coords else 0.0


#: Detailed (vertex) surface types that bound a zone, with the surface type each implies; ``None``
#: means the object states its own ``surface_type``.
_ZONE_SURFACE_TYPES: dict[str, str | None] = {
    "BuildingSurface:Detailed": None,
    "Wall:Detailed": "wall",
    "Floor:Detailed": "floor",
    "RoofCeiling:Detailed": "roof",
}

#: Simplified surface types, which state a length and width instead of vertices and so cannot be
#: measured here.
_SIMPLE_ZONE_SURFACE_TYPES = (
    "Wall:Exterior",
    "Wall:Adiabatic",
    "Wall:Interzone",
    "Wall:Underground",
    "Roof",
    "Ceiling:Adiabatic",
    "Ceiling:Interzone",
    "Floor:Adiabatic",
    "Floor:Interzone",
    "Floor:GroundContact",
)


def _zone_surfaces(doc: AnyIDFDocument, zone: str | IDFObject, *, caller: str = "") -> list[IDFObject]:
    """Return the detailed surfaces of *zone*, refusing an unknown zone.

    Reads ``BuildingSurface:Detailed``, ``Wall:Detailed``, ``Floor:Detailed`` and
    ``RoofCeiling:Detailed``. Simplified surfaces of the zone carry no vertices; they are skipped
    with a ``UserWarning`` naming *caller*.
    """
    key = resolve_zone_name(doc, zone).upper()
    found: list[IDFObject] = []
    for object_type in _ZONE_SURFACE_TYPES:
        if object_type not in doc:
            continue
        found.extend(s for s in doc.get_collection(object_type) if (getattr(s, "zone_name", None) or "").upper() == key)
    skipped: dict[str, int] = {}
    for object_type in _SIMPLE_ZONE_SURFACE_TYPES:
        if object_type not in doc:
            continue
        count = sum(1 for s in doc.get_collection(object_type) if (getattr(s, "zone_name", None) or "").upper() == key)
        if count:
            skipped[object_type] = count
    if skipped:
        listed = ", ".join(f"{n} {t}" for t, n in skipped.items())
        warnings.warn(
            f"{caller or 'zone geometry'}: zone {resolve_zone_name(doc, zone)!r} has simplified surfaces without "
            f"vertices ({listed}); they were not counted",
            UserWarning,
            stacklevel=3,
        )
    return found


def _surface_kind(surface: IDFObject) -> str:
    """The surface's type, lower case: its ``surface_type`` field, or the one its object type implies."""
    implied = _ZONE_SURFACE_TYPES.get(surface.obj_type)
    if implied is not None:
        return implied
    return (getattr(surface, "surface_type", None) or "").lower()


def calculate_zone_floor_area(doc: AnyIDFDocument, zone_name: str | IDFObject) -> float:
    """Calculate the total floor area of a zone.

    Sums the area of the zone's floors: ``BuildingSurface:Detailed``
    objects whose ``surface_type`` is ``"Floor"``, and ``Floor:Detailed``
    objects.  Simplified surfaces (``Floor:Adiabatic`` and the like) have
    no vertices and are skipped with a ``UserWarning``.

    Args:
        doc: The document holding the zone.
        zone_name: The zone's name (matched case-insensitively) or the ``Zone`` object.

    Raises:
        ObjectNotFoundError: If *doc* has no ``Zone`` of that name (a ``KeyError`` that
            suggests the closest zone names), rather than a silent ``0.0``.
        TypeError: If *zone_name* is an object of another type than ``Zone``.

    Examples:
        Calculate the floor area of a 5 m x 4 m office:

        >>> from idfkit import new_document
        >>> model = new_document()
        >>> model.add("Zone", "Office")  # doctest: +ELLIPSIS
        Zone('Office')
        >>> model.add("BuildingSurface:Detailed", "Office_Floor",
        ...     surface_type="Floor", construction_name="", zone_name="Office",
        ...     outside_boundary_condition="Ground",
        ...     number_of_vertices=4,
        ...     vertices=[
        ...         {"vertex_x_coordinate": 0, "vertex_y_coordinate": 0, "vertex_z_coordinate": 0},
        ...         {"vertex_x_coordinate": 5, "vertex_y_coordinate": 0, "vertex_z_coordinate": 0},
        ...         {"vertex_x_coordinate": 5, "vertex_y_coordinate": 4, "vertex_z_coordinate": 0},
        ...         {"vertex_x_coordinate": 0, "vertex_y_coordinate": 4, "vertex_z_coordinate": 0},
        ...     ],
        ...     validate=False)  # doctest: +ELLIPSIS
        BuildingSurface:Detailed('Office_Floor')
        >>> calculate_zone_floor_area(model, "Office")
        20.0
    """
    return _floor_area(_zone_surfaces(doc, zone_name, caller="calculate_zone_floor_area"))


def _floor_area(surfaces: Sequence[IDFObject]) -> float:
    return sum(calculate_surface_area(s) for s in surfaces if _surface_kind(s) == "floor")


def calculate_zone_ceiling_area(doc: AnyIDFDocument, zone_name: str | IDFObject) -> float:
    """Calculate the total ceiling/roof area of a zone (eppy compatibility).

    Sums the area of all surfaces whose ``surface_type`` is ``"Ceiling"``
    or ``"Roof"`` in the given zone, ``RoofCeiling:Detailed`` included.

    Args:
        doc: The document holding the zone.
        zone_name: The zone's name (matched case-insensitively) or the ``Zone`` object.

    Raises:
        ObjectNotFoundError: If *doc* has no ``Zone`` of that name (a ``KeyError`` that
            suggests the closest zone names), rather than a silent ``0.0``.
        TypeError: If *zone_name* is an object of another type than ``Zone``.

    Examples:
        Calculate the ceiling area of a 5 m x 4 m office at z=3 m:

        >>> from idfkit import new_document
        >>> model = new_document()
        >>> model.add("Zone", "Office")  # doctest: +ELLIPSIS
        Zone('Office')
        >>> model.add("BuildingSurface:Detailed", "Office_Ceiling",
        ...     surface_type="Ceiling", construction_name="", zone_name="Office",
        ...     outside_boundary_condition="Outdoors",
        ...     number_of_vertices=4,
        ...     vertices=[
        ...         {"vertex_x_coordinate": 0, "vertex_y_coordinate": 0, "vertex_z_coordinate": 3},
        ...         {"vertex_x_coordinate": 0, "vertex_y_coordinate": 4, "vertex_z_coordinate": 3},
        ...         {"vertex_x_coordinate": 5, "vertex_y_coordinate": 4, "vertex_z_coordinate": 3},
        ...         {"vertex_x_coordinate": 5, "vertex_y_coordinate": 0, "vertex_z_coordinate": 3},
        ...     ],
        ...     validate=False)  # doctest: +ELLIPSIS
        BuildingSurface:Detailed('Office_Ceiling')
        >>> calculate_zone_ceiling_area(model, "Office")
        20.0
    """
    return sum(
        calculate_surface_area(s)
        for s in _zone_surfaces(doc, zone_name, caller="calculate_zone_ceiling_area")
        if _surface_kind(s) in ("ceiling", "roof")
    )


def calculate_zone_height(doc: AnyIDFDocument, zone_name: str | IDFObject) -> float:
    """Calculate the height of a zone from its surfaces.

    Returns the difference between the maximum and minimum Z coordinates
    across all surfaces belonging to the zone.

    Args:
        doc: The document holding the zone.
        zone_name: The zone's name (matched case-insensitively) or the ``Zone`` object.

    Raises:
        ObjectNotFoundError: If *doc* has no ``Zone`` of that name (a ``KeyError`` that
            suggests the closest zone names), rather than a silent ``0.0``.
        TypeError: If *zone_name* is an object of another type than ``Zone``.

    Examples:
        Determine the floor-to-ceiling height of a 3 m tall office:

        >>> from idfkit import new_document
        >>> model = new_document()
        >>> model.add("Zone", "Office")  # doctest: +ELLIPSIS
        Zone('Office')
        >>> model.add("BuildingSurface:Detailed", "South_Wall",
        ...     surface_type="Wall", construction_name="", zone_name="Office",
        ...     outside_boundary_condition="Outdoors",
        ...     sun_exposure="SunExposed", wind_exposure="WindExposed",
        ...     number_of_vertices=4,
        ...     vertices=[
        ...         {"vertex_x_coordinate": 0, "vertex_y_coordinate": 0, "vertex_z_coordinate": 3},
        ...         {"vertex_x_coordinate": 0, "vertex_y_coordinate": 0, "vertex_z_coordinate": 0},
        ...         {"vertex_x_coordinate": 5, "vertex_y_coordinate": 0, "vertex_z_coordinate": 0},
        ...         {"vertex_x_coordinate": 5, "vertex_y_coordinate": 0, "vertex_z_coordinate": 3},
        ...     ],
        ...     validate=False)  # doctest: +ELLIPSIS
        BuildingSurface:Detailed('South_Wall')
        >>> calculate_zone_height(model, "Office")
        3.0
    """
    return _height(_zone_surfaces(doc, zone_name, caller="calculate_zone_height"))


def _height(surfaces: Sequence[IDFObject]) -> float:
    zs = [v.z for s in surfaces if (coords := get_surface_coords(s)) is not None for v in coords.vertices]
    return max(zs) - min(zs) if zs else 0.0


def translate_building(doc: AnyIDFDocument, offset: Vector3D) -> None:
    """Translate all building surfaces by the given offset vector.

    Modifies the document in-place, shifting every surface's vertices
    by *offset*.

    !!! note
        Only vertex coordinates are modified.  ``Zone`` origin fields
        and the ``Building`` object are **not** updated.  Use
        [translate_to_world][idfkit.geometry.translate_to_world] if you need to collapse zone-relative
        coordinates into world coordinates.

    Examples:
        Reposition a building on its site (e.g., from local to
        geo-referenced coordinates):

        >>> from idfkit import new_document
        >>> model = new_document()
        >>> wall = model.add("BuildingSurface:Detailed", "South_Wall",
        ...     surface_type="Wall", construction_name="", zone_name="",
        ...     outside_boundary_condition="Outdoors",
        ...     sun_exposure="SunExposed", wind_exposure="WindExposed",
        ...     number_of_vertices=4,
        ...     vertices=[
        ...         {"vertex_x_coordinate": 0, "vertex_y_coordinate": 0, "vertex_z_coordinate": 3},
        ...         {"vertex_x_coordinate": 0, "vertex_y_coordinate": 0, "vertex_z_coordinate": 0},
        ...         {"vertex_x_coordinate": 10, "vertex_y_coordinate": 0, "vertex_z_coordinate": 0},
        ...         {"vertex_x_coordinate": 10, "vertex_y_coordinate": 0, "vertex_z_coordinate": 3},
        ...     ],
        ...     validate=False)
        >>> translate_building(model, Vector3D(100, 200, 0))
        >>> wall.vertices[0].vertex_x_coordinate
        100.0
    """
    for stype in _VERTEX_SURFACE_TYPES:
        for surface in doc[stype]:
            coords = get_surface_coords(surface)
            if coords is not None:
                set_surface_coords(surface, coords.translate(offset))


def rotate_building(doc: AnyIDFDocument, angle_deg: float, anchor: Vector3D | None = None) -> None:
    """Rotate all building surfaces around the Z axis.

    Only vertex coordinates are modified; ``Building.north_axis`` and
    ``Zone`` origin and rotation fields are **not** updated.  In a
    ``Relative`` model whose zones have a non-zero origin or relative north,
    each zone then turns in its own frame rather than with the building, so a
    ``UserWarning`` is raised: call
    [translate_to_world][idfkit.geometry.translate_to_world] first.

    Args:
        doc: The document to modify in-place.
        angle_deg: Rotation angle in degrees (positive = counter-clockwise when
            viewed from above).
        anchor: Point to rotate around.  If ``None``, the origin ``(0, 0, 0)``
            is used.
    """
    warn_if_zones_placed(doc, "rotate_building")
    if anchor is None:
        anchor = Vector3D.origin()

    for stype in _VERTEX_SURFACE_TYPES:
        for surface in doc[stype]:
            coords = get_surface_coords(surface)
            if coords is not None:
                set_surface_coords(surface, coords.rotate_z(angle_deg, anchor=anchor))


def calculate_zone_volume(doc: AnyIDFDocument, zone_name: str | IDFObject) -> float:
    """Calculate the volume of a zone from its surfaces, as EnergyPlus does.

    Reads ``BuildingSurface:Detailed``, ``Wall:Detailed``, ``Floor:Detailed`` and
    ``RoofCeiling:Detailed``. When every edge of every surface is shared with another
    surface (an enclosed zone) the volume is the divergence-theorem volume of that
    shell, with upside-down floors and roofs turned over as EnergyPlus turns them.
    Otherwise a ``UserWarning`` is raised and the volume comes from the first of
    EnergyPlus's fallbacks that applies:

    1. one floor and one ceiling or roof over the same plan: floor area times the
       height from the floor to the middle of the ceiling's height range;
    2. a horizontal floor and vertical walls of a single height: floor area (simplified
       floors included, by length times width) times that height;
    3. two walls of equal area facing opposite ways: their area times the distance
       between their centroids.

    When none applies, EnergyPlus cannot calculate the volume either (it reports a
    severe error and needs the ``Zone`` volume field); the warning says so and floor
    area times zone height is returned as an estimate. Returns 0.0 if the zone has no
    surfaces.

    Args:
        doc: The document holding the zone.
        zone_name: The zone's name (matched case-insensitively) or the ``Zone`` object.

    Raises:
        ObjectNotFoundError: If *doc* has no ``Zone`` of that name (a ``KeyError`` that
            suggests the closest zone names), rather than a silent ``0.0``.
        TypeError: If *zone_name* is an object of another type than ``Zone``.
    """
    surfaces = _zone_surfaces(doc, zone_name, caller="calculate_zone_volume")
    # EnergyPlus reverses every ring of a ``Clockwise`` model on input, before it turns over a
    # floor or roof entered upside down; doing only the second would leave the walls facing in.
    clockwise = _OrientationFrame.of(doc).clockwise
    faces = [
        (Polygon3D(list(reversed(c.vertices))) if clockwise else c, _surface_kind(s))
        for s in surfaces
        if (c := get_surface_coords(s)) is not None and c.num_vertices >= 3
    ]
    if not faces:
        return 0.0
    polygons = [_upright(c, kind) for c, kind in faces]
    if _edges_closed(polygons) and _vector_area_vanishes(polygons):
        return _enclosed_volume(polygons)

    name = resolve_zone_name(doc, zone_name)
    for method, volume in _open_zone_volumes(doc, name, faces):
        if volume is not None:
            warnings.warn(
                f"calculate_zone_volume: the surfaces of zone {name!r} are not a closed shell; returning "
                f"{method} ({volume:.6g} m3), as EnergyPlus does",
                UserWarning,
                stacklevel=2,
            )
            return volume
    estimate = _floor_area(surfaces) * _height(surfaces)
    warnings.warn(
        f"calculate_zone_volume: the surfaces of zone {name!r} are not a closed shell and EnergyPlus cannot "
        f"calculate its volume either (it reports a severe error): enter the Zone's volume; returning floor "
        f"area x height ({estimate:.6g} m3) as an estimate",
        UserWarning,
        stacklevel=2,
    )
    return estimate


#: How close two vertices are, in metres, to count as one when checking that a zone is enclosed.
_VERTEX_TOLERANCE = 1e-4


def _upright(poly: Polygon3D, kind: str) -> Polygon3D:
    """*poly* turned over when it is a floor facing up or a roof or ceiling facing down, as EnergyPlus fixes them."""
    n = poly.normal
    if (kind == "floor" and n.z > 0.5) or (kind in ("roof", "ceiling") and n.z < -0.5):
        return Polygon3D(list(reversed(poly.vertices)))
    return poly


def _vector_area_vanishes(polygons: Sequence[Polygon3D]) -> bool:
    """Whether the outward normals, weighted by area, sum to zero, as they do on a consistently oriented shell."""
    vector_area = Vector3D(0.0, 0.0, 0.0)
    for poly in polygons:
        vector_area = vector_area + poly.normal * poly.area
    return vector_area.length() <= 1e-5 * sum(p.area for p in polygons)


def _edges_closed(polygons: Sequence[Polygon3D]) -> bool:
    """Whether every edge of every polygon is an edge of exactly one other polygon.

    Edges are first split at any vertex lying on them, so a wall split in two under a whole roof
    edge still closes, as it does in EnergyPlus.
    """

    def key(v: Vector3D) -> tuple[int, int, int]:
        return (round(v.x / _VERTEX_TOLERANCE), round(v.y / _VERTEX_TOLERANCE), round(v.z / _VERTEX_TOLERANCE))

    points = {key(v): v for poly in polygons for v in poly.vertices}
    counts: dict[frozenset[tuple[int, int, int]], int] = {}
    for poly in polygons:
        for a, b in zip(poly.vertices, poly.vertices[1:] + poly.vertices[:1], strict=True):
            ab = b - a
            length_sq = ab.dot(ab)
            if length_sq <= _VERTEX_TOLERANCE**2:
                continue
            cuts = [0.0, 1.0]
            for p in points.values():
                t = (p - a).dot(ab) / length_sq
                if 0.0 < t < 1.0 and (a + ab * t - p).length() <= _VERTEX_TOLERANCE:
                    cuts.append(t)
            cuts.sort()
            for t0, t1 in pairwise(cuts):
                segment = frozenset((key(a + ab * t0), key(a + ab * t1)))
                if len(segment) == 2:
                    counts[segment] = counts.get(segment, 0) + 1
    return all(n == 2 for n in counts.values())


def _enclosed_volume(polygons: Sequence[Polygon3D]) -> float:
    """The divergence-theorem volume of a closed, consistently oriented shell."""
    volume = 0.0
    for coords in polygons:
        centroid = coords.centroid
        for i in range(coords.num_vertices):
            v1 = coords.vertices[i]
            v2 = coords.vertices[(i + 1) % coords.num_vertices]
            volume += v1.dot(v2.cross(centroid)) / 6.0
    return abs(volume)


def _open_zone_volumes(
    doc: AnyIDFDocument, zone: str, faces: Sequence[tuple[Polygon3D, str]]
) -> Iterator[tuple[str, float | None]]:
    """EnergyPlus's volume fallbacks for a zone that is not enclosed, in the order it tries them.

    Each yields its description and its volume, or ``None`` when it does not apply.
    """
    floors = [c for c, kind in faces if kind == "floor"]
    ceilings = [c for c, kind in faces if kind in ("roof", "ceiling")]
    walls = [c for c, kind in faces if kind == "wall"]

    def plan(poly: Polygon3D) -> set[tuple[int, int]]:
        return {(round(v.x / _VERTEX_TOLERANCE), round(v.y / _VERTEX_TOLERANCE)) for v in poly.vertices}

    same_plan = None
    if len(floors) == 1 and len(ceilings) == 1 and plan(floors[0]) == plan(ceilings[0]):
        floor_z = sum(v.z for v in floors[0].vertices) / floors[0].num_vertices
        top = [v.z for v in ceilings[0].vertices]
        same_plan = floors[0].area * ((max(top) + min(top)) / 2 - floor_z)
    yield "floor area x height to a ceiling over the same plan", same_plan

    simplified_floor_area = _simplified_floor_area(doc, zone)
    heights = {round(max(v.z for v in w.vertices) - min(v.z for v in w.vertices), 4) for w in walls}
    prism = None
    if (
        (floors or simplified_floor_area > 0)
        and all(f.is_horizontal for f in floors)
        and walls
        and all(w.is_vertical for w in walls)
        and len(heights) == 1
    ):
        prism = (sum(f.area for f in floors) + simplified_floor_area) * heights.pop()
    yield "floor area x wall height", prism

    opposite = None
    for i, a in enumerate(walls):
        b = next(
            (
                b
                for b in walls[i + 1 :]
                if a.normal.dot(b.normal) < -0.999 and math.isclose(a.area, b.area, rel_tol=1e-4, abs_tol=1e-6)
            ),
            None,
        )
        if b is not None:
            opposite = a.area * (a.centroid - b.centroid).length()
            break
    yield "opposite wall area x the distance between them", opposite


#: Simplified floor types, whose area is their ``length`` times their ``width``.
_SIMPLE_FLOOR_TYPES = ("Floor:Adiabatic", "Floor:Interzone", "Floor:GroundContact")


def _simplified_floor_area(doc: AnyIDFDocument, zone: str) -> float:
    """The area of *zone*'s horizontal simplified floors."""
    total = 0.0
    for object_type in _SIMPLE_FLOOR_TYPES:
        if object_type not in doc:
            continue
        for s in doc.get_collection(object_type):
            if (getattr(s, "zone_name", None) or "").upper() != zone.upper():
                continue
            tilt = _float_field(s, "tilt_angle") if s.data.get("tilt_angle") not in (None, "") else 180.0
            if math.isclose(math.sin(math.radians(tilt)), 0.0, abs_tol=0.02):
                total += _float_field(s, "length") * _float_field(s, "width")
    return total


# ---------------------------------------------------------------------------
# Window-Wall Ratio (WWR)
# ---------------------------------------------------------------------------


#: ``FenestrationSurface:Detailed`` sub-surface types that [set_wwr][idfkit.geometry.set_wwr] keeps on
#: the walls it glazes. Everything else on such a wall is glazing it replaces.
_KEPT_SUBSURFACE_TYPES = frozenset({"DOOR", "GLASSDOOR"})

#: Simplified sub-surface types that sit on a wall. ``Window`` is glazing set_wwr replaces; the doors stay.
_SIMPLE_WINDOW_TYPE = "Window"

#: Extra horizontal cuts tried, on top of the wall's own vertex heights, when looking for the
#: largest upright rectangle inside a wall that is not a convex triangle or quadrilateral.
_RECT_SEARCH_LEVELS = 24


@dataclass(frozen=True)
class _OrientationFrame:
    """What turns a wall's azimuth in the model's own axes into the direction it faces in the world.

    EnergyPlus reverses rings entered ``Clockwise``, turns each zone by its
    ``Direction of Relative North`` when the coordinate system is ``Relative``, then turns the whole
    building clockwise by ``Building.north_axis``. A clockwise turn of the building by θ adds θ to a
    wall's azimuth, so the world azimuth is a sum. This follows [get_scene][idfkit.scene.get_scene].
    """

    north_axis: float
    clockwise: bool
    relative: bool
    zone_north: dict[str, float]

    @classmethod
    def of(cls, doc: AnyIDFDocument) -> _OrientationFrame:
        rules = doc["GlobalGeometryRules"].first() if "GlobalGeometryRules" in doc else None
        building = doc["Building"].first() if "Building" in doc else None
        entry = str((rules.data.get("vertex_entry_direction") if rules else None) or "Counterclockwise")
        system = str((rules.data.get("coordinate_system") if rules else None) or "Relative")
        zone_north: dict[str, float] = {}
        if "Zone" in doc:
            for zone in doc["Zone"]:
                zone_north[zone.name.upper()] = _float_field(zone, "direction_of_relative_north")
        return cls(
            north_axis=_float_field(building, "north_axis"),
            clockwise=entry.strip().casefold().startswith("clockwise"),
            relative=system.strip().casefold() == "relative",
            zone_north=zone_north,
        )

    def world_azimuth(self, surface: IDFObject, poly: Polygon3D) -> float:
        """The azimuth *surface* faces in the world, clockwise from true north."""
        azimuth = poly.azimuth
        if self.clockwise:
            azimuth += 180.0
        if self.relative:
            azimuth += self.zone_north.get(str(surface.data.get("zone_name") or "").upper(), 0.0)
        return (azimuth + self.north_axis) % 360.0


def _float_field(obj: IDFObject | None, name: str) -> float:
    """One numeric field, treating absent, blank and unreadable alike as zero."""
    if obj is None:
        return 0.0
    try:
        return float(obj.data.get(name) or 0.0)
    except (TypeError, ValueError):
        return 0.0


def set_wwr(  # noqa: C901
    doc: AnyIDFDocument,
    wwr: float,
    *,
    construction: str | None = None,
    surface_type: str = "Wall",
    orientation: str | None = None,
    tolerance: float = 10.0,
) -> list[IDFObject]:
    """Add or replace windows to achieve a target window-wall ratio.

    For each ``BuildingSurface:Detailed`` wall with an ``Outdoors`` boundary
    condition that matches the filter criteria, a single sub-surface
    (``FenestrationSurface:Detailed``) is created whose area equals
    ``wwr * wall_area`` and which lies inside the wall:

    * a convex triangular or quadrilateral wall gets a copy of itself scaled
      toward its centre (a rectangular wall gets a centred rectangle);
    * any other wall (a gable, a stepped wall) gets an upright rectangle,
      the largest one found inside the wall scaled down to the target area.
      When even that rectangle is smaller than the target area, the wall is
      skipped with a ``UserWarning`` and its existing glazing is kept.

    On every wall that gets a new window, the existing glazing is removed
    first: ``FenestrationSurface:Detailed`` windows and simplified ``Window``
    objects. Doors (``Door``, ``GlassDoor``, simplified ``Door`` and
    ``GlazedDoor``) are kept, with a ``UserWarning`` when a detailed door
    overlaps the new window. Walls that are not ``Outdoors`` (interzone,
    adiabatic, ground) are not touched at all. Objects that referenced a
    removed window are re-pointed to the wall's new window.

    This is the idfkit equivalent of geomeppy's ``idf.set_wwr()``.

    Args:
        doc: The document to modify in-place.
        wwr: Target window-wall ratio in the range ``(0, 1)``.
        construction: Name of the window ``Construction`` to assign.
            If ``None`` and existing fenestration is present, the
            construction from the existing window is preserved.
            If ``None`` and no existing fenestration exists, the field
            is left empty.
        surface_type: Only walls whose ``surface_type`` matches (case-
            insensitive) are considered.  Defaults to ``"Wall"``.
        orientation: Optional cardinal direction filter — one of
            ``"north"``, ``"south"``, ``"east"``, ``"west"``.  Only
            walls facing within *tolerance* degrees of that direction in
            the world are modified: the wall's azimuth accounts for
            ``Building.north_axis``, the zone's ``Direction of Relative
            North`` (in ``Relative`` models) and a ``Clockwise`` vertex
            entry direction, as EnergyPlus does.
        tolerance: Azimuth tolerance in degrees when *orientation* is
            given.  Defaults to 10°.

    Returns:
        List of newly created ``FenestrationSurface:Detailed`` objects.

    Raises:
        ValueError: If *wwr* is not in ``(0, 1)``.
    """
    if not 0 < wwr < 1:
        msg = f"wwr must be between 0 and 1 (exclusive), got {wwr}"
        raise ValueError(msg)

    azimuth_target = _orientation_to_azimuth(orientation) if orientation else None
    frame = _OrientationFrame.of(doc)

    # Plan a window for every matching exterior wall before touching the model, so a wall that
    # cannot take one keeps the glazing it has.
    planned: dict[str, tuple[IDFObject, Polygon3D]] = {}
    for wall in doc["BuildingSurface:Detailed"]:
        if not _wall_matches(wall, surface_type, azimuth_target, tolerance, frame=frame):
            continue
        obc = getattr(wall, "outside_boundary_condition", None) or ""
        if obc.upper() != "OUTDOORS":
            continue

        coords = get_surface_coords(wall)
        if coords is None or coords.area < 1e-6:
            continue

        window_poly = _inset_polygon(coords, wwr)
        if window_poly is None:
            warnings.warn(
                f"set_wwr: no window of {wwr:.0%} of its area fits inside wall {wall.name!r}; "
                "the wall was left as it is",
                UserWarning,
                stacklevel=2,
            )
            continue
        planned[wall.name.upper()] = (wall, window_poly)

    # Capture construction names and cross-references of the glazing being replaced
    replaced: list[IDFObject] = []
    kept_doors: dict[str, list[IDFObject]] = {}
    wall_constructions: dict[str, str] = {}
    fen_referrers: dict[str, tuple[str, set[tuple[IDFObject, str]]]] = {}
    sub_surfaces: list[IDFObject] = list(doc.get_collection("FenestrationSurface:Detailed"))
    if _SIMPLE_WINDOW_TYPE in doc:
        sub_surfaces.extend(doc.get_collection(_SIMPLE_WINDOW_TYPE))
    for fen in sub_surfaces:
        bsn_upper = (getattr(fen, "building_surface_name", None) or "").upper()
        if bsn_upper not in planned:
            continue
        fen_type = (str(fen.data.get("surface_type") or "")).upper()
        if fen.obj_type == "FenestrationSurface:Detailed" and fen_type in _KEPT_SUBSURFACE_TYPES:
            kept_doors.setdefault(bsn_upper, []).append(fen)
            continue
        replaced.append(fen)
        # Preserve construction from the first fenestration per wall
        fen_construction = getattr(fen, "construction_name", None) or ""
        if fen_construction and bsn_upper not in wall_constructions:
            wall_constructions[bsn_upper] = fen_construction
        # Snapshot objects that reference this fenestration
        referrers = doc.references.get_referencing_with_fields(fen.name)
        if referrers:
            fen_referrers[fen.name.upper()] = (bsn_upper, referrers)
    for fen in replaced:
        doc.remove(fen)

    # Create new windows
    new_windows: list[IDFObject] = []
    wall_to_new_win: dict[str, str] = {}
    for wall_upper, (wall, window_poly) in planned.items():
        _warn_on_door_overlap(wall, window_poly, kept_doors.get(wall_upper, []))
        win_name = f"{wall.name}_Window"
        win_data: dict[str, Any] = {
            "surface_type": "Window",
            "building_surface_name": wall.name,
            "number_of_vertices": window_poly.num_vertices,
        }
        if construction is not None:
            win_data["construction_name"] = construction
        elif wall_upper in wall_constructions:
            win_data["construction_name"] = wall_constructions[wall_upper]
        # FenestrationSurface:Detailed uses fixed flat vertex_N_x_coordinate
        # fields (verified against real EnergyPlus epJSON output) — not the
        # canonical wrapper. Write the flat shape directly.
        for i, v in enumerate(window_poly.vertices, 1):
            win_data[f"vertex_{i}_x_coordinate"] = round(v.x, 6)
            win_data[f"vertex_{i}_y_coordinate"] = round(v.y, 6)
            win_data[f"vertex_{i}_z_coordinate"] = round(v.z, 6)

        win_obj = doc.add("FenestrationSurface:Detailed", win_name, win_data, validate=False)
        new_windows.append(win_obj)
        wall_to_new_win[wall_upper] = win_obj.name

    # Re-point cross-references from old fenestration names to new windows
    for _old_upper, (wall_upper, referrers) in fen_referrers.items():
        new_win_name = wall_to_new_win.get(wall_upper)
        if new_win_name is None:
            continue
        for ref_obj, field_name in referrers:
            setattr(ref_obj, field_name, new_win_name)

    logger.debug("set_wwr: created %d windows at target ratio %.2f", len(new_windows), wwr)
    return new_windows


def _orientation_to_azimuth(orientation: str) -> float:
    """Convert cardinal direction to azimuth degrees."""
    mapping = {"north": 0.0, "east": 90.0, "south": 180.0, "west": 270.0}
    key = orientation.strip().lower()
    if key not in mapping:
        msg = f"orientation must be one of {list(mapping)}, got '{orientation}'"
        raise ValueError(msg)
    return mapping[key]


def _wall_matches(
    wall: IDFObject,
    surface_type: str,
    azimuth_target: float | None,
    tolerance: float,
    *,
    frame: _OrientationFrame | None = None,
) -> bool:
    """Check if a wall matches the surface type and orientation filter.

    With *frame*, the wall's orientation is its world orientation; without it, the model-frame
    azimuth of its vertices as entered.
    """
    st = getattr(wall, "surface_type", None) or ""
    if st.upper() != surface_type.upper():
        return False
    if azimuth_target is not None:
        coords = get_surface_coords(wall)
        if coords is None:
            return False
        az = frame.world_azimuth(wall, coords) if frame is not None else coords.azimuth
        diff = abs(az - azimuth_target)
        if diff > 180:
            diff = 360 - diff
        if diff > tolerance:
            return False
    return True


def _plane_frame(poly: Polygon3D) -> tuple[Vector3D, Vector3D, Vector3D]:
    """An origin and two in-plane axes (horizontal, then up-slope) for *poly*.

    The axes are right-handed with the polygon's normal, so a ring counter-clockwise in them has the
    polygon's own winding.
    """
    normal = poly.normal
    up = Vector3D(0, 0, 1)
    if abs(normal.dot(up)) > 0.99:
        # Nearly horizontal — unusual for a wall, but handle it
        up = Vector3D(0, 1, 0)
    right = up.cross(normal).normalize()
    local_up = normal.cross(right).normalize()
    return poly.centroid, right, local_up


def _project_2d(points: Sequence[Vector3D], frame: tuple[Vector3D, Vector3D, Vector3D]) -> list[tuple[float, float]]:
    origin, right, local_up = frame
    return [(right.dot(v - origin), local_up.dot(v - origin)) for v in points]


def _inset_polygon(wall_poly: Polygon3D, wwr: float) -> Polygon3D | None:
    """Create a window polygon of area ``wwr * wall_area`` lying inside a wall polygon.

    A convex triangle or quadrilateral is scaled toward its centre by ``sqrt(wwr)``, which keeps it
    inside, keeps its winding and, for a rectangle, gives the centred rectangle. Anything else gets
    an upright rectangle: the largest one found inside the wall, scaled toward its centre to the
    target area. Returns ``None`` for a degenerate wall, or when that rectangle is smaller than the
    target area.
    """
    if wall_poly.num_vertices < 3:
        return None
    wall_area = wall_poly.area
    if wall_area < 1e-9:
        return None

    frame = _plane_frame(wall_poly)
    coords_2d = _project_2d(wall_poly.vertices, frame)
    if wall_poly.num_vertices <= 4 and is_convex_2d(coords_2d):
        centre = wall_poly.centroid
        k = math.sqrt(wwr)
        return Polygon3D([centre + (v - centre) * k for v in wall_poly.vertices])

    rect = _largest_upright_rectangle(coords_2d)
    if rect is None:
        return None
    min_x, min_y, max_x, max_y = rect
    rect_area = (max_x - min_x) * (max_y - min_y)
    target = wwr * wall_area
    if rect_area < target * (1.0 + 1e-9):
        return None
    k = math.sqrt(target / rect_area)
    cx = (min_x + max_x) / 2.0
    cy = (min_y + max_y) / 2.0
    hw, hh = (max_x - min_x) * k / 2.0, (max_y - min_y) * k / 2.0
    # Counter-clockwise in the frame, which is the wall's own winding.
    win_2d = [(cx - hw, cy - hh), (cx + hw, cy - hh), (cx + hw, cy + hh), (cx - hw, cy + hh)]
    origin, right, local_up = frame
    return Polygon3D([origin + right * u + local_up * v for u, v in win_2d])


def _cross_section(poly: Sequence[tuple[float, float]], y: float) -> list[tuple[float, float]]:
    """The x-intervals where the horizontal line at *y* lies inside *poly* (even-odd rule)."""
    xs: list[float] = []
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xs.append(x1 + (y - y1) * (x2 - x1) / (y2 - y1))
    xs.sort()
    return [(xs[k], xs[k + 1]) for k in range(0, len(xs) - 1, 2)]


def _intersect_intervals(
    a: Sequence[tuple[float, float]], b: Sequence[tuple[float, float]]
) -> list[tuple[float, float]]:
    """Intersect two sorted, disjoint interval lists."""
    out: list[tuple[float, float]] = []
    i = j = 0
    while i < len(a) and j < len(b):
        lo = max(a[i][0], b[j][0])
        hi = min(a[i][1], b[j][1])
        if hi > lo:
            out.append((lo, hi))
        if a[i][1] < b[j][1]:
            i += 1
        else:
            j += 1
    return out


def _largest_upright_rectangle(poly: Sequence[tuple[float, float]]) -> tuple[float, float, float, float] | None:
    """The largest axis-aligned rectangle found inside a simple 2-D polygon, as ``(x0, y0, x1, y1)``.

    The polygon is cut horizontally at every vertex height plus evenly spaced levels. Between two
    neighbouring cuts no vertex intervenes, so the inside x-intervals vary linearly and the
    x-range inside for the whole slab is their intersection at its two ends. Any run of slabs is the
    intersection of its slabs. The search is exact over rectangles whose top and bottom lie on cuts.
    """
    ys = [p[1] for p in poly]
    lo, hi = min(ys), max(ys)
    height = hi - lo
    if height < 1e-9:
        return None
    eps = height * 1e-9
    raw = sorted({*ys, *(lo + height * k / _RECT_SEARCH_LEVELS for k in range(1, _RECT_SEARCH_LEVELS))})
    levels = [raw[0]]
    for y in raw[1:]:
        if y - levels[-1] > eps * 10:
            levels.append(y)
    slabs = [
        _intersect_intervals(_cross_section(poly, y0 + eps), _cross_section(poly, y1 - eps))
        for y0, y1 in pairwise(levels)
    ]
    best: tuple[float, float, float, float] | None = None
    best_area = 0.0
    for i in range(len(slabs)):
        feasible = slabs[i]
        for j in range(i, len(slabs)):
            if j > i:
                feasible = _intersect_intervals(feasible, slabs[j])
            if not feasible:
                break
            slab_height = levels[j + 1] - levels[i]
            for x0, x1 in feasible:
                area = (x1 - x0) * slab_height
                if area > best_area:
                    best_area = area
                    best = (x0, levels[i], x1, levels[j + 1])
    return best


def _warn_on_door_overlap(wall: IDFObject, window: Polygon3D, doors: Sequence[IDFObject]) -> None:
    """Warn when a door kept on *wall* overlaps its new *window* (compared by in-plane bounding boxes)."""
    if not doors:
        return
    frame = _plane_frame(window)
    win_2d = _project_2d(window.vertices, frame)
    wx0, wx1 = min(p[0] for p in win_2d), max(p[0] for p in win_2d)
    wy0, wy1 = min(p[1] for p in win_2d), max(p[1] for p in win_2d)
    tol = 1e-6
    for door in doors:
        door_poly = get_surface_coords(door)
        if door_poly is None:
            continue
        d_2d = _project_2d(door_poly.vertices, frame)
        dx0, dx1 = min(p[0] for p in d_2d), max(p[0] for p in d_2d)
        dy0, dy1 = min(p[1] for p in d_2d), max(p[1] for p in d_2d)
        if dx0 < wx1 - tol and wx0 < dx1 - tol and dy0 < wy1 - tol and wy0 < dy1 - tol:
            warnings.warn(
                f"set_wwr: the new window on wall {wall.name!r} overlaps the door {door.name!r}, which was kept",
                UserWarning,
                stacklevel=3,
            )


# ---------------------------------------------------------------------------
# 2-D Polygon Boolean Operations
# ---------------------------------------------------------------------------

Polygon2D = list[tuple[float, float]]


def polygon_area_2d(poly: Sequence[tuple[float, float]]) -> float:
    """Signed area of a 2-D polygon (positive = CCW)."""
    n = len(poly)
    area = 0.0
    for i in range(n):
        j = (i + 1) % n
        area += poly[i][0] * poly[j][1]
        area -= poly[j][0] * poly[i][1]
    return area / 2.0


def _is_left_of_edge(
    p: tuple[float, float],
    edge_start: tuple[float, float],
    edge_end: tuple[float, float],
) -> bool:
    """Return ``True`` if *p* is on the left side of directed edge."""
    return (
        (edge_end[0] - edge_start[0]) * (p[1] - edge_start[1]) - (edge_end[1] - edge_start[1]) * (p[0] - edge_start[0])
    ) >= 0


def line_intersect_2d(
    a1: tuple[float, float],
    a2: tuple[float, float],
    b1: tuple[float, float],
    b2: tuple[float, float],
    *,
    eps: float = 1e-12,
) -> tuple[float, float] | None:
    """Intersection of two infinite lines through (a1, a2) and (b1, b2)."""
    d1x = a2[0] - a1[0]
    d1y = a2[1] - a1[1]
    d2x = b2[0] - b1[0]
    d2y = b2[1] - b1[1]
    denom = d1x * d2y - d1y * d2x
    if abs(denom) < eps:
        return None
    t = ((b1[0] - a1[0]) * d2y - (b1[1] - a1[1]) * d2x) / denom
    return (a1[0] + t * d1x, a1[1] + t * d1y)


def _sutherland_hodgman(
    subject: Sequence[tuple[float, float]],
    clip: Sequence[tuple[float, float]],
) -> Polygon2D:
    """Clip *subject* polygon against *clip* polygon (Sutherland-Hodgman).

    The *clip* polygon **must** be convex.  The *subject* may be concave.
    Returns the intersection vertices, or an empty list if disjoint.
    """
    output: list[tuple[float, float]] = list(subject)
    n_clip = len(clip)
    for i in range(n_clip):
        if not output:
            return []
        edge_start = clip[i]
        edge_end = clip[(i + 1) % n_clip]
        inp = list(output)
        output = []
        n_inp = len(inp)
        for j in range(n_inp):
            current = inp[j]
            nxt = inp[(j + 1) % n_inp]
            curr_inside = _is_left_of_edge(current, edge_start, edge_end)
            nxt_inside = _is_left_of_edge(nxt, edge_start, edge_end)
            if curr_inside:
                output.append(current)
                if not nxt_inside:
                    pt = line_intersect_2d(current, nxt, edge_start, edge_end)
                    if pt is not None:
                        output.append(pt)
            elif nxt_inside:
                pt = line_intersect_2d(current, nxt, edge_start, edge_end)
                if pt is not None:
                    output.append(pt)
    return output


def is_convex_2d(poly: Sequence[tuple[float, float]], *, eps: float = 1e-12) -> bool:
    """Return ``True`` if the 2-D polygon is convex."""
    n = len(poly)
    if n < 3:
        return False
    sign: float | None = None
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        x3, y3 = poly[(i + 2) % n]
        cross = (x2 - x1) * (y3 - y2) - (y2 - y1) * (x3 - x2)
        if abs(cross) < eps:
            continue
        if sign is None:
            sign = cross
        elif cross * sign < 0:
            return False
    return True


def _cross_2d(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> float:
    """Twice the signed area of triangle ``abc`` (positive when counter-clockwise)."""
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _blocks_ear(
    p: tuple[float, float],
    neighbours: tuple[tuple[float, float], tuple[float, float]],
    a: tuple[float, float],
    b: tuple[float, float],
    c: tuple[float, float],
    eps: float,
) -> bool:
    """Whether ring vertex ``p`` stops counter-clockwise triangle ``abc`` from being clipped as an ear.

    A point inside or on the triangle blocks it. A point coinciding with one of its corners (a
    keyhole polygon visits each bridge vertex twice, a pinched polygon its pinch vertex) blocks
    it only when one of the ring edges at ``p``, towards its ``neighbours``, leaves that corner
    into the triangle: the triangle then overlaps the part of the polygon around that other visit.
    """
    if _cross_2d(a, b, p) < -eps or _cross_2d(b, c, p) < -eps or _cross_2d(c, a, p) < -eps:
        return False
    for q, u, v in ((a, b, c), (b, c, a), (c, a, b)):
        if (p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2 <= eps:
            return any(_cross_2d(q, u, n) > eps and _cross_2d(q, n, v) > eps for n in neighbours)
    return True


def triangulate_2d(poly: Sequence[tuple[float, float]]) -> list[tuple[int, int, int]]:
    """Ear-clip a simple 2-D polygon, convex or concave, into triangles.

    Returns triangles as index triples into ``poly``, in the polygon's own winding: a
    clockwise polygon yields clockwise triangles. The triangles tile the polygon, so their
    areas sum to its area.

    The clipper tolerates the polygons building geometry produces:

    - The tolerance scales with the polygon's extent, so millimetre and kilometre
      outlines are treated alike.
    - Vertices collinear with or coincident with their neighbours bound no area and are
      dropped rather than clipped.
    - A vertex coinciding with a corner of a candidate ear blocks it only when one of its
      own edges runs into the ear, so a keyhole polygon (a courtyard joined to its outer
      boundary by a doubled bridge edge) and a polygon pinched at a vertex clip correctly.
    - If no valid ear exists (a self-intersecting polygon, or rounding that starves the
      strict test), the most convex candidate is clipped anyway, so every vertex is still
      covered. Only a self-intersecting polygon can then yield triangles wound against it.

    Args:
        poly: Polygon vertices, without a repeated closing vertex.

    Returns:
        Index triples, one per triangle. Empty for fewer than three vertices or a polygon
        with no area.

    Examples:
        An L shape is cut into four triangles that stay inside it:

        >>> triangulate_2d([(0, 0), (2, 0), (2, 1), (1, 1), (1, 2), (0, 2)])
        [(0, 1, 2), (0, 2, 3), (5, 0, 3), (3, 4, 5)]
    """
    n = len(poly)
    if n < 3:
        return []
    signed = sum(poly[i][0] * poly[(i + 1) % n][1] - poly[(i + 1) % n][0] * poly[i][1] for i in range(n))
    idx = list(range(n)) if signed >= 0 else list(range(n - 1, -1, -1))
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    eps = 1e-12 * max(max(xs) - min(xs), max(ys) - min(ys), 1.0) ** 2

    triangles: list[tuple[int, int, int]] = []
    while len(idx) > 3:
        k, clip = _next_ear_clip_step(poly, idx, eps)
        if clip:
            triangles.append(_corner(idx, k))
        idx.pop(k)
    if len(idx) == 3 and abs(_corner_cross(poly, idx, 1)) > eps:
        triangles.append(_corner(idx, 1))
    if signed < 0:
        triangles = [(t0, t2, t1) for t0, t1, t2 in triangles]
    return triangles


def _corner(idx: list[int], k: int) -> tuple[int, int, int]:
    """The vertex ``idx[k]`` with its neighbours in the ring ``idx``."""
    return idx[k - 1], idx[k], idx[(k + 1) % len(idx)]


def _corner_cross(poly: Sequence[tuple[float, float]], idx: list[int], k: int) -> float:
    i0, i1, i2 = _corner(idx, k)
    return _cross_2d(poly[i0], poly[i1], poly[i2])


def _is_spike(poly: Sequence[tuple[float, float]], idx: list[int], k: int, eps: float) -> bool:
    """Whether the ring doubles back at ``idx[k]`` (or stands still there), bounding no area."""
    i0, i1, i2 = _corner(idx, k)
    a, b, c = poly[i0], poly[i1], poly[i2]
    return abs(_cross_2d(a, b, c)) <= eps and (a[0] - b[0]) * (c[0] - b[0]) + (a[1] - b[1]) * (c[1] - b[1]) >= 0


def _is_ear(poly: Sequence[tuple[float, float]], idx: list[int], k: int, eps: float) -> bool:
    """Whether ``idx[k]`` is a convex corner of the counter-clockwise ring ``idx`` with no vertex in its triangle."""
    i0, i1, i2 = _corner(idx, k)
    a, b, c = poly[i0], poly[i1], poly[i2]
    if _cross_2d(a, b, c) <= eps:
        return False
    m = len(idx)
    return not any(
        o not in (i0, i1, i2) and _blocks_ear(poly[o], (poly[idx[j - 1]], poly[idx[(j + 1) % m]]), a, b, c, eps)
        for j, o in enumerate(idx)
    )


def _next_ear_clip_step(poly: Sequence[tuple[float, float]], idx: list[int], eps: float) -> tuple[int, bool]:
    """Pick the next vertex of the counter-clockwise ring ``idx`` to remove.

    Returns its position in ``idx`` and whether to emit its corner as a triangle (``False``
    when the vertex bounds no area and is simply dropped).
    """
    m = len(idx)
    # Retract spikes before looking for ears: clipping a pinched polygon can leave an
    # out-and-back spike whose base would otherwise pass for an ear outside the polygon.
    k = next((k for k in range(m) if _is_spike(poly, idx, k, eps)), None)
    if k is not None:
        return k, False
    k = next((k for k in range(m) if _is_ear(poly, idx, k, eps)), None)
    if k is not None:
        return k, True
    # A vertex midway along a straight edge is kept while ears remain, so it still corners
    # the triangles beside it, and dropped only once it stalls the clipper.
    k = next((k for k in range(m) if abs(_corner_cross(poly, idx, k)) <= eps), None)
    if k is not None:
        return k, False
    return max(range(m), key=lambda k: _corner_cross(poly, idx, k)), True


def _point_in_polygon_2d(
    point: tuple[float, float],
    polygon: Sequence[tuple[float, float]],
) -> bool:
    """Ray-casting point-in-polygon test."""
    x, y = point
    n = len(polygon)
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / (yj - yi) + xi):
            inside = not inside
        j = i
    return inside


def polygon_intersection_2d(
    poly_a: Sequence[tuple[float, float]],
    poly_b: Sequence[tuple[float, float]],
) -> Polygon2D | None:
    """Compute the intersection of two simple 2-D polygons as one polygon.

    Either winding is accepted for both inputs, and the result is
    counter-clockwise.  Two convex polygons are clipped with
    Sutherland-Hodgman.  When either polygon is concave the intersection is
    traced from the planar overlay of both outlines (see
    [polygon_intersection_parts_2d][idfkit.geometry.polygon_intersection_parts_2d]),
    so concave-concave pairs such as two L-shaped footprints are supported.

    The intersection of two concave polygons can fall apart into several
    separate pieces (a rectangle laid across the notch of a U, say).  One ring
    cannot describe that without a degenerate "bridge" edge, so this function
    raises instead; use ``polygon_intersection_parts_2d`` to get the pieces.

    Returns:
        The intersection polygon vertices, or ``None`` if the polygons are
        disjoint or only touch along edges or at points.

    Raises:
        ValueError: If the intersection consists of more than one piece.

    Examples:
        >>> ell = [(0, 0), (10, 0), (10, 4), (4, 4), (4, 10), (0, 10)]
        >>> polygon_area_2d(polygon_intersection_2d(ell, ell))
        64.0
    """
    if is_convex_2d(poly_a) and is_convex_2d(poly_b):
        # The clipper reads "inside" as left of each edge, so both rings go counter-clockwise first.
        result = _sutherland_hodgman(_counter_clockwise(poly_a), _counter_clockwise(poly_b))
        if len(result) < 3:
            return None
        if abs(polygon_area_2d(result)) < 1e-6:
            return None
        return result

    parts = polygon_intersection_parts_2d(poly_a, poly_b)
    if not parts:
        return None
    if len(parts) == 1:
        return parts[0]
    msg = (
        f"polygon_intersection_2d: the intersection splits into {len(parts)} separate polygons, "
        "which one simple polygon cannot represent. Use polygon_intersection_parts_2d() to get the pieces."
    )
    raise ValueError(msg)


def _counter_clockwise(poly: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    """*poly* as a counter-clockwise ring."""
    return list(poly) if polygon_area_2d(poly) >= 0 else list(reversed(poly))


def polygon_intersection_parts_2d(
    poly_a: Sequence[tuple[float, float]],
    poly_b: Sequence[tuple[float, float]],
) -> list[Polygon2D]:
    """Intersect two simple 2-D polygons, convex or concave, returning every piece.

    The pieces are simple, counter-clockwise, free of duplicate or
    coincident vertices, and do not overlap; together they cover exactly
    ``poly_a & poly_b``.  The intersection of two simple polygons never has a
    hole, so no piece needs cutting.  Either winding is accepted for both
    inputs.

    Args:
        poly_a: First polygon.
        poly_b: Second polygon.

    Returns:
        The pieces, largest first.  Empty when the polygons are disjoint or
        only touch along edges or at points.

    Examples:
        A rectangle laid across the notch of a U overlaps both of its arms:

        >>> u_shape = [(0, 0), (10, 0), (10, 10), (7, 10), (7, 3), (3, 3), (3, 10), (0, 10)]
        >>> parts = polygon_intersection_parts_2d(u_shape, [(0, 5), (10, 5), (10, 8), (0, 8)])
        >>> [polygon_area_2d(p) for p in parts]
        [9.0, 9.0]
    """
    a = list(poly_a)
    b = list(poly_b)
    if len(a) < 3 or len(b) < 3:
        return []
    if max(p[0] for p in a) < min(p[0] for p in b) or max(p[0] for p in b) < min(p[0] for p in a):
        return []
    if max(p[1] for p in a) < min(p[1] for p in b) or max(p[1] for p in b) < min(p[1] for p in a):
        return []
    xs = [p[0] for p in (*a, *b)]
    ys = [p[1] for p in (*a, *b)]
    scale = max(max(xs) - min(xs), max(ys) - min(ys))
    if scale <= 0:
        return []
    tol = 1e-9 * scale
    probe = 1e-7 * scale

    segments: list[tuple[tuple[float, float], tuple[float, float]]] = []
    for r in (a, b):
        segments.extend((r[i], r[(i + 1) % len(r)]) for i in range(len(r)))
    snapper = _PointSnapper(tol)
    keep = {snapper.snap(p) for r in (a, b) for p in r}
    fragments = sorted(_split_segments(segments, snapper))
    points = snapper.points
    offsets = _probe_offsets(fragments, points, probe)

    def in_both(p: tuple[float, float]) -> bool:
        return _point_in_polygon_2d(p, a) and _point_in_polygon_2d(p, b)

    order = {p: k for k, p in reversed(list(enumerate(a)))}
    pieces: list[Polygon2D] = []
    for ring in _trace_rings(_boundary_edges(fragments, offsets, points, in_both), points):
        ring = _drop_collinear(ring, points, keep, tol)
        poly = [points[v] for v in ring]
        if len(poly) >= 3 and polygon_area_2d(poly) > max(tol * scale, 1e-6):
            pieces.append(_rotate_to_first_input_vertex(poly, order))
    return sorted(pieces, key=polygon_area_2d, reverse=True)


class _PointSnapper:
    """Merge 2-D points closer than *tol* into a single shared index."""

    def __init__(self, tol: float) -> None:
        self.tol = tol
        self.points: list[tuple[float, float]] = []
        self._grid: dict[tuple[int, int], list[int]] = {}

    def snap(self, p: tuple[float, float]) -> int:
        """Return the index of the stored point within *tol* of *p*, adding *p* if there is none."""
        gx = math.floor(p[0] / self.tol)
        gy = math.floor(p[1] / self.tol)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for idx in self._grid.get((gx + dx, gy + dy), ()):
                    q = self.points[idx]
                    if math.hypot(p[0] - q[0], p[1] - q[1]) <= self.tol:
                        return idx
        idx = len(self.points)
        self.points.append(p)
        self._grid.setdefault((gx, gy), []).append(idx)
        return idx


def _split_params(
    a: tuple[float, float],
    b: tuple[float, float],
    segments: Sequence[tuple[tuple[float, float], tuple[float, float]]],
    tol: float,
) -> list[float]:
    """Parameters along segment *ab* where any of *segments* crosses or touches it."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length_sq = dx * dx + dy * dy
    length = math.sqrt(length_sq)
    t_eps = tol / length
    params = [0.0, 1.0]
    for c, d in segments:
        # Endpoints of the other segment lying on this one (touches and collinear overlaps).
        for e in (c, d):
            t = ((e[0] - a[0]) * dx + (e[1] - a[1]) * dy) / length_sq
            if -t_eps <= t <= 1 + t_eps and math.hypot(e[0] - a[0] - t * dx, e[1] - a[1] - t * dy) <= tol:
                params.append(min(max(t, 0.0), 1.0))
        # Proper crossings.
        ex, ey = d[0] - c[0], d[1] - c[1]
        denom = dx * ey - dy * ex
        other_len = math.hypot(ex, ey)
        if other_len <= tol or abs(denom) <= 1e-12 * length * other_len:
            continue
        t = ((c[0] - a[0]) * ey - (c[1] - a[1]) * ex) / denom
        u = ((c[0] - a[0]) * dy - (c[1] - a[1]) * dx) / denom
        u_eps = tol / other_len
        if -t_eps <= t <= 1 + t_eps and -u_eps <= u <= 1 + u_eps:
            params.append(min(max(t, 0.0), 1.0))
    return sorted(params)


def _split_segments(
    segments: Sequence[tuple[tuple[float, float], tuple[float, float]]],
    snapper: _PointSnapper,
) -> set[tuple[int, int]]:
    """Split every segment wherever another segment crosses or touches it.

    Returns the undirected fragments as ``(i, j)`` index pairs with
    ``i < j``.  Collinear overlaps collapse to a single fragment.
    """
    tol = snapper.tol
    fragments: set[tuple[int, int]] = set()
    for a, b in segments:
        if math.hypot(b[0] - a[0], b[1] - a[1]) <= tol:
            continue
        ids: list[int] = []
        for t in _split_params(a, b, segments, tol):
            if t == 0.0:
                p = a
            elif t == 1.0:
                p = b
            else:
                p = (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
            idx = snapper.snap(p)
            if not ids or ids[-1] != idx:
                ids.append(idx)
        for i, j in pairwise(ids):
            fragments.add((i, j) if i < j else (j, i))
    return fragments


def _point_segment_distance(
    p: tuple[float, float],
    a: tuple[float, float],
    b: tuple[float, float],
) -> float:
    """Distance from *p* to the segment *ab*."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length_sq = dx * dx + dy * dy
    t = 0.0 if length_sq == 0 else min(max(((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length_sq, 0.0), 1.0)
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def _probe_offsets(
    fragments: Sequence[tuple[int, int]],
    points: Sequence[tuple[float, float]],
    probe: float,
) -> list[float]:
    """Side-probe distance for each fragment, kept below half the clearance to every other fragment.

    A probe that reaches past a neighbouring edge samples the wrong face, so
    a feature thinner than *probe* (but wider than the snapping tolerance)
    would otherwise be misclassified and dropped.
    """
    offsets: list[float] = []
    for i, j in fragments:
        p, q = points[i], points[j]
        length = math.hypot(q[0] - p[0], q[1] - p[1])
        h = min(probe, 0.1 * length)
        mid = ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)
        for k, m in fragments:
            if (k, m) == (i, j):
                continue
            d = _point_segment_distance(mid, points[k], points[m])
            if 0 < d < 2 * h:
                h = d / 2
        offsets.append(h)
    return offsets


def _boundary_edges(
    fragments: Sequence[tuple[int, int]],
    offsets: Sequence[float],
    points: Sequence[tuple[float, float]],
    inside: Callable[[tuple[float, float]], bool],
) -> list[tuple[int, int]]:
    """Orient each fragment with *inside* on its left, dropping fragments with *inside* on both sides or neither."""
    edges: list[tuple[int, int]] = []
    for (i, j), h in zip(fragments, offsets, strict=True):
        p, q = points[i], points[j]
        dx, dy = q[0] - p[0], q[1] - p[1]
        length = math.hypot(dx, dy)
        mx, my = (p[0] + q[0]) / 2, (p[1] + q[1]) / 2
        nx, ny = -dy / length * h, dx / length * h
        left = inside((mx + nx, my + ny))
        right = inside((mx - nx, my - ny))
        if left and not right:
            edges.append((i, j))
        elif right and not left:
            edges.append((j, i))
    return edges


def _trace_rings(
    edges: Sequence[tuple[int, int]],
    points: Sequence[tuple[float, float]],
) -> list[list[int]]:
    """Link directed boundary edges into closed rings.

    At a vertex with several unused outgoing edges the sharpest left turn
    is taken, and any ring that still revisits a vertex is split there, so
    every returned ring is simple (no repeated vertices).
    """
    outgoing: dict[int, list[int]] = {}
    for k, (s, _) in enumerate(edges):
        outgoing.setdefault(s, []).append(k)
    used = [False] * len(edges)
    rings: list[list[int]] = []
    for first in range(len(edges)):
        if used[first]:
            continue
        ring: list[int] = []
        closed = False
        k = first
        while True:
            used[k] = True
            s, t = edges[k]
            ring.append(s)
            if t == edges[first][0]:
                closed = True
                break
            candidates = [c for c in outgoing.get(t, []) if not used[c]]
            if not candidates:
                break
            dx, dy = points[t][0] - points[s][0], points[t][1] - points[s][1]

            def _turn(c: int, dx: float = dx, dy: float = dy, t: int = t) -> float:
                nx = points[edges[c][1]][0] - points[t][0]
                ny = points[edges[c][1]][1] - points[t][1]
                return math.atan2(dx * ny - dy * nx, dx * nx + dy * ny)

            k = max(candidates, key=_turn)
        if not closed:
            # A dangling chain is not a boundary; closing it implicitly would invent an edge.
            logger.warning("polygon difference: dropped an unclosed boundary chain of %d vertices", len(ring))
            continue
        rings.extend(_split_ring_at_repeats(ring))
    return rings


def _split_ring_at_repeats(ring: Sequence[int]) -> list[list[int]]:
    """Split a ring that touches itself into simple sub-rings."""
    result: list[list[int]] = []
    path: list[int] = []
    position: dict[int, int] = {}
    for v in ring:
        if v in position:
            k = position[v]
            result.append(path[k:])
            for w in path[k + 1 :]:
                del position[w]
            del path[k + 1 :]
        else:
            position[v] = len(path)
            path.append(v)
    result.append(path)
    return [r for r in result if len(r) >= 3]


def _drop_collinear(
    ring: list[int],
    points: Sequence[tuple[float, float]],
    keep: set[int],
    tol: float,
) -> list[int]:
    """Remove straight-through vertices introduced by edge splitting (inputs' own vertices are kept)."""
    changed = True
    while changed and len(ring) > 3:
        changed = False
        for k in range(len(ring)):
            v = ring[k]
            if v in keep:
                continue
            p, q, r = points[ring[k - 1]], points[v], points[ring[(k + 1) % len(ring)]]
            ax, ay = q[0] - p[0], q[1] - p[1]
            bx, by = r[0] - q[0], r[1] - q[1]
            base = math.hypot(r[0] - p[0], r[1] - p[1])
            if base > 0 and abs(ax * by - ay * bx) <= tol * base and ax * bx + ay * by > 0:
                del ring[k]
                changed = True
                break
    return ring


def _difference_rings(
    outer: Sequence[tuple[float, float]],
    inners: Sequence[Sequence[tuple[float, float]]],
    cuts: Sequence[float] = (),
) -> list[Polygon2D]:
    """Boundary rings of *outer* minus *inners*, optionally sliced by vertical lines.

    Builds the planar overlay of every input edge (plus a vertical line at
    each x in *cuts*), keeps each edge fragment that has the result region
    on exactly one side, and traces the kept fragments into rings.  Outer
    boundaries come back counter-clockwise and holes clockwise; no ring
    repeats a vertex.  With *cuts*, each vertical strip between cut lines
    is traced separately, so a ring never crosses a cut.
    """
    if len(outer) < 3:
        return []
    outer_ring = list(outer)
    inner_rings = [list(r) for r in inners if len(r) >= 3]
    rings_in = [outer_ring, *inner_rings]
    ys = [p[1] for r in rings_in for p in r]
    # Tolerances follow the outer polygon's size: a large or far-away inner
    # must not inflate them and swallow the outer's own features.
    scale = max(
        max(p[0] for p in outer_ring) - min(p[0] for p in outer_ring),
        max(p[1] for p in outer_ring) - min(p[1] for p in outer_ring),
    )
    if scale <= 0:
        return []
    tol = 1e-9 * scale
    probe = 1e-7 * scale

    segments: list[tuple[tuple[float, float], tuple[float, float]]] = []
    for r in rings_in:
        segments.extend((r[i], r[(i + 1) % len(r)]) for i in range(len(r)))
    pad = scale
    segments.extend(((c, min(ys) - pad), (c, max(ys) + pad)) for c in cuts)

    snapper = _PointSnapper(tol)
    # Register the input vertices first so they keep their exact coordinates.
    keep = {snapper.snap(p) for r in rings_in for p in r}
    fragments = sorted(_split_segments(segments, snapper))
    points = snapper.points
    offsets = _probe_offsets(fragments, points, probe)
    order = {p: k for k, p in reversed(list(enumerate(outer_ring)))}

    def in_difference(p: tuple[float, float]) -> bool:
        return _point_in_polygon_2d(p, outer_ring) and not any(_point_in_polygon_2d(p, r) for r in inner_rings)

    bounds = [-math.inf, *sorted(set(cuts)), math.inf]
    rings: list[Polygon2D] = []
    for lo, hi in pairwise(bounds):

        def in_strip(p: tuple[float, float], lo: float = lo, hi: float = hi) -> bool:
            return lo < p[0] < hi and in_difference(p)

        edges = _boundary_edges(fragments, offsets, points, in_strip)
        for ring in _trace_rings(edges, points):
            ring = _drop_collinear(ring, points, keep, tol)
            poly = [points[v] for v in ring]
            if len(poly) >= 3 and abs(polygon_area_2d(poly)) > tol * scale:
                rings.append(_rotate_to_first_input_vertex(poly, order))
    return rings


def _rotate_to_first_input_vertex(
    poly: Polygon2D,
    order: dict[tuple[float, float], int],
) -> Polygon2D:
    """Rotate *poly* so it starts at the reference vertex with the lowest index in *order*."""
    starts = [(order[p], k) for k, p in enumerate(poly) if p in order]
    if not starts:
        return poly
    k = min(starts)[1]
    return poly[k:] + poly[:k]


def polygon_difference_2d(
    outer: Sequence[tuple[float, float]],
    inner: Sequence[tuple[float, float]],
) -> Polygon2D | None:
    """Subtract *inner* from *outer*, returning one clean simple polygon.

    *inner* may lie anywhere: inside *outer*, across its edge, flush with a
    corner, or partly outside it.  Either winding is accepted for both
    inputs.  The result is counter-clockwise, simple, and has no
    duplicate, coincident, or zero-width-slit vertices, so it can be passed
    straight to [create_block][idfkit.zoning.create_block] or used as a
    surface outline.  It starts at the first vertex of *outer* that
    survives, and the vertices of *outer* and *inner* on its boundary are
    kept even when collinear.

    A single ring cannot describe every difference.  When *inner* sits
    strictly inside *outer* the result has a hole, and when *inner* cuts
    *outer* in two the result is several polygons.  EnergyPlus surfaces
    cannot have holes, and the old "bridge/slit" ring (two coincident edges
    joining the hole to the boundary) produces degenerate surfaces, so this
    function raises instead.  Use
    [polygon_difference_parts_2d][idfkit.geometry.polygon_difference_parts_2d]
    for those cases: it returns hole-free pieces that together cover the
    difference.

    Args:
        outer: Polygon to subtract from.
        inner: Polygon to subtract.

    Returns:
        The difference polygon (counter-clockwise), or ``None`` when *inner*
        covers *outer* entirely.

    Raises:
        ValueError: If the difference has a hole or more than one piece.

    Examples:
        >>> polygon_difference_2d([(0, 0), (10, 0), (10, 10), (0, 10)], [(5, 5), (10, 5), (10, 10), (5, 10)])
        [(0, 0), (10, 0), (10, 5), (5, 5), (5, 10), (0, 10)]
    """
    rings = _difference_rings(outer, [inner])
    if not rings:
        return None
    holes = sum(1 for r in rings if polygon_area_2d(r) < 0)
    if len(rings) == 1 and not holes:
        return rings[0]
    if holes:
        detail = f"has {holes} hole(s); inner lies inside outer, touching its boundary at most at isolated points"
    else:
        detail = f"splits into {len(rings)} separate polygons"
    msg = (
        f"polygon_difference_2d: the difference {detail}, which one simple polygon cannot represent. "
        "Use polygon_difference_parts_2d() to get hole-free pieces."
    )
    raise ValueError(msg)


def polygon_difference_parts_2d(
    outer: Sequence[tuple[float, float]],
    *inners: Sequence[tuple[float, float]],
) -> list[Polygon2D]:
    """Subtract one or more polygons from *outer*, returning hole-free pieces.

    The pieces are simple, counter-clockwise, free of duplicate or
    coincident vertices, and do not overlap; together they cover exactly
    ``outer - inner_1 - inner_2 - ...``.  Every piece is valid as an
    EnergyPlus surface outline or a [create_block][idfkit.zoning.create_block]
    footprint.

    A result that would have a hole (an *inner* strictly inside *outer*)
    is cut open by vertical lines, giving notched pieces whose shared cut
    edges line up.  The largest hole is cut through its middle, and a hole
    that an earlier cut already crosses gets no cut of its own, so holes
    whose middles nearly line up share one cut instead of leaving a sliver
    piece between two.  A result that is already hole-free
    is returned as is: one piece for an edge or corner cut-out, several
    when the *inners* split *outer* apart.

    Args:
        outer: Polygon to subtract from.
        *inners: Polygons to subtract.  They may overlap each other, touch,
            or extend past *outer*.

    Returns:
        The pieces, largest first.  Empty when nothing remains.

    Examples:
        A 1 m border left by a centred 8 x 8 cut-out comes back as two
        U-shaped halves:

        >>> parts = polygon_difference_parts_2d(
        ...     [(0, 0), (10, 0), (10, 10), (0, 10)],
        ...     [(1, 1), (9, 1), (9, 9), (1, 9)],
        ... )
        >>> len(parts), round(sum(polygon_area_2d(p) for p in parts), 6)
        (2, 36.0)
    """
    rings = _difference_rings(outer, inners)
    holes = [r for r in rings if polygon_area_2d(r) < 0]
    if holes:
        rings = _difference_rings(outer, inners, _hole_cuts(holes))
        if any(polygon_area_2d(r) < 0 for r in rings):  # pragma: no cover - every hole is crossed by a cut
            msg = "polygon_difference_parts_2d: failed to cut the difference into hole-free pieces"
            raise RuntimeError(msg)
    return sorted(rings, key=polygon_area_2d, reverse=True)


def _hole_cuts(holes: Sequence[Polygon2D]) -> list[float]:
    """Choose the x of the vertical lines that break *holes* open, as few as needed.

    A cut runs across the whole polygon, so a line through one hole also
    breaks any other hole whose x-range it crosses.  The largest hole is cut
    through its middle first, and a hole an earlier cut already crosses gets
    no cut of its own.  Two holes with nearly the same middle would
    otherwise get two cuts a hair apart, leaving sliver pieces between them.

    Examples:
        >>> _hole_cuts([[(5, 5), (5, 15), (15, 15), (15, 5)], [(5.01, 20), (5.01, 28), (13.01, 28), (13.01, 20)]])
        [10.0]
        >>> _hole_cuts([[(5, 5), (5, 15), (15, 15), (15, 5)], [(40, 5), (40, 15), (50, 15), (50, 5)]])
        [10.0, 45.0]
    """
    cuts: list[float] = []
    for hole in sorted(holes, key=polygon_area_2d):  # holes are clockwise: most negative = largest first
        lo = min(p[0] for p in hole)
        hi = max(p[0] for p in hole)
        if not any(lo < c < hi for c in cuts):
            cuts.append((lo + hi) / 2)
    return cuts


def polygon_contains_2d(
    outer: Sequence[tuple[float, float]],
    inner: Sequence[tuple[float, float]],
) -> bool:
    """Return ``True`` if all vertices of *inner* are inside *outer*."""
    return all(_point_in_polygon_2d(p, outer) for p in inner)


# ---------------------------------------------------------------------------
# Surface Intersection and Boundary Matching
# ---------------------------------------------------------------------------


def intersect_match(doc: AnyIDFDocument) -> None:
    """Intersect and match adjacent interzone surfaces, splitting as needed.

    Coplanar, oppositely-facing surfaces that overlap are split into
    congruent matched fragments (interior ``Surface`` boundary conditions)
    plus exterior remainders.  A single surface abutting several smaller
    neighbours is split into one matched fragment per neighbour — the
    long-wall-shared-with-many-zones case.  The document is modified in place.

    Args:
        doc: The document to modify in-place.

    !!! note
        This is a thin wrapper over
        [`intersect_and_match`][idfkit.surface_matching.intersect_and_match],
        which returns a
        [`MatchReport`][idfkit.surface_matching.MatchReport] and accepts a
        [`MatchOptions`][idfkit.surface_matching.MatchOptions] for tuning
        tolerances and scope.  Call it directly when you need either.
    """
    from .surface_matching import intersect_and_match

    intersect_and_match(doc)
