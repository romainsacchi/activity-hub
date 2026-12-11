"""Same-origin HTTP adapter for the local Activity Hub browser interface."""

import hmac
import json
import logging
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

HOST = "127.0.0.1"
LOGGER = logging.getLogger(__name__)
ASSETS = Path(__file__).with_name("assets")
ICONS = Path(__file__).parent.parent / "static/icons"
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/workspace-clic.js": ("workspace-clic.js", "text/javascript; charset=utf-8"),
    "/workspace-clic-comparison.js": ("workspace-clic-comparison.js", "text/javascript; charset=utf-8"),
    "/workspace-edges.js": ("workspace-edges.js", "text/javascript; charset=utf-8"),
    "/workspace-pathways.js": ("workspace-pathways.js", "text/javascript; charset=utf-8"),
    "/edges-boundaries.js": ("edges-boundaries.js", "text/javascript; charset=utf-8"),
    "/d3.js": (Path(__file__).parent.parent / "static/javascript/d3.js", "text/javascript; charset=utf-8"),
    "/icons/hub.png": (ICONS / "main/activityhub-slate-vermilion.png", "image/png"),
    "/icons/activity-browser.png": (ICONS / "main/activitybrowser.png", "image/png"),
    "/icons/clic.svg": (ICONS / "workspaces/clic.svg", "image/svg+xml"),
    "/icons/locked.png": (ICONS / "main/locked.png", "image/png"),
    "/icons/database.png": (ICONS / "activity details/database.png", "image/png"),
    "/icons/location.png": (ICONS / "activity details/location.png", "image/png"),
    **{
        f"/icons/{name}.png": (ICONS / f"nodes/{name}.png", "image/png")
        for name in ("process", "processproduct", "product", "waste", "biosphere")
    },
    **{
        f"/icons/{name}.png": (ICONS / f"main/{name}.png", "image/png")
        for name in ("search", "filter", "filter_outline")
    },
    **{
        f"/icons/{name}.png": (ICONS / f"workspaces/{name}.png", "image/png")
        for name in ("premise", "shrecc", "edges", "pathways", "trails")
    },
}
# These routes use job state, Project metadata already in memory, or app
# preferences. Other routes can touch the Project's live Brightway files.
PUBLICATION_SAFE_REQUESTS = {
    ("GET", "/api/about"), ("GET", "/api/session"), ("GET", "/api/settings"),
    ("POST", "/api/settings/flow-columns"),
    ("GET", "/api/updates"), ("POST", "/api/updates"), ("POST", "/api/updates/dismiss"),
    ("GET", "/api/project"), ("POST", "/api/project"), ("POST", "/api/project/draft"),
    ("POST", "/api/project/manage"), ("GET", "/api/jobs"), ("GET", "/api/job"),
    ("POST", "/api/job/cancel"), ("POST", "/api/quit"),
}


class HubServer(HTTPServer):
    def __init__(self, project, token, *, check_updates=True):
        from .help import ReleaseChecks

        self.project = project
        self.release_checks = ReleaseChecks(check_updates)
        self.authorization = f"Bearer {token}".encode()
        super().__init__((HOST, 0), HubRequest)

    def service_actions(self):
        self.project.jobs.collect()

    def server_close(self):
        self.release_checks.close()
        self.project.jobs.close()
        if self.project.inventory_imports is not None:
            self.project.inventory_imports.discard_all()
        if self.project.impact_imports is not None:
            self.project.impact_imports.discard_all()
        super().server_close()

    def server_bind(self):
        # HTTPServer resolves a hostname for informational fields. The app
        # uses the explicit loopback address and works with networking offline.
        import socketserver

        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address


