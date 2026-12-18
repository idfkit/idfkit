"""Tests for schedules.holidays module."""

from __future__ import annotations

import warnings
from datetime import date
from typing import Literal
from unittest.mock import MagicMock

import pytest

from idfkit import IDFDocument, new_document
from idfkit.schedules.holidays import (
    _last_weekday_of_month,
    _nth_weekday_of_month,
    _parse_date_spec,
    extract_special_days,
    get_daylight_saving_days,
    get_holidays,
    get_special_day_types,
    get_special_days_by_type,
)


class TestParseDateSpec:
    """Tests for _parse_date_spec function."""

    def test_numeric_slash(self) -> None:
        """Test numeric format with slash."""
        assert _parse_date_spec("1/1", 2024) == date(2024, 1, 1)
        assert _parse_date_spec("12/25", 2024) == date(2024, 12, 25)

    def test_numeric_dash(self) -> None:
        """Test numeric format with dash."""
        assert _parse_date_spec("1-1", 2024) == date(2024, 1, 1)
        assert _parse_date_spec("12-25", 2024) == date(2024, 12, 25)

    def test_month_day(self) -> None:
        """Test Month Day format."""
        assert _parse_date_spec("January 1", 2024) == date(2024, 1, 1)
        assert _parse_date_spec("December 25", 2024) == date(2024, 12, 25)

    def test_day_month(self) -> None:
        """Test Day Month format."""
        assert _parse_date_spec("1 January", 2024) == date(2024, 1, 1)
        assert _parse_date_spec("25 December", 2024) == date(2024, 12, 25)

    def test_month_abbreviation(self) -> None:
        """Test abbreviated month names."""
        assert _parse_date_spec("Jan 1", 2024) == date(2024, 1, 1)
        assert _parse_date_spec("Dec 25", 2024) == date(2024, 12, 25)

    def test_nth_weekday(self) -> None:
        """Test nth weekday in month format."""
        # 4th Thursday in November 2023 = November 23
        assert _parse_date_spec("4th Thursday in November", 2023) == date(2023, 11, 23)
        # 3rd Monday in January 2024 = January 15 (MLK Day)
        assert _parse_date_spec("3rd Monday in January", 2024) == date(2024, 1, 15)

    def test_last_weekday(self) -> None:
        """Test last weekday in month format."""
        # Last Monday in May 2023 = May 29 (Memorial Day)
        assert _parse_date_spec("Last Monday in May", 2023) == date(2023, 5, 29)

    @pytest.mark.parametrize(
        ("spec", "expected"),
        [
            ("1st Monday in February", date(2024, 2, 5)),
            ("1st Friday in March", date(2024, 3, 2)),
            ("Last Monday in May", date(2024, 5, 28)),
            ("4th Thursday in November", date(2024, 11, 22)),
            ("1st Sunday in April", date(2024, 4, 1)),
            ("Last Sunday in September", date(2024, 9, 30)),
        ],
    )
    def test_leap_year_rules_after_february_as_energyplus_reads_them(self, spec: str, expected: date) -> None:
        """EnergyPlus 24.1.0 finds a weekday rule's date as if a leap year had no Feb 29.

        Measured on a 2024 run with a Feb 29 in its weather: "Last Monday in May" was a holiday on Tuesday
        May 28, "1st Sunday in April" ended daylight saving time on Monday Apr 1. Before March the dates
        are the calendar's.
        """
        assert _parse_date_spec(spec, 2024) == expected

    def test_invalid(self) -> None:
        """Test invalid format."""
        with pytest.raises(ValueError, match="Cannot parse date"):
            _parse_date_spec("invalid date", 2024)


