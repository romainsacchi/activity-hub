"""Read Brightway Project catalogues and download their selected archives."""

import json
from shutil import copyfileobj
from urllib.error import URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import urlopen

BASE_URL = "https://files.brightway.dev/"
CATALOGUE = "projects-config.json"


def _remote_url(base, filename):
    if not isinstance(base, str) or not isinstance(filename, str) or not filename:
        raise ValueError("Enter a catalogue address and filename.")
    address = urlsplit(urljoin(base.rstrip("/") + "/", filename))
    if address.scheme not in {"http", "https"} or not address.hostname or address.username is not None:
        raise ValueError("Use an HTTP or HTTPS Project catalogue address.")
    return address.geturl()


def remote_catalogue(base=BASE_URL, catalogue=CATALOGUE):
    from bw2io.remote import get_projects

    try:
        with urlopen(_remote_url(base, catalogue), timeout=10) as response:
            records = json.load(response)
    except (URLError, TimeoutError, json.JSONDecodeError) as error:
        raise ValueError("Could not read the Project catalogue. Check its address and try again.") from error
    if not isinstance(records, dict):
        raise TypeError("The catalogue must map Project names to archive filenames.")
    defaults = get_projects(update_config=False) if base.rstrip("/") == BASE_URL.rstrip("/") else {}
    return {**defaults, **{name: filename for name, filename in records.items() if isinstance(filename, str)}}


def download_project_archive(target, name, base=BASE_URL, catalogue=CATALOGUE):
    records = remote_catalogue(base, catalogue)
    if name not in records:
        raise ValueError("Choose an available Project in the remote catalogue.")
    try:
        with urlopen(_remote_url(base, records[name]), timeout=30) as response, target.open("wb") as output:
            copyfileobj(response, output)
    except (URLError, TimeoutError) as error:
        raise ValueError("Could not download the selected Project from its catalogue.") from error
