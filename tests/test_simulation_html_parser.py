"""Tests for the EnergyPlus HTML tabular output parser."""

from __future__ import annotations

from pathlib import Path

import pytest

from idfkit.simulation.parsers.html import HTMLResult, HTMLTable

# ---------------------------------------------------------------------------
# Legacy synthetic fixture: report names and "For:" as bare bold text
# ---------------------------------------------------------------------------

_SAMPLE_HTML = """\
<html>
<body>
<b>Annual Building Utility Performance Summary</b>
<b>For: Entire Facility</b>
<b>Site and Source Energy</b>
<table>
  <tr><th>Resource</th><th>Total Energy</th><th>Energy Per Area</th></tr>
  <tr><td>Electricity</td><td>12.50</td><td>3.40</td></tr>
  <tr><td>Gas</td><td>8.30</td><td>2.20</td></tr>
</table>
<b>End Uses</b>
<table>
  <tr><th>End Use</th><th>Electricity</th><th>Gas</th></tr>
  <tr><td>Heating</td><td>0.0</td><td>8.30</td></tr>
  <tr><td>Cooling</td><td>5.20</td><td>0.0</td></tr>
</table>
<b>Envelope Summary</b>
<b>Opaque Components</b>
<table>
  <tr><th>Component</th><th>U-Factor</th></tr>
  <tr><td>Wall 1</td><td>0.35</td></tr>
</table>
</body>
</html>
"""

# Minimal HTML with no tables
_EMPTY_HTML = "<html><body><p>No tables here.</p></body></html>"


@pytest.fixture()
def parsed() -> HTMLResult:
    return HTMLResult.from_string(_SAMPLE_HTML)


# ---------------------------------------------------------------------------
# from_string / from_file
# ---------------------------------------------------------------------------


class TestHTMLResultFromString:
    def test_table_count(self, parsed: HTMLResult) -> None:
        assert len(parsed) == 3

    def test_table_titles(self, parsed: HTMLResult) -> None:
        titles = [t.title for t in parsed.tables]
        assert "Site and Source Energy" in titles
        assert "End Uses" in titles
        assert "Opaque Components" in titles

    def test_report_name_populated(self, parsed: HTMLResult) -> None:
        """Tables inside a report block should carry the report name."""
        # The first table follows "Annual Building Utility Performance Summary"
        assert parsed.tables[0].report_name == "Annual Building Utility Performance Summary"

    def test_for_string_populated(self, parsed: HTMLResult) -> None:
        """for_string should be extracted from 'For:' bold text."""
        assert parsed.tables[0].for_string == "Entire Facility"

    def test_header_row(self, parsed: HTMLResult) -> None:
        site_table = parsed.tables[0]
        assert site_table.header == ["Resource", "Total Energy", "Energy Per Area"]

    def test_data_rows(self, parsed: HTMLResult) -> None:
        site_table = parsed.tables[0]
        assert len(site_table.rows) == 2
        assert site_table.rows[0] == ["Electricity", "12.50", "3.40"]

    def test_empty_html(self) -> None:
        result = HTMLResult.from_string(_EMPTY_HTML)
        assert len(result) == 0


class TestHTMLResultFromFile:
    def test_from_file(self, tmp_path: Path) -> None:
        html_file = tmp_path / "report.html"
        html_file.write_text(_SAMPLE_HTML, encoding="latin-1")
        result = HTMLResult.from_file(html_file)
        assert len(result) == 3


# ---------------------------------------------------------------------------
# __len__, __getitem__, __iter__
# ---------------------------------------------------------------------------


class TestHTMLResultProtocol:
    def test_len(self, parsed: HTMLResult) -> None:
        assert len(parsed) == 3

    def test_getitem(self, parsed: HTMLResult) -> None:
        first = parsed[0]
        assert isinstance(first, HTMLTable)
        assert first.title == "Site and Source Energy"

    def test_iter(self, parsed: HTMLResult) -> None:
        tables = list(parsed)
        assert len(tables) == 3
        assert all(isinstance(t, HTMLTable) for t in tables)


# ---------------------------------------------------------------------------
# titletable
# ---------------------------------------------------------------------------


