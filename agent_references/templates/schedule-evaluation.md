# Schedule evaluation

`idfkit.schedules` evaluates EnergyPlus schedules **without running a simulation**. Useful for visualisation, debugging, building parametric inputs, and any workflow where you need the value of a `Schedule:*` at a given timestamp.

## When to use

- You want to see what a `Schedule:Compact` resolves to at hour 14:00 on a Tuesday.
- You're plotting an annual schedule to confirm it matches expectations.
- You're synthesising schedules from a `numpy` array or a pandas `Series`.
- You're auditing a model to find every schedule it uses.

## Quick start

```python
--8<-- "agent_references/snippets/schedule-evaluation.py:quickstart"
```

## Core API

```python
--8<-- "agent_references/snippets/schedule-evaluation.py:core-api"
```

## Supported schedule types

The evaluator covers every standard EnergyPlus schedule type:

- `Schedule:Compact` (the most common)
- `Schedule:Year` + `Schedule:Week:Daily` / `Week:Compact` + `Schedule:Day:Hourly` / `Day:Interval` / `Day:List`
- `Schedule:Constant`
- `Schedule:File` (reads the CSV directly, with optional `FileSystem` for S3)

`ScheduleTypeLimits` is not applied: values come back as written, as EnergyPlus reads them (it only warns about values outside the limits). `validate_document` reports such values as `E012`.

If you hit an unsupported type, `UnsupportedScheduleType` is raised.

A `Schedule:Compact` that EnergyPlus refuses as fatal raises `MalformedScheduleError` from `evaluate()` and `values()` at any timestamp, instead of being extended or filled: a `Through:` must reach `12/31` (later `Through:` periods are allowed and ignored), every `For:` block must end at `Until: 24:00`, a `For:` must name a day type no earlier `For:` of its `Through:` has (`Weekdays` then `Monday` is a duplicate), and every field must be a keyword EnergyPlus reads (`Unitl: 18:00` and `Until: 8` are not). `compact_problems(sched)` (from `idfkit.schedules`) lists what is wrong without raising, and `validate_document` reports the same as `E011`. Day types a schedule leaves out (`For: Weekdays` alone) evaluate to `0.0` with a `UserWarning`: EnergyPlus only warns about them.

`For:` fields, and the `DayType List` fields of `Schedule:Week:Compact`, are matched as EnergyPlus matches them: by case-insensitive keyword substring, so `Weekday`, `Weekend`, `AllOtherDay`, `For:Weekdays` and `Weekdays,Holiday` all work. A `Schedule:Week:Compact` that names no day type, assigns one twice or leaves one out raises `MalformedScheduleError` (EnergyPlus stops on all three).

Other inputs EnergyPlus refuses raise `MalformedScheduleError` too: a `Schedule:Day:Interval` not ending at `24:00`; a `Schedule:Day:List` whose items do not fill the day exactly, or whose `Minutes per Item` does not divide 60; a `Schedule:Year` whose ranges leave a day out or give one twice (a Feb 29 no range names takes the week of Feb 28, and a range may end on `2/29` in any year); a `Schedule:File` with a non-numeric cell after `Rows to Skip at Top` (a header left unskipped), or evaluated on a day past its last row. A `Schedule:File` with fewer rows than `Number of Hours of Data` needs only warns, as EnergyPlus does, while the days evaluated have rows. Blank `Schedule:File` rows are skipped, as EnergyPlus skips them, with a warning because every later row moves up; a UTF-8 byte order mark is ignored.

## Single-timestamp evaluation

```python
--8<-- "agent_references/snippets/schedule-evaluation.py:single-timestamp"
```

`day_type` accepts `"normal"`, `"summer"`, `"winter"`, `"holiday"` and an explicit `DayType` enum.

## Annual values

```python
--8<-- "agent_references/snippets/schedule-evaluation.py:annual-values"
```

`values(sched, timestep=n)` returns the doubles EnergyPlus reports as `Schedule Value` at `n` timesteps per hour, bit for bit; a test holds it to EnergyPlus's own output. Value `i` stands for the `i`-th timestep, and EnergyPlus builds it from the schedule's minutes:

| Interpolation | Timestep value |
|---|---|
| `No` (default) | the timestep's **last** minute, so an `Until: 12:30` at hourly timesteps already shows the new value for 12:00–13:00 |
| `Average` | the mean of the timestep's minutes |
| `Linear` | the ramp at the timestep's last minute; the first `Until:` interval stays flat (EnergyPlus 26.1.0; 24.1.0 reports other `Linear` values) |

