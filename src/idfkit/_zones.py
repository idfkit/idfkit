"""Zone lookup shared by the helpers that take a zone (geometry, visualization).

A helper that matches surfaces by their ``zone_name`` finds none for a misspelt zone and would
return ``0.0`` or an empty figure. Resolving the zone first turns that into the same
``ObjectNotFoundError`` ("did you mean") that ``doc["Zone"][name]`` raises.
"""

from __future__ import annotations

import warnings
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .document import AnyIDFDocument
    from .objects import IDFObject


def resolve_zone_name(doc: AnyIDFDocument, zone: str | IDFObject) -> str:
    """Return the name of the ``Zone`` *zone* names, refusing one the document does not have.

    Args:
        doc: The document holding the zone.
        zone: A zone name (matched case-insensitively) or the ``Zone`` object itself.

    Returns:
        The zone's name as stored in the document.

    Raises:
        ObjectNotFoundError: If *doc* has no ``Zone`` of that name; a ``KeyError``
            whose message suggests the closest zone names, as ``doc["Zone"][name]`` does.
        TypeError: If *zone* is an object of another type than ``Zone``.
    """
    if isinstance(zone, str):
        return doc["Zone"][zone].name
    if zone.obj_type.upper() != "ZONE":
        msg = f"Expected a zone name or a Zone object, got a {zone.obj_type} object ({zone.name!r})"
        raise TypeError(msg)
    return doc["Zone"][zone.name].name


def placed_zones(doc: AnyIDFDocument) -> list[str]:
    """Names of the zones whose origin or relative north moves their surfaces, in a Relative model.

    In a ``Relative`` model (the EnergyPlus default) a zone's vertices are stated in its own frame,
    which its ``X/Y/Z Origin`` and ``Direction of Relative North`` place in the building. A
    transform that edits vertices only does not move those frames. Empty in a ``World`` model.
    """
    rules = doc["GlobalGeometryRules"].first() if "GlobalGeometryRules" in doc else None
    system = str((rules.data.get("coordinate_system") if rules else None) or "Relative")
    if system.strip().casefold() != "relative" or "Zone" not in doc:
        return []
    placed: list[str] = []
    for zone in doc["Zone"]:
        for field in ("x_origin", "y_origin", "z_origin", "direction_of_relative_north"):
            try:
                value = float(zone.data.get(field) or 0.0)
            except (TypeError, ValueError):
                value = 0.0
            if value:
                placed.append(zone.name)
                break
    return placed


def warn_if_zones_placed(doc: AnyIDFDocument, caller: str, *, stacklevel: int = 3) -> None:
    """Warn that *caller* works on raw vertices while some zones are placed by an origin or rotation."""
    placed = placed_zones(doc)
    if not placed:
        return
    shown = ", ".join(repr(name) for name in placed[:5]) + (", ..." if len(placed) > 5 else "")
    warnings.warn(
        f"{caller} works on vertices as stated, but this Relative model places {len(placed)} zone(s) "
        f"({shown}) by a zone origin or relative north, which it does not transform; call "
        "translate_to_world(doc) first to work in world coordinates",
        UserWarning,
        stacklevel=stacklevel,
    )
