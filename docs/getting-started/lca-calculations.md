---
title: LCA calculations
parent: Getting started
nav_order: 5
---
# Doing LCA calculations
{: .fs-9 }

Define the functional units, select impact assessment methods, and run LCA calculations.
{: .fs-6 .fw-300 }

Once you have built your system model, you can proceed to perform Life Cycle Assessment (LCA) calculations. This involves defining the functional units, selecting appropriate impact assessment methods, and running the calculations to evaluate the environmental impacts of your system.

In Brightway and Activity Browser, LCA calculations are performed using **Calculation Setups** in which you combine a functional unit with one or more impact assessment methods. You can create, manage, and run calculation setups directly from the Activity Browser interface.

## Creating a calculation setup
Open **Activity Browser**, select **Calculation setups** in its browser pane, choose **New setup**, enter a descriptive name, and select **Save setup**.

To create a setup with products already included, open **Find products to drag** and drop the products onto **Saved setups**. From inventory, drag the **+** beside a product onto **Activity Browser** in the sidebar or onto the **Calculation setups** tab in the browser pane. You can also select **+** to open the naming form directly. Enter a name and save. Each dropped product becomes an enabled reference-flow row with an amount of 1.

Open **Find reference flows to drag** or **Find impact categories to drag**, search, then drag a result to its table. To add several items at once, select them and drag one of the selected results. Each product becomes a separate reference-flow row with an amount of 1. Use **Add reference flow** to combine several products or wastes into one demand or to enter a different amount. Use **Add category** to choose an impact category with the keyboard.

Use the handles in **Select / move** to select rows. Choose **Remove selected rows** to remove them together. In **Reference flows**, choose **Open selected processes** to open their providers or **Open selected rows in edges** to review the selected, included demands in the edges workspace. A composite demand stays together in the handoff.

To reorder a table, drag a handle above or below another row. To move several rows together, select their handles and drag one of the selected rows. Use **Move up** or **Move down** to move a row with the keyboard. A row keeps its inclusion setting and all products in a composite demand move together.

Open **Reference flow table options** or **Impact category table options** to filter by column, group matching rows, or show and hide columns. A composite demand appears when one of its entries matches all filters, and the whole demand stays together. Grouping changes the display. Moving a row changes the saved setup order.

Select **Run calculation** to calculate the included reference flows and impact categories. The completed run opens in **Process contributions**, where you can see the case score and signed ranking.

If another tab saves changes to the setup, reopen it to review the new reference flows and impact categories before running it.

A newly opened setup starts in **Standard** mode. This uses the current inventory and parameter values, even when the setup has saved scenario files. To use those files, set **Calculation mode** to **Scenario**, review the included scenarios, and select **Run calculation**. Switching back to **Standard** keeps the files and their selections. The **Run** shortcut in the calculation setup list runs the standard calculation.

## Explore results

Open **Calculation setups** and select **Run** next to a setup. The results toolbar opens **LCA scores**, **Inventory**, **Elementary flow contributions**, **Process contributions**, **Contribution Tree**, **Sankey**, **Monte Carlo**, and **Sensitivity Analysis** for that calculation. To reopen a finished calculation, go to **Jobs** and select **Open results**.

A **Result case** is one reference flow, impact category, and scenario within a completed calculation run. The two contribution views, **Contribution Tree**, **Sankey**, and **Sensitivity Analysis** share that case. Use **Previous result case** and **Next result case** to revisit recent choices. Each run keeps its own case and each case keeps its selection while the run is open. A Results link reopens the case while the calculation is still available in the local service.

When the score comparison table is wider than the window, focus it and use the Left and Right arrow keys to see the remaining columns.

The **Open views** bar keeps Activities, impact categories, calculation setups, and results available while you work in a Project. Select a result to return to its last Results view. While that calculation is open, the score, inventory, and contribution views keep their filters, comparison choices, and chart or table display as you switch views. Use the close button beside an entry to remove it from the bar. Switching Projects starts a fresh list.

Use **Settings → Appearance → Open views position** to place the bar above, below, or beside the current view. In a narrow window, a left or right setting displays the bar above the view until there is room beside it.

