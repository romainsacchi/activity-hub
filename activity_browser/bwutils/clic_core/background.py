"""Find ecoinvent export targets supported by the active Brightway databases."""

import re
from dataclasses import dataclass

import bw2data as bd
from bw2data.backends import ActivityDataset
from bw2data.configuration import labels, typo_settings

ECOINVENT_NAME = re.compile(
    r"ecoinvent[- ](?P<version>3\.\d+(?:\.\d+)?)[- ](?P<model>cut-?off|consequential|apos)",
    re.IGNORECASE,
)
VERSION = re.compile(r"3\.\d+(?:\.\d+)?")
MODELS = {"cutoff", "consequential"}
CUTOFF_ALIASES = {"3.9": "3.9.1", "3.10": "3.10.1"}


class BackgroundCompatibilityError(ValueError):
    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field


@dataclass(frozen=True)
class EcoinventProfile:
    version: str
    model: str

    @property
    def label(self) -> str:
        return f"ecoinvent {self.version} {self.model}"

    @property
    def target(self) -> dict[str, str]:
        return {
            "family": "ecoinvent",
            "version": self.version,
            "system_model": self.model,
        }


def ecoinvent_profile(database: str) -> EcoinventProfile | None:
    metadata = bd.databases.get(database, {})
    version = str(metadata.get("ecoinvent_version") or "")
    model = str(
        metadata.get("ecoinvent_system_model") or metadata.get("system_model") or ""
    )
    if version and model and VERSION.fullmatch(version):
        return EcoinventProfile(version, model.casefold().replace("-", ""))
    match = ECOINVENT_NAME.fullmatch(database)
    if match:
        return EcoinventProfile(
            version or match["version"],
            (model or match["model"]).casefold().replace("-", ""),
        )
    return None


def linked_biospheres(technosphere: str) -> list[str]:
    dependencies = bd.databases.get(technosphere, {}).get("depends", []) or []
    flow_types = set(typo_settings.node_types) - set(labels.lci_node_types)
    biospheres = []
    for name in dependencies:
        if name == technosphere or name not in bd.databases:
            continue
        types = {
            row[0]
            for row in ActivityDataset.select(ActivityDataset.type)
            .where(ActivityDataset.database == name)
            .distinct()
            .tuples()
        }
        if types and types <= flow_types:
            biospheres.append(name)
    return sorted(set(biospheres))


def _export_profile_error(profile: EcoinventProfile) -> str:
    if profile.model not in MODELS:
        return f"CLIC does not offer {profile.model} as an ecoinvent export target."
    if profile.model == "cutoff" and profile.version in CUTOFF_ALIASES:
        resolved = CUTOFF_ALIASES[profile.version]
        return (f"This database is identified as {profile.label}. CLIC’s cutoff export uses ecoinvent {resolved}. "
                f"Select or import ecoinvent {resolved} cutoff in this Project and use its linked biosphere.")
    return ""


def background_options() -> tuple[dict, dict[str, str]]:
    options = {}
    issues = {}
    for name, metadata in bd.databases.items():
        if metadata.get("backend", "sqlite") == "sqlite" and (profile := ecoinvent_profile(name)) is not None:
            if error := _export_profile_error(profile):
                issues[name] = error
            else:
                options[name] = {"profile": profile.target, "biospheres": linked_biospheres(name)}
    return options, issues


def choose_target(
    technosphere: str, biosphere: str, version: str, model: str
) -> dict[str, str]:
    if not VERSION.fullmatch(version) or model not in MODELS:
        raise BackgroundCompatibilityError("target", "Enter the ecoinvent release and select its system model.")
    local = ecoinvent_profile(technosphere)
    resolved = CUTOFF_ALIASES.get(version, version) if model == "cutoff" else version
    requested = EcoinventProfile(resolved, model)
    if local is not None and (error := _export_profile_error(local)):
        raise BackgroundCompatibilityError("technosphere", error)
    if local is not None and local != requested:
        raise BackgroundCompatibilityError(
            "target",
            f"The selected database identifies itself as {local.label}. Match the CLIC target or choose a different database."
        )
    if local is None and version != resolved:
        raise BackgroundCompatibilityError(
            "target",
            f"CLIC resolves ecoinvent {version} cutoff to {resolved}. Verify the local release and enter {resolved} explicitly."
        )
    if local is not None:
        linked = linked_biospheres(technosphere)
        if linked and biosphere not in linked:
            raise BackgroundCompatibilityError(
                "biosphere",
                f"Choose a biosphere database linked by {technosphere} ({', '.join(linked)})."
            )
    return requested.target
