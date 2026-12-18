"""Week schedule evaluation.

Handles Schedule:Week:Daily and Schedule:Week:Compact objects.
"""

from __future__ import annotations

import weakref
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, cast

from idfkit.schedules.day_types import (
    DayTypeAssignment,
    assign_day_types,
    get_applicable_day_types,
    parse_for_day_types,
    specific_day_type,
)
from idfkit.schedules.errors import MalformedScheduleError
from idfkit.schedules.types import (
    DayType,
    Interpolation,
)

if TYPE_CHECKING:
    from idfkit.document import AnyIDFDocument
    from idfkit.objects import IDFObject

__all__ = [
    "evaluate_week_compact",
    "evaluate_week_daily",
    "week_compact_problems",
]

# Per Schedule:Week:Compact: (pairs, their day-type assignment, problems, mutation_version). Evaluation
# reads them at every timestep, so they are worked out once per object and again when it is mutated.
_Assigned = tuple[list[tuple[str, str]], DayTypeAssignment, tuple[str, ...]]
_assignment_cache: weakref.WeakKeyDictionary[IDFObject, tuple[_Assigned, object]] = weakref.WeakKeyDictionary()

# Schedule:Week:Daily field order (EnergyPlus uses Sunday as first day)
_WEEK_DAILY_FIELDS = [
    "Sunday Schedule:Day Name",
    "Monday Schedule:Day Name",
    "Tuesday Schedule:Day Name",
    "Wednesday Schedule:Day Name",
    "Thursday Schedule:Day Name",
    "Friday Schedule:Day Name",
    "Saturday Schedule:Day Name",
    "Holiday Schedule:Day Name",
    "SummerDesignDay Schedule:Day Name",
    "WinterDesignDay Schedule:Day Name",
    "CustomDay1 Schedule:Day Name",
    "CustomDay2 Schedule:Day Name",
]

# Map Python weekday (Monday=0) to Schedule:Week:Daily field index
_WEEKDAY_TO_FIELD_INDEX = {
    0: 1,  # Monday
    1: 2,  # Tuesday
    2: 3,  # Wednesday
    3: 4,  # Thursday
    4: 5,  # Friday
    5: 6,  # Saturday
    6: 0,  # Sunday
}

# Map DayType enum to field index
_DAY_TYPE_TO_FIELD_INDEX = {
    DayType.HOLIDAY: 7,
    DayType.SUMMER_DESIGN: 8,
    DayType.WINTER_DESIGN: 9,
    DayType.CUSTOM_DAY_1: 10,
    DayType.CUSTOM_DAY_2: 11,
}


def _get_day_schedule_name_for_date(
    obj: IDFObject,
    d: date,
    day_type: DayType,
    holidays: set[date],
    custom_day_1: set[date],
    custom_day_2: set[date],
) -> str | None:
    """Get the day schedule name for a specific date from a week schedule.

    Args:
        obj: The Schedule:Week:Daily object.
        d: The date to get the schedule for.
        day_type: Override day type (NORMAL uses calendar day).
        holidays: Set of holiday dates.
        custom_day_1: Set of CustomDay1 dates.
        custom_day_2: Set of CustomDay2 dates.

    Returns:
        The name of the day schedule, or None if not found.
    """
    # Check for explicit day type override
    if day_type != DayType.NORMAL:
        field_index = _DAY_TYPE_TO_FIELD_INDEX.get(day_type)
        if field_index is not None:
            return _get_field_by_index(obj, field_index)

    # Check for special days in order of priority
    if d in custom_day_2:
        return _get_field_by_index(obj, 11)  # CustomDay2
    if d in custom_day_1:
        return _get_field_by_index(obj, 10)  # CustomDay1
    if d in holidays:
        return _get_field_by_index(obj, 7)  # Holiday

    # Use calendar weekday
    field_index = _WEEKDAY_TO_FIELD_INDEX[d.weekday()]
    return _get_field_by_index(obj, field_index)


def _get_field_by_index(obj: IDFObject, index: int) -> str | None:
    """Get a field value by index from Schedule:Week:Daily.

    Args:
        obj: The Schedule:Week:Daily object.
        index: Field index (0-11).

    Returns:
        The field value as a string, or None.
    """
    field_name = _WEEK_DAILY_FIELDS[index]
    value = obj.get(field_name)
    return str(value) if value is not None else None


