"""Installation details and the existing Activity Hub update channel."""

import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from importlib.metadata import version
from time import monotonic

from activity_browser.bwutils.updates import (
    check_for_updates,
    check_workspace_update,
    detect_install_channel,
    display_version,
    format_terminal_notice,
    should_show_auto_prompt,
)
from activity_browser.bwutils.workspace_resources import WORKSPACE_RESOURCES
from activity_browser.info import __version__


class ReleaseChecks:
    """Check published versions without blocking loopback requests."""

    def __init__(self, enabled):
        self.enabled = enabled
        self._workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix="release-check")
        self._checks = {}
        self._startup = None
        self._manual = None
        self._snoozed = False

    def workspace_status(self, name):
        if name not in WORKSPACE_RESOURCES:
            raise ValueError("Choose an available Activity Hub workspace.")
        if not self.enabled:
            return {"state": "disabled"}
        resources = WORKSPACE_RESOURCES[name]
        installed = resources.installed_version()
        if installed is None:
            return {"state": "unavailable"}
        key = (resources.distribution, installed)
        deadline, future = self._checks.get(key, (0, None))
        now = monotonic()
        if future is None or (future.done() and now >= deadline):
            future = self._workers.submit(check_workspace_update, *key)
            self._checks[key] = (now + 3600, future)
        if not future.done():
            return {"state": "checking"}
        try:
            release = future.result()
        except Exception:
            self._checks.pop(key, None)
            return {"state": "failed"}
        return {"state": "complete", "release": asdict(release) if release else None}

    def start_startup(self):
        if self.enabled and self._startup is None:
            self._startup = self._workers.submit(check_application, terminal=True)

    def start_manual(self):
        if self._manual is None or self._manual.done():
            if self._startup is not None and not self._startup.done():
                self._manual = self._startup
            else:
                self._manual = self._workers.submit(check_application)
        return self.application_status()

    def application_status(self, *, startup=False):
        if startup and not self.enabled:
            return {"state": "disabled"}
        future = self._startup if startup else self._manual
        if future is None:
            return {"state": "idle"}
        if not future.done():
            return {"state": "checking"}
        result = future.result()
        notify = False
        if startup and result.update_available:
            settings = global_settings()
            notify = should_show_auto_prompt(
                result, skipped_version=settings.global_config.get("updates", {}).get("skipped_version"),
                snoozed=self._snoozed,
            )
        return {"state": "complete", "result": asdict(result), "notify": notify}

    def dismiss_application(self, action, offered_version):
        offers = {
            result.latest_base
            for future in (self._startup, self._manual)
            if future is not None and future.done()
            if (result := future.result()).update_available
        }
        if (action not in {"skip", "later"} or not isinstance(offered_version, str)
                or offered_version not in offers):
            raise ValueError("Check for updates again before dismissing this offer.")
        if action == "skip":
            settings = global_settings()
            settings.global_config.setdefault("updates", {})["skipped_version"] = offered_version
            settings.save_global()
        else:
            self._snoozed = True

    def close(self):
        self._workers.shutdown(wait=False, cancel_futures=True)


def global_settings():
    from activity_browser.bwutils.settings import Settings

    settings = Settings()
    settings.load_global_settings()
    return settings


def check_application(*, terminal=False):
    result = check_for_updates(current_version=__version__, for_hub=True)
    if terminal and sys.stdout is not None:
        notice = format_terminal_notice(result)
        if notice:
            print(notice, flush=True)
        elif result.error:
            print(f"Could not fetch latest Activity Hub version: {result.error}", flush=True)
    return result


def about():
    channel = detect_install_channel()
    return {
        "name": "Activity Hub",
        "version": display_version(__version__, stand_alone=channel == "stand-alone"),
        "channel": channel,
        "libraries": {name: version(name) for name in ("bw2data", "bw2io", "bw2calc")},
        "links": {
            "Documentation": "https://lca-activitybrowser.github.io/activity-browser/",
            "Source code": "https://github.com/romainsacchi/activity-hub",
            "Report an issue": "https://github.com/LCA-ActivityBrowser/activity-browser/issues/new/choose",
            "License": "https://github.com/LCA-ActivityBrowser/activity-browser/blob/main/LICENSE.txt",
            "Copyright": "https://github.com/LCA-ActivityBrowser/activity-browser/blob/main/COPYRIGHT.txt",
        },
    }
