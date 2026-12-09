"""Local jobs live in the service and calculate against captured Brightway data."""

import json
import logging
import os
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from shutil import rmtree
from tempfile import TemporaryDirectory
from uuid import uuid4

from activity_browser.bwutils.workspace_snapshot import snapshot_current_project


@dataclass
class LivePublication:
    process: subprocess.Popen
    finish: Callable[[bool], None]


@dataclass
class LocalJob:
    identifier: str
    project: str
    setup: str
    folder: TemporaryDirectory
    process: subprocess.Popen
    kind: str
    finalize: Callable | None = None
    keep: bool = False
    state: str = "running"
    result: dict | None = None
    error: str = ""
    publishes: bool = False
    publication: LivePublication | None = None
    defer_finalization: Callable | None = None

    @property
    def path(self):
        return Path(self.folder.name)

    def collect(self):
        if self.state != "running" or self.process.poll() is None:
            return
        publication = self.publication
        if publication is None and self.finalize is not None and self.defer_finalization and self.defer_finalization(self):
            return
        response = "publish-response.json" if publication else "response.json"
        try:
            reply = json.loads((self.path / response).read_text(encoding="utf-8"))
            if "error" in reply:
                self.state = "failed"
                self.error = reply["error"]
            elif reply.get("cancelled") is True:
                self.state = "cancelled"
            else:
                self.result = reply["result"]
                if publication is None and self.finalize is not None:
                    next_phase = self.finalize(self.project, self.path, self.result)
                    if next_phase is not None:
                        self.publication = next_phase
                        self.process = next_phase.process
                        return
                self.state = "complete"
        except ValueError as error:
            self.state = "failed"
            self.error = str(error)
        except Exception:
            logging.getLogger(__name__).exception("Could not collect local job %s", self.identifier)
            self.state = "failed"
            self.error = "The job stopped before returning a result. Check the inputs and try again."
        finally:
            if publication is not None:
                try:
                    publication.finish(self.state == "complete")
                except Exception:
                    logging.getLogger(__name__).exception("Could not finish live publication %s", self.identifier)
                    self.state = "failed"
                    self.error = "Activity Hub could not finish publishing the inventory. Reopen the Project to check it."
                finally:
                    self.publication = None
            if self.state != "running":
                if self.state != "complete" or not (self.keep or self.kind in {"calculation", "montecarlo", "gsa"}):
                    self.folder.cleanup()
                elif self.kind == "inventory-export":
                    rmtree(self.path / "brightway", ignore_errors=True)

    def cancel(self):
        if not self.publishes or self.publication is not None:
            self.collect()
        if self.state != "running":
            return
        if self.publication is not None:
            raise ValueError("Activity Hub is writing the inventory. Wait for publication to finish.")
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=2)
        self.state = "cancelled"
        self.folder.cleanup()

    def payload(self, include_result=False):
        self.collect()
        payload = {
            "id": self.identifier, "project": self.project, "setup": self.setup,
            "state": self.state, "error": self.error, "kind": self.kind,
        }
        if self.state == "running":
            if self.publication is not None:
                payload.update(progress="Publishing inventory to the Project…", cancellable=False)
            else:
                try:
                    payload["progress"] = (self.path / "phase").read_text(encoding="utf-8")
                except FileNotFoundError:
                    try:
                        progress = json.loads((self.path / "progress.json").read_text(encoding="utf-8"))
                        if isinstance(progress, str):
                            payload["progress"] = progress
                    except (OSError, ValueError):
                        pass
        if include_result and self.state == "complete" and self.result is not None:
            payload["result"] = self.result
        if self.kind == "montecarlo" and self.state == "complete":
            payload.update({key: self.result[key] for key in ("sourceJob", "iterations", "seed", "scenario")})
            payload["hasUncertainty"] = any(self.result["includes"].values())
            payload["cases"] = [{key: row[key] for key in ("referenceIndex", "categoryIndex")} for row in self.result["cases"]]
        if self.kind == "gsa" and self.state == "complete" and "provenance" in self.result:
            payload["provenance"] = self.result["provenance"]
        if self.kind == "traversal" and self.state == "complete" and self.result.get("partial"):
            payload["partial"] = True
        if self.kind == "inventory-import" and self.state == "complete":
            payload["inventoryAction"] = self.result["operation"]
        if self.kind == "project-restore" and self.state == "complete":
            payload["restoredProject"] = self.result.get("restoredProject")
        if self.kind == "ecoinvent" and self.state == "complete" and self.result.get("impactReview"):
            payload["impactReview"] = True
        return payload


