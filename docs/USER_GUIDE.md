# User guide

[Install DotPort](../README.md), then start with `dotport list` or `dotport ui`. Configuration paths and overrides are described in the [configuration guide](CONFIGURATION_GUIDE.md).

## Edit or recover settings

Open **Config Files → Managed**, expand a category, and choose a file. Edit its text and select **Save**. Loading a template replaces the whole file. The editor never runs or sources what it displays.

## Manage configurations

- **Managed** shows enabled registrations that aren't missing. If a path is broken, inaccessible or unsupported, the row explains why it cannot be opened.
- **Discovered** shows eligible files DotPort knows about but does not manage yet. Choose a category and select **Manage**. For a previously unmanaged file, **Re-enable** keeps its registration metadata and backup history.
- **Missing** separates managed registrations from known paths that aren't registered. To create a managed file, open its row and select **Create file** or, when available, **Create from template**. For an unregistered path, use **Add File** first if you want DotPort to manage it. Viewing this tab doesn't create or register anything.

Use **Add File** for an explicit path such as `~/.config/tool/settings.toml` or `.config/tool/settings.toml`. Both are relative to the selected DotPort root, even with `--root`. You can override the suggested display name and highlighting, or choose or type a category. DotPort assigns the registration ID. Registering a path does not write to it; if it is absent, the registration appears in **Missing**.

Open an existing registration and choose **Edit registration** to change its name, category or syntax. **Unmanage** keeps the actual file and its backups. If the file still exists and is eligible, re-enable it from **Discovered**; a disabled missing registration can be enabled from **Missing**. A disabled path that is no longer eligible can be re-enabled with the CLI after checking it.

Search applies across the three tabs, and their counts show matching files. Select **Refresh** after changes from the CLI or another browser window. DotPort asks before discarding unsaved editor changes.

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

Use **Transfer → Export** to review and download selected settings. Use **Transfer → Import** on the destination to preview and explicitly apply the files you want. A missing file can be created; a different file is backed up and replaced; an identical file needs no write. A blocked file can be left out while you apply other entries.

See the [migration guide](MIGRATION.md) for the ZIP and legacy JSON workflows and [backup and recovery](RECOVERY.md) for undoing changes.

Use **Settings** to edit appearance, editor, and logging preferences for the
current root. Select **Save Settings** to persist them or **Cancel** to discard
unsaved changes. Themes and highlighting apply in the current tab; reload the
tab to switch editor engines, and restart DotPort to apply logging changes.
General paths and version information stay read-only. **Help** includes local
usage and troubleshooting guidance.
