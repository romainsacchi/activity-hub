"""Links and version labels for the tool workspaces."""

from dataclasses import dataclass
from importlib import metadata

from qtpy import QtCore, QtGui, QtWidgets

from activity_browser.bwutils.updates import display_version


@dataclass(frozen=True)
class WorkspaceResources:
    repository: str
    documentation: str
    distribution: str | None
    reference_version: str

    def version_label(self):
        if self.distribution is not None:
            try:
                installed = metadata.version(self.distribution)
            except metadata.PackageNotFoundError:
                pass
            else:
                if self.distribution == "activity-browser":
                    installed = display_version(installed)
                return f"Installed version {installed}"
        return self.reference_version


# Reference releases are snapshots from the projects' published distributions
# or tags. Preview workspaces can show them without a local install or a network call.
WORKSPACE_RESOURCES = {
    "Activity Browser": WorkspaceResources(
        "https://github.com/LCA-ActivityBrowser/activity-browser",
        "https://lca-activitybrowser.github.io/activity-browser/",
        "activity-browser",
        "Version unavailable",
    ),
    "Premise": WorkspaceResources(
        "https://github.com/polca/premise",
        "https://premise.readthedocs.io/en/latest/",
        "premise",
        "Published version 2.7.0",
    ),
    "SHRECC": WorkspaceResources(
        "https://git.list.lu/shrecc_project/SHRECC",
        "https://shrecc.readthedocs.io/en/latest/",
        "shrecc",
        "Published version 0.2.0",
    ),
    "Regioinvent": WorkspaceResources(
        "https://github.com/CIRAIG/Regioinvent",
        "https://github.com/CIRAIG/Regioinvent/blob/master/README.md#user-workflow",
        "regioinvent",
        "Published version 1.4.1",
    ),
    "edges": WorkspaceResources(
        "https://github.com/Laboratory-for-Energy-Systems-Analysis/edges",
        "https://edges.readthedocs.io/en/stable/",
        "edges",
        "Published version 1.5.0",
    ),
    "Pathways": WorkspaceResources(
        "https://github.com/polca/pathways",
        "https://pathways.readthedocs.io/en/latest/",
        "pathways",
        "Source tag 1.0.4",
    ),
    "TRAILS": WorkspaceResources(
        "https://github.com/Laboratory-for-Energy-Systems-Analysis/trails",
        "https://trails.readthedocs.io/en/latest/",
        "trails-lca",
        "Published version 1.1.1",
    ),
    "BrightPath": WorkspaceResources(
        "https://github.com/romainsacchi/brightpath",
        "https://github.com/romainsacchi/brightpath/blob/main/docs/workflows/conversion.rst",
        "brightpath",
        "Published prerelease 1.0.0a17",
    ),
    "CLIC": WorkspaceResources(
        "https://github.com/romainsacchi/ab-plugin-clic",
        "https://clic.psi.ch/api/docs/",
        "ab-plugin-clic",
        "Brightway JSON schema 1.2",
    ),
}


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
        self.addSeparator()
        self.version = QtWidgets.QLabel(self)
        self.version.setObjectName("workspace-version")
        self.version.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.addWidget(self.version)

    def _link(self, label):
        action = self.addAction(label)
        action.triggered.connect(lambda: QtGui.QDesktopServices.openUrl(action.data()))
        return action

    def set_workspace(self, name):
        resources = WORKSPACE_RESOURCES.get(name)
        self.setVisible(resources is not None)
        if resources is None:
            return
        self.repository.setData(QtCore.QUrl(resources.repository))
        self.repository.setToolTip(resources.repository)
        self.documentation.setData(QtCore.QUrl(resources.documentation))
        self.documentation.setToolTip(resources.documentation)
        self.version.setText(resources.version_label())
