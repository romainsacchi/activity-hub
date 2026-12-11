# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Activity Hub stand-alone builds (onedir)."""
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files, copy_metadata
from importlib.metadata import version
from importlib.util import find_spec
from packaging.version import Version

# SPECPATH is injected by PyInstaller when this file is executed.
spec_root = Path(SPECPATH).resolve()
license_file = spec_root / "LICENSE.txt"
copyright_file = spec_root / "COPYRIGHT.txt"
icon_ico = spec_root / "activity_browser" / "static" / "icons" / "main" / "activitybrowser.ico"
icon_png = spec_root / "activity_browser" / "static" / "icons" / "main" / "activityhub-slate-vermilion.png"
if sys.platform == "win32":
    icon_ico = spec_root / "packaging" / "windows" / "activity-hub.ico"

binaries = []
extra_datas = []
extra_hiddenimports = []


def _collect_prefix_libs(patterns, dest, *, resolve=False):
    """Collect ``(src, dest)`` pairs for shared libs under ``sys.prefix``."""
    out = []
    for pattern in patterns:
        for path in Path(sys.prefix).glob(pattern):
            if path.is_file() or path.is_symlink():
                out.append((str(path.resolve() if resolve else path), dest))
    return out


# Keep freeze-env relative layout inside onedir / .app ``_internal``.
if sys.platform == "win32" or sys.platform.startswith("linux"):
    try:
        d, b, h = collect_all("pypardiso")
        extra_datas += d
        binaries += b
        extra_hiddenimports += h
    except Exception as exc:  # pragma: no cover - packaging diagnostics
        print(f"WARNING: collect_all(pypardiso) failed: {exc}")

    if sys.platform == "win32":
        binaries += _collect_prefix_libs(
            (
                "Library/bin/mkl_*.dll",
                "Library/bin/libiomp*.dll",
                "Library/bin/libimalloc.dll",
                "Library/bin/tbb*.dll",
                "Library/bin/tbbmalloc*.dll",
            ),
            "Library/bin",
        )
    else:
        binaries += _collect_prefix_libs(
            ("lib/libmkl_*.so*", "lib/libiomp*.so*", "lib/libtbb*.so*"),
            "lib",
        )

    if not any("mkl_rt" in Path(src).name for src, _ in binaries):
        raise SystemExit(
            "Fast solver libs not found under sys.prefix "
            f"({sys.prefix}). On Windows/Linux x86_64 install pypardiso "
            "(pulls in the pip `mkl` package) before running PyInstaller."
        )

elif sys.platform == "darwin":
    try:
        d, b, h = collect_all("scikits.umfpack")
        extra_datas += d
        binaries += b
        extra_hiddenimports += h
    except Exception as exc:  # pragma: no cover - packaging diagnostics
        raise SystemExit(
            f"collect_all(scikits.umfpack) failed: {exc}. "
            "Install scikit-umfpack (conda-forge) into the freeze env before PyInstaller."
        ) from exc

    binaries += _collect_prefix_libs(
        (
            "lib/libumfpack*.dylib*",
            "lib/libsuitesparseconfig*.dylib*",
            "lib/libamd*.dylib*",
            "lib/libcamd*.dylib*",
            "lib/libcolamd*.dylib*",
            "lib/libccolamd*.dylib*",
            "lib/libcholmod*.dylib*",
        ),
        "lib",
        resolve=True,
    )
    required = ("libumfpack", "libsuitesparseconfig", "libamd")
    missing = [
        name
        for name in required
        if not any(Path(src).name.startswith(name) for src, _ in binaries)
    ]
    if missing:
        raise SystemExit(
            "Fast solver libs missing under sys.prefix "
            f"({sys.prefix}): {', '.join(missing)}. Install scikit-umfpack "
            "from conda-forge before running PyInstaller."
        )

block_cipher = None

# collect_all pulls package data *and* modules. Using only collect_data_files
# creates an on-disk activity_browser/ tree without .py files, which shadows
# the frozen package (namespace package) and breaks imports like __main__.
excluded_modules = ["qtpy", "PySide6", "PySide2", "PyQt6", "PyQt5", "shiboken6"]
if sys.platform == "win32":
    # WMI can omit CPU Architecture and abort platform inspection during an edges run.
    # Without _wmi, Python uses its environment and registry fallback.
    excluded_modules.append("_wmi")
ab_datas, ab_binaries, ab_hiddenimports = collect_all("activity_browser")
for distribution in ("activity-hub", "bw2data", "bw2io", "bw2calc"):
    ab_datas += copy_metadata(distribution)
# Publishing into a fresh Project initializes bw2io's migrations from these files.
ab_datas += collect_data_files("bw2io", subdir="data")
# Tabulator resolves its loaders and parsers by import path when reading a scenario package.
for workspace_package in ("edges", "pathways", "premise", "shrecc", "tabulator", "trails"):
    if find_spec(workspace_package) is not None:
        workspace_data, workspace_binaries, workspace_imports = collect_all(workspace_package)
        ab_datas += workspace_data
        ab_binaries += workspace_binaries
        ab_hiddenimports += workspace_imports
# Scenario preparation and readers load geographic definitions and schemas at runtime.
for support_package in (
    "constructive_geometries", "country_converter", "datapackage", "pycountry", "tableschema", "wurst",
):
    if find_spec(support_package) is not None:
        ab_datas += collect_data_files(support_package)
binaries += ab_binaries
ab_datas += extra_datas

if license_file.exists():
    ab_datas.append((str(license_file), "."))
if copyright_file.exists():
    ab_datas.append((str(copyright_file), "."))

hiddenimports = sorted(
    set(
        ab_hiddenimports
        + extra_hiddenimports
        + [
            "activity_browser",
            "activity_browser.__main__",
            "bw2data",
            "bw2io",
            "bw2calc",
            "pypardiso",
            "scikits.umfpack",
        ]
    )
)

a = Analysis(
    ["run-activity-browser.py"],
    pathex=[],
    binaries=binaries,
    datas=ab_datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excluded_modules,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

# Windows: keep a console so startup failures are visible (stderr).
# macOS: console=True makes PyInstaller set LSBackgroundOnly=True on the .app,
# so Launch Services treats AB as a background agent and Finder launches leave
# a Terminal/bash window after the splash. Use a windowed bundle instead.
# Linux: console has no Finder equivalent; keep True for AppImage stderr.
_console = sys.platform != "darwin"
# Premise prints Unicode progress messages even when job output is redirected.
python_options = [("X utf8", None, "OPTION")] if sys.platform == "win32" else []

exe = EXE(
    pyz,
    a.scripts,
    python_options,
    exclude_binaries=True,
    name="activity-browser",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    # UPX packing commonly triggers browser/AV false positives on Windows.
    upx=False,
    console=_console,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(icon_ico) if icon_ico.exists() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="activity-browser",
)

if sys.platform == "darwin":
    bundle_version = Version(version("activity-hub")).base_version
    app = BUNDLE(
        coll,
        name="Activity Hub.app",
        icon=str(icon_png),
        bundle_identifier="org.activity-browser.ActivityBrowser",
        info_plist={
            "CFBundleName": "Activity Hub",
            "CFBundleDisplayName": "Activity Hub",
            "CFBundleShortVersionString": bundle_version,
            "CFBundleVersion": bundle_version,
            "NSHighResolutionCapable": True,
            # Belt-and-suspenders if console is ever flipped back to True.
            "LSBackgroundOnly": False,
        },
    )
