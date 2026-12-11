"""Exercise an Activity Hub launcher and its web interface in a browser."""

import argparse
import csv
import json
import math
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import traceback
from contextlib import suppress
from functools import partial
from hashlib import sha256
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO, StringIO
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import ProxyHandler, Request, build_opener
from zipfile import ZipFile

from openpyxl import Workbook, load_workbook
from playwright.sync_api import expect, sync_playwright


RESULT_VIEWS = [
    "Inventory", "LCA scores", "Elementary flow contributions", "Process contributions",
    "Contribution Tree", "Sankey", "Monte Carlo", "Sensitivity Analysis",
]
LOOPBACK_TOKEN = re.compile(r"(http://127\.0\.0\.1:\d+/#)[a-zA-Z0-9_-]+")


def wait_for_service(service, runtime, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if service is not None and service.poll() is not None:
            raise RuntimeError(f"Installed launcher exited with status {service.returncode}")
        for descriptor in runtime.glob("web/*/session.json"):
            session = json.loads(descriptor.read_text(encoding="utf-8"))
            return descriptor, session
        time.sleep(0.2)
    raise TimeoutError("Installed launcher did not start its local web service")


def check_windows_shortcut(binary, root, env, seconds):
    runtime = root / "shortcut-runtime"
    launch = """
    $ErrorActionPreference = 'Stop'
    $desktop = [Environment]::GetFolderPath('DesktopDirectory')
    $path = Join-Path $desktop 'Activity Hub.lnk'
    if (-not (Test-Path -LiteralPath $path)) { throw "Missing desktop shortcut: $path" }
    $shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut($path)
    if ($shortcut.TargetPath -ne $env:ACTIVITY_HUB_SMOKE_BINARY) {
        throw "Unexpected desktop shortcut target: $($shortcut.TargetPath)"
    }
    Start-Process -FilePath $path
    """
    subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", launch],
                   env={**env, "ACTIVITY_HUB_RUNTIME_DIR": str(runtime),
                        "ACTIVITY_HUB_SMOKE_BINARY": str(binary)}, check=True, timeout=seconds)
    descriptor, session = wait_for_service(None, runtime, seconds)
    probe = Request(f"http://127.0.0.1:{session['port']}/api/session",
                    headers={"Authorization": f"Bearer {session['token']}"})
    try:
        with build_opener(ProxyHandler({})).open(probe, timeout=seconds) as response:
            assert json.load(response) == {"application": "Activity Hub"}
    finally:
        assert request_quit(session, seconds)
    deadline = time.monotonic() + seconds
    while descriptor.exists() and time.monotonic() < deadline:
        time.sleep(0.2)
    assert not descriptor.exists(), "The shortcut-launched service did not exit"
    print("The installed Activity Hub desktop shortcut launched the local web service.", flush=True)


def request_quit(session, seconds, *, confirmed=False):
    request = Request(f"http://127.0.0.1:{session['port']}/api/quit",
                      data=json.dumps({"confirmed": confirmed}).encode("utf-8"),
                      headers={"Authorization": f"Bearer {session['token']}", "Content-Type": "application/json"})
    with build_opener(ProxyHandler({})).open(request, timeout=seconds) as response:
        return json.load(response)["quitting"] is True


def stop_failed_service(service, session):
    if session is not None:
        with suppress(OSError, ValueError, KeyError, subprocess.TimeoutExpired):
            if request_quit(session, 5, confirmed=True):
                service.wait(timeout=10)

    if service.poll() is None:
        with suppress(ProcessLookupError):
            if os.name == "posix":
                # AppImage launches the service as a child of its runtime.
                os.killpg(service.pid, signal.SIGTERM)
            else:
                service.terminate()
        service.wait(timeout=20)


def clipboard_value(page, expression):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        value = page.evaluate(expression)
        if value:
            return value
        time.sleep(0.1)
    raise AssertionError("Expected data did not reach the clipboard.")


def check_plot_clipboard(page, chart, copy_label="Copy plot image", *, scope=None):
    expect(chart).to_be_visible()
    width, height = chart.evaluate("""svg => [
        Number(svg.dataset.exportWidth) || svg.viewBox.baseVal.width,
        Number(svg.dataset.exportHeight) || svg.viewBox.baseVal.height
    ]""")
    scale = min(2, 8192 / max(width, height), (16_000_000 / (width * height)) ** 0.5)
    page.evaluate("navigator.clipboard.writeText('Before copying the chart')")
    grouped_action(chart.locator("xpath=ancestor::section[1]") if scope is None else scope,
                   "Export graph" if copy_label == "Copy graph image" else "Export plot", copy_label).click()
    expect(page.locator("#message")).to_have_text(
        "Graph image copied." if copy_label == "Copy graph image" else "Plot image copied."
    )
    picture = clipboard_value(page, """async () => {
        const entries = await navigator.clipboard.read();
        const item = entries.find(entry => entry.types.includes('image/png'));
        if (!item) return false;
        const blob = await item.getType('image/png');
        const image = await createImageBitmap(blob);
        const canvas = document.createElement('canvas');
        const context = canvas.getContext('2d');
        context.drawImage(image, 0, 0);
        return { width: image.width, height: image.height, alpha: context.getImageData(0, 0, 1, 1).data[3] };
    }""")
    expected = {"width": math.ceil(width * scale), "height": math.ceil(height * scale), "alpha": 255}
    assert picture == expected, (chart.get_attribute("aria-label"), picture, expected)


def copy_result_table(page, button_name, expected_notice, *, group, scope=None):
    page.evaluate("navigator.clipboard.writeText('Before copying the table')")
    grouped_action(page if scope is None else scope, group, button_name).click()
    expect(page.locator("#message")).to_have_text(expected_notice)
    copied = clipboard_value(page, """async () => {
        const text = await navigator.clipboard.readText();
        return text.includes('\t') && text;
    }""")
    rows = list(csv.reader(StringIO(copied), delimiter="\t"))
    assert len(rows[0]) > 1 and all(len(row) == len(rows[0]) for row in rows), rows
    return rows


def selected_result_cells(page, trigger):
    page.evaluate("navigator.clipboard.writeText('Before copying selected cells')")
    trigger()
    expect(page.locator("#message")).to_have_text("Selected Results cells copied.")
    copied = clipboard_value(page, """async () => {
        const text = await navigator.clipboard.readText();
        return text !== 'Before copying selected cells' && text;
    }""")
    return list(csv.reader(StringIO(copied), delimiter="\t"))


def download_inventory_result(page, label):
    expect(page.get_by_role("heading", name="Jobs", exact=True)).to_be_visible()
    row = page.get_by_role("row").filter(has=page.get_by_role("cell", name=label, exact=True))
    with page.expect_download() as download:
        row.get_by_role("button", name="Download inventory", exact=True).click()
    return download.value


def check_excel_inventory_preview(page, origin, token, root):
    headers = {"Authorization": f"Bearer {token}"}
    state = page.request.get(f"{origin}/api/project", headers=headers, fail_on_status_code=True).json()
    context = {key: state[key] for key in ("project", "revision")}
    alternative = "Alternative emissions"
    page.request.post(f"{origin}/api/database/manage", headers=headers, fail_on_status_code=True,
                      data={**context, "operation": "create", "name": alternative})
    page.request.post(f"{origin}/api/activity/manage", headers=headers, fail_on_status_code=True,
                      data={**context, "operation": "create", "database": alternative, "type": "emission",
                            "name": "Modelled mineral dust", "unit": "kilogram"})

    open_project_view(page, "Databases")
    page.get_by_role("button", name="Manage databases", exact=True).click()
    page.get_by_role("navigation", name="Database tasks", exact=True).get_by_role("button", name="Export inventory", exact=True).click()
    export = page.locator("section").filter(has=page.get_by_role("heading", name="Export inventory", exact=True))
    export.get_by_label("Databases to export", exact=True).select_option("inventory")
    export.get_by_label("File format", exact=True).select_option("xlsx")
    export.get_by_role("button", name="Start export", exact=True).click()
    download = download_inventory_result(page, "Export inventory to Excel")
    path = root / "review-inventory.xlsx"
    download.save_as(path)
    open_project_view(page, "Databases")
    page.get_by_role("button", name="Manage databases", exact=True).click()
    workbook = load_workbook(path)
    sheet = workbook.active
    heading = next(row[0].row for row in sheet.iter_rows() if row[0].value == "Exchanges")
    sheet.insert_rows(heading)
    sheet.cell(heading, 1, "inventory source note")
    sheet.cell(heading, 2, "Supplier inventory")
    heading += 1
    columns = {cell.value: cell.column for cell in sheet[heading + 1]}
    original = next(row for row in sheet.iter_rows(min_row=heading + 2) if row[columns["type"] - 1].value == "biosphere")
    original[columns["amount"] - 1].value = 2
    sibling = [cell.value for cell in original]
    sibling[columns["amount"] - 1] = 0.25
    insertion = original[0].row + 1
    sheet.insert_rows(insertion)
    for index, value in enumerate(sibling, 1):
        sheet.cell(insertion, index, value)
    note_column = len(columns) + 1
    sheet.cell(heading + 1, note_column, "measurement note")
    sheet.cell(insertion, note_column, "Measured at source")
    workbook.save(path)
    workbook.close()

    tasks = page.get_by_role("navigation", name="Database tasks", exact=True)
    tasks.get_by_role("button", name="Import inventory", exact=True).click()
    area = page.locator("section").filter(has=page.get_by_role("heading", name="Import inventory", exact=True))
    area.get_by_label("Inventory file").set_input_files(path)
    area.get_by_role("button", name="Review file").click()
    expect(area.get_by_role("button", name="Import database")).to_be_disabled()
    tasks.get_by_role("button", name="Create a database", exact=True).click()
    expect(area).to_be_hidden()
    tasks.get_by_role("button", name="Import inventory", exact=True).click()
    area.get_by_text("Preview extracted inventory", exact=True).click()
    details = area.get_by_role("checkbox", name="Additional fields")
    expect(area.get_by_role("columnheader", name="inventory source note")).to_have_count(0)
    details.check()
    expect(area.get_by_role("columnheader", name="inventory source note")).to_be_visible()
    expect(area.get_by_role("cell", name="Supplier inventory", exact=True)).to_be_visible()
    activity_options = open_options(area, "Activity preview table options").locator("..")
    activity_options.get_by_label("Filter Activity column", exact=True).select_option("detail:inventory source note")
    activity_options.get_by_role("searchbox", name="Contains", exact=True).fill("^SUPPLIER")
    activity_options.get_by_role("button", name="Apply filter", exact=True).click()
    activity_options.get_by_label("Group Activities by", exact=True).select_option("location")
    expect(area.get_by_role("button", name="CH", exact=True)).to_be_visible()
    activity_options.get_by_text("Columns", exact=True).click()
    activity_options.get_by_role("checkbox", name="Code", exact=True).uncheck()
    expect(area.get_by_role("columnheader", name="Code", exact=True)).to_have_count(0)
    area.get_by_role("button", name="Preview exchanges for Stone quarry").click()
    rows = area.locator(".inventory-excel-preview").get_by_role("row")
    revised = rows.filter(has=page.get_by_role("cell", name="2", exact=True))
    untouched = rows.filter(has=page.get_by_role("cell", name="0.25", exact=True))
    expect(revised).to_contain_text("Mineral dust · biosphere · dust")
    expect(untouched).to_contain_text("Mineral dust · biosphere · dust")
    expect(area.get_by_role("columnheader", name="scale", exact=True)).to_be_visible()
    expect(revised.get_by_role("cell", name="0.125", exact=True)).to_be_visible()
    expect(untouched.get_by_role("cell", name="Measured at source", exact=True)).to_be_visible()
    revised.get_by_role("checkbox").check()
    area.get_by_role("button", name="Amount", exact=True).click()
    expect(area.get_by_role("columnheader", name="Amount", exact=True)).to_have_attribute("aria-sort", "ascending")
    exchange_options = open_options(area, "Exchange preview table options").locator("..")
    exchange_options.get_by_label("Group exchanges by", exact=True).select_option("type")
    group = area.get_by_role("button", name="biosphere", exact=True)
    expect(group).to_be_visible()
    group.click()
    expect(revised).to_be_hidden()
    group.click()
    expect(revised.get_by_role("checkbox")).to_be_checked()
    column = exchange_options.get_by_label("Filter exchange column", exact=True)
    term = exchange_options.get_by_role("searchbox", name="Contains", exact=True)
    apply = exchange_options.get_by_role("button", name="Apply filter", exact=True)
    column.select_option("type")
    term.fill("^BIOSPHERE$")
    apply.click()
    expect(area.get_by_role("button", name="production", exact=True)).to_have_count(0)
    column.select_option("detail:measurement note")
    term.fill("^MEASURED")
    apply.click()
    expect(revised).to_have_count(0)
    expect(untouched).to_be_visible()
    expect(area.get_by_text("1 selected", exact=True)).to_be_visible()
    area.get_by_role("button", name="Link selected exchanges").click()
    area.get_by_label("Activity name").fill("Modelled mineral dust")
    area.get_by_role("button", name="Find Activities", exact=True).click()
    area.get_by_label("Provider Activity").select_option(label=f"Modelled mineral dust · kilogram · {alternative}")
    area.get_by_role("button", name="Apply provider", exact=True).click()
    expect(area.get_by_text("0 selected", exact=True)).to_be_visible()
    expect(revised).to_have_count(0)
    exchange_options.get_by_role("button", name="Clear filters", exact=True).click()
    expect(revised).to_contain_text(f"Modelled mineral dust · {alternative}")
    expect(revised.get_by_role("cell", name="relinked", exact=True)).to_be_visible()
    expect(revised.get_by_role("cell", name="0.125", exact=True)).to_be_visible()
    expect(untouched).to_contain_text("Mineral dust · biosphere · dust")
    details.uncheck()
    expect(area.get_by_role("columnheader", name="scale", exact=True)).to_have_count(0)
    area.get_by_label("New database name").fill("Reviewed inventory")
    area.get_by_role("button", name="Validate links").click()
    expect(revised.get_by_role("cell", name="relinked", exact=True)).to_be_visible()
    area.get_by_role("button", name="Import database").click()
    expect(page.get_by_role("heading", name="Reviewed inventory", exact=True)).to_be_visible()
    page.get_by_role("button", name="Stone quarry", exact=True).click()
    expect(page.get_by_role("spinbutton", name=re.compile("Modelled mineral dust"))).to_have_value("2")
    expect(page.get_by_role("spinbutton", name=re.compile(r"\bMineral dust\b"))).to_have_value("0.25")
    print("Excel preview grouped the Activities and exchanges, filtered workbook fields, and relinked only the hidden selected exchange.", flush=True)


def check_direct_workspace_navigation(page):
    sidebar = page.get_by_role("navigation", name="Workspaces", exact=True)
    toolbar = page.get_by_role("navigation", name="Project actions", exact=True)
    expect(page.locator(".topbar").get_by_role("combobox")).to_have_value("Alpine materials")
    expect(toolbar.get_by_role("button", name="Project outputs", exact=True)).to_be_visible()
    for name in ("Premise", "SHRECC", "edges", "Pathways", "TRAILS", "CLIC"):
        destination = sidebar.get_by_role("button", name=name, exact=True)
        destination.focus()
        destination.press("Enter")
        expect(destination).to_have_attribute("aria-current", "page")
        expect(page.get_by_role("heading", name=name, level=1, exact=True)).to_be_visible()
        if name == "edges":
            expect(page.get_by_role("button", name="Check local runtime", exact=True)).to_be_enabled()

    trails = sidebar.get_by_role("button", name="TRAILS", exact=True)
    trails.click()
    release = page.get_by_label("ecoinvent release for LCIA")
    release.fill("3.10.1")

    browser = sidebar.get_by_role("button", name="Activity Browser", exact=True)
    browser.click()
    expect(page.get_by_role("heading", name="Activity Browser", level=1, exact=True)).to_be_visible()
    open_project_view(page, "Databases")
    page.get_by_role("button", name="inventory", exact=True).click()
    page.get_by_role("button", name="Stone quarry", exact=True).click()
    expect(page.get_by_role("heading", name="Stone quarry", level=1, exact=True)).to_be_visible()
    expect(browser).to_have_attribute("aria-current", "page")

    trails.click()
    expect(release).to_have_value("3.10.1")
    release.fill("3.12")
    browser.click()
    expect(page.get_by_role("heading", name="Stone quarry", level=1, exact=True)).to_be_visible()
    sidebar.get_by_role("button", name="Hub", exact=True).click()
    expect(page.get_by_role("heading", name="Alpine materials", level=1, exact=True)).to_be_visible()


def check_activity_browser_pane(page):
    sidebar = page.get_by_role("navigation", name="Workspaces", exact=True)
    sidebar.get_by_role("button", name="Activity Browser", exact=True).click()
    pane = page.get_by_role("complementary", name="Activity Browser pane")
    main = page.get_by_role("main")
    pane.get_by_role("button", name="inventory", exact=True).click()
    pane.get_by_role("button", name="Stone quarry", exact=True).click()
    quarry = main.get_by_role("heading", name="Stone quarry", exact=True, level=1)
    expect(quarry).to_be_visible()
    search = pane.get_by_role("combobox", name="Find Activities", exact=True)
    search.fill("Stone")
    pane.get_by_role("button", name="Search", exact=True).click()
    expect(pane.get_by_role("button", name="Stone quarry", exact=True)).to_be_visible()
    expect(quarry).to_be_visible()

    pane.get_by_role("tab", name="Impact categories", exact=True).click()
    expect(pane.get_by_role("heading", name="Categories", exact=True)).to_be_visible()
    expect(quarry).to_be_visible()
    pane.get_by_role("tab", name="Calculation setups", exact=True).click()
    expect(quarry).to_be_visible()
    pane.get_by_role("button", name="Quarry assessment", exact=True).click()
    setup = main.get_by_role("heading", name="Quarry assessment", exact=True, level=1)
    expect(setup).to_be_visible()

    divider = pane.get_by_role("separator", name="Resize Activity Browser pane")
    before = pane.bounding_box()["width"]
    divider.press("ArrowRight")
    assert pane.bounding_box()["width"] > before
    pane.get_by_role("button", name="Collapse Activity Browser pane").click()
    expect(pane.get_by_role("button", name="Expand Activity Browser pane")).to_be_visible()
    expect(setup).to_be_visible()
    pane.get_by_role("button", name="Expand Activity Browser pane").click()
    expect(pane.get_by_role("button", name="Quarry assessment", exact=True)).to_be_visible()
    sidebar.get_by_role("button", name="Hub", exact=True).click()


def assert_flow_columns_align(inputs, outputs, columns=None):
    def column_bounds(region):
        return region.locator("thead th:visible").evaluate_all("""cells => Object.fromEntries(cells.map(cell => {
            const {left, width} = cell.getBoundingClientRect();
            return [cell.dataset.flowColumn || cell.textContent, [left, width]];
        }))""")

    input_bounds = column_bounds(inputs)
    output_bounds = column_bounds(outputs)
    if columns is None:
        assert input_bounds.keys() == output_bounds.keys()
        columns = input_bounds
    for column in columns:
        assert all(abs(a - b) <= 1 for a, b in zip(input_bounds[column], output_bounds[column])), (
            column, input_bounds[column], output_bounds[column]
        )


def check_compact_activity_details(page):
    page.set_viewport_size({"width": 1400, "height": 890})
    sidebar = page.get_by_role("navigation", name="Workspaces", exact=True)
    sidebar.get_by_role("button", name="Activity Browser", exact=True).click()
    pane = page.get_by_role("complementary", name="Activity Browser pane")
    pane.get_by_role("tab", name="Databases", exact=True).click()
    pane.get_by_role("button", name="inventory", exact=True).click()
    pane.get_by_role("button", name="Stone quarry", exact=True).click()
    tabs = page.get_by_role("group", name="Activity Details", exact=True)
    sections = page.get_by_role("tablist", name="Activity Details views", exact=True)
    expect(sections.get_by_role("tab")).to_have_text(["Flows", "Description", "Graph", "Parameters", "Consumers", "Data"])
    pane.get_by_role("button", name="Cement supplier 04", exact=True).click()
    expect(tabs.get_by_role("button", name="Activity: Cement supplier 04", exact=True)).to_have_attribute("aria-current", "page")
    tabs.get_by_role("button", name="Close activity: Cement supplier 04", exact=True).press("Enter")
    quarry_tab = tabs.get_by_role("button", name="Activity: Stone quarry", exact=True)
    expect(quarry_tab).to_be_focused()
    expect(quarry_tab).to_have_attribute("aria-current", "page")
    description = sections.get_by_role("tab", name="Description", exact=True)
    description.press("Enter")
    expect(description).to_have_attribute("aria-selected", "true")
    expect(description).to_be_focused()
    for supplier in (4, 10, 16, 22, 28, 34):
        name = f"Cement supplier {supplier:02}"
        pane.get_by_role("button", name=name, exact=True).click()
        expect(tabs.get_by_role("button", name=f"Activity: {name}", exact=True)).to_have_attribute("aria-current", "page")
    assert tabs.locator("[aria-current=page]").last.evaluate("""tab => {
        const item = tab.getBoundingClientRect();
        const strip = tab.closest('.open-view-group-items').getBoundingClientRect();
        return item.left >= strip.left - 1 && item.right <= strip.right + 1;
    }""")
    pane.get_by_role("button", name="Stone quarry", exact=True).click()
    expect(quarry_tab).to_have_attribute("aria-current", "page")
    expect(description).to_have_attribute("aria-selected", "true")
    sections.get_by_role("tab", name="Flows", exact=True).click()
    main = page.get_by_role("main")
    outputs = main.get_by_role("region", name="Outputs", exact=True)
    inputs = main.get_by_role("region", name="Inputs", exact=True)
    for region in (outputs, inputs):
        expect(region.get_by_role("row").nth(1)).to_be_in_viewport()
    expect(inputs.locator('th[data-flow-column="provider"]')).to_be_visible()
    assert_flow_columns_align(inputs, outputs)
    page.set_viewport_size({"width": 1050, "height": 760})
    expect(inputs.locator('th[data-flow-column="provider"]')).to_be_hidden()
    assert_flow_columns_align(inputs, outputs)
    page.set_viewport_size({"width": 1400, "height": 890})
    output_top = outputs.evaluate("(table) => table.querySelector('.flow-table').scrollTop")
    inputs.locator(".flow-table").evaluate("(table) => table.scrollTop = table.scrollHeight")
    assert outputs.evaluate("(table) => table.querySelector('.flow-table').scrollTop") == output_top

    provider = pane.get_by_role("button", name="Gravel supplier 01", exact=True)
    counts = {}
    for region, label in ((outputs, "Outputs"), (inputs, "Inputs")):
        count = region.get_by_role("button", name="Gravel", exact=True).count()
        provider.drag_to(region.get_by_role("heading"))
        expect(page.locator("#message")).to_have_text(f"Added 1 flow to {label}.")
        counts[region] = count + 1
        expect(region.get_by_role("button", name="Gravel", exact=True)).to_have_count(counts[region])
    page.reload()
    for region, count in counts.items():
        expect(region.get_by_role("button", name="Gravel", exact=True)).to_have_count(count)


def check_compact_lca_results(page):
    sidebar = page.get_by_role("navigation", name="Workspaces", exact=True)
    hub = sidebar.get_by_role("button", name="Hub", exact=True)
    main = page.get_by_role("main")
    project_toolbar_button(page, "Settings").click()
    page.get_by_label("Plot palette", exact=True).select_option("Set2")
    main.get_by_role("button", name="Save settings", exact=True).click()
    expect(page.locator("#message")).to_contain_text("Settings saved")

    def run_quarry():
        hub.click()
        row = main.get_by_role("row").filter(has=page.get_by_role("button", name="Quarry assessment", exact=True))
        row.get_by_role("button", name="Run", exact=True).click()
        expect(main.get_by_role("heading", name="Process contributions", exact=True, level=1)).to_be_visible()
        expect(main.get_by_role("group", name="Filtered results", exact=True)).to_be_visible()

    run_quarry()
    tabs = page.get_by_role("group", name="LCA Results", exact=True)
    first = tabs.get_by_role("button", name="Results: Quarry assessment", exact=True)
    expect(first).to_have_attribute("aria-current", "page")
    result_tabs = main.get_by_role("navigation", name="Calculation result views", exact=True)
    expect(result_tabs.get_by_role("button")).to_have_text([
        "Inventory", "LCA scores", "Elementary flow contributions", "Process contributions",
        "Contribution Tree", "Sankey", "Monte Carlo", "Sensitivity Analysis",
    ])
    page.set_viewport_size({"width": 864, "height": 760})
    positions = result_tabs.get_by_role("button").evaluate_all(
        "tabs => tabs.map(tab => tab.getBoundingClientRect().top)")
    assert max(positions) - min(positions) < 2, "Results views should stay in one row"
    forward = main.get_by_role("button", name="Scroll Results views right", exact=True)
    backward = main.get_by_role("button", name="Scroll Results views left", exact=True)
    expect(forward).to_be_visible()
    expect(forward).to_be_enabled()
    for control in (forward, backward):
        control.focus()
        for _ in range(6):
            page.keyboard.press("Enter")
        expect(control).to_be_disabled()
        expect(control).to_be_focused()
    result_tabs.get_by_role("button", name="LCA scores", exact=True).press("End")
    sensitivity = result_tabs.get_by_role("button", name="Sensitivity Analysis", exact=True)
    expect(sensitivity).to_be_focused()
    expect(sensitivity).to_be_in_viewport(ratio=.99)
    sensitivity.press("Enter")
    expect(sensitivity).to_have_attribute("aria-current", "page")
    expect(sensitivity).to_be_focused()
    result_tabs.get_by_role("button", name="LCA scores", exact=True).click()
    page.set_viewport_size({"width": 1400, "height": 890})
    scores = main.get_by_role("heading", name="LCA scores", exact=True).locator("..").locator("..")
    expect(scores.get_by_label("Display", exact=True)).to_have_value("plot")
    chart = scores.get_by_role("img", name="LCA score comparison", exact=True)
    expect(chart.locator("rect:has(title)").first).to_have_css("fill", "rgb(102, 194, 165)")
    with page.expect_download() as downloaded:
        grouped_action(scores, "Export scores", "Download CSV").click()
    export = downloaded.value.path().read_text(encoding="utf-8")
    assert "Illustrative" in export and "kg eq" in export
    open_options(scores, "Display options")
    scores.get_by_label("Display", exact=True).select_option("table")
    result_tabs.get_by_role("button", name="Inventory", exact=True).click()
    inventory_url = page.url

    run_quarry()
    second = tabs.get_by_role("button", name="Results: Quarry assessment (2)", exact=True)
    expect(second).to_have_attribute("aria-current", "page")
    result_tabs.get_by_role("button", name="LCA scores", exact=True).click()
    expect(scores.get_by_label("Display", exact=True)).to_have_value("plot")
    first.press("Enter")
    expect(main.get_by_role("heading", name="Inventory", exact=True, level=1)).to_be_visible()
    assert page.url == inventory_url
    tabs.get_by_role("button", name="Close results: Quarry assessment (2)", exact=True).press("Enter")
    expect(first).to_be_focused()
    expect(second).to_be_hidden()
    page.reload()
    expect(main.get_by_role("heading", name="Inventory", exact=True, level=1)).to_be_visible()


def check_saved_pane_layout(page):
    page.set_viewport_size({"width": 1400, "height": 890})
    sidebar = page.get_by_role("navigation", name="Workspaces", exact=True)
    toolbar = page.get_by_role("navigation", name="Project actions", exact=True)
    main = page.get_by_role("main")
    quarry = main.get_by_role("heading", name="Stone quarry", exact=True, level=1)
    left = page.get_by_role("complementary", name="Activity Browser pane")
    right = page.get_by_role("complementary", name="Project outputs pane")
    browser = sidebar.get_by_role("button", name="Activity Browser", exact=True)
    browser.click()
    left.get_by_role("button", name="inventory", exact=True).click()
    left.get_by_role("button", name="Stone quarry", exact=True).click()
    expect(quarry).to_be_visible()
    toolbar.get_by_role("button", name="Project outputs", exact=True).click()
    expect(right.get_by_text("Alpine quarry inventory", exact=True)).to_be_visible()
    expect(quarry).to_be_visible()
    page.set_viewport_size({"width": 864, "height": 760})
    left.get_by_role("button", name="Expand Activity Browser pane").click()
    expect(left.get_by_role("separator", name="Resize Activity Browser pane")).to_be_visible()
    expect(right.get_by_role("separator", name="Resize Project outputs pane")).to_be_visible()
    assert main.bounding_box()["width"] >= 350
    left_divider = left.get_by_role("separator", name="Resize Activity Browser pane")
    right_divider = right.get_by_role("separator", name="Resize Project outputs pane")
    left_before = left.bounding_box()["width"]
    right_before = right.bounding_box()["width"]
    left_divider.press("ArrowLeft")
    right_divider.press("ArrowRight")
    narrow_left = left.bounding_box()["width"]
    narrow_right = right.bounding_box()["width"]
    assert narrow_left < left_before and narrow_right < right_before
    for divider, width in ((left_divider, narrow_left), (right_divider, narrow_right)):
        assert int(divider.get_attribute("aria-valuenow")) == round(width)
    page.reload()
    expect(quarry).to_be_visible()
    expect(left_divider).to_be_visible()
    expect(right_divider).to_be_visible()
    assert left.bounding_box()["width"] == narrow_left
    assert right.bounding_box()["width"] == narrow_right
    page.set_viewport_size({"width": 1400, "height": 890})
    left.get_by_role("separator", name="Resize Activity Browser pane").press("ArrowRight")
    right_divider = right.get_by_role("separator", name="Resize Project outputs pane")
    right_divider.press("ArrowLeft")
    starting_width = right.bounding_box()["width"]
    grip = right_divider.bounding_box()
    x, y = grip["x"] + grip["width"] / 2, grip["y"] + 12
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x - 24, y, steps=3)
    page.mouse.up()
    assert right.bounding_box()["width"] > starting_width
    width = left.bounding_box()["width"]
    right.get_by_role("button", name="Collapse Project outputs pane").click()
    page.reload()
    expect(quarry).to_be_visible()
    expect(right.get_by_role("button", name="Expand Project outputs pane")).to_be_visible()
    assert left.bounding_box()["width"] == width
    project = page.locator("#project")
    project.select_option("Archive")
    expect(page).to_have_title("Archive · Activity Hub")
    browser.click()
    expect(left.get_by_role("button", name="reference", exact=True)).to_be_visible()
    assert left.bounding_box()["width"] == width
    project.select_option("Alpine materials")
    expect(page).to_have_title("Alpine materials · Activity Hub")
    browser.click()
    left.get_by_role("button", name="inventory", exact=True).click()
    left.get_by_role("button", name="Stone quarry", exact=True).click()
    amount = main.get_by_role("spinbutton", name=re.compile("Mineral dust"))
    amount.fill("2")
    toolbar.get_by_role("button", name="Reset layout", exact=True).click()
    expect(quarry).to_be_visible()
    expect(amount).to_have_value("2")
    expect(right).to_be_hidden()
    toolbar.get_by_role("button", name="Project outputs", exact=True).click()
    right.get_by_text("Alpine quarry inventory", exact=True).click()
    with page.expect_event("dialog") as declined:
        page.once("dialog", lambda dialog: dialog.dismiss())
        right.get_by_role("button", name="Open database", exact=True).click()
    assert "unsaved" in declined.value.message.lower()
    expect(amount).to_have_value("2")
    page.once("dialog", lambda dialog: dialog.accept())
    right.get_by_role("button", name="Open database", exact=True).click()
    expect(main.get_by_role("heading", name="inventory", level=1, exact=True)).to_be_visible()


def check_pane_editor_lifecycle(page):
    sidebar = page.get_by_role("navigation", name="Workspaces", exact=True)
    browser = sidebar.get_by_role("button", name="Activity Browser", exact=True)
    left = page.get_by_role("complementary", name="Activity Browser pane")
    main = page.get_by_role("main")
    browser.click()
    left.get_by_role("tab", name="Impact categories", exact=True).click()
    left.get_by_role("button", name="New category", exact=True).click()
    name = left.get_by_label("Category name, one level per line", exact=True)
    name.fill("Pane category")
    sidebar.get_by_role("button", name="Hub", exact=True).click()
    expect(left).to_be_hidden()
    browser.click()
    expect(name).to_have_value("Pane category")
    project = page.locator("#project")
    with page.expect_event("dialog") as blocked:
        page.once("dialog", lambda dialog: dialog.dismiss())
        project.select_option("Archive")
    assert "unsaved" in blocked.value.message.lower()
    expect(project).to_have_value("Alpine materials")
    expect(name).to_have_value("Pane category")
    page.once("dialog", lambda dialog: dialog.accept())
    left.get_by_role("tab", name="Calculation setups", exact=True).click()
    expect(name).to_have_count(0)
    left.get_by_role("button", name="New setup", exact=True).click()
    left.get_by_label("Calculation setup name", exact=True).fill("Pane assessment")
    left.get_by_role("button", name="Save setup", exact=True).click()
    expect(main.get_by_role("heading", name="Pane assessment", level=1, exact=True)).to_be_visible()
    expect(left.get_by_role("button", name="Save setup", exact=True)).to_have_count(0)
    expect(left.get_by_role("button", name="Pane assessment", exact=True)).to_be_visible()
    left.get_by_role("tab", name="Impact categories", exact=True).click()
    left.get_by_role("button", name="New category", exact=True).click()
    name.fill("Pane category")
    left.get_by_role("textbox", name="Unit", exact=True).fill("kg eq")
    left.get_by_role("button", name="Save category", exact=True).click()
    expect(main.get_by_role("heading", name="Pane category", level=1, exact=True)).to_be_visible()
    expect(left.get_by_role("button", name="Save category", exact=True)).to_have_count(0)
    expect(left.get_by_role("button", name="Pane category", exact=True)).to_be_visible()


def check_project_outputs_startup(page):
    page.get_by_role("button", name="Settings", exact=True).click()
    page.get_by_label("Startup view", exact=True).select_option("outputs")
    page.get_by_role("button", name="Save settings", exact=True).click()
    expect(page.locator("#message")).to_contain_text("Settings saved")
    page.evaluate("localStorage.removeItem('activity-hub-pane-layout')")
    page.reload()
    main = page.get_by_role("main")
    expect(main.get_by_role("heading", name="Alpine materials", level=1, exact=True)).to_be_visible()
    expect(main).to_have_attribute("aria-busy", "false")
    right = page.get_by_role("complementary", name="Project outputs pane")
    expect(right.get_by_text("Alpine quarry inventory", exact=True)).to_be_visible()


def check_workspace_layout(page, names):
    sidebar = page.get_by_role("navigation", name="Workspaces", exact=True)
    main = page.get_by_role("main")
    alignment = """({stacked}) => {
        const inputs = document.querySelector('main [aria-label="Workspace inputs"]')?.getBoundingClientRect();
        const results = document.querySelector('main [aria-label="Workspace status and results"]')?.getBoundingClientRect();
        if (!inputs || !results) return false;
        return stacked ? inputs.y < results.y && Math.abs(inputs.x - results.x) < 2
            : inputs.x < results.x && Math.abs(inputs.y - results.y) < 2;
    }"""
    for name in names:
        page.set_viewport_size({"width": 1400, "height": 890})
        sidebar.get_by_role("button", name=name, exact=True).click()
        expect(main.get_by_role("heading", name=name, exact=True, level=1)).to_be_visible()
        page.wait_for_function(alignment, arg={"stacked": False})

        page.set_viewport_size({"width": 864, "height": 760})
        page.wait_for_function(alignment, arg={"stacked": True})
        if name == "edges":
            expect(main.get_by_role("button", name="Check local runtime", exact=True)).to_be_enabled()
        if name == "CLIC":
            expect(main.get_by_role("heading", name="Catalogue and selected versions", exact=True)).to_be_visible()
    page.set_viewport_size({"width": 1400, "height": 890})
    sidebar.get_by_role("button", name="Hub", exact=True).click()


def check_assessment_workspace_layout(page):
    check_workspace_layout(page, ("edges", "TRAILS", "Pathways"))


def check_scenario_dataset_workspace_layout(page):
    check_workspace_layout(page, ("Premise", "SHRECC", "CLIC"))


def workspace_card(page, name):
    page.locator('[data-view="workspaces"]').click()
    return page.locator(".workspace-grid > section").filter(has=page.get_by_role("heading", name=name, exact=True))


