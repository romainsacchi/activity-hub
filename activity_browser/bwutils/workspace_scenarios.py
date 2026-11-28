"""Scientific operations executed in the selected specialist runtime."""

import json
import os
from pathlib import Path

from .workspace_packages import inspect_package


def _stage_databases(names):
    import bw2data as bd
    from bw2io import BW2Package

    files = []
    for index, name in enumerate(names):
        database = bd.Database(name)
        filename = BW2Package.export_obj(database, filename=f"inventory-{index + 1}", folder=str(Path.cwd()))
        files.append({"name": name, "file": str(filename), "activities": len(database)})
    return {"databases": files}


def _selected_project_databases(names):
    import bw2data as bd

    for name in names:
        if name not in bd.databases:
            raise ValueError(f"{name!r} is unavailable in the captured Brightway project.")


def _premise(config):
    import premise

    source, biosphere = config["source"], config["biosphere"]
    _selected_project_databases([source, biosphere])
    scenario = {"model": config["model"], "pathway": config["pathway"]}
    options = {
        "source_type": "brightway", "source_db": source,
        "source_version": config["source_version"], "biosphere_name": biosphere,
        "system_model": config["system_model"], "generate_reports": False,
    }
    key = os.environ.get("PREMISE_KEY")
    if key:
        options["key"] = key.encode()
    operation = config["operation"]
    if operation == "database":
        database = premise.NewDatabase(scenarios=[{**scenario, "year": config["years"][0]}], **options)
        if config["sectors"]:
            database.update(config["sectors"])
        else:
            database.update()
        database.write_db_to_brightway(name=config["staged_name"])
        return _stage_databases([config["staged_name"]])
    if operation == "trails":
        try:
            from premise.trails import TrailsDataPackage
        except ImportError as error:
            raise RuntimeError("Select a Premise runtime that exposes TrailsDataPackage for temporal exports.") from error
        exporter = TrailsDataPackage(scenario=scenario, years=config["years"], **options)
    elif operation == "pathways":
        from premise import PathwaysDataPackage

        exporter = PathwaysDataPackage(scenarios=[scenario], years=config["years"], **options)
    else:
        raise ValueError(f"Unknown Premise output {operation}")
    exporter.create_datapackage(name="scenario", transformations=config["sectors"] or None)
    for archive in Path.cwd().rglob("scenario.zip"):
        info = inspect_package(archive)
        if info["kind"].lower() == operation:
            return {"package": str(archive), "summary": info}
    raise ValueError(f"Premise did not produce a compatible {operation} package.")


def _package(config):
    tool = config["tool"]
    path = Path(config["package"])
    info = inspect_package(path, providers=tool == "trails" and config["operation"] == "inspect")
    if info["kind"].lower() != tool:
        return {"route_to": info["kind"], "package": str(path)}
    if path.is_dir():
        path /= "datapackage.json"
    if tool == "trails":
        from trails import Trails, get_lcia_method_names

        if config["operation"] == "inspect":
            return {"summary": info, "methods": get_lcia_method_names(config["ecoinvent_version"])}
        from datapackage import Package

        engine = Trails(
            Package(str(path)), ei_version=config["ecoinvent_version"],
            methods=config["methods"], cache_interpolation=False,
        )
        try:
            engine.temporal_routing(
                start_year=config["year"], start_act_idx=config["provider_index"], amount=config["amount"],
                adaptive_methods=config["methods"], adaptive_use_cache=False, show_progress=False,
                attribute_to_roots=False,
            )
            engine.lci(show_progress=False, attribute_to_roots=False)
            impacts = engine.lcia(methods=config["methods"], show_progress=False)
            # Sum across activities before computing the sparse arrays. The full
            # activity-by-flow inventory can be substantially larger than its
            # flow-by-year totals, even for one reference flow.
            inventory = engine.inventory.sum(dim="activity")
            impacts = impacts.sum(dim="activity")
            year = str(config["year"])
            flows = {idx: row["name"] for idx, row in engine.biosphere_indices.get(year, {}).items()}
            return {
                "tables": [
                    _xarray_table("Time-resolved impacts", impacts, "impact"),
                    _xarray_table("Time-resolved inventory", inventory, "amount", {
                        "flow": ("elementary flow", flows),
                    }),
                ],
                "assessed": config["provider"], "reference": config.get("reference", ""),
            }
        finally:
            engine.close()

    from pathways import Pathways

    engine = Pathways(str(path), ecoinvent_version=config["ecoinvent_version"], debug=False)
    if config["operation"] == "inspect":
        available = set(engine.scenarios.coords["variables"].values.tolist())
        info["variables"] = [variable for variable in info["variables"] if variable in available]
        info["combinations"] = [row for row in info["combinations"] if row[4] in available]
        return {"summary": info, "methods": engine.lcia_methods}
    engine.calculate(
        models=config["models"], scenarios=config["pathways"], years=config["years"],
        regions=config["regions"], variables=config["variables"], methods=config["methods"],
        multiprocessing=False,
    )
    if engine.lca_results is None:
        raise ValueError("Pathways produced no result for the selected combinations.")
    return {
        "tables": [_xarray_table("Scenario results", engine.lca_results, "impact")],
        "parquet": engine.export_results(str(Path.cwd() / "pathways-results")),
    }


def _xarray_table(title, array, value_name, labels=None):
    import pandas as pd

    if not array.size:
        return {"title": title, "columns": [], "rows": []}
    values = array.data
    if hasattr(values, "compute"):
        values = values.compute(scheduler="synchronous")
    if hasattr(values, "asformat"):
        values = values.asformat("coo")
    if hasattr(values, "coords") and hasattr(values, "data"):
        columns = {
            dim: (array.coords[dim].values[values.coords[index]] if dim in array.coords else values.coords[index])
            for index, dim in enumerate(array.dims)
        }
        frame = pd.DataFrame({**columns, value_name: values.data})
    else:
        frame = array.copy(data=values).to_dataframe(name=value_name).reset_index()
    for dimension, (label, lookup) in (labels or {}).items():
        if dimension in frame:
            frame.insert(frame.columns.get_loc(dimension) + 1, label, frame[dimension].map(lookup))
    return {
        "title": title, "columns": list(frame.columns),
        "rows": json.loads(frame.to_json(orient="values", date_format="iso", double_precision=15)),
    }


def _shrecc(config):
    from shrecc import NewDatabase

    background = config["background"]
    _selected_project_databases([background])
    options = dict(config["options"])
    if profile := options.pop("profile_file", ""):
        import pandas as pd

        frame = pd.read_csv(profile)
        options["consumption_profile"] = pd.Series(
            frame["weight"].to_numpy(), index=pd.to_datetime(frame["time"]), dtype=float
        )
    resolution = config.get("resolution", "annual")
    years = options["years"]
    backgrounds = {year: background for year in years} if len(years) > 1 else background
    electricity = NewDatabase(
        project_name=config["project"], bg_db_name=backgrounds, my_db_name=config["staged_name"],
        inventory_resolution=resolution, strict=True, **options,
    )
    if config["operation"] == "database":
        electricity.write()
        return _stage_databases(electricity.written_database_names.values())
    assessment = electricity.lcia(methods=[tuple(method) for method in config["methods"]])
    return {
        "tables": [
            _xarray_table(f"Hourly impacts · {year}", assessment.hourly(year)["intensity"], "impact")
            for year in assessment.years
        ],
        "units": assessment.impact_category_units,
    }
