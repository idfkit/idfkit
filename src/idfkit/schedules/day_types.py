"""Shared day-type utilities for schedule evaluation.

Provides [DAY_TYPE_PRIORITY][idfkit.schedules.day_types.DAY_TYPE_PRIORITY] ordering and [get_applicable_day_types][idfkit.schedules.day_types.get_applicable_day_types]
used by both compact.py and week.py.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date

from idfkit.schedules.types import (
    DAY_TYPE_ALL_OTHER_DAYS,
    DAY_TYPE_ALLDAYS,
    DAY_TYPE_CUSTOM_DAY_1,
    DAY_TYPE_CUSTOM_DAY_2,
    DAY_TYPE_FRIDAY,
    DAY_TYPE_HOLIDAY,
    DAY_TYPE_MONDAY,
    DAY_TYPE_SATURDAY,
    DAY_TYPE_SUMMER_DESIGN,
    DAY_TYPE_SUNDAY,
    DAY_TYPE_THURSDAY,
    DAY_TYPE_TUESDAY,
    DAY_TYPE_WEDNESDAY,
    DAY_TYPE_WEEKDAYS,
    DAY_TYPE_WEEKENDS,
    DAY_TYPE_WINTER_DESIGN,
    WEEKDAY_TO_DAY_TYPE,
    DayType,
)

__all__ = [
    "DAY_TYPE_PRIORITY",
    "ENERGYPLUS_DAY_TYPES",
    "DayTypeAssignment",
    "assign_day_types",
    "get_applicable_day_types",
    "parse_for_day_types",
    "specific_day_type",
]

#: The twelve day types EnergyPlus gives a day schedule to, in its order.
ENERGYPLUS_DAY_TYPES: tuple[str, ...] = (
    DAY_TYPE_SUNDAY,
    DAY_TYPE_MONDAY,
    DAY_TYPE_TUESDAY,
    DAY_TYPE_WEDNESDAY,
    DAY_TYPE_THURSDAY,
    DAY_TYPE_FRIDAY,
    DAY_TYPE_SATURDAY,
    DAY_TYPE_HOLIDAY,
    DAY_TYPE_SUMMER_DESIGN,
    DAY_TYPE_WINTER_DESIGN,
    DAY_TYPE_CUSTOM_DAY_1,
    DAY_TYPE_CUSTOM_DAY_2,
)

_WEEKDAYS = (DAY_TYPE_MONDAY, DAY_TYPE_TUESDAY, DAY_TYPE_WEDNESDAY, DAY_TYPE_THURSDAY, DAY_TYPE_FRIDAY)

#: The keywords EnergyPlus's ``ProcessForDayTypes`` looks for in a ``For:`` field, in the order it
#: tests them, each with the day type idfkit names it by. EnergyPlus searches the upper-cased field for
#: each keyword as a substring, so ``Weekday``, ``For:Weekdays`` and ``Alldayz`` are all read.
_FOR_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("WEEKDAY", DAY_TYPE_WEEKDAYS),
    ("MONDAY", DAY_TYPE_MONDAY),
    ("TUESDAY", DAY_TYPE_TUESDAY),
    ("WEDNESDAY", DAY_TYPE_WEDNESDAY),
    ("THURSDAY", DAY_TYPE_THURSDAY),
    ("FRIDAY", DAY_TYPE_FRIDAY),
    ("WEEKEND", DAY_TYPE_WEEKENDS),
    ("SATURDAY", DAY_TYPE_SATURDAY),
    ("SUNDAY", DAY_TYPE_SUNDAY),
    ("CUSTOMDAY1", DAY_TYPE_CUSTOM_DAY_1),
    ("CUSTOMDAY2", DAY_TYPE_CUSTOM_DAY_2),
    ("ALLDAY", DAY_TYPE_ALLDAYS),
    ("HOLIDAY", DAY_TYPE_HOLIDAY),
    ("SUMMER", DAY_TYPE_SUMMER_DESIGN),
    ("WINTER", DAY_TYPE_WINTER_DESIGN),
    ("ALLOTHERDAY", DAY_TYPE_ALL_OTHER_DAYS),
)

#: The day types each ``For:`` keyword claims.
_CLAIMS: dict[str, tuple[str, ...]] = {
    DAY_TYPE_WEEKDAYS: _WEEKDAYS,
    DAY_TYPE_WEEKENDS: (DAY_TYPE_SUNDAY, DAY_TYPE_SATURDAY),
    DAY_TYPE_ALLDAYS: ENERGYPLUS_DAY_TYPES,
}


def parse_for_day_types(text: str) -> set[str]:
    """The day-type keywords EnergyPlus finds in a ``For:`` (or ``DayType List``) field.

    Matching is EnergyPlus's: case-insensitive and by substring, so ``Weekday`` and ``Weekdays`` both
    give ``Weekdays``, ``Weekend`` gives ``Weekends``, and text matching no keyword is ignored.

    Args:
        text: The field, with or without its ``For:`` prefix.

    Returns:
        The keywords found, named as the ``DAY_TYPE_*`` constants name them; empty if none.

    Examples:
        >>> sorted(parse_for_day_types("For: Weekday Holiday"))
        ['Holiday', 'Weekdays']
        >>> parse_for_day_types("Funday")
        set()
    """
    upper = text.upper()
    return {day_type for keyword, day_type in _FOR_KEYWORDS if keyword in upper}


@dataclass(frozen=True)
class DayTypeAssignment:
    """The day types each ``For:`` field of a block gets, as EnergyPlus assigns them."""

    days: tuple[frozenset[str], ...]
    """Per field, the [ENERGYPLUS_DAY_TYPES][idfkit.schedules.day_types.ENERGYPLUS_DAY_TYPES] it assigns.

    A day type two fields assign (a duplicate) is in both; EnergyPlus points it at the later one,
    as [field_for_day_type][idfkit.schedules.day_types.DayTypeAssignment.field_for_day_type] does.
    """

    duplicates: tuple[tuple[int, tuple[str, ...]], ...]
    """``(field index, day types)`` for each field that claims a day type an earlier field (or itself) has."""

    empty: tuple[int, ...]
    """Indices of the fields naming no day type."""

    missing: tuple[str, ...]
    """Day types no field claims, in EnergyPlus's order. EnergyPlus warns and gives them 0.0."""

    def field_for_day_type(self, day_type: str | None) -> int | None:
        """The index of the field *day_type* is assigned to (the last that assigns it), or None."""
        if day_type is None:
            return None
        for index in range(len(self.days) - 1, -1, -1):
            if day_type in self.days[index]:
                return index
        return None


