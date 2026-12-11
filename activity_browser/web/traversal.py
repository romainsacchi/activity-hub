"""Run and format Tree and Sankey traversals against a calculation snapshot."""

import pickle
from math import isclose, isfinite
from shutil import copyfile

import bw2data as bd
from bw_graph_tools.graph_traversal import (
    NewNodeEachVisitGraphTraversal,
    SameNodeEachVisitGraphTraversal,
)

from activity_browser.bwutils.activity_metadata import read_primary_metadata
from activity_browser.bwutils.calculation_setup import active_calculation_setup
from activity_browser.bwutils.graph_traversal import (
    engine,
    partition_plots,
    sankey,
    tree,
)
from activity_browser.bwutils.lca_inputs import activity_direct_impacts, lca_for_tree_selection
from activity_browser.bwutils.setup_scores import calculate_scenario_case

from .results import TABLE_EXPORT_TYPES, TEXT_TABLE_DELIMITERS, table_delimited, table_workbook

STOP_FILE = "stop-traversal"
CHECKPOINT_FILE = "traversal-state.pkl"


class _TreeTraversal(engine.StoppableTraversal, SameNodeEachVisitGraphTraversal):
    pass


class _SankeyTraversal(engine.StoppableTraversal, NewNodeEachVisitGraphTraversal):
    pass


def start(queue, source, values):
    source.collect()
    if source.state != "complete" or source.kind != "calculation":
        raise ValueError("Choose a completed LCA calculation.")
    case = values.get("case")
    if type(case) is not int or not 0 <= case < len(source.result["scores"]):
        raise ValueError("Choose a reference flow, category and scenario from the calculation.")
    score = source.result["scores"][case]
    kind = values.get("kind", "tree")
    cutoff = values.get("cutoff", 0.001)
    if not isinstance(kind, str) or kind not in {"tree", "sankey"} or type(cutoff) not in {int, float} or not 0 < cutoff < 1:
        raise ValueError("Choose a graph and an engine cutoff between zero and one.")
    mode = values.get("mode", "tier")
    if not isinstance(mode, str) or mode not in {"all", "tier", "path", "cumulative"}:
        raise ValueError("Choose a valid traversal display setting.")
    minimum, maximum, default = {
        "all": (0, float("inf"), 2),
        "tier": (1 if kind == "tree" else 0, 20, 3),
        "path": (0.1, 100, 1),
        "cumulative": (1, 99, 50),
    }[mode]
    target = values.get("target", default)
    if type(target) not in {int, float} or not isfinite(target) or not minimum <= target <= maximum:
        raise ValueError("Choose a valid traversal target." if mode == "all" else
                         f"Choose a traversal target between {minimum} and {maximum}.")
    if mode in {"tier", "cumulative"} and target != int(target):
        raise ValueError("Choose a whole number for this traversal target.")
    initial = kind == "tree" and mode == "tier" and values.get("initial") is True
    options = {"view": kind, "cutoff": cutoff, "mode": mode, "target": target, "score": score,
               "setup": source.setup, "aggregate": values.get("aggregate"), "color": values.get("color", "direct"),
               "sourceJob": source.identifier, "case": case, "initial": initial}
    previous = None
    if values.get("prior") is not None:
        previous = queue.lookup(values["prior"])
        previous.collect()
        same_case = (previous.kind == "traversal" and previous.state == "complete"
                     and previous.result["sourceJob"] == source.identifier
                     and previous.result["case"] == case and previous.result["view"] == kind)
        if not same_case:
            raise ValueError("Choose a completed traversal for this result case.")
        if not isclose(previous.result["options"]["cutoff"], cutoff * 100, rel_tol=1e-12):
            previous = None
    branch = values.get("branch")
    if branch is None and mode == "all":
        previous = None
    if branch is not None:
        visible = values.get("visible")
        if (previous is None or type(branch) is not int or not isinstance(visible, list)
                or any(type(uid) is not int for uid in visible) or branch not in visible):
            raise ValueError("Choose a visible process from this traversal.")
        calculated = {node["id"] for node in previous.result["all"]["nodes"] + previous.result["graph"]["nodes"]}
        if not calculated.issuperset(visible):
            raise ValueError("Choose processes from this traversal.")
        adjusted = previous.result.get("adjusted")
        if adjusted is None:
            adjusted = [node["id"] for node in previous.result["graph"]["nodes"]]
        options.update(branch=branch, visible=visible, adjusted=adjusted)

    def prepare(folder):
        path = source.path / "scenarios.pkl"
        if path.is_file():
            copyfile(path, folder / "scenarios.pkl")
        if previous is not None:
            copyfile(previous.path / CHECKPOINT_FILE, folder / CHECKPOINT_FILE)

    return queue.start("traversal", f"{kind.capitalize()} · {source.setup}", options, source=source,
                       prepare=prepare, keep=True)


