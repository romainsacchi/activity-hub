"""Prepare and review Impact Category spreadsheet and CSV imports."""

from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

import bw2data as bd
from bw2io.errors import StrategyError
from openpyxl.utils.exceptions import InvalidFileException

from activity_browser.bwutils.impact_categories.ab_lcia_file import (
    ABLCIAImporter,
    export_methods_ab_csv_pair,
    export_methods_ab_xlsx,
    load_ab_csv_pair,
    load_ab_xlsx,
)
from activity_browser.bwutils.impact_categories.bw2io_lcia_file import (
    export_method_bw2io_xlsx,
    export_methods_bw2io_csv_batch,
    load_bw2io_lcia_file,
    read_bw2io_metadata_csv,
    read_bw2io_metadata_xlsx,
)
from activity_browser.bwutils.impact_categories.common import (
    ConflictMode,
    apply_name_conflicts,
    drop_unlinked_exchanges,
    exchange_link_counts,
    split_tuple_path,
    unlinked_exchanges,
)
from activity_browser.bwutils.impact_categories.ecoinvent_lcia import (
    EcoinventLCIAImporter,
)
from activity_browser.bwutils.impact_categories.templates import template_paths

from .impact_categories import existing, name_path

BW2IO_FORMATS = {"bw2io-xlsx", "bw2io-csv"}
BW2IO_METADATA_FIELDS = ("method", "unit", "description")


