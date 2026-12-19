"""DotPort's standard-library command line."""

import argparse
from datetime import datetime
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory

from . import archive
from .config import ConfigError, ConfigStore
from .diagnostics import configured, logger
from .version import __version__
from . import workflows as flow


def _parser():
    parser = argparse.ArgumentParser(prog="dotport", description="Your environment. Everywhere.")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--root", type=Path, help="existing configuration root (default: home)")
    parser.add_argument("-v", "--verbose", action="store_true", help="show diagnostic logging on stderr")
    parser.add_argument("--log-file", action="store_true", help="write private rotating logs under the selected root")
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
        command.add_argument("id", choices=flow.CATALOG)
        if name != "config":
            command.add_argument("--approve-destination", metavar="ABSOLUTE_PATH",
                                 help="approve this exact external link destination for this command")
        if name == "save":
            command.add_argument("source", help="input filename, or - for stdin")
        elif name == "load":
            command.add_argument("--replace", action="store_true", help="replace existing content after backing it up")
        elif name == "restore":
            command.add_argument("backup_id")
    history = commands.add_parser("backups", help="list backup IDs and original paths")
    history.add_argument("id", choices=flow.CATALOG, nargs="?")
    export = commands.add_parser("export", help="write a new ZIP archive or legacy bundle directory")
    export.add_argument("output", type=Path, help="new .zip file or bundle directory")
    export.add_argument("ids", nargs="+", choices=flow.CATALOG)
    export.add_argument("--review-only", action="store_true", help="check selections without creating an export")
    restore_bundle = commands.add_parser("import", help="preview a bundle; add --apply to write")
    restore_bundle.add_argument("bundle", type=Path, help="ZIP file or legacy bundle directory")
    restore_bundle.add_argument("--apply", action="store_true")
    restore_bundle.add_argument("--select", metavar="ID", choices=flow.CATALOG, action="append",
                                help="select an ID from the bundle (repeatable; default: all)")
    for transfer in (export, restore_bundle):
        transfer.add_argument("--approve-destination", metavar="ID=ABSOLUTE_PATH", action="append", default=[],
                              help="approve an exact external link destination (repeatable)")
    ui = commands.add_parser("ui", help="start the loopback web interface")
    ui.add_argument("--port", type=int, default=8765, help="local port (0 chooses a free port)")
    ui.add_argument("--open", action="store_true", help="open the browser after starting")
    service = commands.add_parser("service", help="manage an optional background loopback UI")
    lifecycle = service.add_subparsers(dest="action", required=True)
    start = lifecycle.add_parser("start", help="start a detached UI for this root")
    start.add_argument("--port", type=int, default=8765, help="local port (0 chooses a free port)")
    lifecycle.add_parser("status", help="check this root's service")
    lifecycle.add_parser("stop", help="gracefully stop this root's service")
    return parser


def _input(stream):
    try:
        return stream.read(flow.MAX_TEXT + 1).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ConfigError("Input must be UTF-8 text") from exc


def _report(backup):
    print(f"Saved. Backup: {backup}" if backup else "No change.")


def _approvals(values):
    approvals = {}
    for value in values:
        key, separator, path = value.partition("=")
        if not separator or key in approvals or key not in flow.CATALOG or not Path(path).is_absolute():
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
        copy = Path(directory) / Path(flow.target(key).path).name
        copy.write_bytes(flow.text_bytes(before["content"]))
        completed = subprocess.run([*editor, str(copy)], check=False)
        if completed.returncode:
            raise ConfigError(f"Editor exited with status {completed.returncode}; no changes saved")
        with copy.open("rb") as stream:
            content = _input(stream)
    if content == before["content"]:
        print("No change.")
    else:
        _report(flow.save(store, key, content, before["revision"], approved=approved))


def main(argv=None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        store = ConfigStore(args.root)
        with configured(store, args.verbose, args.log_file):
            logger.debug("Starting command: %s", args.command)
            result = _run(args, store)
            if result:
                logger.warning("Command did not complete successfully: %s", args.command)
            else:
                logger.info("Command completed: %s", args.command)
            return result
    except (OSError, ValueError) as exc:
        print(f"dotport: {exc}", file=sys.stderr)
        return 1


def _run(args, store):
    command = args.command
    try:
        if command in ("list", "discover", "doctor", "config"):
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
        elif command == "backups":
            path = flow.target(args.id).path if args.id else None
            for record in store.backups():
                if path is None or path == record["target"]:
                    date = datetime.fromtimestamp(record["time"]).isoformat(timespec="seconds")
                    print(record["id"], date, record["kind"], record["target"] or "-")
        elif command == "export":
            approvals = _approvals(args.approve_destination)
            reviewed = flow.review_export(store, args.ids, approvals=approvals)
            for item in reviewed:
                print(f'{item["id"]}: {item["destination"] or item["path"]}')
                if item["warning"]:
                    print(f'  {item["warning"]}')
            print("Credential detection is best-effort. Exports are not encrypted; embedded paths are preserved.")
            if not args.review_only:
                bundle = flow.bundle_bytes(flow.export_bundle(
                    store, args.ids, approvals=approvals, reviewed=flow.export_revisions(reviewed)))
                if args.output.suffix.lower() == ".zip":
                    _write_export(args.output, archive.pack(bundle))
                else:
                    args.output.mkdir(mode=0o700)
                    _write_export(args.output / archive.MANIFEST, bundle)
                print(f"Exported {len(args.ids)} selections.")
        elif command == "import":
            approvals = _approvals(args.approve_destination)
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
            elif any(item["action"] == "blocked" and (args.select is None or item["id"] in args.select)
                     for item in plan):
                return 1
            else:
                print("Preview only. Add --apply to write.")
        elif command == "service":
            from .service import manage
            manage(store, args.action, getattr(args, "port", 8765), args.verbose, args.log_file)
        elif command == "ui":
            if not 0 <= args.port <= 65535:
                raise ConfigError("Port must be between 0 and 65535")
            from .server import serve
            serve(store, args.port, args.open)
        else:
            key = args.id
            approved = args.approve_destination
            path = flow.target(key).path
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
                    content = flow.template(key)
                    if before["status"] in flow.READABLE and before["content"] != content and not args.replace:
                        raise ConfigError("Configuration exists; add --replace to back up and replace it")
                    _report(flow.save(store, key, content, before["revision"], approved=approved))
                elif command == "save":
                    if args.source == "-":
                        content = _input(sys.stdin.buffer)
                    else:
                        with open(args.source, "rb") as stream:
                            content = _input(stream)
                    _report(flow.save(store, key, content, before["revision"], approved=approved))
    except (OSError, ValueError) as exc:
        logger.error("Operation failed: %s (%s)", command, type(exc).__name__)
        print(f"dotport: {exc}", file=sys.stderr)
        return 1
    return 0
