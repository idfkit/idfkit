# Developing with idfkit

idfkit is a fast, modern EnergyPlus IDF/epJSON toolkit for Python. It provides O(1) object lookups, automatic cross-reference tracking, schema-driven validation, geometry helpers, and a simulation runner that wraps EnergyPlus. This skill folder is the entrypoint for agents writing code against idfkit.

## How to use this skill

Read `references/<topic>.md` for focused, task-oriented guidance. Each reference is self-contained and includes runnable code examples mined from the linted `agent_references/snippets/` directory and the test suite. When in doubt, fetch the smallest reference that covers your task — don't pre-load everything.

## Reference index

| Task | Reference |
|---|---|
| Build, load, query, or modify a model | [document-and-objects.md](references/document-and-objects.md) |
| Read fields and group keys (vertex coordinates) without `None` guards; handle a model missing a required one (`MissingRequiredFieldError`) | [document-and-objects.md](references/document-and-objects.md) |
| Type a model of an older EnergyPlus release for that release | [document-and-objects.md](references/document-and-objects.md) |
| Write typed code for any release, one release, or a range of releases; choose between pyright and `idfkit check` | [document-and-objects.md](references/document-and-objects.md) |
| Parse `.idf` / `.epJSON` files | [parsing-idf-epjson.md](references/parsing-idf-epjson.md) |
| Write `.idf` / `.epJSON` files | [writing-output.md](references/writing-output.md) |
| Validate a model against the schema | [schema-and-validation.md](references/schema-and-validation.md) |
| Find or update cross-references between objects | [reference-tracking.md](references/reference-tracking.md) |
| Compute surface area, zone volume, azimuth, WWR | [geometry-and-surfaces.md](references/geometry-and-surfaces.md) |
| Build a building footprint and zone it | [geometry-builders-and-zoning.md](references/geometry-builders-and-zoning.md) |
| Build a footprint with a courtyard or hole (no slit polygons) | [geometry-builders-and-zoning.md](references/geometry-builders-and-zoning.md) |
| Stand up an HVAC system quickly with `HVACTemplate:*` | [hvac-templates.md](references/hvac-templates.md) |
| Hand-author `AirLoopHVAC` / `PlantLoop` / `CondenserLoop` | [hvac-loops.md](references/hvac-loops.md) |
| Check how HVAC nodes connect; trace flow up or downstream; find which loop a component sits on; rename a node | [hvac-topology.md](references/hvac-topology.md) |
| Walk references and HVAC node connections together around an object; export the model as a graph for networkx or d3 | [model-graph.md](references/model-graph.md) |
| Run EnergyPlus simulations (sync, async, batch) | [simulation-execution.md](references/simulation-execution.md) |
| Parse SQL / CSV / ESO / MTR / ERR simulation output; link results and warnings to model objects (`ResultIndex`) | [result-parsing.md](references/result-parsing.md) |
| Find a weather station, download EPW/DDY, inject design days | [weather-data.md](references/weather-data.md) |
| Evaluate `Schedule:*` objects to time series | [schedule-evaluation.md](references/schedule-evaluation.md) |
| Compute R-value, U-value, SHGC, gas mixture properties | [thermal-properties.md](references/thermal-properties.md) |
| Render building geometry to 3D or SVG | [visualization.md](references/visualization.md) |
| Migrate a model forward across EnergyPlus versions | [version-migration.md](references/version-migration.md) |
| Share models between threads, or run on free-threaded Python (`3.14t`) | [threading.md](references/threading.md) |

## Conventions used in every reference

- **Imports come from `idfkit` directly** unless the symbol lives in a sub-package (`idfkit.hvac`, `idfkit.graph`, `idfkit.simulation`, `idfkit.weather`, `idfkit.schedules`, `idfkit.thermal`, `idfkit.visualization`). Every public module lists its API in `__all__`; a name you can import from a module but that is not in its `__all__` is an internal helper that may change without notice, so do not build on it. The exception is the object classes type checkers see in `idfkit.document` and `idfkit.versioned` (`Zone`, `AnyZone`, `People_v8_9_to_v9_4`), which exist only in their stubs.
- **Python 3.10+** syntax: `tuple[int, int, int]`, `from __future__ import annotations` in real code.
- **Strict mode is the default**: unknown field names raise `InvalidFieldError`, and a value assigned or passed to `update()` is checked as `add()` checks it (`ValidationFailedError`). Pass `strict=False` only as a tolerant migration fallback; it relaxes attribute reads and writes, not `add()` or `update()`, which refuse unknown keys in every mode.
- **EnergyPlus version is part of every document**: `doc.version` is a `tuple[int, int, int]`. The latest supported version is exposed as `idfkit.LATEST_VERSION`.
- **Code snippets in references are mined from `agent_references/snippets/`** — they are linted with `ruff` and type-checked with `pyright`, so they run as-is.

## Common pitfalls

- `IDFObject` field names use Python-style snake_case (`zone.x_origin`, not `zone["X Origin"]`). The schema's IDD field names map to attribute names automatically.
- In type-checked code, create objects through their collection, `doc.zones.add("Office", ceiling_height=3.0)` (or `doc["Zone"].add(...)`), not `doc.add("Zone", ...)`: the collection's `add()` checks the field names and values and returns the typed class, while `doc.add()` takes strings a type checker cannot check. See [document-and-objects.md](references/document-and-objects.md).
- Renaming an object via `obj.name = "new"` propagates through the reference graph automatically. **Node names are not references**: editing one node field leaves the other ends stale. Rename a node with `doc.rename_node(old, new)` — see [hvac-topology.md](references/hvac-topology.md).
- `HVACTemplate:*` objects must be expanded before EnergyPlus can simulate them. Either call `doc.expand(...)` explicitly, or pass `expand_objects=True` to `simulate(...)`. See [hvac-templates.md](references/hvac-templates.md).
- One document must not be mutated from several threads at once: it may raise, or silently go inconsistent. Reading it from many threads, and separate documents per thread, are safe. See [threading.md](references/threading.md).
- Simulations need EnergyPlus installed on the host. idfkit discovers it via `$ENERGYPLUS_DIR`, `$PATH`, or standard install locations. See [simulation-execution.md](references/simulation-execution.md).
