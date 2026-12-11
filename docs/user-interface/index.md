---
title: User interface
nav_order: 5
---

# User Interface
{: .fs-9 }

Activity Hub opens in your browser. The toolbar stays visible as you scroll. Use **Project** to switch Brightway Projects, **Search Project** to find Activities, **Project outputs** to open saved work, and **Jobs** to follow a run. In a narrower window, find **Manage Projects**, **Settings**, and the other shared actions under **More**.

The **Open views** bar keeps Activities, calculation setups, and results within reach. It starts at the top on a fresh installation. **Settings** lets you change its position, choose a **Startup view**, and select the pages and **Hub** panels shown at startup.

Select a tool in the sidebar to open its Workspace. Select **Workspaces** to browse the tools and examples. **Sample calculation setup** starts an example that sends a reference flow from Activity Browser to edges. **Demonstrations** shows the Regioinvent and BrightPath examples.

Above each workspace, **Repository** and **Documentation** open the tool’s source and guide. **Report an issue** opens the tool’s issue tracker or, for SHRECC, starts an email draft to its maintainer. Specialist workspaces use the packages installed with Activity Hub. The toolbar shows the installed version. If a workspace library is unavailable in the installation, its workspace explains the problem.

Activity Hub checks installed libraries for newer releases as you browse workspaces and refreshes the active workspace’s check hourly. **Update available** opens the release information when a newer version is found. The built-in Activity Browser workspace checks Activity Hub releases, and the other workspaces check PyPI.

Select **Activity Browser** to browse **Databases**, **Impact categories**, and **Calculation setups** beside your work. Use **Open full view** for more room or to manage the selected section. Open **Project Parameters** from the same pane. Each Workspace has its own settings and results and can use inputs from the active Project.

In a calculation setup, use **Send to** to open the setup in edges or TRAILS. Open a reference-flow row’s **Actions** to send that row to edges. In a composite demand, use the actions beside an individual flow to send that entry to TRAILS. To send several rows to edges, select them in **Reference flows** and choose **Open selected rows in edges**. Review the quantities, choose a regionalized method, and run the assessment. Separate setup rows produce separate scores. A composite row produces one score. The exchange table shows which exchanges received a factor, along with their amounts, factors, and impacts. Use **Refresh reference flows** to apply later edits from the setup.

Choose **Set as Hub reference flow** to display a flow in the header. Select **Sample** on a workspace card to explore an example.

- **Premise** takes a project source database and biosphere plus an IAM model, pathway, and year. Review the prepared scenario and name it to publish it to Brightway. **Review and copy calculation setup** lets you inspect provider substitutions for a published scenario. Separate export actions produce TRAILS and Pathways packages.
- **TRAILS** opens a temporal package and shows its model, pathway, and years. Choose a provider, start year, amount, and impact category. Results show impact totals by year and inventory totals by elementary flow and year. Use **Open flow in TRAILS** on a calculation setup to carry the amount of a specific Brightway reference flow, then confirm the package provider.
- **Pathways** opens a scenario package and lists its models, pathways, regions, years, and variables. Select the combinations and impact categories to assess. The workspace previews the selection count and can save the result as Parquet.
- **SHRECC** uses a project background with Energy Charts or TYNDP data. Select countries, years, and a time range or consumption profile. Choose whether to include network infrastructure from the background. Calculate hourly impacts with project impact categories using a runtime with UMFPACK or PARDISO, or prepare an annual or monthly inventory to publish to Brightway.
- **Regioinvent** previews the inputs and outputs for regionalizing a project’s ecoinvent database with BACI trade data.
- **BrightPath** previews the conversion of a foreground inventory from Brightway Excel to SimaPro CSV, with a validation step before export.
- **CLIC** combines dataset, author, and CLIC project search, with filters and ordering across the full set of results. Preview exact published versions and compare up to three side by side. The Brightway Project remembers its import selection and comparison picks. Choose a compatible ecoinvent background and biosphere, then use the **Import summary** to check the captured inputs and links before publishing. Resume unfinished exports from their originating Project.

In CLIC, open **Connection** to enter an export token. **Remember token** saves it in your system credential store. **Use saved CLIC token** also works with credentials saved by the desktop plugin. Use **Forget token** to remove that credential.

Open **Project outputs** to review the active project's saved results, database receipts, and packages. Select a record to inspect its source and runtime version, then use **Open output**. If a saved file moves, **Relink original file** verifies its identity at the new location. Return to the originating project to publish a prepared database.
