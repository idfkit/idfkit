"""Tests for the validation module."""

from __future__ import annotations

import json
from pathlib import Path
from typing import ClassVar
from unittest.mock import patch

import pytest

from idfkit import IDFDocument, load_epjson, new_document, parse_idf
from idfkit.document import AnyIDFDocument
from idfkit.exceptions import (
    EnergyPlusNotFoundError,
    UnknownObjectTypeError,
    ValidationFailedError,
    closest_names,
)
from idfkit.objects import IDFCollection, IDFObject
from idfkit.schema import get_schema
from idfkit.validation import (
    Severity,
    ValidationError,
    ValidationResult,
    _object_rules,  # pyright: ignore[reportPrivateUsage]
    _unpopulated_reference_lists,  # pyright: ignore[reportPrivateUsage]
    _validate_field,  # pyright: ignore[reportPrivateUsage]
    _validate_field_range,  # pyright: ignore[reportPrivateUsage]
    _validate_field_type,  # pyright: ignore[reportPrivateUsage]
    _validate_object,  # pyright: ignore[reportPrivateUsage]
    validate_document,
    validate_object,
)
from idfkit.versions import ENERGYPLUS_VERSIONS

# ---------------------------------------------------------------------------
# ValidationError
# ---------------------------------------------------------------------------


class TestValidationError:
    def test_str_with_field(self) -> None:
        err = ValidationError(
            severity=Severity.ERROR,
            obj_type="Zone",
            obj_name="Z1",
            field="x_origin",
            message="Something wrong",
            code="E001",
        )
        s = str(err)
        assert "[ERROR]" in s
        assert "Zone:'Z1'" in s
        assert ".x_origin" in s
        assert "Something wrong" in s

    def test_str_without_field(self) -> None:
        err = ValidationError(
            severity=Severity.WARNING,
            obj_type="Zone",
            obj_name="Z1",
            field=None,
            message="Warning",
            code="W001",
        )
        s = str(err)
        assert "[WARNING]" in s
        assert ".x_origin" not in s


# ---------------------------------------------------------------------------
# ValidationResult
# ---------------------------------------------------------------------------


class TestValidationResult:
    def test_is_valid_no_errors(self) -> None:
        result = ValidationResult(errors=[], warnings=[], info=[])
        assert result.is_valid is True

    def test_is_valid_with_errors(self) -> None:
        err = ValidationError(Severity.ERROR, "Zone", "Z1", None, "Error", "E001")
        result = ValidationResult(errors=[err], warnings=[], info=[])
        assert result.is_valid is False

    def test_is_valid_warnings_only(self) -> None:
        warn = ValidationError(Severity.WARNING, "Zone", "Z1", None, "Warning", "W001")
        result = ValidationResult(errors=[], warnings=[warn], info=[])
        assert result.is_valid is True

    def test_total_issues(self) -> None:
        err = ValidationError(Severity.ERROR, "Zone", "Z1", None, "Error", "E001")
        warn = ValidationError(Severity.WARNING, "Zone", "Z1", None, "Warning", "W001")
        info = ValidationError(Severity.INFO, "Zone", "Z1", None, "Info", "I001")
        result = ValidationResult(errors=[err], warnings=[warn], info=[info])
        assert result.total_issues == 3

    def test_str(self) -> None:
        result = ValidationResult(errors=[], warnings=[], info=[])
        s = str(result)
        assert "0 errors" in s

    def test_str_many_errors_shows_overflow_message(self) -> None:
        errors = [ValidationError(Severity.ERROR, "Zone", "Z1", None, f"Error {i}", "E001") for i in range(15)]
        result = ValidationResult(errors=errors, warnings=[], info=[])
        s = str(result)
        assert "15 errors" in s
        assert "5 more errors" in s

    def test_str_exactly_ten_errors_no_overflow(self) -> None:
        errors = [ValidationError(Severity.ERROR, "Zone", "Z1", None, f"Error {i}", "E001") for i in range(10)]
        result = ValidationResult(errors=errors, warnings=[], info=[])
        s = str(result)
        assert "more errors" not in s

    def test_bool_valid(self) -> None:
        result = ValidationResult(errors=[], warnings=[], info=[])
        assert bool(result) is True

    def test_bool_invalid(self) -> None:
        err = ValidationError(Severity.ERROR, "Zone", "Z1", None, "Error", "E001")
        result = ValidationResult(errors=[err], warnings=[], info=[])
        assert bool(result) is False


# ---------------------------------------------------------------------------
# validate_document
# ---------------------------------------------------------------------------


class TestValidateDocument:
    def test_validate_empty_doc(self, empty_doc: IDFDocument) -> None:
        result = validate_document(empty_doc)
        assert result.is_valid

    def test_validate_simple_doc(self, simple_doc: IDFDocument) -> None:
        result = validate_document(simple_doc)
        # simple_doc has valid references and required fields — no errors expected
        assert result.errors == []

    def test_validate_no_schema(self) -> None:
        doc = IDFDocument()  # No schema loaded
        result = validate_document(doc)
        # Should warn about missing schema
        assert len(result.warnings) > 0
        assert result.warnings[0].code == "W001"

    def test_validate_specific_object_types(self, simple_doc: IDFDocument) -> None:
        result = validate_document(simple_doc, object_types=["Zone"])
        # Scoping to Zone only: no errors expected for a well-formed zone
        assert result.errors == []

    def test_validate_check_references_disabled(self, simple_doc: IDFDocument) -> None:
        result = validate_document(simple_doc, check_references=False)
        # With reference checking disabled, no E009 errors should appear
        ref_errors = [e for e in result.errors if e.code == "E009"]
        assert ref_errors == []

    def test_validate_all_checks_disabled(self, simple_doc: IDFDocument) -> None:
        result = validate_document(
            simple_doc,
            check_references=False,
            check_required=False,
            check_types=False,
            check_ranges=False,
        )
        # With every check disabled, no errors should be produced
        assert result.errors == []


class TestValidateReferences:
    def test_dangling_reference_detected(self, empty_doc: IDFDocument) -> None:
        """Add a People object that references a non-existent zone."""
        # Using validate=False since we're testing document-level reference validation,
        # not add-time validation
        empty_doc.add(
            "People",
            "TestPeople",
            {
                "zone_or_zonelist_or_space_or_spacelist_name": "NonexistentZone",
                "number_of_people_schedule_name": "NonexistentSchedule",
            },
            validate=False,
        )
        result = validate_document(empty_doc, check_references=True)
        # Should find dangling references
        ref_errors = [e for e in result.errors if e.code == "E009"]
        assert len(ref_errors) > 0

    def test_dangling_reference_quotes_value_and_suggests(self, simple_doc: IDFDocument) -> None:
        simple_doc["BuildingSurface:Detailed"]["TestWall"].construction_name = "TestConstructon"
        result = validate_document(simple_doc, check_references=True)
        [error] = [e for e in result.errors if e.code == "E009"]
        assert error.message == (
            "Reference to non-existent object 'TestConstructon' (looked up in ConstructionNames). "
            "Did you mean 'TestConstruction'?"
        )

    def test_dangling_reference_without_close_name(self, simple_doc: IDFDocument) -> None:
        simple_doc["BuildingSurface:Detailed"]["TestWall"].construction_name = "Something Else"
        result = validate_document(simple_doc, check_references=True)
        [error] = [e for e in result.errors if e.code == "E009"]
        assert "'Something Else'" in error.message
        assert "Did you mean" not in error.message

    def test_dangling_suggestion_computed_once_per_target(self, simple_doc: IDFDocument) -> None:
        """Many edges to one missing name share one did-you-mean search."""
        for i in range(20):
            simple_doc.add(
                "People",
                f"People {i}",
                {"zone_or_zonelist_or_space_or_spacelist_name": "TestZon"},
                validate=False,
            )
        with patch("idfkit.validation.closest_names", wraps=closest_names) as spy:
            result = validate_document(simple_doc, check_references=True)
        zone_errors = [
            e for e in result.errors if e.code == "E009" and e.field == "zone_or_zonelist_or_space_or_spacelist_name"
        ]
        assert len(zone_errors) == 20
        assert all("Did you mean 'TestZone'?" in e.message for e in zone_errors)
        assert spy.call_count == 1

    def test_reference_to_wrong_object_type(self) -> None:
        """A schedule field naming a Zone is reported, though a Zone of that name exists."""
        doc = new_document(version=(26, 1, 0))
        doc.add("Zone", "Office")
        doc.add("Schedule:Constant", "Occ", hourly_value=1)
        people = doc.add(
            "People",
            "P",
            zone_or_zonelist_or_space_or_spacelist_name="Office",
            number_of_people_schedule_name="Occ",
            activity_level_schedule_name="Occ",
            number_of_people_calculation_method="People",
            number_of_people=3,
        )
        people.number_of_people_schedule_name = "Office"
        [error] = [e for e in validate_document(doc).errors if e.code == "E009"]
        assert error.field == "number_of_people_schedule_name"
        assert error.message.startswith("Reference to 'Office', which is a Zone, not in ScheduleNames")

    def test_construction_field_naming_a_material(self, simple_doc: IDFDocument) -> None:
        simple_doc["BuildingSurface:Detailed"]["TestWall"].construction_name = "TestMaterial"
        [error] = [e for e in validate_document(simple_doc).errors if e.code == "E009"]
        assert "which is a Material, not in ConstructionNames" in error.message

    def test_reference_to_akin_type_passes(self) -> None:
        """A window where the object_list asks for SurfaceNames is accepted, as EnergyPlus accepts it."""
        doc = new_document(version=(26, 1, 0))
        doc.add("FenestrationSurface:Detailed", "Win", validate=False)
        doc.add("SurfaceProperty:LocalEnvironment", "Env", exterior_surface_name="Win", validate=False)
        assert [e for e in validate_document(doc).errors if e.code == "E009"] == []

    @pytest.mark.parametrize("schedule_type", ["Schedule:Day:Hourly", "Schedule:Week:Daily"])
    def test_schedule_field_naming_a_day_or_week_schedule(self, schedule_type: str) -> None:
        """A day or week schedule is a part of a schedule, not one: EnergyPlus rejects it there."""
        doc = new_document(version=(26, 1, 0))
        doc.add("Zone", "Office")
        doc.add(schedule_type, "Part", validate=False)
        doc.add(
            "People",
            "P",
            zone_or_zonelist_or_space_or_spacelist_name="Office",
            number_of_people_schedule_name="Part",
            number_of_people_calculation_method="People",
            number_of_people=3,
            validate=False,
        )
        errors = [e for e in validate_document(doc).errors if e.code == "E009"]
        assert [e.field for e in errors] == ["number_of_people_schedule_name"]
        assert f"which is a {schedule_type}, not in ScheduleNames" in errors[0].message

    def test_zone_field_naming_a_zone_list(self, simple_doc: IDFDocument) -> None:
        """A ZoneList groups zones; a field that asks for ZoneNames does not take one."""
        simple_doc.add("ZoneList", "All Zones", validate=False)
        simple_doc["BuildingSurface:Detailed"]["TestWall"].zone_name = "All Zones"
        [error] = [e for e in validate_document(simple_doc).errors if e.code == "E009"]
        assert "which is a ZoneList, not in ZoneNames" in error.message

    def test_valid_references_pass(self, simple_doc: IDFDocument) -> None:
        result = validate_document(simple_doc, check_references=True)
        # TestConstruction→TestMaterial and TestWall→TestZone are all valid references
        ref_errors = [e for e in result.errors if e.code == "E009"]
        assert ref_errors == []


