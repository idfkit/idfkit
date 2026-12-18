"""Design day parsing and injection into EnergyPlus models.

Parses DDY files (which use standard IDF syntax) via [idfkit.load_idf][idfkit.load_idf]
and classifies the ``SizingPeriod:DesignDay`` objects they contain into
ASHRAE design-condition categories.
"""

from __future__ import annotations

import logging
import re
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from ..exceptions import MissingDesignDaysError, NoDesignDaysError
from ..versions import LATEST_VERSION

if TYPE_CHECKING:
    from ..document import AnyIDFDocument
    from ..objects import IDFObject
    from .station import WeatherStation

__all__ = [
    "DesignDayManager",
    "DesignDayType",
    "apply_ashrae_sizing",
    "sanitize_ddy_file",
]

logger = logging.getLogger(__name__)

# OneBuilding TMYx DDY files use a literal ``N`` in numeric fields of
# ``SizingPeriod:DesignDay`` when source data is unavailable (header comments
# call these out as ``MWB=NC`` / ``WS=N/A``). EnergyPlus rejects the file
# with a type-constraint fatal. This is a defensive, narrow workaround to
# unblock users while the upstream data is corrected.
_DDY_PLACEHOLDER_TOKENS: frozenset[str] = frozenset({"N"})

# Matches a single field value within a SizingPeriod:DesignDay block: the
# value is the run of non-whitespace, non-delimiter characters following an
# optional leading whitespace, terminated by ``,`` ``;`` or ``!`` (comment).
_SIZING_DESIGN_DAY_BLOCK = re.compile(
    r"SizingPeriod:DesignDay\s*,.*?;",
    re.IGNORECASE | re.DOTALL,
)
_FIELD_VALUE = re.compile(r"(?P<lead>[,\n]\s*)(?P<value>[^,;!\s]+)(?P<trail>\s*(?=[,;!]))")


def _sanitize_ddy_text(text: str) -> tuple[str, list[str]]:
    """Blank out placeholder field values in ``SizingPeriod:DesignDay`` objects.

    Some upstream DDY archives use literal tokens such as ``N`` / ``N/A`` in
    numeric fields where source data is unavailable. EnergyPlus rejects these
    as type-constraint violations. For each affected field we replace the
    placeholder with an empty value (which EnergyPlus treats as defaulted),
    preserving the surrounding design day object so the annual sizing data
    remains usable.

    Returns:
        A ``(new_text, patched_names)`` tuple. ``patched_names`` lists the
        ``SizingPeriod:DesignDay`` object names that had at least one field
        blanked.
    """
    patched: list[str] = []

    def _patch_block(match: re.Match[str]) -> str:
        block = match.group(0)
        # Extract the Name (first field after the type keyword) for logging.
        no_comments = re.sub(r"!.*", "", block)
        _, _, body = no_comments.partition(",")
        body = body.rstrip().rstrip(";")
        first_field = body.split(",", 1)[0].strip() if body else ""
        name = first_field or "<unnamed>"

        block_changed = False

        def _patch_field(field_match: re.Match[str]) -> str:
            nonlocal block_changed
            value = field_match.group("value")
            if value.upper() in _DDY_PLACEHOLDER_TOKENS:
                block_changed = True
                return field_match.group("lead") + field_match.group("trail")
            return field_match.group(0)

        new_block = _FIELD_VALUE.sub(_patch_field, block)
        if block_changed:
            patched.append(name)
        return new_block

    new_text = _SIZING_DESIGN_DAY_BLOCK.sub(_patch_block, text)
    return new_text, patched


