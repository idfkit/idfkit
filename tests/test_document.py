"""Tests for IDFDocument class."""

from __future__ import annotations

import copy
import pickle
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest

from idfkit import IDFDocument, load_idf, new_document, save_idf, write_idf
from idfkit.cst import DocumentCST
from idfkit.document import AnyIDFDocument
from idfkit.exceptions import (
    DuplicateObjectError,
    InvalidFieldError,
    UnknownObjectTypeError,
    UnknownObjectTypeWarning,
    ValidationFailedError,
)
from idfkit.objects import IDFCollection, IDFObject
from idfkit.versions import LATEST_VERSION


class TestIDFDocumentInit:
    def test_default_version(self) -> None:
        from idfkit.versions import LATEST_VERSION

        doc = IDFDocument()
        assert doc.version == LATEST_VERSION

    def test_custom_version(self) -> None:
        doc = IDFDocument(version=(24, 1, 0))
        assert doc.version == (24, 1, 0)

    def test_filepath(self, tmp_path: Path) -> None:
        p = tmp_path / "test.idf"
        doc = IDFDocument(filepath=str(p))
        assert doc.filepath is not None
        assert str(doc.filepath) == str(p)

    def test_filepath_none(self) -> None:
        doc = IDFDocument()
        assert doc.filepath is None

    def test_schema_property(self, empty_doc: IDFDocument) -> None:
        assert empty_doc.schema is not None

    def test_collections_property(self) -> None:
        doc = IDFDocument()
        assert doc.collections == {}

    def test_references_property(self) -> None:
        doc = IDFDocument()
        assert doc.references is not None


class TestIDFDocumentCollectionAccess:
    def test_getitem_returns_empty_collection_for_absent_type(self) -> None:
        doc = IDFDocument()
        coll = doc["Zone"]
        assert isinstance(coll, IDFCollection)
        assert len(coll) == 0

    def test_getitem_returns_the_stored_collection_when_the_type_is_present(self, empty_doc: IDFDocument) -> None:
        empty_doc.add("Zone", "TestZone")
        assert empty_doc["Zone"] is empty_doc["Zone"]

    def test_getattr_python_alias(self, empty_doc: IDFDocument) -> None:
        empty_doc.add("Zone", "TestZone")
        zones = empty_doc.zones
        assert isinstance(zones, IDFCollection)
        assert len(zones) == 1

    def test_getattr_private_raises(self) -> None:
        doc = IDFDocument()
        with pytest.raises(AttributeError):
            _ = doc._something

    def test_getattr_dynamic_matching(self, empty_doc: IDFDocument) -> None:
        empty_doc.add("Zone", "TestZone")
        # Accessing via case-insensitive matching of existing collections
        coll = empty_doc.zone
        assert isinstance(coll, IDFCollection)

    def test_contains_existing_type(self, simple_doc: IDFDocument) -> None:
        assert "Zone" in simple_doc

    def test_contains_missing_type(self, simple_doc: IDFDocument) -> None:
        assert "NonexistentType" not in simple_doc

    def test_iter(self, simple_doc: IDFDocument) -> None:
        types = list(simple_doc)
        assert "Zone" in types
        assert "Material" in types

    def test_len(self, simple_doc: IDFDocument) -> None:
        assert len(simple_doc) > 0

    def test_len_empty(self) -> None:
        doc = IDFDocument()
        assert len(doc) == 0


class TestIDFDocumentObjectManipulation:
    def test_add_with_data_dict(self, empty_doc: IDFDocument) -> None:
        obj = empty_doc.add("Zone", "MyZone", {"x_origin": 10.0})
        assert obj.name == "MyZone"
        assert obj.x_origin == 10.0

    def test_add_with_kwargs(self, empty_doc: IDFDocument) -> None:
        obj = empty_doc.add("Zone", "MyZone", x_origin=10.0)
        assert obj.x_origin == 10.0

    def test_add_with_data_and_kwargs(self, empty_doc: IDFDocument) -> None:
        obj = empty_doc.add("Zone", "MyZone", {"x_origin": 10.0}, y_origin=20.0)
        assert obj.x_origin == 10.0
        assert obj.y_origin == 20.0

    def test_add_sets_schema(self, empty_doc: IDFDocument) -> None:
        obj = empty_doc.add("Zone", "MyZone")
        assert obj.schema_dict is not None

    def test_newidfobject(self, empty_doc: IDFDocument) -> None:
        obj = empty_doc.newidfobject("Zone", Name="TestZone", x_origin=5.0)
        assert obj.name == "TestZone"

    def test_addidfobject(self, empty_doc: IDFDocument) -> None:
        obj = IDFObject(obj_type="Zone", name="External")
        result = empty_doc.addidfobject(obj)
        assert result is obj
        assert len(empty_doc["Zone"]) == 1

    def test_addidfobjects(self, empty_doc: IDFDocument) -> None:
        objs = [
            IDFObject(obj_type="Zone", name="Z1"),
            IDFObject(obj_type="Zone", name="Z2"),
        ]
        results = empty_doc.addidfobjects(objs)
        assert len(results) == 2
        assert len(empty_doc["Zone"]) == 2

    def test_removeidfobject(self, empty_doc: IDFDocument) -> None:
        obj = empty_doc.add("Zone", "ToRemove")
        assert len(empty_doc["Zone"]) == 1
        empty_doc.removeidfobject(obj)
        assert len(empty_doc["Zone"]) == 0

    def test_removeidfobjects(self, empty_doc: IDFDocument) -> None:
        obj1 = empty_doc.add("Zone", "Z1")
        obj2 = empty_doc.add("Zone", "Z2")
        empty_doc.removeidfobjects([obj1, obj2])
        assert len(empty_doc["Zone"]) == 0

    def test_copyidfobject(self, empty_doc: IDFDocument) -> None:
        obj = empty_doc.add("Zone", "Original", {"x_origin": 5.0})
        copied = empty_doc.copyidfobject(obj, "CopiedZone")
        assert copied.name == "CopiedZone"
        assert copied.x_origin == 5.0
        assert len(empty_doc["Zone"]) == 2

    def test_copyidfobject_without_new_name(self, empty_doc: IDFDocument) -> None:
        obj = empty_doc.add("Zone", "Original")
        # Without a new name, it should raise DuplicateObjectError
        with pytest.raises(DuplicateObjectError):
            empty_doc.copyidfobject(obj)

    def test_getobject(self, simple_doc: IDFDocument) -> None:
        obj = simple_doc.getobject("Zone", "TestZone")
        assert obj is not None
        assert obj.name == "TestZone"

    def test_getobject_missing(self, simple_doc: IDFDocument) -> None:
        obj = simple_doc.getobject("Zone", "Nonexistent")
        assert obj is None

    def test_getobject_missing_type(self, simple_doc: IDFDocument) -> None:
        with pytest.warns(UnknownObjectTypeWarning):
            obj = simple_doc.getobject("Nonexistent", "X")
        assert obj is None


