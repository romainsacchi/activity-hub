"""Manage exchanges, uncertainty and allocation with standard Brightway proxies."""

from math import isfinite

import bw2data as bd
from bw2data.backends import sqlite3_lci_db
from stats_arrays import DiscreteUniform, LognormalUncertainty, uncertainty_choices

from activity_browser.bwutils.commontasks import biosphere_node_types, exchanges_to_sdf, get_exchange_type, is_node_biosphere
from activity_browser.bwutils.pedigree import (
    BASIC_UNCERTAINTY_KEY,
    SCORE_KEYS,
    PedigreeMatrix,
    recipe_for_storage,
    recipe_is_usable,
)
from activity_browser.bwutils.uncertainty import (
    EMPTY_UNCERTAINTY,
    standard_uncertainty_fields,
    uncertainty_field_name,
    validate_uncertainty_dict,
)
from activity_browser.bwutils.uncertainty_preview import preview_density

from .activity_actions import get_activity, require_writable


def finite(value, label):
    if type(value) not in (int, float) or not isfinite(value):
        raise ValueError(f"Enter a finite number for {label}.")
    return value


def uncertainty_options():
    return {"distributions": [{"id": dist.id, "name": dist.description, "fields": [
        {"key": field, "label": uncertainty_field_name(dist.id, field)}
        for field in standard_uncertainty_fields(dist.id)
    ]} for dist in uncertainty_choices], "pedigreeFields": [*SCORE_KEYS, BASIC_UNCERTAINTY_KEY]}


def uncertainty_values(info, recipe=None, stored=None):
    if not isinstance(info, dict):
        raise TypeError("Choose a distribution and supply its parameters.")
    identifier = info.get("uncertainty type", 0)
    if type(identifier) is not int or identifier not in {dist.id for dist in uncertainty_choices}:
        raise ValueError("Choose a supported uncertainty distribution.")
    values = dict(EMPTY_UNCERTAINTY)
    values["uncertainty type"] = identifier
    for field in standard_uncertainty_fields(identifier):
        if info.get(field) is not None:
            values[field] = finite(info[field], field)
    values["negative"] = info.get("negative") is True
    if recipe is not None:
        if not isinstance(recipe, dict) or any(type(recipe.get(key)) is not int for key in SCORE_KEYS) or not recipe_is_usable(recipe):
            raise ValueError("Give each pedigree factor a score from 1 to 5.")
        basic = finite(recipe.get(BASIC_UNCERTAINTY_KEY), "basic uncertainty")
        if basic <= 0:
            raise ValueError("Basic uncertainty must be greater than zero.")
        stored = recipe_for_storage(recipe, stored)
        if identifier == LognormalUncertainty.id:
            values["scale"] = PedigreeMatrix.from_dict(stored).calculate(basic)
    dist = uncertainty_choices[identifier]
    array, error = validate_uncertainty_dict(values, dist)
    if error:
        raise ValueError(error)
    return values, stored, dist, array


def preview(values):
    info, _, dist, array = uncertainty_values(values.get("uncertainty", {}), values.get("pedigree"))
    if dist is DiscreteUniform and isfinite(info["minimum"]) and info["maximum"] - info["minimum"] > 10_000:
        raise ValueError("The integer range is too wide for the distribution preview.")
    curve = preview_density(dist, array, n_points=160)
    if curve is None:
        return {"points": [], "kind": "line"}
    return {"points": [[float(x), float(y)] for x, y in zip(curve.x, curve.y) if isfinite(x) and isfinite(y)], "kind": curve.kind}


def find_flow(activity, identifier):
    edge = next((flow for flow in activity.exchanges() if str(flow.id) == identifier), None)
    if edge is None:
        raise ValueError("Choose a flow that belongs to this Activity.")
    return edge


def selected_flows(activity, identifiers):
    if not isinstance(identifiers, list) or not identifiers or any(type(item) is not str for item in identifiers):
        raise ValueError("Select one or more flows on this Activity.")
    edges = {str(edge.id): edge for edge in activity.exchanges()}
    if any(identifier not in edges for identifier in identifiers):
        raise ValueError("Choose flows that belong to this Activity.")
    return [edges[identifier] for identifier in dict.fromkeys(identifiers)]


def flow_direction(kind, amount, provider_type):
    """Classify the physical flow in the desktop Input or Output table."""
    positive_output = (
        kind in bd.labels.technosphere_positive_edge_types
        if kind not in bd.labels.biosphere_edge_types else provider_type == "emission"
    )
    return "output" if positive_output == ((amount or 0) >= 0) else "input"


def provider_drag_kind(key, node_type):
    if node_type in {"product", "waste"}:
        return node_type
    if node_type in biosphere_node_types():
        return "emission" if node_type == "emission" else "resource"
    if node_type in {"process", "processwithreferenceproduct"}:
        return {"technosphere": "product", "-substitution": "waste"}.get(get_exchange_type(key))
    return None


