"""Stage ecoinvent imports in isolated jobs and publish into their owning Project."""

from pathlib import Path
from shutil import copyfile, rmtree

import bw2data as bd

from .publication import import_project, mark_destination, start_publication, verify_import_project


LCIA_WORKBOOK = "ecoinvent LCIA Implementation.xlsx"


def release_client(values):
    import ecoinvent_interface as ei

    credentials = {key: values[key] for key in ("username", "password") if values.get(key)}
    if any(not isinstance(value, str) for value in credentials.values()):
        raise ValueError("Enter your ecoinvent username and password.")
    settings = ei.Settings(**credentials)
    if not (settings.username and settings.password):
        raise ValueError("Enter your ecoinvent username and password.")
    return ei.EcoinventRelease(settings)


def release_error(error, message):
    from requests import HTTPError

    if isinstance(error, HTTPError) and error.response is not None:
        if error.response.status_code == 401:
            return ValueError("ecoinvent rejected the login. Check the username and password, then try again.")
        if error.response.status_code == 403:
            return ValueError("ecoinvent denied access. Check the account's license and release access.")
    return ValueError(message)


def release_options(values):
    from requests import RequestException

    try:
        release = release_client(values)
        version = values.get("version")
        if version:
            return {"models": release.list_system_models(version)}
        return {"versions": release.list_versions()}
    except (RequestException, KeyError) as error:
        raise release_error(error, "Could not load ecoinvent releases. Check the connection and try again.") from error


def start_import(session, values, upload=None):
    session.require_project(values.get("project"), values.get("revision"))
    database = values.get("database", "").strip()
    biosphere = values.get("biosphere", "").strip()
    include_biosphere = values.get("importBiosphere") in (True, "true")
    if not database or not biosphere or database == biosphere:
        raise ValueError("Enter distinct names for the ecoinvent and biosphere databases.")
    if database in bd.databases or (include_biosphere and biosphere in bd.databases):
        raise ValueError("Choose unused names for the databases being imported.")
    if not include_biosphere and biosphere not in bd.databases:
        raise ValueError("Choose an existing biosphere database or import the bundled one.")
    if upload is None and not all(isinstance(values.get(key), str) and values[key] for key in ("version", "model")):
        raise ValueError("Choose the ecoinvent version and system model.")
    lcia = values.get("lcia", "skip")
    if lcia not in ("skip", "remote", "file") or (lcia == "remote" and upload is not None):
        raise ValueError("Choose an Impact Category source available for this release.")
    prepare = None
    if lcia == "file":
        imports = session.impact_files()
        identifier = values.get("lciaId")
        sources = list(imports.batch_path(identifier).glob("*.[xX][lL][sS][xX]"))
        if len(sources) != 1:
            raise ValueError("Choose one ecoinvent LCIA Implementation workbook.")
        prepare = lambda folder: copyfile(sources[0], folder / LCIA_WORKBOOK)
    source_biosphere = {"name": biosphere, "modified": bd.databases[biosphere].get("modified")} if not include_biosphere else None
    project_id = bd.projects.dataset.id

    def finalize(project, folder, result):
        with import_project(project, project_id):
            validate_publication(result["databases"], source_biosphere)
        impact_review = {"biosphere": biosphere, "projectID": project_id} if lcia != "skip" else None
        return start_publication(session, project, project_id, folder, "ecoinvent", {
            "database": result["database"], "databases": result["databases"], "sourceBiosphere": source_biosphere,
            "impactReview": impact_review,
        }, on_finish=lambda success: clean_release_files(folder) if success and impact_review else None)

    configuration = {
        "database": database, "biosphere": biosphere, "includeBiosphere": include_biosphere,
        "local": upload is not None, "lcia": lcia, **{key: values.get(key) for key in ("version", "model", "username", "password")},
    }
    job = session.jobs.start("ecoinvent", f"Import {database}", configuration, finalize=finalize,
                             receive_archive=upload, prepare=prepare, keep=lcia != "skip", publishes=True)
    if lcia == "file":
        imports.discard(identifier)
    return job


