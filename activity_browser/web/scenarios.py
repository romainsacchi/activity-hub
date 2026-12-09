"""Load and persist scenario files and selections in Brightway calculation setups."""

import json
from hashlib import sha256
from pathlib import Path, PurePosixPath, PureWindowsPath
from re import fullmatch
from tarfile import TarError
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import BadZipFile, is_zipfile

import bw2data as bd
import numpy as np
import pandas as pd
from bw2data.backends import sqlite3_lci_db
from bw2parameters.errors import ValidationError
from openpyxl.utils.exceptions import InvalidFileException

from activity_browser.bwutils.activity_metadata import (
    read_primary_metadata,
    read_secondary_metadata,
)
from activity_browser.bwutils.calculation_setup import (
    SCENARIO_AXES,
    SCENARIO_COMBINE,
    SCENARIO_INCLUDED,
    SCENARIO_PATHS,
    SCENARIO_SHEETS,
    clear_scenario_persistence,
    set_scenario_persistence,
)
from activity_browser.bwutils.errors import (
    ScenarioLinkError,
)
from activity_browser.bwutils.superstructure.activities import data_from_index
from activity_browser.bwutils.superstructure.dataframe import (
    scenario_columns,
    scenario_replace_databases,
)
from activity_browser.bwutils.superstructure.excel import (
    get_sheet_names,
    import_from_excel,
)
from activity_browser.bwutils.superstructure.file_imports import (
    ABCSVImporter,
    ABFeatherImporter,
)
from activity_browser.bwutils.superstructure.inclusion import (
    MODE_ADDITION,
    MODE_PRODUCT,
    check_name,
    derive_file_flags,
    full_universe,
    reconcile_included,
    uncheck_name,
)
from activity_browser.bwutils.superstructure.manager import SuperstructureManager, combine_scenario_frames
from activity_browser.bwutils.superstructure.utils import (
    SUPERSTRUCTURE,
    is_flow_sdf_headers,
    is_partial_flow_sdf_headers,
    missing_superstructure_columns,
    parameters_to_sdf,
)

from .setups import existing

OPTIONS_KEY = "web_scenario_file_options"
ATTACHMENT_DIRECTORY = "web-scenarios"
CSV_SUFFIXES = {".csv", ".bz2", ".gz", ".tar", ".xz", ".zip"}
EXCEL_SUFFIXES = {".xlsx", ".xls"}
SCENARIO_SUFFIXES = CSV_SUFFIXES | EXCEL_SUFFIXES | {".feather"}
SCENARIO_FILE_PROMPT = "Choose an Excel workbook, Feather, CSV or archived CSV scenario file."
PARAMETER_HEADERS = {"Name", "Group"}


class MissingScenarioDatabases(ValueError):
    def __init__(self, path, missing):
        self.path = path
        self.missing = sorted(missing)
        self.available = sorted(bd.databases, key=str.casefold)
        super().__init__(f"Link these scenario databases to this Project: {', '.join(self.missing)}.")


class ScenarioDuplicateReview(ValueError):
    def __init__(self, details):
        super().__init__("Review duplicate scenario exchanges before continuing.")
        self.details = details


class ScenarioValidationReport(ValueError):
    """An exportable snapshot of the scenario rows that failed validation."""

    def __init__(self, path, frame, failed, message, *, invalid_amounts=None):
        self.path = path
        self.frame = frame
        self.failed = failed
        self.kind = "amount" if invalid_amounts else "link"
        super().__init__(message)
        columns = ["from activity name", "from database", "to activity name", "to database"]
        positions = np.flatnonzero(failed)[:5]
        self.rows = frame.iloc[positions][columns].fillna("").astype(str).to_numpy().tolist()
        if invalid_amounts:
            for position, row in zip(positions, self.rows):
                row.append("; ".join(f"{column} = {frame[column].iloc[position]}"
                                     for column, invalid in invalid_amounts.items() if invalid[position]))

    def details(self):
        return {"filename": self.path.name, "failedCount": int(self.failed.sum()),
                "rows": self.rows}

    def write(self, target, *, failed_only):
        if failed_only:
            frame = self.frame.loc[self.failed]
        else:
            flag = "Failed"
            while flag in self.frame.columns:
                flag += " (report)"
            frame = self.frame.assign(**{flag: self.failed})
        write_scenario_table(frame, target)


