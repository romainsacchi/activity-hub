"""Build offline historical and TYNDP inputs for the real SHRECC runtime."""

import sys
from pathlib import Path

import bw2data as bd
import numpy as np
import pandas as pd
import xarray as xr
from shrecc.result_store import (
    consumption_result_cache_path,
    write_solved_consumption_result_cache,
)
from shrecc.tyndp import TYNDP_DEMAND_CATEGORY, tyndp_scenario_paths


def electricity_project(data):
    bd.projects.set_current("Electricity verification", update=False)
    flow = ("science-biosphere", "dust")
    bd.Database(flow[0]).write({flow: {"name": "Dust", "unit": "kilogram", "type": "emission"}})
    background = "electricity-background"
    inventory = {}
    for code, name, emission in (
        ("mix", "electricity, high voltage, production mix", .25),
        ("hydro", "electricity production, hydro, run-of-river", .2),
    ):
        key = (background, code)
        inventory[key] = {
            "name": name, "reference product": "electricity, high voltage", "location": "CH",
            "unit": "kilowatt hour", "type": "processwithreferenceproduct",
            "exchanges": [
                {"amount": 1., "type": "production", "input": key},
                {"amount": emission, "type": "biosphere", "input": flow},
            ],
        }
    bd.Database(background).write(inventory)
    method = bd.Method(("Verification", "Fixture dust"))
    method.register(unit="kg eq")
    method.write([(flow, 2.)])

    times = pd.date_range("2024-01-31T22:00:00", periods=3, freq="h")
    generation = xr.DataArray([[[25.]], [[50.]], [[100.]]], coords={
        "time": times, "producer_country": ["CH"], "technology": ["Fixture technology"],
    }, dims=("time", "producer_country", "technology"))
    trade = xr.DataArray(np.zeros((3, 1, 1)), coords={
        "time": times, "exporter_country": ["CH"], "importer_country": ["CH"],
    }, dims=("time", "exporter_country", "importer_country"))
    write_solved_consumption_result_cache(generation, trade, consumption_result_cache_path(data, 2024))

    cache = data / "tyndp" / "cache"
    cache.mkdir(parents=True)
    snapshots = tyndp_scenario_paths(cache, "GA", 2035, 2009)
    model_times = pd.date_range("2035-01-31T22:00:00", periods=3, freq="h")
    columns = pd.MultiIndex.from_product([["Run-of-River [MW]", TYNDP_DEMAND_CATEGORY], ["CH00", "FR00"]],
                                        names=["Category", "Country"])
    pd.DataFrame([[25., 10., 25., 10.], [50., 10., 50., 10.], [100., 10., 100., 10.]],
                 index=model_times, columns=columns).to_pickle(snapshots["production_pickle"])
    pd.DataFrame({"CH00-FR00": [0., 0., 0.]}, index=model_times).to_pickle(snapshots["trade_pickle"])


if __name__ == "__main__":
    electricity_project(Path(sys.argv[1]))
