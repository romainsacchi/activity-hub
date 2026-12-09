"""Use the existing Activity Hub settings with a browser editing surface."""

import sqlite3
from contextlib import closing
from pathlib import Path

from activity_browser.bwutils.plot_palette import DEFAULT_PLOT_PALETTE, PLOT_PALETTES, categorical_palette
from activity_browser.bwutils.settings import Settings, defaults

GROUPS = ("startup", "appearance", "metadatastore", "plugins")
VIEWS = {"overview", "databases", "categories", "setups", "parameters", "outputs", "settings"}
PANE_TAB_POSITIONS = ("top", "bottom", "left", "right")
DEFAULT_FLOW_COLUMNS = ("amount", "unit", "product", "provider", "location", "type")
FLOW_COLUMNS = {*DEFAULT_FLOW_COLUMNS, "categories", "database",
                "allocation", "properties", "formula", "comment", "uncertainty"}


def projects_in_directory(directory, *, allow_new=False):
    if not isinstance(directory, str) or not directory.strip():
        raise ValueError("Enter an existing Brightway data directory.")
    path = Path(directory).expanduser().resolve()
    database = path / "projects.db"
    if not database.is_file():
        if allow_new and path.is_dir() and not database.exists() and not database.is_symlink():
            return {"directory": str(path), "projects": ["default"], "needsInitialization": True}
        raise ValueError("This directory does not contain a Brightway Project registry.")
    try:
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as connection:
            rows = connection.execute('SELECT "name" FROM "projectdataset"').fetchall()
    except sqlite3.DatabaseError as error:
        raise ValueError("The selected directory has an unreadable Brightway Project registry.") from error
    return {"directory": str(path), "projects": sorted((row[0] for row in rows), key=str.casefold)}


def load():
    settings = Settings()
    settings.load_global_settings()
    values = {key: {**defaults[key], **settings.global_config.get(key, {})} for key in GROUPS}
    if values["appearance"]["plot_palette"] not in PLOT_PALETTES:
        values["appearance"]["plot_palette"] = DEFAULT_PLOT_PALETTE
    if values["appearance"]["pane_tab_position"] not in PANE_TAB_POSITIONS:
        values["appearance"]["pane_tab_position"] = defaults["appearance"]["pane_tab_position"]
    return values


def with_plot_palette(values):
    from matplotlib.colors import to_hex

    palette = categorical_palette(values["appearance"]["plot_palette"])
    return {**values, "plotPalettes": PLOT_PALETTES, "plotColors": [to_hex(color) for color in palette]}


def save_flow_columns(values):
    direction = values.get("direction")
    if direction not in ("input", "output"):
        raise ValueError("Choose the Inputs or Outputs table.")
    initial = values.get("columns", list(DEFAULT_FLOW_COLUMNS))
    if not isinstance(initial, list) or any(not isinstance(name, str) or name not in FLOW_COLUMNS for name in initial):
        raise ValueError("Choose available Flow columns.")
    if "column" in values:
        column, visible = values["column"], values.get("visible")
        if not isinstance(column, str) or column not in FLOW_COLUMNS or type(visible) is not bool:
            raise ValueError("Choose a Flow column and whether to show it.")

    settings = Settings()
    appearance = load()["appearance"]
    existing = appearance["flow_columns"]
    columns = set(existing.get(direction, initial))
    if "column" in values:
        if visible:
            columns.add(column)
        else:
            columns.discard(column)
    selected = sorted(columns)
    if selected != existing.get(direction):
        settings.global_config["appearance"] = {**appearance, "flow_columns": {**existing, direction: selected}}
        try:
            settings.save_global()
        except OSError:
            settings.load_global_settings()
            raise
    return {"columns": selected}


def save(values):
    settings = Settings()
    current = load()
    proposed = {key: {**current[key], **values.get(key, {})} for key in GROUPS}
    proposed["appearance"]["flow_columns"] = current["appearance"]["flow_columns"]
    if values.get("restoreDefaults") is True:
        proposed = {key: {**current[key], **defaults[key]} for key in GROUPS}
        proposed["startup"]["web_view"] = "overview"

    from .plugins import validate_names

    plugins = proposed["plugins"]
    plugins["enabled_plugins"] = validate_names(plugins.get("enabled_plugins", []))
    startup = proposed["startup"]
    choices = projects_in_directory(startup["brightway_directory"], allow_new=values.get("initializeDirectory") is True)
    if startup["startup_project"] not in choices["projects"]:
        if values.get("restoreDefaults") is True and choices["projects"]:
            startup["startup_project"] = choices["projects"][0]
        else:
            raise ValueError("Choose an existing startup Project in that directory.")
    view = startup.get("web_view", "overview")
    if not isinstance(view, str) or view not in VIEWS:
        raise ValueError("Choose an available startup view.")
    for key in ("shown_pages", "shown_panes"):
        entries = startup[key]
        if not isinstance(entries, list) or any(not isinstance(name, str) for name in entries):
            raise ValueError("Startup pages and Overview panels must be lists of names.")
    removed_directories = values.get("removeSavedDirectories", [])
    if not isinstance(removed_directories, list) or any(
        not isinstance(path, str) or not path.strip() for path in removed_directories
    ):
        raise ValueError("Saved Brightway directories must be paths.")
    saved_directories = [
        path for path in startup.get("saved_brightway_directories", []) if path not in removed_directories
    ]
    startup["brightway_directory"] = choices["directory"]
    startup["saved_brightway_directories"] = list(dict.fromkeys([*saved_directories, choices["directory"]]))
    if proposed["appearance"]["theme"] not in {"default", "light", "dark"}:
        raise ValueError("Choose the system, light, or dark appearance.")
    if proposed["appearance"]["plot_palette"] not in PLOT_PALETTES:
        raise ValueError("Choose an available plot palette.")
    if proposed["appearance"]["pane_tab_position"] not in PANE_TAB_POSITIONS:
        raise ValueError("Choose an available position for open views.")
    settings.global_config.update(proposed)
    try:
        settings.save_global()
    except OSError:
        settings.load_global_settings()
        raise
    return proposed
