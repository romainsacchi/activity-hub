---
title: Scenario calculations
parent: Advanced topics
---
# LCA calculations for different scenarios
{: .fs-9 }

Scenario calculations are a powerful way to explore how changes in your model can impact the results.
{: .fs-6 .fw-300 }

What if you want to know how the environmental impact of a product changes if you switch to a different material, or if you improve the efficiency of a process? Scenario calculations allow you to easily compare different versions of your model without having to create separate projects for each scenario.

Activity Browser supports scenario calculations by allowing you to import scenarios into your calculation setup. At calculation time Activity Browser then substitutes the original technosphere matrix values with the ones found in your scenario files.

## Types of scenarios

There are currently two ways to define scenarios:
1. Parameter scenarios
2. Flow scenarios

### Parameter scenarios
Parameter scenarios allow you to change the values of parameters defined in your model. This is useful for creating a clear and concise representation of changes that can be easily understood. For example, you might have a parameter called "electricity efficiency" that defines the efficiency of an electric motor. You can create a scenario that changes this parameter to see how it affects the overall environmental impact of your product.

When you import a parameter scenario file, Activity Browser **converts** it into a **flow scenario** table (superstructure format): it evaluates parameters and formulas for each scenario column and fills in the affected exchange amounts. Calculations then use those flow-level values like any other scenario import. For column layout, the optional `default` column, empty cells, and export behavior, see **[Parameter scenario files](parameter-scenario-files.md)**.

### Flow scenarios
Flow scenarios allow you to directly change the values of flows in the technosphere matrix. This is useful for making specific changes to your model that may not be easily represented by parameters. For example, you might want to change the amount of a specific material used in a process or switch to a different supplier.

When you import a flow scenario into a calculation setup, the Activity Browser will directly substitute the values in the technosphere matrix with the ones defined in the scenario file during calculation.

### Comments in scenario files

Flow scenario (SDF) files may include comments that are ignored on import:

- **Comment rows:** start the row with `#` (first cell, or a full CSV line). CSV uses pandas `comment="#"`. Excel uses `skiprows` (pandas `comment="#"` breaks Excel headers under openpyxl).
- **Comment columns:** give the column a name that starts with `_` (for example `_notes`). These are dropped via `usecols`.

Do not start comment **column** names with `#` — that conflicts with pandas row comments and can corrupt the header.

### Replace a scenario file in the browser

The browser accepts Excel (`.xlsx`), Feather, and CSV scenario files. Desktop exports with an `.xls` filename also open when they contain a modern Excel workbook. Convert older Excel workbooks to `.xlsx` before importing them. You can also load CSV files compressed with gzip, bzip2, or xz and ZIP or TAR archives containing a single CSV. Open **File options** to choose the separator if the automatic detection misses it.

After choosing an Excel workbook, select its sheet by name under **Excel worksheet**, or use **First matching worksheet** to load the first sheet with a scenario table. When replacing a workbook, Activity Browser selects the previously chosen sheet if the new workbook contains that name.

If the file references databases that are missing from the current Project, choose a replacement for each one under **Link scenario databases**. Select **Load scenario file** or **Replace scenario file** again to validate the links and attach the file. Use **Clear scenario file** to choose a different file.

If exchange links are still missing, the **Scenario link report** lists the affected Activities. Download **Failed rows** or **All rows with failure flags** in CSV or Excel. The full report adds a failure column. Remove that column before using the report as a corrected scenario file. A rejected replacement leaves the existing attachment available.

If a scenario amount is invalid, the **Scenario amount report** shows the affected scenario names and values. It offers the same CSV and Excel downloads. Replace invalid amounts with finite numbers, or leave a cell blank to use the model value.

If more than one row changes the same exchange, the **Duplicate scenario exchanges** review shows the matches in setup order. Within a file, the last row takes precedence. When files overlap, the later file in the setup takes precedence. Choose **Continue with duplicates** to apply that order, or **Cancel** to keep the saved setup.

In the calculation setup’s **Scenarios** section, select **Replace file** beside the attachment you want to update. Choose the updated copy and select **Replace scenario file**. The setup keeps the file’s place and loads its previous **File options**, including any replacement databases. If the scenario columns stay the same, previously included scenarios stay selected. If they change, review the included scenarios before running the setup again.

## Combining or extending scenarios

When you switch between Combine and Extend, review any exchanges shared by multiple files before applying the change.

You can add multiple scenarios to a calculation setup. This allows you to easily compare different versions of your model and see how changes in one scenario affect the results of another.

When adding multiple scenarios to a calculation setup, you can choose to either combine them or extend them. Combining scenarios means that the changes defined in each scenario will be applied together during calculation. Extending a scenario means that the changes defined in one scenario will be applied on top of the changes defined in another scenario.

Use the checkboxes beside each scenario file to change which of its scenarios take part. In Combine mode, clearing a name removes every combination that uses it from that file. Selecting it again combines it with the names still selected in the other files. You can also select individual combinations or use **Select all**. Choose **Save included scenarios** to apply the selection to the setup.

Open **Scenario table options** beside a file to filter its scenarios by name or inclusion status, group the results, or choose visible columns. These controls affect what you see. Use the inclusion checkboxes and **Save included scenarios** to change what runs.

In **Download**, choose **All scenarios** to export the full merged table, or **Selected scenarios** to export the cases saved to run. Both downloads are available in CSV and Excel.

### Combining scenarios
The option `Combine scenarios` will calculate every combination between scenarios, it adds more scenarios. 
This yields all possible scenario combinations, e.g. file 1: <i>A, B</i> and file 2: <i>X, Y</i> yields <i>A | X, A | Y, 
B | X and B | Y</i>, as shown in the figure below. 

![SDF product combination](../assets/scenario-combining.png)

### Extending scenarios
The option `Extend scenarios` will combine scenarios with the same name into a larger single scenario, 
it makes the existing scenarios larger.
Scenarios from file 2 extend scenarios of file 1, e.g.  file 1: <i>A, B</i> and file 2: <i>A, B</i> yields <i>A-B</i>,
as shown in the figure below.

{: .important }
> Extend uses only the scenario names shared by all attached files. Clearing a shared name in one file clears it in every file.

![SDF extend combination](../assets/scenario-extending.png)
