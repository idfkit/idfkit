"""Day schedule evaluation.

Handles Schedule:Constant, Schedule:Day:Hourly, Schedule:Day:Interval,
and Schedule:Day:List objects.
"""

from __future__ import annotations

import re
from datetime import datetime, time
from typing import TYPE_CHECKING, Any, cast

from idfkit.schedules.errors import MalformedScheduleError
from idfkit.schedules.time_utils import (
    END_OF_DAY,
    MINUTES_PER_DAY,
    evaluate_time_values,
    parse_interpolate_keyword,
    step_minute_values,
    time_to_minutes,
    timestep_value,
)
from idfkit.schedules.types import Interpolation, TimeValue

if TYPE_CHECKING:
    from idfkit.objects import IDFObject

__all__ = [
    "evaluate_constant",
    "evaluate_day_hourly",
    "evaluate_day_interval",
    "evaluate_day_list",
    "get_day_values",
]


def _parse_time(time_str: str) -> time:
    """Parse an EnergyPlus time string.

    Formats: "HH:MM", "H:MM", "HH:MM:SS", or just "HH" (hour only).
    Special case: "24:00" means end of day (treated as 23:59:59.999999).

    Args:
        time_str: Time string to parse.

    Returns:
        Python time object.
    """
    time_str = time_str.strip()

    # Handle "24:00" as end of day
    if time_str.startswith("24"):
        return END_OF_DAY

    # Try various formats
    # HH:MM:SS
    match = re.match(r"^(\d{1,2}):(\d{2}):(\d{2})$", time_str)
    if match:
        return time(int(match[1]), int(match[2]), int(match[3]))

    # HH:MM
    match = re.match(r"^(\d{1,2}):(\d{2})$", time_str)
    if match:
        return time(int(match[1]), int(match[2]))

    # HH only
    match = re.match(r"^(\d{1,2})$", time_str)
    if match:
        return time(int(match[1]), 0)

    msg = f"Cannot parse time: {time_str!r}"
    raise ValueError(msg)


def evaluate_constant(obj: IDFObject, dt: datetime) -> float:
    """Evaluate a Schedule:Constant.

    Args:
        obj: The Schedule:Constant object.
        dt: The datetime to evaluate (unused, value is constant).

    Returns:
        The constant schedule value.
    """
    _ = dt  # Unused but kept for consistent interface
    value = obj.get("Hourly Value")
    if value is None:
        return 0.0
    return float(value)


def evaluate_day_hourly(obj: IDFObject, dt: datetime) -> float:
    """Evaluate a Schedule:Day:Hourly.

    This schedule type has 24 values, one for each hour of the day.

    Args:
        obj: The Schedule:Day:Hourly object.
        dt: The datetime to evaluate.

    Returns:
        The schedule value for the given hour.
    """
    hour = dt.hour  # 0-23
    field_name = f"Hour {hour + 1}"  # Fields are "Hour 1" through "Hour 24"
    value = obj.get(field_name)
    if value is None:
        return 0.0
    return float(value)


def evaluate_day_interval(
    obj: IDFObject,
    dt: datetime,
    interpolation: Interpolation = Interpolation.NO,
    interval_minutes: float = 0.0,
) -> float:
    """Evaluate a Schedule:Day:Interval.

    This schedule type has time/value pairs where each value applies
    UNTIL the specified time.

    Args:
        obj: The Schedule:Day:Interval object.
        dt: The datetime to evaluate.
        interpolation: Interpolation mode, used when the object's ``Interpolate to Timestep``
            is blank.
        interval_minutes: Length of the timestep starting at ``dt``; the value is then EnergyPlus's
            for that timestep. 0 (the default) gives the value of the minute containing ``dt``.

    Returns:
        The schedule value at the given time.

    Raises:
        MalformedScheduleError: If the last time is not 24:00. EnergyPlus stops on such a day
            ("incomplete day detected"); it is not extended with the last value.
    """
    time_values = _parse_interval_time_values(obj)
    if not time_values or time_values[-1].until_time != END_OF_DAY:
        end = "no time" if not time_values else f"{time_values[-1].until_time:%H:%M}"
        msg = f"Schedule:Day:Interval {obj.name!r} ends at {end}, not 24:00, so the rest of the day has no value"
        raise MalformedScheduleError(msg)
    interpolation = _own_interpolation(obj, interpolation)
    return evaluate_time_values(time_values, dt.time(), interpolation, interval_minutes)


