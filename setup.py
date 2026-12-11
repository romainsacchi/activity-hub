# -*- coding: utf-8 -*-
import os
from pathlib import Path

from setuptools import setup

if "VERSION" in os.environ:
    version = os.environ["VERSION"]
elif "PKG_VERSION" in os.environ:
    version = os.environ["PKG_VERSION"]
else:
    version = os.environ.get("GIT_DESCRIBE_TAG")
    if not version:
        version = Path(__file__).with_name("VERSION.txt").read_text(encoding="utf-8").strip()
    if "-" in version:
        versions = version.split("-")
        version = "{}.post{}".format(versions[0], versions[1])

setup(
    version=version,
    packages=["activity_browser"],
    license=open("LICENSE.txt").read(),
    include_package_data=True,
)
