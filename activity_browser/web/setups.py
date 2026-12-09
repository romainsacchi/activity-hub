"""Read and maintain conventional Brightway calculation setups."""

from copy import deepcopy

import bw2data as bd

from activity_browser.bwutils.activity_metadata import activity_labels
from activity_browser.bwutils.calculation_setup import (
    IA_ACTIVE,
    INV_ACTIVE,
    SCENARIO_PATHS,
    active_flags,
    calculation_setup_version as version,
    ensure_active_lists,
    move_rows,
)
from activity_browser.bwutils.commontasks import is_node_product_or_waste

from .activity_actions import get_activity, selected_activities
from .flow_actions import finite
from .impact_categories import name_path
from .project import ProjectConflict


def existing(name):
    if not isinstance(name, str) or name not in bd.calculation_setups:
        raise ValueError("Choose an existing calculation setup.")
    return bd.calculation_setups[name]


def details(name, *, expected_version=None):
    setup = existing(name)
    current_version = version(setup)
    if expected_version is not None and expected_version != current_version:
        raise ProjectConflict("This setup changed in another tab. Reopen it before choosing reference flows.", "setup-changed")
    demands = []
    labels = activity_labels(key for row in setup.get("inv", []) for key in row)
    product_types = set(bd.labels.product_node_types)
    processors = activity_labels(item["processor"] for item in labels.values()
                                if item["type"] in product_types and item["processor"] is not None)
    for row, active in zip(setup.get("inv", []), active_flags(setup, "inv")):
        entries = []
        for key, amount in row.items():
            item = labels.get(key)
            if item is None:
                entries.append({"id": None, "name": "Missing Activity", "database": "", "product": str(key),
                                "location": "", "unit": "", "amount": amount, "process": ""})
                continue
            process = (processors.get(item["processor"], {}).get("name")
                       if item["type"] in product_types else item["name"])
            entries.append({**{field: item[field] or "" for field in ("name", "database", "product", "location", "unit", "type")},
                            "id": str(item["id"]), "amount": amount, "process": process or ""})
        demands.append({"entries": entries, "active": active})
    categories = []
    for key, active in zip(setup.get("ia", []), active_flags(setup, "ia")):
        path = (key,) if isinstance(key, str) else tuple(key)
        metadata = bd.methods.get(path, {})
        categories.append({"name": path, "active": active, "unit": metadata.get("unit") or "",
                           "factorCount": metadata.get("num_cfs")})
    return {"name": name, "version": current_version, "demands": demands, "categories": categories,
            "hasScenarios": bool(setup.get(SCENARIO_PATHS))}


def demand_from_rows(entries):
    if not isinstance(entries, list) or not entries:
        raise ValueError("Add a product or waste to the reference flow.")
    demand = {}
    for entry in entries:
        activity = reference_activity(entry.get("id"))
        amount = finite(entry.get("amount"), "the reference-flow amount")
        if not amount:
            raise ValueError("Reference-flow amounts must be nonzero.")
        if activity.key in demand:
            raise ValueError("Combine repeated amounts for the same product or waste.")
        demand[activity.key] = amount
    return demand


def reference_activity(identifier):
    activity = get_activity(identifier)
    if not is_node_product_or_waste(activity):
        raise ValueError("Calculate a reference flow from a product or waste.")
    return activity


def setup_category(name):
    item = name_path(name)
    if item not in bd.methods:
        raise ValueError("Choose an existing impact category.")
    return item


def dropped_rows(kind, entries):
    if not isinstance(entries, list) or not entries:
        raise ValueError("Drop one or more reference flows or impact categories.")
    if kind == "ia":
        return [setup_category(name) for name in entries]
    activities = [reference_activity(identifier) for identifier in entries]
    return [{activity.key: -1.0 if activity.get("type") == "waste" else 1.0} for activity in activities]


def dropped_setup_demands(identifiers):
    if not isinstance(identifiers, list) or not identifiers or any(not isinstance(item, str) for item in identifiers):
        raise ValueError("Drop one or more products to create a calculation setup.")
    product_types = {*bd.labels.product_node_types, "processwithreferenceproduct"}
    activities = [get_activity(item) for item in dict.fromkeys(identifiers)]
    if any(activity.get("type") not in product_types for activity in activities):
        raise ValueError("Drop products from the active Project to create a calculation setup.")
    return [{key: 1.0} for key in dict.fromkeys(activity.key for activity in activities)]


def selected_setup_demands(identifiers):
    demands = []
    for activity in selected_activities(identifiers):
        if not is_node_product_or_waste(activity):
            raise ValueError("Calculate a reference flow from a product or waste.")
        productions = list(activity.upstream(["production"]))
        amount = finite(productions[0].get("amount", 1.0) if len(productions) == 1 else 1.0, "the reference-flow amount")
        if not amount:
            raise ValueError("Reference-flow amounts must be nonzero.")
        demands.append({activity.key: amount})
    return demands