def is_scenario_attachment(reference):
    parts = reference.parts
    return (len(parts) == 3 and parts[0] == ATTACHMENT_DIRECTORY
            and fullmatch(r"[0-9a-f]{32}", parts[1]) is not None and parts[2] != ".."
            and not any(character in parts[2] for character in "/\\:\r\n\0"))


def scenario_source_path(stored, options, project_dir):
    reference = PurePosixPath(stored)
    if is_scenario_attachment(reference):
        return project_dir.joinpath(*reference.parts)
    if "replacements" in options:
        # Older browser uploads recorded an absolute path with these file options.
        # Read the managed copy in this Project, even across operating systems.
        legacy = reference if reference.is_absolute() else PureWindowsPath(stored)
        if legacy.is_absolute():
            reference = PurePosixPath(*legacy.parts[-3:])
            if is_scenario_attachment(reference):
                return project_dir.joinpath(*reference.parts)
    return Path(stored)


def stored_scenario_path(path, project_dir):
    if path.is_relative_to(project_dir):
        reference = path.relative_to(project_dir)
        if is_scenario_attachment(reference):
            return reference.as_posix()
    return str(path)


def sources(setup):
    paths = setup.get(SCENARIO_PATHS, [])
    sheets = setup.get(SCENARIO_SHEETS, [])
    options = setup.get(OPTIONS_KEY, [])
    project_dir = Path(bd.projects.dir)
    files = []
    for index, path in enumerate(paths):
        sheet = sheets[index] if index < len(sheets) else None
        file_options = options[index] if index < len(options) else {}
        files.append((scenario_source_path(path, file_options, project_dir), sheet, file_options))
    return files


def read_csv(path, separator):
    if separator is not None:
        return ABCSVImporter.read_file(path, separator=separator)

    fallback = None
    for delimiter in (";", ",", "\t"):
        try:
            frame = ABCSVImporter.read_file(path, separator=delimiter)
        except pd.errors.ParserError:
            continue
        if is_flow_sdf_headers(frame.columns) or PARAMETER_HEADERS <= set(frame.columns):
            return frame
        if fallback is None or len(frame.columns) > len(fallback.columns):
            fallback = frame
    if fallback is not None:
        return fallback
    raise ValueError(f"Could not read {path.name!r} as a scenario CSV. Check the separator and quoting.")


def check_workbook_format(path):
    # The desktop writer can put an OOXML workbook in a file named .xls.
    if path.suffix.lower() == ".xls" and not is_zipfile(path):
        raise ValueError(f"Save {path.name!r} as an .xlsx workbook before importing it.")


def workbook_worksheets(path):
    check_workbook_format(path)
    try:
        names = get_sheet_names(path)
    except (BadZipFile, InvalidFileException, KeyError, OSError, SyntaxError) as error:
        raise ValueError(f"Could not read the worksheets in {path.name!r}.") from error
    if not names:
        raise ValueError(f"No worksheets were found in {path.name!r}.")
    return names


