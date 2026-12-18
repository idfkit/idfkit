"""Shared Schedule:Day:List helpers for the schedule tests."""

from __future__ import annotations

from collections.abc import Callable


def list_items(get: Callable[[str], object], minutes_per_item: int | None = None) -> list[dict[str, object]]:
    """Canonical Schedule:Day:List items for a mock whose ``get`` answers ``Value N``.

    With *minutes_per_item*, the items are padded with their last value to one per
    ``minutes_per_item`` of the day: EnergyPlus refuses a Day:List that does not fill the day, so a
    test that only cares about the first items fills the rest this way.
    """
    items: list[dict[str, object]] = [{"value": v} for n in range(1, 1441) if (v := get(f"Value {n}")) is not None]
    if minutes_per_item is None:
        return items
    return items + [items[-1]] * (1440 // minutes_per_item - len(items))
