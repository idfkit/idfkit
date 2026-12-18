"""Searchable index of weather stations from climate.onebuilding.org."""

from __future__ import annotations

import contextlib
import gzip
import json
import logging
import math
import os
import re
import sys
import tempfile
import time
import unicodedata
import xml.etree.ElementTree as ET
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Final
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .._atomic import write_bytes_atomically
from .spatial import haversine_km
from .station import SearchResult, SpatialResult, WeatherStation, newest_first

__all__ = [
    "StationIndex",
    "default_cache_dir",
]

logger = logging.getLogger(__name__)

# Datasets of one station whose coordinates lie this close are treated as one location.
_CO_LOCATED_KM = 5.0

# The main regional TMYx KML index files covering worldwide stations.
_INDEX_FILES: tuple[str, ...] = (
    "Region1_Africa_TMYx_EPW_Processing_locations.kml",
    "Region2_Asia_TMYx_EPW_Processing_locations.kml",
    "Region2_Region6_Russia_TMYx_EPW_Processing_locations.kml",
    "Region3_South_America_TMYx_EPW_Processing_locations.kml",
    "Region4_USA_TMYx_EPW_Processing_locations.kml",
    "Region4_Canada_TMYx_EPW_Processing_locations.kml",
    "Region4_NA_CA_Caribbean_TMYx_EPW_Processing_locations.kml",
    "Region5_Southwest_Pacific_TMYx_EPW_Processing_locations.kml",
    "Region6_Europe_TMYx_EPW_Processing_locations.kml",
    "Region7_Antarctica_TMYx_EPW_Processing_locations.kml",
)

_SOURCES_BASE_URL = "https://climate.onebuilding.org/sources"
_USER_AGENT = "idfkit (https://github.com/idfkit/idfkit)"

_BUNDLED_INDEX = Path(__file__).parent / "data" / "stations.json.gz"
_CACHED_INDEX = "stations.json.gz"

# Opt-out env var for the freshness nudge fired by `StationIndex.load()`.
_DISABLE_UPDATE_CHECK_ENV_VAR = "IDFKIT_NO_WEATHER_UPDATE_CHECK"
_UPDATE_CHECK_TIMESTAMP_FILE = "last_update_check"
_UPDATE_CHECK_INTERVAL_SECONDS = 24 * 60 * 60

# Explicit cache-location override, honoured ahead of the platform resolution.
_CACHE_DIR_ENV_VAR = "IDFKIT_CACHE_DIR"

# Preferred locations already reported as unwritable. The fallback warning is
# worth saying, but only once per location per process: `default_cache_dir()`
# is called by several entry points and a per-call warning would drown the run.
_WARNED_FALLBACK_LOCATIONS: set[Path] = set()


def _platform_cache_dir() -> Path:
    """Return the platform-appropriate cache directory, ignoring every override."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return base / "idfkit" / "cache" / "weather"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "idfkit" / "weather"
    # Linux / other POSIX
    xdg = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg) if xdg else Path.home() / ".cache"
    return base / "idfkit" / "weather"


def _temp_cache_dir() -> Path:
    """Return the last-resort cache directory under the system temp directory."""
    return Path(tempfile.gettempdir()) / "idfkit" / "weather"


def _is_writable_dir(path: Path) -> bool:
    """Return ``True`` if *path* is a writable directory, or could be created as one.

    Walks up to the nearest existing ancestor and tests that, so a cache
    directory that does not exist yet is judged by the directory it would be
    created in. The check reads only: nothing is created, so calling
    ``default_cache_dir()`` stays free of side effects.

    Costs two syscalls (``stat`` plus ``access``) when the directory exists,
    and one more pair per missing level otherwise. That is deliberate rather
    than cached: ``default_cache_dir()`` is called once per operation, never
    in a loop, and every caller follows it with disk or network work that
    costs orders of magnitude more. A process-lifetime cache would instead go
    stale on the machines this exists for, where a volume is mounted, a
    permission is fixed, or a temp directory is swept mid-run.

    The answer is a snapshot: a location can stop being writable between this
    check and the write. Callers already handle ``OSError`` from the write
    itself; this only decides which location they are pointed at.
    """
    candidate = path
    while True:
        if candidate.exists():
            return candidate.is_dir() and os.access(candidate, os.W_OK | os.X_OK)
        parent = candidate.parent
        if parent == candidate:  # reached the filesystem root without finding anything
            return False
        candidate = parent


def default_cache_dir() -> Path:
    """Return the cache directory for idfkit weather data.

    Resolution order:

    1. ``IDFKIT_CACHE_DIR``, when set to a non-blank value. The value is used
       verbatim (with a leading ``~`` expanded) as the weather cache
       directory, and is **never** overridden by the writable fallback below:
       naming a location and then silently getting a different one defeats
       the point of naming it, and a pre-populated cache that idfkit quietly
       walks away from turns an offline run into a failed download. When that
       location cannot be written, the write fails loudly, naming the path the
       caller chose. A read-only warm cache mounted for reads is a supported
       configuration and is left alone.
    2. The platform-appropriate location: ``%LOCALAPPDATA%`` on Windows,
       ``~/Library/Caches`` on macOS, ``$XDG_CACHE_HOME`` or ``~/.cache``
       elsewhere.
    3. The system temp directory, when the platform location above cannot be
       written (a read-only ``$HOME`` in a locked-down container, say). The
       relocation is logged once per location at ``WARNING``, because a cache
       that moves silently costs the user the downloads they warmed.

    A blank or whitespace-only ``IDFKIT_CACHE_DIR`` counts as unset rather
    than as an error: clearing a variable by assigning it the empty string is
    ordinary shell practice, and crashing on it would fail far from the cause.
    """
    override = os.environ.get(_CACHE_DIR_ENV_VAR, "").strip()
    if override:
        return Path(override).expanduser()

    preferred = _platform_cache_dir()
    if _is_writable_dir(preferred):
        return preferred

    fallback = _temp_cache_dir()
    if preferred not in _WARNED_FALLBACK_LOCATIONS:
        _WARNED_FALLBACK_LOCATIONS.add(preferred)
        logger.warning(
            "Weather cache directory %s is not writable; falling back to %s. "
            "Weather files cached earlier under the first location will not be "
            "read, so downloads may repeat. Set %s to choose a writable "
            "location explicitly.",
            preferred,
            fallback,
            _CACHE_DIR_ENV_VAR,
        )
    return fallback


# ---------------------------------------------------------------------------
# Download / parse helpers (used by refresh and build script)
# ---------------------------------------------------------------------------


def _download_file(url: str, dest: Path) -> str | None:
    """Download a file from *url* to *dest*, creating parent dirs as needed.

    Returns the ``Last-Modified`` response header value, or ``None`` if
    the header is absent.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = Request(url, headers={"User-Agent": _USER_AGENT})  # noqa: S310
    with urlopen(req, timeout=60) as resp:  # noqa: S310
        last_modified: str | None = resp.headers.get("Last-Modified")
        payload = resp.read()
    # Published in one rename: a KML that exists is trusted by ``_ensure_index_file``, so a
    # truncated one must never appear under its name.
    write_bytes_atomically(dest, payload)
    return last_modified


