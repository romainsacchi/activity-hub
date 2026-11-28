# Keep workspace handoffs and outputs with their Brightway project

A workspace handoff captures the selected reference flows and amounts until the user explicitly refreshes them, so later edits to a calculation setup cannot silently change the receiving workspace's inputs. Jobs can finish after a project switch and stay associated with the project in which they started. Publishing a database requires returning to that project and confirming the destination, so switching projects cannot redirect a write.

## Consequences

- Project outputs persist across restarts. Records keep the source, inputs, settings, and tool version and open the original database, package, or result.
- A running job uses a stable view of its input databases. The user can switch projects and continue editing unrelated databases while it runs.
- Publishing a prepared database requires a free name in its project. The prepared output stays available while the user chooses a new name.
- If a package or result file moves, its record is marked missing. Relinking verifies the identity of the original file. A different file gets a separate output record.
- TRAILS and Pathways can open externally produced packages. Validate the package contents for the intended reader and show the scenarios it contains before opening it.
- A TRAILS package covers one model and pathway across years. Route a multi-pathway package to Pathways when it matches the Pathways format.
- Users can cancel local runs. Quitting with an active local run requires confirmation, and cancelled runs produce no published output. CLIC export jobs can be resumed from their originating project.

## Workspace consequences

- CLIC offers to open an existing import when its dataset versions and background match. The user can also deliberately import a separate database.
- SHRECC calculates hourly impacts and publishes annual or monthly inventories through separate actions that share the selected background and time profile.
- Pathways shows the selected scenarios, regions, years, variables, impact categories, and number of combinations before a run.
