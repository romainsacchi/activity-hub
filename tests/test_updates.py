"""Update-check seam: channel-local version discovery (no Qt)."""
from __future__ import annotations

from concurrent.futures import Future
from unittest.mock import MagicMock, patch

import pytest

from activity_browser.bwutils.updates import (
    UpdateCheckResult,
    WorkspaceRelease,
    check_for_updates,
    check_workspace_update,
    detect_install_channel,
    display_version,
    normalize_base_version,
    should_show_auto_prompt,
)
from activity_browser.web.help import ReleaseChecks


@pytest.mark.parametrize(
    ("installed", "latest"), [("1.0", "1.1"), ("1.0a1", "2.0a1")]
)
def test_workspace_update_chooses_a_compatible_published_release(monkeypatch, installed, latest):
    monkeypatch.setattr("activity_browser.bwutils.updates.python_version", lambda: "3.12.6")
    response = MagicMock()
    response.json.return_value = {
        "files": [
            {"filename": "brightpath-1.0.tar.gz"},
            {"filename": "brightpath-1.1-py3-none-any.whl"},
            {"filename": "brightpath-1.2.tar.gz", "yanked": ""},
            {"filename": "brightpath-1.3.tar.gz", "requires-python": ">=3.13"},
            {"filename": "brightpath-1.4-cp27-cp27m-win32.whl"},
            {"filename": "brightpath-2.0a1.tar.gz"},
        ]
    }
    with patch("requests.get", return_value=response) as request:
        result = check_workspace_update("BrightPath", installed)
    assert result == WorkspaceRelease(latest, f"https://pypi.org/project/brightpath/{latest}/")
    request.assert_called_once_with(
        "https://pypi.org/simple/brightpath/",
        headers={"Accept": "application/vnd.pypi.simple.v1+json"},
        timeout=5.0,
    )


def test_activity_browser_workspace_uses_hub_releases():
    result = UpdateCheckResult(
        "stand-alone", "3.0.0-stand-alone", "3.0.0",
        latest_display="3.1.0-stand-alone", update_available=True,
        release_page_url="https://github.com/romainsacchi/activity-hub/releases/tag/3.1.0-stand-alone",
    )
    with patch("activity_browser.bwutils.updates.check_for_updates", return_value=result) as check:
        release = check_workspace_update("activity-hub", "3.0.0")
    assert release == WorkspaceRelease(result.latest_display, result.release_page_url)
    check.assert_called_once_with(current_version="3.0.0", timeout=5.0, for_hub=True)


def test_web_workspace_status_reuses_a_running_check_and_retries_after_failure(monkeypatch):
    from activity_browser.bwutils.workspace_resources import WorkspaceResources
    from activity_browser.web import help as help_page

    monkeypatch.setattr(WorkspaceResources, "installed_version", lambda self: "1.0.0")
    failed = Future()
    succeeded = Future()
    with patch.object(help_page, "ThreadPoolExecutor") as executor:
        queue = executor.return_value
        queue.submit.side_effect = [failed, succeeded]
        updates = ReleaseChecks(True)
        assert updates.workspace_status("BrightPath") == {"state": "checking"}
        assert updates.workspace_status("BrightPath") == {"state": "checking"}
        queue.submit.assert_called_once_with(check_workspace_update, "brightpath", "1.0.0")
        failed.set_exception(OSError("Offline"))
        assert updates.workspace_status("BrightPath") == {"state": "failed"}
        assert updates.workspace_status("BrightPath") == {"state": "checking"}
        release = WorkspaceRelease("1.1.0", "https://pypi.org/project/brightpath/1.1.0/")
        succeeded.set_result(release)
        expected = {"state": "complete", "release": {"version": release.version, "url": release.url}}
        assert updates.workspace_status("BrightPath") == expected
        assert updates.workspace_status("BrightPath") == expected
        assert ReleaseChecks(False).workspace_status("BrightPath") == {"state": "disabled"}
        assert queue.submit.call_count == 2
        updates.close()


