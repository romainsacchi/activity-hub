"""Browse and edit Impact Categories and their characterization factors."""

from hashlib import sha256
from math import isfinite
from pickle import dumps

import bw2data as bd
from bw2data.backends import sqlite3_lci_db
from bw2data.errors import UnknownObject

from activity_browser.bwutils.activity_metadata import column_search_pattern, read_primary_metadata, read_secondary_metadata
from activity_browser.bwutils.calculation_setup import active_flags
from activity_browser.bwutils.characterization_factors import (
    elementary_flow_activity_id,
    valid_characterization_factor_rows,
)
from activity_browser.bwutils.commontasks import is_node_biosphere
from activity_browser.bwutils.uncertainty import uncertainty_cell_summary

from .activity_actions import get_activity
from .flow_actions import finite, uncertainty_values


def name_path(value):
    if not isinstance(value, list) or not value or not all(isinstance(part, str) and part.strip() for part in value):
        raise ValueError("Enter one or more nonempty levels for the Impact Category name.")
    return tuple(part.strip() for part in value)


def existing(value):
    name = name_path(value)
    if name not in bd.methods:
        raise ValueError("Choose an Impact Category in the active Project.")
    return bd.Method(name)


def metadata(name):
    info = bd.methods[name]
    return {
        "name": name, "unit": info.get("unit") or "", "description": info.get("description") or "",
        "abbreviation": info.get("abbreviation") or "", "count": info.get("num_cfs", 0),
    }


def list_categories(search=""):
    terms = search.casefold().split()
    names = sorted(bd.methods, key=lambda keys: tuple(map(str.casefold, keys)))
    return {"categories": [metadata(name) for name in names if all(term in " ".join(name).casefold() for term in terms)]}


FACTOR_METADATA_COLUMNS = {"name", "database", "categories", "unit"}
FACTOR_COLUMNS = FACTOR_METADATA_COLUMNS | {"amount", "region", "uncertainty"}


def read_category(value, offset=0, sort=None, direction="asc", *, filters=None, group=""):
    method = existing(value)
    if offset < 0:
        raise ValueError("Choose a valid table offset.")
    if sort not in (None, *FACTOR_COLUMNS) or direction not in {"asc", "desc"}:
        raise ValueError("Choose a valid characterization factor sort order.")
    if group and group not in FACTOR_COLUMNS:
        raise ValueError("Choose a characterization factor column to group by.")
    if filters is None:
        filters = {}
    if not isinstance(filters, dict) or any(field not in FACTOR_COLUMNS or not isinstance(term, str)
                                            for field, term in filters.items()):
        raise ValueError("Choose a characterization factor column and a text filter.")
    patterns = {field: column_search_pattern(field, term) for field, term in filters.items() if term}
    rows = method.load()
    ordered = range(len(rows))
    metadata_fields = FACTOR_METADATA_COLUMNS.intersection({sort, group, *patterns})
    ids, labels = {}, {}
    if metadata_fields:
        ids, labels = factor_labels(rows, ordered, secondary_fields=sorted(metadata_fields & {"categories", "unit"}))

    def cell(index, field):
        row = rows[index]
        if field == "amount":
            return factor_amount(row[1])
        if field == "region":
            return str(factor_region(row) or "Site generic")
        if field == "uncertainty":
            return uncertainty_cell_summary(row[1]) if isinstance(row[1], dict) else ""
        return labels.get(ids[index], {}).get(field)

    def display_value(index, field):
        value = cell(index, field)
        if field == "name" and not value:
            return "Missing elementary flow"
        return "" if value is None else value

    if patterns:
        ordered = [index for index in ordered if all(pattern.search(str(display_value(index, field)))
                                                      for field, pattern in patterns.items())]
    if sort:
        ordered = order_factors(ordered, lambda index: cell(index, sort), direction)
    if group:
        groups = {}
        for index in ordered:
            groups.setdefault(display_value(index, group), []).append(index)
        ordered = [index for label in order_factors(groups, lambda label: label, "asc") for index in groups[label]]

    matched = len(ordered)
    if offset >= matched:
        offset = max(0, matched - 1) // 100 * 100
    visible = ordered[offset:offset + 100]
    page_ids, page_labels = factor_labels(rows, visible, secondary_fields=["categories", "unit"])
    page = []
    for index in visible:
        row = rows[index]
        identifier = page_ids[index]
        label = page_labels.get(identifier, {})
        factor = row[1]
        uncertain = factor if isinstance(factor, dict) else {}
        page.append({
            "row": index, "flow": str(identifier) if label else None,
            "flowName": label.get("name") or "Missing elementary flow", "database": label.get("database") or "",
            "categories": label.get("categories") or "", "unit": label.get("unit") or "",
            "amount": factor_amount(factor), "region": factor_region(row),
            "uncertainty": {key: amount for key, amount in uncertain.items()
                            if key != "amount" and isinstance(amount, (int, float)) and isfinite(amount)},
            "uncertaintySummary": uncertainty_cell_summary(uncertain) if uncertain else "",
        })
    return {**metadata(method.name), "factors": page, "count": len(rows), "matchedCount": matched,
            "offset": offset, "version": factor_version(rows)}


