"""Root-scoped application preferences, separate from managed dotfiles."""

from configparser import Error as ConfigParserError
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import errno
import fcntl
import os
from pathlib import Path
import re
import stat
from uuid import uuid4

from pali import ConfigManager, Parameter

from .app_logging import LOG_LEVELS, _DIRECTORY, open_root

DEFAULT_THEME = "light"
DEFAULT_EDITOR_THEME = "dark"
DEFAULT_EDITOR_ENGINE = "codemirror"
DEFAULT_SYNTAX_HIGHLIGHTING = "true"
_EDITOR_ENGINES = {"codemirror", "native"}
_BOOLEAN_VALUES = {"true", "false"}
_THEMES = {"light", "dark"}
DEFAULT_LOG_LEVEL = "INFO"
DEFAULT_MAX_BYTES = 1048576
DEFAULT_BACKUP_COUNT = 3
_MAX_BACKUP_COUNT = 1000
_FILENAME = "config.ini"


class _UnsafeConfig(ValueError):
    pass


class _InitializationError(OSError):
    pass


@dataclass(frozen=True)
class AppConfig:
    log_level: str = DEFAULT_LOG_LEVEL
    warning: str | None = None
    file_logging: bool = True
    max_bytes: int = DEFAULT_MAX_BYTES
    backup_count: int = DEFAULT_BACKUP_COUNT
    theme: str = DEFAULT_THEME
    editor_theme: str = DEFAULT_EDITOR_THEME
    editor_engine: str = DEFAULT_EDITOR_ENGINE
    syntax_highlighting: bool = DEFAULT_SYNTAX_HIGHLIGHTING == "true"


@contextmanager
def _config_directory(root, *, exclusive=False, create=False):
    # Anchor each lookup so a replaced path cannot redirect the operation.
    with ExitStack() as stack:
        directory = open_root(stack, root)
        try:
            config_dir = os.open(".dotport", _DIRECTORY, dir_fd=directory)
        except FileNotFoundError:
            if not create:
                raise
            try:
                try:
                    os.mkdir(".dotport", mode=0o700, dir_fd=directory)
                except FileExistsError:
                    pass
                config_dir = os.open(".dotport", _DIRECTORY, dir_fd=directory)
            except OSError as exc:
                raise _InitializationError(exc.errno, exc.strerror) from exc
        stack.callback(os.close, config_dir)
        fcntl.flock(config_dir, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        yield config_dir


def _load_from_root(manager, root, initialize):
    try:
        with _config_directory(root, exclusive=initialize, create=initialize) as directory:
            try:
                _read_config(manager, directory)
            except FileNotFoundError:
                if initialize:
                    try:
                        _publish_defaults(directory)
                    except OSError as exc:
                        raise _InitializationError(exc.errno, exc.strerror) from exc
                    _read_config(manager, directory)
    except FileNotFoundError:
        if initialize:
            raise


def _read_config(manager, directory, *, registry=False, legacy=False):
    entry = os.stat(_FILENAME, dir_fd=directory, follow_symlinks=False)
    if not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1:
        raise _UnsafeConfig("expected a regular configuration file without links")

    def opener(path, flags):
        return os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)

    with open(_FILENAME, encoding="utf-8", errors="surrogateescape" if legacy else "strict",
              opener=opener) as stream:
        opened = os.fstat(stream.fileno())
        if (not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1
                or not os.path.samestat(entry, opened)):
            raise _UnsafeConfig("configuration file changed while opening")
        if legacy:
            text = stream.read()
            try:
                text.encode("utf-8")
                manager.read_string(text)
            except (UnicodeError, ConfigParserError):
                # Legacy preference errors previously never disabled file
                # workflows. Keep that behavior only without registry data.
                if re.search(r"^\s*\[files\.", text, re.MULTILINE):
                    raise _UnsafeConfig("invalid INI containing file registrations") from None
        else:
            manager.read_file(stream)
        if registry and (not legacy or any(section.startswith("files.") for section in manager.sections())):
            directory_mode = os.fstat(directory).st_mode
            _require_config_owner(directory)
            if (opened.st_uid != os.geteuid() or opened.st_mode & 0o7000
                    or (directory_mode & 0o077 and opened.st_mode & 0o022)):
                raise _UnsafeConfig("file registry is not protected from other users")
        if _config_signature(opened) != _config_signature(os.fstat(stream.fileno())):
            raise _UnsafeConfig("configuration changed while reading; retry")
        return opened


