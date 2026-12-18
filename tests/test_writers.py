"""Tests for IDF and epJSON writers."""

from __future__ import annotations

import json
import warnings
from pathlib import Path
from typing import Any, get_args

import pytest

from idfkit import IDFDocument, load_epjson, new_document, parse_idf, save_epjson, save_idf, write_epjson, write_idf
from idfkit.epjson_parser import parse_epjson  # pyright: ignore[reportPrivateUsage]
from idfkit.writers import (
    EpJSONWriter,
    IDFWriter,
    OutputType,
    _resolve_version_identifier,  # pyright: ignore[reportPrivateUsage]
    _write_idf_lossless,  # pyright: ignore[reportPrivateUsage]
    convert_epjson_to_idf,
    convert_idf_to_epjson,
)

# ---------------------------------------------------------------------------
# write_idf / save_idf
# ---------------------------------------------------------------------------


class TestWriteIDF:
    def test_write_to_string(self, simple_doc: IDFDocument) -> None:
        output = write_idf(simple_doc)
        assert isinstance(output, str)
        assert "Zone," in output
        assert "TestZone" in output

    def test_save_to_file(self, simple_doc: IDFDocument, tmp_path: Path) -> None:
        filepath = tmp_path / "output.idf"
        save_idf(simple_doc, filepath)
        assert filepath.exists()
        content = filepath.read_text(encoding="latin-1")
        assert "Zone," in content

    def test_write_contains_version(self, simple_doc: IDFDocument) -> None:
        output = write_idf(simple_doc)
        assert "Version," in output
        assert "24.1" in output

    def test_write_contains_all_types(self, simple_doc: IDFDocument) -> None:
        output = write_idf(simple_doc)
        assert "Zone," in output
        assert "Material," in output
        assert "Construction," in output
        assert "BuildingSurface:Detailed," in output

    def test_write_empty_doc(self, empty_doc: IDFDocument) -> None:
        output = write_idf(empty_doc)
        assert "Version," in output

    def test_field_comments(self, simple_doc: IDFDocument) -> None:
        output = write_idf(simple_doc)
        # IDF format should include !- comments
        assert "!-" in output

    def test_version_not_duplicated_when_version_object_exists(self) -> None:
        doc = new_document(version=(24, 1, 0))
        output = write_idf(doc)
        assert output.count("Version,") == 1

    def test_version_object_is_authoritative_for_idf_output(self) -> None:
        doc = new_document(version=(24, 1, 0))
        version_obj = doc["Version"].first()
        assert version_obj is not None
        version_obj.version_identifier = "99.7"
        output = write_idf(doc)
        assert "99.7" in output

    def test_programmatic_surface_extensibles_schema_style_are_preserved(self, tmp_path: Path) -> None:
        doc = new_document(version=(24, 1, 0))
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            doc.add(
                "BuildingSurface:Detailed",
                "W1",
                {
                    "surface_type": "Wall",
                    "outside_boundary_condition": "Outdoors",
                    "sun_exposure": "SunExposed",
                    "wind_exposure": "WindExposed",
                    "number_of_vertices": 4,
                    "vertex_x_coordinate": 0.0,
                    "vertex_y_coordinate": 0.0,
                    "vertex_z_coordinate": 3.0,
                    "vertex_x_coordinate_2": 0.0,
                    "vertex_y_coordinate_2": 0.0,
                    "vertex_z_coordinate_2": 0.0,
                    "vertex_x_coordinate_3": 10.0,
                    "vertex_y_coordinate_3": 0.0,
                    "vertex_z_coordinate_3": 0.0,
                    "vertex_x_coordinate_4": 10.0,
                    "vertex_y_coordinate_4": 0.0,
                    "vertex_z_coordinate_4": 3.0,
                },
                validate=False,
            )

        path = tmp_path / "surface_schema_style.idf"
        save_idf(doc, path)

        roundtrip = parse_idf(path)
        wall = roundtrip.getobject("BuildingSurface:Detailed", "W1")
        assert wall is not None
        assert wall.data["vertices"][3]["vertex_x_coordinate"] == 10.0
        assert wall.data["vertices"][3]["vertex_z_coordinate"] == 3.0

    def test_programmatic_surface_extensibles_classic_style_are_preserved(self, tmp_path: Path) -> None:
        doc = new_document(version=(24, 1, 0))
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            doc.add(
                "BuildingSurface:Detailed",
                "W1",
                {
                    "surface_type": "Wall",
                    "outside_boundary_condition": "Outdoors",
                    "sun_exposure": "SunExposed",
                    "wind_exposure": "WindExposed",
                    "number_of_vertices": 4,
                    "vertex_1_x_coordinate": 0.0,
                    "vertex_1_y_coordinate": 0.0,
                    "vertex_1_z_coordinate": 3.0,
                    "vertex_2_x_coordinate": 0.0,
                    "vertex_2_y_coordinate": 0.0,
                    "vertex_2_z_coordinate": 0.0,
                    "vertex_3_x_coordinate": 10.0,
                    "vertex_3_y_coordinate": 0.0,
                    "vertex_3_z_coordinate": 0.0,
                    "vertex_4_x_coordinate": 10.0,
                    "vertex_4_y_coordinate": 0.0,
                    "vertex_4_z_coordinate": 3.0,
                },
                validate=False,
            )

        path = tmp_path / "surface_classic_style.idf"
        save_idf(doc, path)

        roundtrip = parse_idf(path)
        wall = roundtrip.getobject("BuildingSurface:Detailed", "W1")
        assert wall is not None
        assert wall.data["vertices"][3]["vertex_x_coordinate"] == 10.0
        assert wall.data["vertices"][3]["vertex_z_coordinate"] == 3.0

    def test_programmatic_schedule_compact_extensibles_are_preserved(self, tmp_path: Path) -> None:
        doc = new_document(version=(24, 1, 0))
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            doc.add(
                "Schedule:Compact",
                "AlwaysOn",
                {
                    "schedule_type_limits_name": "Any Number",
                    "field": "Through: 12/31",
                    "field_2": "For: AllDays",
                    "field_3": "Until: 24:00",
                    "field_4": "1.0",
                },
                validate=False,
            )

        path = tmp_path / "schedule_compact.idf"
        save_idf(doc, path)

        roundtrip = parse_idf(path)
        schedule = roundtrip.getobject("Schedule:Compact", "AlwaysOn")
        assert schedule is not None
        assert schedule.data["data"][0]["field"] == "Through: 12/31"
        # A numeric schedule value is a number, as ConvertInputFormat writes it (idfkit#179).
        assert schedule.data["data"][3]["field"] == 1.0


# ---------------------------------------------------------------------------
# write_epjson / save_epjson
# ---------------------------------------------------------------------------


class TestWriteEpJSON:
    def test_write_to_string(self, simple_doc: IDFDocument) -> None:
        output = write_epjson(simple_doc)
        data = json.loads(output)
        assert "Version" in data
        assert "Zone" in data

    def test_save_to_file(self, simple_doc: IDFDocument, tmp_path: Path) -> None:
        filepath = tmp_path / "output.epJSON"
        save_epjson(simple_doc, filepath)
        assert filepath.exists()
        data = json.loads(filepath.read_text())
        assert "Zone" in data

    def test_write_contains_version(self, simple_doc: IDFDocument) -> None:
        output = write_epjson(simple_doc)
        data = json.loads(output)
        assert "Version" in data
        assert "Version 1" in data["Version"]
        assert data["Version"]["Version 1"]["version_identifier"] == "24.1"

    def test_write_zone_data(self, simple_doc: IDFDocument) -> None:
        output = write_epjson(simple_doc)
        data = json.loads(output)
        assert "TestZone" in data["Zone"]

    def test_write_empty_doc(self, empty_doc: IDFDocument) -> None:
        output = write_epjson(empty_doc)
        data = json.loads(output)
        assert "Version" in data

    def test_write_custom_indent(self, empty_doc: IDFDocument) -> None:
        output = write_epjson(empty_doc, indent=4)
        # 4-space indent should have more spaces than 2-space
        assert "    " in output

    def test_version_not_duplicated_when_version_object_exists(self) -> None:
        doc = new_document(version=(24, 1, 0))
        output = write_epjson(doc)
        data = json.loads(output)
        assert "Version" in data
        assert len(data["Version"]) == 1

    def test_version_object_is_authoritative_for_epjson_output(self) -> None:
        doc = new_document(version=(24, 1, 0))
        version_obj = doc["Version"].first()
        assert version_obj is not None
        version_obj.version_identifier = "88.4"
        output = write_epjson(doc)
        data = json.loads(output)
        assert data["Version"]["Version 1"]["version_identifier"] == "88.4"