class ImpactImports:
    def __init__(self):
        self.batches = {}

    def discard_all(self):
        for folder in self.batches.values():
            folder.cleanup()
        self.batches.clear()

    def discard(self, identifier):
        folder = self.batches.pop(identifier, None)
        if folder is not None:
            folder.cleanup()
        return {"discarded": True}

    def upload(self, filename, identifier, receive):
        if not filename or len(filename) > 240 or any(char in filename for char in "/\\:\r\n\0"):
            raise ValueError("Choose a spreadsheet or CSV file from your computer.")
        if Path(filename).suffix.lower() not in {".xlsx", ".csv", ".zip"}:
            raise ValueError("Choose an Excel workbook, CSV file or CSV bundle.")
        if not identifier:
            if len(self.batches) >= 4:
                self.discard(next(iter(self.batches)))
            identifier = uuid4().hex
            self.batches[identifier] = TemporaryDirectory(prefix="activity-hub-categories-")
        folder = self.batches.get(identifier)
        if folder is None:
            raise ValueError("Choose the files again to start a new import.")
        path = Path(folder.name)
        target = path / filename
        try:
            receive(target)
            if target.suffix.lower() == ".zip":
                with ZipFile(target) as archive:
                    for member in archive.infolist():
                        name = member.filename
                        if not member.is_dir() and name.endswith(".csv") and len(name) <= 240 and not any(ch in name for ch in "/\\:\r\n\0"):
                            archive.extract(member, path)
                target.unlink()
        except (BadZipFile, OSError) as error:
            self.discard(identifier)
            raise ValueError("Could not read the uploaded Impact Category file.") from error
        return {"id": identifier}

    def batch_path(self, identifier):
        folder = self.batches.get(identifier)
        if folder is None:
            raise ValueError("Choose the files again to start a new import.")
        return Path(folder.name)

    def metadata(self, values):
        try:
            sources = bw2io_sources(self.batch_path(values.get("id")), values.get("format"))
        except (BadZipFile, InvalidFileException, FileNotFoundError, OSError) as error:
            raise ValueError(f"Could not read the Impact Category metadata. {str(error)[:300]}") from error
        return {"files": [{"filename": path.name, "method": metadata.get("method") or path.stem,
                           "unit": metadata.get("unit", ""), "description": metadata.get("description", "")}
                          for path, metadata in sources]}

    def review(self, values, commit=False):
        identifier = values.get("id")
        folder = self.batch_path(identifier)
        biosphere = values.get("biosphere")
        if not isinstance(biosphere, str) or biosphere not in bd.databases:
            raise ValueError("Choose a biosphere database in the active Project.")
        try:
            data = load_files(folder, values)
            names = [tuple(entry["name"]) for entry in data]
            existing_names = set(bd.methods)
            conflicts = list(dict.fromkeys(name for name in names if name in existing_names))
            mode = ConflictMode(values.get("conflict", "skip"))
            prefix = values.get("prefix", "").strip()
            renames = conflict_renames(values.get("renames", []), set(conflicts))
            data = apply_name_conflicts(data, existing_names, mode=mode, prefix=prefix, renames=renames)
            destinations = [tuple(entry["name"]) for entry in data]
            replacements = [name for name in destinations if name in existing_names]
            if len(set(destinations)) != len(destinations) or (mode != ConflictMode.OVERWRITE and replacements):
                raise ValueError("The imported names must be unique. Change the conflicting names or choose another prefix.")
            importer = ABLCIAImporter(data, biosphere=biosphere)
            importer.apply_strategies()
        except (BadZipFile, InvalidFileException, FileNotFoundError, OSError, StrategyError) as error:
            raise ValueError(f"Could not prepare the Impact Categories. {str(error)[:300]}") from error
        linked, unlinked = exchange_link_counts(importer.data)
        unmatched = [{"method": item["method"], "name": item.get("name", ""),
                      "categories": item.get("categories") or [], "amount": item["amount"]}
                     for item in unlinked_exchanges(importer.data)]
        report = {"names": destinations, "conflicts": conflicts, "replacements": replacements,
                  "linked": linked, "unlinked": unlinked, "unmatched": unmatched}
        if commit:
            for key, names in (("reviewedNames", destinations), ("reviewedReplacements", replacements)):
                if key in values and values[key] != [list(name) for name in names]:
                    raise ValueError("The import destinations changed. Review the Impact Categories again before importing.")
            if not destinations:
                raise ValueError("No Impact Categories are eligible to import.")
            if replacements and values.get("confirmed") is not True:
                raise ValueError("Confirm replacement of existing Impact Categories.")
            if unlinked:
                if values.get("dropUnlinked") is not True:
                    raise ValueError("Review and confirm how to handle unmatched characterization factors.")
                importer.data = drop_unlinked_exchanges(importer.data)
            backup = {name: (dict(bd.methods[name]), bd.Method(name).load()) for name in destinations if name in bd.methods}
            try:
                importer.write_methods(overwrite=mode == ConflictMode.OVERWRITE, verbose=False)
            except Exception:
                for name in destinations:
                    if name in bd.methods:
                        bd.Method(name).deregister()
                    if name in backup:
                        metadata, rows = backup[name]
                        method = bd.Method(name)
                        method.register(**metadata)
                        method.write(rows)
                raise
            self.discard(identifier)
        return report


def conflict_renames(rows, conflicts):
    if not isinstance(rows, list):
        raise ValueError("Provide a list of changes to conflicting Impact Category names.")
    renames = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("destination"), str):
            raise ValueError("Enter a new name for each Impact Category you want to rename.")
        source = name_path(row.get("source"))
        if source not in conflicts or source in renames:
            raise ValueError("Rename each conflicting Impact Category once. Review the current conflicts before importing.")
        renames[source] = name_path(list(split_tuple_path(row["destination"])))
    return renames


def load_files(folder, values):
    kind = values.get("format")
    if kind in BW2IO_FORMATS:
        data = load_bw2io(folder, values)
    else:
        xlsx = sorted(folder.glob("*.[xX][lL][sS][xX]"))
        csv = sorted(folder.glob("*.[cC][sS][vV]"))
        if kind == "ab-xlsx" and xlsx:
            data = [entry for path in xlsx for entry in load_ab_xlsx(path)]
        elif kind == "ab-csv" and csv:
            data = [entry for path in csv if path.name.lower().endswith(".cfs.csv") for entry in load_ab_csv_pair(path)]
        elif kind == "ecoinvent-xlsx" and xlsx:
            data = [entry for path in xlsx for entry in EcoinventLCIAImporter.setup_with_ei_excel(str(path), values["biosphere"]).data]
        else:
            raise ValueError("Choose files that match the selected interchange format.")
    if not data:
        raise ValueError("No Impact Categories were found in the selected files.")
    for entry in data:
        name_path(list(entry["name"]))
        for factor in entry.get("exchanges", []):
            if not isfinite(factor["amount"]):
                raise ValueError(f"Enter a finite amount for {factor['name']!r}.")
    return data


