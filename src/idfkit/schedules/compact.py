"""Schedule:Compact parser and evaluator.

Handles the Schedule:Compact DSL which defines schedules in a compact format
using Through:, For:, Until:, and Interpolate: keywords.
"""

from __future__ import annotations

import re
import warnings
import weakref
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any, cast

from idfkit.schedules.day_types import (
    assign_day_types,
    get_applicable_day_types,
    parse_for_day_types,
    specific_day_type,
    unclaimed_message,
)
from idfkit.schedules.time_utils import END_OF_DAY, MINUTES_PER_DAY, evaluate_time_values, parse_interpolate_keyword
from idfkit.schedules.types import (
    CompactDayRule,
    CompactPeriod,
    DayType,
    Interpolation,
    TimeValue,
)

if TYPE_CHECKING:
    from idfkit.objects import IDFObject

__all__ = [
    "compact_problems",
    "evaluate_compact",
    "evaluate_compact_range",
    "parse_compact",
]

# Regex patterns for parsing Schedule:Compact fields. EnergyPlus reads a keyword with or without its
# colon, and with space before it: ``Through 12/31``, ``Through : 12/31``, ``For AllDays`` and
# ``Until 24:00`` all appear in its example files. The keyword must be followed by a colon or a space.
_THROUGH_PATTERN = re.compile(r"^through(?:\s*:\s*|\s+)(.+)$", re.IGNORECASE)
# The date forms EnergyPlus 24.1 reads after ``Through:``: ``10/31``, ``10-31``, ``10:31`` and ``10 31``,
# ``Oct 31``, ``31 Oct`` and ``October 31``. It refuses ``12.31`` ("Invalid \"Through:\" date").
_NUMERIC_DATE = re.compile(r"^(\d{1,2})\s*[/\-:\s]\s*(\d{1,2})$")
_MONTH_DAY = re.compile(r"^([a-z]+)\s+(\d{1,2})$", re.IGNORECASE)
_DAY_MONTH = re.compile(r"^(\d{1,2})\s+([a-z]+)$", re.IGNORECASE)
_FOR_PATTERN = re.compile(r"^for(?:\s*:\s*|\s+)(.+)$", re.IGNORECASE)
_UNTIL_PATTERN = re.compile(r"^until(?:\s*:\s*|\s+)(\d{1,2}):(\d{2})(?::(\d{2}))?$", re.IGNORECASE)
_INTERPOLATE_PATTERN = re.compile(r"^interpolate(?:\s*:\s*|\s+)(yes|no|average|linear)$", re.IGNORECASE)
_VALUE_PATTERN = re.compile(r"^-?\d+\.?\d*$")

# Cache for parse_compact results, keyed by IDFObject identity.
# IDFObject.__hash__ uses id(self) so WeakKeyDictionary works correctly.
# Each entry stores (result_tuple, mutation_version) so that stale
# results are discarded when the object is mutated.
_ParseResult = tuple[list[CompactPeriod], Interpolation]
# Each entry also holds the problems the parse found in fields it could not read.
_parse_cache: weakref.WeakKeyDictionary[IDFObject, tuple[_ParseResult, tuple[str, ...], int]] = (
    weakref.WeakKeyDictionary()
)
# compact_problems results, cached the same way: evaluate_compact checks them on every call.
_problems_cache: weakref.WeakKeyDictionary[IDFObject, tuple[tuple[str, ...], int]] = weakref.WeakKeyDictionary()


@dataclass
class _ParseState:
    """Internal state for parsing Schedule:Compact."""

    periods: list[CompactPeriod]
    interpolation: Interpolation
    current_period: CompactPeriod | None
    current_rule: CompactDayRule | None
    field_index: int
    consecutive_none: int
    pending_interpolation: Interpolation = Interpolation.NO
    """An ``Interpolate:`` read before the first ``For:``, applied to the next block."""
    problems: list[str] = field(default_factory=list[str])
    """Fields EnergyPlus would refuse, in field order."""


