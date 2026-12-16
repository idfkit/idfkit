"""
IDFDocument - The main container for an EnergyPlus model.

Provides:
- Typed access to object collections
- Reference tracking for O(1) dependency lookups
- On-demand validation
- Support for both IDF and epJSON formats
"""

from __future__ import annotations

import contextlib
import functools
import logging
import sys
import warnings
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any, Generic, TypeVar, cast

from ._accessors import AccessorAttributeError, AccessorResolver, deprecated_plural_message
from ._compat import EppyDocumentMixin
from ._document_types import DocumentTypeMeta
from ._object_types import ALL_OBJECT_TYPES
from .cst import CSTNode, DocumentCST, SourceSpan
from .exceptions import (
    DuplicateObjectError,
    InvalidFieldError,
    RefusedEntry,
    UnknownObjectTypeError,
    UnknownObjectTypeWarning,
    ValidationFailedError,
    closest_name,
)
from .introspection import ObjectDescription, describe_object_type
from .objects import (
    IDFCollection,
    IDFObject,
    is_blank_slot,
    object_not_found,
    refuse_name_for_nameless_type,
    refuse_unknown_fields_for_add,
)
from .references import ReferenceGraph
from .schema import canonicalize_choices
from .validation import validate_object
from .versions import LATEST_VERSION

__all__ = [
    "AnyIDFDocument",
    "IDFDocument",
    "IDFDocumentAllVersions",
]

logger = logging.getLogger(__name__)

if sys.version_info >= (3, 13):
    Strict = TypeVar("Strict", bound=bool, default=bool, covariant=True)
else:
    Strict = TypeVar("Strict", bound=bool, covariant=True)

if TYPE_CHECKING:
    from .schema import EpJSONSchema, ParsingCache
    from .simulation.config import EnergyPlusConfig
    from .writers import FieldComments


def _parse_version_identifier(version_str: str) -> tuple[int, int, int]:
    """Parse a Version object's ``version_identifier`` string to a version tuple.

    Handles both ``"major.minor"`` (e.g. ``"24.1"``) and ``"major.minor.patch"``
    (e.g. ``"9.2.0"``).
    """
    parts = version_str.strip().split(".")
    return (
        int(parts[0]) if len(parts) > 0 else 0,
        int(parts[1]) if len(parts) > 1 else 0,
        int(parts[2]) if len(parts) > 2 else 0,
    )


# Common object type mappings for attribute access
_PYTHON_TO_IDF = {
    "zones": "Zone",
    "materials": "Material",
    "material_nomass": "Material:NoMass",
    "material_airgap": "Material:AirGap",
    "constructions": "Construction",
    "building_surfaces": "BuildingSurface:Detailed",
    "fenestration_surfaces": "FenestrationSurface:Detailed",
    "internal_mass": "InternalMass",
    "shading_surfaces": "Shading:Site:Detailed",
    "shading_building": "Shading:Building:Detailed",
    "shading_zone": "Shading:Zone:Detailed",
    "schedules_compact": "Schedule:Compact",
    "schedules_constant": "Schedule:Constant",
    "schedules_file": "Schedule:File",
    "schedules_year": "Schedule:Year",
    "schedules_week_daily": "Schedule:Week:Daily",
    "schedules_day_interval": "Schedule:Day:Interval",
    "schedules_day_hourly": "Schedule:Day:Hourly",
    "schedules_day_list": "Schedule:Day:List",
    "schedule_type_limits": "ScheduleTypeLimits",
    "people": "People",
    "lights": "Lights",
    "electric_equipment": "ElectricEquipment",
    "gas_equipment": "GasEquipment",
    "hot_water_equipment": "HotWaterEquipment",
    "infiltration": "ZoneInfiltration:DesignFlowRate",
    "ventilation": "ZoneVentilation:DesignFlowRate",
    "thermostats": "ThermostatSetpoint:DualSetpoint",
    "hvac_templates": "HVACTemplate:Zone:IdealLoadsAirSystem",
    "ideal_loads": "ZoneHVAC:IdealLoadsAirSystem",
    "sizing_zone": "Sizing:Zone",
    "sizing_system": "Sizing:System",
    "output_variables": "Output:Variable",
    "output_meters": "Output:Meter",
    "output_table_summary": "Output:Table:SummaryReports",
    "simulation_control": "SimulationControl",
    "run_period": "RunPeriod",
    "building": "Building",
    "global_geometry_rules": "GlobalGeometryRules",
    "site_location": "Site:Location",
    "sizing_parameters": "Sizing:Parameters",
    "timestep": "Timestep",
    "version": "Version",
    "window_material_simple": "WindowMaterial:SimpleGlazingSystem",
    "window_material_glazing": "WindowMaterial:Glazing",
    "window_material_gas": "WindowMaterial:Gas",
    "construction_window": "Construction",
}

# Inverse mapping
_IDF_TO_PYTHON = {v.upper(): k for k, v in _PYTHON_TO_IDF.items()}


@functools.lru_cache(maxsize=32)
def _surface_types_upper(schema: EpJSONSchema) -> frozenset[str]:
    """The upper-cased types that provide ``SurfaceNames`` in *schema*: what a zone's surfaces are."""
    return frozenset(t.upper() for t in schema.get_types_providing_reference("SurfaceNames"))


@functools.cache
def _object_types_by_folded_name() -> frozenset[str]:
    """Every object type of every bundled release, case-folded."""
    return frozenset(name.casefold() for name in ALL_OBJECT_TYPES)


@functools.lru_cache(maxsize=256)
def _closest_object_type(obj_type: str) -> str | None:
    """The bundled object type closest to *obj_type*, or ``None`` if none is close.

    Cached because it runs on every miss, before ``warnings.warn`` can tell whether the warning
    will be shown (``warn`` formats the message before it consults the filters), and a long name
    costs difflib milliseconds: a loop probing one misspelt name pays that once.
    """
    return closest_name(obj_type, ALL_OBJECT_TYPES)


def _warn_if_unknown_object_type(obj_type: str, *, stacklevel: int) -> None:
    """Warn [UnknownObjectTypeWarning][idfkit.exceptions.UnknownObjectTypeWarning] if no bundled release has *obj_type*.

    Judged against every bundled release, never the document's own schema, so the answer is the
    same with or without a schema, and probing a real type this release lacks stays silent.
    *stacklevel* is counted as ``warnings.warn`` counts it, from this function's caller.
    """
    if obj_type.casefold() in _object_types_by_folded_name():
        return
    warnings.warn(UnknownObjectTypeWarning(obj_type, _closest_object_type(obj_type)), stacklevel=stacklevel + 1)


def _build_resolver(schema: EpJSONSchema) -> AccessorResolver:
    """Build the attribute resolver for *schema*; cached on the schema itself.

    A type the schema caps at one object per model (``"maxProperties": 1``) is named in the
    singular, every other type in the plural. Uniqueness is read from *schema*, so it follows
    the release: a type unique in one release and not in another is named for each release.
    """
    types = schema.object_types
    unique = [t for t in types if (schema.get_object_schema(t) or {}).get("maxProperties") == 1]
    return AccessorResolver(types, shorthands=_PYTHON_TO_IDF, reserved=_RESERVED, unique=unique)