class TestValidateSingletons:
    """Tests for maxProperties (singleton) constraint checking in validate_document."""

    def _force_duplicate_singleton(self, doc: IDFDocument, obj_type: str) -> None:
        """Bypass add() singleton guard by inserting directly into the collection."""
        key = obj_type.upper()
        if key not in {k.upper(): k for k in doc.collections}:
            collection = IDFCollection(obj_type)
            doc._collections[obj_type] = collection  # pyright: ignore[reportPrivateUsage]
        collection = doc[obj_type]
        obj = IDFObject(obj_type, "")
        collection._items.append(obj)  # pyright: ignore[reportPrivateUsage]

    def test_singleton_violation_detected(self, empty_doc: IDFDocument) -> None:
        """A singleton type with >1 instance should produce an E010 error."""
        empty_doc.add("Timestep", number_of_timesteps_per_hour=4)
        self._force_duplicate_singleton(empty_doc, "Timestep")

        result = validate_document(empty_doc)
        singleton_errors = [e for e in result.errors if e.code == "E010"]
        assert len(singleton_errors) == 1
        assert "Timestep" in singleton_errors[0].message
        assert "2 instances" in singleton_errors[0].message

    def test_singleton_valid_passes(self, empty_doc: IDFDocument) -> None:
        """A singleton type with exactly 1 instance should pass."""
        empty_doc.add("Timestep", number_of_timesteps_per_hour=4)
        result = validate_document(empty_doc)
        singleton_errors = [e for e in result.errors if e.code == "E010"]
        assert len(singleton_errors) == 0

    def test_singleton_check_disabled(self, empty_doc: IDFDocument) -> None:
        """check_singletons=False should skip singleton validation."""
        empty_doc.add("Timestep", number_of_timesteps_per_hour=4)
        self._force_duplicate_singleton(empty_doc, "Timestep")

        result = validate_document(empty_doc, check_singletons=False)
        singleton_errors = [e for e in result.errors if e.code == "E010"]
        assert len(singleton_errors) == 0

    def test_singleton_check_respects_object_types_filter(self, empty_doc: IDFDocument) -> None:
        """Singleton check should only apply to filtered object types."""
        empty_doc.add("Timestep", number_of_timesteps_per_hour=4)
        self._force_duplicate_singleton(empty_doc, "Timestep")

        # Filter to Zone only — Timestep singleton violation should not appear
        result = validate_document(empty_doc, object_types=["Zone"])
        singleton_errors = [e for e in result.errors if e.code == "E010"]
        assert len(singleton_errors) == 0


class TestSeverityEnum:
    def test_values(self) -> None:
        assert Severity.ERROR.value == "error"
        assert Severity.WARNING.value == "warning"
        assert Severity.INFO.value == "info"


# ---------------------------------------------------------------------------
# validate_object (public API)
# ---------------------------------------------------------------------------


class TestValidateObjectPublicApi:
    def test_valid_object_returns_no_errors(self) -> None:
        schema = get_schema((24, 1, 0))
        doc = new_document(version=(24, 1, 0))
        zone = doc.add("Zone", "Z1")
        errors = validate_object(zone, schema)
        assert isinstance(errors, list)

    def test_unknown_type_returns_warning(self) -> None:
        schema = get_schema((24, 1, 0))
        obj = IDFObject(obj_type="FakeObjectType999", name="x")
        errors = validate_object(obj, schema)
        assert any(e.code == "W002" for e in errors)


# ---------------------------------------------------------------------------
# _validate_object (unknown type / unknown field)
# ---------------------------------------------------------------------------


class TestValidateObjectUnknownType:
    def test_unknown_object_type_produces_w002(self) -> None:
        schema = get_schema((24, 1, 0))
        obj = IDFObject(obj_type="NotARealType", name="test")
        errors = _validate_object(obj, schema)
        assert len(errors) == 1
        assert errors[0].code == "W002"
        assert errors[0].severity == Severity.WARNING


class TestKnownKeysAgreeWithValidation:
    def test_parsing_cache_known_keys_match_w003(self) -> None:
        """add() refuses against ParsingCache.known_keys and W003 against the compiled rules; one set."""
        for version in ENERGYPLUS_VERSIONS:
            schema = get_schema(version)
            for obj_type in schema.object_types:
                cache = schema.get_parsing_cache(obj_type)
                rules = _object_rules(schema, obj_type)
                assert cache is not None
                assert rules is not None
                assert cache.known_keys == frozenset(rules.fields), (version, obj_type)


class TestValidateObjectUnknownField:
    def test_unknown_field_on_non_extensible_produces_w003(self) -> None:
        schema = get_schema((24, 1, 0))
        obj = IDFObject(obj_type="Zone", name="Z1", data={"not_a_real_field": "value"})
        errors = _validate_object(obj, schema, check_unknown=True)
        assert any(e.code == "W003" for e in errors)

    def test_unknown_field_on_extensible_produces_w003(self) -> None:
        """An extensible type has no licence for keys its schema does not name."""
        schema = get_schema((24, 1, 0))
        obj = IDFObject(obj_type="Output:Table:SummaryReports", name="", data={"report_1": "AllSummary"})
        errors = _validate_object(obj, schema, check_unknown=True)
        assert [(e.code, e.field) for e in errors] == [("W003", "report_1")]

    def test_extensible_wrapper_key_is_not_unknown(self) -> None:
        schema = get_schema((24, 1, 0))
        obj = IDFObject(
            obj_type="Output:Table:SummaryReports",
            name="",
            data={"reports": [{"report_name": "AllSummary"}]},
        )
        errors = _validate_object(obj, schema, check_unknown=True)
        assert not any(e.code == "W003" for e in errors)

    def test_unknown_field_on_extensible_surface_produces_w003(self) -> None:
        schema = get_schema((24, 1, 0))
        obj = IDFObject(
            obj_type="BuildingSurface:Detailed",
            name="Wall1",
            data={"vertex_999_x_coordinate": 1.0},
        )
        errors = _validate_object(obj, schema, check_unknown=True)
        assert any(e.code == "W003" and e.field == "vertex_999_x_coordinate" for e in errors)

    @pytest.mark.parametrize("value", [None, ""])
    def test_blank_unknown_field_produces_w003(self, value: str | None) -> None:
        """A blank value does not make an unknown key known; add() would store it otherwise."""
        schema = get_schema((24, 1, 0))
        obj = IDFObject(obj_type="Zone", name="Z1", data={"not_a_real_field": value})
        errors = _validate_object(obj, schema, check_unknown=True)
        assert [(e.code, e.field) for e in errors] == [("W003", "not_a_real_field")]

    @pytest.mark.parametrize(
        ("obj_type", "field"),
        [("Zone", "not_a_real_field"), ("Output:Table:SummaryReports", "report_1")],
    )
    def test_unknown_field_skipped_when_check_unknown_false(self, obj_type: str, field: str) -> None:
        schema = get_schema((24, 1, 0))
        obj = IDFObject(obj_type=obj_type, name="x", data={field: "value"})
        errors = _validate_object(obj, schema, check_unknown=False)
        assert not any(e.code == "W003" for e in errors)

    def test_validate_document_reports_unknown_extensible_key(self, tmp_path: Path) -> None:
        """A file loaded with ``strict_parsing=False`` keeps such a key; validation reports it."""
        path = tmp_path / "model.epJSON"
        path.write_text(
            json.dumps({
                "Version": {"Version 1": {"version_identifier": "24.1"}},
                "Output:Table:SummaryReports": {"Output:Table:SummaryReports 1": {"report_1": "AllSummary"}},
            })
        )
        result = validate_document(load_epjson(path, strict_parsing=False))
        assert any(w.code == "W003" and w.field == "report_1" for w in result.warnings)


# ---------------------------------------------------------------------------
# validate_document severity routing (warnings / info to correct buckets)
# ---------------------------------------------------------------------------


class TestValidateDocumentSeverityRouting:
    def test_object_warning_goes_to_warnings_list(self) -> None:
        """Objects of unknown type produce W002 warnings routed to result.warnings."""
        doc = new_document(version=(24, 1, 0))
        fake_type = "FakeObjectType999"
        coll: IDFCollection[IDFObject] = IDFCollection(fake_type)  # pyright: ignore[reportUnknownVariableType]
        coll._items.append(IDFObject(obj_type=fake_type, name="fake1"))  # pyright: ignore[reportPrivateUsage]
        doc._collections[fake_type] = coll  # pyright: ignore[reportPrivateUsage]

        result = validate_document(doc, object_types=[fake_type])
        assert any(e.code == "W002" for e in result.warnings)

    def test_info_severity_goes_to_info_list(self) -> None:
        """ValidationErrors with INFO severity end up in result.info."""
        info_err = ValidationError(Severity.INFO, "Zone", "Z1", None, "Info msg", "I001")
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Z1")  # add before patching so add-time validation runs normally

        with patch("idfkit.validation._validate_object", return_value=[info_err]):
            result = validate_document(doc, object_types=["Zone"])

        assert any(e.code == "I001" for e in result.info)

    def test_reference_warning_goes_to_warnings_list(self) -> None:
        """Reference errors with WARNING severity end up in result.warnings."""
        warn_err = ValidationError(Severity.WARNING, "Zone", "Z1", "field", "Ref warning", "W099")
        doc = new_document(version=(24, 1, 0))

        with patch("idfkit.validation._validate_references", return_value=[warn_err]):
            result = validate_document(doc, object_types=[])

        assert any(e.code == "W099" for e in result.warnings)


# ---------------------------------------------------------------------------
# _validate_field_type
# ---------------------------------------------------------------------------


class TestValidateFieldType:
    def _obj(self) -> IDFObject:
        return IDFObject(obj_type="Zone", name="Z1")

    def test_anyof_valid_value(self) -> None:
        field_schema: dict[str, object] = {"anyOf": [{"type": "number"}, {"type": "string"}]}
        errors = _validate_field(self._obj(), "f", 42.0, field_schema)
        assert errors == []

    def test_anyof_invalid_value(self) -> None:
        field_schema: dict[str, object] = {"anyOf": [{"type": "number"}]}
        errors = _validate_field(self._obj(), "f", "not_a_number", field_schema)
        assert any(e.code == "E002" for e in errors)

    def test_single_type_mismatch(self) -> None:
        field_schema: dict[str, object] = {"type": "number"}
        errors = _validate_field_type(self._obj(), "f", "not_a_number", field_schema)
        assert any(e.code == "E003" for e in errors)

    def test_enum_valid_case_insensitive(self) -> None:
        field_schema: dict[str, object] = {"enum": ["Yes", "No"]}
        errors = _validate_field_type(self._obj(), "f", "yes", field_schema)
        assert errors == []

    def test_enum_invalid_string(self) -> None:
        field_schema: dict[str, object] = {"enum": ["Yes", "No"]}
        errors = _validate_field_type(self._obj(), "f", "Maybe", field_schema)
        assert any(e.code == "E004" for e in errors)

    def test_enum_invalid_non_string(self) -> None:
        field_schema: dict[str, object] = {"enum": [1, 2, 3]}
        errors = _validate_field_type(self._obj(), "f", 99, field_schema)
        assert any(e.code == "E004" for e in errors)


