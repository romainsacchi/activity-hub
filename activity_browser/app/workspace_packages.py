"""Select and run temporal and scenario assessments from inventory packages."""

from pathlib import Path
from shutil import copy2

from qtpy import QtCore, QtWidgets

from activity_browser.app.workspace_forms import WorkspaceForm
from activity_browser.bwutils.workspace_packages import inspect_package


class PackageWorkspace(WorkspaceForm):
    def __init__(self, name, jobs, outputs, open_package):
        super().__init__(name, jobs, outputs)
        self.open_package = open_package
        self.location = self.line("package", "Inventory package")
        self.ecoinvent = self.line("ecoinvent", "ecoinvent release for LCIA", "3.12")
        path_buttons = QtWidgets.QHBoxLayout()
        self.actions.addLayout(path_buttons)
        self.action("Choose package", self._browse, target=path_buttons)
        self.action("Inspect package", self.inspect, target=path_buttons)
        self.route_button = self.action("Open in compatible workspace", self._route)
        self.methods = self._selection("methods", "Impact categories")
        self.run_button = self.action("Run assessment", self.assess)
        self.result_export = None

    def _selection(self, key, title):
        selection = QtWidgets.QListWidget()
        selection.setObjectName(f"{self.tool}-{key}")
        selection.setMaximumHeight(83)
        self.form.addRow(title, selection)
        return selection

    @staticmethod
    def _get_selected(listing):
        return [
            listing.item(index).data(QtCore.Qt.ItemDataRole.UserRole)
            for index in range(listing.count())
            if listing.item(index).checkState() == QtCore.Qt.CheckState.Checked
        ]

    def _fill_selection(self, listing, choices, selected=()):
        listing.blockSignals(True)
        listing.clear()
        for choice in choices:
            item = QtWidgets.QListWidgetItem(str(choice), listing)
            item.setData(QtCore.Qt.ItemDataRole.UserRole, choice)
            item.setCheckState(QtCore.Qt.CheckState.Checked if choice in selected else QtCore.Qt.CheckState.Unchecked)
        listing.blockSignals(False)

    def _browse(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Choose scenario inventory package", filter="Inventory packages (*.zip *.json)"
        )
        if path:
            self.load_package(path)

    def _route(self):
        if target := self.state.get("route"):
            self.open_package(target, self.location.text())

    def load_package(self, path):
        self.location.setText(str(path))
        self.inspect()

    def inspect(self):
        if not self.location.text().strip():
            self._tell("Select a package first.")
            return
        path = Path(self.location.text().strip()).expanduser().absolute()
        try:
            summary = inspect_package(path)
        except Exception as error:
            self.state.pop("package_info", None)
            self.state.pop("route", None)
            self._tell(f"Unable to inspect package. {error}")
            self.redraw()
            return
        self.state.pop("package_info", None)
        self.state.pop("route", None)
        self.state["summary"] = (
            f"{summary['kind']} package\n"
            f"Models · {', '.join(summary['models'])}\n"
            f"Pathways · {', '.join(summary['pathways'])}\n"
            f"Inventory years · {', '.join(map(str, summary['years']))}"
        )
        self.redraw()
        if summary["kind"] != self.name:
            self.state["route"] = summary["kind"]
            self._tell(f"This package opens in {summary['kind']}.")
            self.redraw()
            return
        ecoinvent = self.ecoinvent.text().strip()

        def done(project, _name, result, _folder):
            state = self.states[project]
            if project == self.project:
                current = Path(self.location.text()).expanduser().absolute()
                if current != path or self.ecoinvent.text().strip() != ecoinvent:
                    self._tell("The selected package or ecoinvent release changed. Inspect the current selection.", project)
                    return
            state.update(package_info=result["summary"], method_options=result["methods"],
                         inspection=(str(path), ecoinvent), selections={})
            state.pop("provider_selection", None)
            self._tell("Package reviewed. Choose the assessment inputs.", project)
            if project == self.project:
                self.redraw()

        self.run("inspect", {"package": str(path), "ecoinvent_version": ecoinvent}, done)

    def package_settings(self):
        path = Path(self.location.text().strip()).expanduser().absolute()
        ecoinvent = self.ecoinvent.text().strip()
        if self.state.get("inspection") != (str(path), ecoinvent) or not self.state.get("package_info"):
            self._tell("Inspect this package and ecoinvent release first.")
            return None
        methods = self._get_selected(self.methods)
        if not methods:
            self._tell("Select at least one impact category.")
            return None
        return {"package": str(path), "ecoinvent_version": ecoinvent, "methods": methods}

    def redraw(self):
        super().redraw()
        route = self.state.get("route")
        self.route_button.setVisible(bool(route))
        self.route_button.setText(f"Open in {route}" if route else "Open in compatible workspace")
        self.run_button.setEnabled(bool(self.state.get("package_info")))
        saved = self.state.get("selections", {})
        self._fill_selection(self.methods, self.state.get("method_options", []), saved.get("methods", []))

    def remember_selections(self):
        self.state.setdefault("selections", {})["methods"] = self._get_selected(self.methods)

    def set_project(self, project):
        self.remember_selections()
        super().set_project(project)


