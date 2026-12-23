# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- `polygon_intersection_parts_2d()` returned every separate piece of the overlap of two polygons,
  convex or concave ([#380](https://github.com/idfkit/idfkit/pull/380)).
- Schedule `values()` and `evaluate()` applied `RunPeriodControl:DaylightSavingTime`, reading a
  schedule an hour ahead on DST days and matching EnergyPlus 24.1 output bit for bit over whole years;
  `daylight_saving=False` gives clock values ([#381](https://github.com/idfkit/idfkit/pull/381)).
- `get_special_day_types()` returned the day type of each `RunPeriodControl:SpecialDays` date, a later
  entry overwriting an earlier one as in EnergyPlus ([#381](https://github.com/idfkit/idfkit/pull/381)).

### Changed

- `save_idf()` and `IDFWriter.write_to_file()` wrote UTF-8 instead of latin-1 for a document built in
  code, read from epJSON or read from an all-ASCII file; pass `encoding="latin-1"` for the old bytes
  ([#387](https://github.com/idfkit/idfkit/pull/387)).
- **Breaking:** `load_idf` raised `IDFParseError` on text between objects that is not one (`Zone Z0;`,
  a stray line) instead of dropping it, and read `Type;` as a fieldless object; with
  `strict_parsing=False` it warned and `load_idf_with_diagnostics` reported it ([#379](https://github.com/idfkit/idfkit/pull/379)).
- **Breaking:** `load_epjson` raised `IDFParseError` on a type or object whose value is not a JSON object
  instead of skipping it; with `strict_parsing=False` it warns ([#379](https://github.com/idfkit/idfkit/pull/379)).
- **Breaking:** `validate_document(object_types=...)` matched names case-insensitively and raised
  `UnknownObjectTypeError` for an unknown one instead of checking nothing ([#379](https://github.com/idfkit/idfkit/pull/379)).
- **Breaking:** `add()` refused a bad type, choice or range inside an extensible group, as it refuses
  one in a field; pass `validate=False` to store it ([#379](https://github.com/idfkit/idfkit/pull/379)).
- **Breaking:** `polygon_intersection_2d()` raised `ValueError` when the overlap falls apart into
  several pieces, instead of one ring glued by a bridge edge; use `polygon_intersection_parts_2d()`
  for those ([#380](https://github.com/idfkit/idfkit/pull/380)).
- `intersect_and_match()` left an overlap unmatched, and listed its surface in
  `MatchReport.fenestration_conflicts`, when a window or door would have landed on the interior
  fragment with no partner subsurface ([#380](https://github.com/idfkit/idfkit/pull/380)).
- `view_floor_plan(z_cut=...)` drew a section of only the zones that height cuts, instead of every
  storey's floor ([#380](https://github.com/idfkit/idfkit/pull/380)).
- **Breaking:** `create_block` and `ZonedBlock` raise `ValueError` for `custom_zones` without
  `zoning=ZoningScheme.CUSTOM`, where they were ignored; pass the CUSTOM scheme ([#380](https://github.com/idfkit/idfkit/pull/380)).
- **Breaking:** `set_wwr(orientation=...)` selects walls by the direction they face in the world, applying
  `Building.north_axis`, zone relative north and clockwise vertex entry, so a rotated model may glaze
  other walls ([#380](https://github.com/idfkit/idfkit/pull/380)).
- **Breaking:** schedule evaluation raises `MalformedScheduleError` on input EnergyPlus refuses: a
  Schedule:File with a non-numeric cell, an incomplete Day:Interval or Day:List, a Week:Compact with
  unassigned or duplicate day types, a Schedule:Year with missing or overlapping days ([#381](https://github.com/idfkit/idfkit/pull/381)).
- **Breaking:** `DesignDayManager.apply_to_model()` and `apply_ashrae_sizing()` raise
  `MissingDesignDaysError` (a `NoDesignDaysError`) when the DDY lacks a requested design day, and
  `ValueError` for an unknown percentile, before changing the model; they used to remove the model's
  design days and add only those found ([#382](https://github.com/idfkit/idfkit/pull/382)).
- **Breaking:** `IDFDocument.run()` raised `SimulationError` when EnergyPlus failed, as eppy's
  `run()` does, instead of returning a result with `success=False`; call `simulate()` to keep the
  result ([#383](https://github.com/idfkit/idfkit/pull/383)).
- **Breaking:** eppy's `get_referenced_object()` followed only the field's object-list, returning
  `None` instead of a same-named object of another type; `getrange()` raised `InvalidFieldError` for
  a field the type lacks instead of returning `{}` ([#383](https://github.com/idfkit/idfkit/pull/383)).
- `CORE_PERIMETER` zoning split a wing narrower than twice the perimeter depth into perimeter zones
  only, and a core cut in two into `Core_1`, `Core_2`, instead of one zone per story; footprints it
  already split kept the same zones ([#384](https://github.com/idfkit/idfkit/pull/384)).

### Fixed

- `simulate()`, `expand_objects()` and `migrate()` always handed EnergyPlus UTF-8, so a model with a
  non-ASCII name such as `Zürich` runs whether it was built in code or read from epJSON or a latin-1
  file ([#387](https://github.com/idfkit/idfkit/pull/387)).
- The ESO, CSV, HTML, ERR, RDD and MDD readers decoded UTF-8, so non-ASCII names in results are no
  longer garbled; `HTMLResult.from_file(encoding=)` defaults to detection
  ([#387](https://github.com/idfkit/idfkit/pull/387)).
- `save_idf()` left the file empty when a name could not be written in the encoding; it now raises
  `UnicodeEncodeError` before touching the file ([#387](https://github.com/idfkit/idfkit/pull/387)).
- `async_migrate()` failed on a UTF-8 file with a byte-order mark loaded with `preserve_formatting=True`
  ([#387](https://github.com/idfkit/idfkit/pull/387)).
- `save_idf(encoding="utf-8")` wrote the byte-order mark of a file read as latin-1 as three characters
  EnergyPlus refuses, and `expand_objects()` garbled every non-ASCII name when ExpandObjects cut a long
  one ([#387](https://github.com/idfkit/idfkit/pull/387)).
- `expand_objects()` returned EnergyPlus 8.9–9.4 models unexpanded and `simulate()` skipped their
  Slab and Basement preprocessors, because those releases' schemas record no IDD group ([#378](https://github.com/idfkit/idfkit/pull/378)).
- `IDFDocument.get_zone_surfaces()`, the simulation cache's file-field lookup and stub verification
  kept schemas alive in caches, so `SchemaManager.clear_cache()` could not free them ([#378](https://github.com/idfkit/idfkit/pull/378)).
- `migrate()` and `async_migrate()` raised `MigrationError` when a step's output was not at its target
  version (e.g. returned unchanged), instead of reporting success ([#379](https://github.com/idfkit/idfkit/pull/379)).
- `write_epjson` raised `DuplicateObjectError` for two objects of one type sharing a blank name instead
  of keeping only the last ([#379](https://github.com/idfkit/idfkit/pull/379)).
- `validate_document` reported a bad type, choice or range inside extensible groups (`E003`–`E008`,
  `vertices[2].vertex_z_coordinate`), and with `check_required_objects=True` warns (`W007`) about a
  missing `Building` or `GlobalGeometryRules` ([#379](https://github.com/idfkit/idfkit/pull/379)).
- Warnings that point at the caller's line skipped frames in sibling packages whose names start like
  idfkit's (`idfkit_mcp`), pointing past their code ([#379](https://github.com/idfkit/idfkit/pull/379)).
- A file whose version is newer than every bundled schema warned that the newest schema was used
  ([#379](https://github.com/idfkit/idfkit/pull/379)).
- `intersect_and_match()` compared surfaces in world coordinates, so zone origins and rotations
  under `Relative` geometry no longer paired the wrong walls; it also matched `Wall:Detailed`,
  `Floor:Detailed`, `RoofCeiling:Detailed` and concave (L- or U-shaped) surfaces ([#380](https://github.com/idfkit/idfkit/pull/380)).
- Fragments split by `intersect_and_match()` kept `space_name`, `view_factor_to_ground` and every
  other non-geometry field, and `MatchReport.unmatched_exteriors` counted surfaces with no coplanar
  neighbour ([#380](https://github.com/idfkit/idfkit/pull/380)).
- `polygon_intersection_2d()` intersected two concave polygons instead of returning `None`, and two
  clockwise convex ones ([#380](https://github.com/idfkit/idfkit/pull/380)).
- `view_model`, `view_exploded`, `view_normals` and `view_floor_plan` warned, naming them, about
  objects they could not draw instead of omitting them silently ([#380](https://github.com/idfkit/idfkit/pull/380)).
- `set_wwr` made each window `wwr` times its wall's area and inside it on gable and triangular walls,
  warning where none fits; it left non-exterior walls and doors alone and replaced simplified `Window`
  objects instead of adding beside them ([#380](https://github.com/idfkit/idfkit/pull/380)).
- `link_blocks` split the upper floor too, so a floor over several roofs links reciprocally and an
  overhang stays `Outdoors`; a fully covered roof is no longer left exposed, and overlaps it cannot link
  warn ([#380](https://github.com/idfkit/idfkit/pull/380)).
- Footprints given with a closing vertex (a GeoJSON ring) or a repeated vertex built a zero-area wall;
  those vertices are now dropped ([#380](https://github.com/idfkit/idfkit/pull/380)).
- `CUSTOM` zoning matched walls at T-junctions and warned when the zones do not tile the footprint;
  `air_boundary=True` created its `"Air Boundary"` construction when another one existed ([#380](https://github.com/idfkit/idfkit/pull/380)).
- `get_scene` reported a `Shading:Zone:Detailed` whose base surface is missing as unresolved
  (`base-surface-not-found`) instead of placing it in the world frame, and placed windows and zone
  shading on any base surface type, not only `BuildingSurface:Detailed` ([#380](https://github.com/idfkit/idfkit/pull/380)).
- Zone floor area, ceiling area, height and volume read `Wall:Detailed`, `Floor:Detailed`,
  `RoofCeiling:Detailed` and simplified floors, and `calculate_zone_volume` computed an open zone's
  volume as EnergyPlus 24.1 does, warning where EnergyPlus cannot ([#380](https://github.com/idfkit/idfkit/pull/380)).
- `rotate_building`, `scale_building` and `bounding_box` warned in `Relative` models whose zones have an
  origin or relative north, which they do not transform ([#380](https://github.com/idfkit/idfkit/pull/380)).
- `Schedule:Compact` and `Schedule:Week:Compact` matched day types as EnergyPlus does (`Weekday`,
  `For:Weekdays`, any case); duplicate or unknown `For:` fields and garbled `Until:` fields became
  `compact_problems` (`E011`), and unassigned day types warn ([#381](https://github.com/idfkit/idfkit/pull/381)).
- Schedule evaluation applied design-day `RunPeriodControl:SpecialDays`, resolved leap-year weekday
  rules, read a common year's Feb 28 last hour and a run's last hour, and ignored a Schedule:File
  byte-order mark, as EnergyPlus 24.1 does; the agent reference no longer claimed `ScheduleTypeLimits`
  resolution ([#381](https://github.com/idfkit/idfkit/pull/381)).
- Schedule evaluation raised on a `Schedule:Year` read at EnergyPlus 8.9–22.1, whose months and days
  parse as `1.0`, and on a `Schedule:File` before 22.1, which has no daylight-saving field ([#381](https://github.com/idfkit/idfkit/pull/381)).
- Thermal calculations ignored low-e coatings, gas mixtures, custom gases, green-roof soil and C-/F-factor
  constructions and gave SHGC 1.0 for spectral glazing; they computed these (so glazing U-values shifted),
  returned `None` for spectral glazing, raised for unusable custom-gas coefficients and warned when they
  skipped a layer ([#382](https://github.com/idfkit/idfkit/pull/382)).
- C-factor walls and F-factor floors got the R-value EnergyPlus 24.1 builds for them, soil and film
  allowances included, and `FILM_RESISTANCE["interior_floor"]` became 0.162, EnergyPlus's floor film
  ([#382](https://github.com/idfkit/idfkit/pull/382)).
- `gas_gap_resistance()` accepted a `GasProperties` or the new `GasMixture`, and `typical_gap_r_value()`
  no longer clamped outside 6–15 mm; its table is now `gas_gap_resistance()`, so it has no step at the
  table edges ([#382](https://github.com/idfkit/idfkit/pull/382)).
- `StationIndex.nearest(max_distance_km=...)` missed stations across the ±180° meridian and some near
  the poles ([#382](https://github.com/idfkit/idfkit/pull/382)).
- `HTMLResult` read the `Report:` and `For:` labels of EnergyPlus's real `eplustbl.htm`, so
  `for_string` was filled and `tablesbyreport()` grouped tables by their actual report ([#383](https://github.com/idfkit/idfkit/pull/383)).
- `CSVResult` stored `0.0` for blank cells, filling the Daily and Monthly columns of an hourly CSV
  with zeros; blanks are skipped and `CSVColumn.timestamps` dates each value ([#383](https://github.com/idfkit/idfkit/pull/383)).
- The simulation cache key ignored the EnergyPlus build and `output_prefix`, so a hit could return
  another build's results or files named for another prefix; the key also covers ExpandObjects, Slab
  and Basement ([#383](https://github.com/idfkit/idfkit/pull/383)).
- `result.errors` for a run with no `.err` file read as a clean report; it now sets
  `err_file_missing`, and `warmup_converged` is false when EnergyPlus reports a Severe
  `CheckWarmupConvergence` error ([#383](https://github.com/idfkit/idfkit/pull/383)).
- `idfkit check` read eppy's `newidfobject`, `getobject`, `popidfobject` and `removeallidfobjects`,
  and `"MATERIAL" in doc.idfobjects` was true for any schema type, as in eppy ([#383](https://github.com/idfkit/idfkit/pull/383)).

## [1.4.1] - 2026-12-18

### Changed

- `CORE_PERIMETER` zoning split L-, U-, H- and T-shaped footprints into a core and one perimeter zone
  per edge instead of one zone per story. When the perimeter depth leaves no single core, for example
  a wing narrower than twice the depth, the story stays one zone and a `UserWarning` says so
  ([#375](https://github.com/idfkit/idfkit/issues/375), [#376](https://github.com/idfkit/idfkit/pull/376)).

## [1.4.0] - 2026-12-17

### Added

- `doc.remove(obj)` deleted an object, as the native form of eppy's `removeidfobject`, which kept
  working ([#372](https://github.com/idfkit/idfkit/pull/372)).

### Changed

- `doc.add(obj)`, given an existing `IDFObject`, raises `TypeError` and names `addidfobject(obj)`
  as the call to use ([#372](https://github.com/idfkit/idfkit/pull/372),
  [#373](https://github.com/idfkit/idfkit/pull/373)).

### Fixed

- A removed object stayed linked to its document, so renaming it edited the objects that still named
  it; and a schedule added with `addidfobject` was missing from `schedules_dict`
  ([#372](https://github.com/idfkit/idfkit/pull/372)).

## [1.3.0] - 2026-11-22

### Added

- `idfkit.versioned.DocumentTypeTarget` and `ReleaseBound` named what `as_type=`, `since=` and `before=`
  took, and `idfkit.weather.GeocodingErrorKind` named `GeocodingError.kind`, where signatures had used
  private aliases ([#362](https://github.com/idfkit/idfkit/pull/362)).

### Changed

- `SQLResult.get_timeseries_many()` read many series from a large results file faster, with the same
  results, and `SQLResult` read a file's time steps once instead of at every call.
  ([#366](https://github.com/idfkit/idfkit/pull/366))
- The editor docstring of `add()` on a collection of an extensible type, such as
  `doc["Schedule:Compact"].add(...)`, showed a runnable Python example of filling its extensible
  group (`data=[{"field": "Through: 12/31"}, ...]`)
  ([#368](https://github.com/idfkit/idfkit/pull/368)).
- `schedules.values()` evaluated a `Schedule:Compact` many times faster, with identical results: it
  finds each day's rule once and computes each rule's timestep values once per call.
  ([#363](https://github.com/idfkit/idfkit/pull/363))

### Fixed

- Docstring cross-references, written as Sphinx roles that the API reference showed as raw text,
  became links ([#362](https://github.com/idfkit/idfkit/pull/362)).
- `values()` returned schedule values that differed from EnergyPlus's: `Interpolate: Average` ramped,
  `No` and `Linear` read the start of each timestep rather than its end, and `Schedule:File`
  interpolated between rows. They became EnergyPlus's `Schedule Value`, bit for bit.
  ([#367](https://github.com/idfkit/idfkit/pull/367))
- A holiday or custom day that a schedule gave no entry of its own took its weekday's value; it took
  the `AllOtherDays` (or `AllDays`) value, as in EnergyPlus ([#367](https://github.com/idfkit/idfkit/pull/367)).
- `values()` accepted a `timestep` that does not divide the hour and returned misaligned values; it
  raised `ValueError` ([#367](https://github.com/idfkit/idfkit/pull/367)).
- IDF files of `Table:OneIndependentVariable` and `Table:TwoIndependentVariables` (EnergyPlus 8.9 to
  9.1) labelled the second and later groups `!- X Value 1 2`; they read `!- X Value 2`
  ([#368](https://github.com/idfkit/idfkit/pull/368)).

## [1.3.0-rc.2] - 2026-11-20

### Added

- `save()` and `save_idf()` warned with `FormattingLossWarning` when overwriting the commented IDF
  file a document was read from without `preserve_formatting=True`, which drops its comments and
  re-sorts its objects. ([#346](https://github.com/idfkit/idfkit/pull/346))
- Surfaces with vertices read eppy's `area`, `azimuth`, `tilt`, `height`, `width` and `coords`, and
  eppy's field spellings such as `Vertex_1_Xcoordinate` were accepted. `InvalidFieldError` gained a
  `hint` that points eppy-only attributes to their idfkit replacement.
  ([#344](https://github.com/idfkit/idfkit/pull/344))
- `counter_clockwise_footprint()`, exported from `idfkit`, returned a footprint in the
  counter-clockwise order `create_block()` expects, reversing a clockwise one.
  ([#332](https://github.com/idfkit/idfkit/pull/332))
- `ValidationError.obj` held the object an issue was found on, and objects of types without a Name
  field printed by their first field (`HVACTemplate:Zone:IdealLoadsAirSystem(zone_name='B')`).
  ([#332](https://github.com/idfkit/idfkit/pull/332))
- `SQLResult.get_timeseries_many()` and `ESOResult.get_columns()` read several series in one scan of
  the file, where a loop of `get_timeseries()` or `get_column()` calls scanned it once per series.
  ([#337](https://github.com/idfkit/idfkit/pull/337))
- `SimulationCache` took `max_bytes=` to evict least-recently-used entries, and gained `prune()` and
  `size_bytes()`; entries no longer store a copy of the weather file. Eviction breaks hits read
  without an `output_dir`, whose `run_dir` is the entry: give runs you keep an `output_dir`.
  ([#337](https://github.com/idfkit/idfkit/pull/337))
- `SimulationResult.cached` told a cache hit from a fresh run, and `environment_days(model)` with
  `ProgressParser(environment_days=...)` gave a hand-built parser `percent` on EnergyPlus 26.1.
  ([#336](https://github.com/idfkit/idfkit/pull/336))
- `SimulationResult.raise_for_status()` (and `async_raise_for_status()`) raised `SimulationError` for a
  failed run, quoting the fatal and first severe messages and the `.err` path; `ErrorReport.summary()`
  quoted those messages too. ([#328](https://github.com/idfkit/idfkit/pull/328))
- `SearchResult.variants` and `SpatialResult.variants` listed a station's TMYx datasets newest first,
  `WeatherStation.dataset_years` and `station_key` told them apart and grouped them, and
  `newest_first()` sorted them; `get_timeseries(environment="all")` read every environment.
  ([#326](https://github.com/idfkit/idfkit/pull/326))
- `SimulationJob` took `auto_migrate=`, so `simulate_batch()` and `async_simulate_batch()` could
  migrate older models per job, as `simulate()` does.
  ([#325](https://github.com/idfkit/idfkit/pull/325))
- `plot_comfort_hours()` took `frequency=`, and read the hourly series when the zone temperature
  was reported at several frequencies. ([#325](https://github.com/idfkit/idfkit/pull/325))
- `load_idf()`, `load_epjson()` and `load_idf_with_diagnostics()` took `as_type=`, `since=` and
  `before=`, as `as_version()` does, and returned the document typed for that release or range,
  raising `TypeError` if the file was of another ([#309](https://github.com/idfkit/idfkit/pull/309)).
- `IDFCollection.add(name, **fields)` became the typed way to create an object:
  `doc.zones.add("Office", ceiling_height=3.0)` returned a `Zone`, its fields type-checked for the
  document's release and the schema's defaults and docs shown in signature help and hover
  ([#296](https://github.com/idfkit/idfkit/pull/296), [#297](https://github.com/idfkit/idfkit/pull/297)).
- Extensible groups got `TypedDict` item types (`BuildingSurfaceDetailedVerticesItem`), so `add()`
  and `update()` type-checked the keys and values of `vertices=[{...}]`
  ([#297](https://github.com/idfkit/idfkit/pull/297)).
- **Breaking:** `idfkit check` gained `C006`, an error on by default, for an object type, field
  name or choice value passed to `add()` that no target release has; a run that passed before could
  fail, so fix the name it suggests ([#296](https://github.com/idfkit/idfkit/pull/296),
  [#300](https://github.com/idfkit/idfkit/pull/300)).
- `idfkit check` became usable as a blocking CI gate: `# idfkit: ignore[RULE]` comments (`C005`
  flags unused ones), `--targets all`, `--since`/`--before`, a `[tool.idfkit.check]` table in
  `pyproject.toml`, directory paths and `--fail-on` ([#287](https://github.com/idfkit/idfkit/pull/287)).
- `idfkit check` started reading literal names passed to `get_collection`: `C003` (error) reported a
  name no target release has, and the opt-in `C004` suggested the typed `doc["Zone"]`
  ([#287](https://github.com/idfkit/idfkit/pull/287), [#288](https://github.com/idfkit/idfkit/pull/288)).
- `as_version(doc, since=..., before=...)` was added to narrow a document to a range of releases,
  with matching `IDFDocumentSince<release>` and `IDFDocumentBefore<release>` types in
  `idfkit.versioned` ([#283](https://github.com/idfkit/idfkit/pull/283)).
- `idfkit.versions.releases_between(since, before)` and `find_release(version)` were added
  ([#292](https://github.com/idfkit/idfkit/pull/292), [#295](https://github.com/idfkit/idfkit/pull/295)).
- `new_document(IDFDocumentV9_4)` created a model of that release, typed for it
  ([#290](https://github.com/idfkit/idfkit/pull/290)).
- `migrate()` and `async_migrate()` accepted a release's document type as `target_version` and
  typed the result for it; `idfkit.versioned.ReleaseDocumentT` was added for code generic over one
  release ([#285](https://github.com/idfkit/idfkit/pull/285)).
- `IDFCollection.referencing(name_or_object)` was added: the collection's objects that reference a
  name, typed as the collection's class ([#284](https://github.com/idfkit/idfkit/pull/284)).
- `validate_document` started warning (`W004`) about an `Output:Diagnostics`,
  `Output:Table:SummaryReports`, `OutdoorAir:NodeList` or `EnergyManagementSystem:GlobalVariable`
  with no (or only blank) entries, which IDF cannot write ([#279](https://github.com/idfkit/idfkit/pull/279)).
- The typed `doc.zones.add(...)` / `doc["Zone"].add(...)` took `validate=False`, as `doc.add()` does,
  to skip validation while type-checking the fields ([#304](https://github.com/idfkit/idfkit/pull/304)).
- `TabularRow.as_float()` and `SQLResult.get_tabular_float()` read a tabular cell as a number, raising
  `ValueError` naming the cell for non-numeric text.
  ([#347](https://github.com/idfkit/idfkit/pull/347))
- `simulate_batch()`, `async_simulate_batch()` and `async_simulate_batch_stream()` took `fail_fast=True`
  to stop at the first failed job: queued jobs never started, running EnergyPlus processes were killed,
  and the stopped jobs came back in `BatchResult.cancelled` (`SimulationResult.cancelled`), not raised.
  ([#351](https://github.com/idfkit/idfkit/pull/351))
- `set_default_constructions()` took `roof_construction=`, `floor_construction=` and
  `ceiling_construction=`, so roofs, floors and ceilings no longer had to share the wall
  construction; each falls back to `construction_name`.
  ([#354](https://github.com/idfkit/idfkit/pull/354))

### Changed

- The bundled `developing-with-idfkit` reference created objects through typed collections
  (`doc.zones.add(...)`), and its splitter, mixer and fan examples passed the required fields they
  had left out. ([#355](https://github.com/idfkit/idfkit/pull/355))
- **Breaking:** leaving a `with simulate(...) as result:` block deleted the temporary run directory
  idfkit made when no `output_dir` was given; pass `output_dir` to keep the files.
  `SimulationResult.cleanup()`, `async with` and `BatchResult.cleanup()` did the same, never
  touching a caller's directory. A run that raised deleted that directory at once.
  ([#350](https://github.com/idfkit/idfkit/pull/350))
- **Breaking:** `SimulationResult.sql`, `csv`, `eso`, `mtr`, `html` and `variables` (and their `async_*`
  forms) no longer returned `None`: a missing file raised `OutputNotFoundError` naming the output to add
  or the `.err` to read; test with `result.sql_path is None` instead.
  ([#348](https://github.com/idfkit/idfkit/pull/348))
- `TabularRow.value` (from `get_tabular_data()`) and `get_tabular_value()` returned the cell text without
  the whitespace EnergyPlus pads it with, and `""` instead of `None` for a NULL cell.
  ([#347](https://github.com/idfkit/idfkit/pull/347))
- `StationIndex.search()` ranked stations whose name starts with the query above those that contain it
  later on, so `"london"` lists London City and Gatwick before East London, South Africa. Name-match
  scores changed value; exact WMO matches still score 1.0.
  ([#353](https://github.com/idfkit/idfkit/pull/353))
- Every public module declared `__all__`, so `from idfkit.geometry import *` and autocompletion offered
  the module's API instead of its imports and internals (`Any`, `cast`, `math`, `logger`).
  ([#352](https://github.com/idfkit/idfkit/pull/352))
- **Breaking:** `add()` and, in a strict document, renaming refused a blank name on a type whose schema
  requires one (`ValidationFailedError`), and `validate_document` reported it; give the object its name
  when adding it. eppy's `newidfobject(type)` still creates the object nameless.
  ([#342](https://github.com/idfkit/idfkit/pull/342))
- pyright reported an undeclared name on an unnarrowed type whose releases differ (`AnyLights`) against
  `_NotAFieldInEveryRelease_TypoOrNarrowWithAsVersion`, since it may be a real field of some releases;
  load with `as_type=` to reach it. ([#342](https://github.com/idfkit/idfkit/pull/342))
- **Breaking:** in a strict document (the default), assigning a field or calling `update()` checked
  the value as `add()` does and raised `ValidationFailedError` for a wrong type, unlisted choice or
  out-of-range number; open with `strict=False` to store such values.
  ([#341](https://github.com/idfkit/idfkit/pull/341))
- **Breaking:** `SQLResult.get_tabular_data()` (and so `plot_energy_balance()`) raised
  `ResultLookupError` with the closest spellings when a filter matched nothing, or said to add
  `Output:Table:SummaryReports` when the database had no tabular reports, instead of returning `[]`;
  catch `ResultLookupError` where `[]` meant "not found".
  ([#341](https://github.com/idfkit/idfkit/pull/341))
- An object type another bundled release has (`Space` on 9.4, `Lights:Definition` on 26.1) was
  reported as missing from the document's release, with the release that added or removed it and how
  to reach one, instead of `Unknown object type` or a bare `AttributeError`.
  ([#341](https://github.com/idfkit/idfkit/pull/341))
- **Breaking:** `IDFDocument`'s stub dropped its catch-all `__getattr__`, so a misspelled accessor
  (`doc.zonez`) became a pyright/mypy error; raw spellings (`doc.zone`, `doc.Site_Location`) still
  resolved at run time but were untyped errors too: use `doc.zones` or `doc["Site:Location"]`.
  ([#340](https://github.com/idfkit/idfkit/pull/340))
- **Breaking:** `MigrationReport.migrated_model` was never `None`: a no-op migration returned a copy
  of the input, so `migrate(doc, version).migrated_model` was always a document; test
  `not report.steps` to detect a no-op. ([#340](https://github.com/idfkit/idfkit/pull/340))
- **Breaking:** `simulate()` and `async_simulate()` without `annual` or `design_day` refused a model
  with neither a `RunPeriod` nor a sizing period (as `new_document()` makes), naming the fix, where
  EnergyPlus reported success with no results; a non-document model raised `TypeError`.
  ([#340](https://github.com/idfkit/idfkit/pull/340))
- **Breaking:** NaN and infinity were refused: assignment, `add()` and `update()` raised
  `InvalidFieldError` naming the field, `validate_document()` reported `E003`, the writers raised
  `ValueError` instead of writing `nan`/`NaN`, and the loaders no longer read them as numbers. Fill
  missing values (`fillna`) before assigning. ([#346](https://github.com/idfkit/idfkit/pull/346))
- **Breaking:** `write_idf()` and `save_idf()` raised `ValueError` naming the object and field for a
  value holding `,`, `;` or `!`, which IDF cannot express, instead of writing a file that did not
  read back; rename it or save as epJSON. ([#345](https://github.com/idfkit/idfkit/pull/345))
- `save_idf()` kept a CRLF file's line endings, in edited and added objects too, and took `newline=`
  to choose them. ([#345](https://github.com/idfkit/idfkit/pull/345))
- **Breaking:** eppy-compatible `fieldvalues`/`fieldnames` took eppy's layout: type key first, then
  Name, eppy's spellings (`Outside_Layer`), extensible groups flattened and trailing blanks trimmed.
  Indexes shift by one, and `fieldnames` are no longer `obj.data` keys: read `obj.field_order` for those.
  ([#344](https://github.com/idfkit/idfkit/pull/344))
- `newidfobject()` accepted eppy's field spellings (`Specific_Heat=`) and no longer validated on
  creation, so eppy's create-blank-then-fill idiom works; pass `validate=True` to check at once.
  ([#343](https://github.com/idfkit/idfkit/pull/343))
- `migrate()` and `async_migrate()` reused an earlier migration of the same content with the same
  EnergyPlus install, held in memory, so repeated `auto_migrate=True` runs of one model skipped the
  transition binaries; `cache=False` and `clear_migration_cache()` opted out.
  ([#332](https://github.com/idfkit/idfkit/pull/332))
- **Breaking:** `load_epjson()` raised `IDFParseError` for a field no EnergyPlus release has, such as
  `ceiling_hieght`, naming the closest field; pass `strict_parsing=False` to keep such keys.
  ([#331](https://github.com/idfkit/idfkit/pull/331))
- **Breaking:** `load_epjson()` and `parse_epjson()` raised `IDFParseError` for an unknown object
  type, as `load_idf()` does, instead of loading it, and suggested the closest type; pass
  `strict_parsing=False` to skip such types. ([#330](https://github.com/idfkit/idfkit/pull/330))
- Removing an object kept the references pointing at its name: `get_referencing()` and
  `is_referenced()` reported the objects that still name it, and a later rename of a same-named object
  of another type reached them. ([#331](https://github.com/idfkit/idfkit/pull/331))
- **Breaking:** `set_default_constructions()` left windows and glass doors unset unless given
  `window_construction=`, since EnergyPlus refuses the opaque construction it had assigned them.
  ([#330](https://github.com/idfkit/idfkit/pull/330))
- `idfkit migrate` targeted the installed EnergyPlus by default instead of the newest bundled
  schema, and a chain the installation has no transition binary for failed before running any step.
  ([#330](https://github.com/idfkit/idfkit/pull/330))
- **Breaking:** `calculate_zone_floor_area()` and the other zone helpers, and the model views'
  `zones=`, raised `ObjectNotFoundError` (a `KeyError`) for an unknown zone instead of returning `0.0`
  or an empty figure, and `zones=` raised `TypeError` for a bare string; catch `KeyError` and pass
  `zones=[name]`. They also accepted a `Zone` object.
  ([#329](https://github.com/idfkit/idfkit/pull/329))
- **Breaking:** `evaluate()` and `values()` raised `MalformedScheduleError` for a `Schedule:Compact`
  not covering the year through `12/31` or a day through `Until: 24:00`, which EnergyPlus stops on;
  check `compact_problems()` first. `validate_document()` reported it (`E011`) and values outside
  `ScheduleTypeLimits` (`E012`). ([#329](https://github.com/idfkit/idfkit/pull/329))
- **Breaking:** `simulate(design_day=True)` and `async_simulate()` refused a model with no
  `SizingPeriod:DesignDay` before starting EnergyPlus, naming `DesignDayManager.apply_to_model()`
  and `apply_ashrae_sizing()` as the fix. ([#329](https://github.com/idfkit/idfkit/pull/329))
- **Breaking:** `HTMLTable` read the first row of an EnergyPlus table, whose headers are `<td>` cells,
  as its `header`, so `to_dict()` returned the data; `rows[0]` became the first data row.
  ([#335](https://github.com/idfkit/idfkit/pull/335))
- `simulate_batch()` and `async_simulate_batch()` raised `ValueError` up front when given `fs=` and a
  job without `output_dir`, instead of returning a failed result per job.
  ([#335](https://github.com/idfkit/idfkit/pull/335))
- A batch job refused before EnergyPlus ran carried the reason in `SimulationResult.refusal`, shown in
  its repr, `errors` and `raise_for_status()`, and read no stale files from `output_dir`; one that timed
  out still read its run's outputs.
  ([#335](https://github.com/idfkit/idfkit/pull/335), [#359](https://github.com/idfkit/idfkit/pull/359))
- Validation error `E009` quoted the reference as typed instead of uppercased, named the reference
  list it was looked up in and suggested the closest declared names.
  ([#328](https://github.com/idfkit/idfkit/pull/328))
- `SimulationResult`'s repr left out `stdout` and `stderr`.
  ([#328](https://github.com/idfkit/idfkit/pull/328))
- **Breaking:** `ESOResult.get_column()` and `CSVResult.get_column()` raised `ResultLookupError`
  (a `KeyError`) with the closest names, and when several keys or frequencies matched, as
  `SQLResult.get_timeseries()` does, instead of returning `None` or an arbitrary column; pass
  `key_value=` or `frequency=`. ([#334](https://github.com/idfkit/idfkit/pull/334))
- `SimulationJob` was typed to take a loaded document and any sequence of `extra_args`, and
  `simulate_batch(progress=)` a `BatchProgressCallback`; a path model, or a callback that cannot take
  the four keywords, raised `TypeError` before any job ran.
  ([#334](https://github.com/idfkit/idfkit/pull/334))
- **Breaking:** `SQLResult.get_timeseries()` with the default `key_value="*"` raised
  `ResultLookupError` listing the keys when a variable was reported for several, instead of returning
  an arbitrary one; pass `key_value=` (or `frequency=` for several frequencies).
  ([#325](https://github.com/idfkit/idfkit/pull/325))
- `SQLResult.get_timeseries()` and `get_tabular_value()` raised `ResultLookupError` (a `KeyError`)
  naming the closest variable, key or report and the reported keys; variable names matched
  case-insensitively, as keys did. ([#325](https://github.com/idfkit/idfkit/pull/325))
- **Breaking:** `SQLResult.get_timeseries()` and `to_dataframe()` read only the run period by
  default (the design days when there is none) instead of both, concatenated; pass
  `environment="all"` for both. An environment with no data raised `ResultLookupError`.
  ([#326](https://github.com/idfkit/idfkit/pull/326))
- **Breaking:** `StationIndex.search()` and `nearest()` returned one hit per station, its newest
  TMYx dataset as `.station` and all of them in `.variants`, instead of one hit per dataset, oldest
  first; iterate `.variants` for every dataset. ([#326](https://github.com/idfkit/idfkit/pull/326))
- `VersionMismatchError` named its fixes: `new_document(version=...)` at the installed release or
  installing the model's, and `auto_migrate=True` for an older model.
  ([#325](https://github.com/idfkit/idfkit/pull/325))
- **Breaking:** `add()` with a field the type does not have raised `InvalidFieldError`, as `update()`
  does, instead of `ValidationFailedError` (`W003`); catch `InvalidFieldError`.
  ([#324](https://github.com/idfkit/idfkit/pull/324))
- `InvalidFieldError` and `UnknownObjectTypeError` named the closest field or object type
  ("Did you mean 'ceiling_height'?"), as attribute access and `idfkit check` already did.
  ([#324](https://github.com/idfkit/idfkit/pull/324))
- A missing object name in `doc["Zone"]["name"]`, `doc.rename()` and the dotted `doc.update()`
  raised `ObjectNotFoundError` (a `KeyError` and `IdfKitError`) naming the closest existing names
  and listing the others, instead of a bare quoted `KeyError`.
  ([#327](https://github.com/idfkit/idfkit/pull/327))
- **Breaking:** `idfkit.thermal` functions and `construction_to_svg()` raised `DanglingReferenceError`
  (with the closest material) for a layer naming no material, instead of leaving it out, and
  `ValueError` for a layered construction outside a document, instead of 0.0; fix the layer name.
  ([#327](https://github.com/idfkit/idfkit/pull/327))
- **Breaking:** for type checking, the loaders returned `AnyIDFDocument` instead of `IDFDocument`,
  so a model of unstated release was no longer checked as the latest one; state its release with
  `as_type=` or `since=` when loading, or with `as_version()` ([#309](https://github.com/idfkit/idfkit/pull/309)).
- `doc["Zoen"]`, `get_collection(...)` and the eppy lookups warned `idfkit.exceptions.UnknownObjectTypeWarning`,
  naming the closest type, for a type name in no bundled release, instead of silently returning an empty
  collection; suites run with `filterwarnings = error` failed on such reads ([#310](https://github.com/idfkit/idfkit/pull/310)).
- **Breaking:** choice values were read and stored in the schema's spelling whatever the source's
  case (`WALL` read `"Wall"`), so the `Literal` types held on files you did not write; compare with
  the schema's spelling or `.casefold()`, or pass `normalize_choices=False` to keep values as written
  ([#306](https://github.com/idfkit/idfkit/pull/306)).
- **Breaking:** for type checking, a type a model holds at most one of (`Building`, `Timestep`,
  `Output:SQLite`, ...) was reached by its singular, `doc.building`, which still returned the collection.
  Replace `doc.output_sqlites` with `doc.output_sqlite`; for `Version`, use `doc["Version"]` ([#308](https://github.com/idfkit/idfkit/pull/308)).
- **Breaking:** for type checking, an extensible group key that every release requires lost its
  `| None` (`vertex.vertex_z_coordinate` and `p["vertex_z_coordinate"]` from `as_list()` became
  `float`), and a group dict without one became an error; delete the `is None` guards ([#312](https://github.com/idfkit/idfkit/pull/312)).
- **Breaking:** reading such a key from a group that lacks it, or calling `as_dict()` or `as_list()`
  on it, raised `MissingRequiredFieldError` instead of giving `None` or an incomplete dict; use the
  new `group.get(key)` to test whether it is set ([#312](https://github.com/idfkit/idfkit/pull/312)).
- **Breaking:** validation reported a group missing a required key as `E001`, so `add()` refused a
  vertex without its z coordinate; pass `validate=False` to store one anyway ([#312](https://github.com/idfkit/idfkit/pull/312)).
- **Breaking:** for type checking, a field that every release having it requires with no default
  lost its `| None` (`material.thickness` became a `float`), so assigning `None` became an error;
  delete the `is None` guards pyright strict now flags ([#303](https://github.com/idfkit/idfkit/pull/303)).
- **Breaking:** reading such a field from an object that lacks it raised the new
  `MissingRequiredFieldError` (an `AttributeError`) instead of returning `None`; use
  `obj.get(field)` to test whether it is set ([#303](https://github.com/idfkit/idfkit/pull/303)).
- **Breaking:** for type checking, `""` stopped being a value of any field type; clear a field
  with `None` ([#303](https://github.com/idfkit/idfkit/pull/303)).
- **Breaking:** for type checking, document types stopped being `TypedDict`s. Use
  `doc.get_collection(name)` for a non-literal name, `as_version` instead of `"Space" in doc` to
  narrow, and `doc.collections` instead of `dict(doc)` or a `Mapping` parameter; a
  `# pyright: ignore[reportGeneralTypeIssues]` on a lookup stopped applying ([#286](https://github.com/idfkit/idfkit/pull/286)).
- **Breaking:** for type checking, `MigrationReport` became generic and a migration to a version
  string or tuple was typed `AnyIDFDocument`; name the target by its document type or narrow with
  `as_version` ([#285](https://github.com/idfkit/idfkit/pull/285)).
- **Breaking:** for type checking, `ExtensibleList.as_list()` returned the group's item type
  instead of `list[dict[str, Any]]`, and `vertices=` and other group arguments stopped taking a
  `list[dict]`; annotate with the item type and read keys with `.get()`
  ([#297](https://github.com/idfkit/idfkit/pull/297)).
- **Breaking:** for type checking, some older-release collections came to hold a narrower
  per-range class (25.1's `BuildingSurface:Detailed` holds `BuildingSurfaceDetailed_v25_1_to_v26_1`);
  retype annotations that named the broader class ([#297](https://github.com/idfkit/idfkit/pull/297)).
- **Breaking:** `idfkit check` reported a literal once, not once per release, listing the releases
  that lack it in a new `missing_in` field (JSON, SARIF); `to_version` became the earliest of them
  ([#300](https://github.com/idfkit/idfkit/pull/300)).
- **Breaking:** `idfkit check` (exit status 2) and `idfkit migrate --to` refused a release idfkit
  does not support, where `check` used the closest release and `migrate` the latest ([#287](https://github.com/idfkit/idfkit/pull/287),
  [#295](https://github.com/idfkit/idfkit/pull/295)).
- `idfkit check` continued past a file it could not parse, and `check_compatibility` gained
  `select`, `ignore`, `suppressions` and `package`, honouring suppression comments by default
  ([#287](https://github.com/idfkit/idfkit/pull/287)).
- Type-checker errors named the mistake for a misspelled object type or field
  (`_NotAFieldOfThisObjectType`), and mypy reported a bad `doc[...]` in one line instead of ~880
  ([#296](https://github.com/idfkit/idfkit/pull/296), [#302](https://github.com/idfkit/idfkit/pull/302)).
- The `as_version` docs gained a warning that a tuple of release types must name the latest release
  by its own type (`IDFDocumentV26_2`), not `IDFDocument` ([#282](https://github.com/idfkit/idfkit/pull/282)).
- The `CSVResult` docs stated that a CSV series joins every environment (design days and run
  period), since the file has no environment markers, and pointed to `result.sql` or
  `result.eso` (`environment_index=`) for a single environment.
  ([#349](https://github.com/idfkit/idfkit/pull/349))

### Deprecated

- The plural accessor of such a type (`doc.output_sqlites`, `doc.buildings`) was deprecated: it still
  worked with a `DeprecationWarning`, and pyright strict reported it as an error ([#308](https://github.com/idfkit/idfkit/pull/308)).

- **Breaking:** `IDFCollection.add(obj)` was deprecated and became a type error; it still ran,
  with a `DeprecationWarning`, but raised `TypeError` for fields passed beside the object, which it
  used to drop. Use `doc.addidfobject(obj)` ([#296](https://github.com/idfkit/idfkit/pull/296),
  [#297](https://github.com/idfkit/idfkit/pull/297)).

### Fixed

- `idfkit check` kept a version guard when the `if` test rebound the guarded document with `:=`,
  missing a `C001` in the body ([#321](https://github.com/idfkit/idfkit/pull/321)).
- `as_version()` given several types matched the release against one and strictness against
  another, so it could accept a non-strict document as strict or refuse a matching one
  ([#320](https://github.com/idfkit/idfkit/pull/320)).
- `SimulationResult` read a previous run's `eplus.err` and `eplusTable.htm` when a run with
  `output_suffix="L"` or `"D"` reused its `output_dir`, and could take `eplus_perflog.csv` for the CSV;
  `from_directory()` gained `output_suffix=` ([#319](https://github.com/idfkit/idfkit/pull/319)).
- `write_idf(doc, path)` and `write_epjson(doc, path)` raised an error naming `save_idf` or `save_epjson`,
  where they had returned text, written no file and said nothing (or failed with an unrelated `TypeError`).
  `write_epjson()` and `save_epjson()` take an indent as `json.dumps` does: an int, a whitespace string or `None`.
  ([#342](https://github.com/idfkit/idfkit/pull/342))
- `find_energyplus(version=...)` named the installs it found at other versions, and how to proceed, instead of
  reporting no EnergyPlus at all; searched paths were listed once each.
  ([#339](https://github.com/idfkit/idfkit/pull/339))
- **Breaking:** `new_document()`, `get_schema()`, `load_idf(version=)`, `is_supported_version()` and
  `find_closest_version()` raised `TypeError` naming the tuple for a version string such as `"26.1"`, instead
  of `UnsupportedVersionError`, a garbled error or `False`; pass a `(major, minor, patch)` tuple.
  ([#339](https://github.com/idfkit/idfkit/pull/339))
- **Breaking:** `load_idf()` on epJSON and `load_epjson()` on IDF raised the new `FileFormatError` (a
  `ValueError`), naming the other loader; `load_epjson()` no longer raised `json.JSONDecodeError` for IDF text.
  ([#339](https://github.com/idfkit/idfkit/pull/339))
- **Breaking:** `save_idf()` (and `doc.save()`) raised `ValueError` for a `.epJSON`/`.json` path, and
  `save_epjson()` for `.idf`, instead of writing the wrong format; write epJSON with `save_epjson()`.
  Swapped arguments raised `TypeError`. ([#339](https://github.com/idfkit/idfkit/pull/339))
- `migrate()` renamed output variables, meters and EMS sensors again: the transition tables
  (`Report Variables X to Y.csv`) were not staged, so every step skipped those renames and still
  succeeded. A step that cannot find its table now logs a warning.
  ([#346](https://github.com/idfkit/idfkit/pull/346))
- `validate_document()` now says a number was expected when text fails a numeric field that also
  takes `Autocalculate`, instead of listing only the allowed words.
  ([#345](https://github.com/idfkit/idfkit/pull/345))
- A lossless rewrite of a CRLF file kept the blank line after an edited object, and an added object
  followed the last one after a blank line. ([#345](https://github.com/idfkit/idfkit/pull/345))
- A `Version,x;` inside a `!` comment no longer chose the schema in `load_idf()` and
  `get_idf_version()`, which misread the file against another release; the real `Version` object does.
  ([#343](https://github.com/idfkit/idfkit/pull/343))
- `load_idf()` read UTF-8 files as latin-1, garbling non-ASCII names in lookups and epJSON exports. It
  now detects UTF-8 (dropping a byte-order mark), else latin-1, takes `encoding=`, and `save_idf()` and
  `IDFWriter.write_to_file()` write a model back in the encoding it was read in.
  ([#343](https://github.com/idfkit/idfkit/pull/343))
- `write_idf()` padded `HVACTemplate:*` and `GroundHeatTransfer:*` objects to their schema `min_fields`
  with blank fields, so templates built in code expand instead of stopping `ExpandObjects`.
  ([#333](https://github.com/idfkit/idfkit/pull/333))
- `expand_objects()`, `doc.expand()`, `run_slab_preprocessor()` and `run_basement_preprocessor()` raised
  `ExpandObjectsError` when `ExpandObjects` reported a fatal error, instead of returning a partial model.
  ([#333](https://github.com/idfkit/idfkit/pull/333))
- `validate_document()` no longer reported `E009` for EnergyPlus's built-in fluids where it resolves them or for
  references in fields the object's mode leaves unused, and reported a missing `ScheduleTypeLimits`
  as the warning `W006`, since EnergyPlus runs such models.
  ([#333](https://github.com/idfkit/idfkit/pull/333))
- `create_block()`, `ZonedBlock` and `add_shading_block()` reversed a clockwise footprint instead of
  silently building an inside-out block, and raised `ValueError` for one with no area;
  `validate_document()` warned (`W005`) about a floor facing up or a roof facing down.
  ([#332](https://github.com/idfkit/idfkit/pull/332))
- Renaming an object no longer rewrote references to a same-named object of another type, such as
  surfaces naming a Construction called like its renamed Material.
  ([#331](https://github.com/idfkit/idfkit/pull/331))
- `validate_document()` reported `E009` for a reference to an object of the wrong type, such as a
  schedule field naming a Zone or a day schedule, or a zone field naming a ZoneList.
  ([#331](https://github.com/idfkit/idfkit/pull/331))
- `validate_document()` reported a window whose construction has only opaque layers (`E013`),
  which EnergyPlus stops on. ([#330](https://github.com/idfkit/idfkit/pull/330))
- A failed migration step no longer repeated its versions and process output in the error message.
  ([#330](https://github.com/idfkit/idfkit/pull/330))
- `Schedule:Compact` keywords written without a colon (`Through 12/31`, `Until 24:00`) were read.
  ([#329](https://github.com/idfkit/idfkit/pull/329))
- Ctrl-C or an exception in the caller stopped `simulate_batch()` only after every queued job had run;
  it now cancels queued jobs and kills running EnergyPlus, preprocessor and transition processes, as
  cancelling an `async_simulate()` task or closing `async_simulate_batch_stream()` now does too.
  ([#338](https://github.com/idfkit/idfkit/pull/338))
- `TimeSeriesResult`, `ESOColumn`, `CSVColumn` and `CSVResult` printed every value in their repr
  (about 500 KB for an hourly annual series); they now print a one-line summary.
  ([#338](https://github.com/idfkit/idfkit/pull/338))
- `simulate()` and `async_simulate()` with `fs=` deleted their local temp directory after uploading,
  and no longer uploaded the copy of the weather file.
  ([#337](https://github.com/idfkit/idfkit/pull/337))
- `simulate()` and `async_simulate()` copied a cache hit into `output_dir`, as a fresh run fills it;
  a hit had ignored `output_dir` and returned the cache entry as `run_dir`.
  ([#336](https://github.com/idfkit/idfkit/pull/336))
- Progress events carried `percent` on EnergyPlus releases that omit the period's end date (26.1),
  and the `"complete"` phase fired, so `on_progress="tqdm"` no longer sat at 0%.
  ([#336](https://github.com/idfkit/idfkit/pull/336))
- `plot_energy_balance()` no longer added the `Water` column (m3) into the energy bars, and labelled
  the axis with the report's unit (kBtu for IP reports) instead of always GJ.
  ([#336](https://github.com/idfkit/idfkit/pull/336))
- `simulate(fs=LocalFileSystem(), output_dir=...)` and its async counterpart failed after the run
  when `output_dir` did not exist; local file systems created parent directories, as S3 needs none.
  ([#335](https://github.com/idfkit/idfkit/pull/335))
- `simulate()` and `async_simulate()` with both `cache=` and `fs=` uploaded a cache hit to
  `output_dir` and cached a miss; a hit had uploaded nothing, and a miss was never stored.
  ([#334](https://github.com/idfkit/idfkit/pull/334))
- `doc[obj_type].remove(obj)` removed the object from the document as `removeidfobject()` does;
  it had left the object in the reference graph, so `get_referencing()` still reported it.
  ([#328](https://github.com/idfkit/idfkit/pull/328))
- `simulate(annual=True)` and `async_simulate(annual=True)` raised `SimulationError` for a model
  with no `RunPeriod`, where EnergyPlus simulated nothing and reported success; `get_timeseries()`
  raised `ResultLookupError` for such a run instead of returning an empty series.
  ([#327](https://github.com/idfkit/idfkit/pull/327))
- `DesignDayManager.from_station(dataset=...)` downloaded the dataset named (`"2009-2023"`), and
  raised `ValueError` listing the station's datasets, instead of ignoring it.
  ([#326](https://github.com/idfkit/idfkit/pull/326))
- `SQLResult.list_variables()` gave a meter's key as `""`, not `"None"`, so its entries could be
  passed back to `get_timeseries()`. ([#326](https://github.com/idfkit/idfkit/pull/326))
- `str()` of an `UnknownObjectTypeError` showed the quoted `KeyError` repr, with a literal `\n`,
  instead of the message; `ValidationFailedError`'s header counted warnings as errors.
  ([#324](https://github.com/idfkit/idfkit/pull/324))
- An object missing its `;` before the next object, which loaded with that object inside a field,
  was logged as a warning and returned by `load_idf_with_diagnostics()` as a `ParseError` finding.
  ([#324](https://github.com/idfkit/idfkit/pull/324))
- The bundled `developing-with-idfkit` reference's ceiling-height examples treated a whole-number
  height such as `3`, stored as an `int`, as missing; they accepted any number
  ([#311](https://github.com/idfkit/idfkit/pull/311)).
- `SimulationResult.errors` came back empty for runs that had failed with severe errors when the model had
  `Output:SQLite`, because it could read `eplusSqlite.err` instead of `eplus.err`; `csv` could likewise read
  `eplusMeter.csv`. The lookup came to find each output by name in every `output_suffix` style
  ([#314](https://github.com/idfkit/idfkit/pull/314)).
- `add()` and `load_epjson()` stored a blank value (`""`, epJSON `null`) as set instead of leaving
  the field unset, as the IDF parser did ([#183](https://github.com/idfkit/idfkit/issues/183),
  [#303](https://github.com/idfkit/idfkit/pull/303)).
- `IDFDocument.get_zone_surfaces()` returned every object naming the zone, not only the zone's own
  heat-transfer surfaces; `get_referencing()` still returns them all ([#289](https://github.com/idfkit/idfkit/pull/289)).
- Documents returned by `migrate()`, `expand_objects()` and the preprocessors pointed `filepath` at
  a deleted scratch file; they came to have none, so save them to an explicit path
  ([#293](https://github.com/idfkit/idfkit/pull/293)).
- `migrate()`, `async_migrate()`, `plan_migration_chain()` and `simulate(auto_migrate=True)`
  failed on a `Version, 9.0;` model instead of resolving 9.0 to 9.0.1 ([#292](https://github.com/idfkit/idfkit/pull/292)).
- A migrated document lost the source's `strict=False` setting ([#285](https://github.com/idfkit/idfkit/pull/285)).
- `IDFDocument.addidfobject` left an object it refused as a duplicate linked to the document
  ([#296](https://github.com/idfkit/idfkit/pull/296)).
- `load_idf()`, `load_idf_with_diagnostics()` and `load_epjson()` were typed to reject a `Path`
  they accept at run time ([#299](https://github.com/idfkit/idfkit/pull/299)).
- pyright narrowed a document wrongly on `"Space" in doc` and skipped the body of
  `if "Zone" not in doc:` ([#286](https://github.com/idfkit/idfkit/pull/286)).
- Type checkers missed a document's own methods: mypy reported `doc.add` and `doc.zones` as
  missing, the eppy `doc.update({...})` failed to type-check, and `dict` methods that raise
  (`doc.get`, `pop`, `|`) went unreported ([#286](https://github.com/idfkit/idfkit/pull/286)).
- `idfkit check --sarif` reported the wrong tool version ([#287](https://github.com/idfkit/idfkit/pull/287)).
- The bundled agent reference narrowed to 22.2+ with the tuple pattern it warns against instead
  of `as_version(doc, since="22.2")` ([#296](https://github.com/idfkit/idfkit/pull/296)).

## [1.3.0-rc.1] - 2026-11-14

### Added

- The README opens with the idfkit identity header at `identity-2026.5`: the mark, the
  repository's one sentence, the family links and the badge row. The `Identity` workflow
  (`.github/workflows/check-identity.yml`) holds the header to that tag on every pull request.
- A field whose epJSON key ends in `_` could be given without the underscore, in `add()`,
  attribute access, `update()` and the eppy helpers: `cond_flag_is_the_basement_conditioned="FALSE"`
  set `GroundHeatTransfer:Basement:Interior.cond_flag_is_the_basement_conditioned_`, and the value
  was stored and written under the schema's key. The underscore comes from IDD names that end in
  punctuation or a space, and EnergyPlus has started dropping it: `WindowShadingControl`'s
  `construction_with_shading_name_` in 9.0.1 and 9.1.0 is `construction_with_shading_name` from
  9.2.0, and the one spelling worked on both. `name` was never such a spelling. `add()` refused a
  call that gave both spellings of one field, even with one of them blank. The typed `update()`
  stubs name only the schema's key. ([60c47cc](https://github.com/idfkit/idfkit/commit/60c47cc),
  [9b208de](https://github.com/idfkit/idfkit/commit/9b208de))
- Python 3.14 became a supported version: CI runs the test suite and type check on it, and the package declares the 3.14 classifier ([#253](https://github.com/idfkit/idfkit/pull/253)).
- Free-threaded CPython 3.14 (`python3.14t`, GIL disabled) became a tested build: a CI job runs the test suite on it with the GIL off and fails if importing any idfkit module re-enables the GIL, and the package declares the `Free Threading :: 2 - Beta` classifier. The threading contract is now stated in the bundled agent references (`threading.md`): the schema manager and module-level caches are safe from any number of threads, separate documents are independent, and one document may be read from many threads but must not be mutated by several at once. Of the optional extras, only `pandas` before 3.0 re-enables the GIL on import. `benchmarks/bench_free_threading.py` measures thread scaling: on 4 CPUs, four threads parse IDF files 2.6 times faster than one thread on the regular build, and other workloads gain 1.0 to 1.6 times ([#254](https://github.com/idfkit/idfkit/pull/254)).
- `idfkit.weather.designday.sanitize_ddy_bytes()`, the in-memory form of `sanitize_ddy_file()`, which blanks placeholder values in DDY content before it is written anywhere ([#254](https://github.com/idfkit/idfkit/pull/254)).
- **A document became typeable for the EnergyPlus release it was written for, not only the
  latest one.** `idfkit.versioned` gained one type per supported release,
  `IDFDocumentV<major>_<minor>` from `IDFDocumentV8_9` to `IDFDocumentV26_2` (which is
  `IDFDocument`), and `as_version(doc, IDFDocumentV9_4)`, which returns the document under that
  type after checking its release at run time. Given a tuple of those types, as `isinstance`
  takes one, `as_version` accepts a document of any of them and types it as their union (mypy reduces
  the union to what those releases share), which
  narrows a model of unknown release into a range such as the releases that have `Space`. Such a document is indexed, completed and checked
  with that release's object types, field value types and choices, accessors and `update()`
  keywords: on a 9.4 model `doc["Space"]` is a type error and `People` has
  `zone_or_zonelist_name`. Documents stay typed for the latest release unless their version is
  stated this way. The stubs encode each object type's declaration once per contiguous range of
  releases that share it, and `python -m idfkit.codegen.generate_stubs` now checks what it wrote
  against every bundled schema before finishing, so adopting a release needs no hand edit of
  the stubs, and a regeneration that would misdescribe a release fails ([#194](https://github.com/idfkit/idfkit/issues/194), [#251](https://github.com/idfkit/idfkit/pull/251)).
- `AnyIDFDocument` (in `idfkit.versioned` and `idfkit.document`) was added. It accepts a
  document of any supported release and, through it, offers what every release has: the object
  types present in all of them. A field whose value type changed between releases reads as any
  release's value and, through assignment and `update()`, accepts only a value every release
  accepts: `heater_fuel_type` can be set to `"NaturalGas"` but not to `"DistrictHeatingWater"`,
  which 9.3 to 23.1 reject. idfkit's own
  functions were retyped to take it, so `save_idf`, `simulate`, the geometry and zoning helpers
  and the rest accept a document typed for any release; `expand_objects` and the ground
  heat-transfer preprocessors return the type they were given. An object type or accessor that
  some release lacks is reported against the type that lacks it, for example
  `"Space" is not a defined key in "IDFDocumentV9_4[bool]"`, and through `AnyIDFDocument` as
  `"Space" is not a defined key in "IDFDocumentAllVersions[bool]"`. Naming one release's type costs
  pyright about what naming `IDFDocument` does, 2 to 3 seconds for a file; a file naming every
  release's type takes about 7 seconds
  ([#194](https://github.com/idfkit/idfkit/issues/194), [#251](https://github.com/idfkit/idfkit/pull/251)).
- Every object type of the latest release gained an `Any<Class>` type, importable from `idfkit.document` inside
  `if TYPE_CHECKING:`, for annotating code that takes an object of any supported release:
  `def floor_area(zone: AnyZone)` accepts a latest-release zone, a 9.4 zone and a zone reached
  through `AnyIDFDocument`, where `Zone` accepts only the first. Through it, fields follow the
  `AnyIDFDocument` rules, extensible groups included, so `AnyBuildingSurfaceDetailed.vertices` is
  typed. For a type no release changed, `Any<Class>` is the latest class itself (`AnyZoneList` is
  `ZoneList`). For a type that arrived after 8.9, it covers the releases that have it:
  `AnySpace` accepts a `Space` of any release from 9.6, and its docstring says so. A type that
  a release before the latest removed, such as `DistrictHeating`, has none: its classes are
  named for the releases that have it (`DistrictHeating_v8_9_to_v23_1`). `Any<Class>` covers the
  releases idfkit supports, so adopting a release that drops or renames a field removes that
  field from it
  ([#194](https://github.com/idfkit/idfkit/issues/194), [#251](https://github.com/idfkit/idfkit/pull/251)).

### Changed

- **Breaking:** for type checking only, an undeclared field name on a typed object is now a type
  error. `material.thermal_resistance = 1.0` on a `Material` taken from `doc["Material"]`, or
  `print(material.bogus)`, used to type-check clean because the catch-all `__getattr__` and
  `__setattr__` of `IDFObject` accepted any name. pyright reports the name whether it is read or
  assigned; mypy reports an assignment, and types a read as `object`, so it reports any use that
  needs a more specific type.
  The same holds for the groups of an extensible type, such as `surface.vertices[0]`. Typed objects
  declare snake_case names only, so an eppy-style capitalised spelling such as
  `material.Thickness = 0.2` is now reported too, although it still works at run time: use
  `material.thickness`. The typed classes describe EnergyPlus 26.2, so a field name that only exists
  in an earlier version, such as `Lights.watts_per_zone_floor_area` up to 23.2, is reported as well;
  on such a model, reach it with item access (`lights["watts_per_zone_floor_area"]`) or `getattr`.
  Objects from the eppy API (`doc.idfobjects[...]`, `newidfobject()`, `getobject()`) and other plain
  `IDFObject`s, such as those from `doc.add()` or `doc.get_collection()`, stay permissive. Declared
  fields, `name`, the spellings of trailing-underscore fields with and without the underscore, and
  wrong-type errors behave as before. Run-time behaviour is unchanged. ([#272](https://github.com/idfkit/idfkit/pull/272))

- **Breaking:** `IDFDocument.add()` raised `InvalidFieldError` when given a non-empty name for a
  type without a Name field, such as `Output:Meter`, `Output:Variable`, `Output:SQLite`,
  `Timestep` or `SimulationControl` (165 of the 880 types in the 26.2 schema), whether or not
  `validate` is set. The name used to be stored and then dropped by both writers, so
  `add("Output:SQLite", "SimpleAndTabular")` wrote `Output:SQLite,` and EnergyPlus produced no
  `.sql` file. The message names the field to pass instead (`key_name="Electricity:Facility"`
  for `Output:Meter`, `option_type=...` for `Output:SQLite`); the value is never moved there for
  you. The same rule applies to `obj.name = ...` and to `newidfobject`, `addidfobject` and
  `copyidfobject(..., new_name=...)`. Loading existing IDF and epJSON files is unaffected.
  ([11ac720](https://github.com/idfkit/idfkit/commit/11ac720))
- **Breaking:** `IDFDocument.add()` refused a key that is not a field of the object type even
  with `validate=False`, raising `InvalidFieldError` that names every such key, whatever its
  value. `validate=False` used to skip schema validation entirely, so the key was stored, then
  silently dropped by `write_idf()` and written as an unknown property by `write_epjson()`. It
  still skips value, required-field and range checks. The object's name belongs in the `name`
  argument, not in `fields`; display spellings such as `"X Origin"` are refused with the field
  to use instead; and `FenestrationSurface:Detailed` takes its fixed `vertex_N_x_coordinate`
  fields, not a `vertices` list. ([1fe5171](https://github.com/idfkit/idfkit/commit/1fe5171),
  [b415635](https://github.com/idfkit/idfkit/commit/b415635))
- **Breaking:** `IDFDocument.add()` checked the extensible groups it was given in either
  validate mode, as `IDFObject.update()` already did, and raised `TypeError` for a group key the
  group does not name (`reports=[{"report_nme": ...}]`) or a wrapper value that is not a list of
  groups (a string, a list of strings or tuples, or another object's live `vertices` view).
  Validation never looked inside the groups, so these were stored, and `write_idf()` dropped the
  values or crashed. ([b415635](https://github.com/idfkit/idfkit/commit/b415635))
- `IDFCollection` became covariant in its object type, so `IDFCollection[Zone]` is accepted
  where `IDFCollection[IDFObject]` is expected. `IDFCollection.remove` now takes any `IDFObject`,
  and `get(name, default)` returns the object type or the default's type. The usual cost of
  covariance came with it: a function that takes `IDFCollection[IDFObject]` can `add()` an object of
  another type to the collection it is given, such as a `Material` to `doc["Zone"]`, without a type
  error, and `add()` does not check it at run time
  ([#194](https://github.com/idfkit/idfkit/issues/194), [#251](https://github.com/idfkit/idfkit/pull/251)).

### Removed

- **Breaking:** `SchemaManager.get_schema` is no longer wrapped in `functools.lru_cache`, so `get_schema.cache_clear()`, `get_schema.cache_info()` and `get_schema.cache_parameters()` are gone. The manager's own cache already held every loaded version; call `SchemaManager.clear_cache()` to drop it ([#254](https://github.com/idfkit/idfkit/pull/254)).

### Fixed

- The bundled agent references described the changes above wrongly or not at all. The HVAC loops
  reference still called `validate_document` and `get_referencing` the safety net for node wiring,
  though neither sees node names, and offered renaming a coil as a fix for a mismatched node name.
  The references now say that typed objects accept only 26.2 snake_case field names, that an empty
  group-only object such as `Output:Table:SummaryReports` is written to IDF as `Type,;`, and that
  `prep_outputs` also requests the `AllSummary` tabular report.
  ([2399407](https://github.com/idfkit/idfkit/commit/2399407))
- `EpJSONSchema.get_field_names()` dropped the first field of every type, including types without
  a Name field, whose first field is an ordinary one: `get_field_names("Output:Meter")` was
  `['reporting_frequency']`. It now drops the first field only for a named type. As a result
  `describe_object_type()` (and `IDFDocument.describe()`) lists `key_name` for `Output:Meter`,
  and the generated `OutputMeter` class and its `update()` keywords include it; the same holds
  for every other nameless type. Validation no longer counts a name stored on a nameless object
  as a declared name. ([11ac720](https://github.com/idfkit/idfkit/commit/11ac720))
- Fixed fields whose names look like a flat spelling of the type's own extensible group were
  treated as that group's fields. This affected `MaterialProperty:GlazingSpectralData`
  (`wavelength_1` … `back_reflectance_4`), `Site:SpectrumData` (`wavelength`, `spectrum`,
  `wavelength_1`, `spectrum_2`), `ZoneHVAC:HybridUnitaryHVAC` (`mode_0_*`) and, in EnergyPlus 8.9
  to 9.1, `Table:MultiVariableLookup` (`field_1_…` and `field_2_…`). `add()` moved these values
  into the extensible groups with a deprecation warning, or raised `ValueError` ("cannot mix") when
  the groups were passed too. `load_epjson()` moved them silently, after any groups already in the
  file. Either way `write_idf` wrote the fixed fields blank and the values out of place. On
  `Site:SpectrumData`, `wavelength_1` overwrote `wavelength`. Attribute assignment stored the
  value in a group (for `mode_0_*`, the last mode), attribute reads of an unset field returned a
  group's value, and `update()` refused the field as a legacy flat name. These fields are now
  kept as fixed fields.
  ([cee2d7c](https://github.com/idfkit/idfkit/commit/cee2d7c))
- A field whose epJSON name ends in `_` was out of reach by attribute: assigning it or passing it
  to `update()` raised `InvalidFieldError`, and so did reading it unset in a strict document,
  because the trailing underscore was stripped into a name the type does not have. In a document
  opened with `strict=False`, the assignment was stored under that name instead, and `write_idf()`
  dropped it. 24 such fields exist across the bundled schemas, among them
  `GroundHeatTransfer:Basement:Interior.cond_flag_is_the_basement_conditioned_`,
  `GroundHeatTransfer:Basement:ManualGrid.nx_number_of_cells_in_the_x_direction_20_` and
  `SizingPeriod:DesignDay.ashrae_clear_sky_optical_depth_for_beam_irradiance_taub_`; `add()`
  already accepted them. `update()` also refused `Output:Table:ReportPeriod.name_` as the
  object's name. The eppy-style dotted `IDFDocument.update()`, `get_referenced_object()`,
  `getrange()`, `checkrange()` and `getreferingobjs(fields=...)` missed them the same way.
  ([a520960](https://github.com/idfkit/idfkit/commit/a520960),
  [9b208de](https://github.com/idfkit/idfkit/commit/9b208de))
- A flat extensible name with group number 0, such as `vertex_0_x_coordinate` or
  `mode_0_minimum_outdoor_air_temperature`, was read as the last group: assignment overwrote the
  last group's value, or raised `IndexError` when there were no groups, and `add()` inserted it
  as a new first group. Group numbers now start at 1, so such a name is an unknown field.
  ([da8a613](https://github.com/idfkit/idfkit/commit/da8a613))
- `write_idf` and `save_idf` wrote an object with nothing in it without its terminating `;`, so it
  swallowed the object after it, and EnergyPlus read that object's type name and values as fields
  of the empty one. This happened to a nameless type with no fixed fields
  (`Output:Table:SummaryReports`, `Output:Diagnostics`, `OutdoorAir:NodeList`,
  `EnergyManagementSystem:GlobalVariable` and the six `GroundHeatTransfer` face types) when it held
  no groups. It affected the standard and `nocomment` output types, `doc.copy()`, and objects
  added to a document loaded with `preserve_formatting=True`. Such an object is now written with
  one blank field, `Output:Diagnostics,;`, which keeps the next object intact. IDF has no spelling
  that EnergyPlus reads as one of these objects with nothing in it: `Output:Diagnostics;` swallows
  the next object too, and EnergyPlus reads `Output:Diagnostics,;` as one blank group. That gives a
  warning for `Output:Diagnostics` and a Severe error for `Output:Table:SummaryReports`, and
  EnergyPlus refuses the input for `OutdoorAir:NodeList` and
  `EnergyManagementSystem:GlobalVariable`. Remove such an object, or write the model as epJSON, to
  keep it empty. ([3e3e772](https://github.com/idfkit/idfkit/commit/3e3e772),
  [0dcfdd3](https://github.com/idfkit/idfkit/commit/0dcfdd3))
- Strict IDF parsing no longer rejects blank fields past the last field of a type without
  repeated groups, such as `Timestep,4,,;` or `GroundHeatTransfer:Slab:XFACE,;`; EnergyPlus accepts
  them too. A non-blank extra value is still an error, and the error counts only the values up to
  the last non-blank one. ([3e3e772](https://github.com/idfkit/idfkit/commit/3e3e772),
  [0dcfdd3](https://github.com/idfkit/idfkit/commit/0dcfdd3))
- `write_idf` dropped the name and every field of an object whose type was spelled in a different
  case from the schema, such as one added with `addidfobject(IDFObject(obj_type="TIMESTEP", ...))`,
  and of an object of a type the schema does not know. Both are now written with their values.
  ([0dcfdd3](https://github.com/idfkit/idfkit/commit/0dcfdd3))
- **Breaking:** Validation reported unknown fields (`W003`) on extensible object types too, and
  on unknown fields with a blank value. Extensible types used to be exempt, so
  `doc.add("Output:Table:SummaryReports", "", report_1="AllSummary")` passed the default
  `validate=True` and stored a key that `write_idf()` silently dropped and `write_epjson()`
  emitted as an unknown property. Such a call now raises `ValidationFailedError`, as an unknown
  field on a non-extensible type already did; the wrapper list (`reports=[...]`) and the
  deprecated flat spellings (`report_name`, `report_name_2`) are still accepted.
  `validate_document()` reports the same keys on objects loaded from epJSON.
  ([459258f](https://github.com/idfkit/idfkit/commit/459258f), [b415635](https://github.com/idfkit/idfkit/commit/b415635))
- `prep_outputs()` requested the `AllSummary` tabular report, which it never had. It passed
  `report_1`, a spelling `Output:Table:SummaryReports` does not have, so `write_idf()` wrote the object with
  no fields and no terminator, and EnergyPlus read the next object into it and stopped with a
  fatal error. ([381c12f](https://github.com/idfkit/idfkit/commit/381c12f),
  [1fe5171](https://github.com/idfkit/idfkit/commit/1fe5171))
- `OutputVariableIndex.add_all_to_model` stored each meter name in the `key_name` field of the
  `Output:Meter` objects it adds. It used to pass the name as the object name, which
  `Output:Meter` does not have, so both writers dropped it: `write_idf` emitted
  `Output:Meter,,Timestep;` and EnergyPlus stopped with `Missing required property 'key_name'`.
  The added meters now have an empty name, like meters loaded from a file, so
  `doc["Output:Meter"]["<meter>"]` no longer finds them, and calling `add_all_to_model` twice
  adds each meter twice instead of raising `DuplicateObjectError`
  ([d214b51](https://github.com/idfkit/idfkit/commit/d214b51)).
- `IDFCollection.remove` (and so `IDFDocument.removeidfobject`) removed the first object equal
  to the one passed instead of that object. Two objects of a type with no Name field are equal
  when their fields match, so removing one `Output:Meter` could remove another and leave the
  one passed in the document ([c6514d0](https://github.com/idfkit/idfkit/commit/c6514d0)).
- The `hvac-loops` and `reference-tracking` agent references no longer state that
  `validate_document` reports node-name typos. It reports a dangling object-name reference as
  `E009`, not `E004`, and does not check node names at all. They also no longer list setpoint
  managers among the objects `get_referencing` returns for a coil, and the node walk under
  "Common mistakes" now finds a node in any field, including branch components and outdoor-air
  mixer streams, so it no longer fails on correct models such as `5ZoneAirCooled`.
- Threads asking for the same schema version at the same moment each loaded and built their own copy, so a cold start with 16 threads read the schema file 16 times and handed out 16 different `EpJSONSchema` instances. All but one were then pickled by content instead of by version. The manager now loads each version once and gives every thread the same instance, and on a free-threaded build the first calls to `get_schema_manager()` no longer create several managers ([#254](https://github.com/idfkit/idfkit/pull/254)).
- `ScheduleFileCache.get_values` could raise `KeyError` when another thread cleared or invalidated the cache between its store and its read, and `ScheduleFileCache.invalidate` could raise `RuntimeError: dictionary changed size during iteration` when another thread added an entry while it ran. A read still in flight when another thread called `invalidate` or `clear` also cached what it had read before the call, which silently undid the invalidation; such a read is now returned but not cached ([#254](https://github.com/idfkit/idfkit/pull/254)).
- `SchemaManager.clear_cache` did not stop a load already in flight from caching its schema afterwards, so the clear was undone and a request made after it could be handed the pre-clear instance. Such a load now returns its schema to its caller without caching it. A logging handler or other code that asks for the version being loaded no longer deadlocks on the new load lock ([#254](https://github.com/idfkit/idfkit/pull/254)).
- `copy.deepcopy` of a `ScheduleFileCache` or `SchemaManager` that other threads were using could raise `RuntimeError: dictionary changed size during iteration`, and `copy.copy` of a cache returned an alias that shared its entries but not its invalidations. Both now copy a consistent snapshot into an independent object, and instances pickled by idfkit 1.2.0 still load and work ([#254](https://github.com/idfkit/idfkit/pull/254)).
- `ScheduleFileCache.invalidate` discarded every read in flight, of any file, so a steady stream of invalidations of one file stopped the cache caching the others. It now discards only reads of the file it invalidates. A child forked while another thread was inside `invalidate` or `clear` no longer inherits a half-invalidated cache ([#254](https://github.com/idfkit/idfkit/pull/254)).
- The weather cache is now safe to share between threads and processes. `WeatherDownloader.download` wrote the archive, the extracted files and the cleaned DDY in place, so callers downloading the same station at once could read a truncated file or raise "Downloaded file is not a valid ZIP archive", and a truncated file could stay in the cache for good; `StationIndex.refresh()` likewise rewrote `stations.json.gz` and its KML sources in place, so a concurrent `StationIndex.load()` raised `EOFError` or moved the half-written index aside. Every weather cache file, the IP-location cache and downloaded schemas are now written under a temporary name and renamed into place, with the permissions an in-place write would have given them. Extracted files carry their archive's modification time and size, so a file left truncated by an older version, or extracted from an archive that has since been replaced, is extracted again, and a corrupt archive is downloaded again on the next call. Threads of one process download a station once. Files inside folders of an archive, such as macOS `__MACOSX` resource forks, are no longer extracted beside the weather files ([#254](https://github.com/idfkit/idfkit/pull/254)).
- A child process forked while another thread was waiting out the geocoding rate limit hung on its first `geocode()` or `detect_location()` call ([#254](https://github.com/idfkit/idfkit/pull/254)).
- `simulate` computed the cache key from the caller's model before copying it, so an edit made on another thread in between could store one model's results under another model's key. `async_simulate` read the caller's model on a worker thread after copying it, which raised on a free-threaded build when another coroutine edited the model meanwhile. Both now work only from their copy ([#254](https://github.com/idfkit/idfkit/pull/254)).
- `expand_objects`, `IDFDocument.expand` and the ground heat-transfer preprocessors returned a
  strict document for a model opened with `strict=False` whenever a preprocessor ran; only a model
  with nothing to expand came back as it was. The result now keeps the model's strictness, as
  `IDFDocument.copy` does ([#194](https://github.com/idfkit/idfkit/issues/194), [#251](https://github.com/idfkit/idfkit/pull/251)).

## [1.2.0] - 2026-10-28

This release moves to `conformance-2026.21`. Through `conformance-2026.19`, the level the TypeScript library also declares, the corpus adds five cases for the multi-field `update` shared with the TypeScript library, an `update` operation and a `post-operation-epjson` assertion (`conformance-2026.17`), and removes the divergence entries for those cases in both languages: the ten Python entries that `IDFObject.update` closes (`conformance-2026.18`) and the six TypeScript ones (`conformance-2026.19`). `conformance-2026.20` then removes the two Python round-trip entries that #183 closes. An idfkit release without `IDFObject.update` fails the five update cases at this level, and one that still stores a blank fixed field as `""` fails those two. `conformance-2026.21` removes the three Python entries that #187 closes, so a release that still drops an unterminated final object fails `malformed-truncated-object` and `preserve-unterminated-final`.

### Added

- **Every object type in a document's schema became reachable as a typed attribute
  on `IDFDocument`, not only the hand-written shorthands.** Each type has one
  `snake_case` plural, declared in `document.pyi`: `doc.air_loop_hvacs` is
  `IDFCollection[AirLoopHVAC]`, and `doc.coil_cooling_dx_single_speeds` and
  `doc.zone_hvac_equipment_connections` resolve likewise. Names are derived from
  the schema by rule, with a short override table for the types the rule splits
  badly (`Output:SQLite` is `doc.output_sqlite`), and a test fails when a new
  release adds an acronym that has not been reviewed. Existing shorthands kept
  their meaning, and the spellings that resolved before, such as
  `doc.Site_Location` and `doc.ZONE`, still resolve. A failed lookup names the
  closest matches and their object types; the message is built only when read, so
  `hasattr()` and `getattr(doc, name, default)` stay fast
  ([#202](https://github.com/idfkit/idfkit/pull/202)).
- `idfkit.geometry.polygon_difference_parts_2d(outer, *inners)` subtracts one or more polygons and returns hole-free, non-overlapping, counter-clockwise pieces, largest first, that together cover the difference. A result with a hole is cut by a vertical line through each hole. Every piece is a valid EnergyPlus surface outline or `create_block` footprint. ([#164](https://github.com/idfkit/idfkit/issues/164), [#244](https://github.com/idfkit/idfkit/pull/244))
- `idfkit.geometry.triangulate_2d(poly)` ear-clips a convex or concave 2D polygon into triangles, returned as index triples into the input in its own winding. It tolerates collinear and duplicate vertices, keyhole outlines with doubled bridge vertices and polygons pinched at a vertex, and it still uses every vertex of a self-intersecting polygon. The 3D viewers and `intersect_and_match` now share it. ([#246](https://github.com/idfkit/idfkit/pull/246))
- `idfkit.geometry_builders.split_horizontal_surface_by_regions(doc, surface, regions)` splits a horizontal surface under several regions in one step and returns `(region_surfaces, remaining_surfaces)`. `link_blocks` now uses it for each roof, so adjacent floors resting on one roof are subtracted together. ([#164](https://github.com/idfkit/idfkit/issues/164), [#244](https://github.com/idfkit/idfkit/pull/244))
- `idfkit.zoning.create_courtyard_block(doc, name, outer, courtyards, floor_to_floor, num_stories)` builds a block whose footprint has one or more courtyards cut out. The footprint is split into hole-free pieces with `polygon_difference_parts_2d`, each piece becomes one zone per story named `"<name> Part <k>"` (`"<name> Story <n> Part <k>"` for several stories), and the walls along the cuts between pieces are paired interior walls rather than exterior walls. ([#245](https://github.com/idfkit/idfkit/pull/245))
- `idfkit.zoning.footprint_courtyard_parts(outer_width, outer_depth, inner_width, inner_depth)` returns a centred rectangular courtyard footprint as two hole-free U-shaped halves. ([#245](https://github.com/idfkit/idfkit/pull/245))
- `IDFObject.update` sets several fields in one call, given as a mapping, keyword arguments, or both; where both name the same field, the keyword wins, as with `dict.update`. The call is all or nothing: every entry is examined before any is applied, and if one is refused, no field changes. An entry is refused when its name is not a field of the type, when it is `name` (use `IDFDocument.rename`), when it is a legacy flat extensible name such as `vertex_3_x_coordinate`, or when it gives the extensible wrapper key a value single assignment rejects: something other than a list, or a list holding an item that is not a dict or group, or a group with an unknown field. Unknown names are refused whenever the object has a schema field order, including in a document opened with `strict=False`, where single assignment stores them; an object constructed detached without one accepts any name, as single assignment does. Accepted entries are applied by ordinary attribute assignment, so reference and change tracking are those of consecutive assignments. The method returns `None`; the TypeScript `IdfObject.update` returns the object, a difference recorded in the naming register. The generated stubs type `update` per object type, so a type checker reports a misspelled field name or a wrongly typed value given as a keyword; the positional mapping is typed `Mapping[str, Any] | None`, as at run time, so that a mapping built at run time is accepted. ([#235](https://github.com/idfkit/idfkit/issues/235), [#236](https://github.com/idfkit/idfkit/pull/236))
- `InvalidFieldError` accepts an optional keyword-only `refused`, the entries of a refused `update` group, and then lists every one in its message and in its `refused` attribute, a tuple of `idfkit.exceptions.RefusedEntry`. Without it, every message is unchanged. ([#236](https://github.com/idfkit/idfkit/pull/236))
- **`GeocodingError` gained `kind` and `status`.** `kind` is `"not-found"`,
  `"unreachable"`, `"http"` or `"invalid-response"`, and `status` holds the HTTP
  code when `kind` is `"http"`, so a caller can tell a place name that matches
  nothing from a service that could not be reached without matching message
  text. `geocode` and `detect_location` set both on every error they raise. An
  HTTP error from Nominatim or ipapi.co, previously reported only as "Failed to
  geocode", now names its status. An ipapi.co payload that reports a rate limit
  is `"http"` with `status` `429`, and a truncated response body is
  `"unreachable"` rather than escaping as `http.client.IncompleteRead`.
  Coordinates that are blank, boolean or not finite are `"invalid-response"`.
  `@idfkit/weather` carries the same fields
  ([idfkit/idfkit-js#88](https://github.com/idfkit/idfkit-js/issues/88), [#249](https://github.com/idfkit/idfkit/pull/249)).

### Changed

- **Breaking:** `polygon_difference_2d` raises `ValueError` when the difference has a hole (the subtracted polygon lies strictly inside) or falls into several pieces, and names `polygon_difference_parts_2d` as the replacement. It used to return a single "bridge/slit" ring for these cases, which had the wrong area or coincident vertices. The subtracted polygon no longer has to lie inside the outer one, and either winding is accepted. ([#164](https://github.com/idfkit/idfkit/issues/164), [#244](https://github.com/idfkit/idfkit/pull/244))
- **Breaking:** A blank fixed field (any field outside a repeating group, in every object type) was stored in the model as `""`, numeric fields included, although `write_idf` and `write_epjson` both omitted it, so re-parsing idfkit's own IDF output did not equal the document it was written from: a `Zone` written with eight blank trailing commas parsed to 12 fields and came back with 4. Such a field is now left out of the model, as ConvertInputFormat and idfkit-js leave it out, and assigning `None` or `""` to a field now clears it, as it already cleared an extensible slot. A blank field now reads as `None`, as a field cut off by an earlier semicolon always has, in attribute, item and positional access and in the eppy-compatible `fieldvalues`; code that compared such a field with `""` should test for `None`. An explicit `0` is still a value, and `write_idf` still writes an interior blank in its position. ([#183](https://github.com/idfkit/idfkit/issues/183), [#242](https://github.com/idfkit/idfkit/pull/242))
- `idfkit tmy --near ADDRESS` now exits `1` (no matches) instead of `3`
  (network failure) when the address resolves to no place. Exit `3` remains for
  a geocoder that could not be reached, answered with an HTTP error, or returned
  an unreadable body
  ([idfkit/idfkit-js#88](https://github.com/idfkit/idfkit-js/issues/88), [#249](https://github.com/idfkit/idfkit/pull/249)).

### Deprecated

- `footprint_courtyard` emits a `DeprecationWarning`. It returns a "slit" ring that repeats a vertex and runs out and back along a zero-width cut to the courtyard, which `create_block` turns into overlapping, opposite-facing exterior walls and a self-touching floor and roof that EnergyPlus rejects (the defect behind [#164](https://github.com/idfkit/idfkit/issues/164)). Its output is unchanged; use `create_courtyard_block` or `footprint_courtyard_parts` instead. ([#245](https://github.com/idfkit/idfkit/pull/245))

### Fixed

- `StationIndex.search` missed queries in the form "City, state" and accented queries, and now finds them. Tokens are split on commas and semicolons as well as whitespace, so `"Golden, CO"` no longer keeps the comma in `"golden,"`, and on dots and hyphens as station names are, so `"St. Louis, MO"` and `"Winston-Salem, NC"` find their stations; a token equal to a station's state or country code qualifies the match rather than having to appear in its name, and counts as matched in a partial match, so `"Boulder, CO"` ranks Boulder, Colorado first; a token shorter than three characters must equal a whole word of the name, so `"co"` no longer prefix-matches Mbanza Congo and Cotonou; and query and station names are compared with diacritics folded, so `"Montréal"` finds Montreal and `"Tromsø"` finds Tromso. ([#248](https://github.com/idfkit/idfkit/issues/248), [#250](https://github.com/idfkit/idfkit/pull/250))
- `create_block`, `create_courtyard_block` and `ZonedBlock.build` with `air_boundary=True` now raise a `ValueError` naming the version requirement on a document older than EnergyPlus 9.2, before adding anything. `Construction:AirBoundary` first appeared in 9.2, and they previously added every zone and surface of the block and then failed with `UnknownObjectTypeError`, leaving the document holding a block with blank constructions on its interior walls. ([#247](https://github.com/idfkit/idfkit/pull/247))
- A batch job refused before EnergyPlus runs, such as one without `weather` that is not design-day-only, no longer leaves an empty temporary directory behind when it names no `output_dir`. `simulate_batch` and `async_simulate_batch` created one with `tempfile.mkdtemp()` for every such job and never removed it. The failed result's `run_dir` is now `idfkit.simulation.REFUSED_RUN_DIR`, a placeholder path under the null device that cannot be created, and its output accessors such as `errors` return empty results for it without reading the filesystem. ([#228](https://github.com/idfkit/idfkit/issues/228), [#239](https://github.com/idfkit/idfkit/pull/239))
- `SimulationCache` no longer returns a previous run's results after a file the model reads has changed. The key covered the model, the weather file and the run flags, so editing a `Schedule:File` CSV staged into `output_dir`, or one referenced by absolute path, returned the earlier run silently. The key now also hashes the contents of every file the model names for EnergyPlus to read: `Schedule:File`, `Schedule:File:Shading`, the `Table:Lookup`, `Table:IndependentVariable`, `Table:MultiVariableLookup` and `Table:TwoIndependentVariables` external files, `Construction:WindowDataFile` (including its default `Window5DataFile.dat`), the ASHRAE 205 representation files of `Chiller:Electric:ASHRAE205` and `Coil:DX:ASHRAE205:Performance`, and FMUs imported through `ExternalInterface:FunctionalMockupUnitImport`. The list is derived from the model's own schema, as the string fields marked `retaincase` whose names refer to a file or path, so file fields added by later EnergyPlus releases are covered too. A relative path is resolved as EnergyPlus resolves it, against `output_dir` and then the EnergyPlus executable's directory. Restoring a file's earlier content hits the earlier entry. A model with a `PythonPlugin:Instance`, or an `ExternalInterface` in `PtolemyServer` or `FunctionalMockupUnitExport` mode, can read inputs no key can cover, so `simulate`, `async_simulate` and the batch helpers now neither look it up nor store it, and log a warning. `SimulationCache.compute_key` takes a new `search_dirs` argument for resolving relative paths. A model that names no external file keeps the key it had, so existing cache entries stay valid. ([#241](https://github.com/idfkit/idfkit/pull/241))
- A simulation run into an `output_dir` that already held a weather file of the same name, left by an earlier run with a different weather file, now replaces that stale copy. EnergyPlus previously ran with the earlier weather file while `SimulationCache.compute_key` hashed the new one, so the cache stored results under the wrong key. A copy with identical content, or a weather file that already lives in `output_dir`, is left untouched. ([#227](https://github.com/idfkit/idfkit/issues/227), [#237](https://github.com/idfkit/idfkit/pull/237))
- `load_idf()` and `get_idf_version()` raised `VersionNotFoundError` on an IDF whose `Version` object carries more than three components, such as the `Version, 23.1.0.002;` that DesignBuilder writes. Components past the patch are now ignored, so that file resolves to 23.1.0, as it does in idfkit-js. The epJSON parser already read such strings this way. ([#238](https://github.com/idfkit/idfkit/pull/238))
- `polygon_difference_2d` returns a clean simple polygon. For an edge or corner cut-out the ring used to contain coincident consecutive vertices, a zero-width slit, so `create_block` built degenerate surfaces and EnergyPlus failed. Subtracting a polygon fully inside the outer one returned the wrong area: 4212.5 m² instead of 5300 m² for a 40 × 25 m island in a 105 × 60 m footprint. The difference is now computed from a planar overlay of both outlines with only the standard library. ([#164](https://github.com/idfkit/idfkit/issues/164), [#244](https://github.com/idfkit/idfkit/pull/244))
- The bundled `developing-with-idfkit` agent reference no longer suggests `footprint_courtyard`, or building each `polygon_difference_parts_2d` piece with its own `create_block` call, which left the walls along the cuts as exterior walls. It now points to `create_courtyard_block`. ([#245](https://github.com/idfkit/idfkit/pull/245))
- `polygon_difference_parts_2d` no longer leaves sliver pieces when two holes' middles nearly line up. Each hole got its own vertical cut, so courtyards whose middles were 1 cm apart came back as five pieces, three of them 1 cm wide, and `create_courtyard_block` made each one a zone. The largest hole is now cut through its middle and a hole an earlier cut already crosses gets no cut of its own, giving two pieces. ([#245](https://github.com/idfkit/idfkit/pull/245))
- `split_horizontal_surface` and `link_blocks` no longer leave a wrong-area, slit-shaped exposed roof when an upper block sits strictly inside the lower block's roof. The exposed frame is split into hole-free surfaces, and each extra piece is named `"<roof name> Remainder"` and copies the roof's construction, zone and boundary conditions. ([#164](https://github.com/idfkit/idfkit/issues/164), [#244](https://github.com/idfkit/idfkit/pull/244))
- `view_model()` and the other 3D viewers in `idfkit.visualization` drew concave surfaces, such as L- and U-shaped floors and roofs, with spurious triangles spanning their notches. Surfaces were fan-triangulated from their first vertex, which is only correct for convex polygons; concave ones are now ear-clipped on their own plane, keeping the surface's winding, and convex ones keep the fan. Collinear and duplicate vertices are skipped, keyhole polygons with doubled bridge vertices are clipped correctly, and a self-intersecting polygon is still drawn instead of raising. ([#240](https://github.com/idfkit/idfkit/pull/240), [#246](https://github.com/idfkit/idfkit/pull/246))
- `intersect_and_match` and `intersect_match` no longer give a concave surface drawn as a keyhole (a courtyard roof or ceiling with doubled bridge vertices), or one pinched at a vertex, the wrong area when they split it. Its triangulation clipped triangles that lay outside the surface. A 96 m² keyhole ceiling with one 4 m² floor above it was split into fragments totalling 168 m²; they now total 96 m². ([#246](https://github.com/idfkit/idfkit/pull/246))
- An IDF file whose last object has no closing `;`, such as `Version, 24.1;\nZone, Z1, 0`, no longer loads with that object silently dropped. A strict parse (the default) raises `IDFParseError` with an `Unterminated object near "..." (missing ";")` finding of code `ParseError`, positioned at the line the object starts on and naming its type. With `strict_parsing=False` or `load_idf_with_diagnostics` the rest of the file still loads, and the finding is logged as a warning and returned. Trailing whitespace and comments are not affected. The same change removes exponential backtracking in the object pattern and in the `preserve_formatting=True` syntax-tree pattern, which made an unterminated tail of thirty characters take more than one hundred seconds to read, and `iter_idf_objects` now skips such a tail with a warning instead of scanning it. ([#187](https://github.com/idfkit/idfkit/issues/187), [#243](https://github.com/idfkit/idfkit/pull/243))

## [1.1.1] - 2026-10-19

### Fixed

- `import idfkit` raised `ValueError: mutable default <class 'mappingproxy'> for field choice_spellings is not allowed` on Python 3.11. The two spelling tables of `ParsingCache` that #226 added used a `MappingProxyType` as their dataclass default, which Python 3.11 refuses because that type is hashable only from Python 3.12. They now use a `default_factory`. The test matrix did not catch it because every job ran its tests on the runner's system Python 3.12; each job now runs on the version it names. ([#232](https://github.com/idfkit/idfkit/pull/232))

## [1.1.0] - 2026-10-16

This release moves to `conformance-2026.16`. The corpus level changes no case and no check; it removes the five Python entries from the accepted-divergence register that #179, #180, #181 and #182 close. An idfkit release that predates these fixes reports those five cases as unexpected failures at this level.

### Added

- `simulate`, `async_simulate`, `SimulationJob` and the eppy-compatible `IDF.run` now accept `weather=None` for a design-day-only run (`design_day=True`, `annual=False`), and `weather` now defaults to `None`. Such a run starts EnergyPlus without `-w`, copies no weather file into the run directory, and receives a `SimulationCache.compute_key` key distinct from every run with a weather file. Four requests are refused with a `SimulationError` before EnergyPlus is located and before any subprocess starts: an empty string as `weather`; `weather=None` on a run that is not design-day-only; `weather=None` on a model with `GroundHeatTransfer:Slab:*` or `GroundHeatTransfer:Basement:*` objects while `expand_objects=True` and `GroundHeatTransfer:Control` sets the matching `run_slab_preprocessor` or `run_basement_preprocessor` field to `Yes`, because those preprocessors read the weather file; and `weather=None` when the run directory already contains `in.epw`, which EnergyPlus would otherwise read. A model with `SizingPeriod:WeatherFileDays` or `SizingPeriod:WeatherFileConditionType` still requires a weather file: without one, EnergyPlus fails and the result reports `success=False`. Overloads were added to `simulate` and `async_simulate` so that a type checker reports a call that passes neither `weather` nor `design_day=True`. Calls that supply a weather file behave as before. ([#230](https://github.com/idfkit/idfkit/pull/230))

### Fixed

- `write_epjson` writes a choice value in the spelling the schema declares, whatever case it was written or set in: `hourly` becomes `Hourly` and `CounterClockWise` becomes `Counterclockwise`, in repeating groups as well as in ordinary fields. EnergyPlus's epJSON reader matches choices exactly and refused the previous output. `write_idf` still keeps the author's spelling, which EnergyPlus's IDF reader accepts in any case. The rule is ConvertInputFormat's, as in idfkit-js. ([#180](https://github.com/idfkit/idfkit/issues/180), [#226](https://github.com/idfkit/idfkit/pull/226))
- `write_epjson` writes a sizing keyword as the one the field declares. A numeric field that accepts only `Autosize` receives `Autosize` when the model holds `Autocalculate`, and the reverse. EnergyPlus 22.2 through 26.1 accept either keyword from IDF with identical sizing results, and refuse the undeclared one from epJSON. ([#181](https://github.com/idfkit/idfkit/issues/181), [#226](https://github.com/idfkit/idfkit/pull/226))
- An integer field inside a repeating group, such as the sequence numbers of `ZoneHVAC:EquipmentList`, is parsed and written as an integer. It was typed from the legacy IDD, which has no integer type, and written as `1.0`, which EnergyPlus's epJSON reader refuses. The same correction types the values of a `Schedule:Compact` per value, so a numeric schedule value is now a JSON number rather than a string, and `EpJSONSchema.get_field_type` reports `integer` for such a field. `write_idf` writes in full a number that six significant digits would round, such as a schedule value of `0.123456789`, and an integer field holding a fractional value such as `1.5` is parsed as that value rather than truncated to `1`. ([#179](https://github.com/idfkit/idfkit/issues/179), [#226](https://github.com/idfkit/idfkit/pull/226))
- A blank field inside a repeating group is omitted, from the model and from `write_epjson`, as ConvertInputFormat omits it. This holds whether the group was read from IDF or epJSON or set through the API, where assigning `""` or `None` to a group field clears it. It was stored and written as `""`, which EnergyPlus's epJSON reader refuses in a numeric field and which a reference field reads as a reference to an object named `""`. `write_idf` still writes each blank in its position, and a blank that ends the last group now survives a write and a re-read like one that ends an earlier group. ([#182](https://github.com/idfkit/idfkit/issues/182), [#226](https://github.com/idfkit/idfkit/pull/226))

Together, these change the share of EnergyPlus 26.1.0 example files whose epJSON, written by idfkit from the IDF, EnergyPlus accepts from 0 of 760 to 727 of 760. Each of the remaining 33 holds objects that need an EnergyPlus preprocessor (HVACTemplate, GroundHeatTransfer or Parametric) in either format.

### Changed

- **Breaking:** A numeric value in a `Schedule:Compact` repeating group is now stored as a number. Code that compared it to a string, such as `field == "1.0"`, must compare to the number. ([#179](https://github.com/idfkit/idfkit/issues/179), [#226](https://github.com/idfkit/idfkit/pull/226))
- **Breaking:** A blank field inside a repeating group is absent from the group's dictionary rather than present as `""`. Field access, such as `obj.equipment[0].zone_equipment_sequential_cooling_fraction_schedule_name`, reads it as `None` where it read `""` before; code that compared it to `""` must test it for truth instead, and code that indexed the dictionary directly must use `.get()`. ([#182](https://github.com/idfkit/idfkit/issues/182), [#226](https://github.com/idfkit/idfkit/pull/226))

## [1.0.0] - 2026-10-14

### Added

- Bundled schema for EnergyPlus 26.2.0. idfkit now reads, writes and validates models for 18 EnergyPlus versions, 8.9.0 through 26.2.0, and the generated type stubs describe the 26.2.0 object set. ([#223](https://github.com/idfkit/idfkit/pull/223))

### Changed

- `LATEST_VERSION` is now `(26, 2, 0)`. `new_document()` and `IDFDocument()` called without a version therefore create a 26.2.0 model, which EnergyPlus 26.1.0 and earlier will reject. Pass `version=(26, 1, 0)` to keep the previous default. ([#223](https://github.com/idfkit/idfkit/pull/223))

### Fixed

- `IDFDocument.copy()` keeps the preserved source formatting of a `preserve_formatting=True` read. It rebuilt the model object by object and left the syntax tree behind, so a copy wrote a reformatted file where the original wrote its own bytes back; `region_of()` and `render_object()` now answer for the copy's objects too. ([#218](https://github.com/idfkit/idfkit/pull/218))
- `IDFDocument` and `IDFObject` can be pickled and `copy.deepcopy`'d. Both failed with `TypeError: cannot pickle 'mappingproxy' object` because the schema's parsing cache holds `MappingProxyType` entries. The schema now pickles by version and is re-resolved through the schema manager on load, so a pickled document is ~15 KB rather than ~4 MB and the copy shares the process-wide schema instead of carrying a private one. A deep copy keeps the preserved source formatting of a `preserve_formatting=True` read, and the span index behind `region_of()` is keyed by the object rather than by `id()`, so it stays valid on the copy. ([#217](https://github.com/idfkit/idfkit/issues/217), [#218](https://github.com/idfkit/idfkit/pull/218))

## [1.0.0-rc.6] - 2026-09-23

This release moves to `conformance-2026.15` and `governance-2026.22`. The corpus
level changes no case: 69 cases, as `conformance-2026.14` had, and it leaves the
accepted-divergence register alone. What it adds is `checks/geometry-vertices`,
seven fixtures compared as rings within 0.005 m over 234 surfaces, whose oracle is
EnergyPlus's own `Output:Surfaces:List` vertex report. The governance level
registers the scene description in both languages and moves `geometry-extraction`
to `partial` on the TypeScript side.

Pinning the corpus level is not enough to run the new check. It has its own entry
point, as `checks/weather-monthly` does, and `runners/run.py` reaches neither, so
`conformance.yml` gained a step that invokes it. It runs both resolutions, so the
older path cannot drift back.

### Added

- **`get_scene(doc)` resolves a model's geometry into one frame without changing the model.** It
  returns a `Scene` holding every detailed surface it could place in world coordinates, the extent
  of those vertices as `SceneBounds`, the declarations it read as `AppliedRules`, every object it
  could not place as an `UnresolvedObject` with a reason, and every geometry type it does not read
  as an `UnattemptedType` with a count. Every geometry object in the model appears exactly once
  across the three lists, so a model of surfaces this slice cannot read is distinguishable from a
  model with no geometry at all. The rule it applies was measured against the engine's own
  `Output:Surfaces:List` vertex report rather than reasoned, and `idfkit-conformance`'s
  `checks/geometry-vertices` runs both languages against the same committed expectations. Seven
  names are exported: `get_scene`, `Scene`, `SceneBounds`, `ResolvedSurface`, `AppliedRules`,
  `UnresolvedObject` and `UnattemptedType`.

### Fixed

- **The library held three answers about where a surface is, and two of them were wrong.**
  `idfkit.geometry.translate_to_world` and the 3D renderer's own private resolution each applied a
  rule that disagrees with EnergyPlus. Measured against the engine's own `Output:Surfaces:List`
  vertex report over seventeen of the shipped example models and five hundred and thirty-two
  surfaces, each of those rules agreed with the engine on five of the seventeen models, worst case
  201.98 m of displacement. Both now resolve through `get_scene`, which agrees on seventeen of
  seventeen, worst case 0.0045 m against a report that prints two decimals. Three defects account
  for the difference: the building's north axis was turned per surface inside its own zone frame
  rather than turning the resolved building as one body about the world origin, and in the opposite
  sense; the zone origin was applied without being turned by that axis first; and a zone's surfaces
  were collected by reference, which no window matches, because a window names its parent wall.
- **`translate_to_world` no longer returns untouched from a model declaring `World`.** The building
  north axis applies to such a model too. Only the zone origin and the zone's relative north are
  conditional on the relative system, which is the clause that makes the example models declaring
  `World` with a non-zero zone origin come out right. A model declaring clockwise vertex entry now
  has its rings reversed, the first vertex held in place, with `GlobalGeometryRules` restated as
  counter-clockwise, so the right-hand rule gives the outward normal in the result. The zone fields
  are cleared only when they were applied, because under the world system they were not and they
  still govern the simplified surface family and the daylighting reference points.
- **`Shading:Site:Detailed` is no longer turned by `Building.north_axis`.** Site shading is fixed in
  space and does not move with the building, which is the whole difference between that object and
  `Shading:Building:Detailed`: EnergyPlus's own schema separates the two on exactly that sentence,
  and the two carry identical fields otherwise. A model carrying site shading and a non-zero north
  axis had every such surface rotated about the world origin by the building's angle. The rule was
  measured and not merely read: one square from (50, 0) to (60, 0) entered twice, once under each
  type, into a model declaring a north axis of 158.434 degrees, and EnergyPlus 26.1.0 reports the
  site form where it was authored and the building form at (-46.50, -18.38) to (-55.80, -22.05).
  No fixture in `checks/geometry-vertices` holds a detached shading surface of either form, and no
  shipped example model carries one together with a north axis, so the corpus did not and could not
  report this; `checks/geometry-vertices/check.md` now records the gap and the measurement.
- **A shading surface can no longer answer a parent lookup.** The schema declares the `SurfaceNames`
  reference list, which `building_surface_name` and `base_surface_name` point at, on the heat
  transfer surfaces and on nothing else, so a shading surface is never anyone's parent. Extraction
  looked names up across both families, so a `Shading:Site:Detailed` sharing a name with a wall
  shadowed it, and a window naming that wall resolved against the shading object and came back
  `zone-not-found` naming a surface where a zone was expected.
- **A `Building` that states no north axis is recorded as defaulted.** The field was recorded as
  assumed only when the object was absent entirely, so a model with a blank axis field was resolved
  under an assumed zero while `AppliedRules.defaulted` reported nothing assumed. A stated zero is
  still a declaration and is still not recorded.
- **`translate_to_world` reports the objects it could not rewrite.** An object the scene could not
  place keeps the vertices the author wrote while the declarations they were written against are
  restated underneath it, so it is afterwards read in a frame it was never stated in. Each one is
  now logged at warning level and named with its reason. `get_scene` reports the same objects in
  `Scene.unresolved` and edits nothing.
- The generator header written into every IDF file no longer repeats the `v`
  prefix. Files written by idfkit 1.0.0-rc.5 open with
  `!-Generator idfkit vv1.0.0-rc.5`; they will open with
  `!-Generator idfkit v1.0.0rc6` from the next release. `idfkit.__version__` was
  the malformed half of it, reported as `"v1.0.0-rc.5"` rather than the PEP 440
  form, so anything parsing it saw the same fault (#212).


### Changed

- **`view_model`, `view_floor_plan`, `view_exploded` and `view_normals` draw 218 of the 699 shipped
  example models differently, and in every case the new drawing is the correct one.** No model
  changes how many surfaces it draws. 206 move because the north axis was turned per surface, worst
  case 361.19 m; 10 because a zone origin was applied to a model declaring `World`, worst case
  201.98 m; one for both, at 87.44 m; and one changes only its ring order, being a model declaring
  clockwise entry whose surface normals therefore used to point inward. A surface naming a zone the
  model does not hold is no longer drawn at its authored coordinates: it is reported in the scene's
  `unresolved` list with the name of the zone that is missing. A shading surface's reported type is
  now its object type, such as `Shading:Site:Detailed`, rather than the word `Shading`.
- The release workflow reads the version from `pyproject.toml` instead of
  writing the tag into it. The two publish paths now produce identical metadata
  from the same commit, and a release whose manifest and tag disagree fails
  rather than being silently patched. `scripts/check_release_version.py` decides
  agreement by PEP 440 equality, so the `v` prefix and the tag's punctuation are
  not differences, and it can be run before tagging.


## [1.0.0-rc.5] - 2026-09-18

This release moves to `conformance-2026.14` and `governance-2026.18`. The corpus
level changes no case: 69 cases and 211 assertions, as `conformance-2026.12` had.
What it changes is the accepted-divergence register, which loses four entries. All
four were the same refusal, recorded against `versions-late-version-object` on
`parse-outcome`, `epjson`, `round-trip` and `preserved-text`: the read raised, so
the three downstream assertions had no document to compare and recorded that absence
rather than a difference of their own. The fix below makes all four pass at once.

That case was written before the bug was found here, and it is worth saying why it
existed: the corpus had already reduced three real example files to their smallest
failing form, and its own reasoning named the fix. "Nothing in the IDF format bounds
where the Version object may appear, so no window is large enough, and the fix is to
search the whole file rather than to widen the window."

### Fixed

- **A model that states its version late is no longer refused.** Both version
  detection paths read only the first 10 KB of a file and searched that for the
  `Version` object. Nothing in the IDF format requires it to appear near the top,
  and three of the 760 example files shipped with EnergyPlus 26.1.0 carry it past
  that window, at bytes 16,545, 12,988 and 10,507. All three failed to load with
  `VersionNotFoundError: Could not detect EnergyPlus version in file`, which names
  the file rather than the reader:
  `1ZoneWith14ControlledHeat-CoolPanels.idf`,
  `EMSCurveOverride_PackagedTerminalHeatPump.idf` and
  `RefBldgPrimarySchoolNew2004_Chicago.idf`.

  `IDFParser._detect_version` now searches the whole file. It receives content that
  has already been read in full, so the window discarded data that was in memory
  and cost nothing to search.

  `get_idf_version` keeps its documented 10 KB fast path and falls back to reading
  the rest only on a miss, including when the object straddles the boundary. The
  common case still costs one small read; no valid file is refused.

## [1.0.0-rc.4] - 2026-09-08

This release moves to `conformance-2026.12` and `governance-2026.17`. The corpus
level changes no case: 69 cases and 211 assertions, as `conformance-2026.11` had.
What it adds is the first member of `checks/`, a directory the corpus contract has
reserved since the corpus landed: `weather-monthly` holds each library's monthly
figures against the summary the EnergyPlus Weather Converter produced from the same
archive. `governance-2026.17` adds one capability row and renames nothing.

The reader below is the first capability in the unification whose cross-language
claim had no `ConvertInputFormat` expectation available. It ships in both languages
on one date, so the parity ledger records it complete on both sides and never passes
through a state where one has it and the other does not.

### Added

- **A reader for the EPW text this library already downloads.** `parse_epw(text)`
  returns the header records and the hourly table as named columns; `load_epw(path)`
  reads one off disk.

  A measurement the file says was not taken reads as `nan` rather than as the value
  the format reserves for it, per field and per value: ceiling height's 77777 is an
  unlimited ceiling and stays a number where its 99999 does not.

  `monthly_means(file, field)` returns twelve means that exclude absent hours from
  the sum and from the divisor alike, each carrying the count of hours it used.

  ([#204](https://github.com/idfkit/idfkit/pull/204))

- **Two climate zone keys on `StationIndex.filter()`.** `climate_zone` selects
  stations by ASHRAE zone code, matched against the code parsed out of
  `WeatherStation.ashrae_climate_zone` rather than against that label's text.
  The label is not a code: 2,162 of the 69,638 shipped records read
  `7A - ASHRAE Climate Zone could not be determined` or `8A - ...`, and neither
  7A nor 8A is an ASHRAE zone, since zones 7 and 8 carry no suffix. Keying on
  the label's first token would invent two zones holding 3.1% of the index, so
  those records match no zone.

  `climate_zone_determined` is what keeps them reachable. `False` returns
  exactly those 2,162 records and `True` returns the rest, so every station is
  reachable through one of the two. It is a separate parameter rather than a
  reserved `climate_zone` value, because that parameter's domain is already
  strings and a magic one could not be told from a real code.

  ([#203](https://github.com/idfkit/idfkit/pull/203))

### Fixed

- **The station browser's zone dropdown offered 7A and 8A as ASHRAE zones.** It
  parsed the zone as the label's first token, so it listed twenty-one zones
  where there are nineteen, and the two extras were the 2,162 records whose zone
  upstream could not determine, split into two buckets by a prefix that means
  nothing. It now lists the nineteen real zones plus one entry reading
  `Zone could not be determined`, which returns all 2,162. This is the same
  defect the new filter keys exist to prevent, in the page that reads the same
  field. ([#203](https://github.com/idfkit/idfkit/pull/203))

## [1.0.0-rc.3] - 2026-09-06

This release moves to `conformance-2026.11` and `governance-2026.15`. The corpus
level changes no case: 69 cases and 211 assertions, as `conformance-2026.10` had.
What moved is its runners, which had been reporting a false failure on
`preserve-edit-one-field`. `governance-2026.15` registers five names and renames
nothing.

`1.0.0-rc.2` shipped a writer that gave the file back and then rewrote more of an
edited object than the edit asked for. This release is that gap closed, and three
of the four items below were found by consumers reading the branch before it
merged rather than by this repository's own tests.

### Added

- **`IDFDocument.changed_objects()`**, the objects a preserving write will write
  afresh rather than reproduce. Empty for a document read with
  `preserve_formatting=True` and not edited since; every object for one read
  without it, because there is nothing to reproduce.

  It is the part a consumer cannot derive: a rename clears the record on every
  object that referred to the renamed one, so counting from your own edit log
  reports one where the answer is nine.

  **It is not "everything that will differ", and a removal is the case that
  separates the two.** A removed object is no longer in the document to be
  yielded, so this can return nothing for a write that changes the file. To ask
  whether the file will differ at all, compare the write with `raw_text`.

  `IDFObject.source_text` is the same record read one object at a time, and it is
  the retained text rather than a flag; this asks the question directly.

- **`IDFDocument.region_of(obj)`**, where an object's characters sit in
  `raw_text`, as a frozen `SourceSpan`. `None` for an object added since the read
  and for a document read without `preserve_formatting`.

  The span is where the object **was**, and stays answerable after it changes,
  which is the case it is for. Its end excludes whatever separated the object
  from the next, which a preserving write leaves in place, and **includes** a
  comment on the terminator's own line, which is the last field's comment and is
  rewritten with the object.

- **`IDFDocument.render_object(obj, field_comments=...)`**, one object rendered
  exactly as a preserving write would render it. The text that belongs in the
  span `region_of` returns, so the two compose into an edit that leaves the file
  where `write_idf` would have left it.

  The bare formatter is not this, which is why it exists. A preserving write
  hands it the object's own source text, so a caller who does not have that text
  gets the author's units and notes back as generated labels:
  `!- North Axis {deg}` becomes `!- North Axis`.

- **`SourceSpan`**, a frozen `start`/`end` pair of offsets into `raw_text`.
  Named a span rather than a region because in a building energy library
  "region" reads as a piece of a surface.

- **`field_comments` on `write_idf`**, `"preserve"` by default or `"generate"`
  to label every field. The escape hatch for a caller who wants the ordinary
  writer's labels without losing what the author wrote around them.

### Fixed

- **Values the author grouped onto one line stay on one line.** A reformatted
  object was written one value per line whatever the source said. Across the 693
  EnergyPlus 22.1.0 example files that is 21.5% of statements, with 690 of the
  693 containing at least one, and a full reformat would add 20.2% to the
  corpus's line count. A four-line surface became twelve.

  An object the author wrote entirely on one line comes back on one line, so
  `Timestep,4;` stays as written. That is another 11.3% of statements and the
  case that surprises on a file with no geometry in it.

- **The author's per-field comments survive an edit.** Changing one field
  rebuilt the comments on **every** field of the object, destroying anything the
  schema cannot regenerate: the field's unit, and any note the author left
  there. A field the author left bare stays bare, because absence is as much a
  thing the author wrote as the words are.

- **`!-` goes where EnergyPlus puts it.** `comment_column` is documented as a
  column and was applied as a width, so every comment landed one place right of
  the files it imitates. Measured across 1,504,802 comment lines whose content
  came back byte-identical, 91% moved by exactly one. On a preserving write that
  is the difference that shows: a rewritten object's comments stood one column
  clear of every untouched object around it, so each save left a visible seam.

  The `Version` line keeps its own fixed twenty-space gap, which is not a column
  and drifts with the length of the identifier. Regularising it would move the
  first line of every file this writer has produced, and a preserving write never
  reaches that path.

- **Trailing fields the author wrote out as blanks are kept.** The writer
  stopped at the last field that is set, so a run of commas the author wrote was
  dropped and their field-name comments went with them. One `Sizing:System` went
  from 38 lines to 22 on a single-field edit; corpus-wide it is 20,571 lines.
  Only on the preserving path: a write with nothing to reproduce trims as it
  always has.

- **An object at the end of a file no longer gains a blank line on every
  reformat.** The writer appended a fixed two newlines where the node's own
  trailing newlines, one for the last object, were the right thing to reuse.

- **`nocomment` output parses again.** Restructuring the emitter left the type
  name emitted last, which loads as nothing at all. The corpus caught it.

### Changed

- **`render_object` and `region_of` share one index over the syntax tree.** Each
  walked it separately, so the loop both docstrings recommend, over every changed
  object, was quadratic in the size of the file.

- **The `preserve_formatting` documentation states where the path stops being the
  cheap one.** A preserving write is cheapest where it is used and **crosses
  over** once most objects have changed, because it renders each of them and
  walks the tiling. On a 13 MB model with every object edited it is roughly four
  times slower than a formatting write. An edit touches a handful of objects, so
  this is a note for whoever benchmarks rather than a reason to choose
  differently.

## [1.0.0-rc.2] - 2026-09-06

### Fixed

- Writing a field the value it already holds no longer reformats the object.
  `_set_field` cleared the retained source text unconditionally, so assigning
  `zone.direction_of_relative_north` its own value turned `3.000` into `3` on
  the next `write_idf`. `_set_name` has compared before acting since it was
  written; `_set_field` now does the same.

- Removing an object from a document read from epJSON with
  `preserve_formatting=True` no longer reproduces the original text with the
  removed object still in it. The check asked the surviving objects whether
  they were unmodified, and a removed object is not among them to ask, so the
  output was a file that loads and misrepresents the model. The object count at
  read is now compared as well, which is what makes a removal visible to a
  check that can only see what is left.

- `version_first` is refused alongside `preserve_formatting=True`, as `indent`,
  `comment_column` and `ordering` already were. Asking to move the version
  statement while reproducing the original text is the same contradiction, and
  it was previously granted in silence.

- With `version_first` in that set, setting it away from its default now reads
  as a request to format on the default path too, rather than preserving the
  file and dropping the request without a word.

### Changed

- **An `output_type` other than `"standard"` now takes precedence over
  `preserve_formatting`, including over an explicit `True`.** It was the other
  way round: `write_idf(doc, "compressed", preserve_formatting=True)` returned
  the original text and dropped the requested form in silence.

  The two libraries disagreed about this, so a caller got a different file
  depending on which one they were holding. The form wins, because a different
  output form is a different artifact that the original text was never going to
  express, so producing it is honest. The contradiction that is refused, rather
  than resolved, is preservation together with a control that changes how an
  object is laid out: `indent`, `comment_column`, `ordering` and now
  `version_first`.

  A caller who wants the old behaviour asks for preservation without asking for
  a form, which is `write_idf(doc, preserve_formatting=True)`.

## [1.0.0-rc.1] - 2026-09-04

### Added

- `load_idf_with_diagnostics(path)` returns a `ParseResult` carrying the document
  and the recoverable findings from the parse: a skipped unknown type, a
  malformed object, a formatting tree that could not be linked. One call, with
  nothing to configure first.

  These findings were always produced. They went to the logging module and
  nowhere else, so reaching them meant installing a handler before the parse,
  and what arrived was a formatted sentence rather than a structured value.
  **Every log record still fires, unchanged**: this is a second way to reach
  the same findings, not a replacement, and code that installed a handler sees
  exactly what it saw before.

  There is no `strict_parsing` argument. A strict parse has no recoverable
  findings by definition, since the first one stops it. Findings that stop a
  parse still raise `IDFParseError`, which has always carried them on
  `.diagnostics`, and that path is unchanged.

  `ParseResult` is the same name, with the same two members in the same order,
  as the JavaScript library's.

- `ParseDiagnostic` gains a `code`, one of eight values shared with the
  JavaScript library and derived from this library's own exception hierarchy by
  dropping the `Error` suffix. It is the field to match on: the conformance
  corpus compares findings on `(code, line, obj_type)` and never on message
  text, so wording stays free to improve.

  Added as the last field, so every existing positional construction of a
  `ParseDiagnostic` keeps working.

- `write_idf` and `save_idf` take three new keyword arguments: `indent`,
  `comment_column`, and `ordering`. Every default is exactly what it was, so no
  file this library has ever written changes shape.

  `ordering` takes `"sorted"` or `"source"` rather than a boolean, because
  three orderings exist across the two libraries and two formats and a flag
  cannot say which is wanted. `"sorted"` is this writer's default. The
  `!-Option` directive follows it: `SortedOrder` as before when sorted, and
  `OriginalOrderTop` when `"source"`, because IDFEditor reads that line and it
  must state the order the file is actually in.

  The three land on `write_idf` and `save_idf` only. `write_epjson` and
  `save_epjson` do not take them: all three describe IDF text, and
  `write_epjson` already has an `indent` that means JSON indentation.

  Passing `preserve_formatting=True` together with any of the three raises:
  reproducing the original text and reformatting it are contradictory requests,
  and silently doing the first would be the wrong answer.

- `save_idf(doc, path, ...)` and `save_epjson(doc, path, ...)` write a serialized
  model to disk. They are the disk-writing half of the `write_*` split described
  under Changed.

- `idfkit.CONFORMANCE_LEVEL` names the cross-language conformance corpus level
  this release is checked against. It is not a version number and is not
  comparable to one: two installed libraries agree about the formats when they
  report the same level, whatever their own versions say. The equivalent constant
  is exported from `@idfkit/core` in JavaScript.

- `HTMLResult` and `HTMLTable` are importable from `idfkit.simulation`, beside
  `SQLResult`, `CSVResult`, and `ESOResult`. `result.html` returned a type you
  could not import from the module the documentation sent you to; reaching into
  `idfkit.simulation.parsers.html` is no longer necessary.

- New **"Developing with idfkit"** landing page documenting the
  `developing-with-idfkit` skill: what the bundled agent references are, why they
  are version-matched to the installed idfkit, and how to install the skill for
  Claude Code, Cursor, Copilot, Gemini CLI, and Codex.

- New **"Build your first model"** tutorial — a verified walkthrough that builds
  a complete two-storey office model from an empty document, then runs it through
  EnergyPlus and reads a result back, introducing the document, objects, the
  reference graph, validation, and the weather and simulation helpers along the
  way. ([79060da](https://github.com/idfkit/idfkit/commit/79060da))

### Changed

- **Breaking:** `write_idf()` and `write_epjson()` now only serialize to a string.
  Their `filepath` parameter is gone, along with the three `@overload` stanzas per
  function that existed solely to express "the return type depends on whether a
  path was passed". Writing to disk is now `save_idf()` and `save_epjson()`, which
  keep the `encoding`, `output_type`, `indent`, and `preserve_formatting`
  parameters they had. Replace `write_idf(doc, path)` with `save_idf(doc, path)`
  and `write_epjson(doc, path)` with `save_epjson(doc, path)`; a `write_*` call
  that already omitted the path is unchanged and now has a plain `str` return type
  instead of `str | None`. One operation, one verb: `write` serializes, `save`
  puts the result on disk.

- **Breaking:** the module surface of `idfkit` no longer leaks the names it
  imports to assemble itself. `idfkit.overload`, `idfkit.Literal`,
  `idfkit.TYPE_CHECKING`, `idfkit.logging`, `idfkit.annotations`, and
  `idfkit.PackageNotFoundError` were never in `__all__` and were never part of the
  API, but they were bound on the module and showed up in `dir(idfkit)` and in
  editor completion on `idfkit.`. Import them from `typing`, `logging`, and
  `importlib.metadata` instead.

- Reorganised the documentation site around the [Diátaxis](https://diataxis.fr)
  framework. The navigation is now grouped into Tutorials, How-to guides,
  Reference, and Explanation (plus Troubleshooting and the agent-facing
  "Developing with idfkit" bundle), each with a section landing page. Task-based
  pages were retitled to "How to …", reference material (environment variables,
  CLI) was regrouped under Reference, and design/architecture pages under
  Explanation. Every page kept its URL except `/idfkit-dev-guide/`, noted under
  Removed below. ([78035c5](https://github.com/idfkit/idfkit/commit/78035c5))

### Removed

- The `idfkit-dev-guide` page, which held a block of API notes to paste into a
  project's `CLAUDE.md`. It was published but never linked from the navigation,
  and had drifted from the library (it still advertised `doc.removeidfobject`
  and pre-0.15 `intersect_match()` behaviour). Agent-facing guidance now lives in
  the version-matched `developing-with-idfkit` skill that ships in the wheel, and
  is documented under "Developing with idfkit". **Breaking:** the
  `/idfkit-dev-guide/` URL now returns 404.

### Fixed

- `BatchResult` is a real `Sequence[SimulationResult]`. `for result in batch`,
  `enumerate(batch)`, `reversed(batch)`, `result in batch`, and slicing all worked
  at runtime through the legacy sequence protocol and were rejected by every type
  checker, so typed code had to write `batch.results` instead. The base class is
  now declared and the natural call type-checks.

- `validate_document()` no longer reports spurious range errors on EnergyPlus
  8.9.0 through 9.5.0. Those schemas are JSON Schema draft-04, where
  `exclusiveMinimum`/`exclusiveMaximum` are booleans qualifying the sibling
  `minimum`/`maximum`; idfkit compared values against the boolean itself, which
  Python coerces to `1`. Any value at or below 1 in a positive-bounded field was
  rejected, so a `Material` 0.2 m thick failed with
  `Value 0.2 must be greater than True`. Both dialects are now handled.

- Corrected the `idfkit tmy --json` help text, which claimed JSON output was
  "auto-enabled when piped if `--first`". No such auto-enabling exists — piped
  output is tab-separated (station list) or plain text (single download) unless
  `--json` is passed. Documentation updated to match. ([a32ba3d](https://github.com/idfkit/idfkit/commit/a32ba3d))
- The "Build your first model" tutorial no longer hard-codes EnergyPlus 24.1.
  It now pins the document to the version `find_energyplus()` discovers, falling
  back to `LATEST_VERSION` when EnergyPlus isn't installed. Previously the
  tutorial promised any supported version would work, but readers on EnergyPlus
  8.9 through 23.2 hit `VersionMismatchError` at the simulation step, because
  backward migration does not exist.
- Removed a hand-maintained `members:` allow-list from every API reference page.
  The lists silently dropped nine names that no longer existed in the source
  (`SQLResult.get_available_variables`, `WeatherStation.time_zone`,
  `DesignDayType.HUMIDIF_99_6`, and others) and omitted 68 real public members,
  including `SQLResult.list_variables()`. The pages now render every public
  member, so the reference matches the code in both directions.
- Corrected several documentation claims that contradicted the implementation: a
  non-existent on-disk cache for `geocode()` results (only `detect_location()`
  caches, to `ipgeo.json`), a rule that SQL key values must be upper-cased
  (`get_timeseries()` matches case-insensitively), and an outdated three-member
  `DayType` with a stale `evaluate()` signature on the schedule-evaluator page.
- Rewrote 76 cross-page link labels that still used pre-Diátaxis page titles, and
  pointed the Tutorials index's "Common tasks" link at the page of that name
  rather than at the How-to landing page.
- Listed `idfkit migrate` and `idfkit check` on the Reference landing page. Only
  `idfkit tmy` was shown, which made the CLI look weather-only.
- Restored the `Schedule:File` field semantics (`Column Number`,
  `Rows to Skip at Top`, `Column Separator`, `Minutes per Item`) to the
  schedule-evaluator page, and gave the `simulate()` parameter pointer on
  "How to run a simulation" its own heading so it appears in the page's contents.

### Migration

The two breaking changes above are both mechanical, but the `write_*` split is
worth knowing by its symptoms, because **neither failure names the cause**.

| Before                     | After                     |
| -------------------------- | ------------------------- |
| `write_idf(doc, path)`     | `save_idf(doc, path)`     |
| `write_epjson(doc, path)`  | `save_epjson(doc, path)`  |
| `write_idf(doc)`           | unchanged, now returns `str` rather than `str \| None` |

`write_epjson(doc, path)` now passes your path as the `indent` argument, so it
fails inside the serializer:

```
TypeError: can't multiply sequence by non-int of type 'PosixPath'
```

`write_idf(doc, path)` passes it as `output_type`, which is worse, because it
does not fail at all. It returns the serialized string, writes nothing, and
leaves an empty file behind. The failure surfaces later and somewhere else, most
often as:

```
VersionNotFoundError: Could not detect EnergyPlus version in file: ...
```

on a file that is empty because nothing was ever written to it. If you meet
either of these after upgrading, search your code for `write_idf(` and
`write_epjson(` called with two positional arguments.

A type checker catches both immediately: `pyright` and `mypy` both reject
`write_idf(doc, path)` against the new signature. If you run neither, the grep
above is the check.

**Checked against a real consumer.** `idfkit-mcp` upgraded across this release
with **seven changed call sites**, every one of them this rename. Nothing else in
the release reached it, and `pyright` was clean afterwards.

## [0.15.0] - 2026-07-07

### Added

- `intersect_and_match(doc, options=None)` — a robust intersect-and-split surface matcher. Coplanar, oppositely-facing surfaces from adjacent zones that overlap are split into congruent matched fragments (interior `Surface` boundary, cross-referenced) plus exterior remainders. A single long wall shared with several smaller neighbouring zones is split into one matched fragment per neighbour (the one-to-many case the old matcher could not handle). Works for walls and horizontal floor/ceiling pairs, re-homes detailed windows onto the fragment that contains them (a window straddling a cut leaves the surface unsplit and is reported, never silently clipped), and returns a typed `MatchReport`. Tunable via `MatchOptions` (tolerances, snap grid, sliver thresholds, surface classes). Convex-preserving and dependency-free. ([#173](https://github.com/idfkit/idfkit/pull/173))

### Changed

- **Breaking:** `intersect_match()` now intersects **and splits** surfaces instead of only linking congruent pairs. Previously it matched only same-size surfaces (areas within ±10%), bound each surface to at most one partner, and only considered `Wall` surfaces; it now splits partially-overlapping and unequal surfaces, matches every overlapping neighbour, and also matches `Floor`, `Ceiling`, and `Roof` surfaces. It is now a thin wrapper over `intersect_and_match()` with default options (still returns `None`). Models with partially-overlapping coplanar surfaces, or with non-wall surfaces that happen to be coplanar and oppositely-facing, will gain interior boundaries and split surfaces where the old behaviour left them exterior. ([#173](https://github.com/idfkit/idfkit/pull/173))

## [0.14.0] - 2026-06-11

### Added

- `SimulationResult` is now a context manager and exposes `SimulationResult.close()`. Closing releases the SQLite connection opened lazily by `result.sql` (and deletes the temporary copy made for remote file system backends). ([#170](https://github.com/idfkit/idfkit/pull/170))
- EnergyPlus discovery now checks `/opt/eplus`, the standard install location in Claude Code web sessions, after `$PATH` and before the platform default directories. ([#167](https://github.com/idfkit/idfkit/pull/167))

### Changed

- IDF files written by idfkit now carry a `!-Generator idfkit v<version>` header instead of crediting archetypal. ([#168](https://github.com/idfkit/idfkit/pull/168))

### Fixed

- Reading `result.sql` left a SQLite connection open for the lifetime of the `SimulationResult`, which on Windows kept an OS-level lock on `eplus.sql` and made deleting the run directory fail with `PermissionError [WinError 32]` (e.g. when the run directory lived inside a `tempfile.TemporaryDirectory`). The connection now releases its handle when the result is closed — use `with simulate(...) as result:` or call `result.close()` before removing the run directory. As a safety net, `SQLResult` also closes its connection on garbage collection. ([#170](https://github.com/idfkit/idfkit/pull/170))

## [0.13.0] - 2026-05-26

### Added

- High-performance ESO/MTR reader (`ESOResult` in `idfkit.simulation.parsers.eso`), exposed via `SimulationResult.eso` / `SimulationResult.mtr` (plus `async_eso()` / `async_mtr()` and a new `mtr_path`). EnergyPlus `.eso` Standard Output and `.mtr` Meter files share one grammar and one reader. The dictionary is parsed eagerly but the data section lazily: `get_column(name, key)` runs a single byte-level scan that float-parses only the requested variable, so reading a few variables from a large file does not pay to parse the whole file; `from_file(..., eager=True)` (or accessing `.columns`) materializes every variable in one pass into compact `array` buffers. Environment-aware (design days vs run period), handles all reporting frequencies, and uses the same reference-year-2017 timestamps and hour-24 rollover as the SQL reader. Pure Python, zero new dependencies; optional `to_dataframe()` via `idfkit[dataframes]`. Includes `benchmarks/bench_eso.py` comparing against esoreader, opyplus, pyeso, db-eplusout-reader, and the native ReadVarsESO. ([#163](https://github.com/idfkit/idfkit/pull/163))
- Agent-readable reference documentation packaged with the wheel at `idfkit/.agents/skills/developing-with-idfkit/`. Contains a `SKILL.md` dispatch document plus 16 focused topic references (document & objects, parsing, writing, schema & validation, reference tracking, geometry, geometry builders & zoning, HVAC templates, HVAC loops, simulation execution, result parsing, weather data, schedule evaluation, thermal properties, visualization, version migration). Reference files are accessible via `importlib.resources`, surfaced to AI coding assistants by tooling such as `idfkit-mcp`, and published on the docs site under "Developing with idfkit". Every code example is type-checked by pyright. ([#160](https://github.com/idfkit/idfkit/issues/160))

### Changed

- The bundled agent references are now **generated**, not hand-written. Example code lives in pyright-checked snippet files under `docs/snippets/agent_references/`; prose lives in templates under `docs/agent-references/`; `idfkit.codegen.bake_references` inlines the snippets into the bundled markdown. A strict pyright execution environment (`docs/snippets/agent_references`) keeps the drift-catching rules on, and a `check-baker` gate (mirroring `check-stubs`) fails CI if the committed bundle is stale. This replaces the ast-based validator from the initial drop, which structurally could not catch property-vs-method, dataclass-field, or argument-type drift. ([#160](https://github.com/idfkit/idfkit/issues/160))

### Fixed

- `idfkit.__version__` now reflects the installed package version, read from package metadata via `importlib.metadata`, instead of the hardcoded `"0.1.0"` literal it had always reported regardless of the installed release. Falls back to `"0.0.0+unknown"` when package metadata is unavailable (e.g. running from a source tree that was never installed). ([#161](https://github.com/idfkit/idfkit/pull/161))
- Reference-doc examples now match the live API, with pyright as the gate. The first drop's ast validator plus a manual audit fixed one batch (`set_wwr` single-float, `prep_outputs` no-kwargs, `get_holidays`/`extract_special_days` `(doc, year)`, `DesignDayManager.from_station`/`apply_to_model`, `apply_ashrae_sizing` `"general"`/`"90.1"` presets, `DesignDayType.COOLING_DB_0_4`, `SQLResult.to_dataframe` timeseries-only, `bounding_box` Optional, `footprint_courtyard` `outer_*`/`inner_*`, `ZoneFootprint(name_suffix=)`, `scale_building(factor=)`, `split_horizontal_surface(doc, surface, region=)`, `IDFParser(...).parse()`, `migrate(model, ...) -> MigrationReport`, `SimulationCache(cache_dir=)`, schedule `type_limits=`, `plot_*(sql, zones=[...])`, `plan_migration_chain(source=, target=)`, config-based `view_*` with `z_cut`/`separation`, `ColorBy.BOUNDARY_CONDITION`, `SVGConfig` fields, `gas_gap_resistance(gas_type, thickness, temperature_k, delta_t)`). Routing the examples through pyright then surfaced a further batch the validator could not see: `doc.all_objects` is a property (not `all_objects()`); `WeatherStation` fields are `country`/`state`/`wmo`/`elevation`/`timezone`/`source`/`url` (not `country_code`/`region`/`wmo_id`/`elevation_m`/`time_zone_offset_hours`/`tmyx_range`/`epw_url`/`ddy_url`); `MigrationDiff` exposes `added_object_types`/`removed_object_types`/`object_count_delta`/`field_changes`; `LayerThermalProperties.name`/`obj_type` (not `material_name`/`material_type`); `VariableInfo.frequency`, `EnvironmentInfo.name`, `OutputVariable.key`/`frequency`, `HTMLTable.title`; `validate_object(obj, schema)` requires the schema; `polygon_contains_2d` is polygon-in-polygon; `plot_day`/`plot_week` take `year`/`month`/`day` / `year`/`week`. ([#160](https://github.com/idfkit/idfkit/issues/160))

## [0.12.2] - 2026-05-19

### Added

- `idfkit.weather.designday.sanitize_ddy_file()` for cleaning a DDY file outside the downloader flow. ([#156](https://github.com/idfkit/idfkit/issues/156))

### Fixed

- `WeatherDownloader.download()` now blanks out the literal `N` placeholder token found in `SizingPeriod:DesignDay` numeric fields of extracted `.ddy` files. Some OneBuilding TMYx archives ship this placeholder when source data is unavailable, which previously caused EnergyPlus to reject the file with a type-constraint fatal. Affected design day names are logged at WARNING. ([#156](https://github.com/idfkit/idfkit/issues/156))
- EnergyPlus subprocesses (simulation, ExpandObjects, migration transition binaries) now have stdin explicitly redirected to `DEVNULL` instead of inheriting the parent's stdin. Prevents hangs on Windows when the parent process has a console attached. ([#158](https://github.com/idfkit/idfkit/pull/158))

## [0.12.1] - 2026-05-06

### Fixed

- RDD/MDD parsers now match `Output:VariableDictionary, IDF` lines that include the `Zone Average` / `HVAC Sum` descriptor between `!-` and the units bracket. Previously `OutputVariableIndex.from_simulation()` silently returned zero variables on real EnergyPlus output. ([#155](https://github.com/idfkit/idfkit/pull/155))
- MDD parser now recognizes `Output:Meter:Cumulative`, `Output:Meter:MeterFileOnly`, and `Output:Meter:Cumulative:MeterFileOnly` lines instead of silently skipping them. Cumulative variants are dropped from the result for now (a TODO tracks modeling all four variants on `OutputMeter`). ([#155](https://github.com/idfkit/idfkit/pull/155))

### Added

- RDD/MDD parsers now also accept the `Output:VariableDictionary, Regular` format (the EnergyPlus default). Both formats produce the same `OutputVariable` / `OutputMeter` set; for Regular lines, `key` is synthesized as `"*"` and `frequency` as `"hourly"` to match the IDF form. ([#155](https://github.com/idfkit/idfkit/pull/155))
- `DictionaryParseWarning` is emitted when `parse_rdd` / `parse_mdd` produce zero entries from a non-empty file, surfacing format mismatches that would otherwise fail silently. ([#155](https://github.com/idfkit/idfkit/pull/155))

## [0.12.0] - 2026-05-05

### Added

- `simulate()` now forwards a `preprocessor_timeout` parameter to ExpandObjects, Slab, and Basement runs. ([#152](https://github.com/idfkit/idfkit/pull/152))

### Changed

- IDFObject field reads are roughly 4x faster after hot-path slimming. ([f973e60](https://github.com/idfkit/idfkit/commit/f973e60))
- IDFObject field writes are ~43% faster via `to_python_name` caching. ([e76f83e](https://github.com/idfkit/idfkit/commit/e76f83e))
- IDFCollection string lookups are faster: string keys now bypass the type-check branch in `__getitem__`. ([4bde898](https://github.com/idfkit/idfkit/commit/4bde898))

## [0.11.1] - 2026-04-28

### Fixed

- `IDFObject.copy()` now preserves `wrapper_key` and `ext_inner_names`, so copies of objects with extensible arrays round-trip correctly. ([#150](https://github.com/idfkit/idfkit/pull/150))

## [0.11.0] - 2026-04-28

### Added

- Selective ZIP extraction in weather downloads via a new `only=` parameter on `download()`, so callers can pull just the EPW or DDY without unpacking the whole archive. ([#144](https://github.com/idfkit/idfkit/pull/144))

### Changed

- Typing improvements across the public API: `write_idf` / `write_epjson` overloads ([#145](https://github.com/idfkit/idfkit/pull/145)), `IDFCollection.get` overload ([#146](https://github.com/idfkit/idfkit/pull/146)), `TimeSeriesResult.to_dataframe()` annotated as `pd.DataFrame` ([#147](https://github.com/idfkit/idfkit/pull/147)), and `TimeSeriesResult.plot` backend parameter narrowed ([#148](https://github.com/idfkit/idfkit/pull/148)).

## [0.10.3] - 2026-04-27

### Changed

- `IDFDocument.add()` now emits a `DeprecationWarning` when it has to rewrite flat-extensible kwargs into the canonical array form. Callers should pass extensibles using the canonical API. ([#143](https://github.com/idfkit/idfkit/pull/143))

## [0.10.2] - 2026-04-27

### Fixed

- `FieldDescription.field_type` now preserves `anyOf` unions from the schema instead of collapsing them, so introspection of polymorphic fields is accurate. ([#142](https://github.com/idfkit/idfkit/pull/142))

## [0.10.1] - 2026-04-27

### Fixed

- Weather station index now falls back to the bundled index when the user cache was written by an older schema version, instead of failing on load. ([dcde4b7](https://github.com/idfkit/idfkit/commit/dcde4b7))

## [0.10.0] - 2026-04-27

### Added

- Canonical extensible-array storage and access API. Extensible groups are now read and written as arrays through a stable interface rather than via flat indexed kwargs. ([#140](https://github.com/idfkit/idfkit/pull/140))
- `idfkit tmy --nearby` auto-detects the user's location from IP and finds the closest TMY stations. ([#134](https://github.com/idfkit/idfkit/pull/134))
- Throttled freshness check for the weather station index, so the bundled index is updated when stale without nagging on every run. ([#137](https://github.com/idfkit/idfkit/pull/137))
- Environment variables reference page in the documentation. ([#138](https://github.com/idfkit/idfkit/pull/138))
- Richer station filters and a mobile-friendly layout in the TMY browser. ([#139](https://github.com/idfkit/idfkit/pull/139))
- Docstrings are now threaded into generated type stubs. ([#141](https://github.com/idfkit/idfkit/pull/141))

### Changed

- **Breaking:** `IDFDocument.add()`'s `data=` kwarg has been renamed to `fields=`. Update call sites accordingly. ([28c742d](https://github.com/idfkit/idfkit/commit/28c742d))
- Weather station index switched from Excel to KML format and now carries climate-zone metadata. The optional `[weather]` extra is no longer required for the bundled index to work — references to it have been removed from the docs. ([#136](https://github.com/idfkit/idfkit/pull/136), [4499c5c](https://github.com/idfkit/idfkit/commit/4499c5c))
- `doc["Type"]` access path was reworked alongside the canonical extensible API; behavior is preserved but the underlying storage is different. ([#141](https://github.com/idfkit/idfkit/pull/141))

## [0.9.0] - 2026-04-21

### Added

- `idfkit tmy` CLI subcommand for fetching TMYx weather data, with VHS tape recordings in the docs. ([#132](https://github.com/idfkit/idfkit/pull/132), [#133](https://github.com/idfkit/idfkit/pull/133))

## [0.8.0] - 2026-04-16

### Added

- EnergyPlus 26.1.0 schema is now bundled and supported. ([6060742](https://github.com/idfkit/idfkit/commit/6060742))
- `idfkit migrate` CLI subcommand for IDF version migration from the command line. ([#131](https://github.com/idfkit/idfkit/pull/131))

## [0.7.1] - 2026-04-16

### Fixed

- Concurrent migrations no longer collide on `audit.out`: each migration step runs in its own isolated CWD. ([#130](https://github.com/idfkit/idfkit/pull/130))

## [0.7.0] - 2026-04-15

### Added

- IDF version migration with both synchronous and asynchronous orchestrators, so models can be upgraded across EnergyPlus versions programmatically. ([#128](https://github.com/idfkit/idfkit/pull/128))

## [0.6.5] - 2026-04-03

### Added

- Windows drive root is now consulted by EnergyPlus auto-discovery, so installs at `C:\EnergyPlusV*` are found without manual configuration. ([#122](https://github.com/idfkit/idfkit/pull/122))

### Changed

- Project test coverage raised to ~100% across schedules, weather, simulation, parsers, document/schema, validation, introspection, exceptions, geometry, codegen, visualization, and the eppy compatibility layer. No user-visible API change, but the regression surface is now substantially smaller. ([#100](https://github.com/idfkit/idfkit/pull/100), [#101](https://github.com/idfkit/idfkit/pull/101), [#102](https://github.com/idfkit/idfkit/pull/102), [#103](https://github.com/idfkit/idfkit/pull/103), [#104](https://github.com/idfkit/idfkit/pull/104), [#105](https://github.com/idfkit/idfkit/pull/105), [#106](https://github.com/idfkit/idfkit/pull/106), [#110](https://github.com/idfkit/idfkit/pull/110), [#111](https://github.com/idfkit/idfkit/pull/111), [#112](https://github.com/idfkit/idfkit/pull/112), [#113](https://github.com/idfkit/idfkit/pull/113), [#114](https://github.com/idfkit/idfkit/pull/114), [#115](https://github.com/idfkit/idfkit/pull/115), [#116](https://github.com/idfkit/idfkit/pull/116), [#117](https://github.com/idfkit/idfkit/pull/117), [#118](https://github.com/idfkit/idfkit/pull/118))

## [0.6.4] - 2026-03-31

### Fixed

- Four bugs surfaced by stress testing across the parser and document layers. ([#99](https://github.com/idfkit/idfkit/pull/99))
- `Version` is now normalized as a regular collection entry rather than a special-cased object, fixing inconsistencies in iteration and lookup. ([#119](https://github.com/idfkit/idfkit/pull/119), [#120](https://github.com/idfkit/idfkit/pull/120))

## [0.6.3] - 2026-03-27

### Changed

- Public API surface of the `objects` module has been tightened — internal helpers no longer leak as importable names. ([#98](https://github.com/idfkit/idfkit/pull/98))
- Extensible field names are now normalized to the epJSON schema convention. ([#97](https://github.com/idfkit/idfkit/pull/97))

### Fixed

- Extensible field handling: `field_order` is maintained correctly across mutations, and schedule parsing no longer mishandles extensible groups. ([#96](https://github.com/idfkit/idfkit/pull/96))
- Various dead URLs across the project documentation. ([#84](https://github.com/idfkit/idfkit/pull/84))

## [0.6.2] - 2026-03-26

### Added

- `IDFCollection` now supports retrieval of unnamed/singleton objects. ([#94](https://github.com/idfkit/idfkit/pull/94))

## [0.6.1] - 2026-03-26

### Fixed

- Extensible field introspection and reference detection now work correctly. ([#92](https://github.com/idfkit/idfkit/pull/92), [#93](https://github.com/idfkit/idfkit/pull/93))

## [0.6.0] - 2026-03-25

### Changed

- **Breaking:** Strict field access is now the default — accessing an unknown field raises instead of returning `None`. Pass `strict=False` to opt out where the previous behavior is needed. ([#91](https://github.com/idfkit/idfkit/pull/91))
- **Breaking:** `strict` parameters were renamed across the API for consistency. Review call sites that pass strict-mode flags. ([#90](https://github.com/idfkit/idfkit/pull/90))
- Exception hierarchy now inherits from a common `IdfKitError` base and includes documentation URLs pointing at the relevant concept page. ([#89](https://github.com/idfkit/idfkit/pull/89))
- CST scanner optimized with regex; extensible field handling sped up. ([#82](https://github.com/idfkit/idfkit/pull/82))

### Added

- Documentation URL builder module that backs the new exception messages. ([#85](https://github.com/idfkit/idfkit/pull/85))
- PR doc preview comments now link to the changed pages. ([#83](https://github.com/idfkit/idfkit/pull/83))

### Fixed

- IDF type name resolution is now case-insensitive, matching EnergyPlus's own behavior. ([#81](https://github.com/idfkit/idfkit/pull/81))
- `set_wwr` now preserves construction names and cross-references on the rebuilt fenestration. ([#80](https://github.com/idfkit/idfkit/pull/80))

## [0.5.0] - 2026-03-14

### Added

- `new_document()` accepts a `strict` parameter to control field-access strictness up-front. ([#74](https://github.com/idfkit/idfkit/pull/74))
- Type-safety and performance improvements for `IDFDocument` and stub generation. ([#75](https://github.com/idfkit/idfkit/pull/75))

### Changed

- Renamed the experiment parameter from `experiment` to `runnable` in batch APIs. ([#73](https://github.com/idfkit/idfkit/pull/73))

### Fixed

- `get_surface_coords` no longer crashes when `number_of_vertices` is blank. ([#78](https://github.com/idfkit/idfkit/pull/78))

## [0.4.0] - 2026-03-03

### Added

- Weather search and direct download by EPW filename, in addition to lookup by station ID and coordinates. ([#69](https://github.com/idfkit/idfkit/pull/69))
- Block stacking with `base_elevation` and horizontal adjacency linking, for assembling multi-block models programmatically. ([#67](https://github.com/idfkit/idfkit/pull/67))

## [0.3.1] - 2026-03-02

### Fixed

- Strict IDF parser now raises informative errors on malformed input instead of failing partway through with unrelated tracebacks. ([#64](https://github.com/idfkit/idfkit/pull/64))

## [0.3.0] - 2026-02-26

### Added

- EnergyPlus version compatibility checker for Python files (used to validate that snippets and user code target a supported version). ([#59](https://github.com/idfkit/idfkit/pull/59))
- `validate_document` and `new_document` now seed and enforce schema singleton uniqueness via `maxProperties`. ([#58](https://github.com/idfkit/idfkit/pull/58), [#60](https://github.com/idfkit/idfkit/pull/60), [#61](https://github.com/idfkit/idfkit/pull/61))
- Enhanced extensible-object handling in `IDFDocument` and introspection. ([#57](https://github.com/idfkit/idfkit/pull/57))

## [0.2.0] - 2026-02-20

### Added

- Comprehensive logging throughout idfkit modules — every parser, simulation, and weather subsystem now logs at consistent levels. ([#53](https://github.com/idfkit/idfkit/pull/53))
- User documentation for the `create_building` API and the zoning module. ([#52](https://github.com/idfkit/idfkit/pull/52))

### Changed

- IDF/epJSON loading is approximately 2.4x faster via per-type parsing cache. ([18e620e](https://github.com/idfkit/idfkit/commit/18e620e))
- Lookup of all objects of a given type is approximately 60x faster: `__getitem__` now uses a single dict lookup instead of scanning. ([568e2d5](https://github.com/idfkit/idfkit/commit/568e2d5))

## [0.1.1] - 2026-02-12

### Added

- Comprehensive eppy compatibility layer (`idfkit._compat`) and additional geometry operations, easing migration from eppy. ([#46](https://github.com/idfkit/idfkit/pull/46))
- `AsyncFileSystem` protocol so async simulation pipelines no longer block the event loop on filesystem I/O. ([#40](https://github.com/idfkit/idfkit/pull/40))
- Documentation tutorials for using idfkit with Scythe distributed experiments and Celery. ([#42](https://github.com/idfkit/idfkit/pull/42), [#43](https://github.com/idfkit/idfkit/pull/43))

### Fixed

- Tutorial bugs surfaced during end-to-end cloud simulation testing. ([#45](https://github.com/idfkit/idfkit/pull/45), [#47](https://github.com/idfkit/idfkit/pull/47))
- HTML result detection in the simulation result parser. ([#47](https://github.com/idfkit/idfkit/pull/47))

## [0.1.0] - 2026-02-11

Initial public release.

### Added

- IDF and epJSON parser, writer, and round-trip support.
- `IDFDocument`, `IDFObject`, and name-indexed `IDFCollection` core data model with O(1) lookups. ([#3](https://github.com/idfkit/idfkit/pull/3))
- `ReferenceGraph` that tracks cross-object references and updates automatically on rename.
- Schema-driven validation against bundled epJSON schemas.
- Bundled schemas covering EnergyPlus 8.9.0 through 25.2.0. ([#4](https://github.com/idfkit/idfkit/pull/4))
- EnergyPlus simulation execution: synchronous, asynchronous (`async_simulate`), and batch runners with content-addressed result caching. ([#10](https://github.com/idfkit/idfkit/pull/10), [#17](https://github.com/idfkit/idfkit/pull/17))
- Preprocessor support for `ExpandObjects`, `Slab`, and `Basement`. ([#15](https://github.com/idfkit/idfkit/pull/15))
- Simulation progress callbacks. ([#18](https://github.com/idfkit/idfkit/pull/18))
- Weather module: ~17k-station search index, EPW/DDY download with local cache, design-day injection, and Nominatim-backed geocoding. ([#8](https://github.com/idfkit/idfkit/pull/8))
- Schedule evaluation engine covering all eight EnergyPlus schedule types, usable without running a simulation.
- Thermal property calculations: R/U-values, SHGC, gas mixture properties.
- 3D building geometry visualization with SVG output, including dark-mode support. ([#13](https://github.com/idfkit/idfkit/pull/13))
- Performance benchmarks comparing idfkit against eppy and opyplus. ([#5](https://github.com/idfkit/idfkit/pull/5))
- MkDocs Material documentation site with a full API reference, an eppy migration guide, and a getting-started Jupyter notebook. ([#2](https://github.com/idfkit/idfkit/pull/2))

[Unreleased]: https://github.com/idfkit/idfkit/compare/v1.4.1...HEAD
[1.4.1]: https://github.com/idfkit/idfkit/compare/v1.4.0...v1.4.1
[1.4.0]: https://github.com/idfkit/idfkit/compare/v1.3.0...v1.4.0
[1.3.0]: https://github.com/idfkit/idfkit/compare/v1.3.0-rc.2...v1.3.0
[1.3.0-rc.2]: https://github.com/idfkit/idfkit/compare/v1.3.0-rc.1...v1.3.0-rc.2
[1.3.0-rc.1]: https://github.com/idfkit/idfkit/compare/v1.2.0...v1.3.0-rc.1
[1.2.0]: https://github.com/idfkit/idfkit/compare/v1.1.1...v1.2.0
[1.1.1]: https://github.com/idfkit/idfkit/compare/v1.1.0...v1.1.1
[1.1.0]: https://github.com/idfkit/idfkit/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/idfkit/idfkit/compare/v1.0.0-rc.6...v1.0.0
[1.0.0-rc.6]: https://github.com/idfkit/idfkit/compare/v1.0.0-rc.5...v1.0.0-rc.6
[1.0.0-rc.5]: https://github.com/idfkit/idfkit/compare/v1.0.0-rc.4...v1.0.0-rc.5
[1.0.0-rc.4]: https://github.com/idfkit/idfkit/compare/v1.0.0-rc.3...v1.0.0-rc.4
[1.0.0-rc.3]: https://github.com/idfkit/idfkit/compare/v1.0.0-rc.2...v1.0.0-rc.3
[1.0.0-rc.2]: https://github.com/idfkit/idfkit/compare/v1.0.0-rc.1...v1.0.0-rc.2
[1.0.0-rc.1]: https://github.com/idfkit/idfkit/compare/v0.15.0...v1.0.0-rc.1
[0.15.0]: https://github.com/idfkit/idfkit/compare/v0.14.0...v0.15.0
[0.14.0]: https://github.com/idfkit/idfkit/compare/v0.13.0...v0.14.0
[0.13.0]: https://github.com/idfkit/idfkit/compare/v0.12.2...v0.13.0
[0.12.2]: https://github.com/idfkit/idfkit/compare/v0.12.1...v0.12.2
[0.12.1]: https://github.com/idfkit/idfkit/compare/v0.12.0...v0.12.1
[0.12.0]: https://github.com/idfkit/idfkit/compare/v0.11.1...v0.12.0
[0.11.1]: https://github.com/idfkit/idfkit/compare/v0.11.0...v0.11.1
[0.11.0]: https://github.com/idfkit/idfkit/compare/v0.10.3...v0.11.0
[0.10.3]: https://github.com/idfkit/idfkit/compare/v0.10.2...v0.10.3
[0.10.2]: https://github.com/idfkit/idfkit/compare/0.10.1...v0.10.2
[0.10.1]: https://github.com/idfkit/idfkit/compare/0.10.0...0.10.1
[0.10.0]: https://github.com/idfkit/idfkit/compare/0.9.0...0.10.0
[0.9.0]: https://github.com/idfkit/idfkit/compare/0.8.0...0.9.0
[0.8.0]: https://github.com/idfkit/idfkit/compare/0.7.1...0.8.0
[0.7.1]: https://github.com/idfkit/idfkit/compare/0.7.0...0.7.1
[0.7.0]: https://github.com/idfkit/idfkit/compare/0.6.5...0.7.0
[0.6.5]: https://github.com/idfkit/idfkit/compare/v0.6.4...0.6.5
[0.6.4]: https://github.com/idfkit/idfkit/compare/v0.6.3...v0.6.4
[0.6.3]: https://github.com/idfkit/idfkit/compare/v0.6.2...v0.6.3
[0.6.2]: https://github.com/idfkit/idfkit/compare/v0.6.1...v0.6.2
[0.6.1]: https://github.com/idfkit/idfkit/compare/v0.6.0...v0.6.1
[0.6.0]: https://github.com/idfkit/idfkit/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/idfkit/idfkit/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/idfkit/idfkit/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/idfkit/idfkit/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/idfkit/idfkit/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/idfkit/idfkit/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/idfkit/idfkit/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/idfkit/idfkit/releases/tag/v0.1.0
