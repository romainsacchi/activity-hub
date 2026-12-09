"""Durable records of the outputs produced in a Brightway project."""

from dataclasses import asdict, dataclass, replace
from hashlib import file_digest
import json
from pathlib import Path, PurePosixPath, PureWindowsPath
from uuid import UUID, uuid4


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
    external_artifact: bool = False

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
    artifact = ""
    external = False
    if output.artifact:
        absolute = Path(output.artifact).absolute()
        root = Path(project).resolve()
        resolved = absolute.resolve()
        external = not resolved.is_relative_to(root)
        artifact = str(absolute) if external else resolved.relative_to(root).as_posix()
    output = replace(output, external_artifact=external)
    record = asdict(output)
    record["artifact"] = artifact
    if not external:
        del record["external_artifact"]
    temporary.write_text(json.dumps(record, indent=2, allow_nan=False), encoding="utf-8")
    temporary.replace(target)
    return output


def _open_artifact(project, output):
    if not output.artifact or output.external_artifact:
        return output
    artifact = Path(output.artifact)
    windows = PureWindowsPath(output.artifact)
    posix = PurePosixPath(output.artifact)
    if windows.is_absolute() or posix.is_absolute():
        original = windows if windows.is_absolute() else posix
        # Earlier releases wrote these two managed layouts as absolute paths.
        # Reopen the copy in this Project even while the original still exists.
        tail = original.parts[-4:]
        if tail[:3] == ("activity_browser", "workspace_outputs", "results") and tail[-1] == f"{output.record_id}.json":
            artifact = Path(*tail)
        elif len(tail) == 4 and tail[:2] == ("activity_browser", "workspace_artifacts") and len(tail[2]) == 32:
            try:
                UUID(hex=tail[2])
            except ValueError:
                return output
            artifact = Path(*tail)
        else:
            return output
    path = (project / artifact).resolve()
    if not path.is_relative_to(project):
        raise ValueError("A Project output path points outside its Project.")
    return replace(output, artifact=str(path))


def open_records(project):
    project = Path(project).resolve()
    result = []
    for record in sorted(_folder(project).glob("*.json"), key=lambda path: path.stat().st_mtime, reverse=True):
        try:
            output = ProjectOutput(**json.loads(record.read_text(encoding="utf-8")))
            result.append(_open_artifact(project, output))
        except (OSError, RuntimeError, ValueError, TypeError):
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
