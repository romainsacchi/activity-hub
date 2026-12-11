"""Script loaded only by the CLIC test interpreter to simulate HTTP responses."""

import json
import os
from copy import deepcopy
from pathlib import Path
from urllib.parse import urlsplit

from requests import Response, Session


VERSION = {
    "id": 42, "dataset_slug": "synthetic", "name": "Synthetic foreground",
    "semantic_version": "1.0.0", "selected_license": "CC-BY-4.0",
    "location": "CH", "reference_product": "product", "downloads_available": True,
    "description": "Catalogue fixture for an importable inventory. " * 35,
    "authors": [{"name": "Ada Example"}, {"name": "Grace Example"}],
}
NONCOMMERCIAL = {
    **VERSION, "id": 43, "name": "Non-commercial foreground", "dataset_slug": "noncommercial",
    "selected_license": "CC-BY-NC-4.0",
}
OLDER = {**VERSION, "id": 41, "semantic_version": "0.9.0", "original_doi": "10.5555/clic-fixture-legacy",
         "location": "GB", "discovery_metadata": {"inventory_reference_year": 2019}}
SOURCE = {
    "authors": [{"name": "Ada Example"}, {"name": "Second Author"}],
    "discovery_metadata": {
        "projects": [{"name": "Raw materials inventory", "acronym": "RAWCLIC"}],
        "publications": [{"relation": "primary_source", "title": "Zinc inventories",
                          "authors": [{"name": "Grace Example"}]}],
    },
}
TARGET = {"family": "ecoinvent", "version": "3.12", "system_model": "cutoff"}
PACKAGE = {
    "schema": "clic.brightway-json",
    "schema_version": "1.2",
    "resolved_target": TARGET,
    "package": {
        "suggested_database_name": "Synthetic CLIC foreground",
        "root_version_ids": [42],
        "included_version_ids": [42],
        "focal_activity_codes": ["product"],
    },
    "activities": [{
        "name": "Synthetic foreground", "code": "product", "type": "process",
        "reference product": "product", "location": "CH", "unit": "kilogram",
        "provenance": {"dataset_slug": "synthetic", "semantic_version": "1.0.0"},
        "exchanges": [
            {"type": "production", "amount": 1, "input": {"database": "__clic__", "code": "product"}},
            {"type": "technosphere", "amount": 2, "name": "Test supply", "reference product": "input",
             "location": "CH", "unit": "kilogram"},
        ],
    }],
}


def catalogue_versions():
    versions = [VERSION, NONCOMMERCIAL]
    for group, location, count in (("A", "US", 28), ("B", "CH", 27)):
        for number in range(1, count + 1):
            version_id = (100 if group == "A" else 200) + number
            versions.append({**VERSION, **SOURCE, "id": version_id, "location": location,
                             "name": f"{group} zinc {number:02}", "dataset_slug": f"zinc-{version_id}",
                             "selected_license": {201: "CC-BY-NC-4.0", 202: ""}.get(version_id, "CC-BY-4.0"),
                             "published_at": f"2026-05-{number:02}T00:00:00Z"})
    versions.extend([
        {**VERSION, **SOURCE, "id": 300, "name": "Zinc from another author", "dataset_slug": "other-author",
         "authors": [{"name": "Other Author"}]},
        {**VERSION, **SOURCE, "id": 301, "name": "Zinc from another project", "dataset_slug": "other-project",
         "discovery_metadata": {"projects": [{"name": "Other Project"}]}},
    ])
    return versions