def check_workspace_navigation(page):
    page.locator('[data-view="workspaces"]').click()
    page.reload()
    expect(page.get_by_role("heading", name="Workspaces", exact=True, level=1)).to_be_visible()

    drafts = {}
    for name, field, draft_field, draft_value in (
        ("edges", "Regionalized method", "Calculation setup", "Quarry assessment"),
        ("CLIC", "CLIC dataset or published-version URL", "Search datasets", "copper"),
        ("Premise", "IAM model", "Inventory years", "2035,2050"),
        ("TRAILS", "Scenario inventory ZIP", "ecoinvent release for LCIA", "3.11"),
        ("Pathways", "Scenario inventory ZIP", "ecoinvent release for LCIA", "3.10.1"),
        ("SHRECC", "Electricity data source", "Countries (ISO codes)", "CH,DE"),
    ):
        drafts[name] = (draft_field, draft_value)
        workspace_card(page, name).get_by_role("button", name=f"Open {name}", exact=True).click()
        expect(page.get_by_role("heading", name=name, exact=True, level=1)).to_be_visible()
        expect(page.get_by_label(field, exact=True)).to_be_visible()
        assert parse_qs(urlsplit(page.url).query)["workspace"] == [name.lower()]
        if name == "edges":
            expect(page.get_by_role("button", name="Check local runtime", exact=True)).to_be_enabled()
            page.get_by_label(draft_field, exact=True).select_option(draft_value)
            expect(page.get_by_text("Captured from Quarry assessment", exact=True)).to_be_visible()
            continue
        if name == "Premise":
            page.get_by_role("button", name="Check runtime", exact=True).click()
            expect(page.get_by_role("status").filter(has_text=re.compile(r"^Premise \d+\.\d+"))).to_be_visible()
        if name in ("TRAILS", "Pathways"):
            expect(page.get_by_label("ecoinvent release for LCIA")).to_have_value("3.12" if name == "TRAILS" else "3.11")
        page.get_by_label(draft_field, exact=True).fill(draft_value)

    for name, (field, value) in drafts.items():
        workspace_card(page, name).get_by_role("button", name=f"Open {name}", exact=True).click()
        expect(page.get_by_label(field, exact=True)).to_have_value(value)

    project = page.locator("#project")
    original_project = project.input_value()
    project.select_option("Archive")
    expect(page).to_have_title("Archive · Activity Hub")
    workspace_card(page, "CLIC").get_by_role("button", name="Open CLIC", exact=True).click()
    expect(page.get_by_label("Search datasets", exact=True)).to_have_value("")
    project.select_option(original_project)
    expect(page).to_have_title(f"{original_project} · Activity Hub")
    workspace_card(page, "CLIC").get_by_role("button", name="Open CLIC", exact=True).click()
    expect(page.get_by_label("Search datasets", exact=True)).to_have_value(drafts["CLIC"][1])
    print("All six live workspaces retained their inputs, and the CLIC draft stayed with its Project.", flush=True)

    for name, heading in (("Regioinvent", "Regionalization setup"), ("BrightPath", "Conversion setup")):
        demo = workspace_card(page, name)
        expect(page.get_by_role("region", name="Demonstrations")).to_be_visible()
        expect(demo.get_by_text("Package unavailable locally", exact=False)).to_have_count(0)
        demo.get_by_role("button", name="Open sample", exact=True).click()
        expect(page.get_by_role("heading", name=name, exact=True, level=1)).to_be_visible()
        expect(page.get_by_role("heading", name=heading, exact=True)).to_be_visible()
        expect(page.get_by_text("Sample data", exact=True)).to_be_visible()

    def open_quarry_setup():
        open_project_view(page, "Calculation setups")
        page.locator("main").get_by_role("button", name="Quarry assessment", exact=True).click()

    open_quarry_setup()
    page.get_by_role("button", name="Select reference flow 1", exact=True).click()
    page.get_by_role("button", name="Open selected rows in edges", exact=True).click()
    expect(page.get_by_text("Captured from Quarry assessment", exact=True)).to_be_visible()
    expect(page.get_by_role("button", name=re.compile(r"Stone quarry.+inventory"))).to_be_visible()
    expect(page.get_by_text("2 kilogram", exact=True)).to_be_visible()
    assert parse_qs(urlsplit(page.url).query)["rows"] == ["0"]
    expect(page.get_by_role("button", name="Check local runtime", exact=True)).to_be_enabled()
    method = {
        "name": "Regionalized dust", "unit": "kg equivalent", "strategies": ["map_exchanges"],
        "exchanges": [{
            "supplier": {"name": "Mineral dust", "operator": "equals", "matrix": "biosphere"},
            "consumer": {"location": "CH", "operator": "equals", "matrix": "technosphere"},
            "value": 8,
        }],
    }
    page.get_by_label("Custom method JSON", exact=True).set_input_files({
        "name": "regionalized-dust.json", "mimeType": "application/json", "buffer": json.dumps(method).encode(),
    })
    page.get_by_label("I reviewed the selected providers and amounts", exact=True).check()
    page.get_by_role("button", name="Run regionalized LCIA", exact=True).click()
    expect(page.get_by_role("heading", name=re.compile(r"^Regionalized results · edges"))).to_be_visible()
    expect(page.locator(".edges-score strong")).to_have_text("32 kg equivalent")
    print("The captured edges reference flow ran a regionalized calculation and returned 32 kg equivalent.", flush=True)

    open_quarry_setup()
    grouped_action(page, "Actions for reference flow 1", "Open flow in TRAILS").click()
    captured = page.get_by_text(re.compile(r"Captured reference flow · 2 kilogram.*Stone quarry"))
    expect(captured).to_be_visible()
    address = urlsplit(page.url).query
    page.reload()
    expect(captured).to_be_visible()
    assert urlsplit(page.url).query == address

    workspace_card(page, "Premise").get_by_role("button", name="Sample", exact=True).click()
    page.get_by_role("checkbox", name="2040", exact=True).uncheck()
    page.get_by_role("button", name="Open in TRAILS", exact=True).click()
    year = page.get_by_label("Start year", exact=True)
    expect(year.locator("option")).to_have_text(["2030", "2050"])
    year.select_option("2050")
    workspace_card(page, "TRAILS").get_by_role("button", name="Sample", exact=True).click()
    expect(year).to_have_value("2050")

    workspace_card(page, "CLIC").get_by_role("button", name="Sample", exact=True).click()
    page.get_by_label("Published dataset", exact=True).select_option(label="Wind turbine manufacturing")
    page.get_by_role("button", name="Stage sample dataset", exact=True).click()
    expect(page.get_by_role("heading", name="Project outputs", exact=True, level=1)).to_be_visible()
    page.get_by_role("button", name="Wind turbine manufacturing", exact=True).click()
    expect(page.get_by_label("Published dataset", exact=True).locator("option:checked")).to_have_text("Wind turbine manufacturing")
    print("Six live workspace pages, both demonstrations, and the edges, TRAILS, Premise sample, and CLIC sample handoffs passed.", flush=True)

    check_package_handoffs(page)


def check_edges_geography(page, origin, token, root):
    page.goto(f"{origin}/#{token}")
    expect(page.locator("#project")).to_have_value("Alpine materials")
    page.get_by_role("navigation", name="Workspaces", exact=True).get_by_role("button", name="edges", exact=True).click()
    main = page.get_by_role("main")
    main.get_by_label("Reference-flow source", exact=True).select_option("reference")
    main.get_by_label("Activity name", exact=True).fill("Stone quarry")
    main.get_by_role("button", name="Find Activities", exact=True).click()
    provider = main.get_by_label("Product or waste", exact=True)
    option = provider.locator("option").filter(has_text=re.compile(r"^stone · CH"))
    expect(option).to_have_count(1)
    provider_id = option.get_attribute("value")
    provider.select_option(provider_id)
    main.get_by_label("Reference-flow amount", exact=True).fill("2")
    main.get_by_role("button", name="Review reference flow", exact=True).click()
    expect(main.get_by_text("Captured one-off reference flow", exact=True)).to_be_visible()
    main.get_by_label("Custom method JSON", exact=True).set_input_files({
        "name": "dust.json", "mimeType": "application/json",
        "buffer": json.dumps({"name": "Local dust", "unit": "kg equivalent", "strategies": ["map_exchanges"],
            "exchanges": [{"supplier": {"name": "Mineral dust", "matrix": "biosphere"},
                           "consumer": {"location": "CH", "matrix": "technosphere"}, "value": 8}]}).encode(),
    })
    review = main.get_by_label("I reviewed the selected providers and amounts", exact=True)
    review.check()
    main.get_by_role("button", name="Find Activities", exact=True).click()
    expect(provider).to_be_focused()
    expect(provider).to_have_value(provider_id)
    expect(review).to_be_checked()
    run = main.get_by_role("button", name="Run regionalized LCIA", exact=True)
    run.click()
    expect(main.get_by_role("heading", name=re.compile(r"^Regionalized results · edges"))).to_be_visible()
    expect(main.locator(".edges-score strong")).to_have_text("24 kg equivalent")
    countries = main.get_by_role("group", name="Geographic impact map", exact=True)
    switzerland = countries.get_by_role("button", name="Switzerland (CH)", exact=True)
    switzerland.press("Enter")
    ranked = main.get_by_role("region", name="Ranked geographies", exact=True)
    selected = ranked.get_by_role("button", name=re.compile(r"^Switzerland"))
    expect(selected).to_have_attribute("aria-pressed", "true")
    inspector = main.get_by_role("region", name="Region inspector", exact=True)
    exchange = inspector.get_by_role("row").filter(has_text="Mineral dust")
    expect(exchange.get_by_role("cell", name="8", exact=True)).to_be_visible()
    main.get_by_role("button", name="Inspect exchanges", exact=True).click()
    expect(inspector.get_by_role("heading", name="Switzerland (CH)", exact=True)).to_be_focused()
    with page.expect_download() as exported:
        grouped_action(main, "Export results", "Download selected region CSV").click()
    [row] = csv.DictReader(StringIO(exported.value.path().read_text()))
    assert (row["Geography code"], row["Factor"], row["Impact"]) == ("CH", "8", "24")
    assert (row["Amount unit"], row["Impact unit"]) == ("kilogram", "kg equivalent")
    assert json.loads(row["Supplier dataset key"]) == ["biosphere", "dust"]
    assert json.loads(row["Consumer dataset key"]) == ["inventory", "stone"]
    inspector.get_by_label("Show dataset keys", exact=True).check()
    expect(inspector.get_by_role("cell", name='["biosphere","dust"]', exact=True)).to_be_visible()
    assert parse_qs(urlsplit(page.url).query)["region"] == ["CH"]
    main.get_by_role("button", name="Setup", exact=True).click()
    main.get_by_label("Custom method JSON", exact=True).set_input_files({
        "name": "invalid.json", "mimeType": "application/json", "buffer": b"{",
    })
    run.click()
    expect(main.get_by_text(re.compile(r"Expecting property name"))).to_be_visible()
    main.get_by_role("button", name="Results", exact=True).click()
    expect(main.locator(".edges-score strong")).to_have_text("24 kg equivalent")
    expect(selected).to_have_attribute("aria-pressed", "true")
    page.reload()
    expect(selected).to_have_attribute("aria-pressed", "true")
    geography = main.get_by_label("Geography", exact=True)
    geography.select_option("supplier")
    expect(main.get_by_text(re.compile(r"^Unmapped.*24 kg equivalent"))).to_be_visible()
    geography.select_option("consumer")
    expect(selected).to_have_attribute("aria-pressed", "true")

    saved_link = page.url
    report_id = parse_qs(urlsplit(saved_link).query)["report"][0]
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/octet-stream"}
    active = page.request.get(f"{origin}/api/project", headers=headers, fail_on_status_code=True).json()
    legacy_query = urlencode({"id": report_id, "project": active["project"], "revision": active["revision"],
                              "filename": "Earlier edges assessment.json"})
    audit = [["Dust", "Quarry", "CH", 2, factor, 2 * factor] for factor in range(1, 42)]
    audit.extend([["Dust", "Quarry", code, 1, 1, 1]
                  for code in ["FR", "ME", "WEU", ["IMAGE", "WEU"], ["IMAGE", "WEU"]]])
    legacy_report = {"version": "1.5.2", "method": "Earlier method", "results": [
        {"label": "Earlier reference flow", "score": sum(row[-1] for row in audit), "unit": "kg equivalent", "audit": audit},
    ]}
    legacy_id = page.request.post(f"{origin}/api/output/register?{legacy_query}", headers=headers,
                                  data=json.dumps(legacy_report).encode(), fail_on_status_code=True).json()["id"]
    delayed_boundaries = []
    page.route("**/edges-boundaries.js", lambda route: delayed_boundaries.append(route))
    page.goto(f"{origin}/?{urlencode({'workspace': 'edges', 'report': legacy_id, 'project': active['project']})}#{token}",
              wait_until="domcontentloaded")
    ranked.get_by_role("button", name=re.compile(r"^CH")).click()
    assert len(delayed_boundaries) == 1
    delayed_boundaries.pop().continue_()
    page.unroute("**/edges-boundaries.js")
    expect(selected).to_be_focused()
    expect(switzerland).to_have_attribute("aria-pressed", "true")
    expect(countries.get_by_role("button", name="Montenegro (ME)")).to_have_count(0)
    expect(countries.locator('[tabindex="0"]')).to_have_count(1)
    switzerland.press("ArrowRight")
    expect(countries.get_by_role("button", name="France (FR)")).to_be_focused()
    expect(countries.locator('[tabindex="0"]')).to_have_count(1)
    expect(ranked.locator('button[tabindex="0"]')).to_have_count(1)
    selected.press("ArrowDown")
    expect(ranked.get_by_role("button").nth(1)).to_be_focused()
    expect(selected).to_have_attribute("aria-pressed", "true")
    ranked.get_by_role("button").nth(1).press("End")
    expect(ranked.get_by_role("button").last).to_be_focused()
    ranked.get_by_role("button").last.press("Home")
    expect(selected).to_be_focused()
    selected.press("Enter")
    page.keyboard.press("Tab")
    inspect_button = main.get_by_role("button", name="Inspect exchanges", exact=True)
    expect(inspect_button).to_be_focused()
    inspect_button.press("Enter")
    expect(inspector.get_by_role("heading", name="Switzerland (CH)", exact=True)).to_be_focused()
    sort = inspector.get_by_label("Sort exchanges", exact=True)
    sort.select_option("reported")
    expect(inspector.locator("tbody tr").first.get_by_role("cell").nth(6)).to_have_text("1")
    sort.select_option("factor")
    expect(inspector.locator("tbody tr").first.get_by_role("cell").nth(6)).to_have_text("41")
    next_page = inspector.get_by_role("button", name="Next exchanges", exact=True)
    next_page.press("Enter")
    expect(next_page).to_have_attribute("aria-disabled", "true")
    expect(next_page).to_be_focused()
    expect(inspector.locator("tbody tr").first.get_by_role("cell").nth(6)).to_have_text("1")
    expect(geography.locator("option[value=supplier]")).to_be_disabled()

    open_options(main, "Filters and sorting")
    main.get_by_role("searchbox", name="Search results", exact=True).fill("IMAGE: WEU")
    namespaced = ranked.get_by_role("button", name=re.compile(r"^IMAGE: WEU"))
    expect(ranked.get_by_role("button")).to_have_count(1)
    expect(namespaced).to_contain_text("2")
    namespaced.click()
    expect(namespaced).to_have_attribute("aria-pressed", "true")
    expect(inspector.locator("tbody tr")).to_have_count(2)
    expect(namespaced.get_by_text("Unmapped", exact=True)).to_be_visible()
    expect(inspector.get_by_text(re.compile(r"· Unmapped$"))).to_be_visible()
    page.reload()
    expect(namespaced).to_have_attribute("aria-pressed", "true")

    weighted_report = {"version": "1.5.2", "method": "Weighted fixture", "results": [
        {"label": "Aggregate consumer", "score": 21, "unit": "kg equivalent", "geographicAudit": {
            "nodes": [{"name": "Dust"}, {"name": "Quarry", "location": "RER"}],
            "inventory": [[0, 1, 3, 7, 21, 0]],
            "splits": [[["FR", "FR", 0.25, 1], ["DE", "DE", 0.75, 6]]],
        }},
    ]}
    weighted_query = urlencode({"id": report_id, "project": active["project"], "revision": active["revision"],
                                "filename": "Weighted edges assessment.json"})
    weighted_id = page.request.post(f"{origin}/api/output/register?{weighted_query}", headers=headers,
                                    data=json.dumps(weighted_report).encode(), fail_on_status_code=True).json()["id"]
    page.goto(f"{origin}/?{urlencode({'workspace': 'edges', 'report': weighted_id, 'project': active['project']})}#{token}")
    coverage = main.locator(".edges-coverage")
    expect(coverage).to_have_text("1 matched exchange · 0 unmatched exchanges")
    expect(ranked.get_by_role("button", name=re.compile(r"^RER")).get_by_text("Unmapped", exact=True)).to_be_visible()
    geography.select_option("weighted")
    expect(coverage).to_have_text("1 matched exchange · 0 unmatched exchanges · 2 weighted country components")
    expect(main.locator(".edges-score strong")).to_have_text("21 kg equivalent")
    ranked.get_by_role("button", name=re.compile(r"^France")).click()
    expect(inspector.get_by_text(re.compile(r"· 1 weighted country component$"))).to_be_visible()
    with page.expect_download() as exported:
        grouped_action(main, "Export results", "Download geographic summary CSV").click()
    summary = list(csv.DictReader(StringIO(exported.value.path().read_text())))
    assert {row["Code"]: (row["Matched exchanges"], row["Weighted country components"]) for row in summary} == {
        "FR": ("0", "1"), "DE": ("0", "1"),
    }

    page.locator("#project").select_option("Archive")
    expect(page).to_have_title("Archive · Activity Hub")
    page.goto(saved_link)
    expect(main.get_by_role("heading", name="Project required", exact=True)).to_be_visible()
    page.locator("#project").select_option("Alpine materials")
    expect(selected).to_have_attribute("aria-pressed", "true")
    open_options(main, "Filters and sorting")
    main.get_by_label("Match status", exact=True).select_option("unmatched")
    expect(main.get_by_text(re.compile(r"Filtered subtotal 0 kg equivalent"))).to_be_visible()
    expect(main.locator(".edges-score strong")).to_have_text("24 kg equivalent")

    live = page.request.get(f"{origin}/api/project", headers=headers, fail_on_status_code=True).json()
    context = {key: live[key] for key in ("project", "revision")}
    json_headers = {**headers, "Content-Type": "application/json"}
    capture = page.request.post(f"{origin}/api/workspace/edges/capture", headers=json_headers, fail_on_status_code=True,
                                data={**context, "reference": {"id": provider_id, "amount": 2}}).json()
    query = urlencode({"workspace": "edges", "capture": capture["id"], "project": live["project"], "rows": "0"})
    page.goto(f"{origin}/?{query}#{token}")
    row = main.get_by_role("checkbox", name=re.compile(r"^Row 1"))
    expect(row).to_be_checked()
    main.get_by_label("Custom method JSON", exact=True).set_input_files({
        "name": "stale.json", "mimeType": "application/json", "buffer": b'{"exchanges":[]}',
    })
    review.check()
    page.request.post(f"{origin}/api/activity/manage", headers=json_headers, fail_on_status_code=True,
                      data={**context, "operation": "delete", "id": provider_id, "confirmed": True})
    with page.expect_response(lambda reply: "/api/workspace/edges/upload?" in reply.url) as rejected:
        run.click()
    assert rejected.value.status == 409 and rejected.value.json()["code"] == "edges-unresolved-providers"
    missing = main.get_by_text("Captured providers no longer exist (Stone quarry).", exact=True)
    expect(missing).to_be_visible()
    expect(row).to_be_disabled()
    expect(row).not_to_be_checked()
    page.reload()
    expect(missing).to_be_visible()
    expect(row).to_be_disabled()
    expect(main.get_by_text(re.compile(r"^edges \d+\.\d+"))).to_be_visible()
    expect(main.get_by_role("button", name="Check local runtime", exact=True)).to_be_enabled()
    print("edges keyboard navigation, geographic results, exports, and deleted-provider review passed.", flush=True)


def check_package_handoffs(page):
    if package := os.environ.get("AB_TEST_PATHWAYS_PACKAGE"):
        workspace_card(page, "TRAILS").get_by_role("button", name="Open TRAILS", exact=True).click()
        project = page.locator("#project").input_value()
        page.get_by_label("ecoinvent release for LCIA").fill("3.11")
        page.get_by_label("Scenario inventory ZIP", exact=True).set_input_files(package)
        page.get_by_role("button", name="Inspect package", exact=True).click()
        page.get_by_role("button", name="Open in Pathways", exact=True).click()
        assessment = page.get_by_role("heading", name="Assessment inputs", exact=True)
        expect(assessment).to_be_visible(timeout=45_000)
        assert parse_qs(urlsplit(page.url).query)["workspace"] == ["pathways"]
        assert parse_qs(urlsplit(page.url).query)["project"] == [project]
        page.reload()
        expect(assessment).to_be_visible(timeout=45_000)
        expect(page.get_by_text(re.compile(r"ecoinvent 3\.11 · Pathways"))).to_be_visible()
        page.get_by_text("Comparison preset", exact=True).click()
        page.get_by_role("button", name="Use comparison scope", exact=True).click()
        page.get_by_role("searchbox", name="Search impact categories").fill("climate change")
        page.get_by_role("group", name="Impact categories", exact=True).get_by_role("checkbox").first.check()
        page.get_by_role("button", name="Run assessment", exact=True).click()
        expect(page.get_by_role("heading", name="Pathway comparison")).to_be_visible(timeout=60_000)
        with page.expect_download() as parquet:
            page.get_by_role("button", name="Download pathways-results.parquet", exact=True).click()
        exported = parquet.value.path().read_bytes()
        assert exported[:4] == exported[-4:] == b"PAR1"
        page.get_by_role("button", name="Project outputs", exact=True).click()
        page.get_by_text("Scenario assessment · Pathways", exact=True).click()
        page.get_by_role("button", name="Open output", exact=True).click()
        expect(page.get_by_role("heading", name="Pathways", exact=True, level=1)).to_be_visible()
        expect(page.get_by_role("heading", name="Scenario assessment · Pathways", exact=True)).to_be_visible()
        expect(page.get_by_role("heading", name="Pathway comparison")).to_be_visible()
        print("A Pathways package opened from TRAILS after reload, ran an assessment, exported Parquet, and reopened from Project outputs.", flush=True)

    if package := os.environ.get("AB_TEST_TRAILS_PACKAGE"):
        workspace_card(page, "Pathways").get_by_role("button", name="Open Pathways", exact=True).click()
        project = page.locator("#project").input_value()
        page.get_by_role("group", name="Pathways views", exact=True).get_by_role("button", name="Setup", exact=True).click()
        release = page.get_by_label("ecoinvent release for LCIA", exact=True)
        if not release.is_visible():
            page.get_by_text("Inventory package", exact=True).click()
        release.fill("3.12")
        page.get_by_label("Scenario inventory ZIP", exact=True).set_input_files(package)
        page.get_by_role("button", name="Inspect package", exact=True).click()
        page.get_by_role("button", name="Open in TRAILS", exact=True).click()
        assessment = page.get_by_role("heading", name="Assessment inputs", exact=True)
        expect(assessment).to_be_visible(timeout=45_000)
        query = parse_qs(urlsplit(page.url).query)
        assert query["workspace"] == ["trails"] and query["project"] == [project]
        assert query["inspection"] and query["release"] == ["3.12"]
        page.reload()
        expect(assessment).to_be_visible(timeout=45_000)
        expect(page.get_by_label("ecoinvent release for LCIA", exact=True)).to_have_value("3.12")
        page.get_by_label("Start year", exact=True).select_option(label="2050")
        model = "transport, passenger car, BEV"
        page.get_by_label("Search package providers", exact=True).fill(model)
        providers = page.get_by_label("Provider from package", exact=True)
        provider = providers.locator("option").filter(has_text=re.compile(re.escape(model) + r".*GLO"))
        providers.select_option(provider.get_attribute("value"))
        page.get_by_label("Reference amount", exact=True).fill("1.25")
        methods = page.get_by_label("Impact categories", exact=True)
        climate = methods.locator("option").filter(has_text=re.compile("climate change", re.I)).first
        methods.select_option(climate.get_attribute("value"))
        page.get_by_role("button", name="Run assessment", exact=True).click()
        inventory = page.get_by_role("heading", name="Time-resolved inventory", exact=True)
        expect(inventory).to_be_visible(timeout=60_000)
        page.get_by_role("button", name="Project outputs", exact=True).click()
        title = f"{model} · TRAILS"
        page.get_by_text(title, exact=True).click()
        page.get_by_role("button", name="Open output", exact=True).click()
        expect(page.get_by_role("heading", name=title, exact=True)).to_be_visible()
        page.reload()
        expect(inventory).to_be_visible()
        page.get_by_text("Provenance", exact=True).click()
        provenance = page.get_by_role("main").locator(".output-metadata")
        for value in (sha256(Path(package).read_bytes()).hexdigest(), "2050", "1.25"):
            expect(provenance.get_by_text(value, exact=True)).to_be_visible()
        print("A TRAILS package opened from Pathways after reload, ran an assessment, and reopened with the original package digest.", flush=True)


def check_pathways_redesign(browser, launch, package, job_gate):
    def open_workspace(page, name):
        workspace_card(page, name).get_by_role("button", name=f"Open {name}", exact=True).click()
        return page.get_by_role("main")

    def inspect(main, release):
        main.get_by_label("ecoinvent release for LCIA").fill(release)
        main.get_by_label("Scenario inventory ZIP", exact=True).set_input_files(package)
        main.get_by_role("button", name="Inspect package", exact=True).click()

    def open_saved(page):
        page.get_by_role("button", name="Project outputs", exact=True).click()
        page.get_by_text("Scenario assessment · Pathways", exact=True).click()
        page.get_by_role("button", name="Open output", exact=True).click()
        chart = page.get_by_role("heading", name="Pathway comparison", exact=True)
        expect(chart).to_be_visible()
        return chart.locator("xpath=../..")

    def select_fixture_project(page):
        project = page.locator("#project")
        project.select_option("Alpine materials")
        expect(project).to_have_value("Alpine materials")

    viewport = {"width": 864, "height": 820}
    with launch() as url:
        page = browser.new_page(viewport=viewport)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(url)
        select_fixture_project(page)
        main = open_workspace(page, "TRAILS")
        inspect(main, "3.10.1")
        main.get_by_role("button", name="Open in Pathways", exact=True).click()
        expect(main.get_by_role("heading", name="Assessment inputs", exact=True)).to_be_visible(timeout=30_000)
        main.get_by_role("button", name="edges", exact=True).click()
        expect(main.get_by_text("The bundled Pathways edges methods are verified for ecoinvent 3.11.", exact=True)).to_be_visible()
        expect(main.get_by_role("button", name="Run assessment", exact=True)).to_be_disabled()
        main.get_by_text("Inventory package", exact=True).click()
        inspect(main, "3.11")
        expect(main.get_by_text(re.compile(r"ecoinvent 3\.11 · Pathways"))).to_be_visible(timeout=30_000)
        search = main.get_by_role("searchbox", name="Search scenario variables")
        search.fill("electric")
        electricity = main.get_by_role("checkbox", name=re.compile(r"Electricity supply.*kilogram.*6 available"))
        electricity.check()
        search.fill("heat")
        heat = main.get_by_role("checkbox", name=re.compile(r"Industrial heat.*Mixed demand units.*1 available"))
        heat.check()
        expect(main.get_by_role("button", name="Remove Electricity supply", exact=True)).to_be_visible()
        main.get_by_text("Comparison preset", exact=True).click()
        main.get_by_label("Comparison variable", exact=True).select_option("Electricity supply")
        main.get_by_label("Comparison IAM model", exact=True).select_option("remind")
        main.get_by_label("Comparison IAM region", exact=True).select_option("EUR")
        main.get_by_role("button", name="Use comparison scope", exact=True).click()
        expect(main.get_by_text("6 scenario combinations · 0 impact categories", exact=True)).to_be_visible()
        expect(heat).not_to_be_checked()
        main.get_by_text("Review available combinations", exact=True).click()
        available = main.get_by_role("table").filter(has_text="Run scope")
        expect(available.get_by_role("row")).to_have_count(7)
        expect(available.get_by_role("row").filter(has_text=re.compile(r"Policy\s+2030"))).to_have_count(0)
        main.get_by_text(re.compile(r"^Years ·")).click()
        main.get_by_role("checkbox", name="2050", exact=True).uncheck()
        main.get_by_role("button", name="edges", exact=True).click()
        expect(main.get_by_text("Bundled static edges methods · ecoinvent 3.11", exact=True)).to_be_visible()
        expect(main.get_by_text("5 scenario combinations · 0 impact categories", exact=True)).to_be_visible()
        main.get_by_role("button", name="Regular LCIA", exact=True).click()
        main.get_by_role("searchbox", name="Search impact categories").fill("climate change")
        impact = main.get_by_role("group", name="Impact categories", exact=True)
        impact.get_by_role("checkbox").nth(0).check()
        impact.get_by_role("checkbox").nth(1).check()
        expect(main.get_by_text("5 scenario combinations · 2 impact categories", exact=True)).to_be_visible()
        main.get_by_role("button", name="Run assessment", exact=True).click()
        chart = main.get_by_role("heading", name="Pathway comparison", exact=True).locator("xpath=../..")
        expect(chart).to_be_visible(timeout=60_000)
        expect(chart.locator('[data-pathway="Policy"]')).to_have_attribute("d", re.compile(r"^M[^M]+M"))
        expect(chart.get_by_role("button", name=re.compile(r"Policy · 2030"))).to_have_count(0)
        zero = chart.get_by_role("button", name=re.compile(r"^Policy · 2040 · 0 "))
        zero.focus()
        zero.press("Enter")
        expect(zero).to_be_focused()
        expect(zero).to_have_attribute("aria-pressed", "true")
        expect(chart.locator(".pathways-point-total strong")).to_have_text(re.compile(r"^0 "))
        assert chart.locator(".pathways-plot").evaluate("(el) => el.scrollWidth === el.clientWidth")
        category = chart.get_by_label("Impact category", exact=True)
        second = category.locator("option").nth(1).get_attribute("value")
        category.select_option(second)
        positive = chart.get_by_role("button", name=re.compile(r"^Policy · 2020 · 3 "))
        with page.expect_response(lambda reply: reply.url.endswith("/api/workspace/pathways/chart")) as saved:
            positive.click()
        assert saved.value.ok
        expect(chart.locator(".pathways-point-total strong")).to_have_text(re.compile(r"^3 "))
        breakdowns = chart.locator(".pathways-breakdowns")
        for dataset in breakdowns.get_by_role("table").all():
            amounts = [float(cell) for cell in dataset.locator("tbody tr td:last-child").all_text_contents()]
            assert sorted(amounts) == [-2, 5] and sum(amounts) == 3
        main.get_by_text("Exact results table", exact=True).click()
        expect(main.get_by_role("heading", name="Scenario results", exact=True)).to_be_visible()
        with page.expect_download() as downloaded:
            main.get_by_role("button", name="Download pathways-results.parquet", exact=True).click()
        assert downloaded.value.path().read_bytes().startswith(b"PAR1")
        main.get_by_role("button", name="Setup", exact=True).click()
        heat.check()
        if not main.get_by_role("checkbox", name="2050", exact=True).is_visible():
            main.get_by_text(re.compile(r"^Years ·")).click()
        main.get_by_role("checkbox", name="2050", exact=True).check()
        main.get_by_role("button", name="Run assessment", exact=True).click()
        latest = main.get_by_text("Latest attempt · partial results", exact=True)
        expect(latest).to_be_visible(timeout=60_000)
        latest.click()
        expect(main.get_by_text("5 computed · 1 skipped · 1 failed", exact=True)).to_be_visible()
        expect(main.get_by_role("row").filter(has_text=re.compile(r"Electricity supply.*failed"))).to_be_visible()
        expect(main.get_by_role("row").filter(has_text=re.compile(r"Industrial heat.*skipped"))).to_be_visible()
        expect(main.get_by_text("Last completed assessment", exact=True)).to_be_visible()
        latest.click()
        expect(positive).to_have_attribute("aria-pressed", "true")
        main.get_by_role("button", name="Setup", exact=True).click()
        job_gate.touch()
        try:
            main.get_by_role("button", name="Run assessment", exact=True).click()
            main.get_by_role("button", name="Stop", exact=True).click()
            expect(main.get_by_role("status").filter(has_text=re.compile(r"Stopped|Cancelled", re.I))).to_be_visible()
        finally:
            job_gate.unlink(missing_ok=True)
        main.get_by_role("button", name="Results", exact=True).click()
        expect(positive).to_have_attribute("aria-pressed", "true")
        report = open_saved(page)
        expect(report.get_by_label("Impact category", exact=True)).to_have_value(second)
        expect(report.get_by_role("button", name=re.compile(r"^Policy · 2020 · 3 "))).to_have_attribute("aria-pressed", "true")
        assert not errors, errors
        page.close()

    with launch() as url:
        page = browser.new_page(viewport=viewport)
        page.goto(url)
        select_fixture_project(page)
        chart = open_saved(page)
        expect(chart.get_by_label("Impact category", exact=True)).to_have_value(second)
        expect(chart.get_by_role("button", name=re.compile(r"^Policy · 2020 · 3 "))).to_have_attribute("aria-pressed", "true")
        page.get_by_text("Original assessment inputs", exact=True).click()
        expect(page.get_by_text("Regular LCIA", exact=True)).to_be_visible()
        with page.expect_download() as restored:
            page.get_by_role("button", name="Download pathways-results.parquet", exact=True).click()
        assert restored.value.path().read_bytes().startswith(b"PAR1")
        page.close()
    print("Pathways preset, compatibility, gaps, computed zero, signed breakdown, failed and skipped outcomes, cancellation, and restart restoration passed.", flush=True)


def check_clic_catalogue(page):
    page.locator("#project").select_option("CLIC fixtures")
    page.locator('[data-view="workspaces"]').click()
    page.get_by_role("button", name="Open CLIC", exact=True).click()
    page.get_by_text("More filters", exact=True).click()
    page.get_by_role("searchbox", name="Location", exact=True).fill("CH")
    page.get_by_role("button", name="Search catalogue", exact=True).click()
    noncommercial = page.get_by_role("row", name=re.compile(r"Non-commercial foreground.*CC-BY-NC-4.0"))
    noncommercial.get_by_role("button", name="Add version", exact=True).click()
    page.get_by_role("checkbox", name="Exclude non-commercial licenses").check()
    expect(noncommercial).to_have_count(0)
    expect(page.get_by_text("1 non-commercial version removed from selection.", exact=True)).to_be_visible()
    expect(page.get_by_role("table", name="Selected CLIC versions")).to_have_count(0)
    link = page.get_by_label("CLIC dataset or published-version URL", exact=True)
    link.fill("https://clic.psi.ch/api/versions/43/")
    page.get_by_role("button", name="Add version by URL", exact=True).click()
    expect(page.get_by_text("This version is excluded by the license filter.", exact=True)).to_be_visible()
    page.get_by_role("button", name="Synthetic foreground", exact=True).click()
    preview = page.get_by_role("region", name="CLIC version preview", exact=True)
    expect(preview.get_by_text(re.compile("^Catalogue fixture for an importable inventory"))).to_be_visible()
    preview.get_by_role("button", name="Add version", exact=True).click()
    page.get_by_label("Technosphere", exact=True).select_option("ecoinvent-3.12-cutoff")
    page.get_by_label("Biosphere", exact=True).select_option("clic-biosphere")
    page.get_by_role("button", name="Set up connection", exact=True).click()
    page.get_by_label("CLIC export token", exact=True).fill("synthetic-token")
    page.get_by_role("button", name="Prepare export", exact=True).click()
    page.get_by_role("button", name="Publish reviewed inventory", exact=True).click()
    expect(page.get_by_role("heading", name="Project outputs", exact=True)).to_be_visible()
    page.get_by_text("Synthetic CLIC foreground", exact=True).first.click()
    page.get_by_role("button", name="Open database", exact=True).click()
    expect(page.get_by_role("button", name="Synthetic foreground", exact=True)).to_be_visible()
    page.locator('[data-view="workspaces"]').click()
    page.get_by_role("button", name="Open CLIC", exact=True).click()
    page.get_by_role("table", name="Selected CLIC versions").get_by_role("button", name="Open imported inventory Synthetic CLIC foreground", exact=True).click()
    expect(page.get_by_role("heading", name="Synthetic CLIC foreground", exact=True)).to_be_visible()
    print("The CLIC catalogue filter, version preview, and publication into the Project passed.", flush=True)