Drag a view button in the Results toolbar or **Open views** to change its position. With the button focused, press **Alt+Left Arrow** or **Alt+Right Arrow** in a horizontal bar, or **Alt+Up Arrow** or **Alt+Down Arrow** when the bar is beside the view. On macOS, use Option as Alt. Each open calculation keeps its own Results order.

In **Inventory**, choose **Biosphere flows** or **Technosphere flows** to compare quantities across all reference flows for the selected scenario. Filter biosphere flows by characterization-factor coverage and hide rows whose quantities are zero for every reference flow. Copy the filtered table or download it as CSV or Excel. Select **Inspect one reference flow** to group or chart its biosphere flows. Rerun a calculation saved by an earlier preview to generate its comparison table.

Open **Column filters and sorting** to combine text matches and numeric ranges across columns. Select a table heading to change the sort order. Hold Shift while selecting another heading, or turn on **Keep existing sort columns**, to add a secondary sort. Downloads follow the applied filters and sort order.

In **LCA scores**, choose the comparison and switch between the table and plot. For a contribution view, select **Compare contributions** to compare reference flows, impact categories, or available scenarios, and use **Inspect one result** to return to the individual rows. The comparison export follows the selected controls. Use **Copy plot image** to paste the displayed chart as a PNG, or download it as SVG or PNG. Table copy actions use tabs between fields so they paste into separate spreadsheet columns.

In **LCA scores**, choose a **Score to open**, then select **Open this result** to inspect its contributions. In **Inventory**, use the displayed scenario and choose the reference flow and impact category for the handoff. Browsing a comparison or changing its settings leaves the shared case as it was.

**Elementary flow contributions** and **Process contributions** start with a signed ranking and the full filtered table. The chart and table sit side by side when the Results pane is wide enough. The table shows the impact value and unit beside each contributor name. Bars extend from zero in the direction of each contribution, ordered by impact magnitude. Coverage uses the sum of absolute impacts in the filtered rows. The plot reports omitted positive and avoided contributions separately. **Values → Share of displayed absolute total** expresses each signed value as a percentage of that same magnitude. Image exports include the plotted ranks and their case. Table exports include every filtered row across all pages.

Select a mark or a contributor name to inspect its provenance. From **Process contributions**, use **Follow in Contribution Tree** or **Follow in Sankey** to carry the exact process to that view. When several Tree visits use that process, the Tree highlights the visible matches and remembers the visit you chose. Use **Reveal selected process** to show matches already calculated and the paths to them. If the process has yet to be reached, change the traversal cutoff or target and select **Adjust**.

In the score, inventory, contribution, Monte Carlo iteration, and sensitivity tables, select a cell and hold Shift while selecting another cell to extend the range. You can also move with the arrow keys and hold Shift to extend the selection. Hold Ctrl or Command while clicking to toggle individual cells or select a linked name without opening it. In a table with several pages, change pages and Shift-click to extend the range. Ctrl+A or Command+A selects the whole filtered table.

Press Ctrl+C or Command+C to copy the selected rows and columns. Use **Copy selected cells with headings** or add Shift to the shortcut to include the column headings. The copy uses the underlying numeric values.

Contribution comparisons rank each contributor by the mean of its squared values across the selected cases. Zero values and values excluded by the cutoff are skipped when ranking. The table, chart legend, and exports use the same contributor order.

Use **Settings → Appearance → Plot palette** to change series colors in score comparisons, contribution comparisons, Monte Carlo, and Sensitivity Analysis. The selected colors are included in chart downloads.

**Contribution Tree** starts with **Branch rows**. Each visit has its own row, with its direct and cumulative impact beside the process name. The bars share a signed scale, and selecting a row shows that visit’s path above the table. Choose a different **Plot** to see a tier diagram, sunburst, treemap, or network. Traversal tables export the visible visits and selected row.

