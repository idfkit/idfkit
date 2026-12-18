"""Tests for the EnergyPlus .err file parser."""

from __future__ import annotations

from pathlib import Path

import pytest

from idfkit.simulation.parsers.err import ErrorReport

FIXTURES = Path(__file__).parent / "fixtures" / "simulation"


class TestErrorReportFromFile:
    """Tests for ErrorReport.from_file()."""

    def test_successful_simulation(self) -> None:
        report = ErrorReport.from_file(FIXTURES / "sample.err")
        assert report.warning_count == 5
        assert report.error_count == 0
        assert not report.has_fatal
        assert not report.has_severe
        assert report.warmup_converged
        assert report.simulation_complete

    def test_fatal_simulation(self) -> None:
        report = ErrorReport.from_file(FIXTURES / "sample_fatal.err")
        assert report.has_fatal
        assert report.has_severe
        assert len(report.fatal) == 1
        assert len(report.severe) == 2
        assert report.error_count == 3
        assert report.warning_count == 0
        assert not report.simulation_complete


class TestWarmupConvergence:
    """EnergyPlus 24.1 writes nothing about warmup when it converges, and a Severe when it does not.

    Both fixtures are real .err files; see fixtures/simulation/README.md.
    """

    def test_converged_run_writes_no_warmup_line(self) -> None:
        report = ErrorReport.from_file(FIXTURES / "sample.err")
        assert "warmup converged" not in report.raw_text.lower()
        assert report.warmup_converged

    def test_non_convergence_is_a_severe_message(self) -> None:
        report = ErrorReport.from_file(FIXTURES / "warmup_not_converged.err")
        assert report.simulation_complete
        assert report.warning_count == 0
        assert report.severe_count == 6
        assert report.severe[0].message == (
            'CheckWarmupConvergence: Loads Initialization, Zone="ZONE ONE" did not converge after 1 warmup days.'
        )
        assert not report.warmup_converged
        assert "Warmup: converged" not in report.summary()

    def test_run_that_did_not_complete_is_not_converged(self) -> None:
        assert not ErrorReport.from_file(FIXTURES / "sample_fatal.err").warmup_converged

    def test_other_convergence_failures_do_not_count(self) -> None:
        """A coil's "did not converge after max iterations" is not a warmup failure."""
        text = (
            '   ** Warning ** CoilCoolingWater "C" -- coil bypass factor calculation did not converge after max '
            "iterations.\n" + (FIXTURES / "sample.err").read_text()
        )
        assert ErrorReport.from_string(text).warmup_converged

    @pytest.mark.integration
    def test_forced_non_convergence_in_a_real_run(self, tmp_path: Path) -> None:
        from idfkit import load_idf
        from idfkit.exceptions import EnergyPlusNotFoundError
        from idfkit.simulation import find_energyplus, simulate

        try:
            config = find_energyplus()
        except EnergyPlusNotFoundError:
            pytest.skip("EnergyPlus not installed")
        model = load_idf(config.install_dir / "ExampleFiles" / "1ZoneUncontrolled.idf")
        building = model["Building"][0]
        building.maximum_number_of_warmup_days = 1
        building.minimum_number_of_warmup_days = 1
        weather = config.install_dir / "WeatherData" / "USA_CO_Golden-NREL.724666_TMY3.epw"
        report = simulate(model, weather, energyplus=config, output_dir=tmp_path / "run").errors
        assert report.simulation_complete
        assert any(m.message.startswith("CheckWarmupConvergence:") for m in report.severe)
        assert not report.warmup_converged


class TestErrorReportFromString:
    """Tests for ErrorReport.from_string()."""

    def test_empty_string(self) -> None:
        report = ErrorReport.from_string("")
        assert report.error_count == 0
        assert report.warning_count == 0
        assert not report.warmup_converged
        assert not report.simulation_complete
        assert report.raw_text == ""

    def test_single_warning(self) -> None:
        text = "   ** Warning ** Some warning message\n"
        report = ErrorReport.from_string(text)
        assert report.warning_count == 1
        assert report.warnings[0].message == "Some warning message"
        assert report.warnings[0].severity == "Warning"

    def test_single_severe(self) -> None:
        text = "   ** Severe  ** A severe error occurred\n"
        report = ErrorReport.from_string(text)
        assert report.has_severe
        assert report.severe[0].message == "A severe error occurred"

    def test_single_fatal(self) -> None:
        text = "   **  Fatal  ** Cannot continue\n"
        report = ErrorReport.from_string(text)
        assert report.has_fatal
        assert report.fatal[0].message == "Cannot continue"


class TestContinuationGrouping:
    """Tests for continuation line grouping."""

    def test_continuation_lines_attached_to_warning(self) -> None:
        report = ErrorReport.from_file(FIXTURES / "sample.err")
        first_warning = report.warnings[0]
        assert first_warning.message == "Weather file location will be used rather than entered (IDF) Location object."
        assert len(first_warning.details) == 4
        assert first_warning.details[1].startswith("..Weather File Location=Denver Centennial")

    def test_continuation_lines_attached_to_severe(self) -> None:
        report = ErrorReport.from_file(FIXTURES / "sample_fatal.err")
        # First severe should have 1 continuation line
        first_severe = report.severe[0]
        assert len(first_severe.details) == 1

    def test_multiple_messages_with_details(self) -> None:
        report = ErrorReport.from_file(FIXTURES / "sample.err")
        assert [len(w.details) for w in report.warnings] == [4, 1, 1, 9, 9]


