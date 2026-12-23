# Writing output

idfkit serializes `IDFDocument` to both EnergyPlus formats. Each format has a pair of functions: `write_*` returns the serialized text, `save_*` puts it on disk. Pick the `idf` pair for `.idf` (what `energyplus` expects by default) or the `epjson` pair for the JSON variant.

## When to use

- You've finished editing a document and want to persist it to disk.
- You want an IDF string (without writing to disk) for inspection or testing.
- You're converting between IDF and epJSON.
- You need byte-identical output for unmodified objects (lossless round-trip).

## Quick start

```python
from idfkit import load_idf, write_idf, save_idf, save_epjson

doc = load_idf("in.idf")
doc["Zone"]["Office"].x_origin = 10.0

# Persist
save_idf(doc, "out.idf")
save_epjson(doc, "out.epJSON")

# Or get the text back instead
idf_text = write_idf(doc)
```

## Core API

| Symbol | Purpose |
|---|---|
| `write_idf(doc, output_type="standard", *, preserve_formatting=None)` | Serialize to IDF and return the text. Never touches the disk. |
| `save_idf(doc, path, encoding=None, output_type="standard", *, preserve_formatting=None, newline=None)` | Serialize to IDF and write it to `path`. |
| `write_epjson(doc, indent=2, *, preserve_formatting=None)` | Serialize to epJSON and return the text. Never touches the disk. |
| `save_epjson(doc, path, indent=2, *, preserve_formatting=None)` | Serialize to epJSON and write it to `path`. |
| `idfkit.writers.convert_idf_to_epjson(src, dst)` | Convenience converter. |
| `idfkit.writers.convert_epjson_to_idf(src, dst)` | Convenience converter. |
| `IDFWriter(doc, output_type=...)` | Lower-level writer with a `to_string()` method. |
| `EpJSONWriter(doc)` | Lower-level epJSON writer. |

## Output formatting modes

`output_type=` on `write_idf` and `save_idf` mirrors eppy's `idf.outputtype`:

- `"standard"` (default) — full `!- Field Name` comments, one field per line. Best for hand editing.
- `"nocomment"` — one field per line, no comments. Smaller, still diff-friendly.
- `"compressed"` — entire object on one line. Best for parametric runs that produce thousands of files.

```python
save_idf(doc, "out.idf", output_type="compressed")
```

epJSON formatting is controlled by `indent`, as `json.dumps` takes it (default 2; a whitespace string such as `"\t"`; `indent=None` for single-line output).

## File suffixes and argument order

`save_idf()` refuses a `.epJSON` or `.json` path and `save_epjson()` a `.idf` or `.imf` one with `ValueError`, since EnergyPlus picks its reader by suffix; `doc.save()` writes IDF, so save a model loaded from epJSON with `save_epjson(doc, path)`. Both raise `TypeError` when the document is not the first argument.

## Encoding

`save_idf` and `IDFWriter.write_to_file` write a model back in the encoding its IDF file was read in: UTF-8 or latin-1. A UTF-8 byte-order mark the file had is written back only by a lossless `preserve_formatting` save, never into regenerated text or the files idfkit hands EnergyPlus. A document built in code, read from epJSON or read from an all-ASCII file is written as UTF-8. EnergyPlus needs UTF-8: in latin-1, a name such as `Zürich` stops the run on every release from 8.9 to 26.2. `simulate()`, `expand_objects()` and `migrate()` therefore always hand EnergyPlus UTF-8, whatever the model was read from; pass `encoding="utf-8"` when you save a model read from a latin-1 file and run it yourself. A name that latin-1 cannot hold (`办公室`) raises `UnicodeEncodeError` when saved to a latin-1 model. EnergyPlus 8.9 and 9.0 also refuse a name that *begins* with a non-ASCII letter (`Łódź`), in any encoding.

## Line endings

`save_idf` writes a model back with the line ending its IDF file was read with, so a Windows (CRLF) file stays CRLF, on the lossless path (edited and added objects included) and on the formatting path. `write_idf` returns the lossless text in the source's line ending and formatted text with `\n`. Pass `newline="\n"` or `newline="\r\n"` to `save_idf` to choose; a document not read from an IDF file gets the platform's own.

## Values IDF cannot hold

IDF has no quoting: `,` and `;` end a value and `!` starts a comment. `write_idf`/`save_idf` raise `ValueError` naming the object and field when a name or value holds one, such as `doc.add("Zone", "Office, North")` or an epJSON zone named `A,B`, rather than writing a file that no longer reads back. Rename the object, or save as epJSON, which can hold them.

epJSON keys each object by its name, so two objects of one type sharing a name cannot both be written: `write_epjson`/`save_epjson` raise `DuplicateObjectError` rather than keep only the last. Two objects with a blank optional name (two `SurfaceProperty:HeatTransferAlgorithm:Construction` written `, ,`) are the case that arises; name them first. Types with no Name field at all (`Output:Variable`) get generated keys and are unaffected.

Neither format can hold NaN or infinity. `write_idf`/`save_idf` and `write_epjson`/`save_epjson` raise `ValueError` naming the object and field (`Material 'Brick' field 'thickness' is nan`), rather than writing `nan` into an IDF or `NaN` into an epJSON file, which EnergyPlus refuses or misreads far from the cause. Assignment and `add()` already refuse them, so this catches only a value written straight into `obj.data`.

## Lossless round-trips (IDF only)

To preserve every byte of whitespace, comments, and object ordering for objects you didn't touch, pair `load_idf(..., preserve_formatting=True)` with `save_idf(...)`:

```python
from idfkit import load_idf, write_idf, save_idf

doc = load_idf("building.idf", preserve_formatting=True)
doc["Zone"]["Office"].x_origin = 10.0
save_idf(doc, "building_modified.idf")
# Only the Zone "Office" block is reformatted; everything else is byte-identical.
```

When `preserve_formatting=None` (the default) and the document has a CST attached (i.e. parsed with `preserve_formatting=True`), the writer auto-detects and uses lossless mode. Setting `output_type="nocomment"` or `"compressed"` disables lossless mode because those modes intentionally reformat every object.

For epJSON, lossless is all-or-nothing: any mutation falls back to the standard writer.

## Mode interactions

| `preserve_formatting` | `output_type` | Behaviour |
|---|---|---|
| `None` (default) | `"standard"` | Lossless if a CST is attached, otherwise standard formatting. |
| `None` (default) | `"nocomment"` / `"compressed"` | Always standard formatting (lossless suppressed). |
| `True` | `"standard"` | Lossless. Raises if no CST is attached. |
| `False` | any | Always standard formatting. |

## Strings vs. files

`write_idf` and `write_epjson` return the serialized string and never touch the disk. Given a path in place of `output_type` or `indent` (the 0.x `write_idf(doc, "out.idf")`), they raise `ValueError` or `TypeError` naming the `save_*` call to use instead of returning text. Useful for tests:

```python
text = write_idf(doc)
assert "Zone," in text
```

## Format conversion

```python
from idfkit import load_idf, save_epjson

doc = load_idf("building.idf")
save_epjson(doc, "building.epJSON")  # IDF → epJSON
```

Or in the other direction:

```python
from idfkit import load_epjson, save_idf

doc = load_epjson("building.epJSON")
save_idf(doc, "building.idf")  # epJSON → IDF
```

The explicit converters `idfkit.writers.convert_idf_to_epjson` and `convert_epjson_to_idf` skip the round-trip through Python and stream directly between the two formats — use them in scripts that don't need to inspect the document in between.

## Batch writing

If you generate many output files in a loop, reuse the document where you can and prefer the compressed writer to keep disk and I/O down:

```python
from pathlib import Path
from idfkit import load_idf, save_idf

base = load_idf("base.idf")
out_dir = Path("runs")
out_dir.mkdir(exist_ok=True)

for wwr in (0.2, 0.3, 0.4, 0.5):
    doc = base.copy()
    from idfkit import set_wwr

    set_wwr(doc, wwr)
    save_idf(doc, out_dir / f"wwr_{int(wwr * 100)}.idf", output_type="compressed")
```

## Common mistakes

!!! failure "expecting byte-identical output without `preserve_formatting=True` on the loader"

    ```python
    doc = load_idf("building.idf")             # no CST
    save_idf(doc, "out.idf")                   # reformatted, NOT byte-identical
    doc.save()                                 # over building.idf: its ! comments are gone
    ```

    Saving such a document over the commented file it was read from (`doc.save()`, or `save_idf` to the same path) warns with `FormattingLossWarning`: the comments are dropped and the objects re-sorted. Passing `preserve_formatting=` to `save_idf` says you chose, and does not warn.

!!! success "pair load + save"

    ```python
    doc = load_idf("building.idf", preserve_formatting=True)
    save_idf(doc, "out.idf")
    ```

!!! failure "latin-1 for IDF"

    ```python
    save_idf(doc, "out.idf", encoding="latin-1")    # EnergyPlus refuses non-ASCII names in latin-1
    ```

!!! success "let the default win"

    ```python
    save_idf(doc, "out.idf")  # UTF-8, unless the model was read from a latin-1 file
    ```

!!! failure "mixing `output_type="compressed"` with lossless expectations"

    ```python
    doc = load_idf("building.idf", preserve_formatting=True)
    save_idf(doc, "out.idf", output_type="compressed")    # CST is ignored when output_type isn't "standard"
    ```

!!! success "be explicit about your intent"

    ```python
    save_idf(doc, "out.idf", output_type="standard")  # lossless (default)
    # or
    save_idf(doc, "out.idf", output_type="compressed", preserve_formatting=False)
    ```

!!! failure "saving an empty group-only object to IDF"

    ```python
    doc.add("Output:Table:SummaryReports")    # no reports
    save_idf(doc, "out.idf")                   # writes `Output:Table:SummaryReports,;` — EnergyPlus: Severe
    ```

    A nameless type whose only fields are an extensible group (`Output:Diagnostics`, `Output:Table:SummaryReports`, `OutdoorAir:NodeList`, `EnergyManagementSystem:GlobalVariable`, the `GroundHeatTransfer` face types) is written as `Type,;` when it holds no groups. EnergyPlus reads that as one blank group: a warning for `Output:Diagnostics`, a Severe for `Output:Table:SummaryReports`, a refused input for `OutdoorAir:NodeList` and `EnergyManagementSystem:GlobalVariable`. IDF cannot carry such an object empty; only epJSON can. It does nothing in EnergyPlus anyway, and `validate_document` reports it as `W004`: fill it in or remove it.

!!! success "give it at least one group"

    ```python
    doc.output_table_summary_reports.add(reports=[{"report_name": "AllSummary"}])
    save_idf(doc, "out.idf")  # Output:Table:SummaryReports, AllSummary;
    ```

## Related

- [parsing-idf-epjson.md](parsing-idf-epjson.md) — the loader side, including `preserve_formatting`.
- [document-and-objects.md](document-and-objects.md) — what you write out.
- API docs: [py.idfkit.com/api/writer/](https://py.idfkit.com/api/writer/)
