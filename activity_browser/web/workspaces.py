"""Run local Activity Hub tools and record their originating Project outputs."""

from dataclasses import asdict
import json
from pathlib import Path
from shutil import copy2
from tempfile import NamedTemporaryFile
from uuid import uuid4

import bw2data as bd

from activity_browser.bwutils.activity_metadata import activity_labels
from activity_browser.bwutils.commontasks import get_fu_label, refresh_node, refresh_node_or_none
from activity_browser.bwutils.lca_inputs import demand_as_product_ids
from activity_browser.bwutils.workspace_outputs import file_identity, record_output
from activity_browser.bwutils.workspace_publication import (
    SourceDatabaseChanged,
    database_revisions,
    publish_databases,
    source_databases_changed,
)
from activity_browser.bwutils.workspace_resources import WORKSPACE_RESOURCES

from .setups import demand_from_rows, details

RUNTIMES = {"edges", "clic", "premise", "trails", "pathways", "shrecc"}
CLIC_SEARCH_FIELDS = {
    "name", "reference_product", "location", "unit", "author", "project", "keyword",
    "classification_node", "publication_year", "inventory_reference_year",
}
CLIC_FILTER_COLUMNS = {"name", "location", "semantic_version", "id"}
CLIC_SORT_ORDERS = {"name_asc", "name_desc", "newest", "oldest"}


def clic_catalogue_criteria(values):
    fields = values.get("fields", {})
    filters = values.get("column_filters", {})
    sort = values.get("sort", "name_asc")
    if not isinstance(fields, dict) or any(key not in CLIC_SEARCH_FIELDS or not isinstance(term, str)
                                         for key, term in fields.items()):
        raise ValueError("Choose supported CLIC search fields.")
    if not isinstance(filters, dict) or any(
        key not in CLIC_FILTER_COLUMNS or not isinstance(rule, list) or len(rule) != 2
        or not isinstance(rule[0], str) or not isinstance(rule[1], bool) for key, rule in filters.items()
    ):
        raise ValueError("Choose valid CLIC catalogue filters.")
    if not isinstance(sort, str) or sort not in CLIC_SORT_ORDERS:
        raise ValueError("Choose a CLIC catalogue sort order.")
    terms = {key: term.strip() for key, term in fields.items() if term.strip()}
    for key in ("publication_year", "inventory_reference_year"):
        if key not in terms:
            continue
        year = terms[key].lstrip("0")
        if not year.isascii() or not year.isdecimal() or len(year) > 4:
            raise ValueError("Enter a year between 1 and 9999.")
    return {"fields": terms, "sort": sort,
            "column_filters": {key: [term.strip(), exclude] for key, (term, exclude) in filters.items() if term.strip()},
            "exclude_noncommercial": values.get("exclude_noncommercial") is True}


def info():
    return {"workspaces": [{"name": name, **asdict(item), "installed": item.installed_version()} for name, item in WORKSPACE_RESOURCES.items()]}


def probe(queue, tool):
    if tool not in RUNTIMES:
        raise ValueError("Choose an available Activity Hub workspace.")
    return queue.start("workspace", f"Check {tool}", {"tool": tool, "operation": "probe"}, snapshot=False)


def capture_edges(session, name, *, expected_version=None, reference=None):
    if reference is None:
        demands = details(name, expected_version=expected_version)["demands"]
    else:
        if name is not None or not isinstance(reference, dict):
            raise ValueError("Choose either a calculation setup or a one-off reference flow.")
        demand = demand_from_rows([reference])
        (key, amount), = demand.items()
        item = activity_labels([key])[key]
        entry = {field: item[field] or "" for field in ("name", "database", "product", "location", "unit", "type")}
        entry.update(id=str(item["id"]), amount=amount)
        demands = [{"active": True, "entries": [entry]}]
    rows = []
    for index, row in enumerate(demands):
        if not row["active"]:
            continue
        captured = {"index": index, "label": f"Row {index + 1}", "entries": row["entries"], "error": ""}
        try:
            nodes = [(refresh_node(int(entry["id"])), entry["amount"]) for entry in row["entries"] if entry["id"]]
            if not nodes or len(nodes) != len(row["entries"]):
                raise ValueError("The row needs existing providers.")
            for node, _ in nodes:
                products = getattr(node, "products", None)
                if callable(products) and len(products()) > 1:
                    raise ValueError("Choose the specific product or waste of a multifunctional process.")
            captured["label"] += " · " + " + ".join(get_fu_label(node, amount) for node, amount in nodes)
            captured["demand"] = list(demand_as_product_ids(dict(nodes)).items())
        except (ValueError, bd.errors.UnknownObject) as error:
            captured["error"] = str(error)
        rows.append(captured)
    if not rows:
        raise ValueError("Choose a calculation setup with active reference flows.")
    identifier = remember_handoff(session, {"kind": "edges", "setup": name, "rows": rows})
    return captured_edges(session, identifier)


def _revalidate_edges_rows(rows):
    named_ids = {int(entry["id"]) for row in rows if not row["error"] for entry in row["entries"]}
    demand_ids = {identifier for row in rows if not row["error"] for identifier, _ in row["demand"]}
    missing = {identifier for identifier in named_ids | demand_ids if refresh_node_or_none(identifier) is None}
    if not missing:
        return rows

    checked = []
    for row in rows:
        if not row["error"]:
            providers = [entry for entry in row["entries"] if int(entry["id"]) in missing]
            if providers:
                names = ", ".join(entry["name"] or entry["product"] or entry["id"] for entry in providers)
                row = {**row, "error": f"Captured providers no longer exist ({names}).",
                       "missingProviderIds": [entry["id"] for entry in providers]}
            elif any(identifier in missing for identifier, _ in row["demand"]):
                row = {**row, "error": "The product or waste behind the captured provider no longer exists."}
        checked.append(row)
    return checked


