import json
from pathlib import Path
from loguru import logger

from qtpy import QtCore, QtGui, QtWidgets

import bw2data as bd
from activity_browser import app
from activity_browser.app.workspace_previews import (
    DESCRIPTIONS,
    WORKSPACE_SECTIONS,
    HubReferenceFlow,
    HubWelcomePage,
    ProjectOutputsDock,
    SampleCalculationSetupPage,
    WorkspacePreviews,
)
from activity_browser.app.workspace_resources import WorkspaceResourcesBar
from activity_browser.app.workspace_clic import ClicWorkspace
from activity_browser.app.workspace_edges import EdgesWorkspace
from activity_browser.app.workspace_jobs import WorkspaceJobs
from activity_browser.app.workspace_packages import PathwaysWorkspace, TrailsWorkspace
from activity_browser.app.workspace_premise import PremiseWorkspace
from activity_browser.app.workspace_shrecc import ShreccWorkspace
from activity_browser.bwutils.workspace_providers import node_for_key
from activity_browser.ui import widgets
from activity_browser.ui.icons import qicons


class MainWindow(widgets.ABMainWindow):

    def __init__(self, parent=None):
        from activity_browser.app.menu_bar import MenuBar
        super().__init__(parent)

        self.setWindowTitle("Activity Hub")

        # Layout: extra items outside main layout
        self.menu_bar = MenuBar(self)
        self.setMenuBar(self.menu_bar)

        self.central_widget = widgets.ABCentralPagesWidget(self)
        self._workspace_stack = QtWidgets.QStackedWidget(self)
        self._workspace_stack.addWidget(self.central_widget)
        self.setCentralWidget(self._workspace_stack)

        for page_name, page_class in app.pages.base_pages.items():
            page_instance = page_class(parent=self.central_widget)
            self.central_widget.addPage(page_instance)
            self.menu_bar.view_menu.addAction(page_instance.toggleViewAction())

        self.menu_bar.view_menu.addSeparator()

        self._browser_layout = None
        self._hub_project = bd.projects.dir
        self._outputs = ProjectOutputsDock(
            self, self._open_output, self._hub_project, self._open_project_output
        )
        self._jobs = WorkspaceJobs(self)
        self._previews = WorkspacePreviews(self.open_trails_preview, self._outputs.stage_dataset)
        self._edges = EdgesWorkspace(self._previews.pages["edges"], self._jobs, self._outputs.save_result)
        self._tools = {
            "edges": self._edges,
            "CLIC": ClicWorkspace(self._jobs, self._outputs, self._open_database),
            "Premise": PremiseWorkspace(self._jobs, self._outputs, lambda setup: app.actions.CSOpen.run(setup),
                                        self._open_inventory_package),
            "TRAILS": TrailsWorkspace(self._jobs, self._outputs, self._open_inventory_package),
            "Pathways": PathwaysWorkspace(self._jobs, self._outputs, self._open_inventory_package),
            "SHRECC": ShreccWorkspace(self._jobs, self._outputs),
        }
        self._workspace_pages = {
            name: WorkspaceDisplay(tool, self._previews.pages[name])
            for name, tool in self._tools.items() if name != "edges"
        }
        self._workspace_pages["edges"] = self._edges
        self.addDockWidget(QtCore.Qt.DockWidgetArea.RightDockWidgetArea, self._outputs)
        self._outputs.hide()
        self._add_project_bar()
        self._workspace_resources = WorkspaceResourcesBar(self)
        self.addToolBarBreak(QtCore.Qt.ToolBarArea.TopToolBarArea)
        self.addToolBar(QtCore.Qt.ToolBarArea.TopToolBarArea, self._workspace_resources)
        self._workspace_resources.set_workspace("Activity Browser")
        self._add_workspace_sidebar()
        self.connect_signals()

    def _add_project_bar(self):
        bar = QtWidgets.QToolBar("Project context", self)
        bar.setObjectName("project-context")
        bar.setAllowedAreas(QtCore.Qt.ToolBarArea.TopToolBarArea)
        bar.setMovable(False)
        bar.setFloatable(False)
        bar.setStyleSheet("""
            #project-context QToolButton {
                background-color: palette(base);
                border: 1px solid palette(midlight);
                border-radius: 6px;
                padding: 3px 8px;
            }
            #project-context QToolButton:hover, #project-context QToolButton:checked {
                border-color: palette(highlight);
            }
            #project-context QToolButton:focus {
                border-color: palette(text);
            }
            #project-context QToolButton:pressed {
                background-color: palette(midlight);
            }
        """)
        contents = QtWidgets.QWidget(bar)
        contents.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Preferred)
        layout = QtWidgets.QHBoxLayout(contents)
        layout.setContentsMargins(9, 5, 9, 5)
        layout.setSpacing(8)
        logo = QtWidgets.QLabel(contents)
        logo.setPixmap(qicons.hub.pixmap(21, 21))
        layout.addWidget(logo)
        brand = QtWidgets.QLabel("Activity Hub", contents)
        font = brand.font()
        font.setBold(True)
        brand.setFont(font)
        layout.addWidget(brand)

        self._project_label = QtWidgets.QLabel(contents)
        self._project_label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self._project_label.setWordWrap(True)
        self._project_label.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred
        )
        self._project_label.setMinimumWidth(86)
        self._project_label.setMaximumWidth(190)
        self._project_label.setText(f"Project: {bd.projects.current}")
        self._project_label.setObjectName("hub-project")
        layout.addWidget(self._project_label, 1)
        self._reference_label = QtWidgets.QLabel(contents)
        self._reference_label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self._reference_label.setWordWrap(True)
        self._reference_label.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred
        )
        self._reference_label.setMinimumWidth(130)
        self._reference_label.setObjectName("hub-reference-flow")
        layout.addWidget(self._reference_label, 3)
        self.set_hub_reference(None)
        layout.addStretch(1)
        outputs = QtWidgets.QToolButton(contents)
        outputs.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextOnly)
        outputs.setDefaultAction(self._outputs.toggleViewAction())
        layout.addWidget(outputs)
        self._fullscreen_button = QtWidgets.QToolButton(contents)
        self._fullscreen_button.setObjectName("hub-fullscreen")
        self._fullscreen_button.clicked.connect(self._toggle_fullscreen)
        layout.addWidget(self._fullscreen_button)
        escape = QtGui.QShortcut(QtGui.QKeySequence(QtCore.Qt.Key.Key_Escape), self)
        escape.activated.connect(self.showNormal)
        escape.setEnabled(False)
        self._exit_fullscreen = escape
        self._sync_fullscreen_control()
        bar.addWidget(contents)
        self.addToolBar(QtCore.Qt.ToolBarArea.TopToolBarArea, bar)

    def _add_workspace_sidebar(self):
        sidebar = QtWidgets.QToolBar("Workspaces", self)
        sidebar.setObjectName("workspace-sidebar")
        sidebar.setAllowedAreas(QtCore.Qt.ToolBarArea.LeftToolBarArea)
        sidebar.setMovable(False)
        sidebar.setFloatable(False)
        sidebar.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        sidebar.setIconSize(QtCore.QSize(22, 22))
        sidebar.setStyleSheet("""
            QToolBar#workspace-sidebar {
                background-color: palette(window);
                border: none;
                border-right: 1px solid palette(midlight);
            }
            #workspace-sidebar QLabel {
                color: palette(window-text);
                font-weight: 600;
                padding: 3px 12px 2px;
            }
            #workspace-sidebar QToolButton {
                border: 1px solid transparent;
                border-left: 3px solid transparent;
                border-radius: 6px;
                margin: 0 5px;
                padding: 1px 7px;
            }
            #workspace-sidebar QToolButton:hover {
                background: palette(alternate-base);
            }
            #workspace-sidebar QToolButton:pressed {
                background: palette(midlight);
            }
            #workspace-sidebar QToolButton:checked {
                background: palette(base);
                border-left-color: palette(highlight);
                font-weight: 600;
            }
            #workspace-sidebar QToolButton:focus {
                border-color: palette(highlight);
            }
        """)
        self.addToolBar(QtCore.Qt.ToolBarArea.LeftToolBarArea, sidebar)

        group = QtGui.QActionGroup(sidebar)
        self._workspace_actions = {}
        self._hub_welcome = HubWelcomePage(
            self._open_workspace,
            self.open_sample_calculation_setup,
            project_name=bd.projects.current,
            project_menu=self.menu_bar.project_menu.open_menu,
            setups_menu=self.menu_bar.calculate_menu,
        )
        pages = {
            "Hub": self._hub_welcome,
            **self._previews.pages,
            **self._workspace_pages,
        }
        sections = ((None, (("Hub", "hub"),)), *WORKSPACE_SECTIONS)
        for title, workspaces in sections:
            if title is not None:
                sidebar.addWidget(QtWidgets.QLabel(title, sidebar))
            for name, icon_name in workspaces:
                page = pages.get(name)
                index = self._workspace_stack.addWidget(page) if page is not None else 0
                action = sidebar.addAction(getattr(qicons, icon_name), name)
                action.setData(index)
                action.setToolTip(DESCRIPTIONS[name])
                action.setCheckable(True)
                group.addAction(action)
                self._workspace_actions[name] = action
                button = sidebar.widgetForAction(action)
                button.setMinimumHeight(26)
                button.setSizePolicy(
                    QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed
                )
        self._workspace_actions["Activity Browser"].setChecked(True)
        buttons = [sidebar.widgetForAction(action) for action in self._workspace_actions.values()]
        width = max(button.sizeHint().width() for button in buttons)
        for button in buttons:
            button.setMinimumWidth(width)
        group.triggered.connect(self._show_workspace)

    def _show_workspace(self, action):
        is_browser = action is self._workspace_actions["Activity Browser"]
        if not is_browser and self._browser_layout is None:
            self._browser_layout = self.saveState()
            for pane in self.panes():
                pane.hide()
        elif is_browser and self._browser_layout is not None:
            show_outputs = not self._outputs.isHidden()
            self.restoreState(self._browser_layout)
            self._browser_layout = None
            self._outputs.setVisible(show_outputs)

        self._workspace_stack.setCurrentIndex(action.data())
        self._workspace_resources.set_workspace(action.text())
        if tool := self._tools.get(action.text()):
            tool.check_runtime()
        for menu in (
            self.menu_bar.database_menu,
            self.menu_bar.impact_categories_menu,
            self.menu_bar.calculate_menu,
            self.menu_bar.view_menu,
        ):
            menu.menuAction().setVisible(is_browser)

    def _open_workspace(self, name):
        action = self._workspace_actions[name]
        if not action.isChecked():
            action.trigger()

    def show_hub(self):
        self._open_workspace("Hub")

    def show_startup_window(self, *, check_updates=False):
        self._workspace_resources.set_update_checks_enabled(check_updates)
        self.show_hub()
        screen = QtGui.QGuiApplication.screenAt(QtGui.QCursor.pos()) or self.screen()
        if screen is not None:
            available = screen.availableGeometry()
            width = min(1440, available.width() * 9 // 10)
            height = min(960, available.height() * 9 // 10)
            geometry = QtCore.QRect(0, 0, width, height)
            geometry.moveCenter(available.center())
            self.setGeometry(geometry)
        self.show()

    def show_browser(self):
        """Open Activity Browser and return its existing pages."""
        self._open_workspace("Activity Browser")
        return self.central_widget

    def open_sample_calculation_setup(self):
        pages = self.show_browser()
        pages.addPage(SampleCalculationSetupPage(pages, self.set_hub_reference, self.open_edges_preview))

    def _open_output(self, workspace, title):
        if workspace == "Activity Browser":
            self.open_sample_calculation_setup()
        else:
            if workspace != "edges":
                self._workspace_pages[workspace].show_sample()
            else:
                self._edges.setCurrentWidget(self._edges.sample)
            self._open_workspace(workspace)
            self._previews.show_output(workspace, title)

    def _open_database(self, database):
        self.show_browser()
        app.actions.DatabaseOpen.run([database])

    def _open_project_output(self, output):
        try:
            if output.database:
                expected = output.provenance.get("Database identity")
                if not expected or bd.databases.get(output.database, {}).get("workspace_output_id") != expected:
                    raise ValueError("The original Brightway database is unavailable.")
                self._open_database(output.database)
            elif output.kind.endswith("package"):
                self._open_inventory_package(output.workspace, output.artifact)
            elif output.workspace == "edges":
                result = json.loads(Path(output.artifact).read_text(encoding="utf-8"))
                self._edges.open_result(result)
                self._open_workspace("edges")
            elif output.workspace in self._tools:
                result = json.loads(Path(output.artifact).read_text(encoding="utf-8"))
                self._tools[output.workspace].open_result(result)
                self._workspace_pages[output.workspace].show_live()
                self._open_workspace(output.workspace)
        except (OSError, ValueError, KeyError) as error:
            QtWidgets.QMessageBox.warning(self, "Project outputs", str(error))

    def set_hub_reference(self, flow: HubReferenceFlow | None):
        self._reference_label.setVisible(flow is not None)
        if flow is None:
            self._reference_label.clear()
            self._reference_label.setToolTip("")
            return
        sample = " (sample)" if flow.key is None else ""
        self._reference_label.setText(f"Reference flow: {flow.label}{sample}")
        self._reference_label.setToolTip(f"Calculation setup: {flow.setup}")

    def open_edges_preview(self, flow: HubReferenceFlow):
        self._previews.set_edges_input(flow)
        self._edges.setCurrentWidget(self._edges.sample)
        self._open_workspace("edges")

    def open_edges_setup(self, setup, rows=None):
        self._edges.set_setup(setup, rows)
        self._open_workspace("edges")

    def open_trails_preview(self, years):
        self._previews.set_trails_package(years)
        self._workspace_pages["TRAILS"].show_sample()
        self._open_workspace("TRAILS")

    def _open_inventory_package(self, workspace, path):
        self._workspace_pages[workspace].show_live()
        self._open_workspace(workspace)
        self._tools[workspace].load_package(path)

    def open_trails_reference(self, flow):
        try:
            node = node_for_key(flow.key)
            processor = node.get("processor")
            process = node_for_key(tuple(processor)) if processor else node
            selection = {
                "label": flow.label, "amount": flow.amount,
                "name": process.get("name", flow.name),
                "reference product": node.get("reference product") or flow.name,
                "location": node.get("location") or process.get("location") or "",
                "unit": node.get("unit") or flow.unit,
            }
        except (KeyError, ValueError, bd.errors.UnknownObject) as error:
            QtWidgets.QMessageBox.warning(self, "TRAILS reference flow", str(error))
            return
        self._workspace_pages["TRAILS"].show_live()
        self._tools["TRAILS"].set_reference(selection)
        self._open_workspace("TRAILS")

    def _toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QtCore.QEvent.Type.WindowStateChange:
            self._sync_fullscreen_control()

    def _sync_fullscreen_control(self):
        fullscreen = self.isFullScreen()
        label = "Exit full screen" if fullscreen else "Full screen"
        icon = (
            QtWidgets.QStyle.StandardPixmap.SP_TitleBarNormalButton
            if fullscreen
            else QtWidgets.QStyle.StandardPixmap.SP_TitleBarMaxButton
        )
        self._fullscreen_button.setIcon(self.style().standardIcon(icon))
        self._fullscreen_button.setToolTip(label)
        self._fullscreen_button.setAccessibleName(label)
        self._exit_fullscreen.setEnabled(fullscreen)

    def connect_signals(self):
        app.signals.project.changed.connect(self.sync)
        app.signals.settings.changed.connect(self.apply_settings)
        app.application.theme_changed.connect(self._refresh_workspace_styles)

    def _refresh_workspace_styles(self):
        # Qt caches palette colors in local stylesheets until widgets are repolished.
        for name in (
            "project-context", "workspace-sidebar", "workspace-resources",
            "hub-welcome-content", "hub-preview-content",
        ):
            for widget in self.findChildren(QtWidgets.QWidget, name):
                widget.setStyleSheet(widget.styleSheet())

    def sync(self):
        logger.log("SYNC", f"{self.__class__.__name__}: {id(self)}")
        workspace = next(name for name, action in self._workspace_actions.items() if action.isChecked())
        self.show_browser()
        if self._hub_project != bd.projects.dir:
            self._hub_project = bd.projects.dir
            self.set_hub_reference(None)
            self._previews.reset_handoffs()
            self._outputs.set_project(self._hub_project)
            for tool in self._tools.values():
                tool.set_project(self._hub_project)
        self.sync_panes()
        self.sync_pages()

        self._project_label.setText(f"Project: {bd.projects.current}")
        self._hub_welcome.set_project(bd.projects.current)
        self.setWindowTitle(f"Activity Hub - {bd.projects.current}")
        self.central_widget.setCurrentIndex(0)
        self._open_workspace(workspace)

    def closeEvent(self, event):
        if not self._jobs.active_runs():
            self._jobs.cancel_all(wait=True)
            super().closeEvent(event)
            return
        answer = QtWidgets.QMessageBox.question(
            self, "Quit Activity Hub?", "Stop the active workspace jobs and quit?",
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
            QtWidgets.QMessageBox.StandardButton.No,
        )
        if answer != QtWidgets.QMessageBox.StandardButton.Yes:
            event.ignore()
            return
        self._jobs.cancel_all(wait=True)
        super().closeEvent(event)
    
    def sync_panes(self):
        self.clearPanes()

        # Iterate through the base panes and add them
        panes = []
        for pane_name, pane_class in app.panes.base_panes.items():
            pane = pane_class(parent=self)
            panes.append(pane)
            self.addPane(pane)

            self.menu_bar.view_menu.addAction(pane.toggleViewAction())

            # Hide the dock widget if it is marked as hidden
            if pane_name not in app.settings["startup"]["shown_panes"]:
                pane.hide()

        # Tabify the dock widgets for better organization
        dws = [pane.getDockWidget() for pane in panes]
        for dw in dws:
            if dw == dws[0]:
                continue
            self.tabifyDockWidget(dws[0], dw)

        # Raise the first dock widget to the top
        dws[0].raise_()
    
    def sync_pages(self):
        """
        Synchronizes the central widget pages with the shown_pages setting.

        This method shows only those pages that are configured to be shown at startup.
        Pages are pre-initialized and just added/removed from tabs.
        """
        # Get shown pages from settings
        shown_pages = app.settings["startup"].get("shown_pages", [])

        # Remove all pages from tabs first
        for i in range(self.central_widget.count()):
            self.central_widget.closeTab(0)

        # Add only the pages that should be shown
        for page_name in shown_pages:
            if page_name in app.pages.base_pages:
                page = self.findChild(app.pages.base_pages[page_name])
                if page:
                    self.central_widget.addPage(page)

    def apply_settings(self, load=False):
        """Apply appearance settings; reopen BW dir if it changed; sync panes on load.

        Startup activates the configured project in ``app/__init__`` before UI
        listeners connect. On ``load=True`` we only :meth:`sync` panes — calling
        ``set_current`` again would re-emit ``project_changed`` and rebuild UI.
        """
        base_dir = Path(app.settings["startup"]["brightway_directory"])

        if Path(bd.projects._base_data_dir) != base_dir:
            bd.projects.change_base_directories(
                base_dir,
                project_name=app.settings["startup"]["startup_project"],
                update=False,
            )
            if not bd.projects.twofive:
                logger.warning(
                    f"Project: {bd.projects.current} is not yet BW25 compatible"
                )
                app.actions.ProjectSwitch.set_warning_bar()
        elif load:
            # Correct project already active (e.g. activated in app/__init__ before
            # signals); Brightway will not emit project_changed — build panes here.
            self.sync()

        # Apply color scheme settings
        if app.settings["appearance"]["theme"] == "dark":
            hint = QtCore.Qt.ColorScheme.Dark
        elif app.settings["appearance"]["theme"] == "light":
            hint = QtCore.Qt.ColorScheme.Light
        else:
            hint = QtCore.Qt.ColorScheme.Unknown

        app.application.apply_color_scheme(hint)

        # apply pane tab position
        position = app.settings["appearance"]["pane_tab_position"]
        if position == "top":
            qt_position = QtWidgets.QTabWidget.TabPosition.North
        elif position == "bottom":
            qt_position = QtWidgets.QTabWidget.TabPosition.South
        elif position == "left":
            qt_position = QtWidgets.QTabWidget.TabPosition.West
        elif position == "right":
            qt_position = QtWidgets.QTabWidget.TabPosition.East
        else:
            qt_position = QtWidgets.QTabWidget.TabPosition.South
        self.setTabPosition(QtCore.Qt.DockWidgetArea.AllDockWidgetAreas, qt_position)

    def dialog_on_exception(self, exception: Exception):
        QtWidgets.QMessageBox.critical(
            self,
            f"An error occurred: {type(exception).__name__}",
            f"An error occurred, check the logs for more information \n\n {str(exception)}",
            QtWidgets.QMessageBox.Ok,
        )


class WorkspaceDisplay(QtWidgets.QWidget):
    """Keep the example available alongside each working specialist page."""

    def __init__(self, live, sample):
        super().__init__()
        self.setObjectName(sample.objectName())
        sample.setObjectName(f"{sample.objectName()}-sample")
        live.setObjectName(f"{live.objectName()}-live")
        self._stack = QtWidgets.QStackedWidget(self)
        self._stack.addWidget(live)
        self._stack.addWidget(sample)
        self._toggle = QtWidgets.QPushButton(self)
        self._toggle.setObjectName("toggle-workspace-sample")
        self._toggle.clicked.connect(self._toggle_sample)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._toggle, alignment=QtCore.Qt.AlignmentFlag.AlignRight)
        layout.addWidget(self._stack, 1)
        self.show_live()

    def show_live(self):
        self._stack.setCurrentIndex(0)
        self._toggle.setText("View sample")

    def show_sample(self):
        self._stack.setCurrentIndex(1)
        self._toggle.setText("Return to workspace")

    def _toggle_sample(self):
        if self._stack.currentIndex():
            self.show_live()
        else:
            self.show_sample()