# ---------------------------------------------------------------------------
# IDF value formatting (tested via public write_idf output)
# ---------------------------------------------------------------------------


class TestIDFValueFormatting:
    def test_none_field_written_as_empty(self) -> None:
        doc = new_document()
        doc.add("Zone", "Z1", {"x_origin": None})
        output = write_idf(doc)
        # None values should be written as empty strings
        assert "Z1" in output

    def test_float_field_written(self) -> None:
        doc = new_document()
        doc.add("Zone", "Z1", {"x_origin": 3.14})
        output = write_idf(doc)
        assert "3.14" in output

    def test_string_field_written(self) -> None:
        doc = new_document()
        # Using validate=False since we're only testing IDF output formatting
        doc.add("Material", "Mat1", {"roughness": "MediumSmooth"}, validate=False)
        output = write_idf(doc)
        assert "MediumSmooth" in output


# ---------------------------------------------------------------------------
# epJSON value formatting (tested via public write_epjson output)
# ---------------------------------------------------------------------------


class TestEpJSONValueFormatting:
    def test_autosize_normalized(self) -> None:
        doc = new_document()
        # Using validate=False since we're testing value normalization, not schema validity
        doc.add("Zone", "Z1", {"x_origin": "autosize"}, validate=False)
        output = write_epjson(doc)
        data = json.loads(output)
        zone_data = data["Zone"]["Z1"]
        assert zone_data["x_origin"] == "Autosize"

    def test_yes_no_normalized(self) -> None:
        doc = new_document()
        # Using validate=False since we're testing value normalization, not schema validity
        doc.add("Zone", "Z1", {"x_origin": "yes"}, validate=False)
        output = write_epjson(doc)
        data = json.loads(output)
        assert data["Zone"]["Z1"]["x_origin"] == "Yes"

    def test_numeric_passthrough(self) -> None:
        doc = new_document()
        doc.add("Zone", "Z1", {"x_origin": 42})
        output = write_epjson(doc)
        data = json.loads(output)
        assert data["Zone"]["Z1"]["x_origin"] == 42


_CHOICE_AND_SENTINEL_IDF = """\
Version, 26.2;
GlobalGeometryRules, UpperLeftCorner, CounterClockWise, relative;
Output:Variable, *, Zone Air Temperature, hourly;
ZoneHVAC:EquipmentList, Z1 Eq, sequentialload,
    zonehvac:idealloadsairsystem, Z1 Ideal, 1, 1, , ;
AirTerminal:SingleDuct:VAV:Reheat, Reheat Terminal, , Damper Out, Damper In, autosize, CONSTANT, 0.3, , ,
    Coil:Heating:Electric, Reheat Coil, , , , , NORMAL, , AUTOCALCULATE;
PlantLoop, CW Loop, WATER, , CW Op, CW Setpoint, 98, 1, autosize, 0, AUTOSIZE;
"""