def captured_edges(session, identifier):
    handoff = get_handoff(session, identifier, "edges")
    if handoff is None:
        raise ValueError("This captured edges handoff is no longer available in the current Project session.")
    rows = [
        {key: row[key] for key in ("index", "label", "entries", "error", "missingProviderIds") if key in row}
        for row in _revalidate_edges_rows(handoff["rows"])
    ]
    return {"id": identifier, "setup": handoff["setup"], "rows": rows}


def start_edges(session, values, upload=None):
    from .project import ProjectConflict

    handoff = get_handoff(session, values.get("handoff"), "edges")
    if handoff is None:
        raise ValueError("Capture and review the reference flows first.")
    selection = values.get("rows", [])
    if (not isinstance(selection, list) or any(type(index) is not int for index in selection)
            or not set(selection) <= {row["index"] for row in handoff["rows"]}):
        raise TypeError("Choose reference-flow rows for the assessment.")
    rows = _revalidate_edges_rows([row for row in handoff["rows"] if row["index"] in selection])
    if any(row["error"] for row in rows):
        raise ProjectConflict("Review the unresolved reference-flow rows before running.", "edges-unresolved-providers")
    if not rows or values.get("reviewed") is not True:
        raise ValueError("Review the selected providers before starting the assessment.")
    project_dir = Path(bd.projects.dir)
    project_record = bd.projects.dataset.id
    title = handoff["setup"] or "One-off reference flow"
    request = {"tool": "edges", "operation": "run", "rows": rows}
    method_name = values.get("filename", "Regionalized method")
    if upload is None:
        readiness = session.jobs.lookup(values.get("probe"))
        readiness.collect()
        method_index = values.get("method")
        methods = (readiness.result or {}).get("methods", [])
        if type(method_index) is not int or not 0 <= method_index < len(methods):
            raise ValueError("Choose a characterization method from the readiness check.")
        method_name, source = methods[method_index]

    def prepare(folder):
        path = folder / "characterization.json"
        if upload is None:
            copy2(source, path)
        else:
            upload(path)
        request["method"] = str(path)
        request["method sha256"] = file_identity(path)

    def finalize(project_name, _folder, result):
        from bw2data.project import ProjectDataset

        if not ProjectDataset.get_or_none(id=project_record, name=project_name):
            raise ValueError("The originating Project was removed during the assessment.")
        result["method"] = method_name
        source = {"Calculation setup": handoff["setup"]} if handoff["setup"] else {"Input source": title}
        record = record_output(project_dir, title=f"{title} · edges", workspace="edges", kind="Regionalized assessment",
                               version=result["version"], project_name=project_name, result=result,
                               provenance={**source, "Characterization method": method_name,
                                           "Method SHA-256": request["method sha256"],
                                           "Reference flows": [{"label": row["label"], "entries": row["entries"]} for row in rows]})
        result["output"] = record.record_id

    return session.jobs.start("workspace", f"edges · {title}", request, prepare=prepare, finalize=finalize)


def pending_clic():
    from activity_browser.bwutils.clic_core.pending import pending_exports

    return pending_exports(Path(bd.projects.dir) / "activity_browser" / "clic-pending-exports.json")


def _clic_draft_path():
    return Path(bd.projects.dir) / "activity_browser" / "clic-catalogue.json"


def clic_draft():
    draft = {"search": None, "versions": [], "comparison": []}
    try:
        draft.update(json.loads(_clic_draft_path().read_text(encoding="utf-8")))
    except FileNotFoundError:
        pass
    return draft


def _edit_clic_draft(operation, values):
    from activity_browser.bwutils.clic_core.client import MAX_EXPORT_VERSIONS, has_noncommercial_license

    draft = clic_draft()
    versions = draft["versions"]
    removed = 0
    if operation == "save-search":
        draft["search"] = clic_catalogue_criteria(values)
        if draft["search"]["exclude_noncommercial"]:
            draft["versions"] = [item for item in versions if not has_noncommercial_license(item)]
            removed = len(versions) - len(draft["versions"])
    elif operation in {"select-version", "compare-version"}:
        item = values.get("version")
        if not isinstance(item, dict) or type(item.get("id")) is not int or item["id"] < 1:
            raise ValueError("Choose an exact published CLIC version.")
        identity = {
            key: item[key] for key in ("name", "dataset_slug", "semantic_version")
            if isinstance(item.get(key), str)
        }
        record = {"id": item["id"], **identity}
        if operation == "compare-version":
            chosen = draft["comparison"]
            if all(saved["id"] != item["id"] for saved in chosen):
                if len(chosen) >= 3:
                    raise ValueError("Remove a version before adding another to the comparison.")
                chosen.append(record)
        else:
            _select_clic_version(draft, item, record, MAX_EXPORT_VERSIONS, has_noncommercial_license)
    elif operation == "remove-version":
        draft["versions"] = [item for item in versions if item["id"] != values.get("id")]
    elif operation == "clear-selection":
        draft["versions"] = []
    elif operation == "remove-comparison-version":
        draft["comparison"] = [item for item in draft["comparison"] if item["id"] != values.get("id")]
    path = _clic_draft_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(draft, stream, ensure_ascii=False)
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    return {**draft, "removed": removed}


