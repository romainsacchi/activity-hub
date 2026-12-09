"""Capture and compare inventory quantities across a calculation's reference flows."""

import json
from collections import Counter
from math import isfinite
from operator import contains, eq, ge, le, ne

import numpy as np

from .results import TABLE_EXPORT_TYPES, labelled_result, result_metadata, table_delimited, table_workbook, write_tables


INVENTORY_FIELDS = {
    "biosphere": ("name", "categories", "type", "unit", "database"),
    "technosphere": ("product", "name", "location", "unit", "database"),
}
TEXT_TESTS = {
    "contains": contains,
    "does-not-contain": lambda value, query: not contains(value, query),
    "equals": eq,
    "does-not-equal": ne,
    "starts-with": str.startswith,
    "does-not-start-with": lambda value, query: not value.startswith(query),
    "ends-with": str.endswith,
    "does-not-end-with": lambda value, query: not value.endswith(query),
}
AMOUNT_TESTS = {"equals": eq, "does-not-equal": ne, "at-least": ge, "at-most": le}


class CapturedResults:
    def __init__(self, folder):
        self.folder = folder
        self.inventory = folder / "inventory"
        self.inventory.mkdir(parents=True)
        self.identifiers = set()
        self.characterized = set()

    def record(self, index, row, lca):
        write_tables(self.folder, index, lca)
        biosphere = lca.dicts.biosphere.reversed
        cf_columns = lca.characterization_matrix.tocoo(copy=False).col
        self.characterized.update(int(biosphere[int(column)]) for column in cf_columns)
        if row["categoryIndex"] != 0:
            return

        columns = {
            "biosphere": (np.asarray(lca.inventory.sum(axis=1)).ravel(), biosphere),
            "technosphere": (lca.supply_array * lca.technosphere_matrix.diagonal(), lca.dicts.activity.reversed),
        }
        quantities = {}
        for kind, (values, labels) in columns.items():
            identifiers = [int(labels[i]) for i in range(len(values))]
            self.identifiers.update(identifiers)
            quantities[kind] = dict(zip(identifiers, values.tolist(), strict=True))
        (self.inventory / f"{index}.json").write_text(json.dumps(quantities, allow_nan=False), encoding="utf-8")

    def save_labels(self):
        labels = result_metadata(sorted(self.identifiers))
        rows = {identifier: labelled_result(identifier, labels.get(identifier)) for identifier in self.identifiers}
        path = self.inventory / "labels.json"
        path.write_text(json.dumps({"rows": rows, "characterized": sorted(self.characterized)}), encoding="utf-8")


def inventory_report(job, query, format):
    job.collect()
    kind = query.get("inventory", "biosphere")
    coverage = query.get("coverage", "all") if kind == "biosphere" else "all"
    if job.kind != "calculation" or job.state != "complete" or kind not in INVENTORY_FIELDS:
        raise ValueError("Choose a completed calculation and an available inventory.")
    if coverage not in {"all", "with", "without"}:
        raise ValueError("Choose a characterization-factor filter.")
    scores = job.result["scores"]
    scenario = query.get("scenario", scores[0].get("scenario", ""))
    cases = [(index, item) for index, item in enumerate(scores)
             if item.get("scenario", "") == scenario and item["categoryIndex"] == 0]
    if not cases:
        raise ValueError("Choose an available inventory scenario.")

    folder = job.path / "analysis" / "inventory"
    if not (folder / "labels.json").is_file():
        raise ValueError("Run this calculation again to compare its inventories.")
    labels = json.loads((folder / "labels.json").read_text(encoding="utf-8"))
    amounts = [json.loads((folder / f"{index}.json").read_text(encoding="utf-8"))[kind] for index, _ in cases]
    characterized = set(map(str, labels["characterized"]))
    names = [item["referenceFlow"] for _, item in cases]
    repeats = Counter(names)
    references = [f"{name} (reference flow {item['referenceIndex'] + 1})" if repeats[name] > 1 else name
                  for name, (_, item) in zip(names, cases, strict=True)]
    fields = INVENTORY_FIELDS[kind]
    columns = {**dict.fromkeys(fields), **{f"flow-{i}": i for i in range(len(amounts))}}
    rows = inventory_rows(labels["rows"], amounts, characterized, coverage, query, columns)
    headings = [*(field.title() for field in fields), *references]
    if format in TABLE_EXPORT_TYPES:
        values = [[*(row[field] for field in fields), *row["values"]] for row in rows]
        if format == "xlsx":
            return table_workbook(headings, values)
        return table_delimited(headings, values, format)

    offset = int(query.get("offset", 0))
    if offset < 0:
        raise ValueError("Choose a valid inventory offset.")
    return {"fields": fields, "headings": headings, "rows": rows[offset:offset + 100], "total": len(rows), "offset": offset}