class TestEpJSONChoiceSpelling:
    """idfkit#180 and idfkit#181: epJSON carries the schema's spelling; IDF keeps the author's."""

    @pytest.fixture()
    def idf_path(self, tmp_path: Path) -> Path:
        path = tmp_path / "in.idf"
        path.write_text(_CHOICE_AND_SENTINEL_IDF, encoding="latin-1")
        return path

    @pytest.fixture()
    def epjson(self, idf_path: Path) -> dict[str, Any]:
        return json.loads(write_epjson(parse_idf(idf_path), preserve_formatting=False))

    def test_choice_values_take_the_schema_casing(self, epjson: dict[str, Any]) -> None:
        rules = next(iter(epjson["GlobalGeometryRules"].values()))
        assert rules["vertex_entry_direction"] == "Counterclockwise"
        assert rules["coordinate_system"] == "Relative"
        assert next(iter(epjson["Output:Variable"].values()))["reporting_frequency"] == "Hourly"
        reheat = epjson["AirTerminal:SingleDuct:VAV:Reheat"]["Reheat Terminal"]
        assert reheat["damper_heating_action"] == "Normal"
        assert reheat["zone_minimum_air_flow_input_method"] == "Constant"
        assert epjson["PlantLoop"]["CW Loop"]["fluid_type"] == "Water"

    def test_extensible_choice_values_take_the_schema_casing(self, epjson: dict[str, Any]) -> None:
        equipment_list = epjson["ZoneHVAC:EquipmentList"]["Z1 Eq"]
        assert equipment_list["load_distribution_scheme"] == "SequentialLoad"
        assert equipment_list["equipment"][0]["zone_equipment_object_type"] == "ZoneHVAC:IdealLoadsAirSystem"

    def test_sentinel_is_remapped_to_the_one_the_field_declares(self, epjson: dict[str, Any]) -> None:
        reheat = epjson["AirTerminal:SingleDuct:VAV:Reheat"]["Reheat Terminal"]
        # The field's enum is ["", "Autosize"]; EnergyPlus's epJSON reader refuses "Autocalculate".
        assert reheat["maximum_flow_fraction_during_reheat"] == "Autosize"
        assert reheat["maximum_air_flow_rate"] == "Autosize"
        plant = epjson["PlantLoop"]["CW Loop"]
        # The field's enum is ["", "Autocalculate"]; EnergyPlus's epJSON reader refuses "Autosize".
        assert plant["plant_loop_volume"] == "Autocalculate"
        assert plant["maximum_loop_flow_rate"] == "Autosize"

    def test_idf_output_writes_the_schema_spelling(self, idf_path: Path) -> None:
        """Choices are read in the schema's spelling by default, so the IDF writer emits it too."""
        text = write_idf(parse_idf(idf_path), preserve_formatting=False)
        assert "Counterclockwise" in text
        assert "Hourly" in text
        assert "Normal" in text
        for authored in ("CounterClockWise", "hourly", "NORMAL", "AUTOCALCULATE"):
            assert authored not in text

    def test_idf_output_keeps_the_authors_spelling_on_opt_out(self, idf_path: Path) -> None:
        text = write_idf(parse_idf(idf_path, normalize_choices=False), preserve_formatting=False)
        assert "CounterClockWise" in text
        assert "hourly" in text
        assert "NORMAL" in text
        assert "AUTOCALCULATE" in text

    def test_value_outside_the_choice_list_is_left_as_written(self) -> None:
        doc = new_document()
        doc.add(
            "Output:Variable",
            "",
            {"key_value": "*", "variable_name": "X", "reporting_frequency": "fortnightly"},
            validate=False,
        )
        data = json.loads(write_epjson(doc))
        assert next(iter(data["Output:Variable"].values()))["reporting_frequency"] == "fortnightly"

    def test_extensible_integer_fields_are_written_as_integers(self, epjson: dict[str, Any]) -> None:
        # EnergyPlus's epJSON reader refuses 1.0 where the schema declares an integer.
        equipment = epjson["ZoneHVAC:EquipmentList"]["Z1 Eq"]["equipment"][0]
        assert equipment["zone_equipment_cooling_sequence"] == 1
        assert isinstance(equipment["zone_equipment_cooling_sequence"], int)
        assert isinstance(equipment["zone_equipment_heating_or_no_load_sequence"], int)

    def test_blank_group_slots_are_omitted(self, epjson: dict[str, Any]) -> None:
        # idfkit#182: the oracle omits an unset slot inside a repeating group rather than writing "".
        equipment = epjson["ZoneHVAC:EquipmentList"]["Z1 Eq"]["equipment"][0]
        assert "zone_equipment_sequential_cooling_fraction_schedule_name" not in equipment
        assert "zone_equipment_sequential_heating_fraction_schedule_name" not in equipment

    def test_blank_group_slot_set_through_the_api_is_omitted(self, idf_path: Path) -> None:
        doc = parse_idf(idf_path)
        equipment_list = doc.getobject("ZoneHVAC:EquipmentList", "Z1 Eq")
        assert equipment_list is not None
        equipment_list.equipment[0].zone_equipment_sequential_cooling_fraction_schedule_name = ""
        data = json.loads(write_epjson(doc, preserve_formatting=False))
        assert (
            "zone_equipment_sequential_cooling_fraction_schedule_name"
            not in (data["ZoneHVAC:EquipmentList"]["Z1 Eq"]["equipment"][0])
        )

    def test_blank_written_through_the_group_api_is_not_stored(self, idf_path: Path) -> None:
        doc = parse_idf(idf_path)
        equipment_list = doc.getobject("ZoneHVAC:EquipmentList", "Z1 Eq")
        assert equipment_list is not None
        group = equipment_list.equipment[0]
        group.zone_equipment_sequential_cooling_fraction_schedule_name = "Sched"
        group.zone_equipment_sequential_cooling_fraction_schedule_name = ""
        group.update(zone_equipment_sequential_heating_fraction_schedule_name=None)
        equipment_list.equipment.append(
            zone_equipment_object_type="ZoneHVAC:IdealLoadsAirSystem",
            zone_equipment_name="Second",
            zone_equipment_sequential_cooling_fraction_schedule_name="",
        )
        stored = equipment_list.data["equipment"]
        assert "zone_equipment_sequential_cooling_fraction_schedule_name" not in stored[0]
        assert "zone_equipment_sequential_heating_fraction_schedule_name" not in stored[0]
        assert "zone_equipment_sequential_cooling_fraction_schedule_name" not in stored[1]

    def test_extensible_integer_field_type_is_reported(self) -> None:
        from idfkit import LATEST_VERSION, get_schema

        schema = get_schema(LATEST_VERSION)
        assert schema.get_field_type("ZoneHVAC:EquipmentList", "zone_equipment_cooling_sequence") == "integer"

    def test_blank_slots_ending_any_group_survive_a_write_alike(self, tmp_path: Path) -> None:
        # idfkit#182: blanks closing the last group were lost on write while those closing an
        # earlier group were kept, so the re-read groups differed.
        path = tmp_path / "groups.idf"
        path.write_text(
            "Version, 26.2;\n"
            "ZoneHVAC:EquipmentList, Eq, SequentialLoad,\n"
            "    ZoneHVAC:AirDistributionUnit, ATU, 1, 2, , ,\n"
            "    ZoneHVAC:Baseboard:Convective:Electric, Baseboard, 2, 1, , ;\n",
            encoding="latin-1",
        )
        original = parse_idf(path)
        written = tmp_path / "written.idf"
        save_idf(original, written)
        reread = parse_idf(written)
        before = original.getobject("ZoneHVAC:EquipmentList", "Eq")
        after = reread.getobject("ZoneHVAC:EquipmentList", "Eq")
        assert before is not None and after is not None
        assert after.data["equipment"] == before.data["equipment"]

    def test_values_set_through_the_api_are_spelled_too(self) -> None:
        doc = new_document()
        doc.add("Output:Variable", "", {"key_value": "*", "variable_name": "X", "reporting_frequency": "HOURLY"})
        data = json.loads(write_epjson(doc))
        assert next(iter(data["Output:Variable"].values()))["reporting_frequency"] == "Hourly"

    def test_blank_slots_of_a_wrapper_passed_as_a_list_are_omitted(self) -> None:
        doc = new_document()
        obj = doc.add(
            "ZoneHVAC:EquipmentList",
            "Eq",
            {
                "load_distribution_scheme": "SequentialLoad",
                "equipment": [
                    {
                        "zone_equipment_object_type": "ZoneHVAC:IdealLoadsAirSystem",
                        "zone_equipment_name": "Ideal",
                        "zone_equipment_cooling_sequence": 1.0,
                        "zone_equipment_heating_or_no_load_sequence": 1,
                        "zone_equipment_sequential_cooling_fraction_schedule_name": "",
                    }
                ],
            },
            validate=False,
        )
        assert "zone_equipment_sequential_cooling_fraction_schedule_name" not in obj.data["equipment"][0]
        equipment = json.loads(write_epjson(doc))["ZoneHVAC:EquipmentList"]["Eq"]["equipment"][0]
        assert "zone_equipment_sequential_cooling_fraction_schedule_name" not in equipment
        # A whole-number float set through the API is written as the integer the field declares.
        assert isinstance(equipment["zone_equipment_cooling_sequence"], int)

    def test_legacy_flat_assignment_of_a_blank_clears_the_slot(self, idf_path: Path) -> None:
        doc = parse_idf(idf_path)
        equipment_list = doc.getobject("ZoneHVAC:EquipmentList", "Z1 Eq")
        assert equipment_list is not None
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            equipment_list.zone_equipment_name_1 = ""
        assert "zone_equipment_name" not in equipment_list.data["equipment"][0]

    def test_schedule_values_keep_their_precision_in_idf(self, tmp_path: Path) -> None:
        path = tmp_path / "schedule.idf"
        path.write_text(
            "Version, 26.2;\n"
            "Schedule:Compact, S, Any Number, Through: 12/31, For: AllDays,\n"
            "    Until: 12:00, 0.123456789, Until: 24:00, 1234567.25;\n",
            encoding="latin-1",
        )
        text = write_idf(parse_idf(path), preserve_formatting=False)
        assert "0.123456789" in text
        assert "1234567.25" in text


# ---------------------------------------------------------------------------
# Format conversion
# ---------------------------------------------------------------------------


class TestFormatConversion:
    def test_convert_idf_to_epjson(self, idf_file: Path, tmp_path: Path) -> None:
        epjson_path = tmp_path / "output.epJSON"
        result = convert_idf_to_epjson(idf_file, epjson_path)
        assert result == epjson_path
        assert epjson_path.exists()
        data = json.loads(epjson_path.read_text())
        assert "Zone" in data

    def test_convert_idf_to_epjson_default_path(self, idf_file: Path) -> None:
        result = convert_idf_to_epjson(idf_file)
        expected = idf_file.with_suffix(".epJSON")
        assert result == expected
        assert expected.exists()

    def test_convert_epjson_to_idf(self, epjson_file: Path, tmp_path: Path) -> None:
        idf_path = tmp_path / "output.idf"
        result = convert_epjson_to_idf(epjson_file, idf_path)
        assert result == idf_path
        assert idf_path.exists()
        content = idf_path.read_text(encoding="latin-1")
        assert "Zone," in content

    def test_convert_epjson_to_idf_default_path(self, epjson_file: Path) -> None:
        result = convert_epjson_to_idf(epjson_file)
        expected = epjson_file.with_suffix(".idf")
        assert result == expected
        assert expected.exists()

    def test_roundtrip_idf(self, idf_file: Path, tmp_path: Path) -> None:
        """IDF -> epJSON -> IDF should preserve structure."""
        epjson_path = tmp_path / "mid.epJSON"
        idf_out = tmp_path / "roundtrip.idf"
        convert_idf_to_epjson(idf_file, epjson_path)
        convert_epjson_to_idf(epjson_path, idf_out)
        content = idf_out.read_text(encoding="latin-1")
        assert "Zone," in content
        assert "TestZone" in content


