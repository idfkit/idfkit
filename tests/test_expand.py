"""Tests for the expand_objects, run_slab_preprocessor, and run_basement_preprocessor functionality."""

from __future__ import annotations

import platform
import shutil
from collections.abc import Callable
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from idfkit import IDFDocument, new_document
from idfkit.exceptions import ExpandObjectsError
from idfkit.objects import IDFObject
from idfkit.simulation.config import EnergyPlusConfig
from idfkit.simulation.expand import (
    _check_for_fatal_preprocessor_message,
    _check_output_not_empty,
    _check_process_exit_code,
    _has_basement_objects,
    _has_slab_objects,
    _needs_expansion,
    expand_objects,
    needs_ground_heat_preprocessing,
    run_basement_preprocessor,
    run_preprocessing,
    run_slab_preprocessor,
)
from idfkit.versions import ENERGYPLUS_VERSIONS

_EXE_SUFFIX = ".exe" if platform.system() == "Windows" else ""


def _exe(name: str) -> str:
    return f"{name}{_EXE_SUFFIX}"


def _command_name(cmd: list[str]) -> str:
    name = Path(cmd[0]).name
    if _EXE_SUFFIX and name.endswith(_EXE_SUFFIX):
        return name[: -len(_EXE_SUFFIX)]
    return name


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def model_with_hvac_template() -> IDFDocument:
    """Create a document with an HVACTemplate object."""
    doc = new_document(version=(24, 1, 0))
    doc.add("Zone", "Office", {"x_origin": 0.0, "y_origin": 0.0, "z_origin": 0.0})
    doc.add(
        "HVACTemplate:Zone:IdealLoadsAirSystem",
        "",
        {"zone_name": "Office"},
        validate=False,
    )
    return doc


@pytest.fixture
def mock_config(tmp_path: Path) -> EnergyPlusConfig:
    """Create a mock EnergyPlusConfig with fake preprocessor executables."""
    exe = tmp_path / "energyplus"
    exe.touch()
    idd = tmp_path / "Energy+.idd"
    idd.write_text("!IDD_Version 24.1.0\n")

    # ExpandObjects
    expand_exe = tmp_path / _exe("ExpandObjects")
    expand_exe.touch()
    expand_exe.chmod(0o755)

    # Slab & Basement
    preprocess = tmp_path / "PreProcess" / "GrndTempCalc"
    preprocess.mkdir(parents=True)
    slab_exe = preprocess / _exe("Slab")
    slab_exe.touch()
    slab_exe.chmod(0o755)
    (preprocess / "SlabGHT.idd").write_text("! Slab IDD\n")
    basement_exe = preprocess / _exe("Basement")
    basement_exe.touch()
    basement_exe.chmod(0o755)
    (preprocess / "BasementGHT.idd").write_text("! Basement IDD\n")

    return EnergyPlusConfig(
        executable=exe,
        version=(24, 1, 0),
        install_dir=tmp_path,
        idd_path=idd,
    )


def _fake_expand_run(expanded_content: str = "Version, 24.1;\n\nZone,\n  Office;\n"):
    """Return a fake subprocess.run side-effect that writes expanded.idf."""

    def side_effect(cmd: list[str], **kwargs: object) -> MagicMock:
        cwd = Path(str(kwargs.get("cwd", "")))
        (cwd / "expanded.idf").write_text(expanded_content)
        result = MagicMock()
        result.returncode = 0
        result.stdout = ""
        result.stderr = ""
        return result

    return side_effect


# ---------------------------------------------------------------------------
# expand_objects tests
# ---------------------------------------------------------------------------


