# Use the Activity Hub installation for workspace jobs

Workspace jobs use Activity Hub's Python and installed dependencies. The desktop checks tool availability when a workspace opens. A separate process retains cancellation and a stable working snapshot of the Brightway project.

Activity Hub declares workspace libraries in its package metadata as compatible upstream builds become available. The repository pins the Premise source revision that provides both package exporters. Each saved run records the tool version that executed it.

The Python 3.12 editable install resolves BrightPath, CLIC, edges, Pathways, Premise, Regioinvent, and TRAILS together. Activity Hub uses the Brightway 2.5 extra for Regioinvent and pins the TRAILS 1.2.0 release commit. SHRECC 0.2.0 is declared for x86-64 Linux and Windows because its unconditional PARDISO dependency pulls in Intel MKL. A native macOS install needs an upstream SHRECC build with conditional PARDISO packaging. Hourly SHRECC calculations on macOS use the UMFPACK solver in Brightway.
