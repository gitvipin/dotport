# CLI reference

Use `dotport [--root DIRECTORY] [--log-level LEVEL] COMMAND`. The root defaults to the current user's home and must already exist. Put global options before the command. Use `dotport COMMAND --help` for arguments; `dotport --version` displays the installed release version.

Diagnostics use stderr, leaving command results on stdout. An explicit
`--log-level` overrides the [application preference](CONFIGURATION_GUIDE.md#dotport-application-preferences).
If neither is set, DotPort uses `INFO`. Choose `DEBUG`, `INFO`, `WARNING`,
`ERROR`, or `CRITICAL` (case insensitive).
The level also applies to diagnostics from the loopback UI and to
[persistent logs](CONFIGURATION_GUIDE.md#persistent-diagnostics) when
available. To retain stderr separately, including existing CLI error
messages, use shell redirection, for example:

```sh
dotport --log-level DEBUG discover 2> dotport-diagnostics.log
```

| Command | What it does |
| --- | --- |
| `list` / `discover` | List managed IDs and status. Discover omits missing managed paths and includes eligible existing unmanaged candidates. |
| `files list` | List registrations, including disabled entries. |
| `files add ID PATH` | Register an explicit root-relative file path without creating the file. |
| `files manage ID` | Register an existing known discovery candidate. |
| `files update ID` | Change registration metadata. |
| `files remove ID` / `files enable ID` | Disable or re-enable management; neither deletes files or backups. |
| `config ID` | Show the configured path, link destination when applicable, and status for one ID. |
| `view ID` | Write current UTF-8 contents to stdout without changing them. |
| `edit ID` | Edit a private temporary copy using `VISUAL`, then `EDITOR`, then `vi`; save only after a successful editor exit. Use a waiting command for GUI editors, e.g. `VISUAL='code --wait'`. |
| `save ID SOURCE` | Read UTF-8 from a filename, or `-` for stdin, and save it with recovery. |
| `load ID [--replace]` | Install a neutral bundled template if available. Replacing different existing contents requires `--replace`. |
| `backup ID` / `backups [ID]` | Snapshot the on-disk file or list backup IDs, timestamps, original paths, current registration metadata, and recorded reasons. |
| `restore ID BACKUP_ID [--preview]` | Inspect a backup without writing, or restore it to its original target. This can also undo an unchanged DotPort-created file. |
| `export OUTPUT ID [ID ...] [--review-only]` | Export selected files to a new file-based v2 .zip, or to a new directory containing a legacy v1 dotport.json. Review-only validates selections without writing. |
| `import BUNDLE [--select ID ...] [--apply]` | Preview a ZIP or legacy directory/JSON manifest; select a subset with repeatable --select. Add --apply to recheck and write. With no selection, blocked and registration-pending files are skipped. |
| `doctor` | Print version, interpreter/platform, root, editor availability and configuration statuses. |
| `ui [--port PORT] [--open]` | Run the browser UI at a 127.0.0.1 address; Ctrl+C stops it. |

The registration commands `add`, `manage` and `update` accept
`--name`, `--category` and `--syntax`. For paths, an INI example, and a
registration walkthrough, see the [configuration guide](CONFIGURATION_GUIDE.md#managing-registrations).
 A status of `unsupported` means the path cannot be managed, for example because its destination is not a regular file. `broken` and `circular` identify unusable links. For `approval-required`, review the resolved location and use `--approve-destination ABSOLUTE_PATH` with the individual `view`, `edit`, `save`, `load`, `backup`, or `restore` command if you approve it. File and plan errors produce a nonzero exit code. Review contents before displaying sensitive settings in recorded terminals or pipelines.

Transfer commands take repeatable `--approve-destination ID=ABSOLUTE_PATH` flags (quote values containing spaces). Approval is exact and per run. For example:

```sh
dotport export environment.zip alias git --approve-destination 'alias=/path/to/aliases'
dotport import environment.zip --select git
dotport import environment.zip --select git --apply
```

`--review-only` prints export eligibility and detected privacy warnings. To inspect the literal contents locally first, use `view ID`. ZIPs are not encrypted.

A separate CLI preview invocation is informational: `--apply` builds and prints a fresh plan and rechecks it within that invocation. The browser checks its original displayed preview on apply. CLI exit status is 0 on success, 1 on operation errors, blocked selected targets or partial failures, and 2 on invalid arguments. `python -m dotport` is equivalent to `dotport`.