def sanitize_ddy_bytes(data: bytes, name: str) -> tuple[bytes, list[str]]:
    """Return *data*, the bytes of a DDY file called *name*, with placeholder values blanked.

    The in-memory form of [sanitize_ddy_file][idfkit.weather.designday.sanitize_ddy_file]: the weather downloader uses
    it to clean a DDY before the DDY is first written to the cache, so a cached DDY never has to be rewritten under
    a reader. Logs the same warning as [sanitize_ddy_file][idfkit.weather.designday.sanitize_ddy_file], naming *name*.

    Args:
        data: The content of a ``.ddy`` file.
        name: The file name to report in the warning.

    Returns:
        The cleaned bytes (*data* itself if nothing needed cleaning) and the names of the design
        days that had at least one field blanked.
    """
    cleaned, patched = _clean_ddy_bytes(data)
    if patched:
        _warn_sanitized(name, patched)
    return cleaned, patched


def sanitize_ddy_file(ddy_path: Path | str) -> list[str]:
    """Blank placeholder values in ``SizingPeriod:DesignDay`` fields of a DDY file.

    Some upstream DDY archives (notably OneBuilding TMYx files) contain a
    literal ``N`` token in numeric fields of ``SizingPeriod:DesignDay`` when
    the underlying source data is unavailable. EnergyPlus rejects such files
    with a fatal type-constraint error. This helper rewrites the file in
    place, replacing each placeholder with an empty field (which EnergyPlus
    treats as defaulted) so the surrounding design day object remains usable.

    The file is edited in place: a symlink's target is cleaned, and the file keeps its inode,
    owner and permissions. A file nobody else is reading at the same time is the expected case;
    to clean a DDY other threads or processes may be reading, use
    [sanitize_ddy_bytes][idfkit.weather.designday.sanitize_ddy_bytes] and
    publish the result with an atomic rename.

    Args:
        ddy_path: Path to a ``.ddy`` file.

    Returns:
        List of design day names that had at least one field blanked. Empty
        if the file was already clean.
    """
    path = Path(ddy_path)
    cleaned, patched = _clean_ddy_bytes(path.read_bytes())
    if patched:
        path.write_bytes(cleaned)
        _warn_sanitized(path.name, patched)
    return patched


def _clean_ddy_bytes(data: bytes) -> tuple[bytes, list[str]]:
    """Blank the placeholders in *data*; return the result and the design days changed."""
    # Bytes in and out, so original line endings (CRLF on OneBuilding archives, LF elsewhere) are
    # preserved verbatim across the round-trip.
    new_text, patched = _sanitize_ddy_text(data.decode("utf-8", errors="replace"))
    if not patched:
        return data, patched
    return new_text.encode("utf-8"), patched


def _warn_sanitized(name: str, patched: list[str]) -> None:
    logger.warning(
        "Sanitized %s: blanked non-numeric placeholder values in %d SizingPeriod:DesignDay object(s): %s",
        name,
        len(patched),
        ", ".join(patched),
    )


class DesignDayType(Enum):
    """Classification of ASHRAE annual design day conditions.

    Values encode the condition type and annual percentile.
    """

    HEATING_99_6 = "heating_99.6"
    HEATING_99 = "heating_99"
    COOLING_DB_0_4 = "cooling_db_0.4"
    COOLING_DB_1 = "cooling_db_1"
    COOLING_DB_2 = "cooling_db_2"
    COOLING_WB_0_4 = "cooling_wb_0.4"
    COOLING_WB_1 = "cooling_wb_1"
    COOLING_WB_2 = "cooling_wb_2"
    COOLING_ENTH_0_4 = "cooling_enth_0.4"
    COOLING_ENTH_1 = "cooling_enth_1"
    COOLING_ENTH_2 = "cooling_enth_2"
    DEHUMID_0_4 = "dehumid_0.4"
    DEHUMID_1 = "dehumid_1"
    DEHUMID_2 = "dehumid_2"
    HUMIDIFICATION_99_6 = "humidif_99.6"
    HUMIDIFICATION_99 = "humidif_99"
    HTG_WIND_99_6 = "htg_wind_99.6"
    HTG_WIND_99 = "htg_wind_99"
    WIND_0_4 = "wind_0.4"
    WIND_1 = "wind_1"