def _ensure_index_file(filename: str, cache_dir: Path) -> tuple[Path, str | None]:
    """Return the local path for a KML index file, downloading if absent.

    Returns ``(path, last_modified_header)``.  When the file already exists
    in the cache the header is ``None`` (we don't know it).
    """
    local = cache_dir / "indexes" / filename
    if local.exists():
        return local, None
    url = f"{_SOURCES_BASE_URL}/{filename}"
    try:
        last_modified = _download_file(url, local)
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        msg = f"Failed to download weather index {filename}: {exc}"
        raise RuntimeError(msg) from exc
    return local, last_modified


# Strip HTML tags from a string. The KML descriptions are <![CDATA[...]]>
# blocks containing a small HTML <table>; we don't want a real HTML parser.
_TAG_RE = re.compile(r"<[^>]+>")

# Field extractors. Each pattern runs against the description with HTML tags
# stripped (whitespace and newlines from the original <tr>/<td> structure are
# preserved, so per-row keys are separated by newlines).
_KML_PATTERNS: dict[str, re.Pattern[str]] = {
    "data_source": re.compile(r"Data Source\s+([A-Za-z0-9._-]+)"),
    "elevation": re.compile(r"Elevation\s+([-\d.]+)\s*m"),
    "timezone": re.compile(r"Time Zone\s*\{?\s*GMT\s+([-+\d.]+)\s*hours?\s*\}?"),
    "climate_zone": re.compile(r"ASHRAE\s+HOF\s+\d+\s+Climate\s+Zone\s+([^\n]+)"),
    "heating_db_c": re.compile(r"99%\s+Heating\s+DB\s+([-\d.]+)\s*C"),
    "cooling_db_c": re.compile(r"1%\s+Cooling\s+DB\s+([-\d.]+)\s*C"),
    "hdd18": re.compile(r"HDD18\s+(\d+)"),
    "cdd10": re.compile(r"CDD10\s+(\d+)"),
    "url": re.compile(r"(https?://\S+?\.zip)"),
    "alternate_wmo": re.compile(r"Design\s+conditions\s+from\s+alternate\s+WMO\s+(\d+)"),
}


def _parse_url_metadata(url: str) -> tuple[str, str, str, str]:
    """Extract ``(country, state, city, wmo)`` from a download URL.

    Examples:
        ``USA_IL_Chicago.Ohare.Intl.AP.725300_TMYx.2009-2023.zip``
            → ``("USA", "IL", "Chicago.Ohare.Intl.AP", "725300")``
        ``GBR_London.Heathrow.AP.037720_TMYx.zip``
            → ``("GBR", "", "London.Heathrow.AP", "037720")``
    """
    filename = url.rsplit("/", maxsplit=1)[-1]
    stem = filename.removesuffix(".zip")
    parts = stem.split("_")
    if not parts:
        return "", "", "", ""
    country = parts[0]

    # parts[1] is a 2-3 letter alpha state code only when there are 4+ underscore-segments
    # (country, state, city.WMO, variant). For single-segment (country, city.WMO, variant)
    # there's no state.
    state = ""
    city_idx = 1
    if len(parts) >= 4 and parts[1].isalpha() and 1 <= len(parts[1]) <= 3:
        state = parts[1]
        city_idx = 2

    if city_idx >= len(parts):
        return country, state, "", ""

    city_with_wmo = parts[city_idx]
    dot_split = city_with_wmo.rsplit(".", maxsplit=1)
    if len(dot_split) == 2 and dot_split[1].isdigit():
        return country, state, dot_split[0], dot_split[1]
    return country, state, city_with_wmo, ""


def _strip_kml_namespace(root: ET.Element) -> None:
    """Remove KML namespace prefixes so element lookups don't need them."""
    for elem in root.iter():
        tag = elem.tag
        if "}" in tag:
            elem.tag = tag.split("}", 1)[1]


