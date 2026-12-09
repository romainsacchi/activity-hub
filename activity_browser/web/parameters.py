"""Edit Brightway parameters and exchange formulas in the local Project."""

from math import isfinite

import bw2data as bd
from bw2data.backends import sqlite3_lci_db
from bw2data.parameters import (
    ActivityParameter,
    DatabaseParameter,
    Group,
    GroupDependency,
    ParameterizedExchange,
    ProjectParameter,
    parameters,
)
from bw2parameters.errors import ValidationError
from peewee import IntegrityError

from activity_browser.bwutils.activity_metadata import activity_labels
from activity_browser.bwutils.commontasks import (
    database_is_locked,
    is_node_process,
    node_group,
    parameter_scope,
    parameters_in_scope,
)
from activity_browser.bwutils.parameters.formula_exchanges import flow_formula, indexed_parameterized_flows
from activity_browser.bwutils.parameters.names import parameter_name_error
from activity_browser.bwutils.uncertainty import UNCERTAINTY_FIELDS, uncertainty_cell_summary

from .activity_actions import get_activity, require_writable
from .flow_actions import find_flow, finite, uncertainty_values

MODELS = {"project": ProjectParameter, "database": DatabaseParameter, "activity": ActivityParameter}


def parameter_suggestions(values):
    scope = values.get("scope")
    if values.get("id"):
        visible = parameters_in_scope(parameter=writable_parameter(values))
    elif scope == "project":
        visible = parameter_scope()
    elif scope == "database" and values.get("database"):
        database = values["database"]
        require_writable(database)
        visible = parameter_scope(database)
    elif scope == "activity" and values.get("activity"):
        activity = get_activity(values["activity"])
        require_writable(activity.key[0])
        group = node_group(activity) or group_name(values, default=str(activity.id))
        visible = parameter_scope(activity.key[0], group)
    else:
        return {"parameters": []}
    return {"parameters": [
        {"name": item.name, "scope": item.param_type,
         "amount": item.amount if item.amount is not None and isfinite(item.amount) else None}
        for item in visible.values()
    ]}


def list_parameters(identifier=None):
    activity = get_activity(identifier) if identifier is not None else None
    filters = {}
    if activity is not None:
        active_group = node_group(activity) or str(activity.id)
        filters = {"database": DatabaseParameter.database == activity.key[0],
                   "activity": ActivityParameter.group == active_group}
    result = []
    for scope, model in MODELS.items():
        rows = model.select().order_by(model.name)
        if scope in filters:
            rows = rows.where(filters[scope])
        for item in rows:
            database = getattr(item, "database", None)
            group = getattr(item, "group", None) if scope == "activity" else database or "project"
            uncertainty = {key: item.data[key] for key in UNCERTAINTY_FIELDS if
                           isinstance(item.data.get(key), (int, float)) and isfinite(item.data[key])}
            result.append({"id": str(item.id), "name": item.name, "scope": scope, "database": database, "group": group,
                           "formula": item.formula or "", "amount": item.amount, "comment": item.data.get("comment", ""),
                           "uncertainty": uncertainty, "uncertaintySummary": uncertainty_cell_summary(uncertainty),
                           "readOnly": bool(database and database_is_locked(database))})
    if activity is not None:
        return {"parameters": result, "group": active_group, "canAddActivity": is_node_process(activity)}
    groups = [{"name": entry.name, "dependencies": entry.order or []}
              for entry in Group.select().order_by(Group.name) if entry.name not in {"project", *bd.databases}]
    return {"parameters": result, "groups": groups}


def list_parameterized_flows():
    records = list(indexed_parameterized_flows())
    labels = activity_labels(record[field] for record in records for field in ("input_key", "output_key"))
    rows = []
    for record in records:
        edge = record["exchange"]
        if edge is None:
            continue
        provider = labels.get(record["input_key"], {})
        process = labels.get(record["output_key"])
        if process is None:
            continue
        label = provider.get("product") or provider.get("name")
        rows.append({
            "id": str(edge.id), "processId": str(process["id"]), "process": process["name"] or "",
            "database": process["database"], "location": process["location"] or "",
            "product": label or " / ".join(record["input_key"]),
            "unit": edge.get("unit") or provider.get("unit") or "",
            "amount": record["amount"], "formula": record["formula"], "comment": record["comment"],
            "readOnly": database_is_locked(process["database"]),
            "uncertainty": bool(edge.get("uncertainty type") or edge.get("pedigree")),
            "uncertaintySummary": uncertainty_cell_summary(edge.uncertainty, pedigree=edge.get("pedigree")),
        })
    return sorted(rows, key=lambda row: (row["database"], row["process"], row["product"], row["id"]))