def read_source(path, sheet, options):
    if not path.is_file():
        raise ValueError(f"Scenario file {path.name!r} is missing. Select the file again or remove it from the setup.")
    extension = path.suffix.lower()
    if extension == ".feather":
        frame = ABFeatherImporter.read_file(path)
    elif extension in EXCEL_SUFFIXES:
        if sheet is None:
            candidates = range(len(workbook_worksheets(path)))
        else:
            check_workbook_format(path)
            candidates = [sheet]
        for candidate in candidates:
            frame = import_from_excel(path, candidate)
            if not frame.empty and (is_flow_sdf_headers(frame.columns) or PARAMETER_HEADERS <= set(frame.columns)):
                break
        else:
            raise ValueError(f"Could not find a scenario table in {path.name!r}. Check its worksheet and headers.")
    elif extension in CSV_SUFFIXES:
        frame = read_csv(path, options.get("separator"))
    else:
        raise ValueError(SCENARIO_FILE_PROMPT)
    if frame.empty:
        raise ValueError(f"Scenario file {path.name!r} contains no data.")
    if not is_flow_sdf_headers(frame.columns):
        if PARAMETER_HEADERS <= set(frame.columns) and not is_partial_flow_sdf_headers(frame.columns):
            frame["Group"] = frame["Group"].astype(str)
            frame = parameters_to_sdf(frame)
        else:
            missing = ", ".join(missing_superstructure_columns(frame.columns))
            raise ValueError(f"Missing scenario headers in {path.name!r}: {missing}.")
    missing = {db for column in ("from database", "to database") for db in frame[column] if isinstance(db, str) and db} - set(bd.databases)
    replacements = options.get("replacements", {})
    if missing - set(replacements):
        raise MissingScenarioDatabases(path, missing - set(replacements))
    try:
        if missing:
            labels = read_primary_metadata().join(read_secondary_metadata(sqlite3_lci_db._filepath, None, ["categories"]))
            frame = scenario_replace_databases(frame, replacements, metadata_frame=labels)
        frame = SuperstructureManager.fill_empty_process_keys_in_exchanges(frame)
        SuperstructureManager.verify_scenario_process_keys(frame)
    except ScenarioLinkError as error:
        raise ScenarioValidationReport(path, frame, frame.index.isin(error.rows),
                                       f"Could not load the scenario files. {error}") from error
    columns = scenario_columns(frame)
    if not len(columns) or frame[columns].isna().all().all():
        raise ValueError(f"Add a scenario column with numeric amounts to {path.name!r}.")
    amounts = {}
    invalid_amounts = {}
    for column in columns:
        original = frame[column]
        numeric = pd.to_numeric(original, errors="coerce")
        invalid = ((original.notna() & numeric.isna()) | np.isinf(numeric)).to_numpy(dtype=bool, na_value=False)
        if invalid.any():
            invalid_amounts[column] = invalid
        amounts[column] = numeric
    if invalid_amounts:
        failed = np.logical_or.reduce(tuple(invalid_amounts.values()))
        raise ScenarioValidationReport(path, frame, failed,
                                       "Enter finite numbers for scenario amounts. Blank amounts use the model value.",
                                       invalid_amounts=invalid_amounts)
    for column, numeric in amounts.items():
        frame[column] = numeric
    return SuperstructureManager.format_dataframe(frame)


def read_scenario_frames(files):
    try:
        return [read_source(path, sheet, options) for path, sheet, options in files]
    except (ValidationError, OSError, EOFError, BadZipFile, TarError) as error:
        raise ValueError(f"Could not load the scenario files. {error}") from error


def scenario_data(files, mode):
    return combine_scenario_frames(read_scenario_frames(files), mode)


