"""Shared fixtures for idfkit tests."""

from __future__ import annotations

import fnmatch
import functools
import json
import os
from collections.abc import Callable
from pathlib import Path

import pytest
from _energyplus_guard import ENV_VAR as _ENERGYPLUS_VERSION_ENV_VAR
from _energyplus_guard import energyplus_requirement_error

from idfkit import IDFDocument, new_document
from idfkit.migration.protocol import MigrationStepResult
from idfkit.objects import IDFObject
from idfkit.references import ReferenceGraph
from idfkit.schema import EpJSONSchema, get_schema
from idfkit.simulation.config import find_energyplus


def pytest_sessionstart(session: pytest.Session) -> None:
    """Stop at once when the run was promised an EnergyPlus it cannot find (see ``_energyplus_guard``).

    CI's EnergyPlus jobs set ``IDFKIT_TEST_ENERGYPLUS_VERSION``; without this, a broken install
    would make every integration test skip itself and the job pass. Checked once, by the
    controller rather than by every xdist worker.
    """
    if hasattr(session.config, "workerinput"):
        return
    error = energyplus_requirement_error(os.environ.get(_ENERGYPLUS_VERSION_ENV_VAR), find_energyplus)
    if error is not None:
        pytest.exit(error, returncode=pytest.ExitCode.USAGE_ERROR)


# ---------------------------------------------------------------------------
# Generated stubs, once per session
# ---------------------------------------------------------------------------
#
# A stub generation takes seconds (more under coverage), and several tests only read what it
# produced. They share one generation per worker; the output is a string, so no test can change
# what the next one reads. The cache is keyed on the release set the generator would describe as
# well as the argument, so a call made inside ``supported_up_to`` or under a patched
# ``ENERGYPLUS_VERSIONS`` generates afresh rather than reading, or leaving, another set's stubs.

_Version = tuple[int, int, int]


def generated_stubs(version: _Version | None = None) -> str:
    """``generate_stubs(version)`` (``_generated_types.pyi``), generated once per session."""
    from idfkit.codegen import generate_stubs as gen

    return _generated("stubs", version, gen.SUPPORTED.versions, gen.ENERGYPLUS_VERSIONS)


def generated_document_pyi(version: _Version | None = None) -> str:
    """``generate_document_pyi(version)`` (``document.pyi``), generated once per session."""
    from idfkit.codegen import generate_stubs as gen

    return _generated("document", version, gen.SUPPORTED.versions, gen.ENERGYPLUS_VERSIONS)


@functools.cache
def _generated(
    kind: str, version: _Version | None, supported: tuple[_Version, ...], bundled: tuple[_Version, ...]
) -> str:
    """One generation; *supported* and *bundled* are part of the key, not read here."""
    from idfkit.codegen import generate_stubs as gen

    return gen.generate_stubs(version) if kind == "stubs" else gen.generate_document_pyi(version)


# ---------------------------------------------------------------------------
# Weather admission refusals
# ---------------------------------------------------------------------------
#
# The refusal messages are pinned here as literals, not imported from
# ``idfkit.simulation._common``, so that a change to their wording fails the
# tests that assert them.

REFUSAL_R1 = (
    "weather is an empty string, which does not identify a weather file. "
    "Pass weather=None to run design days without a weather file."
)
REFUSAL_R2 = (
    "A weather file is required unless the run is design-day-only (design_day=True, annual=False). "
    "Pass the path of an EPW file as weather."
)


def refusal_r3(types: str) -> str:
    """Return the R3 refusal message for the comma-separated ground heat-transfer *types*."""
    return (
        f"The model contains {types} objects, and GroundHeatTransfer:Control enables their preprocessor. "
        "The Slab and Basement preprocessors derive ground temperatures from the weather file, so this "
        "model cannot be simulated without one. Pass the path of an EPW file as weather."
    )


def refusal_r4(run_dir: Path) -> str:
    """Return the R4 refusal message for a run directory that already contains ``in.epw``."""
    return (
        f"The run directory {run_dir} contains in.epw, which EnergyPlus reads when no weather file is given. "
        "Remove it, choose another output_dir, or pass it explicitly as weather."
    )


