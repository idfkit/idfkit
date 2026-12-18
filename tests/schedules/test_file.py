"""Tests for schedules.file module."""

from __future__ import annotations

import warnings
from datetime import date, datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from idfkit.schedules.evaluate import MalformedScheduleError
from idfkit.schedules.file import (
    ScheduleFileCache,
    _read_schedule_file,
    evaluate_schedule_file,
    get_schedule_file_values,
)


class TestScheduleFileCache:
    """Tests for ScheduleFileCache class."""

    def test_cache_hit(self) -> None:
        """Test cache returns cached values."""
        cache = ScheduleFileCache()

        # First call should read from file
        obj = MagicMock()
        obj.get.side_effect = lambda f: {
            "File Name": "test.csv",
            "Column Number": 1,
            "Rows to Skip at Top": 1,
            "Column Separator": "Comma",
        }.get(f)

        fs = MagicMock()
        fs.read_text.return_value = "header\n0.5\n0.75\n1.0"

        values1 = cache.get_values(obj, fs, Path("/base"))

        # Second call should use cache
        values2 = cache.get_values(obj, fs, Path("/base"))

        assert values1 == values2
        # read_text should only be called once
        assert fs.read_text.call_count == 1

    def test_clear_cache(self) -> None:
        """Test clearing the cache."""
        cache = ScheduleFileCache()

        obj = MagicMock()
        obj.get.side_effect = lambda f: {
            "File Name": "test.csv",
            "Column Number": 1,
            "Rows to Skip at Top": 0,
            "Column Separator": "Comma",
        }.get(f)

        fs = MagicMock()
        fs.read_text.return_value = "0.5\n0.75"

        cache.get_values(obj, fs, Path("/base"))
        cache.clear()

        # After clear, should read again
        cache.get_values(obj, fs, Path("/base"))
        assert fs.read_text.call_count == 2

    def test_invalidate_specific(self) -> None:
        """Test invalidating a specific cache entry."""
        cache = ScheduleFileCache()

        obj = MagicMock()
        obj.get.side_effect = lambda f: {
            "File Name": "test.csv",
            "Column Number": 1,
            "Rows to Skip at Top": 0,
            "Column Separator": "Comma",
        }.get(f)

        fs = MagicMock()
        fs.read_text.return_value = "0.5"

        cache.get_values(obj, fs, Path("/base"))
        cache.invalidate("/base/test.csv")

        cache.get_values(obj, fs, Path("/base"))
        assert fs.read_text.call_count == 2


class TestReadScheduleFile:
    """Tests for _read_schedule_file function."""

    def test_simple_csv(self) -> None:
        """Test reading a simple CSV file."""
        obj = MagicMock()
        obj.get.side_effect = lambda f: {
            "Column Number": 1,
            "Rows to Skip at Top": 0,
            "Column Separator": "Comma",
        }.get(f)

        fs = MagicMock()
        fs.read_text.return_value = "0.0\n0.5\n1.0"

        result = _read_schedule_file(obj, fs, Path("test.csv"))
        assert result == [0.0, 0.5, 1.0]

    def test_with_header(self) -> None:
        """Test reading CSV with header row."""
        obj = MagicMock()
        obj.get.side_effect = lambda f: {
            "Column Number": 1,
            "Rows to Skip at Top": 1,
            "Column Separator": "Comma",
        }.get(f)

        fs = MagicMock()
        fs.read_text.return_value = "timestamp,value\n2024-01-01,0.5\n2024-01-02,0.75"

        # The header is skipped, but column 1 of every data row is a date, not a number: EnergyPlus
        # stops on the file rather than dropping the rows.
        with pytest.raises(MalformedScheduleError, match=r"row 2.*'2024-01-01'"):
            _read_schedule_file(obj, fs, Path("test.csv"))

    def test_second_column(self) -> None:
        """Test reading from second column."""
        obj = MagicMock()
        obj.get.side_effect = lambda f: {
            "Column Number": 2,
            "Rows to Skip at Top": 1,
            "Column Separator": "Comma",
        }.get(f)

        fs = MagicMock()
        fs.read_text.return_value = "timestamp,value\n2024-01-01,0.5\n2024-01-02,0.75"

        result = _read_schedule_file(obj, fs, Path("test.csv"))
        assert result == [0.5, 0.75]

    def test_tab_separator(self) -> None:
        """Test reading tab-separated file."""
        obj = MagicMock()
        obj.get.side_effect = lambda f: {
            "Column Number": 1,
            "Rows to Skip at Top": 0,
            "Column Separator": "Tab",
        }.get(f)

        fs = MagicMock()
        fs.read_text.return_value = "0.0\t0.5\n1.0\t1.5"

        result = _read_schedule_file(obj, fs, Path("test.csv"))
        assert result == [0.0, 1.0]

    def test_semicolon_separator(self) -> None:
        """Test reading semicolon-separated file."""
        obj = MagicMock()
        obj.get.side_effect = lambda f: {
            "Column Number": 1,
            "Rows to Skip at Top": 0,
            "Column Separator": "Semicolon",
        }.get(f)

        fs = MagicMock()
        fs.read_text.return_value = "0.0;0.5\n1.0;1.5"

        result = _read_schedule_file(obj, fs, Path("test.csv"))
        assert result == [0.0, 1.0]