# Regex patterns for classifying annual design day names.
# The names in DDY files follow ASHRAE conventions, e.g.:
#   "Chicago Ohare Intl AP Ann Htg 99.6% Condns DB"
#   "Chicago Ohare Intl AP Ann Clg .4% Condns DB=>MWB"
#   "Chicago Ohare Intl AP Ann Hum_n 99.6% Condns DP=>MCDB"
#   "Chicago Ohare Intl AP Ann Htg Wind 99.6% Condns WS=>MCDB"
#
# Monthly design days use a different naming scheme and are not classified
# into the DesignDayType enum; use the ``monthly`` property instead.
_CLASSIFY_PATTERNS: list[tuple[re.Pattern[str], DesignDayType]] = [
    # Heating dry-bulb
    (re.compile(r"Htg\s+99\.6%\s+Condns\s+DB", re.IGNORECASE), DesignDayType.HEATING_99_6),
    (re.compile(r"Htg\s+99%\s+Condns\s+DB", re.IGNORECASE), DesignDayType.HEATING_99),
    # Humidification dew-point: "Hum_n 99.6% Condns DP=>MCDB"
    (re.compile(r"Hum_n\s+99\.6%", re.IGNORECASE), DesignDayType.HUMIDIFICATION_99_6),
    (re.compile(r"Hum_n\s+99%", re.IGNORECASE), DesignDayType.HUMIDIFICATION_99),
    # Heating wind speed: "Htg Wind 99.6% Condns WS=>MCDB"
    (re.compile(r"Htg\s+Wind\s+99\.6%", re.IGNORECASE), DesignDayType.HTG_WIND_99_6),
    (re.compile(r"Htg\s+Wind\s+99%", re.IGNORECASE), DesignDayType.HTG_WIND_99),
    # Cooling dry-bulb: "Clg .4% Condns DB=>MWB" or "Clg 0.4% Condns DB=>MWB"
    (re.compile(r"Clg\s+0?\.4%\s+Condns\s+DB", re.IGNORECASE), DesignDayType.COOLING_DB_0_4),
    (re.compile(r"Clg\s+1%\s+Condns\s+DB", re.IGNORECASE), DesignDayType.COOLING_DB_1),
    (re.compile(r"Clg\s+2%\s+Condns\s+DB", re.IGNORECASE), DesignDayType.COOLING_DB_2),
    # Cooling wet-bulb: "Clg .4% Condns WB=>MDB"
    (re.compile(r"Clg\s+0?\.4%\s+Condns\s+WB", re.IGNORECASE), DesignDayType.COOLING_WB_0_4),
    (re.compile(r"Clg\s+1%\s+Condns\s+WB", re.IGNORECASE), DesignDayType.COOLING_WB_1),
    (re.compile(r"Clg\s+2%\s+Condns\s+WB", re.IGNORECASE), DesignDayType.COOLING_WB_2),
    # Cooling enthalpy: "Clg .4% Condns Enth=>MDB"
    (re.compile(r"Clg\s+0?\.4%\s+Condns\s+Enth", re.IGNORECASE), DesignDayType.COOLING_ENTH_0_4),
    (re.compile(r"Clg\s+1%\s+Condns\s+Enth", re.IGNORECASE), DesignDayType.COOLING_ENTH_1),
    (re.compile(r"Clg\s+2%\s+Condns\s+Enth", re.IGNORECASE), DesignDayType.COOLING_ENTH_2),
    # Dehumidification: "Clg .4% Condns DP=>MDB"
    (re.compile(r"Clg\s+0?\.4%\s+Condns\s+DP", re.IGNORECASE), DesignDayType.DEHUMID_0_4),
    (re.compile(r"Clg\s+1%\s+Condns\s+DP", re.IGNORECASE), DesignDayType.DEHUMID_1),
    (re.compile(r"Clg\s+2%\s+Condns\s+DP", re.IGNORECASE), DesignDayType.DEHUMID_2),
    # Wind speed (EnergyPlus-native DDY format): "Coldest Month WS/MDB 0.4%"
    (re.compile(r"Coldest\s+Month\s+WS.*0?\.4%", re.IGNORECASE), DesignDayType.WIND_0_4),
    (re.compile(r"Coldest\s+Month\s+WS.*1%", re.IGNORECASE), DesignDayType.WIND_1),
]

