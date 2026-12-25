"""The effective root-scoped management registry."""

from configparser import Error as ConfigParserError
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import PurePosixPath, PureWindowsPath
import re

from pali import getLogger

from .app_config import edit_config_ini, read_registry_ini
from .catalog import Target, known_targets, targets
from .config import ConfigError, _parts, _private_discovery_path

_LOG = getLogger(__name__)
_PREFIX = "files."
_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")


@dataclass(frozen=True)
class Registration:
    target: Target
    enabled: bool = True


def _validate_id(key):
    if not isinstance(key, str) or not _ID.fullmatch(key):
        raise ConfigError("Use a lowercase registration ID containing letters, digits, hyphens or underscores")


def _portable_path(path):
    if (not isinstance(path, str) or any(ord(char) < 32 for char in path)
            or path != path.strip() or "\\" in path or PureWindowsPath(path).drive):
        raise ConfigError("Use a portable, root-relative configuration path")
    parts = _parts(path)
    if _private_discovery_path(parts):
        raise ConfigError("DotPort state and private configuration stores cannot be registered")
    return "/".join(parts)


def _metadata(target, *, name=None, category=None, syntax=None):
    for value in (name, category):
        if value is not None and (not isinstance(value, str) or not 0 < len(value) <= 120
                                  or not value.strip() or any(ord(char) < 32 for char in value)):
            raise ConfigError("Names and categories must be nonempty single-line text (up to 120 characters)")
    if syntax is not None and (not isinstance(syntax, str) or not _ID.fullmatch(syntax)):
        raise ConfigError("Syntax must be a lowercase identifier, such as shell, json or text")
    return replace(target, label=target.label if name is None else name.strip(),
                   category=target.category if category is None else category.strip(),
                   syntax=target.syntax if syntax is None else syntax)


def _read_registrations(manager):
    known = known_targets()
    builtins = targets()
    entries = {key: Registration(target) for key, target in builtins.items()}
    defaults = manager.defaults().copy()
    manager.defaults().clear()  # Registry fields must be explicit, not inherited from [DEFAULT].
    try:
        for section in manager.sections():
            if not section.startswith(_PREFIX):
                continue
            key = section[len(_PREFIX):]
            _validate_id(key)
            fallback = known.get(key)
            path = manager.get(section, "path", fallback=fallback.path if fallback else None)
            path = _portable_path(path)
            if key in builtins and path != builtins[key].path:
                raise ConfigError("Built-in registration paths cannot be changed")
            if fallback is None or fallback.path != path:
                fallback = Target("Custom", PurePosixPath(path).name, path)
            target = _metadata(fallback, name=manager.get(section, "name", fallback=None),
                               category=manager.get(section, "category", fallback=None),
                               syntax=manager.get(section, "syntax", fallback=None))
            enabled = manager.getboolean(section, "enabled", fallback=True)
            entries[key] = Registration(target, enabled)
    finally:
        manager.defaults().update(defaults)
    paths = set()
    for entry in entries.values():
        if entry.target.path in paths:
            raise ConfigError("Configuration path is already registered (possibly disabled)")
        paths.add(entry.target.path)
    return entries


def _write_registration(manager, key, entry):
    section = _PREFIX + key
    if not manager.has_section(section):
        manager.add_section(section)
    target = entry.target
    for name, value in {
        "path": target.path, "name": target.label, "category": target.category,
        "syntax": target.syntax, "enabled": str(entry.enabled).lower(),
    }.items():
        manager.set(section, name, value.replace("%", "%%"))


class RegistryUnavailable(ConfigError):
    """The registry file could not be opened, so no managed entries are assumed."""