def assign_day_types(fields: Iterable[set[str] | frozenset[str]]) -> DayTypeAssignment:
    """Assign day types to ``For:`` fields as EnergyPlus's ``ProcessForDayTypes`` does.

    Each field's keywords are processed in EnergyPlus's order. A keyword claiming a day type that is
    already claimed is a duplicate assignment, which EnergyPlus refuses as severe; ``AllDays`` is a
    duplicate if any day type is already claimed. ``AllOtherDays`` claims what is left.

    Args:
        fields: Per field, the keywords [parse_for_day_types][idfkit.schedules.day_types.parse_for_day_types] found.

    Returns:
        The assignment, with its duplicates, empty fields and unclaimed day types.
    """
    claimed: set[str] = set()
    days: list[frozenset[str]] = []
    duplicates: list[tuple[int, tuple[str, ...]]] = []
    empty: list[int] = []
    for index, keywords in enumerate(fields):
        if not keywords:
            empty.append(index)
        mine: set[str] = set()
        clashes: list[str] = []
        for _, keyword in _FOR_KEYWORDS:
            if keyword not in keywords:
                continue
            if keyword == DAY_TYPE_ALL_OTHER_DAYS:
                targets = tuple(d for d in ENERGYPLUS_DAY_TYPES if d not in claimed)
            else:
                targets = _CLAIMS.get(keyword, (keyword,))
                clashes.extend(d for d in targets if d in claimed)
            mine.update(targets)
            claimed.update(targets)
        if clashes:
            duplicates.append((index, tuple(d for d in ENERGYPLUS_DAY_TYPES if d in clashes)))
        days.append(frozenset(mine))
    missing = tuple(d for d in ENERGYPLUS_DAY_TYPES if d not in claimed)
    return DayTypeAssignment(tuple(days), tuple(duplicates), tuple(empty), missing)


