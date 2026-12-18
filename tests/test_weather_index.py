"""Tests for idfkit.weather.index (offline, no network)."""

from __future__ import annotations

import gzip
import json
import logging
import os
import sys
import tempfile
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from idfkit.weather.index import (
    _CACHE_DIR_ENV_VAR,  # pyright: ignore[reportPrivateUsage]
    _CACHED_INDEX,  # pyright: ignore[reportPrivateUsage]
    _WARNED_FALLBACK_LOCATIONS,  # pyright: ignore[reportPrivateUsage]
    StationIndex,
    _download_file,  # pyright: ignore[reportPrivateUsage]
    _ensure_index_file,  # pyright: ignore[reportPrivateUsage]
    _extract_wmo_from_filename,  # pyright: ignore[reportPrivateUsage]
    _head_last_modified,  # pyright: ignore[reportPrivateUsage]
    _is_epw_filename,  # pyright: ignore[reportPrivateUsage]
    _is_writable_dir,  # pyright: ignore[reportPrivateUsage]
    _load_compressed_index,  # pyright: ignore[reportPrivateUsage]
    _parse_kml,  # pyright: ignore[reportPrivateUsage]
    _parse_url_metadata,  # pyright: ignore[reportPrivateUsage]
    _platform_cache_dir,  # pyright: ignore[reportPrivateUsage]
    _save_compressed_index,  # pyright: ignore[reportPrivateUsage]
    _score_station,  # pyright: ignore[reportPrivateUsage]
    _strip_weather_extension,  # pyright: ignore[reportPrivateUsage]
    _temp_cache_dir,  # pyright: ignore[reportPrivateUsage]
    default_cache_dir,
)
from idfkit.weather.station import SearchResult, SpatialResult, WeatherStation


def _fixture_stations() -> list[WeatherStation]:
    """A small hand-crafted station list for search and spatial tests."""
    return [
        WeatherStation(
            country="USA",
            state="IL",
            city="Chicago.Ohare.Intl.AP",
            wmo="725300",
            source="TMYx.2009-2023",
            latitude=41.98,
            longitude=-87.92,
            timezone=-6.0,
            elevation=201.0,
            url="https://climate.onebuilding.org/WMO_Region_4_North_and_Central_America/USA_United_States_of_America/IL_Illinois/USA_IL_Chicago.Ohare.Intl.AP.725300_TMYx.2009-2023.zip",
            ashrae_climate_zone="5A - Cool - Humid",
            heating_design_db_c=-17.4,
            cooling_design_db_c=32.5,
            hdd18=3454,
            cdd10=2103,
        ),
        WeatherStation(
            country="USA",
            state="IL",
            city="Chicago.Midway.AP",
            wmo="725340",
            source="TMYx.2009-2023",
            latitude=41.79,
            longitude=-87.75,
            timezone=-6.0,
            elevation=189.0,
            url="https://climate.onebuilding.org/WMO_Region_4_North_and_Central_America/USA_United_States_of_America/IL_Illinois/USA_IL_Chicago.Midway.AP.725340_TMYx.2009-2023.zip",
            ashrae_climate_zone="5A - Cool - Humid",
            heating_design_db_c=-17.0,
            cooling_design_db_c=32.6,
            hdd18=3380,
            cdd10=2155,
            design_conditions_source_wmo="725300",
        ),
        WeatherStation(
            country="USA",
            state="NY",
            city="New.York.J.F.Kennedy.Intl.AP",
            wmo="744860",
            source="TMYx",
            latitude=40.64,
            longitude=-73.76,
            timezone=-5.0,
            elevation=4.0,
            url="https://climate.onebuilding.org/WMO_Region_4_North_and_Central_America/USA_United_States_of_America/NY_New_York/USA_NY_New.York.J.F.Kennedy.Intl.AP.744860_TMYx.zip",
            ashrae_climate_zone="4A - Mixed - Humid",
            heating_design_db_c=-10.5,
            cooling_design_db_c=31.2,
            hdd18=2625,
            cdd10=1869,
        ),
        WeatherStation(
            country="GBR",
            state="",
            city="London.Heathrow.AP",
            wmo="037720",
            source="TMYx",
            latitude=51.48,
            longitude=-0.45,
            timezone=0.0,
            elevation=25.0,
            url="https://climate.onebuilding.org/WMO_Region_6_Europe/GBR_United_Kingdom/GBR_London.Heathrow.AP.037720_TMYx.zip",
            ashrae_climate_zone="4A - Mixed - Humid",
            heating_design_db_c=-3.4,
            cooling_design_db_c=27.4,
            hdd18=2387,
            cdd10=916,
        ),
        WeatherStation(
            country="FRA",
            state="",
            city="Paris.Orly.AP",
            wmo="071490",
            source="TMYx",
            latitude=48.73,
            longitude=2.40,
            timezone=1.0,
            elevation=89.0,
            url="https://climate.onebuilding.org/WMO_Region_6_Europe/FRA_France/FRA_Paris.Orly.AP.071490_TMYx.zip",
            ashrae_climate_zone="4A - Mixed - Humid",
            heating_design_db_c=-4.5,
            cooling_design_db_c=29.6,
            hdd18=2390,
            cdd10=1147,
        ),
    ]


# ---------------------------------------------------------------------------
# default_cache_dir (lines 46-54)
# ---------------------------------------------------------------------------