class TestEvaluateScheduleFile:
    """Tests for evaluate_schedule_file function."""

    @pytest.fixture
    def hourly_schedule(self) -> tuple[MagicMock, MagicMock, ScheduleFileCache]:
        """Create a mock hourly schedule file."""
        obj = MagicMock()
        obj.get.side_effect = lambda f: {
            "File Name": "hourly.csv",
            "Column Number": 1,
            "Rows to Skip at Top": 0,
            "Column Separator": "Comma",
            "Minutes per Item": 60,
            "Interpolate to Timestep": None,
        }.get(f)

        # 24 hourly values for a day pattern
        fs = MagicMock()
        hourly_values = [0.0] * 8 + [1.0] * 10 + [0.0] * 6
        fs.read_text.return_value = "\n".join(str(v) for v in hourly_values * 366)

        cache = ScheduleFileCache()
        return obj, fs, cache

    def test_evaluate_hourly(self, hourly_schedule: tuple[MagicMock, MagicMock, ScheduleFileCache]) -> None:
        """Test evaluating hourly schedule."""
        obj, fs, cache = hourly_schedule

        # January 1, 10am (hour 10 of year, value should be 1.0)
        result = evaluate_schedule_file(
            obj,
            datetime(2024, 1, 1, 10, 0),
            fs,
            Path("/base"),
            cache,
        )
        assert result == 1.0

        # January 1, 6am (hour 6 of year, value should be 0.0)
        result = evaluate_schedule_file(
            obj,
            datetime(2024, 1, 1, 6, 0),
            fs,
            Path("/base"),
            cache,
        )
        assert result == 0.0

    def test_hourly_file_ignores_average(self) -> None:
        """An hourly file gives every timestep its hour's row, as EnergyPlus does under Average."""
        obj = MagicMock()
        obj.get.side_effect = lambda f: {
            "File Name": "test.csv",
            "Column Number": 1,
            "Rows to Skip at Top": 0,
            "Column Separator": "Comma",
            "Minutes per Item": 60,
            "Interpolate to Timestep": "Average",
        }.get(f)
        fs = MagicMock()
        fs.read_text.return_value = "0.0\n1.0" + "\n1.0" * 8782

        result = evaluate_schedule_file(
            obj, datetime(2024, 1, 1, 0, 30), fs, Path("/base"), ScheduleFileCache(), interval_minutes=15
        )
        assert result == 0.0

    def test_half_hourly_file_averages_each_timestep(self) -> None:
        """A sub-hourly file under Average gives the mean of its minutes over the timestep."""
        obj = MagicMock()
        obj.get.side_effect = lambda f: {
            "File Name": "test.csv",
            "Minutes per Item": 30,
            "Interpolate to Timestep": "Yes",
        }.get(f)
        fs = MagicMock()
        fs.read_text.return_value = "0.0\n1.0" + "\n1.0" * 17518

        result = evaluate_schedule_file(
            obj, datetime(2023, 1, 1, 0, 0), fs, Path("/base"), ScheduleFileCache(), interval_minutes=60
        )
        assert result == 0.5


