"""Review local inventory files before writing data to the active Project."""

from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cached_property, partial
from hashlib import sha256
from itertools import islice, zip_longest
from json import dumps
from math import isfinite
from pathlib import Path
from pickle import dump, load
from shutil import copy2, move
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

import bw2data as bd
from bw2data.backends import sqlite3_lci_db
from bw2data.errors import UnknownObject
from bw_processing.filesystem import safe_filename
from bw2io.errors import InvalidPackage, StrategyError
from openpyxl.utils.exceptions import InvalidFileException

from activity_browser.bwutils.activity_metadata import (
    column_search_pattern,
    read_primary_metadata,
    read_secondary_metadata,
)
from activity_browser.bwutils.database_operations import selected_database_names
from activity_browser.bwutils.exporters import (
    databases_with_parameters,
    store_database_as_package,
    write_lci_excel,
)
from activity_browser.bwutils.importers import ABExcelImporter, ABPackage
from activity_browser.bwutils.strategies import rename_db_bw2package
from activity_browser.bwutils.workspace_publication import database_revisions

from .activity_actions import get_activity
from .publication import import_project, mark_destination, start_publication

MISSING_NAME = "(name missing)"
PREVIEW_PAGE_SIZE = 50
PREVIEW_COLUMNS = {
    "activities": (("name", "Name"), ("product", "Product"), ("type", "Type"), ("database", "Database"),
                   ("location", "Location"), ("unit", "Unit"), ("categories", "Categories"), ("code", "Code"),
                   ("exchanges", "Exchanges"), ("unlinked", "Unlinked")),
    "exchanges": (("activity", "Activity"), ("name", "Exchange"), ("type", "Type"), ("amount", "Amount"),
                  ("unit", "Unit"), ("categories", "Categories"), ("providerLabel", "Provider"),
                  ("link", "Link"), ("formula", "Formula")),
}
CONTENT_TYPES = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "bw2package": "application/octet-stream",
}
PACKAGE_BACKENDS = {
    "SQLiteBackend": {"bw2data.backends.base", "bw2data.backends.peewee.database"},
    "SingleFileDatabase": {"bw2data.backends.default.database", "bw2data.backends.single_file.database"},
    "FunctionalSQLiteDatabase": {"bw_functional.database"},
}


def validate_inventory_export(names, extension, confirmed):
    from .project import ProjectConflict

    if extension not in CONTENT_TYPES:
        raise ValueError("Choose Excel or Brightway package format.")
    names = selected_database_names(names)
    if extension == "bw2package" and not confirmed and (affected := databases_with_parameters(names)):
        labels = ", ".join(f"“{name}”" for name in affected)
        raise ProjectConflict(f"Brightway packages omit database and Activity parameters. Affected databases: {labels}. Continue with this export?",
                              "package-parameters")
    return names


def export_inventories(names, directory, extension, confirmed=False, progress=None):
    names = validate_inventory_export(names, extension, confirmed)
    export = write_lci_excel if extension == "xlsx" else store_database_as_package
    if len(names) == 1:
        if progress:
            progress(f"Exporting {names[0]}…")
        path = directory / f"inventory.{extension}"
        export(names[0], path)
        return path, CONTENT_TYPES[extension]

    path = directory / "inventories.zip"
    used = set()
    with ZipFile(path, "w") as archive:
        for position, name in enumerate(names):
            if progress:
                progress(f"Exporting {position + 1} of {len(names)} · {name}")
            stem = safe_filename(name, add_hash=False)[:80] or "inventory"
            member = f"{stem}.{extension}"
            suffix = 2
            while member.casefold() in used:
                member = f"{stem}-{suffix}.{extension}"
                suffix += 1
            used.add(member.casefold())
            source = directory / f"inventory-{position}.{extension}"
            export(name, source)
            archive.write(source, member)
            source.unlink()
    return path, "application/zip"