def drop_providers(activity, identifiers, direction=None):
    if not isinstance(identifiers, list) or not identifiers or any(
        not isinstance(identifier, str) or not identifier.isdecimal() for identifier in identifiers
    ):
        raise ValueError("Choose providers from this Project.")

    exchanges = []
    directions = set()
    for identifier in dict.fromkeys(identifiers):
        provider = get_activity(identifier)
        kind = get_exchange_type(provider.key, output=direction == "output")
        if kind is None:
            raise ValueError("Drag a product, waste, or elementary flow. Choose a product from the provider process.")
        amount = -1 if kind.startswith("-") else 1
        kind = kind.removeprefix("-")
        directions.add(flow_direction(kind, amount, provider.get("type")))
        exchanges.append((provider.key, kind, amount))

    opposite = {"input": "output", "output": "input"}.get(direction)
    # A mixed drop can add exchanges to both tables, as in the desktop view.
    if opposite and directions == {opposite}:
        raise ValueError(f"Drop the selected elementary flows on the {opposite.capitalize()} table.")

    with sqlite3_lci_db.atomic():
        for provider, kind, amount in exchanges:
            activity.new_exchange(input=provider, type=kind, amount=amount).save()
    result = {"created": len(exchanges)}
    if opposite in directions:
        result["bothTables"] = True
    return result


def matching_providers(edge, field):
    from activity_browser.bwutils.activity_metadata import read_primary_metadata, read_secondary_metadata

    fields = ("name", "product", "location", "database", "categories", "type")
    if field not in fields[:-1]:
        raise ValueError("Choose a provider field to change.")
    source = edge.input
    original = read_primary_metadata(ids=[source.id]).iloc[0].fillna("")
    matches = read_primary_metadata(database=None if field == "database" else source.key[0])
    for column in ("name", "product", "location", "type"):
        if column != field:
            matches = matches[matches[column].fillna("").eq(original[column])]
    matches = matches[matches["id"] != source.id]
    if not matches.empty:
        categories = read_secondary_metadata(sqlite3_lci_db._filepath, None, ["categories"], keys=matches["key"].tolist())
        matches = matches.join(categories)
        if field != "categories":
            def category_key(value):
                if isinstance(value, (list, tuple)):
                    return tuple(value)
                return (value,) if isinstance(value, str) and value else ()

            source_categories = category_key(source.get("categories"))
            matches = matches[matches["categories"].map(lambda value: category_key(value) == source_categories)]
    else:
        matches["categories"] = None
    matches = matches.reset_index(drop=True).sort_values(
        ["name", "product", "location", "database", "id"], na_position="last",
    )
    matches["id"] = matches["id"].astype(str)
    return matches


def manage_flow(values):
    from bw_functional import MFExchange, Product

    activity = get_activity(values.get("activity"))
    operation = values.get("operation")
    if "flows" in values and operation not in {"copy-sdf", "delete"}:
        raise ValueError("Choose an action for the selected flows.")
    edge = find_flow(activity, values.get("flow")) if values.get("flow") else None
    edges = selected_flows(activity, values["flows"]) if "flows" in values else [edge] if edge is not None else []
    if operation == "copy-sdf":
        if edges:
            data = []
            for item in edges:
                data.extend(item.virtual_edges if isinstance(item, MFExchange) else [item.as_dict()])
        elif isinstance(activity, Product):
            data = activity.virtual_edges
        else:
            data = [item.as_dict() for item in activity.exchanges()]
        return {"text": exchanges_to_sdf(data).to_csv(sep="\t", index=False)}
    require_writable(activity.key[0])
    if is_node_biosphere(activity) or isinstance(activity, Product):
        raise ValueError("Edit the flows on the producing process.")
    if operation == "drop":
        direction = values.get("direction")
        if direction not in ("input", "output"):
            raise ValueError("Drop providers on the Input or Output table.")
        return drop_providers(activity, values.get("providers"), direction)
    if operation == "create":
        provider, kind, amount = provider_flow(values, activity, finite(values.get("amount"), "the flow amount"))
        edge = activity.new_exchange(input=provider.key, type=kind, amount=amount)
    elif operation == "delete":
        if not edges:
            raise ValueError("Choose a flow to edit.")
        if values.get("confirmed") is not True:
            raise ValueError("Confirm deletion of the selected flows.")
        if any(item["type"] == "production" and item.input.get("processor") == activity.key for item in edges):
            raise ValueError("Delete the product or waste to remove its functional flow.")
        with sqlite3_lci_db.atomic():
            for item in edges:
                item.delete()
        return {"deleted": True}
    elif edge is None:
        raise ValueError("Choose a flow to edit.")
    elif operation == "comment":
        comment = values.get("comment")
        if not isinstance(comment, str):
            raise ValueError("Enter text for the flow comment.")
        if values.get("previous") != (edge.get("comment") or ""):
            raise ValueError("The flow comment changed in another view. Reopen its current value.")
        edge["comment"] = comment
    elif operation in {"relink", "relink-candidates"}:
        if edge["type"] == "production" and edge.input.get("processor") == activity.key:
            raise ValueError("Use the producing process to manage this functional flow.")
        match_field = values.get("matchField")
        if operation == "relink-candidates" or match_field:
            if edge["type"] == "production":
                raise ValueError("Edit production on the process or its reference product.")
            if str(edge.input.id) != values.get("previousProvider"):
                raise ValueError("The flow provider changed in another view. Reopen the flow.")
            candidates = matching_providers(edge, match_field)
            if operation == "relink-candidates":
                page = candidates[["id", "name", "product", "location", "database", "type", "categories"]]
                page = page.astype(object).where(page.notna(), None)
                return {"activities": page.to_dict("records"), "total": len(page)}
            if values.get("provider") not in set(candidates["id"]):
                raise ValueError("Choose a matching provider for this flow.")
            values = {**values, "type": edge["type"]}
        provider, kind, amount = provider_flow(values, activity, edge["amount"])
        if amount != edge["amount"] and edge.get("formula"):
            raise ValueError("Clear the flow formula before changing the sign of its amount.")
        edge["input"], edge["type"], edge["amount"] = provider.key, kind, amount
    elif operation == "uncertainty":
        info, recipe, _, _ = uncertainty_values(values.get("uncertainty", {}), values.get("pedigree"), edge.get("pedigree"))
        for field, value in info.items():
            edge[field] = value
        if values.get("clearPedigree") is True or values.get("uncertainty", {}).get("uncertainty type", 0) == 0:
            if "pedigree" in edge:
                del edge["pedigree"]
        elif recipe is not None:
            edge["pedigree"] = recipe
    else:
        raise ValueError("Choose a flow action.")
    edge.save()
    return {"id": str(edge.id)}


