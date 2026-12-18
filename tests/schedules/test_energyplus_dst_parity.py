"""idfkit's `values()` must equal EnergyPlus's `Schedule Value`, bit for bit, under daylight saving time.

`tests/fixtures/schedules/energyplus/dst/` holds three models built by `build_model()`: EnergyPlus 24.1.0's
`1ZoneUncontrolled` example run for a whole year at 4 timesteps per hour, with a
`RunPeriodControl:DaylightSavingTime` (`north_2023`: 2nd Sunday in March to 1st Sunday in November;
`south_2023` and `south_2024`: last Sunday in September to 1st Sunday in April, across the new year),
special days of every type (some overwriting earlier ones) and schedules whose values name the hour, the
day type and the date range they come from. `south_2024` ran on the Golden weather file with a Feb 29
copied from Feb 28 (`leap_weather()`), so that the run has a Feb 29.

`expected.json.gz` keeps EnergyPlus's values, read from its SQLite output, for the days where daylight
saving time, special days and the end of the year meet; `test_values_equal_energyplus` compares them
without EnergyPlus. `test_whole_year_equals_energyplus` (integration) reruns EnergyPlus and compares every
timestep of every model's year. Regenerate the fixture with `regenerate_fixture()`.
"""

from __future__ import annotations

import gzip
import json
import shutil
import sqlite3
import subprocess
from datetime import date, timedelta
from functools import cache
from pathlib import Path
from typing import Any

import pytest

from idfkit import load_idf
from idfkit.objects import IDFObject
from idfkit.schedules.evaluate import values

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "schedules" / "energyplus" / "dst"
TIMESTEP = 4
MODELS: dict[str, dict[str, Any]] = {
    "north_2023": {"year": 2023, "dst": ("2nd Sunday in March", "1st Sunday in November")},
    "south_2023": {"year": 2023, "dst": ("Last Sunday in September", "1st Sunday in April")},
    "south_2024": {"year": 2024, "dst": ("Last Sunday in September", "1st Sunday in April")},
}
SCHEDULE_TYPES = ("Schedule:Compact", "Schedule:Year", "Schedule:File", "Schedule:Constant")
# The days the trimmed fixture keeps: daylight saving starts and ends, special days, Feb 28/29 and the year end.
KEPT_DAYS = (
    (1, 1), (2, 27), (2, 28), (2, 29), (3, 1), (3, 11), (3, 12), (3, 13), (4, 1), (4, 2), (4, 3), (7, 3), (7, 4),
    (7, 10), (7, 11), (7, 19), (7, 20), (7, 21), (9, 23), (9, 24), (9, 25), (11, 4), (11, 5), (11, 6), (12, 24),
    (12, 25), (12, 30), (12, 31),
)  # fmt: skip


def _hours(offset: int) -> str:
    """`Until:` fields giving hour ``h`` (1-24) the value ``offset + h``."""
    return ", ".join(f"Until: {h:02d}:00, {offset + h}" for h in range(1, 25))


def _day_hourly(name: str, offset: int) -> str:
    return f"Schedule:Day:Hourly, {name}, Any Number, {', '.join(str(offset + h) for h in range(24))};\n"


def _week_daily(name: str, day: str) -> str:
    return f"Schedule:Week:Daily, {name}, {', '.join([day] * 12)};\n"


_DAY_NAMES = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")
_SPECIAL = ("Holiday", "CustomDay1", "CustomDay2", "SummerDesignDay", "WinterDesignDay")