class TestNthWeekdayOfMonth:
    """Tests for _nth_weekday_of_month function."""

    def test_first_monday(self) -> None:
        """Test first Monday of month."""
        # First Monday of January 2024 = January 1
        assert _nth_weekday_of_month(2024, 1, 0, 1) == date(2024, 1, 1)

    def test_second_tuesday(self) -> None:
        """Test second Tuesday of month."""
        # Second Tuesday of January 2024 = January 9
        assert _nth_weekday_of_month(2024, 1, 1, 2) == date(2024, 1, 9)

    def test_fourth_thursday(self) -> None:
        """Test fourth Thursday of month."""
        # Fourth Thursday of November 2024 = November 28
        assert _nth_weekday_of_month(2024, 11, 3, 4) == date(2024, 11, 28)

    def test_invalid_fifth(self) -> None:
        """Test invalid fifth occurrence."""
        with pytest.raises(ValueError, match="No 5th occurrence"):
            _nth_weekday_of_month(2024, 2, 0, 5)  # No 5th Monday in Feb 2024


class TestLastWeekdayOfMonth:
    """Tests for _last_weekday_of_month function."""

    def test_last_monday(self) -> None:
        """Test last Monday of month."""
        # Last Monday of May 2024 = May 27
        assert _last_weekday_of_month(2024, 5, 0) == date(2024, 5, 27)

    def test_last_friday(self) -> None:
        """Test last Friday of month."""
        # Last Friday of December 2024 = December 27
        assert _last_weekday_of_month(2024, 12, 4) == date(2024, 12, 27)


class TestExtractSpecialDays:
    """Tests for extract_special_days function."""

    def test_empty_document(self) -> None:
        """Test document with no special days."""
        doc = MagicMock()
        # Empty collection (IDFDocument[] returns empty IDFCollection)
        empty_collection = MagicMock()
        empty_collection.__iter__ = lambda self: iter([])
        empty_collection.__len__ = lambda self: 0
        doc.__getitem__.return_value = empty_collection

        result = extract_special_days(doc, 2024)
        assert result == []

    def test_simple_holiday(self) -> None:
        """Test extracting a simple holiday."""
        doc = MagicMock()

        # Mock a single holiday
        holiday_obj = MagicMock()
        holiday_obj.name = "Christmas"
        holiday_obj.get.side_effect = lambda f: {
            "Start Date": "December 25",
            "Duration": 1,
            "Special Day Type": "Holiday",
        }.get(f)

        holiday_list = [holiday_obj]
        collection = MagicMock()
        collection.__iter__ = lambda self: iter(holiday_list)
        collection.__len__ = lambda self: len(holiday_list)
        doc.__getitem__.return_value = collection

        result = extract_special_days(doc, 2024)
        assert len(result) == 1
        assert result[0].name == "Christmas"
        assert result[0].start_date == date(2024, 12, 25)
        assert result[0].duration == 1
        assert result[0].day_type == "Holiday"

    def test_multi_day_holiday(self) -> None:
        """Test extracting a multi-day holiday."""
        doc = MagicMock()

        holiday_obj = MagicMock()
        holiday_obj.name = "Christmas Break"
        holiday_obj.get.side_effect = lambda f: {
            "Start Date": "12/24",
            "Duration": 3,
            "Special Day Type": "Holiday",
        }.get(f)

        holiday_list = [holiday_obj]
        collection = MagicMock()
        collection.__iter__ = lambda self: iter(holiday_list)
        collection.__len__ = lambda self: len(holiday_list)
        doc.__getitem__.return_value = collection

        result = extract_special_days(doc, 2024)
        assert len(result) == 1
        assert result[0].duration == 3


