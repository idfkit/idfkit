"""Core schedule evaluation logic.

Provides the main evaluate() and values() functions that dispatch to
type-specific evaluators.
"""

from __future__ import annotations

import warnings
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from idfkit.schedules.compact import evaluate_compact, evaluate_compact_range
from idfkit.schedules.day import (
    evaluate_constant,
    evaluate_day_hourly,
    evaluate_day_interval,
    evaluate_day_list,
)
from idfkit.schedules.errors import (
    MalformedScheduleError,
    ScheduleEvaluationError,
    ScheduleReferenceError,
    UnsupportedScheduleType,
)
from idfkit.schedules.file import ScheduleFileCache, evaluate_schedule_file
from idfkit.schedules.holidays import (
    extract_special_days,
    get_daylight_saving_days,
    get_holidays,
    get_special_days_by_type,
)
from idfkit.schedules.types import (
    DayType,
    DayTypeInput,
    Interpolation,
    InterpolationInput,
    parse_day_type,
    parse_interpolation,
)
from idfkit.schedules.week import evaluate_week_compact, evaluate_week_daily
from idfkit.schedules.year import evaluate_year
from idfkit.simulation.fs import FileSystem, LocalFileSystem

if TYPE_CHECKING:
    from idfkit.document import AnyIDFDocument
    from idfkit.objects import IDFObject

__all__ = [
    "MalformedScheduleError",
    "ScheduleEvaluationError",
    "ScheduleReferenceError",
    "UnsupportedScheduleType",
    "evaluate",
    "values",
]


def _get_special_days(document: AnyIDFDocument | None, year: int) -> tuple[set[date], set[date], set[date]]:
    """Get holidays and custom days from document."""
    if document is None:
        return set(), set(), set()
    holidays = get_holidays(document, year)
    custom_day_1 = get_special_days_by_type(document, year, "CustomDay1")
    custom_day_2 = get_special_days_by_type(document, year, "CustomDay2")
    return holidays, custom_day_1, custom_day_2


#: Schedule types EnergyPlus never reads through a DST shift: day schedules are not looked up by date,
#: and a constant has nothing to shift.
_NO_DST_TYPES = frozenset([
    "Schedule:Constant",
    "Schedule:Day:Hourly",
    "Schedule:Day:Interval",
    "Schedule:Day:List",
])


def _dst_days(
    schedule: IDFObject, document: AnyIDFDocument | None, year: int, day_type: DayType, daylight_saving: bool
) -> set[date]:
    """The dates on which EnergyPlus reads *schedule* one hour ahead, for daylight saving time.

    EnergyPlus looks a schedule up at ``HourOfDay + DSTIndicator`` on the days of the document's
    ``RunPeriodControl:DaylightSavingTime``. Design days carry their own DST indicator (off by
    default), so an overridden ``day_type`` is not shifted. A Schedule:File whose ``Adjust Schedule
    for Daylight Savings`` is ``No`` is not shifted either.
    """
    if not daylight_saving or document is None or day_type is not DayType.NORMAL:
        return set()
    if schedule.obj_type in _NO_DST_TYPES:
        return set()
    if schedule.obj_type == "Schedule:File":
        adjust = schedule.get("Adjust Schedule for Daylight Savings")
        if isinstance(adjust, str) and adjust.strip().lower() == "no":
            return set()
    return get_daylight_saving_days(document, year)


_DESIGN_SPECIAL_DAY_TYPES = ("summerdesignday", "winterdesignday")


def _warn_design_special_days(
    schedule: IDFObject, document: AnyIDFDocument | None, first: date, last: date, day_type: DayType
) -> None:
    """Warn that a design-day RunPeriodControl:SpecialDays in *first*..*last* is read as its weekday.

    EnergyPlus gives such a date its SummerDesignDay or WinterDesignDay day schedule; idfkit does not
    apply these special days yet.
    """
    if document is None or day_type is not DayType.NORMAL or schedule.obj_type in _NO_DST_TYPES:
        return
    for year in range(first.year, last.year + 1):
        for special in extract_special_days(document, year):
            if special.day_type.strip().lower() not in _DESIGN_SPECIAL_DAY_TYPES:
                continue
            end = special.start_date + timedelta(days=max(special.duration, 1) - 1)
            if special.start_date <= last and end >= first:
                warnings.warn(
                    f"RunPeriodControl:SpecialDays {special.name!r} ({special.day_type}, from "
                    f"{special.start_date.month}/{special.start_date.day}) is not applied: idfkit evaluates its "
                    f"dates as their weekday, while EnergyPlus gives them the {special.day_type} day schedule",
                    UserWarning,
                    stacklevel=3,
                )


