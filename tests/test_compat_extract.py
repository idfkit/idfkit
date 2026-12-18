"""Unit tests for idfkit.compat._extract (AST extraction)."""

from __future__ import annotations

from idfkit.compat._extract import (
    _eppy_alias_key,  # pyright: ignore[reportPrivateUsage]
    extract_literals,
)
from idfkit.compat._models import LiteralKind


class TestExtractAddCalls:
    """Tests for extracting .add() call patterns."""

    def test_add_simple(self) -> None:
        source = 'doc.add("Zone", "MyZone")\n'
        literals = extract_literals(source)
        obj_types = [lit for lit in literals if lit.kind == LiteralKind.OBJECT_TYPE]
        assert len(obj_types) == 1
        assert obj_types[0].value == "Zone"
        assert obj_types[0].line == 1

    def test_add_with_kwargs(self) -> None:
        source = 'doc.add("Material", "Mat1", roughness="MediumSmooth", thickness=0.1)\n'
        literals = extract_literals(source)
        obj_types = [lit for lit in literals if lit.kind == LiteralKind.OBJECT_TYPE]
        choices = [lit for lit in literals if lit.kind == LiteralKind.CHOICE_VALUE]

        assert len(obj_types) == 1
        assert obj_types[0].value == "Material"

        assert len(choices) == 1
        assert choices[0].value == "MediumSmooth"
        assert choices[0].obj_type == "Material"
        assert choices[0].field_name == "roughness"

    def test_add_with_dict_arg(self) -> None:
        source = 'doc.add("Material", "Mat1", {"roughness": "Smooth", "thickness": 0.1})\n'
        literals = extract_literals(source)
        choices = [lit for lit in literals if lit.kind == LiteralKind.CHOICE_VALUE]

        assert len(choices) == 1
        assert choices[0].value == "Smooth"
        assert choices[0].obj_type == "Material"
        assert choices[0].field_name == "roughness"

    def test_add_with_dict_no_name(self) -> None:
        source = 'doc.add("SimulationControl", {"run_simulation_for_sizing_periods": "Yes"})\n'
        literals = extract_literals(source)
        choices = [lit for lit in literals if lit.kind == LiteralKind.CHOICE_VALUE]

        assert len(choices) == 1
        assert choices[0].value == "Yes"
        assert choices[0].obj_type == "SimulationControl"
        assert choices[0].field_name == "run_simulation_for_sizing_periods"

    def test_add_no_string_arg(self) -> None:
        source = "my_set.add(42)\n"
        literals = extract_literals(source)
        assert len(literals) == 0

    def test_add_dynamic_string_ignored(self) -> None:
        source = 'obj_type = "Zone"\ndoc.add(obj_type)\n'
        literals = extract_literals(source)
        # Only constant strings should be extracted
        obj_types = [lit for lit in literals if lit.kind == LiteralKind.OBJECT_TYPE]
        assert len(obj_types) == 0

    def test_multiple_add_calls(self) -> None:
        source = """
doc.add("Zone", "Zone1")
doc.add("Material", "Mat1", roughness="Smooth")
doc.add("Construction", "Con1", outside_layer="Mat1")
"""
        literals = extract_literals(source)
        obj_types = [lit for lit in literals if lit.kind == LiteralKind.OBJECT_TYPE]
        assert len(obj_types) == 3
        assert {lit.value for lit in obj_types} == {"Zone", "Material", "Construction"}

    def test_add_preserves_line_numbers(self) -> None:
        source = """# Line 1
# Line 2
doc.add("Zone", "Z1")
# Line 4
doc.add("Material", "M1")
"""
        literals = extract_literals(source)
        obj_types = [lit for lit in literals if lit.kind == LiteralKind.OBJECT_TYPE]
        assert obj_types[0].line == 3
        assert obj_types[1].line == 5

    def test_add_with_colon_object_type(self) -> None:
        source = 'doc.add("BuildingSurface:Detailed", "Wall1")\n'
        literals = extract_literals(source)
        obj_types = [lit for lit in literals if lit.kind == LiteralKind.OBJECT_TYPE]
        assert len(obj_types) == 1
        assert obj_types[0].value == "BuildingSurface:Detailed"


