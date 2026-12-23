"""What idfkit exchanges with EnergyPlus is UTF-8, in both directions.

Measured on every release from 8.9.0 to 26.2.0: a latin-1 byte in an object name stops the run (from
9.2 the input processor refuses the name, before it the first output request that names the object
is refused), the same name in UTF-8 runs, and the output files then hold it in UTF-8.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from conftest import AsyncTextMigrator, InMemoryFileSystem, TextMigrator

from idfkit import load_epjson, load_idf, new_document, save_epjson, save_idf
from idfkit._idf_encoding import decode_engine_text
from idfkit.exceptions import EnergyPlusNotFoundError
from idfkit.migration import async_migrate, migrate
from idfkit.simulation import SimulationResult, find_energyplus, simulate
from idfkit.simulation._cancel import run_process
from idfkit.simulation.expand import _parse_expanded
from idfkit.simulation.parsers.csv import CSVResult
from idfkit.simulation.parsers.err import ErrorReport
from idfkit.simulation.parsers.eso import ESOResult
from idfkit.simulation.parsers.html import HTMLResult
from idfkit.simulation.parsers.rdd import parse_mdd_file, parse_rdd_file
from idfkit.writers import IDFWriter, save_engine_idf

NAMES = ["Zürich", "Łódź", "Büro 试验"]

ESO = """Program Version,EnergyPlus, Version 24.1.0, YMD=2026.01.01 00:00
1,5,Environment Title[],Latitude[deg],Longitude[deg],Time Zone[],Elevation[m]
2,8,Day of Simulation[],Month[],Day of Month[],DST Indicator[1=yes 0=no],Hour[],StartMinute[],EndMinute[],DayType
7,1,ZN {name},Zone Mean Air Temperature [C] !Hourly
End of Data Dictionary
1,DD {name},47.00,8.00,1.00,556.00
2,1,1,21,0,1,0.00,60.00,WinterDesignDay
7,20.0
End of Data
"""
CSV = "Date/Time,ZN {name}:Zone Mean Air Temperature [C](Hourly)\n 01/21  01:00:00,20.0\n"
ERR = '   ** Severe  ** Zone "ZN {name}" is wrong.\n'
HTML = (
    "<html><body><b>T</b><br><br>\n<table><tr><td></td><td>Area</td></tr><tr><td>ZN {name}</td><td>1</td></tr></table>"
)


class TestWrite:
    """A document with no non-ASCII source text is written as UTF-8."""

    @pytest.mark.parametrize("name", NAMES)
    def test_built_in_code(self, tmp_path: Path, name: str) -> None:
        doc = new_document()
        doc.add("Zone", name)

        save_idf(doc, tmp_path / "saved.idf")
        IDFWriter(doc).write_to_file(tmp_path / "written.idf")

        assert name in (tmp_path / "saved.idf").read_text(encoding="utf-8")
        assert name in (tmp_path / "written.idf").read_text(encoding="utf-8")
        assert [z.name for z in load_idf(tmp_path / "saved.idf")["Zone"]] == [name]

    def test_read_from_epjson(self, tmp_path: Path) -> None:
        doc = new_document()
        doc.add("Zone", "Łódź")
        save_epjson(doc, tmp_path / "in.epJSON")

        save_idf(load_epjson(tmp_path / "in.epJSON"), tmp_path / "out.idf")

        assert "Łódź" in (tmp_path / "out.idf").read_text(encoding="utf-8")

    @pytest.mark.parametrize("preserve_formatting", [False, True])
    def test_name_added_to_an_ascii_file(self, tmp_path: Path, preserve_formatting: bool) -> None:
        # ASCII is both encodings, so the file does not say latin-1.
        path = tmp_path / "in.idf"
        path.write_bytes(b"Version,24.1;\nZone,A;\n")
        doc = load_idf(path, preserve_formatting=preserve_formatting)
        doc.add("Zone", "Łódź")

        save_idf(doc, tmp_path / "out.idf")

        assert "Łódź" in (tmp_path / "out.idf").read_text(encoding="utf-8")

    @pytest.mark.parametrize("writer", ["save_idf", "IDFWriter"])
    def test_a_name_the_source_encoding_cannot_hold_leaves_the_file_alone(self, tmp_path: Path, writer: str) -> None:
        path = tmp_path / "in.idf"
        raw = "Version,24.1;\nZone,Zürich;\n".encode("latin-1")
        path.write_bytes(raw)
        doc = load_idf(path)
        doc.add("Zone", "Łódź")

        with pytest.raises(UnicodeEncodeError):
            save_idf(doc, path) if writer == "save_idf" else IDFWriter(doc).write_to_file(path)

        assert path.read_bytes() == raw

    @pytest.mark.parametrize("read_as", ["latin-1", "cp1252"])
    @pytest.mark.parametrize("write", ["save_idf", "save_engine_idf"])
    def test_a_byte_order_mark_read_as_text_is_not_written_as_text(
        self, tmp_path: Path, read_as: str, write: str
    ) -> None:
        # Naming latin-1 for the file leaves the mark in its text, as three characters. EnergyPlus
        # refuses those three characters in UTF-8 as an unknown object type.
        path = tmp_path / "in.idf"
        path.write_bytes(b"\xef\xbb\xbfVersion,24.1;\nZone,A;\n")
        doc = load_idf(path, encoding=read_as, preserve_formatting=True)
        out = tmp_path / "out.idf"

        save_idf(doc, out, encoding="utf-8") if write == "save_idf" else save_engine_idf(doc, out)

        assert out.read_bytes() == b"Version,24.1;\nZone,A;\n"
        save_idf(doc, out)
        assert out.read_bytes() == path.read_bytes()


class TestExpanded:
    def test_a_name_cut_in_a_character_garbles_no_other(self, tmp_path: Path) -> None:
        # ExpandObjects cuts a long name at 100 bytes, here in the middle of the last character.
        cut = ("Z" + "ü" * 50).encode()[:100]
        (tmp_path / "expanded.idf").write_bytes(b"Version,24.1;\nZone,B\xc3\xbcro;\nZone,\n  " + cut + b";\n")

        expanded = _parse_expanded(tmp_path, new_document(version=(24, 1, 0)))

        names = [z.name for z in expanded["Zone"]]
        assert len(names) == 2
        assert names[0] == "Büro"


class TestMigration:
    @pytest.mark.parametrize("source", ["utf-8", "utf-8-sig", "latin-1"])
    @pytest.mark.parametrize("is_async", [False, True])
    def test_names_reach_the_migrator_and_the_result_intact(self, tmp_path: Path, source: str, is_async: bool) -> None:
        path = tmp_path / "in.idf"
        path.write_text("Version,24.1;\nZone,Zürich;\n", encoding=source)
        model = load_idf(path, preserve_formatting=True)

        seen: list[str] = []

        def step(idf_text: str) -> str:
            seen.append(idf_text)
            return idf_text.replace("24.1", "24.2", 1)

        target = (24, 2, 0)
        if is_async:
            report = asyncio.run(async_migrate(model, target_version=target, migrator=AsyncTextMigrator(step)))
        else:
            report = migrate(model, target_version=target, migrator=TextMigrator(step))

        assert "Zürich" in seen[0]
        assert seen[0].startswith("Version")
        assert report.migrated_model is not None
        assert [z.name for z in report.migrated_model["Zone"]] == ["Zürich"]


class TestDecodeEngineText:
    def test_utf8(self) -> None:
        assert decode_engine_text("Zürich 试验".encode()) == "Zürich 试验"

    def test_latin1_from_an_earlier_run(self) -> None:
        assert decode_engine_text("Zürich\nBüro".encode("latin-1")) == "Zürich\nBüro"

    def test_one_bad_line_does_not_spoil_the_others(self) -> None:
        # A name cut in the middle of a character leaves one line that is not UTF-8.
        data = "ZN 试验\n".encode() + b"cut \xe8\xaf\n" + "Łódź".encode()
        first, cut, last = decode_engine_text(data).split("\n")
        assert (first, last) == ("ZN 试验", "Łódź")
        assert cut.startswith("cut ")

    def test_a_cut_name_garbles_no_other_on_its_line(self) -> None:
        # ReadVarsESO cuts a long name in the CSV header, which holds every name on one line.
        data = "Date/Time,WAND É:T [C](Hourly),Z".encode() + b"\xc3:T [C](Hourly),B\xc3\xbcro:T [C](Hourly)\n"
        assert decode_engine_text(data) == "Date/Time,WAND É:T [C](Hourly),ZÃ:T [C](Hourly),Büro:T [C](Hourly)\n"

    def test_newlines_are_read_as_text(self) -> None:
        assert decode_engine_text(b"a\r\nb\r\n") == "a\nb\n"


@pytest.mark.parametrize("encoding", ["utf-8", "latin-1"])
class TestReadOutputs:
    """Outputs hold the names in the encoding of the input that produced them: read either."""

    def _write(self, path: Path, template: str, encoding: str) -> Path:
        path.write_bytes(template.format(name="Zürich").encode(encoding))
        return path

    def test_eso(self, tmp_path: Path, encoding: str) -> None:
        eso = ESOResult.from_file(self._write(tmp_path / "eplusout.eso", ESO, encoding))
        assert eso.variables[0].key_value == "ZN Zürich"
        assert eso.environments[0].title == "DD Zürich"

    def test_csv(self, tmp_path: Path, encoding: str) -> None:
        result = CSVResult.from_file(self._write(tmp_path / "eplusout.csv", CSV, encoding))
        assert result.columns[0].key_value == "ZN Zürich"

    def test_err(self, tmp_path: Path, encoding: str) -> None:
        report = ErrorReport.from_file(self._write(tmp_path / "eplusout.err", ERR, encoding))
        assert report.severe[0].message == 'Zone "ZN Zürich" is wrong.'

    def test_html(self, tmp_path: Path, encoding: str) -> None:
        result = HTMLResult.from_file(self._write(tmp_path / "eplustbl.htm", HTML, encoding))
        assert result.tables[0].rows[0][0] == "ZN Zürich"

    def test_rdd_and_mdd(self, tmp_path: Path, encoding: str) -> None:
        rdd = self._write(tmp_path / "a.rdd", "Output:Variable,*,Trend {name},hourly; !- Zone Average [C]\n", encoding)
        mdd = self._write(tmp_path / "a.mdd", "Output:Meter,Meter {name},hourly; !- [J]\n", encoding)
        assert parse_rdd_file(rdd)[0].name == "Trend Zürich"
        assert parse_mdd_file(mdd)[0].name == "Meter Zürich"

    @pytest.mark.parametrize("is_async", [False, True])
    def test_from_a_file_system(self, encoding: str, is_async: bool) -> None:
        fs = InMemoryFileSystem()
        for name, template in (("eplusout.err", ERR), ("eplusout.csv", CSV), ("eplustbl.htm", HTML)):
            fs.write_bytes(f"run/{name}", template.format(name="Zürich").encode(encoding))
        result = SimulationResult(
            run_dir=Path("run"), success=True, exit_code=0, stdout="", stderr="", runtime_seconds=0.0, fs=fs
        )

        async def read() -> tuple[ErrorReport, CSVResult, HTMLResult]:
            return await result.async_errors(), await result.async_csv(), await result.async_html()

        errors, csv, html = asyncio.run(read()) if is_async else (result.errors, result.csv, result.html)

        assert "Zürich" in errors.severe[0].message
        assert csv.columns[0].key_value == "ZN Zürich"
        assert html.tables[0].rows[0][0] == "ZN Zürich"


def test_eso_from_string_holds_any_name() -> None:
    assert ESOResult.from_string(ESO.format(name="试验")).variables[0].key_value == "ZN 试验"


@pytest.mark.parametrize("data", ["Łódź".encode(), b"Z\xfcrich"], ids=["utf-8", "not-utf-8"])
def test_console_output_never_raises(tmp_path: Path, data: bytes) -> None:
    """EnergyPlus echoes names to its console, in UTF-8 whatever the locale's encoding is."""
    proc = run_process(
        [sys.executable, "-c", f"import sys; sys.stdout.buffer.write({data!r})"], cwd=tmp_path, timeout=30
    )
    assert proc.stdout == data.decode("utf-8", errors="replace")


