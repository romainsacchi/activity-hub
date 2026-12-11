"""Small Pathways package with controlled matrix and scenario coverage."""

import csv
import json
from io import StringIO
from zipfile import ZIP_DEFLATED, ZipFile


def write_pathways_package(target):
    resources = []
    inputs = [
        ("Policy", 2020, [5, -2]),
        ("Policy", 2030, None),
        ("Policy", 2040, [1, -1]),
        ("Policy", 2050, "corrupt matrix"),
        ("Baseline", 2020, [4, 1]),
        ("Baseline", 2030, [3, 1]),
        ("Baseline", 2040, [2, 1]),
    ]
    columns = ("region", "variables", "year", "value", "unit", "model", "pathway")
    schema = {"fields": [{"name": name, "type": {"year": "integer", "value": "number"}.get(name, "string")}
                         for name in columns]}
    matrix_columns = ("index of activity", "index of product", "value", "uncertainty type",
                      "loc", "scale", "shape", "minimum", "maximum", "negative", "flip")
    mappings = {
        variable: {"dataset": [{"name": "activity A", "reference product": "product A", "unit": "kilogram"}],
                   "scenario variable": variable}
        for variable in ("Electricity supply", "Industrial heat", "Hydrogen demand")
    }

    with ZipFile(target, "w", ZIP_DEFLATED) as archive:
        def add(path, content, *, name=None, **metadata):
            resources.append({"name": name or path.rsplit("/", 1)[-1].split(".")[0].lower(), "path": path, **metadata})
            archive.writestr(path, content)

        def csv_data(header, rows, delimiter=","):
            text = StringIO(newline="")
            writer = csv.writer(text, delimiter=delimiter)
            writer.writerow(header)
            writer.writerows(rows)
            return text.getvalue()

        observations = [("EUR", "Electricity supply", year, 1, "kilogram", "remind", pathway)
                        for pathway, year, _ in inputs]
        observations.extend([
            ("EUR", "Industrial heat", 2050, 1, "kilogram", "remind", "Policy"),
            ("EUR", "Industrial heat", 2050, 2, "megajoule", "remind", "Policy"),
            ("EUR", "Hydrogen demand", 2040, 1, "cubic meter", "remind", "Baseline"),
        ])
        add("scenario_data.csv", csv_data(columns, observations),
            name="scenario_data", profile="tabular-data-resource", schema=schema)
        add("mapping.yaml", json.dumps(mappings))
        add("exchanges.json", "[]")
        add("labels.json", "[]")
        add("classifications.csv", "name,reference product,classification_system,classification_code\n"
            "activity A,product A,CPC,15310\nactivity C,product C,CPC,011\n")
        for pathway, year, amounts in inputs:
            base = f"inventories/remind/{pathway}/{year}"
            if amounts is None:
                add(f"{base}/A_matrix_index.csv", "activity A;product A;kilogram;EUR;0\n")
                continue
            add(f"{base}/A_matrix_index.csv", "activity A;product A;kilogram;EUR;0\n"
                "activity B;product B;kilogram;CH;13\nactivity C;product C;kilogram;CH;27\n")
            add(f"{base}/B_matrix_index.csv", "Carbon dioxide, fossil;air;unspecified;kilogram;0\n"
                "Water;water;unspecified;cubic meter;7\n")
            matrix = [(0, 0, 1, 0, 1, "", "", "", "", 0, 0),
                      (13, 13, 1, 0, 1, "", "", "", "", 0, 0),
                      (27, 27, 1, 0, 1, "", "", "", "", 0, 0),
                      (0, 13, 1, 0, 1, "", "", "", "", 0, 1),
                      (0, 27, 1, 0, 1, "", "", "", "", 0, 1)]
            add(f"{base}/A_matrix.csv", csv_data(matrix_columns, matrix, ";") if isinstance(amounts, list) else amounts)
            emissions = amounts if isinstance(amounts, list) else [1, 0]
            add(f"{base}/B_matrix.csv", csv_data(matrix_columns,
                [(key, 0, value, 0, value, "", "", "", "", 0, 0) for key, value in zip((0, 13), emissions, strict=True)]
                + [(27, 7, 1, 0, 1, "", "", "", "", 0, 0)], ";"))
        archive.writestr("datapackage.json", json.dumps({
            "profile": "data-package", "name": "pathways-controlled", "description": "Controlled test inventory",
            "contributors": [{"title": "Activity Hub"}], "resources": resources,
        }))
