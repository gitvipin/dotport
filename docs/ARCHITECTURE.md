# Architecture

DotPort is a Python 3.10+ package with Pali 2.0.0 as its only runtime dependency. The effective management registry combines the original built-in entries with root-scoped user registrations and overrides. The shared workflows resolve these IDs, handle UTF-8 text and translate manifests into file operations. The lower-level `ConfigStore` also accepts explicit root-relative regular files for Python callers; it is not directly exposed over HTTP.

Application preferences are loaded separately from the catalog and
`ConfigStore`. After argument parsing, the CLI loads a root-scoped INI
through an in-memory Pali `ConfigManager`. If the file is missing, normal
CLI startup writes the defaults through Pali and publishes the complete
file without replacing another writer's file. The standalone loader does
not initialize unless requested. The CLI reports warnings on stderr and
passes the effective logging preferences to a session that also covers the
loopback UI.

## Discovery and management

The known catalog describes explicit supported paths and supplies names,
tool categories, and syntax hints. The management registry is separate: it includes the original IDs by
default, plus explicitly added paths and persisted disables. Discovery does not grant permission to manage a path, and neither
registration nor a candidate's presence guarantees that it is editable.

The metadata interface, `dotport.discovery.discover_candidates(store)`,
returns observations for known locations, including missing and ineligible
ones. Each includes an ID, its root-relative target metadata, a source, a
filesystem status, and an independent managed flag. Present regular files
and eligible in-root symlinks are discovered configurations; missing and
unsupported observations can still explain why a known location did not
yield an eligible file. Syntax is a presentation hint, not content validation.

Additional callers can supply an ordered mapping of source names to trusted
provider functions. A provider receives the selected root and yields explicit
`(id, Target)` pairs. The built-in catalog takes precedence; thereafter the
first occurrence of an ID or normalized relative path wins. Deduplication is
by configured path, not inode or resolved symlink destination. Providers are
not loaded from configuration and cannot alter the registry.

The discovery probe reads metadata through no-follow directory descriptors
without opening file contents. It follows bounded, user-owned link chains
only within the root, rejects sensitive locations and link targets, and
records access failures without stopping the inventory. The known
`.ssh/config` client configuration is eligible, but keys and other SSH files
are not. An outside link is reported as unsupported in this interface; the
existing managed-path approval workflow is unchanged. The CLI and browser use the same enabled entries for file operations;
unmanaged discovery results do not authorize any file operations. The
browser reloads effective registrations on inventory requests and invokes
the same registry mutations as the CLI. Discovery observations are joined
to the effective registry by normalized path so overrides and disabled
registrations retain their IDs and metadata.

The registry uses Pali's in-memory `ConfigManager` to read, validate, and
write `[files.ID]` sections in the application INI. Mutations hold the
same directory lock as application configuration initialization through the
read, validation, and atomic publication. Directory-relative operations
use no-follow descriptors. Before replacement DotPort rechecks the
directory identity and the prior file metadata. This coordinates concurrent
DotPort processes and detects observed external changes; it is not a lock
on unrelated editors. Disabling a registration preserves its ID, path and
backup history. Already-started operations may finish; subsequent workflow
lookups use the new registry.

## File operations

The configured path always comes from the effective registry for CLI/UI operations. The original managed paths retain their approval mechanism for external links. New registrations can resolve through file or directory links only inside their selected root, and cannot resolve into private stores. Arbitrary unregistered paths accepted by the lower-level Python API do not gain symlink traversal. Managed-path inspection distinguishes regular files, valid links, missing paths, broken links, circular/excessively deep chains, unsupported objects, and external destinations awaiting approval. Links and final files must be owned by the current user; final files must be regular, singly linked, and without special mode bits. The private backup tree cannot be used as a destination.

The selected root is trusted. An outside destination requires an explicit exact canonical path for the requested built-in entry; approval is not a directory grant or a durable allowlist. Resolution gathers metadata, but file bytes are not opened until approval matches. The store walks the canonical destination with directory-relative, no-follow opens and rechecks the configured route and opened parent before committing. Linked editor revisions bind the content hash to the link chain and final parent directory, so identical content at a different destination does not satisfy a stale edit. Writes take a root-scoped advisory lock, snapshot the old bytes and mode, and atomically publish the replacement in the destination directory. The lock coordinates DotPort instances sharing a root, not other editors or all filesystem races.

