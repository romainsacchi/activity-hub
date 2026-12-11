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

In edges, open **Setup** to run a saved calculation setup or choose **One-off reference flow** to select a product or waste and enter its quantity. Review the provider and amount, select an installed method or upload a custom method JSON file, and select **Run regionalized LCIA**. If a captured provider has been deleted, edges marks the affected row before running the assessment. Refresh a saved setup or review a new one-off provider to update the capture. Completed assessments are saved in **Project outputs**.

In edges **Results**, choose **Consumer** or **Supplier** geography. Select a place on the map or in **Geographies** to inspect its exchanges, factors, and impacts. The map works offline. With the map or ranked list focused, use the arrow keys to move between places and press **Enter** to select one. From the selected row, press **Tab** to reach **Inspect exchanges**. Locations without a corresponding shape are marked **Unmapped** and remain in the list and the score. When edges supplies a weighted fallback breakdown, **Method-weighted countries** shows the allocation reported by the method alongside the recorded consumer location and amount. The coverage summary counts weighted country components separately from inventory exchanges.

Use **Filters and sorting** to narrow the view. In the inspector, use **Sort exchanges** to order the rows and **Show dataset keys** to identify their suppliers and consumers. **Export results** downloads the geographic summary, selected region, or complete exchange audit. Exchange CSVs include separate units for the recorded amount and impact.

Choose **Set as Hub reference flow** to display a flow in the header. Select **Sample** on a workspace card to explore an example.

- **Premise** takes a project source database and biosphere plus an IAM model, pathway, and year. Review the prepared scenario and name it to publish it to Brightway. **Review and copy calculation setup** lets you inspect provider substitutions for a published scenario. Separate export actions produce TRAILS and Pathways packages.
- **TRAILS** opens a temporal package and shows its model, pathway, and years. Choose a provider, start year, amount, and impact category. Results show impact totals by year and inventory totals by elementary flow and year. Use **Open flow in TRAILS** on a calculation setup to carry the amount of a specific Brightway reference flow, then confirm the package provider.
- **Pathways** opens a scenario package from a file or from Project outputs. Search for variables and check their demand units and available combinations. Use **Comparison preset** to choose a variable, IAM model and IAM region, then adjust the pathways and years before running. Choose **Regular LCIA** or a compatible bundled **edges** method. Setup shows the combination count and flags compatibility issues before you run.

  Results opens on a comparison of pathway impacts over time. Select a point to see its exact value and breakdown by activity category and inventory location. Gaps show years without computed results. A computed zero appears on the zero line. Failed and skipped combinations appear in the latest assessment attempt, and the previous completed assessment remains available. Use the exact results table or download Parquet, and reopen an assessment from Project outputs to return to its saved chart selection.
- **SHRECC** uses a project background with Energy Charts or TYNDP data. Select countries, years, and a time range or consumption profile. Choose whether to include network infrastructure from the background. Calculate hourly impacts with project impact categories using a runtime with UMFPACK or PARDISO, or prepare an annual or monthly inventory to publish to Brightway.
- **Regioinvent** previews the inputs and outputs for regionalizing a project’s ecoinvent database with BACI trade data.
- **BrightPath** previews the conversion of a foreground inventory from Brightway Excel to SimaPro CSV, with a validation step before export.
- **CLIC** combines dataset, author, and CLIC project search, with filters and ordering across the full set of results. Preview exact published versions and compare up to three side by side. The Brightway Project remembers its import selection and comparison picks. Choose a compatible ecoinvent background and biosphere, then use the **Import summary** to check the captured inputs and links before publishing. Resume unfinished exports from their originating Project.

In CLIC, open **Connection** to enter an export token. **Remember token** saves it in your system credential store. **Use saved CLIC token** also works with credentials saved by the desktop plugin. Use **Forget token** to remove that credential.

Open **Project outputs** to review the active project's saved results, database receipts, and packages. Select a record to inspect its source and runtime version, then use **Open output**. If a saved file moves, **Relink original file** verifies its identity at the new location. Return to the originating project to publish a prepared database.
