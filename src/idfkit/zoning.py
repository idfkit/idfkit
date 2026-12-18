"""Automatic thermal zoning for EnergyPlus models.

Splits a 2-D building footprint into thermal zones using one of several
standard schemes and creates all ``Zone``, ``BuildingSurface:Detailed``,
and (optionally) ``Construction:AirBoundary`` objects needed for
simulation.

Three zoning schemes are provided:

* **by_storey** - one zone per floor.
* **core_perimeter** - one perimeter zone per footprint edge (four for a
  rectangle, named by orientation) plus an interior core zone per floor,
  for convex and concave (L, U, H, T) footprints alike.  Perimeter depth
  defaults to **4.57 m (15 ft)** per ASHRAE 90.1 Appendix G and the DOE
  prototype buildings.
* **custom** - the caller supplies named polygons for each floor.

Footprint helpers for common commercial shapes (rectangle, L, U, T, H,
courtyard) are included so users never have to compute vertices by hand.

Examples:
    ```python
    from idfkit import new_document
    from idfkit.zoning import (
        ZoningScheme,
        create_block,
        footprint_rectangle,
    )

    doc = new_document()
    zones = create_block(
        doc,
        name="Office",
        footprint=footprint_rectangle(50, 30),
        floor_to_floor=3.5,
        num_stories=3,
        zoning=ZoningScheme.CORE_PERIMETER,
        perimeter_depth=4.57,
    )
    ```
"""

from __future__ import annotations

import enum
import math
import warnings
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, overload

from ._caller import first_caller_outside_idfkit
from .geometry import (
    Polygon3D,
    Vector3D,
    _point_segment_distance,  # pyright: ignore[reportPrivateUsage]
    calculate_surface_area,
    get_surface_coords,
    polygon_contains_2d,
    polygon_difference_parts_2d,
    set_surface_coords,
    triangulate_2d,
)
from .geometry_builders import (
    WALL_ORDER,
    HorizontalAdjacency,
    counter_clockwise_footprint,
    detect_horizontal_adjacencies,
    get_geometry_convention,
    horizontal_poly,
    link_horizontal_surfaces,
    split_horizontal_surface_by_regions,
)
from .versioned import as_version
from .versions import version_string

if TYPE_CHECKING:
    from .document import AnyIDFDocument
    from .objects import IDFObject

__all__ = [
    "ASHRAE_PERIMETER_DEPTH",
    "ZoneFootprint",
    "ZonedBlock",
    "ZoningScheme",
    "create_block",
    "create_courtyard_block",
    "footprint_courtyard",
    "footprint_courtyard_parts",
    "footprint_h_shape",
    "footprint_l_shape",
    "footprint_rectangle",
    "footprint_t_shape",
    "footprint_u_shape",
    "link_blocks",
]

# ASHRAE 90.1 Appendix G default perimeter depth (15 ft ≈ 4.57 m).
ASHRAE_PERIMETER_DEPTH: float = 4.57

# Shortest edge, and smallest gap between non-adjacent edges, that a
# core-perimeter zone polygon may have (metres).
_GEOMETRY_TOL: float = 1e-3


# ---------------------------------------------------------------------------
# ZoningScheme enum
# ---------------------------------------------------------------------------


class ZoningScheme(enum.Enum):
    """Thermal zoning strategy.

    Attributes:
        BY_STOREY: One zone per floor.
        CORE_PERIMETER: Core + one perimeter zone per footprint edge, per floor.
        CUSTOM: User-supplied zone polygons per floor.
    """

    BY_STOREY = "by_storey"
    CORE_PERIMETER = "core_perimeter"
    CUSTOM = "custom"


# ---------------------------------------------------------------------------
# Footprint generators
# ---------------------------------------------------------------------------


def footprint_rectangle(
    width: float,
    depth: float,
    origin: tuple[float, float] = (0.0, 0.0),
) -> list[tuple[float, float]]:
    """Return a rectangular footprint (counter-clockwise).

    Args:
        width: Dimension along the X axis (metres).
        depth: Dimension along the Y axis (metres).
        origin: ``(x, y)`` of the lower-left corner.
    """
    x, y = origin
    return [(x, y), (x + width, y), (x + width, y + depth), (x, y + depth)]


def footprint_l_shape(
    width: float,
    depth: float,
    wing_width: float,
    wing_depth: float,
    origin: tuple[float, float] = (0.0, 0.0),
) -> list[tuple[float, float]]:
    """Return an L-shaped footprint (counter-clockwise).

    The *base* rectangle runs from the origin along ``width`` (X) and
    ``depth`` (Y).  A shorter wing extends upward from the left side
    with dimensions ``wing_width`` x ``wing_depth``.

        ```text
        ┌────────┐
        │  wing  │
        │        │
        ├────────┴──────────┐
        │      base         │
        └───────────────────┘
        ```

    Args:
        width: Base width (X).
        depth: Base depth (Y).
        wing_width: Wing width (X), must be <= *width*.
        wing_depth: Wing depth (Y), added above the base.
        origin: ``(x, y)`` of the lower-left corner.
    """
    if wing_width > width:
        msg = f"wing_width ({wing_width}) must be <= width ({width})"
        raise ValueError(msg)
    x, y = origin
    return [
        (x, y),
        (x + width, y),
        (x + width, y + depth),
        (x + wing_width, y + depth),
        (x + wing_width, y + depth + wing_depth),
        (x, y + depth + wing_depth),
    ]


def footprint_u_shape(
    width: float,
    depth: float,
    courtyard_width: float,
    courtyard_depth: float,
    origin: tuple[float, float] = (0.0, 0.0),
) -> list[tuple[float, float]]:
    """Return a U-shaped footprint (counter-clockwise).

    The overall bounding box is ``width`` x ``depth``.  A rectangular
    courtyard is cut from the top centre of the footprint.

        ```text
        ┌──────┐    ┌──────┐
        │      │    │      │
        │      └────┘      │
        │                  │
        └──────────────────┘
        ```

    Args:
        width: Overall width (X).
        depth: Overall depth (Y).
        courtyard_width: Width of the courtyard opening (X).
        courtyard_depth: Depth of the courtyard from the top edge (Y).
        origin: ``(x, y)`` of the lower-left corner.
    """
    if courtyard_width >= width:
        msg = f"courtyard_width ({courtyard_width}) must be < width ({width})"
        raise ValueError(msg)
    if courtyard_depth >= depth:
        msg = f"courtyard_depth ({courtyard_depth}) must be < depth ({depth})"
        raise ValueError(msg)
    x, y = origin
    cx_left = x + (width - courtyard_width) / 2
    cx_right = cx_left + courtyard_width
    cy_bottom = y + depth - courtyard_depth
    return [
        (x, y),
        (x + width, y),
        (x + width, y + depth),
        (cx_right, y + depth),
        (cx_right, cy_bottom),
        (cx_left, cy_bottom),
        (cx_left, y + depth),
        (x, y + depth),
    ]


