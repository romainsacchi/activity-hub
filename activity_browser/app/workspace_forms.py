"""Common desktop controls for running and inspecting specialist tools."""

from collections import defaultdict
from pathlib import Path
from shutil import copy2
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import BadZipFile

import bw2data as bd
from qtpy import QtCore, QtWidgets

from activity_browser import app
from activity_browser.app.workspace_previews import DESCRIPTIONS, PreviewPage, _text
from activity_browser.bwutils.workspace_publication import database_revisions, publish_databases


class WorkspaceForm(PreviewPage):
    def __init__(self, name, jobs, outputs):
        super().__init__(name, DESCRIPTIONS[name])
        self.status.hide()
        self.name = name
        self.tool = name.lower()
        self.project = Path(bd.projects.dir)
        self.states = defaultdict(dict)
        self.jobs = jobs
        self.outputs = outputs
        self.project_fields = {}
        self.database_fields = {}
        self.version = None

        body = self.panel("Inputs", stretch=2)
        self.form = QtWidgets.QFormLayout()
        self.form.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
        body.addLayout(self.form)
        self.actions = QtWidgets.QVBoxLayout()
        body.addLayout(self.actions)

        results = self.panel("Outputs", stretch=3)
        self.runtime_status = _text("")
        self.runtime_status.setObjectName(f"{self.tool}-runtime")
        self.runtime_status.hide()
        results.addWidget(self.runtime_status)
        self.message = _text("")
        self.message.setObjectName(f"{self.tool}-job-status")
        results.addWidget(self.message)
        self.cancel = QtWidgets.QPushButton("Cancel job")
        self.cancel.clicked.connect(lambda: self.jobs.cancel((self.tool, self.project)))
        self.cancel.setEnabled(False)
        results.addWidget(self.cancel)
        self.summary = QtWidgets.QPlainTextEdit()
        self.summary.setReadOnly(True)
        self.summary.setMaximumHeight(170)
        self.summary.hide()
        results.addWidget(self.summary)
        self.tables = QtWidgets.QTabWidget()
        self.tables.hide()
        results.addWidget(self.tables)
        self.extra = QtWidgets.QVBoxLayout()
        results.addLayout(self.extra)
        self.jobs.changed.connect(self._sync_busy)
        app.signals.meta.databases_changed.connect(self.refresh_databases)

    @property
    def state(self):
        return self.states[self.project]

    def line(self, key, label, default="", *, secret=False):
        value = QtWidgets.QLineEdit(default)
        if secret:
            value.setEchoMode(QtWidgets.QLineEdit.EchoMode.Password)
        value.setObjectName(f"{self.tool}-{key}")
        self.form.addRow(label, value)
        if not secret:
            self.project_fields[key] = (value.text, value.setText, default)
        return value

    def choice(self, key, label, items=()):
        combo = QtWidgets.QComboBox()
        combo.setObjectName(f"{self.tool}-{key}")
        combo.addItems(items)
        combo.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.form.addRow(label, combo)
        self.project_fields[key] = (combo.currentText, combo.setCurrentText, combo.currentText())
        return combo

    def database(self, key, label, predicate=lambda name, metadata: True):
        combo = self.choice(key, label)
        self.database_fields[key] = (combo, predicate)
        self.refresh_databases()
        return combo

    def refresh_databases(self, *_):
        for combo, predicate in self.database_fields.values():
            selected = combo.currentText()
            combo.clear()
            combo.addItem("")
            combo.addItems(sorted(name for name, meta in bd.databases.items() if predicate(name, meta)))
            combo.setCurrentText(selected)

    def action(self, label, callback, *, target=None, name=None):
        button = QtWidgets.QPushButton(label)
        button.setObjectName(f"{self.tool}-{name or label.lower().replace(' ', '-')}")
        button.clicked.connect(lambda: callback())
        (target or self.actions).addWidget(button)
        return button

    def set_project(self, project):
        self.state["fields"] = {key: get() for key, (get, _, _) in self.project_fields.items()}
        self.project = Path(project)
        self.refresh_databases()
        for key, (_, set_, default) in self.project_fields.items():
            set_(self.state.get("fields", {}).get(key, default))
        self.redraw()
        self._sync_busy()

    def redraw(self):
        self.show_summary(self.state.get("summary", ""))
        self.show_tables(self.state.get("result", {}).get("tables", []))
        self.message.setText(self.state.get("message", ""))

    def show_summary(self, text):
        self.summary.setPlainText(text)
        self.summary.setVisible(bool(text))

    def show_tables(self, tables):
        while self.tables.count():
            old = self.tables.widget(0)
            self.tables.removeTab(0)
            old.deleteLater()
        for table in tables:
            view = QtWidgets.QTableView()
            view.setAlternatingRowColors(True)
            view.setModel(ResultTable(table["columns"], table["rows"], view))
            self.tables.addTab(view, table["title"])
        self.tables.setVisible(bool(tables))

    def check_runtime(self):
        key = (self.tool, "probe")
        if self.version or self.jobs.active(key):
            return

        def checked(result, _):
            if result.get("cancelled"):
                return
            if error := result.get("error"):
                self.runtime_status.setText(f"{self.name} is unavailable in this installation. {error}")
                self.runtime_status.show()
                return
            self.version = result["version"]
            note = result.get("runtime_note", "")
            self.runtime_status.setText(note)
            self.runtime_status.setVisible(bool(note))

        self.jobs.start(key, {"tool": self.tool, "operation": "probe"}, checked)

    def _sync_busy(self):
        self.cancel.setEnabled(self.jobs.active((self.tool, self.project)))

    def _tell(self, message, project=None):
        project = self.project if project is None else project
        self.states[project]["message"] = message
        if project == self.project:
            self.message.setText(message)

    def run(self, operation, settings, on_done, *, snapshot=False):
        project, project_name = self.project, bd.projects.current
        key = (self.tool, project)
        if self.jobs.active(key):
            self._tell("A job is already active in this project.")
            return

        def finished(result, folder):
            if result.get("cancelled"):
                self._tell("Job canceled.", project)
            elif error := result.get("error"):
                self._tell(error, project)
            else:
                try:
                    self.version = result["version"]
                    on_done(project, project_name, result, folder)
                except (OSError, ValueError, KeyError, TypeError) as error:
                    self._tell(str(error), project)

        self._tell("Working…", project)
        try:
            self.jobs.start(
                key, {"tool": self.tool, "operation": operation, **settings},
                finished, snapshot=snapshot, progress=lambda message: self._tell(message, project),
            )
        except (OSError, ValueError, KeyError, BadZipFile) as error:
            self._tell(str(error), project)

    def prepare_inventories(self, project, project_name, result, provenance, revisions, suggestion):
        state = self.states[project]
        temporary = TemporaryDirectory(prefix="activity-hub-reviewed-inventory-")
        files = []
        for index, item in enumerate(result.get("databases", [])):
            destination = Path(temporary.name) / f"{index}.bw2package"
            copy2(item["file"], destination)
            files.append({**item, "file": str(destination)})
        state.update(prepared=files, temporary=temporary, suggestion=suggestion,
                     provenance=provenance, revisions=revisions, version=result["version"])
        state["summary"] = "\n".join(
            f"{item['activities']:,} activities" + (f" · {item['name']}" if len(files) > 1 else "")
            for item in files
        )
        self._tell("Review the prepared inventory and confirm a destination name.", project)
        if project == self.project:
            self.redraw()

    def publish(self):
        if Path(bd.projects.dir) != self.project or not self.state.get("prepared"):
            self._tell("Prepare an inventory in the active project.")
            return
        state = self.state
        files = state["prepared"]
        default = state["suggestion"]
        label = "Database name" if len(files) == 1 else "Database name prefix for the selected years"
        name, confirmed = QtWidgets.QInputDialog.getText(self, "Publish to Brightway", label, text=default)
        if not confirmed:
            return
        base = name.strip()
        if not base:
            self._tell("Enter a database name.")
            return
        names = [base] if len(files) == 1 else [f"{base} · {item['name'].rsplit('_', 1)[-1]}" for item in files]
        try:
            provenance = {**state["provenance"], "Runtime version": state["version"]}
            identifiers = publish_databases(self.project, files, names, state["revisions"], provenance)
            state.pop("prepared")
            state.pop("temporary").cleanup()
            for database, identifier in identifiers:
                receipt = bd.databases[database].get("clic_import")
                details = {**provenance, "Database identity": identifier}
                if receipt:
                    details["CLIC receipt"] = receipt
                self.outputs.add_project_output(
                    self.project, title=database, workspace=self.name, kind="Brightway database",
                    version=state["version"], project_name=bd.projects.current, database=database,
                    provenance=details,
                )
            self._tell(f"Published {', '.join(names)}.")
        except Exception as error:
            self._tell(str(error))
        self.redraw()

    def save_result(self, project, project_name, result, title, provenance):
        self.outputs.add_project_output(
            project, title=title, workspace=self.name, kind="Result", version=result["version"],
            project_name=project_name, provenance=provenance, result=result,
        )
        self.states[project]["result"] = result
        self.states[project]["summary"] = self.result_summary(result)
        self._tell("Calculation complete.", project)
        if project == self.project:
            self.redraw()

    def save_artifact(self, project, source, filename):
        if not project.is_dir():
            raise ValueError("The originating project is no longer available.")
        folder = project / "activity_browser" / "workspace_artifacts" / uuid4().hex
        folder.mkdir(parents=True)
        return str(copy2(source, folder / filename))

    def open_result(self, result):
        self.state["result"] = result
        self.state["summary"] = self.result_summary(result) or "Saved result"
        self.redraw()

    @staticmethod
    def result_summary(result):
        return result.get("reference") or result.get("assessed") or "\n".join(
            f"{method} · {unit}" for method, unit in result.get("units", {}).items() if unit
        )


class ResultTable(QtCore.QAbstractTableModel):
    def __init__(self, columns, rows, parent):
        super().__init__(parent)
        self.columns = columns
        self.rows = rows

    def rowCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self.columns)

    def data(self, index, role=QtCore.Qt.ItemDataRole.DisplayRole):
        if role == QtCore.Qt.ItemDataRole.DisplayRole and index.isValid():
            value = self.rows[index.row()][index.column()]
            return "—" if value is None else str(value)
        return None

    def headerData(self, section, orientation, role=QtCore.Qt.ItemDataRole.DisplayRole):
        if orientation == QtCore.Qt.Orientation.Horizontal and role == QtCore.Qt.ItemDataRole.DisplayRole:
            return self.columns[section].replace("_", " ").title()
        return None
