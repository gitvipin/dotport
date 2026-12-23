"""Console diagnostics owned by the DotPort CLI process."""

from contextlib import contextmanager
from threading import Lock

from pali import cleanup_logging, setup_logging

LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
_NAME = "dotport"
_session_lock = Lock()


@contextmanager
def console_logging(level="INFO"):
    # Pali owns process-wide handlers. Serialize CLI sessions, not HTTP workers.
    with _session_lock:
        setup_logging(name=_NAME, log_level=level, console=True, file=False,
                      log_format="%(levelname)s %(name)s: %(message)s")
        try:
            yield
        finally:
            cleanup_logging(name=_NAME)


def log_failure(logger, level, operation, exc):
    # Exception messages, chained exceptions, and tracebacks may contain input.
    # Report the operation and exception type, with an OS error number if present.
    if isinstance(exc, OSError) and isinstance(exc.errno, int):
        logger.log(level, "%s failed (%s, errno %d)", operation, type(exc).__name__, exc.errno)
    else:
        logger.log(level, "%s failed (%s)", operation, type(exc).__name__)
