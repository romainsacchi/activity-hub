"""Edit Brightway Activities through the browser service."""

from ast import literal_eval
from copy import deepcopy
from hashlib import sha256
from logging import getLogger
from math import isfinite
from pickle import dumps
from uuid import uuid4

import bw2data as bd
from bw2data.backends import ActivityDataset, ExchangeDataset, sqlite3_lci_db
from bw2data.backends.proxies import Activity
from bw2data.errors import UnknownObject, ValidityError
from bw2data.parameters import ActivityParameter, Group, GroupDependency, ParameterizedExchange, parameters
from peewee import Tuple, chunked, fn

from activity_browser.bwutils.activity_metadata import column_search_pattern, read_primary_metadata
from activity_browser.bwutils.calculation_setup import INV_ACTIVE, active_flags
from activity_browser.bwutils.characterization_factors import (
    characterization_factor_deletions,
    impact_methods_with_flows,
)
from activity_browser.bwutils.commontasks import (
    database_is_legacy,
    database_is_locked,
    exchange_product_name,
    generate_copy_code,
    is_node_biosphere,
)
from activity_browser.bwutils.elementary_flows import (
    create_elementary_flow,
    delete_biosphere_exchanges_for_flow,
    update_elementary_flow,
)


def get_activity(identifier):
    try:
        return bd.get_node(id=int(identifier))
    except (TypeError, ValueError, UnknownObject) as error:
        raise ValueError("This Activity no longer exists in the active Project.") from error


def selected_activities(identifiers):
    if not isinstance(identifiers, list) or not identifiers or any(not isinstance(item, str) for item in identifiers):
        raise ValueError("Select one or more Activities from the active Project.")
    return [get_activity(item) for item in dict.fromkeys(identifiers)]


def producing_process(node):
    from bw_functional import Product

    processor = node.get("processor")
    return bd.get_activity(tuple(processor)) if isinstance(node, Product) and processor else node


def activity_links(nodes):
    return [[str(node.id), node.get("name") or node.get("reference product") or str(node.id)] for node in nodes]


def activity_selection(values):
    from bw_functional import Process, Product

    from activity_browser.bwutils.commontasks import exchanges_to_sdf, nodes_to_excel

    nodes = selected_activities(values.get("activities"))

    match values.get("operation"):
        case "open-selected":
            destinations = {target.id: target for target in map(producing_process, nodes)}
            return {"activities": activity_links(destinations.values())}
        case "copy-inventory":
            keys = dict.fromkeys(key for node in nodes for key in (node.key, producing_process(node).key))
            return {"html": nodes_to_excel(list(keys))}
        case "copy-selected-sdf":
            sources = {}
            for node in nodes:
                if is_node_biosphere(node):
                    continue
                if isinstance(node, Process):
                    for product in node.products():
                        sources[product.key] = product
                else:
                    sources[node.key] = node
            exchanges = [exchange for node in sources.values() for exchange in (
                node.virtual_edges if isinstance(node, Product) else [edge.as_dict() for edge in node.exchanges()]
            )]
            if not exchanges:
                raise ValueError("The selected Activities have no exchanges to copy.")
            return {"text": exchanges_to_sdf(exchanges).to_csv(sep="\t", index=False)}
        case _:
            raise ValueError("Choose an action for the selected Activities.")


def copy_selected_processes(values, *, review=False):
    nodes = selected_activities(values.get("activities"))
    processes = {process.key: process for process in map(producing_process, nodes)}
    if any(process.get("type") not in {"process", "processwithreferenceproduct", "multifunctional", "nonfunctional"}
           for process in processes.values()):
        raise ValueError("Choose processes or their products and wastes to copy.")
    sources = {key[0] for key in processes}
    if len(sources) != 1:
        raise ValueError("Choose processes from one source database.")
    if review:
        return {"source": next(iter(sources)), "activities": activity_links(processes.values())}

    destination = values.get("destination")
    require_writable(destination)
    with sqlite3_lci_db.atomic():
        copies = [item for process in processes.values() for item in copy_activity_nodes(process, destination)]
    return {"activities": activity_links(copies)}


