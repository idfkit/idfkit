# Simulation output fixtures

Files written by a real EnergyPlus 24.1.0 run (build 9d7789a3ac, Linux), copied unedited unless
noted. They pin the parsers to what EnergyPlus actually writes, not to a hand-written guess.

| Fixture | Model and weather | Notes |
|---|---|---|
| `sample.err` | `ExampleFiles/5ZoneAirCooled.idf`, `USA_CO_Golden-NREL.724666_TMY3.epw` | 5 warnings, completed run. Warmup converged: EnergyPlus writes no warmup line for that. |
| `warmup_not_converged.err` | `ExampleFiles/1ZoneUncontrolled.idf` with `Building` maximum and minimum warmup days set to 1, Golden weather | Non-convergence is a **Severe** `CheckWarmupConvergence:` message, one per environment, and the run still completes. |
| `mixed_frequency.csv` | `5ZoneAirCooled.idf`, run period 30 Jan to 2 Feb, Output:Variable `Site Outdoor Air Drybulb Temperature` at Hourly, Daily and Monthly plus `Zone Mean Air Temperature` (SPACE1-1) Daily, `energyplus -r` (ReadVarsESO) | ReadVarsESO ends every line with one space; it is stripped here for the repository's trailing-whitespace hook. |
| `eplustbl.htm` | `5ZoneAirCooled.idf`, zones renamed `SPACE1-1` to `SPACE1_X_1` (an underscore in the `For:` name), `AllSummaryMonthlyAndSizingPeriod` and `ZoneComponentLoadSummary`, an `Output:Table:Monthly` named `Space Gains Monthly` | Trimmed to five whole tables from four reports; the kept markup is verbatim. |

`sample_fatal.err`, `sample.csv`, `sample.rdd`, `sample.mdd`, and the `.eso`/`.mtr` files (see
`generate_eso_fixtures.py`) are older fixtures not covered by this note.