def check_clic_catalogue_redesign(browser, local_app, signals):
    def open_catalogue(page, project):
        selector = page.get_by_role("combobox", name="Project", exact=True)
        expect(selector).to_be_visible()
        if selector.input_value() != project:
            selector.select_option(project)
            expect(selector).to_have_value(project)
        page.get_by_role("button", name="Hub", exact=True).click()
        expect(page.get_by_role("main").get_by_role("heading", name=project, level=1, exact=True)).to_be_visible()
        page.get_by_role("button", name="CLIC", exact=True).click()
        return page.get_by_role("main")

    def find(main, name, author="", project=""):
        for field, value in (("Dataset name", name), ("Author", author), ("CLIC project", project)):
            main.get_by_role("searchbox", name=field, exact=True).fill(value)
        main.get_by_role("button", name="Search catalogue", exact=True).click()

    def catalogue(main):
        return main.get_by_role("table", name="CLIC catalogue results")

    def selected(main):
        return main.get_by_role("table", name="Selected CLIC versions")

    def compare_from_selection(main, name, identifier):
        row = selected(main).get_by_role("row", name=re.compile(name))
        row.get_by_role("button", name="Add to comparison", exact=True).press("Enter")
        expect(main.get_by_role("button", name=re.compile(f"Remove .*CLIC ID {identifier} from comparison"))).to_be_focused()

    def check_pinned_preview(preview, identifier):
        details = preview.get_by_role("region", name="Scrollable preview metadata")
        details.evaluate("element => { element.scrollTop = element.scrollHeight; }")
        assert details.evaluate("element => element.scrollTop") > 100
        expect(preview.get_by_role("heading", name="Synthetic foreground", exact=True)).to_be_in_viewport()
        expect(preview.get_by_text(re.compile(f"CLIC ID {identifier}$"))).to_be_in_viewport()
        expect(preview.get_by_role("button", name="Add version", exact=True)).to_be_in_viewport()

    with local_app() as url:
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.set_default_timeout(12000)
        page.goto(url)
        main = open_catalogue(page, "CLIC fixtures")
        address = urlsplit(url)
        origin = f"{address.scheme}://{address.netloc}"
        headers = {"Authorization": f"Bearer {address.fragment}"}
        project = page.request.get(f"{origin}/api/project", headers=headers).json()
        context = {key: project[key] for key in ("project", "revision")}
        find(main, "zinc", "Ada", "RAWCLIC")
        expect(main.get_by_text("55 matching datasets", exact=True)).to_be_visible()
        results = catalogue(main)
        expect(results.get_by_role("row").nth(1)).to_contain_text("A zinc 01")
        catalogue_panel = main.get_by_role("heading", name="Catalogue", exact=True).bounding_box()
        prepare_panel = main.get_by_role("heading", name="Prepare inventory", exact=True).bounding_box()
        selection_panel = main.get_by_role("heading", name="Selected versions", exact=True).bounding_box()
        assert abs(prepare_panel["y"] - catalogue_panel["y"]) < 3
        assert prepare_panel["x"] > catalogue_panel["x"] and abs(selection_panel["x"] - prepare_panel["x"]) < 3
        scroller = main.get_by_role("region", name="Scrollable catalogue results")
        scroller.hover()
        main_scroll = main.evaluate("element => element.scrollTop")
        first_result = scroller.locator("tbody tr").first
        expect(first_result).to_be_in_viewport()
        page.mouse.wheel(0, 340)
        expect(first_result).not_to_be_in_viewport()
        assert scroller.evaluate("element => element.scrollTop") > 100
        assert main.evaluate("element => element.scrollTop") == main_scroll
        main.get_by_role("button", name="Next page", exact=True).click()
        expect(results.get_by_role("row").nth(1)).to_contain_text("A zinc 26")
        main.get_by_text("More filters", exact=True).click()
        main.get_by_role("textbox", name="Filter by Location", exact=True).fill("CH")
        expect(results.get_by_role("row").nth(1)).to_contain_text("A zinc 26")
        main.get_by_role("button", name="Search catalogue", exact=True).click()
        expect(main.get_by_text("27 matching datasets", exact=True)).to_be_visible()
        expect(results.locator("tbody tr td:first-child")).to_have_text([f"B zinc {number:02}" for number in range(1, 26)])
        main.get_by_role("button", name="Next page", exact=True).click()
        expect(results.locator("tbody tr td:first-child")).to_have_text(["B zinc 26", "B zinc 27"])
        main.get_by_role("button", name="Previous page", exact=True).click()
        for name in ("B zinc 01", "B zinc 02"):
            results.get_by_role("row", name=re.compile(name)).get_by_role("button", name="Add version", exact=True).click()
            expect(selected(main)).to_contain_text(name)
        preview = main.get_by_role("region", name="CLIC version preview", exact=True)
        results.get_by_role("button", name="B zinc 02", exact=True).click()
        expect(preview.get_by_text("Ada Example, Second Author", exact=True)).to_be_visible()
        expect(preview.get_by_text("Grace Example", exact=True)).to_be_visible()
        expect(preview.get_by_text("Raw materials inventory", exact=True)).to_be_visible()
        preview.get_by_role("button", name="Close preview", exact=True).click()
        main.get_by_role("checkbox", name="Exclude non-commercial licenses").check()
        expect(main.get_by_text("1 non-commercial version removed from selection.", exact=True)).to_be_visible()
        expect(main.get_by_text("26 matching datasets", exact=True)).to_be_visible()
        expect(selected(main)).to_contain_text("B zinc 02")
        expect(selected(main)).to_contain_text("License undisclosed")
        expect(selected(main)).not_to_contain_text("B zinc 01")
        author = main.get_by_role("searchbox", name="Author", exact=True)
        author.fill("Unapplied author")
        main.get_by_role("combobox", name="Sort results", exact=True).select_option("name_desc")
        expect(results.get_by_role("row").nth(1)).to_contain_text("B zinc 27")
        expect(author).to_have_value("Unapplied author")
        main.get_by_role("button", name="Next page", exact=True).click()
        expect(results.get_by_role("row").nth(1)).to_contain_text("B zinc 02")
        main.get_by_role("button", name="Remove Location filter Include CH", exact=True).click()
        expect(main.get_by_text("54 matching datasets", exact=True)).to_be_visible()
        expect(selected(main)).to_contain_text("B zinc 02")
        main.get_by_role("button", name="Reset filters", exact=True).click()
        expect(main.get_by_role("button", name="Search catalogue", exact=True)).to_be_enabled()
        find(main, "no such fixture")
        expect(main.get_by_text("No catalogue results match.", exact=True)).to_be_visible()
        expect(selected(main)).to_contain_text("B zinc 02")
        find(main, "Synthetic foreground")
        results.get_by_role("button", name="Synthetic foreground", exact=True).click()
        edition = preview.get_by_role("combobox", name="Published version", exact=True)
        expect(edition).to_have_value("42")
        edition.select_option("41")
        expect(selected(main)).not_to_contain_text("#41")
        preview.get_by_role("button", name="Add to comparison", exact=True).press("Enter")
        expect(main.get_by_role("button", name="Compare versions (1)", exact=True)).to_be_disabled()
        expect(main.get_by_role("button", name=re.compile("Remove .*CLIC ID 41 from comparison"))).to_be_focused()
        expect(selected(main)).not_to_contain_text("#41")
        added = page.request.post(f"{origin}/api/workspace/clic", headers=headers, data={
            **context, "operation": "compare-version", "version": {"id": 42},
        })
        assert added.ok, added.text()
        assert added.json()["comparison"][-1] == {"id": 42}
        main = open_catalogue(page, "CLIC fixtures")
        expect(main.get_by_role("button", name="Compare versions (2)", exact=True)).to_be_enabled()
        compare_from_selection(main, "B zinc 02", 202)
        main.get_by_role("button", name="Compare versions (3)", exact=True).click()
        comparison = main.get_by_role("dialog", name="CLIC comparison")
        expect(comparison.get_by_role("columnheader", name=re.compile("0.9.0.*CLIC ID 41", re.S))).to_be_visible()
        expect(comparison.get_by_role("columnheader", name=re.compile("Synthetic foreground.*1.0.0.*CLIC ID 42", re.S))).to_be_visible()
        expect(comparison.get_by_role("columnheader", name=re.compile("B zinc 02.*CLIC ID 202", re.S))).to_be_visible()
        expect(comparison.get_by_role("row", name=re.compile("^Location")).get_by_text("Different", exact=True)).to_be_visible()
        expect(comparison.get_by_role("row", name=re.compile("^Reference product"))).to_contain_text("product")
        expect(comparison.get_by_role("row", name=re.compile("^Reference product"))).not_to_contain_text("Different")
        expect(comparison.get_by_role("row", name=re.compile("^Inventory authors"))).to_contain_text("Ada Example, Second Author")
        expect(comparison.get_by_role("row", name=re.compile("^Inventory reference year"))).to_contain_text("Not reported")
        row_label = comparison.get_by_role("rowheader", name=re.compile("^Reference product"))
        assert row_label.evaluate("element => getComputedStyle(element).position") == "sticky"
        comparison.get_by_role("button", name="Close comparison").click()
        edition.select_option("41")
        check_pinned_preview(preview, 41)
        preview.get_by_role("button", name="Add version", exact=True).click()
        expect(selected(main)).to_contain_text("Synthetic foreground · 0.9.0 · #41")
        find(main, "Non-commercial foreground")
        catalogue(main).get_by_role("button", name="Non-commercial foreground", exact=True).click()
        expect(preview.get_by_role("button", name="Add to comparison", exact=True)).to_be_disabled()
        find(main, "no such fixture")
        expect(main.get_by_text("No catalogue results match.", exact=True)).to_be_visible()
        expect(selected(main)).to_contain_text("Synthetic foreground · 0.9.0 · #41")
        find(main, "Synthetic foreground")
        expect(results.get_by_role("button", name="Synthetic foreground", exact=True)).to_be_visible()
        main.get_by_role("textbox", name="Filter by CLIC ID", exact=True).fill("42")
        main.get_by_role("button", name="Search catalogue", exact=True).click()
        expect(main.get_by_role("button", name="Remove CLIC ID filter Include 42", exact=True)).to_be_visible()
        results.get_by_role("row", name=re.compile("Synthetic foreground")).get_by_role("button", name="Add version", exact=True).click()
        expect(selected(main)).to_contain_text("#42")
        expect(main.get_by_text("Comparison full. Remove a version to add another.", exact=True)).to_be_visible()
        main.get_by_role("button", name=re.compile("Remove .*CLIC ID 42 from comparison")).click()
        expect(main.get_by_role("button", name="Compare versions (2)", exact=True)).to_be_visible()
        compare_from_selection(main, "#42", 42)
        expect(main.get_by_role("button", name="Compare versions (3)", exact=True)).to_be_visible()
        selected(main).get_by_role("row", name=re.compile("#42")).get_by_role("button", name="Remove", exact=True).click()
        expect(selected(main)).to_contain_text("Synthetic foreground · 0.9.0 · #41")
        selected(main).get_by_role("row", name=re.compile("B zinc 02")).get_by_role("button", name="Remove", exact=True).click()
        expect(main.get_by_text("1 selected version", exact=True)).to_be_visible()
        summary = main.get_by_role("region", name="Import summary", exact=True)
        expect(main.get_by_label("ecoinvent version", exact=True)).to_be_hidden()
        expect(main.get_by_label("CLIC export token", exact=True)).to_be_hidden()
        main.get_by_label("Technosphere", exact=True).select_option("ecoinvent-3.10-cutoff")
        expect(main.get_by_text(re.compile("This database is identified as ecoinvent 3.10 cutoff"))).to_be_visible()
        expect(main.get_by_role("button", name="Prepare export", exact=True)).to_be_disabled()
        expect(main.get_by_label("ecoinvent version", exact=True)).to_be_visible()
        main.get_by_label("Technosphere", exact=True).select_option("ecoinvent-3.10.1-cutoff")
        expect(main.get_by_label("ecoinvent version", exact=True)).to_have_value("3.10.1")
        main.get_by_label("ecoinvent version", exact=True).fill("3.10")
        main.get_by_label("Biosphere", exact=True).select_option("clic-biosphere")
        expect(summary).to_contain_text("ecoinvent 3.10.1 cutoff")
        expect(summary).to_contain_text("Choose at review")
        expect(summary).to_contain_text("Pending verification")
        summary.get_by_role("button", name="Set up connection", exact=True).click()
        main.get_by_role("checkbox", name="Use saved CLIC token", exact=True).check()
        main.get_by_text("Connection", exact=True).click()
        summary.get_by_role("button", name="Prepare export", exact=True).click()
        expect(summary).to_contain_text("No saved CLIC token was found")
        expect(main.get_by_label("CLIC export token", exact=True)).to_be_visible()
        main.get_by_role("checkbox", name="Use saved CLIC token", exact=True).uncheck()
        main.get_by_label("CLIC export token", exact=True).fill("synthetic-token")
        main.get_by_label("Biosphere", exact=True).select_option("ecoinvent-3.12-cutoff")
        expect(main.get_by_text("Choose a biosphere database linked by ecoinvent-3.10.1-cutoff (clic-biosphere).",
                                exact=True)).to_be_visible()
        expect(summary.get_by_role("button", name="Prepare export", exact=True)).to_be_disabled()
        main.get_by_label("Biosphere", exact=True).select_option("clic-biosphere")
        expect(summary.get_by_role("button", name="Prepare export", exact=True)).to_be_enabled()
        main.get_by_label("CLIC export token", exact=True).press("Enter")
        expect(summary).to_contain_text("Preparing inventory")
        destination = summary.get_by_role("textbox", name="Destination database", exact=True)
        expect(destination).to_have_value("Synthetic CLIC foreground")
        expect(summary).to_contain_text("0 unresolved links")
        background = "ecoinvent-3.10.1-cutoff"
        writable = page.request.post(f"{origin}/api/database/manage", headers=headers, data={
            **context, "name": background, "operation": "readonly", "readOnly": False,
        })
        assert writable.ok, writable.text()
        provider, = page.request.get(f"{origin}/api/activities", headers=headers,
                                     params={"database": background}).json()["activities"]
        edited = page.request.post(f"{origin}/api/activity/manage", headers=headers, data={
            **context, "id": provider["id"], "operation": "edit", "comment": "Edited after preparing the CLIC review.",
        })
        assert edited.ok, edited.text()
        summary.get_by_role("button", name="Publish reviewed inventory", exact=True).click()
        expect(summary).to_contain_text("Review out of date")
        expect(summary.get_by_role("button", name="Publish reviewed inventory", exact=True)).to_have_count(0)
        expect(summary.get_by_role("button", name="Prepare new review", exact=True)).to_be_visible()
        expect(main.get_by_label("Technosphere", exact=True)).to_have_value(background)
        expect(main.get_by_label("Biosphere", exact=True)).to_have_value("clic-biosphere")
        summary.get_by_role("button", name="Set up connection", exact=True).click()
        main.get_by_label("CLIC export token", exact=True).fill("synthetic-token")
        summary.get_by_role("button", name="Prepare new review", exact=True).click()
        expect(destination).to_have_value("Synthetic CLIC foreground")
        expect(summary).to_contain_text("0 unresolved links")
        destination.fill("Reviewed fixture inventory")
        expect(summary.locator("dd", has_text="Reviewed fixture inventory")).to_be_visible()
        main.get_by_label("Technosphere", exact=True).select_option("ecoinvent-3.12-cutoff")
        catalogue(main).get_by_role("button", name="Add version", exact=True).click()
        expect(summary).to_contain_text("Draft changed: Selected versions and Background")
        expect(summary).to_contain_text("ecoinvent 3.10.1 cutoff")
        expect(summary).to_contain_text("1 (#41)")
        expect(summary.get_by_role("button", name="Prepare new review", exact=True)).to_be_visible()
        summary.get_by_role("button", name="Publish this review", exact=True).click()
        expect(page.get_by_role("complementary", name="Project outputs pane")).to_be_visible()
        outputs = page.request.get(f"{origin}/api/outputs", headers=headers)
        receipt = next(item for item in outputs.json()["outputs"] if item["kind"] == "Import receipt")
        details = page.request.get(f"{origin}/api/output?id={receipt['id']}", headers=headers)
        assert details.json()["result"]["root_version_ids"] == [41]
        assert details.json()["result"]["target"]["version"] == "3.10.1"
        assert details.json()["result"]["destination_database"] == "Reviewed fixture inventory"
        page.get_by_role("button", name="CLIC", exact=True).click()
        expect(selected(main)).to_contain_text("#41")
        expect(main.get_by_text("Published as Reviewed fixture inventory.", exact=True)).to_be_visible()
        expect(main.get_by_role("button", name="Publish reviewed inventory", exact=True)).to_have_count(0)
        expect(main.get_by_role("button", name="Open published inventory", exact=True)).to_be_visible()
        expect(main.get_by_role("button", name="Publish copy", exact=True)).to_be_hidden()
        separate_copy = main.get_by_text("Publish a separate copy", exact=True)
        separate_copy.click()
        expect(main.get_by_role("textbox", name="New copy database name", exact=True)).to_have_value("")
        expect(main.get_by_role("button", name="Publish copy", exact=True)).to_be_visible()
        main.get_by_role("textbox", name="New copy database name", exact=True).fill("Deliberate copy preview")
        expect(summary.locator("dd", has_text="Deliberate copy preview")).to_be_visible()
        separate_copy.click()
        expect(summary.locator("dd", has_text="Reviewed fixture inventory")).to_be_visible()
        page.get_by_role("button", name="Jobs", exact=True).click()
        job_row = page.get_by_role("row", name=re.compile(r"CLIC export.*CLIC fixtures.*Complete"))
        job_row.first.get_by_role("button", name="Open results", exact=True).click()
        expect(summary).to_contain_text("Draft changed: Selected versions and Background")
        expect(summary.get_by_role("button", name="Open published inventory", exact=True)).to_be_visible()
        selected(main).get_by_role("button", name="Open imported inventory Reviewed fixture inventory", exact=True).click()
        expect(main.get_by_role("heading", name="Reviewed fixture inventory", exact=True)).to_be_visible()
        main.get_by_role("button", name="Synthetic foreground", exact=True).click()
        main.get_by_role("tab", name="Description", exact=True).click()
        expect(main.get_by_text(re.compile("10.5555/clic-fixture-legacy"))).to_be_visible()

        page.get_by_role("button", name="CLIC", exact=True).click()
        selected(main).get_by_role("row", name=re.compile("#41")).get_by_role("button", name="Remove", exact=True).click()
        (signals / "server-ready").unlink()
        main.get_by_label("CLIC export token", exact=True).fill("synthetic-token")
        summary.get_by_role("button", name="Prepare new review", exact=True).click()
        expect(summary).to_contain_text("Waiting for it to start")
        summary.get_by_role("button", name="Stop", exact=True).click()
        expect(main.get_by_label("Pending export", exact=True)).to_be_visible()
        (signals / "unresolved-export").touch()

        main = open_catalogue(page, "Alpine materials")
        expect(main.get_by_text("0 selected versions", exact=True)).to_be_visible()
        find(main, "Non-commercial foreground")
        catalogue(main).get_by_role("button", name="Add version", exact=True).click()
        expect(selected(main)).to_contain_text("#43")
        compare_from_selection(main, "#43", 43)
        expect(main.get_by_role("button", name="Compare versions (1)", exact=True)).to_be_disabled()
        page.reload()
        expect(selected(main)).to_contain_text("#43")
        expect(main.get_by_role("list", name="CLIC comparison picks")).to_contain_text("CLIC ID 43")
        expect(main.get_by_role("searchbox", name="Dataset name", exact=True)).to_have_value("Non-commercial foreground")
        main = open_catalogue(page, "CLIC fixtures")
        expect(selected(main)).to_contain_text("#42")
        expect(main.get_by_role("button", name="Compare versions (3)", exact=True)).to_be_visible()
        page.close()

    (signals / "old-version-withdrawn").touch()
    (signals / "server-ready").touch()
    with local_app() as restarted:
        page = browser.new_page(viewport={"width": 500, "height": 760})
        page.set_default_timeout(12000)
        page.goto(restarted)
        main = open_catalogue(page, "CLIC fixtures")
        expect(catalogue(main)).to_contain_text("Synthetic foreground", timeout=15000)
        expect(main.get_by_role("combobox", name="Sort results", exact=True)).to_have_value("name_desc")
        expect(main.get_by_role("button", name="Remove CLIC ID filter Include 42", exact=True)).to_be_visible()
        expect(main.get_by_text("Page 1 of 1", exact=True)).to_be_visible()
        expect(main.get_by_role("region", name="CLIC version preview", exact=True)).to_be_hidden()
        expect(selected(main)).to_contain_text("Synthetic foreground · 1.0.0 · #42")
        expect(main.get_by_role("button", name="Prepare export", exact=True)).to_be_disabled()
        catalogue(main).get_by_role("button", name="Synthetic foreground", exact=True).click()
        preview = main.get_by_role("region", name="CLIC version preview", exact=True)
        expect(preview.get_by_role("combobox", name="Published version")).to_have_value("42")
        preview.get_by_role("heading", name="Synthetic foreground", exact=True).scroll_into_view_if_needed()
        check_pinned_preview(preview, 42)
        preview.get_by_role("button", name="Close preview", exact=True).click()
        main.get_by_role("button", name="Compare versions (3)", exact=True).click()
        comparison = main.get_by_role("dialog", name="CLIC comparison")
        expect(comparison.get_by_role("columnheader", name=re.compile("CLIC ID 41.*withdrew", re.S))).to_be_visible()
        scroll = comparison.get_by_role("region", name="Scrollable version comparison")
        label = scroll.get_by_role("rowheader", name=re.compile("^Reference product"))
        before = label.bounding_box()["x"]
        scroll.evaluate("element => { element.scrollLeft = 250; }")
        assert scroll.evaluate("element => element.scrollLeft") > 10
        assert abs(label.bounding_box()["x"] - before) < 2
        (signals / "old-version-withdrawn").unlink()
        retry = comparison.get_by_role("button", name="Retry metadata", exact=True)
        retry.click()
        expected_scroll = scroll.evaluate("element => element.scrollLeft")
        scroll.focus()
        expect(comparison.get_by_role("columnheader", name=re.compile("CLIC ID 41.*withdrew", re.S))).to_have_count(0)
        expect(comparison.get_by_role("columnheader", name=re.compile("0.9.0.*CLIC ID 41", re.S))).to_be_visible()
        expect(scroll).to_be_focused()
        assert scroll.evaluate("element => element.scrollLeft") == expected_scroll
        page.keyboard.press("Escape")
        expect(comparison).not_to_be_visible()
        main.get_by_label("Technosphere", exact=True).select_option("ecoinvent-3.10.1-cutoff")
        selected(main).get_by_role("button", name="Remove", exact=True).click()
        expect(main.get_by_text("0 selected versions", exact=True)).to_be_visible()
        pending = main.get_by_label("Pending export", exact=True)
        pending.select_option(index=1)
        summary = main.get_by_role("region", name="Import summary", exact=True)
        expect(summary).to_contain_text("Pending export")
        expect(summary).to_contain_text("1 (#42)")
        expect(summary).to_contain_text("ecoinvent 3.12 cutoff")
        summary.get_by_role("button", name="Set up connection", exact=True).click()
        main.get_by_label("CLIC export token", exact=True).fill("synthetic-token")
        summary.get_by_role("button", name="Resume export", exact=True).click()
        expect(summary).to_contain_text("Review blocked")
        expect(summary).to_contain_text("1 unresolved link")
        expect(summary).to_contain_text("1 (#42)")
        expect(summary).not_to_contain_text("hub_clic_")
        summary.get_by_role("button", name="View unresolved links", exact=True).click()
        expect(main.get_by_role("heading", name=re.compile("^1 unresolved links"))).to_be_focused()
        expect(main.get_by_text("Missing fixture supplier", exact=False)).to_be_visible()
        expect(summary.get_by_role("button", name=re.compile("^Publish"))).to_have_count(0)
        main = open_catalogue(page, "Alpine materials")
        expect(selected(main)).to_contain_text("#43")
        expect(main.get_by_role("list", name="CLIC comparison picks")).to_contain_text("CLIC ID 43")
        expect(main.get_by_role("searchbox", name="Dataset name", exact=True)).to_have_value("Non-commercial foreground")
        main.get_by_role("button", name="Clear selection", exact=True).click()
        expect(main.get_by_text("0 selected versions", exact=True)).to_be_visible()
        page.reload()
        expect(main.get_by_text("0 selected versions", exact=True)).to_be_visible()


def check_ecoinvent_archive(page):
    from runpy import run_path

    fixture = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "web_ecoinvent_release.py"
    archive = run_path(str(fixture))["release_archive"]()
    page.get_by_role("button", name="Manage Projects", exact=True).click()
    create = page.locator("section").filter(has=page.get_by_role("heading", name="Create or duplicate", exact=True))
    create.get_by_label("New Project name", exact=True).fill("ecoinvent installer fixture")
    create.get_by_role("button", name="Continue", exact=True).click()
    expect(page.locator("#project")).to_have_value("ecoinvent installer fixture")

    open_project_view(page, "Databases")
    page.get_by_role("button", name="Manage databases", exact=True).click()
    page.get_by_role("button", name="Import ecoinvent", exact=True).click()
    page.get_by_label("Release source", exact=True).select_option("local")
    page.get_by_label("Release archive", exact=True).set_input_files({
        "name": "Illustrative release.7z", "mimeType": "application/x-7z-compressed", "buffer": archive,
    })
    page.get_by_label("New biosphere database name", exact=True).fill("Illustrative biosphere")
    page.get_by_role("button", name="Start import", exact=True).click()
    job = page.get_by_role("row").filter(has=page.get_by_role("cell", name="Import Illustrative release", exact=True))
    job.get_by_role("button", name="Open database", exact=True).click()
    expect(page.get_by_role("heading", name="Illustrative release", exact=True)).to_be_visible()
    expect(page.get_by_role("button", name="Illustrative process", exact=True)).to_be_visible()
    expect(page.get_by_role("button", name="Illustrative supplier", exact=True)).to_be_visible()
    print("The ecoinvent archive published and reopened in a fresh Project with bundled migrations.", flush=True)


def check_impact_import(page, root):
    main = page.get_by_role("main")
    first = root / "with-sidecar.csv"
    first.write_text('name,categories,amount\nMineral dust,,2\n"Absent, dust",air::urban,1.25\n', encoding="utf-8")
    second = root / "without-sidecar.csv"
    second.write_text('name,categories,amount\nMineral dust,,7\n"Absent, dust",air::urban,-3.5\n', encoding="utf-8")
    sidecar = root / "metadata.csv"
    sidecar.write_text("filename,method,unit,description\nwith-sidecar.csv,Illustrative::Air emissions,kg eq,Original\n", encoding="utf-8")
    open_project_view(page, "Impact categories")
    page.get_by_role("button", name="Import and export", exact=True).click()
    page.get_by_label("Format", exact=True).select_option("bw2io-csv")
    page.get_by_label("Biosphere", exact=True).select_option("biosphere")
    with page.expect_file_chooser() as chooser:
        page.get_by_label("Files", exact=True).click()
    chooser.value.set_files([first, second, sidecar])
    review = page.get_by_role("button", name="Review import", exact=True)
    review.click()
    first_name = page.get_by_label("Method name for with-sidecar.csv")
    second_name = page.get_by_label("Method name for without-sidecar.csv")
    expect(first_name).to_have_value("Illustrative::Air emissions")
    expect(second_name).to_have_value("without-sidecar")
    expect(page.get_by_label("Description for with-sidecar.csv")).to_have_value("Original")
    expect(page.get_by_label("New name for Illustrative › Air emissions")).to_have_value("Illustrative::Air emissions")
    first_name.fill("Reviewed::First")
    second_name.fill("Reviewed::First")
    review.click()
    expect(page.locator("#message")).to_contain_text("unique Impact Category name")
    expect(page.get_by_role("button", name="Import categories", exact=True)).to_have_count(0)
    second_name.fill("Reviewed::Second")
    page.get_by_label("Unit for with-sidecar.csv").fill("kg first eq")
    page.get_by_label("Description for with-sidecar.csv").fill("Reviewed before import")
    page.get_by_label("Unit for without-sidecar.csv").fill("kg second eq")
    review.click()
    expect(page.get_by_text("2 categories ready · 2 linked factors · 2 unmatched factors")).to_be_visible()
    commit = page.get_by_role("button", name="Import categories", exact=True)
    expect(commit).to_be_disabled()
    with page.expect_download() as download:
        page.get_by_role("button", name="Download unmatched CSV").click()
    with download.value.path().open(encoding="utf-8", newline="") as exported:
        rows = list(csv.DictReader(exported))
    assert rows == [
        {"method": "Reviewed::First", "name": "Absent, dust", "categories": "air::urban", "amount": "1.25"},
        {"method": "Reviewed::Second", "name": "Absent, dust", "categories": "air::urban", "amount": "-3.5"},
    ]
    page.get_by_label("Skip unmatched factors").check()
    commit.click()
    expect(page.locator("#message")).to_have_text("2 Impact Categories imported.")
    main.get_by_label("Find impact categories").fill("Reviewed First")
    main.get_by_role("button", name="Search", exact=True).click()
    main.get_by_role("button", name="First", exact=True).click()
    expect(page.get_by_role("heading", name="Characterization factors · kg first eq")).to_be_visible()
    expect(page.get_by_text("Reviewed before import", exact=True)).to_be_visible()
    factor = page.get_by_role("row").filter(has_text="Mineral dust")
    expect(factor.get_by_role("cell", name="2", exact=True)).to_be_visible()
    print("bw2io metadata editing, unmatched-factor CSV, and reviewed publication passed.", flush=True)


def check_category_conflicts(page, root):
    main = page.get_by_role("main")
    workbook = Workbook()
    factors = workbook.active
    factors.title = "CFs"
    factors.append(["method", "flow", "amount"])
    factors.append(["Reviewed::First", "Mineral dust", 3])
    factors.append(["Reviewed::Second", "Mineral dust", 8])
    metadata = workbook.create_sheet("Impact categories")
    metadata.append(["method", "unit", "description"])
    metadata.append(["Reviewed::First", "kg imported first eq", "Renamed individually"])
    metadata.append(["Reviewed::Second", "kg imported second eq", "Renamed with the bulk prefix"])
    source = root / "conflicting-categories.xlsx"
    workbook.save(source)
    page.get_by_role("button", name="‹ Impact categories", exact=True).click()
    page.get_by_role("button", name="Import and export", exact=True).click()
    page.get_by_label("Format", exact=True).select_option("ab-xlsx")
    page.get_by_label("Biosphere", exact=True).select_option("biosphere")
    with page.expect_file_chooser() as chooser:
        page.get_by_label("Files", exact=True).click()
    chooser.value.set_files(source)
    review = page.get_by_role("button", name="Review import", exact=True)
    review.click()
    first = page.get_by_label("New name for Reviewed › First")
    second = page.get_by_label("New name for Reviewed › Second")
    expect(second).to_have_value("Reviewed::Second")
    first.fill("Manual::First")
    second.fill("Manual::First")
    review.click()
    expect(page.locator("#message")).to_contain_text("imported names must be unique")
    second.fill("Reviewed::Second")
    conflict = page.get_by_label("Existing names", exact=True)
    conflict.select_option("overwrite")
    review.click()
    commit = page.get_by_role("button", name="Import categories", exact=True)
    expect(commit).to_be_enabled()
    page.get_by_text("Categories to import", exact=True).click()
    expect(page.get_by_text("Reviewed › Second (replace existing)", exact=True)).to_be_visible()
    confirmations = []

    def decline_replacement(dialog):
        confirmations.append(dialog.message)
        dialog.dismiss()

    page.once("dialog", decline_replacement)
    commit.click()
    assert confirmations == ["Replace 1 existing Impact Category?"]
    conflict.select_option("rename_prefix")
    page.get_by_label("Prefix", exact=True).fill("Imported")
    review.click()
    expect(first).to_have_value("Manual::First")
    expect(commit).to_be_enabled()
    page.get_by_text("Categories to import", exact=True).click()
    expect(page.get_by_text("Manual › First", exact=True)).to_be_visible()
    expect(page.get_by_text("Imported › Reviewed › Second", exact=True)).to_be_visible()
    commit.click()
    expect(page.locator("#message")).to_have_text("2 Impact Categories imported.")

    for query, label, unit, amount in (
        ("Manual First", "First", "kg imported first eq", "3"),
        ("Imported Reviewed Second", "Second", "kg imported second eq", "8"),
        ("Reviewed First", "First", "kg first eq", "2"),
    ):
        open_project_view(page, "Impact categories")
        main.get_by_label("Find impact categories").fill(query)
        main.get_by_role("button", name="Search", exact=True).click()
        main.get_by_role("button", name=label, exact=True).click()
        expect(page.get_by_role("heading", name=f"Characterization factors · {unit}")).to_be_visible()
        expect(page.get_by_role("row").filter(has_text="Mineral dust").get_by_role("cell", name=amount, exact=True)).to_be_visible()
    print("Individual AB conflict renames, the bulk prefix, and exact overwrite confirmation passed.", flush=True)


def prepare_project_restore(page):
    page.get_by_role("button", name="Prepare backup restore", exact=True).click()
    expect(page.get_by_role("heading", name="Jobs", exact=True)).to_be_visible()
    return page.get_by_role("row").filter(has=page.get_by_role("cell", name="Prepare Project restore", exact=True)).first


def check_project_management(page, root, backup, active_project):
    from bw_processing import safe_filename

    manage = page.get_by_role("button", name="Manage Projects", exact=True)
    message = page.locator("#message")
    project = page.locator("#project")
    create = page.locator("section").filter(has=page.get_by_role("heading", name="Create or duplicate", exact=True))
    manage.click()
    legacy = page.get_by_role("row", name=re.compile("Legacy quarry"))
    expect(legacy.get_by_role("cell", name="Legacy", exact=True)).to_be_visible()
    expected_path = (root / "Brightway data" / safe_filename("Legacy quarry")).resolve()
    expect(legacy.get_by_title(str(expected_path), exact=True)).to_have_text(str(expected_path), use_inner_text=False)
    version = page.get_by_role("button", name="Brightway version", exact=True)
    version.click()
    expect(page.get_by_role("columnheader", name="Brightway version", exact=True)).to_have_attribute("aria-sort", "ascending")
    registry = page.locator("section").filter(has=page.get_by_role("heading", name="Registered Projects", exact=True))
    expect(registry.get_by_role("row").filter(has_text=active_project).get_by_text("Active", exact=True)).to_be_visible()
    expect(registry.get_by_role("row").filter(has_text="Alpine materials").get_by_text("Startup", exact=True)).to_be_visible()
    registry.get_by_text("Project table options", exact=True).click()
    filter_column = registry.get_by_label("Filter Project column", exact=True)
    term = registry.get_by_role("searchbox", name="Contains", exact=True)
    apply = registry.get_by_role("button", name="Apply filter", exact=True)
    chosen = legacy.get_by_role("checkbox", name="Select Project Legacy quarry")
    chosen.check()
    filter_column.select_option("name")
    term.fill("^ARCHIVE$")
    apply.click()
    expect(legacy).to_have_count(0)
    expect(registry.get_by_role("cell", name="Archive", exact=True)).to_be_visible()
    remove = registry.get_by_role("button", name="Remove selected Projects", exact=True)
    with page.expect_event("dialog") as cancelled:
        page.once("dialog", lambda dialog: dialog.dismiss())
        remove.click()
    assert cancelled.value.message == "Remove Project “Legacy quarry” from the list?"
    registry.get_by_role("button", name="Clear filters", exact=True).click()
    registry.get_by_label("Group Projects by", exact=True).select_option("version")
    group = registry.get_by_role("button", name="Legacy", exact=True)
    group.click()
    expect(chosen).to_be_hidden()
    group.click()
    expect(chosen).to_be_checked()
    registry.get_by_text("Columns", exact=True).click()
    directory = registry.get_by_role("checkbox", name="Data directory", exact=True)
    directory.uncheck()
    expect(registry.get_by_role("columnheader", name="Data directory", exact=True)).to_have_count(0)
    directory.check()
    expect(legacy.get_by_title(str(expected_path), exact=True)).to_be_visible()
    chosen.uncheck()

    if os.environ.get("AB_TEST_ISOLATED_APPDATA") == "1":
        templates = page.locator("section").filter(has=page.get_by_role("heading", name="Project templates", exact=True))
        templates.get_by_role("combobox", name="Source Project", exact=True).select_option("Legacy quarry")
        template = f"Legacy quarry {root.name}"
        templates.get_by_label("Template name", exact=True).fill(template)
        templates.get_by_role("button", name="Save Project as template", exact=True).click()
        expect(message).to_have_text("Project template saved.")
        expect(templates.get_by_role("combobox", name="Local template", exact=True)
               .get_by_role("option", name=template, exact=True)).to_have_count(1)
        expect(project).to_have_value(active_project)
        check_template_table(page, root, backup, active_project, template)

    malformed = root / "malformed.tar.gz"
    malformed.write_bytes(b"not a Project archive")
    page.get_by_label("Brightway Project backup").set_input_files(malformed)
    page.get_by_label("Restore as").fill("Invalid restore")
    prepare_project_restore(page)
    expect(page.get_by_role("row").filter(has_text="valid Brightway Project backup")).to_be_visible()
    expect(project).to_have_value(active_project)
    expect(project.locator('option[value="Invalid restore"]')).to_have_count(0)

    manage.click()
    page.get_by_label("Brightway Project backup").set_input_files(backup)
    page.get_by_label("Restore as").fill(active_project)
    prepare_project_restore(page).get_by_role("button", name="Review Project restore", exact=True).click()
    restore_panel = page.locator("section").filter(has=page.get_by_role("heading", name="Prepared Project", exact=True))
    restore_panel.get_by_role("button", name="Restore Project", exact=True).click()
    expect(message).to_contain_text("already exists. Choose another name.")
    expect(project).to_have_value(active_project)

    inactive = "Restored without switching"
    restore_panel.get_by_label("Restore as").fill(inactive)
    activation = restore_panel.get_by_label("Open Project after import", exact=True)
    expect(activation).to_be_checked()
    activation.uncheck()
    restore_panel.get_by_role("button", name="Restore Project", exact=True).click()
    expect(message).to_have_text("Project restored.")
    expect(project).to_have_value(active_project)
    expect(project.locator(f'option[value="{inactive}"]')).to_have_count(1)

    copy = "Disposable quarry copy"
    project.select_option("Archive")
    expect(page).to_have_title("Archive · Activity Hub")
    manage.click()
    create.get_by_label("New Project name").fill(copy)
    create.get_by_role("combobox", name="Project action").select_option("duplicate")
    create.get_by_role("combobox", name="Project to duplicate", exact=True).select_option(active_project)
    create.get_by_role("button", name="Continue", exact=True).click()
    expect(project).to_have_value(copy)
    open_project_view(page, "Databases")
    page.get_by_role("button", name="inventory", exact=True).click()
    page.get_by_role("button", name="Stone quarry", exact=True).click()
    amount = page.get_by_role("spinbutton", name=re.compile("Mineral dust"))
    expect(amount).to_have_value("2")
    amount.fill("3")
    amount.press("Enter")
    expect(message).to_have_text("Flow amount saved.")

    manage.click()
    empty = "Disposable empty Project"
    create.get_by_label("New Project name").fill(empty)
    create.get_by_role("button", name="Continue", exact=True).click()
    expect(project).to_have_value(empty)
    open_project_view(page, "Databases")
    expect(page.get_by_role("button", name="inventory", exact=True)).to_have_count(0)
    manage.click()
    retained = "Keep the Project data"
    create.get_by_label("New Project name").fill(retained)
    create.get_by_role("button", name="Continue", exact=True).click()
    expect(project).to_have_value(retained)

    remove = page.get_by_role("button", name="Remove selected Projects", exact=True)
    delete_data = page.get_by_label("Delete Project data from disk")
    copy_files = root / "Brightway data" / safe_filename(copy)
    empty_files = root / "Brightway data" / safe_filename(empty)
    retained_files = root / "Brightway data" / safe_filename(retained)
    assert all(path.is_dir() for path in (copy_files, empty_files, retained_files))

    page.get_by_role("checkbox", name=f"Select Project {copy}", exact=True).check()
    exact_message = f"Remove Project “{copy}” from the list?"
    with page.expect_event("dialog") as cancelled:
        page.once("dialog", lambda dialog: dialog.dismiss())
        remove.click()
    assert cancelled.value.message == exact_message
    expect(project.locator(f'option[value="{copy}"]')).to_have_count(1)

    startup = page.get_by_role("checkbox", name="Select Project Alpine materials", exact=True)
    startup.check()
    page.once("dialog", lambda dialog: dialog.accept())
    remove.click()
    expect(message).to_contain_text("Choose another startup Project")
    expect(project.locator(f'option[value="{copy}"]')).to_have_count(1)
    startup.uncheck()

    page.get_by_role("checkbox", name=f"Select Project {retained}", exact=True).check()
    with page.expect_event("dialog") as unlisted:
        page.once("dialog", lambda dialog: dialog.accept())
        remove.click()
    assert unlisted.value.message.splitlines() == ["Remove these Projects from the list?", "", copy, retained]
    expect(project.locator(f'option[value="{copy}"]')).to_have_count(0)
    expect(project.locator(f'option[value="{retained}"]')).to_have_count(0)
    assert copy_files.is_dir() and retained_files.is_dir()

    page.get_by_role("checkbox", name=f"Select Project {empty}", exact=True).check()
    delete_data.check()
    with page.expect_event("dialog") as deleted:
        page.once("dialog", lambda dialog: dialog.accept())
        remove.click()
    assert deleted.value.message == f"Permanently delete Project “{empty}” and its data?"
    expect(project.locator(f'option[value="{empty}"]')).to_have_count(0)
    assert not empty_files.exists()

    project.select_option(active_project)
    expect(page).to_have_title(f"{active_project} · Activity Hub")
    open_project_view(page, "Databases")
    page.get_by_role("button", name="inventory", exact=True).click()
    page.get_by_role("button", name="Stone quarry", exact=True).click()
    expect(amount).to_have_value("2")
    print("Project management verified format and directory, restore without switching, inactive Project duplication, and single and batch removal.", flush=True)