class TestAddExistingObject:
    """``doc.add(obj)`` and ``doc.remove(obj)``, the native forms of eppy's addidfobject/removeidfobject."""

    def test_add_returns_the_object_and_files_it(self, empty_doc: IDFDocument) -> None:
        obj = IDFObject(obj_type="Zone", name="External")
        assert empty_doc.add(obj) is obj
        assert empty_doc.getobject("Zone", "External") is obj

    def test_add_links_and_indexes_references(self, empty_doc: IDFDocument) -> None:
        empty_doc.add("Zone", "Core")
        source = new_document(version=empty_doc.version)
        source.add("Zone", "Core")
        people = source.add("People", "P", zone_or_zonelist_or_space_or_spacelist_name="Core", validate=False)
        twin = people.copy()
        empty_doc.add(twin, validate=False)
        assert twin in empty_doc.get_referencing("Core")
        empty_doc.rename("Zone", "Core", "Core2")
        assert twin.zone_or_zonelist_or_space_or_spacelist_name == "Core2"

    def test_add_validates_by_default(self, empty_doc: IDFDocument) -> None:
        material = empty_doc.add(
            "Material", "M", roughness="Rough", thickness=0.1, conductivity=1.0, density=1.0, specific_heat=900.0
        )
        bad = material.copy()
        bad.name = "Bad"
        bad.thickness = -1.0
        with pytest.raises(ValidationFailedError):
            empty_doc.add(bad)
        assert empty_doc.getobject("Material", "Bad") is None

    def test_add_validate_false_skips_validation(self, empty_doc: IDFDocument) -> None:
        bad = IDFObject(obj_type="Material", name="Bad", data={"thickness": -1.0})
        assert empty_doc.add(bad, validate=False) is bad
        assert empty_doc.getobject("Material", "Bad") is bad

    def test_add_refuses_a_duplicate_name(self, empty_doc: IDFDocument) -> None:
        zone = empty_doc.add("Zone", "Z")
        with pytest.raises(DuplicateObjectError):
            empty_doc.add(zone.copy())

    @pytest.mark.parametrize(
        ("args", "kwargs"),
        [(("Other",), {}), ((), {"x_origin": 1.0}), ((None, {"x_origin": 1.0}), {})],
    )
    def test_add_refuses_a_name_or_fields_beside_an_object(
        self, empty_doc: IDFDocument, args: tuple[object, ...], kwargs: dict[str, object]
    ) -> None:
        obj = IDFObject(obj_type="Zone", name="Z")
        add = cast("Callable[..., object]", empty_doc.add)
        with pytest.raises(TypeError, match="takes the object alone"):
            add(obj, *args, **kwargs)
        assert len(empty_doc["Zone"]) == 0

    def test_add_normalizes_choices(self, empty_doc: IDFDocument) -> None:
        source = new_document(version=empty_doc.version, normalize_choices=False)
        material = source.add(
            "Material", "M", roughness="ROUGH", thickness=0.1, conductivity=1.0, density=1.0, specific_heat=900.0
        )
        twin = material.copy()
        empty_doc.add(twin)
        assert twin.roughness == "Rough"

    def test_add_version_object_updates_document_version(self) -> None:
        doc = new_document(version=(24, 1, 0))
        for version in list(doc["Version"]):
            doc.remove(version)
        doc.add(IDFObject(obj_type="Version", name="", data={"version_identifier": "23.2"}), validate=False)
        assert doc.version == (23, 2, 0)

    def test_remove(self, empty_doc: IDFDocument) -> None:
        zone = empty_doc.add("Zone", "Core")
        people = empty_doc.add("People", "P", zone_or_zonelist_or_space_or_spacelist_name="Core", validate=False)
        empty_doc.remove(people)
        assert len(empty_doc["People"]) == 0
        assert empty_doc.get_referencing("Core") == set()
        empty_doc.remove(zone)
        assert len(empty_doc["Zone"]) == 0

    def test_add_refuses_a_second_singleton(self, empty_doc: IDFDocument) -> None:
        building = empty_doc.add("Building", "B1")
        twin = building.copy()
        twin.name = "B2"
        with pytest.raises(DuplicateObjectError):
            empty_doc.add(twin)
        with pytest.raises(DuplicateObjectError):
            empty_doc.add(twin, validate=False)
        assert len(empty_doc["Building"]) == 1

    def test_add_refuses_an_object_this_document_holds(self, empty_doc: IDFDocument) -> None:
        meter = empty_doc.add("Output:Meter", key_name="Electricity:Facility")
        with pytest.raises(DuplicateObjectError):
            empty_doc.add(meter)
        assert len(empty_doc["Output:Meter"]) == 1

    def test_add_refuses_an_object_another_document_holds(self, empty_doc: IDFDocument) -> None:
        other = new_document(version=empty_doc.version)
        zone = other.add("Zone", "Shared")
        with pytest.raises(ValueError, match="another document"):
            empty_doc.add(zone)
        assert len(empty_doc["Zone"]) == 0
        assert other.getobject("Zone", "Shared") is zone
        twin = zone.copy()
        twin.name = "Twin"
        assert empty_doc.add(twin) is twin
        other.remove(zone)
        assert empty_doc.add(zone) is zone

    def test_add_accepts_an_object_linked_to_a_document_that_does_not_hold_it(self, empty_doc: IDFDocument) -> None:
        other = new_document(version=empty_doc.version)
        other.add("Zone", "Elsewhere")
        # Linked to `other` but in none of its collections: of a type it has, and of one it has not.
        zone = IDFObject(obj_type="Zone", name="Z", document=other)
        material = IDFObject(obj_type="Material:NoMass", name="M", document=other)
        assert empty_doc.add(zone) is zone
        assert empty_doc.add(material, validate=False) is material
        assert other.getobject("Zone", "Z") is None

    def test_add_stores_the_schema_spelling_of_a_mis_cased_type(self, empty_doc: IDFDocument) -> None:
        zone = empty_doc.add(IDFObject(obj_type="zone", name="Lower"))
        assert zone.obj_type == "Zone"
        assert empty_doc.getobject("Zone", "Lower") is zone

    @pytest.mark.parametrize("validate", [True, False])
    def test_add_refuses_an_unknown_type(self, empty_doc: IDFDocument, validate: bool) -> None:
        with pytest.raises(UnknownObjectTypeError):
            empty_doc.add(IDFObject(obj_type="Zoen", name="Z"), validate=validate)

    @pytest.mark.parametrize("validate", [True, False])
    def test_add_refuses_an_unknown_key(self, empty_doc: IDFDocument, validate: bool) -> None:
        with pytest.raises(InvalidFieldError):
            empty_doc.add(IDFObject(obj_type="Zone", name="Z", data={"bogus_field": 1}), validate=validate)
        assert len(empty_doc["Zone"]) == 0

    def test_add_refuses_a_name_on_a_nameless_type(self, empty_doc: IDFDocument) -> None:
        meter = IDFObject(obj_type="Output:Meter", name="Junk", data={"key_name": "Electricity:Facility"})
        with pytest.raises(InvalidFieldError):
            empty_doc.add(meter, validate=False)
        assert len(empty_doc["Output:Meter"]) == 0

    def test_add_refreshes_the_schedules_cache(self, empty_doc: IDFDocument) -> None:
        empty_doc.add("ScheduleTypeLimits", "Fraction", lower_limit_value=0.0, upper_limit_value=1.0)
        first = empty_doc.add("Schedule:Constant", "S1", schedule_type_limits_name="Fraction", hourly_value=1.0)
        assert list(empty_doc.schedules_dict) == ["S1"]
        twin = first.copy()
        twin.name = "S2"
        empty_doc.add(twin)
        assert empty_doc.get_schedule("S2") is twin
        third = first.copy()
        third.name = "S3"
        empty_doc.addidfobject(third)
        assert empty_doc.get_schedule("S3") is third

    def test_remove_ignores_an_object_the_document_does_not_hold(self, empty_doc: IDFDocument) -> None:
        zone = empty_doc.add("Zone", "Core")
        people = empty_doc.add("People", "P", zone_or_zonelist_or_space_or_spacelist_name="Core", validate=False)
        stranger = people.copy()
        empty_doc.remove(stranger)
        assert empty_doc.getobject("People", "P") is people
        assert people in empty_doc.get_referencing("Core")
        assert empty_doc.getobject("Zone", "Core") is zone

    def test_add_refuses_a_copy_from_another_release(self) -> None:
        old = new_document(version=(9, 4, 0))
        target = new_document(version=(24, 1, 0))
        old.add("Zone", "Z")
        target.add("Zone", "Z")
        surface = old.add(
            "BuildingSurface:Detailed",
            "W",
            surface_type="Wall",
            construction_name="C",
            zone_name="Z",
            outside_boundary_condition="Outdoors",
            validate=False,
        )
        with pytest.raises(ValueError, match="another EnergyPlus release"):
            target.add(surface.copy(), validate=False)
        assert len(target["BuildingSurface:Detailed"]) == 0

    def test_add_accepts_a_copy_from_a_loaded_document_of_the_same_release(self, tmp_path: Path) -> None:
        source = new_document(version=(24, 1, 0))
        source.add("Zone", "A")
        source.add("Output:Meter", key_name="Electricity:Facility")
        path = tmp_path / "source.idf"
        save_idf(source, path)
        loaded = load_idf(path)
        target = new_document(version=(24, 1, 0))
        for obj_type in ("Zone", "Output:Meter"):
            twin = loaded[obj_type][0].copy()
            assert target.add(twin) is twin

    def test_remove_unlinks_the_object(self, empty_doc: IDFDocument) -> None:
        zone = empty_doc.add("Zone", "Core")
        people = empty_doc.add("People", "P", zone_or_zonelist_or_space_or_spacelist_name="Core", validate=False)
        empty_doc.remove(zone)
        zone.name = "Detached"
        assert people.zone_or_zonelist_or_space_or_spacelist_name == "Core"

    def test_add_without_a_schema_files_the_object(self) -> None:
        doc = IDFDocument(version=(24, 1, 0))  # no schema
        zone = IDFObject(obj_type="Zone", name="Z")
        assert doc.add(zone) is zone
        assert doc.getobject("Zone", "Z") is zone

    def test_remove_keeps_the_link_of_an_object_linked_elsewhere(self, empty_doc: IDFDocument) -> None:
        zone = empty_doc.add("Zone", "Z")
        other = new_document(version=empty_doc.version)
        other.addidfobject(zone)  # eppy's unchecked path files it in both and links it to `other`
        empty_doc.remove(zone)
        assert empty_doc.getobject("Zone", "Z") is None
        zone.name = "Renamed"
        assert other.getobject("Zone", "Renamed") is zone

    def test_eppy_aliases_still_work_unvalidated(self, empty_doc: IDFDocument) -> None:
        bad = IDFObject(obj_type="Material", name="Bad", data={"thickness": -1.0})
        assert empty_doc.addidfobject(bad) is bad
        empty_doc.removeidfobject(bad)
        assert len(empty_doc["Material"]) == 0


class TestIDFDocumentSingletons:
    def test_duplicate_seeded_building_raises(self) -> None:
        doc = new_document(version=(24, 1, 0))
        with pytest.raises(DuplicateObjectError):
            doc.add("Building", "OtherBuilding")

    def test_duplicate_seeded_global_geometry_rules_raises(self) -> None:
        doc = new_document(version=(24, 1, 0))
        with pytest.raises(DuplicateObjectError):
            doc.add(
                "GlobalGeometryRules",
                starting_vertex_position="UpperLeftCorner",
                vertex_entry_direction="Counterclockwise",
                coordinate_system="Relative",
            )

    def test_duplicate_non_seeded_singleton_raises(self, empty_doc: IDFDocument) -> None:
        empty_doc.add("Timestep", number_of_timesteps_per_hour=4)
        with pytest.raises(DuplicateObjectError):
            empty_doc.add("Timestep", number_of_timesteps_per_hour=6)

    def test_singleton_duplicate_check_is_case_insensitive(self) -> None:
        doc = new_document(version=(24, 1, 0))
        with pytest.raises(DuplicateObjectError):
            doc.add("building", "OtherBuilding")

    def test_non_singleton_still_allows_multiple(self, empty_doc: IDFDocument) -> None:
        empty_doc.add("Zone", "Z1")
        empty_doc.add("Zone", "Z2")
        assert len(empty_doc["Zone"]) == 2


class TestIDFDocumentRename:
    def test_rename_basic(self, empty_doc: IDFDocument) -> None:
        empty_doc.add("Zone", "OldName")
        empty_doc.rename("Zone", "OldName", "NewName")
        assert empty_doc.getobject("Zone", "NewName") is not None
        assert empty_doc.getobject("Zone", "OldName") is None

    def test_rename_updates_references(self, simple_doc: IDFDocument) -> None:
        simple_doc.rename("Zone", "TestZone", "RenamedZone")
        # The surfaces that referenced "TestZone" should now reference "RenamedZone"
        wall = simple_doc.getobject("BuildingSurface:Detailed", "TestWall")
        assert wall is not None
        assert wall.zone_name == "RenamedZone"

    def test_rename_nonexistent_raises(self, empty_doc: IDFDocument) -> None:
        with pytest.raises(KeyError):
            empty_doc.rename("Zone", "Nonexistent", "New")