def export_parameters(path):
    import pandas as pd

    from activity_browser.bwutils.utils import Parameters

    rows = [p[:3] for p in Parameters.from_bw_parameters()]
    pd.DataFrame(rows, columns=["Name", "Group", "default"]).set_index("Name").to_excel(path)


def valid_name(name):
    if error := parameter_name_error(name):
        raise ValueError(error)
    return name


def formula_value(value):
    if not isinstance(value, str) or len(value) > bd.config.max_formula_length:
        raise ValueError("Enter a formula within the Brightway formula length limit.")
    return value.strip()


def manage(values):
    operation = values.get("operation")
    try:
        with parameters.db.atomic(), sqlite3_lci_db.atomic():
            if operation == "create":
                create_parameter(values)
            elif operation in {"edit", "delete"}:
                edit_parameter(values)
            elif operation == "delete-many":
                delete_parameters(values)
            elif operation in {"delete-group", "dependencies", "create-group"}:
                edit_group(values)
            elif operation == "flow-formula":
                apply_flow_formula(values)
            else:
                raise ValueError("Choose a parameter action.")
            parameters.recalculate()
    except (ValidationError, IntegrityError, SyntaxError, NameError, ZeroDivisionError) as error:
        raise ValueError(f"Could not update parameters. {error}") from error
    return list_parameters()


def create_parameter(values):
    name = valid_name(values.get("name"))
    data = {"name": name, "amount": finite(values.get("amount"), "the parameter amount"),
            "formula": formula_value(values.get("formula", "")) or None}
    if "comment" in values:
        data["comment"] = parameter_comment(values["comment"])
    scope = values.get("scope")
    if scope == "project":
        parameters.new_project_parameters([data], overwrite=False)
    elif scope == "database":
        database = values.get("database")
        require_writable(database)
        parameters.new_database_parameters([data], database, overwrite=False)
    elif scope == "activity":
        activity = get_activity(values.get("activity"))
        require_writable(activity.key[0])
        if not is_node_process(activity):
            raise ValueError("Choose a process for an Activity parameter.")
        current = ActivityParameter.get_or_none(database=activity.key[0], code=activity.key[1])
        group = current.group if current else group_name(values, default=str(activity.id))
        data.update(database=activity.key[0], code=activity.key[1])
        parameters.new_activity_parameters([data], group, overwrite=False)
    else:
        raise ValueError("Choose a Project, database or Activity parameter scope.")


def group_name(values, default=None):
    name = values.get("group") or default
    if not isinstance(name, str) or not name.strip() or name in {"project", *bd.databases}:
        raise ValueError("Enter an Activity group name distinct from the Project and database groups.")
    return name.strip()


def writable_parameter(values):
    scope = values.get("scope")
    if not isinstance(scope, str) or scope not in MODELS:
        raise ValueError("Choose a parameter scope.")
    parameter = MODELS[scope].get_or_none(id=int(values.get("id", 0)))
    if parameter is None:
        raise ValueError("This parameter no longer exists.")
    database = getattr(parameter, "database", None)
    if database:
        require_writable(database)
    return parameter


def delete_parameters(values):
    selection = values.get("selected")
    if not isinstance(selection, list) or not selection or any(not isinstance(item, dict) for item in selection):
        raise ValueError("Select one or more parameters.")
    if values.get("confirmed") is not True:
        raise ValueError("Confirm deletion of the selected parameters.")

    pending = {}
    groups = set()
    for item in selection:
        parameter = writable_parameter(item)
        if parameter.name != item.get("name"):
            raise ValueError("A selected parameter was renamed. Refresh the parameter list before deleting it.")
        pending[(item["scope"], parameter.id)] = parameter
        if isinstance(parameter, ActivityParameter):
            groups.add(parameter.group)

    # A selected formula may depend on another selected parameter. Delete the dependents first.
    # The caller rolls back the whole operation if a surviving formula blocks any deletion.
    while pending:
        ready = [key for key, parameter in pending.items() if parameter.is_deletable()]
        if not ready:
            parameter = next(iter(pending.values()))
            raise ValueError(f"Parameter {parameter.name!r} is still used in a formula.")
        for key in ready:
            pending.pop(key).delete_instance()
    for group in sorted(groups):
        clear_empty_group(group)