def start_inventory_export(queue, values):
    extension = values.get("format")
    names = validate_inventory_export(values.get("databases"), extension, values.get("confirmed") is True)
    format_name = "Excel" if extension == "xlsx" else "Brightway package"
    selection = names[0] if len(names) == 1 else f"{len(names)} databases"
    return queue.start(
        "inventory-export", f"Export {selection} to {format_name}",
        {"databases": names, "format": extension, "project_identity": str(bd.projects.dataset.id)},
        prepare=lambda folder: (folder / "phase").write_text("Preparing inventory export…", encoding="utf-8"),
        keep=True,
    )


def run_inventory_export(config, folder):
    def progress(message):
        (folder / "phase").write_text(message, encoding="utf-8")

    names, extension = config["databases"], config["format"]
    path, content_type = export_inventories(names, folder, extension, confirmed=True, progress=progress)
    return {"databases": names, "format": extension, "artifact": path.name, "contentType": content_type,
            "projectIdentity": config["project_identity"]}


class InventoryImports:
    def __init__(self):
        self.files = {}

    def discard_all(self):
        for staged in self.files.values():
            staged.folder.cleanup()
        self.files.clear()

    def record_upload(self, folder, path, prepared, project_id):
        if len(self.files) >= 4:
            oldest = next(key for key, staged in self.files.items() if not staged.publishing)
            self.files.pop(oldest).folder.cleanup()
        identifier = uuid4().hex
        staged = StagedInventory(folder, path, project_id)
        self.files[identifier] = staged
        return {"id": identifier, **staged.record_review(prepared)}

    def discard(self, identifier, review_version=None):
        staged = self.files.get(identifier)
        if staged and staged.project_id == bd.projects.dataset.id:
            if review_version is not None:
                staged.require_generation(review_version)
            del self.files[identifier]
            staged.folder.cleanup()
        return {"discarded": True}

    def staged_file(self, identifier):
        staged = self.files.get(identifier)
        if staged is None or staged.project_id != bd.projects.dataset.id:
            raise ValueError("Choose the inventory file again to start a new review.")
        return staged

    def resume(self, identifier):
        staged = self.staged_file(identifier)
        return {"id": identifier, "report": staged.current_report(), "settings": staged.settings}

    def preview(self, context):
        staged = self.staged_file(context.get("id"))
        if staged.preview is None or context.get("preview") != staged.version:
            raise ValueError("Review the Excel file again before opening the inventory preview.")
        return staged.preview.page(
            context.get("view"), context.get("offset", 0), context.get("activity"), details=context.get("details") is True,
            filters=context.get("filters"), group=context.get("group", ""), sort=context.get("sort", ""),
            direction=context.get("direction", "asc"),
        )

    def configuration(self, staged, context, commit):
        name = context.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Enter a database name.")
        name = name.strip()
        allow_conflict = not commit and staged.preview is not None and context.get("allowNameConflict") is True
        if name in bd.databases and not allow_conflict:
            raise ValueError(f"Database {name!r} already exists.")
        relink = context.get("relink", {})
        if not isinstance(relink, dict) or any(not isinstance(db, str) or db not in bd.databases for db in relink.values()):
            raise ValueError("Choose provider databases in the active Project.")
        exchange_links = context.get("exchangeLinks", [])
        return {"name": name, "relink": relink, "exchangeLinks": exchange_links}

    def start_upload(self, queue, extension, receive):
        if extension not in CONTENT_TYPES:
            raise ValueError("Choose an Excel inventory (.xlsx) or Brightway package (.bw2package).")
        project_id = bd.projects.dataset.id
        label = "Review Excel inventory" if extension == "xlsx" else "Review Brightway package"

        def finalize(project, folder, result):
            prepared = read_prepared_inventory(folder)
            with import_project(project, project_id):
                require_inventory_sources(prepared.revisions)
                staging = TemporaryDirectory(prefix="activity-hub-inventory-")
                path = Path(staging.name) / f"upload.{extension}"
                try:
                    move(folder / path.name, path)
                    report = self.record_upload(staging, path, prepared, project_id)
                except Exception:
                    staging.cleanup()
                    raise
                result.update(importId=report["id"], report=report)

        return queue.start("inventory-import", label, {"operation": "review", "extension": extension},
                           prepare=lambda folder: receive(folder / f"upload.{extension}"), finalize=finalize)

    def start_review(self, session, context, commit=False):
        identifier = context.get("id")
        staged = self.staged_file(identifier)
        generation = context.get("reviewVersion")
        staged.require_generation(generation)
        settings = self.configuration(staged, context, commit)
        name = settings["name"]
        extension = staged.path.suffix.removeprefix(".")
        reviewed_sources = staged.revisions
        if commit:
            if settings != staged.settings:
                raise ValueError("Validate the changed inventory settings before importing.")
            if staged.report["unresolvedCount"]:
                raise ValueError("Resolve all missing links before importing the inventory.")
            require_inventory_sources(reviewed_sources)
            if context.get("preview") != staged.version:
                raise ValueError("The Excel import links changed. Reopen the latest review before importing.")

        def publish(project, folder):
            with import_project(project, staged.project_id):
                require_inventory_sources(reviewed_sources)
                if name in bd.databases:
                    raise ValueError(f"Database {name!r} already exists.")

            def finish(success):
                staged.publishing = False
                if success and self.files.get(identifier) is staged:
                    self.files.pop(identifier).folder.cleanup()

            publication = start_publication(
                session, project, staged.project_id, folder, "inventory", on_finish=finish,
            )
            staged.publishing = True
            return publication

        def finalize(project, folder, result):
            if self.files.get(identifier) is not staged:
                raise ValueError("The inventory review is no longer available. Choose the inventory file again.")
            staged.require_generation(generation)
            if commit:
                return publish(project, folder)
            prepared = read_prepared_inventory(folder)
            with import_project(project, staged.project_id):
                require_inventory_sources(prepared.revisions)
                report = staged.record_review(prepared, settings)
                result.update(importId=identifier, report=report)

        operation = "install" if commit else "review"
        configuration = {**settings, "operation": operation, "extension": extension}
        if commit:
            configuration.update(reviewedSources=reviewed_sources, reviewedLinks=staged.preview.link_digest if staged.preview else None)
        return session.jobs.start(
            "inventory-import", f"{'Import' if commit else 'Review'} {name}", configuration,
            prepare=lambda folder: copy2(staged.path, folder / f"upload.{extension}"), finalize=finalize, publishes=commit,
        )