def check_factor_batches(page, origin, token):
    headers = {"Authorization": f"Bearer {token}"}
    state = page.request.get(f"{origin}/api/project", headers=headers, fail_on_status_code=True).json()
    context = {key: state[key] for key in ("project", "revision")}

    def post(path, **values):
        return page.request.post(f"{origin}/api/{path}", headers=headers,
                                 data={**context, **values}, fail_on_status_code=True).json()

    title = "Factor batch smoke"
    database = "Factor batch inventory"
    post("database/manage", operation="create", name=database)
    for suffix in ("dust", "vapor"):
        post("activity/manage", operation="create", database=database, type="emission",
             name=f"Factor batch {suffix}", unit="kilogram")
    post("impact-category/manage", operation="create", name=[title], unit="kg eq")
    open_project_view(page, "Impact categories")
    page.get_by_role("button", name=title, exact=True).click()
    factors = page.get_by_role("region", name="Characterization factors", exact=True)
    expect(factors.get_by_role("button", name="Add factor", exact=True)).to_have_count(0)
    page.get_by_role("button", name="Edit Impact Category", exact=True).click()
    page.get_by_role("button", name="Category actions", exact=True).click()
    for action in ("Edit metadata", "Rename", "Duplicate", "Delete"):
        expect(page.get_by_role("button", name=action, exact=True)).to_be_visible()
    factors.get_by_text("Find elementary flows to drag", exact=True).click()
    factors.get_by_label("Elementary flow search").fill("Factor batch")
    factors.get_by_role("button", name="Find elementary flows", exact=True).click()
    sources = factors.locator(".flow-provider-source")
    expect(sources).to_have_count(2)
    for source in (sources.first, sources.last):
        source.get_by_role("checkbox").check()
    sources.first.locator(".provider-pointer-drag").drag_to(
        factors.get_by_text("Drop elementary flows here to add site-generic factors.", exact=True)
    )
    expect(page.locator("#message")).to_have_text("Added 2 characterization factors.")
    rows = factors.locator("tbody tr")
    expect(rows).to_have_count(2)
    for row in (rows.first, rows.last):
        expect(row.locator("td.numeric")).to_have_text("0")
        row.get_by_role("checkbox").check()
    factors.get_by_role("button", name="Edit selected uncertainty", exact=True).click()
    editor = page.locator(".activity-editor").filter(has=page.get_by_role("heading", name="Uncertainty for 2 selected factors", exact=True))
    editor.get_by_label("Distribution", exact=True).select_option("3")
    editor.get_by_label(re.compile(r"Mean / location")).fill("1")
    editor.get_by_label(re.compile(r"Scale")).fill("0.5")
    editor.get_by_role("button", name="Save uncertainty", exact=True).click()
    expect(page.locator("#message")).to_have_text("Updated uncertainty for 2 characterization factors.")
    for row in (rows.first, rows.last):
        expect(row.locator("td.numeric")).to_have_text("0")
        expect(row.get_by_role("button", name=re.compile("View uncertainty"))).to_have_text(re.compile("Normal"))
        row.get_by_role("checkbox").check()
    sort = factors.get_by_role("button", name="Elementary flow", exact=True)
    sort.press("Enter")
    expect(sort).to_be_focused()
    expect(rows.first).to_contain_text("Factor batch dust")
    sort.click()
    expect(rows.first).to_contain_text("Factor batch vapor")
    expect(rows.first.get_by_role("checkbox")).to_be_checked()

    open_options(factors, "Factor table options")
    term = factors.get_by_label("Contains", exact=True)
    term.fill("[")
    term.press("Enter")
    expect(page.locator("#message")).to_contain_text("Check the filter")
    expect(rows).to_have_count(2)
    term.fill("DUST")
    term.press("Enter")
    expect(rows).to_have_count(1)
    expect(rows.first.get_by_role("checkbox")).to_be_checked()
    expect(factors.get_by_role("button", name="Delete selected factors (2)", exact=True)).to_be_enabled()
    group = factors.get_by_label("Group factors by", exact=True)
    group.select_option("database")
    branch = factors.get_by_role("button", name=database, exact=True)
    expect(branch).to_have_attribute("aria-expanded", "true")
    branch.click()
    expect(factors.get_by_role("button", name="Factor batch dust", exact=True)).to_have_count(0)
    branch.click()
    factors.get_by_text("Columns", exact=True).click()
    factors.get_by_role("checkbox", name="Flow unit", exact=True).uncheck()
    expect(factors.get_by_role("columnheader", name="Flow unit", exact=True)).to_have_count(0)
    factors.get_by_role("button", name="Edit amount for Factor batch dust, Site generic", exact=True).click()
    editor = page.locator(".activity-editor")
    editor.get_by_label("Amount (kg eq)", exact=True).fill("-2")
    editor.get_by_role("button", name="Save factor", exact=True).click()
    expect(factors.get_by_role("button", name="Edit amount for Factor batch dust, Site generic", exact=True)).to_have_text("-2")
    expect(term).to_have_value("DUST")
    expect(group).to_have_value("database")
    expect(factors.get_by_role("columnheader", name="Flow unit", exact=True)).to_have_count(0)
    expect(factors.get_by_role("button", name="Factor batch vapor", exact=True)).to_have_count(0)
    factors.get_by_role("button", name="Clear filters", exact=True).click()
    expect(factors.get_by_role("button", name="Edit amount for Factor batch vapor, Site generic", exact=True)).to_have_text("0")
    group.select_option("")
    expect(rows).to_have_count(2)
    for row in (rows.first, rows.last):
        row.get_by_role("checkbox").check()

    remove = factors.get_by_role("button", name="Delete selected factors (2)", exact=True)
    page.once("dialog", lambda dialog: dialog.dismiss())
    remove.click()
    expect(rows).to_have_count(2)
    expect(remove).to_be_enabled()
    page.once("dialog", lambda dialog: dialog.accept())
    remove.click()
    expect(page.locator("#message")).to_have_text("Deleted 2 characterization factors.")
    expect(rows).to_have_count(0)
    page.get_by_role("button", name="Done editing", exact=True).click()
    expect(page.get_by_role("button", name="Edit Impact Category", exact=True)).to_be_focused()
    expect(factors.get_by_role("button", name="Add factor", exact=True)).to_have_count(0)
    print("Characterization factor batches covered drops, uncertainty, and confirmed deletion.", flush=True)
    print("Characterization factor filters, grouping and hidden columns persisted through a signed edit, and filtering retained the selected rows.",
          flush=True)


def check_setup_concurrency(page, origin, token):
    headers = {"Authorization": f"Bearer {token}"}
    state = page.request.get(f"{origin}/api/project", headers=headers, fail_on_status_code=True).json()
    context = {key: state[key] for key in ("project", "revision")}
    name = "Setup concurrency check"

    def setup_operation(**values):
        return page.request.post(f"{origin}/api/calculation/setup", headers=headers,
                                 data={**context, **values}, fail_on_status_code=True)

    def draft_response(response):
        return response.url == f"{origin}/api/project/draft" and response.request.method == "POST"

    setup_operation(operation="duplicate", name="Quarry assessment", destination=name)
    first, second = page.context.new_page(), page.context.new_page()
    try:
        for tab in (first, second):
            tab.goto(f"{origin}/#{token}")
            open_project_view(tab, "Calculation setups")
            tab.get_by_role("button", name=name, exact=True).click()
        first_flows = first.get_by_role("region", name="Reference flows", exact=True)
        grouped_action(first_flows, "Actions for reference flow 1", "Edit").click()
        amount = first.locator("input[form=setup-demand-form]")
        with first.expect_response(draft_response) as dirty:
            amount.fill("7")
        assert dirty.value.ok
        with second.expect_event("dialog") as warning:
            second.once("dialog", lambda dialog: dialog.dismiss())
            second.locator("#project").select_option("Archive")
        assert "unsaved edits" in warning.value.message
        expect(second.locator("#project")).to_have_value(context["project"])
        expect(amount).to_have_value("7")
        with first.expect_response(draft_response) as clean:
            first.locator(".activity-editor").get_by_role("button", name="Cancel", exact=True).click()
        assert clean.value.ok

        second_flows = second.get_by_role("region", name="Reference flows", exact=True)
        grouped_action(second_flows, "Actions for reference flow 1", "Edit").click()
        second.locator("input[form=setup-demand-form]").fill("7")
        second.get_by_role("button", name="Save reference flow", exact=True).click()
        expect(second_flows).to_contain_text("7 kilogram")
        expect(first_flows).to_contain_text("2 kilogram")
        with first.expect_response(f"{origin}/api/calculation") as stale:
            first.get_by_role("button", name="Run calculation", exact=True).click()
        assert stale.value.status == 409 and stale.value.json()["code"] == "setup-changed"
        expect(first.locator("#message")).to_contain_text("Reopen it before calculating")
        first.reload()
        expect(first_flows).to_contain_text("7 kilogram")
        first.get_by_role("button", name="Run calculation", exact=True).click()
        ranking = first.get_by_role("group", name="Filtered results", exact=True)
        expect(ranking.get_by_role("button", name=re.compile(r"^Stone quarry.*: 21 kg eq$"))).to_be_visible(timeout=30_000)
    finally:
        first.close()
        second.close()
    current = page.request.get(f"{origin}/api/calculation/setup", params={"name": name}, headers=headers,
                               fail_on_status_code=True).json()
    setup_operation(operation="delete", name=name, version=current["version"], confirmed=True)
    print("Two tabs preserved an unsaved setup and blocked a stale calculation. Reopening returned the updated score.", flush=True)


def check_setup_table_controls(page, origin, token):
    headers = {"Authorization": f"Bearer {token}"}

    def get(route, **params):
        return page.request.get(f"{origin}/api/{route}", headers=headers, params=params, fail_on_status_code=True).json()

    state = get("project")
    context = {key: state[key] for key in ("project", "revision")}

    def post(route, **values):
        return page.request.post(f"{origin}/api/{route}", headers=headers, data={**context, **values},
                                 fail_on_status_code=True).json()

    [stone] = [item for item in get("activities", database="inventory")["activities"] if item["name"] == "Stone quarry"]
    database = "Reference filter database"
    post("database/manage", operation="create", name=database, backend="sqlite")
    alternate = post("activity/manage", operation="create", name="River gravel", location="FR", type="process", database=database)
    name = "Setup table controls"
    route = "calculation/setup"
    model = post(route, operation="duplicate", name="Quarry assessment", destination=name)
    model = post(route, operation="add", name=name, version=model["version"], kind="inv",
                 entries=[{"id": stone["id"], "amount": 5}, {"id": alternate["id"], "amount": 3}])
    model = post(route, operation="add", name=name, version=model["version"], kind="inv", entries=[{"id": stone["id"], "amount": 8}])
    extra_category = ["Illustrative", "Secondary category"]
    post("impact-category/manage", operation="duplicate", name=["Illustrative", "Air emissions"], destination=extra_category)
    post(route, operation="add", name=name, version=model["version"], kind="ia", category=extra_category)
    page.goto(f"{origin}/?{urlencode({'setup': name})}#{token}")

    demands = page.get_by_role("region", name="Reference flows", exact=True)
    open_options(demands, "Reference flow table options")
    demand_filter = demands.get_by_label("Filter reference flow column", exact=True)
    term = demands.get_by_label("Contains", exact=True)
    demand_filter.select_option("database")
    term.fill(database.lower())
    term.press("Enter")
    second = demands.get_by_role("checkbox", name="Include reference flow 2", exact=True)
    expect(second).to_be_checked()
    expect(demands.get_by_role("checkbox", name="Include reference flow 1", exact=True)).to_have_count(0)
    demand_filter.select_option("amount")
    term.fill("^5$")
    term.press("Enter")
    expect(demands.get_by_text("No setup rows match these filters.", exact=True)).to_be_visible()
    term.fill("^3$")
    term.press("Enter")
    expect(second).to_be_checked()

    demands.get_by_text("Columns", exact=True).click()
    demands.get_by_role("checkbox", name="Product", exact=True).check()
    demands.get_by_role("checkbox", name="Demand", exact=True).uncheck()
    expect(demands.get_by_role("columnheader", name="Demand", exact=True)).to_have_count(0)
    expect(demands.get_by_role("cell", name=re.compile("River gravel"))).to_contain_text("stone")
    demands.get_by_text("Flow actions", exact=True).click()
    flow_menus = demands.get_by_role("button", name=re.compile("^Flow actions for "))
    expect(flow_menus).to_have_count(2)
    for trigger in flow_menus.all():
        trigger.click()
        handoff = demands.get_by_role("button", name="Open flow in TRAILS", exact=True)
        expect(handoff).to_be_visible()
        handoff.press("Escape")
    group = demands.get_by_label("Group reference flows by", exact=True)
    group.select_option("database")
    branch = demands.get_by_role("button", name=f"inventory + {database}", exact=True)
    expect(branch).to_be_visible()
    branch.click()
    expect(second).to_have_count(0)
    branch.click()
    second.uncheck()
    expect(second).not_to_be_checked()
    expect(group).to_have_value("database")
    expect(term).to_have_value("^3$")
    flagged = get(route, name=name)
    assert [row["active"] for row in flagged["demands"]] == [True, False, True]

    demands.get_by_role("button", name="Clear filters", exact=True).click()
    first_row = demands.get_by_role("row").filter(has=page.get_by_role("checkbox", name="Include reference flow 1", exact=True))
    grip = demands.get_by_role("button", name="Select reference flow 2", exact=True)
    first_row.evaluate("row => row.scrollIntoView({block: 'center', inline: 'nearest'})")
    expect(first_row).to_be_in_viewport()
    expect(grip).to_be_in_viewport()
    with page.expect_response(lambda response: response.url == f"{origin}/api/{route}" and response.request.method == "POST") as moved:
        grip.drag_to(first_row, target_position={"x": 18, "y": first_row.bounding_box()["height"] / 4})
    assert moved.value.ok
    expect(demands.get_by_role("checkbox", name="Include reference flow 1", exact=True)).not_to_be_checked()
    reordered = get(route, name=name)
    assert reordered["demands"] == [flagged["demands"][index] for index in (1, 0, 2)]

    categories = page.get_by_role("region", name="Impact categories", exact=True)
    open_options(categories, "Impact category table options")
    category_term = categories.get_by_label("Contains", exact=True)
    category_term.fill("secondary")
    category_term.press("Enter")
    categories.get_by_label("Group impact categories by", exact=True).select_option("unit")
    expect(categories.get_by_role("button", name="kg eq", exact=True)).to_be_visible()
    categories.get_by_text("Columns", exact=True).click()
    categories.get_by_role("checkbox", name="Factors", exact=True).check()
    expect(categories.get_by_role("columnheader", name="Factors", exact=True)).to_be_visible()
    include = categories.get_by_role("checkbox", name="Include impact category 2", exact=True)
    include.uncheck()
    expect(include).not_to_be_checked()
    expect(category_term).to_have_value("secondary")
    assert [row["active"] for row in get(route, name=name)["categories"]] == [True, False]
    demands.get_by_role("checkbox", name="Include reference flow 1", exact=True).check()
    page.reload()
    entry = demands.get_by_role("button", name=re.compile(r"^Flow actions for River gravel.*entry 2$"))
    entry.click()
    demands.get_by_role("button", name="Open flow in TRAILS", exact=True).click()
    expect(page.get_by_role("heading", name="TRAILS", level=1, exact=True)).to_be_visible()
    expect(page.get_by_text(re.compile(r"Captured reference flow · 3 .*River gravel"))).to_be_visible()
    assert parse_qs(urlsplit(page.url).query)["project"] == [state["project"]]
    print("Setup column filters, grouping and visibility retained the original row indices, composite demand, and inclusion during edits and a grouped drop.",
          flush=True)


def check_setup_selection(page, origin, token):
    headers = {"Authorization": f"Bearer {token}"}
    state = page.request.get(f"{origin}/api/project", headers=headers, fail_on_status_code=True).json()
    context = {key: state[key] for key in ("project", "revision")}
    names = ["Review quarry setup", "Temporary quarry setup"]
    for name in names:
        page.request.post(f"{origin}/api/calculation/setup", headers=headers, fail_on_status_code=True,
                          data={**context, "operation": "duplicate", "name": "Quarry assessment", "destination": name})
    open_project_view(page, "Calculation setups")
    list_panel = page.locator("section").filter(has=page.get_by_role("heading", name="Saved setups", exact=True))
    for column in ("Reference flows", "Impact categories"):
        expect(list_panel.get_by_role("columnheader", name=column, exact=True)).to_be_visible()
    for name in names:
        list_panel.get_by_role("checkbox", name=f"Select setup {name}", exact=True).check()
    list_panel.get_by_role("button", name="Open selected setups (2)", exact=True).click()
    expect(page.get_by_role("heading", name=names[0], exact=True)).to_be_visible()
    open_views = page.get_by_role("navigation", name="Open views")
    for name in names:
        expect(open_views.get_by_role("button", name=f"Setup: {name}", exact=True)).to_be_visible()

    open_project_view(page, "Calculation setups")
    for name in names:
        list_panel.get_by_role("checkbox", name=f"Select setup {name}", exact=True).check()
    remove = list_panel.get_by_role("button", name="Delete selected setups", exact=True)
    confirmations = []

    def respond_to_confirmation(dialog):
        confirmations.append(dialog.message.splitlines()[2:])
        if len(confirmations) == 1:
            dialog.dismiss()
        else:
            dialog.accept()

    page.context.on("dialog", respond_to_confirmation)
    try:
        remove.click()
        expect(remove).to_be_enabled()
        for name in names:
            expect(list_panel.get_by_role("checkbox", name=f"Select setup {name}", exact=True)).to_be_checked()
        remove.click()
        expect(page.locator("#message")).to_have_text("Deleted 2 calculation setups.")
    finally:
        page.context.remove_listener("dialog", respond_to_confirmation)
    assert confirmations == [names, names]
    for name in names:
        expect(open_views.get_by_role("button", name=f"Setup: {name}", exact=True)).to_have_count(0)
        expect(list_panel.get_by_role("button", name=name, exact=True)).to_have_count(0)
    expect(list_panel.get_by_role("button", name="Quarry assessment", exact=True)).to_be_visible()
    print("Saved setup counts, batch opening, cancellation, and reviewed deletion passed.", flush=True)


def check_database_batches(page, origin, token):
    headers = {"Authorization": f"Bearer {token}"}
    state = page.request.get(f"{origin}/api/project", headers=headers, fail_on_status_code=True).json()
    context = {key: state[key] for key in ("project", "revision")}

    def post(path, **values):
        return page.request.post(f"{origin}/api/{path}", headers=headers,
                                 data={**context, **values}, fail_on_status_code=True).json()

    names = ["Batch Granite", "Batch Sand"]
    for name in names:
        post("database/manage", operation="duplicate", name="inventory", target=name, backend="sqlite")
    post("parameters", operation="create", scope="database", database=names[0], name="batch_scale", amount=2)
    [copied] = page.request.get(f"{origin}/api/activities", params={"database": names[0]},
                                headers=headers, fail_on_status_code=True).json()["activities"]
    post("activity/manage", operation="edit", id=copied["id"], name="Batch quarry")
    page.reload()
    expect(page.locator("#project")).to_have_value(state["project"])

    open_project_view(page, "Databases")
    grid = page.get_by_role("region", name="Database list", exact=True)
    options = open_options(page.get_by_role("main"), "Table options")
    for name in ("Dependencies", "Default allocation", "Last modified"):
        options.locator("..").get_by_role("checkbox", name=name, exact=True).check()
        expect(grid.get_by_role("columnheader", name=name, exact=True)).to_be_visible()
    options.press("Escape")
    source = grid.get_by_role("row").filter(has=page.get_by_role("button", name="inventory", exact=True))
    expect(source.get_by_role("cell", name="biosphere", exact=True)).to_be_visible()
    expect(source.locator("time")).to_have_attribute("datetime", re.compile(r"^\d{4}-\d{2}-\d{2}T"))
    page.get_by_role("button", name=names[0], exact=True).click()
    page.get_by_role("button", name="Batch quarry", exact=True).click()
    expect(page.get_by_role("heading", name="Batch quarry", exact=True)).to_be_visible()
    activity = page.get_by_role("navigation", name="Open views").get_by_role("button", name="Activity: Batch quarry", exact=True)

    def select_databases():
        open_project_view(page, "Databases")
        for name in names:
            page.get_by_role("checkbox", name=f"Select database {name}", exact=True).check()

    select_databases()
    page.get_by_role("button", name="Export selected databases", exact=True).click()
    selected = page.get_by_label("Databases to export", exact=True)
    expect(selected.locator("option:checked")).to_have_text(names)
    expect(selected).to_be_focused()
    start = page.get_by_role("button", name="Start export", exact=True)
    start.click()
    downloaded = download_inventory_result(page, "Export 2 databases to Excel")
    with ZipFile(downloaded.path()) as archive:
        assert archive.namelist() == ["Batch-Granite.xlsx", "Batch-Sand.xlsx"]
        for item, name in zip(archive.namelist(), names, strict=True):
            workbook = load_workbook(BytesIO(archive.read(item)), read_only=True)
            try:
                assert workbook.active["B1"].value == name
            finally:
                workbook.close()

    select_databases()
    page.get_by_role("button", name="Export selected databases", exact=True).click()
    page.get_by_label("File format", exact=True).select_option("bw2package")
    warnings = []

    def dismiss_warning(dialog):
        warnings.append(dialog.message)
        dialog.dismiss()

    page.once("dialog", dismiss_warning)
    start.click()
    expect(start).to_be_enabled()
    assert len(warnings) == 1 and "Batch Granite" in warnings[0] and "Batch Sand" not in warnings[0]
    expect(selected.locator("option:checked")).to_have_text(names)
    page.once("dialog", lambda dialog: dialog.accept())
    start.click()
    downloaded = download_inventory_result(page, "Export 2 databases to Brightway package")
    with ZipFile(downloaded.path()) as archive:
        assert archive.namelist() == ["Batch-Granite.bw2package", "Batch-Sand.bw2package"]

    select_databases()
    checkbox = page.get_by_role("checkbox", name="Select database Batch Granite", exact=True)
    prompts = []

    def cancel_deletion(dialog):
        prompts.append(dialog.message)
        dialog.dismiss()

    page.once("dialog", cancel_deletion)
    checkbox.press("Delete")
    assert len(prompts) == 1 and "Delete 2 databases" in prompts[0] and all(name in prompts[0] for name in names)
    expect(checkbox).to_be_checked()
    expect(activity).to_have_count(1)
    page.once("dialog", lambda dialog: dialog.accept())
    checkbox.press("Delete")
    expect(page.locator("#message")).to_have_text("Deleted 2 databases.")
    expect(page.get_by_role("button", name=names[0], exact=True)).to_have_count(0)
    expect(page.get_by_role("button", name=names[1], exact=True)).to_have_count(0)
    expect(activity).to_have_count(0)
    expect(page.get_by_role("button", name="inventory", exact=True)).to_be_visible()
    print("Selected databases exported to both ZIP formats, and Delete preserved or removed them according to confirmation.", flush=True)


def check_category_tree_batches(page, origin, token):
    headers = {"Authorization": f"Bearer {token}"}
    state = page.request.get(f"{origin}/api/project", headers=headers, fail_on_status_code=True).json()
    context = {key: state[key] for key in ("project", "revision")}

    def post(path, **values):
        return page.request.post(f"{origin}/api/{path}", headers=headers,
                                 data={**context, **values}, fail_on_status_code=True).json()

    parent = "Tree batch smoke"
    child = "Nested category"
    paths = [[parent], [parent, child]]
    for name in paths:
        post("impact-category/manage", operation="create", name=name, unit="kg eq")
    other = [f"Other {parent}", child]
    post("impact-category/manage", operation="create", name=other, unit="g eq")
    setup = "Tree batch setup smoke"
    surviving = ["Illustrative", "Air emissions"]
    post("calculation/setup", operation="create", name=setup)
    post("calculation/setup", operation="add-many", name=setup, kind="ia", selection=[paths[0], surviving, paths[1]])
    post("calculation/setup", operation="enable", name=setup, kind="ia", row=1, active=False)

    opened = page.get_by_role("navigation", name="Open views")
    group = page.get_by_role("checkbox", name=f"Select categories under {parent}", exact=True)

    def select_branch():
        open_project_view(page, "Impact categories")
        group.check()

    select_branch()
    categories = page.locator("section").filter(has=page.get_by_role("heading", name="Categories", exact=True))
    category_options = categories.locator("details.inventory-column-options")
    filter_by = category_options.get_by_label("Filter category column", exact=True)
    term = category_options.get_by_role("searchbox", name="Contains", exact=True)
    grouping = category_options.get_by_label("Group categories by", exact=True)
    selected_child = categories.get_by_role("checkbox", name=f"Select {parent} › {child}", exact=True)

    def regroup_selection():
        open_options(category_options, "Category table options")
        filter_by.select_option("name")
        term.fill(f"^{child.upper()}$")
        term.press("Enter")
        filter_by.select_option("unit")
        term.fill("^KG EQ$")
        term.press("Enter")
        grouping.select_option("unit")
        method_group = categories.locator("summary").filter(has_text=re.compile(r"^kg eq$"))
        expect(method_group).to_be_visible()
        expect(selected_child).to_be_checked()
        expect(categories.get_by_role("checkbox", name=f"Select {' › '.join(other)}", exact=True)).to_have_count(0)
        method_group.click()
        expect(selected_child).to_be_hidden()
        method_group.click()
        expect(selected_child).to_be_checked()
        expect(page.get_by_role("button", name="Open selected categories (2)", exact=True)).to_be_visible()

    regroup_selection()
    category_options.get_by_text("Columns", exact=True).click()
    category_options.get_by_role("checkbox", name="Factors", exact=True).uncheck()
    expect(categories.locator(".category-metadata")).to_have_text("kg eq")
    grouping.select_option("")
    expect(categories.get_by_role("checkbox", name="Select categories under kg eq", exact=True)).to_have_count(0)
    category_options.get_by_role("checkbox", name="Name", exact=True).uncheck()
    expect(categories.get_by_role("button", name=f"Open {parent} › {child}", exact=True)).to_be_visible()
    category_options.get_by_role("checkbox", name="Name", exact=True).check()

    destination = "Filtered impact category drop"
    post("calculation/setup", operation="create", name=destination)
    mime = "application/x-activity-hub-categories"
    carried = categories.get_by_role("button", name=f"{parent} › {child}", exact=True).evaluate(
        """(button, mime) => {
          const dataTransfer = new DataTransfer();
          button.dispatchEvent(new DragEvent('dragstart', { bubbles: true, dataTransfer }));
          return dataTransfer.getData(mime);
        }""", mime,
    )
    assert json.loads(carried)["categories"] == paths
    target = page.context.new_page()
    try:
        target.goto(f"{origin}/?{urlencode({'setup': destination})}#{token}")
        drop_area = target.get_by_role("region", name="Impact categories", exact=True).locator(".setup-drop-zone")
        with target.expect_response(lambda response: response.url == f"{origin}/api/calculation/setup"
                                    and response.request.method == "POST") as added:
            drop_area.evaluate("""(element, [mime, carried]) => {
              const dataTransfer = new DataTransfer();
              dataTransfer.setData(mime, carried);
              element.dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer }));
            }""", [mime, carried])
        assert added.value.ok
        assert [row["name"] for row in added.value.json()["categories"]] == paths
    finally:
        target.close()

    page.get_by_role("button", name="Open selected categories (2)", exact=True).click()
    expect(page.get_by_role("heading", name=parent, exact=True)).to_be_visible()
    child_view = opened.get_by_role("button", name=f"Impact category: {parent} › {child}", exact=True)
    child_view.click()
    expect(page.get_by_role("heading", name=child, exact=True)).to_be_visible()

    select_branch()
    regroup_selection()
    page.get_by_role("button", name="Export selected categories", exact=True).click()
    selected = page.get_by_label("Categories to export", exact=True)
    expect(selected.locator("option:checked")).to_have_text([parent, f"{parent} › {child}"])
    with page.expect_download() as download:
        page.get_by_role("button", name="Download categories", exact=True).click()
    workbook = load_workbook(BytesIO(download.value.path().read_bytes()), read_only=True)
    try:
        methods = [row[0] for row in workbook["Impact categories"].iter_rows(min_row=2, values_only=True)]
        assert methods == [parent, f"{parent}::{child}"], methods
    finally:
        workbook.close()

    select_branch()
    remove = page.get_by_role("button", name="Delete selected categories", exact=True)
    page.once("dialog", lambda dialog: dialog.dismiss())
    remove.click()
    expect(group).to_be_checked()
    expect(child_view).to_have_count(1)
    page.once("dialog", lambda dialog: dialog.accept())
    remove.click()
    expect(page.locator("#message")).to_have_text("Deleted 2 impact categories.")
    expect(group).to_have_count(0)
    expect(child_view).to_have_count(0)
    current = page.request.get(f"{origin}/api/calculation/setup", params={"name": setup},
                               headers=headers, fail_on_status_code=True).json()
    assert [(row["name"], row["active"]) for row in current["categories"]] == [(surviving, False)]
    post("impact-category/manage", operation="delete-many", names=[other], confirmed=True)
    print("Filtered and regrouped Impact Categories kept both selected paths through opening, export, and a drop onto a setup.", flush=True)


