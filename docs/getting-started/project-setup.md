---
title: Project setup
parent: Getting started
nav_order: 2
---
# Setting up a project
{: .fs-9 }

Projects are the main way to organize your work in Activity Browser and Brightway.
{: .fs-6 .fw-300 }

A project in Activity Browser is a folder on your computer that contains all the files related to your work in Activity Browser. This includes databases, LCA calculation setups, results, and any other relevant files. 

Projects are shared with Brightway, so you can also access them using Brightway's Python interface. They are also independent of the Activity Browser installation: deleting or updating Activity Browser will not affect your projects. You can even have multiple versions of Activity Browser installed on your computer and use the same project with all of them. The projects folder for your operating system is shown when you launch the Activity Browser application.

For example, on Windows:
```
11:39:17 | INFO | Brightway2 data directory: C:\Users\USERNAME\AppData\Local\pylca\Brightway3
```


## Creating a new project
How to create a new project in the Activity Browser depends on how you want to set up the base data (e.g. elementary flows and impact categories). You can either start from scratch and import the data you need yourself, or you can use a Brightway template project, that will come pre-loaded with a specific database and impact categories.

### Choose a Brightway data directory

Open **Settings** and enter a directory under **Brightway data directory**. Select **Find Projects**, choose a **Startup Project**, and save. To start with a new Brightway directory, select an existing folder and confirm initialization when you save. Quit Activity Hub and launch it again to open the saved directory. Use **Remove saved directory** to remove a directory from the Settings list.

### Create a new empty Project

Open **Manage Projects**. Under **Create or duplicate**, enter a descriptive name, select **Create empty Project**, and choose **Continue**. Activity Hub opens the new Project.

Use **Project table options** to filter the registered Projects and **Previous page** or **Next page** to browse the matches. When the Project list is large, type part of a name in the toolbar's **Project** field or in a source field for duplicating a Project or saving a template. Choose a matching name from the suggestions.

### Create a new project from a Brightway template
Open **Manage Projects** and choose a **Local template** under **Project templates**. Enter a name and select **Prepare local template**. In **Jobs**, open **Review Project restore** when it is ready and select **Restore Project**.

**Available templates** lists saved local templates and Projects from the loaded remote catalogue. Use **Template table options** to filter, group by source, or choose visible columns. Select **Use template** on a row to choose it in the local or remote import form.

## Importing or backing up a Project

Open **Manage Projects** and select **Start Project backup** to capture the active Project. Follow compression in **Jobs** while you work. When it finishes, select **Download Project backup** from the originating Project to save the Brightway `.tar.gz` archive. You can reopen Jobs after closing a browser tab. Completed backups are available until you quit Activity Hub.

To restore a backup from the desktop or browser app, choose it under **Brightway Project backup** and select **Prepare backup restore**. In **Jobs**, open **Review Project restore** when preparation finishes. Check the destination name and select **Restore Project**. If the name is already in use, enter another name in the review and try again with the same prepared archive.

To import from a catalogue, use **Load catalogue** under **Remote projects**, select a **Remote Project**, and choose **Prepare remote Project**. Open the review in **Jobs** after the download and preparation finish.

You can switch Projects or close the browser tab during preparation. Return to the Project where you started to finish the restore. Clear **Open Project after import** to keep that Project active and open the imported one later from the **Project** menu.

**Registered Projects** shows each Project's Brightway version and data directory and marks the active Project and the startup Project. Use **Project table options** to filter or group the list and choose visible columns. Select one or more Projects, choose whether to delete their data from disk, and select **Remove selected Projects**. Filters preserve selection. The confirmation lists the selected Projects. If the current startup Project is in the selection, choose a different startup Project before removing it.

To save a template, choose a **Source Project** in **Project templates**, enter a template name, and select **Save Project as template**. Choosing an inactive Project keeps your current Project and unsaved edits open.

To make a copy, choose **Duplicate existing Project** in **Create or duplicate** and select the **Project to duplicate**. Enter a new name and select **Continue** to open the copy.

Scenario files uploaded in Activity Hub travel with a Project when you duplicate it or restore its backup. Scenario files linked directly from the desktop app still use their original location. If an external file moves, choose **Replace file** in the calculation setup's **Scenarios** section to attach it again.

Saved workspace results and packages stored with the Project travel with its backup. Files linked from elsewhere on your computer stay in their original locations. If a file moves, find its entry under **Project outputs**, choose the original file, and select **Relink file**. A recovered report or scenario package opens in its workspace. A recovered Parquet export shows its download button in Project outputs.

If a saved result or package link asks for a different Project, choose that Project from the **Project** menu at the top of the page. The waiting tab opens the linked item as soon as that Project becomes active.