class TestRenameSharedName:
    """Renaming one of two objects of different types that share a name rewrites only its own references."""

    @staticmethod
    def _concrete(doc: AnyIDFDocument) -> IDFObject:
        doc.add(
            "Material",
            "Concrete",
            roughness="Rough",
            thickness=0.2,
            conductivity=1.4,
            density=2300,
            specific_heat=900,
        )
        doc.add("Construction", "Concrete", outside_layer="Concrete")
        doc.add("Zone", "Z")
        return doc.add(
            "BuildingSurface:Detailed",
            "W",
            surface_type="Wall",
            construction_name="Concrete",
            zone_name="Z",
            outside_boundary_condition="Outdoors",
            sun_exposure="SunExposed",
            wind_exposure="WindExposed",
            validate=False,
        )

    def test_material_rename_leaves_construction_references(self) -> None:
        doc = new_document(version=(26, 1, 0))
        wall = self._concrete(doc)
        doc["Material"]["Concrete"].name = "Concrete 200mm"
        assert wall.construction_name == "Concrete"
        assert doc["Construction"]["Concrete"].outside_layer == "Concrete 200mm"
        # The graph followed only the edge that moved, so a later rename still finds the rest.
        doc.rename("Construction", "Concrete", "Wall Concrete")
        assert wall.construction_name == "Wall Concrete"

    def test_construction_rename_leaves_layer_reference(self) -> None:
        doc = new_document(version=(26, 1, 0))
        wall = self._concrete(doc)
        doc.rename("Construction", "Concrete", "Wall Concrete")
        assert wall.construction_name == "Wall Concrete"
        assert doc["Construction"]["Wall Concrete"].outside_layer == "Concrete"

    def test_zone_rename_leaves_schedule_reference(self) -> None:
        doc = new_document(version=(26, 1, 0))
        doc.add("Zone", "Office")
        doc.add("Schedule:Constant", "Office", hourly_value=1)
        people = doc.add(
            "People",
            "P",
            zone_or_zonelist_or_space_or_spacelist_name="Office",
            number_of_people_schedule_name="Office",
            activity_level_schedule_name="Office",
            number_of_people_calculation_method="People",
            number_of_people=3,
        )
        doc.rename("Zone", "Office", "Open Office")
        assert people.zone_or_zonelist_or_space_or_spacelist_name == "Open Office"
        assert people.number_of_people_schedule_name == "Office"
        doc.rename("Schedule:Constant", "Office", "Office Occupancy")
        assert people.zone_or_zonelist_or_space_or_spacelist_name == "Open Office"
        assert people.number_of_people_schedule_name == "Office Occupancy"

    def test_akin_field_follows_rename(self) -> None:
        """A field EnergyPlus resolves more widely than its object_list follows the rename too.

        ``SurfaceProperty:LocalEnvironment`` asks for ``SurfaceNames``, which a window is not in, and
        EnergyPlus's own example files put a window there.
        """
        doc = new_document(version=(26, 1, 0))
        doc.add("FenestrationSurface:Detailed", "Win", validate=False)
        env = doc.add("SurfaceProperty:LocalEnvironment", "Env", exterior_surface_name="Win", validate=False)
        doc.rename("FenestrationSurface:Detailed", "Win", "Window 1")
        assert env.exterior_surface_name == "Window 1"

    def test_removed_namesake_keeps_references(self) -> None:
        """Removing the Material leaves the surfaces' edges to the Construction of the same name."""
        doc = new_document(version=(26, 1, 0))
        wall = self._concrete(doc)
        doc["Construction"]["Concrete"].outside_layer = ""
        doc.removeidfobject(doc["Material"]["Concrete"])
        assert wall in doc.references.get_referencing("Concrete")
        doc.rename("Construction", "Concrete", "Wall Concrete")
        assert wall.construction_name == "Wall Concrete"

    def test_contributed_list_follows_rename(self) -> None:
        """A field pointing into a list that a contributing ``reference`` field fills follows too.

        ``HVACTemplate:Zone:ConstantVolume.zone_name`` points at the Zone and re-declares it into
        ``HVACTemplateConstantVolumeZones``, which the system's control-zone fields ask for.
        """
        from idfkit.validation import validate_document

        doc = new_document(version=(26, 1, 0))
        doc.add("Zone", "Space 5")
        system = doc.add(
            "HVACTemplate:System:ConstantVolume",
            "AHU",
            cooling_coil_control_zone_name="Space 5",
            heating_coil_control_zone_name="Space 5",
            validate=False,
        )
        template_zone = doc.add(
            "HVACTemplate:Zone:ConstantVolume",
            zone_name="Space 5",
            template_constant_volume_system_name="AHU",
            validate=False,
        )
        doc.rename("Zone", "Space 5", "Renamed Zone")
        assert template_zone.zone_name == "Renamed Zone"
        assert system.cooling_coil_control_zone_name == "Renamed Zone"
        assert system.heating_coil_control_zone_name == "Renamed Zone"
        assert [e for e in validate_document(doc).errors if e.code == "E009"] == []


class TestIDFDocumentSchedules:
    def test_get_schedule(self, empty_doc: IDFDocument) -> None:
        empty_doc.add("Schedule:Constant", "AlwaysOn", {"hourly_value": 1.0})
        sched = empty_doc.get_schedule("AlwaysOn")
        assert sched is not None
        assert sched.name == "AlwaysOn"

    def test_get_schedule_case_insensitive(self, empty_doc: IDFDocument) -> None:
        empty_doc.add("Schedule:Constant", "AlwaysOn", {"hourly_value": 1.0})
        assert empty_doc.get_schedule("alwayson") is not None
        assert empty_doc.get_schedule("ALWAYSON") is not None

    def test_get_schedule_missing(self, empty_doc: IDFDocument) -> None:
        assert empty_doc.get_schedule("Nonexistent") is None

    def test_schedules_cache_invalidation(self, empty_doc: IDFDocument) -> None:
        empty_doc.add("Schedule:Constant", "S1", {"hourly_value": 1.0})
        _ = empty_doc.schedules_dict  # populates cache
        empty_doc.add("Schedule:Constant", "S2", {"hourly_value": 0.5})
        # Cache should be invalidated
        assert "S2" in empty_doc.schedules_dict

    def test_get_used_schedules(self, empty_doc: IDFDocument) -> None:
        empty_doc.add("Schedule:Constant", "UsedSchedule", {"hourly_value": 1.0})
        empty_doc.add("Schedule:Constant", "UnusedSchedule", {"hourly_value": 0.5})
        empty_doc.add("Zone", "TestZone")
        # Using validate=False since we're only testing reference tracking, not full People validity
        empty_doc.add(
            "People",
            "TestPeople",
            {
                "zone_or_zonelist_or_space_or_spacelist_name": "TestZone",
                "number_of_people_schedule_name": "UsedSchedule",
            },
            validate=False,
        )
        used = empty_doc.get_used_schedules()
        assert "USEDSCHEDULE" in used


class TestIDFDocumentSurfaces:
    def test_getsurfaces_all(self, simple_doc: IDFDocument) -> None:
        surfaces = simple_doc.getsurfaces()
        assert len(surfaces) == 2

    def test_getsurfaces_by_type(self, simple_doc: IDFDocument) -> None:
        walls = simple_doc.getsurfaces("wall")
        assert len(walls) == 1
        assert walls[0].name == "TestWall"

    def test_getsurfaces_floor(self, simple_doc: IDFDocument) -> None:
        floors = simple_doc.getsurfaces("floor")
        assert len(floors) == 1
        assert floors[0].name == "TestFloor"

    def test_getsurfaces_no_match(self, simple_doc: IDFDocument) -> None:
        roofs = simple_doc.getsurfaces("roof")
        assert len(roofs) == 0


class TestIDFDocumentIteration:
    def test_all_objects(self, simple_doc: IDFDocument) -> None:
        all_objs = list(simple_doc.all_objects)
        assert len(all_objs) == len(simple_doc)
        assert all(isinstance(o, IDFObject) for o in all_objs)

    def test_objects_by_type(self, simple_doc: IDFDocument) -> None:
        pairs = list(simple_doc.objects_by_type())
        types = [t for t, _ in pairs]
        assert "Zone" in types
        assert "Material" in types


class TestIDFDocumentCopy:
    def test_copy(self, simple_doc: IDFDocument) -> None:
        copied = simple_doc.copy()
        assert copied is not simple_doc
        assert len(copied) == len(simple_doc)
        assert copied.version == simple_doc.version

    def test_copy_independence(self, simple_doc: IDFDocument) -> None:
        copied = simple_doc.copy()
        copied.add("Zone", "NewZone")
        assert len(copied["Zone"]) == 2
        assert len(simple_doc["Zone"]) == 1


class TestIDFDocumentStringRepresentation:
    def test_repr(self, empty_doc: IDFDocument) -> None:
        r = repr(empty_doc)
        assert "IDFDocument" in r
        assert "24.1.0" in r

    def test_str(self, simple_doc: IDFDocument) -> None:
        s = str(simple_doc)
        assert "IDFDocument" in s
        assert "Zone" in s


class TestIDFObjectsView:
    def test_idfobjects_access(self, simple_doc: IDFDocument) -> None:
        view = simple_doc.idfobjects
        zones = view["Zone"]
        assert len(zones) == 1

    def test_idfobjects_case_insensitive(self, simple_doc: IDFDocument) -> None:
        view = simple_doc.idfobjects
        zones = view["ZONE"]
        assert len(zones) == 1

    def test_idfobjects_contains(self, simple_doc: IDFDocument) -> None:
        view = simple_doc.idfobjects
        assert "Zone" in view
        assert "ZONE" in view
        assert "NonexistentType" not in view

    def test_idfobjects_iter(self, simple_doc: IDFDocument) -> None:
        view = simple_doc.idfobjects
        types = list(view)
        assert "Zone" in types

    def test_idfobjects_keys(self, simple_doc: IDFDocument) -> None:
        view = simple_doc.idfobjects
        keys = view.keys()
        assert isinstance(keys, list)
        assert "Zone" in keys

    def test_idfobjects_values(self, simple_doc: IDFDocument) -> None:
        view = simple_doc.idfobjects
        vals = view.values()
        assert all(isinstance(v, IDFCollection) for v in vals)

    def test_idfobjects_items(self, simple_doc: IDFDocument) -> None:
        view = simple_doc.idfobjects
        items = view.items()
        assert all(isinstance(k, str) and isinstance(v, IDFCollection) for k, v in items)

    def test_idfobjects_contains_non_string(self, simple_doc: IDFDocument) -> None:
        view = simple_doc.idfobjects
        assert 42 not in view


