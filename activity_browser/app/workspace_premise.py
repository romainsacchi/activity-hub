"""Build Premise scenarios and review their use in Brightway and the Hub."""

from collections import defaultdict
from copy import deepcopy
from functools import partial
from pathlib import Path
from uuid import uuid4

import bw2data as bd
from qtpy import QtWidgets

from activity_browser.app.workspace_forms import WorkspaceForm
from activity_browser.bwutils.workspace_providers import depends_on_background, node_for_key, provider_identity
from activity_browser.bwutils.workspace_publication import database_revisions


def items_from_text(text):
    return list(dict.fromkeys(item.strip() for item in text.split(",") if item.strip()))


class PremiseWorkspace(WorkspaceForm):
    def __init__(self, jobs, outputs, open_setup, open_package):
        super().__init__("Premise", jobs, outputs)
        self.open_setup = open_setup
        self.open_package = open_package
        self.source = self.database("source", "Source database")
        self.biosphere = self.database("biosphere", "Biosphere")
        self.source_version = self.line("ecoinvent", "ecoinvent release", "3.11")
        self.system = self.choice("system", "System model", ("cutoff", "consequential", "EN15804"))
        self.model = self.line("model", "IAM model", "remind")
        self.pathway = self.line("pathway", "IAM pathway")
        self.years = self.line("years", "Year(s)", "2050")
        self.sectors = self.line("sectors", "Transformations (all when empty)")
        self.action("Prepare scenario database", partial(self.prepare, "database"))
        self.action("Export TRAILS package", partial(self.prepare, "trails"))
        self.action("Export Pathways package", partial(self.prepare, "pathways"))
        self.publish_button = self.action("Publish reviewed inventory", self.publish, target=self.extra)
        self.package_button = self.action("Open package", self._open_package, target=self.extra)
        self.target = self.database(
            "target", "Published scenario", lambda _name, metadata: metadata.get("workspace_provenance", {}).get("Tool") == "Premise"
        )
        self.action("Review and copy calculation setup…", self._copy_setup)
        self.redraw()

    def prepare(self, operation):
        try:
            years = [int(item) for item in items_from_text(self.years.text())]
        except ValueError:
            self._tell("Enter whole years separated by commas.")
            return
        source, biosphere = self.source.currentText(), self.biosphere.currentText()
        model, pathway = self.model.text().strip(), self.pathway.text().strip()
        if not source or not biosphere or source == biosphere or not model or not pathway or not years:
            self._tell("Choose a source, biosphere, IAM model, pathway, and at least one year.")
            return
        if operation == "database" and len(years) != 1:
            self._tell("Select one scenario year for a named Brightway database.")
            return
        settings = {
            "source": source, "biosphere": biosphere, "source_version": self.source_version.text().strip(),
            "system_model": self.system.currentText(), "model": model, "pathway": pathway,
            "years": years, "sectors": items_from_text(self.sectors.text()),
        }
        provenance = {"Tool": "Premise", "Source database": source, **settings}
        suggestion = f"{model} · {pathway} · {', '.join(map(str, years))}"
        revisions = database_revisions([source, biosphere])

        def done(project, project_name, result, _folder):
            if operation == "database":
                self.prepare_inventories(project, project_name, result, provenance, revisions, suggestion)
                return
            kind = result["summary"]["kind"]
            title = f"{suggestion} · {kind}"
            artifact = self.save_artifact(project, result["package"], f"{kind.lower()}.zip")
            self.outputs.add_project_output(
                project, title=title, workspace=kind, kind=f"{kind} package",
                version=result["version"], project_name=project_name, artifact=artifact,
                provenance=provenance,
            )
            self.states[project].update(package=(kind, str(artifact)), summary=title)
            self._tell(f"Exported {kind} package.", project)
            if project == self.project:
                self.redraw()

        self.run(operation, {**settings, "staged_name": f"hub_premise_{uuid4().hex}"}, done, snapshot=True)

    def redraw(self):
        super().redraw()
        self.publish_button.setEnabled(bool(self.state.get("prepared")))
        package = self.state.get("package")
        self.package_button.setEnabled(bool(package))
        self.package_button.setText(f"Open in {package[0]}" if package else "Open package")

    def _open_package(self):
        if package := self.state.get("package"):
            self.open_package(*package)

    def _copy_setup(self):
        scenario = self.target.currentText()
        if not scenario or not bd.calculation_setups:
            self._tell("Select a published scenario and create a calculation setup first.")
            return
        choices = sorted(bd.calculation_setups)
        setup, okay = QtWidgets.QInputDialog.getItem(self, "Source calculation setup", "Calculation setup", choices,
                                                      editable=False)
        if not okay:
            return
        try:
            dialog = ScenarioSetupReview(self, setup, scenario)
            if dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted:
                self.open_setup(dialog.name.text().strip())
        except (KeyError, ValueError, bd.errors.UnknownObject) as error:
            self._tell(str(error))


