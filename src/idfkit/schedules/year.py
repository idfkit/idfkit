"""Year schedule evaluation.

Handles Schedule:Year objects which reference week schedules for date ranges.
"""

from __future__ import annotations

import weakref
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, cast

from idfkit.schedules.errors import MalformedScheduleError
from idfkit.schedules.types import DayType, Interpolation

if TYPE_CHECKING:
    from idfkit.document import AnyIDFDocument
    from idfkit.objects import IDFObject

__all__ = [
    "evaluate_year",
    "year_problems",
]

#: EnergyPlus numbers a schedule's days on a leap-year calendar: Mar 1 is day 61 in every year.
_LEAP_YEAR = 2000
_DAYS = 366
_FEB_28, _FEB_29 = 58, 59

# Per object: (week name of each leap-calendar day, problems, mutation_version). evaluate_year reads it
# at every timestep, so it is built once per object and rebuilt when the object is mutated.
_days_cache: weakref.WeakKeyDictionary[IDFObject, tuple[tuple[str | None, ...], tuple[str, ...], object]] = (
    weakref.WeakKeyDictionary()
)


def _parse_month_day(month_str: str, day_str: str) -> tuple[int, int]:
    """Parse month and day fields from Schedule:Year.

    Args:
        month_str: Month value (number or name).
        day_str: Day value.

    Returns:
        Tuple of (month, day).
    """
    # Month can be a number or name
    month_names = {
        "january": 1,
        "february": 2,
        "march": 3,
        "april": 4,
        "may": 5,
        "june": 6,
        "july": 7,
        "august": 8,
        "september": 9,
        "october": 10,
        "november": 11,
        "december": 12,
    }

    month_str = str(month_str).strip().lower()
    month = month_names[month_str] if month_str in month_names else _whole_number(month_str)

    day = _whole_number(str(day_str))
    return month, day


def _whole_number(text: str) -> int:
    """*text* as an int, reading ``"1.0"`` as 1: the schemas of EnergyPlus 8.9-22.1 type months and days as numbers."""
    try:
        return int(text)
    except ValueError:
        number = float(text)
        if not number.is_integer():
            raise
        return int(number)


