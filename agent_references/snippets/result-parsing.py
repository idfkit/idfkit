from __future__ import annotations

from idfkit import IDFDocument
from idfkit.simulation import ObjectKey, ResultIndex, SimulationResult, simulate

doc: IDFDocument = ...  # type: ignore[assignment]
result: SimulationResult = ...  # type: ignore[assignment]
index: ResultIndex = ...  # type: ignore[assignment]

# --8<-- [start:quickstart]
result = simulate(doc, "weather.epw")

# 1. Always check errors first: raise SimulationError if EnergyPlus failed
result.raise_for_status()
if result.errors.has_severe:  # a run can succeed with severe errors; read them
    print(result.errors.summary())

# 2. Time series
ts = result.sql.get_timeseries("Zone Mean Air Temperature", "Office", frequency="Hourly")
print(max(ts.values), ts.units)  # 27.3 'C'

# 3. Tabular reports (annual energy, sizing, …)
rows = result.sql.get_tabular_data(report_name="AnnualBuildingUtilityPerformanceSummary")
# --8<-- [end:quickstart]


# --8<-- [start:errors]
errs = result.errors  # ErrorReport
print(errs.summary())  # counts, then the fatal and first 3 severe messages
print(errs.summary(max_messages=10))  # quote more severe messages

if errs.has_severe:  # property, not method
    for msg in errs.severe:  # tuple[ErrorMessage, ...]
        print(msg.severity, msg.message)

for warn in errs.warnings:
    print(warn.message)
# --8<-- [end:errors]


# --8<-- [start:timeseries]
ts = result.sql.get_timeseries(
    variable_name="Zone Mean Air Temperature",
    key_value="Office",  # zone, surface, system name; "*" (default) only if one key is reported
    frequency="Hourly",  # optional filter
    environment=None,  # None = run period (design days only if no run period), "annual", "sizing", "all"
)
print(ts.units, len(ts.values))  # 'C' 8760
ts.timestamps  # tuple[datetime, ...]
ts.values  # tuple[float, ...]

# Pandas (requires idfkit[dataframes])
df = ts.to_dataframe()

# Several series: ONE scan of ReportData instead of one per get_timeseries call.
# Each item is a VariableInfo, a name, (name, key) or (name, key, frequency).
zone_temps = result.sql.get_timeseries_many([
    v for v in result.sql.list_variables() if v.name == "Zone Mean Air Temperature"
])
oat, office = result.sql.get_timeseries_many([
    "Site Outdoor Air Drybulb Temperature",
    ("Zone Mean Air Temperature", "Office", "Hourly"),
])
# --8<-- [end:timeseries]


# --8<-- [start:lookup-errors]
from idfkit.exceptions import ResultLookupError

try:
    ts = result.sql.get_timeseries("Zone Air Temperature")  # reported for every zone
except ResultLookupError as e:
    print(e)  # ... is reported for 6 keys (PLENUM-1, SPACE1-1, ...); pass key_value= to pick one.
    print(e.available)  # ('PLENUM-1', 'SPACE1-1', ...): the keys you can pass
ts = result.sql.get_timeseries("zone air temperature", "space1-1")  # case-insensitive
# --8<-- [end:lookup-errors]


# --8<-- [start:tabular]
# All rows of a single table
rows = result.sql.get_tabular_data(
    report_name="AnnualBuildingUtilityPerformanceSummary",
    table_name="End Uses",
)
for r in rows:
    print(r.row_name, r.column_name, r.value, r.units)  # value: str, padding stripped

# Single cell as text ("12.50") or as a number (12.5)
text = result.sql.get_tabular_value(
    report_name="AnnualBuildingUtilityPerformanceSummary",
    table_name="End Uses",
    row_name="Total End Uses",
    column_name="Electricity",
)
total: float = result.sql.get_tabular_float(
    report_name="AnnualBuildingUtilityPerformanceSummary",
    table_name="End Uses",
    row_name="Total End Uses",
    column_name="Electricity",
)

# A row's number; as_float() raises ValueError, naming the cell, for a text cell
electricity = {r.row_name: r.as_float() for r in rows if r.column_name == "Electricity"}
# --8<-- [end:tabular]


# --8<-- [start:enumerate]
for r in result.sql.list_reports():
    print(r)
for v in result.sql.list_variables():
    print(v.name, v.key_value, v.frequency, v.units)  # a meter's key_value is ""
    # Each entry can be passed straight back:
    series = result.sql.get_timeseries(v.name, key_value=v.key_value, frequency=v.frequency)
for e in result.sql.list_environments():
    print(e.environment_type, e.name)
# --8<-- [end:enumerate]