def _process_through(state: _ParseState, match: re.Match[str]) -> None:
    """Process a Through: keyword."""
    if state.current_period is not None:
        if state.current_rule is not None:
            state.current_period.day_rules.append(state.current_rule)
        state.periods.append(state.current_period)

    end = _through_date(match.group(1).strip())
    if end is None:
        state.problems.append(f"field {state.field_index + 1} {match.group(0)!r} is not a date EnergyPlus reads")
        state.current_period = None
        state.current_rule = None
        return
    state.current_period = CompactPeriod(end_month=end[0], end_day=end[1], day_rules=[])
    state.current_rule = None


def _through_date(text: str) -> tuple[int, int] | None:
    """The ``(month, day)`` a ``Through:`` date names, in any form EnergyPlus reads, or None."""
    if numeric := _NUMERIC_DATE.match(text):
        month, day = int(numeric.group(1)), int(numeric.group(2))
    elif named := _MONTH_DAY.match(text):
        month, day = _month_number(named.group(1)), int(named.group(2))
    elif named := _DAY_MONTH.match(text):
        month, day = _month_number(named.group(2)), int(named.group(1))
    else:
        return None
    try:
        date(2000, month, day)  # EnergyPlus's schedule calendar is a leap year: 2/29 is a date
    except ValueError:
        return None
    return month, day


def _month_number(name: str) -> int:
    """1-12 for a month name or its three-letter abbreviation, 0 for anything else."""
    folded = name.lower()
    for number, full in enumerate(_FULL_MONTHS, start=1):
        if len(folded) >= 3 and full.startswith(folded):
            return number
    return 0


_FULL_MONTHS = (
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
)  # fmt: skip


def _process_for(state: _ParseState, match: re.Match[str]) -> None:
    """Process a For: keyword."""
    if state.current_rule is not None and state.current_period is not None:
        state.current_period.day_rules.append(state.current_rule)

    if state.current_period is None:
        state.problems.append(f"field {state.field_index + 1} 'For: {match.group(1)}' comes before any 'Through:'")
    day_types_str = match.group(1)
    day_types = _parse_day_types(day_types_str)
    state.current_rule = CompactDayRule(
        day_types=day_types,
        time_values=[],
        interpolation=state.pending_interpolation,
        for_text=f"For: {day_types_str}",
    )
    state.pending_interpolation = Interpolation.NO


def _process_until(state: _ParseState, match: re.Match[str], ext_fields: list[str]) -> None:
    """Process an Until: keyword."""
    hour = int(match.group(1))
    minute = int(match.group(2))
    second = int(match.group(3)) if match.group(3) else 0

    if state.current_rule is None:
        state.problems.append(f"field {state.field_index + 1} {match.group(0)!r} comes before any 'For:'")
    until_time = END_OF_DAY if hour == 24 else time(hour, minute, second)

    # Next field should be the value
    state.field_index += 1
    if state.field_index < len(ext_fields) and state.current_rule is not None:
        value_str = ext_fields[state.field_index]
        if value_str:
            schedule_value = float(value_str)
            state.current_rule.time_values.append(TimeValue(until_time=until_time, value=schedule_value))


def _process_field(state: _ParseState, value_str: str, ext_fields: list[str]) -> None:
    """Process a single field value in Schedule:Compact."""
    if match := _THROUGH_PATTERN.match(value_str):
        _process_through(state, match)
    elif match := _FOR_PATTERN.match(value_str):
        _process_for(state, match)
    elif match := _UNTIL_PATTERN.match(value_str):
        _process_until(state, match, ext_fields)
    elif (match := _INTERPOLATE_PATTERN.match(value_str)) and (mode := parse_interpolate_keyword(match.group(1))):
        state.interpolation = mode
        if state.current_rule is not None:
            state.current_rule.interpolation = mode
        else:
            state.pending_interpolation = mode
    else:
        # EnergyPlus stops on a field it expected to be a keyword ("Looking for \"Until\" field").
        state.problems.append(
            f"field {state.field_index + 1} {value_str!r} is not a 'Through:', 'For:', 'Interpolate:' or "
            "'Until: HH:MM' field"
        )
        # The number after a garbled 'Until:' is its value: one problem is reported, not two.
        following = state.field_index + 1
        if following < len(ext_fields) and _VALUE_PATTERN.match(ext_fields[following]):
            state.field_index = following


