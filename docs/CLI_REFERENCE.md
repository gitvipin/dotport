# CLI reference

Use `dotport [--root DIRECTORY] COMMAND`. The root defaults to the current user's home and must already exist. Put `--root` before the command. Use `dotport COMMAND --help` for arguments; `dotport --version` displays the installed release version.

| Command | What it does |
| --- | --- |
| `list` / `discover` | List all supported IDs and status, or omit missing paths while still reporting unusable links. |
| `config ID` | Show the configured path, link destination when applicable, and status for one ID. |
| `view ID` | Write current UTF-8 contents to stdout without changing them. |
| `edit ID` | Edit a private temporary copy using `VISUAL`, then `EDITOR`, then `vi`; save only after a successful editor exit. Use a waiting command for GUI editors, e.g. `VISUAL='code --wait'`. |
| `save ID SOURCE` | Read UTF-8 from a filename, or `-` for stdin, and save it with recovery. |
| `load ID [--replace]` | Install a neutral bundled template if available. Replacing different existing contents requires `--replace`. |
| `backup ID` / `backups [ID]` | Snapshot the on-disk file or list backup IDs, timestamps, types, and targets. |
| `restore ID BACKUP_ID` | Restore a backup to its original target. This can also undo an unchanged DotPort-created file. |
| `export DIRECTORY ID [ID ...]` | Write selected existing preferences to a new directory. Existing export directories are not overwritten. |
| `import DIRECTORY [--apply]` | Show the import plan without changes by default. `--apply` recalculates and applies the plan with backups. |
| `doctor` | Print version, interpreter/platform, root, editor availability and configuration statuses. |
| `ui [--port PORT] [--open]` | Run the browser UI at a 127.0.0.1 address; Ctrl+C stops it. |

For valid IDs and their paths, see the [configuration guide](CONFIGURATION_GUIDE.md). A status of `unsupported` means the path cannot be managed, for example because its destination is not a regular file. `broken` and `circular` identify unusable links. For `approval-required`, review the resolved location and use `--approve-destination ABSOLUTE_PATH` with the individual `view`, `edit`, `save`, `load`, `backup`, or `restore` command if you approve it. File and plan errors produce a nonzero exit code. Review contents before displaying sensitive settings in recorded terminals or pipelines.
