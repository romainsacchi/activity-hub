# Use the Activity Hub installation for workspace jobs

Workspace jobs use Activity Hub's Python and installed dependencies. The desktop checks tool availability when a workspace opens. A separate process retains cancellation and a stable working snapshot of the Brightway project.

Activity Hub declares workspace libraries in its package metadata as compatible upstream builds become available. The repository pins the Premise source revision that provides both package exporters. Each saved run records the tool version that executed it.

The Python 3.12 editable install resolves BrightPath, CLIC, edges, Pathways, Premise, Regioinvent, and TRAILS together. Activity Hub uses the Brightway 2.5 extra for Regioinvent and pins the TRAILS 1.2.0 release commit. The x86-64 Linux and Windows installs use the upstream SHRECC 0.2.0 wheel with PARDISO.

The Apple Silicon standalone build uses `packaging/macos/build-shrecc-wheel.py` to build SHRECC from the checksum-verified 0.2.0 source. The local wheel records its `+activityhub.1` version in saved runs. Its legacy validation helper uses SciPy and its hourly assessments use Brightway's UMFPACK solver. The build keeps this adaptation local until an upstream release can install on Apple Silicon.