# ---------------------------------------------------------------------------
# _value_matches_type (exercised via _validate_field_type)
# ---------------------------------------------------------------------------


class TestValueMatchesType:
    def _obj(self) -> IDFObject:
        return IDFObject(obj_type="Zone", name="Z1")

    def test_number_accepts_int_and_float(self) -> None:
        for val in (1, 1.5):
            errors = _validate_field_type(self._obj(), "f", val, {"type": "number"})
            assert errors == [], f"Expected no errors for {val!r}"

    def test_number_rejects_string(self) -> None:
        errors = _validate_field_type(self._obj(), "f", "oops", {"type": "number"})
        assert any(e.code == "E003" for e in errors)

    def test_integer_accepts_whole_float(self) -> None:
        errors = _validate_field_type(self._obj(), "f", 3.0, {"type": "integer"})
        assert errors == []

    def test_integer_rejects_fractional_float(self) -> None:
        errors = _validate_field_type(self._obj(), "f", 3.5, {"type": "integer"})
        assert any(e.code == "E003" for e in errors)

    def test_string_rejects_int(self) -> None:
        errors = _validate_field_type(self._obj(), "f", 42, {"type": "string"})
        assert any(e.code == "E003" for e in errors)

    def test_boolean_accepts_bool(self) -> None:
        errors = _validate_field_type(self._obj(), "f", True, {"type": "boolean"})
        assert errors == []

    def test_boolean_rejects_int(self) -> None:
        errors = _validate_field_type(self._obj(), "f", 1, {"type": "boolean"})
        assert any(e.code == "E003" for e in errors)

    def test_array_accepts_list(self) -> None:
        errors = _validate_field_type(self._obj(), "f", [1, 2], {"type": "array"})
        assert errors == []

    def test_array_rejects_dict(self) -> None:
        errors = _validate_field_type(self._obj(), "f", {}, {"type": "array"})
        assert any(e.code == "E003" for e in errors)

    def test_object_accepts_dict(self) -> None:
        errors = _validate_field_type(self._obj(), "f", {"key": "val"}, {"type": "object"})
        assert errors == []

    def test_object_rejects_list(self) -> None:
        errors = _validate_field_type(self._obj(), "f", [], {"type": "object"})
        assert any(e.code == "E003" for e in errors)


# ---------------------------------------------------------------------------
# _validate_field_range
# ---------------------------------------------------------------------------


class TestValidateObjectNullFieldSkipped:
    def test_none_value_in_data_is_skipped(self) -> None:
        """Fields with None value in obj.data are skipped (no type/range checks)."""
        schema = get_schema((24, 1, 0))
        obj = IDFObject(obj_type="Zone", name="Z1", data={"x_origin": None, "y_origin": 0.0})
        errors = _validate_object(obj, schema)
        assert not any(e.field == "x_origin" for e in errors)

    def test_empty_string_value_in_data_is_skipped(self) -> None:
        """Fields with empty string value are skipped."""
        schema = get_schema((24, 1, 0))
        obj = IDFObject(obj_type="Zone", name="Z1", data={"x_origin": "", "y_origin": 0.0})
        errors = _validate_object(obj, schema)
        assert not any(e.field == "x_origin" for e in errors)


class TestValueMatchesTypeEnumBranch:
    """Tests for the enum-only branch in _value_matches_type (no 'type' key, has 'enum')."""

    def _obj(self) -> IDFObject:
        return IDFObject(obj_type="Zone", name="Z1")

    def test_anyof_subschema_enum_match(self) -> None:
        """A branch with only 'enum' (no 'type') constrains nothing on type; the enum passes."""
        field_schema: dict[str, object] = {"anyOf": [{"enum": ["Yes", "No"]}, {"type": "string"}]}
        errors = _validate_field(self._obj(), "f", "Yes", field_schema)
        assert errors == []

    def test_anyof_subschema_enum_no_match_reports_enum_violation(self) -> None:
        """A typeless branch is satisfied on type, so its enum failure is E004, not E002.

        E002 is reserved for a value that matches no branch on *type*. A branch with no
        ``type`` key imposes no type constraint, so the value matches it and then fails
        its enum.
        """
        field_schema: dict[str, object] = {"anyOf": [{"enum": ["Yes", "No"]}]}
        errors = _validate_field(self._obj(), "f", "Maybe", field_schema)
        assert [e.code for e in errors] == ["E004"]

    def test_anyof_subschema_no_type_no_enum_assumes_valid(self) -> None:
        """A branch with neither 'type' nor 'enum' constrains nothing and matches any value."""
        field_schema: dict[str, object] = {"anyOf": [{"description": "anything goes"}]}
        errors = _validate_field(self._obj(), "f", "anything", field_schema)
        assert errors == []


class TestValidateFieldRange:
    def _obj(self) -> IDFObject:
        return IDFObject(obj_type="Zone", name="Z1")

    def test_below_minimum(self) -> None:
        errors = _validate_field_range(self._obj(), "thickness", -1.0, {"minimum": 0.0})
        assert any(e.code == "E005" for e in errors)

    def test_at_minimum_passes(self) -> None:
        errors = _validate_field_range(self._obj(), "thickness", 0.0, {"minimum": 0.0})
        assert errors == []

    def test_at_exclusive_minimum_fails(self) -> None:
        errors = _validate_field_range(self._obj(), "thickness", 0.0, {"exclusiveMinimum": 0.0})
        assert any(e.code == "E006" for e in errors)

    def test_above_exclusive_minimum_passes(self) -> None:
        errors = _validate_field_range(self._obj(), "thickness", 0.1, {"exclusiveMinimum": 0.0})
        assert errors == []

    def test_above_maximum(self) -> None:
        errors = _validate_field_range(self._obj(), "thickness", 11.0, {"maximum": 10.0})
        assert any(e.code == "E007" for e in errors)

    def test_at_maximum_passes(self) -> None:
        errors = _validate_field_range(self._obj(), "thickness", 10.0, {"maximum": 10.0})
        assert errors == []

    def test_at_exclusive_maximum_fails(self) -> None:
        errors = _validate_field_range(self._obj(), "thickness", 10.0, {"exclusiveMaximum": 10.0})
        assert any(e.code == "E008" for e in errors)

    def test_below_exclusive_maximum_passes(self) -> None:
        errors = _validate_field_range(self._obj(), "thickness", 9.9, {"exclusiveMaximum": 10.0})
        assert errors == []


class TestValidateFieldRangeDraft04:
    """Schemas for EnergyPlus 8.9.0-9.5.0 are JSON Schema draft-04.

    There, ``exclusiveMinimum``/``exclusiveMaximum`` are booleans qualifying the
    sibling ``minimum``/``maximum`` rather than carrying a bound of their own.
    Treating the boolean as a number silently compares against ``1``.
    """

    def _obj(self) -> IDFObject:
        return IDFObject(obj_type="Material", name="Concrete")

    def test_value_below_one_passes_exclusive_minimum_zero(self) -> None:
        """Regression: 0.2 with {minimum: 0.0, exclusiveMinimum: true} is valid.

        Comparing 0.2 against the boolean resolved it to ``0.2 <= True`` (i.e.
        ``0.2 <= 1``), rejecting every EnergyPlus 8.9-9.5 model with a material
        thinner than a metre.
        """
        errors = _validate_field_range(self._obj(), "thickness", 0.2, {"minimum": 0.0, "exclusiveMinimum": True})
        assert errors == []

    def test_at_bound_fails_when_exclusive(self) -> None:
        errors = _validate_field_range(self._obj(), "thickness", 0.0, {"minimum": 0.0, "exclusiveMinimum": True})
        assert any(e.code == "E006" for e in errors)

    def test_at_bound_passes_when_not_exclusive(self) -> None:
        errors = _validate_field_range(self._obj(), "thickness", 0.0, {"minimum": 0.0})
        assert errors == []

    def test_value_above_one_passes_exclusive_maximum(self) -> None:
        errors = _validate_field_range(self._obj(), "fraction", 5.0, {"maximum": 10.0, "exclusiveMaximum": True})
        assert errors == []

    def test_at_upper_bound_fails_when_exclusive(self) -> None:
        errors = _validate_field_range(self._obj(), "fraction", 10.0, {"maximum": 10.0, "exclusiveMaximum": True})
        assert any(e.code == "E008" for e in errors)


# ---------------------------------------------------------------------------
# anyOf fields: type, enum and bounds weighed together, one finding per field
# ---------------------------------------------------------------------------