def _parse_kml(path: Path) -> list[WeatherStation]:
    """Parse a single climate.onebuilding.org KML index file.

    Each ``<Placemark>`` represents one downloadable weather entry. The
    placemark's ``<description>`` is a CDATA block containing a small
    HTML table with the station's metadata; coordinates are read from
    the ``<Point><coordinates>`` element.

    Sentinel placemarks (e.g. the region label that opens each KML and
    has no description / no download URL) are skipped silently. Real
    station placemarks missing any of the required climate metrics
    raise ``ValueError`` so the surprise is caught at index-rebuild time
    rather than at search time.

    The KMLs declare ``encoding="UTF-8"`` but occasionally contain a
    stray Latin-1 byte inside a URL or station name (e.g. the ``í`` in
    ``Potosí``). We decode tolerantly with ``errors="replace"`` so a
    handful of replacement characters in those fields don't bring down
    the rebuild.
    """
    text = path.read_bytes().decode("utf-8", errors="replace")
    root = ET.fromstring(text)  # noqa: S314 — input is a known KML from a trusted source
    _strip_kml_namespace(root)

    stations: list[WeatherStation] = []
    for placemark in root.iter("Placemark"):
        station = _parse_placemark(placemark, path.name)
        if station is not None:
            stations.append(station)
    return stations


def _parse_placemark(placemark: ET.Element, source_filename: str) -> WeatherStation | None:
    """Parse a single ``<Placemark>`` element. Returns ``None`` for sentinels."""
    description_elem = placemark.find("description")
    coords_elem = placemark.find(".//coordinates")
    name_elem = placemark.find("name")
    if description_elem is None or description_elem.text is None or coords_elem is None:
        return None

    plain = _TAG_RE.sub("", description_elem.text)

    url_match = _KML_PATTERNS["url"].search(plain)
    if url_match is None:
        return None
    url = url_match.group(1)

    coords_text = (coords_elem.text or "").strip()
    coords_parts = coords_text.split(",")
    if len(coords_parts) < 2:
        return None
    longitude = float(coords_parts[0])
    latitude = float(coords_parts[1])

    placemark_name = (name_elem.text or "?") if name_elem is not None else "?"

    def _required(key: str) -> str:
        match = _KML_PATTERNS[key].search(plain)
        if match is None:
            msg = f"Placemark {placemark_name!r} in {source_filename} is missing required field {key!r}"
            raise ValueError(msg)
        return match.group(1)

    climate_zone = _required("climate_zone").strip()
    heating_db_c = float(_required("heating_db_c"))
    cooling_db_c = float(_required("cooling_db_c"))
    hdd18 = int(_required("hdd18"))
    cdd10 = int(_required("cdd10"))

    elev_match = _KML_PATTERNS["elevation"].search(plain)
    elevation = float(elev_match.group(1)) if elev_match else 0.0

    tz_match = _KML_PATTERNS["timezone"].search(plain)
    timezone_offset = float(tz_match.group(1)) if tz_match else 0.0

    source_match = _KML_PATTERNS["data_source"].search(plain)
    source = source_match.group(1) if source_match else ""

    alt_match = _KML_PATTERNS["alternate_wmo"].search(plain)
    alternate_wmo = alt_match.group(1) if alt_match else None

    country, state, city, wmo = _parse_url_metadata(url)

    return WeatherStation(
        country=country,
        state=state,
        city=city,
        wmo=wmo,
        source=source,
        latitude=latitude,
        longitude=longitude,
        timezone=timezone_offset,
        elevation=elevation,
        url=url,
        ashrae_climate_zone=climate_zone,
        heating_design_db_c=heating_db_c,
        cooling_design_db_c=cooling_db_c,
        hdd18=hdd18,
        cdd10=cdd10,
        design_conditions_source_wmo=alternate_wmo,
    )


# ---------------------------------------------------------------------------
# Compressed index serialization
# ---------------------------------------------------------------------------


def _load_compressed_index(path: Path) -> tuple[list[WeatherStation], dict[str, str], str]:
    """Load a gzip-compressed JSON station index.

    Returns ``(stations, last_modified_headers, built_at_iso)``.
    """
    with gzip.open(path, "rt", encoding="utf-8") as f:
        data: dict[str, Any] = json.load(f)
    stations = [WeatherStation.from_dict(d) for d in data["stations"]]
    last_modified: dict[str, str] = data.get("last_modified", {})
    built_at: str = data.get("built_at", "")
    return stations, last_modified, built_at


def _save_compressed_index(
    stations: list[WeatherStation],
    last_modified: dict[str, str],
    dest: Path,
) -> None:
    """Serialize stations and metadata to a gzip-compressed JSON file."""
    data = {
        "built_at": datetime.now(tz=timezone.utc).isoformat(),
        "last_modified": last_modified,
        "stations": [s.to_dict() for s in stations],
    }
    dest.parent.mkdir(parents=True, exist_ok=True)
    # Compressed in memory and published in one rename, so a concurrent ``StationIndex.load()``
    # never reads a half-written index (and never quarantines one a refresh is still writing).
    payload = gzip.compress(json.dumps(data, separators=(",", ":")).encode("utf-8"), mtime=0)
    write_bytes_atomically(dest, payload)


def _head_last_modified(url: str) -> str | None:
    """Send a HEAD request and return the ``Last-Modified`` header, or ``None``."""
    req = Request(url, method="HEAD", headers={"User-Agent": _USER_AGENT})  # noqa: S310
    try:
        with urlopen(req, timeout=30) as resp:  # noqa: S310
            return resp.headers.get("Last-Modified")
    except (HTTPError, URLError, TimeoutError, OSError):
        return None


# ---------------------------------------------------------------------------
# EPW filename detection
# ---------------------------------------------------------------------------