class TestNameChangeConsistency:
    """Verify that name changes via all code paths update collection index, referencing objects, and graph."""

    def test_name_setter_updates_collection_index(self, simple_doc: IDFDocument) -> None:
        zone = simple_doc.getobject("Zone", "TestZone")
        assert zone is not None
        zone.name = "RenamedZone"
        assert simple_doc.getobject("Zone", "RenamedZone") is zone
        assert simple_doc.getobject("Zone", "TestZone") is None

    def test_name_setter_updates_referencing_objects(self, simple_doc: IDFDocument) -> None:
        zone = simple_doc.getobject("Zone", "TestZone")
        assert zone is not None
        zone.name = "RenamedZone"
        wall = simple_doc.getobject("BuildingSurface:Detailed", "TestWall")
        assert wall is not None
        assert wall.zone_name == "RenamedZone"

    def test_name_setter_updates_graph(self, simple_doc: IDFDocument) -> None:
        zone = simple_doc.getobject("Zone", "TestZone")
        assert zone is not None
        zone.name = "RenamedZone"
        refs = simple_doc.references.get_referencing("RenamedZone")
        assert len(refs) > 0
        assert not simple_doc.references.is_referenced("TestZone")

    def test_capital_name_setter_updates_all(self, simple_doc: IDFDocument) -> None:
        zone = simple_doc.getobject("Zone", "TestZone")
        assert zone is not None
        zone.Name = "ViaCapitalName"
        assert simple_doc.getobject("Zone", "ViaCapitalName") is zone
        assert simple_doc.getobject("Zone", "TestZone") is None
        wall = simple_doc.getobject("BuildingSurface:Detailed", "TestWall")
        assert wall is not None
        assert wall.zone_name == "ViaCapitalName"

    def test_setattr_name_updates_all(self, simple_doc: IDFDocument) -> None:
        zone = simple_doc.getobject("Zone", "TestZone")
        assert zone is not None
        zone.NAME = "ViaSetattr"
        assert simple_doc.getobject("Zone", "ViaSetattr") is zone
        wall = simple_doc.getobject("BuildingSurface:Detailed", "TestWall")
        assert wall is not None
        assert wall.zone_name == "ViaSetattr"

    def test_setitem_index_zero_updates_all(self, simple_doc: IDFDocument) -> None:
        zone = simple_doc.getobject("Zone", "TestZone")
        assert zone is not None
        zone[0] = "ViaIndex"
        assert simple_doc.getobject("Zone", "ViaIndex") is zone
        assert simple_doc.getobject("Zone", "TestZone") is None
        wall = simple_doc.getobject("BuildingSurface:Detailed", "TestWall")
        assert wall is not None
        assert wall.zone_name == "ViaIndex"

    def test_rename_method_still_works(self, simple_doc: IDFDocument) -> None:
        simple_doc.rename("Zone", "TestZone", "ViaRename")
        assert simple_doc.getobject("Zone", "ViaRename") is not None
        wall = simple_doc.getobject("BuildingSurface:Detailed", "TestWall")
        assert wall is not None
        assert wall.zone_name == "ViaRename"

    def test_name_change_noop_when_same(self, simple_doc: IDFDocument) -> None:
        zone = simple_doc.getobject("Zone", "TestZone")
        assert zone is not None
        zone.name = "TestZone"
        assert simple_doc.getobject("Zone", "TestZone") is zone


class TestReferenceFieldChangeConsistency:
    """Verify that reference field changes update the graph."""

    def test_setattr_reference_field_updates_graph(self, simple_doc: IDFDocument) -> None:
        # Change the zone_name on a surface
        wall = simple_doc.getobject("BuildingSurface:Detailed", "TestWall")
        assert wall is not None
        # Add a second zone
        simple_doc.add("Zone", "Zone2")
        wall.zone_name = "Zone2"
        # Graph should now show the wall referencing Zone2
        refs = simple_doc.references.get_referencing("Zone2")
        assert wall in refs
        # Old reference should be removed
        refs_old = simple_doc.references.get_referencing("TestZone")
        assert wall not in refs_old

    def test_setitem_reference_field_updates_graph(self, simple_doc: IDFDocument) -> None:
        wall = simple_doc.getobject("BuildingSurface:Detailed", "TestWall")
        assert wall is not None
        assert wall.field_order is not None
        # Find the index of zone_name in field_order
        zone_idx = wall.field_order.index("zone_name") + 1  # +1 because index 0 is name
        simple_doc.add("Zone", "Zone2")
        wall[zone_idx] = "Zone2"
        refs = simple_doc.references.get_referencing("Zone2")
        assert wall in refs

    def test_non_reference_field_does_not_touch_graph(self, simple_doc: IDFDocument) -> None:
        wall = simple_doc.getobject("BuildingSurface:Detailed", "TestWall")
        assert wall is not None
        initial_refs = len(simple_doc.references)
        wall.number_of_vertices = 3
        assert len(simple_doc.references) == initial_refs

    def test_detached_object_no_crash(self) -> None:
        obj = IDFObject(obj_type="Zone", name="Detached")
        # No document, no crash
        obj.name = "Renamed"
        assert obj.name == "Renamed"
        obj.x_origin = 5.0
        assert obj.x_origin == 5.0


class TestGetIddGroupDict:
    def test_basic(self, simple_doc: IDFDocument) -> None:
        groups = simple_doc.getiddgroupdict()
        assert isinstance(groups, dict)
        # BuildingSurface:Detailed should be in "Thermal Zones and Surfaces" group
        assert "Thermal Zones and Surfaces" in groups
        assert "BuildingSurface:Detailed" in groups["Thermal Zones and Surfaces"]


def _refused(exc: Exception) -> list[str]:
    """The keys an add() refusal names."""
    assert isinstance(exc, InvalidFieldError)
    return [entry.name for entry in exc.refused]


# An unknown key raises InvalidFieldError, as update() and attribute access do, whether or not the
# values are validated (validate=False skips value checks only). Neither mode stores it.
REFUSAL_MODES = [
    pytest.param(True, InvalidFieldError, id="validate"),
    pytest.param(False, InvalidFieldError, id="no-validate"),
]


class TestAddRefusesUnknownKeys:
    """``add()`` never stores a key the type does not name: the writers would drop it."""

    @pytest.mark.parametrize(("validate", "error"), REFUSAL_MODES)
    def test_unknown_fields_are_all_named(self, empty_doc: IDFDocument, validate: bool, error: type[Exception]) -> None:
        with pytest.raises(error) as exc_info:
            empty_doc.add("Zone", "Z", x_orign=1.0, y_orign=2.0, validate=validate)
        assert _refused(exc_info.value) == ["x_orign", "y_orign"]
        assert len(empty_doc["Zone"]) == 0

    @pytest.mark.parametrize(("validate", "error"), REFUSAL_MODES)
    def test_nonexistent_extensible_spelling(
        self, empty_doc: IDFDocument, validate: bool, error: type[Exception]
    ) -> None:
        with pytest.raises(error) as exc_info:
            empty_doc.add("Output:Table:SummaryReports", "", report_1="AllSummary", validate=validate)
        assert _refused(exc_info.value) == ["report_1"]
        assert len(empty_doc["Output:Table:SummaryReports"]) == 0

    @pytest.mark.parametrize(("validate", "error"), REFUSAL_MODES)
    def test_unknown_key_beside_wrapper(self, empty_doc: IDFDocument, validate: bool, error: type[Exception]) -> None:
        with pytest.raises(error) as exc_info:
            empty_doc.add(
                "Output:Table:SummaryReports", "", reports=[{"report_name": "AllSummary"}], bogus="x", validate=validate
            )
        assert _refused(exc_info.value) == ["bogus"]

    @pytest.mark.parametrize("value", [None, ""])
    @pytest.mark.parametrize(("validate", "error"), REFUSAL_MODES)
    def test_blank_unknown_key(
        self, empty_doc: IDFDocument, validate: bool, error: type[Exception], value: str | None
    ) -> None:
        with pytest.raises(error) as exc_info:
            empty_doc.add("Zone", "Z", bogus=value, validate=validate)
        assert _refused(exc_info.value) == ["bogus"]

    @pytest.mark.parametrize("validate", [True, False])
    def test_wrapper_list_is_stored_intact(self, empty_doc: IDFDocument, validate: bool) -> None:
        obj = empty_doc.add(
            "Output:Table:SummaryReports", "", reports=[{"report_name": "AllSummary"}], validate=validate
        )
        assert obj.data == {"reports": [{"report_name": "AllSummary"}]}

    @pytest.mark.filterwarnings("ignore::DeprecationWarning")
    @pytest.mark.parametrize("validate", [True, False])
    def test_valid_flat_spellings_are_folded(self, empty_doc: IDFDocument, validate: bool) -> None:
        obj = empty_doc.add(
            "Output:Table:SummaryReports",
            "",
            report_name="AllSummary",
            report_name_2="ZoneComponentLoadSummary",
            validate=validate,
        )
        assert obj.data == {
            "reports": [{"report_name": "AllSummary"}, {"report_name": "ZoneComponentLoadSummary"}],
        }

    @pytest.mark.parametrize("validate", [True, False])
    def test_unknown_key_inside_a_group(self, empty_doc: IDFDocument, validate: bool) -> None:
        """Validation does not look inside groups, so add() refuses this in both modes, as update() does."""
        with pytest.raises(TypeError, match="report_nme"):
            empty_doc.add("Output:Table:SummaryReports", "", reports=[{"report_nme": "AllSummary"}], validate=validate)
        assert len(empty_doc["Output:Table:SummaryReports"]) == 0

    @pytest.mark.parametrize("validate", [True, False])
    @pytest.mark.parametrize("reports", [["AllSummary"], [("report_name", "AllSummary")], "AllSummary"])
    def test_wrapper_value_of_the_wrong_shape(self, empty_doc: IDFDocument, validate: bool, reports: object) -> None:
        with pytest.raises(TypeError, match="wrapper-value"):
            empty_doc.add("Output:Table:SummaryReports", "", reports=reports, validate=validate)

    def test_live_group_view_is_refused(self, empty_doc: IDFDocument) -> None:
        """Another object's ``vertices`` is a view, not a list; storing it would lose the groups."""
        verts = [
            {"vertex_x_coordinate": x, "vertex_y_coordinate": 0.0, "vertex_z_coordinate": z}
            for x, z in ((0, 1), (0, 0), (1, 0))
        ]
        w1 = empty_doc.add("BuildingSurface:Detailed", "W1", surface_type="Wall", vertices=verts, validate=False)
        with pytest.raises(TypeError, match="expected a list"):
            empty_doc.add("BuildingSurface:Detailed", "W2", surface_type="Wall", vertices=w1.vertices, validate=False)
        w2 = empty_doc.add(
            "BuildingSurface:Detailed", "W2", surface_type="Wall", vertices=w1.vertices.as_list(), validate=False
        )
        assert len(w2.vertices) == 3

    def test_misspelt_field_suggests_the_closest(self, empty_doc: IDFDocument) -> None:
        """add(), update() and attribute access raise the same error, naming the field meant."""
        with pytest.raises(InvalidFieldError, match="Did you mean 'ceiling_height'") as add_info:
            empty_doc.add("Zone", "Z", ceiling_heigth=3.0)
        assert add_info.value.suggestions == {"ceiling_heigth": "ceiling_height"}
        zone = empty_doc.add("Zone", "Z")
        with pytest.raises(InvalidFieldError, match="Did you mean 'ceiling_height'"):
            zone.update(ceiling_heigth=3.0)
        with pytest.raises(InvalidFieldError, match="Did you mean 'ceiling_height'"):
            _ = zone.ceiling_heigth

    @pytest.mark.parametrize("key", ["Ceiling_Height", "Ceiling Height"])
    def test_spelling_hint_is_not_repeated(self, empty_doc: IDFDocument, key: str) -> None:
        """A refusal line that already says how to spell the field gets no second "Did you mean"."""
        with pytest.raises(InvalidFieldError, match="spell it 'ceiling_height'") as exc_info:
            empty_doc.add("Zone", "Z", {key: 3.0})
        assert "Did you mean" not in str(exc_info.value)
        assert exc_info.value.suggestions == {}

    def test_name_in_fields_points_to_the_name_argument(self, empty_doc: IDFDocument) -> None:
        with pytest.raises(InvalidFieldError, match="name argument") as exc_info:
            empty_doc.add("Zone", "", {"name": "Z"}, validate=False)
        assert [(e.name, e.reason) for e in exc_info.value.refused] == [("name", "name")]

    def test_display_spelling_names_the_field(self, empty_doc: IDFDocument) -> None:
        """update() resolves "X Origin"; add() stores keys as given, so it refuses and names the field."""
        with pytest.raises(InvalidFieldError, match="spell it 'x_origin'"):
            empty_doc.add("Zone", "Z", {"X Origin": 1.0}, validate=False)

    def test_error_lists_the_wrapper_key(self, empty_doc: IDFDocument) -> None:
        with pytest.raises(InvalidFieldError) as exc_info:
            empty_doc.add("Output:Table:SummaryReports", "", report_1="AllSummary", validate=False)
        assert exc_info.value.available_fields == ["reports"]

    def test_field_ending_in_underscore_is_known(self, empty_doc: IDFDocument) -> None:
        """Some schema fields end in "_", which to_python_name would strip; they are still fields."""
        obj = empty_doc.add(
            "GroundHeatTransfer:Basement:Interior", "", cond_flag_is_the_basement_conditioned_="TRUE", validate=False
        )
        assert obj.data == {"cond_flag_is_the_basement_conditioned_": "TRUE"}

    @pytest.mark.parametrize("validate", [True, False])
    def test_duplicate_singleton_is_reported_first(self, empty_doc: IDFDocument, validate: bool) -> None:
        empty_doc.add("Building", "B1", validate=False)
        with pytest.raises(DuplicateObjectError):
            empty_doc.add("Building", "B2", bogus=1, validate=validate)

    def test_validate_false_still_skips_value_checks(self, empty_doc: IDFDocument) -> None:
        obj = empty_doc.add("Zone", "TestZone", multiplier="not-a-number", validate=False)
        assert obj.data["multiplier"] == "not-a-number"