def bw2io_sources(folder, kind):
    if kind == "bw2io-xlsx":
        sources = [(path, read_bw2io_metadata_xlsx(path) or {}) for path in sorted(folder.glob("*.[xX][lL][sS][xX]"))]
    elif kind == "bw2io-csv":
        files = sorted(folder.glob("*.[cC][sS][vV]"))
        sidecars = [path for path in files if path.name.lower() == "metadata.csv" or path.name.lower().endswith(".metadata.csv")]
        tables = [path for path in files if path not in sidecars]
        sources = []
        for path in tables:
            metadata = next((item for sidecar in sidecars if (item := read_bw2io_metadata_csv(sidecar, cf_filename=path.name))), None)
            if metadata is None and len(tables) == len(sidecars) == 1:
                metadata = read_bw2io_metadata_csv(sidecars[0])
            sources.append((path, metadata or {}))
    else:
        raise ValueError("Choose a bw2io Excel or CSV format to review file metadata.")
    if not sources:
        raise ValueError("Choose bw2io files containing characterization factors for the selected format.")
    return sources


def load_bw2io(folder, values):
    sources = bw2io_sources(folder, values.get("format"))
    edits = values.get("fileMetadata", {})
    if not isinstance(edits, dict) or set(edits) - {path.name for path, _ in sources}:
        raise ValueError("Edit metadata only for the uploaded bw2io files.")
    data = []
    for path, metadata in sources:
        fields = edits.get(path.name, {})
        if not isinstance(fields, dict) or any(key not in BW2IO_METADATA_FIELDS or not isinstance(value, str)
                                               for key, value in fields.items()):
            raise ValueError(f"Enter a method name, unit and description as text for {path.name}.")
        method = fields.get("method", metadata.get("method") or path.stem)
        parts = values.get("name") if len(sources) == 1 and "method" not in fields else None
        parts = parts or list(split_tuple_path(method))
        if not parts:
            raise ValueError(f"Enter an Impact Category name for {path.name}.")
        unit = fields.get("unit", metadata.get("unit", values.get("unit", ""))) or ""
        description = fields.get("description", metadata.get("description", values.get("description", ""))) or ""
        if not isinstance(unit, str) or not isinstance(description, str):
            raise ValueError(f"Enter the unit and description as text for {path.name}.")
        data.extend(load_bw2io_lcia_file(path, name=name_path(parts), unit=unit.strip(), description=description.strip()))
    if len({entry["name"] for entry in data}) != len(data):
        raise ValueError("Choose a unique Impact Category name for each bw2io file.")
    return data


def download_files(folder, kind, names=None):
    if names is None:
        files = template_paths(kind)
    else:
        names = [existing(name).name for name in names]
        if not names:
            raise ValueError("Choose Impact Categories to export.")
        if kind == "ab-xlsx":
            files = [export_methods_ab_xlsx(names, folder / "impact-categories.xlsx")]
        elif kind == "ab-csv":
            files = export_methods_ab_csv_pair(names, folder / "impact-categories")
        elif kind == "bw2io-xlsx" and len(names) == 1:
            files = [export_method_bw2io_xlsx(names[0], folder / "impact-category.xlsx")]
        elif kind == "bw2io-csv":
            files = export_methods_bw2io_csv_batch(names, folder)
        else:
            raise ValueError("Choose a supported export format. The bw2io Excel format exports one category per file.")
    if len(files) == 1:
        return files[0], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    target = folder / "impact-category-files.zip"
    with ZipFile(target, "w") as archive:
        for path in files:
            archive.write(path, path.name)
    return target, "application/zip"