class TestDefaultCacheDir:
    """Platform resolution, with no override set."""

    @pytest.fixture(autouse=True)
    def _no_override(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The platform branches only run when IDFKIT_CACHE_DIR is unset."""
        monkeypatch.delenv(_CACHE_DIR_ENV_VAR, raising=False)

    def test_win32(self) -> None:
        with patch("idfkit.weather.index.sys") as mock_sys:
            mock_sys.platform = "win32"
            with patch.dict(os.environ, {"LOCALAPPDATA": "/tmp/appdata"}, clear=False):  # noqa: S108
                result = default_cache_dir()
                assert result == Path("/tmp/appdata/idfkit/cache/weather")  # noqa: S108

    def test_win32_fallback(self) -> None:
        with patch("idfkit.weather.index.sys") as mock_sys:
            mock_sys.platform = "win32"
            env = dict(os.environ)
            env.pop("LOCALAPPDATA", None)
            with patch.dict(os.environ, env, clear=True):
                result = default_cache_dir()
                assert "idfkit" in str(result)
                assert "cache" in str(result)

    def test_darwin(self) -> None:
        with patch("idfkit.weather.index.sys") as mock_sys:
            mock_sys.platform = "darwin"
            result = default_cache_dir()
            assert "Library/Caches/idfkit/weather" in result.as_posix()

    def test_linux_default(self) -> None:
        with patch("idfkit.weather.index.sys") as mock_sys:
            mock_sys.platform = "linux"
            env = dict(os.environ)
            env.pop("XDG_CACHE_HOME", None)
            with patch.dict(os.environ, env, clear=True):
                result = default_cache_dir()
                assert ".cache/idfkit/weather" in result.as_posix()

    def test_linux_xdg(self) -> None:
        with patch("idfkit.weather.index.sys") as mock_sys:
            mock_sys.platform = "linux"
            with patch.dict(os.environ, {"XDG_CACHE_HOME": "/tmp/xdg"}, clear=False):  # noqa: S108
                result = default_cache_dir()
                assert result == Path("/tmp/xdg/idfkit/weather")  # noqa: S108


# ---------------------------------------------------------------------------
# default_cache_dir: IDFKIT_CACHE_DIR override and writable fallback
# ---------------------------------------------------------------------------


_ROOT_CANNOT_TEST_PERMISSIONS = hasattr(os, "geteuid") and os.geteuid() == 0

requires_posix_permissions = pytest.mark.skipif(
    sys.platform == "win32" or _ROOT_CANNOT_TEST_PERMISSIONS,
    reason="needs POSIX mode bits enforced against a non-root user",
)


@pytest.fixture
def read_only_dir(tmp_path: Path) -> Iterator[Path]:
    """A genuinely unwritable directory, restored even when the test fails."""
    directory = tmp_path / "read-only-home"
    directory.mkdir()
    directory.chmod(0o500)
    try:
        yield directory
    finally:
        directory.chmod(0o700)


@pytest.fixture(autouse=True)
def _reset_fallback_warnings() -> Iterator[None]:
    """The fallback warning is once-per-location per process; isolate the tests."""
    _WARNED_FALLBACK_LOCATIONS.clear()
    yield
    _WARNED_FALLBACK_LOCATIONS.clear()


class TestCacheDirOverride:
    """IDFKIT_CACHE_DIR wins over the platform resolution."""

    def test_override_wins_over_platform_path(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        chosen = tmp_path / "chosen-cache"
        monkeypatch.setenv(_CACHE_DIR_ENV_VAR, str(chosen))

        result = default_cache_dir()

        assert result == chosen
        assert result != _platform_cache_dir()

    def test_override_need_not_exist_yet(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        chosen = tmp_path / "not" / "created" / "yet"
        monkeypatch.setenv(_CACHE_DIR_ENV_VAR, str(chosen))

        assert default_cache_dir() == chosen
        assert not chosen.exists()  # resolution must not create anything

    def test_override_expands_leading_tilde(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(_CACHE_DIR_ENV_VAR, "~/idfkit-cache-under-home")

        assert default_cache_dir() == Path.home() / "idfkit-cache-under-home"

    @pytest.mark.parametrize("blank", ["", "   ", "\t\n"])
    def test_blank_override_counts_as_unset(self, blank: str, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(_CACHE_DIR_ENV_VAR, blank)

        assert default_cache_dir() == _platform_cache_dir()

    def test_unset_resolves_to_todays_platform_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The ordinary case is unchanged: no override, writable home."""
        monkeypatch.delenv(_CACHE_DIR_ENV_VAR, raising=False)

        assert default_cache_dir() == _platform_cache_dir()


class TestCacheDirWritableFallback:
    """A preferred location that cannot be written falls back to the temp directory."""

    @staticmethod
    def _point_platform_paths_at(directory: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Aim every platform branch's base directory at *directory*.

        Setting all three keeps the test honest on whichever platform it runs:
        HOME drives the macOS branch and the POSIX ``~/.cache`` default,
        XDG_CACHE_HOME the POSIX branch, LOCALAPPDATA the Windows branch.
        """
        monkeypatch.delenv(_CACHE_DIR_ENV_VAR, raising=False)
        monkeypatch.setenv("HOME", str(directory))
        monkeypatch.setenv("XDG_CACHE_HOME", str(directory))
        monkeypatch.setenv("LOCALAPPDATA", str(directory))

    @requires_posix_permissions
    def test_falls_back_to_temp_when_preferred_unwritable(
        self, read_only_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._point_platform_paths_at(read_only_dir, monkeypatch)
        assert not _is_writable_dir(_platform_cache_dir())  # the setup really is read-only

        result = default_cache_dir()

        assert result == _temp_cache_dir()
        assert result.is_relative_to(tempfile.gettempdir())
        assert not result.is_relative_to(read_only_dir)

    @requires_posix_permissions
    def test_fallback_warns_naming_both_locations(
        self, read_only_dir: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        self._point_platform_paths_at(read_only_dir, monkeypatch)
        preferred = _platform_cache_dir()

        with caplog.at_level(logging.WARNING, logger="idfkit.weather.index"):
            default_cache_dir()

        assert len(caplog.records) == 1
        message = caplog.records[0].getMessage()
        assert str(preferred) in message
        assert str(_temp_cache_dir()) in message
        assert _CACHE_DIR_ENV_VAR in message

    @requires_posix_permissions
    def test_fallback_warns_once_per_location(
        self, read_only_dir: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        self._point_platform_paths_at(read_only_dir, monkeypatch)

        with caplog.at_level(logging.WARNING, logger="idfkit.weather.index"):
            first = default_cache_dir()
            second = default_cache_dir()

        assert first == second == _temp_cache_dir()
        assert len(caplog.records) == 1  # not once per call

    @requires_posix_permissions
    def test_explicit_override_does_not_fall_back(
        self, read_only_dir: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A named location is honoured even when unwritable, so the write fails loudly."""
        monkeypatch.setenv(_CACHE_DIR_ENV_VAR, str(read_only_dir))

        with caplog.at_level(logging.WARNING, logger="idfkit.weather.index"):
            result = default_cache_dir()

        assert result == read_only_dir
        assert result != _temp_cache_dir()
        assert caplog.records == []

    def test_no_fallback_when_preferred_is_writable(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self._point_platform_paths_at(tmp_path, monkeypatch)

        assert default_cache_dir() == _platform_cache_dir()


class TestIsWritableDir:
    def test_existing_writable_directory(self, tmp_path: Path) -> None:
        assert _is_writable_dir(tmp_path)

    def test_missing_directory_judged_by_nearest_existing_ancestor(self, tmp_path: Path) -> None:
        assert _is_writable_dir(tmp_path / "a" / "b" / "c")

    def test_path_occupied_by_a_file(self, tmp_path: Path) -> None:
        occupied = tmp_path / "not-a-directory"
        occupied.write_text("")
        assert not _is_writable_dir(occupied)

    @requires_posix_permissions
    def test_read_only_directory(self, read_only_dir: Path) -> None:
        assert not _is_writable_dir(read_only_dir)

    @requires_posix_permissions
    def test_missing_directory_under_a_read_only_parent(self, read_only_dir: Path) -> None:
        assert not _is_writable_dir(read_only_dir / "would-need-creating")


# ---------------------------------------------------------------------------
# _download_file (lines 68-73)
# ---------------------------------------------------------------------------


class TestDownloadFile:
    def test_downloads_to_dest(self, tmp_path: Path) -> None:
        dest = tmp_path / "subdir" / "file.kml"
        mock_resp = MagicMock()
        mock_resp.read.return_value = b"data"
        mock_resp.headers.get.return_value = "Mon, 01 Jan 2024 00:00:00 GMT"
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)

        with patch("idfkit.weather.index.urlopen", return_value=mock_resp):
            lm = _download_file("https://example.com/file.kml", dest)

        assert dest.read_bytes() == b"data"
        assert lm == "Mon, 01 Jan 2024 00:00:00 GMT"

    def test_returns_none_when_no_header(self, tmp_path: Path) -> None:
        dest = tmp_path / "file.kml"
        mock_resp = MagicMock()
        mock_resp.read.return_value = b"data"
        mock_resp.headers.get.return_value = None
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)

        with patch("idfkit.weather.index.urlopen", return_value=mock_resp):
            lm = _download_file("https://example.com/file.kml", dest)

        assert lm is None


# ---------------------------------------------------------------------------
# _ensure_index_file (lines 82-91)
# ---------------------------------------------------------------------------


class TestEnsureIndexFile:
    def test_already_cached(self, tmp_path: Path) -> None:
        cached = tmp_path / "indexes" / "test.kml"
        cached.parent.mkdir(parents=True)
        cached.write_text("existing")
        path, lm = _ensure_index_file("test.kml", tmp_path)
        assert path == cached
        assert lm is None

    def test_downloads_on_miss(self, tmp_path: Path) -> None:
        mock_resp = MagicMock()
        mock_resp.read.return_value = b"<kml/>"
        mock_resp.headers.get.return_value = "Tue, 02 Jan 2024"
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)

        with patch("idfkit.weather.index.urlopen", return_value=mock_resp):
            path, lm = _ensure_index_file("Region1.kml", tmp_path)

        assert path.exists()
        assert lm == "Tue, 02 Jan 2024"

    def test_raises_on_download_error(self, tmp_path: Path) -> None:
        from urllib.error import URLError

        with (
            patch("idfkit.weather.index.urlopen", side_effect=URLError("connection failed")),
            pytest.raises(RuntimeError, match="Failed to download"),
        ):
            _ensure_index_file("Region1.kml", tmp_path)


# ---------------------------------------------------------------------------
# _parse_url_metadata
# ---------------------------------------------------------------------------