class TestTitletable:
    def test_returns_pairs(self, parsed: HTMLResult) -> None:
        pairs = parsed.titletable()
        assert len(pairs) == 3
        for title, rows in pairs:
            assert isinstance(title, str)
            assert isinstance(rows, list)

    def test_header_included_as_first_row(self, parsed: HTMLResult) -> None:
        pairs = parsed.titletable()
        title, rows = pairs[0]
        assert title == "Site and Source Energy"
        # First row is the header
        assert rows[0] == ["Resource", "Total Energy", "Energy Per Area"]
        # Subsequent rows are data
        assert rows[1] == ["Electricity", "12.50", "3.40"]

    def test_table_without_th_row(self) -> None:
        """A table with no <th> row keeps its first row first, as its header."""
        html = (
            "<html><body><b>No TH Table</b><table>"
            "<tr><td>A</td><td>B</td></tr><tr><td>1</td><td>2</td></tr>"
            "</table></body></html>"
        )
        result = HTMLResult.from_string(html)
        pairs = result.titletable()
        assert len(pairs) == 1
        title, rows = pairs[0]
        assert title == "No TH Table"
        assert rows == [["A", "B"], ["1", "2"]]


# ---------------------------------------------------------------------------
# tablebyname
# ---------------------------------------------------------------------------


class TestTableByName:
    def test_finds_by_partial_name(self, parsed: HTMLResult) -> None:
        table = parsed.tablebyname("Site and Source")
        assert table is not None
        assert table.title == "Site and Source Energy"

    def test_case_insensitive(self, parsed: HTMLResult) -> None:
        table = parsed.tablebyname("site and source energy")
        assert table is not None

    def test_returns_none_when_not_found(self, parsed: HTMLResult) -> None:
        table = parsed.tablebyname("Nonexistent Table Name")
        assert table is None


# ---------------------------------------------------------------------------
# tablebyindex
# ---------------------------------------------------------------------------


class TestTableByIndex:
    def test_valid_index(self, parsed: HTMLResult) -> None:
        table = parsed.tablebyindex(0)
        assert table is not None
        assert table.title == "Site and Source Energy"

    def test_last_index(self, parsed: HTMLResult) -> None:
        table = parsed.tablebyindex(2)
        assert table is not None
        assert table.title == "Opaque Components"

    def test_out_of_range_returns_none(self, parsed: HTMLResult) -> None:
        table = parsed.tablebyindex(99)
        assert table is None

    def test_negative_index_returns_none(self, parsed: HTMLResult) -> None:
        table = parsed.tablebyindex(-1)
        assert table is None


# ---------------------------------------------------------------------------
# tablesbyreport
# ---------------------------------------------------------------------------


class TestTablesByReport:
    def test_finds_by_report_name(self, parsed: HTMLResult) -> None:
        tables = parsed.tablesbyreport("Annual Building Utility Performance Summary")
        assert len(tables) == 2

    def test_case_insensitive(self, parsed: HTMLResult) -> None:
        tables = parsed.tablesbyreport("annual building")
        assert len(tables) == 2

    def test_no_match_returns_empty(self, parsed: HTMLResult) -> None:
        tables = parsed.tablesbyreport("Nonexistent Report")
        assert tables == []


# ---------------------------------------------------------------------------
# HTMLTable.to_dict
# ---------------------------------------------------------------------------


class TestHTMLTableToDict:
    def test_to_dict(self, parsed: HTMLResult) -> None:
        site_table = parsed.tables[0]
        d = site_table.to_dict()
        assert "Electricity" in d
        assert d["Electricity"]["Total Energy"] == "12.50"
        assert d["Electricity"]["Energy Per Area"] == "3.40"

    def test_to_dict_empty_rows(self) -> None:
        table = HTMLTable(title="Empty", header=["H1", "H2"], rows=[])
        assert table.to_dict() == {}

    def test_to_dict_skips_empty_row_entries(self) -> None:
        """to_dict() skips rows that are empty lists."""
        table = HTMLTable(title="WithEmpty", header=["Key", "Val"], rows=[[], ["row1", "v1"]])
        d = table.to_dict()
        assert "row1" in d
        assert len(d) == 1

    def test_to_dict_row_shorter_than_header(self) -> None:
        """Rows shorter than the header should not include missing columns."""
        table = HTMLTable(title="Short", header=["A", "B", "C"], rows=[["Row1", "val"]])
        d = table.to_dict()
        assert "Row1" in d
        assert d["Row1"]["B"] == "val"
        # Column C is missing from this row
        assert "C" not in d["Row1"]


# ---------------------------------------------------------------------------
# Parser internals: _end_table and _end_row edge cases
# ---------------------------------------------------------------------------