class TestGetHolidays:
    """Tests for get_holidays function."""

    def test_single_day_holiday(self) -> None:
        """Test getting single-day holidays."""
        doc = MagicMock()

        holiday_obj = MagicMock()
        holiday_obj.name = "Christmas"
        holiday_obj.get.side_effect = lambda f: {
            "Start Date": "December 25",
            "Duration": 1,
            "Special Day Type": "Holiday",
        }.get(f)

        holiday_list = [holiday_obj]
        collection = MagicMock()
        collection.__iter__ = lambda self: iter(holiday_list)
        collection.__len__ = lambda self: len(holiday_list)
        doc.__getitem__.return_value = collection

        holidays = get_holidays(doc, 2024)
        assert date(2024, 12, 25) in holidays
        assert len(holidays) == 1

    def test_multi_day_holiday(self) -> None:
        """Test getting multi-day holidays."""
        doc = MagicMock()

        holiday_obj = MagicMock()
        holiday_obj.name = "Break"
        holiday_obj.get.side_effect = lambda f: {
            "Start Date": "12/24",
            "Duration": 3,
            "Special Day Type": "Holiday",
        }.get(f)

        holiday_list = [holiday_obj]
        collection = MagicMock()
        collection.__iter__ = lambda self: iter(holiday_list)
        collection.__len__ = lambda self: len(holiday_list)
        doc.__getitem__.return_value = collection

        holidays = get_holidays(doc, 2024)
        assert date(2024, 12, 24) in holidays
        assert date(2024, 12, 25) in holidays
        assert date(2024, 12, 26) in holidays
        assert len(holidays) == 3


class TestGetSpecialDaysByType:
    """Tests for get_special_days_by_type function."""

    def test_filter_by_type(self) -> None:
        """Test filtering special days by type."""
        doc = MagicMock()

        holiday_obj = MagicMock()
        holiday_obj.name = "Christmas"
        holiday_obj.get.side_effect = lambda f: {
            "Start Date": "12/25",
            "Duration": 1,
            "Special Day Type": "Holiday",
        }.get(f)

        custom_obj = MagicMock()
        custom_obj.name = "Company Day"
        custom_obj.get.side_effect = lambda f: {
            "Start Date": "6/15",
            "Duration": 1,
            "Special Day Type": "CustomDay1",
        }.get(f)

        obj_list = [holiday_obj, custom_obj]
        collection = MagicMock()
        collection.__iter__ = lambda self: iter(obj_list)
        collection.__len__ = lambda self: len(obj_list)
        doc.__getitem__.return_value = collection

        holidays = get_special_days_by_type(doc, 2024, "Holiday")
        assert date(2024, 12, 25) in holidays
        assert date(2024, 6, 15) not in holidays

        custom = get_special_days_by_type(doc, 2024, "CustomDay1")
        assert date(2024, 6, 15) in custom
        assert date(2024, 12, 25) not in custom


class TestMalformedDateWarning:
    """Tests for warning on malformed date specs."""

    def test_malformed_date_spec_triggers_warning(self) -> None:
        """Test that a malformed date spec produces a warning, not silent skip."""
        doc = MagicMock()

        holiday_obj = MagicMock()
        holiday_obj.name = "Bad Holiday"
        holiday_obj.get.side_effect = lambda f: {
            "Start Date": "totally invalid date",
            "Duration": 1,
            "Special Day Type": "Holiday",
        }.get(f)

        holiday_list = [holiday_obj]
        collection = MagicMock()
        collection.__iter__ = lambda self: iter(holiday_list)
        collection.__len__ = lambda self: len(holiday_list)
        doc.__getitem__.return_value = collection

        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            result = extract_special_days(doc, 2024)
            assert len(result) == 0  # Malformed entry skipped
            assert len(w) == 1
            assert "cannot parse date" in str(w[0].message).lower()


