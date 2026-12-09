"""Workspace worker entry point launched by the Activity Hub interpreter."""

from importlib import import_module
from importlib.metadata import PackageNotFoundError, version
import json
from pathlib import Path
import sys
import traceback


def _edges_method_options():
    from edges.filesystem_constants import DATA_DIR

    return [
        [path.stem.replace("_", " · "), str(path)]
        for path in sorted(DATA_DIR.glob("*.json"))
    ]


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
        audit = engine.generate_cf_table(include_unmatched=True)
        columns = ("supplier name", "consumer name", "consumer location", "amount", "CF", "impact")
        results.append({
            "label": row["label"],
            "score": float(engine.score),
            "unit": engine.method_metadata.get("unit") or "",
            "audit": json.loads(audit.reindex(columns=columns).to_json(orient="values")),
        })
    return {"method": config["method"], "results": results}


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
