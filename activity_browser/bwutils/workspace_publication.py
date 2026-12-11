"""Publish reviewed inventory files through the active Brightway project."""

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import bw2data as bd


class SourceDatabaseChanged(ValueError):
    pass


def database_revisions(names):
    return {name: bd.databases[name].get("modified") for name in names if name in bd.databases}


def source_databases_changed(revisions):
    return database_revisions(revisions) != revisions


def publish_databases(project, staged, names, revisions, provenance):
    from bw2io import BW2Package

    if Path(project) != Path(bd.projects.dir):
        raise ValueError("Return to the original Brightway project to publish this inventory.")
    if len(set(names)) != len(staged) or any(not name.strip() for name in names):
        raise ValueError("Give each inventory a unique database name.")
    for name in names:
        if name in bd.databases:
            raise ValueError(f"{name!r} already exists. Choose another name.")
    if source_databases_changed(revisions):
        raise SourceDatabaseChanged("A source database changed. Prepare and review the inventory again.")

    created = []
    try:
        for item, name in zip(staged, names, strict=True):
            package = BW2Package.load_file(item["file"])
            if not isinstance(package, dict):
                [package] = package
            source = package["name"]
            identifier = uuid4().hex
            metadata = dict(package["metadata"])
            metadata.update(workspace_provenance=provenance, workspace_output_id=identifier)
            if receipt := metadata.get("clic_import"):
                receipt.update(destination_database=name, completed_at=datetime.now(UTC).isoformat())
            backend = package["class"](name)
            data = backend.relabel_data(package["data"], source, name)
            backend.register(write_empty=False, **metadata)
            created.append((name, identifier))
            backend.write(data, signal=True)
    except Exception:
        for name, _ in reversed(created):
            if name in bd.databases:
                del bd.databases[name]
        raise
    return created
