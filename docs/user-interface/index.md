---
title: User interface
nav_order: 5
---

# User Interface
{: .fs-9 }

Activity Hub opens on **Hub** in a resizable window sized to fit your display. Use the **Project** menu to open or create a Brightway project. Workspaces share that project, and a workspace can use its calculation setups as inputs. Each workspace has its own assessment settings and results. Use **Full screen** in the toolbar to expand the window and press **Esc** to return.

The **Brightway project** panel on Hub shows the current project. Use **Switch project** to open another project or **Calculation setups** to open or create a setup in Activity Browser.

Use the left sidebar to switch workspaces. On **Hub**, **Explore workspaces** describes what each tool does and opens it directly. **Open sample setup** starts a hands-on example that sends a reference flow from Activity Browser to edges.

- **Life-cycle modelling** includes Activity Browser.
- **Scenario modelling** includes Premise, SHRECC, and Regioinvent.
- **Impact assessment** includes edges, Pathways, and TRAILS.
- **Datasets** includes BrightPath and CLIC.

Above each workspace, **Repository** and **Documentation** open the tool’s source and guide. **Report an issue** opens the tool’s issue tracker or, for SHRECC, starts an email draft to its maintainer. Specialist workspaces use the packages installed with Activity Hub. The toolbar shows the installed version. If a workspace library is unavailable in the installation, its workspace explains the problem.

Activity Hub checks installed libraries for newer releases as you browse workspaces and refreshes the active workspace’s check hourly. **Update available** opens the release information when a newer version is found. The built-in Activity Browser workspace checks Activity Hub releases, and the other workspaces check PyPI.

Select **Activity Browser** to manage your databases, build calculation setups, or return to your open tabs. The active Brightway project is visible in the header across workspaces.

Use **Open in edges** on a calculation setup to review its active reference flows. To start with specific rows, select them and right-click **Open in edges**. Review the quantities, choose a regionalized method, and run the assessment. Separate setup rows produce separate scores. A composite row produces one score. The exchange table reports which exchanges received a factor and shows their amounts, factors, and impacts. Use **Refresh from calculation setup** to apply later edits from the source.

Choose **Set as hub reference flow** to display a flow in the header. To explore an example, use **Open sample setup** on Hub or **View sample** in a specialist workspace.

- **Premise** takes a project source database and biosphere plus an IAM model, pathway, and year. Review the prepared scenario and name it to publish it to Brightway. **Review and copy calculation setup** lets you inspect provider substitutions for a published scenario. Separate export actions produce TRAILS and Pathways packages.
- **TRAILS** opens a temporal package and shows its model, pathway, and years. Choose a provider, start year, amount, and impact category. Results show impact totals by year and inventory totals by elementary flow and year. To carry the amount of a Brightway reference flow, right-click the flow in a calculation setup and choose **Open in TRAILS**, then confirm a package provider.
- **Pathways** opens a scenario package and lists its models, pathways, regions, years, and variables. Select the combinations and impact categories to assess. The workspace previews the selection count and can save the result as Parquet.
- **SHRECC** uses a project background with Energy Charts or TYNDP data. Select countries, years, and a time range or consumption profile. Choose whether to include network infrastructure from the background. Calculate hourly impacts with project impact categories using a runtime with UMFPACK or PARDISO, or prepare an annual or monthly inventory to publish to Brightway.
- **Regioinvent** previews the inputs and outputs for regionalizing a project’s ecoinvent database with BACI trade data.
- **BrightPath** previews the conversion of a foreground inventory from Brightway Excel to SimaPro CSV, with a validation step before export.
- **CLIC** uses the CLIC plugin package from its **Repository** link. Search published datasets, select exact versions, confirm a classic single-output ecoinvent background and biosphere, and enter a CLIC export token. Review included datasets, licences, conversion warnings, and exchange links before publishing. Resume unfinished exports from their originating project.

Open **Project outputs** to review the active project's saved results, database receipts, and packages. Select a record to inspect its source and runtime version, then use **Open output**. If a saved file moves, **Relink original file** verifies its identity at the new location. Return to the originating project to publish a prepared database.
