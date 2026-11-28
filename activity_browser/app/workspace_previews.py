"""Sample content for the desktop workspace prototype."""

from dataclasses import dataclass
import json
from pathlib import Path

from qtpy import QtCore, QtWidgets

from activity_browser.ui import widgets
from activity_browser.ui.icons import qicons
from activity_browser.bwutils.workspace_outputs import ProjectOutput, file_identity, open_records, record_output, relink_output
from activity_browser.bwutils.workspace_packages import inspect_package


@dataclass(frozen=True)
class HubReferenceFlow:
    name: str
    amount: float
    unit: str
    setup: str
    location: str = ""
    key: tuple[str, str] | int | None = None

    @property
    def label(self):
        quantity = str(self.amount).removesuffix(".0")
        if self.unit:
            quantity = f"{quantity} {self.unit}"
        location = f" · {self.location}" if self.location else ""
        return f"{quantity} · {self.name}{location}"


@dataclass(frozen=True)
class PreviewOutput:
    title: str
    workspace: str
    kind: str
    version: str


SAMPLE_FLOW = HubReferenceFlow(
    "Electricity supply", 1, "kWh", "Swiss electricity baseline (sample)", "Switzerland"
)
SAMPLE_PACKAGE = "Electricity transition"
SAMPLE_PACKAGE_VERSION = "0.1"
SAMPLE_YEARS = (2030, 2040, 2050)
SAMPLE_CLIC_DATASET = "Photovoltaic module production"
SAMPLE_OUTPUTS = (
    PreviewOutput("Swiss electricity baseline", "Activity Browser", "Result", "1.0"),
    PreviewOutput("Water scarcity match audit", "edges", "Result", "1.0"),
    PreviewOutput(SAMPLE_PACKAGE, "Premise", "Scenario package", SAMPLE_PACKAGE_VERSION),
    PreviewOutput("Electricity supply over time", "TRAILS", "Result", "1.0"),
    PreviewOutput(SAMPLE_CLIC_DATASET, "CLIC", "External inventory", "1.2"),
    PreviewOutput("Swiss hourly electricity impacts", "SHRECC", "Result", "1.0"),
    PreviewOutput("European electricity scenario comparison", "Pathways", "Result", "1.0"),
)

WORKSPACE_SECTIONS = (
    ("Life-cycle modelling", (("Activity Browser", "ab"),)),
    ("Scenario modelling", (
        ("Premise", "premise"),
        ("SHRECC", "shrecc"),
        ("Regioinvent", "regioinvent"),
    )),
    ("Impact assessment", (
        ("edges", "edges"),
        ("Pathways", "pathways"),
        ("TRAILS", "trails"),
    )),
    ("Datasets", (("BrightPath", "brightpath"), ("CLIC", "clic"))),
)

DESCRIPTIONS = {
    "Hub": "Start here and choose a workspace.",
    "Activity Browser": "Build inventories and calculation setups, run an LCA, and explore "
                        "uncertainty with Monte Carlo and sensitivity analysis.",
    "Premise": "Build future background inventories and export scenario packages for TRAILS and Pathways.",
    "SHRECC": "Assess hourly electricity impacts or prepare annual and monthly electricity inventories.",
    "Regioinvent": "Preview how to regionalize an ecoinvent database with BACI trade data.",
    "edges": "Assess regional impacts for a Brightway reference flow and review the factors applied to its exchanges.",
    "Pathways": "Compare life cycle impacts across transition scenarios, regions, sectors, and years.",
    "TRAILS": "See when supply-chain emissions and impacts occur using a temporal inventory package.",
    "BrightPath": "Preview converting and validating foreground inventories for exchange between LCA tools.",
    "CLIC": "Find published inventories, review their exchange links, and import selected datasets into Brightway.",
}


def _text(text):
    label = QtWidgets.QLabel(text)
    label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def _facts(layout, rows):
    form = QtWidgets.QFormLayout()
    form.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
    form.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    for name, value in rows:
        form.addRow(name, _text(value) if isinstance(value, str) else value)
    layout.addLayout(form)


def _format_years(years):
    return ", ".join(str(year) for year in years)


