"""Store and query sparse LCI and LCIA result tables for a completed job."""

import csv
import json
from collections import defaultdict
from io import BytesIO, StringIO
from math import fsum, isfinite

import numpy as np

from activity_browser.bwutils.activity_metadata import read_primary_metadata

RESULT_TYPES = {"inventory", "elementary", "process"}
GROUPS = {"name", "product", "location", "database", "unit", "categories", "type"}
EXPORT_FIELDS = ("name", "product", "location", "database", "categories", "unit", "value")
TEXT_TABLE_DELIMITERS = {"csv": ",", "tsv": "\t"}
TABLE_EXPORT_TYPES = {
    "csv": "text/csv; charset=utf-8",
    "tsv": "text/tab-separated-values; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


def result_metadata(ids):
    from bw2data.backends import sqlite3_lci_db

    from activity_browser.bwutils.activity_metadata import read_secondary_metadata

    labels = read_primary_metadata(ids=ids)
    units = read_secondary_metadata(sqlite3_lci_db._filepath, None, ["unit", "categories"], keys=list(labels.index))
    fields = ["id", "name", "product", "location", "database", "unit", "categories", "type"]
    return {row.id: row for row in labels.join(units).reindex(columns=fields).fillna("").itertuples()}


def labelled_result(identifier, label):
    if label is None:
        return {"id": str(identifier), "name": str(identifier), "product": "", "location": "", "database": "",
                "unit": "", "categories": "", "type": ""}
    categories = " › ".join(map(str, label.categories)) if isinstance(label.categories, (tuple, list)) else str(label.categories)
    return {"id": str(identifier), "name": label.name or str(identifier), "product": label.product, "location": label.location,
            "database": label.database, "unit": label.unit, "categories": categories, "type": label.type}


def write_tables(folder, index, lca):
    folder.mkdir(exist_ok=True)
    biosphere = lca.dicts.biosphere.reversed
    activities = lca.dicts.activity.reversed
    columns = {
        "inventory": (np.asarray(lca.inventory.sum(axis=1)).ravel(), biosphere),
        "elementary": (np.asarray(lca.characterized_inventory.sum(axis=1)).ravel(), biosphere),
        "process": (np.asarray(lca.characterized_inventory.sum(axis=0)).ravel(), activities),
    }
    table = {kind: {int(labels[i]): float(value) for i, value in enumerate(values) if value and isfinite(value)}
             for kind, (values, labels) in columns.items()}
    ids = sorted(set().union(*(set(values) for values in table.values())))
    metadata = result_metadata(ids)
    for kind, values in table.items():
        rows = [{**labelled_result(identifier, metadata.get(identifier)), "value": value} for identifier, value in values.items()]
        (folder / f"{index}-{kind}.json").write_text(json.dumps(rows, allow_nan=False), encoding="utf-8")


def table_rows(job, query):
    job.collect()
    index = int(query.get("case", 0))
    kind = query.get("kind")
    if job.kind != "calculation" or job.state != "complete" or kind not in RESULT_TYPES or not 0 <= index < len(job.result["scores"]):
        raise ValueError("Choose an available calculation result.")
    path = job.path / "analysis" / f"{index}-{kind}.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    filters = query.get("q", "").casefold().split()
    if filters:
        rows = [row for row in rows if all(word in " ".join(row[key].casefold() for key in ("name", "product", "location", "database", "categories")) for word in filters)]
    group = query.get("group", "none")
    if group in GROUPS:
        groups = defaultdict(list)
        for row in rows:
            unit = row["unit"] if kind == "inventory" else ""
            groups[(row.get(group) or "Unspecified", unit)].append(row["value"])
        rows = [{"id": None, "name": name, "location": "", "product": "", "database": "", "categories": "", "unit": unit,
                 "value": sum(values)} for (name, unit), values in groups.items()]
    cutoff = float(query.get("cutoff", 0))
    if not isfinite(cutoff) or cutoff < 0 or cutoff > 100:
        raise ValueError("Enter a contribution cutoff between 0 and 100 percent.")
    scale = sum(abs(row["value"]) for row in rows)
    if cutoff and scale:
        rows = [row for row in rows if abs(row["value"]) / scale * 100 >= cutoff]
    rows.sort(key=lambda row: (-abs(row["value"]), row["name"].casefold()))
    unit = job.result["scores"][index]["unit"]
    if kind != "inventory":
        for row in rows:
            row["unit"] = unit
    if query.get("values") == "relative":
        magnitude = sum(abs(row["value"]) for row in rows)
        for row in rows:
            row["value"] = 100 * (row["value"] / magnitude) if magnitude else 0
            row["unit"] = "%"
    return rows


def result_table(job, query):
    offset = int(query.get("offset", 0))
    if offset < 0:
        raise ValueError("Choose a valid result table offset.")
    rows = table_rows(job, query)
    magnitude = fsum(abs(row["value"]) for row in rows)
    result = {"rows": rows[offset:offset + 100], "offset": offset, "total": len(rows),
              "magnitude": magnitude}
    if query.get("plot") == "ranking" and query.get("kind") in {"elementary", "process"}:
        plotted, omitted = rows[:12], rows[12:]
        result["ranking"] = {
            "rows": plotted,
            "positiveOmitted": fsum(row["value"] for row in omitted if row["value"] > 0),
            "avoidedOmitted": fsum(row["value"] for row in omitted if row["value"] < 0),
            "coverage": fsum(abs(row["value"]) for row in plotted) / magnitude if magnitude else 0,
        }
    if identifier := query.get("selected"):
        for index, row in enumerate(rows):
            if row["id"] == identifier:
                result["selected"] = {"row": row, "offset": index // 100 * 100}
                break
        else:
            for row in table_rows(job, {"case": query.get("case", 0), "kind": query.get("kind")}):
                if row["id"] == identifier:
                    result["selected"] = {"row": row, "offset": None}
                    break
    return result


def result_export_rows(job, query):
    rows = table_rows(job, query)
    fields = EXPORT_FIELDS
    context = []
    if query.get("scope") == "resultCase" and query["kind"] in {"elementary", "process"}:
        index = int(query.get("case", 0))
        score = job.result["scores"][index]
        fields += ("Calculation run", "Result case", "Reference flow", "Impact category", "Scenario",
                   "Search", "Grouping", "Minimum share (%)", "Values")
        context = [job.identifier, index + 1, score["referenceFlow"], score["category"], score.get("scenario", ""),
                   query.get("q", ""), query.get("group", "none"), float(query.get("cutoff", 0)), query.get("values", "absolute")]
    return fields, ([*(row[field] for field in EXPORT_FIELDS), *context] for row in rows)


def result_delimited(job, query, format):
    headers, rows = result_export_rows(job, query)
    return table_delimited(headers, rows, format)


def result_xlsx(job, query):
    return table_workbook(*result_export_rows(job, query))


def table_delimited(headers, rows, format):
    response = StringIO()
    writer = csv.writer(response, delimiter=TEXT_TABLE_DELIMITERS[format])
    writer.writerow(headers)
    writer.writerows(rows)
    return response.getvalue().encode()


def table_workbook(headers, rows):
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell

    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet("Results")
    sheet.append(headers)
    for row in rows:
        cells = []
        for value in row:
            if isinstance(value, str):
                value = WriteOnlyCell(sheet, value=value)
                value.data_type = "s"
            cells.append(value)
        sheet.append(cells)
    with BytesIO() as output:
        workbook.save(output)
        return output.getvalue()