def _select_clic_version(draft, item, record, limit, is_noncommercial):
    if item.get("downloads_available") is not True:
        raise ValueError("This version is unavailable to download.")
    for key in ("selected_license", "selected_license_label"):
        if isinstance(item.get(key), str):
            record[key] = item[key]
    record.update(downloads_available=True, noncommercial=is_noncommercial(record))
    if (draft["search"] or {}).get("exclude_noncommercial") and record["noncommercial"]:
        raise ValueError("This version is excluded by the license filter.")
    versions = draft["versions"]
    if all(saved["id"] != record["id"] for saved in versions):
        if len(versions) >= limit:
            raise ValueError(f"Select up to {limit} published versions for one export.")
        versions.append(record)


def list_clic():
    from activity_browser.bwutils.clic_core.background import background_options
    from activity_browser.bwutils.clic_core.records import imported_versions

    options, issues = background_options()
    return {
        "draft": clic_draft(),
        "backgrounds": options,
        "background_issues": issues,
        "imported": imported_versions(),
        "pending": [{
            "id": item.identifier, "versions": item.plan.versions, "target": item.plan.target,
            "technosphere": item.plan.technosphere, "biosphere": item.plan.biosphere,
        } for item in pending_clic()],
    }


def require_clic_background(technosphere, biosphere):
    if technosphere == biosphere or any(
        not isinstance(name, str) or name not in bd.databases or bd.Database(name).backend != "sqlite"
        for name in (technosphere, biosphere)
    ):
        raise ValueError("Choose distinct classic SQLite technosphere and biosphere databases.")


def validate_clic_background(values):
    from activity_browser.bwutils.clic_core.background import BackgroundCompatibilityError, choose_target

    tech, bio, version, model = (values.get(key) for key in ("technosphere", "biosphere", "ecoinvent_version", "system_model"))
    require_clic_background(tech, bio)
    if not isinstance(version, str) or not isinstance(model, str):
        raise ValueError("Enter the ecoinvent release and select its system model.")
    try:
        return {"target": choose_target(tech, bio, version, model)}
    except BackgroundCompatibilityError as error:
        return {"error": str(error), "field": error.field}


def start_clic(session, values):
    operation = values.get("operation")
    if operation in {"save-search", "select-version", "remove-version", "clear-selection",
                     "compare-version", "remove-comparison-version"}:
        return _edit_clic_draft(operation, values)
    if operation in {"remember-token", "forget-token"}:
        return manage_clic_token(operation, values.get("token"))
    if operation == "validate-background":
        return validate_clic_background(values)
    if operation == "catalogue":
        page = values.get("page", 1)
        if type(page) is not int or page < 1:
            raise ValueError("Choose a valid CLIC catalogue page.")
        if "fields" in values:
            return session.jobs.start("workspace", "CLIC catalogue", {"tool": "clic", "operation": "search",
                                      "page": page, **clic_catalogue_criteria(values)}, snapshot=False)
        field = values.get("field", "name")
        direction = values.get("direction", 1)
        filters = values.get("column_filters", {})
        if not isinstance(field, str) or field not in CLIC_SEARCH_FIELDS:
            raise ValueError("Choose a supported CLIC search field.")
        if type(direction) is not int or direction not in (-1, 1):
            raise ValueError("Choose a valid CLIC page direction.")
        if not isinstance(filters, dict) or any(
            key not in CLIC_FILTER_COLUMNS or not isinstance(rule, list) or len(rule) != 2
            or not isinstance(rule[0], str) or not isinstance(rule[1], bool)
            for key, rule in filters.items()
        ):
            raise ValueError("Choose valid CLIC catalogue filters.")
        return session.jobs.start("workspace", "CLIC catalogue", {"tool": "clic", "operation": "catalogue",
                                  "query": str(values.get("query", "")).strip(), "page": page, "field": field,
                                  "direction": direction, "column_filters": filters,
                                  "exclude_noncommercial": values.get("exclude_noncommercial") is True}, snapshot=False)
    if operation == "version":
        return session.jobs.start("workspace", "CLIC published version", {"tool": "clic", "operation": "version",
                                  "url": values.get("url", "")}, snapshot=False)
    if operation == "dataset-versions":
        slug = values.get("slug")
        if not isinstance(slug, str) or not slug or len(slug) > 300:
            raise ValueError("Choose a CLIC dataset to preview.")
        return session.jobs.start("workspace", "CLIC dataset preview", {"tool": "clic", "operation": operation,
                                  "slug": slug}, snapshot=False)
    if operation == "check-versions":
        from activity_browser.bwutils.clic_core.client import MAX_EXPORT_VERSIONS

        ids = values.get("ids")
        if not isinstance(ids, list) or not 1 <= len(ids) <= MAX_EXPORT_VERSIONS or any(type(i) is not int or i < 1 for i in ids):
            raise ValueError("Choose exact published CLIC versions to check.")
        return session.jobs.start("workspace", "Check CLIC versions", {"tool": "clic", "operation": operation,
                                  "ids": list(dict.fromkeys(ids))}, snapshot=False)
    if operation not in {"export", "resume"}:
        raise ValueError("Choose a CLIC action.")
    session.jobs.collect()
    if any(job.project == bd.projects.current and job.setup == "CLIC export" and job.state == "running" for job in session.jobs.jobs.values()):
        raise ValueError("A CLIC export is already running in this Project.")
    token = values.get("token", "")
    if not isinstance(token, str):
        raise ValueError("Enter your CLIC export token.")
    token = token.strip()
    if not token and values.get("use_saved_token") is True:
        from keyring.errors import KeyringError
        from activity_browser.bwutils.clic_core.credentials import load_token

        try:
            token = load_token()
        except (KeyringError, OSError, RuntimeError):
            raise ValueError("Could not read the system credential store. Enter your CLIC token to continue.") from None
        if not token:
            raise ValueError("No saved CLIC token was found in the system credential store.")
    if not token:
        raise ValueError("Enter your CLIC export token.")
    config = {"tool": "clic", "operation": "export", "token": token, "staged_name": f"hub_clic_{uuid4().hex}"}
    if operation == "resume":
        identifier = values.get("pending")
        item = next((item for item in pending_clic() if item.identifier == identifier), None)
        if item is None:
            raise ValueError("This CLIC export is no longer pending. Choose an export from the current list.")
        config.update(versions=item.plan.versions, technosphere=item.plan.technosphere, biosphere=item.plan.biosphere,
                      ecoinvent_version=item.plan.target["version"], system_model=item.plan.target["system_model"], status_url=item.status_url)
    else:
        config.update({key: values.get(key) for key in ("versions", "technosphere", "biosphere", "ecoinvent_version", "system_model")})
        if values.get("use_selection") is True:
            draft = clic_draft()
            supplied = config["versions"]
            if supplied != [item["id"] for item in draft["versions"]]:
                raise ValueError("The CLIC selection changed. Review the current selection before exporting.")
            config["versions"] = draft["versions"]
            config["validate_versions"] = True
            config["exclude_noncommercial"] = (draft["search"] or {}).get("exclude_noncommercial", False)
    versions = config["versions"]
    if not isinstance(versions, list) or not versions or any(not isinstance(item, dict) or type(item.get("id")) is not int for item in versions):
        raise ValueError("Choose exact published CLIC versions.")
    tech, bio = config["technosphere"], config["biosphere"]
    require_clic_background(tech, bio)
    project_dir = Path(bd.projects.dir)
    revisions = database_revisions((tech, bio))
    pending_file = project_dir / "activity_browser" / "clic-pending-exports.json"
    pending_file.parent.mkdir(parents=True, exist_ok=True)
    config["pending_file"] = str(pending_file)

    def finalize(_project, _folder, result):
        result["workspace"] = "CLIC"
        result["backgroundRevisions"] = revisions
        result["projectID"] = project_id

    project_id = bd.projects.dataset.id
    return session.jobs.start("workspace", "CLIC export", config, finalize=finalize, keep=True)