def provider_flow(values, activity, amount):
    from bw_functional import Process, Product

    kind = values.get("type")
    provider = get_activity(values.get("provider"))
    if kind in {"input-link", "output-link"}:
        exchange_type = get_exchange_type(provider.key, output=kind == "output-link")
        if exchange_type not in {"technosphere", "substitution", "-technosphere", "-substitution"}:
            raise ValueError("Choose a product or waste for an input or output link.")
        amount = -abs(amount) if exchange_type.startswith("-") else abs(amount)
        kind = exchange_type.removeprefix("-")
    if kind not in {"technosphere", "biosphere", "production", "substitution", "generic consumption", "generic production"}:
        raise ValueError("Choose a supported flow type.")
    if (kind == "biosphere") != is_node_biosphere(provider):
        raise ValueError("Use an elementary flow provider for a biosphere exchange.")
    if kind != "biosphere" and isinstance(provider, Process):
        raise ValueError("Choose a product or waste from the provider process.")
    if isinstance(activity, Process) and kind == "production" and isinstance(provider, Product) and provider.get("processor") != activity.key:
        raise ValueError("Use substitution for a product supplied by another process.")
    return provider, kind, amount


def manage_allocation(values):
    from bw_functional import Process, allocation_strategies

    process = get_activity(values.get("activity"))
    if not isinstance(process, Process) or is_node_biosphere(process):
        raise ValueError("Choose a functional process with products or wastes.")
    require_writable(process.key[0])
    products = process.products()
    properties = process.available_properties()
    operation = values.get("operation")
    name = values.get("name")
    basis = process.get("allocation") or bd.databases[process.key[0]].get("default_allocation", "equal")
    with sqlite3_lci_db.atomic():
        if operation == "basis":
            if name not in set(allocation_strategies) | properties:
                raise ValueError("Choose a supported allocation basis.")
            basis = name
        elif operation in {"property", "remove"}:
            old = values.get("previous") or name
            if not isinstance(name, str) or not name.strip() or name in allocation_strategies:
                raise ValueError("Enter a unique product property name.")
            if name in properties and name != old:
                raise ValueError(f"Property {name!r} already exists.")
            if operation == "remove" and name not in properties:
                raise ValueError("Choose an existing property to remove.")
            unit = values.get("unit", "")
            if operation == "property" and (not isinstance(unit, str) or not unit.strip()):
                raise ValueError("Enter the product property's unit.")
            amounts = values.get("amounts", {})
            for product in products:
                fields = dict(product.get("properties") or {})
                previous = fields.pop(old, {})
                if operation == "property":
                    amount = finite(amounts.get(str(product.id), previous.get("amount", 1.0)), "the property amount")
                    fields[name] = {"unit": unit, "normalize": values.get("normalize") is True, "amount": amount}
                product["properties"] = fields
                product.save()
            if basis == old:
                basis = name if operation == "property" else bd.databases[process.key[0]].get("default_allocation", "equal")
        elif operation in {"manual", "substitution"}:
            product = next((item for item in products if str(item.id) == values.get("product")), None)
            if product is None:
                raise ValueError("Choose a product on this process.")
            if operation == "manual" and basis != "manual":
                raise ValueError("Choose manual allocation to edit the allocation factor.")
            product["allocation_factor" if operation == "manual" else "substitution_factor"] = finite(values.get("amount"), "the factor")
            product.save()
        else:
            raise ValueError("Choose an allocation action.")
        process["allocation"] = basis
        process.save()
        process.allocate(basis)
    return {"updated": True}