class TestGetScheduleFileValues:
    """Tests for get_schedule_file_values function."""

    def test_get_all_values(self) -> None:
        """Test getting all values from schedule file."""
        obj = MagicMock()
        obj.get.side_effect = lambda f: {
            "File Name": "test.csv",
            "Column Number": 1,
            "Rows to Skip at Top": 0,
            "Column Separator": "Comma",
        }.get(f)

        fs = MagicMock()
        fs.read_text.return_value = "0.0\n0.5\n1.0"

        result = get_schedule_file_values(obj, fs, Path("/base"))
        assert result == [0.0, 0.5, 1.0]


class TestOutOfBoundsColumn:
    """Tests for out-of-bounds column warning."""

    def test_column_exceeds_row_width(self) -> None:
        """Test that requesting a column beyond row width triggers a warning."""
        obj = MagicMock()
        obj.get.side_effect = lambda f: {
            "Column Number": 3,
            "Rows to Skip at Top": 0,
            "Column Separator": "Comma",
        }.get(f)

        fs = MagicMock()
        # Only 2 columns, but requesting column 3
        fs.read_text.return_value = "0.0,0.5\n1.0,1.5"

        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            result = _read_schedule_file(obj, fs, Path("test.csv"))
            assert len(result) == 0  # No values extracted
            assert len(w) == 2  # One warning per row
            assert "column 3" in str(w[0].message).lower()


class TestEmptyFile:
    """Tests for empty file handling."""

    def test_empty_file_returns_empty_list(self) -> None:
        """Test that an empty file returns an empty list."""
        obj = MagicMock()
        obj.get.side_effect = lambda f: {
            "Column Number": 1,
            "Rows to Skip at Top": 0,
            "Column Separator": "Comma",
        }.get(f)

        fs = MagicMock()
        fs.read_text.return_value = ""

        result = _read_schedule_file(obj, fs, Path("empty.csv"))
        assert result == []


class TestMissingFileName:
    """Tests for missing File Name field (lines 92-93)."""

    def test_missing_file_name_raises(self) -> None:
        """_resolve_path raises ValueError when File Name is absent."""
        cache = ScheduleFileCache()
        obj = MagicMock()
        obj.get.return_value = None  # All fields return None
        fs = MagicMock()

        with pytest.raises(ValueError, match="missing 'File Name'"):
            cache.get_values(obj, fs, None)


class TestRelativePathResolution:
    """Tests for relative path resolution (lines 98->103, 100)."""

    def test_relative_path_with_base(self) -> None:
        """Relative path is resolved against base_path (line 101)."""
        cache = ScheduleFileCache()
        obj = MagicMock()
        obj.get.side_effect = lambda f: {
            "File Name": "data.csv",  # relative
            "Column Number": 1,
            "Rows to Skip at Top": 0,
            "Column Separator": "Comma",
        }.get(f)

        fs = MagicMock()
        fs.read_text.return_value = "0.5\n1.0"

        result = cache.get_values(obj, fs, base_path=Path("/some/dir"))
        assert result == [0.5, 1.0]
        # Verify the resolved path was used
        fs.read_text.assert_called_once_with(Path("/some/dir/data.csv"))

    def test_relative_path_without_base_uses_cwd(self) -> None:
        """Relative path without base_path uses cwd (line 100)."""
        import os

        cache = ScheduleFileCache()
        obj = MagicMock()
        obj.get.side_effect = lambda f: {
            "File Name": "data.csv",
            "Column Number": 1,
            "Rows to Skip at Top": 0,
            "Column Separator": "Comma",
        }.get(f)

        fs = MagicMock()
        fs.read_text.return_value = "0.3"

        result = cache.get_values(obj, fs, base_path=None)
        assert result == [0.3]
        expected_path = Path(os.getcwd()) / "data.csv"
        fs.read_text.assert_called_once_with(expected_path)

    def test_absolute_path_not_modified(self) -> None:
        """Absolute file path is used as-is without prepending base_path (line 98->103)."""
        cache = ScheduleFileCache()
        obj = MagicMock()
        obj.get.side_effect = lambda f: {
            "File Name": "/absolute/path/data.csv",  # absolute path
            "Column Number": 1,
            "Rows to Skip at Top": 0,
            "Column Separator": "Comma",
        }.get(f)

        fs = MagicMock()
        fs.read_text.return_value = "0.7"

        result = cache.get_values(obj, fs, base_path=Path("/some/other/dir"))
        assert result == [0.7]
        # Verify the absolute path was used directly
        fs.read_text.assert_called_once_with(Path("/absolute/path/data.csv"))


