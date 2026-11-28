# packaging/conda

Conda-build recipe for Activity Hub.

## Overview

`meta.yaml` builds the `activity-hub` package and installs the `activity-hub` command. The upstream Activity Browser has a separate [conda-forge feedstock](https://github.com/conda-forge/activity-browser-feedstock).

## Key file

- **`meta.yaml`** — package metadata and build instructions

`source.path` is `../..` so conda-build resolves the repository root from this directory.

## Building locally

Prerequisites: `conda-build` installed.

```bash
conda build packaging/conda/
```

Optional Python variants:

```bash
conda build packaging/conda/ --python 3.11
conda build packaging/conda/ --python 3.12
conda build packaging/conda/ --python 3.13
```

## Dependencies

Keep dependencies in sync across:

- `packaging/conda/meta.yaml` (conda recipe)
- `pyproject.toml` (pip / setuptools)
- `setup.py` (legacy shim still invoked by this recipe’s build script)

## Installation

For an editable Activity Hub install in a Conda environment, follow the [repository README](../../README.md).

### Upstream Activity Browser

Until AB3 is on conda-forge, install from the `lca` channel (pin required so conda does not pick AB2 from conda-forge):

```bash
conda create -n ab -c conda-forge -c lca -c cmutel lca::activity-browser
```

## Resources

- [conda-build documentation](https://docs.conda.io/projects/conda-build/)
- [conda-forge documentation](https://conda-forge.org/docs/)
- [Activity Browser feedstock](https://github.com/conda-forge/activity-browser-feedstock)
- Parent map: [`packaging/README.md`](../README.md)