- `Interpolate:` applies to its own `For:` block. A day schedule's `Interpolate to Timestep` wins over the `interpolation=` argument, which only fills a blank field.
- A `Schedule:Day:List` and a `Schedule:File` build no ramp: under `Linear` they step, as under `No`. An hourly `Schedule:File` gives every timestep its hour's row, even under `Average`.
- A holiday, `CustomDay1` or `CustomDay2` replaces its weekday: with no `Holiday` entry, a holiday Monday takes the `AllOtherDays` (or `AllDays`) value, not the `Weekdays` one.
- A `RunPeriodControl:SpecialDays` of type `SummerDesignDay` or `WinterDesignDay` gives its dates that day schedule. A later `SpecialDays` overwrites the dates of an earlier one, and in a leap year a weekday rule (`Last Monday in May`) after February falls a day later than the calendar's, both as in EnergyPlus.
- Timestamps are standard time, as EnergyPlus reports them. With a `RunPeriodControl:DaylightSavingTime` in the document, every day of its period, special days included, reads the schedule one hour ahead, as EnergyPlus does. The day's last hour reads the next day's first: on EnergyPlus's leap-year calendar (Feb 28 reads Feb 29 in every year, Dec 31 reads Jan 1 of the same year), with the next date's day type, except on `end_date`, the run's last day, which keeps its own. Design-day `day_type` overrides (`"summer"`, `"winter"`) and a `Schedule:File` whose `Adjust Schedule for Daylight Savings` is `No` are not shifted; `daylight_saving=False` on `values()` or `evaluate()` gives clock values.
- EnergyPlus refuses `Interpolate: Yes`: no bundled schema (8.9 to 26.2) lists it. idfkit reads it as `Average`.
- `values()` refuses a `timestep` that does not divide the hour, as EnergyPlus does.
- `evaluate(sched, ts)` gives the value of the minute containing `ts`. Use `values()` with the model's `Timestep` to get what EnergyPlus reports.
- For a range of timestamps, call `values()` rather than `evaluate()` in a loop. For a `Schedule:Compact` it finds each day's rule once and computes each rule's timestep values once, where each `evaluate()` call parses special days and resolves the day again.

By default `values` returns a `list[float]`. For pandas:

```python
--8<-- "agent_references/snippets/schedule-evaluation.py:to-series"
```

## Plotting

```python
--8<-- "agent_references/snippets/schedule-evaluation.py:plotting"
```

These pick the default backend (matplotlib if `idfkit[plot]` is installed, plotly if `idfkit[plotly]`). Pass `backend="plotly"` or `backend="matplotlib"` to force.

## Building schedules programmatically

```python
--8<-- "agent_references/snippets/schedule-evaluation.py:build-programmatically"
```

`create_compact_schedule_from_values` is a one-shot way to take an array and emit a `Schedule:Compact` object — useful when you have hourly inputs from measurement data.

## Auditing schedule usage

```python
--8<-- "agent_references/snippets/schedule-evaluation.py:audit"
```

## Schedule:File

`Schedule:File` reads CSV data from disk (or S3 if you provide a `FileSystem`):

```python
--8<-- "agent_references/snippets/schedule-evaluation.py:schedule-file"
```

For batch workflows reuse a `ScheduleFileCache` to avoid re-reading the same CSV:

```python
--8<-- "agent_references/snippets/schedule-evaluation.py:schedule-file-cache"
```

## Holidays and special days

```python
--8<-- "agent_references/snippets/schedule-evaluation.py:holidays"
```

These functions read the document's `RunPeriodControl:SpecialDays` objects — idfkit does not bundle external holiday calendars. To use country-specific calendars, add the corresponding `SpecialDays` entries yourself (e.g. from the `holidays` PyPI package) before calling.

## Common mistakes

!!! failure "evaluating a schedule that references missing schedules"

    ```python
    # Compact schedule referencing "Building Occupancy" by name, but that schedule was deleted
    v = evaluate(sched, ts)                    # ScheduleReferenceError
    ```

!!! success "validate first"

    ```python
    --8<-- "agent_references/snippets/schedule-evaluation.py:mistake-broken-good"
    ```

!!! failure "previewing a schedule that does not cover the year"

    ```python
    # Through: 6/30 only, or a day ending at Until: 12:00: EnergyPlus stops on it
    v = evaluate(sched, ts)                    # MalformedScheduleError, not the last value carried on
    ```

!!! failure "assuming hourly when the schedule is sub-hourly"

    ```python
    arr = values(sched, year=2024)             # 8760 hourly values, even if EnergyPlus would interpolate at 15 minutes
    ```

!!! success "match the simulation timestep"

    ```python
    --8<-- "agent_references/snippets/schedule-evaluation.py:mistake-subhourly-good"
    ```

!!! failure "passing a date in a non-leap year for Feb 29"

    ```python
    v = evaluate(sched, datetime(2023, 2, 29, 10, 0))   # ValueError
    ```

!!! success "use a leap year or guard"

    ```python
    --8<-- "agent_references/snippets/schedule-evaluation.py:mistake-leap-good"
    ```

## Related

- [document-and-objects.md](document-and-objects.md) — `doc.add(Schedule:Compact, ...)` etc.
- [reference-tracking.md](reference-tracking.md) — finding what references a schedule.
- [result-parsing.md](result-parsing.md) — compare evaluated schedules against simulated `Schedule Value` outputs.
- API docs: [py.idfkit.com/schedules/](https://py.idfkit.com/schedules/)
