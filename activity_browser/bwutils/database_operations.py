"""Brightway database operations shared by Activity Hub interfaces."""

from collections import defaultdict
from copy import copy

import bw2data as bd
import pandas as pd
from bw2data.backends import ExchangeDataset, sqlite3_lci_db
from bw2data.parameters import ActivityParameter, Group, GroupDependency, ParameterizedExchange, parameters
from peewee import DoesNotExist, chunked

from .activity_metadata import read_primary_metadata, read_secondary_metadata
from .calculation_setup import remove_functional_units_from_calculation_setup
from .characterization_factors import remove_characterization_factors_for_database

BACKENDS = {"sqlite", "functional_sqlite"}
MATCH_COLUMNS = ["name", "product", "location", "unit", "categories"]


def _available(name, backend):
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Enter a database name.")
    if name in bd.databases:
        raise ValueError(f"Database {name!r} already exists.")
    if backend not in BACKENDS:
        raise ValueError("Choose SQLite or functional_sqlite.")


def create_database(name, backend):
    _available(name, backend)
    if backend == "functional_sqlite":
        import bw_functional  # noqa: F401

    database = bd.Database(name, backend=backend)
    database.register(searchable=False, read_only=False)
    return database


def duplicate_database(source, name, backend):
    _available(name, backend)
    database = bd.Database(source)
    if database.backend not in BACKENDS:
        raise ValueError(f"Unsupported database backend {database.backend!r}.")
    data = database.relabel_data(database.load(), source, name)
    if database.backend != backend:
        import bw_functional as bf

        convert = bf.convert_sqlite_to_functional_sqlite if backend == "functional_sqlite" else bf.convert_functional_sqlite_to_sqlite
        data = convert(data)
    new_database = bd.Database(name, backend=backend)
    metadata = copy(database.metadata)
    metadata.update(format=f"Copied from '{source}'", backend=backend)
    new_database.register(write_empty=False, **metadata)
    try:
        new_database.write(data, searchable=metadata.get("searchable"), signal=True)
    except Exception:
        del bd.databases[name]
        raise
    return new_database


def fix_broken_parameter_groups():
    for group in Group.select():
        if group.name == "project" or group.name in bd.databases:
            continue
        try:
            ActivityParameter._static_dependencies(group.name)
        except DoesNotExist:
            GroupDependency.delete().where(GroupDependency.group == group.name).execute()
            group.delete_instance()


def selected_database_names(names):
    if not isinstance(names, list) or not names or any(not isinstance(name, str) or name not in bd.databases for name in names):
        raise ValueError("Select existing databases in the active Project.")
    return list(dict.fromkeys(names))


def database_dependencies(name):
    """Return external providers from the current exchanges, even before processing."""
    sources = ExchangeDataset.select(ExchangeDataset.input_database).distinct().where(
        ExchangeDataset.output_database == name, ExchangeDataset.input_database != name,
    )
    return sorted(source for (source,) in sources.tuples() if source in bd.databases)


def delete_databases(names):
    names = selected_database_names(names)
    for name in names:
        remove_characterization_factors_for_database(name)
        remove_functional_units_from_calculation_setup(name)
        with parameters.db.atomic(), sqlite3_lci_db.atomic():
            if ParameterizedExchange.select().exists():
                internal = ExchangeDataset.select(ExchangeDataset.id).where(
                    ExchangeDataset.input_database == name, ExchangeDataset.output_database == name,
                )
                for rows in chunked(internal.tuples().iterator(), 500):
                    ParameterizedExchange.delete().where(ParameterizedExchange.exchange.in_([key for key, in rows])).execute()
            # The database deletion revision only removes exchanges owned by that database.
            incoming = ExchangeDataset.select().where(
                ExchangeDataset.input_database == name, ExchangeDataset.output_database != name,
            )
            while documents := list(incoming.limit(500)):
                for document in documents:
                    if bd.databases[document.output_database].get("backend") == "functional_sqlite":
                        from bw_functional import MFExchange

                        edge = MFExchange(document)
                    else:
                        edge = bd.Edge(document)
                    edge.delete()
        del bd.databases[name]
        if name in bd.databases:
            raise RuntimeError(f"Brightway could not delete database {name!r}.")
        Group.delete().where(Group.name == name).execute()
    fix_broken_parameter_groups()
    parameters.recalculate()


def _signature(value):
    if isinstance(value, (list, tuple)):
        return tuple(_signature(item) for item in value)
    return None if pd.isna(value) else value


def _provider_signatures(database):
    primary = read_primary_metadata(database)
    secondary = read_secondary_metadata(sqlite3_lci_db._filepath, database, ["unit", "categories"])
    labels = primary.join(secondary).reindex(columns=MATCH_COLUMNS)
    signatures = {}
    for row in labels.itertuples(name=None):
        key, *values = row
        signatures[key] = tuple(_signature(item) for item in values)
    return signatures


def relink_database(name, source, target):
    if not source or not target or source == target:
        raise ValueError("Choose distinct source and replacement databases.")
    if source not in bd.databases or target not in bd.databases or source == name:
        raise ValueError("Choose existing external providers in the active Project.")
    if bd.databases[name].get("read_only", True):
        raise ValueError("This database is read-only.")
    documents = list(ExchangeDataset.select().where(
        ExchangeDataset.output_database == name, ExchangeDataset.input_database == source,
    ))
    if not documents:
        raise ValueError(f"This database has no links to {source!r}.")

    signatures = _provider_signatures(source)
    candidates = defaultdict(list)
    for key, signature in _provider_signatures(target).items():
        candidates[signature].append(key)
    mapping = {}
    for document in documents:
        old = (document.input_database, document.input_code)
        matches = candidates.get(signatures.get(old), [])
        if len(matches) != 1:
            raise ValueError(f"Could not match provider {old[1]!r} uniquely in {target!r}.")
        mapping[old] = matches[0]

    proxy = bd.Edge
    if bd.databases[name].get("backend") == "functional_sqlite":
        from bw_functional import MFExchange

        proxy = MFExchange
    with sqlite3_lci_db.db.atomic():
        for document in documents:
            edge = proxy(document)
            edge["input"] = mapping[edge["input"]]
            edge.save()
    bd.Database(name).process()