def footprint_t_shape(
    base_width: float,
    base_depth: float,
    top_width: float,
    top_depth: float,
    origin: tuple[float, float] = (0.0, 0.0),
) -> list[tuple[float, float]]:
    """Return a T-shaped footprint (counter-clockwise).

    A narrower base rectangle is centred below a wider top bar.

        ```text
        ┌──────────────────────┐
        │       top bar        │
        └───┐              ┌───┘
            │    base      │
            └──────────────┘
        ```

    Args:
        base_width: Width of the stem (X).
        base_depth: Depth of the stem (Y).
        top_width: Width of the top bar (X), must be >= *base_width*.
        top_depth: Depth of the top bar (Y).
        origin: ``(x, y)`` of the lower-left corner of the stem.
    """
    if top_width < base_width:
        msg = f"top_width ({top_width}) must be >= base_width ({base_width})"
        raise ValueError(msg)
    x, y = origin
    overhang = (top_width - base_width) / 2
    return [
        (x, y),
        (x + base_width, y),
        (x + base_width, y + base_depth),
        (x + base_width + overhang, y + base_depth),
        (x + base_width + overhang, y + base_depth + top_depth),
        (x - overhang, y + base_depth + top_depth),
        (x - overhang, y + base_depth),
        (x, y + base_depth),
    ]


def footprint_h_shape(
    width: float,
    depth: float,
    courtyard_width: float,
    courtyard_depth: float,
    origin: tuple[float, float] = (0.0, 0.0),
) -> list[tuple[float, float]]:
    """Return an H-shaped footprint (counter-clockwise).

    Two symmetrical courtyards are cut from the left and right sides of
    the bounding rectangle.

        ```text
        ┌──────┐    ┌──────┐
        │      └────┘      │
        │     connector    │
        │      ┌────┐      │
        └──────┘    └──────┘
        ```

    Args:
        width: Overall width (X).
        depth: Overall depth (Y).
        courtyard_width: Width of each courtyard notch (X).
        courtyard_depth: Depth of each courtyard notch (Y).
        origin: ``(x, y)`` of the lower-left corner.
    """
    if courtyard_width >= width:
        msg = f"courtyard_width ({courtyard_width}) must be < width ({width})"
        raise ValueError(msg)
    if 2 * courtyard_depth >= depth:
        msg = f"2 * courtyard_depth ({2 * courtyard_depth}) must be < depth ({depth})"
        raise ValueError(msg)
    x, y = origin
    w2 = (width - courtyard_width) / 2
    cy_bot_top = y + courtyard_depth
    cy_top_bot = y + depth - courtyard_depth
    cx_left = x + w2
    cx_right = x + w2 + courtyard_width
    return [
        (x, y),
        (cx_left, y),
        (cx_left, cy_bot_top),
        (cx_right, cy_bot_top),
        (cx_right, y),
        (x + width, y),
        (x + width, y + depth),
        (cx_right, y + depth),
        (cx_right, cy_top_bot),
        (cx_left, cy_top_bot),
        (cx_left, y + depth),
        (x, y + depth),
    ]


def footprint_courtyard(
    outer_width: float,
    outer_depth: float,
    inner_width: float,
    inner_depth: float,
    origin: tuple[float, float] = (0.0, 0.0),
) -> list[tuple[float, float]]:
    """Return a courtyard (donut) footprint as a single slit polygon.

    !!! warning "Deprecated"
        Use [footprint_courtyard_parts][idfkit.zoning.footprint_courtyard_parts]
        for hole-free pieces, or
        [create_courtyard_block][idfkit.zoning.create_courtyard_block] to build
        the block directly.  This function emits a ``DeprecationWarning`` and
        will be removed in a future release.

    The polygon traces the outer boundary counter-clockwise, steps into
    the courtyard through a zero-width slit from the left edge, traces the
    courtyard clockwise, and returns along the slit.  The area is right,
    but the slit vertex appears twice and the slit is traversed in both
    directions, so [create_block][idfkit.zoning.create_block] turns it into
    two overlapping, opposite-facing exterior walls and a self-touching
    floor and roof, which EnergyPlus rejects.  EnergyPlus surfaces cannot
    have holes, so a courtyard has to be split into several simple pieces.

        ```text
        ┌──────────────────┐
        │  ┌────────────┐  │
        │  │  courtyard │  │
        │  └────────────┘  │
        └──────────────────┘
        ```

    Args:
        outer_width: Outer bounding box width (X).
        outer_depth: Outer bounding box depth (Y).
        inner_width: Courtyard width (X), must be < *outer_width*.
        inner_depth: Courtyard depth (Y), must be < *outer_depth*.
        origin: ``(x, y)`` of the lower-left corner.
    """
    warnings.warn(
        "footprint_courtyard() returns a slit polygon that create_block() turns into overlapping walls; "
        "use idfkit.zoning.footprint_courtyard_parts() or idfkit.zoning.create_courtyard_block() instead",
        DeprecationWarning,
        stacklevel=2,
    )
    _check_courtyard_dims(outer_width, outer_depth, inner_width, inner_depth)
    x, y = origin
    ix0, iy0 = _courtyard_inner_origin(outer_width, outer_depth, inner_width, inner_depth, origin)
    ix1 = ix0 + inner_width
    iy1 = iy0 + inner_depth
    return [
        # Outer rectangle (CCW)
        (x, y),
        (x + outer_width, y),
        (x + outer_width, y + outer_depth),
        (x, y + outer_depth),
        # Slit down to inner (from outer top-left back down to inner)
        (x, iy0),  # slit entry
        # Inner rectangle (CW to cut a hole)
        (ix0, iy0),
        (ix0, iy1),
        (ix1, iy1),
        (ix1, iy0),
        # Slit back out
        (x, iy0),  # slit exit (same point, degenerate edge)
    ]


def footprint_courtyard_parts(
    outer_width: float,
    outer_depth: float,
    inner_width: float,
    inner_depth: float,
    origin: tuple[float, float] = (0.0, 0.0),
) -> list[list[tuple[float, float]]]:
    """Return a centred-courtyard footprint as hole-free pieces.

    EnergyPlus surfaces cannot have holes, so the ring around the
    courtyard is cut by a vertical line through the courtyard's centre
    into two U-shaped halves.  The pieces are simple, counter-clockwise,
    free of repeated or coincident vertices, and do not overlap; their
    areas add up to ``outer_width * outer_depth - inner_width * inner_depth``.
    The two cut edges are shared exactly, so passing the pieces as
    ``CUSTOM`` zones of one block (which
    [create_courtyard_block][idfkit.zoning.create_courtyard_block] does)
    makes them interior walls.

        ```text
        ┌─────────┬─────────┐
        │  ┌──────┴──────┐  │
        │  │  courtyard  │  │
        │  └──────┬──────┘  │
        └─────────┴─────────┘
        ```

    Args:
        outer_width: Outer bounding box width (X).
        outer_depth: Outer bounding box depth (Y).
        inner_width: Courtyard width (X), must be < *outer_width*.
        inner_depth: Courtyard depth (Y), must be < *outer_depth*.
        origin: ``(x, y)`` of the lower-left corner.

    Returns:
        The pieces, largest first.

    Examples:
        >>> from idfkit.geometry import polygon_area_2d
        >>> parts = footprint_courtyard_parts(50, 40, 20, 10)
        >>> parts[0]
        [(0.0, 0.0), (25.0, 0.0), (25.0, 15.0), (15.0, 15.0), (15.0, 25.0), (25.0, 25.0), (25.0, 40.0), (0.0, 40.0)]
        >>> sum(polygon_area_2d(p) for p in parts)
        1800.0
    """
    for label, value in (("inner_width", inner_width), ("inner_depth", inner_depth)):
        if value <= 0:
            msg = f"{label} ({value}) must be > 0"
            raise ValueError(msg)
    _check_courtyard_dims(outer_width, outer_depth, inner_width, inner_depth)
    outer = footprint_rectangle(outer_width, outer_depth, origin)
    inner_origin = _courtyard_inner_origin(outer_width, outer_depth, inner_width, inner_depth, origin)
    inner = footprint_rectangle(inner_width, inner_depth, inner_origin)
    return [[(float(px), float(py)) for px, py in part] for part in polygon_difference_parts_2d(outer, inner)]


