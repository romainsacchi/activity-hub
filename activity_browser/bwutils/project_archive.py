"""Read and write Activity Hub's Brightway Project backup format."""

import json
import os
import tarfile
from io import BytesIO
from pathlib import Path, PurePosixPath
from shutil import copytree
from tempfile import TemporaryDirectory

import bw2data as bd
from bw2data.project import ProjectDataset

from .workspace_snapshot import _backup_database


def _add_metadata(archive, name, data):
    encoded = json.dumps(data, ensure_ascii=False).encode()
    info = tarfile.TarInfo(name)
    info.size = len(encoded)
    archive.addfile(info, BytesIO(encoded))


def backup_current_project(target: Path):
    backup_project(target, bd.projects.dataset)


def duplicate_project(dataset: ProjectDataset, name: str):
    """Copy an inactive Project without activating it during the copy."""
    source = dataset.dir
    destination = source.parent / bd.utils.safe_filename(name, full=dataset.full_hash)
    if destination.exists():
        raise ValueError(f"Project {name!r} already has a data directory. Choose another name.")

    with TemporaryDirectory(prefix="activity-hub-duplicate-", dir=source.parent) as temporary:
        staged = Path(temporary) / "project"
        copytree(source, staged)
        staged.rename(destination)
        try:
            ProjectDataset.create(name=name, data=dataset.data, full_hash=dataset.full_hash)
        except Exception:
            destination.rename(staged)
            raise


def backup_project(target: Path, dataset, *, compress=True):
    project = dataset.dir
    dirname = bd.utils.safe_filename(dataset.name)
    metadata = {field: getattr(dataset, field) for field in ("data", "is_sourced", "revision", "full_hash")}
    sqlite_files = {Path(relative).as_posix() for relative, _ in bd.config.sqlite3_databases}
    excluded = {".project-name.json", "project-metadata.json"}
    for filename in sqlite_files:
        excluded.update((filename, filename + "-wal", filename + "-shm", filename + "-journal"))

    def include(member):
        relative = PurePosixPath(member.name).relative_to(dirname).as_posix()
        return member if relative not in excluded and (member.isdir() or member.isfile()) else None

    with tarfile.open(target, "w:gz" if compress else "w") as archive, TemporaryDirectory() as temporary:
        archive.add(project, arcname=dirname, filter=include)
        for name in sorted(sqlite_files):
            source = project / name
            if source.is_file():
                copied = Path(temporary) / name
                _backup_database(source, copied)
                archive.add(copied, arcname=f"{dirname}/{name}")
        _add_metadata(archive, f"{dirname}/.project-name.json", {"name": dataset.name})
        _add_metadata(archive, f"{dirname}/project-metadata.json", metadata)


def _member_names(archive):
    seen = set()
    for member in archive.getmembers():
        name = PurePosixPath(member.name)
        if (not name.parts or name.is_absolute() or ".." in name.parts
                or any("\\" in part or ":" in part for part in name.parts)
                or not (member.isdir() or member.isfile()) or name in seen):
            raise ValueError("The backup contains an unsupported file or path.")
        seen.add(name)
    return seen


def _metadata(archive, name, required=False):
    try:
        member = archive.getmember(str(name))
    except KeyError:
        if required:
            raise ValueError("The backup does not contain a Project name.") from None
        return {}
    if not member.isfile() or member.size > 1_048_576:
        raise ValueError("The backup contains invalid Project metadata.")
    with archive.extractfile(member) as stream:
        value = json.load(stream)
    if not isinstance(value, dict):
        raise TypeError("The backup contains invalid Project metadata.")
    return value


def extract_project_archive(source: Path, stage: Path):
    try:
        with tarfile.open(source, "r:gz") as archive:
            roots = {name.parts[0] for name in _member_names(archive)}
            if len(roots) != 1:
                raise ValueError("A Project backup must contain one Project directory.")
            dirname = PurePosixPath(roots.pop())
            original = _metadata(archive, dirname / ".project-name.json", required=True).get("name")
            metadata = _metadata(archive, dirname / "project-metadata.json")
            if not isinstance(original, str) or not original.strip():
                raise ValueError("Enter a valid Project name.")
            archive.extractall(stage, filter="data")
    except (tarfile.TarError, EOFError) as error:
        raise ValueError("Choose a valid Brightway Project backup (.tar.gz).") from error
    incoming = stage / dirname.as_posix()
    (incoming / ".project-name.json").unlink()
    (incoming / "project-metadata.json").unlink(missing_ok=True)
    return incoming, original, metadata


def install_project_directory(incoming: Path, name: str, metadata):
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Enter a valid Project name.")
    directory = Path(bd.projects._base_data_dir)
    full_hash = bool(metadata.get("full_hash"))
    destination = directory / bd.utils.safe_filename(name, full=full_hash)
    if name in bd.projects or destination.exists():
        raise ValueError(f"Project {name!r} already exists. Choose another name.")
    prior = bd.projects.current
    with TemporaryDirectory(prefix="activity-hub-restore-", dir=directory) as temporary:
        try:
            bd.projects.create_project(name, full_hash=full_hash)
            record = bd.projects.dataset
            if isinstance(metadata.get("data"), dict):
                record.data = metadata["data"]
            for field in ("is_sourced", "revision"):
                if field in metadata:
                    setattr(record, field, metadata[field])
            record.save()
            bd.projects.set_current(prior, update=False)
            default_layout = Path(temporary) / "created"
            os.replace(destination, default_layout)
            try:
                os.replace(incoming, destination)
            except OSError:
                os.replace(default_layout, destination)
                raise
        except Exception:
            if name in bd.projects:
                bd.projects.set_current(prior, update=False)
                bd.projects.delete_project(name, delete_dir=destination.is_dir())
            raise
    return name


def restore_project_archive(source: Path, target_name: str | None = None):
    with TemporaryDirectory(prefix="activity-hub-restore-", dir=bd.projects._base_data_dir) as temporary:
        incoming, original, metadata = extract_project_archive(source, Path(temporary) / "archive")
        return install_project_directory(incoming, target_name or original, metadata)
