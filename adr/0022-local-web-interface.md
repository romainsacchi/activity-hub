# Open Activity Hub in a regular browser tab

A dedicated launcher starts a local Python service and opens Activity Hub in a regular browser tab. This gives the web interface room for richer visualizations while keeping Brightway projects and calculations on the user's machine. The finished release ships the browser interface and local service, with the current desktop workflows as the reference for feature parity.

## Consequences

- Keep the existing Project and workspace structure, recognizable sidebar, and light and dark themes. Use aligned columns and clear selection states in dense tables. Give linked charts and detail views room to work together. Review Activity Details, LCA Results, and Project outputs in the browser with representative data before extending the design across the app.
- The `activity-hub` command and installed desktop launchers start or reopen the web app in the system's default browser. Upgrading uses the existing Brightway data directory in place, including its Projects, calculation setups, parameters, and registered outputs.
- The first usable preview opens an existing Project, edits an Activity's flows, runs an existing calculation setup, explores a contribution plot, and exports results. Use a representative dense inventory to assess editing and results exploration.
- Browser tabs share the active Project. Switching Projects updates all tabs and requires confirmation before discarding unsaved edits. Jobs and their outputs stay with the Project where they started, as in [ADR 0019](0019-project-scoped-workspace-handoffs.md).
- An inventory worker owns its originating Project during the final Excel, Brightway package, or ecoinvent write. Jobs and other Projects remain usable. The service refreshes the Project metadata before allowing other operations on that Project to resume. An optional ecoinvent LCIA workbook remains available in Jobs for review against the originating Project's biosphere.
- The local service keeps running when its browser tabs close. Reopening Activity Hub shows the current job status. **Quit Activity Hub** stops the service and requires confirmation if jobs are running.
- A Project backup captures the Project files and committed SQLite data before its worker compresses the Brightway archive. The completed download stays with the originating Project for the service session.
- Project restore workers download or unpack archives into a private directory on the Brightway data volume. Review and registration happen in the originating Project. Final registration checks the current Project name and asks before switching away from unsaved edits.
- Preserve the Regioinvent and BrightPath demonstrations and the workflows of the existing live integrations.
- Verify launch, Project access, file import and export, and calculations on Windows, macOS, and Linux. Design for desktop-sized browser windows. Check keyboard editing, clipboard operations, imports, downloads, and interactive charts in Chromium, Firefox, and Safari.
- Web previews can ship during the migration. Capture the desktop baseline before removing the Qt frontend and its dependencies. Verify the web app against that baseline on representative Brightway Projects, including calculations, saved data, file interchange, job cancellation and recovery, workspace handoffs, and the keyboard and clipboard workflows used for model editing.