class TestAddWithValidation:
    def test_add_valid_object_with_validation(self, empty_doc: IDFDocument) -> None:
        # Valid Zone object should succeed
        obj = empty_doc.add("Zone", "TestZone", x_origin=0.0, validate=True)
        assert obj.name == "TestZone"
        assert len(empty_doc["Zone"]) == 1

    def test_add_object_with_unknown_field_raises(self, empty_doc: IDFDocument) -> None:
        # An unknown field raises InvalidFieldError, as update() does
        with pytest.raises(InvalidFieldError) as exc_info:
            empty_doc.add("Zone", "TestZone", fake_field=123, validate=True)

        # Check the error message mentions the unknown field
        assert "fake_field" in str(exc_info.value)

    def test_add_material_missing_required_field(self, empty_doc: IDFDocument) -> None:
        # Material requires roughness, thickness, conductivity, density, specific_heat
        with pytest.raises(ValidationFailedError) as exc_info:
            empty_doc.add("Material", "TestMaterial", roughness="MediumSmooth", validate=True)

        # Should report missing required fields
        assert "Required field" in str(exc_info.value) or "missing" in str(exc_info.value).lower()

    def test_add_material_with_all_required_fields(self, empty_doc: IDFDocument) -> None:
        # Material with all required fields should succeed
        obj = empty_doc.add(
            "Material",
            "TestMaterial",
            roughness="MediumSmooth",
            thickness=0.1,
            conductivity=1.0,
            density=2000.0,
            specific_heat=1000.0,
            validate=True,
        )
        assert obj.name == "TestMaterial"
        assert len(empty_doc["Material"]) == 1

    def test_add_with_invalid_enum_value(self, empty_doc: IDFDocument) -> None:
        # Invalid enum value should raise ValidationFailedError
        with pytest.raises(ValidationFailedError):
            empty_doc.add(
                "Material",
                "TestMaterial",
                roughness="InvalidRoughness",
                thickness=0.1,
                conductivity=1.0,
                density=2000.0,
                specific_heat=1000.0,
                validate=True,
            )

    def test_validation_default_is_true(self, empty_doc: IDFDocument) -> None:
        # By default, validation is enabled to catch errors early
        with pytest.raises(ValidationFailedError):
            empty_doc.add("Zone", "TestZone", ceiling_height="tall")


class TestDocumentProperties:
    """Tests for document property accessors."""

    def test_strict_property_default_true(self) -> None:
        doc = IDFDocument()
        assert doc.strict is True

    def test_strict_property_false(self) -> None:
        doc = IDFDocument(strict=False)
        assert doc.strict is False

    def test_cst_property_none_by_default(self, empty_doc: IDFDocument) -> None:
        assert empty_doc.cst is None

    def test_raw_text_property_none_by_default(self, empty_doc: IDFDocument) -> None:
        assert empty_doc.raw_text is None

    def test_cst_property_populated_by_preserve_formatting(self, idf_file: Path) -> None:
        doc = load_idf(str(idf_file), preserve_formatting=True)
        assert isinstance(doc.cst, DocumentCST)
        assert len(doc.cst.nodes) > 0

    def test_raw_text_property_populated_by_preserve_formatting(self, idf_file: Path) -> None:
        doc = load_idf(str(idf_file), preserve_formatting=True)
        assert isinstance(doc.raw_text, str)
        assert len(doc.raw_text) > 0

    def test_get_collection(self, empty_doc: IDFDocument) -> None:
        empty_doc.add("Zone", "Z1")
        coll = empty_doc.get_collection("Zone")
        assert isinstance(coll, IDFCollection)
        assert len(coll) == 1

    def test_keys_returns_nonempty_types(self, simple_doc: IDFDocument) -> None:
        keys = simple_doc.keys()
        assert "Zone" in keys
        assert "Material" in keys

    def test_values_returns_nonempty_collections(self, simple_doc: IDFDocument) -> None:
        vals = simple_doc.values()
        assert len(vals) > 0
        assert all(isinstance(v, IDFCollection) for v in vals)

    def test_items_returns_pairs(self, simple_doc: IDFDocument) -> None:
        items = simple_doc.items()
        types = [k for k, _ in items]
        assert "Zone" in types

    def test_getattr_raises_for_unknown(self, empty_doc: IDFDocument) -> None:
        with pytest.raises(AttributeError):
            _ = empty_doc.totally_unknown_attribute_xyz

    def test_getattr_raises_after_loop_with_no_match(self, empty_doc: IDFDocument) -> None:
        # Populate a collection so the __getattr__ loop iterates at least once
        empty_doc.add("Zone", "Z1", validate=False)
        with pytest.raises(AttributeError):
            _ = empty_doc.xyznonexistent123  # not in _PYTHON_TO_IDF, not matching 'Zone'

    def test_describe_raises_without_schema(self) -> None:
        doc = IDFDocument(version=(24, 1, 0))  # no schema
        with pytest.raises(ValueError, match="No schema"):
            doc.describe("Zone")

    def test_str_contains_sorted_types(self, simple_doc: IDFDocument) -> None:
        s = str(simple_doc)
        assert "Zone" in s
        # Sorted ensures alphabetical order
        zone_pos = s.index("Zone")
        material_pos = s.index("Material")
        assert material_pos < zone_pos  # "Material" < "Zone" alphabetically


class TestDocumentAddNoSchema:
    """Tests for add() when no schema is loaded."""

    def test_add_without_schema_does_not_validate(self) -> None:
        doc = IDFDocument(version=(24, 1, 0))  # no schema
        obj = doc.add("Zone", "TestZone", validate=False)
        assert obj.name == "TestZone"

    def test_resolve_schema_obj_type_no_schema(self) -> None:
        doc = IDFDocument(version=(24, 1, 0))
        result = doc._resolve_schema_obj_type("SomeType")  # pyright: ignore[reportPrivateUsage]
        assert result == "SomeType"

    def test_find_existing_collection_type_not_found(self, empty_doc: IDFDocument) -> None:
        result = empty_doc._find_existing_collection_type("NonExistent")  # pyright: ignore[reportPrivateUsage]
        assert result is None


class TestBuildFieldOrderForAdd:
    """Tests for _build_field_order_for_add static method."""

    def test_returns_none_when_base_is_none(self) -> None:
        result = IDFDocument._build_field_order_for_add(None, {}, None)  # pyright: ignore[reportPrivateUsage]
        assert result is None


class TestRemoveIdfObjectEdgeCases:
    """Extra remove tests to cover edge cases."""

    def test_remove_obj_not_in_collections(self, empty_doc: IDFDocument) -> None:
        obj = IDFObject(obj_type="GhostType", name="Ghost")
        # Should not raise even when type not in collections
        empty_doc.removeidfobject(obj)

    def test_remove_invalidates_schedule_cache(self, empty_doc: IDFDocument) -> None:
        sched = empty_doc.add("Schedule:Constant", "S1", {"hourly_value": 1.0})
        assert empty_doc.get_schedule("S1") is sched  # populate cache and verify present
        empty_doc.removeidfobject(sched)
        # After removal the schedule must no longer appear in the lookup result
        assert empty_doc.get_schedule("S1") is None

    def test_remove_with_cst(self, idf_file: Path) -> None:
        doc = load_idf(str(idf_file), preserve_formatting=True)
        assert doc.cst is not None
        zone = doc.getobject("Zone", "TestZone")
        assert zone is not None
        nodes_before = len(doc.cst.nodes)
        doc.removeidfobject(zone)
        # Node text should be cleared but node count stays the same
        assert len(doc.cst.nodes) == nodes_before