def run_inventory_import(config, folder):
    operation = config["operation"]
    (folder / "phase").write_text("Checking links before installation…" if operation == "install" else
                                  "Reading inventory and checking links…", encoding="utf-8")
    prepared = prepare(folder / f"upload.{config['extension']}", config.get("name"),
                       config.get("relink"), config.get("exchangeLinks"))
    links = prepared.preview.link_digest if prepared.preview else None
    if operation == "install":
        if prepared.revisions != config["reviewedSources"]:
            raise ValueError("A provider database changed. Review the inventory again before importing.")
        if prepared.report["unresolvedCount"]:
            raise ValueError("Resolve all missing links before importing the inventory.")
        if links != config["reviewedLinks"]:
            raise ValueError("The Excel import links changed. Review the inventory again before importing.")
    with (folder / "prepared.pkl").open("wb") as stream:
        dump(prepared, stream)
    return {"operation": operation}


def run_inventory_publication(_config, folder):
    prepared = read_prepared_inventory(folder)
    require_inventory_sources(prepared.revisions)
    write_inventory(prepared, before_write=lambda: mark_destination(folder, prepared.report["name"]))
    return {"operation": "install", "database": prepared.report["name"]}


def write_inventory(prepared, before_write=None):
    name = prepared.report["name"]
    if prepared.report["unresolvedCount"]:
        raise ValueError("Resolve all missing links before importing the inventory.")
    if name in bd.databases:
        raise ValueError(f"Database {name!r} already exists.")
    if before_write is not None:
        before_write()
    try:
        prepared.write()
    except Exception:
        if name in bd.databases:
            del bd.databases[name]
        raise