_HEATING_CHOICES = ("99.6%", "99%", "both")
_COOLING_CHOICES = ("0.4%", "1%", "2%", "all")

_MONTH_PATTERN = re.compile(
    r"(?:January|February|March|April|May|June"
    r"|July|August|September|October|November|December)"
    r"\s+\.?\d",
    re.IGNORECASE,
)


def _classify_design_day(name: str) -> DesignDayType | None:
    """Classify a design day by its ASHRAE name.

    Returns ``None`` if the name does not match any known pattern.
    """
    for pattern, dd_type in _CLASSIFY_PATTERNS:
        if pattern.search(name):
            return dd_type
    return None


def _station_dataset(station: WeatherStation, dataset: str) -> WeatherStation:
    """The dataset of *station*'s physical station named *dataset* (a variant, or just its years).

    Raises:
        ValueError: If the station has no such dataset.
    """
    from .index import StationIndex
    from .station import newest_first

    def matches(candidate: WeatherStation) -> bool:
        variant = candidate.dataset_variant.casefold()
        wanted = dataset.strip().casefold()
        return variant == wanted or variant.endswith("." + wanted)

    if matches(station):
        return station
    siblings = [s for s in StationIndex.load().get_by_wmo(station.wmo) if s.station_key == station.station_key]
    for candidate in siblings:
        if matches(candidate):
            return candidate
    available = [s.dataset_variant for s in newest_first([station, *siblings])]
    msg = f"{station.display_name} (WMO {station.wmo}) has no dataset {dataset!r}."
    msg += f" It has: {', '.join(dict.fromkeys(available))}."
    raise ValueError(msg)