def add_design_day(model: IDFDocument) -> IDFDocument:
    """Add one ``SizingPeriod:DesignDay`` to *model* and return it.

    ``simulate(design_day=True)`` refuses a model without one, as EnergyPlus would.
    """
    model.add(
        "SizingPeriod:DesignDay",
        "Summer Design Day",
        {"month": 7, "day_of_month": 21, "day_type": "SummerDesignDay"},
        validate=False,
    )
    return model


def design_day_model(version: tuple[int, int, int] | None = None) -> IDFDocument:
    """Return a new document with one design day, runnable with ``design_day=True``."""
    model = new_document() if version is None else new_document(version=version)
    return add_design_day(model)


def runnable_model(version: tuple[int, int, int] | None = None, *, strict: bool = True) -> IDFDocument:
    """Return a new document with one annual ``RunPeriod``, so a default-mode ``simulate`` admits it.

    ``new_document()`` adds no run period and no design day, and a run of such a model is refused
    before EnergyPlus starts (it would simulate nothing).
    """
    model = new_document(strict=strict) if version is None else new_document(version=version, strict=strict)
    model.add("RunPeriod", "Annual", begin_month=1, begin_day_of_month=1, end_month=12, end_day_of_month=31)
    return model


def ground_heat_model(*, slab: str | None = "Yes", basement: str | None = "Yes") -> IDFDocument:
    """Return a model with one Slab and one Basement object.

    *slab* and *basement* set the ``GroundHeatTransfer:Control`` fields;
    when both are ``None`` the control object is omitted. The model also has
    one design day, so a design-day-only run of it is admitted.
    """
    from idfkit.versions import LATEST_VERSION

    model = new_document(version=LATEST_VERSION)
    model.add("GroundHeatTransfer:Slab:Materials", "", {}, validate=False)
    model.add("GroundHeatTransfer:Basement:SimParameters", "", {}, validate=False)
    if slab is not None or basement is not None:
        fields = {"run_slab_preprocessor": slab or "", "run_basement_preprocessor": basement or ""}
        model.add("GroundHeatTransfer:Control", "", fields, validate=False)
    return add_design_day(model)


def fixed_vertices(*vertices: tuple[float, float, float]) -> dict[str, float]:
    """Return ``vertex_N_{x,y,z}_coordinate`` keys for *vertices*, numbered from 1.

    ``FenestrationSurface:Detailed`` (and other types with a fixed number of vertices) has one
    field per coordinate rather than an extensible ``vertices`` list; spread the result into the
    fields passed to ``add()``.
    """
    return {
        f"vertex_{i}_{axis}_coordinate": value
        for i, vertex in enumerate(vertices, 1)
        for axis, value in zip("xyz", vertex, strict=True)
    }


class TextMigrator:
    """A backend that claims success and returns ``text_fn(idf_text)``, whatever that holds."""

    def __init__(self, text_fn: Callable[[str], str]) -> None:
        self._text_fn = text_fn

    def migrate_step(
        self,
        idf_text: str,
        from_version: tuple[int, int, int],
        to_version: tuple[int, int, int],
        *,
        work_dir: Path,
    ) -> MigrationStepResult:
        return MigrationStepResult(idf_text=self._text_fn(idf_text))


class AsyncTextMigrator:
    """An async backend that claims success and returns ``text_fn(idf_text)``, whatever that holds."""

    def __init__(self, text_fn: Callable[[str], str]) -> None:
        self._text_fn = text_fn

    async def migrate_step(
        self,
        idf_text: str,
        from_version: tuple[int, int, int],
        to_version: tuple[int, int, int],
        *,
        work_dir: Path,
    ) -> MigrationStepResult:
        return MigrationStepResult(idf_text=self._text_fn(idf_text))