def _courtyard_inner_origin(
    outer_width: float,
    outer_depth: float,
    inner_width: float,
    inner_depth: float,
    origin: tuple[float, float],
) -> tuple[float, float]:
    """Lower-left corner of a courtyard centred in the outer rectangle."""
    x, y = origin
    return (x + (outer_width - inner_width) / 2, y + (outer_depth - inner_depth) / 2)


def _check_courtyard_dims(outer_width: float, outer_depth: float, inner_width: float, inner_depth: float) -> None:
    if inner_width >= outer_width:
        msg = f"inner_width ({inner_width}) must be < outer_width ({outer_width})"
        raise ValueError(msg)
    if inner_depth >= outer_depth:
        msg = f"inner_depth ({inner_depth}) must be < outer_depth ({outer_depth})"
        raise ValueError(msg)


# ---------------------------------------------------------------------------
# Core-perimeter polygon splitting
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ZoneFootprint:
    """Named 2-D polygon for one thermal zone on one floor."""

    name_suffix: str  # e.g. "Core", "Perimeter_South"
    polygon: list[tuple[float, float]]


def _offset_edge(
    p1: tuple[float, float],
    p2: tuple[float, float],
    dist: float,
) -> tuple[tuple[float, float], tuple[float, float]]:
    """Offset a directed edge inward (to the left) by *dist*."""
    dx = p2[0] - p1[0]
    dy = p2[1] - p1[1]
    length = math.hypot(dx, dy)
    if length < 1e-12:
        return p1, p2
    # Inward normal (left of travel direction)
    nx = -dy / length * dist
    ny = dx / length * dist
    return (p1[0] + nx, p1[1] + ny), (p2[0] + nx, p2[1] + ny)


def _line_intersection(
    a1: tuple[float, float],
    a2: tuple[float, float],
    b1: tuple[float, float],
    b2: tuple[float, float],
) -> tuple[float, float] | None:
    """Intersection of infinite lines through (a1,a2) and (b1,b2)."""
    d1x = a2[0] - a1[0]
    d1y = a2[1] - a1[1]
    d2x = b2[0] - b1[0]
    d2y = b2[1] - b1[1]
    denom = d1x * d2y - d1y * d2x
    if abs(denom) < 1e-12:
        return None  # parallel
    t = ((b1[0] - a1[0]) * d2y - (b1[1] - a1[1]) * d2x) / denom
    return (a1[0] + t * d1x, a1[1] + t * d1y)


def _polygon_area_signed(poly: list[tuple[float, float]]) -> float:
    """Signed area of a 2-D polygon (positive = CCW)."""
    n = len(poly)
    area = 0.0
    for i in range(n):
        j = (i + 1) % n
        area += poly[i][0] * poly[j][1]
        area -= poly[j][0] * poly[i][1]
    return area / 2.0


def _inset_polygon_2d(
    footprint: list[tuple[float, float]],
    depth: float,
) -> list[tuple[float, float]] | None:
    """Offset a simple CCW polygon inward by *depth*, vertex for vertex.

    Each edge moves inward by *depth* and consecutive offset lines are
    intersected, so the result has one vertex, and one edge, per input
    vertex and edge; a vertex between two collinear edges moves straight
    in along their shared normal.  Returns ``None`` unless that is one simple
    counter-clockwise polygon whose every edge is at least
    ``_GEOMETRY_TOL`` long and runs the same way as its input edge: a wing
    narrower than ``2 * depth`` reverses its edges, and a core that
    splits in two or pinches crosses or touches itself.
    """
    n = len(footprint)
    if n < 3:
        return None

    # Offset each edge inward
    offset_edges: list[tuple[tuple[float, float], tuple[float, float]]] = []
    for i in range(n):
        p1 = footprint[i]
        p2 = footprint[(i + 1) % n]
        offset_edges.append(_offset_edge(p1, p2, depth))

    # Intersect consecutive offset edges to find inner vertices
    inner: list[tuple[float, float]] = []
    for i in range(n):
        prev = (i - 1) % n
        pt = _line_intersection(
            offset_edges[prev][0],
            offset_edges[prev][1],
            offset_edges[i][0],
            offset_edges[i][1],
        )
        if pt is None:
            # Parallel neighbours: collinear edges running the same way share one offset
            # line, so the vertex between them moves straight in.  Anything else (a
            # zero-length edge, or an edge doubling back on the previous one) is degenerate.
            (a1, a2), (b1, b2) = offset_edges[prev], offset_edges[i]
            if (a2[0] - a1[0]) * (b2[0] - b1[0]) + (a2[1] - a1[1]) * (b2[1] - b1[1]) <= 0:
                return None
            pt = b1
        inner.append(pt)

    if _polygon_area_signed(inner) < _GEOMETRY_TOL**2:
        return None  # collapsed or inside out
    for i in range(n):
        j = (i + 1) % n
        ox, oy = footprint[j][0] - footprint[i][0], footprint[j][1] - footprint[i][1]
        ix, iy = inner[j][0] - inner[i][0], inner[j][1] - inner[i][1]
        if math.hypot(ix, iy) < _GEOMETRY_TOL or ox * ix + oy * iy <= 0:
            return None  # edge vanished or reversed
    if not _polygon_is_simple(inner, _GEOMETRY_TOL):
        return None  # core split, pinched or folded
    return inner


def _segments_intersect(
    a1: tuple[float, float],
    a2: tuple[float, float],
    b1: tuple[float, float],
    b2: tuple[float, float],
) -> bool:
    """Check whether two line segments (a1-a2) and (b1-b2) cross."""
    d1x = a2[0] - a1[0]
    d1y = a2[1] - a1[1]
    d2x = b2[0] - b1[0]
    d2y = b2[1] - b1[1]
    denom = d1x * d2y - d1y * d2x
    if abs(denom) < 1e-12:
        return False  # parallel
    t = ((b1[0] - a1[0]) * d2y - (b1[1] - a1[1]) * d2x) / denom
    u = ((b1[0] - a1[0]) * d1y - (b1[1] - a1[1]) * d1x) / denom
    eps = 1e-10
    return eps < t < 1 - eps and eps < u < 1 - eps


def _classify_edge_orientation(
    p1: tuple[float, float],
    p2: tuple[float, float],
) -> str:
    """Classify a footprint edge as north / south / east / west.

    Uses the outward-facing normal of the edge (right-hand side of
    the CCW travel direction).
    """
    dx = p2[0] - p1[0]
    dy = p2[1] - p1[1]
    # Outward normal (right of travel for CCW polygon)
    nx = dy
    ny = -dx
    # Cardinal direction via atan2: angle from +Y measured CW
    angle = math.degrees(math.atan2(nx, ny)) % 360
    if angle < 45 or angle >= 315:
        return "North"
    if 45 <= angle < 135:
        return "East"
    if 135 <= angle < 225:
        return "South"
    return "West"


