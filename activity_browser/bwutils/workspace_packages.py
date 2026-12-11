"""Inspect local scenario packages before passing them to a scientific reader."""

import csv
from contextlib import contextmanager
import io
import json
from math import isfinite
from pathlib import Path, PurePosixPath
from shutil import copy2
from zipfile import ZipFile


@contextmanager
def _readers(package):
    path = Path(package).absolute()
    if path.is_dir():
        path /= "datapackage.json"
    if path.suffix.lower() == ".zip":
        with ZipFile(path) as archive:
            names = archive.namelist()
            descriptors = [name for name in names if PurePosixPath(name).name == "datapackage.json"]
            if len(descriptors) != 1 or any(
                PurePosixPath(name).is_absolute() or ".." in PurePosixPath(name).parts or "\\" in name
                for name in names
            ):
                raise ValueError("Choose a ZIP archive with one local datapackage descriptor.")
            descriptor = descriptors[0]
            base = PurePosixPath(descriptor).parent
            stored_paths = set(names)
            yield (
                json.loads(archive.read(descriptor)),
                lambda resource: archive.read(str(base / resource)),
                lambda resource: str(base / resource) in stored_paths,
            )
    else:
        base = path.parent.resolve()

        def resolve(relative):
            resource = (base / relative).resolve()
            if not resource.is_relative_to(base):
                raise ValueError("A package resource points outside the selected package directory.")
            return resource

        yield (
            json.loads(path.read_text(encoding="utf-8")),
            lambda relative: resolve(relative).read_bytes(),
            lambda relative: resolve(relative).is_file(),
        )


def inspect_package(path, *, providers=False):
    with _readers(path) as (descriptor, read, exists):
        resources = {}
        matrices = {}
        index_paths = {}
        filenames = {"a_matrix.csv", "b_matrix.csv", "a_matrix_index.csv", "b_matrix_index.csv"}
        for resource in descriptor.get("resources", []):
            relative = resource.get("path")
            if not isinstance(relative, str):
                raise ValueError("Only local package resources are supported.")
            parts = PurePosixPath(relative).parts
            if not parts or PurePosixPath(relative).is_absolute() or ".." in parts or "\\" in relative or ":" in relative:
                raise ValueError("A resource has an invalid local path.")
            if not exists(relative):
                raise ValueError(f"The package is missing its resource {relative}.")
            resources[resource.get("name")] = relative
            if (len(parts) == 5 and parts[0] == "inventories" and parts[3].isdigit()
                    and parts[4].lower() in filenames):
                identity = (parts[1], parts[2], int(parts[3]))
                matrices.setdefault(identity, set()).add(parts[4].lower())
                if parts[4].lower() == "a_matrix_index.csv":
                    index_paths[identity] = relative
        pathways = {"scenario_data", "mapping"} <= resources.keys()
        complete = {identity for identity, files in matrices.items() if files == filenames}
        if not complete or (not pathways and len(complete) != len(matrices)):
            raise ValueError("The package must contain A and B matrices and their indices for each scenario year.")
        scenarios = sorted({(model, pathway) for model, pathway, _ in complete})
        result = {
            "models": sorted({model for model, _ in scenarios}),
            "pathways": sorted({pathway for _, pathway in scenarios}),
            "years": sorted({year for _, _, year in complete}),
            "scenario_years": sorted(complete),
        }
        if pathways:
            result["kind"] = "Pathways"
            inventory_keys = {(model.lower(), pathway, year) for model, pathway, year in complete}
            result["models"] = sorted({model for model, _, _ in inventory_keys})
            result["scenario_years"] = sorted(inventory_keys)
            rows = csv.DictReader(io.StringIO(read(resources["scenario_data"]).decode("utf-8-sig")))
            combinations = set()
            calendar = set()
            units = {}
            for row in rows:
                variable = row.get("variables") or row.get("variable")
                if not row.get("region") or not variable:
                    continue
                identity = (row["model"].lower(), row["pathway"], int(row["year"]), row["region"], variable)
                calendar.add(identity)
                unit = (row.get("unit") or "").strip()
                units.setdefault(variable, set()).add(unit)
                try:
                    measured = isfinite(float(row["value"]))
                except (ValueError, TypeError):
                    measured = False
                if measured and identity[:3] in inventory_keys:
                    combinations.add(identity)
            result["combinations"] = sorted(combinations)
            result["calendar"] = sorted({row[:4] for row in calendar})
            result["regions"] = sorted({row[3] for row in combinations})
            result["variables"] = sorted({row[4] for row in combinations})
            result["variableUnits"] = {variable: sorted(units[variable]) for variable in result["variables"]}
        elif len(scenarios) == 1 and not ({"scenario_data", "mapping"} & resources.keys()):
            result["kind"] = "TRAILS"
            if providers:
                result["providers"] = {}
                for identity, relative in sorted(index_paths.items()):
                    rows = csv.DictReader(io.StringIO(read(relative).decode("utf-8-sig")), delimiter=";")
                    result["providers"][str(identity[2])] = [
                        {field: row[field] for field in ("name", "reference product", "unit", "location", "index")}
                        for row in rows
                    ]
        else:
            raise ValueError("The package has multiple scenarios without the Pathways scenario variables and mappings.")
        return result


def capture_package(source, destination):
    """Copy one package and its declared resources into a job directory."""
    source, destination = Path(source).absolute(), Path(destination)
    if source.is_dir():
        source /= "datapackage.json"
    inspect_package(source)
    destination.mkdir()
    target = destination / source.name
    if source.suffix.lower() != ".zip":
        with _readers(source) as (descriptor, _, _):
            base = source.parent.resolve()
            for resource in descriptor["resources"]:
                relative = resource["path"]
                original = (base / relative).resolve()
                if not original.is_relative_to(base):
                    raise ValueError("A package resource points outside the selected package directory.")
                copied = destination / relative
                copied.parent.mkdir(parents=True, exist_ok=True)
                copy2(original, copied)
    copy2(source, target)
    return target