class TestCollectionRemove:
    """``collection.remove(obj)`` removes the object from the document, as ``removeidfobject`` does."""

    def test_remove_unregisters_references(self, simple_doc: IDFDocument) -> None:
        construction = simple_doc["Construction"]["TestConstruction"]
        simple_doc["Construction"].remove(construction)
        assert "TestConstruction" not in simple_doc["Construction"]
        assert construction not in simple_doc.get_referencing("TestMaterial")

    def test_rename_no_longer_edits_removed_object(self, simple_doc: IDFDocument) -> None:
        construction = simple_doc["Construction"]["TestConstruction"]
        simple_doc["Construction"].remove(construction)
        simple_doc["Material"]["TestMaterial"].name = "Renamed"
        assert construction.outside_layer == "TestMaterial"

    def test_remove_clears_cst_node(self, idf_file: Path) -> None:
        doc = load_idf(str(idf_file), preserve_formatting=True)
        assert doc.cst is not None
        zone = doc["Zone"]["TestZone"]
        doc["Zone"].remove(zone)
        assert all(node.obj is not zone for node in doc.cst.nodes)
        assert "Zone,\n  TestZone," not in write_idf(doc)

    def test_remove_invalidates_schedule_cache(self, empty_doc: IDFDocument) -> None:
        sched = empty_doc.add("Schedule:Constant", "S1", {"hourly_value": 1.0})
        assert empty_doc.get_schedule("S1") is sched
        empty_doc["Schedule:Constant"].remove(sched)
        assert empty_doc.get_schedule("S1") is None

    def test_remove_object_of_another_collection_is_ignored(self, simple_doc: IDFDocument) -> None:
        material = simple_doc["Material"]["TestMaterial"]
        simple_doc["Zone"].remove(material)
        assert simple_doc["Material"]["TestMaterial"] is material
        assert simple_doc.get_referencing("TestMaterial")

    def test_remove_from_unpickled_document(self, simple_doc: IDFDocument) -> None:
        doc = pickle.loads(pickle.dumps(simple_doc))  # noqa: S301
        construction = doc["Construction"]["TestConstruction"]
        doc["Construction"].remove(construction)
        assert construction not in doc.get_referencing("TestMaterial")


class TestNotifyNameChangeEdgeCases:
    """Tests for notify_name_change edge cases."""

    def test_schedule_rename_invalidates_cache(self, empty_doc: IDFDocument) -> None:
        empty_doc.add("Schedule:Constant", "OldSched", {"hourly_value": 1.0})
        assert empty_doc.get_schedule("OldSched") is not None  # populate cache and verify present
        empty_doc.rename("Schedule:Constant", "OldSched", "NewSched")
        # After rename the old name must be gone and the new name must be found
        assert empty_doc.get_schedule("OldSched") is None
        assert empty_doc.get_schedule("NewSched") is not None

    def test_rename_when_old_key_not_in_by_name(self, empty_doc: IDFDocument) -> None:
        empty_doc.add("Zone", "TestZone")
        zone = empty_doc.getobject("Zone", "TestZone")
        assert zone is not None
        # Manually remove from by_name to simulate stale state
        del empty_doc._collections["Zone"].by_name["TESTZONE"]  # pyright: ignore[reportPrivateUsage]
        # Rename should not crash even if old key is missing
        zone.name = "NewName"
        assert empty_doc.getobject("Zone", "NewName") is zone

    def test_rename_to_empty_string(self) -> None:
        # A strict document refuses a blank Zone name (test_validation.TestRequiredName); a lax one stores it.
        doc = new_document(strict=False)
        doc.add("Zone", "TestZone")
        zone = doc.getobject("Zone", "TestZone")
        assert zone is not None
        zone.name = ""
        assert zone.name == ""
        assert "TESTZONE" not in doc._collections["Zone"].by_name  # pyright: ignore[reportPrivateUsage]

    def test_notify_name_change_obj_type_not_in_collections(self, empty_doc: IDFDocument) -> None:
        obj = IDFObject(obj_type="GhostType", name="Ghost")
        # Should not crash when the object type is not registered in any collection
        empty_doc.notify_name_change(obj, "OldName", "NewName")


class TestIndexObjectReferences:
    """Tests for _index_object_references fallback path."""

    def test_fallback_index_without_precomputed_ref_fields(self, empty_doc: IDFDocument) -> None:
        # Create an IDFObject without pre-computed ref_fields (no document set)
        obj = IDFObject(obj_type="Construction", name="C1", data={"outside_layer": "SomeMat"})
        # _ref_fields should be None for a raw IDFObject
        assert object.__getattribute__(obj, "_ref_fields") is None  # pyright: ignore[reportPrivateUsage]
        empty_doc._index_object_references(obj)  # pyright: ignore[reportPrivateUsage]
        refs = empty_doc.references.get_referencing("SomeMat")
        assert obj in refs

    def test_fallback_skips_non_reference_fields(self, empty_doc: IDFDocument) -> None:
        # ZoneAirContaminantBalance has both ref and non-ref fields.
        # The fallback loop should skip non-ref fields (734->733 branch).
        obj = IDFObject(
            obj_type="ZoneAirContaminantBalance",
            name="Test",
            data={
                "outdoor_carbon_dioxide_schedule_name": "MySched",
                "generic_contaminant_concentration": 0.5,
            },
        )
        assert object.__getattribute__(obj, "_ref_fields") is None  # pyright: ignore[reportPrivateUsage]
        empty_doc._index_object_references(obj)  # pyright: ignore[reportPrivateUsage]
        # Reference field should be registered
        refs = empty_doc.references.get_referencing("MySched")
        assert obj in refs


class TestGetReferencesAndSurfaces:
    """Tests for get_references and get_zone_surfaces."""

    def test_get_referencing(self, simple_doc: IDFDocument) -> None:
        # Call IDFDocument.get_referencing (not doc.references.get_referencing)
        refs = simple_doc.get_referencing("TestZone")
        assert len(refs) > 0

    def test_get_references(self, simple_doc: IDFDocument) -> None:
        wall = simple_doc.getobject("BuildingSurface:Detailed", "TestWall")
        assert wall is not None
        refs = simple_doc.get_references(wall)
        assert len(refs) > 0

    def test_get_zone_surfaces(self, simple_doc: IDFDocument) -> None:
        surfaces = simple_doc.get_zone_surfaces("TestZone")
        # simple_doc fixture defines exactly 2 surfaces for TestZone: TestWall and TestFloor
        assert len(surfaces) == 2
        names = [s.name for s in surfaces]
        assert "TestWall" in names
        assert "TestFloor" in names

    def test_get_zone_surfaces_keeps_a_surface_added_under_another_spelling(self) -> None:
        doc = new_document()
        doc.add("Zone", "Z")
        wall = IDFObject("BUILDINGSURFACE:DETAILED", "W", data={"surface_type": "Wall", "zone_name": "Z"})
        doc.addidfobject(wall)
        assert [s.name for s in doc.get_zone_surfaces("Z")] == ["W"]

    def test_get_zone_surfaces_excludes_non_surfaces(self) -> None:
        doc = new_document()
        doc.add("Zone", "Z")
        doc.add("Lights", "L", zone_or_zonelist_or_space_or_spacelist_name="Z", validate=False)
        doc.add("ZoneHVAC:EquipmentConnections", "", zone_name="Z", validate=False)
        assert doc.get_zone_surfaces("Z") == []

    def test_get_zone_surfaces_excludes_boundary_object_of_other_zone(self) -> None:
        doc = new_document()
        doc.add("Zone", "A")
        doc.add("Zone", "B")
        doc.add(
            "BuildingSurface:Detailed",
            "A_Wall",
            surface_type="Wall",
            construction_name="",
            zone_name="A",
            outside_boundary_condition="Zone",
            outside_boundary_condition_object="B",
            validate=False,
        )
        assert doc.get_zone_surfaces("B") == []
        assert [s.name for s in doc.get_zone_surfaces("A")] == ["A_Wall"]

    @pytest.mark.parametrize(
        "obj_type",
        [
            "BuildingSurface:Detailed",
            "Wall:Detailed",
            "Floor:Detailed",
            "RoofCeiling:Detailed",
            "Wall:Exterior",
            "Wall:Adiabatic",
            "Wall:Underground",
            "Wall:Interzone",
            "Roof",
            "Ceiling:Adiabatic",
            "Ceiling:Interzone",
            "Floor:GroundContact",
            "Floor:Adiabatic",
            "Floor:Interzone",
        ],
    )
    def test_get_zone_surfaces_includes_surface_type(self, obj_type: str) -> None:
        doc = new_document()
        doc.add("Zone", "Z")
        doc.add(obj_type, "S", zone_name="Z", validate=False)
        assert [(s.obj_type, s.name) for s in doc.get_zone_surfaces("Z")] == [(obj_type, "S")]

    @pytest.mark.parametrize("version", [(8, 9, 0), (24, 1, 0), LATEST_VERSION])
    def test_get_zone_surfaces_schema_sweep(self, version: tuple[int, int, int]) -> None:
        """Every object type that can name a zone is tried; only the surfaces come back.

        Guards against any regression that lets a non-surface referencer through, for every
        type the schema knows, not only the handful named in the other tests.
        """
        doc = new_document(version=version)
        schema = doc.schema
        assert schema is not None
        doc.add("Zone", "Z")
        surface_types = set(schema.get_types_providing_reference("SurfaceNames"))
        expected: set[tuple[str, str]] = set()
        added = 0
        for obj_type in schema.object_types:
            if obj_type == "Zone":
                continue
            for field_name in schema.get_field_names(obj_type):
                object_list = schema.get_field_object_list(obj_type, field_name)
                if not object_list or "ZoneNames" not in object_list:
                    continue
                name = f"Obj{added}"
                doc.add(obj_type, name if schema.has_name(obj_type) else "", {field_name: "Z"}, validate=False)
                added += 1
                if obj_type in surface_types and field_name == "zone_name":
                    expected.add((obj_type, name))
        # The sweep must actually exercise non-surface referencers, not just surfaces.
        assert added > len(expected) + 10
        assert expected, "no surface types found in schema"
        assert {(s.obj_type, s.name) for s in doc.get_zone_surfaces("Z")} == expected

    def test_get_zone_surfaces_from_parsed_idf(self, tmp_path: Path) -> None:
        """References registered by the parser, not by add(), go through the same filter."""
        idf = tmp_path / "zone.idf"
        idf.write_text(
            "Version, 24.1;\n"
            "Zone, Z;\n"
            "Zone, Other;\n"
            "Wall:Exterior, W, , Z, 0, 90, 0, 0, 0, 3, 3;\n"
            "BuildingSurface:Detailed, Partition, Wall, , Other, , Zone, Z, NoSun, NoWind, , 4,"
            " 0,0,3, 0,0,0, 3,0,0, 3,0,3;\n"
            "Lights, L, Z, , EquipmentLevel, 100;\n"
        )
        doc = load_idf(idf)
        assert [(s.obj_type, s.name) for s in doc.get_zone_surfaces("Z")] == [("Wall:Exterior", "W")]
        assert [s.name for s in doc.get_zone_surfaces("Other")] == ["Partition"]

    def test_get_zone_surfaces_follows_rename(self) -> None:
        doc = new_document()
        zone = doc.add("Zone", "Old")
        doc.add("Wall:Exterior", "W", zone_name="Old", validate=False)
        zone.name = "New"
        assert [s.name for s in doc.get_zone_surfaces("New")] == ["W"]
        assert doc.get_zone_surfaces("Old") == []

    def test_get_zone_surfaces_is_case_insensitive(self) -> None:
        doc = new_document()
        doc.add("Zone", "Office")
        doc.add("Wall:Exterior", "W", zone_name="Office", validate=False)
        assert [s.name for s in doc.get_zone_surfaces("OFFICE")] == ["W"]


