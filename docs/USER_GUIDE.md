# User guide

[Install DotPort](../README.md), then start with `dotport list` or `dotport ui`. Configuration paths and overrides are described in the [configuration guide](CONFIGURATION_GUIDE.md).

## Edit or recover settings

In **Configurations**, open a file and choose **Edit file**, then select **Save**. A missing file opens an empty editor: use **Create file** to create it, even if the contents are empty. Loading a template replaces the whole file. The editor never runs or sources what it displays.

### Existing symbolic links

`dotport list` shows all catalog paths, including missing ones. `dotport discover` omits missing paths but reports existing links that are broken, circular, or unsupported. A supported symbolic link displays both the configured path and its resolved destination. DotPort reads, saves, and backs up the underlying text file without replacing the link. A broken link is not treated as a new file; repair it outside DotPort or restore a matching linked backup if just the final destination file was deleted.

The configuration root (your home directory by default, or the directory selected with `--root`) is the trusted location. To open an external destination in the UI, use **Approve and open** and confirm the displayed path. Approval applies to that exact path for that editor; it does not grant access to its containing directory or carry over after reopening. In the CLI, use `dotport config alias` to inspect a link and, if you trust the displayed destination, run:

```sh
dotport view alias --approve-destination /absolute/path/to/aliases
dotport edit alias --approve-destination /absolute/path/to/aliases
```

The same option works with `save`, `load`, `backup`, and `restore`. An external restore also requires confirming the exact saved destination in the UI. Bulk import and export use per-configuration approvals; see the [migration guide](MIGRATION.md). If the contents or link change while editing, refresh and reconcile your changes before saving again. Backups made through a link cannot be restored through a different link or into a replacement regular file.

DotPort backs up an existing file before replacing it. **Backups** shows saved files and creation records. Restoring an earlier file also backs up the displaced version. Undoing a creation removes the new file only when its bytes still match those DotPort originally wrote, and saves the displaced contents for recovery. If the file has changed, DotPort refuses to remove it. Commands and UI use the same private backup directory, `.dotport-backups`, under the selected root. Keep it private: backups contain reversible configuration data. They are not exported and are never automatically pruned.

## Move preferences between environments

Under **Transfer**, use **Export** to review and download selected settings. Use **Import** on the destination to preview and explicitly apply the files you want. A missing file can be created; a different file is backed up and replaced; an identical file needs no write. A blocked file can be left out while you apply other entries.

See the [migration guide](MIGRATION.md) for the ZIP and legacy JSON workflows and [backup and recovery](RECOVERY.md) for undoing changes.

In the browser import preview, Select All selects only files to create or replace. Matching files need no action; blocked rows explain what prevents import.

DotPort preferences are separate from developer files. They are saved only on request in private, root-scoped `.dotport/config.json`. Missing or unreadable preferences use safe defaults; backups remain in `.dotport-backups`.

Open **Configurations** to search by name, tool, ID or path and filter by status. Expand a file to view or edit it. **Transfer** contains Export and Import. **Settings** shows the active root and lets you set whether DotPort asks before discarding edits when navigating away.

The browser **Help** section includes an offline quick reference packaged with DotPort.
