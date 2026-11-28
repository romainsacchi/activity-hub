"""Browse and prepare CLIC datasets for the current Brightway project."""

from functools import partial
import json
from pathlib import Path
import re
from uuid import uuid4

import bw2data as bd
from qtpy import QtCore, QtWidgets

from activity_browser.app.workspace_forms import WorkspaceForm
from activity_browser.bwutils.workspace_publication import database_revisions


class ClicWorkspace(WorkspaceForm):
    def __init__(self, jobs, outputs, open_database):
        super().__init__("CLIC", jobs, outputs)
        self.open_database = open_database
        self.query = self.line("query", "Catalogue search")
        self.query.returnPressed.connect(lambda: self.search(1))
        self.action("Search catalogue", lambda: self.search(1))
        scroll = QtWidgets.QHBoxLayout()
        self.actions.addLayout(scroll)
        self.previous = self.action("Previous page", lambda: self.search(self.state.get("page", 1) - 1), target=scroll)
        self.next = self.action("Next page", lambda: self.search(self.state.get("page", 1) + 1), target=scroll)
        self.catalogue = QtWidgets.QListWidget()
        self.catalogue.setObjectName("clic-live-catalogue")
        self.catalogue.setMaximumHeight(150)
        self.actions.addWidget(self.catalogue)
        self.catalogue.itemActivated.connect(lambda *_: self._add_checked())
        self.action("Add checked versions", self._add_checked)
        self.link = QtWidgets.QLineEdit()
        self.link.setPlaceholderText("CLIC dataset or exact published version URL")
        self.actions.addWidget(self.link)
        self.action("Add version by link", self._add_link)
        self.selected = QtWidgets.QListWidget()
        self.selected.setObjectName("clic-selected-versions")
        self.selected.setMaximumHeight(95)
        self.actions.addWidget(QtWidgets.QLabel("Selected versions"))
        self.actions.addWidget(self.selected)
        self.action("Remove selected version", self._remove_version)
        self.tech = self.database("technosphere", "Technosphere", self._classic)
        self.bio = self.database("biosphere", "Biosphere", self._classic)
        self.ecoinvent_version = self.line("ecoinvent", "ecoinvent release", "3.11")
        self.system = self.choice("system", "System model", ("cutoff", "consequential"))
        self.tech.currentTextChanged.connect(self._suggest_background)
        self.token = self.line("token", "CLIC export token", secret=True)
        self.pending = QtWidgets.QComboBox()
        self.pending.setObjectName("clic-pending-exports")
        self.form.addRow("Pending export", self.pending)
        self.action("Prepare export", self._prepare)
        self.action("Resume export", self._resume)
        self.publish_button = self.action("Publish reviewed inventory", self.publish, target=self.extra)
        self.existing_button = self.action("Open existing import", self._open_existing, target=self.extra)
        self.redraw()

    @staticmethod
    def _classic(_name, metadata):
        return metadata.get("backend", "sqlite") == "sqlite"

    def _suggest_background(self, name):
        metadata = bd.databases.get(name, {})
        recognized = re.fullmatch(r"ecoinvent[- ](3\.\d+(?:\.\d+)?)[- ](cut-?off|consequential)", name, re.I)
        version = metadata.get("ecoinvent_version") or (recognized[1] if recognized else "")
        model = metadata.get("system_model") or (recognized[2] if recognized else "")
        if version:
            self.ecoinvent_version.setText(str(version))
        if model:
            self.system.setCurrentText(model.casefold().replace("-", ""))
        possible = [
            name for name in metadata.get("depends", [])
            if "biosphere" in name.casefold() and self.bio.findText(name) >= 0
        ]
        if len(possible) == 1:
            self.bio.setCurrentText(possible[0])

    @property
    def pending_file(self):
        return self.project / "activity_browser" / "clic-pending-exports.json"

    def search(self, page):
        if page < 1:
            return

        def done(project, _name, result, _folder):
            self.states[project].update(catalogue=result["catalogue"], page=page)
            self._tell("Catalogue updated.", project)
            if self.project == project:
                self.redraw()

        self.run("catalogue", {"query": self.query.text(), "page": page}, done)

    @staticmethod
    def _version_label(version):
        return f"{version.get('name', version.get('dataset_slug', 'Dataset'))} · {version.get('semantic_version', '')} · #{version['id']}"

    def _add_checked(self):
        versions = self.state.setdefault("versions", {})
        for index in range(self.catalogue.count()):
            item = self.catalogue.item(index)
            if item.checkState() == QtCore.Qt.CheckState.Checked:
                version = item.data(QtCore.Qt.ItemDataRole.UserRole)
                versions[version["id"]] = version
        self.redraw()

    def _add_link(self):
        def done(project, _name, result, _folder):
            version = result["version_record"]
            self.states[project].setdefault("versions", {})[version["id"]] = version
            self._tell("Exact published version added.", project)
            if self.project == project:
                self.redraw()

        self.run("version", {"url": self.link.text()}, done)

    def _remove_version(self):
        item = self.selected.currentItem()
        if item:
            self.state["versions"].pop(item.data(QtCore.Qt.ItemDataRole.UserRole), None)
            self.redraw()

    def _prepare(self):
        self._export(
            list(self.state.get("versions", {}).values()), self.tech.currentText(), self.bio.currentText(),
            self.ecoinvent_version.text().strip(), self.system.currentText(),
        )

    def _resume(self):
        pending = self.pending.currentData()
        if not pending:
            return
        plan = pending["plan"]
        self._export(plan["versions"], plan["technosphere"], plan["biosphere"], plan["target"]["version"],
                     plan["target"]["system_model"], pending["status_url"])

    def _export(self, versions, technosphere, biosphere, ecoinvent_version, system_model, status_url=""):
        if not versions or not technosphere or not biosphere or not self.token.text().strip():
            self._tell("Select dataset versions, both background databases, and enter a CLIC token.")
            return
        self.pending_file.parent.mkdir(parents=True, exist_ok=True)
        revisions = database_revisions([technosphere, biosphere])
        settings = {
            "versions": versions, "technosphere": technosphere, "biosphere": biosphere,
            "ecoinvent_version": ecoinvent_version, "system_model": system_model,
            "status_url": status_url, "pending_file": str(self.pending_file),
            "token": self.token.text().strip(), "staged_name": f"hub_clic_{uuid4().hex}",
        }
        self.run("export", settings, partial(self._review, revisions=revisions), snapshot=True)

    def _review(self, project, project_name, result, _folder, revisions):
        receipt = result["receipt"]
        state = self.states[project]
        state.pop("prepared", None)
        if temporary := state.pop("temporary", None):
            temporary.cleanup()
        state["receipt"] = receipt
        if not result["issues"]:
            self.prepare_inventories(project, project_name, result, {"CLIC receipt": receipt}, revisions, result["suggestion"])
        members = [
            f"{item['role']} · {item['name']} · #{item['version_id'] or '—'} · {item['license'] or 'Licence unavailable'}"
            for item in receipt["activities"]
        ]
        warnings = [json.dumps(warning, ensure_ascii=False) for warning in receipt["conversion_warnings"]]
        issues = [" · ".join(str(value) for value in issue.values()) for issue in result["issues"]]
        state["summary"] = "\n".join([
            f"Background · {receipt['technosphere_database']} / {receipt['biosphere_database']}",
            f"Included versions · {', '.join(map(str, receipt['included_version_ids']))}",
            *members, *[f"Warning · {text}" for text in warnings], *issues,
        ])
        if issues:
            self._tell(f"{len(issues)} unresolved links. Publication is blocked.", project)
        if project == self.project:
            self.redraw()

    def _existing_import(self):
        receipt = self.state.get("receipt")
        if not receipt:
            return ""
        keys = ("root_version_ids", "target", "technosphere_database", "biosphere_database")
        for name, metadata in bd.databases.items():
            imported = metadata.get("clic_import", {})
            if imported.get("completed_at") and metadata.get("number") and all(imported.get(key) == receipt.get(key) for key in keys):
                database = bd.Database(name)
                roots = {member["code"] for member in imported["activities"] if member["role"] == "selected"}
                if roots and all((name, code) in database for code in roots):
                    return name
        return ""

    def _open_existing(self):
        if database := self._existing_import():
            self.open_database(database)

    def redraw(self):
        super().redraw()
        self.catalogue.clear()
        catalogue = self.state.get("catalogue", {})
        for version in catalogue.get("results", []):
            item = QtWidgets.QListWidgetItem(self._version_label(version), self.catalogue)
            item.setData(QtCore.Qt.ItemDataRole.UserRole, version)
            item.setCheckState(QtCore.Qt.CheckState.Unchecked)
        self.previous.setEnabled(self.state.get("page", 1) > 1)
        self.next.setEnabled(bool(catalogue.get("next")))
        self.selected.clear()
        for version_id, version in self.state.get("versions", {}).items():
            item = QtWidgets.QListWidgetItem(self._version_label(version), self.selected)
            item.setData(QtCore.Qt.ItemDataRole.UserRole, version_id)
        self.pending.clear()
        if self.pending_file.is_file():
            try:
                for entry in json.loads(self.pending_file.read_text()):
                    label = ", ".join(self._version_label(version) for version in entry["plan"]["versions"])
                    self.pending.addItem(label, entry)
            except (OSError, ValueError, KeyError) as error:
                self.message.setText(f"Unable to read pending exports. {error}")
        existing = self._existing_import()
        self.existing_button.setEnabled(bool(existing))
        self.publish_button.setEnabled(bool(self.state.get("prepared")))
        self.publish_button.setText("Publish a separate copy…" if existing else "Publish reviewed inventory")