SCHEDULES = "".join([
    "ScheduleTypeLimits, Any Number;\n",
    # The hour of the day, every day.
    f"Schedule:Compact, H, Any Number, Through: 12/31, For: AllDays, {_hours(0)};\n",
    # The day type: 1000 * (weekday + 1) or 100 * (special day type + 1), plus the hour.
    "Schedule:Compact, DAYTYPE, Any Number, Through: 12/31, "
    + ", ".join(
        [f"For: {d}, {_hours(1000 * (i + 1))}" for i, d in enumerate(_DAY_NAMES)]
        + [f"For: {d}, {_hours(100 * (i + 1))}" for i, d in enumerate(_SPECIAL)]
    )
    + ";\n",
    # The date range: Jan 1 (weekday or not), Feb 29 and Dec 31 have their own values.
    f"Schedule:Compact, DATES, Any Number, Through: 1/1, For: Weekdays, {_hours(10000)}, "
    f"For: AllOtherDays, {_hours(20000)}, Through: 2/28, For: AllDays, {_hours(0)}, "
    f"Through: 2/29, For: AllDays, {_hours(30000)}, Through: 12/30, For: AllDays, {_hours(0)}, "
    f"Through: 12/31, For: AllDays, {_hours(40000)};\n",
    # Sub-hourly steps shifted by DST: 07:10 and 12:40 fall inside 15-minute timesteps. (Not Linear:
    # EnergyPlus 24.1.0 interpolates it differently from the 26.1.0 that tests/fixtures/schedules/energyplus/
    # expected.json.gz, and idfkit, follow.)
    "Schedule:Compact, AVERAGE, Any Number, Through: 12/31, For: AllDays, Interpolate: Average, "
    "Until: 07:10, 0.2, Until: 12:40, 0.9, Until: 24:00, 0.05;\n",
    # Schedule:Year whose weeks end on Feb 29, or on Feb 28 (EnergyPlus then gives Feb 29 the Feb 28 week).
    _day_hourly("D_A", 10),
    _day_hourly("D_B", 50),
    _week_daily("W_A", "D_A"),
    _week_daily("W_B", "D_B"),
    "Schedule:Year, YEAR_FEB29, Any Number, W_A, 1, 1, 2, 29, W_B, 3, 1, 12, 31;\n",
    "Schedule:Year, YEAR_FEB28, Any Number, W_A, 1, 1, 2, 28, W_B, 3, 1, 12, 31;\n",
    # Schedule:Year -> Schedule:Week:Compact with special day types.
    _day_hourly("D_HOL", 300),
    _day_hourly("D_SUMMER", 400),
    _day_hourly("D_WEEKDAY", 500),
    _day_hourly("D_OTHER", 600),
    "Schedule:Week:Compact, W_C, For: Weekdays, D_WEEKDAY, For: Holiday CustomDay1, D_HOL, "
    "For: SummerDesignDay, D_SUMMER, For: AllOtherDays, D_OTHER;\n",
    "Schedule:Year, WEEK_COMPACT, Any Number, W_C, 1, 1, 12, 31;\n",
    # Schedule:File whose rows hold their own index: 365 days, 366 days, and one not adjusted for DST.
    "Schedule:File, FILE_365, Any Number, rows_8760.csv, 1, 0, 8760, Comma, No, 60, Yes;\n",
    "Schedule:File, FILE_366, Any Number, rows_8784.csv, 1, 0, 8784, Comma, No, 60, Yes;\n",
    "Schedule:File, FILE_NO_DST, Any Number, rows_8760.csv, 1, 0, 8760, Comma, No, 60, No;\n",
])

# Later definitions overwrite earlier ones (7/4 ends a Holiday), and day types are case-insensitive.
SPECIAL_DAYS = "".join(
    f"RunPeriodControl:SpecialDays, {name}, {start}, {duration}, {kind};\n"
    for name, start, duration, kind in (
        ("New Year", "1/1", 1, "Holiday"),
        ("Leap", "2/28", 1, "CustomDay1"),
        ("March", "3/1", 1, "Holiday"),
        ("DST North Start", "3/12", 1, "CustomDay2"),
        ("DST South End", "4/2", 1, "WinterDesignDay"),
        ("Overwritten", "7/4", 1, "CustomDay1"),
        ("Week", "7/1", 7, "Holiday"),
        ("Custom2", "7/10", 3, "CustomDay2"),
        ("Lower", "7/11", 1, "holiday"),
        ("Summer", "7/20", 1, "SummerDesignDay"),
        ("Winter", "7/21", 1, "WinterDesignDay"),
        ("DST South Start", "9/24", 1, "SummerDesignDay"),
        ("DST North End", "11/5", 1, "Holiday"),
        ("Christmas", "12/25", 1, "Holiday"),
        ("Year End", "12/31", 1, "CustomDay2"),
    )
)


def csv_files() -> dict[str, str]:
    """The Schedule:File data: each row holds its own index."""
    return {f"rows_{n}.csv": "".join(f"{i}\n" for i in range(n)) for n in (8760, 8784)}


def _replace(text: str, old: str, new: str) -> str:
    if text.count(old) != 1:
        msg = f"the example model no longer contains {old!r} once"
        raise RuntimeError(msg)
    return text.replace(old, new)


# Schedule:File's last field, Adjust Schedule for Daylight Savings, arrived in EnergyPlus 22.1: the IDD of
# 8.9.0-9.6.0 has no such field, and those releases refuse the object ("Object contains more field values than
# maximum number of IDD fields"). Their models keep the two files that follow daylight saving time, as every
# Schedule:File then did.
_SCHEDULE_FILE_DST_FIELD = (22, 1, 0)
# The first release whose whole-year Schedule Values idfkit reproduces: every release from 9.4.0 to 26.2.0 does.
_WHOLE_YEAR_PARITY = (9, 4, 0)