def inventory_rows(labels, columns, characterized, coverage, query, schema):
    filters = query.get("q", "").casefold().split()
    omit_zeros = query.get("hideZeros") == "true"
    match_columns, column_filters = inventory_filters(query, schema)
    sort_order = inventory_sort(query, schema)
    rows = []
    for identifier in set().union(*columns):
        if coverage == "with" and identifier not in characterized:
            continue
        if coverage == "without" and identifier in characterized:
            continue
        label = labels[identifier]
        haystack = " ".join(str(value) for value in label.values()).casefold()
        if not all(word in haystack for word in filters):
            continue
        values = [column.get(identifier, 0) for column in columns]
        if omit_zeros and not any(values):
            continue
        row = {**label, "values": values}
        if not column_filters or match_columns(group(row) for group in column_filters):
            rows.append(row)
    rows.sort(key=lambda row: (row["name"].casefold(), row["database"], row["id"]))
    for key, descending in reversed(sort_order):
        rows.sort(key=key, reverse=descending)
    return rows


def inventory_filters(query, schema):
    settings = json.loads(query.get("columnFilters", "{}"))
    if not isinstance(settings, dict):
        raise ValueError("Choose valid inventory column filters.")
    groups = settings.get("columns", [])
    if not isinstance(groups, list) or not all(isinstance(group, dict) for group in groups):
        raise ValueError("Choose valid inventory column filters.")
    return match_mode(settings), [inventory_filter_group(group, schema) for group in groups]


def match_mode(settings):
    mode = settings.get("match", "all")
    if mode not in ("all", "any"):
        raise ValueError("Choose whether to match all or any inventory conditions.")
    return all if mode == "all" else any


def inventory_filter_group(group, schema):
    column, index = inventory_column(group, schema)
    conditions = group.get("conditions")
    if not isinstance(conditions, list) or not conditions or not all(isinstance(test, dict) for test in conditions):
        raise ValueError("Give each inventory column filter at least one condition.")
    tests = [inventory_condition(condition, numeric=index is not None) for condition in conditions]
    match = match_mode(group)

    def matches(row):
        value = str(row[column]) if index is None else row["values"][index]
        return match(test(value) for test in tests)

    return matches


def inventory_condition(condition, *, numeric):
    operator = condition.get("operator")
    value = condition.get("value")
    if not isinstance(operator, str) or not isinstance(value, str):
        raise ValueError("Choose an inventory filter condition and enter its value.")
    if numeric:
        lower = inventory_amount(value)
        if operator == "between":
            upper = inventory_amount(condition.get("upper"))
            if upper < lower:
                raise ValueError("Enter a minimum no greater than the maximum inventory amount.")
            return lambda amount: lower <= amount <= upper
        if operator in AMOUNT_TESTS:
            return lambda amount: AMOUNT_TESTS[operator](amount, lower)
    elif operator in TEXT_TESTS:
        compare = TEXT_TESTS[operator]
        if condition.get("caseSensitive") is True:
            return lambda text: compare(text, value)
        folded = value.casefold()
        return lambda text: compare(text.casefold(), folded)
    raise ValueError("Choose a filter condition that applies to this inventory column.")


def inventory_amount(value):
    if not isinstance(value, str):
        raise ValueError("Enter a finite inventory amount.")
    try:
        amount = float(value)
    except (TypeError, ValueError):
        raise ValueError("Enter a finite inventory amount.") from None
    if not isfinite(amount):
        raise ValueError("Enter a finite inventory amount.")
    return amount


def inventory_column(settings, schema):
    column = settings.get("column")
    if not isinstance(column, str) or column not in schema:
        raise ValueError("Choose an available inventory column.")
    return column, schema[column]


def inventory_sort(query, schema):
    order = json.loads(query.get("sort", "[]"))
    if not isinstance(order, list) or not all(isinstance(item, dict) for item in order):
        raise ValueError("Choose valid inventory sort columns.")
    keys = []
    for item in order:
        column, index = inventory_column(item, schema)
        direction = item.get("direction")
        if direction not in ("asc", "desc"):
            raise ValueError("Choose ascending or descending inventory order.")
        if index is None:
            key = lambda row, field=column: str(row[field]).casefold()
        else:
            key = lambda row, position=index: row["values"][position]
        keys.append((key, direction == "desc"))
    return keys