def request_stop(job):
    job.collect()
    if job.state == "running":
        (job.path / STOP_FILE).touch(exist_ok=True)


def _restore_checkpoint(path, walk, state):
    # Only read an immutable checkpoint created by another job in this service.
    with path.open("rb") as stream:
        nodes, edges, flows, visited, count, limit = pickle.load(stream)
    walk._nodes, walk._edges, walk._flows = nodes, edges, flows
    walk._root_node = nodes[walk._functional_unit_unique_id]
    walk._calculation_count.value = count
    walk._max_calc = limit
    state.visited_nodes = visited


def _expand_branch(state, branch, visible, *, use_sankey, should_continue):
    if use_sankey:
        for uid in sankey.unopened_same_activity_hops(state.nodes, branch, state.visited_nodes):
            if not should_continue():
                break
            engine.safe_traverse_from_node(state, uid)
        return sankey.include_new_unique_suppliers(
            visible, state.nodes, state.edges, branch, root_uid=state._root_node.unique_id,
        )
    engine.safe_traverse_from_node(state, branch)
    return visible | {edge.producer_unique_id for edge in state.edges if edge.consumer_unique_id == branch}


def run(values, folder):
    from bw2data.backends import sqlite3_lci_db

    from activity_browser.bwutils.activity_metadata import read_secondary_metadata

    stop_request = folder / STOP_FILE
    if stop_request.exists():
        return None
    phase = folder / "phase"
    phase.write_text("Calculating LCA…", encoding="utf-8")
    setup = active_calculation_setup(values["setup"])
    score = values["score"]
    reference = setup["inv"][score["referenceIndex"]]
    method = setup["ia"][score["categoryIndex"]]
    if "scenario" in score:
        import pandas as pd

        changes = pd.read_pickle(folder / "scenarios.pkl")[[score["scenario"]]]
        lca = calculate_scenario_case(reference, method, changes)
    else:
        lca, _ = lca_for_tree_selection(has_scenarios=False, mlca=None, demand=reference,
                                        method=method, scenario_idx=None, method_idx=score["categoryIndex"])
    use_sankey = values["view"] == "sankey"
    partial = False

    def should_continue():
        nonlocal partial
        partial = stop_request.exists()
        return not partial

    if stop_request.exists():
        return None
    phase.write_text("Traversing supply chain…", encoding="utf-8")
    cls = _SankeyTraversal if use_sankey else _TreeTraversal
    settings = engine.traversal_settings(lca, cutoff=values["cutoff"])
    walk = cls(lca=lca, settings=settings, should_continue=should_continue)
    state = sankey.SankeyNNEVState(walk) if use_sankey else walk
    graph_model = sankey if use_sankey else engine
    root = walk._functional_unit_unique_id
    total = float(lca.score)
    directs = activity_direct_impacts(lca) if use_sankey else {}
    checkpoint = folder / CHECKPOINT_FILE
    resumed = checkpoint.is_file()
    if resumed:
        _restore_checkpoint(checkpoint, walk, state)
    direct_lookup = sankey.inventory_direct_lookup(state.nodes, directs) if directs else None
    branch = values.get("branch")
    mode = values["mode"]
    included = None
    with engine.suppress_graph_traversal_warnings():
        if not resumed:
            if mode == "all":
                walk.traverse()
                if use_sankey:
                    state.visited_nodes.update(edge.consumer_unique_id for edge in state.edges)
            elif use_sankey:
                engine.safe_traverse_from_node(state, root)
            else:
                walk.traverse(depth=2)
        if branch is not None:
            included = _expand_branch(
                state, branch, set(values["visible"]), use_sankey=use_sankey, should_continue=should_continue,
            )
        elif mode != "all" and not values.get("initial") and not partial:
            planned, _ = graph_model.run_expand_policy(
                state, mode=mode, value=values["target"], total_score=total,
                on_progress=lambda *_: should_continue(), direct_lookup=direct_lookup,
            )
            if not use_sankey:
                included = planned
    nodes, edges = state.nodes, state.edges
    if partial and (not edges or branch is not None):
        return None
    with checkpoint.open("wb") as stream:
        pickle.dump((nodes, edges, walk.flows, state.visited_nodes, walk.calculation_count, walk._max_calc), stream)
    phase.write_text("Preparing partial graph…" if partial else "Preparing graph…", encoding="utf-8")
    units = bd.methods[method].get("unit", "")
    primary = read_primary_metadata(ids=sorted({int(node.activity_datapackage_id) for uid, node in nodes.items() if uid != root}))
    secondary = read_secondary_metadata(sqlite3_lci_db._filepath, None, ["unit"], keys=list(primary.index))
    metadata = primary.join(secondary).reindex(columns=["id", "name", "product", "location", "database", "unit", "code"]).fillna("")
    metadata = metadata.set_index("id").to_dict("index")
    lookup = lambda aid: metadata.get(aid, {})
    if branch is None and mode == "all":
        included = set(nodes)
    elif included is None:
        target = 0 if values.get("initial") else values["target"]
        included, _ = graph_model.graph_display_set(
            nodes, edges, mode=mode, value=target, total_score=total,
            root_uid=root, visited=state.visited_nodes, direct_lookup=direct_lookup,
        )
    tiers = engine.compute_node_tiers(nodes, edges, root)
    by_pair = {(edge.producer_unique_id, edge.consumer_unique_id): edge.amount for edge in edges}

    def graph_payload(included_uids=None, aggregate_by=None):
        payload = graph_model.d3_graph_payload(
            nodes, edges, total, root_uid=root, metadata_lookup=lookup, unit=units,
            aggregate_by=aggregate_by, color_by=values["color"], included_uids=included_uids, opened_uids=state.visited_nodes,
        )
        if use_sankey:
            sankey.add_edge_amounts(payload, nodes, edges)
            sankey.overlay_inventory_directs(payload, lca, total, directs=directs)
        else:
            for edge in payload["edges"]:
                pair = (edge.get("producer_unique_id"), edge.get("consumer_unique_id"))
                if pair in by_pair:
                    edge["amount"] = float(by_pair[pair])
                    edge["tooltip"] = engine.format_graph_edge_tooltip(edge)
        for node in payload["nodes"]:
            if "activity_id" in node:
                node["activity_id"] = str(node["activity_id"])
            node["tier"] = tiers.get(node["id"], tiers.get(node.get("parent_id"), -1) + 1)
            if not use_sankey and not node["is_aggregate"]:
                visit = nodes[node["id"]]
                node["supply_amount"] = float(visit.supply_amount)
                node["supply_unit"] = lookup(visit.activity_datapackage_id).get("unit", "")
        return payload

    overall = graph_payload(included)
    all_nodes = graph_payload()
    aggregate = values.get("aggregate") or ""
    plots = {}
    if aggregate:
        plots["groupedGraph"] = graph_payload(included, aggregate)
        plots["fullGroupedGraph"] = graph_payload(aggregate_by=aggregate)
    partition = {}
    full_partition = {}
    if not use_sankey:
        segments = partition_plots.build_plot_segments(nodes, edges, total, max_depth=max(tiers.values(), default=0) + 1,
            root_uid=root, metadata_lookup=lookup, included_uids=included, aggregate_by=aggregate)
        partition = partition_plots.d3_plot_payload(segments, "icicle", units, color_by=values["color"])
        full_segments = partition_plots.build_plot_segments(nodes, edges, total, max_depth=max(tiers.values(), default=0) + 1,
            root_uid=root, metadata_lookup=lookup, aggregate_by=aggregate)
        full_partition = partition_plots.d3_plot_payload(full_segments, "icicle", units, color_by=values["color"])
    stats = (sankey.unique_process_stats(nodes, edges, root, total, included, direct_lookup=direct_lookup)
             if use_sankey else tree.tree_stats(nodes, total, root_uid=root, edges=edges))
    frame = tree.flatten_to_dataframe(nodes, edges, total, lookup)
    if branch is not None:
        adjusted = values["adjusted"]
        if use_sankey:
            by_activity = {node["activity_id"]: node["id"] for node in all_nodes["nodes"] if "activity_id" in node}
            adjusted = [by_activity[str(nodes[uid].activity_datapackage_id)] for uid in adjusted if uid in nodes]
        plots["adjusted"] = adjusted
    return {"view": values["view"], "score": total, "unit": units, "partial": partial, "graph": overall, "all": all_nodes, "plot": partition, "fullPlot": full_partition, **plots,
            "sourceJob": values["sourceJob"], "case": values["case"],
            "options": {"cutoff": values["cutoff"] * 100, "mode": values["mode"], "target": values["target"],
                        "color": values["color"], "aggregate": aggregate},
            "stats": stats, "reference": score["referenceFlow"], "category": score["category"], "scenario": score.get("scenario"),
            "csv": frame.to_csv(index=False)}


