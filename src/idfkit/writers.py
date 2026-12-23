"""
Writers for IDF and epJSON formats.

Provides serialization of IDFDocument to both formats. Each format has two entry points:
``write_*`` serializes to a string and never touches the disk, and ``save_*`` serializes and
writes the result to a path.

The [write_idf][idfkit.writers.write_idf] and [save_idf][idfkit.writers.save_idf] functions
accept an *output_type* parameter that mirrors eppy's ``idf.outputtype`` options:

- ``"standard"`` (default): field comments included (``!- Field Name``).
- ``"nocomment"``: no field comments, one field per line.
- ``"compressed"``: entire object on a single line (minimal whitespace).
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import warnings
from dataclasses import dataclass
from os import PathLike
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal, cast

from ._caller import first_caller_outside_idfkit
from ._finite import non_finite_fields, non_finite_message
from ._idf_encoding import ENGINE_ENCODING, is_utf8, misread_bom, source_encoding, source_newline
from .exceptions import DuplicateObjectError, FormattingLossWarning
from .objects import is_blank_slot

__all__ = [
    "DEFAULT_COMMENT_COLUMN",
    "DEFAULT_INDENT",
    "EpJSONWriter",
    "FieldComments",
    "IDFWriter",
    "Ordering",
    "OutputType",
    "convert_epjson_to_idf",
    "convert_idf_to_epjson",
    "save_epjson",
    "save_idf",
    "write_epjson",
    "write_idf",
]

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from .cst import CSTNode
    from .document import AnyIDFDocument
    from .objects import IDFObject
    from .schema import ChoiceSpellings, ParsingCache

OutputType = Literal["standard", "nocomment", "compressed"]

#: How the writer orders objects.
#:
#: An enumeration rather than a boolean, because three behaviours exist today across the two
#: languages and two formats and a flag cannot express three things: this library's IDF writer
#: sorts by type name with Version pinned first, its epJSON writer keeps collection order with
#: Version first, and the other language keeps insertion order in both formats. A `sorted`/`source`
#: pair names what each of those is, and leaves room for the third to be named if it ever needs to
#: be reached from here.
#:
#: `"sorted"` is the default for this library's IDF writer and does not move (FR-017).
Ordering = Literal["sorted", "source"]

#: What to do about a field the author deliberately left without a comment.
#:
#: Only meaningful on the preserving path, which is the only path that knows what the author wrote.
#: ``"preserve"`` leaves a bare field bare, because absence is as much a thing the author wrote as
#: the words are. ``"generate"`` labels it, for a caller who wants the file annotated.
#:
#: Neither setting touches the author's own comment lines. A comment between two objects is carried
#: by the text between them, and a comment on its own line inside an object is emitted with the
#: field below it, so asking for labels adds them and never costs a line.
FieldComments = Literal["preserve", "generate"]

#: The two-space indent this writer has always used. The other language uses four.
DEFAULT_INDENT = 2

#: The column field comments are padded to. The same 30 in both languages, and the one default of
#: the six that already agrees.
DEFAULT_COMMENT_COLUMN = 30


def _field_label(field_name: str) -> str:
    """The ``!-`` comment label the writer generates for a field: ``x_origin`` -> ``X Origin``."""
    return field_name.replace("_", " ").title()


#: Object types the EnergyPlus preprocessors read field by field from the IDF text. ExpandObjects
#: stops with "The number of fields in the IDD do not match the number of fields assumed" on an
#: HVACTemplate object shorter than its ``\min-fields``; EnergyPlus itself fills a short object
#: with defaults, so other types keep the writer's trimming.
_PADDED_TYPE_PREFIXES: Final = ("HVACTEMPLATE:", "GROUNDHEATTRANSFER:")


def _min_fixed_fields(obj_type: str, pc: ParsingCache | None) -> int:
    """The number of positional values an IDF object of *obj_type* must carry, name included.

    The schema's ``min_fields`` (the IDD's ``\\min-fields``) for a type a preprocessor reads, capped
    at the type's fixed fields, and 0 for every other type.
    """
    if pc is None or not obj_type.upper().startswith(_PADDED_TYPE_PREFIXES):
        return 0
    min_fields = pc.obj_schema.get("min_fields")
    if not isinstance(min_fields, (int, float)):
        return 0
    return min(int(min_fields), len(pc.all_field_names))


def _resolve_version_identifier(doc: AnyIDFDocument[bool]) -> str:
    """Read version_identifier from the Version object, falling back to doc.version."""
    version_coll = doc.collections.get("Version")
    if version_coll:
        obj = version_coll.first()
        if obj is not None:
            vi = obj.data.get("version_identifier")
            if isinstance(vi, str) and vi.strip():
                return vi.strip()
    v = doc.version
    return f"{v[0]}.{v[1]}"


_EPJSON_SUFFIXES: Final = frozenset({".epjson", ".json"})
_IDF_SUFFIXES: Final = frozenset({".idf", ".imf"})


def _check_document(doc: object, func: str) -> None:
    """Raise TypeError naming the call shape when *func* got something other than a document first."""
    # Local, because document imports this module.
    from .document import IDFDocument

    if isinstance(doc, IDFDocument):
        return
    msg = f"{func}(doc, ...): first argument must be a document, got {type(doc).__name__} {doc!r}"
    if isinstance(doc, (str, PathLike)):
        msg += "; the document comes first and the path second"
    raise TypeError(msg)


_OUTPUT_TYPES: Final = ("standard", "nocomment", "compressed")


def _check_output_type(output_type: object, func: str, save_func: str) -> None:
    """Refuse an output type that is not one of the three forms.

    ``write_idf(doc, "out.idf")``, the 0.x way to write a file, lands the path in this argument. Left
    unchecked it was taken as the standard form: the call returned text, wrote no file and said nothing.
    """
    if isinstance(output_type, str) and output_type in _OUTPUT_TYPES:
        return
    if isinstance(output_type, (str, PathLike)):
        text = f"{output_type}"
        msg = (
            f"{func}() got output_type={text!r}, which is not one of {', '.join(map(repr, _OUTPUT_TYPES))}."
            f" If that is a path: {func}() returns text and writes no file; use {save_func}(doc, {text!r})"
        )
        raise (TypeError(msg) if isinstance(output_type, PathLike) else ValueError(msg))
    msg = f"{func}() output_type must be one of {', '.join(map(repr, _OUTPUT_TYPES))}, got {output_type!r}"
    raise TypeError(msg)


def _check_indent(indent: object, func: str, save_func: str) -> None:
    """Refuse an indent ``json.dumps`` would not take, as a path given to ``write_epjson(doc, path)`` lands there.

    An int, ``None`` (compact output) and a whitespace string such as ``"\\t"`` are indents. A path, or a string
    with anything but whitespace in it, is not.
    """
    if indent is None or (isinstance(indent, int) and not isinstance(indent, bool)):
        return
    if isinstance(indent, str) and not indent.strip():
        return
    msg = f"{func}() indent must be an int, None or a whitespace string, got {type(indent).__name__} {indent!r}"
    if func != save_func and isinstance(indent, (str, PathLike)):
        text = f"{indent}"
        msg += f"; {func}() returns text and writes no file, to write a file use {save_func}(doc, {text!r})"
    raise TypeError(msg)


def _check_save_path(path: Path, func: str, wrong_suffixes: frozenset[str], other_func: str) -> None:
    """Refuse a path whose suffix names the other format: EnergyPlus picks its reader by the suffix."""
    if path.suffix.lower() in wrong_suffixes:
        written = "IDF" if func == "save_idf" else "epJSON"
        msg = (
            f"{func}() writes {written} text, but {path.name} has a {path.suffix} suffix, which EnergyPlus reads"
            f" as the other format; use {other_func}(doc, {str(path)!r}), or give a path with the right suffix"
        )
        raise ValueError(msg)


def _writes_lossless(
    doc: AnyIDFDocument[bool],
    output_type: OutputType,
    preserve_formatting: bool | None,
    *,
    formatting_requested: bool,
) -> bool:
    """Whether [write_idf][idfkit.writers.write_idf] reproduces the source text of *doc*."""
    if doc.cst is None or formatting_requested or output_type != "standard":
        return False
    return preserve_formatting is not False


def _formatting_requested(indent: int, comment_column: int, ordering: Ordering, version_first: bool) -> bool:
    """Whether a layout control is away from its default."""
    return (
        indent != DEFAULT_INDENT
        or comment_column != DEFAULT_COMMENT_COLUMN
        or ordering != "sorted"
        or version_first is not True
    )


def write_idf(
    doc: AnyIDFDocument[bool],
    output_type: OutputType = "standard",
    *,
    preserve_formatting: bool | None = None,
    indent: int = DEFAULT_INDENT,
    comment_column: int = DEFAULT_COMMENT_COLUMN,
    ordering: Ordering = "sorted",
    version_first: bool = True,
    field_comments: FieldComments = "preserve",
) -> str:
    """
    Serialize a document to IDF text.

    Returns the text; it never touches the disk. Use
    [save_idf][idfkit.writers.save_idf] to put the text on disk.

    Args:
        doc: The document to serialize.
        output_type: Output formatting mode, ``"standard"`` (with
            comments), ``"nocomment"`` (no comments), or
            ``"compressed"`` (single-line objects). Mirrors eppy's
            ``idf.outputtype``. An output type other than ``"standard"``
            takes precedence over *preserve_formatting*, including over an
            explicit ``True``: a different output form is a different
            artifact, which the original text was never going to express.
        preserve_formatting: If ``True``, reproduce the original source
            text for unmodified objects and apply standard formatting only
            to objects that were mutated or added after parsing. Requires
            the document to have been parsed with
            ``preserve_formatting=True``. When ``None`` (the default),
            automatically uses lossless output if a CST is available and
            *output_type* is ``"standard"``.

            Cheapest where it is used: a write that reproduces most of the
            file copies text rather than building it. It CROSSES OVER once
            most objects have changed, because this path renders each of
            them AND walks the tiling, which is more work than formatting
            alone. On a 13 MB model with every object edited it is roughly
            four times slower than a formatting write. Nothing to guard
            against, since an edit touches a handful of objects and a whole
            model rewrite is what ``preserve_formatting=False`` is for, but
            worth knowing before timing the wrong one.
        indent: Spaces before each field line. Defaults to the two this
            writer has always used.
        comment_column: Column the ``!-`` field comments are aligned to, counting
            from 1 as an editor does. The default puts the marker where EnergyPlus
            itself puts it, which is what keeps a rewritten object flush with the
            untouched objects around it.
            Defaults to 30. A value longer than the column pushes its
            comment right rather than being truncated.
        ordering: ``"sorted"`` to write object types in alphabetical order,
            which is the default and what the ``!-Option SortedOrder``
            header declares, or ``"source"`` to keep the document's own
            collection order, which writes ``!-Option OriginalOrderTop``
            instead. An enumeration rather than a boolean because three
            orderings exist across the two libraries and two formats.

    Returns:
        The IDF text.

    Raises:
        TypeError: If *doc* is not a document, or *output_type* is a path object.
        ValueError: If *output_type* is not one of the three forms, as when a path is
            passed where [save_idf][idfkit.writers.save_idf] takes one.
        ValueError: If *preserve_formatting* is explicitly ``True`` on a
            document that carries a CST while *indent*, *comment_column*,
            *ordering* or *version_first* is away from its default.
            Reproducing the original text and reformatting it are
            contradictory requests. Also when a name or value holds ``,``,
            ``;`` or ``!``, or a number is NaN or infinity, none of which
            IDF can express; the message names the object and field.

    Examples:
        Serialize the model to an IDF string for inspection:

        >>> from idfkit import new_document, write_idf
        >>> model = new_document()
        >>> model.add("Zone", "Perimeter_ZN_1")  # doctest: +ELLIPSIS
        Zone('Perimeter_ZN_1')
        >>> idf_str = write_idf(model)
        >>> "Zone," in idf_str
        True

        Use compressed format for batch parametric runs:

        >>> compressed = write_idf(model, output_type="compressed")
        >>> "\\n" not in compressed.split("Zone")[1].split(";")[0]
        True
    """
    _check_document(doc, "write_idf")
    _check_output_type(output_type, "write_idf", "save_idf")
    # An explicitly requested output FORM wins over preservation, including over an explicit
    # `preserve_formatting=True`. A form is a different artifact, which the original text was never
    # going to express, so producing it is honest; granting preservation instead drops the request
    # in silence, which is what this did until the other language's decision table was written down
    # beside it and the two were compared.
    if output_type != "standard":
        use_preserve = False
    elif preserve_formatting is not None:
        use_preserve = preserve_formatting
    else:
        use_preserve = doc.cst is not None

    # A control that is not at its default asks for output the original text does not have, so the
    # lossless path cannot honour it. Reproducing the file byte for byte and indenting to three
    # spaces are contradictory requests, and silently doing the first would be the wrong answer.
    #
    # `version_first` belongs in this set and was missing from it, so asking to move the version
    # statement while preserving was granted silently: the file came back with the statement where
    # the author left it and no word about the request. It is a reformatting control like the other
    # three, because moving a statement is a change to how the text is laid out.
    #
    # Away from its default is a REQUEST TO FORMAT on the default path too, which is what the
    # `not formatting_requested` clause below says: a caller who names a control and does not name
    # preservation gets the control, not a silent drop of it.
    #
    # The conflict is only real when the lossless path would actually be taken. `preserve_formatting=True`
    # on a document that carries no CST has always fallen back to this writer, and asking for a control at
    # the same time must not turn that quiet fallback into an error.
    formatting_requested = _formatting_requested(indent, comment_column, ordering, version_first)
    if formatting_requested and use_preserve and preserve_formatting and doc.cst is not None:
        msg = (
            "preserve_formatting reproduces the original text, so it cannot also apply indent, "
            "comment_column, ordering or version_first. Pass one or the other."
        )
        raise ValueError(msg)

    if _writes_lossless(doc, output_type, preserve_formatting, formatting_requested=formatting_requested):
        content = _write_idf_lossless(doc, field_comments)
    else:
        writer = IDFWriter(
            doc,
            output_type=output_type,
            indent=indent,
            comment_column=comment_column,
            ordering=ordering,
            version_first=version_first,
        )
        content = writer.to_string()

    logger.debug("Serialized IDF (%d objects) to string", len(doc))
    return content


def save_idf(
    doc: AnyIDFDocument[bool],
    path: Path | str,
    encoding: str | None = None,
    output_type: OutputType = "standard",
    *,
    preserve_formatting: bool | None = None,
    indent: int = DEFAULT_INDENT,
    comment_column: int = DEFAULT_COMMENT_COLUMN,
    ordering: Ordering = "sorted",
    version_first: bool = True,
    newline: Literal["\n", "\r\n"] | None = None,
) -> None:
    """
    Serialize a document to IDF text and write it to *path*.

    The disk-writing counterpart of [write_idf][idfkit.writers.write_idf].

    Args:
        doc: The document to save.
        path: Output path.
        encoding: Output encoding. ``None`` (the default) writes the encoding the document's IDF
            file was read in (UTF-8 or latin-1), and UTF-8 for a document not read from an IDF
            file. EnergyPlus refuses a non-ASCII name in latin-1, so pass ``"utf-8"`` to run a
            latin-1 model outside [simulate][idfkit.simulation.runner.simulate], which always
            writes UTF-8. A byte-order mark the file had is written back only by a lossless rewrite.
        output_type: Output formatting mode, as for
            [write_idf][idfkit.writers.write_idf].
        preserve_formatting: Lossless output control, as for
            [write_idf][idfkit.writers.write_idf].
        indent: Field-line indent, as for
            [write_idf][idfkit.writers.write_idf].
        comment_column: Comment column, as for
            [write_idf][idfkit.writers.write_idf].
        ordering: Object ordering, as for
            [write_idf][idfkit.writers.write_idf].
        version_first: Version placement, as for
            [write_idf][idfkit.writers.write_idf].
        newline: Line ending, ``"\n"`` or ``"\r\n"``. ``None`` (the default) writes the line
            ending of the IDF file the document was read from, so a Windows file stays CRLF, and the
            platform's own for a document not read from an IDF file.

    Warns:
        FormattingLossWarning: *path* is the IDF file the document was read from, it has ``!``
            comments, and the document was loaded without ``preserve_formatting=True``: the
            write drops them and re-sorts the objects. Not warned when *preserve_formatting* is
            given, which says the caller chose.

    Raises:
        TypeError: If *doc* is not a document, as when the arguments are swapped.
        ValueError: If *path* ends in ``.epJSON`` or ``.json``, which EnergyPlus reads as epJSON:
            use [save_epjson][idfkit.writers.save_epjson] for those.

    Examples:
        Write to disk for EnergyPlus simulation:

            ```python
            save_idf(model, "in.idf")
            ```

        Lossless round-trip:

            ```python
            from idfkit import load_idf, save_idf
            model = load_idf("building.idf", preserve_formatting=True)
            save_idf(model, "building_copy.idf")  # byte-identical
            ```
    """
    _check_document(doc, "save_idf")
    _check_output_type(output_type, "save_idf", "save_idf")
    path = Path(path)
    _check_save_path(path, "save_idf", _EPJSON_SUFFIXES, "save_epjson")
    if newline not in (None, "\n", "\r\n"):
        msg = f"newline must be '\\n', '\\r\\n' or None, not {newline!r}"
        raise ValueError(msg)
    content = write_idf(
        doc,
        output_type,
        preserve_formatting=preserve_formatting,
        indent=indent,
        comment_column=comment_column,
        ordering=ordering,
        version_first=version_first,
    )
    lossless = _writes_lossless(
        doc,
        output_type,
        preserve_formatting,
        formatting_requested=_formatting_requested(indent, comment_column, ordering, version_first),
    )
    # A document holding its source text (preserve_formatting=True) and written in another layout
    # was reformatted on request (output_type or a layout control), so only a document loaded
    # without its source text warns.
    if not lossless and preserve_formatting is None and doc.cst is None:
        _warn_on_overwriting_comments(doc, path)
    if encoding is None:
        # A byte-order mark the source had is part of its text, so only a lossless rewrite keeps it.
        encoding = source_encoding(doc, bom=lossless)
    elif lossless and is_utf8(encoding):
        content = content.removeprefix(misread_bom(doc))
    # A lossless rewrite is already in the source's line endings, and is written exactly as it is.
    if newline is not None or not lossless:
        content = _with_newline(content.replace("\r\n", "\n"), newline or source_newline(doc) or os.linesep)
    # Encoded before the file is opened: a name the encoding cannot hold must not leave *path* empty.
    # Written as bytes, as Python's newline translation would turn a CRLF into CR CR LF.
    path.write_bytes(content.encode(encoding))
    logger.info("Wrote IDF (%d objects) to %s", len(doc), path)


def save_engine_idf(doc: AnyIDFDocument[bool], path: Path) -> None:
    """Write *doc* to *path* for an EnergyPlus program to read, in UTF-8 whatever it was read from.

    Never with a byte-order mark, which the Transition programs report as a severe error.
    """
    save_idf(doc, path, encoding=ENGINE_ENCODING)


#: A line holding a comment someone wrote: a ``!`` not followed by ``-``. ``!-`` field labels are
#: what the writer generates itself, so losing those loses nothing.
_AUTHOR_COMMENT_LINE = re.compile(rb"^[^\n!]*!(?!-)", re.MULTILINE)


def _warn_on_overwriting_comments(doc: AnyIDFDocument[bool], path: Path) -> None:
    """Warn when *path* is the file *doc* was read from and it holds comments a write would drop.

    Only the document's own source counts: writing over another file is a choice the caller made
    by naming it. The file is read here, at save time, so a document read with
    ``preserve_formatting=False`` pays nothing at load for a check most never need.
    """
    source = doc.filepath
    if source is None or source.suffix.lower() != ".idf" or not path.is_file():
        return
    try:
        if not path.samefile(source):
            return
        data = path.read_bytes()
    except OSError:
        return
    count = len(_AUTHOR_COMMENT_LINE.findall(data))
    if count:
        warnings.warn(FormattingLossWarning(str(path), count), stacklevel=first_caller_outside_idfkit())


def write_epjson(
    doc: AnyIDFDocument[bool],
    indent: int | str | None = 2,
    *,
    preserve_formatting: bool | None = None,
) -> str:
    """
    Serialize a document to epJSON text.

    Returns the text; it never touches the disk. Use
    [save_epjson][idfkit.writers.save_epjson] to put the text on disk.

    Args:
        doc: The document to serialize.
        indent: JSON indentation, as ``json.dumps`` takes it: a number of spaces, a
            whitespace string such as ``"\\t"``, or ``None`` for compact output.
        preserve_formatting: If ``True``, return the original JSON text
            verbatim when no objects have been modified. When ``None``
            (the default), automatically uses lossless output if raw text
            is available and no objects were mutated.

    Returns:
        The epJSON text.

    Raises:
        TypeError: If *doc* is not a document, or *indent* is not an indent, as when
            a path is passed where [save_epjson][idfkit.writers.save_epjson] takes one.
        ValueError: A number is NaN or infinity, which JSON cannot express; the
            message names the object and field.
        idfkit.exceptions.DuplicateObjectError: Two objects of one type share a
            Name, as two objects with a blank optional Name do. epJSON keys each
            object by its Name, so one would overwrite the other; name them first.

    Examples:
        Serialize the model to epJSON for use with EnergyPlus v9.3+:

        >>> from idfkit import new_document, write_epjson
        >>> model = new_document()
        >>> model.add("Zone", "Perimeter_ZN_1")  # doctest: +ELLIPSIS
        Zone('Perimeter_ZN_1')
        >>> json_str = write_epjson(model)
        >>> '"Zone"' in json_str
        True
    """
    _check_document(doc, "write_epjson")
    _check_indent(indent, "write_epjson", "save_epjson")
    # Note: epJSON preservation is all-or-nothing (any mutation or addition
    # falls back to the standard JSON writer), unlike IDF which has per-object
    # granularity via CST nodes.
    use_preserve = preserve_formatting if preserve_formatting is not None else doc.raw_text is not None

    # If preserve_formatting and we have raw text, check whether the document is
    # still the one that text describes: nothing touched, nothing added, nothing
    # removed.
    #
    # The count is the half that asking the survivors cannot supply. Every object
    # left after a removal is still pristine, so `all_clean` alone reproduced the
    # original text with the removed object still in it: a file that loads and
    # misrepresents the model. An addition is caught by the same comparison from
    # the other side, since a new object carries no sentinel and fails
    # `all_clean` anyway.
    if use_preserve and doc.raw_text is not None:
        count_at_read = doc._count_at_read
        unchanged = count_at_read == len(doc) and all(obj.source_text is not None for obj in doc.all_objects)
        if unchanged:
            logger.debug("Serialized epJSON (%d objects, lossless) to string", len(doc))
            return doc.raw_text

    # Fall back to standard writer.
    writer = EpJSONWriter(doc)
    text = writer.to_json(indent)

    logger.debug("Serialized epJSON (%d objects) to string", len(doc))
    return text


def save_epjson(
    doc: AnyIDFDocument[bool],
    path: Path | str,
    indent: int | str | None = 2,
    *,
    preserve_formatting: bool | None = None,
) -> None:
    """
    Serialize a document to epJSON text and write it to *path*.

    The disk-writing counterpart of
    [write_epjson][idfkit.writers.write_epjson].

    Args:
        doc: The document to save.
        path: Output path.
        indent: JSON indentation, as for [write_epjson][idfkit.writers.write_epjson].
        preserve_formatting: Lossless output control, as for
            [write_epjson][idfkit.writers.write_epjson].

    Raises:
        TypeError: If *doc* is not a document, as when the arguments are swapped, or
            *indent* is not an indent.
        ValueError: If *path* ends in ``.idf`` or ``.imf``, which EnergyPlus reads as IDF:
            use [save_idf][idfkit.writers.save_idf] for those.
        idfkit.exceptions.DuplicateObjectError: Two objects of one type share a
            Name (two blank optional Names), which epJSON cannot key apart.

    Examples:
        Write to disk:

            ```python
            save_epjson(model, "in.epJSON")
            ```
    """
    _check_document(doc, "save_epjson")
    _check_indent(indent, "save_epjson", "save_epjson")
    path = Path(path)
    _check_save_path(path, "save_epjson", _IDF_SUFFIXES, "save_idf")
    content = write_epjson(doc, indent, preserve_formatting=preserve_formatting)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    logger.info("Wrote epJSON (%d objects) to %s", len(doc), path)


def render_cst_node(
    doc: AnyIDFDocument[bool],
    node: CSTNode,
    *,
    field_comments: FieldComments = "preserve",
) -> str:
    """One anchored node's object, rendered the way a preserving write renders it.

    The node's own text goes with it: the formatter reuses that object's field comments rather than
    generating new ones, which is the whole reason a rewritten object keeps the author's units and
    notes.

    Shared with [IDFDocument.render_object][idfkit.document.IDFDocument.render_object] so a consumer splicing one object
    into the range it came from gets the bytes a whole write would have put there. Two constructions of the
    formatter would be two answers to that question, and `field_comments` already had to be threaded
    through this path by hand once.

    No trailing separator: what ran between this object and the next is the caller's to keep.
    """
    if node.obj is None:
        return node.text
    formatter = IDFWriter(doc, output_type="standard", field_comments=field_comments)
    return _with_newline(formatter.format_object(node.obj, node.text), source_newline(doc) or "\n")


def _with_newline(text: str, newline: str) -> str:
    """*text*, which the formatter writes with ``\n``, in the line ending *newline*."""
    return text if newline == "\n" else text.replace("\n", newline)


def _emit_cst_node(
    node: CSTNode,
    formatter: IDFWriter,
    parts: list[str],
    emitted: set[int],
    live_ids: set[int],
    newline: str = "\n",
) -> None:
    """Emit a single CST node — verbatim for clean objects, reformatted for dirty ones."""
    if node.obj is None:
        parts.append(node.text)
        return

    obj = node.obj
    if id(obj) not in live_ids:
        return  # removed — skip

    emitted.add(id(obj))

    if obj.source_text is not None:
        parts.append(obj.source_text)
    else:
        # The node keeps the text this object was READ from even after the object was changed, which
        # is what lets the reformatted output carry the author's own comments rather than rebuilt
        # ones. Only the values are re-rendered.
        # In the source's own line ending, or a CRLF file comes back with LF in every edited object.
        parts.append(_with_newline(formatter.format_object(obj, node.text), newline))
        # And the object's own trailing blank lines, rather than a fixed two. A node's text runs to
        # the end of whatever separated it from the next object, so an object the author left one
        # newline after, which is any object at the end of a file, gained a blank line every time it
        # was reformatted.
        parts.append(node.separator or newline * 2)


@dataclass(frozen=True, slots=True)
class FieldAnnotation:
    """What the author wrote around one field.

    ``before`` are comment lines standing on their own above the field, in order, exactly as
    written. They live INSIDE the object, so unlike a comment between two objects they are not
    carried by the text around it and are lost the moment the object is reformatted unless they are
    emitted with the field below them.

    ``trailing`` is the comment after the field's delimiter on the same line, or ``None`` when the
    author left the field bare. Bare is a thing the author wrote, and telling it apart from "this
    field had no author" is the whole reason this carries ``None`` rather than a label.
    """

    before: tuple[str, ...]
    trailing: str | None
    starts_line: bool = True
    """Whether the author began a new line with this field.

    False for the second and third coordinate of a vertex written ``0,0,4.572,`` on one line.
    Writing one value per line regardless turns a four-line surface into twelve, which is the most
    visible thing a reformat does to a geometry file: 21.5 percent of the statements in the 693
    EnergyPlus example files group values this way, and 690 of those files contain at least one.
    """


def _annotations(source_text: str) -> list[FieldAnnotation]:
    """What the author wrote around each field of an object, positionally.

    A scan rather than a walk over lines, because several fields may share one line: a surface's
    vertices are routinely written three to a line, and a line-counting version attaches every
    comment to the wrong field the moment a file does that.

    Delimiters are what advance the position. The first closes the type name, the second closes
    field 0, and the *d*-th closes field *d - 2*, which is the same positional order
    ``IDFWriter._get_field_values_and_comments`` emits.
    """
    annotations: list[FieldAnnotation] = []
    pending: list[str] = []
    delimiters = 0
    index = 0
    line_start = 0
    # Whether a line break has been passed since the previous field closed, which is what tells a
    # value the author put on a line of its own from one they wrote beside the value before it.
    broke_line = True
    length = len(source_text)

    while index < length:
        char = source_text[index]
        if char == "!":
            stop = source_text.find("\n", index)
            if stop < 0:
                stop = length
            comment = source_text[index:stop].rstrip()
            if source_text[line_start:index].strip() == "":
                # Nothing but whitespace before it, so the comment is a line of its own and belongs
                # to the field below rather than to the one above.
                pending.append(comment)
            elif annotations:
                last = annotations[-1]
                annotations[-1] = FieldAnnotation(last.before, comment, last.starts_line)
            index = stop
            continue
        if char == "\n":
            line_start = index + 1
            broke_line = True
        elif char in ",;":
            delimiters += 1
            if delimiters >= 2:
                annotations.append(FieldAnnotation(tuple(pending), None, broke_line))
                pending = []
            broke_line = False
        index += 1
    return annotations


def _idf_text(obj: IDFObject, field_name: str, text: str) -> str:
    """*text*, or a ``ValueError`` naming the object and field when IDF cannot express it.

    IDF has no quoting, so ``,`` and ``;`` end the value and ``!`` starts a comment. Written as is,
    ``Office, North`` becomes two fields and the file no longer reads back. epJSON names can hold
    these characters, so this is also what stops an epJSON-to-IDF conversion losing data in silence.
    """
    found = [ch for ch in ",;!" if ch in text]
    if found:
        chars = " ".join(repr(ch) for ch in found)
        where = f"{obj.obj_type} name" if field_name == "name" else f"{obj.obj_type} {obj.name!r} field {field_name!r}"
        msg = (
            f"{where} value {text!r} contains {chars}, which IDF cannot express (it has no quoting). "
            "Change the value, or save the document as epJSON."
        )
        raise ValueError(msg)
    return text


def _check_finite(obj: IDFObject, field_name: str, value: Any) -> None:
    """Raise a ``ValueError`` naming the object and field when *value* is NaN or infinity.

    The value would be written as ``nan`` or ``inf``, which EnergyPlus does not read as a number:
    the run then fails far from the cause, as ``Illegal construction definition`` for a NaN
    thickness. A list (a legacy vertex list) is checked item by item.
    """
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(non_finite_message(_where(obj), field_name, value))
    elif isinstance(value, list):
        for item in cast("list[Any]", value):
            _check_finite(obj, field_name, item)


def _where(obj: IDFObject) -> str:
    """``Material 'Brick'``: the object a writer error is about, for its message."""
    return f"{obj.obj_type} {obj.name!r}" if obj.name else obj.obj_type


def _write_idf_lossless(doc: AnyIDFDocument[bool], field_comments: FieldComments = "preserve") -> str:
    """Produce IDF output that preserves original formatting via the CST.

    Unmodified objects are emitted verbatim.  Mutated or new objects use
    the standard [IDFWriter][idfkit.writers.IDFWriter] formatter.  Removed objects are dropped.
    """
    cst = doc.cst
    if cst is None:
        msg = "Document has no CST — parse with preserve_formatting=True"
        raise ValueError(msg)

    parts: list[str] = []
    formatter = IDFWriter(doc, output_type="standard", field_comments=field_comments)
    emitted: set[int] = set()
    live_ids = {id(o) for o in doc.all_objects}

    newline = source_newline(doc) or "\n"

    for node in cst.nodes:
        _emit_cst_node(node, formatter, parts, emitted, live_ids, newline)

    # Append objects added after parsing (not in any CST node).
    new_objs = [formatter.format_object(o) for o in doc.all_objects if id(o) not in emitted]
    if new_objs:
        # A blank line before the first, as between any two objects. A file ending in one line
        # break used to run the added object straight on after the last one.
        text = "".join(parts)
        body = text.rstrip("\r\n")
        if body:
            breaks = text.count("\n", len(body))
            parts.append(newline * max(0, 2 - breaks))
        for obj_str in new_objs:
            parts.append(_with_newline(obj_str, newline))
            parts.append(newline * 2)

    return "".join(parts)


class IDFWriter:
    """
    Writes IDFDocument to IDF text format.

    The IDF format is:
    ```
    ObjectType,
      field1,    !- Field 1 Name
      field2,    !- Field 2 Name
      field3;    !- Field 3 Name
    ```

    Supports three *output_type* modes mirroring eppy's
    ``idf.outputtype``:

    - ``"standard"`` — full comments (default).
    - ``"nocomment"`` — no field comments, one field per line.
    - ``"compressed"`` — each object on a single line.
    """

    def __init__(
        self,
        doc: AnyIDFDocument,
        output_type: OutputType = "standard",
        *,
        indent: int = DEFAULT_INDENT,
        comment_column: int = DEFAULT_COMMENT_COLUMN,
        ordering: Ordering = "sorted",
        version_first: bool = True,
        field_comments: FieldComments = "preserve",
    ):
        self._doc = doc
        self._field_comments = field_comments
        self._output_type = output_type
        self._indent = indent
        self._comment_column = comment_column
        self._ordering = ordering
        self._version_first = version_first

    def _header_lines(self) -> list[str]:
        """The generator header, or nothing in compressed output.

        The `!-Option` directive states the order the file is actually in. IDFEditor reads it, so
        writing `SortedOrder` over source-ordered objects would announce an order the file does not
        have. `sorted` is the default, so the default header does not move.
        """
        if self._output_type == "compressed":
            return []

        from . import __version__

        directive = "SortedOrder" if self._ordering == "sorted" else "OriginalOrderTop"
        return [f"!-Generator idfkit v{__version__}", f"!-Option {directive}", ""]

    def _version_lines(self) -> list[str]:
        """The Version object, written by hand rather than through the field loop."""
        version_identifier = _resolve_version_identifier(self._doc)
        pad = " " * self._indent

        if self._output_type == "compressed":
            return [f"Version,{version_identifier};"]
        if self._output_type == "standard":
            # A fixed twenty-space GAP, not a column, which is the one line in a formatted file whose
            # `!-` does not align with the rest. The distinction is not pedantic: the gap puts the
            # marker at 26 after `9.0`, 27 after `26.1` and 28 after `9.0.1`, so it drifts with the
            # length of the version string while every other line holds `comment_column`.
            #
            # Kept as a literal anyway, and deliberately. Aligning it would move the first line of
            # every file this writer has ever produced, and this path is the FORMATTING one: a
            # preserving write never reaches here, so the seam it leaves is in output nobody is
            # comparing against a source. Only the indent moves when the caller moves it.
            return ["Version,", f"{pad}{version_identifier};                    !- Version Identifier", ""]
        return ["Version,", f"{pad}{version_identifier};", ""]

    def to_string(self) -> str:
        """Convert document to IDF string."""
        lines: list[str] = self._header_lines()

        def write_version() -> None:
            lines.extend(self._version_lines())

        # Version ahead of everything else, which is what this writer has always done and what
        # `version_first` defaults to, so the default does not move (FR-017). Turning it off leaves
        # Version in whichever position the chosen ordering puts it, which is what a caller wants
        # when the output is going to be diffed against a source file that did not lead with it.
        if self._version_first:
            write_version()

        # Write objects grouped by type.
        #
        # `sorted` is this writer's default and does not move. `source` keeps the document's own
        # collection order, which is what the other language does and what a caller wants when the
        # output is going to be diffed against an input rather than against another writer.
        type_order = (
            sorted(self._doc.collections.keys()) if self._ordering == "sorted" else list(self._doc.collections.keys())
        )
        for obj_type in type_order:
            if obj_type.upper() == "VERSION":
                if not self._version_first:
                    write_version()
                continue
            collection = self._doc.collections[obj_type]
            if not collection:
                continue

            for obj in collection:
                obj_str = self.format_object(obj)
                lines.append(obj_str)
                if self._output_type != "compressed":
                    lines.append("")

        return "\n".join(lines)

    def _comment_for(self, annotation: FieldAnnotation | None, label: str) -> str:
        """The comment to write beside one field, or the empty string for none.

        The author's where there is one. Where the author left the field bare, nothing, unless the
        caller asked for a label: absence is as much a thing the author wrote as the words are.
        Where there is no author at all, because the object gained this field, the label as always.
        """
        if annotation is None:
            # A field with no label at all, the blank written into a GroundHeatTransfer face object,
            # gets no comment rather than a bare ``!- `` and its trailing space.
            return f"!- {label}" if label else ""
        if annotation.trailing is not None:
            return annotation.trailing
        return f"!- {label}" if self._field_comments == "generate" else ""

    def _get_field_values_and_comments(  # noqa: C901
        self, obj: IDFObject, keep_at_least: int = 0
    ) -> tuple[list[str], list[str]]:
        """Get the ordered field values and comment labels for *obj*.

        Storage is canonical: extensible groups live as a list of dicts under
        the wrapper key (e.g. ``obj.data["vertices"]``). For IDF output we
        flatten them into the legacy positional sequence with comment labels
        synthesised on the fly (``Vertex X Coordinate 2`` for the second
        ``vertex_x_coordinate`` token, etc.).
        """
        obj_type = obj.obj_type
        schema = self._doc.schema

        # Everything about the type is read from its parsing cache, which resolves the type name the way
        # the document does. ``schema.has_name`` and ``schema.get_all_field_names`` look the raw
        # spelling up exactly, so an object filed as ``Timestep`` but spelled ``TIMESTEP`` lost its
        # name and every field, and came out with nothing in it.
        pc = schema.get_parsing_cache(obj_type) if schema else None
        obj_has_name = pc.has_name if pc else True

        if obj.field_order:
            if obj_has_name:
                field_names: list[str] = ["name", *list(obj.field_order)]
            else:
                field_names = list(obj.field_order)
        elif pc:
            field_names = list(pc.all_field_names)
        else:
            field_names = ["name", *list(obj.data.keys())] if obj_has_name else list(obj.data.keys())

        values: list[str] = []
        comments: list[str] = []
        wrapper_key = pc.ext_wrapper_key if pc and pc.extensible else None

        for field_name in field_names:
            if field_name == "name":
                values.append(_idf_text(obj, "name", obj.name or ""))
                comments.append("Name")
            elif field_name == wrapper_key:
                # Skip — handled below as positional extensible expansion.
                continue
            else:
                value = obj.data.get(field_name)
                _check_finite(obj, field_name, value)
                text = self._format_value(value)
                # A list is joined with commas on purpose; only a single value must not hold one.
                values.append(text if isinstance(value, list) else _idf_text(obj, field_name, text))
                comments.append(_field_label(field_name))

        # Pad an HVACTemplate object's fixed fields to the schema's ``min_fields`` with blanks, as
        # IDF Editor does. EnergyPlus fills a short object with defaults, but ExpandObjects reads the
        # IDF text and stops with a fatal "number of fields in the IDD do not match" when a template
        # is shorter, so a template built in code never expanded. Padding stops the trimming below
        # too, on the preserving path as on the plain one: a short template fails either way.
        min_fields = _min_fixed_fields(obj_type, pc)
        while len(values) < min_fields:
            values.append("")
            comments.append(_field_label(pc.all_field_names[len(comments)]) if pc else "")

        # Append extensible groups as positional tokens (legacy IDF layout).
        if wrapper_key and pc and pc.ext_field_names:
            inner_names = pc.ext_field_names
            ext_items_raw: Any = obj.data.get(wrapper_key) or []
            if isinstance(ext_items_raw, list):
                ext_items: list[dict[str, Any]] = cast("list[dict[str, Any]]", ext_items_raw)
                for group_idx, item in enumerate(ext_items, start=1):
                    suffix = "" if group_idx == 1 else f" {group_idx}"
                    for inner in inner_names:
                        slot = item.get(inner)
                        _check_finite(obj, inner, slot)
                        values.append(_idf_text(obj, inner, self._format_value(slot)))
                        if inner.endswith("_1"):
                            # A key the schema numbered after the IDD's first group (``x_value_1``,
                            # from ``X Value #1``): the group's number replaces it, or every group
                            # after the first would read ``X Value 1 2``.
                            comments.append(f"{_field_label(inner[:-2])} {group_idx}")
                        else:
                            comments.append(f"{_field_label(inner)}{suffix}")

        # Trim trailing empty fields, but never below what the author actually wrote.
        #
        # A field written out as a blank is as much a thing the author wrote as a field left bare of
        # its comment, and dropping it takes the author's own ``!- Cooling Design Capacity Method``
        # with it. A single-field edit shortened one Sizing:System from 38 lines to 22; across the
        # 693 example files it is 20,571 lines, more than any other difference a rewrite makes.
        #
        # *keep_at_least* is non-zero only on the preserving path. A write with no author behind it
        # trims as it always has, because there is nothing there to be faithful to.
        #
        # Counted in VALUES, name included, because an annotation is produced for the name too. The
        # TypeScript core states the same rule in a different index space, as an index into the
        # fixed fields with the name subtracted out. Both are right against their own annotations
        # and neither would notice if the other's convention moved, so a change to either belongs
        # in both.
        while len(values) > max(1, keep_at_least, min_fields) and values[-1] == "":
            values.pop()
            comments.pop()

        # An object with nothing to write still needs one value to carry its terminator. Only a
        # nameless type with no fixed fields gets here, when it holds no groups: Output:Diagnostics,
        # Output:Table:SummaryReports, OutdoorAir:NodeList, EnergyManagementSystem:GlobalVariable and
        # the GroundHeatTransfer face types. Without this the object came out as a bare
        # ``Output:Diagnostics,`` that swallowed the object after it.
        #
        # IDF has no spelling EnergyPlus reads as such an object with nothing in it. ``Type;`` is not
        # one: EnergyPlus reads on into the next object exactly as it does with no terminator, and
        # idfkit's parser skips it. ``Type,;`` keeps the next object intact, but EnergyPlus reads it
        # as one BLANK GROUP. That is a warning for Output:Diagnostics and a Severe for
        # Output:Table:SummaryReports, and EnergyPlus refuses the input for OutdoorAir:NodeList and
        # EnergyManagementSystem:GlobalVariable, whose group has a required field. Only epJSON can
        # carry these objects empty. An empty one does nothing in EnergyPlus, so the writer keeps
        # what the document holds and validate_document reports it (W004).
        if not values:
            values.append("")
            comments.append(_field_label(pc.ext_field_names[0]) if pc and pc.ext_field_names else "")

        return values, comments

    def format_object(self, obj: IDFObject, source_text: str | None = None) -> str:
        """Convert a single object to IDF string.

        *source_text* is the object as it was read, supplied by the preserving writer for an object
        that has been changed. Its per-field comments are reused in place of generated ones: an edit
        asks for the VALUES to be re-rendered and never for the comments, and rebuilding them
        destroys whatever the schema cannot regenerate. That is the field's unit, which the
        generated label does not carry, and any note the author wrote there.
        """
        annotations = _annotations(source_text) if source_text is not None else []
        values, comments = self._get_field_values_and_comments(obj, keep_at_least=len(annotations))
        obj_type = obj.obj_type

        if self._output_type == "compressed":
            parts = ",".join(values)
            return f"{obj_type},{parts};"

        lines: list[str] = []
        pad = " " * self._indent

        # A line under construction, so fields the author wrote together stay together. Flushed
        # when the next field opens a line of its own, and once at the end.
        #
        # It starts as the TYPE NAME rather than the type name going straight out, so that an object
        # the author wrote entirely on one line, ``Timestep,4;``, comes back on one line. That is
        # 11.3 percent of the statements in the example files, and it is the case that surprises on
        # a file with no geometry in it.
        open_line = f"{obj_type},"
        open_comment = ""

        def flush() -> None:
            nonlocal open_line, open_comment
            if not open_line:
                return
            if open_comment:
                # Minus one because the option is a COLUMN, counted from 1, while ljust takes a
                # WIDTH. Passing the column as the width put every comment one place right of where
                # the files this imitates put it. The max keeps a space after a long line.
                width = max(self._comment_column - 1, len(open_line) + 1)
                lines.append(open_line.ljust(width) + open_comment)
            else:
                lines.append(open_line)
            open_line = ""
            open_comment = ""

        if self._output_type != "standard":
            # nocomment: one value per line, as this writer has always emitted it, and none of the
            # annotations apply. Hoisted out of the field loop rather than tested per field, which
            # also retires the subtlety that used to carry it: the type name is the line still open
            # when the loop starts, so this path depended on the first `flush()` emitting it and on
            # every later one being a no-op. That dependence cost a regression once already.
            last = len(values) - 1
            body = (f"{pad}{v}{';' if i == last else ','}" for i, v in enumerate(values))
            return "\n".join([open_line, *body])

        for i, (value, comment) in enumerate(zip(values, comments, strict=False)):
            is_last = i == len(values) - 1
            terminator = ";" if is_last else ","
            annotation = annotations[i] if i < len(annotations) else None

            # No annotation means no author to be faithful to, so one value per line. Field 0 is
            # the one that decides whether the object opens on the type name's own line.
            opens_line = annotation is None or annotation.starts_line
            if opens_line:
                flush()
                # The author's own lines above the field, which live inside the object and are
                # carried by nothing else.
                if annotation is not None:
                    lines.extend(f"{pad}{line}" for line in annotation.before)
                open_line = f"{pad}{value}{terminator}"
            else:
                open_line = f"{open_line} {value}{terminator}"

            # On a line carrying several values only the last of them has a comment, which is what
            # the author wrote and what the delimiter rule recovers.
            chosen = self._comment_for(annotation, comment)
            if chosen:
                open_comment = chosen

        flush()

        return "\n".join(lines)

    def _format_value(self, value: Any) -> str:
        """Format a field value for IDF output."""
        if value is None:
            return ""
        if isinstance(value, bool):
            return "Yes" if value else "No"
        if isinstance(value, float):
            if value == 0.0:
                return "0"
            abs_val = abs(value)
            text = f"{value:.6e}" if abs_val >= 1e10 or abs_val < 0.0001 else f"{value:g}"
            # The short form keeps six significant digits; a value it would round is written in full.
            return text if float(text) == value else repr(value)
        if isinstance(value, list):
            # Handle vertex lists etc.
            items = cast(list[Any], value)
            return ", ".join(str(v) for v in items)
        return str(value)

    def write_to_file(self, filepath: Path | str, encoding: str | None = None) -> None:
        """Write to file.

        Args:
            filepath: Output path.
            encoding: Output encoding. ``None`` (the default) writes the encoding the document's
                IDF file was read in, without a byte-order mark, and UTF-8 for a document not
                read from an IDF file.
        """
        content = _with_newline(self.to_string(), source_newline(self._doc) or os.linesep)
        if encoding is None:
            encoding = source_encoding(self._doc, bom=False)
        # Encoded before the file is opened, as in save_idf.
        Path(filepath).write_bytes(content.encode(encoding))


#: Keyword spellings applied to a field that has no choice table of its own.
_FALLBACK_SPELLINGS: Final = {"autocalculate": "Autocalculate", "autosize": "Autosize", "yes": "Yes", "no": "No"}


class EpJSONWriter:
    """
    Writes IDFDocument to epJSON format.

    The epJSON format is:
    ```json
    {
      "Version": {
        "Version 1": {
          "version_identifier": "23.2"
        }
      },
      "Zone": {
        "Zone 1": {
          "direction_of_relative_north": 0.0,
          ...
        }
      }
    }
    ```
    """

    def __init__(self, doc: AnyIDFDocument):
        self._doc = doc
        self._group_needs_format: dict[str, bool] = {}

    def to_dict(self) -> dict[str, Any]:
        """Convert document to epJSON dict."""
        result: dict[str, Any] = {}

        # Add Version
        result["Version"] = {"Version 1": {"version_identifier": _resolve_version_identifier(self._doc)}}

        # Add objects by type
        for obj_type, collection in self._doc.collections.items():
            if obj_type.upper() == "VERSION":
                continue
            if not collection:
                continue

            result[obj_type] = {}
            # A blank Name is not an absent Name. Only a type that declares no Name field at all
            # gets the synthetic "<Type> N" key, numbered 1-based in file order. A type whose Name
            # field is optional and left blank keeps the blank verbatim, so its key is "". Keying a
            # blank Name as "<Type> N" manufactures a name into a namespace the writer does not own,
            # and any object the user genuinely named "<Type> N" is then silently overwritten.
            type_has_name = self._type_has_name(obj_type, collection.first())
            schema = self._doc.schema
            pc = schema.get_parsing_cache(obj_type) if schema is not None else None
            nameless_counter = 0
            for obj in collection:
                obj_data = self._object_to_dict(obj, pc)
                if type_has_name:
                    key = obj.name
                else:
                    # Generate unique key for nameless objects (e.g. Output:Variable)
                    nameless_counter += 1
                    key = f"{obj_type} {nameless_counter}"
                if key in result[obj_type]:
                    # Only blank Names can collide here (the document refuses other duplicates).
                    # epJSON keys objects by name, so writing both would keep only the last one.
                    raise DuplicateObjectError(obj_type, key)
                result[obj_type][key] = obj_data

        return result

    def _type_has_name(self, obj_type: str, sample: IDFObject | None) -> bool:
        """Whether *obj_type* declares a Name field.

        Answered from the document schema when one is loaded, otherwise from the schema dict carried
        by the objects themselves. With no schema information at all the answer is ``True``, which
        matches what the IDF parser assumes when it has no parsing cache for a type: the first field
        is the name.
        """
        schema = self._doc.schema
        if schema is not None:
            return schema.has_name(obj_type)
        if sample is not None and sample.schema_dict is not None:
            return "name" in sample.schema_dict
        return True

    def _object_to_dict(self, obj: IDFObject, pc: ParsingCache | None) -> dict[str, Any]:
        """Convert object to epJSON dict (excluding name).

        Drops blank values, writes each choice in the spelling its schema declares and each sizing
        sentinel as the one its field declares (idfkit#180, idfkit#181). A document read or built
        with ``normalize_choices=True``, the default, already holds that spelling; this also covers
        one that opted out, since only the epJSON reader is strict about it. The IDF writer writes
        what the document holds, which EnergyPlus reads in any case, as in idfkit-js#60.
        """
        wrapper_key = pc.ext_wrapper_key if pc is not None else None
        choice_spellings: Mapping[str, ChoiceSpellings] = pc.choice_spellings if pc is not None else {}
        field_types: Mapping[str, str | None] = pc.field_types if pc is not None else {}

        result: dict[str, Any] = {}
        for field_name, value in obj.data.items():
            if value is None or value == "":
                continue
            if isinstance(value, str):
                result[field_name] = self._format_value(value, choice_spellings.get(field_name))
            elif isinstance(value, float):
                integral = value.is_integer() and field_types.get(field_name) == "integer"
                result[field_name] = int(value) if integral else value
            elif field_name == wrapper_key and isinstance(value, list):
                groups = cast("list[Any]", value)
                result[field_name] = (
                    [self._format_group(g, pc) for g in groups]
                    if self._groups_need_format(obj.obj_type, pc)
                    else groups
                )
            else:
                result[field_name] = value
        return result

    def _groups_need_format(self, obj_type: str, pc: ParsingCache | None) -> bool:
        """Whether any group field of *obj_type* can need formatting: a choice, an integer or a string.

        Groups hold no blank slot (idfkit#182), so a type whose group fields are all plain numbers,
        such as ``Matrix:TwoDimension`` with tens of thousands of groups, is emitted as stored.
        """
        needed = self._group_needs_format.get(obj_type)
        if needed is None:
            needed = (
                pc is None
                or bool(pc.ext_choice_spellings)
                or any(pc.field_types.get(name) != "number" for name in pc.ext_field_names)
            )
            self._group_needs_format[obj_type] = needed
        return needed

    def _format_group(self, group: Any, pc: ParsingCache | None) -> Any:
        """Format one extensible group, omitting its blank slots (idfkit#182).

        A group set wholesale, as ``doc.add(..., equipment=[...])`` or through ``obj.data``, can still
        hold a blank, which EnergyPlus's epJSON reader refuses.
        """
        if not isinstance(group, dict):
            return group
        return {
            name: self._format_value(
                value,
                pc.ext_choice_spellings.get(name) if pc is not None else None,
                pc.field_types.get(name) if pc is not None else None,
            )
            for name, value in cast("dict[str, Any]", group).items()
            if not is_blank_slot(value)
        }

    def _format_value(self, value: Any, spellings: ChoiceSpellings | None = None, field_type: str | None = None) -> Any:
        """Format a field value for epJSON output.

        A float holding a whole number in an ``integer`` field is written as an integer, whatever
        produced it, since EnergyPlus's epJSON reader refuses ``1.0`` there (idfkit#179).
        """
        # epJSON uses native JSON types
        if isinstance(value, str):
            folded = value.casefold()
            if spellings and folded in spellings:
                return spellings[folded]
            return _FALLBACK_SPELLINGS.get(folded, value)
        if field_type == "integer" and isinstance(value, float) and value.is_integer():
            return int(value)
        return value

    def to_json(self, indent: int | str | None = 2) -> str:
        """The document as epJSON text.

        Raises:
            ValueError: A field holds NaN or infinity, which JSON cannot express (``json`` would
                write ``NaN``, which EnergyPlus's epJSON reader refuses). The message names the
                object and field.
        """
        data = self.to_dict()
        try:
            return json.dumps(data, indent=indent, allow_nan=False)
        except ValueError:
            # Found only on failure, so a clean document pays nothing for the search.
            for obj in self._doc.all_objects:
                for field_name, value in non_finite_fields(obj.data):
                    raise ValueError(non_finite_message(_where(obj), field_name, value)) from None
            raise

    def write_to_file(self, filepath: Path | str, indent: int | str | None = 2) -> None:
        """Write to file."""
        text = self.to_json(indent)
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(text)


def convert_idf_to_epjson(
    idf_path: Path | str,
    epjson_path: Path | str | None = None,
) -> Path:
    """
    Convert an IDF file to epJSON format.

    Args:
        idf_path: Input IDF file path
        epjson_path: Output epJSON path (default: same name with .epJSON extension)

    Returns:
        Path to the output file

    Examples:
        Convert an IDF model to native JSON format:

            ```python
            output = convert_idf_to_epjson("5ZoneAirCooled.idf")
            # Creates 5ZoneAirCooled.epJSON

            convert_idf_to_epjson("legacy_model.idf", "modern_model.epJSON")
            ```
    """
    from .idf_parser import parse_idf

    idf_path = Path(idf_path)

    epjson_path = idf_path.with_suffix(".epJSON") if epjson_path is None else Path(epjson_path)

    doc = parse_idf(idf_path)
    save_epjson(doc, epjson_path)

    return epjson_path


def convert_epjson_to_idf(
    epjson_path: Path | str,
    idf_path: Path | str | None = None,
) -> Path:
    """
    Convert an epJSON file to IDF format.

    Args:
        epjson_path: Input epJSON file path
        idf_path: Output IDF path (default: same name with .idf extension)

    Returns:
        Path to the output file

    Examples:
        Convert an epJSON model back to classic IDF format:

            ```python
            output = convert_epjson_to_idf("5ZoneAirCooled.epJSON")
            # Creates 5ZoneAirCooled.idf

            convert_epjson_to_idf("modern_model.epJSON", "classic_model.idf")
            ```
    """
    from .epjson_parser import parse_epjson

    epjson_path = Path(epjson_path)

    idf_path = epjson_path.with_suffix(".idf") if idf_path is None else Path(idf_path)

    doc = parse_epjson(epjson_path)
    save_idf(doc, idf_path)

    return idf_path