class TestExtractSubscripts:
    """Tests for extracting subscript access patterns."""

    def test_subscript_with_idfkit_import(self) -> None:
        source = """from idfkit import load_idf
zones = doc["Zone"]
"""
        literals = extract_literals(source)
        obj_types = [lit for lit in literals if lit.kind == LiteralKind.OBJECT_TYPE]
        assert len(obj_types) == 1
        assert obj_types[0].value == "Zone"

    def test_subscript_without_idfkit_import(self) -> None:
        source = 'zones = doc["Zone"]\n'
        literals = extract_literals(source)
        # No idfkit import, so subscripts should not be extracted
        assert len(literals) == 0

    def test_subscript_with_import_idfkit(self) -> None:
        source = """import idfkit
zones = model["Zone"]
"""
        literals = extract_literals(source)
        obj_types = [lit for lit in literals if lit.kind == LiteralKind.OBJECT_TYPE]
        assert len(obj_types) == 1
        assert obj_types[0].value == "Zone"

    def test_subscript_integer_ignored(self) -> None:
        source = """from idfkit import load_idf
x = items[0]
"""
        literals = extract_literals(source)
        assert len(literals) == 0


class TestExtractMixed:
    """Tests for mixed patterns."""

    def test_add_and_subscript(self) -> None:
        source = """from idfkit import new_document
doc = new_document()
doc.add("Zone", "Office")
zones = doc["Zone"]
"""
        literals = extract_literals(source)
        obj_types = [lit for lit in literals if lit.kind == LiteralKind.OBJECT_TYPE]
        # Two references to "Zone": one from .add(), one from subscript
        assert len(obj_types) == 2
        values = [lit.value for lit in obj_types]
        assert values.count("Zone") == 2

    def test_fstring_ignored(self) -> None:
        source = """from idfkit import new_document
name = "Zone"
doc.add(f"My{name}", "Z1")
"""
        literals = extract_literals(source)
        obj_types = [lit for lit in literals if lit.kind == LiteralKind.OBJECT_TYPE]
        assert len(obj_types) == 0

    def test_empty_file(self) -> None:
        assert extract_literals("") == []

    def test_no_relevant_code(self) -> None:
        source = 'x = 1\ny = "hello"\nprint(x + y)\n'
        assert extract_literals(source) == []


# ---------------------------------------------------------------------------
# Additional edge-case tests for uncovered branches
# ---------------------------------------------------------------------------


class TestExtractImportDetection:
    """Tests for _has_idfkit_import edge cases."""

    def test_import_idfkit_submodule(self) -> None:
        """``import idfkit.schema`` counts as an idfkit import."""
        source = """import idfkit.schema
zones = model["Zone"]
"""
        literals = extract_literals(source)
        obj_types = [lit for lit in literals if lit.kind == LiteralKind.OBJECT_TYPE]
        assert len(obj_types) == 1
        assert obj_types[0].value == "Zone"

    def test_from_idfkit_submodule_import(self) -> None:
        """``from idfkit.schema import get_schema`` counts as an idfkit import."""
        source = """from idfkit.schema import get_schema
zones = model["Zone"]
"""
        literals = extract_literals(source)
        obj_types = [lit for lit in literals if lit.kind == LiteralKind.OBJECT_TYPE]
        assert len(obj_types) == 1
        assert obj_types[0].value == "Zone"

    def test_non_idfkit_import_not_detected(self) -> None:
        """A regular ``import os`` does not count as an idfkit import."""
        source = """import os
import pathlib
zones = model["Zone"]
"""
        literals = extract_literals(source)
        # No idfkit import, so subscripts should not be extracted
        assert len(literals) == 0

    def test_multiple_imports_only_non_idfkit(self) -> None:
        """Multiple import aliases that are all non-idfkit do not trigger detection."""
        source = """import os, sys
zones = model["Zone"]
"""
        literals = extract_literals(source)
        assert len(literals) == 0


