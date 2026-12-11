---
title: Installation
parent: Getting started
nav_order: 1
---

# Installing Activity Hub
{: .fs-9 }

From the [Activity Hub checkout](https://github.com/romainsacchi/activity-hub), install in a Python 3.12 environment and launch with `activity-hub`.

```bash
conda create -n activity-hub python=3.12
conda activate activity-hub
python -m pip install -e .
activity-hub
```

On Linux ARM64, use the checkout installation above. The Conda package's channels currently lack a compatible Brightway calculation package for that architecture.

### Open Activity Hub

Activity Hub standalone installer filenames begin with `ActivityHub-` followed by the version. On Apple Silicon Macs, open the DMG, drag **Activity Hub** to **Applications**, and open it from Finder. On Windows, run the **Activity Hub Setup** wizard. The standalone builds include Python and the app's dependencies.

Run `activity-hub` or open the installed **Activity Hub** application to start Activity Hub in a separate tab in your default browser. When upgrading, the app opens your configured Brightway data directory and startup Project in place. Use the **Project** menu to switch Projects.

To pick up changes saved by another Brightway tool, choose **Reload Project** in **Manage Projects** or press F5. If any open Activity Hub tab has unsaved edits, Activity Hub asks before switching or reloading the Project.

Select **Full screen** in the toolbar to give the current view more room. Choose **Exit full screen** or press Esc to return to the normal browser view. Your open views and edits stay in place.

Open **Help** for the installed version, documentation, license, and **Check for updates**. When an update is offered at startup, select **Open release page**, **Skip this version**, or **Remind me later**. Choosing to skip a version hides its startup notice. A manual check can still show it.

Choose **Activity Browser** or a specialist workspace directly from the sidebar. The workspaces share the current Project. Each specialist workspace keeps its inputs in the current browser tab when you navigate away. From a calculation setup, use **Open in edges** or **Open in TRAILS**, then review the reference flows for the assessment.

In **Activity Browser**, browse databases, impact categories, and calculation setups in the pane beside your work. Use the **Activity Details** and **LCA Results** groups to switch between open Activities and calculations. A new calculation opens on the **LCA scores** plot. In **Flows**, use the grip beside a provider in the adjacent pane to drag it into **Inputs** or **Outputs**.

Open **Project outputs** from the toolbar to inspect records in the right-side pane. You can open a saved Premise package in TRAILS or Pathways, or open an inventory published by CLIC, Premise, or SHRECC in Activity Browser. Resize either pane with its divider or collapse it to make more room. On a narrow window, use the arrow to reopen the collapsed Activity Browser pane. The browser remembers your pane settings. Use **Reset layout** to restore the defaults.

**Workspaces → Demonstrations** contains the Regioinvent and BrightPath examples. If you upload a TRAILS or Pathways package in the other workspace, follow **Open in TRAILS** or **Open in Pathways** to continue with that file. Reloading the browser keeps the package available while Activity Hub is running.

Each workspace shows its documentation, issue reporting link, and installed version. When a newer release is available, select **Update available** to open its release page.

In a calculation setup, select **Set as Hub reference flow** next to a demand entry to keep its product, quantity, and location in view while you move between workspaces. Switching Projects clears the reference.

Select **Open row in edges** to start with a single demand row, including all products in a composite demand. In edges, select any additional rows and review the captured quantities before running. The capture and row selection survive a tab reload while the local service is running. Select **Refresh reference flows** to read the current values from the calculation setup.

To send one entry of a composite demand to TRAILS, select **Open flow in TRAILS** next to it. TRAILS keeps the captured product and amount when the source setup changes or you reload the tab while the local service is running. Inspect the package, choose a start year, and confirm its provider before running. To capture a different entry or an updated amount, select **Choose another reference flow** in the assessment inputs.

Select **Open output** on a saved assessment or import receipt to view it in its workspace. Expand **Provenance** to see the recorded inputs and tool version. For a TRAILS or Pathways assessment with a saved source package, choose **Open source package** to reopen the package used for that run.

Manage startup packages under **Settings → Python packages**. Restart Activity Hub after saving to see which packages loaded. Choose **CLIC** in the sidebar to browse and import datasets. This workspace is available even if your package list still includes CLIC’s desktop activation module.

In CLIC, choose a search field or filter the catalogue by its result columns. Select a dataset name to review the exact version, its license, and its metadata before adding it. Turning on **Exclude non-commercial licenses** removes matching versions from your selection.

Enter a CLIC export token for a single export or select **Remember CLIC token** to save it in the operating system credential store. Select **Use saved CLIC token** to reuse a token saved by Activity Hub or the former desktop plugin. **Forget saved CLIC token** removes it from the store.

Set `PREMISE_KEY` in the environment where you start Activity Hub to use encrypted IAM files. When a supported scenario is missing, Premise downloads it when you select **Prepare scenario**. Use **IAM data folder** to choose the directory where Premise reads and downloads the files.

Pathways 1.0.3 includes impact categories for ecoinvent 3.10, 3.10.1, and 3.11. Use the release recorded on the scenario package to select the matching categories.

Closing all browser tabs leaves Activity Hub and its jobs running. Run the same command again and select **Jobs** to check their status. For an active workspace task, **Stop** also works while the job is starting. To shut down the app, select **Quit Activity Hub** and confirm if jobs are still running.

## Installing upstream Activity Browser
{: .fs-9 }

Choose one of three paths: [stand-alone](#stand-alone-installers) (easiest; no Python), [PyPI](#installing-from-pypi), or [Anaconda](#installing-from-anaconda).
{: .fs-6 .fw-300 }

## Stand-alone installers
**No Python required.**

[Download installers](https://github.com/LCA-ActivityBrowser/activity-browser/releases){: .btn .btn-primary .fs-5 .mb-2 }

Pick a tag ending in `-stand-alone`, then the file for your OS (Windows `.exe`, macOS Apple Silicon `.dmg`, Linux `.AppImage`). 
Builds are **unsigned**, so browser/SmartScreen warnings on Windows and Gatekeeper on macOS are expected.

- **Windows (x64)** — Run the installer, then open **Activity Hub** from the desktop shortcut or the Start menu. It opens in your default browser. If SmartScreen shows **Windows protected your PC**, select **More info** to review the app and **Run anyway** to continue.
- **macOS (ARM):** open the DMG; drag to Applications; After attempting to launch the app and dismissing the Gatekeeper warning, go to System Settings > Privacy & Security, scroll down, and click Open Anyway. The Apple Silicon DMG includes the fast sparse solver (`scikit-umfpack`).
- **macOS (Intel):** not supported yet
- **Linux:** mark the AppImage executable (`chmod +x` …, or Properties → Permissions). Needs **glibc 2.35+** (Ubuntu 22.04 or newer).

## Installing from PyPI

Install with `pip` into a dedicated [virtual environment](https://realpython.com/python-virtual-environments-a-primer/).

### Checking Python

Supported versions: **3.11, 3.12, 3.13, and 3.14**.

```
python --version
```

If that fails, or the version is outside the range above, install a supported Python from [python.org](https://www.python.org/downloads/) (on Windows, enable **Add python.exe to PATH**).

### Setting up a virtual environment

Create a directory for virtual environments (for example `C:/Users/me/virtualenvs/` or `~/virtualenvs/`), then:

```
python -m venv C:/Users/me/virtualenvs/ab
```

To force a specific supported version on Windows (here 3.12):

```
py -3.12 -m venv C:/Users/me/virtualenvs/ab
```

Activate it:

```
# Windows:
C:\Users\me\virtualenvs\ab\Scripts\activate

# macOS / Linux:
source ~/virtualenvs/ab/bin/activate
```

### Installing the Activity Browser

With the virtual environment activated:

```
pip install activity-browser
```

### Faster calculations on Apple Silicon (optional)

On Apple Silicon, Brightway’s calculator prefers **scikit-umfpack**. The **stand-alone** (Apple Silicon) and **conda** channels already include it. The Apple Silicon stand-alone app also includes SHRECC for hourly electricity assessment.

For a pip installation, add the solver after `pip install activity-browser`:

```
brew install swig suite-sparse pkgconf
pip install scikit-umfpack
```

If that build fails, see [Brightway’s installation guide](https://docs.brightway.dev/en/latest/content/installation/).

### Launching the Activity Browser

```
activity-browser
```

## Installing from Anaconda

Install with conda into a dedicated environment.

### Checking Conda

Supported Python versions: **3.11, 3.12, 3.13, and 3.14** (Conda installs a compatible Python into the new environment).

```
conda --version
```

If that fails, install [Miniconda](https://docs.anaconda.com/miniconda/) ([install guide](https://docs.anaconda.com/miniconda/install/)), reopen your terminal, then keep Conda up to date:

```
conda update conda
```

### Installing the Activity Browser

Create and populate the environment:

```
conda create -n ab -c conda-forge -c lca -c cmutel lca::activity-browser
```

To pin a specific supported Python (here 3.12):

```
conda create -n ab -c conda-forge -c lca -c cmutel lca::activity-browser python=3.12
```



Solving can take a while. When it finishes, activate the environment:

```
conda activate ab
```

### Launching the Activity Browser

```
activity-browser
```