class TestParseUrlMetadata:
    def test_us_with_state(self) -> None:
        url = (
            "https://climate.onebuilding.org/WMO_Region_4_North_and_Central_America/"
            "USA_United_States_of_America/IL_Illinois/"
            "USA_IL_Chicago.Ohare.Intl.AP.725300_TMYx.2009-2023.zip"
        )
        country, state, city, wmo = _parse_url_metadata(url)
        assert country == "USA"
        assert state == "IL"
        assert city == "Chicago.Ohare.Intl.AP"
        assert wmo == "725300"

    def test_non_us_no_state(self) -> None:
        url = (
            "https://climate.onebuilding.org/WMO_Region_6_Europe/"
            "GBR_United_Kingdom/GBR_London.Heathrow.AP.037720_TMYx.zip"
        )
        country, state, city, wmo = _parse_url_metadata(url)
        assert country == "GBR"
        assert state == ""
        assert city == "London.Heathrow.AP"
        assert wmo == "037720"  # Leading zero preserved

    def test_preserves_leading_zero(self) -> None:
        url = "https://example.com/FRA_Paris.Orly.AP.071490_TMYx.zip"
        _, _, _, wmo = _parse_url_metadata(url)
        assert wmo == "071490"


# ---------------------------------------------------------------------------
# _parse_kml
# ---------------------------------------------------------------------------


def _build_kml(placemarks_xml: str) -> str:
    """Wrap one or more placemark fragments in a minimal KML document."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<kml xmlns="http://earth.google.com/kml/2.1">'
        "<Document>"
        f"{placemarks_xml}"
        "</Document>"
        "</kml>"
    )


def _placemark(
    name: str,
    description: str | None,
    coords: str | None = "-87.92,41.98,201",
) -> str:
    parts = [f"<Placemark><name>{name}</name>"]
    if description is not None:
        parts.append(f"<description><![CDATA[{description}]]></description>")
    if coords is not None:
        parts.append(f"<Point><coordinates>{coords}</coordinates></Point>")
    parts.append("</Placemark>")
    return "".join(parts)


_FULL_DESCRIPTION = """<table>
<tr><td colspan="2"><b>USA IL Chicago.Ohare.Intl.AP.725300 TMYx.2009-2023</b></td></tr>
<tr><td><b>Data Source TMYx.2009-2023</td></tr>
<tr><td>WMO <b>725300</b></td></tr>
<tr><td>Elevation <b>201</b> m</td></tr>
<tr><td>Time Zone {GMT <b>-6.0</b> hours}</td></tr>
<tr><td>ASHRAE HOF 2025 Climate Zone <b>5A - Cool - Humid</b></td></tr>
<tr><td>99% Heating DB <b>-17.4 C</b>, <b>0.7 F</b></td></tr>
<tr><td>1% Cooling DB <b>32.5 C</b>, <b>90.5 F</b></td></tr>
<tr><td>HDD18 <b>3454</b>, CDD10 <b>2103</b></td></tr>
<tr><td>URL https://climate.onebuilding.org/WMO_Region_4_North_and_Central_America/USA_United_States_of_America/IL_Illinois/USA_IL_Chicago.Ohare.Intl.AP.725300_TMYx.2009-2023.zip</td></tr>
</table>"""

_ALTERNATE_WMO_DESCRIPTION = """<table>
<tr><td><b>Data Source TMY3</td></tr>
<tr><td>Elevation <b>1</b> m</td></tr>
<tr><td>Time Zone {GMT <b>-10.0</b> hours}</td></tr>
<tr><td>ASHRAE HOF 2025 Climate Zone <b>0A - Extremely Hot - Humid</b></td></tr>
<tr><td>Design conditions from alternate WMO 911900</td></tr>
<tr><td>99% Heating DB <b>14.0 C</b>, <b>57.2 F</b></td></tr>
<tr><td>1% Cooling DB <b>30.0 C</b>, <b>86.0 F</b></td></tr>
<tr><td>HDD18 <b>0</b>, CDD10 <b>5444</b></td></tr>
<tr><td>URL https://climate.onebuilding.org/WMO_Region_5_Southwest_Pacific/USA_United_States_of_America/HI_Hawaii/USA_HI_Kapalua-West.Maui.AP.911900_TMY3.zip</td></tr>
</table>"""


class TestParseKml:
    def test_full_placemark(self, tmp_path: Path) -> None:
        kml = _build_kml(_placemark("Chicago O'Hare", _FULL_DESCRIPTION, "-87.92,41.98,201"))
        path = tmp_path / "test.kml"
        path.write_text(kml, encoding="utf-8")

        stations = _parse_kml(path)
        assert len(stations) == 1
        s = stations[0]
        assert s.country == "USA"
        assert s.state == "IL"
        assert s.city == "Chicago.Ohare.Intl.AP"
        assert s.wmo == "725300"
        assert s.source == "TMYx.2009-2023"
        assert s.latitude == 41.98
        assert s.longitude == -87.92
        assert s.timezone == -6.0
        assert s.elevation == 201.0
        assert s.ashrae_climate_zone == "5A - Cool - Humid"
        assert s.heating_design_db_c == -17.4
        assert s.cooling_design_db_c == 32.5
        assert s.hdd18 == 3454
        assert s.cdd10 == 2103
        assert s.design_conditions_source_wmo is None

    def test_alternate_wmo_annotation(self, tmp_path: Path) -> None:
        kml = _build_kml(_placemark("Kapalua", _ALTERNATE_WMO_DESCRIPTION, "-156.67,20.96,1"))
        path = tmp_path / "test.kml"
        path.write_text(kml, encoding="utf-8")

        stations = _parse_kml(path)
        assert len(stations) == 1
        assert stations[0].design_conditions_source_wmo == "911900"
        assert stations[0].ashrae_climate_zone == "0A - Extremely Hot - Humid"

    def test_sentinel_no_description(self, tmp_path: Path) -> None:
        """A region-label placemark with no description is skipped silently."""
        kml = _build_kml(
            _placemark("Region Label", description=None, coords="0,0,0")
            + _placemark("Chicago O'Hare", _FULL_DESCRIPTION, "-87.92,41.98,201")
        )
        path = tmp_path / "test.kml"
        path.write_text(kml, encoding="utf-8")

        stations = _parse_kml(path)
        assert len(stations) == 1
        assert stations[0].wmo == "725300"

    def test_sentinel_no_url(self, tmp_path: Path) -> None:
        """A placemark whose description has no download URL is skipped silently."""
        no_url = "<table><tr><td>Some metadata without a download link</td></tr></table>"
        kml = _build_kml(_placemark("Header", no_url, "0,0,0"))
        path = tmp_path / "test.kml"
        path.write_text(kml, encoding="utf-8")

        assert _parse_kml(path) == []

    def test_missing_required_field_raises(self, tmp_path: Path) -> None:
        """Real placemark missing a required climate field surfaces loudly."""
        broken = """<table>
<tr><td><b>Data Source TMYx</td></tr>
<tr><td>Elevation <b>10</b> m</td></tr>
<tr><td>Time Zone {GMT <b>0.0</b> hours}</td></tr>
<tr><td>99% Heating DB <b>-5.0 C</b>, <b>23.0 F</b></td></tr>
<tr><td>1% Cooling DB <b>30.0 C</b>, <b>86.0 F</b></td></tr>
<tr><td>HDD18 <b>2000</b>, CDD10 <b>1000</b></td></tr>
<tr><td>URL https://example.com/XYZ_Broken.Station.999999_TMYx.zip</td></tr>
</table>"""
        kml = _build_kml(_placemark("Broken Station", broken, "0,0,0"))
        path = tmp_path / "broken.kml"
        path.write_text(kml, encoding="utf-8")

        with pytest.raises(ValueError, match=r"climate_zone.*Broken Station|Broken Station.*climate_zone"):
            _parse_kml(path)

    def test_country_state_from_url(self, tmp_path: Path) -> None:
        """The non-US placemark exercises the no-state branch of URL parsing."""
        gbr_desc = """<table>
