"""Pathways assessment scopes, runtime compatibility, and computed coverage."""

from collections import defaultdict
from copy import copy
from importlib.metadata import version
import json
import logging
from pathlib import Path

from activity_browser.mod.pathways_assessment import SkippedCombination, observe_assessment


LOGGER = logging.getLogger(__name__)
# Pathways 1.0.3 does not pass a pathway or year to EdgeLCIA. Its adapter
# also replaces the MultiLCA inventories when a method uses technosphere CFs.
STATIC_EDGES = (
    ("ImpactWorld+ 2.1", "Climate change, short term", "midpoint"),
    ("ImpactWorld+ 2.1", "Climate change, long term", "midpoint"),
    ("AWARE 2.0", "Country", "all", "yearly"),
)
RESULT_DIMENSIONS = ("act_category", "variable", "year", "region", "location", "model", "scenario", "impact_category")


def catalogue(engine, legacy):
    from pathways import lcia

    path = lcia.LCIA_METHODS_EI310 if engine.ei_version == "3.11" else lcia.LCIA_METHODS_EI311
    regular = [
        {"id": name, "label": name, "unit": item.get("unit"), "category": name}
        for item in json.loads(path.read_text(encoding="utf-8"))
        if (name := " - ".join(item["name"])) in engine.lcia_methods
    ]
    capabilities = {"methods": [], "models": [], "blocker": ""}
    if engine.ei_version != "3.11":
        capabilities["blocker"] = "The bundled Pathways edges methods are verified for ecoinvent 3.11."
    elif not legacy:
        capabilities["blocker"] = "The selected Pathways runtime has no verified Activity Hub edges adapter."
    else:
        try:
            capabilities.update(_edges_catalogue())
        except (ImportError, OSError, ValueError) as error:
            LOGGER.warning("The Pathways edges catalogue is unavailable: %s", error)
            capabilities["blocker"] = "The selected runtime is missing the bundled edges methods or IAM topologies."
    return {"methodDetails": regular, "edges": capabilities}


def _edges_catalogue():
    from edges.filesystem_constants import DATA_DIR
    from edges.utils import get_available_methods, load_builtin_topologies

    if version("edges") != "1.5.2":
        return {"blocker": "Pathways edges currently requires the verified edges 1.5.2 runtime."}
    available = set(get_available_methods())
    models = sorted(name for name in load_builtin_topologies() if not name.startswith("ei"))
    methods = []
    for method in STATIC_EDGES:
        if method not in available:
            continue
        metadata = json.loads((DATA_DIR / ("_".join(method) + ".json")).read_text(encoding="utf-8"))
        if metadata.get("parameters") or metadata.get("scenarios") or metadata.get("interpolation"):
            continue
        if not metadata["exchanges"] or any(
            row["supplier"]["matrix"] != "biosphere" or "formula" in row or "value_expression" in row
            or type(row.get("value")) not in {float, int}
            for row in metadata["exchanges"]
        ):
            continue
        methods.append({"id": list(method), "label": " · ".join(method), "unit": metadata.get("unit"), "category": str(method)})
    return {"methods": methods, "models": models,
            "blocker": "" if methods and models else "No compatible bundled edges methods and IAM topologies were found."}


