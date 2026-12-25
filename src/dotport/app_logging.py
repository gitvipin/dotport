"""Root-scoped logging policy; Pali owns the logging handlers and rollover."""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import errno
import fcntl
import logging
import os
from pathlib import Path
import re
import stat
import sys
from threading import Lock

from pali import cleanup_logging, getLogger, setup_logging

LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
_NAME = "dotport"
_LOG_FILE = "dotport.log"
_LOCK_FILE = "dotport.log.lock"
_CONSOLE_FORMAT = "%(levelname)s %(name)s: %(message)s"
_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_LOG_PREFIX = re.compile(
    rb"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3} "
    rb"(DEBUG|INFO|WARNING|ERROR|CRITICAL) dotport[.:]"
)
_session_lock = Lock()


class _UnsafeLog(ValueError):
    pass


@dataclass
class LoggingStatus:
    # None means Pali attached the persistent handler successfully.
    console_reason: str | None = "disabled at startup"


def open_root(stack, root):
    """Walk the root without following symlinks; own descriptors in stack."""
    root = (Path.home() if root is None else Path(root)).absolute()
    directory = os.open(root.anchor, _DIRECTORY)
    stack.callback(os.close, directory)
    for part in root.parts[1:]:
        directory = os.open(part, _DIRECTORY, dir_fd=directory)
        stack.callback(os.close, directory)
    return directory


def _validate_file(info, forbidden):
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or info.st_uid != os.geteuid() or info.st_mode & (0o7000 | forbidden)):
        raise _UnsafeLog("unsafe log or lock entry (type, links, owner, or permissions)")


def _open_private(directory, name, flags):
    forbidden = 0o177 if name == _LOCK_FILE else 0o133
    try:
        entry = os.stat(name, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        entry = None
    if entry is not None:
        _validate_file(entry, forbidden)
    fd = os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=directory)
    try:
        opened = os.fstat(fd)
        _validate_file(opened, forbidden)
        if entry is not None and not os.path.samestat(entry, opened):
            raise _UnsafeLog("log or lock entry changed while opening")
    except (OSError, _UnsafeLog):
        os.close(fd)
        raise
    return fd


def _check_log_entries(directory):
    for name in os.listdir(directory):
        suffix = name.removeprefix(_LOG_FILE + ".")
        if name == _LOG_FILE or (suffix != name and suffix.isascii() and suffix.isdigit()):
            fd = _open_private(directory, name, os.O_RDONLY)
            try:
                prefix = os.read(fd, 128)
            finally:
                os.close(fd)
            # An empty file is normal after startup or an interrupted rollover.
            if prefix and not _LOG_PREFIX.match(prefix):
                raise _UnsafeLog("reserved log name contains a file that is not a DotPort log")


def _file_destination(stack, root):
    if not sys.platform.startswith("linux"):
        raise _UnsafeLog("secure file logging requires Linux directory-descriptor paths")
    root_fd = open_root(stack, root)
    directory = os.open(".dotport", _DIRECTORY, dir_fd=root_fd)
    stack.callback(os.close, directory)
    info = os.fstat(directory)
    if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise _UnsafeLog("application directory must be owned by this user and have mode 0700")

    # Pali accepts paths, not dir_fd. Keep its opens, renames and unlinks
    # anchored to this directory even if an ancestor is renamed.
    path = f"/proc/self/fd/{directory}"
    if not os.path.samestat(info, os.stat(path)):
        raise _UnsafeLog("cannot anchor the log directory")
    # Pali reopens the active log with mode 0666 filtered by the caller's
    # umask. Refuse a mask that could create group/other writable files.
    with open("/proc/self/status", encoding="ascii", errors="replace") as status:
        mask = next((line.split()[1] for line in status if line.startswith("Umask:")), None)
    if mask is None or int(mask, 8) & 0o022 != 0o022:
        raise _UnsafeLog("cannot ensure rotated logs are not group/other writable; "
                         "start DotPort with a umask such as 022 or 077")

    lock = _open_private(directory, _LOCK_FILE, os.O_RDONLY | os.O_CREAT)
    stack.callback(os.close, lock)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno in (errno.EAGAIN, errno.EACCES):
            raise _UnsafeLog("another DotPort process holds the writer lock for this root") from None
        raise

    # Inspect reserved names before Pali can open or rotate any of them.
    _check_log_entries(directory)

    # Create the initial file privately; only Pali's subsequent rollover
    # creates the replacement with the caller's ordinary file creation mode.
    os.close(_open_private(directory, _LOG_FILE, os.O_WRONLY | os.O_CREAT | os.O_APPEND))
    return path


def _warn(reason):
    print(f"dotport: warning: persistent logging unavailable: {reason}; using console",
          file=sys.stderr)


def _setup_file(path, level, max_bytes, backup_count, status):
    logger = getLogger(_NAME)
    before = logger.handlers[:]
    setup_logging(name=_NAME, log_level=level, console=True, file=True,
                  log_dir=path, log_file=_LOG_FILE, max_bytes=max_bytes,
                  backup_count=backup_count,
                  log_format=f"%(asctime)s {_CONSOLE_FORMAT}")
    reported = False

    def report_write_error(_record):
        # The default handler error report prints the record and traceback.
        nonlocal reported
        if not reported:
            reported = True
            status.console_reason = "a log write or rotation failed; check stderr"
            _warn("cannot write or rotate the log; diagnostics remain available on stderr")

    added = [handler for handler in logger.handlers if handler not in before]
    for handler in added:
        if isinstance(handler, logging.FileHandler):
            handler.handleError = report_write_error
        else:
            handler.setFormatter(logging.Formatter(_CONSOLE_FORMAT))
    status.console_reason = None


@contextmanager
def console_logging(level="INFO", *, root=None, file_logging=False,
                    max_bytes=1048576, backup_count=3):
    # Pali owns process-wide handlers. Serialize CLI sessions, not HTTP workers.
    with _session_lock, ExitStack() as resources:
        status = LoggingStatus()
        if file_logging:
            try:
                path = _file_destination(resources, root)
                _setup_file(path, level, max_bytes, backup_count, status)
            except _UnsafeLog as exc:
                status.console_reason = str(exc)
            except (OSError, RuntimeError, ValueError) as exc:
                detail = f", errno {exc.errno}" if isinstance(exc, OSError) and exc.errno is not None else ""
                status.console_reason = f"cannot prepare log destination ({type(exc).__name__}{detail})"
            if status.console_reason is not None:
                _warn(status.console_reason)
        if status.console_reason is not None:
            resources.close()
            setup_logging(name=_NAME, log_level=level, console=True, file=False,
                          log_format=_CONSOLE_FORMAT)
        resources.callback(cleanup_logging, name=_NAME)
        yield status


def log_failure(logger, level, operation, exc):
    # Exception messages, chained exceptions, and tracebacks may contain input.
    # Report the operation and exception type, with an OS error number if present.
    if isinstance(exc, OSError) and isinstance(exc.errno, int):
        logger.log(level, "%s failed (%s, errno %d)", operation, type(exc).__name__, exc.errno)
    else:
        logger.log(level, "%s failed (%s)", operation, type(exc).__name__)