def _table(columns, rows):
    table = QtWidgets.QTableWidget(len(rows), len(columns))
    table.setHorizontalHeaderLabels(columns)
    table.verticalHeader().hide()
    table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
    table.setAlternatingRowColors(True)
    table.setShowGrid(False)
    table.horizontalHeader().setDefaultAlignment(QtCore.Qt.AlignmentFlag.AlignLeft)
    table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
    for column in range(1, len(columns)):
        table.horizontalHeader().setSectionResizeMode(column, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
    for row, values in enumerate(rows):
        for column, value in enumerate(values):
            item = QtWidgets.QTableWidgetItem(value)
            item.setToolTip(value)
            if column == len(columns) - 1:
                item.setTextAlignment(
                    QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
                )
            table.setItem(row, column, item)
    table.setMaximumHeight(
        table.horizontalHeader().sizeHint().height()
        + table.verticalHeader().length()
        + table.horizontalScrollBar().sizeHint().height()
        + 2 * table.frameWidth()
    )
    return table


class PreviewPage(QtWidgets.QScrollArea):
    def __init__(self, name, description, action=None):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.setObjectName(f"workspace-{name.lower().replace(' ', '-')}")
        page = QtWidgets.QWidget()
        page.setObjectName("hub-preview-content")
        page.setStyleSheet("""
            #hub-preview-content { background-color: palette(window); }
            QFrame[previewPanel="true"] {
                background-color: palette(base);
                border: 1px solid palette(midlight);
                border-radius: 10px;
            }
            QLabel[panelHeading="true"] {
                border-bottom: 1px solid palette(midlight);
                padding-bottom: 5px;
            }
            QLabel#preview-status {
                background-color: palette(alternate-base);
                border: 1px solid palette(midlight);
                border-radius: 6px;
                padding: 2px 7px;
            }
            QPushButton {
                background: palette(alternate-base);
                border: 1px solid palette(midlight);
                border-radius: 6px;
                padding: 4px 10px;
            }
            QPushButton:enabled:hover {
                border-color: palette(highlight);
            }
            QPushButton:enabled:focus {
                border-color: palette(text);
            }
            QPushButton:enabled:pressed {
                background: palette(midlight);
            }
            QPushButton:disabled {
                background: palette(window);
            }
        """)
        layout = QtWidgets.QVBoxLayout(page)
        layout.setContentsMargins(26, 24, 26, 24)
        layout.setSpacing(12)

        title = _text(name)
        font = title.font()
        font.setPointSize(font.pointSize() + 9)
        font.setBold(True)
        title.setFont(font)
        heading = QtWidgets.QHBoxLayout()
        heading.addWidget(title, 1)
        self.primary_button = None
        if action:
            button = QtWidgets.QPushButton(action)
            button.setEnabled(False)
            button.setToolTip("Sample workspace")
            heading.addWidget(button)
            self.primary_button = button
        layout.addLayout(heading)
        layout.addWidget(_text(description))
        status = _text("Sample data")
        status.setObjectName("preview-status")
        layout.addWidget(status, alignment=QtCore.Qt.AlignmentFlag.AlignLeft)
        self.status = status

        self.columns = QtWidgets.QHBoxLayout()
        self.columns.setSpacing(16)
        layout.addLayout(self.columns)
        layout.addStretch(1)
        self.setWidget(page)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        columns = getattr(self, "columns", None)
        if columns is None:
            return
        direction = (
            QtWidgets.QBoxLayout.Direction.TopToBottom
            if self.viewport().width() < 600
            else QtWidgets.QBoxLayout.Direction.LeftToRight
        )
        if columns.direction() != direction:
            columns.setDirection(direction)

    def panel(self, title, stretch=1):
        group = QtWidgets.QFrame()
        group.setProperty("previewPanel", True)
        group.setAccessibleName(title)
        group.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
        layout = QtWidgets.QVBoxLayout(group)
        layout.setContentsMargins(16, 14, 16, 16)
        layout.setSpacing(12)
        heading = _text(title)
        heading.setProperty("panelHeading", True)
        font = heading.font()
        font.setBold(True)
        font.setPointSize(font.pointSize() + 1)
        heading.setFont(font)
        layout.addWidget(heading)
        self.columns.addWidget(group, stretch, QtCore.Qt.AlignmentFlag.AlignTop)
        return layout


class HubWelcomePage(QtWidgets.QScrollArea):
    def __init__(self, open_workspace, open_example, *, project_name, project_menu, setups_menu):
        super().__init__()
        self.setObjectName("workspace-hub")
        self.setWidgetResizable(True)
        self.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)

        contents = QtWidgets.QWidget()
        contents.setObjectName("hub-welcome-content")
        contents.setStyleSheet("""
            #hub-welcome-content {
                background-color: palette(window);
            }
            QFrame#hub-welcome-hero {
                background-color: palette(base);
                border: 1px solid palette(midlight);
                border-top: 2px solid palette(highlight);
                border-radius: 12px;
            }
            QFrame[welcomeCard="true"] {
                background-color: palette(base);
                border: 1px solid palette(midlight);
                border-radius: 10px;
            }
            QLabel[sectionHeading="true"] {
                border-bottom: 1px solid palette(midlight);
                padding-bottom: 5px;
            }
            QPushButton, QToolButton {
                background-color: palette(alternate-base);
                border: 1px solid palette(midlight);
                border-radius: 7px;
                padding: 7px 12px;
            }
            QPushButton[welcomePrimary="true"] {
                background-color: palette(highlight);
                color: palette(highlighted-text);
                border-color: palette(highlight);
                font-weight: 600;
            }
            QToolButton {
                padding-right: 22px;
            }
            QToolButton::menu-indicator {
                subcontrol-position: right center;
                right: 7px;
            }
            QPushButton:hover, QToolButton:hover {
                border-color: palette(highlight);
            }
            QPushButton[workspaceLink="true"] {
                padding: 3px 7px;
                font-weight: 600;
                text-align: left;
            }
            QPushButton:focus, QToolButton:focus {
                border-color: palette(text);
            }
            QPushButton:pressed, QToolButton:pressed {
                background-color: palette(midlight);
            }
            QPushButton[welcomePrimary="true"]:hover,
            QPushButton[welcomePrimary="true"]:focus {
                border-color: palette(text);
            }
            QPushButton[welcomePrimary="true"]:pressed {
                background-color: palette(link);
            }
        """)
        layout = QtWidgets.QVBoxLayout(contents)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(16)

        hero = QtWidgets.QFrame()
        hero.setObjectName("hub-welcome-hero")
        hero.setMaximumWidth(940)
        hero_layout = QtWidgets.QHBoxLayout(hero)
        hero_layout.setContentsMargins(22, 19, 22, 19)
        hero_layout.setSpacing(20)
        hero_copy = QtWidgets.QVBoxLayout()
        hero_copy.setSpacing(10)
        title = _text("Activity Hub")
        font = title.font()
        font.setPointSize(font.pointSize() + 12)
        font.setBold(True)
        title.setFont(font)
        hero_copy.addWidget(title)
        hero_copy.addWidget(_text(
            "Build inventories, model scenarios, and compare impacts in one Brightway project. "
            "Send a reference flow from Activity Browser to edges, or assess a Premise package in TRAILS or Pathways."
        ))
        self._hero_actions = QtWidgets.QHBoxLayout()
        self._hero_actions.setSpacing(8)
        browser = QtWidgets.QPushButton("Open Activity Browser")
        browser.setProperty("welcomePrimary", True)
        browser.clicked.connect(lambda: open_workspace("Activity Browser"))
        self._hero_actions.addWidget(browser, alignment=QtCore.Qt.AlignmentFlag.AlignLeft)
        example = QtWidgets.QPushButton("Open sample setup")
        example.setToolTip("Try sending a reference flow from Activity Browser to edges.")
        example.clicked.connect(open_example)
        self._hero_actions.addWidget(example, alignment=QtCore.Qt.AlignmentFlag.AlignLeft)
        self._hero_actions.addStretch()
        hero_copy.addLayout(self._hero_actions)
        hero_layout.addLayout(hero_copy, 1)
        self._hero_mark = QtWidgets.QLabel()
        self._hero_mark.setPixmap(qicons.hub.pixmap(138, 138))
        hero_layout.addWidget(self._hero_mark, alignment=QtCore.Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(hero)

        project = QtWidgets.QFrame()
        project.setProperty("welcomeCard", True)
        project.setMaximumWidth(940)
        self._project_row = QtWidgets.QHBoxLayout(project)
        self._project_row.setContentsMargins(14, 12, 14, 12)
        self._project_row.setSpacing(10)
        project_info = QtWidgets.QVBoxLayout()
        project_info.setSpacing(3)
        project_info.addWidget(self._heading("Brightway project"))
        self._active_project = _text("")
        self._active_project.setObjectName("hub-welcome-project-name")
        self._active_project.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred
        )
        self.set_project(project_name)
        project_info.addWidget(self._active_project)
        self._project_row.addLayout(project_info, 1)
        self._project_actions = QtWidgets.QHBoxLayout()
        self._project_actions.setSpacing(8)
        for label, menu in (("Switch project", project_menu), ("Calculation setups", setups_menu)):
            button = QtWidgets.QToolButton(project)
            button.setText(label)
            button.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextOnly)
            button.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
            button.setMenu(menu)
            self._project_actions.addWidget(button, alignment=QtCore.Qt.AlignmentFlag.AlignLeft)
        self._project_row.addLayout(self._project_actions)
        layout.addWidget(project)

        directory = QtWidgets.QWidget()
        directory.setObjectName("hub-workspace-directory")
        directory.setMaximumWidth(940)
        directory_layout = QtWidgets.QVBoxLayout(directory)
        directory_layout.setContentsMargins(0, 0, 0, 0)
        directory_layout.addWidget(self._heading("Explore workspaces"))
        self._directory_row = QtWidgets.QHBoxLayout()
        self._directory_row.setSpacing(10)
        for sections in (WORKSPACE_SECTIONS[:2], WORKSPACE_SECTIONS[2:]):
            column = QtWidgets.QVBoxLayout()
            column.setSpacing(10)
            for heading, workspaces in sections:
                card, card_layout = self._card(heading)
                for name, icon_name in workspaces:
                    button = QtWidgets.QPushButton(getattr(qicons, icon_name), name)
                    button.setProperty("workspaceLink", True)
                    button.setIconSize(QtCore.QSize(22, 22))
                    button.clicked.connect(lambda _checked=False, workspace=name: open_workspace(workspace))
                    card_layout.addWidget(button)
                    description = _text(DESCRIPTIONS[name])
                    description.setContentsMargins(8, 0, 8, 4)
                    card_layout.addWidget(description)
                column.addWidget(card)
            column.addStretch()
            self._directory_row.addLayout(column, 1)
        directory_layout.addLayout(self._directory_row)
        layout.addWidget(directory)

        layout.addStretch()
        self.setWidget(contents)

    def set_project(self, name):
        self._active_project.setText(name)
        self._active_project.setToolTip(name)

    @staticmethod
    def _heading(text):
        label = _text(text)
        font = label.font()
        font.setBold(True)
        font.setPointSize(font.pointSize() + 2)
        label.setFont(font)
        return label

    def _card(self, heading):
        card = QtWidgets.QFrame()
        card.setProperty("welcomeCard", True)
        layout = QtWidgets.QVBoxLayout(card)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(4)
        title = self._heading(heading)
        title.setProperty("sectionHeading", True)
        layout.addWidget(title)
        return card, layout

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.widget() is None:
            return
        width = self.viewport().width()
        self._hero_mark.setVisible(width >= 480)
        horizontal = QtWidgets.QBoxLayout.Direction.LeftToRight
        vertical = QtWidgets.QBoxLayout.Direction.TopToBottom
        direction = horizontal if width >= 570 else vertical
        self._directory_row.setDirection(horizontal if width >= 740 else vertical)
        self._hero_actions.setDirection(horizontal if width >= 440 else vertical)
        self._project_row.setDirection(direction)
        self._project_actions.setDirection(horizontal if width >= 390 else vertical)


