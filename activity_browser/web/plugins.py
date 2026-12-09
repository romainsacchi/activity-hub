"""Load explicitly enabled Python packages at startup without a Qt GUI."""

import importlib
import re
import sys
from importlib.abc import MetaPathFinder

PACKAGE = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*")
QT_MODULES = {"qtpy", "PyQt5", "PyQt6", "PySide2", "PySide6", "shiboken6"}


class DesktopPlugin(ImportError):
    pass


class RejectQt(MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname.split(".", 1)[0] in QT_MODULES:
            raise DesktopPlugin(fullname)


def validate_names(values):
    if not isinstance(values, list) or any(not isinstance(name, str) or not PACKAGE.fullmatch(name) for name in values):
        raise ValueError("Enter Python package names with one package per line.")
    return list(dict.fromkeys(values))


def load_enabled(names):
    status = {}
    guard = RejectQt()
    sys.meta_path.insert(0, guard)
    try:
        for name in names:
            try:
                if not isinstance(name, str) or not PACKAGE.fullmatch(name):
                    continue
                if name == "ab_clic.activate":
                    status[name] = "This package requires the desktop plugin API. Open the CLIC workspace in Activity Hub."
                    continue
                module = {"ab_clic": "activity_browser.bwutils.clic_core",
                          "ab_clic.client": "activity_browser.bwutils.clic_core.client"}.get(name, name)
                importlib.import_module(module)
            except DesktopPlugin:
                status[name] = "This package imports Qt. Open its Activity Hub workspace if available."
            except ModuleNotFoundError as error:
                missing = error.name or name
                if missing == "activity_browser.plugins":
                    status[name] = "This package requires the desktop plugin API. Open its Activity Hub workspace if available."
                else:
                    status[name] = f"Install {missing} in the Python environment that runs Activity Hub, then restart."
            except (Exception, SystemExit) as error:  # noqa: BLE001 - isolate third-party import errors
                status[name] = f"Startup import failed ({type(error).__name__}). Check the package installation and restart."
            else:
                status[name] = "Loaded"
    finally:
        sys.meta_path.remove(guard)
    return status
