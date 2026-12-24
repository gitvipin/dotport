# Migration and ZIP format

On the old machine, open **Transfer → Export**. Use **Select All**, **Clear All**, or a category checkbox, then adjust individual files. Only eligible managed files are selected; external links still require explicit approval. Select **Review export** before downloading. ZIPs are unencrypted, so check the contents for sensitive data before sharing.

On the destination, open the archive in **Transfer → Import** and preview it. The list shows new, changed, unchanged, and blocked files. **Select All** selects only new and changed files that can be applied. Unchanged and blocked rows stay disabled, with a reason alongside them. Confirm **Apply selected files** to write your selection. A stale preview must be regenerated.

CLI:

```sh
dotport export environment.zip alias bash git vim
dotport import environment.zip
dotport import environment.zip --select alias --select git --apply
```

Use a new output name; exports never silently overwrite a ZIP or directory. For a legacy export, pass a new directory name instead of a `.zip` name. To import that bundle, pass the directory to the CLI or open its `dotport.json` in the UI.

## Custom registered files

Version 1 bundles carry IDs and text, not paths or registration metadata.
To move a custom file, explicitly register the same ID with the desired local
path on the destination before previewing the import. The source and
destination paths may differ. Unregistered or disabled IDs are rejected;
an import never creates a registration or uses an archive-supplied path.
Display names, categories, and syntax preferences are local settings.

## Symlinks

DotPort can read supported links whose resolved files are under the root. For external links, approve the exact displayed destination for each configuration you want to transfer. In the UI, use **Approve ID destination**. In the CLI, repeat `--approve-destination 'ID=/absolute/resolved/path'` for each link. Review again if a link is retargeted. DotPort does not recreate source links or make a broken link usable; it preserves already configured, approved links at the destination.

## Format and limits

A portable ZIP contains exactly one file named `dotport.json`, stored or deflated. DotPort reads it directly; nothing is extracted to disk. The manifest is UTF-8 JSON with `format: "dotport"`, `version: 1`, and a nonempty `configurations` object. Each key is a configuration registration ID; its value contains `text` and the lowercase hex `sha256` digest of the UTF-8 file bytes. There are no source paths, usernames, or destination instructions in manifest metadata. The content itself may still contain those details.

The limits are 256 KiB per configuration, 8 MiB for the uncompressed manifest, and 8 MiB plus 64 KiB for the ZIP file. Unexpected entries, unsafe names, duplicate manifests, unsupported compression and encrypted members are rejected. Checksums are for integrity, not authenticity. DotPort does not merge or execute imported content.
