# HVAC loops

When `HVACTemplate:*` isn't enough — custom controls, unusual topology, plant interactions templates can't express — you author `AirLoopHVAC`, `PlantLoop`, and `CondenserLoop` by hand. This is dozens of interconnected objects (branches, splitters, mixers, coils, fans, pumps, setpoint managers) wired by node names. **This reference is scoped to idfkit-specific machinery for surviving that complexity**, not to EnergyPlus engineering — see the EnergyPlus I/O Reference for what each object does.

## When to use

- HVACTemplate can't represent what you need (e.g. ground-source heat pump with a custom storage tank).
- You're retrofitting a model that already has hand-authored loops.
- You need to lint an existing loop graph before simulating.

If templates work, use them. They're simpler, faster to author, and idfkit has more support for them. See [hvac-templates.md](hvac-templates.md).

## Where idfkit helps

idfkit doesn't provide higher-level "build me an air loop" helpers — you author each `AirLoopHVAC`, `Branch`, `BranchList`, `Connector:Splitter`, `Connector:Mixer`, `Coil:Cooling:Water`, etc. through `doc.add()`. But once you've done that, idfkit gives you three things EnergyPlus alone doesn't:

1. **Schema validation catches object-name typos**. A branch, branch list or controller that names an object no one declares is an `E009` error before EnergyPlus runs. Node names are plain strings, not references, so validation does not check them; `idfkit.hvac` does (see [Pattern: link by node names](#pattern-link-by-node-names)).
2. **The reference graph tells you what names what**. `doc.get_referencing("AHU-1 Cooling Coil")` returns every object that names that coil in a reference field, such as branches and controllers. Setpoint managers name nodes, not coils, so they are not in it.
3. **Renames work across the loop graph**. Rename a coil and every branch and controller naming it updates. Rename a node with `doc.rename_node(old, new)` and every field and `NodeList` entry naming it updates.

## Canonical pattern: lint before simulate

```python
--8<-- "agent_references/snippets/hvac-loops.py:lint-before-simulate"
```

`validate_document` with `check_references=True` (the default) reports every dangling object-name reference, such as a branch naming a missing coil, as an `E009` error. It does not check node names: two objects that should share a node but spell it differently both pass. Run it before every simulation, together with `check_topology` for node names (see [Pattern: link by node names](#pattern-link-by-node-names)).

## Tracing a loop with `get_referencing`

```python
--8<-- "agent_references/snippets/hvac-loops.py:trace-referencing"
```

If a branch or controller you expect to see isn't there, the wiring is wrong — fix it before simulating, not after.

## Safe renames

```python
--8<-- "agent_references/snippets/hvac-loops.py:safe-rename"
```

This is the central reason idfkit is safer than text-editing IDFs: a rename through the reference graph is atomic and complete. Renaming via raw string substitution (e.g. `sed`) inevitably misses one of the dozens of fields that mention the name.

Node names are not references, so `.name` and `doc.rename()` never reach them. Rename a node with `doc.rename_node(old, new)`: it rewrites every node field and `NodeList` entry naming it, all or nothing, and refuses a new name that is already a node. See [hvac-topology.md](hvac-topology.md).

See [reference-tracking.md](reference-tracking.md) for the full rename machinery.

## Branch + BranchList walkthrough

The branch/branch-list graph is what most loop authoring boils down to. Use the reference graph to verify it.

```python
--8<-- "agent_references/snippets/hvac-loops.py:branch-branchlist"
```

A loop with a missing branch-list entry simulates and produces silently wrong results. The reference-graph walk above catches it in seconds.

## Connector:Splitter / Connector:Mixer

Splitter/mixer pairs define the parallel paths in an air or water loop. Each names branches via extensible fields:

```python
--8<-- "agent_references/snippets/hvac-loops.py:splitter-mixer"
```

Validation checks that every branch name in the splitter/mixer exists as a `Branch` object — typos surface as `E009`.

## Pattern: link by node names

EnergyPlus loops are wired by string-typed *node names*, not by object references. A coil declares `air_inlet_node_name` and `air_outlet_node_name`; the adjacent branch component declares the same node names on its own side. **idfkit's schema-driven validation enforces that node names are real strings, not that two objects share the right one.**

Nothing wires two nodes for you, but `idfkit.hvac` checks them: `HVACTopology` reads every node field with the role EnergyPlus gives it, and `check_topology(doc)` reports a branch listing a node its component does not have (`T010`), consecutive branch components that do not connect (`T011`), inlets nothing supplies (`T001` for a component, `T002` for a zone), a zone exhaust nothing draws from (`T003`), a node only controls name (`T004`), an air terminal outlet that reaches no zone (`T005`), a branch outlet nothing takes (`T030`), a branch missing from its side's `BranchList` (`T012`) a coil or boiler on the wrong side of a plant loop (`T013`) and a loop whose own inlet or outlet node differs from its first or last branch (`T014`). See [hvac-topology.md](hvac-topology.md).

```python
--8<-- "agent_references/snippets/hvac-loops.py:link-node-names"
```

EnergyPlus matches node names case-insensitively, but any other difference in spelling breaks the loop, and schema validation will not tell you. **Run `validate_document` and `check_topology` before simulating.**

## Verify where a component landed

`check_topology` finds broken connections; it does not tell you a coil ended up on the loop you meant. Ask the topology view:

```python
--8<-- "agent_references/snippets/hvac-loops.py:verify-loop"
```

`memberships(obj)` lists every loop, side, branch and 0-based position the object sits on; a water coil reports its air loop and the demand side of its water loop. `chain(loop, side)` lists one side in flow order. See [hvac-topology.md](hvac-topology.md).

## Common mistakes

!!! failure "renaming a node by editing one field"

    ```python
    coil.air_outlet_node_name = "AHU-1 Coil Out"
    # fan.air_inlet_node_name, the Branch and any setpoint NodeList still say
    # "AHU-1 Cooling Coil Outlet Node" — broken
    ```

!!! success "rename the node everywhere with `doc.rename_node`, then check the connection"

    ```python
    --8<-- "agent_references/snippets/hvac-loops.py:mistake-node-good"
    ```

!!! failure "renaming a coil via `_data["name"]`"

    ```python
    coil._data["name"] = "New Coil Name"
    # Branch component still names "AHU-1 Cooling Coil" — broken
    ```

!!! success "set `.name`"

    ```python
    --8<-- "agent_references/snippets/hvac-loops.py:mistake-rename-good"
    ```

!!! failure "assuming `validate_document` catches mismatched node-name strings"

    ```python
    # Node names are strings, not references — the schema validates type but not consistency.
    # A typo in a node name passes validation but breaks the loop.
    ```

!!! success "run the topology checks"

    ```python
    --8<-- "agent_references/snippets/hvac-loops.py:mistake-walk-good"
    ```

## Related

- [hvac-templates.md](hvac-templates.md) — start here unless you really need hand-authored loops.
- [hvac-topology.md](hvac-topology.md) — the node graph: who connects to a node, loop memberships, flow walks, connection checks, node renames.
- [reference-tracking.md](reference-tracking.md) — navigating and renaming the objects a loop references.
- [schema-and-validation.md](schema-and-validation.md) — `E009` errors are dangling object-name references; node-name typos produce none.
- I/O Reference (via `idfkit-mcp` search_docs or the docs site): `AirLoopHVAC`, `PlantLoop`, `CondenserLoop`, `Branch`, `BranchList`, `Connector:Splitter`, `Connector:Mixer`, setpoint managers, controllers.