# Matches canonical EPW filenames like:
#   USA_IL_Chicago.Ohare.Intl.AP.725300_TMYx.2009-2023
#   GBR_London.Heathrow.AP.037720_TMYx
#   FRA_Paris.Orly.AP.071490_TMYx.epw
_EPW_FILENAME_RE = re.compile(
    r"^[A-Za-z]{2,3}_"  # Country code + underscore
    r".*"  # City/state segments
    r"\.\d{4,6}"  # .WMO (4-6 digits)
    r"_\w+"  # _Variant (TMYx, etc.)
    r"(?:\.\d{4}-\d{4})?"  # Optional year range
    r"(?:\.(?:zip|epw|ddy|stat))?$",  # Optional extension
)

_WEATHER_FILE_EXTENSIONS = (".zip", ".epw", ".ddy", ".stat")


def _is_epw_filename(query: str) -> bool:
    """Return ``True`` if *query* looks like a canonical EPW filename."""
    return _EPW_FILENAME_RE.match(query) is not None


def _strip_weather_extension(filename: str) -> str:
    """Remove a weather file extension (``.zip``, ``.epw``, etc.) if present."""
    lower = filename.lower()
    for ext in _WEATHER_FILE_EXTENSIONS:
        if lower.endswith(ext):
            return filename[: -len(ext)]
    return filename


def _extract_wmo_from_filename(filename: str) -> str | None:
    """Extract the WMO number from an EPW filename stem.

    Returns the WMO as a raw string (preserving leading zeros), or
    ``None`` if extraction fails.
    """
    stem = _strip_weather_extension(filename)
    # WMO is the last dot-separated group of digits before the final underscore.
    # e.g. "USA_IL_Chicago.Ohare.Intl.AP.725300_TMYx.2009-2023"
    #   → prefix="USA_IL_Chicago.Ohare.Intl.AP.725300", variant="TMYx.2009-2023"
    parts = stem.rsplit("_", maxsplit=1)
    if len(parts) < 2:
        return None
    prefix = parts[0]
    dot_parts = prefix.rsplit(".", maxsplit=1)
    if len(dot_parts) == 2 and dot_parts[1].isdigit():
        return dot_parts[1]
    return None


# ---------------------------------------------------------------------------
# Fuzzy search scoring
# ---------------------------------------------------------------------------


# Dots and hyphens split too, as they do in station names ("St.Louis-Lambert"),
# so "St. Louis" and "Winston-Salem" tokenise the way the names they target do.
_QUERY_SPLIT_RE = re.compile(r"[\s,;.\-]+")

# A query token shorter than this must equal a name token rather than prefix one:
# two letters such as "co" would otherwise prefix-match "congo" and "columbus".
_MIN_PREFIX_TOKEN_LEN = 3

# Lower-case letters that carry no combining mark under NFD, so stripping marks
# leaves them alone: "Tromsø" must still read as "tromso".
_FOLD_TABLE = str.maketrans({
    "æ": "ae",
    "ð": "d",
    "đ": "d",
    "ħ": "h",
    "\u0131": "i",  # dotless i
    "ł": "l",
    "ø": "o",
    "œ": "oe",
    "ß": "ss",
    "þ": "th",
    "ŧ": "t",
})


def _fold(text: str) -> str:
    """Lower-case *text* and strip its diacritics, so "Montréal" reads as "montreal"."""
    lowered = text.lower()
    if lowered.isascii():
        return lowered
    stripped = "".join(c for c in unicodedata.normalize("NFD", lowered) if unicodedata.category(c) != "Mn")
    return stripped.translate(_FOLD_TABLE)


def _tokenize_query(query: str) -> list[str]:
    """Split a folded query on whitespace, commas, semicolons, dots and hyphens, dropping empty tokens."""
    return [t for t in _QUERY_SPLIT_RE.split(query) if t]


def _score_name_tokens(name_lower: str, name_query: list[str], n_tokens: int) -> float:
    """Score the query tokens that must match a station name against its tokens.

    A token of ``_MIN_PREFIX_TOKEN_LEN`` characters or more matches as a
    prefix of a name token; a shorter one must equal a whole name token.
    All tokens matching scores 0.75-0.9 by coverage of the name when the
    first query token matches the name's first token ("London, GBR" on
    London Heathrow), and 0.6-0.7 when the name only contains the tokens
    later on (Derry Londonderry).  The leading band sits above every
    non-leading match, substring ones included (see ``_score_substring``).  Some of them matching scores up to 0.3,
    as a share of all *n_tokens* query tokens, where each qualifier the
    caller removed from *name_query* counts as matched.
    """
    if not name_query:
        return 0.0
    name_token_list = name_lower.split()
    name_tokens = set(name_token_list)

    def matches(qt: str, tokens: set[str]) -> bool:
        if len(qt) < _MIN_PREFIX_TOKEN_LEN:
            return qt in tokens
        return any(t.startswith(qt) for t in tokens)

    matching = sum(1 for qt in name_query if matches(qt, name_tokens))
    if matching == len(name_query):
        coverage = min(sum(len(qt) for qt in name_query) / max(len(name_lower), 1), 1.0)
        leading = bool(name_token_list) and matches(name_query[0], {name_token_list[0]})
        return 0.75 + 0.15 * coverage if leading else 0.6 + 0.1 * coverage
    if matching == 0:
        return 0.0
    qualifiers = n_tokens - len(name_query)
    return 0.3 * (matching + qualifiers) / n_tokens


def _score_substring(query: str, text: str, coverage_text: str) -> float:
    """Score *query* found as a substring of *text*, by its coverage of *coverage_text*.

    A match at the start of *text* scores 0.9-0.99, so "london" ranks
    London City above East London; the ceiling stays below the 1.0 of an
    exact WMO match.  One further in scores 0.7-0.75: below every leading
    match, token ones included, so "Auckland, AUK" ranks Auckland Intl AP
    (leading tokens) above Whenuapai RNZAF Auckland (whose display name
    contains the whole query later on), yet above a non-leading token match.
    """
    coverage = len(query) / max(len(coverage_text), 1)
    if text.startswith(query):
        return 0.9 + 0.09 * coverage
    return 0.7 + 0.05 * coverage


