from importlib.util import find_spec
import json
import os
from pathlib import Path
from shutil import copy2

import bw2data as bd
import pytest
from qtpy import QtCore, QtWidgets

from activity_browser import app
from conftest import _wait_for_loader


def _workspace(window, title):
    sidebar = window.findChild(QtWidgets.QToolBar, "workspace-sidebar")
    next(action for action in sidebar.actions() if action.text() == title).trigger()
    return window.centralWidget().currentWidget()


def _button(page, name):
    return page.findChild(QtWidgets.QPushButton, name)


def _runtime(window, page, tool, qtbot):
    assert page.findChild(QtWidgets.QLineEdit, f"{tool}-python") is None
    assert _button(page, f"{tool}-check-runtime") is None
    qtbot.waitUntil(lambda: not window._jobs.active((tool, "probe")), timeout=30000)
    status = page.findChild(QtWidgets.QLabel, f"{tool}-runtime")
    assert "is unavailable" not in status.text(), status.text()


@pytest.mark.skipif(
    find_spec("edges") is None,
    reason="edges is unavailable in this installation",
)
def test_calculation_setup_reference_flow_runs_regionalized_assessment(
    main_window, basic_database, qtbot, qapp, tmp_path, monkeypatch
):
    from activity_browser.app.pages.calculation_setup.functional_unit_section import (
        FunctionalUnitView,
    )

    monkeypatch.setitem(app.settings.global_config, "workspace_runtimes", {
        "edges": str(tmp_path / "retired-python"),
    })
    biosphere = ("demo water", "water")
    other = ("demo water", "other")
    product = ("demo supply", "electricity")
    bd.Database(biosphere[0]).write({
        key: {"name": name, "categories": ("water",), "unit": "cubic meter", "type": "emission"}
        for key, name in ((biosphere, "Demo water"), (other, "Other resource"))
    }, signal=True)
    bd.Database(product[0]).write({
        product: {
            "name": "Demo electricity supply",
            "reference product": "electricity",
            "location": "CH",
            "unit": "kilowatt hour",
            "type": "processwithreferenceproduct",
            "exchanges": [
                {"input": product, "amount": 1, "type": "production"},
                {"input": biosphere, "amount": 0.004, "type": "biosphere"},
                {"input": other, "amount": 0.001, "type": "biosphere"},
            ],
        }
    }, signal=True)
    bd.calculation_setups["Water use"] = {"inv": [{product: 2}], "ia": []}
    bd.calculation_setups.flush()
    method = tmp_path / "regionalized.json"
    method.write_text(json.dumps({
        "name": "Regionalized water",
        "unit": "cubic meter equivalent",
        "strategies": ["map_exchanges"],
        "exchanges": [{
            "supplier": {"name": "Demo water", "operator": "equals", "matrix": "biosphere"},
            "consumer": {"location": "CH", "matrix": "technosphere"},
            "value": 8,
        }],
    }))
    _wait_for_loader(qapp, app.metadata.loader)

    app.actions.CSOpen.run("Water use")
    setup = main_window.central_widget.currentWidget()
    view = setup.findChild(FunctionalUnitView)
    choices = QtCore.QItemSelectionModel.SelectionFlag
    view.selectionModel().select(view.model().index(0, 0), choices.ClearAndSelect | choices.Rows)
    context = view.ContextMenu(parent=view)
    next(action for action in context.actions() if action.text() == "Open in edges").trigger()
    page = main_window.centralWidget().currentWidget()
    assert "electricity" in page.findChild(QtWidgets.QListWidget, "edges-reference-flows").item(0).text()
    assert "Water use" in page.findChild(QtWidgets.QLabel, "edges-live-source").text()

    _runtime(main_window, page, "edges", qtbot)
    page.findChild(QtWidgets.QComboBox, "edges-method").setEditText(str(method))
    run = page.findChild(QtWidgets.QPushButton, "edges-run")
    assert run.isEnabled()
    run.click()
    result = page.findChild(QtWidgets.QLabel, "edges-score")
    progress = page.findChild(QtWidgets.QLabel, "edges-job-status")
    qtbot.waitUntil(lambda: progress.text() != "Calculating…", timeout=30000)
    assert "cubic meter equivalent" in result.text(), progress.text()
    assert float(result.text().split()[0]) == pytest.approx(0.064)
    assert page.findChild(QtWidgets.QLabel, "edges-coverage").text() == "1 matched · 1 unmatched"
    main_window.show_browser()
    assert main_window.central_widget.currentWidget() is setup

    project = bd.projects.current
    project_dir = Path(bd.projects.dir)
    run.click()
    bd.projects.set_current(project + "-other")
    try:
        dock = main_window.findChild(QtWidgets.QDockWidget, "project-outputs")
        entries = dock.findChild(QtWidgets.QListWidget, "project-outputs-list")
        assert not entries.findItems("Water use · edges", QtCore.Qt.MatchFlag.MatchExactly)
        bd.Database("unrelated while edges runs").write({})
        qtbot.waitUntil(lambda: not main_window._jobs.active(("edges", project_dir)), timeout=30000)
        assert not entries.findItems("Water use · edges", QtCore.Qt.MatchFlag.MatchExactly)
    finally:
        bd.projects.set_current(project)
    qtbot.waitUntil(lambda: not main_window._jobs.active(("edges", Path(bd.projects.dir))), timeout=30000)
    assert len(entries.findItems("Water use · edges", QtCore.Qt.MatchFlag.MatchExactly)) == 2
    entries.setCurrentItem(entries.findItems("Water use · edges", QtCore.Qt.MatchFlag.MatchExactly)[0])
    entries.itemActivated.emit(entries.currentItem())
    assert main_window.centralWidget().currentWidget() is page
    assert "0.064" in result.text()

    method_box = page.findChild(QtWidgets.QComboBox, "edges-method")
    method_box.setEditText(str(method))
    run.click()
    prompts = []

    def keep_running(_parent, title, *_args):
        prompts.append(title)
        return QtWidgets.QMessageBox.StandardButton.No

    monkeypatch.setattr(QtWidgets.QMessageBox, "question", keep_running)
    assert not main_window.close()
    assert prompts and main_window._jobs.active(("edges", project_dir))
    cancel = next(button for button in page.findChildren(QtWidgets.QPushButton)
                  if button.text() == "Cancel calculation")
    cancel.click()
    qtbot.waitUntil(lambda: progress.text() == "Calculation canceled.", timeout=30000)
    assert len(entries.findItems("Water use · edges", QtCore.Qt.MatchFlag.MatchExactly)) == 2


