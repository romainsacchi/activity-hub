"""Exercise Activity Hub through its preview launcher and browser-facing HTTP."""

import csv
import json
import os
import sqlite3
import subprocess
import sys
import time
from contextlib import closing, contextmanager
from datetime import datetime
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from importlib.util import find_spec
from io import BytesIO, StringIO
from pathlib import Path
from threading import Thread
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import ProxyHandler, Request, build_opener

import pytest

LAUNCH = [sys.executable, "-m", "activity_browser", "--web", "--no-browser"]
OPENER = build_opener(ProxyHandler({}))


@pytest.fixture
def preview_environment(tmp_path):
    data = tmp_path / "brightway"
    data.mkdir()
    env = {
        **os.environ,
        "BRIGHTWAY2_DIR": str(data),
        "ACTIVITY_HUB_RUNTIME_DIR": str(tmp_path / "runtime"),
        "MPLCONFIGDIR": str(tmp_path / "matplotlib"),
        "ACTIVITY_HUB_TEST_SETTINGS": str(tmp_path / "appdata"),
        "ACTIVITY_HUB_TEST_JOB_GATE": str(tmp_path / "hold-job"),
        "ACTIVITY_HUB_TEST_PUBLISH_GATE": str(tmp_path / "hold-publication"),
        "ACTIVITY_HUB_TEST_PUBLISH_FAILURE": str(tmp_path / "fail-publication"),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    # Exercise the preview with loopback-only connections and no importable Qt.
    guard = tmp_path / "sitecustomize.py"
    guard.write_text(
        "import ipaddress, os, sys, time, platformdirs\n"
        "from importlib.abc import MetaPathFinder\n"
        "from pathlib import Path\n"
        "class NoQt(MetaPathFinder):\n"
        "    def find_spec(self, fullname, path=None, target=None):\n"
        "        if fullname.split('.', 1)[0] in {'qtpy', 'PySide6', 'PyQt6', 'PySide2', 'PyQt5', 'shiboken6'}:\n"
        "            raise ModuleNotFoundError(f'Qt is unavailable in the browser fixture: {fullname}', name=fullname)\n"
        "sys.meta_path.insert(0, NoQt())\n"
        "def local_connection(event, args):\n"
        "    if event == 'socket.connect' and isinstance(args[1], tuple):\n"
        "        if not ipaddress.ip_address(args[1][0]).is_loopback:\n"
        "            raise OSError('This test has no internet connection')\n"
        "sys.addaudithook(local_connection)\n"
        "real_appdata = platformdirs.user_data_dir\n"
        "def appdata(appname=None, *args, **kwargs):\n"
        "    if appname == 'ActivityBrowser': return os.environ['ACTIVITY_HUB_TEST_SETTINGS']\n"
        "    return real_appdata(appname, *args, **kwargs)\n"
        "platformdirs.user_data_dir = appdata\n"
        "if os.environ.get('ACTIVITY_HUB_WORKER') == '1':\n"
        "    gate = Path(os.environ['ACTIVITY_HUB_TEST_JOB_GATE'])\n"
        "    while gate.exists(): time.sleep(0.05)\n"
        "    if len(sys.argv) > 1 and Path(sys.argv[1]).name == 'publish-request.json':\n"
        "        gate = Path(os.environ['ACTIVITY_HUB_TEST_PUBLISH_GATE'])\n"
        "        failure = Path(os.environ['ACTIVITY_HUB_TEST_PUBLISH_FAILURE'])\n"
        "        fail_after_first = failure.is_file() and failure.read_text() == 'after-first'\n"
        "        if gate.exists() or fail_after_first:\n"
        "            from activity_browser.web import ecoinvent, inventory_files, publication\n"
        "            mark = publication.mark_destination\n"
        "            def hold_or_interrupt(folder, name):\n"
        "                if fail_after_first and (folder / 'publication.json').is_file():\n"
        "                    os._exit(7)\n"
        "                if gate.exists():\n"
        "                    gate.with_suffix('.ready').touch()\n"
        "                    while gate.exists(): time.sleep(0.05)\n"
        "                mark(folder, name)\n"
        "            ecoinvent.mark_destination = inventory_files.mark_destination = hold_or_interrupt\n"
        "        if failure.is_file() and not fail_after_first:\n"
        "            from activity_browser.web import inventory_files\n"
        "            publish = inventory_files.run_inventory_publication\n"
        "            def fail_after_write(config, folder):\n"
        "                publish(config, folder)\n"
        "                os._exit(7)\n"
        "            inventory_files.run_inventory_publication = fail_after_write\n",
        encoding="utf-8",
    )
    env["PYTHONPATH"] = os.pathsep.join([str(tmp_path), str(Path.cwd())])
    prepared = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("fixtures") / "web_preview_project.py")],
        env=env,
        timeout=40,
        check=False,
        capture_output=True,
        text=True,
    )
    assert prepared.returncode == 0, prepared.stderr
    return env, tmp_path / "launcher.log"


def browser_request(url, path, payload=None, *, upload=None):
    address = urlsplit(url)
    origin = f"{address.scheme}://{address.netloc}"
    headers = {"Authorization": f"Bearer {address.fragment}"}
    body = None
    if payload is not None:
        body = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    if upload is not None:
        body = upload
        headers["Content-Type"] = "application/octet-stream"
    return OPENER.open(Request(origin + path, body, headers), timeout=10)


@contextmanager
def running_preview(env, log):
    with log.open("w", encoding="utf-8") as output:
        process = subprocess.Popen(
            LAUNCH, env=env, stdout=output, stderr=subprocess.STDOUT, text=True
        )
        try:
            deadline = time.monotonic() + 35
            while time.monotonic() < deadline:
                lines = log.read_text(encoding="utf-8").splitlines()
                url = next((line for line in lines if line.startswith("http://")), None)
                if url:
                    break
                if process.poll() is not None:
                    pytest.fail("Preview launcher exited before opening:\n" + "\n".join(lines))
                time.sleep(0.05)
            else:
                pytest.fail("Preview launcher did not open:\n" + "\n".join(lines))
            yield url
        finally:
            if process.poll() is None:
                process.terminate()
            process.wait(timeout=15)


@pytest.fixture
def browser_session(preview_environment):
    env, log = preview_environment
    with running_preview(env, log) as url:
        yield url, env


def test_launch_reuses_same_local_session_and_existing_project(browser_session):
    url, env = browser_session
    assert urlsplit(url).hostname == "127.0.0.1"
    with browser_request(url, "/") as page:
        assert b"Activity Hub" in page.read()
    with browser_request(url, "/api/project", {"name": "Alpine materials"}) as reply:
        state = json.load(reply)
    assert state["project"] == "Alpine materials"
    assert Path(state["directory"]).samefile(env["BRIGHTWAY2_DIR"])
    assert [db["name"] for db in state["databases"]] == ["biosphere", "inventory"]

    relaunched = subprocess.run(
        LAUNCH, env=env, timeout=15, check=True, capture_output=True, text=True
    )
    assert url in relaunched.stdout.splitlines()
    with browser_request(url, "/api/project") as reply:
        assert json.load(reply)["project"] == "Alpine materials"


def test_editing_a_flow_persists_and_invalid_amount_leaves_it_intact(browser_session):
    url, _ = browser_session
    with browser_request(url, "/api/project", {"name": "Alpine materials"}) as reply:
        assert json.load(reply)["project"] == "Alpine materials"
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [activity] = json.load(reply)["activities"]
    assert activity["name"] == "Stone quarry"
    assert isinstance(activity["id"], str)
    path = f"/api/activity?id={activity['id']}"
    with browser_request(url, path) as reply:
        flow = next(row for row in json.load(reply)["flows"] if row["type"] == "production")
    assert (flow["product"], flow["unit"], flow["type"], flow["amount"]) == (
        "stone", "kilogram", "production", 1.0,
    )
    assert flow["editable"]
    assert isinstance(flow["id"], str)

    edit = {
        "project": "Alpine materials", "activity": activity["id"],
        "flow": flow["id"], "amount": 2.25,
    }
    with browser_request(url, "/api/flow", edit) as reply:
        assert json.load(reply)["amount"] == 2.25
    with pytest.raises(HTTPError, match="400") as invalid:
        browser_request(url, "/api/flow", {**edit, "amount": "not a number"})
    assert "finite number" in json.load(invalid.value)["error"]
    with browser_request(url, path) as reply:
        assert next(row for row in json.load(reply)["flows"] if row["id"] == flow["id"])["amount"] == 2.25


def test_consumer_exchange_rows_sort_and_page_without_collapsing_repeated_flows(preview_environment):
    env, log = preview_environment
    setup = """
import bw2data as bd
bd.projects.set_current('Alpine materials')
stone = bd.get_node(database='inventory', code='stone')
dust = bd.get_node(database='biosphere', code='dust')
for amount in range(1, 103):
    stone.new_exchange(input=dust.key, type='biosphere', amount=amount).save()
other = bd.Database('inventory').new_activity(code='other', name='Other consumer', location='FR',
                                              type='processwithreferenceproduct', unit='kilogram')
other.save()
other.new_exchange(input=dust.key, type='biosphere', amount=-4).save()
"""
    subprocess.run([sys.executable, "-c", setup], env=env, check=True, timeout=30, capture_output=True)
    with running_preview(env, log) as url:
        with browser_request(url, "/api/project", {"name": "Alpine materials"}) as reply:
            state = json.load(reply)
        with browser_request(url, "/api/activities?database=biosphere") as reply:
            [dust] = json.load(reply)["activities"]
        with browser_request(url, f"/api/activity?id={dust['id']}") as reply:
            activity = json.load(reply)
        assert (activity["consumerCount"], activity["consumerFlowCount"]) == (2, 104)
        assert len(activity["consumers"]) == 100
        example = activity["consumers"][0]
        assert (example["name"], example["location"], example["product"], example["unit"]) == (
            "Other consumer", "FR", "Mineral dust", "kilogram",
        )
        params = {"id": dust["id"], "project": state["project"], "revision": state["revision"], "sort": "amount", "direction": "asc"}
        path = "/api/activity/consumers?"
        with browser_request(url, path + urlencode(params)) as reply:
            first = json.load(reply)["consumers"]
        with browser_request(url, path + urlencode({**params, "offset": 100})) as reply:
            last = json.load(reply)["consumers"]
        assert [item["amount"] for item in [*first, *last]] == [-4, 1, 1.5, *range(2, 103)]
        assert len({item["exchangeId"] for item in [*first, *last]}) == 104
        with browser_request(url, path + urlencode({**params, "sort": "location", "direction": "desc"})) as reply:
            assert json.load(reply)["consumers"][0]["name"] == "Other consumer"

        def filtered(**options):
            with browser_request(url, path + urlencode({**params, **options})) as reply:
                return json.load(reply)

        match = filtered(filters=json.dumps({"location": "fr", "product": "DUST", "amount": "^-4"}))
        assert match["consumerFlowCount"] == 1
        assert match["consumers"][0]["exchangeId"] == first[0]["exchangeId"]
        assert filtered(filters=json.dumps({"name": "quarry", "location": "FR"}))["consumerFlowCount"] == 0
        grouped = filtered(group="location", offset=100)
        assert grouped["consumerFlowCount"] == 104
        assert [(row["location"], row["amount"]) for row in grouped["consumers"]] == [
            ("CH", 100), ("CH", 101), ("CH", 102), ("FR", -4),
        ]
        with pytest.raises(HTTPError, match="400"):
            filtered(filters=json.dumps({"location": "["}))
        with pytest.raises(HTTPError, match="400"):
            filtered(group="missing")
        with pytest.raises(HTTPError, match="409"):
            browser_request(url, path + urlencode({**params, "revision": state["revision"] + 1}))
        with browser_request(url, "/api/project", {"name": "Archive"}) as reply:
            archive = json.load(reply)
        context = {key: archive[key] for key in ("project", "revision")}
        with browser_request(url, "/api/activities?database=functional") as reply:
            process = next(item for item in json.load(reply)["activities"] if item["name"] == "process")
        with browser_request(url, f"/api/activity?id={process['id']}") as reply:
            products = json.load(reply)["products"]
        with browser_request(url, "/api/database/manage", {**context, "operation": "create", "name": "Consumer test"}):
            pass
        with browser_request(url, "/api/activity/manage", {**context, "operation": "create", "database": "Consumer test",
                             "type": "process", "name": "Functional consumer"}) as reply:
            receiver = json.load(reply)
        for product, amount in zip(sorted(products, key=lambda item: item["name"]), [2, 3], strict=True):
            with browser_request(url, "/api/flow/manage", {**context, "operation": "create", "activity": receiver["id"],
                                 "provider": product["id"], "type": "technosphere", "amount": amount}):
                pass
        with browser_request(url, f"/api/activity?id={process['id']}") as reply:
            functional = json.load(reply)
        assert (functional["consumerCount"], functional["consumerFlowCount"]) == (1, 2)
        assert {(item["product"], item["unit"], item["amount"]) for item in functional["consumers"]} == {
            ("product - 1", "kg", 2), ("product - 2", "megajoule", 3),
        }


def test_drop_providers_creates_signed_flows_in_the_requested_table(browser_session):
    url, _ = browser_session
    with browser_request(url, "/api/project", {"name": "Alpine materials"}) as reply:
        state = json.load(reply)
    context = {key: state[key] for key in ("project", "revision")}

    def post(path, **values):
        with browser_request(url, f"/api/{path}", {**context, **values}) as reply:
            return json.load(reply)

    with browser_request(url, "/api/activities?database=inventory") as reply:
        [stone] = json.load(reply)["activities"]
    with browser_request(url, "/api/activities?database=biosphere") as reply:
        [dust] = json.load(reply)["activities"]
    post("database/manage", operation="create", name="Drop verification")
    process = post("activity/manage", operation="create", database="Drop verification", name="Treatment", type="process")
    waste = post("activity/manage", operation="create", database="Drop verification", name="Residue", type="waste", processor=process["id"])
    resource = post("activity/manage", operation="create", database="Drop verification", name="Water", type="natural resource", unit="kilogram")

    def drop(direction, *providers):
        return post("flow/manage", operation="drop", direction=direction, providers=list(providers), activity=stone["id"])

    with pytest.raises(HTTPError, match="400"):
        drop("input", dust["id"])
    with pytest.raises(HTTPError, match="400"):
        drop("output", resource["id"])
    assert drop("input", stone["id"], waste["id"], resource["id"], waste["id"], dust["id"]) == {
        "created": 4, "bothTables": True,
    }
    assert drop("output", stone["id"], waste["id"], dust["id"], resource["id"]) == {
        "created": 4, "bothTables": True,
    }
    with browser_request(url, f"/api/activity?id={stone['id']}") as reply:
        flows = json.load(reply)["flows"]
    assert len(flows) == 10
    assert {(flow["providerId"], flow["type"], flow["amount"], flow["direction"]) for flow in flows} == {
        (stone["id"], "production", 1, "output"), (dust["id"], "biosphere", 1.5, "output"),
        (stone["id"], "technosphere", 1, "input"), (stone["id"], "substitution", 1, "output"),
        (waste["id"], "substitution", -1, "input"), (waste["id"], "technosphere", -1, "output"),
        (resource["id"], "biosphere", 1, "input"), (dust["id"], "biosphere", 1, "output"),
    }
    flow = next(item for item in flows if item["providerId"] == resource["id"])
    assert post("flow", activity=stone["id"], flow=flow["id"], amount=-2)["direction"] == "output"
    post("database/manage", operation="readonly", name="inventory", readOnly=True)
    with pytest.raises(HTTPError, match="400") as locked:
        drop("output", dust["id"])
    assert "read-only" in json.load(locked.value)["error"]


def test_provider_drag_metadata_tracks_legacy_production_sign(browser_session):
    url, _ = browser_session
    context = select_project(url)

    def get(path):
        with browser_request(url, f"/api/{path}") as reply:
            return json.load(reply)

    def post(path, **values):
        with browser_request(url, f"/api/{path}", {**context, **values}) as reply:
            return json.load(reply)

    [quarry] = get("activities?database=inventory&details=true")["activities"]
    assert quarry["providerKind"] == "product"
    [emission] = get("activities?database=biosphere&details=true")["activities"]
    assert emission["providerKind"] == "emission"
    legacy = next(row for row in get(f"activity?id={quarry['id']}")["flows"] if row["type"] == "production")
    post("flow", activity=quarry["id"], flow=legacy["id"], amount=-1)
    [changed] = get("activities?database=inventory&details=true")["activities"]
    assert changed["type"] == quarry["type"] == "processwithreferenceproduct"
    assert changed["providerKind"] == "waste"
    [picker] = get("activities?database=inventory&kind=products&providerKinds=true")["activities"]
    assert picker["providerKind"] == "waste"
    assert "properties" not in picker
    assert "providerKind" not in get("activities?database=inventory")["activities"][0]
    flows = get(f"activity?id={quarry['id']}")["flows"]
    assert {flow["providerId"]: flow["providerKind"] for flow in flows} == {
        quarry["id"]: "waste", emission["id"]: "emission",
    }

    context = select_project(url, "Archive")
    [processor] = get("activities?database=functional&kind=processes&details=true")["activities"]
    assert processor["providerKind"] is None


def test_relink_provider_by_one_matching_field(browser_session):
    url, _ = browser_session
    with browser_request(url, "/api/project", {"name": "Scenario provider fixtures"}) as reply:
        state = json.load(reply)
    context = {key: state[key] for key in ("project", "revision")}

    def post(path, **values):
        with browser_request(url, f"/api/{path}", {**context, **values}) as reply:
            return json.load(reply)

    with browser_request(url, "/api/activities?database=inventory") as reply:
        [stone] = json.load(reply)["activities"]
    with browser_request(url, "/api/activities?" + urlencode({"database": "Future inventory"})) as reply:
        [future] = json.load(reply)["activities"]
    with browser_request(url, f"/api/activity?id={stone['id']}") as reply:
        original_flows = json.load(reply)["flows"]
    production = next(item for item in original_flows if item["type"] == "production")
    with pytest.raises(HTTPError, match="400"):
        post("flow/manage", operation="relink-candidates", activity=stone["id"], flow=production["id"],
             matchField="database", previousProvider=stone["id"])
    fields = {"operation": "create", "database": "inventory", "type": "process", "name": "Stone quarry",
              "reference product": "stone", "unit": "kilogram", "location": "FR"}
    variant = post("activity/manage", **fields)
    post("activity/manage", **{**fields, "reference product": "different stone"})
    flow = post("flow/manage", operation="create", activity=stone["id"], provider=stone["id"],
                type="technosphere", amount=2.5)
    target = {"activity": stone["id"], "flow": flow["id"], "previousProvider": stone["id"]}

    def candidates(field):
        return post("flow/manage", **target, operation="relink-candidates", matchField=field)["activities"]

    assert [(item["id"], item["location"]) for item in candidates("location")] == [(variant["id"], "FR")]
    assert [item["id"] for item in candidates("database")] == [future["id"]]
    assert candidates("categories") == []
    with pytest.raises(HTTPError, match="400"):
        post("flow/manage", **target, operation="relink", matchField="location", provider=future["id"])
    post("flow/manage", **target, operation="relink", matchField="location", provider=variant["id"], type="substitution")
    with pytest.raises(HTTPError, match="400") as stale:
        candidates("database")
    assert "provider changed" in json.load(stale.value)["error"]
    with browser_request(url, f"/api/activity?id={stone['id']}") as reply:
        relinked = next(item for item in json.load(reply)["flows"] if item["id"] == flow["id"])
    assert (relinked["providerId"], relinked["amount"], relinked["type"]) == (variant["id"], 2.5, "technosphere")
    post("database/manage", operation="readonly", name="biosphere", readOnly=False)
    emission_fields = {"operation": "create", "database": "biosphere", "name": "Mineral dust",
                       "type": "emission", "unit": "kilogram"}
    air = post("activity/manage", **emission_fields, categories=["air", "urban"])
    water = post("activity/manage", **emission_fields, categories=["water"])
    biosphere = post("flow/manage", operation="create", activity=stone["id"], provider=water["id"],
                     type="biosphere", amount=0.5)
    matches = post("flow/manage", operation="relink-candidates", activity=stone["id"], flow=biosphere["id"],
                   matchField="categories", previousProvider=water["id"])["activities"]
    assert [(item["id"], item["categories"]) for item in matches] == [(air["id"], ["air", "urban"])]


def test_saved_calculation_setup_returns_correct_scores_and_csv(browser_session):
    url, _ = browser_session
    with browser_request(url, "/api/project", {"name": "Alpine materials"}):
        pass
    with browser_request(url, "/api/calculation", {"project": "Alpine materials", "setup": "Quarry assessment"}) as reply:
        started = json.load(reply)
    calculation = wait_for_job(url, started["id"])["result"]
    [result] = calculation["scores"]
    assert result["score"] == pytest.approx(6)
    assert result["unit"] == "kg eq"
    assert result["category"] == "Illustrative, Air emissions"
    assert "stone" in result["referenceFlow"]
    assert "Quarry assessment" == calculation["setup"]
    assert '6.0' in calculation["csv"]
    assert 'kg eq' in calculation["csv"]

    with pytest.raises(HTTPError, match="400") as invalid:
        browser_request(url, "/api/calculation", {"project": "Alpine materials", "setup": "Empty setup"})
    assert "reference flow" in json.load(invalid.value)["error"]


def test_calculation_requires_the_displayed_setup_version(browser_session):
    url, _ = browser_session
    context = select_project(url)
    name = "Quarry assessment"
    address = "/api/calculation/setup?" + urlencode({"name": name})
    with browser_request(url, address) as reply:
        original = json.load(reply)
    [entry] = original["demands"][0]["entries"]
    with browser_request(url, "/api/calculation/setup", {
        **context, "name": name, "version": original["version"], "operation": "edit", "kind": "inv", "row": 0,
        "entries": [{"id": entry["id"], "amount": 7}],
    }):
        pass

    with pytest.raises(HTTPError, match="409") as stale:
        browser_request(url, "/api/calculation", {**context, "setup": name, "version": original["version"]})
    assert json.load(stale.value)["code"] == "setup-changed"
    with pytest.raises(HTTPError, match="409") as stale:
        browser_request(url, "/api/scenarios", {
            **context, "setup": name, "version": original["version"], "operation": "mode", "mode": "addition",
        })
    assert json.load(stale.value)["code"] == "setup-changed"
    with browser_request(url, "/api/jobs") as reply:
        assert not json.load(reply)["jobs"]

    with browser_request(url, address) as reply:
        current = json.load(reply)
    with browser_request(url, "/api/calculation", {**context, "setup": name, "version": current["version"]}) as reply:
        job = json.load(reply)
    [score] = wait_for_job(url, job["id"])["result"]["scores"]
    assert score["score"] == pytest.approx(21)


def test_calculated_contribution_identifies_the_process_and_impact(browser_session):
    url, _ = browser_session
    with browser_request(url, "/api/project", {"name": "Alpine materials"}):
        pass
    with browser_request(url, "/api/calculation", {"project": "Alpine materials", "setup": "Quarry assessment"}) as reply:
        started = json.load(reply)
    [result] = wait_for_job(url, started["id"])["result"]["scores"]
    [process] = result["contributions"]
    assert process["name"] == "Stone quarry"
    assert isinstance(process["id"], str)
    assert process["impact"] == pytest.approx(6)
    assert result["contributionCount"] == 1
    with browser_request(url, f"/api/activity?id={process['id']}") as reply:
        assert json.load(reply)["name"] == "Stone quarry"


def test_project_outputs_preserve_the_original_record_and_scope(browser_session):
    url, _ = browser_session
    with browser_request(url, "/api/project", {"name": "Alpine materials"}):
        pass
    with browser_request(url, "/api/outputs") as reply:
        [output] = json.load(reply)["outputs"]
    assert output["title"] == "Alpine quarry inventory"
    assert output["database"] == "inventory"
    assert output["provenance"]["Source"] == "Web preview fixture"
    assert not output["missing"]
    with browser_request(url, "/api/project", {"name": "Archive"}):
        pass
    with browser_request(url, "/api/outputs") as reply:
        assert json.load(reply)["outputs"] == []


def test_project_switch_protects_other_tabs_drafts_and_rejects_stale_edits(browser_session):
    url, _ = browser_session
    with browser_request(url, "/api/project", {"name": "Alpine materials"}) as reply:
        alpine = json.load(reply)
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [activity] = json.load(reply)["activities"]
    with browser_request(url, f"/api/activity?id={activity['id']}") as reply:
        flow = json.load(reply)["flows"][0]
    context = {"project": alpine["project"], "revision": alpine["revision"]}
    with browser_request(url, "/api/project/draft", {**context, "tab": "editing-tab", "dirty": True}):
        pass
    with pytest.raises(HTTPError, match="409") as decision:
        browser_request(url, "/api/project", {**context, "name": "Archive"})
    assert json.load(decision.value)["code"] == "project-drafts"
    with browser_request(url, "/api/project") as reply:
        assert json.load(reply)["project"] == "Alpine materials"
    with browser_request(url, "/api/project", {**context, "name": "Archive", "discardDrafts": True}) as reply:
        assert json.load(reply)["project"] == "Archive"
    with browser_request(url, "/api/project", {"name": "Alpine materials"}):
        pass
    with pytest.raises(HTTPError, match="409"):
        browser_request(url, "/api/flow", {**context, "activity": activity["id"], "flow": flow["id"], "amount": 8})
    with browser_request(url, f"/api/activity?id={activity['id']}") as reply:
        assert json.load(reply)["flows"][0]["amount"] == flow["amount"]


def test_project_reload_reads_external_changes_and_protects_other_tabs_drafts(browser_session):
    url, env = browser_session
    context = select_project(url)
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [quarry] = json.load(reply)["activities"]
    with browser_request(url, f"/api/activity?id={quarry['id']}") as reply:
        [emission] = [flow for flow in json.load(reply)["flows"] if flow["providerCode"] == "dust"]
    subprocess.run(
        [sys.executable, "-c", """
import bw2data as bd

bd.projects.set_current("Alpine materials", update=False)
quarry = bd.get_node(database="inventory", code="stone")
quarry["name"] = "Updated quarry"
quarry.save()
bd.calculation_setups["External setup"] = bd.calculation_setups["Quarry assessment"]
bd.calculation_setups.serialize()
"""],
        env=env, timeout=15, check=True, capture_output=True,
    )
    with browser_request(url, "/api/project/draft", {**context, "tab": "editing-tab", "dirty": True}):
        pass
    with pytest.raises(HTTPError, match="409") as decision:
        browser_request(url, "/api/project/reload", context)
    with decision.value as reply:
        assert json.load(reply)["code"] == "project-drafts"
    with browser_request(url, "/api/project") as reply:
        unchanged = json.load(reply)
    assert unchanged["revision"] == context["revision"]
    assert "External setup" not in unchanged["setups"]
    with browser_request(url, "/api/project/reload", {**context, "discardDrafts": True}) as reply:
        reloaded = json.load(reply)
    assert reloaded["project"] == unchanged["project"]
    assert reloaded["identity"] == unchanged["identity"]
    assert reloaded["revision"] == context["revision"] + 1
    assert "External setup" in reloaded["setups"]
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [updated_quarry] = json.load(reply)["activities"]
    assert updated_quarry["name"] == "Updated quarry"
    assert updated_quarry["id"] == quarry["id"]
    with pytest.raises(HTTPError, match="409") as stale:
        browser_request(url, "/api/flow", {
            **context, "activity": quarry["id"], "flow": emission["id"], "amount": 8,
        })
    with stale.value as reply:
        assert json.load(reply)["code"] == "project-changed"
    with browser_request(url, "/api/project/reload", {**context, "revision": reloaded["revision"]}) as reply:
        assert json.load(reply)["revision"] == reloaded["revision"] + 1


def wait_for_job(url, identifier, until=None):
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        with browser_request(url, f"/api/job?id={identifier}") as reply:
            job = json.load(reply)
        if job["state"] != "running" or (until and until(job)):
            return job
        time.sleep(0.05)
    pytest.fail("The local job did not reach the expected state.")


def test_running_calculation_survives_relaunch_and_project_switch(browser_session):
    url, env = browser_session
    origin = select_project(url)
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [quarry] = json.load(reply)["activities"]
    with browser_request(url, f"/api/activity?id={quarry['id']}") as reply:
        [emission] = [row for row in json.load(reply)["flows"] if row["providerCode"] == "dust"]
    gate = Path(env["ACTIVITY_HUB_TEST_JOB_GATE"])
    gate.touch()
    try:
        with browser_request(url, "/api/calculation", {**origin, "setup": "Quarry assessment"}) as reply:
            started = json.load(reply)
        assert started["state"] == "running"
        with browser_request(url, "/api/flow", {
            **origin, "activity": quarry["id"], "flow": emission["id"], "amount": 4,
        }):
            pass
        archive = select_project(url, "Archive")
        with browser_request(url, "/api/database/manage", {
            **archive, "operation": "create", "name": "Unrelated inventory",
        }) as reply:
            assert any(database["name"] == "Unrelated inventory" for database in json.load(reply)["databases"])
        relaunched = subprocess.run(
            LAUNCH, env=env, timeout=15, check=True, capture_output=True, text=True
        )
        assert url in relaunched.stdout.splitlines()
        with browser_request(url, "/api/jobs") as reply:
            [reopened] = json.load(reply)["jobs"]
        assert (reopened["id"], reopened["project"], reopened["state"]) == (started["id"], "Alpine materials", "running")
    finally:
        gate.unlink(missing_ok=True)
    completed = wait_for_job(url, started["id"])
    assert completed["state"] == "complete"
    assert completed["result"]["scores"][0]["score"] == pytest.approx(6)
    with browser_request(url, "/api/project") as reply:
        assert json.load(reply)["project"] == "Archive"
    origin = select_project(url)
    recalculated = complete_job(url, "/api/calculation", {**origin, "setup": "Quarry assessment"})
    assert recalculated["result"]["scores"][0]["score"] == pytest.approx(16)


def test_cancel_and_confirmed_quit_observe_actual_running_jobs(browser_session):
    url, env = browser_session
    with browser_request(url, "/api/project", {"name": "Alpine materials"}):
        pass
    Path(env["ACTIVITY_HUB_TEST_JOB_GATE"]).touch()
    setup = {"project": "Alpine materials", "setup": "Quarry assessment"}
    with browser_request(url, "/api/calculation", setup) as reply:
        started = json.load(reply)
    with pytest.raises(HTTPError, match="409") as confirmation:
        browser_request(url, "/api/quit", {})
    assert json.load(confirmation.value)["code"] == "jobs-running"
    with browser_request(url, f"/api/job?id={started['id']}") as reply:
        assert json.load(reply)["state"] == "running"
    with browser_request(url, "/api/job/cancel", {"id": started["id"]}) as reply:
        assert json.load(reply)["state"] == "cancelled"
    with browser_request(url, "/api/outputs") as reply:
        assert len(json.load(reply)["outputs"]) == 1
    with browser_request(url, "/api/calculation", setup) as reply:
        assert json.load(reply)["state"] == "running"
    with browser_request(url, "/api/quit", {"confirmed": True}) as reply:
        assert json.load(reply)["quitting"]


def test_project_creation_backup_restore_and_delete_round_trip(browser_session):
    from bw_processing import safe_filename

    from activity_browser.bwutils.workspace_outputs import record_output

    url, env = browser_session
    with browser_request(url, "/api/project", {"name": "Alpine materials"}) as reply:
        original = json.load(reply)
    context = {"project": original["project"], "revision": original["revision"]}
    origin = Path(env["BRIGHTWAY2_DIR"]) / safe_filename(original["project"])
    receipt = {"results": [{"score": 6, "unit": "kg eq"}]}
    output = record_output(
        origin, project_name=original["project"], title="Quarry result", workspace="edges",
        kind="Regionalized assessment", version="fixture", provenance={}, result=receipt,
    )
    record_path = origin / "activity_browser" / "workspace_outputs" / f"{output.record_id}.json"
    entry = json.loads(record_path.read_text())
    assert not Path(entry["artifact"]).is_absolute()
    # Exercise backups made with the previous absolute-path output format.
    entry["artifact"] = output.artifact
    record_path.write_text(json.dumps(entry))
    portable = record_output(
        origin, project_name=original["project"], title="Portable result", workspace="edges",
        kind="Regionalized assessment", version="fixture", provenance={}, result=receipt,
    )
    archive = project_backup_fixture(url, context)
    assert archive[:2] == b"\x1f\x8b"
    path = "/api/project/restore/job?" + urlencode({**context, "name": "Restored"})
    with browser_request(url, path, upload=b"bad archive") as reply:
        malformed = json.load(reply)
    assert wait_for_job(url, malformed["id"])["state"] == "failed"
    draft = {**context, "tab": "editing-tab", "dirty": True}
    with browser_request(url, "/api/project/draft", draft):
        pass
    inactive = restore_project_fixture(url, context, "Inactive", archive, activate=False)
    assert inactive["project"] == original["project"] and inactive["revision"] == original["revision"]
    assert "Inactive" in inactive["projects"]
    with pytest.raises(HTTPError, match="409") as decision:
        browser_request(url, "/api/project", {**context, "name": "Inactive"})
    assert json.load(decision.value)["code"] == "project-drafts"
    with browser_request(url, "/api/project/draft", {**draft, "dirty": False}):
        pass
    restored = restore_project_fixture(url, context, "Restored", archive)
    assert restored["project"] == "Restored"
    assert restored["setups"] == original["setups"]
    assert restored["databases"] == original["databases"]
    for record in (output, portable):
        Path(record.artifact).write_text(json.dumps({"results": []}))
        with browser_request(url, f"/api/output?id={record.record_id}") as reply:
            assert json.load(reply)["result"] == receipt
    context = {"project": restored["project"], "revision": restored["revision"]}
    with browser_request(url, "/api/project/manage", {**context, "operation": "duplicate", "name": "Copy"}) as reply:
        copy = json.load(reply)
    assert copy["project"] == "Copy" and copy["databases"] == original["databases"]
    for record in (output, portable):
        with browser_request(url, f"/api/output?id={record.record_id}") as reply:
            assert json.load(reply)["result"] == receipt
    context = {"project": copy["project"], "revision": copy["revision"]}
    with browser_request(url, "/api/project/manage", {**context, "operation": "create", "name": "New"}) as reply:
        empty = json.load(reply)
    assert empty["project"] == "New" and empty["databases"] == []
    context = {"project": empty["project"], "revision": empty["revision"]}
    with browser_request(url, "/api/project/manage", {
        **context, "operation": "delete", "names": ["Copy", "Restored", "Inactive"], "confirmed": True, "deleteData": True,
    }) as reply:
        final = json.load(reply)
    assert final["project"] == "New"
    for name in ("Copy", "Restored", "Inactive"):
        assert name not in final["projects"]
        assert not (origin.parent / safe_filename(name)).exists()


def test_project_backup_job_preserves_captured_data_and_stays_with_the_project(browser_session):
    url, env = browser_session
    origin = select_project(url)
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [quarry] = json.load(reply)["activities"]
    with browser_request(url, f"/api/activity?id={quarry['id']}") as reply:
        [emission] = [flow for flow in json.load(reply)["flows"] if flow["providerCode"] == "dust"]

    def download(context, identifier):
        query = urlencode({**context, "id": identifier})
        return browser_request(url, f"/api/project/backup/file?{query}")

    gate = Path(env["ACTIVITY_HUB_TEST_JOB_GATE"])
    gate.touch()
    try:
        with browser_request(url, "/api/project/backup", origin) as reply:
            job = json.load(reply)
        assert (job["project"], job["kind"], job["state"]) == (origin["project"], "project-backup", "running")
        with pytest.raises(HTTPError, match="400"):
            download(origin, job["id"])
        with browser_request(url, "/api/flow", {**origin, "activity": quarry["id"], "flow": emission["id"], "amount": 4}):
            pass
        outside = select_project(url, "Archive")
        relaunched = subprocess.run(LAUNCH, env=env, timeout=15, check=True, capture_output=True, text=True)
        assert url in relaunched.stdout.splitlines()
        with browser_request(url, "/api/jobs") as reply:
            [running] = [item for item in json.load(reply)["jobs"] if item["id"] == job["id"]]
        assert running["id"] == job["id"] and running["state"] == "running"
    finally:
        gate.unlink(missing_ok=True)

    completed = wait_for_job(url, job["id"])
    assert completed["state"] == "complete", completed["error"]
    with pytest.raises(HTTPError, match="400") as error:
        download(outside, job["id"])
    assert "originating Project" in json.load(error.value)["error"]
    origin = select_project(url)
    with download(origin, job["id"]) as reply:
        assert reply.headers["Content-Type"] == "application/gzip"
        archive = reply.read()
    with download(origin, job["id"]) as reply:
        assert reply.read() == archive

    gate.touch()
    try:
        with browser_request(url, "/api/project/backup", origin) as reply:
            cancelled = json.load(reply)
        with browser_request(url, "/api/job/cancel", {"id": cancelled["id"]}) as reply:
            assert json.load(reply)["state"] == "cancelled"
        with pytest.raises(HTTPError, match="400"):
            download(origin, cancelled["id"])
    finally:
        gate.unlink(missing_ok=True)

    target = "Captured quarry"
    restored = restore_project_fixture(url, origin, target, archive)
    assert restored["project"] == target
    restored_job = complete_job(url, "/api/calculation", {
        "project": target, "revision": restored["revision"], "setup": "Quarry assessment",
    })
    [score] = restored_job["result"]["scores"]
    assert score["score"] == pytest.approx(6)


def test_prepared_project_restore_survives_switches_and_checks_drafts_and_destination(browser_session):
    url, env = browser_session
    origin = select_project(url)
    archive = project_backup_fixture(url, origin)

    def start(data=archive):
        route = "/api/project/restore/job?" + urlencode({**origin, "name": "Prepared quarry"})
        with browser_request(url, route, upload=data) as reply:
            return json.load(reply)

    def finish(context, job, **values):
        with browser_request(url, "/api/project/restore/finish", {**context, "id": job["id"], **values}) as reply:
            return json.load(reply)

    gate = Path(env["ACTIVITY_HUB_TEST_JOB_GATE"])
    gate.touch()
    try:
        job = start()
        assert (job["kind"], job["state"]) == ("project-restore", "running")
        with pytest.raises(HTTPError, match="400"):
            finish(origin, job)
        outside = select_project(url, "Archive")
        relaunched = subprocess.run(LAUNCH, env=env, timeout=15, check=True, capture_output=True, text=True)
        assert url in relaunched.stdout.splitlines()
        with browser_request(url, "/api/jobs") as reply:
            [running] = [item for item in json.load(reply)["jobs"] if item["id"] == job["id"]]
        assert running["id"] == job["id"] and running["state"] == "running"
    finally:
        gate.unlink(missing_ok=True)
    ready = wait_for_job(url, job["id"])
    assert ready["state"] == "complete", ready["error"]
    assert ready["result"]["name"] == "Prepared quarry" and ready["result"]["original"] == origin["project"]
    with pytest.raises(HTTPError, match="400") as error:
        finish(outside, job)
    assert "originating Project" in json.load(error.value)["error"]
    origin = select_project(url)
    with browser_request(url, "/api/project/draft", {**origin, "tab": "restore-edit", "dirty": True}):
        pass
    with pytest.raises(HTTPError, match="409") as error:
        finish(origin, job)
    assert json.load(error.value)["code"] == "project-drafts"
    with pytest.raises(HTTPError, match="400") as error:
        finish(origin, job, activate=False, name="Archive")
    assert "already exists" in json.load(error.value)["error"]
    current = finish(origin, job, activate=False)
    assert current["project"] == origin["project"] and current["revision"] == origin["revision"]
    assert "Prepared quarry" in current["projects"]
    with pytest.raises(HTTPError, match="400"):
        finish(origin, job, name="Duplicate retry", activate=False)
    bad_job = start(b"bad archive")
    assert wait_for_job(url, bad_job["id"])["state"] == "failed"
    gate.touch()
    try:
        cancelled = start()
        with browser_request(url, "/api/job/cancel", {"id": cancelled["id"]}) as reply:
            assert json.load(reply)["state"] == "cancelled"
        with pytest.raises(HTTPError, match="400"):
            finish(origin, cancelled, activate=False)
    finally:
        gate.unlink(missing_ok=True)
    with browser_request(url, "/api/project", {**origin, "name": "Prepared quarry", "discardDrafts": True}) as reply:
        restored = json.load(reply)
    result = complete_job(url, "/api/calculation", {
        "project": restored["project"], "revision": restored["revision"], "setup": "Quarry assessment",
    })["result"]
    [score] = result["scores"]
    assert score["score"] == pytest.approx(6)


def test_help_lists_installed_versions_and_support_links_without_internet(browser_session):
    url, _ = browser_session
    with browser_request(url, "/api/about") as reply:
        about = json.load(reply)
    assert about["name"] == "Activity Hub"
    assert about["version"]
    assert {"bw2data", "bw2io", "bw2calc"} <= about["libraries"].keys()
    assert {"Documentation", "License", "Source code", "Report an issue"} <= about["links"].keys()
    with browser_request(url, "/api/updates?source=startup") as reply:
        assert json.load(reply)["state"] in {"checking", "complete"}
    with browser_request(url, "/api/updates", {}) as reply:
        update = json.load(reply)
    deadline = time.monotonic() + 10
    while update["state"] == "checking" and time.monotonic() < deadline:
        time.sleep(.1)
        with browser_request(url, "/api/updates") as reply:
            update = json.load(reply)
    assert update["state"] == "complete"
    assert update["result"]["channel"] == about["channel"]


def test_create_project_from_a_saved_local_template_and_duplicate_inactive_source(browser_session):
    url, env = browser_session
    with browser_request(url, "/api/project", {"name": "Alpine materials"}) as reply:
        state = json.load(reply)
    context = {"project": state["project"], "revision": state["revision"]}
    template = {"name": "Quarry template", "remote": False,
                "path": str(Path(env["ACTIVITY_HUB_TEST_SETTINGS"]) / "templates" / "Quarry template.tar.gz")}
    with browser_request(url, "/api/project/templates", {**context, "name": "Quarry template"}) as reply:
        saved = json.load(reply)
    assert saved["name"] == template["name"]
    assert template in saved["entries"]
    with browser_request(url, "/api/project/templates") as reply:
        listed = json.load(reply)
    assert template["name"] in listed["templates"]
    assert template in listed["entries"]
    prepared = complete_job(url, "/api/project/from-template/job", {
        **context, "template": "Quarry template", "name": "Templated quarry",
    })
    result = finish_project_restore(url, context, prepared)
    assert result["project"] == "Templated quarry"
    assert result["setups"] == state["setups"]
    assert result["databases"] == state["databases"]

    context = {"project": result["project"], "revision": result["revision"]}
    prepared_template = complete_job(url, "/api/project/from-template/job", {
        **context, "template": "Quarry template", "name": "Background template",
    })
    with browser_request(url, "/api/project/restore/finish", {**context, "id": prepared_template["id"], "activate": False}) as reply:
        assert "Background template" in json.load(reply)["projects"]
    with browser_request(url, "/api/project/draft", {**context, "tab": "editing-tab", "dirty": True}):
        pass
    with pytest.raises(HTTPError, match="400"):
        browser_request(url, "/api/project/templates", {**context, "sourceProject": "Missing", "name": "Invalid"})
    with browser_request(url, "/api/project/templates", {
        **context, "sourceProject": "Legacy quarry", "name": "Legacy template",
    }) as reply:
        assert json.load(reply)["name"] == "Legacy template"
    with browser_request(url, "/api/project") as reply:
        unchanged = json.load(reply)
    assert unchanged["project"] == result["project"]
    assert unchanged["revision"] == result["revision"]

    restore = complete_job(url, "/api/project/from-template/job", {
        **context, "template": "Legacy template", "name": "Templated Legacy quarry",
    })
    with pytest.raises(HTTPError, match="409") as decision:
        finish_project_restore(url, context, restore)
    assert json.load(decision.value)["code"] == "project-drafts"
    inherited = finish_project_restore(url, context, restore, discardDrafts=True)
    assert inherited["project"] == "Templated Legacy quarry"
    assert inherited["legacy"] is True
    assert inherited["setups"] == ["Legacy quarry assessment"]

    context = {"project": inherited["project"], "revision": inherited["revision"]}
    duplicate = {**context, "operation": "duplicate", "sourceProject": "Alpine materials", "name": "Inactive source copy"}
    with browser_request(url, "/api/project/draft", {**context, "tab": "editing-tab", "dirty": True}):
        pass
    with pytest.raises(HTTPError, match="409") as decision:
        browser_request(url, "/api/project/manage", duplicate)
    assert json.load(decision.value)["code"] == "project-drafts"
    with browser_request(url, "/api/project") as reply:
        unchanged = json.load(reply)
    assert unchanged["project"] == context["project"]
    assert duplicate["name"] not in unchanged["projects"]
    with browser_request(url, "/api/project/manage", {**duplicate, "discardDrafts": True}) as reply:
        copied = json.load(reply)
    assert copied["project"] == duplicate["name"]
    assert copied["revision"] == context["revision"] + 1
    assert copied["setups"] == state["setups"]
    assert copied["databases"] == state["databases"]


def test_import_a_project_from_a_remote_catalogue(browser_session):
    url, env = browser_session
    with browser_request(url, "/api/project", {"name": "Alpine materials"}) as reply:
        state = json.load(reply)
    context = {"project": state["project"], "revision": state["revision"]}
    with browser_request(url, "/api/project/templates", {**context, "name": "Quarry"}):
        pass
    folder = Path(env["ACTIVITY_HUB_TEST_SETTINGS"]) / "templates"
    (folder / "projects-config.json").write_text(json.dumps({"Quarry from catalogue": "Quarry.tar.gz"}), encoding="utf-8")
    handler = partial(SimpleHTTPRequestHandler, directory=folder)
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as catalogue:
        thread = Thread(target=catalogue.serve_forever, daemon=True)
        thread.start()
        try:
            address = f"http://127.0.0.1:{catalogue.server_port}/"
            with browser_request(url, f"/api/project/remote?base={address}") as reply:
                listed = json.load(reply)
            assert listed["templates"] == ["Quarry from catalogue"]
            assert listed["entries"] == [{"name": "Quarry from catalogue", "path": "Quarry.tar.gz", "remote": True}]
            draft = {**context, "tab": "editing-tab", "dirty": True}
            with browser_request(url, "/api/project/draft", draft):
                pass
            prepared = complete_job(url, "/api/project/remote/job", {
                **context, "base": address, "template": "Quarry from catalogue", "name": "Inactive catalogue copy", "activate": False,
            })
            inactive = finish_project_restore(url, context, prepared, activate=False)
            assert inactive["project"] == state["project"] and inactive["revision"] == state["revision"]
            assert "Inactive catalogue copy" in inactive["projects"]
            with pytest.raises(HTTPError, match="409") as decision:
                browser_request(url, "/api/project", {**context, "name": "Inactive catalogue copy"})
            assert json.load(decision.value)["code"] == "project-drafts"
            with browser_request(url, "/api/project/draft", {**draft, "dirty": False}):
                pass
            prepared = complete_job(url, "/api/project/remote/job", {
                **context, "base": address, "template": "Quarry from catalogue", "name": "Catalogue import",
            })
            restored = finish_project_restore(url, context, prepared)
            assert restored["project"] == "Catalogue import"
            assert restored["databases"] == state["databases"]
            current = {key: restored[key] for key in ("project", "revision")}
            remote = complete_job(url, "/api/project/remote/job", {
                **current, "base": address, "template": "Quarry from catalogue", "name": "Prepared catalogue copy", "activate": False,
            })
            assert remote["result"]["activate"] is False
            with browser_request(url, "/api/project/restore/finish", {**current, "id": remote["id"], "activate": False}) as reply:
                assert "Prepared catalogue copy" in json.load(reply)["projects"]
            with pytest.raises(HTTPError, match="400"):
                browser_request(url, f"/api/project/remote?base={address}&catalogue=missing.json")
            with browser_request(url, "/api/project") as reply:
                assert json.load(reply)["project"] == "Catalogue import"
        finally:
            catalogue.shutdown()
            thread.join(timeout=5)


def test_legacy_migration_requires_confirmation_and_reopens_converted_data(browser_session):
    url, _ = browser_session
    with browser_request(url, "/api/project", {"name": "Legacy quarry"}) as reply:
        original = json.load(reply)
    assert original["legacy"]
    values = {"project": original["project"], "revision": original["revision"]}
    with browser_request(url, "/api/activities?database=legacy+inventory") as reply:
        [before] = json.load(reply)["activities"]
    assert before["type"] == "process"
    with browser_request(url, f"/api/activity?id={before['id']}") as reply:
        flows_before = {flow["id"] for flow in json.load(reply)["flows"]}
    with pytest.raises(HTTPError, match="400"):
        browser_request(url, "/api/project/migrate", values)
    with browser_request(url, "/api/project/migrate", {**values, "confirmed": True}) as reply:
        migrated = json.load(reply)
    assert migrated["project"] == "Legacy quarry"
    assert not migrated["legacy"]
    with browser_request(url, "/api/activities?database=legacy+inventory") as reply:
        [activity] = json.load(reply)["activities"]
    assert (activity["type"], activity["id"]) == ("processwithreferenceproduct", before["id"])
    with browser_request(url, f"/api/activity?id={activity['id']}") as reply:
        assert {flow["id"] for flow in json.load(reply)["flows"]} == flows_before
    result = complete_job(url, "/api/calculation", {"setup": "Legacy quarry assessment",
                                                   "project": migrated["project"], "revision": migrated["revision"]})
    assert [row["score"] for row in result["result"]["scores"]] == [6, 12]


def test_settings_preserve_desktop_values_and_save_the_startup_project(browser_session):
    url, env = browser_session
    config = Path(env["ACTIVITY_HUB_TEST_SETTINGS"]) / "settings.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(json.dumps({
        "startup": {
            "brightway_directory": env["BRIGHTWAY2_DIR"], "startup_project": "Archive",
            "shown_pages": ["Parameters", "Settings"], "shown_panes": ["Impact Categories"],
        },
        "appearance": {"theme": "light", "database_products_as_cards": True, "plot_palette": "Pastel2",
                       "pane_tab_position": "right"},
        "plugins": {"enabled_plugins": ["example_extension"]},
    }), encoding="utf-8")
    with browser_request(url, "/api/settings") as reply:
        initial = json.load(reply)
    assert initial["startup"]["startup_project"] == "Archive"
    assert initial["startup"]["shown_pages"] == ["Parameters", "Settings"]
    assert initial["startup"]["shown_panes"] == ["Impact Categories"]
    assert initial["appearance"]["database_products_as_cards"]
    assert initial["appearance"]["plot_palette"] == "Pastel2"
    assert initial["appearance"]["pane_tab_position"] == "right"
    assert initial["plotColors"][0] == "#b3e2cd"
    assert "Set2" in initial["plotPalettes"]
    with pytest.raises(HTTPError, match="400"):
        browser_request(url, "/api/settings", {"startup": {"startup_project": "Missing"}})
    with pytest.raises(HTTPError, match="400"):
        browser_request(url, "/api/settings", {"appearance": {"pane_tab_position": "diagonal"}})
    with pytest.raises(HTTPError, match="400"):
        browser_request(url, "/api/settings", {"startup": {"shown_pages": "Settings"}})
    with browser_request(url, "/api/settings", {
        "startup": {"startup_project": "Alpine materials", "web_view": "parameters",
                    "shown_pages": ["Welcome", "Parameters"], "shown_panes": []},
        "appearance": {"theme": "dark", "database_products_as_cards": False, "plot_palette": "Set2",
                       "pane_tab_position": "left"},
        "metadatastore": {"searcher_enabled": False, "caching_enabled": False},
    }) as reply:
        saved = json.load(reply)
    assert saved["appearance"]["theme"] == "dark"
    assert saved["appearance"]["pane_tab_position"] == "left"
    assert saved["plotColors"][0] == "#66c2a5"
    assert saved["startup"]["startup_project"] == "Alpine materials"
    assert saved["startup"]["web_view"] == "parameters"
    assert saved["startup"]["shown_pages"] == ["Welcome", "Parameters"]
    assert saved["startup"]["shown_panes"] == []
    persisted = json.loads(config.read_text(encoding="utf-8"))
    assert persisted["startup"] == saved["startup"]
    assert persisted["plugins"]["enabled_plugins"] == ["example_extension"]
    assert persisted["appearance"]["plot_palette"] == "Set2"
    assert persisted["appearance"]["pane_tab_position"] == "left"
    assert not persisted["metadatastore"]["searcher_enabled"]


def test_flow_columns_keep_each_direction_and_survive_service_restart(preview_environment):
    env, log = preview_environment

    def update(url, direction, **values):
        with browser_request(url, "/api/settings/flow-columns", {"direction": direction, **values}) as reply:
            return json.load(reply)["columns"]

    with running_preview(env, log) as url:
        assert update(url, "input", columns=["product", "provider", "provider"]) == ["product", "provider"]
        assert update(url, "output", columns=[]) == []
        assert update(url, "input", columns=["unit"]) == ["product", "provider"]
        assert update(url, "input", column="provider", visible=False) == ["product"]
        assert update(url, "input", column="comment", visible=True, columns=["product", "provider"]) == ["comment", "product"]
        for direction, values in [
            ("other", {"columns": []}),
            ("input", {"columns": ["unknown"]}),
            ("output", {"column": "unit", "visible": "yes"}),
        ]:
            with pytest.raises(HTTPError, match="400"):
                update(url, direction, **values)
        with browser_request(url, "/api/quit", {}) as reply:
            assert json.load(reply)["quitting"]

    with running_preview(env, log) as relaunched:
        assert urlsplit(relaunched).fragment != urlsplit(url).fragment
        with browser_request(relaunched, "/api/settings") as reply:
            assert json.load(reply)["appearance"]["flow_columns"] == {"input": ["comment", "product"], "output": []}
        with browser_request(relaunched, "/api/settings", {"appearance": {"theme": "dark"}}) as reply:
            appearance = json.load(reply)["appearance"]
        assert appearance["theme"] == "dark"
        assert appearance["flow_columns"] == {"input": ["comment", "product"], "output": []}
        with browser_request(relaunched, "/api/settings", {"restoreDefaults": True}) as reply:
            assert json.load(reply)["appearance"]["flow_columns"] == {}


def test_settings_initialize_new_directory_and_remove_old_saved_path(preview_environment):
    env, log = preview_environment
    original = Path(env["BRIGHTWAY2_DIR"])
    destination = original.with_name("New Brightway directory")
    destination.mkdir()
    remembered = original.with_name("Another saved directory")
    remembered.mkdir()
    unrelated = destination / "notes.txt"
    unrelated.write_text("Project notes", encoding="utf-8")
    query = urlencode({"directory": str(destination)})
    with running_preview(env, log) as url:
        with browser_request(url, f"/api/settings/projects?{query}") as reply:
            inspected = json.load(reply)
        assert inspected == {
            "directory": str(destination.resolve()), "projects": ["default"], "needsInitialization": True,
        }
        settings = {"startup": {"brightway_directory": str(destination), "startup_project": "default"}}
        with pytest.raises(HTTPError, match="400"):
            browser_request(url, "/api/settings", settings)
        with browser_request(url, "/api/settings", {
            "initializeDirectory": True,
            "startup": {"brightway_directory": str(remembered), "startup_project": "default"},
        }):
            pass
        changes = {**settings, "initializeDirectory": True, "removeSavedDirectories": [str(original.resolve())]}
        with browser_request(url, "/api/settings", changes) as reply:
            saved = json.load(reply)["startup"]
        assert saved["saved_brightway_directories"] == [str(remembered.resolve()), str(destination.resolve())]
        assert not (destination / "projects.db").exists()

    next_env = {key: value for key, value in env.items() if key != "BRIGHTWAY2_DIR"}
    with running_preview(next_env, log) as url:
        with browser_request(url, "/api/project") as reply:
            active = json.load(reply)
        assert Path(active["directory"]).samefile(destination)
        assert active["project"] == "default"
        assert (destination / "projects.db").is_file()
        assert (original / "projects.db").is_file()
        assert unrelated.read_text(encoding="utf-8") == "Project notes"


def test_activity_search_across_project_and_advanced_database_filter(browser_session):
    url, _ = browser_session
    with browser_request(url, "/api/project", {"name": "Alpine materials"}):
        pass
    search = urlencode({"q": "type:emission Mineral dust", "kind": "elementary"})
    with browser_request(url, f"/api/activities?{search}") as reply:
        [result] = json.load(reply)["activities"]
    assert (result["name"], result["database"], result["unit"]) == ("Mineral dust", "biosphere", "kilogram")
    search = urlencode({"q": "Stone quary"})
    with browser_request(url, f"/api/activities?{search}") as reply:
        assert "Stone quarry" in {item["name"] for item in json.load(reply)["activities"]}
    for query in ("zzzxxyy", "!!!"):
        with browser_request(url, "/api/activities?" + urlencode({"q": query})) as reply:
            assert json.load(reply)["total"] == 0
    search = urlencode({"database": "inventory", "q": '=location == "CH" and name.str.startswith("Stone")'})
    with browser_request(url, f"/api/activities?{search}") as reply:
        [result] = json.load(reply)["activities"]
    assert result["name"] == "Stone quarry"
    with browser_request(url, f"/api/activity?id={result['id']}") as reply:
        assert json.load(reply)["database"] == "inventory"
    with browser_request(url, "/api/project", {"name": "Archive"}):
        pass
    query = urlencode({"database": "functional", "kind": "products", "group": "processor"})
    with browser_request(url, f"/api/activities?{query}") as reply:
        products = json.load(reply)["activities"]
    assert {row["name"] for row in products} == {"product - 1", "product - 2"}
    assert {row["group"] for row in products} == {"process"}
    with browser_request(url, f"/api/activities?{query}&sort=name&direction=desc&offset=1") as reply:
        ordered = json.load(reply)
    assert ordered["total"] == 2 and ordered["offset"] == 1
    assert [(row["name"], row["group"]) for row in ordered["activities"]] == [("product - 1", "process")]
    with pytest.raises(HTTPError, match="400"):
        browser_request(url, f"/api/activities?{query}&sort=missing")


def test_inventory_categories_and_properties_sort_and_filter_across_pages(preview_environment):
    env, log = preview_environment
    subprocess.run([sys.executable, "-c", """
import bw2data as bd
bd.projects.set_current("Archive")
database = "Inventory details"
rows = {
    (database, str(index)): {
        "name": f"Material {index:03}", "type": "processwithreferenceproduct", "unit": "kilogram",
    }
    for index in range(104)
}
for index, amount in ((101, 10), (102, 2), (103, "unpriced")):
    rows[(database, str(index))]["properties"] = {"Economic value": {"amount": amount, "unit": "CHF"}}
bd.Database(database).write(rows)
"""], env=env, check=True, timeout=30, capture_output=True)

    with running_preview(env, log) as url:
        select_project(url, "Archive")

        def inventory(database="Inventory details", **options):
            query = urlencode({"database": database, "details": "true", **options})
            with browser_request(url, f"/api/activities?{query}") as reply:
                return json.load(reply)

        first_page = inventory()
        assert first_page["total"] == 104
        assert first_page["propertyNames"] == ["Economic value"]
        assert all(not row["properties"] for row in first_page["activities"])
        last_page = inventory(offset=100)
        assert last_page["propertyNames"] == first_page["propertyNames"]
        assert last_page["activities"][-1]["properties"]["Economic value"]["amount"] is None

        ascending = inventory(sort="property:Economic value")["activities"]
        assert [row["name"] for row in ascending[:3]] == ["Material 102", "Material 101", "Material 000"]
        descending = inventory(sort="property:Economic value", direction="desc")["activities"]
        assert [row["name"] for row in descending[:3]] == ["Material 101", "Material 102", "Material 000"]
        filtered = inventory(q="=`property_Economic value` >= 5")
        [row] = filtered["activities"]
        assert (row["name"], row["properties"]["Economic value"]) == (
            "Material 101", {"amount": 10, "unit": "CHF"},
        )
        assert inventory(q="=properties.notna()")["total"] == 3
        with pytest.raises(HTTPError, match="400"):
            inventory(q="=`property_Unknown` >= 5")

        grouped = inventory(group="property:Economic value")
        assert [(row["name"], row["group"]) for row in grouped["activities"][:2]] == [
            ("Material 102", "2 CHF"), ("Material 101", "10 CHF"),
        ]
        filters = {"key": r"inventory details.*101$", "unit": "^KILOGRAM$", "type": "^Process with reference product$",
                   "property:Economic value": r"\bCHF$"}
        combined = inventory(filters=json.dumps(filters), group="unit")
        assert combined["total"] == 1 and combined["propertyNames"] == ["Economic value"]
        [match] = combined["activities"]
        assert (match["name"], match["keyLabel"], match["group"]) == ("Material 101", "Inventory details · 101", "kilogram")
        assert inventory(filters=json.dumps({**filters, "name": "^missing$"}))["total"] == 0
        with pytest.raises(HTTPError, match="400"):
            inventory(filters=json.dumps({"unit": "["}))
        with pytest.raises(HTTPError, match="400"):
            inventory(group="id")

        categories = inventory("functional", kind="elementary", sort="categories")
        assert categories["hasCategories"] and not categories["propertyNames"]
        [flow] = categories["activities"]
        assert flow["categoryPath"] == "air"


def test_activity_search_completions_follow_database_edits_and_settings(browser_session):
    url, _ = browser_session
    context = select_project(url)

    def complete(database, word, text=""):
        query = urlencode({**context, "database": database, "word": word, "context": text})
        with browser_request(url, f"/api/activities/complete?{query}") as reply:
            return json.load(reply)["completions"]

    assert complete("inventory", "quar", "Stone")[0] == "quarry"
    assert "quarry" not in complete("biosphere", "quar", "Stone")
    with pytest.raises(HTTPError, match="400"):
        complete("missing", "quar")
    assert "kilogram" in complete("inventory", "kilog")
    with browser_request(url, "/api/activities?q=Stone+quarry") as reply:
        [stone] = json.load(reply)["activities"]
    with browser_request(url, "/api/activity/manage", {
        **context, "operation": "edit-data", "id": stone["id"], "field": "unit",
        "previous": "'kilogram'", "value": "'megajoule'",
    }):
        pass
    assert "kilogram" not in complete("inventory", "kilog")
    assert "megajoule" in complete("inventory", "megaj")
    with browser_request(url, "/api/activities?q=megajoule") as reply:
        assert [row["id"] for row in json.load(reply)["activities"]] == [stone["id"]]
    with browser_request(url, "/api/settings/cache", {}) as reply:
        assert json.load(reply)["cleared"]
    assert "megajoule" in complete("inventory", "megaj")
    with browser_request(url, "/api/settings", {
        "metadatastore": {"searcher_enabled": False, "caching_enabled": False},
    }):
        pass
    assert not complete("inventory", "megaj")
    with browser_request(url, "/api/activities?q=Stone+quarry&database=inventory") as reply:
        assert json.load(reply)["total"] == 1
    with browser_request(url, "/api/settings", {"metadatastore": {"searcher_enabled": True}}):
        pass
    assert "megajoule" in complete("inventory", "megaj")
    select_project(url, "Archive")
    with pytest.raises(HTTPError, match="409"):
        complete("inventory", "megaj")


def test_metadata_store_retains_desktop_fields_and_tracks_the_active_project(preview_environment):
    env, log = preview_environment
    subprocess.run([sys.executable, "-c", """
import bw2data as bd

bd.projects.set_current("Empty metadata", update=False)
bd.projects.set_current("Metadata fixture", update=False)
database = bd.Database("Metadata inventory")
rows = {
    (database.name, f"ore-{index:02}"): {
        "name": f"Ore preparation {index:02}", "type": "emission", "unit": "kilogram",
        "categories": ("air", "urban" if index % 2 else "rural"),
    }
    for index in range(52)
}
rows[(database.name, "ore-51")].update({
    "CAS number": "11-11-1", "synonyms": ["ore dust"], "allocation_factor": 0.375,
    "properties": {"Mass": {"amount": 42, "unit": "kilogram"}},
})
database.write(rows)
bd.databases[database.name]["read_only"] = False
bd.databases.flush()
"""], env=env, check=True, timeout=30, capture_output=True)

    with running_preview(env, log) as url:
        context = select_project(url, "Metadata fixture")

        def inspect(**options):
            query = urlencode({**context, **options})
            with browser_request(url, f"/api/project/metadata?{query}") as reply:
                return json.load(reply)

        def filter_rows(**fields):
            return inspect(filters=json.dumps(fields))

        first = inspect()
        assert first["total"] == 52 and len(first["rows"]) == first["pageSize"] == 50
        assert first["columns"] == [
            "key", "id", "code", "database", "location", "name", "product", "type", "synonyms", "unit",
            "CAS number", "categories", "processor", "allocation", "allocation_factor", "properties",
        ]
        last = inspect(offset=50)
        assert last["offset"] == 50 and len(last["rows"]) == 2
        filtered = inspect(filters=json.dumps({"name": "ORE", "CAS number": "11-11"}), group="categories")
        assert filtered["groups"] == [["air", "urban"]]
        [metadata] = [dict(zip(filtered["columns"], row)) for row in filtered["rows"]]
        assert metadata["key"] == "Metadata inventory, ore-51"
        assert metadata["categories"] == "air, urban"
        assert metadata["allocation_factor"] == "0.375"
        assert metadata["synonyms"] == "ore dust"
        assert metadata["properties"] == "{'Mass': {'amount': 42, 'unit': 'kilogram'}}"
        assert filter_rows(allocation_factor="0.375")["total"] == 1
        with pytest.raises(HTTPError, match="400"):
            filter_rows(name="[")
        with pytest.raises(HTTPError, match="400"):
            inspect(group="missing")
        with browser_request(url, "/api/activity/manage", {
            **context, "operation": "edit-data", "id": metadata["id"], "field": "unit",
            "previous": "'kilogram'", "value": "'gram'",
        }):
            pass
        assert filter_rows(unit="^gram$")["total"] == 1
        context = select_project(url, "Alpine materials")
        assert set(row[first["columns"].index("database")] for row in inspect()["rows"]) == {"inventory", "biosphere"}
        empty_context = select_project(url, "Empty metadata")
        with pytest.raises(HTTPError, match="409"):
            inspect()
        context = empty_context
        assert inspect()["total"] == 0


def test_inventory_selection_opens_processes_and_copies_workbook_and_scenario_data(browser_session):
    url, _ = browser_session
    context = select_project(url)

    def post(path, **values):
        with browser_request(url, f"/api/{path}", {**context, **values}) as reply:
            return json.load(reply)

    with browser_request(url, "/api/activities?database=inventory") as reply:
        [stone] = json.load(reply)["activities"]
    with browser_request(url, "/api/activities?database=biosphere") as reply:
        [dust] = json.load(reply)["activities"]
    second = post("activity/manage", operation="create", name="Clay <mix>", database="inventory", type="process", location="CH")
    post("flow/manage", activity=second["id"], operation="create", type="biosphere", provider=dust["id"], amount=0.5)
    activities = [stone["id"], second["id"], stone["id"]]
    opened = post("activity/manage", operation="open-selected", activities=activities)["activities"]
    assert opened == [[stone["id"], "Stone quarry"], [second["id"], "Clay <mix>"]]
    html = post("activity/manage", operation="copy-inventory", activities=activities)["html"]
    assert "Stone quarry" in html and "Clay &lt;mix&gt;" in html and "Mineral dust" in html
    assert "<mix>" not in html
    with pytest.raises(HTTPError, match="400"):
        post("activity/manage", operation="copy-inventory", activities=[stone["id"], dust["id"]])
    snapshot = post("activity/manage", operation="copy-selected-sdf", activities=activities)
    rows = list(csv.DictReader(StringIO(snapshot["text"]), delimiter="\t"))
    assert [(row["to activity name"], float(row["amount"])) for row in rows if row["flow type"] == "biosphere"] == [
        ("Stone quarry", 1.5), ("Clay <mix>", 0.5),
    ]
    context = select_project(url, "Archive")
    with browser_request(url, "/api/activities?database=functional&kind=products") as reply:
        products = [item["id"] for item in json.load(reply)["activities"]]
    with browser_request(url, "/api/activities?database=functional&kind=processes") as reply:
        [process] = json.load(reply)["activities"]
    opened = post("activity/manage", operation="open-selected", activities=[*products, process["id"]])["activities"]
    assert opened == [[process["id"], "process"]]
    assert post("activity/manage", operation="copy-selected-sdf", activities=products) == post(
        "activity/manage", operation="copy-selected-sdf", activities=[*products, process["id"]],
    )
    with pytest.raises(HTTPError, match="400"):
        post("activity/manage", operation="open-selected", activities=[process["id"], "nonexistent"])


def test_inventory_batch_copy_preserves_providers_and_converts_backends(browser_session):
    url, _ = browser_session
    context = select_project(url)

    def post(path, **values):
        with browser_request(url, f"/api/{path}", {**context, **values}) as reply:
            return json.load(reply)

    def details(identifier):
        with browser_request(url, f"/api/activity?id={identifier}") as reply:
            return json.load(reply)

    with browser_request(url, "/api/activities?database=inventory") as reply:
        [stone] = json.load(reply)["activities"]
    with browser_request(url, "/api/activities?database=biosphere") as reply:
        [dust] = json.load(reply)["activities"]
    supplier = post("activity/manage", operation="create", name="Selected supplier", type="process", database="inventory")
    post("flow/manage", activity=supplier["id"], provider=dust["id"], operation="create", type="biosphere", amount=0.4)
    post("flow/manage", activity=stone["id"], provider=supplier["id"], operation="create",
         type="technosphere", amount=0.75)
    selected = [stone["id"], supplier["id"], stone["id"]]
    reviewed = post("activity/manage", operation="copy-selection-review", activities=selected)
    assert reviewed == {"source": "inventory", "activities": [[stone["id"], "Stone quarry"], [supplier["id"], "Selected supplier"]]}
    for name, backend in (("Classic copies", "sqlite"), ("Functional copies", "functional_sqlite")):
        post("database/manage", operation="create", name=name, backend=backend)
        with pytest.raises(HTTPError, match="400"):
            post("activity/manage", operation="copy-selection", activities=[stone["id"], dust["id"]], destination=name)
        with browser_request(url, "/api/activities?" + urlencode({"database": name})) as reply:
            assert not json.load(reply)["activities"]
        copies = post("activity/manage", operation="copy-selection", activities=selected, destination=name)["activities"]
        assert [label for _, label in copies] == ["Stone quarry", "Selected supplier"]
        copied_quarry = details(copies[0][0])
        assert copied_quarry["database"] == name and copied_quarry["id"] != stone["id"]
        assert {(item["providerId"], item["type"], item["amount"]) for item in copied_quarry["flows"]
                if item["type"] != "production"} == {(supplier["id"], "technosphere", 0.75), (dust["id"], "biosphere", 1.5)}
        assert all(item["providerDatabase"] == name for item in copied_quarry["flows"] if item["type"] == "production")
        reference = copied_quarry["products"][0]["id"] if backend == "functional_sqlite" else copied_quarry["id"]
        post("calculation/setup", operation="create", name=name, entries=[{"id": reference, "amount": 1}])
        post("calculation/setup", operation="add-many", name=name, kind="ia", selection=[["Illustrative", "Air emissions"]])
        [score] = complete_job(url, "/api/calculation", {**context, "setup": name})["result"]["scores"]
        assert (score["unit"], score["score"]) == ("kg eq", pytest.approx(3.6))
        post("database/manage", operation="readonly", name=name, readOnly=True)
        with pytest.raises(HTTPError, match="400") as error:
            post("activity/manage", operation="copy-selection", activities=selected, destination=name)
        assert "read-only" in json.load(error.value)["error"]

    duplicate = post("activity/manage", operation="copy-selection", activities=selected, destination="inventory")["activities"]
    assert len({stone["id"], supplier["id"], *(identifier for identifier, _ in duplicate)}) == 4
    quarry_copy = duplicate[0][0]
    same_family = post("activity/manage", operation="copy-selection",
                       activities=[stone["id"], quarry_copy], destination="inventory")["activities"]
    assert len(same_family) == 2
    assert len({stone["id"], quarry_copy, *(identifier for identifier, _ in same_family)}) == 4
    copied_family = [details(identifier) for identifier, _ in same_family]
    assert [item["code"] for item in copied_family] == ["stone_copy2", "stone_copy3"]
    for item in copied_family:
        assert [flow["providerId"] for flow in item["flows"] if flow["type"] == "production"] == [item["id"]]
    with browser_request(url, "/api/activities?database=inventory") as reply:
        assert json.load(reply)["total"] == 6
    with pytest.raises(HTTPError, match="409"):
        post("activity/manage", operation="copy-selection", activities=selected, destination="inventory", revision=context["revision"] - 1)


def test_inventory_batch_copy_rolls_back_and_opens_each_flattened_product(browser_session):
    url, _ = browser_session
    context = select_project(url, "Archive")

    def post(path, **values):
        with browser_request(url, f"/api/{path}", {**context, **values}) as reply:
            return json.load(reply)

    post("database/manage", operation="readonly", name="functional", readOnly=False)
    with browser_request(url, "/api/activities?database=functional&kind=products") as reply:
        products = [item["id"] for item in json.load(reply)["activities"]]
    empty = post("activity/manage", operation="create", name="No outputs", database="functional", type="process")
    [output] = empty["products"]
    post("activity/manage", operation="delete", id=output["id"], confirmed=True)
    destination = "Classic assessments"
    post("database/manage", operation="create", name=destination, backend="sqlite")
    query = urlencode({"database": destination})
    with pytest.raises(HTTPError, match="400"):
        post("activity/manage", operation="copy-selection", activities=[*products, empty["id"]], destination=destination)
    with browser_request(url, f"/api/activities?{query}") as reply:
        assert json.load(reply)["total"] == 0

    post("database/manage", operation="readonly", name="functional", readOnly=True)
    copies = post("activity/manage", operation="copy-selection", activities=products, destination=destination)["activities"]
    assert len(copies) == 2 and len({identifier for identifier, _ in copies}) == 2
    copied_products = set()
    for identifier, _ in copies:
        with browser_request(url, f"/api/activity?id={identifier}") as reply:
            node = json.load(reply)
        copied_products.add(node["referenceProduct"])
        assert node["database"] == destination
        assert any(flow["providerId"] == identifier for flow in node["flows"] if flow["type"] == "production")
    assert copied_products == {"product - 1", "product - 2"}


def test_inventory_selection_deletes_products_or_processes_and_keeps_other_setup_rows(browser_session):
    url, _ = browser_session
    context = select_project(url, "Archive")

    def post(path, **values):
        with browser_request(url, f"/api/{path}", {**context, **values}) as reply:
            return json.load(reply)

    def review(activities, **options):
        return post("activity/manage", operation="delete-selection-review", activities=activities, **options)

    def delete(activities, reviewed, **options):
        return post("activity/manage", operation="delete-selection", activities=activities, confirmed=True, reviewed=reviewed, **options)

    post("database/manage", operation="readonly", name="functional", readOnly=False)
    with browser_request(url, "/api/activities?database=functional&kind=products") as reply:
        products = {row["name"]: row["id"] for row in json.load(reply)["activities"]}
    with browser_request(url, "/api/activities?database=functional&kind=processes") as reply:
        [process] = json.load(reply)["activities"]
    first, second = products["product - 1"], products["product - 2"]
    with browser_request(url, "/api/activities?database=reference") as reply:
        [other] = json.load(reply)["activities"]
    with pytest.raises(HTTPError, match="400"):
        review([first, other["id"]])
    with browser_request(url, f"/api/activity?id={first}") as reply:
        assert json.load(reply)["processor"]["id"] == process["id"]

    targets = [first, second, first]
    planned = review(targets, target="processes")
    assert len(planned["activities"]) == 1 and planned["activities"][0]["id"] == process["id"]
    assert {node["id"] for node in planned["activities"][0]["outputs"]} == {first, second}
    assert {node["name"] for node in planned["activities"][0]["outputs"]} == {"product - 1", "product - 2"}
    with pytest.raises(HTTPError, match="400"):
        post("activity/manage", operation="delete-selection", activities=targets, target="processes", reviewed=planned["version"])

    setup = "Selection cleanup"
    post("calculation/setup", operation="create", name=setup, entries=[{"id": first, "amount": 1}])
    post("calculation/setup", operation="add", name=setup, kind="inv", entries=[
        {"id": second, "amount": 2}, {"id": other["id"], "amount": 3},
    ])
    post("calculation/setup", operation="enable", name=setup, kind="inv", row=1, active=False)
    planned = review([first])
    assert planned["setups"] == 1
    assert delete([first], planned["version"]) == {"deleted": 1, "ids": [first]}
    with browser_request(url, f"/api/activity?id={process['id']}") as reply:
        assert [item["id"] for item in json.load(reply)["products"]] == [second]
    with browser_request(url, "/api/calculation/setup?" + urlencode({"name": setup})) as reply:
        [survivor] = json.load(reply)["demands"]
    assert survivor["active"] is False
    assert [(entry["id"], entry["amount"]) for entry in survivor["entries"]] == [(second, 2), (other["id"], 3)]

    planned = review([second], target="processes")
    deleted = delete([second], planned["version"], target="processes")
    assert deleted["deleted"] == 1 and set(deleted["ids"]) == {process["id"], second}
    with browser_request(url, "/api/calculation/setup?" + urlencode({"name": setup})) as reply:
        [survivor] = json.load(reply)["demands"]
    assert survivor["active"] is False and survivor["entries"][0]["id"] == other["id"]


def test_inventory_selection_rejects_a_stale_review_then_removes_flows_and_factors(browser_session):
    url, _ = browser_session
    context = select_project(url)

    def post(path, **values):
        with browser_request(url, f"/api/{path}", {**context, **values}) as reply:
            return json.load(reply)

    with browser_request(url, "/api/activities?database=inventory") as reply:
        [quarry] = json.load(reply)["activities"]
    with browser_request(url, "/api/activities?database=biosphere") as reply:
        [dust] = json.load(reply)["activities"]
    post("database/manage", operation="readonly", name="biosphere", readOnly=False)
    silt = post("activity/manage", operation="create", type="emission", database="biosphere", name="Silt")
    unrelated = post("activity/manage", operation="create", type="emission", database="biosphere", name="Unrelated")
    def add_exchange(flow):
        post("flow/manage", operation="create", activity=quarry["id"], type="biosphere", amount=0.4, provider=flow)

    method = ["Illustrative", "Air emissions"]
    for flow in (silt, unrelated):
        post("impact-category/manage", operation="add-factor", name=method, flow=flow["id"], amount=1)
    add_exchange(silt["id"])
    selected = [dust["id"], silt["id"]]
    review = post("activity/manage", operation="delete-selection-review", activities=selected)
    assert (review["consumers"], review["exchanges"], review["methods"], review["factors"]) == (1, 2, 1, 2)
    add_exchange(silt["id"])
    with pytest.raises(HTTPError, match="400") as error:
        post("activity/manage", operation="delete-selection", activities=selected, confirmed=True, reviewed=review["version"])
    assert "Review the deletion again" in json.load(error.value)["error"]
    with browser_request(url, f"/api/activity?id={dust['id']}") as reply:
        assert json.load(reply)["name"] == "Mineral dust"

    update = post("activity/manage", operation="delete-selection-review", activities=selected)
    assert (update["exchanges"], update["factors"]) == (3, 2)
    assert post("activity/manage", operation="delete-selection", activities=selected, confirmed=True, reviewed=update["version"]) == {
        "deleted": 2, "ids": selected,
    }
    with browser_request(url, f"/api/activity?id={quarry['id']}") as reply:
        assert [flow["type"] for flow in json.load(reply)["flows"]] == ["production"]
    with browser_request(url, "/api/impact-category?" + urlencode({"name": json.dumps(method)})) as reply:
        [factor] = json.load(reply)["factors"]
    assert factor["flow"] == unrelated["id"]


def test_inventory_batch_restores_nodes_factors_and_setups_when_method_write_fails(preview_environment):
    env, log = preview_environment
    gate = Path(env["ACTIVITY_HUB_TEST_JOB_GATE"])
    trigger = gate.with_name("fail-activity-deletion")
    with gate.with_name("sitecustomize.py").open("a", encoding="utf-8") as stream:
        stream.write(
            "\nimport bw2data as bd\n"
            "original_method_write = bd.Method.write\n"
            f"trigger = Path({str(trigger)!r})\n"
            "def interrupted_method_write(self, rows, *args, **kwargs):\n"
            "    original_method_write(self, rows, *args, **kwargs)\n"
            "    if trigger.is_file() and not rows and self.name == ('Illustrative', 'Air emissions'):\n"
            "        trigger.unlink()\n"
            "        raise RuntimeError('Fixture interruption after writing the method')\n"
            "bd.Method.write = interrupted_method_write\n"
        )
    with running_preview(env, log) as url:
        context = select_project(url)

        def post(path, **values):
            with browser_request(url, f"/api/{path}", {**context, **values}) as reply:
                return json.load(reply)

        def read(path):
            with browser_request(url, f"/api/{path}") as reply:
                return json.load(reply)

        post("database/manage", operation="readonly", name="biosphere", readOnly=False)
        [quarry] = read("activities?database=inventory")["activities"]
        [dust] = read("activities?database=biosphere")["activities"]
        targets = [quarry["id"], dust["id"]]
        factor_route = "impact-category?" + urlencode({"name": json.dumps(["Illustrative", "Air emissions"])})
        setup_route = "calculation/setup?" + urlencode({"name": "Quarry assessment"})
        original_setup = read(setup_route)
        original_factors = read(factor_route)["factors"]
        original_flows = read(f"activity?id={quarry['id']}")["flows"]
        review = post("activity/manage", operation="delete-selection-review", activities=targets)
        assert review["setups"] == 1 and review["factors"] == 1
        trigger.touch()
        with pytest.raises(HTTPError, match="500"):
            post("activity/manage", operation="delete-selection", activities=targets, confirmed=True, reviewed=review["version"])
        assert not trigger.exists()
        assert read(f"activity?id={quarry['id']}")["flows"] == original_flows
        assert read(f"activity?id={dust['id']}")["name"] == "Mineral dust"
        assert read(setup_route) == original_setup
        assert read(factor_route)["factors"] == original_factors


def test_database_lifecycle_relinks_to_a_unique_provider(browser_session):
    url, _ = browser_session
    with browser_request(url, "/api/project", {"name": "Alpine materials"}) as reply:
        state = json.load(reply)
    context = {"project": state["project"], "revision": state["revision"]}
    inventory = next(db for db in state["databases"] if db["name"] == "inventory")
    assert inventory["dependencies"] == ["biosphere"]
    assert inventory["defaultAllocation"] is None
    modified = datetime.fromisoformat(inventory["modified"])

    def manage(operation, **kwargs):
        with browser_request(url, "/api/database/manage", {**context, "operation": operation, **kwargs}) as reply:
            return json.load(reply)

    created = manage("create", name="Foreground", backend="functional_sqlite")
    foreground = next(db for db in created["databases"] if db["name"] == "Foreground")
    assert not foreground["readOnly"] and foreground["defaultAllocation"] == "equal"
    manage("duplicate", name="biosphere", target="Mineral emissions", backend="sqlite")
    manage("process", name="Mineral emissions")
    linked = manage("relink", name="inventory", source="biosphere", target="Mineral emissions")
    relinked = next(db for db in linked["databases"] if db["name"] == "inventory")
    assert relinked["dependencies"] == ["Mineral emissions"]
    assert datetime.fromisoformat(relinked["modified"]) > modified
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [activity] = json.load(reply)["activities"]
    manage("readonly", name="inventory", readOnly=True)
    with browser_request(url, f"/api/activity?id={activity['id']}") as reply:
        details = json.load(reply)
    assert details["readOnly"] and all(not flow["editable"] for flow in details["flows"])
    assert any(flow["providerDatabase"] == "Mineral emissions" for flow in details["flows"])
    with pytest.raises(HTTPError, match="400"):
        manage("delete", name="Foreground")
    removed = manage("delete", name="Foreground", confirmed=True)
    assert "Foreground" not in {db["name"] for db in removed["databases"]}


def test_relink_dependencies_include_new_unprocessed_exchanges(browser_session):
    url, _ = browser_session
    context = select_project(url)
    with browser_request(url, "/api/database/manage", {
        **context, "operation": "duplicate", "name": "biosphere", "target": "Fresh providers",
    }):
        pass
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [consumer] = json.load(reply)["activities"]
    query = urlencode({"database": "Fresh providers"})
    with browser_request(url, f"/api/activities?{query}") as reply:
        [provider] = json.load(reply)["activities"]
    with browser_request(url, "/api/flow/manage", {
        **context, "operation": "create", "activity": consumer["id"], "provider": provider["id"],
        "type": "biosphere", "amount": 0.5,
    }):
        pass

    query = urlencode({**context, "name": "inventory"})
    with browser_request(url, f"/api/database/dependencies?{query}") as reply:
        assert json.load(reply)["dependencies"] == ["Fresh providers", "biosphere"]
    with browser_request(url, "/api/database/manage", {
        **context, "operation": "relink", "name": "inventory", "source": "Fresh providers", "target": "biosphere",
    }):
        pass
    with browser_request(url, f"/api/database/dependencies?{query}") as reply:
        assert json.load(reply)["dependencies"] == ["biosphere"]


@pytest.mark.parametrize("extension", ["xlsx", "bw2package"])
def test_inventory_file_exchange_reviews_before_writing(browser_session, extension):
    url, _ = browser_session
    with browser_request(url, "/api/project", {"name": "Alpine materials"}) as reply:
        state = json.load(reply)
    context = {"project": state["project"], "revision": state["revision"]}
    with inventory_export_fixture(url, context, extension, ["inventory"]) as reply:
        archive = reply.read()
        assert f".{extension}" in reply.headers["Content-Disposition"]
    upload_path = "/api/database/import/upload-job?" + urlencode({**context, "format": extension})
    with browser_request(url, upload_path, upload=b"this is not an inventory") as reply:
        malformed = json.load(reply)
    assert wait_for_job(url, malformed["id"])["state"] == "failed"
    if extension == "xlsx":
        from openpyxl import load_workbook

        workbook = load_workbook(BytesIO(archive))
        sheet = workbook.active
        for row in sheet.iter_rows():
            if row[0].value == "Exchanges":
                header = row[0].row + 1
                amount = next(cell.column for cell in sheet[header] if cell.value == "amount")
                sheet.cell(header + 1, amount).value = "invalid"
                break
        invalid = BytesIO()
        workbook.save(invalid)
        with browser_request(url, upload_path, upload=invalid.getvalue()) as reply:
            job = json.load(reply)
        assert "amount" in wait_for_job(url, job["id"])["error"].lower()
    review = inventory_upload_fixture(url, context, extension, archive)
    payload = {**context, "id": review["id"], "name": "Imported quarry", "reviewVersion": review["reviewVersion"]}
    report = complete_job(url, "/api/database/import/review-job", payload)["result"]["report"]
    assert report["activities"] == 1
    assert report["exchanges"] == 2
    assert report["unresolvedCount"] == 0
    with browser_request(url, "/api/project") as reply:
        assert "Imported quarry" not in {db["name"] for db in json.load(reply)["databases"]}
    with pytest.raises(HTTPError, match="404"):
        browser_request(url, "/api/database/import/commit", payload)
    complete_job(url, "/api/database/import/commit-job", {
        **payload, "reviewVersion": report["reviewVersion"], "preview": report.get("preview"),
    })
    with browser_request(url, "/api/project") as reply:
        assert "Imported quarry" in {db["name"] for db in json.load(reply)["databases"]}
    with browser_request(url, "/api/activities?" + urlencode({"database": "Imported quarry"})) as reply:
        [item] = json.load(reply)["activities"]
    assert item["name"] == "Stone quarry"
    assert item["unit"] == "kilogram"
    with browser_request(url, f"/api/activity?id={item['id']}") as reply:
        activity = json.load(reply)
    assert activity["code"] == "stone"
    [emission] = [flow for flow in activity["flows"] if flow["providerDatabase"] == "biosphere"]
    assert (emission["providerCode"], emission["amount"], emission["unit"]) == ("dust", 1.5, "kilogram")
    assert emission["uncertainty"] == {"uncertainty type": 3, "loc": 1.5, "scale": 0.125}

    with browser_request(url, "/api/project", {"name": "Archive"}) as reply:
        state = json.load(reply)
    context = {"project": state["project"], "revision": state["revision"]}
    review = inventory_upload_fixture(url, context, extension, archive)
    assert review["unresolvedCount"] == 1
    assert review["providers"] == ["biosphere"]
    with pytest.raises(HTTPError, match="400") as error:
        browser_request(url, "/api/database/import/commit-job", {
            **context, "id": review["id"], "name": review["name"], "reviewVersion": review["reviewVersion"],
            "preview": review.get("preview"),
        })
    assert "missing links" in json.load(error.value)["error"]
    with browser_request(url, "/api/project") as reply:
        assert "Imported quarry" not in {item["name"] for item in json.load(reply)["databases"]}


def test_batch_database_export_archives_each_inventory_and_warns_on_parameters(browser_session):
    from zipfile import ZipFile

    from openpyxl import load_workbook

    url, _ = browser_session
    context = select_project(url)

    def post(path, **values):
        with browser_request(url, f"/api/{path}", {**context, **values}) as reply:
            return json.load(reply)

    # These two names normalize to the same portable filename.
    selected = ["Export lot", "Export-lot"]
    for name in selected:
        post("database/manage", operation="duplicate", name="inventory", target=name, backend="sqlite")
    post("parameters", operation="create", scope="database", database=selected[0], name="local_scale", amount=2)

    def export(extension, databases=selected, **values):
        return inventory_export_fixture(url, context, extension, databases, **values)

    with pytest.raises(HTTPError, match="400"):
        export("xlsx", [selected[0], "Missing database"])
    with pytest.raises(HTTPError, match="409") as warning:
        export("bw2package")
    warning = json.load(warning.value)
    assert warning["code"] == "package-parameters"
    assert f"“{selected[0]}”" in warning["error"] and f"“{selected[1]}”" not in warning["error"]

    for extension in ("xlsx", "bw2package"):
        with export(extension, [*selected, selected[0]], confirmed=True) as reply:
            assert reply.headers["Content-Type"] == "application/zip"
            assert "inventories.zip" in reply.headers["Content-Disposition"]
            archive = reply.read()
        with ZipFile(BytesIO(archive)) as bundle:
            assert bundle.namelist() == [f"Export-lot.{extension}", f"Export-lot-2.{extension}"]
            for item, name in zip(bundle.namelist(), selected, strict=True):
                inventory = bundle.read(item)
                if extension == "xlsx":
                    book = load_workbook(BytesIO(inventory), read_only=True)
                    try:
                        assert book.active["B1"].value == name
                        cells = [cell for row in book.active.iter_rows(values_only=True) for cell in row]
                        assert ("local_scale" in cells) == (name == selected[0])
                    finally:
                        book.close()
                report = inventory_upload_fixture(url, context, extension, inventory)
                assert report["activities"] == 1 and report["unresolvedCount"] == 0


def test_inventory_export_job_survives_relaunch_and_keeps_captured_inventory(browser_session):
    from zipfile import ZipFile

    from openpyxl import load_workbook

    url, env = browser_session
    origin = select_project(url)
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [quarry] = json.load(reply)["activities"]
    with browser_request(url, f"/api/activity?id={quarry['id']}") as reply:
        [emission] = [flow for flow in json.load(reply)["flows"] if flow["providerCode"] == "dust"]
    gate = Path(env["ACTIVITY_HUB_TEST_JOB_GATE"])
    gate.touch()
    try:
        with browser_request(url, "/api/database/export/job", {**origin, "databases": ["inventory", "biosphere"], "format": "xlsx"}) as reply:
            started = json.load(reply)
        assert started["kind"] == "inventory-export" and started["state"] == "running"
        assert started["progress"] == "Preparing inventory export…"
        with browser_request(url, "/api/flow", {**origin, "activity": quarry["id"], "flow": emission["id"], "amount": 4}):
            pass
        archive = select_project(url, "Archive")
        relaunched = subprocess.run(LAUNCH, env=env, timeout=15, check=True, capture_output=True, text=True)
        assert url in relaunched.stdout.splitlines()
        with browser_request(url, "/api/jobs") as reply:
            [reopened] = json.load(reply)["jobs"]
        assert (reopened["id"], reopened["project"], reopened["state"]) == (started["id"], "Alpine materials", "running")
    finally:
        gate.unlink(missing_ok=True)

    completed = wait_for_job(url, started["id"])
    assert completed["state"] == "complete", completed["error"]

    def download(context):
        query = urlencode({**context, "id": started["id"]})
        return browser_request(url, f"/api/database/export/job-file?{query}")

    with pytest.raises(HTTPError, match="400") as wrong_project:
        download(archive)
    assert "originating Project" in json.load(wrong_project.value)["error"]
    origin = select_project(url)
    with download(origin) as reply:
        assert reply.headers["Content-Type"] == "application/zip"
        result = reply.read()
    with ZipFile(BytesIO(result)) as bundle:
        assert bundle.namelist() == ["inventory.xlsx", "biosphere.xlsx"]
        workbook = load_workbook(BytesIO(bundle.read("inventory.xlsx")), read_only=True)
        try:
            rows = list(workbook.active.values)
            exchange = rows.index(next(row for row in rows if row[0] == "Exchanges"))
            headers = rows[exchange + 1]
            dust = next(row for row in rows[exchange + 2:] if row[headers.index("name")] == "Mineral dust")
            assert dust[headers.index("amount")] == pytest.approx(1.5)
        finally:
            workbook.close()
    with download(origin) as reply:
        assert reply.read() == result
    with browser_request(url, f"/api/activity?id={quarry['id']}") as reply:
        saved = next(flow for flow in json.load(reply)["flows"] if flow["id"] == emission["id"])
    assert saved["amount"] == 4


def test_inventory_export_job_warns_before_start_and_cancels_without_download(browser_session):
    url, env = browser_session
    context = select_project(url)
    with browser_request(url, "/api/parameters", {**context, "operation": "create", "scope": "database",
                        "database": "inventory", "name": "export_scale", "amount": 2}):
        pass
    values = {**context, "databases": ["inventory", "biosphere"], "format": "bw2package"}
    with pytest.raises(HTTPError, match="409") as warning:
        browser_request(url, "/api/database/export/job", values)
    detail = json.load(warning.value)
    assert detail["code"] == "package-parameters" and "“inventory”" in detail["error"] and "“biosphere”" not in detail["error"]
    with browser_request(url, "/api/jobs") as reply:
        assert json.load(reply)["jobs"] == []

    gate = Path(env["ACTIVITY_HUB_TEST_JOB_GATE"])
    gate.touch()
    try:
        with browser_request(url, "/api/database/export/job", {**values, "confirmed": True}) as reply:
            job = json.load(reply)
        download = "/api/database/export/job-file?" + urlencode({**context, "id": job["id"]})
        with pytest.raises(HTTPError, match="400"):
            browser_request(url, download)
        with pytest.raises(HTTPError, match="409") as quit_warning:
            browser_request(url, "/api/quit", {})
        assert json.load(quit_warning.value)["code"] == "jobs-running"
        with browser_request(url, "/api/job/cancel", {"id": job["id"]}) as reply:
            assert json.load(reply)["state"] == "cancelled"
    finally:
        gate.unlink(missing_ok=True)
    assert wait_for_job(url, job["id"])["state"] == "cancelled"
    with pytest.raises(HTTPError, match="400"):
        browser_request(url, download)


def test_inventory_export_job_failure_hides_partial_archive(preview_environment):
    env, log = preview_environment
    damage = """
import bw2data as bd
from bw2data.backends import ExchangeDataset

bd.projects.set_current("Alpine materials", update=False)
assert ExchangeDataset.update(input_code="missing-dust").where(
    ExchangeDataset.input_database == "biosphere", ExchangeDataset.output_database == "inventory",
).execute() == 1
"""
    prepared = subprocess.run([sys.executable, "-c", damage], env=env, capture_output=True, text=True, timeout=40)
    assert prepared.returncode == 0, prepared.stderr
    with running_preview(env, log) as url:
        context = select_project(url)
        with browser_request(url, "/api/database/export/job", {**context, "databases": ["biosphere", "inventory"], "format": "xlsx"}) as reply:
            started = json.load(reply)
        result = wait_for_job(url, started["id"])
        assert result["state"] == "failed" and "inventory export" in result["error"]
        download = "/api/database/export/job-file?" + urlencode({**context, "id": started["id"]})
        with pytest.raises(HTTPError, match="400"):
            browser_request(url, download)
        with browser_request(url, "/api/project") as reply:
            assert json.load(reply)["project"] == "Alpine materials"


def test_batch_database_deletion_cleans_up_cross_database_links_and_demands(browser_session):
    url, _ = browser_session
    context = select_project(url)

    def post(path, **values):
        with browser_request(url, f"/api/{path}", {**context, **values}) as reply:
            return json.load(reply)

    def read(path):
        with browser_request(url, f"/api/{path}") as reply:
            return json.load(reply)

    names = ["Temporary supplier", "Temporary biosphere"]
    for name in names:
        post("database/manage", operation="create", name=name, backend="sqlite")
    [quarry] = read("activities?database=inventory")["activities"]
    supplier = post("activity/manage", operation="create", database=names[0], type="process", name="Supplier",
                    **{"reference product": "gravel", "unit": "kilogram"})
    emission = post("activity/manage", operation="create", database=names[1], type="emission", name="Temporary emission", unit="kilogram")
    method = ["Illustrative", "Air emissions"]
    post("impact-category/manage", operation="add-factor", name=method, flow=emission["id"], amount=7)
    external = post("flow/manage", activity=quarry["id"], operation="create", type="input-link", provider=supplier["id"], amount=1)
    post("parameters", operation="create", scope="project", name="supplier_amount", amount=2)
    post("parameters", operation="flow-formula", activity=quarry["id"], flow=external["id"], formula="supplier_amount")

    setup = "Batch deletion setup"
    path = "calculation/setup"
    post(path, operation="create", name=setup, entries=[{"id": quarry["id"], "amount": 1}, {"id": supplier["id"], "amount": 2}])
    post(path, operation="add-many", name=setup, kind="inv", selection=[quarry["id"], supplier["id"]])
    post(path, operation="enable", name=setup, kind="inv", row=1, active=False)
    query = path + "?" + urlencode({"name": setup})
    before = read(query)
    assert len(before["demands"][0]["entries"]) == 2
    for selection, confirmed in ((names, False), ([names[0], "Missing database"], True)):
        with pytest.raises(HTTPError, match="400"):
            post("database/manage", operation="delete-many", names=selection, confirmed=confirmed)
        assert read(query) == before
        assert set(names) <= {db["name"] for db in read("project")["databases"]}

    state = post("database/manage", operation="delete-many", names=[*names, names[0]], confirmed=True)
    assert {db["name"] for db in state["databases"]} == {"inventory", "biosphere"}
    assert read(query)["demands"] == before["demands"][1:2]
    assert all(flow["id"] != external["id"] for flow in read(f"activity?id={quarry['id']}")["flows"])
    assert not read("parameters?flows=true")["flows"]
    factors = read("impact-category?" + urlencode({"name": json.dumps(method)}))["factors"]
    assert [row["flowName"] for row in factors] == ["Mineral dust"]


@pytest.mark.parametrize("extension", ["xlsx", "bw2package"])
def test_inventory_import_jobs_resume_and_publish_in_origin(browser_session, extension):
    url, env = browser_session
    origin = select_project(url)

    def post(path, values):
        with browser_request(url, "/api/" + path, values) as reply:
            return json.load(reply)

    if extension == "xlsx":
        post("parameters", {**origin, "operation": "create", "scope": "database", "database": "inventory",
                            "name": "quarry_scale", "amount": 2})
    with inventory_export_fixture(url, origin, extension, ["inventory"], confirmed=True) as reply:
        inventory = reply.read()
    gate = Path(env["ACTIVITY_HUB_TEST_JOB_GATE"])
    gate.touch()
    try:
        upload = "/api/database/import/upload-job?" + urlencode({**origin, "format": extension})
        with browser_request(url, upload, upload=inventory) as reply:
            extraction = json.load(reply)
        assert extraction["state"] == "running"
        archive = select_project(url, "Archive")
        relaunched = subprocess.run(LAUNCH, env=env, timeout=15, check=True, capture_output=True, text=True)
        assert url in relaunched.stdout.splitlines()
        with browser_request(url, "/api/jobs") as reply:
            [reopened] = [item for item in json.load(reply)["jobs"] if item["id"] == extraction["id"]]
        assert reopened["id"] == extraction["id"] and reopened["state"] == "running"
    finally:
        gate.unlink(missing_ok=True)

    extraction = wait_for_job(url, extraction["id"])
    assert extraction["state"] == "complete", extraction["error"]
    staged = extraction["result"]["importId"]
    resume = "/api/database/import/staged?"
    with pytest.raises(HTTPError, match="400"):
        browser_request(url, resume + urlencode({**archive, "id": staged}))
    origin = select_project(url)
    with browser_request(url, resume + urlencode({**origin, "id": staged})) as reply:
        draft = json.load(reply)
    assert draft["report"]["unresolvedCount"] == 0
    if extension == "xlsx":
        page = post("database/import/preview", {**origin, "id": staged, "preview": draft["report"]["preview"], "view": "exchanges"})
        assert any(row["providerName"] == "Mineral dust" and row["amount"] == 1.5 for row in page["rows"])
    reviewed = post("database/import/review-job", {
        **origin, "id": staged, "name": "Restored quarry", "reviewVersion": draft["report"]["reviewVersion"],
    })
    reviewed = wait_for_job(url, reviewed["id"])
    assert reviewed["state"] == "complete", reviewed["error"]
    with browser_request(url, resume + urlencode({**origin, "id": staged})) as reply:
        assert json.load(reply)["settings"]["name"] == "Restored quarry"

    gate.touch()
    try:
        report = reviewed["result"]["report"]
        settings = {**origin, "id": staged, "name": "Restored quarry", "preview": report.get("preview"),
                    "reviewVersion": report["reviewVersion"]}
        installation = post("database/import/commit-job", settings)
        assert installation["state"] == "running"
        with browser_request(url, "/api/project") as reply:
            assert "Restored quarry" not in {item["name"] for item in json.load(reply)["databases"]}
        select_project(url, "Archive")
    finally:
        gate.unlink(missing_ok=True)
    installation = wait_for_job(url, installation["id"])
    assert installation["state"] == "complete", installation["error"]
    with browser_request(url, "/api/project") as reply:
        state = json.load(reply)
    assert state["project"] == "Archive" and "Restored quarry" not in {item["name"] for item in state["databases"]}
    origin = select_project(url)
    with browser_request(url, "/api/activities?" + urlencode({"database": "Restored quarry"})) as reply:
        [restored] = json.load(reply)["activities"]
    with browser_request(url, f"/api/activity?id={restored['id']}") as reply:
        result = json.load(reply)
    [dust] = [flow for flow in result["flows"] if flow["providerCode"] == "dust"]
    assert (dust["amount"], dust["unit"], dust["uncertainty"]["scale"]) == (1.5, "kilogram", 0.125)
    if extension == "xlsx":
        with browser_request(url, "/api/parameters") as reply:
            parameters = json.load(reply)["parameters"]
        assert any(item["database"] == "Restored quarry" and item["name"] == "quarry_scale" for item in parameters)
    with pytest.raises(HTTPError, match="400"):
        browser_request(url, resume + urlencode({**origin, "id": staged}))


def test_inventory_install_job_cancellation_and_changed_provider_preserve_review(browser_session):
    url, env = browser_session
    context = select_project(url)

    def post(path, **values):
        with browser_request(url, f"/api/{path}", {**context, **values}) as reply:
            return json.load(reply)

    with inventory_export_fixture(url, context, "xlsx", ["inventory"]) as reply:
        archive = reply.read()
    with browser_request(url, "/api/database/import/upload-job?" + urlencode({**context, "format": "xlsx"}), upload=archive) as reply:
        extraction = json.load(reply)
    extraction = wait_for_job(url, extraction["id"])
    assert extraction["state"] == "complete", extraction["error"]
    staged = extraction["result"]["importId"]
    report = post("database/import/review-job", id=staged, name="Restored quarry",
                  reviewVersion=extraction["result"]["report"]["reviewVersion"])
    report = wait_for_job(url, report["id"])
    assert report["state"] == "complete", report["error"]
    report = report["result"]["report"]
    settings = {"id": staged, "name": "Restored quarry", "preview": report["preview"], "reviewVersion": report["reviewVersion"]}
    gate = Path(env["ACTIVITY_HUB_TEST_JOB_GATE"])
    gate.touch()
    try:
        cancelled = post("database/import/commit-job", **settings)
        assert post("job/cancel", id=cancelled["id"])["state"] == "cancelled"
        started = post("database/import/commit-job", **settings)
        with browser_request(url, "/api/activities?database=biosphere") as reply:
            [dust] = json.load(reply)["activities"]
        post("database/manage", operation="readonly", name="biosphere", readOnly=False)
        post("activity/manage", operation="edit", id=dust["id"], name="Changed mineral dust")
    finally:
        gate.unlink(missing_ok=True)
    stale = wait_for_job(url, started["id"])
    assert stale["state"] == "failed" and "provider database changed" in stale["error"]
    with browser_request(url, "/api/project") as reply:
        assert "Restored quarry" not in {item["name"] for item in json.load(reply)["databases"]}
    with browser_request(url, "/api/database/import/staged?" + urlencode({**context, "id": staged})) as reply:
        assert json.load(reply)["report"]["preview"] == settings["preview"]


def test_live_inventory_publication_keeps_jobs_and_other_projects_usable(browser_session):
    url, env = browser_session
    origin = select_project(url)

    def api(path, values=None):
        with browser_request(url, "/api/" + path, values) as reply:
            return json.load(reply)

    with inventory_export_fixture(url, origin, "bw2package", ["inventory"]) as reply:
        package = reply.read()
    upload = "/api/database/import/upload-job?" + urlencode({**origin, "format": "bw2package"})
    with browser_request(url, upload, upload=package) as reply:
        extracted = wait_for_job(url, json.load(reply)["id"])
    name = "Published quarry"
    context = {**origin, "id": extracted["result"]["importId"], "name": name}
    review = api("database/import/review-job", {**context, "reviewVersion": extracted["result"]["report"]["reviewVersion"]})
    review = wait_for_job(url, review["id"])
    assert review["state"] == "complete", review["error"]
    context["reviewVersion"] = review["result"]["report"]["reviewVersion"]
    gate = Path(env["ACTIVITY_HUB_TEST_PUBLISH_GATE"])
    failure = Path(env["ACTIVITY_HUB_TEST_PUBLISH_FAILURE"])
    gate.touch()
    failure.touch()
    try:
        job = api("database/import/commit-job", context)
        publishing = wait_for_job(url, job["id"], until=lambda status: status.get("cancellable") is False)
        assert publishing["state"] == "running" and "Publishing inventory" in publishing["progress"]
        deadline = time.monotonic() + 10
        while not gate.with_suffix(".ready").exists() and time.monotonic() < deadline:
            time.sleep(.05)
        assert gate.with_suffix(".ready").is_file()
        [publication_lock] = Path(env["ACTIVITY_HUB_RUNTIME_DIR"]).rglob("publication.sqlite")
        with closing(sqlite3.connect(publication_lock, timeout=0)) as lock:
            with pytest.raises(sqlite3.OperationalError, match="database is locked"):
                lock.execute("BEGIN IMMEDIATE")
        relaunched = subprocess.run(LAUNCH, env=env, timeout=15, check=True, capture_output=True, text=True)
        assert url in relaunched.stdout.splitlines()
        state = api("project")
        assert state["publishingInventory"] and name not in {db["name"] for db in state["databases"]}
        jobs = api("jobs")["jobs"]
        assert any(row["id"] == job["id"] and row["cancellable"] is False for row in jobs)
        with pytest.raises(HTTPError, match="409") as blocked:
            api("database/manage", {**origin, "operation": "create", "name": "Overlapping edit"})
        assert json.load(blocked.value)["code"] == "inventory-publication"
        with pytest.raises(HTTPError, match="400"):
            api("job/cancel", {"id": job["id"]})
        with pytest.raises(HTTPError, match="409") as blocked:
            api("quit", {"confirmed": True})
        assert json.load(blocked.value)["code"] == "inventory-publication"

        archive = select_project(url, "Archive")
        api("database/manage", {**archive, "operation": "create", "name": "Unrelated edit"})
        export = api("database/export/job", {**archive, "databases": ["reference"], "format": "bw2package"})
        export = wait_for_job(url, export["id"])
        assert export["state"] == "complete" and export["project"] == "Archive", export["error"]
        for path, values in [
            ("project", {**archive, "name": origin["project"]}),
            ("project/manage", {**archive, "operation": "duplicate", "sourceProject": origin["project"], "name": "Copy"}),
            ("project/manage", {**archive, "operation": "delete", "names": [origin["project"]], "confirmed": True}),
        ]:
            with pytest.raises(HTTPError, match="409") as blocked:
                api(path, values)
            assert json.load(blocked.value)["code"] == "inventory-publication"
    finally:
        gate.unlink(missing_ok=True)
    failed = wait_for_job(url, job["id"])
    assert failed["state"] == "failed"
    failure.unlink()
    assert "Unrelated edit" in {db["name"] for db in api("project")["databases"]}
    origin = select_project(url)
    assert name not in {db["name"] for db in api("project")["databases"]}
    assert api("activities?q=stone")["total"] == 1
    retry = api("database/import/commit-job", {**context, **origin})
    retry = wait_for_job(url, retry["id"])
    assert retry["state"] == "complete", retry["error"]
    assert not api("project")["publishingInventory"]
    [stone] = api("activities?" + urlencode({"database": name}))["activities"]
    [dust] = [flow for flow in api(f"activity?id={stone['id']}")["flows"] if flow["providerCode"] == "dust"]
    assert (dust["amount"], dust["providerName"]) == (1.5, "Mineral dust")


def test_launcher_waits_for_publication_owned_by_an_interrupted_service(preview_environment):
    env, log = preview_environment
    with running_preview(env, log):
        pass
    runtime = Path(env["ACTIVITY_HUB_RUNTIME_DIR"])
    [publication_lock] = runtime.rglob("publication.sqlite")
    with closing(sqlite3.connect(publication_lock, timeout=0)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        result = subprocess.run(LAUNCH, env=env, capture_output=True, text=True, timeout=10)
        assert result.returncode == 1
        assert "An inventory is still publishing." in result.stderr
    with running_preview(env, log) as url:
        with browser_request(url, "/api/project") as reply:
            assert json.load(reply)["publishingInventory"] is False


@pytest.mark.parametrize("extension", ["xlsx", "bw2package"])
def test_inventory_install_requires_the_latest_review_and_its_provider_state(browser_session, extension):
    url, env = browser_session
    context = select_project(url)

    def read(path):
        with browser_request(url, "/api/" + path) as reply:
            return json.load(reply)

    def post(path, **values):
        with browser_request(url, "/api/" + path, {**context, **values}) as reply:
            return json.load(reply)

    def latest(import_id):
        return read("database/import/staged?" + urlencode({**context, "id": import_id}))

    def import_values(import_id, report, links=()):
        return {"id": import_id, "name": report["name"], "preview": report.get("preview"),
                "reviewVersion": report["reviewVersion"], "exchangeLinks": list(links)}

    with inventory_export_fixture(url, context, extension, ["inventory"]) as reply:
        archive = reply.read()
    with browser_request(url, "/api/database/import/upload-job?" + urlencode({**context, "format": extension}), upload=archive) as reply:
        extraction = wait_for_job(url, json.load(reply)["id"])
    old = import_values(extraction["result"]["importId"], extraction["result"]["report"])
    reviewed = post("database/import/review-job", **{**old, "name": "Reviewed quarry"})
    reviewed = wait_for_job(url, reviewed["id"])
    assert reviewed["state"] == "complete", reviewed["error"]
    current = import_values(old["id"], reviewed["result"]["report"])
    for action in ("review-job", "commit-job", "discard"):
        with pytest.raises(HTTPError, match="400") as error:
            post("database/import/" + action, **old)
        assert "Reopen the latest review from Jobs" in json.load(error.value)["error"]
    assert latest(old["id"])["report"]["reviewVersion"] == current["reviewVersion"]
    with pytest.raises(HTTPError, match="400") as error:
        post("database/import/commit-job", **{**current, "name": "Unreviewed quarry"})
    assert "Validate the changed inventory settings" in json.load(error.value)["error"]

    [dust] = read("activities?database=biosphere")["activities"]
    post("database/manage", operation="readonly", name="biosphere", readOnly=False)
    post("activity/manage", operation="edit", id=dust["id"], name="Updated mineral dust")
    with pytest.raises(HTTPError, match="400") as error:
        post("database/import/commit-job", **current)
    assert "provider database changed" in json.load(error.value)["error"]
    assert "Reviewed quarry" not in {item["name"] for item in read("project")["databases"]}

    links = []
    if extension == "xlsx":
        rows = post("database/import/preview", id=old["id"], preview=current["preview"], view="exchanges")["rows"]
        [emission] = [row for row in rows if row["type"] == "biosphere"]
        links.append({"activity": emission["activityCode"], "index": emission["index"], "provider": dust["id"]})
    reviewed = post("database/import/review-job", **{**current, "exchangeLinks": links})
    reviewed = wait_for_job(url, reviewed["id"])
    assert reviewed["state"] == "complete", reviewed["error"]
    current = import_values(old["id"], reviewed["result"]["report"], links)
    gate = Path(env["ACTIVITY_HUB_TEST_JOB_GATE"])
    gate.touch()
    try:
        installation = post("database/import/commit-job", **current)
        post("database/manage", operation="create", name=current["name"])
    finally:
        gate.unlink(missing_ok=True)
    installation = wait_for_job(url, installation["id"])
    assert installation["state"] == "failed" and "already exists" in installation["error"]
    assert read("activities?database=Reviewed+quarry")["total"] == 0
    reopened = latest(old["id"])["report"]
    assert reopened["nameConflict"] is True and reopened["reviewVersion"] == current["reviewVersion"]
    reviewed = post("database/import/review-job", **{**current, "name": "Restored quarry"})
    reviewed = wait_for_job(url, reviewed["id"])
    assert reviewed["state"] == "complete", reviewed["error"]
    installation = post("database/import/commit-job", **import_values(old["id"], reviewed["result"]["report"], links))
    installation = wait_for_job(url, installation["id"])
    assert installation["state"] == "complete", installation["error"]
    [stone] = read("activities?database=Restored+quarry")["activities"]
    [dust] = [flow for flow in read(f"activity?id={stone['id']}")["flows"] if flow["providerCode"] == "dust"]
    assert dust["providerName"] == "Updated mineral dust" and dust["amount"] == 1.5


def test_excel_inventory_preview_and_selected_exchange_links(preview_environment):
    env, log = preview_environment
    fixture = """
import bw2data as bd

bd.projects.set_current("Alpine materials", update=False)
quarry = bd.get_node(database="inventory", code="stone")
quarry["inventory source note"] = "Supplier inventory"
quarry.save(signal=False)
quarry.new_exchange(input=("biosphere", "dust"), amount=0.25, type="biosphere",
                    **{"measurement note": "Measured at source", "minimum": 0}).save(signal=False)
bd.Database("Alternative emissions").write({
    ("Alternative emissions", "modelled-dust"): {"name": "Modelled mineral dust", "unit": "kilogram", "type": "emission"},
})
"""
    prepared = subprocess.run([sys.executable, "-c", fixture], env=env, capture_output=True, text=True, timeout=40)
    assert prepared.returncode == 0, prepared.stderr
    with running_preview(env, log) as url:
        context = select_project(url)
        with browser_request(url, "/api/activities?database=Alternative+emissions") as reply:
            [provider] = json.load(reply)["activities"]
        with inventory_export_fixture(url, context, "xlsx", ["inventory"]) as reply:
            workbook = reply.read()
        staged = inventory_upload_fixture(url, context, "xlsx", workbook)
        payload = {**context, "id": staged["id"], "name": "Reviewed quarry"}

        def preview(report, view, **selection):
            with browser_request(url, "/api/database/import/preview", {
                **payload, "preview": report["preview"], "view": view, **selection,
            }) as reply:
                return json.load(reply)

        [quarry] = preview(staged, "activities")["rows"]
        assert (quarry["code"], quarry["name"], quarry["exchanges"], quarry["unlinked"]) == ("stone", "Stone quarry", 3, 0)
        assert "details" not in quarry
        activity_details = preview(staged, "activities", details=True)
        [quarry] = activity_details["rows"]
        assert dict(zip(activity_details["fields"], quarry["details"], strict=True))["inventory source note"] == "Supplier inventory"
        assert "exchanges" not in activity_details["fields"]
        exchanges = preview(staged, "exchanges", activity="stone")
        assert exchanges["total"] == 3
        chosen, = [row for row in exchanges["rows"] if row["type"] == "biosphere" and row["amount"] == 1.5]
        assert chosen["provider"] == ["biosphere", "dust"] and chosen["link"] == "linked"
        edge_details = preview(staged, "exchanges", activity="stone", details=True)
        by_amount = {row["amount"]: dict(zip(edge_details["fields"], row["details"], strict=True))
                     for row in edge_details["rows"] if row["type"] == "biosphere"}
        assert by_amount[1.5]["scale"] == "0.125"
        assert by_amount[1.5]["database"] == "biosphere"
        assert by_amount[0.25]["scale"] == ""
        assert by_amount[0.25]["measurement note"] == "Measured at source"
        assert by_amount[0.25]["minimum"] == "0"
        detailed = preview(staged, "activities", details=True, filters={"detail:inventory source note": "^supplier"}, group="location")
        assert detailed["total"] == 1 and detailed["groups"] == [["CH"]]
        assert detailed["rows"][0]["code"] == "stone"
        filtered = preview(staged, "exchanges", activity="stone", filters={"type": "^BIOSPHERE$", "providerLabel": "mineral"},
                           group="type", sort="amount", direction="asc")
        assert filtered["groups"] == [["biosphere"], ["biosphere"]]
        assert [row["amount"] for row in filtered["rows"]] == [0.25, 1.5]
        assert filtered["rows"][1]["index"] == chosen["index"]
        with pytest.raises(HTTPError, match="400"):
            preview(staged, "exchanges", filters={"link": "["})
        overrides = [{"activity": "stone", "index": chosen["index"], "provider": provider["id"]}]
        with pytest.raises(HTTPError, match="400") as unreviewed:
            browser_request(url, "/api/database/import/commit-job", {
                **payload, "reviewVersion": staged["reviewVersion"], "exchangeLinks": overrides, "preview": staged["preview"],
            })
        assert "validate" in json.load(unreviewed.value)["error"].lower()
        review_values = {**payload, "reviewVersion": staged["reviewVersion"]}
        with browser_request(url, "/api/database/import/review-job", {
            **review_values, "exchangeLinks": [{**overrides[0], "index": 9999}],
        }) as reply:
            unknown = json.load(reply)
        assert "exchange" in wait_for_job(url, unknown["id"])["error"].lower()
        reviewed = complete_job(url, "/api/database/import/review-job", {
            **review_values, "exchangeLinks": overrides,
        })["result"]["report"]
        with pytest.raises(HTTPError, match="400"):
            preview(staged, "exchanges")
        reviewed_rows = preview(reviewed, "exchanges", activity="stone")["rows"]
        assert [(row["amount"], row["provider"], row["link"]) for row in reviewed_rows if row["type"] == "biosphere"] == [
            (1.5, ["Alternative emissions", "modelled-dust"], "relinked"),
            (0.25, ["biosphere", "dust"], "linked"),
        ]
        with browser_request(url, "/api/project") as reply:
            assert "Reviewed quarry" not in {database["name"] for database in json.load(reply)["databases"]}
        complete_job(url, "/api/database/import/commit-job", {
            **payload, "reviewVersion": reviewed["reviewVersion"], "exchangeLinks": overrides, "preview": reviewed["preview"],
        })
        with browser_request(url, "/api/project") as reply:
            assert "Reviewed quarry" in {database["name"] for database in json.load(reply)["databases"]}
        with browser_request(url, "/api/activities?database=Reviewed+quarry") as reply:
            [activity] = json.load(reply)["activities"]
        with browser_request(url, f"/api/activity?id={activity['id']}") as reply:
            flows = json.load(reply)["flows"]
        assert {(row["amount"], row["providerDatabase"], row["providerCode"]) for row in flows if row["type"] == "biosphere"} == {
            (1.5, "Alternative emissions", "modelled-dust"), (0.25, "biosphere", "dust"),
        }
        [relinked] = [row for row in flows if row["providerDatabase"] == "Alternative emissions"]
        assert relinked["unit"] == "kilogram" and relinked["uncertainty"]["scale"] == 0.125


def test_excel_inventory_preview_orders_and_filters_before_paging():
    from activity_browser.web.inventory_files import InventoryPreview

    activities = {}
    for index in range(52):
        code = f"source-{index:02d}"
        activities[("workbook", code)] = {
            "code": code, "database": "workbook", "name": "Shared label", "location": "CH" if index < 50 else "FR",
            "exchanges": [{"name": "Dust", "type": "biosphere", "amount": index - 25}],
        }
    inventory = InventoryPreview(activities, {}, set())
    first = inventory.page("activities", 0, None, sort="code", direction="desc")
    assert first["total"] == 52 and first["rows"][0]["code"] == "source-51"
    assert first["rows"][-1]["code"] == "source-02"
    filtered = inventory.page("activities", 0, None, filters={"location": "^fr$"})
    assert filtered["total"] == 2 and [row["code"] for row in filtered["rows"]] == ["source-50", "source-51"]
    grouped = inventory.page("exchanges", 50, None, group="activity", sort="amount", direction="desc")
    assert grouped["total"] == 52 and grouped["groups"] == [
        ["Shared label · FR · workbook · source-50"], ["Shared label · FR · workbook · source-51"],
    ]
    assert [(row["activityCode"], row["index"]) for row in grouped["rows"]] == [("source-50", 0), ("source-51", 0)]


@pytest.mark.parametrize(("status", "expected"), [
    (401, "ecoinvent rejected the login."),
    (403, "ecoinvent denied access."),
    (503, "Could not load ecoinvent releases."),
])
def test_ecoinvent_release_options_report_authentication_and_service_errors(monkeypatch, status, expected):
    from requests import HTTPError, Response

    from activity_browser.web import ecoinvent

    response = Response()
    response.status_code = status

    def unavailable(_values):
        raise HTTPError("Third-party response detail", response=response)

    monkeypatch.setattr(ecoinvent, "release_client", unavailable)
    with pytest.raises(ValueError) as error:
        ecoinvent.release_options({})
    assert str(error.value).startswith(expected)
    assert "Third-party response detail" not in str(error.value)


def test_ecoinvent_job_publishes_only_to_original_project(browser_session):
    from fixtures.web_ecoinvent_release import release_archive

    url, env = browser_session
    with browser_request(url, "/api/project", {"name": "Alpine materials"}) as reply:
        state = json.load(reply)
    query = urlencode({"project": state["project"], "revision": state["revision"],
                       "database": "Illustrative release", "biosphere": "Illustrative biosphere", "importBiosphere": "true"})
    route = "/api/ecoinvent/upload?" + query

    with browser_request(url, route, upload=b"malformed seven zip file") as reply:
        job = json.load(reply)
    assert wait_for_job(url, job["id"])["state"] == "failed"
    with browser_request(url, "/api/project") as reply:
        assert {item["name"] for item in json.load(reply)["databases"]} == {"biosphere", "inventory"}
    archive = release_archive()
    hold = Path(env["ACTIVITY_HUB_TEST_JOB_GATE"])
    hold.touch()
    with browser_request(url, route, upload=archive) as reply:
        cancelled = json.load(reply)
    with browser_request(url, "/api/job/cancel", {"id": cancelled["id"]}) as reply:
        assert json.load(reply)["state"] == "cancelled"
    with browser_request(url, "/api/project") as reply:
        assert {item["name"] for item in json.load(reply)["databases"]} == {"biosphere", "inventory"}
    publication_hold = Path(env["ACTIVITY_HUB_TEST_PUBLISH_GATE"])
    publication_hold.touch()
    try:
        with browser_request(url, route, upload=archive) as reply:
            job = json.load(reply)
        assert job["kind"] == "ecoinvent"
        other = select_project(url, "Archive")
        hold.unlink()
        started = wait_for_job(url, job["id"], until=lambda status: status.get("cancellable") is False)
        assert started["state"] == "running" and "Publishing inventory" in started["progress"]
        with browser_request(url, "/api/database/manage", {
            **other, "operation": "create", "name": "Independent database",
        }) as reply:
            assert "Independent database" in {item["name"] for item in json.load(reply)["databases"]}
        with pytest.raises(HTTPError, match="409") as conflict:
            select_project(url, "Alpine materials")
        assert json.load(conflict.value)["code"] == "inventory-publication"
    finally:
        hold.unlink(missing_ok=True)
        publication_hold.unlink(missing_ok=True)
    finished = wait_for_job(url, job["id"])
    assert finished["state"] == "complete", finished["error"]
    with browser_request(url, "/api/project") as reply:
        state = json.load(reply)
    assert state["project"] == "Archive"
    assert "Illustrative release" not in {item["name"] for item in state["databases"]}
    with browser_request(url, "/api/project", {"name": "Alpine materials"}):
        pass
    with browser_request(url, "/api/activities?" + urlencode({"database": "Illustrative release"})) as reply:
        activities = {activity["name"]: activity["id"] for activity in json.load(reply)["activities"]}
    assert set(activities) == {"Illustrative process", "Illustrative supplier"}
    for name, flow_type, product, database, amount in (
        ("Illustrative process", "technosphere", "Fixture supply", "Illustrative release", 2),
        ("Illustrative supplier", "biosphere", "Fixture dust", "Illustrative biosphere", 0.1),
    ):
        with browser_request(url, f"/api/activity?id={activities[name]}") as reply:
            [flow] = [item for item in json.load(reply)["flows"] if item["type"] == flow_type]
        assert (flow["product"], flow["providerDatabase"], flow["amount"], flow["unit"]) == (product, database, amount, "kilogram")
        assert flow["providerId"]
    origin = select_project(url)
    reuse_query = urlencode({**origin, "database": "Illustrative reuse", "biosphere": "Illustrative biosphere", "importBiosphere": "false"})
    with browser_request(url, "/api/ecoinvent/upload?" + reuse_query, upload=archive) as reply:
        reused = wait_for_job(url, json.load(reply)["id"])
    assert reused["state"] == "complete", reused["error"]
    assert reused["result"]["databases"] == ["Illustrative reuse"]
    with browser_request(url, "/api/project") as reply:
        [metadata] = [db for db in json.load(reply)["databases"] if db["name"] == "Illustrative reuse"]
    assert metadata["dependencies"] == ["Illustrative biosphere"]


@pytest.mark.parametrize("source", ["file", "remote"])
def test_ecoinvent_release_opens_impact_workbook_for_review(browser_session, source):
    from fixtures.web_ecoinvent_release import implementation_workbook, release_archive

    url, env = browser_session
    context = select_project(url)
    archive = release_archive()
    workbook = implementation_workbook()
    values = {**context, "database": "Reviewed release", "biosphere": "Reviewed biosphere",
              "importBiosphere": True, "lcia": source}
    if source == "file":
        query = urlencode({**context, "filename": "Implementation.xlsx"})
        with browser_request(url, "/api/impact-files/upload?" + query, upload=workbook) as reply:
            values["lciaId"] = json.load(reply)["id"]
        route = "/api/ecoinvent/upload?" + urlencode({**values, "importBiosphere": "true"})
        job = browser_request(url, route, upload=archive)
    else:
        fixture_dir = Path(env["ACTIVITY_HUB_TEST_JOB_GATE"]).parent
        (fixture_dir / "LCIA_implementation_3.12.xlsx").write_bytes(workbook)
        (fixture_dir / "release.7z").write_bytes(archive)
        fixture_module = str(Path(__file__).with_name("fixtures") / "web_ecoinvent_release.py")
        with (fixture_dir / "sitecustomize.py").open("a", encoding="utf-8") as stream:
            stream.write("\nif os.environ.get('ACTIVITY_HUB_WORKER') == '1':\n"
                         f"    import runpy\n    runpy.run_path({fixture_module!r})['use_remote_release_fixture']({str(fixture_dir)!r})\n")
        job = browser_request(url, "/api/ecoinvent/import", {
            **values, "version": "3.12", "model": "cutoff", "username": "fixture-user", "password": "fixture-password",
        })

    with job as reply:
        identifier = json.load(reply)["id"]
    status = wait_for_job(url, identifier)
    assert status["state"] == "complete", status["error"]
    assert status["impactReview"] is True
    archive_context = select_project(url, "Archive")
    with pytest.raises(HTTPError, match="400"):
        browser_request(url, "/api/ecoinvent/impact-review", {**archive_context, "job": identifier})
    context = select_project(url)
    with browser_request(url, "/api/impact-categories?q=Vendor") as reply:
        assert not json.load(reply)["categories"]
    with browser_request(url, "/api/ecoinvent/impact-review", {**context, "job": identifier}) as reply:
        draft = json.load(reply)
    assert draft["biosphere"] == "Reviewed biosphere"
    payload = {**context, **draft, "format": "ecoinvent-xlsx", "conflict": "skip"}
    name = ["Vendor", "Particles", "Total"]
    with browser_request(url, "/api/impact-files/review", payload) as reply:
        report = json.load(reply)
    assert (report["names"], report["linked"], report["unlinked"]) == ([name], 1, 0)
    with browser_request(url, "/api/impact-files/commit", {**payload, "reviewedNames": report["names"]}) as reply:
        assert json.load(reply)["names"] == [name]
    with browser_request(url, "/api/impact-category?" + urlencode({"name": json.dumps(name)})) as reply:
        category = json.load(reply)
    assert category["unit"] == "kg eq"
    [factor] = category["factors"]
    assert (factor["flowName"], factor["database"], factor["amount"]) == ("Fixture dust", "Reviewed biosphere", 3)
    with browser_request(url, "/api/activities?" + urlencode({"database": "Reviewed release"})) as reply:
        process = next(item for item in json.load(reply)["activities"] if item["name"] == "Illustrative process")
    setup = "Reviewed release assessment"
    with browser_request(url, "/api/calculation/setup", {
        **context, "operation": "create", "name": setup, "entries": [{"id": process["id"], "amount": 1}],
    }):
        pass
    with browser_request(url, "/api/calculation/setup", {
        **context, "operation": "add-many", "name": setup, "kind": "ia", "selection": [name],
    }):
        pass
    [score] = complete_job(url, "/api/calculation", {**context, "setup": setup})["result"]["scores"]
    assert score["score"] == pytest.approx(0.6) and score["unit"] == "kg eq"


@pytest.mark.parametrize("problem", ["destination-taken", "worker-interrupted"])
def test_ecoinvent_failed_publication_preserves_existing_databases(browser_session, problem):
    from fixtures.web_ecoinvent_release import release_archive

    url, env = browser_session
    origin = select_project(url)
    database, biosphere = "Illustrative release", "Illustrative biosphere"
    route = "/api/ecoinvent/upload?" + urlencode({
        **origin, "database": database, "biosphere": biosphere, "importBiosphere": "true",
    })
    expected = {"biosphere", "inventory"}
    archive = release_archive()
    hold = Path(env["ACTIVITY_HUB_TEST_JOB_GATE"])
    failure = Path(env["ACTIVITY_HUB_TEST_PUBLISH_FAILURE"])
    try:
        if problem == "destination-taken":
            hold.touch()
        else:
            failure.write_text("after-first", encoding="utf-8")
        with browser_request(url, route, upload=archive) as reply:
            job = json.load(reply)
        if problem == "destination-taken":
            with browser_request(url, "/api/database/manage", {
                **origin, "operation": "create", "name": database,
            }):
                pass
            expected.add(database)
            hold.unlink()
        failed = wait_for_job(url, job["id"])
        assert failed["state"] == "failed", failed
        if problem == "destination-taken":
            assert "Choose another name" in failed["error"]
            with browser_request(url, "/api/activities?" + urlencode({"database": database})) as reply:
                assert json.load(reply)["total"] == 0
        with browser_request(url, "/api/project") as reply:
            assert {item["name"] for item in json.load(reply)["databases"]} == expected
        with browser_request(url, "/api/activities?" + urlencode({"q": 'name:"Fixture dust"'})) as reply:
            assert json.load(reply)["total"] == 0
    finally:
        hold.unlink(missing_ok=True)
        failure.unlink(missing_ok=True)

    if problem == "worker-interrupted":
        with browser_request(url, route, upload=archive) as reply:
            retry = json.load(reply)
        completed = wait_for_job(url, retry["id"])
        assert completed["state"] == "complete", completed["error"]
        assert completed["result"]["databases"] == [biosphere, database]


def test_activity_management_classic_and_functional(browser_session):
    url, _ = browser_session
    with browser_request(url, "/api/project", {"name": "Alpine materials"}) as reply:
        state = json.load(reply)
    context = {"project": state["project"], "revision": state["revision"]}
    with browser_request(url, "/api/database/manage", {**context, "name": "Functional foreground", "operation": "create"}):
        pass
    with browser_request(url, "/api/activities?database=Functional+foreground") as reply:
        empty = json.load(reply)
    assert empty["activities"] == [] and empty["total"] == 0

    def manage(operation, **kwargs):
        with browser_request(url, "/api/activity/manage", {**context, "operation": operation, **kwargs}) as reply:
            return json.load(reply)

    def locations(**overrides):
        with browser_request(url, "/api/activities/locations?" + urlencode({**context, **overrides})) as reply:
            return json.load(reply)["locations"]

    assert "CH" in locations()
    classic = manage("create", name="Ceramics", database="inventory", type="process", unit="kilogram", location="DE")
    assert locations().count("DE") == 1
    with pytest.raises(HTTPError, match="409"):
        locations(revision=context["revision"] - 1)
    assert classic["type"] == "processwithreferenceproduct"
    assert any(row["type"] == "production" and row["amount"] == 1 for row in classic["flows"])
    changes = {"name": "Ceramic kiln", "comment": "Uses recycled aggregate", "classifications": [["CPC", "373"]]}
    updated = manage("edit", id=classic["id"], **changes)
    assert (updated["name"], updated["description"], updated["classifications"]) == (
        changes["name"], changes["comment"], changes["classifications"],
    )
    copied = manage("copy", id=classic["id"], destination="Functional foreground")
    assert copied["database"] == "Functional foreground"
    [product] = copied["products"]
    assert product["product"] == "Ceramics"
    with browser_request(url, "/api/activities?database=Functional+foreground") as reply:
        assert {row["id"] for row in json.load(reply)["activities"]} == {copied["id"], product["id"]}
    waste = manage("create", database=copied["database"], processor=copied["id"], type="waste", name="Kiln ash", unit="kilogram")
    assert waste["type"] == "waste" and waste["processor"]["id"] == copied["id"]
    with browser_request(url, "/api/activity/data?" + urlencode({"id": copied["id"]})) as reply:
        data = json.load(reply)["nodes"]
    assert {item["id"] for item in data} == {copied["id"], product["id"], waste["id"]}
    raw_product = next(item for item in data if item["id"] == product["id"])
    assert any(field["name"] == "code" and not field["editable"] for field in raw_product["fields"])
    assert any(field["name"] == "location" and not field["editable"] for field in raw_product["fields"])
    unit = next(field for field in raw_product["fields"] if field["name"] == "unit")

    def inspect(filters, **overrides):
        query = urlencode({**context, "id": copied["id"], "filters": json.dumps(filters), **overrides})
        with browser_request(url, f"/api/activity/data?{query}") as reply:
            return json.load(reply)["nodes"]

    [matched] = inspect({"activity": "^CERAMICS$", "field": "^unit$", "database": "foreground"})
    assert (matched["id"], matched["label"], matched["database"], matched["fields"]) == (
        product["id"], "Ceramics", copied["database"], [unit],
    )
    [read_only] = inspect({"id": f"^{waste['id']}$", "field": "^location$"})
    assert read_only["id"] == waste["id"] and not read_only["fields"][0]["editable"]
    assert inspect({"field": "^unit$", "value": "missing"}) == []
    with pytest.raises(HTTPError, match="400"):
        inspect({"field": "["})
    with pytest.raises(HTTPError, match="409"):
        inspect({}, revision=context["revision"] - 1)

    values = {"id": product["id"], "field": "unit", "previous": unit["value"]}
    with pytest.raises(HTTPError, match="400"):
        manage("edit-data", **values, value="1 + 2")
    assert manage("edit-data", **values, value="'gram'") == {"saved": True}
    [edited_product] = inspect({"field": "^unit$", "value": "^'gram'$"})
    assert edited_product["id"] == product["id"]
    with pytest.raises(HTTPError, match="400"):
        manage("edit-data", **values, value="'tonne'")
    with browser_request(url, "/api/activity?" + urlencode({"id": product["id"]})) as reply:
        assert json.load(reply)["unit"] == "gram"
    duplicate = manage("copy", id=copied["id"])
    assert duplicate["id"] != copied["id"]
    assert {item["product"] for item in duplicate["products"]} == {"Ceramics", "Kiln ash"}
    classic_copy = manage("copy", id=product["id"], destination="inventory")
    assert classic_copy["type"] == "processwithreferenceproduct"
    assert classic_copy["referenceProduct"] == "Ceramics"
    with pytest.raises(HTTPError, match="400"):
        manage("delete", id=waste["id"])
    assert manage("delete", id=waste["id"], confirmed=True)["deleted"]
    assert manage("delete-review", id=copied["id"])["products"] == ["Ceramics"]
    manage("delete", id=copied["id"], confirmed=True)
    with pytest.raises(HTTPError, match="400"):
        browser_request(url, f"/api/activity?id={product['id']}")

    elementary = manage("create", type="emission", database="Functional foreground", name="Nitrogen", unit="kilogram", categories=["air"])
    assert elementary["type"] == "emission" and elementary["categories"] == ["air"]
    updated_flow = manage("edit", id=elementary["id"], name="Nitrogen release", type="emission", categories=["air", "urban"])
    assert updated_flow["categories"] == ["air", "urban"]
    manage("delete", id=elementary["id"], confirmed=True)
    with browser_request(url, "/api/activities?database=biosphere") as reply:
        [dust] = json.load(reply)["activities"]
    with browser_request(url, f"/api/activity?id={dust['id']}") as reply:
        assert json.load(reply)["consumers"][0]["name"] == "Stone quarry"
    with browser_request(url, "/api/activity/data?" + urlencode({"id": dust["id"]})) as reply:
        assert all(not field["editable"] for field in json.load(reply)["nodes"][0]["fields"])
    with pytest.raises(HTTPError, match="400"):
        manage("edit-data", id=dust["id"], field="name", previous="'Mineral dust'", value="'New name'")
    with pytest.raises(HTTPError, match="400"):
        manage("edit", id=dust["id"], name="Read-only")


def test_flow_uncertainty_clipboard_and_product_allocation(browser_session):
    url, _ = browser_session
    with browser_request(url, "/api/project", {"name": "Alpine materials"}) as reply:
        state = json.load(reply)
    context = {"project": state["project"], "revision": state["revision"]}

    def request_json(path, values):
        with browser_request(url, f"/api/{path}", {**context, **values}) as reply:
            return json.load(reply)

    with browser_request(url, "/api/activities?database=biosphere") as reply:
        [dust] = json.load(reply)["activities"]
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [stone] = json.load(reply)["activities"]
    created = request_json("flow/manage", {"activity": stone["id"], "operation": "create", "type": "biosphere", "provider": dust["id"], "amount": 0.4})
    flow = {"activity": stone["id"], "flow": created["id"]}
    stored = request_json("flow/manage", {**flow, "operation": "copy-sdf"})
    assert "Mineral dust" in stored["text"] and "0.4" in stored["text"]
    pedigree = {"reliability": 2, "completeness": 2, "temporal correlation": 2, "geographical correlation": 2,
                "further technological correlation": 2, "basic uncertainty": 1.1}
    uncertainty = {"uncertainty type": 2, "loc": -0.916290731874155}
    curve = request_json("uncertainty/preview", {"uncertainty": uncertainty, "pedigree": pedigree})
    assert len(curve["points"]) > 20 and all(len(point) == 2 for point in curve["points"])
    request_json("flow/manage", {**flow, "operation": "uncertainty", "uncertainty": uncertainty, "pedigree": pedigree})
    with browser_request(url, f"/api/activity?id={stone['id']}") as reply:
        saved = next(row for row in json.load(reply)["flows"] if row["id"] == created["id"])
    assert saved["uncertainty"]["scale"] > 0 and saved["pedigree"] == pedigree
    assert (saved["providerName"], saved["providerDatabase"]) == ("Mineral dust", "biosphere")
    assert "Lognormal" in saved["uncertaintySummary"]
    request_json("flow/manage", {**flow, "operation": "comment", "comment": "Reviewed dust exchange", "previous": ""})
    with pytest.raises(HTTPError, match="400"):
        request_json("flow/manage", {**flow, "operation": "comment", "comment": "Stale edit", "previous": ""})
    request_json("database/manage", {"operation": "readonly", "name": "inventory", "readOnly": True})
    with browser_request(url, f"/api/activity?id={stone['id']}") as reply:
        locked = json.load(reply)
    entry = next(row for row in locked["flows"] if row["id"] == created["id"])
    assert locked["readOnly"] and not entry["editable"] and entry["uncertainty"] == saved["uncertainty"]
    assert entry["comment"] == "Reviewed dust exchange"
    assert request_json("uncertainty/preview", {"uncertainty": entry["uncertainty"], "pedigree": entry["pedigree"]}) == curve
    with pytest.raises(HTTPError, match="400") as readonly:
        request_json("flow/manage", {**flow, "operation": "uncertainty", "uncertainty": {"uncertainty type": 0}})
    assert "read-only" in json.load(readonly.value)["error"]
    request_json("database/manage", {"operation": "readonly", "name": "inventory", "readOnly": False})
    request_json("flow/manage", {**flow, "operation": "uncertainty", "uncertainty": {"uncertainty type": 0}})
    request_json("flow/manage", {**flow, "operation": "delete", "confirmed": True})

    request_json("database/manage", {"operation": "create", "name": "Allocation"})
    device = request_json("activity/manage", {"operation": "create", "database": "Allocation", "name": "Joint production", "type": "process"})
    [first] = device["products"]
    second = request_json("activity/manage", {"operation": "create", "database": "Allocation", "name": "Coproduct",
                                             "type": "product", "processor": device["id"]})
    request_json("activity/allocation", {"operation": "property", "activity": device["id"], "name": "Economic value",
                                         "unit": "CHF", "amounts": {first["id"]: 1, second["id"]: 3}})
    request_json("activity/allocation", {"operation": "basis", "activity": device["id"], "name": "Economic value"})
    with browser_request(url, f"/api/activity?id={device['id']}") as reply:
        process = json.load(reply)
    assert process["allocation"]["basis"] == "Economic value"
    assert {item["id"]: item["allocationFactor"] for item in process["products"]} == {first["id"]: 0.25, second["id"]: 0.75}
    assert {item["providerId"]: (item["allocationFactor"], item["providerProperties"]["Economic value"]["amount"])
            for item in process["flows"] if item["functional"]} == {first["id"]: (0.25, 1), second["id"]: (0.75, 3)}

    treatment = request_json("activity/manage", {"operation": "create", "database": "Allocation", "name": "Treatment", "type": "process"})
    waste = request_json("activity/manage", {"operation": "create", "database": "Allocation", "name": "Residue",
                                            "type": "waste", "processor": treatment["id"]})
    cases = [
        ("input-link", stone["id"], "technosphere", 2),
        ("output-link", stone["id"], "substitution", 2),
        ("input-link", waste["id"], "substitution", -2),
        ("output-link", waste["id"], "technosphere", -2),
    ]
    flows = {}
    for direction, provider, kind, amount in cases:
        link = request_json("flow/manage", {"activity": device["id"], "operation": "create", "type": direction,
                                            "provider": provider, "amount": 2})
        flows[link["id"]] = (provider, kind, amount)
    with browser_request(url, f"/api/activity?id={device['id']}") as reply:
        updated = json.load(reply)
    assert {item["id"]: (item["providerId"], item["type"], item["amount"])
            for item in updated["flows"] if item["id"] in flows} == flows

    copied = request_json("flow/manage", {"activity": first["id"], "operation": "copy-sdf"})
    allocated = list(csv.DictReader(StringIO(copied["text"]), delimiter="\t"))
    assert sorted((row["from reference product"], row["flow type"], float(row["amount"]))
                  for row in allocated if row["flow type"] != "production") == [
        ("Residue", "technosphere", -0.5), ("stone", "technosphere", 0.5),
    ]
    substitution = next(key for key, (_, kind, amount) in flows.items() if kind == "substitution" and amount < 0)
    copied = request_json("flow/manage", {"activity": device["id"], "operation": "copy-sdf", "flow": substitution})
    allocated = list(csv.DictReader(StringIO(copied["text"]), delimiter="\t"))
    assert sorted((row["to reference product"], row["flow type"], float(row["amount"])) for row in allocated) == sorted([
        (first["product"], "substitution", -0.5), (second["referenceProduct"], "substitution", -1.5),
    ])
    original_input = next(key for key, (provider, kind, _) in flows.items() if provider == stone["id"] and kind == "technosphere")
    request_json("flow/manage", {"activity": device["id"], "operation": "relink", "type": "output-link",
                                 "flow": original_input, "provider": waste["id"]})
    with browser_request(url, f"/api/activity?id={device['id']}") as reply:
        updated = json.load(reply)
    relinked = next(item for item in updated["flows"] if item["id"] == original_input)
    assert (relinked["providerId"], relinked["type"], relinked["amount"]) == (waste["id"], "technosphere", -2)

    selected = {"activity": device["id"], "flows": [substitution, original_input, substitution]}
    copied = request_json("flow/manage", {**selected, "operation": "copy-sdf"})
    rows = list(csv.DictReader(StringIO(copied["text"]), delimiter="\t"))
    assert sorted((row["flow type"], float(row["amount"])) for row in rows) == [
        ("substitution", -1.5), ("substitution", -0.5), ("technosphere", -1.5), ("technosphere", -0.5),
    ]

    protected = next(item["id"] for item in updated["flows"] if item["functional"])
    delete = {**selected, "operation": "delete", "confirmed": True}
    for extra in ({"confirmed": False}, {"flows": [substitution, "missing"]}, {"flows": [substitution, protected]}):
        with pytest.raises(HTTPError, match="400"):
            request_json("flow/manage", {**delete, **extra})
    request_json("database/manage", {"operation": "readonly", "name": "Allocation", "readOnly": True})
    assert request_json("flow/manage", {**selected, "operation": "copy-sdf"}) == copied
    with pytest.raises(HTTPError, match="400") as readonly:
        request_json("flow/manage", delete)
    assert "read-only" in json.load(readonly.value)["error"]
    request_json("database/manage", {"operation": "readonly", "name": "Allocation", "readOnly": False})
    request_json("flow/manage", delete)
    with browser_request(url, f"/api/activity?id={device['id']}") as reply:
        remaining = {item["id"] for item in json.load(reply)["flows"]}
    assert remaining == {item["id"] for item in updated["flows"]} - {substitution, original_input}


def test_graph_explorer_tracks_connections_and_project_context(browser_session):
    url, _ = browser_session
    with browser_request(url, "/api/project", {"name": "Alpine materials"}) as reply:
        state = json.load(reply)
    context = {"project": state["project"], "revision": state["revision"]}
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [stone] = json.load(reply)["activities"]

    def graph(operation, **values):
        with browser_request(url, "/api/graph", {**context, "operation": operation, **values}) as reply:
            return json.load(reply)

    initial = graph("open", activity=stone["id"])
    [center] = initial["nodes"]
    assert center["process_id"] == stone["id"] and not center["readOnly"]
    assert any(edge["kind"] == "stub" and edge["amount"] == 1 and edge["unit"] == "kilogram" for edge in initial["edges"])
    with browser_request(url, "/api/activity/manage", {**context, "operation": "create", "database": "inventory", "name": "Concrete", "type": "process"}) as reply:
        concrete = json.load(reply)
    with browser_request(url, "/api/flow/manage", {**context, "operation": "create", "activity": concrete["id"],
                         "provider": stone["id"], "type": "technosphere", "amount": 3}):
        pass
    graph("refresh", id=initial["id"])
    current = graph("all-links", id=initial["id"], enabled=False)
    [remaining] = [item for item in current["nodes"] if item["kind"] == "remainder"]
    assert remaining["hidden_count"] == 1 and remaining["bucket"] == "consumers"
    expanded = graph("expand-flow", id=initial["id"], host=stone["id"], flow=remaining["flow"])
    assert concrete["id"] in {item.get("process_id") for item in expanded["nodes"]}
    assert any(edge["source_id"] == f"p:{stone['id']}" and edge["target_id"] == f"p:{concrete['id']}" and edge["amount"] == 3
               for edge in expanded["edges"] if edge["kind"] == "flow")
    with browser_request(url, "/api/activity/manage", {**context, "operation": "create", "database": "inventory",
                         "name": "Independent cement", "type": "process"}) as reply:
        cement = json.load(reply)
    with browser_request(url, "/api/flow/manage", {**context, "operation": "create", "activity": concrete["id"],
                         "provider": cement["id"], "type": "technosphere", "amount": 2}):
        pass
    refreshed = graph("refresh", id=initial["id"], host=concrete["id"])
    assert cement["id"] in {item.get("process_id") for item in refreshed["nodes"]}
    assert any(edge.get("source_id") == f"p:{cement['id']}" and edge.get("target_id") == f"p:{concrete['id']}"
               and edge["amount"] == 2 for edge in refreshed["edges"])
    with pytest.raises(HTTPError, match="400"):
        graph("expand-listed", id=initial["id"], host=concrete["id"], side="invalid")
    all_connections = graph("all-links", id=initial["id"], enabled=True)
    assert not all_connections["directOnly"]
    removed = graph("remove", id=initial["id"], host=concrete["id"])
    assert {concrete["id"], cement["id"]}.isdisjoint(item.get("process_id") for item in removed["nodes"])
    graph("expand-flow", id=initial["id"], host=stone["id"], flow=remaining["flow"])
    reset = graph("reset", id=initial["id"])
    assert not reset["directOnly"]
    assert {item["process_id"] for item in reset["nodes"] if item["kind"] == "process"} == {stone["id"]}

    with browser_request(url, "/api/activities?database=biosphere") as reply:
        [dust] = json.load(reply)["activities"]
    dropped = graph("drop-providers", id=initial["id"], providers=[cement["id"], dust["id"], dust["id"]])
    assert dropped["created"] == 2 and not dropped["directOnly"]
    assert any(edge["source_id"] == f"p:{cement['id']}" and edge["target_id"] == f"p:{stone['id']}"
               and edge["amount"] == 1 for edge in dropped["edges"] if edge["kind"] == "flow")
    with pytest.raises(HTTPError, match="400"):
        graph("drop-providers", id=initial["id"], providers=[cement["id"], "0"])
    with browser_request(url, f"/api/activity?id={stone['id']}") as reply:
        flows = json.load(reply)["flows"]
    assert [(flow["direction"], flow["amount"]) for flow in flows if flow["providerId"] == cement["id"]] == [("input", 1)]
    assert sorted((flow["direction"], flow["amount"]) for flow in flows if flow["providerId"] == dust["id"]) == [
        ("output", 1), ("output", 1.5),
    ]
    with browser_request(url, "/api/database/manage", {**context, "operation": "readonly", "name": "inventory", "readOnly": True}):
        pass
    with pytest.raises(HTTPError, match="400"):
        graph("drop-providers", id=initial["id"], providers=[cement["id"]])
    with browser_request(url, "/api/project", {"name": "Archive"}):
        pass
    with pytest.raises(HTTPError, match="409"):
        graph("refresh", id=initial["id"])


def test_impact_category_hierarchy_and_factor_lifecycle(browser_session):
    url, _ = browser_session
    with browser_request(url, "/api/project", {"name": "Alpine materials"}) as reply:
        state = json.load(reply)
    context = {"project": state["project"], "revision": state["revision"]}

    def manage(operation, name, **values):
        with browser_request(url, "/api/impact-category/manage", {**context, "operation": operation, "name": name, **values}) as reply:
            return json.load(reply)

    def category(name):
        with browser_request(url, "/api/impact-category?" + urlencode({"name": json.dumps(name)})) as reply:
            return json.load(reply)

    source = ["Illustrative", "Air emissions"]
    with browser_request(url, "/api/impact-categories?q=air+illustrative") as reply:
        [result] = json.load(reply)["categories"]
    assert result["name"] == source
    renamed = ["Illustrative", "Particle emissions"]
    manage("rename", source, destination=renamed)
    with browser_request(url, "/api/calculation", {**context, "setup": "Quarry assessment"}) as reply:
        job = json.load(reply)
    for _ in range(150):
        with browser_request(url, f"/api/job?id={job['id']}") as reply:
            job = json.load(reply)
        if job["state"] != "running":
            break
        time.sleep(0.1)
    assert job["state"] == "complete", job["error"]
    assert "Particle emissions" in job["result"]["scores"][0]["category"]
    duplicate = renamed + ["Copy"]
    manage("duplicate", renamed, destination=duplicate)
    assert category(duplicate)["factors"][0]["amount"] == 2

    new_name = ["Local", "Minerals"]
    manage("create", new_name, unit="kg equivalent")
    manage("edit", new_name, description="Illustrative dust weighting")
    with pytest.raises(HTTPError, match="400"):
        manage("create", new_name, unit="kg equivalent")
    [original] = category(renamed)["factors"]
    manage("add-factor", new_name, flow=original["flow"], amount=3.5)
    result = category(new_name)
    [factor] = result["factors"]
    assert (result["unit"], result["description"], factor["amount"], factor["flowName"]) == (
        "kg equivalent", "Illustrative dust weighting", 3.5, "Mineral dust",
    )
    with pytest.raises(HTTPError, match="400"):
        manage("add-factor", new_name, flow=original["flow"], amount=6)
    expected = {"uncertainty type": 3, "loc": 4.0, "scale": 0.25}
    manage("edit-factor", new_name, flow=factor["flow"], region=factor["region"], row=factor["row"], amount=4, uncertainty=expected)
    [reopened] = category(new_name)["factors"]
    assert reopened["amount"] == 4
    assert all(reopened["uncertainty"][key] == value for key, value in expected.items())
    manage("delete-factor", new_name, flow=factor["flow"], region=factor["region"], row=factor["row"], confirmed=True)
    assert not category(new_name)["factors"]
    manage("delete", new_name, confirmed=True)
    with pytest.raises(HTTPError, match="400"):
        category(new_name)


def test_characterization_factor_batches_preserve_regional_rows_and_uncertainty(browser_session):
    url, _ = browser_session
    context = select_project(url)
    name = ["Illustrative", "Air emissions"]

    def post(path, **values):
        with browser_request(url, f"/api/{path}", {**context, **values}) as reply:
            return json.load(reply)

    def factors():
        with browser_request(url, "/api/impact-category?" + urlencode({"name": json.dumps(name)})) as reply:
            return json.load(reply)

    def manage(operation, **values):
        return post("impact-category/manage", operation=operation, name=name, **values)

    with browser_request(url, "/api/activities?database=biosphere") as reply:
        [dust] = json.load(reply)["activities"]
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [stone] = json.load(reply)["activities"]
    database = "Additional factor flows"
    post("database/manage", operation="create", name=database)
    vapor = post("activity/manage", operation="create", database=database, name="Vapor",
                 type="emission", unit="kilogram")
    water = post("activity/manage", operation="create", database=database, name="Water",
                 type="natural resource", unit="cubic meter")
    manage("add-factor", flow=vapor["id"], region="CH", amount=7)
    regional = next(row for row in factors()["factors"] if row["region"] == "CH")
    manage("edit-factor", flow=vapor["id"], region="CH", row=regional["row"], amount=7,
           uncertainty={"uncertainty type": 3, "loc": 7, "scale": 0.5})
    original = factors()
    assert manage("add-factors", version=original["version"],
                  flows=[dust["id"], vapor["id"], water["id"], "999999999", stone["id"]]) == {
        "added": 2, "duplicates": 1, "unavailable": 2, "orphansRemoved": 0, "count": 4,
    }
    added = factors()
    assert added["factors"][:2] == original["factors"]
    selected = []
    for row, flow in zip(added["factors"][2:], (vapor, water), strict=True):
        assert (row["flow"], row["amount"], row["region"], row["uncertainty"]) == (flow["id"], 0.0, None, {})
        selected.append(row["row"])

    with pytest.raises(HTTPError, match="400"):
        manage("delete-factors", version=original["version"], rows=selected, confirmed=True)
    with pytest.raises(HTTPError, match="400"):
        manage("delete-factors", version=added["version"], rows=selected)
    with pytest.raises(HTTPError, match="400"):
        manage("delete-factors", version=added["version"], rows=[*selected, 999], confirmed=True)
    assert factors() == added
    assert manage("delete-factors", version=added["version"], rows=[*selected, *selected], confirmed=True) == {
        "deleted": 2, "count": 2,
    }
    assert factors() == original


def test_characterization_factor_order_spans_pages_and_preserves_row_identity(browser_session):
    url, _ = browser_session
    context = select_project(url)
    name = ["Sortable factors"]

    def manage(operation, **values):
        with browser_request(url, "/api/impact-category/manage",
                             {**context, "operation": operation, "name": name, **values}) as reply:
            return json.load(reply)

    def factors(**query):
        with browser_request(url, "/api/impact-category?" + urlencode({**context, "name": json.dumps(name), **query})) as reply:
            return json.load(reply)

    manage("create", unit="kg eq")
    with browser_request(url, "/api/activities?database=biosphere") as reply:
        [dust] = json.load(reply)["activities"]
    amounts = [(index * 53) % 103 - 51 for index in range(103)]
    for index, amount in enumerate(amounts):
        manage("add-factor", flow=dust["id"], amount=amount, region=f"Region {index:03d}")

    first = factors(sort="amount", direction="asc")
    last = factors(sort="amount", direction="asc", offset=100)
    descending = factors(sort="amount", direction="desc")
    assert first["version"] == last["version"] == descending["version"]
    assert [row["amount"] for row in first["factors"] + last["factors"]] == sorted(amounts)
    assert [row["amount"] for row in descending["factors"]] == sorted(amounts, reverse=True)[:100]
    highest = descending["factors"][0]
    assert highest["region"] == f"Region {amounts.index(max(amounts)):03d}"
    assert highest["unit"] == "kilogram"
    assert factors(sort="region", direction="desc")["factors"][0]["row"] == 102
    matching = factors(filters=json.dumps({"name": "DUST", "region": "^region 10[0-2]$", "amount": "^-"}), offset=100)
    assert matching["count"] == 103 and matching["offset"] == 0
    assert matching["matchedCount"] == sum(amount < 0 for amount in amounts[100:])
    assert [row["row"] for row in matching["factors"]] == [index for index in range(100, 103) if amounts[index] < 0]
    assert matching["version"] == first["version"]
    assert factors(filters=json.dumps({"unit": "missing"}))["matchedCount"] == 0
    with pytest.raises(HTTPError, match="400"):
        factors(filters=json.dumps({"region": "["}))
    with pytest.raises(HTTPError, match="400"):
        factors(group="missing")
    with pytest.raises(HTTPError, match="409"):
        factors(revision=context["revision"] - 1)
    with pytest.raises(HTTPError, match="400"):
        factors(sort="invalid")
    with pytest.raises(HTTPError, match="400"):
        factors(sort="amount", direction="invalid")

    manage("edit-factor", row=highest["row"], version=descending["version"], flow=highest["flow"],
           region=highest["region"], amount=-100)
    assert factors(sort="amount")["factors"][0]["row"] == highest["row"]
    with pytest.raises(HTTPError, match="400"):
        manage("edit-factor", row=highest["row"], version=first["version"], flow=highest["flow"],
               region=highest["region"], amount=-10)
    assert factors(sort="amount")["factors"][0]["amount"] == -100

    with browser_request(url, "/api/database/manage", {
        **context, "operation": "create", "name": "Additional factor flows",
    }):
        pass
    with browser_request(url, "/api/activity/manage", {
        **context, "operation": "create", "database": "Additional factor flows", "type": "emission",
        "name": "Additional dust", "categories": ["air", "urban"], "unit": "gram",
    }) as reply:
        added = json.load(reply)
    manage("add-factor", flow=added["id"], amount=4)
    for order in ("asc", "desc"):
        categorized = factors(sort="categories", direction=order)["factors"][0]
        assert (categorized["flow"], categorized["categories"]) == (added["id"], "air › urban")
    assert factors(sort="name")["factors"][0]["flow"] == added["id"]
    assert factors(sort="unit")["factors"][0]["unit"] == "gram"
    assert factors(sort="database")["factors"][0]["database"] == "Additional factor flows"
    generic = factors(filters=json.dumps({"categories": "urban", "unit": "^gram$", "region": "^site generic$"}))
    assert generic["matchedCount"] == 1 and generic["factors"][0]["flow"] == added["id"]
    grouped = factors(group="name", sort="amount", direction="desc")
    assert grouped["matchedCount"] == 104 and grouped["factors"][0]["flow"] == added["id"]
    assert [row["amount"] for row in grouped["factors"][1:]] == sorted([
        -100 if index == highest["row"] else amount for index, amount in enumerate(amounts)
    ], reverse=True)[:99]
    assert factors(group="name", sort="amount", direction="desc", offset=100)["factors"][-1]["row"] == highest["row"]


def test_batch_factor_uncertainty_preserves_amounts_and_regions(browser_session):
    url, _ = browser_session
    context = select_project(url)
    name = ["Illustrative", "Air emissions"]

    def manage(operation, **values):
        with browser_request(url, "/api/impact-category/manage",
                             {**context, "operation": operation, "name": name, **values}) as reply:
            return json.load(reply)

    def category():
        with browser_request(url, "/api/impact-category?" + urlencode({"name": json.dumps(name)})) as reply:
            return json.load(reply)

    [generic] = category()["factors"]
    manage("add-factor", flow=generic["flow"], region="CH", amount=-7)
    manage("add-factor", flow=generic["flow"], region="DE", amount=12)
    original = category()
    distribution = {"uncertainty type": 3, "loc": -4, "scale": 0.5}
    for rows, uncertainty in (([0, 99], distribution), ([0, 1], {**distribution, "scale": -1})):
        with pytest.raises(HTTPError, match="400"):
            manage("set-factor-uncertainty", version=original["version"], rows=rows, uncertainty=uncertainty)
        assert category() == original

    assert manage("set-factor-uncertainty", version=original["version"], rows=[1, 0, 1], uncertainty=distribution) == {
        "updated": 2, "count": 3,
    }
    changed = category()
    assert changed["factors"][2] == original["factors"][2]
    for row, previous in zip(changed["factors"][:2], original["factors"][:2], strict=True):
        assert (row["row"], row["flow"], row["amount"], row["region"]) == (
            previous["row"], previous["flow"], previous["amount"], previous["region"],
        )
        assert all(row["uncertainty"][key] == value for key, value in distribution.items())
    with pytest.raises(HTTPError, match="400"):
        manage("set-factor-uncertainty", version=original["version"], rows=[1], uncertainty={"uncertainty type": 0})
    manage("set-factor-uncertainty", version=changed["version"], rows=[0, 1], uncertainty={"uncertainty type": 0})
    assert category() == original


def test_category_batch_deletion_validates_selection_and_keeps_setup_flags(browser_session):
    url, _ = browser_session
    context = select_project(url)
    setup_name = "Quarry assessment"
    paths = [["Batch categories"], ["Batch categories", "Child"], ["Unselected category"]]
    original = ["Illustrative", "Air emissions"]

    def post(path, **values):
        with browser_request(url, f"/api/{path}", {**context, **values}) as reply:
            return json.load(reply)

    def setup():
        with browser_request(url, "/api/calculation/setup?" + urlencode({"name": setup_name})) as reply:
            return json.load(reply)

    for name in paths:
        post("impact-category/manage", operation="create", name=name, unit="kg eq")
    post("calculation/setup", name=setup_name, operation="add-many", kind="ia", selection=[*paths, paths[0]])
    post("calculation/setup", name=setup_name, operation="enable", kind="ia", row=3, active=False)
    before = setup()
    for names, confirmed in ((paths[:2], False), ([paths[0], ["Missing category"]], True)):
        with pytest.raises(HTTPError, match="400"):
            post("impact-category/manage", operation="delete-many", names=names, confirmed=confirmed)
        assert setup() == before
        with browser_request(url, "/api/impact-categories?q=Batch+categories") as reply:
            assert [item["name"] for item in json.load(reply)["categories"]] == paths[:2]

    assert post("impact-category/manage", operation="delete-many", names=[paths[0], paths[1], paths[0]], confirmed=True) == {
        "deleted": 2,
    }
    remaining = setup()
    assert [(row["name"], row["active"]) for row in remaining["categories"]] == [(original, True), (paths[2], False)]
    assert remaining["demands"] == before["demands"]
    with browser_request(url, "/api/impact-categories?q=Batch+categories") as reply:
        assert not json.load(reply)["categories"]


def test_impact_category_files_round_trip_supported_formats(browser_session):
    from openpyxl import Workbook

    url, _ = browser_session
    with browser_request(url, "/api/project", {"name": "Alpine materials"}) as reply:
        state = json.load(reply)
    context = {"project": state["project"], "revision": state["revision"]}
    source = ["Illustrative", "Air emissions"]

    def upload(content, filename):
        query = urlencode({**context, "filename": filename})
        with browser_request(url, f"/api/impact-files/upload?{query}", upload=content) as reply:
            return json.load(reply)["id"]

    def import_file(identifier, kind, prefix):
        payload = {**context, "id": identifier, "format": kind, "biosphere": "biosphere", "conflict": "rename_prefix", "prefix": prefix}
        with browser_request(url, "/api/impact-files/review", payload) as reply:
            review = json.load(reply)
        assert review["linked"] == 1 and review["unlinked"] == 0
        with browser_request(url, "/api/impact-files/commit", payload) as reply:
            [name] = json.load(reply)["names"]
        with browser_request(url, "/api/impact-category?" + urlencode({"name": json.dumps(name)})) as reply:
            return json.load(reply)

    for kind in ("ab-xlsx", "ab-csv", "bw2io-xlsx", "bw2io-csv"):
        query = urlencode({**context, "format": kind, "names": json.dumps([source])})
        with browser_request(url, f"/api/impact-files/download?{query}") as reply:
            filename = reply.headers["Content-Disposition"].split('"')[1]
            identifier = upload(reply.read(), filename)
        result = import_file(identifier, kind, kind)
        assert result["name"] == [kind, *source]
        assert result["unit"] == "kg eq" and result["factors"][0]["amount"] == 2
        with browser_request(url, f"/api/impact-files/download?format={kind}") as reply:
            assert reply.read(2) == b"PK"

    workbook = Workbook()
    cfs = workbook.active
    cfs.title = "CFs"
    cfs.append(["Method", "Category", "Indicator", "Flow", "Compartment", "Subcompartment", "Amount", "Count"])
    cfs.append(["Vendor", "Particles", "Total", "Mineral dust", None, None, 7.5, 1])
    indicators = workbook.create_sheet("Indicators")
    indicators.append(["Method", "Category", "Indicator", "Unit"])
    indicators.append(["Vendor", "Particles", "Total", "kg equivalent"])
    output = BytesIO()
    workbook.save(output)
    result = import_file(upload(output.getvalue(), "implementation.xlsx"), "ecoinvent-xlsx", "vendor")
    assert (result["unit"], result["factors"][0]["amount"]) == ("kg equivalent", 7.5)


def test_bw2io_import_reviews_per_file_metadata_and_identifies_unmatched_factors(browser_session):
    url, _ = browser_session
    context = select_project(url)
    identifier = None
    for filename, content in (
        ("with-sidecar.csv", 'name,categories,amount\nMineral dust,,2\n"Absent, dust",air::urban,1.25\n'),
        ("without-sidecar.csv", 'name,categories,amount\nMineral dust,,7\n"Absent, dust",air::urban,-3.5\n'),
        ("metadata.csv", "filename,method,unit,description\nwith-sidecar.csv,Illustrative::Air emissions,kg eq,Original description\n"),
    ):
        query = urlencode({**context, "filename": filename, **({"id": identifier} if identifier else {})})
        with browser_request(url, f"/api/impact-files/upload?{query}", upload=content.encode()) as reply:
            identifier = json.load(reply)["id"]
    payload = {**context, "id": identifier, "format": "bw2io-csv", "biosphere": "biosphere", "conflict": "skip"}
    with browser_request(url, "/api/impact-files/metadata", payload) as reply:
        assert json.load(reply)["files"] == [
            {"filename": "with-sidecar.csv", "method": "Illustrative::Air emissions", "unit": "kg eq", "description": "Original description"},
            {"filename": "without-sidecar.csv", "method": "without-sidecar", "unit": "", "description": ""},
        ]
    metadata = {
        "with-sidecar.csv": {"method": "Reviewed::First", "unit": "kg first eq", "description": ""},
        "without-sidecar.csv": {"method": "Reviewed::Second", "unit": "kg second eq", "description": "Supplied during import"},
    }
    for bad_values, expected in (
        ({"with-sidecar.csv": {"method": ""}}, "with-sidecar.csv"),
        ({"with-sidecar.csv": metadata["without-sidecar.csv"], "without-sidecar.csv": metadata["without-sidecar.csv"]}, "unique"),
        ({"missing.csv": {"unit": "kg"}}, "uploaded"),
    ):
        with pytest.raises(HTTPError, match="400") as failure:
            browser_request(url, "/api/impact-files/review", {**payload, "fileMetadata": bad_values})
        assert expected in json.load(failure.value)["error"]

    payload["fileMetadata"] = metadata
    with browser_request(url, "/api/impact-files/review", payload) as reply:
        review = json.load(reply)
    assert review["names"] == [["Reviewed", "First"], ["Reviewed", "Second"]]
    assert review["linked"] == review["unlinked"] == 2 and not review["conflicts"]
    assert review["unmatched"] == [
        {"method": ["Reviewed", "First"], "name": "Absent, dust", "categories": ["air", "urban"], "amount": 1.25},
        {"method": ["Reviewed", "Second"], "name": "Absent, dust", "categories": ["air", "urban"], "amount": -3.5},
    ]
    with pytest.raises(HTTPError, match="400") as unmatched:
        browser_request(url, "/api/impact-files/commit", payload)
    assert "unmatched" in json.load(unmatched.value)["error"]
    with browser_request(url, "/api/impact-categories") as reply:
        assert {tuple(item["name"]) for item in json.load(reply)["categories"]} == {("Illustrative", "Air emissions")}

    with browser_request(url, "/api/impact-files/commit", {**payload, "dropUnlinked": True}) as reply:
        assert json.load(reply)["names"] == review["names"]
    for index, name in enumerate(review["names"]):
        with browser_request(url, "/api/impact-category?" + urlencode({"name": json.dumps(name)})) as reply:
            category = json.load(reply)
        expected = list(metadata.values())[index]
        assert (category["unit"], category["description"]) == (expected["unit"], expected["description"])
        [factor] = category["factors"]
        assert (factor["flowName"], factor["database"], factor["amount"]) == ("Mineral dust", "biosphere", (2, 7)[index])


def test_impact_import_renames_individual_conflicts_and_checks_reviewed_destinations(browser_session):
    from openpyxl import Workbook

    url, _ = browser_session
    context = select_project(url)
    first = ["Illustrative", "Air emissions"]
    second = ["Illustrative", "Second"]
    manual = ["Manual", "First"]

    def create(name):
        with browser_request(url, "/api/impact-category/manage", {**context, "operation": "create", "name": name, "unit": "kg original eq"}):
            pass

    create(second)
    workbook = Workbook()
    cfs = workbook.active
    cfs.title = "CFs"
    cfs.append(["method", "flow", "amount"])
    cfs.append(["::".join(first), "Mineral dust", 3])
    cfs.append(["::".join(second), "Mineral dust", 8])
    metadata = workbook.create_sheet("Impact categories")
    metadata.append(["method", "unit", "description"])
    metadata.append(["::".join(first), "kg first eq", "First imported method"])
    metadata.append(["::".join(second), "kg second eq", "Second imported method"])
    contents = BytesIO()
    workbook.save(contents)
    query = urlencode({**context, "filename": "conflicting-categories.xlsx"})

    def upload():
        with browser_request(url, f"/api/impact-files/upload?{query}", upload=contents.getvalue()) as reply:
            return json.load(reply)["id"]

    payload = {**context, "id": upload(), "format": "ab-xlsx", "biosphere": "biosphere",
               "renames": [{"source": first, "destination": "::".join(manual)}]}

    def review(**values):
        with browser_request(url, "/api/impact-files/review", {**payload, **values}) as reply:
            return json.load(reply)

    prefixed = ["Imported", *second]
    report = review(conflict="rename_prefix", prefix="Imported")
    assert report["names"] == [manual, prefixed]
    assert report["conflicts"] == [first, second] and not report["replacements"]
    assert review(conflict="skip")["names"] == [manual]
    overwritten = review(conflict="overwrite")
    assert overwritten["names"] == [manual, second]
    assert overwritten["replacements"] == [second]

    with pytest.raises(HTTPError, match="400") as duplicate:
        review(conflict="skip", renames=[*payload["renames"], {"source": second, "destination": "::".join(manual)}])
    assert "unique" in json.load(duplicate.value)["error"]
    with pytest.raises(HTTPError, match="400") as unknown:
        review(conflict="skip", renames=[{"source": ["Missing category"], "destination": "Manual::Unknown"}])
    assert "conflict" in json.load(unknown.value)["error"]

    create(manual)
    with pytest.raises(HTTPError, match="400") as stale:
        browser_request(url, "/api/impact-files/commit", {
            **payload, "conflict": "overwrite", "confirmed": True, "reviewedNames": overwritten["names"],
            "reviewedReplacements": overwritten["replacements"],
        })
    assert "review" in json.load(stale.value)["error"].lower()

    renamed = ["Manual", "Fresh"]
    payload["renames"][0]["destination"] = "::".join(renamed)
    report = review(conflict="rename_prefix", prefix="Imported")
    with browser_request(url, "/api/impact-files/commit", {
        **payload, "conflict": "rename_prefix", "prefix": "Imported",
        "reviewedNames": report["names"], "reviewedReplacements": report["replacements"],
    }) as reply:
        assert json.load(reply)["names"] == [renamed, prefixed]

    def check_category(name, unit, amount):
        with browser_request(url, "/api/impact-category?" + urlencode({"name": json.dumps(name)})) as reply:
            category = json.load(reply)
        assert category["unit"] == unit
        assert [factor["amount"] for factor in category["factors"]] == ([] if amount is None else [amount])

    for name, unit, amount in (
        (first, "kg eq", 2), (second, "kg original eq", None), (manual, "kg original eq", None),
        (renamed, "kg first eq", 3), (prefixed, "kg second eq", 8),
    ):
        check_category(name, unit, amount)

    final = ["Manual", "Only renamed"]
    payload.update(id=upload(), conflict="overwrite", renames=[{"source": first, "destination": "::".join(final)}])
    report = review()
    assert report["names"] == [final, second]
    assert report["replacements"] == [second]
    commit = {**payload, "reviewedNames": report["names"], "reviewedReplacements": report["replacements"]}
    with pytest.raises(HTTPError, match="400") as unconfirmed:
        browser_request(url, "/api/impact-files/commit", commit)
    assert "Confirm replacement" in json.load(unconfirmed.value)["error"]
    with browser_request(url, "/api/impact-files/commit", {**commit, "confirmed": True}) as reply:
        assert json.load(reply)["names"] == [final, second]
    check_category(first, "kg eq", 2)
    check_category(final, "kg first eq", 3)
    check_category(second, "kg second eq", 8)


def test_parameters_update_exchange_formulas_and_export(browser_session):
    from openpyxl import load_workbook

    url, _ = browser_session
    with browser_request(url, "/api/project", {"name": "Alpine materials"}) as reply:
        state = json.load(reply)
    context = {"project": state["project"], "revision": state["revision"]}
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [stone] = json.load(reply)["activities"]

    def manage(operation, **values):
        with browser_request(url, "/api/parameters", {**context, "operation": operation, **values}) as reply:
            return json.load(reply)

    def emission():
        with browser_request(url, f"/api/activity?id={stone['id']}") as reply:
            return next(row for row in json.load(reply)["flows"] if row["providerCode"] == "dust")

    manage("create", scope="project", name="global_factor", amount=3)
    manage("create", scope="database", database="inventory", name="regional_factor", amount=0, formula="global_factor * 2")
    listing = manage("create", scope="activity", activity=stone["id"], group="Foreground", name="local_factor", amount=0,
                     formula="regional_factor + 1", comment="For the quarry process")
    assert {p["name"]: p["amount"] for p in listing["parameters"]} == {"global_factor": 3, "regional_factor": 6, "local_factor": 7}
    other_db = {**context, "operation": "create", "name": "Unrelated parameters"}
    with browser_request(url, "/api/database/manage", other_db):
        pass
    manage("create", scope="database", database="Unrelated parameters", name="other_factor", amount=2)
    listing_query = {**context, "activity": stone["id"]}
    with browser_request(url, "/api/parameters?" + urlencode(listing_query)) as reply:
        scoped = json.load(reply)
    with pytest.raises(HTTPError, match="409"):
        browser_request(url, "/api/parameters?" + urlencode({**listing_query, "revision": context["revision"] - 1}))
    assert scoped["group"] == "Foreground"
    assert scoped["canAddActivity"]
    assert {param["name"] for param in scoped["parameters"]} == {"global_factor", "regional_factor", "local_factor"}
    local_parameter = next(param for param in scoped["parameters"] if param["scope"] == "activity")
    assert local_parameter["comment"] == "For the quarry process"

    def suggestions(**options):
        with browser_request(url, "/api/parameters/suggestions?" + urlencode({**context, **options})) as reply:
            return {p["name"]: (p["scope"], p["amount"]) for p in json.load(reply)["parameters"]}

    project_scope = {"global_factor": ("project", 3)}
    database_scope = {**project_scope, "regional_factor": ("database", 6)}
    activity_scope = {**database_scope, "local_factor": ("activity", 7)}
    assert suggestions(scope="project") == project_scope
    assert suggestions(scope="database", database="inventory") == database_scope
    assert suggestions(scope="activity", activity=stone["id"]) == activity_scope
    for parameter in scoped["parameters"]:
        assert suggestions(scope=parameter["scope"], id=parameter["id"]) == {
            "project": project_scope, "database": database_scope, "activity": activity_scope,
        }[parameter["scope"]]
    with pytest.raises(HTTPError, match="409"):
        suggestions(scope="project", revision=context["revision"] - 1)

    amended = manage("edit", scope="activity", id=local_parameter["id"], comment="Updated quarry note")
    assert next(param["comment"] for param in amended["parameters"] if param["name"] == "local_factor") == "Updated quarry note"
    flow = {"activity": stone["id"], "flow": emission()["id"]}
    with pytest.raises(HTTPError, match="400"):
        manage("flow-formula", **flow, formula="undefined_parameter * 2")
    assert not emission()["formula"]
    manage("flow-formula", **flow, formula="local_factor * 2")
    assert emission()["amount"] == 14 and emission()["formulaIndexed"]

    def indexed_flows():
        with browser_request(url, "/api/parameters?flows=true") as reply:
            return json.load(reply)["flows"]

    [indexed] = indexed_flows()
    assert (indexed["processId"], indexed["id"], indexed["product"], indexed["unit"]) == (
        stone["id"], flow["flow"], "Mineral dust", "kilogram",
    )
    assert (indexed["formula"], indexed["amount"], indexed["uncertainty"]) == ("local_factor * 2", 14, True)
    assert "Normal" in indexed["uncertaintySummary"] and "0.125" in indexed["uncertaintySummary"]
    assert indexed["readOnly"] is False
    with pytest.raises(HTTPError, match="400") as stale:
        manage("flow-formula", **flow, formula="local_factor * 3", previous="")
    assert "formula changed in another view" in json.load(stale.value)["error"]
    assert emission()["formula"] == "local_factor * 2" and emission()["amount"] == 14
    for locked in (True, False):
        with browser_request(url, "/api/database/manage", {**context, "operation": "readonly",
                             "name": "inventory", "readOnly": locked}):
            pass
        assert indexed_flows()[0]["readOnly"] is locked
    for item in listing["parameters"]:
        with pytest.raises(HTTPError, match="400") as error:
            manage("delete", scope=item["scope"], id=item["id"], confirmed=True)
        assert "still used in a formula" in json.load(error.value)["error"]
    assert emission()["amount"] == 14 and emission()["formulaIndexed"]
    project_parameter = next(p for p in listing["parameters"] if p["scope"] == "project")
    manage("edit", scope="project", id=project_parameter["id"], name="master_factor", amount=4)
    assert emission()["amount"] == 18
    assessment = {**context, "setup": "Quarry assessment"}
    calculated = complete_job(url, "/api/calculation", assessment)["result"]["scores"][0]
    assert (calculated["score"], calculated["unit"]) == (72, "kg eq")
    managed = manage("flow-formula", **flow, formula="", keepAmount=False)
    assert emission()["amount"] == 1.5 and not emission()["formula"]
    assert indexed_flows() == []
    restored = complete_job(url, "/api/calculation", assessment)["result"]["scores"][0]
    assert (restored["score"], restored["unit"]) == (6, "kg eq")
    assert {p["group"] for p in managed["parameters"]} == {"project", "inventory", "Foreground", "Unrelated parameters"}
    with browser_request(url, "/api/parameters/export?" + urlencode(context)) as reply:
        workbook = load_workbook(BytesIO(reply.read()), read_only=True)
        rows = list(workbook.active.values)
    assert rows[0] == ("Name", "Group", "default")
    assert ("master_factor", "project", 4) in rows

    create_consumer = {**context, "operation": "create", "name": "Ceramics", "database": "inventory", "type": "process",
                       "unit": "kilogram"}
    with browser_request(url, "/api/activity/manage", create_consumer) as reply:
        ceramic = json.load(reply)["id"]
    manage("create-group", group="Ceramic inputs", activity=ceramic)
    manage("dependencies", group="Ceramic inputs", dependencies=["Foreground"])
    linked = manage("create", scope="activity", activity=ceramic, name="ceramic_factor", amount=0, formula="local_factor + 1")
    ceramic_parameter = next(item for item in linked["parameters"] if item["name"] == "ceramic_factor")
    assert ceramic_parameter["amount"] == 10
    assert suggestions(scope="activity", id=ceramic_parameter["id"])["local_factor"] == ("activity", 9)
    shadowed = manage("create", scope="activity", activity=ceramic, name="regional_factor", amount=20)
    local_override = next(item for item in shadowed["parameters"]
                          if item["name"] == "regional_factor" and item["scope"] == "activity")
    assert suggestions(scope="activity", activity=ceramic)["regional_factor"] == ("activity", 20)
    assert suggestions(scope="activity", activity=stone["id"])["regional_factor"] == ("database", 8)
    manage("delete", scope="activity", id=local_override["id"], confirmed=True)
    with pytest.raises(HTTPError, match="400") as error:
        manage("delete-group", group="Foreground", confirmed=True)
    assert "still used in a formula in another group" in json.load(error.value)["error"]
    manage("delete", scope="activity", id=ceramic_parameter["id"], confirmed=True)
    remaining = manage("delete", scope="activity", id=local_parameter["id"], confirmed=True)
    assert all(item["name"] != "local_factor" for item in remaining["parameters"])
    assert remaining["groups"] == [{"name": "Ceramic inputs", "dependencies": []}]


def test_locked_parameter_uncertainty_preserves_the_signed_distribution(browser_session):
    url, _ = browser_session
    with browser_request(url, "/api/project", {"name": "Alpine materials"}) as reply:
        state = json.load(reply)
    context = {key: state[key] for key in ("project", "revision")}

    def post(path, **values):
        with browser_request(url, f"/api/{path}", {**context, **values}) as reply:
            return json.load(reply)

    with browser_request(url, "/api/activities?database=inventory") as reply:
        [stone] = json.load(reply)["activities"]
    created = post("parameters", operation="create", scope="database", database="inventory", name="signed_factor", amount=-2)
    [parameter] = created["parameters"]
    saved = {"uncertainty type": 2, "loc": 0.6931471805599453, "scale": 0.125, "negative": True}
    post("parameters", operation="edit", scope="database", id=parameter["id"], uncertainty=saved)
    post("database/manage", operation="readonly", name="inventory", readOnly=True)
    with browser_request(url, "/api/parameters?" + urlencode({"activity": stone["id"]})) as reply:
        [locked] = json.load(reply)["parameters"]
    assert locked["readOnly"] and locked["uncertainty"] == saved
    assert "Lognormal" in locked["uncertaintySummary"] and "Negative: True" in locked["uncertaintySummary"]
    curve = post("uncertainty/preview", uncertainty=locked["uncertainty"])
    assert len(curve["points"]) > 20 and all(x < 0 for x, _ in curve["points"])
    with pytest.raises(HTTPError, match="400") as rejected:
        post("parameters", operation="edit", scope="database", id=parameter["id"], uncertainty={**saved, "negative": False})
    assert "read-only" in json.load(rejected.value)["error"]
    with browser_request(url, "/api/parameters") as reply:
        [reopened] = json.load(reply)["parameters"]
    assert reopened["uncertainty"] == saved


def test_batch_parameter_deletion_is_atomic_and_respects_dependencies(browser_session):
    url, _ = browser_session
    with browser_request(url, "/api/project", {"name": "Alpine materials"}) as reply:
        state = json.load(reply)
    context = {key: state[key] for key in ("project", "revision")}

    def post(path, **values):
        with browser_request(url, f"/api/{path}", {**context, **values}) as reply:
            return json.load(reply)

    with browser_request(url, "/api/activities?database=inventory") as reply:
        [stone] = json.load(reply)["activities"]
    post("parameters", operation="create", scope="project", name="base_factor", amount=2)
    post("parameters", operation="create", scope="project", name="unrelated_factor", amount=7)
    post("parameters", operation="create", scope="database", database="inventory",
         name="regional_factor", amount=0, formula="base_factor * 2")
    listing = post("parameters", operation="create", scope="activity", activity=stone["id"], group="Foreground",
                   name="local_factor", amount=0, formula="regional_factor + 1")
    items = {item["name"]: {key: item[key] for key in ("id", "scope", "name")} for item in listing["parameters"]}
    unrelated, base, region, local = (items[name] for name in ("unrelated_factor", "base_factor", "regional_factor", "local_factor"))

    def current():
        with browser_request(url, "/api/parameters") as reply:
            return json.load(reply)

    cases = [([unrelated, base], True, "still used in a formula"),
             ([unrelated, {**local, "name": "former_name"}], True, "renamed"),
             ([unrelated, local], False, "Confirm deletion")]
    for selected, confirmed, message in cases:
        with pytest.raises(HTTPError, match="400") as rejected:
            post("parameters", operation="delete-many", confirmed=confirmed, selected=selected)
        assert message in json.load(rejected.value)["error"]
        assert current() == listing
    post("database/manage", operation="readonly", name="inventory", readOnly=True)
    with pytest.raises(HTTPError, match="400") as locked:
        post("parameters", operation="delete-many", confirmed=True, selected=[unrelated, region])
    assert "read-only" in json.load(locked.value)["error"]
    assert {item["name"] for item in current()["parameters"]} == set(items)
    post("database/manage", operation="readonly", name="inventory", readOnly=False)

    deleted = post("parameters", operation="delete-many", confirmed=True, selected=[base, region, local, base])
    assert [item["name"] for item in deleted["parameters"]] == [unrelated["name"]]
    assert deleted["groups"] == []


def test_calculation_setup_edit_preserves_composite_reference_flows(browser_session):
    url, _ = browser_session
    with browser_request(url, "/api/project", {"name": "Alpine materials"}) as reply:
        state = json.load(reply)
    context = {"project": state["project"], "revision": state["revision"]}
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [stone] = json.load(reply)["activities"]
    with browser_request(url, "/api/activity/manage", {**context, "operation": "create", "type": "process", "name": "Stone quarry", "database": "inventory"}) as reply:
        other = json.load(reply)

    def edit(operation, state=None, **values):
        base = {"name": state["name"], "version": state["version"]} if state is not None else {}
        with browser_request(url, "/api/calculation/setup", {**context, **base, "operation": operation, **values}) as reply:
            return json.load(reply)

    setup = edit("create", name="Composite", entries=[{"id": stone["id"], "amount": 2}, {"id": other["id"], "amount": 4}])
    assert [item["id"] for item in setup["demands"][0]["entries"]] == [stone["id"], other["id"]]
    assert [item["process"] for item in setup["demands"][0]["entries"]] == ["Stone quarry", "Stone quarry"]
    old = setup
    setup = edit("add", setup, kind="ia", category=["Illustrative", "Air emissions"])
    assert setup["categories"][0]["factorCount"] == 1
    with pytest.raises(HTTPError, match="409"):
        edit("enable", old, kind="inv", row=0, active=False)
    setup = edit("add", setup, kind="inv", entries=[{"id": stone["id"], "amount": 999}])
    setup = edit("move", setup, kind="inv", row=1, destinationRow=0)
    setup = edit("enable", setup, kind="inv", row=0, active=False)
    assert [(row["active"], [entry["amount"] for entry in row["entries"]]) for row in setup["demands"]] == [
        (False, [999]), (True, [2, 4]),
    ]
    duplicate = edit("duplicate", setup, destination="Copy of Composite")
    setup = edit("rename", setup, destination="Joint demand")
    edit("delete", duplicate, confirmed=True)
    with browser_request(url, "/api/calculation", {**context, "setup": setup["name"]}) as reply:
        job = json.load(reply)
    for _ in range(150):
        with browser_request(url, f"/api/job?id={job['id']}") as reply:
            job = json.load(reply)
        if job["state"] != "running":
            break
        time.sleep(0.1)
    assert job["state"] == "complete", job["error"]
    [score] = job["result"]["scores"]
    assert score["score"] == pytest.approx(6)


def test_calculation_setup_batch_deletion_reviews_current_selection_and_keeps_other_setups(browser_session):
    url, _ = browser_session
    context = select_project(url)

    def edit(operation, **values):
        with browser_request(url, "/api/calculation/setup", {**context, "operation": operation, **values}) as reply:
            return json.load(reply)

    def list_setups():
        with browser_request(url, "/api/project") as reply:
            return json.load(reply)["setupCounts"]

    name = "Quarry assessment"
    state = list_setups()
    assert state[name] == {"referenceFlows": 1, "impactCategories": 1}
    assert state["Empty setup"] == {"referenceFlows": 0, "impactCategories": 0}
    first = edit("duplicate", name=name, destination="First assessment")
    second = edit("duplicate", name=name, destination="Second assessment")
    targets = [first["name"], second["name"]]
    with pytest.raises(HTTPError, match="409"):
        edit("delete-many-review", names=[first["name"], "Missing setup"])
    review = edit("delete-many-review", names=[*targets, first["name"]])
    assert review["names"] == targets
    with pytest.raises(HTTPError, match="400"):
        edit("delete-many", names=targets, reviewed=review["version"])
    edit("enable", name=second["name"], version=second["version"], kind="inv", row=0, active=False)
    assert list_setups()[second["name"]] == state[name]
    with pytest.raises(HTTPError, match="409") as error:
        edit("delete-many", names=targets, reviewed=review["version"], confirmed=True)
    assert json.load(error.value)["code"] == "setup-changed"
    assert set(targets) <= list_setups().keys()
    review = edit("delete-many-review", names=targets)
    assert edit("delete-many", names=targets, reviewed=review["version"], confirmed=True) == {"deleted": 2, "names": targets}
    assert list_setups() == state
    with browser_request(url, "/api/project", {"name": "Archive"}) as reply:
        assert json.load(reply)["project"] == "Archive"
    with browser_request(url, "/api/project", {"name": "Alpine materials"}) as reply:
        assert json.load(reply)["setupCounts"] == state


def test_calculation_setup_drops_add_separate_rows_and_validate_the_whole_selection(browser_session):
    url, _ = browser_session
    context = select_project(url)

    def post(path, **values):
        with browser_request(url, f"/api/{path}", {**context, **values}) as reply:
            return json.load(reply)

    with browser_request(url, "/api/activities?database=inventory") as reply:
        [stone] = json.load(reply)["activities"]
    with browser_request(url, "/api/activities?database=biosphere") as reply:
        [dust] = json.load(reply)["activities"]
    post("database/manage", operation="create", name="Treatment inventory")
    process = post("activity/manage", operation="create", database="Treatment inventory", name="Treatment", type="process")
    waste = post("activity/manage", operation="create", database="Treatment inventory", name="Residue", type="waste",
                 processor=process["id"])
    air = ["Illustrative", "Air emissions"]
    other = ["Illustrative", "Second method"]
    post("impact-category/manage", operation="create", name=other, unit="kg eq")
    name = "Empty setup"
    setup_path = "calculation/setup"
    query = f"/api/{setup_path}?{urlencode({'name': name})}"
    with browser_request(url, query) as reply:
        empty = json.load(reply)

    def drop(setup, kind, selection):
        return post(setup_path, operation="add-many", name=name, version=setup["version"], kind=kind, selection=selection)

    with pytest.raises(HTTPError, match="400"):
        drop(empty, "inv", [stone["id"], dust["id"]])
    with pytest.raises(HTTPError, match="400"):
        drop(empty, "ia", [air, ["Missing method"]])
    with browser_request(url, query) as reply:
        assert json.load(reply) == empty

    setup = drop(empty, "inv", [stone["id"], waste["id"]])
    with pytest.raises(HTTPError, match="409"):
        drop(empty, "ia", [other])
    setup = drop(setup, "ia", [other, air])
    with browser_request(url, query) as reply:
        assert json.load(reply) == setup
    assert all(row["active"] and len(row["entries"]) == 1 for row in setup["demands"])
    assert [(entry["id"], entry["amount"]) for row in setup["demands"] for entry in row["entries"]] == [
        (stone["id"], 1), (waste["id"], -1),
    ]
    assert [(row["name"], row["active"]) for row in setup["categories"]] == [(other, True), (air, True)]


def test_calculation_setup_creates_separate_demands_from_dropped_products(browser_session):
    url, _ = browser_session
    context = select_project(url)

    def post(path, **values):
        with browser_request(url, f"/api/{path}", {**context, **values}) as reply:
            return json.load(reply)

    with browser_request(url, "/api/activities?database=inventory") as reply:
        [stone] = json.load(reply)["activities"]
    with browser_request(url, "/api/activities?database=biosphere") as reply:
        [dust] = json.load(reply)["activities"]
    database = "Dropped products"
    post("database/manage", operation="create", name=database)
    process = post("activity/manage", operation="create", database=database, name="Second process", type="process",
                   unit="megajoule", **{"reference product": "stone"})
    [product] = process["products"]
    waste = post("activity/manage", operation="create", database=database, processor=process["id"],
                 name="Residue", type="waste")
    with browser_request(url, "/api/activities?kind=setup-products") as reply:
        assert {item["id"] for item in json.load(reply)["activities"]} == {stone["id"], product["id"]}
    name = "Dropped setup"
    path = "calculation/setup"
    for invalid in ([], [stone["id"], dust["id"]], [stone["id"], waste["id"]]):
        with pytest.raises(HTTPError, match="400"):
            post(path, name=name, operation="create", droppedProducts=invalid)
    with pytest.raises(HTTPError, match="400"):
        post(path, name=name, operation="create", droppedProducts=[stone["id"]], entries=[{"id": stone["id"], "amount": 1}])
    with pytest.raises(HTTPError, match="409"):
        post(path, name=name, operation="create", droppedProducts=[stone["id"]], revision=context["revision"] + 1)
    with browser_request(url, "/api/project") as reply:
        assert name not in json.load(reply)["setups"]

    setup = post(path, name=name, operation="create", droppedProducts=[product["id"], stone["id"], product["id"]])
    assert [(row["active"], [(entry["id"], entry["unit"], entry["amount"]) for entry in row["entries"]])
            for row in setup["demands"]] == [
        (True, [(product["id"], "megajoule", 1)]),
        (True, [(stone["id"], "kilogram", 1)]),
    ]
    assert setup["categories"] == []
    with pytest.raises(HTTPError, match="400"):
        post(path, name=name, operation="create", droppedProducts=[stone["id"]])
    with browser_request(url, f"/api/{path}?{urlencode({'name': name})}") as reply:
        assert json.load(reply) == setup


def test_inventory_selection_creates_reference_flows_with_signed_production_amounts(browser_session):
    url, _ = browser_session
    context = select_project(url)

    def post(path, **values):
        with browser_request(url, f"/api/{path}", {**context, **values}) as reply:
            return json.load(reply)

    with browser_request(url, "/api/activities?database=inventory") as reply:
        [stone] = json.load(reply)["activities"]
    with browser_request(url, f"/api/activity?id={stone['id']}") as reply:
        production = next(flow for flow in json.load(reply)["flows"] if flow["type"] == "production")
    post("flow", activity=stone["id"], flow=production["id"], amount=2.5)
    post("database/manage", operation="create", name="Waste inventory")
    treatment = post("activity/manage", operation="create", database="Waste inventory", type="process", name="Waste treatment")
    waste = post("activity/manage", operation="create", database="Waste inventory", type="waste",
                 processor=treatment["id"], name="Waste stream", unit="kilogram")
    with browser_request(url, f"/api/activity?id={treatment['id']}") as reply:
        outlet = next(flow for flow in json.load(reply)["flows"] if flow["providerId"] == waste["id"])
    post("flow", activity=treatment["id"], flow=outlet["id"], amount=-4)
    name = "Inventory selection assessment"
    with pytest.raises(HTTPError, match="400"):
        post("calculation/setup", operation="create", name=name, selectedProducts=[stone["id"], treatment["id"]])
    setup = post("calculation/setup", operation="create", name=name, selectedProducts=[stone["id"], waste["id"], stone["id"]])
    assert [(entry["id"], entry["amount"]) for row in setup["demands"] for entry in row["entries"]] == [
        (stone["id"], 2.5), (waste["id"], -4),
    ]
    assert all(row["active"] and len(row["entries"]) == 1 for row in setup["demands"])


def test_calculation_setup_reorder_keeps_composite_rows_and_inclusion(browser_session):
    url, _ = browser_session
    context = select_project(url)

    def post(path, **values):
        with browser_request(url, f"/api/{path}", {**context, **values}) as reply:
            return json.load(reply)

    with browser_request(url, "/api/activities?database=inventory") as reply:
        [stone] = json.load(reply)["activities"]
    second = post("activity/manage", operation="create", type="process", database="inventory", name="Alternate product")
    air = ["Illustrative", "Air emissions"]
    alternate = ["Illustrative", "Alternate impact"]
    post("impact-category/manage", operation="duplicate", name=air, destination=alternate)
    name = "Reordered setup"
    path = "calculation/setup"
    query = f"/api/{path}?{urlencode({'name': name})}"
    setup = post(path, name=name, operation="create", entries=[
        {"id": stone["id"], "amount": 2}, {"id": second["id"], "amount": 1},
    ])

    def edit(current, operation, **values):
        return post(path, name=name, version=current["version"], operation=operation, **values)

    for amount in (10, 3, 20):
        setup = edit(setup, "add", kind="inv", entries=[{"id": stone["id"], "amount": amount}])
    setup = edit(setup, "add-many", kind="ia", selection=[alternate, air])
    setup = edit(setup, "enable", kind="ia", row=0, active=False)
    for row in (1, 3):
        setup = edit(setup, "enable", kind="inv", row=row, active=False)
    original = setup
    with pytest.raises(HTTPError, match="400"):
        edit(setup, "reorder", kind="inv", rows=[0, 4], beforeRow=4)
    with pytest.raises(HTTPError, match="400"):
        edit(setup, "reorder", kind="inv", rows=[0], beforeRow=5)
    with browser_request(url, query) as reply:
        assert json.load(reply) == original

    setup = edit(setup, "reorder", kind="inv", rows=[2, 0, 2], beforeRow=4)
    assert setup["demands"] == [original["demands"][index] for index in (1, 3, 0, 2)]
    with pytest.raises(HTTPError, match="409"):
        edit(original, "reorder", kind="ia", rows=[1], beforeRow=0)
    setup = edit(setup, "reorder", kind="ia", rows=[1], beforeRow=0)
    assert setup["categories"] == original["categories"][::-1]
    with browser_request(url, query) as reply:
        assert json.load(reply) == setup
    job = complete_job(url, "/api/calculation", {**context, "setup": name, "mode": "standard"})
    assert [row["score"] for row in job["result"]["scores"]] == pytest.approx([6, 9])
    assert {row["category"] for row in job["result"]["scores"]} == {"Illustrative, Air emissions"}

    with pytest.raises(HTTPError, match="409"):
        edit(original, "remove-many", kind="inv", rows=[0, 2])
    with pytest.raises(HTTPError, match="409"):
        post(path, name=name, operation="remove-many", kind="inv", rows=[0, 2])
    with pytest.raises(HTTPError, match="400"):
        edit(setup, "remove-many", kind="inv", rows=[0, 4])
    with browser_request(url, query) as reply:
        assert json.load(reply) == setup
    removed = edit(setup, "remove-many", kind="inv", rows=[2, 0, 2])
    assert removed["demands"] == [setup["demands"][1], setup["demands"][3]]
    assert [row["active"] for row in removed["demands"]] == [False, True]
    assert removed["categories"] == setup["categories"]
    removed = edit(removed, "remove-many", kind="ia", rows=[1])
    assert removed["categories"] == [setup["categories"][0]]
    with browser_request(url, query) as reply:
        assert json.load(reply) == removed
    rerun = complete_job(url, "/api/calculation", {**context, "setup": name, "mode": "standard"})
    assert [row["score"] for row in rerun["result"]["scores"]] == pytest.approx([9])


def test_scenario_setup_import_combines_persists_and_calculates(browser_session):
    url, env = browser_session
    with browser_request(url, "/api/project", {"name": "Alpine materials"}) as reply:
        state = json.load(reply)
    context = {"project": state["project"], "revision": state["revision"], "setup": "Quarry assessment"}
    with pytest.raises(HTTPError, match="400") as no_files:
        browser_request(url, "/api/calculation", {**context, "mode": "scenario"})
    assert "Load at least one scenario file" in json.load(no_files.value)["error"]
    with pytest.raises(HTTPError, match="400") as invalid_mode:
        browser_request(url, "/api/calculation", {**context, "mode": "unknown"})
    assert "Choose Standard or Scenario" in json.load(invalid_mode.value)["error"]
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [stone] = json.load(reply)["activities"]
    with browser_request(url, f"/api/activity?id={stone['id']}") as reply:
        [emission] = [row for row in json.load(reply)["flows"] if row["providerCode"] == "dust"]
    with browser_request(url, "/api/parameters", {**context, "operation": "create", "scope": "database", "database": "inventory", "name": "dust_amount", "amount": 1.5}):
        pass
    with browser_request(url, "/api/parameters", {**context, "operation": "flow-formula", "activity": stone["id"],
                         "flow": emission["id"], "formula": "dust_amount"}):
        pass

    def upload(name, data, **options):
        params = urlencode({**context, "filename": name, **options})
        with browser_request(url, f"/api/scenarios/upload?{params}", upload=data) as reply:
            return json.load(reply)

    def upload_with_overlap(name, data, **options):
        with pytest.raises(HTTPError, match="409") as overlapping:
            upload(name, data, **options)
        review = json.load(overlapping.value)
        assert review["code"] == "scenario-duplicate-review" and review["overlap"] == 1
        return upload(name, data, **options, duplicateConfirmation=review["confirmation"])

    parameter = upload("parameter-scenarios.csv", b"# comment\nName;Group;default;Low;High\ndust_amount;inventory;1000;2;4\n")
    assert parameter["combinations"] == ["Low", "High"]
    with browser_request(url, "/api/flow/manage", {**context, "operation": "copy-sdf", "activity": stone["id"], "flow": emission["id"]}) as reply:
        template = json.load(reply)["text"]
    read = csv.DictReader(StringIO(template), delimiter="\t")
    [record] = list(read)
    record.pop("amount")
    record["from key"] = ""
    record["to activity name"] = ""
    columns = [*record, "Low", "High"]
    buffer = StringIO()
    writer = csv.DictWriter(buffer, columns, delimiter=";")
    writer.writeheader()
    writer.writerow({**record, "Low": "", "High": 5})
    combined = upload_with_overlap("flow-scenarios.csv", buffer.getvalue().encode())
    assert combined["combinations"] == ["Low | Low", "Low | High", "High | Low", "High | High"]
    assert combined["fileFlags"] == [[True, True], [True, True]]

    def preview(description, included, index, name, active):
        with browser_request(url, "/api/scenarios", {**context, "operation": "preview-selection",
                             "selectionBasis": description["selectionBasis"], "included": included,
                             "file": description["files"][index]["id"], "name": name, "active": active}) as reply:
            return json.load(reply)

    first = preview(combined, combined["included"], 0, "Low", False)
    assert first == {"included": ["High | Low", "High | High"], "fileFlags": [[False, True], [True, True]]}
    second = preview(combined, first["included"], 1, "High", False)
    assert second == {"included": ["High | Low"], "fileFlags": [[False, True], [True, False]]}
    expanded = preview(combined, second["included"], 0, "Low", True)
    assert expanded == {"included": ["Low | Low", "High | Low"], "fileFlags": [[True, True], [True, False]]}
    with browser_request(url, "/api/scenarios?setup=Quarry+assessment") as reply:
        assert json.load(reply) == combined
    with browser_request(url, "/api/scenarios", {**context, "operation": "selection", "included": expanded["included"],
                         "selectionBasis": combined["selectionBasis"]}) as reply:
        assert json.load(reply)["included"] == expanded["included"]
    switch_mode = {**context, "operation": "mode", "mode": "addition"}
    with pytest.raises(HTTPError, match="409") as switching:
        browser_request(url, "/api/scenarios", switch_mode)
    review = json.load(switching.value)
    assert review["code"] == "scenario-duplicate-review"
    with browser_request(url, "/api/scenarios", {**switch_mode, "duplicateConfirmation": review["confirmation"]}) as reply:
        extended = json.load(reply)
    assert extended["combinations"] == ["Low", "High"]
    with pytest.raises(HTTPError, match="400") as stale:
        preview(combined, expanded["included"], 0, "Low", False)
    assert "combine mode changed" in json.load(stale.value)["error"]
    previewed = preview(extended, extended["included"], 1, "Low", False)
    assert previewed == {"included": ["High"], "fileFlags": [[False, True], [False, True]]}
    with browser_request(url, "/api/scenarios", {**context, "operation": "selection", "included": previewed["included"],
                         "selectionBasis": extended["selectionBasis"]}) as reply:
        assert json.load(reply)["included"] == ["High"]
    with browser_request(url, "/api/scenarios?setup=Quarry+assessment") as reply:
        scenario_settings = json.load(reply)
    assert scenario_settings["included"] == ["High"]
    standard = complete_job(url, "/api/calculation", {**context, "mode": "standard"})
    [baseline] = standard["result"]["scores"]
    assert baseline.get("scenario") is None and baseline["score"] == pytest.approx(6)
    assert "Scenario" not in next(csv.reader(StringIO(standard["result"]["csv"])))
    with browser_request(url, "/api/scenarios?setup=Quarry+assessment") as reply:
        assert json.load(reply) == scenario_settings
    baseline_simulation = complete_job(url, "/api/results/monte-carlo", {
        **context, "id": standard["id"], "iterations": 1, "seed": 0,
    })
    [baseline_case] = baseline_simulation["result"]["cases"]
    assert baseline_case["samples"] == pytest.approx([6]) and baseline_simulation["scenario"] is None

    with browser_request(url, "/api/calculation", {**context, "mode": "scenario"}) as reply:
        job = json.load(reply)
    for _ in range(150):
        with browser_request(url, f"/api/job?id={job['id']}") as reply:
            job = json.load(reply)
        if job["state"] != "running":
            break
        time.sleep(0.1)
    assert job["state"] == "complete", job["error"]
    [score] = job["result"]["scores"]
    assert (score["scenario"], score["score"]) == ("High", pytest.approx(20))
    query = urlencode({"id": job["id"], "compare": "flows_x_scenarios_x_methods", "relative": "true"})
    with browser_request(url, f"/api/results/scores?{query}") as reply:
        overview = json.load(reply)
    [scenario_panel] = overview["panels"]
    assert scenario_panel["series"] == ["High"]
    assert scenario_panel["values"] == [[100]]
    [scenario_row] = overview["rows"]
    assert scenario_row[2:5] == [20, 100, "kg eq"]

    simulation = complete_job(url, "/api/results/monte-carlo", {
        **context, "id": job["id"], "scenario": "High", "iterations": 1, "seed": 0,
    })
    [case] = simulation["result"]["cases"]
    assert case["samples"] == pytest.approx([20]) and case["sd"] is None
    assert (simulation["seed"], simulation["scenario"]) == (0, "High")
    with browser_request(url, "/api/results/analysis-file?" + urlencode({"id": simulation["id"], "format": "csv"})) as reply:
        [exported] = list(csv.DictReader(StringIO(reply.read().decode())))
    assert exported["Scenario"] == "High" and float(exported["Score"]) == pytest.approx(20)
    with pytest.raises(HTTPError) as error:
        browser_request(url, "/api/results/monte-carlo", {
            **context, "id": job["id"], "scenario": "Low", "iterations": 1,
        })
    assert error.value.code == 400
    assert "Choose a scenario from the calculation results" in json.load(error.value)["error"]

    with browser_request(url, "/api/scenarios", {**context, "operation": "selection", "included": ["Low", "High"]}):
        pass
    both = complete_job(url, "/api/calculation", context)
    assert {row["scenario"]: row["score"] for row in both["result"]["scores"]} == pytest.approx({"Low": 6, "High": 20})
    for scenario, amount in [("Low", 3), ("High", 10)]:
        query = urlencode({"id": both["id"], "scenario": scenario, "q": "mineral dust"})
        with browser_request(url, f"/api/results/inventory?{query}") as reply:
            [row] = json.load(reply)["rows"]
        assert row["values"] == pytest.approx([amount])

    with browser_request(url, "/api/scenarios", {**context, "operation": "selection", "included": ["High"]}) as reply:
        old = json.load(reply)
    flow_file = next(file for file in old["files"] if file["name"] == "flow-scenarios.csv")
    with pytest.raises(HTTPError, match="400"):
        upload("invalid.csv", b"not a scenario", replace=flow_file["id"])
    with browser_request(url, "/api/scenarios?setup=Quarry+assessment") as reply:
        assert json.load(reply)["files"] == old["files"]
    buffer.seek(0)
    buffer.truncate()
    writer.writeheader()
    writer.writerow({**record, "Low": "", "High": 7})
    updated_content = buffer.getvalue().encode()
    updated = upload_with_overlap("updated-flow-scenarios.csv", updated_content, replace=flow_file["id"])
    assert [file["name"] for file in updated["files"]] == ["parameter-scenarios.csv", "updated-flow-scenarios.csv"]
    assert updated["included"] == ["High"] and updated["mode"] == "addition"
    rerun = complete_job(url, "/api/calculation", context)["result"]["scores"]
    assert [(row["scenario"], row["score"]) for row in rerun] == [("High", 28)]

    [missing] = Path(env["BRIGHTWAY2_DIR"]).glob("*/web-scenarios/*/updated-flow-scenarios.csv")
    missing.rename(missing.with_suffix(".moved"))
    with browser_request(url, "/api/scenarios?setup=Quarry+assessment") as reply:
        unavailable = json.load(reply)
    assert "is missing" in unavailable["error"] and unavailable["files"] == updated["files"]
    with pytest.raises(HTTPError, match="400") as missing_scenario:
        browser_request(url, "/api/calculation", {**context, "mode": "scenario"})
    assert "is missing" in json.load(missing_scenario.value)["error"]
    baseline_with_missing_file = complete_job(url, "/api/calculation", {**context, "mode": "standard"})
    [baseline] = baseline_with_missing_file["result"]["scores"]
    assert baseline.get("scenario") is None and baseline["score"] == pytest.approx(6)
    recovered = upload_with_overlap("recovered-flow-scenarios.csv", updated_content, replace=updated["files"][1]["id"])
    assert recovered["included"] == ["High"] and not recovered["selectionReset"]
    reordered = StringIO()
    writer = csv.DictWriter(reordered, [*record, "High", "Low"], delimiter=";")
    writer.writeheader()
    writer.writerow({**record, "Low": "", "High": 7})
    refreshed = upload_with_overlap("reordered-flow-scenarios.csv", reordered.getvalue().encode(), replace=recovered["files"][1]["id"])
    assert refreshed["included"] == ["Low", "High"] and refreshed["selectionReset"]


def test_archived_scenario_csvs_keep_the_selection_after_replacement(browser_session):
    import bz2
    import gzip
    import lzma
    from tarfile import TarInfo
    from tarfile import open as open_tar
    from zipfile import ZipFile

    url, _ = browser_session
    context = {**select_project(url), "setup": "Quarry assessment"}
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [stone] = json.load(reply)["activities"]
    with browser_request(url, f"/api/activity?id={stone['id']}") as reply:
        [emission] = [row for row in json.load(reply)["flows"] if row["providerCode"] == "dust"]
    with browser_request(url, "/api/flow/manage", {**context, "operation": "copy-sdf",
                         "activity": stone["id"], "flow": emission["id"]}) as reply:
        [record] = csv.DictReader(StringIO(json.load(reply)["text"]), delimiter="\t")
    record.pop("amount")
    data = StringIO()
    high = "High, revised"
    writer = csv.DictWriter(data, [*record, "Low", high], delimiter="\t")
    writer.writeheader()
    writer.writerow({**record, "Low": 2, high: 4})
    tab_csv = data.getvalue().encode()

    def upload(filename, contents, **options):
        query = urlencode({**context, "filename": filename, **options})
        with browser_request(url, f"/api/scenarios/upload?{query}", upload=contents) as reply:
            return json.load(reply)

    uploaded = upload("quarry.csv.gz", gzip.compress(tab_csv))
    assert uploaded["included"] == ["Low", high]
    with browser_request(url, "/api/scenarios", {**context, "operation": "selection", "included": [high]}) as reply:
        assert json.load(reply)["included"] == [high]

    zipped = BytesIO()
    with ZipFile(zipped, "w") as archive:
        archive.writestr("quarry.csv", tab_csv)
    archived = BytesIO()
    with open_tar(fileobj=archived, mode="w") as archive:
        entry = TarInfo("quarry.csv")
        entry.size = len(tab_csv)
        archive.addfile(entry, BytesIO(tab_csv))
    for suffix, contents in (
        ("bz2", bz2.compress(tab_csv)), ("xz", lzma.compress(tab_csv)), ("zip", zipped.getvalue()),
        ("tar", archived.getvalue()), ("tar.gz", gzip.compress(archived.getvalue())),
    ):
        uploaded = upload(f"quarry.{suffix}", contents, replace=uploaded["files"][0]["id"])
        assert uploaded["included"] == [high] and not uploaded["selectionReset"]

    with pytest.raises(HTTPError, match="400") as error:
        upload("truncated.csv.gz", gzip.compress(tab_csv)[:-10], replace=uploaded["files"][0]["id"])
    assert "Could not load the scenario files" in json.load(error.value)["error"]
    with browser_request(url, "/api/scenarios?setup=Quarry+assessment") as reply:
        assert json.load(reply)["files"] == uploaded["files"]
    [score] = complete_job(url, "/api/calculation", context)["result"]["scores"]
    assert (score["scenario"], score["score"]) == (high, pytest.approx(16))


def test_scenario_database_link_review_identifies_the_uploaded_file(browser_session):
    url, env = browser_session
    context = {**select_project(url), "setup": "Quarry assessment"}
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [stone] = json.load(reply)["activities"]
    with browser_request(url, f"/api/activity?id={stone['id']}") as reply:
        [emission] = [row for row in json.load(reply)["flows"] if row["providerCode"] == "dust"]
    with browser_request(url, "/api/flow/manage", {**context, "operation": "copy-sdf",
                         "activity": stone["id"], "flow": emission["id"]}) as reply:
        [record] = csv.DictReader(StringIO(json.load(reply)["text"]), delimiter="\t")
    record.pop("amount")

    def contents(**changes):
        buffer = StringIO()
        writer = csv.DictWriter(buffer, [*record, "High"], delimiter=";")
        writer.writeheader()
        writer.writerow({**record, **changes, "High": 7})
        return buffer.getvalue().encode()

    archived = contents(**{"from database": "Archived biosphere", "from key": repr(("Archived biosphere", "dust")),
                           "to database": "Old=quarry model", "to key": repr(("Old=quarry model", "stone"))})

    def upload(filename, data, replacements):
        query = urlencode({**context, "filename": filename, "replacements": json.dumps(replacements)})
        with browser_request(url, f"/api/scenarios/upload?{query}", upload=data) as reply:
            return json.load(reply)

    staging = Path(env["BRIGHTWAY2_DIR"])
    with pytest.raises(HTTPError, match="400") as missing:
        upload("archived-study.csv", archived, {})
    payload = json.load(missing.value)
    assert payload["code"] == "scenario-database-links"
    assert payload["missingDatabases"] == ["Archived biosphere", "Old=quarry model"]
    assert {"biosphere", "inventory"} <= set(payload["availableDatabases"])
    assert not list(staging.glob("*/web-scenarios/*/*"))
    with browser_request(url, "/api/scenarios?setup=Quarry+assessment") as reply:
        assert not json.load(reply)["files"]

    replacements = {"Archived biosphere": "biosphere", "Old=quarry model": "inventory"}
    linked = upload("archived-study.csv", archived, replacements)
    assert linked["files"][0]["replacements"] == replacements
    [score] = complete_job(url, "/api/calculation", context)["result"]["scores"]
    assert (score["scenario"], score["score"]) == ("High", pytest.approx(28))

    [saved] = staging.glob("*/web-scenarios/*/archived-study.csv")
    saved.write_bytes(contents(**{"from database": "Database renamed elsewhere"}))
    with pytest.raises(HTTPError, match="400") as attached:
        upload("other-study.csv", contents(), {})
    payload = json.load(attached.value)
    assert "Review the attached scenario file 'archived-study.csv'." in payload["error"]
    assert "missingDatabases" not in payload
    assert list(staging.glob("*/web-scenarios/*/*")) == [saved]


def test_scenario_link_report_preserves_the_candidate_and_does_not_replace_the_attachment(browser_session):
    from openpyxl import load_workbook

    url, env = browser_session
    context = {**select_project(url), "setup": "Quarry assessment"}
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [stone] = json.load(reply)["activities"]
    with browser_request(url, f"/api/activity?id={stone['id']}") as reply:
        emission = next(row for row in json.load(reply)["flows"] if row["providerCode"] == "dust")
    with browser_request(url, "/api/flow/manage", {**context, "operation": "copy-sdf",
                         "activity": stone["id"], "flow": emission["id"]}) as reply:
        [exchange] = csv.DictReader(StringIO(json.load(reply)["text"]), delimiter="\t")
    exchange.pop("amount")

    def upload(filename, rows, **options):
        data = StringIO()
        writer = csv.DictWriter(data, [*exchange, "High", "Failed"], delimiter=";")
        writer.writeheader()
        writer.writerows(rows)
        query = urlencode({**context, "filename": filename, **options})
        with browser_request(url, f"/api/scenarios/upload?{query}", upload=data.getvalue().encode()) as reply:
            return json.load(reply)

    valid = {**exchange, "High": 7, "Failed": 3}
    attachment = upload("accepted.csv", [valid])
    [attached] = attachment["files"]
    drafts = [
        {**valid, "from database": "Archived biosphere", "from key": repr(("Archived biosphere", "dust"))},
        *({**valid, "from database": "Archived biosphere", "from activity name": f"=missing{index}",
           "from key": repr(("Archived biosphere", "missing")), "High": index} for index in range(1, 8)),
    ]
    with pytest.raises(HTTPError, match="400") as unlinked:
        upload("candidate.csv", drafts, replace=attached["id"], replacements=json.dumps({"Archived biosphere": "biosphere"}))
    report = json.load(unlinked.value)
    assert report["code"] == "scenario-link-report"
    assert (report["filename"], report["failedCount"], len(report["rows"])) == ("candidate.csv", 7, 5)
    assert report["rows"][0] == ["=missing1", "Archived biosphere", "Stone quarry", "inventory"]

    def download(scope, format, identifier, project_context=context):
        query = urlencode({**project_context, "kind": "link-report", "scope": scope,
                           "format": format, "report": identifier})
        return browser_request(url, f"/api/scenarios/download?{query}")

    for format in ("csv", "xlsx"):
        for scope in ("failed", "all"):
            with download(scope, format, report["report"]) as reply:
                content = reply.read()
                name = "scenario-link-failures" if scope == "failed" else "scenario-link-report"
                assert reply.headers["Content-Disposition"] == f'attachment; filename="{name}.{format}"'
            if format == "csv":
                reader = csv.DictReader(StringIO(content.decode()), delimiter=";")
                rows = list(reader)
            else:
                with BytesIO(content) as stream:
                    workbook = load_workbook(stream)
                    sheet = workbook.active
                    headers, *values = sheet.values
                    rows = [dict(zip(headers, row)) for row in values]
                    column = headers.index("from activity name") + 1
                    assert sheet.cell(2 if scope == "failed" else 3, column).data_type == "s"
                    workbook.close()
            assert [row["from activity name"] for row in rows[-7:]] == [f"=missing{i}" for i in range(1, 8)]
            assert [int(row["High"]) for row in rows[-7:]] == list(range(1, 8))
            assert all(int(row["Failed"]) == 3 for row in rows)
            if scope == "failed":
                assert len(rows) == 7 and "Failed (report)" not in rows[0]
            else:
                assert len(rows) == 8 and rows[0]["from activity name"] == "Mineral dust"
                assert [str(row["Failed (report)"]) for row in rows] == ["False", *["True"] * 7]

    for label, changes in (
        ("missing-key", {"from key": "", "from activity name": "Missing elementary flow"}),
        ("invalid-keys", {"from key": repr(("biosphere", "invalid")), "to key": repr(("inventory", "invalid"))}),
    ):
        with pytest.raises(HTTPError, match="400") as invalid:
            upload(f"{label}.csv", [valid, {**valid, **changes}], replace=attached["id"])
        report_for_keys = json.load(invalid.value)
        assert report_for_keys["code"] == "scenario-link-report" and report_for_keys["failedCount"] == 1
        with download("failed", "csv", report_for_keys["report"]) as reply:
            [failed] = csv.DictReader(StringIO(reply.read().decode()), delimiter=";")
        assert failed["from activity name"] == changes.get("from activity name", exchange["from activity name"])

    assert [path.name for path in Path(env["BRIGHTWAY2_DIR"]).glob("*/web-scenarios/*/*")] == ["accepted.csv"]
    with browser_request(url, "/api/scenarios?setup=Quarry+assessment") as reply:
        assert json.load(reply)["files"] == attachment["files"]
    scores = complete_job(url, "/api/calculation", context)["result"]["scores"]
    assert {row["scenario"]: row["score"] for row in scores} == {"High": 28, "Failed": 12}
    select_project(url, "Archive")
    new_context = select_project(url)
    with pytest.raises(HTTPError, match="400"):
        download("all", "csv", report["report"], new_context)


def test_scenario_duplicate_review_checks_candidate_and_preserves_file_precedence(browser_session):
    url, env = browser_session
    context = {**select_project(url), "setup": "Quarry assessment"}
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [stone] = json.load(reply)["activities"]
    with browser_request(url, "/api/flow/manage", {**context, "activity": stone["id"], "operation": "copy-sdf"}) as reply:
        exchange = next(row for row in csv.DictReader(StringIO(json.load(reply)["text"]), delimiter="\t")
                        if row["flow type"] == "biosphere")
    exchange.pop("amount")

    def upload(filename, *amounts, **options):
        contents = StringIO()
        writer = csv.DictWriter(contents, [*exchange, "High"], delimiter=";")
        writer.writeheader()
        writer.writerows({**exchange, "High": amount} for amount in amounts)
        query = urlencode({**context, "filename": filename, **options})
        with browser_request(url, f"/api/scenarios/upload?{query}", upload=contents.getvalue().encode()) as reply:
            return json.load(reply)

    def setup_state():
        with browser_request(url, "/api/scenarios?setup=Quarry+assessment") as reply:
            return json.load(reply)

    def review(filename, *amounts, **options):
        with pytest.raises(HTTPError, match="409") as pending:
            upload(filename, *amounts, **options)
        report = json.load(pending.value)
        assert report["code"] == "scenario-duplicate-review"
        return report

    def assert_score(name, score):
        [result] = complete_job(url, "/api/calculation", context)["result"]["scores"]
        assert (result["scenario"], result["score"]) == (name, pytest.approx(score))

    pending = review("duplicate.csv", 2, 7)
    assert (pending["repeated"], pending["overlap"]) == (1, 0)
    assert [row[:2] for row in pending["rows"]] == [["1. duplicate.csv", 1], ["1. duplicate.csv", 2]]
    assert not setup_state()["files"]
    assert not list(Path(env["BRIGHTWAY2_DIR"]).glob("*/web-scenarios/*/*"))

    changed = review("duplicate.csv", 2, 9, duplicateConfirmation=pending["confirmation"])
    assert changed["confirmation"] != pending["confirmation"]
    assert not setup_state()["files"]
    first = upload("duplicate.csv", 2, 7, duplicateConfirmation=pending["confirmation"])
    assert_score("High", 28)

    pending = review("later.csv", 11)
    assert (pending["repeated"], pending["overlap"]) == (0, 1)
    assert [row[:2] for row in pending["rows"]] == [
        ["1. duplicate.csv", 1], ["1. duplicate.csv", 2], ["2. later.csv", 1],
    ]
    assert setup_state() == first
    combined = upload("later.csv", 11, duplicateConfirmation=pending["confirmation"])
    assert_score("High | High", 44)
    query = urlencode({**context, "kind": "export-all", "format": "csv"})
    with browser_request(url, f"/api/scenarios/download?{query}") as reply:
        [merged] = csv.DictReader(StringIO(reply.read().decode()), delimiter=";")
    assert float(merged["High | High"]) == 11

    replace = combined["files"][0]["id"]
    pending = review("replacement.csv", 13, replace=replace)
    assert [row[0] for row in pending["rows"]] == ["1. replacement.csv", "2. later.csv"]
    assert setup_state() == combined
    revised = upload("replacement.csv", 13, replace=replace, duplicateConfirmation=pending["confirmation"])
    assert revised["included"] == ["High | High"]
    assert_score("High | High", 44)

    extend = {**context, "operation": "mode", "mode": "addition"}
    with pytest.raises(HTTPError, match="409") as switching:
        browser_request(url, "/api/scenarios", extend)
    report = json.load(switching.value)
    assert report["code"] == "scenario-duplicate-review" and report["overlap"] == 1
    assert setup_state() == revised
    with browser_request(url, "/api/scenarios", {**extend, "duplicateConfirmation": report["confirmation"]}) as reply:
        extended = json.load(reply)
    assert extended["mode"] == "addition"
    assert_score("High", 44)
    with browser_request(url, "/api/scenarios", {**context, "operation": "remove", "row": 1,
                         "id": extended["files"][1]["id"]}):
        pass
    assert_score("High", 52)


def test_scenario_amount_report_marks_invalid_values_and_preserves_blank_defaults(browser_session):
    from openpyxl import Workbook, load_workbook

    url, env = browser_session
    context = {**select_project(url), "setup": "Quarry assessment"}
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [stone] = json.load(reply)["activities"]
    with browser_request(url, "/api/flow/manage", {**context, "operation": "copy-sdf", "activity": stone["id"]}) as reply:
        flows = {row["flow type"]: row for row in csv.DictReader(StringIO(json.load(reply)["text"]), delimiter="\t")}
    dust, production = flows["biosphere"], flows["production"]
    for flow in (dust, production):
        flow.pop("amount")
    headings = [*dust, "Low", "High", "Peak"]

    def upload(name, content, **options):
        query = urlencode({**context, "filename": name, **options})
        with browser_request(url, f"/api/scenarios/upload?{query}", upload=content) as reply:
            return json.load(reply)

    def csv_content(rows):
        buffer = StringIO()
        writer = csv.DictWriter(buffer, headings, delimiter=";")
        writer.writeheader()
        writer.writerows(rows)
        return buffer.getvalue().encode()

    baseline = [{**dust, "Low": None, "High": 7, "Peak": 4}, {**production, "Low": 1, "High": 1, "Peak": 1}]
    attachment = upload("baseline.csv", csv_content(baseline))
    [attached] = attachment["files"]
    with browser_request(url, "/api/scenarios", {**context, "operation": "selection", "included": ["High"]}):
        pass

    workbook = Workbook()
    workbook.active.append(["Instructions"])
    sheet = workbook.create_sheet("Assessment")
    sheet.append([*headings, "_Notes"])
    sheet.append(["# This row is excluded", "irrelevant"])
    for row in (
        {**baseline[0], "High": "not weighed", "Peak": "inf"},
        {**baseline[1], "Low": "bad value", "Peak": "-inf"},
        {**baseline[0], "High": 0, "Peak": -2},
    ):
        sheet.append([*(row[key] for key in headings), "comments are not amounts"])
    with BytesIO() as output:
        workbook.save(output)
        with pytest.raises(HTTPError, match="400") as invalid:
            upload("invalid.xlsx", output.getvalue(), sheet=1, replace=attached["id"])
    report = json.load(invalid.value)
    assert (report["code"], report["filename"], report["failedCount"]) == ("scenario-amount-report", "invalid.xlsx", 2)
    assert [row[-1] for row in report["rows"]] == ["High = not weighed; Peak = inf", "Low = bad value; Peak = -inf"]

    def download(scope, format):
        query = urlencode({**context, "kind": "amount-report", "scope": scope,
                           "format": format, "report": report["report"]})
        return browser_request(url, f"/api/scenarios/download?{query}")

    with download("failed", "csv") as reply:
        assert reply.headers["Content-Disposition"] == 'attachment; filename="scenario-amount-failures.csv"'
        rows = list(csv.DictReader(StringIO(reply.read().decode()), delimiter=";"))
    assert [(row["Low"], row["High"], row["Peak"]) for row in rows] == [("", "not weighed", "inf"), ("bad value", "1", "-inf")]
    assert "Failed" not in rows[0] and "_Notes" not in rows[0]
    with download("all", "xlsx") as reply:
        assert reply.headers["Content-Disposition"] == 'attachment; filename="scenario-amount-report.xlsx"'
        output = BytesIO(reply.read())
    with output:
        full = load_workbook(output)
        headers, *values = full.active.values
        rows = [dict(zip(headers, row)) for row in values]
        assert [(row["Low"], row["High"], row["Failed"]) for row in rows] == [
            (None, "not weighed", True), ("bad value", 1, True), (None, 0, False),
        ]
        assert rows[0]["Peak"] == "inf" and rows[1]["Peak"] == "-inf" and float(rows[2]["Peak"]) == -2
        full.close()
    assert [path.name for path in Path(env["BRIGHTWAY2_DIR"]).glob("*/web-scenarios/*/*")] == ["baseline.csv"]
    with browser_request(url, "/api/scenarios?setup=Quarry+assessment") as reply:
        saved = json.load(reply)
    assert saved["files"] == attachment["files"] and saved["included"] == ["High"]

    baseline[0]["High"] = 9
    corrected = upload("corrected.csv", csv_content(baseline), replace=attached["id"])
    assert corrected["included"] == ["High"]
    with browser_request(url, "/api/scenarios", {**context, "operation": "selection", "included": ["Low", "High"]}):
        pass
    result = complete_job(url, "/api/calculation", context)["result"]["scores"]
    assert {row["scenario"]: row["score"] for row in result} == {"Low": 6, "High": 36}


def test_project_copies_and_backups_reopen_their_own_scenario_attachments(browser_session, tmp_path):
    from openpyxl import Workbook

    url, env = browser_session
    context = select_project(url)
    setup = "Quarry assessment"
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [stone] = json.load(reply)["activities"]
    with browser_request(url, "/api/flow/manage", {**context, "activity": stone["id"], "operation": "copy-sdf"}) as reply:
        exchange = next(row for row in csv.DictReader(StringIO(json.load(reply)["text"]), delimiter="\t")
                        if row["flow type"] == "biosphere")
    exchange.pop("amount")
    headings = [*exchange, "Low", "High"]
    mappings = {"Archived biosphere": "biosphere"}

    def workbook_bytes(high):
        workbook = Workbook()
        draft = workbook.active
        draft.title = "Draft flows"
        approved = workbook.create_sheet("Approved flows")
        values = {**exchange, "from database": "Archived biosphere", "from key": repr(("Archived biosphere", "dust"))}
        for worksheet, amount in ((draft, 2), (approved, high)):
            worksheet.append(headings)
            worksheet.append([*values.values(), 3, amount])
        with BytesIO() as stream:
            workbook.save(stream)
            return stream.getvalue()

    def upload(active, filename, high, **options):
        query = urlencode({**active, "setup": setup, "filename": filename, "sheet": 1,
                           "replacements": json.dumps(mappings), **options})
        with browser_request(url, f"/api/scenarios/upload?{query}", upload=workbook_bytes(high)) as reply:
            return json.load(reply)

    def inspect_setup(name):
        with browser_request(url, "/api/scenarios?" + urlencode({"setup": name})) as reply:
            result = json.load(reply)
        assert "error" not in result, result.get("error")
        return result

    def assert_score(active, name, expected):
        result = complete_job(url, "/api/calculation", {**active, "setup": name, "mode": "scenario"})
        [score] = result["result"]["scores"]
        assert (score["scenario"], score["score"]) == ("High", pytest.approx(expected))

    upload(context, "managed.xlsx", 7)
    with browser_request(url, "/api/scenarios", {**context, "setup": setup, "operation": "selection", "included": ["High"]}):
        pass
    [original] = Path(env["BRIGHTWAY2_DIR"]).glob("*/web-scenarios/*/managed.xlsx")
    # A desktop link can also have a directory named web-scenarios. Only
    # browser attachments should be resolved from inside the active Project.
    external = tmp_path / "external" / "web-scenarios" / original.parent.name / "external.csv"
    external.parent.mkdir(parents=True)
    with external.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, headings, delimiter=";")
        writer.writeheader()
        writer.writerow({**exchange, "Low": 1, "High": 5})
    fixture = """
import copy
import sys
from pathlib import Path, PureWindowsPath
import bw2data as bd
from activity_browser.bwutils.calculation_setup import SCENARIO_PATHS, SCENARIO_SHEETS

bd.projects.set_current("Alpine materials", update=False)
original, external = map(Path, sys.argv[1:])
setup = bd.calculation_setups["Quarry assessment"]
relative = original.relative_to(bd.projects.dir)
assert setup[SCENARIO_PATHS] == [relative.as_posix()]
for name, stored in (("Old browser", str(original)),
                     ("Old Windows browser", str(PureWindowsPath("C:/old/Brightway", *relative.parts)))):
    legacy = copy.deepcopy(setup)
    legacy[SCENARIO_PATHS] = [stored]
    bd.calculation_setups[name] = legacy
desktop = copy.deepcopy(setup)
desktop.pop("web_scenario_file_options")
desktop[SCENARIO_PATHS] = [str(external)]
desktop[SCENARIO_SHEETS] = [None]
bd.calculation_setups["Desktop link"] = desktop
bd.calculation_setups.serialize()
"""
    seed = subprocess.run([sys.executable, "-c", fixture, str(original), str(external)],
                          env=env, capture_output=True, text=True, timeout=20)
    assert seed.returncode == 0, seed.stderr
    with browser_request(url, "/api/project/reload", context) as reply:
        current = json.load(reply)
    context = {key: current[key] for key in ("project", "revision")}

    assert_score(context, "Desktop link", 20)
    backup = complete_job(url, "/api/project/backup", context)
    query = urlencode({**context, "id": backup["id"]})
    with browser_request(url, f"/api/project/backup/file?{query}") as reply:
        archive = reply.read()
    with browser_request(url, "/api/project/manage", {**context, "operation": "duplicate", "name": "Scenario copy"}) as reply:
        copied = json.load(reply)
    copy_context = {key: copied[key] for key in ("project", "revision")}

    moved = original.with_suffix(".moved")
    original.rename(moved)
    try:
        for name in (setup, "Old browser", "Old Windows browser"):
            result = inspect_setup(name)
            [file] = result["files"]
            assert (file["name"], file["sheet"], file["replacements"]) == ("managed.xlsx", 1, mappings)
            assert result["included"] == ["High"]
            assert_score(copy_context, name, 28)
        assert_score(copy_context, "Desktop link", 20)

        [file] = inspect_setup(setup)["files"]
        replacement = upload(copy_context, "reviewed.xlsx", 9, replace=file["id"])
        assert replacement["included"] == ["High"]
        assert_score(copy_context, setup, 36)
        assert_score(copy_context, "Old browser", 28)

        query = urlencode({**copy_context, "name": "Scenario restored"})
        prepared = complete_job(url, f"/api/project/restore/job?{query}", upload=archive)
        with browser_request(url, "/api/project/restore/finish", {**copy_context, "id": prepared["id"]}) as reply:
            restored = json.load(reply)
        assert restored["project"] == "Scenario restored"
        restore_context = {key: restored[key] for key in ("project", "revision")}
        for name in (setup, "Old browser", "Old Windows browser"):
            assert_score(restore_context, name, 28)
        assert_score(restore_context, "Desktop link", 20)
    finally:
        moved.rename(original)
    origin = select_project(url)
    assert_score(origin, setup, 28)


def test_scenario_exports_include_excluded_cases_and_reopen_archived_workbooks(browser_session):
    import pandas as pd
    from openpyxl import Workbook, load_workbook

    url, _ = browser_session
    context = {**select_project(url), "setup": "Quarry assessment"}
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [stone] = json.load(reply)["activities"]
    with browser_request(url, f"/api/activity?id={stone['id']}") as reply:
        [emission] = [row for row in json.load(reply)["flows"] if row["providerCode"] == "dust"]
    with browser_request(url, "/api/flow/manage", {**context, "operation": "copy-sdf",
                         "activity": stone["id"], "flow": emission["id"]}) as reply:
        [record] = csv.DictReader(StringIO(json.load(reply)["text"]), delimiter="\t")
    record.pop("amount")

    def upload(filename, contents, **options):
        query = urlencode({**context, "filename": filename, **options})
        with browser_request(url, f"/api/scenarios/upload?{query}", upload=contents) as reply:
            return json.load(reply)

    def download(kind, format):
        return browser_request(url, "/api/scenarios/download?" + urlencode({**context, "kind": kind, "format": format}))

    def inspect(filename, contents, **options):
        query = urlencode({**context, "filename": filename, **options})
        with browser_request(url, f"/api/scenarios/worksheets?{query}", upload=contents) as reply:
            return json.load(reply)

    workbook = Workbook()
    workbook.active.append(["Quarry model notes"])
    sheet = workbook.create_sheet("Flow scenarios")
    sheet.append(["# Scenario file copied from desktop"])
    sheet.append([*record, "Low", "High"])
    sheet.append([*record.values(), 3, 7])
    draft = workbook.create_sheet("Draft")
    draft.append([*record, "Low", "High"])
    draft.append([*record.values(), 10, 20])
    stream = BytesIO()
    workbook.save(stream)
    inspected = inspect("desktop-export.xls", stream.getvalue())
    assert inspected == {"worksheets": ["Sheet", "Flow scenarios", "Draft"], "preferred": None}
    with browser_request(url, "/api/scenarios?setup=Quarry+assessment") as reply:
        assert not json.load(reply)["files"]
    archived = upload("desktop-export.xls", stream.getvalue(), sheet=1)
    assert archived["included"] == ["Low", "High"]
    with browser_request(url, "/api/scenarios", {**context, "operation": "selection", "included": ["High"]}):
        pass

    with download("export", "csv") as reply:
        [selected] = csv.DictReader(StringIO(reply.read().decode()), delimiter=";")
        assert reply.headers["Content-Disposition"] == 'attachment; filename="scenarios.csv"'
    assert "Low" not in selected and float(selected["High"]) == 7
    with download("export-all", "xlsx") as reply:
        assert reply.headers["Content-Disposition"] == 'attachment; filename="all-scenarios.xlsx"'
        exported = load_workbook(BytesIO(reply.read()), read_only=True)
        try:
            columns, values = list(exported.active.values)
        finally:
            exported.close()
    assert columns[-2:] == ("Low", "High") and values[-2:] == (3, 7)
    with browser_request(url, "/api/scenarios?setup=Quarry+assessment") as reply:
        assert json.load(reply)["included"] == ["High"]

    with browser_request(url, "/api/scenarios", {**context, "operation": "selection", "included": []}):
        pass
    with download("export-all", "csv") as reply:
        [all_cases] = csv.DictReader(StringIO(reply.read().decode()), delimiter=";")
    assert (float(all_cases["Low"]), float(all_cases["High"])) == (3, 7)
    with pytest.raises(HTTPError, match="400"):
        download("export", "csv")
    with browser_request(url, "/api/scenarios", {**context, "operation": "selection", "included": ["High"]}):
        pass
    with pytest.raises(HTTPError, match="400") as invalid:
        upload("invalid.xls", b"not an Excel workbook", replace=archived["files"][0]["id"])
    assert "Save 'invalid.xls' as an .xlsx workbook" in json.load(invalid.value)["error"]
    with browser_request(url, "/api/scenarios?setup=Quarry+assessment") as reply:
        saved = json.load(reply)
    assert saved["files"] == archived["files"] and saved["included"] == ["High"]

    workbook.move_sheet("Flow scenarios", offset=-1)
    sheet.cell(3, len(record) + 2, 8)
    reordered = BytesIO()
    workbook.save(reordered)
    inspected = inspect("reordered.xlsx", reordered.getvalue(), replace=archived["files"][0]["id"])
    assert inspected == {"worksheets": ["Flow scenarios", "Sheet", "Draft"], "preferred": 0}
    with browser_request(url, "/api/scenarios?setup=Quarry+assessment") as reply:
        assert json.load(reply) == saved
    reordered_attachment = upload("reordered.xlsx", reordered.getvalue(), replace=archived["files"][0]["id"],
                                  sheet=inspected["preferred"])
    assert reordered_attachment["included"] == ["High"]
    [reordered_score] = complete_job(url, "/api/calculation", context)["result"]["scores"]
    assert (reordered_score["scenario"], reordered_score["score"]) == ("High", pytest.approx(32))

    feather = BytesIO()
    pd.DataFrame([{**record, "Low": 4, "High": 9}]).to_feather(feather)
    replacement = upload("updated.feather", feather.getvalue(), replace=reordered_attachment["files"][0]["id"])
    assert replacement["included"] == ["High"]
    [score] = complete_job(url, "/api/calculation", context)["result"]["scores"]
    assert (score["scenario"], score["score"]) == ("High", pytest.approx(36))


def test_score_comparison_uses_desktop_grouping_and_exports(browser_session):
    from openpyxl import load_workbook

    url, _ = browser_session
    context = select_project(url)
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [stone] = json.load(reply)["activities"]
    setup = {**context, "name": "Compare quarry demands"}
    actions = [
        {"operation": "create", "entries": [{"id": stone["id"], "amount": 1}]},
        {"operation": "add", "kind": "inv", "entries": [{"id": stone["id"], "amount": 2}]},
        {"operation": "add", "kind": "ia", "category": ["Illustrative", "Air emissions"]},
    ]
    for action in actions:
        with browser_request(url, "/api/calculation/setup", {**setup, **action}):
            pass
    job = complete_job(url, "/api/calculation", {**context, "setup": setup["name"]})
    queries = {"id": job["id"], "compare": "flows_x_methods", "relative": "true"}
    with browser_request(url, "/api/results/scores?" + urlencode(queries)) as reply:
        normal = json.load(reply)
    [panel] = normal["panels"]
    assert len(panel["groups"]) == 1 and len(panel["series"]) == 2
    assert panel["values"] == [[50, 100]]
    query = urlencode({**queries, "flipped": "true"})
    with browser_request(url, f"/api/results/scores?{query}") as reply:
        comparison = json.load(reply)
    [flipped] = comparison["panels"]
    assert flipped["groups"] == panel["series"] and flipped["series"] == panel["groups"]
    assert flipped["values"] == [[50], [100]]
    assert [row[2:5] for row in comparison["rows"]] == [[3, 50, "kg eq"], [6, 100, "kg eq"]]
    assert [row[5] for row in comparison["rows"]] == [1, 2]
    assert "ref_flows_x_impacts_rel_f" in comparison["filename"]
    with browser_request(url, f"/api/results/scores/csv?{query}") as reply:
        rows = list(csv.reader(StringIO(reply.read().decode())))
    assert rows[0] == comparison["headers"]
    assert [float(row[3]) for row in rows[1:]] == [50, 100]
    with browser_request(url, f"/api/results/scores/xlsx?{query}") as reply:
        book = load_workbook(BytesIO(reply.read()), read_only=True)
    try:
        headers, *rows = book.active.values
        assert list(headers) == comparison["headers"]
        assert [row[2:5] for row in rows] == [(3, 50, "kg eq"), (6, 100, "kg eq")]
    finally:
        book.close()
    for kind, name in (("elementary", "Mineral dust"), ("process", "Stone quarry")):
        query = urlencode({"id": job["id"], "kind": kind, "compare": "reference",
                           "values": "relative", "basis": "score", "limitType": "cum_percent", "limit": 90})
        with browser_request(url, f"/api/results/compare-contributions?{query}") as reply:
            report = json.load(reply)
        assert report["plot"]["stacked"]
        assert [(row[0], row[-2:]) for row in report["rows"]] == [
            ("Score", [100, 100]), ("Rest (+)", [0, 0]), ("Rest (-)", [0, 0]), (name, [100, 100]),
        ]
        with browser_request(url, f"/api/results/compare-contributions/csv?{query}") as reply:
            rows = list(csv.reader(StringIO(reply.read().decode())))
        assert rows[0] == report["headers"]
        assert rows[-1][0] == name and [float(value) for value in rows[-1][-2:]] == [100, 100]


def test_contribution_comparison_ranks_by_mean_square_of_visible_values(preview_environment):
    from openpyxl import load_workbook

    env, log = preview_environment
    fixture = """
import bw2data as bd

bd.projects.set_current("Alpine materials", update=False)
names = ["Peak", "Steady", "One-off", "Avoided"]
biosphere = "Ranking biosphere"
inventory = "Ranking inventory"
bd.Database(biosphere).write({
    (biosphere, name): {"name": f"{name} flow", "unit": "kilogram", "type": "emission"}
    for name in names
})
data = {}
for name in names:
    key = (inventory, name)
    data[key] = {
        "name": f"{name} supplier", "reference product": name, "unit": "kilogram",
        "location": "CH", "type": "processwithreferenceproduct",
        "exchanges": [
            {"input": key, "amount": 1, "type": "production"},
            {"input": (biosphere, name), "amount": 1, "type": "biosphere"},
        ],
    }
for case, amounts in {"First": [10, 8, 9, -2], "Second": [1, 8, 0, -3]}.items():
    key = (inventory, case)
    data[key] = {
        "name": case, "reference product": case, "unit": "kilogram",
        "location": "CH", "type": "processwithreferenceproduct",
        "exchanges": [{"input": key, "amount": 1, "type": "production"}] + [
            {"input": (inventory, name), "amount": amount, "type": "technosphere"}
            for name, amount in zip(names, amounts) if amount
        ],
    }
bd.Database(inventory).write(data)
method = bd.Method(("Illustrative", "Contribution rank"))
method.register(unit="kg eq")
method.write([((biosphere, name), 1) for name in names])
bd.calculation_setups["Compare contributions"] = {
    "inv": [{(inventory, "First"): 1}, {(inventory, "Second"): 1}],
    "ia": [method.name],
}
bd.calculation_setups.serialize()
"""
    completed = subprocess.run([sys.executable, "-c", fixture], env=env, capture_output=True, text=True, timeout=40)
    assert completed.returncode == 0, completed.stderr

    with running_preview(env, log) as url:
        context = select_project(url)
        job = complete_job(url, "/api/calculation", {**context, "setup": "Compare contributions"})
        assert [case["score"] for case in job["result"]["scores"]] == pytest.approx([25, 6])
        for kind, suffix in (("process", "supplier"), ("elementary", "flow")):
            query = urlencode({"id": job["id"], "kind": kind, "compare": "reference", "limitType": "number", "limit": 4})
            with browser_request(url, f"/api/results/compare-contributions?{query}") as reply:
                comparison = json.load(reply)
            rows = comparison["rows"]
            ordered = [f"{name} {suffix}" for name in ("One-off", "Steady", "Peak", "Avoided")]
            assert [row[0] for row in rows[3:]] == ordered
            assert [row[-2:] for row in rows[3:]] == [[9, 0], [8, 8], [10, 1], [-2, -3]]
            plot = comparison["plot"]
            assert [name.split(" | ", 1)[0] for name in plot["series"][:-2]] == ordered
            assert plot["values"] == [[9, 8, 10, -2, 0, 0], [0, 8, 1, -3, 0, 0]]
            for extension, delimiter in (("csv", ","), ("tsv", "\t")):
                with browser_request(url, f"/api/results/compare-contributions/{extension}?{query}") as reply:
                    headers, *exported = csv.reader(StringIO(reply.read().decode()), delimiter=delimiter)
                assert headers == comparison["headers"]
                assert [row[0] for row in exported[3:]] == ordered
                assert [[float(amount) for amount in row[-2:]] for row in exported[3:]] == [row[-2:] for row in rows[3:]]
            with browser_request(url, f"/api/results/compare-contributions/xlsx?{query}") as reply:
                workbook = load_workbook(BytesIO(reply.read()), read_only=True)
            try:
                headers, *exported = workbook.active.values
                assert list(headers) == comparison["headers"]
                assert [row[0] for row in exported[3:]] == ordered
                assert [list(row[-2:]) for row in exported[3:]] == [row[-2:] for row in rows[3:]]
            finally:
                workbook.close()
            with browser_request(url, "/api/results/compare-contributions?" + urlencode({
                "id": job["id"], "kind": kind, "compare": "reference", "limitType": "number", "limit": 2,
            })) as reply:
                limited = json.load(reply)
            assert [row[0] for row in limited["rows"][3:]] == [ordered[2], ordered[0], ordered[1], ordered[3]]
            assert limited["plot"]["values"] == [[10, 9, 0, 0, 8, -2], [0, 0, 8, -3, 1, 0]]


def test_inventory_and_contribution_tables_match_the_calculated_scores(browser_session):
    from openpyxl import load_workbook

    url, _ = browser_session
    with browser_request(url, "/api/project", {"name": "Alpine materials"}):
        pass
    with browser_request(url, "/api/calculation", {"project": "Alpine materials", "setup": "Quarry assessment"}) as reply:
        started = json.load(reply)
    job = wait_for_job(url, started["id"])
    assert job["state"] == "complete", job["error"]

    def result(kind, **values):
        query = urlencode({"id": job["id"], "kind": kind, **values})
        with browser_request(url, f"/api/results/table?{query}") as reply:
            return json.load(reply)

    [dust] = result("inventory", q="mineral dust")["rows"]
    assert (dust["name"], dust["unit"], dust["value"]) == ("Mineral dust", "kilogram", pytest.approx(3))
    [emission] = result("elementary")["rows"]
    assert emission["id"] == dust["id"] and emission["unit"] == "kg eq" and emission["value"] == pytest.approx(6)
    [group] = result("process", group="database", cutoff=100)["rows"]
    assert group["name"] == "inventory" and group["value"] == pytest.approx(6)
    query = urlencode({"id": job["id"], "kind": "process", "q": "stone quarry"})
    with browser_request(url, f"/api/results/csv?{query}") as reply:
        [row] = list(csv.DictReader(StringIO(reply.read().decode())))
    assert row["name"] == "Stone quarry" and float(row["value"]) == pytest.approx(6)

    [relative] = result("process", q="stone quarry", values="relative")["rows"]
    assert (relative["value"], relative["unit"]) == (100, "%")
    selection = urlencode({"id": job["id"], "kind": "process", "q": "stone quarry", "values": "relative"})
    with browser_request(url, f"/api/results/csv?{selection}") as reply:
        [share] = list(csv.DictReader(StringIO(reply.read().decode())))
    assert share == {**row, "value": "100.0", "unit": "%"}
    with browser_request(url, f"/api/results/xlsx?{selection}") as reply:
        workbook = load_workbook(BytesIO(reply.read()), read_only=True)
    try:
        headers, line = list(workbook.active.values)
        assert tuple(headers) == tuple(share)
        exported = dict(zip(headers, line, strict=True))
        assert exported == {key: relative[key] or None for key in headers}
    finally:
        workbook.close()


def test_inventory_compares_reference_flows_and_filters_coverage_and_zeros(browser_session):
    from openpyxl import load_workbook

    url, _ = browser_session
    context = select_project(url)
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [quarry] = json.load(reply)["activities"]
    with browser_request(url, "/api/activity/manage", {
        **context, "operation": "create", "type": "process", "name": "Gravel supplier",
        "database": "inventory", "unit": "kilogram",
    }) as reply:
        supplier = json.load(reply)

    def link(provider, kind, amount):
        with browser_request(url, "/api/flow/manage", {
            **context, "operation": "create", "activity": quarry["id"], "provider": provider["id"],
            "type": kind, "amount": amount,
        }):
            pass

    link(supplier, "technosphere", 0.25)
    for name, amount in [("Uncharacterized emission", 2), ("Unused emission", 0)]:
        with browser_request(url, "/api/activity/manage", {
            **context, "operation": "create", "type": "emission", "name": name,
            "database": "inventory", "categories": ["air"], "unit": "kilogram",
        }) as reply:
            provider = json.load(reply)
        link(provider, "biosphere", amount)

    setup = {**context, "name": "Signed inventory comparison"}
    for action in [
        {"operation": "create", "entries": [{"id": quarry["id"], "amount": 2}]},
        {"operation": "add", "kind": "inv", "entries": [{"id": quarry["id"], "amount": -2}]},
        {"operation": "add", "kind": "ia", "category": ["Illustrative", "Air emissions"]},
    ]:
        with browser_request(url, "/api/calculation/setup", {**setup, **action}):
            pass
    job = complete_job(url, "/api/calculation", {**context, "setup": setup["name"]})

    def report(**options):
        query = urlencode({"id": job["id"], **options})
        with browser_request(url, f"/api/results/inventory?{query}") as reply:
            data = json.load(reply)
        return data["headings"], {row["name"]: row["values"] for row in data["rows"]}

    headings, rows = report()
    assert headings[-2:] == [score["referenceFlow"] for score in job["result"]["scores"]]
    assert rows == {"Mineral dust": [3, -3], "Uncharacterized emission": [4, -4], "Unused emission": [0, 0]}
    assert report(coverage="with")[1] == {"Mineral dust": [3, -3]}
    assert report(coverage="without", hideZeros="true")[1] == {"Uncharacterized emission": [4, -4]}
    assert report(inventory="technosphere")[1] == {"Gravel supplier": [0.5, -0.5], "Stone quarry": [2, -2]}

    query = urlencode({"id": job["id"], "q": "uncharacterized air", "hideZeros": "true"})
    with browser_request(url, f"/api/results/inventory/csv?{query}") as reply:
        header, values = list(csv.reader(StringIO(reply.read().decode())))
    assert header == headings and values[0] == "Uncharacterized emission"
    assert [float(value) for value in values[-2:]] == [4, -4]
    with browser_request(url, f"/api/results/inventory/xlsx?{query}") as reply:
        workbook = load_workbook(BytesIO(reply.read()), read_only=True)
    try:
        header, values = list(workbook.active.values)
        assert list(header) == headings and values[-2:] == (4, -4)
    finally:
        workbook.close()

    text = {"column": "name", "match": "all", "conditions": [
        {"operator": "ends-with", "value": "EMISSION"},
        {"operator": "does-not-start-with", "value": "unused"},
    ]}
    amount = {"column": "flow-1", "match": "any", "conditions": [
        {"operator": "between", "value": "-4", "upper": "-3"},
        {"operator": "equals", "value": "0"},
    ]}
    settings = {"match": "all", "columns": [text, amount]}
    assert report(columnFilters=json.dumps(settings))[1] == {"Uncharacterized emission": [4, -4]}
    text["conditions"][0]["caseSensitive"] = True
    assert report(columnFilters=json.dumps(settings))[1] == {}
    settings["match"] = "any"
    settings["columns"][1]["conditions"].pop()
    column_filters = json.dumps(settings)
    sort = json.dumps([{"column": "type", "direction": "asc"}, {"column": "flow-1", "direction": "asc"}])
    _, filtered = report(columnFilters=column_filters, sort=sort)
    assert list(filtered.items()) == [("Uncharacterized emission", [4, -4]), ("Mineral dust", [3, -3])]
    query = urlencode({"id": job["id"], "columnFilters": column_filters, "sort": sort})
    with browser_request(url, f"/api/results/inventory/csv?{query}") as reply:
        assert [row["Name"] for row in csv.DictReader(StringIO(reply.read().decode()))] == list(filtered)
    with browser_request(url, f"/api/results/inventory/xlsx?{query}") as reply:
        workbook = load_workbook(BytesIO(reply.read()), read_only=True)
    try:
        _, *values = workbook.active.values
        assert [(row[0], list(row[-2:])) for row in values] == list(filtered.items())
    finally:
        workbook.close()

    amount["conditions"][0]["upper"] = "-5"
    with pytest.raises(HTTPError) as error:
        report(columnFilters=json.dumps(settings))
    assert "minimum no greater than the maximum" in json.load(error.value)["error"]


def test_contribution_tree_and_sankey_use_saved_calculation_inputs(browser_session):
    from openpyxl import load_workbook

    url, _ = browser_session
    with browser_request(url, "/api/project", {"name": "Alpine materials"}) as reply:
        state = json.load(reply)
    context = {"project": state["project"], "revision": state["revision"]}
    with browser_request(url, "/api/calculation", {**context, "setup": "Quarry assessment"}) as reply:
        started = json.load(reply)
    original = wait_for_job(url, started["id"])
    assert original["state"] == "complete", original["error"]
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [stone] = json.load(reply)["activities"]
    with browser_request(url, f"/api/activity?id={stone['id']}") as reply:
        [flow] = [row for row in json.load(reply)["flows"] if row["type"] == "biosphere"]
    with browser_request(url, "/api/flow", {**context, "activity": stone["id"], "flow": flow["id"], "amount": 10}):
        pass
    for kind in ("tree", "sankey"):
        with browser_request(url, "/api/results/traversal", {**context, "id": original["id"], "case": 0, "kind": kind}) as reply:
            created = json.load(reply)
        job = wait_for_job(url, created["id"])
        assert job["state"] == "complete", job["error"]
        result = job["result"]
        assert result["score"] == pytest.approx(6)
        [process] = result["graph"]["nodes"]
        assert process["name"] == "Stone quarry" and process["activity_id"] == stone["id"]
        assert process["direct_emissions_score"] == pytest.approx(6)
        assert "Stone quarry" in result["csv"]
        export = {**context, "id": job["id"], "nodes": [process["id"]], "selected": process["id"]}
        with browser_request(url, "/api/results/traversal/export", {**export, "format": "csv"}) as reply:
            [row] = list(csv.DictReader(StringIO(reply.read().decode())))
        assert row["Process"] == "Stone quarry" and float(row["Direct impact"]) == pytest.approx(6)
        assert row["Impact unit"] == "kg eq" and row["Selected"] == "True"
        if kind == "tree":
            assert (row["Product"], row["Location"], row["Database"]) == ("stone", "CH", "inventory")
            assert float(row["Direct impact (%)"]) == pytest.approx(100)
            assert (float(row["Flow amount"]), row["Supply unit"]) == (2, "kilogram")
            assert row["Incoming flow"] == ""
        else:
            assert "Flow amount" not in row
        with browser_request(url, "/api/results/traversal/export", {**export, "format": "xlsx"}) as reply:
            workbook = load_workbook(BytesIO(reply.read()), read_only=True)
        try:
            headers, values = list(workbook.active.values)
            output = dict(zip(headers, values, strict=True))
            assert (output["Process"], output["Direct impact"], output["Selected"]) == ("Stone quarry", 6, True)
        finally:
            workbook.close()


def test_monte_carlo_and_sensitivity_use_the_desktop_engines(browser_session):
    from openpyxl import load_workbook

    url, _ = browser_session
    with browser_request(url, "/api/project", {"name": "Alpine materials"}) as reply:
        state = json.load(reply)
    context = {"project": state["project"], "revision": state["revision"]}
    with browser_request(url, "/api/calculation", {**context, "setup": "Quarry assessment"}) as reply:
        source = json.load(reply)
    assert wait_for_job(url, source["id"])["state"] == "complete"
    with browser_request(url, "/api/results/monte-carlo", {**context, "id": source["id"], "iterations": 90,
                         "seed": 17, "biosphere": True}) as reply:
        simulation = json.load(reply)
    simulated = wait_for_job(url, simulation["id"])
    assert simulated["state"] == "complete", simulated["error"]
    [case] = simulated["result"]["cases"]
    assert len(case["samples"]) == 90 and 0.25 < case["sd"] < 0.8
    assert case["mean"] == pytest.approx(6, abs=0.3) and case["unit"] == "kg eq"
    assert simulated["result"]["includes"] == {"technosphere": False, "biosphere": True, "cf": False, "parameters": False}
    with browser_request(url, "/api/jobs") as reply:
        [listed] = [item for item in json.load(reply)["jobs"] if item["id"] == simulation["id"]]
    assert (listed["sourceJob"], listed["iterations"], listed["seed"]) == (source["id"], 90, 17)
    with browser_request(url, "/api/results/analysis-file?" + urlencode({"id": simulation["id"], "format": "csv"})) as reply:
        rows = list(csv.DictReader(StringIO(reply.read().decode())))
    assert len(rows) == 90 and float(rows[0]["Score"]) == pytest.approx(case["samples"][0])

    with browser_request(url, "/api/results/sensitivity", {
        **context, "id": simulation["id"], "case": 0, "biosphereCutoff": 0,
    }) as reply:
        sensitivity = json.load(reply)
    analysis = wait_for_job(url, sensitivity["id"])
    assert analysis["state"] == "complete", analysis["error"]
    assert any("Mineral dust" in str(value) for row in analysis["result"]["rows"] for value in row)
    with browser_request(url, "/api/results/analysis-file?" + urlencode({"id": analysis["id"], "format": "xlsx"})) as reply:
        workbook = load_workbook(BytesIO(reply.read()), read_only=True)
    assert workbook.sheetnames == ["GSA output", "GSA input"]

    one_sample = complete_job(url, "/api/results/monte-carlo", {
        **context, "id": source["id"], "iterations": 1, "seed": 17, "biosphere": True,
    })
    assert one_sample["result"]["cases"][0]["sd"] is None
    with pytest.raises(HTTPError) as error:
        browser_request(url, "/api/results/sensitivity", {**context, "id": one_sample["id"], "case": 0})
    assert error.value.code == 400
    assert "Run at least two Monte Carlo iterations" in json.load(error.value)["error"]


def test_monte_carlo_iteration_exports_follow_the_selected_case(browser_session):
    from openpyxl import load_workbook

    url, _ = browser_session
    context = select_project(url)
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [stone] = json.load(reply)["activities"]
    with browser_request(url, "/api/activities?database=biosphere") as reply:
        [dust] = json.load(reply)["activities"]
    other = ["Illustrative", "Weighted dust"]
    for fields in ({"operation": "create", "unit": "kg weighted"},
                   {"operation": "add-factor", "flow": dust["id"], "amount": 4}):
        with browser_request(url, "/api/impact-category/manage", {**context, "name": other, **fields}):
            pass
    for fields in ({"kind": "inv", "entries": [{"id": stone["id"], "amount": 1}]},
                   {"kind": "ia", "category": other}):
        with browser_request(url, "/api/calculation/setup", {**context, "operation": "add", "name": "Quarry assessment", **fields}):
            pass
    calculation = complete_job(url, "/api/calculation", {**context, "setup": "Quarry assessment"})
    job = complete_job(url, "/api/results/monte-carlo", {**context, "id": calculation["id"], "iterations": 3, "seed": 17})

    def export(**values):
        return browser_request(url, "/api/results/analysis-file?" + urlencode({"id": job["id"], **values}))

    cases = job["result"]["cases"]
    weighted = [item for item in cases if item["categoryIndex"] == 1]
    with export(format="csv", case=1, scope="category") as reply:
        headers, *rows = list(csv.reader(StringIO(reply.read().decode())))
    assert headers == ["Iteration", *(f"{item['reference']} (kg weighted)" for item in weighted)]
    assert rows == [[str(index + 1), *(str(item["samples"][index]) for item in weighted)] for index in range(3)]
    with export(format="xlsx", case=3, scope="reference") as reply:
        workbook = load_workbook(BytesIO(reply.read()), read_only=True)
    try:
        headers, *rows = list(workbook.active.values)
        assert headers == ("Iteration", f"{weighted[1]['reference']} (kg weighted)")
        assert rows == [(index + 1, value) for index, value in enumerate(weighted[1]["samples"])]
    finally:
        workbook.close()
    with export(format="csv") as reply:
        all_rows = list(csv.DictReader(StringIO(reply.read().decode())))
    assert len(all_rows) == 12 and {row["Unit"] for row in all_rows} == {"kg eq", "kg weighted"}
    for case, scope in [("-1", "category"), ("4", "category"), ("bad", "reference"), ("1", "all")]:
        with pytest.raises(HTTPError, match="400"):
            export(format="csv", case=case, scope=scope)


def test_contribution_tree_groups_the_plot_without_merging_visible_process_rows(browser_session):
    url, _ = browser_session
    context = select_project(url)
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [quarry] = json.load(reply)["activities"]
    with browser_request(url, "/api/activities?database=biosphere") as reply:
        [dust] = json.load(reply)["activities"]
    for name, amount in [("First supplier", 0.5), ("Second supplier", 2)]:
        with browser_request(url, "/api/activity/manage", {
            **context, "operation": "create", "type": "process", "name": name, "unit": "kilogram",
            "database": "inventory",
        }) as reply:
            supplier = json.load(reply)
        for activity, provider, kind, quantity in [
            (supplier, dust, "biosphere", 1), (quarry, supplier, "technosphere", amount),
        ]:
            with browser_request(url, "/api/flow/manage", {
                **context, "operation": "create", "activity": activity["id"], "provider": provider["id"],
                "type": kind, "amount": quantity,
            }):
                pass
    calculation = complete_job(url, "/api/calculation", {**context, "setup": "Quarry assessment"})
    traversal = complete_job(url, "/api/results/traversal", {
        **context, "id": calculation["id"], "case": 0, "kind": "tree", "aggregate": "unit",
    })
    result = traversal["result"]
    assert result["score"] == pytest.approx(16)
    processes = {node["name"]: node["id"] for node in result["graph"]["nodes"]}
    assert set(processes) == {"Stone quarry", "First supplier", "Second supplier"}
    for plot in ("groupedGraph", "fullGroupedGraph"):
        [group] = [node for node in result[plot]["nodes"] if node["is_aggregate"]]
        assert group["aggregate_key"] == "kilogram"
        assert set(group["constituent_uids"]) == {processes["First supplier"], processes["Second supplier"]}
        assert group["direct_emissions_score"] == pytest.approx(10)
    with browser_request(url, "/api/results/traversal/export", {
        **context, "id": traversal["id"], "nodes": list(processes.values()),
        "selected": processes["First supplier"], "format": "csv",
    }) as reply:
        rows = {row["Process"]: row for row in csv.DictReader(StringIO(reply.read().decode()))}
    assert set(rows) == set(processes)
    first = rows["First supplier"]
    assert float(first["Incoming flow"]) == pytest.approx(1)
    assert float(first["Direct impact"]) == float(first["Cumulative impact"]) == pytest.approx(2)
    assert float(first["Path impact (%)"]) == pytest.approx(12.5)
    desktop = {row["Process"]: row for row in csv.DictReader(StringIO(result["csv"]))}
    for process, row in rows.items():
        for field in ("Product", "Location", "Database"):
            assert row[field] == desktop[process][field]
        for field in ("Flow amount", "Direct impact (%)"):
            assert float(row[field]) == pytest.approx(float(desktop[process][field]))
        assert row["Supply unit"] == desktop[process]["Unit"]
    assert first["Selected"] == "True"


def test_circular_supply_keeps_tree_visits_and_unique_sankey_processes(browser_session):
    url, _ = browser_session
    context = select_project(url)
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [quarry] = json.load(reply)["activities"]
    with browser_request(url, "/api/activities?database=biosphere") as reply:
        [dust] = json.load(reply)["activities"]
    with browser_request(url, "/api/activity/manage", {
        **context, "operation": "create", "type": "process", "name": "Recycling supplier",
        "database": "inventory",
    }) as reply:
        recycler = json.load(reply)
    for activity, provider, kind, amount in [
        (quarry, recycler, "technosphere", 0.5), (recycler, quarry, "technosphere", 0.25),
        (recycler, dust, "biosphere", 1),
    ]:
        with browser_request(url, "/api/flow/manage", {
            **context, "operation": "create", "activity": activity["id"], "provider": provider["id"],
            "type": kind, "amount": amount,
        }):
            pass
    calculation = complete_job(url, "/api/calculation", {**context, "setup": "Quarry assessment"})
    [score] = calculation["result"]["scores"]
    assert score["score"] == pytest.approx(64 / 7)
    graphs = {}
    for kind in ("tree", "sankey"):
        result = complete_job(url, "/api/results/traversal", {
            **context, "id": calculation["id"], "case": 0, "kind": kind, "mode": "all", "cutoff": 0.001,
        })["result"]
        assert result["score"] == pytest.approx(64 / 7)
        assert result["options"] == {"cutoff": 0.1, "mode": "all", "target": 2, "color": "direct", "aggregate": ""}
        graphs[kind] = result["all"]
    tree_ids = [item["activity_id"] for item in graphs["tree"]["nodes"] if item.get("activity_id")]
    sankey_nodes = {item["activity_id"]: item["id"] for item in graphs["sankey"]["nodes"] if item.get("activity_id")}
    assert len(tree_ids) > len(set(tree_ids)) == 2
    assert len(sankey_nodes) == len(graphs["sankey"]["nodes"]) == 2
    linked = {(edge["source_id"], edge["target_id"]): edge for edge in graphs["sankey"]["edges"]}
    quarry_id, recycler_id = sankey_nodes[quarry["id"]], sankey_nodes[recycler["id"]]
    assert linked[recycler_id, quarry_id]["amount"] == pytest.approx(1)
    assert linked[quarry_id, recycler_id]["amount"] == pytest.approx(0.25)
    assert "Flow amount: 0.2500 kilogram" in linked[quarry_id, recycler_id]["tooltip"]
    direct = {item["name"]: item["direct_emissions_score"] for item in graphs["sankey"]["nodes"]}
    assert direct == pytest.approx({"Stone quarry": 48 / 7, "Recycling supplier": 16 / 7})

    settings = {**context, "id": calculation["id"], "case": 0}
    for kind, initial_names in (("tree", {"Stone quarry"}), ("sankey", {"Stone quarry", "Recycling supplier"})):
        startup = complete_job(url, "/api/results/traversal", {**settings, "kind": kind, "initial": True})["result"]
        assert startup["options"]["target"] == 3
        assert {node["name"] for node in startup["graph"]["nodes"]} == initial_names
        for threshold, expected in ((30, {"Stone quarry", "Recycling supplier"}), (35, {"Stone quarry"})):
            filtered = complete_job(url, "/api/results/traversal", {
                **settings, "kind": kind, "mode": "path", "target": threshold,
            })["result"]
            assert {node["name"] for node in filtered["graph"]["nodes"]} == expected
    for kind, expected in (
        ("tree", {"Stone quarry", "Recycling supplier"}),
        ("sankey", {"Stone quarry"}),
    ):
        adjusted = complete_job(url, "/api/results/traversal", {
            **settings, "kind": kind, "mode": "cumulative", "target": 70,
        })["result"]
        assert {node["name"] for node in adjusted["graph"]["nodes"]} == expected
        if kind == "sankey":
            assert adjusted["stats"]["shown_cov"] == pytest.approx(0.75)
    for mode, target in (("tier", 0), ("tier", 1.25), ("path", 0), ("path", 101), ("cumulative", 100)):
        with pytest.raises(HTTPError, match="400"):
            browser_request(url, "/api/results/traversal", {
                **settings, "kind": "tree", "mode": mode, "target": target,
            })


def test_stop_traversal_preserves_the_calculated_graph(browser_session):
    url, env = browser_session
    context = select_project(url)
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [quarry] = json.load(reply)["activities"]
    with browser_request(url, "/api/activities?database=biosphere") as reply:
        [dust] = json.load(reply)["activities"]
    with browser_request(url, "/api/activity/manage", {
        **context, "operation": "create", "type": "process", "name": "Gravel supplier", "database": "inventory",
    }) as reply:
        supplier = json.load(reply)
    for consumer, provider, kind in ((quarry, supplier, "technosphere"), (supplier, dust, "biosphere")):
        with browser_request(url, "/api/flow/manage", {
            **context, "operation": "create", "activity": consumer["id"], "provider": provider["id"],
            "type": kind, "amount": 1,
        }):
            pass
    calculation = complete_job(url, "/api/calculation", {**context, "setup": "Quarry assessment"})

    gate = Path(env["ACTIVITY_HUB_TEST_JOB_GATE"])
    visit_gate = gate.with_name("hold-first-visit")
    visit_ready = gate.with_name("first-visit-ready")
    # Pause an isolated worker after the demand visit has created a genuine graph.
    with gate.with_name("sitecustomize.py").open("a", encoding="utf-8") as guard:
        guard.write(
            "\n    visit_gate = gate.with_name('hold-first-visit')\n"
            "    if visit_gate.exists():\n"
            "        import bw2data\n"
            "        from activity_browser.bwutils.graph_traversal.engine import StoppableTraversal\n"
            "        original = StoppableTraversal.exceeded_calculation_count.fget\n"
            "        def wait_after_demand(traversal):\n"
            "            if len(traversal.nodes) > 1 and visit_gate.exists():\n"
            "                gate.with_name('first-visit-ready').touch()\n"
            "                while visit_gate.exists(): time.sleep(0.05)\n"
            "            return original(traversal)\n"
            "        StoppableTraversal.exceeded_calculation_count = property(wait_after_demand)\n"
        )
    values = {**context, "id": calculation["id"], "case": 0, "mode": "all"}
    for kind in ("tree", "sankey"):
        values["kind"] = kind
        full = complete_job(url, "/api/results/traversal", values)["result"]
        assert not full["partial"]
        assert {node["name"] for node in full["graph"]["nodes"]} == {"Stone quarry", "Gravel supplier"}
        visit_gate.touch()
        try:
            with browser_request(url, "/api/results/traversal", values) as reply:
                identifier = json.load(reply)["id"]
            deadline = time.monotonic() + 20
            while not visit_ready.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            assert visit_ready.exists(), "Traversal worker did not reach the first calculated visit."
            with browser_request(url, "/api/job/cancel", {"id": identifier}) as reply:
                assert json.load(reply)["state"] == "running"
        finally:
            visit_gate.unlink(missing_ok=True)
            visit_ready.unlink(missing_ok=True)
        stopped = wait_for_job(url, identifier)
        assert stopped["state"] == "complete" and stopped["partial"]
        result = stopped["result"]
        assert result["partial"] and result["score"] == full["score"]
        [demand] = result["graph"]["nodes"]
        assert demand["name"] == "Stone quarry"
        assert result["graph"]["nodes"] == result["all"]["nodes"]
        with browser_request(url, "/api/results/traversal/export", {
            **context, "id": identifier, "format": "csv", "nodes": [demand["id"]],
        }) as reply:
            [row] = list(csv.DictReader(StringIO(reply.read().decode())))
        assert row["Process"] == "Stone quarry"

    gate.touch()
    try:
        with browser_request(url, "/api/results/traversal", values) as reply:
            identifier = json.load(reply)["id"]
        with browser_request(url, "/api/job/cancel", {"id": identifier}) as reply:
            assert json.load(reply)["state"] == "running"
    finally:
        gate.unlink(missing_ok=True)
    cancelled = wait_for_job(url, identifier)
    assert cancelled["state"] == "cancelled"
    assert "result" not in cancelled


def test_traversal_expands_one_branch_on_the_original_calculation(browser_session):
    url, _ = browser_session
    context = select_project(url)
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [quarry] = json.load(reply)["activities"]
    with browser_request(url, "/api/activities?database=biosphere") as reply:
        [dust] = json.load(reply)["activities"]
    processes = {}
    for name in ("Gravel supplier", "Electricity provider"):
        with browser_request(url, "/api/activity/manage", {
            **context, "operation": "create", "type": "process", "name": name, "database": "inventory",
        }) as reply:
            processes[name] = json.load(reply)
    supplier, electricity = processes.values()
    for consumer, provider, kind in ((quarry, supplier, "technosphere"),
                                     (supplier, electricity, "technosphere"),
                                     (electricity, dust, "biosphere")):
        with browser_request(url, "/api/flow/manage", {
            **context, "operation": "create", "activity": consumer["id"], "provider": provider["id"],
            "type": kind, "amount": 1,
        }):
            pass
    original = complete_job(url, "/api/calculation", {**context, "setup": "Quarry assessment"})

    def names(job, graph):
        return {node["name"]: node["id"] for node in job["result"][graph]["nodes"]}

    def expand(values, job, name):
        shown = names(job, "graph")
        return complete_job(url, "/api/results/traversal", {
            **values, "prior": job["id"], "branch": shown[name], "visible": list(shown.values()),
        })

    with browser_request(url, f"/api/activity?id={electricity['id']}") as reply:
        [emission] = [flow for flow in json.load(reply)["flows"] if flow["type"] == "biosphere"]
    with browser_request(url, "/api/flow", {
        **context, "activity": electricity["id"], "flow": emission["id"], "amount": 5,
    }):
        pass

    for kind in ("tree", "sankey"):
        values = {**context, "id": original["id"], "case": 0, "kind": kind, "target": 1}
        startup = complete_job(url, "/api/results/traversal", {**values, "initial": True, "target": int(kind == "tree")})
        assert set(names(startup, "graph")) == {"Stone quarry"}
        expected = {"Stone quarry", "Gravel supplier"} if kind == "tree" else {"Stone quarry"}
        assert set(names(startup, "all")) == expected
        with pytest.raises(HTTPError, match="400"):
            browser_request(url, "/api/results/traversal", {
                **values, "prior": startup["id"], "branch": 999, "visible": [999],
            })
        one_hop = expand(values, startup, "Stone quarry")
        assert set(names(one_hop, "all")) == set(names(one_hop, "graph")) == {"Stone quarry", "Gravel supplier"}
        two_hops = expand(values, one_hop, "Gravel supplier")
        assert set(names(two_hops, "graph")) == {"Stone quarry", "Gravel supplier", "Electricity provider"}
        assert two_hops["result"]["score"] == pytest.approx(10)
        assert two_hops["result"]["adjusted"] == [names(two_hops, "all")["Stone quarry"]]
        assert names(two_hops, "graph")["Stone quarry"] == names(startup, "graph")["Stone quarry"]
        with browser_request(url, f"/api/job?id={startup['id']}") as reply:
            assert set(names(json.load(reply), "all")) == expected

        shallower = complete_job(url, "/api/results/traversal", {**values, "prior": two_hops["id"]})
        assert set(names(shallower, "graph")) == {"Stone quarry", "Gravel supplier"}
        assert set(names(shallower, "all")) == set(names(two_hops, "all"))
        recalculated = complete_job(url, "/api/results/traversal", {
            **values, "prior": two_hops["id"], "cutoff": 0.01,
        })
        assert set(names(recalculated, "all")) == {"Stone quarry", "Gravel supplier"}


def select_project(url, name="Alpine materials"):
    with browser_request(url, "/api/project", {"name": name}) as reply:
        state = json.load(reply)
    return {key: state[key] for key in ("project", "revision")}


def complete_job(url, path, payload=None, *, upload=None):
    with browser_request(url, path, payload, upload=upload) as reply:
        started = json.load(reply)
    job = wait_for_job(url, started["id"])
    assert job["state"] == "complete", job["error"]
    return job


def project_backup_fixture(url, context):
    job = complete_job(url, "/api/project/backup", context)
    query = urlencode({**context, "id": job["id"]})
    with browser_request(url, f"/api/project/backup/file?{query}") as reply:
        return reply.read()


def finish_project_restore(url, context, job, **options):
    with browser_request(url, "/api/project/restore/finish", {**context, "id": job["id"], **options}) as reply:
        return json.load(reply)


def restore_project_fixture(url, context, name, archive, *, activate=True):
    query = urlencode({**context, "name": name})
    job = complete_job(url, f"/api/project/restore/job?{query}", upload=archive)
    return finish_project_restore(url, context, job, activate=activate)


def inventory_export_fixture(url, context, extension, databases, **options):
    job = complete_job(url, "/api/database/export/job", {
        **context, "format": extension, "databases": databases, **options,
    })
    return browser_request(url, "/api/database/export/job-file?" + urlencode({**context, "id": job["id"]}))


def inventory_upload_fixture(url, context, extension, archive):
    query = urlencode({**context, "format": extension})
    return complete_job(url, f"/api/database/import/upload-job?{query}", upload=archive)["result"]["report"]


@pytest.mark.skipif(find_spec("edges") is None, reason="edges is unavailable for this interpreter")
def test_edges_reopens_original_assessment_and_relinks_by_digest(browser_session):
    url, env = browser_session
    context = select_project(url)
    readiness = complete_job(url, "/api/workspace/probe", {"tool": "edges"})
    assert readiness["result"]["version"] and readiness["result"]["methods"]
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [quarry] = json.load(reply)["activities"]
    with browser_request(url, "/api/activity/manage", {
        **context, "operation": "copy", "id": quarry["id"], "destination": "inventory",
    }) as reply:
        quarry_copy = json.load(reply)
    with browser_request(url, "/api/activity/manage", {
        **context, "operation": "edit", "id": quarry_copy["id"], "name": "Quarry in France", "location": "FR",
    }):
        pass
    setup = {**context, "name": "Quarry handoff"}
    entries = [{"id": quarry["id"], "amount": 2}, {"id": quarry_copy["id"], "amount": 3}]
    with browser_request(url, "/api/calculation/setup", {**setup, "operation": "create", "entries": entries}):
        pass
    with browser_request(url, "/api/calculation/setup", {**setup, "operation": "add", "kind": "inv", "entries": [entries[1]]}) as reply:
        setup_state = json.load(reply)
    capture_request = {**context, "setup": setup["name"], "version": setup_state["version"]}
    with browser_request(url, "/api/workspace/edges/capture", capture_request) as reply:
        capture = json.load(reply)
    assert [[entry["amount"] for entry in row["entries"]] for row in capture["rows"]] == [[2, 3], [3]]
    with browser_request(url, "/api/calculation/setup", {
        **setup, "operation": "edit", "kind": "inv", "row": 0,
        "entries": [{"id": quarry["id"], "amount": 100}],
    }):
        pass
    with pytest.raises(HTTPError, match="409"):
        browser_request(url, "/api/workspace/edges/capture", capture_request)
    lookup = urlencode({**context, "id": capture["id"]})
    with browser_request(url, f"/api/workspace/edges/capture?{lookup}") as reply:
        assert json.load(reply) == capture
    outside = select_project(url, "Archive")
    lookup_outside = urlencode({**outside, "id": capture["id"]})
    with pytest.raises(HTTPError, match="400"):
        browser_request(url, f"/api/workspace/edges/capture?{lookup_outside}")
    with pytest.raises(HTTPError, match="400"):
        browser_request(url, "/api/workspace/edges", {**outside, "handoff": capture["id"], "rows": [0], "reviewed": True})
    context = select_project(url)
    with pytest.raises(HTTPError, match="400"):
        browser_request(url, "/api/workspace/edges", {**context, "handoff": capture["id"], "rows": [0, 99], "reviewed": True})
    method = {"name": "Regionalized dust", "unit": "kg equivalent", "strategies": ["map_exchanges"],
              "exchanges": [{"supplier": {"name": "Mineral dust", "operator": "equals", "matrix": "biosphere"},
                             "consumer": {"location": "CH", "matrix": "technosphere"}, "value": 8}]}
    query = urlencode({**context, "handoff": capture["id"], "rows": "[0,1]", "reviewed": "true", "filename": "dust.json"})
    job = complete_job(url, f"/api/workspace/edges/upload?{query}", upload=json.dumps(method).encode())
    composite, unmatched = job["result"]["results"]
    assert composite["score"] == pytest.approx(24) and composite["unit"] == "kg equivalent"
    audit = composite["geographicAudit"]
    by_location = {audit["nodes"][consumer]["location"]: (factor, impact)
                   for _, consumer, _, factor, impact, _ in audit["inventory"]}
    assert by_location == {"CH": (8, 24), "FR": (None, None)}
    assert job["result"]["defaultGeography"] == "consumer"
    assert unmatched["score"] == 0 and all(row[3] is None for row in unmatched["geographicAudit"]["inventory"])
    assert job["result"]["version"] == readiness["result"]["version"]
    identifier = job["result"]["output"]
    report_query = urlencode({**context, "id": identifier})
    with browser_request(url, f"/api/output?{report_query}") as reply:
        reopened = json.load(reply)
    assert (reopened["project"], reopened["workspace"], reopened["kind"], reopened["version"]) == (
        context["project"], "edges", "Regionalized assessment", readiness["result"]["version"],
    )
    assert [entry["amount"] for entry in reopened["provenance"]["Reference flows"][0]["entries"]] == [2, 3]
    assert reopened["result"]["results"] == job["result"]["results"]
    stale_query = urlencode({**context, "id": identifier, "revision": context["revision"] - 1})
    with pytest.raises(HTTPError, match="409"):
        browser_request(url, f"/api/output?{stale_query}")
    artifact, = Path(env["BRIGHTWAY2_DIR"]).glob("*/activity_browser/workspace_outputs/results/*.json")
    original = artifact.read_bytes()
    artifact.rename(artifact.with_suffix(".moved"))
    with browser_request(url, "/api/outputs") as reply:
        assert next(item for item in json.load(reply)["outputs"] if item["id"] == identifier)["missing"]
    relink = f"/api/output/relink?{urlencode({**context, 'id': identifier})}"
    with pytest.raises(HTTPError) as mismatch:
        browser_request(url, relink, upload=b"{}")
    assert mismatch.value.code == 400
    with browser_request(url, relink, upload=original) as reply:
        assert not next(item for item in json.load(reply)["outputs"] if item["id"] == identifier)["missing"]
    with browser_request(url, f"/api/output?id={identifier}") as reply:
        assert json.load(reply) == reopened
    with browser_request(url, "/api/activity/manage", {
        **context, "operation": "delete", "id": quarry["id"], "confirmed": True,
    }):
        pass
    capture_lookup = urlencode({**context, "id": capture["id"]})
    with browser_request(url, f"/api/workspace/edges/capture?{capture_lookup}") as reply:
        changed = json.load(reply)["rows"]
    assert changed[0]["missingProviderIds"] == [str(quarry["id"])]
    assert changed[0]["entries"] == capture["rows"][0]["entries"]
    assert changed[1] == capture["rows"][1]
    with pytest.raises(HTTPError) as rejected:
        browser_request(url, "/api/workspace/edges", {**context, "handoff": capture["id"], "rows": [0, 1], "reviewed": True})
    with rejected.value as reply:
        assert reply.code == 409 and json.load(reply)["code"] == "edges-unresolved-providers"
    remaining = urlencode({**context, "handoff": capture["id"], "rows": "[1]", "reviewed": "true", "filename": "dust.json"})
    valid = complete_job(url, f"/api/workspace/edges/upload?{remaining}", upload=json.dumps(method).encode())
    assert [result["score"] for result in valid["result"]["results"]] == [unmatched["score"]]


@pytest.mark.skipif(find_spec("edges") is None, reason="edges is unavailable for this interpreter")
def test_edges_runs_one_off_reference_without_saving_a_setup(browser_session):
    url, env = browser_session
    subprocess.run([sys.executable, "-c", """
import bw2data as bd
bd.projects.set_current('Alpine materials')
dust = bd.get_node(key=('biosphere', 'dust'))
dust['location'] = 'DE'
dust.save()
"""], env=env, check=True, capture_output=True, timeout=15)
    context = select_project(url)
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [quarry] = json.load(reply)["activities"]
    with browser_request(url, "/api/project") as reply:
        original = json.load(reply)["setups"]
    with browser_request(url, "/api/workspace/edges/capture", {
        **context, "reference": {"id": quarry["id"], "amount": 2},
    }) as reply:
        capture = json.load(reply)
    assert capture["setup"] is None
    [entry] = capture["rows"][0]["entries"]
    assert (entry["id"], entry["amount"], entry["location"]) == (str(quarry["id"]), 2, "CH")
    factor = 3.5e-16
    method = {"name": "Local dust", "unit": "kg equivalent", "strategies": ["map_exchanges"],
              "exchanges": [{"supplier": {"name": "Mineral dust", "location": "DE", "matrix": "biosphere"},
                             "consumer": {"matrix": "technosphere"}, "value": factor}]}
    query = urlencode({**context, "handoff": capture["id"], "rows": "[0]", "reviewed": "true", "filename": "dust.json"})
    route = f"/api/workspace/edges/upload?{query}"
    content = json.dumps(method).encode()
    gate = Path(env["ACTIVITY_HUB_TEST_JOB_GATE"])
    gate.touch()
    try:
        with browser_request(url, route, upload=content) as reply:
            first = json.load(reply)
        assert first["state"] == "running"
        with browser_request(url, "/api/job/cancel", {"id": first["id"]}):
            pass
        assert wait_for_job(url, first["id"])["state"] == "cancelled"
        with browser_request(url, route, upload=content) as reply:
            second = json.load(reply)
        assert second["state"] == "running"
        select_project(url, "Archive")
    finally:
        gate.unlink()
    job = wait_for_job(url, second["id"])
    assert job["state"] == "complete", job["error"]
    report_address = f"/api/output?id={job['result']['output']}"
    with pytest.raises(HTTPError, match="400"):
        browser_request(url, report_address)
    context = select_project(url)
    [result] = job["result"]["results"]
    assert job["result"]["defaultGeography"] == "supplier"
    [exchange] = result["geographicAudit"]["inventory"]
    supplier = result["geographicAudit"]["nodes"][exchange[0]]
    assert (supplier["location"], supplier["geometry"], supplier["unit"]) == ("DE", "DE", "kilogram")
    assert exchange[3:5] == [factor, 3 * factor]
    assert result["score"] == pytest.approx(3 * factor, abs=0, rel=1e-15)
    with browser_request(url, report_address) as reply:
        assert json.load(reply)["provenance"]["Reference flows"][0]["entries"] == [entry]
    with browser_request(url, "/api/project") as reply:
        assert json.load(reply)["setups"] == original
    with browser_request(url, "/api/activity/manage", {
        **context, "operation": "delete", "id": quarry["id"], "confirmed": True,
    }):
        pass
    capture_lookup = urlencode({**context, "id": capture["id"]})
    with browser_request(url, f"/api/workspace/edges/capture?{capture_lookup}") as reply:
        [row] = json.load(reply)["rows"]
    assert row["missingProviderIds"] == [entry["id"]]
    assert row["error"] == "Captured providers no longer exist (Stone quarry)."
    with browser_request(url, "/api/jobs") as reply:
        before = json.load(reply)["jobs"]
    query = urlencode({**context, "handoff": capture["id"], "rows": "[0]", "reviewed": "true", "filename": "dust.json"})
    with pytest.raises(HTTPError) as rejected:
        browser_request(url, f"/api/workspace/edges/upload?{query}", upload=content)
    with rejected.value as reply:
        assert reply.code == 409 and json.load(reply)["code"] == "edges-unresolved-providers"
    with browser_request(url, "/api/jobs") as reply:
        assert json.load(reply)["jobs"] == before


@pytest.mark.skipif(find_spec("edges") is None, reason="edges is unavailable for this interpreter")
def test_edges_reconciles_weighted_consumer_geography(browser_session):
    url, _ = browser_session
    context = select_project(url)
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [quarry] = json.load(reply)["activities"]
    with browser_request(url, "/api/activity/manage", {**context, "operation": "edit", "id": quarry["id"], "location": "RER"}):
        pass
    with browser_request(url, "/api/workspace/edges/capture", {
        **context, "reference": {"id": quarry["id"], "amount": 2},
    }) as reply:
        capture = json.load(reply)
    method = {"name": "Weighted dust", "unit": "kg equivalent", "strategies": ["map_exchanges", "map_aggregate_locations"],
              "exchanges": [{"supplier": {"name": "Mineral dust", "operator": "equals", "matrix": "biosphere"},
                             "consumer": {"location": country, "matrix": "technosphere"}, "value": factor, "weight": weight}
                            for country, factor, weight in [("FR", 4, 1), ("DE", 8, 3)]]}
    query = urlencode({**context, "handoff": capture["id"], "rows": "[0]", "reviewed": "true", "filename": "weighted.json"})
    job = complete_job(url, f"/api/workspace/edges/upload?{query}", upload=json.dumps(method).encode())
    [result] = job["result"]["results"]
    audit = result["geographicAudit"]
    [(supplier, consumer, amount, factor, impact, split)] = audit["inventory"]
    assert audit["nodes"][consumer]["location"] == "RER" and audit["nodes"][consumer]["geometry"] is None
    assert audit["nodes"][supplier]["unit"] == "kilogram"
    assert (amount, factor, impact, result["score"]) == pytest.approx((3, 7, 21, 21))
    countries = {location: (weighted_factor / share, amount * weighted_factor)
                 for location, _, share, weighted_factor in audit["splits"][split]}
    assert countries == {"FR": (4, 3), "DE": (8, 18)}
    assert sum(impact for _, impact in countries.values()) == pytest.approx(result["score"])


@pytest.mark.skipif(find_spec("edges") is None, reason="edges is unavailable for this interpreter")
def test_edges_retains_supplier_consumer_pairs_and_signed_and_zero_factors(browser_session):
    url, _ = browser_session
    context = select_project(url)
    with browser_request(url, "/api/activities?database=inventory") as reply:
        [quarry] = json.load(reply)["activities"]
    for geography in ("DE", "FR"):
        with browser_request(url, "/api/activity/manage", {
            **context, "operation": "create", "database": "inventory", "type": "process",
            "name": f"Supplier {geography}", "location": geography, "unit": "kilogram",
        }) as reply:
            supplier = json.load(reply)
        with browser_request(url, "/api/flow/manage", {
            **context, "operation": "create", "activity": quarry["id"], "provider": supplier["id"],
            "type": "technosphere", "amount": 2,
        }):
            pass
    with browser_request(url, "/api/workspace/edges/capture", {
        **context, "reference": {"id": quarry["id"], "amount": 1},
    }) as reply:
        capture = json.load(reply)
    method = {"name": "Signed supplier factors", "unit": "kg equivalent", "strategies": ["map_exchanges"],
              "exchanges": [{"supplier": {"name": f"Supplier {country}", "location": country, "matrix": "technosphere"},
                             "consumer": {"matrix": "technosphere"}, "value": factor}
                            for country, factor in [("DE", -3), ("FR", 0)]]}
    query = urlencode({**context, "handoff": capture["id"], "rows": "[0]", "reviewed": "true", "filename": "signed.json"})
    job = complete_job(url, f"/api/workspace/edges/upload?{query}", upload=json.dumps(method).encode())
    [result] = job["result"]["results"]
    assert job["result"]["defaultGeography"] == "supplier"
    audit = result["geographicAudit"]
    nodes = audit["nodes"]
    characterized = {(nodes[supplier]["location"], nodes[consumer]["location"]): (factor, impact)
                     for supplier, consumer, _, factor, impact, _ in audit["inventory"] if factor is not None}
    assert characterized == {("DE", "CH"): (-3, -6), ("FR", "CH"): (0, 0)}
    assert result["score"] == pytest.approx(-6)

    method["domestic_pairs"] = "zero"
    paired = complete_job(url, f"/api/workspace/edges/upload?{query}", upload=json.dumps(method).encode())
    assert paired["result"]["defaultGeography"] == "consumer"


@pytest.mark.skipif(not os.environ.get("AB_TEST_CLIC_BROWSER"), reason="run with the Playwright browser fixture")
def test_clic_catalogue_browser_across_projects_and_restart(preview_environment):
    from runpy import run_path

    from playwright.sync_api import sync_playwright

    env, log = preview_environment
    guard = install_clic_fixture(env)
    env["AB_TEST_CLIC_CATALOGUE_PAGED"] = "1"
    guard.with_name("server-ready").touch()
    with guard.open("a", encoding="utf-8") as stream:
        stream.write("\nif '--web' in sys.argv:\n"
                     "    from activity_browser.bwutils.clic_core import credentials\n"
                     "    credentials.load_token = lambda: ''\n")
    smoke = run_path(str(Path(__file__).resolve().parents[1] / "packaging" / "smoke-web.py"))
    with sync_playwright() as playwright:
        browser = getattr(playwright, os.environ["AB_TEST_CLIC_BROWSER"]).launch()
        try:
            smoke["check_clic_catalogue_redesign"](browser, partial(running_preview, env, log), guard.parent)
        finally:
            browser.close()


def test_clic_resume_review_publish_and_receipt(preview_environment):
    env, log = preview_environment
    keyring_file = log.with_name("fake-keyring")
    with log.with_name("sitecustomize.py").open("a", encoding="utf-8") as stream:
        stream.write(
            "\nif '--web' in sys.argv:\n"
            "    from activity_browser.bwutils.clic_core import credentials\n"
            f"    _fake_keyring = Path({str(keyring_file)!r})\n"
            "    credentials.save_token = lambda token: _fake_keyring.write_text(token, encoding='utf-8')\n"
            "    credentials.load_token = lambda: _fake_keyring.read_text(encoding='utf-8') if _fake_keyring.exists() else ''\n"
            "    credentials.delete_token = lambda: _fake_keyring.unlink(missing_ok=True)\n"
        )
    with running_preview(env, log) as url:
        context = select_project(url, "CLIC fixtures")
        validation = {
            **context, "operation": "validate-background", "technosphere": "ecoinvent-3.10.1-cutoff",
            "biosphere": "clic-biosphere", "ecoinvent_version": "3.10", "system_model": "cutoff",
        }
        with browser_request(url, "/api/workspace/clic", validation) as reply:
            assert json.load(reply)["target"] == {"family": "ecoinvent", "version": "3.10.1", "system_model": "cutoff"}
        for override, field in (({"biosphere": "ecoinvent-3.12-cutoff"}, "biosphere"),
                                ({"ecoinvent_version": "3.11"}, "target"),
                                ({"technosphere": "ecoinvent-3.10-cutoff"}, "technosphere")):
            with browser_request(url, "/api/workspace/clic", {**validation, **override}) as reply:
                invalid = json.load(reply)
                assert "target" not in invalid and invalid["field"] == field and invalid["error"]
        for identifier in (41, 42, 43, 41):
            with browser_request(url, "/api/workspace/clic", {**context, "operation": "compare-version",
                                 "version": {"id": identifier, "token": "excluded fixture field"}}) as reply:
                draft = json.load(reply)
        assert draft["comparison"] == [{"id": identifier} for identifier in (41, 42, 43)]
        assert draft["versions"] == []
        for invalid_id in (False, 0, "44", 44):
            with pytest.raises(HTTPError, match="400"):
                browser_request(url, "/api/workspace/clic", {**context, "operation": "compare-version",
                                "version": {"id": invalid_id}})
        outside = select_project(url, "Alpine materials")
        with browser_request(url, "/api/workspace/clic") as reply:
            assert json.load(reply)["draft"]["comparison"] == []
        with pytest.raises(HTTPError, match="409"):
            browser_request(url, "/api/workspace/clic", {**outside, "revision": outside["revision"] - 1,
                            "operation": "remove-comparison-version", "id": 41})
        context = select_project(url, "CLIC fixtures")
        with browser_request(url, "/api/workspace/clic", {**context, "operation": "remove-comparison-version", "id": 42}) as reply:
            assert json.load(reply)["comparison"] == [{"id": 41}, {"id": 43}]
        with browser_request(url, "/api/workspace/clic", {**context, "operation": "remember-token",
                             "token": " synthetic-token "}) as reply:
            assert json.load(reply) == {"saved": True}
        assert keyring_file.read_text() == "synthetic-token"
    with running_preview(env, log) as url:
        receipt_id, saved = publish_clic_fixture(url, env, use_saved_token=True)
    with running_preview(env, log) as url:
        select_project(url, "CLIC fixtures")
        with browser_request(url, "/api/workspace/clic") as reply:
            assert json.load(reply)["draft"]["comparison"] == [{"id": 41}, {"id": 43}]
        with browser_request(url, f"/api/output?id={receipt_id}") as reply:
            receipt = json.load(reply)
        assert receipt["result"] == saved
        assert (receipt["project"], receipt["workspace"], receipt["kind"]) == ("CLIC fixtures", "CLIC", "Import receipt")
        with browser_request(url, "/api/activities?database=Synthetic+foreground") as reply:
            [published] = json.load(reply)["activities"]
        assert published["name"] == "Synthetic foreground"
        context = select_project(url, "CLIC fixtures")
        with browser_request(url, "/api/workspace/clic", {**context, "operation": "forget-token"}) as reply:
            assert json.load(reply) == {"saved": False}
        with pytest.raises(HTTPError) as error:
            browser_request(url, "/api/workspace/clic", {**context, "operation": "resume", "use_saved_token": True})
        assert json.load(error.value)["error"] == "No saved CLIC token was found in the system credential store."
        assert not keyring_file.exists()


def install_clic_fixture(env):
    guard = Path(env["ACTIVITY_HUB_TEST_JOB_GATE"]).with_name("sitecustomize.py")
    shim = Path(__file__).with_name("fixtures").joinpath("clic_workspace_http.py").resolve()
    with guard.open("a", encoding="utf-8") as stream:
        stream.write(f"\nif os.environ.get('ACTIVITY_HUB_WORKER') == '1':\n"
                     f"    import runpy\n    os.environ['AB_TEST_CLIC_SERVER_READY'] = str(gate.with_name('server-ready'))\n"
                     f"    runpy.run_path({str(shim)!r})\n")
    return guard


def publish_clic_fixture(url, env, *, use_saved_token=False):
    context = select_project(url, "CLIC fixtures")
    guard = install_clic_fixture(env)
    catalogue = complete_job(url, "/api/workspace/clic", {**context, "operation": "catalogue"})
    version = catalogue["result"]["catalogue"]["results"][0]
    assert version["id"] == 42
    assert version["catalogue_metadata"]["Reference product"] == "product"
    filters = {**context, "operation": "catalogue", "field": "location", "query": "CH"}
    by_location = complete_job(url, "/api/workspace/clic", filters)["result"]["catalogue"]
    assert [item["noncommercial"] for item in by_location["results"]] == [False, True]
    empty = complete_job(url, "/api/workspace/clic", {**filters, "query": "FR"})["result"]["catalogue"]
    assert empty["results"] == []
    permitted = complete_job(url, "/api/workspace/clic", {**filters, "exclude_noncommercial": True})
    assert [item["id"] for item in permitted["result"]["catalogue"]["results"]] == [42]
    excluded = complete_job(url, "/api/workspace/clic", {**filters, "column_filters": {"id": ["42", True]}})
    assert [item["id"] for item in excluded["result"]["catalogue"]["results"]] == [43]
    request = {**context, "operation": "export", "versions": [version],
               "technosphere": "ecoinvent-3.12-cutoff", "biosphere": "clic-biosphere",
               "ecoinvent_version": "3.12", "system_model": "cutoff"}
    authentication = {"use_saved_token": True} if use_saved_token else {"token": "synthetic-token"}
    with browser_request(url, "/api/workspace/clic", {**request, **authentication}) as reply:
        started = json.load(reply)
    for _ in range(150):
        with browser_request(url, "/api/workspace/clic") as reply:
            if json.load(reply)["pending"]:
                break
        time.sleep(0.05)
    else:
        pytest.fail(str(wait_for_job(url, started["id"])))
    with browser_request(url, "/api/job/cancel", {"id": started["id"]}) as reply:
        assert json.load(reply)["state"] == "cancelled"
    [pending_file] = Path(env["BRIGHTWAY2_DIR"]).glob("*/activity_browser/clic-pending-exports.json")
    [pending] = json.loads(pending_file.read_text())
    earlier = {**pending, "status_url": pending["status_url"] + "-earlier"}
    pending_file.write_text(json.dumps([earlier, pending]))
    with browser_request(url, "/api/workspace/clic") as reply:
        stale, chosen = json.load(reply)["pending"]
    pending_file.write_text(json.dumps([pending]))
    with pytest.raises(HTTPError, match="400") as removed:
        browser_request(url, "/api/workspace/clic", {**context, "operation": "resume", "pending": stale["id"], **authentication})
    assert "no longer pending" in json.load(removed.value)["error"]
    guard.with_name("server-ready").touch()
    review = complete_job(url, "/api/workspace/clic", {**context, "operation": "resume", "pending": chosen["id"], **authentication})
    assert review["result"]["receipt"]["root_version_ids"] == [42]
    assert not review["result"]["issues"]
    with pytest.raises(HTTPError) as conflict:
        browser_request(url, "/api/workspace/publish", {**context, "id": review["id"], "names": ["ecoinvent-3.12-cutoff"]})
    assert conflict.value.code == 400
    with browser_request(url, "/api/workspace/publish", {**context, "id": review["id"], "names": ["Synthetic foreground"]}) as reply:
        assert json.load(reply)["databases"] == ["Synthetic foreground"]
    with browser_request(url, "/api/outputs") as reply:
        records = json.load(reply)["outputs"]
    receipt = next(item for item in records if item["kind"] == "Import receipt")
    with browser_request(url, f"/api/output?id={receipt['id']}") as reply:
        saved = json.load(reply)["result"]
    assert saved["root_version_ids"] == [42]
    assert saved["destination_database"] == "Synthetic foreground"
    assert saved["completed_at"]
    with browser_request(url, f"/api/job?id={review['id']}") as reply:
        published = json.load(reply)["result"]
        assert published["existing"] == published["publishedDatabase"] == "Synthetic foreground"
    with pytest.raises(HTTPError, match="409") as repeated:
        browser_request(url, "/api/workspace/publish", {**context, "id": review["id"], "names": ["Unintended duplicate"]})
    assert json.load(repeated.value)["code"] == "clic-inventory-already-published"
    with pytest.raises(HTTPError, match="409"):
        browser_request(url, "/api/workspace/publish", {**context, "id": review["id"], "names": ["Unintended duplicate"],
                        "copy_of": "Different inventory"})
    with browser_request(url, "/api/project") as reply:
        assert "Unintended duplicate" not in {database["name"] for database in json.load(reply)["databases"]}
    with browser_request(url, "/api/workspace/publish", {**context, "id": review["id"], "names": ["Intentional separate inventory"],
                         "copy_of": "Synthetic foreground"}) as reply:
        assert json.load(reply)["databases"] == ["Intentional separate inventory"]
    with browser_request(url, f"/api/job?id={review['id']}") as reply:
        assert json.load(reply)["result"]["publishedDatabase"] == "Intentional separate inventory"
    background = request["technosphere"]
    with browser_request(url, "/api/database/manage", {**context, "name": background, "operation": "readonly", "readOnly": False}):
        pass
    with browser_request(url, "/api/activities?" + urlencode({"database": background})) as reply:
        provider, = json.load(reply)["activities"]
    with browser_request(url, "/api/activity/manage", {**context, "operation": "edit", "id": provider["id"],
                         "comment": "Edited the provider of the old CLIC review."}):
        pass
    with browser_request(url, f"/api/job?id={review['id']}") as reply:
        assert json.load(reply)["result"]["backgroundChanged"] is True
    with pytest.raises(HTTPError, match="409") as stale:
        browser_request(url, "/api/workspace/publish", {
            **context, "id": review["id"], "names": ["Stale copy"], "copy_of": "Synthetic foreground",
        })
    assert json.load(stale.value)["code"] == "clic-background-changed"
    return receipt["id"], saved


def package_bytes(path):
    from zipfile import ZIP_DEFLATED, ZipFile

    path = Path(path)
    if path.suffix == ".zip":
        return path.read_bytes()
    directory = path if path.is_dir() else path.parent
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as package:
        for file in directory.rglob("*"):
            if file.is_file():
                package.write(file, file.relative_to(directory).as_posix())
    return buffer.getvalue()


def test_trails_reference_keeps_functional_product_and_processor_identity(browser_session):
    url, _ = browser_session
    context = select_project(url, "Archive")
    with browser_request(url, "/api/activities?database=functional&kind=products") as reply:
        product = next(item for item in json.load(reply)["activities"] if item["name"] == "product - 2")
    with browser_request(url, "/api/calculation/setup", {
        **context, "name": "Functional reference", "operation": "create", "entries": [{"id": product["id"], "amount": 3}],
    }) as reply:
        setup = json.load(reply)
    with browser_request(url, "/api/workspace/trails/reference", {
        **context, "setup": setup["name"], "version": setup["version"], "row": 0, "entry": 0,
    }) as reply:
        reference = json.load(reply)
    assert (reference["name"], reference["reference product"], reference["location"], reference["unit"]) == (
        "process", "product - 2", "first", "megajoule",
    )
    assert reference["key"] == ["functional", "product_2"]


@pytest.mark.skipif(not os.environ.get("AB_TEST_PATHWAYS_BROWSER"), reason="Set AB_TEST_PATHWAYS_BROWSER to a Playwright engine.")
def test_pathways_browser_redesign_and_restart(preview_environment):
    from runpy import run_path

    from playwright.sync_api import sync_playwright

    env, log = preview_environment
    fixture = run_path(str(Path(__file__).with_name("fixtures") / "pathways_package.py"))
    package = log.with_name("pathways-controlled.zip")
    fixture["write_pathways_package"](package)
    smoke = run_path(str(Path(__file__).resolve().parents[1] / "packaging" / "smoke-web.py"))
    with sync_playwright() as playwright:
        browser = getattr(playwright, os.environ["AB_TEST_PATHWAYS_BROWSER"]).launch()
        try:
            smoke["check_pathways_redesign"](
                browser, partial(running_preview, env, log), package, Path(env["ACTIVITY_HUB_TEST_JOB_GATE"]),
            )
        finally:
            browser.close()


@pytest.mark.skipif(find_spec("pathways") is None, reason="Pathways is optional on this Python version.")
def test_pathways_regional_factor_and_unsupported_demand_unit(browser_session, tmp_path):
    from runpy import run_path

    url, _ = browser_session
    context = select_project(url)
    fixture = run_path(str(Path(__file__).with_name("fixtures") / "pathways_package.py"))
    package = tmp_path / "pathways-controlled.zip"
    fixture["write_pathways_package"](package)
    upload = urlencode({**context, "tool": "pathways", "release": "3.11"})
    inspected = complete_job(url, f"/api/workspace/package/upload?{upload}", upload=package.read_bytes())
    aware = ["AWARE 2.0", "Country", "all", "yearly"]
    assert aware in [method["id"] for method in inspected["result"]["edges"]["methods"]]
    result = complete_job(url, "/api/workspace/package/run", {
        **context, "inspection": inspected["id"], "family": "edges", "methods": [aware],
        "models": ["remind"], "pathways": ["Baseline"], "years": [2040], "regions": ["EUR"],
        "variables": ["Electricity supply", "Hydrogen demand"],
    })["result"]
    assert result["assessment"]["status"] == "partial", result["assessment"]["outcomes"]
    computed, skipped = result["assessment"]["outcomes"]
    assert computed["status"] == "computed" and computed["combination"][-1] == "Electricity supply"
    assert skipped["status"] == "skipped" and skipped["combination"][-1] == "Hydrogen demand"
    assert "no conversion from cubic meter to kilogram" in skipped["reason"]
    [report] = result["tables"]
    [score] = [dict(zip(report["columns"], row, strict=True)) for row in report["rows"]]
    # CH water returned from a CPC 011 activity uses the irrigated factor.
    assert score["act_category"] == "011" and score["location"] == "CH"
    assert score["impact"] == pytest.approx(-2.07)


@pytest.mark.parametrize(("workspace", "test_variable", "release"), [
    ("trails", "AB_TEST_TRAILS_PACKAGE", "3.12"),
    ("pathways", "AB_TEST_PATHWAYS_PACKAGE", "3.11"),
])
def test_real_scenario_package_workspaces(browser_session, workspace, test_variable, release):
    location = os.environ.get(test_variable)
    if not location:
        pytest.skip(f"Set {test_variable} to a supported scenario inventory package.")
    archive = package_bytes(location)
    url, env = browser_session
    context = select_project(url)
    other = "pathways" if workspace == "trails" else "trails"
    upload = urlencode({**context, "tool": other, "release": release})
    redirected = complete_job(url, f"/api/workspace/package/upload?{upload}", upload=archive)
    assert redirected["result"]["route_to"].lower() == workspace
    inspected = complete_job(url, "/api/workspace/package", {**context, "tool": workspace, "release": release, "inspection": redirected["id"]})
    summary = inspected["result"]["summary"]
    methods = inspected["result"]["methods"]
    method = next(method for method in methods if "climate change" in str(method).lower())
    payload = {**context, "inspection": inspected["id"], "methods": [method]}
    if workspace == "trails":
        provider = next(item for item in summary["providers"]["2050"] if item["name"] == "transport, passenger car, BEV")
        with browser_request(url, "/api/activities?database=inventory") as reply:
            [quarry] = json.load(reply)["activities"]
        with browser_request(url, "/api/activity/manage", {**context, "database": "inventory", "operation": "create",
            "type": "process", **{key: provider[key] for key in ("name", "reference product", "location", "unit")},
        }) as reply:
            car = json.load(reply)
        with browser_request(url, "/api/calculation/setup", {**context, "name": "Temporal transfer", "operation": "create",
            "entries": [{"id": quarry["id"], "amount": 7}, {"id": car["id"], "amount": 1.25}],
        }) as reply:
            setup = json.load(reply)
        capture = {**context, "setup": setup["name"], "version": setup["version"], "row": 0, "entry": 1}
        with browser_request(url, "/api/workspace/trails/reference", capture) as reply:
            reference = json.load(reply)
        assert (reference["amount"], reference["unit"], reference["key"]) == (1.25, provider["unit"], [car["database"], car["code"]])
        with browser_request(url, "/api/calculation/setup", {**context, "name": "Temporal transfer", "operation": "edit",
            "kind": "inv", "row": 0, "entries": [{"id": car["id"], "amount": 99}],
        }):
            pass
        with pytest.raises(HTTPError, match="409"):
            browser_request(url, "/api/workspace/trails/reference", capture)
        other_context = select_project(url, "Archive")
        wrong_project = urlencode({**other_context, "id": reference["id"]})
        with pytest.raises(HTTPError, match="400"):
            browser_request(url, f"/api/workspace/trails/reference?{wrong_project}")
        context = select_project(url)
        query = urlencode({**context, "id": reference["id"]})
        with browser_request(url, f"/api/workspace/trails/reference?{query}") as reply:
            assert json.load(reply) == reference
        payload.update(context)
        payload.update(year=2050, provider=provider["index"], amount=reference["amount"], reference=reference["id"])
        with pytest.raises(HTTPError, match="400"):
            browser_request(url, "/api/workspace/package/run", payload)
        wrong_provider = next(item for item in summary["providers"]["2050"] if item["unit"] != provider["unit"])
        with pytest.raises(HTTPError, match="400"):
            browser_request(url, "/api/workspace/package/run", {**payload, "reviewed": True, "provider": wrong_provider["index"]})
        payload["reviewed"] = True
    else:
        assert summary["variableUnits"][summary["variables"][0]] == ["kilogram"]
        assert all(row[:3] in summary["scenario_years"] for row in summary["combinations"])
        payload.update(models=summary["models"], pathways=summary["pathways"], years=[2050],
                       regions=[summary["regions"][0]], variables=[summary["variables"][0]])
    result = complete_job(url, "/api/workspace/package/run", payload)["result"]
    for dataset in result["tables"]:
        assert dataset["rows"], dataset["title"]
    with browser_request(url, f"/api/output?id={result['output']}") as reply:
        saved = json.load(reply)
    assert saved["provenance"]["Package SHA-256"] == inspected["result"]["packageDigest"]
    if workspace == "pathways":
        from collections import defaultdict
        from pyarrow import parquet

        edge_method = next(item for item in inspected["result"]["edges"]["methods"]
                           if item["id"] == ["ImpactWorld+ 2.1", "Climate change, short term", "midpoint"])
        with pytest.raises(HTTPError, match="400"):
            browser_request(url, "/api/workspace/package/run", {**payload, "family": "edges"})
        limited = complete_job(url, "/api/workspace/package", {
            **context, "tool": workspace, "release": "3.10.1", "inspection": inspected["id"],
        })
        assert "3.11" in limited["result"]["edges"]["blocker"]
        with pytest.raises(HTTPError, match="400") as rejected:
            browser_request(url, "/api/workspace/package/run", {
                **payload, "inspection": limited["id"], "family": "edges", "methods": [edge_method["id"]],
            })
        assert "verified for ecoinvent 3.11" in json.load(rejected.value)["error"]
        gate = Path(env["ACTIVITY_HUB_TEST_JOB_GATE"])
        gate.touch()
        try:
            with browser_request(url, "/api/workspace/package/run", {
                **payload, "family": "edges", "methods": [edge_method["id"]],
            }) as reply:
                started = json.load(reply)
            select_project(url, "Archive")
        finally:
            gate.unlink(missing_ok=True)
        edge_job = wait_for_job(url, started["id"])
        assert edge_job["state"] == "complete", edge_job["error"]
        edge_result = edge_job["result"]
        with pytest.raises(HTTPError, match="400"):
            browser_request(url, f"/api/output?id={edge_result['output']}")
        context = select_project(url)
        totals = {}
        for family, selected, assessment in (("regular", method, result), ("edges", edge_method["id"], edge_result)):
            with browser_request(url, f"/api/output?id={assessment['output']}") as reply:
                report = json.load(reply)
            details = assessment["assessment"]
            assert details["status"] == "complete", details["outcomes"]
            assert report["result"]["assessment"] == details
            assert report["provenance"]["Package SHA-256"] == inspected["result"]["packageDigest"]
            assert report["provenance"]["methods"] == [selected]
            assert details["family"] == family
            [category] = details["methods"]
            assert category["id"] == selected
            assert category["unit"] == ("kg CO2-Eq" if family == "regular" else "kg CO2 eq (short)")
            assert {(item["combination"][1], item["status"]) for item in details["outcomes"]} == {
                ("Scenario A", "computed"), ("Scenario B", "computed"),
            }
            scores = assessment["tables"][0]
            scenario_column = scores["columns"].index("scenario")
            category_column = scores["columns"].index("impact_category")
            assert {row[category_column] for row in scores["rows"]} == {category["category"]}
            query = urlencode({**context, "id": assessment["parquetOutput"]})
            with browser_request(url, f"/api/output/file?{query}") as reply:
                data = reply.read()
            assert data[:4] == data[-4:] == b"PAR1"
            exported = parquet.read_table(BytesIO(data)).to_pandas()
            assert set(exported["scenario"]) == {"Scenario A", "Scenario B"}
            grouped = defaultdict(float)
            for row in scores["rows"]:
                grouped[row[scenario_column]] += row[-1]
            assert exported.groupby("scenario")["value"].sum().to_dict() == pytest.approx(dict(grouped))
            totals[family] = dict(grouped)
        # In this package the sole elementary flow is fossil CO₂ to air.
        # Both selected climate methods characterize it at 1 per kg.
        assert totals["edges"] == pytest.approx(totals["regular"])
        assert totals["regular"] == pytest.approx({"Scenario A": 1620.253165, "Scenario B": 1645.569620})
    else:
        assert saved["provenance"]["Brightway reference flow"] == {key: value for key, value in reference.items() if key != "id"}
        assert saved["provenance"]["amount"] == 1.25
        assert "transport, passenger car, BEV" in result["assessed"]
        assert result["units"][method]
        inventory = next(table for table in result["tables"] if table["title"] == "Time-resolved inventory")
        assert "kilogram" in {row[inventory["columns"].index("unit")] for row in inventory["rows"]}


def test_pathways_legacy_matrices_keep_indices_and_flip_flags(tmp_path, monkeypatch):
    from activity_browser.bwutils.workspace_scenarios import _legacy_pathways_matrices

    monkeypatch.chdir(tmp_path)
    inputs = tmp_path / "package" / "remind" / "SSP2-NPi" / "2050"
    inputs.mkdir(parents=True)
    index = inputs / "A_matrix_index.csv"
    matrix = inputs / "A_matrix.csv"
    index.write_text("name;reference product;unit;location;index\nSwiss market;electricity;kilowatt hour;CH;0\n")
    matrix.write_text("row;column;value;uncertainty;loc;scale;shape;minimum;maximum;negative;flip;temporal_distribution;temporal_weights\n"
                      "0;1;2;0;2;0;0;0;0;0;0;fixed;1\n1;0;3;0;3;0;0;0;0;0;1;fixed;1\n")

    fixed_index, fixed_matrix = map(Path, _legacy_pathways_matrices([str(index), str(matrix)]))
    assert fixed_index.parts[-4:] == index.parts[-4:]
    assert fixed_index.read_text().splitlines() == ["Swiss market;electricity;kilowatt hour;CH;0"]
    lines = fixed_matrix.read_text().splitlines()
    assert lines[0].split(";")[-1] == "flip"
    assert [line.split(";")[-1] for line in lines[1:]] == ["0", "1"]
    assert "temporal_distribution" in matrix.read_text()
    assert index.read_text().startswith("name;")


def test_premise_setup_copy_preserves_original_and_runs_on_reviewed_provider(browser_session):
    url, _ = browser_session
    context = select_project(url, "Scenario provider fixtures")
    values = {**context, "operation": "review", "setup": "Quarry assessment", "target": "Future inventory"}
    with browser_request(url, "/api/workspace/setup-copy", values) as reply:
        review = json.load(reply)
    [row] = review["rows"]
    assert row["options"][0]["originalBackground"] and row["selected"] == 1
    assert not row["options"][row["selected"]]["originalBackground"]
    copied = {**context, "operation": "copy", "id": review["id"], "name": review["name"]}
    with pytest.raises(HTTPError, match="400"):
        browser_request(url, "/api/workspace/setup-copy", {**copied, "providers": [row["key"]]})
    with browser_request(url, "/api/workspace/setup-copy", {**copied, "providers": [row["options"][1]["key"]]}) as reply:
        assert json.load(reply)["demands"][0]["entries"][0]["database"] == "Future inventory"
    with browser_request(url, f"/api/calculation/setup?{urlencode({'name': 'Quarry assessment'})}") as reply:
        assert json.load(reply)["demands"][0]["entries"][0]["database"] == "inventory"
    result = complete_job(url, "/api/calculation", {**context, "setup": review["name"]})
    assert result["result"]["scores"][0]["score"] == pytest.approx(20)


def test_premise_exports_open_in_their_workspaces_after_service_restart(preview_environment):
    env, log = preview_environment
    iam_folder = log.with_name("iam inputs")
    iam_folder.mkdir()
    env["ACTIVITY_HUB_TEST_IAM_FOLDER"] = str(iam_folder)
    fixtures = {
        "trails": ("AB_TEST_TRAILS_PACKAGE", "ACTIVITY_HUB_TEST_TEMPORAL_ZIP"),
        "pathways": ("AB_TEST_PATHWAYS_PACKAGE", "ACTIVITY_HUB_TEST_PATHWAYS_ZIP"),
    }
    archives = {}
    for tool, (source, target) in fixtures.items():
        if not (location := os.environ.get(source)):
            pytest.skip("Set both external workspace fixture paths for the real consumer run.")
        archives[tool] = package_bytes(location)
        destination = log.with_name(f"{tool}-fixture.zip")
        destination.write_bytes(archives[tool])
        env[target] = str(destination)
    guard = log.with_name("sitecustomize.py")
    stub = Path(__file__).with_name("fixtures").joinpath("web_workspace_runtimes.py").resolve()
    with guard.open("a", encoding="utf-8") as stream:
        stream.write(
            "    import json, runpy\n"
            "    if json.loads(Path(sys.argv[-2]).read_text()).get('tool') == 'premise':\n"
            f"        runpy.run_path({str(stub)!r})\n"
        )
    with running_preview(env, log) as url:
        context = select_project(url)
        arguments = {**context, "source": "inventory", "biosphere": "biosphere", "source_version": "3.11",
                     "model": "remind", "pathway": "SSP2-Base", "system_model": "cutoff", "years": "2020,2050", "iam_folder": str(iam_folder)}
        with pytest.raises(HTTPError, match="400"):
            browser_request(url, "/api/workspace/premise", {**arguments, "operation": "trails", "iam_folder": str(iam_folder / "missing")})
        staged = complete_job(url, "/api/workspace/premise", {**arguments, "operation": "database", "years": "2050"})["result"]
        assert staged["provenance"]["iam_folder"] == str(iam_folder)
        exports = {tool: complete_job(url, "/api/workspace/premise", {**arguments, "operation": tool})["result"]
                   for tool in fixtures}
        assert len({result["output"] for result in exports.values()}) == 2
    with running_preview(env, log) as url:
        context = select_project(url)
        with browser_request(url, "/api/outputs") as reply:
            records = {item["id"]: item for item in json.load(reply)["outputs"]}
        assert any(item["database"] == "inventory" and not item["missing"] for item in records.values())
        for tool, result in exports.items():
            output = result["output"]
            record = records[output]
            assert (record["workspace"].lower(), record["version"]) == (tool, "test-fixture")
            assert record["provenance"]["source_version"] == "3.11"
            assert record["provenance"]["iam_folder"] == str(iam_folder)
            inspected = complete_job(url, "/api/workspace/package", {**context, "tool": tool, "output": output})["result"]
            assert (inspected["tool"], inspected["release"], inspected["sourceOutput"]) == (tool, "3.11", output)
            assert all(inspected["summary"][key] == result["summary"][key] for key in ("models", "pathways", "years"))
            assert 2050 in inspected["summary"]["years"] and inspected["methods"]
            other = "pathways" if tool == "trails" else "trails"
            routed = complete_job(url, "/api/workspace/package", {**context, "tool": other, "output": output})
            assert routed["result"]["route_to"].lower() == tool
            recovered_job = complete_job(url, "/api/workspace/package", {**context, "tool": tool, "inspection": routed["id"]})
            recovered = recovered_job["result"]
            assert recovered["sourceOutput"] == output and recovered["release"] == "3.11"
            assert recovered["packageDigest"] == inspected["packageDigest"]
            method = next(method for method in inspected["methods"] if "climate change" in str(method).lower())
            assessment = {**context, "inspection": recovered_job["id"], "methods": [method]}
            summary = inspected["summary"]
            if tool == "trails":
                provider = next(item for item in summary["providers"]["2050"] if item["name"] == "transport, passenger car, BEV")
                assessment.update(year=2050, provider=provider["index"], amount=1)
            else:
                assessment.update(models=summary["models"], pathways=summary["pathways"], years=[2050],
                                  regions=[summary["regions"][0]], variables=[summary["variables"][0]])
            result = complete_job(url, "/api/workspace/package/run", assessment)["result"]
            with browser_request(url, f"/api/output?id={result['output']}") as reply:
                report = json.load(reply)
            assert report["provenance"]["Source package output"] == output
            assert report["provenance"]["Package SHA-256"] == inspected["packageDigest"]
            assert all(table["rows"] for table in report["result"]["tables"])
        package_output = exports["pathways"]["output"]
        artifact, = Path(env["BRIGHTWAY2_DIR"]).glob("*/activity_browser/workspace_artifacts/*/pathways.zip")
        artifact.rename(artifact.with_suffix(".moved"))
        with browser_request(url, "/api/outputs") as reply:
            assert next(item for item in json.load(reply)["outputs"] if item["id"] == package_output)["missing"]
        relink = f"/api/output/relink?{urlencode({**context, 'id': package_output})}"
        with pytest.raises(HTTPError, match="400"):
            browser_request(url, relink, upload=archives["trails"])
        with browser_request(url, relink, upload=archives["pathways"]) as reply:
            output = next(item for item in json.load(reply)["outputs"] if item["id"] == package_output)
        assert output == records[package_output]
        with browser_request(url, "/api/output/file?" + urlencode({**context, "id": package_output})) as reply:
            assert reply.read() == archives["pathways"]


def test_plugin_preferences_load_compatible_packages_at_startup(preview_environment):
    env, log = preview_environment
    folder = Path(env["ACTIVITY_HUB_TEST_SETTINGS"])
    folder.mkdir(exist_ok=True)
    (folder / "settings.json").write_text(json.dumps({
        "plugins": {"enabled_plugins": ["browser_compatible", "browser_desktop", "browser_legacy",
                                        "browser_missing", "browser_failed"]},
    }))
    for name, content in {
        "browser_compatible": "VALUE = 1\n",
        "browser_desktop": "import qtpy\n",
        "browser_legacy": "import activity_browser.plugins\n",
        "browser_failed": "raise RuntimeError('fixture exception')\n",
    }.items():
        log.with_name(f"{name}.py").write_text(content)
    with log.open("w", encoding="utf-8") as output:
        process = subprocess.Popen(LAUNCH, env=env, stdout=output, stderr=subprocess.STDOUT, text=True)
        try:
            for _ in range(300):
                url = next((line for line in log.read_text().splitlines() if line.startswith("http://")), None)
                if url:
                    break
                if process.poll() is not None:
                    pytest.fail(log.read_text())
                time.sleep(.05)
            else:
                pytest.fail(log.read_text())
            with browser_request(url, "/api/settings") as reply:
                statuses = json.load(reply)["pluginStatus"]
            assert statuses["browser_compatible"] == "Loaded"
            assert "imports Qt" in statuses["browser_desktop"]
            assert "desktop plugin API" in statuses["browser_legacy"]
            assert "Install browser_missing" in statuses["browser_missing"]
            assert "RuntimeError" in statuses["browser_failed"]
        finally:
            process.terminate()
            process.wait(timeout=15)


def test_premise_and_shrecc_staging_publish_to_original_project(browser_session):
    url, env = browser_session
    context = select_project(url)
    guard = Path(env["ACTIVITY_HUB_TEST_JOB_GATE"]).with_name("sitecustomize.py")
    fixture = Path(__file__).with_name("fixtures").joinpath("web_workspace_runtimes.py").resolve()
    with guard.open("a", encoding="utf-8") as stream:
        stream.write(f"    import runpy\n    runpy.run_path({str(fixture)!r})\n")
    premise = {**context, "operation": "database", "source": "inventory", "biosphere": "biosphere",
               "source_version": "3.12", "system_model": "cutoff", "model": "remind", "pathway": "SSP2-Base",
               "years": "2050", "sectors": "electricity"}
    prepared = complete_job(url, "/api/workspace/premise", premise)
    assert prepared["result"]["provenance"]["Source database"] == "inventory"
    assert prepared["result"]["version"] == "test-fixture"
    publish = {**context, "id": prepared["id"], "names": ["inventory"]}
    with pytest.raises(HTTPError, match="400"):
        browser_request(url, "/api/workspace/publish", publish)
    other = select_project(url, "Archive")
    with pytest.raises(HTTPError, match="400"):
        browser_request(url, "/api/workspace/publish", {**publish, **other, "names": ["Future"]})
    context = select_project(url)
    with browser_request(url, "/api/workspace/publish", {**publish, **context, "names": ["Future"]}) as reply:
        assert json.load(reply)["databases"] == ["Future"]
    with browser_request(url, "/api/activities?database=Future") as reply:
        [activity] = json.load(reply)["activities"]
    with browser_request(url, f"/api/activity?id={activity['id']}") as reply:
        flows = {flow["type"]: flow for flow in json.load(reply)["flows"]}
    assert flows["production"]["providerDatabase"] == "Future"
    assert flows["biosphere"]["providerDatabase"] == "biosphere"
    assert flows["biosphere"]["amount"] == pytest.approx(1.5)
    shrecc = {**context, "background": "inventory", "source": "energy_charts", "years": "2030",
              "countries": "CH", "weighting": "flat", "methods": [["Illustrative", "Air emissions"]]}
    hourly = complete_job(url, "/api/workspace/shrecc", {**shrecc, "operation": "hourly"})["result"]
    assert [row[-1] for row in hourly["tables"][0]["rows"]] == [.1, .2]
    with browser_request(url, f"/api/output?id={hourly['output']}") as reply:
        assert json.load(reply)["result"]["units"] == {"Illustrative · Air emissions": "kg eq"}
    for resolution in ("annual", "monthly"):
        pending = complete_job(url, "/api/workspace/shrecc", {
            **shrecc, "operation": "database", "resolution": resolution,
            "source": "tyndp", "scenario": "GA", "climate_year": "2009", "iam": "remind-eu",
        })
        with browser_request(url, "/api/workspace/publish", {
            **context, "id": pending["id"], "names": [resolution],
        }) as reply:
            assert json.load(reply)["databases"] == [resolution]
    with browser_request(url, "/api/outputs") as reply:
        output = {item["database"]: item for item in json.load(reply)["outputs"] if item["database"]}
    assert output["annual"]["provenance"]["Output"] == "SHRECC · annual"
    assert output["monthly"]["provenance"]["Source settings"]["scenario"] == "GA"


def test_real_shrecc_historical_and_prospective_results_and_publication(preview_environment):
    from hashlib import sha256

    if not os.environ.get("AB_TEST_REAL_SHRECC"):
        pytest.skip("Set AB_TEST_REAL_SHRECC with SHRECC 0.2 and UMFPACK or PARDISO available.")
    env, log = preview_environment
    if modules := os.environ.get("AB_TEST_SHRECC_MODULE_PATH"):
        env["PYTHONPATH"] += os.pathsep + modules
    energy = log.with_name("energy")
    script = Path(__file__).with_name("fixtures") / "web_shrecc_project.py"
    completed = subprocess.run([sys.executable, "-B", str(script), str(energy)], env=env, check=False,
                               timeout=40, capture_output=True, text=True)
    assert completed.returncode == 0, completed.stderr
    with running_preview(env, log) as url:
        context = select_project(url, "Electricity verification")
        readiness = complete_job(url, "/api/workspace/probe", {"tool": "shrecc"})["result"]
        assert readiness["version"].split("+", 1)[0] == "0.2.0"
        assert "runtime_note" not in readiness
        values = {**context, "background": "electricity-background", "source": "energy_charts", "years": "2024",
                  "countries": "CH", "weighting": "flat", "methods": [["Verification", "Fixture dust"]],
                  "data_dir": str(energy), "network": False,
                  "start": "2024-01-31T22:00:00", "end": "2024-02-01T00:00:00"}
        for source, year, expected in (("energy_charts", 2024, .5), ("tyndp", 2035, .4)):
            options = {**values, "source": source, "years": str(year), "scenario": "GA", "climate_year": "2009",
                       "iam": "remind-eu", "start": f"{year}-01-31T22:00:00", "end": f"{year}-02-01T00:00:00"}
            result = complete_job(url, "/api/workspace/shrecc", {**options, "operation": "hourly"})["result"]
            [table] = result["tables"]
            assert [row[-1] for row in table["rows"]] == pytest.approx([expected] * 3, abs=1e-7)
            assert all(row[0].startswith(str(year)) for row in table["rows"])
            with browser_request(url, f"/api/output?id={result['output']}") as reply:
                saved = json.load(reply)
            assert saved["version"] == readiness["version"]
            assert saved["result"]["units"] == {"Verification | Fixture dust": "kg eq"}
            assert saved["provenance"]["Source settings"]["source"] == source
        profile = b"time,weight\n2024-01-31T22:00:00,1\n2024-02-01T00:00:00,2\n"
        custom = {**values, "operation": "hourly", "start": "", "end": ""}
        query = urlencode({**context, "options": json.dumps(custom)})
        result = complete_job(url, f"/api/workspace/shrecc/profile?{query}", upload=profile)["result"]
        [table] = result["tables"]
        assert [row[0][:19] for row in table["rows"]] == ["2024-01-31T22:00:00", "2024-02-01T00:00:00"]
        with browser_request(url, f"/api/output?id={result['output']}") as reply:
            assert json.load(reply)["provenance"]["Profile SHA-256"] == sha256(profile).hexdigest()
        for resolution, activities in (("annual", 1), ("monthly", 2)):
            outcome = complete_job(url, "/api/workspace/shrecc", {**values, "operation": "database", "resolution": resolution})
            name = f"Electricity {resolution}"
            with browser_request(url, "/api/workspace/publish", {**context, "id": outcome["id"], "names": [name]}) as reply:
                project = json.load(reply)["project"]
            assert next(db for db in project["databases"] if db["name"] == name)["activities"] == activities
            with browser_request(url, "/api/activities?" + urlencode({"database": name})) as reply:
                foreground = json.load(reply)["activities"]
            assert len(foreground) == activities
            for item in foreground:
                with browser_request(url, f"/api/activity?id={item['id']}") as reply:
                    [exchange] = [row for row in json.load(reply)["flows"] if row["type"] == "technosphere"]
                assert exchange["amount"] == 1 and exchange["providerDatabase"] == "electricity-background"
        with browser_request(url, "/api/outputs") as reply:
            published = {record["database"]: record["version"] for record in json.load(reply)["outputs"]
                         if record["workspace"] == "SHRECC" and record["kind"] == "Database"}
        assert published == dict.fromkeys(("Electricity annual", "Electricity monthly"), readiness["version"])