def _score_station(station: WeatherStation, query: str, tokens: list[str]) -> tuple[float, str]:
    """Score a station against a search query.

    *query* is the folded query (see ``_fold``) and *tokens* its
    ``_tokenize_query`` split. A token equal to the station's state or
    country code is read as a location qualifier ("Boulder, CO") and is
    not required to match the station name.  A name that starts with the
    query outranks one that contains it later on.

    Returns ``(score, match_field)`` where score is 0.0-1.0.
    """
    name_lower = _fold(station.city).replace(".", " ").replace("-", " ")
    display_lower = _fold(station.display_name)

    # Signal 1: Exact WMO match
    if query.isdigit() and query == station.wmo:
        return 1.0, "wmo"

    # Signal 2: Full query is a substring of the display name; leading matches rank first
    if query in display_lower:
        return _score_substring(query, display_lower, display_lower), "name"

    # Signal 3: Full query is a substring of the city name (dots -> spaces)
    if query in name_lower:
        return _score_substring(query, name_lower, name_lower), "name"

    qualifiers = {station.state.lower(), station.country.lower()} - {""}
    name_query = [qt for qt in tokens if qt not in qualifiers]

    # Signals 4 and 5: query tokens as prefixes of the name's tokens
    token_score = _score_name_tokens(name_lower, name_query, len(tokens))
    if token_score > 0:
        return token_score, "name"

    # Signal 6: State or country match
    if query == station.state.lower():
        return 0.5, "state"
    if query == station.country.lower():
        return 0.4, "country"

    return 0.0, ""


# ---------------------------------------------------------------------------
# StationIndex
# ---------------------------------------------------------------------------


def _maybe_check_for_updates(index: StationIndex, cache_dir: Path) -> None:
    """Throttled, best-effort freshness check for the weather (TMYx) station index.

    Skipped silently when:
    - ``IDFKIT_NO_WEATHER_UPDATE_CHECK`` is set in the environment
    - A previous check ran less than ``_UPDATE_CHECK_INTERVAL_SECONDS`` ago
    - The loaded index has no ``last_modified`` metadata to compare against
    - The cache directory cannot be created or written to

    Logs a warning when upstream KML data is newer than the loaded index.
    Network errors are already swallowed by ``check_for_updates``.
    """
    if os.environ.get(_DISABLE_UPDATE_CHECK_ENV_VAR):
        return
    if not index._last_modified:  # pyright: ignore[reportPrivateUsage]
        return

    timestamp_path = cache_dir / _UPDATE_CHECK_TIMESTAMP_FILE
    try:
        if time.time() - timestamp_path.stat().st_mtime < _UPDATE_CHECK_INTERVAL_SECONDS:
            return
    except OSError:
        pass

    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        timestamp_path.touch()
    except OSError:
        return

    if index.check_for_updates():
        logger.warning(
            "Weather (TMYx) station index from climate.onebuilding.org appears out of date. "
            "Run StationIndex.refresh() to rebuild it. Set %s=1 to silence this check.",
            _DISABLE_UPDATE_CHECK_ENV_VAR,
        )


# The nineteen zones ASHRAE 169 defines. A parsed code outside this set is neither a
# zone nor undetermined: upstream failing to determine a zone and this library failing
# to recognise one upstream did determine are different facts about a station, and
# filing the second under the first reports something upstream never said.
#
# The set is not defensive. ``tests/weather/test_index_climate_zone.py`` asserts the
# shipped index carries exactly these nineteen, so a twentieth arriving upstream fails a
# build rather than quietly changing what a filter returns.
_ASHRAE_ZONES: Final[frozenset[str]] = frozenset({
    "0A",
    "0B",
    "1A",
    "1B",
    "2A",
    "2B",
    "3A",
    "3B",
    "3C",
    "4A",
    "4B",
    "4C",
    "5A",
    "5B",
    "5C",
    "6A",
    "6B",
    "7",
    "8",
})

# Anchored on the subject, not on the bare phrase. Upstream writes exactly "ASHRAE
# Climate Zone could not be determined", and matching only "could not be determined"
# would also swallow a label reporting that something ELSE about the station was
# undetermined, filing a station whose zone upstream did state under the one bucket that
# means upstream did not state it. The "ASHRAE " prefix is deliberately not required, so
# a label that drops it still reads as undetermined rather than yielding a zone.
_UNDETERMINED = re.compile(r"climate zone could not be determined", re.IGNORECASE)


def _zone_is_undetermined(label: str) -> bool:
    """Whether the label reports that upstream could not determine the zone."""
    return _UNDETERMINED.search(label) is not None


def _zone_code_of(label: str) -> str | None:
    """The ASHRAE zone code in a label, or ``None`` when there is none to have.

    ``None`` covers two different situations on purpose, and callers that need to tell
    them apart use ``_zone_is_undetermined``: upstream could not determine the zone,
    or it determined one this library does not recognise.

    **The suffix is ``[ABC]``, not ``[AB]``.** Dropping C loses 3C, 4C and 5C, which is
    1,653 marine-zone stations, leaves sixteen zones where there are nineteen, and
    raises nothing.
    """
    if _zone_is_undetermined(label):
        return None
    code = label.split("-")[0].strip().upper()
    return code if code in _ASHRAE_ZONES else None


