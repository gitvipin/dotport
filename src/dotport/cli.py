"""DotPort's command line."""

import argparse
import logging
from datetime import datetime
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory

from pali import getLogger

from . import archive
from .app_config import load_app_config
from .app_logging import LOG_LEVELS, console_logging, log_failure
from .config import ConfigError, ConfigStore
from .discovery import discover_candidates
from .registry import RegistryUnavailable
from .version import __version__
from . import workflows as flow

_LOG = getLogger(__name__)


def _parser():
    parser = argparse.ArgumentParser(prog="dotport", description="Your environment. Everywhere.")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--root", type=Path, help="existing configuration root (default: home)")
    parser.add_argument("--log-level", type=str.upper, choices=LOG_LEVELS,
                        help="override configured file and stderr verbosity (default if unconfigured: INFO)")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="list supported settings, paths and status")
    commands.add_parser("discover", help="list existing supported settings")
    commands.add_parser("doctor", help="show environment and path diagnostics")
    for name, help_text in {
        "config": "show a configuration path and status",
        "view": "display a UTF-8 configuration",
        "edit": "edit a temporary copy using VISUAL or EDITOR",
        "save": "save UTF-8 configuration from a file or stdin",
        "load": "load a packaged template",
        "backup": "snapshot an existing configuration",
        "restore": "restore a selected backup",
    }.items():
        command = commands.add_parser(name, help=help_text)
        command.add_argument("id")
        if name != "config":
            command.add_argument("--approve-destination", metavar="ABSOLUTE_PATH",
                                 help="approve this exact external link destination for this command")
        if name == "save":
            command.add_argument("source", help="input filename, or - for stdin")
        elif name == "load":
            command.add_argument("--replace", action="store_true", help="replace existing content after backing it up")
        elif name == "restore":
            command.add_argument("backup_id")
            command.add_argument("--preview", action="store_true", help="inspect the backup without restoring it")
    history = commands.add_parser("backups", help="list backup IDs and original paths")
    history.add_argument("id", nargs="?")
    export = commands.add_parser("export", help="write a new ZIP archive or legacy bundle directory")
    export.add_argument("output", type=Path, help="new .zip file or bundle directory")
    export.add_argument("ids", nargs="+")
    export.add_argument("--review-only", action="store_true", help="check selections without creating an export")
    restore_bundle = commands.add_parser("import", help="preview a bundle; add --apply to write")
    restore_bundle.add_argument("bundle", type=Path, help="ZIP file or legacy bundle directory")
    restore_bundle.add_argument("--apply", action="store_true")
    restore_bundle.add_argument("--select", metavar="ID", action="append",
                                help="select an ID from the bundle (repeatable; default: all)")
    for transfer in (export, restore_bundle):
        transfer.add_argument("--approve-destination", metavar="ID=ABSOLUTE_PATH", action="append", default=[],
                              help="approve an exact external link destination (repeatable)")
    registry = commands.add_parser("files", help="manage configuration registrations")
    files = registry.add_subparsers(dest="files_command", required=True)
    files.add_parser("list", help="list registrations, including disabled entries")
    for action, description in {
        "add": "register an explicit root-relative path",
        "manage": "register an existing discovery candidate",
        "update": "update registration metadata",
        "remove": "disable a registration without deleting the file or backups",
        "enable": "re-enable a disabled registration",
    }.items():
        command = files.add_parser(action, help=description)
        command.add_argument("id")
        if action == "add":
            command.add_argument("path", help="root-relative path; adding does not create a file")
        if action in ("add", "manage", "update"):
            command.add_argument("--name")
            command.add_argument("--category")
            command.add_argument("--syntax")
    ui = commands.add_parser("ui", help="start the loopback web interface")
    ui.add_argument("--port", type=int, default=8765, help="local port (0 chooses a free port)")
    ui.add_argument("--open", action="store_true", help="open the browser after starting")
    return parser


def _input(stream):
    try:
        return stream.read(flow.MAX_TEXT + 1).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ConfigError("Input must be UTF-8 text") from exc


def _report(backup):
    print(f"Saved. Backup: {backup}" if backup else "No change.")


def _approvals(store, values):
    registry = store.registry.active()
    approvals = {}
    for value in values:
        key, separator, path = value.partition("=")
        if not separator or key in approvals or key not in registry or not Path(path).is_absolute():
            raise ConfigError("Expected a unique --approve-destination ID=ABSOLUTE_PATH")
        approvals[key] = path
    return approvals


def _write_export(path, data):
    # Publish only a complete private file, without replacing an existing path.
    with NamedTemporaryFile(prefix=".dotport-", dir=path.parent) as stream:
        stream.write(data)
        stream.flush()
        os.link(stream.name, path)


