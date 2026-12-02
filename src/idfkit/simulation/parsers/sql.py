"""Parser for EnergyPlus SQLite output files.

Provides structured access to time-series data, tabular reports, and variable
metadata from the ``eplusout.sql`` database produced by EnergyPlus when
``Output:SQLite`` is present in the model.
"""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from itertools import groupby
from operator import itemgetter
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, NoReturn, TypeAlias

from ...exceptions import ResultLookupError, closest_names
from ._lookup import did_you_mean, listing, resolve_series
from ._timeutil import FREQUENCY_MAP, REFERENCE_YEAR, make_timestamp, summarize_series

if TYPE_CHECKING:
    import pandas as pd

    from ..plotting import PlotBackend

__all__ = [
    "ComponentSize",
    "Environment",
    "EnvironmentInfo",
    "ErrorSeverity",
    "SQLErrorRow",
    "SQLResult",
    "SeriesSpec",
    "TabularRow",
    "TimeSeriesResult",
    "VariableInfo",
    "ZoneRow",
]


@dataclass(frozen=True, slots=True, repr=False)
class TimeSeriesResult:
    """A single time series extracted from an EnergyPlus SQL database.

    Attributes:
        variable_name: The output variable name.
        key_value: The key value (e.g. zone or surface name).
        units: The variable units.
        frequency: The reporting frequency.
        timestamps: Timestamp for each data point.
        values: Numeric values for each data point.
    """

    variable_name: str
    key_value: str
    units: str
    frequency: str
    timestamps: tuple[datetime, ...]
    values: tuple[float, ...]

    def __repr__(self) -> str:
        # A summary, not the data: one hourly annual series would otherwise print about 500 KB.
        return (
            f"TimeSeriesResult({self.variable_name!r}, {self.key_value!r}, units={self.units!r}, "
            f"frequency={self.frequency!r}, {summarize_series(self.timestamps, self.values)})"
        )

    def to_dataframe(self) -> pd.DataFrame:
        """Convert to a pandas DataFrame.

        Requires pandas to be installed.

        Returns:
            A DataFrame with a ``timestamp`` index and a column for the values.

        Raises:
            ImportError: If pandas is not installed.
        """
        try:
            import pandas as _pd  # type: ignore[import-not-found]
        except ImportError:
            msg = "pandas is required for DataFrame conversion. Install it with: pip install idfkit[dataframes]"
            raise ImportError(msg) from None
        return _pd.DataFrame(  # type: ignore[no-any-return]
            {"timestamp": list(self.timestamps), self.variable_name: list(self.values)}
        ).set_index("timestamp")

    def plot(self, *, backend: PlotBackend | None = None, title: str | None = None) -> Any:
        """Plot this time series as a line chart.

        Auto-detects the plotting backend if not provided. Requires matplotlib
        or plotly to be installed.

        Args:
            backend: A PlotBackend instance. If not provided, auto-detects.
            title: Optional plot title. Defaults to ``"key_value: variable_name"``.

        Returns:
            A figure object from the backend.

        Raises:
            ImportError: If no plotting backend is available.
        """
        if backend is None:
            from ..plotting import get_default_backend

            backend = get_default_backend()
        plot_title = title or f"{self.key_value}: {self.variable_name}"
        return backend.line(
            list(self.timestamps),
            list(self.values),
            title=plot_title,
            xlabel="Time",
            ylabel=f"{self.variable_name} ({self.units})",
            label=self.key_value,
        )


@dataclass(frozen=True, slots=True)
class TabularRow:
    """A single row from an EnergyPlus tabular report.

    Attributes:
        report_name: The report name (e.g. ``"AnnualBuildingUtilityPerformanceSummary"``).
        report_for: The report scope (e.g. ``"Entire Facility"``).
        table_name: The table name within the report.
        row_name: The row label.
        column_name: The column label.
        units: The value units.
        value: The cell text, with the padding EnergyPlus writes around it stripped
            (``"12.50"``, not ``"      12.50"``). Use [as_float][idfkit.simulation.parsers.sql.TabularRow.as_float]
            for the number.
    """

    report_name: str
    report_for: str
    table_name: str
    row_name: str
    column_name: str
    units: str
    value: str

    def as_float(self) -> float:
        """Return the cell value parsed as a float.

        Returns:
            The numeric value of the cell.

        Raises:
            ValueError: If the cell is not numeric (an empty cell, or text such as a zone
                name or a date); the message names the cell and quotes its text.

        Examples:
            >>> row = TabularRow("R", "Entire Facility", "End Uses", "Heating", "Electricity", "GJ", "12.50")
            >>> row.as_float()
            12.5
        """
        try:
            return float(self.value)
        except ValueError:
            msg = (
                f"Tabular cell is not numeric: report='{self.report_name}', report_for='{self.report_for}', "
                f"table='{self.table_name}', row='{self.row_name}', column='{self.column_name}' "
                f"holds {self.value!r}"
            )
            raise ValueError(msg) from None


