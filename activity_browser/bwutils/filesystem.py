import platformdirs
from pathlib import Path

def get_package_path() -> Path:
    path = Path(__file__).resolve().parents[1]
    path.mkdir(parents=True, exist_ok=True)
    return path

def get_appdata_path() -> Path:
    path = Path(platformdirs.user_data_dir(appname="ActivityBrowser", appauthor="pylca"))
    path.mkdir(parents=True, exist_ok=True)
    return path

def get_project_path() -> Path:
    import bw2data as bd

    path =  bd.projects.dir
    path.mkdir(parents=True, exist_ok=True)
    return path

def get_project_ab_path() -> Path:
    import bw2data as bd

    path =  Path(bd.projects.dir) / "activity_browser"
    path.mkdir(parents=True, exist_ok=True)
    return path
