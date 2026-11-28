"""Activity Browser and workspace release checks (no Qt)."""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, replace
from platform import python_version
from typing import Literal

from packaging.specifiers import SpecifierSet
from packaging.tags import sys_tags
from packaging.utils import canonicalize_name, parse_sdist_filename, parse_wheel_filename
from packaging.version import InvalidVersion, Version

from activity_browser.info import DISTRIBUTION_NAME

InstallChannel = Literal["pip", "conda", "stand-alone"]
STAND_ALONE_SUFFIX = "-stand-alone"
GITHUB_RELEASES_PAGE = (
    "https://github.com/LCA-ActivityBrowser/activity-browser/releases"
)
GITHUB_RELEASES_API = (
    "https://api.github.com/repos/LCA-ActivityBrowser/activity-browser/releases"
)
HUB_RELEASES_PAGE = "https://github.com/romainsacchi/activity-hub/releases"
HUB_RELEASES_API = "https://api.github.com/repos/romainsacchi/activity-hub/releases"
_DOCS = (
    "https://lca-activitybrowser.github.io/activity-browser/"
    "getting-started/installation.html"
)
_FETCH_ERROR = "Could not fetch latest Activity Browser version"

# Registry channels: URL, docs anchor, upgrade command, latest-version extractor.
_REGISTRY = {
    "pip": (
        "https://pypi.org/pypi/activity-browser/json",
        f"{_DOCS}#installing-from-pypi",
        "pip install --upgrade activity-browser",
        lambda data: data["info"]["version"],
    ),
    "conda": (
        "https://api.anaconda.org/package/lca/activity-browser",
        f"{_DOCS}#installing-from-anaconda",
        "conda update -c conda-forge -c lca -c cmutel lca::activity-browser",
        lambda data: data["latest_version"],
    ),
}


@dataclass(frozen=True)
class UpdateCheckResult:
    channel: InstallChannel
    current_display: str
    current_base: str
    latest_display: str | None = None
    latest_base: str | None = None
    update_available: bool = False
    upgrade_command: str | None = None
    release_page_url: str | None = None
    docs_url: str | None = None
    error: str | None = None
    application_name: str = "Activity Browser"


@dataclass(frozen=True)
class WorkspaceRelease:
    version: str
    url: str


def detect_install_channel() -> InstallChannel:
    if getattr(sys, "frozen", False):
        return "stand-alone"
    if os.environ.get("CONDA_DEFAULT_ENV"):
        return "conda"
    return "pip"


def normalize_base_version(version: str) -> str:
    """Comparable AB version (strips a trailing ``-stand-alone`` tag/display suffix)."""
    text = (version or "").strip()
    if text.endswith(STAND_ALONE_SUFFIX):
        return text[: -len(STAND_ALONE_SUFFIX)]
    return text


def display_version(version: str, *, stand_alone: bool | None = None) -> str:
    """AB version for UI/terminal; appends ``-stand-alone`` for frozen installs."""
    base = normalize_base_version(version)
    if stand_alone if stand_alone is not None else getattr(sys, "frozen", False):
        return f"{base}{STAND_ALONE_SUFFIX}"
    return base


def _parse(version: str) -> Version | None:
    try:
        return Version(normalize_base_version(version))
    except InvalidVersion:
        return None


def should_show_auto_prompt(
    result: UpdateCheckResult,
    *,
    skipped_version: str | None,
    snoozed: bool,
) -> bool:
    if snoozed or not result.update_available or not result.latest_base:
        return False
    if not skipped_version:
        return True
    skipped, latest = _parse(skipped_version), _parse(result.latest_base)
    # Fail closed: corrupt skip/latest must not re-open the automatic GUI prompt.
    if skipped is None or latest is None:
        return False
    return latest > skipped

def check_for_updates(
    *,
    current_version: str,
    channel: InstallChannel | None = None,
    timeout: float = 10.0,
    for_hub: bool = False,
) -> UpdateCheckResult:
    channel = channel or detect_install_channel()
    current_base = normalize_base_version(current_version)
    current_display = display_version(
        current_version, stand_alone=(channel == "stand-alone")
    )
    docs = (
        _REGISTRY[channel][1]
        if channel in _REGISTRY
        else f"{_DOCS}#stand-alone-installers"
    )
    base = UpdateCheckResult(
        channel=channel,
        current_display=current_display,
        current_base=current_base,
        docs_url=None if for_hub else docs,
        application_name="Activity Hub" if for_hub else "Activity Browser",
    )
    if current_base == "0.0.0":
        return base

    try:
        if for_hub or channel == "stand-alone":
            return _check_github_releases(base, timeout, for_hub=for_hub)
        return _check_registry(base, timeout)
    except Exception as exc:  # noqa: BLE001 — soft failure for startup/UI
        return replace(base, error=str(exc) or "Could not fetch latest version")