@dataclass(frozen=True, slots=True)
class VariableInfo:
    """Metadata about an available variable or meter in the SQL database.

    This class represents both regular variables and meters because EnergyPlus
    stores them in a single ``ReportDataDictionary`` table, distinguished only
    by an ``IsMeter`` column.  Use the [is_meter][idfkit.simulation.parsers.sql.VariableInfo.is_meter] flag to tell them
    apart.

    For pre-simulation discovery from ``.rdd`` / ``.mdd`` files, see the
    separate [OutputVariable][idfkit.simulation.parsers.rdd.OutputVariable] and
    [OutputMeter][idfkit.simulation.parsers.rdd.OutputMeter] classes instead.

    Attributes:
        name: The variable name.
        key_value: The key value.  Empty for meters.
        frequency: The reporting frequency.
        units: The variable units.
        is_meter: Whether this is a meter (vs. a regular variable).
        variable_type: The variable type string (e.g. ``"Zone"``, ``"HVAC"``).
    """

    name: str
    key_value: str
    frequency: str
    units: str
    is_meter: bool
    variable_type: str


@dataclass(frozen=True, slots=True)
class EnvironmentInfo:
    """Metadata about a simulation environment period.

    Attributes:
        index: The environment period index in the database.
        name: The environment name (e.g. ``"RUN PERIOD 1"``).
        environment_type: The type integer (1 = DesignDay, 2 = DesignRunPeriod,
            3 = WeatherFileRunPeriod).
    """

    index: int
    name: str
    environment_type: int


ErrorSeverity = Literal["info", "warning", "severe", "fatal"]
"""Severity of an EnergyPlus message, as recorded in the SQL ``Errors`` table."""

# EnergyPlus writes ``Errors.ErrorType`` as -1 (ShowMessage), 0 (warning), 1 (severe) or 2 (fatal).
_ERROR_SEVERITY: dict[int, ErrorSeverity] = {-1: "info", 0: "warning", 1: "severe", 2: "fatal"}


def _severity_from_code(code: object) -> ErrorSeverity:
    """Map an ``Errors.ErrorType`` code to a severity.

    Codes outside the four EnergyPlus writes are clamped: below -1 reads as ``"info"`` and above 2
    as ``"fatal"``, so an unexpected code never hides a message.
    """
    value = int(code) if isinstance(code, (int, float)) else 0
    if value in _ERROR_SEVERITY:
        return _ERROR_SEVERITY[value]
    return "info" if value < 0 else "fatal"


@dataclass(frozen=True, slots=True)
class ComponentSize:
    """One row of the EnergyPlus ``ComponentSizes`` table.

    Attributes:
        index: The ``ComponentSizesIndex`` of the row, stable within one database.
        component_type: The component's object type as EnergyPlus reports it. Its case varies
            between EnergyPlus versions (e.g. ``"Coil:Heating:Electric"`` or ``"COIL:HEATING:ELECTRIC"``).
        component_name: The component's name, in upper case.
        description: What was sized (e.g. ``"Design Size Nominal Capacity"``).
        value: The sized value, or ``None`` when EnergyPlus recorded none.
        units: The value's units, as given in the table (e.g. ``"W"``).
    """

    index: int
    component_type: str
    component_name: str
    description: str
    value: float | None
    units: str


@dataclass(frozen=True, slots=True)
class SQLErrorRow:
    """One message from the EnergyPlus ``Errors`` table.

    Attributes:
        severity: ``"info"``, ``"warning"``, ``"severe"`` or ``"fatal"``, from ``ErrorType``.
        message: The message text, including any continuation lines EnergyPlus appended.
        count: How many times EnergyPlus reported it (``Count``). Recurring messages carry their total.
    """

    severity: ErrorSeverity
    message: str
    count: int


@dataclass(frozen=True, slots=True)
class ZoneRow:
    """One zone from the EnergyPlus ``Zones`` table.

    Attributes:
        index: The ``ZoneIndex`` of the zone.
        name: The zone name, in upper case as EnergyPlus reports it.
        multiplier: The zone's own ``Multiplier``.
        list_multiplier: The multiplier inherited from a ``ZoneGroup`` (``ListMultiplier``).
    """

    index: int
    name: str
    multiplier: int
    list_multiplier: int


def _as_int(value: object, default: int = 1) -> int:
    """Read an integer-valued SQL cell that EnergyPlus may store as REAL or leave NULL."""
    if isinstance(value, (int, float)):
        return round(value)
    return default


# Accepted string values for the ``environment`` parameter.
Environment = Literal["annual", "sizing", "all"]

# EnergyPlus EnvironmentType values in the EnvironmentPeriods table, per
# ``environment`` choice: 1 = DesignDay, 2 = DesignRunPeriod, 3 = WeatherFileRunPeriod.
_ENVIRONMENT_TYPES: dict[str, frozenset[int]] = {
    "annual": frozenset({3}),
    "sizing": frozenset({1, 2}),
}
_ENVIRONMENT_TYPES["all"] = _ENVIRONMENT_TYPES["annual"] | _ENVIRONMENT_TYPES["sizing"]