def manage_clic_token(operation, token):
    from keyring.errors import KeyringError, PasswordDeleteError
    from activity_browser.bwutils.clic_core.credentials import delete_token, save_token

    if operation == "remember-token":
        if not isinstance(token, str) or not token.strip():
            raise ValueError("Enter a CLIC token before saving it.")
        try:
            save_token(token.strip())
        except (KeyringError, OSError, RuntimeError):
            raise ValueError("Could not save the token in the system credential store.") from None
        return {"saved": True}
    try:
        delete_token()
    except PasswordDeleteError:
        # Keyring providers can report a missing credential as a delete error.
        from activity_browser.bwutils.clic_core.credentials import load_token

        try:
            if load_token():
                raise ValueError("Could not remove the saved CLIC token.")
        except (KeyringError, OSError, RuntimeError):
            raise ValueError("Could not read the system credential store.") from None
    except (KeyringError, OSError, RuntimeError):
        raise ValueError("Could not remove the saved CLIC token.") from None
    return {"saved": False}


def existing_clic(receipt):
    keys = ("root_version_ids", "target", "technosphere_database", "biosphere_database")
    for name, metadata in bd.databases.items():
        imported = metadata.get("clic_import", {})
        if imported.get("completed_at") and metadata.get("number") and all(imported.get(key) == receipt.get(key) for key in keys):
            database = bd.Database(name)
            roots = {member["code"] for member in imported["activities"] if member["role"] == "selected"}
            if roots and all((name, code) in database for code in roots):
                return name
    return None


def clic_job_details(result):
    if result.get("workspace") != "CLIC" or not result.get("receipt"):
        return result
    in_origin = result.get("projectID") == bd.projects.dataset.id
    matching = existing_clic(result["receipt"]) if in_origin else None
    published = result.get("published_clic")
    destination = None
    if in_origin and matching and published:
        name, identifier = published
        if bd.databases.get(name, {}).get("workspace_output_id") == identifier:
            destination = name
    background_changed = in_origin and source_databases_changed(result["backgroundRevisions"])
    return {**result, "existing": matching, "publishedDatabase": destination, "backgroundChanged": background_changed}


