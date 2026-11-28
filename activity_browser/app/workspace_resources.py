"""Links, version labels, and update checks for the tool workspaces."""

from dataclasses import dataclass
from importlib import metadata

from qtpy import QtCore, QtGui, QtWidgets

from activity_browser.bwutils.updates import check_workspace_update, display_version
from activity_browser.info import DISTRIBUTION_NAME


@dataclass(frozen=True)
class WorkspaceResources:
    repository: str
    documentation: str
    issue_url: str
    distribution: str | None
    reference_version: str

    def installed_version(self):
        if self.distribution is not None:
            try:
                return metadata.version(self.distribution)
            except metadata.PackageNotFoundError:
                pass
        return None


# Reference releases are snapshots from the projects' published distributions
# or tags. Preview workspaces can show them without a local install or a network call.
WORKSPACE_RESOURCES = {
    "Activity Browser": WorkspaceResources(
        "https://github.com/LCA-ActivityBrowser/activity-browser",
        "https://lca-activitybrowser.github.io/activity-browser/",
        "https://github.com/LCA-ActivityBrowser/activity-browser/issues",
        DISTRIBUTION_NAME,
        "Version unavailable",
    ),
    "Premise": WorkspaceResources(
        "https://github.com/polca/premise",
        "https://premise.readthedocs.io/en/latest/",
        "https://github.com/polca/premise/issues",
        "premise",
        "Published version 2.7.0",
    ),
    "SHRECC": WorkspaceResources(
        "https://git.list.lu/shrecc_project/SHRECC",
        "https://shrecc.readthedocs.io/en/latest/",
        "mailto:sabina.bednarova@list.lu?subject=SHRECC",
        "shrecc",
        "Published version 0.2.0",
    ),
    "Regioinvent": WorkspaceResources(
        "https://github.com/CIRAIG/Regioinvent",
        "https://github.com/CIRAIG/Regioinvent/blob/master/README.md#user-workflow",
        "https://github.com/CIRAIG/Regioinvent/issues",
        "regioinvent",
        "Published version 1.4.1",
    ),
    "edges": WorkspaceResources(
        "https://github.com/Laboratory-for-Energy-Systems-Analysis/edges",
        "https://edges.readthedocs.io/en/stable/",
        "https://github.com/Laboratory-for-Energy-Systems-Analysis/edges/issues",
        "edges",
        "Published version 1.5.0",
    ),
    "Pathways": WorkspaceResources(
        "https://github.com/polca/pathways",
        "https://pathways.readthedocs.io/en/latest/",
        "https://github.com/polca/pathways/issues",
        "pathways",
        "Source tag 1.0.4",
    ),
    "TRAILS": WorkspaceResources(
        "https://github.com/Laboratory-for-Energy-Systems-Analysis/trails",
        "https://trails.readthedocs.io/en/latest/",
        "https://github.com/Laboratory-for-Energy-Systems-Analysis/trails/issues",
        "trails-lca",
        "Published version 1.1.1",
    ),
    "BrightPath": WorkspaceResources(
        "https://github.com/romainsacchi/brightpath",
        "https://github.com/romainsacchi/brightpath/blob/main/docs/workflows/conversion.rst",
        "https://github.com/romainsacchi/brightpath/issues",
        "brightpath",
        "Published prerelease 1.0.0a17",
    ),
    "CLIC": WorkspaceResources(
        "https://github.com/romainsacchi/ab-plugin-clic",
        "https://clic.psi.ch/api/docs/",
        "https://github.com/romainsacchi/ab-plugin-clic/issues",
        "ab-plugin-clic",
        "Brightway JSON schema 1.2",
    ),
}


class _UpdateSignals(QtCore.QObject):
    finished = QtCore.Signal(object, object, bool)


class _WorkspaceUpdateCheck(QtCore.QRunnable):
    def __init__(self, key):
        super().__init__()
        self.key = key
        self.signals = _UpdateSignals()

    def run(self):
        try:
            release = check_workspace_update(*self.key)
        except Exception:
            self.signals.finished.emit(self.key, None, True)
        else:
            self.signals.finished.emit(self.key, release, False)