class TestParseDateSpecEdgeCases:
    """Tests for edge cases in _parse_date_spec (lines 99->114, 110->114, 124->130, 139->144)."""

    def test_single_word_falls_to_nth_pattern(self) -> None:
        """A single word with no spaces falls through to nth/last match then raises."""
        with pytest.raises(ValueError, match="Cannot parse date"):
            _parse_date_spec("NotADate", 2024)

    def test_two_parts_non_month_non_digit(self) -> None:
        """Two words where first is not a month name and not a digit falls through."""
        with pytest.raises(ValueError, match="Cannot parse date"):
            _parse_date_spec("foo bar", 2024)

    def test_nth_pattern_with_unrecognized_weekday(self) -> None:
        """nth pattern that matches regex but has unknown weekday falls through (line 124->130)."""
        with pytest.raises(ValueError, match="Cannot parse date"):
            _parse_date_spec("3rd NotADay in January", 2024)

    def test_nth_pattern_with_unrecognized_month(self) -> None:
        """nth pattern that matches regex but has unknown month falls through (line 124->130)."""
        with pytest.raises(ValueError, match="Cannot parse date"):
            _parse_date_spec("3rd Monday in NotAMonth", 2024)

    def test_last_pattern_with_unrecognized_weekday(self) -> None:
        """Last pattern that matches regex but has unknown weekday falls through (line 139->144)."""
        with pytest.raises(ValueError, match="Cannot parse date"):
            _parse_date_spec("Last NotADay in January", 2024)

    def test_last_pattern_with_unrecognized_month(self) -> None:
        """Last pattern that matches regex but has unknown month falls through (line 139->144)."""
        with pytest.raises(ValueError, match="Cannot parse date"):
            _parse_date_spec("Last Monday in NotAMonth", 2024)

    def test_two_parts_digit_then_unrecognized_month(self) -> None:
        """'1 NotAMonth' falls through the Day Month branch (line 110->114)."""
        with pytest.raises(ValueError, match="Cannot parse date"):
            _parse_date_spec("1 NotAMonth", 2024)


class TestExtractSpecialDaysEdgeCases:
    """Tests for edge cases in extract_special_days (lines 220, 238)."""

    def test_missing_start_date_skips(self) -> None:
        """An entry with no Start Date field is skipped (line 220)."""
        doc = MagicMock()

        obj = MagicMock()
        obj.name = "NoDate"
        obj.get.side_effect = lambda f: {
            "Start Date": None,  # Missing
            "Duration": 1,
            "Special Day Type": "Holiday",
        }.get(f)

        collection = MagicMock()
        collection.__iter__ = lambda self: iter([obj])
        collection.__len__ = lambda self: 1
        doc.__getitem__.return_value = collection

        result = extract_special_days(doc, 2024)
        assert result == []

    def test_missing_duration_defaults_to_one(self) -> None:
        """Missing Duration defaults to 1 (line 233)."""
        doc = MagicMock()

        obj = MagicMock()
        obj.name = "NoDuration"
        obj.get.side_effect = lambda f: {
            "Start Date": "January 1",
            "Duration": None,  # Missing
            "Special Day Type": "Holiday",
        }.get(f)

        collection = MagicMock()
        collection.__iter__ = lambda self: iter([obj])
        collection.__len__ = lambda self: 1
        doc.__getitem__.return_value = collection

        result = extract_special_days(doc, 2024)
        assert len(result) == 1
        assert result[0].duration == 1

    def test_missing_day_type_defaults_to_holiday(self) -> None:
        """Missing Special Day Type defaults to 'Holiday' (line 237-238)."""
        doc = MagicMock()

        obj = MagicMock()
        obj.name = "NoType"
        obj.get.side_effect = lambda f: {
            "Start Date": "January 1",
            "Duration": 1,
            "Special Day Type": None,  # Missing
        }.get(f)

        collection = MagicMock()
        collection.__iter__ = lambda self: iter([obj])
        collection.__len__ = lambda self: 1
        doc.__getitem__.return_value = collection

        result = extract_special_days(doc, 2024)
        assert len(result) == 1
        assert result[0].day_type == "Holiday"


