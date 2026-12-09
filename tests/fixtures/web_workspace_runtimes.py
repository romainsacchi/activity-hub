"""Lightweight runtime doubles for the browser workflow tests."""

import os
import sys
from pathlib import Path
from shutil import copy2
from types import ModuleType

import bw2data as bd
import numpy as np
from bw2data.backends import ExchangeDataset


def check_iam_folder(scenarios):
    if expected := os.environ.get("ACTIVITY_HUB_TEST_IAM_FOLDER"):
        assert all(scenario.get("filepath") == expected for scenario in scenarios)


class ScenarioInventory:
    def __init__(self, *, scenarios, source_db, **_options):
        check_iam_folder(scenarios)
        self.source = source_db
        self.scenarios = scenarios

    def update(self, sectors=()):
        self.sectors = sectors

    def write_db_to_brightway(self, name):
        bd.Database(self.source).copy(name)
        # Premise's fast writer retains NumPy scalars and uses SQLite columns for endpoints.
        for exchange in ExchangeDataset.select().where(ExchangeDataset.output_database == name):
            del exchange.data["output"]
            exchange.data["amount"] = np.float32(exchange.data["amount"])
            exchange.save()


class ScenarioPackage:
    def __init__(self, *, scenario=None, scenarios=None, **_options):
        check_iam_folder(scenarios if scenarios is not None else [scenario])

    def create_datapackage(self, *, name, transformations):
        path = Path(os.environ[self.source])
        copy2(path, f"{name}.zip")


class TemporalPackage(ScenarioPackage):
    source = "ACTIVITY_HUB_TEST_TEMPORAL_ZIP"


class PathwaysPackage(ScenarioPackage):
    source = "ACTIVITY_HUB_TEST_PATHWAYS_ZIP"


class HourlyElectricity:
    def __init__(self, *, project_name, bg_db_name, my_db_name, inventory_resolution, years, **_options):
        self.project = project_name
        self.source = bg_db_name if isinstance(bg_db_name, str) else bg_db_name[years[0]]
        self.years = years
        self.target = my_db_name
        self.resolution = inventory_resolution
        self.written_database_names = {}

    def write(self):
        for year in self.years:
            name = f"{self.target}_{year}"
            bd.Database(self.source).copy(name)
            self.written_database_names[year] = name

    def lcia(self, methods):
        from types import SimpleNamespace

        from xarray import DataArray

        def hourly(year):
            return {"intensity": DataArray([[.1, .2]], coords={
                "impact_category": [" · ".join(methods[0])],
                "time": [f"{year}-01-01T00:00:00", f"{year}-01-01T01:00:00"],
            }, dims=("impact_category", "time"))}

        return SimpleNamespace(years=self.years, hourly=hourly, impact_category_units={" · ".join(methods[0]): "kg eq"})


for name, engine in (("premise", ScenarioInventory), ("shrecc", HourlyElectricity)):
    module = ModuleType(name)
    module.NewDatabase = engine
    module.__version__ = "test-fixture"
    sys.modules[name] = module

sys.modules["premise"].PathwaysDataPackage = PathwaysPackage
trails_module = ModuleType("premise.trails")
trails_module.TrailsDataPackage = TemporalPackage
sys.modules["premise.trails"] = trails_module
