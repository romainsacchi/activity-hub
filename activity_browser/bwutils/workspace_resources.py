"""Project links and version metadata shared by the workspace interfaces."""

from dataclasses import dataclass
from importlib import metadata

from activity_browser.info import DISTRIBUTION_NAME
from .clic_core import __version__ as clic_version


@dataclass(frozen=True)
class WorkspaceResources:
    repository: str
    documentation: str
    issue_url: str
    distribution: str | None
    reference_version: str
    bundled_version: str | None = None

    def installed_version(self):
        if self.bundled_version is not None:
            return self.bundled_version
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
        bundled_version=clic_version,
    ),
}