def publish_inventories(session, values):
    from .project import ProjectConflict

    job = session.jobs.lookup(values.get("id"))
    job.collect()
    result = job.result or {}
    staged = result.get("databases", [])
    if job.state != "complete" or job.project != bd.projects.current or result.get("projectID") != bd.projects.dataset.id or not staged:
        raise ValueError("Return to the Project that prepared a reviewed inventory.")
    if result.get("issues"):
        raise ValueError("Resolve outstanding issues before publishing the inventory.")
    names = values.get("names")
    if not isinstance(names, list) or len(names) != len(staged) or not all(isinstance(name, str) and name.strip() for name in names):
        raise ValueError("Give every inventory a unique destination database name.")
    names = [name.strip() for name in names]
    workspace = result["workspace"]
    if workspace == "CLIC" and result.get("receipt"):
        matching = existing_clic(result["receipt"])
        copy_of = values.get("copy_of")
        if matching != copy_of:
            message = (f"This CLIC inventory is already published as {matching}. Open it or use Publish a separate copy."
                       if matching else "The matching CLIC import changed. Reopen the review to publish the inventory.")
            raise ProjectConflict(message, "clic-inventory-already-published")
    provenance = result.get("provenance") or {"CLIC receipt": result.get("receipt")}
    try:
        published = publish_databases(Path(bd.projects.dir), staged, names, result["backgroundRevisions"], provenance)
    except SourceDatabaseChanged as error:
        if workspace == "CLIC":
            raise ProjectConflict(str(error), "clic-background-changed") from error
        raise
    for name, identity in published:
        receipt = bd.databases[name].get("clic_import") if result.get("receipt") else None
        output_provenance = {**provenance, "CLIC receipt": receipt} if receipt else provenance
        record_output(bd.projects.dir, title=name, workspace=workspace, kind="Database", version=result["version"],
                      project_name=bd.projects.current, database=name, provenance={**output_provenance, "Database identity": identity})
        if receipt:
            record_output(bd.projects.dir, title=f"{name} · Import receipt", workspace=workspace,
                          kind="Import receipt", version=result["version"], project_name=bd.projects.current,
                          result=receipt, provenance=output_provenance)
            if workspace == "CLIC":
                result["published_clic"] = (name, identity)
    session.activity_cache.clear()
    return {"databases": names, "project": session.summary()}


def save_artifact(project, source, filename):
    folder = Path(project) / "activity_browser" / "workspace_artifacts" / uuid4().hex
    folder.mkdir(parents=True)
    target = folder / filename
    copy2(source, target)
    return target


def origin():
    from bw2data.project import ProjectDataset

    directory = Path(bd.projects.dir)
    project_id = bd.projects.dataset.id

    def require(name):
        if not ProjectDataset.get_or_none(id=project_id, name=name):
            raise ValueError("The originating Project was removed during the job.")
        return directory

    return project_id, require


def prepared_inventory(result, project_id, workspace, provenance, revisions, suggestion):
    result.update(workspace=workspace, provenance=provenance, backgroundRevisions=revisions,
                  projectID=project_id, suggestion=suggestion)


def selected_databases(*names):
    if any(not isinstance(name, str) or name not in bd.databases for name in names):
        raise ValueError("Choose existing databases from the current Project.")
    return database_revisions(names)


def words(value):
    return list(dict.fromkeys(item.strip() for item in str(value).split(",") if item.strip()))


def years_from(value):
    try:
        years = [int(year) for year in words(value)]
    except ValueError as error:
        raise ValueError("Enter whole years separated by commas.") from error
    if not years:
        raise ValueError("Enter at least one year.")
    return years


def start_premise(session, values):
    operation = values.get("operation")
    if operation not in {"database", "trails", "pathways"}:
        raise ValueError("Choose a Premise output type.")
    source, bio = values.get("source"), values.get("biosphere")
    revisions = selected_databases(source, bio)
    years = years_from(values.get("years", ""))
    model, pathway, version = (str(values.get(key, "")).strip() for key in ("model", "pathway", "source_version"))
    system_model = values.get("system_model")
    if source == bio or not all((model, pathway, version)) or system_model not in {"cutoff", "consequential", "EN15804"}:
        raise ValueError("Choose distinct source and biosphere inventories and enter the source release, system model, IAM model, and pathway.")
    if operation == "database" and len(years) != 1:
        raise ValueError("Select one scenario year for a Brightway database.")
    settings = {"source": source, "biosphere": bio, "source_version": version, "system_model": system_model,
                "model": model, "pathway": pathway, "years": years, "sectors": words(values.get("sectors", ""))}
    if folder := str(values.get("iam_folder") or "").strip():
        path = Path(folder).expanduser().resolve()
        if not path.is_dir():
            raise ValueError("Choose an existing folder containing the Premise IAM scenario files.")
        settings["iam_folder"] = str(path)
    provenance = {"Tool": "Premise", "Source database": source, **settings}
    suggestion = f"{model} · {pathway} · {', '.join(map(str, years))}"
    project_id, require_origin = origin()

    def finalize(project, _folder, result):
        directory = require_origin(project)
        if operation == "database":
            prepared_inventory(result, project_id, "Premise", provenance, revisions, suggestion)
            return
        kind = result["summary"]["kind"]
        path = save_artifact(directory, result.pop("package"), f"{kind.lower()}.zip")
        output = record_output(directory, title=f"{suggestion} · {kind}", workspace=kind, kind=f"{kind} package",
                               version=result["version"], project_name=project, provenance=provenance, artifact=path)
        result.update(output=output.record_id, packageKind=kind, workspace="Premise", release=version)

    config = {"tool": "premise", "operation": operation, **settings, "staged_name": f"hub_premise_{uuid4().hex}"}
    return session.jobs.start("workspace", f"Premise · {suggestion}", config, finalize=finalize, keep=operation == "database")


