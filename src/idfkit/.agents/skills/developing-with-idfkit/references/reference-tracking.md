# Reference tracking

EnergyPlus models are graphs of cross-references: a `BuildingSurface:Detailed.zone_name` points at a `Zone.name`, a `People.zone_or_zonelist_or_space_or_spacelist_name` points at a `Zone` or `ZoneList`, a `Branch` component name points at a coil. idfkit keeps a live `ReferenceGraph` of every reference and uses it for two superpowers — fast "what points at this?" queries, and automatic cascading renames.

## When to use

- You want to find every object that references a given name.
- You want to rename an object without leaving stale references behind.
- You're authoring HVAC loops, schedules, or zone lists where many objects share names.
- You're auditing a model and want to find dangling (unresolved) references.

## Quick start

```python
# Who points at this zone?
for obj in doc.get_referencing("Office"):
    print(obj.obj_type, obj.name)

# What does this People object reference?
people = doc["People"]["Office People"]
for target_name in doc.get_references(people):
    print(target_name)

# Rename — every reference updates automatically
doc["Zone"]["Office"].name = "Open_Office"
# or
doc.rename("Zone", "Office", "Open_Office")
```

## Core API

| Symbol | Purpose |
|---|---|
| `doc.get_referencing(name)` | All `IDFObject`s whose fields point at `name`, of every type, untyped. |
| `doc["Type"].referencing(name_or_obj)` | The objects of one type that point at a name (or object's name), typed as that type. |
| `doc.get_zone_surfaces(zone_name)` | Only the heat-transfer surfaces whose own `zone_name` is that zone (`BuildingSurface:Detailed`, `Wall:Exterior`, `Floor:Detailed`, ...). Not loads, equipment, fenestration, `InternalMass`, or another zone's surface that uses this zone as its outside boundary. |
| `doc.get_references(obj)` | All names referenced by `obj`'s fields. |
| `doc.rename(obj_type, old, new)` | Rename an object and cascade through every reference to it. A same-named object of another type keeps its references. |
| `obj.name = "new"` | Equivalent to `doc.rename(obj.obj_type, obj.name, "new")`. |
| `doc.rename_node(old, new)` | Rename an HVAC node in every node field and `NodeList` entry. Nodes are not in the graph. |
| `doc.references` | The underlying `ReferenceGraph` — use for advanced queries below. |
| `ReferenceGraph.get_referencing_with_fields(name)` | `set[(IDFObject, field_name)]` — same as above, with the originating field. |
| `ReferenceGraph.get_references_with_fields(obj)` | `set[(field_name, referenced_name)]` — what this object references and from which field. |
| `ReferenceGraph.is_referenced(name)` | Is anything pointing at this name? |
| `ReferenceGraph.get_dangling_references(valid_names)` | Iterator of `(obj, field, name)` for references to names not in the valid set. |
| `ReferenceGraph.iter_references()` | Iterator of `(obj, field, name)` for every reference, the name uppercased. |
| `ReferenceGraph.stats()` | `{registered_objects, distinct_targets, total_edges}` — sanity-check the graph. |

## How the graph stays in sync

idfkit registers references at three points:

1. **At parse time** — `parse_idf` / `parse_epjson` walks every reference field as it builds objects.
2. **On `add` / `addidfobject`** — `doc.add("People", ..., zone_or_zonelist_or_space_or_spacelist_name="Office")` registers the edge.
3. **On field mutation** — setting `obj.zone_or_zonelist_or_space_or_spacelist_name = "Office"` swaps the edge atomically.

`doc.removeidfobject(obj)` (or `doc[obj_type].remove(obj)`, which does the same) unregisters every edge originating from `obj`; edges pointing at its name stay, since those objects still name it. `obj.name = "new"` triggers `notify_name_change`, which rewrites the fields that point at `obj` and moves their edges to the new name.

The graph is keyed off **reference lists** declared in the EpJSON schema (e.g. `ZoneNames`, `ScheduleNames`, `BranchNames`). idfkit consults the schema to know which fields participate, so you never need to register edges manually.

## Finding what points at a name

```python
# Who points at "Office"?
referencing = doc.get_referencing("Office")
print(len(referencing))  # e.g. 8 (surfaces, people, lights, HVAC objects)

# With the originating field name
for obj, field in doc.references.get_referencing_with_fields("Office"):
    print(f"{obj.obj_type} '{obj.name}'.{field}")
```

This is the single most useful idfkit affordance when authoring loops or zone lists. If a surface's `zone_name` typo doesn't show up here, you know the wiring is broken before you simulate.

## Finding what points at a name, typed

`get_referencing` returns plain `IDFObject`s of every type, so their fields are unchecked. When you
want one type — a zone's surfaces, a surface's windows — ask that type's collection. It does the
same O(1) graph lookup, keeps only that type, and is typed as the collection's objects: the latest
release's class, the release's own class through `IDFDocumentV9_4` and the like, or
`AnyBuildingSurfaceDetailed` through `AnyIDFDocument`.

```python
# Ask the collection of the type you want: the same graph lookup, typed as that
# type's objects (for the document's release, or Any<Class> via AnyIDFDocument).
# Any reference field counts: a neighbour's interzone wall naming "Office" is included.
for surface in doc["BuildingSurface:Detailed"].referencing("Office"):
    print(surface.name, surface.zone_name, surface.construction_name)  # checked fields
    for window in doc["FenestrationSurface:Detailed"].referencing(surface):  # name or object
        print(" ", window.name, window.building_surface_name)
```

It takes a name or an object, matches names case-insensitively, and returns a `list` in no
particular order, each object once. It matches a name in any reference field, so
`referencing("Office")` also returns another zone's interzone wall whose
`outside_boundary_condition_object` is `"Office"`. For the surfaces that belong to a zone, use
`doc.get_zone_surfaces("Office")`, which keeps only those whose `zone_name` names it.

## Cascading renames

The canonical pattern. Set `obj.name` (or call `doc.rename`) and every reference updates:

```python
doc["Zone"]["Office"].name = "Open_Office"
# All fields across the document that pointed to "Office" now say "Open_Office":
#   BuildingSurface:Detailed.zone_name
#   People.zone_or_zonelist_or_space_or_spacelist_name
#   ZoneInfiltration:DesignFlowRate.zone_or_zonelist_or_space_or_spacelist_name
#   ...
```

Renaming an object that nothing references is also fine — it just updates the collection key.

Names are unique per type, not per model: a single-layer `Construction` is often named like its `Material`, and a `Zone` and a `Schedule` can both be `Office`. A rename rewrites only the fields whose `object_list` the renamed type's name belongs to (or a related type EnergyPlus also accepts there, such as a window in a `SurfaceNames` field), and the fields pointing into a list that a following field re-declares the name into (an `HVACTemplate:Zone:*`'s `zone_name` fills the template system's control-zone list). Renaming the Material leaves every surface's `construction_name` on the Construction:

```python
doc.constructions.add("Concrete", outside_layer="Concrete")  # named like its Material
doc["Material"]["Concrete"].name = "Concrete 200mm"
# Construction "Concrete".outside_layer is now "Concrete 200mm";
# every surface's construction_name still says "Concrete", the Construction.
```

## Node names are not references

HVAC node names (`air_inlet_node_name`, `setpoint_node_or_nodelist_name`, a `Branch` component's inlet and outlet nodes) are plain strings shared by the objects they join. No schema reference list covers them, so the graph has no edge for a node, `get_referencing(node)` returns nothing, and `doc.rename()` never reaches one. Rename a node with `doc.rename_node`:

```python
# Node names are strings, not references: the graph has no edge for them.
assert not doc.get_referencing("AHU-1 Supply Outlet Node")

# rename_node rewrites every node field and NodeList entry naming the node, all or nothing.
result = doc.rename_node("AHU-1 Supply Outlet Node", "AHU-1 Supply Air")
print(result.fields_updated, [key.name for key in result.objects])
```

It raises `KeyError` for a name no field uses, and `ValueError` for a new name that is empty, unchanged or already a node. `Output:Variable` key values are not rewritten. To ask who uses a node, see [hvac-topology.md](hvac-topology.md).

## Finding what an object references

```python
people = doc["People"]["Office People"]
for target_name in doc.get_references(people):
    print(target_name)
# 'Office'              (zone_or_zonelist_or_space_or_spacelist_name)
# 'Occupancy_Sched'     (number_of_people_schedule_name)
# 'Activity_Sched'      (activity_level_schedule_name)

# With field names
for field, target in doc.references.get_references_with_fields(people):
    print(field, "->", target)
```

## Auditing dangling references

After a bulk edit, scan for references that no longer resolve:

```python
all_names = {obj.name for obj in doc.all_objects if obj.name}
for obj, field, target in doc.references.get_dangling_references(all_names):
    print(f"{obj.obj_type} '{obj.name}'.{field} -> '{target}' (missing)")
```

For a richer pre-flight check, run `validate_document(doc, check_references=True)` — it reports the same broken edges as `E009` errors, and also a name that exists but is the wrong type for its field (a schedule field naming a Zone), which `get_dangling_references` cannot see. See [schema-and-validation.md](schema-and-validation.md).

## Walking references and node connections together

The reference graph answers one hop at a time and never sees nodes. `idfkit.graph.ModelGraph` walks both: its `reference` edges are this graph's edges, and its `flow`, `control` and `membership` edges come from the HVAC topology, so one bounded walk from a coil reaches its schedule, its branch, its nodes and its loops. Pass `edge_kinds=["reference"]` to walk references alone, several hops out. See [model-graph.md](model-graph.md).

## Common mistakes

!!! failure "filtering `get_referencing` by type string, then looking the object up again"

    ```python
    collection = doc["BuildingSurface:Detailed"]
    for obj in doc.get_referencing("Office"):
        if obj.obj_type != "BuildingSurface:Detailed":
            continue
        surface = collection.get(obj.name)  # second lookup, only to get the typed object
    ```

!!! success "ask the collection"

    ```python
    # Ask the collection of the type you want: the same graph lookup, typed as that
    # type's objects (for the document's release, or Any<Class> via AnyIDFDocument).
    # Any reference field counts: a neighbour's interzone wall naming "Office" is included.
    for surface in doc["BuildingSurface:Detailed"].referencing("Office"):
        print(surface.name, surface.zone_name, surface.construction_name)  # checked fields
        for window in doc["FenestrationSurface:Detailed"].referencing(surface):  # name or object
            print(" ", window.name, window.building_surface_name)
    ```

!!! failure "editing a name through `_data`"

    ```python
    zone._data["name"] = "Open_Office"
    # The collection key, the reference graph, and every surface.zone_name field
    # are all stale. The model is now inconsistent.
    ```

!!! success "set `.name` or call `doc.rename`"

    ```python
    zone.name = "Open_Office"
    ```

!!! failure "editing a referencing field by string mutation"

    ```python
    # Update one surface's zone_name string in place
    surfaces = doc["BuildingSurface:Detailed"]
    surfaces["South Wall"]._data["zone_name"] = "Open_Office"
    # Reference graph still thinks "South Wall".zone_name -> "Office".
    # get_referencing("Office") will return "South Wall"; get_referencing("Open_Office") will not.
    ```

!!! success "set the field through the wrapper"

    ```python
    surfaces["South Wall"].zone_name = "Open_Office"  # graph updates
    ```

!!! failure "counting references with a manual loop"

    ```python
    # O(N * M) and easy to miss extensible fields
    count = sum(
        1 for obj in doc.all_objects
        for value in obj._data.values()
        if value == "Office"
    )
    ```

!!! success "ask the graph"

    ```python
    count = len(doc.get_referencing("Office"))  # O(1)
    ```

## Related

- [document-and-objects.md](document-and-objects.md) — where field mutations originate.
- [hvac-loops.md](hvac-loops.md) — the canonical place reference tracking shines.
- [hvac-topology.md](hvac-topology.md) — node names, which the reference graph does not track.
- [model-graph.md](model-graph.md) — references and node connections in one walkable graph, with node-link export.
- [schema-and-validation.md](schema-and-validation.md) — `check_references=True` surfaces dangling edges as errors.
- API docs: [py.idfkit.com/api/references/](https://py.idfkit.com/api/references/)
