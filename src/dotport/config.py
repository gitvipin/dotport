"""Manage regular files and catalog links without changing the links themselves."""

import base64
from collections import deque
import errno
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
from time import time
from uuid import uuid4

from pali import getLogger

from .catalog import targets

_LOG = getLogger(__name__)


class ConfigError(ValueError):
    """The requested configuration operation cannot be completed safely."""


_STATE = ".dotport-backups"
_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_UNSET = object()

_PRIVATE_TRANSFER_COMPONENTS = {
    ".ssh", ".aws", ".gnupg", ".azure", ".kube", ".git-credentials",
    ".netrc", ".npmrc", ".pypirc", "auth.json", ".credentials.json",
    "credentials", "credentials.json", "secrets.json", "keyrings",
    "sessions", "history", "history.jsonl", ".bash_history", ".zsh_history",
    "workspacestorage", "globalstorage", "hosts.yml", ".claude.json",
}
_PRIVATE_DISCOVERY_COMPONENTS = _PRIVATE_TRANSFER_COMPONENTS | {
    ".dotport", "auth-secrets.json", "session-state", "command-history-state",
    "byok-config.json", "tokens.json", "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519",
}


def _private_discovery_path(parts):
    # SSH's client configuration is eligible; other SSH files are not.
    names = tuple(part.lower() for part in parts)
    if names in ((".ssh",), (".ssh", "config")):
        return False
    if names == (".copilot", "config.json"):
        return True  # Internal state, not user-editable settings.
    return (bool(_PRIVATE_DISCOVERY_COMPONENTS.intersection(names))
            or names[-1].endswith((".pem", ".key", ".p12", ".pfx")))


@dataclass(frozen=True)
class _File:
    data: bytes
    info: os.stat_result


@dataclass(frozen=True)
class _Location:
    path: Path
    status: str
    binding: str | None = None

    def revision(self, data):
        if self.binding is not None and data is not None:
            return revision(self.binding.encode("ascii") + data)
        return revision(data)


def _supported(info):
    return (
        stat.S_ISREG(info.st_mode) and info.st_nlink == 1
        and info.st_uid == os.geteuid() and not stat.S_IMODE(info.st_mode) & 0o7000
    )


def _parts(target: str) -> tuple[str, ...]:
    path = PurePosixPath(target)
    if (
        not path.parts or path.is_absolute() or ".." in path.parts
        or {_STATE, ".dotport"}.intersection(part.lower() for part in path.parts) or "\0" in target
    ):
        raise ConfigError("Expected a relative configuration path within the root")
    return path.parts


def _read(directory: int, name: str, limit=None) -> _File | None:
    try:
        if not _supported(os.stat(name, dir_fd=directory, follow_symlinks=False)):
            raise ConfigError("Expected a regular user-owned file without hard links or special mode bits")
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not _supported(info):
            raise ConfigError("Expected a regular user-owned file without hard links or special mode bits")
        data = stream.read() if limit is None else stream.read(limit + 1)
        if limit is not None and len(data) > limit:
            raise ConfigError("File exceeds the supported size limit")
        after = os.fstat(stream.fileno())
        if (info.st_mtime_ns, info.st_ctime_ns, info.st_size) != (after.st_mtime_ns, after.st_ctime_ns, after.st_size):
            raise ConfigError("File changed while being read; retry")
        return _File(data, info)