class Registry:
    def __init__(self, store):
        self.store = store

    def registrations(self):
        """Return active and disabled registrations; only active entries authorize workflows."""
        try:
            return _read_registrations(read_registry_ini(self.store.config_root))
        except ConfigError:
            raise
        except OSError:
            raise RegistryUnavailable("Cannot read the file registry; check .dotport/config.ini") from None
        except (ValueError, ConfigParserError):
            raise ConfigError("Cannot read the file registry; check .dotport/config.ini") from None

    def active(self):
        return {key: entry.target for key, entry in self.registrations().items() if entry.enabled}

    def _change(self, key, transform):
        _validate_id(key)
        try:
            with edit_config_ini(self.store.config_root) as manager:
                entries = _read_registrations(manager)
                previous = entries.get(key)
                entry = transform(entries)
                _write_registration(manager, key, entry)
                _read_registrations(manager)  # Validate the complete replacement before committing.
        except ConfigError:
            raise
        except (OSError, ValueError, ConfigParserError):
            raise ConfigError("Cannot update the file registry; check .dotport/config.ini and retry") from None
        if previous is None:
            _LOG.info("Configuration registered")
        elif previous.enabled != entry.enabled:
            _LOG.info("Configuration registration %s", "enabled" if entry.enabled else "disabled")
        elif previous != entry:
            _LOG.info("Configuration registration updated")
        return entry

    def _add(self, key, target, *, discovered=False, reenable=False, imported=False):
        def create(entries):
            existing = entries.get(key)
            reuse = (reenable and existing is not None and not existing.enabled
                     and existing.target.path == target.path)
            if existing and not reuse:
                raise ConfigError("Configuration ID is already registered; use files update or files enable")
            if any(other != key and entry.target.path == target.path for other, entry in entries.items()):
                raise ConfigError("Configuration path is already registered (possibly disabled)")
            known = known_targets().get(key)
            if not reuse and not imported and known and known.path != target.path:
                raise ConfigError("This ID is reserved for a known configuration path")
            status = self.store._locate(_parts(target.path), discovery=True).status
            if status not in ("present", "symlink") and (discovered or status != "missing"):
                raise ConfigError(f"Cannot register configuration: path is {status}")
            return replace(existing, enabled=True) if reuse and existing is not None else Registration(target)

        return self._change(key, create)

    def add(self, key, path, *, imported=False, **metadata):
        """Register an explicit path; an import may relocate an unmanaged catalog ID."""
        _validate_id(key)
        path = _portable_path(path)
        known = known_targets().get(key)
        target = known if known and known.path == path else Target("Custom", PurePosixPath(path).name, path)
        return self._add(key, _metadata(target, **metadata), imported=imported)

    def add_path(self, path, *, key=None, **metadata):
        """Register a portable path, defaulting to a stable catalog or custom ID."""
        if isinstance(path, str):
            path = path.removeprefix("~/")
        path = _portable_path(path)
        if key is None:
            key = next((key for key, target in known_targets().items() if target.path == path), None)
            if key is None:
                key = "custom-" + sha256(path.encode("utf-8")).hexdigest()[:32]
        return key, self.add(key, path, **metadata)

    def manage(self, key, **metadata):
        """Register a known candidate that currently exists."""
        _validate_id(key)
        target = known_targets().get(key)
        if target is None:
            raise ConfigError("Unknown discovery ID; use dotport discover or add a custom file")
        return self._add(key, _metadata(target, **metadata), discovered=True)

    def register(self, candidate, *, reenable=False, **metadata):
        """Register an explicit candidate from the discovery interface."""
        key = candidate.id
        _validate_id(key)
        path = _portable_path(candidate.target.path)
        known = known_targets().get(key)
        # Persist portable metadata only; provider templates are not authority.
        target = known if known and known.path == path else Target("Custom", PurePosixPath(path).name, path)
        options = dict(name=candidate.target.label, category=candidate.target.category,
                       syntax=candidate.target.syntax)
        return self._add(key, _metadata(target, **(options | metadata)),
                         discovered=True, reenable=reenable)

    def update(self, key, **metadata):
        def change(entries):
            entry = _existing(entries, key)
            return replace(entry, target=_metadata(entry.target, **metadata))

        return self._change(key, change)

    def set_enabled(self, key, enabled, *, expected_disabled_path=None):
        """Disable (remove from management) or re-enable without touching target files."""
        if type(enabled) is not bool:
            raise ConfigError("Registration enabled must be true or false")

        def change(entries):
            entry = _existing(entries, key)
            if expected_disabled_path is not None and (
                entry.enabled or entry.target.path != expected_disabled_path
            ):
                raise ConfigError("Configuration registration changed; preview again")
            return replace(entry, enabled=enabled)

        return self._change(key, change)


def _existing(entries, key):
    if key not in entries:
        raise ConfigError("Unknown registration ID; use dotport files list")
    return entries[key]