def _core_perimeter_quads(
    footprint: list[tuple[float, float]],
    depth: float,
) -> list[ZoneFootprint] | None:
    """Split a footprint into one perimeter quad per edge plus a core.

    The core is the footprint offset inward by *depth*
    (``_inset_polygon_2d``); each footprint edge and the matching core
    edge bound one perimeter quad.  Returns ``None`` if the footprint is
    not simple or the core is not one simple polygon.

    That is enough for the zones to tile the footprint exactly, convex or
    not.  Each core edge lies on its footprint edge's inward offset line
    and runs the same way, so each quad is a trapezoid: simple and
    counter-clockwise.  The footprint's boundary minus the core's equals
    the sum of the quads' boundaries (the connecting edges cancel), so at
    every point the footprint's winding number minus the core's equals the
    sum of the quads'.  All of them are 0 or 1, so the core lies inside the
    footprint and the quads cover the rest exactly once.
    """
    if not _polygon_is_simple(footprint, _GEOMETRY_TOL):
        return None
    inner = _inset_polygon_2d(footprint, depth)
    if inner is None:
        return None

    n = len(footprint)
    # Count zones per orientation so we can append indices if duplicates arise
    orient_count: dict[str, int] = {}
    zones: list[ZoneFootprint] = []

    for i in range(n):
        j = (i + 1) % n
        orientation = _classify_edge_orientation(footprint[i], footprint[j])
        orient_count[orientation] = orient_count.get(orientation, 0) + 1
        count = orient_count[orientation]
        suffix = f"Perimeter_{orientation}" if count == 1 else f"Perimeter_{orientation}_{count}"
        # Perimeter zone: quad from outer edge to inner edge
        zones.append(ZoneFootprint(suffix, [footprint[i], footprint[j], inner[j], inner[i]]))

    # Rename first occurrence if there are duplicates
    for orient, cnt in orient_count.items():
        if cnt > 1:
            target = f"Perimeter_{orient}"
            for k, z in enumerate(zones):
                if z.name_suffix == target:
                    zones[k] = ZoneFootprint(f"Perimeter_{orient}_1", z.polygon)
                    break

    zones.append(ZoneFootprint("Core", inner))
    return zones


def _segment_distance(
    a1: tuple[float, float],
    a2: tuple[float, float],
    b1: tuple[float, float],
    b2: tuple[float, float],
) -> float:
    """Shortest distance between segments *a1*-*a2* and *b1*-*b2* (0 if they cross)."""
    if _segments_intersect(a1, a2, b1, b2):
        return 0.0
    return min(
        _point_segment_distance(a1, b1, b2),
        _point_segment_distance(a2, b1, b2),
        _point_segment_distance(b1, a1, a2),
        _point_segment_distance(b2, a1, a2),
    )


def _polygon_is_simple(poly: list[tuple[float, float]], tol: float) -> bool:
    """Whether no two non-adjacent edges of *poly* come within *tol* of each other.

    This rejects crossing edges, a polygon pinched at a point and
    collinear edges that fold back over each other.
    """
    n = len(poly)
    for i in range(n):
        a1, a2 = poly[i], poly[(i + 1) % n]
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue  # last edge is adjacent to the first
            if _segment_distance(a1, a2, poly[j], poly[(j + 1) % n]) < tol:
                return False
    return True


def _split_core_perimeter(
    footprint: list[tuple[float, float]],
    depth: float,
    *,
    name: str = "",
) -> list[ZoneFootprint]:
    """Split a footprint into core + perimeter zones.

    Every footprint edge gets one perimeter zone of depth *depth*, and the
    inset footprint becomes the core.  Convex footprints and concave ones
    (L, U, H, T and other simple outlines) are split the same way, as long
    as the core stays one simple polygon inside the footprint.  Otherwise,
    for example when a wing is narrower than twice *depth*, the story is
    one zone and a ``UserWarning``, pointing at the caller's line, says so.
    """
    zones = _core_perimeter_quads(footprint, depth)
    if zones is not None:
        return zones
    block = f"block {name!r}" if name else "the block"
    warnings.warn(
        f"CORE_PERIMETER zoning built {block} as one zone per story: a {depth:g} m perimeter does not leave "
        "a single core inside the footprint (a wing may be narrower than twice the perimeter depth). "
        "Reduce perimeter_depth or pass the zones with ZoningScheme.CUSTOM.",
        UserWarning,
        stacklevel=first_caller_outside_idfkit(),
    )
    return [ZoneFootprint("Whole", footprint)]


# ---------------------------------------------------------------------------
# Surface creation internals
# ---------------------------------------------------------------------------


def _make_zone_name(base: str, story: int, num_stories: int, suffix: str) -> str:
    """Build a zone name following DOE prototype conventions.

    Examples:
        >>> _make_zone_name("Office", 1, 3, "Core")
        'Office Story 1 Core'
        >>> _make_zone_name("Office", 1, 1, "Whole")
        'Office'
        >>> _make_zone_name("Office", 1, 1, "Core")
        'Office Core'
    """
    parts: list[str] = [base]
    if num_stories > 1:
        parts.append(f"Story {story}")
    if suffix != "Whole":
        parts.append(suffix)
    return " ".join(parts)


@dataclass
class _StorySpec:
    """Zone layout for a single story."""

    story: int
    z_bot: float
    z_top: float
    zones: list[ZoneFootprint]


def _build_story_surfaces(
    doc: AnyIDFDocument,
    base_name: str,
    spec: _StorySpec,
    num_stories: int,
    *,
    all_story_specs: list[_StorySpec],
    air_boundary: bool,
) -> list[IDFObject]:
    """Create zones and surfaces for one story."""
    svp, clockwise = get_geometry_convention(doc)
    wall_order = WALL_ORDER.get((svp, clockwise), (0, 1, 2, 3))

    created: list[IDFObject] = []
    zone_names_this_story: list[str] = []

    for zf in spec.zones:
        zone_name = _make_zone_name(base_name, spec.story, num_stories, zf.name_suffix)
        zone_names_this_story.append(zone_name)

        # --- Zone ---
        zone = doc.zones.add(zone_name, validate=False)
        created.append(zone)

        fp = zf.polygon
        n = len(fp)

        # --- Exterior / inter-zone walls ---
        for j in range(n):
            p1 = fp[j]
            p2 = fp[(j + 1) % n]
            wall_name = f"{zone_name} Wall {j + 1}"

            # Determine if this wall edge is shared with another zone on
            # this story by checking if the reversed edge belongs to
            # another zone's polygon.
            adjacent_zone = _find_adjacent_zone(zf, spec.zones, base_name, spec.story, num_stories, p1, p2)

            if adjacent_zone is not None:
                bc = "Surface"
                bc_obj = adjacent_zone
                sun = "NoSun"
                wind = "NoWind"
            else:
                bc = "Outdoors"
                bc_obj = ""
                sun = "SunExposed"
                wind = "WindExposed"

            wall = doc["BuildingSurface:Detailed"].add(
                wall_name,
                surface_type="Wall",
                construction_name="",
                zone_name=zone_name,
                outside_boundary_condition=bc,
                outside_boundary_condition_object=bc_obj,
                sun_exposure=sun,
                wind_exposure=wind,
                validate=False,
            )
            corners = [
                Vector3D(p1[0], p1[1], spec.z_top),  # UL
                Vector3D(p1[0], p1[1], spec.z_bot),  # LL
                Vector3D(p2[0], p2[1], spec.z_bot),  # LR
                Vector3D(p2[0], p2[1], spec.z_top),  # UR
            ]
            poly = Polygon3D([corners[k] for k in wall_order])
            set_surface_coords(wall, poly)
            created.append(wall)

        # --- Floor ---
        floor_name = f"{zone_name} Floor"
        if spec.story == 1 and spec.z_bot == 0.0:
            floor_bc = "Ground"
            floor_bc_obj = ""
        elif spec.story == 1:
            # Elevated block (base_elevation > 0)
            floor_bc = "Outdoors"
            floor_bc_obj = ""
        else:
            # Link to the ceiling of the same zone suffix on the story below
            below_spec = all_story_specs[spec.story - 2]
            below_zone = _find_matching_zone_below(zf.name_suffix, below_spec, base_name, num_stories)
            floor_bc = "Surface"
            floor_bc_obj = f"{below_zone} Ceiling"

        floor_srf = doc["BuildingSurface:Detailed"].add(
            floor_name,
            surface_type="Floor",
            construction_name="",
            zone_name=zone_name,
            outside_boundary_condition=floor_bc,
            outside_boundary_condition_object=floor_bc_obj,
            sun_exposure="NoSun",
            wind_exposure="NoWind",
            validate=False,
        )
        set_surface_coords(floor_srf, horizontal_poly(fp, spec.z_bot, reverse=not clockwise))
        created.append(floor_srf)

        # --- Ceiling / Roof ---
        is_top = spec.story == num_stories
        if is_top:
            ceil_name = f"{zone_name} Roof"
            ceil_type = "Roof"
            ceil_bc = "Outdoors"
            ceil_bc_obj = ""
            ceil_sun = "SunExposed"
            ceil_wind = "WindExposed"
        else:
            ceil_name = f"{zone_name} Ceiling"
            ceil_type = "Ceiling"
            above_spec = all_story_specs[spec.story]
            above_zone = _find_matching_zone_above(zf.name_suffix, above_spec, base_name, num_stories)
            ceil_bc = "Surface"
            ceil_bc_obj = f"{above_zone} Floor"
            ceil_sun = "NoSun"
            ceil_wind = "NoWind"

        ceil_srf = doc["BuildingSurface:Detailed"].add(
            ceil_name,
            surface_type=ceil_type,
            construction_name="",
            zone_name=zone_name,
            outside_boundary_condition=ceil_bc,
            outside_boundary_condition_object=ceil_bc_obj,
            sun_exposure=ceil_sun,
            wind_exposure=ceil_wind,
            validate=False,
        )
        set_surface_coords(ceil_srf, horizontal_poly(fp, spec.z_top, reverse=clockwise))
        created.append(ceil_srf)

    # Optionally apply Construction:AirBoundary to inter-zone walls
    if air_boundary:
        _apply_air_boundaries(doc, created)

    return created