@pytest.mark.parametrize(("action", "persisted"), [("skip", "1.1.0"), ("later", None)])
def test_web_application_update_shares_pending_check_and_preserves_desktop_dismissal(action, persisted):
    from activity_browser.web import help as help_page

    check = Future()
    later_check = Future()
    settings = MagicMock()
    settings.global_config = {"updates": {"skipped_version": None}}
    released = UpdateCheckResult("pip", "1.0.0", "1.0.0", latest_display="1.1.0",
                                 latest_base="1.1.0", update_available=True)
    with (patch.object(help_page, "ThreadPoolExecutor") as executor,
          patch.object(help_page, "global_settings", return_value=settings)):
        queue = executor.return_value
        queue.submit.side_effect = [check, later_check]
        updates = ReleaseChecks(True)
        updates.start_startup()
        assert updates.application_status(startup=True) == {"state": "checking"}
        assert updates.start_manual() == {"state": "checking"}
        queue.submit.assert_called_once_with(help_page.check_application, terminal=True)
        check.set_result(released)
        assert updates.application_status(startup=True)["notify"] is True
        with pytest.raises(ValueError, match="Check for updates again"):
            updates.dismiss_application(action, "1.2.0")
        updates.dismiss_application(action, released.latest_base)
        assert settings.global_config["updates"]["skipped_version"] == persisted
        assert settings.save_global.call_count == (1 if persisted else 0)
        assert updates.application_status(startup=True)["notify"] is False
        assert updates.start_manual() == {"state": "checking"}
        later_check.set_result(released)
        assert updates.application_status()["result"]["update_available"] is True
        assert ReleaseChecks(False).application_status(startup=True) == {"state": "disabled"}
        updates.close()


@pytest.mark.parametrize(("channel", "tag"), [("pip", "1.1.0"), ("conda", "1.1.0"), ("stand-alone", "1.1.1-stand-alone")])
def test_hub_update_uses_release_tags_for_the_installed_build(channel, tag):
    releases = [
        {"tag_name": "1.1.0"},
        {"tag_name": "1.1.1-stand-alone"},
        {"tag_name": "1.2.0a1"},
    ]
    with patch("requests.get", return_value=_ok_response(releases)) as get:
        result = check_for_updates(current_version="1.0.0", channel=channel, for_hub=True)
    assert result.application_name == "Activity Hub"
    assert result.update_available
    assert result.latest_display == tag
    assert result.release_page_url == "https://github.com/romainsacchi/activity-hub/releases"
    assert get.call_args.args[0] == "https://api.github.com/repos/romainsacchi/activity-hub/releases"


def test_normalize_strips_stand_alone_tag_suffix():
    assert normalize_base_version("3.0.0b202601011200") == "3.0.0b202601011200"
    assert normalize_base_version("3.0.0b202601011200-stand-alone") == "3.0.0b202601011200"


def test_display_version_adds_suffix_when_frozen():
    with patch("activity_browser.bwutils.updates.sys") as sys_mod:
        sys_mod.frozen = True
        assert display_version("3.0.0b1") == "3.0.0b1-stand-alone"
    with patch("activity_browser.bwutils.updates.sys") as sys_mod:
        sys_mod.frozen = False
        assert display_version("3.0.0b1") == "3.0.0b1"


def test_detect_stand_alone_from_frozen():
    with patch("activity_browser.bwutils.updates.sys") as sys_mod:
        sys_mod.frozen = True
        assert detect_install_channel() == "stand-alone"


def test_detect_conda_then_pip(monkeypatch):
    with patch("activity_browser.bwutils.updates.sys") as sys_mod:
        sys_mod.frozen = False
        monkeypatch.setenv("CONDA_DEFAULT_ENV", "ab")
        assert detect_install_channel() == "conda"
        monkeypatch.delenv("CONDA_DEFAULT_ENV", raising=False)
        assert detect_install_channel() == "pip"


def _ok_response(payload: dict, status: int = 200) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status
    resp.json.return_value = payload
    return resp


def test_pip_update_available():
    with patch(
        "requests.get",
        return_value=_ok_response({"info": {"version": "3.0.0b2"}}),
    ):
        result = check_for_updates(current_version="3.0.0b1", channel="pip")
    assert result.update_available is True
    assert result.latest_base == "3.0.0b2"
    assert "pip install" in (result.upgrade_command or "")
    assert result.error is None