def review_scenario_duplicates(files, frames, incoming, setup_state, confirmation):
    unique = [frame.index.unique() for frame in frames]
    if incoming is None:
        exchanges = unique[0].append(unique[1:])
        overlap = exchanges[exchanges.duplicated()].unique()
        repeated = overlap[:0]
    else:
        candidate = frames[incoming].index
        repeated = candidate[candidate.duplicated()].unique()
        overlap = candidate[:0]
        for index, exchanges in enumerate(unique):
            if index != incoming:
                overlap = overlap.union(unique[incoming].intersection(exchanges), sort=False)
    conflicts = repeated.union(overlap, sort=False)
    if conflicts.empty:
        if confirmation:
            raise ValueError("The scenario files changed during review. Try the action again.")
        return

    fields = ["activity name", "reference product", "location", "categories", "database", "key"]
    columns = [f"{side} {field}" for side in ("from", "to") for field in fields] + ["flow type"]
    rows = []
    fingerprint = sha256(json.dumps(setup_state, sort_keys=True).encode())
    for index, ((path, sheet, options), frame) in enumerate(zip(files, frames)):
        identity = path.name if index == incoming else str(path)
        fingerprint.update(json.dumps([identity, sheet, options], sort_keys=True).encode())
        amounts = frame[scenario_columns(frame)]
        fingerprint.update(json.dumps(amounts.columns.tolist()).encode())
        fingerprint.update(pd.util.hash_pandas_object(amounts).to_numpy().tobytes())
        positions = np.flatnonzero(frame.index.isin(conflicts))
        values = frame.iloc[positions][columns].fillna("").astype(str).to_numpy()
        for position, row in zip(positions, values):
            source = " · ".join(value for value in row[:len(fields)] if value)
            destination = " · ".join(value for value in row[len(fields):-1] if value)
            rows.append([f"{index + 1}. {path.name}", int(position) + 1, source, destination, row[-1]])
    fingerprint.update(json.dumps(rows).encode())
    expected = fingerprint.hexdigest()
    if expected != confirmation:
        raise ScenarioDuplicateReview({"confirmation": expected, "repeated": len(repeated),
                                       "overlap": len(overlap), "rows": rows})


def active_scenario_data(setup):
    mode = setup.get(SCENARIO_COMBINE, MODE_PRODUCT)
    matrix, axes, universe = scenario_data(sources(setup), mode)
    selected = reconcile_included(setup.get(SCENARIO_INCLUDED, universe), setup.get(SCENARIO_AXES, axes), axes, mode).included
    if not selected:
        raise ValueError("Include at least one scenario before running this setup.")
    return matrix.loc[:, selected]


def describe(setup_name):
    setup = existing(setup_name)
    files = sources(setup)
    mode = setup.get(SCENARIO_COMBINE, MODE_PRODUCT)
    try:
        _, axes, universe = scenario_data(files, mode)
    except ValueError as error:
        return {**description(files, mode, setup.get(SCENARIO_AXES, []), [], []), "error": str(error)}
    selection = reconcile_included(setup.get(SCENARIO_INCLUDED, universe), setup.get(SCENARIO_AXES, axes), axes, mode)
    return description(files, mode, axes, universe, selection.included, selection.mismatched)


def file_identifier(path, index):
    return sha256(f"{index}\n{path}".encode()).hexdigest()


def selection_basis(files, mode, axes):
    identities = [file_identifier(path, index) for index, (path, _, _) in enumerate(files)]
    return sha256(json.dumps([identities, mode, axes]).encode()).hexdigest()


def description(files, mode, axes, universe, included, selection_reset=False):
    return {"files": [{"id": file_identifier(path, index), "name": path.name, "sheet": sheet,
                       "separator": options.get("separator", ""), "replacements": options.get("replacements", {}),
                       "scenarios": axes[index] if index < len(axes) else []}
                      for index, (path, sheet, options) in enumerate(files)],
            "mode": mode, "combinations": universe, "included": included, "selectionReset": selection_reset,
            "selectionBasis": selection_basis(files, mode, axes),
            "fileFlags": derive_file_flags(included, axes, mode)}


def scenario_selection(values, files, mode, axes, universe):
    if "selectionBasis" in values and values["selectionBasis"] != selection_basis(files, mode, axes):
        raise ValueError("The scenario files or combine mode changed. Reopen the setup before saving a selection.")
    selected = values.get("included")
    valid = set(universe)
    if not isinstance(selected, list) or any(not isinstance(name, str) or name not in valid for name in selected):
        raise ValueError("Choose the scenario combinations to include.")
    requested = set(selected)
    included = [name for name in universe if name in requested]
    if "file" not in values:
        return included
    identifier = values["file"]
    index = next((i for i, (path, _, _) in enumerate(files) if file_identifier(path, i) == identifier), None)
    name, active = values.get("name"), values.get("active")
    if index is None or name not in axes[index] or type(active) is not bool:
        raise ValueError("Choose a scenario from an attached file.")
    if mode == MODE_ADDITION and name not in valid:
        raise ValueError("Only scenario names shared by all files are available in Extend mode.")
    update = check_name if active else uncheck_name
    return update(included, axes, index, name, mode)