class TrailsWorkspace(PackageWorkspace):
    def __init__(self, jobs, outputs, open_package):
        super().__init__("TRAILS", jobs, outputs, open_package)
        self.year = self.choice("year", "Start year")
        self.provider = self.choice("provider", "Provider from package")
        self.project_fields.pop("provider")
        self.provider.setEditable(True)
        self.provider.setInsertPolicy(QtWidgets.QComboBox.InsertPolicy.NoInsert)
        self.amount = self.line("amount", "Amount", "1")
        self.reference_label = QtWidgets.QLabel()
        self.reference_label.setWordWrap(True)
        self.form.addRow("Brightway reference flow", self.reference_label)
        self.action("Clear Brightway reference flow", self._clear_reference)
        self.year.currentTextChanged.connect(self._fill_providers)
        self.provider.currentIndexChanged.connect(self._remember_provider)
        self.redraw()

    def set_reference(self, flow):
        self.state["reference"] = flow
        self.state.pop("provider_selection", None)
        self.amount.setText(f"{flow['amount']:g}")
        self._fill_providers()
        self.reference_label.setText(flow["label"])

    def _clear_reference(self):
        self.state.pop("reference", None)
        self.reference_label.clear()

    def redraw(self):
        super().redraw()
        self.year.blockSignals(True)
        previous = self.state.get("year", "")
        self.year.clear()
        self.year.addItem("")
        self.year.addItems([str(year) for year in self.state.get("package_info", {}).get("years", [])])
        self.year.setCurrentText(previous)
        self.year.blockSignals(False)
        self._fill_providers()
        self.reference_label.setText(self.state.get("reference", {}).get("label", ""))

    def _fill_providers(self):
        self.state["year"] = self.year.currentText()
        self.provider.blockSignals(True)
        self.provider.clear()
        choices = self.state.get("package_info", {}).get("providers", {}).get(self.year.currentText(), [])
        flow = self.state.get("reference")
        candidates = []
        remembered = self.state.get("provider_selection", {}).get(self.year.currentText())
        selected = -1
        for provider in choices:
            label = " · ".join(provider[field] for field in ("name", "reference product", "location", "unit"))
            self.provider.addItem(label, provider)
            if provider["index"] == remembered:
                selected = self.provider.count() - 1
            if flow and all(provider[key] == flow[key] for key in ("name", "reference product", "location", "unit")):
                candidates.append(self.provider.count() - 1)
        if selected < 0 and len(candidates) == 1:
            selected = candidates[0]
        self.provider.setCurrentIndex(selected)
        if selected < 0:
            self.provider.setEditText("")
        self.provider.blockSignals(False)

    def _remember_provider(self, _index):
        if provider := self.provider.currentData():
            self.state.setdefault("provider_selection", {})[self.year.currentText()] = provider["index"]

    def assess(self):
        settings = self.package_settings()
        if not settings:
            return
        provider = self.provider.currentData()
        if not self.year.currentText() or not provider or self.provider.currentText() != self.provider.itemText(self.provider.currentIndex()):
            self._tell("Choose a start year and a provider from the package.")
            return
        try:
            amount = float(self.amount.text())
        except ValueError:
            self._tell("Enter a numerical amount.")
            return
        flow = self.state.get("reference")
        label = self.provider.currentText()
        if flow:
            if provider["unit"] != flow["unit"] or provider["reference product"] != flow["reference product"]:
                self._tell("Choose a provider with the reference flow's product and unit.")
                return
            answer = QtWidgets.QMessageBox.question(
                self, "Confirm package provider", f"{flow['label']}\n\nAssess with {label}?",
                QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
                QtWidgets.QMessageBox.StandardButton.No,
            )
            if answer != QtWidgets.QMessageBox.StandardButton.Yes:
                return
        settings.update(year=int(self.year.currentText()), provider_index=int(provider["index"]), provider=label,
                        amount=amount, reference=flow["label"] if flow else "")

        def done(project, name, result, _folder):
            self.save_result(project, name, result, f"{provider['name']} · TRAILS", settings)

        self.remember_selections()
        self.run("assess", settings, done)