class SampleCalculationSetupPage(widgets.ABAbstractPage):
    title = "Sample calculation setup"

    def __init__(self, parent, set_reference, open_edges):
        super().__init__(parent)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        page = PreviewPage(
            "Swiss electricity baseline",
            "A sample calculation setup for trying the workspace handoffs.",
            "Run calculation",
        )
        layout.addWidget(page)
        setup = page.panel("Calculation setup")
        _facts(setup, (
            ("Reference flow", SAMPLE_FLOW.label),
            ("Impact category", "Climate change"),
        ))
        select = QtWidgets.QPushButton("Set as hub reference flow")
        select.clicked.connect(lambda: set_reference(SAMPLE_FLOW))
        setup.addWidget(select, alignment=QtCore.Qt.AlignmentFlag.AlignLeft)
        handoff = QtWidgets.QPushButton("Open in edges")
        handoff.clicked.connect(lambda: open_edges(SAMPLE_FLOW))
        setup.addWidget(handoff, alignment=QtCore.Qt.AlignmentFlag.AlignLeft)
        setup.addStretch()
        result = page.panel("Baseline result")
        _facts(result, (
            ("Reference flow used", SAMPLE_FLOW.label),
            ("Climate change", "0.087 kg CO₂-eq."),
        ))
        result.addStretch()


