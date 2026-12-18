# Geometry fixtures from real EnergyPlus runs

Every file here is output of EnergyPlus 24.1.0 (design-day-only runs of small models built with idfkit),
trimmed to the lines the tests read. Nothing is hand-written.

- `zone_volume_energyplus.json`: single-zone models (closed, open and T-junction shells, sloped roofs,
  a `Floor:Adiabatic` floor, a zone with an origin and relative north). Each case keeps its surfaces,
  the Volume EnergyPlus wrote on the eio `Zone Information` line (Zone volume autocalculated) and the
  `CalculateZoneVolume` method or severe-error line of `eplusout.err`. Read by
  `tests/test_geometry_zone_metrics.py`.
- `interzone_relative_energyplus.eio`: the `HeatTransfer Surface` lines (`Output:Surfaces:List,
  DetailsWithVertices`) of a two-zone `Relative` model, zone A at origin (100, 50, 0) and zone B at
  (110, 52, 0) turned 90 degrees, after `intersect_and_match`. EnergyPlus writes the vertices in world
  coordinates. Read by `tests/test_surface_matching.py`.
