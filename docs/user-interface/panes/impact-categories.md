---
title: Impact Categories
parent: Panes
---

<div class="image-container">
<div>
    <h1 class="fs-9">Impact Categories pane</h1>
    <p class="fs-6 fw-300">Get a look at all available impact categories in your current project</p>
</div>
<img src="../../assets/panes-impact-categories.png" width="250"/>
</div>

## Elements
### Quick Search
A search bar at the top of the pane allows you to quickly filter and find specific impact categories by typing keywords.

### Impact Categories View
The Impact Categories view shows the names, units, and factor counts of the impact categories in your Project. It groups them by method hierarchy by default.

Open **Category table options** to filter by name, unit, or factor count. You can group the matches by any of those columns, return to **Method hierarchy**, or choose **No grouping**. Use **Columns** to choose which values to display. Column filters preserve the selected categories for opening or exporting together.

## Actions
### Open Impact Category
Select an impact category in the list to open its details.

Use the checkboxes to select individual categories or all matching categories under a branch. Choose **Open selected categories** to open a separate view for each category. Choose **Export selected categories** to carry the selection to the export screen. **Delete selected categories** removes the confirmed categories from the Project and its calculation setups.

Select a column heading such as **Amount** or **Flow unit** to sort all factors, including those on other pages. Select it again to reverse the order. In view mode, select the entry in the **Uncertainty** column to inspect and preview the saved distribution.

Open **Factor table options** to apply column filters, group the matches under expandable headings, or show and hide columns. Filters apply to the full category, including factors on other pages. Your filters, grouping, and column choices stay applied when you save a factor.

Choose **Edit Impact Category** to change its metadata or characterization factors. Open **Category actions** for metadata, rename, duplicate, or delete. Select a factor’s amount to edit it. Select **Done editing** to return to view mode.

### Add or remove several characterization factors
While editing an impact category, expand **Find elementary flows to drag**. Search for flows, select the ones you want, and drag one of the selected flows onto the **Characterization factors** table. Each new site-generic factor starts at zero. Existing site-generic and regional factors keep their values. Use **Edit factor** to enter a value.

To remove several factors, select their rows and choose **Delete selected factors**. Review the confirmation before deleting.

To apply one distribution to several factors, select their rows and choose **Edit selected uncertainty**. Set the distribution and its parameters, then save. Each selected factor keeps its saved amount and region. Select **Undefined or unknown uncertainty** to clear the uncertainty on the selected rows.

### Import / export / templates
In **Impact categories**, select **Import and export** to import, export, or get spreadsheet templates. See the supported formats in [Impact category import and export](../../advanced-topics/impact-category-interchange.md).