def _edit(store, key, before, approved):
    editor = shlex.split(os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi")
    if not editor:
        raise ConfigError("Set VISUAL or EDITOR to an editor command")
    with TemporaryDirectory(prefix="dotport-edit-") as directory:
        copy = Path(directory) / Path(before["path"]).name
        copy.write_bytes(flow.text_bytes(before["content"]))
        completed = subprocess.run([*editor, str(copy)], check=False)
        if completed.returncode:
            raise ConfigError(f"Editor exited with status {completed.returncode}; no changes saved")
        with copy.open("rb") as stream:
            content = _input(stream)
    if content == before["content"]:
        print("No change.")
    else:
        _report(flow.save(store, key, content, before["revision"], approved=approved,
                          expected_path=before["path"]))


def main(argv=None) -> int:
    args = _parser().parse_args(argv)
    config = load_app_config(args.root, initialize=True)
    if config.warning:
        print(f"dotport: warning: {config.warning}", file=sys.stderr)
    with console_logging(args.log_level if args.log_level is not None else config.log_level,
                         root=args.root, file_logging=config.file_logging,
                         max_bytes=config.max_bytes, backup_count=config.backup_count) as logging_status:
        _LOG.info("DotPort started: %s", args.command)
        try:
            return _run(args, config, logging_status)
        finally:
            _LOG.info("DotPort stopped: %s", args.command)


def _files(store, args):
    registry = store.registry
    action = args.files_command
    if action == "list":
        for key, entry in registry.registrations().items():
            target = entry.target
            state = "managed" if entry.enabled else "disabled"
            print(f"{key}: {target.path} [{state}] — {target.label} / {target.category} / {target.syntax}")
        return
    if action in ("remove", "enable"):
        entry = registry.set_enabled(args.id, action == "enable")
    else:
        metadata = {name: getattr(args, name) for name in ("name", "category", "syntax")}
        if action == "add":
            entry = registry.add(args.id, args.path, **metadata)
        elif action == "manage":
            entry = registry.manage(args.id, **metadata)
        else:
            entry = registry.update(args.id, **metadata)
    state = "managed" if entry.enabled else "disabled"
    print(f"{args.id}: {entry.target.path} [{state}]")


def _run(args, config, logging_status):
    command = args.command
    try:
        store = ConfigStore(args.root)
        if command == "files":
            _files(store, args)
        elif command in ("list", "discover", "doctor", "config"):
            if command == "config":
                flow.target(store, args.id)
            if command == "doctor":
                print(f"DotPort {__version__} | Python {sys.version.split()[0]} | {sys.platform}")
                print(f"Root: {store.root} ({'directory' if store.root.is_dir() else 'missing or not a directory'})")
                editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"
                parts = shlex.split(editor)
                print(f"Editor: {'available' if parts and shutil.which(parts[0]) else 'not found'}")
            for item in flow.inventory(store):
                if (command != "discover" or item["status"] != "missing") and (
                    command != "config" or item["id"] == args.id
                ):
                    destination = f' → {item["destination"]}' if item["destination"] else ""
                    print(f'{item["id"]}: {item["path"]}{destination} [{item["status"]}]')
            if command == "discover":
                for item in discover_candidates(store):
                    if not item.managed and item.status in ("present", "symlink"):
                        print(f"{item.id}: {store.root / item.target.path} [{item.status}; unmanaged]")
        elif command == "backups":
            for record in flow.backup_inventory(store, args.id):
                date = datetime.fromtimestamp(record["time"]).astimezone().isoformat(timespec="seconds")
                print(record["id"], date, record["kind"], record["target"] or "-",
                      f'— {record["label"]}', record["category"] or "-",
                      record["registration_status"], record.get("reason", ""))
        elif command == "export":
            approvals = _approvals(store, args.approve_destination)
            reviewed = flow.review_export(store, args.ids, approvals=approvals)
            for item in reviewed:
                print(f'{item["id"]}: {item["destination"] or item["path"]}')
                if item["warning"]:
                    print(f'  {item["warning"]}')
            print("Credential detection is best-effort. Exports are not encrypted; embedded paths are preserved.")
            if not args.review_only:
                options = {"approvals": approvals, "reviewed": flow.export_revisions(reviewed)}
                if args.output.suffix.lower() == ".zip":
                    _write_export(args.output, flow.export_zip(store, args.ids, **options))
                else:
                    bundle = flow.bundle_bytes(flow.export_bundle(store, args.ids, **options))
                    args.output.mkdir(mode=0o700)
                    _write_export(args.output / archive.MANIFEST, bundle)
                _LOG.info("Export written (%d selections)", len(args.ids))
                print(f"Exported {len(args.ids)} selections.")
        elif command == "import":
            approvals = _approvals(store, args.approve_destination)
            bundle = flow.read_bundle(args.bundle)
            plan = flow.preview(store, bundle, approvals=approvals)
            available = {item["id"] for item in plan}
            if args.select and (not set(args.select) <= available or len(set(args.select)) != len(args.select)):
                raise ConfigError("Select distinct configuration IDs present in the bundle")
            for item in plan:
                chosen = args.select is None or item["id"] in args.select
                action = item["action"] if chosen else "skipped"
                destination = item["destination"] or item["path"]
                reason = f' — {item["reason"]}' if chosen and item["reason"] else ""
                print(f'{item["id"]}: {action} [{item["status"]}] {destination}{reason}')
            if args.apply:
                results = flow.apply(store, bundle, plan, selected=args.select, approvals=approvals)
                for result in results:
                    if result["backup"]:
                        print(f'{result["id"]}: backup {result["backup"]}')
                    if result["action"] == "failed":
                        print(f'{result["id"]}: failed: {result["error"]}', file=sys.stderr)
                if any(result["action"] == "failed" for result in results):
                    return 1
            elif any(item["action"] in ("blocked", "registration-required")
                     and (args.select is None or item["id"] in args.select)
                     for item in plan):
                return 1
            else:
                print("Preview only. Add --apply to write.")
        elif command == "ui":
            if not 0 <= args.port <= 65535:
                raise ConfigError("Port must be between 0 and 65535")
            from .server import serve
            serve(store, args.port, args.open, config=config, log_level=args.log_level,
                  logging_status=logging_status)
        else:
            key = args.id
            approved = args.approve_destination
            if command == "restore" and args.preview:
                preview = flow.preview_restore(store, key, args.backup_id, approved=approved)
                print(f'Backup: {args.backup_id}\nDestination: {preview["destination"]}')
                if preview["content"] is None:
                    print("Undo record: the configuration did not exist.")
                else:
                    print(f'{preview["size"]} bytes ({preview["encoding"]} preview)')
                    # Do not interpret terminal control characters from stored configuration bytes.
                    print("".join(char if char.isprintable() or char in "\n\t" else ascii(char)[1:-1]
                                  for char in preview["content"]))
                    if preview["truncated"]:
                        print("Preview truncated; the full file is preserved in the backup.")
                if preview["error"]:
                    print(preview["error"], file=sys.stderr)
                return 0
            path = flow.target(store, key).path
            if command == "backup":
                print(store.backup(path, approved=approved))
            elif command == "restore":
                undo = store.restore(path, args.backup_id, approved=approved)
                print(f"Restored. Undo backup: {undo}" if undo else "Restored (or already in the backed-up state).")
            else:
                before = flow.inspect(store, key, approved=approved)
                flow.require_editable(before)
                if command == "view":
                    if before["status"] == "missing":
                        raise ConfigError("Configuration is missing; use edit, save or load to create it")
                    print(before["content"], end="")
                elif command == "edit":
                    _edit(store, key, before, approved)
                elif command == "load":
                    content = flow.template(store, key)
                    if before["status"] in flow.READABLE and before["content"] != content and not args.replace:
                        raise ConfigError("Configuration exists; add --replace to back up and replace it")
                    _report(flow.save(store, key, content, before["revision"], approved=approved,
                                      expected_path=before["path"], reason="template"))
                elif command == "save":
                    if args.source == "-":
                        content = _input(sys.stdin.buffer)
                    else:
                        with open(args.source, "rb") as stream:
                            content = _input(stream)
                    _report(flow.save(store, key, content, before["revision"], approved=approved,
                                      expected_path=before["path"]))
    except RegistryUnavailable as exc:
        if command != "discover":
            log_failure(_LOG, logging.ERROR, command, exc)
            print(f"dotport: {exc}", file=sys.stderr)
            return 1
        # Keep diagnostic discovery usable when the legacy preferences path
        # is inaccessible, but do not assume any entries are managed.
        log_failure(_LOG, logging.WARNING, "Managed file discovery", exc)
        print(f"dotport: warning: {exc}", file=sys.stderr)
    except (OSError, ValueError) as exc:
        log_failure(_LOG, logging.ERROR, command, exc)
        print(f"dotport: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        log_failure(_LOG, logging.ERROR, command, exc)
        print("dotport: unexpected operation error", file=sys.stderr)
        return 1
    return 0
