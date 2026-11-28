"""Inspect hourly electricity impacts and prepare aggregated inventories."""

from functools import partial
from uuid import uuid4

import bw2data as bd
from qtpy import QtCore, QtWidgets

from activity_browser import app
from activity_browser.app.workspace_forms import WorkspaceForm
from activity_browser.app.workspace_premise import items_from_text
from activity_browser.bwutils.workspace_publication import database_revisions


class ShreccWorkspace(WorkspaceForm):
    def __init__(self, jobs, outputs):
        super().__init__("SHRECC", jobs, outputs)
        self.background = self.database("background", "Brightway background")
        self.source = self.choice("source", "Electricity data source", ("Energy Charts", "TYNDP"))
        self.years = self.line("years", "Year(s)")
        self.countries = self.line("countries", "Countries (ISO codes)", "CH")
        self.scenario = self.line("scenario", "TYNDP scenario")
        self.climate_year = self.line("climate-year", "TYNDP climate year")
        self.iam = self.line("iam", "TYNDP IAM mapping", "remind-eu")
        self.start = self.line("start", "Start timestamp (optional)")
        self.end = self.line("end", "End timestamp (optional)")
        self.profile_type = self.choice("profile-type", "Consumption weighting", ("flat", "national_demand"))
        self.profile = self.line("profile", "Custom profile CSV (time, weight)")
        self.action("Choose profile CSV", self._browse_profile)
        self.data_dir = self.line("data-dir", "Local source data directory (optional)")
        self.network = QtWidgets.QCheckBox("Include network infrastructure")
        self.network.setObjectName("shrecc-network")
        self.network.setChecked(True)
        self.form.addRow("", self.network)
        self.project_fields["network"] = (self.network.isChecked, self.network.setChecked, True)
        self.methods = QtWidgets.QListWidget()
        self.methods.setObjectName("shrecc-methods")
        self.methods.setMaximumHeight(115)
        self.form.addRow("Project impact categories", self.methods)
        self.action("Calculate hourly impacts", partial(self.calculate, "hourly"))
        self.resolution = self.choice("resolution", "Inventory aggregation", ("annual", "monthly"))
        self.action("Prepare electricity inventory", partial(self.calculate, "database"))
        self.publish_button = self.action("Publish reviewed inventory", self.publish, target=self.extra)
        self.source.currentTextChanged.connect(self._source_changed)
        app.signals.meta.methods_changed.connect(self.refresh_methods)
        self._source_changed()
        self.refresh_methods()
        self.redraw()

    def _source_changed(self):
        enabled = self.source.currentText() == "TYNDP"
        for widget in (self.scenario, self.climate_year, self.iam):
            widget.setEnabled(enabled)

    def _browse_profile(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Choose an hourly consumption profile", filter="CSV (*.csv)")
        if path:
            self.profile.setText(path)

    def _selected_methods(self):
        return [
            tuple(item.data(QtCore.Qt.ItemDataRole.UserRole))
            for item in (self.methods.item(i) for i in range(self.methods.count()))
            if item.checkState() == QtCore.Qt.CheckState.Checked
        ]

    def refresh_methods(self, *_, selected=None):
        selected = set(self._selected_methods() if selected is None else selected)
        self.methods.clear()
        for method in sorted(bd.methods):
            item = QtWidgets.QListWidgetItem(" · ".join(method), self.methods)
            item.setData(QtCore.Qt.ItemDataRole.UserRole, method)
            item.setCheckState(QtCore.Qt.CheckState.Checked if method in selected else QtCore.Qt.CheckState.Unchecked)

    def set_project(self, project):
        self.state["methods"] = self._selected_methods()
        super().set_project(project)
        self.refresh_methods(selected=self.state.get("methods", []))

    def redraw(self):
        super().redraw()
        self.publish_button.setEnabled(bool(self.state.get("prepared")))

    def calculate(self, operation):
        background = self.background.currentText()
        countries = [country.upper() for country in items_from_text(self.countries.text())]
        try:
            years = [int(year) for year in items_from_text(self.years.text())]
            climate_year = int(self.climate_year.text()) if self.climate_year.text().strip() else None
        except ValueError:
            self._tell("Enter whole years separated by commas.")
            return
        if not background or not years or not countries:
            self._tell("Choose a Brightway background, years, and countries.")
            return
        options = {
            "years": years, "countries": countries, "consumption_profile": self.profile_type.currentText(),
            "network": self.network.isChecked(),
        }
        if self.source.currentText() == "TYNDP":
            scenario = self.scenario.text().strip()
            if not scenario or climate_year is None:
                self._tell("Enter the TYNDP scenario and climate year.")
                return
            options.update(source="tyndp", scenario=scenario, climate_year=climate_year, iam=self.iam.text().strip())
        else:
            options["source"] = "energy_charts"
        start, end, profile = (field.text().strip() for field in (self.start, self.end, self.profile))
        if profile and (start or end):
            self._tell("A custom profile defines the time selection. Clear the start and end fields.")
            return
        if profile:
            options["profile_file"] = profile
        elif start or end:
            if not start or not end:
                self._tell("Set both the start and end timestamps.")
                return
            options["time_range"] = [start, end]
        if data_dir := self.data_dir.text().strip():
            options["data_dir"] = data_dir
        methods = self._selected_methods()
        if operation == "hourly" and not methods:
            self._tell("Select at least one project impact category.")
            return
        resolution = self.resolution.currentText() if operation == "database" else "annual"
        provenance = {
            "Background database": background, "Source settings": options,
            "Impact categories": methods if operation == "hourly" else [],
            "Output": "Hourly impacts" if operation == "hourly" else resolution,
        }
        revisions = database_revisions([background])

        def done(project, name, result, _folder):
            if operation == "hourly":
                units = result.get("units", {})
                self.save_result(project, name, result, "Hourly electricity impacts · SHRECC",
                                 {**provenance, "Impact units": units})
            else:
                self.prepare_inventories(project, name, result, provenance, revisions, f"SHRECC · {resolution}")

        self.run(operation, {
            "background": background, "options": options, "methods": methods, "resolution": resolution,
            "staged_name": f"hub_shrecc_{uuid4().hex}",
        }, done, snapshot=True)