class TestGetHolidaysZeroDuration:
    """Test that a special day with zero duration produces no holiday dates (line 266->265)."""

    def test_zero_duration_no_holiday_dates(self) -> None:
        """Duration 0 means no dates are added to the holidays set."""
        doc = MagicMock()

        obj = MagicMock()
        obj.name = "ZeroDuration"
        obj.get.side_effect = lambda f: {
            "Start Date": "January 1",
            "Duration": "0",  # String "0" is truthy, so int("0") = 0 (no iteration)
            "Special Day Type": "Holiday",
        }.get(f)

        collection = MagicMock()
        collection.__iter__ = lambda self: iter([obj])
        collection.__len__ = lambda self: 1
        doc.__getitem__.return_value = collection

        holidays = get_holidays(doc, 2024)
        assert len(holidays) == 0

    def test_non_holiday_day_type_not_added(self) -> None:
        """A special day with day_type != 'Holiday' skips the inner loop (line 266->265)."""
        doc = MagicMock()

        # One CustomDay1 (not a Holiday) and one Holiday
        custom_obj = MagicMock()
        custom_obj.name = "CompanyDay"
        custom_obj.get.side_effect = lambda f: {
            "Start Date": "June 15",
            "Duration": 1,
            "Special Day Type": "CustomDay1",
        }.get(f)

        holiday_obj = MagicMock()
        holiday_obj.name = "Christmas"
        holiday_obj.get.side_effect = lambda f: {
            "Start Date": "December 25",
            "Duration": 1,
            "Special Day Type": "Holiday",
        }.get(f)

        collection = MagicMock()
        collection.__iter__ = lambda self: iter([custom_obj, holiday_obj])
        collection.__len__ = lambda self: 2
        doc.__getitem__.return_value = collection

        holidays = get_holidays(doc, 2024)
        # CustomDay1 is skipped; only Holiday date is included
        assert date(2024, 6, 15) not in holidays
        assert date(2024, 12, 25) in holidays
        assert len(holidays) == 1


class TestGetDaylightSavingDays:
    """Dates covered by RunPeriodControl:DaylightSavingTime."""

    def test_nth_and_last_weekday_specs(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add(
            "RunPeriodControl:DaylightSavingTime", start_date="Last Sunday in March", end_date="Last Sunday in October"
        )
        days = get_daylight_saving_days(doc, 2023)
        assert min(days) == date(2023, 3, 26)
        assert max(days) == date(2023, 10, 29)
        assert len(days) == (date(2023, 10, 29) - date(2023, 3, 26)).days + 1

    def test_no_object_no_days(self) -> None:
        assert get_daylight_saving_days(new_document(version=(24, 1, 0)), 2024) == set()

    def test_unparseable_dates_warn(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("RunPeriodControl:DaylightSavingTime", start_date="sometime", end_date="later")
        with pytest.warns(UserWarning, match="DaylightSavingTime"):
            assert get_daylight_saving_days(doc, 2024) == set()


class TestSpecialDayTypes:
    """Which special day a date is, measured with EnergyPlus 24.1.0 (see `tests/schedules/test_energyplus_dst_parity.py`).

    EnergyPlus warns "Special Day definition ... is overwriting previously entered special day period" and
    the later definition wins; ``holiday`` and ``customday2`` are read as Holiday and CustomDay2.
    """

    @staticmethod
    def _doc() -> IDFDocument[Literal[True]]:
        doc = new_document(version=(24, 1, 0))
        for name, start, duration, kind in (
            ("Overwritten", "7/4", 1, "CustomDay1"),
            ("Week", "7/1", 7, "Holiday"),
            ("Custom2", "7/10", 3, "CustomDay2"),
            ("Lower", "7/11", 1, "holiday"),
            ("Summer", "7/20", 1, "SummerDesignDay"),
        ):
            doc.add("RunPeriodControl:SpecialDays", name, start_date=start, duration=duration, special_day_type=kind)
        return doc

    def test_a_later_definition_overwrites_an_earlier_one(self) -> None:
        doc = self._doc()
        assert get_special_day_types(doc, 2023)[date(2023, 7, 4)] == "Holiday"
        assert date(2023, 7, 4) in get_holidays(doc, 2023)
        assert get_special_days_by_type(doc, 2023, "CustomDay1") == set()
        assert get_special_days_by_type(doc, 2023, "CustomDay2") == {date(2023, 7, 10), date(2023, 7, 12)}

    def test_day_types_are_case_insensitive(self) -> None:
        doc = self._doc()
        assert get_special_day_types(doc, 2023)[date(2023, 7, 11)] == "Holiday"
        assert get_special_days_by_type(doc, 2023, "holiday") == get_holidays(doc, 2023)

    def test_design_day_types(self) -> None:
        assert get_special_day_types(self._doc(), 2023)[date(2023, 7, 20)] == "SummerDesignDay"
