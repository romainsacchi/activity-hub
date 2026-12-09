"""Run an existing conventional Brightway calculation setup without Qt."""

import csv
from io import StringIO
from math import isfinite
from numbers import Real

import bw2data as bd
from bw2data.errors import UnknownObject

from .activity_metadata import read_primary_metadata
from .calculation_setup import active_calculation_setup
from .commontasks import get_fu_label, get_method_label, reference_flow_parts, refresh_node, unit_of_method
from .lca_inputs import activity_direct_impacts, lca_for_tree_selection


def _top_contributions(lca):
    impacts = activity_direct_impacts(lca)
    ranked = sorted(((key, value) for key, value in impacts.items() if value),
                    key=lambda pair: (-abs(pair[1]), pair[0]))
    top = ranked[:12]
    names = read_primary_metadata(ids=[key for key, _ in top]).set_index("id")["name"].to_dict()
    return len(ranked), [
        {"id": str(key), "name": names.get(key) or str(key), "impact": value}
        for key, value in top
    ]


def validated_setup(name):
    if not isinstance(name, str) or name not in bd.calculation_setups:
        raise ValueError("Choose an existing calculation setup.")
    setup = active_calculation_setup(name)
    if not setup["inv"]:
        raise ValueError("This calculation setup has no active reference flows.")
    if not setup["ia"]:
        raise ValueError("This calculation setup has no active impact categories.")
    for demand_index, demand in enumerate(setup["inv"]):
        if not demand or any(
            isinstance(amount, bool) or not isinstance(amount, Real) or not isfinite(amount) or amount == 0
            for amount in demand.values()
        ):
            raise ValueError(f"Reference flow {demand_index + 1} needs finite, nonzero amounts.")
    return setup


def calculate_setup_scores(name, scenarios=None, on_result=None):
    setup = validated_setup(name)
    if scenarios is None:
        rows = score_rows(setup)
    else:
        rows = (result for scenario in scenarios for result in score_rows(setup, scenario, scenarios[[scenario]]))
    results = []
    for index, (row, lca) in enumerate(rows):
        if on_result is not None:
            on_result(index, row, lca)
        results.append(row)
    report = StringIO()
    writer = csv.writer(report)
    columns = ["Reference flow", "Impact category", "Unit", "Score"]
    if scenarios is not None:
        columns.append("Scenario")
    writer.writerow(columns)
    for row in results:
        values = [row["referenceFlow"], row["category"], row["unit"], row["score"]]
        if scenarios is not None:
            values.append(row["scenario"])
        writer.writerow(values)
    return {"setup": name, "scores": results, "csv": report.getvalue()}


def score_rows(setup, scenario=None, changes=None):
    lca = scope = None
    for demand_index, demand in enumerate(setup["inv"]):
        try:
            providers = [(refresh_node(key), amount) for key, amount in demand.items()]
            label = " + ".join(get_fu_label(provider, amount) for provider, amount in providers)
        except UnknownObject as error:
            raise ValueError(f"A provider for reference flow {demand_index + 1} no longer exists.") from error
        provider, amount = providers[0]
        product, process, location, database = reference_flow_parts(provider)
        flow = {"amount": amount, "unit": provider.get("unit") or "", "product": product,
                "process": process, "location": location, "database": database}
        for method_index, method in enumerate(setup["ia"]):
            if method not in bd.methods:
                raise ValueError(f"Impact category {get_method_label(method)} no longer exists.")
            if changes is None:
                lca, scope = lca_for_tree_selection(
                    has_scenarios=False, mlca=None, demand=demand, method=method,
                    scenario_idx=None, method_idx=method_index, cached_lca=lca, cached_scope=scope,
                )
            else:
                lca = calculate_scenario_case(demand, method, changes)
            score = float(lca.score)
            if not isfinite(score):
                raise ValueError(f"The calculation returned a non-finite score for {get_method_label(method)}.")
            count, contributions = _top_contributions(lca)
            yield {
                "referenceFlow": label, "category": get_method_label(method),
                "referenceFlowDetails": flow,
                "unit": unit_of_method(method), "score": score,
                "referenceIndex": demand_index, "categoryIndex": method_index,
                "contributionCount": count, "contributions": contributions,
                **({"scenario": scenario} if scenario is not None else {}),
            }, lca


def calculate_scenario_case(demand, method, changes):
    import bw2calc as bc

    from .lca_inputs import prepared_lca_inputs
    from .parameters.parameter_montecarlo import (
        matrix_coords_for_exchange,
        write_matrix_amount,
    )
    from .superstructure.dataframe import arrays_from_indexed_superstructure

    inventory, packages, _ = prepared_lca_inputs(demand, method)
    lca = bc.LCA(demand=inventory, data_objs=packages)
    active = changes.dropna()
    if not active.empty:
        lca.load_lci_data()
        indices, amounts = arrays_from_indexed_superstructure(active, metadata_frame=read_primary_metadata())
        for index, (amount,) in zip(indices, amounts):
            coordinates = matrix_coords_for_exchange(lca, flow_type=index.flow_type,
                input_database=index.input.database, input_code=index.input.code,
                output_database=index.output.database, output_code=index.output.code,
                input_id=index.input_id, output_id=index.output_id)
            if coordinates is not None:
                write_matrix_amount(lca, *coordinates, -amount if index.flip else amount)
    lca.lci()
    lca.lcia()
    return lca