@pytest.mark.skipif(
    find_spec("edges") is None,
    reason="edges is unavailable in this installation",
)
def test_edges_preserves_functional_composite_rows_and_allows_refresh(
    main_window, basic_database, qtbot, tmp_path
):
    product_1, product_2 = ("basic", "product_1"), ("basic", "product_2")
    name = "Functional electricity"
    setup = {"inv": [{product_1: 2, product_2: 3}, {product_1: 1}, {product_2: 5}],
             "inv_active": [True, True, False], "ia": [("basic_method",)]}
    bd.calculation_setups[name] = setup
    bd.calculation_setups.flush()
    method = tmp_path / "factors.json"
    definition = {
        "name": "Fixture regionalized impact",
        "unit": "impact",
        "strategies": ["map_exchanges"],
        "exchanges": [{
            "supplier": {"name": "elementary", "operator": "equals", "matrix": "biosphere"},
            "consumer": {"location": "first", "matrix": "technosphere"},
            "value": 2,
        }],
    }
    method.write_text(json.dumps(definition))
    app.actions.CSOpen.run(name)
    opener = next(button for button in main_window.central_widget.currentWidget().findChildren(QtWidgets.QPushButton)
                  if button.text() == "Open in edges")
    opener.click()
    page = main_window.centralWidget().currentWidget()
    listing = page.findChild(QtWidgets.QListWidget, "edges-reference-flows")
    assert listing.count() == 2
    assert "2 ·" in listing.item(0).text() and "3 ·" in listing.item(0).text()
    assert "product - 1" in listing.item(0).text() and "product - 2" in listing.item(0).text()
    bd.calculation_setups[name] = {**setup, "inv": [{product_1: 4, product_2: 3}, *setup["inv"][1:]]}
    bd.calculation_setups.flush()
    assert "2 ·" in listing.item(0).text()

    _runtime(main_window, page, "edges", qtbot)
    page.findChild(QtWidgets.QComboBox, "edges-method").setEditText(str(method))
    status = page.findChild(QtWidgets.QLabel, "edges-job-status")
    _button(page, "edges-run").click()
    qtbot.waitUntil(lambda: status.text() != "Calculating…", timeout=30000)
    assert status.text() == "Calculation complete.", status.text()
    results = page.findChild(QtWidgets.QComboBox, "edges-result-demands")
    assert results.count() == 2
    score = page.findChild(QtWidgets.QLabel, "edges-score")
    original_composite_score = float(score.text().split()[0])
    results.setCurrentIndex(1)
    unit_score = float(score.text().split()[0])
    assert original_composite_score > 2 * unit_score > 0

    refresh = next(button for button in page.findChildren(QtWidgets.QPushButton)
                   if button.text() == "Refresh from calculation setup")
    refresh.click()
    assert "4 ·" in listing.item(0).text()
    _button(page, "edges-run").click()
    qtbot.waitUntil(lambda: status.text() != "Calculating…", timeout=30000)
    assert status.text() == "Calculation complete.", status.text()
    assert float(score.text().split()[0]) == pytest.approx(original_composite_score + 2 * unit_score)

    definition["exchanges"][0]["supplier"]["name"] = "missing flow"
    method.write_text(json.dumps(definition))
    _button(page, "edges-run").click()
    qtbot.waitUntil(lambda: status.text() != "Calculating…", timeout=30000)
    assert page.findChild(QtWidgets.QLabel, "edges-coverage").text() == "No characterization factors applied"

    bd.calculation_setups[name] = {
        **setup, "inv": [{("basic", "missing product"): 1}, {product_1: 1}],
        "inv_active": [True, True],
    }
    bd.calculation_setups.flush()
    refresh.click()
    _button(page, "edges-run").click()
    assert "Row 1 has an unresolved reference flow" in status.text()
    listing.item(0).setCheckState(QtCore.Qt.CheckState.Unchecked)
    _button(page, "edges-run").click()
    qtbot.waitUntil(lambda: status.text() != "Calculating…", timeout=30000)
    assert status.text() == "Calculation complete."


