---
title: Database Products
parent: Panes
---

<div class="image-container">
<div>
    <h1 class="fs-9">Database Products pane</h1>
    <p class="fs-6 fw-300">The Database Products pane shows what nodes are in the currently selected database.</p>
</div>
<img src="../../assets/panes-database-products.png" width="250"/>
</div>

## Elements
### Quick Search
A search bar at the top of the pane allows you to quickly filter and find specific database products by typing keywords. You can also build complex queries by using an equal sign (`=`) before a Pandas query syntax.

Use **Search Project** in the shared toolbar to search across databases. With **Fuzzy search** enabled in Settings, Activity Hub looks for close spellings when there is no literal match.

When **Fuzzy search** is enabled, the database search also suggests words from that database as you type. Click a suggestion to search with it, or use the arrow keys and press Enter. Press Escape to dismiss the suggestions.

### Products View
The Products view shows the Activities in the selected database. The table displays elementary-flow categories and product properties when the matching rows contain them. A product property column shows the amount and unit. Select its heading to sort by amount. Activity cards show elementary-flow categories.

Open **Activity table options** in the table or card view to choose a node type, filter by one or more fields, or group the matching Activities by a field such as unit, category, or product property. In the table view, use **Columns** to choose which fields to display. Filters and grouping apply across pages. Activities you select stay selected when filters or a collapsed group hide them.

To filter by a property amount, use an expression such as `=property_mass >= 5`. For a property name with spaces, use backticks around the full field name, as in ``=`property_Economic value` >= 5``.

If the database is based on the [Functional SQLite backend](../../advanced-topics/multifunctional-databases), the default view shows products and wastes grouped by their processors.

Use the checkboxes to select rows, or choose **Select this page**. You can also press Ctrl+A or Command+A while focused on the table to select the page. The selection stays in place as you sort or move between pages. Running a new search clears it.

## Actions
### Open Process
Select an Activity name to open its details. To open several selected rows together, choose **Open selected Activities**. For Functional SQLite products and wastes, this opens the producing process once, even when several selected rows share it.

### New Process
Right-click in the Products view and select "New process" to create a new process in the currently selected database. You will be prompted to enter a name, product name, unit, and location for the new process, after which it will be created and opened in the Process Details Page.

### Duplicate Process
Select one or more rows from the same database and choose **Copy processes to database**. Review the processes, choose a writable destination, and select **Copy processes**. Choose the source database as the destination to duplicate in place. Selecting several products or wastes from one process copies their producing process once. The copied Activities open when the copy finishes.

You can also drag a selected process or product name onto **Databases** to open the destination chooser. To use the clipboard, choose **Copy selected inventory**, open a writable database in the same Project, click the Activities panel, and press Ctrl+V or Command+V. The receiving database is selected in the review.

### Delete selected Activities
Select rows and choose **Delete selected Activities**, or press Delete while the inventory table has focus. Review the Activities and affected exchanges, impact categories, and calculation setups before confirming. Deletion is permanent.

If you select a product or waste, **Delete selected Activities** removes that output and keeps its producing process. Choose **Delete producing processes** to remove those processes and all their outputs. Selecting a process row also removes its products and wastes.

For elementary flows, the review shows exchanges and characterization factors that reference the selected flows. Confirming removes those references from the Project.

### Create Setup
Select products or wastes and choose **New setup from selection**. Enter a setup name. Each selected reference flow gets its own row. Activity Hub uses the stored production amount when there is a single production exchange.

### SDF to Clipboard
Choose **Copy selected for scenario file** to copy the selected exchanges as tab-separated data for a [Scenario Difference File](../../advanced-topics/scenario-calculations.md).

### Copy inventory to a spreadsheet
Choose **Copy selected inventory** to copy Activity metadata and exchanges in spreadsheet format. Select rows from one database at a time. With the selection focused, Ctrl+C or Command+C also copies the inventory.
