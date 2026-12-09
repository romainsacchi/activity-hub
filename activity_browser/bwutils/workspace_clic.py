"""Adapt the CLIC client's catalogue, export and inventory contracts."""

from dataclasses import asdict
import json
from pathlib import Path

from .workspace_scenarios import _stage_databases


def run_clic(config):
    import requests
    from activity_browser.bwutils.clic_core.client import ClicClient, has_noncommercial_license
    from activity_browser.bwutils.clic_core.metadata import catalog_metadata

    def version_details(version):
        return {
            **version, "catalogue_metadata": catalog_metadata(version),
            "noncommercial": has_noncommercial_license(version),
        }

    operation = config["operation"]
    with requests.Session() as session:
        client = ClicClient(session)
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
        return _prepare_export(config, client)


def _prepare_export(config, client):
    import bw2data as bd
    from activity_browser.bwutils.clic_core.background import choose_target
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
    plan = ImportPlan(config["versions"], target, technosphere, biosphere, config["staged_name"])
    pending = Path(config["pending_file"])

    def progress(_, message):
        Path("progress.json").write_text(json.dumps(message), encoding="utf-8")

    def keep_job(handle):
        save_pending(pending, PendingExport(plan, handle))

    package = client.export(
        plan.version_ids, plan.target, config["token"],
        status_url=config.get("status_url", ""), on_job=keep_job, on_progress=progress,
    )
    client.add_inventory_metadata(package, config["versions"], on_progress=progress)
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