# --8<-- [start:raw-sql]
rows = result.sql.query(
    "SELECT KeyValue, AVG(Value) FROM ReportData "
    "JOIN ReportDataDictionary USING(ReportDataDictionaryIndex) "
    "JOIN Time USING(TimeIndex) "
    "WHERE Name = ? AND COALESCE(WarmupFlag, 0) = 0 "
    "GROUP BY KeyValue",
    ("Zone Mean Air Temperature",),
)
# --8<-- [end:raw-sql]


# --8<-- [start:sql-readers]
sql = result.sql
if sql:
    # ComponentSizes: every autosized value. Type and name come back as EnergyPlus wrote them.
    for size in sql.component_sizes():
        print(size.component_type, size.component_name, size.description, size.value, size.units)
        # Chiller:Electric CENTRAL CHILLER Design Size Nominal Capacity 38762.4 W

    # Errors table: severity is "info" | "warning" | "severe" | "fatal"; count sums recurrences.
    for row in sql.errors():
        if row.severity in ("severe", "fatal"):
            print(row.severity, row.count, row.message)

    # Zones table, with the multipliers EnergyPlus applied.
    for zone in sql.zones():
        print(zone.name, zone.multiplier * zone.list_multiplier)  # 'MID CENTER ZONE' 32

    # Every reported variable and meter key, from ReportDataDictionary only: no values are read,
    # so the cost does not grow with the run length. Fetch values with get_timeseries.
    for key in sql.list_variables():
        print(key.name, key.key_value, key.frequency, key.units, key.is_meter)
# --8<-- [end:sql-readers]


# --8<-- [start:link-build]
import hashlib

from idfkit import write_idf
from idfkit.simulation import ResultIndex

# Capture what was simulated BEFORE running: simulate() runs a copy, so doc.revision is unchanged.
run_revision = doc.revision
run_model_hash = hashlib.sha256(write_idf(doc).encode()).hexdigest()
result = simulate(doc, "weather.epw")  # needs Output:SQLite, which simulate() injects

# Build right after the run, before editing: linking reads the document's names as they are now.
index = ResultIndex.build(doc, result, run_revision=run_revision, run_model_hash=run_model_hash)
# Raises ValueError when the run has no SQLite output. A second call with the same run is cached.
# --8<-- [end:link-build]


# --8<-- [start:link-object]
from idfkit.simulation import LinkedMessage, ObjectKey, ObjectNeighbour, ObjectResults, ResultFact

coil: ObjectResults = index.for_object(ObjectKey("Coil:Heating:Water", "SPACE1-1 Zone Coil"))  # case-insensitive
coil.object  # ObjectKey in the model's spelling

facts: tuple[ResultFact, ...] = coil.facts
for fact in facts:  # sizing rows first, then object rows of tabular reports
    print(fact.source, fact.metric, fact.value, fact.units)  # sizing design_size_rated_capacity_w 4626.6 W
    print(fact.where)  # 'ComponentSizes#11' or 'EquipmentSummary/Heating Coils/SPACE1-1 ZONE COIL/...'

messages: tuple[LinkedMessage, ...] = coil.messages
for msg in messages:  # one per message kind, most severe first
    print(msg.severity, msg.kind, msg.occurrences, msg.first_seen, msg.text)

print(coil.available_variables)  # names of recorded output variables; values are NOT read
neighbours: tuple[ObjectNeighbour, ...] = coil.neighbours
for neighbour in neighbours:  # one hop over HVAC topology / references, at most 20
    print(neighbour.object, neighbour.top_fact)

# Fluid nodes are keyed by the pseudo-type "Node":
inlet = index.for_object(ObjectKey("Node", "SPACE1-1 Zone Coil Air In Node"))
# --8<-- [end:link-object]


# --8<-- [start:link-rank]
# Largest values of one metric across the model, largest first. Metrics are snake-case with units.
for key, fact in index.objects_with("design_size_nominal_capacity_w", top=5):
    print(key.object_type, key.name, fact.value, fact.units, fact.where)
# Chiller:Electric Central Chiller 38762.4 W ComponentSizes#125
# --8<-- [end:link-rank]


# --8<-- [start:link-multiplier]
# fact.multiplier = Zone multiplier x ZoneList multiplier, set only where the value is per zone
# instance: a zone's sizing facts and its Zone Summary / Space Summary rows. It is None on every
# other fact (energy and load tables are already multiplied), so `value * (multiplier or 1)` is
# the building's share either way. MultiStory.idf: 216 m2 unscaled, 1440 m2 with the multiplier.
floor_area = 0.0
for zone in doc["Zone"]:
    for fact in index.for_object(ObjectKey("Zone", zone.name)).facts:
        in_zone_summary = fact.where.startswith("InputVerificationandResultsSummary/Zone Summary/")
        if in_zone_summary and fact.metric == "area_m2" and isinstance(fact.value, float):
            floor_area += fact.value * (fact.multiplier or 1)