def _finalize_parse_state(state: _ParseState) -> None:
    """Save the final period and rule from parse state."""
    if state.current_period is not None:
        if state.current_rule is not None:
            state.current_period.day_rules.append(state.current_rule)
        state.periods.append(state.current_period)


def parse_compact(obj: IDFObject) -> tuple[list[CompactPeriod], Interpolation]:
    """Parse a Schedule:Compact object into structured data.

    Uses ``field_order`` to read extensible fields in their stored sequence,
    avoiding any dependency on naming conventions (``field`` vs ``field_1``).

    Results are cached per object identity (the cache uses a WeakKeyDictionary
    so entries are automatically cleaned up when the object is garbage-collected).

    Args:
        obj: The Schedule:Compact object.

    Returns:
        Tuple of (list of CompactPeriod, the last ``Interpolate:`` mode read). Each
        CompactDayRule carries its own block's mode, which is what evaluation uses.

    Raises:
        ValueError: If the schedule syntax is invalid.
    """
    return _parse(obj)[0]


def _parse(obj: IDFObject) -> tuple[_ParseResult, tuple[str, ...]]:
    """[parse_compact][idfkit.schedules.compact.parse_compact], with the problems of fields it could not read."""
    cached = _parse_cache.get(obj)
    if cached is not None:
        result, problems, version = cached
        if version == obj.mutation_version:
            return result, problems

    # Schedule:Compact stores its DSL fields canonically: a list of
    # ``{"field": <token>}`` dicts under the ``data`` wrapper.
    ext_fields: list[str] = []
    items_raw: Any = obj.data.get("data") or []
    if not isinstance(items_raw, list):
        items_raw = []
    for item in cast("list[dict[str, Any]]", items_raw):
        raw = item.get("field")
        ext_fields.append(str(raw).strip() if raw is not None else "")

    state = _ParseState(
        periods=[],
        interpolation=Interpolation.NO,
        current_period=None,
        current_rule=None,
        field_index=0,
        consecutive_none=0,
    )

    while state.field_index < len(ext_fields):
        value_str = ext_fields[state.field_index]

        if not value_str:
            state.consecutive_none += 1
            if state.consecutive_none >= 3:
                break
            state.field_index += 1
            continue

        state.consecutive_none = 0
        _process_field(state, value_str, ext_fields)
        state.field_index += 1

    _finalize_parse_state(state)
    result: _ParseResult = (state.periods, state.interpolation)
    problems = tuple(state.problems)
    _parse_cache[obj] = (result, problems, obj.mutation_version)
    return result, problems