def _config_signature(info):
    return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def read_registry_ini(root):
    manager = ConfigManager(required=False, param_vals={})
    try:
        with _config_directory(root) as directory:
            _read_config(manager, directory, registry=True, legacy=True)
    except FileNotFoundError:
        pass
    return manager


@contextmanager
def edit_registry_ini(root):
    """Read, update and publish the INI under the same lock as initialization."""
    with _config_directory(root, exclusive=True, create=True) as directory:
        _require_config_owner(directory)
        manager = ConfigManager(required=False, param_vals={})
        try:
            current = _read_config(manager, directory, registry=True)
        except FileNotFoundError:
            current = None
            manager = _default_ini()
        yield manager
        with ExitStack() as stack:
            parent = open_root(stack, root)
            present = os.stat(".dotport", dir_fd=parent, follow_symlinks=False)
            if not os.path.samestat(present, os.fstat(directory)):
                raise _UnsafeConfig("application directory changed before publication; retry")
        _require_config_owner(directory)
        _publish_ini(directory, manager, expected=current)


def _require_config_owner(directory):
    info = os.fstat(directory)
    if info.st_uid != os.geteuid() or info.st_mode & 0o022:
        raise _UnsafeConfig("cannot initialize in a directory not owned by this user or writable by others")


def _default_ini():
    defaults = ConfigManager(required=False, param_vals={})
    defaults["logging"] = {
        "level": DEFAULT_LOG_LEVEL,
        "file_logging": "true",
        "max_bytes": str(DEFAULT_MAX_BYTES),
        "backup_count": str(DEFAULT_BACKUP_COUNT),
    }
    defaults["ui"] = {"theme": DEFAULT_THEME}
    defaults["editor"] = {
        "engine": DEFAULT_EDITOR_ENGINE,
        "theme": DEFAULT_EDITOR_THEME,
        "syntax_highlighting": DEFAULT_SYNTAX_HIGHLIGHTING,
    }
    defaults.optionxform = str.lower
    return defaults


def _publish_defaults(directory):
    _require_config_owner(directory)
    try:
        _publish_ini(directory, _default_ini())
    except FileExistsError:
        pass  # Never replace a file created by another writer.