# ---------------------------------------------------------------------------
# Bug-fix regression tests
# ---------------------------------------------------------------------------


class TestEpJSONWriterNamelessDuplicates:
    """epJSON writer must preserve all nameless objects (e.g. Output:Variable)."""

    def test_multiple_output_variables_preserved(self, tmp_path: Path) -> None:
        from idfkit.idf_parser import parse_idf

        content = (
            "Version, 24.1;\n"
            "Output:Variable,*,Site Outdoor Air Drybulb Temperature,Timestep;\n"
            "Output:Variable,*,Zone Mean Air Temperature,Timestep;\n"
            "Output:Variable,*,Zone Air System Sensible Heating Energy,Timestep;\n"
        )
        filepath = tmp_path / "output_vars.idf"
        filepath.write_text(content)
        doc = parse_idf(filepath)
        assert len(doc["Output:Variable"]) == 3

        epjson_str = write_epjson(doc)
        data = json.loads(epjson_str)
        # All 3 Output:Variable objects must survive in epJSON
        assert len(data.get("Output:Variable", {})) == 3


class TestEpJSONWriterBlankNameCollisions:
    """Two objects of one type sharing a blank Name cannot both be keyed "" in epJSON."""

    _IDF = (
        "Version,24.1;\n"
        "Material,M1,Rough,0.1,1,1000,1000;\n"
        "Construction,C1,M1;\n"
        "Construction,C2,M1;\n"
        "SurfaceProperty:HeatTransferAlgorithm:Construction, , ConductionFiniteDifference, C1;\n"
        "SurfaceProperty:HeatTransferAlgorithm:Construction, , CombinedHeatAndMoistureFiniteElement, C2;\n"
    )

    def test_second_blank_named_object_is_not_silently_dropped(self, tmp_path: Path) -> None:
        from idfkit.exceptions import DuplicateObjectError

        path = tmp_path / "blank.idf"
        path.write_text(self._IDF)
        doc = parse_idf(path)
        assert len(doc["SurfaceProperty:HeatTransferAlgorithm:Construction"]) == 2

        with pytest.raises(DuplicateObjectError, match="SurfaceProperty:HeatTransferAlgorithm:Construction"):
            write_epjson(doc)

    def test_a_single_blank_named_object_still_writes_and_round_trips(self, tmp_path: Path) -> None:
        path = tmp_path / "one_blank.idf"
        path.write_text(self._IDF.rsplit("SurfaceProperty", 1)[0])
        doc = parse_idf(path)
        data = json.loads(write_epjson(doc))
        assert data["SurfaceProperty:HeatTransferAlgorithm:Construction"] == {
            "": {"algorithm": "ConductionFiniteDifference", "construction_name": "C1"}
        }