class TestAnyOfField:
    """An ``anyOf`` value is valid only when it *fully* satisfies one branch.

    Regression cover for a validator that read bounds from the top level of the field
    schema (where an ``anyOf`` field has none) and stopped a branch at its ``type``
    without consulting its ``enum``. Both defects let invalid values through.
    """

    def _obj(self) -> IDFObject:
        return IDFObject(obj_type="Zone", name="Z1")

    # Autosizable numeric field: number with bounds, or the "Autosize" sentinel.
    AUTOSIZABLE: ClassVar[dict[str, object]] = {
        "anyOf": [
            {"type": "number", "minimum": 0.0, "maximum": 1.0},
            {"type": "string", "enum": ["", "Autosize"]},
        ]
    }

    def test_number_within_bounds_is_valid(self) -> None:
        assert _validate_field(self._obj(), "f", 0.5, self.AUTOSIZABLE) == []

    def test_number_above_branch_maximum_reports_e007(self) -> None:
        """The bound lives inside anyOf[0]; reading only the top level found no bound."""
        errors = _validate_field(self._obj(), "f", 5.0, self.AUTOSIZABLE)
        assert [e.code for e in errors] == ["E007"]

    def test_number_below_branch_minimum_reports_e005(self) -> None:
        errors = _validate_field(self._obj(), "f", -1.0, self.AUTOSIZABLE)
        assert [e.code for e in errors] == ["E005"]

    def test_sentinel_string_is_valid(self) -> None:
        assert _validate_field(self._obj(), "f", "Autosize", self.AUTOSIZABLE) == []

    def test_sentinel_match_is_case_insensitive(self) -> None:
        assert _validate_field(self._obj(), "f", "autosize", self.AUTOSIZABLE) == []

    def test_wrong_sentinel_reports_e004(self) -> None:
        """The string branch matches on type, so its enum failure is E004, not E002."""
        errors = _validate_field(self._obj(), "f", "Autocalculate", self.AUTOSIZABLE)
        assert [e.code for e in errors] == ["E004"]

    def test_arbitrary_string_reports_e004(self) -> None:
        errors = _validate_field(self._obj(), "f", "Bogus", self.AUTOSIZABLE)
        assert [e.code for e in errors] == ["E004"]

    def test_string_branch_without_enum_accepts_any_string(self) -> None:
        """646 fields put no enum on the string branch, so any string is legal there."""
        field_schema: dict[str, object] = {"anyOf": [{"type": "number", "minimum": 0.0}, {"type": "string"}]}
        assert _validate_field(self._obj(), "f", "anything at all", field_schema) == []

    def test_value_matching_no_branch_type_reports_e002(self) -> None:
        errors = _validate_field(self._obj(), "f", [1, 2], self.AUTOSIZABLE)
        assert [e.code for e in errors] == ["E002"]

    def test_numeric_enum_on_number_branch_is_enforced(self) -> None:
        """68 fields are choice fields expressed as numbers; 3 is invalid where 0/1 are legal."""
        field_schema: dict[str, object] = {
            "anyOf": [{"type": "number", "enum": [0, 1]}, {"type": "string", "enum": [""]}]
        }
        assert _validate_field(self._obj(), "f", 1, field_schema) == []
        errors = _validate_field(self._obj(), "f", 3, field_schema)
        assert [e.code for e in errors] == ["E004"]

    def test_at_most_one_finding_per_field(self) -> None:
        """A value failing every branch still yields exactly one finding."""
        field_schema: dict[str, object] = {
            "anyOf": [
                {"type": "number", "minimum": 0.0, "maximum": 1.0},
                {"type": "number", "minimum": 10.0},
            ]
        }
        errors = _validate_field(self._obj(), "f", 5.0, field_schema)
        assert len(errors) == 1

    def test_first_matched_branch_reports_the_failure(self) -> None:
        """Declaration order decides which branch's diagnostic the user sees."""
        field_schema: dict[str, object] = {
            "anyOf": [
                {"type": "number", "maximum": 1.0},
                {"type": "number", "minimum": 10.0},
            ]
        }
        errors = _validate_field(self._obj(), "f", 5.0, field_schema)
        assert [e.code for e in errors] == ["E007"]

    def test_second_branch_can_rescue_the_value(self) -> None:
        field_schema: dict[str, object] = {
            "anyOf": [
                {"type": "number", "maximum": 1.0},
                {"type": "number", "minimum": 4.0},
            ]
        }
        assert _validate_field(self._obj(), "f", 5.0, field_schema) == []

    def test_bool_does_not_satisfy_a_number_branch(self) -> None:
        field_schema: dict[str, object] = {"anyOf": [{"type": "number"}]}
        errors = _validate_field(self._obj(), "f", True, field_schema)
        assert [e.code for e in errors] == ["E002"]

    def test_integer_branch_accepts_whole_float(self) -> None:
        field_schema: dict[str, object] = {"anyOf": [{"type": "integer"}, {"type": "string", "enum": ["", "Autosize"]}]}
        assert _validate_field(self._obj(), "f", 3.0, field_schema) == []

    def test_draft04_boolean_exclusive_minimum_inside_a_branch(self) -> None:
        """8.9.0-9.5.0 schemas put a *boolean* exclusiveMinimum next to the minimum."""
        field_schema: dict[str, object] = {
            "anyOf": [
                {"type": "number", "minimum": 0.0, "exclusiveMinimum": True},
                {"type": "string", "enum": ["", "Autosize"]},
            ]
        }
        assert _validate_field(self._obj(), "f", 0.2, field_schema) == []
        errors = _validate_field(self._obj(), "f", 0.0, field_schema)
        assert [e.code for e in errors] == ["E006"]

    def test_draft06_numeric_exclusive_maximum_inside_a_branch(self) -> None:
        field_schema: dict[str, object] = {"anyOf": [{"type": "number", "exclusiveMaximum": 1.0}, {"type": "string"}]}
        errors = _validate_field(self._obj(), "f", 1.0, field_schema)
        assert [e.code for e in errors] == ["E008"]

    def test_check_ranges_disabled_skips_branch_bounds(self) -> None:
        errors = _validate_field(self._obj(), "f", 5.0, self.AUTOSIZABLE, check_ranges=False)
        assert errors == []

    def test_check_types_disabled_skips_branch_enum_and_e002(self) -> None:
        assert _validate_field(self._obj(), "f", "Bogus", self.AUTOSIZABLE, check_types=False) == []
        assert _validate_field(self._obj(), "f", [1, 2], self.AUTOSIZABLE, check_types=False) == []

    def test_check_types_disabled_still_reports_bounds(self) -> None:
        errors = _validate_field(self._obj(), "f", 5.0, self.AUTOSIZABLE, check_types=False)
        assert [e.code for e in errors] == ["E007"]


class TestAnyOfAgainstRealSchema:
    """The same rule against the bundled EnergyPlus schemas."""

    def test_view_factor_to_ground_above_maximum(self) -> None:
        """maximum 1.0 lives inside anyOf[0] and used to be invisible to the validator."""
        schema = get_schema((24, 1, 0))
        obj = IDFObject(obj_type="BuildingSurface:Detailed", name="Wall1", data={"view_factor_to_ground": 5.0})
        errors = _validate_object(obj, schema, check_required=False)
        assert [e.code for e in errors if e.field == "view_factor_to_ground"] == ["E007"]

    def test_view_factor_to_ground_autocalculate_is_valid(self) -> None:
        schema = get_schema((24, 1, 0))
        obj = IDFObject(
            obj_type="BuildingSurface:Detailed", name="Wall1", data={"view_factor_to_ground": "Autocalculate"}
        )
        errors = _validate_object(obj, schema, check_required=False)
        assert [e for e in errors if e.field == "view_factor_to_ground"] == []

    def test_ceiling_height_rejects_arbitrary_string(self) -> None:
        schema = get_schema((24, 1, 0))
        obj = IDFObject(obj_type="Zone", name="Z1", data={"ceiling_height": "Bogus"})
        errors = _validate_object(obj, schema, check_required=False)
        assert [e.code for e in errors if e.field == "ceiling_height"] == ["E004"]

    def test_ceiling_height_message_says_a_number_was_expected(self) -> None:
        """Naming only the choices, ``['', 'Autocalculate']``, hid that the field takes a number."""
        schema = get_schema((24, 1, 0))
        obj = IDFObject(obj_type="Zone", name="Z1", data={"ceiling_height": "abc"})
        errors = [e for e in _validate_object(obj, schema, check_required=False) if e.field == "ceiling_height"]
        assert [e.message for e in errors] == ["Expected a number or 'Autocalculate', got 'abc'"]

    def test_ceiling_height_accepts_its_own_sentinel(self) -> None:
        schema = get_schema((24, 1, 0))
        obj = IDFObject(obj_type="Zone", name="Z1", data={"ceiling_height": "Autocalculate"})
        errors = _validate_object(obj, schema, check_required=False)
        assert [e for e in errors if e.field == "ceiling_height"] == []

    def test_ceiling_height_rejects_the_wrong_sentinel(self) -> None:
        """The sentinel is not always Autosize; 1,781 fields accept Autocalculate instead."""
        schema = get_schema((24, 1, 0))
        obj = IDFObject(obj_type="Zone", name="Z1", data={"ceiling_height": "Autosize"})
        errors = _validate_object(obj, schema, check_required=False)
        assert [e.code for e in errors if e.field == "ceiling_height"] == ["E004"]

    def test_draft04_schema_material_thickness_still_valid(self) -> None:
        """8.9.0 is draft-04: the boolean exclusiveMinimum must not be read as the bound 1."""
        schema = get_schema((8, 9, 0))
        obj = IDFObject(
            obj_type="Material",
            name="Concrete",
            data={
                "roughness": "MediumRough",
                "thickness": 0.2,
                "conductivity": 1.7,
                "density": 2200.0,
                "specific_heat": 900.0,
            },
        )
        assert _validate_object(obj, schema) == []


class TestReferenceDeclarations:
    """Names a document declares, and reference lists nothing can declare into.

    Both cases were false positives: the validator accused a valid model of naming
    something that does not exist. Over-reporting is as wrong as under-reporting,
    because a validator that cries wolf on working files stops being read.
    """

    def test_name_declared_by_a_field_is_not_dangling(self) -> None:
        """`FluidProperties:Name` has no name field and declares itself through `fluid_name`."""
        doc = new_document(version=(26, 1, 0))
        doc.add("FluidProperties:Name", fluid_name="R22", fluid_type="Refrigerant")
        doc.add("FluidProperties:Saturated", fluid_name="R22")

        result = validate_document(doc)

        assert [e for e in result.errors if e.code == "E009"] == []

    def test_a_name_on_a_nameless_object_declares_nothing(self) -> None:
        """A name stored on a type without a Name field is dropped on write, so it declares nothing."""
        doc = new_document(version=(26, 1, 0))
        doc.add("FluidProperties:Name", fluid_name="R22", fluid_type="Refrigerant")
        # Built without a schema, so nothing refuses the stray name on the way in.
        stray = IDFObject(obj_type="FluidProperties:Name", name="R404A", data={"fluid_name": "R410A"})
        doc.addidfobject(stray)
        doc.add("FluidProperties:Saturated", fluid_name="R404A")

        result = validate_document(doc)

        assert [e.code for e in result.errors if e.field == "fluid_name"] == ["E009"]

    def test_a_genuinely_undeclared_fluid_is_still_dangling(self) -> None:
        """The fix must not blanket-suppress the check it narrows."""
        doc = new_document(version=(26, 1, 0))
        doc.add("FluidProperties:Name", fluid_name="R22", fluid_type="Refrigerant")
        doc.add("FluidProperties:Saturated", fluid_name="NeverDeclared")

        result = validate_document(doc)

        assert [e.code for e in result.errors if e.field == "fluid_name"] == ["E009"]

    def test_object_type_field_is_not_reported_as_a_dangling_name(self) -> None:
        """`validOASysEquipmentTypes` holds TYPE names, which no object ever declares."""
        doc = new_document(version=(26, 1, 0))
        doc.add(
            "AirLoopHVAC:OutdoorAirSystem:EquipmentList",
            name="OAEquip",
            component_1_object_type="OutdoorAir:Mixer",
            component_1_name="OAMixer",
            validate=False,
        )

        result = validate_document(doc)

        # component_1_name IS a real reference and stays dangling; only the TYPE field is exempt.
        assert [e for e in result.errors if e.field == "component_1_object_type"] == []
        assert [e.code for e in result.errors if e.field == "component_1_name"] == ["E009"]

    def test_the_unpopulated_list_set_is_exactly_the_four_equipment_type_lists(self) -> None:
        """Pin the set, so a schema change that adds a fifth is noticed rather than absorbed."""
        assert set(_unpopulated_reference_lists(get_schema((26, 1, 0)))) == {
            "validBranchEquipmentTypes",
            "validCondenserEquipmentTypes",
            "validOASysEquipmentTypes",
            "validPlantEquipmentTypes",
        }