def copy_setup(session, values):
    from collections import defaultdict
    from copy import deepcopy

    from activity_browser.bwutils.workspace_providers import (
        depends_on_background,
        node_for_key,
        provider_identity,
    )

    operation = values.get("operation")
    if operation == "review":
        setup_name, target = values.get("setup"), values.get("target")
        setup = deepcopy(bd.calculation_setups[setup_name])
        source = bd.databases[target].get("workspace_provenance", {}).get("Source database")
        if not source or bd.databases[target]["workspace_provenance"].get("Tool") != "Premise":
            raise ValueError("Choose a published Premise background.")
        candidates = defaultdict(list)
        for node in bd.Database(target):
            candidates[provider_identity(node)].append(node)
        rows = []
        original = []
        for index, demand in enumerate(setup["inv"]):
            for key, amount in demand.items():
                node = node_for_key(key)
                original.append((index, key, amount))
                matches = candidates[provider_identity(node)]
                choices = [node, *matches]
                rows.append({
                    "index": index + 1, "label": get_fu_label(node, amount), "key": list(node.key),
                    "selected": 1 if len(matches) == 1 else 0, "options": [{
                        "key": list(candidate.key), "label": " / ".join(candidate.key),
                        "originalBackground": depends_on_background(candidate, source, target),
                    } for candidate in choices],
                })
        token = remember_handoff(session, {"kind": "setup-copy", "target": target, "source": source, "setup": setup, "original": original})
        return {"id": token, "rows": rows, "name": f"{setup_name} · {target}"}
    if operation != "copy":
        raise ValueError("Review the scenario providers before creating a copy.")
    capture = get_handoff(session, values.get("id"), "setup-copy") or {}
    name = str(values.get("name", "")).strip()
    choices = values.get("providers")
    original = capture.get("original", [])
    if capture.get("kind") != "setup-copy" or not name or name in bd.calculation_setups:
        raise ValueError("Give the reviewed copy a new setup name in the originating Project.")
    if not isinstance(choices, list) or len(choices) != len(original):
        raise ValueError("Choose a provider for each original reference flow.")
    setup = deepcopy(capture["setup"])
    demands = [defaultdict(float) for _ in setup["inv"]]
    links = 0
    for (row, key, amount), replacement in zip(original, choices, strict=True):
        if not isinstance(replacement, list) or len(replacement) != 2 or not all(isinstance(item, str) for item in replacement):
            raise ValueError("Enter a replacement provider as database/code.")
        node = node_for_key(tuple(replacement))
        if provider_identity(node)[1:] != provider_identity(node_for_key(key))[1:]:
            raise ValueError("Replacement providers must supply the original product in the same location and unit.")
        links += depends_on_background(node, capture["source"], capture["target"])
        demands[row][node.key] += amount
    if links and values.get("acceptOriginal") is not True:
        raise ValueError(f"{links} selected reference flows depend on the original background. Review and confirm those dependencies.")
    setup["inv"] = [dict(demand) for demand in demands]
    bd.calculation_setups[name] = setup
    bd.calculation_setups.serialize()
    return details(name)


def remember_handoff(session, value):
    identifier = uuid4().hex
    # Open assessment forms can keep their captures while other tools create
    # handoffs in the same service session.
    if value["kind"] in {"edges", "trails"}:
        handoffs = session.reference_handoffs
    else:
        handoffs = session.handoffs
        if len(handoffs) >= 24:
            handoffs.pop(next(iter(handoffs)))
    handoffs[identifier] = {"projectID": bd.projects.dataset.id, **value}
    return identifier


def get_handoff(session, identifier, kind):
    if not isinstance(identifier, str):
        return None
    handoffs = session.reference_handoffs if kind in {"edges", "trails"} else session.handoffs
    value = handoffs.get(identifier, {})
    if value.get("kind") == kind and value.get("projectID") == bd.projects.dataset.id:
        return value
    return None


def start_shrecc(session, values, upload=None):
    operation, background = values.get("operation"), values.get("background")
    resolution = values.get("resolution", "annual")
    if operation not in {"hourly", "database"} or resolution not in {"annual", "monthly"}:
        raise ValueError("Choose an hourly, annual, or monthly SHRECC output.")
    revisions = selected_databases(background)
    years = years_from(values.get("years", ""))
    countries = words(values.get("countries", ""))
    weighting, source = values.get("weighting"), values.get("source")
    if not countries or weighting not in {"flat", "national_demand"} or source not in {"energy_charts", "tyndp"}:
        raise ValueError("Choose the electricity source, countries, and consumption weighting.")
    options = {"years": years, "countries": countries, "consumption_profile": weighting,
               "network": values.get("network") is True, "source": source}
    if source == "tyndp":
        scenario = str(values.get("scenario", "")).strip()
        climate_year = years_from(values.get("climate_year", ""))
        if not scenario or len(climate_year) != 1:
            raise ValueError("Choose a TYNDP scenario and one climate year.")
        options.update(scenario=scenario, climate_year=climate_year[0], iam=str(values.get("iam", "")).strip())
    start, end = (str(values.get(key, "")).strip() for key in ("start", "end"))
    if bool(start) != bool(end) or upload is not None and (start or end):
        raise ValueError("Choose both time limits or upload a custom profile CSV.")
    if start:
        options["time_range"] = [start, end]
    if data_dir := str(values.get("data_dir", "")).strip():
        if not Path(data_dir).expanduser().is_dir():
            raise ValueError("Choose an existing local source data directory.")
        options["data_dir"] = str(Path(data_dir).expanduser().resolve())
    methods = values.get("methods", []) if operation == "hourly" else []
    if operation == "hourly" and (not isinstance(methods, list) or not methods or any(
        not isinstance(method, list) or not all(isinstance(part, str) for part in method) or tuple(method) not in bd.methods
        for method in methods
    )):
        raise ValueError("Choose at least one existing Project impact category.")
    label = "Hourly electricity impacts · SHRECC" if operation == "hourly" else f"SHRECC · {resolution}"
    provenance = {"Tool": "SHRECC", "Background database": background, "Source settings": dict(options),
                  "Impact categories": methods, "Output": label}
    project_id, require_origin = origin()

    def prepare(folder):
        if upload is not None:
            path = folder / "profile.csv"
            upload(path)
            options["profile_file"] = str(path)
            provenance["Profile SHA-256"] = file_identity(path)

    def finalize(project, _folder, result):
        directory = require_origin(project)
        if operation == "database":
            prepared_inventory(result, project_id, "SHRECC", provenance, revisions, label)
            return
        result["workspace"] = "SHRECC"
        record = record_output(directory, title=label, workspace="SHRECC", kind="Hourly assessment",
                               version=result["version"], project_name=project, provenance=provenance, result=result)
        result["output"] = record.record_id

    config = {"tool": "shrecc", "operation": operation, "background": background, "options": options,
              "resolution": resolution, "methods": methods, "staged_name": f"hub_shrecc_{uuid4().hex}"}
    return session.jobs.start("workspace", label, config, prepare=prepare, finalize=finalize, keep=operation == "database")


