# Migration and ZIP format

On the old machine, open **Transfer → Export**. Select managed files individually,
by category, or with **Select All**, then select **Review export** and download
the ZIP. Review the contents before sharing: archives are not encrypted, and
even files without detected credentials can contain private information.

On the destination, open the archive in **Transfer → Import**, then select
**Preview import**. **Select All** selects only eligible new and changed files,
not unchanged, blocked or registration-pending entries. Confirm **Apply selected
files** to write them. DotPort rechecks the preview and verifies the backup of
each existing destination before atomically replacing it. Previous backups
remain available. Missing parent directories are created only when you apply
the import, and imported content is never executed.

## Registering custom files on the destination

An existing local registration is authoritative: the import uses its path
and keeps its name, category and syntax. If it is disabled, use **Re-enable
File** in the preview to explicitly enable the same registration.

If the ID is not registered, select **Register File** in the preview. Review
the suggested root-relative path, display name, category and syntax and change
them as needed. If the path is already registered under another ID, choose a
different path. Legacy v1 archives do not contain paths; enter the destination
manually. Registering or re-enabling refreshes the preview without creating
or overwriting a configuration file. The registration persists even if you
cancel the import. You can import other eligible files without registering
every entry.

In the CLI, use `dotport files add ID PATH` or `dotport files enable ID` to
prepare local registrations, then preview and apply:

```sh
dotport export environment.zip alias bash git vim
dotport import environment.zip
dotport import environment.zip --select alias --select git --apply
```

Use a new output name; exports never silently overwrite an archive. Passing a
new directory name instead of a `.zip` name still writes a v1 legacy bundle.
You can import v1 ZIPs, v1 bundle directories (CLI), or standalone v1
`dotport.json` files with this version of DotPort. Older DotPort releases may
not read v2 ZIPs.

## Symlinks

DotPort can read supported links whose resolved files are under the root. For
eligible external links, approve the exact displayed destination for each
configuration you want to transfer. In the UI, select **Approve link**. In the
CLI, repeat `--approve-destination 'ID=/absolute/resolved/path'` for each link.
Review again if a link is retargeted. DotPort does not recreate source links or
make a broken link usable; it preserves already configured, approved links at
the destination.

## Recovering files without DotPort

A v2 ZIP is a standard ZIP archive containing real configuration files:

```text
environment.zip
├── manifest.json
└── files/
    ├── .gitconfig
    ├── .bashrc
    ├── .codex/config.toml
    ├── .config/tool-a/config.ini
    └── .config/tool-b/config.ini
```

Use any ZIP tool to extract the archive to a scratch directory, not directly
over your home directory. Under `files/`, each file has its original
root-relative path and exact UTF-8 bytes, including whitespace, a BOM if
present, and line endings. Choose the files you want and copy them to their
intended locations after reviewing them and backing up existing copies.

The UTF-8 `manifest.json` contains `format: "dotport"`, `version: 2`, and a
nonempty `configurations` object keyed by registration ID. Each entry contains
`path`, `name`, `category`, `syntax`, `size` in bytes, and the lowercase hex
`sha256` digest. The manifest does not record absolute source paths or DotPort
application state. Checksums verify integrity, not authenticity.

DotPort reads ZIP members directly without extracting to disk. V2 permits
only the manifest and its listed regular files, stored or deflated; directory
hierarchy is implicit in the member names. The limits are 256 KiB per
configuration, 8 MiB for the combined uncompressed manifest and payloads,
and 8 MiB plus 64 KiB for the ZIP file. V1 ZIPs instead contain one
`dotport.json` manifest with inline UTF-8 text and checksums.