# --8<-- [end:link-multiplier]


# --8<-- [start:link-coverage]
cov = index.coverage
print(cov.resolved, cov.unresolved, cov.partial)  # 678 0 True
for part in cov.uncovered:  # "unlinked_result", "skipped_table", "no_tabular_data", "hvac_template"
    print(part.kind, part.count, part.reason)  # skipped_table 1062 These rows are in 152 tabular tables ...
for source, raw in index.unresolved:  # keys that looked like objects: ("timeseries", "SOME KEY"), ...
    print(source, raw)

# How each message link was made, and how far to trust it:
from idfkit.simulation import Resolution, UncoveredPart

unlinked: list[UncoveredPart] = [part for part in cov.uncovered if part.kind == "unlinked_result"]
for message in index.messages:
    links: tuple[Resolution, ...] = message.objects
    for link in links:
        print(link.key, link.rule, link.confidence, link.via)
        # ObjectKey('AirLoopHVAC', 'VAV Sys 1') typed typed ()
        if link.confidence == "weak":  # substring match or ambiguous name: confirm before acting
            pass
# --8<-- [end:link-coverage]


# --8<-- [start:link-fresh]
doc["Zone"][0].multiplier = 2  # any edit moves doc.revision
if not index.is_fresh(doc):  # compares the revision (and model_hash when given)
    result = simulate(doc, "weather.epw")  # facts describe the OLD model: re-run, then rebuild
    index = ResultIndex.build(doc, result, run_revision=doc.revision, run_model_hash="")

# Stronger check, when you also hash the model text:
fresh = index.is_fresh(doc, model_hash=hashlib.sha256(write_idf(doc).encode()).hexdigest())
# --8<-- [end:link-fresh]


# --8<-- [start:message-catalogue]
from idfkit.simulation import MESSAGE_KINDS, MessageKind, classify_message

kind: MessageKind | None
kind, named = classify_message('GetAirPathData: AirLoopHVAC="EVAP COOLER SYSTEM" has no Controllers.')
if kind:
    print(kind.kind)  # 'airloop.no_controllers'
    print(kind.hint)  # likely causes, one sentence
    print(kind.inspect)  # ('AirLoopHVAC:ControllerList', 'Controller:OutdoorAir', 'Controller:WaterCoil')
    print(kind.symptoms)  # () here; e.g. ('unmet_heating', 'unmet_cooling') for others
print(named)  # [('AirLoopHVAC', 'EVAP COOLER SYSTEM')] -- type is None when the message omits it

print([k.kind for k in MESSAGE_KINDS])  # 'sizing.zero_load', 'dxcoil.low_outlet_temp', ...
# --8<-- [end:message-catalogue]


# --8<-- [start:csv]
# Only available if you called simulate(..., readvars=True)
if result.csv_path is not None:  # result.csv raises OutputNotFoundError when there is no .csv
    csv = result.csv
    csv.timestamps  # tuple[str, ...]
    for col in csv.columns:  # each CSVColumn has parsed metadata
        print(col.variable_name, col.key_value, col.units)
    # One column per lookup: key_value= / frequency= are required when the variable is
    # reported for several keys or frequencies; a typo raises ResultLookupError (a KeyError).
    col = csv.get_column("Electricity:Facility")  # a meter, by its full name; it has no key
    # values span EVERY environment (design days, then run period): the CSV has no
    # environment markers. For the run period alone, use result.sql.get_timeseries(...)
    # or result.eso.get_column(..., environment_index=...).
    print(col.units, col.frequency, len(col.values))
# --8<-- [end:csv]


# --8<-- [start:html]
if result.html_path is not None:
    html = result.html
    for table in html.tables:
        print(table.report_name, table.title)
    # header is the column-header row; rows are the data rows below it.
    site = html.tablebyname("Site and Source Energy")
    if site:
        print(site.header)  # ['', 'Total Energy [GJ]', ...]
        print(site.to_dict()["Total Site Energy"]["Total Energy [GJ]"])
# --8<-- [end:html]