class StationIndex:
    """Searchable index of weather stations from climate.onebuilding.org.

    Use [load][idfkit.weather.index.StationIndex.load] to load the bundled (or user-refreshed) station index.
    No network access or third-party dependencies are required for [load][idfkit.weather.index.StationIndex.load].

    Use [check_for_updates][idfkit.weather.index.StationIndex.check_for_updates] to see if upstream data has changed, and
    [refresh][idfkit.weather.index.StationIndex.refresh] to re-download and rebuild the index.

    Examples:
        ```python
        index = StationIndex.load()
        results = index.search("chicago ohare", limit=3)
        for r in results:
            print(r.station.display_name, r.score)
        ```
    """

    __slots__ = ("_by_filename", "_by_wmo", "_last_modified", "_stations")

    _stations: list[WeatherStation]
    _by_filename: dict[str, list[WeatherStation]]
    _by_wmo: dict[str, list[WeatherStation]]
    _last_modified: dict[str, str]

    def __init__(self, stations: list[WeatherStation]) -> None:
        self._stations = stations
        self._by_wmo: dict[str, list[WeatherStation]] = {}
        self._by_filename: dict[str, list[WeatherStation]] = {}
        for s in stations:
            self._by_wmo.setdefault(s.wmo, []).append(s)
            self._by_filename.setdefault(s.filename_stem.lower(), []).append(s)
        self._last_modified: dict[str, str] = {}

    # --- Construction -------------------------------------------------------

    @classmethod
    def load(cls, *, cache_dir: Path | None = None) -> StationIndex:
        """Load the station index from a local compressed file.

        Checks for a user-refreshed cache first, then falls back to the
        bundled index shipped with the package.  No network access is
        required.

        If the cached file is from an older idfkit version and fails to
        deserialise (e.g. missing schema fields after a format migration),
        it is quarantined to ``stations.json.gz.stale`` and the bundled
        index is used instead.

        Args:
            cache_dir: Override the default cache directory.
        """
        cache = cache_dir or default_cache_dir()
        cached_path = cache / _CACHED_INDEX

        if cached_path.is_file():
            try:
                stations, last_modified, _ = _load_compressed_index(cached_path)
            except (KeyError, ValueError, TypeError, OSError, EOFError, zlib.error) as exc:
                quarantine = cached_path.with_suffix(cached_path.suffix + ".stale")
                logger.warning(
                    "Cached station index at %s could not be loaded (%s: %s). "
                    "Falling back to the bundled index. The stale cache has been "
                    "moved to %s — run StationIndex.refresh() to rebuild it.",
                    cached_path,
                    type(exc).__name__,
                    exc,
                    quarantine,
                )
                with contextlib.suppress(OSError):
                    cached_path.replace(quarantine)
                if not _BUNDLED_INDEX.is_file():
                    msg = (
                        "Cached station index is unreadable and no bundled "
                        "index ships with this build. Run StationIndex.refresh() "
                        "to download one."
                    )
                    raise FileNotFoundError(msg) from exc
                stations, last_modified, _ = _load_compressed_index(_BUNDLED_INDEX)
                logger.info("Loaded station index with %d stations from %s", len(stations), _BUNDLED_INDEX)
            else:
                logger.info("Loaded station index with %d stations from %s", len(stations), cached_path)
        elif _BUNDLED_INDEX.is_file():
            stations, last_modified, _ = _load_compressed_index(_BUNDLED_INDEX)
            logger.info("Loaded station index with %d stations from %s", len(stations), _BUNDLED_INDEX)
        else:
            msg = (
                "No station index found. The bundled index is missing and no "
                "cached index exists. Run StationIndex.refresh() to download one."
            )
            raise FileNotFoundError(msg)

        instance = cls(stations)
        instance._last_modified = last_modified
        _maybe_check_for_updates(instance, cache)
        return instance

    @classmethod
    def from_stations(cls, stations: list[WeatherStation]) -> StationIndex:
        """Create an index from an explicit list of stations (useful for tests)."""
        return cls(stations)

    @classmethod
    def refresh(cls, *, cache_dir: Path | None = None) -> StationIndex:
        """Re-download the regional KML indexes from climate.onebuilding.org and rebuild the cache.

        Uses the Python standard library only — no third-party dependencies.

        Args:
            cache_dir: Override the default cache directory.
        """
        cache = cache_dir or default_cache_dir()

        all_stations: list[WeatherStation] = []
        last_modified: dict[str, str] = {}
        for fname in _INDEX_FILES:
            local_path, lm = _ensure_index_file(fname, cache)
            if lm is not None:
                last_modified[fname] = lm
            all_stations.extend(_parse_kml(local_path))

        dest = cache / _CACHED_INDEX
        _save_compressed_index(all_stations, last_modified, dest)

        instance = cls(all_stations)
        instance._last_modified = last_modified
        return instance

    # --- Freshness ----------------------------------------------------------

    def check_for_updates(self) -> bool:
        """Check if upstream KML files have changed since this index was built.

        Sends lightweight HEAD requests to climate.onebuilding.org.
        Returns ``True`` if any file has a newer ``Last-Modified`` date.
        Returns ``False`` if all files match or if the check fails (offline,
        timeout, etc.).
        """
        if not self._last_modified:
            return False
        for fname in _INDEX_FILES:
            stored = self._last_modified.get(fname)
            if stored is None:
                continue
            url = f"{_SOURCES_BASE_URL}/{fname}"
            upstream = _head_last_modified(url)
            if upstream is not None and upstream != stored:
                return True
        return False

    # --- Properties ---------------------------------------------------------

    @property
    def stations(self) -> list[WeatherStation]:
        """All stations in the index."""
        return list(self._stations)

    def __len__(self) -> int:
        return len(self._stations)

    # --- Exact lookups ------------------------------------------------------

    def get_by_wmo(self, wmo: str) -> list[WeatherStation]:
        """Look up stations by WMO number.

        Args:
            wmo: WMO station number as a string (e.g. ``"722950"``).

        Returns a list because a single WMO number can correspond to
        multiple stations or dataset variants.
        """
        return list(self._by_wmo.get(wmo, []))

    def get_by_filename(self, filename: str) -> list[WeatherStation]:
        """Look up stations by EPW filename.

        The *filename* can include or omit the extension (``.zip``,
        ``.epw``, ``.ddy``).  Matching is case-insensitive.

        When the exact filename matches an indexed entry, those stations
        are returned.  Otherwise the method extracts the WMO number from
        the filename and falls back to
        [get_by_wmo][idfkit.weather.index.StationIndex.get_by_wmo].

        Args:
            filename: An EPW filename or stem, e.g.
                ``"USA_IL_Chicago.Ohare.Intl.AP.725300_TMYx.2009-2023"``
                or ``"GBR_London.Heathrow.AP.037720_TMYx.epw"``.

        Returns:
            Matching stations (may be empty).
        """
        key = _strip_weather_extension(filename).lower()

        exact = self._by_filename.get(key, [])
        if exact:
            return list(exact)

        wmo = _extract_wmo_from_filename(filename)
        if wmo:
            return self.get_by_wmo(wmo)

        return []

    # --- Fuzzy text search --------------------------------------------------

    def search(
        self,
        query: str,
        *,
        limit: int = 10,
        country: str | None = None,
    ) -> list[SearchResult]:
        """Fuzzy-search stations by name, city, state, WMO number, or EPW filename.

        Matching is case- and accent-insensitive ("Montréal" finds
        "Montreal") and uses substring / token-prefix heuristics (no
        external NLP dependencies).  The query is split on whitespace,
        commas, semicolons, dots and hyphens, and a token equal to a station's state or
        country code qualifies the match rather than having to appear in
        the name, so "Boulder, CO" ranks Boulder, Colorado first.  A station
        whose name starts with the query ranks above one that only contains it
        later on, so "London" lists London City and London Gatwick before East
        London, South Africa; add a qualifier ("London, GBR") or pass *country*
        to narrow further.  An exact WMO number scores 1.0.  Canonical EPW
        filenames (e.g.
        ``"USA_IL_Chicago.Ohare.Intl.AP.725300_TMYx.2009-2023"``) are
        detected automatically and resolved via
        [get_by_filename][idfkit.weather.index.StationIndex.get_by_filename].

        Each result is one physical station: ``result.station`` is its newest
        dataset (the latest TMYx year range) and ``result.variants`` lists all
        of them, newest first.  An exact EPW filename returns that dataset alone.

        Args:
            query: Free-text search query or EPW filename.
            limit: Maximum number of stations to return.
            country: If given, restrict to stations in this country code.
        """
        raw = query.strip()
        q = _fold(raw)
        if not q:
            return []

        # Fast path: canonical EPW filename
        if _is_epw_filename(raw):
            stations = self.get_by_filename(raw)
            if stations:
                results = [
                    SearchResult(station=s, score=1.0, match_field="filename", variants=(s,))
                    for s in stations
                    if not country or s.country.upper() == country.upper()
                ]
                return results[:limit]

        tokens = _tokenize_query(q)

        # One hit per physical station: its best score, and its datasets newest first.
        best: dict[str, tuple[float, str]] = {}
        datasets: dict[str, list[WeatherStation]] = {}
        for station in self._stations:
            if country and station.country.upper() != country.upper():
                continue
            score, match_field = _score_station(station, q, tokens)
            if score > 0:
                key = station.station_key
                datasets.setdefault(key, []).append(station)
                if key not in best or score > best[key][0]:
                    best[key] = (score, match_field)

        scored: list[SearchResult] = []
        for key, (score, match_field) in best.items():
            variants = newest_first(datasets[key])
            scored.append(SearchResult(station=variants[0], score=score, match_field=match_field, variants=variants))
        scored.sort(key=lambda r: r.score, reverse=True)
        return scored[:limit]

    # --- Spatial search -----------------------------------------------------

    def nearest(
        self,
        latitude: float,
        longitude: float,
        *,
        limit: int = 5,
        max_distance_km: float | None = None,
        country: str | None = None,
    ) -> list[SpatialResult]:
        """Find stations nearest to a geographic coordinate.

        Uses the Haversine formula for great-circle distance.  A bounding-box
        pre-filter is applied when *max_distance_km* is specified to avoid
        computing distances for stations that are obviously too far; it wraps
        across the ±180° meridian and spans every longitude near a pole.

        Each result is one physical station: ``result.station`` is its newest
        dataset within *max_distance_km* and ``result.variants`` lists its datasets
        there, newest first.  Distances and filters use each dataset's own
        coordinates, and ``distance_km`` is ``result.station``'s.  Datasets of one
        station whose coordinates lie more than a few kilometres apart are
        returned as separate results.

        Args:
            latitude: Decimal degrees, north positive.
            longitude: Decimal degrees, east positive.
            limit: Maximum number of stations to return.
            max_distance_km: Exclude stations farther than this.
            country: If given, restrict to this country code.
        """
        # Bounding-box pre-filter (~111 km per degree of latitude)
        if max_distance_km is not None:
            delta_deg = max_distance_km / 111.0 + 1.0  # small margin
            lat_min = latitude - delta_deg
            lat_max = latitude + delta_deg
            # Longitude degrees shrink towards the poles; a box reaching a pole spans every longitude
            cos_lat = math.cos(math.radians(min(abs(latitude) + delta_deg, 90.0)))
            lon_delta = delta_deg / cos_lat if cos_lat > 1e-9 else math.inf
        else:
            lat_min = lat_max = lon_delta = 0.0  # unused

        candidates: list[tuple[float, WeatherStation]] = []
        for station in self._stations:
            if country and station.country.upper() != country.upper():
                continue
            if max_distance_km is not None:
                if station.latitude < lat_min or station.latitude > lat_max:
                    continue
                # Longitude difference wrapped to [-180, 180), so the box crosses the antimeridian
                if abs((station.longitude - longitude + 180.0) % 360.0 - 180.0) > lon_delta:
                    continue
            dist = haversine_km(latitude, longitude, station.latitude, station.longitude)
            if max_distance_km is not None and dist > max_distance_km:
                continue
            candidates.append((dist, station))
        candidates.sort(key=lambda c: c[0])
        return self._nearest_per_station(candidates, limit)

    def _nearest_per_station(self, candidates: list[tuple[float, WeatherStation]], limit: int) -> list[SpatialResult]:
        """One result per physical station from distance-sorted *candidates*.

        Every candidate already passed the distance and country filters on its own
        coordinates. The datasets of one station do not always share coordinates, so a
        result groups only the datasets of one ``station_key`` that lie within
        ``_CO_LOCATED_KM`` of the nearest of them; datasets further away (some carry
        ``0.0, 0.0``) form a result of their own. ``station`` is the group's newest dataset
        and ``distance_km`` is that dataset's own distance.
        """
        passed = {id(s): d for d, s in candidates}
        used: set[int] = set()
        results: list[SpatialResult] = []
        cutoff = math.inf
        for dist, anchor in candidates:
            if dist > cutoff:
                break
            if id(anchor) in used:
                continue
            key = anchor.station_key
            group: list[WeatherStation] = []
            for s in self._by_wmo.get(anchor.wmo, [anchor]):
                if id(s) not in passed or id(s) in used or s.station_key != key:
                    continue
                if haversine_km(anchor.latitude, anchor.longitude, s.latitude, s.longitude) <= _CO_LOCATED_KM:
                    group.append(s)
                    used.add(id(s))
            variants = newest_first(group)
            results.append(SpatialResult(station=variants[0], distance_km=passed[id(variants[0])], variants=variants))
            if len(results) >= limit:
                # A later anchor can still report a smaller distance than the farthest kept
                # result, since a result reports its newest dataset, not its nearest.
                cutoff = sorted(r.distance_km for r in results)[limit - 1]
        results.sort(key=lambda r: r.distance_km)
        return results[:limit]

    # --- Filtering ----------------------------------------------------------

    def filter(
        self,
        *,
        country: str | None = None,
        state: str | None = None,
        wmo_region: int | None = None,
        climate_zone: str | None = None,
        climate_zone_determined: bool | None = None,
    ) -> list[WeatherStation]:
        """Filter stations by metadata criteria.

        All specified criteria must match (logical AND).

        Args:
            country: ISO 3166 country code. Case-insensitive.
            state: State or province abbreviation. Case-insensitive.
            wmo_region: WMO region number, inferred from the download URL.
            climate_zone: ASHRAE climate zone code, e.g. ``"5A"``. Case-insensitive,
                and matched against the code parsed out of
                [WeatherStation.ashrae_climate_zone][idfkit.weather.station.WeatherStation.ashrae_climate_zone] rather
                than against that label's text. The label is not a code: 2,162 records in the shipped
                index read ``7A - ASHRAE Climate Zone could not be determined`` or
                ``8A - ...``, and neither 7A nor 8A is an ASHRAE zone, since zones 7
                and 8 carry no suffix. Matching the first token would invent two zones
                holding 3.1% of the index, so those records match no zone. Ask for them
                with ``climate_zone_determined=False``. An empty string is no
                constraint, matching ``country`` and ``state``.
            climate_zone_determined: Whether the station's zone was determined
                upstream. ``False`` selects the records whose label reports that it
                could not be, which no ``climate_zone`` value returns. A separate
                parameter rather than a reserved ``climate_zone`` value, because that
                parameter's domain is already strings and a magic one could not be told
                from a real code.
        """
        # ``climate_zone=""`` means no constraint, as ``country=""`` and ``state=""``
        # already do below. A UI binding an empty select to this would otherwise get zero
        # stations from one key and every station from the next two.
        wanted_zone = climate_zone.upper() if climate_zone else None
        result: list[WeatherStation] = []
        for s in self._stations:
            if country and s.country.upper() != country.upper():
                continue
            if state and s.state.upper() != state.upper():
                continue
            if wmo_region is not None:
                # Infer WMO region from the URL path
                url_lower = s.url.lower()
                if f"wmo_region_{wmo_region}" not in url_lower:
                    continue
            if wanted_zone is not None or climate_zone_determined is not None:
                # Parsed once per station: both keys ask about the same label, and the
                # shipped index is 69,638 records.
                zone_code = _zone_code_of(s.ashrae_climate_zone)
                if wanted_zone is not None and zone_code != wanted_zone:
                    continue
                if climate_zone_determined is not None:
                    # Deliberately not ``zone_code is None``: that is also true of an
                    # unrecognised code, which is not the same thing as upstream
                    # reporting it could not determine one.
                    matched = (
                        zone_code is not None
                        if climate_zone_determined
                        else _zone_is_undetermined(s.ashrae_climate_zone)
                    )
                    if not matched:
                        continue
            result.append(s)
        return result

    @property
    def countries(self) -> list[str]:
        """Sorted list of unique country codes in the index."""
        return sorted({s.country for s in self._stations})