class DesignDayManager:
    """Parse DDY files and inject design day conditions into IDF models.

    A DDY file is a valid IDF-syntax file containing ``Site:Location`` and
    ``SizingPeriod:DesignDay`` objects.  This class uses `[idfkit.load_idf][idfkit.load_idf]`
    to parse the file and classifies each design day by its ASHRAE condition
    type.

    Args:
        ddy_path: Path to a ``.ddy`` file.
        version: EnergyPlus version to use for schema resolution.  Defaults
            to the latest supported version (design day fields are stable
            across versions).
    """

    __slots__ = ("_all_objects", "_design_days", "_doc", "_location", "_path", "_station")

    def __init__(
        self,
        ddy_path: Path | str,
        version: tuple[int, int, int] | None = None,
        *,
        station: WeatherStation | None = None,
    ) -> None:
        from ..idf_parser import parse_idf

        self._path = Path(ddy_path)
        self._doc = parse_idf(self._path, version=version or LATEST_VERSION)
        self._design_days: dict[DesignDayType, IDFObject] = {}
        self._all_objects: list[IDFObject] = []
        self._location: IDFObject | None = None
        self._station: WeatherStation | None = station
        self._parse()

    def _parse(self) -> None:
        """Parse and classify the design days in the document."""
        # Extract Site:Location
        if "Site:Location" in self._doc:
            collection = self._doc["Site:Location"]
            if len(collection) > 0:
                self._location = next(iter(collection))

        # Store all SizingPeriod:DesignDay objects and classify annual ones
        if "SizingPeriod:DesignDay" in self._doc:
            for dd in self._doc["SizingPeriod:DesignDay"]:
                self._all_objects.append(dd)
                dd_type = _classify_design_day(dd.name)
                if dd_type is not None:
                    self._design_days[dd_type] = dd

    @classmethod
    def from_station(
        cls,
        station: WeatherStation,
        *,
        dataset: str | None = None,
        version: tuple[int, int, int] | None = None,
    ) -> DesignDayManager:
        """Download the DDY file for a station and parse it.

        Args:
            station: The weather station.
            dataset: Another dataset of the same station to download instead,
                named by its [dataset_variant][idfkit.weather.station.WeatherStation.dataset_variant]
                (``"TMYx.2009-2023"``) or its years (``"2009-2023"``). Defaults
                to *station*'s own dataset; a search result's ``station`` is
                already the newest.
            version: EnergyPlus version for schema resolution.

        Raises:
            ValueError: If the station has no dataset named *dataset*; the
                message lists the ones it has.
        """
        from .download import WeatherDownloader

        if dataset is not None:
            station = _station_dataset(station, dataset)
        downloader = WeatherDownloader()
        ddy_path = downloader.get_ddy(station)
        return cls(ddy_path, version=version, station=station)

    # --- Accessors ----------------------------------------------------------

    @property
    def all_design_days(self) -> list[IDFObject]:
        """All ``SizingPeriod:DesignDay`` objects from the DDY file."""
        return list(self._all_objects)

    @property
    def annual(self) -> list[IDFObject]:
        """All classified annual design day objects."""
        return list(self._design_days.values())

    @property
    def monthly(self) -> list[IDFObject]:
        """All monthly design day objects.

        Monthly design days follow the naming pattern
        ``{Location} {Month} {pct}% Condns {type}`` and are not classified
        into the [DesignDayType][idfkit.weather.designday.DesignDayType] enum.
        """
        return [dd for dd in self._all_objects if _MONTH_PATTERN.search(dd.name)]

    def get(self, dd_type: DesignDayType) -> IDFObject | None:
        """Get a specific design day by type."""
        return self._design_days.get(dd_type)

    @property
    def heating(self) -> list[IDFObject]:
        """All heating design days."""
        return [dd for t, dd in self._design_days.items() if t.value.startswith("heating")]

    @property
    def cooling(self) -> list[IDFObject]:
        """All cooling dry-bulb, wet-bulb, enthalpy, and dehumidification design days."""
        return [dd for t, dd in self._design_days.items() if t.value.startswith(("cooling", "dehumid"))]

    @property
    def location(self) -> IDFObject | None:
        """The ``Site:Location`` object from the DDY file, if present."""
        return self._location

    def raise_if_empty(self) -> None:
        """Raise [NoDesignDaysError][idfkit.exceptions.NoDesignDaysError] if this DDY has no design days.

        When constructed via [from_station][idfkit.weather.designday.DesignDayManager.from_station], the error message includes
        suggestions for nearby stations that may have design day data.

        Raises:
            NoDesignDaysError: If ``all_design_days`` is empty.
        """
        if self._all_objects:
            return

        station_name: str | None = None
        nearby: list[str] = []

        # Extract station name from Site:Location if available
        if self._location is not None:
            station_name = self._location.name
        elif self._station is not None:
            station_name = self._station.display_name

        # Find nearby stations if we have coordinates
        if self._station is not None:
            from .index import StationIndex

            try:
                index = StationIndex.load()
                results = index.nearest(
                    self._station.latitude,
                    self._station.longitude,
                    limit=6,
                )
                for r in results:
                    # Skip the current station
                    if r.station.wmo == self._station.wmo:
                        continue
                    nearby.append(f"{r.station.display_name} (WMO {r.station.wmo}, {r.distance_km:.0f} km)")
                    if len(nearby) >= 5:
                        break
            except Exception:  # noqa: S110 - Don't let suggestion lookup break the error
                pass

        raise NoDesignDaysError(
            station_name=station_name,
            ddy_path=str(self._path),
            nearby_suggestions=nearby,
        )

    # --- Injection ----------------------------------------------------------

    @staticmethod
    def _select_groups(
        *,
        heating: str,
        cooling: str,
        include_wet_bulb: bool,
        include_enthalpy: bool,
        include_dehumidification: bool,
        include_wind: bool,
    ) -> list[tuple[list[DesignDayType], bool]]:
        """Build the requested design day groups.

        Each group is ``(types, all_required)``: a single percentile requires its one type, while
        ``"both"``, ``"all"`` and the wind group take whichever of their types the DDY has but
        need at least one.

        Raises:
            ValueError: If *heating* or *cooling* is not one of the accepted values.
        """
        _P = DesignDayType
        if heating not in _HEATING_CHOICES:
            msg = f"heating must be one of {', '.join(map(repr, _HEATING_CHOICES))}, got {heating!r}"
            raise ValueError(msg)
        if cooling not in _COOLING_CHOICES:
            msg = f"cooling must be one of {', '.join(map(repr, _COOLING_CHOICES))}, got {cooling!r}"
            raise ValueError(msg)

        groups: list[tuple[list[DesignDayType], bool]] = []

        # Heating
        _heating = {"99.6%": [_P.HEATING_99_6], "99%": [_P.HEATING_99], "both": [_P.HEATING_99_6, _P.HEATING_99]}
        groups.append((_heating[heating], heating != "both"))

        def _cooling(t04: DesignDayType, t1: DesignDayType, t2: DesignDayType) -> tuple[list[DesignDayType], bool]:
            by_pct = {"0.4%": [t04], "1%": [t1], "2%": [t2], "all": [t04, t1, t2]}
            return by_pct[cooling], cooling != "all"

        groups.append(_cooling(_P.COOLING_DB_0_4, _P.COOLING_DB_1, _P.COOLING_DB_2))
        if include_wet_bulb:
            groups.append(_cooling(_P.COOLING_WB_0_4, _P.COOLING_WB_1, _P.COOLING_WB_2))
        if include_enthalpy:
            groups.append(_cooling(_P.COOLING_ENTH_0_4, _P.COOLING_ENTH_1, _P.COOLING_ENTH_2))
        if include_dehumidification:
            groups.append(_cooling(_P.DEHUMID_0_4, _P.DEHUMID_1, _P.DEHUMID_2))

        # Wind (both OneBuilding "Htg Wind" and EnergyPlus "Coldest Month WS" formats)
        if include_wind:
            groups.append(([_P.HTG_WIND_99_6, _P.HTG_WIND_99, _P.WIND_0_4, _P.WIND_1], False))

        return groups

    def _resolve(self, groups: list[tuple[list[DesignDayType], bool]]) -> list[IDFObject]:
        """Look up every requested design day, raising before anything is changed if one is missing."""
        found: list[IDFObject] = []
        missing: list[DesignDayType] = []
        for types, all_required in groups:
            present = [self._design_days[t] for t in types if t in self._design_days]
            if all_required and len(present) < len(types):
                missing.extend(t for t in types if t not in self._design_days)
            elif not present:
                missing.extend(types)
            found.extend(present)
        if missing:
            station_name = self._location.name if self._location is not None else None
            raise MissingDesignDaysError(
                missing, list(self._design_days), station_name=station_name, ddy_path=str(self._path)
            )
        return found

    def apply_to_model(
        self,
        model: AnyIDFDocument,
        *,
        heating: Literal["99.6%", "99%", "both"] = "99.6%",
        cooling: Literal["0.4%", "1%", "2%", "all"] = "1%",
        include_wet_bulb: bool = False,
        include_enthalpy: bool = False,
        include_dehumidification: bool = False,
        include_wind: bool = False,
        update_location: bool = True,
        replace_existing: bool = True,
    ) -> list[str]:
        """Inject design day objects into an IDF model.

        Selects the appropriate design days based on common ASHRAE sizing
        practices and adds them as ``SizingPeriod:DesignDay`` objects.

        Args:
            model: The target [IDFDocument][idfkit.document.IDFDocument].
            heating: Which heating percentile to include; ``"both"`` takes the
                99.6% and 99% days the file has.
            cooling: Which cooling percentile to include, for the dry-bulb day and
                for each ``include_*`` cooling category; ``"all"`` takes the 0.4%,
                1% and 2% days the file has.
            include_wet_bulb: Also include cooling wet-bulb design days.
            include_enthalpy: Also include cooling enthalpy design days.
            include_dehumidification: Also include dehumidification design days.
            include_wind: Also include the heating wind-speed design days the file has.
            update_location: Update the ``Site:Location`` object to match the
                DDY file metadata.
            replace_existing: Remove existing ``SizingPeriod:DesignDay`` objects
                before adding new ones. They are removed only once every requested
                design day has been found.

        Returns:
            List of design day names that were added.

        Raises:
            ValueError: If *heating* or *cooling* is not one of the accepted values.
            MissingDesignDaysError: If the DDY file lacks a requested design day: a single
                percentile it does not have, or a group (``"both"``, ``"all"``, an ``include_*``
                flag) of which it has none. Raised before the model is changed.
        """
        groups = self._select_groups(
            heating=heating,
            cooling=cooling,
            include_wet_bulb=include_wet_bulb,
            include_enthalpy=include_enthalpy,
            include_dehumidification=include_dehumidification,
            include_wind=include_wind,
        )
        # Resolve everything before touching the model, so a missing day leaves it unchanged.
        selected = self._resolve(groups)

        # Remove existing design days if requested
        if replace_existing and "SizingPeriod:DesignDay" in model:
            existing = list(model["SizingPeriod:DesignDay"])
            model.removeidfobjects(existing)

        # Add selected design days (as copies so the DDY document is not mutated)
        added_names: list[str] = []
        for dd in selected:
            model.copyidfobject(dd)
            added_names.append(dd.name)

        # Update Site:Location if requested
        if update_location and self._location is not None:
            if "Site:Location" in model:
                existing_locs = list(model["Site:Location"])
                model.removeidfobjects(existing_locs)
            model.copyidfobject(self._location)

        return added_names

    def summary(self) -> str:
        """Human-readable summary of all design days in the DDY file."""
        monthly_count = len(self.monthly)
        lines = [f"Design days from: {self._path.name}", ""]
        if self._location:
            lines.append(f"  Location: {self._location.name}")
        lines.append(f"  Design days found: {len(self._all_objects)}")
        lines.append(f"  Annual (classified): {len(self._design_days)}")
        if monthly_count:
            lines.append(f"  Monthly: {monthly_count}")
        lines.append("")
        for dd_type, dd in sorted(self._design_days.items(), key=lambda x: x[0].value):
            lines.append(f"  [{dd_type.value}] {dd.name}")
        return "\n".join(lines)


