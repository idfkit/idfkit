"""Holiday and special day extraction from IDF documents.

Parses RunPeriodControl:SpecialDays objects to determine which dates
are holidays, custom days, or other special day types.
"""

from __future__ import annotations

import calendar
import re
import warnings
from datetime import date, timedelta
from typing import TYPE_CHECKING

from idfkit.schedules.types import SpecialDay

if TYPE_CHECKING:
    from idfkit.document import AnyIDFDocument

__all__ = [
    "extract_special_days",
    "get_daylight_saving_days",
    "get_holidays",
    "get_special_day_types",
    "get_special_days_by_type",
]

#: The ``Special Day Type`` values EnergyPlus accepts, keyed by their lower-case spelling.
_SPECIAL_DAY_TYPES = {
    kind.lower(): kind for kind in ("Holiday", "CustomDay1", "CustomDay2", "SummerDesignDay", "WinterDesignDay")
}

# Month name to number mapping (case-insensitive)
_MONTH_NAMES = {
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
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}

# Ordinal patterns for "nth weekday" specifications
_ORDINAL_PATTERN = re.compile(r"(\d+)(st|nd|rd|th)", re.IGNORECASE)

# Weekday name to number (Monday=0)
_WEEKDAY_NAMES = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
    "mon": 0,
    "tue": 1,
    "wed": 2,
    "thu": 3,
    "fri": 4,
    "sat": 5,
    "sun": 6,
}


def _parse_date_spec(spec: str, year: int) -> date:
    """Parse an EnergyPlus date specification.

    Supported formats:
    - "January 1" or "1 January" - specific date
    - "1/1" or "1-1" - month/day numeric
    - "3rd Monday in January" - nth weekday in month
    - "Last Monday in May" - last weekday in month

    A weekday rule is resolved as EnergyPlus 24.1.0 resolves it: in a leap year, as if the year had no
    Feb 29 (on a common year starting on the same weekday), so that from March on the date is a day
    later than the calendar's ("Last Monday in May" 2024 is May 28). Measured on a 2024 run.

    Args:
        spec: Date specification string.
        year: Year to use for the date.

    Returns:
        The parsed date.

    Raises:
        ValueError: If the date specification cannot be parsed.
    """
    spec = spec.strip()

    # Try numeric format: "1/1" or "1-1" (month/day)
    numeric_match = re.match(r"^(\d{1,2})[/-](\d{1,2})$", spec)
    if numeric_match:
        month = int(numeric_match.group(1))
        day = int(numeric_match.group(2))
        return date(year, month, day)

    # Try "Month Day" or "Day Month" format
    parts = spec.split()
    if len(parts) >= 2:
        # Check for "January 1" format
        month_name = parts[0].lower()
        if month_name in _MONTH_NAMES:
            day = int(re.sub(r"\D", "", parts[1]))  # Remove non-digits
            return date(year, _MONTH_NAMES[month_name], day)

        # Check for "1 January" format
        if parts[0].isdigit():
            day = int(parts[0])
            month_name = parts[1].lower()
            if month_name in _MONTH_NAMES:
                return date(year, _MONTH_NAMES[month_name], day)

    # Weekday rules: EnergyPlus resolves them on a common year that starts on the same weekday.
    rule_year = _common_year_like(year)

    # Try "nth weekday in Month" format
    nth_match = re.match(
        r"^(\d+)(?:st|nd|rd|th)?\s+(\w+)\s+in\s+(\w+)$",
        spec,
        re.IGNORECASE,
    )
    if nth_match:
        n = int(nth_match.group(1))
        weekday_name = nth_match.group(2).lower()
        month_name = nth_match.group(3).lower()

        if weekday_name in _WEEKDAY_NAMES and month_name in _MONTH_NAMES:
            weekday = _WEEKDAY_NAMES[weekday_name]
            month = _MONTH_NAMES[month_name]
            found = _nth_weekday_of_month(rule_year, month, weekday, n)
            return date(year, found.month, found.day)

    # Try "Last weekday in Month" format
    last_match = re.match(
        r"^last\s+(\w+)\s+in\s+(\w+)$",
        spec,
        re.IGNORECASE,
    )
    if last_match:
        weekday_name = last_match.group(1).lower()
        month_name = last_match.group(2).lower()

        if weekday_name in _WEEKDAY_NAMES and month_name in _MONTH_NAMES:
            weekday = _WEEKDAY_NAMES[weekday_name]
            month = _MONTH_NAMES[month_name]
            found = _last_weekday_of_month(rule_year, month, weekday)
            return date(year, found.month, found.day)

    msg = f"Cannot parse date specification: {spec!r}"
    raise ValueError(msg)