class JobQueue:
    def __init__(self):
        self.jobs: dict[str, LocalJob] = {}
        self.plugins: list[str] = []

    def start_calculation(self, setup, mode=None, *, expected_version=None):
        from activity_browser.bwutils.calculation_setup import SCENARIO_PATHS
        from activity_browser.bwutils.setup_scores import validated_setup

        if mode not in (None, "standard", "scenario"):
            raise ValueError("Choose Standard or Scenario calculation mode.")
        configuration = validated_setup(setup)
        has_scenarios = bool(configuration.get(SCENARIO_PATHS))
        if mode == "scenario" and not has_scenarios:
            raise ValueError("Load at least one scenario file before running in Scenario mode.")
        if mode != "standard" and has_scenarios:
            from .scenarios import active_scenario_data

            scenarios = active_scenario_data(configuration)
            prepare = lambda folder: scenarios.to_pickle(folder / "scenarios.pkl")
        else:
            prepare = None
        return self.start("calculation", setup, {
            "setup": setup, "setup_version": expected_version, "scenarios": prepare is not None,
        }, prepare=prepare)

    def start(self, kind, label, configuration, *, finalize=None, receive_archive=None, prepare=None, source=None,
              snapshot=True, keep=False, publishes=False, directory=None):
        folder = TemporaryDirectory(prefix="activity-hub-web-", dir=directory)
        try:
            path = Path(folder.name)
            if source is None:
                data = path / "brightway"
                if snapshot:
                    project = snapshot_current_project(data)
                else:
                    import bw2data as bd

                    project = bd.projects.current
                    data.mkdir()
            else:
                data = source.path / "brightway"
                project = source.project
            if receive_archive is not None:
                receive_archive(path / "release.7z")
            if prepare is not None:
                prepare(path)
            process = self.worker(kind, project, data, path, configuration)
        except BaseException:
            folder.cleanup()
            raise
        job = LocalJob(uuid4().hex, project, label, folder, process, kind, finalize, keep,
                       publishes=publishes, defer_finalization=self.wait_for_publication)
        self.jobs[job.identifier] = job
        return job.payload()

    def worker(self, kind, project, data, path, configuration, prefix=""):
        request = path / f"{prefix}request.json"
        request.write_text(json.dumps({"project": project, "kind": kind, **configuration}), encoding="utf-8")
        env = {
            **os.environ, "ACTIVITY_HUB_WORKER": "1", "BRIGHTWAY2_DIR": str(data),
            "MPLCONFIGDIR": str(path / "matplotlib"),
            "ACTIVITY_HUB_ENABLED_PACKAGES": json.dumps(self.plugins),
        }
        arguments = [sys.executable]
        if getattr(sys, "frozen", False):
            arguments.append("--web-worker")
        else:
            arguments.extend(["-m", "activity_browser.web.worker"])
        return subprocess.Popen(
            [*arguments, str(request), str(path / f"{prefix}response.json")], env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=kind == "inventory-publication",
        )

    def publishing(self):
        return next((job for job in self.jobs.values() if job.publication is not None), None)

    def wait_for_publication(self, job):
        if (publisher := self.publishing()) is None:
            return False
        import bw2data as bd

        # Other Projects can work normally. A finalizer may switch Projects
        # temporarily, so it must be able to enter both its origin and the active Project.
        return job.publishes or publisher.project in (job.project, bd.projects.current)

    def collect(self):
        for job in self.jobs.values():
            job.collect()

    def lookup(self, identifier):
        if not isinstance(identifier, str) or identifier not in self.jobs:
            raise ValueError("This job is no longer available in the local session.")
        return self.jobs[identifier]

    def active(self):
        self.collect()
        return any(job.state == "running" for job in self.jobs.values())

    def close(self):
        if (publisher := self.publishing()) is not None:
            publisher.process.wait()
            publisher.collect()
        for job in self.jobs.values():
            job.cancel()
            job.folder.cleanup()