def evaluate_year(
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
    """Evaluate a Schedule:Year at a specific datetime.

    Schedule:Year defines date ranges that reference week schedules.

    Args:
        obj: The Schedule:Year object.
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
        MalformedScheduleError: If EnergyPlus would refuse the year's date ranges (see
            [year_problems][idfkit.schedules.year.year_problems]).
        ValueError: If the week schedule cannot be found.
    """
    from idfkit.schedules.week import evaluate_week_compact, evaluate_week_daily

    problems = year_problems(obj)
    if problems:
        msg = f"Schedule:Year {obj.name!r} would stop EnergyPlus: " + "; ".join(problems)
        raise MalformedScheduleError(msg)
    d = dt.date()
    year = dt.year

    # Find the week schedule for this date
    week_name, week_obj = _find_week_for_date(obj, d, year, doc)

    if week_obj is None:
        msg = f"Week schedule not found: {week_name!r}"
        raise ValueError(msg)

    # Evaluate based on week schedule type
    week_type = week_obj.obj_type
    if week_type == "Schedule:Week:Daily":
        return evaluate_week_daily(
            week_obj,
            dt,
            doc,
            day_type,
            holidays,
            custom_day_1,
            custom_day_2,
            interpolation,
            interval_minutes,
        )
    elif week_type == "Schedule:Week:Compact":
        return evaluate_week_compact(
            week_obj,
            dt,
            doc,
            day_type,
            holidays,
            custom_day_1,
            custom_day_2,
            interpolation,
            interval_minutes,
        )
    else:
        msg = f"Unsupported week schedule type: {week_type}"
        raise ValueError(msg)


def _day_index(month: int, day: int) -> int:
    """The 0-based day of *month*/*day* on EnergyPlus's leap-year calendar."""
    return (date(_LEAP_YEAR, month, day) - date(_LEAP_YEAR, 1, 1)).days


def _label(index: int) -> str:
    d = date.fromordinal(date(_LEAP_YEAR, 1, 1).toordinal() + index)
    return f"{d.month}/{d.day}"


_RANGE_FIELDS = ("schedule_week_name", "start_month", "start_day", "end_month", "end_day")


def _week_ranges(obj: IDFObject) -> list[dict[str, Any]]:
    """The date-range groups of a Schedule:Year: dicts with schedule_week_name / start_month / start_day /
    end_month / end_day.

    They are stored canonically as ``obj.data["schedule_weeks"]``. EnergyPlus 8.9's schema has no extensible
    group for Schedule:Year, so a model at 8.9 numbers them instead: ``schedule_week_name_1``,
    ``start_month_1``, and so on.
    """
    items_raw: Any = obj.data.get("schedule_weeks")
    if isinstance(items_raw, list):
        return cast("list[dict[str, Any]]", items_raw)
    ranges: list[dict[str, Any]] = []
    while any(f"{key}_{len(ranges) + 1}" in obj.data for key in _RANGE_FIELDS):
        number = len(ranges) + 1
        ranges.append({key: obj.data.get(f"{key}_{number}") for key in _RANGE_FIELDS})
    return ranges


def _week_days(obj: IDFObject) -> tuple[tuple[str | None, ...], tuple[str, ...]]:
    """The week name of each leap-calendar day of a Schedule:Year, and what EnergyPlus would refuse.

    Each range gives its days to its week; a range whose start is after its end runs across the new year.
    Feb 29 that no range names gets the week of Feb 28, as EnergyPlus gives it (without a message).
    """
    cached = _days_cache.get(obj)
    version = obj.mutation_version
    if cached is not None and cached[2] == version:
        return cached[0], cached[1]
    days: list[str | None] = [None] * _DAYS
    overlaps: list[int] = []
    for item in _week_ranges(obj):
        week_name = item.get("schedule_week_name")
        bounds = (item.get("start_month"), item.get("start_day"), item.get("end_month"), item.get("end_day"))
        if week_name is None or any(v is None for v in bounds):
            continue
        start = _day_index(*_parse_month_day(str(bounds[0]), str(bounds[1])))
        end = _day_index(*_parse_month_day(str(bounds[2]), str(bounds[3])))
        span = range(start, end + 1) if start <= end else [*range(start, _DAYS), *range(end + 1)]
        for index in span:
            if days[index] is not None:
                overlaps.append(index)
            days[index] = str(week_name)
    if days[_FEB_29] is None:
        days[_FEB_29] = days[_FEB_28]
    problems: list[str] = []
    if overlaps:
        problems.append(
            f"it has overlapping days in its schedule pointers ({', '.join(_label(i) for i in overlaps[:5])}"
            f"{' ...' if len(overlaps) > 5 else ''})"
        )
    missing = [i for i, week in enumerate(days) if week is None]
    if missing:
        problems.append(
            f"it has missing days in its schedule pointers ({', '.join(_label(i) for i in missing[:5])}"
            f"{' ...' if len(missing) > 5 else ''})"
        )
    result = (tuple(days), tuple(problems))
    _days_cache[obj] = (*result, version)
    return result


def year_problems(obj: IDFObject) -> list[str]:
    """List the ways a Schedule:Year's date ranges are refused by EnergyPlus.

    EnergyPlus stops on a year whose ranges leave a day out ("has missing days in its schedule
    pointers") or give a day twice ("has overlapping days in its schedule pointers"). Days are numbered
    on a leap-year calendar, so a range may end on 2/29 in any year; a Feb 29 that no range names takes
    the week of Feb 28.

    Args:
        obj: The Schedule:Year object.

    Returns:
        One message per problem; empty when every day has exactly one week.
    """
    return list(_week_days(obj)[1])


def _find_week_for_date(
    obj: IDFObject,
    d: date,
    year: int,
    doc: AnyIDFDocument,
) -> tuple[str, IDFObject | None]:
    """Find the week schedule that covers a specific date.

    Args:
        obj: The Schedule:Year object.
        d: The date to find; only its month and day are read.
        year: Unused: Schedule:Year days are on a leap-year calendar in every year.
        doc: The IDF document.

    Returns:
        Tuple of (week_name, week_object): ``("", None)`` when no range covers the date, and a None
        week object when the named week is not in the document.
    """
    del year
    week_name = _week_days(obj)[0][_day_index(d.month, d.day)]
    if week_name is None:
        return "", None
    return week_name, _find_week_schedule(doc, week_name)


def _find_week_schedule(doc: AnyIDFDocument, name: str) -> IDFObject | None:
    """Find a week schedule by name in the document.

    Args:
        doc: The IDF document.
        name: The schedule name to find.

    Returns:
        The week schedule object, or None if not found.
    """
    week_types = ("Schedule:Week:Daily", "Schedule:Week:Compact")

    name_upper = name.upper()
    for sched_type in week_types:
        for obj in doc[sched_type]:
            if obj.name and obj.name.upper() == name_upper:
                return obj

    return None
