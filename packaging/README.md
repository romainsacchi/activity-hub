# Packaging

In-repo build inputs for shipping Activity Hub. Install channels (**pip**, **conda**, **stand-alone**) are defined in `CONTEXT.md`; this tree holds the conda and stand-alone build material. Freeze entrypoints (`pyinstaller.spec`, `run-activity-browser.py`) and the legacy `setup.py` shim stay at the repository root.

| Path | Role |
|---|---|
| [`conda/`](conda/) | Conda-build recipe (`meta.yaml`) used by deploy CI / `lca` channel builds |
| `windows/`, `macos/`, `linux/` | Stand-alone installer / DMG / AppImage scripts |
| `smoke-standalone.sh`, `smoke-web.py`, `export-dependencies.sh` | Stand-alone CI helpers |

The public **conda-forge** recipe remains in the [activity-browser-feedstock](https://github.com/conda-forge/activity-browser-feedstock). There is no root `recipe/` stub — use `packaging/conda/`.

---

# Stand-alone packaging

Scripts and metadata used by [`.github/workflows/build-executable.yml`](../.github/workflows/build-executable.yml)
to produce downloadable Activity Hub builds for Windows, macOS, and Linux.

## Maintainer workflow

Normal development path is unchanged:

```text
feature → PR into dev → (later) PR: dev → main
                                      │
                                      ▼
                           Build Executable (CI artifacts)
                                      │
                                      ▼
                      Actions → "Release Stand-alone" (manual)
                                      │
                                      ▼
                      GitHub Release tag `{AB}-stand-alone` (immutable)
```

1. **Build Executable** runs automatically on PRs into **`main`**. For an ad-hoc build (e.g. before a stand-alone cut), Actions → **Build Executable** → **Run workflow** and pick branch **`dev`**.
2. When you want public downloads: Actions → **Release Stand-alone** → **Run workflow**.
   - Branch dropdown: choose **`dev`** (not `main`) so GitHub uses the full workflow.
   - Optional: paste a Build Executable run ID; otherwise uses the latest success on `dev`.
3. That creates an immutable Release tagged `{version}-stand-alone` with installer assets from the selected build.
   Docs and the in-app updater point users at the [Releases](https://github.com/LCA-ActivityBrowser/activity-browser/releases) page (newest `*-stand-alone` tag). See ADR-0015.

### Enabling “Run workflow” on main (one-time)

GitHub only shows the Actions **Run workflow** button for `workflow_dispatch` workflows
that exist on the **default branch** (`main`). Put **minimal stubs** there (same
`name:` / filename as the full workflows on `dev`) — see PR #1791:

- `.github/workflows/build-executable.yml` — stub with `on: workflow_dispatch` only
- `.github/workflows/release-standalone.yml` — same pattern

When you run them, pick **`dev`** in the branch dropdown. GitHub then executes the
full workflow file from that branch. Running against `main` itself only prints a reminder.

## Versioning

| Where | Format | Example |
|---|---|---|
| Package metadata and installer version | Version from [`VERSION.txt`](../VERSION.txt) | `0.1.0` |
| About display and GitHub Release tag | `{version}-stand-alone` | `0.1.0-stand-alone` |
| Versioned Release assets | Activity Hub name and package version | `ActivityHub-0.1.0-windows-x64-setup.exe` |

Stand-alone is detected at runtime with `sys.frozen`, not a PEP 440 local version label.

Override the default build version with the `ab_version` workflow input when needed. Release Stand-alone reads the version from the selected build's installer filenames and checks that all three match.

## Outputs

| Platform | Versioned Release asset |
|---|---|
| Windows | `ActivityHub-{ver}-windows-x64-setup.exe` |
| macOS (Apple Silicon) | `ActivityHub-{ver}-macos-arm64.dmg` |
| Linux | `ActivityHub-{ver}-linux-x86_64.AppImage` |

Public entry point: [Releases](https://github.com/LCA-ActivityBrowser/activity-browser/releases) (choose a `*-stand-alone` tag).

## Windows multiprocessing (freeze_support)

PyInstaller’s entry script is [`run-activity-browser.py`](../run-activity-browser.py).
On Windows, `multiprocessing.Pool` spawns child processes that re-exec that script.
The entry’s `if __name__ == "__main__"` block must call `multiprocessing.freeze_support()`
before starting the web service. See also `activity_browser.run_activity_browser()`.

## macOS console / LSBackgroundOnly

`pyinstaller.spec` uses `console=False` on darwin (and sets `LSBackgroundOnly` to
false in the bundle plist). `console=True` makes PyInstaller mark the `.app` as
background-only; Finder then opens Terminal/bash after the splash. Build Executable
CI asserts the built plist is not `LSBackgroundOnly=true`.

## Browser launcher

The installed launcher opens the local service in the system's default browser. PyInstaller excludes optional Qt bindings from the standalone bundle.

## Linux AppImage glibc baseline

Build on **`ubuntu-22.04`** (glibc **2.35**) so the AppImage runs on current
LTS desktops. Builds on `ubuntu-latest` can bundle host libraries that require a newer glibc.
The Linux release workflow checks the versioned glibc requirements of the frozen payload
and the AppImage launcher against that baseline. To run the payload check locally,
use `python packaging/linux/check-glibc.py dist/activity-browser` on Linux with `readelf` installed.

## Smoke launch (CI)

After packaging, Build Executable runs [`smoke-standalone.sh`](smoke-standalone.sh). It silently installs the Windows `.exe` and uses the built app binary on macOS and the AppImage on Linux. The Chromium check opens an existing fixture Project, edits an exchange by keyboard, verifies the LCA score and Inventory workbook, copies the Sankey PNG, and tests Brightway backup and package round trips. It also verifies local service reuse and clean shutdown. Results are written to `dist/smoke-web.log`.

The same Chromium check opens all six live workspace pages and both demonstrations. It verifies that edges and TRAILS receive the selected reference flow, that the Premise demonstration transfers the chosen years into TRAILS, and that the CLIC demonstration reopens a staged dataset from Project outputs. Live catalogue access and scientific runtime checks use separate fixtures or authorized accounts.

Set `AB_TEST_TRAILS_PACKAGE` and `AB_TEST_PATHWAYS_PACKAGE` to the local scenario ZIP fixtures to exercise both live package handoffs. The smoke opens each package in the other workspace, follows the compatible-workspace link, reloads, runs the assessment, and reopens the saved result.

With both fixture paths set, run `smoke-web.py` with `--visual-refresh` to check the dense Project in light and dark at 1400 × 890 and 864 × 760. Use `--browser firefox` or `--browser webkit` to select the corresponding Playwright engine, and `--evidence DIR` to save screenshots. Install the selected engine with Playwright before running the check.

The Chromium check uses the default command with automatic browser opening suppressed, and verifies the build's `AB_VERSION` when supplied. The operating system's default browser launch, Gatekeeper, and SmartScreen are manual platform checks.

The smoke runner uses a fresh application data directory on macOS and Linux. Set `AB_TEST_ISOLATED_APPDATA=1` to also exercise saving a local Project template and separate Inputs and Outputs column preferences. When invoking the browser checks separately from the runner, give the launcher a disposable application data directory before enabling these checks. The service tests cover both with isolated fixtures by default. If a browser check fails, the runner requests a normal service shutdown and can stop the launcher and its process group on macOS and Linux.

## Fast sparse solver

AB uses Brightway’s `bw2calc`, which prefers **pypardiso** (Intel MKL) on x86_64 and
**scikit-umfpack** (SuiteSparse) on Apple Silicon.

| Platform | Freeze env | Solver | CI |
|---|---|---|---|
| Windows / Linux x86_64 | `uv` | pypardiso + MKL (pip) | Fails if `mkl_rt` missing |
| macOS Apple Silicon | micromamba (conda-forge) | scikit-umfpack + SuiteSparse | Fails if umfpack + core SuiteSparse libs missing from env or `.app` |

The PyInstaller spec bundles the matching native libs into the onedir / `.app` tree.
Win/Linux stay on `uv` because MKL wheels are straightforward there; Mac uses micromamba
because `scikit-umfpack` is sdist-only on PyPI. See ADR-0016.

The Apple Silicon installer also bundles SHRECC. Build Executable uses `macos/build-shrecc-wheel.py` to build the Apple Silicon wheel from the checksum-verified upstream source and installs it in the same environment as Activity Hub. The wheel carries a local version so saved runs identify the build. See ADR-0020.

## Layout

- `export-dependencies.sh` — write the freeze `.txt`
- `windows/activity-browser.iss` — Inno Setup installer
- `macos/create-dmg.sh` — unsigned DMG + Gatekeeper README
- `linux/create-appimage.sh` — AppImage wrapper
- `linux/activity-browser.desktop` — desktop entry for the AppImage

## Windows upgrade leftovers

The Windows installer deletes `{app}\_internal` (and the main exe) before copying the
new onedir tree. Without that, reinstalling over an older stand-alone can leave
stale `activity_hub-*.dist-info` folders; `importlib.metadata` may then report
an old build id in the console even though Apps → Installed apps shows the new
stamp. macOS DMGs replace the whole `.app`, so they do not have this issue.

## Windows browser / SmartScreen warnings

Builds are **not code-signed**. Prefer official GitHub Releases (`*-stand-alone` tags);
browser/SmartScreen warnings on unsigned `.exe` files are common false positives.