def check_scenario_file_inclusion(page, origin, token):
    headers = {"Authorization": f"Bearer {token}"}

    def get(path, **params):
        return page.request.get(f"{origin}/api/{path}", params=params, headers=headers,
                                fail_on_status_code=True).json()

    project = get("project")
    context = {key: project[key] for key in ("project", "revision")}
    context["setup"] = "Quarry assessment"
    quarry = next(item for item in get("activities", database="inventory")["activities"] if item["name"] == "Stone quarry")
    dust = next(flow for flow in get("activity", id=quarry["id"])["flows"] if flow["providerCode"] == "dust" and flow["amount"] > 0)
    copied = page.request.post(f"{origin}/api/flow/manage", headers=headers,
                               data={**context, "activity": quarry["id"], "flow": dust["id"], "operation": "copy-sdf"},
                               fail_on_status_code=True).json()
    [exchange] = csv.DictReader(StringIO(copied["text"]), delimiter="\t")
    exchange.pop("amount")
    contents = StringIO()
    writer = csv.DictWriter(contents, fieldnames=[*exchange, "Low", "High"], delimiter=";")
    writer.writeheader()
    writer.writerow({**exchange, "Low": 2, "High": 4,
                     "from database": "Archived biosphere", "from key": repr(("Archived biosphere", "dust")),
                     "to database": "Old quarry model", "to key": repr(("Old quarry model", "stone"))})

    open_project_view(page, "Calculation setups")
    page.get_by_role("button", name=context["setup"], exact=True).click()
    page.get_by_label("Calculation mode", exact=True).select_option("scenario")
    scenario = page.locator("section.panel").filter(has=page.get_by_role("heading", name="Scenarios", exact=True))
    scenario.get_by_label("Scenario file", exact=True).set_input_files(
        {"name": "quarry.csv", "mimeType": "text/csv", "buffer": contents.getvalue().encode()}
    )
    upload = scenario.get_by_role("button", name="Load scenario file", exact=True)
    upload.click()
    links = scenario.get_by_role("group", name="Link scenario databases", exact=True)
    biosphere = links.get_by_label("Replacement for Archived biosphere", exact=True)
    expect(biosphere).to_be_focused()
    assert get("scenarios", setup=context["setup"])["files"] == []
    biosphere.select_option("inventory")
    links.get_by_label("Replacement for Old quarry model", exact=True).select_option("inventory")
    upload.click()
    report = scenario.get_by_role("group", name="Scenario link report", exact=True)
    expect(report.get_by_role("table")).to_contain_text("Mineral dust")
    expect(report).to_contain_text("quarry.csv · 1 failed exchange")
    assert get("scenarios", setup=context["setup"])["files"] == []
    report.get_by_label("Report format", exact=True).select_option("csv")
    with page.expect_download() as downloaded:
        report.get_by_role("button", name="Download link report", exact=True).click()
    assert downloaded.value.suggested_filename == "scenario-link-failures.csv"
    with Path(downloaded.value.path()).open(encoding="utf-8", newline="") as exported:
        [failed] = csv.DictReader(exported, delimiter=";")
    assert failed["from database"] == "Archived biosphere" and failed["High"] == "4"
    assert "Failed" not in failed
    report.get_by_label("Report rows", exact=True).select_option("all")
    report.get_by_label("Report format", exact=True).select_option("xlsx")
    with page.expect_download() as downloaded:
        report.get_by_role("button", name="Download link report", exact=True).click()
    assert downloaded.value.suggested_filename == "scenario-link-report.xlsx"
    workbook = load_workbook(BytesIO(downloaded.value.path().read_bytes()))
    headings, workbook_row = workbook.active.values
    assert dict(zip(headings, workbook_row))["Failed"] is True
    workbook.close()
    biosphere.select_option("biosphere")
    upload.click()
    expect(scenario.get_by_text("quarry.csv", exact=True)).to_be_visible()
    expect(links).to_be_hidden()
    expect(report).to_be_hidden()
    scenario.get_by_role("button", name="Replace file", exact=True).click()
    invalid_amounts = StringIO()
    writer = csv.DictWriter(invalid_amounts, fieldnames=[*exchange, "Low", "High"], delimiter=";")
    writer.writeheader()
    [original] = csv.DictReader(StringIO(contents.getvalue()), delimiter=";")
    writer.writerow({**original, "Low": "", "High": "not weighed"})
    scenario.get_by_label("Scenario file", exact=True).set_input_files(
        {"name": "quarry-typo.csv", "mimeType": "text/csv", "buffer": invalid_amounts.getvalue().encode()}
    )
    scenario.get_by_role("button", name="Replace scenario file", exact=True).click()
    amount_report = scenario.get_by_role("group", name="Scenario amount report", exact=True)
    expect(amount_report.get_by_role("table")).to_contain_text("High = not weighed")
    amount_report.get_by_label("Report format", exact=True).select_option("csv")
    with page.expect_download() as downloaded:
        amount_report.get_by_role("button", name="Download amount report", exact=True).click()
    assert downloaded.value.suggested_filename == "scenario-amount-failures.csv"
    with Path(downloaded.value.path()).open(encoding="utf-8", newline="") as exported:
        [failed] = csv.DictReader(exported, delimiter=";")
    assert (failed["Low"], failed["High"]) == ("", "not weighed")
    assert [file["name"] for file in get("scenarios", setup=context["setup"])["files"]] == ["quarry.csv"]
    scenario.get_by_role("button", name="Cancel replacement", exact=True).click()
    expect(amount_report).to_be_hidden()
    scenario.get_by_role("button", name="Replace file", exact=True).click()
    duplicates = StringIO()
    writer = csv.DictWriter(duplicates, fieldnames=[*exchange, "Low", "High"], delimiter=";")
    writer.writeheader()
    writer.writerows([{**original, "Low": 1, "High": 2}, original])
    scenario.get_by_label("Scenario file", exact=True).set_input_files(
        {"name": "quarry.csv", "mimeType": "text/csv", "buffer": duplicates.getvalue().encode()}
    )
    duplicate_dialog = page.get_by_role("dialog", name="Duplicate scenario exchanges", exact=True)
    scenario.get_by_role("button", name="Replace scenario file", exact=True).click()
    expect(duplicate_dialog).to_contain_text("The last row for each exchange takes precedence.")
    expect(duplicate_dialog.get_by_role("row").nth(2)).to_contain_text("Mineral dust")
    duplicate_dialog.get_by_role("button", name="Continue with duplicates", exact=True).click()
    expect(scenario.get_by_role("button", name="Replace scenario file", exact=True)).to_have_count(0)
    workbook = Workbook()
    workbook.active.append(["Transport assumptions"])
    draft = workbook.create_sheet("Draft transport")
    draft.append([*exchange, "Low", "Peak"])
    draft.append([*exchange.values(), 8, 9])
    sheet = workbook.create_sheet("Approved transport")
    sheet.append([*exchange, "Low", "Peak"])
    sheet.append([*exchange.values(), 3, 5])
    archived = BytesIO()
    workbook.save(archived)
    scenario.get_by_label("Scenario file", exact=True).set_input_files(
        {"name": "transport.xls", "mimeType": "application/vnd.ms-excel", "buffer": archived.getvalue()}
    )
    worksheets = scenario.get_by_label("Excel worksheet", exact=True)
    expect(worksheets.locator("option")).to_have_text(
        ["First matching worksheet", "Sheet", "Draft transport", "Approved transport"]
    )
    worksheets.select_option(label="Approved transport")
    scenario.get_by_role("button", name="Load scenario file", exact=True).click()
    expect(duplicate_dialog).to_contain_text("The later file in the setup takes precedence")
    expect(duplicate_dialog.get_by_role("button", name="Cancel", exact=True)).to_be_focused()
    page.keyboard.press("Escape")
    expect(duplicate_dialog).to_have_count(0)
    expect(scenario.get_by_label("Scenario file", exact=True)).to_be_focused()
    assert [file["name"] for file in get("scenarios", setup=context["setup"])["files"]] == ["quarry.csv"]
    scenario.get_by_label("Scenario file", exact=True).set_input_files(
        {"name": "transport.xls", "mimeType": "application/vnd.ms-excel", "buffer": archived.getvalue()}
    )
    expect(worksheets.locator("option")).to_have_text(
        ["First matching worksheet", "Sheet", "Draft transport", "Approved transport"]
    )
    worksheets.select_option(label="Approved transport")
    scenario.get_by_role("button", name="Load scenario file", exact=True).click()
    expect(duplicate_dialog.get_by_role("row").last).to_contain_text("2. transport.xls")
    duplicate_dialog.get_by_role("button", name="Continue with duplicates", exact=True).click()
    quarry_low = scenario.get_by_role("checkbox", name="Include Low from quarry.csv", exact=True)
    transport_low = scenario.get_by_role("checkbox", name="Include Low from transport.xls", exact=True)
    low_peak = scenario.get_by_role("checkbox", name="Low | Peak", exact=True)
    high_peak = scenario.get_by_role("checkbox", name="High | Peak", exact=True)
    quarry_low.uncheck()
    expect(low_peak).not_to_be_checked()
    transport_low.uncheck()
    expect(scenario.get_by_role("checkbox", name="High | Low", exact=True)).not_to_be_checked()
    quarry_low.check()
    expect(low_peak).to_be_checked()
    expect(scenario.get_by_role("checkbox", name="Low | Low", exact=True)).not_to_be_checked()
    low_peak.uncheck()
    expect(quarry_low).not_to_be_checked()
    quarry_table = scenario.get_by_role("row").filter(has=page.get_by_role("cell", name="quarry.csv", exact=True))
    open_options(quarry_table, "Scenario table options")
    scenario_filter = quarry_table.get_by_label("Contains", exact=True)
    scenario_filter.fill("^high$")
    scenario_filter.press("Enter")
    expect(quarry_low).to_have_count(0)
    expect(transport_low).to_be_visible()
    quarry_table.get_by_label("Group scenarios by", exact=True).select_option("status")
    included = quarry_table.get_by_role("button", name="Included", exact=True)
    expect(included).to_be_visible()
    included.click()
    expect(scenario.get_by_role("checkbox", name="Include High from quarry.csv", exact=True)).to_have_count(0)
    included.click()
    expect(scenario.get_by_role("checkbox", name="Include High from quarry.csv", exact=True)).to_be_checked()
    assert len(get("scenarios", setup=context["setup"])["included"]) == 4
    scenario.get_by_role("button", name="Save included scenarios", exact=True).click()
    expect(scenario.get_by_role("button", name="Save included scenarios", exact=True)).to_be_focused()
    assert get("scenarios", setup=context["setup"])["included"] == ["High | Peak"]
    expect(high_peak).to_be_checked()
    expect(scenario_filter).to_have_value("^high$")
    expect(quarry_table.get_by_label("Group scenarios by", exact=True)).to_have_value("status")

    scenario.get_by_label("File format", exact=True).select_option("csv")
    for label, expected_filename, expected_scenarios in (
        ("Selected scenarios", "scenarios.csv", ["High | Peak"]),
        ("All scenarios", "all-scenarios.csv", ["Low | Low", "Low | Peak", "High | Low", "High | Peak"]),
    ):
        scenario.get_by_label("Download", exact=True).select_option(label=label)
        with page.expect_download() as downloaded:
            scenario.get_by_role("button", name="Download", exact=True).click()
        assert downloaded.value.suggested_filename == expected_filename
        with Path(downloaded.value.path()).open(encoding="utf-8", newline="") as exported:
            [first] = csv.DictReader(exported, delimiter=";")
        assert list(first)[len(exchange):] == expected_scenarios
        assert float(first["High | Peak"]) == 5
    assert get("scenarios", setup=context["setup"])["included"] == ["High | Peak"]
    with page.expect_response(lambda response: response.url == f"{origin}/api/calculation" and response.request.method == "POST") as started:
        page.get_by_role("button", name="Run calculation", exact=True).click()
    identifier = started.value.json()["id"]
    main = page.get_by_role("main")
    expect(main.get_by_role("heading", name="Process contributions", exact=True, level=1)).to_be_visible()
    expect(main.locator(".result-case-context")).to_contain_text("High | Peak · Score 20 kg eq")
    result = get("job", id=identifier)["result"]["scores"]
    assert [(row["scenario"], row["score"]) for row in result] == [("High | Peak", 20)]
    print("The scenario chooser relinked two archived database names and loaded the approved worksheet by name. "
          "The scenario downloads preserved their scopes, and High | Peak returned 20 kg eq.", flush=True)


def check_activity_data(page, origin, token):
    headers = {"Authorization": f"Bearer {token}"}
    state = page.request.get(f"{origin}/api/project", headers=headers, fail_on_status_code=True).json()
    context = {key: state[key] for key in ("project", "revision")}

    def post(route, **values):
        return page.request.post(f"{origin}/api/{route}", headers=headers, fail_on_status_code=True,
                                 data={**context, **values}).json()

    database = "Activity Data fixture"
    post("database/manage", operation="create", name=database, backend="functional_sqlite")
    mill = post("activity/manage", operation="create", database=database, type="process", name="Rolling mill",
                location="DE", **{"reference product": "Steel plate"})
    [plate] = mill["products"]
    waste = post("activity/manage", operation="create", database=database, processor=mill["id"], type="waste",
                 name="Mill residue", unit="kilogram")
    page.goto(f"{origin}/?{urlencode({'activity': mill['id']})}#{token}")
    allocation = page.locator("section").filter(has=page.get_by_role("heading", name="Allocation · equal", exact=True))
    expect(allocation.get_by_role("columnheader", name="Allocation factor", exact=True)).to_be_visible()
    basis = allocation.get_by_label("Allocation basis", exact=True)
    expect(basis).to_be_hidden()
    open_options(allocation, "Edit allocation")
    basis.select_option("manual")
    allocation.get_by_role("button", name="Apply allocation", exact=True).click()
    expect(page.get_by_role("heading", name="Allocation · manual", exact=True)).to_be_visible()

    page.get_by_role("tab", name="Graph", exact=True).click()
    inspector = page.locator(".graph-inspector")
    expect(inspector.get_by_role("button", name="Open Activity Details", exact=True)).to_be_visible()
    graph_options = open_options(inspector, "Graph options")
    inspector.get_by_role("checkbox", name="Show all connections among visible processes", exact=True).check()
    expect(graph_options).to_have_attribute("aria-description", "All connections")
    expect(graph_options).to_be_focused()
    graph_options.press("Escape")
    page.get_by_role("tab", name="Data", exact=True).click()
    data = page.locator("section").filter(has=page.get_by_role("heading", name="Stored fields", exact=True))
    grid = data.get_by_role("table", name="Activity data fields")
    for label, identifier in (("Steel plate", plate["id"]), ("Mill residue", waste["id"])):
        expect(grid.get_by_role("button", name=f"{label} ({identifier})", exact=True)).to_be_visible()

    open_options(data, "Activity Data table options")
    column = data.get_by_label("Filter data column", exact=True)
    term = data.get_by_label("Contains", exact=True)
    term.fill("^unit$")
    term.press("Enter")
    expect(grid.get_by_role("cell", name="name", exact=True)).to_have_count(0)
    column.select_option("activity")
    term.fill("^STEEL PLATE$")
    data.get_by_role("button", name="Apply filter", exact=True).click()
    row = grid.get_by_role("row").filter(has=page.get_by_role("cell", name="Steel plate", exact=True))
    expect(row.get_by_role("cell", name="unit", exact=True)).to_be_visible()
    expect(grid.get_by_role("button", name=f"Mill residue ({waste['id']})", exact=True)).to_have_count(0)

    group = data.get_by_label("Group data by", exact=True)
    group.select_option("field")
    unit_group = grid.get_by_role("button", name="unit", exact=True)
    expect(unit_group).to_be_visible()
    unit_group.click()
    expect(row).to_be_hidden()
    unit_group.click()
    expect(row).to_be_visible()
    data.get_by_text("Columns", exact=True).click()
    identifier = data.get_by_role("checkbox", name="Node ID", exact=True)
    identifier.check()
    expect(row.get_by_role("cell", name=plate["id"], exact=True)).to_be_visible()
    identifier.uncheck()
    expect(grid.get_by_role("columnheader", name="Node ID", exact=True)).to_have_count(0)

    edit = row.get_by_role("button", name="Edit", exact=True)
    edit.press("Enter")
    editor = page.locator(".activity-editor")
    value = editor.get_by_label("Value for unit", exact=True)
    expect(value).to_be_focused()
    value.fill("'gram'")
    editor.get_by_role("button", name="Save value", exact=True).click()
    expect(row.get_by_role("cell", name="'gram'", exact=True)).to_be_visible()
    expect(edit).to_be_focused()
    expect(group).to_have_value("field")
    expect(term).to_have_value("^STEEL PLATE$")
    expect(grid.get_by_role("cell", name="Mill residue", exact=True)).to_have_count(0)
    for selected, unit in ((plate, "gram"), (waste, "kilogram")):
        current = page.request.get(f"{origin}/api/activity", params={"id": selected["id"]}, headers=headers,
                                   fail_on_status_code=True).json()
        assert current["unit"] == unit, current

    column.select_option("field")
    term.fill("^location$")
    term.press("Enter")
    expect(row.get_by_role("cell", name="Read-only", exact=True)).to_be_visible()
    expect(row.get_by_role("button", name="Edit", exact=True)).to_have_count(0)
    data.get_by_role("button", name="Clear filters", exact=True).click()
    expect(grid.get_by_role("cell", name="Mill residue", exact=True).first).to_be_visible()
    group.select_option("")
    expect(grid.locator(".row-group")).to_have_count(0)
    print("Activity Data retained its filters and grouping through a keyboard edit, saved the product unit, and kept inherited fields read-only.",
          flush=True)


def check_consumer_table(page, origin, token):
    headers = {"Authorization": f"Bearer {token}"}
    state = page.request.get(f"{origin}/api/project", headers=headers, fail_on_status_code=True).json()
    context = {key: state[key] for key in ("project", "revision")}

    def post(route, **values):
        return page.request.post(f"{origin}/api/{route}", headers=headers, fail_on_status_code=True,
                                 data={**context, **values}).json()

    database = "Consumer table fixture"
    post("database/manage", operation="create", name=database, backend="sqlite")
    provider = post("activity/manage", operation="create", database=database, type="process", name="Copper provider")
    for name, location, amount in [("Ridge process", "CH", 2), ("North process", "FR", 3), ("Other receiver", "CH", 4)]:
        consumer = post("activity/manage", operation="create", database=database, type="process", name=name, location=location)
        post("flow/manage", operation="create", activity=consumer["id"], provider=provider["id"], type="technosphere", amount=amount)

    page.goto(f"{origin}/?{urlencode({'activity': provider['id']})}#{token}")
    page.get_by_role("tab", name="Consumers", exact=True).click()
    consumers = page.locator("section").filter(has=page.get_by_role("heading", name="Consumers", exact=True))
    grid = consumers.get_by_role("table", name="Consumer exchanges")
    open_options(consumers, "Consumer table options")
    column = consumers.get_by_label("Filter consumer column", exact=True)
    term = consumers.get_by_label("Contains", exact=True)
    apply = consumers.get_by_role("button", name="Apply filter", exact=True)
    column.select_option("location")
    term.fill("ch")
    apply.click()
    expect(consumers.get_by_text("1–2 of 2 exchanges", exact=True)).to_be_visible()
    column.select_option("name")
    term.fill("ridge")
    term.press("Enter")
    expect(consumers.get_by_text("1–1 of 1 exchanges", exact=True)).to_be_visible()
    ridge = grid.get_by_role("row").filter(has_text="Ridge process")
    ridge.get_by_role("checkbox").check()
    expect(ridge.get_by_role("cell", name="2", exact=True)).to_be_visible()

    consumers.get_by_role("button", name="Clear filters", exact=True).click()
    expect(consumers.get_by_text("1–3 of 3 exchanges", exact=True)).to_be_visible()
    consumers.get_by_label("Group consumers by", exact=True).select_option("location")
    ch = grid.get_by_role("button", name="CH", exact=True)
    fr = grid.get_by_role("button", name="FR", exact=True)
    expect(ch).to_be_visible()
    expect(fr).to_be_visible()
    ch.click()
    expect(ch).to_have_attribute("aria-expanded", "false")
    expect(ridge).to_be_hidden()
    expect(grid.get_by_role("button", name="North process", exact=True)).to_be_visible()
    ch.click()
    expect(ridge.get_by_role("checkbox")).to_be_checked()
    consumers.get_by_text("Columns", exact=True).click()
    unit = consumers.get_by_role("checkbox", name="Unit", exact=True)
    unit.uncheck()
    expect(grid.get_by_role("columnheader", name="Unit", exact=True)).to_have_count(0)
    unit.check()
    expect(grid.get_by_role("columnheader", name="Unit", exact=True)).to_be_visible()
    consumers.get_by_role("button", name="Open selected consumers", exact=True).click()
    expect(page.get_by_role("heading", name="Ridge process", exact=True)).to_be_visible()
    print("Consumer filters combined across columns. Grouping and hidden columns retained the selected exchange and opened its process.",
          flush=True)


def check_parameterized_flows(page, origin, token):
    headers = {"Authorization": f"Bearer {token}"}

    def get(path, **params):
        return page.request.get(f"{origin}/api/{path}", params=params, headers=headers,
                                fail_on_status_code=True).json()

    state = get("project")
    context = {key: state[key] for key in ("project", "revision")}

    def post(path, **values):
        return page.request.post(f"{origin}/api/{path}", headers=headers, data={**context, **values},
                                 fail_on_status_code=True).json()

    quarry = next(item for item in get("activities", database="inventory")["activities"] if item["name"] == "Stone quarry")
    dust = next(flow for flow in get("activity", id=quarry["id"])["flows"] if flow["providerCode"] == "dust" and flow["amount"] > 0)
    incoming = post("flow/manage", operation="create", activity=quarry["id"], provider=dust["providerId"],
                    type="biosphere", amount=-2)
    post("parameters", operation="create", scope="database", database="inventory", name="flow_navigation_factor", amount=3)
    post("parameters", operation="create", scope="project", name="formula_project_factor", amount=3)
    post("parameters", operation="create", scope="activity", activity=quarry["id"], group="Quarry sensitivity",
         name="quarry_local_factor", amount=5)
    cases = [
        (dust["id"], "flow_navigation_factor * 4", "Outputs", "12"),
        (incoming["id"], "-flow_navigation_factor * 6", "Inputs", "-18"),
    ]
    for identifier, formula, _, _ in cases:
        post("parameters", operation="flow-formula", activity=quarry["id"], flow=identifier, formula=formula)
    for identifier, formula, table_name, amount in cases:
        open_project_view(page, "Project Parameters")
        formula_button = page.get_by_role("button", name=f"Edit formula: {formula}", exact=True)
        parameterized_flow = page.get_by_role("row").filter(has=formula_button)
        parameterized_flow.get_by_role("button", name="Stone quarry", exact=True).press("Enter")
        row = page.get_by_role("region", name=table_name, exact=True).locator(f'[data-flow-id="{identifier}"]')
        selection = row.get_by_role("checkbox")
        expect(selection).to_be_checked()
        expect(selection).to_be_focused()
        expect(selection).to_be_in_viewport()
        expect(page.locator(".flow-table input:checked")).to_have_count(1)
        expect(row.get_by_role("cell", name=amount, exact=True)).to_be_visible()
        expect(row.get_by_role("img", name="Formula", exact=True)).to_be_visible()
        row.get_by_role("button", name=re.compile("^Actions for ")).click()
        expect(page.get_by_role("button", name="Edit or clear formula", exact=True)).to_be_visible()
    open_project_view(page, "Project Parameters")
    formula = "-flow_navigation_factor * 6"
    updated = "-flow_navigation_factor * 7"
    flows = page.locator("section").filter(has=page.get_by_role("heading", name="Parameterized flows", exact=True))
    positive_formula = flows.get_by_role("button", name="Edit formula: flow_navigation_factor * 4", exact=True)
    open_options(flows, "Parameterized flow table options")
    flow_column = flows.get_by_label("Filter flow column", exact=True)
    flow_filter = flows.get_by_label("Contains", exact=True)
    flow_column.select_option("formula")
    flow_filter.fill("FLOW_NAVIGATION")
    flow_filter.press("Enter")
    amount_header = flows.get_by_role("columnheader", name="Amount", exact=True)
    amount_header.get_by_role("button", name="Amount", exact=True).press("Enter")
    expect(amount_header).to_have_attribute("aria-sort", "ascending")
    expect(flows.get_by_role("row").nth(1).get_by_role("cell", name="-18", exact=True)).to_be_visible()
    flow_column.select_option("amount")
    flow_filter.fill("^-")
    flow_filter.press("Enter")
    expect(positive_formula).to_have_count(0)
    flows.get_by_label("Group flows by", exact=True).select_option("database")
    branch = flows.get_by_role("button", name="inventory", exact=True)
    expect(branch).to_have_attribute("aria-expanded", "true")
    branch.click()
    expect(flows.get_by_role("button", name=f"Edit formula: {formula}", exact=True)).to_have_count(0)
    branch.click()
    flows.get_by_text("Columns", exact=True).click()
    flows.get_by_role("checkbox", name="Unit", exact=True).uncheck()
    expect(flows.get_by_role("columnheader", name="Unit", exact=True)).to_have_count(0)
    page.get_by_role("button", name=f"Edit formula: {formula}", exact=True).press("Enter")
    editor = page.locator(".activity-editor")
    entry = editor.get_by_label("Formula", exact=True)
    expect(entry).to_be_focused()
    entry.fill("-flow_nav_typo * 7")
    entry.evaluate("(input, caret) => input.setSelectionRange(caret, caret)", len("-flow_nav_"))
    entry.press("ArrowLeft")
    choice = page.get_by_role("listbox", name="Formula suggestions").get_by_role("option")
    expect(choice.get_by_text("= 3 · Database parameter", exact=True)).to_be_visible()
    entry.press("ArrowDown")
    entry.press("Enter")
    expect(entry).to_have_value(updated)
    expect(choice).to_have_count(0)
    editor.get_by_role("button", name="Apply formula", exact=True).click()
    current_formula = page.get_by_role("button", name=f"Edit formula: {updated}", exact=True)
    expect(current_formula).to_be_focused()
    expect(positive_formula).to_have_count(0)
    expect(amount_header).to_have_attribute("aria-sort", "ascending")
    expect(flows.get_by_role("columnheader", name="Unit", exact=True)).to_have_count(0)
    indexed = page.get_by_role("row").filter(has=current_formula)
    expect(indexed.get_by_role("cell", name="-21", exact=True)).to_be_visible()
    indexed.get_by_role("button", name="Edit comment for Mineral dust", exact=True).click()
    editor.get_by_label("Comment", exact=True).fill("Reviewed in Project Parameters")
    editor.get_by_role("button", name="Save comment", exact=True).click()
    expect(indexed.get_by_text("Reviewed in Project Parameters", exact=True)).to_be_visible()
    uncertainty = indexed.get_by_role("button", name="Edit uncertainty for Mineral dust", exact=True)
    uncertainty.click()
    editor.get_by_label("Distribution", exact=True).select_option(label="Normal uncertainty")
    editor.get_by_label("Scale (σ)", exact=True).fill("0.25")
    editor.get_by_role("button", name="Preview distribution", exact=True).click()
    expect(editor.get_by_role("img", name="Uncertainty distribution in kilogram")).to_be_visible()
    editor.get_by_role("button", name="Save uncertainty", exact=True).click()
    expect(uncertainty).to_be_focused()
    edited = next(flow for flow in get("activity", id=quarry["id"])["flows"] if flow["id"] == incoming["id"])
    assert edited["comment"] == "Reviewed in Project Parameters"
    assert edited["uncertainty"]["scale"] == 0.25

    parameter_column = page.get_by_label("Filter parameter column", exact=True)
    parameter_filter = open_options(page, "Parameter table options").locator("..").get_by_label("Contains", exact=True)
    parameter_filter.fill("^FLOW_NAVIGATION")
    parameter_filter.press("Enter")
    parameter_column.select_option("database")
    parameter_filter.fill("^inventory$")
    parameter_filter.press("Enter")
    expect(page.get_by_role("cell", name="formula_project_factor", exact=True)).to_have_count(0)
    page.get_by_label("Group parameters by", exact=True).select_option("amount")
    row = page.get_by_role("row").filter(has=page.get_by_role("cell", name="flow_navigation_factor", exact=True))
    row.get_by_role("checkbox").check()
    row.get_by_role("button", name="Edit parameter", exact=True).click()
    entry.fill("formula_pro")
    expect(choice.get_by_text("= 3 · Project parameter", exact=True)).to_be_visible()
    entry.press("Escape")
    expect(choice).to_have_count(0)
    expect(entry).to_have_value("formula_pro")
    entry.press("ArrowDown")
    expect(choice).to_have_attribute("aria-selected", "true")
    entry.press("Tab")
    expect(entry).to_have_value("formula_project_factor")
    expect(editor.get_by_label("Amount", exact=True)).to_have_attribute("readonly", "")
    editor.get_by_role("button", name="Save parameter", exact=True).click()
    expect(row.get_by_role("cell", name="formula_project_factor", exact=True)).to_be_visible()
    expect(row.get_by_role("checkbox")).to_be_checked()
    expect(page.get_by_label("Group parameters by", exact=True)).to_have_value("amount")
    expect(parameter_filter).to_have_value("^inventory$")
    expect(flows.get_by_label("Group flows by", exact=True)).to_have_value("database")
    expect(positive_formula).to_have_count(0)

    indexed.get_by_role("button", name="Stone quarry", exact=True).click()
    selected = page.get_by_role("region", name="Inputs", exact=True).locator(f'[data-flow-id="{incoming["id"]}"]')
    selected.get_by_role("button", name=re.compile("^Actions for ")).click()
    page.get_by_role("button", name="Edit or clear formula", exact=True).click()
    entry.fill("-flow_nav")
    choice.click()
    expect(entry).to_have_value("-flow_navigation_factor")
    expect(choice).to_have_count(0)
    entry.press_sequentially(" * 8")
    editor.get_by_role("button", name="Apply formula", exact=True).click()
    expect(selected.get_by_role("cell", name="-24", exact=True)).to_be_visible()

    page.get_by_role("tab", name="Parameters", exact=True).click()
    activity_parameters = page.locator("section").filter(has=page.get_by_role("heading", name="Activity parameters", exact=True))
    expect(activity_parameters.get_by_role("button", name="Quarry sensitivity", exact=True)).to_be_visible()
    open_options(page, "Parameter table options")
    page.get_by_label("Contains", exact=True).fill("^QUARRY_LOCAL")
    page.get_by_label("Contains", exact=True).press("Enter")
    local_row = activity_parameters.get_by_role("row").filter(has_text="quarry_local_factor")
    local_row.get_by_role("button", name="Edit parameter", exact=True).click()
    editor.get_by_label("Comment", exact=True).fill("Reviewed in Activity Parameters")
    editor.get_by_role("button", name="Save parameter", exact=True).click()
    expect(local_row.get_by_role("cell", name="Reviewed in Activity Parameters", exact=True)).to_be_visible()
    expect(page.get_by_label("Contains", exact=True)).to_have_value("^QUARRY_LOCAL")
    expect(page.get_by_role("cell", name="flow_navigation_factor", exact=True)).to_have_count(0)
    page.get_by_role("button", name="Clear filters", exact=True).click()
    expect(page.get_by_role("cell", name="flow_navigation_factor", exact=True)).to_be_visible()

    database = "Location suggestion fixture"
    post("database/manage", operation="create", name=database, backend="sqlite")
    process = post("activity/manage", operation="create", database=database, type="process", name="Location test")
    page.goto(f"{origin}/?{urlencode({'activity': process['id']})}#{token}")
    page.get_by_role("tab", name="Description", exact=True).click()
    page.get_by_role("button", name="Edit details", exact=True).click()
    location = editor.get_by_label("Location", exact=True)
    location.fill("ch")
    existing = page.get_by_role("listbox", name="Location suggestions").get_by_role("option", name="CH", exact=True)
    expect(existing).to_be_visible()
    location.press("ArrowDown")
    location.press("Enter")
    expect(location).to_have_value("CH")
    editor.get_by_role("button", name="Save details", exact=True).click()
    expect(editor).to_have_count(0)
    page.reload()
    expect(page.locator(".activity-facts").get_by_text("CH", exact=True)).to_be_visible()

    print("The Parameters list selected the exact signed exchange in Inputs and Outputs.", flush=True)
    print("Project and Activity parameter tables kept their filters, grouping, and selection through edits. "
          "The signed flow table kept its filters, grouping, order, and hidden column.", flush=True)
    print("A flow formula recalculated, a comment saved, and a distribution was previewed and saved directly from Project Parameters.",
          flush=True)
    print("Formula suggestions showed scope and amount, completed the token under the caret, and saved from both editors. "
          "An existing location from another database was selected with the keyboard and persisted after reload.", flush=True)


def check_inventory_provider_drag(page, origin, token):
    headers = {"Authorization": f"Bearer {token}"}
    state = page.request.get(f"{origin}/api/project", headers=headers, fail_on_status_code=True).json()
    context = {key: state[key] for key in ("project", "revision")}
    database = "Inventory drag fixture"

    def post(route, **values):
        return page.request.post(f"{origin}/api/{route}", headers=headers, fail_on_status_code=True,
                                 data={**context, **values}).json()

    post("database/manage", operation="create", name=database, backend="sqlite")
    receiver = post("activity/manage", operation="create", database=database, type="process", name="Receiving process")
    product = post("activity/manage", operation="create", database=database, type="process", name="Gravel supplier", unit="kilogram")
    waste = post("activity/manage", operation="create", database=database, type="process", name="Residue treatment")
    [production] = waste["flows"]
    post("flow", activity=waste["id"], flow=production["id"], amount=-1)

    page.goto(f"{origin}/?{urlencode({'database': database})}#{token}")
    table = page.locator(".inventory-table")
    product_button = table.get_by_role("button", name="Gravel supplier", exact=True)
    waste_button = table.get_by_role("button", name="Residue treatment", exact=True)
    mime = "application/x-activity-hub-providers"

    def transfer_from(source):
        return source.evaluate("""source => {
            const dataTransfer = new DataTransfer();
            source.dispatchEvent(new DragEvent('dragstart', {bubbles: true, dataTransfer}));
            return Object.fromEntries(dataTransfer.types.map(type => [type, dataTransfer.getData(type)]));
        }""")

    expect(waste_button).to_be_visible()
    assert mime + "-kind-waste" in transfer_from(waste_button)
    page.get_by_role("checkbox", name="Select Gravel supplier", exact=True).check()
    page.get_by_role("checkbox", name="Select Residue treatment", exact=True).check()
    data = transfer_from(product_button)
    assert json.loads(data[mime]) == {**context, "providers": [product["id"], waste["id"]]}
    assert not any(key.startswith(mime + "-kind-") for key in data)
    expect(page.get_by_role("button", name="Receiving process", exact=True)).to_be_visible()
    assert json.loads(transfer_from(table.get_by_role("button", name="Receiving process", exact=True))[mime])["providers"] == [
        receiver["id"],
    ]
    options = page.locator(".inventory-table-options")
    open_options(options, "Activity table options")
    column = options.get_by_label("Filter Activity column", exact=True)
    term = options.get_by_role("searchbox", name="Contains", exact=True)
    options.get_by_text("Columns", exact=True).click()
    options.get_by_role("checkbox", name="Activity key", exact=True).check()
    expect(table.get_by_role("columnheader", name="Activity key", exact=True)).to_be_visible()
    options.get_by_role("checkbox", name="Product", exact=True).uncheck()
    expect(table.get_by_role("columnheader", name="Product", exact=True)).to_have_count(0)
    page.get_by_label("Group by", exact=True).select_option("unit")
    group = table.get_by_role("button", name="kilogram", exact=True)
    expect(group).to_be_visible()
    group.click()
    expect(product_button).to_be_hidden()
    group.click()
    expect(page.get_by_role("checkbox", name="Select Gravel supplier", exact=True)).to_be_checked()
    column.select_option("name")
    term.fill("^GRAVEL")
    term.press("Enter")
    expect(waste_button).to_have_count(0)
    column.select_option("unit")
    term.fill("^KILOGRAM$")
    term.press("Enter")
    expect(product_button).to_be_visible()
    expect(page.get_by_text("2 selected", exact=True)).to_be_visible()
    data = transfer_from(product_button)
    assert json.loads(data[mime])["providers"] == [product["id"], waste["id"]]

    target = page.context.new_page()
    try:
        query = urlencode({"activity": receiver["id"], "project": context["project"]})
        target.goto(f"{origin}/?{query}#{token}")
        expect(target.get_by_role("heading", name="Receiving process", exact=True)).to_be_visible()
        for direction in ("Inputs", "Outputs"):
            region = target.get_by_role("region", name=direction, exact=True)
            data_transfer = target.evaluate_handle("""entries => {
                const transfer = new DataTransfer();
                for (const [type, value] of Object.entries(entries)) transfer.setData(type, value);
                return transfer;
            }""", data)
            region.dispatch_event("dragover", {"dataTransfer": data_transfer})
            expect(region.locator(".flow-drop-action")).to_have_text("Drop to add flows")
            region.dispatch_event("drop", {"dataTransfer": data_transfer})
            expect(target.locator("#message")).to_have_text(f"Added 2 flows to {direction}.")
        target.reload()
        inputs = target.get_by_role("region", name="Inputs", exact=True)
        product_button = inputs.get_by_role("button", name="Gravel supplier", exact=True)
        waste_button = inputs.get_by_role("button", name="Residue treatment", exact=True)
        expect(product_button).to_be_visible()
        setup_mime = "application/x-activity-hub-setup-products"
        assert json.loads(transfer_from(product_button)[setup_mime])["providers"] == [product["id"]]
        assert setup_mime not in transfer_from(waste_button)
        activity = target.request.get(f"{origin}/api/activity?id={receiver['id']}", headers=headers, fail_on_status_code=True).json()
        assert {
            (flow["providerId"], flow["direction"], flow["type"], flow["amount"])
            for flow in activity["flows"] if flow["providerId"] != receiver["id"]
        } == {
            (product["id"], "input", "technosphere", 1), (product["id"], "output", "substitution", 1),
            (waste["id"], "input", "substitution", -1), (waste["id"], "output", "technosphere", -1),
        }

        def drag_with_hint(source, direction, guidance, count=1, destination=None):
            region = target.get_by_role("region", name=direction, exact=True)
            hint = region.locator(".flow-drop-hint")
            start = source.bounding_box()
            end = hint.bounding_box()
            target.mouse.move(start["x"] + start["width"] / 2, start["y"] + start["height"] / 2)
            target.mouse.down()
            target.mouse.move(end["x"] + end["width"] / 2, end["y"] + end["height"] / 2, steps=10)
            expect(region.locator(".flow-drop-action")).to_have_text(guidance)
            target.mouse.up()
            noun = "flow" if count == 1 else "flows"
            expect(target.locator("#message")).to_have_text(f"Added {count} {noun} to {destination or direction}.")

        target.set_viewport_size({"width": 1280, "height": 1550})
        target.get_by_text("Find providers to drag", exact=True).click()
        target.get_by_role("searchbox", name="Provider search").fill("Residue treatment")
        target.get_by_role("button", name="Find providers", exact=True).click()
        source = target.locator(".flow-provider-drag").filter(has_text="Residue treatment")
        expect(source).to_contain_text("Waste")
        drag_with_hint(source, "Inputs", "Drop to substitute waste treatment")
        grip = target.get_by_role("region", name="Inputs", exact=True).get_by_role("row").filter(
            has=target.get_by_role("button", name="Residue treatment", exact=True)
        ).first.locator(".flow-drag-grip")
        drag_with_hint(grip, "Outputs", "Drop to add waste treatment")
        check_flow_selection(target)

        outputs = target.get_by_role("region", name="Outputs", exact=True)
        outputs.get_by_role("checkbox", name=re.compile("Receiving process")).check()
        assert set(json.loads(transfer_from(product_button)[mime])["providers"]) == {product["id"], waste["id"]}
        product_selection = inputs.get_by_role("checkbox", name=re.compile("Gravel supplier"))
        product_selection.uncheck()
        assert json.loads(transfer_from(product_button)[mime])["providers"] == [product["id"]]
        product_selection.check()
        before = set(outputs.locator("tr[data-flow-id]").evaluate_all("rows => rows.map(row => row.dataset.flowId)"))
        product_grip = inputs.get_by_role("row").filter(
            has=target.get_by_role("button", name="Gravel supplier", exact=True)
        ).locator(".flow-drag-grip")
        drag_with_hint(product_grip, "Outputs", "Drop to add flows", count=2)
        target.reload()
        expect(outputs.locator("tr[data-flow-id]")).to_have_count(len(before) + 2)
        saved = target.request.get(f"{origin}/api/activity?id={receiver['id']}", headers=headers, fail_on_status_code=True).json()
        assert {(flow["providerId"], flow["type"], flow["amount"]) for flow in saved["flows"]
                if flow["direction"] == "output" and flow["id"] not in before} == {
            (product["id"], "substitution", 1), (waste["id"], "technosphere", -1),
        }

        post("database/manage", operation="create", name="Mixed elementary fixture", backend="sqlite")
        for name, kind in (("Mixed fixture water", "natural resource"), ("Mixed fixture dust", "emission")):
            post("activity/manage", operation="create", database="Mixed elementary fixture", type=kind, name=name, unit="kilogram")
        if not target.get_by_text("Find providers to drag", exact=True).evaluate("summary => summary.parentElement.open"):
            target.get_by_text("Find providers to drag", exact=True).click()
        target.get_by_role("combobox", name="Provider type").select_option("elementary")
        target.get_by_role("searchbox", name="Provider search").fill("Mixed fixture")
        target.get_by_role("button", name="Find providers", exact=True).click()
        target.set_viewport_size({"width": 1280, "height": 1800})
        water = target.get_by_role("checkbox", name=re.compile("Select Mixed fixture water"))
        dust = target.get_by_role("checkbox", name=re.compile("Select Mixed fixture dust"))
        for direction in ("Inputs", "Outputs"):
            water.check()
            dust.check()
            source = target.locator(".flow-provider-drag").filter(has_text="Mixed fixture water")
            drag_with_hint(source, direction, "Drop to add flows", count=2, destination="Inputs and Outputs")
        target.reload()
        expect(inputs.get_by_role("button", name="Mixed fixture water", exact=True)).to_have_count(2)
        expect(outputs.get_by_role("button", name="Mixed fixture dust", exact=True)).to_have_count(2)
        expect(inputs.get_by_role("button", name="Mixed fixture dust", exact=True)).to_have_count(0)
        expect(outputs.get_by_role("button", name="Mixed fixture water", exact=True)).to_have_count(0)
        print("Mixed elementary selections dropped on either table and kept resources in Inputs and emissions in Outputs.", flush=True)

        if os.environ.get("AB_TEST_ISOLATED_APPDATA") == "1":
            check_flow_column_preferences(target, origin, token, activity, product["id"])
    finally:
        target.close()
    print("The selected inventory providers reached both Flows tables in a second browser view with desktop exchange types and signs.", flush=True)
    print("The provider picker and an existing flow grip both showed waste treatment guidance for a legacy provider.", flush=True)
    print("Dragging selected exchanges used only the source table, and both new exchange signs survived reload.", flush=True)