def _signature(file: _File | None) -> tuple | None:
    if file is None:
        return None
    info = file.info
    return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _replace(directory: int, name: str, data: bytes, mode: int, expected: _File | None,
             check_location=None, *, no_replace=False) -> None:
    temporary = f".dotport-{uuid4().hex}.tmp"
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
        if _signature(_read(directory, name)) != _signature(expected):
            raise ConfigError("File changed during the operation; retry after reviewing it")
        if check_location is not None:
            check_location()
        if expected is None and (no_replace or check_location is not None):
            # Do not replace a file or symlink that appeared concurrently.
            os.link(temporary, name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
            os.unlink(temporary, dir_fd=directory)
        else:
            os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
        os.fsync(directory)
    finally:
        try:
            os.unlink(temporary, dir_fd=directory)
        except FileNotFoundError:
            pass


class ConfigStore:
    """Discover and manage literal file content; never source a configuration."""

    def __init__(self, root: Path | str | None = None):
        self.config_root = (Path.home() if root is None else Path(root)).absolute()
        self.root = self.config_root.resolve()

    @property
    def registry(self):
        from .registry import Registry
        return Registry(self)

    @contextmanager
    def _target(self, parts: tuple[str, ...], *, create=False, absolute=False):
        root_parts = () if absolute else self.root.parts[1:]
        fd = os.open("/", _DIRECTORY)
        try:
            for index, part in enumerate((*root_parts, *parts[:-1])):
                if create and index >= len(root_parts):
                    try:
                        os.mkdir(part, 0o700, dir_fd=fd)
                    except FileExistsError:
                        pass
                child = os.open(part, _DIRECTORY, dir_fd=fd)
                os.close(fd)
                fd = child
            yield fd, parts[-1]
        finally:
            os.close(fd)

    @contextmanager
    def _state(self, *, create=True):
        with self._target((_STATE,)) as (root, name):
            if create:
                try:
                    os.mkdir(name, 0o700, dir_fd=root)
                    os.fsync(root)
                except FileExistsError:
                    pass
            state = os.open(name, _DIRECTORY, dir_fd=root)
            try:
                info = os.fstat(state)
                if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
                    raise ConfigError("Backup directory must be owned by you with mode 0700")
                fcntl.flock(state, fcntl.LOCK_EX)
                yield state
            finally:
                os.close(state)

    def discover(self) -> dict[str, tuple[str, ...]]:
        """Return known candidates that exist and meet the file safety rules."""
        found = {}
        for key, item in self.registry.active().items():
            try:
                if self.status(item.path) in ("present", "symlink", "approval-required"):
                    # Preserve grouping by ID prefix for existing callers.
                    group = key.split("-", 1)[0]
                    found[group] = (*found.get(group, ()), item.path)
            except OSError:
                continue
        return found

    def _locate(self, parts, *, discovery=False, managed_inside=False):
        configured = self.root.joinpath(*parts)
        path = self.root
        pending = deque(parts)
        links = []
        guarded = discovery or managed_inside
        builtin = any(item.path == "/".join(parts) for item in targets().values())
        while pending:
            part = pending.popleft()
            if part == "..":
                if guarded and path == self.root:
                    return _Location(configured, "unsupported")
                path = path.parent
                continue
            path = path / part
            if part.lower() in (_STATE, ".dotport"):
                return _Location(path, "unsupported")
            try:
                if guarded:
                    relative = path.relative_to(self.root).parts
                    if not relative:
                        continue  # A dot component at the root.
                    if _private_discovery_path(relative) or (
                        len(relative) == 1 and relative[0].lower() == ".ssh"
                        and tuple(pending) != ("config",)
                    ):
                        return _Location(configured, "unsupported")
                    # Anchor metadata lookups too: a replaced directory must
                    # not redirect discovery through a new symlink.
                    with self._target(relative) as (directory, name):
                        info = os.stat(name, dir_fd=directory, follow_symlinks=False)
                        if stat.S_ISLNK(info.st_mode) and info.st_uid == os.geteuid():
                            value = os.readlink(name, dir_fd=directory)
                else:
                    info = path.lstat()
                if not stat.S_ISLNK(info.st_mode):
                    if pending and not stat.S_ISDIR(info.st_mode):
                        return _Location(path, "unsupported")
                    continue
                if info.st_uid != os.geteuid():
                    return _Location(path, "unsupported")
                if not guarded:
                    registered = any(item.path == "/".join(parts) for item in self.registry.active().values())
                    if not registered:
                        return _Location(path, "unsupported")
                    if not builtin:
                        return self._locate(parts, managed_inside=True)
                if len(links) == 40:
                    return _Location(configured, "circular")
                if not guarded:
                    value = os.readlink(path)
                links.append((str(path), value, info.st_dev, info.st_ino, info.st_ctime_ns))
                # Discovery never probes destinations outside the selected root.
                if guarded and value.startswith("/"):
                    link = PurePosixPath(value)
                    if not link.is_relative_to(self.root):
                        return _Location(configured, "unsupported")
                    path = self.root
                    components = list(link.relative_to(self.root).parts)
                else:
                    path = Path("/") if value.startswith("/") else path.parent
                    components = [name for name in value.split("/") if name]
                # A trailing slash requires that the preceding component be a directory.
                if value.endswith("/"):
                    components.append(".")
                pending.extendleft(reversed(components))
            except FileNotFoundError:
                if not links:
                    return _Location(configured, "missing")
                # Only a missing final file can be restored through an existing link.
                binding = self._binding(path, links) if not pending and not discovery else None
                return _Location(path.joinpath(*pending), "broken", binding)
            except OSError as exc:
                if guarded and exc.errno in (errno.EACCES, errno.EPERM):
                    return _Location(configured, "unreadable")
                if exc.errno in (errno.ENOTDIR, errno.EACCES, errno.EPERM, errno.EINVAL, errno.ENAMETOOLONG):
                    return _Location(path, "unsupported")
                if exc.errno == errno.ELOOP:
                    return _Location(path, "circular")
                raise
        if not _supported(info):
            return _Location(path, "unsupported")
        if discovery:
            if not info.st_mode & stat.S_IRUSR:
                return _Location(configured, "unreadable")
            return _Location(path, "symlink" if links else "present")
        if not links:
            return _Location(path, "present")
        binding = self._binding(path, links)
        status = "symlink" if path.is_relative_to(self.root) else "approval-required"
        return _Location(path, status, binding)

    def _binding(self, path, links):
        parent = path.parent.stat()
        return revision(json.dumps([str(path), links, parent.st_dev, parent.st_ino]).encode("ascii"))

    def _details(self, parts, location, approved):
        configured = self.root.joinpath(*parts)
        status = location.status
        if status == "approval-required" and approved == str(location.path):
            status = "symlink"
        return {"path": str(configured), "status": status,
                "destination": str(location.path) if location.binding or location.status == "broken"
                or location.path != configured else None}

    def details(self, target: str):
        parts = _parts(target)
        return self._details(parts, self._locate(parts), None)

    def status(self, target: str) -> str:
        return self._locate(_parts(target)).status

    def _access(self, parts, approved, *, restore_link=False):
        location = self._locate(parts)
        if location.status in ("present", "missing", "symlink") or (
            location.status == "approval-required" and approved == str(location.path)
        ):
            return location
        if restore_link and location.status == "broken" and location.binding:
            if location.path.is_relative_to(self.root) or approved == str(location.path):
                return location
            raise ConfigError(f"Explicit approval required for destination: {location.path}")
        if location.status == "approval-required":
            raise ConfigError(f"Explicit approval required for destination: {location.path}")
        raise ConfigError(f"Configuration path is {location.status}")

    def _open_location(self, location, *, create=False):
        if location.binding is None:
            return self._target(location.path.relative_to(self.root).parts, create=create)
        # Walk the canonical absolute destination without following further links.
        return self._target(location.path.parts[1:], absolute=True)

    def _check_location(self, parts, location, directory):
        if self._locate(parts) != location:
            raise ConfigError("Configuration path changed during the operation; reload before retrying")
        with self._open_location(location) as (fresh, _):
            old, new = os.fstat(directory), os.fstat(fresh)
            if (old.st_dev, old.st_ino) != (new.st_dev, new.st_ino):
                raise ConfigError("Configuration directory changed during the operation; reload before retrying")

    def inspect(self, target: str, *, limit=None, approved=None, transfer=False, expected_binding=_UNSET):
        parts = _parts(target)
        location = self._locate(parts)
        details = self._details(parts, location, approved)
        if transfer:
            details["binding"] = location.binding
            if approved is not None and (
                location.status != "approval-required" or str(location.path) != approved
            ):
                raise ConfigError("Approved link destination changed; review it again")
            if expected_binding is not _UNSET and expected_binding != location.binding:
                raise ConfigError("Configuration link changed; review again")
            # A catalog link must not turn a dedicated store into a transfer target.
            resolved = (location.path.relative_to(self.root) if location.path.is_relative_to(self.root)
                        else location.path)
            components = {part.lower() for part in resolved.parts}
            if components.intersection(_PRIVATE_TRANSFER_COMPONENTS):
                raise ConfigError("Credential, session, and history stores cannot be transferred")
        if details["status"] not in ("present", "symlink"):
            return details, None, None
        data = self._read_location(parts, location, limit)
        return details, data, location.revision(data)

    def _read_location(self, parts, location, limit):
        with self._open_location(location) as (directory, name):
            file = _read(directory, name, limit)
            self._check_location(parts, location, directory)
        if file is None:
            raise ConfigError("Configuration disappeared while being read; reload before retrying")
        return file.data

    def read(self, target: str, *, limit=None, approved=None) -> bytes:
        parts = _parts(target)
        location = self._access(parts, approved)
        if location.status == "missing":
            raise FileNotFoundError(target)
        return self._read_location(parts, location, limit)

    def _record(self, state: int, snapshot: dict) -> str:
        snapshot["created_at"] = time()
        backup_id = uuid4().hex
        _replace(state, backup_id + ".json", json.dumps(snapshot).encode(), 0o600, None, no_replace=True)
        return backup_id

    def _snapshot(self, state: int, parts: tuple[str, ...], file: _File, location: _Location,
                  reason=None) -> str:
        record = {
            "version": 1,
            "target": "/".join(parts),
            "mode": stat.S_IMODE(file.info.st_mode),
            "sha256": revision(file.data),
            "data": base64.b64encode(file.data).decode("ascii"),
        }
        if location.binding is not None:
            record.update(version=3, binding=location.binding, destination=str(location.path))
        if reason is not None:
            record["reason"] = reason
        backup_id = self._record(state, record)
        saved, data = self._load_backup(state, backup_id)
        if saved != record or data != file.data:
            raise ConfigError("Backup verification failed; configuration was not replaced")
        return backup_id

    def _load_backup(self, state: int, backup_id: str) -> tuple[dict, bytes | None]:
        if not re.fullmatch(r"[a-f0-9]{32}", backup_id):
            raise ConfigError("Invalid backup ID")
        saved = _read(state, backup_id + ".json")
        if saved is None:
            raise FileNotFoundError("Backup not found")
        try:
            record = json.loads(saved.data)
            if not isinstance(record, dict) or not isinstance(record.get("target"), str):
                raise ValueError
            _parts(record["target"])
            if record.get("version") == 2 and record.get("absent") is True:
                if not re.fullmatch(r"[a-f0-9]{64}", record["created_sha256"]):
                    raise ValueError
                return record, None
            if record.get("version") == 3:
                if not re.fullmatch(r"[a-f0-9]{64}", record["binding"]) or not Path(record["destination"]).is_absolute():
                    raise ValueError
            elif record.get("version") != 1:
                raise ValueError
            data = base64.b64decode(record["data"], validate=True)
            mode = record["mode"]
            if type(mode) is not int or not 0 <= mode <= 0o777 or revision(data) != record["sha256"]:
                raise ValueError
            return record, data
        except (ValueError, KeyError, TypeError, RecursionError) as exc:
            raise ConfigError("Invalid or damaged backup") from exc

    def backups(self) -> list[dict]:
        """List backup metadata, without exposing any saved contents."""
        records = []
        try:
            with self._state(create=False) as state:
                for name in os.listdir(state):
                    if not re.fullmatch(r"[a-f0-9]{32}\.json", name):
                        continue
                    backup_id = name[:-5]
                    try:
                        info = os.stat(name, dir_fd=state, follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    try:
                        record, data = self._load_backup(state, backup_id)
                    except (ConfigError, OSError):
                        records.append({"id": backup_id, "target": None, "kind": "invalid", "time": info.st_mtime})
                    else:
                        created = record.get("created_at")
                        if type(created) not in (float, int) or not 0 <= created < 253402300799:
                            created = info.st_mtime
                        item = {"id": backup_id, "target": record["target"],
                                "kind": "created" if data is None else "file", "time": created,
                                "destination": record.get("destination")}
                        if record.get("reason") in ("manual", "edit", "import", "template", "restore"):
                            item["reason"] = record["reason"]
                        records.append(item)
        except FileNotFoundError:
            pass
        return sorted(records, key=lambda item: (item["time"], item["id"]), reverse=True)

    def backup(self, target: str, *, approved=None, expected=_UNSET) -> str:
        """Save the selected file privately and return its unique backup ID."""
        parts = _parts(target)
        location = self._access(parts, approved)
        if location.status == "missing":
            raise FileNotFoundError(target)
        with self._state() as state:
            with self._open_location(location) as (directory, name):
                file = _read(directory, name)
                self._check_location(parts, location, directory)
                if file is None:
                    raise FileNotFoundError(target)
                if expected is not _UNSET and expected != location.revision(file.data):
                    raise ConfigError("Configuration changed since it was opened; reload before backing it up")
                backup_id = self._snapshot(state, parts, file, location, "manual")
        _LOG.info("Configuration backup created")
        return backup_id

    def write(self, target: str, data: bytes, *, expected=_UNSET, create_parents=False,
              track_creation=False, approved=None) -> str | None:
        """Save bytes and return the backup ID, if one was created."""
        return self.write_result(target, data, expected=expected, create_parents=create_parents,
                                 track_creation=track_creation, approved=approved)["backup"]

    def write_result(self, target: str, data: bytes, *, expected=_UNSET, create_parents=False,
                     track_creation=False, approved=None, reason=None):
        """Save bytes and return metadata for the exact version that was saved."""
        parts = _parts(target)
        location = self._access(parts, approved)
        saved_location = _Location(location.path, "present") if location.status == "missing" else location
        result = {**self._details(parts, saved_location, approved),
                  "revision": saved_location.revision(data), "backup": None}
        if location.status != "missing":
            with self._open_location(location) as (directory, name):
                current = _read(directory, name)
                self._check_location(parts, location, directory)
                if current is not None and current.data == data and (
                    expected is _UNSET or expected == location.revision(current.data)
                ):
                    return result
        with self._open_location(location, create=create_parents) as (directory, name), self._state() as state:
            self._check_location(parts, location, directory)
            current = _read(directory, name)
            if expected is not _UNSET and expected != location.revision(current.data if current else None):
                raise ConfigError("Configuration changed since it was opened; reload before saving")
            if current is not None and current.data == data:
                return result
            backup_id = None
            if current:
                backup_id = self._snapshot(state, parts, current, location, reason)
            elif track_creation:
                record = {
                    "version": 2, "target": "/".join(parts), "absent": True,
                    "created_sha256": revision(data),
                }
                if reason is not None:
                    record["reason"] = reason
                backup_id = self._record(state, record)
                if self._load_backup(state, backup_id) != (record, None):
                    raise ConfigError("Backup verification failed; configuration was not created")
            mode = stat.S_IMODE(current.info.st_mode) if current else 0o600
            try:
                _replace(directory, name, data, mode, current,
                         lambda: self._check_location(parts, location, directory))
            except (ConfigError, OSError) as exc:
                exc.backup = backup_id
                raise
            return {**result, "backup": backup_id}

    def _restore_location(self, parts, record, approved):
        location = self._access(parts, approved, restore_link=record.get("version") == 3)
        if location.binding != record.get("binding") or (
            location.binding is not None and str(location.path) != record["destination"]
        ):
            raise ConfigError("Backup destination does not match the current configuration link")
        return location

    def _backup_for_target(self, state, parts, backup_id):
        record, data = self._load_backup(state, backup_id)
        if record["target"] != "/".join(parts):
            raise ConfigError("This backup belongs to a different target")
        return record, data

    @staticmethod
    def _backup_revision(record):
        metadata = {key: value for key, value in record.items() if key != "data"}
        return revision(json.dumps(metadata, sort_keys=True).encode("ascii"))

    def _restore_revision(self, backup_id, record, location, current):
        return revision(json.dumps([
            backup_id, self._backup_revision(record), str(location.path), location.binding,
            _signature(current), revision(current.data) if current else None,
        ], sort_keys=True).encode("ascii"))

    def preview_backup(self, target: str, backup_id: str, *, approved=None, inspect_destination=True):
        """Read the exact archived bytes and optionally bind a restore to the current file."""
        parts = _parts(target)
        with self._state(create=False) as state:
            record, data = self._backup_for_target(state, parts, backup_id)
            destination = record.get("destination") or str(self.root.joinpath(*parts))
            result = {"destination": destination, "revision": None, "exists": None,
                      "error": None, "approval_required": False, "backup_revision": self._backup_revision(record)}
            if inspect_destination:
                try:
                    location = self._restore_location(parts, record, approved)
                    current = None
                    if location.status != "missing":
                        with self._open_location(location) as (directory, name):
                            current = _read(directory, name)
                            self._check_location(parts, location, directory)
                    if data is None and current and revision(current.data) != record["created_sha256"]:
                        raise ConfigError("Created file has changed; refusing to remove it")
                    result.update(exists=current is not None,
                                  revision=self._restore_revision(backup_id, record, location, current))
                except (ConfigError, OSError) as exc:
                    result.update(error=str(exc), approval_required=(
                        record.get("version") == 3 and approved is None
                        and str(exc) == f"Explicit approval required for destination: {destination}"
                    ))
            return result, data

    def restore(self, target: str, backup_id: str, *, approved=None, reviewed=_UNSET) -> str | None:
        """Restore the recorded destination or undo a DotPort-created regular file."""
        parts = _parts(target)
        with self._state(create=False) as state:
            record, data = self._backup_for_target(state, parts, backup_id)
            location = self._restore_location(parts, record, approved)
            if data is None and location.status == "missing":
                if reviewed is not _UNSET and reviewed != self._restore_revision(backup_id, record, location, None):
                    raise ConfigError("Backup or destination changed; preview again before restoring")
                _LOG.info("Restore needed no changes")
                return None
            with self._open_location(location, create=data is not None) as (directory, name):
                current = _read(directory, name)
                self._check_location(parts, location, directory)
                if reviewed is not _UNSET and reviewed != self._restore_revision(backup_id, record, location, current):
                    raise ConfigError("Backup or destination changed; preview again before restoring")
                if data is None:
                    if current is None:
                        _LOG.info("Restore needed no changes")
                        return None
                    if revision(current.data) != record["created_sha256"]:
                        raise ConfigError("Created file has changed; refusing to remove it")
                    previous = self._snapshot(state, parts, current, location, "restore")
                    if _signature(_read(directory, name)) != _signature(current):
                        raise ConfigError("File changed during restore; retry after reviewing it")
                    self._check_location(parts, location, directory)
                    os.unlink(name, dir_fd=directory)
                    os.fsync(directory)
                    _LOG.info("Restore removed a DotPort-created configuration")
                    return previous
                mode = record["mode"]
                if current is not None and current.data == data and stat.S_IMODE(current.info.st_mode) == mode:
                    _LOG.info("Restore needed no changes")
                    return None
                previous = self._snapshot(state, parts, current, location, "restore") if current else None
                _replace(directory, name, data, mode, current,
                         lambda: self._check_location(parts, location, directory))
                _LOG.info("Configuration restored")
                return previous


def revision(data: bytes | None) -> str | None:
    return hashlib.sha256(data).hexdigest() if data is not None else None