def compact_problems(obj: IDFObject) -> list[str]:
    """List the ways a Schedule:Compact is malformed that EnergyPlus treats as fatal.

    EnergyPlus terminates on a schedule whose last ``Through:`` is not ``12/31`` ("has missing days
    in its schedule pointers"), on a ``For:`` block whose last ``Until:`` is not ``24:00``
    ("incomplete day detected"), on a ``For:`` field naming no day type or a day type an earlier
    ``For:`` of the same ``Through:`` already has (``Weekdays`` then ``Monday``), and on a field
    that is not the keyword it expects (``Unitl: 18:00``, ``Until: 8``). An evaluator that
    quietly skipped such fields, or reused the last period or value for uncovered time, would show
    values for a model that cannot run.

    ``For:`` fields are matched as EnergyPlus matches them, by keyword substring: ``Weekday``,
    ``Weekend`` and ``AllOtherDay`` are read. Day types a schedule leaves out (``For: Weekdays``
    alone) are not listed: EnergyPlus only warns about them and gives them 0.0, and evaluation
    does the same with a ``UserWarning``.

    Args:
        obj: The Schedule:Compact object.

    Returns:
        One message per problem, in field order; empty when the schedule covers the year.

    Examples:
        >>> from idfkit import new_document
        >>> doc = new_document()
        >>> heat = doc.add("Schedule:Compact", "Heat", data=[
        ...     {"field": "Through: 6/30"}, {"field": "For: AllDays"},
        ...     {"field": "Until: 12:00"}, {"field": "20"}])
        >>> for problem in compact_problems(heat):
        ...     print(problem)
        the last 'Through:' is 6/30, not 12/31, so the rest of the year has no values
        'Through: 6/30' block 1 ('For:' AllDays) ends at 'Until: 12:00', not 'Until: 24:00', so the rest of the day has no value
    """
    return list(_cached_problems(obj))


def _cached_problems(obj: IDFObject) -> tuple[str, ...]:
    """[compact_problems][idfkit.schedules.compact.compact_problems], cached until *obj* is mutated."""
    cached = _problems_cache.get(obj)
    if cached is not None and cached[1] == obj.mutation_version:
        return cached[0]
    problems = tuple(_find_compact_problems(obj))
    _problems_cache[obj] = (problems, obj.mutation_version)
    return problems


def _find_compact_problems(obj: IDFObject) -> list[str]:
    """Uncached body of [compact_problems][idfkit.schedules.compact.compact_problems]."""
    (periods, _), field_problems = _parse(obj)
    if not periods:
        return [*field_problems, "it has no 'Through:' field, so no day of the year has values"]

    problems: list[str] = list(field_problems)
    # EnergyPlus reads a 'Through:' after the one that reaches 12/31 without complaint, so the year
    # is covered when any period reaches it, not only the last.
    if all((p.end_month, p.end_day) != (12, 31) for p in periods):
        last = periods[-1]
        problems.append(
            f"the last 'Through:' is {last.end_month}/{last.end_day}, not 12/31, so the rest of the year has no values"
        )
    for period in periods:
        through = f"'Through: {period.end_month}/{period.end_day}'"
        if not period.day_rules:
            problems.append(f"{through} has no 'For:' field, so its days have no values")
        assignment = assign_day_types(rule.day_types for rule in period.day_rules)
        for index in assignment.empty:
            text = period.day_rules[index].for_text
            problems.append(f"{through} block {index + 1} {text!r} names no day type EnergyPlus knows")
        for index, days in assignment.duplicates:
            text = period.day_rules[index].for_text
            problems.append(
                f"{through} block {index + 1} {text!r} assigns {', '.join(days)}, which an earlier 'For:' "
                "already has (a duplicate assignment)"
            )
        for index, rule in enumerate(period.day_rules, start=1):
            days = " ".join(sorted(rule.day_types)) or "?"
            block = f"{through} block {index} ('For:' {days})"
            if not rule.time_values:
                problems.append(f"{block} has no 'Until:' value, so its days have no values")
                continue
            end = rule.time_values[-1].until_time
            if end != END_OF_DAY:
                problems.append(
                    f"{block} ends at 'Until: {end.hour:02d}:{end.minute:02d}', not 'Until: 24:00', "
                    "so the rest of the day has no value"
                )
    return problems


def _parse_day_types(day_types_str: str) -> set[str]:
    """Parse the day types of a ``For:`` field, as EnergyPlus does.

    EnergyPlus looks for each day-type keyword in the field as a case-insensitive substring, so
    ``Weekday``, ``Weekend``, ``AllOtherDay`` and ``WEEKDAYS,Holiday`` are read, and text that
    contains no keyword is ignored.

    Args:
        day_types_str: The day types string.

    Returns:
        Set of normalized day type strings.
    """
    return parse_for_day_types(day_types_str)