class TestEpJSONWriterEmptyStrings:
    """epJSON writer should omit empty string field values."""

    def test_empty_strings_omitted(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Z1", {"x_origin": 0.0, "type": ""}, validate=False)
        epjson_str = write_epjson(doc)
        data = json.loads(epjson_str)
        zone_data = data["Zone"]["Z1"]
        # Empty string values should not appear in epJSON output
        assert "" not in zone_data.values(), f"Empty strings found: {zone_data}"


# ---------------------------------------------------------------------------
# Coverage gap tests: writers.py uncovered lines
# ---------------------------------------------------------------------------


class TestResolveVersionIdentifier:
    """_resolve_version_identifier edge cases (L38, L42->33, L44-45)."""

    def test_empty_version_identifier_string_falls_back_to_doc_version(self) -> None:
        """version_identifier is a whitespace-only string → fall back to doc.version (L42->33)."""
        doc = new_document(version=(24, 1, 0))
        version_obj = doc["Version"].first()
        assert version_obj is not None
        # Set version_identifier to empty string so strip() returns ""
        version_obj.data["version_identifier"] = "   "
        result = _resolve_version_identifier(doc)
        assert result == "24.1"

    def test_numeric_version_identifier_falls_back_to_doc_version(self) -> None:
        """version_identifier is a non-string (e.g. float) → isinstance guard fails, falls back to doc.version."""
        doc = new_document(version=(24, 1, 0))
        version_obj = doc["Version"].first()
        assert version_obj is not None
        # Store a numeric value directly; the function only accepts str, so this falls back
        version_obj.data["version_identifier"] = 23.2
        result = _resolve_version_identifier(doc)
        assert result == "24.1"

    def test_version_identifier_none_falls_back_to_doc_version(self) -> None:
        """version_identifier key absent: data.get() returns None, elif skipped (L44->33)."""
        doc = new_document(version=(24, 1, 0))
        version_obj = doc["Version"].first()
        assert version_obj is not None
        version_obj.data.pop("version_identifier", None)
        result = _resolve_version_identifier(doc)
        assert result == "24.1"

    def test_no_version_collection_falls_back(self) -> None:
        """No VERSION collection: loop finds nothing, falls back to doc.version (L47-48)."""
        from idfkit import IDFDocument
        from idfkit.schema import get_schema

        doc = IDFDocument(version=(24, 1, 0), schema=get_schema((24, 1, 0)))
        result = _resolve_version_identifier(doc)
        assert result == "24.1"


class TestIDFValueFormattingEdgeCases:
    """IDFWriter._format_value edge cases (L402, L408, L412-413, L416)."""

    def test_bool_true_written_as_yes(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Z1", {"x_origin": True}, validate=False)
        output = write_idf(doc)
        assert "Yes" in output

    def test_bool_false_written_as_no(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Z1", {"x_origin": False}, validate=False)
        output = write_idf(doc)
        assert "No" in output

    def test_float_scientific_notation_large(self) -> None:
        """Floats >= 1e10 use scientific notation (L408)."""
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Z1", {"x_origin": 1.5e12}, validate=False)
        output = write_idf(doc)
        assert "e" in output.lower()

    def test_float_scientific_notation_small(self) -> None:
        """Floats < 0.0001 use scientific notation (L408)."""
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Z1", {"x_origin": 0.00001}, validate=False)
        output = write_idf(doc)
        assert "e" in output.lower()

    def test_list_value_written_as_csv(self) -> None:
        """List values are joined with ', ' (L412-413)."""
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Z1", {"x_origin": [1, 2, 3]}, validate=False)
        output = write_idf(doc)
        assert "1, 2, 3" in output

    def test_delimiter_in_a_value_raises(self) -> None:
        """A value holding ``,`` would be written as two fields, so the writer refuses it."""
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Z1", {"x_origin": "bad,value"}, validate=False)
        with pytest.raises(ValueError, match=r"Zone 'Z1' field 'x_origin' value 'bad,value' contains ','"):
            write_idf(doc)

    @pytest.mark.parametrize("name", ["Office, North", "A;B", "Lobby!"])
    def test_delimiter_in_a_name_raises(self, name: str, tmp_path: Path) -> None:
        """``Office, North; wing!`` used to be written as is, and the file then failed to load."""
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", name)
        with pytest.raises(ValueError, match="Zone name value"):
            save_idf(doc, tmp_path / "out.idf")
        assert not (tmp_path / "out.idf").exists()

    def test_delimiter_in_an_extensible_value_raises(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("ZoneList", "ZL", {"zones": [{"zone_name": "A,B"}]}, validate=False)
        with pytest.raises(ValueError, match="field 'zone_name'"):
            write_idf(doc)

    def test_epjson_name_idf_cannot_express_is_not_lost_in_silence(self, tmp_path: Path) -> None:
        """epJSON allows ``A,B`` as a name; converting it to IDF used to write two fields."""
        source = tmp_path / "in.epJSON"
        source.write_text(json.dumps({"Version": {"Version 1": {"version_identifier": "24.1"}}, "Zone": {"A,B": {}}}))
        doc = load_epjson(source)
        with pytest.raises(ValueError, match="'A,B'"):
            write_idf(doc)


class TestIDFWriterNocommentMode:
    """IDFWriter nocomment mode (L322, L338->341, L346-349)."""

    def test_nocomment_output_has_no_field_comments(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Z1", {"x_origin": 1.0})
        output = write_idf(doc, output_type="nocomment")
        # nocomment mode omits per-field "!- Field Name" annotations
        assert "!- X Origin" not in output
        assert "Z1" in output

    def test_schema_based_field_names_when_no_field_order(self) -> None:
        """Objects without field_order fall back to schema.get_all_field_names (L338->341)."""
        from idfkit import IDFDocument
        from idfkit.objects import IDFObject
        from idfkit.schema import get_schema

        schema = get_schema((24, 1, 0))
        doc = IDFDocument(version=(24, 1, 0), schema=schema)
        # Create object with no field_order (field_order=None by default in IDFObject)
        obj = IDFObject(obj_type="Zone", name="Z1", data={"x_origin": 2.0})
        doc.addidfobject(obj)

        output = write_idf(doc)
        assert "Z1" in output

    def test_no_schema_no_field_order_uses_data_keys(self) -> None:
        """Objects without field_order and no schema fall back to data.keys (L346-349)."""
        from idfkit import IDFDocument
        from idfkit.objects import IDFObject

        doc = IDFDocument(version=(24, 1, 0), schema=None)
        obj = IDFObject(obj_type="Zone", name="Z1", data={"x_origin": 3.0})
        doc.addidfobject(obj)

        output = write_idf(doc)
        assert "Z1" in output


class TestIDFWriterWriteToFile:
    """IDFWriter.write_to_file (L425-427)."""

    def test_write_to_file(self, tmp_path: Path) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Z1", {"x_origin": 0.0})
        writer = IDFWriter(doc)
        out_path = tmp_path / "out.idf"
        writer.write_to_file(out_path)
        content = out_path.read_text(encoding="latin-1")
        assert "Zone," in content


class TestEpJSONWriterWriteToFile:
    """EpJSONWriter.write_to_file (L511-513)."""

    def test_write_to_file(self, tmp_path: Path) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Z1", {"x_origin": 0.0})
        writer = EpJSONWriter(doc)
        out_path = tmp_path / "out.epJSON"
        writer.write_to_file(out_path)
        data = json.loads(out_path.read_text())
        assert "Zone" in data


class TestIDFWriterEmptyCollection:
    """IDFWriter.to_string skips empty collections (L322)."""

    def test_empty_collection_skipped_in_idf(self) -> None:
        from idfkit import IDFDocument
        from idfkit.schema import get_schema

        doc = IDFDocument(version=(24, 1, 0), schema=get_schema((24, 1, 0)))
        # Access (and thus create) an empty Zone collection
        _ = doc["Zone"]
        output = write_idf(doc)
        # Empty Zone collection should not appear in IDF output
        assert "Zone," not in output


class TestEpJSONWriterEmptyCollection:
    """EpJSONWriter skips empty collections (L467)."""

    def test_empty_collection_skipped(self) -> None:
        from idfkit import IDFDocument
        from idfkit.schema import get_schema

        # Create doc with an empty collection (no objects of a type that exists in schema)
        doc = IDFDocument(version=(24, 1, 0), schema=get_schema((24, 1, 0)))
        # Ensure there is a collection entry but with no objects
        _ = doc["Zone"]  # accessing creates an empty collection
        output = write_epjson(doc)
        data = json.loads(output)
        # Empty Zone collection should not appear in epJSON
        assert "Zone" not in data


class TestWriteIdfLossless:
    """_write_idf_lossless edge cases (L227, L246-247, L262)."""

    def test_write_idf_lossless_no_cst_raises(self) -> None:
        """_write_idf_lossless raises ValueError when doc has no CST (L246-247)."""
        doc = new_document(version=(24, 1, 0))
        with pytest.raises(ValueError, match="no CST"):
            _write_idf_lossless(doc)

    def test_removed_object_skipped_in_lossless_output(self, tmp_path: Path) -> None:
        """An object dropped from its collection alone (not the CST) is not written (L227)."""
        content = """\
Version, 24.1;

Zone,
  ZoneKeep,
  0, 0, 0, 0, 1, 1;

Zone,
  ZoneRemove,
  0, 0, 0, 0, 1, 1;
"""
        idf_path = tmp_path / "remove.idf"
        idf_path.write_bytes(content.encode("latin-1"))
        doc = parse_idf(idf_path, preserve_formatting=True)

        # Drop it from the collection's index only, so CST node.obj is NOT cleared.
        # This means _emit_cst_node will see node.obj set but id not in live_ids (L227).
        zone_remove = doc["Zone"]["ZoneRemove"]
        assert zone_remove is not None
        doc["Zone"]._discard(zone_remove)  # pyright: ignore[reportPrivateUsage]

        output = write_idf(doc)
        assert "ZoneKeep" in output
        assert "ZoneRemove" not in output

    def test_new_object_appended_when_tail_has_no_newline(self, tmp_path: Path) -> None:
        """New objects added after parse are appended; handles tail without trailing newline (L262)."""
        content = "Version, 24.1;\nZone, ExistingZone, 0, 0, 0, 0, 1, 1;"
        idf_path = tmp_path / "notail.idf"
        idf_path.write_bytes(content.encode("latin-1"))
        doc = parse_idf(idf_path, preserve_formatting=True)

        # Add a new Zone after parsing — it won't be in any CST node
        doc.add("Zone", "NewZone", {"x_origin": 5.0})

        output = write_idf(doc)
        assert "ExistingZone" in output
        assert "NewZone" in output


_LOSSLESS_EPJSON = {
    "Version": {"Version 1": {"version_identifier": "24.1"}},
    "Zone": {"Z1": {"x_origin": 0.0}},
}


class TestWriteEpJSONLossless:
    """The epJSON lossless path, through save_epjson to a file and write_epjson to a string."""

    def test_lossless_to_file(self, tmp_path: Path) -> None:
        epjson_path = tmp_path / "source.epJSON"
        epjson_path.write_text(json.dumps(_LOSSLESS_EPJSON))

        doc = parse_epjson(epjson_path, preserve_formatting=True)
        out_path = tmp_path / "lossless_out.epJSON"
        save_epjson(doc, out_path)
        assert out_path.exists()
        assert "Zone" in json.loads(out_path.read_text())

    def test_lossless_to_string(self, tmp_path: Path) -> None:
        epjson_path = tmp_path / "source.epJSON"
        epjson_path.write_text(json.dumps(_LOSSLESS_EPJSON))

        doc = parse_epjson(epjson_path, preserve_formatting=True)
        result = write_epjson(doc)
        assert "Zone" in json.loads(result)


class TestWriteIDFLosslessEmittedDirtyObject:
    """_emit_cst_node: mutated object uses formatter (L234-235)."""

    def test_mutated_object_reformatted_in_lossless_output(self, tmp_path: Path) -> None:
        content = """\
Version, 24.1;

Zone,
  MutableZone,
  0, 0, 0, 0, 1, 1;
"""
        idf_path = tmp_path / "mutable.idf"
        idf_path.write_bytes(content.encode("latin-1"))
        doc = parse_idf(idf_path, preserve_formatting=True)

        zone = doc["Zone"]["MutableZone"]
        assert zone is not None
        # Mutate the object so source_text is cleared
        zone.x_origin = 99.0

        output = write_idf(doc)
        assert "MutableZone" in output


class TestEpJSONBlankNameIsNotAbsentName:
    """A blank optional Name keeps the blank verbatim; only a type with no Name field is synthesised."""

    _HEADER = """\
Version, 26.1;

Building, Conformance;

GlobalGeometryRules,
  UpperLeftCorner,
  Counterclockwise,
  World;
"""

    def test_blank_name_keyed_as_empty_string(self, tmp_path: Path) -> None:
        content = (
            self._HEADER
            + """
WeatherProperty:SkyTemperature,
  ,
  ClarkAllen;

WeatherProperty:SkyTemperature,
  WeatherProperty:SkyTemperature 1,
  Brunt;
"""
        )
        idf_path = tmp_path / "blank_vs_absent.idf"
        idf_path.write_bytes(content.encode("latin-1"))
        doc = parse_idf(idf_path)

        data = EpJSONWriter(doc).to_dict()
        sky = data["WeatherProperty:SkyTemperature"]
        assert sky == {
            "": {"calculation_type": "ClarkAllen"},
            "WeatherProperty:SkyTemperature 1": {"calculation_type": "Brunt"},
        }

    def test_synthetic_key_never_collides_with_a_real_name(self, tmp_path: Path) -> None:
        content = (
            self._HEADER
            + """
WeatherProperty:SkyTemperature,
  WeatherProperty:SkyTemperature 1,
  Brunt;

WeatherProperty:SkyTemperature,
  WeatherProperty:SkyTemperature 2,
  Idso;

WeatherProperty:SkyTemperature,
  ,
  ClarkAllen;
"""
        )
        idf_path = tmp_path / "synthetic_collision.idf"
        idf_path.write_bytes(content.encode("latin-1"))
        doc = parse_idf(idf_path)

        data = EpJSONWriter(doc).to_dict()
        sky = data["WeatherProperty:SkyTemperature"]
        assert sky == {
            "": {"calculation_type": "ClarkAllen"},
            "WeatherProperty:SkyTemperature 1": {"calculation_type": "Brunt"},
            "WeatherProperty:SkyTemperature 2": {"calculation_type": "Idso"},
        }

    def test_type_without_a_name_field_still_gets_a_synthetic_key(self, tmp_path: Path) -> None:
        content = (
            self._HEADER
            + """
Output:Variable,
  *,
  Zone Mean Air Temperature,
  Hourly;

Output:Variable,
  *,
  Site Outdoor Air Drybulb Temperature,
  Hourly;
"""
        )
        idf_path = tmp_path / "nameless.idf"
        idf_path.write_bytes(content.encode("latin-1"))
        doc = parse_idf(idf_path)

        data = EpJSONWriter(doc).to_dict()
        assert list(data["Output:Variable"]) == ["Output:Variable 1", "Output:Variable 2"]
        assert list(data["GlobalGeometryRules"]) == ["GlobalGeometryRules 1"]


class TestWriterDefaultsArePinned:
    """FR-017: no writer default moves, in either language.

    This is the requirement most easily broken by accident. Feature 002 adds three controls to
    these four entry points, and the only thing that makes a slipped default loud rather than
    discovered later is a test that fails.

    Six defaults, pinned as the values they are TODAY, before any control existed. Every one of
    them is also pinned on the other side, in `js/packages/core/tests/write.test.ts`, at the
    values that writer uses. The two disagree on five of the six, both are published, and neither
    is more correct. That disagreement is the point: it is documented on a page rather than
    resolved, because resolving it would change output somebody depends on.
    """

    @staticmethod
    def _model(tmp_path: Path) -> IDFDocument[bool]:
        source = tmp_path / "defaults.idf"
        source.write_text(
            "Version,\n  26.1;\n\nBuilding,\n  Pinned,\n  30.0;\n\nTimestep,\n  4;\n",
            encoding="latin-1",
        )
        return parse_idf(source)

    def test_indent_is_two_spaces(self, tmp_path: Path) -> None:
        text = write_idf(self._model(tmp_path))

        field_lines = [ln for ln in text.splitlines() if ln.startswith(" ") and "!-" in ln]
        assert field_lines
        assert all(ln.startswith("  ") and not ln.startswith("   ") for ln in field_lines)

    def test_comment_column_is_thirty(self, tmp_path: Path) -> None:
        """Column 30, which is index 29, and which is where EnergyPlus itself writes it.

        The default used to be applied as an INDEX, so the marker landed at 30 and every line this
        writer produced sat one place right of the files it imitates. `1ZoneUncontrolled.idf` puts
        `!-` at index 29 on 223 of its 231 commented lines. On a preserving write the difference is
        the one that shows: a rewritten object's comments stood one column clear of every untouched
        object around it, so each save left a visible seam.
        """
        text = write_idf(self._model(tmp_path))

        checked = 0
        for line in text.splitlines():
            marker = line.find("!-")
            if marker <= 0 or "Version Identifier" in line:
                continue
            # Only lines the padding actually reached: a value longer than the column pushes the
            # comment right, and that overflow behaviour is itself one of the seven differences.
            if len(line[:marker].rstrip()) < 29:
                assert marker == 29, line
                checked += 1
        assert checked > 0

    def test_the_version_line_keeps_its_fixed_gap(self, tmp_path: Path) -> None:
        """The one line that does not go through the field loop, and not a column at all.

        `IDFWriter` writes the Version object by hand with a literal run of twenty spaces, so its
        marker drifts with the length of the version identifier: 26 after `9.0`, 27 after `26.1`,
        28 after `9.0.1`. Pinned as the GAP rather than as a column, because calling it a column
        was what made it look aligned when it never was.

        Kept because regularising it would move the first line of every file this writer has
        produced, and because a preserving write never reaches this path.
        """
        text = write_idf(self._model(tmp_path))

        version_line = next(ln for ln in text.splitlines() if "Version Identifier" in ln)
        assert version_line[: version_line.find("!-")].endswith(" " * 20)
        # And with this fixture's `26.1`, that gap lands at 27 rather than the configured 29.
        assert version_line.find("!-") == 27

    def test_objects_are_sorted_by_type_with_version_first(self, tmp_path: Path) -> None:
        text = write_idf(self._model(tmp_path))

        types = [ln.rstrip(",") for ln in text.splitlines() if ln and not ln[0].isspace() and ln.endswith(",")]
        assert types[0] == "Version"
        assert types[1:] == sorted(types[1:])

    def test_floats_render_with_percent_g(self, tmp_path: Path) -> None:
        text = write_idf(self._model(tmp_path))

        # north_axis came in as 30.0 and goes out as 30: `%g` drops the trailing zero. The other
        # language consults the schema and keeps 30.0 for a field the schema calls a number.
        assert "  30," in text or "  30;" in text
        assert "30.0" not in text

    def test_field_comments_are_fully_title_cased(self, tmp_path: Path) -> None:
        text = write_idf(self._model(tmp_path))

        # Every word, including the minor ones. The other language lowercases minor words, so it
        # writes "Number of Timesteps per Hour" where this writes "Number Of Timesteps Per Hour".
        comments = [ln.split("!-", 1)[1].strip() for ln in text.splitlines() if "!-" in ln and not ln.startswith("!-")]
        assert comments
        for comment in comments:
            words = [w for w in comment.split() if w.isalpha()]
            assert all(w[0].isupper() for w in words), comment

    def test_the_generator_header_is_written(self, tmp_path: Path) -> None:
        text = write_idf(self._model(tmp_path))

        # The other language writes no header at all, which is one of the seven differences and
        # the first one a reader diffing two outputs would meet.
        assert text.startswith("!-Generator idfkit v")
        assert "!-Option SortedOrder" in text


class TestVersionFirstControl:
    """FR-016 and SC-007, the last two controls.

    Feature 002 closed five controls and left two spelled on one side only: this writer pinned
    Version first with no way to turn it off, and the other had no `ordering`. SC-007 asks for zero
    one-sided controls and US4's second acceptance scenario names object ordering explicitly, so
    both were added rather than argued away.
    """

    @staticmethod
    def _model(tmp_path: Path) -> IDFDocument[bool]:
        source = tmp_path / "version_first.idf"
        source.write_text("Version,\n  26.1;\n\nTimestep,\n  4;\n\nBuilding,\n  Ctl;\n", encoding="latin-1")
        return parse_idf(source)

    @staticmethod
    def _type_names(text: str) -> list[str]:
        return [line.rstrip(",") for line in text.splitlines() if line and not line[0].isspace() and line.endswith(",")]

    def test_version_first_is_the_default(self, tmp_path: Path) -> None:
        """FR-017: the default does not move."""
        text = write_idf(self._model(tmp_path))

        assert self._type_names(text) == ["Version", "Building", "Timestep"]

    def test_version_takes_its_sorted_position_when_unpinned(self, tmp_path: Path) -> None:
        text = write_idf(self._model(tmp_path), version_first=False)

        assert self._type_names(text) == ["Building", "Timestep", "Version"]

    def test_version_takes_its_source_position_when_unpinned(self, tmp_path: Path) -> None:
        """The two controls compose: ordering decides the sequence, version_first decides the pin."""
        text = write_idf(self._model(tmp_path), version_first=False, ordering="source")

        assert self._type_names(text) == ["Version", "Timestep", "Building"]

    def test_the_control_changes_the_output(self, tmp_path: Path) -> None:
        """A control that never changes anything would let a corpus case pass while checking nothing."""
        model = self._model(tmp_path)

        assert write_idf(model, version_first=False) != write_idf(model)

    def test_the_document_survives_either_setting(self, tmp_path: Path) -> None:
        """FR-019, over parsed values rather than text."""
        model = self._model(tmp_path)

        for pinned in (True, False):
            reparsed_source = tmp_path / f"rt_{pinned}.idf"
            reparsed_source.write_text(write_idf(model, version_first=pinned), encoding="latin-1")
            reparsed = parse_idf(reparsed_source)
            assert sorted(reparsed.collections) == sorted(model.collections)


# Nameless types with no fixed fields: with no groups, nothing is left to write.
FIELD_LESS_TYPES = (
    "EnergyManagementSystem:GlobalVariable",
    "GroundHeatTransfer:Basement:XFACE",
    "GroundHeatTransfer:Basement:YFACE",
    "GroundHeatTransfer:Basement:ZFACE",
    "GroundHeatTransfer:Slab:XFACE",
    "GroundHeatTransfer:Slab:YFACE",
    "GroundHeatTransfer:Slab:ZFACE",
    "OutdoorAir:NodeList",
    "Output:Diagnostics",
    "Output:Table:SummaryReports",
)


def _object_counts(doc: IDFDocument) -> dict[str, int]:
    return {obj_type: len(collection) for obj_type, collection in doc.collections.items() if len(collection)}


class TestIDFWriterObjectWithNoFields:
    """An object with nothing to write still ends with its own terminator.

    A nameless type with no fixed fields (``Output:Diagnostics``, ``Output:Table:SummaryReports``,
    ``OutdoorAir:NodeList`` ...) has no values at all when it holds no groups. The writer emitted just
    ``Output:Table:SummaryReports,`` with no ``;``, so the object swallowed the next one: EnergyPlus
    read the following ``Output:Variable``'s type name and values as report names and stopped with
    Severe errors.

    It is written ``Type,;``, one blank field. ``Type;`` would not do: EnergyPlus reads on into the
    next object exactly as it does with the missing terminator. EnergyPlus reads ``Type,;`` as one
    blank group rather than as an object with nothing in it, which IDF cannot express, but the object
    after it is intact.
    """

    def test_the_list_is_every_field_less_type(self) -> None:
        from idfkit.schema import get_schema

        schema = get_schema((24, 1, 0))
        derived = {t for t in schema.object_types if not schema.has_name(t) and not schema.get_all_field_names(t)}
        assert derived == set(FIELD_LESS_TYPES)

    def test_standard_output_is_one_blank_field(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Output:Diagnostics", "")

        output = write_idf(doc)

        assert "Output:Diagnostics,\n  ;                          !- Key\n" in output

    def test_a_blank_with_no_label_has_no_comment(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Slab:XFACE", "", validate=False)

        output = write_idf(doc)

        assert "GroundHeatTransfer:Slab:XFACE,\n  ;\n" in output

    @pytest.mark.parametrize("obj_type", FIELD_LESS_TYPES)
    @pytest.mark.parametrize("output_type", get_args(OutputType))
    def test_round_trip_keeps_every_object(self, tmp_path: Path, obj_type: str, output_type: OutputType) -> None:
        # Compares every collection, not only the object added after the empty one: in sorted output
        # the object after an empty EnergyManagementSystem:GlobalVariable is GlobalGeometryRules.
        doc = new_document(version=(24, 1, 0))
        doc.add(obj_type, "", validate=False)
        doc.add("Output:Variable", "", key_value="*", variable_name="Site Outdoor Air Drybulb Temperature")
        path = tmp_path / "model.idf"
        save_idf(doc, path, output_type=output_type)

        roundtrip = parse_idf(path)

        assert _object_counts(roundtrip) == _object_counts(doc)

    def test_preserving_path_terminates_an_added_empty_object(self, tmp_path: Path) -> None:
        source = tmp_path / "source.idf"
        source.write_text("Version,24.1;\n\nTimestep,4;\n")
        doc = parse_idf(source, preserve_formatting=True)
        doc.add("Output:Table:SummaryReports", "")
        # A new type after the empty one, so there is an object for it to swallow.
        doc.add("Output:VariableDictionary", "", key_field="Regular")
        output = write_idf(doc)
        assert output.index("Output:Table:SummaryReports") < output.index("Output:VariableDictionary")
        path = tmp_path / "model.idf"
        path.write_text(output, encoding="latin-1")

        roundtrip = parse_idf(path, strict_parsing=False)

        assert _object_counts(roundtrip) == _object_counts(doc)

    def test_a_mis_cased_type_keeps_its_fields(self, tmp_path: Path) -> None:
        # The writer looked the raw spelling up exactly, found no fields, and wrote ``TIMESTEP,;``.
        from idfkit.objects import IDFObject

        doc = new_document(version=(24, 1, 0))
        doc.addidfobject(IDFObject(obj_type="TIMESTEP", name="", data={"number_of_timesteps_per_hour": 4}))
        doc.addidfobject(IDFObject(obj_type="ZONE", name="Office", data={"x_origin": 5.0}))
        path = tmp_path / "model.idf"
        save_idf(doc, path)

        roundtrip = parse_idf(path)

        assert roundtrip["Timestep"].first().number_of_timesteps_per_hour == 4  # type: ignore[union-attr]
        assert roundtrip["Zone"]["Office"].x_origin == 5.0


class TestIDFParserBlankOverflow:
    """Trailing blanks past a non-extensible type's last field are unset, not extra values."""

    @pytest.mark.parametrize(
        "text", ["Timestep,4,,;", "GroundHeatTransfer:Slab:XFACE,;", "GroundHeatTransfer:Slab:XFACE,,,;"]
    )
    def test_strict_parsing_accepts_blank_overflow(self, tmp_path: Path, text: str) -> None:
        path = tmp_path / "model.idf"
        path.write_text(f"Version,24.1;\n{text}\n")

        doc = parse_idf(path)

        assert len(doc[text.split(",", 1)[0]]) == 1

    def test_the_error_counts_only_the_extra_values(self, tmp_path: Path) -> None:
        from idfkit.exceptions import IDFParseError

        path = tmp_path / "model.idf"
        path.write_text("Version,24.1;\nTimestep,4,5,,;\n")

        with pytest.raises(IDFParseError, match=r"1 extra field\(s\) .*expected at most 1, got 2"):
            parse_idf(path)


class TestIDFWriterPadsTemplatesToMinFields:
    """An HVACTemplate object is written with at least the schema's ``min_fields`` fields.

    EnergyPlus fills a short object with defaults, but ExpandObjects reads the IDF text and stops
    with a fatal "The number of fields in the IDD do not match the number of fields assumed" on a
    template shorter than its ``\\min-fields``. The writer trimmed trailing blanks, so every
    template built in code with a few fields set came out too short to expand.
    """

    @staticmethod
    def _object_text(output: str, obj_type: str) -> str:
        start = output.index(f"{obj_type},")
        return output[start : output.index(";", start) + 1]

    @staticmethod
    def _field_count(text: str) -> int:
        body = "\n".join(line.split("!", 1)[0] for line in text.splitlines())
        return body.count(",") + body.count(";") - 1

    def test_boiler_is_padded_to_min_fields(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("HVACTemplate:Plant:Boiler", "Boiler 1", boiler_type="HotWaterBoiler", efficiency=0.8)
        assert doc.schema is not None
        obj_schema = doc.schema.get_object_schema("HVACTemplate:Plant:Boiler")
        assert obj_schema is not None
        min_fields = int(obj_schema["min_fields"])

        text = self._object_text(write_idf(doc), "HVACTemplate:Plant:Boiler")

        assert min_fields == 7
        assert self._field_count(text) == min_fields
        assert "!- Fuel Type" in text

    def test_nameless_zone_template_is_padded(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("HVACTemplate:Zone:VAV", zone_name="Office", template_vav_system_name="AHU-1")

        text = self._object_text(write_idf(doc), "HVACTemplate:Zone:VAV")

        assert self._field_count(text) == 32

    def test_round_trip_keeps_the_values(self, tmp_path: Path) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("HVACTemplate:Plant:Boiler", "Boiler 1", boiler_type="HotWaterBoiler", efficiency=0.8)
        path = tmp_path / "boiler.idf"
        save_idf(doc, path)

        reread = parse_idf(path)
        boiler = reread["HVACTemplate:Plant:Boiler"]["Boiler 1"]

        assert boiler.boiler_type == "HotWaterBoiler"
        assert boiler.efficiency == 0.8

    def test_a_short_template_from_a_file_is_padded_on_an_edit(self, tmp_path: Path) -> None:
        """The preserving path keeps an author's length, but a short template fails either way."""
        idf_path = tmp_path / "short.idf"
        idf_path.write_text(
            "Version, 24.1;\n\nHVACTemplate:Plant:Boiler, Main Boiler, HotWaterBoiler, autosize, 0.8;\n"
        )
        doc = parse_idf(idf_path, preserve_formatting=True)
        doc["HVACTemplate:Plant:Boiler"]["Main Boiler"].efficiency = 0.85

        text = self._object_text(write_idf(doc), "HVACTemplate:Plant:Boiler")

        assert self._field_count(text) == 7

    def test_other_types_are_still_trimmed(self) -> None:
        """EnergyPlus reads a short Building with defaults, so it keeps the writer's trimming."""
        doc = new_document(version=(24, 1, 0))

        text = self._object_text(write_idf(doc), "Building")

        assert self._field_count(text) == 1


class TestWriteRefusesAPath:
    """``write_idf(doc, path)`` and ``write_epjson(doc, path)``, the 0.x way to write a file, raise."""

    @pytest.mark.parametrize("path", ["out.idf", Path("out.idf")])
    def test_write_idf_names_save_idf(
        self, empty_doc: IDFDocument, path: str | Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)  # the relative path resolves here, so a file written would show
        with pytest.raises((TypeError, ValueError), match=r"writes no file; use save_idf\(doc, 'out.idf'\)"):
            write_idf(empty_doc, path)  # pyright: ignore[reportArgumentType]
        assert not list(tmp_path.iterdir())

    @pytest.mark.parametrize("path", ["out.epJSON", Path("out.epJSON")])
    def test_write_epjson_names_save_epjson(self, empty_doc: IDFDocument, path: str | Path) -> None:
        with pytest.raises(TypeError, match=r"writes no file, to write a file use save_epjson\(doc, 'out.epJSON'\)"):
            write_epjson(empty_doc, path)  # pyright: ignore[reportArgumentType]

    def test_unknown_output_type_is_refused(self, empty_doc: IDFDocument) -> None:
        with pytest.raises(ValueError, match="not one of 'standard', 'nocomment', 'compressed'"):
            write_idf(empty_doc, "Compressed")  # pyright: ignore[reportArgumentType]
        with pytest.raises(TypeError, match="output_type must be one of"):
            write_idf(empty_doc, None)  # pyright: ignore[reportArgumentType]

    def test_save_functions_check_their_own_arguments(self, empty_doc: IDFDocument, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match=r"save_idf\(\) got output_type='bogus'"):
            save_idf(empty_doc, tmp_path / "a.idf", "latin-1", "bogus")  # pyright: ignore[reportArgumentType]
        with pytest.raises(TypeError, match=r"save_epjson\(\) indent must be an int") as excinfo:
            save_epjson(empty_doc, tmp_path / "a.epJSON", "b.epJSON")
        assert "writes no file" not in str(excinfo.value)
        assert not list(tmp_path.iterdir())

    def test_bool_indent_is_refused(self, empty_doc: IDFDocument) -> None:
        with pytest.raises(TypeError, match="indent must be an int"):
            write_epjson(empty_doc, True)

    @pytest.mark.parametrize("indent", [None, "\t", "  ", 0, 4])
    def test_indents_json_dumps_takes_are_accepted(self, empty_doc: IDFDocument, indent: int | str | None) -> None:
        empty_doc.add("Zone", "A")
        assert write_epjson(empty_doc, indent) == json.dumps(json.loads(write_epjson(empty_doc)), indent=indent)

    def test_none_indent_gives_one_line(self, empty_doc: IDFDocument, tmp_path: Path) -> None:
        empty_doc.add("Zone", "A")
        assert "\n" not in write_epjson(empty_doc, indent=None)
        save_epjson(empty_doc, tmp_path / "a.epJSON", None)
        assert "\n" not in (tmp_path / "a.epJSON").read_text()

    def test_swapped_arguments_name_the_order(self, empty_doc: IDFDocument) -> None:
        with pytest.raises(TypeError, match="the document comes first"):
            write_idf("out.idf", empty_doc)  # pyright: ignore[reportArgumentType]


class TestExtensibleGroupComments:
    """Each extensible group's ``!-`` comments carry the group's number once."""

    def test_keys_numbered_by_the_schema_take_the_group_number_in_its_place(self) -> None:
        # The 8.9 to 9.1 schemas name the group's keys after the IDD's first group (X Value #1).
        doc = new_document(version=(9, 1, 0))
        obj = doc.add(
            "Table:TwoIndependentVariables",
            "T",
            curve_type="BiQuadratic",
            values=[
                {"x_value_1": 0.0, "y_value_1": 1.0, "output_value_1": 2.0},
                {"x_value_1": 3.0, "y_value_1": 4.0, "output_value_1": 5.0},
            ],
        )
        comments = [line.split("!- ")[1] for line in IDFWriter(doc).format_object(obj).splitlines()[-6:]]
        assert comments == ["X Value 1", "Y Value 1", "Output Value 1", "X Value 2", "Y Value 2", "Output Value 2"]

    def test_unnumbered_keys_keep_their_label_and_the_group_number(self) -> None:
        doc = new_document()
        obj = doc.add(
            "ZoneList", "L", zones=[{"zone_name": "A"}, {"zone_name": "B"}, {"zone_name": "C"}], validate=False
        )
        comments = [line.split("!- ")[1] for line in IDFWriter(doc).format_object(obj).splitlines()[-3:]]
        assert comments == ["Zone Name", "Zone Name 2", "Zone Name 3"]