<tr><td><b>Data Source TMYx</td></tr>
<tr><td>Elevation <b>25</b> m</td></tr>
<tr><td>Time Zone {GMT <b>0.0</b> hours}</td></tr>
<tr><td>ASHRAE HOF 2025 Climate Zone <b>4A - Mixed - Humid</b></td></tr>
<tr><td>99% Heating DB <b>-3.4 C</b>, <b>25.9 F</b></td></tr>
<tr><td>1% Cooling DB <b>27.4 C</b>, <b>81.3 F</b></td></tr>
<tr><td>HDD18 <b>2387</b>, CDD10 <b>916</b></td></tr>
<tr><td>URL https://climate.onebuilding.org/WMO_Region_6_Europe/GBR_United_Kingdom/GBR_London.Heathrow.AP.037720_TMYx.zip</td></tr>
</table>"""
        kml = _build_kml(_placemark("London Heathrow", gbr_desc, "-0.45,51.48,25"))
        path = tmp_path / "gbr.kml"
        path.write_text(kml, encoding="utf-8")

        stations = _parse_kml(path)
        assert len(stations) == 1
        s = stations[0]
        assert s.country == "GBR"
        assert s.state == ""
        assert s.city == "London.Heathrow.AP"
        assert s.wmo == "037720"


# ---------------------------------------------------------------------------
# _head_last_modified (lines 190-195)
# ---------------------------------------------------------------------------


class TestHeadLastModified:
    def test_returns_header(self) -> None:
        mock_resp = MagicMock()
        mock_resp.headers.get.return_value = "Wed, 03 Jan 2024"
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)

        with patch("idfkit.weather.index.urlopen", return_value=mock_resp):
            result = _head_last_modified("https://example.com/file")
        assert result == "Wed, 03 Jan 2024"

    def test_returns_none_on_error(self) -> None:
        from urllib.error import URLError

        with patch("idfkit.weather.index.urlopen", side_effect=URLError("offline")):
            result = _head_last_modified("https://example.com/file")
        assert result is None


# ---------------------------------------------------------------------------
# EPW filename helpers (lines 249, etc.)
# ---------------------------------------------------------------------------


class TestEpwFilenameDetection:
    def test_us_filename(self) -> None:
        assert _is_epw_filename("USA_IL_Chicago.Ohare.Intl.AP.725300_TMYx.2009-2023")

    def test_non_us_filename(self) -> None:
        assert _is_epw_filename("GBR_London.Heathrow.AP.037720_TMYx")

    def test_filename_with_extension(self) -> None:
        assert _is_epw_filename("USA_IL_Chicago.Ohare.Intl.AP.725300_TMYx.2009-2023.zip")
        assert _is_epw_filename("USA_IL_Chicago.Ohare.Intl.AP.725300_TMYx.2009-2023.epw")

    def test_plain_query_not_detected(self) -> None:
        assert not _is_epw_filename("chicago ohare")

    def test_wmo_only_not_detected(self) -> None:
        assert not _is_epw_filename("725300")

    def test_extract_wmo(self) -> None:
        assert _extract_wmo_from_filename("USA_IL_Chicago.Ohare.Intl.AP.725300_TMYx.2009-2023") == "725300"

    def test_extract_wmo_leading_zeros(self) -> None:
        assert _extract_wmo_from_filename("GBR_London.Heathrow.AP.037720_TMYx") == "037720"

    def test_extract_wmo_with_extension(self) -> None:
        assert _extract_wmo_from_filename("USA_IL_Chicago.Ohare.Intl.AP.725300_TMYx.2009-2023.zip") == "725300"

    def test_extract_wmo_no_underscore(self) -> None:
        """No underscore means rsplit gives < 2 parts -> None."""
        assert _extract_wmo_from_filename("nodots") is None

    def test_extract_wmo_no_digit_suffix(self) -> None:
        """Prefix has no digit-only last dot-part -> None (line 249)."""
        assert _extract_wmo_from_filename("USA_TMYx") is None

    def test_strip_weather_extension(self) -> None:
        assert _strip_weather_extension("file.zip") == "file"
        assert _strip_weather_extension("file.epw") == "file"
        assert _strip_weather_extension("file.ddy") == "file"
        assert _strip_weather_extension("file.stat") == "file"
        assert _strip_weather_extension("file.txt") == "file.txt"


# ---------------------------------------------------------------------------
# _score_station (lines 276-296)
# ---------------------------------------------------------------------------


class TestScoreStation:
    def test_exact_wmo_match(self) -> None:
        station = _fixture_stations()[0]
        score, field = _score_station(station, "725300", ["725300"])
        assert score == 1.0
        assert field == "wmo"

    def test_display_name_substring(self) -> None:
        station = _fixture_stations()[0]
        # "chicago ohare" is a substring of the display name
        score, field = _score_station(station, "chicago ohare", ["chicago", "ohare"])
        assert score > 0.85
        assert field == "name"

    def test_city_name_substring(self) -> None:
        """Query matches city (dots->spaces) but not display_name (lines 276-277).

        The city name (lowered, dots/dashes to spaces) is 'chicago ohare intl ap'.
        The display_name is 'Chicago Ohare Intl AP, IL, USA' -> lowered.
        Since city is always a prefix of display_name, signal 2 fires first.
        This signal is hard to reach independently, but we still test the path
        via a query that's a substring of city.
        """
        station = _fixture_stations()[0]
        score, field = _score_station(station, "ohare intl", ["ohare", "intl"])
        # Found after the name's first word, so it scores in the non-leading band.
        assert 0.7 < score < 0.75
        assert field == "name"

    def test_all_tokens_prefix_match(self) -> None:
        """All query tokens are prefixes of name tokens (lines 282-283).

        Station: New.York.J.F.Kennedy.Intl.AP -> name_lower = "new york j f kennedy intl ap" (28 chars)
        tokens: ["new", "ken"] -> total token length = 6
        coverage = 6/28; "new" matches the name's first token, so score = 0.75 + 0.15 * (6/28)
        """
        station = _fixture_stations()[2]  # New.York.J.F.Kennedy.Intl.AP
        # Tokens: "new", "ken" — "new" prefixes "new", "ken" prefixes "kennedy"
        score, field = _score_station(station, "new ken", ["new", "ken"])
        assert score == pytest.approx(0.75 + 0.15 * 6 / 28)
        assert field == "name"

    def test_partial_token_overlap(self) -> None:
        """Only some tokens match (lines 286->293, 288-290).

        Station: New.York.J.F.Kennedy.Intl.AP
        tokens: ["new", "zzz"] -> "new" matches, "zzz" does not -> matching=1, ratio=1/2
        score = 0.3 * (1/2) = 0.15
        """
        station = _fixture_stations()[2]  # New.York.J.F.Kennedy.Intl.AP
        score, field = _score_station(station, "new zzz", ["new", "zzz"])
        assert score == pytest.approx(0.15)
        assert field == "name"

    def test_no_match(self) -> None:
        station = _fixture_stations()[0]
        score, field = _score_station(station, "zzzzz", ["zzzzz"])
        assert score == 0.0
        assert field == ""


# ---------------------------------------------------------------------------
# StationIndex
# ---------------------------------------------------------------------------


class TestStationIndex:
    def test_len(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        assert len(idx) == 5

    def test_stations_property(self) -> None:
        """Property returns a copy (line 431)."""
        idx = StationIndex.from_stations(_fixture_stations())
        stations = idx.stations
        assert len(stations) == 5
        stations.clear()
        assert len(idx) == 5

    def test_get_by_wmo(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        results = idx.get_by_wmo("725300")
        assert len(results) == 1
        assert results[0].city == "Chicago.Ohare.Intl.AP"

    def test_get_by_wmo_missing(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        assert idx.get_by_wmo("999999") == []


class TestSearch:
    def test_exact_wmo(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        results = idx.search("725300")
        assert len(results) >= 1
        assert results[0].station.wmo == "725300"
        assert results[0].score == 1.0
        assert results[0].match_field == "wmo"

    def test_name_substring(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        results = idx.search("ohare")
        assert len(results) >= 1
        assert results[0].station.city == "Chicago.Ohare.Intl.AP"
        # "ohare" follows "chicago" in the name, so it scores in the non-leading substring band.
        assert results[0].score > 0.7

    def test_multi_token(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        results = idx.search("chicago midway")
        assert len(results) >= 1
        assert results[0].station.wmo == "725340"

    def test_country_filter(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        results = idx.search("ap", country="GBR")
        assert all(r.station.country == "GBR" for r in results)

    def test_empty_query(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        assert idx.search("") == []

    def test_whitespace_only_query(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        assert idx.search("   ") == []

    def test_no_match(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        results = idx.search("zzzznonexistent")
        assert results == []

    def test_search_epw_filename(self) -> None:
        """search() should recognize EPW filenames and return score 1.0 (line 511->519)."""
        idx = StationIndex.from_stations(_fixture_stations())
        results = idx.search("USA_IL_Chicago.Ohare.Intl.AP.725300_TMYx.2009-2023")
        assert len(results) >= 1
        assert results[0].station.wmo == "725300"
        assert results[0].score == 1.0
        assert results[0].match_field == "filename"

    def test_search_epw_filename_with_extension(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        results = idx.search("USA_IL_Chicago.Ohare.Intl.AP.725300_TMYx.2009-2023.epw")
        assert len(results) >= 1
        assert results[0].score == 1.0

    def test_search_epw_filename_country_filter(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        results = idx.search("GBR_London.Heathrow.AP.037720_TMYx", country="GBR")
        assert len(results) >= 1
        assert results[0].station.country == "GBR"

    def test_search_epw_filename_wrong_country_filter(self) -> None:
        """EPW filename match filtered out by country -> empty (line 515)."""
        idx = StationIndex.from_stations(_fixture_stations())
        results = idx.search("USA_IL_Chicago.Ohare.Intl.AP.725300_TMYx.2009-2023", country="GBR")
        assert results == []

    def test_search_epw_filename_no_match_falls_through(self) -> None:
        """When EPW filename doesn't resolve, fall through to text search (line 511->519)."""
        idx = StationIndex.from_stations(_fixture_stations())
        results = idx.search("ZZZ_Fake.Station.999999_TMYx")
        assert len(results) == 0