def _eval_simple_day(schedule: IDFObject, dt: datetime, schedule_type: str) -> float:
    """Evaluate simple day schedule types that don't need document."""
    if schedule_type == "Schedule:Constant":
        return evaluate_constant(schedule, dt)
    if schedule_type == "Schedule:Day:Hourly":
        return evaluate_day_hourly(schedule, dt)
    if schedule_type == "Schedule:Day:Interval":
        return evaluate_day_interval(schedule, dt)
    if schedule_type == "Schedule:Day:List":
        return evaluate_day_list(schedule, dt)
    msg = f"Not a simple day schedule: {schedule_type}"
    raise ValueError(msg)


# Schedule types that don't need a document reference
_SIMPLE_DAY_TYPES = frozenset([
    "Schedule:Constant",
    "Schedule:Day:Hourly",
    "Schedule:Day:Interval",
    "Schedule:Day:List",
])

# Schedule types that require a document
_DOCUMENT_REQUIRED_TYPES = frozenset(["Schedule:Week:Daily", "Schedule:Week:Compact", "Schedule:Year"])


def evaluate(
    schedule: IDFObject,
    dt: datetime,
    document: AnyIDFDocument | None = None,
    day_type: DayTypeInput | None = None,
    fs: FileSystem | None = None,
    base_path: Path | str | None = None,
    daylight_saving: bool = True,
) -> float:
    """Evaluate a schedule at a specific datetime.

    ``dt`` is in standard time, as EnergyPlus reports. On the days of the document's
    ``RunPeriodControl:DaylightSavingTime`` the value is the one an hour later, as EnergyPlus reads
    it (the last hour of a day reads the next day's first hour).

    Args:
        schedule: An IDF schedule object (any supported type).
        dt: The datetime to evaluate.
        document: Required for schedules that reference others (Year, Week).
                  If None, extracted from schedule._document if available.
        day_type: Override with design day schedule (for sizing calculations).
                  Accepts "normal", "summer", "winter", "holiday", "customday1", "customday2".
        fs: FileSystem for Schedule:File (default: LocalFileSystem).
        base_path: Base directory for Schedule:File relative paths.
        daylight_saving: Apply the document's daylight saving time, as EnergyPlus does. ``False``
            gives the schedule's clock values.

    Returns:
        The schedule value as a float.

    Raises:
        ScheduleEvaluationError: If schedule type is unsupported or malformed.
        ScheduleReferenceError: If a referenced schedule cannot be found.

    Examples:
        >>> evaluate(schedule, datetime(2024, 7, 15, 14, 0))  # Normal evaluation
        >>> evaluate(schedule, dt, day_type="summer")  # Summer design day
        >>> evaluate(schedule, dt, day_type="winter")  # Winter design day
    """
    if document is None:
        document = getattr(schedule, "_document", None)

    day_type_enum = parse_day_type(day_type)
    schedule_type = schedule.obj_type
    if dt.date() in _dst_days(schedule, document, dt.year, day_type_enum, daylight_saving):
        dt += timedelta(hours=1)
    _warn_design_special_days(schedule, document, dt.date(), dt.date(), day_type_enum)

    try:
        # Simple day schedules
        if schedule_type in _SIMPLE_DAY_TYPES:
            return _eval_simple_day(schedule, dt, schedule_type)

        # Get special days for complex types
        holidays, custom_day_1, custom_day_2 = _get_special_days(document, dt.year)

        # Document-required types
        if schedule_type in _DOCUMENT_REQUIRED_TYPES:
            if document is None:
                msg = f"Document required for {schedule_type} evaluation"
                raise ScheduleReferenceError(msg)
            return _eval_document_schedule(schedule, dt, document, day_type_enum, holidays, custom_day_1, custom_day_2)

        # Schedule:Compact
        if schedule_type == "Schedule:Compact":
            return evaluate_compact(schedule, dt, day_type_enum, holidays, custom_day_1, custom_day_2)

        # Schedule:File
        if schedule_type == "Schedule:File":
            return evaluate_schedule_file(schedule, dt, fs or LocalFileSystem(), base_path)

        msg = f"Unsupported schedule type: {schedule_type}"
        raise UnsupportedScheduleType(msg)

    except ScheduleEvaluationError:
        raise
    except (ValueError, KeyError) as e:
        msg = f"Error evaluating {schedule_type}: {e}"
        raise MalformedScheduleError(msg) from e


