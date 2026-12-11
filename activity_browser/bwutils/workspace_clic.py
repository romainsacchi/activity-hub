"""Adapt the CLIC client's catalogue, export and inventory contracts."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import json
from pathlib import Path

from .workspace_scenarios import _stage_databases


def run_clic(config):
    import requests
    from activity_browser.bwutils.clic_core.client import ClicClient, ClicError, ClicNotFound, has_noncommercial_license
    from activity_browser.bwutils.clic_core.metadata import catalog_metadata

    def version_details(version):
        return {
            **version, "catalogue_metadata": catalog_metadata(version),
            "noncommercial": has_noncommercial_license(version),
        }

    def check_version(identifier):
        try:
            with requests.Session() as session:
                record = ClicClient(session).published_version(identifier)
            if record.get("id") != identifier:
                raise ClicError("CLIC returned a different version. Retry the availability check.")
            result = version_details(record)
            if record.get("dataset_status") == "withdrawn":
                result["unavailable"] = record.get("withdrawal_reason") or "CLIC withdrew this version."
            elif not record.get("downloads_available"):
                result["unavailable"] = "This version is unavailable to download."
            return result
        except ClicNotFound:
            return {"id": identifier, "unavailable": "CLIC no longer lists this published version."}
        except ClicError as error:
            return {"id": identifier, "check_error": str(error)}

    operation = config["operation"]
    if operation == "check-versions":
        with ThreadPoolExecutor(max_workers=6) as pool:
            return {"versions": list(pool.map(check_version, config["ids"]))}
    with requests.Session() as session:
        client = ClicClient(session)
        if operation == "search":
            return {"catalogue": _search_catalogue(client, config, version_details)}
        if operation == "catalogue":
            result = client.search_datasets(
                config["query"], config["page"], field=config["field"],
                exclude_noncommercial=config["exclude_noncommercial"],
                column_filters=config["column_filters"], direction=config["direction"],
            )
            result["results"] = [version_details(version) for version in result["results"]]
            return {"catalogue": result}
        if operation == "version":
            return {"version_record": version_details(client.dataset_from_link(config["url"]))}
        if operation == "dataset-versions":
            dataset = client.dataset_versions(config["slug"])
            versions = {}
            for version in [dataset.get("latest_published_version"), *dataset.get("published_versions", [])]:
                if version:
                    versions.setdefault(version["id"], version_details(version))
            return {"versions": list(versions.values())}
        return _prepare_export(config, client)


def _search_catalogue(client, config, version_details):
    from activity_browser.bwutils.clic_core.client import (
        PAGE_SIZE, YEAR_FIELDS, ClicError, has_noncommercial_license, matches_columns,
    )

    parameters = {"sort": config["sort"], "page_size": PAGE_SIZE}
    for field, term in config["fields"].items():
        if field in YEAR_FIELDS:
            term = term.lstrip("0")
            if not term.isascii() or not term.isdecimal() or len(term) > 4:
                raise ClicError("Enter a year between 1 and 9999.")
            parameters[f"{field}_min"] = parameters[f"{field}_max"] = int(term)
        else:
            parameters[field] = term

    filters = {field: (term.casefold(), exclude) for field, (term, exclude) in config["column_filters"].items()}
    exclude_noncommercial = config["exclude_noncommercial"]
    if not filters and not exclude_noncommercial:
        page = client.catalogue_page({**parameters, "page": config["page"]})
        page["results"] = [version_details(item["latest_published_version"]) for item in page["results"]]
        return page

    parameters["page_size"] = 100
    matches = {}
    number = 1
    while True:
        Path("progress.json").write_text(json.dumps(f"Filtering catalogue page {number}…"), encoding="utf-8")
        page = client.catalogue_page({**parameters, "page": number})
        for dataset in page["results"]:
            version = dataset["latest_published_version"]
            if exclude_noncommercial and has_noncommercial_license(version):
                continue
            if not matches_columns(version, filters):
                continue
            # Keep one ordered summary per catalogue identity while upstream pages are being read.
            details = version_details(version)
            identity = version.get("dataset_slug") or dataset.get("slug") or version["id"]
            matches.setdefault(identity, {key: details[key] for key in (
                "id", "dataset_slug", "name", "location", "semantic_version", "selected_license", "selected_license_label",
                "catalogue_metadata", "noncommercial", "downloads_available", "published_at",
            ) if key in details})
        if not page["next"]:
            break
        number += 1
    return {"results": list(matches.values()), "complete_set": True, "count": len(matches), "page_size": PAGE_SIZE}


def _prepare_export(config, client):
    import bw2data as bd
    from activity_browser.bwutils.clic_core.background import choose_target
    from activity_browser.bwutils.clic_core.client import ClicError, ClicNotFound, has_noncommercial_license
    from activity_browser.bwutils.clic_core.inventory import prepare_inventory, write_inventory
    from activity_browser.bwutils.clic_core.linking import LinkIssue, describe_exchange
    from activity_browser.bwutils.clic_core.pending import ImportPlan, PendingExport, save_pending, remove_pending
    from activity_browser.bwutils.clic_core.records import import_record

    technosphere, biosphere = config["technosphere"], config["biosphere"]
    if technosphere not in bd.databases or biosphere not in bd.databases or technosphere == biosphere:
        raise ValueError("Choose separate available technosphere and biosphere databases.")
    if any(bd.databases[name].get("backend", "sqlite") != "sqlite" for name in (technosphere, biosphere)):
        raise ValueError("The CLIC export requires classic SQLite background databases.")
    target = choose_target(technosphere, biosphere, config["ecoinvent_version"], config["system_model"])
    def progress(_, message):
        Path("progress.json").write_text(json.dumps(message), encoding="utf-8")

    versions = config["versions"]
    if config.get("validate_versions"):
        exact_versions = []
        for index, selected in enumerate(versions, start=1):
            identifier = selected["id"]
            progress(None, f"Checking selected CLIC versions ({index} of {len(versions)})…")
            try:
                record = client.published_version(identifier)
            except ClicNotFound:
                raise ClicError(f"CLIC no longer lists version #{identifier}. Review the selection before exporting.") from None
            if record.get("id") != identifier or not record.get("downloads_available") or record.get("dataset_status") == "withdrawn":
                raise ClicError(f"CLIC version #{identifier} is unavailable. Review the selection before exporting.")
            if config["exclude_noncommercial"] and has_noncommercial_license(record):
                raise ClicError(f"CLIC version #{identifier} is excluded by the license filter. Review the selection before exporting.")
            exact_versions.append(record)
        versions = exact_versions
    plan = ImportPlan(versions, target, technosphere, biosphere, config["staged_name"])
    pending = Path(config["pending_file"])

    def keep_job(handle):
        save_pending(pending, PendingExport(plan, handle))

    package = client.export(
        plan.version_ids, plan.target, config["token"],
        status_url=config.get("status_url", ""), on_job=keep_job, on_progress=progress,
    )
    client.add_inventory_metadata(package, versions, on_progress=progress)
    prepared = prepare_inventory(
        package, project=config["project"], technosphere=technosphere, biosphere=biosphere,
        database=config["staged_name"], expected_target=target, on_progress=progress,
    )
    checked = {}
    for activity in prepared.importer.data:
        for exchange in activity["exchanges"]:
            key = exchange.get("input")
            if exchange.get("type") != "technosphere" or not key or key[0] != technosphere:
                continue
            key = tuple(key)
            if key not in checked:
                provider = bd.get_node(key=key)
                products = {item.input.key for item in provider.production() if item["amount"]}
                checked[key] = not products or products == {key}
            if not checked[key]:
                prepared.issues.append(LinkIssue(
                    activity["name"], describe_exchange(exchange), technosphere,
                    "The linked provider has multiple or separate production outputs.",
                    "Choose a classic single-output background.",
                ))
    receipt = import_record(prepared)
    result = {
        "receipt": receipt, "issues": [asdict(issue) for issue in prepared.issues],
        "suggestion": prepared.manifest.get("suggested_database_name") or "CLIC inventory",
    }
    if not prepared.issues:
        write_inventory(prepared)
        result.update(_stage_databases([prepared.database]))
    remove_pending(pending, plan)
    return result