def require_writable(name):
    if not isinstance(name, str) or name not in bd.databases:
        raise ValueError("Choose a database in the active Project.")
    if database_is_locked(name):
        raise ValueError(f"Database {name!r} is read-only.")


def metadata(values, node=None):
    edited = {}
    for field in ("name", "unit", "location", "comment", "reference product"):
        if field in values:
            value = values[field]
            if not isinstance(value, str) or (field in {"name", "unit"} and not value.strip()):
                raise ValueError(f"Enter a valid {field}.")
            edited[field] = value.strip()
    if "classifications" in values:
        classifications = values["classifications"]
        if not isinstance(classifications, list) or any(
            not isinstance(item, list) or len(item) != 2 or not all(isinstance(part, str) and part.strip() for part in item)
            for item in classifications
        ):
            raise ValueError("Give each classification a system and a value.")
        edited["classifications"] = [tuple(item) for item in classifications]
    if node is None and "name" not in edited:
        raise ValueError("Enter a name.")
    return edited


def elementary_metadata(values, node=None):
    old = node or {}
    edited = metadata(values, node)
    categories = values.get("categories", old.get("categories", ()))
    if not isinstance(categories, (list, tuple)) or not all(isinstance(item, str) and item.strip() for item in categories):
        raise ValueError("Enter valid elementary flow categories.")
    return {
        "name": edited.get("name", old.get("name")),
        "unit": edited.get("unit", old.get("unit", "kilogram")),
        "flow_type": values.get("type", old.get("type", "emission")),
        "categories": tuple(categories),
    }


def create_activity(values):
    name = values.get("database")
    require_writable(name)
    kind = values.get("type")
    if kind in {"emission", "natural resource"}:
        return create_elementary_flow(name, **elementary_metadata(values))
    fields = metadata(values)
    if kind in {"product", "waste"}:
        import bw_functional as bf

        processor = get_activity(values.get("processor"))
        if not isinstance(processor, bf.Process) or processor.key[0] != name or is_node_biosphere(processor):
            raise ValueError("Choose a functional process in this database.")
        product = processor.new_product(code=uuid4().hex, type=kind, product=fields.pop("name"), **fields)
        product.save()
        return product
    if kind != "process":
        raise ValueError("Choose a process, product, waste or elementary flow type.")
    product = fields.pop("reference product", "") or fields["name"]
    unit = fields.pop("unit", "kilogram")
    legacy = database_is_legacy(name)
    if legacy:
        fields.update({"type": "processwithreferenceproduct", "reference product": product, "unit": unit})
    else:
        fields["type"] = "process"
    with sqlite3_lci_db.atomic():
        process = bd.Database(name).new_activity(code=uuid4().hex, **fields)
        process.save()
        if legacy:
            process.new_exchange(input=process.key, type="production", amount=1.0).save()
        else:
            process.new_product(code=uuid4().hex, product=product, unit=unit, location=fields.get("location", "")).save()
    return process


def edit_activity(node, values):
    if is_node_biosphere(node):
        return update_elementary_flow(node, **elementary_metadata(values, node))
    fields = metadata(values, node)
    if node.get("type") in {"product", "waste"}:
        fields.pop("name", None)
        if "reference product" in fields:
            fields["product"] = fields["reference product"]
    for field, value in fields.items():
        node[field] = value
    node.save()
    return node


IDENTITY_FIELDS = {"id", "database", "code", "type", "processor", "exchanges"}


def read_only_data_fields(node):
    from bw_functional.node_classes import INHERITED_FIELDS, Product

    return IDENTITY_FIELDS.union(INHERITED_FIELDS) if isinstance(node, Product) else IDENTITY_FIELDS