def test_project_outputs_relinks_the_original_and_preserves_separate_files(
    qtbot, monkeypatch, tmp_path
):
    from activity_browser.app.workspace_previews import ProjectOutputsDock
    from activity_browser.bwutils.workspace_outputs import record_output

    project = tmp_path / "project"
    project.mkdir()
    source = tmp_path / "original.json"
    source.write_text('{"results": []}')
    alternate = tmp_path / "different.json"
    alternate.write_text('{"results": [{"label": "different"}]}')
    record_output(
        project, project_name="Fixture project", title="Original regionalized calculation",
        workspace="edges", kind="Result", version="1.5.2", provenance={"Method": "Demo"},
        artifact=source,
    )
    moved = source.rename(tmp_path / "moved.json")
    opened = []
    dock = ProjectOutputsDock(None, lambda *_: None, project, opened.append)
    qtbot.addWidget(dock)
    dock.show()
    relink = next(button for button in dock.findChildren(QtWidgets.QPushButton)
                  if button.text() == "Relink original file")
    register = next(button for button in dock.findChildren(QtWidgets.QPushButton)
                    if button.text() == "Register as a separate output")
    entries = dock.findChild(QtWidgets.QListWidget, "project-outputs-list")
    assert "Missing file" in entries.currentItem().text()
    warnings = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", lambda _parent, _title, text: warnings.append(text))
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", lambda *args: (str(alternate), ""))
    relink.click()
    assert warnings and not opened and "Missing file" in entries.currentItem().text()
    register.click()
    assert entries.currentItem().text() == "different"
    entries.setCurrentItem(entries.findItems("Original regionalized calculation · Missing file",
                                             QtCore.Qt.MatchFlag.MatchExactly)[0])
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", lambda *args: (str(moved), ""))
    relink.click()
    assert [Path(output.artifact) for output in opened] == [moved]
    assert opened[0].provenance == {"Method": "Demo"}


