"""Tests for IDF and epJSON parsers."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path

import pytest

from idfkit import LATEST_VERSION, get_schema, load_epjson, load_idf, load_idf_with_diagnostics, write_idf
from idfkit.epjson_parser import get_epjson_version, parse_epjson
from idfkit.epjson_parser import load_epjson as raw_load_epjson
from idfkit.exceptions import IDFParseError, ParseDiagnostic, VersionNotFoundError
from idfkit.idf_parser import get_idf_version, iter_idf_objects, parse_idf

# ---------------------------------------------------------------------------
# IDF Parser
# ---------------------------------------------------------------------------


class TestParseIDF:
    def test_basic_load(self, idf_file: Path) -> None:
        doc = parse_idf(idf_file)
        assert doc.version == (24, 1, 0)
        assert len(doc["Zone"]) == 1

    def test_load_with_version_override(self, idf_file: Path) -> None:
        doc = parse_idf(idf_file, version=(24, 1, 0))
        assert doc.version == (24, 1, 0)

    def test_load_sets_filepath(self, idf_file: Path) -> None:
        doc = parse_idf(idf_file)
        assert doc.filepath is not None
        assert doc.filepath.name == idf_file.name

    def test_load_missing_file_raises(self) -> None:
        with pytest.raises(FileNotFoundError):
            parse_idf(Path("/nonexistent/file.idf"))

    def test_zone_object_fields(self, idf_file: Path) -> None:
        doc = parse_idf(idf_file)
        zone = doc["Zone"]["TestZone"]
        assert zone.name == "TestZone"

    def test_multiple_object_types(self, idf_file: Path) -> None:
        doc = parse_idf(idf_file)
        assert "Zone" in doc
        assert "Material" in doc
        assert "Construction" in doc

    def test_people_schedule_reference(self, idf_file: Path) -> None:
        doc = parse_idf(idf_file)
        assert "People" in doc
        people = doc["People"]["TestPeople"]
        assert people is not None


class TestIDFParserVersionDetection:
    def test_version_detected_from_file(self, idf_file: Path) -> None:
        doc = parse_idf(idf_file)
        assert doc.version == (24, 1, 0)

    def test_version_detection_no_version_raises(self, tmp_path: Path) -> None:
        filepath = tmp_path / "no_version.idf"
        filepath.write_text("Zone, MyZone, 0, 0, 0, 0, 1, 1;")
        with pytest.raises(VersionNotFoundError):
            parse_idf(filepath)


class TestVersionExtraComponents:
    """Version strings with more or fewer than three components (#177)."""

    def test_four_part_version_loads(self, tmp_path: Path) -> None:
        """DesignBuilder writes a build suffix after the patch; it is ignored."""
        filepath = tmp_path / "designbuilder.idf"
        filepath.write_text("Version, 23.1.0.002;\nZone, MyZone;\n")
        doc = load_idf(filepath)
        assert doc.version == (23, 1, 0)
        assert "MyZone" in doc["Zone"]

    def test_four_part_version_get_idf_version(self, tmp_path: Path) -> None:
        filepath = tmp_path / "designbuilder.idf"
        filepath.write_text("Version,\n  23.1.0.002;                !- Version Identifier\n")
        assert get_idf_version(filepath) == (23, 1, 0)

    def test_two_part_version_loads(self, tmp_path: Path) -> None:
        filepath = tmp_path / "two_part.idf"
        filepath.write_text("Version, 23.1;\nZone, MyZone;\n")
        assert load_idf(filepath).version == (23, 1, 0)
        assert get_idf_version(filepath) == (23, 1, 0)

    def test_four_part_version_epjson(self, tmp_path: Path) -> None:
        filepath = tmp_path / "designbuilder.epJSON"
        filepath.write_text(json.dumps({"Version": {"Version 1": {"version_identifier": "23.1.0.002"}}}))
        assert parse_epjson(filepath).version == (23, 1, 0)
        assert get_epjson_version(filepath) == (23, 1, 0)


class TestIDFParserTypeCoercion:
    def test_numeric_fields_coerced(self, idf_file: Path) -> None:
        """Numeric fields should be coerced to float/int during parsing."""
        doc = parse_idf(idf_file)
        zone = doc["Zone"]["TestZone"]
        # Direction of relative north should be numeric
        direction = zone.direction_of_relative_north
        assert isinstance(direction, (int, float))

    def test_integer_fields_coerced(self, idf_file: Path) -> None:
        """Integer fields should be coerced to int during parsing."""
        doc = parse_idf(idf_file)
        zone = doc["Zone"]["TestZone"]
        multiplier = zone.multiplier
        assert isinstance(multiplier, int)

    def test_string_fields_preserved(self, idf_file: Path) -> None:
        """String fields should remain as strings."""
        doc = parse_idf(idf_file)
        material = doc["Material"]["TestMaterial"]
        assert material.roughness == "MediumSmooth"

    def test_fields_with_comments_parsed(self, tmp_path: Path) -> None:
        """IDF fields with inline comments should be parsed correctly."""
        content = """\
Version, 24.1;
Zone,
  TestZone,              !- Name
  0,                     !- Direction of Relative North
  0, 0, 0,               !- X,Y,Z Origin
  1,                     !- Type
  1;                     !- Multiplier
"""
        filepath = tmp_path / "comments.idf"
        filepath.write_text(content)
        doc = parse_idf(filepath)
        zone = doc["Zone"]["TestZone"]
        assert zone.name == "TestZone"


class TestGetIDFVersion:
    def test_basic(self, idf_file: Path) -> None:
        version = get_idf_version(idf_file)
        assert version == (24, 1, 0)

    def test_no_version_raises(self, tmp_path: Path) -> None:
        filepath = tmp_path / "no_version.idf"
        filepath.write_text("Zone, MyZone;")
        with pytest.raises(VersionNotFoundError):
            get_idf_version(filepath)


class TestVersionStatedLate:
    """A model may state its version anywhere; nothing in IDF puts it near the top.

    Three of the example files shipped with EnergyPlus 26.1.0 carry their
    ``Version`` object past the first 10 KB, at bytes 16,545, 12,988 and 10,507.
    Both detection paths used to read only that much and refused all three with
    ``VersionNotFoundError``, which names the file rather than the reader.
    """

    @staticmethod
    def _late_version_idf(path: Path, offset: int) -> Path:
        padding = "! padding comment to push the version object down\n" * 500
        assert len(padding) > offset
        path.write_text(f"{padding[:offset]}\nVersion, 24.1;\nZone, MyZone;\n")
        return path

    @pytest.mark.parametrize("offset", [10_507, 12_988, 16_545])
    def test_get_idf_version_reads_past_the_scan_window(self, tmp_path: Path, offset: int) -> None:
        filepath = self._late_version_idf(tmp_path / f"late_{offset}.idf", offset)
        assert get_idf_version(filepath) == (24, 1, 0)

    def test_get_idf_version_finds_a_version_split_by_the_window(self, tmp_path: Path) -> None:
        """The object may straddle the boundary, so the fallback re-searches from the start."""
        filepath = self._late_version_idf(tmp_path / "split.idf", 10_235)
        assert get_idf_version(filepath) == (24, 1, 0)

    def test_parse_idf_loads_a_model_stating_its_version_late(self, tmp_path: Path) -> None:
        filepath = self._late_version_idf(tmp_path / "late_parse.idf", 12_000)
        doc = parse_idf(filepath)
        assert doc.version == (24, 1, 0)
        assert doc["Zone"]["MyZone"] is not None


class TestIterIDFObjects:
    def test_basic(self, idf_file: Path) -> None:
        objects = list(iter_idf_objects(idf_file))
        types = [obj_type for obj_type, _, _ in objects]
        assert "Zone" in types
        assert "Material" in types

    def test_object_names(self, idf_file: Path) -> None:
        objects = list(iter_idf_objects(idf_file))
        names = {obj_name for _, obj_name, _ in objects}
        assert "TestZone" in names
        assert "TestMaterial" in names

    def test_yields_fields(self, idf_file: Path) -> None:
        for obj_type, _obj_name, fields in iter_idf_objects(idf_file):
            if obj_type == "Zone":
                assert isinstance(fields, list)
                assert len(fields) > 0
                break


# ---------------------------------------------------------------------------
# epJSON Parser
# ---------------------------------------------------------------------------


class TestParseEpJSON:
    def test_basic_load(self, epjson_file: Path) -> None:
        doc = parse_epjson(epjson_file)
        assert doc.version == (24, 1, 0)
        assert len(doc["Zone"]) == 1

    def test_load_with_version_override(self, epjson_file: Path) -> None:
        doc = parse_epjson(epjson_file, version=(24, 1, 0))
        assert doc.version == (24, 1, 0)

    def test_load_sets_filepath(self, epjson_file: Path) -> None:
        doc = parse_epjson(epjson_file)
        assert doc.filepath is not None

    def test_load_missing_file_raises(self) -> None:
        with pytest.raises(FileNotFoundError):
            parse_epjson(Path("/nonexistent/file.epJSON"))

    def test_zone_data(self, epjson_file: Path) -> None:
        doc = parse_epjson(epjson_file)
        zone = doc["Zone"]["TestZone"]
        assert zone.name == "TestZone"

    def test_multiple_types(self, epjson_file: Path) -> None:
        doc = parse_epjson(epjson_file)
        assert "Zone" in doc
        assert "Material" in doc
        assert "Construction" in doc


class TestEpJSONParserVersionDetection:
    def test_version_detected_major_minor(self, tmp_path: Path) -> None:
        """Test that version like '24.1' is parsed correctly."""
        data: dict[str, dict[str, dict[str, str]]] = {
            "Version": {"Version 1": {"version_identifier": "24.1"}},
            "Zone": {"Z1": {}},
        }
        filepath = tmp_path / "v24.epJSON"
        filepath.write_text(json.dumps(data))
        doc = parse_epjson(filepath)
        assert doc.version == (24, 1, 0)

    def test_version_detected_full(self, tmp_path: Path) -> None:
        """Test that version like '9.2.0' is parsed correctly."""
        data = {"Version": {"Version 1": {"version_identifier": "9.2.0"}}}
        filepath = tmp_path / "v9.epJSON"
        filepath.write_text(json.dumps(data))
        doc = parse_epjson(filepath)
        assert doc.version == (9, 2, 0)

    def test_version_detection_missing(self, tmp_path: Path) -> None:
        filepath = tmp_path / "no_version.epJSON"
        filepath.write_text(json.dumps({"Zone": {"Z1": {}}}))
        with pytest.raises(VersionNotFoundError):
            parse_epjson(filepath)


class TestGetEpJSONVersion:
    def test_basic(self, epjson_file: Path) -> None:
        version = get_epjson_version(epjson_file)
        assert version == (24, 1, 0)

    def test_no_version_raises(self, tmp_path: Path) -> None:
        filepath = tmp_path / "no_version.epJSON"
        filepath.write_text(json.dumps({"Zone": {"Z1": {}}}))
        with pytest.raises(VersionNotFoundError):
            get_epjson_version(filepath)


class TestLoadEpJSON:
    def test_raw_load(self, epjson_file: Path) -> None:
        data = raw_load_epjson(epjson_file)
        assert isinstance(data, dict)
        assert "Version" in data
        assert "Zone" in data


# ---------------------------------------------------------------------------
# High-level load functions
# ---------------------------------------------------------------------------


class TestHighLevelLoad:
    def test_load_idf(self, idf_file: Path) -> None:
        doc = load_idf(str(idf_file))
        assert doc.version == (24, 1, 0)
        assert len(doc["Zone"]) == 1

    def test_load_epjson(self, epjson_file: Path) -> None:
        doc = load_epjson(str(epjson_file))
        assert doc.version == (24, 1, 0)
        assert len(doc["Zone"]) == 1

    def test_load_idf_accepts_path(self, idf_file: Path) -> None:
        doc = load_idf(idf_file)
        assert doc.version == (24, 1, 0)
        assert len(doc["Zone"]) == 1

    def test_load_idf_with_diagnostics_accepts_path(self, idf_file: Path) -> None:
        result = load_idf_with_diagnostics(idf_file)
        assert len(result.document["Zone"]) == 1

    def test_load_epjson_accepts_path(self, epjson_file: Path) -> None:
        doc = load_epjson(epjson_file)
        assert doc.version == (24, 1, 0)
        assert len(doc["Zone"]) == 1

    def test_load_epjson_unknown_type_raises_like_load_idf(self, tmp_path: Path) -> None:
        """The same misspelt type stops both loaders, with the same diagnostic code."""
        from idfkit.exceptions import IDFParseError

        epjson_path = tmp_path / "bad.epJSON"
        epjson_path.write_text(
            json.dumps({
                "Version": {"Version 1": {"version_identifier": "24.1"}},
                "Zonee": {"A": {}},
                "Zone": {"Z": {}},
            })
        )
        idf_path = tmp_path / "bad.idf"
        idf_path.write_text("Version, 24.1;\nZonee, A;\nZone, Z;\n")

        with pytest.raises(IDFParseError, match="Did you mean 'Zone'") as from_epjson:
            load_epjson(epjson_path)
        with pytest.raises(IDFParseError) as from_idf:
            load_idf(idf_path)
        assert from_epjson.value.diagnostics[0].code == from_idf.value.diagnostics[0].code == "UnknownObjectType"

        lenient = load_epjson(epjson_path, strict_parsing=False)
        assert "Zonee" not in lenient.collections
        assert len(lenient["Zone"]) == 1


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------


class TestParserEdgeCases:
    def test_idf_with_empty_fields(self, tmp_path: Path) -> None:
        content = "Version, 24.1;\nZone, TestZone, , , , , , ;"
        filepath = tmp_path / "empty_fields.idf"
        filepath.write_text(content)
        doc = parse_idf(filepath)
        assert len(doc["Zone"]) == 1

    def test_idf_with_comments_only(self, tmp_path: Path) -> None:
        content = "! This is a comment\nVersion, 24.1;\n! Another comment\n"
        filepath = tmp_path / "comments.idf"
        filepath.write_text(content)
        doc = parse_idf(filepath)
        assert len(doc) == 1  # Only a Version object, no other objects
        assert "Version" in doc

    @pytest.mark.parametrize(
        ("zone_value", "obj_name"),
        [
            pytest.param("not a dict", None, id="string-type-value"),
            pytest.param([{"name": "Z1"}], None, id="list-type-value"),
            pytest.param({"Z1": {}, "Z2": "not a dict"}, "Z2", id="string-object"),
            pytest.param({"Z1": {}, "Z3": None}, "Z3", id="null-object"),
            pytest.param({"Z1": {}, "Z4": True}, "Z4", id="boolean-object"),
            pytest.param({"Z1": {}, "Z5": 3}, "Z5", id="number-object"),
        ],
    )
    def test_epjson_with_non_dict_value_raises_in_strict_parsing(
        self, tmp_path: Path, zone_value: object, obj_name: str | None
    ) -> None:
        """A type or object whose value is not a JSON object is not a model EnergyPlus reads."""
        data = {"Version": {"Version 1": {"version_identifier": "24.1"}}, "Zone": zone_value}
        filepath = tmp_path / "bad.epJSON"
        filepath.write_text(json.dumps(data))
        with pytest.raises(IDFParseError, match="Zone") as exc_info:
            parse_epjson(filepath)
        assert exc_info.value.diagnostics[0].obj_type == "Zone"
        assert exc_info.value.diagnostics[0].obj_name == obj_name

    def test_epjson_with_non_dict_value_warns_without_strict_parsing(self, tmp_path: Path) -> None:
        """Without strict parsing a non-object value is skipped, loudly."""
        data: dict[str, object] = {
            "Version": {"Version 1": {"version_identifier": "24.1"}},
            "Zone": {"Z1": {}, "Z2": "not a dict"},
            "Material": ["not a dict"],
        }
        filepath = tmp_path / "bad_obj.epJSON"
        filepath.write_text(json.dumps(data))
        with pytest.warns(UserWarning) as record:
            doc = parse_epjson(filepath, strict_parsing=False)
        messages = [str(w.message) for w in record]
        assert any("'Z2'" in m for m in messages)
        assert any("'Material'" in m for m in messages)
        assert [z.name for z in doc["Zone"]] == ["Z1"]
        assert len(doc["Material"]) == 0

    def test_iter_idf_objects_strips_comments(self, tmp_path: Path) -> None:
        """iter_idf_objects should not produce phantom objects from comments."""
        content = "Version, 24.1;\n! Comment with X,Y,Z format:\n! X,\n!   value1;\nZone,\n  TestZone,\n  0, 0, 0, 0;\n"
        filepath = tmp_path / "comments.idf"
        filepath.write_text(content)
        objects = list(iter_idf_objects(filepath))
        obj_types = [t for t, _, _ in objects]
        assert "Zone" in obj_types
        # Comments should NOT produce phantom objects
        assert all(t in ("Version", "Zone") for t in obj_types), (
            f"Phantom objects found: {[t for t in obj_types if t not in ('Version', 'Zone')]}"
        )

    def test_coerce_value_preserves_autosize_casing(self, tmp_path: Path) -> None:
        """Autosize/Autocalculate should not be lowercased by the parser."""
        content = """\
Version, 24.1;
Sizing:Zone,
  TestZone,
  SupplyAirTemperature, 14, ,
  SupplyAirTemperature, 40, ,
  0.0085, 0.008, , , ,
  DesignDay, 0, , , 0,
  DesignDay, 0, , , 0, ,
  No, NeutralSupplyAir,
  Autosize,
  Autosize;
"""
        filepath = tmp_path / "autosize.idf"
        filepath.write_text(content)
        doc = parse_idf(filepath)
        sz = doc["Sizing:Zone"][0]
        low_sp = sz.data.get("dedicated_outdoor_air_low_setpoint_temperature_for_design")
        # Should preserve the original casing, not lowercase it
        assert low_sp == "Autosize", f"Expected 'Autosize' but got {low_sp!r}"

    def test_schema_not_mutated_by_extensible_parsing(self, tmp_path: Path) -> None:
        """Parsing extensible nameless objects must not mutate the schema's field list."""
        from idfkit.schema import get_schema

        schema = get_schema((24, 1, 0))
        original_fields = list(schema.get_all_field_names("Output:Table:SummaryReports"))

        content = "Version, 24.1;\nOutput:Table:SummaryReports, AllSummary, ZoneComponentLoadSummary;\n"
        filepath = tmp_path / "reports.idf"
        filepath.write_text(content)
        parse_idf(filepath, schema=schema)

        after_fields = schema.get_all_field_names("Output:Table:SummaryReports")
        assert after_fields == original_fields, (
            f"Schema was mutated: started with {original_fields}, now {after_fields}"
        )

    def test_non_extensible_overflow_raises(self, tmp_path: Path) -> None:
        """Strict parsing should fail when non-extensible objects overflow fields."""
        content = """\
Version,24.1;
Building,
  My Building,
  0.0,
  Suburbs,
  0.04,
  0.4,
  FullExterior,
  25,
  6,
  UnexpectedTrailingField;
"""
        filepath = tmp_path / "overflow.idf"
        filepath.write_text(content)
        with pytest.raises(IDFParseError, match="not extensible") as exc_info:
            parse_idf(filepath)
        assert exc_info.value.diagnostics
        assert exc_info.value.diagnostics[0].line is not None

    def test_unknown_object_type_raises(self, tmp_path: Path) -> None:
        """Strict parsing should fail on unknown object types instead of silently skipping."""
        content = """\
Version,24.1;
Zone, KnownZone;
TotallyMadeUpObject, Foo;
"""
        filepath = tmp_path / "unknown_type.idf"
        filepath.write_text(content)
        with pytest.raises(IDFParseError, match="Unknown object type") as exc_info:
            parse_idf(filepath)
        assert exc_info.value.diagnostics[0].obj_type == "TotallyMadeUpObject"

    def test_invalid_field_bytes_strict_false_skips(self, tmp_path: Path) -> None:
        """Malformed bytes should be skipped (not leaked as UnicodeDecodeError) when strict=False."""
        content = b"Version,24.1;\nZone,\n  Bad\xffName,\n  0,0,0,0;\n"
        filepath = tmp_path / "bad_bytes.idf"
        filepath.write_bytes(content)

        doc = parse_idf(filepath, encoding="utf-8", strict_parsing=False)
        assert len(doc["Zone"]) == 0

    def test_invalid_field_bytes_strict_true_wrapped(self, tmp_path: Path) -> None:
        """Malformed bytes should raise IDFParseError with diagnostics when strict=True."""
        content = b"Version,24.1;\nZone,\n  Bad\xffName,\n  0,0,0,0;\n"
        filepath = tmp_path / "bad_bytes_strict.idf"
        filepath.write_bytes(content)

        with pytest.raises(IDFParseError, match="Failed to parse object") as exc_info:
            parse_idf(filepath, encoding="utf-8", strict_parsing=True)
        assert exc_info.value.diagnostics
        assert exc_info.value.diagnostics[0].obj_type == "Zone"


# ---------------------------------------------------------------------------
# Additional epJSON parser branch coverage
# ---------------------------------------------------------------------------


class TestEpJSONParserBranchCoverage:
    """Cover missing branches in epjson_parser.py."""

    def test_parse_with_schema_parameter_skips_auto_load(self, tmp_path: Path) -> None:
        """126->132: if schema is None → False, schema is used as provided."""
        from idfkit.epjson_parser import EpJSONParser
        from idfkit.schema import get_schema

        schema = get_schema((24, 1, 0))
        data = {"Version": {"Version 1": {"version_identifier": "24.1"}}, "Zone": {"Z1": {}}}
        filepath = tmp_path / "schema_provided.epJSON"
        filepath.write_text(json.dumps(data))
        parser = EpJSONParser(filepath, schema)
        doc = parser.parse((24, 1, 0))
        assert len(doc["Zone"]) == 1

    def test_detect_version_empty_identifier_raises(self, tmp_path: Path) -> None:
        """157->162 + 159->157: version_identifier is empty string → VersionNotFoundError."""
        data = {"Version": {"Version 1": {"version_identifier": ""}}}
        filepath = tmp_path / "empty_version.epJSON"
        filepath.write_text(json.dumps(data))
        with pytest.raises(VersionNotFoundError):
            parse_epjson(filepath)

    def test_parse_objects_without_schema_skips_schema_lookup(self, tmp_path: Path) -> None:
        """196->205: _parse_objects called with schema=None → if schema: is False, skip to line 205."""
        from idfkit import new_document
        from idfkit.epjson_parser import EpJSONParser

        filepath = tmp_path / "dummy.epJSON"
        filepath.write_text("{}")
        parser = EpJSONParser(filepath, None)
        doc = new_document()
        # Call _parse_objects directly with schema=None to exercise the 196->205 branch
        parser._parse_objects({"Zone": {"Z1": {}}}, doc, None)  # pyright: ignore[reportPrivateUsage]
        assert len(doc["Zone"]) == 1

    def test_parse_unknown_object_type_with_schema_raises(self, tmp_path: Path) -> None:
        """An object type the schema does not have stops the parse, as it does in an IDF."""
        from idfkit.epjson_parser import EpJSONParser
        from idfkit.exceptions import IDFParseError
        from idfkit.schema import get_schema

        schema = get_schema((24, 1, 0))
        data: dict[str, dict[str, dict[str, str]]] = {
            "Version": {"Version 1": {"version_identifier": "24.1"}},
            "Zonee": {"A": {}},
            "Zone": {"Z": {}},
        }
        filepath = tmp_path / "unknown_type.epJSON"
        filepath.write_text(json.dumps(data))
        with pytest.raises(IDFParseError, match=r"Unknown object type 'Zonee'\. Did you mean 'Zone'\?") as info:
            EpJSONParser(filepath, schema).parse((24, 1, 0))
        (diagnostic,) = info.value.diagnostics
        assert diagnostic.code == "UnknownObjectType"
        assert diagnostic.obj_type == "Zonee"
        assert diagnostic.obj_name == "A"
        assert diagnostic.filepath == str(filepath)

    def test_parse_unknown_object_type_skipped_without_strict_parsing(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """``strict_parsing=False`` skips the unknown type, logging it, and keeps the rest."""
        from idfkit.epjson_parser import EpJSONParser
        from idfkit.schema import get_schema

        schema = get_schema((24, 1, 0))
        data: dict[str, dict[str, dict[str, str]]] = {
            "Version": {"Version 1": {"version_identifier": "24.1"}},
            "Totally:UnknownType": {"Obj1": {"field": "value"}},
            "Zone": {"Z": {}},
        }
        filepath = tmp_path / "unknown_type.epJSON"
        filepath.write_text(json.dumps(data))
        with caplog.at_level("WARNING", logger="idfkit.epjson_parser"):
            doc = EpJSONParser(filepath, schema).parse((24, 1, 0), strict_parsing=False)
        assert "Totally:UnknownType" not in doc.collections
        assert len(doc["Zone"]) == 1
        assert "Unknown object type 'Totally:UnknownType'" in caplog.text

    def test_parse_unknown_field_raises_with_suggestion(self, tmp_path: Path) -> None:
        """A key no release ever had stops the parse: EnergyPlus would silently ignore its value."""
        data = {
            "Version": {"Version 1": {"version_identifier": "24.1"}},
            "Zone": {"Z1": {"ceiling_hieght": 3.0}},
        }
        filepath = tmp_path / "unknown_field.epJSON"
        filepath.write_text(json.dumps(data))
        with pytest.raises(
            IDFParseError, match=r"Unknown field 'ceiling_hieght' for Zone\. Did you mean 'ceiling_height'\?"
        ) as info:
            load_epjson(filepath)
        (diagnostic,) = info.value.diagnostics
        assert diagnostic.code == "InvalidField"
        assert diagnostic.obj_type == "Zone"
        assert diagnostic.obj_name == "Z1"

    def test_parse_unknown_fields_reported_together(self, tmp_path: Path) -> None:
        """Every unknown key in the file is a diagnostic of the one error."""
        data = {
            "Version": {"Version 1": {"version_identifier": "24.1"}},
            "Zone": {"Z1": {"ceiling_hieght": 3.0}, "Z2": {"x_orgin": 1.0}},
        }
        filepath = tmp_path / "unknown_fields.epJSON"
        filepath.write_text(json.dumps(data))
        with pytest.raises(IDFParseError) as info:
            load_epjson(filepath)
        assert [d.obj_name for d in info.value.diagnostics] == ["Z1", "Z2"]

    def test_parse_name_repeated_in_body_is_dropped(self, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
        """A ``name`` key repeated inside a named object's body loads; the object's key is its name."""
        data = {
            "Version": {"Version 1": {"version_identifier": "24.1"}},
            "Zone": {"Z1": {"name": "Z1", "x_origin": 1.0}, "Z2": {"name": "Other"}},
        }
        filepath = tmp_path / "body_name.epJSON"
        filepath.write_text(json.dumps(data))
        with caplog.at_level("WARNING", logger="idfkit.epjson_parser"):
            doc = load_epjson(filepath)
        assert doc["Zone"]["Z1"].data == {"x_origin": 1.0}
        assert doc["Zone"]["Z2"].data == {}
        assert "Zone 'Z1'" not in caplog.text
        assert "Zone 'Z2'" in caplog.text
        assert "'Other'" in caplog.text

    def test_parse_unknown_field_kept_without_strict_parsing(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """``strict_parsing=False`` keeps the key, as before, and logs it with the suggestion."""
        data = {
            "Version": {"Version 1": {"version_identifier": "24.1"}},
            "Zone": {"Z1": {"ceiling_hieght": 3.0}},
        }
        filepath = tmp_path / "unknown_field.epJSON"
        filepath.write_text(json.dumps(data))
        with caplog.at_level("WARNING", logger="idfkit.epjson_parser"):
            doc = load_epjson(filepath, strict_parsing=False)
        assert doc["Zone"]["Z1"].data == {"ceiling_hieght": 3.0}
        assert "Did you mean 'ceiling_height'?" in caplog.text

    def test_parse_field_an_earlier_release_had_is_kept(self, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
        """A field a release removed loads, logged: EnergyPlus's own example epJSON carries such keys."""
        data = {
            "Version": {"Version 1": {"version_identifier": "26.1"}},
            "FuelFactors": {"FuelFactors 1": {"existing_fuel_resource_name": "Electricity", "units_of_measure": "kg"}},
        }
        filepath = tmp_path / "obsolete_field.epJSON"
        filepath.write_text(json.dumps(data))
        with caplog.at_level("WARNING", logger="idfkit.epjson_parser"):
            doc = load_epjson(filepath)
        (fuel,) = doc["FuelFactors"]
        assert fuel.data["units_of_measure"] == "kg"
        assert "'units_of_measure' of FuelFactors" in caplog.text

    def test_build_field_order_none_when_no_base_names(self, tmp_path: Path) -> None:
        """Line 237: _build_field_order returns None when base_field_names is None."""
        from idfkit.epjson_parser import EpJSONParser

        # With no schema, base_field_names is None → returns None
        data = {"Version": {"Version 1": {"version_identifier": "24.1"}}, "Zone": {"Z1": {"x_origin": 1.0}}}
        filepath = tmp_path / "no_schema_build.epJSON"
        filepath.write_text(json.dumps(data))
        parser = EpJSONParser(filepath, None)
        doc = parser.parse((24, 1, 0), strict=False)
        assert len(doc["Zone"]) == 1

    def test_build_field_order_skips_existing_base_fields(self, tmp_path: Path) -> None:
        """A fixed field that shares its name with an extensible field stays a fixed field."""
        from idfkit.epjson_parser import EpJSONParser
        from idfkit.schema import get_schema

        schema = get_schema((24, 1, 0))
        # Site:SpectrumData: ext_field_names includes 'wavelength' AND 'wavelength' is in field_names
        data = {
            "Version": {"Version 1": {"version_identifier": "24.1"}},
            "Site:SpectrumData": {
                "Solar": {
                    "spectrum_data_type": "Solar",
                    "wavelength": 0.3,
                    "spectrum": 0.8,
                }
            },
        }
        filepath = tmp_path / "spectrum.epJSON"
        filepath.write_text(json.dumps(data))
        parser = EpJSONParser(filepath, schema)
        doc = parser.parse((24, 1, 0), strict=False)
        obj = doc["Site:SpectrumData"]["Solar"]
        assert obj.data == {"spectrum_data_type": "Solar", "wavelength": 0.3, "spectrum": 0.8}

    def test_get_epjson_version_empty_identifier_raises(self, tmp_path: Path) -> None:
        """316->325 + 318->316: version_identifier empty → VersionNotFoundError in get_epjson_version."""
        data = {"Version": {"Version 1": {"version_identifier": ""}}}
        filepath = tmp_path / "empty_ver.epJSON"
        filepath.write_text(json.dumps(data))
        with pytest.raises(VersionNotFoundError):
            get_epjson_version(filepath)


# ---------------------------------------------------------------------------
# Feature 002, US3: parse findings on both paths
# ---------------------------------------------------------------------------


def _write_idf(tmp_path: Path, body: str) -> Path:
    """Write *body* as a Latin-1 IDF file under *tmp_path*."""
    path = tmp_path / "model.idf"
    path.write_text(body, encoding="latin-1")
    return path


class TestParseDiagnostics:
    """What a parse reports, on the path that raises and the path that returns.

    The parity record described this gap as one-sided, "Python raises and TypeScript returns".
    Neither library ever did that: both default to strict and both raise. What actually differed
    was that Python's recoverable findings went to the logging module and nowhere else, so reaching
    them meant installing a handler before the parse, which is not one call.
    """

    RECOVERABLE = """Version,
  26.1;

NotARealObjectType,
  Whatever;

AlsoNotReal,
  Thing;

Building,
  Tower;
"""

    def test_still_raises_by_default(self, tmp_path: Path) -> None:
        """FR-014: the fatal path is untouched. This is what it did before feature 002."""
        path = _write_idf(tmp_path, self.RECOVERABLE)

        with pytest.raises(IDFParseError) as caught:
            parse_idf(path)

        assert caught.value.diagnostics
        assert caught.value.diagnostics[0].obj_type == "NotARealObjectType"

    def test_the_raise_carries_a_code(self, tmp_path: Path) -> None:
        path = _write_idf(tmp_path, self.RECOVERABLE)

        with pytest.raises(IDFParseError) as caught:
            parse_idf(path)

        # The corpus compares on (code, line, obj_type) and never on message text.
        #
        # `UnknownObjectType`, not `ParseError`: the same code the recoverable path reports for the
        # same input, and the same one the other language reports. A finding must not change kind
        # depending on which mode was asked for. It is the same finding on a different path.
        assert caught.value.diagnostics[0].code == "UnknownObjectType"
        assert caught.value.diagnostics[0].line == 4

    def test_returning_path_hands_back_document_and_findings(self, tmp_path: Path) -> None:
        """SC-006: one call, no prior configuration, and the findings arrive with the document."""
        path = _write_idf(tmp_path, self.RECOVERABLE)

        result = load_idf_with_diagnostics(str(path))

        assert len(result.document) == 2
        assert [d.code for d in result.diagnostics] == ["UnknownObjectType", "UnknownObjectType"]

    def test_one_finding_per_skip_not_one_per_type(self, tmp_path: Path) -> None:
        """The aggregate site reduced its findings to a set of type names before warning.

        A set collapses four skips of the same type into one and discards every position with it.
        The other language returns one finding per skip, positioned, so this does too.
        """
        body = "Version,\n  26.1;\n\nNotReal,\n  A;\n\nNotReal,\n  B;\n"
        path = _write_idf(tmp_path, body)

        result = load_idf_with_diagnostics(str(path))

        assert len(result.diagnostics) == 2
        assert [d.line for d in result.diagnostics] == [4, 7]

    def test_every_returned_finding_carries_a_position(self, tmp_path: Path) -> None:
        path = _write_idf(tmp_path, self.RECOVERABLE)

        result = load_idf_with_diagnostics(str(path))

        assert all(d.line is not None and d.column is not None for d in result.diagnostics)
        assert [d.line for d in result.diagnostics] == [4, 7]

    def test_returning_path_needs_no_prior_configuration(self, tmp_path: Path) -> None:
        """SC-006, stated as the reader meets it: import, call, read the findings."""
        path = _write_idf(tmp_path, self.RECOVERABLE)

        result = load_idf_with_diagnostics(str(path))

        assert result.document is not None
        assert result.diagnostics

    def test_logging_still_fires_for_a_caller_with_a_handler(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """FR-014, and the requirement most easily broken by accident.

        The findings were reachable only through the logging module before feature 002. That path
        is not replaced and not narrowed: a caller who installed a handler sees exactly what they
        saw, whether or not anybody calls the returning path.
        """
        path = _write_idf(tmp_path, self.RECOVERABLE)

        with caplog.at_level(logging.WARNING, logger="idfkit.idf_parser"):
            parse_idf(path, strict_parsing=False)

        assert any("Skipped 2 unknown object type(s)" in r.getMessage() for r in caplog.records)

    def test_logging_fires_on_the_returning_path_too(self, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
        path = _write_idf(tmp_path, self.RECOVERABLE)

        with caplog.at_level(logging.WARNING, logger="idfkit.idf_parser"):
            result = load_idf_with_diagnostics(str(path))

        assert result.diagnostics
        assert any("unknown object type" in r.getMessage().lower() for r in caplog.records)

    def test_a_reused_parser_does_not_accumulate_findings(self, tmp_path: Path) -> None:
        """Findings belong to one parse, not to the parser's whole life."""
        from idfkit.idf_parser import IDFParser

        path = _write_idf(tmp_path, self.RECOVERABLE)
        parser = IDFParser(path, get_schema(LATEST_VERSION), strict_parsing=False)

        parser.parse()
        first = len(parser.diagnostics)
        parser.parse()

        assert len(parser.diagnostics) == first


class TestMissingSemicolonBetweenObjects:
    """An object missing its ``;`` swallowed the next one: its type was read as part of a value.

    The finding is a diagnostic, never a parse failure, in either mode: a value written across two
    lines is legal IDF (``My`` then ``Zone,`` is the one name ``"My Zone"``), so the reader cannot
    tell the two shapes apart and must load both.
    """

    SWALLOWED = "Version, 24.1;\nZone, A, 0, 0, 0\nMaterial, M;\nZone, B;\n"

    @staticmethod
    def _strict_findings(path: Path) -> tuple[ParseDiagnostic, ...]:
        """The findings a strict parse recorded without stopping."""
        from idfkit.idf_parser import IDFParser

        parser = IDFParser(path, get_schema(LATEST_VERSION), strict_parsing=True)
        parser.parse()
        return parser.diagnostics

    def test_strict_parse_loads_and_records_the_finding_at_the_value(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        path = _write_idf(tmp_path, self.SWALLOWED)

        with caplog.at_level(logging.WARNING, logger="idfkit.idf_parser"):
            doc = load_idf(path)

        # The object is kept as read: the Material is inside the Zone's y origin.
        assert sorted(z.name for z in doc["Zone"]) == ["A", "B"]
        assert "Material" not in doc
        assert any("missing ';'" in r.getMessage() for r in caplog.records)
        (diagnostic,) = self._strict_findings(path)
        assert (diagnostic.code, diagnostic.line, diagnostic.obj_type, diagnostic.obj_name) == (
            "ParseError",
            2,
            "Zone",
            "A",
        )
        assert "'y_origin'" in diagnostic.message
        assert "before 'Material'" in diagnostic.message

    def test_with_comments_and_one_field_per_line(self, tmp_path: Path) -> None:
        body = "Version, 24.1;\nZone,\n  A,  !- Name\n  0  !- Direction\nMaterial:NoMass, M, Rough, 1;\n"

        result = load_idf_with_diagnostics(str(_write_idf(tmp_path, body)))

        (diagnostic,) = result.diagnostics
        assert diagnostic.line == 4
        assert "before 'Material:NoMass'" in diagnostic.message

    def test_returning_path_reports(self, tmp_path: Path) -> None:
        result = load_idf_with_diagnostics(str(_write_idf(tmp_path, self.SWALLOWED)))

        # One finding for one defect: the values read from the lost object are not also reported
        # as InvalidField, though they are not numbers.
        assert [(d.code, d.line, d.column, d.obj_type) for d in result.diagnostics] == [("ParseError", 2, 16, "Zone")]

    def test_extensible_field_is_named(self, tmp_path: Path) -> None:
        body = (
            "Version, 24.1;\nBuildingSurface:Detailed, W, Wall, C, Z, , Outdoors, , SunExposed, WindExposed, , 4,"
            " 0,0,0, 1,0,0, 1,1,0, 0,1,0\nZone, A;\n"
        )

        (diagnostic,) = self._strict_findings(_write_idf(tmp_path, body))

        assert "'vertex_z_coordinate (vertices item 4)'" in diagnostic.message

    def test_swallowed_name_reports_the_name_before_the_line_break(self, tmp_path: Path) -> None:
        result = load_idf_with_diagnostics(str(_write_idf(tmp_path, "Version, 24.1;\nZone, A\nMaterial, M;\n")))

        (diagnostic,) = result.diagnostics
        assert diagnostic.message.startswith("Field 'name' runs onto")
        assert diagnostic.obj_name == "A"
        assert "\n" not in diagnostic.message

    def test_a_value_across_two_lines_loads_in_both_modes(self, tmp_path: Path) -> None:
        """``My`` then ``Zone,`` is one legal name; strict parsing must not refuse it."""
        path = _write_idf(tmp_path, "Version, 24.1;\nZone,\n  My\n  Zone,\n  0.0;\n")

        assert len(load_idf(path)["Zone"]) == 1
        assert len(load_idf(path, strict_parsing=False)["Zone"]) == 1

    @pytest.mark.parametrize(
        "body",
        [
            "Version, 24.1;\nZone,\n  A\n  ,0;\n",  # comma at the start of the next line
            "Version, 24.1;\nZone,\n  A,\n  0\n  ;\n",  # semicolon on its own line
            "Version, 24.1;\nZone, A, 0\n  Office;\n",  # a line break, but no object type after it
        ],
    )
    def test_line_breaks_that_swallow_no_object_are_not_flagged(self, tmp_path: Path, body: str) -> None:
        result = load_idf_with_diagnostics(str(_write_idf(tmp_path, body)))

        assert not [d for d in result.diagnostics if "missing ';'" in d.message]


class TestUnterminatedObject:
    """A file that ends inside its last object, with no closing ``;`` (idfkit#187).

    The object pattern only matches text that reaches a semicolon, so the tail used to be dropped
    without a word. It is now the same finding on both paths: raised in strict mode, returned and
    logged otherwise, as ``ParseError`` at the line the object starts on.
    """

    TRUNCATED = "Version,\n  26.1;\n\nBuilding,\n  Conformance,\n  0;\n\nGlobalGeometryRules,\n  UpperLeft\n"

    def test_strict_parse_raises(self, tmp_path: Path) -> None:
        path = _write_idf(tmp_path, self.TRUNCATED)

        with pytest.raises(IDFParseError, match="Unterminated object") as caught:
            parse_idf(path)

        (diagnostic,) = caught.value.diagnostics
        assert diagnostic.code == "ParseError"
        assert diagnostic.line == 8
        assert diagnostic.column == 1
        assert diagnostic.obj_type == "GlobalGeometryRules"
        assert 'missing ";"' in diagnostic.message

    def test_returning_path_reports_and_keeps_the_rest(self, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
        path = _write_idf(tmp_path, self.TRUNCATED)

        with caplog.at_level(logging.WARNING, logger="idfkit.idf_parser"):
            result = load_idf_with_diagnostics(str(path))

        assert len(result.document["Building"]) == 1
        assert "GlobalGeometryRules" not in result.document
        assert [(d.code, d.line, d.obj_type) for d in result.diagnostics] == [("ParseError", 8, "GlobalGeometryRules")]
        assert any("unterminated" in r.getMessage().lower() for r in caplog.records)

    def test_issue_example(self, tmp_path: Path) -> None:
        path = _write_idf(tmp_path, "Version, 24.1;\nZone, Z1, 0")

        with pytest.raises(IDFParseError) as caught:
            parse_idf(path)

        assert caught.value.diagnostics[0].obj_type == "Zone"
        assert caught.value.diagnostics[0].line == 2

    def test_tail_without_a_comma_has_no_type(self, tmp_path: Path) -> None:
        path = _write_idf(tmp_path, "Version, 24.1;\nZone\n")

        result = load_idf_with_diagnostics(str(path))

        assert [(d.line, d.obj_type) for d in result.diagnostics] == [(2, None)]

    @pytest.mark.parametrize(
        "tail",
        ["", "\n", "   \n\t\n", "\n! a closing comment, with; punctuation\n", "\n!- no newline at end", "\x1a"],
    )
    def test_blank_or_comment_tail_is_not_an_error(self, tmp_path: Path, tail: str) -> None:
        path = _write_idf(tmp_path, "Version, 24.1;\nZone, Z1;" + tail)

        doc = parse_idf(path)

        assert len(doc["Zone"]) == 1

    def test_long_tail_does_not_backtrack(self, tmp_path: Path) -> None:
        """The old pattern backtracked exponentially: thirty characters took over one hundred seconds."""
        body = "Version, 24.1;\nZone,\n  Z1,\n" + "  0.0,\n" * 2000 + "  autocalculate\n"
        path = _write_idf(tmp_path, body)

        start = time.perf_counter()
        result = load_idf_with_diagnostics(str(path))

        assert time.perf_counter() - start < 5
        assert [d.obj_type for d in result.diagnostics] == ["Zone"]

    def test_object_patterns_do_not_backtrack_on_a_tail(self) -> None:
        """The patterns themselves, not just the bounded scan in front of them, are linear per attempt."""
        from idfkit.idf_parser import _CST_OBJECT_RE, _OBJECT_PATTERN

        tail = "Zone,\n" + "  a,\n" * 200
        start = time.perf_counter()

        assert _OBJECT_PATTERN.match(tail.encode()) is None
        assert _CST_OBJECT_RE.match(tail) is None
        assert time.perf_counter() - start < 5

    def test_preserve_formatting_reports_the_tail(self, tmp_path: Path) -> None:
        path = _write_idf(tmp_path, "Version, 24.1;\nZone,\n" + "  a,\n" * 50)

        start = time.perf_counter()
        result = load_idf_with_diagnostics(str(path), preserve_formatting=True)

        assert time.perf_counter() - start < 5
        # The tail cannot be linked to a parsed object, so the formatting tree is discarded too.
        assert result.diagnostics[0].obj_type == "Zone"
        assert "Unterminated" in result.diagnostics[0].message

    def test_iter_idf_objects_skips_the_tail(self, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
        path = _write_idf(tmp_path, self.TRUNCATED)

        with caplog.at_level(logging.WARNING, logger="idfkit.idf_parser"):
            types = [obj_type for obj_type, _, _ in iter_idf_objects(path)]

        assert types == ["Version", "Building"]
        assert any("unterminated" in r.getMessage().lower() for r in caplog.records)

    def test_tail_cut_inside_a_multibyte_character(self, tmp_path: Path) -> None:
        path = tmp_path / "cut.idf"
        path.write_bytes(b"Version, 24.1;\nZone, Z\xc3")

        with pytest.raises(IDFParseError) as caught:
            parse_idf(path, encoding="utf-8")

        assert caught.value.diagnostics[0].obj_type == "Zone"

    def test_tail_type_is_read_like_an_object_type(self, tmp_path: Path) -> None:
        path = _write_idf(tmp_path, "Version, 24.1;\nZone\n  Z1\n  , 0\n")

        result = load_idf_with_diagnostics(str(path))

        assert [(d.line, d.obj_type) for d in result.diagnostics] == [(2, None)]


class TestInvalidFieldDiagnostic:
    """idfkit#191: a value of the wrong kind is reported rather than stored in silence.

    The shape this catches is a missing semicolon swallowing the object below, which slides that
    object's type name into a numeric field. The field count still fits, so nothing overflows and
    no parser notices by counting: the caller gets a plausible document, one object short, with a
    type name where a number should be.
    """

    SWALLOWED = """Version,
  26.1;

Building,
  Conformance,
  0,
  ,
  ,
  ,
  ,
Timestep,
  4;
"""

    def test_reports_the_wrong_kind_of_value(self, tmp_path: Path) -> None:
        result = load_idf_with_diagnostics(str(_write_idf(tmp_path, self.SWALLOWED)))

        assert [(d.code, d.obj_type) for d in result.diagnostics] == [("InvalidField", "Building")]

    def test_points_at_the_field_not_at_the_object(self, tmp_path: Path) -> None:
        """Line 11 is the swallowed `Timestep,`. Line 4 is where Building starts.

        A finding on line 4 would be true and useless: the damage is seven lines further down.
        """
        result = load_idf_with_diagnostics(str(_write_idf(tmp_path, self.SWALLOWED)))

        assert result.diagnostics[0].line == 11
        assert result.diagnostics[0].obj_name == "Conformance"

    def test_the_parse_still_succeeds(self, tmp_path: Path) -> None:
        """FR-014: this adds a finding where there was silence, and changes nothing else.

        Strict parsing is the default and a value of the wrong kind does not stop it, so a caller
        reading strictly gets exactly the document they got before.
        """
        path = _write_idf(tmp_path, self.SWALLOWED)

        assert parse_idf(path) is not None

    def test_a_typo_in_a_number_loads_as_read_and_is_reported(self, tmp_path: Path) -> None:
        """``0.1O`` loads as the str ``"0.1O"`` in both modes; the finding says where it is."""
        path = _write_idf(tmp_path, "Version,24.1;\nMaterial,Brick,Rough,0.1O,0.9,1920,790;\n")

        assert parse_idf(path)["Material"]["Brick"].thickness == "0.1O"
        assert parse_idf(path, strict_parsing=False)["Material"]["Brick"].thickness == "0.1O"
        (diagnostic,) = load_idf_with_diagnostics(str(path)).diagnostics
        assert (diagnostic.code, diagnostic.line, diagnostic.column) == ("InvalidField", 2, 22)
        assert diagnostic.message == "Field 'thickness' expects a number, got '0.1O'"

    def test_validation_reports_the_value_a_strict_load_kept(self, tmp_path: Path) -> None:
        from idfkit.validation import validate_document

        doc = parse_idf(_write_idf(tmp_path, "Version,24.1;\nMaterial,Brick,Rough,0.1O,0.9,1920,790;\n"))

        result = validate_document(doc)

        assert [e.field for e in result.errors if e.obj_type == "Material"] == ["thickness"]

    def test_a_field_that_also_takes_a_sentinel_still_reports_text(self, tmp_path: Path) -> None:
        path = _write_idf(tmp_path, "Version,24.1;\nZone,Z,0,0,0,0,1,1,abc;\n")

        (diagnostic,) = load_idf_with_diagnostics(str(path)).diagnostics

        assert diagnostic.message == "Field 'ceiling_height' expects a number, got 'abc'"

    def test_an_extensible_value_is_not_a_finding(self, tmp_path: Path) -> None:
        """Only fixed fields are diagnosed on load, as in the TypeScript library: the example-file sweep
        holds the two to the same per-release counts. The value still loads as read, in strict mode too.
        """
        path = _write_idf(tmp_path, "Version,24.1;\nShading:Site:Detailed,S,,4,0,0,0,1,0,0,1,1,0,0,1.O,0;\n")

        assert load_idf_with_diagnostics(str(path)).diagnostics == ()
        doc = parse_idf(path)
        assert doc["Shading:Site:Detailed"]["S"].vertices[3]["vertex_y_coordinate"] == "1.O"

    def test_internal_reparses_keep_a_leniently_loaded_value(self, tmp_path: Path) -> None:
        """expand(), migrate() and DesignDayManager re-parse a file idfkit wrote from the user's document."""
        from idfkit.migration._reparse import parse_migrated_idf
        from idfkit.simulation.expand import _parse_expanded
        from idfkit.weather.designday import DesignDayManager
        from idfkit.writers import save_idf

        source = _write_idf(tmp_path, "Version,24.1;\nMaterial,Brick,Rough,0.1O,0.9,1920,790;\n")
        doc = parse_idf(source, strict_parsing=False)
        run_dir = tmp_path / "run"
        run_dir.mkdir()
        save_idf(doc, run_dir / "expanded.idf")

        expanded = _parse_expanded(run_dir, doc)
        migrated = parse_migrated_idf(run_dir / "expanded.idf", version=(24, 1, 0), strict=True)
        DesignDayManager(run_dir / "expanded.idf", version=(24, 1, 0))

        assert expanded["Material"]["Brick"].thickness == "0.1O"
        assert migrated["Material"]["Brick"].thickness == "0.1O"

    def test_a_parametric_expression_is_reported_and_loads_as_read(self, tmp_path: Path) -> None:
        """``=$name`` is not a number until ParametricPreprocessor runs, so it is a finding, and not fatal."""
        path = _write_idf(tmp_path, "Version,24.1;\nMaterial,M,Rough,=$insDepth * 2,0.9,1920,790;\n")

        (diagnostic,) = load_idf_with_diagnostics(str(path)).diagnostics

        assert diagnostic.message == "Field 'thickness' expects a number, got '=$insDepth * 2'"
        assert parse_idf(path)["Material"]["M"].thickness == "=$insDepth * 2"

    def test_a_sizing_sentinel_is_not_a_finding(self, tmp_path: Path) -> None:
        """The check that keeps this diagnostic worth reading.

        Across the 760 EnergyPlus example files, reading each field's own enum literally produced
        3,775 findings, every one against a model EnergyPlus accepts: its schema is stricter than
        its engine. Any numeric field takes a sizing sentinel, whatever its own enum says.
        """
        body = "Version,\n  26.1;\n\nPlantLoop,\n  Loop,\n  Water,\n  ,\n  ,\n  ,\n  ,\n  ,\n  ,\n  Autosize;\n"

        result = load_idf_with_diagnostics(str(_write_idf(tmp_path, body)))

        assert [d for d in result.diagnostics if d.code == "InvalidField"] == []

    def test_the_sentinel_check_is_case_insensitive(self, tmp_path: Path) -> None:
        # Real files write AUTOSIZE, autosize and AutoCalculate, all three.
        body = "Version,\n  26.1;\n\nPeople,\n  P,\n  Z,\n  Sched,\n  People,\n  1,\n  ,\n  ,\n  AUTOCALCULATE;\n"

        result = load_idf_with_diagnostics(str(_write_idf(tmp_path, body)))

        assert [d for d in result.diagnostics if d.code == "InvalidField"] == []

    def test_a_field_that_declares_a_string_branch_accepts_it(self, tmp_path: Path) -> None:
        """`anyOf: [{number}, {string}]` means the string branch's members are legal too."""
        from idfkit.idf_parser import _string_is_legal

        schema = get_schema(LATEST_VERSION).get_parsing_cache("PlantLoop")
        assert schema is not None

        assert _string_is_legal(schema.obj_schema, "plant_loop_volume", "Autocalculate")
        assert not _string_is_legal(schema.obj_schema, "plant_loop_volume", "Timestep")


def test_parse_result_is_constructible_through_its_subscripted_alias() -> None:
    """Python 3.10 cannot build a frozen, slotted generic dataclass through ``ParseResult[X](...)``."""
    from idfkit import new_document
    from idfkit.document import IDFDocument
    from idfkit.idf_parser import ParseResult

    doc = new_document()
    assert ParseResult[IDFDocument](document=doc, diagnostics=()).document is doc


class TestTextOutsideAnyObject:
    """Text the object pattern cannot match used to be dropped without a word.

    ``Type;`` is a legal object with every field left at its default, as EnergyPlus reads it.
    Anything else between objects (a type missing its ``,``, a stray line) is lost content: it
    raises with strict parsing and is reported otherwise.
    """

    def test_fieldless_object_is_parsed(self, tmp_path: Path) -> None:
        path = _write_idf(tmp_path, "Version,24.1;\nOutput:VariableDictionary;\nZone,Z1;\n")

        doc = parse_idf(path)

        (obj,) = doc["Output:VariableDictionary"]
        # Every field is unset, so EnergyPlus applies its defaults.
        assert obj.data == {}
        assert obj.name == ""
        assert [z.name for z in doc["Zone"]] == ["Z1"]

    def test_fieldless_object_at_the_end_and_in_any_case(self, tmp_path: Path) -> None:
        path = _write_idf(tmp_path, "Version,24.1;\nZone,Z1;\noutput:sqlite\n  ;\n")

        doc = parse_idf(path)

        assert len(doc["Output:SQLite"]) == 1

    def test_fieldless_object_round_trips_through_preserve_formatting(self, tmp_path: Path) -> None:
        body = "Version,24.1;\n\nOutput:VariableDictionary;\n\nZone,Z1;\n"
        path = _write_idf(tmp_path, body)

        result = load_idf_with_diagnostics(path, preserve_formatting=True)

        assert result.diagnostics == ()
        assert len(result.document["Output:VariableDictionary"]) == 1
        assert write_idf(result.document) == body

    @pytest.mark.parametrize(
        ("body", "line"),
        [
            pytest.param("Version,24.1;\nZone Z0;\nZone,Z1;\n", 2, id="type-missing-its-comma"),
            pytest.param("Version,24.1;\nthis is garbage\nZone,Z1;\n", 2, id="stray-line"),
            pytest.param("Version,24.1;\nZone,Z1;\n(junk)\nZone,Z2;\n", 3, id="junk-between-objects"),
        ],
    )
    def test_strict_parse_raises(self, tmp_path: Path, body: str, line: int) -> None:
        path = _write_idf(tmp_path, body)

        with pytest.raises(IDFParseError) as caught:
            parse_idf(path)

        (diagnostic,) = caught.value.diagnostics
        assert diagnostic.code == "ParseError"
        assert diagnostic.line == line

    def test_unknown_fieldless_type_is_skipped_when_not_strict(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Like any unknown type without strict parsing: skipped and logged, the rest kept."""
        path = _write_idf(tmp_path, "Version,24.1;\nZonee;\nZone,Z1;\n")

        with caplog.at_level("WARNING", logger="idfkit.idf_parser"):
            doc = parse_idf(path, strict_parsing=False)

        assert "Zonee" in caplog.text
        assert "Zonee" not in doc
        assert [z.name for z in doc["Zone"]] == ["Z1"]

    def test_unknown_fieldless_type_is_an_unknown_type(self, tmp_path: Path) -> None:
        path = _write_idf(tmp_path, "Version,24.1;\nZonee;\nZone,Z1;\n")

        with pytest.raises(IDFParseError, match="Unknown object type 'Zonee'") as caught:
            parse_idf(path)

        assert caught.value.diagnostics[0].code == "UnknownObjectType"

    def test_diagnostics_report_text_outside_any_object(self, tmp_path: Path) -> None:
        path = _write_idf(tmp_path, "Version,24.1;\nOutput:VariableDictionary;\nZone Z0;\nZone,Z1;\n")

        with pytest.warns(UserWarning, match="Zone Z0"):
            result = load_idf_with_diagnostics(path)

        assert [(d.code, d.line) for d in result.diagnostics] == [("ParseError", 3)]
        assert "Zone Z0" in result.diagnostics[0].message
        assert len(result.document["Output:VariableDictionary"]) == 1
        assert [z.name for z in result.document["Zone"]] == ["Z1"]

    def test_stray_semicolon_is_not_an_error(self, tmp_path: Path) -> None:
        path = _write_idf(tmp_path, "Version,24.1;\n;\nZone,Z1;;\n")

        doc = parse_idf(path)

        assert [z.name for z in doc["Zone"]] == ["Z1"]


_EPLUS_INPUT = Path(__file__).parent / "fixtures" / "energyplus_idf_input"


def _energyplus_input_error_line(case: str) -> int | None:
    """The line of the input error EnergyPlus 24.1.0 reported for *case*, or ``None`` (fixture README)."""
    import re

    found = re.search(rb"\*\* Severe  \*\* Line: (\d+)", (_EPLUS_INPUT / f"{case}.err").read_bytes())
    return int(found.group(1)) if found else None


class TestInputEnergyPlusReads:
    """What EnergyPlus 24.1.0 reads as blank, idfkit reads as blank; what it refuses, idfkit refuses.

    The verdicts come from the real runs kept in ``tests/fixtures/energyplus_idf_input``.
    """

    @pytest.mark.parametrize("encoding", [None, "utf-8", "latin-1", "cp1252"])
    def test_byte_order_mark_is_blank_whatever_the_encoding(self, encoding: str | None) -> None:
        assert _energyplus_input_error_line("bom") is None

        doc = parse_idf(_EPLUS_INPUT / "bom.idf", encoding=encoding)

        assert [z.name for z in doc["Zone"]] == ["Z1", "Z2"]

    def test_byte_order_mark_round_trips_under_latin_1(self, tmp_path: Path) -> None:
        result = load_idf_with_diagnostics(_EPLUS_INPUT / "bom.idf", encoding="latin-1", preserve_formatting=True)

        assert result.diagnostics == ()
        out = tmp_path / "out.idf"
        out.write_bytes(write_idf(result.document).encode("latin-1"))
        assert out.read_bytes() == (_EPLUS_INPUT / "bom.idf").read_bytes()

    @pytest.mark.parametrize("case", ["nbsp_latin1", "nbsp_utf8"])
    def test_no_break_space_between_objects_raises_where_energyplus_does(self, case: str) -> None:
        with pytest.raises(IDFParseError) as caught:
            parse_idf(_EPLUS_INPUT / f"{case}.idf")

        (diagnostic,) = caught.value.diagnostics
        assert diagnostic.line == _energyplus_input_error_line(case) == 3
        # The excerpt names the invisible character rather than quoting nothing.
        assert '""' not in diagnostic.message
        assert "\\xa0" in diagnostic.message

    def test_no_break_space_after_the_last_object_raises_where_energyplus_does(self) -> None:
        with pytest.raises(IDFParseError) as caught:
            parse_idf(_EPLUS_INPUT / "nbsp_eof.idf")

        (diagnostic,) = caught.value.diagnostics
        assert diagnostic.line == _energyplus_input_error_line("nbsp_eof") == 4
        assert '""' not in diagnostic.message
        assert "\\xa0" in diagnostic.message

    def test_no_break_space_is_skipped_with_a_visible_excerpt_when_not_strict(self) -> None:
        with pytest.warns(UserWarning, match=r"\\xa0"):
            result = load_idf_with_diagnostics(_EPLUS_INPUT / "nbsp_utf8.idf")

        assert [(d.code, d.line) for d in result.diagnostics] == [("ParseError", 3)]
        assert [z.name for z in result.document["Zone"]] == ["Z1", "Z2"]

    def test_type_missing_its_comma_raises_where_energyplus_does(self) -> None:
        with pytest.raises(IDFParseError, match="Zone Z0") as caught:
            parse_idf(_EPLUS_INPUT / "typo.idf")

        assert caught.value.diagnostics[0].line == _energyplus_input_error_line("typo") == 2

    def test_type_missing_its_comma_is_one_finding_with_preserve_formatting(self) -> None:
        with pytest.warns(UserWarning, match="Zone Z0"):
            result = load_idf_with_diagnostics(_EPLUS_INPUT / "typo.idf", preserve_formatting=True)

        assert [(d.code, d.line) for d in result.diagnostics] == [("ParseError", 2)]
        # The skipped text is kept verbatim, and an edit elsewhere still writes it back.
        assert write_idf(result.document) == (_EPLUS_INPUT / "typo.idf").read_text(encoding="latin-1")
        result.document["Zone"]["Z1"].x_origin = 5
        assert write_idf(result.document).startswith("Version,24.1;\nZone Z0;\n")


def _read_input_only(version: tuple[int, int, int]) -> list[str]:
    """The EnergyPlus *version* options that read an input file and stop.

    ``--convert-only`` arrived in EnergyPlus 9.3 ("Invalid option" before it), and 9.3.0 goes on to simulate
    after converting, exiting 1 on a valid model. Before 9.4 a design-day run (``-D``) reads the input the same
    way and reports the same input errors.
    """
    return ["--convert-only"] if version >= (9, 4, 0) else ["-D"]


@pytest.mark.integration
class TestInputFixturesAgainstEnergyPlus:
    """Re-run the fixture inputs through an installed EnergyPlus: its verdicts must still be the recorded ones."""

    @pytest.mark.parametrize("case", ["bom", "nbsp_latin1", "nbsp_utf8", "nbsp_eof", "typo"])
    def test_energyplus_reports_the_recorded_input_error(self, tmp_path: Path, case: str) -> None:
        import re
        import subprocess

        from idfkit.exceptions import EnergyPlusNotFoundError
        from idfkit.simulation import find_energyplus

        try:
            energyplus = find_energyplus()
        except EnergyPlusNotFoundError:
            pytest.skip("EnergyPlus not installed")
        if case != "typo" and energyplus.version < (9, 1, 0):
            pytest.skip(
                "EnergyPlus 8.9.0 and 9.0.1 read these bytes differently from 9.1.0+: a byte-order mark empties "
                "the model (\"Object required to validate 'required' properties\") and a lone A0 is read as blank"
            )
        subprocess.run(  # noqa: S603 - the executable is the discovered EnergyPlus
            [
                str(energyplus.executable),
                *_read_input_only(energyplus.version),
                "--output-directory",
                str(tmp_path),
                str(_EPLUS_INPUT / f"{case}.idf"),
            ],
            capture_output=True,
            check=False,
        )
        found = re.search(rb"\*\* Severe  \*\* Line: (\d+)", (tmp_path / "eplusout.err").read_bytes())
        assert (int(found.group(1)) if found else None) == _energyplus_input_error_line(case)