def paged_catalogue(params):
    versions = catalogue_versions()
    for field in ("name", "author", "project", "location"):
        if not (needle := params.get(field)):
            continue
        def value(item):
            if field == "author":
                return " ".join(author["name"] for author in item.get("authors", []))
            if field == "project":
                return " ".join(" ".join(project.values()) for project in item.get("discovery_metadata", {}).get("projects", []))
            return item.get(field, "")
        versions = [item for item in versions if needle.casefold() in value(item).casefold()]
    order = params.get("sort", "newest")
    column = "name" if order.startswith("name_") else "published_at"
    versions.sort(key=lambda item: (item.get(column, "").casefold(), item["id"]), reverse=order in {"name_desc", "newest"})
    size = min(25, params["page_size"])
    page = params["page"]
    total = max(1, (len(versions) + size - 1) // size)
    return {"page": page, "page_size": size, "count": len(versions), "total_pages": total,
            "next": page + 1 if page < total else None, "previous": page - 1 if page > 1 else None,
            "results": [{"latest_published_version": item} for item in versions[(page - 1) * size:page * size]]}


def _request(self, method, url, *, headers, **kwargs):
    path = urlsplit(url).path
    status = 200
    if path == "/api/datasets/" and os.environ.get("AB_TEST_CLIC_CATALOGUE_PAGED"):
        data = paged_catalogue(kwargs["params"])
    elif path == "/api/datasets/":
        params = kwargs["params"]
        versions = [VERSION, NONCOMMERCIAL]
        if "location" in params:
            versions = [version for version in versions if version["location"] == params["location"]]
        data = {"next": None, "previous": None, "page": params["page"], "page_size": 25,
                "count": len(versions), "total_pages": 1,
                "results": [{"latest_published_version": version} for version in versions]}
    elif path == "/api/datasets/synthetic/":
        data = {"latest_published_version": VERSION, "published_versions": [VERSION, OLDER]}
    elif path == "/api/versions/41/":
        withdrawn = Path(os.environ["AB_TEST_CLIC_SERVER_READY"]).with_name("old-version-withdrawn").exists()
        data = {**OLDER, "downloads_available": not withdrawn, "dataset_status": "withdrawn" if withdrawn else "active"}
    elif path == "/api/versions/42/":
        data = VERSION
    elif path == "/api/versions/43/":
        data = NONCOMMERCIAL
    elif method == "GET" and path.startswith("/api/datasets/"):
        slug = path.rstrip("/").rsplit("/", 1)[-1]
        item = next((item for item in catalogue_versions() if item["dataset_slug"] == slug), None)
        status, data = (200, {"latest_published_version": item, "published_versions": [item]}) if item else (404, {})
    elif method == "GET" and path.startswith("/api/versions/"):
        version_id = int(path.rstrip("/").rsplit("/", 1)[-1])
        item = next((item for item in catalogue_versions() if item["id"] == version_id), None)
        status, data = (200, item) if item else (404, {})
    else:
        assert headers == {"Authorization": "Bearer synthetic-token"}
        if method == "POST" and path in {f"/api/versions/{version}/brightway-json-jobs/" for version in (41, 42)}:
            version_id = int(path.split("/")[3])
            assert kwargs["json"] == ({**TARGET, "version": "3.10.1"} if version_id == 41 else TARGET)
            data = {"status": "queued", "status_url": f"/status/{version_id}/"}
        elif path in {"/status/41/", "/status/42/"}:
            version_id = int(path.rstrip("/").rsplit("/", 1)[-1])
            data = (
                {"status": "succeeded", "result_url": f"/inventory/{version_id}/"}
                if Path(os.environ["AB_TEST_CLIC_SERVER_READY"]).exists()
                else {"status": "queued", "status_url": path}
            )
        elif path in {"/inventory/41/", "/inventory/42/"}:
            version_id = int(path.rstrip("/").rsplit("/", 1)[-1])
            data = {**PACKAGE, "resolved_target": {**TARGET, "version": "3.10.1"} if version_id == 41 else TARGET,
                    "package": {**PACKAGE["package"], "root_version_ids": [version_id], "included_version_ids": [version_id]},
                    "activities": [{**activity, "provenance": {**activity["provenance"],
                                     "semantic_version": "0.9.0" if version_id == 41 else "1.0.0"}} for activity in PACKAGE["activities"]]}
            if Path(os.environ["AB_TEST_CLIC_SERVER_READY"]).with_name("unresolved-export").exists():
                data = deepcopy(data)
                data["activities"][0]["exchanges"][1]["name"] = "Missing fixture supplier"
        else:
            raise AssertionError(f"Unexpected test request {method} {path}")
    response = Response()
    response.status_code = status
    response._content = json.dumps(data).encode()
    return response


Session.request = _request