class InMemoryFileSystem:
    """Dict-backed file system for testing.

    Satisfies the :class:`~idfkit.simulation.fs.FileSystem` protocol.
    """

    def __init__(self) -> None:
        self._files: dict[str, bytes] = {}

    def _norm(self, path: str | Path) -> str:
        return str(path).replace("\\", "/").strip("/")

    def read_bytes(self, path: str | Path) -> bytes:
        key = self._norm(path)
        if key not in self._files:
            msg = f"File not found: {key}"
            raise FileNotFoundError(msg)
        return self._files[key]

    def write_bytes(self, path: str | Path, data: bytes) -> None:
        self._files[self._norm(path)] = data

    def read_text(self, path: str | Path, encoding: str = "utf-8") -> str:
        return self.read_bytes(path).decode(encoding)

    def write_text(self, path: str | Path, text: str, encoding: str = "utf-8") -> None:
        self.write_bytes(path, text.encode(encoding))

    def exists(self, path: str | Path) -> bool:
        return self._norm(path) in self._files

    def makedirs(self, path: str | Path, *, exist_ok: bool = False) -> None:
        pass  # no-op

    def copy(self, src: str | Path, dst: str | Path) -> None:
        self._files[self._norm(dst)] = self._files[self._norm(src)]

    def glob(self, path: str | Path, pattern: str) -> list[str]:
        prefix = self._norm(path) + "/"
        matches: list[str] = []
        for key in self._files:
            if key.startswith(prefix):
                relative = key[len(prefix) :]
                if fnmatch.fnmatch(relative, pattern):
                    matches.append(key)
        return matches

    def remove(self, path: str | Path) -> None:
        key = self._norm(path)
        if key in self._files:
            del self._files[key]


class InMemoryAsyncFileSystem:
    """Dict-backed async file system for testing.

    Satisfies the :class:`~idfkit.simulation.fs.AsyncFileSystem` protocol.
    """

    def __init__(self) -> None:
        self._files: dict[str, bytes] = {}

    def _norm(self, path: str | Path) -> str:
        return str(path).replace("\\", "/").strip("/")

    async def read_bytes(self, path: str | Path) -> bytes:
        key = self._norm(path)
        if key not in self._files:
            msg = f"File not found: {key}"
            raise FileNotFoundError(msg)
        return self._files[key]

    async def write_bytes(self, path: str | Path, data: bytes) -> None:
        self._files[self._norm(path)] = data

    async def read_text(self, path: str | Path, encoding: str = "utf-8") -> str:
        return (await self.read_bytes(path)).decode(encoding)

    async def write_text(self, path: str | Path, text: str, encoding: str = "utf-8") -> None:
        await self.write_bytes(path, text.encode(encoding))

    async def exists(self, path: str | Path) -> bool:
        return self._norm(path) in self._files

    async def makedirs(self, path: str | Path, *, exist_ok: bool = False) -> None:
        pass  # no-op

    async def copy(self, src: str | Path, dst: str | Path) -> None:
        self._files[self._norm(dst)] = self._files[self._norm(src)]

    async def glob(self, path: str | Path, pattern: str) -> list[str]:
        prefix = self._norm(path) + "/"
        matches: list[str] = []
        for key in self._files:
            if key.startswith(prefix):
                relative = key[len(prefix) :]
                if fnmatch.fnmatch(relative, pattern):
                    matches.append(key)
        return matches

    async def remove(self, path: str | Path) -> None:
        key = self._norm(path)
        if key in self._files:
            del self._files[key]


@pytest.fixture(autouse=True)
def _disable_weather_update_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """Suppress the weather index freshness nudge in `StationIndex.load()`.

    Prevents tests that load the bundled index from making network calls or
    emitting warnings. Tests that exercise the nudge explicitly delete the env
    var via their own ``monkeypatch.delenv``.
    """
    monkeypatch.setenv("IDFKIT_NO_WEATHER_UPDATE_CHECK", "1")


@pytest.fixture
def schema() -> EpJSONSchema:
    """Load the v24.1.0 schema."""
    return get_schema((24, 1, 0))


@pytest.fixture
def empty_doc() -> IDFDocument:
    """Create a truly empty IDFDocument with schema loaded."""
    return IDFDocument(version=(24, 1, 0), schema=get_schema((24, 1, 0)))