class TestParserEdgeCases:
    def test_second_header_row_not_overwritten(self) -> None:
        """A table with multiple <th> rows should not overwrite the first header."""
        html = (
            "<html><body><b>Multi Header</b><table>"
            "<tr><th>Col1</th><th>Col2</th></tr>"
            "<tr><th>SubA</th><th>SubB</th></tr>"
            "<tr><td>Val1</td><td>Val2</td></tr>"
            "</table></body></html>"
        )
        result = HTMLResult.from_string(html)
        assert len(result) == 1
        table = result[0]
        assert table.header == ["Col1", "Col2"]
        # Second header row gets added as a data row since self._current_header is already set
        assert any("SubA" in row for row in table.rows)

    def test_empty_row_in_table_skipped(self) -> None:
        """A completely empty <tr> produces an empty row list which is not appended."""
        html = "<html><body><b>T</b><table><tr><th>H</th></tr><tr></tr><tr><td>v</td></tr></table></body></html>"
        result = HTMLResult.from_string(html)
        assert len(result) == 1
        # The empty row should not appear in rows
        assert result[0].rows == [["v"]]

    def test_table_with_no_rows_or_header_not_appended(self) -> None:
        """A table with no content should not appear in the output."""
        html = "<html><body><b>T</b><table></table></body></html>"
        result = HTMLResult.from_string(html)
        assert len(result) == 0

    def test_tr_outside_table_ignored(self) -> None:
        """A </tr> tag outside a <table> context should be silently ignored."""
        html = "<html><body><tr><td>outside</td></tr><b>T</b><table><tr><td>v</td></tr></table></body></html>"
        result = HTMLResult.from_string(html)
        assert len(result) == 1
        assert result[0].header == ["v"]
        assert result[0].rows == []

    def test_energyplus_td_header_row_becomes_header(self) -> None:
        """EnergyPlus writes column headers as <td>; the first row is the header."""
        html = (
            "<html><body><b>Site and Source Energy</b><table>"
            '<tr><td></td><td align="right">Total Energy [GJ]</td>'
            '<td align="right">Energy Per Total Building Area [MJ/m2]</td></tr>'
            '<tr><td align="right">Total Site Energy</td><td align="right">  12.50</td>'
            '<td align="right">&nbsp;</td></tr>'
            "</table></body></html>"
        )
        table = HTMLResult.from_string(html)[0]
        assert table.header == ["", "Total Energy [GJ]", "Energy Per Total Building Area [MJ/m2]"]
        assert table.rows == [["Total Site Energy", "12.50", ""]]
        assert table.to_dict()["Total Site Energy"]["Total Energy [GJ]"] == "12.50"

    def test_bold_inside_table_not_treated_as_title(self) -> None:
        """A <b> tag inside a <table> should not update the title."""
        html = (
            "<html><body><b>Real Title</b><table>"
            "<tr><th>H</th></tr>"
            "<tr><td><b>Bold cell</b></td></tr>"
            "</table></body></html>"
        )
        result = HTMLResult.from_string(html)
        assert len(result) == 1
        assert result[0].title == "Real Title"

    def test_empty_bold_outside_table_ignored(self) -> None:
        """An empty <b></b> outside a table should not change the title."""
        html = "<html><body><b></b><b>Title</b><table><tr><td>v</td></tr></table></body></html>"
        result = HTMLResult.from_string(html)
        assert len(result) == 1
        assert result[0].title == "Title"


# ---------------------------------------------------------------------------
# EnergyPlus's real eplustbl.htm layout
# ---------------------------------------------------------------------------