@pytest.mark.parametrize("tool,package_var,expected", [
    ("TRAILS", "AB_TEST_TRAILS_PACKAGE", ("Time-resolved impacts", "Time-resolved inventory")),
    ("Pathways", "AB_TEST_PATHWAYS_PACKAGE", ("Scenario results",)),
])
def test_desktop_assessment_from_an_external_package(
    main_window, basic_database, qtbot, qapp, monkeypatch, tmp_path, tool, package_var, expected
):
    slug = tool.lower()
    package = os.environ.get(package_var)
    if find_spec(slug) is None or not package:
        pytest.skip(f"Install {tool} and set {package_var} to a test inventory package")
    if tool == "TRAILS":
        from activity_browser.app.pages.calculation_setup.functional_unit_section import FunctionalUnitView

        key = ("temporal foreground", "transport")
        label = "transport, passenger car, BEV"
        bd.Database(key[0]).write({
            key: {"name": label, "reference product": label, "location": "GLO", "unit": "vkm",
                  "exchanges": [{"type": "production", "input": key, "amount": 1}]},
        }, signal=True)
        bd.calculation_setups["Temporal transfer"] = {
            "inv": [{key: 1.25, ("basic", "product_1"): 7}], "ia": [],
        }
        bd.calculation_setups.flush()
        _wait_for_loader(qapp, app.metadata.loader)
        app.actions.CSOpen.run("Temporal transfer")
        view = main_window.central_widget.currentWidget().findChild(FunctionalUnitView)
        selection = QtCore.QItemSelectionModel.SelectionFlag
        view.selectionModel().select(view.model().index(0, 0), selection.ClearAndSelect | selection.Rows)
        menu = view.ContextMenu(parent=view)
        next(action for action in menu.actions() if action.text() == "Open in TRAILS").trigger()
        page = main_window.centralWidget().currentWidget()
        assert page.findChild(QtWidgets.QLineEdit, "trails-amount").text() == "1.25"
        monkeypatch.setattr(QtWidgets.QMessageBox, "question",
                            lambda *args: QtWidgets.QMessageBox.StandardButton.Yes)
    else:
        page = _workspace(main_window, tool)
    _runtime(main_window, page, slug, qtbot)
    page.findChild(QtWidgets.QLineEdit, f"{slug}-package").setText(package)
    status = page.findChild(QtWidgets.QLabel, f"{slug}-job-status")
    _button(page, f"{slug}-inspect-package").click()
    qtbot.waitUntil(lambda: status.text() != "Working…", timeout=35000)
    assert status.text().startswith("Package reviewed"), status.text()
    methods = page.findChild(QtWidgets.QListWidget, f"{slug}-methods")
    method = next(methods.item(j) for j in range(methods.count()) if "climate change" in methods.item(j).text().lower())
    method.setCheckState(QtCore.Qt.CheckState.Checked)
    if slug == "trails":
        page.findChild(QtWidgets.QComboBox, "trails-year").setCurrentText("2050")
        provider = page.findChild(QtWidgets.QComboBox, "trails-provider")
        assert "transport, passenger car, BEV" in provider.currentText()
    else:
        for key in ("models", "pathways", "years", "regions", "variables"):
            listing = page.findChild(QtWidgets.QListWidget, f"pathways-{key}")
            for index in (range(listing.count()) if key == "pathways" else [0]):
                listing.item(index).setCheckState(QtCore.Qt.CheckState.Checked)
    _button(page, f"{slug}-run-assessment").click()
    qtbot.waitUntil(lambda: status.text() != "Working…", timeout=90000)
    assert status.text() == "Calculation complete.", status.text()
    results = next(tabs for tabs in page.findChildren(QtWidgets.QTabWidget) if tabs.isVisible())
    assert tuple(results.tabText(j) for j in range(results.count())) == expected
    assert results.widget(0).model().rowCount() > 0
    if slug == "pathways":
        model = results.widget(0).model()
        scenario = next(index for index, title in enumerate(model.columns) if title == "scenario")
        assert {model.index(row, scenario).data() for row in range(model.rowCount())} == {"Scenario A", "Scenario B"}
        output = tmp_path / "scenario.parquet"
        monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *args: (str(output), ""))
        _button(page, "pathways-export-results-as-parquet").click()
        assert output.read_bytes().startswith(b"PAR1")
        trails = _workspace(main_window, "TRAILS")
        trails.findChild(QtWidgets.QLineEdit, "trails-package").setText(package)
        _button(trails, "trails-inspect-package").click()
        status = trails.findChild(QtWidgets.QLabel, "trails-job-status")
        assert status.text() == "This package opens in Pathways."
        assert not _button(trails, "trails-run-assessment").isEnabled()