def evaluate_week_daily(
    obj: IDFObject,
    dt: datetime,
    doc: AnyIDFDocument,
    day_type: DayType = DayType.NORMAL,
    holidays: set[date] | None = None,
    custom_day_1: set[date] | None = None,
    custom_day_2: set[date] | None = None,
    interpolation: Interpolation = Interpolation.NO,
    interval_minutes: float = 0.0,
) -> float:
    """Evaluate a Schedule:Week:Daily at a specific datetime.

    Args:
        obj: The Schedule:Week:Daily object.
        dt: The datetime to evaluate.
        doc: The IDF document (for looking up day schedules).
        day_type: Override day type.
        holidays: Set of holiday dates.
        custom_day_1: Set of CustomDay1 dates.
        custom_day_2: Set of CustomDay2 dates.
        interpolation: Interpolation mode.
        interval_minutes: Length of the timestep starting at ``dt``; the value is then EnergyPlus's
            for that timestep. 0 (the default) gives the value of the minute containing ``dt``.

    Returns:
        The schedule value.

    Raises:
        ValueError: If the referenced day schedule cannot be found.
    """
    from idfkit.schedules.day import (
        evaluate_constant,
        evaluate_day_hourly,
        evaluate_day_interval,
        evaluate_day_list,
    )

    d = dt.date()
    day_name = _get_day_schedule_name_for_date(
        obj,
        d,
        day_type,
        holidays or set(),
        custom_day_1 or set(),
        custom_day_2 or set(),
    )

    if day_name is None:
        return 0.0

    # Look up the day schedule in the document
    day_obj = _find_day_schedule(doc, day_name)
    if day_obj is None:
        msg = f"Day schedule not found: {day_name!r}"
        raise ValueError(msg)

    # Evaluate based on day schedule type
    day_type_str = day_obj.obj_type
    if day_type_str == "Schedule:Constant":
        return evaluate_constant(day_obj, dt)
    elif day_type_str == "Schedule:Day:Hourly":
        return evaluate_day_hourly(day_obj, dt)
    elif day_type_str == "Schedule:Day:Interval":
        return evaluate_day_interval(day_obj, dt, interpolation, interval_minutes)
    elif day_type_str == "Schedule:Day:List":
        return evaluate_day_list(day_obj, dt, interpolation, interval_minutes)
    else:
        msg = f"Unsupported day schedule type: {day_type_str}"
        raise ValueError(msg)


def _find_day_schedule(doc: AnyIDFDocument, name: str) -> IDFObject | None:
    """Find a day schedule by name in the document.

    Searches all day schedule types.

    Args:
        doc: The IDF document.
        name: The schedule name to find.

    Returns:
        The day schedule object, or None if not found.
    """
    day_types = (
        "Schedule:Day:Hourly",
        "Schedule:Day:Interval",
        "Schedule:Day:List",
        "Schedule:Constant",
    )

    name_upper = name.upper()
    for sched_type in day_types:
        for obj in doc[sched_type]:
            if obj.name and obj.name.upper() == name_upper:
                return obj

    return None


def evaluate_week_compact(
    obj: IDFObject,
    dt: datetime,
    doc: AnyIDFDocument,
    day_type: DayType = DayType.NORMAL,
    holidays: set[date] | None = None,
    custom_day_1: set[date] | None = None,
    custom_day_2: set[date] | None = None,
    interpolation: Interpolation = Interpolation.NO,
    interval_minutes: float = 0.0,
) -> float:
    """Evaluate a Schedule:Week:Compact at a specific datetime.

    Schedule:Week:Compact uses "DayType List" and "Schedule:Day Name" pairs
    to define which day schedule applies to which day types.

    Args:
        obj: The Schedule:Week:Compact object.
        dt: The datetime to evaluate.
        doc: The IDF document.
        day_type: Override day type.
        holidays: Set of holiday dates.
        custom_day_1: Set of CustomDay1 dates.
        custom_day_2: Set of CustomDay2 dates.
        interpolation: Interpolation mode.
        interval_minutes: Length of the timestep starting at ``dt``; the value is then EnergyPlus's
            for that timestep. 0 (the default) gives the value of the minute containing ``dt``.

    Returns:
        The schedule value.

    Raises:
        MalformedScheduleError: If EnergyPlus would refuse the week's day-type assignments (see
            [week_compact_problems][idfkit.schedules.week.week_compact_problems]).
    """
    from idfkit.schedules.day import (
        evaluate_constant,
        evaluate_day_hourly,
        evaluate_day_interval,
        evaluate_day_list,
    )

    problems = _assigned(obj)[2]
    if problems:
        msg = f"Schedule:Week:Compact {obj.name!r} would stop EnergyPlus: " + "; ".join(problems)
        raise MalformedScheduleError(msg)

    d = dt.date()

    # Determine what day types apply to this date
    applicable_types = get_applicable_day_types(
        d, day_type, holidays or set(), custom_day_1 or set(), custom_day_2 or set()
    )

    # Find the DayType List / Schedule:Day Name pair EnergyPlus assigns the day type
    day_name = _find_matching_day_in_week_compact(obj, applicable_types)

    if day_name is None:
        return 0.0

    # Look up and evaluate the day schedule
    day_obj = _find_day_schedule(doc, day_name)
    if day_obj is None:
        msg = f"Day schedule not found: {day_name!r}"
        raise ValueError(msg)

    day_type_str = day_obj.obj_type
    if day_type_str == "Schedule:Constant":
        return evaluate_constant(day_obj, dt)
    elif day_type_str == "Schedule:Day:Hourly":
        return evaluate_day_hourly(day_obj, dt)
    elif day_type_str == "Schedule:Day:Interval":
        return evaluate_day_interval(day_obj, dt, interpolation, interval_minutes)
    elif day_type_str == "Schedule:Day:List":
        return evaluate_day_list(day_obj, dt, interpolation, interval_minutes)
    else:
        msg = f"Unsupported day schedule type: {day_type_str}"
        raise ValueError(msg)


