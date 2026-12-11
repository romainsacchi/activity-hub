"""Workspace worker entry point launched by the Activity Hub interpreter."""

from importlib import import_module
from importlib.metadata import PackageNotFoundError, version
import json
from numbers import Integral
from pathlib import Path
import sys
import traceback


def _edges_method_options():
    from edges.filesystem_constants import DATA_DIR

    return [
        [path.stem.replace("_", " · "), str(path)]
        for path in sorted(DATA_DIR.glob("*.json"))
    ]


def _edges_exchange_report(engine):
    """Retain the deterministic CF table at exact matrix positions, with shared node metadata.

    Edges exposes evaluated factors, split weights, and unmatched positions. Use its
    inventory lookup as the CF table does, while retaining the original endpoints for
    every weighted component and keeping large reports small enough to open locally.
    """
    from .activity_metadata import activity_labels, read_primary_metadata

    metadata = {
        "biosphere": {flow["position"]: flow for flow in engine.biosphere_flows or ()},
        "technosphere": engine.position_to_technosphere_flows_lookup or {},
    }
    reversed_keys = {"biosphere": engine.reversed_biosphere, "technosphere": engine.reversed_activity}
    locations = {}

    def geometry(code):
        if not isinstance(code, str):
            return None
        if code not in locations:
            locations[code] = code if (
                engine.geo.is_country(code) or len(code) > 3 and code[2] == "-" and code == code.upper()
            ) else None
        return locations[code]

    nodes, inventory, splits = [], [], []
    identities = []
    node_indices, split_indices = {}, {}

    def endpoint(matrix, position):
        key = (matrix, position)
        if key not in node_indices:
            identity = reversed_keys[matrix][position]
            item = metadata[matrix].get(position)
            if item is None:
                item = activity_labels([identity], raw_fields=("location", "categories")).get(identity, {})
            location = item.get("location")
            node_indices[key] = len(nodes)
            identities.append(identity)
            nodes.append({
                "name": item.get("name"), "product": item.get("reference product", item.get("product")),
                "location": location, "geometry": geometry(location), "unit": item.get("unit"),
                "categories": item.get("categories"),
            })
        return node_indices[key]

    def split_index(rule):
        # Apply the same group-by-country and positive-share rule as the edges CF table.
        grouped = {}
        for component in rule.get("reporting_split") or ():
            location, share, factor = (component.get(key) for key in ("consumer_location", "share", "value"))
            if location is not None and share is not None and share > 0 and factor is not None:
                total_share, weighted_factor = grouped.get(location, (0.0, 0.0))
                grouped[location] = total_share + float(share), weighted_factor + float(share) * float(factor)
        if not grouped:
            return None
        components = tuple((location, geometry(location), share, weighted_factor)
                           for location, (share, weighted_factor) in grouped.items())
        if components not in split_indices:
            split_indices[components] = len(splits)
            splits.append(components)
        return split_indices[components]

    for matrix, unmatched in (("biosphere", engine.unprocessed_biosphere_edges),
                              ("technosphere", engine.unprocessed_technosphere_edges)):
        rules = [rule for rule in engine.scenario_cfs if rule["supplier"]["matrix"] == matrix]
        if not rules and not unmatched:
            continue
        amounts = engine._inventory_matrix_for_type(matrix).tocsr()
        for rule in rules:
            applied = float(rule["value"])
            split = split_index(rule)
            for supplier, consumer in rule["positions"]:
                amount = float(amounts[supplier, consumer])
                inventory.append((endpoint(matrix, supplier), endpoint("technosphere", consumer),
                                  amount, applied, amount * applied, split))
        for supplier, consumer in unmatched or ():
            inventory.append((endpoint(matrix, supplier), endpoint("technosphere", consumer),
                              float(amounts[supplier, consumer]), None, None, None))
    identifiers = list({int(key) for key in identities if isinstance(key, Integral)})
    keys = {}
    if identifiers:
        keys = read_primary_metadata(ids=identifiers).set_index("id")["key"].to_dict()
    for entry, identity in zip(nodes, identities):
        if isinstance(identity, Integral):
            entry.update(id=int(identity), key=keys.get(identity))
        else:
            entry["key"] = identity
    return {"nodes": nodes, "inventory": inventory, "splits": splits}


