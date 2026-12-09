"""Check the versioned glibc requirements of a Linux release payload."""

import argparse
import os
import re
import subprocess
from pathlib import Path


BASELINE = (2, 35)
GLIBC_VERSION = re.compile(r"\bName: GLIBC_(\d+(?:\.\d+)+)\b")


def check(paths):
    inspected = 0
    incompatible = []
    for source in paths:
        files = sorted(source.rglob("*")) if source.is_dir() else [source]
        for path in files:
            if path.is_symlink() or not path.is_file():
                continue
            with path.open("rb") as stream:
                if stream.read(4) != b"\x7fELF":
                    continue
            inspected += 1
            versions = subprocess.run(
                ["readelf", "--wide", "--version-info", path],
                check=True,
                stdout=subprocess.PIPE,
                text=True,
                env={**os.environ, "LC_ALL": "C"},
            ).stdout
            _, _, needed = versions.partition("Version needs section")
            required = max(
                (tuple(map(int, version.split("."))) for version in GLIBC_VERSION.findall(needed)),
                default=(),
            )
            if required > BASELINE:
                version = ".".join(map(str, required))
                incompatible.append(f"{path} requires GLIBC_{version}")
    if not inspected:
        raise SystemExit("No ELF files found in the Linux release payload.")
    if incompatible:
        raise SystemExit("\n".join(["The Ubuntu 22.04 baseline is glibc 2.35.", *incompatible]))
    print(f"Checked {inspected} ELF files against the glibc 2.35 baseline.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path)
    options = parser.parse_args()
    for path in options.paths:
        if not path.exists():
            parser.error(f"{path} does not exist")
    check(options.paths)
