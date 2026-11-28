from importlib import metadata
from pathlib import Path
from threading import Event
import tomllib
from unittest.mock import patch

import bw2data as bd
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from qtpy import QtCore, QtGui, QtWidgets

from activity_browser.app import application
from activity_browser.app.workspace_resources import WORKSPACE_RESOURCES, WorkspaceResourcesBar
from activity_browser.bwutils.updates import WorkspaceRelease
from activity_browser.ui.icons import qicons


def test_workspace_libraries_are_declared_in_project_metadata():
    manifest = Path(__file__).resolve().parents[1] / "pyproject.toml"
    with manifest.open("rb") as stream:
        project = tomllib.load(stream)["project"]
    declared = {
        canonicalize_name(Requirement(dependency).name)
        for dependency in project["dependencies"]
    }
    declared.add(canonicalize_name(project["name"]))
    workspace_libraries = {
        canonicalize_name(resource.distribution)
        for resource in WORKSPACE_RESOURCES.values()
        if resource.distribution is not None
    }
    assert workspace_libraries - declared == set()


def test_hub_opens_in_resizable_window(main_window):
    window = main_window
    previous_geometry = window.geometry()
    try:
        window.show_startup_window()
        application.processEvents()
        assert window.isVisible()
        assert not window.isFullScreen()
        assert not window.isMaximized()
        assert window.centralWidget().currentWidget().objectName() == "workspace-hub"
        if window.screen() is not None:
            available = window.screen().availableGeometry()
            assert window.width() <= available.width()
            assert window.height() <= available.height()
    finally:
        window.show_browser()
        window.setGeometry(previous_geometry)