class IDFDocument(EppyDocumentMixin, Generic[Strict]):
    """
    Main container for an EnergyPlus model.

    Attributes:
        version: The EnergyPlus version tuple (major, minor, patch)
        filepath: Path to the source file (if loaded from file)
        _collections: Dict of object_type -> IDFCollection
        _schema: EpJSONSchema for validation and field info
        _references: ReferenceGraph for dependency tracking
    """

    __slots__ = (
        "_collections",
        "_count_at_read",
        "_cst",
        "_normalize_choices",
        "_raw_text",
        "_references",
        "_schedules_cache",
        "_schema",
        "_source_encoding",
        "_source_newline",
        "_spans",
        "_strict",
        "_version",
        "filepath",
    )

    filepath: Path | None
    _collections: dict[str, IDFCollection[IDFObject]]
    _schema: EpJSONSchema | None
    _references: ReferenceGraph
    _schedules_cache: dict[str, IDFObject] | None
    _strict: bool
    _normalize_choices: bool
    _cst: DocumentCST | None
    _spans: dict[IDFObject, tuple[SourceSpan, CSTNode]] | None
    _raw_text: str | None
    #: The encoding of the IDF file the document was read from, which ``save_idf`` writes back;
    #: ``None`` for a document not read from an IDF file. Read with ``getattr``: a document pickled
    #: before the slot existed has no value in it.
    _source_encoding: str | None
    #: The line ending of the IDF file the document was read from, ``"\r\n"`` or ``"\n"``, which
    #: ``save_idf`` writes back; ``None`` for a document not read from an IDF file. Read with
    #: ``getattr``, as ``_source_encoding`` is.
    _source_newline: str | None
    """How many objects the document held when a preserving read finished.

    ``None`` unless the document was parsed with ``preserve_formatting=True``.
    Internal, and deliberately not a public name: a removal is invisible to a
    check that can only ask the survivors, and this is what makes it visible to
    the epJSON writer. Nothing outside this package needs to ask.
    """
    _count_at_read: int | None

    def __init__(
        self,
        version: tuple[int, int, int] | None = None,
        schema: EpJSONSchema | None = None,
        filepath: Path | str | None = None,
        *,
        strict: bool = True,
        normalize_choices: bool = True,
    ) -> None:
        """
        Initialize an IDFDocument.

        Args:
            version: EnergyPlus version tuple
            schema: EpJSONSchema for validation
            filepath: Source file path
            strict: When ``True``, accessing or setting an unknown field name on any
                [IDFObject][idfkit.objects.IDFObject] owned by this document raises
                [InvalidFieldError][idfkit.exceptions.InvalidFieldError] instead of returning ``None``.  This
                is useful during migration from eppy to catch field-name
                typos early.  A value assigned to a field, or passed to ``update()``, is
                also checked as ``add()`` checks it, raising
                [ValidationFailedError][idfkit.exceptions.ValidationFailedError] for a wrong type, an unlisted
                choice or an out-of-range number.  This value is immutable after construction.
            normalize_choices: When ``True`` (the default), a choice value added or assigned
                through this document is stored in the spelling its schema declares, whatever
                its case: ``surface_type="WALL"`` reads back ``"Wall"``, so the ``Literal``
                types of the stubs hold. ``False`` stores values as given. The loaders take
                the same flag for values read from a file. Immutable after construction.
        """
        self._version = version or LATEST_VERSION
        self.filepath = Path(filepath) if filepath else None
        self._schema = schema
        self._collections: dict[str, IDFCollection[IDFObject]] = {}
        self._references = ReferenceGraph()
        self._schedules_cache: dict[str, IDFObject] | None = None
        self._strict = strict
        self._normalize_choices = normalize_choices
        self._cst: DocumentCST | None = None
        # Built once on the first ask. The retained tree does not change after the read.
        self._spans: dict[IDFObject, tuple[SourceSpan, CSTNode]] | None = None
        self._raw_text: str | None = None
        self._count_at_read: int | None = None
        self._source_encoding: str | None = None
        self._source_newline: str | None = None

    @property
    def strict(self) -> bool:
        """Whether strict field access mode is enabled.

        When ``True``, accessing or setting an unknown field name on objects in this
        document raises [InvalidFieldError][idfkit.exceptions.InvalidFieldError] instead of returning ``None``,
        and assigning a value the schema refuses raises
        [ValidationFailedError][idfkit.exceptions.ValidationFailedError], as ``add()`` does.

        This property is read-only; set it via the constructor.
        """
        return self._strict

    @property
    def normalize_choices(self) -> bool:
        """Whether choice values are stored in the spelling the schema declares.

        When ``True`` (the default), a choice field holds its schema's spelling whatever case the
        file, ``add()`` or an assignment used: a surface read from a file that says ``WALL``
        has ``surface_type == "Wall"``, which is what its ``Literal["Wall", ...]`` type
        promises. EnergyPlus matches choices case-insensitively, so this changes no simulation.

        When ``False``, values are kept as written, and a choice field's ``Literal`` type does
        not hold for a value read from a file or assigned in another case; compare such values
        with ``str.casefold()``.

        This property is read-only; set it via the loader or the constructor. A document pickled
        by a release before the setting existed holds its values as written, and reports ``False``.
        """
        # Read with a default rather than restored by a __setstate__ hook: unpickling builds the
        # object without __init__, and an older pickle has no such slot.
        return getattr(self, "_normalize_choices", False)

    @property
    def version(self) -> tuple[int, int, int]:
        """EnergyPlus version tuple ``(major, minor, patch)``.

        Reflects the version the document was loaded or created with.  It is
        kept in sync with the ``Version`` object's ``version_identifier`` field
        at parse/add time, but direct mutation of ``version_identifier`` on the
        object after load will *not* update this value — the written output will
        change while schema operations remain coherent.
        """
        return self._version

    @property
    def schema(self) -> EpJSONSchema | None:
        """The EpJSON schema for validation and field info."""
        return self._schema

    @property
    def cst(self) -> DocumentCST | None:
        """The concrete syntax tree, if the document was parsed with ``preserve_formatting=True``."""
        return self._cst

    @property
    def raw_text(self) -> str | None:
        """The original source text, if the document was parsed with ``preserve_formatting=True``."""
        return self._raw_text

    @property
    def collections(self) -> dict[str, IDFCollection[IDFObject]]:
        """Dict of object_type -> IDFCollection."""
        return self._collections

    @property
    def references(self) -> ReferenceGraph:
        """The reference graph for dependency tracking."""
        return self._references

    # -------------------------------------------------------------------------
    # Collection Access
    # -------------------------------------------------------------------------

    def __getitem__(self, obj_type: str) -> IDFCollection[IDFObject]:
        """
        Get collection by object type name.

        The type name is matched case-insensitively, because EnergyPlus itself
        matches it that way: ``model["zone"]``, ``model["ZONE"]`` and
        ``model["Zone"]`` are the same collection, whatever casing the source
        file used.  Every type-name-keyed entry point on the document resolves
        the same way, so ``in``, [get_collection][idfkit.document.IDFDocument.get_collection],
        [getobject][idfkit._compat.EppyDocumentMixin.getobject] and
        [remove][idfkit.document.IDFDocument.remove] all agree
        with this one.

        Returns an empty collection if no objects of that type exist yet, and
        warns [UnknownObjectTypeWarning][idfkit.exceptions.UnknownObjectTypeWarning]
        if no bundled EnergyPlus release has the type at all.

        !!! note "Why an unknown type name returns empty rather than raising"

            ``model["Zoen"]`` returns an empty collection rather than raising.
            The alternative catches typos, and it was weighed and rejected for
            three reasons.  A document carrying no schema cannot tell a typo
            from a valid type at all, so raising would make the behaviour
            depend on whether a schema happened to be loaded, which is exactly
            the kind of split answer the two-library API contract forbids.
            ``"Foo" in model`` must answer False rather than raise, and a
            ``__getitem__`` that raises where ``__contains__`` does not is
            two rules for one question.  And callers already probe with
            ``model["Foo"]`` and test emptiness, so raising is a breaking
            change with no migration path.

            The typo is caught on the paths that can afford to be strict, and
            those are the ones that write: [add][idfkit.document.IDFDocument.add]
            raises [UnknownObjectTypeError][idfkit.exceptions.UnknownObjectTypeError]
            for a type in no schema, the IDF and epJSON parsers reject one, and
            [describe][idfkit.document.IDFDocument.describe] raises for a name it
            cannot look up.  To ask the question directly, use
            ``model.schema.resolve_type_name(name) is not None``.

            The read itself does not stay silent, though: a name that *no
            bundled EnergyPlus release* has warns
            [UnknownObjectTypeWarning][idfkit.exceptions.UnknownObjectTypeWarning],
            naming the closest real type, and still returns the empty
            collection.  A warning meets all three objections.  It is judged
            against every bundled release, never this document's schema, so a
            document with no schema answers the same way, and probing a real
            type this release lacks (``model["Space"]`` on 9.4) stays silent.
            ``"Foo" in model`` does not warn, because asking is not a misspelt
            read.  And probing code keeps working unchanged; it can silence the
            warning by class.  [get_collection][idfkit.document.IDFDocument.get_collection],
            ``idfobjects[...]``, [getobject][idfkit._compat.EppyDocumentMixin.getobject],
            ``popidfobject`` and ``removeallidfobjects`` warn the same way.

            What this method must never do, and no longer does, is *store* the
            empty collection it returns.  A read that mutates the document is
            wrong on its own terms: probing five misspelled names used to leave
            five junk keys in ``collections``, visible to every later iteration
            over the document.  The empty collection returned for an absent type
            is detached: it is stored only when an object is created through it
            with [IDFCollection.add][idfkit.objects.IDFCollection.add], which adds
            the object to the document as [add][idfkit.document.IDFDocument.add]
            does.

            ``@idfkit/core`` resolves and declines to store on exactly the same
            terms, in ``IdfDocument.all()``.

        Examples:
            Access all zones in the model:

            >>> from idfkit import new_document
            >>> model = new_document()
            >>> model.add("Zone", "Perimeter_ZN_1")  # doctest: +ELLIPSIS
            Zone('Perimeter_ZN_1')
            >>> model.add("Zone", "Core_ZN")  # doctest: +ELLIPSIS
            Zone('Core_ZN')
            >>> len(model["Zone"])
            2

            Casing of the type name does not matter:

            >>> len(model["zone"]), len(model["ZONE"])
            (2, 2)

            Look up a specific zone by name (O(1)):

            >>> model["Zone"]["Perimeter_ZN_1"].name
            'Perimeter_ZN_1'

            An unknown type name is empty, warns, and reading it leaves no trace:

            >>> import warnings
            >>> with warnings.catch_warnings(record=True) as caught:
            ...     warnings.simplefilter("always")
            ...     len(model["Zoen"])
            0
            >>> print(caught[0].message)
            Object type 'Zoen' is in no bundled EnergyPlus release; the collection is empty. Did you mean 'Zone'?
            >>> "Zoen" in model.collections
            False
        """
        # Hot path: an already-canonical name that is already a key. One dict
        # hit, no schema call. Everything else is a miss and can afford to
        # resolve.
        collection = self._collections.get(obj_type)
        if collection is not None:
            return collection
        return self._read_collection(obj_type, stacklevel=2)

    def _read_collection(self, obj_type: str, *, stacklevel: int) -> IDFCollection[IDFObject]:
        """Look *obj_type* up for a caller that named it, warning if no bundled release has it.

        Every public name-keyed read ([__getitem__][idfkit.document.IDFDocument.__getitem__],
        [get_collection][idfkit.document.IDFDocument.get_collection] and the eppy ones) comes
        here; ``__getitem__`` only after its own one-dict-hit hot path has missed. *stacklevel* is
        counted as ``warnings.warn`` counts it, from the public method that called this one,
        so ``2`` points the warning at that method's caller.
        """
        collection = self._collections.get(obj_type)
        if collection is not None:
            return collection
        collection = self._lookup_collection(obj_type)
        if not collection:
            _warn_if_unknown_object_type(obj_type, stacklevel=stacklevel + 1)
        return collection

    def _lookup_collection(self, obj_type: str) -> IDFCollection[IDFObject]:
        """Resolve *obj_type* and return its stored collection, or a detached empty one.

        Never writes to ``_collections``; see the note in
        [__getitem__][idfkit.document.IDFDocument.__getitem__].

        With a schema loaded the schema is the authority, and one more dict
        lookup settles the question: every collection is filed under the
        canonical spelling by
        [_collection_for_write][idfkit.document.IDFDocument._collection_for_write],
        so a canonical key that is absent means the type is absent.  Without a
        schema nothing can canonicalise a name, so the existing collections
        are the only authority there is and the case-insensitive scan is what
        reads them.
        """
        canonical = self._resolve_schema_obj_type(obj_type)
        collection = self._collections.get(canonical)
        if collection is not None:
            return collection

        if self._schema is None:
            obj_type_upper = obj_type.upper()
            for existing_type, existing in self._collections.items():
                if existing_type.upper() == obj_type_upper:
                    return existing

        # Built as a plain IDFCollection: subscripting it per call costs a generic alias each time.
        detached: IDFCollection[IDFObject] = IDFCollection(canonical, self)
        return detached

    def _collection_for_write(self, obj_type: str, adopt: IDFCollection[Any] | None = None) -> IDFCollection[IDFObject]:
        """Get the collection objects of *obj_type* are filed under, creating and storing it if absent.

        The only path that may add a key to ``_collections``.  Reads go through
        [_lookup_collection][idfkit.document.IDFDocument._lookup_collection] and
        never grow the document.  The key created is the schema's canonical
        spelling, so an object added with a mis-cased type does not open a second
        collection beside the real one.
        """
        collection = self._collections.get(obj_type)
        if collection is not None:
            return collection

        canonical = self._resolve_schema_obj_type(obj_type)
        collection = self._collections.get(canonical)
        if collection is not None:
            return collection

        # A detached collection read for this absent type, created through, becomes the stored one,
        # so the caller's reference holds what was created through it.
        if adopt is not None and adopt.obj_type == canonical and adopt._document is self and not adopt:  # pyright: ignore[reportPrivateUsage]
            created: IDFCollection[IDFObject] = adopt
        else:
            created = IDFCollection(canonical, self)
        self._collections[canonical] = created
        return created

    def get_collection(self, obj_type: str) -> IDFCollection[IDFObject]:
        """Get collection by type name (typed for dynamic string keys).

        Same lookup as ``model[obj_type]``, including the case-insensitive
        match and the refusal to store anything on a miss.

        The result is an untyped ``IDFCollection[IDFObject]`` whatever
        *obj_type* is, and a type checker does not check the name. Use this
        for a name held in a variable; for a literal one, ``model["Zone"]``
        is typed and checked. ``idfkit check`` reports literal names passed
        here (rules ``C003`` and ``C004``).

        A name no bundled release has warns
        [UnknownObjectTypeWarning][idfkit.exceptions.UnknownObjectTypeWarning],
        as ``model[obj_type]`` does.
        """
        return self._read_collection(obj_type, stacklevel=2)

    def __getattr__(self, name: str) -> IDFCollection[IDFObject]:
        """
        Get collection by Python-style attribute name.

        Every object type in the document's schema is reachable this way as its
        ``snake_case`` plural (``model.air_loop_hvacs``), or, for a type a model holds
        at most one of, its singular (``model.output_sqlite``, ``model.building``). The
        stub types either as ``IDFCollection`` of the generated class. The plural of such
        a type (``model.output_sqlites``) still resolves, with a ``DeprecationWarning``. Hand-written shorthands in
        ``_PYTHON_TO_IDF`` (e.g. ``building_surfaces`` -> ``BuildingSurface:Detailed``,
        ``ideal_loads`` -> ``ZoneHVAC:IdealLoadsAirSystem``) also resolve, and keep
        their meaning where one coincides with a derived name. The raw type name, with
        ``_`` in place of ``:`` and in any case (``model.Site_Location``,
        ``model.ZONE``, ``model.zone``), resolves as it did before derived names existed,
        but the stub does not declare it: a type checker reports it, as it reports a typo
        (``model.zonez``). Use the derived accessor or ``model["Site:Location"]``.

        Without a schema loaded, only the hand-written shorthands and a
        case-insensitive match against existing collections are available.

        Examples:
            Use attribute names for object types:

            >>> from idfkit import new_document
            >>> model = new_document()
            >>> model.add("Zone", "Perimeter_ZN_1")  # doctest: +ELLIPSIS
            Zone('Perimeter_ZN_1')
            >>> len(model.zones)
            1
            >>> model.zones[0].name
            'Perimeter_ZN_1'

        Raises:
            AttributeError: If the name resolves to no object type.  When the
                schema has a close match the message names it.
        """
        # Fail fast on private and dunder names
        if name.startswith("_"):
            raise AttributeError(name)

        # A real member whose getter raised AttributeError lands here too. Never answer for
        # it with a collection: that would hide the failure. Checked on the instance's own
        # class so that members a subclass defines are covered as well.
        if hasattr(type(self), name):
            raise AccessorAttributeError(type(self).__name__, name)

        # Schema-driven resolution
        resolver = self._accessor_resolver_or_none()
        if resolver is not None:
            resolved = resolver.resolve(name)
            if resolved is not None:
                old = resolver.deprecated.get(name)
                if old is not None:
                    message = deprecated_plural_message(name, *old)
                    warnings.warn(f"{message}. The plural will be removed.", DeprecationWarning, stacklevel=2)
                return self[resolved]
            raise AccessorAttributeError(type(self).__name__, name, resolver, self._version)

        # No schema: shorthands, then a case-insensitive match on existing collections.
        obj_type = _PYTHON_TO_IDF.get(name)
        if obj_type is not None:
            return self[obj_type]
        for key in self._collections:
            if key.lower().replace(":", "_").replace(" ", "_") == name.lower():
                return self._collections[key]

        raise AccessorAttributeError(type(self).__name__, name)

    def _accessor_resolver_or_none(self) -> AccessorResolver | None:
        """Return the schema's attribute resolver, or ``None`` without a schema."""
        schema = self._schema
        if schema is None:
            return None
        return schema.accessor_resolver(_build_resolver)

    def __dir__(self) -> list[str]:
        """Return attributes for tab completion, including every object-type accessor.

        Lists one canonical name per object type plus the shorthands, so completion
        shows ``air_loop_hvacs`` once rather than every spelling that resolves.
        Without a schema only the shorthands are listed, as only they resolve there.
        ``dir()`` sorts what this returns, so it is not sorted here.
        """
        names = set(super().__dir__())
        resolver = self._accessor_resolver_or_none()
        if resolver is not None:
            names.update(resolver.names())
        else:
            names.update(_PYTHON_TO_IDF.keys() - _RESERVED)
        return list(names)

    def __contains__(self, obj_type: str) -> bool:
        """Check if document has objects of a type.

        Matched case-insensitively and resolved against the schema, the same
        way [__getitem__][idfkit.document.IDFDocument.__getitem__] does, so
        ``"zone" in model`` and ``len(model["zone"]) > 0`` can never disagree.
        An unrecognised type name answers False rather than raising, and
        never warns: asking is not a misspelt read.

        A type checker does not narrow the document's type on this test.
        False does not mean the release lacks the type, only that the document
        holds none of it, and True does not say which release the document is
        of. To reach an object type only some releases have, narrow with
        [as_version][idfkit.versioned.as_version] instead.

        Examples:
            Check whether the model contains any zones or materials:

            >>> from idfkit import new_document
            >>> model = new_document()
            >>> model.add("Zone", "Office")  # doctest: +ELLIPSIS
            Zone('Office')
            >>> "Zone" in model
            True
            >>> "zone" in model
            True
            >>> "Material" in model
            False
            >>> "Zoen" in model
            False
        """
        # Not through ``__getitem__``: asking whether a type is present is not a misspelt read, so it never warns.
        collection = self._collections.get(obj_type)
        if collection is None:
            collection = self._lookup_collection(obj_type)
        return len(collection) > 0

    def __iter__(self) -> Iterator[str]:
        """Iterate over object type names."""
        return iter(self._collections)

    def __len__(self) -> int:
        """Return total number of objects."""
        return sum(len(c) for c in self._collections.values())

    def keys(self) -> list[str]:
        """Return list of object type names that have objects.

        Examples:
            >>> from idfkit import new_document
            >>> model = new_document()
            >>> model.add("Zone", "Office")  # doctest: +ELLIPSIS
            Zone('Office')
            >>> "Zone" in model.keys()
            True
        """
        return [k for k, v in self._collections.items() if v]

    def values(self) -> list[IDFCollection[IDFObject]]:
        """Return list of non-empty collections.

        Examples:
            >>> from idfkit import new_document
            >>> model = new_document()
            >>> model.add("Zone", "Office")  # doctest: +ELLIPSIS
            Zone('Office')
            >>> len(model.values()) >= 1
            True
        """
        return [v for v in self._collections.values() if v]

    def items(self) -> list[tuple[str, IDFCollection[IDFObject]]]:
        """Return list of (object_type, collection) pairs for non-empty collections.

        Examples:
            >>> from idfkit import new_document
            >>> model = new_document()
            >>> model.add("Zone", "Office")  # doctest: +ELLIPSIS
            Zone('Office')
            >>> "Zone" in [t for t, _ in model.items()]
            True
        """
        return [(k, v) for k, v in self._collections.items() if v]

    def describe(self, obj_type: str) -> ObjectDescription:
        """
        Get detailed field information for an object type.

        Returns a description of the object type including all fields,
        their types, defaults, constraints, and whether they are required.

        This is useful for discovering what fields are available when
        creating new objects.

        Args:
            obj_type: Object type name (e.g., "Zone", "Material")

        Returns:
            ObjectDescription with detailed field information

        Raises:
            ValueError: If no schema is loaded
            UnknownObjectTypeError: If the object type is not found in the schema

        Examples:
            Discover which fields are needed for a new Material:

            >>> from idfkit import new_document
            >>> model = new_document()
            >>> mat_desc = model.describe("Material")
            >>> mat_desc.required_fields
            ['roughness', 'thickness', 'conductivity', 'density', 'specific_heat']

            Explore Zone fields:

            >>> zone_desc = model.describe("Zone")
            >>> zone_desc.obj_type
            'Zone'
            >>> len(zone_desc.fields) > 0
            True
        """
        if self._schema is None:
            msg = "No schema loaded - cannot describe object types"
            raise ValueError(msg)
        return describe_object_type(self._schema, obj_type)

    # -------------------------------------------------------------------------
    # Object Manipulation
    # -------------------------------------------------------------------------

    @staticmethod
    def _build_field_order_for_add(
        base_field_order: list[str] | None,
        field_data: dict[str, Any],
        parsing_cache: ParsingCache | None,
    ) -> list[str] | None:
        """Build field order for a newly created object.

        Storage is canonical: extensible groups live as a list of dicts under
        the wrapper key, not as flat suffixed keys, so ``field_order`` no
        longer needs to enumerate them — the IDF writer handles wrapper
        expansion at output time using schema metadata.
        """
        if base_field_order is None:
            return None
        return list(base_field_order)

    @staticmethod
    def _normalize_extensible_input(
        obj_type: str,
        field_data: dict[str, Any],
        pc: ParsingCache,
    ) -> dict[str, Any]:
        """Coerce extensible-group input to canonical wrapper-array shape.

        Storage is canonical (``field_data[wrapper_key]`` is a list of dicts),
        so this normalizer's job is to translate any *flat* eppy-style
        kwargs (``vertex_x_coordinate=0``, ``vertex_x_coordinate_2=5``) the
        caller may have passed back into the canonical shape. A wrapper
        already passed as a list passes through untouched. Mixing both
        styles in one call raises ``ValueError``.
        """
        from .objects import drop_blank_group_slots, is_blank_slot, parse_extensible_index

        if not pc.ext_wrapper_key or not pc.ext_field_names:
            return field_data

        # A wrapper passed as a list keeps its groups, less their blank slots (idfkit#182).
        field_data = drop_blank_group_slots(field_data, pc.ext_wrapper_key)

        ext_set = frozenset(pc.ext_field_names)
        fixed = frozenset(pc.all_field_names)
        wrapper_key = pc.ext_wrapper_key
        wrapper_present = wrapper_key in field_data

        # Pull every flat-style extensible key out of field_data into groups.
        flat_groups: dict[int, dict[str, Any]] = {}
        flat_keys: list[str] = []
        for key, value in field_data.items():
            if key == wrapper_key:
                continue
            base, idx = parse_extensible_index(key, ext_set, fixed)
            if base is not None:
                if not is_blank_slot(value):
                    flat_groups.setdefault(idx, {})[base] = value
                flat_keys.append(key)

        if not flat_keys:
            return field_data

        if wrapper_present:
            raise ValueError(  # noqa: TRY003
                f"{obj_type}: cannot mix {wrapper_key!r}=[...] with flat extensible field {flat_keys[0]!r}"
            )

        warnings.warn(
            f"flat-extensible kwargs ({', '.join(repr(k) for k in flat_keys)}) "
            f"are deprecated; pass repeated entries as "
            f"{wrapper_key}=[{{...}}, ...] instead",
            DeprecationWarning,
            stacklevel=3,
        )

        field_data = dict(field_data)
        for k in flat_keys:
            del field_data[k]
        field_data[wrapper_key] = [flat_groups[i] for i in sorted(flat_groups)]
        return field_data

    def _resolve_field_aliases(
        self, obj_type: str, field_data: dict[str, Any], pc: ParsingCache | None
    ) -> dict[str, Any]:
        """Store a trailing-underscore field given without its underscore under the schema's key.

        ``cond_flag_is_the_basement_conditioned`` is stored as
        ``cond_flag_is_the_basement_conditioned_``
        ([ParsingCache.field_aliases][idfkit.schema.ParsingCache.field_aliases]). Two keys
        naming one field are refused, even when one of them is blank.
        """
        aliases = pc.field_aliases if pc is not None else None
        if not aliases or aliases.keys().isdisjoint(field_data):
            return field_data
        resolved: dict[str, Any] = {}
        for key, value in field_data.items():
            target = aliases.get(key, key)
            if target in resolved:
                # Name the spelling without the underscore, whichever of the two came second.
                raise InvalidFieldError(
                    obj_type,
                    key if key != target else target[:-1],
                    available_fields=[f for f in pc.all_field_names if f != "name"] if pc is not None else None,
                    version=self.version,
                )
            resolved[target] = value
        return resolved

    def _reject_second_singleton(self, obj_type: str) -> None:
        """Raise ``DuplicateObjectError`` if the singleton *obj_type* (``maxProperties == 1``) exists."""
        existing_type = self._find_existing_collection_type(obj_type)
        if existing_type is None:
            return
        existing = self._collections[existing_type].first()
        duplicate_name = existing.name if existing and existing.name else existing_type
        raise DuplicateObjectError(obj_type, duplicate_name)

    def _resolve_schema_obj_type(self, obj_type: str) -> str:
        """Resolve object type casing against schema definitions."""
        if self._schema is None:
            return obj_type
        return self._schema.resolve_type_name(obj_type) or obj_type

    def _find_existing_collection_type(self, obj_type: str) -> str | None:
        """Find existing non-empty collection type by case-insensitive name."""
        if self._collections.get(obj_type):
            return obj_type

        obj_type_upper = obj_type.upper()
        for existing_type, collection in self._collections.items():
            if existing_type.upper() == obj_type_upper and collection:
                return existing_type

        return None

    def add(
        self,
        obj_type: str,
        name: str = "",
        fields: dict[str, Any] | None = None,
        *,
        validate: bool = True,
        **kwargs: Any,
    ) -> IDFObject:
        """
        Add a new object to the document.

        To add an object you already hold, such as a copy, use
        [add_object][idfkit.document.IDFDocument.add_object].

        Args:
            obj_type: Object type (e.g., "Zone")
            name: The object's name. Must be empty ("" or omitted) for types without
                a Name field, such as Output:Meter, Output:SQLite, Timestep or
                SimulationControl; their first field is a normal field, passed by its
                schema name (key_name=..., option_type=...).
            fields: Field values as a dict, useful when field names are
                computed dynamically. Equivalent to passing the same keys
                as ``**kwargs``; merged before ``kwargs`` so explicit
                kwargs win on conflict.
            validate: If True (default), validate the object against schema before adding.
                Raises ValidationFailedError if validation fails. Set to False for
                bulk operations where performance matters: values, required fields
                and ranges are then not checked. A key the schema does not name
                raises InvalidFieldError in either mode, whatever its value.
            **kwargs: Additional field values

        Returns:
            The created IDFObject

        Raises:
            UnknownObjectTypeError: If the object type is not recognised by
                the schema; the message names the closest type, if one is close
            DuplicateObjectError: If a singleton object type (marked with
                schema ``maxProperties == 1``) already exists in the document
            ValidationFailedError: If validation fails (missing required fields,
                invalid values)
            InvalidFieldError: If a key is not a field of the object type, naming
                every such key and the closest field to each (the name goes in
                ``name``, not in ``fields``); or if ``name`` is not empty and
                the type has no Name field (the message names the field to use
                instead, e.g. ``key_name`` for Output:Meter)
            TypeError: If the extensible wrapper value is not a list of groups,
                or a group has a key the group does not name (in either mode,
                as ``IDFObject.update`` refuses it); or if ``obj_type`` is an
                object, which [add_object][idfkit.document.IDFDocument.add_object] adds

        Examples:
            >>> from idfkit import new_document
            >>> model = new_document()

            Create a thermal zone for a south-facing perimeter office:

            >>> zone = model.add("Zone", "Perimeter_ZN_South",
            ...     x_origin=0.0, y_origin=0.0, z_origin=0.0)
            >>> zone.name
            'Perimeter_ZN_South'

            Define a concrete wall material (200 mm, k=1.4 W/m-K):

            >>> concrete = model.add("Material", "Concrete_200mm",
            ...     roughness="MediumRough", thickness=0.2,
            ...     conductivity=1.4, density=2240.0, specific_heat=900.0)
            >>> concrete.conductivity
            1.4

            Build a construction and assign it to a surface:

            >>> wall = model.add("Construction", "Ext_Wall",
            ...     outside_layer="Concrete_200mm", validate=False)

            Disable validation for bulk loading (e.g., importing from
            another tool):

            >>> for i in range(3):
            ...     _ = model.add("Zone", f"Floor{i+1}_Core", validate=False)
            >>> len(model["Zone"])
            4
        """
        if isinstance(obj_type, IDFObject):  # pyright: ignore[reportUnnecessaryIsInstance]
            # Untyped callers only: without this, the object would be read as a type name.
            msg = "add() takes an object type name; add an existing object with add_object(obj)"
            raise TypeError(msg)
        # Merge fields and kwargs
        field_data = dict(fields) if fields else {}
        field_data.update(kwargs)
        return self._add(obj_type, name, field_data, validate, None)

    def add_object(self, obj: IDFObject, *, validate: bool = True) -> IDFObject:
        """Add an object you already hold, such as a copy, and return it.

        The object is checked as [add][idfkit.document.IDFDocument.add] checks a new one: the
        checks listed under Raises apply in either mode, and its values are validated unless
        ``validate=False``. An object that fails, or whose name is taken, is not added. Once added
        it is linked to the document and its references are indexed. Set its name and fields
        before adding it. A type spelled in another case is stored in its schema spelling. This
        replaces eppy's ``addidfobject``, which still works and checks nothing.

        Args:
            obj: The object to add: a copy (``obj.copy()``, also of an object from another
                document of the same release) or one built by hand.
            validate: If True (default), validate its values before adding it.

        Returns:
            The object passed in, typed as it was: ``add_object(zone)`` is a ``Zone``.

        Raises:
            UnknownObjectTypeError: If its type is not recognised by the schema.
            InvalidFieldError: If it has a key its type does not name, or a name though its
                type has no Name field.
            DuplicateObjectError: If its type is a singleton that already has an object, an
                object of its type already has its name, or this document already holds it.
            ValidationFailedError: If validation fails (missing required fields, invalid values).
            ValueError: If it belongs to another document (add a copy of it), or carries the
                fields of another EnergyPlus release (migrate its document first).

        Examples:
            >>> from idfkit import new_document
            >>> model = new_document()
            >>> zone = model.add("Zone", "Perimeter_ZN_South")
            >>> twin = zone.copy()
            >>> twin.name = "Perimeter_ZN_North"
            >>> model.add_object(twin) is twin
            True
            >>> [z.name for z in model["Zone"]]
            ['Perimeter_ZN_South', 'Perimeter_ZN_North']
        """
        return self._add_existing(obj, validate)

    def _holds(self, collection: IDFCollection[Any]) -> bool:
        """Whether *collection* is the one this document stores its type's objects in."""
        return self._collections.get(collection.obj_type) is collection

    def _create_in(
        self, collection: IDFCollection[Any], name: str, fields: dict[str, Any], validate: bool
    ) -> IDFObject:
        """Create an object for [IDFCollection.add][idfkit.objects.IDFCollection.add].

        Validated or not by *validate*, as ``add()`` is. *collection* is the one the caller holds: if
        it is the detached empty collection read for an absent type, it becomes the stored one.
        """
        return self._add(collection.obj_type, name, fields, validate, collection)

    def _add(
        self,
        obj_type: str,
        name: str,
        field_data: dict[str, Any],
        validate: bool,
        adopt: IDFCollection[Any] | None,
        *,
        name_optional: bool = False,
    ) -> IDFObject:
        """The body of [add][idfkit.document.IDFDocument.add], with *field_data* already merged and owned by the call.

        *adopt* is a detached collection of this document to store if the type has none yet (see
        ``_collection_for_write``). *name_optional* drops the missing-name error from validation,
        for eppy's ``newidfobject(type)``, whose callers name the object after creating it.
        """
        # Get schema info
        resolved_obj_type = obj_type
        obj_schema: dict[str, Any] | None = None
        field_order: list[str] | None = None
        ref_fields: frozenset[str] | None = None
        parsing_cache: ParsingCache | None = None
        if self._schema:
            resolved_obj_type = self._resolve_schema_obj_type(obj_type)
            obj_schema = self._schema.get_object_schema(resolved_obj_type)

            # Normalize extensible-group input to the canonical flat shape so
            # downstream consumers (writers, geometry, references, validation)
            # all see uniform storage regardless of how the data was provided.
            pc = self._schema.get_parsing_cache(resolved_obj_type)
            if pc and pc.ext_field_names:
                field_data = self._normalize_extensible_input(resolved_obj_type, field_data, pc)
            field_data = self._resolve_field_aliases(resolved_obj_type, field_data, pc)

            if obj_schema is None:
                raise UnknownObjectTypeError(
                    obj_type, version=self.version, suggestion=closest_name(obj_type, self._schema.object_types)
                )

            # A type without a Name field drops a name on write; refuse it in either mode.
            refuse_name_for_nameless_type(resolved_obj_type, name, obj_schema)

            if obj_schema.get("maxProperties") == 1:
                self._reject_second_singleton(resolved_obj_type)

            field_order = self._schema.get_field_names(resolved_obj_type)
            parsing_cache = self._schema.get_parsing_cache(resolved_obj_type)
            field_order = self._build_field_order_for_add(field_order, field_data, parsing_cache)
            ref_fields = self._compute_ref_fields(self._schema, resolved_obj_type)

        # A blank value leaves the field unset, as the IDF parser and assignment already store it
        # (idfkit#183): reading it then gives None, or MissingRequiredFieldError, never "".
        # A blank under a key the type does not name is kept, so the unknown-key check below refuses it.
        known = parsing_cache.known_keys if parsing_cache is not None else frozenset[str]()
        field_data = {key: value for key, value in field_data.items() if key not in known or not is_blank_slot(value)}
        # A choice is stored in its schema's spelling, so `surface_type="WALL"` reads back the "Wall"
        # its Literal type promises. `field_data` is this call's own dict; groups are copied on change.
        if parsing_cache is not None and self.normalize_choices:
            canonicalize_choices(field_data, parsing_cache)

        # Create object
        obj = IDFObject(
            obj_type=resolved_obj_type,
            name=name,
            data=field_data,
            schema=obj_schema,
            document=self,  # type: ignore[reportArgumentType]  # .pyi uses covariant Strict
            field_order=field_order,
            ref_fields=ref_fields,
            extensibles=frozenset(parsing_cache.ext_field_names) if parsing_cache else None,
            wrapper_key=parsing_cache.ext_wrapper_key if parsing_cache else None,
            ext_inner_names=tuple(parsing_cache.ext_inner_props.keys()) if parsing_cache else (),
            aliases=parsing_cache.field_aliases if parsing_cache else None,
        )

        # A key the type does not name would be stored, then dropped by write_idf() and written as
        # an unknown property by write_epjson(). It is refused with InvalidFieldError, as update()
        # and attribute assignment refuse it, whether or not the values are validated below.
        if parsing_cache is not None:
            refuse_unknown_fields_for_add(obj, parsing_cache)

        # Validate if requested
        if validate and self._schema:
            errors = validate_object(obj, self._schema)
            errors = [e for e in errors if not (name_optional and e.code == "E001" and e.field == "name")]
            if errors:
                raise ValidationFailedError(errors)

        # Add to collection (the write path: this may create the collection)
        self._collection_for_write(resolved_obj_type, adopt)._append(obj)  # pyright: ignore[reportPrivateUsage]

        # Index references
        self._index_object_references(obj)

        # Invalidate schedules cache
        if resolved_obj_type.upper().startswith("SCHEDULE"):
            self._schedules_cache = None

        logger.debug("Added %s '%s'", resolved_obj_type, name)
        return obj

    def _add_existing(self, obj: IDFObject, validate: bool) -> IDFObject:
        """The body of ``add_object(obj)``: check *obj* as ``add()`` checks a new object, then [_attach][idfkit.document.IDFDocument._attach] it.

        In either mode, as the string form refuses them: an object this or another document
        already holds, an unknown type, a name on a type without a Name field, a second object of
        a singleton type, a key the type does not name and a copy from another release.
        *validate* adds the value checks. A
        type spelled in another case is filed under its schema spelling.
        """
        self._refuse_held_object(obj)
        if self._schema is not None:
            obj_type = obj.obj_type
            resolved_obj_type = self._resolve_schema_obj_type(obj_type)
            obj_schema = self._schema.get_object_schema(resolved_obj_type)
            pc = self._schema.get_parsing_cache(resolved_obj_type)
            if obj_schema is None or pc is None:
                raise UnknownObjectTypeError(
                    obj_type, version=self.version, suggestion=closest_name(obj_type, self._schema.object_types)
                )
            # The type's schema, not the object's: a hand-built object has none of its own.
            refuse_name_for_nameless_type(resolved_obj_type, obj.name, obj_schema)
            if obj_schema.get("maxProperties") == 1:
                self._reject_second_singleton(resolved_obj_type)
            self._refuse_fields_of_existing(obj, resolved_obj_type, pc)
            if resolved_obj_type != obj_type:
                # Canonical before validation, which looks the type up by its exact spelling.
                object.__setattr__(obj, "_type", resolved_obj_type)
            if validate:
                errors = validate_object(obj, self._schema)
                if errors:
                    raise ValidationFailedError(errors)
        return self._attach(obj)

    def _refuse_fields_of_existing(self, obj: IDFObject, obj_type: str, pc: ParsingCache) -> None:
        """Refuse an existing object whose fields this document cannot store as *obj_type*'s.

        Raises:
            ValueError: If it carries another EnergyPlus release's field list.
            InvalidFieldError: If it has a key the type does not name, as ``add()`` refuses one.
        """
        field_order = object.__getattribute__(obj, "_field_order")
        if field_order is not None and tuple(field_order) not in (pc.field_names, pc.all_field_names):
            # A copy from another release keeps that release's field list, and the IDF
            # writer would lay its values out by it: shifted, where a field was added.
            msg = (
                f"{obj_type} {obj.name!r} carries the fields of another EnergyPlus release "
                f"than this document's {self.version}; migrate its document first, or create it here "
                f"with doc.add({obj_type!r}, ...)"
            )
            raise ValueError(msg)
        refuse_unknown_fields_for_add(obj, pc)
        if field_order is None:
            # Built by hand, without its type's field list, which the check above reads.
            unknown = [key for key in obj.data if key not in pc.known_keys and key != pc.ext_wrapper_key]
            if unknown:
                refused = [RefusedEntry(key, "unknown", f"not a field of {obj_type}") for key in unknown]
                obj._refuse(refused, "add")  # pyright: ignore[reportPrivateUsage]

    def _refuse_held_object(self, obj: IDFObject) -> None:
        """Refuse an object a document already holds: filing it again would put it in two places.

        Raises:
            DuplicateObjectError: If this document holds *obj* (a named one is also refused by
                name when filed; a nameless one would otherwise be filed twice).
            ValueError: If another document holds it; add a copy of it instead.
        """
        holder = object.__getattribute__(obj, "_document")
        if not isinstance(holder, IDFDocument):
            return
        holder_doc = cast("IDFDocument[Any]", holder)
        if not holder_doc._holds_object(obj):  # pyright: ignore[reportPrivateUsage]
            return
        if holder_doc is self:
            raise DuplicateObjectError(obj.obj_type, obj.name)
        msg = (
            f"{obj.obj_type} {obj.name!r} belongs to another document; add a copy of it: doc.add_object(obj.copy()), "
            "or remove it from that document first"
        )
        raise ValueError(msg)

    def _holds_object(self, obj: IDFObject) -> bool:
        """Whether this document's collection for *obj*'s type holds *obj* itself."""
        existing_type = self._find_existing_collection_type(obj.obj_type)
        if existing_type is None:
            return False
        collection = self._collections[existing_type]
        if obj.name:
            return collection.by_name.get(obj.name.upper()) is obj
        return any(item is obj for item in collection)

    def _attach(self, obj: IDFObject) -> IDFObject:
        """File an existing object, unvalidated: ``add_object(obj, validate=False)`` and eppy's ``addidfobject``.

        Keeps ``_version`` in sync when a ``Version`` object is added. In a document that
        normalizes choices (the default), the object's choice values are rewritten in the
        spelling its schema declares, as ``add()`` stores them, so an object built elsewhere or
        copied from a document that opted out holds what its ``Literal`` types say.
        """
        result = self._adopt(obj)
        if obj.obj_type.upper().startswith("SCHEDULE"):
            self._schedules_cache = None
        # Rewritten only once the object is accepted: a refused one (a duplicate name) stays as
        # it was, in the document it came from. A rewrite is a change, so it is recorded as one.
        if self.normalize_choices and self._schema is not None:
            pc = self._schema.get_parsing_cache(obj.obj_type)
            if pc is not None:
                before = dict(obj.data)
                canonicalize_choices(obj.data, pc)
                if obj.data != before:
                    obj._bump_version()  # pyright: ignore[reportPrivateUsage]
        return result

    def _adopt(self, obj: IDFObject) -> IDFObject:
        """File *obj* as [_attach][idfkit.document.IDFDocument._attach] does, with its values taken as they are.

        For objects already in this document's spelling: the parsers', which normalize while
        they read, and the twins [copy][idfkit.document.IDFDocument.copy] makes of a document with the same setting.
        """
        # A loader leaves a nameless object's name empty; a hand-built one may not.
        refuse_name_for_nameless_type(obj.obj_type, obj.name, object.__getattribute__(obj, "_schema"))
        # Filed first: a duplicate name is refused there, and a refused object must not be left
        # linked to this document, where renaming it would rewrite the real object's references.
        self._collection_for_write(obj.obj_type)._append(obj)  # pyright: ignore[reportPrivateUsage]
        object.__setattr__(obj, "_document", self)

        if object.__getattribute__(obj, "_ref_fields") is None and self._schema:
            object.__setattr__(
                obj,
                "_ref_fields",
                self._compute_ref_fields(self._schema, obj.obj_type),
            )

        self._index_object_references(obj)
        if obj.obj_type.upper() == "VERSION":
            vi = obj.data.get("version_identifier")
            if isinstance(vi, str) and vi.strip():
                with contextlib.suppress(ValueError, IndexError):
                    self._version = _parse_version_identifier(vi)
        return obj

    def remove(self, obj: IDFObject) -> None:
        """Remove an object from the document.

        The object leaves its collection, the reference graph and the preserved formatting, so
        ``get_referencing()`` no longer reports it, and it is unlinked from the document, so
        renaming it afterwards edits nothing here. Objects that name it keep the name: rename or
        clear those fields yourself. An object the document does not hold is ignored.
        ``doc[obj_type].remove(obj)`` does the same. This replaces eppy's ``removeidfobject``,
        which still works.

        Examples:
            >>> from idfkit import new_document
            >>> model = new_document()
            >>> zone = model.add("Zone", "Core_ZN")
            >>> model.remove(zone)
            >>> len(model["Zone"])
            0
        """
        # Resolved, not a raw dict hit: ``attach``-style callers file an object
        # under the schema's spelling, so a mis-cased ``obj.obj_type`` would
        # look in a collection that does not exist and leave the object in the
        # document while reporting it removed.
        collection = self._lookup_collection(obj.obj_type)
        if not any(item is obj for item in collection):
            return
        self._remove_from(collection, obj)

    def _remove_from(self, collection: IDFCollection[Any], obj: IDFObject) -> None:
        """Remove *obj* from *collection*, the reference graph and the CST.

        The body of [remove][idfkit.document.IDFDocument.remove], and what
        [IDFCollection.remove][idfkit.objects.IDFCollection.remove] calls for a collection of
        this document.
        """
        obj_type = obj.obj_type
        collection._discard(obj)  # pyright: ignore[reportPrivateUsage]

        # Remove from reference graph
        self._references.unregister(obj)

        # Detach from CST so the object can be garbage-collected
        if self._cst is not None:
            for node in self._cst.nodes:
                if node.obj is obj:
                    node.obj = None
                    node.text = ""
                    break

        # Unlink it, so renaming it afterwards no longer edits the objects that still name it here
        if object.__getattribute__(obj, "_document") is self:
            object.__setattr__(obj, "_document", None)

        # Invalidate caches
        if obj_type.upper().startswith("SCHEDULE"):
            self._schedules_cache = None

        logger.debug("Removed %s '%s'", obj_type, obj.name)

    def rename(self, obj_type: str, old_name: str, new_name: str) -> None:
        """
        Rename an object and update all references.

        All objects that reference the old name are automatically updated
        to point to the new name via the reference graph.

        Args:
            obj_type: Object type
            old_name: Current name
            new_name: New name

        Examples:
            Rename a zone -- all referencing surfaces, people, lights,
            etc. are updated automatically via the reference graph:

            >>> from idfkit import new_document
            >>> model = new_document()
            >>> model.add("Zone", "THERMAL ZONE 1")  # doctest: +ELLIPSIS
            Zone('THERMAL ZONE 1')
            >>> model.rename("Zone", "THERMAL ZONE 1", "Perimeter_ZN_South")
            >>> model.getobject("Zone", "THERMAL ZONE 1") is None
            True
            >>> model.getobject("Zone", "Perimeter_ZN_South").name
            'Perimeter_ZN_South'
        """
        # Read here, not through getobject(), so a misspelt type is reported at the caller's line.
        collection = self._read_collection(obj_type, stacklevel=2)
        obj = collection.get(old_name)
        if not obj:
            raise object_not_found(collection, old_name)

        # Setting the name triggers _set_name -> _on_name_change which handles
        # collection index, referencing objects, and graph updates.
        obj.name = new_name

    # -------------------------------------------------------------------------
    # Reference Graph
    # -------------------------------------------------------------------------

    @staticmethod
    def _compute_ref_fields(schema: EpJSONSchema, obj_type: str) -> frozenset[str]:
        """Return frozenset of reference field names (python-style) for an object type."""
        pc = schema.get_parsing_cache(obj_type)
        if pc is not None:
            return pc.ref_fields
        field_names = schema.get_field_names(obj_type)
        return frozenset(f for f in field_names if schema.is_reference_field(obj_type, f))

    def notify_name_change(self, obj: IDFObject, old_name: str, new_name: str) -> None:
        """Called by IDFObject._set_name when a name changes."""
        # 1. Update collection index
        obj_type = obj.obj_type
        collection = self._lookup_collection(obj_type)
        old_key = old_name.upper()
        if old_key in collection.by_name:
            del collection.by_name[old_key]
        if new_name:
            collection.by_name[new_name.upper()] = obj

        # 2. Update referencing objects' _data directly (bypass _set_field to avoid recursion).
        #    An edge carrying a group index points inside an extensible group, so the value to
        #    rewrite is in the wrapper array rather than at the top level of _data.
        #    Only fields that can point at this object's type follow it: a Material and a
        #    Construction may share a name, and a surface's construction field must keep naming
        #    the Construction when the Material is renamed.
        referencing = self._rename_edges(obj_type, old_name)
        for ref_obj, field_name, group_index in referencing:
            slot = self._rename_slot(ref_obj, field_name, group_index)
            if slot is None:
                continue
            current = slot.get(field_name, "")
            if isinstance(current, str) and current.upper() == old_name.upper():
                slot[field_name] = new_name
                object.__setattr__(ref_obj, "_source_text", None)

        # 3. Update graph indexes
        self._references.rename_target(old_name, new_name, referencing)

        # 4. Invalidate schedules cache if needed
        if obj_type.upper().startswith("SCHEDULE"):
            self._schedules_cache = None

        logger.debug(
            "Renamed %s '%s' -> '%s' (updated %d referencing objects)",
            obj_type,
            old_name,
            new_name,
            len(referencing),
        )

    def _rename_edges(self, obj_type: str, old_name: str) -> set[tuple[IDFObject, str, int | None]]:
        """The reference edges to *old_name* that point at the renamed object of *obj_type*.

        Two objects of different types may share a name: a single-layer Construction is often named
        like its Material. A field accepts names from the reference lists in its ``object_list``,
        and follows the rename when *obj_type*'s name is in one of them. A field whose lists are
        merely akin to *obj_type* (see [ReferenceKin][idfkit.schema.ReferenceKin]) follows it too,
        unless another object of that name is in the field's lists. Any other field points at a
        different object and is left alone. Without a schema every edge to the name follows.
        """
        edges = self._references.get_referencing_edges(old_name)
        schema = self._schema
        if schema is None or not edges:
            return edges
        provided = set(schema.get_name_reference_lists(obj_type))
        while True:
            kept, follows = self._edges_following(schema, edges, obj_type, old_name, provided)
            # A field that follows the rename and also carries ``reference`` re-declares the name
            # into further lists (an HVACTemplate zone's zone_name fills the template's zone list),
            # and fields pointing into those lists name the same object, so they follow too.
            contributed: set[str] = set()
            for key in follows:
                contributed.update(schema.get_reference_field_contributed_lists(*key))
            if contributed <= provided:
                return kept
            provided |= contributed

    def _edges_following(
        self,
        schema: EpJSONSchema,
        edges: set[tuple[IDFObject, str, int | None]],
        obj_type: str,
        old_name: str,
        provided: set[str],
    ) -> tuple[set[tuple[IDFObject, str, int | None]], set[tuple[str, str]]]:
        """The edges whose field takes a name from *provided*, or is akin to *obj_type*, and those fields."""
        # Reference lists given by other objects that carry the same name, read on first need.
        others: set[str] | None = None
        follows: dict[tuple[str, str], bool] = {}
        kept: set[tuple[IDFObject, str, int | None]] = set()
        for edge in edges:
            ref_obj, field_name, _ = edge
            key = (ref_obj.obj_type, field_name)
            ok = follows.get(key)
            if ok is None:
                lists = schema.get_reference_field_object_list(ref_obj.obj_type, field_name)
                if lists is None or not provided.isdisjoint(lists):
                    ok = True
                else:
                    if others is None:
                        others = self._name_reference_lists_of(old_name, besides=obj_type)
                    ok = others.isdisjoint(lists) and schema.get_reference_kin(lists).admits(obj_type, provided)
                follows[key] = ok
            if ok:
                kept.add(edge)
        return kept, {key for key, ok in follows.items() if ok}

    def _name_reference_lists_of(self, name: str, *, besides: str) -> set[str]:
        """The reference lists the objects named *name*, other than those of type *besides*, are in."""
        schema = self._schema
        lists: set[str] = set()
        if schema is None:
            return lists
        for other_type, collection in self._collections.items():
            if other_type != besides and name in collection:
                lists |= schema.get_name_reference_lists(other_type)
        return lists

    def _rename_slot(self, ref_obj: IDFObject, field_name: str, group_index: int | None) -> dict[str, Any] | None:
        """Return the dict holding *field_name* for a reference edge, or None if it is gone."""
        if group_index is None:
            return ref_obj.data
        wrapper_key, _ = self._extensible_ref_fields(ref_obj)
        if wrapper_key is None:
            return None
        groups = ref_obj.data.get(wrapper_key)
        if not isinstance(groups, list) or group_index >= len(cast("list[Any]", groups)):
            return None
        group = cast("list[Any]", groups)[group_index]
        return cast("dict[str, Any]", group) if isinstance(group, dict) else None

    def notify_reference_change(self, obj: IDFObject, field_name: str, old_value: Any, new_value: Any) -> None:
        """Called by IDFObject._set_field when a reference field changes."""
        old_str = old_value if isinstance(old_value, str) else None
        new_str = new_value if isinstance(new_value, str) else None
        self._references.update_reference(obj, field_name, old_str, new_str)

    def _index_object_references(self, obj: IDFObject) -> None:
        """Index all references in an object using pre-computed ref_fields."""
        # Fast path: use pre-computed ref_fields from parser / _ParsingCache
        ref_fields: frozenset[str] | None = object.__getattribute__(obj, "_ref_fields")
        if ref_fields is not None:
            data = obj.data
            register = self._references.register
            for field_name in ref_fields:
                value = data.get(field_name)
                if value and isinstance(value, str) and value.strip():
                    register(obj, field_name, value)
            self._index_extensible_references(obj)
            return

        # Fallback for objects without pre-computed ref_fields
        if not self._schema:
            return
        obj_type = obj.obj_type
        field_names = self._schema.get_field_names(obj_type)
        for field_name in field_names:
            if self._schema.is_reference_field(obj_type, field_name):
                value = obj.data.get(field_name)
                if value and isinstance(value, str) and value.strip():
                    self._references.register(obj, field_name, value)
        self._index_extensible_references(obj)

    def _index_extensible_references(self, obj: IDFObject) -> None:
        """Index the reference fields that live inside an object's extensible groups.

        A reference field is not always positional. Ninety of them in the 26.1.0 schema sit
        inside an extensible group instead -- ``Schedule:Week:Compact.schedule_day_name``,
        ``Schedule:Year.schedule_week_name``, ``SpaceList.space_name`` among them -- where the
        value lives in ``obj.data[wrapper_key][i][field]`` rather than ``obj.data[field]``.
        Indexing only the top level leaves those pointers invisible to every dependency query
        and to the dangling-reference check.
        """
        wrapper_key, ext_ref_fields = self._extensible_ref_fields(obj)
        if wrapper_key is None or not ext_ref_fields:
            return
        self._references.reindex_extensible(obj, wrapper_key, ext_ref_fields)

    def _extensible_ref_fields(self, obj: IDFObject) -> tuple[str | None, frozenset[str]]:
        """Return an object's extensible wrapper key and the reference fields inside a group."""
        wrapper_key: str | None = object.__getattribute__(obj, "_wrapper_key")
        ref_fields: frozenset[str] | None = object.__getattribute__(obj, "_ref_fields")
        extensibles: frozenset[str] = object.__getattribute__(obj, "_extensibles")
        if ref_fields is None or wrapper_key is None:
            # Objects built without the parser's pre-computed metadata: fall back to the schema.
            if not self._schema:
                return (None, frozenset())
            cache = self._schema.get_parsing_cache(obj.obj_type)
            if cache is None:
                return (None, frozenset())
            wrapper_key = cache.ext_wrapper_key
            ref_fields = cache.ref_fields
            extensibles = frozenset(cache.ext_field_names)
        # ref_fields holds both positional and extensible-inner reference field names; the
        # extensible ones are exactly those that are also declared extensible.
        return (wrapper_key, ref_fields & extensibles)

    def get_referencing(self, name: str) -> set[IDFObject]:
        """Get all objects that reference a given name.

        Uses the reference graph for O(1) lookup.  This is the primary
        way to find all surfaces in a zone, all objects using a schedule,
        or all surfaces assigned to a construction.

        The objects come back as plain ``IDFObject``, of whatever types refer
        to *name*.  When you want one type, ask its collection instead:
        ``model["BuildingSurface:Detailed"].referencing(name)`` does the same
        lookup, keeps that type, and is typed as its objects (see
        [IDFCollection.referencing][idfkit.objects.IDFCollection.referencing]).

        Examples:
            Find every surface that belongs to a zone:

            >>> from idfkit import new_document
            >>> model = new_document()
            >>> model.add("Zone", "Perimeter_ZN_1")  # doctest: +ELLIPSIS
            Zone('Perimeter_ZN_1')
            >>> model.add("BuildingSurface:Detailed", "South_Wall",
            ...     surface_type="Wall", construction_name="",
            ...     zone_name="Perimeter_ZN_1",
            ...     outside_boundary_condition="Outdoors",
            ...     sun_exposure="SunExposed", wind_exposure="WindExposed",
            ...     validate=False)  # doctest: +ELLIPSIS
            BuildingSurface:Detailed('South_Wall')
            >>> refs = model.get_referencing("Perimeter_ZN_1")
            >>> len(refs)
            1
        """
        return self._references.get_referencing(name)

    def get_references(self, obj: IDFObject) -> set[str]:
        """Get all names that an object references.

        Useful for understanding the dependency chain of a surface
        (which zone and construction does it point to?).

        Examples:
            Inspect what a wall surface depends on:

            >>> from idfkit import new_document
            >>> model = new_document()
            >>> model.add("Zone", "Perimeter_ZN_1")  # doctest: +ELLIPSIS
            Zone('Perimeter_ZN_1')
            >>> wall = model.add("BuildingSurface:Detailed", "South_Wall",
            ...     surface_type="Wall", construction_name="",
            ...     zone_name="Perimeter_ZN_1",
            ...     outside_boundary_condition="Outdoors",
            ...     sun_exposure="SunExposed", wind_exposure="WindExposed",
            ...     validate=False)
            >>> refs = model.get_references(wall)
            >>> "PERIMETER_ZN_1" in refs
            True
        """
        return self._references.get_references(obj)

    # -------------------------------------------------------------------------
    # Schedules (common access pattern)
    # -------------------------------------------------------------------------

    @property
    def schedules_dict(self) -> dict[str, IDFObject]:
        """
        Get dict mapping schedule names to schedule objects.

        This is a cached property for fast schedule lookup.
        """
        if self._schedules_cache is None:
            self._schedules_cache = self._build_schedules_dict()
        return self._schedules_cache

    def _build_schedules_dict(self) -> dict[str, IDFObject]:
        """Build the schedules lookup dict."""
        schedules: dict[str, IDFObject] = {}
        schedule_types = [
            "Schedule:Year",
            "Schedule:Compact",
            "Schedule:File",
            "Schedule:Constant",
            "Schedule:Day:Hourly",
            "Schedule:Day:Interval",
            "Schedule:Day:List",
            "Schedule:Week:Daily",
            "Schedule:Week:Compact",
        ]

        for sched_type in schedule_types:
            if sched_type in self._collections:
                for sched in self._collections[sched_type]:
                    if sched.name:
                        schedules[sched.name.upper()] = sched

        return schedules

    def get_schedule(self, name: str) -> IDFObject | None:
        """Get a schedule by name (case-insensitive)."""
        return self.schedules_dict.get(name.upper())

    def get_used_schedules(self) -> set[str]:
        """
        Get names of schedules actually used in the model.

        Uses the reference graph for O(1) lookup per schedule.
        """
        used: set[str] = set()
        for name in self.schedules_dict:
            if self._references.is_referenced(name):
                used.add(name)
        return used

    # -------------------------------------------------------------------------
    # Zone Surfaces (common access pattern)
    # -------------------------------------------------------------------------

    def get_zone_surfaces(self, zone_name: str) -> list[IDFObject]:
        """Get the heat-transfer surfaces that belong to a zone.

        A surface belongs to a zone when its own ``zone_name`` field names it. The surface types
        come from the schema: every type whose name provides the ``SurfaceNames`` reference list,
        which is ``BuildingSurface:Detailed``, ``Wall:Detailed``, ``Floor:Detailed``,
        ``RoofCeiling:Detailed`` and the simple surfaces (``Wall:Exterior``, ``Roof``,
        ``Floor:GroundContact``, ...).

        Other objects that name the zone are not returned: loads such as ``Lights`` or
        ``People``, equipment connections, and a surface in another zone whose
        ``outside_boundary_condition_object`` is this zone. Neither are fenestration, which
        names its host surface rather than the zone, and ``InternalMass``, which the schema
        does not list as a ``SurfaceNames`` provider. Use
        [get_referencing][idfkit.document.IDFDocument.get_referencing] for every object that
        names the zone.

        The lookup goes through the reference graph, so its cost does not grow with the
        size of the model. The order of the returned list is not specified.

        Examples:
            >>> from idfkit import new_document
            >>> model = new_document()
            >>> model.add("Zone", "Office")  # doctest: +ELLIPSIS
            Zone('Office')
            >>> model.add("BuildingSurface:Detailed", "Office_Floor",
            ...     surface_type="Floor", construction_name="", zone_name="Office",
            ...     outside_boundary_condition="Ground", validate=False)  # doctest: +ELLIPSIS
            BuildingSurface:Detailed('Office_Floor')
            >>> model.add("Lights", "Office_Lights",
            ...     zone_or_zonelist_or_space_or_spacelist_name="Office",
            ...     validate=False)  # doctest: +ELLIPSIS
            Lights('Office_Lights')
            >>> model.get_zone_surfaces("Office")
            [BuildingSurface:Detailed('Office_Floor')]
        """
        if self._schema is None:
            return []
        # Upper-cased, because addidfobject keeps an object's type as the caller spelled it.
        surface_types = _surface_types_upper(self._schema)
        return [
            obj
            for obj, field_name in self._references.get_referencing_with_fields(zone_name)
            if field_name == "zone_name" and obj.obj_type.upper() in surface_types
        ]

    # -------------------------------------------------------------------------
    # Iteration
    # -------------------------------------------------------------------------

    @property
    def all_objects(self) -> Iterator[IDFObject]:
        """Iterate over all objects in the document."""
        for collection in self._collections.values():
            yield from collection

    def changed_objects(self) -> Iterator[IDFObject]:
        """Every object a preserving write will write afresh rather than reproduce.

        Empty for a document read with ``preserve_formatting=True`` and not edited since. Every
        object for a document read without it, because there is nothing to reproduce.

        [raw_text][idfkit.document.IDFDocument.raw_text] answers whether a write will preserve at all. This answers how
        many objects it will REWRITE, and it is the part a consumer cannot work out for itself: a rename
        clears the record on every object that referred to the renamed one, so counting from your
        own edit log reports one where the answer is nine.

        **It is not "everything that will differ", and a removal is the case that separates the
        two.** An object removed from the document is no longer in it to be yielded, so this can
        return nothing for a write that changes the file. A consumer treating an empty result as
        "the file is unchanged" would be wrong on every removal. To ask whether the file will
        differ at all, compare the write with [raw_text][idfkit.document.IDFDocument.raw_text]; ask this for how much of
        it is being written afresh.

        [IDFObject.source_text][idfkit.objects.IDFObject.source_text] is the same record read one object at a time, and
        it is the retained TEXT rather than a flag: a reader has to know that HAVING text means unchanged.
        This asks the question directly.

        Examples:
            >>> from idfkit import new_document
            >>> model = new_document()
            >>> zone = model.add("Zone", "Perimeter_ZN_1")
            >>> nothing_was_read = list(model.changed_objects()) == list(model.all_objects)
            >>> nothing_was_read  # so every object is one a write has to build
            True
        """
        for obj in self.all_objects:
            if obj.source_text is None:
                yield obj

    def region_of(self, obj: IDFObject) -> SourceSpan | None:
        """Where *obj*'s characters sit in [raw_text][idfkit.document.IDFDocument.raw_text], or ``None`` if they sit
        nowhere.

        ``None`` for an object added since the read and for a document read without
        ``preserve_formatting=True``.

        This is what makes [changed_objects][idfkit.document.IDFDocument.changed_objects] usable. Turning an edit into
        the smallest possible change to a file takes three things: WHICH objects will be rewritten, WHAT text
        each becomes, and WHERE the old one was. Without the third a consumer has to write the whole
        file and compare, which is the work [changed_objects][idfkit.document.IDFDocument.changed_objects] exists to
        avoid.

        The range is where the object WAS, and stays answerable after it changes. That is the case
        it is for: the objects worth locating are the ones being rewritten.

        **Where the replacement text comes from is not settled here.** A preserving write hands the
        formatter the object's own source, so text produced any other way differs from what
        [write_idf][idfkit.writers.write_idf] would have produced for the same object: the author's
        units and notes come back as generated labels. A consumer that needs the two to agree takes
        the whole file from ``write_idf``. That gap is open, and it is recorded rather than papered
        over.

        The end of the range excludes whatever separated this object from the next, because that is
        what a preserving write leaves in place. It INCLUDES a comment on the terminator's own line,
        which is the last field's comment and is rewritten with it.

        Offsets rather than a line and column: a consumer wanting the rendering has the text to
        compute it from, while going the other way costs a scan.
        """
        found = self._anchored().get(obj)
        return None if found is None else found[0]

    def _anchored(self) -> dict[IDFObject, tuple[SourceSpan, CSTNode]]:
        """Every anchored object's span and its node, keyed by the object and built once.

        One pass, because both accessors want the same walk: [region_of][idfkit.document.IDFDocument.region_of] wants
        the span and [render_object][idfkit.document.IDFDocument.render_object] wants the node's text. Each doing its
        own scan made the loop both their docstrings recommend, over every changed object, quadratic in the size of the
        file.

        Safe to keep, because the tree does not change after the read. An object added since is
        absent from it, which is the answer both accessors owe for one.

        Keyed by the object rather than by its ``id()``. The two mean the same lookup, because an
        [IDFObject][idfkit.objects.IDFObject] hashes by identity, but they differ under a copy: ``pickle`` and
        ``copy.deepcopy`` rebuild a dict by re-inserting its keys, so this index comes back keyed by
        the copied objects and keeps answering, where one keyed by the originals' ``id()`` would come
        back populated and miss on every lookup (#217).
        """
        if self._spans is None:
            spans: dict[IDFObject, tuple[SourceSpan, CSTNode]] = {}
            offset = 0
            for node in self._cst.nodes if self._cst is not None else ():
                if node.obj is not None:
                    # The body alone. What separates this object from the next is not part of what
                    # a rewrite replaces, and `CSTNode` draws that line once for everyone.
                    spans[node.obj] = (SourceSpan(offset, offset + node.body_length), node)
                offset += len(node.text)
            self._spans = spans
        return self._spans

    def render_object(self, obj: IDFObject, *, field_comments: FieldComments = "preserve") -> str | None:
        """*obj*, rendered exactly as a preserving write would render it.

        The text that belongs in the range [region_of][idfkit.document.IDFDocument.region_of] returns, so the two
        compose into an edit that leaves the file where [write_idf][idfkit.writers.write_idf] would have left it.
        ``None`` for an object the retained source does not hold, which is the same set
        [region_of][idfkit.document.IDFDocument.region_of] declines.

        [format_object][idfkit.writers.IDFWriter.format_object] is not this, and that is the reason this
        exists. A preserving write hands the formatter the object's own source text, so a caller
        who does not have that text gets the author's units and notes back as generated labels:
        ``!- North Axis {deg}`` becomes ``!- North Axis``. That is a unit lost from an engineering
        model by an editor asked to save a file, and no docstring is a good enough guard against it.

        *field_comments* is the only option, because it is the only one a preserving write honours.
        ``indent``, ``comment_column``, ``ordering`` and ``version_first`` are refused by
        ``write_idf`` alongside ``preserve_formatting``, and an ``output_type`` other than
        ``"standard"`` takes precedence over preservation and sends the whole document down the
        formatting path. Accepting any of them here would render one object on terms the surrounding
        file was not written on, which is the divergence this method exists to prevent.

        No trailing line break: the range this fills ends at the terminator, or at the comment on
        that line, and what follows separates one object from the next, which a write leaves alone.
        """
        # Local, because writers imports this module.
        from .writers import render_cst_node

        found = self._anchored().get(obj)
        if found is None:
            return None
        # The cast is the generated stub, not a doubt about the type. `document.pyi` shadows this
        # module for a type checker, so the `IDFDocument` the writer is annotated with is the stub's
        # class while `self` here is the runtime one, and the two are not assignable in either
        # direction. Nothing outside this module hits it: every other caller reaches the writer
        # holding the stub's type already, which is why this is the first call from here to there.
        return render_cst_node(cast("Any", self), found[1], field_comments=field_comments)

    def objects_by_type(self) -> Iterator[tuple[str, IDFCollection[IDFObject]]]:
        """Iterate over (type, collection) pairs."""
        for obj_type, collection in self._collections.items():
            if collection:
                yield obj_type, collection

    # -------------------------------------------------------------------------
    # Expansion
    # -------------------------------------------------------------------------

    def expand(
        self,
        *,
        energyplus: EnergyPlusConfig | None = None,
        timeout: float = 120.0,
    ) -> IDFDocument[bool]:
        """Run the EnergyPlus *ExpandObjects* preprocessor on this document.

        This replaces ``HVACTemplate:*`` objects with their fully specified
        low-level HVAC equivalents and returns a **new** document.  The
        current document is not mutated.

        If the document contains no expandable objects, a copy with no
        ``filepath`` is returned immediately without invoking the preprocessor.

        Args:
            energyplus: Pre-configured EnergyPlus installation.  If ``None``,
                auto-discovery is used.
            timeout: Maximum time in seconds to wait for the preprocessor
                (default 120).

        Returns:
            A new [IDFDocument][idfkit.document.IDFDocument] with all template objects expanded.
            Its ``filepath`` is ``None``: save it to an explicit path.

        Raises:
            EnergyPlusNotFoundError: If no EnergyPlus installation is found.
            ExpandObjectsError: If the preprocessor fails.

        Examples:
            Expand HVACTemplate objects into low-level HVAC components
            so you can inspect or modify the resulting system:

                ```python
                model = load_idf("5ZoneAirCooled_HVACTemplate.idf")
                expanded = model.expand()
                for ideal in expanded["ZoneHVAC:IdealLoadsAirSystem"]:
                    print(ideal.name, ideal.cooling_limit)
                ```

            Point to a specific EnergyPlus installation:

                ```python
                from idfkit.simulation import find_energyplus
                ep = find_energyplus(version=(24, 1, 0))
                expanded = model.expand(energyplus=ep)
                ```
        """
        from .simulation.expand import expand_objects

        return expand_objects(self, energyplus=energyplus, timeout=timeout)  # type: ignore[reportArgumentType,reportReturnType]  # .pyi uses covariant Strict

    # -------------------------------------------------------------------------
    # Copying
    # -------------------------------------------------------------------------

    def copy(self) -> IDFDocument[bool]:
        """Create a deep copy of the document.

        The copy is independent -- modifying the copy does not affect
        the original.  Strict mode is preserved, and so is the source
        formatting of a ``preserve_formatting=True`` read: the copy writes
        the same bytes the original would, and [region_of][idfkit.document.IDFDocument.region_of] and
        [render_object][idfkit.document.IDFDocument.render_object] answer for its objects.

        ``copy.deepcopy`` and ``pickle`` give the same result through the
        default machinery: every slot of a document copies correctly on its
        own, and the schema travels by version (see
        ``EpJSONSchema.__reduce__``).
        A document pickled by an earlier release has no ``normalize_choices``
        slot, and reads it as ``False``.
        This method is the faster of the two, as it rebuilds the model
        object by object instead of walking every field through the memo.

        Examples:
            Create a copy for parametric comparison (e.g., testing
            different insulation strategies without altering the baseline):

            >>> from idfkit import new_document
            >>> baseline = new_document()
            >>> baseline.add("Zone", "Office")  # doctest: +ELLIPSIS
            Zone('Office')
            >>> variant = baseline.copy()
            >>> len(variant) == len(baseline)
            True
            >>> variant.add("Zone", "Server_Room")  # doctest: +ELLIPSIS
            Zone('Server_Room')
            >>> len(variant) == len(baseline) + 1
            True
        """
        new_doc: IDFDocument[bool] = IDFDocument(
            version=self._version,
            schema=self._schema,
            filepath=self.filepath,
            strict=self._strict,
            normalize_choices=self.normalize_choices,
        )
        new_doc._source_encoding = getattr(self, "_source_encoding", None)
        new_doc._source_newline = getattr(self, "_source_newline", None)

        # Keyed by the object: IDFObject hashes by identity, and the tree below needs
        # to find each original's twin.
        twins: dict[IDFObject, IDFObject] = {}
        carry_source = self._cst is not None
        for obj in self.all_objects:
            new_obj = obj.copy()
            if carry_source:
                # `IDFObject.copy` clears this because a copy is normally a new object. A twin in a
                # copied document is the object as read, and this is the writer's clean/dirty flag:
                # `None` would make a preserving write reformat every object the copy holds.
                object.__setattr__(new_obj, "_source_text", obj.source_text)
            # A twin already holds the spelling this document's setting gives, and the copy shares it.
            new_doc._adopt(new_obj)
            twins[obj] = new_obj

        # The tree ties to the original only through `node.obj`. Re-pointing each anchor at
        # its twin is the whole of carrying the formatting over; the text is shared, not
        # copied, as the tree does not change after the read. A node whose object was
        # removed keeps its `None` anchor and empty text.
        if self._cst is not None:
            new_doc._cst = DocumentCST(
                nodes=[
                    CSTNode(node.text, None if node.obj is None else twins.get(node.obj)) for node in self._cst.nodes
                ],
                encoding=self._cst.encoding,
            )
            new_doc._raw_text = self._raw_text
            new_doc._count_at_read = self._count_at_read

        return new_doc

    # -------------------------------------------------------------------------
    # String Representation
    # -------------------------------------------------------------------------

    def __repr__(self) -> str:
        version_str = f"{self.version[0]}.{self.version[1]}.{self.version[2]}"
        return f"IDFDocument(version={version_str}, objects={len(self)})"

    def __str__(self) -> str:
        lines = [repr(self), ""]
        for obj_type, collection in sorted(self._collections.items()):
            if collection:
                lines.append(f"  {obj_type}: {len(collection)} objects")
        return "\n".join(lines)


# Real members, which an attribute accessor can never reach because __getattr__ does not
# fire for them. Computed after the class body so dir() sees every one, and from the
# class rather than an instance, so it never runs an instance __dir__.
_RESERVED: frozenset[str] = frozenset(dir(IDFDocument))


class AnyIDFDocument(IDFDocument[Strict], metaclass=DocumentTypeMeta):
    """A document of any supported EnergyPlus version.

    For a type checker (``document.pyi``) this is the type every version's document is assignable to.
    At run time no document is created as one: ``isinstance`` holds for every
    [IDFDocument][idfkit.document.IDFDocument].
    """

    _energyplus_version = None


# The version-agnostic member of AnyIDFDocument in document.pyi; at run time the same stand-in.
IDFDocumentAllVersions = AnyIDFDocument
