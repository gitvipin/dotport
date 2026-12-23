"""Read-only application preferences, separate from managed dotfiles."""

from configparser import Error as ConfigParserError
from contextlib import ExitStack
from dataclasses import dataclass
import errno
import os
from pathlib import Path
import stat

from pali import ConfigManager, Parameter

from .app_logging import LOG_LEVELS

DEFAULT_LOG_LEVEL = "INFO"
_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


class _UnsafeConfig(ValueError):
    pass


@dataclass(frozen=True)
class AppConfig:
    log_level: str = DEFAULT_LOG_LEVEL
    warning: str | None = None


def _read_config(manager, root):
    # Anchor each lookup to an open directory so a replaced path can't
    # redirect the read. In particular, don't resolve symlinks in advance.
    with ExitStack() as stack:
        directory = os.open(root.anchor, _DIRECTORY)
        stack.callback(os.close, directory)
        for part in (*root.parts[1:], ".dotport"):
            directory = os.open(part, _DIRECTORY, dir_fd=directory)
            stack.callback(os.close, directory)

        name = "config.ini"
        entry = os.stat(name, dir_fd=directory, follow_symlinks=False)
        if not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1:
            raise _UnsafeConfig("expected a regular configuration file without links")

        def opener(path, flags):
            return os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)

        with open(name, encoding="utf-8", opener=opener) as stream:
            opened = os.fstat(stream.fileno())
            if (not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1
                    or not os.path.samestat(entry, opened)):
                raise _UnsafeConfig("configuration file changed while opening")
            manager.read_file(stream)


def load_app_config(root: Path | str | None = None) -> AppConfig:
    """Return effective preferences and an optional startup diagnostic."""
    manager = ConfigManager(required=False, param_vals={
        "level": Parameter("level", DEFAULT_LOG_LEVEL, str),
    })
    manager.optionxform = str.lower  # ConfigParser's standard option casing.
    try:
        directory = (Path.home() if root is None else Path(root)).absolute()
    except (OSError, RuntimeError, ValueError):
        return _fallback("cannot determine configuration root")
    try:
        _read_config(manager, directory)
    except FileNotFoundError:
        pass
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
    if not manager.has_section("logging"):
        manager.add_section("logging")
    try:
        level = manager.get_param("level", section="logging").upper()
    except ConfigParserError as exc:
        return _fallback(f"invalid [logging] level interpolation ({type(exc).__name__})")
    if level not in LOG_LEVELS:
        return _fallback(f"[logging] level must be one of {', '.join(LOG_LEVELS)}")
    return AppConfig(log_level=level)


def _fallback(reason):
    return AppConfig(warning=f".dotport/config.ini: {reason}; using default {DEFAULT_LOG_LEVEL}")