def apply_ashrae_sizing(
    model: AnyIDFDocument,
    station: WeatherStation,
    *,
    standard: Literal["90.1", "general"] = "general",
    version: tuple[int, int, int] | None = None,
) -> list[str]:
    """Apply standard ASHRAE sizing design days to a model.

    This is the one-line convenience function for the most common use case.

    Presets:
        - ``"90.1"``: Heating 99.6% + Cooling 1% DB + Cooling 1% WB
          (per ASHRAE Standard 90.1 requirements).
        - ``"general"``: Heating 99.6% + Cooling 0.4% DB
          (conservative general practice).

    Args:
        model: The [IDFDocument][idfkit.document.IDFDocument] to modify.
        station: Weather station whose DDY file to use.
        standard: ASHRAE preset to apply.
        version: EnergyPlus version for schema resolution.

    Returns:
        List of design day names that were added.

    Raises:
        NoDesignDaysError: If the station's DDY file contains no design days.
            The exception includes suggestions for nearby stations that may
            have design day data.
    """
    ddm = DesignDayManager.from_station(station, version=version)
    ddm.raise_if_empty()
    if standard == "90.1":
        return ddm.apply_to_model(model, heating="99.6%", cooling="1%", include_wet_bulb=True)
    return ddm.apply_to_model(model, heating="99.6%", cooling="0.4%")