def preview_selection(setup, values, files, mode):
    axes = setup.get(SCENARIO_AXES, [])
    if len(axes) == len(files) and values.get("selectionBasis") == selection_basis(files, mode, axes):
        universe = full_universe(axes, mode)
    else:
        _, axes, universe = scenario_data(files, mode)
    included = scenario_selection(values, files, mode, axes, universe)
    return {"included": included, "fileFlags": derive_file_flags(included, axes, mode)}


def manage(setup_name, values, extra_file=None):
    setup = existing(setup_name)
    files = sources(setup)
    operation = values.get("operation")
    previous_mode = setup.get(SCENARIO_COMBINE, MODE_PRODUCT)
    mode = values.get("mode") or previous_mode
    incoming = None
    if mode not in {MODE_PRODUCT, MODE_ADDITION}:
        raise ValueError("Choose combinations or extend matching scenario names.")
    if operation == "preview-selection":
        return preview_selection(setup, values, files, mode)
    if operation == "mode" and mode == previous_mode:
        return describe(setup_name)
    if operation == "add":
        if extra_file is None:
            raise ValueError("Choose a scenario file to upload.")
        incoming = len(files)
        files.append(extra_file)
    elif operation == "replace":
        identifier = values.get("replace")
        index = next((i for i, (path, _, _) in enumerate(files) if file_identifier(path, i) == identifier), None)
        if index is None or extra_file is None:
            raise ValueError("This scenario file is no longer attached. Reopen the setup and select a file to replace.")
        incoming = index
        files[index] = extra_file
    elif operation == "remove":
        index = values.get("row")
        if type(index) is not int or not 0 <= index < len(files):
            raise ValueError("Choose a scenario file attached to this setup.")
        if values.get("id") and file_identifier(files[index][0], index) != values["id"]:
            raise ValueError("The attached scenario files changed. Reopen the setup before removing a file.")
        files.pop(index)
    elif operation not in {"mode", "selection"}:
        raise ValueError("Choose a scenario setup action.")
    if not files:
        if operation == "selection" and "selectionBasis" in values:
            scenario_selection(values, files, mode, [], [])
        setup.pop(OPTIONS_KEY, None)
        clear_scenario_persistence(setup_name)
        return description([], mode, [], [], [])
    frames = read_scenario_frames(files)
    _, axes, universe = combine_scenario_frames(frames, mode)
    if incoming is not None or (operation == "mode" and mode != previous_mode and len(files) > 1):
        setup_state = [str(bd.projects.dir), setup_name, operation, previous_mode, mode, incoming,
                       setup.get(SCENARIO_INCLUDED, [])]
        review_scenario_duplicates(files, frames, incoming, setup_state, values.get("duplicateConfirmation"))
    selection_reset = False
    if operation == "selection":
        included = scenario_selection(values, files, mode, axes, universe)
    elif operation == "replace":
        selection = reconcile_included(setup.get(SCENARIO_INCLUDED, universe), setup.get(SCENARIO_AXES, axes), axes, mode)
        included, selection_reset = selection.included, selection.mismatched
    else:
        included = universe
    setup[OPTIONS_KEY] = [option for _, _, option in files]
    project_dir = Path(bd.projects.dir)
    set_scenario_persistence(setup_name, paths=[stored_scenario_path(path, project_dir) for path, _, _ in files],
                             sheets=[sheet for _, sheet, _ in files], axes=axes, combine=mode, included=included)
    return description(files, mode, axes, universe, included, selection_reset)