def edit_parameter(values):
    scope = values.get("scope")
    parameter = writable_parameter(values)
    if values.get("operation") == "delete":
        if values.get("confirmed") is not True:
            raise ValueError(f"Confirm deletion of {parameter.name!r}.")
        if not parameter.is_deletable():
            raise ValueError(f"Parameter {parameter.name!r} is still used in a formula.")
        parameter.delete_instance()
        if isinstance(parameter, ActivityParameter):
            clear_empty_group(parameter.group)
        return
    name = valid_name(values.get("name", parameter.name))
    if name != parameter.name:
        getattr(parameters, f"rename_{scope}_parameter")(parameter, name, update_dependencies=True)
    if "amount" in values:
        parameter.amount = finite(values["amount"], "the parameter amount")
    if "formula" in values:
        parameter.formula = formula_value(values["formula"]) or None
    if "comment" in values:
        parameter.data = {**parameter.data, "comment": parameter_comment(values["comment"])}
    if "uncertainty" in values:
        info, _, _, _ = uncertainty_values(values["uncertainty"])
        parameter.data = {**parameter.data, **info}
    parameter.save()


def parameter_comment(value):
    if not isinstance(value, str):
        raise ValueError("Enter a text comment for the parameter.")
    return value


def edit_group(values):
    name = group_name(values)
    operation = values.get("operation")
    if operation == "create-group":
        activity = get_activity(values.get("activity"))
        require_writable(activity.key[0])
        if not is_node_process(activity):
            raise ValueError("Choose a process for the group.")
        current = ActivityParameter.get_or_none(database=activity.key[0], code=activity.key[1])
        if current is not None and current.group != name:
            raise ValueError("This Activity already belongs to another parameter group.")
        if current is None:
            ActivityParameter.insert_dummy(name, activity)
        return
    group = Group.get_or_none(name=name)
    if group is None:
        raise ValueError("Choose an existing Activity group.")
    members = list(ActivityParameter.select().where(ActivityParameter.group == name))
    for member in members:
        require_writable(member.database)
    if operation == "dependencies":
        order = values.get("dependencies")
        if not isinstance(order, list) or any(not isinstance(key, str) or key == name or not Group.get_or_none(name=key) for key in order):
            raise ValueError("Choose existing Activity groups other than this group.")
        group.order = list(dict.fromkeys(order))
        group.save()
        group.expire()
    else:
        if values.get("confirmed") is not True:
            raise ValueError(f"Confirm deletion of parameter group {name!r}.")
        if ParameterizedExchange.select().where(ParameterizedExchange.group == name).exists():
            raise ValueError("Clear or repair the group's flow formulas before deleting it.")
        if any(ActivityParameter.is_dependent_on(member.name, name) for member in members):
            raise ValueError(f"Parameters in group {name!r} are still used in a formula in another group.")
        for parameter in members:
            parameter.delete_instance()
        clear_empty_group(name)


def clear_empty_group(name):
    if not ActivityParameter.select().where(ActivityParameter.group == name).exists():
        if ParameterizedExchange.select().where(ParameterizedExchange.group == name).exists():
            raise ValueError("Clear or repair the group's flow formulas before deleting its last parameter.")
        GroupDependency.delete().where((GroupDependency.group == name) | (GroupDependency.depends == name)).execute()
        for group in Group.select().where(Group.name != name):
            if name in group.order:
                group.order = [entry for entry in group.order if entry != name]
                group.save()
        Group.delete().where(Group.name == name).execute()


def apply_flow_formula(values):
    activity = get_activity(values.get("activity"))
    require_writable(activity.key[0])
    edge = find_flow(activity, values.get("flow"))
    if "previous" in values and values["previous"] != flow_formula(edge._document):
        raise ValueError("The flow formula changed in another view. Reopen its current value.")
    formula = formula_value(values.get("formula", ""))
    if formula:
        group = ActivityParameter.get_or_none(database=activity.key[0], code=activity.key[1])
        name = group.group if group else str(activity.id)
        edge["formula"] = formula
        edge.save()
        parameters.add_exchanges_to_group(name, activity)
        ActivityParameter.recalculate_exchanges(name)
    else:
        if "formula" in edge:
            del edge["formula"]
        if "original_amount" in edge:
            if values.get("keepAmount") is not True:
                edge["amount"] = edge["original_amount"]
            del edge["original_amount"]
        edge.save()
        ParameterizedExchange.delete().where(ParameterizedExchange.exchange == edge.id).execute()


def flow_formula_details(edge):
    formula = flow_formula(edge._document)
    if not formula:
        return {"formula": "", "formulaIndexed": False}
    index = ParameterizedExchange.get_or_none(exchange=edge.id)
    return {"formula": formula, "formulaIndexed": bool(index and index.formula == formula)}