@pytest.mark.integration
class TestRealRun:
    @pytest.mark.parametrize("how", ["code", "epjson", "ascii-then-renamed", "latin-1", "utf-8"])
    def test_non_ascii_names_simulate_and_read_back(self, tmp_path: Path, how: str) -> None:
        try:
            config = find_energyplus()
        except EnergyPlusNotFoundError:
            pytest.skip("EnergyPlus not installed")
        # Releases 8.9 and 9.0 refuse a name that *begins* with a non-ASCII letter, in any encoding.
        name = "Büro Zürich" if how == "latin-1" else "Büro 试验"

        doc: Any = load_idf(config.install_dir / "ExampleFiles" / "1ZoneUncontrolled.idf")
        doc["Zone"][0].name = name
        doc.add("Output:Variable", key_value=name, variable_name="Zone Mean Air Temperature")
        if how == "code":
            doc._source_encoding = None
        elif how == "epjson":
            save_epjson(doc, tmp_path / "in.epJSON")
            assert name in json.loads((tmp_path / "in.epJSON").read_text(encoding="utf-8"))["Zone"]
            doc = load_epjson(tmp_path / "in.epJSON")
        elif how in ("latin-1", "utf-8"):
            save_idf(doc, tmp_path / "in.idf", encoding=how)
            doc = load_idf(tmp_path / "in.idf")

        result = simulate(doc, None, energyplus=config, design_day=True, output_dir=tmp_path / "run", readvars=True)

        assert result.success, result.errors.summary()
        variable = "Zone Mean Air Temperature"
        assert result.eso.get_column(variable, name) is not None
        assert name.casefold() in {c.key_value.casefold() for c in result.csv.columns}
        assert result.sql.get_timeseries(variable, name, environment="all").values
        assert name.casefold() in {row[0].casefold() for t in result.html.tables for row in t.rows if row}
