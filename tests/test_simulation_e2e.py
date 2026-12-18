"""End-to-end simulation tests with a real EnergyPlus installation.

These tests require EnergyPlus to be installed and are marked with
``@pytest.mark.integration``. They are skipped when EnergyPlus is not
available. They exercise the full workflow: load IDF → modify model →
simulate → query results.

Run integration tests explicitly with::

    pytest -m integration tests/test_simulation_e2e.py

Skip integration tests with::

    pytest -m "not integration"
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from idfkit import IDFDocument, load_idf
from idfkit.document import AnyIDFDocument
from idfkit.exceptions import EnergyPlusNotFoundError
from idfkit.simulation import SimulationResult, find_energyplus
from idfkit.simulation.config import EnergyPlusConfig

# Mark all tests in this module as integration tests
pytestmark = pytest.mark.integration

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def energyplus() -> EnergyPlusConfig:
    """Discover EnergyPlus or skip the entire module."""
    try:
        return find_energyplus()
    except EnergyPlusNotFoundError:
        pytest.skip("EnergyPlus not installed")
        raise  # unreachable, keeps type checker happy


@pytest.fixture(scope="module")
def example_idf(energyplus: EnergyPlusConfig) -> Path:
    return energyplus.install_dir / "ExampleFiles" / "1ZoneUncontrolled.idf"


@pytest.fixture(scope="module")
def weather_file(energyplus: EnergyPlusConfig) -> Path:
    return energyplus.install_dir / "WeatherData" / "USA_IL_Chicago-OHare.Intl.AP.725300_TMY3.epw"


@pytest.fixture(scope="module")
def design_day_result(
    example_idf: Path,
    weather_file: Path,
    energyplus: EnergyPlusConfig,
) -> SimulationResult:
    """Run a design-day simulation once for the module."""
    from idfkit.simulation import simulate

    model = load_idf(str(example_idf))
    return simulate(model, weather_file, energyplus=energyplus, design_day=True)


@pytest.fixture(scope="module")
def annual_result(
    example_idf: Path,
    weather_file: Path,
    energyplus: EnergyPlusConfig,
) -> SimulationResult:
    """Run a full annual simulation with output variables, once for the module."""
    from idfkit.simulation import simulate

    model = load_idf(str(example_idf))

    # Add output variables for querying
    model.add(
        "Output:Variable",
        "",
        fields={
            "key_value": "*",
            "variable_name": "Zone Mean Air Temperature",
            "reporting_frequency": "Hourly",
        },
    )
    model.add(
        "Output:Variable",
        "",
        fields={
            "key_value": "*",
            "variable_name": "Site Outdoor Air Drybulb Temperature",
            "reporting_frequency": "Hourly",
        },
    )

    return simulate(model, weather_file, energyplus=energyplus, readvars=True)


# ---------------------------------------------------------------------------
# Tests: Model Loading
# ---------------------------------------------------------------------------


class TestModelLoading:
    """Verify the IDF roundtrip is accurate enough for EnergyPlus."""

    def test_load_example_idf(self, example_idf: Path) -> None:
        model = load_idf(str(example_idf))
        assert len(model) > 0

    def test_key_objects_present(self, example_idf: Path) -> None:
        model = load_idf(str(example_idf))
        assert len(model["Zone"]) == 1
        assert len(model["Timestep"]) == 1
        assert len(model["BuildingSurface:Detailed"]) == 6

    def test_nameless_objects_preserved(self, example_idf: Path) -> None:
        model = load_idf(str(example_idf))
        ts = model["Timestep"][0]
        assert ts.name == ""
        assert ts.data.get("number_of_timesteps_per_hour") == 4

    def test_output_variables_all_survive(self, example_idf: Path) -> None:
        model = load_idf(str(example_idf))
        assert len(model["Output:Variable"]) >= 10


# ---------------------------------------------------------------------------
# Tests: Design-Day Simulation
# ---------------------------------------------------------------------------


class TestDesignDaySimulation:
    """Design-day-only simulation (fast, ~0.5s)."""

    def test_simulation_succeeds(self, design_day_result: SimulationResult) -> None:
        assert design_day_result.success
        assert design_day_result.exit_code == 0

    def test_no_severe_errors(self, design_day_result: SimulationResult) -> None:
        assert not design_day_result.errors.has_severe
        assert not design_day_result.errors.has_fatal

    def test_runtime_reasonable(self, design_day_result: SimulationResult) -> None:
        assert design_day_result.runtime_seconds < 30

    def test_output_files_exist(self, design_day_result: SimulationResult) -> None:
        assert design_day_result.err_path is not None
        assert design_day_result.sql_path is not None

    def test_sql_has_variables(self, design_day_result: SimulationResult) -> None:
        sql = design_day_result.sql
        variables = sql.list_variables()
        assert len(variables) > 0


# ---------------------------------------------------------------------------
# Tests: Annual Simulation
# ---------------------------------------------------------------------------


class TestAnnualSimulation:
    """Full annual simulation with output queries."""

    def test_simulation_succeeds(self, annual_result: SimulationResult) -> None:
        assert annual_result.success
        assert annual_result.exit_code == 0

    def test_no_severe_errors(self, annual_result: SimulationResult) -> None:
        assert not annual_result.errors.has_severe
        assert not annual_result.errors.has_fatal

    def test_sql_timeseries(self, annual_result: SimulationResult) -> None:
        sql = annual_result.sql
        # Filter for annual data only (excludes design days)
        ts = sql.get_timeseries("Zone Mean Air Temperature", environment="annual")
        # 8760 hourly values for a full year
        assert len(ts.values) == 8760
        assert ts.units == "C"
        # Sanity check temperature range
        assert min(ts.values) > -50
        assert max(ts.values) < 60

    def test_sql_outdoor_temperature(self, annual_result: SimulationResult) -> None:
        sql = annual_result.sql
        # Filter for annual data only (excludes design days)
        ts = sql.get_timeseries("Site Outdoor Air Drybulb Temperature", environment="annual")
        assert len(ts.values) == 8760

    def test_sql_tabular_data(self, annual_result: SimulationResult) -> None:
        sql = annual_result.sql
        rows = sql.get_tabular_data(
            report_name="AnnualBuildingUtilityPerformanceSummary",
            table_name="End Uses",
        )
        assert len(rows) > 0

    def test_csv_output(self, annual_result: SimulationResult) -> None:
        csv = annual_result.csv
        assert len(csv.timestamps) > 0
        assert len(csv.columns) > 0

    def test_eso_output(self, annual_result: SimulationResult) -> None:
        eso = annual_result.eso
        col = eso.get_column("Site Outdoor Air Drybulb Temperature")
        assert col is not None
        assert len(col.values) == 8760

    def test_eso_matches_sql(self, annual_result: SimulationResult) -> None:
        """The ESO reader must agree with the trusted SQL output."""
        eso = annual_result.eso
        sql = annual_result.sql
        for name in ("Site Outdoor Air Drybulb Temperature", "Zone Mean Air Temperature"):
            ecol = eso.get_column(name)
            sts = sql.get_timeseries(name, environment="annual")
            assert ecol is not None
            assert len(ecol.values) == len(sts.values)
            # Values are identical; timestamps agree on month/day/hour (the ESO
            # format carries no calendar year, so only the reference year differs).
            assert ecol.values == pytest.approx(sts.values)
            assert all(
                e.month == s.month and e.day == s.day and e.hour == s.hour
                for e, s in zip(ecol.timestamps, sts.timestamps, strict=True)
            )

    def test_mtr_output(self, annual_result: SimulationResult) -> None:
        mtr = annual_result.mtr
        if mtr is None:  # .mtr only exists when the model requests meters
            pytest.skip("no .mtr produced")
        assert len(mtr.variables) > 0

    def test_variable_discovery(self, annual_result: SimulationResult) -> None:
        index = annual_result.variables
        assert index is not None
        assert len(index.meters) > 0

    def test_variable_search(self, annual_result: SimulationResult) -> None:
        index = annual_result.variables
        assert index is not None
        results = index.search("Electricity")
        assert len(results) > 0

    def test_variable_injection(self, annual_result: SimulationResult) -> None:
        """OutputVariableIndex.add_all_to_model injects variables into a fresh model."""
        from idfkit import new_document

        index = annual_result.variables
        assert index is not None

        model = new_document()
        count = index.add_all_to_model(model, frequency="Hourly")
        assert count > 0
        assert len(model["Output:Variable"]) + len(model["Output:Meter"]) == count


# ---------------------------------------------------------------------------
# Tests: Design days without a weather file
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def five_zone_idf(energyplus: EnergyPlusConfig) -> Path:
    return energyplus.install_dir / "ExampleFiles" / "5ZoneAirCooled.idf"


def _assert_design_day_without_weather(result: SimulationResult) -> None:
    assert result.success is True
    assert result.errors.severe_count == 0
    assert list(result.run_dir.glob("*.epw")) == []


class TestDesignDayWithoutWeather:
    """A design-day-only run completes without a weather file through every entry point."""

    def test_simulate(self, five_zone_idf: Path, energyplus: EnergyPlusConfig, tmp_path: Path) -> None:
        from idfkit.simulation import simulate

        result = simulate(load_idf(str(five_zone_idf)), design_day=True, energyplus=energyplus, output_dir=tmp_path)
        _assert_design_day_without_weather(result)

    def test_async_simulate(self, five_zone_idf: Path, energyplus: EnergyPlusConfig, tmp_path: Path) -> None:
        from idfkit.simulation import async_simulate

        result = asyncio.run(
            async_simulate(load_idf(str(five_zone_idf)), design_day=True, energyplus=energyplus, output_dir=tmp_path)
        )
        _assert_design_day_without_weather(result)

    def test_simulate_batch(self, five_zone_idf: Path, energyplus: EnergyPlusConfig, tmp_path: Path) -> None:
        from idfkit.simulation import SimulationJob, simulate_batch

        job = SimulationJob(model=load_idf(str(five_zone_idf)), design_day=True, output_dir=tmp_path)
        batch = simulate_batch([job], energyplus=energyplus)
        _assert_design_day_without_weather(batch[0])

    def test_async_simulate_batch(self, five_zone_idf: Path, energyplus: EnergyPlusConfig, tmp_path: Path) -> None:
        from idfkit.simulation import SimulationJob, async_simulate_batch

        job = SimulationJob(model=load_idf(str(five_zone_idf)), design_day=True, output_dir=tmp_path)
        batch = asyncio.run(async_simulate_batch([job], energyplus=energyplus))
        _assert_design_day_without_weather(batch[0])


class TestWeatherDependentSizingWithoutWeather:
    """A weather-file sizing period fails in EnergyPlus, and the result reports why (FR-006)."""

    def test_weather_file_days(self, five_zone_idf: Path, energyplus: EnergyPlusConfig, tmp_path: Path) -> None:
        from idfkit.simulation import simulate

        model = load_idf(str(five_zone_idf))
        model.add(
            "SizingPeriod:WeatherFileDays",
            "July Week",
            {
                "begin_month": 7,
                "begin_day_of_month": 1,
                "end_month": 7,
                "end_day_of_month": 7,
                "day_of_week_for_start_day": "Monday",
                "use_weather_file_daylight_saving_period": "Yes",
                "use_weather_file_rain_and_snow_indicators": "Yes",
            },
        )
        result = simulate(model, design_day=True, energyplus=energyplus, output_dir=tmp_path)

        assert result.success is False
        messages = [m.message for m in (*result.errors.fatal, *result.errors.severe)]
        assert any("no weather file specified" in m for m in messages)


class TestGroundHeatTransferControlWithoutWeather:
    """R3 follows GroundHeatTransfer:Control in the shipped slab example."""

    @pytest.fixture
    def slab_model(self, energyplus: EnergyPlusConfig) -> AnyIDFDocument:
        return load_idf(str(energyplus.install_dir / "ExampleFiles" / "5ZoneAirCooledWithSlab.idf"))

    def test_enabled_slab_refused(self, slab_model: IDFDocument, energyplus: EnergyPlusConfig, tmp_path: Path) -> None:
        """The example sets run_slab_preprocessor to lowercase ``yes``, which enables the solver."""
        from idfkit.exceptions import SimulationError
        from idfkit.simulation import simulate

        with pytest.raises(SimulationError, match="GroundHeatTransfer:Control enables their preprocessor"):
            simulate(slab_model, design_day=True, energyplus=energyplus, output_dir=tmp_path)

    def test_disabled_slab_admitted(
        self, slab_model: IDFDocument, energyplus: EnergyPlusConfig, tmp_path: Path
    ) -> None:
        """With both solvers off the run is admitted; ExpandObjects then reports the unresolved ground surfaces."""
        from idfkit.simulation import simulate

        for control in slab_model.get_collection("GroundHeatTransfer:Control"):
            control.run_slab_preprocessor = "No"
            control.run_basement_preprocessor = "No"
        result = simulate(slab_model, design_day=True, energyplus=energyplus, output_dir=tmp_path, auto_migrate=True)

        assert result.success is False
        assert list(result.run_dir.glob("*.epw")) == []
        messages = [" ".join((e.message, *e.details)) for e in result.errors.severe]
        assert any("the Slab preprocessor was not run" in m for m in messages)


class TestExpandTemplatesBuiltInCode:
    """HVACTemplate objects built with a few fields set, as the agent reference shows them."""

    @staticmethod
    def _vav(energyplus: EnergyPlusConfig, system_name: str) -> IDFDocument:
        from idfkit import new_document

        doc = new_document(version=energyplus.version)
        doc.add("Zone", "Office")
        doc.add("HVACTemplate:Thermostat", "T", constant_heating_setpoint=20.0, constant_cooling_setpoint=24.0)
        doc.add(
            "HVACTemplate:Zone:VAV",
            zone_name="Office",
            template_vav_system_name=system_name,
            template_thermostat_name="T",
        )
        # ExpandObjects before 9.6 reads a blank Economizer Type as "None", not the IDD default
        # NoEconomizer, and stops on "Invalid choice in HVACTemplate:System:VAV in the Economizer Type
        # field" (8.9.0-9.5.0 runs); 9.6 expands the blank. Those releases need the default spelled out.
        ahu = doc.add(
            "HVACTemplate:System:VAV", "AHU-1", cooling_coil_type="ChilledWater", heating_coil_type="HotWater"
        )
        if energyplus.version < (9, 6, 0):
            ahu.economizer_type = "NoEconomizer"
        doc.add("HVACTemplate:Plant:ChilledWaterLoop", "CHW Loop")
        doc.add("HVACTemplate:Plant:Chiller", "Chiller 1", chiller_type="ElectricCentrifugalChiller", nominal_cop=6.1)
        doc.add("HVACTemplate:Plant:Tower", "CT-1", tower_type="SingleSpeed")
        doc.add("HVACTemplate:Plant:HotWaterLoop", "HW Loop")
        doc.add("HVACTemplate:Plant:Boiler", "Boiler 1", boiler_type="HotWaterBoiler", efficiency=0.9)
        return doc

    def test_short_templates_expand(self, energyplus: EnergyPlusConfig) -> None:
        """ExpandObjects stopped on every template shorter than its \\min-fields."""
        from idfkit.simulation import expand_objects

        expanded = expand_objects(self._vav(energyplus, "AHU-1"), energyplus=energyplus)

        assert len(expanded["PlantLoop"]) == 2
        assert len(expanded["CondenserLoop"]) == 1

    def test_a_fatal_preprocessor_message_raises(self, energyplus: EnergyPlusConfig) -> None:
        from idfkit.exceptions import ExpandObjectsError
        from idfkit.simulation import expand_objects

        with pytest.raises(ExpandObjectsError, match="Could not find air handler name"):
            expand_objects(self._vav(energyplus, "No Such AHU"), energyplus=energyplus)