class PathwaysWorkspace(PackageWorkspace):
    def __init__(self, jobs, outputs, open_package):
        super().__init__("Pathways", jobs, outputs, open_package)
        self.dimensions = {
            key: self._selection(key, label) for key, label in (
                ("models", "Models"), ("pathways", "Pathways"), ("regions", "Regions"),
                ("years", "Years"), ("variables", "Scenario variables"),
            )
        }
        self.scope = QtWidgets.QLabel()
        self.scope.setWordWrap(True)
        self.actions.insertWidget(1, self.scope)
        for wid in (*self.dimensions.values(), self.methods):
            wid.itemChanged.connect(self._update_scope)
        self.result_export = self.action("Export results as Parquet", self.export_parquet, target=self.extra)
        self.redraw()

    def remember_selections(self):
        super().remember_selections()
        for key, listing in self.dimensions.items():
            self.state["selections"][key] = self._get_selected(listing)

    def _update_scope(self):
        selections = {key: set(self._get_selected(wid)) for key, wid in self.dimensions.items()}
        dimensions = ("models", "pathways", "years", "regions", "variables")
        summary = self.state.get("package_info", {})
        available = {tuple(item) for item in summary.get("scenario_years", [])}
        combinations = sum(
            tuple(values[:3]) in available and all(value in selections[key] for key, value in zip(dimensions, values))
            for values in summary.get("combinations", [])
        ) * len(self._get_selected(self.methods))
        self.scope.setText(f"{combinations:,} combinations with the selected impact categories")
        return combinations

    def redraw(self):
        super().redraw()
        saved = self.state.get("selections", {})
        info = self.state.get("package_info", {})
        for key, listing in self.dimensions.items():
            self._fill_selection(listing, info.get(key, []), saved.get(key, []))
        self._update_scope()
        self.result_export.setEnabled(bool(self.state.get("result", {}).get("parquet")))

    def assess(self):
        settings = self.package_settings()
        if not settings:
            return
        if not self._update_scope():
            self._tell("Select at least one available combination in the preview.")
            return
        settings.update({key: self._get_selected(wid) for key, wid in self.dimensions.items()})

        def done(project, name, result, _folder):
            result["parquet"] = self.save_artifact(project, result["parquet"], "pathways-results.parquet")
            self.save_result(project, name, result, "Scenario assessment · Pathways", settings)

        self.remember_selections()
        self.run("assess", settings, done)

    def export_parquet(self):
        source = self.state.get("result", {}).get("parquet")
        if not source:
            return
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Export scenario results", "pathways-results.parquet", "Parquet (*.parquet)"
        )
        if path:
            try:
                copy2(source, path)
            except OSError as error:
                self._tell(str(error))
            else:
                self._tell(f"Exported {path}.")