def evaluate_day_list(
    obj: IDFObject,
    dt: datetime,
    interpolation: Interpolation = Interpolation.NO,
    interval_minutes: float = 0.0,
) -> float:
    """Evaluate a Schedule:Day:List.

    This schedule type has values at fixed intervals.

    Args:
        obj: The Schedule:Day:List object.
        dt: The datetime to evaluate.
        interpolation: Interpolation mode, used when the object's ``Interpolate to Timestep``
            is blank.
        interval_minutes: Length of the timestep starting at ``dt``; the value is then EnergyPlus's
            for that timestep. 0 (the default) gives the value of the minute containing ``dt``.

    Returns:
        The schedule value at the given time.

    Raises:
        MalformedScheduleError: If ``Minutes per Item`` does not divide 60, or the list does not hold
            exactly one item per ``Minutes per Item`` of the day, both of which EnergyPlus refuses.
    """
    # Get minutes per item (default 60)
    minutes_per_item = obj.get("Minutes per Item")
    minutes_per_item = 60 if minutes_per_item is None else int(minutes_per_item)

    interpolation = _own_interpolation(obj, interpolation)

    # Schedule:Day:List stores its items canonically as ``obj.data["extensions"]``, a list of
    # ``{"value": ...}`` dicts.
    items_raw: Any = obj.data.get("extensions") or []
    if not isinstance(items_raw, list):
        items_raw = []
    items = tuple(
        float(item["value"]) for item in cast("list[dict[str, Any]]", items_raw) if item.get("value") is not None
    )
    if minutes_per_item <= 0 or 60 % minutes_per_item:
        msg = f"Schedule:Day:List {obj.name!r}: 'Minutes per Item' is {minutes_per_item}, which does not divide 60"
        raise MalformedScheduleError(msg)
    expected = MINUTES_PER_DAY // minutes_per_item
    if len(items) != expected:
        msg = (
            f"Schedule:Day:List {obj.name!r} has {len(items)} items, but a day at {minutes_per_item} minutes "
            f"per item needs {expected}"
        )
        raise MalformedScheduleError(msg)

    minutes = step_minute_values(items, minutes_per_item)
    start = min(int(time_to_minutes(dt.time())), MINUTES_PER_DAY - 1)
    # EnergyPlus fills a list's minutes as steps whatever the mode, so Linear builds no ramp here:
    # it reads the last minute of each timestep, as No does.
    if interval_minutes > 0:
        return timestep_value(minutes, start, int(interval_minutes), interpolation)
    return minutes[start]


def _own_interpolation(obj: IDFObject, default: Interpolation) -> Interpolation:
    """The day schedule's own ``Interpolate to Timestep``, or ``default`` when it sets none."""
    return parse_interpolate_keyword(obj.get("Interpolate to Timestep")) or default


def _parse_interval_time_values(obj: IDFObject) -> list[TimeValue]:
    """Parse time-value pairs from a Schedule:Day:Interval.

    Args:
        obj: The Schedule:Day:Interval object.

    Returns:
        List of TimeValue pairs.

    Raises:
        ValueError: If times are not in ascending order.
    """
    time_values: list[TimeValue] = []

    # Schedule:Day:Interval stores its time/value pairs canonically as
    # ``obj.data["data"]`` — a list of ``{"time": ..., "value_until_time": ...}``
    # dicts. Up to 144 entries (one per 10 minutes).
    items_raw: Any = obj.data.get("data") or []
    if not isinstance(items_raw, list):
        items_raw = []
    items: list[dict[str, Any]] = cast("list[dict[str, Any]]", items_raw)
    prev_minutes = -1.0
    for item in items:
        time_str = item.get("time")
        value = item.get("value_until_time")
        if time_str is None or value is None:
            break

        until_time = _parse_time(str(time_str))
        current_minutes = time_to_minutes(until_time)

        if current_minutes <= prev_minutes:
            msg = f"Times must be in ascending order: {time_str!r} <= previous"
            raise ValueError(msg)
        prev_minutes = current_minutes

        time_values.append(TimeValue(until_time=until_time, value=float(value)))

    return time_values


def get_day_values(
    obj: IDFObject,
    timestep: int = 1,
    interpolation: Interpolation = Interpolation.NO,
) -> list[float]:
    """Get all values for a day schedule at the specified timestep.

    Args:
        obj: A day schedule object (Constant, Hourly, Interval, or List).
        timestep: Number of values per hour (1, 2, 4, 6, 12, or 60).
        interpolation: Interpolation mode.

    Returns:
        List of values for the day (24 * timestep values).
    """
    obj_type = obj.obj_type
    values: list[float] = []

    minutes_per_step = 60 // timestep

    for hour in range(24):
        for step in range(timestep):
            minute = step * minutes_per_step
            dt = datetime(2024, 1, 1, hour, minute)

            if obj_type == "Schedule:Constant":
                value = evaluate_constant(obj, dt)
            elif obj_type == "Schedule:Day:Hourly":
                value = evaluate_day_hourly(obj, dt)
            elif obj_type == "Schedule:Day:Interval":
                value = evaluate_day_interval(obj, dt, interpolation, minutes_per_step)
            elif obj_type == "Schedule:Day:List":
                value = evaluate_day_list(obj, dt, interpolation, minutes_per_step)
            else:
                msg = f"Unsupported day schedule type: {obj_type}"
                raise ValueError(msg)

            values.append(value)

    return values