def _compute_inventory(engine, key, regions, variables, config):
    import numpy as np
    import pandas as pd

    model, pathway, year = key
    family = config["family"]
    method_argument = ({"edges_methods": [tuple(method) for method in config["methods"]]}
                       if family == "edges" else {"methods": config["methods"]})
    # Each batch uses one exact inventory. Pathways sizes its result locations
    # from the first inventory and would otherwise reuse that set across years.
    batch = copy(engine)
    batch.filepaths = [file for file in engine.filepaths
                       if Path(file).parts[-4:-1] == (model, pathway, str(year))]
    batch.scenarios = engine.scenarios.sel(
        model=[model], pathway=[pathway], year=[year], region=regions, variables=variables,
    ).copy(deep=True)
    batch.classifications = engine.classifications.copy()
    batch.reverse_classifications = {category: list(values) for category, values in engine.reverse_classifications.items()}
    observed = set()
    batch.scenarios.attrs["units"] = {variable: config["variableUnits"][variable][0] for variable in variables}
    with observe_assessment(family, observed, batch.classifications, engine.classification_system):
        batch.calculate(models=[model], scenarios=[pathway], years=[year], regions=regions,
                        variables=variables, multiprocessing=False, **method_argument)
    if batch.lca_results is None:
        raise ValueError("Pathways could not load the inventory matrices for this combination.")
    results = batch.lca_results
    values = results.values
    valid = {}
    for region in regions:
        for variable in variables:
            identity = (*key, region, variable)
            if (region, variable) not in observed:
                valid[identity] = ("skipped", "Pathways did not compute this combination.")
            elif not np.isfinite(results.sel(region=region, variable=variable).values).all():
                valid[identity] = ("failed", "Pathways returned a non-finite contribution.")
            else:
                valid[identity] = ("computed", "")
    indices = np.where(np.isfinite(values) & (values != 0))
    frame = pd.DataFrame({
        **{dim: results.coords[dim].values[index] for dim, index in zip(results.dims, indices, strict=True)},
        "value": values[indices],
    })
    if any(status != "computed" for status, _ in valid.values()):
        computed = [valid[(*key, region, variable)][0] == "computed"
                    for region, variable in zip(frame["region"], frame["variable"], strict=True)]
        frame = frame.loc[pd.Series(computed, index=frame.index, dtype=bool)]
    return valid, frame


def _run_inventory(engine, key, regions, variables, config, outcomes, frames):
    try:
        computed, frame = _compute_inventory(engine, key, regions, variables, config)
    except Exception as error:
        # Isolate an individual failure without making the other selected
        # combinations depend on its provider, units or numerical result.
        if len(regions) > 1:
            for region in regions:
                _run_inventory(engine, key, [region], variables, config, outcomes, frames)
        elif len(variables) > 1:
            for variable in variables:
                _run_inventory(engine, key, regions, [variable], config, outcomes, frames)
        else:
            LOGGER.warning("Pathways could not assess %s", (*key, regions[0], variables[0]), exc_info=True)
            status = "skipped" if isinstance(error, SkippedCombination) else "failed"
            outcomes[(*key, regions[0], variables[0])] = (status, str(error) or type(error).__name__)
    else:
        outcomes.update(computed)
        frames.append(frame)


def assess(engine, config, info):
    import pandas as pd

    outcomes = {}
    frames = []
    groups = defaultdict(lambda: defaultdict(list))
    for identity in map(tuple, config["combinations"]):
        model, pathway, year, region, variable = identity
        units = info["variableUnits"][variable]
        if len(units) != 1 or not units[0]:
            outcomes[identity] = ("skipped", "The variable has missing or inconsistent demand units in the package.")
        else:
            groups[model, pathway, year][region].append(variable)

    for key, scope in groups.items():
        Path("progress.json").write_text(json.dumps(
            f"Assessing {key[0]} · {key[1]} · {key[2]} ({len(outcomes)} of {len(config['combinations'])} combinations reviewed)"
        ), encoding="utf-8")
        region_groups = defaultdict(list)
        for region, variables in scope.items():
            region_groups[tuple(sorted(variables))].append(region)
        for variables, regions in region_groups.items():
            _run_inventory(engine, key, regions, list(variables), config, outcomes, frames)

    assessment = {
        "family": config["family"], "methods": config["methodDetails"], "release": config["ecoinvent_version"],
        "package": config["packageLabel"],
        "classificationSystem": engine.classification_system,
        "scope": {name: config[name] for name in ("models", "pathways", "years", "regions", "variables")},
        "variableUnits": {variable: info["variableUnits"][variable] for variable in config["variables"]},
        "calendar": config["calendar"],
        "outcomes": [{"combination": identity, "status": status, "reason": reason}
                     for identity, (status, reason) in sorted(outcomes.items())],
    }
    computed = sum(status == "computed" for status, _ in outcomes.values())
    assessment["status"] = "complete" if computed == len(outcomes) else "partial" if computed else "unsuccessful"
    result = {"assessment": assessment, "tables": []}
    if computed:
        # Preserve the native sparse Parquet schema and float representation.
        frame = pd.concat(frames, ignore_index=True)[[*RESULT_DIMENSIONS, "value"]]
        path = Path.cwd() / "pathways-results.parquet"
        frame.to_parquet(path, compression="gzip")
        result.update(tables=[{
            "title": "Scenario results", "columns": [*RESULT_DIMENSIONS, "impact"],
            "rows": list(frame.itertuples(index=False, name=None)),
        }], parquet=str(path))
    return result