class TestExtensibleGroupReferences:
    """References inside extensible groups are checked like any other reference.

    Ninety reference fields in the 26.1.0 schema sit inside an extensible group rather than
    at the top level, `Schedule:Week:Compact.schedule_day_name` and `SpaceList.space_name`
    among them. Skipping them under-validates nearly every model that carries a schedule.
    """

    def test_a_dangling_reference_inside_an_extensible_group_is_reported(self) -> None:
        doc = new_document(version=(26, 1, 0))
        manager = doc.add("DemandManager:ElectricEquipment", name="Mgr", limit_control="Fixed", selection_control="All")
        manager.equipment.append({"electric_equipment_name": "TotallyNotDefined"})

        result = validate_document(doc)

        assert [e.field for e in result.errors if e.code == "E009"] == ["electric_equipment_name"]
        assert "'TotallyNotDefined'" in next(e.message for e in result.errors if e.code == "E009")

    def test_a_resolvable_reference_inside_an_extensible_group_is_not_reported(self) -> None:
        doc = new_document(version=(26, 1, 0))
        doc.add("Zone", "Office")
        doc.add(
            "ElectricEquipment",
            name="Office Equipment",
            zone_or_zonelist_or_space_or_spacelist_name="Office",
            schedule_name="Always On",
            design_level_calculation_method="EquipmentLevel",
            design_level=100.0,
            validate=False,
        )
        manager = doc.add("DemandManager:ElectricEquipment", name="Mgr", limit_control="Fixed", selection_control="All")
        manager.equipment.append({"electric_equipment_name": "Office Equipment"})

        result = validate_document(doc)

        assert [e for e in result.errors if e.field == "electric_equipment_name"] == []

    def test_every_repeat_group_is_reported_not_just_the_first(self) -> None:
        """Two groups naming the same missing target are two findings, matching TypeScript."""
        doc = new_document(version=(26, 1, 0))
        manager = doc.add("DemandManager:ElectricEquipment", name="Mgr", limit_control="Fixed", selection_control="All")
        manager.equipment.append({"electric_equipment_name": "Missing Equipment"})
        manager.equipment.append({"electric_equipment_name": "Missing Equipment"})

        result = validate_document(doc)

        assert [e.field for e in result.errors if e.code == "E009"] == [
            "electric_equipment_name",
            "electric_equipment_name",
        ]


class TestZoneListExpandedNames:
    """A reference may point at a name EnergyPlus synthesises rather than one a file declares."""

    def test_a_zonelist_expanded_name_is_not_dangling(self) -> None:
        doc = new_document(version=(26, 1, 0))
        doc.add("Zone", "SPACE1-1")
        doc.add(
            "ElectricEquipment",
            name="AllZones with Electric Equipment",
            zone_or_zonelist_or_space_or_spacelist_name="AllOccupiedZones",
            schedule_name="Always On",
            design_level_calculation_method="EquipmentLevel",
            design_level=100.0,
            validate=False,
        )
        manager = doc.add("DemandManager:ElectricEquipment", name="Mgr", limit_control="Fixed", selection_control="All")
        manager.equipment.append({"electric_equipment_name": "Space1-1 AllZones with Electric Equipment"})

        result = validate_document(doc)

        assert [e for e in result.errors if e.field == "electric_equipment_name"] == []

    def test_the_split_is_tried_at_every_space_not_only_the_first(self) -> None:
        """Zone names contain spaces too, so the first space is not always the join point."""
        doc = new_document(version=(26, 1, 0))
        doc.add("Zone", "Thermal Zone 1")
        doc.add(
            "ElectricEquipment",
            name="Shared Equipment",
            zone_or_zonelist_or_space_or_spacelist_name="AllZones",
            schedule_name="Always On",
            design_level_calculation_method="EquipmentLevel",
            design_level=100.0,
            validate=False,
        )
        manager = doc.add("DemandManager:ElectricEquipment", name="Mgr", limit_control="Fixed", selection_control="All")
        manager.equipment.append({"electric_equipment_name": "Thermal Zone 1 Shared Equipment"})

        result = validate_document(doc)

        assert [e for e in result.errors if e.field == "electric_equipment_name"] == []

    def test_an_unknown_prefix_is_still_dangling(self) -> None:
        """The rule must not swallow a genuine typo that happens to contain a space."""
        doc = new_document(version=(26, 1, 0))
        doc.add("Zone", "SPACE1-1")
        doc.add(
            "ElectricEquipment",
            name="AllZones with Electric Equipment",
            zone_or_zonelist_or_space_or_spacelist_name="AllOccupiedZones",
            schedule_name="Always On",
            design_level_calculation_method="EquipmentLevel",
            design_level=100.0,
            validate=False,
        )
        manager = doc.add("DemandManager:ElectricEquipment", name="Mgr", limit_control="Fixed", selection_control="All")
        manager.equipment.append({"electric_equipment_name": "NotAZone AllZones with Electric Equipment"})

        result = validate_document(doc)

        assert [e.code for e in result.errors if e.field == "electric_equipment_name"] == ["E009"]


class TestImplicitRemainderSpace:
    """`<Zone Name>-Remainder` is a space EnergyPlus creates; no file declares it."""

    def test_a_remainder_space_reference_is_not_dangling(self) -> None:
        doc = new_document(version=(26, 1, 0))
        doc.add("Zone", "Zone 5")
        doc.add("Space", "Space 5 Office", zone_name="Zone 5")
        connections = doc.add(
            "SpaceHVAC:EquipmentConnections",
            space_name="Zone 5-Remainder",
            validate=False,
        )
        assert connections is not None

        result = validate_document(doc)

        assert [e for e in result.errors if e.field == "space_name"] == []

    def test_the_suffix_alone_does_not_excuse_an_unknown_zone(self) -> None:
        doc = new_document(version=(26, 1, 0))
        doc.add("Zone", "Zone 5")
        doc.add("SpaceHVAC:EquipmentConnections", space_name="Zone 9-Remainder", validate=False)

        result = validate_document(doc)

        assert [e.code for e in result.errors if e.field == "space_name"] == ["E009"]

    def test_a_space_named_prefix_does_not_qualify_only_a_zone_does(self) -> None:
        """The rule names `Zone`, and a `Space` is not a zone."""
        doc = new_document(version=(26, 1, 0))
        doc.add("Zone", "Zone 5")
        doc.add("Space", "Lobby", zone_name="Zone 5")
        doc.add("SpaceHVAC:EquipmentConnections", space_name="Lobby-Remainder", validate=False)

        result = validate_document(doc)

        assert [e.code for e in result.errors if e.field == "space_name"] == ["E009"]


def _group_only_types(version: tuple[int, int, int]) -> dict[str, str]:
    """Each nameless type whose only field is an extensible group, with its group's wrapper key.

    Read from the schema, as the check does, so a type a later schema adds is covered without a list
    to keep up to date. Holding no groups, such an object does nothing in EnergyPlus, and IDF has no
    spelling EnergyPlus reads as one of them empty.
    """
    schema = get_schema(version)
    found: dict[str, str] = {}
    for obj_type in schema.object_types:
        wrapper = schema.get_extensible_wrapper_key(obj_type)
        if wrapper and not schema.has_name(obj_type) and not schema.get_all_field_names(obj_type):
            found[obj_type] = wrapper
    return found


def _required_in_group(version: tuple[int, int, int], obj_type: str, wrapper: str) -> list[str]:
    """The fields the schema requires of every entry in *obj_type*'s group."""
    spec = get_schema(version).get_object_schema(obj_type) or {}
    group = spec["patternProperties"][".*"]["properties"][wrapper]
    return list(group.get("items", {}).get("required", []))


_CASES = [
    pytest.param(version, obj_type, wrapper, id=f"{'.'.join(map(str, version))}-{obj_type}")
    for version in ENERGYPLUS_VERSIONS
    for obj_type, wrapper in sorted(_group_only_types(version).items())
]


def _w004(doc: AnyIDFDocument) -> list[ValidationError]:
    return [w for w in validate_document(doc).warnings if w.code == "W004"]