**Sankey** starts with the **Focused process** and its shown suppliers and consumers. In a wide Results pane, the link inspector sits next to the graph. It distinguishes the process’s solved direct impact, each link’s signed path impact, and the amount and unit of the physical exchange. Use **Full overview** to see the full displayed network or to plot aggregated processes. Both views report how much of the traversal is displayed and how much has been calculated.

Both views start at the reference flow. Use **Adjust** to show a tier depth, filter by minimum path impact, or seek a cumulative share of direct impact. Changing the policy sets its default target. Sankey counts the solved direct impact of each unique process toward cumulative coverage.

Select a process and use **Expand suppliers** to reveal its next upstream tier. Opening a branch calculates any suppliers it needs from the original calculation. **Collapse suppliers** hides that branch, and **Show all** reveals all processes calculated so far.

In **Sankey**, the triangle on a process card expands or collapses its suppliers directly. Right-click an individual process card, or focus it and press **Shift+F10**, to open its **Activity Details** action.

Select **Stop** during an adjustment to keep the part of the graph already calculated. You can navigate it, export it, or reopen the **Partial result** from **Jobs**. If you stop before the traversal has reached any processes, or while it is expanding a branch, the previous graph stays open if one is available.

Use **Fit graph** to see the full plot, or zoom in and drag the background to inspect a branch. In **Sankey** or the Contribution Tree’s **Tree** plot, choose **Flow direction** to arrange suppliers below or to the right of their consumers. Turn **Flow names**, **Absolute impact**, or **Relative impact** on or off to change the link labels. Turn on **Minimap** and click the overview or use its arrow keys to move around a large graph. The graph downloads include the full currently displayed graph and its visible labels, even when you are zoomed in.

If several links meet in a small area, their labels spread out. Labels that need more room appear in a **Flow labels** key below the network with their source and destination processes. The key is included in graph downloads.

With **Color by** set to **Direct impact**, blue process shapes show positive direct impact, green shows avoided direct impact, and unshaded shapes show zero direct impact. In the network plots, red links show positive path impact and green links show avoided path impact. Changing **Color by** to an attribute changes the process colors while preserving the path colors.

In **Contribution Tree**, use **Show plot** and **Show table** to control what you see. **Aggregate plot by** groups the chart while keeping each visible process visit in the table and its export.

The table gives each visit its own row, with product, location, database, and direct and cumulative impact. **Path impact** is cumulative impact as a percentage of the assessment score. **Flow amount** is the amount supplied by that visit, including the starting demand. **Incoming flow** is the amount on its link to the next process. Use **Expand** or **Collapse** in the **Suppliers** column to explore a branch directly from its row.

Run **Monte Carlo** with at least one source of uncertainty, then open **Sensitivity Analysis** and select a completed simulation. The picker shows simulations from the current calculation run and scenario. The shared case supplies the reference flow and impact category. From a Monte Carlo result, **Open in Sensitivity Analysis** opens the exact simulated case.

In **Monte Carlo**, use **Display** to compare score distributions across reference flows, isolate one distribution, or inspect and copy scores from individual iterations. **Sensitivity Analysis** shows delta estimates as points with horizontal confidence intervals. In a wide Results pane, the chart sits next to the input table, which shows the estimate and interval half-width beside each input name. Select a point or table row to inspect its uncertainty and provenance. A source action is available when the report identifies the exact process or elementary flow. Use **Maximum inputs in plot** to change the image scope. The table and data downloads retain all inputs.

Within the Results view, Sensitivity Analysis restores a completed report when you return to the same case, simulation, and cutoffs. The report displays the simulation, scenario, iterations, seed, uncertainty sources, and cutoffs. Use **Jobs** to reopen a report after reloading the browser. The plot filename includes the input limit used for that chart.

In **Monte Carlo**, **Download CSV** and **Download Excel** export the displayed impact category with one column per reference flow. In **Selected reference flow** mode, they export only that flow. The filenames identify the impact category and the scenario used for the simulation. Open **All impact categories** to download the full simulation, including its categories, units, and scenario in the data.

When you change the scenario in **Monte Carlo**, the current results keep their original scenario label until you run the simulation again. A single iteration can be inspected and exported, while Sensitivity Analysis requires at least two iterations with variation.