class TestExtractEndCol:
    """Tests for the _end_col fallback paths."""

    def test_end_col_fallback_for_constant(self) -> None:
        """_end_col returns a reasonable value for a Constant node."""
        import ast

        from idfkit.compat._extract import _end_col  # pyright: ignore[reportPrivateUsage]

        node = ast.parse('"hello"', mode="eval").body
        assert isinstance(node, ast.Constant)
        # In modern Python end_col_offset is always set, but we can test the fallback by
        # temporarily clearing it.
        node.end_col_offset = None  # type: ignore[assignment]
        result = _end_col(node)
        # Fallback: col_offset + len("hello") + 2 = 0 + 5 + 2 = 7
        assert isinstance(node.value, str)
        assert result == node.col_offset + len(node.value) + 2

    def test_end_col_non_string_constant_fallback(self) -> None:
        """_end_col returns col_offset for a non-string Constant with no end_col_offset."""
        import ast

        from idfkit.compat._extract import _end_col  # pyright: ignore[reportPrivateUsage]

        node = ast.parse("42", mode="eval").body
        assert isinstance(node, ast.Constant)
        node.end_col_offset = None  # type: ignore[assignment]
        result = _end_col(node)
        assert result == node.col_offset


class TestExtractAddEdgeCases:
    """Edge cases for _handle_add_call."""

    def test_add_call_with_no_args(self) -> None:
        """doc.add() with no arguments produces no literals."""
        source = "doc.add()\n"
        literals = extract_literals(source)
        assert len(literals) == 0


class TestExtractGetCollection:
    """Tests for extracting ``get_collection("ObjectType")`` literals."""

    IMPORT = "from idfkit import IDFDocument\n"

    def test_positional_literal(self) -> None:
        literals = extract_literals(self.IMPORT + 'zones = doc.get_collection("Zone")\n')
        assert len(literals) == 1
        lit = literals[0]
        assert lit.kind == LiteralKind.OBJECT_TYPE
        assert lit.value == "Zone"
        assert lit.call == "get_collection"
        assert lit.receiver == "doc"
        assert (lit.line, lit.col, lit.end_col) == (2, 27, 33)

    def test_keyword_literal(self) -> None:
        literals = extract_literals(self.IMPORT + 'zones = state.model.get_collection(obj_type="Zone")\n')
        assert [(lit.value, lit.receiver) for lit in literals] == [("Zone", "state.model")]

    def test_receiver_keeps_source_text(self) -> None:
        literals = extract_literals(self.IMPORT + 'docs["a"].get_collection("Zone")\n')
        assert [lit.receiver for lit in literals if lit.call == "get_collection"] == ['docs["a"]']

    def test_requires_idfkit_import(self) -> None:
        """pymongo and others have a ``get_collection`` too, so a file must import idfkit."""
        assert extract_literals('db.get_collection("users")\n') == []

    def test_type_checking_import_counts(self) -> None:
        source = (
            "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from idfkit import IDFDocument\n"
            'def f(doc):\n    return doc.get_collection("Zone")\n'
        )
        assert [lit.value for lit in extract_literals(source)] == ["Zone"]

    def test_dynamic_argument_ignored(self) -> None:
        source = self.IMPORT + 'for t in ("Zone", "Space"):\n    doc.get_collection(t)\ndoc.get_collection(f"{t}")\n'
        assert extract_literals(source) == []

    def test_no_argument_ignored(self) -> None:
        assert extract_literals(self.IMPORT + "doc.get_collection()\n") == []

    def test_add_literal_records_call(self) -> None:
        literals = extract_literals('doc.add("Zone", "Z")\n')
        assert literals[0].call == "add"
        assert literals[0].receiver == "doc"


_IDFKIT_IMPORT = "from idfkit import load_idf\ndoc = load_idf('m.idf')\n"


class TestExtractEppyCallEdgeCases:
    def test_type_reader_takes_the_obj_type_keyword(self) -> None:
        (literal,) = extract_literals(_IDFKIT_IMPORT + 'doc.getobject(obj_type="Zone", name="A")\n')
        assert (literal.value, literal.kind, literal.call) == ("Zone", LiteralKind.OBJECT_TYPE, "getobject")

    def test_type_reader_with_a_variable_type_is_skipped(self) -> None:
        assert extract_literals(_IDFKIT_IMPORT + "kind = 'Zone'\ndoc.getobject(kind, 'A')\n") == []

    def test_newidfobject_without_a_literal_type_is_skipped(self) -> None:
        source = _IDFKIT_IMPORT + "kind = 'Zone'\ndoc.newidfobject()\ndoc.newidfobject(kind, Name='A')\n"
        assert extract_literals(source) == []

    def test_a_field_the_type_has_is_not_an_eppy_alias(self) -> None:
        assert _eppy_alias_key("name", "Zone", (24, 1, 0)) is None
