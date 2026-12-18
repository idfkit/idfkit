"""Eppy-compatibility helpers for [IDFDocument][idfkit.document.IDFDocument].

This module contains methods that exist **solely** to ease migration from
`eppy <https://github.com/santoshphilip/eppy>`_.  For each method there is
a recommended idfkit alternative noted in the docstring.

The mixin is mixed into [IDFDocument][idfkit.document.IDFDocument] so that existing eppy code
continues to work without modification.  In a future release the mixin
may be deprecated and eventually removed.

To opt out early, avoid importing or calling any symbol from this module.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from .objects import object_not_found
from .writers import OutputType

if TYPE_CHECKING:
    from .objects import IDFCollection, IDFObject
    from .schema import EpJSONSchema
    from .simulation.result import SimulationResult


# ---------------------------------------------------------------------------
# _IDFObjectsView: case-insensitive dict-like wrapper
# ---------------------------------------------------------------------------


class _CollectionReader(Protocol):
    """``IDFDocument._read_collection``: a name-keyed read that warns for a type no release has."""

    def __call__(self, obj_type: str, *, stacklevel: int) -> IDFCollection[IDFObject]: ...


class _IDFObjectsView:
    """Case-insensitive view over document collections (eppy compatibility).

    Allows ``doc.idfobjects["ZONE"]`` to work the same as ``doc["Zone"]``.
    Membership (``"MATERIAL" in doc.idfobjects``) is true for every schema
    type, as in eppy; iteration, ``keys()``, ``values()`` and ``items()`` cover
    only the types the document holds.
    """

    __slots__ = ("_doc", "_read")

    def __init__(self, doc: EppyDocumentMixin, read: _CollectionReader) -> None:
        self._doc = doc
        # The document's own name-keyed read, so a misspelt type warns here as ``doc[...]`` does.
        self._read = read

    def __getitem__(self, key: str) -> IDFCollection[IDFObject]:
        # Document lookup is itself case-insensitive now, and resolves the type
        # name against the schema, so this view no longer carries its own scan:
        # one rule, in one place.
        return self._read(key, stacklevel=2)

    def __contains__(self, key: object) -> bool:
        """Whether *key* names an object type, in any case, as in eppy.

        eppy's ``idfobjects`` holds every type of the IDD, so a type with no
        objects is in it too; ``idfobjects[key]`` then reads an empty
        collection. A type the schema lacks is in the view only when the
        document holds objects of it.
        """
        if not isinstance(key, str):
            return False
        schema = self._doc.schema
        if schema is not None and schema.resolve_type_name(key) is not None:
            return True
        key_upper = key.upper()
        return any(obj_type.upper() == key_upper and len(c) > 0 for obj_type, c in self._doc.collections.items())

    def __iter__(self) -> Iterator[str]:
        return iter(self._doc.collections)

    def keys(self) -> list[str]:
        """Return the names of the object types the document holds, in the schema's spelling.

        Unlike eppy, whose ``idfobjects.keys()`` lists every IDD type in upper
        case, only types with a collection in the document are listed, so
        ``"ZONE" in view.keys()`` is ``False`` where ``"ZONE" in view`` is
        ``True``: test membership on the view itself.
        """
        return list(self._doc.collections.keys())

    def values(self) -> list[IDFCollection[IDFObject]]:
        """Return all collections."""
        return list(self._doc.collections.values())

    def items(self) -> list[tuple[str, IDFCollection[IDFObject]]]:
        """Return (type, collection) pairs."""
        return list(self._doc.collections.items())


# ---------------------------------------------------------------------------
# Mixin
# ---------------------------------------------------------------------------


class EppyDocumentMixin:
    """Eppy-compatibility methods for [IDFDocument][idfkit.document.IDFDocument].

    Mixed into [IDFDocument][idfkit.document.IDFDocument] automatically.  Each method documents
    the preferred idfkit API in a tip admonition.
    """

    __slots__ = ()

    # -- TYPE_CHECKING interface (attributes provided by IDFDocument) ---------
    if TYPE_CHECKING:
        _collections: dict[str, IDFCollection[IDFObject]]
        _schema: EpJSONSchema | None
        filepath: Path | None

        @property
        def collections(self) -> dict[str, IDFCollection[IDFObject]]: ...
        @property
        def schema(self) -> EpJSONSchema | None: ...
        def __getitem__(self, key: str) -> IDFCollection[IDFObject]: ...
        def add(
            self,
            obj_type: str,
            name: str = "",
            fields: dict[str, Any] | None = None,
            *,
            validate: bool = True,
            **kwargs: Any,
        ) -> IDFObject: ...
        def remove(self, obj: IDFObject) -> None: ...
        def _attach(self, obj: IDFObject) -> IDFObject: ...
        def _add(
            self,
            obj_type: str,
            name: str,
            field_data: dict[str, Any],
            validate: bool,
            adopt: IDFCollection[Any] | None,
            *,
            name_optional: bool = False,
        ) -> IDFObject: ...

        @staticmethod
        def _compute_ref_fields(schema: EpJSONSchema, obj_type: str) -> frozenset[str]: ...
        def _index_object_references(self, obj: IDFObject) -> None: ...
        def _collection_for_write(self, obj_type: str) -> IDFCollection[IDFObject]: ...
        def _read_collection(self, obj_type: str, *, stacklevel: int) -> IDFCollection[IDFObject]: ...

    # -- Object access -------------------------------------------------------

    @property
    def idfobjects(self) -> _IDFObjectsView:
        """Dict-like access to all object collections (eppy compatibility).

        Returns a case-insensitive view so ``idf.idfobjects["ZONE"]``
        continues to work.

        !!! tip
            Prefer bracket access for new code:

                ```python
                zones = doc["Zone"]
                zone = doc["Zone"]["Office"]
                ```
        """
        return _IDFObjectsView(self, self._read_collection)

    def getobject(self, obj_type: str, name: str) -> IDFObject | None:
        """Get a specific object by type and name (eppy compatibility).

        !!! tip
            Prefer bracket access for new code:

                ```python
                zone = doc["Zone"]["Office"]
                ```

        Args:
            obj_type: Object type (e.g., "Zone")
            name: Object name

        Returns:
            IDFObject or None if not found

        Examples:
            >>> from idfkit import new_document
            >>> model = new_document()
            >>> model.add("Zone", "Perimeter_ZN_1")  # doctest: +ELLIPSIS
            Zone('Perimeter_ZN_1')
            >>> model.getobject("Zone", "Perimeter_ZN_1").name
            'Perimeter_ZN_1'
            >>> model.getobject("Zone", "NonExistent") is None
            True
        """
        # Resolved the same way ``__getitem__`` resolves it, warning the same way
        # for a misspelt type: a raw dict hit would miss ``getobject("zone", ...)``
        # on a document whose collections are keyed by the schema's spelling.
        collection = self._read_collection(obj_type, stacklevel=2)
        if collection:
            return collection.get(name)
        return None

    def getiddgroupdict(self) -> dict[str, list[str]]:
        """Get dict mapping IDD group names to their object types (eppy compatibility).

        Uses actual schema group metadata when a schema is loaded, so the
        returned group names match those in the EnergyPlus IDD (e.g.
        ``"Thermal Zones and Surfaces"``).

        Returns:
            Dict of ``{group_name: [object_type, ...]}`` for every object
            type present in the document.

        Examples:
            >>> from idfkit import new_document
            >>> model = new_document()
            >>> model.add("Zone", "Office")  # doctest: +ELLIPSIS
            Zone('Office')
            >>> groups = model.getiddgroupdict()
            >>> "Office" not in groups  # groups are IDD group names, not object names
            True
        """
        groups: dict[str, list[str]] = {}
        for obj_type in self._collections:
            group: str | None = None
            if self._schema is not None:
                group = self._schema.get_group(obj_type)
            if group is None:
                group = "Miscellaneous"
            if group not in groups:
                groups[group] = []
            groups[group].append(obj_type)
        return groups

    # -- Object creation / mutation ------------------------------------------

    def newidfobject(self, obj_type: str, *, validate: bool = False, **kwargs: Any) -> IDFObject:
        """Create a new object (eppy compatibility).

        Provided for migration convenience, with eppy's semantics:

        - Field keywords take eppy's spelling as well as idfkit's: ``Specific_Heat=1400`` sets
          ``specific_heat``, as attribute assignment and [update][idfkit.document.IDFDocument.update]
          accept it. The ``Name`` keyword (any case) becomes the object's name. Without it the
          object is created nameless, as in eppy, to be named afterwards (``obj.Name = ...``).
        - The object is not validated when created, so the eppy idiom of creating a blank object
          and filling its fields one by one works. Pass ``validate=True`` to check it at once, as
          [add][idfkit.document.IDFDocument.add] does, or call ``doc.validate()`` once it is filled.
          A keyword that is not a field of the type is refused either way.

        !!! tip
            Prefer [add][idfkit.document.IDFDocument.add] for new code:

                ```python
                zone = doc.add("Zone", "Office", x_origin=0.0)
                ```

        Args:
            obj_type: Object type, in any case (``"MATERIAL"`` or ``"Material"``).
            validate: Validate the object against the schema before adding it (default ``False``).
            **kwargs: Field values, by eppy or idfkit field name.

        Raises:
            TypeError: If two keywords name the same field (``Thickness=`` and ``thickness=``).

        Examples:
            >>> from idfkit import new_document
            >>> model = new_document()
            >>> ins = model.newidfobject("MATERIAL", Name="Ins", Roughness="Rough", Thickness=0.1,
            ...     Conductivity=0.04, Density=30, Specific_Heat=1400)
            >>> ins.specific_heat
            1400
            >>> blank = model.newidfobject("MATERIAL")
            >>> blank.Name = "Board"
            >>> blank.Thickness = 0.0127
            >>> model.getobject("Material", "Board").thickness
            0.0127
        """
        from ._eppy_names import resolve_eppy_key
        from .objects import to_python_name

        pc = self._schema.get_parsing_cache(obj_type) if self._schema is not None else None
        name = ""
        named = False
        fields: dict[str, Any] = {}
        spelled: dict[str, str] = {}
        for key, value in kwargs.items():
            # A key already in idfkit's spelling is kept, so add() resolves it as it resolves any key:
            # to_python_name would turn ReportPeriod's `name_` field into the object's name.
            field = key if key.islower() and " " not in key else to_python_name(key)
            if pc is not None and field not in pc.known_keys:
                # eppy's punctuation-free spelling: Vertex_1_Xcoordinate is vertex_1_x_coordinate.
                field = resolve_eppy_key(field, pc.eppy_aliases, pc.ext_field_names) or field
            if field in spelled:
                msg = f"newidfobject() got {spelled[field]!r} and {key!r}, which name the same field {field!r}"
                raise TypeError(msg)
            spelled[field] = key
            if field == "name":
                name = value
                named = True
            else:
                fields[field] = value
        if not named:
            # eppy's idiom creates the object first and names it afterwards.
            return self._add(obj_type, "", fields, validate, None, name_optional=True)
        return self.add(obj_type, name, fields, validate=validate)

    def addidfobject(self, obj: IDFObject) -> IDFObject:
        """Add an existing IDFObject to the document, unchecked (eppy compatibility).

        !!! tip
            Prefer [add][idfkit.document.IDFDocument.add] for new code.
        """
        return self._attach(obj)

    def removeidfobject(self, obj: IDFObject) -> None:
        """Remove an object from the document (eppy compatibility).

        !!! tip
            Prefer [remove][idfkit.document.IDFDocument.remove]: ``doc.remove(obj)``.
        """
        self.remove(obj)

    def addidfobjects(self, objects: list[IDFObject]) -> list[IDFObject]:
        """Add multiple objects to the document (eppy compatibility).

        !!! tip
            Prefer calling [add][idfkit.document.IDFDocument.add] in a loop.
        """
        return [self.addidfobject(obj) for obj in objects]

    def popidfobject(self, obj_type: str, index: int) -> IDFObject:
        """Remove and return an object by type and index (eppy compatibility).

        !!! tip
            Prefer [remove][idfkit.document.IDFDocument.remove]
            with a direct object reference: ``doc.remove(obj)``.

        Args:
            obj_type: Object type (e.g. "Zone")
            index: Zero-based index within the collection

        Returns:
            The removed IDFObject

        Raises:
            IndexError: If the index is out of range
        """
        collection = self._read_collection(obj_type, stacklevel=2)
        obj = collection[index]
        self.removeidfobject(obj)
        return obj

    def removeidfobjects(self, objects: Sequence[IDFObject]) -> None:
        """Remove multiple objects from the document (eppy compatibility).

        !!! tip
            Call [remove][idfkit.document.IDFDocument.remove] in a loop: ``doc.remove(obj)``.
        """
        for obj in objects:
            self.removeidfobject(obj)

    def removeallidfobjects(self, obj_type: str) -> None:
        """Remove all objects of a given type from the document (eppy compatibility).

        !!! tip
            For new code, iterate and remove directly:

                ```python
                for obj in list(doc.get_collection(obj_type)):
                    doc.remove(obj)
                ```

        Args:
            obj_type: Object type to remove all instances of (e.g. ``"Zone"``).

        Examples:
            >>> from idfkit import new_document
            >>> model = new_document()
            >>> model.add("Zone", "A")  # doctest: +ELLIPSIS
            Zone('A')
            >>> model.add("Zone", "B")  # doctest: +ELLIPSIS
            Zone('B')
            >>> model.removeallidfobjects("Zone")
            >>> len(model["Zone"])
            0
        """
        for obj in list(self._read_collection(obj_type, stacklevel=2)):
            self.removeidfobject(obj)

    def copyidfobject(self, obj: IDFObject, new_name: str | None = None) -> IDFObject:
        """Create a copy of an object with optional new name (eppy compatibility).

        !!! tip
            Use ``obj.copy()`` to create a detached copy, then
            [addidfobject][] to add it.
        """
        new_obj = obj.copy()
        if new_name:
            new_obj.name = new_name
        return self.addidfobject(new_obj)

    def update(self, updates: dict[str, Any]) -> None:
        """Apply batch field updates using dot-separated key paths (eppy compatibility).

        Mirrors eppy's ``json_functions.updateidf`` for parametric
        sweeps and bulk modifications.

        Each key has the form ``"ObjectType.ObjectName.field_name"``
        and the value is the new field value.  The object must already
        exist in the document.

        !!! tip
            For new code, modify objects directly:

                ```python
                zone = doc["Zone"]["Office"]
                zone.x_origin = 10.0
                ```

        !!! note
            Object names containing literal dots are **not** supported
            because the separator is itself a dot.  For objects whose
            names may contain dots, modify fields directly via
            [getobject][] instead.

        Args:
            updates: Mapping of ``"Type.Name.field"`` -> new_value.

        Raises:
            KeyError: If the referenced object does not exist or the
                key format is invalid.

        Examples:
            Batch-update fields for parametric analysis -- for instance,
            sweep insulation thickness without touching the rest of the model:

            >>> from idfkit import new_document
            >>> model = new_document()
            >>> model.add("Material", "Insulation",
            ...     roughness="Rough", thickness=0.05,
            ...     conductivity=0.04, density=30.0, specific_heat=1500.0)  # doctest: +ELLIPSIS
            Material('Insulation')
            >>> model.update({"Material.Insulation.thickness": 0.1})
            >>> model.getobject("Material", "Insulation").thickness
            0.1
        """
        from .objects import to_python_name

        for dotted_key, value in updates.items():
            parts = dotted_key.split(".", 2)
            if len(parts) != 3:
                msg = f"Expected 'ObjectType.ObjectName.field_name', got '{dotted_key}'"
                raise KeyError(msg)
            obj_type, obj_name, field_name = parts
            collection = self._read_collection(obj_type, stacklevel=2)
            obj = collection.get(obj_name)
            if obj is None:
                raise object_not_found(collection, obj_name)
            # A schema key is kept as given: to_python_name would turn ReportPeriod's name_ field into
            # its name. Anything else is normalized, which keeps private slots out of reach.
            field_order = obj.field_order or ()
            setattr(obj, field_name if field_name in field_order else to_python_name(field_name), value)

    # -- Surfaces (common access pattern) ------------------------------------

    def getsurfaces(self, surface_type: str | None = None) -> list[IDFObject]:
        """Get building surfaces, optionally filtered by type (eppy compatibility).

        !!! tip
            Prefer filtering directly for new code:

                ```python
                walls = doc["BuildingSurface:Detailed"].filter(
                    lambda s: s.surface_type == "Wall"
                )
                ```

        Args:
            surface_type: Filter by surface type ("wall", "floor", "roof", "ceiling")

        Returns:
            List of surface objects

        Examples:
            Query the building envelope by surface type:

            >>> from idfkit import new_document
            >>> model = new_document()
            >>> model.add("BuildingSurface:Detailed", "South_Wall",
            ...     surface_type="Wall", construction_name="", zone_name="",
            ...     outside_boundary_condition="Outdoors",
            ...     sun_exposure="SunExposed", wind_exposure="WindExposed",
            ...     validate=False)  # doctest: +ELLIPSIS
            BuildingSurface:Detailed('South_Wall')
            >>> len(model.getsurfaces())
            1
            >>> len(model.getsurfaces("wall"))
            1
            >>> len(model.getsurfaces("floor"))
            0
        """
        surfaces: list[IDFObject] = list(self["BuildingSurface:Detailed"])

        if surface_type:
            surface_type_upper = surface_type.upper()
            surfaces = [s for s in surfaces if (getattr(s, "surface_type", None) or "").upper() == surface_type_upper]

        return surfaces

    # -- I/O -----------------------------------------------------------------

    def save(
        self,
        filepath: str | Path | None = None,
        encoding: str | None = None,
        output_type: OutputType = "standard",
    ) -> None:
        """Save the document to its current filepath (eppy compatibility).

        !!! tip
            Also the recommended idfkit API.  For format conversion, use
            [save_idf][idfkit.writers.save_idf] or
            [save_epjson][idfkit.writers.save_epjson] directly.

        Args:
            filepath: Explicit path override.  If ``None``, uses
                ``self.filepath``.
            encoding: Output encoding. ``None`` (the default) writes the encoding the file was
                read in, as [save_idf][idfkit.writers.save_idf] does.
            output_type: IDF formatting mode — ``"standard"`` (with field
                comments), ``"nocomment"``, or ``"compressed"`` (single-line).

        Raises:
            ValueError: If no filepath is set and none is provided.

        Warns:
            FormattingLossWarning: The document was loaded without
                ``preserve_formatting=True`` and the file it overwrites, the one it
                was read from, has ``!`` comments, which are dropped (the objects are
                re-sorted too). Load with ``preserve_formatting=True`` to keep them.

        Examples:
            Save a modified model back to its original IDF file:

                ```python
                model = load_idf("5ZoneAirCooled.idf")
                model.add("Zone", "Mech_Room")
                model.save()   # overwrites 5ZoneAirCooled.idf
                ```

            Save to a new path for archival:

                ```python
                model.save("5ZoneAirCooled_v2.idf")
                ```
        """
        from .writers import save_idf

        target = Path(filepath) if filepath else self.filepath
        if target is None:
            msg = "No filepath set - pass a path or use saveas()"
            raise ValueError(msg)
        save_idf(self, target, encoding=encoding, output_type=output_type)  # type: ignore[arg-type]
        self.filepath = target

    def saveas(
        self,
        filepath: str | Path,
        encoding: str | None = None,
        output_type: OutputType = "standard",
    ) -> None:
        """Save to a new path and update ``self.filepath`` (eppy compatibility).

        After saving, ``self.filepath`` is updated to the new path so
        subsequent [save][] calls write to it.

        !!! tip
            Also the recommended idfkit API.

        Args:
            filepath: Destination path.
            encoding: Output encoding.
            output_type: IDF formatting mode — ``"standard"`` (with field
                comments), ``"nocomment"``, or ``"compressed"`` (single-line).

        Examples:
            Save under a new name and continue editing there:

                ```python
                model = load_idf("Baseline.idf")
                model.saveas("HighInsulation_Variant.idf")
                model.save()   # now writes to HighInsulation_Variant.idf
                ```
        """
        from .writers import save_idf

        target = Path(filepath)
        save_idf(self, target, encoding=encoding, output_type=output_type)  # type: ignore[arg-type]
        self.filepath = target

    def savecopy(
        self,
        filepath: str | Path,
        encoding: str | None = None,
        output_type: OutputType = "standard",
    ) -> None:
        """Save a copy without changing ``self.filepath`` (eppy compatibility).

        Unlike [saveas][], the document's ``filepath`` remains
        unchanged.

        !!! tip
            Also the recommended idfkit API.

        Args:
            filepath: Destination path.
            encoding: Output encoding.
            output_type: IDF formatting mode — ``"standard"`` (with field
                comments), ``"nocomment"``, or ``"compressed"`` (single-line).

        Examples:
            Create a snapshot before running a parametric sweep:

                ```python
                model = load_idf("Baseline.idf")
                model.savecopy("Baseline_backup.idf")
                # ... modify model ...
                model.save()   # still writes to Baseline.idf
                ```
        """
        from .writers import save_idf

        save_idf(self, Path(filepath), encoding=encoding, output_type=output_type)  # type: ignore[arg-type]

    # -- Simulation ----------------------------------------------------------

    def run(
        self,
        weather: str | Path | None = None,
        **kwargs: Any,
    ) -> SimulationResult:
        """Run an EnergyPlus simulation (eppy-compatible convenience method).

        This is a thin wrapper around [idfkit.simulation.simulate][]
        provided for users migrating from eppy's ``idf.run()`` pattern. As
        eppy's ``run()`` does, it raises when EnergyPlus fails, where
        ``simulate()`` returns a result with ``success=False``.

        !!! tip
            For new code, prefer the standalone function:

                ```python
                from idfkit.simulation import simulate
                result = simulate(model, "weather.epw")
                ```

            It offers the same parameters and keeps simulation concerns
            separate from document manipulation.

        Args:
            weather: Path to the EPW weather file, or ``None`` for a
                design-day-only run without one (``design_day=True``). See
                [simulate][idfkit.simulation.simulate] for the models that
                still require a weather file.
            **kwargs: Forwarded to [simulate][idfkit.simulation.simulate]
                (e.g. ``output_dir``, ``annual``, ``design_day``,
                ``timeout``, ``energyplus``).

        Returns:
            [SimulationResult][idfkit.simulation.SimulationResult] of a
            successful run, with paths to all output files, error reports,
            and SQL queries.

        Raises:
            EnergyPlusNotFoundError: If no EnergyPlus installation is found.
            SimulationError: If the simulation fails (raised by
                [raise_for_status][idfkit.simulation.SimulationResult.raise_for_status]);
                its ``result`` holds the failed run, and its message quotes the
                fatal and first severe errors.

        Examples:
            Run a design-day simulation:

                ```python
                model = load_idf("5ZoneAirCooled.idf")
                result = model.run("weather.epw", design_day=True)
                print(result.errors.summary())
                ```
        """
        from .simulation import simulate

        return simulate(self, weather, **kwargs).raise_for_status()  # type: ignore[arg-type]