def _week_compact_pairs(obj: IDFObject) -> list[tuple[str, str]]:
    """The ``(DayType List, Schedule:Day Name)`` pairs of a Schedule:Week:Compact, in order.

    Schedule:Week:Compact stores them as ``obj.data["data"]``: a list of
    ``{"daytype_list": ..., "schedule_day_name": ...}`` dicts. Incomplete pairs are left out.
    """
    pairs: list[tuple[str, str]] = []
    items_raw: Any = obj.data.get("data") or []
    if not isinstance(items_raw, list):
        items_raw = []
    for item in cast("list[dict[str, Any]]", items_raw):
        daytype_value = item.get("daytype_list")
        schedule_value = item.get("schedule_day_name")
        if daytype_value is None or schedule_value is None:
            continue
        pairs.append((str(daytype_value), str(schedule_value)))
    return pairs


def _assigned(obj: IDFObject) -> _Assigned:
    """The pairs of a Schedule:Week:Compact, their day-type assignment and its problems, cached per version."""
    version = obj.mutation_version
    cached = _assignment_cache.get(obj)
    if cached is not None and cached[1] == version:
        return cached[0]
    pairs = _week_compact_pairs(obj)
    assignment = assign_day_types(parse_for_day_types(text) for text, _ in pairs)
    problems = [f"DayType List {pairs[i][0]!r} names no day type EnergyPlus knows" for i in assignment.empty]
    problems.extend(
        f"DayType List {pairs[i][0]!r} assigns {', '.join(days)}, which an earlier DayType List already has "
        "(a duplicate assignment)"
        for i, days in assignment.duplicates
    )
    if assignment.missing:
        problems.append(f"Missing some day assignments: {', '.join(assignment.missing)}")
    result: _Assigned = (pairs, assignment, tuple(problems))
    _assignment_cache[obj] = (result, version)
    return result


def week_compact_problems(obj: IDFObject) -> list[str]:
    """List the ``DayType List`` assignments of a Schedule:Week:Compact that EnergyPlus refuses as severe.

    EnergyPlus reads each ``DayType List`` as a Schedule:Compact ``For:`` field (by keyword
    substring), and stops on a field naming no day type, on a day type assigned twice, and on a week
    that leaves a day type unassigned ("Missing some day assignments").

    Args:
        obj: The Schedule:Week:Compact object.

    Returns:
        One message per problem; empty when every day type is assigned exactly once.
    """
    return list(_assigned(obj)[2])


def _find_matching_day_in_week_compact(obj: IDFObject, applicable_types: set[str]) -> str | None:
    """Find the day schedule name EnergyPlus gives the date's day type.

    Each ``DayType List`` is read as EnergyPlus reads a ``For:`` field, by case-insensitive keyword
    substring (``For:Weekdays``, ``weekdays`` and ``Weekdays,Holiday`` all name weekdays), and the
    fields are assigned day types as [assign_day_types][idfkit.schedules.day_types.assign_day_types]
    assigns them.

    Args:
        obj: The Schedule:Week:Compact object.
        applicable_types: Set of day type strings that apply.

    Returns:
        The matching day schedule name, or None if no field assigns the date's day type.
    """
    pairs, assignment, _ = _assigned(obj)
    index = assignment.field_for_day_type(specific_day_type(applicable_types))
    return None if index is None else pairs[index][1]
