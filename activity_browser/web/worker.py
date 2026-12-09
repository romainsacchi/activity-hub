"""CLI entry point for an isolated browser job."""

import json
import logging
import os
import sys
from importlib.metadata import PackageNotFoundError
from pathlib import Path


def prepare_project_restore(config, folder):
    from activity_browser.bwutils.project_archive import extract_project_archive

    phase = folder / "phase"
    archive = folder / "project.tar.gz"
    if remote := config.get("remote"):
        from activity_browser.bwutils.project_catalogue import download_project_archive

        phase.write_text("Downloading Project archive…", encoding="utf-8")
        download_project_archive(archive, **remote)
    template = config.get("template")
    phase.write_text("Preparing Project archive…", encoding="utf-8")
    incoming, original, metadata = extract_project_archive(Path(template) if template else archive, folder / "archive")
    if not template:
        archive.unlink()
    return {"projectIdentity": config["projectIdentity"], "name": config["name"] or original,
            "original": original, "activate": config["activate"], "root": incoming.name, "metadata": metadata}


def main(request, response):
    request_path = Path(request)
    folder = request_path.parent
    kind = "calculation"
    try:
        config = json.loads(request_path.read_text(encoding="utf-8"))
        request_path.unlink()
        kind = config["kind"]
        if kind not in {"project-backup", "project-restore"}:
            from activity_browser.bwutils.pandas_semantics import apply_pandas_3_semantics

            apply_pandas_3_semantics()
            import bw2data as bd
            from .plugins import load_enabled

            load_enabled(json.loads(os.environ.get("ACTIVITY_HUB_ENABLED_PACKAGES", "[]")))
            if kind not in {"workspace", "inventory-publication"}:
                bd.projects.set_current(config["project"], update=False)
                if any(db.get("backend") == "functional_sqlite" for db in bd.databases.values()):
                    import bw_functional  # noqa: F401
        if kind == "project-backup":
            from gzip import open as open_gzip
            from shutil import copyfileobj

            (folder / "phase").write_text("Compressing Project backup…", encoding="utf-8")
            archive = folder / "project.tar"
            with archive.open("rb") as source, open_gzip(folder / "project.tar.gz", "wb") as target:
                copyfileobj(source, target)
            archive.unlink()
            result = {"projectIdentity": config["project_identity"]}
        elif kind == "project-restore":
            result = prepare_project_restore(config, folder)
        elif kind == "workspace":
            from activity_browser.bwutils.workspace_engine import _dispatch

            os.chdir(folder)
            result = {"route_to": config["route_to"], "summary": config["summary"]} if "route_to" in config else _dispatch(config)
        elif kind == "ecoinvent":
            from .ecoinvent import prepare_release

            result = prepare_release(config, folder)
        elif kind == "inventory-export":
            from .inventory_files import run_inventory_export

            result = run_inventory_export(config, folder)
        elif kind == "inventory-import":
            from .inventory_files import run_inventory_import

            result = run_inventory_import(config, folder)
        elif kind == "inventory-publication":
            from .publication import run_publication

            result = run_publication(config, folder)
        elif kind == "traversal":
            from .traversal import run

            result = run(config, folder)
        elif kind in {"montecarlo", "gsa"}:
            from .stochastic import run_gsa, run_mc

            result = run_mc(config, folder) if kind == "montecarlo" else run_gsa(config, folder)
        else:
            from activity_browser.bwutils.calculation_setup import calculation_setup_version
            from activity_browser.bwutils.setup_scores import calculate_setup_scores

            from .inventory_results import CapturedResults

            name = config["setup"]
            expected_version = config.get("setup_version")
            if expected_version is not None and expected_version != calculation_setup_version(bd.calculation_setups.get(name)):
                raise ValueError("This calculation setup changed. Reopen it before calculating.")
            scenarios = None
            if config.get("scenarios"):
                import pandas as pd

                scenarios = pd.read_pickle(folder / "scenarios.pkl")
            captured = CapturedResults(folder / "analysis")
            result = calculate_setup_scores(name, scenarios, captured.record)
            captured.save_labels()
        reply = {"cancelled": True} if kind == "traversal" and result is None else {"result": result}
    except ValueError as error:
        reply = {"error": str(error)}
    except (ModuleNotFoundError, PackageNotFoundError) as error:
        reply = {"error": f"Missing runtime package: {error.name}"}
    except Exception as error:
        if kind == "workspace":
            message = str(error) or type(error).__name__
            for field in ("token", "key", "password"):
                if config.get(field):
                    message = message.replace(str(config[field]), "[redacted]")
            Path(response).write_text(json.dumps({"error": message}), encoding="utf-8")
            return 1
        logging.getLogger(__name__).exception("Brightway worker failed")
        operation = {"project-backup": "Project backup", "project-restore": "Project restore preparation",
                     "ecoinvent": "ecoinvent import", "traversal": "graph traversal", "inventory-export": "inventory export",
                     "inventory-import": "inventory import", "inventory-publication": "inventory publication",
                     "montecarlo": "Monte Carlo simulation", "gsa": "global sensitivity analysis"}.get(kind, "calculation")
        reply = {"error": f"The {operation} failed ({type(error).__name__}). Check the inputs and try again."}
    Path(response).write_text(json.dumps(reply, allow_nan=False), encoding="utf-8")
    return 1 if "error" in reply else 0


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:]))
