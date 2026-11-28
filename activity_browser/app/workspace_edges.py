"""Activity Browser reference-flow handoffs and regionalized results."""

from collections import defaultdict
from pathlib import Path

import bw2data as bd
from qtpy import QtCore, QtWidgets

from activity_browser import app
from activity_browser.app.workspace_previews import DESCRIPTIONS, PreviewPage, _facts, _text
from activity_browser.bwutils.calculation_setup import active_flags
from activity_browser.bwutils.lca_inputs import demand_as_product_ids
from activity_browser.bwutils.workspace_outputs import file_identity
from activity_browser.bwutils.workspace_providers import node_for_key


def _flow_label(key, amount):
    if key in app.metadata.keys:
        row = app.metadata.get_metadata([key], ["name", "product", "unit", "location"]).iloc[0]
        values = [str(value) for value in (row["product"], row["name"], row["unit"], row["location"])
                  if isinstance(value, str) and value]
        return f"{amount:g} · " + " · ".join(dict.fromkeys(values))
    try:
        node = node_for_key(key)
    except bd.errors.UnknownObject:
        return f"{amount:g} · Missing reference flow {key}"
    return f"{amount:g} · {node.get('reference product') or node.get('name')} · {node.get('unit', '')}"


class EdgesWorkspace(QtWidgets.QStackedWidget):
    def __init__(self, sample, jobs, publish_result):
        super().__init__()
        self.setObjectName("workspace-edges")
        self.jobs = jobs
        self.publish_result = publish_result
        self.sample = sample
        self.project = Path(bd.projects.dir)
        self.states = defaultdict(lambda: {"setup": None, "rows": [], "method": "", "result": None})
        self.version = None

        self.addWidget(sample)
        page = PreviewPage("edges", DESCRIPTIONS["edges"], "Run regionalized LCIA")
        page.setObjectName("workspace-edges-live")
        page.status.hide()
        self.addWidget(page)
        self.page = page
        self.setCurrentWidget(page)

        setup = page.panel("Regionalized assessment", stretch=2)
        self.source = _text("")
        self.source.setObjectName("edges-live-source")
        self.flows = QtWidgets.QListWidget()
        self.flows.setObjectName("edges-reference-flows")
        self.flows.setMaximumHeight(145)
        self.refresh = QtWidgets.QPushButton("Refresh from calculation setup")
        self.refresh.clicked.connect(self._refresh)
        self.methods = QtWidgets.QComboBox()
        self.methods.setObjectName("edges-method")
        self.methods.setEditable(True)
        self.methods.lineEdit().setPlaceholderText("Choose a method or enter a method JSON path")
        self.methods.setInsertPolicy(QtWidgets.QComboBox.InsertPolicy.NoInsert)
        self.methods.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.methods.currentTextChanged.connect(self._update_run)
        self.flows.itemChanged.connect(self._update_run)
        browse_method = QtWidgets.QPushButton("Browse method files")
        browse_method.clicked.connect(self._browse_method)
        _facts(setup, (("Source", self.source), ("Regionalized method", self.methods)))
        setup.addWidget(self.flows)
        setup.addWidget(self.refresh)
        setup.addWidget(browse_method)

        runtime = page.panel("Results", stretch=3)
        self.runtime_status = _text("")
        self.runtime_status.setObjectName("edges-runtime")
        self.runtime_status.hide()
        runtime.addWidget(self.runtime_status)
        self.message = _text("")
        self.message.setObjectName("edges-job-status")
        runtime.addWidget(self.message)

        self.results = QtWidgets.QComboBox()
        self.results.setObjectName("edges-result-demands")
        self.results.currentIndexChanged.connect(self._show_result)
        self.score = _text("")
        self.score.setObjectName("edges-score")
        self.coverage = _text("")
        self.coverage.setObjectName("edges-coverage")
        self.audit = QtWidgets.QTableWidget(0, 7)
        self.audit.setObjectName("edges-live-exchanges")
        self.audit.setHorizontalHeaderLabels(
            ("Exchange", "Consumer", "Location", "Match", "Amount", "Factor", "Impact")
        )
        self.audit.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.audit.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        _facts(runtime, (("Assessed demand", self.results), ("Score", self.score)))
        runtime.addWidget(self.coverage)
        runtime.addWidget(self.audit)

        page.primary_button.setObjectName("edges-run")
        page.primary_button.setToolTip("")
        page.primary_button.clicked.connect(self._run)
        self.cancel = QtWidgets.QPushButton("Cancel calculation")
        self.cancel.clicked.connect(lambda: self.jobs.cancel(self._job_key()))
        runtime.addWidget(self.cancel)
        self.jobs.changed.connect(self._update_run)
        self._redraw_inputs()
        self._redraw_results()

    @property
    def state(self):
        return self.states[self.project]

    def _job_key(self):
        return ("edges", self.project)

    def _browse_method(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Select an edges characterization method", filter="JSON (*.json)")
        if path:
            self.methods.setEditText(path)

    def check_runtime(self):
        if self.version or self.jobs.active(("edges", "probe")):
            return
        self.runtime_status.setText("Loading regionalized methods…")
        self.runtime_status.show()

        def checked(result, _):
            if result.get("cancelled"):
                return
            if "error" in result:
                self.runtime_status.setText(f"edges is unavailable in this installation. {result['error']}")
            else:
                self.version = result["version"]
                choice = self.methods.currentText()
                self.methods.clear()
                for label, pathname in result["methods"]:
                    self.methods.addItem(label, pathname)
                self.methods.setCurrentIndex(-1)
                self.methods.setEditText(choice)
                self.runtime_status.hide()
            self._update_run()

        self.jobs.start(("edges", "probe"), {"tool": "edges", "operation": "probe"}, checked)

    def set_project(self, project):
        self.state["method"] = self.methods.currentText()
        selected = {row["index"] for row in self._selected_rows()}
        for row in self.state["rows"]:
            row["selected"] = row["index"] in selected
        self.project = Path(project)
        self.setCurrentWidget(self.page)
        self._redraw_inputs()
        self.methods.setCurrentIndex(self.methods.findText(self.state["method"]))
        if self.methods.currentIndex() < 0:
            self.methods.setEditText(self.state["method"])
        self._redraw_results()

    def set_setup(self, setup_name, selected=None):
        self.setCurrentWidget(self.page)
        setup = bd.calculation_setups.get(setup_name)
        if setup is None:
            self.message.setText("The source calculation setup is no longer available.")
            return
        previous = self.state.get("result")
        rows = []
        for index, (demand, active) in enumerate(zip(setup.get("inv", []), active_flags(setup, "inv"))):
            if active and demand:
                label = f"Row {index + 1} · " + " + ".join(_flow_label(key, amount) for key, amount in demand.items())
                rows.append({"index": index, "label": label, "demand": dict(demand), "selected": selected is None or index in selected})
        self.state.update(setup=setup_name, rows=rows, result=previous)
        self._redraw_inputs()

    def _refresh(self):
        if self.state["setup"]:
            self.set_setup(self.state["setup"], {row["index"] for row in self._selected_rows()})

    def _redraw_inputs(self):
        self.flows.blockSignals(True)
        self.flows.clear()
        for row in self.state["rows"]:
            item = QtWidgets.QListWidgetItem(row["label"], self.flows)
            item.setToolTip(row["label"])
            item.setCheckState(QtCore.Qt.CheckState.Checked if row["selected"] else QtCore.Qt.CheckState.Unchecked)
        self.flows.blockSignals(False)
        setup = self.state["setup"]
        self.source.setText(f"{bd.projects.current} · {setup}" if setup else "Open a reference flow from an Activity Browser calculation setup.")
        self.refresh.setEnabled(bool(setup))
        self.message.setText("Calculating…" if self.jobs.active(self._job_key()) else "")
        self._update_run()

    def _selected_rows(self):
        return [
            row for row, item in zip(self.state["rows"], (self.flows.item(i) for i in range(self.flows.count())))
            if item.checkState() == QtCore.Qt.CheckState.Checked
        ]

    def _update_run(self):
        if not hasattr(self, "cancel"):
            return
        active = self.jobs.active(self._job_key())
        self.page.primary_button.setEnabled(
            not active and bool(self.version and self.methods.currentText().strip() and self._selected_rows())
        )
        self.cancel.setEnabled(active)

    def _run(self):
        rows = []
        for row in self._selected_rows():
            demand = defaultdict(float)
            try:
                for key, amount in row["demand"].items():
                    node = node_for_key(key)
                    products = getattr(node, "products", None)
                    if callable(products) and len(list(products() or ())) > 1:
                        raise ValueError("Select the reference product or waste of the multifunctional process.")
                    for node_id, value in demand_as_product_ids({node: amount}).items():
                        demand[node_id] += value
            except (bd.errors.UnknownObject, KeyError, ValueError) as error:
                self.message.setText(f"Row {row['index'] + 1} has an unresolved reference flow. Refresh or deselect it. {error}")
                return
            rows.append({
                "label": row["label"], "demand": list(demand.items()),
                "reference flows": list(row["demand"].items()),
            })
        method = self.methods.currentData() if self.methods.currentText() == self.methods.itemText(self.methods.currentIndex()) else None
        method = Path(method or self.methods.currentText().strip()).expanduser().absolute()
        if not method.is_file():
            self.message.setText("Choose a characterization method from the list or select a valid JSON file.")
            return
        request = {
            "tool": "edges", "operation": "run", "method": str(method),
            "method sha256": file_identity(method), "rows": rows,
        }
        project, project_name = self.project, bd.projects.current
        setup_name = self.state["setup"]

        def finished(result, _):
            error = result.get("error")
            if result.get("cancelled"):
                error = "Calculation canceled."
            if not error:
                self.states[project]["result"] = {**result, "method": str(method)}
                try:
                    self.publish_result(project, project_name, setup_name, request, self.states[project]["result"])
                except (OSError, ValueError) as failure:
                    error = f"Calculation completed. Could not save the result. {failure}"
            if project == self.project:
                self.message.setText(error or "Calculation complete.")
                if "results" in result:
                    self._redraw_results()

        self.message.setText("Calculating…")
        try:
            self.jobs.start(self._job_key(), request, finished, snapshot=True)
        except (OSError, ValueError) as error:
            self.message.setText(str(error))

    def open_result(self, result):
        self.setCurrentWidget(self.page)
        self.state["result"] = result
        self._redraw_results()

    def _redraw_results(self):
        result = self.state["result"]
        self.results.clear()
        if result:
            self.results.addItems([row["label"] for row in result["results"]])
        self._show_result(self.results.currentIndex())

    def _show_result(self, index):
        if index < 0:
            self.score.clear()
            self.coverage.clear()
            self.audit.setRowCount(0)
            return
        result = self.state["result"]["results"][index]
        self.score.setText(f"{result['score']:.10g} {result['unit']}".strip())
        audit = result["audit"]
        matched = sum(row[4] is not None for row in audit)
        self.coverage.setText(
            f"{matched:,} matched · {len(audit) - matched:,} unmatched"
            if matched else "No characterization factors applied"
        )
        self.audit.setRowCount(len(audit))
        for index, (flow, consumer, location, amount, cf, impact) in enumerate(audit):
            values = (flow, consumer, location, "Matched" if cf is not None else "Unmatched", amount, cf, impact)
            for column, value in enumerate(values):
                text = "—" if value is None else f"{value:.10g}" if isinstance(value, (float, int)) else str(value)
                self.audit.setItem(index, column, QtWidgets.QTableWidgetItem(text))