class WorkspacePreviews:
    def __init__(self, open_trails, stage_dataset):
        self._output_widgets = {}
        self.pages = {
            "edges": self._edges(),
            "Premise": self._premise(open_trails),
            "TRAILS": self._trails(),
            "CLIC": self._clic(stage_dataset),
            "SHRECC": self._shrecc(),
            "Pathways": self._pathways(),
            "BrightPath": self._brightpath(),
            "Regioinvent": self._regioinvent(),
        }
        self.reset_handoffs()

    def reset_handoffs(self):
        self.set_edges_input(SAMPLE_FLOW)
        self.trails_source.setText(f"{SAMPLE_PACKAGE} · sample package")
        self._set_trails_years(SAMPLE_YEARS)

    def set_edges_input(self, flow):
        self.edges_flow.setText(flow.label)
        self.edges_source.setText(f"Activity Browser · {flow.setup}")
        self.edges_flow.setToolTip(f"Brightway key: {flow.key}" if flow.key is not None else "")

    def set_trails_package(self, years):
        self.trails_source.setText(f"Premise · {SAMPLE_PACKAGE} · v{SAMPLE_PACKAGE_VERSION}")
        self._set_trails_years(years)

    def _set_trails_years(self, years):
        self.trails_years.setText(_format_years(years))
        previous_year = self.trails_start_year.currentText()
        self.trails_start_year.clear()
        self.trails_start_year.addItems([str(year) for year in years])
        self.trails_start_year.setCurrentText(previous_year)

    def show_output(self, workspace, title):
        target = self._output_widgets[workspace]
        if workspace == "CLIC":
            matches = target.findItems(title, QtCore.Qt.MatchFlag.MatchExactly)
            if matches:
                item = matches[0]
                if item.isHidden():
                    self._clic_search.clear()
                target.setCurrentItem(item)
                target.scrollToItem(item)
        target.setFocus()

    def _brightpath(self):
        page = PreviewPage("BrightPath", DESCRIPTIONS["BrightPath"], "Convert inventory")
        _facts(page.panel("Conversion setup"), (
            ("Source inventory", "Electricity foreground.xlsx"),
            ("Source format", "Brightway Excel"),
            ("Target format", "SimaPro CSV"),
            ("Background", "ecoinvent 3.12 cut-off"),
        ))
        _facts(page.panel("Output to review"), (
            ("Converted file", "Electricity foreground.csv"),
            ("Validation", "Review flow mappings, units, and background links before exporting."),
        ))
        return page

    def _regioinvent(self):
        page = PreviewPage("Regioinvent", DESCRIPTIONS["Regioinvent"], "Build regionalized inventory")
        _facts(page.panel("Regionalization setup"), (
            ("Project database", "ecoinvent 3.12 cut-off"),
            ("Trade data", "BACI trade database"),
            ("Trade coverage cutoff", "75%"),
        ))
        _facts(page.panel("Brightway outputs"), (
            ("Inventories", "Spatialized ecoinvent and a trade-linked Regioinvent database"),
            ("Impact assessment", "Regionalized impact categories for spatialized elementary flows"),
        ))
        return page

    def _edges(self):
        page = PreviewPage("edges", DESCRIPTIONS["edges"], "Run regionalized LCIA")
        setup = page.panel("Method setup", stretch=2)
        self.edges_flow = _text("")
        self.edges_flow.setObjectName("edges-input-flow")
        self.edges_source = _text("")
        self.edges_source.setObjectName("edges-input-source")
        _facts(setup, (
            ("Reference flow", self.edges_flow),
            ("Source setup", self.edges_source),
            ("Impact category", "AWARE 2.0 · Country · All water use · Yearly"),
        ))
        setup.addStretch()

        result = page.panel("Water scarcity", stretch=3)
        _facts(result, (
            ("Score", "0.042 m³ deprived water-eq."),
            ("Reference flow used", SAMPLE_FLOW.label),
        ))
        exchanges = _table(("Exchange", "Match", "Impact"), (
            ("Water, river", "Direct", "0.032"),
            ("Water, groundwater", "Geographic fallback", "0.010"),
            ("Water, unspecified", "Unmatched", "—"),
        ))
        exchanges.setObjectName("edges-exchanges")
        match_filter = QtWidgets.QComboBox()
        match_filter.setObjectName("edges-match-filter")
        match_filter.addItems(("All exchanges", "Direct", "Geographic fallback", "Unmatched"))
        _facts(result, (("Match status", match_filter),))
        summary = _text("")
        result.addWidget(summary)
        details = _text("")
        explanations = (
            "Water, river · Thermal generation in CH · 0.004 m³ × CH factor of 8",
            "Water, groundwater · Fuel production in RER · 0.002 m³ × aggregate factor of 5",
            "Water, unspecified · Upstream supplier · No characterization factor assigned",
        )
        exchanges.currentCellChanged.connect(
            lambda row, *_: details.setText(explanations[row] if row >= 0 else "")
        )

        def filter_matches(match):
            visible_rows = []
            for row in range(exchanges.rowCount()):
                shown = match == "All exchanges" or exchanges.item(row, 1).text() == match
                exchanges.setRowHidden(row, not shown)
                if shown:
                    visible_rows.append(row)
            if not visible_rows:
                exchanges.setCurrentCell(-1, -1)
            elif exchanges.currentRow() not in visible_rows:
                exchanges.selectRow(visible_rows[0])
            summary.setText(f"{len(visible_rows)} of {exchanges.rowCount()} sample exchanges")

        match_filter.currentTextChanged.connect(filter_matches)
        exchanges.selectRow(0)
        filter_matches(match_filter.currentText())
        result.addWidget(exchanges)
        result.addWidget(details)
        result.addStretch()
        self._output_widgets["edges"] = exchanges
        return page

    def _premise(self, open_trails):
        page = PreviewPage("Premise", DESCRIPTIONS["Premise"], "Build scenario")
        setup = page.panel("Scenario setup")
        _facts(setup, (
            ("Baseline", "Sample background inventory"),
            ("IAM model and pathway", "REMIND · SSP2–Base"),
        ))
        year_controls = QtWidgets.QHBoxLayout()
        year_choices = []
        for year in SAMPLE_YEARS:
            choice = QtWidgets.QCheckBox(str(year))
            choice.setChecked(True)
            year_controls.addWidget(choice)
            year_choices.append(choice)
        year_controls.addStretch(1)
        setup.addWidget(_text("Inventory years"))
        setup.addLayout(year_controls)
        setup.addStretch()
        package = page.panel("Output package")
        inventory_years = _text("")
        _facts(package, (
            ("Package", SAMPLE_PACKAGE),
            ("Version", SAMPLE_PACKAGE_VERSION),
            ("Inventory years", inventory_years),
        ))
        handoff = QtWidgets.QPushButton("Open in TRAILS")
        package.addWidget(handoff, alignment=QtCore.Qt.AlignmentFlag.AlignLeft)

        def selected_years():
            return tuple(year for year, choice in zip(SAMPLE_YEARS, year_choices) if choice.isChecked())

        def update_package():
            years = selected_years()
            inventory_years.setText(_format_years(years) or "Choose at least one year")
            handoff.setEnabled(bool(years))

        for choice in year_choices:
            choice.toggled.connect(update_package)
        handoff.clicked.connect(lambda: open_trails(selected_years()))
        update_package()
        package.addStretch()
        self._output_widgets["Premise"] = handoff
        return page

    def _trails(self):
        page = PreviewPage("TRAILS", DESCRIPTIONS["TRAILS"], "Run temporal LCA")
        setup = page.panel("Temporal setup")
        self.trails_source = _text("")
        self.trails_source.setObjectName("trails-input-package")
        self.trails_years = _text("")
        self.trails_years.setObjectName("trails-input-years")
        self.trails_start_year = QtWidgets.QComboBox()
        self.trails_start_year.setObjectName("trails-start-year")
        _facts(setup, (
            ("Scenario package", self.trails_source),
            ("Inventory years", self.trails_years),
            ("Start year", self.trails_start_year),
        ))
        setup.addStretch()
        result = page.panel("Climate impact by year")
        _facts(result, (
            ("Reference flow used", SAMPLE_FLOW.label),
            ("Sample result start year", "2030"),
        ))
        impacts = ((2030, 0.061), (2031, 0.019), (2032, 0.004))
        years, values = zip(*impacts)
        chart = widgets.ABPlot()
        chart.setObjectName("trails-impact-chart")
        chart.setAccessibleName("Sample climate impact by year")
        chart.setMinimumHeight(170)
        chart.setMaximumHeight(240)
        chart.ax.bar(years, values, width=0.55, color=chart.series_color(0))
        chart.ax.set_xticks(years)
        chart.ax.set_xlabel("Year")
        chart.ax.set_ylabel("kg CO₂-eq.")
        chart.ax.set_ylim(bottom=0)
        chart.finish_plot()
        result.addWidget(chart, 1)
        table = _table(
            ("Year", "Impact (kg CO₂-eq.)"),
            [(str(year), f"{impact:.3f}") for year, impact in impacts],
        )
        result.addWidget(table)
        result.addStretch()
        self._output_widgets["TRAILS"] = table
        return page

    def _clic(self, stage_dataset):
        page = PreviewPage("CLIC", DESCRIPTIONS["CLIC"], "Fetch dataset")
        catalog = page.panel("Dataset catalog")
        search = QtWidgets.QLineEdit()
        search.setObjectName("clic-query")
        search.setPlaceholderText("Search sample datasets")
        search.setAccessibleName("Search CLIC datasets")
        search.setClearButtonEnabled(True)
        catalog.addWidget(search)
        self._clic_search = search
        listings = QtWidgets.QListWidget()
        listings.setObjectName("clic-catalog")
        datasets = (
            (SAMPLE_CLIC_DATASET, "1.2", "Photovoltaic module, 1 m²"),
            ("Wind turbine manufacturing", "0.9", "Onshore wind turbine, 1 unit"),
            ("Lithium-ion battery production", "1.0", "Battery pack, 1 kWh capacity"),
        )
        listings.addItems([row[0] for row in datasets])
        catalog.addWidget(listings, 1)
        empty_search = _text("No sample datasets match this search.")
        empty_search.hide()
        catalog.addWidget(empty_search)
        self._output_widgets["CLIC"] = listings

        preview = page.panel("Dataset preview")
        version = _text("")
        product = _text("")
        _facts(preview, (
            ("Version", version),
            ("Reference product", product),
            ("Provenance", "Illustrative CLIC catalog record"),
            ("Dependencies", "Review the linked background inventory"),
        ))
        stage = QtWidgets.QPushButton("Stage sample dataset")
        stage.setToolTip("Add this sample record to Project outputs")
        preview.addWidget(stage, alignment=QtCore.Qt.AlignmentFlag.AlignLeft)
        preview.addStretch()

        def show_record(row):
            version.setText(datasets[row][1] if row >= 0 else "—")
            product.setText(datasets[row][2] if row >= 0 else "—")
            stage.setEnabled(row >= 0)

        def stage_selected():
            row = listings.currentRow()
            if row >= 0:
                name, revision, _ = datasets[row]
                stage_dataset(name, revision)

        def filter_catalog(query):
            visible = []
            for row in range(listings.count()):
                item = listings.item(row)
                matches = query.strip().casefold() in item.text().casefold()
                item.setHidden(not matches)
                if matches:
                    visible.append(row)
            if listings.currentRow() not in visible:
                listings.setCurrentRow(visible[0] if visible else -1)
            empty_search.setVisible(not visible)

        search.textChanged.connect(filter_catalog)
        listings.currentRowChanged.connect(show_record)
        stage.clicked.connect(stage_selected)
        listings.setCurrentRow(0)
        return page

    def _shrecc(self):
        page = PreviewPage("SHRECC", DESCRIPTIONS["SHRECC"], "Run hourly LCIA")
        setup = page.panel("Electricity consumption setup")
        _facts(setup, (
            ("Country", "Switzerland"),
            ("Sample day", "21 June 2024 (UTC)"),
            ("Data source", "Energy-Charts · historical"),
            ("Impact category", "Climate change"),
        ))
        result = page.panel("Hourly climate impact")
        result.addWidget(_text("Impact intensity per kWh of electricity consumed"))
        hours = _table(("Hour (UTC)", "g CO₂-eq./kWh"), (
            ("08:00", "104"),
            ("12:00", "71"),
            ("18:00", "132"),
        ))
        result.addWidget(hours)
        self._output_widgets["SHRECC"] = hours
        return page

    def _pathways(self):
        page = PreviewPage("Pathways", DESCRIPTIONS["Pathways"], "Run scenario assessment")
        setup = page.panel("Scenario setup")
        _facts(setup, (
            ("Datapackage", "Premise · European electricity pathways"),
            ("Region", "Europe"),
            ("Sector", "Electricity"),
            ("Years", _format_years(SAMPLE_YEARS)),
            ("Impact category", "Climate change"),
        ))
        result = page.panel("Scenario comparison")
        result.addWidget(_text("Annual sector impacts in Mt CO₂-eq."))
        comparison = _table(("Year", "Baseline", "Accelerated transition"), (
            ("2030", "190", "156"),
            ("2040", "150", "94"),
            ("2050", "112", "53"),
        ))
        result.addWidget(comparison)
        self._output_widgets["Pathways"] = comparison
        return page


