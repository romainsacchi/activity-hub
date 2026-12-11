---
title: Pages
parent: User interface
nav_order: 2
---

# Pages
{: .fs-9 }

## Activity Details

Icons beside Activity names distinguish processes, products, waste, and elementary flows. A lock marks a read-only database or Activity.

Use **Activity actions** to copy or delete the Activity, create a calculation setup, or add a functional product or waste where supported. To change the Activity’s details, open **Description** and select **Edit details**. Expand **Edit allocation** when you need to change the allocation basis, properties, or factors.

Open **Flows** to see separate **Outputs** and **Inputs** tables. The arrow beside each heading shows whether flows enter or leave the process. When dragging providers, the receiving table's heading highlights. **Amount** and **Unit** are the first data columns by default, followed by the product or flow, provider, location, and exchange type. The columns line up when both tables show the same fields. The icon next to the product or flow identifies the provider's Activity type. In a narrow pane, the provider details sit under the product. Select a heading to sort its table. In **Flow columns**, choose which details to show in each table. Activity Hub saves both selections and restores them when you relaunch the app.

Amounts show up to six significant digits. Very small and large amounts use scientific notation. Hover over an amount to see its full value, or select an editable amount to work with its full precision. Choose **Save** or **Cancel** in its row after editing. Press Enter in the amount field to save from the keyboard. Select **⋯** in a flow row to open its editor below the table. Select **×** or press Escape to close the editor and return to the row. A **ƒx** symbol marks a formula, and a speech bubble marks a saved comment.

Use the row checkboxes to select flows for batch actions. Focus a checkbox and use the Up and Down arrow keys to move between rows. Use Space to toggle a row, then Shift+Space or Shift-click another checkbox to apply that choice to the range. Press Ctrl+A or Command+A from a row checkbox to select every row in its table.

Right-click a flow or press Shift+F10 from its row to open the flow menu. On a checked row, the menu acts on the checked flows in that table. On an unchecked row, it acts on that flow. Each table shows its selection count and bulk actions when you check rows. When both tables have checked rows, the Flows toolbar also offers actions for the combined selection.

When both tables have many rows, drag the divider between them to give one table more space. With the divider focused, use the Up and Down arrow keys to adjust it.

In an editable process, open **Find providers to drag**, search for providers, then drag a result to **Inputs** or **Outputs**. Select several providers with their checkboxes and drag one of the selected entries to add them together. To reuse providers from existing exchanges, drag the handle beside a provider name. Dragging a checked exchange includes the checked rows from the table where the drag starts. Hold the pointer near the top or bottom of the work area to scroll while dragging.

You can also use two Activity Hub browser windows side by side. Open the inventory in one and the receiving Activity in the other. Select providers in the inventory and drag one of the selected names to **Inputs** or **Outputs**. Both windows must be on the same Project.

Drop products on **Inputs** to consume them or on **Outputs** to substitute their production. Drop waste on **Outputs** to add treatment or on **Inputs** to substitute treatment. Drop natural resources on **Inputs** and emissions on **Outputs**. A mixed selection can be dropped on either table. Products and waste use the destination you choose, while natural resources still appear in Inputs and emissions in Outputs. You can also use **Add flow** to choose a provider without dragging.

## LCA Results

The Results views are in a single row. Use the scroll buttons at the end of the row to reveal more views. You can also focus a view and use the Left and Right arrow keys to move between views, then press Enter to open one. Open **Display options**, **Display and filters**, or **Graph options** in the relevant view to adjust the presentation. Use the export menu beside a result table or plot to download or copy it. **Plot palette** in **Settings** controls the data-series colors.

**Sankey** opens in **Full overview** with up to three tiers of suppliers upstream of the reference flow. The closed **Graph options** control shows the settings that **Adjust** will use in Sankey and Contribution Tree. Choose **Focused process** from **Sankey view** to inspect the selected process and its direct links. Select **Return to full graph** to see the overview again. Use **Show all** to display every process reached by the current traversal, or **Restore adjusted view** to return to your last adjusted view. Select **Fit graph** to fit the diagram on screen.

## Metadata store

In **Settings**, choose **Inspect Activity metadata** to view the active Project's metadata across its databases. You can also open the view with Ctrl+Shift+M or Command+Shift+M when your browser passes that shortcut to Activity Hub.

Open **Table options** and choose a **Filter column**. Enter text in **Contains** and select **Apply filter**. Filters on different columns are combined. Clear a filter by emptying its text and applying it again. Use **Group by** to inspect related rows together and **Columns** to choose which fields to display. The inspector is read-only.
