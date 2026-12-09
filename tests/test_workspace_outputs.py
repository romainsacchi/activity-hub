import json
from pathlib import Path

import pytest


@pytest.mark.parametrize("old_path", [
    "C:\\old Brightway\\source\\activity_browser\\workspace_artifacts\\0123456789abcdef0123456789abcdef\\inventory.zip",
    "/old/Brightway/source/activity_browser/workspace_artifacts/0123456789abcdef0123456789abcdef/inventory.zip",
])
def test_project_outputs_restore_legacy_package_and_preserve_external_link(tmp_path, old_path):
    from shutil import copytree

    from activity_browser.bwutils.workspace_outputs import open_records, record_output

    def register(project, title, artifact):
        return record_output(
            project, project_name="Source", title=title, workspace="TRAILS",
            kind="TRAILS package", version="fixture", provenance={}, artifact=artifact,
        )

    source = tmp_path / "source"
    relative = Path("activity_browser/workspace_artifacts/0123456789abcdef0123456789abcdef/inventory.zip")
    managed = source / relative
    managed.parent.mkdir(parents=True)
    managed.write_bytes(b"managed")
    legacy = register(source, "Managed", managed)
    record = source / "activity_browser" / "workspace_outputs" / f"{legacy.record_id}.json"
    stored = json.loads(record.read_text())
    stored["artifact"] = old_path
    record.write_text(json.dumps(stored))
    external = tmp_path / "another-study" / relative
    external.parent.mkdir(parents=True)
    external.write_bytes(b"external")
    register(source, "External", external)

    restored = tmp_path / "restored"
    copytree(source, restored)
    outputs = {output.title: output.artifact for output in open_records(restored)}
    assert Path(outputs["Managed"]) == (restored / relative).resolve()
    assert Path(outputs["External"]) == external