def evaluate_compact(
    obj: IDFObject,
    dt: datetime,
    day_type: DayType = DayType.NORMAL,
    holidays: set[date] | None = None,
    custom_day_1: set[date] | None = None,
    custom_day_2: set[date] | None = None,
    interval_minutes: float = 0.0,
) -> float:
    """Evaluate a Schedule:Compact at a specific datetime.

    Args:
        obj: The Schedule:Compact object.
        dt: The datetime to evaluate.
        day_type: Override day type.
        holidays: Set of holiday dates.
        custom_day_1: Set of CustomDay1 dates.
        custom_day_2: Set of CustomDay2 dates.
        interval_minutes: Length of the timestep starting at ``dt``; the value is then EnergyPlus's
            for that timestep. 0 (the default) gives the value of the minute containing ``dt``.

    Returns:
        The schedule value.

    Raises:
        ValueError: If the schedule does not cover the whole year through ``12/31`` or a day
            through ``24:00`` (see [compact_problems][idfkit.schedules.compact.compact_problems]),
            which EnergyPlus refuses as fatal. ``evaluate()`` raises it as
            ``MalformedScheduleError``.
    """
    periods = _checked_periods(obj)
    rule = _rule_for_date(periods, dt.date(), day_type, holidays or set(), custom_day_1 or set(), custom_day_2 or set())
    if rule is None:
        _warn_unassigned(obj, periods, dt.date(), day_type, holidays, custom_day_1, custom_day_2)
        return 0.0

    # Evaluate the time-value pairs
    return evaluate_time_values(rule.time_values, dt.time(), rule.interpolation, interval_minutes)


