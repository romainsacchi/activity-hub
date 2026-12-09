"""LCIA comparisons over a completed browser calculation."""

import numpy as np

from activity_browser.bwutils.export_names import (
    flip_export_slug,
    lca_export_basename,
    lcia_compare_export_slug,
    relativity_export_slug,
)
from activity_browser.bwutils.lcia_overview import (
    LCIA_COMPARE_LABELS,
    LCIACompareMode,
    build_score_comparison,
    compare_mode_supports_flip,
    score_compare_modes,
)

from .results import TEXT_TABLE_DELIMITERS, table_workbook


def score_comparison(job, query, format):
    job.collect()
    if job.kind != "calculation" or job.state != "complete":
        raise ValueError("Choose a completed LCA calculation.")
    scores = job.result["scores"]
    flows = {row["referenceIndex"]: row for row in scores}
    categories = {row["categoryIndex"]: row for row in scores}
    scenario_labels = list(dict.fromkeys(row["scenario"] for row in scores if "scenario" in row))
    scenarios = {name: index for index, name in enumerate(scenario_labels)}
    modes = score_compare_modes(len(flows), len(categories), len(scenarios))
    compare = LCIACompareMode(query.get("compare", LCIACompareMode.REFERENCE_FLOWS))
    method = int(query.get("method", 0))
    scenario = int(query.get("scenario", 0))
    if compare not in modes or method not in categories or not 0 <= scenario < max(1, len(scenarios)):
        raise ValueError("Choose a comparison, impact category, and scenario available in this calculation.")
    relative = query.get("relative") == "true"
    flipped = query.get("flipped") == "true" and compare_mode_supports_flip(compare)

    matrix = np.empty((len(flows), len(categories), max(1, len(scenarios))))
    for row in scores:
        matrix[row["referenceIndex"], row["categoryIndex"], scenarios.get(row.get("scenario"), 0)] = row["score"]
    category_labels = [categories[index]["category"] for index in range(len(categories))]
    overview = build_score_comparison(
        matrix, [flows[index]["referenceFlow"] for index in range(len(flows))],
        category_labels, {row["category"]: row["unit"] for row in categories.values()},
        [flows[index].get("referenceFlowDetails", {}) for index in range(len(flows))],
        scenario_labels=scenario_labels, compare=compare, relative=relative, method_index=method,
        scenario_index=scenario, flip_groups=flipped,
    )
    frame = overview.table_df
    if format in TEXT_TABLE_DELIMITERS:
        return frame.to_csv(index=False, sep=TEXT_TABLE_DELIMITERS[format]).encode()
    if format == "xlsx":
        return table_workbook(frame.columns.tolist(), frame.itertuples(index=False, name=None))

    method_selected = compare in {LCIACompareMode.REFERENCE_FLOWS, LCIACompareMode.FLOWS_X_SCENARIOS}
    scenario_selected = scenario_labels and compare in {LCIACompareMode.REFERENCE_FLOWS, LCIACompareMode.FLOWS_X_METHODS}
    filename = lca_export_basename(
        job.result["setup"], "LCA scores", lcia_compare_export_slug(compare),
        relativity_export_slug(relative=relative), flip_export_slug(flipped=flipped),
        category_labels[method] if method_selected else None,
        scenario_labels[scenario] if scenario_selected else None,
    )
    return {
        "modes": [{"value": mode.value, "label": LCIA_COMPARE_LABELS[mode]} for mode in modes],
        "filename": filename, "headers": frame.columns.tolist(), "rows": frame.to_numpy().tolist(),
        "panels": [{
            "title": getattr(panel, "title", ""), "groups": panel.group_labels,
            "series": panel.series_labels, "values": panel.values.tolist(), "unit": panel.y_label,
            "groupUnits": panel.group_units, "seriesUnits": getattr(panel, "series_units", {}),
        } for panel in overview.panels or [overview]],
    }
