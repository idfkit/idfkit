# Result parsing

`SimulationResult` is what `simulate(...)` returns. It's a thin container over the EnergyPlus output directory with typed accessors for the SQLite, CSV, ESO/MTR, HTML tabular, ERR, and RDD/MDD files. Use `result.sql` for almost everything — it's complete, queryable, and consistent across EnergyPlus versions. Reach for `result.eso` only when SQLite output wasn't produced, or when you want the fastest extraction of a few variables from a large `.eso`.

## When to use

- A simulation has completed and you want time series or tabular reports.
- You're aggregating results across a batch (peak loads, energy totals, comfort hours).
- You need to read the `.err` file to surface warnings/errors.
- You want available output variables before adding `Output:Variable` objects.
- You want everything a run reported about one model object (sizing, report rows, warnings), or to rank objects by a sized value — see [Results linked to objects](#results-linked-to-objects).

## Quick start

```python
--8<-- "agent_references/snippets/result-parsing.py:quickstart"
```

## What's on `SimulationResult`

| Accessor | Returns | Lazy? |
|---|---|---|
| `result.errors` | `ErrorReport` (always available) | Eager (parsed on construction). |
| `result.sql` | `SQLResult` | Lazy — opens the SQLite file on first access. |
| `result.csv` | `CSVResult` | Lazy. |
| `result.eso` / `result.mtr` | `ESOResult` | Lazy — dictionary parsed on access, variable data on `get_column`. |
| `result.html` | `HTMLResult` | Lazy. |
| `result.variables` | `OutputVariableIndex` | Lazy — parses `.rdd`/`.mdd`. |
| `result.sql_path` / `.err_path` / `.eso_path` / `.mtr_path` / `.csv_path` / `.html_path` / `.rdd_path` / `.mdd_path` | `Path | None` | Direct file paths. |
| `result.migration_report` | `MigrationReport | None` | Set if `auto_migrate=True`. |

The parsed accessors (and their `async_*` counterparts) never return `None`. When the file doesn't exist they raise `OutputNotFoundError` (a `FileNotFoundError`), whose message names the output object to add (`Output:SQLite`, `Output:VariableDictionary`, `readvars=True` for CSV, ...) or, for a failed run, points to `raise_for_status()` and the `.err` file. To test for a file without raising, check its path: `result.csv_path is None`. EnergyPlus may not produce CSV/HTML unless you asked for them in the IDF (`Output:Variable`, `Output:Table:SummaryReports`).

## Errors (always check first)

```python
--8<-- "agent_references/snippets/result-parsing.py:errors"
```

`simulate()` does not raise when EnergyPlus fails: the result has `success=False`, and `result.sql` may still open a partial database. `result.raise_for_status()` raises `SimulationError` for a failed run (the fatal and first severe messages and the `.err` path in its message, the result in `.result`) and returns the result otherwise; `await result.async_raise_for_status()` for an `async_fs` result. `errs.severe` and `errs.fatal` are separate tuples (properties, not methods). Treat a non-empty `errs.severe` as suspect even if EnergyPlus exited zero — many corrupt-output cases leave the file present but unreadable.

## Time series from SQLite

```python
--8<-- "agent_references/snippets/result-parsing.py:timeseries"
```

`get_timeseries` matches the variable name, key value and frequency case-insensitively. It must resolve to exactly one reported series, so the default `key_value="*"` works only for a variable reported for a single key (site `Environment` variables, a meter): for a per-zone variable it raises, listing the keys, rather than returning one zone at random. Pass `frequency` when the variable is reported at several (e.g. `"Hourly"` and `"Monthly"`); the error lists them. By default (`environment=None`) it reads the weather-file run period, falling back to the design days only when the run has no run period, so an annual run never mixes 48 design-day hours into its 8760. Pass `"sizing"` for the design days or `"all"` for both in run order; asking for an environment the variable has no data in raises `ResultLookupError`.

EnergyPlus does not index `ReportData` by variable, so every `get_timeseries` call scans the whole table (over a million rows for a one-zone annual run, much more for a large model). To read more than one or two series, use `sql.get_timeseries_many(series, environment=None)`: it resolves each item as `get_timeseries` would and reads them all in one scan, returning the results in order. `eso.get_columns(series, environment_index=None)` does the same for `.eso`/`.mtr` files.

Printing a series is safe: the repr of a `TimeSeriesResult` (and of an `ESOColumn`, `CSVColumn` or `CSVResult`) is a one-line summary, e.g. `TimeSeriesResult('Zone Air Temperature', 'SPACE1-1', units='C', frequency='Hourly', 8760 points, 2017-01-01 01:00 .. 2018-01-01 00:00, min 12.1, max 26.3)`. Read `.timestamps` and `.values` for the data.

Every lookup failure raises `ResultLookupError`, a `KeyError` subclass whose message names the closest variable, key or report spelling ("Did you mean ...?") and the keys reported. A variable missing from the database usually means you didn't add an `Output:Variable` for it in the IDF — see [Output variable discovery](#output-variable-discovery). `get_tabular_value` and `get_tabular_data` raise it too, naming the first of report, `report_for`, table, row and column that matches nothing (`get_tabular_data` called with no filter returns every row instead). When the database holds no tabular report at all, the message says so: EnergyPlus writes them only for a model with `Output:Table:SummaryReports` (`doc.add("Output:Table:SummaryReports", reports=[{"report_name": "AllSummary"}])`, or `prep_outputs(doc)`), and `list_reports()` is then `[]`. `get_timeseries` also raises it when EnergyPlus simulated no environment at all (`sql.list_environments() == []`), rather than returning an empty series.

```python
--8<-- "agent_references/snippets/result-parsing.py:lookup-errors"
```

## Tabular reports

```python
--8<-- "agent_references/snippets/result-parsing.py:tabular"
```

Cell values are typed `str`, with the whitespace EnergyPlus pads them with stripped. For a number use `TabularRow.as_float()` or `get_tabular_float(...)` (same arguments as `get_tabular_value`), not `float(...)` by hand: both raise `ValueError` naming the cell and quoting its text when the cell is not numeric (a date, a zone name, or empty), and `get_tabular_float` raises `ResultLookupError` for a lookup that matches no row or several, as `get_tabular_value` does.

`get_tabular_data` returns `list[TabularRow]`; there is no direct tabular-to-DataFrame helper. If you need a DataFrame, build one yourself: `pd.DataFrame([dataclasses.asdict(r) for r in rows])`. `SQLResult.to_dataframe` is for time-series variables only (see above).

To enumerate what's available:

```python
--8<-- "agent_references/snippets/result-parsing.py:enumerate"
```

## Raw SQL

For ad-hoc queries SQLResult exposes the underlying connection:

```python
--8<-- "agent_references/snippets/result-parsing.py:raw-sql"
```

The EnergyPlus SQLite schema is documented at [bigladdersoftware.com/epx/docs/](https://bigladdersoftware.com/epx/docs/) (the SQL Output sections).

## SQL readers

Four typed readers over SQLite tables that `get_tabular_data` and `get_timeseries` don't cover:

```python
--8<-- "agent_references/snippets/result-parsing.py:sql-readers"
```

| Method | Table | Returns |
|---|---|---|
| `component_sizes()` | `ComponentSizes` | `list[ComponentSize]`: `index`, `component_type`, `component_name` (upper case), `description`, `value` (`float \| None`), `units` |
| `errors()` | `Errors` | `list[SQLErrorRow]`: `severity` (`"info"`/`"warning"`/`"severe"`/`"fatal"`), `message` (with continuation lines), `count` |
| `zones()` | `Zones` | `list[ZoneRow]`: `index`, `name` (upper case), `multiplier`, `list_multiplier` |
| `list_variables()` | `ReportDataDictionary` | `list[VariableInfo]`: every variable and meter key. **Never reads `ReportData`**, so it is cheap on any run length |

## Results linked to objects

!!! warning "Experimental"

    `ResultIndex`, `classify_message` and `MESSAGE_KINDS` may change in a minor release. Pin idfkit if you build on them. A link's `confidence` says how far to trust it.

`ResultIndex.build(doc, result, *, run_revision, run_model_hash)` links a run's SQLite output to the objects of the document that was simulated: `ComponentSizes` rows, object rows of tabular reports, timeseries keys (names only — **`ReportData` values are never read**), and `Errors` messages. It needs `Output:SQLite` (raises `ValueError` without it).

```python
--8<-- "agent_references/snippets/result-parsing.py:link-build"
```

**Staleness.** The index belongs to one run. Build it right after the run, before editing — linking reads the document's names as they are now. After any edit, `index.is_fresh(doc)` is `False` (it compares `doc.revision`, plus the model text hash when you pass `model_hash=`); re-run and rebuild rather than reading old facts as if they described the new model.

```python
--8<-- "agent_references/snippets/result-parsing.py:link-fresh"
```

### One object: `for_object`

`for_object(ObjectKey(type, name))` returns `ObjectResults` (all fields empty when the run reported nothing). Fluid nodes use `ObjectKey("Node", name)`.

```python
--8<-- "agent_references/snippets/result-parsing.py:link-object"
```

| `ObjectResults` field | Holds |
|---|---|
| `facts` | `ResultFact`s: `source` (`"sizing"`/`"tabular"`/`"timeseries_stat"`), `metric` (snake case with units, e.g. `design_size_nominal_capacity_w`), `value`, `units`, `where` (`ComponentSizes#<i>` or `Report/Table/Row/Column`), `multiplier` (per-instance zone facts only, see below) |
| `messages` | `LinkedMessage`s **deduplicated by kind**: `occurrences` summed, `first_seen` (`"<environment> MM/DD HH:MM"` or `None`), `severity`, `kind`, `text` (first line), `objects` |
| `available_variables` | Output variable names recorded for it; fetch values with `result.sql.get_timeseries` |
| `neighbours` | `ObjectNeighbour`s one hop away over HVAC topology and references (max 20), each with its `top_fact` |
| `coverage` | The index's `Coverage` (see below) |

### Ranking: `objects_with`

```python
--8<-- "agent_references/snippets/result-parsing.py:link-rank"
```

### Zone multipliers

`fact.multiplier` is the `Zone` multiplier times its `ZoneList` multiplier, and it is set **only on facts whose value is per zone instance**:

| Fact | `multiplier` | To total over the building |
|---|---|---|
| A zone's or space's rows in `InputVerificationandResultsSummary` / `Zone Summary` and `Space Summary` (area, volume, wall and window area) | the multiplier | sum `value * multiplier` |
| A zone's sizing facts (`ComponentSizes`) | the multiplier | sum `value * multiplier` |
| Every other tabular fact, of a zone or of anything else | `None` | sum `value` as it is |
| Facts of objects that are not zones or spaces | `None` | sum `value` as it is |

EnergyPlus has already applied the multiplier in its energy and load tables: on a model with multipliers the zone rows of `SensibleHeatGainSummary` add up to its `Total Facility` row unmultiplied, while the `Zone Summary` areas add up to its `Total` row only once multiplied. So `value * (fact.multiplier or 1)` is right for every fact that has a rule. `None` is not a promise that a table is already multiplied: a few other tables also report per zone instance (the zone tables of `OutdoorAirDetails`, `LEEDsummary` `EAp2-1`), so check any other table against its own total row. Also filter on `where`: the same value can appear in more than one report (Zone Summary and Space Summary both carry area).

```python
--8<-- "agent_references/snippets/result-parsing.py:link-multiplier"
```

### Resolution, confidence and coverage

Every link is a `Resolution(key, rule, confidence, via)`. Rules run in order; the first that answers wins:

| Rule | Matches | Confidence |
|---|---|---|
| `exact` | the source names the type, and an object of that type has the name | `exact` |
| `typed` | known name; the variable/table/message context picks the type | `typed`; `convention` when a shared name falls back to the zone/loop or an `HVACTemplate:*`; `weak` when the context can't tell several types apart (the others are in `via`) |
| `zonelist_composite` | `"<ZONE> <OBJECT>"` — a load applied to every zone of a zone list; the zone is in `via` | `convention` (`weak` if the object type is ambiguous) |
| `space_to_zone` | `"<ZONE>_SPACE"` | `convention` |
| `mirrored_shading` | `"Mir-<SURFACE>"` | `convention` |
| `aggregate` | `Total`, `Total Facility`, `Whole Building`, … → `ObjectKey("Aggregate", raw)` | `convention` |
| `ideal_loads_suffix` | `"<ZONE> Ideal Loads Air System"` | `convention` |
| `ems_key` | the key of an `EnergyManagementSystem:OutputVariable` | `convention` |
| `substring` | longest known name inside the key | **always `weak`** |

Treat `weak` links as candidates to confirm, not facts. A key that looks like an object and that no rule answers is in `index.unresolved` as `(source, raw_key)`. `index.coverage` counts `resolved`/`unresolved` and lists the `uncovered` parts:

| `part.kind` | What was left out |
|---|---|
| `unlinked_result` | The items in `index.unresolved` |
| `skipped_table` | Rows of tabular tables that are not keyed by object (end uses, fuels, months: `AnnualBuildingUtilityPerformanceSummary`, most of `LEEDsummary`). `count` is the rows; `examples` are up to 3 `ObjectKey("Table", "<report>/<table>")`. These rows are not linked and not in `unresolved`; read them with `result.sql.get_tabular_data`. Nearly every run has this part, so `coverage.partial` is normally `True` |
| `no_tabular_data` | The database has no tabular reports (`Output:SQLite` is `Simple`, or no report was requested): no tabular facts at all. `count` is 0 |
| `hvac_template` | Objects expanded from `HVACTemplate:*` aren't in the model, so they link by convention or not at all |

An object whose name happens to be a report category (`Lighting`, `Electricity`) gets no facts from those tables: a table counts as keyed by object only when its rows, totals aside, are objects its report or table name supports.

```python
--8<-- "agent_references/snippets/result-parsing.py:link-coverage"
```

### Message catalogue

`index.messages` are classified by a catalogue of common EnergyPlus messages; `kind` is a stable dotted id, or `"other"`. Classify any text yourself with `classify_message`; `MESSAGE_KINDS` lists every `MessageKind` (`kind`, `pattern`, `hint`, `inspect`, `symptoms`).

```python
--8<-- "agent_references/snippets/result-parsing.py:message-catalogue"
```

## CSV (if `readvars=True`)

```python
--8<-- "agent_references/snippets/result-parsing.py:csv"
```

Prefer SQL — CSV is one shot per `Output:Variable`, while SQL is queryable.

**A CSV series spans every environment.** The CSV file carries no environment markers, so `get_column` returns the sizing design days *and* the run period joined end to end, in run order, and there is no argument to pick one. An annual sum, a peak, or a row-index-to-date mapping over `col.values` silently includes the design days. For a single environment, read `result.sql.get_timeseries(...)` (the run period by default; `environment="sizing"` for the design days) or `result.eso.get_column(..., environment_index=...)` (the last environment, normally the run period, by default).

## HTML tabular

```python
--8<-- "agent_references/snippets/result-parsing.py:html"
```

The HTML parser is mostly useful for surfacing reports that aren't in SQLite (rare in modern EnergyPlus). EnergyPlus writes column headers as `<td>`, so a table's first row becomes `header` and `rows` holds only data; `to_dict()` keys each row by its first cell.

## ESO / MTR time series

The `.eso` (Standard Output) and `.mtr` (Meter) files are EnergyPlus's native time-series format. `result.eso` and `result.mtr` return an `ESOResult` parsed by the same reader. Prefer SQLite when it's available; use ESO when it isn't, or to pull a handful of variables out of a very large file cheaply.

```python
--8<-- "agent_references/snippets/result-parsing.py:eso"
```

The reader is **lazy by design**: constructing it parses only the data dictionary, and `get_column(name, key)` runs a single byte-level scan that float-parses only the requested variable — so reading one variable from a large `.eso` doesn't pay to parse the whole file. Accessing `.columns` (or `from_file(..., eager=True)`) materializes every variable in one pass. `ESOColumn` exposes `.values`, `.timestamps`, and `.variable` (an `ESOVariable` with `.variable_name`/`.key_value`/`.units`/`.frequency`); timestamps use the reference year 2017, like the SQL reader. ESO carries no calendar year, so only the year differs from SQL — values and month/day/hour match exactly.

**Selecting an environment.** A file holds several environments — the sizing design days, then the weather run period. `get_column` returns the **last** one (the run period) by default. To target a specific design day, read `result.eso.environments` (a tuple of `ESOEnvironment`) and match `environment_index` to its `title` — EnergyPlus encodes no environment *type* in the ESO format, so the title (`"... ANN HTG 99% CONDNS DB"`, `"RUN PERIOD 1"`, …) is the discriminator. Each `ESOColumn.environment_index` cross-references back into `result.eso.environments`.

## Output variable discovery

If you want to know what variables you *could* report before adding `Output:Variable` objects, parse the RDD/MDD files. These list every variable EnergyPlus knows how to emit for the current model:

```python
--8<-- "agent_references/snippets/result-parsing.py:output-discovery"
```

To produce RDD/MDD, the IDF needs `Output:VariableDictionary, IDF;` (or `regular`). The `idfkit.simulation.prep_outputs` helper adds it for you, together with `Output:SQLite` and an `Output:Table:SummaryReports` requesting `AllSummary`, so `result.sql` and `result.html` are populated too. It skips any of the three the model already has:

```python
--8<-- "agent_references/snippets/result-parsing.py:prep-outputs"
```

## Reconstructing a result from a directory

If you've simulated outside Python (or cached the outputs), rebuild a `SimulationResult` from the run directory:

```python
--8<-- "agent_references/snippets/result-parsing.py:from-directory"
```

## Cleaning up (`cleanup` / `close` / context manager)

`simulate()` without an `output_dir` runs EnergyPlus in a new temporary directory, and nothing deletes it on its own: the accessors read their files from `run_dir` lazily. Use the result as a context manager, or call `result.cleanup()`, once you have read what you need:

```python
--8<-- "agent_references/snippets/result-parsing.py:closing"
```

`cleanup()` deletes `run_dir` only when idfkit created it (`result.owns_run_dir`); a caller's `output_dir`, a remote `fs=` directory and a cache entry are never touched. It first calls `close()`: `result.sql` holds an open SQLite connection, which on **Windows** locks `eplus.sql` and makes deleting the directory fail with `PermissionError [WinError 32]`. Both are idempotent. `close()` alone releases the connection and keeps the files; touching `result.sql` afterwards reopens it. The other accessors (`errors`, `csv`, `eso`, `html`, `variables`) read their files eagerly and hold no handles; an output not read before `cleanup()` can no longer be read. Async results support `async with` and `await result.async_cleanup()`.

## Plotting helpers

```python
--8<-- "agent_references/snippets/result-parsing.py:plotting"
```

Backends: matplotlib (default, requires `idfkit[plot]`) and plotly (requires `idfkit[plotly]`). Pick with `get_default_backend(...)` or pass `backend=` explicitly.

`plot_energy_balance` sums each end use's energy columns only (the `Water` volume column is left out) and labels the axis with the report's unit: `GJ` for SI, `kBtu` for IP. A report mixing kWh and kBtu is converted to the unit most cells use. A database without that report (no `Output:Table:SummaryReports`, or `Output:SQLite` not `SimpleAndTabular`) raises `ResultLookupError` saying how to add it, rather than drawing an empty chart.

## Common mistakes

!!! failure "guarding a parsed output with a None check"

    ```python
    if result.sql:                             # never None: raises OutputNotFoundError when there is no .sql
        df = result.sql.to_dataframe("Zone Mean Air Temperature", "Office")
    ```

!!! success "trust the runner's auto-injection, or test the path"

    ```python
    --8<-- "agent_references/snippets/result-parsing.py:mistake-sql-good"
    ```

!!! failure "assuming a variable exists"

    ```python
    ts = result.sql.get_timeseries("Zone Cooling Set Point Not Met Time", "Office")
    # KeyError if you didn't add Output:Variable for it
    ```

!!! success "add the output, or discover what's available"

    ```python
    --8<-- "agent_references/snippets/result-parsing.py:mistake-variable-good"
    ```

!!! failure "ignoring a failed run"

    ```python
    df = result.sql.to_dataframe("Zone Mean Air Temperature", "Office")
    # Garbage data — EnergyPlus terminated mid-simulation, SQLite was never finalised.
    ```

!!! success "gate on errors"

    ```python
    --8<-- "agent_references/snippets/result-parsing.py:mistake-errors-good"
    ```

!!! failure "summing per-instance zone facts without the multiplier"

    ```python
    total = sum(f.value for z in doc["Zone"] for f in index.for_object(ObjectKey("Zone", z.name)).facts
                if f.metric == "area_m2")
    # Undercounts every multiplied zone (and double-counts values reported in two tables)
    ```

!!! success "multiply by `fact.multiplier or 1` (it is set on per-instance rows only), and pick one report via `where`"

    ```python
    --8<-- "agent_references/snippets/result-parsing.py:link-multiplier"
    ```

## Related

- [simulation-execution.md](simulation-execution.md) — running simulations that produce these results.
- [hvac-topology.md](hvac-topology.md) / [model-graph.md](model-graph.md) — the connections `ObjectResults.neighbours` walks.
- API docs: [py.idfkit.com/simulation/parsers/](https://py.idfkit.com/simulation/parsers/)