def _common_year_like(year: int) -> int:
    """*year*, or for a leap year a common year whose Jan 1 falls on the same weekday."""
    if not calendar.isleap(year):
        return year
    weekday = date(year, 1, 1).weekday()
    return next(y for y in range(year + 1, year + 12) if not calendar.isleap(y) and date(y, 1, 1).weekday() == weekday)


def _nth_weekday_of_month(year: int, month: int, weekday: int, n: int) -> date:
    """Get the nth occurrence of a weekday in a month.

    Args:
        year: Year.
        month: Month (1-12).
        weekday: Weekday (Monday=0, Sunday=6).
        n: Which occurrence (1=first, 2=second, etc.).

    Returns:
        The date of the nth occurrence.

    Raises:
        ValueError: If there is no nth occurrence in the month.
    """
    # Find first occurrence of the weekday
    first_day = date(year, month, 1)
    days_until_weekday = (weekday - first_day.weekday()) % 7
    first_occurrence = first_day + timedelta(days=days_until_weekday)

    # Add weeks to get nth occurrence
    result = first_occurrence + timedelta(weeks=n - 1)

    if result.month != month:
        msg = f"No {n}th occurrence of weekday {weekday} in {year}-{month:02d}"
        raise ValueError(msg)

    return result


def _last_weekday_of_month(year: int, month: int, weekday: int) -> date:
    """Get the last occurrence of a weekday in a month.

    Args:
        year: Year.
        month: Month (1-12).
        weekday: Weekday (Monday=0, Sunday=6).

    Returns:
        The date of the last occurrence.
    """
    # Get the last day of the month
    last_day = date(year, month, calendar.monthrange(year, month)[1])

    # Find the last occurrence of the weekday
    days_back = (last_day.weekday() - weekday) % 7
    return last_day - timedelta(days=days_back)


def extract_special_days(doc: AnyIDFDocument, year: int) -> list[SpecialDay]:
    """Parse all RunPeriodControl:SpecialDays objects from a document.

    Args:
        doc: The IDF document to extract special days from.
        year: Year to use for date calculations.

    Returns:
        List of SpecialDay objects representing all special days.
    """
    special_days: list[SpecialDay] = []

    # Get the collection - returns empty collection if type doesn't exist
    collection = doc["RunPeriodControl:SpecialDays"]
    if len(collection) == 0:
        return special_days

    for obj in collection:
        name = obj.name or ""

        # Get start date specification
        start_spec = obj.get("Start Date")
        if not start_spec:
            continue

        try:
            start_date = _parse_date_spec(str(start_spec), year)
        except ValueError:
            warnings.warn(
                f"Skipping RunPeriodControl:SpecialDays {name!r}: cannot parse date {str(start_spec)!r}",
                stacklevel=2,
            )
            continue

        # Get duration (default is 1 day)
        duration_field = obj.get("Duration")
        duration = int(duration_field) if duration_field else 1

        # Get day type (default is Holiday)
        day_type = obj.get("Special Day Type")
        if not day_type:
            day_type = "Holiday"

        special_days.append(
            SpecialDay(
                name=name,
                start_date=start_date,
                duration=duration,
                day_type=str(day_type),
            )
        )

    return special_days