def read_prepared_inventory(folder):
    # Only the local worker writes this file. An uploaded inventory is parsed in the worker.
    with (folder / "prepared.pkl").open("rb") as stream:
        return load(stream)


def require_inventory_sources(revisions):
    if database_revisions(revisions) != revisions:
        raise ValueError("A provider database changed. Review the inventory again before importing.")


@dataclass
class InventoryPreview:
    activities: dict
    provider_names: dict
    relinked: set

    def link(self, exchange, code, index):
        key = tuple(exchange.get("input") or ())
        if (code, index) in self.relinked:
            return "relinked"
        return "linked" if key in self.activities or self.provider_names.get(key) is not None else "unlinked"

    @cached_property
    def activity_fields(self):
        displayed = {"code", "name", "type", "unit", "location", "database", "product", "reference product", "categories", "exchanges"}
        return additional_fields(self.activities.values(), displayed)

    @cached_property
    def exchange_fields(self):
        displayed = {"name", "type", "unit", "input", "formula", "categories", "amount"}
        return additional_fields((exchange for _, _, exchange in preview_exchanges(self.activities)), displayed)

    def page(self, view, offset, activity_code, *, details=False, filters=None, group="", sort="", direction="asc"):
        if type(offset) is not int or offset < 0:
            raise ValueError("Choose a valid inventory preview offset.")
        if not isinstance(view, str) or view not in PREVIEW_COLUMNS:
            raise ValueError("Choose Activities or Exchanges to preview the Excel inventory.")
        activities = self.activities
        if view == "exchanges" and activity_code is not None:
            activities = {key: item for key, item in activities.items() if key[1] == activity_code}
            if not activities:
                raise ValueError("Choose an Activity in the Excel inventory preview.")
        fields = ()
        if details:
            fields = self.activity_fields if view == "activities" else self.exchange_fields
        extras = {f"detail:{field}": field for field in fields}
        columns = [*PREVIEW_COLUMNS[view], *extras.items()]
        available = dict(columns)
        if not isinstance(group, str) or group and group not in available:
            raise ValueError("Choose an inventory preview column to group by.")
        if not isinstance(sort, str) or (sort and sort not in available) or direction not in ("asc", "desc"):
            raise ValueError("Choose an inventory preview column and sort direction.")
        if filters is None:
            filters = {}
        if not isinstance(filters, dict) or any(field not in available or not isinstance(term, str)
                                               for field, term in filters.items()):
            raise ValueError("Choose an inventory preview column and a text filter.")
        patterns = {field: column_search_pattern(available[field], term) for field, term in filters.items() if term}

        def value(record, field):
            item, row = record
            return item.get(extras[field]) if field in extras else row[field]

        def group_label(record):
            if group == "activity":
                return record[1]["activityLabel"]
            return preview_text(value(record, group))

        # The default exchange grouping only needs to order the owning Activities.
        # Keep normal paging lazy, including for large inventories that are grouped by Activity.
        group_owners = group == "activity" and not patterns and not sort
        if group_owners:
            activities = dict(sorted(activities.items(), key=lambda pair: preview_sort_key(preview_activity_label(pair[1]))))
        reorder = patterns or sort or (group and not group_owners)
        if view == "activities":
            total = len(activities)
            items = activities.values() if reorder else islice(activities.values(), offset, offset + PREVIEW_PAGE_SIZE)
            rows = ((item, self.activity_row(item)) for item in items)
        else:
            total = sum(len(item.get("exchanges", ())) for item in activities.values())
            exchanges = preview_exchanges(activities)
            if not reorder:
                exchanges = islice(exchanges, offset, offset + PREVIEW_PAGE_SIZE)
            rows = ((exchange, self.exchange_row(item, index, exchange)) for item, index, exchange in exchanges)
        if reorder:
            ordered = [record for record in rows if all(pattern.search(preview_text(value(record, field)))
                                                        for field, pattern in patterns.items())]
            if sort:
                ordered.sort(key=lambda record: preview_sort_key(value(record, sort)), reverse=direction == "desc")
            if group:
                numeric = group in ("amount", "exchanges", "unlinked")
                ordered.sort(key=lambda record: preview_sort_key(value(record, group) if numeric else group_label(record)))
            total = len(ordered)
            if offset >= total:
                offset = max(0, total - 1) // PREVIEW_PAGE_SIZE * PREVIEW_PAGE_SIZE
            rows = ordered[offset:offset + PREVIEW_PAGE_SIZE]

        page = []
        groups = []
        for item, row in rows:
            if details:
                row["details"] = [preview_text(item.get(field)) for field in fields]
            if group:
                groups.append([group_label((item, row))])
            page.append(row)
        return {"rows": page, "fields": fields, "columns": columns, "groups": groups,
                "total": total, "offset": offset, "limit": PREVIEW_PAGE_SIZE}

    def activity_row(self, item):
        exchanges = item.get("exchanges", ())
        return {
            **preview_labels(item, "code", "name", "type", "unit", "location", "database"),
            "product": str(item.get("reference product") or item.get("product") or ""),
            "categories": preview_categories(item), "exchanges": len(exchanges),
            "unlinked": sum(self.link(exchange, item["code"], index) == "unlinked" for index, exchange in enumerate(exchanges)),
        }

    def exchange_row(self, item, index, exchange):
        key = tuple(exchange.get("input") or ())
        linked_item = self.activities.get(key)
        label = linked_item["name"] if linked_item else self.provider_names.get(key)
        return {
            **preview_labels(exchange, "name", "type", "unit", "location", "database", "formula"),
            "activity": item["name"], "activityCode": item["code"], "index": index,
            "activityLabel": preview_activity_label(item),
            "categories": preview_categories(exchange), "amount": exchange["amount"],
            "provider": key or None, "providerName": label or "", "link": self.link(exchange, item["code"], index),
            "providerLabel": " · ".join(map(str, filter(None, (label, *key)))) if key else preview_text(exchange.get("database")),
        }

    def link_keys(self):
        for key, item in self.activities.items():
            yield key, [tuple(exchange.get("input") or ()) for exchange in item.get("exchanges", ())]

    def matches(self, other):
        return self.relinked == other.relinked and all(
            left == right for left, right in zip_longest(self.link_keys(), other.link_keys())
        )

    @cached_property
    def link_digest(self):
        fingerprint = sha256(dumps(sorted(self.relinked), separators=(",", ":")).encode("utf-8"))
        for row in self.link_keys():
            fingerprint.update(dumps(row, separators=(",", ":")).encode("utf-8"))
        return fingerprint.hexdigest()