class TestSummary:
    """Tests for ErrorReport.summary()."""

    def test_successful_summary(self) -> None:
        report = ErrorReport.from_file(FIXTURES / "sample.err")
        summary = report.summary()
        assert "Fatal: 0" in summary
        assert "Warnings: 5" in summary
        assert "completed successfully" in summary
        assert "Warmup: converged" in summary

    def test_fatal_summary(self) -> None:
        report = ErrorReport.from_file(FIXTURES / "sample_fatal.err")
        summary = report.summary()
        assert "Fatal: 1" in summary
        assert "Severe: 2" in summary
        assert "terminated with fatal error" in summary
        assert "  Fatal: GetSurfaceData: Errors too severe, program terminates." in summary
        assert "  Severe: GetSurfaceData: Some Coverage Checks Resulted in Errors." in summary
        assert "    ...Number of Coverage Errors=2" in summary
        assert "more severe" not in summary

    def test_summary_caps_severe_messages(self) -> None:
        text = "".join(f"   ** Severe  ** Problem {i}\n" for i in range(5))
        summary = ErrorReport.from_string(text).summary(max_messages=2)
        assert "Problem 1" in summary
        assert "Problem 2" not in summary
        assert "... and 3 more severe error(s)" in summary

    def test_summary_without_messages(self) -> None:
        report = ErrorReport.from_file(FIXTURES / "sample_fatal.err")
        summary = report.summary(max_messages=0)
        assert "Fatal: GetSurfaceData" in summary
        assert "Severe: GetSurfaceData" not in summary
        assert "... and 2 more severe error(s)" in summary

    def test_summary_without_messages_or_fatal(self) -> None:
        report = ErrorReport.from_string("   ** Severe  ** A\n   ** Severe  ** B\n")
        summary = report.summary(max_messages=0)
        assert "Severe: A" not in summary
        assert "... and 2 more severe error(s)" in summary


class TestFrozenImmutability:
    """Tests that ErrorReport and ErrorMessage are immutable."""

    def test_error_report_frozen(self) -> None:
        report = ErrorReport.from_string("")
        with pytest.raises(AttributeError):
            report.warmup_converged = True  # type: ignore[misc]

    def test_error_message_frozen(self) -> None:
        report = ErrorReport.from_file(FIXTURES / "sample.err")
        msg = report.warnings[0]
        with pytest.raises(AttributeError):
            msg.severity = "Fatal"  # type: ignore[misc]


class TestAdditionalCoverage:
    """Tests for uncovered branches."""

    def test_summary_incomplete_no_fatal(self) -> None:
        """summary() should produce no extra lines when simulation is incomplete and no fatal error."""
        # No simulation_complete and no fatal errors — the `elif self.has_fatal` branch is NOT taken
        text = "   ** Warning ** Something went wrong\n"
        report = ErrorReport.from_string(text)
        assert not report.simulation_complete
        assert not report.has_fatal
        summary = report.summary()
        assert "terminated with fatal error" not in summary
        assert "completed successfully" not in summary

    def test_has_fatal_true(self) -> None:
        """has_fatal returns True when fatal errors are present."""
        text = "   **  Fatal  ** Cannot continue\n"
        report = ErrorReport.from_string(text)
        assert report.has_fatal is True

    def test_has_severe_true(self) -> None:
        """has_severe returns True when severe errors are present."""
        text = "   ** Severe  ** A severe error occurred\n"
        report = ErrorReport.from_string(text)
        assert report.has_severe is True

    def test_fatal_count_property(self) -> None:
        """fatal_count returns the number of fatal errors."""
        report = ErrorReport.from_file(FIXTURES / "sample_fatal.err")
        assert report.fatal_count == 1

    def test_severe_count_property(self) -> None:
        """severe_count returns the number of severe errors."""
        report = ErrorReport.from_file(FIXTURES / "sample_fatal.err")
        assert report.severe_count == 2

    def test_strip_marker_no_match(self) -> None:
        """_strip_marker returns the stripped line when there is no marker."""
        from idfkit.simulation.parsers.err import _strip_marker  # pyright: ignore[reportPrivateUsage]

        result = _strip_marker("  plain line without marker  ")
        assert result == "plain line without marker"

    def test_standalone_info_line(self) -> None:
        """A ~~~ info line before any severity message is stored as a standalone info entry."""
        # When there's no current_severity, a non-empty ~~~ line goes to buckets["Info"]
        text = "   **   ~~~   ** Standalone info message\n"
        report = ErrorReport.from_string(text)
        assert len(report.info) == 1
        assert report.info[0].message == "Standalone info message"

    def test_empty_info_line_not_stored(self) -> None:
        """An empty ~~~ info line (no text after marker) is silently ignored."""
        # detail_text will be empty string — the elif branch is False, nothing stored
        text = "   **   ~~~   **\n"
        report = ErrorReport.from_string(text)
        assert len(report.info) == 0