class TestEmptyGroupOnlyObject:
    """``W004``: a group-only object with no groups does nothing, and IDF cannot carry it.

    ``validate_document`` passed such an object with no findings, while its IDF, ``Type,;``, is read by
    EnergyPlus as one blank group: refused for ``OutdoorAir:NodeList`` and
    ``EnergyManagementSystem:GlobalVariable``.
    """

    def test_every_version_has_some(self) -> None:
        # Guards the derivation itself: an empty set would make every test below vacuous.
        assert all(_group_only_types(version) for version in ENERGYPLUS_VERSIONS)

    @pytest.mark.parametrize(
        ("version", "expected"),
        [
            # Output:Diagnostics had two fixed fields before 9.4, so it is not group-only there.
            (
                (9, 3, 0),
                {"Output:Table:SummaryReports", "OutdoorAir:NodeList", "EnergyManagementSystem:GlobalVariable"},
            ),
            (
                (24, 1, 0),
                {
                    "Output:Diagnostics",
                    "Output:Table:SummaryReports",
                    "OutdoorAir:NodeList",
                    "EnergyManagementSystem:GlobalVariable",
                },
            ),
        ],
    )
    def test_the_documented_types_are_reported(self, version: tuple[int, int, int], expected: set[str]) -> None:
        # Pinned by name, as the changelog and the agent references name them: the derivation the
        # other tests share with the check cannot catch a type both of them stop finding.
        doc = new_document(version=version)
        for obj_type in expected:
            doc.add(obj_type, "")

        assert {f.obj_type for f in _w004(doc)} == expected

    @pytest.mark.parametrize(("version", "obj_type", "wrapper"), _CASES)
    def test_an_empty_one_is_reported(self, version: tuple[int, int, int], obj_type: str, wrapper: str) -> None:
        doc = new_document(version=version)
        doc.add(obj_type, "")

        findings = _w004(doc)

        assert [(f.obj_type, f.field, f.severity) for f in findings] == [(obj_type, wrapper, Severity.WARNING)]
        assert "does nothing in EnergyPlus" in findings[0].message

    @pytest.mark.parametrize("version", ENERGYPLUS_VERSIONS)
    def test_the_types_are_every_nameless_group_only_type(self, version: tuple[int, int, int]) -> None:
        schema = get_schema(version)
        doc = new_document(version=version)
        for obj_type in schema.object_types:
            if not schema.has_name(obj_type):
                doc.addidfobject(IDFObject(obj_type=obj_type, name="", data={}))

        flagged = {f.obj_type for f in validate_document(doc).warnings if f.code == "W004"}

        assert flagged == set(_group_only_types(version))

    @pytest.mark.parametrize(("version", "obj_type", "wrapper"), _CASES)
    def test_the_message_names_a_field_the_group_requires(
        self, version: tuple[int, int, int], obj_type: str, wrapper: str
    ) -> None:
        doc = new_document(version=version)
        doc.add(obj_type, "")
        required = _required_in_group(version, obj_type, wrapper)

        message = _w004(doc)[0].message

        if required:
            assert f"refuses because '{required[0]}' is required" in message
        else:
            assert "reports as invalid" in message

    def test_an_object_with_a_group_is_not_reported(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("OutdoorAir:NodeList", "", nodes=[{"node_or_nodelist_name": "OA Node"}])

        assert _w004(doc) == []

    def test_a_field_less_face_type_is_not_reported(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("GroundHeatTransfer:Slab:XFACE", "", validate=False)

        assert _w004(doc) == []

    def test_add_still_accepts_one_to_be_filled_in_later(self) -> None:
        doc = new_document(version=(24, 1, 0))
        node_list = doc.add("OutdoorAir:NodeList", "")
        assert doc.schema is not None
        assert validate_object(node_list, doc.schema) == []

        node_list.nodes = [{"node_or_nodelist_name": "OA Node"}]

        assert _w004(doc) == []

    def test_one_whose_groups_are_all_blank_is_reported(self) -> None:
        # Written to IDF, blank groups trim to the same `OutdoorAir:NodeList,;` that EnergyPlus refuses.
        doc = new_document(version=(24, 1, 0))
        node_list = doc.add("OutdoorAir:NodeList", "", nodes=[{"node_or_nodelist_name": "OA Node"}])
        node_list.nodes = [{}]
        doc.addidfobject(
            IDFObject(
                obj_type="EnergyManagementSystem:GlobalVariable",
                name="",
                data={"variables": [{"erl_variable_name": ""}]},
            )
        )

        assert sorted(f.obj_type for f in _w004(doc)) == [
            "EnergyManagementSystem:GlobalVariable",
            "OutdoorAir:NodeList",
        ]

    def test_the_message_names_the_required_field_for_a_miscased_type(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.addidfobject(IDFObject(obj_type="OUTDOORAIR:NODELIST", name="", data={}))

        assert "refuses because 'node_or_nodelist_name' is required" in _w004(doc)[0].message

    def test_check_required_false_skips_it(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Output:Diagnostics", "")

        assert validate_document(doc, check_required=False).warnings == []

    def test_one_read_from_idf_is_reported(self, tmp_path: Path) -> None:
        from idfkit import load_idf

        path = tmp_path / "model.idf"
        path.write_text("Version,24.1;\nOutput:Diagnostics,;\n")

        assert [f.obj_type for f in _w004(load_idf(str(path)))] == ["Output:Diagnostics"]


@pytest.mark.integration
class TestEmptyGroupOnlyObjectInEnergyPlus:
    """``W004`` reports the model EnergyPlus refuses, and acting on it gives one EnergyPlus accepts."""

    def test_the_finding_matches_what_energyplus_refuses(self, tmp_path: Path) -> None:
        import subprocess

        from idfkit import load_idf, save_idf
        from idfkit.simulation import find_energyplus

        try:
            energyplus = find_energyplus()
        except EnergyPlusNotFoundError:
            pytest.skip("EnergyPlus not installed")

        def accepted(doc: AnyIDFDocument, name: str) -> tuple[bool, str]:
            path = tmp_path / f"{name}.idf"
            save_idf(doc, path)
            run = subprocess.run(  # noqa: S603 - the executable is the discovered EnergyPlus
                [
                    str(energyplus.executable),
                    # --convert-only arrived in 9.3, and 9.3.0 simulates after converting and exits 1 on a valid
                    # model; before 9.4 a design-day run reads the input and reports the same input errors.
                    *(["--convert-only"] if energyplus.version >= (9, 4, 0) else ["-D"]),
                    "--output-directory",
                    str(tmp_path / name),
                    str(path),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            err = tmp_path / name / "eplusout.err"
            return run.returncode == 0, err.read_text() if err.exists() else run.stdout

        # The types EnergyPlus refuses as ``Type,;``: those whose entries have a required field.
        version = energyplus.version
        refused = [
            obj_type
            for obj_type, wrapper in sorted(_group_only_types(version).items())
            if _required_in_group(version, obj_type, wrapper)
        ]
        assert refused

        example = energyplus.install_dir / "ExampleFiles" / "1ZoneUncontrolled.idf"
        if not example.is_file():
            pytest.skip(f"Example IDF not found at {example}")

        for obj_type in refused:
            model = load_idf(str(example))
            empty = model.add(obj_type, "")
            name = obj_type.replace(":", "_")

            findings = _w004(model)
            ok, output = accepted(model, f"{name}_flagged")
            assert [f.obj_type for f in findings] == [obj_type]
            assert not ok, obj_type
            assert "Missing required property" in output

            model.removeidfobject(empty)

            ok, output = accepted(model, f"{name}_fixed")
            assert _w004(model) == []
            assert ok, output[-2000:]


class TestValidateSchedules:
    """Schedules EnergyPlus stops on although every field is valid on its own."""

    @staticmethod
    def _compact(doc: IDFDocument, name: str, *fields: str, limits: str = "Any") -> None:
        doc.add(
            "Schedule:Compact",
            name,
            schedule_type_limits_name=limits,
            data=[{"field": f} for f in fields],
            validate=False,
        )

    @staticmethod
    def _doc() -> IDFDocument:
        doc = new_document()
        doc.add("ScheduleTypeLimits", "Any")
        doc.add("ScheduleTypeLimits", "Fraction", lower_limit_value=0, upper_limit_value=1, numeric_type="Continuous")
        return doc

    def test_complete_schedule_valid(self) -> None:
        doc = self._doc()
        self._compact(doc, "Heat", "Through: 12/31", "For: AllDays", "Until: 24:00", "20")
        self._compact(doc, "Frac", "Through: 12/31", "For: AllDays", "Until: 24:00", "1", limits="Fraction")
        assert validate_document(doc).total_issues == 0

    @pytest.mark.parametrize(
        ("fields", "match"),
        [
            (("Through: 6/30", "For: AllDays", "Until: 24:00", "20"), "not 12/31"),
            (("Through: 12/31", "For: AllDays", "Until: 12:00", "20"), "not 'Until: 24:00'"),
            (("Through: 12/31", "For: AllDays", "Until: 24:00", "abc"), "cannot be read"),
        ],
        ids=["year-not-covered", "day-not-covered", "unreadable"],
    )
    def test_incomplete_compact_is_e011(self, fields: tuple[str, ...], match: str) -> None:
        doc = self._doc()
        self._compact(doc, "Heat", *fields)
        result = validate_document(doc)
        assert [e.code for e in result.errors] == ["E011"]
        assert match in result.errors[0].message
        assert result.errors[0].obj_name == "Heat"

    def test_object_types_filter_skips_schedules(self) -> None:
        doc = self._doc()
        self._compact(doc, "Heat", "Through: 6/30", "For: AllDays", "Until: 24:00", "20")
        assert validate_document(doc, object_types=["Zone"]).is_valid

    def test_compact_value_outside_limits_is_e012(self) -> None:
        doc = self._doc()
        self._compact(doc, "Frac", "Through: 12/31", "For: AllDays", "Until: 24:00", "2.5", limits="Fraction")
        result = validate_document(doc)
        assert [e.code for e in result.errors] == ["E012"]
        assert "Value 2.5 is outside the limits [0, 1] of ScheduleTypeLimits 'Fraction'" in result.errors[0].message
        assert validate_document(doc, check_ranges=False).is_valid

    def test_e011_message_reads_as_a_sentence(self) -> None:
        doc = self._doc()
        self._compact(doc, "Empty")
        self._compact(doc, "Half", "Through: 6/30", "For: AllDays", "Until: 24:00", "20")
        messages = [e.message for e in validate_document(doc).errors]
        assert messages[0].startswith("It has no 'Through:' field")
        assert messages[1].startswith("The last 'Through:' is 6/30")

    def test_value_after_the_12_31_period_is_not_e012(self) -> None:
        """EnergyPlus ignores a 'Through:' after the one reaching 12/31, so its values are not checked."""
        doc = self._doc()
        self._compact(
            doc,
            "Trail",
            *("Through: 12/31", "For: AllDays", "Until: 24:00", "1"),
            *("Through: 6/30", "For: AllDays", "Until: 24:00", "7"),
            limits="Fraction",
        )
        assert validate_document(doc).is_valid

    def test_constant_value_outside_limits_is_e012(self) -> None:
        doc = self._doc()
        doc.add("Schedule:Constant", "Always", schedule_type_limits_name="Fraction", hourly_value=-0.5)
        result = validate_document(doc)
        assert [e.code for e in result.errors] == ["E012"]

    def test_limits_without_bounds_not_checked(self) -> None:
        doc = self._doc()
        self._compact(doc, "Big", "Through: 12/31", "For: AllDays", "Until: 24:00", "1e3")
        doc.add("Schedule:Constant", "Unlimited", hourly_value=99)
        assert validate_document(doc, check_references=False).is_valid


class TestWindowConstruction:
    """``E013``: a window whose construction has only opaque layers, which EnergyPlus refuses."""

    @staticmethod
    def _model(window_layer_type: str) -> AnyIDFDocument:
        from idfkit import create_block, footprint_rectangle, set_default_constructions, set_wwr

        doc = new_document(version=(26, 1, 0))
        create_block(doc, "Office", footprint_rectangle(30.0, 20.0), floor_to_floor=3.5)
        set_wwr(doc, 0.3)
        doc.add(
            "Material", "Insul", roughness="Smooth", thickness=0.1, conductivity=0.04, density=30, specific_heat=1000
        )
        doc.add("Construction", "Wall", outside_layer="Insul")
        if window_layer_type == "Material":
            window_layer = "Insul"
        else:
            window_layer = "Glass"
            doc.add("WindowMaterial:SimpleGlazingSystem", "Glass", u_factor=2.0, solar_heat_gain_coefficient=0.4)
        doc.add("Construction", "Win", outside_layer=window_layer)
        set_default_constructions(doc, "Wall", window_construction="Win")
        return doc

    def test_opaque_window_construction_is_an_error(self) -> None:
        result = validate_document(self._model("Material"))
        assert [e.code for e in result.errors] == ["E013"] * 4
        first = result.errors[0]
        assert first.obj_type == "FenestrationSurface:Detailed"
        assert first.field == "construction_name"
        assert "'Win'" in first.message

    def test_glazing_construction_passes(self) -> None:
        result = validate_document(self._model("WindowMaterial"))
        assert result.errors == []

    def test_door_with_opaque_construction_passes(self) -> None:
        doc = self._model("WindowMaterial")
        doc.add(
            "FenestrationSurface:Detailed",
            "Door1",
            surface_type="Door",
            construction_name="Wall",
            building_surface_name="Office Wall 1",
            validate=False,
        )
        assert [e for e in validate_document(doc).errors if e.code == "E013"] == []

    @pytest.mark.parametrize("obj_type", ["Window", "GlazedDoor", "Window:Interzone", "GlazedDoor:Interzone"])
    def test_simple_glazed_types_with_opaque_construction(self, obj_type: str) -> None:
        doc = self._model("WindowMaterial")
        doc.add(obj_type, "W1", construction_name="Wall", building_surface_name="Office Wall 1", validate=False)
        e013 = [e for e in validate_document(doc).errors if e.code == "E013"]
        assert [(e.obj_type, e.obj_name) for e in e013] == [(obj_type, "W1")]

    def test_fenestration_without_surface_type_counts_as_glazed(self) -> None:
        doc = self._model("WindowMaterial")
        doc.add(
            "FenestrationSurface:Detailed",
            "NoType",
            construction_name="Wall",
            building_surface_name="Office Wall 1",
            validate=False,
        )
        e013 = [e for e in validate_document(doc).errors if e.code == "E013"]
        assert [e.obj_name for e in e013] == ["NoType"]

    def test_not_reported_without_reference_checks(self) -> None:
        result = validate_document(self._model("Material"), check_references=False)
        assert [e for e in result.errors if e.code == "E013"] == []

    def test_dangling_layer_is_left_to_e009(self) -> None:
        doc = self._model("WindowMaterial")
        doc["Construction"]["Win"].layer_2 = "Missing"
        assert [e for e in validate_document(doc).errors if e.code == "E013"] == []


# ---------------------------------------------------------------------------
# W005: upside-down floors and roofs
# ---------------------------------------------------------------------------


class TestSurfaceOrientation:
    @staticmethod
    def _block() -> AnyIDFDocument:
        from idfkit.zoning import create_block, footprint_rectangle

        doc = new_document()
        create_block(doc, "B", footprint_rectangle(10, 10), floor_to_floor=3.0, num_stories=2)
        return doc

    @staticmethod
    def _reverse(obj: IDFObject) -> None:
        from idfkit.geometry import Polygon3D, get_surface_coords, set_surface_coords

        poly = get_surface_coords(obj)
        assert poly is not None
        set_surface_coords(obj, Polygon3D(list(reversed(poly.vertices))))

    @staticmethod
    def _w005(doc: AnyIDFDocument, *, check_geometry: bool = True) -> list[ValidationError]:
        return [w for w in validate_document(doc, check_geometry=check_geometry).warnings if w.code == "W005"]

    def test_block_has_no_upside_down_surface(self) -> None:
        assert self._w005(self._block()) == []

    def test_floor_facing_up_is_reported(self) -> None:
        doc = self._block()
        floor = doc["BuildingSurface:Detailed"]["B Story 1 Floor"]
        self._reverse(floor)
        found = self._w005(doc)
        assert [w.obj for w in found] == [floor]
        assert found[0].severity is Severity.WARNING
        assert "faces up" in found[0].message

    def test_roof_and_ceiling_facing_down_are_reported(self) -> None:
        doc = self._block()
        roofs = [s for s in doc["BuildingSurface:Detailed"] if s.surface_type in ("Roof", "Ceiling")]
        assert roofs
        for srf in roofs:
            self._reverse(srf)
        found = self._w005(doc)
        assert {w.obj_name for w in found} == {s.name for s in roofs}
        assert all("faces down" in w.message for w in found)

    def test_clockwise_entry_direction_is_honoured(self) -> None:
        doc = self._block()
        rules = doc["GlobalGeometryRules"].first()
        assert rules is not None
        rules.vertex_entry_direction = "Clockwise"
        # Every horizontal surface is now read in the opposite direction.
        assert len(self._w005(doc)) == len([
            s for s in doc["BuildingSurface:Detailed"] if s.surface_type in ("Floor", "Roof", "Ceiling")
        ])

    def test_check_geometry_false_skips_the_check(self) -> None:
        doc = self._block()
        self._reverse(doc["BuildingSurface:Detailed"]["B Story 1 Floor"])
        assert self._w005(doc, check_geometry=False) == []

    def test_non_numeric_vertex_is_skipped(self) -> None:
        doc = self._block()
        floor = doc["BuildingSurface:Detailed"]["B Story 1 Floor"]
        floor.data["vertices"][0]["vertex_x_coordinate"] = "=$width"
        assert self._w005(doc) == []


# ---------------------------------------------------------------------------
# Issues on objects without a Name field
# ---------------------------------------------------------------------------


class TestNamelessObjectIssues:
    @staticmethod
    def _templates() -> tuple[AnyIDFDocument, IDFObject, IDFObject]:
        doc = new_document()
        doc.add("Zone", "A")
        doc.add("Zone", "B")
        a = doc.add(
            "HVACTemplate:Zone:IdealLoadsAirSystem", zone_name="A", template_thermostat_name="T", validate=False
        )
        b = doc.add(
            "HVACTemplate:Zone:IdealLoadsAirSystem", zone_name="B", template_thermostat_name="Tx", validate=False
        )
        return doc, a, b

    def test_issue_carries_the_object(self) -> None:
        doc, a, b = self._templates()
        errors = [e for e in validate_document(doc).errors if e.code == "E009"]
        assert [e.obj for e in errors] == [a, b]
        assert all(e.obj_name == "" for e in errors)

    def test_issue_str_names_a_nameless_object_by_its_first_field(self) -> None:
        doc, _, _ = self._templates()
        lines = [str(e) for e in validate_document(doc).errors if e.code == "E009"]
        assert lines[1].startswith(
            "[ERROR] HVACTemplate:Zone:IdealLoadsAirSystem(zone_name='B').template_thermostat_name: "
        )

    def test_validate_object_issues_carry_the_object(self) -> None:
        doc = new_document()
        zone = doc.add("Zone", "Z")
        zone.data["x_origin"] = "not a number"
        assert doc.schema is not None
        errors = validate_object(zone, doc.schema)
        assert errors
        assert all(e.obj is zone for e in errors)

    def test_object_does_not_affect_equality(self) -> None:
        _, a, b = self._templates()
        args = (Severity.ERROR, "T", "", None, "m", "E000")
        assert ValidationError(*args, obj=a) == ValidationError(*args, obj=b)

    def test_type_hints_resolve(self) -> None:
        import typing

        hints = typing.get_type_hints(ValidationError)
        assert "obj" not in hints
        assert typing.get_type_hints(ValidationError.__init__)["obj"] == IDFObject | None

    def test_object_is_left_out_of_asdict_and_pickle(self) -> None:
        import copy
        import dataclasses
        import pickle

        _, a, _ = self._templates()
        err = ValidationError(Severity.ERROR, "T", "", None, "m", "E000", obj=a)
        assert "obj" not in dataclasses.asdict(err)
        restored = pickle.loads(pickle.dumps(err))  # noqa: S301
        assert restored == err
        assert restored.obj is None
        assert len(pickle.dumps(err)) < 1000
        assert copy.copy(err).obj is a


class TestReferencesEnergyPlusAccepts:
    """References that EnergyPlus runs without a severe error are not ``E009`` errors."""

    def test_built_in_glycol_is_defined(self) -> None:
        """SupermarketSecondary.idf gives PropyleneGlycol concentration data with no FluidProperties:Name."""
        doc = new_document(version=(24, 1, 0))
        doc.add("FluidProperties:Temperatures", "GlycolTemperatures", validate=False)
        doc.add(
            "FluidProperties:Concentration",
            "",
            {
                "fluid_name": "PropyleneGlycol",
                "fluid_property_type": "Density",
                "temperature_values_name": "GlycolTemperatures",
                "concentration": 0.3,
            },
            validate=False,
        )
        doc.add(
            "PlantLoop",
            "Loop",
            {"fluid_type": "UserDefinedFluidType", "user_defined_fluid_type": "Water"},
            validate=False,
        )

        result = validate_document(doc)

        assert [e for e in result.errors if e.code == "E009"] == []

    @pytest.mark.parametrize(
        ("obj_type", "fields", "field"),
        [
            (
                "PlantLoop",
                {"fluid_type": "UserDefinedFluidType", "user_defined_fluid_type": "EthyleneGlycol"},
                "user_defined_fluid_type",
            ),
            (
                "CondenserLoop",
                {"fluid_type": "UserDefinedFluidType", "user_defined_fluid_type": "PropyleneGlycol"},
                "user_defined_fluid_type",
            ),
            ("Refrigeration:SecondarySystem", {"circulating_fluid_name": "EthyleneGlycol"}, "circulating_fluid_name"),
            (
                "Refrigeration:System",
                {"refrigeration_system_working_fluid_type": "Water"},
                "refrigeration_system_working_fluid_type",
            ),
        ],
    )
    def test_built_in_fluid_where_energyplus_does_not_look_it_up(
        self, obj_type: str, fields: dict[str, str], field: str
    ) -> None:
        """A loop's user-defined fluid names a FluidProperties:GlycolConcentration, not a raw glycol.

        EnergyPlus stops on ``User Defined Fluid Type = ETHYLENEGLYCOL, item not found``.
        """
        doc = new_document(version=(24, 1, 0))
        doc.add(obj_type, "Obj", fields, validate=False)

        result = validate_document(doc)

        assert field in [e.field for e in result.errors if e.code == "E009"]

    @pytest.mark.parametrize(
        ("obj_type", "fields"),
        [
            ("PlantLoop", {"fluid_type": "UserDefinedFluidType", "user_defined_fluid_type": "Water"}),
            ("Refrigeration:System", {"refrigeration_system_working_fluid_type": "Steam"}),
        ],
    )
    def test_built_in_fluid_where_energyplus_finds_it(self, obj_type: str, fields: dict[str, str]) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add(obj_type, "Obj", fields, validate=False)

        result = validate_document(doc)

        assert [e.field for e in result.errors if e.code == "E009" and e.field in fields] == []

    def test_an_unknown_fluid_is_still_an_error(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("FluidProperties:Concentration", "", {"fluid_name": "NotAGlycol"}, validate=False)

        result = validate_document(doc)

        assert [e.field for e in result.errors if e.code == "E009"] == ["fluid_name"]

    def test_missing_schedule_type_limits_is_a_warning(self) -> None:
        """EnergyPlus warns that the limits are not found and runs the schedule unchecked."""
        doc = new_document(version=(24, 1, 0))
        doc.add("Schedule:Constant", "WaterTempSchedule", schedule_type_limits_name="Any Number", hourly_value=10.0)

        result = validate_document(doc)

        assert [e for e in result.errors if e.code == "E009"] == []
        warning = next(w for w in result.warnings if w.code == "W006")
        assert warning.field == "schedule_type_limits_name"
        assert "'Any Number'" in warning.message
        assert "only warns" in warning.message

    def test_setpoint_schedule_ignored_by_constant_ventilation(self) -> None:
        """CrossVent_1Zone_AirflowNetwork.idf: mode CONSTANT never reads the setpoint schedule."""
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "ZONA")
        doc.add(
            "AirflowNetwork:MultiZone:Zone",
            "",
            {
                "zone_name": "ZONA",
                "ventilation_control_mode": "CONSTANT",
                "ventilation_control_zone_temperature_setpoint_schedule_name": "WindowVentSched",
            },
            validate=False,
        )

        assert [e for e in validate_document(doc).errors if e.code == "E009"] == []

    def test_setpoint_schedule_read_by_temperature_ventilation(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "ZONA")
        doc.add(
            "AirflowNetwork:MultiZone:Zone",
            "",
            {
                "zone_name": "ZONA",
                "ventilation_control_mode": "Temperature",
                "ventilation_control_zone_temperature_setpoint_schedule_name": "WindowVentSched",
            },
            validate=False,
        )

        errors = [e for e in validate_document(doc).errors if e.code == "E009"]
        assert [e.field for e in errors] == ["ventilation_control_zone_temperature_setpoint_schedule_name"]

    @pytest.mark.parametrize(
        ("coefficient_type", "expected"), [("SurfaceAverageCalculation", []), ("Input", ["external_node_name"])]
    )
    def test_external_node_read_only_with_input_wind_pressure(self, coefficient_type: str, expected: list[str]) -> None:
        """AirflowNetwork3zVentAutoWPC.idf names external nodes it never defines, as SurfaceAverageCalculation allows."""
        doc = new_document(version=(24, 1, 0))
        doc.add(
            "AirflowNetwork:SimulationControl",
            "AFN",
            {"wind_pressure_coefficient_type": coefficient_type},
            validate=False,
        )
        doc.add(
            "AirflowNetwork:MultiZone:Surface",
            "",
            {"surface_name": "Wall", "leakage_component_name": "Crack", "external_node_name": "NFacade"},
            validate=False,
        )

        errors = [e for e in validate_document(doc).errors if e.code == "E009"]
        assert [e.field for e in errors if e.field == "external_node_name"] == expected


class TestRequiredName:
    """A type whose schema requires a Name refuses a blank one, as it refuses any blank required field."""

    @pytest.mark.parametrize("name", ["", "   "])
    def test_add_refuses_a_blank_name(self, name: str) -> None:
        doc = new_document()
        with pytest.raises(ValidationFailedError, match="Required field 'name' is missing"):
            doc.add("Zone", name)
        with pytest.raises(ValidationFailedError, match="Required field 'name' is missing"):
            doc.zones.add(name)
        assert len(doc.zones) == 0

    def test_add_without_a_name_is_refused(self) -> None:
        doc = new_document()
        with pytest.raises(ValidationFailedError) as excinfo:
            doc.add("Zone")
        assert [(e.code, e.field) for e in excinfo.value.errors] == [("E001", "name")]

    def test_a_type_whose_name_is_optional_is_not_checked(self) -> None:
        schema = get_schema((24, 1, 0))
        rules = _object_rules(schema, "Building")
        assert rules is not None
        assert not rules.name_required
        zone_rules = _object_rules(schema, "Zone")
        assert zone_rules is not None
        assert zone_rules.name_required

    def test_a_type_without_a_name_field_is_unaffected(self) -> None:
        doc = new_document()
        assert doc.add("Timestep", number_of_timesteps_per_hour=4).name == ""

    def test_validate_document_reports_a_blank_name(self) -> None:
        doc = new_document()
        doc.add("Zone", validate=False)
        result = validate_document(doc)
        assert [(e.obj_type, e.code, e.field) for e in result.errors] == [("Zone", "E001", "name")]

    def test_a_parsed_blank_name_is_reported(self, tmp_path: Path) -> None:
        path = tmp_path / "blank.idf"
        path.write_text("Version, 24.1;\nZone, , 0;\n")
        doc = parse_idf(path)
        result = validate_document(doc)
        assert any(e.code == "E001" and e.field == "name" and e.obj_type == "Zone" for e in result.errors)

    def test_renaming_to_a_blank_name_is_refused_in_a_strict_document(self) -> None:
        doc = new_document()
        zone = doc.add("Zone", "A")
        for blank in ("", "  "):
            with pytest.raises(ValidationFailedError, match="Required field 'name' is missing"):
                zone.name = blank
        assert zone.name == "A"
        assert doc.zones["A"] is zone

    def test_renaming_to_a_blank_name_is_allowed_in_a_lax_document(self) -> None:
        doc = new_document(strict=False)
        zone = doc.add("Zone", "A")
        zone.name = ""
        assert [(e.code, e.field) for e in validate_document(doc).errors] == [("E001", "name")]

    def test_renaming_a_type_whose_name_is_optional_to_blank_is_allowed(self) -> None:
        doc = new_document()
        building = next(iter(doc["Building"]))
        building.name = ""
        assert building.name == ""

    def test_eppy_newidfobject_creates_a_nameless_object_to_name_afterwards(self) -> None:
        doc = new_document()
        zone = doc.newidfobject("ZONE")
        zone.Name = "Office"
        assert doc.zones["Office"] is zone
        assert not validate_document(doc).errors

    def test_eppy_newidfobject_still_validates_the_other_fields(self) -> None:
        doc = new_document()
        with pytest.raises(ValidationFailedError) as excinfo:
            doc.newidfobject("Material", validate=True)
        fields = {e.field for e in excinfo.value.errors}
        assert "name" not in fields
        assert "thickness" in fields
        assert len(doc.materials) == 0


# ---------------------------------------------------------------------------
# Values inside extensible groups
# ---------------------------------------------------------------------------


class TestExtensibleGroupValues:
    """The type, choice and range of each value inside an extensible group are checked like a field's."""

    @staticmethod
    def _equipment_list(doc: IDFDocument, group: dict[str, object]) -> IDFObject:
        doc.add("Zone", "Z")
        return doc.add(
            "ZoneHVAC:EquipmentList",
            "EL",
            load_distribution_scheme="SequentialLoad",
            equipment=[group],
            validate=False,
        )

    def test_a_group_wrapper_that_is_not_a_list_is_left_to_the_type_check(self) -> None:
        doc = new_document(version=(24, 1, 0))
        el = self._equipment_list(doc, {"zone_equipment_object_type": "Zone"})
        # add() refuses a wrapper that is not a list; only data edited directly can hold one.
        el.data["equipment"] = {"zone_equipment_object_type": "Bogus:Type"}

        result = validate_document(doc)

        assert not [e for e in result.errors if (e.field or "").startswith("equipment[")]

    def test_bad_choice_type_and_range_in_a_group_are_reported(self) -> None:
        doc = new_document(version=(24, 1, 0))
        self._equipment_list(
            doc,
            {
                "zone_equipment_object_type": "Bogus:Type",
                "zone_equipment_name": "x",
                "zone_equipment_cooling_sequence": -1,
                "zone_equipment_heating_or_no_load_sequence": "abc",
            },
        )

        result = validate_document(doc, check_references=False)

        found = {(e.field, e.code) for e in result.errors}
        assert ("equipment[0].zone_equipment_object_type", "E004") in found
        assert ("equipment[0].zone_equipment_cooling_sequence", "E005") in found
        assert ("equipment[0].zone_equipment_heating_or_no_load_sequence", "E003") in found
        assert not result.is_valid

    def test_non_numeric_vertex_coordinate_is_reported(self, tmp_path: Path) -> None:
        path = tmp_path / "vertex.idf"
        path.write_text(
            "Version,24.1;\nZone,Z;\nMaterial,M,Rough,0.1,1,1000,1000;\nConstruction,C,M;\n"
            "BuildingSurface:Detailed,S1,Wall,C,Z,,Outdoors,,SunExposed,WindExposed,,,"
            "0,0,3,0,0,0,10,0,zzz,10,0,3;\n"
        )
        doc = parse_idf(path)

        result = validate_document(doc)

        assert [(e.field, e.code) for e in result.errors] == [("vertices[2].vertex_z_coordinate", "E003")]

    def test_valid_groups_raise_nothing(self, simple_doc: IDFDocument) -> None:
        assert validate_document(simple_doc).errors == []

    def test_add_refuses_a_bad_group_value(self) -> None:
        doc = new_document(version=(24, 1, 0))
        doc.add("Zone", "Z")
        with pytest.raises(ValidationFailedError, match="zone_equipment_object_type"):
            doc.add(
                "ZoneHVAC:EquipmentList",
                "EL",
                load_distribution_scheme="SequentialLoad",
                equipment=[{"zone_equipment_object_type": "Bogus:Type", "zone_equipment_name": "x"}],
            )

    def test_group_checks_follow_check_types_and_check_ranges(self) -> None:
        doc = new_document(version=(24, 1, 0))
        self._equipment_list(
            doc,
            {
                "zone_equipment_object_type": "Bogus:Type",
                "zone_equipment_name": "x",
                "zone_equipment_cooling_sequence": -1,
                "zone_equipment_heating_or_no_load_sequence": 1,
            },
        )

        result = validate_document(doc, check_references=False, check_types=False, check_ranges=False)

        assert result.errors == []


# ---------------------------------------------------------------------------
# Object types the schema requires in every model
# ---------------------------------------------------------------------------


class TestRequiredObjectTypes:
    """EnergyPlus refuses a model without Building or GlobalGeometryRules (the schema's top-level ``required``).

    Reported only when asked for with ``check_required_objects=True``: the idfkit-conformance corpus,
    which the Python and TypeScript libraries are both held to, lists no such finding by default.
    """

    def test_missing_required_objects_are_reported(self, tmp_path: Path) -> None:
        path = tmp_path / "no_building.idf"
        path.write_text("Version,24.1;\nZone,Z1;\n")
        doc = parse_idf(path)

        result = validate_document(doc, check_required_objects=True)

        missing = sorted(w.obj_type for w in result.warnings if w.code == "W007")
        assert missing == ["Building", "GlobalGeometryRules"]

    def test_not_reported_by_default(self, tmp_path: Path) -> None:
        path = tmp_path / "no_building.idf"
        path.write_text("Version,24.1;\nZone,Z1;\n")
        doc = parse_idf(path)

        assert not [w for w in validate_document(doc).warnings if w.code == "W007"]

    def test_present_required_objects_are_not_reported(self, simple_doc: IDFDocument) -> None:
        result = validate_document(simple_doc, check_required_objects=True)
        assert not [w for w in result.warnings if w.code == "W007"]

    def test_only_reported_for_the_types_asked_for(self, empty_doc: IDFDocument) -> None:
        result = validate_document(empty_doc, object_types=["Zone"], check_required_objects=True)
        assert not [w for w in result.warnings if w.code == "W007"]
        result = validate_document(empty_doc, object_types=["Building"], check_required_objects=True)
        assert [w.obj_type for w in result.warnings if w.code == "W007"] == ["Building"]


# ---------------------------------------------------------------------------
# object_types names
# ---------------------------------------------------------------------------


class TestObjectTypesArgument:
    @staticmethod
    def _doc_with_bad_material() -> IDFDocument:
        doc = new_document(version=(24, 1, 0))
        doc.add(
            "Material",
            "M1",
            roughness="Bogus",
            thickness=-1,
            conductivity=1,
            density=1,
            specific_heat=1,
            validate=False,
        )
        return doc

    def test_object_types_are_matched_case_insensitively(self) -> None:
        doc = self._doc_with_bad_material()
        exact = validate_document(doc, object_types=["Material"]).total_issues
        assert exact > 0
        assert validate_document(doc, object_types=["material"]).total_issues == exact
        assert validate_document(doc, object_types=["MATERIAL"]).total_issues == exact

    def test_unknown_object_type_raises(self) -> None:
        doc = self._doc_with_bad_material()
        with pytest.raises(UnknownObjectTypeError, match="Did you mean 'Material'"):
            validate_document(doc, object_types=["Materail"])