class TestSearchTokenization:
    """Punctuation, diacritics and location qualifiers in queries (idfkit/idfkit#248)."""

    @staticmethod
    def _index(*extra: tuple[str, str, str, str]) -> StationIndex:
        base = _fixture_stations()[0]
        rows = [
            *extra,
            ("USA", "CO", "Boulder.Muni.AP", "724699"),
            ("USA", "CO", "Nederland-Univ.Colorado.Boulder.Mountain.Research.Stn", "720533"),
            ("USA", "MS", "Columbus-Golden.Triangle.Rgnl.AP", "723307"),
            ("AGO", "ZAI", "Mbanza.Congo", "661600"),
            ("BEN", "LI", "Cotonou-Cadjehoun.AP", "653440"),
            ("CAN", "QC", "Montreal-Trudeau.Intl.AP", "716270"),
            ("CHE", "ZH", "Zürich.AP", "066700"),
        ]
        return StationIndex.from_stations([
            replace(base, country=country, state=state, city=city, wmo=wmo) for country, state, city, wmo in rows
        ])

    def test_comma_separated_city_and_state(self) -> None:
        results = self._index().search("Boulder, CO")
        assert results[0].station.city == "Boulder.Muni.AP"
        assert results[0].score >= 0.6

    def test_semicolon_and_no_separator_agree_with_comma(self) -> None:
        idx = self._index()
        expected = [(r.station.wmo, r.score) for r in idx.search("Boulder, CO")]
        assert [(r.station.wmo, r.score) for r in idx.search("Boulder;CO")] == expected
        assert [(r.station.wmo, r.score) for r in idx.search("Boulder CO")] == expected

    def test_short_token_does_not_prefix_match_unrelated_names(self) -> None:
        """'co' must not pull in Congo, Cotonou, or Columbus by prefix."""
        cities = {r.station.city for r in self._index().search("Golden, CO", limit=20)}
        assert "Mbanza.Congo" not in cities
        assert "Cotonou-Cadjehoun.AP" not in cities
        # Golden Triangle still matches on "golden", but only partially: "co" is not its state.
        golden = [r for r in self._index().search("Golden, CO") if r.station.city.startswith("Columbus")]
        assert golden
        assert golden[0].score == pytest.approx(0.15)

    def test_short_token_matches_a_whole_name_token(self) -> None:
        station = _fixture_stations()[2]  # New.York.J.F.Kennedy.Intl.AP
        # Out of order, so neither substring signal fires: the token signal decides.
        score, field = _score_station(station, "kennedy j f", ["kennedy", "j", "f"])
        assert score >= 0.6
        assert field == "name"
        # "ke" is short and names no whole token, so it cannot prefix-match "kennedy".
        score, _ = _score_station(station, "york ke", ["york", "ke"])
        assert score == pytest.approx(0.15)

    def test_accented_query_matches_unaccented_name(self) -> None:
        results = self._index().search("Montréal")
        assert results
        assert results[0].station.city == "Montreal-Trudeau.Intl.AP"
        assert results[0].score > 0.85

    def test_unaccented_query_matches_accented_name(self) -> None:
        results = self._index().search("zurich")
        assert results
        assert results[0].station.city == "Zürich.AP"

    def test_letters_without_combining_marks_are_folded(self) -> None:
        base = _fixture_stations()[0]
        idx = StationIndex.from_stations([replace(base, country="NOR", state="TR", city="Tromso", wmo="010250")])
        results = idx.search("Tromsø")
        assert results
        assert results[0].station.city == "Tromso"

    def test_dots_and_hyphens_split_like_station_names(self) -> None:
        base = _fixture_stations()[0]
        idx = StationIndex.from_stations([
            replace(base, country="USA", state="MO", city="St.Louis-Lambert.Intl.AP", wmo="724340"),
            replace(base, country="SEN", state="SL", city="Saint.Louis.AP", wmo="616000"),
            replace(base, country="USA", state="NC", city="Winston-Salem-Smith.Reynolds.AP", wmo="723193"),
        ])
        assert idx.search("St. Louis, MO")[0].station.wmo == "724340"
        assert idx.search("St. Louis, MO")[0].score >= 0.6
        assert idx.search("Winston-Salem, NC")[0].station.wmo == "723193"

    def test_qualifier_counts_toward_a_partial_match(self) -> None:
        idx = self._index()
        boulder = next(r for r in idx.search("Boulder Denver, CO") if r.station.city == "Boulder.Muni.AP")
        # "boulder" and the qualifier "co" match; "denver" does not.
        assert boulder.score == pytest.approx(0.2)


def _station(base: WeatherStation, country: str, state: str, city: str, wmo: str) -> WeatherStation:
    """*base* moved to another station, with a URL of its own so search keeps it apart."""
    url = f"https://climate.onebuilding.org/{country}_{state}_{city}.{wmo}_TMYx.zip"
    return replace(base, country=country, state=state, city=city, wmo=wmo, url=url)