@dataclass
class PreparedInventory:
    write: Callable[[], None]
    report: dict
    preview: InventoryPreview | None = None
    revisions: dict = field(default_factory=dict)


@dataclass
class StagedInventory:
    folder: TemporaryDirectory
    path: Path
    project_id: int
    preview: InventoryPreview | None = None
    version: str | None = None
    generation: str = field(default_factory=lambda: uuid4().hex)
    report: dict = field(default_factory=dict)
    settings: dict = field(default_factory=dict)
    revisions: dict = field(default_factory=dict)
    publishing: bool = False

    def require_generation(self, generation):
        if generation != self.generation:
            raise ValueError("The inventory review changed. Reopen the latest review from Jobs.")

    def current_report(self):
        return {**self.report, "nameConflict": self.report["name"] in bd.databases}

    def record_review(self, prepared, settings=None):
        self.preview = prepared.preview
        self.generation = uuid4().hex
        self.version = self.generation if self.preview is not None else None
        self.report = {**prepared.report, "reviewVersion": self.generation}
        if self.version:
            self.report["preview"] = self.version
        self.settings = settings or {"name": prepared.report["name"], "relink": {}, "exchangeLinks": []}
        self.revisions = prepared.revisions
        return self.current_report()


def preview_exchanges(activities):
    for item in activities.values():
        for index, exchange in enumerate(item.get("exchanges", ())):
            yield item, index, exchange


