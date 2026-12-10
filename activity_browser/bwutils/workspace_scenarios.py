"""Scientific operations executed in the selected specialist runtime."""

import csv
import json
import os
from contextlib import contextmanager
from importlib.metadata import version
from pathlib import Path

from .workspace_packages import inspect_package


def _stage_databases(names):
    import bw2data as bd

    from .importers import ABPackage

    files = []
    for index, name in enumerate(names):
        database = bd.Database(name)
        filename = ABPackage.unrestricted_export(database, Path.cwd() / f"inventory-{index + 1}.bw2package")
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
    if folder := config.get("iam_folder"):
        scenario["filepath"] = folder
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
        exporter.create_datapackage(name="scenario", transformations=config["sectors"] or None)
    elif operation == "pathways":
        from premise import PathwaysDataPackage

        from activity_browser.mod.premise_pathways import create_pathways_datapackage

        exporter = PathwaysDataPackage(scenarios=[scenario], years=config["years"], **options)
        create_pathways_datapackage(exporter, name="scenario", transformations=config["sectors"] or None)
    else:
        raise ValueError(f"Unknown Premise output {operation}")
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
        from trails.lcia import _get_lcia_methods_filepath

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
            inventory = _sum_trails_activities(engine.inventory)
            impacts = _sum_trails_activities(impacts)
            year = str(config["year"])
            flows = engine.biosphere_indices.get(year, {})
            selected = set(config["methods"])
            method_data = json.loads(_get_lcia_methods_filepath(config["ecoinvent_version"]).read_text(encoding="utf-8"))
            units = {name: item.get("unit") for item in method_data if (name := " - ".join(item["name"])) in selected}
            inventory_table = _xarray_table("Time-resolved inventory", inventory, "amount", {
                "flow": ("elementary flow", {index: row["name"] for index, row in flows.items()}),
            })
            if "flow" in inventory_table["columns"]:
                column = inventory_table["columns"].index("flow")
                inventory_table["columns"].insert(column + 2, "unit")
                for row in inventory_table["rows"]:
                    row.insert(column + 2, flows.get(row[column], {}).get("unit"))
            return {
                "tables": [
                    _xarray_table("Time-resolved impacts", impacts, "impact"),
                    inventory_table,
                ],
                "assessed": config["provider"], "reference": config.get("reference", ""), "units": units,
            }
        finally:
            engine.close()

    with _pathways_catalogue(config["ecoinvent_version"]) as legacy:
        return _pathways(config, path, info, legacy)


@contextmanager
def _pathways_catalogue(release):
    import pathways

    runtime_version = getattr(pathways, "__version__", None) or version("pathways")
    if runtime_version not in ((1, 0, 3), "1.0.3"):
        yield False
        return

    from pathways import lcia

    original = lcia.LCIA_METHODS_EI310, lcia.LCIA_METHODS_EI311
    # Pathways 1.0.3 inverts these file selections and uses the default version
    # when validating and characterizing results. Use one catalogue throughout
    # this isolated worker call. The 3.10.1 update changed inventories only.
    catalogues = {"3.10": original[0], "3.10.1": original[0], "3.11": original[1]}
    if release not in catalogues:
        raise ValueError("Pathways 1.0.3 includes impact categories for ecoinvent 3.10, 3.10.1 and 3.11.")
    lcia.LCIA_METHODS_EI310 = lcia.LCIA_METHODS_EI311 = catalogues[release]
    try:
        yield True
    finally:
        lcia.LCIA_METHODS_EI310, lcia.LCIA_METHODS_EI311 = original


def _legacy_pathways_matrices(filepaths):
    """Give the static Pathways 1.0.3 reader the original matrix columns."""
    resolved = []
    for filename in filepaths:
        source = Path(filename).resolve()
        with source.open(encoding="utf-8-sig", newline="") as stream:
            rows = csv.reader(stream, delimiter=";")
            header = next(rows, [])
            index_header = source.name.endswith("_matrix_index.csv") and header[:1] == ["name"] and header[-1:] == ["index"]
            temporal_columns = header[10:12] == ["flip", "temporal_distribution"]
            if not (index_header or temporal_columns):
                resolved.append(filename)
                continue
            # Keep the model, pathway and year directory names used by Pathways
            # to locate each matrix. The original input package stays intact.
            relative = Path(*source.parts[1:][-4:])
            target = Path.cwd() / "pathways-legacy-matrices" / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("w", encoding="utf-8", newline="") as output:
                writer = csv.writer(output, delimiter=";")
                if temporal_columns:
                    writer.writerow(header[:11])
                    writer.writerows(row[:11] for row in rows)
                else:
                    writer.writerows(rows)
            resolved.append(str(target))
    return resolved


def _pathways(config, path, info, legacy):
    from pathways import Pathways

    engine = Pathways(str(path), ecoinvent_version=config["ecoinvent_version"], debug=False)
    if config["operation"] == "inspect":
        available = set(engine.scenarios.coords["variables"].values.tolist())
        info["variables"] = [variable for variable in info["variables"] if variable in available]
        info["combinations"] = [row for row in info["combinations"] if row[4] in available]
        return {"summary": info, "methods": engine.lcia_methods}
    if legacy:
        engine.filepaths = _legacy_pathways_matrices(engine.filepaths)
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


def _sum_trails_activities(array):
    import numpy as np

    # Dispatch the NaN-aware reduction directly to the backing array. Xarray's
    # default sum broadcasts a zero-filled array for Dask-backed sparse data.
    return array.reduce(np.nansum, dim="activity")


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
        "basis": "1 kWh of electricity consumed",
    }