def test_pip_up_to_date_and_dev_quiet():
    with patch(
        "requests.get",
        return_value=_ok_response({"info": {"version": "3.0.0b1"}}),
    ):
        same = check_for_updates(current_version="3.0.0b1", channel="pip")
        dev = check_for_updates(current_version="0.0.0", channel="pip")
    assert same.update_available is False
    assert dev.update_available is False


def test_conda_update_available():
    with patch(
        "requests.get",
        return_value=_ok_response({"latest_version": "3.0.0b2"}),
    ):
        result = check_for_updates(current_version="3.0.0b1", channel="conda")
    assert result.update_available is True
    assert result.upgrade_command == (
        "conda update -c conda-forge -c lca -c cmutel lca::activity-browser"
    )


def test_stand_alone_uses_github_tags_not_pypi():
    releases = [
        {"tag_name": "2.11.2", "html_url": "https://example/2.11.2"},
        {
            "tag_name": "3.0.0b202601011200-stand-alone",
            "html_url": "https://example/sa-old",
        },
        {
            "tag_name": "3.0.0b202603011200-stand-alone",
            "html_url": "https://example/sa-new",
        },
    ]
    with patch(
        "requests.get",
        return_value=_ok_response(releases),
    ) as get:
        result = check_for_updates(
            current_version="3.0.0b202601011200",
            channel="stand-alone",
        )
    assert result.update_available is True
    assert result.latest_base == "3.0.0b202603011200"
    assert result.latest_display == "3.0.0b202603011200-stand-alone"
    assert result.release_page_url == "https://example/sa-new"
    assert get.call_args.args[0].startswith("https://api.github.com/")


def test_stand_alone_not_behind_when_only_pypi_would_be_newer():
    """Installed stand-alone matches newest *-stand-alone tag even if AB2 Latest exists."""
    releases = [
        {"tag_name": "2.11.2", "html_url": "https://example/2.11.2"},
        {
            "tag_name": "3.0.0b202601011200-stand-alone",
            "html_url": "https://example/sa",
        },
    ]
    with patch(
        "requests.get",
        return_value=_ok_response(releases),
    ):
        result = check_for_updates(
            current_version="3.0.0b202601011200",
            channel="stand-alone",
        )
    assert result.update_available is False


def test_network_failure_is_soft():
    with patch(
        "requests.get",
        side_effect=OSError("offline"),
    ):
        result = check_for_updates(current_version="3.0.0b1", channel="pip")
    assert result.update_available is False
    assert result.error


def test_should_show_auto_prompt_respects_skipped_base():
    result = UpdateCheckResult(
        channel="pip",
        current_display="3.0.0b1",
        current_base="3.0.0b1",
        latest_display="3.0.0b2",
        latest_base="3.0.0b2",
        update_available=True,
    )
    assert should_show_auto_prompt(result, skipped_version=None, snoozed=False) is True
    assert should_show_auto_prompt(result, skipped_version="3.0.0b2", snoozed=False) is False
    assert should_show_auto_prompt(result, skipped_version="3.0.0b1", snoozed=False) is True
    assert should_show_auto_prompt(result, skipped_version="3.0.0b3", snoozed=False) is False
    assert should_show_auto_prompt(result, skipped_version=None, snoozed=True) is False


def test_should_show_auto_prompt_fails_closed_on_unparseable_skip():
    """Corrupt skipped_version must not re-open the automatic GUI prompt."""
    result = UpdateCheckResult(
        channel="pip",
        current_display="3.0.0b1",
        current_base="3.0.0b1",
        latest_display="3.0.0b2",
        latest_base="3.0.0b2",
        update_available=True,
    )
    assert should_show_auto_prompt(result, skipped_version="not-a-version", snoozed=False) is False


def test_about_reads_installed_versions_without_network():
    from activity_browser.web import help as web_help

    libraries = {"bw2data": "4.8", "bw2io": "0.9.17", "bw2calc": "2.5"}
    with (
        patch("requests.get", side_effect=AssertionError("network during About")) as get,
        patch.object(web_help, "detect_install_channel", return_value="pip"),
        patch.object(web_help, "__version__", "3.0.0b1"),
        patch.object(web_help, "version", side_effect=libraries.__getitem__),
    ):
        details = web_help.about()

    get.assert_not_called()
    assert details["version"] == "3.0.0b1"
    assert details["libraries"] == libraries