def specific_day_type(applicable: set[str]) -> str | None:
    """The one EnergyPlus day type a date is read as, from its [get_applicable_day_types][idfkit.schedules.day_types.get_applicable_day_types].

    A design day or special day replaces the weekday; of several special days, the first in
    [DAY_TYPE_PRIORITY][idfkit.schedules.day_types.DAY_TYPE_PRIORITY] wins.
    """
    for day_type in DAY_TYPE_PRIORITY:
        if day_type in applicable and day_type in ENERGYPLUS_DAY_TYPES:
            return day_type
    return None


def unclaimed_message(where: str, day_type: str, missing: Sequence[str]) -> str:
    """The warning for a date whose day type no ``For:`` field claims."""
    return (
        f"{where}: no 'For:' assigns {day_type} (missing: {', '.join(missing)}); "
        "EnergyPlus warns and gives missing day types 0.0, as idfkit does"
    )


#: Priority order for day-type matching (more specific first).
DAY_TYPE_PRIORITY: list[str] = [
    DAY_TYPE_SUMMER_DESIGN,
    DAY_TYPE_WINTER_DESIGN,
    DAY_TYPE_CUSTOM_DAY_2,
    DAY_TYPE_CUSTOM_DAY_1,
    DAY_TYPE_HOLIDAY,
    DAY_TYPE_SUNDAY,
    DAY_TYPE_MONDAY,
    DAY_TYPE_TUESDAY,
    DAY_TYPE_WEDNESDAY,
    DAY_TYPE_THURSDAY,
    DAY_TYPE_FRIDAY,
    DAY_TYPE_SATURDAY,
    DAY_TYPE_WEEKDAYS,
    DAY_TYPE_WEEKENDS,
    DAY_TYPE_ALLDAYS,
    DAY_TYPE_ALL_OTHER_DAYS,
]


#: The day type a ``day_type`` override evaluates every date as.
_OVERRIDE_DAY_TYPES: dict[DayType, str] = {
    DayType.SUMMER_DESIGN: DAY_TYPE_SUMMER_DESIGN,
    DayType.WINTER_DESIGN: DAY_TYPE_WINTER_DESIGN,
    DayType.HOLIDAY: DAY_TYPE_HOLIDAY,
    DayType.CUSTOM_DAY_1: DAY_TYPE_CUSTOM_DAY_1,
    DayType.CUSTOM_DAY_2: DAY_TYPE_CUSTOM_DAY_2,
}


def get_applicable_day_types(
    d: date,
    day_type: DayType,
    holidays: set[date],
    custom_day_1: set[date],
    custom_day_2: set[date],
) -> set[str]:
    """Get all day types that apply to a date.

    Args:
        d: The date.
        day_type: Override day type.
        holidays: Set of holiday dates.
        custom_day_1: Set of CustomDay1 dates.
        custom_day_2: Set of CustomDay2 dates.

    Returns:
        Set of applicable day type strings.
    """
    types: set[str] = set()

    # Handle explicit override
    override = _OVERRIDE_DAY_TYPES.get(day_type)
    if override is not None:
        return {override, DAY_TYPE_ALLDAYS}

    # A special day replaces its weekday, as in EnergyPlus: a holiday Monday is a Holiday, not also a
    # Monday or a weekday, so a schedule without a Holiday entry gives it its AllOtherDays (or
    # AllDays) value.
    if d in custom_day_2:
        types.add(DAY_TYPE_CUSTOM_DAY_2)
    if d in custom_day_1:
        types.add(DAY_TYPE_CUSTOM_DAY_1)
    if d in holidays:
        types.add(DAY_TYPE_HOLIDAY)
    if types:
        types.update((DAY_TYPE_ALLDAYS, DAY_TYPE_ALL_OTHER_DAYS))
        return types

    # Add weekday type
    weekday = d.weekday()
    types.add(WEEKDAY_TO_DAY_TYPE[weekday])

    # Add group types
    if weekday < 5:  # Monday-Friday
        types.add(DAY_TYPE_WEEKDAYS)
    else:  # Saturday-Sunday
        types.add(DAY_TYPE_WEEKENDS)

    types.add(DAY_TYPE_ALLDAYS)
    types.add(DAY_TYPE_ALL_OTHER_DAYS)

    return types