class TestGetInterpolationFromObj:
    """Tests for _get_interpolation_from_obj (line 189)."""

    def test_interpolate_yes_returns_average(self) -> None:
        """Interpolate field 'yes' returns AVERAGE interpolation."""
        from idfkit.schedules.file import _get_interpolation_from_obj  # pyright: ignore[reportPrivateUsage]
        from idfkit.schedules.types import Interpolation

        obj = MagicMock()
        obj.get.return_value = "Yes"
        result = _get_interpolation_from_obj(obj, Interpolation.NO)
        assert result == Interpolation.AVERAGE

    def test_interpolate_average_returns_average(self) -> None:
        """Interpolate field 'average' returns AVERAGE interpolation."""
        from idfkit.schedules.file import _get_interpolation_from_obj  # pyright: ignore[reportPrivateUsage]
        from idfkit.schedules.types import Interpolation

        obj = MagicMock()
        obj.get.return_value = "average"
        result = _get_interpolation_from_obj(obj, Interpolation.NO)
        assert result == Interpolation.AVERAGE

    def test_interpolate_no_returns_no(self) -> None:
        """Interpolate field 'no' returns NO interpolation."""
        from idfkit.schedules.file import _get_interpolation_from_obj  # pyright: ignore[reportPrivateUsage]
        from idfkit.schedules.types import Interpolation

        obj = MagicMock()
        obj.get.return_value = "no"
        result = _get_interpolation_from_obj(obj, Interpolation.AVERAGE)
        assert result == Interpolation.NO


class TestFileDay:
    """Which day of the file EnergyPlus reads for a date."""

    def test_feb_29_reads_feb_28_of_a_365_day_file(self) -> None:
        """A 365-day file has no Feb 29: EnergyPlus reuses Feb 28 and shifts later days by one."""
        from idfkit.schedules.file import _file_day  # pyright: ignore[reportPrivateUsage]

        assert _file_day(date(2024, 2, 28), 8760, 24) == 58
        assert _file_day(date(2024, 2, 29), 8760, 24) == 58
        assert _file_day(date(2024, 3, 1), 8760, 24) == 59
        assert _file_day(date(2023, 3, 1), 8760, 24) == 59
        assert _file_day(date(2023, 12, 31), 8760, 24) == 364

    def test_366_day_file_keeps_feb_29(self) -> None:
        """A 366-day file is read on the leap-year calendar, in leap and common years alike."""
        from idfkit.schedules.file import _file_day  # pyright: ignore[reportPrivateUsage]

        assert _file_day(date(2024, 2, 29), 8784, 24) == 59
        assert _file_day(date(2024, 3, 1), 8784, 24) == 60
        assert _file_day(date(2023, 3, 1), 8784, 24) == 60

    def test_too_short_a_file_raises_instead_of_repeating_its_last_value(self) -> None:
        """A file without a row for every hour of data raises; it used to repeat its last value."""
        obj = MagicMock()
        obj.get.side_effect = lambda f: {"File Name": "test.csv", "Minutes per Item": 60}.get(f)
        fs = MagicMock()
        fs.read_text.return_value = "1.0\n2.0\n3.0"

        with pytest.raises(MalformedScheduleError, match="3 rows"):
            evaluate_schedule_file(obj, datetime(2023, 6, 1), fs, Path("/base"), ScheduleFileCache())