@pytest.mark.skipif(find_spec("ab_clic") is None, reason="ab-plugin-clic is unavailable in this installation")
def test_clic_review_resumes_a_pending_export_and_publishes_a_receipt(
    main_window, basic_database, qtbot, monkeypatch, tmp_path
):
    shim = tmp_path / "shim"
    shim.mkdir()
    copy2(Path(__file__).parent / "fixtures" / "clic_workspace_http.py", shim / "sitecustomize.py")
    resume = tmp_path / "server-ready"
    monkeypatch.setenv("AB_TEST_CLIC_SERVER_READY", str(resume))
    monkeypatch.setenv("PYTHONPATH", str(shim), prepend=os.pathsep)
    biosphere, background = "clic-biosphere", "ecoinvent-3.12-cutoff"
    bd.Database(biosphere).write({
        (biosphere, "flow"): {"name": "Carbon dioxide", "categories": ("air",), "unit": "kilogram", "type": "emission"},
    }, signal=True)
    bd.Database(background).write({
        (background, "supplier"): {
            "name": "Test supply", "reference product": "input", "location": "CH", "unit": "kilogram",
            "exchanges": [
                {"input": (background, "supplier"), "amount": 1, "type": "production"},
                {"input": (biosphere, "flow"), "amount": 3, "type": "biosphere"},
            ],
        },
    }, signal=True)
    page = _workspace(main_window, "CLIC")
    _runtime(main_window, page, "clic", qtbot)
    status = page.findChild(QtWidgets.QLabel, "clic-job-status")
    _button(page, "clic-search-catalogue").click()
    qtbot.waitUntil(lambda: status.text() != "Working…", timeout=35000)
    assert status.text() == "Catalogue updated.", status.text()
    catalog = page.findChild(QtWidgets.QListWidget, "clic-live-catalogue")
    catalog.item(0).setCheckState(QtCore.Qt.CheckState.Checked)
    _button(page, "clic-add-checked-versions").click()
    page.findChild(QtWidgets.QComboBox, "clic-technosphere").setCurrentText(background)
    page.findChild(QtWidgets.QComboBox, "clic-biosphere").setCurrentText(biosphere)
    page.findChild(QtWidgets.QLineEdit, "clic-token").setText("synthetic-token")
    _button(page, "clic-prepare-export").click()
    qtbot.waitUntil(lambda: "queued" in status.text().lower(), timeout=35000)
    cancel = next(b for b in page.findChildren(QtWidgets.QPushButton) if b.text() == "Cancel job")
    cancel.click()
    qtbot.waitUntil(lambda: status.text() == "Job canceled.", timeout=10000)

    current = bd.projects.current
    pending = page.findChild(QtWidgets.QComboBox, "clic-pending-exports")
    bd.projects.set_current(current + "-elsewhere")
    try:
        assert pending.count() == 0
    finally:
        bd.projects.set_current(current)
    assert pending.count() == 1
    resume.touch()
    _button(page, "clic-resume-export").click()
    publish = _button(page, "clic-publish-reviewed-inventory")
    qtbot.waitUntil(lambda: publish.isEnabled() or not main_window._jobs.active(("clic", Path(bd.projects.dir))), timeout=35000)
    assert publish.isEnabled(), status.text()
    monkeypatch.setattr(QtWidgets.QInputDialog, "getText", lambda *args, **kwargs: (background, True))
    publish.click()
    assert "already exists" in status.text() and publish.isEnabled()
    new_database = "Synthetic CLIC foreground"
    monkeypatch.setattr(QtWidgets.QInputDialog, "getText", lambda *args, **kwargs: (new_database, True))
    publish.click()
    assert new_database in bd.databases
    assert bd.databases[new_database]["clic_import"]["root_version_ids"] == [42]
    assert _button(page, "clic-open-existing-import").isEnabled()
    _button(page, "clic-open-existing-import").click()
    assert main_window.centralWidget().currentWidget() is main_window.central_widget