class TestDocumentDescribeUnknownType:
    """Test describe() with unknown type (raises UnknownObjectTypeError)."""

    def test_describe_unknown_type_raises(self, empty_doc: IDFDocument) -> None:
        from idfkit.exceptions import UnknownObjectTypeError

        with pytest.raises(UnknownObjectTypeError):
            empty_doc.describe("TotallyFakeTypeXYZ")


class TestDocumentFindExistingCollectionTypeCaseInsensitive:
    """Test _find_existing_collection_type via case-insensitive loop."""

    def test_case_insensitive_match(self, empty_doc: IDFDocument) -> None:
        empty_doc.add("Zone", "Z1", validate=False)
        # 'zone' doesn't match directly but matches via the case-insensitive loop
        result = empty_doc._find_existing_collection_type("zone")  # pyright: ignore[reportPrivateUsage]
        assert result == "Zone"


class TestDocumentAddNoSchemaValidateTrue:
    """Test add() with no schema and validate=True (skips validation)."""

    def test_add_no_schema_validate_true(self) -> None:
        doc = IDFDocument(version=(24, 1, 0))  # no schema
        # With no schema, validation is skipped even when validate=True
        obj = doc.add("Zone", "TestZone", validate=True)
        assert obj.name == "TestZone"


class TestBuildFieldOrderExtensibleEarlyBreak:
    """Test extensible loop path where first group is not in field_data."""

    def test_extensible_no_data_fields_early_break(self) -> None:
        from idfkit.schema import ParsingCache

        result = IDFDocument._build_field_order_for_add(  # pyright: ignore[reportPrivateUsage]
            ["name", "x_origin"],
            {},  # empty - first group not in data, loop breaks immediately
            ParsingCache(
                obj_schema={},
                has_name=True,
                field_names=("x_origin",),
                all_field_names=("name", "x_origin"),
                field_types={},
                ref_fields=frozenset(),
                extensible=True,
                ext_size=1,
                ext_field_names=("vertex_x", "vertex_y"),
                ext_wrapper_key=None,
                ext_inner_props={},
            ),
        )
        assert result == ["name", "x_origin"]

    def test_field_order_returns_base_only(self) -> None:
        """After Phase 2, ``_build_field_order_for_add`` returns just the base.

        Extensible fields are tracked through the canonical wrapper
        (``obj.data[wrapper_key]``) and expanded by the writer at output
        time, so they no longer need to appear in ``field_order``.
        """
        from idfkit.schema import ParsingCache

        result = IDFDocument._build_field_order_for_add(  # pyright: ignore[reportPrivateUsage]
            ["name", "vertex_x"],
            {"vertex_x": 0.0, "vertex_y": 1.0},
            ParsingCache(
                obj_schema={},
                has_name=True,
                field_names=("vertex_x",),
                all_field_names=("name", "vertex_x"),
                field_types={},
                ref_fields=frozenset(),
                extensible=True,
                ext_size=2,
                ext_field_names=("vertex_x", "vertex_y"),
                ext_wrapper_key="data",
                ext_inner_props={},
            ),
        )
        assert result == ["name", "vertex_x"]


class TestRemoveCSTNoMatch:
    """Test CST removal when added object not in CST nodes."""

    def test_remove_programmatic_obj_with_cst(self, idf_file: Path) -> None:
        doc = load_idf(str(idf_file), preserve_formatting=True)
        assert doc.cst is not None
        # Add a new object programmatically — it won't be in CST nodes
        new_zone = doc.add("Zone", "ProgrammaticZone", validate=False)
        assert not any(n.obj is new_zone for n in doc.cst.nodes)
        # Removing it should traverse the CST loop without finding a match
        nodes_before = len(doc.cst.nodes)
        doc.removeidfobject(new_zone)
        assert len(doc.cst.nodes) == nodes_before  # no new node added/removed


class TestNotifyReferenceChangeNonString:
    """Test notify_reference_change when old/new values are not strings."""

    def test_non_string_old_value(self, empty_doc: IDFDocument) -> None:
        zone = empty_doc.add("Zone", "Z1", validate=False)
        # old_value is not a string -> old_str becomes None, call must not raise
        empty_doc.notify_reference_change(zone, "some_field", 42, "NewName")
        # Document state is unchanged: the zone is still present under its original name
        assert empty_doc.getobject("Zone", "Z1") is zone

    def test_non_string_new_value(self, empty_doc: IDFDocument) -> None:
        zone = empty_doc.add("Zone", "Z1", validate=False)
        # new_value is not a string -> new_str becomes None, call must not raise
        empty_doc.notify_reference_change(zone, "some_field", "OldName", 99)
        # Document state is unchanged: the zone is still present under its original name
        assert empty_doc.getobject("Zone", "Z1") is zone


class TestIndexObjectReferencesFallbackEmpty:
    """Test _index_object_references fallback with empty/None reference values."""

    def test_fallback_with_empty_reference_value(self, empty_doc: IDFDocument) -> None:
        obj = IDFObject(obj_type="Construction", name="C2", data={"outside_layer": ""})
        empty_doc._index_object_references(obj)  # pyright: ignore[reportPrivateUsage]
        refs = empty_doc.references.get_referencing("")
        assert obj not in refs

    def test_fallback_with_missing_reference_field(self, empty_doc: IDFDocument) -> None:
        obj = IDFObject(obj_type="Construction", name="C3", data={})
        empty_doc._index_object_references(obj)  # pyright: ignore[reportPrivateUsage]


class TestSchedulesDictEdgeCases:
    """Test _build_schedules_dict with empty-named schedules."""

    def test_schedule_with_empty_name_skipped(self, empty_doc: IDFDocument) -> None:
        # Add a schedule with empty name directly into the collection
        empty_sched = IDFObject(obj_type="Schedule:Constant", name="", data={"hourly_value": 1.0})
        empty_doc.addidfobject(empty_sched)
        sd = empty_doc.schedules_dict
        assert "" not in sd


class TestObjectsByTypeEdgeCases:
    """Test objects_by_type with empty collections."""

    def test_empty_collection_not_yielded(self, empty_doc: IDFDocument) -> None:
        _ = empty_doc["Zone"]  # a read, which no longer creates a collection
        pairs = list(empty_doc.objects_by_type())
        types = [t for t, _ in pairs]
        assert "Zone" not in types


class TestStrWithEmptyCollections:
    """Test __str__ skips empty collections."""

    def test_str_skips_empty_collections(self, empty_doc: IDFDocument) -> None:
        empty_doc.add("Zone", "Z1", validate=False)
        _ = empty_doc["Material"]  # creates empty Material collection
        s = str(empty_doc)
        assert "Zone" in s
        assert "Material" not in s

    def test_str_alphabetical_order(self, simple_doc: IDFDocument) -> None:
        s = str(simple_doc)
        # Types appear in sorted order
        assert s.index("Material") < s.index("Zone")


class TestAddUnknownObjectType:
    """Test add() raises when object type is unknown in schema."""

    def test_add_unknown_type_raises(self, empty_doc: IDFDocument) -> None:
        from idfkit.exceptions import UnknownObjectTypeError

        with pytest.raises(UnknownObjectTypeError):
            empty_doc.add("TotallyFakeType12345", "test")


class TestComputeRefFieldsFallback:
    """Test _compute_ref_fields when parsing cache is None (type not in schema)."""

    def test_fallback_when_no_parsing_cache(self) -> None:
        from idfkit.schema import EpJSONSchema

        # Schema with no properties -> get_parsing_cache returns None for any type
        schema = EpJSONSchema((24, 1, 0), {"properties": {}})
        result = IDFDocument._compute_ref_fields(schema, "Zone")  # pyright: ignore[reportPrivateUsage]
        assert result == frozenset()


class TestNotifyNameChangeStaledReferenceSkipped:
    """Test notify_name_change when referencing object's field value doesn't match."""

    def test_stale_reference_in_graph_skipped(self, empty_doc: IDFDocument) -> None:
        empty_doc.add("Zone", "Zone1")
        w1 = empty_doc.add(
            "BuildingSurface:Detailed",
            "W1",
            {
                "surface_type": "Wall",
                "construction_name": "",
                "zone_name": "Zone1",
                "outside_boundary_condition": "Outdoors",
            },
            validate=False,
        )
        # Register a stale reference so w1 shows as referencing Zone1 via a field
        # that doesn't actually have Zone1 as its value
        empty_doc.references.register(w1, "nonexistent_field", "Zone1")
        zone = empty_doc.getobject("Zone", "Zone1")
        assert zone is not None
        # Calling notify_name_change: w1.data.get('nonexistent_field') is None
        # so isinstance(None, str) is False -> line 690->688 branch
        empty_doc.notify_name_change(zone, "Zone1", "Zone2")
        # Should not crash