def check_flow_selection(page):
    outputs = page.get_by_role("region", name="Outputs", exact=True)
    inputs = page.get_by_role("region", name="Inputs", exact=True)
    output_rows = outputs.locator("tbody").get_by_role("checkbox")
    input_rows = inputs.locator("tbody").get_by_role("checkbox")
    sort = outputs.get_by_role("columnheader", name="Product or flow", exact=True).get_by_role(
        "button", name="Product or flow", exact=True)
    expect(output_rows).to_have_count(4)
    expect(input_rows).to_have_count(3)

    sort.click()
    expect(output_rows.first).to_have_accessible_name(re.compile("Gravel supplier"))
    output_rows.first.press("Space")
    output_rows.first.press("ArrowDown")
    expect(output_rows.nth(1)).to_be_focused()
    page.keyboard.press("Shift+Space")
    expect(output_rows.first).to_be_checked()
    expect(output_rows.nth(1)).to_be_checked()
    expect(output_rows.nth(2)).not_to_be_checked()

    sort.click()
    expect(output_rows.last).to_have_accessible_name(re.compile("Gravel supplier"))
    output_rows.nth(1).click(modifiers=["Shift"])
    expect(output_rows.first).not_to_be_checked()
    for index in (1, 2, 3):
        expect(output_rows.nth(index)).to_be_checked()

    output_rows.nth(2).press("Space")
    input_rows.first.press("ControlOrMeta+a")
    for control in input_rows.all():
        expect(control).to_be_checked()
    assert output_rows.evaluate_all("controls => controls.map(control => control.checked)") == [False, True, False, True]
    print("Keyboard and range selection followed the sorted Flows rows and select-all stayed in its table.", flush=True)


def check_flow_column_preferences(target, origin, token, activity, product_id):
    receiver_url = target.url
    target.evaluate("""localStorage.setItem('activity-hub-flow-columns', 'product,type,unit,amount,provider')""")
    target.reload()
    target.set_viewport_size({"width": 850, "height": 1000})
    inputs = target.get_by_role("region", name="Inputs", exact=True)
    outputs = target.get_by_role("region", name="Outputs", exact=True)
    options = open_options(target, "Flow columns")
    input_choices = target.get_by_role("group", name="Inputs", exact=True)
    output_choices = target.get_by_role("group", name="Outputs", exact=True)
    expect(input_choices.get_by_role("checkbox", name="Provider", exact=True)).to_be_checked()
    expect(output_choices.get_by_role("checkbox", name="Provider", exact=True)).to_be_checked()
    provider_choice = input_choices.get_by_role("checkbox", name="Provider", exact=True)
    provider_choice.press("Space")
    expect(inputs.locator('th[data-flow-column="provider"]')).to_be_hidden()
    expect(provider_choice).to_be_focused()
    input_choices.get_by_role("checkbox", name="Comment", exact=True).check()
    assert target.evaluate("document.documentElement.scrollWidth <= innerWidth")
    # This second browser view can have both the navigation and Project outputs panes open.
    target.set_viewport_size({"width": 1720, "height": 1000})
    for region, shown, hidden in ((outputs, "provider", "comment"), (inputs, "comment", "provider")):
        expect(region.locator(f'th[data-flow-column="{shown}"]')).to_be_visible()
        expect(region.locator(f'th[data-flow-column="{hidden}"]')).to_be_hidden()
        expect(region.locator('thead th[data-flow-column]:visible').nth(0)).to_have_text("Amount")
        expect(region.locator('thead th[data-flow-column]:visible').nth(1)).to_have_text("Unit")
    assert_flow_columns_align(inputs, outputs, ("amount", "unit"))
    options.press("Escape")
    expect(options).to_have_attribute("aria-description", re.compile("Custom columns.*Inputs"))

    product_output = next(flow for flow in activity["flows"] if flow["providerId"] == product_id
                          and flow["direction"] == "output")
    selector = f'tr[data-flow-id="{product_output["id"]}"]'
    amount = outputs.locator(selector).get_by_role("spinbutton")
    amount.fill("-1")
    amount.press("Enter")
    expect(target.locator("#message")).to_have_text("Flow amount saved.")
    expect(inputs.locator(selector).locator('td[data-flow-column="provider"]')).to_be_hidden()
    expect(inputs.locator(selector).locator('td[data-flow-column="comment"]')).to_be_visible()
    target.goto(f"{origin}/?{urlencode({'activity': product_id, 'project': activity['project']})}#{token}")
    expect(outputs.locator('th[data-flow-column="provider"]')).to_be_visible()
    expect(inputs.locator('th[data-flow-column="provider"]')).to_be_hidden()
    target.goto(receiver_url)
    expect(inputs.locator(selector).locator('td[data-flow-column="comment"]')).to_be_visible()
    expect(outputs.locator('th[data-flow-column="comment"]')).to_be_hidden()
    print("Each Flows table kept its own column choices after an exchange changed direction and after reopening an Activity.", flush=True)


def check_template_table(page, root, backup, active_project, template):
    available = page.locator("section").filter(has=page.get_by_role("heading", name="Available templates", exact=True))
    remote = page.locator("section").filter(has=page.get_by_role("heading", name="Remote projects", exact=True))
    project = page.locator("#project")
    local = page.get_by_role("combobox", name="Local template", exact=True)
    catalogue_archive = "quarry-from-catalogue.tar.gz"
    catalogue_root = root / "catalogue"
    catalogue_root.mkdir()
    (catalogue_root / catalogue_archive).write_bytes(backup.read_bytes())
    (catalogue_root / "projects-config.json").write_text(json.dumps({template: catalogue_archive}), encoding="utf-8")
    with ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=catalogue_root)) as catalogue:
        thread = Thread(target=catalogue.serve_forever, daemon=True)
        thread.start()
        try:
            remote.get_by_label("Catalogue address", exact=True).fill(f"http://127.0.0.1:{catalogue.server_port}/")
            remote.get_by_role("button", name="Load catalogue", exact=True).click()
            use_remote = available.get_by_role("button", name=f"Use remote template {template}", exact=True)
            expect(use_remote).to_be_visible()
            available.get_by_text("Template table options", exact=True).click()
            available.get_by_label("Group templates by", exact=True).select_option("source")
            expect(available.get_by_role("button", name="Local", exact=True)).to_be_visible()
            expect(available.get_by_role("button", name="Remote", exact=True)).to_be_visible()
            archive = available.get_by_role("button", name="Archive path", exact=True)
            archive.click()
            expect(available.get_by_role("columnheader", name="Archive path", exact=True)).to_have_attribute("aria-sort", "ascending")
            available.get_by_label("Filter template column", exact=True).select_option("path")
            available.get_by_role("searchbox", name="Contains", exact=True).fill("^QUARRY-FROM-CATALOGUE")
            available.get_by_role("button", name="Apply filter", exact=True).click()
            use_local = available.get_by_role("button", name=f"Use local template {template}", exact=True)
            expect(use_local).to_have_count(0)
            expect(available.get_by_role("cell", name=catalogue_archive, exact=True)).to_be_visible()
            available.get_by_text("Columns", exact=True).click()
            available.get_by_role("checkbox", name="Archive path", exact=True).uncheck()
            expect(available.get_by_role("columnheader", name="Archive path", exact=True)).to_have_count(0)
            use_remote.click()
            remote_picker = remote.get_by_role("combobox", name="Remote Project", exact=True)
            expect(remote_picker).to_be_focused()
            expect(remote_picker).to_have_value(template)
            available.get_by_role("button", name="Clear filters", exact=True).click()
            use_local.click()
            expect(local).to_be_focused()
            expect(local).to_have_value(template)

            destination = "Restored from catalogue table"
            remote.get_by_label("New Project name", exact=True).fill(destination)
            remote.get_by_label("Open Project after import", exact=True).uncheck()
            remote.get_by_role("button", name="Prepare remote Project", exact=True).click()
            page.get_by_role("button", name="Review Project restore", exact=True).click()
            page.get_by_role("button", name="Restore Project", exact=True).click()
            expect(project).to_have_value(active_project)
            expect(project.locator(f'option[value="{destination}"]')).to_have_count(1)
            page.get_by_role("button", name="Manage Projects", exact=True).click()
            restored = page.get_by_role("row").filter(has_text=destination)
            expect(restored.get_by_role("cell", name="Brightway 2.5", exact=True)).to_be_visible()
        finally:
            catalogue.shutdown()
            thread.join(timeout=5)
    print("The Project and Template tables kept their selected rows and restored the intended remote archive.", flush=True)


def check_browser(page, origin, token, root):
    page.goto(f"{origin}/#{token}")
    expect(page.get_by_role("heading", name="Alpine materials", exact=True)).to_be_visible()
    check_direct_workspace_navigation(page)
    check_activity_browser_pane(page)
    check_setup_concurrency(page, origin, token)
    check_activity_card_options(page)
    page.locator('[data-view="settings"]').click()
    page.get_by_role("button", name="Inspect Activity metadata", exact=True).click()
    metadata = page.get_by_role("table", name="Activity metadata", exact=True)
    expect(metadata.get_by_role("cell", name="Stone quarry", exact=True)).to_be_visible()
    expect(metadata.get_by_role("cell", name="Mineral dust", exact=True)).to_be_visible()
    open_options(page.get_by_role("main"), "Table options")
    page.get_by_role("searchbox", name="Contains", exact=True).fill("quarry")
    page.get_by_role("button", name="Apply filter", exact=True).click()
    expect(metadata.get_by_role("cell", name="Mineral dust", exact=True)).to_have_count(0)
    page.get_by_label("Group by", exact=True).select_option("database")
    metadata.get_by_role("button", name="inventory", exact=True).click()
    expect(metadata.get_by_role("cell", name="Stone quarry", exact=True)).to_be_hidden()
    page.keyboard.press("ControlOrMeta+Shift+F")
    expect(page.get_by_role("heading", name="Search Project", exact=True)).to_be_visible()
    expect(page.get_by_role("searchbox", name="Find Activities", exact=True)).to_be_focused()
    page.get_by_role("button", name="Hub", exact=True).click()
    page.get_by_role("button", name="inventory", exact=True).click()
    expect(page.get_by_role("cell", name="Process with reference product", exact=True)).to_be_visible()
    quarry = page.get_by_role("button", name="Stone quarry", exact=True)
    quarry.press("Control+f")
    inventory_search = page.get_by_role("combobox", name="Find Activities", exact=True)
    expect(inventory_search).to_be_focused()
    inventory_search.fill("Stone quar")
    suggestion = page.get_by_role("option", name="Stone quarry", exact=True)
    expect(suggestion).to_be_visible()
    inventory_search.press("Escape")
    expect(suggestion).to_be_hidden()
    expect(inventory_search).to_have_value("Stone quar")
    inventory_search.fill("Stone qua")
    expect(suggestion).to_be_visible()
    inventory_search.press("ArrowDown")
    expect(suggestion).to_have_attribute("aria-selected", "true")
    inventory_search.press("Enter")
    expect(page.locator("#view")).to_have_attribute("aria-busy", "false")
    expect(inventory_search).to_have_value("Stone quarry")
    expect(suggestion).to_be_hidden()
    expect(quarry).to_be_visible()
    quarry.press("Shift+F10")
    actions = page.get_by_role("dialog", name="Inventory actions", exact=True)
    expect(actions.get_by_role("button", name="Open Activity", exact=True)).to_be_focused()
    page.keyboard.press("Escape")
    expect(actions).to_be_hidden()
    expect(quarry).to_be_focused()
    quarry.click(button="right")
    actions.get_by_role("button", name="Copy inventory", exact=True).click()
    expect(page.locator("#message")).to_have_text("Selected inventory copied.")
    selected_quarry = page.get_by_role("checkbox", name="Select Stone quarry", exact=True)
    expect(selected_quarry).not_to_be_checked()
    copied_inventory = page.evaluate("""async () => {
        const [item] = await navigator.clipboard.read();
        return (await item.getType('text/html')).text();
    }""")
    assert all(text in copied_inventory for text in ("<table", "Stone quarry", "Mineral dust")), (
        "The inventory clipboard did not include the expected HTML table and exchanges."
    )
    clipboard_lines = page.evaluate("navigator.clipboard.readText()").splitlines()
    assert clipboard_lines[:1] == ["Activity Hub process selection"], (
        "The inventory clipboard did not include the process-selection heading."
    )
    paste_target = page.locator(".inventory-copy-target")
    paste_target.evaluate("""(target, text) => {
        const clipboardData = new DataTransfer();
        clipboardData.setData('text/plain', text);
        target.dispatchEvent(new ClipboardEvent('paste', {bubbles: true, cancelable: true, clipboardData}));
    }""", "\r\n".join(clipboard_lines))
    copy_review = page.locator(".activity-editor").filter(has=page.get_by_role("heading", name="Copy selected processes"))
    expect(copy_review.get_by_role("listitem")).to_have_text("Stone quarry")
    copy_review.get_by_role("button", name="Cancel", exact=True).click()
    print("Windows-style inventory clipboard text reopened the selected process for copying.", flush=True)
    selected_quarry.check()
    page.get_by_role("button", name="Copy selected for scenario file", exact=True).click()
    expect(page.locator("#message")).to_have_text("Scenario Difference File data copied.")
    assert "Mineral dust" in page.evaluate("navigator.clipboard.readText()")
    page.get_by_role("checkbox", name="Select Stone quarry", exact=True).press("Delete")
    review = page.locator(".activity-editor")
    expect(review.get_by_role("heading", name="Delete selected Activities", exact=True)).to_be_visible()
    expect(review.get_by_role("listitem").first).to_contain_text("Stone quarry")
    cancel = review.get_by_role("button", name="Cancel", exact=True)
    expect(cancel).to_be_focused()
    cancel.click()
    expect(page.get_by_role("checkbox", name="Select Stone quarry", exact=True)).to_be_checked()
    page.get_by_role("button", name="Stone quarry", exact=True).click()
    activity_sections = page.get_by_role("tablist", name="Activity Details views")
    activity_sections.get_by_role("tab", name="Description", exact=True).click()
    expect(page.get_by_role("heading", name="Metadata", exact=True)).to_be_visible()
    activity_sections.get_by_role("tab", name="Flows", exact=True).click()
    expect(page.get_by_role("heading", name="Flows", exact=True)).to_be_visible()
    inputs = page.get_by_role("region", name="Inputs", exact=True)
    outputs = page.get_by_role("region", name="Outputs", exact=True)
    expect(page.locator(".flow-direction h3")).to_have_text(["Outputs", "Inputs"])
    expect(inputs.get_by_text("No input flows.")).to_be_visible()
    expect(outputs.get_by_role("button", name="Mineral dust", exact=True)).to_be_visible()
    flows = outputs.locator(".flow-table")
    amount_column = flows.get_by_role("columnheader", name="Amount")
    sort_amount = amount_column.get_by_role("button")
    selected = flows.get_by_role("checkbox", name=re.compile("Mineral dust"))
    selected.check()
    amount = page.get_by_role("spinbutton", name=re.compile("Mineral dust"))
    expect(amount).to_have_value("1.5")
    amount.fill("2")

    provider_picker = page.get_by_text("Find providers to drag", exact=True)
    provider_picker.click()
    expect(page.get_by_role("searchbox", name="Provider search", exact=True)).to_be_visible()
    with page.expect_event("dialog") as discard_edit:
        page.once("dialog", lambda dialog: dialog.dismiss())
        amount.press("ControlOrMeta+Shift+F")
    assert discard_edit.value.message == "Leave this Activity and discard unsaved flow edits?"
    expect(amount).to_be_focused()
    expect(amount).to_have_value("2")
    provider_picker.click()

    full_screen = page.get_by_role("button", name="Full screen", exact=True)
    exit_full_screen = page.get_by_role("button", name="Exit full screen", exact=True)
    full_screen.press("Enter")
    expect(exit_full_screen).to_be_visible()
    assert page.evaluate("document.fullscreenElement === document.documentElement")
    expect(amount).to_have_value("2")
    exit_full_screen.click()
    expect(full_screen).to_be_visible()
    assert page.evaluate("document.fullscreenElement === null")
    expect(selected).to_be_checked()
    expect(amount).to_have_value("2")
    print("Full screen retained the selected exchange and its unsaved amount.", flush=True)

    sort_amount.press("Enter")
    expect(amount_column).to_have_attribute("aria-sort", "ascending")
    expect(flows.locator("tbody tr").last).to_contain_text("Mineral dust")
    sort_amount.click()
    expect(amount_column).to_have_attribute("aria-sort", "descending")
    expect(flows.locator("tbody tr").first).to_contain_text("Mineral dust")
    expect(selected).to_be_checked()
    expect(amount).to_have_value("2")
    amount.press("Enter")
    expect(page.locator("#message")).to_have_text("Flow amount saved.")

    original_viewport = page.viewport_size
    page.set_viewport_size({"width": 1280, "height": 1550})
    emission = outputs.get_by_role("button", name="Mineral dust", exact=True)
    emission.drag_to(inputs.get_by_text("Drop providers here to add input flows.", exact=True))
    expect(inputs.get_by_text("No input flows.")).to_be_visible()
    expect(page.locator("#message")).to_have_text("Flow amount saved.")
    emission.drag_to(outputs.get_by_text("Drop providers here to add output flows.", exact=True))
    expect(page.locator("#message")).to_have_text("Added 1 flow to Outputs.")
    emissions = outputs.get_by_role("row").filter(has=page.get_by_role("spinbutton", name=re.compile("Mineral dust")))
    expect(emissions.last.get_by_role("spinbutton")).to_have_value("1")
    emissions.last.get_by_role("checkbox").check()
    page.once("dialog", lambda dialog: dialog.accept())
    page.get_by_role("button", name="Delete selected flows", exact=True).click()
    remaining_emissions = outputs.get_by_role("spinbutton", name=re.compile("Mineral dust"))
    expect(remaining_emissions).to_have_count(1)
    expect(remaining_emissions).to_have_value("2")
    page.get_by_text("Find providers to drag", exact=True).click()
    page.get_by_role("button", name="Find providers", exact=True).click()
    source = page.locator(".flow-provider-drag").filter(has_text=re.compile(r"^stone ·"))
    input_hint = inputs.get_by_text("Drop providers here to add input flows.", exact=True)
    page.set_viewport_size({"width": 850, "height": 340})
    source.evaluate("(source) => source.scrollIntoView({block: 'start'})")
    start = source.bounding_box()
    assert input_hint.bounding_box()["y"] >= 340, "The drag destination should start offscreen."
    page.mouse.move(start["x"] + start["width"] / 2, start["y"] + start["height"] / 2)
    page.mouse.down()
    page.mouse.move(start["x"] + start["width"] / 2, 330, steps=8)
    page.wait_for_function(
        """hint => {
            const rect = hint.getBoundingClientRect();
            const center = rect.top + rect.height / 2;
            return center > 48 && center < innerHeight - 64;
        }""",
        arg=input_hint.element_handle(),
    )
    end = input_hint.bounding_box()
    page.mouse.move(end["x"] + end["width"] / 2, end["y"] + end["height"] / 2)
    # Moving away from the viewport edge stops autoscroll. Measure again after the final scroll frame.
    input_hint.evaluate("() => new Promise(resolve => requestAnimationFrame(resolve))")
    end = input_hint.bounding_box()
    page.mouse.move(end["x"] + end["width"] / 2 + 1, end["y"] + end["height"] / 2)
    expect(inputs).to_have_class(re.compile(r"\bdrop-active\b"))
    expect(inputs.locator(".flow-drop-action")).to_have_text("Drop to consume product")
    page.mouse.up()
    expect(page.locator("#message")).to_have_text("Added 1 flow to Inputs.")
    expect(inputs.locator(".flow-drop-action")).to_be_empty()
    page.set_viewport_size({"width": 1280, "height": 1550})
    input_row = inputs.get_by_role("row").filter(has_text="technosphere")
    input_row.locator(".flow-drag-grip").drag_to(outputs.get_by_text("Drop providers here to add output flows.", exact=True))
    expect(page.locator("#message")).to_have_text("Added 1 flow to Outputs.")
    input_amount = inputs.get_by_role("columnheader", name="Amount")
    input_amount.get_by_role("button").click()
    expect(input_amount).to_have_attribute("aria-sort", "ascending")
    expect(amount_column).to_have_attribute("aria-sort", "descending")

    page.set_viewport_size({"width": 850, "height": 1000})
    expect(page.locator("#model-pane[data-collapsed]")).to_be_visible()
    for direction in (outputs, inputs):
        table = direction.locator(".flow-table")
        client, scroll = table.evaluate("table => [table.clientWidth, table.scrollWidth]")
        assert scroll <= client + 1, (
            f"Default {direction.get_attribute('aria-label')} columns need {scroll}px but only {client}px is available."
        )
    page.set_viewport_size({"width": 1280, "height": 1550})

    context = page.get_by_role("dialog", name="Flow actions", exact=True)
    input_actions = input_row.get_by_role("button", name=re.compile("^Actions for "))
    input_actions.press("Shift+F10")
    expect(context.get_by_role("button", name="Open provider", exact=True)).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(context.get_by_role("button", name="Copy for scenario file", exact=True)).to_be_focused()
    page.keyboard.press("Escape")
    expect(context).to_be_hidden()
    expect(input_actions).to_be_focused()

    # Changing the sign moves the existing exchange, including its selection.
    input_row.get_by_role("checkbox").check()
    consumption = input_row.get_by_role("spinbutton")
    consumption.fill("-1")
    consumption.press("Enter")
    expect(input_row).to_have_count(0)
    moved_row = outputs.get_by_role("row").filter(has_text="technosphere")
    expect(moved_row.get_by_role("checkbox")).to_be_checked()
    expect(moved_row.get_by_role("spinbutton")).to_have_value("-1")
    expect(moved_row.get_by_role("spinbutton")).to_be_focused()
    moved_row.get_by_role("spinbutton").fill("1")
    moved_row.get_by_role("spinbutton").press("Enter")
    expect(input_row.get_by_role("checkbox")).to_be_checked()
    expect(input_row.get_by_role("spinbutton")).to_be_focused()
    expect(input_amount).to_have_attribute("aria-sort", "ascending")
    expect(amount_column).to_have_attribute("aria-sort", "descending")

    page.reload()
    expect(input_row.get_by_role("spinbutton")).to_have_value("1")
    output_substitution = outputs.get_by_role("row").filter(has_text="substitution")
    expect(output_substitution.get_by_role("spinbutton")).to_have_value("1")
    inputs.get_by_role("checkbox", name=re.compile(r"stone, technosphere$")).check()
    outputs.get_by_role("checkbox", name=re.compile(r"stone, substitution$")).check()
    page.get_by_role("button", name="Copy selected for scenario file (both tables)", exact=True).click()
    expect(page.locator("#message")).to_have_text("Scenario Difference File data copied.")
    clipboard = page.evaluate("navigator.clipboard.readText()")
    assert sorted(row["flow type"] for row in csv.DictReader(StringIO(clipboard), delimiter="\t")) == [
        "substitution", "technosphere",
    ]

    page.evaluate("navigator.clipboard.writeText('')")
    input_actions.press("Shift+F10")
    context.get_by_role("button", name="Copy for scenario file", exact=True).click()
    clipboard = clipboard_value(page, "navigator.clipboard.readText()")
    assert [
        (row["flow type"], row["from reference product"], float(row["amount"]))
        for row in csv.DictReader(StringIO(clipboard), delimiter="\t")
    ] == [("technosphere", "stone", 1)]

    page.evaluate("navigator.clipboard.writeText('')")
    output_substitution.get_by_role("cell", name="substitution", exact=True).click(button="right")
    expect(context.get_by_role("button", name="Open provider", exact=True)).to_be_visible()
    context.get_by_role("button", name="Copy for scenario file", exact=True).click()
    expect(page.locator("#message")).to_have_text("Scenario Difference File data copied.")
    clipboard = clipboard_value(page, "navigator.clipboard.readText()")
    assert [
        (row["flow type"], row["from reference product"], float(row["amount"]))
        for row in csv.DictReader(StringIO(clipboard), delimiter="\t")
    ] == [("substitution", "stone", 1)]
    output_substitution.get_by_role("cell", name="substitution", exact=True).click(button="right")
    page.once("dialog", lambda dialog: dialog.dismiss())
    context.get_by_role("button", name="Delete flow", exact=True).click()
    expect(input_row.get_by_role("checkbox")).to_be_checked()
    expect(output_substitution.get_by_role("checkbox")).to_be_checked()
    output_substitution.get_by_role("cell", name="substitution", exact=True).click(button="right")
    page.once("dialog", lambda dialog: dialog.accept())
    context.get_by_role("button", name="Delete flow", exact=True).click()
    expect(output_substitution).to_have_count(0)
    expect(input_row.get_by_role("spinbutton")).to_have_value("1")
    input_row.get_by_role("checkbox").check()
    page.once("dialog", lambda dialog: dialog.accept())
    page.get_by_role("button", name="Delete selected flows", exact=True).click()
    expect(inputs.get_by_text("No input flows.")).to_be_visible()
    print("Each Flows row menu copied and deleted within its own table, with combined copying in the toolbar.", flush=True)

    page.get_by_role("tab", name="Graph", exact=True).click()
    graph_target = page.locator(".graph-drop-target")
    expect(graph_target).to_contain_text("Drop providers here to add flows to Stone quarry.")
    page.get_by_text("Find providers to drag", exact=True).click()
    page.get_by_label("Provider type", exact=True).select_option("elementary")
    page.get_by_label("Provider search", exact=True).fill("Mineral dust")
    page.get_by_role("button", name="Find providers", exact=True).click()
    page.locator(".flow-provider-drag").filter(has_text="Mineral dust").drag_to(graph_target.locator(".graph-scroll"))
    expect(page.locator("#message")).to_have_text("Added 1 flow to Stone quarry.")
    page.get_by_role("button", name="Open Activity Details", exact=True).click()
    expect(emissions).to_have_count(2)
    expect(emissions.last.get_by_role("spinbutton")).to_have_value("1")
    emissions.last.get_by_role("checkbox").check()
    page.once("dialog", lambda dialog: dialog.accept())
    page.get_by_role("button", name="Delete selected flows", exact=True).click()
    expect(emissions).to_have_count(1)
    expect(emissions.first.get_by_role("spinbutton")).to_have_value("2")
    print("Graph Explorer accepted an emission drop and saved it on the starting Activity.", flush=True)

    open_project_view(page, "Calculation setups")
    page.get_by_role("button", name="Empty setup", exact=True).click()
    demands = page.get_by_role("region", name="Reference flows", exact=True)
    categories = page.get_by_role("region", name="Impact categories", exact=True)
    demands.get_by_text("Find reference flows to drag", exact=True).click()
    demands.get_by_role("button", name="Find products and wastes", exact=True).click()
    demands.locator(".flow-provider-drag").filter(has_text=re.compile(r"^stone ·")).drag_to(
        demands.get_by_text("Drop products or wastes here.", exact=True)
    )
    expect(demands.get_by_role("row").last).to_contain_text("1 kilogram")
    categories.get_by_text("Find impact categories to drag", exact=True).click()
    categories.get_by_role("button", name="Find impact categories", exact=True).click()
    categories.locator(".flow-provider-drag").filter(has_text="Air emissions").drag_to(
        categories.get_by_text("Drop impact categories here.", exact=True)
    )
    expect(categories.get_by_role("row").last).to_contain_text("kg eq")
    open_project_view(page, "Calculation setups")
    page.get_by_role("button", name="Empty setup", exact=True).click()
    expect(demands.get_by_role("checkbox", name="Include reference flow 1", exact=True)).to_be_checked()
    expect(categories.get_by_role("checkbox", name="Include impact category 1", exact=True)).to_be_checked()
    mode = page.get_by_role("combobox", name="Calculation mode", exact=True)
    scenario_file = page.get_by_label("Scenario file", exact=True)
    expect(mode).to_have_value("standard")
    expect(scenario_file).to_be_hidden()
    mode.select_option("scenario")
    expect(scenario_file).to_be_visible()
    page.get_by_role("button", name="Run calculation", exact=True).click()
    expect(page.locator("#message")).to_have_text("Load at least one scenario file before running in Scenario mode.")
    mode.select_option("standard")
    expect(scenario_file).to_be_hidden()

    for section, picker, search, provider, hint, label in (
        (demands, "Find reference flows to drag", "Find products and wastes", "stone", "Drop products or wastes here.", "reference flow"),
        (categories, "Find impact categories to drag", "Find impact categories", "Air emissions", "Drop impact categories here.", "impact category"),
    ):
        section.get_by_text(picker, exact=True).click()
        section.get_by_role("button", name=search, exact=True).click()
        section.locator(".flow-provider-drag").filter(has_text=provider).drag_to(section.get_by_text(hint, exact=True))
        first = section.get_by_role("checkbox", name=f"Include {label} 1", exact=True)
        last = section.get_by_role("checkbox", name=f"Include {label} 2", exact=True)
        expect(last).to_be_checked()
        with page.expect_response(lambda response: "/api/calculation/setup?" in response.url and response.ok):
            first.uncheck()
        handle = section.get_by_role("button", name=f"Select {label} 1", exact=True)
        last_row = section.get_by_role("row").last
        target = last_row.bounding_box()
        assert target is not None
        handle.drag_to(last_row, target_position={"x": 18, "y": target["height"] - 6})
        expect(last).not_to_be_checked()
        expect(first).to_be_checked()

    for section, label in ((demands, "reference flow"), (categories, "impact category")):
        for number in (1, 2):
            section.get_by_role("button", name=f"Select {label} {number}", exact=True).press("Space")
        section.get_by_role("button", name="Remove selected rows", exact=True).click()
        expect(section.get_by_role("checkbox", name=f"Include {label} 1", exact=True)).to_have_count(0)

    page.get_by_role("button", name="Close setup: Empty setup", exact=True).click()
    open_project_view(page, "Databases")
    page.get_by_role("button", name="inventory", exact=True).click()
    creation_target = page.get_by_role("navigation", name="Workspaces", exact=True).get_by_role(
        "button", name="Activity Browser", exact=True)
    page.get_by_role("button", name="Create setup from Stone quarry", exact=True).drag_to(creation_target)
    setup_name = page.get_by_label("Calculation setup name", exact=True)
    expect(setup_name).to_be_focused()
    page.get_by_role("button", name="Cancel", exact=True).click()
    expect(setup_name).to_have_count(0)
    page.get_by_text("Find products to drag", exact=True).click()
    page.get_by_role("button", name="Find products", exact=True).click()
    page.locator(".flow-provider-drag").filter(has_text=re.compile(r"^stone ·")).drag_to(
        page.get_by_text("Drop products here to create a setup.", exact=True)
    )
    setup_name.fill("Setup from a product drop")
    page.get_by_role("button", name="Save setup", exact=True).click()
    expect(page.get_by_role("heading", name="Setup from a product drop", exact=True, level=1)).to_be_visible()
    expect(demands.get_by_role("row").last).to_contain_text("1 kilogram")
    page.once("dialog", lambda dialog: dialog.accept())
    grouped_action(page.get_by_role("main"), "Setup actions", "Delete").click()
    expect(page.get_by_role("heading", name="Calculation setups", exact=True, level=1)).to_be_visible()
    expect(page.get_by_role("button", name="Setup from a product drop", exact=True)).to_have_count(0)
    if original_viewport:
        page.set_viewport_size(original_viewport)
    print("Inputs and Outputs accepted pointer drops, sorted independently, and retained their exchanges after reload.", flush=True)
    print("Calculation setup tables accepted native drops and reordering and retained row inclusion.", flush=True)
    print("Selected reference flows and impact categories were removed together from their respective tables.", flush=True)
    print("Product drops opened setup naming from inventory and the setup list.", flush=True)

    def run_quarry(project):
        page.get_by_role("button", name="Hub", exact=True).click()
        expect(page.get_by_role("heading", name=project, exact=True)).to_be_visible()
        page.get_by_role("row", name="Quarry assessment Run").get_by_role("button", name="Run").click()
        ranking = page.get_by_role("group", name="Filtered results", exact=True)
        expect(ranking.get_by_role("button", name=re.compile(r"^Stone quarry.*: 8 kg eq$"))).to_be_visible()

    run_quarry("Alpine materials")
    results = page.get_by_role("navigation", name="Calculation result views")
    expect(results.get_by_role("button")).to_have_text(RESULT_VIEWS)
    inventory_view = results.get_by_role("button", name="Inventory", exact=True)
    inventory_view.press("Alt+ArrowRight")
    reordered = [RESULT_VIEWS[1], RESULT_VIEWS[0], *RESULT_VIEWS[2:]]
    expect(results.get_by_role("button")).to_have_text(reordered)
    expect(inventory_view).to_be_focused()
    expect(results.locator('[aria-current="page"]')).to_have_text("Process contributions")
    results.get_by_role("button", name="Sankey", exact=True).drag_to(
        results.get_by_role("button", name="Contribution Tree", exact=True), target_position={"x": 6, "y": 10},
    )
    reordered[4], reordered[5] = reordered[5], reordered[4]
    expect(results.get_by_role("button")).to_have_text(reordered)
    expect(results.locator('[aria-current="page"]')).to_have_text("Process contributions")
    inventory_view.drag_to(page.get_by_role("heading", name="Process contributions", level=1, exact=True))
    expect(results.get_by_role("button")).to_have_text(reordered)
    expect(results.locator('[aria-current="page"]')).to_have_text("Process contributions")
    results.get_by_role("button", name="Inventory", exact=True).click()
    expect(results.get_by_role("button")).to_have_text(reordered)
    header, record = copy_result_table(page, "Copy table", "Result table copied.", group="Export inventory")
    assert (header[0], header[3], record[0], record[3], float(record[-1])) == ("Name", "Unit", "Mineral dust", "kilogram", 4)
    inventory_cells = page.locator(".inventory-grid tbody td")
    inventory_cells.nth(3).click()
    amount = inventory_cells.last
    amount.click(modifiers=["ControlOrMeta"])
    [selected] = selected_result_cells(page, lambda: amount.press("ControlOrMeta+c"))
    assert selected[0] == "kilogram" and float(selected[1]) == 4
    selected = selected_result_cells(page, lambda: amount.press("ControlOrMeta+Shift+c"))
    assert selected[0] == [header[3], header[-1]] and selected[1][0] == "kilogram"
    with page.expect_download() as download:
        grouped_action(page, "Export inventory", "Download table Excel").click()
    report = root / "inventory.xlsx"
    download.value.save_as(report)
    book = load_workbook(report, read_only=True)
    try:
        headings, row = list(book.active.values)
        assert tuple(headings[:5]) == ("Name", "Categories", "Type", "Unit", "Database"), headings
        assert (row[0], row[3], row[-1]) == ("Mineral dust", "kilogram", 4), row
    finally:
        book.close()
    open_views = page.get_by_role("navigation", name="Open views")
    open_result = open_views.get_by_role("button", name="Results: Quarry assessment", exact=True)
    result_group = open_views.get_by_role("button", name="Open LCA Results group", exact=True)
    result_group.press("Alt+ArrowLeft")
    expect(open_views.get_by_role("button", name=re.compile(r"^(Results|Activity):")).first).to_have_accessible_name(
        "Results: Quarry assessment"
    )
    expect(result_group).to_be_focused()
    open_views.get_by_role("button", name="Activity: Stone quarry", exact=True).click()
    expect(page.get_by_role("spinbutton", name=re.compile("Mineral dust"))).to_have_value("2")
    open_result.click()
    expect(page.get_by_role("heading", name="Inventory", exact=True)).to_be_visible()
    expect(results.get_by_role("button")).to_have_text(reordered)
    print("Keyboard edit calculated 8 kg eq and exported 4 kg of Mineral dust.", flush=True)

    for view, contributor in (
        ("Elementary flow contributions", "Mineral dust"),
        ("Process contributions", "Stone quarry"),
    ):
        results.get_by_role("button", name=view, exact=True).click()
        row = page.get_by_role("row").filter(has_text=contributor)
        expect(row.get_by_role("cell", name="8", exact=True)).to_be_visible()
        headings, detail = copy_result_table(page, "Copy table", "Result table copied.", group="Export table")
        assert headings[0] == "name" and detail[0] == contributor and float(detail[headings.index("value")]) == 8, detail
        value = row.get_by_role("cell", name="8", exact=True)
        value.click()
        value.press("Shift+ArrowRight")
        [labels, selected] = selected_result_cells(
            page, lambda: page.get_by_role("button", name="Copy selected cells with headings", exact=True).click(),
        )
        assert labels == ["Value", "Unit"] and float(selected[0]) == 8 and selected[1] == "kg eq"
        page.get_by_role("button", name="Compare contributions", exact=True).click()
        check_plot_clipboard(page, page.get_by_role("img", name=view, exact=True))
        headings, *comparison = copy_result_table(page, "Copy comparison table", "Contribution comparison copied.",
                                                  group="Export comparison")
        assert headings[0] == "Contributor" and any(row[0] == contributor and float(row[-1]) == 8 for row in comparison)
        comparison_panel = page.locator("section").filter(has=page.get_by_role("heading", name=f"Compare {view.lower()}", exact=True))
        if view == "Elementary flow contributions":
            comparison_panel.get_by_label("Group by", exact=True).select_option("database")
            comparison_panel.get_by_label("Display", exact=True).select_option("table")
            comparison_panel.get_by_role("button", name="Apply comparison").click()
            grouped = comparison_panel.get_by_role("cell", name="biosphere", exact=True).first
            grouped.click()
            [selected] = selected_result_cells(page, lambda: grouped.press("ControlOrMeta+c"))
            assert selected == ["biosphere"]
        else:
            comparison_panel.get_by_label("Cutoff mode", exact=True).select_option("number")
            comparison_panel.get_by_label("Cutoff", exact=True).fill("3")
            comparison_panel.get_by_label("Horizontal bars", exact=True).check()
            with page.expect_response(re.compile(r"/api/results/compare-contributions\?.*limit=3$")):
                comparison_panel.get_by_role("button", name="Apply comparison").click()

    results.get_by_role("button", name="LCA scores", exact=True).click()
    scores = page.locator("section").filter(has=page.get_by_role("heading", name="LCA scores", exact=True))
    open_options(scores, "Display options")
    scores.get_by_label("Display", exact=True).select_option("table")
    score = scores.get_by_role("cell", name="8", exact=True)
    score.click()
    [labels, selected] = selected_result_cells(page, lambda: score.press("ControlOrMeta+Shift+c"))
    assert labels == ["absolute"] and float(selected[0]) == 8
    open_options(scores, "Display options")
    scores.get_by_label("Display", exact=True).select_option("plot")
    scores.get_by_label("Horizontal bars", exact=True).check()
    check_plot_clipboard(page, scores.locator("svg[aria-label='LCA score comparison']"), scope=scores)
    headings, *comparison = copy_result_table(page, "Copy comparison table", "Score comparison copied.",
                                              group="Export comparison", scope=scores)
    assert "absolute" in headings and float(comparison[0][headings.index("absolute")]) == 8

    results.get_by_role("button", name="Contribution Tree", exact=True).click()
    page.get_by_label("Plot", exact=True).select_option("partition")
    expect(page.get_by_role("heading", name="Contribution plot", exact=True)).to_be_visible()
    tree = page.locator("section").filter(has=page.get_by_role("heading", name="Contribution plot", exact=True))
    check_plot_clipboard(page, tree.locator("svg").first, "Copy graph image")
    headings, *visible = copy_result_table(page, "Copy traversal table", "Traversal table copied.", group="Export table")
    assert headings[0] == "Process"
    quarry = next(dict(zip(headings, row, strict=True)) for row in visible if row[0] == "Stone quarry")
    assert (quarry["Product"], quarry["Location"], quarry["Database"]) == ("stone", "CH", "inventory")
    assert float(quarry["Flow amount"]) == 2 and float(quarry["Direct impact (%)"]) == 100

    results.get_by_role("button", name="Sankey", exact=True).click()
    sankey = page.locator("section").filter(has=page.get_by_role("heading", name="Unique-process Sankey", exact=True))
    check_plot_clipboard(page, sankey.locator("svg").first, "Copy graph image", scope=page.locator(".traversal-content"))
    sankey.get_by_role("button", name="Stone quarry", exact=True).click(button="right")
    menu = page.get_by_role("dialog", name="Process actions", exact=True)
    menu.get_by_role("button", name="Open Activity Details", exact=True).click()
    expect(page.get_by_role("heading", name="Stone quarry", exact=True, level=1)).to_be_visible()
    open_views.get_by_role("button", name="Results: Quarry assessment", exact=True).click()
    expect(sankey).to_be_visible()
    print("Sankey opened the selected process from its context menu and returned to the graph.", flush=True)

    results.get_by_role("button", name="Monte Carlo", exact=True).click()
    page.get_by_role("spinbutton", name="Iterations", exact=True).fill("90")
    open_options(page, "Simulation options")
    page.get_by_role("spinbutton", name="Random seed (optional)", exact=True).fill("17")
    for source in ("Technosphere", "Characterization factors", "Parameters"):
        page.get_by_role("checkbox", name=source, exact=True).uncheck()
    page.get_by_role("button", name="Run Monte Carlo", exact=True).click()
    check_plot_clipboard(page, page.get_by_role("img", name="Monte Carlo score distribution"))
    with page.expect_download() as iterations:
        grouped_action(page, "Export simulation", "Download CSV").click()
    with iterations.value.path().open(encoding="utf-8", newline="") as file:
        headings, *samples = csv.reader(file)
    assert headings[0] == "Iteration" and headings[1].endswith("(kg eq)") and len(samples) == 90
    open_options(page, "Display options")
    page.get_by_label("Display", exact=True).select_option("table")
    iteration_table = page.locator(".result-cell-selection")
    iteration_table.locator("tbody tr").last.locator("td").first.click()
    page.get_by_role("button", name="Next iterations").click()
    next_sample = iteration_table.locator("tbody tr").first.locator("td").last
    next_sample.click(modifiers=["Shift"])
    labels, *selected = selected_result_cells(page, lambda: next_sample.press("ControlOrMeta+Shift+c"))
    assert labels == headings and [int(row[0]) for row in selected] == [50, 51]
    assert [float(row[1]) for row in selected] == [float(row[1]) for row in samples[49:51]]
    next_sample.press("ControlOrMeta+a")
    records = selected_result_cells(page, lambda: next_sample.press("ControlOrMeta+c"))
    assert len(records) == 90 and [int(records[0][0]), int(records[-1][0])] == [1, 90]
    page.get_by_role("button", name="Open in Sensitivity Analysis", exact=True).click()
    page.get_by_role("button", name="Run sensitivity analysis", exact=True).click()
    expect(page.get_by_role("row").filter(has_text="Mineral dust")).to_be_visible()
    check_plot_clipboard(page, page.get_by_role("group", name="Delta sensitivity index with confidence intervals"))
    headings, *inputs = copy_result_table(page, "Copy sensitivity table", "Sensitivity table copied.",
                                          group="Export sensitivity results")
    name = headings.index("Shortname (without databases)")
    assert any("Mineral dust" in row[name] for row in inputs)
    sensitivity_name = page.locator(".sensitivity-report-table tbody td").first
    sensitivity_name.click(modifiers=["ControlOrMeta"])
    [selected_label, selected] = selected_result_cells(page, lambda: sensitivity_name.press("ControlOrMeta+Shift+c"))
    assert selected_label == ["Input"] and selected == [inputs[0][name]]
    open_options(page, "Analysis cutoffs")
    cutoff = page.get_by_label("Biosphere cutoff (%)", exact=True)
    cutoff.fill("2")
    cutoff.press("Tab")
    expect(page.get_by_role("heading", name="Global sensitivity results", exact=True)).to_have_count(0)
    cutoff.fill("1")
    cutoff.press("Tab")
    expect(page.get_by_role("heading", name="Global sensitivity results", exact=True)).to_be_visible()
    print("Monte Carlo exported the selected iteration table and Sensitivity Analysis restored the matching report.", flush=True)
    print("All eight Results views passed, including the Monte Carlo handoff to Sensitivity Analysis.", flush=True)

    results.get_by_role("button", name="LCA scores", exact=True).click()
    expect(scores.get_by_label("Display", exact=True)).to_have_value("plot")
    expect(scores.get_by_label("Horizontal bars", exact=True)).to_be_checked()
    score_plot = scores.locator("svg[aria-label='LCA score comparison']")
    expect(score_plot).to_be_visible()
    plot_background = score_plot.locator("rect").first
    original_fill = plot_background.evaluate("shape => getComputedStyle(shape).fill")
    relative_scores = re.compile(r"/api/results/scores\?.*relative=true")
    pending = []
    page.route(relative_scores, lambda route: pending.append(route))
    open_options(scores, "Display options")
    with page.expect_request(relative_scores):
        scores.get_by_label("Values", exact=True).select_option("relative")
    results.get_by_role("button", name="Elementary flow contributions", exact=True).click()
    page.locator("#theme").click()
    with page.expect_response(relative_scores):
        [held_route] = pending
        held_route.continue_()
    page.unroute(relative_scores)
    elementary = page.locator("section").filter(has=page.get_by_role("heading", name="Compare elementary flow contributions"))
    expect(elementary.get_by_label("Group by", exact=True)).to_have_value("database")
    expect(elementary.get_by_label("Display", exact=True)).to_have_value("table")
    expect(elementary.get_by_role("cell", name="biosphere", exact=True)).to_be_visible()
    results.get_by_role("button", name="Process contributions", exact=True).click()
    process = page.locator("section").filter(has=page.get_by_role("heading", name="Compare process contributions"))
    expect(process.get_by_label("Cutoff mode", exact=True)).to_have_value("number")
    expect(process.get_by_label("Cutoff", exact=True)).to_have_value("3")
    expect(process.get_by_label("Horizontal bars", exact=True)).to_be_checked()
    results.get_by_role("button", name="LCA scores", exact=True).click()
    expect(scores.get_by_label("Values", exact=True)).to_have_value("relative")
    expect(score_plot.get_by_text("% of max |impact|", exact=True)).to_be_visible()
    assert plot_background.evaluate("shape => getComputedStyle(shape).fill") != original_fill
    page.locator("#theme").click()
    assert plot_background.evaluate("shape => getComputedStyle(shape).fill") == original_fill

    results.get_by_role("button", name="Inventory", exact=True).click()
    page.get_by_role("button", name="Inspect one reference flow").click()
    single = page.locator("section").filter(has=page.get_by_role("heading", name="One reference flow"))
    open_options(single, "Display and filters")
    single.get_by_label("Filter rows").fill("Mineral")
    single.get_by_label("Display", exact=True).select_option("chart")
    expect(single.get_by_role("button", name=re.compile("Mineral dust"))).to_be_visible()
    open_views.get_by_role("button", name="Activity: Stone quarry", exact=True).click()
    open_views.get_by_role("button", name="Results: Quarry assessment", exact=True).click()
    expect(single.get_by_label("Filter rows")).to_have_value("Mineral")
    expect(single.get_by_role("button", name=re.compile("Mineral dust"))).to_be_visible()
    page.get_by_role("button", name="Compare all reference flows").click()

    run_quarry("Alpine materials")
    expect(results.get_by_role("button")).to_have_text(RESULT_VIEWS)
    results.get_by_role("button", name="LCA scores", exact=True).click()
    expect(scores.get_by_label("Display", exact=True)).to_have_value("plot")
    results.get_by_role("button", name="Process contributions", exact=True).click()
    expect(page.get_by_role("button", name="Compare contributions", exact=True)).to_be_visible()
    open_result.click()
    expect(results.get_by_role("button")).to_have_text(reordered)
    results.get_by_role("button", name="Process contributions", exact=True).click()
    expect(process.get_by_label("Cutoff", exact=True)).to_have_value("3")
    print("The score, inventory, and contribution selections persisted and stayed separate between calculations.", flush=True)
    print("Results and open views could be rearranged while each calculation kept its own Results order.", flush=True)

    results.get_by_role("button", name="Inventory", exact=True).click()
    result_link = urlsplit(page.url)
    assert parse_qs(result_link.query)["project"] == ["Alpine materials"]
    page.locator("#project").select_option("Archive")
    expect(page.locator("#project")).to_have_value("Archive")
    linked = page.context.new_page()
    try:
        linked.goto(f"{origin}/?{result_link.query}#{token}")
        expect(linked.get_by_role("heading", name="Project required", exact=True)).to_be_visible()
        assert urlsplit(linked.url).query == result_link.query
        page.locator("#project").select_option("Alpine materials")
        expect(linked.get_by_role("heading", name="Inventory", exact=True)).to_be_visible()
        assert urlsplit(linked.url).query == result_link.query
        expect(linked.get_by_role("row").filter(has_text="Mineral dust")).to_be_visible()
    finally:
        linked.close()
    print("An Inventory results link reopened the original calculation after a Project switch in another tab.", flush=True)

    page.get_by_role("button", name="Manage Projects", exact=True).click()
    page.get_by_role("button", name="Start Project backup", exact=True).click()
    expect(page.get_by_role("heading", name="Jobs", exact=True)).to_be_visible()
    with page.expect_download() as download:
        page.get_by_role("button", name="Download Project backup", exact=True).click()
    backup = root / "quarry.tar.gz"
    download.value.save_as(backup)
    page.get_by_role("button", name="Manage Projects", exact=True).click()
    page.get_by_label("Brightway Project backup").set_input_files(backup)
    restored = "Restored quarry"
    page.get_by_label("Restore as").fill(restored)
    prepare_project_restore(page).get_by_role("button", name="Review Project restore", exact=True).click()
    page.get_by_role("button", name="Restore Project", exact=True).click()
    expect(page.locator("#message")).to_have_text("Project restored.")
    run_quarry(restored)
    print("Sankey PNG clipboard and Brightway backup restore passed.", flush=True)
    check_project_management(page, root, backup, restored)

    open_project_view(page, "Databases")
    page.get_by_role("button", name="Manage databases", exact=True).click()
    page.get_by_role("navigation", name="Database tasks", exact=True).get_by_role("button", name="Export inventory", exact=True).click()
    export = page.locator("section").filter(has=page.get_by_role("heading", name="Export inventory", exact=True))
    export.locator("select").nth(0).select_option("inventory")
    export.locator("select").nth(1).select_option("bw2package")
    export.get_by_role("button", name="Start export", exact=True).click()
    download = download_inventory_result(page, "Export inventory to Brightway package")
    package = root / "inventory.bw2package"
    download.save_as(package)
    open_project_view(page, "Databases")
    page.get_by_role("button", name="Manage databases", exact=True).click()
    page.get_by_role("navigation", name="Database tasks", exact=True).get_by_role("button", name="Import inventory", exact=True).click()
    area = page.locator("section").filter(has=page.get_by_role("heading", name="Import inventory", exact=True))
    area.get_by_label("Inventory file").set_input_files(package)
    area.get_by_role("button", name="Review file").click()
    expect(area.get_by_role("button", name="Import database")).to_be_disabled()
    area.get_by_label("New database name").fill("Imported inventory")
    area.get_by_role("button", name="Validate links").click()
    area.get_by_role("button", name="Import database").click()
    expect(page.get_by_role("heading", name="Imported inventory", exact=True)).to_be_visible()
    page.get_by_role("button", name="Stone quarry", exact=True).click()
    expect(page.get_by_role("spinbutton", name=re.compile("Mineral dust"))).to_have_value("2")
    print("Brightway package review and import retained the saved exchange.", flush=True)
    check_excel_inventory_preview(page, origin, token, root)
    check_impact_import(page, root)
    check_category_conflicts(page, root)
    check_workspace_navigation(page)
    check_factor_batches(page, origin, token)
    check_category_tree_batches(page, origin, token)
    check_setup_selection(page, origin, token)
    check_setup_table_controls(page, origin, token)
    check_database_batches(page, origin, token)
    check_activity_data(page, origin, token)
    check_consumer_table(page, origin, token)
    check_parameterized_flows(page, origin, token)
    check_scenario_file_inclusion(page, origin, token)
    if os.environ.get("AB_TEST_CLIC_SERVER_READY"):
        check_clic_catalogue(page)
    check_inventory_provider_drag(page, origin, token)
    check_ecoinvent_archive(page)


