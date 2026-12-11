"""Project operations performed on the service's Brightway thread."""

from dataclasses import dataclass
from functools import cached_property
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

import bw2data as bd
from bw2data.errors import UnknownObject

from activity_browser.bwutils.activity_metadata import (
    METADATA_STORE_SECONDARY,
    read_primary_metadata,
    read_secondary_metadata,
)
from activity_browser.bwutils.commontasks import (
    biosphere_node_types,
    database_is_locked,
    get_templates,
    project_template_directory,
)

if TYPE_CHECKING:
    from pandas import DataFrame


def template_listing(records, *, remote=False):
    names = sorted(records, key=str.casefold)
    return {
        "templates": names,
        "entries": [{"name": name, "path": records[name], "remote": remote} for name in names],
    }


class ProjectConflict(ValueError):
    def __init__(self, message, code):
        super().__init__(message)
        self.code = code


@dataclass
class _ActivityMetadata:
    revision: tuple
    labels: "DataFrame"

    @cached_property
    def search_index(self):
        from activity_browser.bwutils.activity_query import SEARCH_COLUMNS
        from activity_browser.bwutils.searchengine.metadata_search import MetaDataSearchEngine

        return MetaDataSearchEngine(self.labels, "id", SEARCH_COLUMNS)


class ProjectSession:
    def __init__(self, directory: Path, project: str | None = None, *, publication_lock: Path):
        from .graph import ExplorerViews
        from .jobs import JobQueue

        self.directory = directory
        self.publication_lock = publication_lock
        self.jobs = JobQueue()
        self.startup_project = project or "default"
        self.revision = 0
        self.drafts: set[str] = set()
        self.activity_cache = {}
        self.graphs = ExplorerViews()
        self.scenario_reports = {}
        self.handoffs = {}
        self.reference_handoffs = {}
        self.inventory_imports = None
        self.impact_imports = None
        if project is not None:
            self.switch(project)
        self._register_backend()

    def _register_backend(self):
        if any(db.get("backend") == "functional_sqlite" for db in bd.databases.values()):
            import bw_functional  # noqa: F401

    def switch(self, name, context=None):
        if not isinstance(name, str) or name not in bd.projects:
            raise ValueError("Choose an existing Brightway Project.")
        if context is not None and "project" in context:
            self.require_project(context["project"], context.get("revision"))
        if name != bd.projects.current:
            self.confirm_switch(context)
            self.activate(name)
        return self.summary()

    def reload(self, context):
        self.require_project(context.get("project"), context.get("revision"))
        self.confirm_switch(context, "Reload the current Project and discard unsaved edits in open tabs?")
        self.activate(bd.projects.current)
        return self.summary()

    def confirm_switch(self, context, message="Switch Projects and discard unsaved edits in open tabs?"):
        if self.drafts and not (context and context.get("discardDrafts") is True):
            raise ProjectConflict(message, "project-drafts")

    def activate(self, name):
        self.require_publication_access(name)
        if self.impact_imports is not None:
            self.impact_imports.discard_all()
        bd.projects.set_current(name, update=False)
        self.revision += 1
        self.drafts.clear()
        self.activity_cache.clear()
        self.graphs.views.clear()
        self.scenario_reports.clear()
        self._register_backend()

    def manage(self, values):
        self.require_project(values.get("project"), values.get("revision"))
        operation = values.get("operation")
        if operation == "delete":
            return self.remove_projects(values)
        name = values.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Enter a Project name.")
        name = name.strip()
        if operation in {"create", "duplicate"}:
            if name in bd.projects:
                raise ValueError(f"Project {name!r} already exists.")
            self.confirm_switch(values)
            if operation == "duplicate":
                source = self.source_project(values)
                if source.name == bd.projects.current:
                    bd.projects.copy_project(name, switch=False)
                else:
                    from activity_browser.bwutils.project_archive import duplicate_project

                    duplicate_project(source, name)
            self.activate(name)
        else:
            raise ValueError("Choose a Project action.")
        return self.summary()

    def remove_projects(self, values):
        names = values.get("names", [values.get("name")])
        if not isinstance(names, list) or not names or any(not isinstance(name, str) for name in names):
            raise ValueError("Select at least one existing Brightway Project.")
        projects = {project.name: project for project in bd.projects}
        names = list(dict.fromkeys(names))
        if any(name not in projects for name in names):
            raise ValueError("Select existing Brightway Projects.")
        for name in names:
            self.require_publication_access(name)
        if self.startup_project in names:
            raise ValueError("Choose another startup Project before removing this one.")
        if values.get("confirmed") is not True:
            raise ValueError("Confirm the selected Project removal.")
        delete_data = values.get("deleteData") is True
        if delete_data:
            for name in names:
                if not projects[name].dir.is_dir():
                    raise ValueError(f"Project {name!r} has no data directory. Remove it from the list to continue.")
        if bd.projects.current in names:
            self.confirm_switch(values)
            self.activate(self.startup_project)
        for name in names:
            try:
                bd.projects.delete_project(name, delete_dir=delete_data)
            except (OSError, AssertionError) as error:
                raise ValueError(f"Removal stopped at Project {name!r}. Review the Project list and data directories.") from error
        return self.summary()

    def start_backup(self, context):
        from activity_browser.bwutils.project_archive import backup_project

        self.require_project(context.get("project"), context.get("revision"))
        dataset = bd.projects.dataset
        return self.jobs.start(
            "project-backup", f"Back up {dataset.name}", {"project_identity": str(dataset.id)},
            prepare=lambda folder: backup_project(folder / "project.tar", dataset, compress=False),
            snapshot=False, keep=True,
        )

    def prepare_restore(self, context):
        self.require_project(context.get("project"), context.get("revision"))
        activate = context.get("activate") is not False
        if activate:
            self.confirm_switch(context)
        return activate

    def start_restore(self, context, *, upload=None, remote=False):
        self.require_project(context.get("project"), context.get("revision"))
        name = context.get("name", "")
        if not isinstance(name, str):
            raise ValueError("Enter a valid Project name.")
        config = {
            "name": name.strip(), "activate": context.get("activate") is not False,
            "projectIdentity": str(bd.projects.dataset.id),
        }
        if remote:
            from activity_browser.bwutils.project_catalogue import BASE_URL, CATALOGUE

            config["remote"] = {"name": context.get("template"), "base": context.get("base", BASE_URL),
                                "catalogue": context.get("catalogue", CATALOGUE)}
        elif upload is None:
            template = get_templates().get(context.get("template"))
            if template is None:
                raise ValueError("Choose an existing local Project template.")
            config["template"] = str(template)
        return self.jobs.start(
            "project-restore", "Prepare Project restore", config, snapshot=False, keep=True,
            directory=bd.projects._base_data_dir,
            prepare=(lambda folder: upload(folder / "project.tar.gz")) if upload is not None else None,
        )

    def finish_restore(self, context):
        from activity_browser.bwutils.project_archive import install_project_directory

        self.require_project(context.get("project"), context.get("revision"))
        job = self.jobs.lookup(context.get("id"))
        job.collect()
        if job.kind != "project-restore" or job.state != "complete" or job.result.get("restoredProject"):
            raise ValueError("Choose a prepared Project restore in Jobs.")
        if job.project != bd.projects.current or job.result["projectIdentity"] != str(bd.projects.dataset.id):
            raise ValueError("Return to the originating Project to finish this restore.")
        activate = self.prepare_restore(context)
        name = context.get("name") or job.result["name"]
        incoming = job.path / "archive" / job.result["root"]
        restored = install_project_directory(incoming, name, job.result["metadata"])
        job.result["restoredProject"] = restored
        job.folder.cleanup()
        if activate:
            self.activate(restored)
        return self.summary()

    def templates(self):
        return template_listing(get_templates())

    def save_template(self, context):
        from activity_browser.bwutils.project_archive import backup_project

        self.require_project(context.get("project"), context.get("revision"))
        dataset = self.source_project(context)
        name = context.get("name")
        if not isinstance(name, str) or not name.strip() or any(ch in name for ch in "/\\:\n\r\0"):
            raise ValueError("Enter a template name without path separators.")
        name = name.strip()
        folder = project_template_directory()
        destination = folder / f"{name}.tar.gz"
        if destination.exists():
            raise ValueError(f"Template {name!r} already exists.")
        with TemporaryDirectory(prefix=".activity-hub-template-", dir=folder) as temporary:
            archive = Path(temporary) / destination.name
            backup_project(archive, dataset)
            archive.replace(destination)
        return {"name": name, **self.templates()}

    def source_project(self, values):
        source = values.get("sourceProject", bd.projects.current)
        self.require_publication_access(source)
        dataset = next((project for project in bd.projects if project.name == source), None)
        if dataset is None or not dataset.dir.is_dir():
            raise ValueError("Choose an existing source Project with a data directory.")
        return dataset

    def migrate_legacy(self, context):
        from activity_browser.bwutils.project_migration import (
            apply_legacy_project_updates,
            prepare_legacy_methods,
        )

        self.require_project(context.get("project"), context.get("revision"))
        if bd.projects.twofive:
            raise ValueError("This Project already uses Brightway 2.5.")
        if context.get("confirmed") is not True:
            raise ValueError(f"Confirm migration of Project {bd.projects.current!r}.")
        self.confirm_switch(context)
        prepare_legacy_methods()
        apply_legacy_project_updates()
        self.revision += 1
        self.drafts.clear()
        return self.summary()

    def require_project(self, name, revision=None):
        if name != bd.projects.current or (revision is not None and revision != self.revision):
            raise ProjectConflict("The active Project changed. Reopen the item before editing.", "project-changed")

    def publishing_inventory(self, name=None):
        job = self.jobs.publishing()
        return job is not None and job.project == (bd.projects.current if name is None else name)

    def require_publication_access(self, name=None):
        if self.publishing_inventory(name):
            raise ProjectConflict("Activity Hub is publishing an inventory to this Project. Follow the progress in Jobs.",
                                  "inventory-publication")

    def register_draft(self, values):
        self.require_project(values.get("project"), values.get("revision"))
        tab = values.get("tab")
        if not isinstance(tab, str) or not tab or len(tab) > 128:
            raise ValueError("Reload this tab before editing.")
        if values.get("dirty") is True:
            self.drafts.add(tab)
        else:
            self.drafts.discard(tab)
        return {"dirty": tab in self.drafts}

    def imports(self):
        if self.inventory_imports is None:
            from .inventory_files import InventoryImports

            self.inventory_imports = InventoryImports()
        return self.inventory_imports

    def impact_files(self):
        if self.impact_imports is None:
            from .impact_files import ImpactImports

            self.impact_imports = ImpactImports()
        return self.impact_imports

    def manage_database(self, values):
        from activity_browser.bwutils.database_operations import (
            create_database,
            delete_databases,
            duplicate_database,
            relink_database,
        )

        self.require_project(values.get("project"), values.get("revision"))
        name = values.get("name")
        operation = values.get("operation")
        if operation == "delete-many":
            if values.get("confirmed") is not True:
                raise ValueError("Confirm deletion of the selected databases.")
            delete_databases(values.get("names"))
            self.activity_cache.clear()
            return self.summary()
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Enter a database name.")
        if operation != "create" and name not in bd.databases:
            raise ValueError("Choose an existing database in the active Project.")
        match operation:
            case "create":
                create_database(name, values.get("backend", "functional_sqlite"))
            case "duplicate":
                duplicate_database(name, values.get("target"), values.get("backend", bd.Database(name).backend))
            case "process":
                bd.Database(name).process()
            case "readonly":
                bd.databases[name]["read_only"] = values.get("readOnly") is True
                bd.databases.flush()
            case "relink":
                relink_database(name, values.get("source"), values.get("target"))
            case "delete":
                if values.get("confirmed") is not True:
                    raise ValueError(f"Confirm deletion of database {name!r}.")
                delete_databases([name])
            case _:
                raise ValueError("Choose a database action.")
        self.activity_cache.clear()
        return self.summary()

    def summary(self):
        from activity_browser.bwutils.calculation_setup import calculation_setup_version

        projects = sorted(bd.projects, key=lambda project: project.name.casefold())
        return {
            "directory": str(self.directory),
            "project": bd.projects.current,
            "startupProject": self.startup_project,
            "identity": str(bd.projects.dataset.id),
            "revision": self.revision,
            "legacy": not bd.projects.twofive,
            "publishingInventory": self.publishing_inventory(),
            "projects": [project.name for project in projects],
            "projectDetails": [{
                "name": project.name,
                "version": "Brightway 2.5" if isinstance(project.data, dict) and project.data.get("25") else "Legacy",
                "directory": str(project.dir),
            } for project in projects],
            "databases": [
                {
                    "name": name,
                    "backend": metadata.get("backend", "sqlite"),
                    "readOnly": bool(metadata.get("read_only", True)),
                    "workspace": metadata.get("workspace_provenance", {}).get("Tool"),
                    "activities": metadata.get("number"),
                    "dependencies": sorted(metadata.get("depends") or []),
                    "defaultAllocation": metadata.get("default_allocation"),
                    "modified": metadata.get("modified"),
                }
                for name, metadata in sorted(bd.databases.items())
            ],
            "setups": sorted(bd.calculation_setups, key=str.casefold),
            "setupVersions": {name: calculation_setup_version(setup) for name, setup in bd.calculation_setups.items()},
            "setupCounts": {
                name: {"referenceFlows": len(setup.get("inv", [])), "impactCategories": len(setup.get("ia", []))}
                for name, setup in bd.calculation_setups.items()
            },
            "impactCategories": len(bd.methods),
        }

    def _activity_metadata(self, database, caching):
        from bw2data.backends import sqlite3_lci_db

        if database is not None and database not in bd.databases:
            raise ValueError("Choose an existing database in the active Project.")
        names = (database,) if database is not None else sorted(bd.databases)
        modified = tuple((name, bd.databases[name].get("modified")) for name in names)
        cached = self.activity_cache.get(database) if caching else None
        if cached is not None and cached.revision == modified:
            return cached
        labels = read_primary_metadata(database)
        secondary = read_secondary_metadata(sqlite3_lci_db._filepath, database,
                                            [*METADATA_STORE_SECONDARY, "classifications"])
        labels = labels.join(secondary).reset_index(drop=True)
        entry = _ActivityMetadata(modified, labels)
        if caching:
            self.activity_cache[database] = entry
        return entry

    def metadata_store(self, offset, filters, group):
        from activity_browser.bwutils.activity_metadata import metadata_store_page
        from activity_browser.bwutils.settings import Settings

        caching = Settings()["metadatastore"].get("caching_enabled", True)
        return metadata_store_page(self._activity_metadata(None, caching).labels, offset, filters, group)

    def complete_activity_search(self, database, word, context):
        from activity_browser.bwutils.settings import Settings

        preferences = Settings()["metadatastore"]
        if not preferences.get("searcher_enabled", True) or len(word) < 2:
            return {"completions": []}
        if database not in bd.databases:
            raise ValueError("Choose an existing database in the active Project.")
        metadata = self._activity_metadata(database, preferences.get("caching_enabled", True))
        index = metadata.search_index
        terms = set(index.clean_text(context).split())
        completions = index.auto_complete(index.clean_text(word), context=terms)
        return {"completions": completions[:6]}

    def activities(self, database, search="", offset=0, kind="all", group="none", *,
                   sort="name", direction="asc", details=False, provider_kinds=False, filters=None):
        from activity_browser.bwutils.activity_query import (
            activity_property_names, category_path, inventory_properties, inventory_property_values, property_amount, search_activities,
        )
        from activity_browser.bwutils.activity_metadata import column_search_pattern
        from activity_browser.bwutils.settings import Settings

        if offset < 0:
            raise ValueError("The table offset must be zero or greater.")
        sortable = ("name", "product", "location", "type", "unit", "database")
        optional = ("categories", "key", "processor")

        def valid(field):
            return isinstance(field, str) and (field in (*sortable, *optional) or (
                field.startswith("property:") and field.removeprefix("property:").strip()))

        if not valid(sort) or direction not in {"asc", "desc"}:
            raise ValueError("Choose a displayed Activity column and a sort direction.")
        if group != "none" and not valid(group):
            raise ValueError("Choose a displayed Activity column to group by.")
        filters = {} if filters is None else filters
        if not isinstance(filters, dict) or any(not valid(field) or not isinstance(term, str) for field, term in filters.items()):
            raise ValueError("Choose a displayed Activity column and a text filter.")
        patterns = {field: column_search_pattern(field, term) for field, term in filters.items() if term}
        preferences = Settings()["metadatastore"]
        labels = self._activity_metadata(database, preferences.get("caching_enabled", True)).labels
        fields = {sort, group, *patterns}
        processor_names = labels.set_index("key")["name"].to_dict() if (
            (details or "processor" in fields) and labels["processor"].notna().any()
        ) else {}
        kinds = {
            "processes": {"process", "processwithreferenceproduct", "multifunctional", "nonfunctional"},
            "products": {"product", "waste", "processwithreferenceproduct"},
            "setup-products": {*bd.labels.product_node_types, "processwithreferenceproduct"},
            "elementary": biosphere_node_types(),
        }
        if kind in kinds:
            labels = labels[labels["type"].isin(kinds[kind])]
        labels = search_activities(labels, search, database, preferences.get("searcher_enabled", True)).copy()
        product_names = labels["type"].isin({"product", "waste"}) & labels["product"].notna()
        labels.loc[product_names, "name"] = labels.loc[product_names, "product"]
        aliases = {"categories": "categoryPath", "processor": "processorName", "key": "keyLabel"}
        if details or "categories" in fields:
            labels["categoryPath"] = labels["categories"].map(category_path)
        if details or "processor" in fields:
            labels["processorName"] = labels["processor"].map(
                lambda key: processor_names.get(tuple(key)) if isinstance(key, (tuple, list)) else None
            )
        if details or "key" in fields:
            labels["keyLabel"] = labels["key"].map(lambda key: " · ".join(map(str, key)))
        columns = ["id", *sortable, "group"]
        extra_columns = {}
        if details:
            columns.extend(["categoryPath", "properties", "processorName", "keyLabel"])
            extra_columns = {"hasCategories": bool(labels["categoryPath"].notna().any()),
                             "propertyNames": sorted(activity_property_names(labels["properties"]), key=lambda name: (name.casefold(), name))}
        group_axis = ["group"]
        if group.startswith("property:"):
            property_order = inventory_property_values(labels["properties"], group.removeprefix("property:"))
            labels["group"] = property_order["label"].replace("", "Unspecified")
            labels["propertyGroupAmount"] = property_order["amount"]
            group_axis.insert(0, "propertyGroupAmount")
        elif group == "none":
            labels["group"] = ""
        else:
            labels["group"] = labels[aliases.get(group, group)].fillna("Unassigned" if group == "processor" else "Unspecified")

        for field, pattern in patterns.items():
            if field.startswith("property:"):
                values = inventory_property_values(labels["properties"], field.removeprefix("property:"))["label"]
            else:
                values = labels[aliases.get(field, field)].fillna("").astype(str)
            matches = values.str.contains(pattern)
            if field == "type":
                display = values.replace({"processwithreferenceproduct": "Process with reference product",
                                          "nonfunctional": "Nonfunctional process", "multifunctional": "Multifunctional process"})
                matches |= display.str.contains(pattern)
            labels = labels[matches]

        sort_column = aliases.get(sort, sort)
        if sort.startswith("property:"):
            sort_column = "propertyAmount"
            labels = labels.assign(propertyAmount=labels["properties"].map(
                lambda properties: property_amount(properties, sort.removeprefix("property:"))
            ))
        tie_breakers = ["id"] if sort == "name" else ["name", "id"]
        labels = labels.sort_values(
            [*group_axis, sort_column, *tie_breakers],
            ascending=[*([True] * len(group_axis)), direction == "asc", *([True] * len(tie_breakers))],
            na_position="last",
        )
        window = labels.iloc[offset:offset + 100]
        page = window[columns].copy()
        page["id"] = page["id"].astype(str)
        if details:
            page["properties"] = page["properties"].map(inventory_properties)
        if details or provider_kinds:
            from .flow_actions import provider_drag_kind

            page["providerKind"] = [provider_drag_kind(key, node_type) for key, node_type in zip(window["key"], window["type"])]
        return {
            "database": database, "offset": offset, "total": len(labels),
            "activities": page.astype(object).where(page.notna(), None).to_dict("records"),
            **extra_columns,
        }

    def activity(self, identifier):
        from activity_browser.bwutils.uncertainty import uncertainty_cell_summary

        from .activity_actions import get_activity, related_activities
        from .flow_actions import flow_direction, provider_drag_kind
        from .parameters import flow_formula_details

        activity = get_activity(identifier)
        writable = not database_is_locked(activity["database"])
        providers = {}
        flows = []
        for edge in activity.exchanges():
            key = edge["input"]
            if key not in providers:
                try:
                    provider = edge.input
                except UnknownObject:
                    provider = {"name": " / ".join(key)}
                providers[key] = (provider, provider_drag_kind(key, provider.get("type")))
            provider, provider_kind = providers[key]
            flows.append({
                "id": str(edge.id),
                "product": provider.get("reference product") or provider.get("product") or provider.get("name", ""),
                "unit": edge.get("unit") or provider.get("unit", ""),
                "type": edge.get("type", ""),
                "direction": flow_direction(edge.get("type"), edge.get("amount"), provider.get("type")),
                "providerName": provider.get("name", ""),
                "providerDatabase": key[0],
                "providerCode": key[1],
                "providerId": str(provider.id) if hasattr(provider, "id") else None,
                "providerType": provider.get("type", ""),
                "providerKind": provider_kind,
                "providerLocation": provider.get("location", ""),
                "providerCategories": provider.get("categories") or [],
                "providerProperties": provider.get("properties") or {},
                "allocationFactor": provider.get("allocation_factor") if edge.get("type") == "production" else None,
                "amount": edge.get("amount"),
                "comment": edge.get("comment") or "",
                "uncertaintySummary": uncertainty_cell_summary(edge.uncertainty, pedigree=edge.get("pedigree")),
                "uncertainty": {field: edge[field] for field in ("uncertainty type", "loc", "scale", "shape", "minimum", "maximum")
                                if isinstance(edge.get(field), (int, float)) and isfinite(edge[field])},
                "negative": bool(edge.get("negative", False)),
                "pedigree": edge.get("pedigree"),
                "functional": edge.get("type") == "production" and provider.get("processor") == activity.key,
                "editable": writable and not bool(edge.get("formula")),
                **flow_formula_details(edge),
            })
        return {
            "id": str(activity.id), "name": activity.get("name", ""),
            "database": activity["database"], "code": activity["code"], "location": activity.get("location", ""),
            "unit": activity.get("unit", ""), "description": activity.get("comment", ""),
            "type": activity.get("type", ""), "referenceProduct": activity.get("reference product", ""),
            "categories": activity.get("categories") or [], "classifications": activity.get("classifications") or [],
            "project": bd.projects.current, "revision": self.revision,
            "readOnly": not writable, "flows": flows, **related_activities(activity),
        }

    def manage_activity(self, values):
        from .activity_actions import (
            activity_selection,
            copy_activity,
            copy_selected_processes,
            create_activity,
            delete_activity,
            delete_activity_selection,
            delete_impact,
            edit_activity,
            edit_activity_data,
            get_activity,
            require_writable,
        )

        self.require_project(values.get("project"), values.get("revision"))
        operation = values.get("operation")
        if operation in {"open-selected", "copy-inventory", "copy-selected-sdf"}:
            return activity_selection(values)
        if operation == "copy-selection-review":
            return copy_selected_processes(values, review=True)
        if operation == "copy-selection":
            result = copy_selected_processes(values)
            self.activity_cache.clear()
            return result
        if operation == "delete-selection-review":
            return delete_activity_selection(values, preview=True)
        if operation == "delete-selection":
            result = delete_activity_selection(values)
            self.activity_cache.clear()
            return result
        if operation == "create":
            result = create_activity(values)
        else:
            node = get_activity(values.get("id"))
            match operation:
                case "copy":
                    result = copy_activity(node, values.get("destination", node.key[0]))
                case "edit":
                    require_writable(node.key[0])
                    result = edit_activity(node, values)
                case "edit-data":
                    require_writable(node.key[0])
                    edit_activity_data(node, values)
                    self.activity_cache.pop(node.key[0], None)
                    self.activity_cache.pop(None, None)
                    return {"saved": True}
                case "delete-review":
                    return delete_impact(node)
                case "delete":
                    require_writable(node.key[0])
                    if values.get("confirmed") is not True:
                        raise ValueError(f"Confirm deletion of {node.get('name', 'the Activity')!r}.")
                    result = delete_activity(node)
                    self.activity_cache.clear()
                    return {**result, "deleted": True, "database": node.key[0]}
                case _:
                    raise ValueError("Choose an Activity action.")
        self.activity_cache.clear()
        return self.activity(result.id)

    def edit_flow(self, values):
        from .flow_actions import flow_direction

        self.require_project(values.get("project"), values.get("revision"))
        amount = values.get("amount")
        if type(amount) not in (int, float) or not isfinite(amount):
            raise ValueError("Enter a finite number for the flow amount.")
        try:
            activity = bd.get_node(id=int(values["activity"]))
        except (KeyError, TypeError, UnknownObject) as error:
            raise ValueError("This Activity no longer exists in the active Project.") from error
        if database_is_locked(activity["database"]):
            raise ValueError("This database is read-only.")
        edge = next((edge for edge in activity.exchanges() if str(edge.id) == values.get("flow")), None)
        if edge is None:
            raise ValueError("The selected flow does not belong to this Activity.")
        if edge.get("formula"):
            raise ValueError("This flow amount is controlled by a formula.")
        if "previous" in values and values["previous"] != edge.get("amount"):
            raise ValueError("The flow changed in another view. Reload its current amount.")
        edge["amount"] = amount
        edge.save()
        self.activity_cache.pop(activity["database"], None)
        self.activity_cache.pop(None, None)
        try:
            provider_type = edge.input.get("type")
        except UnknownObject:
            provider_type = None
        return {"id": str(edge.id), "amount": edge["amount"],
                "direction": flow_direction(edge.get("type"), edge["amount"], provider_type)}

    def calculate(self, values):
        from .setups import existing, version

        self.require_project(values.get("project"), values.get("revision"))
        name = values.get("setup")
        expected_version = values.get("version")
        if expected_version is not None and expected_version != version(existing(name)):
            raise ProjectConflict("This calculation setup changed. Reopen it before calculating.", "setup-changed")
        return self.jobs.start_calculation(name, values.get("mode"), expected_version=expected_version)

    def outputs(self):
        from activity_browser.bwutils.workspace_outputs import open_records

        records = []
        for output in open_records(bd.projects.dir):
            missing = output.missing
            if output.database:
                expected = output.provenance.get("Database identity")
                observed = bd.databases.get(output.database, {}).get("workspace_output_id")
                missing = not expected or expected != observed
            records.append({
                "id": output.record_id, "title": output.title, "workspace": output.workspace,
                "kind": output.kind, "version": output.version, "project": output.project,
                "provenance": output.provenance, "database": output.database, "missing": missing,
                "file": bool(output.artifact), "package": output.kind.endswith("package"),
            })
        return {"outputs": records}

    def output_record(self, identifier, *, require_file=False):
        from activity_browser.bwutils.workspace_outputs import (
            file_identity,
            open_records,
        )

        output = next((entry for entry in open_records(bd.projects.dir) if entry.record_id == identifier), None)
        if output is None:
            raise ValueError("Open the Project that produced this output.")
        if require_file:
            if not output.artifact or output.missing:
                raise ValueError("This output file is unavailable. Relink the original file.")
            if output.digest and file_identity(output.artifact) != output.digest:
                raise ValueError("This file does not match the saved output.")
        return output

    def open_output(self, identifier):
        import json
        from activity_browser.bwutils.workspace_outputs import pathways_chart_state

        output = self.output_record(identifier, require_file=True)
        path = Path(output.artifact)
        if path.suffix.lower() != ".json":
            raise ValueError("Open this file through the package workspace or download it from Project outputs.")
        result = json.loads(path.read_text(encoding="utf-8"))
        chart = ({"chartState": pathways_chart_state(bd.projects.dir, output)}
                 if output.workspace == "Pathways" and output.kind in {"Assessment", "Assessment attempt"}
                 and isinstance(result, dict) and result.get("assessment") else {})
        return {"workspace": output.workspace, "title": output.title, "version": output.version,
                "project": output.project, "kind": output.kind,
                "provenance": output.provenance, "result": result, **chart}

    def relink_output(self, identifier, receive):
        from activity_browser.bwutils.workspace_outputs import (
            file_identity,
            relink_output,
        )

        from .workspaces import save_artifact

        output = self.output_record(identifier)
        if not output.artifact or not output.digest:
            raise ValueError("This record does not have an original output file.")
        with TemporaryDirectory(prefix="activity-hub-output-") as temporary:
            path = Path(temporary) / "replacement"
            receive(path)
            if file_identity(path) != output.digest:
                raise ValueError("This file does not match the original output.")
            artifact = save_artifact(bd.projects.dir, path, Path(output.artifact).name)
            relink_output(bd.projects.dir, output, artifact)
        return self.outputs()


    def register_output(self, identifier, name, receive):
        import json
        from zipfile import BadZipFile

        from activity_browser.bwutils.workspace_outputs import record_output
        from activity_browser.bwutils.workspace_packages import inspect_package

        from .workspaces import save_artifact

        original = self.output_record(identifier)
        if not original.artifact:
            raise ValueError("Choose a file-backed output to use as the registration type.")
        filename = Path(name or "").name
        suffix = ".zip" if original.kind.endswith("package") else Path(original.artifact).suffix.lower()
        if Path(filename).suffix.lower() != suffix:
            raise ValueError(f"Choose a {suffix} file for this output type.")
        with TemporaryDirectory(prefix="activity-hub-output-") as temporary:
            path = Path(temporary) / f"output{suffix}"
            receive(path)
            if suffix == ".zip":
                try:
                    kind = inspect_package(path)["kind"]
                except BadZipFile as error:
                    raise ValueError("Choose a readable scenario ZIP package.") from error
                if kind != original.workspace:
                    raise ValueError(f"Choose a package for {original.workspace}.")
            elif suffix == ".parquet":
                import pyarrow.parquet as pq

                pq.read_metadata(path)
            else:
                data = json.loads(path.read_text(encoding="utf-8"))
                field = {"Import receipt": "root_version_ids"}.get(original.kind, "results" if original.workspace == "edges" else "tables")
                if not isinstance(data, dict) or not isinstance(data.get(field), list):
                    raise ValueError(f"Choose a readable {original.workspace} result file.")
            saved = save_artifact(bd.projects.dir, path, f"output{suffix}")
            output = record_output(bd.projects.dir, title=Path(filename).stem, workspace=original.workspace,
                                   kind=original.kind, project_name=bd.projects.current, version="External",
                                   provenance={"Registration": "External file"}, artifact=saved)
        return {"id": output.record_id}