def _eval_document_schedule(
    schedule: IDFObject,
    dt: datetime,
    document: AnyIDFDocument,
    day_type: DayType,
    holidays: set[date],
    custom_day_1: set[date],
    custom_day_2: set[date],
) -> float:
    """Evaluate schedule types that require a document."""
    schedule_type = schedule.obj_type
    if schedule_type == "Schedule:Week:Daily":
        return evaluate_week_daily(schedule, dt, document, day_type, holidays, custom_day_1, custom_day_2)
    if schedule_type == "Schedule:Week:Compact":
        return evaluate_week_compact(schedule, dt, document, day_type, holidays, custom_day_1, custom_day_2)
    if schedule_type == "Schedule:Year":
        return evaluate_year(schedule, dt, document, day_type, holidays, custom_day_1, custom_day_2)
    msg = f"Not a document schedule: {schedule_type}"
    raise ValueError(msg)


def values(
    schedule: IDFObject,
    year: int = 2024,
    timestep: int = 1,
    start_date: tuple[int, int] = (1, 1),
    end_date: tuple[int, int] = (12, 31),
    document: AnyIDFDocument | None = None,
    day_type: DayTypeInput | None = None,
    interpolation: InterpolationInput | None = None,
    fs: FileSystem | None = None,
    base_path: Path | str | None = None,
    daylight_saving: bool = True,
) -> list[float]:
    """Generate schedule values for a date range.

    Each value is the one EnergyPlus reports as ``Schedule Value`` for that timestep when it
    simulates at ``timestep`` steps per hour, to the bit: see
    [Interpolation][idfkit.schedules.types.Interpolation] for how a timestep's value is taken.
    Timesteps are in standard time, as EnergyPlus reports them: on the days of the document's
    ``RunPeriodControl:DaylightSavingTime`` each value is the schedule's value an hour later.

    Args:
        schedule: An IDF schedule object.
        year: Year for the date range.
        timestep: Values per hour: 1, 2, 3, 4, 5, 6, 10, 12, 15, 20, 30 or 60, the timesteps
                  EnergyPlus runs.
        start_date: Start date as (month, day).
        end_date: End date as (month, day).
        document: Required for schedules that reference others.
        day_type: Override day type for all days.
                  Accepts "normal", "summer", "winter", "holiday", "customday1", "customday2".
        interpolation: Interpolation mode for day schedules and Schedule:File objects whose
                       ``Interpolate to Timestep`` is blank. Accepts "no", "step", "average",
                       "linear".
        fs: FileSystem for Schedule:File.
        base_path: Base directory for Schedule:File relative paths.
        daylight_saving: Apply the document's daylight saving time, as EnergyPlus does. ``False``
            gives the schedule's clock values. Design-day ``day_type`` overrides are never shifted.

    Returns:
        List of values, one per timestep for the entire period.

    Raises:
        ValueError: If ``timestep`` does not divide the hour.

    Examples:
        >>> values(schedule, year=2024)  # Hourly values for full year
        >>> values(schedule, year=2024, timestep=4)  # 15-minute intervals
        >>> values(schedule, year=2024, day_type="summer")  # Summer design day
    """
    if timestep <= 0 or 60 % timestep:
        msg = f"timestep must divide the hour, as in EnergyPlus: got {timestep}"
        raise ValueError(msg)

    # Get document from schedule if not provided
    if document is None:
        document = getattr(schedule, "_document", None)

    # Parse enum inputs
    day_type_enum = parse_day_type(day_type)
    interpolation_enum = parse_interpolation(interpolation)

    minutes_per_step = 60 // timestep
    first = date(year, start_date[0], start_date[1])
    last = date(year, end_date[0], end_date[1])
    if last < first:
        return []

    dst_days = _dst_days(schedule, document, year, day_type_enum, daylight_saving)
    shift = any(first <= d <= last for d in dst_days)
    # A shifted day's last hour reads the next day's first hour, so the series runs a day further.
    series_end = last + timedelta(days=1) if shift else last

    _warn_design_special_days(schedule, document, first, series_end, day_type_enum)
    holidays: set[date] = set()
    custom_day_1: set[date] = set()
    custom_day_2: set[date] = set()
    if document is not None:
        for y in range(year, series_end.year + 1):
            holidays |= get_holidays(document, y)
            custom_day_1 |= get_special_days_by_type(document, y, "CustomDay1")
            custom_day_2 |= get_special_days_by_type(document, y, "CustomDay2")

    series = _series(
        schedule,
        first,
        series_end,
        minutes_per_step,
        document,
        day_type_enum,
        holidays,
        custom_day_1,
        custom_day_2,
        interpolation_enum,
        fs,
        base_path,
    )
    if not shift:
        return series

    per_day = 24 * timestep
    count = ((last - first).days + 1) * per_day
    result: list[float] = []
    for index in range(count):
        day = first + timedelta(days=index // per_day)
        result.append(series[index + timestep] if day in dst_days else series[index])
    return result


def _series(
    schedule: IDFObject,
    first: date,
    last: date,
    minutes_per_step: int,
    document: AnyIDFDocument | None,
    day_type: DayType,
    holidays: set[date],
    custom_day_1: set[date],
    custom_day_2: set[date],
    interpolation: Interpolation,
    fs: FileSystem | None,
    base_path: Path | str | None,
) -> list[float]:
    """The clock-time values of *schedule* at every timestep from *first* through *last*."""
    schedule_type = schedule.obj_type
    # Schedule:Compact: parse once, find the day rule once per date and evaluate each rule's
    # timesteps once, rather than doing all three at every timestep.
    if schedule_type == "Schedule:Compact":
        try:
            return evaluate_compact_range(
                schedule, first, last, minutes_per_step, day_type, holidays, custom_day_1, custom_day_2
            )
        except ValueError as e:
            msg = f"Error evaluating {schedule_type}: {e}"
            raise MalformedScheduleError(msg) from e

    file_cache = ScheduleFileCache() if schedule_type == "Schedule:File" else None
    current = datetime(first.year, first.month, first.day)
    end = datetime(last.year, last.month, last.day, 23, 59)
    step = timedelta(minutes=minutes_per_step)
    result: list[float] = []
    while current <= end:
        result.append(
            _evaluate_with_interpolation(
                schedule,
                current,
                document,
                day_type,
                holidays,
                custom_day_1,
                custom_day_2,
                interpolation,
                fs,
                base_path,
                file_cache,
                minutes_per_step,
            )
        )
        current += step
    return result


def _evaluate_with_interpolation(
    schedule: IDFObject,
    dt: datetime,
    document: AnyIDFDocument | None,
    day_type: DayType,
    holidays: set[date],
    custom_day_1: set[date],
    custom_day_2: set[date],
    interpolation: Interpolation,
    fs: FileSystem | None,
    base_path: Path | str | None,
    file_cache: ScheduleFileCache | None,
    interval_minutes: float = 0.0,
) -> float:
    """Evaluate with interpolation support, averaging over ``interval_minutes`` where asked to."""
    schedule_type = schedule.obj_type

    if schedule_type == "Schedule:Compact":
        try:
            return evaluate_compact(
                schedule, dt, day_type, holidays, custom_day_1, custom_day_2, interval_minutes=interval_minutes
            )
        except ValueError as e:
            msg = f"Error evaluating {schedule_type}: {e}"
            raise MalformedScheduleError(msg) from e

    # Day schedules with native interpolation support
    if schedule_type == "Schedule:Day:Interval":
        return evaluate_day_interval(schedule, dt, interpolation, interval_minutes)
    if schedule_type == "Schedule:Day:List":
        return evaluate_day_list(schedule, dt, interpolation, interval_minutes)

    # Schedule:File with interpolation
    if schedule_type == "Schedule:File":
        return evaluate_schedule_file(
            schedule, dt, fs or LocalFileSystem(), base_path, file_cache, interpolation, interval_minutes
        )

    # Week/Year schedules need document and pass interpolation through
    if schedule_type in _DOCUMENT_REQUIRED_TYPES:
        if document is None:
            msg = f"Document required for {schedule_type} evaluation"
            raise ScheduleReferenceError(msg)
        return _eval_document_with_interp(
            schedule, dt, document, day_type, holidays, custom_day_1, custom_day_2, interpolation, interval_minutes
        )

    # For other types, use simple evaluation
    return evaluate(schedule, dt, document, day_type, fs, base_path)


def _eval_document_with_interp(
    schedule: IDFObject,
    dt: datetime,
    document: AnyIDFDocument,
    day_type: DayType,
    holidays: set[date],
    custom_day_1: set[date],
    custom_day_2: set[date],
    interpolation: Interpolation,
    interval_minutes: float = 0.0,
) -> float:
    """Evaluate document-dependent schedules with interpolation."""
    schedule_type = schedule.obj_type
    if schedule_type == "Schedule:Week:Daily":
        return evaluate_week_daily(
            schedule, dt, document, day_type, holidays, custom_day_1, custom_day_2, interpolation, interval_minutes
        )
    if schedule_type == "Schedule:Week:Compact":
        return evaluate_week_compact(
            schedule, dt, document, day_type, holidays, custom_day_1, custom_day_2, interpolation, interval_minutes
        )
    if schedule_type == "Schedule:Year":
        return evaluate_year(
            schedule, dt, document, day_type, holidays, custom_day_1, custom_day_2, interpolation, interval_minutes
        )
    msg = f"Not a document schedule: {schedule_type}"
    raise ValueError(msg)