def open_package(session, values, upload=None):
    from tempfile import TemporaryDirectory
    from zipfile import BadZipFile

    from activity_browser.bwutils.workspace_packages import (
        capture_package,
        inspect_package,
    )

    tool = values.get("tool")
    if tool not in {"trails", "pathways"}:
        raise ValueError("Choose TRAILS or Pathways for this inventory package.")
    release = str(values.get("release") or "").strip()
    source_output = None
    project_id = bd.projects.dataset.id
    with TemporaryDirectory(prefix="activity-hub-package-") as temporary:
        if upload is not None:
            path = Path(temporary) / "inventory.zip"
            upload(path)
            package_label = Path(str(values.get("filename") or path.name)).name
        elif local := values.get("local"):
            path = Path(local).expanduser().resolve()
            if not (path.is_dir() or path.is_file() and path.suffix.lower() in {".json", ".zip"}):
                raise ValueError("Choose a local package folder, ZIP, or datapackage.json descriptor.")
            package_label = path.parent.name if path.name == "datapackage.json" else path.name
        elif values.get("inspection"):
            previous = session.jobs.lookup(values.get("inspection"))
            previous.collect()
            inspected = previous.result or {}
            if previous.state != "complete" or inspected.get("projectID") != project_id or not inspected.get("inspection"):
                raise ValueError("Select an inventory package in the current Project.")
            path = path_in_job(previous.path)
            release = release or inspected["release"]
            source_output = inspected.get("sourceOutput")
            package_label = inspected.get("packageLabel", "Inventory package")
        else:
            output = session.output_record(values.get("output"), require_file=True)
            if not output.kind.endswith("package"):
                raise ValueError("Choose a saved scenario inventory package.")
            path = Path(output.artifact)
            release = release or output.provenance.get("source_version", "")
            source_output = output.record_id
            package_label = output.title
        if not release:
            raise ValueError("Enter the ecoinvent release for the package's impact assessment.")
        try:
            summary = inspect_package(path)
        except (BadZipFile, OSError) as error:
            raise ValueError("The selected assessment package is unreadable.") from error
        config = {"operation": "inspect", "tool": tool, "ecoinvent_version": release}
        matches = summary["kind"].lower() == tool
        if not matches:
            config["route_to"] = summary["kind"]
            config["summary"] = summary

        def prepare(folder):
            package = capture_package(path, folder / "package")
            if package.suffix.lower() == ".zip":
                target = package.with_name("source.zip")
                if target != package:
                    package.rename(target)
            else:
                from zipfile import ZIP_DEFLATED, ZipFile

                target = folder / "package" / "source.zip"
                with ZipFile(target, "w", ZIP_DEFLATED) as archive:
                    for item in sorted(target.parent.rglob("*")):
                        if item.is_file() and item != target:
                            archive.write(item, "datapackage.json" if item == package else item.relative_to(target.parent).as_posix())
            config["package"] = str(target)

        def finalize(_project, _folder, result):
            result.pop("package", None)
            result.update(inspection=True, release=release, tool=tool, packageDigest=file_identity(path_in_job(_folder)),
                          projectID=project_id, sourceOutput=source_output, packageLabel=package_label)

        return session.jobs.start("workspace", f"Review {summary['kind']} package", config,
                                  snapshot=False, prepare=prepare, finalize=finalize, keep=True)


def path_in_job(folder):
    path = folder / "package" / "source.zip"
    if not path.is_file():
        raise ValueError("The inspected inventory package is no longer available.")
    return path


def trail_reference(session, values):
    setup = details(values.get("setup"), expected_version=values.get("version"))
    row_index, entry_index = values.get("row"), values.get("entry")
    if not all(type(index) is int and index >= 0 for index in (row_index, entry_index)):
        raise ValueError("Choose a reference flow from the calculation setup.")
    try:
        row = setup["demands"][row_index]
        entry = row["entries"][entry_index]
    except IndexError as error:
        raise ValueError("Choose an existing reference flow.") from error
    node = refresh_node_or_none(int(entry["id"])) if row["active"] and entry["id"] else None
    if node is None:
        raise ValueError("Choose an active reference flow with an existing provider.")
    processor = node.get("processor")
    process = refresh_node_or_none(tuple(processor)) if processor else node
    if process is None:
        raise ValueError("The process for this reference flow is no longer available.")
    reference = {"label": get_fu_label(node, entry["amount"]), "name": process.get("name", ""), "key": list(node.key),
                 "setup": setup["name"], "row": row_index + 1, "entry": entry_index + 1,
                 "reference product": node.get("reference product") or node.get("product") or node.get("name", ""),
                 "location": node.get("location") or process.get("location") or "",
                 "unit": node.get("unit") or "", "amount": entry["amount"]}
    return {"id": remember_handoff(session, {"kind": "trails", **reference}), **reference}


def captured_trail_reference(session, identifier):
    reference = get_handoff(session, identifier, "trails")
    if reference is None:
        raise ValueError("This captured reference flow is no longer available in the current Project session.")
    return {"id": identifier, **{key: value for key, value in reference.items() if key not in {"kind", "projectID"}}}