def check_shared_toolbar(page):
    page.set_viewport_size({"width": 864, "height": 760})
    toolbar = page.get_by_role("banner")
    for label in ("Project", "Search Project", "Project outputs", "Jobs", "More"):
        control = (toolbar.get_by_role("combobox", name=label, exact=True) if label == "Project"
                   else toolbar.get_by_role("button", name=label, exact=True))
        expect(control).to_be_in_viewport(ratio=1, timeout=3000)

    more = toolbar.get_by_role("button", name="More", exact=True)
    settings = toolbar.get_by_role("button", name="Settings", exact=True)
    expect(settings).to_be_hidden()
    more.press("Enter")
    expect(settings).to_be_visible()
    settings.press("Escape")
    expect(settings).to_be_hidden()
    expect(more).to_be_focused()
    more.press("Enter")
    settings.press("Enter")
    main = page.get_by_role("main")
    expect(main.get_by_role("heading", name="Settings", exact=True)).to_be_visible()
    expect(settings).to_be_hidden()
    sidebar = page.get_by_role("navigation", name="Workspaces", exact=True)
    hub = sidebar.get_by_role("button", name="Hub", exact=True)
    first_setting = main.get_by_role("heading", name="Settings", exact=True)
    initial_setting_position = first_setting.bounding_box()["y"]
    toolbar_position = toolbar.bounding_box()["y"]
    hub_position = hub.bounding_box()["y"]
    main.hover()
    page.mouse.wheel(0, 650)
    page.wait_for_function("""({ name, initialY }) =>
        [...document.querySelectorAll('main h1')].some(heading =>
            heading.textContent === name && heading.getBoundingClientRect().top < initialY)""",
        arg={"name": "Settings", "initialY": initial_setting_position}, timeout=3000)
    assert toolbar.bounding_box()["y"] == toolbar_position
    assert hub.bounding_box()["y"] == hub_position
    hub.click()


def browser_pane(page):
    pane = page.get_by_role("complementary", name="Activity Browser pane")
    if not pane.is_visible():
        page.get_by_role("navigation", name="Workspaces", exact=True).get_by_role(
            "button", name="Activity Browser", exact=True).click()
    expect(pane).to_be_visible()
    expand = pane.get_by_role("button", name="Expand Activity Browser pane", exact=True)
    if expand.is_visible():
        expand.click()
    return pane


def project_view_control(page, name):
    pane = browser_pane(page)
    if name == "Project Parameters":
        return pane.get_by_role("button", name=name, exact=True)
    tab = pane.get_by_role("tab", name=name, exact=True)
    if tab.get_attribute("aria-selected") != "true":
        tab.click()
    return pane.get_by_role("button", name="Open full view", exact=True)


def open_project_view(page, name):
    project_view_control(page, name).click()


def open_options(scope, label):
    summary = scope.locator("summary").filter(has_text=re.compile(rf"^{re.escape(label)}")).first
    expect(summary).to_be_visible()
    if not summary.locator("..").evaluate("(details) => details.open"):
        summary.click()
    return summary


def grouped_action(scope, group, name):
    control = scope.get_by_role("button", name=name, exact=True)
    if not control.is_visible():
        scope.get_by_role("button", name=group, exact=True).click()
    return control


def check_project_browsing(page):
    page.set_viewport_size({"width": 864, "height": 760})
    main = page.get_by_role("main")
    sidebar = page.get_by_role("navigation", name="Workspaces", exact=True)
    for section, title in (("Databases", "Project databases"), ("Impact categories", "Impact categories"),
                           ("Calculation setups", "Calculation setups"), ("Project Parameters", "Parameters")):
        expect(sidebar.get_by_role("button", name=section, exact=True)).to_have_count(0)
        project_view_control(page, section).press("Enter")
        expect(main.get_by_role("heading", name=title, level=1, exact=True)).to_be_focused()
    expect(main.get_by_role("heading", name="Parameterized flows", exact=True)).to_be_visible()
    sidebar.get_by_role("button", name="Hub", exact=True).click()
    toolbar = page.get_by_role("banner")
    toolbar.get_by_role("button", name="More", exact=True).click()
    toolbar.get_by_role("button", name="Reset layout", exact=True).click()


def check_activity_card_options(page):
    main = page.get_by_role("main")

    def show_cards(enabled):
        project_toolbar_button(page, "Settings").click()
        main.get_by_role("checkbox", name="Show database Activities as cards", exact=True).set_checked(enabled)
        main.get_by_role("button", name="Save settings", exact=True).click()
        expect(page.locator("#message")).to_contain_text("Settings saved")

    show_cards(True)
    open_project_view(page, "Databases")
    main.get_by_role("button", name="inventory", exact=True).click()
    cards = main.locator(".activity-card")
    expect(cards.first).to_be_visible()
    options = open_options(main, "Activity table options")
    expect(options.locator("..").get_by_text("Columns", exact=True)).to_be_hidden()
    activity_type = main.get_by_role("combobox", name="Type", exact=True)
    activity_type.select_option("processes")
    expect(activity_type).to_be_focused()
    main.get_by_label("Group by", exact=True).select_option("location")
    expect(main.get_by_label("Group by", exact=True)).to_be_focused()
    expect(main.locator(".inventory-card-groups summary").filter(has_text=re.compile(r"^CH$"))).to_be_visible()
    options.press("Escape")
    expect(options).to_have_attribute("aria-description", "Grouped by Location")

    project_toolbar_button(page, "Search Project").click()
    expect(cards.get_by_role("button", name="Mineral dust", exact=True)).to_be_visible()
    open_options(main, "Activity table options")
    activity_type.select_option("elementary")
    expect(activity_type).to_be_focused()
    expect(cards.get_by_role("button", name="Stone quarry", exact=True)).to_have_count(0)
    expect(cards.get_by_role("button", name="Mineral dust", exact=True)).to_be_visible()
    show_cards(False)


def check_open_tab_position(page):
    page.set_viewport_size({"width": 1400, "height": 890})
    tabs = page.get_by_role("navigation", name="Open views", exact=True)
    main = page.get_by_role("main")
    expect(tabs).to_be_visible()
    assert tabs.bounding_box()["y"] < main.bounding_box()["y"], "Fresh preferences should place open tabs at the top"
    position = page.get_by_label("Open views position", exact=True)
    settings = page.get_by_role("banner").get_by_role("button", name="Settings", exact=True)
    settings.click()
    expect(position).to_have_value("top")
    position.select_option("right")
    main.get_by_role("button", name="Save settings", exact=True).click()
    expect(page.locator("#message")).to_contain_text("Settings saved")
    page.reload()
    expect(page.get_by_role("main").get_by_role("heading", name="Alpine materials", exact=True)).to_be_visible()
    assert tabs.bounding_box()["x"] > main.bounding_box()["x"]
    page.set_viewport_size({"width": 864, "height": 760})
    page.wait_for_function("""() => document.querySelector('nav[aria-label="Open views"]').getBoundingClientRect().top
        < document.querySelector('main').getBoundingClientRect().top""")
    page.set_viewport_size({"width": 1400, "height": 890})
    page.wait_for_function("""() => document.querySelector('nav[aria-label="Open views"]').getBoundingClientRect().left
        > document.querySelector('main').getBoundingClientRect().left""")
    settings.click()
    expect(position).to_have_value("right")
    position.select_option("top")
    main.get_by_role("button", name="Save settings", exact=True).click()
    expect(page.locator("#message")).to_contain_text("Settings saved")
    page.get_by_role("navigation", name="Workspaces", exact=True).get_by_role("button", name="Hub", exact=True).click()


def check_compact_exchange_editing(page):
    page.set_viewport_size({"width": 1400, "height": 890})
    pane = browser_pane(page)
    pane.get_by_role("tab", name="Databases", exact=True).click()
    database = pane.get_by_role("row").filter(has=page.get_by_role("button", name="biosphere", exact=True))
    expect(database.get_by_role("cell", name="Read-only", exact=True)).to_be_visible()
    lock = database.get_by_role("img", name="Read-only", exact=True)
    expect(lock).to_be_in_viewport()
    lock.evaluate("icon => icon.decode()")
    database.get_by_role("button", name="biosphere", exact=True).click()
    dust = pane.get_by_role("row").filter(has=page.get_by_role("button", name="Mineral dust", exact=True))
    expect(dust.get_by_role("img", name="Read-only", exact=True)).to_be_visible()
    dust.get_by_role("img", name="emission", exact=True).evaluate("icon => icon.decode()")
    dust.get_by_role("button", name="Mineral dust", exact=True).click()
    main = page.get_by_role("main")
    expect(main.locator('.activity-heading h1 img[src="/icons/locked.png"]')).to_be_visible()
    expect(main.get_by_text("Read-only", exact=True)).to_be_visible()
    pane.get_by_role("button", name=re.compile("All databases$")).click()
    pane.get_by_role("button", name="inventory", exact=True).click()
    first_activity = pane.locator(".inventory-table tbody tr").first
    expect(first_activity).to_be_in_viewport()
    first_activity.locator("button").first.hover()
    page.mouse.wheel(0, 600)
    page.wait_for_function("() => document.querySelector('#model-pane-body').scrollTop >= 100")
    quarry = pane.get_by_role("row").filter(has=page.get_by_role("button", name="Stone quarry", exact=True))
    quarry.get_by_role("img", name="Process with reference product", exact=True).evaluate("icon => icon.decode()")
    expect(quarry.get_by_role("img", name="Read-only", exact=True)).to_have_count(0)
    quarry.get_by_role("button", name="Stone quarry", exact=True).click()
    expect(main.get_by_role("button", name="Add flow", exact=True)).to_be_in_viewport(ratio=1)
    outputs = main.get_by_role("region", name="Outputs", exact=True)
    inputs = main.get_by_role("region", name="Inputs", exact=True)
    for table, label, icon_direction in ((outputs, "Outputs", "row"), (inputs, "Inputs", "row-reverse")):
        icon = table.get_by_role("heading", name=label, exact=True).locator('.flow-direction-icon')
        expect(icon).to_be_visible()
        expect(icon).to_have_css("flex-direction", icon_direction)
    row = outputs.get_by_role("row").filter(has=page.get_by_role("spinbutton", name=re.compile("Mineral dust")))
    row.get_by_role("img", name="emission", exact=True).evaluate("icon => icon.decode()")
    amount = row.get_by_role("spinbutton")
    display = row.locator(".flow-amount-display")
    original = amount.input_value()
    expect(display).to_be_visible()
    amount.fill("0.000000123456789")
    expect(display).to_be_hidden()
    amount.press("Enter")
    expect(page.locator("#message")).to_have_text("Flow amount saved.")
    inputs.get_by_role("heading", name="Inputs", exact=True).click()
    expect(display).to_have_text(re.compile(r"1\.23457[eE]-7"))
    expect(display).to_be_visible()
    amount.focus()
    expect(display).to_be_hidden()
    assert float(amount.input_value()) == 0.000000123456789
    amount.fill(original)
    amount.press("Enter")
    expect(page.locator("#message")).to_have_text("Flow amount saved.")
    save = row.get_by_role("button", name="Save", exact=True)
    cancel = row.get_by_role("button", name="Cancel", exact=True)
    supplier = inputs.get_by_role("row").filter(has=page.get_by_role("button", name="Gravel", exact=True)).first
    expect(supplier.locator('td[data-flow-column="provider"]')).to_have_text("Gravel supplier 01")
    expect(supplier.locator('td[data-flow-column="location"]')).to_have_text("CH")
    expect(supplier.locator('td[data-flow-column="provider"]')).to_be_visible()
    expect(supplier.locator('td[data-flow-column="location"]')).to_be_visible()

    for width, height in ((1400, 890), (864, 760)):
        page.set_viewport_size({"width": width, "height": height})
        for table in (outputs, inputs):
            data_headings = table.locator('thead th[data-flow-column]:visible')
            expect(data_headings.nth(0)).to_have_text("Amount")
            expect(data_headings.nth(1)).to_have_text("Unit")
            expect(table.get_by_role("row").nth(1)).to_be_in_viewport(ratio=1)

    browser_pane(page)
    identity = supplier.locator('td[data-flow-column="product"]')
    expect(identity.locator('.flow-provider-name')).to_be_in_viewport(ratio=.999)
    expect(identity.locator('.flow-provider-location')).to_be_in_viewport(ratio=.999)
    expect(inputs.get_by_role("button", name="Sort by Provider", exact=True)).to_be_visible()
    actions = supplier.get_by_role("button", name="Actions for Gravel supplier 01", exact=True)
    expect(actions).to_have_text("⋯")
    expect(actions).to_have_attribute("title", "Actions for Gravel supplier 01")
    expect(supplier.get_by_role("img", name="Comment", exact=True)).to_have_count(0)
    actions.press("Enter")
    editor = inputs.locator('.exchange-editor')
    expect(editor.get_by_role("heading", name="Gravel supplier 01", exact=True)).to_be_focused()
    expect(inputs.locator('.flow-table + .exchange-editor')).to_be_visible()
    close = editor.get_by_role("button", name="Close", exact=True)
    expect(close).to_have_text("×")
    close.press("Enter")
    expect(editor).to_be_hidden()
    expect(actions).to_be_focused()
    actions.press("Enter")
    editor.get_by_role("button", name="Edit comment", exact=True).click()
    comment = editor.get_by_role("textbox", name="Comment", exact=True)
    original_comment = comment.input_value()
    comment.fill("Unsaved supplier comment")
    with page.expect_event("dialog"):
        page.once("dialog", lambda dialog: dialog.dismiss())
        close.press("Enter")
    expect(comment).to_have_value("Unsaved supplier comment")
    comment.fill(original_comment)
    comment.press("Escape")
    expect(editor).to_be_hidden()
    expect(actions).to_be_focused()

    original = amount.input_value()
    initial_height = row.bounding_box()["height"]
    expect(save).to_be_hidden()
    expect(cancel).to_be_hidden()
    amount.fill("2.25")
    expect(save).to_be_in_viewport(ratio=.999)
    expect(cancel).to_be_in_viewport(ratio=.999)
    assert amount.evaluate("""input => {
        const { right, top, height } = input.getBoundingClientRect();
        return document.elementFromPoint(right - 2, top + height / 2) === input;
    }"""), "The Actions column should leave the right edge of the amount field accessible"
    assert row.bounding_box()["height"] == initial_height
    cancel.press("Enter")
    expect(amount).to_have_value(original)
    expect(amount).to_be_focused()
    expect(save).to_be_hidden()
    amount.fill("2.5")
    save.press("Enter")
    expect(page.locator("#message")).to_have_text("Flow amount saved.")
    expect(amount).to_be_focused()
    page.reload()
    expect(amount).to_have_value("2.5")
    amount.fill(original)
    amount.press("Enter")
    expect(page.locator("#message")).to_have_text("Flow amount saved.")
    expect(amount).to_be_focused()
    row.get_by_role("checkbox").check()
    expect(outputs.get_by_text("1 selected", exact=True)).to_be_visible()
    expect(outputs.get_by_role("button", name="Delete selected flows", exact=True)).to_be_visible()
    expect(inputs.get_by_role("button", name="Delete selected flows", exact=True)).to_be_hidden()
    row.get_by_role("checkbox").uncheck()

    input_table = inputs.locator(".flow-table")
    input_table.evaluate("""table => {
        table.scrollTop = 0;
        table.scrollIntoView({ block: 'center', inline: 'nearest' });
    }""")
    grip = inputs.locator(".flow-drag-grip").first
    expect(grip).to_be_in_viewport()
    source = grip.bounding_box()
    destination = input_table.bounding_box()
    view_scroll = main.evaluate("view => view.scrollTop")
    page.mouse.move(source["x"] + source["width"] / 2, source["y"] + source["height"] / 2)
    page.mouse.down()
    try:
        page.mouse.move(destination["x"] + destination["width"] / 2,
                        destination["y"] + destination["height"] - 7)
        page.wait_for_function("table => table.scrollTop > 0", arg=input_table.element_handle())
        assert main.evaluate("view => view.scrollTop") == view_scroll, "Dragging at a table edge should scroll only the table"
    finally:
        page.mouse.move(4, 4)
        page.mouse.up()
    project_toolbar_button(page, "Reset layout").click()


def check_large_project_registry(page, origin):
    names = [f"Fixture Project {index:05}" for index in range(12_000)]
    entries = [{"name": name, "version": "Brightway 2.5", "directory": f"/fixture/{name}"} for name in names]

    def project_summary(route):
        if route.request.method != "GET":
            route.continue_()
            return
        response = route.fetch()
        state = response.json()
        state["projects"].extend(names)
        state["projectDetails"].extend(entries)
        route.fulfill(response=response, json=state)

    page.route(f"{origin}/api/project", project_summary)
    page.reload()
    project = page.get_by_role("banner").get_by_role("combobox", name="Project", exact=True)
    expect(project).to_have_value("Alpine materials")
    project.fill(names[-1])
    expect(page.get_by_role("listbox", name="Project suggestions")
           .get_by_role("option", name=names[-1], exact=True)).to_be_visible()
    project.press("Escape")
    project_toolbar_button(page, "Manage Projects").click()

    main = page.get_by_role("main")
    registry = main.get_by_role("heading", name="Registered Projects", exact=True).locator("../..")
    rows = registry.locator("tbody > tr")
    expect(rows).to_have_count(50)
    first = rows.first.inner_text()
    selector = rows.first.get_by_role("checkbox")
    selector.check()
    next_page = registry.get_by_role("button", name="Next page", exact=True)
    next_page.press("Enter")
    expect(next_page).to_be_focused()
    assert rows.first.inner_text() != first
    registry.get_by_role("button", name="Previous page", exact=True).click()
    assert rows.first.inner_text() == first
    expect(selector).to_be_checked()
    registry.get_by_text("Project table options", exact=True).click()
    registry.get_by_role("searchbox", name="Contains", exact=True).fill(names[-1])
    registry.get_by_role("button", name="Apply filter", exact=True).click()
    expect(registry.get_by_role("cell", name=names[-1], exact=True)).to_be_visible()

    main.get_by_label("Project action", exact=True).select_option("duplicate")
    for label in ("Project to duplicate", "Source Project"):
        control = main.get_by_label(label, exact=True)
        control.fill(names[-1])
        expect(main.get_by_role("listbox", name=f"{label} suggestions")
               .get_by_role("option", name=names[-1], exact=True)).to_be_visible()
        control.press("ArrowDown")
        control.press("Enter")
        expect(control).to_have_value(names[-1])

    project.fill("Legacy quarry")
    suggestion = page.get_by_role("listbox", name="Project suggestions").get_by_role("option", name="Legacy quarry", exact=True)
    with page.expect_response(lambda response: response.url == f"{origin}/api/project"
                              and response.request.method == "POST") as switched:
        suggestion.click()
    assert switched.value.json()["project"] == "Legacy quarry"
    expect(page.get_by_role("banner").get_by_role("combobox", name="Project", exact=True)).to_have_value("Legacy quarry")


def check_compact_layout(page, origin, token, root):
    page.goto(f"{origin}/#{token}")
    expect(page.locator("#project")).to_have_value("Alpine materials")
    check_open_tab_position(page)
    check_shared_toolbar(page)
    check_project_browsing(page)
    check_compact_exchange_editing(page)
    check_compact_activity_details(page)
    check_compact_lca_results(page)
    check_saved_pane_layout(page)
    check_pane_editor_lifecycle(page)
    for theme in ("light", "dark"):
        if page.locator("html").get_attribute("data-theme") != theme:
            project_toolbar_button(page, "Toggle color theme").click()
        expect(page.locator("html")).to_have_attribute("data-theme", theme)
        check_assessment_workspace_layout(page)
        check_scenario_dataset_workspace_layout(page)
    check_project_outputs_startup(page)
    check_large_project_registry(page, origin)
    print("The dense Project passed the compact Activity Browser, Results, pane, and Workspace browser checks.", flush=True)


def project_toolbar_button(page, name):
    toolbar = page.get_by_role("banner")
    control = toolbar.get_by_role("button", name=name, exact=True)
    if not control.is_visible():
        toolbar.get_by_role("button", name="More", exact=True).click()
    return control


def check_setup_action_groups(main):
    expect(main.get_by_role("button", name="Run calculation", exact=True)).to_be_visible()
    expect(main.get_by_role("combobox", name="Calculation mode", exact=True)).to_have_value("standard")
    expect(main.get_by_role("button", name="Add reference flow", exact=True)).to_be_visible()
    expect(main.get_by_role("button", name="Add category", exact=True)).to_be_visible()
    send = main.get_by_role("button", name="Send to", exact=True)
    expect(main.get_by_role("button", name="Open in edges", exact=True)).to_be_hidden()
    send.press("Enter")
    expect(main.get_by_role("button", name="Open in edges", exact=True)).to_be_focused()
    main.get_by_role("button", name="Open in edges", exact=True).press("Escape")
    expect(send).to_be_focused()
    demands = main.get_by_role("region", name="Reference flows", exact=True)
    row = demands.get_by_role("row").nth(1)
    actions = row.get_by_role("button", name="Actions for reference flow 1", exact=True)
    expect(row.get_by_role("button", name="Move down", exact=True)).to_be_hidden()
    actions.press("Enter")
    expect(row.get_by_role("button", name="Edit", exact=True)).to_be_focused()
    row.get_by_role("button", name="Edit", exact=True).press("Escape")
    expect(actions).to_be_focused()
    options = open_options(demands, "Reference flow table options")
    open_options(demands, "Columns")
    demands.get_by_role("checkbox", name="Product", exact=True).check()
    demands.get_by_role("checkbox", name="Demand", exact=True).uncheck()
    expect(row.get_by_text("Flow actions", exact=True)).to_have_count(0)
    actions.press("Enter")
    expect(row.get_by_role("button", name="Open Activity", exact=True)).to_be_visible()
    expect(row.get_by_role("button", name="Open flow in TRAILS", exact=True)).to_be_visible()
    row.get_by_role("button", name="Open Activity", exact=True).press("Escape")
    demands.get_by_role("checkbox", name="Demand", exact=True).check()
    demands.get_by_role("checkbox", name="Product", exact=True).uncheck()
    options.press("Escape")