def delete_selection(values, *, review):
    names = values.get("names")
    if not isinstance(names, list) or not names or any(not isinstance(name, str) for name in names):
        raise ValueError("Select one or more calculation setups.")
    names = list(dict.fromkeys(names))
    store = bd.calculation_setups
    if any(name not in store for name in names):
        raise ProjectConflict("A selected setup was removed or renamed. Reopen the setup list.", "setup-changed")
    selected = {name: store[name] for name in names}
    reviewed_version = version(selected)
    if review:
        return {"names": names, "version": reviewed_version}
    if values.get("confirmed") is not True:
        raise ValueError("Confirm deletion of the selected calculation setups.")
    if values.get("reviewed") != reviewed_version:
        raise ProjectConflict("A selected setup changed. Review the deletion again.", "setup-changed")
    # Write the whole selection in one atomic Brightway file replacement.
    store.data = {name: setup for name, setup in store.items() if name not in selected}
    try:
        store.serialize()
    except Exception:
        store.load()
        raise
    return {"deleted": len(names), "names": names}


def manage(values):
    operation = values.get("operation")
    if operation in {"delete-many-review", "delete-many"}:
        return delete_selection(values, review=operation == "delete-many-review")
    name = values.get("name")
    if operation in {"create", "rename", "duplicate"}:
        destination = values.get("destination", name)
        if not isinstance(destination, str) or not destination.strip():
            raise ValueError("Enter a calculation setup name.")
        destination = destination.strip()
        if destination in bd.calculation_setups:
            raise ValueError(f"Calculation setup {destination!r} already exists.")
    if operation == "create":
        entries = values.get("entries")
        if sum((entries is not None, "droppedProducts" in values, "selectedProducts" in values)) > 1:
            raise ValueError("Choose how to add reference flows to the new setup.")
        if "selectedProducts" in values:
            demands = selected_setup_demands(values["selectedProducts"])
        elif "droppedProducts" in values:
            demands = dropped_setup_demands(values["droppedProducts"])
        else:
            demands = [demand_from_rows(entries)] if entries else []
        bd.calculation_setups[destination] = {"inv": demands, "ia": []}
        bd.calculation_setups.serialize()
        return details(destination)
    setup = existing(name)
    expected = values.get("version")
    if (expected is not None or operation == "remove-many") and expected != version(setup):
        raise ProjectConflict("This setup changed in another tab. Reopen it before editing.", "setup-changed")
    if operation == "delete":
        if values.get("confirmed") is not True:
            raise ValueError(f"Confirm deletion of calculation setup {name!r}.")
        del bd.calculation_setups[name]
        bd.calculation_setups.serialize()
        return {"deleted": True}
    if operation in {"rename", "duplicate"}:
        bd.calculation_setups[destination] = deepcopy(setup)
        if operation == "rename":
            del bd.calculation_setups[name]
        bd.calculation_setups.serialize()
        return details(destination)
    setup = deepcopy(setup)
    ensure_active_lists(setup)
    edit_rows(setup, operation, values)
    bd.calculation_setups[name] = setup
    bd.calculation_setups.serialize()
    return details(name)


def edit_rows(setup, operation, values):
    kind = values.get("kind")
    if kind not in {"inv", "ia"}:
        raise ValueError("Choose reference flows or impact categories.")
    items = setup[kind]
    flags = setup[INV_ACTIVE if kind == "inv" else IA_ACTIVE]
    if operation == "add-many":
        additions = dropped_rows(kind, values.get("selection"))
        items.extend(additions)
        flags.extend([True] * len(additions))
        return
    if operation in {"reorder", "remove-many"}:
        rows = values.get("rows")
        if not isinstance(rows, list) or not rows or any(type(row) is not int or not 0 <= row < len(items) for row in rows):
            raise ValueError("Choose valid rows in this calculation setup.")
        if operation == "reorder":
            before = values.get("beforeRow")
            if type(before) is not int or not 0 <= before <= len(items):
                raise ValueError("Choose a valid position in the calculation setup.")
            move_rows(items, flags, rows, before)
        else:
            for row in sorted(set(rows), reverse=True):
                del items[row]
                del flags[row]
        return
    index = values.get("row")
    if operation != "add" and (type(index) is not int or not 0 <= index < len(items)):
        raise ValueError("Choose a valid row in this calculation setup.")
    if operation in {"add", "edit"}:
        if kind == "inv":
            item = demand_from_rows(values.get("entries"))
        else:
            item = setup_category(values.get("category"))
        if operation == "add":
            items.append(item)
            flags.append(True)
        else:
            items[index] = item
    elif operation == "enable":
        flags[index] = values.get("active") is True
    elif operation == "remove":
        items.pop(index)
        flags.pop(index)
    elif operation == "move":
        destination = values.get("destinationRow")
        if type(destination) is not int or not 0 <= destination < len(items):
            raise ValueError("Choose a valid position in the calculation setup.")
        items.insert(destination, items.pop(index))
        flags.insert(destination, flags.pop(index))
    else:
        raise ValueError("Choose a setup action.")