@pytest.fixture
def simple_doc() -> IDFDocument:
    """Create a document with a zone, material, construction, and surface."""
    doc = new_document(version=(24, 1, 0))

    doc.add("Zone", "TestZone", {"x_origin": 0.0, "y_origin": 0.0, "z_origin": 0.0})
    doc.add(
        "Material",
        "TestMaterial",
        {
            "roughness": "MediumSmooth",
            "thickness": 0.1,
            "conductivity": 1.0,
            "density": 2000.0,
            "specific_heat": 1000.0,
        },
    )
    doc.add("Construction", "TestConstruction", {"outside_layer": "TestMaterial"})
    doc.add(
        "BuildingSurface:Detailed",
        "TestWall",
        {
            "surface_type": "Wall",
            "construction_name": "TestConstruction",
            "zone_name": "TestZone",
            "outside_boundary_condition": "Outdoors",
            "number_of_vertices": 4,
            "vertices": [
                {"vertex_x_coordinate": 0.0, "vertex_y_coordinate": 0.0, "vertex_z_coordinate": 3.0},
                {"vertex_x_coordinate": 0.0, "vertex_y_coordinate": 0.0, "vertex_z_coordinate": 0.0},
                {"vertex_x_coordinate": 10.0, "vertex_y_coordinate": 0.0, "vertex_z_coordinate": 0.0},
                {"vertex_x_coordinate": 10.0, "vertex_y_coordinate": 0.0, "vertex_z_coordinate": 3.0},
            ],
        },
    )
    doc.add(
        "BuildingSurface:Detailed",
        "TestFloor",
        {
            "surface_type": "Floor",
            "construction_name": "TestConstruction",
            "zone_name": "TestZone",
            "outside_boundary_condition": "Ground",
            "number_of_vertices": 4,
            "vertices": [
                {"vertex_x_coordinate": 0.0, "vertex_y_coordinate": 0.0, "vertex_z_coordinate": 0.0},
                {"vertex_x_coordinate": 10.0, "vertex_y_coordinate": 0.0, "vertex_z_coordinate": 0.0},
                {"vertex_x_coordinate": 10.0, "vertex_y_coordinate": 10.0, "vertex_z_coordinate": 0.0},
                {"vertex_x_coordinate": 0.0, "vertex_y_coordinate": 10.0, "vertex_z_coordinate": 0.0},
            ],
        },
    )
    return doc


@pytest.fixture
def idf_file(tmp_path: Path) -> Path:
    """Create a temporary IDF file."""
    content = """\
Version, 24.1;

Zone,
  TestZone,              !- Name
  0,                     !- Direction of Relative North
  0, 0, 0,               !- X,Y,Z Origin
  1,                     !- Type
  1;                     !- Multiplier

Material,
  TestMaterial,           !- Name
  MediumSmooth,           !- Roughness
  0.1,                    !- Thickness
  1.0,                    !- Conductivity
  2000,                   !- Density
  1000;                   !- Specific Heat

Construction,
  TestConstruction,       !- Name
  TestMaterial;           !- Outside Layer

ScheduleTypeLimits,
  Fraction,               !- Name
  0,                      !- Lower Limit
  1,                      !- Upper Limit
  Continuous;             !- Numeric Type

Schedule:Constant,
  AlwaysOn,               !- Name
  Fraction,               !- Schedule Type Limits Name
  1.0;                    !- Hourly Value

People,
  TestPeople,             !- Name
  TestZone,               !- Zone Name
  AlwaysOn,               !- Number of People Schedule Name
  People,                 !- Number of People Calculation Method
  10;                     !- Number of People
"""
    filepath = tmp_path / "test.idf"
    filepath.write_text(content)
    return filepath


@pytest.fixture
def epjson_file(tmp_path: Path) -> Path:
    """Create a temporary epJSON file."""
    data = {
        "Version": {"Version 1": {"version_identifier": "24.1"}},
        "Zone": {
            "TestZone": {
                "direction_of_relative_north": 0,
                "x_origin": 0,
                "y_origin": 0,
                "z_origin": 0,
                "type": 1,
                "multiplier": 1,
            }
        },
        "Material": {
            "TestMaterial": {
                "roughness": "MediumSmooth",
                "thickness": 0.1,
                "conductivity": 1.0,
                "density": 2000,
                "specific_heat": 1000,
            }
        },
        "Construction": {"TestConstruction": {"outside_layer": "TestMaterial"}},
    }
    filepath = tmp_path / "test.epJSON"
    filepath.write_text(json.dumps(data, indent=2))
    return filepath


@pytest.fixture
def reference_graph() -> ReferenceGraph:
    """Create a ReferenceGraph with some sample data."""
    graph = ReferenceGraph()
    obj_a = IDFObject(obj_type="People", name="PeopleA", data={"zone_name": "Zone1"})
    obj_b = IDFObject(obj_type="Lights", name="LightsB", data={"zone_name": "Zone1"})
    obj_c = IDFObject(obj_type="People", name="PeopleC", data={"zone_name": "Zone2"})

    graph.register(obj_a, "zone_name", "Zone1")
    graph.register(obj_b, "zone_name", "Zone1")
    graph.register(obj_c, "zone_name", "Zone2")

    return graph