def _find_matching_zone_below(
    suffix: str,
    below_spec: _StorySpec,
    base_name: str,
    num_stories: int,
) -> str:
    """Find the zone name on the story below that matches *suffix*."""
    # Try exact suffix match first
    for zf in below_spec.zones:
        if zf.name_suffix == suffix:
            return _make_zone_name(base_name, below_spec.story, num_stories, zf.name_suffix)
    # Fallback: if zoning changed between stories, use the first zone
    return _make_zone_name(base_name, below_spec.story, num_stories, below_spec.zones[0].name_suffix)


def _find_matching_zone_above(
    suffix: str,
    above_spec: _StorySpec,
    base_name: str,
    num_stories: int,
) -> str:
    """Find the zone name on the story above that matches *suffix*."""
    for zf in above_spec.zones:
        if zf.name_suffix == suffix:
            return _make_zone_name(base_name, above_spec.story, num_stories, zf.name_suffix)
    return _make_zone_name(base_name, above_spec.story, num_stories, above_spec.zones[0].name_suffix)


def _edge_key(p1: tuple[float, float], p2: tuple[float, float]) -> tuple[float, float, float, float]:
    """Canonical key for an edge (rounded to avoid float issues)."""
    return (round(p1[0], 8), round(p1[1], 8), round(p2[0], 8), round(p2[1], 8))


def _find_adjacent_zone(
    current: ZoneFootprint,
    all_zones: list[ZoneFootprint],
    base_name: str,
    story: int,
    num_stories: int,
    p1: tuple[float, float],
    p2: tuple[float, float],
) -> str | None:
    """Check if the reversed edge (p2→p1) belongs to another zone polygon.

    Returns the wall surface name of the adjacent zone's matching wall,
    or ``None`` if the edge is exterior.
    """
    key_reversed = _edge_key(p2, p1)
    for zf in all_zones:
        if zf is current:
            continue
        other_fp = zf.polygon
        n = len(other_fp)
        for j in range(n):
            ep1 = other_fp[j]
            ep2 = other_fp[(j + 1) % n]
            if _edge_key(ep1, ep2) == key_reversed:
                other_zone_name = _make_zone_name(base_name, story, num_stories, zf.name_suffix)
                return f"{other_zone_name} Wall {j + 1}"
    return None


def _split_at_t_junctions(zones: Sequence[ZoneFootprint], tol: float = 1e-6) -> list[ZoneFootprint]:
    """Insert into each zone's edges the other zones' vertices lying on them.

    Where a zone's side meets two neighbours (a T-junction), or two sides overlap only in part, the
    side is cut at the neighbours' corners, so each piece is the exact reverse of a neighbour's edge
    and becomes a matched interzone wall rather than an exterior one.
    """
    out: list[ZoneFootprint] = []
    for zf in zones:
        others = [p for other in zones if other is not zf for p in other.polygon]
        ring: list[tuple[float, float]] = []
        n = len(zf.polygon)
        for i in range(n):
            a, b = zf.polygon[i], zf.polygon[(i + 1) % n]
            ring.append(a)
            dx, dy = b[0] - a[0], b[1] - a[1]
            length_sq = dx * dx + dy * dy
            if length_sq <= tol * tol:
                continue
            cuts: list[tuple[float, tuple[float, float]]] = []
            for p in others:
                t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length_sq
                if not 0.0 < t < 1.0:
                    continue
                if abs((p[0] - a[0]) * dy - (p[1] - a[1]) * dx) / math.sqrt(length_sq) > tol:
                    continue
                if math.hypot(p[0] - a[0], p[1] - a[1]) <= tol or math.hypot(p[0] - b[0], p[1] - b[1]) <= tol:
                    continue
                cuts.append((t, p))
            for _, p in sorted(cuts):
                if math.hypot(p[0] - ring[-1][0], p[1] - ring[-1][1]) > tol:
                    ring.append(p)
        out.append(ZoneFootprint(zf.name_suffix, ring))
    return out


def _warn_unless_tiling(footprint: Sequence[tuple[float, float]], zones: Sequence[ZoneFootprint]) -> None:
    """Warn when CUSTOM zones leave part of the footprint uncovered, spill outside it, or overlap.

    CUSTOM zoning builds the zones as given; the footprint itself is not extruded. Checked by area,
    and by the centroids of each zone's triangles lying inside the footprint and inside no other zone.
    """
    fp_area = abs(_polygon_area_signed(list(footprint)))
    zone_area = sum(abs(_polygon_area_signed(list(z.polygon))) for z in zones)
    problems: list[str] = []
    if abs(zone_area - fp_area) > 1e-6 * max(fp_area, 1.0):
        problems.append(f"the zones cover {zone_area:.6g} m2 but the footprint is {fp_area:.6g} m2")
    for zf in zones:
        poly = zf.polygon
        centroids = [
            ((poly[i][0] + poly[j][0] + poly[k][0]) / 3.0, (poly[i][1] + poly[j][1] + poly[k][1]) / 3.0)
            for i, j, k in triangulate_2d(poly)
        ]
        if not all(polygon_contains_2d(footprint, [c]) for c in centroids):
            problems.append(f"zone {zf.name_suffix!r} extends outside the footprint")
        for other in zones:
            if other is not zf and any(polygon_contains_2d(other.polygon, [c]) for c in centroids):
                problems.append(f"zone {zf.name_suffix!r} overlaps zone {other.name_suffix!r}")
                break
    if problems:
        warnings.warn(
            "CUSTOM zones do not tile the footprint (" + "; ".join(problems) + "). The zones are built as given "
            "and the footprint itself is not used",
            UserWarning,
            stacklevel=first_caller_outside_idfkit(),
        )