class TestEvaluateScheduleFileEmpty:
    """Tests for evaluate_schedule_file with empty values (line 231)."""

    def test_empty_schedule_file_raises(self) -> None:
        """An empty schedule file has no values: it raises rather than giving 0.0."""
        obj = MagicMock()
        obj.get.side_effect = lambda f: {
            "File Name": "empty.csv",
            "Column Number": 1,
            "Rows to Skip at Top": 0,
            "Column Separator": "Comma",
            "Minutes per Item": 60,
            "Interpolate to Timestep": None,
        }.get(f)

        fs = MagicMock()
        fs.read_text.return_value = ""

        cache = ScheduleFileCache()
        with pytest.raises(MalformedScheduleError, match="0 rows"):
            evaluate_schedule_file(obj, datetime(2024, 1, 1, 0, 0), fs, Path("/base"), cache)


class TestGetScheduleFileValuesDefaults:
    """Tests for get_schedule_file_values without fs/cache (lines 264-265->268)."""

    def test_without_cache_uses_default_cache(self) -> None:
        """get_schedule_file_values with cache=None exercises the default-cache branch (line 265->268)."""
        from idfkit.schedules.file import _default_cache  # pyright: ignore[reportPrivateUsage]

        # Clear the global cache so prior tests don't interfere
        _default_cache.clear()

        obj = MagicMock()
        obj.get.side_effect = lambda f: {
            "File Name": "unique_file_for_default_cache_test.csv",
            "Column Number": 1,
            "Rows to Skip at Top": 0,
            "Column Separator": "Comma",
        }.get(f)

        fs = MagicMock()
        fs.read_text.return_value = "0.5\n1.0"

        # Provide fs but not cache to exercise the cache=None branch (line 265->268)
        result = get_schedule_file_values(obj, fs=fs, base_path=Path("/base"), cache=None)
        assert result == [0.5, 1.0]

    def test_without_fs_uses_local_filesystem(self) -> None:
        """get_schedule_file_values with fs=None creates LocalFileSystem (line 264)."""
        from unittest.mock import patch

        from idfkit.schedules import file as file_module

        obj = MagicMock()
        obj.get.side_effect = lambda f: {
            "File Name": "/absolute/test_264.csv",
            "Column Number": 1,
            "Rows to Skip at Top": 0,
            "Column Separator": "Comma",
        }.get(f)

        cache = ScheduleFileCache()
        mock_fs = MagicMock()
        mock_fs.read_text.return_value = "0.9"

        # Patch LocalFileSystem to return our mock_fs so we don't touch real files
        with patch.object(file_module, "LocalFileSystem", return_value=mock_fs):
            result = get_schedule_file_values(obj, fs=None, base_path=None, cache=cache)

        assert result == [0.9]


def _file_obj(**fields: object) -> MagicMock:
    """A mock Schedule:File reading ``test.csv`` with the given fields."""
    base: dict[str, object] = {"File Name": "test.csv", "Column Number": 1, "Rows to Skip at Top": 0}
    base.update(fields)
    obj = MagicMock()
    obj.name = "F"
    obj.get.side_effect = base.get
    return obj


def _fs(text: str) -> MagicMock:
    fs = MagicMock()
    fs.read_text.return_value = text
    return fs


