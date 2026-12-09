"""Monte Carlo and global sensitivity jobs using the desktop calculation engines."""

from math import isfinite
from shutil import copyfile
from zipfile import ZipFile

import bw2data as bd

from activity_browser.bwutils.calculation_setup import active_calculation_setup
from activity_browser.bwutils.commontasks import (
    get_fu_label,
    get_method_label,
    refresh_node,
)

UNCERTAINTY_SOURCES = ("technosphere", "biosphere", "cf", "parameters")


def start_mc(queue, source, values):
    if source.state != "complete" or source.kind != "calculation":
        raise ValueError("Choose a completed LCA calculation before running Monte Carlo.")
    iterations = values.get("iterations")
    seed = values.get("seed")
    if type(iterations) is not int or iterations < 1:
        raise ValueError("Enter at least one Monte Carlo iteration.")
    if seed is not None and (type(seed) is not int or not 0 <= seed <= 2**32 - 1):
        raise ValueError("Enter an integer seed between 0 and 4294967295.")
    includes = {key: values.get(key) is True for key in UNCERTAINTY_SOURCES}
    scenarios = list(dict.fromkeys(row.get("scenario") for row in source.result["scores"] if row.get("scenario") is not None))
    scenario = values.get("scenario")
    if scenarios and scenario not in scenarios:
        raise ValueError("Choose a scenario from the calculation results.")
    if not scenarios:
        scenario = None
    config = {"setup": source.setup, "iterations": iterations, "seed": seed, "scenario": scenario, "includes": includes, "sourceJob": source.identifier}
    return queue.start("montecarlo", f"Monte Carlo · {source.setup}", config, source=source,
                       prepare=lambda folder: copy_scenarios(source.path, folder))


def start_gsa(queue, source, mc, values):
    if mc.state != "complete" or mc.kind != "montecarlo" or not any(mc.result["includes"].values()):
        raise ValueError("Run Monte Carlo with at least one source of uncertainty before sensitivity analysis.")
    if mc.result["iterations"] < 2:
        raise ValueError("Run at least two Monte Carlo iterations before sensitivity analysis.")
    case = values.get("case")
    if type(case) is not int or not 0 <= case < len(mc.result["cases"]):
        raise ValueError("Choose a simulated reference flow and impact category.")
    cutoffs = {key: values.get(key, 0.01) for key in ("technosphereCutoff", "biosphereCutoff")}
    if any(type(value) not in {float, int} or not isfinite(value) or not 0 <= value < 1 for value in cutoffs.values()):
        raise ValueError("Choose sensitivity cutoffs between zero and one.")
    summary = mc.result
    selection = summary["cases"][case]
    identity = {key: selection[key] for key in ("referenceIndex", "categoryIndex")}
    matches = [index for index, row in enumerate(source.result["scores"])
               if row.get("scenario") == summary["scenario"] and all(row.get(key) == value for key, value in identity.items())]
    if source.identifier != summary["sourceJob"] or len(matches) != 1 or (
        "resultCase" in values and (type(values["resultCase"]) is not int or values["resultCase"] != matches[0])
    ):
        raise ValueError("Choose a Monte Carlo simulation for this Result case.")
    config = {key: summary[key] for key in ("setup", "iterations", "seed", "scenario", "includes")}
    provenance = {"sourceJob": source.identifier, "simulation": mc.identifier, "case": matches[0], **identity,
                  "scenario": summary["scenario"], **cutoffs}
    config.update({"case": selection, "provenance": provenance, **cutoffs})
    return queue.start("gsa", f"Global sensitivity · {source.setup}", config, source=source,
                       prepare=lambda folder: copy_scenarios(source.path, folder))


def copy_scenarios(source, folder):
    path = source / "scenarios.pkl"
    if path.is_file():
        copyfile(path, folder / path.name)


def simulate(values, folder):
    import pandas as pd

    from activity_browser.bwutils.montecarlo import MonteCarloLCA

    setup = active_calculation_setup(values["setup"])
    for method in setup["ia"]:
        if method not in bd.methods:
            raise ValueError("One of this calculation's impact categories has been removed.")
    scenarios = pd.read_pickle(folder / "scenarios.pkl") if values.get("scenario") is not None else None
    mc = MonteCarloLCA(values["setup"], setup)
    mc.calculate(iterations=values["iterations"], seed=values["seed"], scenario_df=scenarios,
                 scenario=values.get("scenario"), **values["includes"])
    return mc