def schedules_for(version: tuple[int, int, int]) -> str:
    """`SCHEDULES` as EnergyPlus *version* reads it."""
    if version >= _SCHEDULE_FILE_DST_FIELD:
        return SCHEDULES
    lines = [ln for ln in SCHEDULES.splitlines(keepends=True) if not ln.startswith("Schedule:File, FILE_NO_DST,")]
    return "".join(ln.replace(", 60, Yes;", ", 60;") if ln.startswith("Schedule:File,") else ln for ln in lines)


def build_model(example: Path, name: str, version: tuple[int, int, int] = (24, 1, 0)) -> str:
    """The IDF text of model *name* for EnergyPlus *version*, from its ``1ZoneUncontrolled.idf`` at *example*."""
    spec = MODELS[name]
    year = spec["year"]
    text = _replace(example.read_text(), "  Timestep,4;", f"  Timestep,{TIMESTEP};")
    text = _replace(
        text,
        "    Yes,                     !- Run Simulation for Sizing Periods",
        "    No,                      !- Run Simulation for Sizing Periods",
    )
    start = text.index("  RunPeriod,")
    end = text.index(";", start) + 1
    text = text[:start] + f"  RunPeriod, Year, 1, 1, {year}, 12, 31, {year}, , No, No, No, Yes, Yes;" + text[end:]
    lines = [ln for ln in text.splitlines(keepends=True) if not ln.lstrip().startswith("Output:Variable")]
    dst_start, dst_end = spec["dst"]
    return (
        "".join(lines)
        + "\n"
        + schedules_for(version)
        + SPECIAL_DAYS
        + f"RunPeriodControl:DaylightSavingTime, {dst_start}, {dst_end};\n"
        + "Output:SQLite, Simple;\nOutput:Variable, *, Schedule Value, Timestep;\n"
    )


def leap_weather(weather: Path, out: Path) -> Path:
    """*weather* with Feb 29 copied from Feb 28 and its header marking a leap year, written to *out*."""
    lines = weather.read_text().splitlines(keepends=True)
    header, data = lines[:8], lines[8:]
    header[4] = "HOLIDAYS/DAYLIGHT SAVINGS,Yes,0,0,0\n"
    feb28 = [ln for ln in data if ln.split(",")[1:3] == ["2", "28"]]
    feb29 = [",".join([p[0], "2", "29", *p[3:]]) for p in (ln.split(",") for ln in feb28)]
    at = data.index(feb28[-1]) + 1
    out.write_text("".join(header + data[:at] + feb29 + data[at:]))
    return out


def simulate(
    install_dir: Path, executable: Path, name: str, run_dir: Path, version: tuple[int, int, int] = (24, 1, 0)
) -> tuple[Path, dict[str, list[float]]]:
    """Run model *name* in *run_dir* with EnergyPlus *version*; its IDF path and ``{SCHEDULE NAME: [value per
    timestep]}``."""
    run_dir.mkdir(parents=True, exist_ok=True)
    idf = run_dir / "in.idf"
    idf.write_text(build_model(install_dir / "ExampleFiles" / "1ZoneUncontrolled.idf", name, version))
    for file_name, text in csv_files().items():
        (run_dir / file_name).write_text(text)
    weather = install_dir / "WeatherData" / "USA_CO_Golden-NREL.724666_TMY3.epw"
    if MODELS[name]["year"] % 4 == 0:
        weather = leap_weather(weather, run_dir / "leap.epw")
    subprocess.run(  # noqa: S603
        [str(executable), "-w", str(weather), "-d", str(run_dir), str(idf)], check=True, capture_output=True
    )
    err = (run_dir / "eplusout.err").read_text()
    if "** Severe  **" in err or "**  Fatal  **" in err:
        raise RuntimeError(err)
    query = """
        SELECT d.KeyValue, r.Value FROM ReportData r
        JOIN ReportDataDictionary d ON d.ReportDataDictionaryIndex = r.ReportDataDictionaryIndex
        JOIN Time t ON t.TimeIndex = r.TimeIndex
        WHERE d.Name = 'Schedule Value' AND (t.WarmupFlag IS NULL OR t.WarmupFlag = 0)
        ORDER BY r.TimeIndex
    """
    result: dict[str, list[float]] = {}
    with sqlite3.connect(run_dir / "eplusout.sql") as con:
        for key, value in con.execute(query):
            result.setdefault(str(key).upper(), []).append(float(value))
    return idf, result


def _schedules(idf: Path) -> dict[str, IDFObject]:
    doc = load_idf(idf)
    return {obj.name.upper(): obj for kind in SCHEDULE_TYPES for obj in doc.get_collection(kind)}