class HubRequest(BaseHTTPRequestHandler):
    server: HubServer
    timeout = 3

    def log_message(self, *_args):
        pass

    def response_headers(self, status, length, content_type, filename=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' blob:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'",
        )
        self.end_headers()

    def response(self, status, body, content_type):
        self.response_headers(status, len(body), content_type)
        self.wfile.write(body)

    def json_response(self, value, status=200):
        self.response(status, json.dumps(value, allow_nan=False).encode(), "application/json")

    def request_data(self):
        if self.headers.get_content_type() != "application/json":
            raise ValueError("Send a JSON request.")
        length = int(self.headers.get("Content-Length", 0))
        if not 0 < length <= 1_048_576:
            raise ValueError("Request size is invalid.")
        payload = json.loads(self.rfile.read(length))
        if not isinstance(payload, dict):
            raise TypeError("Send a JSON object for this action.")
        return payload

    def send_file(self, path, content_type, filename):
        self.response_headers(200, path.stat().st_size, content_type, filename)
        with path.open("rb") as stream:
            copyfileobj(stream, self.wfile)

    def receive_file(self, path, label):
        remaining = int(self.headers.get("Content-Length", 0))
        if remaining <= 0:
            raise ValueError(f"Choose a nonempty {label} file.")
        with path.open("wb") as output:
            while remaining:
                chunk = self.rfile.read(min(remaining, 1024 * 1024))
                if not chunk:
                    raise ValueError(f"The {label} upload did not finish.")
                output.write(chunk)
                remaining -= len(chunk)

    def start_project_restore(self, query):
        if self.headers.get_content_type() not in {"application/gzip", "application/octet-stream"}:
            raise ValueError("Choose a Brightway Project backup (.tar.gz).")
        query["revision"] = int(query["revision"])
        query["activate"] = query.get("activate") != "false"
        return self.server.project.start_restore(query, upload=lambda path: self.receive_file(path, "Project backup"))

    def impact_download(self, query):
        from .impact_files import download_files

        names = None
        if "names" in query:
            self.server.project.require_project(query.get("project"), int(query["revision"]))
            names = json.loads(query["names"])
        with TemporaryDirectory(prefix="activity-hub-category-export-") as temporary:
            target, content_type = download_files(Path(temporary), query.get("format"), names)
            self.send_file(target, content_type, target.name)

    def dispatch(self, method):
        from .project import ProjectConflict

        if self.headers.get("Host") != f"{HOST}:{self.server.server_port}":
            self.json_response({"error": "Open Activity Hub with its local launcher."}, 403)
            return
        target = urlsplit(self.path)
        path = target.path
        if method == "GET" and path in STATIC:
            filename, content_type = STATIC[path]
            self.response(200, (ASSETS / filename).read_bytes(), content_type)
            return
        if not path.startswith("/api/"):
            self.json_response({"error": "Page not found."}, 404)
            return
        auth = self.headers.get("Authorization", "").encode()
        if not hmac.compare_digest(auth, self.server.authorization):
            self.json_response({"error": "Open Activity Hub from its launcher to connect this tab."}, 401)
            return
        try:
            if (method, path) not in PUBLICATION_SAFE_REQUESTS:
                self.server.project.require_publication_access()
            query = {key: values[0] for key, values in parse_qs(target.query).items()}
            stop = False
            match method, path:
                case "GET", "/api/session":
                    data = {"application": "Activity Hub"}
                case "GET", "/api/about":
                    from .help import about

                    data = about()
                case "GET", "/api/updates":
                    data = self.server.release_checks.application_status(startup=query.get("source") == "startup")
                case "POST", "/api/updates":
                    self.request_data()
                    data = self.server.release_checks.start_manual()
                case "POST", "/api/updates/dismiss":
                    update = self.request_data()
                    self.server.release_checks.dismiss_application(update.get("action"), update.get("version"))
                    data = {"dismissed": True}
                case "GET", "/api/settings":
                    from .preferences import load, with_plot_palette

                    data = {**with_plot_palette(load()), "pluginStatus": self.server.project.plugin_status}
                case "GET", "/api/settings/projects":
                    from .preferences import projects_in_directory

                    data = projects_in_directory(query.get("directory"), allow_new=True)
                case "POST", "/api/settings":
                    from .preferences import save, with_plot_palette

                    data = with_plot_palette(save(self.request_data()))
                    self.server.project.activity_cache.clear()
                    if Path(data["startup"]["brightway_directory"]) == self.server.project.directory:
                        self.server.project.startup_project = data["startup"]["startup_project"]
                case "POST", "/api/settings/flow-columns":
                    from .preferences import save_flow_columns

                    data = save_flow_columns(self.request_data())
                case "POST", "/api/settings/cache":
                    self.server.project.activity_cache.clear()
                    data = {"cleared": True}
                case "GET", "/api/project/metadata":
                    self.server.project.require_project(query.get("project"), int(query["revision"]))
                    data = self.server.project.metadata_store(int(query.get("offset", 0)),
                                                              json.loads(query.get("filters", "{}")), query.get("group"))
                case "GET", "/api/project":
                    data = self.server.project.summary()
                case "POST", "/api/project":
                    values = self.request_data()
                    data = self.server.project.switch(values.get("name"), values)
                case "POST", "/api/project/reload":
                    data = self.server.project.reload(self.request_data())
                case "POST", "/api/project/draft":
                    data = self.server.project.register_draft(self.request_data())
                case "POST", "/api/project/manage":
                    data = self.server.project.manage(self.request_data())
                case "POST", "/api/project/backup":
                    data = self.server.project.start_backup(self.request_data())
                case "GET", "/api/project/backup/file":
                    import bw2data as bd

                    self.server.project.require_project(query.get("project"), int(query["revision"]))
                    job = self.server.project.jobs.lookup(query.get("id"))
                    job.collect()
                    if job.kind != "project-backup" or job.state != "complete":
                        raise ValueError("Choose a completed Project backup.")
                    if job.project != bd.projects.current or job.result["projectIdentity"] != str(bd.projects.dataset.id):
                        raise ValueError("Open this backup in its originating Project.")
                    self.send_file(job.path / "project.tar.gz", "application/gzip", "project.tar.gz")
                    return
                case "POST", "/api/project/restore/job":
                    data = self.start_project_restore(query)
                case "POST", "/api/project/restore/finish":
                    data = self.server.project.finish_restore(self.request_data())
                case "GET", "/api/project/templates":
                    data = self.server.project.templates()
                case "POST", "/api/project/templates":
                    data = self.server.project.save_template(self.request_data())
                case "POST", "/api/project/from-template/job":
                    data = self.server.project.start_restore(self.request_data())
                case "GET", "/api/project/remote":
                    from activity_browser.bwutils.project_catalogue import (
                        BASE_URL,
                        CATALOGUE,
                        remote_catalogue,
                    )
                    from .project import template_listing

                    records = remote_catalogue(query.get("base", BASE_URL), query.get("catalogue", CATALOGUE))
                    data = template_listing(records, remote=True)
                case "POST", "/api/project/remote/job":
                    data = self.server.project.start_restore(self.request_data(), remote=True)
                case "POST", "/api/project/migrate":
                    data = self.server.project.migrate_legacy(self.request_data())
                case "GET", "/api/activities":
                    data = self.server.project.activities(
                        query.get("database"), query.get("q", ""), int(query.get("offset", 0)),
                        query.get("kind", "all"), query.get("group", "none"),
                        sort=query.get("sort", "name"), direction=query.get("direction", "asc"),
                        details=query.get("details") == "true",
                        provider_kinds=query.get("providerKinds") == "true",
                        filters=json.loads(query.get("filters", "{}")),
                    )
                case "GET", "/api/activities/complete":
                    self.server.project.require_project(query.get("project"), int(query["revision"]))
                    data = self.server.project.complete_activity_search(
                        query.get("database"), query.get("word", ""), query.get("context", ""),
                    )
                case "GET", "/api/activities/locations":
                    from activity_browser.bwutils.activity_metadata import activity_locations

                    self.server.project.require_project(query.get("project"), int(query["revision"]))
                    data = {"locations": activity_locations()}
                case "GET", "/api/activity":
                    data = self.server.project.activity(query["id"])
                case "GET", "/api/activity/consumers":
                    from .activity_actions import activity_consumers, get_activity

                    self.server.project.require_project(query.get("project"), int(query["revision"]))
                    data = activity_consumers(get_activity(query["id"]), int(query.get("offset", 0)),
                                              query.get("sort", "name"), query.get("direction", "asc"),
                                              filters=json.loads(query.get("filters", "{}")), group=query.get("group", ""))
                case "GET", "/api/activity/data":
                    from .activity_actions import activity_data

                    if "project" in query or "revision" in query:
                        self.server.project.require_project(query.get("project"), int(query.get("revision", -1)))
                    data = activity_data(query["id"], json.loads(query.get("filters", "{}")))
                case "POST", "/api/activity/manage":
                    data = self.server.project.manage_activity(self.request_data())
                case "POST", "/api/flow":
                    data = self.server.project.edit_flow(self.request_data())
                case "POST", "/api/flow/manage":
                    from .flow_actions import manage_flow

                    values = self.request_data()
                    self.server.project.require_project(values.get("project"), values.get("revision"))
                    data = manage_flow(values)
                case "GET", "/api/uncertainty/options":
                    from .flow_actions import uncertainty_options

                    data = uncertainty_options()
                case "POST", "/api/uncertainty/preview":
                    from .flow_actions import preview

                    data = preview(self.request_data())
                case "POST", "/api/activity/allocation":
                    from .flow_actions import manage_allocation

                    values = self.request_data()
                    self.server.project.require_project(values.get("project"), values.get("revision"))
                    data = manage_allocation(values)
                case "POST", "/api/graph":
                    values = self.request_data()
                    self.server.project.require_project(values.get("project"), values.get("revision"))
                    data = self.server.project.graphs.dispatch(values)
                case "POST", "/api/database/manage":
                    data = self.server.project.manage_database(self.request_data())
                case "GET", "/api/database/dependencies":
                    from activity_browser.bwutils.database_operations import database_dependencies, selected_database_names

                    self.server.project.require_project(query.get("project"), int(query["revision"]))
                    [name] = selected_database_names([query.get("name")])
                    data = {"dependencies": database_dependencies(name)}
                case "POST", "/api/ecoinvent/options":
                    from .ecoinvent import release_options

                    data = release_options(self.request_data())
                case "POST", "/api/ecoinvent/import":
                    from .ecoinvent import start_import

                    data = start_import(self.server.project, self.request_data())
                case "POST", "/api/ecoinvent/upload":
                    from .ecoinvent import start_import

                    query["revision"] = int(query["revision"])
                    data = start_import(self.server.project, query, upload=lambda path: self.receive_file(path, "ecoinvent archive"))
                case "POST", "/api/ecoinvent/impact-review":
                    from .ecoinvent import open_impact_review

                    data = open_impact_review(self.server.project, self.request_data())
                case "POST", "/api/database/export/job":
                    from .inventory_files import start_inventory_export

                    values = self.request_data()
                    self.server.project.require_project(values.get("project"), values.get("revision"))
                    data = start_inventory_export(self.server.project.jobs, values)
                case "GET", "/api/database/export/job-file":
                    import bw2data as bd

                    self.server.project.require_project(query.get("project"), int(query["revision"]))
                    job = self.server.project.jobs.lookup(query.get("id"))
                    job.collect()
                    if job.kind != "inventory-export" or job.state != "complete":
                        raise ValueError("Choose a completed inventory export.")
                    if job.project != bd.projects.current or job.result["projectIdentity"] != str(bd.projects.dataset.id):
                        raise ValueError("Open this export in its originating Project.")
                    filename = job.result["artifact"]
                    self.send_file(job.path / filename, job.result["contentType"], filename)
                    return
                case "POST", "/api/database/import/upload-job":
                    self.server.project.require_project(query.get("project"), int(query["revision"]))
                    data = self.server.project.imports().start_upload(self.server.project.jobs, query.get("format"),
                        lambda path: self.receive_file(path, "inventory"))
                case "GET", "/api/database/import/staged":
                    self.server.project.require_project(query.get("project"), int(query["revision"]))
                    data = self.server.project.imports().resume(query.get("id"))
                case "POST", ("/api/database/import/review-job" | "/api/database/import/commit-job"):
                    context = self.request_data()
                    self.server.project.require_project(context.get("project"), context.get("revision"))
                    data = self.server.project.imports().start_review(self.server.project, context, commit=path.endswith("/commit-job"))
                case "POST", ("/api/database/import/preview" | "/api/database/import/discard"):
                    context = self.request_data()
                    self.server.project.require_project(context.get("project"), context.get("revision"))
                    imports = self.server.project.imports()
                    if path.endswith("/discard"):
                        data = imports.discard(context.get("id"), context.get("reviewVersion"))
                    else:
                        data = imports.preview(context)
                case "POST", "/api/calculation":
                    data = self.server.project.calculate(self.request_data())
                case "GET", "/api/calculation/setup":
                    from .setups import details

                    data = details(query.get("name"))
                case "POST", "/api/calculation/setup":
                    from .setups import manage

                    values = self.request_data()
                    self.server.project.require_project(values.get("project"), values.get("revision"))
                    data = manage(values)
                case "GET", "/api/scenarios":
                    from .scenarios import describe

                    data = describe(query.get("setup"))
                case "POST", "/api/scenarios/worksheets":
                    from .scenarios import inspect_workbook

                    self.server.project.require_project(query.get("project"), int(query["revision"]))
                    data = inspect_workbook(query.get("setup"), query, lambda path: self.receive_file(path, "scenario workbook"))
                case ("POST", "/api/scenarios") | ("POST", "/api/scenarios/upload"):
                    from .scenarios import MissingScenarioDatabases, ScenarioDuplicateReview, ScenarioValidationReport, manage, upload
                    from .setups import existing, version

                    uploading = path.endswith("/upload")
                    values = query if uploading else self.request_data()
                    revision = int(values["revision"]) if uploading else values.get("revision")
                    self.server.project.require_project(values.get("project"), revision)
                    setup = values.get("setup")
                    expected_version = values.get("version")
                    if expected_version is not None and expected_version != version(existing(setup)):
                        raise ProjectConflict("This calculation setup changed. Reopen it before editing scenarios.", "setup-changed")
                    try:
                        if uploading:
                            data = upload(setup, values, lambda target: self.receive_file(target, "scenario"))
                        else:
                            data = manage(setup, values)
                        if expected_version is not None:
                            data["version"] = version(existing(setup))
                    except ScenarioDuplicateReview as error:
                        self.json_response({"error": str(error), "code": "scenario-duplicate-review",
                                            **error.details}, 409)
                        return
                    except MissingScenarioDatabases as error:
                        self.json_response({"error": str(error), "code": "scenario-database-links",
                                            "missingDatabases": error.missing, "availableDatabases": error.available}, 400)
                        return
                    except ScenarioValidationReport as error:
                        identifier = uuid4().hex
                        reports = self.server.project.scenario_reports
                        if len(reports) >= 8:
                            reports.pop(next(iter(reports)))
                        # Cache the row snapshot, without retaining a traceback and its upload state.
                        error.__cause__ = error.__context__ = None
                        reports[identifier] = error.with_traceback(None)
                        self.json_response({"error": str(error), "code": f"scenario-{error.kind}-report",
                                            "report": identifier, **error.details()}, 400)
                        return
                case "GET", "/api/scenarios/download":
                    from activity_browser.bwutils.superstructure.scenario_templates import (
                        project_has_parameters,
                        scenario_template_path,
                        write_parameter_template,
                    )

                    from .scenarios import export_scenarios

                    self.server.project.require_project(query.get("project"), int(query["revision"]))
                    kind = query.get("kind")
                    extension = query.get("format")
                    if extension not in {"csv", "xlsx"}:
                        raise ValueError("Choose CSV or Excel format.")
                    content_type = "text/csv; charset=utf-8" if extension == "csv" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                    with TemporaryDirectory(prefix="activity-hub-scenarios-") as temporary:
                        if kind in {"link-report", "amount-report"}:
                            report = self.server.project.scenario_reports.get(query.get("report"))
                            if report is None or kind != f"{report.kind}-report":
                                raise ValueError("Load the scenario file again to get its report for this Project.")
                            scope = query.get("scope")
                            if scope not in {"failed", "all"}:
                                raise ValueError("Choose failed rows or all rows.")
                            name = "failures" if scope == "failed" else "report"
                            filename = f"scenario-{report.kind}-{name}"
                            target = Path(temporary) / f"{filename}.{extension}"
                            report.write(target, failed_only=scope == "failed")
                        elif kind in {"export", "export-all"}:
                            selected_only = kind == "export"
                            filename = "scenarios" if selected_only else "all-scenarios"
                            target = Path(temporary) / f"{filename}.{extension}"
                            export_scenarios(query.get("setup"), target, selected_only=selected_only)
                        elif kind == "parameter" and project_has_parameters():
                            target = Path(temporary) / f"parameter-scenarios.{extension}"
                            write_parameter_template(target)
                        else:
                            target = scenario_template_path(kind, extension)
                        self.send_file(target, content_type, target.name)
                    return
                case "GET", "/api/jobs":
                    jobs = []
                    for job in reversed(self.server.project.jobs.jobs.values()):
                        row = job.payload()
                        if row.get("inventoryAction") == "review" and job.result["importId"] not in self.server.project.imports().files:
                            row["inventoryAction"] = "discarded"
                        jobs.append(row)
                    data = {"jobs": jobs}
                case "GET", "/api/job":
                    data = self.server.project.jobs.lookup(query.get("id")).payload(include_result=True)
                    if ((result := data.get("result")) and result.get("workspace") == "CLIC"
                            and not self.server.project.publishing_inventory()):
                        from .workspaces import clic_job_details

                        data["result"] = clic_job_details(result)
                case "GET", ("/api/results/scores" | "/api/results/scores/csv" | "/api/results/scores/xlsx" | "/api/results/scores/tsv"
                             | "/api/results/compare-contributions" | "/api/results/compare-contributions/csv"
                             | "/api/results/compare-contributions/xlsx" | "/api/results/compare-contributions/tsv"):
                    from .contribution_comparison import contribution_comparison
                    from .results import TABLE_EXPORT_TYPES
                    from .score_overview import score_comparison

                    job = self.server.project.jobs.lookup(query.get("id"))
                    format = path.rsplit("/", 1)[-1]
                    comparison = contribution_comparison if "/compare-contributions" in path else score_comparison
                    data = comparison(job, query, format)
                    if format in TABLE_EXPORT_TYPES:
                        self.response(200, data, TABLE_EXPORT_TYPES[format])
                        return
                case "GET", ("/api/results/table" | "/api/results/csv" | "/api/results/xlsx" | "/api/results/tsv"):
                    from .results import TABLE_EXPORT_TYPES, TEXT_TABLE_DELIMITERS, result_delimited, result_table, result_xlsx

                    job = self.server.project.jobs.lookup(query.get("id"))
                    format = path.rsplit("/", 1)[-1]
                    if format in TEXT_TABLE_DELIMITERS:
                        self.response(200, result_delimited(job, query, format), TABLE_EXPORT_TYPES[format])
                        return
                    if format == "xlsx":
                        self.response(200, result_xlsx(job, query), TABLE_EXPORT_TYPES[format])
                        return
                    data = result_table(job, query)
                case "GET", ("/api/results/inventory" | "/api/results/inventory/csv" | "/api/results/inventory/xlsx"
                             | "/api/results/inventory/tsv"):
                    from .inventory_results import inventory_report
                    from .results import TABLE_EXPORT_TYPES

                    job = self.server.project.jobs.lookup(query.get("id"))
                    format = path.rsplit("/", 1)[-1]
                    data = inventory_report(job, query, format)
                    if format in TABLE_EXPORT_TYPES:
                        self.response(200, data, TABLE_EXPORT_TYPES[format])
                        return
                case "POST", "/api/results/traversal":
                    from .traversal import start

                    values = self.request_data()
                    self.server.project.require_project(values.get("project"), values.get("revision"))
                    jobs = self.server.project.jobs
                    data = start(jobs, jobs.lookup(values.get("id")), values)
                case "POST", "/api/results/traversal/export":
                    from .traversal import export_visible_traversal

                    values = self.request_data()
                    self.server.project.require_project(values.get("project"), values.get("revision"))
                    job = self.server.project.jobs.lookup(values.get("id"))
                    if job.project != values.get("project"):
                        raise ValueError("Open the Project that produced this traversal.")
                    body, content_type = export_visible_traversal(job, values)
                    self.response(200, body, content_type)
                    return
                case "POST", "/api/results/monte-carlo":
                    from .stochastic import start_mc

                    values = self.request_data()
                    self.server.project.require_project(values.get("project"), values.get("revision"))
                    jobs = self.server.project.jobs
                    data = start_mc(jobs, jobs.lookup(values.get("id")), values)
                case "POST", "/api/results/sensitivity":
                    from .stochastic import start_gsa

                    values = self.request_data()
                    self.server.project.require_project(values.get("project"), values.get("revision"))
                    jobs = self.server.project.jobs
                    monte_carlo = jobs.lookup(values.get("id"))
                    monte_carlo.collect()
                    source = (monte_carlo.result or {}).get("sourceJob")
                    if source is None:
                        raise ValueError("Open a completed Monte Carlo job.")
                    data = start_gsa(jobs, jobs.lookup(source), monte_carlo, values)
                case "GET", "/api/results/analysis-file":
                    job = self.server.project.jobs.lookup(query.get("id"))
                    job.collect()
                    if job.state == "complete" and job.kind == "montecarlo" and "case" in query:
                        from .stochastic import export_mc_iterations

                        data, content_type = export_mc_iterations(job.result, query["case"], query.get("scope"), query.get("format"))
                        self.response(200, data, content_type)
                        return
                    if job.state == "complete" and job.kind == "gsa" and query.get("format") == "tsv":
                        from .results import TABLE_EXPORT_TYPES, table_delimited

                        data = table_delimited(job.result["headers"], job.result["rows"], "tsv")
                        self.response(200, data, TABLE_EXPORT_TYPES["tsv"])
                        return
                    exports = {("montecarlo", "csv"): "monte-carlo.csv", ("montecarlo", "xlsx"): "monte-carlo.xlsx",
                               ("gsa", "csv"): "sensitivity.zip", ("gsa", "xlsx"): "sensitivity.xlsx"}
                    filename = exports.get((job.kind, query.get("format")))
                    if job.state != "complete" or filename is None:
                        raise ValueError("Choose a completed analysis and an available export format.")
                    content_types = {".csv": "text/csv; charset=utf-8", ".zip": "application/zip",
                                     ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
                    target = job.path / filename
                    self.send_file(target, content_types[target.suffix], filename)
                    return
                case "POST", "/api/job/cancel":
                    job = self.server.project.jobs.lookup(self.request_data().get("id"))
                    if job.kind == "traversal":
                        from .traversal import request_stop

                        request_stop(job)
                    else:
                        job.cancel()
                    data = job.payload()
                case "POST", "/api/quit":
                    confirmed = self.request_data().get("confirmed") is True
                    active = self.server.project.jobs.active()
                    if self.server.project.jobs.publishing() is not None:
                        raise ProjectConflict("Wait for the inventory publication to finish before quitting.", "inventory-publication")
                    if not confirmed and active:
                        raise ProjectConflict("Stop the running jobs and quit Activity Hub?", "jobs-running")
                    data = {"quitting": True}
                    stop = True
                case "GET", "/api/outputs":
                    data = self.server.project.outputs()
                case "GET", "/api/output":
                    if "project" in query or "revision" in query:
                        self.server.project.require_project(query.get("project"), int(query.get("revision", "-1")))
                    data = self.server.project.open_output(query.get("id"))
                case "GET", "/api/output/file":
                    self.server.project.require_project(query.get("project"), int(query["revision"]))
                    output = self.server.project.output_record(query.get("id"), require_file=True)
                    path = Path(output.artifact)
                    formats = {".zip": "application/zip", ".json": "application/json", ".parquet": "application/vnd.apache.parquet"}
                    self.send_file(path, formats.get(path.suffix.lower(), "application/octet-stream"), path.name)
                    return
                case "POST", "/api/output/relink":
                    self.server.project.require_project(query.get("project"), int(query["revision"]))
                    data = self.server.project.relink_output(query.get("id"), lambda path: self.receive_file(path, "Project output"))
                case "POST", "/api/output/register":
                    self.server.project.require_project(query.get("project"), int(query["revision"]))
                    data = self.server.project.register_output(query.get("id"), query.get("filename"),
                                                               lambda path: self.receive_file(path, "external output"))
                case "GET", "/api/workspaces":
                    from .workspaces import info

                    data = info()
                case "GET", "/api/workspace/update":
                    data = self.server.release_checks.workspace_status(query.get("name"))
                case "POST", "/api/workspace/probe":
                    from .workspaces import probe

                    data = probe(self.server.project.jobs, self.request_data().get("tool"))
                case "GET", "/api/workspace/edges/capture":
                    from .workspaces import captured_edges

                    self.server.project.require_project(query.get("project"), int(query["revision"]))
                    data = captured_edges(self.server.project, query.get("id"))
                case "POST", "/api/workspace/edges/capture":
                    from .workspaces import capture_edges

                    values = self.request_data()
                    self.server.project.require_project(values.get("project"), values.get("revision"))
                    data = capture_edges(self.server.project, values.get("setup"),
                                         expected_version=values.get("version"), reference=values.get("reference"))
                case "POST", "/api/workspace/edges":
                    from .workspaces import start_edges

                    values = self.request_data()
                    self.server.project.require_project(values.get("project"), values.get("revision"))
                    data = start_edges(self.server.project, values)
                case "POST", "/api/workspace/edges/upload":
                    from .workspaces import start_edges

                    self.server.project.require_project(query.get("project"), int(query["revision"]))
                    query.update(rows=json.loads(query["rows"]), reviewed=query.get("reviewed") == "true")
                    data = start_edges(self.server.project, query, upload=lambda path: self.receive_file(path, "characterization method"))
                case "GET", "/api/workspace/clic":
                    from .workspaces import list_clic

                    if "project" in query:
                        self.server.project.require_project(query["project"], int(query["revision"]))
                    data = list_clic()
                case "POST", "/api/workspace/clic":
                    from .workspaces import start_clic

                    values = self.request_data()
                    self.server.project.require_project(values.get("project"), values.get("revision"))
                    data = start_clic(self.server.project, values)
                case "GET", "/api/workspace/trails/reference":
                    from .workspaces import captured_trail_reference

                    self.server.project.require_project(query.get("project"), int(query["revision"]))
                    data = captured_trail_reference(self.server.project, query.get("id"))
                case "POST", "/api/workspace/pathways/chart":
                    from .workspaces import save_pathways_chart

                    values = self.request_data()
                    self.server.project.require_project(values.get("project"), values.get("revision"))
                    data = save_pathways_chart(self.server.project, values)
                case "POST", ("/api/workspace/premise" | "/api/workspace/setup-copy" | "/api/workspace/trails/reference"
                              | "/api/workspace/package" | "/api/workspace/package/run" | "/api/workspace/shrecc"):
                    from .workspaces import (
                        copy_setup,
                        open_package,
                        run_package,
                        start_premise,
                        start_shrecc,
                        trail_reference,
                    )

                    values = self.request_data()
                    self.server.project.require_project(values.get("project"), values.get("revision"))
                    handlers = {
                        "/api/workspace/premise": start_premise, "/api/workspace/setup-copy": copy_setup,
                        "/api/workspace/trails/reference": trail_reference, "/api/workspace/package": open_package,
                        "/api/workspace/package/run": run_package, "/api/workspace/shrecc": start_shrecc,
                    }
                    data = handlers[path](self.server.project, values)
                case "POST", "/api/workspace/package/upload":
                    from .workspaces import open_package

                    self.server.project.require_project(query.get("project"), int(query["revision"]))
                    data = open_package(self.server.project, query, upload=lambda path: self.receive_file(path, "scenario ZIP"))
                case "POST", "/api/workspace/shrecc/profile":
                    from .workspaces import start_shrecc

                    self.server.project.require_project(query.get("project"), int(query["revision"]))
                    values = json.loads(query["options"])
                    data = start_shrecc(self.server.project, values, upload=lambda path: self.receive_file(path, "profile CSV"))
                case "POST", "/api/workspace/publish":
                    from .workspaces import publish_inventories

                    values = self.request_data()
                    self.server.project.require_project(values.get("project"), values.get("revision"))
                    data = publish_inventories(self.server.project, values)
                case "GET", "/api/parameters":
                    from .parameters import list_parameterized_flows, list_parameters

                    if "project" in query or "revision" in query:
                        self.server.project.require_project(query.get("project"), int(query.get("revision", -1)))
                    data = list_parameters(query.get("activity"))
                    if query.get("flows") == "true":
                        data["flows"] = list_parameterized_flows()
                case "POST", "/api/parameters":
                    from .parameters import manage

                    values = self.request_data()
                    self.server.project.require_project(values.get("project"), values.get("revision"))
                    data = manage(values)
                case "GET", "/api/parameters/export":
                    from .parameters import export_parameters

                    self.server.project.require_project(query.get("project"), int(query["revision"]))
                    with TemporaryDirectory(prefix="activity-hub-parameters-") as temporary:
                        target = Path(temporary) / "parameters.xlsx"
                        export_parameters(target)
                        self.send_file(target, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", target.name)
                    return
                case "GET", "/api/parameters/suggestions":
                    from .parameters import parameter_suggestions

                    self.server.project.require_project(query.get("project"), int(query["revision"]))
                    data = parameter_suggestions(query)
                case "GET", "/api/impact-categories":
                    from .impact_categories import list_categories

                    data = list_categories(query.get("q", ""))
                case "GET", "/api/impact-category":
                    from .impact_categories import read_category

                    if "project" in query or "revision" in query:
                        self.server.project.require_project(query.get("project"), int(query.get("revision", -1)))
                    data = read_category(json.loads(query["name"]), int(query.get("offset", 0)),
                                         query.get("sort"), query.get("direction", "asc"),
                                         filters=json.loads(query.get("filters", "{}")), group=query.get("group", ""))
                case "POST", "/api/impact-category/manage":
                    from .impact_categories import manage

                    values = self.request_data()
                    self.server.project.require_project(values.get("project"), values.get("revision"))
                    data = manage(values)
                case "GET", "/api/impact-files/download":
                    self.impact_download(query)
                    return
                case "POST", "/api/impact-files/upload":
                    self.server.project.require_project(query.get("project"), int(query["revision"]))
                    data = self.server.project.impact_files().upload(query.get("filename"), query.get("id"),
                        lambda path: self.receive_file(path, "Impact Category"))
                case "POST", ("/api/impact-files/metadata" | "/api/impact-files/review" | "/api/impact-files/commit" | "/api/impact-files/discard"):
                    values = self.request_data()
                    self.server.project.require_project(values.get("project"), values.get("revision"))
                    imports = self.server.project.impact_files()
                    if path.endswith("/discard"):
                        data = imports.discard(values.get("id"))
                    elif path.endswith("/metadata"):
                        data = imports.metadata(values)
                    else:
                        data = imports.review(values, commit=path.endswith("/commit"))
                case _:
                    self.json_response({"error": "Action not found."}, 404)
                    return
            encoded = json.dumps(data, allow_nan=False).encode()
        except ProjectConflict as error:
            self.json_response({"error": str(error), "code": error.code}, 409)
            return
        except (ValueError, KeyError, TypeError) as error:
            self.json_response({"error": str(error)}, 400)
            return
        except Exception:
            LOGGER.exception("Activity Hub request failed")
            self.json_response({"error": "Activity Hub could not complete this action."}, 500)
            return
        self.response(200, encoded, "application/json")
        if stop:
            Thread(target=self.server.shutdown, daemon=True).start()

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")