def run_mc(values, folder):
    import numpy as np
    import pandas as pd

    mc = simulate(values, folder)
    cases = []
    frames = []
    for fu_index, demand in enumerate(mc.func_units):
        reference = " + ".join(get_fu_label(refresh_node(key), amount) for key, amount in demand.items())
        for method_index, method in enumerate(mc.methods):
            samples = mc.results[:, fu_index, method_index]
            if not np.isfinite(samples).all():
                raise ValueError("Monte Carlo produced non-finite scores. Check the definitions of uncertainty.")
            deciles = np.quantile(samples, [0.025, 0.5, 0.975]).tolist()
            category = get_method_label(method)
            unit = bd.methods[method].get("unit", "")
            standard_deviation = float(np.std(samples, ddof=1)) if samples.size > 1 else None
            cases.append({"reference": reference, "category": category, "unit": unit, "mean": float(np.mean(samples)),
                          "sd": standard_deviation, "interval": deciles,
                          "samples": samples.tolist(), "referenceIndex": fu_index, "categoryIndex": method_index})
            frames.append(pd.DataFrame({"Reference flow": reference, "Impact category": category, "Unit": unit,
                                        "Iteration": np.arange(1, mc.iterations + 1), "Score": samples}))
    report = pd.concat(frames, ignore_index=True)
    if mc.last_run_scenario is not None:
        report.insert(2, "Scenario", mc.last_run_scenario)
    report.to_csv(folder / "monte-carlo.csv", index=False)
    report.to_excel(folder / "monte-carlo.xlsx", index=False)
    return {"setup": values["setup"], "sourceJob": values["sourceJob"], "cases": cases, **mc.last_run_summary}


def export_mc_iterations(result, case, scope, format):
    from .results import TABLE_EXPORT_TYPES, table_delimited, table_workbook

    cases = result["cases"]
    if not case.isdecimal() or not 0 <= int(case) < len(cases):
        raise ValueError("Choose a simulated reference flow and impact category.")
    if scope not in {"category", "reference"} or format not in {"csv", "xlsx"}:
        raise ValueError("Choose an available Monte Carlo table export.")
    selected = cases[int(case)]
    visible = ([selected] if scope == "reference" else
               [item for item in cases if item["categoryIndex"] == selected["categoryIndex"]])
    headers = ["Iteration", *(f"{item['reference']} ({selected['unit']})" for item in visible)]
    rows = enumerate(zip(*(item["samples"] for item in visible), strict=True), start=1)
    values = ((index, *samples) for index, samples in rows)
    body = table_workbook(headers, values) if format == "xlsx" else table_delimited(headers, values, format)
    return body, TABLE_EXPORT_TYPES[format]


def run_gsa(values, folder):
    import numpy as np

    from activity_browser.bwutils.sensitivity_analysis import GlobalSensitivityAnalysis

    mc = simulate(values, folder)
    selection = values["case"]
    reference = selection["referenceIndex"]
    category = selection["categoryIndex"]
    if np.ptp(mc.results[:, reference, category]) == 0:
        raise ValueError("This Monte Carlo result does not vary. Select uncertainty that affects the result.")
    analysis = GlobalSensitivityAnalysis(mc)
    analysis.perform_GSA(act_number=reference, method_number=category,
                         cutoff_technosphere=values["technosphereCutoff"], cutoff_biosphere=values["biosphereCutoff"])
    table = getattr(analysis, "df_final", None)
    if table is None or table.empty:
        raise ValueError("No suitable uncertain inputs remained for sensitivity analysis. Check the cutoffs and Monte Carlo settings.")
    analysis.export_GSA_all(folder / "sensitivity.xlsx")
    source, inputs = analysis.export_GSA_all_csv(folder / "sensitivity.csv")
    with ZipFile(folder / "sensitivity.zip", "w") as archive:
        for path in (source, inputs):
            archive.write(path, path.name)
    return {"setup": values["setup"], "reference": selection["reference"], "category": selection["category"],
            "provenance": values["provenance"], **mc.last_run_summary,
            "headers": table.columns.tolist(), "sources": analysis.row_sources,
            "rows": table.astype(object).where(table.notna(), None).values.tolist()}