def open_impact_review(session, values):
    session.require_project(values.get("project"), values.get("revision"))
    job = session.jobs.lookup(values.get("job"))
    if job.project != bd.projects.current or job.kind != "ecoinvent":
        raise ValueError("Open this import in its originating Project.")
    job.collect()
    review = job.result.get("impactReview") if job.state == "complete" else None
    if not review or not (source := job.path / LCIA_WORKBOOK).is_file():
        raise ValueError("This import has no Impact Category workbook available.")
    verify_import_project(job.project, review["projectID"])
    staged = session.impact_files().upload(LCIA_WORKBOOK, None, lambda target: copyfile(source, target))
    return {**staged, "biosphere": review["biosphere"]}


def clean_release_files(folder):
    rmtree(folder / "brightway", ignore_errors=True)
    (folder / "release.7z").unlink(missing_ok=True)
    for path in folder.glob("*.bw2package"):
        path.unlink()


def prepare_release(config, folder):
    import ecoinvent_interface as ei
    from requests import RequestException

    from activity_browser.bwutils.exporters import store_database_as_package
    from activity_browser.bwutils.io.ecoinvent_importer import Ecoinvent7zImporter

    def phase(message):
        pending = folder / "phase.next"
        pending.write_text(message, encoding="utf-8")
        pending.replace(folder / "phase")

    archive = folder / "release.7z"
    if not config["local"]:
        phase("Downloading the ecoinvent release")
        try:
            release = release_client(config)
            archive = Path(release.get_release(version=config["version"], system_model=config["model"],
                release_type=ei.ReleaseType.ecospold, extract=False, fix_version=False))
            if archive.suffix != ".7z" and archive.with_suffix(archive.suffix + ".7z").is_file():
                archive = archive.with_suffix(archive.suffix + ".7z")
        except (RequestException, KeyError) as error:
            raise release_error(error, "Could not download the ecoinvent release. Check the version, system model and connection.") from error
        if config["lcia"] == "remote":
            phase("Downloading the ecoinvent LCIA Implementation workbook")
            try:
                workbook = ei.get_excel_lcia_file_for_version(release, config["version"])
                copyfile(workbook, folder / LCIA_WORKBOOK)
            except (RequestException, KeyError, ValueError, OSError) as error:
                raise release_error(error, "Could not download the ecoinvent LCIA Implementation workbook. Check the release or choose a local workbook.") from error
    importer = Ecoinvent7zImporter(str(archive))
    if not archive.exists():
        raise ValueError("The ecoinvent archive is missing. Select the release again.")
    biosphere = config["biosphere"]
    databases = []
    if config["includeBiosphere"]:
        phase("Importing the bundled biosphere")
        importer.install_biosphere(biosphere)
        databases.append(biosphere)
    phase("Reading and linking ecoinvent Activities")
    importer.install_ecoinvent(config["database"], biosphere, parallel=False)
    databases.append(config["database"])
    phase("Preparing the databases for the Project")
    for index, name in enumerate(databases):
        if not len(bd.Database(name)):
            raise ValueError(f"The release produced an empty database {name!r}.")
        store_database_as_package(name, folder / f"{index}.bw2package")
    return {"database": config["database"], "databases": databases}


def validate_publication(databases, source_biosphere):
    if source_biosphere:
        name = source_biosphere["name"]
        if name not in bd.databases or bd.databases[name].get("modified") != source_biosphere["modified"]:
            raise ValueError("The linked biosphere changed during the import. Start the import again.")
    for name in databases:
        if name in bd.databases:
            raise ValueError(f"Database {name!r} was created during the import. Choose another name.")


def publish_release(config, folder):
    from bw2io.migrations import create_core_migrations, migrations

    from activity_browser.bwutils.importers import ABPackage

    databases = config["databases"]
    validate_publication(databases, config["sourceBiosphere"])
    for index, name in enumerate(databases):
        mark_destination(folder, name)
        ABPackage.import_file(folder / f"{index}.bw2package")
    if not migrations:
        create_core_migrations()
    result = {"database": config["database"], "databases": databases}
    if config["impactReview"]:
        result["impactReview"] = config["impactReview"]
    return result
