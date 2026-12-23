"""Expand template and preprocessor objects using EnergyPlus utilities.

Three preprocessors are supported:

* **ExpandObjects** (C++) converts ``HVACTemplate:*`` objects into detailed
  low-level HVAC equivalents.
* **Slab** (Fortran) computes monthly ground surface temperatures for
  slab-on-grade foundations (``GroundHeatTransfer:Slab:*``).
* **Basement** (Fortran) computes ground temperatures around basement walls
  and floors (``GroundHeatTransfer:Basement:*``).

Examples:
    ```python
    from idfkit import load_idf
    from idfkit.simulation import expand_objects, run_slab_preprocessor

    model = load_idf("building_with_templates.idf")
    expanded = expand_objects(model)

    model_with_slab = load_idf("building_with_slab.idf")
    expanded = run_slab_preprocessor(model_with_slab)
    ```

Design rationale
----------------

**Why three separate functions instead of one?**

Each preprocessor has distinct inputs (IDD files, weather data), different
output files, and independent failure modes.  Keeping them separate lets
callers run only what they need -- most models use at most one of the
three -- and avoids hiding long-running ground heat-transfer solvers behind
a simple ``expand()`` call.

**Detection: schema groups with prefix fallback**

Whether a model *needs* a given preprocessor is determined by querying the
EpJSON schema's ``group`` field (e.g. ``"HVAC Templates"``,
``"Detailed Ground Heat Transfer"``).  This is more robust than name-prefix
matching alone because it is authoritative.  When no schema is loaded, we
fall back to prefix matching (``HVACTemplate:``, ``GroundHeatTransfer:Slab:``).
Slab and Basement objects share the same group, so detection combines group
membership with a prefix filter to distinguish between the two.

**Four-layer error detection for Slab & Basement**

The Fortran-based Slab and Basement preprocessors have several quirks that
a single ``returncode != 0`` check cannot cover.  In testing we observed:

1. *Non-zero exit codes only from crashes* -- both preprocessors always exit
   with code 0, even on fatal input errors.  A non-zero code (e.g. 139 for
   SIGSEGV) means an abnormal termination such as a segfault.
2. *Fatal errors reported in output files* -- input validation errors are
   written as ``Output:PreprocessorMessage`` IDF objects with
   ``Fatal`` severity, while the process still exits 0.
3. *Silent solver failures* -- if the iterative 3-D solver fails to converge
   (e.g. from extreme material properties), the process exits 0 and the
   output file exists but is **empty** (0 bytes).  No
   ``Output:PreprocessorMessage`` is written.

To catch all of these, each preprocessor run passes through four checks in
order:

    ```python
    _check_process_exit_code   →  catches crashes (SIGSEGV, etc.)
    _require_file              →  catches missing output file
    _check_output_not_empty    →  catches silent solver failures
    _check_for_fatal_preprocessor_message  →  catches IDF-level Fatal errors
    ```

ExpandObjects (C++) does not use the exit-code or empty-file checks because
its error semantics differ from the Fortran preprocessors. ``expand_objects``
gives its ``expanded.idf`` the Fatal-message check; on the ``simulate()`` path
the message is left for EnergyPlus to report as a failed run.

**Automatic integration with ``simulate()``**

The [simulate][idfkit.simulation.runner.simulate] function automatically
detects ground heat-transfer objects and runs the preprocessing pipeline
before simulation.  It invokes [run_preprocessing][], which runs
ExpandObjects once, then checks which preprocessor input files were
produced (``GHTIn.idf`` and/or ``BasementGHTIn.idf``) and runs the
corresponding solver.  This means users do not need to call the
preprocessors explicitly -- ``simulate()`` does the right thing.  The
individual public functions are retained for cases where the user wants
to inspect or modify the preprocessed model before simulation.

**File handling mirrors the simulation runner**

The same care taken in [simulate][idfkit.simulation.runner.simulate] --
copying ``Energy+.idd`` to the run directory, isolating work in a temp
directory, cleaning up afterward -- is applied here.  Each preprocessor
also requires its own IDD (``SlabGHT.idd``, ``BasementGHT.idd``) and
expects a weather file named ``in.epw`` in its working directory.
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeVar, cast

from .._idf_encoding import ENGINE_ENCODING, read_engine_text
from ..exceptions import ExpandObjectsError
from ._cancel import run_process
from .config import EnergyPlusConfig, find_energyplus

__all__ = [
    "expand_objects",
    "needs_ground_heat_preprocessing",
    "run_basement_preprocessor",
    "run_preprocessing",
    "run_slab_preprocessor",
]

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from ..document import AnyIDFDocument

# The preprocessors return a new document of the model's own version, so of the model's own type:
# a document typed for 9.4 (idfkit.versioned) comes back typed for 9.4, and IDFDocument as IDFDocument.
_DocT = TypeVar("_DocT", bound="AnyIDFDocument[Any]")


# ---------------------------------------------------------------------------
# Schema group / prefix constants
# ---------------------------------------------------------------------------

_HVAC_TEMPLATE_GROUP = "HVAC Templates"
_HVAC_TEMPLATE_PREFIX = "HVACTemplate:"

_GHT_GROUP = "Detailed Ground Heat Transfer"
_SLAB_PREFIX = "GroundHeatTransfer:Slab:"
_BASEMENT_PREFIX = "GroundHeatTransfer:Basement:"


# ---------------------------------------------------------------------------
# Detection helpers
# ---------------------------------------------------------------------------


def _in_group(model: AnyIDFDocument, obj_type: str, group: str, prefix: str) -> bool:
    """Return ``True`` if *obj_type* belongs to the IDD *group*.

    Uses the schema ``group`` field when it records one, falling back to a name prefix match. The
    epJSON schemas EnergyPlus shipped before 9.5 record no group for any type, so 8.9-9.4 models
    are classified by prefix.
    """
    schema = model.schema
    found = schema.get_group(obj_type) if schema is not None else None
    if found is not None:
        return found == group
    return obj_type.startswith(prefix)


def _has_objects_in_group(model: AnyIDFDocument, group: str, prefix: str) -> bool:
    """Return ``True`` if *model* contains objects belonging to *group* (see `_in_group`)."""
    return any(_in_group(model, obj_type, group, prefix) for obj_type in model)


def _needs_expansion(model: AnyIDFDocument) -> bool:
    """Return ``True`` if *model* contains ``HVACTemplate:*`` objects."""
    return _has_objects_in_group(model, _HVAC_TEMPLATE_GROUP, _HVAC_TEMPLATE_PREFIX)


def ground_heat_object_types(
    model: AnyIDFDocument,
    prefixes: tuple[str, ...] = (_SLAB_PREFIX, _BASEMENT_PREFIX),
) -> list[str]:
    """Return the sorted ground heat-transfer types in *model* that hold at least one object.

    *prefixes* selects the Slab types, the Basement types, or both (the
    default). Only non-empty collections count: removing every object of a
    type leaves an empty collection in the document, and such a type needs
    no preprocessing.
    """
    present = [t for t in model if t.startswith(prefixes) and len(model.get_collection(t)) > 0]
    return sorted(t for t in present if _in_group(model, t, _GHT_GROUP, t))


def _control_enables(model: AnyIDFDocument, field: str) -> bool:
    """Return ``True`` if a ``GroundHeatTransfer:Control`` object sets *field* to ``Yes``.

    Both control fields default to ``No``, and ExpandObjects writes no
    preprocessor input when the control object is absent, so only an
    explicit ``Yes`` enables a preprocessor.
    """
    return any(str(getattr(obj, field, None) or "").casefold() == "yes" for obj in model["GroundHeatTransfer:Control"])


def enabled_ground_heat_object_types(model: AnyIDFDocument) -> list[str]:
    """Return the sorted ground heat-transfer types in *model* whose preprocessor is enabled.

    A Slab type counts only when ``GroundHeatTransfer:Control`` sets
    ``run_slab_preprocessor`` to ``Yes``, and a Basement type only when it
    sets ``run_basement_preprocessor`` to ``Yes``. These are the types for
    which the Slab or Basement solver runs and reads the weather file.
    """
    prefixes: list[str] = []
    if _control_enables(model, "run_slab_preprocessor"):
        prefixes.append(_SLAB_PREFIX)
    if _control_enables(model, "run_basement_preprocessor"):
        prefixes.append(_BASEMENT_PREFIX)
    if not prefixes:
        return []
    return ground_heat_object_types(model, tuple(prefixes))


def _has_slab_objects(model: AnyIDFDocument) -> bool:
    """Return ``True`` if *model* contains ``GroundHeatTransfer:Slab:*`` objects."""
    return bool(ground_heat_object_types(model, (_SLAB_PREFIX,)))


def _has_basement_objects(model: AnyIDFDocument) -> bool:
    """Return ``True`` if *model* contains ``GroundHeatTransfer:Basement:*`` objects."""
    return bool(ground_heat_object_types(model, (_BASEMENT_PREFIX,)))


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _run_subprocess(
    exe: Path,
    *,
    cwd: Path,
    timeout: float,
    label: str,
) -> subprocess.CompletedProcess[str]:
    """Run *exe* in *cwd* and return the completed process.

    Raises [ExpandObjectsError][idfkit.exceptions.ExpandObjectsError] on timeout or OS errors.
    """
    try:
        return run_process([str(exe)], cwd=cwd, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        msg = f"{label} timed out after {timeout} seconds"
        raise ExpandObjectsError(
            msg,
            preprocessor=label,
            exit_code=None,
            stderr=str(exc.stderr) if exc.stderr else None,
        ) from exc
    except OSError as exc:
        msg = f"Failed to start {label}: {exc}"
        raise ExpandObjectsError(
            msg,
            preprocessor=label,
            exit_code=None,
            stderr=None,
        ) from exc


def _check_process_exit_code(
    proc: subprocess.CompletedProcess[str],
    *,
    label: str,
) -> None:
    """Raise if the subprocess exited with a non-zero code.

    The Slab and Basement preprocessors (Fortran) always exit with code 0
    even on errors (using Fortran ``STOP`` statements).  A non-zero exit
    code therefore indicates an abnormal termination such as a crash
    (e.g. SIGSEGV, exit code 139).
    """
    if proc.returncode != 0:
        msg = f"{label} crashed with exit code {proc.returncode}"
        raise ExpandObjectsError(
            msg,
            preprocessor=label,
            exit_code=proc.returncode,
            stderr=proc.stderr.strip() if proc.stderr else None,
        )


def _require_file(path: Path, *, label: str, proc: subprocess.CompletedProcess[str]) -> None:
    """Raise [ExpandObjectsError][idfkit.exceptions.ExpandObjectsError] if *path* does not exist."""
    if not path.is_file():
        msg = f"{label} did not produce {path.name}"
        raise ExpandObjectsError(
            msg,
            preprocessor=label,
            exit_code=proc.returncode,
            stderr=proc.stderr.strip() if proc.stderr else None,
        )


def _check_output_not_empty(
    path: Path,
    *,
    label: str,
    proc: subprocess.CompletedProcess[str],
) -> None:
    """Raise if the output file is empty, indicating a silent computation failure.

    The Slab and Basement preprocessors may exit with code 0 but produce
    an empty output file when the solver fails to converge or encounters
    an unrecoverable numerical error.  In these cases no
    ``Output:PreprocessorMessage`` is written, making the empty file the
    only reliable signal.
    """
    if path.stat().st_size == 0:
        msg = f"{label} produced an empty output file ({path.name}), indicating a computation failure"
        raise ExpandObjectsError(
            msg,
            preprocessor=label,
            exit_code=proc.returncode,
            stderr=proc.stderr.strip() if proc.stderr else None,
        )


_FATAL_PREPROC_RE = re.compile(
    r"Output:PreprocessorMessage\s*,"  # object type
    r"\s*([^,;]+?)\s*,"  # preprocessor name
    r"\s*Fatal\s*,"  # severity
    r"([^;]*);",  # message lines, comma-separated, possibly over several lines
    re.IGNORECASE,
)
_IDF_COMMENT_RE = re.compile(r"!.*$", re.MULTILINE)


def _fatal_preprocessor_messages(text: str) -> list[tuple[str, str]]:
    """The ``(preprocessor, message)`` of each *Fatal* ``Output:PreprocessorMessage`` in IDF *text*.

    A message's lines are joined with spaces. Comments are dropped first: ExpandObjects writes a
    ``!- Preprocessor Name`` comment after every field, which sits between the fields.
    """
    stripped = _IDF_COMMENT_RE.sub("", text)
    found: list[tuple[str, str]] = []
    for match in _FATAL_PREPROC_RE.finditer(stripped):
        lines = (line.strip() for line in match.group(2).split(","))
        found.append((match.group(1).strip(), " ".join(line for line in lines if line)))
    return found


def _check_for_fatal_preprocessor_message(
    output_path: Path,
    *,
    label: str,
    proc: subprocess.CompletedProcess[str],
) -> None:
    """Raise if a preprocessor output file contains a *Fatal* message.

    EnergyPlus preprocessors (ExpandObjects, Slab, Basement) report errors via
    ``Output:PreprocessorMessage`` objects written to their output files.
    The process may still exit with code 0, so a non-zero exit code alone
    is not a reliable indicator of failure.  A *Fatal* severity means the
    preprocessor could not produce valid results, and EnergyPlus stops on it.
    """
    fatal = _fatal_preprocessor_messages(read_engine_text(output_path))
    if fatal:
        message = "; ".join(text for _, text in fatal)
        msg = f"{label} reported a fatal error: {message}"
        raise ExpandObjectsError(
            msg,
            preprocessor=label,
            exit_code=proc.returncode,
            stderr="\n".join(f"{source}: {text}" for source, text in fatal),
        )


def _run_expand_objects(
    config: EnergyPlusConfig, run_dir: Path, *, timeout: float, raise_on_fatal: bool = False
) -> None:
    """Run ExpandObjects in *run_dir* (which must already contain ``in.idf``).

    With *raise_on_fatal*, a *Fatal* ``Output:PreprocessorMessage`` in ``expanded.idf`` raises
    [ExpandObjectsError][idfkit.exceptions.ExpandObjectsError]. Without it the message is left in
    the output, where EnergyPlus reports it as a fatal error of the run: ``simulate()`` reports a
    failed run in its result rather than raising.
    """
    exe = config.expand_objects_exe
    if exe is None:
        msg = (
            f"ExpandObjects executable not found in EnergyPlus installation at "
            f"{config.install_dir}.  Ensure you have a complete installation."
        )
        raise ExpandObjectsError(msg, preprocessor="ExpandObjects")

    # Copy Energy+.idd so ExpandObjects can parse the model
    shutil.copy2(config.idd_path, run_dir / "Energy+.idd")

    logger.info("Running ExpandObjects in %s", run_dir)
    proc = _run_subprocess(exe, cwd=run_dir, timeout=timeout, label="ExpandObjects")
    _require_file(run_dir / "expanded.idf", label="ExpandObjects", proc=proc)
    # ExpandObjects exits 0 and writes expanded.idf even when it stops on a template it cannot
    # expand; the only record is a Fatal Output:PreprocessorMessage in the output.
    if raise_on_fatal:
        _check_for_fatal_preprocessor_message(run_dir / "expanded.idf", label="ExpandObjects", proc=proc)
    logger.info("ExpandObjects completed (exit code %d)", proc.returncode)


def _prepare_run_dir(model: AnyIDFDocument, *, weather: str | Path | None = None) -> Path:
    """Write *model* to a temporary directory and return its path.

    If *weather* is provided it is copied into the directory as ``in.epw``
    (the filename the EnergyPlus preprocessors expect).
    """
    from ..writers import save_engine_idf

    run_dir = Path(tempfile.mkdtemp(prefix="idfkit_expand_"))
    save_engine_idf(model, run_dir / "in.idf")
    if weather is not None:
        weather = Path(weather)
        if not weather.is_file():
            msg = f"Weather file not found: {weather}"
            raise ExpandObjectsError(msg)
        shutil.copy2(weather, run_dir / "in.epw")
    return run_dir


def _parse_expanded(run_dir: Path, model: _DocT) -> _DocT:
    """Parse the ``expanded.idf`` in *run_dir*, which the preprocessors wrote from *model*."""
    from ..idf_parser import parse_idf

    expanded = run_dir / "expanded.idf"
    # ExpandObjects cuts a long name at 100 bytes in some objects it writes, which can be the middle
    # of a character. parse_idf would then read the whole file as latin-1 and garble every name in it.
    expanded.write_text(read_engine_text(expanded), encoding=ENGINE_ENCODING)
    # The file carries the model's version line, so the result has the model's version. Strictness
    # is not in the file, so it is carried over, as model.copy() does when there is nothing to expand.
    doc = parse_idf(expanded, strict=model.strict, normalize_choices=model.normalize_choices)
    # parse_idf records the scratch file as the document's filepath, and *run_dir* is deleted as
    # soon as the caller returns. See _detached_copy for why the result has no filepath at all.
    doc.filepath = None
    return cast("_DocT", doc)


def _detached_copy(model: _DocT) -> _DocT:
    """Copy *model* for a preprocessor that had nothing to do, with no ``filepath``.

    A preprocessed document is a different model from its source, so it gets no path: a bare
    ``save()`` would otherwise replace the user's file with the expanded model. The no-op result
    follows the same rule, so ``filepath`` does not depend on whether there was anything to expand.
    """
    doc = model.copy()
    doc.filepath = None
    return doc


def _append_file(target: Path, source: Path) -> None:
    """Append the contents of *source* to *target*."""
    with target.open("ab") as dst:
        dst.write(b"\n" + source.read_bytes())


# ---------------------------------------------------------------------------
# In-directory preprocessor runners
# ---------------------------------------------------------------------------


def _run_slab_in_dir(config: EnergyPlusConfig, run_dir: Path, *, timeout: float) -> None:
    """Run the Slab preprocessor in a directory where ExpandObjects has already run.

    Assumes ``GHTIn.idf`` exists in *run_dir*.  Copies ``SlabGHT.idd``,
    invokes the Slab solver, validates the output, and appends the
    resulting ``SLABSurfaceTemps.TXT`` to ``expanded.idf``.
    """
    slab_exe = config.slab_exe
    slab_idd = config.slab_idd
    if slab_exe is None or slab_idd is None:
        msg = (
            f"Slab preprocessor not found in EnergyPlus installation at "
            f"{config.install_dir}.  Expected at PreProcess/GrndTempCalc/Slab."
        )
        raise ExpandObjectsError(msg, preprocessor="Slab")

    shutil.copy2(slab_idd, run_dir / "SlabGHT.idd")

    logger.info("Running Slab preprocessor in %s", run_dir)
    proc = _run_subprocess(slab_exe, cwd=run_dir, timeout=timeout, label="Slab")
    _check_process_exit_code(proc, label="Slab")
    slab_output = run_dir / "SLABSurfaceTemps.TXT"
    _require_file(slab_output, label="Slab", proc=proc)
    _check_output_not_empty(slab_output, label="Slab", proc=proc)
    _check_for_fatal_preprocessor_message(slab_output, label="Slab", proc=proc)
    logger.info("Slab preprocessor completed (exit code %d)", proc.returncode)

    _append_file(run_dir / "expanded.idf", slab_output)


def _run_basement_in_dir(config: EnergyPlusConfig, run_dir: Path, *, timeout: float) -> None:
    """Run the Basement preprocessor in a directory where ExpandObjects has already run.

    Assumes ``BasementGHTIn.idf`` exists in *run_dir*.  Copies
    ``BasementGHT.idd``, invokes the Basement solver, validates the
    output, and appends the resulting ``EPObjects.TXT`` to
    ``expanded.idf``.
    """
    basement_exe = config.basement_exe
    basement_idd = config.basement_idd
    if basement_exe is None or basement_idd is None:
        msg = (
            f"Basement preprocessor not found in EnergyPlus installation at "
            f"{config.install_dir}.  Expected at PreProcess/GrndTempCalc/Basement."
        )
        raise ExpandObjectsError(msg, preprocessor="Basement")

    shutil.copy2(basement_idd, run_dir / "BasementGHT.idd")

    logger.info("Running Basement preprocessor in %s", run_dir)
    proc = _run_subprocess(basement_exe, cwd=run_dir, timeout=timeout, label="Basement")
    _check_process_exit_code(proc, label="Basement")
    basement_output = run_dir / "EPObjects.TXT"
    _require_file(basement_output, label="Basement", proc=proc)
    _check_output_not_empty(basement_output, label="Basement", proc=proc)
    _check_for_fatal_preprocessor_message(basement_output, label="Basement", proc=proc)
    logger.info("Basement preprocessor completed (exit code %d)", proc.returncode)

    _append_file(run_dir / "expanded.idf", basement_output)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def needs_ground_heat_preprocessing(model: AnyIDFDocument) -> bool:
    """Return ``True`` if *model* contains ground heat-transfer objects.

    Checks for ``GroundHeatTransfer:Slab:*`` and
    ``GroundHeatTransfer:Basement:*`` objects that require the Slab or
    Basement preprocessor before simulation.

    This is used by [simulate][idfkit.simulation.runner.simulate] to decide
    whether to auto-run the preprocessing pipeline.
    """
    return bool(ground_heat_object_types(model))


def run_preprocessing(
    model: _DocT,
    *,
    energyplus: EnergyPlusConfig | None = None,
    weather: str | Path | None = None,
    timeout: float = 120.0,
) -> _DocT:
    """Run ExpandObjects and any required ground heat-transfer preprocessors.

    This is a convenience function that runs all needed preprocessors in
    a single call.  It runs ExpandObjects once, then checks which
    preprocessor input files were produced (``GHTIn.idf`` and/or
    ``BasementGHTIn.idf``) and runs the corresponding Fortran solvers.

    [simulate][idfkit.simulation.runner.simulate] calls this automatically
    when the model contains ground heat-transfer objects and
    *expand_objects* is ``True``.  Call it directly only when you need to
    inspect or modify the preprocessed model before simulation.

    Args:
        model: The EnergyPlus model to preprocess.
        energyplus: Pre-configured EnergyPlus installation.  If ``None``,
            auto-discovery is used.
        weather: Path to a weather file (``.epw``).  Required by the
            Slab and Basement solvers.
        timeout: Maximum time in seconds for each subprocess invocation
            (default 120).

    Returns:
        A new [IDFDocument][idfkit.document.IDFDocument] with all
        preprocessing applied. Its ``filepath`` is ``None``: save it
        to an explicit path, e.g. ``save_idf(doc, path)`` or ``doc.save(path)``.

    Raises:
        EnergyPlusNotFoundError: If no EnergyPlus installation is found.
        ExpandObjectsError: If any preprocessor step fails.
    """
    config = energyplus if energyplus is not None else find_energyplus()
    run_dir = _prepare_run_dir(model, weather=weather)
    try:
        _run_expand_objects(config, run_dir, timeout=timeout)

        if (run_dir / "GHTIn.idf").is_file():
            _run_slab_in_dir(config, run_dir, timeout=timeout)

        if (run_dir / "BasementGHTIn.idf").is_file():
            _run_basement_in_dir(config, run_dir, timeout=timeout)

        return _parse_expanded(run_dir, model)
    finally:
        shutil.rmtree(run_dir, ignore_errors=True)


def expand_objects(
    model: _DocT,
    *,
    energyplus: EnergyPlusConfig | None = None,
    timeout: float = 120.0,
) -> _DocT:
    """Run the EnergyPlus *ExpandObjects* preprocessor and return the expanded document.

    ``ExpandObjects`` replaces ``HVACTemplate:*`` objects with their fully
    specified low-level HVAC equivalents.  The original *model* is **not**
    mutated.

    If the document contains no ``HVACTemplate:*`` objects a
    [copy][idfkit.document.IDFDocument.copy] with no ``filepath`` is returned
    immediately without invoking the preprocessor (no EnergyPlus installation
    required).

    Args:
        model: The EnergyPlus model to expand.
        energyplus: Pre-configured EnergyPlus installation.  If ``None``,
            [find_energyplus][idfkit.simulation.config.find_energyplus] is used for
            auto-discovery.
        timeout: Maximum time in seconds to wait for the preprocessor
            (default 120).

    Returns:
        A new [IDFDocument][idfkit.document.IDFDocument] containing the expanded
        objects. Its ``filepath`` is ``None``: save it
        to an explicit path, e.g. ``save_idf(doc, path)`` or ``doc.save(path)``.

    Raises:
        EnergyPlusNotFoundError: If no EnergyPlus installation (and therefore
            no ``ExpandObjects`` executable) can be found.
        ExpandObjectsError: If the ``ExpandObjects`` executable is missing
            from the installation, the preprocessor exits with an error, or
            it reports a *Fatal* ``Output:PreprocessorMessage`` (a template it
            could not expand), whose text the error quotes.
    """
    if not _needs_expansion(model):
        return _detached_copy(model)

    config = energyplus if energyplus is not None else find_energyplus()
    run_dir = _prepare_run_dir(model)
    try:
        _run_expand_objects(config, run_dir, timeout=timeout, raise_on_fatal=True)
        return _parse_expanded(run_dir, model)
    finally:
        shutil.rmtree(run_dir, ignore_errors=True)


def run_slab_preprocessor(
    model: _DocT,
    *,
    energyplus: EnergyPlusConfig | None = None,
    weather: str | Path | None = None,
    timeout: float = 120.0,
) -> _DocT:
    """Run the *Slab* ground heat-transfer preprocessor and return the expanded document.

    The workflow is:

    1. ``ExpandObjects`` extracts ``GroundHeatTransfer:Slab:*`` objects from
       the model into ``GHTIn.idf``.
    2. The **Slab** preprocessor reads ``GHTIn.idf`` and computes monthly
       ground surface temperatures, writing ``SLABSurfaceTemps.TXT``.
    3. The resulting temperature schedules are appended to the expanded IDF.

    The original *model* is **not** mutated.

    If the document contains no ``GroundHeatTransfer:Slab:*`` objects a
    [copy][idfkit.document.IDFDocument.copy] with no ``filepath`` is returned
    immediately.

    Args:
        model: The EnergyPlus model containing ``GroundHeatTransfer:Slab:*``
            objects.
        energyplus: Pre-configured EnergyPlus installation.  If ``None``,
            auto-discovery is used.
        weather: Path to a weather file (``.epw``).  Some Slab configurations
            may require weather data.
        timeout: Maximum time in seconds for each subprocess invocation
            (default 120).

    Returns:
        A new [IDFDocument][idfkit.document.IDFDocument] with slab ground
        temperatures appended. Its ``filepath`` is ``None``: save it
        to an explicit path, e.g. ``save_idf(doc, path)`` or ``doc.save(path)``.

    Raises:
        EnergyPlusNotFoundError: If no EnergyPlus installation is found.
        ExpandObjectsError: If any preprocessor step fails, including a *Fatal*
            ``Output:PreprocessorMessage`` from ``ExpandObjects`` (a template it could not
            expand), whose text the error quotes.
    """
    if not _has_slab_objects(model):
        return _detached_copy(model)

    config = energyplus if energyplus is not None else find_energyplus()
    run_dir = _prepare_run_dir(model, weather=weather)
    try:
        _run_expand_objects(config, run_dir, timeout=timeout, raise_on_fatal=True)

        ght_input = run_dir / "GHTIn.idf"
        if not ght_input.is_file():
            msg = (
                "ExpandObjects did not produce GHTIn.idf.  "
                "Ensure the model contains GroundHeatTransfer:Slab:* objects and "
                "GroundHeatTransfer:Control has run_slab_preprocessor set to Yes."
            )
            raise ExpandObjectsError(msg, preprocessor="ExpandObjects")

        _run_slab_in_dir(config, run_dir, timeout=timeout)
        return _parse_expanded(run_dir, model)
    finally:
        shutil.rmtree(run_dir, ignore_errors=True)


def run_basement_preprocessor(
    model: _DocT,
    *,
    energyplus: EnergyPlusConfig | None = None,
    weather: str | Path | None = None,
    timeout: float = 120.0,
) -> _DocT:
    """Run the *Basement* ground heat-transfer preprocessor and return the expanded document.

    The workflow is:

    1. ``ExpandObjects`` extracts ``GroundHeatTransfer:Basement:*`` objects
       from the model into ``BasementGHTIn.idf``.
    2. The **Basement** preprocessor reads ``BasementGHTIn.idf`` and computes
       ground temperatures, writing ``EPObjects.TXT``.
    3. The resulting boundary conditions are appended to the expanded IDF.

    The original *model* is **not** mutated.

    If the document contains no ``GroundHeatTransfer:Basement:*`` objects a
    [copy][idfkit.document.IDFDocument.copy] with no ``filepath`` is returned
    immediately.

    Args:
        model: The EnergyPlus model containing
            ``GroundHeatTransfer:Basement:*`` objects.
        energyplus: Pre-configured EnergyPlus installation.  If ``None``,
            auto-discovery is used.
        weather: Path to a weather file (``.epw``).  The Basement preprocessor
            requires weather data to compute ground temperatures.
        timeout: Maximum time in seconds for each subprocess invocation
            (default 120).

    Returns:
        A new [IDFDocument][idfkit.document.IDFDocument] with basement ground
        temperatures appended. Its ``filepath`` is ``None``: save it
        to an explicit path, e.g. ``save_idf(doc, path)`` or ``doc.save(path)``.

    Raises:
        EnergyPlusNotFoundError: If no EnergyPlus installation is found.
        ExpandObjectsError: If any preprocessor step fails, including a *Fatal*
            ``Output:PreprocessorMessage`` from ``ExpandObjects`` (a template it could not
            expand), whose text the error quotes.
    """
    if not _has_basement_objects(model):
        return _detached_copy(model)

    config = energyplus if energyplus is not None else find_energyplus()
    run_dir = _prepare_run_dir(model, weather=weather)
    try:
        _run_expand_objects(config, run_dir, timeout=timeout, raise_on_fatal=True)

        ght_input = run_dir / "BasementGHTIn.idf"
        if not ght_input.is_file():
            msg = (
                "ExpandObjects did not produce BasementGHTIn.idf.  "
                "Ensure the model contains GroundHeatTransfer:Basement:* objects and "
                "GroundHeatTransfer:Control has run_basement_preprocessor set to Yes."
            )
            raise ExpandObjectsError(msg, preprocessor="ExpandObjects")

        _run_basement_in_dir(config, run_dir, timeout=timeout)
        return _parse_expanded(run_dir, model)
    finally:
        shutil.rmtree(run_dir, ignore_errors=True)