class TestMalformedScheduleFile:
    """A file EnergyPlus refuses raises instead of shifting or padding its values."""

    def test_non_numeric_row_raises(self) -> None:
        """A non-numeric cell would shift every later hour if dropped; EnergyPlus stops on it."""
        rows = ["1.0"] * 8760
        rows[100] = "NA"
        with pytest.raises(MalformedScheduleError, match=r"row 101.*'NA'"):
            _read_schedule_file(_file_obj(), _fs("\n".join(rows)), Path("test.csv"))

    def test_blank_interior_row_is_skipped_with_a_warning(self) -> None:
        """EnergyPlus's CSV reader skips a blank row, moving every later value up; idfkit does too, loudly."""
        with pytest.warns(UserWarning, match="row 2 .*blank"):
            result = _read_schedule_file(_file_obj(), _fs("0.5\n\n1.0"), Path("test.csv"))
        assert result == [0.5, 1.0]

    def test_trailing_blank_lines_are_fine(self) -> None:
        """Blank lines after the last row are not data."""
        result = _read_schedule_file(_file_obj(), _fs("0.5\n1.0\n\n\n"), Path("test.csv"))
        assert result == [0.5, 1.0]

    def test_unskipped_header_raises(self) -> None:
        """A header left unskipped by ``Rows to Skip at Top`` is a non-numeric cell."""
        text = "a,b\n" + "\n".join(f"x,{i}" for i in range(8760))
        with pytest.raises(MalformedScheduleError, match="'b'"):
            _read_schedule_file(_file_obj(**{"Column Number": 2}), _fs(text), Path("test.csv"))

    def test_too_few_rows_raises(self) -> None:
        """A file shorter than its hours of data has no value for the rest of the year."""
        obj = _file_obj(**{"Minutes per Item": 60})
        with pytest.raises(MalformedScheduleError, match=r"48 rows.*8760"):
            evaluate_schedule_file(
                obj, datetime(2023, 1, 1), _fs("\n".join(["1.0"] * 48)), Path("/b"), ScheduleFileCache()
            )

    def test_too_few_rows_for_sub_hourly_file_raises(self) -> None:
        """A 30-minute file needs two rows per hour of data."""
        obj = _file_obj(**{"Minutes per Item": 30})
        with pytest.raises(MalformedScheduleError, match="17520"):
            evaluate_schedule_file(
                obj, datetime(2023, 1, 1), _fs("\n".join(["1.0"] * 8760)), Path("/b"), ScheduleFileCache()
            )

    def test_declared_8784_hours_needs_8784_rows(self) -> None:
        """``Number of Hours of Data`` sets how many rows the file must hold."""
        obj = _file_obj(**{"Number of Hours of Data": 8784})
        with pytest.raises(MalformedScheduleError, match="8784"):
            evaluate_schedule_file(
                obj, datetime(2023, 1, 1), _fs("\n".join(["1.0"] * 8760)), Path("/b"), ScheduleFileCache()
            )

    def test_empty_file_raises(self) -> None:
        """An empty file has no values at all."""
        with pytest.raises(MalformedScheduleError, match="0 rows"):
            evaluate_schedule_file(_file_obj(), datetime(2023, 1, 1), _fs(""), Path("/b"), ScheduleFileCache())

    def test_minutes_per_item_must_divide_the_hour(self) -> None:
        """EnergyPlus refuses a ``Minutes per Item`` that does not divide 60."""
        obj = _file_obj(**{"Minutes per Item": 7})
        with pytest.raises(MalformedScheduleError, match="Minutes per Item"):
            evaluate_schedule_file(obj, datetime(2023, 1, 1), _fs("1.0\n" * 80000), Path("/b"), ScheduleFileCache())

    def test_evaluate_raises_malformed(self) -> None:
        """Through ``evaluate()`` a short file is a MalformedScheduleError."""
        from idfkit import new_document
        from idfkit.schedules import evaluate

        doc = new_document(version=(24, 1, 0))
        sched = doc.add("Schedule:File", "S", file_name="short.csv", column_number=1, rows_to_skip_at_top=0)
        with pytest.raises(MalformedScheduleError):
            evaluate(sched, datetime(2023, 1, 1), fs=_fs("1.0\n2.0"), base_path="/b")