def export_visible_traversal(job, values):
    job.collect()
    if job.kind != "traversal" or job.state != "complete":
        raise ValueError("Choose a completed traversal.")
    result = job.result
    graph = result["all"] if values.get("expanded") is True else result["graph"]
    included = values.get("nodes")
    if not isinstance(included, list) or any(type(identifier) is not int for identifier in included):
        raise ValueError("Choose the processes visible in the traversal.")
    order = dict.fromkeys(included)
    visible = set(order)
    by_id = {node["id"]: node for node in graph["nodes"]}
    connections = {}
    for edge in graph["edges"]:
        if edge["source_id"] in visible and edge["target_id"] in visible:
            connections.setdefault(edge["source_id"], edge)
    headers = ["Process", "Tier", "Direct impact", "Cumulative impact", "Impact unit",
               "Path impact (%)", "Incoming flow", "Flow unit", "Selected"]
    tree_table = result["view"] == "tree"
    if tree_table:
        headers.extend(["Product", "Location", "Database", "Direct impact (%)", "Flow amount", "Supply unit", "Visit", "Visit path"])
    headers.extend(["Activity ID", "Reference flow", "Impact category", "Scenario", "Calculation run"])
    rows = []
    for identifier in order:
        node = by_id.get(identifier)
        if node is None:
            continue
        edge = connections.get(identifier, {})
        row = [node["name"] or node["product"], node["tier"], node["direct_emissions_score"],
               node["cumulative_score"], result["unit"], node["path_pct"], edge.get("amount"),
               edge.get("amount_unit", ""), identifier == values.get("selected")]
        if tree_table:
            path = [identifier]
            while path[-1] in connections:
                path.append(connections[path[-1]]["target_id"])
            row.extend([node.get("product", ""), node.get("location", ""), node.get("database", ""),
                        node.get("direct_pct"), node.get("supply_amount"), node.get("supply_unit", ""),
                        identifier, " → ".join(map(str, reversed(path)))])
        row.extend([node.get("activity_id", ""), result["reference"], result["category"], result["scenario"], result["sourceJob"]])
        rows.append(row)
    format = values.get("format")
    if format == "xlsx":
        return table_workbook(headers, rows), TABLE_EXPORT_TYPES[format]
    if format in TEXT_TABLE_DELIMITERS:
        return table_delimited(headers, rows, format), TABLE_EXPORT_TYPES[format]
    raise ValueError("Choose CSV or Excel for the traversal table.")