def _apply_air_boundaries(doc: AnyIDFDocument, created: list[IDFObject]) -> None:
    """Set ``Construction:AirBoundary`` on inter-zone walls.

    Creates a ``Construction:AirBoundary`` named ``"Air Boundary"`` unless the
    model already has one of that name, then assigns it to all
    ``Surface``-boundary walls.  Other air boundaries in the model are left alone.
    """
    air_name = "Air Boundary"
    # Construction:AirBoundary exists from EnergyPlus 9.2 on, so through AnyIDFDocument it is a key
    # that may be missing. ZonedBlock.build refuses an older model before anything reaches here, so
    # narrowing to 9.2 and later only restates that guard where the type checker can see it.
    air = as_version(doc, since="9.2")
    if air.getobject("Construction:AirBoundary", air_name) is None:
        doc.add("Construction:AirBoundary", air_name, validate=False)

    for obj in created:
        if obj.obj_type != "BuildingSurface:Detailed":
            continue
        st = getattr(obj, "surface_type", None) or ""
        bc = getattr(obj, "outside_boundary_condition", None) or ""
        if st.upper() == "WALL" and bc.upper() == "SURFACE":
            obj.construction_name = air_name


# ---------------------------------------------------------------------------
# ZonedBlock dataclass (describe-then-apply)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ZonedBlock:
    """Describes a building block with a zoning strategy.

    This is a pure data object.  Call `build()` to realise the
    geometry in an [IDFDocument][idfkit.document.IDFDocument].

    Attributes:
        name: Base name for zones and surfaces.
        footprint: 2-D footprint as ``(x, y)`` tuples, stored
            counter-clockwise (a clockwise one is reversed).
        floor_to_floor: Floor-to-floor height in metres.
        num_stories: Number of above-ground stories.
        zoning: Zoning strategy.
        perimeter_depth: Perimeter zone depth (metres), used only
            when ``zoning`` is ``CORE_PERIMETER``.
        custom_zones: Per-floor named zone polygons, used only when
            ``zoning`` is ``CUSTOM`` (passing them with another scheme
            raises ``ValueError``).  They should tile the footprint; a
            ``UserWarning`` reports gaps, overlaps or spill-over, since the
            zones, not the footprint, are what gets built.  A side shared
            with several neighbours (a T-junction) is cut at their corners
            so each piece becomes a matched interzone wall.
        air_boundary: Whether to use ``Construction:AirBoundary``
            between inter-zone walls.
        base_elevation: Elevation of the ground floor in metres.
            Use this to stack blocks at different heights for setbacks.
    """

    name: str
    footprint: Sequence[tuple[float, float]]
    floor_to_floor: float
    num_stories: int = 1
    zoning: ZoningScheme = ZoningScheme.BY_STOREY
    perimeter_depth: float = ASHRAE_PERIMETER_DEPTH
    custom_zones: list[ZoneFootprint] | None = None
    air_boundary: bool = False
    base_elevation: float = 0.0

    def __post_init__(self) -> None:
        # A clockwise footprint would extrude into an inside-out block (walls facing in, floor
        # facing up, roof facing down), which EnergyPlus runs with only warnings; store it CCW.
        object.__setattr__(self, "footprint", counter_clockwise_footprint(self.footprint))
        if self.custom_zones:
            zones = [
                ZoneFootprint(z.name_suffix, counter_clockwise_footprint(z.polygon, f"Zone {z.name_suffix!r} polygon"))
                for z in self.custom_zones
            ]
            object.__setattr__(self, "custom_zones", zones)
        if self.floor_to_floor <= 0:
            msg = f"floor_to_floor must be positive, got {self.floor_to_floor}"
            raise ValueError(msg)
        if self.num_stories < 1:
            msg = f"num_stories must be >= 1, got {self.num_stories}"
            raise ValueError(msg)
        if self.perimeter_depth <= 0:
            msg = f"perimeter_depth must be positive, got {self.perimeter_depth}"
            raise ValueError(msg)
        if self.zoning == ZoningScheme.CUSTOM and not self.custom_zones:
            msg = "custom_zones is required when zoning is CUSTOM"
            raise ValueError(msg)
        if self.custom_zones and self.zoning != ZoningScheme.CUSTOM:
            msg = f"custom_zones is only used when zoning is CUSTOM, got zoning={self.zoning.name}"
            raise ValueError(msg)
        if self.base_elevation < 0:
            msg = f"base_elevation must be >= 0, got {self.base_elevation}"
            raise ValueError(msg)

    @property
    def height(self) -> float:
        """Total building height in metres."""
        return self.floor_to_floor * self.num_stories

    @property
    def floor_area(self) -> float:
        """Single-floor footprint area in square metres."""
        return abs(_polygon_area_signed(list(self.footprint)))

    @property
    def total_floor_area(self) -> float:
        """Total floor area across all stories in square metres."""
        return self.floor_area * self.num_stories

    def build(self, doc: AnyIDFDocument) -> list[IDFObject]:
        """Realise the zoned geometry in the document.

        Returns:
            All created [IDFObject][idfkit.objects.IDFObject] instances.

        Raises:
            ValueError: If ``air_boundary`` is set and the document's
                EnergyPlus version has no ``Construction:AirBoundary``
                (versions before 9.2).  Nothing is added to the document.
        """
        return _realise(self, doc)


def _realise(block: ZonedBlock, doc: AnyIDFDocument, *, check_tiling: bool = True) -> list[IDFObject]:
    """Build *block* in *doc*; ``check_tiling=False`` skips the CUSTOM tiling warning (courtyards)."""
    # Check before creating any surface, so an unsupported version does
    # not leave the document holding a half-built block.
    # A schema-less document is judged by its version, as _apply_air_boundaries' as_version is.
    has_air_boundary = "Construction:AirBoundary" in doc.schema if doc.schema is not None else doc.version >= (9, 2, 0)
    if block.air_boundary and not has_air_boundary:
        version = version_string(doc.version)
        msg = (
            f"air_boundary=True needs Construction:AirBoundary, which EnergyPlus {version} does not have "
            "(it was added in 9.2); build the block without air_boundary or use a 9.2+ document"
        )
        raise ValueError(msg)

    fp = list(block.footprint)

    # Determine zone layout per floor
    if block.zoning == ZoningScheme.CORE_PERIMETER:
        zone_footprints = _split_core_perimeter(fp, block.perimeter_depth, name=block.name)
    elif block.zoning == ZoningScheme.CUSTOM:
        zone_footprints = _split_at_t_junctions(block.custom_zones or [ZoneFootprint("Whole", fp)])
        if check_tiling:
            _warn_unless_tiling(fp, zone_footprints)
    else:  # BY_STOREY
        zone_footprints = [ZoneFootprint("Whole", fp)]

    # Build story specs
    story_specs: list[_StorySpec] = []
    for i in range(block.num_stories):
        z_bot = block.base_elevation + i * block.floor_to_floor
        z_top = block.base_elevation + (i + 1) * block.floor_to_floor
        story_specs.append(_StorySpec(i + 1, z_bot, z_top, zone_footprints))

    # Create surfaces for each story
    created: list[IDFObject] = []
    for spec in story_specs:
        created.extend(
            _build_story_surfaces(
                doc,
                block.name,
                spec,
                block.num_stories,
                all_story_specs=story_specs,
                air_boundary=block.air_boundary,
            )
        )
    return created