def _check_registry(base: UpdateCheckResult, timeout: float) -> UpdateCheckResult:
    import requests

    url, docs, command, pick_latest = _REGISTRY[base.channel]
    response = requests.get(url, timeout=timeout)
    if response.status_code != 200:
        return UpdateCheckResult(
            channel=base.channel,
            current_display=base.current_display,
            current_base=base.current_base,
            docs_url=docs,
            error=_FETCH_ERROR,
        )
    latest = pick_latest(response.json())
    latest_base = normalize_base_version(latest)
    current_v, latest_v = _parse(base.current_base), _parse(latest_base)
    available = (
        current_v is not None and latest_v is not None and latest_v > current_v
    )
    return UpdateCheckResult(
        channel=base.channel,
        current_display=base.current_display,
        current_base=base.current_base,
        latest_display=latest,
        latest_base=latest_base,
        update_available=available,
        upgrade_command=command if available else None,
        docs_url=docs,
    )


def _check_github_releases(
    base: UpdateCheckResult, timeout: float, *, for_hub: bool
) -> UpdateCheckResult:
    import requests

    release_page = HUB_RELEASES_PAGE if for_hub else GITHUB_RELEASES_PAGE
    response = requests.get(
        HUB_RELEASES_API if for_hub else GITHUB_RELEASES_API,
        timeout=timeout,
        headers={"Accept": "application/vnd.github+json"},
        params={"per_page": 100},
    )
    if response.status_code != 200:
        return replace(base, release_page_url=release_page, error="Could not fetch latest release")

    current_v = _parse(base.current_base)
    stand_alone = base.channel == "stand-alone"
    best_base = best_tag = best_url = None
    best_parsed: Version | None = None
    for release in response.json():
        tag = release.get("tag_name") or ""
        if release.get("draft") or stand_alone != tag.endswith(STAND_ALONE_SUFFIX):
            continue
        parsed = _parse(tag)
        if parsed is None:
            continue
        if for_hub and parsed.is_prerelease and current_v and not current_v.is_prerelease:
            continue
        if best_parsed is None or parsed > best_parsed:
            best_parsed = parsed
            best_base = normalize_base_version(tag)
            best_tag = tag
            best_url = release.get("html_url")

    if best_base is None:
        return replace(
            base,
            release_page_url=release_page,
            error=None if for_hub else "No stand-alone releases found",
        )

    available = current_v is not None and best_parsed > current_v
    return replace(
        base,
        latest_display=best_tag,
        latest_base=best_base,
        update_available=available,
        release_page_url=(best_url or release_page) if available else release_page,
    )


def check_workspace_update(
    distribution: str, installed: str, *, timeout: float = 5.0
) -> WorkspaceRelease | None:
    """Find a newer published release for the workspace package."""
    name = canonicalize_name(distribution)
    if name in {DISTRIBUTION_NAME, "activity-browser"}:
        result = check_for_updates(
            current_version=installed, timeout=timeout, for_hub=name == DISTRIBUTION_NAME
        )
        if result.error:
            raise ValueError(result.error)
        if not result.update_available:
            return None
        if result.release_page_url:
            url = result.release_page_url
        elif result.channel == "conda":
            url = "https://anaconda.org/lca/activity-browser/files"
        else:
            url = f"https://pypi.org/project/{name}/{result.latest_base}/"
        return WorkspaceRelease(result.latest_display, url)

    current = _parse(installed)
    if current is None:
        return None

    import requests

    response = requests.get(
        f"https://pypi.org/simple/{name}/",
        headers={"Accept": "application/vnd.pypi.simple.v1+json"},
        timeout=timeout,
    )
    response.raise_for_status()
    python = python_version()
    supported_tags = set(sys_tags())
    latest = current
    for file in response.json()["files"]:
        if file.get("yanked", False) is not False:
            continue
        filename = file["filename"]
        try:
            if filename.endswith(".whl"):
                _, version, _, tags = parse_wheel_filename(filename)
                if not supported_tags.intersection(tags):
                    continue
            else:
                _, version = parse_sdist_filename(filename)
            requires_python = SpecifierSet(file.get("requires-python") or "")
        except ValueError:
            continue
        if (
            version > latest
            and (current.is_prerelease or not version.is_prerelease)
            and requires_python.contains(python, prereleases=True)
        ):
            latest = version
    if latest > current:
        return WorkspaceRelease(str(latest), f"https://pypi.org/project/{name}/{latest}/")
    return None


def format_terminal_notice(result: UpdateCheckResult) -> str | None:
    """Colored terminal message when an update is available; otherwise ``None``."""
    if not result.update_available:
        return None
    lines = [
        f"There is an update available for {result.application_name} "
        f"({result.current_display} → {result.latest_display}).",
    ]
    if result.upgrade_command:
        lines.append(f"Please update using:\n{result.upgrade_command}")
    elif result.release_page_url:
        lines.append(
            f"Open the release page:\n{result.release_page_url}"
        )
    if result.docs_url:
        lines.append(f"\nInstallation instructions:\n{result.docs_url}")
    return "\033[1;31m" + "\n".join(lines) + "\033[0m"
