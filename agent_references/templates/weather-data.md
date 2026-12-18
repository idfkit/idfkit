# Weather data

`idfkit.weather` provides everything you need to attach realistic weather to a model: a bundled index of ~55,000 climate.onebuilding.org TMYx datasets across ~17,300 unique physical stations, an EPW/DDY downloader with local caching, ASHRAE design-day injection, and a Nominatim-backed geocoder.

## When to use

- You need an `.epw` weather file for a simulation.
- You're picking the nearest weather station to a building site (by name, address, or coordinates).
- You need to inject sizing design days into a model so EnergyPlus can autosize HVAC.
- You're building a batch over multiple climates.

## Quick start

```python
--8<-- "agent_references/snippets/weather-data.py:quickstart"
```

## Core API

```python
--8<-- "agent_references/snippets/weather-data.py:core-api"
```

## Searching for a station

### By name (fuzzy)

```python
--8<-- "agent_references/snippets/weather-data.py:search-name"
```

`search` splits the query on whitespace, commas, semicolons, dots and hyphens, and is case- and accent-insensitive (`"Montréal"` finds `Montreal`). A token equal to a station's state or country code qualifies the match instead of having to appear in its name, so `"Boulder, CO"` ranks Boulder, Colorado first; a token shorter than three characters must equal a whole word of the name rather than prefix one. A name that starts with the query outranks one that contains it later on, so `"london"` lists London City and Gatwick before East London, South Africa, and an exact WMO number scores 1.0. Use it for "I know roughly what the station is called."

A city name alone can match several countries (London is also in Ontario). Qualify it with a country or state code, or pass `country=`:

```python
--8<-- "agent_references/snippets/weather-data.py:search-qualified"
```

### By address (geocode + nearest)

```python
--8<-- "agent_references/snippets/weather-data.py:search-address"
```

`geocode` uses Nominatim (OpenStreetMap) — no API key, but rate-limited to 1 req/second. For batch geocoding, sleep between calls or pre-compute.

`geocode` and `detect_location` raise `GeocodingError` on failure. Branch on `exc.kind`, never on the message: `"not-found"` (the service answered, no such place; retrying will not help), `"unreachable"`, `"http"` (with `exc.status`), or `"invalid-response"`. The `Literal` of those four is `GeocodingErrorKind`, from `idfkit.weather`.

```python
--8<-- "agent_references/snippets/weather-data.py:geocode-errors"
```

### By coordinates

```python
--8<-- "agent_references/snippets/weather-data.py:search-coords"
```

### By distance

```python
--8<-- "agent_references/snippets/weather-data.py:search-distance"
```

## Inspecting a station

```python
--8<-- "agent_references/snippets/weather-data.py:inspect"
```

Multiple `WeatherStation` entries can share the same `wmo` — each TMYx year-range variant is a separate entry, told apart by `dataset_variant`, not `source`. `search()` and `nearest()` return one hit per physical station: `hit.station` is its newest dataset and `hit.variants` all of them, newest first, so `results[0].station` downloads the latest TMYx window. An exact EPW filename passed to `search()` returns that dataset alone. `nearest()` measures each dataset at its own coordinates, which sometimes differ between a station's datasets: `hit.distance_km` is `hit.station`'s, `max_distance_km` applies to every dataset, and datasets of one station lying more than 5 km apart come back as separate hits.

## Downloading EPW + DDY

```python
--8<-- "agent_references/snippets/weather-data.py:download"
```

`WeatherDownloader` is idempotent — repeated `download()` calls hit the cache. To force re-download, pass `force=True`.

The cache directory defaults to `$XDG_CACHE_HOME/idfkit/weather` on Linux, `~/Library/Caches/idfkit/weather` on macOS, and `%LOCALAPPDATA%\idfkit\weather` on Windows.

## Design days

EnergyPlus autosizes HVAC equipment from "design day" conditions (typical hottest hour, typical coldest hour, etc.). They live in DDY files; `apply_ashrae_sizing` injects them into your model in one call:

```python
--8<-- "agent_references/snippets/weather-data.py:design-days-ashrae"
```

`standard="90.1"` adds Heating 99.6% + Cooling 1% DB + Cooling 1% WB; the default `standard="general"` adds Heating 99.6% + Cooling 0.4% DB. Those are the only two presets.

Lower-level access — download a station's DDY, inspect it, and inject selected percentiles into a model:

```python
--8<-- "agent_references/snippets/weather-data.py:design-days-lower"
```

`DesignDayType` members include `HEATING_99_6`, `HEATING_99`, `COOLING_DB_0_4`/`_1`/`_2`, `COOLING_WB_*`, `COOLING_ENTH_*`, `DEHUMID_*`, `HUMIDIFICATION_99_6`/`_99`, `HTG_WIND_*`, `WIND_*`. Use `ddm.summary()` to print everything the DDY classifies. `NoDesignDaysError` is raised by `ddm.raise_if_empty()` when a station's DDY contains no usable design days (rare, but possible for incomplete TMYx entries). `apply_to_model()` (and so `apply_ashrae_sizing()`) raises `MissingDesignDaysError`, a `NoDesignDaysError` whose `.missing` lists the absent `DesignDayType`s, when the DDY lacks a requested day — a single percentile it doesn't have, or a `"both"`/`"all"`/`include_*` group of which it has none — and `ValueError` for an unknown percentile such as `"5%"`. Both are raised before the model is touched, so existing design days survive; `cooling="all"` takes whichever of 0.4%/1%/2% the file has.

## Detecting the user's location

For interactive tooling that wants a sensible default:

```python
--8<-- "agent_references/snippets/weather-data.py:detect-location"
```

## Refreshing the index

The bundled index ages well — TMYx datasets don't change often. To refresh from upstream:

```python
--8<-- "agent_references/snippets/weather-data.py:refresh"
```

`refresh()` re-downloads the regional KML index files from climate.onebuilding.org and parses them with the Python standard library; it needs network access and no extra.

## Common mistakes

!!! failure "geocoding in a tight loop"

    ```python
    for addr in addresses:
        lat, lon = geocode(addr)               # Nominatim rate-limits, will start failing
    ```

!!! success "sleep, or pre-compute"

    ```python
    --8<-- "agent_references/snippets/weather-data.py:mistake-geocode-good"
    ```

!!! failure "simulating without design days"

    ```python
    doc = load_idf("building.idf")
    simulate(doc, "weather.epw")               # autosizing fails — no design days in the model
    ```

!!! success "apply design days first"

    ```python
    --8<-- "agent_references/snippets/weather-data.py:mistake-designday-good"
    ```

!!! failure "assuming `display_name` is unique"

    ```python
    station_by_name = {s.display_name: s for s in index.stations}
    # Collisions when multiple TMYx year-ranges exist for the same WMO ID.
    ```

!!! success "key on `filename_stem` (one per dataset) or `station_key` (one per station)"

    ```python
    --8<-- "agent_references/snippets/weather-data.py:mistake-uniqueness-good"
    ```

## Related

- [simulation-execution.md](simulation-execution.md) — passing `weather.epw` to `simulate(...)`.
- [version-migration.md](version-migration.md) — design days from old DDY files may need updating.
- CLI: `idfkit tmy` searches and downloads TMYx files from the shell.
- API docs: [py.idfkit.com/weather/](https://py.idfkit.com/weather/)