def scenario_filename(filename):
    if not filename or len(filename) > 240 or any(ch in filename for ch in "/\\:\r\n\0") or Path(filename).suffix.lower() not in SCENARIO_SUFFIXES:
        raise ValueError(SCENARIO_FILE_PROMPT)
    return filename


def preferred_worksheet(files, replacement, worksheets):
    for index, (path, sheet, _) in enumerate(files):
        if file_identifier(path, index) != replacement or path.suffix.lower() not in EXCEL_SUFFIXES:
            continue
        if type(sheet) is not int or sheet < 0:
            return None
        try:
            previous = workbook_worksheets(path)
        except ValueError:
            return sheet if sheet < len(worksheets) else None
        if sheet >= len(previous) or previous[sheet] not in worksheets:
            return None
        return worksheets.index(previous[sheet])
    return None


def inspect_workbook(setup, values, receive):
    files = sources(existing(setup))
    filename = scenario_filename(values.get("filename", ""))
    if Path(filename).suffix.lower() not in EXCEL_SUFFIXES:
        raise ValueError("Choose an Excel workbook to list its worksheets.")
    with TemporaryDirectory(prefix="activity-hub-worksheets-") as temporary:
        path = Path(temporary) / filename
        receive(path)
        worksheets = workbook_worksheets(path)
    return {"worksheets": worksheets, "preferred": preferred_worksheet(files, values.get("replace"), worksheets)}


def upload(setup, values, receive):
    existing(setup)
    filename = scenario_filename(values.get("filename", ""))
    sheet = int(values["sheet"]) if values.get("sheet") else None
    if sheet is not None and sheet < 0:
        raise ValueError("Choose a worksheet from the workbook.")
    separator = values.get("separator")
    if separator and separator not in {";", ",", "\t"}:
        raise ValueError("Choose semicolon, comma or tab-separated values.")
    replacements = json.loads(values.get("replacements", "{}"))
    if not isinstance(replacements, dict) or any(not isinstance(name, str) or name not in bd.databases for name in replacements.values()):
        raise ValueError("Choose existing replacement databases in this Project.")
    folder = Path(bd.projects.dir) / ATTACHMENT_DIRECTORY
    folder.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=folder) as temporary:
        staged = Path(temporary) / filename
        receive(staged)
        destination = folder / uuid4().hex
        destination.mkdir()
        target = destination / filename
        staged.replace(target)
        options = {"replacements": replacements}
        if separator:
            options["separator"] = separator
        try:
            operation = {"operation": "replace", "replace": values["replace"]} if values.get("replace") else {"operation": "add"}
            operation["duplicateConfirmation"] = values.get("duplicateConfirmation")
            return manage(setup, operation, (target, sheet, options))
        except Exception as error:
            target.unlink()
            destination.rmdir()
            if isinstance(error, MissingScenarioDatabases) and error.path != target:
                raise ValueError(f"Review the attached scenario file {error.path.name!r}. {error}") from error
            raise


def export_scenarios(name, target, *, selected_only=True):
    setup = existing(name)
    files = sources(setup)
    if not files:
        raise ValueError("Load a scenario file before exporting scenarios.")
    if selected_only:
        scenarios = active_scenario_data(setup)
    else:
        scenarios, _, _ = scenario_data(files, setup.get(SCENARIO_COMBINE, MODE_PRODUCT))
    data = pd.DataFrame([data_from_index(index) for index in scenarios.index],
                        columns=SUPERSTRUCTURE, index=scenarios.index)
    write_scenario_table(pd.concat([data, scenarios], axis=1), target)


def write_scenario_table(frame, target):
    if target.suffix == ".xlsx":
        with pd.ExcelWriter(target, engine="xlsxwriter", engine_kwargs={
            "options": {"strings_to_formulas": False, "strings_to_urls": False},
        }) as writer:
            frame.to_excel(writer, index=False)
    else:
        frame.to_csv(target, sep=";", index=False)
