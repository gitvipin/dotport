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
| `export OUTPUT ID [ID ...] [--review-only]` | Export selected files to a new .zip, or to a new directory containing dotport.json. Review-only validates selections without writing. |
| `import BUNDLE [--select ID ...] [--apply]` | Preview a ZIP or legacy directory; select a subset with repeatable --select. Add --apply to recheck the plan and write. |
| `doctor` | Print version, interpreter/platform, root, editor availability and configuration statuses. |
| `ui [--port PORT] [--open]` | Run the browser UI at a 127.0.0.1 address; Ctrl+C stops it. |

For valid IDs and their paths, see the [configuration guide](CONFIGURATION_GUIDE.md). A status of `unsupported` means the path cannot be managed, for example because its destination is not a regular file. `broken` and `circular` identify unusable links. For `approval-required`, review the resolved location and use `--approve-destination ABSOLUTE_PATH` with the individual `view`, `edit`, `save`, `load`, `backup`, or `restore` command if you approve it. File and plan errors produce a nonzero exit code. Review contents before displaying sensitive settings in recorded terminals or pipelines.

Transfer commands take repeatable `--approve-destination ID=ABSOLUTE_PATH` flags (quote values containing spaces). Approval is exact and per run. For example:

```sh
dotport export environment.zip alias git --approve-destination 'alias=/path/to/aliases'
dotport import environment.zip --select git
dotport import environment.zip --select git --apply
```

`--review-only` prints export eligibility and detected privacy warnings. To inspect the literal contents locally first, use `view ID`. ZIPs are not encrypted.

A separate CLI preview invocation is informational: `--apply` builds and prints a fresh plan and rechecks it within that invocation. The browser checks its original displayed preview on apply. CLI exit status is 0 on success, 1 on operation errors, blocked selected targets or partial failures, and 2 on invalid arguments. `python -m dotport` is equivalent to `dotport`.

Put `--verbose` before the command to show diagnostics on stderr. Add `--log-file` before the command to save private diagnostics under the selected root's `.dotport/logs/` (one current and one previous log). File logging is off by default. Logs contain operating events, not settings contents or request paths.

`dotport service start [--port PORT]` explicitly starts a detached loopback UI and prints its URL. Use `dotport service status` and `dotport service stop` with the same `--root` if one was specified. Only one background instance is allowed per root. Use `--port 0` to select an available port. The service is not registered to start on login or reboot. Foreground `dotport ui` remains unchanged.