class WorkspaceResourcesBar(QtWidgets.QToolBar):
    def __init__(self, parent=None):
        super().__init__("Workspace resources", parent)
        self.setObjectName("workspace-resources")
        self.setAllowedAreas(QtCore.Qt.ToolBarArea.TopToolBarArea)
        self.setMovable(False)
        self.setFloatable(False)
        self.setStyleSheet("""
            #workspace-resources QToolButton {
                background: palette(base);
                border: 1px solid palette(midlight);
                border-radius: 6px;
                margin: 3px 2px;
                padding: 3px 9px;
            }
            #workspace-resources QToolButton:enabled:hover {
                border-color: palette(highlight);
            }
            #workspace-resources QToolButton:focus {
                border-color: palette(text);
            }
            #workspace-resources QToolButton:pressed {
                background: palette(midlight);
            }
            QToolButton#workspace-update-button:enabled {
                background: palette(highlight);
                color: palette(highlighted-text);
                border-color: palette(highlight);
            }
            QToolButton#workspace-update-button:enabled:hover,
            QToolButton#workspace-update-button:enabled:focus {
                border-color: palette(text);
            }
            QLabel#workspace-version {
                background: palette(alternate-base);
                border: 1px solid palette(midlight);
                border-radius: 6px;
                margin: 3px 2px;
                padding: 3px 7px;
            }
        """)
        self.repository = self._link("Repository")
        self.documentation = self._link("Documentation")
        self.report_issue = self._link("Report an issue")
        self.addSeparator()
        self.version = QtWidgets.QLabel(self)
        self.version.setObjectName("workspace-version")
        self.version.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.addWidget(self.version)
        self.update_release = self._link("Update available")
        self.widgetForAction(self.update_release).setObjectName("workspace-update-button")
        self.update_release.setEnabled(False)
        self._update_key = None
        self._update_results = {}
        self._update_workers = {}
        self._update_timer = QtCore.QTimer(self)
        self._update_timer.setInterval(60 * 60 * 1000)
        self._update_timer.timeout.connect(self._refresh_updates)

    def _link(self, label):
        action = self.addAction(label)
        action.triggered.connect(lambda: QtGui.QDesktopServices.openUrl(action.data()))
        return action

    def set_workspace(self, name):
        resources = WORKSPACE_RESOURCES.get(name)
        self._update_key = None
        self.setVisible(resources is not None)
        if resources is None:
            self._show_update(None, "")
            return
        for action, address in (
            (self.repository, resources.repository),
            (self.documentation, resources.documentation),
            (self.report_issue, resources.issue_url),
        ):
            action.setData(QtCore.QUrl(address))
            action.setToolTip(address)
        installed = resources.installed_version()
        label = resources.reference_version
        if installed is not None:
            version = display_version(installed) if name == "Activity Browser" else installed
            label = f"Installed version {version}"
        self.version.setText(label)
        if installed is None:
            self._show_update(None, "Installed library version unavailable.")
        elif not self._update_timer.isActive():
            self._show_update(None, "Automatic update checks are disabled.")
        else:
            self._check_updates((resources.distribution, installed))

    def set_update_checks_enabled(self, enabled):
        if enabled:
            self._update_timer.start()
        else:
            self._update_timer.stop()

    def _refresh_updates(self):
        self._update_results.clear()
        if self._update_key is not None:
            self._check_updates(self._update_key)

    def _check_updates(self, key):
        self._update_key = key
        if key in self._update_results:
            self._show_update(self._update_results[key], "No newer release found.")
            return
        self._show_update(None, "Checking for updates…")
        if key in self._update_workers:
            return
        worker = _WorkspaceUpdateCheck(key)
        self._update_workers[key] = worker
        worker.signals.finished.connect(
            self._update_finished, QtCore.Qt.ConnectionType.QueuedConnection
        )
        QtCore.QThreadPool.globalInstance().start(worker)

    def _update_finished(self, key, release, failed):
        self._update_workers.pop(key, None)
        if not failed:
            self._update_results[key] = release
        if key == self._update_key:
            message = (
                "Could not check for updates. Reopen the workspace to retry."
                if failed else "No newer release found."
            )
            self._show_update(release, message)

    def _show_update(self, release, message):
        self.update_release.setData(QtCore.QUrl(release.url) if release else QtCore.QUrl())
        self.update_release.setEnabled(release is not None)
        if release:
            _, installed = self._update_key
            message = (
                f"Version {release.version} is available. Installed version {installed}. "
                "Open release information."
            )
        self.update_release.setToolTip(message)