def activity_data(identifier, filters=None):
    from bw_functional import Process

    columns = {"field", "value", "activity", "database", "id"}
    if filters is None:
        filters = {}
    if not isinstance(filters, dict) or any(field not in columns or not isinstance(term, str)
                                            for field, term in filters.items()):
        raise ValueError("Choose an Activity Data column and a text filter.")
    patterns = {field: column_search_pattern(field, term) for field, term in filters.items() if term}
    node = get_activity(identifier)
    products = node.products() if isinstance(node, Process) and not is_node_biosphere(node) else []
    result = []
    for item in (node, *products):
        name = item.get("reference product") or item.get("name", "")
        label = item.get("name") or name
        if item.get("type") in {"product", "waste"}:
            label = item.get("reference product") or item.get("product") or label
        identity = {"id": str(item.id), "database": item.key[0], "activity": label}
        if any(not patterns[field].search(value) for field, value in identity.items() if field in patterns):
            continue
        read_only = database_is_locked(item.key[0])
        protected = read_only_data_fields(item)
        fields = []
        for field, value in sorted(item.as_dict().items(), key=lambda entry: str(entry[0])):
            text = {"field": str(field), "value": repr(value)}
            if any(not patterns[column].search(content) for column, content in text.items() if column in patterns):
                continue
            fields.append({"name": text["field"], "value": text["value"],
                           "editable": not read_only and isinstance(field, str) and field not in protected})
        if fields or not patterns:
            result.append({"id": identity["id"], "database": identity["database"], "label": label, "name": name,
                           "fields": fields})
    return {"nodes": result}


def edit_activity_data(node, values):
    field = values.get("field")
    if not isinstance(field, str) or field in read_only_data_fields(node) or field not in node.as_dict():
        raise ValueError("Choose an editable Activity data field.")
    if values.get("previous") != repr(node[field]):
        raise ValueError("This data field changed in another view. Reopen Activity Data and try again.")
    try:
        value = literal_eval(values.get("value"))
    except (ValueError, SyntaxError, TypeError, RecursionError) as error:
        raise ValueError("Enter a literal value such as a quoted string, number, list or dictionary.") from error

    try:
        with sqlite3_lci_db.atomic():
            if field in {"name", "unit", "location", "reference product", "product"} or (
                field == "categories" and is_node_biosphere(node)
            ):
                edit_activity(node, {"reference product" if field == "product" else field: value})
            else:
                node[field] = value
                node.save()
    except ValidityError as error:
        raise ValueError(str(error)) from error


def copy_activity(node, destination):
    return copy_activity_nodes(node, destination)[0]


def copy_activity_nodes(node, destination):
    from bw_functional import Process, Product
    from bw_functional.convert import SQLiteToFunctionalSQLite

    require_writable(destination)
    legacy = database_is_legacy(node.key[0])
    target_legacy = database_is_legacy(destination)
    code = generate_copy_code(node.key) if destination == node.key[0] else uuid4().hex
    if is_node_biosphere(node):
        return [node.copy(code, database=destination)]
    if isinstance(node, Product) and not target_legacy:
        raise ValueError("Duplicate the producing process to copy this product or waste.")
    if legacy == target_legacy:
        return [node.copy(code, database=destination)]
    if target_legacy:
        products = node.products() if isinstance(node, Process) else [node]
        if not products:
            raise ValueError("Create a product before copying this process to SQLite.")
        models = {}
        for index, product in enumerate(products):
            fields = dict(product.as_dict())
            converted_code = code if index == 0 else uuid4().hex
            key = (destination, converted_code)
            fields.update(database=destination, code=converted_code, type="processwithreferenceproduct")
            fields["reference product"] = exchange_product_name(product)
            fields.pop("processor", None)
            fields["exchanges"] = [dict(edge, output=key, input=key if edge["type"] == "production" else edge["input"])
                                   for edge in product.virtual_edges]
            models[key] = fields
    else:
        key = (destination, code)
        fields = dict(node.as_dict())
        fields.update(database=destination, code=code)
        fields["exchanges"] = [dict(edge.as_dict(), output=key) for edge in node.exchanges()]
        models = SQLiteToFunctionalSQLite.convert_process(key, fields, False)
    with sqlite3_lci_db.atomic():
        for fields in models.values():
            fields.pop("id", None)
            fields.pop("key", None)
            Activity(**{key: value for key, value in fields.items() if key != "exchanges"}).save()
        for fields in models.values():
            for exchange in fields.get("exchanges", []):
                exchange.pop("id", None)
                bd.Edge(**exchange).save()
    if target_legacy:
        return [bd.get_node(key=key) for key in models]
    copied = bd.get_node(database=destination, code=code)
    if isinstance(copied, Process):
        copied.allocate(copied.get("allocation") or bd.databases[destination].get("default_allocation", "equal"))
    return [copied]


