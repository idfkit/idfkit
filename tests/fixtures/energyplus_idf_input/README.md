# EnergyPlus 24.1.0 reading malformed IDF input

Each `<case>.idf` here was run with EnergyPlus 24.1.0 (build 9d7789a3ac, Linux) as
`energyplus --convert-only -d out <case>.idf`; `<case>.err` is the first six lines of the
`eplusout.err` that run wrote, unedited (the bytes EnergyPlus echoed are kept as written).

| case | input | EnergyPlus 24.1.0 |
| --- | --- | --- |
| `bom` | UTF-8 byte-order mark before `Version` | no input error; converted epJSON has Zones Z1, Z2 |
| `nbsp_latin1` | byte `A0` alone on a line between objects | `Severe ** Line: 3` "... is not a valid Object Type"; Z2 lost |
| `nbsp_utf8` | bytes `C2 A0` alone on a line between objects | `Severe ** Line: 3` "... is not a valid Object Type"; Z2 lost |
| `nbsp_eof` | byte `A0` on a line after the last object | `Severe ** Line: 4` |
| `typo` | `Zone Z0;` (type missing its comma) | `Severe ** Line: 2` "Zone Z0" is not a valid Object Type |

The two `Missing required property` severes are expected: the files hold no `Building` or
`GlobalGeometryRules`. A full run (`-D`) of `ExampleFiles/1ZoneUncontrolled.idf` with the same
edits gave the same verdicts: the BOM run completed, every A0 variant stopped with a fatal error.
