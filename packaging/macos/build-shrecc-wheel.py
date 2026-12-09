"""Build the SHRECC wheel used by the Apple Silicon standalone installer."""

import argparse
import subprocess
import sys
import tarfile
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen


VERSION = "0.2.0"
WHEEL_VERSION = f"{VERSION}+activityhub.1"
ARCHIVE_URL = (
    "https://files.pythonhosted.org/packages/5c/86/8956caaa70c941697d92a277e583e6c240199cb476d793558751339c9d8e/"
    f"shrecc-{VERSION}.tar.gz"
)
ARCHIVE_SHA256 = "d2fbf7101d59afe3b9b632ba8a842d93240e8b0e070a215029e846e7a9575afd"


def replace_once(path, before, after):
    source = path.read_text(encoding="utf-8")
    if source.count(before) != 1:
        raise ValueError(f"SHRECC {VERSION} patch did not match {path.name}")
    path.write_text(source.replace(before, after), encoding="utf-8")


def build_wheel(wheel_dir):
    with TemporaryDirectory(prefix="activity-hub-shrecc-") as temporary:
        root = Path(temporary)
        archive = root / f"shrecc-{VERSION}.tar.gz"
        with urlopen(ARCHIVE_URL, timeout=30) as response:
            contents = response.read()
        if sha256(contents).hexdigest() != ARCHIVE_SHA256:
            raise ValueError(f"SHRECC {VERSION} source archive checksum does not match PyPI")
        archive.write_bytes(contents)
        with tarfile.open(archive, "r:gz") as package:
            package.extractall(root, filter="data")

        source = root / f"shrecc-{VERSION}"
        replace_once(source / "pyproject.toml", '   "pypardiso",\n', "")
        # The legacy validation helper is the only direct PARDISO import.
        # Hourly LCA uses the solver configured by Brightway.
        replace_once(
            source / "shrecc" / "_legacy_treatment.py",
            "from pypardiso import spsolve",
            "from scipy.sparse.linalg import spsolve",
        )
        replace_once(
            source / "shrecc" / "__init__.py",
            f'__version__ = "{VERSION}"',
            f'__version__ = "{WHEEL_VERSION}"',
        )

        subprocess.run(
            [sys.executable, "-m", "pip", "wheel", "--no-deps", "--wheel-dir", str(wheel_dir), str(source)],
            check=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheel_dir", type=Path, help="directory for the resulting wheel")
    build_wheel(parser.parse_args().wheel_dir.resolve())