# ---------------------------------------------------------------------------
# create_block — high-level entry point
# ---------------------------------------------------------------------------


def create_block(
    doc: AnyIDFDocument,
    name: str,
    footprint: Sequence[tuple[float, float]],
    floor_to_floor: float,
    num_stories: int = 1,
    *,
    zoning: ZoningScheme = ZoningScheme.BY_STOREY,
    perimeter_depth: float = ASHRAE_PERIMETER_DEPTH,
    custom_zones: list[ZoneFootprint] | None = None,
    air_boundary: bool = False,
    base_elevation: float = 0.0,
) -> list[IDFObject]:
    """Create a fully-zoned building block in one call.

    This is the primary entry point for the zoning module.  It combines
    footprint definition, zoning strategy, and multi-story extrusion into
    a single function call.

    For setback buildings, create multiple blocks at different elevations
    and link them with [link_blocks][idfkit.zoning.link_blocks].

    Args:
        doc: The document to add objects to.
        name: Base name for zones and surfaces (e.g. ``"Office"``).
        footprint: 2-D footprint as ``(x, y)`` tuples.  Counter-clockwise
            is expected; a clockwise footprint is reversed, so the block is
            never built inside-out.
        floor_to_floor: Floor-to-floor height in metres.
        num_stories: Number of above-ground stories.
        zoning: Zoning strategy (default: one zone per floor).
        perimeter_depth: Depth of perimeter zones in metres.
            Only used when ``zoning`` is ``CORE_PERIMETER``.
            Defaults to 4.57 m (ASHRAE 90.1 / DOE prototypes).  If the
            depth leaves no single core inside the footprint (a wing
            narrower than twice the depth, say), each story is one zone
            and a ``UserWarning`` says so.
        custom_zones: Named zone polygons, required when ``zoning``
            is ``CUSTOM`` and refused (``ValueError``) otherwise.  They
            should tile *footprint*: CUSTOM builds the zones, not the
            footprint, and warns when they leave gaps or overlap.
        air_boundary: If ``True``, apply ``Construction:AirBoundary``
            to all inter-zone walls (for open-plan spaces).
        base_elevation: Elevation of the ground floor in metres.
            Defaults to 0.  When > 0, the ground-floor boundary
            condition is ``Outdoors`` instead of ``Ground``.

    Returns:
        All created [IDFObject][idfkit.objects.IDFObject] instances.

    Raises:
        ValueError: If ``air_boundary`` is ``True`` and the document's
            EnergyPlus version is older than 9.2, which has no
            ``Construction:AirBoundary``, or if the footprint has fewer
            than 3 vertices or no area.

    Examples:
        Core-perimeter zoning for a 3-story office:

            ```python
            from idfkit import new_document
            from idfkit.zoning import (
                ZoningScheme,
                create_block,
                footprint_rectangle,
            )

            doc = new_document()
            create_block(
                doc,
                name="Office",
                footprint=footprint_rectangle(50, 30),
                floor_to_floor=3.5,
                num_stories=3,
                zoning=ZoningScheme.CORE_PERIMETER,
            )
            ```
    """
    block = ZonedBlock(
        name=name,
        footprint=footprint,
        floor_to_floor=floor_to_floor,
        num_stories=num_stories,
        zoning=zoning,
        perimeter_depth=perimeter_depth,
        custom_zones=custom_zones,
        air_boundary=air_boundary,
        base_elevation=base_elevation,
    )
    return block.build(doc)


def create_courtyard_block(
    doc: AnyIDFDocument,
    name: str,
    outer: Sequence[tuple[float, float]],
    courtyards: Sequence[Sequence[tuple[float, float]]],
    floor_to_floor: float,
    num_stories: int = 1,
    *,
    air_boundary: bool = False,
    base_elevation: float = 0.0,
) -> list[IDFObject]:
    """Create a block with one or more courtyards cut out of its footprint.

    EnergyPlus surfaces cannot have holes, so the footprint ``outer`` minus
    ``courtyards`` is split into hole-free pieces with
    [polygon_difference_parts_2d][idfkit.geometry.polygon_difference_parts_2d]
    and each piece becomes one zone per story, named
    ``"<name> Part <k>"`` (``"<name> Story <n> Part <k>"`` for several
    stories), largest piece first.  The pieces are built as ``CUSTOM``
    zones of a single block, so the walls along the cuts between pieces
    are interior walls (``Surface`` boundary, paired with the neighbouring
    piece's wall) rather than exterior walls, and the courtyard facades are
    exterior walls.  The pieces come from one planar overlay, so wherever
    two of them touch they carry the same vertices, which is what the
    reversed-edge wall pairing needs.  No surface has repeated or
    coincident vertices.

    Args:
        doc: The document to add objects to.
        name: Base name for zones and surfaces.
        outer: Outer 2-D footprint as ``(x, y)`` tuples (CCW).
        courtyards: Polygons to cut out of *outer*.  They may touch or
            cross the outer boundary, which leaves a notch instead of a hole.
        floor_to_floor: Floor-to-floor height in metres.
        num_stories: Number of above-ground stories.
        air_boundary: If ``True``, apply ``Construction:AirBoundary`` to
            the walls between pieces, so the ring behaves as one open space.
        base_elevation: Elevation of the ground floor in metres.

    Returns:
        All created [IDFObject][idfkit.objects.IDFObject] instances.

    Raises:
        ValueError: If *outer* or a courtyard has fewer than three
            vertices (for example a single polygon passed as
            *courtyards* instead of a list of polygons), or if the
            courtyards cover the whole footprint, or if ``air_boundary``
            is ``True`` and the document's EnergyPlus version is older
            than 9.2, which has no ``Construction:AirBoundary``.

    Examples:
        A 50 x 40 m block around a centred 20 x 10 m courtyard:

            ```python
            from idfkit import new_document
            from idfkit.zoning import create_courtyard_block, footprint_rectangle

            doc = new_document()
            create_courtyard_block(
                doc,
                "Office",
                footprint_rectangle(50, 40),
                [footprint_rectangle(20, 10, origin=(15, 15))],
                floor_to_floor=3.5,
                num_stories=2,
            )
            ```
    """
    if len(outer) < 3:
        msg = f"create_courtyard_block: outer must have at least 3 vertices, got {len(outer)}"
        raise ValueError(msg)
    for k, courtyard in enumerate(courtyards):
        # A single polygon passed instead of a list of polygons unpacks into
        # (x, y) points here; each would subtract nothing and the block would
        # silently be built without its courtyard.
        if len(courtyard) < 3 or any(len(p) != 2 for p in courtyard):
            msg = (
                f"create_courtyard_block: courtyards[{k}] is not a polygon of at least 3 (x, y) vertices; "
                "pass a list of polygons, e.g. [footprint_rectangle(...)]"
            )
            raise ValueError(msg)
    parts = polygon_difference_parts_2d(outer, *courtyards)
    if not parts:
        msg = "create_courtyard_block: the courtyards cover the whole footprint"
        raise ValueError(msg)
    block = ZonedBlock(
        name=name,
        footprint=outer,
        floor_to_floor=floor_to_floor,
        num_stories=num_stories,
        zoning=ZoningScheme.CUSTOM,
        custom_zones=[ZoneFootprint(f"Part {k + 1}", part) for k, part in enumerate(parts)],
        air_boundary=air_boundary,
        base_elevation=base_elevation,
    )
    # The parts tile the footprint minus its courtyards, which the tiling check cannot see.
    return _realise(block, doc, check_tiling=False)


