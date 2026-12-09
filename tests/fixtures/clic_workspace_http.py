"""Script loaded only by the CLIC test interpreter to simulate HTTP responses."""

import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from requests import Response, Session


VERSION = {
    "id": 42, "dataset_slug": "synthetic", "name": "Synthetic foreground",
    "semantic_version": "1.0.0", "selected_license": "CC-BY-4.0",
    "location": "CH", "reference_product": "product", "downloads_available": True,
    "description": "Catalogue fixture for an importable inventory.",
}
NONCOMMERCIAL = {
    **VERSION, "id": 43, "name": "Non-commercial foreground",
    "selected_license": "CC-BY-NC-4.0",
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


def _request(self, method, url, *, headers, **kwargs):
    path = urlsplit(url).path
    if path == "/api/datasets/":
        params = kwargs["params"]
        versions = [VERSION, NONCOMMERCIAL]
        if "location" in params:
            versions = [version for version in versions if version["location"] == params["location"]]
        data = {"next": None, "previous": None, "page": params["page"],
                "results": [{"latest_published_version": version} for version in versions]}
    elif path == "/api/versions/43/":
        data = NONCOMMERCIAL
    else:
        assert headers == {"Authorization": "Bearer synthetic-token"}
        if (method, path) == ("POST", "/api/versions/42/brightway-json-jobs/"):
            assert kwargs["json"] == TARGET
            data = {"status": "queued", "status_url": "/status/42/"}
        elif path == "/status/42/":
            data = (
                {"status": "succeeded", "result_url": "/inventory/42/"}
                if Path(os.environ["AB_TEST_CLIC_SERVER_READY"]).exists()
                else {"status": "queued", "status_url": path}
            )
        elif path == "/inventory/42/":
            data = PACKAGE
        else:
            raise AssertionError(f"Unexpected test request {method} {path}")
    response = Response()
    response.status_code = 200
    response._content = json.dumps(data).encode()
    return response


Session.request = _request
