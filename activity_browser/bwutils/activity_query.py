"""Filter Activity metadata by keywords, fields or a table expression."""

import ast
from math import isfinite
from numbers import Real
import re
import shlex

from .searchengine.metadata_search import MetaDataSearchEngine

SEARCH_COLUMNS = ("name", "product", "location", "unit", "synonyms", "categories", "CAS number", "database")
QUERY_NODES = (
    ast.Expression, ast.Name, ast.Load, ast.Constant, ast.List, ast.Tuple, ast.Compare,
    ast.Eq, ast.NotEq, ast.Lt, ast.Gt, ast.LtE, ast.GtE, ast.In, ast.NotIn,
    ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not, ast.Invert, ast.USub, ast.UAdd,
    ast.BinOp, ast.BitAnd, ast.BitOr, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod,
    ast.Call, ast.Attribute, ast.keyword,
)
STRING_METHODS = {"contains", "startswith", "endswith", "match", "fullmatch", "lower", "upper", "len"}
COLUMN_METHODS = {"isin", "isna", "notna"}


def activity_property_names(values):
    return {
        name for properties in values if isinstance(properties, dict)
        for name in properties if isinstance(name, str) and name.strip()
    }


def property_amount(properties, name):
    value = properties.get(name) if isinstance(properties, dict) else None
    amount = value.get("amount") if isinstance(value, dict) else None
    return float(amount) if isinstance(amount, Real) and not isinstance(amount, bool) and isfinite(amount) else None


def inventory_properties(properties):
    if not isinstance(properties, dict):
        return {}
    return {
        name: {"amount": property_amount(properties, name),
               "unit": value["unit"] if isinstance(value, dict) and isinstance(value.get("unit"), str) else None}
        for name, value in properties.items() if isinstance(name, str)
    }


def inventory_property_values(values, name):
    def pair(properties):
        if not isinstance(properties, dict) or name not in properties:
            return None, ""
        entry = properties[name]
        amount = property_amount(properties, name)
        unit = entry.get("unit") if isinstance(entry, dict) else None
        if amount is None or not isinstance(unit, str):
            return None, "Invalid property"
        number = str(int(amount)) if amount.is_integer() else str(amount)
        return amount, " ".join(filter(None, (number, unit)))

    import pandas as pd

    return pd.DataFrame(map(pair, values), columns=["amount", "label"], index=values.index)


def category_path(value):
    if isinstance(value, (tuple, list)):
        return " › ".join(map(str, value)) or None
    return value if isinstance(value, str) and value else None


def _expression_filter(frame, expression):
    renames = {}

    def field(match):
        return renames.setdefault(match[1], f"webqueryfield{len(renames)}")

    expression = re.sub(r"`([^`]+)`", field, expression)
    originals = {alias: name for name, alias in renames.items()}
    fields = set()
    try:
        syntax = ast.parse(expression, mode="eval")
        for node in ast.walk(syntax):
            if not isinstance(node, QUERY_NODES):
                raise TypeError("Use table columns, comparisons, and text filters in this expression.")
            if isinstance(node, ast.Name):
                fields.add(originals.get(node.id, node.id))
            if isinstance(node, ast.Attribute):
                owner = node.value
                direct = isinstance(owner, ast.Name) and node.attr in COLUMN_METHODS | {"str"}
                text = (isinstance(owner, ast.Attribute) and owner.attr == "str"
                        and isinstance(owner.value, ast.Name) and node.attr in STRING_METHODS)
                if not (direct or text):
                    raise ValueError("Choose a supported table text or membership filter.")
            if isinstance(node, ast.Call) and not isinstance(node.func, ast.Attribute):
                raise TypeError("Use a filter on a table column.")
        missing = fields.difference(frame.columns)
        property_columns = {}
        if missing and "properties" in frame:
            available = activity_property_names(frame["properties"])
            for column in sorted(missing):
                name = column.removeprefix("property_")
                if name != column and name in available:
                    property_columns[column] = frame["properties"].map(lambda properties: property_amount(properties, name))
        if unknown := missing.difference(property_columns):
            raise ValueError(f"Unknown metadata field {min(unknown)!r}.")
        searchable = (frame.assign(**property_columns) if property_columns else frame).rename(columns=renames)
        return frame.loc[searchable.query(expression, engine="python").index]
    except (SyntaxError, AttributeError, TypeError, NameError) as error:
        raise ValueError("Check the metadata query and try again.") from error


def search_activities(frame, query, database=None, fuzzy=True):
    text = query.strip()
    if not text or frame.empty:
        return frame
    if text.startswith("="):
        return _expression_filter(frame, text[1:].strip())

    keywords = []
    for part in shlex.split(text):
        name, separator, value = part.partition(":")
        if separator and name in frame.columns:
            field = frame[name].fillna("").astype(str)
            frame = frame[field.str.contains(value, case=False, regex=False)]
        else:
            keywords.append(part)
    if not keywords or frame.empty:
        return frame
    query = " ".join(keywords)
    columns = [name for name in SEARCH_COLUMNS if name in frame]
    matches = frame[columns].fillna("").astype(str).apply(
        lambda column: column.str.contains(query, case=False, regex=False)
    )
    literal = frame[matches.any(axis=1)]
    if not literal.empty or not fuzzy:
        return literal
    engine = MetaDataSearchEngine(frame, "id", columns)
    return frame[frame["id"].isin(engine.fuzzy_search(query, database))]