def _days(year: int) -> list[date]:
    first = date(year, 1, 1)
    return [first + timedelta(days=i) for i in range((date(year, 12, 31) - first).days + 1)]


def regenerate_fixture() -> None:  # pragma: no cover - run by hand with EnergyPlus installed
    """Rewrite the fixture: each model's IDF and its EnergyPlus values on `KEPT_DAYS`."""
    import tempfile

    from idfkit.simulation import find_energyplus

    config = find_energyplus()
    FIXTURE.mkdir(parents=True, exist_ok=True)
    expected: dict[str, Any] = {"energyplus": ".".join(map(str, config.version)), "timestep": TIMESTEP, "models": {}}
    with tempfile.TemporaryDirectory() as tmp:
        for name in MODELS:
            idf, result = simulate(config.install_dir, config.executable, name, Path(tmp) / name)
            shutil.copy(idf, FIXTURE / f"{name}.idf")
            days = _days(MODELS[name]["year"])
            per_day = 24 * TIMESTEP
            kept: dict[str, dict[str, list[float]]] = {}
            for key, series in result.items():
                for i, day in enumerate(days):
                    if (day.month, day.day) in KEPT_DAYS:
                        kept.setdefault(key, {})[f"{day.month}/{day.day}"] = series[i * per_day : (i + 1) * per_day]
            expected["models"][name] = kept
    with gzip.open(FIXTURE / "expected.json.gz", "wt") as f:
        json.dump(expected, f, separators=(",", ":"))


@cache
def _expected() -> dict[str, Any]:
    with gzip.open(FIXTURE / "expected.json.gz", "rt") as f:
        data: dict[str, Any] = json.load(f)
    return data


@cache
def _fixture_schedules(name: str) -> dict[str, IDFObject]:
    return _schedules(FIXTURE / f"{name}.idf")


@pytest.fixture(scope="module")
def csv_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    directory = tmp_path_factory.mktemp("dst_csv")
    for file_name, text in csv_files().items():
        (directory / file_name).write_text(text)
    return directory


CASES = [(model, key) for model in MODELS for key in sorted(_expected()["models"][model])]


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize(("model", "key"), CASES, ids=[f"{m}-{k}" for m, k in CASES])
def test_values_equal_energyplus(model: str, key: str, csv_dir: Path) -> None:
    """Each kept day's values, evaluated as part of a whole-year run (a day's last hour reads the next day)."""
    year = MODELS[model]["year"]
    schedule = _fixture_schedules(model)[key]
    for day, want in _expected()["models"][model][key].items():
        month, dom = (int(p) for p in day.split("/"))
        start = date(year, month, dom)
        end = min(start + timedelta(days=1), date(year, 12, 31))
        got = values(
            schedule,
            year=year,
            timestep=TIMESTEP,
            start_date=(start.month, start.day),
            end_date=(end.month, end.day),
            base_path=csv_dir,
        )[: len(want)]
        mismatches = [(i, g, w) for i, (g, w) in enumerate(zip(got, want, strict=True)) if g != w]
        assert not mismatches, (
            f"{day}: {len(mismatches)} of {len(want)} differ, first (index, idfkit, EnergyPlus): {mismatches[:3]}"
        )


@pytest.mark.integration
@pytest.mark.slow
@pytest.mark.parametrize("model", list(MODELS))
def test_whole_year_equals_energyplus(model: str, tmp_path: Path) -> None:
    """Every timestep of the year, from a fresh EnergyPlus run, equals idfkit's whole-year `values()`."""
    from idfkit.simulation import find_energyplus

    try:
        config = find_energyplus()
    except Exception:
        pytest.skip("EnergyPlus not installed")
    if config.version < _WHOLE_YEAR_PARITY:
        pytest.skip(
            "whole-year parity holds from EnergyPlus 9.4.0: 9.0.1-9.3.0 read a DST day's last hour from hour 1 of "
            "the same day, not the next day (north_2023 DAYTYPE at 3/12 23:00 is 301, not 2001), 9.2.0 and 9.3.0 "
            "crash (SIGSEGV) in the southern runs, and 8.9.0 differs on every schedule"
        )
    idf, result = simulate(config.install_dir, config.executable, model, tmp_path, config.version)
    year = MODELS[model]["year"]
    for key, schedule in _schedules(idf).items():
        want = result[key]
        got = values(schedule, year=year, timestep=TIMESTEP, base_path=tmp_path)
        assert len(got) == len(want), key
        mismatches = [(i, g, w) for i, (g, w) in enumerate(zip(got, want, strict=True)) if g != w]
        assert not mismatches, f"{key}: {len(mismatches)} differ, first (index, idfkit, EnergyPlus): {mismatches[:3]}"
