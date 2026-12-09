"""Brightway Legacy migration shared by both Activity Hub interfaces."""

import bw2data as bd
from bw2data.backends import sqlite3_lci_db
from bw2data.signals import on_database_write
from loguru import logger
from tqdm import tqdm


def prepare_legacy_methods():
    for name in tqdm(bd.methods, desc="Pre-processing methods", unit="method"):
        method = bd.Method(name)
        data = list(method.load())
        if any(isinstance(row[0], tuple) for row in data):
            method.write(data, process=False)


def _reference_product_process(dataset):
    if dataset.get("type") not in {"process", "processwithreferenceproduct"}:
        return False
    production = next((edge for edge in dataset.get("exchanges", []) if edge.get("type") == "production"), None)
    return production is None or production.get("input") == (dataset["database"], dataset["code"])


def apply_legacy_project_updates():
    name = bd.projects.current
    logger.info("Updating and processing datasets in Project {}", name)
    bd.projects.set_current(name)
    for db_name in bd.databases:
        database = bd.Database(db_name)
        if not isinstance(database, bd.backends.SQLiteBackend):
            continue
        data = database.load()
        reprocess = False
        # A database rewrite deletes the nodes and purges their calculation setup entries.
        with sqlite3_lci_db.db.atomic():
            for key, dataset in tqdm(data.items(), desc=f"Updating activity types in {db_name}", unit="activity"):
                if not _reference_product_process(dataset):
                    continue
                reprocess = True
                if dataset["type"] != "processwithreferenceproduct":
                    activity = bd.get_node(key=key)
                    activity["type"] = "processwithreferenceproduct"
                    activity.save(signal=False)
        if reprocess:
            database.make_searchable(reset=True, signal=False)
            database.process()
            on_database_write.send(name=db_name)
    bd.projects.dataset.data["25"] = True
    bd.projects.dataset.save()
    bd.projects.set_current(name)
