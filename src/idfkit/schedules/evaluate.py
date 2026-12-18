"""Core schedule evaluation logic.

Provides the main evaluate() and values() functions that dispatch to
type-specific evaluators.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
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
from idfkit.schedules.holidays import get_daylight_saving_days, get_special_day_types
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


_SpecialDays = dict[date, str]
"""``{date: special day type}``, as [get_special_day_types][idfkit.schedules.holidays.get_special_day_types] gives."""

#: The ``day_type`` EnergyPlus evaluates a design-day ``RunPeriodControl:SpecialDays`` date as.
_DESIGN_DAY_TYPES = {"SummerDesignDay": DayType.SUMMER_DESIGN, "WinterDesignDay": DayType.WINTER_DESIGN}

#: Schedule types whose values depend on the day type, so that a design-day special day changes them.
_DAY_TYPE_DEPENDENT = frozenset(["Schedule:Compact", "Schedule:Year", "Schedule:Week:Daily", "Schedule:Week:Compact"])


def _special_days(document: AnyIDFDocument | None, year: int) -> _SpecialDays:
    return {} if document is None else get_special_day_types(document, year)


def _special_sets(special: _SpecialDays) -> tuple[set[date], set[date], set[date]]:
    """The Holiday, CustomDay1 and CustomDay2 dates of *special*."""
    sets: dict[str, set[date]] = {"Holiday": set(), "CustomDay1": set(), "CustomDay2": set()}
    for d, kind in special.items():
        if kind in sets:
            sets[kind].add(d)
    return sets["Holiday"], sets["CustomDay1"], sets["CustomDay2"]


def _day_type_of(special: _SpecialDays, d: date, day_type: DayType) -> DayType:
    """*day_type*, or for a normal day, the design day type of a design-day special day."""
    if day_type is not DayType.NORMAL:
        return day_type
    return _DESIGN_DAY_TYPES.get(special.get(d, ""), DayType.NORMAL)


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
    ``RunPeriodControl:DaylightSavingTime``, whatever their day type: holidays, custom days and
    design-day special days are shifted too. A design day (``day_type`` ``"summer"`` or ``"winter"``)
    carries its own DST indicator (off by default) and is not. A Schedule:File whose ``Adjust Schedule
    for Daylight Savings`` is ``No`` is not shifted either.
    """
    if not daylight_saving or document is None or day_type in (DayType.SUMMER_DESIGN, DayType.WINTER_DESIGN):
        return set()
    if schedule.obj_type in _NO_DST_TYPES:
        return set()
    if schedule.obj_type == "Schedule:File":
        # Read from the data: the field arrived in EnergyPlus 22.1, and before it every Schedule:File follows DST.
        adjust = schedule.data.get("adjust_schedule_for_daylight_savings")
        if isinstance(adjust, str) and adjust.strip().lower() == "no":
            return set()
    return get_daylight_saving_days(document, year)


def _proxy_date(month: int, day: int, weekday: int) -> date:
    """A date on *month*/*day* (Feb 29 included) that falls on *weekday*."""
    for year in range(2000, 2028):
        if (month, day) == (2, 29) and not calendar.isleap(year):
            continue
        candidate = date(year, month, day)
        if candidate.weekday() == weekday:
            return candidate
    msg = f"no date {month}/{day} falls on weekday {weekday}"  # pragma: no cover - 28 years hold them all
    raise ValueError(msg)  # pragma: no cover


def _reading_day(d: date, run_end: date, special: _SpecialDays) -> tuple[date, _SpecialDays]:
    """The day EnergyPlus reads for the hour after *d*'s last one, during daylight saving time.

    EnergyPlus reads the next day of its leap-year calendar, on which Feb 28 of a common year is followed
    by Feb 29 and Dec 31 by Jan 1 of the same year, with the day type of the next date: the last day of
    the run (*run_end*) keeps its own day type. Measured with EnergyPlus 24.1.0, see
    ``tests/schedules/test_energyplus_dst_parity.py``.

    Returns:
        The date to evaluate and its special days: *d*'s next date and *special* when that is what
        EnergyPlus reads, else a stand-in date with the right month, day, weekday and special day.
    """
    following = d + timedelta(days=1)
    if (d.month, d.day) == (2, 28) and not calendar.isleap(d.year):
        month, day = 2, 29
    elif (d.month, d.day) == (12, 31):
        month, day = 1, 1
    else:
        month, day = following.month, following.day
    source = d if d >= run_end else following
    if source == following and (month, day) == (following.month, following.day):
        return following, special
    proxy = _proxy_date(month, day, source.weekday())
    kind = special.get(source)
    return proxy, ({proxy: kind} if kind is not None else {})


