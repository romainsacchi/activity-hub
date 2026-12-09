"""Compare elementary flow or process contributions from a saved calculation."""

from math import isfinite

import numpy as np

from activity_browser.bwutils.contribution_values import (
    contribution_row_order,
    normalize_contributions,
    sort_contribution_values,
)
from activity_browser.bwutils.export_names import lca_export_basename

from .results import GROUPS, TEXT_TABLE_DELIMITERS, table_delimited, table_rows, table_workbook

DIMENSIONS = {
    "reference": ("referenceIndex", "referenceFlow"),
    "category": ("categoryIndex", "category"),
    "scenario": ("scenario", "scenario"),
}


def contribution_comparison(job, query, format):
    job.collect()
    kind = query.get("kind")
    axis = query.get("compare")
    if job.kind != "calculation" or job.state != "complete" or kind not in {"elementary", "process"} or axis not in DIMENSIONS:
        raise ValueError("Choose an available contribution comparison.")
    scores = job.result["scores"]
    selected = int(query.get("case", 0))
    key, label = DIMENSIONS[axis]
    if not 0 <= selected < len(scores) or key not in scores[selected]:
        raise ValueError("Choose a reference flow, impact category, and scenario in this calculation.")
    anchor = scores[selected]
    fixed = [dimension for dimension, _ in DIMENSIONS.values() if dimension != key]
    cases = [(index, row) for index, row in enumerate(scores) if all(row.get(d) == anchor.get(d) for d in fixed)]
    labels = [row[label] for _, row in cases]
    units = [row["unit"] for _, row in cases]
    grouped = query.get("group") in GROUPS
    series = []
    metadata = {}
    for index, _ in cases:
        rows = table_rows(job, {"case": index, "kind": kind, "group": query.get("group", "none"), "q": query.get("q", "")})
        case = {}
        for row in rows:
            identifier = row["name"] if grouped else row["id"]
            metadata[identifier] = row
            case[identifier] = row["value"]
        series.append(case)
    identifiers = list(metadata)
    contributions = np.array([[case.get(identifier, 0) for identifier in identifiers] for case in series], dtype=float)
    relative = query.get("values") == "relative"
    total_range = query.get("basis") == "range"
    if relative:
        contributions = normalize_contributions(contributions, total_range)
    limit_type = query.get("limitType", "percent")
    limit = float(query.get("limit", 5))
    if not isfinite(limit):
        raise ValueError("Choose a finite contribution cutoff.")
    if limit_type in {"percent", "cum_percent"}:
        limit /= 100
    visible = np.zeros_like(contributions)
    for index, row in enumerate(contributions):
        if row.any():
            total = np.abs(row).sum() if total_range else row.sum()
            top = sort_contribution_values(row, limit, limit_type, total)
            visible[index, top[:, 1].astype(int)] = top[:, 0]
    remaining = contributions - visible
    rest = [np.maximum(remaining, 0).sum(axis=1), np.minimum(remaining, 0).sum(axis=1)]
    visible_columns = np.flatnonzero(visible.any(axis=0))
    order = visible_columns[contribution_row_order(visible[:, visible_columns].T)]
    headers = ["Contributor", "Product", "Location", "Database", "Categories", *[
        f"{name} ({'%' if relative else unit})" for name, unit in zip(labels, units)
    ]]
    rows = [[title, "", "", "", "", *values.tolist()] for title, values in zip(
        ("Score", "Rest (+)", "Rest (-)"), [contributions.sum(axis=1), *rest],
    )]
    contributors = []
    for index in order:
        row = metadata[identifiers[index]]
        rows.append([row[field] for field in ("name", "product", "location", "database", "categories")]
                    + visible[:, index].tolist())
        contributors.append(" | ".join(row[field] for field in ("name", "product", "location", "database", "categories") if row[field]))

    if format in TEXT_TABLE_DELIMITERS:
        return table_delimited(headers, rows, format)
    if format == "xlsx":
        return table_workbook(headers, rows)
    title = "Elementary flow contributions" if kind == "elementary" else "Process contributions"
    return {
        "headers": headers, "rows": rows,
        "filename": lca_export_basename(job.result["setup"], title, axis, "relative" if relative else "absolute",
                                        *(anchor.get(dimension) for _, dimension in DIMENSIONS.values() if dimension != label)),
        "plot": {
            "title": title, "groups": labels, "series": [*contributors, "Rest (+)", "Rest (-)"],
            "values": np.column_stack((visible[:, order], *rest)).tolist(),
            "unit": "%" if relative else units[0] if len(set(units)) == 1 else "Impact",
            "groupUnits": dict(zip(labels, units)), "seriesUnits": {}, "stacked": True,
        },
    }