def delete_impact(node):
    from bw_functional import Process

    if is_node_biosphere(node):
        return {"methods": len(impact_methods_with_flows({node.id})), "products": []}
    products = node.products() if isinstance(node, Process) else []
    return {"methods": 0, "products": [product.get("reference product", product.get("name", "")) for product in products]}


def consumer_query(node, products):
    if is_node_biosphere(node):
        kinds = bd.labels.biosphere_edge_types
    else:
        kinds = [*bd.labels.technosphere_negative_edge_types,
                 *(kind for kind in bd.labels.technosphere_positive_edge_types if kind != "production")]
    output = ActivityDataset.alias()
    providers = {item.key: item for item in [node, *products]}
    query = ExchangeDataset.select().join(output, on=(
        (ExchangeDataset.output_database == output.database) & (ExchangeDataset.output_code == output.code)
    )).where(
        Tuple(ExchangeDataset.input_database, ExchangeDataset.input_code).in_(list(providers)),
        ExchangeDataset.type.in_(kinds),
    )
    return query, output, providers


def consumer_page(query, output, providers, offset=0, sort="name", direction="asc", *, filters=None, group=""):
    sortable = {"name": output.name, "location": output.location, "database": output.database}
    columns = (*sortable, "amount", "product", "unit")
    if offset < 0:
        raise ValueError("The consumer offset must be zero or greater.")
    if sort not in columns or direction not in ("asc", "desc"):
        raise ValueError("Choose a consumer column and sort direction.")
    if group and group not in columns:
        raise ValueError("Choose a consumer column to group by.")
    if filters is None:
        filters = {}
    if not isinstance(filters, dict) or any(field not in columns or not isinstance(term, str)
                                            for field, term in filters.items()):
        raise ValueError("Choose a consumer column and a text filter.")
    patterns = {field: column_search_pattern(field, term) for field, term in filters.items() if term}

    records = query.select(ExchangeDataset.id, ExchangeDataset.data, ExchangeDataset.input_database,
                           ExchangeDataset.input_code, output.id.alias("consumer_id"))
    product_details = {
        key: {"product": exchange_product_name(provider), "unit": provider.get("unit") or ""}
        for key, provider in providers.items()
    }

    def amount(record):
        value = record["data"].get("amount")
        return value if isinstance(value, (int, float)) and isfinite(value) else None

    def details(record):
        return product_details[(record["input_database"], record["input_code"])]

    def value(record, field):
        if field == "amount":
            return amount(record)
        if field in sortable:
            return record[field] or ""
        return details(record)[field]

    def order_value(record, field, missing):
        raw = value(record, field)
        return (missing if raw is None else raw) if field == "amount" else raw.casefold()

    def matches(record):
        for field, pattern in patterns.items():
            raw = value(record, field)
            if not pattern.search("" if raw is None else str(raw)):
                return False
        return True

    page_size = 100
    if sort in sortable and not patterns and not group:
        field = fn.LOWER(fn.COALESCE(sortable[sort], ""))
        order = field.asc() if direction == "asc" else field.desc()
        page = list(records.order_by(order, ExchangeDataset.id).offset(offset).limit(page_size).dicts())
        total = query.count()
    else:
        # Exchange amounts and provider labels are needed before filtering or grouping.
        if patterns or group:
            records = records.select_extend(*(column.alias(field) for field, column in sortable.items()))
        missing = float("inf") if direction == "asc" else float("-inf")
        ordered = sorted((record for record in records.order_by(ExchangeDataset.id).dicts().iterator() if matches(record)),
                         key=lambda record: order_value(record, sort, missing), reverse=direction == "desc")
        if group:
            ordered.sort(key=lambda record: (order_value(record, group, float("inf")), value(record, group)))
        page = ordered[offset:offset + page_size]
        total = len(ordered)

    metadata = read_primary_metadata(ids=list({record["consumer_id"] for record in page})).fillna("").set_index("id")
    rows = []
    for record in page:
        consumer = metadata.loc[record["consumer_id"]]
        rows.append({"id": str(record["consumer_id"]), "exchangeId": str(record["id"]), "amount": amount(record),
                     "name": consumer["name"], "location": consumer["location"], "database": consumer["database"],
                     "type": consumer["type"], **details(record)})
    return {"consumers": rows, "consumerFlowCount": total, "offset": offset}