def factor_labels(rows, indexes, secondary_fields):
    ids = {}
    for index in indexes:
        key = rows[index][0]
        # Integer keys can be validated together by the metadata read.
        try:
            ids[index] = key if isinstance(key, int) else elementary_flow_activity_id(key)
        except UnknownObject:
            ids[index] = None
    primary = read_primary_metadata(ids=sorted({identifier for identifier in ids.values() if identifier is not None}))
    labels = primary[["id", "name", "database"]]
    if secondary_fields:
        details = read_secondary_metadata(sqlite3_lci_db._filepath, None, secondary_fields, keys=list(primary.index))
        if "categories" in secondary_fields:
            details["categories"] = details["categories"].map(
                lambda values: " › ".join(values) if isinstance(values, (tuple, list)) else values
            )
        labels = labels.join(details)
    labels = labels.set_index("id").astype(object)
    return ids, labels.where(labels.notna(), None).to_dict("index")


def factor_amount(factor):
    return factor["amount"] if isinstance(factor, dict) else factor


def factor_region(row):
    return row[2] if len(row) == 3 else None


def order_factors(indexes, value, direction):
    present, missing = [], []
    for index in indexes:
        item = value(index)
        if isinstance(item, str):
            item = item.casefold()
        if item is None or item == "" or (isinstance(item, float) and not isfinite(item)):
            missing.append(index)
        else:
            present.append((item, index))
    present.sort(key=lambda entry: entry[0], reverse=direction == "desc")
    return [index for _, index in present] + missing


def factor_version(rows):
    return sha256(dumps(rows)).hexdigest()


def edit_metadata(values):
    result = {}
    for key in ("unit", "description"):
        if key in values:
            value = values[key]
            if not isinstance(value, str) or (key == "unit" and not value.strip()):
                raise ValueError(f"Enter a valid {key}.")
            result[key] = value.strip()
    return result


def manage(values):
    operation = values.get("operation")
    if operation in {"delete", "delete-many"}:
        names = [values.get("name")] if operation == "delete" else values.get("names")
        count = delete_categories(names, values.get("confirmed"))
        return {"deleted": True if operation == "delete" else count}
    if operation == "create":
        name = name_path(values.get("name"))
        if name in bd.methods:
            raise ValueError("This Impact Category already exists.")
        fields = edit_metadata(values)
        if "unit" not in fields:
            raise ValueError("Enter the Impact Category unit.")
        method = bd.Method(name)
        method.register(**fields)
        try:
            method.write([])
        except Exception:
            method.deregister()
            raise
        return metadata(name)
    method = existing(values.get("name"))
    if operation == "edit":
        bd.methods[method.name].update(edit_metadata(values))
        bd.methods.flush()
    elif operation in {"rename", "duplicate"}:
        new_name = name_path(values.get("destination"))
        if operation == "rename" and new_name == method.name:
            return metadata(method.name)
        if new_name in bd.methods:
            raise ValueError("The destination Impact Category already exists.")
        try:
            method.copy(new_name).process()
        except Exception:
            if new_name in bd.methods:
                bd.Method(new_name).deregister()
            raise
        if operation == "rename":
            update_calculation_setups({method.name}, new_name)
            method.deregister()
        return metadata(new_name)
    elif operation in {"add-factor", "edit-factor", "delete-factor"}:
        manage_factor(method, operation, values)
    elif operation in {"add-factors", "delete-factors", "set-factor-uncertainty"}:
        return manage_factor_batch(method, operation, values)
    else:
        raise ValueError("Choose an Impact Category action.")
    return metadata(method.name)


def delete_categories(names, confirmed):
    if confirmed is not True:
        raise ValueError("Confirm deletion of the selected Impact Categories.")
    if not isinstance(names, list) or not names:
        raise ValueError("Select one or more Impact Categories to remove.")
    methods = {method.name: method for method in map(existing, names)}
    registered = {name: method.metadata for name, method in methods.items()}
    try:
        for method in methods.values():
            method.deregister()
        update_calculation_setups(set(methods))
    except Exception:
        # Deregistration keeps the factor data files, so restoring metadata restores each method.
        for name, method in methods.items():
            if name not in bd.methods:
                method.register(**registered[name])
        raise
    return len(methods)