class _SlottedDocument(IDFDocument[bool]):
    """A subclass that adds a slot of its own, for the copy tests."""

    __slots__ = ("extra",)

    extra: str


class TestIDFDocumentPickleAndDeepcopy:
    """Regression tests for #217: documents and objects must survive pickle and deepcopy."""

    @staticmethod
    def _roundtrip(doc: AnyIDFDocument) -> AnyIDFDocument:
        return pickle.loads(pickle.dumps(doc))  # noqa: S301

    def test_pickle_roundtrip(self, simple_doc: IDFDocument) -> None:
        restored = self._roundtrip(simple_doc)
        assert restored is not simple_doc
        assert len(restored) == len(simple_doc)
        assert restored.version == simple_doc.version
        assert restored.strict == simple_doc.strict
        zone = restored["Zone"]["TestZone"]
        assert zone._document is restored  # pyright: ignore[reportPrivateUsage]
        assert restored.references.get_referencing("TestMaterial")

    def test_pickle_shares_schema_and_stays_small(self, simple_doc: IDFDocument) -> None:
        payload = pickle.dumps(simple_doc)
        # The schema travels by version, not by content (~4 MB).
        assert len(payload) < 200_000
        restored = pickle.loads(payload)  # noqa: S301
        assert restored.schema is simple_doc.schema

    def test_pickle_object(self, simple_doc: IDFDocument) -> None:
        zone = simple_doc["Zone"]["TestZone"]
        restored = pickle.loads(pickle.dumps(zone))  # noqa: S301
        assert restored.name == "TestZone"
        assert restored.obj_type == "Zone"
        assert restored._document is not None  # pyright: ignore[reportPrivateUsage]
        assert restored._document.schema is simple_doc.schema  # pyright: ignore[reportPrivateUsage]

    def test_deepcopy_roundtrip(self, simple_doc: IDFDocument) -> None:
        copied = copy.deepcopy(simple_doc)
        assert copied is not simple_doc
        assert len(copied) == len(simple_doc)
        assert copied.schema is simple_doc.schema
        copied.add("Zone", "NewZone")
        assert len(copied["Zone"]) == 2
        assert len(simple_doc["Zone"]) == 1
        assert copied["Zone"]["NewZone"]._document is copied  # pyright: ignore[reportPrivateUsage]

    def test_deepcopy_object(self, simple_doc: IDFDocument) -> None:
        zone = simple_doc["Zone"]["TestZone"]
        copied = copy.deepcopy(zone)
        assert copied is not zone
        assert copied.name == zone.name

    def test_unmanaged_schema_pickles_by_content(self) -> None:
        from idfkit.schema import EpJSONSchema, get_schema

        managed = get_schema((24, 1, 0))
        custom = EpJSONSchema((24, 1, 0), managed._raw)  # pyright: ignore[reportPrivateUsage]
        custom.get_parsing_cache("Zone")  # populate the MappingProxyType-bearing cache
        restored = pickle.loads(pickle.dumps(custom))  # noqa: S301
        assert restored is not managed
        assert restored.version == (24, 1, 0)
        assert "Zone" in restored
        assert restored.get_parsing_cache("Zone") is not None

    @pytest.mark.parametrize("copier", ["pickle", "deepcopy", "copy"])
    def test_preserved_formatting_survives(self, idf_file: Path, copier: str) -> None:
        doc = load_idf(str(idf_file), preserve_formatting=True)
        obj = next(iter(doc.all_objects))
        original_span = doc.region_of(obj)
        assert original_span is not None
        assert doc.cst is not None

        copiers: dict[str, Callable[[AnyIDFDocument], AnyIDFDocument]] = {
            "pickle": self._roundtrip,
            "deepcopy": copy.deepcopy,
            "copy": lambda d: d.copy(),
        }
        copied = copiers[copier](doc)
        assert copied.cst is not None
        assert copied.cst is not doc.cst
        assert copied.raw_text == doc.raw_text
        copied_obj = copied[obj.obj_type][obj.name] if obj.name else next(iter(copied.all_objects))
        assert copied_obj is not obj
        # The index was built before the copy. Pickle and deepcopy bring it back keyed by the copies;
        # copy() re-anchors the tree at the twins, so the copy builds its own.
        assert copied.region_of(copied_obj) == original_span
        assert copied.render_object(copied_obj) == doc.render_object(obj)
        # A copy writes the same bytes the original would.
        assert write_idf(copied) == write_idf(doc)

    def test_copy_of_preserving_document_is_independent(self, idf_file: Path) -> None:
        doc = load_idf(str(idf_file), preserve_formatting=True)
        before = write_idf(doc)
        copied = doc.copy()
        zone = copied["Zone"]["TestZone"]
        zone.multiplier = 2
        copied.add("Zone", "Added")
        # The original is untouched, bytes included.
        assert write_idf(doc) == before
        # The copy reformats only what changed and appends what is new; the untouched object keeps
        # its verbatim text.
        out = write_idf(copied)
        assert out != before
        assert "Added" in out
        material = copied["Material"]["TestMaterial"]
        assert copied.render_object(material) == doc.render_object(doc["Material"]["TestMaterial"])

    @pytest.mark.parametrize("copier", ["pickle", "deepcopy"])
    def test_subclass_with_its_own_slots(self, simple_doc: IDFDocument, copier: str) -> None:
        # ``__slots__`` on an instance names only the most-derived declaration; a copy that
        # enumerated it would drop every base slot and come back without its collections.
        sub = _SlottedDocument(version=simple_doc.version, schema=simple_doc.schema)
        sub.extra = "kept"
        sub.add("Zone", "Z")
        copied = self._roundtrip(sub) if copier == "pickle" else copy.deepcopy(sub)
        assert isinstance(copied, _SlottedDocument)
        assert copied.extra == "kept"
        assert len(copied["Zone"]) == 1
        assert copied["Zone"]["Z"]._document is copied  # pyright: ignore[reportPrivateUsage]

    def test_unpickles_in_a_fresh_process(self, simple_doc: IDFDocument) -> None:
        # The case the feature exists for: a worker that has never loaded a schema resolves the
        # pickled version through its own schema manager.
        script = (
            "import pickle, sys\n"
            "doc = pickle.load(sys.stdin.buffer)\n"
            "print(len(doc), doc.schema.version, doc['Zone']['TestZone']._document is doc)\n"
        )
        result = subprocess.run(  # noqa: S603
            [sys.executable, "-c", script], input=pickle.dumps(simple_doc), capture_output=True, check=True
        )
        assert result.stdout.decode().strip() == f"{len(simple_doc)} {simple_doc.version} True"


# ---------------------------------------------------------------------------
# Names on types without a Name field
# ---------------------------------------------------------------------------

# (type, first field, value): Output:Meter's first field is required, Output:SQLite's is optional.
_NAMELESS_CASES = [
    ("Output:Meter", "key_name", "Electricity:Facility"),
    ("Output:SQLite", "option_type", "SimpleAndTabular"),
]


class TestNameOnNamelessType:
    """A name given to a type with no Name field would be dropped on write; it is refused."""

    @pytest.mark.parametrize(("obj_type", "first_field", "value"), _NAMELESS_CASES)
    @pytest.mark.parametrize("validate", [True, False])
    def test_add_refuses_a_name(self, obj_type: str, first_field: str, value: str, validate: bool) -> None:
        doc = new_document()
        with pytest.raises(InvalidFieldError, match=f'{first_field}="{value}"') as excinfo:
            doc.add(obj_type, value, validate=validate)
        assert f"{obj_type} has no Name field" in str(excinfo.value)
        assert obj_type not in doc

    @pytest.mark.parametrize(("obj_type", "first_field", "value"), _NAMELESS_CASES)
    def test_add_with_the_first_field_writes_it(self, obj_type: str, first_field: str, value: str) -> None:
        doc = new_document()
        obj = doc.add(obj_type, fields={first_field: value})
        assert obj.name == ""
        assert obj.data[first_field] == value
        assert value in write_idf(doc)

    @pytest.mark.parametrize(("obj_type", "first_field", "value"), _NAMELESS_CASES)
    def test_add_accepts_an_empty_name(self, obj_type: str, first_field: str, value: str) -> None:
        doc = new_document()
        obj = doc.add(obj_type, "", fields={first_field: value})
        assert obj.name == ""
        doc.removeidfobject(obj)
        obj = doc.add(obj_type, None, fields={first_field: value})  # type: ignore[arg-type]
        assert obj.name is None or obj.name == ""

    @pytest.mark.parametrize(("obj_type", "first_field", "value"), _NAMELESS_CASES)
    @pytest.mark.parametrize("attr", ["name", "Name"])
    def test_name_assignment_is_refused(self, obj_type: str, first_field: str, value: str, attr: str) -> None:
        doc = new_document()
        obj = doc.add(obj_type, fields={first_field: value})
        with pytest.raises(InvalidFieldError, match=f'{first_field}="Other"'):
            setattr(obj, attr, "Other")
        assert obj.name == ""
        obj.name = ""  # clearing a name that is already empty is not a change

    def test_eppy_paths_refuse_a_name(self) -> None:
        doc = new_document()
        with pytest.raises(InvalidFieldError):
            doc.newidfobject("Output:Meter", Name="Electricity:Facility")
        meter = doc.newidfobject("Output:Meter", key_name="Electricity:Facility")
        with pytest.raises(InvalidFieldError):
            doc.copyidfobject(meter, new_name="Gas:Facility")
        detached = meter.copy()
        object.__setattr__(detached, "_name", "Gas:Facility")
        with pytest.raises(InvalidFieldError):
            doc.addidfobject(detached)
        assert len(doc["Output:Meter"]) == 1

    def test_loading_nameless_objects_still_works(self, tmp_path: Path) -> None:
        idf = tmp_path / "m.idf"
        idf.write_text(
            "Version, 24.1;\nOutput:Meter, Electricity:Facility, Hourly;\nOutput:SQLite, SimpleAndTabular;\n"
            "Timestep, 4;\n"
        )
        doc = load_idf(str(idf))
        meter = doc["Output:Meter"].first()
        assert meter is not None
        assert meter.name == ""
        assert meter.key_name == "Electricity:Facility"
        sqlite = doc["Output:SQLite"].first()
        assert sqlite is not None
        assert sqlite.option_type == "SimpleAndTabular"