def activity_consumers(node, offset, sort, direction, *, filters=None, group=""):
    from bw_functional import Process

    products = node.products() if isinstance(node, Process) and not is_node_biosphere(node) else []
    return consumer_page(*consumer_query(node, products), offset, sort, direction, filters=filters, group=group)


def related_activities(node):
    from bw_functional import Process, Product, allocation_strategies

    def label(activity):
        return {
            "id": str(activity.id), "name": activity.get("name", ""), "database": activity.key[0],
            "product": activity.get("reference product", ""), "type": activity.get("type", ""),
        }

    elementary = is_node_biosphere(node)
    products = node.products() if isinstance(node, Process) and not elementary else []
    processor = node.processor if isinstance(node, Product) else None
    query, output, providers = consumer_query(node, products)
    consumers = query.select(output.id).where(output.id != node.id).distinct()
    return {
        "products": [{**label(product), "properties": product.get("properties") or {},
                      "allocationFactor": product.get("allocation_factor"), "substitutionFactor": product.get("substitution_factor")}
                     for product in products],
        "processor": label(processor) if processor else None,
        "consumerCount": consumers.count(),
        **consumer_page(query, output, providers),
        "allocation": {"basis": node.get("allocation") or bd.databases[node.key[0]].get("default_allocation", "equal"),
                       "options": sorted(set(allocation_strategies) | node.available_properties())} if products else None,
    }


def delete_activity(node):
    return activity_deletion([node])


def delete_activity_selection(values, *, preview=False):
    selection = selected_activities(values.get("activities"))
    mode = values.get("target", "activities")
    if mode == "processes":
        selection = [node for node in map(producing_process, selection)
                     if node.get("type") in {"process", "processwithreferenceproduct", "multifunctional", "nonfunctional"}]
    elif mode != "activities":
        raise ValueError("Choose which selected Activities to delete.")
    if not selection:
        raise ValueError("Select one or more processes to delete.")
    reviewed = values.get("reviewed")
    if not preview and (values.get("confirmed") is not True or not isinstance(reviewed, str)):
        raise ValueError("Review and confirm deletion of the selected Activities.")
    return activity_deletion(selection, preview=preview, reviewed=reviewed)


def affected_setup_demands(identifiers):
    updates = {}
    for name, setup in bd.calculation_setups.items():
        demands = setup.get("inv", [])
        if not any(identifiers.intersection(demand) for demand in demands):
            continue
        remaining = [({key: amount for key, amount in demand.items() if key not in identifiers}, active)
                     for demand, active in zip(demands, active_flags(setup, "inv"))]
        updates[name] = {**setup, "inv": [row for row, _ in remaining if row],
                         INV_ACTIVE: [active for row, active in remaining if row]}
    return updates


