"""Verify proposed Brightway providers during a scenario handoff."""

from numbers import Integral

import bw2data as bd


def node_for_key(key):
    return bd.get_node(id=int(key)) if isinstance(key, Integral) else bd.get_node(key=key)


def provider_identity(node):
    return (node.get("name"), node.get("reference product") or node.get("name"),
            node.get("location"), node.get("unit"))


def depends_on_background(node, source, scenario):
    if not source:
        return False
    pending = [node]
    checked = set()
    while pending:
        current = pending.pop()
        if current["database"] == source:
            return True
        if current.key in checked or current["database"] == scenario:
            continue
        checked.add(current.key)
        if source not in bd.Database(current["database"]).find_graph_dependents():
            continue
        if processor := current.get("processor"):
            pending.append(node_for_key(tuple(processor)))
        pending.extend(exchange.input for exchange in current.technosphere())
    return False