class TestExpandObjects:
    def test_calls_executable(
        self,
        model_with_hvac_template: IDFDocument,
        mock_config: EnergyPlusConfig,
    ) -> None:
        expanded_idf_content = """\
Version, 24.1;

Zone,
  Office,
  0,
  0, 0, 0,
  1,
  1;

ZoneHVAC:IdealLoadsAirSystem,
  Office Ideal Loads Air,
  ,
  ,
  ,
  50,
  ,
  13,
  ,
  ,
  ,
  ,
  ,
  ;
"""
        with patch("idfkit.simulation.expand.run_process", side_effect=_fake_expand_run(expanded_idf_content)):
            expanded = expand_objects(model_with_hvac_template, energyplus=mock_config)

        assert "ZoneHVAC:IdealLoadsAirSystem" in expanded
        assert expanded["ZoneHVAC:IdealLoadsAirSystem"].first().name == "Office Ideal Loads Air"

    def test_expanded_model_has_no_filepath(
        self,
        model_with_hvac_template: IDFDocument,
        mock_config: EnergyPlusConfig,
        tmp_path: Path,
    ) -> None:
        """The result is not tied to the deleted run directory, nor to the source's path."""
        model_with_hvac_template.filepath = tmp_path / "source.idf"
        with patch("idfkit.simulation.expand.run_process", side_effect=_fake_expand_run()):
            expanded = expand_objects(model_with_hvac_template, energyplus=mock_config)

        assert expanded.filepath is None
        with pytest.raises(ValueError, match="No filepath set"):
            expanded.save()

    def test_noop_result_has_no_filepath(self, tmp_path: Path) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.filepath = tmp_path / "source.idf"
        result = expand_objects(doc)
        assert result.filepath is None
        assert doc.filepath == tmp_path / "source.idf"

    def test_no_expand_exe_raises(self, model_with_hvac_template: IDFDocument, tmp_path: Path) -> None:
        exe = tmp_path / "energyplus"
        exe.touch()
        idd = tmp_path / "Energy+.idd"
        idd.write_text("!IDD_Version 24.1.0\n")
        config = EnergyPlusConfig(executable=exe, version=(24, 1, 0), install_dir=tmp_path, idd_path=idd)

        with pytest.raises(ExpandObjectsError, match="ExpandObjects executable not found") as exc_info:
            expand_objects(model_with_hvac_template, energyplus=config)
        assert exc_info.value.preprocessor == "ExpandObjects"

    def test_no_expanded_file_raises(
        self, model_with_hvac_template: IDFDocument, mock_config: EnergyPlusConfig
    ) -> None:
        proc = MagicMock()
        proc.returncode = 1
        proc.stderr = "some error"

        with (
            patch("idfkit.simulation.expand.run_process", return_value=proc),
            pytest.raises(ExpandObjectsError, match=r"did not produce expanded\.idf") as exc_info,
        ):
            expand_objects(model_with_hvac_template, energyplus=mock_config)
        assert exc_info.value.preprocessor == "ExpandObjects"
        assert exc_info.value.exit_code == 1
        assert exc_info.value.stderr == "some error"

    def test_fatal_preprocessor_message_raises(
        self, model_with_hvac_template: IDFDocument, mock_config: EnergyPlusConfig
    ) -> None:
        """ExpandObjects exits 0 and writes a partial expanded.idf when it stops on a template.

        The text is what ExpandObjects writes: a ``!-`` comment after every field, and the message
        over several lines.
        """
        expanded = (
            "Version, 24.1;\n\n"
            "Output:PreprocessorMessage,\n"
            "  ExpandObjects,                                           !- Preprocessor Name\n"
            "  Fatal,                                                   !- Error Severity\n"
            "  The number of fields in the IDD do not match the number of fields assumed.,  !- message line\n"
            "  HVACTemplate:Zone:VAV;                                   !- message line\n\n"
            "Output:PreprocessorMessage,\n"
            "  ExpandObjects,                                           !- Preprocessor Name\n"
            "  Warning,                                                 !- Error Severity\n"
            "  Not a problem;                                           !- message line\n"
        )
        with (
            patch("idfkit.simulation.expand.run_process", side_effect=_fake_expand_run(expanded)),
            pytest.raises(ExpandObjectsError, match="fatal error") as exc_info,
        ):
            expand_objects(model_with_hvac_template, energyplus=mock_config)
        assert exc_info.value.preprocessor == "ExpandObjects"
        assert (
            "The number of fields in the IDD do not match the number of fields assumed. HVACTemplate:Zone:VAV"
            in str(exc_info.value)
        )
        assert "Not a problem" not in str(exc_info.value)

    def test_warning_preprocessor_message_does_not_raise(
        self, model_with_hvac_template: IDFDocument, mock_config: EnergyPlusConfig
    ) -> None:
        expanded = (
            "Version, 24.1;\n\nZone, Office;\n\n"
            "Output:PreprocessorMessage,\n"
            "  ExpandObjects,                                           !- Preprocessor Name\n"
            "  Warning,                                                 !- Error Severity\n"
            "  No heating coil.;                                        !- message line\n"
        )
        with patch("idfkit.simulation.expand.run_process", side_effect=_fake_expand_run(expanded)):
            result = expand_objects(model_with_hvac_template, energyplus=mock_config)
        assert "Office" in result["Zone"]

    def test_timeout_raises(self, model_with_hvac_template: IDFDocument, mock_config: EnergyPlusConfig) -> None:
        import subprocess

        with (
            patch(
                "idfkit.simulation.expand.run_process",
                side_effect=subprocess.TimeoutExpired(cmd="ExpandObjects", timeout=1),
            ),
            pytest.raises(ExpandObjectsError, match="timed out") as exc_info,
        ):
            expand_objects(model_with_hvac_template, energyplus=mock_config, timeout=1.0)
        assert exc_info.value.preprocessor == "ExpandObjects"
        assert exc_info.value.exit_code is None

    def test_os_error_raises(self, model_with_hvac_template: IDFDocument, mock_config: EnergyPlusConfig) -> None:
        with (
            patch("idfkit.simulation.expand.run_process", side_effect=OSError("Permission denied")),
            pytest.raises(ExpandObjectsError, match="Failed to start ExpandObjects") as exc_info,
        ):
            expand_objects(model_with_hvac_template, energyplus=mock_config)
        assert exc_info.value.preprocessor == "ExpandObjects"
        assert exc_info.value.exit_code is None
        assert exc_info.value.stderr is None

    def test_auto_discovers_energyplus(
        self, model_with_hvac_template: IDFDocument, mock_config: EnergyPlusConfig
    ) -> None:
        with (
            patch("idfkit.simulation.expand.find_energyplus", return_value=mock_config) as mock_find,
            patch("idfkit.simulation.expand.run_process", side_effect=_fake_expand_run()),
        ):
            expand_objects(model_with_hvac_template)
        mock_find.assert_called_once()

    def test_document_expand_method(self, model_with_hvac_template: IDFDocument, mock_config: EnergyPlusConfig) -> None:
        with patch("idfkit.simulation.expand.run_process", side_effect=_fake_expand_run()):
            expanded = model_with_hvac_template.expand(energyplus=mock_config)
        assert isinstance(expanded, IDFDocument)
        assert "Zone" in expanded

    def test_does_not_mutate_original(
        self, model_with_hvac_template: IDFDocument, mock_config: EnergyPlusConfig
    ) -> None:
        original_types = set(model_with_hvac_template.keys())

        with patch("idfkit.simulation.expand.run_process", side_effect=_fake_expand_run()):
            expand_objects(model_with_hvac_template, energyplus=mock_config)

        assert set(model_with_hvac_template.keys()) == original_types
        assert "HVACTemplate:Zone:IdealLoadsAirSystem" in model_with_hvac_template

    def test_copies_idd_to_run_dir(self, model_with_hvac_template: IDFDocument, mock_config: EnergyPlusConfig) -> None:
        idd_found: list[bool] = []

        def fake_run(cmd: list[str], **kwargs: object) -> MagicMock:
            cwd = Path(str(kwargs.get("cwd", "")))
            # Assert during execution, before the run_dir is cleaned up
            idd_found.append((cwd / "Energy+.idd").is_file())
            (cwd / "expanded.idf").write_text("Version, 24.1;\n\nZone,\n  Office;\n")
            result = MagicMock()
            result.returncode = 0
            result.stdout = ""
            result.stderr = ""
            return result

        with patch("idfkit.simulation.expand.run_process", side_effect=fake_run):
            expand_objects(model_with_hvac_template, energyplus=mock_config)

        assert len(idd_found) == 1
        assert idd_found[0] is True

    def test_keeps_the_model_strictness(self, mock_config: EnergyPlusConfig) -> None:
        # Typed to return the model's own type, strictness included; copy() keeps it too.
        doc = new_document(version=(24, 1, 0), strict=False)
        doc.add("HVACTemplate:Zone:IdealLoadsAirSystem", "", {"zone_name": "Office"}, validate=False)

        with patch("idfkit.simulation.expand.run_process", side_effect=_fake_expand_run()):
            expanded = expand_objects(doc, energyplus=mock_config)

        assert expanded.strict is False

    def test_skips_subprocess_when_nothing_to_expand(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Office", {"x_origin": 0.0})

        with patch("idfkit.simulation.expand.run_process") as mock_run:
            result = expand_objects(doc)

        mock_run.assert_not_called()
        assert isinstance(result, IDFDocument)
        assert result is not doc


# ---------------------------------------------------------------------------
# Detection helper tests
# ---------------------------------------------------------------------------


class TestNeedsExpansion:
    def test_uses_schema_group(self, model_with_hvac_template: IDFDocument) -> None:
        assert model_with_hvac_template.schema is not None
        assert _needs_expansion(model_with_hvac_template) is True

    def test_ignores_ground_heat_transfer(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Control", "test", {"run_basement_preprocessor": "No"}, validate=False)
        assert _needs_expansion(doc) is False

    def test_false_for_plain_model(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Office", {"x_origin": 0.0})
        assert _needs_expansion(doc) is False

    def test_falls_back_to_prefix_without_schema(self) -> None:
        doc = IDFDocument(version=(24, 1, 0), schema=None)
        doc.addidfobject(IDFObject(obj_type="HVACTemplate:Zone:IdealLoadsAirSystem", name="Test", data={}))
        assert _needs_expansion(doc) is True

    def test_prefix_fallback_negative(self) -> None:
        doc = IDFDocument(version=(24, 1, 0), schema=None)
        doc.addidfobject(IDFObject(obj_type="Zone", name="Office", data={}))
        assert _needs_expansion(doc) is False


class TestHasSlabObjects:
    def test_detects_slab_objects(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Slab:Materials", "", {}, validate=False)
        assert _has_slab_objects(doc) is True

    def test_false_for_basement_only(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Basement:SimParameters", "", {}, validate=False)
        assert _has_slab_objects(doc) is False

    def test_false_for_plain_model(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Office", {"x_origin": 0.0})
        assert _has_slab_objects(doc) is False

    def test_prefix_fallback(self) -> None:
        doc = IDFDocument(version=(24, 1, 0), schema=None)
        doc.addidfobject(IDFObject(obj_type="GroundHeatTransfer:Slab:Materials", name="", data={}))
        assert _has_slab_objects(doc) is True


class TestHasBasementObjects:
    def test_detects_basement_objects(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Basement:SimParameters", "", {}, validate=False)
        assert _has_basement_objects(doc) is True

    def test_false_for_slab_only(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Slab:Materials", "", {}, validate=False)
        assert _has_basement_objects(doc) is False

    def test_false_for_plain_model(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Office", {"x_origin": 0.0})
        assert _has_basement_objects(doc) is False

    def test_prefix_fallback_without_schema(self) -> None:
        """_has_basement_objects falls back to prefix matching when model has no schema (L161)."""
        doc = IDFDocument(version=(24, 1, 0), schema=None)
        doc.addidfobject(IDFObject(obj_type="GroundHeatTransfer:Basement:SimParameters", name="", data={}))
        assert _has_basement_objects(doc) is True

    def test_prefix_fallback_without_schema_false(self) -> None:
        """Returns False via prefix fallback when no basement objects exist."""
        doc = IDFDocument(version=(24, 1, 0), schema=None)
        doc.addidfobject(IDFObject(obj_type="Zone", name="Office", data={}))
        assert _has_basement_objects(doc) is False


# ---------------------------------------------------------------------------
# needs_ground_heat_preprocessing tests
# ---------------------------------------------------------------------------


class TestNeedsGroundHeatPreprocessing:
    def test_true_for_slab_objects(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Slab:Materials", "", {}, validate=False)
        assert needs_ground_heat_preprocessing(doc) is True

    def test_true_for_basement_objects(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Basement:SimParameters", "", {}, validate=False)
        assert needs_ground_heat_preprocessing(doc) is True

    def test_true_for_both_slab_and_basement(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Slab:Materials", "", {}, validate=False)
        doc.add("GroundHeatTransfer:Basement:SimParameters", "", {}, validate=False)
        assert needs_ground_heat_preprocessing(doc) is True

    def test_false_for_plain_model(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Office", {"x_origin": 0.0})
        assert needs_ground_heat_preprocessing(doc) is False

    def test_false_for_hvac_template_only(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("HVACTemplate:Zone:IdealLoadsAirSystem", "", {"zone_name": "Office"}, validate=False)
        assert needs_ground_heat_preprocessing(doc) is False

    def test_false_after_every_object_is_removed(self) -> None:
        """Removing the last object leaves an empty collection, which needs no preprocessing."""
        doc = new_document(version=(24, 1, 0))
        slab = doc.add("GroundHeatTransfer:Slab:Materials", "", {}, validate=False)
        basement = doc.add("GroundHeatTransfer:Basement:SimParameters", "", {}, validate=False)
        doc.removeidfobject(slab)
        doc.removeidfobject(basement)
        assert needs_ground_heat_preprocessing(doc) is False
        assert _has_slab_objects(doc) is False
        assert _has_basement_objects(doc) is False


# ---------------------------------------------------------------------------
# Fatal preprocessor message detection tests
# ---------------------------------------------------------------------------


class TestCheckForFatalPreprocessorMessage:
    def _make_proc(self, returncode: int = 0) -> MagicMock:
        proc = MagicMock()
        proc.returncode = returncode
        proc.stderr = "STOP GroundTempCalc Terminated--Error(s) Detected.\n"
        return proc

    def test_raises_on_fatal_single_line(self, tmp_path: Path) -> None:
        output = tmp_path / "SLABSurfaceTemps.TXT"
        output.write_text(" Output:PreprocessorMessage,GroundTempCalc - Slab,Fatal,\nNo in.epw file found;\n")
        with pytest.raises(ExpandObjectsError, match="fatal error") as exc_info:
            _check_for_fatal_preprocessor_message(output, label="Slab", proc=self._make_proc())
        assert exc_info.value.preprocessor == "Slab"
        assert exc_info.value.exit_code == 0
        assert "No in.epw file found" in str(exc_info.value.stderr)

    def test_raises_on_fatal_inline(self, tmp_path: Path) -> None:
        output = tmp_path / "EPObjects.TXT"
        output.write_text("Output:PreprocessorMessage,GroundTempCalc - Basement,Fatal,No in.epw file found;\n")
        with pytest.raises(ExpandObjectsError, match="fatal error") as exc_info:
            _check_for_fatal_preprocessor_message(output, label="Basement", proc=self._make_proc())
        assert exc_info.value.preprocessor == "Basement"

    def test_no_raise_on_severe_warning(self, tmp_path: Path) -> None:
        output = tmp_path / "SLABSurfaceTemps.TXT"
        output.write_text(
            " Output:PreprocessorMessage,GroundTempCalc - Slab,Severe,\n"
            "The calculated ground temperature exceeds -100 C;\n\n"
            "SurfaceProperty:OtherSideCoefficients,\n"
            "  surfPropOthSdCoefSlabAverage;\n"
        )
        # Should NOT raise — Severe is a warning, not a fatal error
        _check_for_fatal_preprocessor_message(output, label="Slab", proc=self._make_proc())

    def test_no_raise_on_clean_output(self, tmp_path: Path) -> None:
        output = tmp_path / "SLABSurfaceTemps.TXT"
        output.write_text(
            "! This is clean output\nSurfaceProperty:OtherSideCoefficients,\n  surfPropOthSdCoefSlabAverage;\n"
        )
        _check_for_fatal_preprocessor_message(output, label="Slab", proc=self._make_proc())

    def test_reports_every_fatal_message(self, tmp_path: Path) -> None:
        output = tmp_path / "expanded.idf"
        output.write_text(
            "Output:PreprocessorMessage,ExpandObjects,Fatal,Could not find air handler,Z1;\n"
            "Output:PreprocessorMessage,ExpandObjects,Fatal,Did not find a match;\n"
        )
        with pytest.raises(ExpandObjectsError) as exc_info:
            _check_for_fatal_preprocessor_message(output, label="ExpandObjects", proc=self._make_proc())
        assert "Could not find air handler Z1; Did not find a match" in str(exc_info.value)

    def test_preserves_exit_code(self, tmp_path: Path) -> None:
        output = tmp_path / "EPObjects.TXT"
        output.write_text("Output:PreprocessorMessage,GroundTempCalc - Basement,Fatal,Bad input;\n")
        with pytest.raises(ExpandObjectsError) as exc_info:
            _check_for_fatal_preprocessor_message(output, label="Basement", proc=self._make_proc(returncode=1))
        assert exc_info.value.exit_code == 1


class TestCheckProcessExitCode:
    def test_no_raise_on_zero(self) -> None:
        proc = MagicMock()
        proc.returncode = 0
        proc.stderr = ""
        _check_process_exit_code(proc, label="Slab")

    def test_raises_on_sigsegv(self) -> None:
        proc = MagicMock()
        proc.returncode = 139
        proc.stderr = "Segmentation fault\n"
        with pytest.raises(ExpandObjectsError, match="crashed with exit code 139") as exc_info:
            _check_process_exit_code(proc, label="Slab")
        assert exc_info.value.preprocessor == "Slab"
        assert exc_info.value.exit_code == 139
        assert "Segmentation fault" in str(exc_info.value.stderr)

    def test_raises_on_nonzero(self) -> None:
        proc = MagicMock()
        proc.returncode = 1
        proc.stderr = ""
        with pytest.raises(ExpandObjectsError, match="crashed with exit code 1") as exc_info:
            _check_process_exit_code(proc, label="Basement")
        assert exc_info.value.preprocessor == "Basement"
        assert exc_info.value.exit_code == 1


class TestCheckOutputNotEmpty:
    def test_no_raise_on_nonempty(self, tmp_path: Path) -> None:
        output = tmp_path / "SLABSurfaceTemps.TXT"
        output.write_text("SurfaceProperty:OtherSideCoefficients,\n  surfPropOthSdCoefSlabAverage;\n")
        proc = MagicMock()
        proc.returncode = 0
        proc.stderr = ""
        _check_output_not_empty(output, label="Slab", proc=proc)

    def test_raises_on_empty_file(self, tmp_path: Path) -> None:
        output = tmp_path / "EPObjects.TXT"
        output.write_text("")
        proc = MagicMock()
        proc.returncode = 0
        proc.stderr = "1-D solution has not converged\n"
        with pytest.raises(ExpandObjectsError, match="empty output file") as exc_info:
            _check_output_not_empty(output, label="Basement", proc=proc)
        assert exc_info.value.preprocessor == "Basement"
        assert exc_info.value.exit_code == 0
        assert "1-D solution has not converged" in str(exc_info.value.stderr)

    def test_preserves_exit_code(self, tmp_path: Path) -> None:
        output = tmp_path / "SLABSurfaceTemps.TXT"
        output.write_text("")
        proc = MagicMock()
        proc.returncode = 139
        proc.stderr = ""
        with pytest.raises(ExpandObjectsError) as exc_info:
            _check_output_not_empty(output, label="Slab", proc=proc)
        assert exc_info.value.exit_code == 139


class TestSlabFatalMessage:
    """Verify run_slab_preprocessor detects fatal preprocessor messages."""

    def test_raises_on_slab_fatal(self, mock_config: EnergyPlusConfig) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Slab:Materials", "", {}, validate=False)
        doc.add("GroundHeatTransfer:Control", "", {"run_slab_preprocessor": "Yes"}, validate=False)

        def fake_run(cmd: list[str], **kwargs: object) -> MagicMock:
            cwd = Path(str(kwargs.get("cwd", "")))
            exe_name = _command_name(cmd)
            if exe_name == "ExpandObjects":
                (cwd / "expanded.idf").write_text("Version, 24.1;\n")
                (cwd / "GHTIn.idf").write_text("! input\n")
            elif exe_name == "Slab":
                # Slab exits 0 but writes a Fatal message
                (cwd / "SLABSurfaceTemps.TXT").write_text(
                    " Output:PreprocessorMessage,GroundTempCalc - Slab,Fatal,\nNo in.epw file found;\n"
                )
            result = MagicMock()
            result.returncode = 0
            result.stdout = ""
            result.stderr = "STOP GroundTempCalc Terminated--Error(s) Detected.\n"
            return result

        with (
            patch("idfkit.simulation.expand.run_process", side_effect=fake_run),
            pytest.raises(ExpandObjectsError, match="fatal error") as exc_info,
        ):
            run_slab_preprocessor(doc, energyplus=mock_config)
        assert exc_info.value.preprocessor == "Slab"
        assert exc_info.value.exit_code == 0


class TestBasementFatalMessage:
    """Verify run_basement_preprocessor detects fatal preprocessor messages."""

    def test_raises_on_basement_fatal(self, mock_config: EnergyPlusConfig) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Basement:SimParameters", "", {}, validate=False)
        doc.add("GroundHeatTransfer:Control", "", {"run_basement_preprocessor": "Yes"}, validate=False)

        def fake_run(cmd: list[str], **kwargs: object) -> MagicMock:
            cwd = Path(str(kwargs.get("cwd", "")))
            exe_name = _command_name(cmd)
            if exe_name == "ExpandObjects":
                (cwd / "expanded.idf").write_text("Version, 24.1;\n")
                (cwd / "BasementGHTIn.idf").write_text("! input\n")
            elif exe_name == "Basement":
                (cwd / "EPObjects.TXT").write_text(
                    "Output:PreprocessorMessage,GroundTempCalc - Basement,Fatal,No in.epw file found;\n"
                )
            result = MagicMock()
            result.returncode = 0
            result.stdout = ""
            result.stderr = "STOP GroundTempCalc Terminated--Error(s) Detected.\n"
            return result

        with (
            patch("idfkit.simulation.expand.run_process", side_effect=fake_run),
            pytest.raises(ExpandObjectsError, match="fatal error") as exc_info,
        ):
            run_basement_preprocessor(doc, energyplus=mock_config)
        assert exc_info.value.preprocessor == "Basement"
        assert exc_info.value.exit_code == 0


class TestGroundPreprocessorExpandObjectsFatal:
    """run_slab_preprocessor and run_basement_preprocessor raise on an ExpandObjects fatal message."""

    _EXPANDED = (
        "Version, 24.1;\n\n"
        "Output:PreprocessorMessage,\n"
        "  ExpandObjects,                                           !- Preprocessor Name\n"
        "  Fatal,                                                   !- Error Severity\n"
        "  Could not find air handler AHU-9;                        !- message line\n"
    )

    @staticmethod
    def _fake_run(ght_file: str, calls: list[str]) -> Callable[..., MagicMock]:
        def side_effect(cmd: list[str], **kwargs: object) -> MagicMock:
            cwd = Path(str(kwargs.get("cwd", "")))
            name = _command_name(cmd)
            calls.append(name)
            if name == "ExpandObjects":
                (cwd / "expanded.idf").write_text(TestGroundPreprocessorExpandObjectsFatal._EXPANDED)
                (cwd / ght_file).write_text("! input\n")
            result = MagicMock()
            result.returncode = 0
            result.stdout = ""
            result.stderr = ""
            return result

        return side_effect

    def test_slab(self, mock_config: EnergyPlusConfig) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Slab:Materials", "", {}, validate=False)
        doc.add("GroundHeatTransfer:Control", "", {"run_slab_preprocessor": "Yes"}, validate=False)
        calls: list[str] = []

        with (
            patch("idfkit.simulation.expand.run_process", side_effect=self._fake_run("GHTIn.idf", calls)),
            pytest.raises(ExpandObjectsError, match="Could not find air handler AHU-9") as exc_info,
        ):
            run_slab_preprocessor(doc, energyplus=mock_config)
        assert exc_info.value.preprocessor == "ExpandObjects"
        assert calls == ["ExpandObjects"]

    def test_basement(self, mock_config: EnergyPlusConfig) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Basement:SimParameters", "", {}, validate=False)
        doc.add("GroundHeatTransfer:Control", "", {"run_basement_preprocessor": "Yes"}, validate=False)
        calls: list[str] = []

        with (
            patch("idfkit.simulation.expand.run_process", side_effect=self._fake_run("BasementGHTIn.idf", calls)),
            pytest.raises(ExpandObjectsError, match="Could not find air handler AHU-9") as exc_info,
        ):
            run_basement_preprocessor(doc, energyplus=mock_config)
        assert exc_info.value.preprocessor == "ExpandObjects"
        assert calls == ["ExpandObjects"]


# ---------------------------------------------------------------------------
# run_slab_preprocessor tests
# ---------------------------------------------------------------------------


class TestRunSlabPreprocessor:
    def test_skips_when_no_slab_objects(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Office", {"x_origin": 0.0})

        with patch("idfkit.simulation.expand.run_process") as mock_run:
            result = run_slab_preprocessor(doc)

        mock_run.assert_not_called()
        assert result is not doc
        assert "Zone" in result

    def test_runs_expand_then_slab(self, mock_config: EnergyPlusConfig) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Slab:Materials", "", {}, validate=False)
        doc.add("GroundHeatTransfer:Slab:BldgProps", "", {}, validate=False)
        doc.add("GroundHeatTransfer:Control", "", {"run_slab_preprocessor": "Yes"}, validate=False)
        doc.add("Zone", "Office", {"x_origin": 0.0})

        calls: list[str] = []

        def fake_run(cmd: list[str], **kwargs: object) -> MagicMock:
            cwd = Path(str(kwargs.get("cwd", "")))
            exe_name = _command_name(cmd)
            calls.append(exe_name)

            if exe_name == "ExpandObjects":
                (cwd / "expanded.idf").write_text("Version, 24.1;\n\nZone,\n  Office;\n")
                (cwd / "GHTIn.idf").write_text("! slab input extracted\n")
            elif exe_name == "Slab":
                (cwd / "SLABSurfaceTemps.TXT").write_text(
                    "Site:GroundTemperature:BuildingSurface,\n  18, 18, 18, 18, 18, 18, 18, 18, 18, 18, 18, 18;\n"
                )

            result = MagicMock()
            result.returncode = 0
            result.stdout = ""
            result.stderr = ""
            return result

        with patch("idfkit.simulation.expand.run_process", side_effect=fake_run):
            expanded = run_slab_preprocessor(doc, energyplus=mock_config)

        assert calls == ["ExpandObjects", "Slab"]
        assert "Site:GroundTemperature:BuildingSurface" in expanded
        assert expanded.filepath is None

    def test_raises_when_ght_input_missing(self, mock_config: EnergyPlusConfig) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Slab:Materials", "", {}, validate=False)

        with (
            patch("idfkit.simulation.expand.run_process", side_effect=_fake_expand_run()),
            pytest.raises(ExpandObjectsError, match=r"did not produce GHTIn\.idf") as exc_info,
        ):
            run_slab_preprocessor(doc, energyplus=mock_config)
        assert exc_info.value.preprocessor == "ExpandObjects"

    def test_raises_when_slab_exe_missing(self, tmp_path: Path) -> None:
        exe = tmp_path / "energyplus"
        exe.touch()
        idd = tmp_path / "Energy+.idd"
        idd.write_text("!IDD_Version 24.1.0\n")
        expand_exe = tmp_path / _exe("ExpandObjects")
        expand_exe.touch()
        # No PreProcess/GrndTempCalc/Slab
        config = EnergyPlusConfig(executable=exe, version=(24, 1, 0), install_dir=tmp_path, idd_path=idd)

        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Slab:Materials", "", {}, validate=False)

        def fake_run(cmd: list[str], **kwargs: object) -> MagicMock:
            cwd = Path(str(kwargs.get("cwd", "")))
            (cwd / "expanded.idf").write_text("Version, 24.1;\n")
            (cwd / "GHTIn.idf").write_text("! input\n")
            result = MagicMock()
            result.returncode = 0
            result.stdout = ""
            result.stderr = ""
            return result

        with (
            patch("idfkit.simulation.expand.run_process", side_effect=fake_run),
            pytest.raises(ExpandObjectsError, match="Slab preprocessor not found") as exc_info,
        ):
            run_slab_preprocessor(doc, energyplus=config)
        assert exc_info.value.preprocessor == "Slab"

    def test_copies_idds_to_run_dir(self, mock_config: EnergyPlusConfig) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Slab:Materials", "", {}, validate=False)

        idd_copied: list[str] = []

        original_copy2 = shutil.copy2

        def track_copy(src: object, dst: object) -> object:
            idd_copied.append(str(dst))
            return original_copy2(src, dst)  # type: ignore[arg-type]

        def fake_run(cmd: list[str], **kwargs: object) -> MagicMock:
            cwd = Path(str(kwargs.get("cwd", "")))
            exe_name = _command_name(cmd)
            if exe_name == "ExpandObjects":
                (cwd / "expanded.idf").write_text("Version, 24.1;\n")
                (cwd / "GHTIn.idf").write_text("! input\n")
            elif exe_name == "Slab":
                (cwd / "SLABSurfaceTemps.TXT").write_text("! temps\n")
            result = MagicMock()
            result.returncode = 0
            result.stdout = ""
            result.stderr = ""
            return result

        with (
            patch("idfkit.simulation.expand.run_process", side_effect=fake_run),
            patch("idfkit.simulation.expand.shutil.copy2", side_effect=track_copy),
        ):
            run_slab_preprocessor(doc, energyplus=mock_config)

        # Energy+.idd for ExpandObjects + SlabGHT.idd for Slab
        # (idd_copied is populated during execution, before cleanup)
        assert len(idd_copied) == 2
        idd_names = [Path(p).name for p in idd_copied]
        assert "Energy+.idd" in idd_names
        assert "SlabGHT.idd" in idd_names

    def test_weather_file_copied(self, mock_config: EnergyPlusConfig, tmp_path: Path) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Slab:Materials", "", {}, validate=False)

        epw = tmp_path / "test.epw"
        epw.write_text("LOCATION,Chicago\n")

        epw_checks: list[tuple[bool, str]] = []

        def fake_run(cmd: list[str], **kwargs: object) -> MagicMock:
            cwd = Path(str(kwargs.get("cwd", "")))
            exe_name = _command_name(cmd)
            if exe_name == "ExpandObjects":
                # Check weather file during execution, before cleanup
                epw_path = cwd / "in.epw"
                epw_checks.append((epw_path.is_file(), epw_path.read_text() if epw_path.is_file() else ""))
                (cwd / "expanded.idf").write_text("Version, 24.1;\n")
                (cwd / "GHTIn.idf").write_text("! input\n")
            elif exe_name == "Slab":
                (cwd / "SLABSurfaceTemps.TXT").write_text("! temps\n")
            result = MagicMock()
            result.returncode = 0
            result.stdout = ""
            result.stderr = ""
            return result

        with patch("idfkit.simulation.expand.run_process", side_effect=fake_run):
            run_slab_preprocessor(doc, energyplus=mock_config, weather=epw)

        assert len(epw_checks) == 1
        assert epw_checks[0][0] is True
        assert epw_checks[0][1] == "LOCATION,Chicago\n"

    def test_raises_on_slab_crash(self, mock_config: EnergyPlusConfig) -> None:
        """Slab SIGSEGV (exit code 139) with empty output files is caught."""
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Slab:Materials", "", {}, validate=False)
        doc.add("GroundHeatTransfer:Control", "", {"run_slab_preprocessor": "Yes"}, validate=False)

        def fake_run(cmd: list[str], **kwargs: object) -> MagicMock:
            cwd = Path(str(kwargs.get("cwd", "")))
            exe_name = _command_name(cmd)
            if exe_name == "ExpandObjects":
                (cwd / "expanded.idf").write_text("Version, 24.1;\n")
                (cwd / "GHTIn.idf").write_text("! input\n")
            elif exe_name == "Slab":
                # Simulate SIGSEGV: empty output file, non-zero exit code
                (cwd / "SLABSurfaceTemps.TXT").write_text("")
            result = MagicMock()
            result.returncode = 0 if exe_name == "ExpandObjects" else 139
            result.stdout = ""
            result.stderr = "Segmentation fault\n" if exe_name == "Slab" else ""
            return result

        with (
            patch("idfkit.simulation.expand.run_process", side_effect=fake_run),
            pytest.raises(ExpandObjectsError, match="crashed with exit code 139") as exc_info,
        ):
            run_slab_preprocessor(doc, energyplus=mock_config)
        assert exc_info.value.preprocessor == "Slab"
        assert exc_info.value.exit_code == 139

    def test_raises_on_empty_slab_output(self, mock_config: EnergyPlusConfig) -> None:
        """Slab solver failure producing empty output file is caught."""
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Slab:Materials", "", {}, validate=False)
        doc.add("GroundHeatTransfer:Control", "", {"run_slab_preprocessor": "Yes"}, validate=False)

        def fake_run(cmd: list[str], **kwargs: object) -> MagicMock:
            cwd = Path(str(kwargs.get("cwd", "")))
            exe_name = _command_name(cmd)
            if exe_name == "ExpandObjects":
                (cwd / "expanded.idf").write_text("Version, 24.1;\n")
                (cwd / "GHTIn.idf").write_text("! input\n")
            elif exe_name == "Slab":
                # Solver failure: exit code 0, but empty output
                (cwd / "SLABSurfaceTemps.TXT").write_text("")
            result = MagicMock()
            result.returncode = 0
            result.stdout = ""
            result.stderr = ""
            return result

        with (
            patch("idfkit.simulation.expand.run_process", side_effect=fake_run),
            pytest.raises(ExpandObjectsError, match="empty output file") as exc_info,
        ):
            run_slab_preprocessor(doc, energyplus=mock_config)
        assert exc_info.value.preprocessor == "Slab"


# ---------------------------------------------------------------------------
# run_basement_preprocessor tests
# ---------------------------------------------------------------------------


class TestRunBasementPreprocessor:
    def test_skips_when_no_basement_objects(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Office", {"x_origin": 0.0})

        with patch("idfkit.simulation.expand.run_process") as mock_run:
            result = run_basement_preprocessor(doc)

        mock_run.assert_not_called()
        assert result is not doc

    def test_runs_expand_then_basement(self, mock_config: EnergyPlusConfig) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Basement:SimParameters", "", {}, validate=False)
        doc.add("GroundHeatTransfer:Control", "", {"run_basement_preprocessor": "Yes"}, validate=False)
        doc.add("Zone", "Office", {"x_origin": 0.0})

        calls: list[str] = []

        def fake_run(cmd: list[str], **kwargs: object) -> MagicMock:
            cwd = Path(str(kwargs.get("cwd", "")))
            exe_name = _command_name(cmd)
            calls.append(exe_name)

            if exe_name == "ExpandObjects":
                (cwd / "expanded.idf").write_text("Version, 24.1;\n\nZone,\n  Office;\n")
                (cwd / "BasementGHTIn.idf").write_text("! basement input extracted\n")
            elif exe_name == "Basement":
                (cwd / "EPObjects.TXT").write_text(
                    "Site:GroundTemperature:BuildingSurface,\n  16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16;\n"
                )

            result = MagicMock()
            result.returncode = 0
            result.stdout = ""
            result.stderr = ""
            return result

        with patch("idfkit.simulation.expand.run_process", side_effect=fake_run):
            expanded = run_basement_preprocessor(doc, energyplus=mock_config)

        assert calls == ["ExpandObjects", "Basement"]
        assert "Site:GroundTemperature:BuildingSurface" in expanded
        assert expanded.filepath is None

    def test_raises_when_basement_input_missing(self, mock_config: EnergyPlusConfig) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Basement:SimParameters", "", {}, validate=False)

        with (
            patch("idfkit.simulation.expand.run_process", side_effect=_fake_expand_run()),
            pytest.raises(ExpandObjectsError, match=r"did not produce BasementGHTIn\.idf") as exc_info,
        ):
            run_basement_preprocessor(doc, energyplus=mock_config)
        assert exc_info.value.preprocessor == "ExpandObjects"

    def test_weather_file_copied(self, mock_config: EnergyPlusConfig, tmp_path: Path) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Basement:SimParameters", "", {}, validate=False)
        doc.add("GroundHeatTransfer:Control", "", {"run_basement_preprocessor": "Yes"}, validate=False)
        doc.add("Zone", "Office", {"x_origin": 0.0})

        epw = tmp_path / "test.epw"
        epw.write_text("LOCATION,Chicago\n")

        epw_checks: list[bool] = []

        def fake_run(cmd: list[str], **kwargs: object) -> MagicMock:
            cwd = Path(str(kwargs.get("cwd", "")))
            exe_name = _command_name(cmd)
            if exe_name == "ExpandObjects":
                # Check weather file during execution, before cleanup
                epw_checks.append((cwd / "in.epw").is_file())
                (cwd / "expanded.idf").write_text("Version, 24.1;\n\nZone,\n  Office;\n")
                (cwd / "BasementGHTIn.idf").write_text("! basement input extracted\n")
            elif exe_name == "Basement":
                (cwd / "EPObjects.TXT").write_text(
                    "Site:GroundTemperature:BuildingSurface,\n  16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16;\n"
                )
            result = MagicMock()
            result.returncode = 0
            result.stdout = ""
            result.stderr = ""
            return result

        with patch("idfkit.simulation.expand.run_process", side_effect=fake_run):
            expanded = run_basement_preprocessor(doc, energyplus=mock_config, weather=epw)

        assert len(epw_checks) == 1
        assert epw_checks[0] is True
        assert "Site:GroundTemperature:BuildingSurface" in expanded
        assert expanded.filepath is None

    def test_raises_when_weather_file_missing(self, mock_config: EnergyPlusConfig, tmp_path: Path) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Basement:SimParameters", "", {}, validate=False)

        with pytest.raises(ExpandObjectsError, match="Weather file not found"):
            run_basement_preprocessor(doc, energyplus=mock_config, weather=tmp_path / "nonexistent.epw")

    def test_raises_on_basement_crash(self, mock_config: EnergyPlusConfig) -> None:
        """Basement crash (non-zero exit code) is caught."""
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Basement:SimParameters", "", {}, validate=False)
        doc.add("GroundHeatTransfer:Control", "", {"run_basement_preprocessor": "Yes"}, validate=False)

        def fake_run(cmd: list[str], **kwargs: object) -> MagicMock:
            cwd = Path(str(kwargs.get("cwd", "")))
            exe_name = _command_name(cmd)
            if exe_name == "ExpandObjects":
                (cwd / "expanded.idf").write_text("Version, 24.1;\n")
                (cwd / "BasementGHTIn.idf").write_text("! input\n")
            elif exe_name == "Basement":
                (cwd / "EPObjects.TXT").write_text("")
            result = MagicMock()
            result.returncode = 0 if exe_name == "ExpandObjects" else 134
            result.stdout = ""
            result.stderr = "Aborted\n" if exe_name == "Basement" else ""
            return result

        with (
            patch("idfkit.simulation.expand.run_process", side_effect=fake_run),
            pytest.raises(ExpandObjectsError, match="crashed with exit code 134") as exc_info,
        ):
            run_basement_preprocessor(doc, energyplus=mock_config)
        assert exc_info.value.preprocessor == "Basement"
        assert exc_info.value.exit_code == 134

    def test_raises_on_empty_basement_output(self, mock_config: EnergyPlusConfig) -> None:
        """Basement solver non-convergence producing empty EPObjects.TXT is caught."""
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Basement:SimParameters", "", {}, validate=False)
        doc.add("GroundHeatTransfer:Control", "", {"run_basement_preprocessor": "Yes"}, validate=False)

        def fake_run(cmd: list[str], **kwargs: object) -> MagicMock:
            cwd = Path(str(kwargs.get("cwd", "")))
            exe_name = _command_name(cmd)
            if exe_name == "ExpandObjects":
                (cwd / "expanded.idf").write_text("Version, 24.1;\n")
                (cwd / "BasementGHTIn.idf").write_text("! input\n")
            elif exe_name == "Basement":
                # Solver non-convergence: exit 0, empty output
                (cwd / "EPObjects.TXT").write_text("")
            result = MagicMock()
            result.returncode = 0
            result.stdout = "1-D solution has not converged\nIYR=MAXYR-1, PROGRAM TERMINATED\n"
            result.stderr = ""
            return result

        with (
            patch("idfkit.simulation.expand.run_process", side_effect=fake_run),
            pytest.raises(ExpandObjectsError, match="empty output file") as exc_info,
        ):
            run_basement_preprocessor(doc, energyplus=mock_config)
        assert exc_info.value.preprocessor == "Basement"
        assert exc_info.value.exit_code == 0

    def test_raises_when_basement_exe_missing(self, tmp_path: Path) -> None:
        exe = tmp_path / "energyplus"
        exe.touch()
        idd = tmp_path / "Energy+.idd"
        idd.write_text("!IDD_Version 24.1.0\n")
        expand_exe = tmp_path / _exe("ExpandObjects")
        expand_exe.touch()
        config = EnergyPlusConfig(executable=exe, version=(24, 1, 0), install_dir=tmp_path, idd_path=idd)

        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Basement:SimParameters", "", {}, validate=False)

        def fake_run(cmd: list[str], **kwargs: object) -> MagicMock:
            cwd = Path(str(kwargs.get("cwd", "")))
            (cwd / "expanded.idf").write_text("Version, 24.1;\n")
            (cwd / "BasementGHTIn.idf").write_text("! input\n")
            result = MagicMock()
            result.returncode = 0
            result.stdout = ""
            result.stderr = ""
            return result

        with (
            patch("idfkit.simulation.expand.run_process", side_effect=fake_run),
            pytest.raises(ExpandObjectsError, match="Basement preprocessor not found") as exc_info,
        ):
            run_basement_preprocessor(doc, energyplus=config)
        assert exc_info.value.preprocessor == "Basement"


# ---------------------------------------------------------------------------
# run_preprocessing tests
# ---------------------------------------------------------------------------


class TestRunPreprocessing:
    """Tests for run_preprocessing used by simulate()."""

    def test_runs_slab_when_ght_input_produced(self, mock_config: EnergyPlusConfig, tmp_path: Path) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Slab:Materials", "", {}, validate=False)
        doc.add("GroundHeatTransfer:Control", "", {"run_slab_preprocessor": "Yes"}, validate=False)
        doc.add("Zone", "Office", {"x_origin": 0.0})

        epw = tmp_path / "weather.epw"
        epw.write_text("LOCATION,Chicago\n")

        calls: list[str] = []

        def fake_run(cmd: list[str], **kwargs: object) -> MagicMock:
            cwd = Path(str(kwargs.get("cwd", "")))
            exe_name = _command_name(cmd)
            calls.append(exe_name)
            if exe_name == "ExpandObjects":
                (cwd / "expanded.idf").write_text("Version, 24.1;\n\nZone,\n  Office;\n")
                (cwd / "GHTIn.idf").write_text("! slab input\n")
            elif exe_name == "Slab":
                (cwd / "SLABSurfaceTemps.TXT").write_text(
                    "Site:GroundTemperature:BuildingSurface,\n  18, 18, 18, 18, 18, 18, 18, 18, 18, 18, 18, 18;\n"
                )
            result = MagicMock()
            result.returncode = 0
            result.stdout = ""
            result.stderr = ""
            return result

        with patch("idfkit.simulation.expand.run_process", side_effect=fake_run):
            expanded = run_preprocessing(doc, energyplus=mock_config, weather=epw, timeout=120.0)

        assert calls == ["ExpandObjects", "Slab"]
        assert "Site:GroundTemperature:BuildingSurface" in expanded
        assert expanded.filepath is None

    def test_runs_basement_when_ght_input_produced(self, mock_config: EnergyPlusConfig, tmp_path: Path) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Basement:SimParameters", "", {}, validate=False)
        doc.add("GroundHeatTransfer:Control", "", {"run_basement_preprocessor": "Yes"}, validate=False)
        doc.add("Zone", "Office", {"x_origin": 0.0})

        epw = tmp_path / "weather.epw"
        epw.write_text("LOCATION,Chicago\n")

        calls: list[str] = []

        def fake_run(cmd: list[str], **kwargs: object) -> MagicMock:
            cwd = Path(str(kwargs.get("cwd", "")))
            exe_name = _command_name(cmd)
            calls.append(exe_name)
            if exe_name == "ExpandObjects":
                (cwd / "expanded.idf").write_text("Version, 24.1;\n\nZone,\n  Office;\n")
                (cwd / "BasementGHTIn.idf").write_text("! basement input\n")
            elif exe_name == "Basement":
                (cwd / "EPObjects.TXT").write_text(
                    "Site:GroundTemperature:BuildingSurface,\n  16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16, 16;\n"
                )
            result = MagicMock()
            result.returncode = 0
            result.stdout = ""
            result.stderr = ""
            return result

        with patch("idfkit.simulation.expand.run_process", side_effect=fake_run):
            expanded = run_preprocessing(doc, energyplus=mock_config, weather=epw, timeout=120.0)

        assert calls == ["ExpandObjects", "Basement"]
        assert "Site:GroundTemperature:BuildingSurface" in expanded
        assert expanded.filepath is None

    def test_runs_both_slab_and_basement(self, mock_config: EnergyPlusConfig, tmp_path: Path) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Slab:Materials", "", {}, validate=False)
        doc.add("GroundHeatTransfer:Basement:SimParameters", "", {}, validate=False)
        doc.add(
            "GroundHeatTransfer:Control",
            "",
            {"run_slab_preprocessor": "Yes", "run_basement_preprocessor": "Yes"},
            validate=False,
        )
        doc.add("Zone", "Office", {"x_origin": 0.0})

        epw = tmp_path / "weather.epw"
        epw.write_text("LOCATION,Chicago\n")

        calls: list[str] = []

        def fake_run(cmd: list[str], **kwargs: object) -> MagicMock:
            cwd = Path(str(kwargs.get("cwd", "")))
            exe_name = _command_name(cmd)
            calls.append(exe_name)
            if exe_name == "ExpandObjects":
                (cwd / "expanded.idf").write_text("Version, 24.1;\n\nZone,\n  Office;\n")
                (cwd / "GHTIn.idf").write_text("! slab input\n")
                (cwd / "BasementGHTIn.idf").write_text("! basement input\n")
            elif exe_name == "Slab":
                (cwd / "SLABSurfaceTemps.TXT").write_text("! slab temps\n")
            elif exe_name == "Basement":
                (cwd / "EPObjects.TXT").write_text("! basement temps\n")
            result = MagicMock()
            result.returncode = 0
            result.stdout = ""
            result.stderr = ""
            return result

        with patch("idfkit.simulation.expand.run_process", side_effect=fake_run):
            run_preprocessing(doc, energyplus=mock_config, weather=epw, timeout=120.0)

        assert calls == ["ExpandObjects", "Slab", "Basement"]

    def test_leaves_an_expandobjects_fatal_to_the_simulation(self, mock_config: EnergyPlusConfig) -> None:
        """``simulate()`` runs through here and reports a failed run in its result, not by raising."""
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Control", "", {"run_slab_preprocessor": "No"}, validate=False)
        expanded = "Version, 24.1;\n\nOutput:PreprocessorMessage, ExpandObjects, Fatal, Slab not run;\n"

        with patch("idfkit.simulation.expand.run_process", side_effect=_fake_expand_run(expanded)):
            result = run_preprocessing(doc, energyplus=mock_config)

        assert len(result["Output:PreprocessorMessage"]) == 1

    def test_skips_slab_when_ght_input_not_produced(self, mock_config: EnergyPlusConfig, tmp_path: Path) -> None:
        """When ExpandObjects doesn't produce GHTIn.idf (control=No), Slab is skipped."""
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Slab:Materials", "", {}, validate=False)
        doc.add("GroundHeatTransfer:Control", "", {"run_slab_preprocessor": "No"}, validate=False)
        doc.add("Zone", "Office", {"x_origin": 0.0})

        epw = tmp_path / "weather.epw"
        epw.write_text("LOCATION,Chicago\n")

        calls: list[str] = []

        def fake_run(cmd: list[str], **kwargs: object) -> MagicMock:
            cwd = Path(str(kwargs.get("cwd", "")))
            exe_name = _command_name(cmd)
            calls.append(exe_name)
            if exe_name == "ExpandObjects":
                # No GHTIn.idf produced (run_slab_preprocessor=No)
                (cwd / "expanded.idf").write_text("Version, 24.1;\n\nZone,\n  Office;\n")
            result = MagicMock()
            result.returncode = 0
            result.stdout = ""
            result.stderr = ""
            return result

        with patch("idfkit.simulation.expand.run_process", side_effect=fake_run):
            run_preprocessing(doc, energyplus=mock_config, weather=epw, timeout=120.0)

        assert calls == ["ExpandObjects"]

    def test_expand_objects_only_when_no_ght_inputs(self, mock_config: EnergyPlusConfig, tmp_path: Path) -> None:
        """When model has HVACTemplate but no GHT objects, only ExpandObjects runs."""
        doc = new_document(version=(24, 1, 0))
        doc.add("HVACTemplate:Zone:IdealLoadsAirSystem", "", {"zone_name": "Office"}, validate=False)
        doc.add("Zone", "Office", {"x_origin": 0.0})

        epw = tmp_path / "weather.epw"
        epw.write_text("LOCATION,Chicago\n")

        calls: list[str] = []

        def fake_run(cmd: list[str], **kwargs: object) -> MagicMock:
            cwd = Path(str(kwargs.get("cwd", "")))
            exe_name = _command_name(cmd)
            calls.append(exe_name)
            if exe_name == "ExpandObjects":
                (cwd / "expanded.idf").write_text("Version, 24.1;\n\nZone,\n  Office;\n")
            result = MagicMock()
            result.returncode = 0
            result.stdout = ""
            result.stderr = ""
            return result

        with patch("idfkit.simulation.expand.run_process", side_effect=fake_run):
            run_preprocessing(doc, energyplus=mock_config, weather=epw, timeout=120.0)

        assert calls == ["ExpandObjects"]


# ---------------------------------------------------------------------------
# EnergyPlusConfig property tests
# ---------------------------------------------------------------------------


class TestConfigProperties:
    def test_slab_exe(self, mock_config: EnergyPlusConfig) -> None:
        assert mock_config.slab_exe is not None
        assert mock_config.slab_exe.name == _exe("Slab")

    def test_slab_idd(self, mock_config: EnergyPlusConfig) -> None:
        assert mock_config.slab_idd is not None
        assert mock_config.slab_idd.name == "SlabGHT.idd"

    def test_basement_exe(self, mock_config: EnergyPlusConfig) -> None:
        assert mock_config.basement_exe is not None
        assert mock_config.basement_exe.name == _exe("Basement")

    def test_basement_idd(self, mock_config: EnergyPlusConfig) -> None:
        assert mock_config.basement_idd is not None
        assert mock_config.basement_idd.name == "BasementGHT.idd"

    def test_missing_preprocessors(self, tmp_path: Path) -> None:
        exe = tmp_path / "energyplus"
        exe.touch()
        idd = tmp_path / "Energy+.idd"
        idd.write_text("!IDD_Version 24.1.0\n")
        config = EnergyPlusConfig(executable=exe, version=(24, 1, 0), install_dir=tmp_path, idd_path=idd)

        assert config.slab_exe is None
        assert config.slab_idd is None
        assert config.basement_exe is None
        assert config.basement_idd is None


class TestEnabledGroundHeatObjectTypes:
    """enabled_ground_heat_object_types honours GroundHeatTransfer:Control."""

    @pytest.mark.parametrize(
        ("slab", "basement", "expected"),
        [
            ("Yes", "Yes", ["GroundHeatTransfer:Basement:SimParameters", "GroundHeatTransfer:Slab:Materials"]),
            ("yes", "No", ["GroundHeatTransfer:Slab:Materials"]),
            ("No", "Yes", ["GroundHeatTransfer:Basement:SimParameters"]),
            ("No", "No", []),
            ("", "", []),
            (None, None, []),
        ],
        ids=["both", "slab-lowercase", "basement", "neither", "blank", "control-absent"],
    )
    def test_enabled_types(self, slab: str | None, basement: str | None, expected: list[str]) -> None:
        from conftest import ground_heat_model

        from idfkit.simulation.expand import enabled_ground_heat_object_types

        assert enabled_ground_heat_object_types(ground_heat_model(slab=slab, basement=basement)) == expected


class TestDetectionAtEveryVersion:
    """The preprocessors are found at every supported version.

    The epJSON schemas EnergyPlus shipped before 9.5 record no IDD ``group``, so detecting templates and
    ground heat-transfer objects by group alone found none at 8.9-9.4: ``expand_objects`` returned the
    model unexpanded and ``simulate()`` skipped the Slab and Basement preprocessors.
    """

    @pytest.mark.parametrize("version", ENERGYPLUS_VERSIONS, ids=lambda v: ".".join(map(str, v)))
    def test_hvac_templates_need_expansion(self, version: tuple[int, int, int]) -> None:
        doc = new_document(version=version)
        doc.add("HVACTemplate:Thermostat", "T", constant_heating_setpoint=20.0, constant_cooling_setpoint=24.0)

        assert _needs_expansion(doc) is True
        assert needs_ground_heat_preprocessing(doc) is False

    @pytest.mark.parametrize("version", ENERGYPLUS_VERSIONS, ids=lambda v: ".".join(map(str, v)))
    def test_ground_heat_objects_need_preprocessing(self, version: tuple[int, int, int]) -> None:
        from idfkit.simulation.expand import enabled_ground_heat_object_types

        doc = new_document(version=version)
        doc.add("GroundHeatTransfer:Control", "Control", run_basement_preprocessor="No", run_slab_preprocessor="Yes")
        doc.add("GroundHeatTransfer:Slab:Materials", "", {}, validate=False)
        doc.add("GroundHeatTransfer:Basement:SimParameters", "", {}, validate=False)

        assert _needs_expansion(doc) is False
        assert _has_slab_objects(doc) is True
        assert _has_basement_objects(doc) is True
        assert needs_ground_heat_preprocessing(doc) is True
        assert enabled_ground_heat_object_types(doc) == ["GroundHeatTransfer:Slab:Materials"]
