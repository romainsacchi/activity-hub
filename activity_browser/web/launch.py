"""Start or reopen the loopback service for a local Brightway data directory."""

import argparse
import hashlib
import json
import os
import secrets
import sqlite3
import sys
import time
import webbrowser
from contextlib import closing
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener

from platformdirs import user_cache_path, user_data_path

from activity_browser.bwutils.filesystem import get_appdata_path

from .service import HOST, HubServer


def startup(args):
    explicit = args.data_directory or os.environ.get("BRIGHTWAY2_DIR")
    settings = get_appdata_path() / "settings.json"
    preferences = json.loads(settings.read_text(encoding="utf-8")) if settings.exists() else {}
    saved = preferences.get("startup", {})
    if explicit:
        directory = Path(explicit).expanduser().resolve()
        if not directory.is_dir():
            raise ValueError(f"Brightway data directory does not exist: {directory}")
        configured = saved.get("brightway_directory")
        saved_project = saved.get("startup_project") if configured and Path(configured).resolve() == directory else None
        return directory, args.project or saved_project
    if configured := saved.get("brightway_directory"):
        directory = Path(configured).expanduser().resolve()
        if not directory.is_dir():
            raise ValueError(f"Configured Brightway data directory does not exist: {directory}")
    else:
        directory = user_data_path("Brightway3", "pylca", ensure_exists=True).resolve()
    return directory, args.project or saved.get("startup_project")


def existing_address(descriptor):
    opener = build_opener(ProxyHandler({}))
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        try:
            session = json.loads(descriptor.read_text(encoding="utf-8"))
            address = f"http://{HOST}:{int(session['port'])}"
            token = session["token"]
            probe = Request(address + "/api/session", headers={"Authorization": f"Bearer {token}"})
            with opener.open(probe, timeout=0.5) as reply:
                if json.load(reply) == {"application": "Activity Hub"}:
                    return f"{address}/#{token}"
        except (OSError, URLError, ValueError, KeyError):
            time.sleep(0.1)
    raise RuntimeError("The local Activity Hub service is starting or busy. Try opening it again.")


def open_address(address, no_browser):
    if no_browser:
        print(address, flush=True)
    elif not webbrowser.open(address, new=2):
        print(f"Open this link in your browser: {address}", flush=True)


def run(directory, project, no_browser, *, check_updates=True):
    # A write transaction on a small, separate database is the lifetime lock.
    # SQLite releases it on process exit on all supported platforms.
    fingerprint = hashlib.sha256(os.fsencode(directory)).hexdigest()[:24]
    root = Path(os.environ.get("ACTIVITY_HUB_RUNTIME_DIR") or user_cache_path("ActivityHub"))
    runtime = root / "web" / fingerprint
    runtime.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = runtime / "session.json"
    publication_lock = runtime / "publication.sqlite"
    with closing(sqlite3.connect(runtime / "instance.sqlite", timeout=0)) as lock:
        try:
            lock.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as error:
            if getattr(error, "sqlite_errorcode", None) != sqlite3.SQLITE_BUSY:
                raise
            open_address(existing_address(descriptor), no_browser)
            return

        # An interrupted service can leave its publication worker running.
        # Check this before importing Brightway or opening any Project files.
        with closing(sqlite3.connect(publication_lock, timeout=0)) as publication:
            try:
                publication.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as error:
                if getattr(error, "sqlite_errorcode", None) != sqlite3.SQLITE_BUSY:
                    raise
                raise RuntimeError("An inventory is still publishing. Open Activity Hub again after it finishes.") from error

        os.environ["BRIGHTWAY2_DIR"] = str(directory)
        from activity_browser.bwutils.pandas_semantics import apply_pandas_3_semantics

        apply_pandas_3_semantics()
        from .plugins import load_enabled
        from .preferences import load
        from .project import ProjectSession

        plugin_status = load_enabled(load()["plugins"]["enabled_plugins"])
        session = ProjectSession(directory, project, publication_lock=publication_lock)
        session.plugin_status = plugin_status
        session.jobs.plugins = [name for name, status in plugin_status.items() if status == "Loaded"]
        token = secrets.token_urlsafe(32)
        with HubServer(session, token, check_updates=check_updates) as server:
            staging = descriptor.with_suffix(".tmp")
            staging.write_text(json.dumps({"port": server.server_port, "token": token}), encoding="utf-8")
            staging.replace(descriptor)
            try:
                open_address(f"http://{HOST}:{server.server_port}/#{token}", no_browser)
                server.release_checks.start_startup()
                server.serve_forever()
            finally:
                descriptor.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="activity-hub", description=__doc__)
    parser.add_argument("--data-directory", type=Path, help="Brightway data directory to open")
    parser.add_argument("--project", help="Existing Brightway Project to open at startup")
    parser.add_argument("--no-browser", action="store_true", help="Print the address without opening a browser")
    parser.add_argument("--no-checks", action="store_true", help="Skip automatic application and workspace update checks")
    args = parser.parse_args(argv)
    try:
        directory, project = startup(args)
        run(directory, project, args.no_browser, check_updates=not args.no_checks)
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Activity Hub: {error}", file=sys.stderr)
        return 1
    return 0