Snapshots preserve legacy regular-file and creation records. Linked snapshots add a destination and chain binding; restores require the same binding and do not follow a newly redirected link. A matching broken link may restore a deleted final file if its existing parent and chain still match. Older regular-file snapshots cannot be restored through links. Undoing a recorded creation requires matching bytes and never unlinks a configured symlink. Replacement preserves permission bits, not group ownership, ACLs, extended attributes, or timestamps. Multi-file imports are preflighted, not transactional.

## Local UI and portability

The HTTP server binds to IPv4 loopback only. It checks the exact Host on every request, rejects other supplied origins, requires the exact Origin and a per-server CSRF token for POSTs, and accepts external approval only through POST. The browser-supplied approval path is compared against the current resolution; it is never used as the path to open. Missing-file reads return a successful empty editor payload without creating anything. Static HTML/CSS/JS load from the wheel; file text goes through text/value rendering rather than HTML injection. No CORS or remote-access mode is offered. This is not an authentication layer against other programs running on the same machine.

`GET /api/status` returns active `targets`, all `registrations` (including
disabled ones) and unregistered catalog `candidates`. The browser separates
these into Managed, Discovered and Missing without reading file contents.
`POST /api/registry/manage` verifies the candidate's ID and path against
fresh discovery; the locked mutation checks eligibility again and reuses a
disabled registration without overwriting its metadata.
`POST /api/registry/add` registers an explicit relative path (an optional
`~/` prefix refers to the selected root), `/api/registry/update` patches
registration metadata, and `/api/registry/enabled` sets a registration's
enabled flag. None of these endpoints writes configuration contents or grants
direct filesystem reads. File creation remains an explicit save or template
operation for an enabled registration.

New ZIPs carry a v2 `manifest.json` plus the exact contents of selected files under
`files/<root-relative path>`. Legacy v1 ZIP, directory, and standalone JSON
manifests still work. The archive reader bounds physical and uncompressed
sizes, rejects malformed or colliding member names and unsupported file
types, and reads members without extraction. The transfer workflow verifies
each manifest entry against its bytes and applies the UTF-8 and credential
checks shared with legacy imports.

Only enabled local registrations authorize writes. For an unknown ID, import
preview shows the archive metadata as a suggestion; an explicit registration
action persists user-reviewed metadata without opening the destination for
writing. Disabled registrations require explicit re-enablement. Review
revisions (including link bindings), approvals, and incoming digests are local
plan data, not portable restore instructions. Apply rechecks the plan before
writing and uses the same guarded save path as the editor. Existing-file
snapshots are published without replacement and read back and verified before
publishing the replacement file. Each selected file reports its own outcome;
an import is not a transaction.

See the [migration guide](MIGRATION.md) for the format and the [privacy guide](PRIVACY.md) for security boundaries.

## Application logging

The CLI uses Pali's `setup_logging` and `cleanup_logging` on the named
`dotport` logger for each command, including the foreground HTTP server.
Child loggers share its stderr and optional timestamped file handlers.
Pali owns append, rollover, retention, and handler teardown. Diagnostic
records use operational metadata, not request data, configuration content,
or raw exceptions. File write errors report a generic stderr warning rather
than the logging handler's default traceback and record dump.

Startup and shutdown are `INFO` records; inventory and import planning details
use `DEBUG`. A process that cannot safely acquire the root-scoped writer uses
console diagnostics rather than waiting or writing an unsafe file. The named
logger and Pali handlers are cleaned up at session end, preserving the
single-writer design.

On Linux, DotPort opens the root and application directory without following
symlinks and checks the application directory's owner and `0700` mode.
It holds a nonblocking `flock` on an owner-only regular lock file until
Pali's handlers are closed. The lock inode is never unlinked by DotPort;
process exit releases the lock without stale-file recovery.

DotPort passes an anchored `/proc/self/fd` directory path to Pali so directory
replacements do not redirect rollover. Under the lock it checks the active
and numbered destinations for type, owner, link count, mode, and a DotPort
record prefix in nonempty files. The log names are reserved; the prefix is
not proof of provenance against another process running as the same user.
Pali's path-based API still follows the final component and cannot secure
file creation itself. DotPort trusts the verified private directory, does
not defend against privileged or same-user interference within it, and
allows replacement files to inherit ordinary creation modes such as `0644`
under a `022` umask. The console remains available on contention, unsupported
platforms or filesystems, and unsafe destinations.