# ---------------------------------------------------------------------------
# link_blocks — automatic adjacency linking between stacked blocks
# ---------------------------------------------------------------------------


def _in_place_of_first(doc: AnyIDFDocument, surface: IDFObject, pieces: list[IDFObject]) -> list[IDFObject]:
    """*pieces*, with *surface* taking the place of the first: it gets that piece's vertices and the piece goes.

    *surface* was cut wholly into *pieces*, which are new copies of it. Removing it instead would
    leave whatever names it (a skylight, a shading surface's base) naming nothing.
    """
    first = get_surface_coords(pieces[0])
    if first is None:  # pragma: no cover - every piece was just built from vertices
        return pieces
    set_surface_coords(surface, first)
    doc.remove(pieces[0])
    return [surface, *pieces[1:]]


def _split_roofs_for_links(
    doc: AnyIDFDocument, adjacencies: list[HorizontalAdjacency], modified: list[IDFObject]
) -> dict[int, IDFObject]:
    """Split each roof under all of its floors; return the ceiling piece for each adjacency (by id)."""
    ceiling_for: dict[int, IDFObject] = {}
    # Group the adjacencies by roof surface so each roof is split under all
    # of its overlapping floors in one step.  Splitting one region at a time
    # would cut the remainder around the first region before the others are
    # known, and a later region could then straddle two remainder pieces.
    by_roof: dict[int, list[HorizontalAdjacency]] = {}
    for adj in adjacencies:
        by_roof.setdefault(id(adj.roof_surface), []).append(adj)
    for group in by_roof.values():
        roof = group[0].roof_surface
        ceilings, remaining = split_horizontal_surface_by_regions(doc, roof, [adj.intersection for adj in group])
        if not remaining:
            # The floors above cover the whole roof: it becomes the first of its pieces.
            ceilings = _in_place_of_first(doc, roof, ceilings)
        for new_ceiling, adj in zip(ceilings, group, strict=True):
            ceiling_for[id(adj)] = new_ceiling
        modified.extend(remaining)
    return ceiling_for


def _split_floors_for_links(
    doc: AnyIDFDocument, adjacencies: list[HorizontalAdjacency], modified: list[IDFObject]
) -> dict[int, IDFObject]:
    """Split each floor over all of its roofs; return the floor piece for each adjacency (by id).

    Every ceiling piece then has a floor piece of its own, and the part of the floor over no roof
    (an overhang) keeps its outdoor exposure.
    """
    floor_for: dict[int, IDFObject] = {}
    by_floor: dict[int, list[HorizontalAdjacency]] = {}
    for adj in adjacencies:
        by_floor.setdefault(id(adj.floor_surface), []).append(adj)
    for group in by_floor.values():
        floor = group[0].floor_surface
        if len(group) == 1 and group[0].intersection_area >= calculate_surface_area(floor) - 0.01:
            floor_for[id(group[0])] = floor
            continue
        # Each region is one piece of this floor's overlap with a roof, so it lies inside the floor
        # in one piece and the split cannot refuse it.
        pieces, remaining = split_horizontal_surface_by_regions(doc, floor, [adj.intersection for adj in group])
        if not remaining:
            pieces = _in_place_of_first(doc, floor, pieces)
        for piece, adj in zip(pieces, group, strict=True):
            floor_for[id(adj)] = piece
        modified.extend(remaining)
    return floor_for


@overload
def link_blocks(doc: AnyIDFDocument) -> list[IDFObject]: ...


@overload
def link_blocks(doc: AnyIDFDocument, lower: str, upper: str) -> list[IDFObject]: ...


def link_blocks(
    doc: AnyIDFDocument,
    lower: str | None = None,
    upper: str | None = None,
) -> list[IDFObject]:
    """Link stacked building blocks at shared elevations.

    Detects roof and floor surfaces at matching elevations, splits
    surfaces where the footprints differ, and sets ``Surface`` boundary
    conditions between the resulting ceiling/floor pairs.

    Both sides are split: a roof under several floors becomes one ceiling
    per floor, and a floor over several roofs (a tower on a core-and-
    perimeter podium) becomes one floor piece per roof, so every link is
    reciprocal and of equal area.  The part of a roof or floor that overlaps
    nothing (an exposed podium roof, a cantilevered floor) stays
    ``Outdoors``.  A roof or floor covered entirely by its split pieces
    becomes the first of them, so a subsurface on it keeps its parent.  Two concave footprints that overlap in several separate
    pieces are linked once per piece.  Named blocks that link nothing raise
    a ``UserWarning``.

    Can be called in two ways:

    * ``link_blocks(doc)`` — auto-detect all stacked blocks.
    * ``link_blocks(doc, "Base", "Tower")`` — link only the named
      blocks (surfaces whose zone name starts with the given prefix).

    Uses the lower-level [detect_horizontal_adjacencies][idfkit.geometry_builders.detect_horizontal_adjacencies],
    [split_horizontal_surface_by_regions][idfkit.geometry_builders.split_horizontal_surface_by_regions], and
    [link_horizontal_surfaces][idfkit.geometry_builders.link_horizontal_surfaces] functions.

    Args:
        doc: The document containing the blocks.
        lower: Optional name prefix for the lower block.
        upper: Optional name prefix for the upper block.

    Returns:
        All created or modified surface objects.

    Examples:
        Setback building with a podium and tower:

            ```python
            from idfkit import new_document
            from idfkit.zoning import create_block, link_blocks, footprint_rectangle

            doc = new_document()
            create_block(doc, "Base", footprint_rectangle(50, 30), 3.5, num_stories=5)
            create_block(doc, "Tower", footprint_rectangle(40, 24), 3.5, num_stories=3, base_elevation=17.5)
            linked = link_blocks(doc)
            ```
    """
    if (lower is None) != (upper is None):
        msg = "lower and upper must both be provided or both omitted"
        raise ValueError(msg)

    adjacencies = detect_horizontal_adjacencies(doc)

    # Filter by block name prefix if specified
    if lower is not None and upper is not None:
        adjacencies = [
            adj
            for adj in adjacencies
            if (getattr(adj.roof_surface, "zone_name", "") or "").startswith(lower)
            and (getattr(adj.floor_surface, "zone_name", "") or "").startswith(upper)
        ]
        if not adjacencies:
            warnings.warn(
                f"link_blocks: {lower!r} and {upper!r} linked nothing: no roof of the first meets a floor of "
                "the second at the same elevation",
                UserWarning,
                stacklevel=2,
            )

    if not adjacencies:
        return []

    modified: list[IDFObject] = []
    ceiling_for = _split_roofs_for_links(doc, adjacencies, modified)
    floor_for = _split_floors_for_links(doc, adjacencies, modified)

    for adj in adjacencies:
        ceiling = ceiling_for[id(adj)]
        floor_piece = floor_for.get(id(adj))
        if floor_piece is None:
            continue
        link_horizontal_surfaces(ceiling, floor_piece)
        modified.append(ceiling)
        modified.append(floor_piece)

    return modified