def run_package(session, values):
    import math

    inspected = session.jobs.lookup(values.get("inspection"))
    inspected.collect()
    info = inspected.result or {}
    if inspected.state != "complete" or info.get("projectID") != bd.projects.dataset.id or info.get("inspection") is not True or info.get("route_to"):
        raise ValueError("Inspect the package for this workspace first.")
    tool = info["tool"]
    summary = info["summary"]
    family = values.get("family", "regular")
    if family not in ("regular", "edges") or (tool != "pathways" and family != "regular"):
        raise ValueError("Choose one method family for this assessment.")
    edges = info.get("edges", {})
    if family == "edges" and (blocker := edges.get("blocker", "")):
        raise ValueError(blocker)
    method_details = edges.get("methods", []) if family == "edges" else info.get("methodDetails", [])
    catalogue = [method["id"] for method in method_details] if family == "edges" else info["methods"]
    methods = values.get("methods")
    if not isinstance(methods, list) or not methods or any(method not in catalogue for method in methods):
        raise ValueError("Choose impact categories available in the selected method family.")
    methods = [method for index, method in enumerate(methods) if method not in methods[:index]]
    config = {"tool": tool, "operation": "assess", "package": str(path_in_job(inspected.path)),
              "ecoinvent_version": info["release"], "methods": methods}
    reference = None
    if tool == "trails":
        year, provider_index = values.get("year"), values.get("provider")
        if type(year) is not int or year not in summary["years"]:
            raise ValueError("Choose a start year in this package.")
        provider = next((item for item in summary["providers"].get(str(year), []) if item["index"] == provider_index), None)
        amount = values.get("amount")
        if provider is None or type(amount) not in {float, int} or not math.isfinite(amount):
            raise ValueError("Choose a package provider and enter a finite amount.")
        reference = get_handoff(session, values.get("reference"), "trails")
        if values.get("reference") and (reference is None or values.get("reviewed") is not True
                                        or any(reference[key] != provider[key] for key in ("unit", "reference product"))):
            raise ValueError("Review a provider that supplies the reference flow's product and unit.")
        label = " · ".join(provider[key] for key in ("name", "reference product", "location", "unit"))
        config.update(year=year, provider_index=int(provider_index), amount=amount, provider=label,
                      reference=reference["label"] if reference else "")
        title, workspace = f"{provider['name']} · TRAILS", "TRAILS"
    else:
        dimensions = ("models", "pathways", "years", "regions", "variables")
        for key in dimensions:
            selection = values.get(key)
            value_type = int if key == "years" else str
            if not isinstance(selection, list) or not selection or any(
                type(item) is not value_type or item not in summary[key] for item in selection
            ):
                raise ValueError(f"Choose available {key} from the package.")
            config[key] = list(dict.fromkeys(selection))
        selections = [set(config[key]) for key in dimensions]
        combinations = [
            row for row in summary["combinations"]
            if all(item in selected for item, selected in zip(row, selections, strict=True))
        ]
        if not combinations:
            raise ValueError("The selected dimensions contain no available scenario combinations.")
        if family == "edges":
            missing = sorted({row[0] for row in combinations} - set(edges["models"]))
            if missing:
                raise ValueError(f"The runtime has no edges topology for {', '.join(missing)}.")
        calendar = [row for row in summary["calendar"]
                    if row[0] in selections[0] and row[1] in selections[1] and row[3] in selections[3]]
        config.update(
            family=family, combinations=combinations, calendar=calendar,
            methodDetails=[next(item for item in method_details if item["id"] == method) for method in methods],
            variableUnits={variable: summary["variableUnits"][variable] for variable in config["variables"]},
            packageLabel=info.get("packageLabel", "Inventory package"),
        )
        title, workspace = "Scenario assessment · Pathways", "Pathways"
    provenance = {key: value for key, value in config.items() if key != "package"}
    provenance.update({"Package SHA-256": info["packageDigest"], "Inventory scenarios": summary["scenario_years"]})
    if info.get("sourceOutput"):
        provenance["Source package output"] = info["sourceOutput"]
    if reference:
        provenance["Brightway reference flow"] = {key: value for key, value in reference.items() if key not in {"kind", "projectID"}}
    _, require_origin = origin()

    def finalize(project, _folder, result):
        directory = require_origin(project)
        if result.get("parquet"):
            path = save_artifact(directory, result.pop("parquet"), "pathways-results.parquet")
            artifact = record_output(directory, title="Pathways scenario results", workspace=workspace, kind="Parquet export",
                                     version=result["version"], project_name=project, provenance=provenance, artifact=path)
            result["parquetOutput"] = artifact.record_id
        result["workspace"] = workspace
        assessment = result.get("assessment", {})
        completed = assessment.get("status", "complete") == "complete"
        kind = "Assessment" if completed else "Assessment attempt"
        record = record_output(directory, title=title if completed else "Scenario assessment attempt · Pathways",
                               workspace=workspace, kind=kind, result=result,
                               version=result["version"], project_name=project, provenance=provenance)
        result["output"] = record.record_id

    return session.jobs.start("workspace", title, config, finalize=finalize, snapshot=False)


def save_pathways_chart(session, values):
    from activity_browser.bwutils.workspace_outputs import pathways_chart_state

    state = values.get("state")
    if state is None:
        raise ValueError("Choose a valid Pathways chart scope.")
    output = session.output_record(values.get("id"))
    return pathways_chart_state(bd.projects.dir, output, state)