def manage_factor_batch(method, operation, values):
    rows = list(method.load())
    if values.get("version") != factor_version(rows):
        raise ValueError("These characterization factors changed. Reopen the Impact Category.")
    if operation != "add-factors":
        selected = values.get("rows")
        if not isinstance(selected, list) or not selected or any(type(index) is not int or not 0 <= index < len(rows) for index in selected):
            raise ValueError("Select existing characterization factors.")
        indices = set(selected)
        if operation == "delete-factors":
            if values.get("confirmed") is not True:
                raise ValueError("Confirm deletion of the selected characterization factors.")
            remaining = [row for index, row in enumerate(rows) if index not in indices]
            method.write(remaining)
            return {"deleted": len(indices), "count": len(remaining)}
        uncertainty, _, _, _ = uncertainty_values(values.get("uncertainty"))
        for index in indices:
            key, factor, *region = rows[index]
            rows[index] = (key, factor_with_uncertainty(factor_amount(factor), uncertainty), *region)
        method.write(rows)
        return {"updated": len(indices), "count": len(rows)}

    identifiers = values.get("flows")
    if not isinstance(identifiers, list) or not identifiers or any(not isinstance(item, str) for item in identifiers):
        raise ValueError("Drop one or more elementary flows to characterize.")
    valid_rows, generic, orphaned = valid_characterization_factor_rows(rows)
    generic.update(row[0] for row in valid_rows if len(row) == 3 and row[2] is None)
    added = duplicates = unavailable = 0
    for identifier in dict.fromkeys(identifiers):
        try:
            activity = get_activity(identifier)
        except ValueError:
            unavailable += 1
            continue
        if not is_node_biosphere(activity):
            unavailable += 1
        elif activity.id in generic:
            duplicates += 1
        else:
            generic.add(activity.id)
            valid_rows.append((activity.id, 0.0))
            added += 1
    if added:
        method.write(valid_rows)
    return {"added": added, "duplicates": duplicates, "unavailable": unavailable,
            "orphansRemoved": orphaned if added else 0, "count": len(valid_rows) if added else len(rows)}


def update_calculation_setups(names, replacement=None):
    originals = []
    for setup in bd.calculation_setups.values():
        categories = setup.get("ia", [])
        flags = active_flags(setup, "ia")
        matched = {index for index, key in enumerate(categories)
                   if (isinstance(key, str) and (key,) in names)
                   or (isinstance(key, (list, tuple)) and tuple(key) in names)}
        if not matched:
            continue
        originals.append((setup, setup.copy()))
        if replacement is None:
            setup["ia"] = [category for index, category in enumerate(categories) if index not in matched]
            setup["ia_active"] = [flag for index, flag in enumerate(flags) if index not in matched]
        else:
            setup["ia"] = [replacement if index in matched else category for index, category in enumerate(categories)]
            setup["ia_active"] = flags
    if originals:
        try:
            bd.calculation_setups.serialize()
        except Exception:
            for setup, original in originals:
                setup.clear()
                setup.update(original)
            raise


def factor_with_uncertainty(amount, uncertainty):
    return {**uncertainty, "amount": amount} if uncertainty["uncertainty type"] else amount


def manage_factor(method, operation, values):
    rows = list(method.load())
    if "version" in values and values["version"] != factor_version(rows):
        raise ValueError("These characterization factors changed. Reopen the Impact Category.")
    if operation == "add-factor":
        activity = get_activity(values.get("flow"))
        if not is_node_biosphere(activity):
            raise ValueError("Choose an elementary flow to characterize.")
        region = values.get("region") or None
        identifier = activity.id
        for row in rows:
            try:
                existing_flow = elementary_flow_activity_id(row[0])
            except UnknownObject:
                continue
            if existing_flow == identifier and (row[2] if len(row) == 3 else None) == region:
                raise ValueError("This elementary flow already has a characterization factor for the selected region.")
        amount = finite(values.get("amount"), "the characterization factor")
        rows.append((identifier, amount, region) if region else (identifier, amount))
    else:
        index = values.get("row")
        if type(index) is not int or not 0 <= index < len(rows):
            raise ValueError("Reopen the Impact Category before editing this factor.")
        row = rows[index]
        try:
            identifier = str(elementary_flow_activity_id(row[0]))
        except UnknownObject:
            identifier = None
        if identifier != values.get("flow") or (row[2] if len(row) == 3 else None) != values.get("region"):
            raise ValueError("This characterization factor changed. Reopen the Impact Category.")
        if operation == "delete-factor":
            if values.get("confirmed") is not True:
                raise ValueError("Confirm deletion of the characterization factor.")
            rows.pop(index)
        else:
            amount = finite(values.get("amount"), "the characterization factor")
            if "uncertainty" in values:
                uncertainty, _, _, _ = uncertainty_values(values["uncertainty"])
                amount = factor_with_uncertainty(amount, uncertainty)
            elif isinstance(row[1], dict):
                amount = {**row[1], "amount": amount}
            rows[index] = (row[0], amount, *row[2:])
    method.write(rows)