def get_special_day_types(doc: AnyIDFDocument, year: int) -> dict[date, str]:
    """The special day type of each date the document's ``RunPeriodControl:SpecialDays`` cover in *year*.

    As in EnergyPlus, a later definition overwrites the dates an earlier one gave (EnergyPlus warns "Special
    Day definition ... is overwriting previously entered special day period"), and the day type is read
    without regard to case (``holiday`` is a Holiday).

    Args:
        doc: The IDF document.
        year: Year to get the dates for.

    Returns:
        ``{date: day type}``, the day type spelled ``Holiday``, ``CustomDay1``, ``CustomDay2``,
        ``SummerDesignDay`` or ``WinterDesignDay``. A day type EnergyPlus does not know is left out.
    """
    types: dict[date, str] = {}
    for sd in extract_special_days(doc, year):
        kind = _SPECIAL_DAY_TYPES.get(sd.day_type.strip().lower())
        if kind is None:
            continue
        for i in range(sd.duration):
            types[sd.start_date + timedelta(days=i)] = kind
    return types


def get_holidays(doc: AnyIDFDocument, year: int) -> set[date]:
    """Get all dates marked as Holiday for a given year.

    Args:
        doc: The IDF document.
        year: Year to get holidays for.

    Returns:
        Set of dates that are holidays, after later special days overwrite earlier ones (see
        [get_special_day_types][idfkit.schedules.holidays.get_special_day_types]).
    """
    return get_special_days_by_type(doc, year, "Holiday")


def get_special_days_by_type(doc: AnyIDFDocument, year: int, day_type: str) -> set[date]:
    """Get all dates of a specific day type.

    Args:
        doc: The IDF document.
        year: Year to get dates for.
        day_type: The day type to filter by ("Holiday", "CustomDay1", "CustomDay2", "SummerDesignDay",
            "WinterDesignDay"), in any case.

    Returns:
        Set of dates matching the day type, after later special days overwrite earlier ones (see
        [get_special_day_types][idfkit.schedules.holidays.get_special_day_types]).
    """
    wanted = _SPECIAL_DAY_TYPES.get(day_type.strip().lower(), day_type)
    return {d for d, kind in get_special_day_types(doc, year).items() if kind == wanted}


def get_daylight_saving_days(doc: AnyIDFDocument, year: int) -> set[date]:
    """Get the dates a ``RunPeriodControl:DaylightSavingTime`` object puts in daylight saving time.

    EnergyPlus applies daylight saving time to whole days, from the start date through the end date;
    a start after the end (a southern-hemisphere period) wraps across the new year. During those days
    it reads schedules one hour ahead of standard time.

    Args:
        doc: The IDF document.
        year: Year to get the dates for.

    Returns:
        The dates in daylight saving time; empty when the document has no such object, or when its
        dates cannot be parsed (with a warning).
    """
    collection = doc["RunPeriodControl:DaylightSavingTime"]
    if len(collection) == 0:
        return set()
    obj = next(iter(collection))
    start_spec, end_spec = obj.get("Start Date"), obj.get("End Date")
    try:
        start = _parse_date_spec(str(start_spec or ""), year)
        end = _parse_date_spec(str(end_spec or ""), year)
    except ValueError:
        warnings.warn(
            f"Ignoring RunPeriodControl:DaylightSavingTime: cannot parse its dates {start_spec!r} and {end_spec!r}; "
            "schedule values are given in standard time without the daylight saving shift",
            UserWarning,
            stacklevel=2,
        )
        return set()
    days: set[date] = set()
    # A start after the end is a southern-hemisphere period, which wraps across the new year.
    spans = [(start, end)] if start <= end else [(date(year, 1, 1), end), (start, date(year, 12, 31))]
    for first, last in spans:
        d = first
        while d <= last:
            days.add(d)
            d += timedelta(days=1)
    return days