def activity_deletion(selection, *, preview=False, reviewed=None):
    from bw_functional import Process

    selected = {node.key: node for node in selection}
    children = {key: {product.key: product for product in node.products()} for key, node in selected.items()
                if isinstance(node, Process) and not is_node_biosphere(node)}
    dependents = {key: node for products in children.values() for key, node in products.items()}
    roots = [node for key, node in selected.items() if key not in dependents]
    all_nodes = {**selected, **dependents}
    node_ids = [node.id for node in all_nodes.values()]
    for database in {key[0] for key in all_nodes}:
        require_writable(database)
    edges = []
    for keys in chunked(list(all_nodes), 400):
        edges.extend(ExchangeDataset.select(ExchangeDataset.id, ExchangeDataset.input_database, ExchangeDataset.input_code,
                     ExchangeDataset.output_database, ExchangeDataset.output_code, ExchangeDataset.type).where(
            Tuple(ExchangeDataset.input_database, ExchangeDataset.input_code).in_(keys)
            | Tuple(ExchangeDataset.output_database, ExchangeDataset.output_code).in_(keys)
        ).tuples())
    edges = sorted(set(edges))
    outgoing = [edge for edge in edges if tuple(edge[1:3]) in all_nodes and tuple(edge[3:5]) not in all_nodes]
    consumers = {tuple(edge[3:5]) for edge in outgoing}
    factor_changes = list(characterization_factor_deletions({node.id for node in all_nodes.values() if is_node_biosphere(node)}))
    setup_updates = affected_setup_demands(set(all_nodes) | set(node_ids))
    original_setups = {name: deepcopy(bd.calculation_setups[name]) for name in setup_updates}
    labels = read_primary_metadata(ids=node_ids).fillna("").set_index("id")

    def item(node):
        label = labels.loc[node.id]
        kind = label["type"]
        name = label["product"] if kind in {"product", "waste"} else label["name"]
        return {"id": str(node.id), "type": kind, "database": label["database"],
                "name": name or label["name"] or node.key[1], "location": label["location"]}

    review = {
        "activities": [{**item(node), "outputs": [item(product) for product in children.get(node.key, {}).values()]}
                       for node in roots],
        "consumers": len(consumers), "exchanges": len(outgoing), "methods": len(factor_changes),
        "factors": sum(len(removed) for _, _, _, removed in factor_changes), "setups": len(setup_updates),
    }
    review["version"] = sha256(dumps((review, edges, [(method.name, removed) for method, _, _, removed in factor_changes],
                                     original_setups))).hexdigest()
    if preview:
        return review
    if reviewed is not None and reviewed != review["version"]:
        raise ValueError("The selected Activities or their references changed. Review the deletion again.")

    written_methods = []
    try:
        with parameters.db.atomic(), sqlite3_lci_db.atomic():
            for keys in chunked([edge[0] for edge in edges], 500):
                ParameterizedExchange.delete().where(ParameterizedExchange.exchange.in_(keys)).execute()
            for name, updated in setup_updates.items():
                bd.calculation_setups[name] = updated
            for node in roots:
                erase_activity(node)
            for ids in chunked(node_ids, 500):
                if ActivityDataset.select().where(ActivityDataset.id.in_(ids)).exists():
                    raise ValueError("An Activity could not be deleted. The selection was kept.")
            for method, original, kept, _ in factor_changes:
                written_methods.append((method, original))
                method.write(kept)
            for database in {key[0] for key in consumers}:
                bd.databases.set_dirty(database)
    except Exception:
        for name, original in original_setups.items():
            bd.calculation_setups[name] = original
        for method, original in written_methods:
            method.write(original)
        for database in {key[0] for key in all_nodes}:
            if bd.databases[database].get("searchable"):
                try:
                    bd.Database(database).make_searchable(reset=True)
                except Exception:
                    getLogger(__name__).exception("Could not rebuild the search index for %s", database)
        raise
    return {"deleted": len(roots), "ids": [str(identifier) for identifier in node_ids]}


def erase_activity(node):
    from bw_functional import Process, Product
    from bw_functional.node_classes import MFActivity

    if is_node_biosphere(node):
        delete_biosphere_exchanges_for_flow(node)
    elif isinstance(node, Process):
        for product in node.products():
            remove_activity_parameters(product)
    remove_activity_parameters(node)
    if isinstance(node, Product) and not len(node.upstream(["production"])):
        MFActivity.delete(node)
    else:
        node.delete()


def remove_activity_parameters(node):
    group_name = ActivityParameter.select(ActivityParameter.group).where(
        ActivityParameter.database == node.key[0], ActivityParameter.code == node.key[1],
    ).scalar()
    if group_name is None:
        return
    parameters.remove_from_group(group_name, node)
    if not ActivityParameter.select().where(ActivityParameter.group == group_name).exists():
        Group.delete().where(Group.name == group_name).execute()
        GroupDependency.delete().where(GroupDependency.group == group_name).execute()