def _an_hour_later(dt: datetime, special: _SpecialDays) -> tuple[datetime, _SpecialDays]:
    """*dt* an hour later, as EnergyPlus reads it during DST, and the special days to read it with.

    The last hour of a day reads the day [_reading_day][idfkit.schedules.evaluate._reading_day] gives, as a
    whole-year run reads it (Dec 31 is the run's last day).
    """
    later = dt + timedelta(hours=1)
    if later.date() == dt.date():
        return later, special
    proxy, special = _reading_day(dt.date(), date(dt.year, 12, 31), special)
    return datetime.combine(proxy, later.time()), special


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
    it in a run of the whole of ``dt``'s year (see [values][idfkit.schedules.evaluate.values] for which
    day the last hour of a day reads). Special days apply as in ``values``.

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
    special = _special_days(document, dt.year)
    if dt.date() in _dst_days(schedule, document, dt.year, day_type_enum, daylight_saving):
        dt, special = _an_hour_later(dt, special)
    day_type_enum = _day_type_of(special, dt.date(), day_type_enum)
    holidays, custom_day_1, custom_day_2 = _special_sets(special)

    try:
        # Simple day schedules
        if schedule_type in _SIMPLE_DAY_TYPES:
            return _eval_simple_day(schedule, dt, schedule_type)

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
    simulates a ``RunPeriod`` from ``start_date`` to ``end_date`` of ``year`` at ``timestep`` steps per
    hour, to the bit: see [Interpolation][idfkit.schedules.types.Interpolation] for how a timestep's
    value is taken. ``RunPeriodControl:SpecialDays`` apply as in EnergyPlus: a later one overwrites an
    earlier one, and a ``SummerDesignDay`` or ``WinterDesignDay`` special day takes that day schedule.

    Timesteps are in standard time, as EnergyPlus reports them: on the days of the document's
    ``RunPeriodControl:DaylightSavingTime`` each value is the schedule's value an hour later. A day's last
    hour then reads the next day of EnergyPlus's leap-year calendar (Feb 28 of a common year reads Feb
    29, Dec 31 reads Jan 1 of the same year) with the next date's day type, except on ``end_date``, the
    last day of the run, which keeps its own day type, as in EnergyPlus. So the values of a range can
    differ in its last hour from the same days inside a longer range.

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
            gives the schedule's clock values. Design-day ``day_type`` overrides (``"summer"``,
            ``"winter"``) are never shifted, as a design day is not; the others are.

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

    special = _special_days(document, year)
    holidays, custom_day_1, custom_day_2 = _special_sets(special)
    args = _SeriesArgs(schedule, minutes_per_step, document, day_type_enum, interpolation_enum, fs, base_path)
    series = _series(
        schedule,
        first,
        last,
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
    # A design-day special day takes its SummerDesignDay or WinterDesignDay day schedule.
    if day_type_enum is DayType.NORMAL and schedule.obj_type in _DAY_TYPE_DEPENDENT:
        for d, kind in special.items():
            if kind in _DESIGN_DAY_TYPES and first <= d <= last:
                at = (d - first).days * 24 * timestep
                series[at : at + 24 * timestep] = args.day(d, special)

    dst_days = [d for d in _dst_days(schedule, document, year, day_type_enum, daylight_saving) if first <= d <= last]
    return _shift_dst(series, first, last, timestep, sorted(dst_days), special, args) if dst_days else series


@dataclass(frozen=True)
class _SeriesArgs:
    """What [_series][idfkit.schedules.evaluate._series] needs besides the dates and special days."""

    schedule: IDFObject
    minutes_per_step: int
    document: AnyIDFDocument | None
    day_type: DayType
    interpolation: Interpolation
    fs: FileSystem | None
    base_path: Path | str | None

    def day(self, d: date, special: _SpecialDays) -> list[float]:
        """The clock-time values of the one day *d*, with *special* as its year's special days."""
        holidays, custom_day_1, custom_day_2 = _special_sets(special)
        return _series(
            self.schedule,
            d,
            d,
            self.minutes_per_step,
            self.document,
            _day_type_of(special, d, self.day_type),
            holidays,
            custom_day_1,
            custom_day_2,
            self.interpolation,
            self.fs,
            self.base_path,
        )


def _shift_dst(
    series: list[float],
    first: date,
    last: date,
    timestep: int,
    dst_days: list[date],
    special: _SpecialDays,
    args: _SeriesArgs,
) -> list[float]:
    """*series* with each of *dst_days* read an hour later, as EnergyPlus reads it.

    A day's last hour reads the first hour of the day [_reading_day][idfkit.schedules.evaluate._reading_day]
    gives, taken from the unshifted *series* when it is in it.
    """
    per_day = 24 * timestep
    result = list(series)
    for d in dst_days:
        at = (d - first).days * per_day
        following, following_special = _reading_day(d, last, special)
        if following_special is special:
            next_at = (following - first).days * per_day
            head = series[next_at : next_at + timestep]
        else:
            head = args.day(following, following_special)[:timestep]
        result[at : at + per_day] = series[at + timestep : at + per_day] + head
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