def additional_fields(items, displayed):
    return tuple(dict.fromkeys(field for item in items for field in item
                               if isinstance(field, str) and not field.startswith("_") and field not in displayed))


def preview_labels(item, *fields):
    return {field: str(item.get(field) or "") for field in fields}


def preview_text(value):
    return "" if value is None else str(value)


def preview_sort_key(value):
    if isinstance(value, (int, float)) and isfinite(value):
        return (0, value)
    text = preview_text(value)
    return (1, text.casefold(), text)


def preview_activity_label(item):
    return " · ".join(str(item[field]) for field in ("name", "location", "database", "code") if item.get(field))


def preview_categories(item):
    categories = item.get("categories") or ()
    return categories if isinstance(categories, str) else " › ".join(map(str, categories))


def prepare(path, name=None, relink=None, exchange_links=None):
    try:
        if path.suffix == ".xlsx":
            return prepare_excel(path, name, relink or {}, [] if exchange_links is None else exchange_links)
        if exchange_links:
            raise ValueError("Selected exchange links are available for Excel inventories.")
        return prepare_package(path, name, relink or {})
    except (BadZipFile, InvalidFileException, InvalidPackage, EOFError, OSError, StrategyError, IndexError) as error:
        raise ValueError(f"Could not read the inventory file. {str(error)[:300]}") from error


def prepare_excel(path, name, relink, exchange_links):
    importer = ABExcelImporter(path)
    importer.apply_basic_strategies(skip_missing_migrations=True)
    if name is not None:
        importer.apply_db_name(name)
    name = importer.db_name
    providers = read_primary_metadata().join(read_secondary_metadata(
        sqlite3_lci_db._filepath, None, ["unit", "categories"],
    ))
    importer.apply_linking(relink, metadata=providers)
    data = {(activity.get("database"), activity.get("code")): activity for activity in importer.data}
    if len(data) != len(importer.data):
        raise ValueError("The Excel inventory repeats an Activity code. Give each Activity a unique code.")
    relinked = apply_excel_links(name, data, exchange_links)
    source_for = {target: original for original, target in relink.items()}
    report, provider_names = validate_inventory(name, data, source_for, providers["name"])
    # Linking strategies can hold references to the worker's metadata table.
    # Installation only needs the linked data and parameters retained by the importer.
    importer.strategies = []
    revisions = database_revisions({key[0] for key, label in provider_names.items() if label is not None})
    return PreparedInventory(importer.write_database, report, InventoryPreview(data, provider_names, relinked), revisions)


def apply_excel_links(name, data, changes):
    if not isinstance(changes, list):
        raise ValueError("Choose the Excel exchanges to relink.")
    relinked = set()
    providers = {}
    for change in changes:
        if not isinstance(change, dict):
            raise ValueError("Choose an Excel exchange and its provider.")
        code, index, identifier = change.get("activity"), change.get("index"), change.get("provider")
        if not isinstance(code, str) or type(index) is not int or index < 0:
            raise ValueError("Choose an exchange in the Excel inventory preview.")
        activity = data.get((name, code))
        if activity is None or index >= len(activity.get("exchanges", ())):
            raise ValueError("This exchange is missing from the Excel inventory. Review the file again.")
        if (code, index) in relinked:
            raise ValueError("Choose one provider for each selected exchange.")
        if not isinstance(identifier, str) or not identifier.isdecimal():
            raise ValueError("Choose a provider Activity in the active Project.")
        if identifier not in providers:
            providers[identifier] = get_activity(identifier).key
        activity["exchanges"][index]["input"] = providers[identifier]
        relinked.add((code, index))
    return relinked