#: One series to read: a ``VariableInfo``, a variable name, or ``(name, key)`` / ``(name, key, frequency)``.
SeriesSpec: TypeAlias = VariableInfo | str | tuple[str, str] | tuple[str, str, str | None]

# One non-warmup Time row: Year, Month, Day, Hour, Minute, EnvironmentType.
_TimeRow: TypeAlias = tuple[int | None, int, int, int, int, int | None]

# Series per ReportData query, under SQLite's oldest bound-parameter limit (999).
_MAX_PARAMS = 900

_NO_TABULAR_REPORTS = (
    "The database holds no tabular reports. EnergyPlus writes them only when the model has "
    "Output:Table:SummaryReports and its Output:SQLite option is SimpleAndTabular: add "
    'doc.add("Output:Table:SummaryReports", reports=[{"report_name": "AllSummary"}]) '
    "(idfkit.simulation.prep_outputs(doc) adds it) and run the simulation again."
)


def _series_args(spec: SeriesSpec) -> tuple[str, str, str | None]:
    """The ``(name, key, frequency)`` a series spec names, with ``get_timeseries``'s defaults."""
    if isinstance(spec, VariableInfo):
        return spec.name, spec.key_value, spec.frequency
    if isinstance(spec, str):
        return spec, "*", None
    if len(spec) == 2:
        return spec[0], spec[1], None
    return spec[0], spec[1], spec[2]


def _environment_types(present: set[int | None], name: str, environment: Environment | None) -> frozenset[int] | None:
    """The environment types to keep of a variable with data in the *present* ones, or ``None`` to keep every row.

    ``None`` picks the weather-file run periods when the variable has data there, and
    otherwise the design days, so an annual run never mixes the two.

    Raises:
        ResultLookupError: If *environment* names a kind the variable has no data for.
    """
    if environment == "all":
        return None
    if environment is None:
        for choice in ("annual", "sizing"):
            if present & _ENVIRONMENT_TYPES[choice]:
                return _ENVIRONMENT_TYPES[choice]
        return None
    wanted = _ENVIRONMENT_TYPES[environment]
    if present and not present & wanted:
        kinds = [choice for choice in ("annual", "sizing") if present & _ENVIRONMENT_TYPES[choice]]
        label = "run-period ('annual')" if environment == "annual" else "design-day ('sizing')"
        msg = f"Variable '{name}' has no {label} data in this run."
        if kinds:
            msg += f" It has data for environment={' and '.join(repr(k) for k in kinds)}."
        raise ResultLookupError(msg, available=kinds)
    return wanted


class _Timestamps(dict[int, datetime]):
    """Each ``TimeIndex``'s timestamp, built on first use and then shared by every series."""

    def __init__(self, times: Mapping[int, _TimeRow]) -> None:
        super().__init__()
        self._times = times

    def __missing__(self, time_index: int) -> datetime:
        year, month, day, hour, minute, _ = self._times[time_index]
        ref_year = year if year and year > 0 else REFERENCE_YEAR
        stamp = self[time_index] = make_timestamp(ref_year, month, day, hour, minute)
        return stamp