def _publish_ini(directory, manager, *, expected=None):
    staging = f".config-{uuid4().hex}.tmp"
    fd = os.open(staging, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            manager.write(stream)
            stream.flush()
            os.fsync(stream.fileno())
        if expected is None:
            os.link(staging, _FILENAME, src_dir_fd=directory, dst_dir_fd=directory,
                    follow_symlinks=False)
        else:
            current = os.stat(_FILENAME, dir_fd=directory, follow_symlinks=False)
            if _config_signature(expected) != _config_signature(current):
                raise _UnsafeConfig("configuration changed before publication; retry")
            os.replace(staging, _FILENAME, src_dir_fd=directory, dst_dir_fd=directory)
        os.fsync(directory)
    finally:
        try:
            os.unlink(staging, dir_fd=directory)
        except FileNotFoundError:
            pass


def load_app_config(root: Path | str | None = None, *, initialize: bool = False) -> AppConfig:
    """Return effective preferences, optionally creating the default INI if absent."""
    manager = ConfigManager(required=False, param_vals={
        "level": Parameter("level", DEFAULT_LOG_LEVEL, str),
        "file_logging": Parameter("file_logging", True, bool),
        "max_bytes": Parameter("max_bytes", DEFAULT_MAX_BYTES, int),
        "backup_count": Parameter("backup_count", DEFAULT_BACKUP_COUNT, int),
    })
    manager.optionxform = str.lower  # ConfigParser's standard option casing.
    try:
        directory = (Path.home() if root is None else Path(root)).absolute()
    except (OSError, RuntimeError, ValueError):
        return _fallback("cannot determine configuration root")
    try:
        _load_from_root(manager, directory, initialize)
    except FileNotFoundError:
        if initialize:
            return _fallback("cannot initialize or read configuration (path disappeared or root is missing)")
    except _InitializationError as exc:
        return _fallback(f"cannot initialize configuration ({exc.strerror or type(exc).__name__})")
    except OSError as exc:
        if exc.errno in (errno.ENOTDIR, errno.ELOOP):
            return _fallback("unsafe path (expected directories without symlinks)")
        return _fallback(f"cannot read file ({exc.strerror or type(exc).__name__})")
    except UnicodeError:
        return _fallback("expected UTF-8 text")
    except ConfigParserError as exc:
        return _fallback(f"invalid INI ({type(exc).__name__})")
    except _UnsafeConfig as exc:
        return _fallback(str(exc))
    except ValueError:
        return _fallback("invalid configuration path")

    # Ensure the section exists even in a DEFAULT-only file. Don't insert a
    # level into the section: that would mask a level inherited from DEFAULT.
    for section in ("logging", "ui", "editor"):
        if not manager.has_section(section):
            manager.add_section(section)
    warnings = []

    def read(name, default, validate, expected, *, section="logging"):
        try:
            value = manager.get_param(name, val=default, section=section)
        except ConfigParserError as exc:
            warnings.append(f"invalid [{section}] {name} interpolation ({type(exc).__name__})")
        except ValueError:
            warnings.append(f"[{section}] {name} must be {expected}")
        else:
            if validate(value):
                return value
            warnings.append(f"[{section}] {name} must be {expected}")
        fallback = "using console only" if name == "file_logging" else f"using default {default}"
        warnings[-1] += f"; {fallback}"
        return default

    level = read("level", DEFAULT_LOG_LEVEL, lambda value: value.upper() in LOG_LEVELS,
                 f"one of {', '.join(LOG_LEVELS)}").upper()
    enabled = read("file_logging", False, lambda value: isinstance(value, bool), "a boolean")
    max_bytes = read("max_bytes", DEFAULT_MAX_BYTES, lambda value: value > 0, "a positive integer")
    backup_count = read("backup_count", DEFAULT_BACKUP_COUNT,
                        lambda value: 1 <= value <= _MAX_BACKUP_COUNT,
                        f"an integer from 1 to {_MAX_BACKUP_COUNT}")
    theme = read("theme", DEFAULT_THEME, _THEMES.__contains__,
                 "light or dark", section="ui")
    editor_theme = read("theme", DEFAULT_EDITOR_THEME, _THEMES.__contains__,
                        "light or dark", section="editor")
    editor_engine = read("engine", DEFAULT_EDITOR_ENGINE, _EDITOR_ENGINES.__contains__,
                         "codemirror or native", section="editor")
    highlighting = read("syntax_highlighting", DEFAULT_SYNTAX_HIGHLIGHTING,
                        _BOOLEAN_VALUES.__contains__, "true or false", section="editor")
    warning = f".dotport/config.ini: {'; '.join(warnings)}" if warnings else None
    return AppConfig(log_level=level, warning=warning, file_logging=enabled,
                     max_bytes=max_bytes, backup_count=backup_count, theme=theme, editor_theme=editor_theme,
                     editor_engine=editor_engine, syntax_highlighting=highlighting == "true")


def _fallback(reason):
    return AppConfig(
        warning=f".dotport/config.ini: {reason}; using default {DEFAULT_LOG_LEVEL} and console only",
        file_logging=False,
    )