# A trimmed eplustbl.htm as EnergyPlus writes it (OutputReportTabular): the
# report name and its "For:" qualifier sit in <p> labels with the value in
# <b>, each table is preceded by a bold subtitle and a FullName comment, and
# column headers are written as <td>.
_REAL_EPLUS_HTML = """\
<!DOCTYPE html PUBLIC "-//W3C//DTD HTML 4.01//EN" "http://www.w3.org/TR/html4/strict.dtd">
<html>
<head>
<title> Building ENVIRONMENT
  2024-03-14
  10:05:57
 - EnergyPlus</title>
</head>
<body>
<p><a href="#toc" style="float: right">Table of Contents</a></p>
<a name=top></a>
<p>Program Version:<b>EnergyPlus, Version 24.1.0-9d7789a3ac, YMD=2024.03.14 10:05</b></p>
<p>Tabular Output Report in Format: <b>HTML</b></p>
<p>Building: <b>Building</b></p>
<p>Environment: <b>Chicago Ohare Intl Ap IL USA TMY3 WMO#=725300</b></p>
<p>Simulation Timestamp: <b>2024-03-14
  10:05:57</b></p>
<hr>
<p><a href="#toc" style="float: right">Table of Contents</a></p>
<a name=AnnualBuildingUtilityPerformanceSummary::EntireFacility></a>
<p>Report:<b> Annual Building Utility Performance Summary</b></p>
<p>For:<b> Entire Facility</b></p>
<p>Timestamp: <b>2024-03-14
    10:05:57</b></p>
<b>Values gathered over      8760.00 hours</b><br><br>
<b></b><br><br>
<b>Site and Source Energy</b><br><br>
<!-- FullName:Annual Building Utility Performance Summary_Entire Facility_Site and Source Energy-->
<table border="1" cellpadding="4" cellspacing="0">
  <tr><td></td>
    <td align="right">Total Energy [GJ]</td>
  </tr>
  <tr>
    <td align="right">Total Site Energy</td>
    <td align="right">      100.00</td>
  </tr>
</table>
<br><br>
<b>Comfort and Setpoint Not Met Summary</b><br><br>
<!-- FullName:Annual Building Utility Performance Summary_Entire Facility_Comfort and Setpoint Not Met Summary-->
<table border="1" cellpadding="4" cellspacing="0">
  <tr><td></td>
    <td align="right">Facility [Hours]</td>
  </tr>
  <tr>
    <td align="right">Time Setpoint Not Met During Occupied Heating</td>
    <td align="right">        5.00</td>
  </tr>
</table>
<br><br>
<hr>
<p><a href="#toc" style="float: right">Table of Contents</a></p>
<a name=SensibleHeatGainSummary::ZONE_1></a>
<p>Report:<b> Sensible Heat Gain Summary</b></p>
<p>For:<b> ZONE_1</b></p>
<p>Timestamp: <b>2024-03-14
    10:05:57</b></p>
<b>Annual Building Sensible Heat Gain Components</b><br><br>
<!-- FullName:Sensible Heat Gain Summary_ZONE_1_Annual Building Sensible Heat Gain Components-->
<table border="1" cellpadding="4" cellspacing="0">
  <tr><td></td>
    <td align="right">People Sensible Heat Addition [GJ]</td>
  </tr>
  <tr>
    <td align="right">ZONE_1</td>
    <td align="right">        1.20</td>
  </tr>
</table>
<br><br>
<hr>
<p><a href="#toc" style="float: right">Table of Contents</a></p>
<a name=EnergyMeters::EntireFacility></a>
<p>Report:<b> Energy Meters</b></p>
<p>For:<b> Entire Facility</b></p>
<p>Timestamp: <b>2024-03-14
    10:05:57</b></p>
<b>Annual and Peak Values - Electricity</b><br><br>
<!-- FullName:Energy Meters_Entire Facility_Annual and Peak Values - Electricity-->
<table border="1" cellpadding="4" cellspacing="0">
  <tr><td></td>
    <td align="right">Electricity Annual Value [GJ]</td>
  </tr>
  <tr>
    <td align="right">Electricity:Facility</td>
    <td align="right">       10.00</td>
  </tr>
</table>
<br><br>
</body>
</html>
"""


class TestRealEnergyPlusLayout:
    @pytest.fixture()
    def real(self) -> HTMLResult:
        return HTMLResult.from_string(_REAL_EPLUS_HTML)

    def test_table_titles_are_the_bold_subtitles(self, real: HTMLResult) -> None:
        assert [t.title for t in real] == [
            "Site and Source Energy",
            "Comfort and Setpoint Not Met Summary",
            "Annual Building Sensible Heat Gain Components",
            "Annual and Peak Values - Electricity",
        ]

    def test_report_name_comes_from_report_label(self, real: HTMLResult) -> None:
        assert [t.report_name for t in real] == [
            "Annual Building Utility Performance Summary",
            "Annual Building Utility Performance Summary",
            "Sensible Heat Gain Summary",
            "Energy Meters",
        ]

    def test_for_string_comes_from_for_label(self, real: HTMLResult) -> None:
        assert [t.for_string for t in real] == ["Entire Facility", "Entire Facility", "ZONE_1", "Entire Facility"]

    def test_tablesbyreport_groups_by_real_report(self, real: HTMLResult) -> None:
        abups = real.tablesbyreport("Annual Building Utility")
        assert [t.title for t in abups] == ["Site and Source Energy", "Comfort and Setpoint Not Met Summary"]
        assert len(real.tablesbyreport("Energy Meters")) == 1

    def test_td_headers_and_values(self, real: HTMLResult) -> None:
        assert real[0].to_dict()["Total Site Energy"]["Total Energy [GJ]"] == "100.00"

    def test_fullname_comment_used_without_labels(self) -> None:
        """A table with only the FullName comment still gets its report and qualifier."""
        html = (
            "<html><body><b>Site and Source Energy</b><br><br>"
            "<!-- FullName:Annual Building Utility Performance Summary_Entire Facility_Site and Source Energy-->"
            "<table><tr><td></td><td>Total Energy [GJ]</td></tr><tr><td>Total Site Energy</td><td>1</td></tr></table>"
            "</body></html>"
        )
        table = HTMLResult.from_string(html)[0]
        assert table.report_name == "Annual Building Utility Performance Summary"
        assert table.for_string == "Entire Facility"
        assert table.title == "Site and Source Energy"
