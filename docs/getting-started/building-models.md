---
title: Building models
parent: Getting started
nav_order: 4
---
# Building your system models
{: .fs-9 }

Connecting elementary flows, products and processes through edges.
{: .fs-6 .fw-300 }

In Brightway and Activity Browser system models are defined by linking `nodes` (Processes, Products, and Elementary Flows) through `edges`. Edges represent quantitative relationships between nodes, such as a process producing an amount of product or consuming an amount of elementary flow. By connecting these nodes with edges, you can create a detailed representation of your system.

## Creating nodes
To create nodes in your database, you can use the Activity Browser interface. Open your database, right click to open the context menu and click on the **New process** button to create a new process node. You will be prompted to enter details such as the name, location, and unit of the process.

{: .note-title }
> Implementation detail
> 
> This action will create two nodes: a **Process** node and a **Product** node. The Process node represents the activity or operation, while the Product node represents the output of that process. [Advanced info on backends and node types](../advanced-topics/multifunctional-databases/index.md).

After creating the process, the **Process details page** will open. Here you can view and edit details of the process and see what it consumes and produces.

In the browser, Activity Details shows the Activity type, location, unit, and any read-only status above its actions. Use the **Flows**, **Description**, **Graph**, **Parameters**, **Consumers**, and **Data** tabs to switch between the views available for that Activity.

In **Edit details**, type in **Location** to see matching locations from the active Project. Choose a suggestion with the pointer or with the arrow keys and Enter. You can also enter a new location.

## Creating edges
Edges connect an input node and an output node and have an amount. In Activity Details, open **Find providers to drag** and search for products, wastes, or elementary flows. Drag a provider onto the **Inputs** or **Outputs** table. To add several flows at once, select providers and drag one of them. Each new flow starts with an amount of 1 in magnitude.

To add another link to a provider already in the table, drag the handle beside its name. Hold the pointer near the top or bottom of the browser window during the drag to scroll to the other table.

Drop natural resources on **Inputs** and emissions on **Outputs**. When you hover over a table that accepts every selected provider, it highlights and shows the action the drop will perform. Drop a product on **Inputs** to consume it or on **Outputs** to substitute its production. For waste, **Inputs** substitutes waste treatment and **Outputs** adds waste treatment. A saved change to the sign of an amount moves the flow to the appropriate table.

In the browser, open **Add flow** and choose **Input link (product or waste)** or **Output link (product or waste)**. Enter the amount. Activity Hub uses the selected product or waste to set the exchange type and sign, including links to waste treatment and substitutions.

To replace an existing provider, open the flow’s **Actions**. Choose a field under **Change only**, then select **Find providers**. For example, **Location** finds providers with the same name, product, database, categories, and node type. Choose a match and select **Relink flow**. The exchange type and amount stay the same.

In the **Inputs** and **Outputs** tables, use the **Select** column to work with several flows at once. You can open their providers together, copy the selected rows for a Scenario Difference File, or delete the selection in a writable database. To remove a functional flow, delete its product or waste from the producing process.

Right-click a flow to open its provider, copy it for a scenario file, or delete it where editing is allowed. Use **Open producing process** to go directly to a product’s producer or the process that treats a waste. With the row’s **Actions** button focused, press **Shift+F10** to open the menu and use the arrow keys to move between actions. Opening the menu on a selected row applies the action to the selection. On a writable functional process, the menu also offers **Create product** and **Create waste**.

Open **Flow columns** to choose the fields you want to see, including provider details, formulas, comments, uncertainty, and available product properties. Your choice stays with this browser when you reload. To change a flow comment in a writable database, use **Actions** and select **Edit comment**.

Select a column heading to sort **Inputs** or **Outputs** independently. Select it again to reverse the order. Amounts, allocation factors, and product properties sort numerically. Your selected rows and unsaved edits stay with their original flows. When either table is long, drag the divider to give it more space. You can also focus the divider and resize with Up and Down.

## Sort Activities in the browser preview

Open a database or select **Search Project**. In the table, select a column heading to sort all matching Activities. Select it again to reverse the order. If you have grouped the Activities, the sort applies within each group.

To open **Search Project** and focus **Find Activities** from another view, press **Ctrl+Shift+F** or **Command+Shift+F** on macOS. If Activity Details has an unsaved flow edit, cancel the confirmation to keep editing or accept it to discard the edit and open search.