class ScenarioSetupReview(QtWidgets.QDialog):
    def __init__(self, parent, setup, scenario):
        super().__init__(parent)
        self.setWindowTitle("Review providers for the copied setup")
        self.resize(850, 540)
        self.setup = deepcopy(bd.calculation_setups[setup])
        self.scenario = scenario
        self.project = Path(bd.projects.dir)
        self.source = bd.databases[scenario]["workspace_provenance"]["Source database"]
        self.selected = []
        inventory = defaultdict(list)
        for node in bd.Database(scenario):
            inventory[provider_identity(node)].append(node)

        layout = QtWidgets.QVBoxLayout(self)
        self.name = QtWidgets.QLineEdit(f"{setup} · {scenario}")
        layout.addWidget(self.name)
        columns = ("Demand", "Original flow", "Amount", "Proposed provider", "Background check", "Explicit provider")
        table = QtWidgets.QTableWidget(0, len(columns))
        table.setHorizontalHeaderLabels(columns)
        table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
        layout.addWidget(table)
        for index, demand in enumerate(self.setup["inv"]):
            for key, amount in demand.items():
                row = table.rowCount()
                table.insertRow(row)
                node = node_for_key(key)
                choices = QtWidgets.QComboBox()
                choices.addItem(f"Keep {node['database']}", node.key)
                for candidate in inventory[provider_identity(node)]:
                    choices.addItem(f"{candidate['database']} · {candidate['code']}", candidate.key)
                if choices.count() == 2:
                    choices.setCurrentIndex(1)
                selection = QtWidgets.QLineEdit()
                selection.setPlaceholderText("Optional database/code")
                check = QtWidgets.QTableWidgetItem()
                for col, value in enumerate((str(index + 1), str(node.get("name")), f"{amount:g} {node.get('unit', '')}")):
                    table.setItem(row, col, QtWidgets.QTableWidgetItem(value))
                table.setCellWidget(row, 3, choices)
                table.setItem(row, 4, check)
                table.setCellWidget(row, 5, selection)
                selection.editingFinished.connect(partial(self._update_check, check, choices, selection, node))
                choices.currentIndexChanged.connect(partial(self._update_check, check, choices, selection, node))
                self._update_check(check, choices, selection, node)
                self.selected.append((index, amount, choices, selection, node))
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Save |
                                             QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _provider(self, choices, selection, original):
        text = selection.text().strip()
        key = tuple(text.split("/", 1)) if text else choices.currentData()
        if len(key) != 2:
            raise ValueError("Enter a provider as database/code.")
        node = node_for_key(tuple(key))
        if provider_identity(node)[1:] != provider_identity(original)[1:]:
            raise ValueError("The replacement must supply the same product, location, and unit.")
        return node

    def _update_check(self, check, choices, selection, original, *_):
        try:
            node = self._provider(choices, selection, original)
            original_dependency = depends_on_background(node, self.source, self.scenario)
            check.setText("Uses original background" if original_dependency else "Checked")
        except (ValueError, KeyError, bd.errors.UnknownObject) as error:
            check.setText(str(error))

    def _save(self):
        name = self.name.text().strip()
        if not name or name in bd.calculation_setups or Path(bd.projects.dir) != self.project:
            self.message.setText("Choose a new setup name in the originating project.")
            return
        demands = [defaultdict(float) for _ in self.setup["inv"]]
        try:
            for index, amount, choices, selection, original in self.selected:
                node = self._provider(choices, selection, original)
                demands[index][node.key] += amount
        except (ValueError, KeyError, bd.errors.UnknownObject) as error:
            self.message.setText(str(error))
            return
        bd.calculation_setups[name] = {**self.setup, "inv": [dict(row) for row in demands]}
        bd.calculation_setups.serialize()
        self.accept()