class TestSearchLeadingMatch:
    """A name that starts with the query outranks one that contains it later on."""

    @staticmethod
    def _index(*extra: tuple[str, str, str, str]) -> StationIndex:
        base = _fixture_stations()[0]
        rows = [
            *extra,
            ("ZAF", "EC", "East.London.AP", "688580"),
            ("RUS", "MAG", "Jack.London.Lake", "251290"),
            ("GBR", "NIR", "Derry.Londonderry.AP", "039800"),
            ("GBR", "ENG", "London.City.AP", "037683"),
            ("GBR", "ENG", "London-Gatwick.AP", "037760"),
            ("GBR", "ENG", "London-Heathrow.Intl.AP", "037720"),
            ("CAN", "ON", "London.Intl.AP.CS", "715234"),
        ]
        return StationIndex.from_stations([
            _station(base, country, state, city, wmo) for country, state, city, wmo in rows
        ])

    def test_leading_substring_outranks_later_substring(self) -> None:
        results = self._index().search("london")
        leading = [r.station.city.startswith("London") for r in results]
        # Every London-first name ranks above East London and Jack London Lake.
        assert leading == sorted(leading, reverse=True)
        assert results[0].station.city == "London.City.AP"
        assert {r.station.city for r in results[-3:]} == {
            "East.London.AP",
            "Jack.London.Lake",
            "Derry.Londonderry.AP",
        }

    def test_leading_scores_stay_below_exact_wmo(self) -> None:
        idx = self._index()
        assert all(r.score < 1.0 for r in idx.search("london"))
        wmo = idx.search("037720")
        assert wmo[0].score == 1.0
        assert wmo[0].match_field == "wmo"

    def test_exact_name_ranks_first_among_leading_matches(self) -> None:
        base = _fixture_stations()[0]
        idx = StationIndex.from_stations([
            _station(base, "USA", "CA", "San.Francisco.Intl.AP", "724940"),
            _station(base, "PHL", "CNV", "San.Francisco", "984420"),
            _station(base, "USA", "CA", "Fairfield-San.Francisco.Bay.Reserve", "745160"),
        ])
        assert [r.station.wmo for r in idx.search("san francisco")] == ["984420", "724940", "745160"]

    def test_country_qualifier_keeps_leading_preference(self) -> None:
        results = self._index().search("London, GBR")
        cities = [r.station.city for r in results if r.score >= 0.6]
        # Only British stations match in full; Derry Londonderry contains the token later on,
        # so it trails every London-first station.
        assert cities == ["London.City.AP", "London-Gatwick.AP", "London-Heathrow.Intl.AP", "Derry.Londonderry.AP"]

    def test_state_qualifier_ranks_leading_tokens_above_later_substring(self) -> None:
        """A display name containing the whole qualified query later on still trails leading names.

        'greater london, eng, gbr' contains "london, eng" as a substring, while the London-first
        stations only match it token by token.
        """
        results = self._index(("GBR", "ENG", "Greater.London", "999999")).search("London, ENG")
        cities = [r.station.city for r in results if r.score >= 0.6]
        assert cities[:3] == ["London.City.AP", "London-Gatwick.AP", "London-Heathrow.Intl.AP"]
        assert "Greater.London" in cities[3:]

    def test_country_argument_filters_leading_matches(self) -> None:
        results = self._index().search("London", country="GBR")
        assert all(r.station.country == "GBR" for r in results)
        assert results[0].station.city == "London.City.AP"
        assert results[-1].station.city == "Derry.Londonderry.AP"