Right-click a row or card, or focus one of its buttons and press **Shift+F10**, to open its inventory actions. A menu opened on a selected row applies to the selection. On an unselected row, it applies to that row only. Use **Duplicate here** to copy processes in their source database, or **Copy processes to database** to choose a writable destination. To jump from the inventory to **Find Activities**, press **Ctrl+F** or **Command+F** on macOS.

## Trace suppliers and consumers in the browser preview

In Activity Details, open **Consumers** to see each exchange that uses the Activity’s product, waste, or elementary flow. Select a column heading to sort all the exchanges, and use **Next** or **Previous** when the list spans several pages. Select a process name to open that process. To open several receiving processes together, select their exchanges and choose **Open selected consumers**. Each process opens once, even when you select several of its exchanges.

Open **Consumer table options** to filter a column by text. Apply a filter to another column to narrow the same list further. Use **Group consumers by** to arrange the matching exchanges under expandable headings, or **Columns** to show and hide individual fields.

Select **Graph** in Activity Details to open Graph Explorer. It starts with the process and up to ten of its listed connections on each side. Select a process to inspect its connections. Select a card for hidden suppliers or consumers, or use **Show next counterparts**, to reveal up to ten more. Turn on **Show all connections among visible processes** to see additional links between the processes already displayed.

Use the triangles beside a process to expand or collapse either branch. You can also select a flow line leading to a hidden group to reveal its counterparts. Right-click a process card to open its Activity Details. Alt-click a card, or select it and press Delete, to remove it from the view. The starting process stays visible and the underlying inventory stays intact.

Select **Fit graph** to see the entire network, or zoom in and drag the graph background to inspect a branch. **Reset graph** returns to the starting process and its initial connections. Use **Open Activity Details** to follow the selected process, or **Add flow** to edit it if its database is writable.

Use **Find providers to drag** and drop providers on the graph to add flows to the starting process. The drop target names that process even while you inspect another process in the graph. A dropped product adds a consumption link. Elementary flows appear on **Inputs** or **Outputs** in Activity Details according to their direction.

## Inspect Activity data in the browser preview

Open an Activity and select **Data** to inspect its stored fields and the fields of any products or wastes it produces. Select **Edit** beside a field to change its value. Use quotes around text values. Edit fields inherited by a product, such as location, on the producing process.

Open **Activity Data table options** to filter by field, value, or Activity. The filters apply together. Use **Group data by** to change the expandable headings and **Columns** to show or hide fields such as the database and node ID. Your filters stay applied when you save an edit.

In a read-only database, open **Actions** beside a flow to read its formula or select **Uncertainty and pedigree** to inspect and preview its saved distribution.

Select **Parameters** from Activity Details to see the parameters for the Project, the Activity’s database, and its parameter group. Use the add button in the relevant section to create a parameter in that scope. The **Parameters** item in the main navigation shows parameters across the whole Project.

Open **Parameter table options** to combine column filters, change the grouping, or choose which columns to show. Database and Activity parameters start grouped by database or Activity group. The table keeps your filters and grouping when you save an edit.

Parameter tables show the saved uncertainty distribution and its settings. Choose **Inspect uncertainty** for a parameter in a read-only database, then select **Preview distribution** to see its curve. For a parameter with a formula, the amount is calculated from the formula. Clear the formula in the editor to enter a fixed amount.

When you edit a parameter or flow formula, Activity Browser suggests parameters available at the cursor and shows their current values and scopes. Click a suggestion, or highlight it with the arrow keys and press Enter or Tab to insert it. Use the editor’s save button to apply the formula.

Use the **Select** column and **Delete selected parameters** to remove several parameters in one operation. Review the confirmation before deleting. If a formula outside the selection still uses one of the parameters, the selection stays intact.

In the Project’s **Parameters** view, **Parameterized flows** lists the flow formulas registered in Brightway and their calculated amounts. In a writable database, select a row’s formula, comment, or uncertainty to edit it in place. For a read-only database, select the uncertainty to inspect the saved distribution.

Use **Parameterized flow table options** to filter the list by formula, amount, or another column, group the matches, or show and hide columns. Select a column heading to sort the matching flows.

Select the process name to open Activity Details with that flow selected in **Inputs** or **Outputs**. If a formula is missing from the list, find the flow in Activity Details and select **Edit or clear formula**. Apply the formula to rebuild its link, or clear it and choose whether to keep the calculated amount.