class ProjectOutputsDock(QtWidgets.QDockWidget):
    def __init__(self, parent, open_output, project, open_project_output=None):
        super().__init__("Project outputs", parent)
        self.setObjectName("project-outputs")
        self.setAllowedAreas(QtCore.Qt.DockWidgetArea.RightDockWidgetArea)
        self.setFeatures(QtWidgets.QDockWidget.DockWidgetFeature.DockWidgetClosable)
        contents = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(contents)
        self._outputs = QtWidgets.QListWidget()
        self._outputs.setObjectName("project-outputs-list")
        self._outputs.setAlternatingRowColors(True)
        self._outputs.setSpacing(3)
        layout.addWidget(self._outputs, 1)
        self._staged_by_project = {}

        source, kind, version, provenance = _text(""), _text(""), _text(""), _text("")
        details = QtWidgets.QPlainTextEdit()
        details.setReadOnly(True)
        details.setMaximumHeight(125)
        _facts(layout, (("Source", source), ("Type", kind), ("Version", version)))
        layout.addWidget(provenance)
        layout.addWidget(details)
        open_button = QtWidgets.QPushButton("Open output")
        layout.addWidget(open_button)
        relink = QtWidgets.QPushButton("Relink original file")
        layout.addWidget(relink)
        register = QtWidgets.QPushButton("Register as a separate output")
        layout.addWidget(register)

        def show_details(item):
            output = self._record(item)
            real = isinstance(output, ProjectOutput)
            missing = real and output.missing
            open_button.setEnabled(output is not None and not missing)
            relink.setVisible(bool(missing))
            register.setVisible(bool(real and output.artifact))
            source.setText(output.workspace if output else "")
            kind.setText(output.kind if output else "")
            version.setText(output.version if output else "")
            provenance.setText(
                f"Project: {output.project}" + (" · Original file missing" if missing else "")
                if real else ""
            )
            details.setVisible(real)
            if real:
                details.setPlainText(json.dumps({
                    "Output": output.artifact or output.database,
                    **output.provenance,
                }, ensure_ascii=False, indent=2))

        def open_selected():
            output = self._record(self._outputs.currentItem())
            if isinstance(output, ProjectOutput):
                if not output.missing and open_project_output:
                    try:
                        if output.artifact and file_identity(output.artifact) != output.digest:
                            raise ValueError("The file at this location no longer matches the saved output.")
                        open_project_output(output)
                    except (OSError, ValueError) as error:
                        QtWidgets.QMessageBox.warning(self, "Project outputs", str(error))
            elif output:
                open_output(output.workspace, output.title)

        def locate_file(keep_identity):
            output = self._record(self._outputs.currentItem())
            if not isinstance(output, ProjectOutput):
                return
            path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Locate workspace output")
            if not path:
                return
            try:
                if keep_identity:
                    saved = relink_output(self._project, output, path)
                else:
                    if output.kind.endswith("package"):
                        if inspect_package(path)["kind"] != output.workspace:
                            raise ValueError(f"Select a package for {output.workspace}.")
                    else:
                        contents = json.loads(Path(path).read_text(encoding="utf-8"))
                        field = "results" if output.workspace == "edges" else "tables"
                        if not isinstance(contents, dict) or not isinstance(contents.get(field), list):
                            raise ValueError(f"Select a readable {output.workspace} result file.")
                    saved = record_output(
                        self._project, title=Path(path).stem, workspace=output.workspace,
                        kind=output.kind, project_name=output.project, version="External",
                        provenance={"Registration": "External file"}, artifact=path,
                    )
            except (OSError, ValueError) as error:
                QtWidgets.QMessageBox.warning(self, "Project outputs", str(error))
                return
            self.set_project(self._project, saved.record_id)
            if keep_identity:
                open_selected()

        self._outputs.currentItemChanged.connect(show_details)
        self._outputs.itemActivated.connect(open_selected)
        open_button.clicked.connect(open_selected)
        relink.clicked.connect(lambda: locate_file(True))
        register.clicked.connect(lambda: locate_file(False))
        self.setWidget(contents)
        self.set_project(project)
        self.visibilityChanged.connect(self._refresh_visible)

    @staticmethod
    def _record(item):
        return item.data(QtCore.Qt.ItemDataRole.UserRole) if item is not None else None

    def _append(self, output):
        item = QtWidgets.QListWidgetItem(output.title)
        item.setToolTip(f"{output.workspace} · {output.kind} · v{output.version}")
        if isinstance(output, ProjectOutput) and output.missing:
            item.setText(f"{output.title} · Missing file")
        item.setData(QtCore.Qt.ItemDataRole.UserRole, output)
        self._outputs.addItem(item)
        return item

    def set_project(self, project, select=None):
        self._project = project
        self._outputs.clear()
        for output in open_records(project):
            item = self._append(output)
            if output.record_id == select:
                self._outputs.setCurrentItem(item)
        for output in (*SAMPLE_OUTPUTS, *self._staged_by_project.get(project, ())):
            self._append(output)
        if self._outputs.currentRow() < 0:
            self._outputs.setCurrentRow(0)

    def _refresh_visible(self, visible):
        if visible:
            record = self._record(self._outputs.currentItem())
            if isinstance(record, ProjectOutput):
                self.set_project(self._project, record.record_id)

    def add_project_output(self, project, **fields):
        saved = record_output(project, **fields)
        if Path(project) == Path(self._project):
            self.set_project(self._project, saved.record_id)
        return saved

    def save_result(self, project, project_name, setup, request, result):
        return self.add_project_output(
            project, project_name=project_name, title=f"{setup or 'Regionalized assessment'} · edges",
            workspace="edges", kind="Result", version=result["version"], result=result,
            provenance={"Calculation setup": setup, "Method": request["method"],
                        "Method SHA-256": request["method sha256"], "Demands": request["rows"]},
        )

    def stage_dataset(self, title, version):
        output = PreviewOutput(title, "CLIC", "External inventory", version)
        matches = self._outputs.findItems(title, QtCore.Qt.MatchFlag.MatchExactly)
        item = next((item for item in matches if self._record(item) == output), None)
        if item is None:
            self._staged_by_project.setdefault(self._project, []).append(output)
            item = self._append(output)
        self._outputs.setCurrentItem(item)
        self._outputs.scrollToItem(item)
        self.show()
