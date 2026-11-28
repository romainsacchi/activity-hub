"""Run cancellable workspace jobs in the Activity Hub installation."""

import json
from pathlib import Path
from shutil import copy2
import sys
from tempfile import TemporaryDirectory

from qtpy import QtCore

from activity_browser.bwutils.workspace_snapshot import snapshot_current_project
from activity_browser.bwutils.workspace_packages import capture_package
from activity_browser.ui.core.qt_sync import qt_is_valid


class WorkspaceJobs(QtCore.QObject):
    changed = QtCore.Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self._jobs = {}

    def active(self, key=None):
        return bool(self._jobs) if key is None else key in self._jobs

    def active_runs(self):
        return any(scope != "probe" for _, scope in self._jobs)

    def start(self, key, request, done, *, snapshot=False, progress=None):
        if self.active(key):
            raise ValueError("A job is already running.")
        directory = TemporaryDirectory(prefix="activity-hub-job-")
        root = Path(directory.name)
        data = root / "brightway"
        try:
            if snapshot:
                request = {**request, "project": snapshot_current_project(data)}
            else:
                data.mkdir()
            if source := request.get("package"):
                request = {**request, "package": str(capture_package(source, root / "package"))}
            if request.get("tool") == "edges" and (method := request.get("method")):
                filename = root / "characterization.json"
                copy2(method, filename)
                request = {**request, "method": str(filename)}
            if profile := request.get("options", {}).get("profile_file"):
                filename = root / "consumption-profile.csv"
                copy2(profile, filename)
                request = {**request, "options": {**request["options"], "profile_file": str(filename)}}
            request_path = root / "request.json"
            response_path = root / "response.json"
            request_path.write_text(json.dumps(request, allow_nan=False), encoding="utf-8")
        except Exception:
            directory.cleanup()
            raise
        process = QtCore.QProcess(self)
        env = QtCore.QProcessEnvironment.systemEnvironment()
        env.insert("ACTIVITY_HUB_WORKER", "1")
        env.insert("BRIGHTWAY2_DIR", str(data))
        env.insert("MPLCONFIGDIR", str(root / "matplotlib"))
        process.setProcessEnvironment(env)
        process.setWorkingDirectory(str(root))
        process.setStandardOutputFile(QtCore.QProcess.nullDevice())
        process.setStandardErrorFile(QtCore.QProcess.nullDevice())
        self._jobs[key] = process
        cancelled = False
        timer = QtCore.QTimer(process)
        if progress:
            progress_file = root / "progress.json"

            def report():
                try:
                    message = json.loads(progress_file.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    return
                progress(message)

            timer.timeout.connect(report)
            timer.start(400)

        def finish():
            if self._jobs.get(key) is not process:
                return
            del self._jobs[key]
            if not qt_is_valid(process) or not qt_is_valid(self):
                directory.cleanup()
                return
            timer.stop()
            try:
                if cancelled:
                    result = {"cancelled": True}
                elif response_path.is_file():
                    try:
                        result = json.loads(response_path.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        result = {"error": "The runtime returned an unreadable result."}
                else:
                    result = {"error": f"The runtime did not finish successfully. {process.errorString()}"}
                done(result, root)
            finally:
                directory.cleanup()
                if qt_is_valid(process):
                    process.deleteLater()
                if qt_is_valid(self):
                    self.changed.emit()

        def cancel():
            nonlocal cancelled
            cancelled = True
            process.kill()

        process.cancel = cancel
        process.finished.connect(finish)
        process.errorOccurred.connect(
            lambda error: finish() if error == QtCore.QProcess.ProcessError.FailedToStart else None
        )
        command = ["--workspace-worker"] if getattr(sys, "frozen", False) else [
            "-m", "activity_browser.bwutils.workspace_engine",
        ]
        process.start(sys.executable, [*command, str(request_path), str(response_path)])
        self.changed.emit()

    def cancel(self, key):
        if key in self._jobs:
            self._jobs[key].cancel()

    def cancel_all(self, *, wait=False):
        active = list(self._jobs.values())
        for key in list(self._jobs):
            self.cancel(key)
        if wait:
            for process in active:
                if process.state() != QtCore.QProcess.ProcessState.NotRunning:
                    process.waitForFinished(2000)
