# EnergyPlus 24.1.0 reference values for `idfkit.thermal`

Every number here came from a real EnergyPlus 24.1.0 (9d7789a3ac, Linux) run, not from a
hand calculation. The models were one-zone boxes (Golden, CO weather, a 7-day run period, built
from `ExampleFiles/1ZoneUncontrolled.idf`) in which every construction below is used by at least one
surface, so EnergyPlus reports it.

- `constructions.idf`: the materials and constructions of those models, verbatim (the spectral data
  set is `TestSpectralDataSet` from `ExampleFiles/AirflowNetwork_MultiZone_SmallOffice.idf`).
- `envelope_summary_opaque.csv`: the *Envelope Summary → Opaque Exterior* rows of `eplustbl.csv`
  (U-Factor with and without film, 3 decimals as EnergyPlus prints them), one row per construction,
  surface tilt and outside boundary condition. `O_THIN` (a 0.01 m²·K/W `Material:NoMass`) isolates
  the film resistances EnergyPlus adds for each tilt and boundary.
- `envelope_summary_fenestration.csv`: the *Exterior Fenestration* rows (Glass U-Factor, SHGC and
  visible transmittance; no frames, so these are the glazing-only values).
- `gas_mixture_fractions.csv`: Glass U-Factor of `G_CLEAR_MIX13` (6 mm clear / 13 mm Argon-Air
  `WindowMaterial:GasMixture` / 6 mm clear) re-run with fractions that do not sum to 1. EnergyPlus ran
  every one with 0 warnings and 0 severe errors.
- `ffactor_nonpositive_r.err`: the `eplusout.err` lines from a run with a
  `Construction:FfactorGroundFloor` of F = 2.0, area 10, exposed perimeter 40 (effective R 0.125),
  which EnergyPlus rejects; that run then ended with a fatal error.