def prepare_package(path, name, relink):
    objects = ABPackage._read_package_objects(path)
    if len(objects) != 1 or not isinstance(objects[0], dict):
        raise ValueError("Choose a package containing a single Brightway inventory database.")
    package = objects[0]
    source = package.get("name")
    identity = package.get("class", {})
    if not isinstance(source, str) or not isinstance(identity, dict) or identity.get("module") not in PACKAGE_BACKENDS.get(identity.get("name"), set()):
        raise ValueError("Choose a Brightway package containing a SQLite or functional_sqlite database.")
    name = name or source
    data = package.get("data")
    if not isinstance(data, dict) or any(not isinstance(key, tuple) or len(key) != 2 for key in data):
        raise ValueError("The package is missing valid Brightway Activity identities.")
    if name != source:
        data = rename_db_bw2package(data, source, name)
    for activity in data.values():
        if not isinstance(activity, dict):
            raise TypeError("The package contains an invalid Activity record.")
        for exchange in activity.get("exchanges", []):
            key = exchange.get("input")
            if key and key[0] in relink:
                exchange["input"] = (relink[key[0]], key[1])
    source_for = {target: original for original, target in relink.items()}
    report, provider_names = validate_inventory(name, data, source_for)
    backend = "functional_sqlite" if identity["name"] == "FunctionalSQLiteDatabase" else "sqlite"
    metadata = {field: package.get("metadata", {})[field] for field in ("format", "read_only") if field in package.get("metadata", {})}
    revisions = database_revisions({key[0] for key, label in provider_names.items() if label is not None})
    return PreparedInventory(partial(write_package_inventory, name, backend, data, metadata), report, revisions=revisions)


def write_package_inventory(name, backend, data, metadata):
    if backend == "functional_sqlite":
        import bw_functional  # noqa: F401

    database = bd.Database(name, backend=backend)
    database.register(write_empty=False, **metadata)
    database.write(data, signal=True)


def validate_inventory(name, data, original_providers, provider_names=None):
    if not data:
        raise ValueError("The inventory contains no Activities.")
    seen = set(data)
    checked = {}
    missing = []
    count = 0
    for (database, code), activity in data.items():
        label = activity.get("name")
        if not isinstance(label, str) or not label.strip() or not isinstance(code, str) or not code or database != name:
            raise ValueError(f"Check the name, code and database for Activity {label or code!r}.")
        for exchange in activity.get("exchanges", []):
            count += 1
            amount = exchange.get("amount")
            if not isinstance(amount, (int, float)) or not isfinite(amount):
                raise ValueError(f"Enter a finite amount for exchange {exchange.get('name', count)!r} in {label!r}.")
            key = exchange.get("input")
            if key and (not isinstance(key, (tuple, list)) or len(key) != 2 or not all(isinstance(part, str) for part in key)):
                raise ValueError(f"Check the input identity for exchange {exchange.get('name', count)!r} in {label!r}.")
            if key:
                key = tuple(key)
                if key in seen:
                    continue
                if key not in checked:
                    if provider_names is not None and key in provider_names:
                        provider_label = provider_names[key]
                        checked[key] = provider_label if isinstance(provider_label, str) and provider_label else key[1]
                    else:
                        try:
                            checked[key] = bd.get_node(database=key[0], code=key[1]).get("name") or key[1]
                        except UnknownObject:
                            checked[key] = None
                if checked[key] is not None:
                    continue
            provider = key[0] if key else exchange.get("database") or MISSING_NAME
            provider = original_providers.get(provider, provider)
            missing.append({"activity": label, "exchange": exchange.get("name") or (key[1] if key else exchange.get("type")), "database": provider})
    return {
        "name": name,
        "activities": len(data),
        "exchanges": count,
        "unresolvedCount": len(missing),
        "unresolved": missing[:12],
        "providers": sorted({entry["database"] for entry in missing}, key=str.casefold),
    }, checked