def test_hub_frames_follow_palette_changes(main_window):
    window = main_window
    original = application.palette()
    palette = QtGui.QPalette(original)
    base = QtGui.QColor("#365069")
    palette.setColor(QtGui.QPalette.ColorRole.Base, base)
    try:
        window.show_hub()
        hero = window.findChild(QtWidgets.QFrame, "hub-welcome-hero")
        hero.grab()
        application.setPalette(palette)
        application.theme_changed.emit()
        application.processEvents()
        image = hero.grab().toImage()
        assert image.pixelColor(8, image.height() // 2) == base
    finally:
        application.setPalette(original)
        application.theme_changed.emit()
        window.show_browser()


def test_preview_navigation_preserves_project_context_and_workspace_state(main_window, qtbot):
    window = main_window
    sidebar = window.findChild(QtWidgets.QToolBar, "workspace-sidebar")
    entries = [(action, sidebar.widgetForAction(action)) for action in sidebar.actions()]
    assert [widget.text() for _, widget in entries] == [
        "Hub",
        "Life-cycle modelling", "Activity Browser",
        "Scenario modelling", "Premise", "SHRECC", "Regioinvent",
        "Impact assessment", "edges", "Pathways", "TRAILS",
        "Datasets", "BrightPath", "CLIC",
    ]
    hidden_entries = [widget.text() for _, widget in entries if not widget.isVisible()]
    assert not hidden_entries, (window.height(), sidebar.height(), hidden_entries)
    actions = {action.text(): action for action, _ in entries if action.isCheckable()}
    for name, icon in {
        "Hub": qicons.hub,
        "Activity Browser": qicons.ab,
        "edges": qicons.edges,
        "Premise": qicons.premise,
        "TRAILS": qicons.trails,
        "CLIC": qicons.clic,
        "Pathways": qicons.pathways,
        "SHRECC": qicons.shrecc,
        "Regioinvent": qicons.regioinvent,
        "BrightPath": qicons.brightpath,
    }.items():
        assert actions[name].icon().cacheKey() == icon.cacheKey()
        assert not icon.pixmap(sidebar.iconSize()).isNull()
    project_bar = window.findChild(QtWidgets.QToolBar, "project-context")
    project = project_bar.findChild(QtWidgets.QLabel, "hub-project")
    reference = project_bar.findChild(QtWidgets.QLabel, "hub-reference-flow")
    outputs = window.findChild(QtWidgets.QDockWidget, "project-outputs")
    browser = window.central_widget

    def open_workspace(name):
        qtbot.mouseClick(sidebar.widgetForAction(actions[name]), QtCore.Qt.MouseButton.LeftButton)
        application.processEvents()
        assert actions[name].isChecked()
        return window.centralWidget().currentWidget()

    def push_button(parent, text):
        return next(button for button in parent.findChildren(QtWidgets.QPushButton) if button.text() == text)

    try:
        window.show_hub()
        welcome = window.centralWidget().currentWidget()
        assert welcome.objectName() == "workspace-hub"
        assert actions["Hub"].isChecked()
        assert project.isVisible()
        assert not reference.isVisible()
        active_project = welcome.findChild(QtWidgets.QLabel, "hub-welcome-project-name")
        assert active_project.text() == bd.projects.current
        project_buttons = {
            button.text(): button for button in welcome.findChildren(QtWidgets.QToolButton)
        }
        assert project_buttons["Switch project"].menu() is window.menu_bar.project_menu.open_menu
        assert project_buttons["Calculation setups"].menu() is window.menu_bar.calculate_menu
        qtbot.mouseClick(push_button(welcome, "Open Activity Browser"), QtCore.Qt.MouseButton.LeftButton)
        assert window.centralWidget().currentWidget() is browser
        assert open_workspace("Hub") is welcome
        for name, command in (
            ("BrightPath", "Convert inventory"),
            ("Regioinvent", "Build regionalized inventory"),
        ):
            page = open_workspace(name)
            assert page.objectName() == f"workspace-{name.lower()}"
            assert page.findChild(QtWidgets.QLabel, "preview-status").text() == "Sample data"
            assert not push_button(page, command).isEnabled()
            assert project.isVisible()
            assert project.text() == f"Project: {bd.projects.current}"
        assert open_workspace("Hub") is welcome
        directory = welcome.findChild(QtWidgets.QWidget, "hub-workspace-directory")
        for name in WORKSPACE_RESOURCES:
            button = push_button(directory, name)
            assert button.icon().cacheKey() == actions[name].icon().cacheKey()
            welcome.ensureWidgetVisible(button)
            qtbot.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
            assert actions[name].isChecked()
            assert open_workspace("Hub") is welcome
        welcome.verticalScrollBar().setValue(0)
        qtbot.mouseClick(
            push_button(welcome, "Open sample setup"),
            QtCore.Qt.MouseButton.LeftButton,
        )
        sample = browser.currentWidget()
        assert sample.title == "Sample calculation setup"
        qtbot.mouseClick(push_button(sample, "Set as hub reference flow"), QtCore.Qt.MouseButton.LeftButton)
        qtbot.mouseClick(push_button(sample, "Open in edges"), QtCore.Qt.MouseButton.LeftButton)
        assert actions["edges"].isChecked()
        edges = window.centralWidget().currentWidget()
        exchanges = edges.findChild(QtWidgets.QTableWidget, "edges-exchanges")
        match_filter = edges.findChild(QtWidgets.QComboBox, "edges-match-filter")
        match_filter.setCurrentText("Geographic fallback")
        assert exchanges.currentRow() == 1
        assert exchanges.isRowHidden(0) and not exchanges.isRowHidden(1)
        assert not push_button(edges, "Run regionalized LCIA").isEnabled()

        premise = open_workspace("Premise")
        push_button(premise, "View sample").click()
        handoff = push_button(premise, "Open in TRAILS")
        years = {choice.text(): choice for choice in premise.findChildren(QtWidgets.QCheckBox)}
        for year in years.values():
            year.setChecked(False)
        assert not handoff.isEnabled()
        years["2040"].setChecked(True)
        years["2050"].setChecked(True)
        qtbot.mouseClick(handoff, QtCore.Qt.MouseButton.LeftButton)
        assert actions["TRAILS"].isChecked()
        trails = window.centralWidget().currentWidget()
        assert "Premise" in trails.findChild(QtWidgets.QLabel, "trails-input-package").text()
        assert trails.findChild(QtWidgets.QLabel, "trails-input-years").text() == "2040, 2050"
        start_year = trails.findChild(QtWidgets.QComboBox, "trails-start-year")
        assert [start_year.itemText(i) for i in range(start_year.count())] == ["2040", "2050"]
        assert trails.findChild(QtWidgets.QWidget, "trails-impact-chart").isVisible()

        clic = open_workspace("CLIC")
        push_button(clic, "View sample").click()
        clic_sample = clic.findChild(QtWidgets.QScrollArea, "workspace-clic-sample")
        query = clic_sample.findChild(QtWidgets.QLineEdit, "clic-query")
        query.setText("wind")
        catalog = clic.findChild(QtWidgets.QListWidget, "clic-catalog")
        assert catalog.currentItem().text() == "Wind turbine manufacturing"
        assert not push_button(clic, "Fetch dataset").isEnabled()
        assert reference.isVisible() and "1 kWh" in reference.text()
        qtbot.mouseClick(push_button(clic, "Stage sample dataset"), QtCore.Qt.MouseButton.LeftButton)
        assert outputs.isVisible()
        entries = outputs.findChild(QtWidgets.QListWidget, "project-outputs-list")
        assert entries.currentItem().text() == catalog.currentItem().text()
        assert "v0.9" in entries.currentItem().toolTip()
        outputs.hide()

        assert open_workspace("edges") is edges
        assert exchanges.currentRow() == 1
        assert match_filter.currentText() == "Geographic fallback"
        assert open_workspace("CLIC") is clic
        assert query.text() == "wind"
        assert open_workspace("Activity Browser") is browser
        assert browser.currentWidget() is sample
        assert open_workspace("Hub") is welcome
        assert open_workspace("Activity Browser") is browser
        assert browser.currentWidget() is sample

        outputs.show()
        entries = outputs.findChild(QtWidgets.QListWidget, "project-outputs-list")
        photovoltaic = entries.findItems(
            "Photovoltaic module production", QtCore.Qt.MatchFlag.MatchExactly
        )[0]
        entries.setCurrentItem(photovoltaic)
        qtbot.mouseClick(push_button(outputs, "Open output"), QtCore.Qt.MouseButton.LeftButton)
        assert actions["CLIC"].isChecked()
        assert catalog.currentItem().text() == photovoltaic.text()
        assert query.text() == ""

        for name, command, output_name in (
            ("SHRECC", "Run hourly LCIA", "Swiss hourly electricity impacts"),
            ("Pathways", "Run scenario assessment", "European electricity scenario comparison"),
        ):
            page = open_workspace(name)
            assert not push_button(page, command).isEnabled()
            assert page.findChild(QtWidgets.QTableWidget).rowCount() == 3
            assert reference.isVisible() and "1 kWh" in reference.text()
            output = entries.findItems(output_name, QtCore.Qt.MatchFlag.MatchExactly)[0]
            open_workspace("Activity Browser")
            entries.setCurrentItem(output)
            qtbot.mouseClick(push_button(outputs, "Open output"), QtCore.Qt.MouseButton.LeftButton)
            assert actions[name].isChecked()
            assert window.centralWidget().currentWidget() is page
    finally:
        outputs.hide()
        window.set_hub_reference(None)
        window.show_browser()


def test_workspace_resource_links_and_versions_follow_navigation(main_window, qtbot):
    window = main_window
    sidebar = window.findChild(QtWidgets.QToolBar, "workspace-sidebar")
    actions = {action.text(): action for action in sidebar.actions() if action.isCheckable()}
    bar = window.findChild(QtWidgets.QToolBar, "workspace-resources")
    assert bar.actions().index(bar.report_issue) == bar.actions().index(bar.documentation) + 1
    version = bar.findChild(QtWidgets.QLabel, "workspace-version")
    opened = []
    left = QtCore.Qt.MouseButton.LeftButton

    def installed_version(distribution):
        if distribution in {"activity-browser", "brightpath", "trails-lca"}:
            return "1.2.3"
        raise metadata.PackageNotFoundError(distribution)

    try:
        window.show_hub()
        assert bar.isHidden()
        with (
            patch.object(metadata, "version", side_effect=installed_version),
            patch.object(QtGui.QDesktopServices, "openUrl", side_effect=lambda url: opened.append(url.toString())),
        ):
            for name, resources in WORKSPACE_RESOURCES.items():
                qtbot.mouseClick(sidebar.widgetForAction(actions[name]), left)
                application.processEvents()
                assert bar.isVisible()
                expected = (
                    "Installed version 1.2.3"
                    if name in {"Activity Browser", "BrightPath", "TRAILS"} else resources.reference_version
                )
                assert version.text() == expected
                assert not bar.update_release.isEnabled()
                qtbot.mouseClick(bar.widgetForAction(bar.repository), left)
                qtbot.mouseClick(bar.widgetForAction(bar.documentation), left)
                qtbot.mouseClick(bar.widgetForAction(bar.report_issue), left)
                assert opened[-3:] == [resources.repository, resources.documentation, resources.issue_url]
        window.show_hub()
        assert bar.isHidden()
    finally:
        window.show_browser()


def test_workspace_update_button_uses_only_the_current_library(qtbot, monkeypatch):
    bar = WorkspaceResourcesBar()
    qtbot.addWidget(bar)
    bar.show()
    release = WorkspaceRelease("1.1", "https://pypi.org/project/premise/1.1/")
    calls = []
    opened = []
    premise_started = Event()
    complete_premise = Event()

    def installed_version(distribution):
        if distribution == "shrecc":
            raise metadata.PackageNotFoundError(distribution)
        return "1.0"

    def check(distribution, installed):
        calls.append((distribution, installed))
        if distribution == "premise":
            premise_started.set()
            if complete_premise.wait(5):
                return release
        if distribution == "brightpath":
            raise OSError("offline")
        return None

    monkeypatch.setattr(metadata, "version", installed_version)
    monkeypatch.setattr("activity_browser.app.workspace_resources.check_workspace_update", check)
    monkeypatch.setattr(QtGui.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    bar.set_update_checks_enabled(True)
    bar.set_workspace("Premise")
    try:
        assert not bar.update_release.isEnabled()
        qtbot.waitUntil(premise_started.is_set)
        bar.set_workspace("edges")
        qtbot.waitUntil(lambda: bar.update_release.toolTip() == "No newer release found.")
    finally:
        complete_premise.set()
    qtbot.waitUntil(lambda: ("premise", "1.0") in bar._update_results)
    assert not bar.update_release.isEnabled()
    bar.set_workspace("Premise")
    assert bar.update_release.isEnabled()
    assert "Version 1.1 is available" in bar.update_release.toolTip()
    qtbot.mouseClick(bar.widgetForAction(bar.update_release), QtCore.Qt.MouseButton.LeftButton)
    assert opened == [release.url]
    assert calls.count(("premise", "1.0")) == 1
    bar._update_timer.timeout.emit()
    qtbot.waitUntil(lambda: bar.update_release.isEnabled())
    assert calls.count(("premise", "1.0")) == 2

    bar.set_workspace("SHRECC")
    assert not bar.update_release.isEnabled()
    assert ("shrecc", "1.0") not in calls

    bar.set_workspace("BrightPath")
    qtbot.waitUntil(lambda: bar.update_release.toolTip().startswith("Could not check"))
    assert not bar.update_release.isEnabled()


def test_staged_output_is_deduplicated_and_scoped_to_project(qtbot, tmp_path):
    from activity_browser.app.workspace_previews import ProjectOutputsDock

    project = tmp_path / "first"
    opened = []
    dock = ProjectOutputsDock(None, lambda *output: opened.append(output), project)
    qtbot.addWidget(dock)
    entries = dock.findChild(QtWidgets.QListWidget, "project-outputs-list")
    sample_count = entries.count()

    for _ in range(2):
        dock.stage_dataset("Wind turbine manufacturing", "0.9")
    assert entries.count() == sample_count + 1
    assert entries.currentItem().text() == "Wind turbine manufacturing"
    entries.itemActivated.emit(entries.currentItem())
    assert opened == [("CLIC", "Wind turbine manufacturing")]

    dock.set_project(tmp_path / "second")
    assert entries.count() == sample_count
    dock.set_project(project)
    assert entries.count() == sample_count + 1
