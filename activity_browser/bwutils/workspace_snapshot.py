"""Capture the Brightway files a workspace worker may read or modify."""

from contextlib import closing
from pathlib import Path
from shutil import copy2, copytree
import sqlite3

import bw2data as bd


def _backup_database(source: Path, target: Path):
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as reader:
        with closing(sqlite3.connect(target)) as writer:
            reader.backup(writer)


def snapshot_current_project(destination: Path) -> str:
    """Retain committed SQLite data, metadata and matrices in a private directory.

    Capture on the GUI thread before issuing the job. Brightway project switches
    and inventory edits from this app can then proceed independently.
    """
    destination.mkdir()
    source = Path(bd.projects.dir).absolute()
    base = Path(bd.projects._base_data_dir).absolute()
    project = destination / source.name
    project.mkdir()
    _backup_database(base / "projects.db", destination / "projects.db")
    for relative, _ in bd.config.sqlite3_databases:
        if (source / relative).is_file():
            _backup_database(source / relative, project / relative)
    for path in source.iterdir():
        if path.is_file() and path.suffix in {".json", ".pickle", ".pkl"}:
            copy2(path, project / path.name)
    for directory in ("intermediate", "processed", "migrations"):
        if (source / directory).is_dir():
            copytree(source / directory, project / directory)
    return bd.projects.current
