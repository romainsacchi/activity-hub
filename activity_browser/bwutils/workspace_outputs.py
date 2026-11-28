"""Durable records of the outputs produced in a Brightway project."""

from dataclasses import asdict, dataclass, replace
from hashlib import file_digest
import json
from pathlib import Path
from uuid import uuid4


def file_identity(path):
    with Path(path).open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


@dataclass(frozen=True)
class ProjectOutput:
    title: str
    workspace: str
    kind: str
    version: str
    project: str
    provenance: dict
    record_id: str
    artifact: str = ""
    digest: str = ""
    database: str = ""

    @property
    def missing(self):
        return bool(self.artifact) and not Path(self.artifact).is_file()


def _folder(project):
    return Path(project) / "activity_browser" / "workspace_outputs"


def _write_record(project, output):
    folder = _folder(project)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{output.record_id}.json"
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(asdict(output), indent=2, allow_nan=False), encoding="utf-8")
    temporary.replace(target)
    return output


def open_records(project):
    result = []
    for record in sorted(_folder(project).glob("*.json"), key=lambda path: path.stat().st_mtime, reverse=True):
        try:
            result.append(ProjectOutput(**json.loads(record.read_text(encoding="utf-8"))))
        except (OSError, ValueError, TypeError):
            continue
    return result


def record_output(project, *, title, workspace, kind, version, project_name, provenance, artifact=None,
                  database="", result=None):
    if not Path(project).is_dir():
        raise ValueError("The originating Brightway project is no longer available.")
    identity = uuid4().hex
    if result is not None:
        folder = _folder(project) / "results"
        folder.mkdir(parents=True, exist_ok=True)
        artifact = folder / f"{identity}.json"
        artifact.write_text(json.dumps(result, allow_nan=False), encoding="utf-8")
    path = Path(artifact).absolute() if artifact else None
    return _write_record(project, ProjectOutput(
        title, workspace, kind, version, project_name, provenance, identity,
        str(path) if path else "", file_identity(path) if path else "", database,
    ))


def relink_output(project, output, path):
    path = Path(path).absolute()
    if not output.digest or file_identity(path) != output.digest:
        raise ValueError("This file does not match the original output.")
    return _write_record(project, replace(output, artifact=str(path)))