class SQLResult:
    """Query interface for an EnergyPlus SQLite output database.

    Opens the database in read-only mode and provides methods for retrieving
    time-series data, tabular reports, and variable metadata.

    Can be used as a context manager:

        ```python
        with SQLResult("eplusout.sql") as sql:
            ts = sql.get_timeseries("Zone Mean Air Temperature", "ZONE 1")
        ```
    """

    def __init__(self, db_path: str | Path, *, _owns_file: bool = False) -> None:
        """Open the SQLite database in read-only mode.

        Args:
            db_path: Path to the EnergyPlus ``.sql`` output file.
            _owns_file: Internal flag. When ``True``, [close][idfkit.simulation.parsers.sql.SQLResult.close]
                also unlinks ``db_path`` — used when the file is a temporary
                copy made for a remote file system backend.
        """
        self._db_path = Path(db_path)
        self._owns_file = _owns_file
        self._closed = False
        # The non-warmup Time rows, each TimeIndex's environment type and its timestamps, read on
        # the first time-series call and kept: the file is opened read-only.
        self._time_cache: tuple[dict[int, _TimeRow], dict[int, int | None], _Timestamps] | None = None
        self._conn = sqlite3.connect(f"file:{self._db_path}?mode=ro", uri=True)
        # ``mode=ro`` refuses writes to the file; ``query_only`` also refuses them on any schema the
        # connection could reach (temp tables, attached databases), so no reader can modify a result.
        self._conn.execute("PRAGMA query_only = ON")

    def close(self) -> None:
        """Close the database connection.

        Releases the underlying OS file handle. This matters on Windows,
        where an open SQLite connection holds a lock that prevents the
        ``.sql`` file (and any directory containing it) from being deleted.
        Safe to call more than once.
        """
        if self._closed:
            return
        self._closed = True
        self._conn.close()
        if self._owns_file:
            with contextlib.suppress(OSError):
                self._db_path.unlink()

    def __enter__(self) -> SQLResult:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def __del__(self) -> None:
        # Safety net: release the file handle if the caller never closed the
        # connection. Guarded because __init__ may have failed before _conn
        # was assigned. Errors during interpreter shutdown are ignored.
        if getattr(self, "_closed", True):
            return
        with contextlib.suppress(Exception):
            self.close()

    def get_timeseries(
        self,
        variable_name: str,
        key_value: str = "*",
        frequency: str | None = None,
        environment: Environment | None = None,
    ) -> TimeSeriesResult:
        """Retrieve a time series for a variable.

        The variable name, key and frequency all match case-insensitively, as
        EnergyPlus matches them. The lookup must resolve to one reported series:
        when a variable is reported for several keys (one per zone, say) or at
        several frequencies, name the one you want, and the error lists them.

        Args:
            variable_name: The output variable name.
            key_value: The key value (e.g. zone name). The default ``"*"`` accepts
                any key, so it suits variables reported for a single key, such as
                the ``Environment`` site variables and meters.
            frequency: Optional frequency filter (e.g. ``"Hourly"``). Needed only
                when the variable is reported at more than one frequency.
            environment: Which simulation environments to read. ``None``
                (default) reads the weather-file run periods when the variable
                has data there, and the design days otherwise, so an annual
                run never mixes the two. ``"annual"`` reads only run periods,
                ``"sizing"`` only design days, and ``"all"`` both, in run order.

        Returns:
            A TimeSeriesResult with timestamps and values.

        Raises:
            ResultLookupError: A ``KeyError`` subclass, if the variable, key or
                frequency is not in the database (with the closest names and the
                reported keys), if several keys or frequencies match, if the
                variable has no data for the *environment* asked for, or if
                EnergyPlus simulated no environment at all (an ``annual=True``
                run of a model with no ``RunPeriod``, say).
            ValueError: If *environment* is not a recognized value.
        """
        return self.get_timeseries_many([(variable_name, key_value, frequency)], environment)[0]

    def get_timeseries_many(
        self,
        series: Iterable[SeriesSpec],
        environment: Environment | None = None,
    ) -> list[TimeSeriesResult]:
        """Retrieve several time series in one read of the database.

        EnergyPlus does not index ``ReportData`` by variable, so each
        [get_timeseries][idfkit.simulation.parsers.sql.SQLResult.get_timeseries]
        call scans the whole table. This reads every requested series in a
        single scan, which is much faster than a loop when reading more than
        one or two series from a large file.

        Args:
            series: The series to read, each a ``VariableInfo`` (as
                [list_variables][idfkit.simulation.parsers.sql.SQLResult.list_variables]
                returns), a variable name, or a ``(name, key)`` or
                ``(name, key, frequency)`` tuple, resolved as
                ``get_timeseries`` resolves its arguments.
            environment: Which simulation environments to read, as in
                ``get_timeseries``; it applies to every series.

        Returns:
            One [TimeSeriesResult][idfkit.simulation.parsers.sql.TimeSeriesResult]
            per item of *series*, in the same order.

        Raises:
            ResultLookupError: If any series does not resolve to exactly one
                reported series or has no data for *environment*, as in
                ``get_timeseries``.
            ValueError: If *environment* is not a recognized value.
        """
        if environment is not None and environment not in _ENVIRONMENT_TYPES:
            msg = f"environment must be 'annual', 'sizing', 'all', or None, got {environment!r}"
            raise ValueError(msg)
        resolved = [self._find_variable(*_series_args(spec)) for spec in series]
        if not resolved:
            return []
        times, environment_of, stamps = self._times()
        columns = self._read_report_data(sorted({r[0] for r in resolved}), times)
        has_environments: bool | None = None
        results: list[TimeSeriesResult] = []
        for rdd_index, name, key_val, units, raw_freq in resolved:
            time_indexes, raw_values = columns.get(rdd_index, ((), ()))
            if not time_indexes:
                if has_environments is None:
                    has_environments = bool(self.list_environments())
                if not has_environments:
                    raise ResultLookupError(self._no_environment_message(name))
            present = set(map(environment_of.__getitem__, time_indexes))
            wanted = _environment_types(present, name, environment)
            if wanted is not None and not present <= wanted:
                kept = [(t, v) for t, v in zip(time_indexes, raw_values, strict=True) if environment_of[t] in wanted]
                time_indexes = tuple(t for t, _ in kept)
                raw_values = tuple(v for _, v in kept)
            results.append(
                TimeSeriesResult(
                    variable_name=name,
                    key_value=key_val,
                    units=units,
                    frequency=FREQUENCY_MAP.get(raw_freq, raw_freq) if raw_freq else "Unknown",
                    timestamps=tuple(map(stamps.__getitem__, time_indexes)),
                    values=tuple(map(float, raw_values)),
                )
            )
        return results

    def _times(self) -> tuple[dict[int, _TimeRow], dict[int, int | None], _Timestamps]:
        """The non-warmup ``Time`` rows, their environment types and timestamps, read once per file.

        A file with sub-hourly reporting holds hundreds of thousands of ``Time`` rows, so a loop of
        ``get_timeseries`` calls would otherwise read them all at every call.
        """
        if self._time_cache is None:
            times = self._time_rows()
            environment_of = {index: row[-1] for index, row in times.items()}
            self._time_cache = (times, environment_of, _Timestamps(times))
        return self._time_cache

    def _time_rows(self) -> dict[int, _TimeRow]:
        """The non-warmup ``Time`` rows by ``TimeIndex``, each with its environment type."""
        cur = self._conn.cursor()
        # COALESCE handles EnergyPlus versions where WarmupFlag is NULL; the LEFT JOIN keeps
        # rows with no environment.
        cur.execute(
            "SELECT t.TimeIndex, t.Year, t.Month, t.Day, t.Hour, t.Minute, ep.EnvironmentType "
            "FROM Time t "
            "LEFT JOIN EnvironmentPeriods ep ON t.EnvironmentPeriodIndex = ep.EnvironmentPeriodIndex "
            "WHERE COALESCE(t.WarmupFlag, 0) = 0"
        )
        return {row[0]: row[1:] for row in cur}

    def _read_report_data(
        self, indexes: Sequence[int], times: Mapping[int, object]
    ) -> dict[int, tuple[tuple[int, ...], tuple[float, ...]]]:
        """Read the ``ReportData`` rows of *indexes* at *times*: each one's time indexes and values, in time order.

        An index with no rows is absent.
        """
        columns: dict[int, tuple[tuple[int, ...], tuple[float, ...]]] = {}
        cur = self._conn.cursor()
        # Each statement scans ReportData once; chunks keep under SQLite's bound-parameter limit.
        # Rows come grouped by series, so each series is split off whole, without a Python
        # step per row: an annual hourly series has 8760 of them.
        for start in range(0, len(indexes), _MAX_PARAMS):
            chunk = indexes[start : start + _MAX_PARAMS]
            placeholders = ",".join("?" * len(chunk))
            cur.execute(
                "SELECT rd.ReportDataDictionaryIndex, rd.TimeIndex, rd.Value FROM ReportData rd "  # noqa: S608
                f"WHERE rd.ReportDataDictionaryIndex IN ({placeholders}) "
                "ORDER BY rd.ReportDataDictionaryIndex, rd.TimeIndex",
                chunk,
            )
            for index, rows in groupby(cur, key=itemgetter(0)):
                _, time_indexes, values = zip(*rows, strict=True)
                if not times.keys() >= set(time_indexes):
                    # Warmup rows, or rows without a Time row: skip them as a join would.
                    kept = [(t, v) for t, v in zip(time_indexes, values, strict=True) if t in times]
                    time_indexes = tuple(t for t, _ in kept)
                    values = tuple(v for _, v in kept)
                columns[index] = (time_indexes, values)
        return columns

    @staticmethod
    def _no_environment_message(name: str) -> str:
        """Why *name* has no data in a run that simulated no environment, and what to do about it."""
        return (
            f"Variable '{name}' has no data: EnergyPlus simulated no environment in this run. "
            "An annual run (annual=True) needs a RunPeriod in the model; a design-day run needs "
            "SizingPeriod objects and SimulationControl's 'Run Simulation for Sizing Periods' set to Yes. "
            "The .err file says what EnergyPlus skipped."
        )

    def _find_variable(
        self, variable_name: str, key_value: str, frequency: str | None
    ) -> tuple[int, str, str, str, str]:
        """Resolve one ``ReportDataDictionary`` row: ``(index, name, key, units, raw frequency)``.

        Raises:
            ResultLookupError: If no row, or more than one, matches.
        """
        cur = self._conn.cursor()
        cur.execute(
            "SELECT ReportDataDictionaryIndex, Name, COALESCE(KeyValue, ''), COALESCE(Units, ''), "
            "COALESCE(ReportingFrequency, '') FROM ReportDataDictionary "
            "WHERE Name = ? COLLATE NOCASE ORDER BY ReportDataDictionaryIndex",
            (variable_name,),
        )
        rows: list[tuple[int, str, str, str, str]] = cur.fetchall()
        if not rows:
            cur.execute("SELECT DISTINCT Name FROM ReportDataDictionary")
            names = [str(r[0]) for r in cur.fetchall()]
            close = closest_names(variable_name, names, n=3)
            msg = f"Variable '{variable_name}' is not in this run's output."
            msg += did_you_mean(close)
            msg += " Request it with an Output:Variable (or Output:Meter) object; list_variables() shows what was reported."
            raise ResultLookupError(msg, suggestions=close)
        return resolve_series(
            rows,
            variable_name,
            key_value,
            frequency,
            name_of=lambda row: row[1],
            key_of=lambda row: row[2],
            frequency_of=lambda row: row[4],
            frequency_matches=lambda row, wanted: (
                wanted in (row[4].casefold(), FREQUENCY_MAP.get(row[4], row[4]).casefold())
            ),
            not_found_hint="",
        )

    def get_tabular_data(
        self,
        report_name: str | None = None,
        table_name: str | None = None,
        row_name: str | None = None,
        column_name: str | None = None,
        report_for: str | None = None,
    ) -> list[TabularRow]:
        """Retrieve tabular report data.

        Args:
            report_name: Optional filter by report name.
            table_name: Optional filter by table name.
            row_name: Optional filter by row label.
            column_name: Optional filter by column label.
            report_for: Optional filter by report scope (e.g. ``"Entire Facility"``).

        Returns:
            List of TabularRow entries matching the filters. With no filter, every row, or an
            empty list when the database holds no tabular reports.

        Raises:
            ResultLookupError: A ``KeyError`` subclass, if filters are given and no row matches:
                it names the first filter that matches nothing (in the order report, report_for,
                table, row, column) with the closest spellings, or, when the database holds no
                tabular report at all, says how to have EnergyPlus write them.
        """
        query = (
            "SELECT ReportName, ReportForString, TableName, RowName, "
            "ColumnName, Units, Value "
            "FROM TabularDataWithStrings"
        )
        conditions: list[str] = []
        params: list[str] = []

        if report_name is not None:
            conditions.append("ReportName = ?")
            params.append(report_name)
        if table_name is not None:
            conditions.append("TableName = ?")
            params.append(table_name)
        if row_name is not None:
            conditions.append("RowName = ?")
            params.append(row_name)
        if column_name is not None:
            conditions.append("ColumnName = ?")
            params.append(column_name)
        if report_for is not None:
            conditions.append("ReportForString = ?")
            params.append(report_for)

        if conditions:
            query += " WHERE " + " AND ".join(conditions)

        cur = self._conn.cursor()
        cur.execute(query, params)

        rows = [
            TabularRow(
                report_name=row[0],
                report_for=row[1],
                table_name=row[2],
                row_name=row[3],
                column_name=row[4],
                units=row[5],
                value="" if row[6] is None else str(row[6]).strip(),
            )
            for row in cur.fetchall()
        ]
        if not rows and conditions:
            # A filter that matches nothing is a misspelling far more often than an empty report.
            given = {
                "ReportName": ("report", report_name),
                "ReportForString": ("report_for", report_for),
                "TableName": ("table", table_name),
                "RowName": ("row", row_name),
                "ColumnName": ("column", column_name),
            }
            self._raise_tabular_not_found({
                column: (label, value) for column, (label, value) in given.items() if value is not None
            })
        return rows

    def get_tabular_value(
        self,
        report_name: str,
        table_name: str,
        row_name: str,
        column_name: str,
        report_for: str = "Entire Facility",
    ) -> str:
        """Retrieve a single tabular cell value.

        Convenience wrapper around [get_tabular_data][idfkit.simulation.parsers.sql.SQLResult.get_tabular_data] that returns
        exactly one cell value. For a number, use
        [get_tabular_float][idfkit.simulation.parsers.sql.SQLResult.get_tabular_float].

        Args:
            report_name: Report name (e.g. ``"AnnualBuildingUtilityPerformanceSummary"``).
            table_name: Table name (e.g. ``"End Uses"``).
            row_name: Row label (e.g. ``"Heating"``).
            column_name: Column label (e.g. ``"Electricity"``).
            report_for: Report scope (default ``"Entire Facility"``).

        Returns:
            The cell text, with surrounding whitespace stripped.

        Raises:
            ResultLookupError: A ``KeyError`` subclass, if no row matches (naming the
                first argument that matches nothing, with the closest spellings) or
                if several rows match.
        """
        return self._get_tabular_row(report_name, table_name, row_name, column_name, report_for).value

    def get_tabular_float(
        self,
        report_name: str,
        table_name: str,
        row_name: str,
        column_name: str,
        report_for: str = "Entire Facility",
    ) -> float:
        """Retrieve a single tabular cell value as a float.

        Looks the cell up as [get_tabular_value][idfkit.simulation.parsers.sql.SQLResult.get_tabular_value]
        does, then parses it with [TabularRow.as_float][idfkit.simulation.parsers.sql.TabularRow.as_float].

        Args:
            report_name: Report name (e.g. ``"AnnualBuildingUtilityPerformanceSummary"``).
            table_name: Table name (e.g. ``"End Uses"``).
            row_name: Row label (e.g. ``"Heating"``).
            column_name: Column label (e.g. ``"Electricity"``).
            report_for: Report scope (default ``"Entire Facility"``).

        Returns:
            The numeric value of the cell.

        Raises:
            ResultLookupError: A ``KeyError`` subclass, if no row matches or several rows match,
                as for ``get_tabular_value``.
            ValueError: If the cell is not numeric; the message names the cell and quotes its text.
        """
        return self._get_tabular_row(report_name, table_name, row_name, column_name, report_for).as_float()

    def _get_tabular_row(
        self,
        report_name: str,
        table_name: str,
        row_name: str,
        column_name: str,
        report_for: str,
    ) -> TabularRow:
        """Return the one row matching all five arguments.

        Raises:
            ResultLookupError: If no row matches (naming the argument that matches nothing),
                or if several rows match.
        """
        # Raises, naming the argument that matches nothing, when no row matches.
        rows = self.get_tabular_data(
            report_name=report_name,
            table_name=table_name,
            row_name=row_name,
            column_name=column_name,
            report_for=report_for,
        )
        if len(rows) > 1:
            msg = (
                f"Multiple rows found ({len(rows)}): report='{report_name}', table='{table_name}', "
                f"row='{row_name}', column='{column_name}', report_for='{report_for}'"
            )
            raise ResultLookupError(msg)
        return rows[0]

    def _raise_tabular_not_found(self, filters: dict[str, tuple[str, str]]) -> NoReturn:
        """Name the first of *filters* (column -> (label, value)) that matches nothing, with its spellings.

        Raises:
            ResultLookupError: Always.
        """
        cur = self._conn.cursor()
        cur.execute("SELECT 1 FROM TabularDataWithStrings LIMIT 1")
        if cur.fetchone() is None:
            raise ResultLookupError(_NO_TABULAR_REPORTS, available=[])
        conditions: list[str] = []
        params: list[str] = []
        scope = ""
        for column, (label, value) in filters.items():
            where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
            cur.execute(f"SELECT DISTINCT {column} FROM TabularDataWithStrings{where}", params)  # noqa: S608
            options = sorted(str(r[0]) for r in cur.fetchall() if r[0] is not None)
            if value not in options:
                close = closest_names(value, options, n=3)
                msg = f"No tabular {label} '{value}'{scope}." + did_you_mean(close)
                hint = "list_reports() lists them all" if label == "report" else f"Available: {listing(options)}"
                msg = f"{msg} {hint}."
                raise ResultLookupError(msg, suggestions=close, available=options)
            conditions.append(f"{column} = ?")
            params.append(value)
            scope = f" in {label} '{value}'" if not scope else f"{scope}, {label} '{value}'"
        msg = "No tabular data found for " + ", ".join(f"{label}='{value}'" for label, value in filters.values())
        raise ResultLookupError(msg)  # pragma: no cover -- every filter matched, so a row exists

    def list_variables(self) -> list[VariableInfo]:
        """List all available variables in the database.

        Each entry's ``name``, ``key_value`` and ``frequency`` can be passed
        straight to [get_timeseries][idfkit.simulation.parsers.sql.SQLResult.get_timeseries];
        a meter's ``key_value`` is ``""``.

        Returns:
            List of VariableInfo entries describing each variable.
        """
        cur = self._conn.cursor()
        cur.execute(
            "SELECT Name, COALESCE(KeyValue, ''), COALESCE(ReportingFrequency, ''), COALESCE(Units, ''), "
            "IsMeter, COALESCE(Type, '') FROM ReportDataDictionary ORDER BY ReportDataDictionaryIndex"
        )

        return [
            VariableInfo(
                name=str(row[0]),
                key_value=str(row[1]),
                frequency=FREQUENCY_MAP.get(str(row[2]), str(row[2])),
                units=str(row[3]),
                is_meter=bool(row[4]),
                variable_type=str(row[5]),
            )
            for row in cur.fetchall()
        ]

    def list_environments(self) -> list[EnvironmentInfo]:
        """List all environment periods in the database.

        Returns:
            List of EnvironmentInfo entries describing each period (e.g.
            design days and run periods).
        """
        cur = self._conn.cursor()
        cur.execute(
            "SELECT EnvironmentPeriodIndex, EnvironmentName, EnvironmentType "
            "FROM EnvironmentPeriods ORDER BY EnvironmentPeriodIndex"
        )
        return [EnvironmentInfo(index=row[0], name=str(row[1]), environment_type=row[2]) for row in cur.fetchall()]

    def list_reports(self) -> list[str]:
        """List all available tabular report names.

        Returns:
            Sorted list of unique report names. Empty when the database holds no tabular
            report: EnergyPlus writes them only for a model with ``Output:Table:SummaryReports``
            (``idfkit.simulation.prep_outputs`` adds one) and an ``Output:SQLite`` whose option is
            ``SimpleAndTabular``.
        """
        cur = self._conn.cursor()
        cur.execute("SELECT DISTINCT ReportName FROM TabularDataWithStrings ORDER BY ReportName")
        return [row[0] for row in cur.fetchall()]

    def to_dataframe(
        self,
        variable_name: str,
        key_value: str = "*",
        frequency: str | None = None,
        environment: Environment | None = None,
    ) -> pd.DataFrame:
        """Retrieve a time series as a pandas DataFrame.

        This is a convenience wrapper around [get_timeseries][idfkit.simulation.parsers.sql.SQLResult.get_timeseries] that
        directly returns a DataFrame.

        Args:
            variable_name: The output variable name.
            key_value: The key value (case-insensitive). The default ``"*"``
                works only when the variable is reported for a single key
                (e.g. site variables and meters); pass the zone or object
                name otherwise.
            frequency: Optional frequency filter. Required when the variable
                is reported at more than one frequency.
            environment: Which environments to read: ``None`` (default) for the
                run periods, or the design days when the run has none;
                ``"annual"``, ``"sizing"`` or ``"all"`` to choose.

        Returns:
            A pandas DataFrame with a ``timestamp`` index.

        Raises:
            ImportError: If pandas is not installed.
            ResultLookupError: If the variable, key or frequency is not found,
                or if several keys or frequencies match (a ``KeyError``
                subclass, as in [get_timeseries][idfkit.simulation.parsers.sql.SQLResult.get_timeseries]).
        """
        ts = self.get_timeseries(variable_name, key_value, frequency, environment)
        return ts.to_dataframe()

    def component_sizes(self) -> list[ComponentSize]:
        """List every row of the ``ComponentSizes`` table, in table order.

        Returns:
            One [ComponentSize][idfkit.simulation.parsers.sql.ComponentSize] per sized value. Empty when
            the run sized nothing.
        """
        cur = self._conn.cursor()
        cur.execute(
            "SELECT ComponentSizesIndex, CompType, CompName, Description, Value, Units "
            "FROM ComponentSizes ORDER BY ComponentSizesIndex"
        )
        return [
            ComponentSize(
                index=int(row[0]),
                component_type=str(row[1] or ""),
                component_name=str(row[2] or ""),
                description=str(row[3] or ""),
                value=float(row[4]) if row[4] is not None else None,
                units=str(row[5] or ""),
            )
            for row in cur.fetchall()
        ]

    def errors(self) -> list[SQLErrorRow]:
        """List every message of the ``Errors`` table, in the order EnergyPlus reported them.

        Returns:
            One [SQLErrorRow][idfkit.simulation.parsers.sql.SQLErrorRow] per message, with its severity
            and occurrence count.
        """
        cur = self._conn.cursor()
        cur.execute("SELECT ErrorType, ErrorMessage, Count FROM Errors ORDER BY ErrorIndex")
        return [
            SQLErrorRow(
                severity=_severity_from_code(row[0]),
                message=str(row[1] or ""),
                count=_as_int(row[2], default=0),
            )
            for row in cur.fetchall()
        ]

    def zones(self) -> list[ZoneRow]:
        """List every zone of the ``Zones`` table with its multipliers, in zone order.

        Returns:
            One [ZoneRow][idfkit.simulation.parsers.sql.ZoneRow] per zone.
        """
        cur = self._conn.cursor()
        cur.execute("SELECT ZoneIndex, ZoneName, Multiplier, ListMultiplier FROM Zones ORDER BY ZoneIndex")
        return [
            ZoneRow(
                index=int(row[0]),
                name=str(row[1] or ""),
                multiplier=_as_int(row[2]),
                list_multiplier=_as_int(row[3]),
            )
            for row in cur.fetchall()
        ]

    def report_keys(self) -> list[VariableInfo]:
        """List the keys of every reported variable and meter, without reading any values.

        Reads the ``ReportDataDictionary`` table only and never ``ReportData``, so its cost does not
        grow with the length of the run or the number of time steps.

        Returns:
            One [VariableInfo][idfkit.simulation.parsers.sql.VariableInfo] per dictionary entry, in
            dictionary order.
        """
        cur = self._conn.cursor()
        cur.execute(
            "SELECT Name, KeyValue, ReportingFrequency, Units, IsMeter, Type "
            "FROM ReportDataDictionary ORDER BY ReportDataDictionaryIndex"
        )
        return [
            VariableInfo(
                name=str(row[0]),
                key_value=str(row[1] or ""),
                frequency=FREQUENCY_MAP.get(str(row[2]), str(row[2])),
                units=str(row[3] or ""),
                is_meter=bool(row[4]),
                variable_type=str(row[5]) if row[5] else "",
            )
            for row in cur.fetchall()
        ]

    def query(self, sql: str, parameters: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
        """Execute a raw SQL query.

        Args:
            sql: The SQL query string.
            parameters: Query parameters for parameterized queries.

        Returns:
            List of result tuples.
        """
        cur = self._conn.cursor()
        cur.execute(sql, parameters)
        return cur.fetchall()