def _edges_default_geography(method):
    with open(method, encoding="utf-8") as source:
        definition = json.load(source)
    if definition.get("domestic_pairs") == "zero":
        return "consumer"
    rules = definition.get("exchanges", [])
    endpoints = {side for side in ("supplier", "consumer") if any(
        isinstance(rule.get(side), dict) and rule[side].get("location") not in (None, "", "__ANY__")
        for rule in rules if isinstance(rule, dict)
    )}
    return "supplier" if endpoints == {"supplier"} else "consumer"


def _edges_run(config):
    import bw2data as bd
    import bw2calc as bc
    from edges import EdgeLCIA

    # The GUI has already resolved explicitly retained process/product identities.
    results = []
    for row in config["rows"]:
        demand = {}
        for node_id, amount in row["demand"]:
            node = bd.get_node(id=node_id)
            demand[node] = demand.get(node, 0) + amount
        prepared, packages, _ = bd.prepare_lca_inputs(demand)
        engine = EdgeLCIA(
            demand=prepared, filepath=config["method"],
            lca=bc.LCA(demand=prepared, data_objs=packages),
        )
        engine.lci()
        engine.apply_strategies()
        engine.evaluate_cfs()
        engine.lcia()
        results.append({
            "label": row["label"],
            "referenceFlows": row["entries"],
            "score": float(engine.score),
            "unit": engine.method_metadata.get("unit") or "",
            "geographicAudit": _edges_exchange_report(engine),
            "matchingStages": getattr(engine, "strategy_match_counts", []),
        })
    return {"method": config["method"], "defaultGeography": _edges_default_geography(config["method"]), "results": results}


def _activate_snapshot(project):
    import bw2data as bd

    bd.projects.set_current(project, update=False)
    if any(meta.get("backend") == "functional_sqlite" for meta in bd.databases.values()):
        try:
            import bw_functional  # noqa: F401
        except ImportError as error:
            raise RuntimeError("Install bw-functional in this tool runtime to use functional_sqlite inventories.") from error


def _dispatch(config):
    tool = config["tool"]
    if tool in {"pathways", "premise"}:
        root = Path.cwd() / "workspace-cache"
        Path("variables.yaml").write_text(json.dumps({
            "USER_DATA_BASE_DIR": str(root), "USER_LOGS_DIR": str(root / "logs"),
        }), encoding="utf-8")
    module_name, distribution = {
        "edges": ("edges", "edges"), "premise": ("premise", "premise"),
        "trails": ("trails", "trails-lca"), "pathways": ("pathways", "pathways"),
        "shrecc": ("shrecc", "shrecc"), "clic": ("activity_browser.bwutils.clic_core", None),
    }[tool]
    module = import_module(module_name)
    # A runtime may use an editable checkout over a different installed release.
    engine_version = getattr(module, "__version__", None)
    if isinstance(engine_version, tuple):
        engine_version = ".".join(map(str, engine_version))
    if not isinstance(engine_version, str):
        engine_version = version(distribution)
    if config["operation"] == "probe":
        result = {"version": engine_version}
        if tool == "edges":
            if not hasattr(module.EdgeLCIA, "apply_strategies"):
                raise ValueError("The selected edges runtime does not expose the regionalized assessment API.")
            result["methods"] = _edges_method_options()
        if tool == "premise" and not callable(getattr(module, "NewDatabase", None)):
            raise ValueError("The selected Premise runtime cannot build scenario databases.")
        if tool == "shrecc":
            import bw2calc as bc

            if not (getattr(bc, "UMFPACK", False) or getattr(bc, "PYPARDISO", False)):
                result["runtime_note"] = "Hourly assessment requires a runtime with UMFPACK or PARDISO."
        return result
    if "project" in config:
        _activate_snapshot(config["project"])
    if tool == "edges":
        result = _edges_run(config)
    elif tool == "clic":
        from .workspace_clic import run_clic

        result = run_clic(config)
    else:
        from .workspace_scenarios import _package, _premise, _shrecc

        result = {
            "premise": _premise, "trails": _package, "pathways": _package, "shrecc": _shrecc
        }[tool](config)
    return {"version": engine_version, **result}


def main(request, response):
    request_path, response_path = Path(request), Path(response)
    try:
        response = _dispatch(json.loads(request_path.read_text(encoding="utf-8")))
        serialized = json.dumps(response, allow_nan=False)
    except Exception as error:
        traceback.print_exc()
        serialized = json.dumps({"error": (
            f"Missing runtime package: {error.name}"
            if isinstance(error, (ModuleNotFoundError, PackageNotFoundError))
            else str(error) or type(error).__name__
        )})
    response_path.write_text(serialized, encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[1:])
