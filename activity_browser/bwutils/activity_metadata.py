"""Read Activity metadata for web views and calculations."""

import pickle
import re
import sqlite3
from contextlib import closing
from numbers import Integral

import pandas as pd

PRIMARY_TYPES = {
    "key": object,
    "id": "Int64",
    "code": "str",
    "database": "str",
    "location": "str",
    "name": "str",
    "product": "str",
    "type": "str",
}

METADATA_STORE_SECONDARY = (
    "synonyms", "unit", "CAS number", "categories", "processor", "allocation", "allocation_factor", "properties",
)
METADATA_STORE_COLUMNS = (*PRIMARY_TYPES, *METADATA_STORE_SECONDARY)


def activity_locations():
    """List the distinct locations in the current Brightway Project."""
    from bw2data.backends.schema import ActivityDataset

    location = ActivityDataset.location
    rows = ActivityDataset.select(location).where(location.is_null(False), location != "").distinct().tuples()
    return sorted((value for (value,) in rows), key=lambda value: (value.casefold(), value))


def read_primary_metadata(database=None, ids=None, *, keys=None):
    from bw2data.backends import sqlite3_lci_db

    columns = ", ".join(field for field in PRIMARY_TYPES if field != "key")
    statement = f"SELECT {columns} FROM activitydataset"
    conditions = []
    params = []
    if database is not None:
        conditions.append("database = ?")
        params.append(database)
    with closing(sqlite3.connect(sqlite3_lci_db._filepath)) as connection:
        if keys:
            frames = []
            for start in range(0, len(keys), 400):
                batch = keys[start:start + 400]
                fields = ", ".join(["(?, ?)"] * len(batch))
                filtered = " AND ".join([*conditions, f"(database, code) IN (VALUES {fields})"])
                values = [value for key in batch for value in key]
                frames.append(pd.read_sql(f"{statement} WHERE {filtered}", connection, params=[*params, *values]))
            frame = pd.concat(frames, ignore_index=True)
        elif ids:
            frames = []
            identifiers = list(ids)
            for start in range(0, len(identifiers), 800):
                batch = identifiers[start:start + 800]
                fields = ", ".join("?" for _ in batch)
                filtered = " AND ".join([*conditions, f"id IN ({fields})"])
                frames.append(pd.read_sql(f"{statement} WHERE {filtered}", connection, params=[*params, *batch]))
            frame = pd.concat(frames, ignore_index=True)
        else:
            if ids is not None or keys is not None:
                conditions.append("0")
            if conditions:
                statement += " WHERE " + " AND ".join(conditions)
            frame = pd.read_sql(statement, connection, params=params)
    frame["key"] = list(zip(frame["database"], frame["code"]))
    frame.index = pd.MultiIndex.from_tuples(frame["key"], names=["database", "code"])
    return frame


def read_secondary_metadata(filepath, database, fields, *, keys=None):
    statement = "SELECT database, code, data FROM activitydataset"
    parameters = ()
    if database is not None:
        statement += " WHERE database = ?"
        parameters = (database,)
    with closing(sqlite3.connect(filepath)) as connection:
        if keys is None:
            rows = connection.execute(statement, parameters).fetchall()
        else:
            rows = []
            for start in range(0, len(keys), 400):
                batch = keys[start:start + 400]
                clause = ", ".join(["(?, ?)"] * len(batch))
                query = f"SELECT database, code, data FROM activitydataset WHERE (database, code) IN (VALUES {clause})"
                rows.extend(connection.execute(query, [field for key in batch for field in key]))
    records = []
    index_keys = []
    for source, code, data in rows:
        key = (source, code)
        value = pickle.loads(data)
        value["key"] = key
        index_keys.append(key)
        records.append({field: value.get(field) for field in fields})
    index = pd.MultiIndex.from_tuples(index_keys, names=["database", "code"])
    return pd.DataFrame(records, columns=fields, index=index)


def activity_labels(identifiers, *, raw_fields=()):
    """Read labels and their linked processor keys in batches by Activity key or ID."""
    from bw2data.backends import sqlite3_lci_db

    identities = list(dict.fromkeys(identifiers))
    keys = [key for key in identities if isinstance(key, tuple)]
    ids = [int(key) for key in identities if isinstance(key, Integral)]
    batches = []
    if keys:
        batches.append(read_primary_metadata(keys=keys))
    if ids:
        batches.append(read_primary_metadata(ids=ids))
    if not batches:
        return {}
    primary = pd.concat(batches)
    primary = primary[~primary.index.duplicated()]
    fields = list(dict.fromkeys(("unit", "processor", *raw_fields)))
    secondary = read_secondary_metadata(sqlite3_lci_db._filepath, None, fields, keys=primary.index.tolist())
    labels = primary.assign(**{field: secondary[field] for field in fields}).astype(object)
    rows = labels.where(labels.notna(), None).to_dict(orient="index")
    rows.update({row["id"]: row for row in rows.values()})
    return rows


def column_search_pattern(field, term):
    try:
        return re.compile(term.translate(str.maketrans({"(": r"\(", ")": r"\)"})), re.IGNORECASE)
    except re.error as error:
        raise ValueError(f"Check the filter for {field!r}: {error}.") from error


def metadata_store_page(labels, offset, filters, group):
    """Inspect the desktop metadata fields without changing the search cache."""
    if offset < 0:
        raise ValueError("The table offset must be zero or greater.")
    if group and group not in METADATA_STORE_COLUMNS:
        raise ValueError("Choose a metadata column to group by.")
    if not isinstance(filters, dict) or any(
        field not in METADATA_STORE_COLUMNS or not isinstance(term, str) for field, term in filters.items()
    ):
        raise ValueError("Choose a metadata column and a text filter.")
    for field, term in filters.items():
        pattern = column_search_pattern(field, term)
        values = labels[field].astype(object).fillna("").astype(str)
        labels = labels[values.str.contains(pattern)]

    groups = None
    if group:
        groups = labels[group].map(_metadata_group).sort_values(kind="stable")
        labels = labels.loc[groups.index]

    page_size = 50
    total = len(labels)
    offset = min(offset, max(total - 1, 0) // page_size * page_size)
    page = labels.iloc[offset:offset + page_size]
    rows = [[_metadata_text(value) for value in row]
            for row in page.loc[:, list(METADATA_STORE_COLUMNS)].itertuples(index=False, name=None)]
    return {
        "columns": METADATA_STORE_COLUMNS, "offset": offset, "pageSize": page_size, "total": total,
        "rows": rows, "groups": groups.iloc[offset:offset + page_size].tolist() if groups is not None else [],
    }


def _metadata_text(value):
    if pd.api.types.is_scalar(value) and pd.isna(value):
        return ""
    if isinstance(value, (list, tuple)):
        return ", ".join(map(str, value))
    return str(value)


def _metadata_group(value):
    parts = value if isinstance(value, (tuple, list)) else [value]
    return tuple(map(_metadata_text, parts)) or ("",)