def check_activity_action_groups(main):
    expect(main.get_by_role("button", name="Add flow", exact=True)).to_be_visible()
    expect(main.get_by_role("button", name="Edit details", exact=True)).to_be_hidden()
    actions = main.get_by_role("button", name="Activity actions", exact=True)
    actions.press("Enter")
    expect(main.get_by_role("button", name="Copy Activity", exact=True)).to_be_visible()
    expect(main.get_by_role("button", name="Delete", exact=True)).to_be_visible()
    main.get_by_role("dialog", name="Activity actions", exact=True).press("Escape")
    expect(actions).to_be_focused()
    main.get_by_role("tab", name="Description", exact=True).click()
    expect(main.get_by_role("button", name="Edit details", exact=True)).to_be_visible()
    main.get_by_role("tab", name="Flows", exact=True).click()


def check_database_task_groups(page):
    open_project_view(page, "Databases")
    main = page.get_by_role("main")
    options = open_options(main, "Table options")
    grid = main.get_by_role("region", name="Database list", exact=True)
    expect(grid.get_by_role("columnheader", name="Backend", exact=True)).to_be_hidden()
    main.get_by_role("checkbox", name="Backend", exact=True).check()
    options.press("Escape")
    expect(options).to_have_attribute("aria-description", "Custom columns")
    expect(grid.get_by_role("columnheader", name="Backend", exact=True)).to_be_visible()
    main.get_by_role("button", name="Manage databases", exact=True).click()
    tasks = main.get_by_role("navigation", name="Database tasks", exact=True)
    name = main.get_by_role("textbox", name="Database name", exact=True)
    name.fill("An unsubmitted database")
    expect(main.get_by_role("button", name="Review file", exact=True)).to_be_hidden()
    tasks.get_by_role("button", name="Import inventory", exact=True).click()
    expect(main.get_by_role("button", name="Review file", exact=True)).to_be_visible()
    expect(name).to_be_hidden()
    tasks.get_by_role("button", name="Create a database", exact=True).click()
    expect(name).to_have_value("An unsubmitted database")
    name.clear()
    tasks.get_by_role("button", name="Import ecoinvent", exact=True).click()
    main.get_by_label("Release source", exact=True).select_option("local")
    main.get_by_label("Release archive", exact=True).set_input_files({
        "name": "ecoinvent-3.10.1-cutoff.7z", "mimeType": "application/x-7z-compressed", "buffer": b"",
    })
    workbook_options = open_options(main, "Impact category workbook")
    main.get_by_label("Impact categories", exact=True).select_option("file")
    workbook_options.press("Escape")
    expect(workbook_options).to_have_attribute("aria-description", "Choose local workbook")
    workbook = main.get_by_label("LCIA Implementation workbook", exact=True)
    expect(workbook).to_be_hidden()
    main.get_by_role("button", name="Start import", exact=True).click()
    expect(workbook).to_be_focused()
    open_project_view(page, "Impact categories")
    main.get_by_role("button", name="Import and export", exact=True).click()
    files = main.get_by_role("navigation", name="Impact category file tasks", exact=True)
    expect(main.get_by_role("button", name="Review import", exact=True)).to_be_visible()
    expect(main.get_by_role("button", name="Download template", exact=True)).to_be_hidden()
    files.get_by_role("button", name="Export and templates", exact=True).click()
    expect(main.get_by_role("button", name="Download template", exact=True)).to_be_visible()
    expect(main.get_by_role("button", name="Review import", exact=True)).to_be_hidden()


def check_score_action_groups(main):
    scores = main.get_by_role("heading", name="LCA scores", exact=True).locator("..").locator("..")
    expect(scores.get_by_role("button", name="Open this result", exact=True)).to_be_visible()
    expect(scores.get_by_label("Display", exact=True)).to_be_hidden()
    options = scores.get_by_text("Display options", exact=False).first
    options.press("Enter")
    expect(scores.get_by_label("Display", exact=True)).to_have_value("plot")
    scores.get_by_label("Display", exact=True).press("Escape")
    expect(options).to_be_focused()
    expect(scores.get_by_role("button", name="Download CSV", exact=True)).to_be_hidden()
    export = scores.get_by_role("button", name="Export scores", exact=True)
    export.press("Enter")
    expect(scores.get_by_role("button", name="Download CSV", exact=True)).to_be_focused()
    scores.get_by_role("button", name="Download CSV", exact=True).press("Escape")
    expect(export).to_be_focused()


def check_visual_refresh(page, origin, token, root, *, width, height, theme, evidence):
    page.set_viewport_size({"width": width, "height": height})
    page.goto(f"{origin}/#{token}")
    expect(page.locator("#project")).to_have_value("Alpine materials")
    if page.locator("html").get_attribute("data-theme") != theme:
        project_toolbar_button(page, "Toggle color theme").click()
    expect(page.locator("html")).to_have_attribute("data-theme", theme)

    def capture(surface):
        if evidence:
            page.screenshot(path=evidence / f"{width}x{height}-{theme}-{surface}.png", animations="disabled")

    pane = browser_pane(page)
    pane.get_by_role("tab", name="Databases", exact=True).click()
    pane.get_by_role("button", name="inventory", exact=True).click()
    pane.get_by_role("button", name="Stone quarry", exact=True).click()
    main = page.get_by_role("main")
    expect(main.get_by_role("heading", name="Stone quarry", level=1, exact=True)).to_be_visible()
    project_toolbar_button(page, "Reset layout").click()
    check_activity_action_groups(main)
    expect(main.get_by_role("button", name="Add flow", exact=True)).to_be_in_viewport(ratio=.999)
    for name in ("Outputs", "Inputs"):
        region = main.get_by_role("region", name=name, exact=True)
        expect(region.get_by_role("row").nth(1)).to_be_in_viewport(ratio=.999)
    capture("activity")
    amount = main.get_by_role("spinbutton", name=re.compile("Mineral dust"))
    amount.fill("3")
    amount.press("Enter")
    expect(page.locator("#message")).to_have_text("Flow amount saved.")
    page.reload()
    expect(amount).to_have_value("3")

    open_project_view(page, "Calculation setups")
    main.get_by_role("button", name="Quarry assessment", exact=True).click()
    check_setup_action_groups(main)
    run_calculation = main.get_by_role("button", name="Run calculation", exact=True)
    expect(run_calculation).to_be_in_viewport(ratio=.999)
    capture("setup")
    run_calculation.click()
    results = main.get_by_role("navigation", name="Calculation result views", exact=True)
    expect(results.locator('[aria-current="page"]')).to_have_text("Process contributions")
    expect(main.get_by_role("group", name="Filtered results", exact=True)).to_be_visible()
    capture("results")
    results.get_by_role("button", name="LCA scores", exact=True).click()
    scores = main.get_by_role("heading", name="LCA scores", exact=True).locator("..").locator("..")
    check_score_action_groups(main)
    expect(scores.get_by_role("img", name="LCA score comparison", exact=True)).to_be_in_viewport(ratio=.65)
    expect(results.get_by_role("button")).to_have_text(RESULT_VIEWS)
    open_options(scores, "Display options")
    scores.get_by_label("Display", exact=True).select_option("table")
    comparison = scores.get_by_role("region", name="LCA score comparison table", exact=True)
    result = comparison.get_by_role("row").filter(has_text="Illustrative, Air emissions")
    score = float(result.get_by_role("cell").nth(2).inner_text())
    assert math.isclose(score, 57, rel_tol=1e-6), f"Expected a score of 57 kg eq, got {score}"

    check_database_task_groups(page)
    open_project_view(page, "Calculation setups")
    main.get_by_role("button", name="Quarry assessment", exact=True).click()
    grouped_action(main, "Send to", "Open in edges").click()
    expect(main.get_by_text("Captured from Quarry assessment", exact=True)).to_be_visible()
    expect(main.get_by_text("2 kilogram", exact=True)).to_be_visible()
    assert parse_qs(urlsplit(page.url).query)["project"] == ["Alpine materials"]
    open_project_view(page, "Calculation setups")
    main.get_by_role("button", name="Quarry assessment", exact=True).click()
    grouped_action(main, "Actions for reference flow 1", "Open row in edges").click()
    expect(main.get_by_text("Captured from Quarry assessment", exact=True)).to_be_visible()
    assert parse_qs(urlsplit(page.url).query)["rows"] == ["0"]
    open_project_view(page, "Calculation setups")
    main.get_by_role("button", name="Quarry assessment", exact=True).click()
    grouped_action(main, "Actions for reference flow 1", "Open flow in TRAILS").click()
    expect(main.get_by_text(re.compile(r"Captured reference flow · 2 kilogram.*Stone quarry"))).to_be_visible()
    check_package_handoffs(page)
    expect(page.locator("#project")).to_have_value("Alpine materials")
    capture("handoff")
    print(f"{width} × {height} {theme}: visible Inputs and Outputs, saved flow, 57 kg eq result, and reference flow handoff passed.", flush=True)


def check_results_redesign(page, origin, token, root):
    errors = []
    page.on("pageerror", lambda error: errors.append(error.message))
    page.goto(f"{origin}/#{token}")
    page.locator("#project").select_option("Results cases")
    expect(page).to_have_title("Results cases · Activity Hub")
    headers = {"Authorization": f"Bearer {token}"}

    def api(path, values=None):
        url = f"{origin}/api/{path}"
        if values is not None:
            return page.request.post(url, data=values, headers=headers, fail_on_status_code=True).json()
        return page.request.get(url, headers=headers, fail_on_status_code=True).json()

    live = api("project")
    context = {key: live[key] for key in ("project", "revision")}
    setup = "Multi-case assessment"
    quarry = next(row for row in api("activities?database=inventory")["activities"] if row["location"] == "CH" and row["name"] == "Stone quarry")
    emission = next(flow for flow in api(f"activity?id={quarry['id']}")["flows"] if flow["providerCode"] == "dust")
    template = api("flow/manage", {**context, "operation": "copy-sdf", "activity": quarry["id"], "flow": emission["id"]})["text"]
    [exchange] = csv.DictReader(StringIO(template), delimiter="\t")
    exchange.pop("amount")
    file = StringIO()
    writer = csv.DictWriter(file, fieldnames=[*exchange, "Low", "High"], delimiter=";")
    writer.writeheader()
    writer.writerow({**exchange, "Low": 1, "High": 3})
    query = urlencode({**context, "setup": setup, "filename": "multi-case.csv"})
    page.request.post(f"{origin}/api/scenarios/upload?{query}", data=file.getvalue().encode(),
                      headers={**headers, "Content-Type": "application/octet-stream"}, fail_on_status_code=True)

    def finished(identifier):
        deadline = time.monotonic() + 25
        job = api(f"job?id={identifier}")
        while job["state"] == "running" and time.monotonic() < deadline:
            time.sleep(.2)
            job = api(f"job?id={identifier}")
        assert job["state"] == "complete", job.get("error") or job["state"]
        return job

    def run_case():
        response = api("calculation", {**context, "setup": setup, "mode": "scenario"})
        identifier = response["id"]
        assert len(finished(identifier)["result"]["scores"]) == 8
        return identifier

    first = run_case()
    page.goto(f"{origin}/?{urlencode({'result': first, 'section': 'process', 'project': live['project']})}")
    main = page.get_by_role("main")
    tabs = main.get_by_role("navigation", name="Calculation result views")
    case = main.get_by_role("combobox", name="Reference flow, category and scenario", exact=True)
    case.select_option("7")
    tabs.get_by_role("button", name="Elementary flow contributions", exact=True).click()
    expect(case).to_have_value("7")
    address = page.url
    page.reload()
    expect(case).to_have_value("7")
    assert parse_qs(urlsplit(address).query)["case"] == ["7"]

    second = run_case()
    page.goto(f"{origin}/?{urlencode({'result': second, 'section': 'process', 'project': live['project'], 'case': 2})}")
    expect(case).to_have_value("2")
    page.goto(address)
    expect(case).to_have_value("7")
    case.select_option("0")
    main.get_by_role("button", name="Previous result case", exact=True).click()
    expect(case).to_have_value("7")

    def visit(name):
        tabs.get_by_role("button", name=name, exact=True).click()

    def download_result(name):
        try:
            with page.expect_download() as download:
                groups = {"Download table CSV": "Export table", "Download chart SVG": "Export plot",
                          "Download traversal CSV": "Export table", "Download graph PNG": "Export graph",
                          "Download SVG": "Export plot", "Download Excel": "Export sensitivity results"}
                grouped_action(main, groups[name], name).click()
        except Exception as error:
            message = page.locator("#message").text_content()
            raise AssertionError(f"{name} did not download. Activity Hub message: {message!r}") from error
        return download.value.path().read_bytes()

    def visible_boxes(first, second):
        expect(first).to_be_visible()
        expect(second).to_be_visible()
        a, b = first.bounding_box(), second.bounding_box()
        assert a is not None and b is not None, (a, b)
        return a, b

    visit("Process contributions")
    main.get_by_role("button", name="Compare contributions", exact=True).click()
    visit("LCA scores")
    scores = main.locator(".score-overview")
    scores.get_by_label("Impact category", exact=True).select_option("1")
    scores.get_by_label("Scenario", exact=True).select_option("1")
    scores.get_by_label("Score to open", exact=True).select_option("5")
    assert parse_qs(urlsplit(page.url).query)["case"] == ["7"]
    scores.get_by_role("button", name="Open this result", exact=True).click()
    expect(case).to_have_value("5")
    visit("Inventory")
    inventory_options = open_options(main, "Inventory filters")
    main.get_by_label("Characterization factors", exact=True).select_option("with")
    expect(inventory_options).to_have_attribute("aria-description", "With characterization factors")
    expect(main.get_by_role("button", name="Export inventory", exact=True)).to_be_visible()
    main.get_by_label("Characterization factors", exact=True).select_option("all")
    inventory_options.press("Escape")
    main.get_by_label("Scenario", exact=True).select_option("Low")
    main.get_by_label("Reference flow and impact category to open", exact=True).select_option("2")
    assert parse_qs(urlsplit(page.url).query)["case"] == ["5"]
    main.get_by_role("button", name="Open this result", exact=True).click()
    expect(case).to_have_value("2")
    case.select_option("7")

    rankings = main.get_by_role("group", name="Filtered results", exact=True)
    expect(rankings).to_be_visible()
    page.set_viewport_size({"width": 1720, "height": 890})
    ranking_pane = main.locator(".contribution-ranking-chart")
    table_pane = main.locator(".contribution-result-table")
    expect(table_pane.get_by_role("columnheader").nth(1)).to_have_text("Value")
    expect(table_pane.get_by_role("columnheader").nth(2)).to_have_text("Unit")
    chart_box, table_box = visible_boxes(ranking_pane, table_pane)
    assert abs(chart_box["y"] - table_box["y"]) < 1 and chart_box["x"] < table_box["x"], (chart_box, table_box)
    expect(rankings.get_by_text("Avoided", exact=True)).to_be_visible()
    expect(rankings.get_by_text("Positive", exact=True)).to_be_visible()
    assert "12 of " in main.locator(".ranking-summary").inner_text()
    [first_supplier] = [row for row in api("activities?database=inventory")["activities"] if row["name"] == "Gravel supplier 01"]
    supplier_id = first_supplier["id"]
    mark = rankings.locator(f'[data-contributor-id="{supplier_id}"]')
    control = main.locator(f'table [data-contributor-id="{supplier_id}"]')
    if mark.count():
        mark.press("Enter")
    else:
        control.press("Enter")
    expect(control).to_have_attribute("aria-pressed", "true")
    if mark.count():
        expect(mark).to_have_attribute("aria-pressed", "true")
    process_csv = list(csv.DictReader(StringIO(download_result("Download table CSV").decode())))
    assert any(row["value"].startswith("-") for row in process_csv)
    assert "Omitted avoided" in main.locator(".ranking-summary").inner_text()
    chart_svg = download_result("Download chart SVG").decode()
    assert "Omitted avoided" in chart_svg and "Alternate emissions" in chart_svg and "High" in chart_svg
    assert {row["Calculation run"] for row in process_csv} == {first}
    assert {row["Scenario"] for row in process_csv} == {"High"}

    main.locator(f'table [data-contributor-id="{quarry["id"]}"]').click()
    main.get_by_role("button", name="Follow in Contribution Tree", exact=True).click()
    expect(main.get_by_role("heading", name="Contribution branches", exact=True)).to_be_visible()
    expect(main.get_by_text("Selected process is outside the displayed traversal.", exact=True)).to_be_visible()
    jobs_before_reveal = {job["id"] for job in api("jobs")["jobs"] if job["kind"] == "traversal"}
    main.get_by_role("button", name="Reveal selected process", exact=True).click()
    expect(main.locator(f'.result-selected-row [data-contributor-id="{quarry["id"]}"]')).to_be_visible()
    assert {job["id"] for job in api("jobs")["jobs"] if job["kind"] == "traversal"} == jobs_before_reveal
    visit("Process contributions")
    control.press("Enter")
    main.get_by_role("button", name="Follow in Contribution Tree", exact=True).click()
    expect(main.get_by_text("Selected process is outside the calculated traversal.", exact=False)).to_be_visible()
    expect(case).to_have_value("7")
    expect(main.locator(".traversal-coverage")).to_be_visible()
    expect(main.get_by_text("Displayed visits", exact=True)).to_be_visible()
    expect(main.get_by_text("Calculated direct impact", exact=True)).to_be_visible()
    expect(main.get_by_role("heading", name="Contribution branches", exact=True)).to_be_visible()
    expect(main.get_by_label("Plot", exact=True)).to_have_value("branches")
    if main.get_by_role("button", name="Reveal selected process", exact=True).count():
        main.get_by_role("button", name="Reveal selected process", exact=True).click()
    tree_options = open_options(main, "Graph options")
    main.get_by_label("Target", exact=True).fill("4")
    tree_options.press("Escape")
    expect(tree_options).to_have_attribute("aria-description", "Tier depth 4 · Engine cutoff 0.1%")
    adjust = main.get_by_role("button", name="Adjust", exact=True)
    adjust.click()
    expect(adjust).to_be_enabled()
    tree_rows = main.locator(f'.traversal-tree-table tr:has([data-contributor-id="{supplier_id}"])')
    tree_columns = main.locator(".traversal-tree-table").get_by_role("columnheader")
    expect(tree_columns.nth(1)).to_have_text("Direct impact")
    expect(tree_columns.nth(2)).to_have_text("Cumulative impact")
    expect(tree_rows.first).to_have_class(re.compile("result-linked-row"))
    assert tree_rows.count() > 1, "The reciprocal fixture must reach several visits to this process"
    exact_visit = tree_rows.last.get_attribute("data-tree-visit")
    tree_rows.last.locator("[data-contributor-id]").press("Enter")
    expect(tree_rows.last).to_have_class(re.compile("result-selected-row"))
    expect(main.locator(".traversal-path")).to_contain_text(f"Visit {exact_visit}")
    expect(main.locator(".traversal-crumbs li").last).to_contain_text("Gravel supplier 01")
    traversal_csv = list(csv.DictReader(StringIO(download_result("Download traversal CSV").decode())))
    [selected_visit] = [row for row in traversal_csv if row["Selected"] == "True"]
    assert selected_visit["Visit"] == exact_visit and selected_visit["Visit path"].endswith(exact_visit)
    delayed = []
    traversal_endpoint = f"{origin}/api/results/traversal"
    page.route(traversal_endpoint, lambda route: delayed.append(route))
    with page.expect_request(traversal_endpoint):
        case.select_option("6")
    expect(case).to_have_value("6")
    case.select_option("7")
    expect(case).to_have_value("7")
    [pending_route] = delayed
    with page.expect_response(traversal_endpoint) as resumed:
        pending_route.continue_()
    finished(resumed.value.json()["id"])
    page.unroute(traversal_endpoint)
    expect(case).to_have_value("7")
    expect(main.locator(f'[data-tree-visit="{exact_visit}"]')).to_have_class(re.compile("result-selected-row"))
    main.get_by_role("button", name="Follow in Sankey", exact=True).click()
    expect(main.get_by_label("Sankey view", exact=True)).to_have_value("all")
    expect(main.get_by_label("Target", exact=True)).to_have_value("3")
    main.get_by_label("Sankey view", exact=True).select_option("focus")
    sankey_options = open_options(main, "Graph options")
    main.get_by_label("Target", exact=True).fill("4")
    main.get_by_label("Engine cutoff (%)", exact=True).fill("0.2")
    sankey_options.press("Escape")
    expect(sankey_options).to_have_attribute("aria-description", "Tier depth 4 · Engine cutoff 0.2%")
    open_options(main, "Graph options")
    main.get_by_label("Engine cutoff (%)", exact=True).fill("0.1")
    sankey_options.press("Escape")
    expect(sankey_options).to_have_attribute("aria-description", "Tier depth 4 · Engine cutoff 0.1%")
    expect(adjust).to_be_enabled()
    with page.expect_request(traversal_endpoint) as adjusted:
        adjust.click()
    request_data = adjusted.value.post_data_json
    assert (request_data["target"], request_data["cutoff"]) == (4, 0.001)
    expect(adjust).to_be_enabled()
    expect(main.get_by_text("Solved direct impact", exact=False)).to_be_visible()
    links = main.get_by_role("heading", name="Focused links", exact=True).locator("../..")
    expect(links.get_by_role("columnheader", name="Physical exchange")).to_be_visible()
    graph_box, links_box = visible_boxes(main.locator(".traversal-graph-panel"), main.locator(".sankey-link-inspector"))
    assert abs(graph_box["y"] - links_box["y"]) < 1 and graph_box["x"] < links_box["x"], (graph_box, links_box)
    directions = links.get_by_role("row").filter(has_text="Transport supplier 02").all_text_contents()
    assert any("Supplier" in row for row in directions) and any("Consumer" in row for row in directions)
    main.get_by_role("button", name="Return to full graph", exact=True).click()
    expect(main.get_by_label("Sankey view", exact=True)).to_have_value("all")
    assert download_result("Download graph PNG").startswith(b"\x89PNG")
    main.get_by_role("button", name="Follow in Contribution Tree", exact=True).click()
    expect(main.locator(f'[data-tree-visit="{exact_visit}"]')).to_have_class(re.compile("result-selected-row"))
    visit("Process contributions")
    expect(control).to_have_attribute("aria-pressed", "true")
    case.select_option("4")
    expect(main.get_by_role("button", name="Clear contributor selection", exact=True)).to_have_count(0)
    case.select_option("7")
    expect(control).to_have_attribute("aria-pressed", "true")
    visit("Elementary flow contributions")
    expect(rankings.get_by_role("button", name=re.compile("Mineral dust")).first).to_be_visible()
    dust = rankings.get_by_role("button", name=re.compile(r"Mineral dust · water"))
    dust.click()
    expect(dust).to_have_attribute("aria-pressed", "true")
    assert len(list(csv.DictReader(StringIO(download_result("Download table CSV").decode())))) >= 2

    balance_job = finished(api("calculation", {**context, "setup": "Near-zero balance"})["id"])
    balance = api(f"results/table?id={balance_job['id']}&case=0&kind=elementary&plot=ranking")
    assert abs(balance_job["result"]["scores"][0]["score"]) < 1e-7
    assert balance["magnitude"] > 3 and math.isclose(balance["ranking"]["coverage"], 1)
    balance_process = api(f"results/table?id={balance_job['id']}&case=0&kind=process&plot=ranking")["ranking"]
    assert balance_process["positiveOmitted"] > 0 > balance_process["avoidedOmitted"]
    assert abs(math.fsum([row["value"] for row in balance_process["rows"]] +
                        [balance_process["positiveOmitted"], balance_process["avoidedOmitted"]])) < 1e-7

    def simulate(identifier, scenario, seed):
        return finished(api("results/monte-carlo", {**context, "id": identifier, "scenario": scenario,
            "iterations": 28, "seed": seed, "biosphere": True})["id"])

    first_high = simulate(first, "High", 17)
    second_high = simulate(first, "High", 31)
    simulate(first, "Low", 29)
    simulate(second, "High", 23)
    visit("Sensitivity Analysis")
    expect(case).to_have_value("7")
    sensitivity_picker = main.get_by_label("Monte Carlo simulation", exact=True)
    expect(sensitivity_picker.locator("option")).to_have_count(2)
    sensitivity_picker.select_option(first_high["id"])
    open_options(main, "Analysis cutoffs")
    main.get_by_label("Biosphere cutoff (%)", exact=True).fill("0.2")
    intervals = main.get_by_role("group", name="Delta sensitivity index with confidence intervals", exact=True)
    sensitivity_endpoint = f"{origin}/api/results/sensitivity"
    delayed = []
    page.route(sensitivity_endpoint, lambda route: delayed.append(route))
    with page.expect_request(sensitivity_endpoint):
        main.get_by_role("button", name="Run sensitivity analysis", exact=True).click()
    case.select_option("3")
    expect(sensitivity_picker.locator("option")).to_have_count(1)
    [pending_report] = delayed
    with page.expect_response(sensitivity_endpoint) as resumed:
        pending_report.continue_()
    report_id = resumed.value.json()["id"]
    report_status = f"{origin}/api/job?id={report_id}"
    pending_status = []

    def hold_first_report_poll(route):
        if pending_status:
            route.continue_()
        else:
            pending_status.append(route)

    with page.expect_request(report_status):
        page.route(report_status, hold_first_report_poll)
        finished(report_id)
    page.unroute(sensitivity_endpoint)
    expect(case).to_have_value("3")
    expect(intervals).to_have_count(0)
    case.select_option("7")
    expect(intervals).to_be_visible(timeout=45000)
    inputs_table = main.get_by_role("region", name="Sensitivity inputs", exact=True)
    expect(inputs_table.get_by_role("columnheader").nth(1)).to_have_text("Delta")
    expect(inputs_table.get_by_role("columnheader").nth(2)).to_have_text("Interval half-width")
    chart_box, table_box = visible_boxes(main.locator(".sensitivity-report-chart"), inputs_table)
    assert abs(chart_box["y"] - table_box["y"]) < 1 and chart_box["x"] < table_box["x"], (chart_box, table_box)
    session_jobs = api("jobs")["jobs"]
    report = next(job for job in session_jobs if job["kind"] == "gsa" and job["state"] == "complete")
    assert report["provenance"] == {"sourceJob": first, "simulation": first_high["id"], "case": 7,
        "referenceIndex": 1, "categoryIndex": 1, "scenario": "High", "technosphereCutoff": .01, "biosphereCutoff": .002}
    input_point = intervals.get_by_role("button").first
    input_point.press("Enter")
    expect(input_point).to_have_attribute("aria-pressed", "true")
    expect(inputs_table.get_by_role("button", name=re.compile(r"Input 1$"))).to_have_attribute("aria-pressed", "true")
    expect(main.locator(".report-provenance")).to_contain_text("Seed 17")
    assert "Estimate and confidence interval" in download_result("Download SVG").decode()
    excel = grouped_action(main, "Export sensitivity results", "Download Excel")
    expect(excel).to_be_visible()
    [held_status] = pending_status
    with page.expect_response(report_status):
        held_status.continue_()
    expect(main.get_by_role("button", name="Run sensitivity analysis", exact=True)).to_be_enabled()
    expect(excel).to_be_visible()
    page.unroute(report_status)
    assert download_result("Download Excel").startswith(b"PK")
    open_options(main, "Analysis cutoffs")
    main.get_by_label("Biosphere cutoff (%)", exact=True).fill("0.3")
    main.get_by_label("Biosphere cutoff (%)", exact=True).press("Tab")
    expect(intervals).to_have_count(0)
    open_options(main, "Analysis cutoffs")
    main.get_by_label("Biosphere cutoff (%)", exact=True).fill("0.2")
    main.get_by_label("Biosphere cutoff (%)", exact=True).press("Tab")
    expect(intervals).to_be_visible()
    sensitivity_picker.select_option(second_high["id"])
    expect(intervals).to_have_count(0)
    case.select_option("3")
    expect(sensitivity_picker.locator("option")).to_have_count(1)
    page.goto(f"{origin}/?{urlencode({'result': report['id'], 'project': live['project']})}")
    expect(case).to_have_value("7")
    expect(intervals).to_be_visible()
    page.reload()
    expect(intervals).to_be_visible()
    intervals.get_by_role("button").first.press("Enter")
    main.get_by_role("button", name="Follow elementary flow", exact=True).click()
    expect(case).to_have_value("7")
    expect(main.locator(".result-inspector")).to_contain_text("Mineral dust")

    for width, height in ((1400, 890), (864, 760)):
        page.set_viewport_size({"width": width, "height": height})
        for theme in ("light", "dark"):
            if page.locator("html").get_attribute("data-theme") != theme:
                project_toolbar_button(page, "Toggle color theme").click()
            expect(page.locator("html")).to_have_attribute("data-theme", theme)
            visit("Elementary flow contributions")
            expect(rankings).to_be_visible()
            chart_box, table_box = visible_boxes(ranking_pane, table_pane)
            assert chart_box["y"] < table_box["y"], (width, theme, chart_box, table_box)
            visit("Process contributions")
            expect(rankings).to_be_visible()
            visit("Contribution Tree")
            expect(main.get_by_role("heading", name="Contribution branches", exact=True)).to_be_visible()
            visit("Sankey")
            expect(main.get_by_role("heading", name="Focused links", exact=True)).to_be_visible()
            visit("Sensitivity Analysis")
            expect(intervals).to_be_visible()
            chart_box, table_box = visible_boxes(main.locator(".sensitivity-report-chart"), inputs_table)
            assert chart_box["y"] < table_box["y"], (width, theme, chart_box, table_box)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    legacy = api(f"job?id={report['id']}")
    legacy["result"].pop("provenance")
    legacy["result"].pop("sources")
    columns = legacy["result"]["headers"]
    for row, (delta, half_width) in zip(legacy["result"]["rows"], ((.02, .08), (.03, .1))):
        row[columns.index("delta")] = delta
        row[columns.index("delta_conf")] = half_width
    legacy_job = f"{origin}/api/job?id={report['id']}"
    page.route(legacy_job, lambda route: route.fulfill(json=legacy))
    page.goto(f"{origin}/?{urlencode({'result': report['id'], 'project': live['project']})}")
    negative_interval = intervals.get_by_role("button", name=re.compile(r"Interval [−-]0\.06 to 0\.1"))
    negative_interval.press("Enter")
    expect(main.locator(".result-inspector")).to_contain_text("interval -0.06 to 0.1")
    expect(main.get_by_role("button", name=re.compile("^Follow "))).to_have_count(0)
    page.unroute(legacy_job)

    page.locator("#project").select_option("Alpine materials")
    expect(page).to_have_title("Alpine materials · Activity Hub")
    page.goto(address)
    expect(main.get_by_role("heading", name="Project required", exact=True)).to_be_visible()
    page.locator("#project").select_option("Results cases")
    expect(case).to_have_value("7")
    page.goto(address.replace("case=7", "case=999"))
    expect(page.locator("#message")).to_contain_text("Result case is unavailable")
    expect(case).to_have_value("7")
    assert not errors, errors
    print("Exact case restoration, comparison handoffs, linked rankings/tree/Sankey, reciprocal links, "
          "near-zero ranking, simulation matching, sensitivity intervals and representative exports passed.", flush=True)


def run(binary, seconds, *, suppliers=0, compact_layout=False, browser_name="chromium", visual_case=None,
        results_cases=False, windows_shortcut=False):
    fixture = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "web_preview_project.py"
    with tempfile.TemporaryDirectory(prefix="activity-hub installer ") as temporary:
        root = Path(temporary)
        data = root / "Brightway data"
        data.mkdir()
        runtime = root / "runtime"
        env = {**os.environ, "BRIGHTWAY2_DIR": str(data), "ACTIVITY_HUB_RUNTIME_DIR": str(runtime),
               "MPLCONFIGDIR": str(root / "matplotlib")}
        if os.name == "posix":
            env["XDG_DATA_HOME"] = str(root / "appdata")
        fixture_options = ["--results-cases"] if results_cases else []
        subprocess.run([sys.executable, str(fixture), "--suppliers", str(suppliers), *fixture_options], cwd=root, env=env, check=True, timeout=seconds)
        if windows_shortcut:
            check_windows_shortcut(binary, root, env, seconds)
        args = [str(binary), "--no-browser", "--project", "Alpine materials", "--data-directory", str(data)]
        log = root / "launcher.log"
        with log.open("w", encoding="utf-8") as output:
            service = subprocess.Popen(args, cwd=root, env=env, stdout=output, stderr=subprocess.STDOUT,
                                       start_new_session=os.name == "posix")
        session = None
        try:
            descriptor, session = wait_for_service(service, runtime, seconds)
            subprocess.run(args, cwd=root, env=env, capture_output=True, check=True, timeout=seconds)
            assert service.poll() is None and json.loads(descriptor.read_text(encoding="utf-8")) == session
            origin = f"http://127.0.0.1:{session['port']}"
            if expected_version := env.get("AB_VERSION"):
                about = Request(f"{origin}/api/about", headers={"Authorization": f"Bearer {session['token']}"})
                with build_opener(ProxyHandler({})).open(about, timeout=seconds) as response:
                    installed_version = json.load(response)["version"]
                assert installed_version == expected_version, (installed_version, expected_version)
            with sync_playwright() as playwright:
                browser = getattr(playwright, browser_name).launch()
                browser_label = {"chromium": "Chromium", "firefox": "Firefox", "webkit": "WebKit"}[browser_name]
                print(f"{browser_label} {browser.version} opened the launcher {binary.name}.", flush=True)
                permissions = ["clipboard-read", "clipboard-write"] if browser_name == "chromium" else []
                context = browser.new_context(permissions=permissions)
                context.route("**/*", lambda route: route.continue_()
                              if route.request.url.startswith((origin + "/", "blob:" + origin + "/", "data:"))
                              else route.abort())
                page = context.new_page()
                page.set_default_timeout(seconds * 1000)
                expect.set_options(timeout=seconds * 1000)
                check = visual_case or (check_compact_layout if compact_layout else check_browser)
                check(page, origin, session["token"], root)
                browser.close()
            assert request_quit(session, seconds)
            assert service.wait(timeout=seconds) == 0 and not descriptor.exists()
            print("Installer web smoke passed and the service exited cleanly.", flush=True)
        except Exception:
            lines = log.read_text(encoding="utf-8", errors="replace").splitlines()[-40:]
            print(LOOPBACK_TOKEN.sub(r"\1[redacted]", "\n".join(lines)), file=sys.stderr)
            raise
        finally:
            if service.poll() is None:
                stop_failed_service(service, session)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path, help="installed launcher or AppImage")
    parser.add_argument("--timeout", type=int, default=90, help="timeout per operation in seconds")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--compact-layout", action="store_true", help="verify the compact layout with 72 suppliers")
    modes.add_argument("--visual-refresh", action="store_true", help="run the dense Project walkthrough at both sizes and themes")
    modes.add_argument("--results-redesign", action="store_true", help="verify shared cases and linked Results views")
    modes.add_argument("--edges-geography", action="store_true", help="verify the offline edges assessment explorer")
    parser.add_argument("--browser", choices=("chromium", "firefox", "webkit"), default="chromium",
                        help="browser engine for the compact and visual layout checks")
    parser.add_argument("--evidence", type=Path, help="save visual refresh screenshots to this directory")
    parser.add_argument("--windows-shortcut", action="store_true", help="first launch the installed Windows desktop shortcut")
    options = parser.parse_args()
    if options.visual_refresh:
        for name in ("AB_TEST_PATHWAYS_PACKAGE", "AB_TEST_TRAILS_PACKAGE"):
            if not Path(os.environ.get(name, "")).is_file():
                parser.error(f"--visual-refresh requires a fixture archive at {name}")
    elif options.evidence or (options.browser != "chromium" and not
                              (options.compact_layout or options.results_redesign or options.edges_geography)):
        parser.error("--evidence requires --visual-refresh. Other browser engines require a layout check.")
    try:
        binary = options.binary.resolve(strict=True)
        if options.visual_refresh:
            evidence = options.evidence / options.browser if options.evidence else None
            if evidence:
                evidence.mkdir(parents=True, exist_ok=True)
            for width, height in ((1440, 900), (864, 760)):
                for theme in ("light", "dark"):
                    check = partial(check_visual_refresh, width=width, height=height, theme=theme, evidence=evidence)
                    run(binary, options.timeout, suppliers=72, browser_name=options.browser, visual_case=check)
        elif options.results_redesign:
            run(binary, options.timeout, suppliers=18, browser_name=options.browser,
                visual_case=check_results_redesign, results_cases=True)
        elif options.edges_geography:
            run(binary, options.timeout, browser_name=options.browser, visual_case=check_edges_geography)
        else:
            run(binary, options.timeout, suppliers=72 if options.compact_layout else 0,
                compact_layout=options.compact_layout, browser_name=options.browser, windows_shortcut=options.windows_shortcut)
    except Exception as error:
        message = LOOPBACK_TOKEN.sub(r"\1[redacted]", str(error))
        location = traceback.extract_tb(error.__traceback__)[-1]
        detail = f" ({message})" if message else ""
        raise SystemExit(f"Installer web smoke failed at {Path(location.filename).name}:{location.lineno} "
                         f"with {type(error).__name__}{detail}") from None