def evaluate_compact_range(
    obj: IDFObject,
    start: date,
    end: date,
    minutes_per_step: int,
    day_type: DayType = DayType.NORMAL,
    holidays: set[date] | None = None,
    custom_day_1: set[date] | None = None,
    custom_day_2: set[date] | None = None,
) -> list[float]:
    """Evaluate a Schedule:Compact at every timestep of the days from *start* through *end*.

    Gives the same values as calling [evaluate_compact][idfkit.schedules.compact.evaluate_compact]
    with ``interval_minutes=minutes_per_step`` at each timestep, from 00:00 of *start* to the last
    timestep of *end*, but parses and checks the schedule once, finds the day rule once per date,
    and evaluates each day rule's timesteps once. A day's timestep values depend only on its rule
    (its ``Until:`` pairs and its interpolation mode) and the timestep length: neither ``Average``
    nor ``Linear`` reads a neighbouring day.

    Args:
        obj: The Schedule:Compact object.
        start: First date evaluated.
        end: Last date evaluated (inclusive).
        minutes_per_step: Timestep length in minutes; it must divide the hour.
        day_type: Override day type.
        holidays: Set of holiday dates.
        custom_day_1: Set of CustomDay1 dates.
        custom_day_2: Set of CustomDay2 dates.

    Returns:
        ``1440 // minutes_per_step`` values per date, in order; empty when *end* is before *start*.

    Raises:
        ValueError: If *minutes_per_step* does not divide the hour, or as
            [evaluate_compact][idfkit.schedules.compact.evaluate_compact] does.
    """
    if minutes_per_step <= 0 or 60 % minutes_per_step:
        msg = f"minutes_per_step must divide the hour, got {minutes_per_step}"
        raise ValueError(msg)
    result: list[float] = []
    if end < start:
        return result
    periods = _checked_periods(obj)
    holidays = holidays or set()
    custom_day_1 = custom_day_1 or set()
    custom_day_2 = custom_day_2 or set()
    starts = [time(minute // 60, minute % 60) for minute in range(0, MINUTES_PER_DAY, minutes_per_step)]
    zeros = [0.0] * len(starts)
    # The timestep values of each day rule, keyed by the rule's identity: the rules live in the
    # parse cache, so an id stays unique for the whole call.
    day_values: dict[int, list[float]] = {}
    one_day = timedelta(days=1)
    warned = False
    d = start
    while d <= end:
        rule = _rule_for_date(periods, d, day_type, holidays, custom_day_1, custom_day_2)
        if rule is None:
            if not warned:
                _warn_unassigned(obj, periods, d, day_type, holidays, custom_day_1, custom_day_2)
                warned = True
            result.extend(zeros)
        else:
            values = day_values.get(id(rule))
            if values is None:
                values = day_values[id(rule)] = [
                    evaluate_time_values(rule.time_values, t, rule.interpolation, minutes_per_step) for t in starts
                ]
            result.extend(values)
        d += one_day
    return result


def _warn_unassigned(
    obj: IDFObject,
    periods: list[CompactPeriod],
    d: date,
    day_type: DayType,
    holidays: set[date] | None,
    custom_day_1: set[date] | None,
    custom_day_2: set[date] | None,
) -> None:
    """Warn that *d*'s day type has no ``For:`` in its period, so its value is 0.0."""
    period = _find_period_for_date(periods, d)
    if period is None:
        return
    applicable = get_applicable_day_types(d, day_type, holidays or set(), custom_day_1 or set(), custom_day_2 or set())
    missing = assign_day_types(rule.day_types for rule in period.day_rules).missing
    where = f"Schedule:Compact {obj.name!r} 'Through: {period.end_month}/{period.end_day}'"
    warnings.warn(
        unclaimed_message(where, specific_day_type(applicable) or "this day", missing), UserWarning, stacklevel=3
    )


def _checked_periods(obj: IDFObject) -> list[CompactPeriod]:
    """Parse *obj*, raising ``ValueError`` if EnergyPlus would refuse it."""
    periods, _ = parse_compact(obj)
    problems = _cached_problems(obj)
    if problems:
        msg = f"schedule {obj.name!r} would stop EnergyPlus: " + "; ".join(problems)
        raise ValueError(msg)
    return periods


def _rule_for_date(
    periods: list[CompactPeriod],
    d: date,
    day_type: DayType,
    holidays: set[date],
    custom_day_1: set[date],
    custom_day_2: set[date],
) -> CompactDayRule | None:
    """Return the day rule that applies on *d*, or None if no period or rule covers it."""
    period = _find_period_for_date(periods, d)
    if period is None:
        return None
    applicable_types = get_applicable_day_types(d, day_type, holidays, custom_day_1, custom_day_2)
    return _find_matching_rule(period.day_rules, applicable_types)


def _find_period_for_date(periods: list[CompactPeriod], d: date) -> CompactPeriod | None:
    """Find the period containing a date.

    Periods are sequential and cover the entire year. Each period's end date
    is its boundary, and the next period starts the following day.

    Args:
        periods: List of periods in order.
        d: The date to find.

    Returns:
        The period containing the date, or None.
    """
    for period in periods:
        if (d.month, d.day) <= (period.end_month, period.end_day):
            return period

    # If date is past all periods, use the last period (wrap around to next year)
    return periods[-1] if periods else None


def _find_matching_rule(rules: list[CompactDayRule], applicable_types: set[str]) -> CompactDayRule | None:
    """Find the rule EnergyPlus gives the date's day type.

    The ``For:`` fields of a period are assigned day types as EnergyPlus assigns them (see
    [assign_day_types][idfkit.schedules.day_types.assign_day_types]): ``AllOtherDays`` claims what
    earlier fields left, and a day type assigned twice (which EnergyPlus refuses) goes to the later field.

    Args:
        rules: List of day rules.
        applicable_types: Set of applicable day type strings.

    Returns:
        The rule assigned the date's day type, or None if no ``For:`` assigns it (EnergyPlus gives it 0.0).
    """
    index = assign_day_types(rule.day_types for rule in rules).field_for_day_type(specific_day_type(applicable_types))
    return None if index is None else rules[index]
