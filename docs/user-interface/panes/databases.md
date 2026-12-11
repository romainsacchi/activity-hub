---
title: Databases
parent: Panes
---

# Databases

The Databases view shows each database’s name, access, and record count. Open **Table options** to show its backend, dependencies, default allocation, or last modified date. **Dependencies** lists the provider databases that Brightway has recorded. **Default allocation** shows the database setting used by multifunctional processes without their own allocation setting.

## Actions
### Open Database
Select a database name to open its inventory.

### Create New Database
Open **Manage databases**. Under **Create a database**, enter a name, select a backend, and choose **Create database**. Return to **Databases** and select the new database to open its inventory.

### Import Database
Open **Databases**, then **Manage databases**. Under **Import inventory**, choose an Excel workbook or a Brightway package and select **Review file**. You can follow the review in **Jobs** while you work elsewhere. If you leave the page or close the browser tab, return to the originating Project and choose **Open inventory review** from the completed job.

Choose a destination name and validate the provider links before selecting **Import database**. You can cancel the job in **Jobs** while it is preparing the inventory. During the final write, Jobs shows **Publishing inventory to the Project**. You can switch to another Project and keep working. The originating Project becomes available for editing again when publication finishes. Select **Open database** to inspect the imported inventory. Use **Import ecoinvent** for ecoinvent releases.

If another tab has updated the review, choose **Open inventory review** in **Jobs** to reopen the latest version. If a provider database changed, select **Validate links** again and resolve any missing links. If the destination name was taken while the job was running, reopen the review, choose a free name, and validate it before retrying.

### Import ecoinvent

In **Manage databases**, select **Import ecoinvent**. Choose a remote release and system model or select a local `.7z` archive. Choose an existing biosphere database or give the bundled biosphere a new name.

Expand **Impact category workbook** to include an LCIA Implementation workbook. For a remote release, choose **Download release workbook** to get the matching workbook from ecoinvent. Choose **Choose local workbook** to use an Excel workbook from your computer.

Select **Start import** and follow preparation and publication in **Jobs**. You can cancel while Activity Hub prepares the release and work in another Project during the final write. When the job completes, return to the originating Project and select **Open database** to inspect the release. If you included a workbook, select **Review impact categories** to check the factors against the selected biosphere before importing them.

### Delete Database
In **Databases**, use the checkboxes and choose **Delete selected databases**. You can also press Delete while the database list has focus. Review the names and record count before confirming. This removes the selected databases and references to their Activities. If a composite calculation demand uses a deleted Activity, the whole demand is removed. Deletion is permanent.

### Export Databases
In **Databases**, use the checkboxes and choose **Export selected databases**. In **Export inventory**, choose Excel or Brightway package and select **Start export**. You can follow progress or cancel in **Jobs** while you continue working. When the export completes, select **Download inventory** in **Jobs**. A single selection downloads one file. Several selections download a ZIP containing one file per database.

Use Excel to preserve database and Activity parameters. If you choose Brightway package, Activity Hub names the selected databases whose parameters would be omitted before asking you to continue.

The export uses the inventory as it was when you started the job. You can close and reopen the browser tab while Activity Hub is running. Return to the originating Project to download the file. Completed exports are available until you quit Activity Hub.

### Duplicate Database
Under **Manage databases**, select the database and the **Duplicate** action. Enter a new name, choose the copy's backend, and select **Apply**.

### Process Database
Under **Manage databases**, select the database, choose **Process**, and select **Apply** to prepare its Brightway datapackages.

### Relink providers
Under **Manage databases**, select a writable database and choose **Relink providers**. The provider list includes newly added flows as soon as you save them. Select a current provider database and a replacement, then choose **Apply**. Open **Databases** again to check the updated dependencies.

### Lock Database
Under **Manage databases**, select the database and choose **Set access**. Select **Read-only** and choose **Apply** to protect a finalized or background inventory. Clear **Read-only** and apply the change to allow edits again.
