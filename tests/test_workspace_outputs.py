import json
from pathlib import Path

import pytest


def test_trails_totals_reduce_sparse_chunks_without_broadcasting():
    import numpy as np
    import xarray as xr

    dask = pytest.importorskip("dask.array")
    sparse = pytest.importorskip("sparse")
    from activity_browser.bwutils.workspace_scenarios import _sum_trails_activities

    block = sparse.COO([[1, 2, 3, 4], [1, 1, 1, 2], [0, 0, 0, 1]],
                       [1.5, np.nan, 3.0, -2.5], shape=(16, 32, 2))
    chunk = dask.from_array(block, chunks=block.shape)
    inventory = xr.DataArray(dask.concatenate([chunk, chunk], axis=0),
                             dims=("activity", "flow", "year"), coords={"year": [2030, 2031]})

    totals = _sum_trails_activities(inventory)
    assert totals.dims == ("flow", "year")
    assert totals.coords["year"].values.tolist() == [2030, 2031]
    assert not any(layer.startswith(("where-", "zeros_like-")) for layer in totals.data.dask.layers)
    result = totals.data.compute(scheduler="synchronous")
    assert result.nnz == 2
    assert result[1, 0] == 9
    assert result[2, 1] == -5


def test_premise_pathways_mapping_keeps_activities_and_restores_diagnostics(tmp_path, monkeypatch):
    from types import SimpleNamespace

    import yaml

    monkeypatch.chdir(tmp_path)
    premise = pytest.importorskip("premise")
    from activity_browser.mod.premise_pathways import create_pathways_datapackage

    exporter = getattr(premise, "PathwaysDataPackage", None)
    if exporter is None:
        pytest.skip("This Premise runtime does not provide the Pathways exporter")

    activity = {"name": "metal supplier", "reference product": "metal", "unit": "kilogram"}
    activity_map = {"transformed activities": [activity]}
    mapping = {"metals": {
        **activity_map,
        "material decisions": [{"activity": activity, "status": "preserved"}],
        "material update metrics": {"executed pairs": 1},
        "applied market shares": {"domestic": 1},
        "market diagnostics": [{"reason": "source markets preserved"}],
        "resource diagnostics": [{"name": activity["name"], "product": "metal"}],
        "methodology": {"requested year": 2050},
    }, "final energy": {"electricity": [activity]}}
    scenario = {"mapping": mapping}

    class MappingExport(exporter):
        def create_datapackage(self, *, name, transformations):
            assert name == "scenario"
            assert transformations == ["metals"]
            self.datapackage = SimpleNamespace(scenarios=[scenario])
            self.variables_name_change = {}
            self._add_variables_mapping()
            assert scenario["mapping"] is mapping

    package = object.__new__(MappingExport)
    create_pathways_datapackage(package, name="scenario", transformations=["metals"])

    data = yaml.safe_load((tmp_path / "pathways_temp/mapping/mapping.yaml").read_text())
    assert data == {
        "SE - metals - transformed activities": {"dataset": [activity]},
        "FE - final energy - electricity": {"dataset": [activity]},
    }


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