class TestGetByFilename:
    def test_exact_filename_stem(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        results = idx.get_by_filename("USA_IL_Chicago.Ohare.Intl.AP.725300_TMYx.2009-2023")
        assert len(results) == 1
        assert results[0].wmo == "725300"

    def test_filename_with_zip_extension(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        results = idx.get_by_filename("USA_IL_Chicago.Ohare.Intl.AP.725300_TMYx.2009-2023.zip")
        assert len(results) == 1

    def test_filename_with_epw_extension(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        results = idx.get_by_filename("USA_IL_Chicago.Ohare.Intl.AP.725300_TMYx.2009-2023.epw")
        assert len(results) == 1

    def test_case_insensitive(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        results = idx.get_by_filename("usa_il_chicago.ohare.intl.ap.725300_tmyx.2009-2023")
        assert len(results) == 1

    def test_non_us_station(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        results = idx.get_by_filename("GBR_London.Heathrow.AP.037720_TMYx")
        assert len(results) == 1
        assert results[0].country == "GBR"

    def test_non_us_station_france(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        results = idx.get_by_filename("FRA_Paris.Orly.AP.071490_TMYx")
        assert len(results) == 1
        assert results[0].country == "FRA"

    def test_wmo_fallback(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        results = idx.get_by_filename("USA_IL_Chicago.Ohare.Intl.AP.725300_TMYx.2007-2021")
        assert len(results) == 1
        assert results[0].wmo == "725300"

    def test_no_match_returns_empty(self) -> None:
        """Neither exact filename nor WMO extraction yields results (line 478)."""
        idx = StationIndex.from_stations(_fixture_stations())
        assert idx.get_by_filename("ZZZ_Nonexistent.Station.999999_TMYx") == []

    def test_no_wmo_no_exact_returns_empty(self) -> None:
        """Filename without extractable WMO and no exact match -> empty (line 478)."""
        idx = StationIndex.from_stations(_fixture_stations())
        assert idx.get_by_filename("no_match_here") == []


def _ohare_variants() -> list[WeatherStation]:
    """O'Hare's datasets as the index lists them: oldest range first, then the undated one."""
    base = _fixture_stations()[0]
    stem = base.url.removesuffix("_TMYx.2009-2023.zip")
    return [
        replace(base, source="Custom-725300", url=f"{stem}_TMYx.2004-2018.zip", latitude=41.99),
        replace(base, source="SRC-TMYx", url=f"{stem}_TMYx.2009-2023.zip"),
        replace(base, source="SRC-TMYx", url=f"{stem}_TMYx.2011-2025.zip"),
        replace(base, source="SRC-TMYx", url=f"{stem}_TMYx.zip"),
    ]


class TestDatasetVariants:
    def _index(self) -> StationIndex:
        return StationIndex.from_stations([*_ohare_variants(), *_fixture_stations()[1:]])

    def test_search_returns_one_hit_per_station_newest_first(self) -> None:
        results = self._index().search("ohare")
        assert [r.station.city for r in results].count("Chicago.Ohare.Intl.AP") == 1
        top = results[0]
        assert top.station.dataset_variant == "TMYx.2011-2025"
        assert [v.dataset_variant for v in top.variants] == [
            "TMYx.2011-2025",
            "TMYx.2009-2023",
            "TMYx.2004-2018",
            "TMYx",
        ]
        assert top.variants[0] is top.station

    def test_variants_do_not_use_up_the_limit(self) -> None:
        results = self._index().search("chicago", limit=2)
        assert {r.station.wmo for r in results} == {"725300", "725340"}

    def test_nearest_returns_one_hit_per_station_newest_first(self) -> None:
        results = self._index().nearest(41.98, -87.92, limit=2)
        assert [r.station.wmo for r in results] == ["725300", "725340"]
        assert results[0].station.dataset_variant == "TMYx.2011-2025"
        assert len(results[0].variants) == 4

    def test_exact_filename_still_returns_that_dataset(self) -> None:
        results = self._index().search("USA_IL_Chicago.Ohare.Intl.AP.725300_TMYx.2004-2018")
        assert [r.station.dataset_variant for r in results] == ["TMYx.2004-2018"]
        assert results[0].variants == (results[0].station,)

    def test_dataset_years_and_station_key(self) -> None:
        old, _, _, plain = _ohare_variants()
        assert old.dataset_years == (2004, 2018)
        assert plain.dataset_years is None
        assert old.station_key == plain.station_key == "USA_IL_Chicago.Ohare.Intl.AP.725300"

    def test_nearest_measures_each_dataset_at_its_own_coordinates(self) -> None:
        # As in the real index: the newer datasets of a station sit at 0.0, 0.0.
        base, *_ = _ohare_variants()
        moved = [
            base,
            *(replace(v, latitude=0.0, longitude=0.0) for v in _ohare_variants()[1:]),
        ]
        idx = StationIndex.from_stations([*moved, *_fixture_stations()[1:]])
        near = idx.nearest(base.latitude, base.longitude, limit=1, max_distance_km=1)
        assert len(near) == 1
        assert near[0].station is base
        assert near[0].variants == (base,)
        assert near[0].distance_km == pytest.approx(0.0, abs=1e-6)

        # Without a distance cap the far datasets form a result of their own, at their real distance.
        everything = idx.nearest(base.latitude, base.longitude, limit=10)
        ohare = [r for r in everything if r.station.station_key == base.station_key]
        assert [r.station.dataset_variant for r in ohare] == ["TMYx.2004-2018", "TMYx.2011-2025"]
        assert ohare[1].distance_km > 4000
        assert [r.distance_km for r in everything] == sorted(r.distance_km for r in everything)

    def test_nearest_reports_the_newest_datasets_own_distance(self) -> None:
        # The newest dataset sits 2 km from the oldest: one result, the newest's distance.
        variants = _ohare_variants()
        variants[2] = replace(variants[2], latitude=variants[1].latitude + 0.018)
        idx = StationIndex.from_stations([*variants, *_fixture_stations()[1:]])
        top = idx.nearest(variants[1].latitude, variants[1].longitude, limit=1)[0]
        assert top.station.dataset_variant == "TMYx.2011-2025"
        assert len(top.variants) == 4
        assert top.distance_km == pytest.approx(2.0, abs=0.1)

    def test_results_built_without_variants_list_their_station(self) -> None:
        station = _fixture_stations()[0]
        assert SpatialResult(station=station, distance_km=1.0).variants == (station,)
        assert SearchResult(station=station, score=1.0, match_field="name").variants == (station,)


class TestNearest:
    def test_nearest_to_chicago(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        results = idx.nearest(41.88, -87.63, limit=3)
        assert len(results) == 3
        assert results[0].station.wmo == "725340"
        assert results[1].station.wmo == "725300"
        assert results[0].distance_km < 30.0

    def test_max_distance_filter(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        results = idx.nearest(41.88, -87.63, max_distance_km=50.0)
        assert all(r.station.state == "IL" for r in results)

    def test_country_filter(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        results = idx.nearest(51.50, -0.10, country="GBR", limit=10)
        assert all(r.station.country == "GBR" for r in results)

    def test_results_sorted_by_distance(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        results = idx.nearest(45.0, -75.0, limit=5)
        distances = [r.distance_km for r in results]
        assert distances == sorted(distances)

    def test_max_distance_excludes_all(self) -> None:
        """Very small max_distance excludes everything (line 580)."""
        idx = StationIndex.from_stations(_fixture_stations())
        results = idx.nearest(0.0, 0.0, max_distance_km=1.0)
        assert results == []

    def test_max_distance_haversine_exceeds(self) -> None:
        """Station passes bounding-box but fails haversine check (line 580).

        A station at (0.35, 0.35) from origin (0, 0) is ~55 km away by
        haversine, but falls well inside the bounding box for max_distance=50 km
        (which extends ~1.45 degrees in each direction). This exercises the
        haversine > max_distance branch on line 580.
        """
        corner_station = WeatherStation(
            country="TST",
            state="",
            city="Corner",
            wmo="000099",
            source="",
            latitude=0.35,
            longitude=0.35,
            timezone=0.0,
            elevation=0.0,
            url="",
            ashrae_climate_zone="0A - Extremely Hot - Humid",
            heating_design_db_c=15.0,
            cooling_design_db_c=35.0,
            hdd18=0,
            cdd10=5000,
        )
        idx = StationIndex.from_stations([corner_station])
        results = idx.nearest(0.0, 0.0, max_distance_km=50.0)
        assert results == []  # ~55 km > 50 km limit

    @staticmethod
    def _station_at(wmo: str, latitude: float, longitude: float) -> WeatherStation:
        return WeatherStation(
            country="TST",
            state="",
            city=f"City{wmo}",
            wmo=wmo,
            source="",
            latitude=latitude,
            longitude=longitude,
            timezone=12.0,
            elevation=0.0,
            url="",
            ashrae_climate_zone="1A",
            heating_design_db_c=18.0,
            cooling_design_db_c=32.0,
            hdd18=0,
            cdd10=5000,
        )

    @pytest.mark.parametrize("query_longitude", [179.99, -179.99])
    def test_max_distance_finds_stations_across_the_antimeridian(self, query_longitude: float) -> None:
        idx = StationIndex.from_stations([
            self._station_at("911111", -16.8, 179.95),
            self._station_at("922222", -16.8, -179.95),
            self._station_at("933333", -16.8, 175.0),
        ])
        results = idx.nearest(-16.8, query_longitude, limit=3, max_distance_km=100.0)
        assert sorted(r.station.wmo for r in results) == ["911111", "922222"]

    def test_max_distance_near_the_pole_spans_every_longitude(self) -> None:
        """At 89.8° N, 50 km reaches across the pole to the opposite meridian."""
        idx = StationIndex.from_stations([self._station_at("944444", 89.9, -170.0)])
        results = idx.nearest(89.8, 10.0, max_distance_km=50.0)
        assert [r.station.wmo for r in results] == ["944444"]


class TestFilter:
    def test_filter_by_country(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        results = idx.filter(country="USA")
        assert len(results) == 3
        assert all(s.country == "USA" for s in results)

    def test_filter_by_state(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        results = idx.filter(state="IL")
        assert len(results) == 2

    def test_filter_combined(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        results = idx.filter(country="USA", state="NY")
        assert len(results) == 1
        assert results[0].wmo == "744860"

    def test_filter_by_wmo_region(self) -> None:
        """Filter by WMO region number in URL (lines 607-609)."""
        idx = StationIndex.from_stations(_fixture_stations())
        results = idx.filter(wmo_region=4)
        assert len(results) == 3  # USA stations have WMO_Region_4 in URL
        results_eu = idx.filter(wmo_region=6)
        assert len(results_eu) == 2  # GBR + FRA have WMO_Region_6

    def test_filter_by_wmo_region_no_match(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        results = idx.filter(wmo_region=7)
        assert results == []

    def test_countries(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        assert idx.countries == ["FRA", "GBR", "USA"]


# ---------------------------------------------------------------------------
# Compressed index (bundled / cache) tests
# ---------------------------------------------------------------------------


class TestCompressedIndex:
    def test_save_and_load_round_trip(self, tmp_path: Path) -> None:
        stations = _fixture_stations()
        last_modified = {"file_a.kml": "Wed, 15 Jan 2026 10:30:00 GMT"}
        dest = tmp_path / "stations.json.gz"

        _save_compressed_index(stations, last_modified, dest)
        loaded_stations, loaded_lm, built_at = _load_compressed_index(dest)

        assert len(loaded_stations) == len(stations)
        assert loaded_stations[0] == stations[0]
        # New climate fields and the alternate-WMO override survive the round-trip.
        assert loaded_stations[0].ashrae_climate_zone == "5A - Cool - Humid"
        assert loaded_stations[0].heating_design_db_c == -17.4
        assert loaded_stations[1].design_conditions_source_wmo == "725300"
        assert loaded_stations[2].design_conditions_source_wmo is None
        assert loaded_lm == last_modified
        assert built_at

    def test_empty_index(self, tmp_path: Path) -> None:
        dest = tmp_path / "empty.json.gz"
        _save_compressed_index([], {}, dest)
        stations, lm, _ = _load_compressed_index(dest)
        assert stations == []
        assert lm == {}

    def test_load_missing_metadata(self, tmp_path: Path) -> None:
        """Load a file with no last_modified or built_at keys."""
        data: dict[str, Any] = {"stations": [_fixture_stations()[0].to_dict()]}
        dest = tmp_path / "minimal.json.gz"
        with gzip.open(dest, "wt", encoding="utf-8") as f:
            json.dump(data, f)
        stations, lm, built_at = _load_compressed_index(dest)
        assert len(stations) == 1
        assert lm == {}
        assert built_at == ""


class TestLoadBundled:
    def test_load_from_bundled(self) -> None:
        idx = StationIndex.load(cache_dir=Path("/nonexistent/cache/dir"))
        assert len(idx) > 0

    def test_load_from_cache_takes_priority(self, tmp_path: Path) -> None:
        stations = _fixture_stations()[:2]
        last_modified = {"test.kml": "Mon, 01 Jan 2026 00:00:00 GMT"}
        dest = tmp_path / "stations.json.gz"
        _save_compressed_index(stations, last_modified, dest)

        idx = StationIndex.load(cache_dir=tmp_path)
        assert len(idx) == 2

    def test_load_missing_raises(self, tmp_path: Path) -> None:
        with (
            patch("idfkit.weather.index._BUNDLED_INDEX", tmp_path / "nope.json.gz"),
            pytest.raises(FileNotFoundError, match="No station index found"),
        ):
            StationIndex.load(cache_dir=tmp_path)

    def test_stale_cache_falls_back_to_bundled(self, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
        """A cache from before a schema migration is quarantined and the bundled index is used.

        Reproduces the 0.10.0 regression: PR #136 added climate fields to
        WeatherStation; users with a cache from a previous idfkit version
        hit a KeyError because StationIndex.load chose the stale cache
        over the bundled file.
        """
        # Write a "stale" cache mimicking the pre-KML-migration shape: each
        # station dict is missing every field added in PR #136.
        stale_station = {
            "country": "USA",
            "state": "IL",
            "city": "Chicago",
            "wmo": "725300",
            "source": "TMYx.2009-2023",
            "latitude": 41.99,
            "longitude": -87.91,
            "timezone": -6.0,
            "elevation": 201.0,
            "url": "https://example.com/chicago.zip",
        }
        stale_path = tmp_path / _CACHED_INDEX
        with gzip.open(stale_path, "wt", encoding="utf-8") as f:
            json.dump({"stations": [stale_station], "last_modified": {}, "built_at": "2026-04-01"}, f)

        with caplog.at_level(logging.WARNING, logger="idfkit.weather.index"):
            idx = StationIndex.load(cache_dir=tmp_path)

        # Falls back to the bundled index (more than just our one fake station).
        assert len(idx) > 1
        # Stale cache is quarantined, original path is gone.
        assert not stale_path.exists()
        assert (tmp_path / (_CACHED_INDEX + ".stale")).is_file()
        # User-visible warning explains what happened.
        assert any("could not be loaded" in r.message for r in caplog.records)

    def test_a_truncated_cache_falls_back_instead_of_raising(self, tmp_path: Path) -> None:
        # A gzip cut short (a refresh killed mid-write, or read while being written by an older
        # idfkit) raised EOFError out of load(), which caught only the decoded-content errors.
        stations = _fixture_stations()[:2]
        dest = tmp_path / _CACHED_INDEX
        _save_compressed_index(stations, {}, dest)
        dest.write_bytes(dest.read_bytes()[:40])

        idx = StationIndex.load(cache_dir=tmp_path)

        assert len(idx) > 2  # the bundled index

    def test_the_index_is_published_in_one_rename(self, tmp_path: Path) -> None:
        stations = _fixture_stations()[:2]
        dest = tmp_path / _CACHED_INDEX
        with patch("idfkit.weather.index.write_bytes_atomically") as publish:
            _save_compressed_index(stations, {}, dest)
        publish.assert_called_once()
        assert publish.call_args.args[0] == dest


class TestCheckForUpdates:
    def test_stale_returns_true(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        idx._last_modified = {  # pyright: ignore[reportPrivateUsage]
            "Region1_Africa_TMYx_EPW_Processing_locations.kml": "Wed, 01 Jan 2020 00:00:00 GMT",
        }
        with patch(
            "idfkit.weather.index._head_last_modified",
            return_value="Wed, 15 Jan 2026 10:30:00 GMT",
        ):
            assert idx.check_for_updates() is True

    def test_fresh_returns_false(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        same_date = "Wed, 15 Jan 2026 10:30:00 GMT"
        idx._last_modified = {  # pyright: ignore[reportPrivateUsage]
            "Region1_Africa_TMYx_EPW_Processing_locations.kml": same_date,
        }
        with patch("idfkit.weather.index._head_last_modified", return_value=same_date):
            assert idx.check_for_updates() is False

    def test_offline_returns_false(self) -> None:
        idx = StationIndex.from_stations(_fixture_stations())
        idx._last_modified = {  # pyright: ignore[reportPrivateUsage]
            "Region1_Africa_TMYx_EPW_Processing_locations.kml": "Wed, 01 Jan 2020 00:00:00 GMT",
        }
        with patch("idfkit.weather.index._head_last_modified", return_value=None):
            assert idx.check_for_updates() is False

    def test_no_metadata_returns_false(self) -> None:
        """Empty _last_modified -> returns False immediately (line 393->395)."""
        idx = StationIndex.from_stations(_fixture_stations())
        assert idx.check_for_updates() is False


class TestMaybeCheckForUpdates:
    """Tests for the throttled freshness nudge in `StationIndex.load()`."""

    @staticmethod
    def _build_cache(tmp_path: Path, last_modified: dict[str, str] | None = None) -> Path:
        stations = _fixture_stations()[:1]
        lm = (
            last_modified
            if last_modified is not None
            else {"Region1_Africa_TMYx_EPW_Processing_locations.kml": "Wed, 01 Jan 2020 00:00:00 GMT"}
        )
        dest = tmp_path / "stations.json.gz"
        _save_compressed_index(stations, lm, dest)
        return dest

    def test_env_var_silences_check(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        self._build_cache(tmp_path)
        monkeypatch.setenv("IDFKIT_NO_WEATHER_UPDATE_CHECK", "1")

        with (
            patch("idfkit.weather.index._head_last_modified") as head,
            caplog.at_level("WARNING", logger="idfkit.weather.index"),
        ):
            StationIndex.load(cache_dir=tmp_path)
            head.assert_not_called()
        assert not (tmp_path / "last_update_check").exists()
        assert "out of date" not in caplog.text

    def test_logs_warning_when_stale(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        self._build_cache(tmp_path)
        monkeypatch.delenv("IDFKIT_NO_WEATHER_UPDATE_CHECK", raising=False)

        with (
            patch(
                "idfkit.weather.index._head_last_modified",
                return_value="Wed, 15 Jan 2026 10:30:00 GMT",
            ),
            caplog.at_level("WARNING", logger="idfkit.weather.index"),
        ):
            StationIndex.load(cache_dir=tmp_path)

        assert "out of date" in caplog.text
        assert "IDFKIT_NO_WEATHER_UPDATE_CHECK" in caplog.text
        assert (tmp_path / "last_update_check").exists()

    def test_no_log_when_fresh(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        same = "Wed, 01 Jan 2020 00:00:00 GMT"
        self._build_cache(tmp_path, last_modified={"Region1_Africa_TMYx_EPW_Processing_locations.kml": same})
        monkeypatch.delenv("IDFKIT_NO_WEATHER_UPDATE_CHECK", raising=False)

        with (
            patch("idfkit.weather.index._head_last_modified", return_value=same),
            caplog.at_level("WARNING", logger="idfkit.weather.index"),
        ):
            StationIndex.load(cache_dir=tmp_path)

        assert "out of date" not in caplog.text
        assert (tmp_path / "last_update_check").exists()

    def test_throttle_skips_within_window(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self._build_cache(tmp_path)
        monkeypatch.delenv("IDFKIT_NO_WEATHER_UPDATE_CHECK", raising=False)
        (tmp_path / "last_update_check").touch()

        with patch("idfkit.weather.index._head_last_modified") as head:
            StationIndex.load(cache_dir=tmp_path)
            head.assert_not_called()

    def test_throttle_runs_when_window_elapsed(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self._build_cache(tmp_path)
        monkeypatch.delenv("IDFKIT_NO_WEATHER_UPDATE_CHECK", raising=False)
        stamp = tmp_path / "last_update_check"
        stamp.touch()
        old = stamp.stat().st_mtime - (2 * 24 * 60 * 60)
        os.utime(stamp, (old, old))

        with patch("idfkit.weather.index._head_last_modified", return_value=None) as head:
            StationIndex.load(cache_dir=tmp_path)
            head.assert_called()

        assert stamp.stat().st_mtime > old

    def test_skipped_when_no_last_modified(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self._build_cache(tmp_path, last_modified={})
        monkeypatch.delenv("IDFKIT_NO_WEATHER_UPDATE_CHECK", raising=False)

        with patch("idfkit.weather.index._head_last_modified") as head:
            StationIndex.load(cache_dir=tmp_path)
            head.assert_not_called()
        assert not (tmp_path / "last_update_check").exists()

    def test_unwritable_cache_dir_silently_skipped(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self._build_cache(tmp_path)
        monkeypatch.delenv("IDFKIT_NO_WEATHER_UPDATE_CHECK", raising=False)

        with (
            patch("pathlib.Path.mkdir", side_effect=OSError("read-only")),
            patch("idfkit.weather.index._head_last_modified") as head,
        ):
            StationIndex.load(cache_dir=tmp_path)
            head.assert_not_called()


class TestRefresh:
    def test_refresh_saves_and_loads(self, tmp_path: Path) -> None:
        stations = _fixture_stations()

        def mock_ensure(filename: str, cache_dir: Path) -> tuple[Path, str | None]:
            return tmp_path / filename, "Wed, 15 Jan 2026 10:30:00 GMT"

        with (
            patch("idfkit.weather.index._ensure_index_file", side_effect=mock_ensure),
            patch("idfkit.weather.index._parse_kml", return_value=stations),
        ):
            idx = StationIndex.refresh(cache_dir=tmp_path)

        assert len(idx) == len(stations) * 10

        cached = tmp_path / "stations.json.gz"
        assert cached.is_file()

        idx2 = StationIndex.load(cache_dir=tmp_path)
        assert len(idx2) == len(idx)
