from __future__ import annotations

from idfkit import IDFDocument

doc: IDFDocument = ...  # type: ignore[assignment]

# --8<-- [start:quickstart]
from idfkit import load_idf, write_idf, save_idf, save_epjson

doc = load_idf("in.idf")
doc["Zone"]["Office"].x_origin = 10.0

# Persist
save_idf(doc, "out.idf")
save_epjson(doc, "out.epJSON")

# Or get the text back instead
idf_text = write_idf(doc)
# --8<-- [end:quickstart]


# --8<-- [start:output-type]
save_idf(doc, "out.idf", output_type="compressed")
# --8<-- [end:output-type]


# --8<-- [start:preserve]
from idfkit import load_idf, write_idf, save_idf

doc = load_idf("building.idf", preserve_formatting=True)
doc["Zone"]["Office"].x_origin = 10.0
save_idf(doc, "building_modified.idf")
# Only the Zone "Office" block is reformatted; everything else is byte-identical.
# --8<-- [end:preserve]


# --8<-- [start:string]
text = write_idf(doc)
assert "Zone," in text
# --8<-- [end:string]


# --8<-- [start:convert]
from idfkit import load_idf, save_epjson

doc = load_idf("building.idf")
save_epjson(doc, "building.epJSON")  # IDF → epJSON
# --8<-- [end:convert]


# --8<-- [start:convert-back]
from idfkit import load_epjson, save_idf

doc = load_epjson("building.epJSON")
save_idf(doc, "building.idf")  # epJSON → IDF
# --8<-- [end:convert-back]


# --8<-- [start:batch]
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
# --8<-- [end:batch]


# --8<-- [start:mistake-preserve-good]
doc = load_idf("building.idf", preserve_formatting=True)
save_idf(doc, "out.idf")
# --8<-- [end:mistake-preserve-good]


# --8<-- [start:mistake-encoding-good]
save_idf(doc, "out.idf")  # UTF-8, unless the model was read from a latin-1 file
# --8<-- [end:mistake-encoding-good]


# --8<-- [start:mistake-compressed-good]
save_idf(doc, "out.idf", output_type="standard")  # lossless (default)
# or
save_idf(doc, "out.idf", output_type="compressed", preserve_formatting=False)
# --8<-- [end:mistake-compressed-good]


# --8<-- [start:mistake-empty-good]
doc.output_table_summary_reports.add(reports=[{"report_name": "AllSummary"}])
save_idf(doc, "out.idf")  # Output:Table:SummaryReports, AllSummary;
# --8<-- [end:mistake-empty-good]