# --8<-- [start:eso]
# ESO time series — use when the model has no Output:SQLite, or to pull a few
# variables out of a large .eso fast. The reader parses the dictionary eagerly
# but the data lazily.
if result.eso_path is not None:
    eso = result.eso  # ESOResult
    # Lazy: a single scan that float-parses ONLY this variable. Like sql.get_timeseries,
    # it raises ResultLookupError (a KeyError) on a typo, with the closest names, and when
    # several keys or frequencies match: pass key_value= / frequency= then.
    col = eso.get_column("Zone Mean Air Temperature", "Office")
    print(col.variable.units, len(col.values))  # 'C' 8760
    col.values  # tuple[float, ...]
    col.timestamps  # tuple[datetime, ...]
    df = col.to_dataframe()  # requires idfkit[dataframes]

    # A file has several environments: the design days, then the run period.
    # get_column returns the LAST one (the run period) by default. To pick a
    # specific design day, map index -> title via .environments:
    for env in eso.environments:
        print(env.index, env.title)  # 0 '... ANN HTG ...'  1 '... ANN CLG ...'  2 'RUN PERIOD 1'
    htg = next(e.index for e in eso.environments if "HTG" in e.title)
    design_day_col = eso.get_column("Zone Mean Air Temperature", "Office", environment_index=htg)
    # And back the other way — a column tells you its environment:
    env = eso.environments[design_day_col.environment_index]

    # Several variables in ONE scan (get_column scans the file once per call):
    temp, oat_col = eso.get_columns([("Zone Mean Air Temperature", "Office"), "Site Outdoor Air Drybulb Temperature"])

    # Eager full parse:
    all_columns = eso.columns  # tuple[ESOColumn, ...] — every variable

# Meter files (.mtr) use the same reader:
if result.mtr_path is not None:
    mtr = result.mtr
    meter = mtr.get_column("Electricity:Facility")  # meters have no key value
# --8<-- [end:eso]


# --8<-- [start:output-discovery]
if result.rdd_path is not None:  # written only with Output:VariableDictionary
    idx = result.variables
    for v in idx.variables:
        if "Cooling" in v.name:
            print(v.name, v.key, v.frequency)
    for m in idx.meters:
        print(m.name)
# --8<-- [end:output-discovery]


# --8<-- [start:prep-outputs]
from idfkit.simulation import prep_outputs

prep_outputs(doc)  # adds Output:SQLite, Output:Table:SummaryReports (AllSummary), Output:VariableDictionary
result = simulate(doc, "weather.epw")
# --8<-- [end:prep-outputs]


# --8<-- [start:from-directory]
from idfkit.simulation import SimulationResult

result = SimulationResult.from_directory("/path/to/run", output_prefix="eplus")

# A run made with simulate(..., output_suffix="L") names its outputs eplusout.err,
# eplustbl.htm, ...; pass the same style so those names are tried first and a
# stale file another style left in a reused directory is not read instead.
legacy = SimulationResult.from_directory("/path/to/run", output_prefix="eplus", output_suffix="L")
# --8<-- [end:from-directory]


# --8<-- [start:closing]
# Without output_dir, simulate() runs in a temp dir that only cleanup() deletes.
# The with block calls it on exit: it closes the SQLite connection first (so the
# Windows file lock cannot block the delete), then removes the temp run_dir.
with simulate(doc, "weather.epw") as result:
    temps = result.sql.get_timeseries("Zone Mean Air Temperature", "Office")
# result.run_dir is gone here; values already read (temps) stay usable.

# With your own output_dir, the same block only closes: the directory is never deleted.
with simulate(doc, "weather.epw", output_dir="runs/baseline") as result:
    temps = result.sql.get_timeseries("Zone Mean Air Temperature", "Office")

# Equivalent without a context manager:
result = simulate(doc, "weather.epw")
try:
    temps = result.sql.get_timeseries("Zone Mean Air Temperature", "Office")
finally:
    result.cleanup()  # idempotent; result.close() alone keeps the directory
# --8<-- [end:closing]


# --8<-- [start:plotting]
from idfkit.simulation.plotting import (
    plot_temperature_profile,
    plot_energy_balance,
    plot_comfort_hours,
)

plot_temperature_profile(result.sql, zones=["Office"])
plot_energy_balance(result.sql)
plot_comfort_hours(result.sql, zones=["Office"])
# --8<-- [end:plotting]


# --8<-- [start:mistake-sql-good]
# simulate() injects Output:SQLite, so result.sql is there for every run it made.
# For a run read from disk, test the path; result.sql itself raises OutputNotFoundError,
# naming the output object to add, when there is no .sql file.
if result.sql_path is not None:
    df = result.sql.to_dataframe("Zone Mean Air Temperature", "Office")
# --8<-- [end:mistake-sql-good]


# --8<-- [start:mistake-variable-good]
doc.output_variables.add(
    key_value="*", variable_name="Zone Cooling Set Point Not Met Time", reporting_frequency="Hourly"
)
# Or check result.variables (after running with Output:VariableDictionary)
# --8<-- [end:mistake-variable-good]


# --8<-- [start:mistake-errors-good]
result.raise_for_status()  # SimulationError naming the cause and the .err path
if result.errors.has_severe:
    raise SystemExit(result.errors.summary())
df = result.sql.to_dataframe("Zone Mean Air Temperature", "Office")
# --8<-- [end:mistake-errors-good]
