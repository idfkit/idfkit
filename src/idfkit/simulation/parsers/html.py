"""Parser for EnergyPlus HTML tabular output files.

EnergyPlus produces an HTML file (``eplustbl.htm`` by default) containing
all tabular report summaries.  This module parses those tables into
structured Python data, providing an API compatible with eppy's
``readhtml`` module while being more convenient.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

from ..._idf_encoding import decode_engine_text

__all__ = [
    "HTMLResult",
    "HTMLTable",
]


@dataclass(slots=True)
class HTMLTable:
    """A single table extracted from the EnergyPlus HTML output.

    Attributes:
        title: The bold title preceding the table (e.g.
            ``"Site and Source Energy"``).
        header: Column headers: the first ``<tr>`` with ``<th>`` cells or,
            when the table has none (EnergyPlus writes its headers as
            ``<td>``), the table's first row.
        rows: Data rows as lists of strings, without the header row.
        report_name: The top-level report name (e.g.
            ``"Annual Building Utility Performance Summary"``), read from the
            ``<p>Report:<b> ...</b></p>`` label EnergyPlus writes before each
            report, or from the table's ``<!-- FullName:... -->`` comment.
            Empty when the file carries neither.
        for_string: The ``"For:"`` qualifier (e.g. ``"Entire Facility"`` or a
            zone name), read the same way. Empty when the file carries neither.
    """

    title: str
    header: list[str]
    rows: list[list[str]]
    report_name: str = ""
    for_string: str = ""

    def to_dict(self) -> dict[str, dict[str, str]]:
        """Convert to a dict mapping row headers to {col_header: value}.

        The first column is treated as the row key.  Remaining columns
        are keyed by their respective column headers (starting at
        index 1).  Duplicate row keys are silently overwritten by the
        last occurrence.

        This gives convenient dict-style access similar to eppy's
        ``readhtml.named_grid_h``.
        """
        result: dict[str, dict[str, str]] = {}
        for row in self.rows:
            if not row:
                continue
            row_key = row[0]
            entry: dict[str, str] = {}
            for i in range(1, len(self.header)):
                if i < len(row):
                    entry[self.header[i]] = row[i]
            result[row_key] = entry
        return result


@dataclass(slots=True)
class HTMLResult:
    """Parsed HTML tabular output from an EnergyPlus simulation.

    Attributes:
        tables: All tables extracted from the file, in document order.
    """

    tables: list[HTMLTable] = field(default_factory=lambda: [])

    @classmethod
    def from_file(cls, path: Path | str, encoding: str | None = None) -> HTMLResult:
        """Parse an EnergyPlus HTML output file.

        Args:
            path: Path to the HTML file (typically ``eplustblTable.html``
                or ``eplusoutTable.html``).
            encoding: File encoding. ``None`` (the default) reads UTF-8, and latin-1 where the bytes
                are not UTF-8.

        Returns:
            Parsed [HTMLResult][idfkit.simulation.parsers.html.HTMLResult].
        """
        if encoding is None:
            return cls.from_string(decode_engine_text(Path(path).read_bytes()))
        with open(path, encoding=encoding, errors="replace") as f:
            return cls.from_string(f.read())

    @classmethod
    def from_string(cls, html: str) -> HTMLResult:
        """Parse an HTML string.

        Args:
            html: The raw HTML content.

        Returns:
            Parsed [HTMLResult][idfkit.simulation.parsers.html.HTMLResult].
        """
        parser = _EnergyPlusHTMLParser()
        parser.feed(html)
        return cls(tables=parser.tables)

    def __len__(self) -> int:
        return len(self.tables)

    def __getitem__(self, index: int) -> HTMLTable:
        return self.tables[index]

    def __iter__(self) -> Iterator[HTMLTable]:
        return iter(self.tables)

    # ------------------------------------------------------------------
    # Convenience accessors (eppy-compatible patterns)
    # ------------------------------------------------------------------

    def titletable(self) -> list[tuple[str, list[list[str]]]]:
        """Return ``(title, rows)`` pairs like eppy's ``readhtml.titletable``.

        Each entry is ``(bold_title, [header_row, *data_rows])``.
        """
        result: list[tuple[str, list[list[str]]]] = []
        for t in self.tables:
            combined = [t.header, *t.rows] if t.header else list(t.rows)
            result.append((t.title, combined))
        return result

    def tablebyname(self, name: str) -> HTMLTable | None:
        """Find first table whose title contains *name* (case-insensitive)."""
        lower = name.lower()
        for t in self.tables:
            if lower in t.title.lower():
                return t
        return None

    def tablebyindex(self, index: int) -> HTMLTable | None:
        """Get a table by its zero-based position."""
        if 0 <= index < len(self.tables):
            return self.tables[index]
        return None

    def tablesbyreport(self, report_name: str) -> list[HTMLTable]:
        """Get all tables belonging to a specific report."""
        lower = report_name.lower()
        return [t for t in self.tables if lower in t.report_name.lower()]


# ---------------------------------------------------------------------------
# Internal HTML parser
# ---------------------------------------------------------------------------

# Tags that indicate "bold title" text in EnergyPlus output
_BOLD_TAGS = {"b", "strong"}

_FULLNAME_PREFIX = "FullName:"


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


class _EnergyPlusHTMLParser(HTMLParser):
    """Low-level HTML parser for EnergyPlus tabular output.

    EnergyPlus (``OutputReportTabular``) writes each report as::

        <p>Report:<b> Annual Building Utility Performance Summary</b></p>
        <p>For:<b> Entire Facility</b></p>
        <p>Timestamp: <b>...</b></p>
        <b>Site and Source Energy</b><br><br>
        <!-- FullName:Annual Building Utility Performance Summary_Entire Facility_Site and Source Energy-->
        <table ...>

    The ``Report:`` and ``For:`` labels give each following table its report
    name and qualifier; bold text inside any other ``<p>`` label (program
    version, timestamp, ...) is not a table title. Where a file has no labels,
    the ``FullName`` comment supplies them. Files with neither fall back to the
    older heuristic: bold ``For: ...`` text is the qualifier, and bold text
    ending in ``Summary`` or ``Report`` is the report name.
    """

    def __init__(self) -> None:
        super().__init__()
        self.tables: list[HTMLTable] = []

        # State tracking
        self._in_table = False
        self._in_row = False
        self._in_cell = False
        self._in_header_cell = False
        self._in_bold = False

        # Accumulators
        self._current_cell_text = ""
        self._current_row: list[str] = []
        self._current_header: list[str] = []
        self._current_rows: list[list[str]] = []
        self._is_header_row = False

        # Title tracking
        self._bold_text = ""
        self._last_title = ""
        self._report_name = ""
        self._for_string = ""
        self._seen_report_label = False
        self._fullname = ""

        # <p> label tracking: the text of the current <p> before its <b>
        self._in_p = False
        self._p_text = ""
        self._bold_label: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()

        if tag == "table":
            self._in_table = True
            self._current_header = []
            self._current_rows = []

        elif tag == "tr":
            self._in_row = True
            self._current_row = []
            self._is_header_row = False

        elif tag == "th":
            self._in_cell = True
            self._in_header_cell = True
            self._current_cell_text = ""
            self._is_header_row = True

        elif tag == "td":
            self._in_cell = True
            self._in_header_cell = False
            self._current_cell_text = ""

        elif tag == "p":
            self._in_p = True
            self._p_text = ""

        elif tag in _BOLD_TAGS:
            self._in_bold = True
            self._bold_text = ""
            self._bold_label = _clean(self._p_text) if self._in_p else None

    def handle_comment(self, data: str) -> None:
        text = data.strip()
        if text.startswith(_FULLNAME_PREFIX) and not self._in_table:
            self._fullname = text[len(_FULLNAME_PREFIX) :].strip()

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()

        if tag == "table":
            self._end_table()
        elif tag == "tr":
            self._end_row()
        elif tag in ("td", "th"):
            self._end_cell()
        elif tag in _BOLD_TAGS:
            self._end_bold()
        elif tag == "p":
            self._in_p = False

    def _names_from_fullname(self, title: str) -> tuple[str, str]:
        """Split a ``Report_For_Table`` FullName into ``(report, for)``.

        Report names contain no underscore, but a ``For:`` qualifier (a zone
        name, say) can, so the table title is stripped from the end first.
        """
        report, _, rest = self._fullname.partition("_")
        suffix = "_" + title
        if title and rest.endswith(suffix):
            return report, rest[: -len(suffix)]
        return report, rest.partition("_")[0]

    def _end_table(self) -> None:
        if not self._current_header and self._current_rows:
            # EnergyPlus writes column headers as <td>, not <th>: with no
            # <th> row, the first row of the table is its header.
            self._current_header = self._current_rows.pop(0)
        if self._current_header or self._current_rows:
            title = self._last_title.strip()
            report_name, for_string = self._report_name, self._for_string
            if self._fullname and not self._seen_report_label:
                report_name, for_string = self._names_from_fullname(title)
            table = HTMLTable(
                title=title,
                header=self._current_header,
                rows=self._current_rows,
                report_name=report_name,
                for_string=for_string,
            )
            self.tables.append(table)
        self._in_table = False
        self._fullname = ""

    def _end_row(self) -> None:
        if self._in_table:
            if self._is_header_row and not self._current_header:
                self._current_header = self._current_row
            elif self._current_row:
                self._current_rows.append(self._current_row)
        self._in_row = False

    def _end_cell(self) -> None:
        text = self._current_cell_text.strip()
        text = re.sub(r"\s+", " ", text)
        self._current_row.append(text)
        self._in_cell = False
        self._in_header_cell = False

    def _end_bold(self) -> None:
        if self._in_bold and not self._in_table:
            trimmed = _clean(self._bold_text)
            label = self._bold_label
            if label == "Report:":
                self._seen_report_label = True
                self._report_name = trimmed
                self._for_string = ""
            elif label == "For:":
                self._for_string = trimmed
            elif label:
                pass  # Program Version:, Timestamp:, ... are not table titles
            elif trimmed:
                self._last_title = trimmed
                if not self._seen_report_label:
                    # Legacy layout: report headers as bare bold text.
                    if trimmed.endswith("Summary") or trimmed.endswith("Report"):
                        self._report_name = trimmed
                    elif trimmed.startswith("For:"):
                        self._for_string = trimmed[4:].strip()
        self._in_bold = False
        self._bold_label = None

    def handle_data(self, data: str) -> None:
        if self._in_p and not self._in_bold:
            self._p_text += data
        if self._in_cell:
            self._current_cell_text += data
        if self._in_bold:
            self._bold_text += data
