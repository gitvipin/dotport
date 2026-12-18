# User guide

[Install DotPort](../README.md), then start with `dotport list` or `dotport ui`. Configuration paths and overrides are described in the [configuration guide](CONFIGURATION_GUIDE.md).

## Edit or recover settings

Choose a category and a file in the UI, edit its text, and select **Save**. A missing file opens an empty editor: use **Create file** to create it, even if the contents are empty. Loading a template replaces the whole file. The editor never runs or sources what it displays.

### Existing symbolic links

`dotport list` shows all catalog paths, including missing ones. `dotport discover` omits missing paths but reports existing links that are broken, circular, or unsupported. A supported symbolic link displays both the configured path and its resolved destination. DotPort reads, saves, and backs up the underlying text file without replacing the link. A broken link is not treated as a new file; repair it outside DotPort or restore a matching linked backup if just the final destination file was deleted.

The configuration root (your home directory by default, or the directory selected with `--root`) is the trusted location. To open an external destination in the UI, use **Approve and open** and confirm the displayed path. Approval applies to that exact path for that editor; it does not grant access to its containing directory or carry over after reopening. In the CLI, use `dotport config alias` to inspect a link and, if you trust the displayed destination, run:

```sh
dotport view alias --approve-destination /absolute/path/to/aliases
dotport edit alias --approve-destination /absolute/path/to/aliases
```

The same option works with `save`, `load`, `backup`, and `restore`. An external restore also requires confirming the exact saved destination in the UI. Bulk import and export do not accept external approvals. If the contents or link change while editing, refresh and reconcile your changes before saving again. Backups made through a link cannot be restored through a different link or into a replacement regular file.

DotPort backs up an existing file before replacing it. **Backups** shows saved files and creation records. Restoring an earlier file also backs up the displaced version. Undoing a creation removes the new file only when its bytes still match those DotPort originally wrote, and saves the displaced contents for recovery. If the file has changed, DotPort refuses to remove it. Commands and UI use the same private backup directory, `.dotport-backups`, under the selected root. Keep it private: backups contain reversible configuration data. They are not exported and are never automatically pruned.

## Move preferences between environments

`dotport export ./my-environment alias git` writes one `dotport.json` file in a new directory. In the UI select settings under **Import / Export** and download that same manifest. To import the browser download via CLI, place it in a directory as `dotport.json`; to import a CLI export in the UI, select its manifest with the file picker.

The version 1 JSON manifest has a `format` of `dotport` and a `configurations` mapping from catalog IDs to whole UTF-8 `text` and their SHA-256 digest. IDs map to the destination OS's paths, not paths provided by the manifest. Preview reports create, replace, unchanged, or blocked for each selection. Apply must be explicit. Reapplying identical files does not rewrite or create new backups. Each file is atomic; a later error can leave earlier files applied. Review the reported progress and use backups if needed.

Common credential fields and private-key markers are refused during transfer. This filter is not a secret scanner and does not anonymize text: check the exported file before sharing. Trust and review incoming settings before applying, especially settings that a tool may execute when it next starts.

