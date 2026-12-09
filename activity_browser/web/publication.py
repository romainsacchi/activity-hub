"""Coordinate the exclusive live-Project phase of inventory imports."""

import json
import sqlite3
from contextlib import closing, contextmanager
from os import getpid, getppid
from pathlib import Path

import bw2data as bd

from .jobs import LivePublication


def verify_import_project(project, project_id):
    from bw2data.project import ProjectDataset

    if not ProjectDataset.get_or_none(id=project_id, name=project):
        raise ValueError("The originating Project is no longer available.")


@contextmanager
def import_project(project, project_id, reload=False):
    verify_import_project(project, project_id)
    active = bd.projects.current
    if project != active or reload:
        bd.projects.set_current(project, update=False)
    try:
        yield
    finally:
        if project != active:
            bd.projects.set_current(active, update=False)


def mark_destination(folder, name):
    """Record an unused destination immediately before its write begins."""
    journal = folder / "publication.json"
    names = json.loads(journal.read_text(encoding="utf-8")) if journal.is_file() else []
    pending = journal.with_suffix(".tmp")
    pending.write_text(json.dumps([*names, name]), encoding="utf-8")
    pending.replace(journal)


def remove_destinations(folder):
    journal = folder / "publication.json"
    if journal.is_file():
        for name in reversed(json.loads(journal.read_text(encoding="utf-8"))):
            if name in bd.databases:
                del bd.databases[name]


def start_publication(session, project, project_id, folder, publisher, configuration=None, *, on_finish=None):
    def finish(success):
        refreshed = False
        try:
            journal = folder / "publication.json"
            if not success and journal.is_file():
                with import_project(project, project_id, reload=True):
                    remove_destinations(folder)
            elif bd.projects.current == project:
                bd.projects.set_current(project, update=False)
            refreshed = True
        finally:
            if bd.projects.current == project:
                session.activity_cache.clear()
            if on_finish is not None:
                on_finish(success and refreshed)

    process = session.jobs.worker(
        "inventory-publication", project, folder / "brightway", folder,
        {**(configuration or {}), "publisher": publisher, "projectID": project_id, "directory": str(session.directory),
         "lock": str(session.publication_lock), "servicePID": getpid()}, prefix="publish-",
    )
    return LivePublication(process, finish)


def run_publication(config, folder):
    with closing(sqlite3.connect(config["lock"], timeout=0)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        if getppid() != config["servicePID"]:
            raise ValueError("The originating Activity Hub service is no longer available.")
        # Startup uses the snapshot so Brightway does not create "default"
        # alongside the selected live Project.
        bd.projects.change_base_directories(Path(config["directory"]), project_name=config["project"], update=False)
        verify_import_project(config["project"], config["projectID"])
        if any(db.get("backend") == "functional_sqlite" for db in bd.databases.values()):
            import bw_functional  # noqa: F401

        try:
            if config["publisher"] == "ecoinvent":
                from .ecoinvent import publish_release

                return publish_release(config, folder)
            from .inventory_files import run_inventory_publication

            return run_inventory_publication(config, folder)
        except Exception:
            remove_destinations(folder)
            raise
